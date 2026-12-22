"""Seguimiento de alertas: event store (S3 first), read model (roll-up, as-of, KPIs). The data pipeline that creates the
items is covered by ``test_alert_followup_pipeline.py``."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from src.data import alert_followup_model as model
from src.data import alert_followup_store as store

NOW = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _world(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("ALERT_FOLLOWUP_S3_BUCKET", "test-bucket")
    monkeypatch.delenv("ALERT_FOLLOWUP_SYNC_S3", raising=False)
    monkeypatch.setenv("DEPLOY_STATUS", "development")
    store.reset_memory()
    store.reset_s3_client()
    model.clear_cache()
    yield tmp_path
    store.reset_memory()
    model.clear_cache()


class FakeS3:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.puts = []

    def put_object(self, **kwargs):
        if self.fail:
            raise RuntimeError("endpoint unreachable s3://secret-bucket/key")
        self.puts.append(kwargs)


def _files(root, client="emin", kind="events"):
    folder = root / "alert_followup" / "bronze" / client / kind
    return sorted(folder.rglob("*.json")) if folder.exists() else []


def _response(item_id, answer, at, **extra):
    return store.new_event("emin", model.EVENT_RESPONSE, item_id, occurred_at=at, answer=answer, unit="CT-1",
                           actor_role="coddi", actor_user_id="u", **extra)


# --------------------------------------------------------------------------- identity


def test_item_id_is_stable_across_spellings_and_distinct_for_different_things():
    a = model.item_id_for("EMIN", "CT_184", "alerts", "Motor")
    assert a == model.item_id_for("emin", "CT-184", "alerts", " motor ")
    assert len(a) == 16
    assert a != model.item_id_for("emin", "CT-184", "alerts", "Frenos")
    assert a != model.item_id_for("emin", "CT-184", "fleet_history", "Motor")
    assert a != model.item_id_for("emin", "CT-185", "alerts", "Motor")


# --------------------------------------------------------------------------- write path


def test_s3_is_written_before_the_local_mirror_and_the_object_is_one_file(_world):
    s3 = FakeS3()
    event = store.new_event("emin", model.EVENT_RESPONSE, "abc", answer="si")
    result = store.save_event(event, s3_client=s3, mode="s3")
    assert result.ok and result.synced and not result.duplicate
    assert len(s3.puts) == 1
    key = s3.puts[0]["Key"]
    assert key.startswith("MultiTechnique Alerts/alert_followup/bronze/emin/events/dt=")
    assert key.endswith(f"_{event['event_id']}.json")
    files = _files(_world)
    assert len(files) == 1 and files[0].name == key.rsplit("/", 1)[1]
    assert json.loads(files[0].read_text(encoding="utf-8"))["event_id"] == event["event_id"]


def test_when_s3_fails_nothing_is_saved_locally_and_the_caller_is_told(_world):
    s3 = FakeS3(fail=True)
    event = store.new_event("emin", model.EVENT_RESPONSE, "abc", answer="si")
    result = store.save_event(event, s3_client=s3, mode="s3")
    assert not result.ok and result.error == "s3"
    assert "secret-bucket" not in repr(result)             # the exception text is logged, never shown
    assert _files(_world) == []                             # a local-only file is not a save
    assert store.load_events("emin") == []
    # and the same event can be retried once S3 is back
    assert store.save_event(event, s3_client=FakeS3(), mode="s3").ok
    assert len(_files(_world)) == 1


def test_a_development_machine_writes_locally_unless_it_is_told_to_use_s3(_world, monkeypatch):
    assert store.storage_mode() == "local"
    monkeypatch.setenv("ALERT_FOLLOWUP_SYNC_S3", "true")
    assert store.storage_mode() == "s3"
    monkeypatch.delenv("ALERT_FOLLOWUP_SYNC_S3")
    monkeypatch.setenv("DEPLOY_STATUS", "POC")
    assert store.storage_mode() == "s3"                     # production writes S3 by default
    monkeypatch.setenv("DEPLOY_STATUS", "development")
    result = store.save_event(store.new_event("emin", model.EVENT_RESPONSE, "abc", answer="no"))
    assert result.ok and result.mode == "local" and not result.synced
    assert len(_files(_world)) == 1


def test_saving_the_same_event_id_twice_creates_one_file(_world):
    s3 = FakeS3()
    event = store.new_event("emin", model.EVENT_RESPONSE, "abc", answer="si")
    first = store.save_event(event, s3_client=s3, mode="s3")
    again = store.save_event(dict(event), s3_client=s3, mode="s3")
    assert first.ok and again.ok and again.duplicate
    assert len(s3.puts) == 1 and len(_files(_world)) == 1
    store.reset_memory()   # a new process: the file on disk still says it was saved
    assert store.save_event(dict(event), s3_client=s3, mode="s3").duplicate
    assert len(s3.puts) == 1


def test_two_users_saving_at_the_same_time_lose_nothing(_world):
    s3 = FakeS3()
    when = NOW
    one = store.new_event("emin", model.EVENT_RESPONSE, "abc", occurred_at=when, answer="si")
    two = store.new_event("emin", model.EVENT_RESPONSE, "abc", occurred_at=when, answer="no")
    assert store.save_event(one, s3_client=s3, mode="s3").ok and store.save_event(two, s3_client=s3, mode="s3").ok
    assert len(_files(_world)) == 2
    assert {e["answer"] for e in store.load_events("emin")} == {"si", "no"}


def test_events_of_several_days_are_read_back_from_disk_oldest_first(_world):
    """A new process (empty memory) reads every ``dt=`` folder, in date order, not just the newest."""
    days = [NOW - timedelta(days=n) for n in (0, 9, 3)]
    for index, when in enumerate(days):
        assert store.save_event(store.new_event("emin", model.EVENT_RESPONSE, "abc", occurred_at=when, answer="si",
                                                note=str(index)), mode="local").ok
    store.reset_memory()
    assert [e["note"] for e in store.load_events("emin")] == ["1", "2", "0"]
    assert len({p.parent.name for p in _files(_world)}) == 3


def test_a_save_is_visible_at_once_even_when_the_local_mirror_cannot_be_written(_world, monkeypatch):
    monkeypatch.setattr(store, "_write_local", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    event = store.new_event("emin", model.EVENT_RESPONSE, "abc", answer="si")
    assert store.save_event(event, s3_client=FakeS3(), mode="s3").ok
    assert [e["event_id"] for e in store.load_events("emin")] == [event["event_id"]]


def test_malformed_events_and_client_ids_are_refused(_world):
    assert not store.save_event({"event_type": "x"}).ok
    bad = store.new_event("emin", "x", "abc")
    bad["client"] = "../../etc"
    assert not store.save_event(bad).ok
    with pytest.raises(store.FollowupStoreError):
        store.client_root("../x")


def test_delivery_records_hold_unit_and_alert_ids_and_no_addresses(_world):
    store.record_delivery("emin", kind="scheduled", items=[{"unit": "CA-81", "alert_ids": ["A1"]}],
                          period={"start": "2026-12-07", "end": "2026-12-10"})
    (record,) = store.load_deliveries("emin")
    assert record["items"] == [{"unit": "CA-81", "alert_ids": ["A1"]}]
    assert "@" not in json.dumps(record)


def test_a_failing_delivery_record_never_raises(_world, monkeypatch):
    monkeypatch.setattr(store, "save_delivery", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    store.record_delivery("emin", kind="manual", items=[{"unit": "CA-81", "alert_ids": ["A1"]}])   # must not raise


# --------------------------------------------------------------------------- read model


def _detected(item_id="i1", unit="CT-1", source="alerts", system="Motor", classification="alerta", at=NOW,
              evidence=None, client="emin"):
    refs = evidence if evidence is not None else [{"alert_id": "A1", "ts": store.iso(at), "severity": "medium"}]
    return store.new_event(client, model.EVENT_DETECTED, item_id, occurred_at=at, unit=unit, source=source,
                           system=system, classification=classification, title=system, evidence=refs,
                           evidence_at=refs[-1]["ts"] if refs else None)


def test_fold_detects_extends_resolves_and_reopens_keeping_responses():
    events = [
        _detected(),
        store.new_event("emin", model.EVENT_EVIDENCE, "i1", occurred_at=NOW + timedelta(hours=1),
                        evidence=[{"alert_id": "A2", "ts": store.iso(NOW + timedelta(hours=1))}],
                        evidence_at=store.iso(NOW + timedelta(hours=1)), classification="anormal"),
        _response("i1", "si", NOW + timedelta(hours=2), evidence_seen_at=store.iso(NOW + timedelta(hours=1))),
        store.new_event("emin", model.EVENT_RESOLVED, "i1", occurred_at=NOW + timedelta(hours=3), reason="source_cleared"),
    ]
    item = model.fold(events)["i1"]
    assert not item.is_open and item.classification == "anormal" and len(item.evidence) == 2
    assert item.answer == "si" and item.new_evidence == 0
    events.append(store.new_event("emin", model.EVENT_REOPENED, "i1", occurred_at=NOW + timedelta(hours=4),
                                  classification="alerta", evidence=[{"alert_id": "A3", "ts": store.iso(NOW + timedelta(hours=4))}],
                                  evidence_at=store.iso(NOW + timedelta(hours=4))))
    item = model.fold(events)["i1"]
    assert item.is_open and item.answer == "si"          # the old response is still there
    assert item.new_evidence == 1                         # and the badge says something new arrived


def test_a_later_response_supersedes_the_earlier_one_for_display_only():
    events = [_detected(), _response("i1", "en_evaluacion", NOW + timedelta(hours=1)), _response("i1", "si", NOW + timedelta(hours=2))]
    item = model.fold(events)["i1"]
    assert item.answer == "si" and [r["answer"] for r in item.responses] == ["en_evaluacion", "si"]


@pytest.mark.parametrize("answers,expected", [
    (["si", "no", None], "con_accion"),
    (["en_evaluacion", "no", None], "en_evaluacion"),
    (["no", "no"], "no"),
    (["no", None], "sin_respuesta"),
    ([None, None], "sin_respuesta"),
    (["si"], "con_accion"),
])
def test_the_unit_status_follows_the_rollup_rule(answers, expected):
    items = []
    for n, answer in enumerate(answers):
        item = model.Item(f"i{n}", "emin", "CT-1", "alerts", f"S{n}")
        if answer:
            item.responses.append({"answer": answer})
        items.append(item)
    assert model.rollup_status(items) == expected


def _world_events():
    """CT-1: two alerts items, one answered 'si' on 10/12; CT-2: one fleet item unanswered; CT-3: resolved."""
    return [
        _detected("a", "CT-1", "alerts", "Motor", "anormal", NOW - timedelta(days=7)),
        _detected("b", "CT-1", "alerts", "Frenos", "alerta", NOW - timedelta(days=7)),
        _detected("c", "CT-2", "fleet_history", "Seguridad", "alerta", NOW - timedelta(days=7),
                  evidence=[{"week": "2026-W50", "finding_id": 5, "ts": store.iso(NOW - timedelta(days=7))}]),
        _detected("d", "CT-3", "alerts", "Motor", "alerta", NOW - timedelta(days=7)),
        store.new_event("emin", model.EVENT_RESOLVED, "d", occurred_at=NOW - timedelta(days=6), reason="source_cleared"),
        _response("a", "si", NOW - timedelta(days=1), action_taken="cambio de modulo", quality_real_condition="si",
                  quality_clarity="claro"),
        _response("a", "si", NOW, action_taken="cambio de modulo 2"),
    ]


def test_units_are_ordered_by_item_count_then_anormal_then_id():
    rows = model.build_units(model.fold(_world_events()), model.Context("emin"))
    assert [row.unit for row in rows] == ["CT-1", "CT-2"]           # CT-3 is resolved: no open item
    assert rows[0].status == "con_accion" and rows[0].pending == 1 and rows[0].answered == 1
    assert rows[0].classification == "anormal"
    assert model.pending_units(rows) == 2                            # both units have something unanswered


def test_ordering_ties_break_on_classification_then_natural_unit_id():
    events = [_detected("a", "CT-10", system="M", classification="alerta"), _detected("b", "CT-9", system="M", classification="alerta"),
              _detected("c", "CT-11", system="M", classification="anormal")]
    assert [r.unit for r in model.build_units(model.fold(events), model.Context("emin"))] == ["CT-11", "CT-9", "CT-10"]


def test_counts_only_include_the_units_the_viewer_may_see():
    ctx = model.Context("emin", unit_visible=lambda unit: unit != "CT-1")
    rows = model.build_units(model.fold(_world_events()), ctx)
    assert [r.unit for r in rows] == ["CT-2"]
    assert model.summarize(rows)["units"] == 1


def test_summary_figures_are_unit_level_and_add_up():
    rows = model.build_units(model.fold(_world_events()), model.Context("emin"))
    summary = model.summarize(rows)
    assert summary["units"] == 2 and summary["anormal"] == 1 and summary["alerta"] == 1
    assert sum(summary["status"].values()) == summary["units"]
    assert summary["items"] == 3 and summary["items_answered"] == 1 and summary["progress_pct"] == 33
    assert summary["informed"] == 2 and summary["con_accion_pct_of_informed"] == 50


def test_as_of_uses_the_latest_response_on_or_before_the_day_and_deltas_are_the_difference():
    events = _world_events()
    day_before = model.end_of_local_day(date(2026, 12, 9))
    today = model.end_of_local_day(date(2026, 12, 10))
    before = model.summarize(model.build_units(model.fold(events, day_before), model.Context("emin")))
    after = model.summarize(model.build_units(model.fold(events, today), model.Context("emin")))
    assert before["status"]["con_accion"] == 1 and after["status"]["con_accion"] == 1
    assert model.deltas(after, before) == {}                       # nothing changed in the status: no delta
    first = model.end_of_local_day(date(2026, 12, 8))
    earlier = model.summarize(model.build_units(model.fold(events, first), model.Context("emin")))
    assert earlier["status"]["con_accion"] == 0 and earlier["status"]["sin_respuesta"] == 2
    assert model.deltas(before, earlier) == {"con_accion": 1}
    assert model.deltas(before, None) == {}


def test_review_dates_are_the_days_with_a_saved_response_newest_first():
    items = model.fold(_world_events())
    assert model.review_dates(items) == [date(2026, 12, 10), date(2026, 12, 9)]
    assert model.review_dates(items, lambda unit: unit == "CT-2") == []


def test_quality_counts_use_the_latest_response_of_each_item():
    rows = model.build_units(model.fold(_world_events()), model.Context("emin"))
    # the latest response of item "a" has no quality answers, so nothing is counted for it
    assert model.quality_counts(rows)["evaluated"] == 0
    events = _world_events() + [_response("b", "no", NOW + timedelta(minutes=1), quality_real_condition="parcial",
                                          quality_clarity="confuso")]
    quality = model.quality_counts(model.build_units(model.fold(events), model.Context("emin")))
    assert quality["real"]["parcial"] == 1 and quality["clarity"]["confuso"] == 1 and quality["evaluated"] == 1


# --------------------------------------------------------------------------- informed / deliveries


def test_informed_is_platform_visibility_or_an_email_and_the_email_adds_channel_and_date():
    events = [_detected("a", "CT-1", "alerts", "Motor"), _detected("b", "CT-2", "alerts", "Motor", evidence=[{"alert_id": "A9", "ts": store.iso(NOW)}])]
    deliveries = [{"delivery_id": "d1", "client": "emin", "sent_at": store.iso(NOW), "items": [{"unit": "CT_1", "alert_ids": ["A1"]}]}]
    hidden_on_platform = model.Context("emin", platform_visible=lambda item: item.unit != "CT-2", deliveries=deliveries)
    rows = {r.unit: r for r in model.build_units(model.fold(events), hidden_on_platform)}
    assert rows["CT-1"].informed and rows["CT-1"].platform and len(rows["CT-1"].emailed) == 1
    assert not rows["CT-2"].informed                                   # not visible to the client and never e-mailed
    mailed = model.Context("emin", platform_visible=lambda item: False, deliveries=[
        {"delivery_id": "d2", "client": "emin", "sent_at": store.iso(NOW), "items": [{"unit": "CT-2", "alert_ids": ["A9"]}]}])
    rows = {r.unit: r for r in model.build_units(model.fold(events), mailed)}
    assert rows["CT-2"].informed and not rows["CT-2"].platform          # e-mailed only
    assert not rows["CT-1"].informed


def test_other_sources_are_matched_to_emails_by_unit_not_by_alert_id():
    events = [_detected("f", "CT-5", "fleet_history", "Seguridad", evidence=[{"week": "2026-W50", "finding_id": 1, "ts": store.iso(NOW)}])]
    mail = [{"delivery_id": "d", "client": "emin", "sent_at": store.iso(NOW), "report": "fleet_critical",
             "items": [{"unit": "CT-5", "alert_ids": []}]}]
    rows = model.build_units(model.fold(events), model.Context("emin", platform_visible=lambda i: False, deliveries=mail))
    assert rows[0].informed and rows[0].emailed
    summary_mail = [{"delivery_id": "e", "client": "emin", "sent_at": store.iso(NOW), "items": [{"unit": "CT-5", "alert_ids": ["A1"]}]}]
    rows = model.build_units(model.fold(events), model.Context("emin", platform_visible=lambda i: False, deliveries=summary_mail))
    assert not rows[0].informed            # an alert summary that listed CT-5 alerts says nothing about a fleet finding

"""Seguimiento de alertas, data pipeline (spec_seguimiento_alertas_data_pipeline.md): adapters, the diff table, deterministic
ids, the resolve guard, backfill = incremental, the S3 rules (S3 first, outbox, additive pull, verify, lock) and the schedule.

Everything runs over a temp data root and a stub S3 client; the sources are injected as the in-memory holders the readers
build, so no test reads the developer's real ``data/`` folder.
"""

from __future__ import annotations

import io
import json
import threading
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from src.data import alert_followup_config as config
from src.data import alert_followup_job as job
from src.data import alert_followup_model as model
from src.data import alert_followup_pipeline as pipeline
from src.data import alert_followup_runner as runner
from src.data import alert_followup_s3 as s3mod
from src.data import alert_followup_sources as sources_mod
from src.data import alert_followup_store as store
from src.data import partition_scheduler as ps

UTC = timezone.utc
# Friday 11 December 2026, 15:15 in Santiago (UTC-3 in summer).
NOW = datetime(2026, 12, 11, 18, 15, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _world(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("ALERT_FOLLOWUP_S3_BUCKET", "test-bucket")
    monkeypatch.setenv("ALERT_PARTITIONS_STATE_DIR", str(tmp_path / "state"))
    for name in ("ALERT_FOLLOWUP_SYNC_S3", "ALERT_FOLLOWUP_TIMES", "ALERT_FOLLOWUP_DAYS", "ALERT_FOLLOWUP_SCHEDULER_ENABLED",
                 "ALERT_FOLLOWUP_CLIENTS", "ALERT_FOLLOWUP_S3_PREFIX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEPLOY_STATUS", "development")
    store.reset_memory()
    store.reset_s3_client()
    model.clear_cache()
    config.reset_cache()
    yield tmp_path
    store.reset_memory()
    model.clear_cache()


# --------------------------------------------------------------------------- builders


def ts(day: int, hour: int = 12, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, 0, tzinfo=UTC)


def alerts_data(rows) -> pipeline.AlertsData:
    """rows: (unit, sistema, alert_id, when, componente). ``when`` is a UTC datetime."""
    frame = pd.DataFrame([{
        "unit": model.normalize_unit_id(unit), "ukey": sources_mod.unit_key(unit), "system": system, "alert_id": alert_id,
        "ts": pd.Timestamp(when.replace(tzinfo=None)), "trigger": "Anomalía", "variable": "Temp", "subsistema": "Sub",
        "componente": component, "mensaje": f"mensaje de {alert_id}",
    } for unit, system, alert_id, when, component in rows], columns=list(sources_mod.ALERT_COLUMNS))
    return pipeline.AlertsData(frame, newest=frame["ts"].max() if len(frame) else None)


def fleet_report(levels: dict, week="2026-W50", cutoff="2026-12-09") -> dict:
    return {
        "cutoff": {"week": week, "cutoff": cutoff},
        "condition_model": {"rows": [{"unit": unit, "current": {"level": level, "points": 20}} for unit, level in levels.items()]},
        "rows": [{"unit": unit, "scoring_review": {"finding_id": 100 + i}} for i, unit in enumerate(levels)],
        "units": {unit: {"headline": [7], "records": [{"id": 7, "description": f"Falla en {unit}"}]} for unit in levels},
    }


def fleet_data(*runs) -> pipeline.FleetHistoryData:
    """runs: (published_at, week, report)"""
    return pipeline.FleetHistoryData([pipeline.FleetRun(published, week, report) for published, week, report in runs])


def predictive_data(component="motor", snapshots=()) -> pipeline.PredictiveData:
    """snapshots: (week, cutoff datetime, [(unit, estado, ranking, delta, fecha)])"""
    data = pipeline.PredictiveData(components=(component,))
    data.snapshots[component] = [
        pipeline.Snapshot(week, cutoff, pd.DataFrame([
            {"Unit": unit, "Fecha": pd.Timestamp(fecha), "estado": estado, "estado_previo": "normal", "ranking": ranking,
             "delta_ranking": delta, "peor_modo": "blowby_risk"} for unit, estado, ranking, delta, fecha in rows]))
        for week, cutoff, rows in snapshots]
    return data


def items_of(events, cutoff=None):
    return model.fold(sorted(events, key=lambda e: (e["occurred_at"], e["event_id"])), cutoff)


# --------------------------------------------------------------------------- a stub S3


class ClientError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}


class ParamValidationError(Exception):
    pass


class FakeS3:
    """An in-memory bucket: conditional puts, a page size of 2 (so pagination is exercised), failure switches."""

    def __init__(self):
        self.objects: dict = {}
        self.puts: list = []
        self.fail_event_puts = False
        self.conditional = True
        self.hidden: set = set()           # keys the listing does not show (a missing object)

    def put_object(self, Bucket, Key, Body, ContentType=None, IfNoneMatch=None, **kwargs):
        if IfNoneMatch is not None and not self.conditional:
            raise ParamValidationError("unknown parameter IfNoneMatch")
        if self.fail_event_puts and "/events/" in Key:
            raise ClientError("InternalError", 500)
        if IfNoneMatch == "*" and Key in self.objects:
            raise ClientError("PreconditionFailed", 412)
        self.objects[Key] = bytes(Body)
        self.puts.append(Key)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError("NoSuchKey", 404)
        return {"Body": io.BytesIO(self.objects[Key])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None, **kwargs):
        import hashlib

        keys = sorted(k for k in self.objects if k.startswith(Prefix) and k not in self.hidden)
        start = int(ContinuationToken or 0)
        page = keys[start:start + 2]
        more = start + 2 < len(keys)
        return {"Contents": [{"Key": k, "Size": len(self.objects[k]), "ETag": f'"{hashlib.md5(self.objects[k]).hexdigest()}"'} for k in page],
                "IsTruncated": more, "NextContinuationToken": str(start + 2) if more else None}

    def event_keys(self, client="emin"):
        return sorted(k for k in self.objects if f"/bronze/{client}/events/" in k)


def opts(**kwargs) -> runner.RunOptions:
    base = dict(clients=["emin"], now=NOW, allow_stale=True, retry_delays=(0, 0, 0), sleep=lambda s: None)
    base.update(kwargs)
    return runner.RunOptions(**base)


def emin_data(alerts=None, fleet=None):
    return {"emin": {"alerts": alerts if alerts is not None else alerts_data([]),
                     "fleet_history": fleet if fleet is not None else fleet_data()}}


def event_files(root, client="emin"):
    folder = root / "data" / "alert_followup" / "bronze" / client / "events"
    return sorted(folder.rglob("*.json")) if folder.exists() else []


# --------------------------------------------------------------------------- adapter: alerts


def test_an_alert_reference_carries_the_message_cut_to_the_detail_length():
    data = alerts_data([("CT-1", "Motor", "A1", ts(10), "Turbo")])
    data.frame.loc[:, "mensaje"] = "Presión de aceite baja   " + "x" * 400
    ref = pipeline.alerts_at(data, NOW).candidates[0].evidence[0]
    assert ref["detail"].startswith("Presión de aceite baja x") and len(ref["detail"]) <= pipeline.EVIDENCE_DETAIL_CHARS


def test_the_alerts_adapter_makes_one_candidate_per_unit_and_sistema_with_one_ref_per_alert():
    data = alerts_data([("CT-1", "Motor", "A1", ts(10), "Turbo"), ("CT-1", "Motor", "A2", ts(10, 14), "Bomba"),
                        ("CT-1", "Frenos", "A3", ts(9), "Disco"), ("CT_2", "Motor", "A4", ts(8), "Turbo")])
    result = pipeline.alerts_at(data, NOW)
    by = {(c.unit, c.system): c for c in result.candidates}
    assert set(by) == {("CT-1", "Motor"), ("CT-1", "Frenos"), ("CT-2", "Motor")}      # CT_2 is CT-2
    motor = by[("CT-1", "Motor")]
    assert [ref["alert_id"] for ref in motor.evidence] == ["A1", "A2"]
    assert set(motor.evidence[0]) == {"alert_id", "ts", "trigger", "variable", "sistema", "subsistema", "componente", "detail"}
    assert motor.evidence_at == motor.evidence[-1]["ts"] and motor.title == "Motor"
    assert motor.summary.startswith("2 alertas en Motor (últimos 30 días); última 10/12")
    assert motor.summary.endswith("mensaje de A2")                      # the newest message, second line
    assert by[("CT-1", "Frenos")].summary.startswith("1 alerta en Frenos")
    assert result.data_as_of == store.iso(ts(10, 14))


def test_the_alerts_adapter_only_sees_the_window_up_to_t():
    data = alerts_data([("CT-1", "Motor", "OLD", ts(11, 12, month=10), "x"),         # more than 30 days before T
                        ("CT-1", "Motor", "IN", ts(1), "x"),
                        ("CT-1", "Motor", "LATER", datetime(2026, 12, 12, 1, tzinfo=UTC), "x")])   # after T
    (candidate,) = pipeline.alerts_at(data, NOW).candidates
    assert [ref["alert_id"] for ref in candidate.evidence] == ["IN"]
    assert pipeline.alerts_at(data, ts(1, 11)).candidates == []                      # nothing yet at 11:00 on the 1st


def test_every_item_of_a_unit_shares_the_unit_status_from_the_criticality_score():
    from config.estado_rules import ALERTS_ALERTA_MAX_SCORE

    # 8 alerts in 2 components: 8 x (1 + 0.5 x 2) = 16 > 15 -> Anormal. The other unit: 3 x 1.5 = 4.5 -> Alerta.
    heavy = [("CT-1", "Motor" if i % 2 else "Frenos", f"H{i}", ts(5 + i // 4, 10 + i), "Turbo" if i % 2 else "Disco") for i in range(8)]
    light = [("CT-2", "Motor", f"L{i}", ts(6, 10 + i), "Turbo") for i in range(3)]
    result = pipeline.alerts_at(alerts_data(heavy + light), NOW)
    classes = {(c.unit, c.system): c.classification for c in result.candidates}
    assert classes[("CT-1", "Motor")] == classes[("CT-1", "Frenos")] == "anormal"
    assert classes[("CT-2", "Motor")] == "alerta"
    assert 16 > ALERTS_ALERTA_MAX_SCORE


def test_the_score_with_an_explicit_now_is_the_general_tabs_and_without_it_nothing_changed():
    from src.data.fleet_status import calculate_alert_criticality_score

    now = datetime(2026, 12, 11, 18, 0)
    frame = pd.DataFrame({"UnitId": ["CT-1"] * 9 + ["CT-2"], "componente": ["a", "b", "c"] * 3 + ["a"],
                          "Timestamp": [now - timedelta(days=2)] * 9 + [now - timedelta(days=40)]})
    explicit = calculate_alert_criticality_score(frame, now=now)
    assert list(explicit["equipo"]) == ["CT-1"] and explicit["status"].iloc[0] == "Crítico"      # 9 x 2.5 = 22.5; CT-2 is 40 days old
    assert pipeline.alerts_status_at(
        pd.DataFrame({"ukey": ["CT-1"] * 9, "componente": ["a", "b", "c"] * 3, "ts": [pd.Timestamp(now - timedelta(days=2))] * 9}),
        now.replace(tzinfo=UTC)) == {"CT-1": "anormal"}
    recent = pd.DataFrame({"UnitId": ["CT-3"], "componente": ["a"], "Timestamp": [datetime.now() - timedelta(hours=1)]})
    assert list(calculate_alert_criticality_score(recent)["equipo"]) == ["CT-3"]               # the default is the wall clock


# --------------------------------------------------------------------------- adapter: fleet history


def test_the_fleet_history_adapter_maps_critical_and_alert_only_from_the_newest_delivery_published_by_t():
    old = fleet_report({"BULL-1": "critical", "BULL-2": "alert", "BULL-3": "monitor", "BULL-4": "clear"}, "2026-W48", "2026-11-25")
    new = fleet_report({"BULL-1": "alert", "BULL-2": "critical", "BULL-3": "critical"}, "2026-W50", "2026-12-09")
    data = fleet_data((ts(27, 22, 11), "2026-W48", old), (ts(10, 18), "2026-W50", new))
    before = pipeline.fleet_history_at(data, ts(9))
    assert {(c.unit, c.classification) for c in before.candidates} == {("BULL-1", "anormal"), ("BULL-2", "alerta")}   # monitor / clear: none
    after = pipeline.fleet_history_at(data, NOW)
    assert {(c.unit, c.classification) for c in after.candidates} == {("BULL-1", "alerta"), ("BULL-2", "anormal"), ("BULL-3", "anormal")}
    candidate = next(c for c in after.candidates if c.unit == "BULL-2")
    assert candidate.system == "Histórico de flota" and candidate.title == "Histórico de flota · semana 2026-W50"
    assert candidate.summary == "Falla en BULL-2. Nivel Crítico"
    ref = candidate.evidence[0]
    assert (ref["week"], ref["level"], ref["points"], ref["cutoff"]) == ("2026-W50", "critical", 20, "2026-12-09") and ref["finding_id"] == 101
    assert candidate.evidence_at == store.iso(model.end_of_local_day(date(2026, 12, 9)))


def test_a_fleet_history_source_that_cannot_be_read_is_failed_and_no_delivery_yet_is_not_available():
    assert pipeline.fleet_history_at(fleet_data(), NOW).status == pipeline.NOT_AVAILABLE
    assert pipeline.fleet_history_at(fleet_data((ts(10), "2026-W50", fleet_report({"B-1": "alert"}))), ts(9)).status == pipeline.NOT_AVAILABLE
    broken = pipeline.FleetHistoryData([pipeline.FleetRun(ts(10), "2026-W50", None, "InvalidHistoricalBundle: file missing")])
    assert pipeline.fleet_history_at(broken, NOW).status == pipeline.FAILED
    no_model = fleet_report({"B-1": "alert"})
    no_model["condition_model"] = None
    assert pipeline.fleet_history_at(fleet_data((ts(10), "2026-W50", no_model)), NOW).status == pipeline.FAILED
    assert pipeline.fleet_history_at(pipeline.FleetHistoryData(error="no delivery synced"), NOW).status == pipeline.FAILED


# --------------------------------------------------------------------------- adapter: predictive


def test_the_predictive_adapter_uses_the_newest_snapshot_at_or_before_t_and_writes_the_spec_summary():
    older = ("2026-W48", model.end_of_local_day(date(2026, 11, 29)), [("CA-1", "alerta", 18.4, 2.0, "2026-11-29"), ("CA-2", "normal", 5.0, 0.0, "2026-11-29")])
    newer = ("2026-W49", model.end_of_local_day(date(2026, 12, 6)), [("CA-1", "anormal", 35.2, 16.8, "2026-12-06"), ("CA-2", "normal", 6.0, 1.0, "2026-12-06")])
    data = predictive_data("motor", [older, newer])
    at_old = pipeline.predictive_at(data, ts(3))
    assert [(c.unit, c.classification) for c in at_old.candidates] == [("CA-1", "alerta")]
    at_new = pipeline.predictive_at(data, NOW)
    (candidate,) = at_new.candidates
    assert (candidate.unit, candidate.system, candidate.classification, candidate.title) == ("CA-1", "motor", "anormal", "Blowby Risk")
    assert candidate.summary == "Blowby Risk en Anormal. Ranking 35 (+16.8 vs semana anterior)"
    ref = candidate.evidence[0]
    assert (ref["component"], ref["fecha"], ref["estado"], ref["snapshot_week"], ref["ranking"], ref["delta_ranking"]) == \
        ("motor", "2026-12-06", "anormal", "2026-W49", 35.2, 16.8)
    assert model.evidence_key("predictive", ref) == "p|motor|2026-12-06"


def test_a_predictive_component_without_data_is_not_available_not_an_error_and_is_never_resolved():
    assert pipeline.predictive_at(predictive_data("motor", []), NOW).status == pipeline.NOT_AVAILABLE
    data = predictive_data("motor", [("2026-W49", ts(7), [("CA-1", "alerta", 10.0, 1.0, "2026-12-06")])])
    data.components = ("motor", "transmision")
    result = pipeline.predictive_at(data, NOW)
    assert result.status == pipeline.OK and result.protected_systems == {"transmision"}
    broken = pipeline.PredictiveData(components=("motor",), errors={"motor": "OSError: parquet corrupto"})
    assert pipeline.predictive_at(broken, NOW).status == pipeline.FAILED


# --------------------------------------------------------------------------- the diff table (§2.4.1)


def cand(unit="CT-1", system="Motor", classification="alerta", alert="A1", at=ts(10), summary="s"):
    ref = {"alert_id": alert, "ts": store.iso(at)}
    return pipeline.Candidate(unit, system, classification, system, summary, [ref], ref["ts"])


def reconcile(candidates, items=None, status=pipeline.OK, source="alerts", at=NOW, key="2026-12-11", protected=()):
    result = pipeline.SourceResult(status, candidates, protected_systems=set(protected))
    return pipeline.reconcile("emin", source, result, items or {}, at, key)


def kinds(events):
    return [event["event_type"] for event in events]


def test_diff_no_item_and_a_candidate_is_detected_with_its_summary_and_evidence():
    (event,) = reconcile([cand(summary="2 alertas")])
    assert event["event_type"] == "item_detected" and event["summary"] == "2 alertas" and event["occurred_at"] == store.iso(NOW)
    assert event["evidence"][0]["alert_id"] == "A1" and event["classification"] == "alerta" and event["source"] == "alerts"


def test_diff_an_open_item_with_new_refs_gets_only_the_new_refs_and_carries_the_classification():
    items = items_of(reconcile([cand()]))
    (event,) = reconcile([pipeline.Candidate("CT-1", "Motor", "anormal", "Motor", "now 2", [
        {"alert_id": "A1", "ts": store.iso(ts(10))}, {"alert_id": "A2", "ts": store.iso(ts(11))}], store.iso(ts(11)))], items)
    assert event["event_type"] == "item_evidence_added" and [r["alert_id"] for r in event["evidence"]] == ["A2"]
    assert event["classification"] == "anormal" and event["summary"] == "now 2" and event["evidence_at"] == store.iso(ts(11))


def test_diff_a_classification_change_without_new_evidence_is_a_reclassification_and_nothing_else_is_nothing():
    items = items_of(reconcile([cand()]))
    (event,) = reconcile([cand(classification="anormal", summary="changed")], items)
    assert event["event_type"] == "item_reclassified" and (event["from"], event["to"], event["summary"]) == ("alerta", "anormal", "changed")
    assert reconcile([cand()], items) == []                                    # same refs, same classification: nothing
    reclassified = items_of(reconcile([cand()]) + [event])
    assert next(iter(reclassified.values())).classification == "anormal"


def test_diff_an_open_item_the_source_no_longer_flags_is_resolved_with_the_reason_of_its_source():
    items = items_of(reconcile([cand()]))
    (event,) = reconcile([], items)
    assert event["event_type"] == "item_resolved" and event["reason"] == "source_cleared"
    fleet = pipeline.Candidate("BULL-1", "Histórico de flota", "anormal", "t", "s", [{"week": "w", "finding_id": 1, "ts": store.iso(ts(9))}], store.iso(ts(9)))
    fleet_items = items_of(reconcile([fleet], source="fleet_history"))
    assert reconcile([], fleet_items, source="fleet_history")[0]["reason"] == "source_normal"
    assert reconcile([], items_of(reconcile([cand()])) | {}, source="predictive") == []        # an item of another source is not touched


def test_diff_a_source_that_failed_or_is_not_available_resolves_nothing():
    items = items_of(reconcile([cand()]))
    for status in (pipeline.FAILED, pipeline.NOT_AVAILABLE):
        assert reconcile([], items, status=status) == []


def test_diff_a_resolved_item_that_is_flagged_again_is_reopened_and_a_resolved_one_that_is_not_stays_quiet():
    detected = reconcile([cand()])
    resolved = detected + reconcile([], items_of(detected), at=ts(12))
    items = items_of(resolved)
    assert not next(iter(items.values())).is_open
    assert reconcile([], items, at=ts(13)) == []                                # resolved + none: nothing
    (event,) = reconcile([cand(alert="A9", at=ts(12, 20))], items, at=ts(13))
    assert event["event_type"] == "item_reopened" and event["item_id"] == detected[0]["item_id"]
    assert [r["alert_id"] for r in event["evidence"]] == ["A9"]
    again = items_of(resolved + [event])
    assert next(iter(again.values())).is_open and len(next(iter(again.values())).evidence) == 2


def test_diff_protected_systems_of_a_good_source_are_never_resolved():
    items = items_of(reconcile([cand(system="motor"), cand(system="transmision")], source="predictive"))
    events = reconcile([], items, source="predictive", protected={"transmision"})
    assert [items[e["item_id"]].system for e in events] == ["motor"]


def test_the_reader_ignores_unknown_event_types_and_a_second_detection_of_the_same_item():
    first = reconcile([cand()])[0]
    duplicate = {**first, "event_id": "dup-0000000000", "occurred_at": store.iso(ts(12)), "classification": "anormal",
                 "evidence": first["evidence"] + [{"alert_id": "A2", "ts": store.iso(ts(11))}]}
    future = {"event_id": "future-0000000", "event_type": "item_something_new", "client": "emin", "item_id": first["item_id"],
             "occurred_at": store.iso(ts(12, 5))}
    item = next(iter(items_of([first, duplicate, future]).values()))
    assert item.is_open and item.detected_at == first["occurred_at"]                                     # the first detection stands as THE detection
    assert item.classification == "anormal" and [r["alert_id"] for r in item.evidence] == ["A1", "A2"]   # what it says that is newer is kept
    resolved = {**first, "event_id": "res-000000000", "event_type": "item_resolved", "occurred_at": store.iso(NOW + timedelta(hours=1))}
    assert not next(iter(items_of([first, resolved, duplicate]).values())).is_open                       # a duplicate never reopens an item


# --------------------------------------------------------------------------- deterministic ids


def test_event_ids_are_deterministic_for_the_same_step_and_differ_across_steps_types_and_evidence():
    first = reconcile([cand()])[0]
    assert first["event_id"] == reconcile([cand()])[0]["event_id"]
    assert len(first["event_id"]) == 40 and store._EVENT_ID.match(first["event_id"])
    assert first["event_id"] != reconcile([cand()], key="2026-12-10")[0]["event_id"]
    assert first["event_id"] != reconcile([cand(alert="A2")])[0]["event_id"]
    assert first["event_id"] != reconcile([cand(unit="CT-2")])[0]["event_id"]
    a = pipeline.event_id_for("emin", "i", "item_detected", "k", ["b", "a"])
    assert a == pipeline.event_id_for("emin", "i", "item_detected", "k", ["a", "b"])           # the evidence order does not matter


# --------------------------------------------------------------------------- the resolve guard


def open_alert_items(count):
    events = reconcile([cand(unit=f"CT-{i}", alert=f"A{i}") for i in range(count)])
    return items_of(events)


def test_the_guard_holds_back_a_mass_resolution_and_the_force_flag_lifts_it():
    items = open_alert_items(6)
    data = {"alerts": alerts_data([])}                  # a good, empty read: "everything cleared"
    step = pipeline.run_as_of("emin", NOW, data, items, step_key="k", sources=["alerts"])
    assert step.events == [] and step.sources["alerts"].status == pipeline.GUARDED and step.sources["alerts"].held_back == 6
    forced = pipeline.run_as_of("emin", NOW, data, items, step_key="k", sources=["alerts"], force_resolve=True)
    assert kinds(forced.events) == ["item_resolved"] * 6 and forced.sources["alerts"].status == pipeline.OK


def test_the_guard_does_not_trip_below_five_items_or_below_half_of_them():
    few = pipeline.run_as_of("emin", NOW, {"alerts": alerts_data([])}, open_alert_items(4), step_key="k", sources=["alerts"])
    assert kinds(few.events) == ["item_resolved"] * 4 and few.sources["alerts"].status == pipeline.OK
    items = open_alert_items(12)
    keep = [(f"CT-{i}", "Motor", f"A{i}", ts(10), "x") for i in range(6, 12)]                # 6 of 12 resolved = exactly half...
    half = pipeline.run_as_of("emin", NOW, {"alerts": alerts_data(keep)}, items, step_key="k", sources=["alerts"])
    assert half.sources["alerts"].status == pipeline.GUARDED                                   # ...which trips it (>= 50 %)
    most = [(f"CT-{i}", "Motor", f"A{i}", ts(10), "x") for i in range(3, 12)]                  # 3 of 12 resolved
    assert kinds(pipeline.run_as_of("emin", NOW, {"alerts": alerts_data(most)}, items, step_key="k", sources=["alerts"]).events) == ["item_resolved"] * 3


def test_a_source_that_raises_or_fails_creates_no_resolution_and_the_others_still_run(monkeypatch):
    items = open_alert_items(3)
    monkeypatch.setitem(pipeline.ADAPTERS, "fleet_history", lambda data, as_of: (_ for _ in ()).throw(RuntimeError("boom")))
    step = pipeline.run_as_of("emin", NOW, {"alerts": pipeline.AlertsData(error="no partitions"), "fleet_history": None}, items,
                              step_key="k", sources=["alerts", "fleet_history"])
    assert step.events == []
    assert step.sources["alerts"].status == pipeline.FAILED and step.sources["fleet_history"].status == pipeline.FAILED
    assert "RuntimeError" in step.sources["fleet_history"].error


# --------------------------------------------------------------------------- runner: steps, local writes, backfill = incremental


def history():
    rows = [("CT-1", "Motor", "A1", ts(1), "Turbo"), ("CT-1", "Motor", "A2", ts(6), "Turbo"), ("CT-2", "Frenos", "B1", ts(5), "Disco"),
            ("CT-2", "Frenos", "B2", ts(9), "Disco"), ("CT-3", "Motor", "C1", ts(2), "Turbo")]
    fleet = fleet_data((ts(27, 22, 11), "2026-W48", fleet_report({"BULL-1": "critical", "BULL-2": "alert"}, "2026-W48", "2026-11-25")),
                       (ts(10, 18), "2026-W50", fleet_report({"BULL-1": "alert"}, "2026-W50", "2026-12-09")))
    return emin_data(alerts_data(rows), fleet)


def test_plan_steps_replays_each_local_day_as_of_its_end_and_today_as_of_now():
    steps = runner.plan_steps("backfill", NOW, 3)
    assert [key for _, key in steps] == ["2026-12-09", "2026-12-10", "2026-12-11"]
    assert steps[0][0] == model.end_of_local_day(date(2026, 12, 9)) and steps[2][0] == NOW
    assert runner.plan_steps("backfill", NOW, 2, date(2026, 12, 5))[-1] == (model.end_of_local_day(date(2026, 12, 5)), "2026-12-05")
    assert runner.plan_steps("incremental", NOW + timedelta(seconds=42)) == [(NOW, "2026-12-11T15:15")]


def test_a_backfill_writes_the_history_oldest_first_and_an_immediate_incremental_run_emits_nothing(_world):
    report = runner.run(opts(mode="backfill", days=14), data_by_client=history())
    info = report.result["clients"]["emin"]
    assert report.exit_code == 0 and info["status"] == "ok" and report.result["s3"] == "off"
    assert info["events"]["item_detected"] > 0 and info["events"]["item_resolved"] >= 1     # BULL-2 left the delivery
    files = event_files(_world)
    assert len(files) == sum(info["events"].values())
    days = sorted({f.parent.name for f in files})
    assert days[0] < days[-1] and all(d.startswith("dt=2026-1") for d in days)             # spread over the replayed days
    again = runner.run(opts(mode="incremental", now=NOW + timedelta(minutes=5)), data_by_client=history())
    assert sum(again.result["clients"]["emin"]["events"].values()) == 0 and again.exit_code == 0
    repeat = runner.run(opts(mode="backfill", days=14), data_by_client=history())
    assert sum(repeat.result["clients"]["emin"]["events"].values()) == 0                   # same or another run: 0 new objects
    assert len(event_files(_world)) == len(files)


def test_the_replay_of_a_day_gives_that_days_state_and_the_open_items_match_the_sources_now(_world):
    runner.run(opts(mode="backfill", days=14), data_by_client=history())
    events = store.load_events("emin")
    now_items = {i.item_id: i for i in model.fold(events).values() if i.is_open}
    assert {(i.unit, i.source) for i in now_items.values()} == {("CT-1", "alerts"), ("CT-2", "alerts"), ("CT-3", "alerts"), ("BULL-1", "fleet_history")}
    on_the_5th = [i for i in model.fold(events, model.end_of_local_day(date(2026, 12, 5))).values() if i.is_open]
    assert {i.unit for i in on_the_5th} == {"CT-1", "CT-2", "CT-3", "BULL-1", "BULL-2"}    # BULL-2 was still flagged on the 5th
    assert all(e["event_type"] != "response_saved" for e in events)


def folded(events):
    return {item_id: (item.unit, item.source, item.system, item.classification, item.is_open, item.detected_at, item.resolved_at,
                      sorted(model.evidence_key(item.source, ref) for ref in item.evidence), item.summary)
            for item_id, item in model.fold(sorted(events, key=lambda e: (e["occurred_at"], e["event_id"]))).items()}


def test_two_partial_backfills_leave_the_same_items_as_one_full_backfill(_world, monkeypatch):
    """The LOG of a late partial run may hold a detection the full run dated earlier (a different step, so a different id);
    the read model treats a second detection of a known item as a no-op (spec §2.4.7), so the ITEMS are what must match."""
    runner.run(opts(mode="backfill", days=8), data_by_client=history())
    full = folded(store.load_events("emin"))
    assert full
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(_world / "second"))
    store.reset_memory()
    model.clear_cache()
    runner.run(opts(mode="backfill", days=3), data_by_client=history())
    runner.run(opts(mode="backfill", days=8), data_by_client=history())
    assert folded(store.load_events("emin")) == full
    runner.run(opts(mode="backfill", days=8), data_by_client=history())                         # and a repeat adds nothing
    assert folded(store.load_events("emin")) == full


def test_a_repeated_step_overwrites_the_same_object_instead_of_adding_one(_world):
    runner.run(opts(mode="incremental"), data_by_client=history())
    names = [f.name for f in event_files(_world)]
    runner.run(opts(mode="incremental"), data_by_client=history())
    assert [f.name for f in event_files(_world)] == names


def test_a_failed_source_stops_nothing_else_and_makes_the_run_exit_1(_world):
    data = history()
    data["emin"]["fleet_history"] = pipeline.FleetHistoryData(error="no delivery synced")
    report = runner.run(opts(mode="backfill", days=5), data_by_client=data)
    info = report.result["clients"]["emin"]
    assert report.exit_code == 1 and info["status"] == "failed" and event_files(_world) == []     # a backfill stops at the preflight
    assert "fleet_history" in info["error"]
    report = runner.run(opts(mode="incremental"), data_by_client=data)                             # the hourly run goes on with the rest
    info = report.result["clients"]["emin"]
    assert report.exit_code == 1 and info["status"] == "failed"
    assert info["sources"]["fleet_history"]["status"] == "failed" and info["sources"]["alerts"]["status"] == "ok"
    assert info["events"]["item_detected"] > 0                                  # alerts were still written
    assert info["events"]["item_resolved"] == 0


def test_a_guarded_source_exits_1_and_a_forced_run_resolves(_world):
    rows = [(f"CT-{i}", "Motor", f"A{i}", ts(1, 10 + i), "x") for i in range(6)]
    runner.run(opts(mode="incremental", now=ts(5)), data_by_client=emin_data(alerts_data(rows)))
    nothing = emin_data(alerts_data([("CT-0", "Motor", "Z", ts(1, 9, 9), "x")]))               # a good read with no alert in the window
    held = runner.run(opts(mode="incremental", now=ts(20)), data_by_client=nothing)
    assert held.exit_code == 1 and held.result["clients"]["emin"]["status"] == "guarded"
    assert held.result["clients"]["emin"]["sources"]["alerts"]["held_back"] == 6
    forced = runner.run(opts(mode="incremental", now=ts(21), force_resolve=True), data_by_client=nothing)
    assert forced.exit_code == 0 and forced.result["clients"]["emin"]["events"]["item_resolved"] == 6


# --------------------------------------------------------------------------- preflight


def test_preflight_reports_each_source_and_a_backfill_stops_on_old_data_unless_allowed(_world):
    old = emin_data(alerts_data([("CT-1", "Motor", "A1", ts(1), "x")]), history()["emin"]["fleet_history"])
    stopped = runner.run(opts(mode="backfill", days=5, allow_stale=False), data_by_client=old)
    info = stopped.result["clients"]["emin"]
    assert stopped.exit_code == 1 and info["status"] == "failed" and "10.3 days old (limit 3)" in info["error"]
    assert info["preflight"]["alerts"]["rows"] == 1 and info["preflight"]["alerts"]["limit_days"] == 3
    assert info["preflight"]["fleet_history"]["limit_days"] == 10 and info["preflight"]["fleet_history"]["problem"] == ""     # weekly source
    assert event_files(_world) == []                                                        # it stopped before writing anything
    allowed = runner.run(opts(mode="backfill", days=5, allow_stale=True), data_by_client=old)
    assert allowed.exit_code == 0 and event_files(_world)
    only = runner.run(opts(mode="preflight", allow_stale=False), data_by_client=old)
    assert only.exit_code == 1 and sum(only.result["clients"]["emin"]["events"].values()) == 0


def test_preflight_treats_a_missing_source_as_a_problem():
    missing = emin_data(pipeline.AlertsData(error="the client has no alert partitions to read"))
    report = runner.run(opts(mode="preflight"), data_by_client=missing)
    assert report.exit_code == 1 and "emin/alerts: failed" in report.result["clients"]["emin"]["error"]


# --------------------------------------------------------------------------- S3


def synced(**kwargs):
    fake = kwargs.pop("s3", None) or FakeS3()
    return fake, opts(sync_s3=True, s3_client=fake, **kwargs)


def test_with_sync_every_event_is_in_s3_before_it_counts_and_the_verify_matches(_world):
    fake, options = synced(mode="backfill", days=6)
    report = runner.run(options, data_by_client=history())
    info = report.result["clients"]["emin"]
    assert report.exit_code == 0 and report.result["s3"] == "on" and info["s3_failed"] == 0
    assert info["verify"]["missing_in_s3"] == 0 and info["verify"]["local_files"] == info["verify"]["s3_files"] == len(event_files(_world))
    keys = fake.event_keys()
    assert keys and all(k.startswith("MultiTechnique Alerts/alert_followup/bronze/emin/events/dt=") for k in keys)
    assert sorted(k.rsplit("/", 1)[1] for k in keys) == sorted(f.name for f in event_files(_world))
    assert fake.objects["MultiTechnique Alerts/alert_followup/bronze/emin/events/" + "dt=" + keys[0].split("dt=")[1]] == \
        next(f for f in event_files(_world) if f.name == keys[0].rsplit("/", 1)[1]).read_bytes()          # the same bytes
    assert "locks/alert_followup/emin.json" not in fake.objects                                         # released at the end


def test_without_sync_nothing_goes_to_s3_and_the_result_says_local_only(_world):
    fake = FakeS3()
    report = runner.run(opts(mode="backfill", days=4, s3_client=fake), data_by_client=history())
    assert report.result["s3"] == "off" and fake.puts == [] and report.exit_code == 0 and event_files(_world)


def test_a_failed_put_keeps_the_local_file_exits_2_and_the_next_runs_outbox_sweep_uploads_it(_world):
    fake = FakeS3()
    fake.fail_event_puts = True
    first = runner.run(opts(sync_s3=True, s3_client=fake, mode="incremental"), data_by_client=history())
    info = first.result["clients"]["emin"]
    assert first.exit_code == 2 and info["s3_failed"] > 0 and fake.event_keys() == []
    local = event_files(_world)
    assert len(local) == info["s3_failed"] and local                                  # the files are on disk, waiting
    fake.fail_event_puts = False
    second = runner.run(opts(sync_s3=True, s3_client=fake, mode="incremental", now=NOW + timedelta(minutes=5)), data_by_client=history())
    assert second.exit_code == 0 and second.result["clients"]["emin"]["outbox"]["uploaded"] == len(local)
    assert sorted(k.rsplit("/", 1)[1] for k in fake.event_keys()) == sorted(f.name for f in event_files(_world))
    assert sum(second.result["clients"]["emin"]["events"].values()) == 0              # nothing was recomputed: the state had it


def test_the_put_is_retried_before_it_counts_as_failed(_world):
    fake = FakeS3()
    calls = []
    real = fake.put_object

    def flaky(Bucket, Key, Body, **kwargs):
        if "/events/" in Key:
            calls.append(Key)
            if len(calls) < 3:
                raise ClientError("SlowDown", 503)
        return real(Bucket=Bucket, Key=Key, Body=Body, **kwargs)

    fake.put_object = flaky
    sleeps = []
    report = runner.run(opts(sync_s3=True, s3_client=fake, mode="incremental", sleep=sleeps.append, retry_delays=(1, 3, 9)),
                        data_by_client=emin_data(alerts_data([("CT-1", "Motor", "A1", ts(10), "x")])))
    assert report.exit_code == 0 and sleeps[:2] == [1, 3] and len(fake.event_keys()) == 1


def test_the_pull_is_additive_a_machine_with_an_empty_folder_gets_what_s3_has_and_loses_nothing(_world, monkeypatch):
    fake, options = synced(mode="backfill", days=6)
    runner.run(options, data_by_client=history())
    count = len(fake.event_keys())
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(_world / "other_machine" / "data"))   # another machine: nothing local
    store.reset_memory()
    model.clear_cache()
    local_only = store.new_event("emin", "item_resolved", "zz", occurred_at=NOW)        # a file S3 does not have
    store.save_event(local_only, mode="local")
    again = runner.run(opts(sync_s3=True, s3_client=fake, mode="backfill", days=6), data_by_client=history())
    info = again.result["clients"]["emin"]
    assert again.exit_code == 0 and info["pull"]["downloaded"] == count and sum(info["events"].values()) == 0
    assert any(f.name.endswith(f"_{local_only['event_id']}.json") for f in event_files(_world / "other_machine"))     # kept...
    assert any(k.endswith(f"_{local_only['event_id']}.json") for k in fake.event_keys())                              # ...and uploaded


def test_verify_reports_an_object_that_is_not_in_s3(_world):
    fake = FakeS3()
    runner.run(opts(sync_s3=True, s3_client=fake, mode="incremental"), data_by_client=history())
    target = s3mod.s3_target()
    victim = fake.event_keys()[0]
    fake.hidden.add(victim)
    result = s3mod.verify(fake, target, "emin", store.client_root("emin"))
    assert result["missing_in_s3"] == 1 and result["local_files"] == result["s3_files"] + 1 and result["missing_local"] == 0
    fake.hidden.clear()
    body = fake.objects[victim]
    fake.objects[victim] = body + b" "                                                   # same name, other bytes
    assert s3mod.verify(fake, target, "emin", store.client_root("emin"))["missing_in_s3"] == 1


def test_the_run_lock_skips_a_client_held_by_another_run_and_replaces_a_stale_one(_world):
    fake = FakeS3()
    lock_key = "locks/alert_followup/emin.json"
    fresh = {"host": "other", "pid": 7, "mode": "backfill", "started_at": (NOW - timedelta(minutes=30)).isoformat()}
    fake.objects[lock_key] = json.dumps(fresh).encode()
    skipped = runner.run(opts(sync_s3=True, s3_client=fake, mode="incremental"), data_by_client=history())
    assert skipped.result["clients"]["emin"]["status"] == "locked" and skipped.exit_code == 0 and event_files(_world) == []
    assert fake.objects[lock_key] == json.dumps(fresh).encode()                           # the other run's lock is untouched
    assert runner.run(opts(sync_s3=True, s3_client=fake, mode="backfill", days=3), data_by_client=history()).exit_code == 1   # a backfill must be complete
    stale = dict(fresh, started_at=(NOW - timedelta(hours=3)).isoformat())
    fake.objects[lock_key] = json.dumps(stale).encode()
    replaced = runner.run(opts(sync_s3=True, s3_client=fake, mode="incremental"), data_by_client=history())
    assert replaced.exit_code == 0 and replaced.result["clients"]["emin"]["status"] == "ok" and lock_key not in fake.objects


def test_a_bucket_without_conditional_writes_runs_without_the_lock_instead_of_failing(_world):
    fake = FakeS3()
    fake.conditional = False
    report = runner.run(opts(sync_s3=True, s3_client=fake, mode="incremental"), data_by_client=history())
    assert report.exit_code == 0 and fake.event_keys()


def test_s3_being_unreachable_is_an_s3_problem_with_exit_2_and_nothing_is_computed(_world):
    class Down(FakeS3):
        def list_objects_v2(self, **kwargs):
            raise ClientError("AccessDenied", 403)

    report = runner.run(opts(sync_s3=True, s3_client=Down(), mode="incremental"), data_by_client=history())
    assert report.exit_code == 2 and report.result["clients"]["emin"]["status"] == "failed" and event_files(_world) == []


def test_a_failing_client_never_skips_the_others(_world):
    data = {"emin": history()["emin"], "capstone": {"alerts": pipeline.AlertsData(error="no partitions"), "predictive": predictive_data("motor", [])}}
    report = runner.run(opts(clients=["capstone", "emin"], mode="backfill", days=4), data_by_client=data)
    assert report.result["clients"]["capstone"]["status"] == "failed" and report.result["clients"]["emin"]["status"] == "ok"
    assert report.exit_code == 1 and event_files(_world)


def test_the_run_never_writes_a_response_or_touches_deliveries(_world):
    store.save_delivery(store.new_delivery("emin", kind="scheduled", items=[{"unit": "CT-1", "alert_ids": ["A1"]}]), mode="local")
    before = sorted(p.name for p in (_world / "data" / "alert_followup" / "bronze" / "emin" / "deliveries").rglob("*.json"))
    runner.run(opts(mode="backfill", days=6), data_by_client=history())
    assert {e["event_type"] for e in store.load_events("emin")} <= set(pipeline.SYSTEM_EVENT_TYPES)
    assert sorted(p.name for p in (_world / "data" / "alert_followup" / "bronze" / "emin" / "deliveries").rglob("*.json")) == before


# --------------------------------------------------------------------------- the readers (over the dashboard's loaders)


def test_the_alerts_reader_tells_a_missing_feed_from_an_empty_window_and_merges_unit_spellings(monkeypatch):
    from src.data import loaders

    monkeypatch.setattr(loaders, "latest_alert_timestamp", lambda client: pd.Timestamp("2026-12-07 21:21:54"))
    monkeypatch.setattr(loaders, "load_alerts_since", lambda client, since: pd.DataFrame())
    assert sources_mod.read_alerts("emin", NOW, NOW).error                                     # a bare empty frame: data missing
    columns = ["FusionID", "Timestamp", "UnitId", "Trigger_type", "Trigger_Var", "sistema", "subsistema", "componente", "mensaje_ia"]
    monkeypatch.setattr(loaders, "load_alerts_since", lambda client, since: pd.DataFrame(columns=columns))
    empty = sources_mod.read_alerts("emin", NOW, NOW)
    assert not empty.error and empty.frame.empty                                               # an empty window is a good answer
    rows = [["F1", "2026-12-10 10:00", "T_09", "Anomalía", "Temp", "Motor", "x", "Turbo", "m1"],
            ["F2", "2026-12-10 11:00", "T-9", "Anomalía", "Temp", "motor", "x", "Turbo", None],
            ["F3", "not a date", "T-9", "Anomalía", "Temp", "Motor", "x", "Turbo", None]]
    monkeypatch.setattr(loaders, "load_alerts_since", lambda client, since: pd.DataFrame(rows, columns=columns))
    data = sources_mod.read_alerts("emin", NOW, NOW)
    assert len(data.frame) == 2 and set(data.frame["ukey"]) == {"T-9"} and data.newest == pd.Timestamp("2026-12-07 21:21:54")
    (candidate,) = pipeline.alerts_at(data, NOW).candidates                                    # T_09 / T-9 and Motor / motor: one item
    assert len(candidate.evidence) == 2


def test_the_predictive_reader_walks_the_weekly_snapshots_back_to_the_one_current_on_the_first_day(monkeypatch):
    from src.data import fleet_status, predictive_v2

    def frame(day):
        return pd.DataFrame([{"Unit": "CA-1", "Fecha": pd.Timestamp(day), "estado": "alerta", "ranking": 1.0, "delta_ranking": 0.0, "peor_modo": "x"}])

    read = []

    def snapshots(client, component):
        for year, week, day in ((2026, 49, "2026-12-06"), (2026, 48, "2026-11-29"), (2026, 47, "2026-11-22"), (2026, 46, "2026-11-15")):
            read.append(week)
            yield year, week, frame(day)

    monkeypatch.setattr(predictive_v2, "iter_unit_status_snapshots", snapshots)
    monkeypatch.setattr(fleet_status, "enabled_predictive_components", lambda client: ["motor"])
    data = sources_mod.read_predictive("capstone", ts(1), NOW)                                 # first day: 1 December
    assert [snap.week for snap in data.snapshots["motor"]] == ["2026-W48", "2026-W49"] and read == [49, 48]   # W48 ends 29/11: enough


def test_the_fleet_reader_loads_the_delivery_current_on_the_first_day_and_every_later_one(monkeypatch):
    from src.data import emin_historical

    published = [emin_historical.PublishedRun("2026-W47", "r47", ts(20, 12, 11)), emin_historical.PublishedRun("2026-W48", "r48", ts(27, 22, 11)),
                 emin_historical.PublishedRun("2026-W50", "r50", ts(10, 18)), emin_historical.PublishedRun("2026-W51", "r51", ts(17, 18))]
    opened = []

    class Selection:
        def __init__(self, run):
            self.bundle = type("B", (), {"beta_report": {"run": run}, "beta_error": None})()

    monkeypatch.setattr(emin_historical, "list_published_runs", lambda: published)
    monkeypatch.setattr(emin_historical, "select_emin_historical", lambda root, run: opened.append(run) or Selection(run))
    data = sources_mod.read_fleet_history("emin", ts(1), NOW)
    assert opened == ["r48", "r50"] and [run.week for run in data.runs] == ["2026-W48", "2026-W50"]      # r47 is older, r51 not yet published
    monkeypatch.setattr(emin_historical, "list_published_runs", lambda: (_ for _ in ()).throw(FileNotFoundError()))
    assert sources_mod.read_fleet_history("emin", ts(1), NOW).error


# --------------------------------------------------------------------------- the schedule


def at(hour, minute, day=11, month=12):
    """A Santiago wall-clock time (UTC-3 in December) as an aware instant."""
    return datetime(2026, month, day, hour, minute, tzinfo=timezone(timedelta(hours=-3)))


def test_the_ten_working_hour_runs_are_due_at_quarter_past_inside_the_grace_on_working_days_only():
    slots = [f"{h:02d}15" for h in range(8, 18)]
    due = []
    for hour in range(0, 24):
        for minute in (14, 15, 29, 30):
            due += [(hour, minute, name) for name, _ in job.due_jobs(at(hour, minute))]
    assert sorted({name for _, _, name in due}) == [f"alert_followup_{slot}" for slot in slots]
    assert {minute for _, minute, _ in due} == {15, 29}                       # from :15 until the 15 minute grace ends
    assert job.due_jobs(at(8, 15)) == [("alert_followup_0815", date(2026, 12, 11))]
    assert job.due_jobs(at(7, 15)) == [] and job.due_jobs(at(18, 15)) == []   # no run outside 08:15 - 17:15
    assert job.due_jobs(at(8, 15, day=12)) == [] and job.due_jobs(at(12, 15, day=13)) == []        # Saturday, Sunday
    assert job.due_jobs(at(8, 15, day=14)) == [("alert_followup_0815", date(2026, 12, 14))]        # Monday


def test_the_schedule_is_read_from_the_environment_and_a_typo_falls_back_to_the_default(monkeypatch, caplog):
    monkeypatch.setenv("ALERT_FOLLOWUP_TIMES", "09:30, 13:00")
    monkeypatch.setenv("ALERT_FOLLOWUP_DAYS", "mon,wed")
    assert [name for name, _ in job.due_jobs(at(9, 30, day=14))] == ["alert_followup_0930"] and job.due_jobs(at(9, 30, day=15)) == []
    monkeypatch.setenv("ALERT_FOLLOWUP_TIMES", "soon")
    monkeypatch.setenv("ALERT_FOLLOWUP_DAYS", "someday")
    settings = job.load_settings()
    assert len(settings.times) == 10 and settings.days == (0, 1, 2, 3, 4)
    monkeypatch.setenv("ALERT_FOLLOWUP_SCHEDULER_ENABLED", "false")
    assert job.enabled() is False
    assert job.parse_days("mon-fri") == (0, 1, 2, 3, 4) and job.parse_days("daily") == tuple(range(7)) and job.parse_days("sat,sun") == (5, 6)


def fake_script(code, clients=None):
    """A runner that does what the script would: exit with ``code`` leaving the result file it was asked for."""
    calls = []

    def run(command, timeout):
        calls.append(list(command))
        if clients is not None:
            path = command[command.index("--result-file") + 1]
            ps.get_state_dir().mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"clients": clients}, handle)
        return code

    run.calls = calls
    return run


def test_a_slot_runs_once_the_command_is_the_incremental_synced_script_and_the_marker_records_the_outcome():
    day = date(2026, 12, 11)
    ok = fake_script(0, {"emin": {"status": "ok", "events": {"item_detected": 2}, "open_items": 5, "s3_failed": 0}})
    assert job.run_job("alert_followup_0815", day, runner=ok) == "ok"
    command = ok.calls[0]
    assert command[1].endswith("build_alert_followup.py") and "--incremental" in command and "--sync-s3" in command
    assert [command[i + 1] for i, part in enumerate(command) if part == "--client"] == ["emin", "capstone", "cda"]
    marker = ps.read("alert_followup_0815", day)
    assert marker["status"] == "ok" and marker["clients"]["emin"]["events"] == 2
    assert job.run_job("alert_followup_0815", day, runner=ok) == "skipped" and len(ok.calls) == 1      # one run per slot per day
    assert job.run_job("alert_followup_0915", day, runner=ok) == "ok"                                  # the next slot is its own run


def test_a_run_is_ok_only_if_the_script_exits_0_and_no_client_failed_or_was_guarded():
    day = date(2026, 12, 11)
    assert job.run_job("alert_followup_0815", day, runner=fake_script(1)) == "failed"
    assert ps.read("alert_followup_0815", day)["status"] == "failed" and ps.read("alert_followup_0815", day)["exit_code"] == 1
    guarded = fake_script(0, {"emin": {"status": "guarded", "events": {}}, "cda": {"status": "ok", "events": {}}})
    assert job.run_job("alert_followup_0915", day, runner=guarded) == "failed"
    assert "emin" in ps.read("alert_followup_0915", day)["detail"]
    locked = fake_script(0, {"emin": {"status": "locked", "events": {}}})
    assert job.run_job("alert_followup_1015", day, runner=locked) == "ok"                            # a manual run holds the client: not a failure
    assert job.run_job("alert_followup_1115", day, runner=lambda command, timeout: (_ for _ in ()).throw(RuntimeError("x"))) == "failed"


def test_a_slot_that_finds_a_partitioner_run_going_is_deferred_not_failed_and_the_next_hour_runs():
    day = date(2026, 12, 11)
    assert ps.claim("partition_0800", day)                                      # a run of another process: "running"
    called = fake_script(0)
    now = datetime(2026, 12, 11, 11, 30, tzinfo=timezone.utc)                   # 08:30 in Santiago: the newest slot is 08:00
    marker = ps._marker_path("partition_0800", day)
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["started_at"] = (now - timedelta(minutes=10)).isoformat()              # it started ten minutes before "now"
    marker.write_text(json.dumps(data), encoding="utf-8")
    assert job.partitioner_busy(day, now) is not None
    assert job.run_job("alert_followup_0815", day, runner=called, now=now) == "deferred" and called.calls == []
    assert ps.read("alert_followup_0815", day)["status"] == "deferred"
    assert job.partitioner_busy(day, now + timedelta(hours=2)) is None          # a run that died long ago does not block for ever
    ps.finish("partition_0800", day, ps.STATUS_OK)
    assert job.run_job("alert_followup_0915", day, runner=called, now=now) == "ok" and len(called.calls) == 1


def test_the_app_scheduler_starts_the_followup_runs_only_when_asked_and_only_on_working_days():
    started = []
    scheduler = ps.PartitionScheduler(runner=lambda j, d: "ok", followup=True, followup_runner=lambda j, d: started.append(j) or "ok")
    assert scheduler.tick(at(8, 15)) == [("alert_followup_0815", date(2026, 12, 11))]
    for worker in list(scheduler._workers):
        worker.join(5)
    assert started == ["alert_followup_0815"]
    assert scheduler.tick(at(8, 16)) == []                                     # the same slot is never started twice
    assert scheduler.tick(at(8, 15, day=12)) == []                             # Saturday
    plain = ps.PartitionScheduler(runner=lambda j, d: "ok", followup=False)
    assert plain.tick(at(9, 15)) == []                                         # opt-in: a plain scheduler behaves as before


def test_the_followup_runs_live_where_the_other_jobs_do_production_only(monkeypatch):
    monkeypatch.setenv("DEPLOY_STATUS", "development")
    assert ps.disabled_reason() is not None
    assert ps.start_partition_scheduler() is None
    assert threading.active_count() >= 1


def test_the_script_is_importable_and_its_arguments_choose_the_mode(monkeypatch, _world):
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_alert_followup", ps.REPOSITORY_ROOT / "scripts" / "build_alert_followup.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    args = script.parse_args(["--backfill", "--days", "14", "--client", "emin", "--client", "cda", "--sync-s3", "--verify-s3",
                              "--end-date", "2026-12-10", "--allow-stale", "--result-file", "x.json"])
    assert (args.backfill, args.days, args.clients, args.sync_s3, args.verify_s3, args.end_date, args.allow_stale) == \
        (True, 14, ["emin", "cda"], True, True, date(2026, 12, 10), True)
    assert script.parse_args([]).backfill is False and script.parse_args(["--preflight"]).preflight is True
    with pytest.raises(SystemExit):
        script.parse_args(["--backfill", "--incremental"])
    captured = {}

    def fake_run(options, data_by_client=None):
        captured["options"] = options
        return runner.RunReport({"mode": options.mode, "as_of": "x", "s3": "off", "clients": {}}, 0)

    monkeypatch.setattr(runner, "run", fake_run)
    result_file = _world / "out" / "result.json"
    assert script.run(["emin"], mode="backfill", days=3, result_file=result_file, quiet=True) == 0
    assert captured["options"].mode == "backfill" and captured["options"].days == 3 and captured["options"].sync_s3 is False
    assert json.loads(result_file.read_text(encoding="utf-8"))["mode"] == "backfill"

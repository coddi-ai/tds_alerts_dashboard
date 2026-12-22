"""Per-alert mail engine with a 24-hour maximum age (mailing Spec 4), shadow mode.

Covers the acceptance criteria: creation time in the partitioner index, the 24-hour limit (DST days included), the fixed
criteria, activation, held-back alerts, the re-issue guard and its release, two processes sharing the ledger, unknown
outcomes, the Alerts V2 switch, the alert context, and that no mail is ever handed to the transport.
"""

from __future__ import annotations

import json
import logging
import multiprocessing
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow.parquet as pq
import pytest

from src.data import alert_partition_builder as builder
from src.data import alert_partitions as layout
from src.mailing import config, delivery, per_alert_config as pac, per_alert_criteria as crit
from src.mailing import per_alert_engine as engine, per_alert_ledger as led
from src.mailing.per_alert_config import ClientSettings, ConfigError, CriterionSpec
from tests import per_alert_support as support
from tests.per_alert_support import index_frame, rows_frame, utc

SANTIAGO = ZoneInfo("America/Santiago")
DAY = date(2026, 12, 21)
NOON = day_time(12, 0)


@pytest.fixture(autouse=True)
def hermetic(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_DOTENV_LOADED", True)
    monkeypatch.setenv("DEPLOY_STATUS", "production")
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "mailing"))
    monkeypatch.setenv("ALERT_PARTITIONS_STATE_DIR", str(tmp_path / "partitions"))
    monkeypatch.setenv("PER_ALERT_MAIL_CONFIG", str(tmp_path / "per_alert_mail.yaml"))
    monkeypatch.setattr(config, "DASHBOARD_URL", "https://dash.example/app")

    def no_mail(*args, **kwargs):  # the engine must never reach the real transport
        raise AssertionError("the per-alert engine handed a message to the mail transport")

    monkeypatch.setattr(delivery, "send_email", no_mail)


class World:
    """Alerts the fake readers serve, the transport outcomes, and the dependencies of a check."""

    def __init__(self):
        self.alerts: list[dict] = []
        self.gate_problem = None
        self.sent: list[str] = []
        self.outcome = engine.OUTCOME_ACCEPTED
        self.legacy: dict = {}
        self.rows_read: list[list[str]] = []
        self.with_severity = True

    def add(self, fid, first_seen, **extra):
        self.alerts.append({"id": fid, "first_seen": first_seen, **extra})

    def transport(self, context, recipients):
        if self.outcome == "raise":
            raise TimeoutError("Lambda read timeout")
        if self.outcome == engine.OUTCOME_ACCEPTED:
            self.sent.append(context["alert_id"])
        return engine.Outcome(self.outcome, f"test {self.outcome}")

    def deps(self) -> engine.Dependencies:
        def rows(client, ids, weeks):
            self.rows_read.append(sorted(ids))
            return rows_frame([a for a in self.alerts if a["id"] in set(ids)], self.with_severity)

        return engine.Dependencies(
            index_reader=lambda client: index_frame(self.alerts),
            rows_reader=rows,
            gate=lambda client, day, start: self.gate_problem,
            transport=self.transport,
            unit_visible=lambda client, unit: unit != "HIDDEN-1",
            legacy_entries=lambda client: self.legacy,
            enrich=lambda client, frame: frame,
            recipients=lambda settings: ["tecnico@example.com"],
        )


def check(world: World, now: datetime, settings: ClientSettings | None = None, slot: day_time = NOON,
          day: date = DAY) -> engine.CheckResult:
    return engine.run_check("emin", day, slot, now=now, deps=world.deps(),
                            settings=settings or ClientSettings("emin", enabled=True), claim=False)


def ledger() -> led.Ledger:
    return led.Ledger("emin")


def activated(world: World, at: datetime) -> None:
    result = check(world, at)
    assert result.detail.startswith("activated")


# =========================================================================== change 1: creation time in the index


def _csv(root: Path, rows: list[dict]) -> Path:
    path = root / "alerts" / "golden" / "emin" / "consolidated_alerts.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def _row(fid, stamp, unit="CAEX-01", message="m", severity="high"):
    return {"FusionID": fid, "Timestamp": stamp, "UnitId": unit, "Trigger_type": "Telemetria", "Trigger_Var": "['x']",
            "mensaje_ia": message, "sistema": "Motor", "subsistema": None, "componente": None, "severity": severity}


def _stamps(root: Path) -> dict:
    table = pq.read_table(layout.index_path(root / "alerts" / "golden" / "emin"))
    return dict(zip(table.column("FusionID").to_pylist(), table.column("first_seen_at").to_pylist()))


def test_first_seen_at_is_empty_for_pre_existing_alerts_and_set_once_for_new_ones(tmp_path):
    rows = [_row("F-1", "2026-12-07 10:00:00"), _row("F-2", "2026-12-14 10:00:00")]
    _csv(tmp_path, rows)
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 20, 11))
    assert _stamps(tmp_path) == {"F-1": None, "F-2": None}  # the first index ever: everything pre-existing

    _csv(tmp_path, rows + [_row("F-3", "2026-12-14 12:00:00")])
    _, report = builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 21, 11))
    assert report.status == builder.STATUS_REPAIRED
    first = _stamps(tmp_path)
    assert first["F-1"] is None and first["F-2"] is None
    assert first["F-3"] == utc(2026, 12, 21, 11)

    # A later run that changes nothing keeps it; a repair, a rewritten week and a full rebuild keep it too.
    _, report = builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 21, 15))
    assert report.status == builder.STATUS_COMPLETE and _stamps(tmp_path)["F-3"] == utc(2026, 12, 21, 11)

    changed = rows + [_row("F-3", "2026-12-14 12:00:00", message="republished text")]  # same week, other content
    _csv(tmp_path, changed)
    _, report = builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 21, 19))
    assert report.status == builder.STATUS_REPAIRED and report.rewritten
    assert _stamps(tmp_path)["F-3"] == utc(2026, 12, 21, 11)

    (tmp_path / "alerts" / "golden" / "emin" / "2026-12-14" / "file.parquet").unlink()  # a lost week: repaired
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 22, 8))
    assert _stamps(tmp_path)["F-3"] == utc(2026, 12, 21, 11)

    builder.build_client("emin", tmp_path, seen_at=utc(2026, 12, 22, 12))  # --backfill: the index is rebuilt
    assert _stamps(tmp_path) == {"F-1": None, "F-2": None, "F-3": utc(2026, 12, 21, 11)}


def test_an_index_from_before_the_field_gives_every_listed_alert_an_empty_value(tmp_path):
    rows = [_row("F-1", "2026-12-07 10:00:00")]
    directory = _csv(tmp_path, rows).parent
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 20))
    old = pq.read_table(layout.index_path(directory)).drop(["first_seen_at"])  # the index as it is in production today
    pq.write_table(old, layout.index_path(directory))
    _csv(tmp_path, rows + [_row("F-2", "2026-12-14 10:00:00")])
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 21, 8))
    assert _stamps(tmp_path) == {"F-1": None, "F-2": utc(2026, 12, 21, 8)}


def test_a_lost_or_unreadable_index_never_makes_alerts_look_new(tmp_path):
    rows = [_row("F-1", "2026-12-07 10:00:00")]
    directory = _csv(tmp_path, rows).parent
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 20))
    layout.index_path(directory).write_bytes(b"not parquet")
    _csv(tmp_path, rows + [_row("F-2", "2026-12-14 10:00:00")])
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 21, 8))
    assert _stamps(tmp_path) == {"F-1": None, "F-2": None}


def test_a_producer_created_at_is_kept_in_the_index_and_used_for_the_age(tmp_path):
    rows = [_row("F-1", "2026-12-07 10:00:00")]
    _csv(tmp_path, rows)
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 20))
    with_created = [dict(_row("F-1", "2026-12-07 10:00:00"), created_at=None),
                    dict(_row("F-2", "2026-12-14 10:00:00"), created_at="2026-12-21T09:00:00-03:00")]
    _csv(tmp_path, with_created)
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 21, 15))
    frame = engine.creation_times(pq.read_table(layout.index_path(tmp_path / "alerts/golden/emin")).to_pandas())
    f2 = frame.set_index("FusionID").loc["F-2"]
    assert f2["creation"] == utc(2026, 12, 21, 12) and f2["basis"] == "created_at"
    f1 = frame.set_index("FusionID").loc["F-1"]
    assert f1["creation"] is None and f1["basis"] == "first_seen_at"


def test_the_scheduled_script_stamps_one_instant_per_run(tmp_path, monkeypatch):
    import scripts.partition_alerts as script

    _csv(tmp_path, [_row("F-1", "2026-12-07 10:00:00")])
    script.run(root=str(tmp_path), clients=["emin"], backfill=False, sync_s3=False, validate=False)
    _csv(tmp_path, [_row("F-1", "2026-12-07 10:00:00"), _row("F-2", "2026-12-14 10:00:00")])
    before = datetime.now(timezone.utc)
    script.run(root=str(tmp_path), clients=["emin"], backfill=False, sync_s3=False, validate=False)
    stamp = _stamps(tmp_path)["F-2"]
    assert stamp is not None and before - timedelta(seconds=1) <= stamp <= datetime.now(timezone.utc)


# =========================================================================== change 2: criteria and the 24 hours


@pytest.mark.parametrize("created, local_hour_24h_later", [
    # September: Chile moves 00:00 -> 01:00 on Sunday 2026-09-06 (a local day of 23 hours)
    (datetime(2026, 9, 5, 12, 0, tzinfo=SANTIAGO), 13),
    # April: Chile moves 00:00 -> 23:00 on Sunday 2026-04-05 (a local day of 25 hours)
    (datetime(2026, 4, 4, 12, 0, tzinfo=SANTIAGO), 11),
    (datetime(2026, 12, 20, 12, 0, tzinfo=SANTIAGO), 12),
])
def test_23_59_is_eligible_and_24_01_is_not_measured_in_utc_across_dst(created, local_hour_24h_later):
    real = created.astimezone(timezone.utc) + timedelta(hours=24)  # 24 real hours later, whatever the wall clock says
    assert real.astimezone(SANTIAGO).hour == local_hour_24h_later  # on the DST days the wall clock shows 23 or 25 hours
    candidate = crit.Candidate("F-1", "U", created.astimezone(timezone.utc), "first_seen_at")
    assert crit.MaxAge(real - timedelta(minutes=1)).evaluate(candidate).passed
    assert crit.MaxAge(real).evaluate(candidate).passed                    # exactly 24 hours: "at most 24 hours"
    assert not crit.MaxAge(real + timedelta(minutes=1)).evaluate(candidate).passed


def test_age_limit_in_a_check_23_59_sent_24_01_expired(tmp_path):
    world = World()
    activated(world, utc(2026, 12, 20, 11, 0))
    now = utc(2026, 12, 21, 15, 30)
    world.add("F-young", now - timedelta(hours=23, minutes=59))
    world.add("F-old", now - timedelta(hours=24, minutes=1))
    result = check(world, now)
    assert world.sent == ["F-young"]
    assert result.would_send == 1 and result.expired == 1
    assert ledger().get("F-old")["state"] == led.EXPIRED


def test_with_the_seed_configuration_a_new_alert_of_any_severity_is_eligible():
    world = World()
    activated(world, utc(2026, 12, 20, 11))
    now = utc(2026, 12, 21, 15, 30)
    for i, severity in enumerate(["high", "medium", "low", None]):
        world.add(f"F-{i}", now - timedelta(hours=1), severity=severity)
    check(world, now)
    assert sorted(world.sent) == ["F-0", "F-1", "F-2", "F-3"]


@pytest.mark.parametrize("raw", [
    {"enabled": True, "criteria": [{"type": "max_age", "hours": 48}]},
    {"enabled": True, "max_age_hours": 48},
    {"enabled": True, "max_age": None},
    {"enabled": True, "disabled_criteria": ["max_age"]},
    {"enabled": True, "criteria": [{"type": "not_already_mailed"}]},
    {"enabled": True, "criteria": [{"type": "unit_visible_for_mail"}]},
    {"enabled": True, "criteria": [{"type": "severity_in", "values": ["high"], "enabled": False}]},
    {"enabled": True, "criteria": [{"type": "custom_python", "code": "True"}]},
    {"enabled": True, "mode": "live"},
])
def test_configuration_cannot_remove_change_or_disable_the_fixed_criteria(raw):
    with pytest.raises(ConfigError):
        pac.validate_client("emin", raw)


def test_an_invalid_entry_is_not_run_and_says_why(tmp_path, caplog):
    Path(tmp_path / "per_alert_mail.yaml").write_text(
        "per_alert:\n  emin:\n    enabled: true\n    max_age_hours: 72\n", encoding="utf-8")
    assert pac.clients_to_check() == ["emin"]  # scheduled, so that every check logs the problem
    with caplog.at_level(logging.ERROR):
        result = engine.run_check("emin", DAY, NOON, now=utc(2026, 12, 21, 15), deps=World().deps(), claim=False)
    assert result.status == engine.STATUS_FAILED and "invalid settings" in result.detail
    assert "fixed" in caplog.text


def test_the_fixed_criteria_come_first_and_added_ones_after():
    settings = ClientSettings("emin", True, criteria=(CriterionSpec("severity_in", (("values", ["high"]),)),))
    chain = crit.build_chain(settings, utc(2026, 12, 21), lambda fid: None)
    assert [c.name for c in chain] == ["max_age", "not_already_mailed", "unit_visible_for_mail", "severity_in"]


def test_severity_in_ignores_case_accents_and_spaces_and_excludes_with_the_reason():
    world = World()
    activated(world, utc(2026, 12, 20, 11))
    now = utc(2026, 12, 21, 15, 30)
    world.add("F-a", now - timedelta(hours=1), severity="  ÁLTA ")
    world.add("F-b", now - timedelta(hours=1), severity="media")
    settings = ClientSettings("emin", True, criteria=(CriterionSpec("severity_in", (("values", ["alta"]),)),))
    result = check(world, now, settings)
    assert world.sent == ["F-a"]
    entry = ledger().get("F-b")
    assert entry["state"] == led.EXCLUDED and entry["criterion"] == "severity_in"
    assert [v["criterion"] for v in entry["verdicts"]] == ["max_age", "not_already_mailed", "unit_visible_for_mail",
                                                           "severity_in"]
    assert result.excluded_by == {"severity_in": 1}


def test_a_unit_hidden_from_mail_is_excluded():
    world = World()
    activated(world, utc(2026, 12, 20, 11))
    now = utc(2026, 12, 21, 15, 30)
    world.add("F-h", now - timedelta(hours=1), unit="HIDDEN-1")
    check(world, now)
    assert world.sent == [] and ledger().get("F-h")["criterion"] == "unit_visible_for_mail"


def test_a_criterion_whose_column_is_missing_sends_nothing_and_logs_an_error(caplog):
    world = World()
    world.with_severity = False
    activated(world, utc(2026, 12, 20, 11))
    now = utc(2026, 12, 21, 15, 30)
    world.add("F-1", now - timedelta(hours=1))
    settings = ClientSettings("emin", True, criteria=(CriterionSpec("severity_in", (("values", ["high"]),)),))
    with caplog.at_level(logging.ERROR):
        result = check(world, now, settings)
    assert result.status == engine.STATUS_FAILED and "severity" in result.detail
    assert world.sent == [] and ledger().get("F-1") is None
    assert "nothing is evaluated or sent" in caplog.text


# =========================================================================== change 3: ledger, activation, held back


def test_first_activation_baselines_everything_and_imports_the_legacy_list():
    world = World()
    now = utc(2026, 12, 21, 11, 30)
    world.add("F-old", None)
    world.add("F-recent", now - timedelta(hours=2))
    world.legacy = {"F-legacy-sent": {"status": "sent"}, "F-recent": {"status": "sent"}}
    result = check(world, now)
    assert result.baseline == 3 and world.sent == []
    activation = ledger().activation()
    assert set(activation["baseline_ids"]) == {"F-old", "F-recent", "F-legacy-sent"}
    assert activation["legacy"] == {"F-legacy-sent": "sent", "F-recent": "sent"}
    # The next check mails none of them, even the recent one.
    check(world, now + timedelta(hours=4))
    assert world.sent == []


def test_an_alert_held_back_by_a_failed_gate_for_more_than_24_hours_expires_with_the_reason():
    world = World()
    activated(world, utc(2026, 12, 19, 11, 30))
    world.add("F-held", utc(2026, 12, 19, 15, 0))       # first seen by the 12:00 run of the 19th (local)
    world.gate_problem = "the partitioner run of 2026-12-19 16:00 failed (exit status 2)"
    for hours in (4, 8, 12, 24):
        result = check(world, utc(2026, 12, 19, 15, 30) + timedelta(hours=hours))
        assert result.status == engine.STATUS_GATE
    assert world.rows_read == []                         # nothing read while the gate fails
    world.gate_problem = None
    result = check(world, utc(2026, 12, 20, 19, 30))     # 28.5 h after first seen
    assert world.sent == [] and result.expired == 1
    entry = ledger().get("F-held")
    assert entry["state"] == led.EXPIRED and entry["reason"].startswith("held back: gate failed at 2026-12-21 12:00")


def test_a_held_back_alert_still_within_24_hours_is_sent_at_the_next_passing_check():
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    world.add("F-1", utc(2026, 12, 20, 15, 0))
    world.gate_problem = "failed"
    check(world, utc(2026, 12, 20, 19, 30))
    world.gate_problem = None
    check(world, utc(2026, 12, 20, 23, 30))
    assert world.sent == ["F-1"]


def test_only_recent_alerts_are_read_never_the_whole_history():
    world = World()
    for i in range(50):
        world.add(f"F-hist-{i}", utc(2026, 11, 1) + timedelta(hours=i))
    activated(world, utc(2026, 12, 20, 11, 30))
    world.add("F-new", utc(2026, 12, 21, 15, 0))
    result = check(world, utc(2026, 12, 21, 15, 30))
    assert world.rows_read == [["F-new"]] and result.looked_at == 1


def test_a_rejected_alert_is_retried_while_within_24_hours_then_expires():
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    world.add("F-1", utc(2026, 12, 21, 11, 0))
    world.outcome = engine.OUTCOME_REJECTED
    check(world, utc(2026, 12, 21, 11, 30))
    assert ledger().get("F-1")["state"] == led.FAILED
    check(world, utc(2026, 12, 21, 15, 30))
    world.outcome = engine.OUTCOME_ACCEPTED
    check(world, utc(2026, 12, 21, 19, 30))
    assert world.sent == ["F-1"] and ledger().get("F-1")["state"] == led.SENT

    world.add("F-2", utc(2026, 12, 21, 19, 0))
    world.outcome = engine.OUTCOME_REJECTED
    check(world, utc(2026, 12, 21, 19, 30))
    check(world, utc(2026, 12, 22, 23, 30))                # 28.5 h: past the limit
    assert ledger().get("F-2")["state"] == led.EXPIRED


@pytest.mark.parametrize("outcome", [engine.OUTCOME_UNKNOWN, "raise"])
def test_a_timeout_leaves_the_alert_unknown_and_it_is_never_retried(outcome):
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    world.add("F-1", utc(2026, 12, 21, 11, 0))
    world.outcome = outcome
    result = check(world, utc(2026, 12, 21, 11, 30))
    assert result.unknown == 1 and ledger().get("F-1")["state"] == led.UNKNOWN
    world.outcome = engine.OUTCOME_ACCEPTED
    check(world, utc(2026, 12, 21, 15, 30))
    assert world.sent == [] and ledger().get("F-1")["state"] == led.UNKNOWN


def test_a_claim_left_by_a_crashed_check_becomes_unknown_not_resent():
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    world.add("F-1", utc(2026, 12, 21, 11, 0))
    assert ledger().claim("F-1", at=utc(2026, 12, 21, 11, 30))  # a process died right after claiming
    result = check(world, utc(2026, 12, 21, 15, 30))
    assert world.sent == [] and result.unknown == 1 and ledger().get("F-1")["state"] == led.UNKNOWN


def test_an_alert_is_sent_once_across_repeated_checks():
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    world.add("F-1", utc(2026, 12, 21, 11, 0))
    for hours in (0, 4, 8, 12):
        check(world, utc(2026, 12, 21, 11, 30) + timedelta(hours=hours))
    assert world.sent == ["F-1"]


def test_two_engine_instances_in_separate_processes_produce_one_ledger_entry_per_alert(tmp_path):
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    now = utc(2026, 12, 21, 15, 30)
    alerts = [{"id": f"F-{i:02d}", "first_seen": (now - timedelta(hours=1, minutes=i)).isoformat()} for i in range(15)]
    world_file = tmp_path / "world.json"
    world_file.write_text(json.dumps(alerts), encoding="utf-8")
    state_dir = str(Path(config.get_state_dir()))
    outs = [tmp_path / f"sent_{n}.json" for n in range(2)]
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=support._worker, args=((state_dir, str(world_file), str(out), now.isoformat()),))
             for out in outs]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join(120)
        assert proc.exitcode == 0
    sent = [fid for out in outs for fid in json.loads(out.read_text(encoding="utf-8"))]
    assert sorted(sent) == sorted(a["id"] for a in alerts)          # every alert exactly once, across both processes
    entries = ledger().entries()
    assert len(entries) == 15 and {e["state"] for e in entries} == {led.SENT}


# =========================================================================== change 4: re-issue guard


def test_a_re_issue_of_more_than_n_ids_sends_nothing_logs_an_error_and_release_respects_24_hours(caplog):
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    run_stamp = utc(2026, 12, 21, 11, 0)
    for i in range(25):
        world.add(f"F-re-{i:02d}", run_stamp)
    world.add("F-other", utc(2026, 12, 21, 7, 0))                    # an ordinary new alert of an earlier run
    with caplog.at_level(logging.ERROR):
        result = check(world, utc(2026, 12, 21, 11, 30))
    assert result.status == engine.STATUS_GUARD and result.guard_held == 25 and world.sent == []
    assert "re-issue guard" in caplog.text
    assert ledger().get("F-re-00")["state"] == led.BASELINE and ledger().get("F-re-00")["reason"] == led.REASON_GUARD

    released = engine.release_held("emin", now=utc(2026, 12, 21, 13, 0))
    assert len(released.released) == 25 and not released.too_old
    check(world, utc(2026, 12, 21, 15, 30))
    assert sorted(world.sent) == sorted([f"F-re-{i:02d}" for i in range(25)] + ["F-other"])


def test_release_does_nothing_for_held_alerts_past_24_hours():
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    for i in range(21):
        world.add(f"F-re-{i:02d}", utc(2026, 12, 21, 11, 0))
    check(world, utc(2026, 12, 21, 11, 30))
    released = engine.release_held("emin", now=utc(2026, 12, 22, 11, 1))
    assert released.released == [] and len(released.too_old) == 21
    check(world, utc(2026, 12, 22, 11, 30))
    assert world.sent == []


def test_the_guard_threshold_is_configurable():
    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    for i in range(5):
        world.add(f"F-{i}", utc(2026, 12, 21, 11, 0))
    result = check(world, utc(2026, 12, 21, 11, 30), ClientSettings("emin", True, reissue_guard_max_new_ids=4))
    assert result.status == engine.STATUS_GUARD and world.sent == []


# =========================================================================== change 5: checks, switch, production


def test_switch_off_or_not_production_runs_nothing(monkeypatch):
    world = World()
    world.add("F-1", utc(2026, 12, 21, 11))
    assert check(world, utc(2026, 12, 21, 11, 30), ClientSettings("emin", enabled=False)).status == engine.STATUS_SKIPPED
    monkeypatch.setenv("DEPLOY_STATUS", "development")  # "poc" counts as production here
    assert check(world, utc(2026, 12, 21, 11, 30)).status == engine.STATUS_SKIPPED
    assert not ledger().is_activated()


def test_the_shipped_configuration_is_off_and_in_shadow_mode(monkeypatch):
    monkeypatch.delenv("PER_ALERT_MAIL_CONFIG")
    settings, errors = pac.load_all()
    assert errors == {} and settings["emin"].enabled is False and settings["emin"].mode == "shadow"
    assert settings["emin"].criteria == () and settings["emin"].reissue_guard_max_new_ids == 20
    assert pac.clients_to_check() == []


def _partition_run(day: date, slot: day_time, finished: datetime, status="ok"):
    from src.data import partition_scheduler as ps

    ps.claim(ps.slot_job(slot), day)
    ps.finish(ps.slot_job(slot), day, status, exit_code=0, clients={"emin": {"status": "complete", "s3": "ok"}})
    path = ps._marker_path(ps.slot_job(slot), day)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["finished_at"] = finished.isoformat()
    path.write_text(json.dumps(data), encoding="utf-8")


def test_a_check_is_due_when_the_run_finishes_and_at_the_latest_at_slot_plus_30():
    local = lambda h, m: datetime(2026, 12, 21, h, m, tzinfo=SANTIAGO)  # noqa: E731
    assert engine.due_checks(local(12, 10), grace_minutes=15, clients=["emin"]) == []
    _partition_run(DAY, NOON, local(12, 12))
    assert engine.due_checks(local(12, 13), grace_minutes=15, clients=["emin"]) == [("emin", DAY, NOON)]
    assert engine.due_checks(local(16, 31), grace_minutes=15, clients=["emin"]) == [("emin", DAY, day_time(16, 0))]
    assert engine.due_checks(local(16, 46), grace_minutes=15, clients=["emin"]) == []


def test_the_scheduler_starts_the_checks_and_the_claim_lets_one_instance_run_a_slot(tmp_path):
    from src.mailing.scheduler import MailingScheduler

    Path(tmp_path / "per_alert_mail.yaml").write_text("per_alert:\n  emin:\n    enabled: true\n", encoding="utf-8")
    calls = []
    scheduler = MailingScheduler(per_alert_runner=lambda client, day, slot: calls.append((client, day, slot)))
    started = scheduler.tick_per_alert(datetime(2026, 12, 21, 12, 31, tzinfo=SANTIAGO))
    assert started == [("emin", DAY, NOON)]
    for worker in scheduler._workers:
        worker.join(5)
    assert calls == [("emin", DAY, NOON)]

    world = World()
    first = engine.run_check("emin", DAY, NOON, now=utc(2026, 12, 21, 15, 31), deps=world.deps())
    second = engine.run_check("emin", DAY, NOON, now=utc(2026, 12, 21, 15, 32), deps=world.deps())
    assert first.status == engine.STATUS_OK and second.status == engine.STATUS_SKIPPED


# =========================================================================== the V2 switch and the real V1 files


def _real_world(tmp_path, monkeypatch, deps, settings):
    """Real V1 files: a first run, the engine's activation, then a run that brings F-2, then the check."""
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    rows = [_row("F-1", "2026-12-07 10:00:00")]
    _csv(tmp_path, rows)
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 20, 11))
    engine.run_check("emin", DAY, NOON, now=utc(2026, 12, 20, 11, 30), deps=deps, settings=settings, claim=False)
    _csv(tmp_path, rows + [_row("F-2", "2026-12-21 10:00:00", severity="low")])
    builder.reconcile_client("emin", tmp_path, seen_at=utc(2026, 12, 21, 15))
    return engine.run_check("emin", DAY, NOON, now=utc(2026, 12, 21, 15, 30), deps=deps, settings=settings, claim=False)


def _real_deps(sent: list) -> engine.Dependencies:
    def transport(context, recipients):
        sent.append(context)
        return engine.Outcome(engine.OUTCOME_ACCEPTED, "test")

    return engine.Dependencies(gate=lambda client, day, start: None, transport=transport,
                               unit_visible=lambda client, unit: True, legacy_entries=lambda client: {},
                               recipients=lambda settings: ["tecnico@example.com"])


@pytest.mark.parametrize("v2", ["false", "true"])
def test_the_alerts_v2_switch_changes_nothing_in_what_is_read_or_recorded(tmp_path, monkeypatch, v2):
    monkeypatch.setenv("ALERTS_V2_ENABLED", v2)
    sent: list = []
    result = _real_world(tmp_path, monkeypatch, _real_deps(sent), ClientSettings("emin", True))
    assert result.status == engine.STATUS_OK
    assert [c["alert_id"] for c in sent] == ["F-2"]
    entry = ledger().get("F-2")
    assert entry["state"] == led.SENT and entry["source"] == "v1" and entry["delivery"] == "shadow"
    assert ledger().directory.parts[-3:] == ("shadow", "v1", "emin")


# =========================================================================== change 6: the alert context


def test_the_context_of_a_sample_emin_alert_has_every_field_and_marks_missing_values(tmp_path, monkeypatch):
    from src.mailing import per_alert_context as pctx

    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    message = ("**DIAGNÓSTICO DIRECTO:** BULL-035 presenta voltaje sobre normal. **CAUSA PROBABLE:** sensor dañado. "
               "**ACCIONES RECOMENDADAS:** revisar el conector.")
    row = pd.DataFrame([{
        "FusionID": "F-77ff-1", "TelemetryID": "77ff", "TribologyID": None, "Semana_Resumen_Mantencion": "51-2026",
        "Timestamp": "2026-12-21 10:52:31", "UnitId": "BULL-035", "Trigger_type": "Telemetria",
        "Trigger_Var": "['Sensor Presión Aire Entrada Turbocompresor']", "mensaje_ia": message, "sistema": "Motor",
        "subsistema": None, "componente": None, "SourceType": "telemetry", "Marca": "CAT", "mapping_source": "x",
        "mensaje_ia_generado": True, "dominio": None, "grupo_evento": "Sensores", "severity": "high",
    }])
    prepared = pctx.enrich("emin", row)
    created = utc(2026, 12, 21, 15, 0)
    context = pctx.build_context("emin", prepared.iloc[0], alert_id="F-77ff-1", creation_time=created,
                                 creation_basis="first_seen_at", check_time=utc(2026, 12, 21, 15, 30))
    for name in pctx.CONTEXT_FIELDS:
        assert name in context
    assert context["unit"] == "BULL-035" and context["system"] and context["trigger_type"]
    assert context["age_hours"] == 0.5 and context["creation_basis"] == "first_seen_at"
    assert context["creation_time_local"] == "2026-12-21 12:00"
    assert context["observation_time_utc"].startswith("2026-12-21T10:52:31")
    assert "voltaje sobre normal" in context["diagnosis"]["diagnostico"]
    assert context["causes"]["grupo_evento"] == "Sensores"
    assert context["causes"]["trigger_var"] == ["Sensor Presión Aire Entrada Turbocompresor"]
    assert context["deep_link"] == "https://dash.example/app/monitoring/alerts?alert=F-77ff-1"
    # Missing values are stated as missing, never filled in.
    assert context["component"] is None and "component" in context["missing"]
    assert context["causes"]["dominio"] is None and "causes.dominio" in context["missing"]
    assert "maintenance_evidence" in context["causes"]


# =========================================================================== no mail, ever


def test_a_full_shadow_run_never_reaches_the_mail_transport(tmp_path, monkeypatch):
    deps = engine.Dependencies(gate=lambda client, day, start: None, unit_visible=lambda client, unit: True,
                               legacy_entries=lambda client: {}, recipients=lambda settings: ["tecnico@example.com"])
    result = _real_world(tmp_path, monkeypatch, deps, ClientSettings("emin", True))
    assert result.would_send == 1                                   # the default transport is the shadow recorder
    assert ledger().get("F-2")["delivery"] == "shadow"
    assert "delivery" not in engine.__dict__ and "send_email" not in engine.__dict__


# =========================================================================== the comparison report


def test_the_shadow_report_compares_with_the_legacy_sends():
    from scripts.per_alert_mail import build_report

    world = World()
    activated(world, utc(2026, 12, 20, 11, 30))
    world.add("F-both", utc(2026, 12, 21, 11, 0), severity="high")
    world.add("F-engine-only", utc(2026, 12, 21, 11, 5), severity="low")
    world.add("F-late", utc(2026, 12, 20, 11, 0))  # 24.5 h old at the check
    check(world, utc(2026, 12, 21, 11, 30))
    legacy = {"F-both": {"status": "sent", "at": "2026-12-21T15:31:00+00:00"},
              "F-legacy-only": {"status": "sent", "at": "2026-12-21T19:31:00+00:00"}}
    text = build_report("emin", date(2026, 12, 21), date(2026, 12, 21), legacy_entries=legacy)
    assert "| Alerts eligible (would send) | 2 |" in text
    assert "| Alerts the legacy high-severity mail sent | 2 |" in text
    assert "| Eligible and sent by the legacy mail | 1 |" in text
    assert "| Expired (never mailed) | 1 |" in text
    assert "F-legacy-only" in text

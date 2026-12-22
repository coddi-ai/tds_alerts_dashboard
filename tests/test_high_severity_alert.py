"""One e-mail per high-severity alert (requirement of 2026-12-09).

The alerts go through the REAL path (consolidated CSV -> partitioner -> partition loaders -> check), the mail transport is
a recorder, and the partitioner runs the gate reads are real markers in a temporary folder.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import date, datetime, time as day_time
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.data import partition_scheduler as ps
from src.mailing import (
    alert_summary, config, delivery, high_severity_alert as hs, high_severity_store as store, periods, recipients, state,
)
from src.mailing.scheduler import MailingScheduler
from tests.alert_partition_support import install_alerts

SANTIAGO = ZoneInfo("America/Santiago")
WEDNESDAY = date(2026, 12, 9)
NOON = day_time(12, 0)  # the partitioner slot; its check is at 12:30
SECRET_ARN = "arn:aws:lambda:us-east-1:111122223333:function:abc123secret"
BASE_URL = "https://dash.example/app"


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=SANTIAGO)


# --------------------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def hermetic(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_DOTENV_LOADED", True)
    monkeypatch.setenv("DEPLOY_STATUS", "POC")  # a check only runs in production
    monkeypatch.setenv("LAMBDA_FUNCTION_NAME", SECRET_ARN)
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "mailing"))
    monkeypatch.setenv("ALERT_PARTITIONS_STATE_DIR", str(tmp_path / "partitions"))
    monkeypatch.setenv("SYNC_DATA", "false")
    monkeypatch.setattr(config, "DASHBOARD_URL", BASE_URL)
    monkeypatch.setattr(config, "HIGH_SEVERITY_ALERT_CLIENTS", frozenset({"emin"}))
    for name in ("ALERT_PARTITIONS_TIMES", "ALERT_PARTITIONS_GRACE_MINUTES", "ALERT_PARTITIONS_TIMEZONE"):
        monkeypatch.delenv(name, raising=False)
    __import__("src.mailing.data_sync", fromlist=["x"])._DONE.clear()


class Transport:
    """Stands in for the mail Lambda: records every message and can refuse some."""

    def __init__(self):
        self.calls: list[tuple[str, str, list[str]]] = []
        self.refuse: set[str] = set()   # a subject fragment the transport rejects
        self.delay = 0.0
        self._lock = threading.Lock()

    def __call__(self, subject, html, to):
        if self.delay:
            time.sleep(self.delay)
        with self._lock:
            if any(fragment in subject for fragment in self.refuse):
                return delivery.DeliveryResult(False, "rechazado")
            self.calls.append((subject, html, list(to)))
        return delivery.DeliveryResult(True)

    @property
    def subjects(self):
        return [subject for subject, _, _ in self.calls]


@pytest.fixture
def mail(monkeypatch):
    transport = Transport()
    monkeypatch.setattr(delivery, "send_email", transport)
    return transport


def alert(fid, severidad="high", unit="CF-027", hour=14, day=8, system="Sistema de Motor", event="['Válvula EGR']",
          message="Diagnóstico: Presión anómala en admisión.", month=12):
    return {
        "FusionID": fid, "TelemetryID": fid.replace("F-", ""), "Timestamp": datetime(2026, month, day, hour, 0, 0),
        "UnitId": unit, "Trigger_type": "Telemetria", "Trigger_Var": event, "mensaje_ia": message,
        "sistema": system, "subsistema": "EGR", "componente": "Válvula EGR", config.HIGH_SEVERITY_COLUMN: severidad,
    }


def publish(monkeypatch, tmp_path, rows, client="emin"):
    """Publish the client's consolidated CSV and partition it (what the pipeline and the partitioner do)."""
    frame = pd.DataFrame(rows)
    install_alerts(monkeypatch, tmp_path, frame, client)


def partitioner_run(job="partition_1200", day=WEDNESDAY, status="ok", clients=None):
    clients = clients if clients is not None else {"emin": {"status": "complete", "s3": "ok"}}
    ps.claim(job, day)
    ps.finish(job, day, status, exit_code=0 if status == "ok" else 1, clients=clients)


@pytest.fixture
def world(monkeypatch, tmp_path, mail):
    """EMIN's history, a good partitioner run at 12:00 and a helper that runs the 12:30 check."""

    class World:
        pass

    w = World()
    w.mail = mail

    def put(rows, client="emin"):
        publish(monkeypatch, tmp_path, rows, client)

    def run(slot=NOON, day=WEDNESDAY, client="emin"):
        return hs.run_check(client, day, slot)

    w.put, w.run = put, run
    partitioner_run()
    return w


# --------------------------------------------------------------------------- which alerts


@pytest.mark.parametrize("value", ["high", "High", "HIGH", "  high  ", "hígh", "high "])
def test_high_is_matched_ignoring_case_accents_and_spaces(value):
    assert hs.is_high(value)


@pytest.mark.parametrize("value", ["medium", "low", "higher", "high high", "", "  ", None, float("nan"), "Alta", "critical"])
def test_any_other_value_or_an_empty_one_never_triggers(value):
    assert not hs.is_high(value)


def test_with_the_feature_on_and_an_ok_run_a_new_alta_alert_is_mailed_once_to_the_summary_recipients(world):
    world.put([alert("F-1", "medium")])
    assert world.run().baseline == 0 and world.mail.calls == []          # the first check only activates
    world.put([alert("F-1", "medium"), alert("F-2", "high", unit="BULL-035")])
    partitioner_run("partition_1600")
    result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert (result.status, result.pending, result.sent, result.failed) == ("ok", 1, 1, 0)
    [(subject, html, to)] = world.mail.calls
    assert "BULL-035" in subject and to == recipients.scheduled_emails("emin")


def test_other_severities_or_none_produce_no_email(world):
    world.put([alert("F-0")])
    world.run()
    partitioner_run("partition_1600")
    world.put([alert("F-0"), alert("F-1", "medium"), alert("F-2", "low"), alert("F-3", ""), alert("F-4", None)])
    result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert (result.status, result.pending, result.sent) == ("ok", 0, 0) and world.mail.calls == []


def test_a_late_alert_with_an_old_date_is_mailed_like_any_other(world):
    world.put([alert("F-0", day=8)])
    world.run()
    partitioner_run("partition_1600")
    # It reaches the data today but carries the date of a month ago, in a week long since partitioned.
    world.put([alert("F-0", day=8), alert("F-OLD", unit="BULL-035", month=10, day=14)])
    result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert result.sent == 1 and "BULL-035" in world.mail.subjects[0]


def test_an_alert_that_becomes_alta_later_is_eligible_then(world):
    world.put([alert("F-0"), alert("F-1", "medium", unit="BULL-035")])
    world.run()
    partitioner_run("partition_1600")
    world.put([alert("F-0"), alert("F-1", "high", unit="BULL-035")])  # same FusionID, severity now published as high
    assert hs.run_check("emin", WEDNESDAY, day_time(16, 0)).sent == 1


def test_several_new_alta_alerts_are_one_email_each_oldest_first_never_grouped(world):
    world.put([alert("F-0")])
    world.run()
    partitioner_run("partition_1600")
    world.put([alert("F-0"), alert("F-3", unit="U3", hour=18), alert("F-1", unit="U1", hour=10), alert("F-2", unit="U2", hour=12)])
    result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert (result.pending, result.sent) == (3, 3)
    assert [("U1" in s, "U2" in s, "U3" in s) for s in world.mail.subjects] == [(True, False, False), (False, True, False), (False, False, True)]
    assert all(html.count("generó una alerta de severidad alta") == 1 for _, html, _ in world.mail.calls)


# --------------------------------------------------------------------------- activation: no backfill


def test_the_first_activation_records_the_existing_alta_alerts_as_baseline_without_sending(world):
    world.put([alert("F-1"), alert("F-2"), alert("F-3", "medium")])
    result = world.run()
    assert (result.status, result.baseline, result.sent) == ("ok", 2, 0) and world.mail.calls == []
    entries = store.entries("emin")
    assert {k: v["status"] for k, v in entries.items()} == {"F-1": "baseline", "F-2": "baseline"}
    partitioner_run("partition_1600")
    assert hs.run_check("emin", WEDNESDAY, day_time(16, 0)).sent == 0   # still nothing: they are handled


def test_only_alerts_that_appear_after_activation_are_mailed(world):
    world.put([alert("F-1")])
    world.run()
    partitioner_run("partition_1600")
    world.put([alert("F-1"), alert("F-9", unit="BULL-035")])
    hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert len(world.mail.calls) == 1 and "BULL-035" in world.mail.subjects[0]
    assert store.entries("emin")["F-1"]["status"] == "baseline" and store.entries("emin")["F-9"]["status"] == "sent"


def test_a_first_check_that_cannot_read_the_alerts_activates_nothing(world, caplog):
    def broken(client):
        raise OSError("disk")

    with caplog.at_level(logging.ERROR):
        result = hs.run_check("emin", WEDNESDAY, NOON, loader=broken)
    assert result.status == "failed" and not store.is_activated("emin") and world.mail.calls == []


# --------------------------------------------------------------------------- never twice


def test_the_same_alert_is_not_mailed_again_in_later_checks(world):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600")
    partitioner_run("partition_2000")
    assert hs.run_check("emin", WEDNESDAY, day_time(16, 0)).sent == 1
    assert hs.run_check("emin", WEDNESDAY, day_time(20, 0)).sent == 0
    assert len(world.mail.calls) == 1


def test_it_survives_a_restart_and_an_s3_to_efs_refresh_of_the_data_folder(world, tmp_path, monkeypatch):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600")
    hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    # The refresh deletes every local file S3 does not have, then restores the partitions it does have.
    import shutil

    shutil.rmtree(tmp_path / "alerts")
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    from src.mailing import high_severity_store

    __import__("importlib").reload(high_severity_store)  # a new process knows nothing but the file
    partitioner_run("partition_2000")
    assert hs.run_check("emin", WEDNESDAY, day_time(20, 0)).sent == 0
    assert len(world.mail.calls) == 1
    assert not str(store.path_for("emin")).startswith(str(tmp_path / "alerts"))   # the list is outside the data folder


def test_the_handled_list_is_not_inside_the_data_root(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path / "data"))
    assert (tmp_path / "data") not in store.path_for("emin").parents


def test_two_workers_running_the_same_slot_send_once(world):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600")
    results = []
    threads = [threading.Thread(target=lambda: results.append(hs.run_check("emin", WEDNESDAY, day_time(16, 0)))) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r.status for r in results) == ["ok"] + ["skipped"] * 5
    assert len(world.mail.calls) == 1
    assert state.read("emin", WEDNESDAY, kind=hs.marker_kind(day_time(16, 0)))["status"] == "ok"


def test_two_overlapping_checks_of_different_slots_still_send_each_alert_once(world):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0")] + [alert(f"F-{i}", unit=f"U{i}", hour=10 + i) for i in range(1, 6)])
    partitioner_run("partition_1600")
    partitioner_run("partition_2000")
    world.mail.delay = 0.02
    threads = [threading.Thread(target=hs.run_check, args=("emin", WEDNESDAY, s)) for s in (day_time(16, 0), day_time(20, 0))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(s.split("·")[2].split("(")[0].strip() for s in world.mail.subjects) == [f"U{i}" for i in range(1, 6)]


def test_a_failed_send_leaves_the_alert_pending_and_the_next_check_mails_it(world, caplog):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035"), alert("F-2", unit="U2")])
    partitioner_run("partition_1600")
    partitioner_run("partition_2000")
    world.mail.refuse = {"BULL-035"}
    with caplog.at_level(logging.ERROR):
        first = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert (first.status, first.sent, first.failed) == ("failed", 1, 1)             # one failure does not stop the others
    assert any("F-1" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    assert state.read("emin", WEDNESDAY, kind=hs.marker_kind(day_time(16, 0)))["status"] == "failed"
    assert "F-1" not in store.entries("emin")
    world.mail.refuse = set()
    second = hs.run_check("emin", WEDNESDAY, day_time(20, 0))
    assert (second.status, second.sent) == ("ok", 1) and "BULL-035" in world.mail.subjects[-1]


def test_a_crash_in_the_transport_leaves_it_pending_not_lost(world, monkeypatch):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600")

    def boom(*args):
        raise RuntimeError("socket")

    result = hs.run_check("emin", WEDNESDAY, day_time(16, 0), send=boom)
    assert result.status == "failed" and "F-1" not in store.entries("emin")


def test_an_alert_with_outcome_unknown_keeps_its_claim_and_is_never_mailed_again(world, caplog):
    """Spec 1, change 3: the transport did not answer in time; the mail may have gone out."""
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600")
    calls = []

    def timed_out(subject, html, to):
        calls.append(subject)
        return delivery.unknown_result()

    with caplog.at_level(logging.ERROR):
        first = hs.run_check("emin", WEDNESDAY, day_time(16, 0), send=timed_out)
    assert (first.status, first.unknown, first.sent) == ("failed", 1, 0) and "unknown" in first.detail
    assert any("UNKNOWN" in r.getMessage() for r in caplog.records)
    assert store.entries("emin")["F-1"]["status"] == "sending"   # the claim stays
    partitioner_run("partition_2000")
    second = hs.run_check("emin", WEDNESDAY, day_time(20, 0))
    assert second.sent == 0 and world.mail.calls == [] and len(calls) == 1


def test_an_alert_left_sending_by_a_dead_process_is_never_mailed_twice(world, caplog):
    world.put([alert("F-0")])
    world.run()
    assert store.begin_send("emin", "F-1")             # a process claimed it and died before recording the result
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600")
    assert hs.run_check("emin", WEDNESDAY, day_time(16, 0)).sent == 0 and world.mail.calls == []


def test_a_damaged_handled_list_stops_the_check_instead_of_mailing_the_history(world, caplog):
    world.put([alert("F-0")])
    world.run()
    store.path_for("emin").write_text("{not json", encoding="utf-8")
    partitioner_run("partition_1600")
    with caplog.at_level(logging.ERROR):
        result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert result.status == "failed" and world.mail.calls == []


# --------------------------------------------------------------------------- gate and schedule


def test_the_checks_are_due_at_0830_1230_1630_and_2030_for_the_grace_window_only():
    for hour, slot in ((8, 8), (12, 12), (16, 16), (20, 20)):
        assert hs.due_checks(at(WEDNESDAY, hour, 30)) == [("emin", WEDNESDAY, day_time(slot, 0))]
        assert hs.due_checks(at(WEDNESDAY, hour, 44)) == [("emin", WEDNESDAY, day_time(slot, 0))]
        assert hs.due_checks(at(WEDNESDAY, hour, 45)) == []
        assert hs.due_checks(at(WEDNESDAY, hour, 29)) == []
    assert hs.due_checks(at(WEDNESDAY, 10, 30)) == []      # the fleet-status time is not a check
    for offset in range(7):                                  # every day, not only Wednesday
        assert hs.due_checks(at(date(2026, 12, 7 + offset), 12, 30))


def test_the_weekly_summary_does_not_change(monkeypatch):
    assert config.MAILING_SCHEDULES["emin"] == {"frequency": "weekly", "weekday": "wednesday", "time": "12:30"}
    assert config.MAILING_SCHEDULES["capstone"] == {"frequency": "weekly", "weekday": "wednesday", "time": "08:30"}
    sched = MailingScheduler(runner=lambda c, d: "sent", severity_runner=lambda *a: None, clock=lambda: at(WEDNESDAY, 12, 30))
    started = sched.tick(at(WEDNESDAY, 12, 30))
    assert started == [("emin", WEDNESDAY)]                  # `tick` still returns only the summaries
    assert sched.tick_high_severity(at(WEDNESDAY, 12, 30)) == [("emin", WEDNESDAY, NOON)]   # both start at 12:30, independent


def test_the_scheduler_starts_each_check_once_and_runs_the_given_runner():
    seen = []
    done = threading.Event()

    def runner(client, day, slot):
        seen.append((client, day, slot))
        done.set()

    sched = MailingScheduler(runner=lambda c, d: "sent", severity_runner=runner)
    now = at(WEDNESDAY, 16, 31)
    assert sched.tick_high_severity(now) == [("emin", WEDNESDAY, day_time(16, 0))]
    assert sched.tick_high_severity(at(WEDNESDAY, 16, 32)) == []
    assert done.wait(2) and seen == [("emin", WEDNESDAY, day_time(16, 0))]


def test_nothing_is_sent_when_the_preceding_run_failed_and_the_alerts_are_mailed_after_the_next_ok_run(world, caplog):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600", status="failed")
    with caplog.at_level(logging.ERROR):
        result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert (result.status, result.sent) == ("failed", 0) and world.mail.calls == []
    assert any("partitioner dependency" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    partitioner_run("partition_2000")
    assert hs.run_check("emin", WEDNESDAY, day_time(20, 0)).sent == 1


@pytest.mark.parametrize("clients", [
    {"emin": {"status": "incomplete", "s3": "ok"}},
    {"emin": {"status": "complete", "s3": "mismatch"}},
    {"capstone": {"status": "complete", "s3": "ok"}},
])
def test_nothing_is_sent_when_the_client_was_not_complete_in_the_run(world, clients):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600", clients=clients)
    assert hs.run_check("emin", WEDNESDAY, day_time(16, 0)).status == "failed" and world.mail.calls == []


def test_nothing_is_sent_when_there_was_no_run_at_all(mail, monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, [alert("F-0")])
    assert hs.run_check("emin", WEDNESDAY, NOON).status == "failed" and mail.calls == [] and not store.is_activated("emin")


@pytest.mark.parametrize("status", ["test", "development", "", "staging"])
def test_non_production_machines_send_nothing_and_record_nothing(world, monkeypatch, status):
    monkeypatch.setenv("DEPLOY_STATUS", status)
    world.put([alert("F-0")])
    result = world.run()
    assert result.status == "skipped" and world.mail.calls == [] and not store.is_activated("emin")
    assert state.read("emin", WEDNESDAY, kind=hs.marker_kind(NOON)) is None


def test_each_check_is_recorded_running_then_ok_or_failed(world):
    seen = {}

    def loader(client):
        seen["during"] = state.read("emin", WEDNESDAY, kind=hs.marker_kind(NOON))["status"]
        return hs.load_alerts(client)

    world.put([alert("F-0")])
    hs.run_check("emin", WEDNESDAY, NOON, loader=loader)
    assert seen["during"] == "running" and state.read("emin", WEDNESDAY, kind=hs.marker_kind(NOON))["status"] == "ok"
    assert hs.run_check("emin", WEDNESDAY, NOON).status == "skipped"           # a slot is never checked twice


def test_the_check_logs_client_slot_run_and_the_four_counts(world, caplog):
    world.put([alert("F-0")])
    with caplog.at_level(logging.INFO):
        world.run()
    line = next(r.getMessage() for r in caplog.records if "high-severity alerts check" in r.getMessage())
    for fragment in ("client=emin", "slot=12:00", "partition_run=partition_1200 status=ok", "pending=0", "sent=0", "failed=0", "baseline=1"):
        assert fragment in line


def test_the_check_uses_a_fresh_s3_refresh_per_slot(world, monkeypatch):
    from src.mailing import data_sync

    monkeypatch.setenv("SYNC_DATA", "true")
    monkeypatch.setattr(config, "SYNC_DATA_BEFORE_SCHEDULED_SEND", True)
    ran = []
    monkeypatch.setattr(data_sync, "_s3_sync", lambda: ran.append(1))
    world.put([alert("F-0")])
    data_sync.sync_before_send(WEDNESDAY)                                     # the weekly summary's refresh of the day
    world.run()
    partitioner_run("partition_1600")
    hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert len(ran) == 3                                                       # summary + 12:30 check + 16:30 check


# --------------------------------------------------------------------------- per-client switch


def test_a_client_without_the_feature_receives_nothing(world, monkeypatch):
    monkeypatch.setattr(config, "HIGH_SEVERITY_ALERT_CLIENTS", frozenset())
    world.put([alert("F-0")])
    assert world.run().status == "skipped" and world.mail.calls == [] and hs.due_checks(at(WEDNESDAY, 12, 30)) == []


def test_the_shipped_configuration_turns_it_on_for_emin_only():
    import importlib

    fresh = importlib.reload(config)
    try:
        assert fresh.HIGH_SEVERITY_ALERT_CLIENTS == frozenset({"emin"})
        assert fresh.high_severity_enabled("EMIN") and not fresh.high_severity_enabled("capstone")
    finally:
        importlib.reload(config)


def test_enabling_another_client_needs_configuration_only(world, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HIGH_SEVERITY_ALERT_CLIENTS", frozenset({"emin", "capstone"}))
    partitioner_run("partition_1200", day=date(2026, 12, 10), clients={"emin": {"status": "complete", "s3": "ok"},
                                                                       "capstone": {"status": "complete", "s3": "ok"}})
    day = date(2026, 12, 10)
    publish(monkeypatch, tmp_path, [alert("C-0", unit="CA-90")], client="capstone")
    hs.run_check("capstone", day, NOON)
    publish(monkeypatch, tmp_path, [alert("C-0", unit="CA-90"), alert("C-1", unit="CA-82", system="Sistema de Frenado")], client="capstone")
    partitioner_run("partition_1600", day=day, clients={"capstone": {"status": "complete", "s3": "ok"}})
    assert hs.run_check("capstone", day, day_time(16, 0)).sent == 1
    assert "Capstone" in world.mail.subjects[-1] and "CA-82" in world.mail.subjects[-1]
    assert len(hs.due_checks(at(day, 12, 30))) == 2


def test_with_the_feature_on_and_no_severity_column_nothing_is_sent_and_an_error_is_logged_every_check(world, caplog):
    rows = [alert("F-0"), alert("F-1")]
    for row in rows:
        del row[config.HIGH_SEVERITY_COLUMN]
    world.put(rows)
    partitioner_run("partition_1600")
    for slot in (NOON, day_time(16, 0)):
        caplog.clear()
        with caplog.at_level(logging.ERROR):
            result = hs.run_check("emin", WEDNESDAY, slot)
        assert result.status == "failed" and config.HIGH_SEVERITY_COLUMN in (result.detail or "")
        assert any(config.HIGH_SEVERITY_COLUMN in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    assert world.mail.calls == [] and not store.is_activated("emin")      # nothing recorded: the backlog is not turned into mail


def test_the_unit_filter_of_the_mail_scope_is_respected(world, unit_filter_config):
    unit_filter_config("enabled: true\nclients:\n  emin:\n    units:\n      - CF027\n")
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="CF-027"), alert("F-2", unit="BULL-035")])
    partitioner_run("partition_1600")
    result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert result.sent == 1 and "CF-027" in world.mail.subjects[0] and "BULL-035" not in world.mail.subjects[0]


# --------------------------------------------------------------------------- severity reaches the mail


def test_severity_is_carried_through_the_partitions_and_the_loaders(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, [alert("F-0", "high"), alert("F-1", "medium")])
    from src.data.loaders import load_alerts_for_scope

    frame = load_alerts_for_scope("emin")
    assert dict(zip(frame["FusionID"], frame["severity"])) == {"F-0": "high", "F-1": "medium"}


# --------------------------------------------------------------------------- the e-mail


def mail_for(**overrides):
    base = dict(fusion_id="F-1783624380", unit="CF-027", system_stored="Sistema de Motor", system_label="Sistema de Motor",
                event="Válvula EGR", observed=datetime(2026, 12, 9, 11, 5), diagnosis="Diagnóstico: Presión anómala.")
    base.update(overrides)
    return hs.build_content("emin", hs.HighSeverityAlert(**base), hs.alert_url(base["fusion_id"]))


def text_of(html: str) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.replace("&nbsp;", "").replace("&#9679;", ""))).strip()
    return text.replace(" .", ".")  # a link at the end of a sentence leaves a space before its full stop


def test_subject_preview_header_rows_diagnosis_button_and_footer_match_the_copy():
    content = mail_for()
    html, text = content.html, text_of(content.html)
    assert content.subject == "EMIN · Alerta de severidad alta · CF-027 (Sistema de Motor)"
    assert "Válvula EGR · 09-12-2026 11:05. Le pedimos revisar la unidad." in html            # the preview text
    assert "ALERTA DE SEVERIDAD ALTA · EMIN" in html and "#0f172a" in html
    assert "CF-027 generó una alerta de severidad alta" in html
    assert "Observada el 09-12-2026 a las 11:05 (hora de Santiago)" in html
    assert "Le pedimos revisar la unidad. Este es el resumen de la alerta." in html
    order = [text.index(label) for label in ("Unidad CF-027", "Severidad Alta", "Sistema Sistema de Motor", "Evento Válvula EGR", "Observada 09-12-2026 11:05")]
    assert order == sorted(order)
    assert "Diagnóstico Diagnóstico: Presión anómala. Texto redactado por IA a partir de los datos de la alerta." in text
    assert "Ver la alerta en el dashboard" in html
    assert "Recibe este correo porque el aviso por cada alerta de severidad alta está activado para EMIN. Se envía un correo por alerta. " \
           "El resumen semanal de alertas no cambia. Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai." in text


def test_the_severity_chip_is_red_with_white_text_and_says_alta():
    html = mail_for().html
    assert re.search(r'background-color:#d62839;color:#ffffff[^>]*>Alta</span>', html)


def test_the_footer_support_address_is_a_mailto_link():
    assert '<a href="mailto:tds@coddi.ai"' in mail_for().html


def test_the_button_opens_vista_detallada_on_that_alert_and_is_big_enough():
    html = mail_for(fusion_id="F-3a7d b&1").html
    assert 'href="https://dash.example/app/monitoring/alerts?alert=F-3a7d%20b%261"' in html
    assert re.search(r'padding:15px 24px[^"]*line-height:20px', html)                          # 15 + 20 + 15 = 50 px >= 48
    assert 'bgcolor="#1d4ed8"' in html and "color:#ffffff" in html


def test_the_dashboard_link_resolves_to_the_page_that_selects_the_alert():
    """The page registers `/monitoring/alerts`, takes `?alert=<FusionID>` and opens Vista Detallada on it (importing the
    page needs a Dash app, so its source is read instead)."""
    from pathlib import Path

    root = Path(hs.__file__).resolve().parents[2]
    page = (root / "dashboard" / "pages" / "monitoring_alerts.py").read_text(encoding="utf-8")
    assert f'path="{hs.ALERTS_PAGE_PATH}"' in page and "def layout(unit=None, alert=None" in page
    assert hs.ALERTS_PAGE_PATH == alert_summary.ALERTS_PAGE_PATH
    tab = (root / "dashboard" / "tabs" / "tab_alerts.py").read_text(encoding="utf-8")
    assert "value='detail' if alert else 'general'" in tab
    callbacks = (root / "dashboard" / "callbacks" / "alerts_callbacks.py").read_text(encoding="utf-8")
    assert "def open_alert_from_url" in callbacks and "(url_seed or {}).get('alert')" in callbacks


def test_the_system_dot_uses_the_same_mapping_as_the_weekly_summary():
    for stored in ("Sistema de Motor", "Sistema de Frenado", "Tren de Fuerza", "Equipo"):
        expected = alert_summary.system_colors([stored])[stored]
        assert f'color:{expected};font-size:18px' in mail_for(system_stored=stored, system_label=stored).html


def test_a_system_missing_from_the_mapping_gets_a_light_grey_dot_and_is_logged(caplog):
    from dashboard.components import alerts_charts

    alerts_charts._UNMAPPED_SYSTEMS_LOGGED.discard(alerts_charts._fold_system("Sistema Nuevo"))
    with caplog.at_level(logging.WARNING):
        html = mail_for(system_stored="Sistema Nuevo", system_label="Sistema Nuevo").html
    assert 'color:#d0d5db;font-size:18px' in html and "Sistema Nuevo" in html
    assert any("Sistema Nuevo" in r.getMessage() for r in caplog.records)


def test_without_a_diagnosis_the_box_says_no_disponible_and_the_ai_note_is_omitted():
    content = mail_for(diagnosis="")
    text = text_of(content.html)
    assert "Diagnóstico No disponible" in text and "Texto redactado por IA" not in text


def test_without_a_system_the_row_says_sin_sistema_with_a_grey_dot_and_the_subject_has_no_parentheses():
    content = mail_for(system_stored="", system_label="")
    assert content.subject == "EMIN · Alerta de severidad alta · CF-027" and "(" not in content.subject
    assert "Sistema Sin sistema" in text_of(content.html) and 'color:#d0d5db;font-size:18px' in content.html


def test_without_a_trigger_the_row_says_sin_evento_registrado_and_the_preview_starts_with_the_date():
    content = mail_for(event="")
    assert "Evento Sin evento registrado" in text_of(content.html)
    assert re.search(r'overflow:hidden[^>]*>09-12-2026 11:05\. Le pedimos revisar la unidad\.</div>', content.html)


def test_each_fallback_produces_a_complete_email():
    content = mail_for(event="", system_stored="", system_label="", diagnosis="", observed=None)
    for piece in ("CF-027 generó una alerta de severidad alta", "Ver la alerta en el dashboard", "tds@coddi.ai", "Sin sistema",
                  "Sin evento registrado", "No disponible"):
        assert piece in content.html
    assert content.html.rstrip().endswith("</html>")


def test_values_with_html_characters_are_shown_as_text():
    content = mail_for(unit="<b>CF&027</b>", event="<script>alert(1)</script>", diagnosis='Línea 1 <img src=x onerror=1>\nLínea "2" & más',
                       system_stored="Sistema <i>X</i>", system_label="Sistema <i>X</i>")
    html = content.html
    for raw in ("<b>CF&027</b>", "<script>", "<img src=x", "<i>X</i>"):
        assert raw not in html
    assert "&lt;b&gt;CF&amp;027&lt;/b&gt;" in html and "&lt;script&gt;" in html and "&lt;img src=x onerror=1&gt;" in html
    assert "Línea 1 &lt;img" in html and "<br>" in html and "Línea &#34;2&#34; &amp; más" in html


def test_the_diagnosis_is_published_text_not_recased_not_shortened():
    long = "DIAGNÓSTICO: ESTO está en MAYÚSCULAS y minúsculas. " + "Detalle largo. " * 80
    text = text_of(mail_for(diagnosis=long).html)
    assert long.strip() in text


def test_the_subject_is_a_single_line_even_if_the_data_is_not():
    alert = hs.HighSeverityAlert(fusion_id="F-1", unit="CF\n027", system_stored="Motor", system_label="Mo\r\ntor")
    # alert_from_row collapses it; build_content trusts what it is given, so the collapse is tested at the source
    row = pd.Series({"FusionID": "F-1", "UnitId": "CF\n027", "sistema": "Sistema de Motor", "system_display": "Mo\r\ntor",
                     "signal_key": "x", "signal_display": "Ev\nento", "Timestamp": pd.Timestamp("2026-12-09 14:05"), "mensaje_ia": "m"})
    built = hs.alert_from_row(row)
    assert "\n" not in built.unit and "\n" not in built.system_label and "\n" not in built.event
    assert alert.fusion_id == "F-1"


def test_the_time_is_shown_in_santiago_time():
    row = pd.Series({"FusionID": "F-1", "UnitId": "U", "sistema": "Sistema de Motor", "system_display": "Motor",
                     "signal_key": "x", "signal_display": "Evento", "Timestamp": pd.Timestamp("2026-12-09 14:05"), "mensaje_ia": "m"})
    assert hs.alert_from_row(row).observed == datetime(2026, 12, 9, 11, 5)      # UTC-3 in summer
    winter = row.copy()
    winter["Timestamp"] = pd.Timestamp("2026-07-09 14:05")
    assert hs.alert_from_row(winter).observed == datetime(2026, 7, 9, 10, 5)    # UTC-4 in winter


def test_the_email_has_no_wide_fixed_elements_for_a_phone():
    html = mail_for().html
    assert 'width="640"' in html and "max-width:640px" in html and "width:100%" in html
    assert not re.search(r"width:\s*(?:[7-9]\d\d|\d{4,})px", html)           # nothing wider than the card
    assert "min-width" not in html


def test_the_end_to_end_email_carries_the_page_labels_of_the_alert(world):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-7", unit="BULL-035", system="Sistema de Frenado", event="['Válvula EGR']",
                              message="Diagnóstico: freno.\nCausa probable: desgaste.")])
    partitioner_run("partition_1600")
    hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    [(subject, html, to)] = world.mail.calls
    text = text_of(html)
    assert subject.startswith("EMIN · Alerta de severidad alta · BULL-035 (")
    assert "Observada el 08-12-2026 a las 11:00" in html and "alert=F-7" in html
    assert "Diagnóstico: freno." in text and "Causa probable: desgaste." in text


def test_the_new_text_is_in_both_catalogs():
    import json
    from pathlib import Path

    root = Path(hs.__file__).resolve().parents[2] / "src" / "i18n" / "locales"
    keys = {name: {k for k in json.loads((root / f"{name}.json").read_text(encoding="utf-8")) if k.startswith("high_severity_mail.")}
            for name in ("es", "en")}
    assert keys["es"] == keys["en"] and len(keys["es"]) >= 20


# --------------------------------------------------------------------------- Spec 1, change 4: mails read V1


@pytest.fixture
def v2_switched_on(monkeypatch):
    """The Alerts V2 switch on for every client, with a V2 reader that fails if anything reaches it."""
    from src.data import loaders
    from src.data.alerts_v2 import config as alerts_v2_config

    class NoV2:
        def __getattr__(self, name):
            def refuse(*args, **kwargs):
                raise AssertionError(f"an alert mail read V2 ({name})")
            return refuse

    monkeypatch.setattr(alerts_v2_config, "active", lambda client: True)
    monkeypatch.setattr(loaders, "_alerts_v2", lambda: NoV2())


def test_with_v2_on_the_mails_still_read_v1_and_warn(world, v2_switched_on, caplog):
    from src.data import loaders
    from src.mailing.alerts_v1 import V2_WARNING

    world.put([alert("F-0"), alert("F-1", unit="BULL-035", severidad="low")])
    with caplog.at_level(logging.WARNING):
        frame = hs.load_alerts("emin")
        period = alert_summary.load_period_data("emin", date(2026, 12, 1), date(2026, 12, 14))
        newest = alert_summary._newest_alert("emin")
    assert sorted(frame["FusionID"]) == ["F-0", "F-1"]
    assert {r.alert_id for r in period.records} == {"F-0", "F-1"}
    assert newest.startswith("2026-12-08")
    warnings = [r for r in caplog.records if V2_WARNING in r.getMessage() and r.levelno == logging.WARNING]
    assert len(warnings) == 2 and all("emin" in r.getMessage() for r in warnings)
    with pytest.raises(AssertionError, match="read V2"):  # outside a mail the page keeps following the switch
        loaders.load_alerts_for_scope("emin")


def test_with_v2_off_the_mails_read_v1_without_the_warning(world, caplog, monkeypatch):
    from src.data.alerts_v2 import config as alerts_v2_config
    from src.mailing.alerts_v1 import V2_WARNING

    monkeypatch.setattr(alerts_v2_config, "active", lambda client: False)  # whatever the working copy says

    world.put([alert("F-0")])
    with caplog.at_level(logging.WARNING):
        assert list(hs.load_alerts("emin")["FusionID"]) == ["F-0"]
    assert not any(V2_WARNING in r.getMessage() for r in caplog.records)


def test_a_run_failed_only_by_another_client_still_lets_this_clients_mail_go(world):
    """Spec 1, change 2: EMIN complete, Capstone incomplete in the same run -> EMIN's mail goes."""
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600", status="failed",
                    clients={"emin": {"status": "complete", "s3": "ok"}, "capstone": {"status": "incomplete", "s3": "skipped"}})
    result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert (result.status, result.sent) == ("ok", 1)


def test_a_run_in_which_this_client_was_incomplete_gates_it_with_its_name(world):
    world.put([alert("F-0")])
    world.run()
    world.put([alert("F-0"), alert("F-1", unit="BULL-035")])
    partitioner_run("partition_1600", status="failed",
                    clients={"emin": {"status": "incomplete", "s3": "skipped"}, "capstone": {"status": "complete", "s3": "ok"}})
    result = hs.run_check("emin", WEDNESDAY, day_time(16, 0))
    assert result.status == "failed" and result.sent == 0 and "emin was not complete" in result.detail

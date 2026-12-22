"""Mailing Spec 2: state store, config store, partitioner run record and gate reader, targeted pull, switches."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.data import partition_pull, partition_run_record, partition_scheduler as ps
from src.mailing import (
    ReportContent, config, config_store, delivery, high_severity_store, periods, recipients, register_report_builder,
    report, run_scheduled, state, state_store, store_backend, store_migration,
)
from src.mailing import fleet_history_store, targeted_pull
from src.mailing.scheduler import MailingScheduler
from tests.mailing_store_support import ConditionalS3, store_env  # noqa: F401 - fixture

SANTIAGO = ZoneInfo("America/Santiago")
WEDNESDAY = date(2026, 12, 2)
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def hermetic(monkeypatch, tmp_path, store_env):  # noqa: F811
    monkeypatch.setattr(config, "_DOTENV_LOADED", True)
    for name in ("ALERT_PARTITIONS_TIMES", "ALERT_PARTITIONS_TIMEZONE", "MAILING_SCHEDULER_GRACE_MINUTES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEPLOY_STATUS", "test")
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "mailing"))
    monkeypatch.setenv("ALERT_PARTITIONS_STATE_DIR", str(tmp_path / "partitions"))
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("LAMBDA_FUNCTION_NAME", "arn:aws:lambda:us-east-1:111122223333:function:x")
    monkeypatch.setenv("MAILING_RETRY_DELAYS", "1")
    monkeypatch.setenv("SYNC_DATA", "false")
    monkeypatch.setattr(config, "MAILING_PARTITION_DEPENDENCY", frozenset())
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset())
    __import__("src.mailing.data_sync", fromlist=["x"])._DONE.clear()


@pytest.fixture
def mail(monkeypatch):
    box = {"sent": [], "results": []}

    def fake_send(subject, html, emails):
        box["sent"].append(list(emails))
        return box["results"].pop(0) if box["results"] else delivery.DeliveryResult(True)

    monkeypatch.setattr(delivery, "send_email", fake_send)

    def build(request):
        return ReportContent(subject=periods.build_subject(request.send_date), html="<p>x</p>", meta={"total": 1})

    register_report_builder(report.ALERT_SUMMARY, build)
    yield box
    report.unregister_report_builder(report.ALERT_SUMMARY)


def s3_backend(s3=None):
    return store_backend.S3Backend(s3 or ConditionalS3(), "bucket", "")


# =========================================================================== backends


@pytest.mark.parametrize("make", ["file", "s3"])
def test_create_is_exactly_once_across_threads(make, tmp_path):
    backend = store_backend.FileBackend(tmp_path / "b") if make == "file" else s3_backend()
    wins = []
    barrier = threading.Barrier(16)

    def worker(n):
        barrier.wait()
        wins.append(backend.create("mailing/development/claims/x/emin/k.json", {"n": n}))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(16)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert wins.count(True) == 1


@pytest.mark.parametrize("make", ["file", "s3"])
def test_replace_refuses_a_stale_version(make, tmp_path):
    backend = store_backend.FileBackend(tmp_path / "b") if make == "file" else s3_backend()
    assert backend.create("k.json", {"v": 1})
    _, version = backend.get("k.json")
    assert backend.replace("k.json", {"v": 2}, version)
    assert not backend.replace("k.json", {"v": 3}, version)  # someone changed it since it was read
    assert backend.get("k.json")[0] == {"v": 2}
    assert backend.list("") == ["k.json"]


def test_the_store_refuses_the_mirrored_prefix():
    with pytest.raises(store_backend.StoreUnavailable):
        store_backend.S3Backend(ConditionalS3(), "bucket", "MultiTechnique Alerts/mailing")


def test_an_unreachable_s3_raises_store_unavailable():
    s3 = ConditionalS3()
    s3.down = True
    with pytest.raises(store_backend.StoreUnavailable):
        s3_backend(s3).create("k.json", {})


@pytest.mark.skipif(not os.getenv("MAILING_STORE_LIVE_TEST_BUCKET"), reason="needs a scratch bucket (owner's approval)")
def test_real_s3_conditional_create_on_a_scratch_prefix():  # pragma: no cover - run by hand with approval
    import boto3
    import uuid

    s3 = boto3.client("s3")
    backend = store_backend.S3Backend(s3, os.environ["MAILING_STORE_LIVE_TEST_BUCKET"], f"mailing-scratch/{uuid.uuid4().hex}")
    results = []
    threads = [threading.Thread(target=lambda: results.append(backend.create("claim.json", {"x": 1}))) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count(True) == 1
    s3.delete_object(Bucket=backend.bucket, Key=backend._key("claim.json"))


# =========================================================================== state store and switches


def test_keys_carry_the_environment(monkeypatch):
    assert state_store.claim_key("weekly_summary", "EMIN", "2026-W48").startswith("mailing/development/claims/")
    monkeypatch.setenv("DEPLOY_STATUS", "POC")
    assert state_store.claim_key("weekly_summary", "emin", "2026-W48").startswith("mailing/production/")


def test_default_switches_write_nothing_to_the_store(mail, store_env):  # noqa: F811
    assert run_scheduled("emin", WEDNESDAY) == "sent"
    assert not Path(store_env).exists() or not list(Path(store_env).rglob("*.json"))


def test_dual_write_keeps_files_and_store_identical(monkeypatch, mail):
    monkeypatch.setenv("MAILING_STATE_DUAL_WRITE", "true")
    assert run_scheduled("emin", WEDNESDAY) == "sent"
    assert run_scheduled("capstone", WEDNESDAY) == "sent"
    assert fleet_history_store.claim("fleet_critical", "emin", date(2026, 11, 30))
    fleet_history_store.finish("fleet_critical", "emin", date(2026, 11, 30), "ok", snapshot={"CT-1": [3, "rojo", 2.0]})
    record = state_store.read("weekly_summary", "emin", state.period_week(date(2026, 11, 23)))
    assert record["status"] == "sent" and record["scheduled_date"] == WEDNESDAY.isoformat()
    assert store_migration.compare() == []


def test_with_reads_from_the_store_the_store_decides_and_files_are_still_written(monkeypatch, mail):
    monkeypatch.setenv("MAILING_STATE_READ", "store")
    week = state.period_week(date(2026, 11, 23))
    assert state_store.claim("weekly_summary", "emin", week)  # another machine already took the week
    assert run_scheduled("emin", WEDNESDAY) == "skipped" and mail["sent"] == []
    assert run_scheduled("capstone", WEDNESDAY) == "sent"
    assert state.read("capstone", WEDNESDAY)["status"] == "sent"  # file kept for one more week


def test_an_unreachable_state_store_sends_nothing(monkeypatch, mail, caplog):
    monkeypatch.setenv("MAILING_STATE_READ", "store")
    s3 = ConditionalS3()
    s3.down = True
    store_backend.set_backend(s3_backend(s3))
    with caplog.at_level(logging.ERROR):
        assert run_scheduled("emin", WEDNESDAY) == "skipped"
    assert mail["sent"] == [] and "NOTHING is sent" in caplog.text


def test_rollback_from_store_reads_returns_to_the_files(monkeypatch, mail):
    monkeypatch.setenv("MAILING_STATE_READ", "store")
    assert run_scheduled("emin", WEDNESDAY) == "sent"
    monkeypatch.setenv("MAILING_STATE_READ", "files")  # second switch: reads back from the files
    assert run_scheduled("emin", WEDNESDAY) == "skipped"  # the file marker written alongside still holds
    assert len(mail["sent"]) == 1


def test_a_process_killed_after_the_claim_is_not_resent_and_is_reported(monkeypatch, mail, caplog):
    monkeypatch.setenv("MAILING_STATE_READ", "store")
    week = state.period_week(date(2026, 11, 23))
    assert state_store.claim("weekly_summary", "emin", week)  # claimed, then the process died before the answer
    backend = store_backend.get_backend()
    key = state_store.claim_key("weekly_summary", "emin", week)
    record, version = backend.get(key)
    record["claimed_at"] = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    assert backend.replace(key, record, version)
    assert run_scheduled("emin", WEDNESDAY) == "skipped" and mail["sent"] == []  # restart: nothing re-sent
    with caplog.at_level(logging.ERROR):
        stuck = state_store.report_stuck()
    assert [item["slot_key"] for item in stuck] == [week] and "NOT re-sent" in caplog.text


def test_an_unknown_outcome_is_recorded_in_the_store(monkeypatch, mail):
    monkeypatch.setenv("MAILING_STATE_READ", "store")
    mail["results"] = [delivery.unknown_result()]
    assert run_scheduled("emin", WEDNESDAY) == "unknown"
    assert state_store.read("weekly_summary", "emin", state.period_week(date(2026, 11, 23)))["status"] == "unknown"


_TWO_PROCESSES = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
from datetime import date
from src.mailing import config, delivery, periods, register_report_builder, report, run_scheduled, ReportContent
config._DOTENV_LOADED = True
config.MAILING_PARTITION_DEPENDENCY = frozenset(); config.MAILING_REQUIRE_ALERTS = frozenset()
register_report_builder(report.ALERT_SUMMARY, lambda r: ReportContent(periods.build_subject(r.send_date), "<p>x</p>", {}))
def send(subject, html, emails):
    with open(sys.argv[2], "a", encoding="utf-8") as h: h.write(os.environ["MAILING_STATE_DIR"] + "\n")
    return delivery.DeliveryResult(True)
delivery.send_email = send
print(run_scheduled("emin", date(2026, 12, 2)))
'''


def test_two_processes_with_separate_folders_sharing_only_the_store_send_once(tmp_path):
    sent_log = tmp_path / "sent.log"
    env = dict(os.environ, DEPLOY_STATUS="test", MAILING_STATE_READ="store", MAILING_STORE_BACKEND="file",
               MAILING_STORE_DIR=str(tmp_path / "shared_store"), SYNC_DATA="false", MAILING_RETRY_DELAYS="1",
               LAMBDA_FUNCTION_NAME="x", PYTHONPATH=str(REPO))
    processes = []
    for name in ("a", "b"):
        env_n = dict(env, MAILING_STATE_DIR=str(tmp_path / f"local_{name}"))
        processes.append(subprocess.Popen([sys.executable, "-c", _TWO_PROCESSES, str(REPO), str(sent_log)],
                                          env=env_n, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    outcomes = sorted(p.communicate(timeout=120)[0].strip().splitlines()[-1] for p in processes)
    assert outcomes == ["sent", "skipped"]
    assert len(sent_log.read_text(encoding="utf-8").splitlines()) == 1


# =========================================================================== legacy import


def test_the_legacy_import_is_idempotent_keeps_the_snapshot_and_re_mails_nothing(monkeypatch, mail):
    assert run_scheduled("emin", WEDNESDAY) == "sent"
    assert high_severity_store.activate("emin", ["F-1", "F-2"]) == 2
    assert high_severity_store.begin_send("emin", "F-3")
    high_severity_store.mark_sent("emin", "F-3")
    monday = date(2026, 11, 30)
    assert fleet_history_store.claim("fleet_critical", "emin", monday)
    fleet_history_store.finish("fleet_critical", "emin", monday, "ok", snapshot={"CT-1": [31, "rojo", 4.0]},
                               reference_day="2026-11-29")

    dry = store_migration.import_legacy(dry_run=True)
    assert dry.created and not list(Path(store_backend.default_dir()).rglob("*.json"))
    first = store_migration.import_legacy(dry_run=False)
    assert len(first.created) == len(dry.created) and not first.unreadable
    assert store_migration.import_legacy(dry_run=False).created == []  # idempotent
    assert store_migration.compare() == []

    monkeypatch.setenv("MAILING_STATE_READ", "store")
    assert high_severity_store.handled_ids("emin") == {"F-1", "F-2", "F-3"}  # nothing pending again
    assert not high_severity_store.begin_send("emin", "F-1")
    assert fleet_history_store.monday_record("emin", monday + timedelta(days=3))["snapshot"] == {"CT-1": [31, "rojo", 4.0]}
    assert run_scheduled("emin", WEDNESDAY) == "skipped"


def test_high_severity_store_side_marks_failed_then_retries_and_records_unknown(monkeypatch):
    monkeypatch.setenv("MAILING_STATE_READ", "store")
    assert high_severity_store.activate("emin", ["F-0"]) == 1
    assert high_severity_store.begin_send("emin", "F-1")
    high_severity_store.release("emin", "F-1")  # rejected: kept as data, pending again
    assert state_store.ledger_get("high_severity", "emin", "F-1")["status"] == "failed"
    assert "F-1" not in high_severity_store.handled_ids("emin")
    assert high_severity_store.begin_send("emin", "F-1")
    high_severity_store.mark_unknown("emin", "F-1")
    assert state_store.ledger_get("high_severity", "emin", "F-1")["status"] == "unknown"
    assert not high_severity_store.begin_send("emin", "F-1")


# =========================================================================== config store


def test_the_seed_holds_exactly_todays_values():
    seed = config_store.build_seed()
    weekly = seed["services"]["weekly_summary"]["clients"]
    assert weekly["capstone"] == {"enabled": True, "weekday": "wednesday", "time": "08:30", "require_alerts": False}
    assert weekly["emin"] == {"enabled": True, "weekday": "wednesday", "time": "12:30", "require_alerts": False}
    # CDA (mailing Spec 1, change 1.2 and O-3 defaults): present but disabled, an empty week is not sent, no recipients yet.
    assert weekly["cda"] == {"enabled": False, "weekday": "wednesday", "time": "08:30", "require_alerts": True}
    assert seed["recipients"]["weekly_summary/cda"] == []
    assert seed["services"]["per_alert"]["clients"] == {"emin": {"enabled": True, "added_criteria": []}}
    fleet = seed["services"]["fleet"]["clients"]["emin"]
    assert (fleet["probe"], fleet["critical"], fleet["evolution"]) == (
        {"weekday": "monday", "time": "08:00"}, {"weekday": "monday", "time": "16:30"}, {"weekday": "thursday", "time": "18:00"})
    assert config_store.validate(seed) == []


def test_the_shipped_seed_has_capstone_require_alerts_and_emin_technical_only(monkeypatch):
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset({"capstone"}))
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", frozenset({"emin"}))
    seed = config_store.build_seed()
    assert seed["services"]["weekly_summary"]["clients"]["capstone"]["require_alerts"] is True
    emin = seed["recipients"]["weekly_summary/emin"]
    assert {c["group"] for c in emin if c["enabled"]} == {config.GROUP_TECHNICAL}


@pytest.mark.parametrize("list_name,client", [("weekly_summary/capstone", "capstone"), ("weekly_summary/emin", "emin")])
def test_the_seed_resolves_to_the_same_recipients_as_the_constants(monkeypatch, list_name, client):
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", frozenset({"emin"}))
    expected = recipients.scheduled_emails(client)
    seed = config_store.build_seed()
    assert recipients.dedupe(c["email"] for c in seed["recipients"][list_name] if c["enabled"]) == expected


def _seeded(monkeypatch):
    monkeypatch.setenv("MAILING_CONFIG_SOURCE", "store")
    assert config_store.initialize("tester")
    return config_store.read_current()[0]


def _edit(doc, change):
    doc = json.loads(json.dumps(doc))
    change(doc)
    return doc


@pytest.mark.parametrize("change,needle", [
    (lambda d: d["services"]["weekly_summary"]["clients"]["emin"].update(weekday="funday"), "weekday"),
    (lambda d: d["services"]["weekly_summary"]["clients"]["emin"].update(time="25:00"), "HH:MM"),
    (lambda d: d["services"]["weekly_summary"]["clients"].update(acme=dict(config_store.CDA_SEED)), "unknown client"),
    (lambda d: d["services"]["weekly_summary"]["clients"].update(emin=[{"weekday": "monday"}, {"weekday": "friday"}]), "one schedule"),
    (lambda d: d["recipients"]["weekly_summary/emin"].append({"name": "X", "email": "TDS@coddi.ai", "group": "coddi_technical", "enabled": True}), "duplicate"),
    (lambda d: d["recipients"]["weekly_summary/emin"].append({"name": "X", "email": "not-an-email", "group": "client", "enabled": True}), "e-mail"),
    (lambda d: [c.update(enabled=False) for c in d["recipients"]["weekly_summary/emin"]], "at least one enabled recipient"),
    (lambda d: d["technical"].update(grace_minutes=500), "grace_minutes"),
    (lambda d: d["technical"].update(retry_delays=[1, 2]), "retry_delays"),
])
def test_validation_refuses_bad_configurations(change, needle):
    problems = config_store.validate(_edit(config_store.build_seed(), change))
    assert any(needle in problem for problem in problems), problems


def test_a_saved_change_takes_effect_at_the_next_tick_with_an_audit_entry(monkeypatch):
    doc = _seeded(monkeypatch)
    started = []
    scheduler = MailingScheduler(runner=lambda client, day: started.append((client, day)) or "sent")
    friday = date(2026, 12, 4)
    assert scheduler.tick(datetime(2026, 12, 4, 9, 0, tzinfo=SANTIAGO)) == []
    new = _edit(doc, lambda d: d["services"]["weekly_summary"]["clients"]["emin"].update(weekday="friday", time="09:00"))
    new["recipients"]["weekly_summary/emin"].append({"name": "Nuevo", "email": "nuevo@coddi.ai", "group": "coddi_technical",
                                                      "enabled": True, "locked": False})
    saved = config_store.save(new, expected_version=1, actor="admin-a")
    assert saved["version"] == 2
    assert scheduler.tick(datetime(2026, 12, 4, 9, 1, tzinfo=SANTIAGO)) == [("emin", friday)]
    assert "nuevo@coddi.ai" in recipients.scheduled_emails("emin")
    entry = config_store.audit_entries()[0]
    assert entry["actor"] == "admin-a" and entry["version"] == 2
    assert any(c["path"] == "services.weekly_summary.clients.emin.weekday" and c["old"] == "wednesday"
               and c["new"] == "friday" for c in entry["changes"])
    for w in scheduler._workers:
        w.join(2)


def test_a_concurrent_change_is_refused(monkeypatch):
    doc = _seeded(monkeypatch)
    config_store.save(_edit(doc, lambda d: d["technical"].update(grace_minutes=20)), 1, "a")
    with pytest.raises(config_store.ConfigConflict):
        config_store.save(_edit(doc, lambda d: d["technical"].update(grace_minutes=25)), 1, "b")


def test_moving_the_day_after_a_send_in_the_same_week_does_not_send_again(monkeypatch, mail):
    doc = _seeded(monkeypatch)
    assert run_scheduled("emin", WEDNESDAY) == "sent"
    config_store.save(_edit(doc, lambda d: d["services"]["weekly_summary"]["clients"]["emin"].update(weekday="friday")), 1, "a")
    assert run_scheduled("emin", WEDNESDAY + timedelta(days=2)) == "skipped"
    assert run_scheduled("emin", WEDNESDAY + timedelta(days=9)) == "sent"  # the next week's Friday
    assert len(mail["sent"]) == 2


def test_an_unreachable_config_store_keeps_the_last_good_version_for_24_hours(monkeypatch, caplog):
    _seeded(monkeypatch)
    assert "emin" in config_store.weekly_schedules()
    s3 = ConditionalS3()
    s3.down = True
    store_backend.set_backend(s3_backend(s3))
    assert "emin" in config_store.weekly_schedules()  # last good, from memory
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    with caplog.at_level(logging.ERROR), pytest.raises(config_store.ConfigUnavailable):
        config_store.effective(now=later)
    assert "STOPPED" in caplog.text


def test_an_unseeded_store_stops_the_services_instead_of_guessing(monkeypatch):
    monkeypatch.setenv("MAILING_CONFIG_SOURCE", "store")
    assert config_store.weekly_schedules() == {}


def test_a_production_process_cannot_load_the_configuration_from_a_local_file(monkeypatch):
    monkeypatch.setenv("MAILING_CONFIG_SOURCE", "store")
    monkeypatch.setenv("DEPLOY_STATUS", "POC")
    with pytest.raises(config_store.ConfigUnavailable):
        config_store.effective()


def test_a_development_process_reads_and_writes_development_only(monkeypatch):
    _seeded(monkeypatch)
    keys = store_backend.get_backend().list("mailing/")
    assert keys and all(key.startswith("mailing/development/") for key in keys)


def test_rollback_to_code_configuration(monkeypatch):
    doc = _seeded(monkeypatch)
    config_store.save(_edit(doc, lambda d: d["services"]["weekly_summary"]["clients"]["emin"].update(time="18:00")), 1, "a")
    assert config_store.weekly_schedule("emin")["time"] == "18:00"
    monkeypatch.setenv("MAILING_CONFIG_SOURCE", "code")
    assert config_store.weekly_schedule("emin")["time"] == "12:30"


@pytest.mark.parametrize("moment,due", [
    (datetime(2026, 12, 2, 12, 29, 59, tzinfo=SANTIAGO), False),
    (datetime(2026, 12, 2, 12, 30, tzinfo=SANTIAGO), True),
    (datetime(2026, 12, 2, 12, 44, 59, tzinfo=SANTIAGO), True),
    (datetime(2026, 12, 2, 12, 45, tzinfo=SANTIAGO), False),
    (datetime(2026, 9, 9, 12, 30, tzinfo=SANTIAGO), True),   # after the September change
    (datetime(2026, 4, 8, 12, 30, tzinfo=SANTIAGO), True),   # after the April change
])
def test_scheduling_on_a_config_object_edges_and_dst(monkeypatch, moment, due):
    _seeded(monkeypatch)
    schedule = config_store.weekly_schedule("emin")
    assert (periods.due_scheduled_date(schedule, moment) is not None) is due


# =========================================================================== run record and gate


def _record(day, slot, clients, status="finished", exit_code=0, finished_at=None, scheduled=("08:00", "12:00", "16:00", "20:00")):
    backend = store_backend.get_backend()
    body = {"contract": partition_run_record.CONTRACT, "run_id": f"{day}_{slot}", "environment": "development",
            "date": day.isoformat(), "slot": slot, "scheduled_slots": list(scheduled), "status": status,
            "exit_code": exit_code, "clients": clients,
            "finished_at": finished_at or datetime(day.year, day.month, day.day, 3, 0, tzinfo=timezone.utc).isoformat()}
    backend.put(partition_run_record.run_key(day, slot), body)


OK = {"status": "complete", "s3": "ok"}
BAD = {"status": "incomplete", "s3": "skipped"}


@pytest.fixture
def record_gate(monkeypatch):
    monkeypatch.setenv("MAILING_GATE_SOURCE", "record")


def test_gate_record_no_run(record_gate):
    assert "did not run" in ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30))


def test_gate_record_running_and_crashed_block_everyone(record_gate):
    _record(WEDNESDAY, "partition_1200", {}, status="running", exit_code=None)
    assert "not finished" in ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30))
    _record(WEDNESDAY, "partition_1200", {}, status="crashed", exit_code=None)
    assert "no per-client result" in ps.partition_run_problem("capstone", WEDNESDAY, day_time(12, 30))


def test_gate_record_client_incomplete_and_other_client_incomplete(record_gate):
    _record(WEDNESDAY, "partition_1200", {"emin": OK, "capstone": BAD}, exit_code=1)
    assert ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30)) is None
    assert "capstone was not complete" in ps.partition_run_problem("capstone", WEDNESDAY, day_time(12, 30))


def test_gate_record_a_run_finished_after_the_check_had_not_finished_at_it(record_gate):
    late = datetime(2026, 12, 2, 12, 40, tzinfo=SANTIAGO).astimezone(timezone.utc).isoformat()
    _record(WEDNESDAY, "partition_1200", {"emin": OK}, finished_at=late)
    assert "not finished" in ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30))


def test_gate_record_uses_the_slot_list_in_force_that_day_not_todays_setting(record_gate, monkeypatch):
    _record(WEDNESDAY, "partition_1100", {"emin": OK}, scheduled=("08:00", "11:00", "16:00"))
    monkeypatch.setenv("ALERT_PARTITIONS_TIMES", "08:00,12:00,16:00,20:00")  # changed after the run
    assert ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30)) is None
    assert ps.last_decision("mail", "emin", WEDNESDAY).slot_used == "11:00"


def test_gate_record_unreadable_store_gates(record_gate):
    s3 = ConditionalS3()
    s3.down = True
    store_backend.set_backend(s3_backend(s3))
    assert "could not be read" in ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30))


def test_gate_record_fingerprint_mismatch_then_match_after_the_pull(record_gate, monkeypatch, tmp_path, caplog):
    from src.data import alert_partitions

    directory = alert_partitions.client_dir("emin", tmp_path / "data")
    directory.mkdir(parents=True)
    alert_partitions.index_path(directory).write_bytes(b"old index")
    good = b"index written by the run"
    expected = "sha256:" + __import__("hashlib").sha256(good).hexdigest()
    _record(WEDNESDAY, "partition_1200", {"emin": {**OK, "index_fingerprint": expected, "weeks_written": ["2026-11-30"]}})
    s3 = ConditionalS3()
    prefix = "MultiTechnique Alerts/alerts/golden/emin"
    s3.put_object(Bucket="data", Key=f"{prefix}/_alert_index.parquet", Body=good)
    s3.put_object(Bucket="data", Key=f"{prefix}/2026-11-30/file.parquet", Body=b"week")
    monkeypatch.setattr(partition_pull, "_s3_factory", lambda: (s3, "data"))
    with caplog.at_level(logging.INFO):
        assert ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30)) is None
    assert ps.last_decision("mail", "emin", WEDNESDAY).fingerprint == "match"
    assert (directory / "2026-11-30" / "file.parquet").read_bytes() == b"week"
    assert "mail gate | service=mail client=emin" in caplog.text and "result=pass" in caplog.text
    s3.put_object(Bucket="data", Key=f"{prefix}/_alert_index.parquet", Body=b"something else")
    alert_partitions.index_path(directory).write_bytes(b"drifted")
    problem = ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30))
    assert problem.startswith("local partitions do not match run")


def test_gate_rollback_to_the_marker(record_gate, monkeypatch):
    _record(WEDNESDAY, "partition_1200", {"emin": OK})
    assert ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30)) is None
    monkeypatch.setenv("MAILING_GATE_SOURCE", "marker")
    assert "did not run" in ps.partition_run_problem("emin", WEDNESDAY, day_time(12, 30))


def test_the_partitioner_writes_the_run_record_and_latest_pointer(monkeypatch):
    monkeypatch.setenv("PARTITIONER_RUN_RECORD", "true")

    def runner(command, timeout):
        path = command[command.index("--result-file") + 1]
        Path(path).write_text(json.dumps({"exit_code": 1, "clients": {
            "emin": {**OK, "index_fingerprint": "sha256:abc", "weeks_written": ["2026-11-30"], "source": {"rows": 3}},
            "capstone": BAD}}), encoding="utf-8")
        return 1

    assert ps.run_job("partition_0800", WEDNESDAY, runner=runner) == "failed"
    record = store_backend.get_backend().get(partition_run_record.run_key(WEDNESDAY, "partition_0800"))[0]
    assert record["status"] == "finished" and record["exit_code"] == 1
    assert record["scheduled_slots"] == ["08:00", "12:00", "16:00", "20:00"]
    assert record["clients"]["emin"]["index_fingerprint"] == "sha256:abc"
    latest = store_backend.get_backend().get(partition_run_record.latest_key("emin"))[0]
    assert latest["run_id"] == record["run_id"]
    assert store_backend.get_backend().get(partition_run_record.latest_key("capstone")) is None
    assert ps.read("partition_0800", WEDNESDAY)["status"] == "failed"  # the file marker is still written


def test_the_run_record_is_off_by_default():
    ps.run_job("partition_0800", WEDNESDAY, runner=lambda command, timeout: 0)
    assert store_backend.get_backend().get(partition_run_record.run_key(WEDNESDAY, "partition_0800")) is None


# =========================================================================== targeted pull


def test_the_mail_paths_no_longer_call_the_full_mirror_in_targeted_mode(monkeypatch, mail):
    from src.mailing import data_sync

    calls = []
    monkeypatch.setenv("SYNC_DATA", "true")
    monkeypatch.setattr(data_sync, "_s3_sync", lambda: calls.append("mirror"))
    monkeypatch.setenv("MAILING_PRESEND_PULL", "targeted")
    assert run_scheduled("emin", WEDNESDAY) == "sent"
    assert calls == []
    monkeypatch.setenv("MAILING_PRESEND_PULL", "mirror")  # rollback
    assert run_scheduled("capstone", WEDNESDAY) == "sent"
    assert calls == ["mirror"]


def test_the_fleet_week_pull_is_additive(monkeypatch, tmp_path):
    s3 = ConditionalS3()
    prefix = "MultiTechnique Alerts/fleet_history/golden/emin/2026-W48"
    s3.put_object(Bucket="data", Key=f"{prefix}/latest.json", Body=json.dumps({"files": {"a": "run--a.parquet"}}).encode())
    s3.put_object(Bucket="data", Key=f"{prefix}/run--a.parquet", Body=b"a")
    monkeypatch.setattr(partition_pull, "_s3_factory", lambda: (s3, "data"))
    keep = tmp_path / "data" / "fleet_history" / "golden" / "emin" / "2026-W47" / "old.parquet"
    keep.parent.mkdir(parents=True)
    keep.write_bytes(b"local only")
    assert len(targeted_pull.pull_fleet_week("2026-W48")) == 2
    assert keep.read_bytes() == b"local only"

"""In-app schedule of the alert partitioner (src/data/partition_scheduler.py) and the e-mail's dependency on it.

The partitioner runs inside the app four times a day (08:00, 12:00, 16:00, 20:00, America/Santiago) for every
client, once per slot across workers, in the background; the alert-summary e-mail (Capstone Wednesday 08:30, EMIN
Wednesday 12:30) only goes out when the newest run before it finished OK and found its client complete.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from datetime import date, datetime, time as day_time, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.data import partition_scheduler as ps
from src.mailing import ReportContent, config, delivery, periods, register_report_builder, report, run_scheduled, state
from src.mailing.scheduler import MailingScheduler

SANTIAGO = ZoneInfo("America/Santiago")
WEDNESDAY = date(2026, 12, 2)  # the first Wednesday after the move (a deadline of the task)
assert WEDNESDAY.weekday() == 2


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=SANTIAGO)


@pytest.fixture(autouse=True)
def hermetic(monkeypatch, tmp_path):
    for name in ("ALERT_PARTITIONS_TIMEZONE", "ALERT_PARTITIONS_TIMES", "ALERT_PARTITIONS_GRACE_MINUTES",
                 "ALERT_PARTITIONS_SCHEDULER_ENABLED", "ALERT_PARTITIONS_TIMEOUT_SECONDS",
                 "ALERT_PARTITIONS_REFRESH_SOURCE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "_DOTENV_LOADED", True)  # no real .env
    monkeypatch.setenv("DEPLOY_STATUS", "test")
    monkeypatch.setenv("ALERT_PARTITIONS_STATE_DIR", str(tmp_path / "partitions"))
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "mailing"))
    monkeypatch.setenv("LAMBDA_FUNCTION_NAME", "arn:aws:lambda:us-east-1:111122223333:function:x")
    monkeypatch.setenv("MAILING_RETRY_DELAYS", "1")
    monkeypatch.setenv("SYNC_DATA", "false")
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", frozenset())
    ps.stop_partition_scheduler()
    yield
    ps.stop_partition_scheduler()


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("DEPLOY_STATUS", "POC")


DONE = {"complete": {"status": "complete", "s3": "ok"}}
ALL_COMPLETE = {"capstone": {"status": "complete", "s3": "ok"}, "emin": {"status": "repaired", "s3": "ok", "repaired": 3}}
SLOT = "partition_0800"


def fake_runner(code=0, calls=None, clients=None):
    """A stand-in for the script: exit ``code`` and leave the per-client result file like ``--result-file`` does
    (every client complete unless ``clients`` says otherwise)."""
    clients = ALL_COMPLETE if clients is None else clients

    def runner(command, timeout):
        if calls is not None:
            calls.append((list(command), timeout))
        if "--result-file" in command:
            path = command[command.index("--result-file") + 1]
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"exit_code": code, "clients": clients}, handle)
        return code
    return runner


# --------------------------------------------------------------------------- settings and schedule


def hhmm(at):
    return at.strftime("%H:%M")


def test_the_default_schedule_is_four_runs_a_day_in_santiago():
    settings = ps.load_settings()
    assert settings.timezone == "America/Santiago"
    assert [hhmm(t) for t in settings.times] == ["08:00", "12:00", "16:00", "20:00"]
    assert settings.refresh_source is True


def test_the_four_times_come_from_one_environment_variable(monkeypatch):
    monkeypatch.setenv("ALERT_PARTITIONS_TIMEZONE", "UTC")
    monkeypatch.setenv("ALERT_PARTITIONS_TIMES", "20:00, 06:30,12:00,12:00")
    settings = ps.load_settings()
    assert settings.timezone == "UTC" and [hhmm(t) for t in settings.times] == ["06:30", "12:00", "20:00"]  # sorted, distinct
    monkeypatch.setenv("ALERT_PARTITIONS_TIMES", "eight o'clock")  # a typo must not stop the partitioner for good
    assert [hhmm(t) for t in ps.load_settings().times] == ["08:00", "12:00", "16:00", "20:00"]


def test_the_old_weekly_and_daily_settings_are_gone(monkeypatch):
    for name in ("weekday", "weekly_time", "daily_clients", "daily_time"):
        assert not hasattr(ps.load_settings(), name)
    monkeypatch.setenv("ALERT_PARTITIONS_WEEKDAY", "thursday")  # a left-over variable of a deployment: ignored
    monkeypatch.setenv("ALERT_PARTITIONS_DAILY_CLIENTS", "emin")
    assert ps.due_job_dates(at(WEDNESDAY, 11, 30)) == []
    assert not any(name in ("weekly", "daily") for name, _ in ps.due_job_dates(at(WEDNESDAY, 8, 0)))


@pytest.mark.parametrize("hour, job", [(8, "partition_0800"), (12, "partition_1200"), (16, "partition_1600"), (20, "partition_2000")])
def test_a_slot_is_due_every_day_from_its_time_for_the_grace_window_only(hour, job):
    for offset in range(7):  # every weekday, not only Wednesday
        day = WEDNESDAY + timedelta(days=offset)
        assert ps.due_job_dates(at(day, hour, 0)) == [(job, day)]
        assert ps.due_job_dates(at(day, hour, 14)) == [(job, day)]
        assert ps.due_job_dates(at(day, hour, 15)) == []
        assert ps.due_job_dates(at(day, hour - 1, 59)) == []


def test_only_those_four_moments_start_a_partitioner_run():
    due = [(h, m) for h in range(24) for m in range(0, 60, 5) if ps.due_job_dates(at(WEDNESDAY, h, m))]
    names = {h for h, m in due}
    assert names == {8, 10, 12, 16, 20}  # 10 = the fleet status job, which is not a partitioner run
    assert [job for h in (10,) for job, _ in ps.due_job_dates(at(WEDNESDAY, h, 30))] == ["fleet_status"]


@pytest.mark.parametrize("zone", ["Asia/Tokyo", "America/New_York", "UTC", "Pacific/Auckland"])
def test_the_hour_is_chile_time_whatever_the_machine_zone(zone):
    machine = ZoneInfo(zone)
    assert ps.due_job_dates(at(WEDNESDAY, 8, 0).astimezone(machine)) == [(SLOT, WEDNESDAY)]
    assert ps.due_job_dates(at(WEDNESDAY, 7, 59).astimezone(machine)) == []


def test_the_wall_clock_hour_holds_across_the_chile_daylight_saving_change():
    before, after = date(2026, 9, 2), date(2026, 9, 9)  # Wednesdays; winter (UTC-4) and summer (UTC-3)
    assert at(before, 8).utcoffset() != at(after, 8).utcoffset()
    assert ps.due_job_dates(at(before, 8)) == [(SLOT, before)]
    assert ps.due_job_dates(at(after, 8)) == [(SLOT, after)]


def test_the_scheduler_starts_only_in_production_and_can_be_switched_off(production, monkeypatch, caplog):
    assert ps.disabled_reason() is None
    monkeypatch.setenv("ALERT_PARTITIONS_SCHEDULER_ENABLED", "false")
    assert "ALERT_PARTITIONS_SCHEDULER_ENABLED" in ps.disabled_reason()
    assert ps.start_partition_scheduler() is None
    monkeypatch.setenv("DEPLOY_STATUS", "dev")
    monkeypatch.delenv("ALERT_PARTITIONS_SCHEDULER_ENABLED")
    with caplog.at_level(logging.INFO):
        assert ps.start_partition_scheduler() is None
    assert "not production" in ps.disabled_reason()


def test_in_production_it_starts_once_and_stops(production):
    first = ps.start_partition_scheduler()
    try:
        assert first is not None and ps.start_partition_scheduler() is first  # idempotent
    finally:
        ps.stop_partition_scheduler()
    assert ps._SCHEDULER is None


# --------------------------------------------------------------------------- what runs


def test_a_slot_runs_every_client_with_the_source_refresh_and_a_result_file():
    command = ps.build_command(SLOT, day=WEDNESDAY)
    assert command[0] == sys.executable and command[1] == str(ps.SCRIPT_PATH)
    assert "--client" not in command  # no per-client list: the script discovers every client with a CSV
    assert "--refresh-source" in command
    assert command[command.index("--result-file") + 1] == str(ps.result_file(SLOT, WEDNESDAY))
    assert "--backfill" not in command and "--sync-s3" not in command  # the normal run, which syncs by itself


def test_the_source_refresh_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("ALERT_PARTITIONS_REFRESH_SOURCE", "false")
    assert "--refresh-source" not in ps.build_command(SLOT, day=WEDNESDAY)


def test_run_job_runs_the_script_and_records_the_status_and_the_clients():
    calls = []
    assert ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0, calls)) == "ok"
    (command, timeout), = calls
    assert command[1].endswith("partition_alerts.py") and timeout == ps.DEFAULT_TIMEOUT_SECONDS
    marker = ps.read(SLOT, WEDNESDAY)
    assert marker["status"] == "ok" and marker["exit_code"] == 0 and "started_at" in marker and "finished_at" in marker
    assert marker["clients"]["capstone"]["status"] == "complete" and marker["clients"]["emin"]["repaired"] == 3
    assert not ps.result_file(SLOT, WEDNESDAY).exists()  # consumed


@pytest.mark.parametrize("code", [1, 2])
def test_a_failed_run_is_an_error_in_the_log_and_in_the_status(code, caplog):
    with caplog.at_level(logging.ERROR):
        assert ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(code)) == "failed"
    assert ps.read(SLOT, WEDNESDAY)["status"] == "failed" and ps.read(SLOT, WEDNESDAY)["exit_code"] == code
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("FAILED" in m and f"exit status {code}" in m for m in errors)


def test_a_run_that_exits_zero_but_reports_an_incomplete_client_is_failed(caplog):
    clients = {"capstone": {"status": "complete", "s3": "ok"}, "cda": {"status": "incomplete", "s3": "skipped"}}
    with caplog.at_level(logging.ERROR):
        assert ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0, clients=clients)) == "failed"
    assert "cda" in ps.read(SLOT, WEDNESDAY)["detail"]
    assert any("not complete" in r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR)


def test_a_crashing_run_is_recorded_as_failed_and_never_raises(caplog):
    def boom(command, timeout):
        raise OSError("no python")

    with caplog.at_level(logging.ERROR):
        assert ps.run_job(SLOT, WEDNESDAY, runner=boom) == "failed"
    assert ps.read(SLOT, WEDNESDAY)["status"] == "failed"


def test_a_run_is_never_retried():
    calls = []
    assert ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(2, calls)) == "failed"
    assert ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0, calls)) == "skipped"  # same slot, same day: the marker holds
    assert len(calls) == 1


def test_each_slot_has_its_own_record_and_runs_once():
    """No slot runs twice, and one slot never uses up another's marker."""
    calls = []
    for job in ("partition_0800", "partition_1200", "partition_1600", "partition_2000"):
        assert ps.run_job(job, WEDNESDAY, runner=fake_runner(0, calls)) == "ok"
        assert ps.run_job(job, WEDNESDAY, runner=fake_runner(0, calls)) == "skipped"
    assert len(calls) == 4
    assert {ps.read(job, WEDNESDAY)["status"] for job in ("partition_0800", "partition_1200", "partition_1600", "partition_2000")} == {"ok"}
    assert ps.run_job("partition_0800", WEDNESDAY + timedelta(days=1), runner=fake_runner(0, calls)) == "ok"  # the next day is new
    names = sorted(path.name for path in ps.get_state_dir().glob("partitions_partition_*"))
    assert len(names) == 5 and names[0].startswith("partitions_partition_0800_2026-12-02")


# --------------------------------------------------------------------------- once per schedule (workers / restarts)


def test_the_same_run_from_many_threads_happens_once():
    calls, release = [], threading.Event()

    def slow(command, timeout):
        calls.append(1)
        release.wait(2)
        return 0

    results = []
    threads = [threading.Thread(target=lambda: results.append(ps.run_job(SLOT, WEDNESDAY, runner=slow))) for _ in range(12)]
    for t in threads:
        t.start()
    time.sleep(0.2)
    release.set()
    for t in threads:
        t.join(5)
    assert sorted(results) == ["ok"] + ["skipped"] * 11 and len(calls) == 1


def test_the_marker_survives_a_restart_so_no_run_is_repeated():
    assert ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0)) == "ok"
    ps.stop_partition_scheduler()  # a "restart": new process state, same marker directory
    scheduler = ps.PartitionScheduler()
    calls = []
    scheduler._runner = lambda job, day: calls.append(ps.run_job(job, day, runner=fake_runner(0)))
    scheduler.tick(at(WEDNESDAY, 8, 5))
    for w in list(scheduler._workers):
        w.join(2)
    assert calls == ["skipped"]


def test_two_processes_racing_for_the_same_marker_run_it_once(tmp_path):
    """Real processes (gunicorn workers) share only the marker directory: exactly one wins the claim."""
    import subprocess

    code = (
        "import os, sys; sys.path.insert(0, %r); from datetime import date; from src.data import partition_scheduler as ps; "
        "print('won' if ps.claim('partition_1200', date(2026, 12, 2)) else 'lost')" % str(ps.REPOSITORY_ROOT)
    )
    env = dict(__import__("os").environ, ALERT_PARTITIONS_STATE_DIR=str(tmp_path / "shared"), PYTHONPATH=str(ps.REPOSITORY_ROOT))
    procs = [subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, text=True) for _ in range(6)]
    outputs = sorted(p.communicate(timeout=60)[0].strip().splitlines()[-1] for p in procs)
    assert outputs == ["lost"] * 5 + ["won"]


# --------------------------------------------------------------------------- never blocks the dashboard


def test_a_tick_returns_immediately_while_the_job_runs_in_the_background():
    started, release = threading.Event(), threading.Event()

    def slow(job, day):
        started.set()
        release.wait(5)

    scheduler = ps.PartitionScheduler(runner=slow)
    t0 = time.monotonic()
    assert scheduler.tick(at(WEDNESDAY, 8, 0)) == [(SLOT, WEDNESDAY)]
    assert time.monotonic() - t0 < 1.0  # the loop (and the app) was not held
    assert started.wait(2)
    assert scheduler.tick(at(WEDNESDAY, 8, 1)) == []  # not launched twice
    release.set()
    for w in list(scheduler._workers):
        w.join(2)


def test_a_whole_day_of_ticks_starts_each_slot_once():
    started = []
    scheduler = ps.PartitionScheduler(runner=lambda job, day: started.append(job) or "ok")
    moment = at(WEDNESDAY, 0, 0)
    while moment.date() == WEDNESDAY:
        scheduler.tick(moment)
        moment += timedelta(seconds=30)
    for w in list(scheduler._workers):
        w.join(2)
    assert sorted(started) == ["fleet_status", "partition_0800", "partition_1200", "partition_1600", "partition_2000"]


def test_the_real_runner_streams_the_script_log_and_returns_its_exit_status(caplog):
    program = "import sys; print('2026 INFO x: all good'); print('2026 ERROR x: boom'); sys.exit(2)"
    with caplog.at_level(logging.INFO):
        code = ps._run_subprocess([sys.executable, "-c", program], 30)
    assert code == 2
    assert any("all good" in r.getMessage() and r.levelno == logging.INFO for r in caplog.records)
    assert any("boom" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)


def test_a_run_that_exceeds_the_timeout_is_killed_and_fails():
    code = ps._run_subprocess([sys.executable, "-c", "import time; time.sleep(60)"], 0.5)
    assert code != 0


# --------------------------------------------------------------------------- the run status the e-mail reads
# Capstone's e-mail is at 08:30 (the 08:00 run), EMIN's at 12:30 (the 12:00 run).

CAPSTONE_TIME, EMIN_TIME = day_time(8, 30), day_time(12, 30)


def test_no_run_means_the_email_must_not_go():
    assert "did not run" in ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME)
    assert "did not run" in ps.partition_run_problem("emin", WEDNESDAY, EMIN_TIME)


def test_a_run_still_running_or_interrupted_blocks_the_email():
    assert ps.claim(SLOT, WEDNESDAY)  # claimed, never finished
    assert "not finished" in ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME)


def test_a_failed_run_blocks_the_email_and_says_so():
    ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(2))
    assert "failed (exit status 2)" in ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME)


def test_a_successful_run_with_the_client_complete_lets_the_email_go():
    ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0))
    assert ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME) is None


def test_a_repaired_client_counts_as_complete():
    ps.run_job("partition_1200", WEDNESDAY, runner=fake_runner(0))  # emin: "repaired" in ALL_COMPLETE
    assert ps.partition_run_problem("emin", WEDNESDAY, EMIN_TIME) is None


@pytest.mark.parametrize("info", [
    {"status": "incomplete", "s3": "skipped"},
    {"status": "error", "s3": "failed"},
    {"status": "complete", "s3": "failed"},
    {"status": "complete", "s3": "skipped"},
])
def test_an_ok_run_in_which_the_client_was_not_complete_blocks_that_clients_email(info):
    assert ps.claim(SLOT, WEDNESDAY)
    ps.finish(SLOT, WEDNESDAY, ps.STATUS_OK, exit_code=0, clients={"capstone": info, "emin": {"status": "complete", "s3": "ok"}})
    assert "capstone was not complete" in ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME)
    assert ps.partition_run_problem("emin", WEDNESDAY, day_time(8, 31)) is None  # another client's result is its own


def test_an_ok_run_that_recorded_nothing_about_the_client_blocks_the_email():
    assert ps.claim(SLOT, WEDNESDAY)
    ps.finish(SLOT, WEDNESDAY, ps.STATUS_OK, exit_code=0)  # no per-client result at all
    assert "no result recorded" in ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME)


def test_the_run_that_counts_is_the_newest_one_scheduled_at_or_before_the_send_time():
    ps.run_job("partition_0800", WEDNESDAY, runner=fake_runner(2))
    ps.run_job("partition_1200", WEDNESDAY, runner=fake_runner(0))
    ps.run_job("partition_1600", WEDNESDAY, runner=fake_runner(2))  # after the send time: does not count
    assert "failed" in ps.partition_run_problem("capstone", WEDNESDAY, day_time(8, 30))
    assert ps.partition_run_problem("capstone", WEDNESDAY, day_time(12, 30)) is None  # the 12:00 run, not the failed 08:00
    assert ps.partition_run_problem("capstone", WEDNESDAY, day_time(12, 0)) is None  # "at or before": the slot itself counts
    assert "failed" in ps.partition_run_problem("capstone", WEDNESDAY, day_time(16, 5))


def test_a_run_of_another_day_does_not_count():
    ps.run_job(SLOT, WEDNESDAY - timedelta(days=1), runner=fake_runner(0))
    assert "did not run" in ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME)


# --------------------------------------------------------------------------- Spec 1, change 2: the gate is per client


def test_a_run_failed_by_another_client_does_not_block_a_complete_client():
    clients = {"capstone": {"status": "complete", "s3": "ok"}, "emin": {"status": "incomplete", "s3": "skipped"}}
    ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(1, clients=clients))
    assert ps.read(SLOT, WEDNESDAY)["status"] == ps.STATUS_FAILED  # the run as a whole still fails
    assert ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME) is None
    problem = ps.partition_run_problem("emin", WEDNESDAY, day_time(8, 31))
    assert "emin was not complete" in problem and "2026" in problem and "08:00" in problem


def test_an_exit_zero_run_with_another_client_incomplete_does_not_block_a_complete_client():
    clients = {"capstone": {"status": "complete", "s3": "ok"}, "emin": {"status": "complete", "s3": "failed"}}
    ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0, clients=clients))
    assert ps.read(SLOT, WEDNESDAY)["status"] == ps.STATUS_FAILED
    assert ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME) is None
    assert "emin was not complete" in ps.partition_run_problem("emin", WEDNESDAY, day_time(8, 31))


def test_a_failed_run_with_no_per_client_result_blocks_every_client():
    assert ps.claim(SLOT, WEDNESDAY)
    ps.finish(SLOT, WEDNESDAY, ps.STATUS_FAILED, detail="OSError")  # crashed before any result
    for client in ("capstone", "emin"):
        problem = ps.partition_run_problem(client, WEDNESDAY, CAPSTONE_TIME)
        assert "no per-client result" in problem and client in problem and "08:00" in problem


def test_a_running_run_blocks_every_client_and_names_it():
    assert ps.claim(SLOT, WEDNESDAY)
    for client in ("capstone", "emin"):
        problem = ps.partition_run_problem(client, WEDNESDAY, CAPSTONE_TIME)
        assert "not finished" in problem and client in problem and "08:00" in problem


def test_a_failed_run_in_which_every_client_is_complete_still_blocks_every_client():
    ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(2))  # e.g. an S3 verification or telemetry error
    for client in ("capstone", "emin"):
        assert "every client is complete" in ps.partition_run_problem(client, WEDNESDAY, CAPSTONE_TIME)


def test_a_send_time_before_the_first_run_has_no_run_to_wait_for():
    assert "no partitioner run is scheduled" in ps.partition_run_problem("capstone", WEDNESDAY, day_time(7, 0))


# --------------------------------------------------------------------------- the e-mail waits for the partitioner


@pytest.fixture
def mail(monkeypatch):
    """A fake builder and delivery that record what happens, with the shipped dependency."""
    events = {"built": [], "sent": []}

    def fake_builder(request):
        events["built"].append(request)
        return ReportContent(subject=periods.build_subject(request.send_date), html="<html>ok</html>", meta={})

    register_report_builder(report.ALERT_SUMMARY, fake_builder)
    monkeypatch.setattr(delivery, "send_email", lambda subject, html, emails: events["sent"].append(subject) or delivery.DeliveryResult(True))
    monkeypatch.setattr(config, "MAILING_PARTITION_DEPENDENCY", frozenset({"emin", "capstone"}))
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset())  # the alerts check has its own tests below
    yield events
    report.unregister_report_builder(report.ALERT_SUMMARY)


@pytest.mark.parametrize("setup, reason", [
    (lambda: None, "did not run"),
    (lambda: ps.claim(SLOT, WEDNESDAY), "not finished"),
    (lambda: ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(1)), "failed"),
    (lambda: ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(2)), "failed"),
    (lambda: ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0, clients={"capstone": {"status": "complete", "s3": "failed"}})), "failed"),
])
def test_the_email_is_not_sent_unless_the_preceding_run_finished_ok(mail, caplog, setup, reason):
    setup()
    with caplog.at_level(logging.ERROR):
        assert run_scheduled("capstone", WEDNESDAY, sleep=lambda s: None) == "failed"
    assert mail["built"] == [] and mail["sent"] == []  # not even built
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("NOT SENT" in m and "capstone" in m and reason in m for m in errors)
    marker = state.read("capstone", WEDNESDAY)
    assert marker["status"] == "failed" and reason in marker["detail"]
    # No retry: the same schedule slot cannot send it later.
    ps.run_job("partition_1200", WEDNESDAY, runner=fake_runner(0))
    assert run_scheduled("capstone", WEDNESDAY, sleep=lambda s: None) == "skipped" and mail["sent"] == []


def test_the_email_is_not_sent_when_the_client_was_incomplete_even_if_the_run_was_ok(mail, caplog):
    assert ps.claim(SLOT, WEDNESDAY)
    ps.finish(SLOT, WEDNESDAY, ps.STATUS_OK, exit_code=0, clients={"capstone": {"status": "incomplete", "s3": "skipped"}})
    with caplog.at_level(logging.ERROR):
        assert run_scheduled("capstone", WEDNESDAY, sleep=lambda s: None) == "failed"
    assert mail["sent"] == [] and any("NOT SENT" in r.getMessage() and "not complete" in r.getMessage() for r in caplog.records)


def test_the_email_goes_out_after_a_successful_run_and_is_the_regular_email(mail):
    ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0))
    assert run_scheduled("capstone", WEDNESDAY) == "sent"
    assert mail["sent"] == ["[CODDI] Monitoreo de Alertas 02/12/2026"]
    assert [r.erratum for r in mail["built"]] == [False]


def test_emin_waits_for_the_1200_run_and_not_for_the_0800_one(mail):
    ps.run_job("partition_0800", WEDNESDAY, runner=fake_runner(0))  # capstone's run is not EMIN's
    assert run_scheduled("emin", WEDNESDAY) == "failed" and mail["sent"] == []
    other_day = WEDNESDAY + timedelta(days=7)  # next week: one claim per ISO week of the period (Spec 2, change 5)
    ps.run_job("partition_1200", other_day, runner=fake_runner(0))
    assert run_scheduled("emin", other_day) == "sent"


def test_a_client_without_a_dependency_is_not_checked(mail, monkeypatch):
    monkeypatch.setattr(config, "MAILING_PARTITION_DEPENDENCY", frozenset())
    assert run_scheduled("capstone", WEDNESDAY) == "sent"


def test_the_mail_times_follow_their_partitioner_run_by_30_minutes():
    settings = ps.load_settings()
    for client, run_at, mail_at in (("capstone", "08:00", "08:30"), ("emin", "12:00", "12:30")):
        schedule = config.MAILING_SCHEDULES[client]
        assert schedule["weekday"] == "wednesday" and schedule["time"] == mail_at
        slot = ps.latest_slot_before(periods.parse_time(schedule["time"]), settings)
        assert hhmm(slot) == run_at
        assert datetime.combine(WEDNESDAY, periods.parse_time(mail_at)) - datetime.combine(WEDNESDAY, slot) == timedelta(minutes=30)


def test_dry_run_of_a_wednesday_partitioner_first_then_the_email(mail, monkeypatch):
    """Walk Wednesday with one clock: 08:00 -> partitioner, 08:30 -> capstone e-mail, 12:00 -> partitioner, 12:30 -> EMIN."""
    order = []
    scheduler = ps.PartitionScheduler(runner=lambda job, day: order.append(f"partitioner-{job}") or ps.run_job(
        job, day, runner=lambda c, t: order.append("script-ran") or fake_runner(0)(c, t)))
    mailer = MailingScheduler(runner=lambda client, day: order.append(f"mail-{client}") or run_scheduled(client, day))
    monkeypatch.setattr(delivery, "send_email", lambda s, h, e: order.append("mail-delivered") or delivery.DeliveryResult(True))

    def settle(*schedulers):
        for s in schedulers:
            for w in list(s._workers):
                w.join(5)

    for hour, minute in ((8, 0), (8, 10), (8, 30), (8, 31), (12, 0), (12, 30)):
        now = at(WEDNESDAY, hour, minute)
        scheduler.tick(now)
        settle(scheduler)
        mailer.tick(now)
        settle(mailer)
    assert order == ["partitioner-partition_0800", "script-ran", "mail-capstone", "mail-delivered",
                     "partitioner-partition_1200", "script-ran", "mail-emin", "mail-delivered"]
    assert ps.read(SLOT, WEDNESDAY)["status"] == "ok"
    assert state.read("capstone", WEDNESDAY)["status"] == "sent" and state.read("emin", WEDNESDAY)["status"] == "sent"


def test_dry_run_when_the_partitioner_fails_the_email_is_not_sent(mail, monkeypatch, caplog):
    order = []
    scheduler = ps.PartitionScheduler(runner=lambda job, day: ps.run_job(job, day, runner=lambda c, t: 2))
    mailer = MailingScheduler(runner=lambda client, day: order.append(run_scheduled(client, day)))
    with caplog.at_level(logging.ERROR):
        scheduler.tick(at(WEDNESDAY, 8, 0))
        for w in list(scheduler._workers):
            w.join(5)
        mailer.tick(at(WEDNESDAY, 8, 30))
        for w in list(mailer._workers):
            w.join(5)
    assert order == ["failed"] and mail["sent"] == []
    assert any("NOT SENT" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- the capstone e-mail also needs alerts


@pytest.fixture
def alerts(mail, monkeypatch):
    """The shipped rule (capstone needs alerts) with a controllable number of alerts in the period."""
    from src.mailing import alert_summary

    box = {"count": 0, "asked": [], "boom": False}

    def fake_records(client, start, end):
        box["asked"].append((client, start, end))
        if box["boom"]:
            raise OSError("parquet corrupto")
        return [object()] * box["count"]

    monkeypatch.setattr(alert_summary, "load_period_records", fake_records)
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset({"capstone"}))
    ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0))  # the partitioner part is fine in these tests
    return box


def test_capstone_is_not_sent_when_the_period_has_no_alert(alerts, mail, caplog):
    with caplog.at_level(logging.ERROR):
        assert run_scheduled("capstone", WEDNESDAY, sleep=lambda s: None) == "failed"
    assert mail["built"] == [] and mail["sent"] == []
    assert alerts["asked"] == [("capstone", date(2026, 11, 23), date(2026, 11, 29))]  # the e-mail's own period
    assert any("NOT SENT" in r.getMessage() and "no alerts generated" in r.getMessage() for r in caplog.records
               if r.levelno >= logging.ERROR)
    assert "no alert of capstone" in state.read("capstone", WEDNESDAY)["detail"]
    assert run_scheduled("capstone", WEDNESDAY) == "skipped" and mail["sent"] == []  # no retry


def test_capstone_is_sent_when_the_period_has_alerts_and_the_partitioner_ran(alerts, mail):
    alerts["count"] = 43
    assert run_scheduled("capstone", WEDNESDAY) == "sent"
    assert mail["sent"] == ["[CODDI] Monitoreo de Alertas 02/12/2026"]


def test_unreadable_alerts_block_the_email_too(alerts, mail):
    alerts["boom"] = True
    assert run_scheduled("capstone", WEDNESDAY, sleep=lambda s: None) == "failed"
    assert mail["sent"] == [] and "could not be read" in state.read("capstone", WEDNESDAY)["detail"]


def test_the_partitioner_check_comes_first_and_stops_before_counting_alerts(mail, monkeypatch):
    from src.mailing import alert_summary

    asked = []
    monkeypatch.setattr(alert_summary, "load_period_records", lambda *a: asked.append(a) or [object()])
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset({"capstone"}))
    assert run_scheduled("capstone", WEDNESDAY, sleep=lambda s: None) == "failed"  # the partitioner never ran
    assert asked == [] and "partitioner dependency" in state.read("capstone", WEDNESDAY)["detail"]


def test_emin_is_never_blocked_for_a_day_without_alerts(mail, monkeypatch):
    """EMIN generates alerts daily and not every day has alerts: an empty day still gets its e-mail."""
    from src.mailing import alert_summary

    monkeypatch.setattr(alert_summary, "load_period_records", lambda *a: [])
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset({"capstone"}))  # as shipped
    ps.run_job("partition_1200", WEDNESDAY, runner=fake_runner(0))
    assert run_scheduled("emin", WEDNESDAY) == "sent" and len(mail["sent"]) == 1


# --------------------------------------------------------------------------- fleet status (General tab, 10:30)


def test_the_fleet_status_job_is_due_every_day_at_1030_santiago_and_only_then():
    """30 minutes after the 10:00 source update; every weekday, not only Wednesday."""
    for offset in range(7):
        day = WEDNESDAY + timedelta(days=offset)
        assert ps.due_job_dates(at(day, 10, 29)) == []
        assert ("fleet_status", day) in ps.due_job_dates(at(day, 10, 30))
        assert ("fleet_status", day) in ps.due_job_dates(at(day, 10, 44))
        assert ("fleet_status", day) not in ps.due_job_dates(at(day, 10, 45))  # past the grace window: missed, not caught up
    assert ps.due_job_dates(at(WEDNESDAY, 10, 30)) == [("fleet_status", WEDNESDAY)]  # the partitioner slots are not here


def test_the_fleet_status_time_follows_the_santiago_clock_across_daylight_saving():
    before, after = date(2026, 9, 2), date(2026, 9, 9)
    assert at(before, 10, 30).utcoffset() != at(after, 10, 30).utcoffset()
    assert ps.due_job_dates(at(before, 10, 30).astimezone(ZoneInfo("UTC"))) == [("fleet_status", before)]
    assert ps.due_job_dates(at(after, 10, 30).astimezone(ZoneInfo("UTC"))) == [("fleet_status", after)]


def test_the_fleet_status_time_and_switch_are_configurable(monkeypatch):
    monkeypatch.setenv("FLEET_STATUS_TIME", "11:15")
    assert ps.due_job_dates(at(WEDNESDAY, 10, 30)) == []
    assert ps.due_job_dates(at(WEDNESDAY, 11, 15)) == [("fleet_status", WEDNESDAY)]
    monkeypatch.setenv("FLEET_STATUS_SCHEDULER_ENABLED", "false")
    assert ps.due_job_dates(at(WEDNESDAY, 11, 15)) == []


def test_the_fleet_status_job_runs_its_own_script_for_every_client():
    command = ps.build_command("fleet_status")
    assert command == [sys.executable, str(ps.FLEET_SCRIPT_PATH), "--sync-s3"]  # the daily run publishes to S3, no result file
    assert ps.FLEET_SCRIPT_PATH.name == "build_fleet_status.py"
    assert ps.build_command("fleet_status_startup")[2:] == ["--only-missing"]


def test_the_fleet_status_run_is_recorded_once_per_day_and_a_failure_says_the_last_file_stays(caplog):
    calls = []
    assert ps.run_job("fleet_status", WEDNESDAY, runner=fake_runner(1, calls)) == "failed"
    assert ps.read("fleet_status", WEDNESDAY)["status"] == "failed"
    assert ps.run_job("fleet_status", WEDNESDAY, runner=fake_runner(0, calls)) == "skipped" and len(calls) == 1
    with caplog.at_level(logging.ERROR):
        ps.run_job("fleet_status", WEDNESDAY + timedelta(days=1), runner=fake_runner(1))
    assert any("keeps showing the file of the last successful run" in r.getMessage() for r in caplog.records)
    assert ps.run_job("fleet_status", WEDNESDAY + timedelta(days=2), runner=fake_runner(0)) == "ok"


def test_the_fleet_status_job_does_not_change_the_partitioner_or_its_email_gate():
    """The partitioner e-mail gate looks at the partitioner slots only: a failed fleet run must not block it."""
    ps.run_job("fleet_status", WEDNESDAY, runner=fake_runner(1))
    assert "did not run" in ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME)  # the slot never ran
    ps.run_job(SLOT, WEDNESDAY, runner=fake_runner(0))
    assert ps.partition_run_problem("capstone", WEDNESDAY, CAPSTONE_TIME) is None
    assert "clients" not in ps.read("fleet_status", WEDNESDAY)


def test_at_start_up_the_missing_fleet_files_are_built_in_any_environment(monkeypatch):
    """Not only in production: a development run that mirrors S3 loses the files exactly as a deployment does."""
    calls = []
    monkeypatch.setattr("src.data.fleet_status.missing_clients", lambda clients, root=None: ["capstone"])
    worker = ps.catch_up_fleet_status(runner=lambda command, timeout: calls.append((command, timeout)) or 0)
    worker.join(2)
    (command, timeout), = calls
    assert command == [sys.executable, str(ps.FLEET_SCRIPT_PATH), "--only-missing"]
    assert timeout == ps.DEFAULT_TIMEOUT_SECONDS


def test_start_up_builds_nothing_when_every_client_has_its_file(monkeypatch):
    monkeypatch.setattr("src.data.fleet_status.missing_clients", lambda clients, root=None: [])
    assert ps.catch_up_fleet_status(runner=lambda command, timeout: pytest.fail("nothing is missing")) is None


def test_every_start_that_finds_the_file_missing_builds_it_again(monkeypatch):
    """The mirror removes the files on every start: a once-a-day marker would leave the second start of the day empty."""
    calls = []
    monkeypatch.setattr("src.data.fleet_status.missing_clients", lambda clients, root=None: ["capstone"])
    for _ in range(3):
        ps.catch_up_fleet_status(runner=lambda command, timeout: calls.append(command) or 0).join(2)
    assert len(calls) == 3


def test_start_up_catch_up_can_be_switched_off(monkeypatch):
    monkeypatch.setattr("src.data.fleet_status.missing_clients", lambda clients, root=None: ["capstone"])
    monkeypatch.setenv("FLEET_STATUS_SCHEDULER_ENABLED", "false")
    assert ps.catch_up_fleet_status(runner=lambda command, timeout: pytest.fail("switched off")) is None


def test_a_failed_or_crashing_start_up_build_is_logged_and_never_stops_the_app(monkeypatch, caplog):
    monkeypatch.setattr("src.data.fleet_status.missing_clients", lambda clients, root=None: ["capstone"])
    with caplog.at_level(logging.ERROR):
        ps.catch_up_fleet_status(runner=lambda command, timeout: 1).join(2)

        def boom(command, timeout):
            raise OSError("no python")

        ps.catch_up_fleet_status(runner=boom).join(2)
    messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("FAILED with exit status 1" in m for m in messages) and any("crashed" in m for m in messages)


def test_a_catch_up_that_cannot_tell_what_is_missing_never_stops_the_app(monkeypatch):
    def broken(clients, root=None):
        raise OSError("data volume not mounted")

    monkeypatch.setattr("src.data.fleet_status.missing_clients", broken)
    assert ps.catch_up_fleet_status(runner=lambda command, timeout: pytest.fail("unreachable")) is None


def test_the_app_builds_the_missing_files_after_the_s3_mirror_not_before():
    """`dashboard/app.py`: the mirror deletes the golden files, so the build must come after it."""
    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "dashboard" / "app.py").read_text(encoding="utf-8")
    body = ast.parse(source).body
    main = next(n for n in body if isinstance(n, ast.If) and "__main__" in ast.unparse(n.test))
    calls = [(n.lineno, ast.unparse(n.func)) for n in ast.walk(main) if isinstance(n, ast.Call)]
    sync_line = next(line for line, name in calls if name == "s3_sync")
    catch_up_line = next(line for line, name in calls if name == "catch_up_fleet_status")
    run_line = next(line for line, name in calls if name == "app.run")
    assert sync_line < catch_up_line < run_line
    elsewhere = [ast.unparse(n.func) for node in body if node is not main for n in ast.walk(node) if isinstance(n, ast.Call)]
    assert "catch_up_fleet_status" not in elsewhere  # not at import time: that runs before the mirror

"""Contratos del servicio de mailing (01_mailing_service_backend.md), con la Lambda simulada."""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from flask import Flask, session as flask_session

from config.users import USERS
from src.mailing import (
    MailingBusyError,
    MailingError,
    MailingPermissionError,
    MailingValidationError,
    ReportContent,
    build_preview,
    config,
    delivery,
    get_mailing_context,
    periods,
    recipients,
    register_report_builder,
    report,
    run_scheduled,
    send_manual,
    state,
)
from src.mailing.scheduler import MailingScheduler

SANTIAGO = ZoneInfo("America/Santiago")
SECRET_ARN = "arn:aws:lambda:us-east-1:111122223333:function:abc123secret"
TECH = "tds@coddi.ai"
SHIPPED_TECHNICAL_ONLY = config.SCHEDULED_TECHNICAL_ONLY_CLIENTS  # what the code ships, before any fixture
SHIPPED_PARTITION_DEPENDENCY = frozenset(config.MAILING_PARTITION_DEPENDENCY)
SHIPPED_REQUIRE_ALERTS = frozenset(config.MAILING_REQUIRE_ALERTS)
TECHS = [r["email"] for r in config.CODDI_RECIPIENTS["technical"]]  # every Coddi technical contact
LOCKED_TECHS = [r["email"] for r in config.CODDI_RECIPIENTS["technical"] if not r.get("optional")]  # always in a manual send
OPTIONAL_TECHS = [r["email"] for r in config.CODDI_RECIPIENTS["technical"] if r.get("optional")]  # Warren
GERENCIA = ["eduardo@coddi.ai", "pedro@coddi.ai"]
EMIN_SEND = [r["email"] for r in config.MAILING_RECIPIENTS["emin"] if r["send_email"]]
EMIN_ALL = [r["email"] for r in config.MAILING_RECIPIENTS["emin"]]
CAPSTONE_SEND = [r["email"] for r in config.MAILING_RECIPIENTS["capstone"] if r["send_email"]]

ADMIN = next(n for n, u in USERS.items() if u.get("role") == "admin")
CLIENT_USER = next(n for n, u in USERS.items() if u.get("role") != "admin")


# --------------------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def hermetic(monkeypatch, tmp_path):
    """Sin .env real: ni la URL de la Lambda, ni el entorno, ni el estado salen de la maquina."""
    monkeypatch.setattr(config, "_DOTENV_LOADED", True)
    monkeypatch.setenv("LAMBDA_FUNCTION_NAME", SECRET_ARN)
    monkeypatch.setenv("DEPLOY_STATUS", "test")
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("MAILING_RETRY_DELAYS", "1,2,3")
    monkeypatch.setenv("MAILING_MANUAL_COOLDOWN_SECONDS", "0")
    monkeypatch.delenv("MAILING_SCHEDULER_ENABLED", raising=False)
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", frozenset())  # general rule; see the shipped-value tests
    monkeypatch.setenv("SYNC_DATA", "false")  # never touch S3 from a test (the sync has its own tests)
    monkeypatch.setattr(config, "MAILING_PARTITION_DEPENDENCY", frozenset())  # general rule; tests/test_partition_scheduler.py covers it
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset())  # general rule; the alerts check has its own tests
    __import__("src.mailing.data_sync", fromlist=["x"])._DONE.clear()
    service_module = __import__("src.mailing.service", fromlist=["x"])
    service_module._manual_locks.clear()
    service_module._manual_last_success.clear()


@pytest.fixture
def production(monkeypatch):
    monkeypatch.setenv("DEPLOY_STATUS", "POC")


@pytest.fixture
def builder():
    """Un constructor de reporte falso: el real es el ticket 02."""
    calls = []

    def fake(request):
        calls.append(request)
        return ReportContent(
            subject=periods.build_subject(request.send_date),
            html="<html><body>CUERPO-SECRETO-DEL-CORREO</body></html>",
            meta={"total": 3},
        )

    register_report_builder(report.ALERT_SUMMARY, fake)
    fake.calls = calls
    yield fake
    report.unregister_report_builder(report.ALERT_SUMMARY)


@pytest.fixture
def sent(monkeypatch):
    """Reemplaza el envio real; devuelve la lista de envios y permite fijar resultados."""
    box = {"calls": [], "results": []}

    def fake_send(subject, html, emails):
        box["calls"].append({"subject": subject, "html": html, "emails": list(emails)})
        if box["results"]:
            return box["results"].pop(0)
        return delivery.DeliveryResult(True)

    monkeypatch.setattr(delivery, "send_email", fake_send)
    return box


@pytest.fixture
def flask_app():
    app = Flask(__name__)
    app.secret_key = "test-secret-key-with-enough-entropy"
    app.pushed_contexts = []
    yield app
    while app.pushed_contexts:
        app.pushed_contexts.pop().pop()


def as_user(app, username):
    """Contexto de peticion con la sesion de Flask de `username`; devuelve `user_data`."""
    ctx = app.test_request_context()
    ctx.push()
    app.pushed_contexts.append(ctx)
    flask_session["dashboard_user"] = username
    return {"username": username, "role": USERS[username]["role"], "clients": []}


def at(day: date, hour=12, minute=0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=SANTIAGO)


# --------------------------------------------------------------------------- recipients


def test_non_production_allows_the_whole_registry_of_the_client(sent):
    assert not config.is_production()
    assert recipients.allowed_emails("emin") == EMIN_ALL + TECHS + GERENCIA
    for r in recipients.list_recipients("emin"):
        assert r.locked == (r.email in LOCKED_TECHS)
        assert r.disabled == r.locked  # nothing is disabled because of the environment


def test_non_production_only_technical_is_selected_by_default():
    selected = [r.email for r in recipients.list_recipients("emin") if r.selected_by_default]
    assert selected == TECHS


def test_production_defaults_are_client_send_email_technical_and_management(production):
    selected = [r.email for r in recipients.list_recipients("emin") if r.selected_by_default]
    assert selected == EMIN_SEND + TECHS + GERENCIA
    assert [r.email for r in recipients.list_recipients("emin") if r.locked] == LOCKED_TECHS


def test_scheduled_recipients_are_identical_in_production_and_non_production(monkeypatch):
    monkeypatch.setenv("DEPLOY_STATUS", "test")
    outside = {c: recipients.scheduled_emails(c) for c in ("emin", "capstone")}
    monkeypatch.setenv("DEPLOY_STATUS", "POC")
    inside = {c: recipients.scheduled_emails(c) for c in ("emin", "capstone")}
    assert outside == inside
    assert inside["emin"] == EMIN_SEND + TECHS + GERENCIA
    assert inside["capstone"] == CAPSTONE_SEND + TECHS + GERENCIA


def test_production_scheduled_goes_to_client_flagged_technical_and_management(production):
    assert recipients.scheduled_emails("emin") == EMIN_SEND + TECHS + GERENCIA


def test_production_scheduled_skips_client_contacts_without_send_email(production, monkeypatch):
    registry = {"emin": [
        {"name": "A", "email": "a@x.cl", "send_email": True},
        {"name": "B", "email": "b@x.cl", "send_email": False},
    ]}
    monkeypatch.setattr(config, "MAILING_RECIPIENTS", registry)
    assert recipients.scheduled_emails("emin") == ["a@x.cl", *TECHS] + GERENCIA
    # B sigue siendo seleccionable a mano, pero no viene marcado.
    by_email = {r.email: r for r in recipients.list_recipients("emin")}
    assert not by_email["b@x.cl"].selected_by_default and not by_email["b@x.cl"].disabled
    assert by_email["a@x.cl"].selected_by_default


def test_technical_is_locked_and_preselected_everywhere(production):
    tech = next(r for r in recipients.list_recipients("capstone") if r.email == TECH)
    assert tech.locked and tech.selected_by_default
    assert recipients.technical_emails("capstone") == TECHS


def test_unknown_client_still_has_technical_and_management(production):
    emails = recipients.allowed_emails("zzz")
    assert TECH in emails and not any("capstone" in e for e in emails)


def test_production_flag_defaults_to_non_production(monkeypatch):
    monkeypatch.delenv("DEPLOY_STATUS", raising=False)
    assert not config.is_production()
    monkeypatch.setenv("DEPLOY_STATUS", "POC")
    assert config.is_production()
    monkeypatch.setenv("DEPLOY_STATUS", "test")
    assert not config.is_production()


# --------------------------------------------------------------------------- periods / subject


def test_subject_uses_send_date():
    assert periods.build_subject(date(2026, 11, 11)) == "[CODDI] Monitoreo de Alertas 11/11/2026"


def test_capstone_weekly_period_is_the_previous_monday_to_sunday_week():
    """Sent on Wednesday 11/11/2026 it covers Mon 02/11 - Sun 08/11 (the data arrives ~60 h late)."""
    period = periods.compute_period("weekly", date(2026, 11, 11))
    assert (period.start, period.end) == (date(2026, 11, 2), date(2026, 11, 8))
    assert period.days == 7 and period.start.weekday() == 0 and period.end.weekday() == 6
    assert periods.describe_period(period, "weekly") == "02/11/2026 – 08/11/2026 (semana anterior, lunes a domingo)"


@pytest.mark.parametrize("send_day", [date(2026, 11, 16) + timedelta(days=offset) for offset in range(7)])
def test_weekly_period_is_the_same_whole_week_for_every_day_of_the_week(send_day):
    """Mon 16/11 .. Sun 22/11 all cover the week that ended on Sunday 15/11 (Mon 09/11 - Sun 15/11);
    Monday 23/11 moves to the next one."""
    period = periods.compute_period("weekly", send_day)
    assert (period.start, period.end) == (date(2026, 11, 9), date(2026, 11, 15))
    assert period.days == 7 and period.start.weekday() == 0 and period.end.weekday() == 6
    assert period.end < send_day  # never includes the send date nor an incomplete week


def test_weekly_period_moves_to_the_next_week_on_monday():
    assert periods.compute_period("weekly", date(2026, 11, 22)).end == date(2026, 11, 15)
    assert periods.compute_period("weekly", date(2026, 11, 23)).end == date(2026, 11, 22)


def test_the_daily_period_is_unchanged():
    period = periods.compute_period("daily", date(2026, 11, 18))
    assert (period.start, period.end) == (date(2026, 11, 17), date(2026, 11, 17))


def test_daily_period_is_previous_day():
    period = periods.compute_period("daily", date(2026, 11, 10))
    assert (period.start, period.end) == (date(2026, 11, 9), date(2026, 11, 9))
    assert periods.describe_period(period) == "09/11/2026 (último día)"


def test_period_crossing_chile_daylight_saving_change_keeps_seven_calendar_days():
    # Chile pasa a horario de verano la noche del sab 5 -> dom 6 de septiembre de 2026.
    send = date(2026, 9, 9)
    period = periods.compute_period("weekly", send)
    assert (period.start, period.end) == (date(2026, 8, 31), date(2026, 9, 6))
    assert period.days == 7
    # y al revés: fin del horario de verano, sab 4 -> dom 5 de abril de 2026.
    period = periods.compute_period("weekly", date(2026, 4, 8))
    assert (period.start, period.end) == (date(2026, 3, 30), date(2026, 4, 5))


def test_unknown_frequency_is_rejected():
    with pytest.raises(ValueError):
        periods.compute_period("monthly", date(2026, 1, 1))


# --------------------------------------------------------------------------- schedule evaluation


def test_emin_is_due_only_on_wednesday_at_1230_chile():
    """Ticket 05: EMIN is weekly like capstone (the daily "previous day" went out empty). At 12:30 so it leaves the
    12:00 partitioner run its 30 minutes."""
    schedule = config.MAILING_SCHEDULES["emin"]
    wednesday = date(2026, 11, 11)
    assert wednesday.weekday() == 2
    assert periods.due_scheduled_date(schedule, at(wednesday, 12, 30)) == wednesday
    assert periods.due_scheduled_date(schedule, at(wednesday, 12, 0)) is None  # the partitioner run (12:00) goes first
    for offset in (1, 2, 3, 4, 5, 6):
        assert periods.due_scheduled_date(schedule, at(wednesday + timedelta(days=offset), 12, 30)) is None
    assert periods.due_scheduled_date(schedule, at(wednesday - timedelta(days=1), 12, 30)) is None


def test_capstone_is_due_only_on_wednesday():
    schedule = config.MAILING_SCHEDULES["capstone"]
    wednesday = date(2026, 11, 11)
    assert wednesday.weekday() == 2
    assert periods.due_scheduled_date(schedule, at(wednesday, 8, 30)) == wednesday
    assert periods.due_scheduled_date(schedule, at(wednesday, 8, 29)) is None  # the partitioner (08:00) goes first
    assert periods.due_scheduled_date(schedule, at(wednesday)) is None  # not at 12:00 either
    for offset in (1, 2, 3, 4, 5, 6):
        assert periods.due_scheduled_date(schedule, at(wednesday + timedelta(days=offset), 8, 30)) is None


def test_not_due_before_1230_nor_after_the_grace_window():
    schedule = config.MAILING_SCHEDULES["emin"]
    day = date(2026, 11, 11)  # a Wednesday
    assert periods.due_scheduled_date(schedule, at(day, 12, 29)) is None
    assert periods.due_scheduled_date(schedule, at(day, 12, 30)) == day
    assert periods.due_scheduled_date(schedule, at(day, 12, 44)) == day
    assert periods.due_scheduled_date(schedule, at(day, 12, 45)) is None


def test_schedule_stays_at_1230_chile_across_the_daylight_saving_change():
    schedule = config.MAILING_SCHEDULES["emin"]
    before, after = date(2026, 9, 2), date(2026, 9, 9)  # two Wednesdays: invierno (UTC-4) y verano (UTC-3)
    m_before, m_after = periods.scheduled_moment(schedule, before), periods.scheduled_moment(schedule, after)
    assert (m_before.hour, m_after.hour) == (12, 12) and (m_before.minute, m_after.minute) == (30, 30)
    assert m_before.utcoffset() != m_after.utcoffset()
    # Una hora UTC fija se correria: 16:30 UTC es las 12:30 antes del cambio (UTC-4) y las 13:30 despues (UTC-3).
    utc = ZoneInfo("UTC")
    assert periods.due_scheduled_date(schedule, datetime(2026, 9, 2, 16, 30, tzinfo=utc)) == before
    assert periods.due_scheduled_date(schedule, datetime(2026, 9, 9, 16, 30, tzinfo=utc)) is None
    assert periods.due_scheduled_date(schedule, datetime(2026, 9, 9, 15, 30, tzinfo=utc)) == after


def test_mailing_schedules_hold_exactly_the_intended_values():
    """Guards against a temporary test schedule being committed (01.1)."""
    assert config.MAILING_TIMEZONE == "America/Santiago"
    assert config.MAILING_SCHEDULES == {
        "emin": {"frequency": "weekly", "weekday": "wednesday", "time": "12:30"},
        "capstone": {"frequency": "weekly", "weekday": "wednesday", "time": "08:30"},
    }
    assert SHIPPED_PARTITION_DEPENDENCY == {"emin", "capstone"}  # each waits for the partitioner run before its send time
    assert SHIPPED_REQUIRE_ALERTS == {"capstone"}  # EMIN's quiet period is a real result: never blocked for it


@pytest.mark.parametrize("zone", ["Asia/Tokyo", "America/New_York", "Europe/Madrid", "UTC", "Pacific/Auckland"])
def test_schedule_is_evaluated_in_chile_time_whatever_the_machine_zone(zone):
    """`now` expressed in any machine zone fires at 12:30 Chile, never at 12:30 of that zone."""
    schedule = config.MAILING_SCHEDULES["emin"]
    machine = ZoneInfo(zone)
    day = date(2026, 11, 11)  # a Wednesday
    chile_noon = datetime(2026, 11, 11, 12, 30, tzinfo=SANTIAGO)
    assert periods.due_scheduled_date(schedule, chile_noon.astimezone(machine)) == day
    local_noon = datetime(2026, 11, 11, 12, 30, tzinfo=machine)
    if local_noon.astimezone(SANTIAGO).strftime("%H:%M") != "12:30":
        assert periods.due_scheduled_date(schedule, local_noon) is None


def test_chile_1230_is_fixed_in_chile_time_across_a_daylight_saving_change_seen_from_another_zone():
    schedule = config.MAILING_SCHEDULES["emin"]
    tokyo = ZoneInfo("Asia/Tokyo")  # no daylight saving: its offset to Chile moves when Chile changes
    for day in (date(2026, 9, 2), date(2026, 9, 9)):  # Wednesdays before and after Chile's spring forward (Sep 6)
        moment = periods.scheduled_moment(schedule, day)
        assert (moment.hour, moment.minute) == (12, 30)
        assert periods.due_scheduled_date(schedule, moment.astimezone(tokyo)) == day
        assert periods.due_scheduled_date(schedule, (moment - timedelta(minutes=1)).astimezone(tokyo)) is None


def test_scheduler_tick_runs_each_due_client_once_per_day():
    started = []
    scheduler = MailingScheduler(runner=lambda c, d: started.append((c, d)) or "sent")
    wednesday = date(2026, 11, 11)

    def join():
        for w in list(scheduler._workers):
            w.join(2)

    assert scheduler.tick(at(wednesday, 8, 29)) == []
    morning = scheduler.tick(at(wednesday, 8, 30))
    join()
    assert [c for c, _ in morning] == ["capstone"]  # the weekly summary leaves 30 minutes after the partitioner
    assert scheduler.tick(at(wednesday, 8, 31)) == []  # same day: not launched again
    assert scheduler.tick(at(wednesday, 12, 0)) == []  # 12:00 is the partitioner's run, not the e-mail's
    noon = scheduler.tick(at(wednesday, 12, 30))
    join()
    assert [c for c, _ in noon] == ["emin"]  # 30 minutes after the 12:00 partitioner run
    next_day = scheduler.tick(at(wednesday + timedelta(days=1)))
    join()
    assert next_day == []  # both are weekly now: on Thursday nothing runs
    assert len(started) == 2


def test_scheduler_runs_by_default_in_production_and_can_be_switched_off(production, monkeypatch):
    from src.mailing import scheduler as scheduler_module

    assert config.scheduler_enabled() and config.scheduler_disabled_reason() is None  # production: on by default
    monkeypatch.setenv("MAILING_SCHEDULER_ENABLED", "false")
    assert not config.scheduler_enabled() and "MAILING_SCHEDULER_ENABLED" in config.scheduler_disabled_reason()
    scheduler_module.stop_mailing_scheduler()
    assert scheduler_module.start_mailing_scheduler() is None


@pytest.mark.parametrize("status", ["test", "dev", "development", "local", "staging", "", None])
def test_the_automatic_send_never_runs_outside_production(monkeypatch, status):
    from src.mailing import scheduler as scheduler_module

    if status is None:
        monkeypatch.delenv("DEPLOY_STATUS", raising=False)  # a missing variable is non-production too
    else:
        monkeypatch.setenv("DEPLOY_STATUS", status)
    monkeypatch.setenv("MAILING_SCHEDULER_ENABLED", "true")  # even when explicitly requested
    assert not config.is_production()
    assert not config.scheduler_enabled()
    assert config.scheduler_disabled_reason() == "the environment is not production"
    scheduler_module.stop_mailing_scheduler()
    assert scheduler_module.start_mailing_scheduler() is None


@pytest.mark.parametrize("status", ["POC", "poc", "production", "Production"])
def test_the_automatic_send_runs_in_production(monkeypatch, status):
    monkeypatch.setenv("DEPLOY_STATUS", status)
    assert config.is_production() and config.scheduler_enabled()


def test_a_non_production_start_logs_why_and_creates_no_scheduler(monkeypatch, caplog):
    import logging

    from src.mailing import scheduler as scheduler_module

    scheduler_module.stop_mailing_scheduler()
    with caplog.at_level(logging.INFO):
        assert scheduler_module.start_mailing_scheduler() is None
    assert any("mailing scheduler not started: the environment is not production" in r.getMessage() for r in caplog.records)
    assert scheduler_module._SCHEDULER is None


def test_a_production_start_creates_the_scheduler_and_stop_removes_it(production, monkeypatch):
    from src.mailing import scheduler as scheduler_module

    monkeypatch.setattr(scheduler_module.MailingScheduler, "start", lambda self: self)  # no real thread
    scheduler_module.stop_mailing_scheduler()
    created = scheduler_module.start_mailing_scheduler()
    try:
        assert created is not None and scheduler_module.start_mailing_scheduler() is created  # idempotent
    finally:
        scheduler_module.stop_mailing_scheduler()


def test_a_manual_send_still_works_outside_production(builder, sent, flask_app):
    assert not config.is_production()
    send_manual("emin", [], as_user(flask_app, ADMIN))
    assert len(sent["calls"]) == 1


# --------------------------------------------------------------------------- exactly once / retries


def test_scheduled_run_triggered_twice_sends_once(builder, sent):
    day = date(2026, 11, 10)
    assert run_scheduled("emin", day) == "sent"
    assert run_scheduled("emin", day) == "skipped"
    assert len(sent["calls"]) == 1
    assert state.read("emin", day)["status"] == "sent"


def test_scheduled_run_from_many_threads_sends_once(builder, sent):
    day = date(2026, 11, 10)
    outcomes = []
    threads = [threading.Thread(target=lambda: outcomes.append(run_scheduled("emin", day))) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert outcomes.count("sent") == 1 and outcomes.count("skipped") == 11
    assert len(sent["calls"]) == 1


def test_marker_survives_a_restart(builder, sent):
    day = date(2026, 11, 10)
    run_scheduled("emin", day)
    # "Reinicio": nada en memoria, solo el archivo en disco.
    assert run_scheduled("emin", day) == "skipped"
    # otro dia de la MISMA semana no (Spec 2, cambio 5: la clave es la semana ISO del periodo); otra semana u otro
    # cliente si corren
    assert run_scheduled("emin", day + timedelta(days=1)) == "skipped"
    assert run_scheduled("emin", day + timedelta(days=7)) == "sent"
    assert run_scheduled("capstone", day) == "sent"


def test_scheduled_failure_is_retried_with_growing_waits_then_succeeds(builder, sent):
    sent["results"] = [delivery.DeliveryResult(False, "boom"), delivery.DeliveryResult(False, "boom")]
    waits = []
    assert run_scheduled("emin", date(2026, 11, 10), sleep=waits.append) == "sent"
    assert len(sent["calls"]) == 3
    assert waits == [1.0, 2.0]


def test_scheduled_failure_gives_up_after_three_retries_and_logs_an_error(builder, sent, caplog):
    sent["results"] = [delivery.DeliveryResult(False, "boom")] * 10
    waits = []
    with caplog.at_level(logging.ERROR):
        assert run_scheduled("emin", date(2026, 11, 10), sleep=waits.append) == "failed"
    assert len(sent["calls"]) == 4  # 1 intento + 3 reintentos
    assert waits == [1.0, 2.0, 3.0]
    assert any("FAILED after 4 attempts" in r.getMessage() for r in caplog.records)
    assert state.read("emin", date(2026, 11, 10))["status"] == "failed"


def test_scheduled_send_in_production_reaches_every_expected_recipient(builder, sent, production):
    run_scheduled("emin", date(2026, 11, 10))
    assert sent["calls"][0]["emails"] == EMIN_SEND + TECHS + GERENCIA


def test_scheduled_send_outside_production_reaches_the_same_recipients(builder, sent):
    run_scheduled("capstone", date(2026, 11, 11))
    assert sent["calls"][0]["emails"] == CAPSTONE_SEND + TECHS + GERENCIA


def test_scheduled_and_manual_share_builder_and_delivery(builder, sent, flask_app):
    run_scheduled("emin", date(2026, 11, 10))
    admin = as_user(flask_app, ADMIN)
    send_manual("emin", [], admin)
    assert len(builder.calls) == 2 and len(sent["calls"]) == 2


# --------------------------------------------------------------------------- Emin in test: technical staff only


def test_the_shipped_setting_holds_emin_back_and_nobody_else():
    assert SHIPPED_TECHNICAL_ONLY == frozenset({"emin"})


def test_emin_scheduled_goes_only_to_the_technical_staff_and_capstone_keeps_the_real_audience(monkeypatch):
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", SHIPPED_TECHNICAL_ONLY)
    for env in ("test", "POC"):  # the same in every environment
        monkeypatch.setenv("DEPLOY_STATUS", env)
        assert recipients.scheduled_emails("emin") == TECHS == ["tds@coddi.ai", "warren@coddi.ai"]
        assert recipients.scheduled_emails("EMIN") == TECHS  # the client name is normalised
        assert recipients.scheduled_emails("capstone") == CAPSTONE_SEND + TECHS + GERENCIA


def test_the_scheduled_emin_email_really_reaches_no_client_and_no_gerencia(builder, sent, monkeypatch):
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", SHIPPED_TECHNICAL_ONLY)
    run_scheduled("emin", date(2026, 11, 11))
    run_scheduled("capstone", date(2026, 11, 11))
    emin, capstone = sent["calls"][0]["emails"], sent["calls"][1]["emails"]
    assert emin == TECHS
    assert not set(emin) & set(EMIN_ALL) and not set(emin) & set(GERENCIA)
    assert capstone == CAPSTONE_SEND + TECHS + GERENCIA


def test_the_emin_test_setting_does_not_limit_a_manual_send(builder, sent, flask_app, monkeypatch):
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", SHIPPED_TECHNICAL_ONLY)
    admin = as_user(flask_app, ADMIN)
    assert set(recipients.allowed_emails("emin")) == {*EMIN_ALL, *TECHS, *GERENCIA}
    send_manual("emin", [EMIN_ALL[0], GERENCIA[0]], admin)
    assert sent["calls"][0]["emails"] == [EMIN_ALL[0], GERENCIA[0], *LOCKED_TECHS]


# --------------------------------------------------------------------------- data sync before a scheduled send


@pytest.fixture
def sync(monkeypatch):
    """Turn the pre-send sync on with a fake S3 function; `box["events"]` records the order of things."""
    from src.mailing import data_sync

    box = {"events": [], "fail": None}

    def fake_s3_sync():
        box["events"].append("sync")
        if box["fail"]:
            raise box["fail"]

    monkeypatch.setenv("SYNC_DATA", "true")
    monkeypatch.setattr(data_sync, "_s3_sync", fake_s3_sync)
    data_sync._DONE.clear()
    return box


def test_scheduled_send_syncs_the_data_before_building_the_email(builder, sent, sync, monkeypatch):
    events = sync["events"]

    def recording_builder(request):
        events.append("build")
        return ReportContent(subject=periods.build_subject(request.send_date), html="<html></html>")

    def recording_send(subject, html, emails):
        events.append("send")
        return delivery.DeliveryResult(True)

    register_report_builder(report.ALERT_SUMMARY, recording_builder)  # the `builder` fixture removes it afterwards
    monkeypatch.setattr(delivery, "send_email", recording_send)
    run_scheduled("emin", date(2026, 11, 10))
    assert events == ["sync", "build", "send"]


def test_the_sync_runs_once_for_both_clients_of_the_same_date(builder, sent, sync):
    run_scheduled("emin", date(2026, 11, 11))
    run_scheduled("capstone", date(2026, 11, 11))
    assert sync["events"] == ["sync"] and len(sent["calls"]) == 2


def test_the_sync_runs_again_for_another_date(builder, sent, sync):
    run_scheduled("emin", date(2026, 11, 10))
    run_scheduled("emin", date(2026, 11, 17))  # another week (the same week would be one claim)
    assert sync["events"] == ["sync", "sync"]


def test_a_failing_sync_never_blocks_the_email(builder, sent, sync, caplog):
    sync["fail"] = RuntimeError("secret-bucket-name https://abc123secret.example/")
    with caplog.at_level(logging.WARNING):
        outcome = run_scheduled("emin", date(2026, 11, 10))
    assert outcome == "sent" and len(sent["calls"]) == 1
    assert any("data sync before send failed (RuntimeError)" in r.getMessage() for r in caplog.records)
    assert "secret-bucket-name" not in caplog.text and "abc123secret" not in caplog.text


def test_a_failed_sync_is_not_retried_for_the_other_client_of_the_same_date(builder, sent, sync):
    sync["fail"] = OSError("read-only file system")
    run_scheduled("emin", date(2026, 11, 10))
    run_scheduled("capstone", date(2026, 11, 10))
    assert sync["events"] == ["sync"] and len(sent["calls"]) == 2


def test_the_app_wide_sync_data_switch_turns_it_off(builder, sent, sync, monkeypatch):
    monkeypatch.setenv("SYNC_DATA", "false")
    run_scheduled("emin", date(2026, 11, 10))
    assert sync["events"] == [] and len(sent["calls"]) == 1


def test_the_code_constant_turns_it_off(builder, sent, sync, monkeypatch):
    monkeypatch.setattr(config, "SYNC_DATA_BEFORE_SCHEDULED_SEND", False)
    run_scheduled("emin", date(2026, 11, 10))
    assert sync["events"] == [] and len(sent["calls"]) == 1


def test_a_run_that_is_skipped_does_not_sync(builder, sent, sync):
    state.claim("emin", date(2026, 11, 10))
    assert run_scheduled("emin", date(2026, 11, 10)) == "skipped"
    assert sync["events"] == [] and sent["calls"] == []


def test_a_manual_send_does_not_sync(builder, sent, sync, flask_app):
    send_manual("emin", [], as_user(flask_app, ADMIN))
    assert sync["events"] == [] and len(sent["calls"]) == 1


def test_the_sync_is_the_function_the_app_runs_at_startup(monkeypatch):
    """The 'proper function': src.data.s3_downloader.main, the one dashboard/app.py calls."""
    import src.data.s3_downloader as downloader
    from src.mailing import data_sync

    called = []
    monkeypatch.setattr(downloader, "main", lambda: called.append("startup-sync"))
    data_sync._s3_sync()
    assert called == ["startup-sync"]


# --------------------------------------------------------------------------- manual send


def test_manual_send_always_adds_technical(builder, sent, flask_app, production):
    admin = as_user(flask_app, ADMIN)
    result = send_manual("emin", [EMIN_SEND[0]], admin)
    assert result["ok"] and result["status"] == "sent"
    assert sent["calls"][0]["emails"] == [EMIN_SEND[0], *LOCKED_TECHS]
    assert [r["status"] for r in result["recipients"]] == ["sent"] * (1 + len(LOCKED_TECHS))


def test_manual_mock_test_is_just_technical_selected(builder, sent, flask_app, production):
    admin = as_user(flask_app, ADMIN)
    send_manual("emin", [TECH], admin)
    assert sent["calls"][0]["emails"] == LOCKED_TECHS


def test_manual_send_rejects_emails_outside_the_allowed_set(builder, sent, flask_app, production):
    admin = as_user(flask_app, ADMIN)
    with pytest.raises(MailingValidationError) as info:
        send_manual("emin", [EMIN_SEND[0], "intruso@evil.com"], admin)
    assert info.value.rejected == ["intruso@evil.com"]
    assert sent["calls"] == []


def test_manual_send_rejects_another_clients_contact(builder, sent, flask_app, production):
    admin = as_user(flask_app, ADMIN)
    capstone_contact = config.MAILING_RECIPIENTS["capstone"][0]["email"]
    with pytest.raises(MailingValidationError):
        send_manual("emin", [capstone_contact], admin)
    assert sent["calls"] == []


def test_manual_send_outside_production_accepts_the_whole_registry(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    assert not config.is_production()
    send_manual("emin", [EMIN_SEND[0], GERENCIA[0], TECH], admin)
    assert sent["calls"][0]["emails"] == [EMIN_SEND[0], GERENCIA[0], *LOCKED_TECHS]


def test_manual_send_outside_production_still_rejects_emails_outside_the_registry(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    with pytest.raises(MailingValidationError) as info:
        send_manual("emin", [EMIN_SEND[0], "intruso@evil.com"], admin)
    assert info.value.rejected == ["intruso@evil.com"]
    assert sent["calls"] == []


def test_manual_send_outside_production_always_adds_technical(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    send_manual("emin", [GERENCIA[0]], admin)
    assert sent["calls"][0]["emails"] == [GERENCIA[0], *LOCKED_TECHS]
    send_manual("emin", [], admin)
    assert sent["calls"][1]["emails"] == LOCKED_TECHS


def test_manual_send_matches_emails_case_insensitively_without_duplicates(builder, sent, flask_app, production):
    admin = as_user(flask_app, ADMIN)
    send_manual("emin", [EMIN_SEND[0].upper(), EMIN_SEND[0], TECH.upper()], admin)
    assert sent["calls"][0]["emails"] == [EMIN_SEND[0], *LOCKED_TECHS]


def test_manual_failure_is_returned_not_retried(builder, sent, flask_app):
    sent["results"] = [delivery.DeliveryResult(False, "El servicio de correo rechazó el envío.")]
    admin = as_user(flask_app, ADMIN)
    result = send_manual("emin", [], admin)
    assert not result["ok"] and result["status"] == "failed"
    assert result["recipients"][0]["status"] == "failed"
    assert len(sent["calls"]) == 1
    assert "http" not in result["message"].lower()


def test_manual_send_does_not_touch_the_scheduled_marker(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    send_manual("emin", [], admin)
    today = periods.today_local()
    assert state.read("emin", today) is None
    assert run_scheduled("emin", today) == "sent"


def test_double_trigger_during_a_send_is_rejected(builder, flask_app, monkeypatch):
    admin = as_user(flask_app, ADMIN)
    entered, release = threading.Event(), threading.Event()

    def slow_send(subject, html, emails):
        entered.set()
        release.wait(5)
        return delivery.DeliveryResult(True)

    monkeypatch.setattr(delivery, "send_email", slow_send)
    def first_click():
        with flask_app.test_request_context():  # cada peticion de Flask tiene su propio contexto
            flask_session["dashboard_user"] = ADMIN
            send_manual("emin", [], admin)

    first = threading.Thread(target=first_click)
    first.start()
    assert entered.wait(5)
    with pytest.raises(MailingBusyError):
        send_manual("emin", [], admin)
    release.set()
    first.join(5)


def test_second_manual_send_within_the_cooldown_is_rejected(builder, sent, flask_app, monkeypatch):
    monkeypatch.setenv("MAILING_MANUAL_COOLDOWN_SECONDS", "60")
    admin = as_user(flask_app, ADMIN)
    send_manual("emin", [], admin)
    with pytest.raises(MailingBusyError):
        send_manual("emin", [], admin)
    assert len(sent["calls"]) == 1


def test_failed_manual_send_can_be_retried_immediately(builder, sent, flask_app, monkeypatch):
    monkeypatch.setenv("MAILING_MANUAL_COOLDOWN_SECONDS", "60")
    sent["results"] = [delivery.DeliveryResult(False, "x")]
    admin = as_user(flask_app, ADMIN)
    assert not send_manual("emin", [], admin)["ok"]
    assert send_manual("emin", [], admin)["ok"]


def test_manual_send_for_unconfigured_client_is_refused(builder, sent, flask_app):
    # CDA is configured since mailing Spec 1 (present but disabled); a client with no weekly mail at all is refused.
    admin = as_user(flask_app, ADMIN)
    with pytest.raises(MailingError) as info:
        send_manual("enex", [], admin)
    assert info.value.user_message == "Este cliente no tiene envío de resúmenes configurado."
    assert sent["calls"] == []


def test_without_a_registered_builder_the_error_is_readable(flask_app, sent, monkeypatch):
    import sys

    report.unregister_report_builder(report.ALERT_SUMMARY)
    monkeypatch.setitem(sys.modules, "src.mailing.alert_summary", None)  # import -> ImportError
    admin = as_user(flask_app, ADMIN)
    with pytest.raises(MailingError) as info:
        send_manual("emin", [], admin)
    assert info.value.code == "report_unavailable"
    assert sent["calls"] == []


def test_a_crashing_builder_does_not_leak_internals(flask_app, sent):
    def broken(request):
        raise RuntimeError("secret internals /srv/app/path https://x")

    register_report_builder(report.ALERT_SUMMARY, broken)
    try:
        admin = as_user(flask_app, ADMIN)
        with pytest.raises(MailingError) as info:
            build_preview("emin", admin)
        assert "secret" not in info.value.user_message and "http" not in info.value.user_message
    finally:
        report.unregister_report_builder(report.ALERT_SUMMARY)


# --------------------------------------------------------------------------- context / preview


def test_context_for_capstone_in_production(flask_app, production):
    admin = as_user(flask_app, ADMIN)
    ctx = get_mailing_context("CAPSTONE", admin, now=at(date(2026, 11, 11), 10, 0))
    assert ctx["configured"] and ctx["client"] == "capstone"
    assert ctx["report_type"] == "weekly" and ctx["report_title"] == "Resumen Semanal de Alertas"
    assert ctx["subject"] == "[CODDI] Monitoreo de Alertas 11/11/2026"
    assert ctx["period"]["text"] == "02/11/2026 – 08/11/2026 (semana anterior, lunes a domingo)"
    assert (ctx["period"]["start"], ctx["period"]["end"]) == ("2026-11-02", "2026-11-08")
    assert ctx["schedule_description"] == "se envía automáticamente los miércoles a las 08:30 (hora de Chile)"
    assert ctx["environment"] == "production"
    groups = [r["group"] for r in ctx["recipients"]]
    assert groups == sorted(groups, key=config.GROUP_ORDER.index)
    for r in ctx["recipients"]:
        assert {"name", "email", "group", "selected_by_default", "locked", "disabled", "disabled_reason"} <= set(r)
        assert r["disabled"] == r["locked"]
    tech = next(r for r in ctx["recipients"] if r["email"] == TECH)
    assert tech["locked"] and tech["selected_by_default"]


def test_context_outside_production_selects_only_technical_and_disables_nothing_else(flask_app):
    admin = as_user(flask_app, ADMIN)
    ctx = get_mailing_context("emin", admin)
    assert ctx["environment"] == "development" and not ctx["is_production"]
    assert [r["email"] for r in ctx["recipients"]] == EMIN_ALL + TECHS + GERENCIA
    for r in ctx["recipients"]:
        is_tech = r["email"] in TECHS
        assert r["selected_by_default"] == is_tech
        assert r["locked"] == (r["email"] in LOCKED_TECHS)
        assert r["disabled"] == r["locked"]  # only locked rows
        if not is_tech:
            assert not r["disabled_reason"]


def test_context_in_production_keeps_the_ticket_01_defaults(flask_app, production):
    admin = as_user(flask_app, ADMIN)
    ctx = get_mailing_context("emin", admin)
    assert ctx["environment"] == "production" and ctx["is_production"]
    defaults = [r["email"] for r in ctx["recipients"] if r["selected_by_default"]]
    assert defaults == EMIN_SEND + TECHS + GERENCIA
    assert [r["email"] for r in ctx["recipients"] if r["locked"]] == LOCKED_TECHS


def test_context_for_emin_is_weekly_like_capstone(flask_app):
    admin = as_user(flask_app, ADMIN)
    ctx = get_mailing_context("emin", admin, now=at(date(2026, 11, 11), 15, 0))
    assert ctx["report_title"] == "Resumen Semanal de Alertas"
    assert ctx["period"]["text"] == "02/11/2026 – 08/11/2026 (semana anterior, lunes a domingo)"
    assert ctx["schedule_description"] == "se envía automáticamente los miércoles a las 12:30 (hora de Chile)"


def test_context_for_unconfigured_client_says_so(flask_app):
    admin = as_user(flask_app, ADMIN)
    ctx = get_mailing_context("enex", admin)
    assert ctx["configured"] is False
    assert ctx["message"] == "Este cliente no tiene envío de resúmenes configurado."


def test_preview_equals_what_a_send_would_deliver_and_sends_nothing(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    now = at(date(2026, 11, 10), 12, 0)
    preview = build_preview("emin", admin, now=now)
    assert sent["calls"] == []
    send_manual("emin", [], admin, now=now)
    assert (preview["subject"], preview["html"]) == (sent["calls"][0]["subject"], sent["calls"][0]["html"])


def test_service_enforces_the_subject_contract(flask_app, sent):
    register_report_builder(
        report.ALERT_SUMMARY, lambda r: ReportContent(subject="otro asunto", html="<p>x</p>")
    )
    try:
        admin = as_user(flask_app, ADMIN)
        now = at(date(2026, 11, 10), 12, 0)
        assert build_preview("emin", admin, now=now)["subject"] == "[CODDI] Monitoreo de Alertas 10/11/2026"
    finally:
        report.unregister_report_builder(report.ALERT_SUMMARY)


# --------------------------------------------------------------------------- authorization


@pytest.mark.parametrize("operation", ["context", "preview", "send"])
def test_non_admin_cannot_call_any_operation(builder, sent, flask_app, operation):
    user = as_user(flask_app, CLIENT_USER)
    calls = {
        "context": lambda u: get_mailing_context("emin", u),
        "preview": lambda u: build_preview("emin", u),
        "send": lambda u: send_manual("emin", [], u),
    }
    with pytest.raises(MailingPermissionError):
        calls[operation](user)
    assert sent["calls"] == [] and builder.calls == []


def test_a_browser_claiming_the_admin_role_is_not_believed(builder, sent, flask_app):
    forged = as_user(flask_app, CLIENT_USER)
    forged["role"] = "admin"
    with pytest.raises(MailingPermissionError):
        send_manual("emin", [], forged)
    assert sent["calls"] == []


def test_without_a_session_or_proof_nobody_is_admin(builder, sent, flask_app):
    with flask_app.test_request_context():
        with pytest.raises(MailingPermissionError):
            send_manual("emin", [], {"username": ADMIN, "role": "admin"})
    with pytest.raises(MailingPermissionError):  # ni siquiera hay peticion
        get_mailing_context("emin", {"username": ADMIN, "role": "admin"})
    assert sent["calls"] == []


# --------------------------------------------------------------------------- delivery


class FakeStream:
    def __init__(self, raw):
        self._raw = raw

    def read(self):
        return self._raw


def fake_response(status=200, body=None, function_error=None, raw=None):
    import json

    if raw is None:
        raw = b"" if body is None else json.dumps(body).encode()
    out = {"StatusCode": status, "Payload": FakeStream(raw)}
    if function_error:
        out["FunctionError"] = function_error
    return out


class FakeLambdaClient:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


@pytest.fixture
def lambda_client(monkeypatch):
    box = {"regions": [], "client": FakeLambdaClient(fake_response(200, {"statusCode": 200}))}

    def factory(region):
        box["regions"].append(region)
        return box["client"]

    monkeypatch.setattr(delivery, "_client", factory)
    return box


def test_delivery_invokes_the_lambda_contract(lambda_client):
    import json

    result = delivery.send_email("Asunto", "<p>Hola</p>", ["a@x.cl", "b@x.cl"])
    assert result.ok
    (call,) = lambda_client["client"].calls
    assert call["FunctionName"] == SECRET_ARN
    assert call["InvocationType"] == "RequestResponse"
    event = json.loads(call["Payload"])
    assert json.loads(event["body"]) == {
        "fieldName": "CDA-alert",
        "variables": {"sendCDAAlertEmailInput": {
            "mailTo": ["a@x.cl", "b@x.cl"], "mailSubject": "Asunto", "mailText": "<p>Hola</p>",
        }},
    }


def test_the_client_uses_the_region_of_the_function_arn_not_the_callers(lambda_client, monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "sa-east-1")
    assert delivery.send_email("s", "h", ["a@x.cl"]).ok
    assert lambda_client["regions"] == ["us-east-1"]


def test_the_real_client_targets_the_arn_region_and_never_retries(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "sa-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFAKEFAKEFAKEFAKE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fake")
    delivery._client.cache_clear()
    client = delivery._client("us-east-1")
    assert client.meta.region_name == "us-east-1"
    assert client.meta.config.retries["total_max_attempts"] == 1
    delivery._client.cache_clear()


def test_region_from_arn():
    assert delivery._region_from_arn(SECRET_ARN) == "us-east-1"
    assert delivery._region_from_arn("emailSender") is None


@pytest.mark.parametrize(
    "response",
    [
        fake_response(500, {}),
        fake_response(200, {"statusCode": 500, "body": "x"}),
        fake_response(200, {"errorMessage": "Task timed out", "errorType": "Sandbox.Timedout"}),
        fake_response(200, {}, function_error="Unhandled"),
        fake_response(200, {"errors": [{"message": "bad"}]}),
    ],
)
def test_anything_but_a_confirmed_success_is_a_failure(lambda_client, response):
    lambda_client["client"] = FakeLambdaClient(response)
    assert not delivery.send_email("s", "h", ["a@x.cl"]).ok


@pytest.mark.parametrize(
    "response",
    [fake_response(200, {"statusCode": 200}), fake_response(200, raw=b"not json"), fake_response(200, {}), fake_response(200)],
)
def test_success_shapes(lambda_client, response):
    lambda_client["client"] = FakeLambdaClient(response)
    assert delivery.send_email("s", "h", ["a@x.cl"]).ok


def _client_error(code):
    from botocore.exceptions import ClientError

    return ClientError({"Error": {"Code": code, "Message": f"not allowed on {SECRET_ARN}"}}, "Invoke")


def _read_timeout():
    from botocore.exceptions import ReadTimeoutError

    return ReadTimeoutError(endpoint_url=SECRET_ARN)


@pytest.mark.parametrize("error", [_client_error("AccessDeniedException"), _read_timeout()])
def test_sdk_errors_never_expose_the_function_arn(lambda_client, caplog, error):
    lambda_client["client"] = FakeLambdaClient(error=error)
    with caplog.at_level(logging.DEBUG):
        result = delivery.send_email("s", "h", ["a@x.cl"])
    assert not result.ok
    assert "abc123secret" not in (result.reason or "")
    assert "abc123secret" not in caplog.text
    assert "AccessDeniedException" in caplog.text or "ReadTimeoutError" in caplog.text


def test_scheduled_run_without_lambda_function_name_logs_an_error_and_does_not_raise(builder, monkeypatch, caplog):
    monkeypatch.delenv("LAMBDA_FUNCTION_NAME")
    with caplog.at_level(logging.ERROR):
        outcome = run_scheduled("emin", date(2026, 11, 10), sleep=lambda s: None)
    assert outcome == "failed"
    assert any("FAILED" in r.getMessage() for r in caplog.records)
    assert state.read("emin", date(2026, 11, 10))["status"] == "failed"


def test_missing_lambda_function_name_is_a_failure_not_a_crash(monkeypatch):
    monkeypatch.delenv("LAMBDA_FUNCTION_NAME")
    result = delivery.send_email("s", "h", ["a@x.cl"])
    assert not result.ok


def test_delivery_refuses_an_empty_recipient_list():
    assert not delivery.send_email("s", "h", []).ok


def test_lambda_function_name_tolerates_quotes_and_spaces_in_the_env_value(monkeypatch):
    monkeypatch.setenv("LAMBDA_FUNCTION_NAME", f'  "{SECRET_ARN}"  ')
    assert config.get_lambda_function_name() == SECRET_ARN


# --------------------------------------------------------------------------- Warren is optional


def test_the_optional_technical_contact_is_not_locked_but_selected_by_default():
    assert OPTIONAL_TECHS == ["warren@coddi.ai"] and LOCKED_TECHS == ["tds@coddi.ai"]
    by_email = {r.email: r for r in recipients.list_recipients("capstone")}
    tds, warren = by_email["tds@coddi.ai"], by_email["warren@coddi.ai"]
    assert tds.locked and tds.disabled and tds.selected_by_default
    assert not warren.locked and not warren.disabled and warren.selected_by_default
    assert warren.disabled_reason is None and tds.disabled_reason == "Siempre incluido"


def test_a_manual_send_can_leave_the_optional_technical_contact_out(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    send_manual("capstone", [CAPSTONE_SEND[0]], admin)
    assert sent["calls"][0]["emails"] == [CAPSTONE_SEND[0], "tds@coddi.ai"]  # no Warren


def test_a_manual_send_includes_the_optional_technical_contact_when_selected(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    send_manual("capstone", [CAPSTONE_SEND[0], "WARREN@coddi.ai"], admin)
    assert sent["calls"][0]["emails"] == [CAPSTONE_SEND[0], "warren@coddi.ai", "tds@coddi.ai"]


def test_the_locked_technical_contact_cannot_be_left_out(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    send_manual("capstone", ["warren@coddi.ai"], admin)
    assert sent["calls"][0]["emails"] == ["warren@coddi.ai", "tds@coddi.ai"]


@pytest.mark.parametrize("client", ["emin", "capstone"])
def test_the_scheduled_send_always_includes_the_optional_technical_contact(client, monkeypatch):
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", SHIPPED_TECHNICAL_ONLY)
    assert "warren@coddi.ai" in recipients.scheduled_emails(client) and "tds@coddi.ai" in recipients.scheduled_emails(client)


# --------------------------------------------------------------------------- custom period and subject (manual send)


def test_a_manual_send_can_use_a_custom_period_and_subject(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    send_manual("capstone", [], admin, now=at(date(2026, 11, 18)), subject="  Asunto a medida  ",
                period_start="2026-11-01", period_end="2026-11-07")
    request = builder.calls[0]
    assert (request.period_start, request.period_end) == (date(2026, 11, 1), date(2026, 11, 7))
    assert request.subject == "Asunto a medida" and sent["calls"][0]["subject"] == "Asunto a medida"


def test_without_custom_values_the_automatic_ones_are_used(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    send_manual("capstone", [], admin, now=at(date(2026, 11, 18)), subject="   ", period_start=None, period_end="")
    request = builder.calls[0]
    assert (request.period_start, request.period_end) == (date(2026, 11, 9), date(2026, 11, 15))
    assert sent["calls"][0]["subject"] == "[CODDI] Monitoreo de Alertas 18/11/2026"


def test_the_preview_uses_the_same_custom_values_and_sends_nothing(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    preview = build_preview("capstone", admin, now=at(date(2026, 11, 18)), subject="Vista previa",
                            period_start=date(2026, 11, 2), period_end=date(2026, 11, 8))
    assert preview["subject"] == "Vista previa" and sent["calls"] == []
    assert (builder.calls[0].period_start, builder.calls[0].period_end) == (date(2026, 11, 2), date(2026, 11, 8))


@pytest.mark.parametrize("kwargs,message", [
    ({"period_start": "2026-11-01"}, "Indique la fecha de inicio y la de término"),
    ({"period_end": "2026-11-01"}, "Indique la fecha de inicio y la de término"),
    ({"period_start": "2026-11-09", "period_end": "2026-11-01"}, "no puede ser posterior"),
    ({"period_start": "2026-11-01", "period_end": "2026-11-19"}, "no puede terminar después de hoy"),
    ({"period_start": "2025-01-01", "period_end": "2026-11-18"}, "no puede superar 366 días"),
    ({"period_start": "no-es-fecha", "period_end": "2026-11-18"}, "no es válida"),
    ({"subject": "Línea 1\nBcc: x@evil.com"}, "saltos de línea"),
    ({"subject": "x" * 201}, "no puede superar 200 caracteres"),
])
def test_invalid_custom_values_are_rejected_before_anything_is_built_or_sent(builder, sent, flask_app, kwargs, message):
    admin = as_user(flask_app, ADMIN)
    with pytest.raises(MailingValidationError) as info:
        send_manual("capstone", [], admin, now=at(date(2026, 11, 18)), **kwargs)
    assert message in info.value.user_message
    assert sent["calls"] == [] and builder.calls == []
    with pytest.raises(MailingValidationError):
        build_preview("capstone", admin, now=at(date(2026, 11, 18)), **kwargs)


def test_the_boundaries_of_a_custom_period_are_accepted(builder, sent, flask_app):
    admin = as_user(flask_app, ADMIN)
    today = date(2026, 11, 18)
    send_manual("capstone", [], admin, now=at(today), period_start="2026-11-18", period_end="2026-11-18")  # today, one day
    assert builder.calls[0].period_start == builder.calls[0].period_end == today
    send_manual("capstone", [], admin, now=at(today), subject="x" * 200,
                period_start=(today - timedelta(days=365)).isoformat(), period_end=today.isoformat())  # 366 days
    assert len(sent["calls"]) == 2


def test_the_scheduled_send_never_uses_custom_values(builder, sent):
    run_scheduled("capstone", date(2026, 11, 18))
    request = builder.calls[0]
    assert request.subject is None
    assert (request.period_start, request.period_end) == (date(2026, 11, 9), date(2026, 11, 15))
    assert sent["calls"][0]["subject"] == "[CODDI] Monitoreo de Alertas 18/11/2026"


def test_the_context_tells_the_screen_the_limits_of_the_custom_values(flask_app):
    ctx = get_mailing_context("capstone", as_user(flask_app, ADMIN), now=at(date(2026, 11, 18)))
    assert ctx["limits"] == {"max_date": "2026-11-18", "max_days": 366, "max_subject": 200}


def test_a_custom_send_is_marked_in_the_log(builder, flask_app, monkeypatch, caplog):
    monkeypatch.setattr(delivery, "send_email", lambda subject, html, emails: delivery.DeliveryResult(True))
    admin = as_user(flask_app, ADMIN)
    with caplog.at_level(logging.INFO):
        send_manual("capstone", [], admin, now=at(date(2026, 11, 18)), subject="A medida", period_start="2026-11-01", period_end="2026-11-07")
        send_manual("emin", [], admin, now=at(date(2026, 11, 18)))
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("mailing send")]
    assert "custom period=2026-11-01..2026-11-07" in lines[0] and "custom" not in lines[1]


# --------------------------------------------------------------------------- logging


def test_send_attempts_are_logged_without_body_or_url(builder, flask_app, monkeypatch, caplog, production, lambda_client):
    admin = as_user(flask_app, ADMIN)
    with caplog.at_level(logging.DEBUG):
        send_manual("emin", [EMIN_SEND[0]], admin)
        run_scheduled("capstone", date(2026, 11, 11))
    text = caplog.text
    assert "CUERPO-SECRETO-DEL-CORREO" not in text and "abc123secret" not in text
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("mailing send")]
    assert len(lines) == 2
    manual, scheduled = lines
    for field in ("client=emin", "trigger=manual", f"requested_by={ADMIN}", EMIN_SEND[0], TECH, "[CODDI] Monitoreo de Alertas", f"{TECH}=sent"):
        assert field in manual
    for field in ("client=capstone", "trigger=scheduled", "requested_by=-"):
        assert field in scheduled
    host = config.get_hostname()
    for line in (manual, scheduled):
        assert "environment=production" in line and f"host={host}" in line


# --------------------------------------------------------------------------- one-time erratum send


def test_the_erratum_send_goes_to_the_scheduled_recipients_with_the_prefixed_subject(builder, sent):
    from src.mailing import send_erratum

    assert send_erratum("capstone", date(2026, 11, 25)) == "sent"
    (call,) = sent["calls"]
    assert call["subject"] == "[FE DE ERRATA] [CODDI] Monitoreo de Alertas 25/11/2026"
    assert call["emails"] == recipients.scheduled_emails("capstone")  # same recipients as the regular e-mail
    (request,) = builder.calls
    assert request.erratum is True and request.client == "capstone"
    assert (request.period_start, request.period_end) == (date(2026, 11, 16), date(2026, 11, 22))


def test_the_erratum_send_is_at_most_once_and_leaves_the_scheduled_marker_alone(builder, sent):
    from src.mailing import send_erratum

    assert send_erratum("capstone", date(2026, 11, 25)) == "sent"
    assert send_erratum("capstone", date(2026, 11, 25)) == "skipped"
    assert len(sent["calls"]) == 1
    assert state.read("capstone", date(2026, 11, 25)) is None  # the regular marker was never taken
    assert state.read("capstone", date(2026, 11, 25), kind=state.KIND_ERRATUM)["status"] == "sent"
    # ... so the regular scheduled send of that day is unaffected.
    assert run_scheduled("capstone", date(2026, 11, 25)) == "sent"
    assert [c["subject"] for c in sent["calls"]] == [
        "[FE DE ERRATA] [CODDI] Monitoreo de Alertas 25/11/2026", "[CODDI] Monitoreo de Alertas 25/11/2026",
    ]


def test_a_failed_erratum_send_is_not_retried_nor_reopened(builder, sent):
    from src.mailing import send_erratum

    sent["results"] = [delivery.DeliveryResult(False, "boom")]
    assert send_erratum("capstone", date(2026, 11, 25)) == "failed"
    assert len(sent["calls"]) == 1
    assert state.read("capstone", date(2026, 11, 25), kind=state.KIND_ERRATUM)["status"] == "failed"
    assert send_erratum("capstone", date(2026, 11, 25)) == "skipped"  # a timed-out send may have gone out: no blind resend


def test_the_erratum_preview_sends_nothing_and_claims_nothing(builder, sent):
    from src.mailing import build_erratum_preview

    preview = build_erratum_preview("capstone", date(2026, 11, 25))
    assert preview["subject"].startswith("[FE DE ERRATA] ")
    assert preview["recipients"] == recipients.scheduled_emails("capstone")
    assert sent["calls"] == [] and state.read("capstone", date(2026, 11, 25), kind=state.KIND_ERRATUM) is None


def test_a_regular_scheduled_send_never_asks_for_the_erratum(builder, sent):
    run_scheduled("capstone", date(2026, 11, 11))
    assert [r.erratum for r in builder.calls] == [False]
    assert sent["calls"][0]["subject"] == "[CODDI] Monitoreo de Alertas 11/11/2026"


# --------------------------------------------------------------------------- ticket 05: the empty EMIN e-mail
#
# Root cause (see src/mailing/config.py, MAILING_SCHEDULES): EMIN was DAILY ("the previous calendar day"), but its
# alerts reach the server with a median delay of ~53 h, so that day was empty when the e-mail was built. The
# tests below pin the fix (EMIN weekly) and the safeguards: an empty period and a failed load are different
# outcomes, and every send logs the data behind it.


def _alerts_frame(rows):
    from tests.test_alert_summary_email import _frame  # the page/e-mail parity tests' own alert frame

    return _frame(rows)


def _install(monkeypatch, tmp_path, rows, client="emin"):
    from tests.alert_partition_support import install_alerts

    install_alerts(monkeypatch, tmp_path, _alerts_frame(rows), client=client)


def alert_summary_module():
    from src.mailing import alert_summary

    return alert_summary


def _unknown_clients(schedules, recipients_registry, *others):
    """Mailing client keys that are not a dashboard client (`src.data.catalog.CLIENTS`, lower-cased)."""
    from src.data.catalog import CLIENTS

    known = {name.lower() for name in CLIENTS}
    keys = set(schedules) | set(recipients_registry)
    for other in others:
        keys |= set(other)
    return sorted(keys - known)


def test_every_mailing_client_key_is_a_dashboard_client():
    """A misspelled key (`enim`, `Emin`, `emin `) returns zero alerts without any error: it must fail here."""
    assert _unknown_clients(
        config.MAILING_SCHEDULES, config.MAILING_RECIPIENTS,
        config.MAILING_PARTITION_DEPENDENCY, config.MAILING_REQUIRE_ALERTS, SHIPPED_TECHNICAL_ONLY,
    ) == []
    assert all(key == config.normalize_client(key) for key in set(config.MAILING_SCHEDULES) | set(config.MAILING_RECIPIENTS))
    assert set(config.MAILING_SCHEDULES) <= set(config.MAILING_RECIPIENTS)  # nobody is scheduled without recipients


@pytest.mark.parametrize("typo", ["enim", "Emin", "emin ", "capstone-", "emín"])
def test_the_configuration_check_catches_a_misspelled_client_key(typo):
    schedules = {**config.MAILING_SCHEDULES, typo: {"frequency": "weekly", "weekday": "wednesday", "time": "12:00"}}
    assert _unknown_clients(schedules, config.MAILING_RECIPIENTS) == [typo]
    recipient_registry = {**config.MAILING_RECIPIENTS, typo: []}
    assert _unknown_clients(config.MAILING_SCHEDULES, recipient_registry) == [typo]


def test_regression_emin_summary_has_content_when_its_alerts_arrive_late(monkeypatch, tmp_path, flask_app):
    """The confirmed root cause. Snapshot of the data at the send time, Wednesday 11/11/2026: the alerts of the
    last two days (9 and 10 Nov) have not arrived yet (EMIN's alerts take ~53 h). The old daily period (the
    previous day, 10/11) was empty on that snapshot; the whole previous week has the alerts that did arrive."""
    _install(monkeypatch, tmp_path, [
        {"UnitId": "BULL-1", "sistema": "motor", "Timestamp": "2026-11-03 16:00"},
        {"UnitId": "BULL-1", "sistema": "motor", "Timestamp": "2026-11-04 16:00"},
        {"UnitId": "BULL-2", "sistema": "frenos", "Timestamp": "2026-11-06 16:00"},
    ])
    send_day = date(2026, 11, 11)
    assert config.MAILING_SCHEDULES["emin"]["frequency"] == "weekly"

    old_period = periods.compute_period("daily", send_day)  # what EMIN used to cover: 10/11
    assert alert_summary_module().load_period_records("emin", old_period.start, old_period.end) == []  # the bug

    preview = build_preview("emin", as_user(flask_app, ADMIN), now=at(send_day))
    assert "3 alertas en 2 equipos" in preview["html"]
    assert "Sin alertas registradas en el período." not in preview["html"]


@pytest.mark.parametrize(
    "send_day, day",
    [
        (date(2026, 11, 18), date(2026, 11, 17)),
        (date(2026, 1, 1), date(2025, 12, 31)),     # across the year
        (date(2026, 9, 7), date(2026, 9, 6)),       # the 23-hour day: Chile springs forward the night of Sep 5-6
        (date(2026, 4, 6), date(2026, 4, 5)),       # the 25-hour day: Chile falls back the night of Apr 4-5
    ],
)
def test_daily_period_is_the_previous_calendar_day_with_inclusive_start_and_end(send_day, day):
    period = periods.compute_period("daily", send_day)
    assert (period.start, period.end) == (day, day) and period.days == 1


DST_SPRING_FORWARD_BUG = pytest.mark.xfail(
    strict=True,
    reason=(
        "Known defect of the filter the Alertas page shares (`filter_prepared_rows`, `_filter_alerts`): Chile springs "
        "forward at local midnight, so the boundary of Sunday 06/09/2026 does not exist, `to_utc_naive` returns NaT and "
        "the filter is IGNORED (open bound) instead of cut at the real instant. Fixing it changes the page too."
    ),
)
DST_25_HOUR_DAY_BUG = pytest.mark.xfail(
    strict=True,
    reason=(
        "Same shared filter: the end of a day is the start of that day + a fixed 24 h, so on the 25-hour day "
        "(Saturday 04/04/2026) the repeated hour 23:00-24:00 belongs to no day. Only a one-day period is affected."
    ),
)


@pytest.mark.parametrize(
    "day, inside, outside",
    [
        # 17/11 in summer (UTC-3): 00:00 local = 03:00 UTC, 23:59 local = 02:59 UTC of the 18th.
        (date(2026, 11, 17), ["2026-11-17 03:00", "2026-11-17 15:00", "2026-11-18 02:59"],
         ["2026-11-17 02:59", "2026-11-18 03:00"]),
        # 04/04: the 25-hour day (the clocks fall back 24:00 -> 23:00, UTC-3 -> UTC-4): 03:00 UTC to 04:00 UTC of the 5th.
        pytest.param(date(2026, 4, 4), ["2026-04-04 03:00", "2026-04-05 03:59"], ["2026-04-04 02:59", "2026-04-05 04:00"],
                     marks=DST_25_HOUR_DAY_BUG),
        # 05/04, the day after: 24 hours again, from 04:00 UTC to 04:00 UTC of the 6th.
        (date(2026, 4, 5), ["2026-04-05 04:00", "2026-04-06 03:59"], ["2026-04-05 03:59", "2026-04-06 04:00"]),
        # 06/09: the 23-hour day (the clocks jump 00:00 -> 01:00, UTC-4 -> UTC-3): 04:00 UTC to 03:00 UTC of the 7th.
        pytest.param(date(2026, 9, 6), ["2026-09-06 04:00", "2026-09-07 02:59"], ["2026-09-06 03:59", "2026-09-07 03:00"],
                     marks=DST_SPRING_FORWARD_BUG),
    ],
)
def test_the_chile_day_filter_keeps_00_00_and_23_59_and_drops_the_neighbours(monkeypatch, day, inside, outside):
    from src.data import loaders

    stamps = inside + outside
    frame = _alerts_frame([{"UnitId": f"U-{i}", "sistema": "motor", "Timestamp": s} for i, s in enumerate(stamps)])
    monkeypatch.setattr(loaders, "load_alerts_for_scope", lambda client, **kwargs: frame)
    kept = alert_summary_module().load_period_records("emin", day, day)
    assert sorted(r.unit for r in kept) == sorted(f"U-{i}" for i in range(len(inside)))


@DST_SPRING_FORWARD_BUG
def test_a_week_ending_on_the_spring_forward_sunday_leaves_out_the_next_days(monkeypatch):
    """The realistic case of that defect: the weekly e-mail sent Wed 09/09/2026 covers Mon 31/08 - Sun 06/09."""
    from src.data import loaders

    frame = _alerts_frame([
        {"UnitId": "IN", "sistema": "motor", "Timestamp": "2026-09-07 02:59"},    # Sun 06/09 23:59 Chile (UTC-3)
        {"UnitId": "OUT", "sistema": "motor", "Timestamp": "2026-09-07 03:00"},   # Mon 07/09 00:00 Chile
    ])
    monkeypatch.setattr(loaders, "load_alerts_for_scope", lambda client, **kwargs: frame)
    period = periods.compute_period("weekly", date(2026, 9, 9))
    assert [r.unit for r in alert_summary_module().load_period_records("emin", period.start, period.end)] == ["IN"]


def test_a_failing_loader_aborts_the_scheduled_send_and_never_builds_an_empty_email(monkeypatch, sent, caplog):
    from src.data import loaders
    from src.data.alert_partitions import AlertPartitionError

    calls = []

    def broken(client, **kwargs):
        calls.append(client)
        raise AlertPartitionError("Could not read alert partition")

    monkeypatch.setattr(loaders, "load_alerts_for_scope", broken)
    with caplog.at_level(logging.INFO):
        result = run_scheduled("emin", date(2026, 11, 11), sleep=lambda seconds: None)
    assert result == "failed"
    assert sent["calls"] == []  # nothing went out: in particular no "Sin alertas" e-mail
    assert len(calls) == len(config.get_retry_delays()) + 1  # retried as ticket 01 defines, then gave up
    assert state.read("emin", date(2026, 11, 11))["status"] == "failed"
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("UNAVAILABLE" in message and "client=emin" in message for message in errors)
    assert any("FAILED after" in message for message in errors)
    assert not any("Sin alertas" in r.getMessage() for r in caplog.records)


def test_a_client_without_alert_partitions_is_data_unavailable_not_an_empty_period(monkeypatch, tmp_path, flask_app, sent):
    """A mismatched client id (or a missing data root) used to read as "no alerts" with no error at all."""
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path / "nothing-here"))
    admin = as_user(flask_app, ADMIN)
    with pytest.raises(MailingError) as preview_error:
        build_preview("emin", admin, now=at(date(2026, 11, 11)))
    assert preview_error.value.code == "data_unavailable"
    with pytest.raises(MailingError) as send_error:  # the manual send shows it instead of sending
        send_manual("emin", [TECH], admin, now=at(date(2026, 11, 11)))
    assert send_error.value.code == "data_unavailable" and sent["calls"] == []
    assert "Sin alertas" not in send_error.value.user_message


def test_a_successful_load_with_zero_alerts_sends_the_empty_state_email(monkeypatch, tmp_path, sent, caplog):
    _install(monkeypatch, tmp_path, [{"UnitId": "BULL-1", "sistema": "motor", "Timestamp": "2026-10-01 16:00"}])
    with caplog.at_level(logging.INFO):
        assert run_scheduled("emin", date(2026, 11, 11)) == "sent"
    assert len(sent["calls"]) == 1
    html = sent["calls"][0]["html"]
    assert "Sin alertas esta semana" in html and "No hubo alertas en la semana del" in html  # Spec 1, change 3.2
    assert "Semana del 02-11-2026 al 08-11-2026" in html  # the period dates stay in the empty state (dd-mm-aaaa, C-1)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "ZERO alerts" in r.getMessage()]
    assert len(warnings) == 1 and "client=emin" in warnings[0] and "period=2026-11-02..2026-11-08" in warnings[0]


def test_every_send_logs_the_data_behind_it(monkeypatch, tmp_path, sent, flask_app, caplog):
    _install(monkeypatch, tmp_path, [
        {"UnitId": "BULL-1", "sistema": "motor", "Timestamp": "2026-11-03 16:00"},
        {"UnitId": "BULL-1", "sistema": "motor", "Timestamp": "2026-11-04 16:00"},
        {"UnitId": "BULL-2", "sistema": "frenos", "Timestamp": "2026-11-06 16:00"},
        {"UnitId": "BULL-3", "sistema": "frenos", "Timestamp": "2026-11-10 16:00"},  # same week partition, outside the period
    ])
    with caplog.at_level(logging.INFO):
        run_scheduled("emin", date(2026, 11, 11))
        send_manual("emin", [TECH], as_user(flask_app, ADMIN), now=at(date(2026, 11, 11)))
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("mailing send |")]
    assert len(lines) == 2  # scheduled + manual
    for line in lines:
        assert "client=emin period=2026-11-02..2026-11-08 alerts_loaded=4 alerts_after_filters=3 affected_units=2" in line
    assert "3 alertas en 2 equipos" in sent["calls"][0]["html"]  # the e-mail shows what the log says


def test_a_send_log_without_a_built_report_says_so_instead_of_inventing_numbers(builder, sent, caplog):
    with caplog.at_level(logging.INFO):
        run_scheduled("capstone", date(2026, 11, 11))
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("mailing send |"))
    assert "data: client=capstone none (report not built, or the builder gave no data summary)" in line


@pytest.mark.parametrize("client", ["emin", "capstone"])
def test_builder_totals_equal_the_alertas_page_for_emin_and_capstone(monkeypatch, tmp_path, client):
    """The e-mail and the page read the same partitions: same total, same units."""
    from dashboard.callbacks import alerts_callbacks
    from src.mailing import alert_stats as stats

    _install(monkeypatch, tmp_path, [
        {"UnitId": "U-1", "sistema": "motor", "Timestamp": "2026-11-03 16:00"},
        {"UnitId": "U-1", "sistema": "motor", "Timestamp": "2026-11-04 16:00"},
        {"UnitId": "U-2", "sistema": "frenos", "Timestamp": "2026-11-06 16:00"},
        {"UnitId": "U-3", "sistema": "motor", "Timestamp": "2026-11-09 02:59"},   # Sun 8/11 23:59 Chile: inside
        {"UnitId": "U-3", "sistema": "motor", "Timestamp": "2026-11-09 03:00"},   # Mon 9/11 00:00 Chile: outside
        {"UnitId": "U-4", "sistema": "motor", "Timestamp": "2026-10-30 16:00"},   # the week before: outside
    ], client=client)
    start, end = date(2026, 11, 2), date(2026, 11, 8)
    records = alert_summary_module().load_period_records(client, start, end)
    caption = alerts_callbacks.update_general_tab(client, start.isoformat(), end.isoformat(), {})[5]
    assert f"Mostrando {len(records)} alertas de {len(stats.unit_counts(records))} unidades" in caption
    assert (len(records), len(stats.unit_counts(records))) == (4, 3)

    request = report.ReportRequest(client, "weekly", start, end, date(2026, 11, 11))
    meta = alert_summary_module().build_alert_summary(request).meta
    assert (meta["total_alerts"], meta["affected_units"]) == (4, 3)
    assert meta["alerts_after_filters"] == 4 and meta["alerts_loaded"] >= 4


# --------------------------------------------------------------------------- Spec 1, change 3: outcome unknown


def _connection_closed():
    from botocore.exceptions import ConnectionClosedError

    return ConnectionClosedError(endpoint_url=SECRET_ARN)


def _connect_timeout():
    from botocore.exceptions import ConnectTimeoutError

    return ConnectTimeoutError(endpoint_url=SECRET_ARN)


def _endpoint_unreachable():
    from botocore.exceptions import EndpointConnectionError

    return EndpointConnectionError(endpoint_url=SECRET_ARN)


def _no_credentials():
    from botocore.exceptions import NoCredentialsError

    return NoCredentialsError()


@pytest.mark.parametrize("error", [_read_timeout(), _connection_closed()])
def test_a_request_that_left_and_got_no_answer_is_outcome_unknown(lambda_client, error):
    lambda_client["client"] = FakeLambdaClient(error=error)
    result = delivery.send_email("s", "h", ["a@x.cl"])
    assert not result.ok and result.unknown and result.outcome == delivery.OUTCOME_UNKNOWN


@pytest.mark.parametrize("error", [_connect_timeout(), _endpoint_unreachable(), _no_credentials(),
                                   _client_error("AccessDeniedException")])
def test_a_request_that_never_reached_the_lambda_is_rejected(lambda_client, error):
    lambda_client["client"] = FakeLambdaClient(error=error)
    result = delivery.send_email("s", "h", ["a@x.cl"])
    assert not result.ok and not result.unknown and result.outcome == delivery.OUTCOME_REJECTED


def test_a_result_built_without_an_outcome_derives_it_from_ok():
    assert delivery.DeliveryResult(True).outcome == delivery.OUTCOME_ACCEPTED
    assert delivery.DeliveryResult(False, "x").outcome == delivery.OUTCOME_REJECTED
    with pytest.raises(ValueError):
        delivery.DeliveryResult(True, outcome=delivery.OUTCOME_UNKNOWN)


def test_a_scheduled_summary_with_outcome_unknown_is_recorded_and_never_resent(builder, sent, caplog):
    day = date(2026, 11, 10)
    sent["results"] = [delivery.unknown_result()] + [delivery.DeliveryResult(True)] * 5
    waits = []
    with caplog.at_level(logging.ERROR):
        assert run_scheduled("emin", day, sleep=waits.append) == "unknown"
    assert len(sent["calls"]) == 1 and waits == []  # no retry inside the run
    assert state.read("emin", day)["status"] == "unknown"
    assert run_scheduled("emin", day) == "skipped" and len(sent["calls"]) == 1  # nor on the next tick
    assert any("UNKNOWN" in r.getMessage().upper() for r in caplog.records if r.levelno >= logging.ERROR)


def test_a_rejected_scheduled_summary_is_still_retried(builder, sent):
    sent["results"] = [delivery.DeliveryResult(False, "rechazado", delivery.OUTCOME_REJECTED), delivery.DeliveryResult(True)]
    assert run_scheduled("emin", date(2026, 11, 10), sleep=lambda s: None) == "sent"
    assert len(sent["calls"]) == 2


def test_a_manual_send_with_outcome_unknown_says_so(builder, sent, flask_app):
    sent["results"] = [delivery.unknown_result()]
    result = send_manual("emin", [], as_user(flask_app, ADMIN))
    assert result["status"] == "unknown" and len(sent["calls"]) == 1

"""The two weekly fleet-history e-mails of EMIN: Problemas críticos (Monday 16:30) and Evolución (Thursday 18:00)."""

import base64
import json
import logging
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from shared.risk_thresholds import GREEN, RED, YELLOW, RiskThresholds, zone_of
from src.data.emin_daily_scores import CONTRACT
from src.mailing import config, delivery, fleet_history as fh, fleet_history_job as job, fleet_history_store as store
from src.mailing import fleet_mail, fleet_scatter_html as chart_html
from src.mailing.scheduler import MailingScheduler

RUN = "20261209T0000-0300-" + "d" * 64
OTHER = "20261209T0000-0300-" + "e" * 64
SANTIAGO = ZoneInfo("America/Santiago")
HISTORY = ({"CT-1": 4.0, "CT-2": 40.0, "CT-3": 7.0, "CT-4": 3.0, "CT-5": 2.0, "CT-6": 1.0, "CT-7": 8.0}, "weekly-run")


def _row(unit, day, points, status="observed", **extra):
    flags = {"observed": (True, False), "estimated": (False, True), "no_evidence": (False, False)}[status]
    row = {"unit": unit, "day": day, "rank": 1, "points": points, "has_observation": flags[0], "estimated": flags[1],
           "alert_points": 0, "event_points": 0, "oil_points": 0}
    row.update(extra)
    return row


def _write(root, day, rows, run=RUN, evidence="2026-12-10T10:00:00+00:00", raw=None):
    folder = root / "fleet_history" / "golden" / "emin" / "daily_scores" / f"day={day}"
    folder.mkdir(parents=True, exist_ok=True)
    text = raw if raw is not None else json.dumps({"contract": CONTRACT, "day": day, "cutoff": "x", "run": run,
                                                   "evidence_as_of": evidence, "scores": rows})
    (folder / "scores.json").write_text(text, encoding="utf-8")


def _rows(day, **points):
    return [_row(unit, day, value) for unit, value in points.items()]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A production-like process: state dir in tmp, S3 refresh and transport faked."""
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEPLOY_STATUS", "POC")
    monkeypatch.setattr(job.data_sync, "sync_before_send", lambda *a, **k: True)
    sent = []

    def send(subject, html, recipients):
        sent.append((subject, html, list(recipients)))
        return delivery.DeliveryResult(True)

    return type("World", (), {"root": tmp_path / "data", "sent": sent, "send": staticmethod(send)})()


def _run(world, kind, send_date, **extra):
    return job.run_check("emin", kind, send_date, send=world.send, data_root=world.root, historical=HISTORY, **extra)


# ── schedule and gate ─────────────────────────────────────────────────────────────────────────────
def test_schedule_values_are_guarded():
    assert config.FLEET_HISTORY_SCHEDULES == {"critical": {"weekday": "monday", "time": "16:30"},
                                              "evolution": {"weekday": "thursday", "time": "18:00"}}
    assert config.FLEET_HISTORY_CLIENTS == frozenset({"emin"})
    assert config.fleet_history_button_url() == "https://poc.tds.coddi.ai/alerts-dashboard/"
    assert config.FLEET_HISTORY_SUPPORT_EMAIL == "tds@coddi.ai"
    assert config.MAILING_SCHEDULES["emin"] == {"frequency": "weekly", "weekday": "wednesday", "time": "12:30"}  # untouched


def test_due_checks_follow_the_santiago_clock():
    at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=SANTIAGO)
    assert job.due_checks(at(7, 16, 30)) == [("emin", job.KIND_CRITICAL, date(2026, 12, 7))]          # Monday
    assert job.due_checks(at(7, 16, 44)) == [("emin", job.KIND_CRITICAL, date(2026, 12, 7))]          # inside the grace
    assert job.due_checks(at(7, 16, 29)) == [] and job.due_checks(at(7, 16, 46)) == []                # outside it
    assert job.due_checks(at(8, 16, 30)) == [] and job.due_checks(at(7, 18, 0)) == []                  # wrong day / hour
    assert job.due_checks(at(10, 18, 0)) == [("emin", job.KIND_EVOLUTION, date(2026, 12, 10))]        # Thursday
    utc = datetime(2026, 12, 7, 19, 30, tzinfo=ZoneInfo("UTC"))                                        # 16:30 in Santiago (UTC-3)
    assert job.due_checks(utc) == [("emin", job.KIND_CRITICAL, date(2026, 12, 7))]


def test_published_day_before_the_send_date_sends_with_that_day_as_reference(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 31, "CT-2": 3}))
    result = _run(world, job.KIND_CRITICAL, date(2026, 12, 7))
    assert result.status == "ok" and result.reference_day == "2026-12-06"
    subject, html, recipients = world.sent[0]
    assert subject == "Emin · Problemas críticos · 1 equipo en estado crítico"
    assert recipients == ["tds@coddi.ai", "warren@coddi.ai"]  # the weekly summary's recipients (technical only)
    record = store.read(job.KIND_CRITICAL, "emin", date(2026, 12, 7))
    assert record["status"] == "ok" and record["reference_day"] == "2026-12-06" and record["run"] == RUN
    assert record["critical"] == 1 and record["without_evidence"] == 0 and record["sent_at"]


def test_the_latest_published_day_is_the_reference(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 5}))
    _write(world.root, "2026-12-07", _rows("2026-12-07", **{"CT-1": 40}))  # published later than the expected day
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).reference_day == "2026-12-07"
    _write(world.root, "2026-12-20", _rows("2026-12-20", **{"CT-1": 40}))  # a future object is never used
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 8)).reference_day == "2026-12-07"


@pytest.mark.parametrize("raw", [None, "{ not json", json.dumps({"contract": "other"})])
def test_missing_or_invalid_expected_day_sends_nothing_and_logs_the_reason(world, caplog, raw):
    _write(world.root, "2026-12-04", _rows("2026-12-04", **{"CT-1": 40}))     # the latest day found
    if raw is not None:
        _write(world.root, "2026-12-06", [], raw=raw)
    with caplog.at_level(logging.ERROR):
        result = _run(world, job.KIND_CRITICAL, date(2026, 12, 7))
    assert result.status == "gated" and world.sent == []
    assert "06-12-2026" in result.detail and "04-12-2026" in result.detail   # expected day and latest day found
    assert any("GATED" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    assert store.read(job.KIND_CRITICAL, "emin", date(2026, 12, 7))["status"] == "gated"


def test_no_retry_a_slot_is_recorded_and_never_sends_twice(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 31}))
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).status == "ok"
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).status == "skipped"   # a second worker / a restart
    assert len(world.sent) == 1
    failing = lambda *a: delivery.DeliveryResult(False, "rechazado")
    _write(world.root, "2026-12-13", _rows("2026-12-13", **{"CT-1": 31}))
    first = job.run_check("emin", job.KIND_CRITICAL, date(2026, 12, 14), send=failing, data_root=world.root, historical=HISTORY)
    assert first.status == "failed" and first.detail == "rechazado"
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 14)).status == "skipped"   # a failed send is not retried
    assert len(world.sent) == 1


def test_a_transport_that_raises_ends_failed_without_crashing(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 31}))
    def boom(*args):
        raise RuntimeError("secret ARN")
    result = job.run_check("emin", job.KIND_CRITICAL, date(2026, 12, 7), send=boom, data_root=world.root, historical=HISTORY)
    assert result.status == "failed" and "ARN" not in result.detail


def test_client_switch_and_production_only(world, monkeypatch):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 31}))
    assert job.run_check("capstone", job.KIND_CRITICAL, date(2026, 12, 7), send=world.send, data_root=world.root).status == "skipped"
    monkeypatch.setenv("DEPLOY_STATUS", "dev")
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).status == "skipped"
    assert world.sent == [] and store.read(job.KIND_CRITICAL, "emin", date(2026, 12, 7)) is None
    monkeypatch.setattr(config, "FLEET_HISTORY_CLIENTS", frozenset({"emin", "capstone"}))
    assert config.fleet_history_enabled("CAPSTONE") and job.due_checks(datetime(2026, 12, 7, 16, 30, tzinfo=SANTIAGO))[0][0] == "capstone"


def test_an_enabled_client_without_daily_objects_sends_nothing_and_logs_an_error_each_time(world, caplog):
    with caplog.at_level(logging.ERROR):
        assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).status == "gated"
        assert _run(world, job.KIND_CRITICAL, date(2026, 12, 14)).status == "gated"
    assert world.sent == [] and sum("GATED" in r.getMessage() for r in caplog.records) == 2


# ── Thursday baseline ─────────────────────────────────────────────────────────────────────────────
def _monday_record(reference_day, status="ok", monday=date(2026, 12, 7)):
    assert store.claim(job.KIND_CRITICAL, "emin", monday)
    store.finish(job.KIND_CRITICAL, "emin", monday, status, reference_day=reference_day)


def test_evolution_baseline_is_the_reference_day_of_the_monday_record(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 31, "CT-3": 5}))
    _write(world.root, "2026-12-09", _rows("2026-12-09", **{"CT-1": 12, "CT-3": 5}))
    _monday_record("2026-12-06")
    result = _run(world, job.KIND_EVOLUTION, date(2026, 12, 10))
    assert result.status == "ok" and (result.baseline_day, result.reference_day) == ("2026-12-06", "2026-12-09")
    assert store.read(job.KIND_EVOLUTION, "emin", date(2026, 12, 10))["baseline_day"] == "2026-12-06"


def test_evolution_without_a_monday_record_uses_the_day_before_that_monday(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 31}))
    _write(world.root, "2026-12-09", _rows("2026-12-09", **{"CT-1": 12}))
    assert _run(world, job.KIND_EVOLUTION, date(2026, 12, 10)).baseline_day == "2026-12-06"
    # A Monday mail that did not go out is not a Monday record either
    _write(world.root, "2026-12-16", _rows("2026-12-16", **{"CT-1": 12}))
    _monday_record("2026-12-12", status="failed", monday=date(2026, 12, 14))
    assert _run(world, job.KIND_EVOLUTION, date(2026, 12, 17)).status == "gated"   # day before that Monday not published


def test_evolution_without_any_baseline_or_without_a_later_reference_is_not_sent(world):
    _write(world.root, "2026-12-09", _rows("2026-12-09", **{"CT-1": 12}))
    result = _run(world, job.KIND_EVOLUTION, date(2026, 12, 10))
    assert result.status == "gated" and "No hay jornada de comparación" in result.detail and world.sent == []
    _write(world.root, "2026-12-09", _rows("2026-12-09", **{"CT-1": 12}))
    _monday_record("2026-12-09", monday=date(2026, 12, 14))      # a baseline that is not earlier than the reference
    _write(world.root, "2026-12-16", _rows("2026-12-16", **{"CT-1": 12}))
    _write(world.root, "2026-12-09", _rows("2026-12-09", **{"CT-1": 12}))
    late = _run(world, job.KIND_EVOLUTION, date(2026, 12, 17))
    assert late.status == "ok"                                    # 12-09 < 12-16: fine
    _monday_record("2026-12-16", monday=date(2026, 12, 21))
    assert _run(world, job.KIND_EVOLUTION, date(2026, 12, 24)).status == "gated"


def test_the_baseline_day_is_read_again_at_send_time(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 5}))
    _write(world.root, "2026-12-09", _rows("2026-12-09", **{"CT-1": 40}))
    _monday_record("2026-12-06")
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 35}), evidence="2026-12-08T10:00:00+00:00")  # D+1 update
    _run(world, job.KIND_EVOLUTION, date(2026, 12, 10))
    assert "Sigue crítico" in world.sent[0][1] and "Nuevo crítico" not in world.sent[0][1]


# ── Thursday baseline = what the Monday mail showed (snapshot) ─────────────────────────────────────
def _monday_and_thursday(world, rewrite=None, drop_object=False, thursday_points=None):
    """Send Monday 7 Dec (reference day 6 Dec), optionally damage the 6 Dec object, then send Thursday 10 Dec."""
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 5, "CT-3": 31}))
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).status == "ok"
    if rewrite:
        _write(world.root, "2026-12-06", _rows("2026-12-06", **rewrite), evidence="2026-12-08T10:00:00+00:00")
    if drop_object:
        (world.root / "fleet_history" / "golden" / "emin" / "daily_scores" / "day=2026-12-06" / "scores.json").unlink()
    _write(world.root, "2026-12-09", _rows("2026-12-09", **(thursday_points or {"CT-1": 40, "CT-3": 12})))
    return _run(world, job.KIND_EVOLUTION, date(2026, 12, 10))


def test_the_monday_record_keeps_a_snapshot_of_what_the_mail_showed(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 5, "CT-3": 31})
           + [_row("CT-9", "2026-12-06", None, status="no_evidence")])
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).status == "ok"
    snapshot = store.read(job.KIND_CRITICAL, "emin", date(2026, 12, 7))["snapshot"]
    assert snapshot["version"] == 1 and snapshot["day"] == "2026-12-06" and snapshot["run"] == RUN
    assert (snapshot["green_max"], snapshot["red_min"]) == (10, 29)
    assert snapshot["units"]["CT-3"] == {"status": "observed", "x": 31.0, "y": 7.0}
    assert snapshot["units"]["CT-1"]["x"] == 5.0
    assert snapshot["units"]["CT-9"] == {"status": "no_evidence", "x": None, "y": None}
    assert len(json.dumps(snapshot)) < 2000


def test_no_snapshot_for_a_mail_that_did_not_go_out_nor_for_the_thursday_mail(world):
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 14)).status == "gated"          # nothing published
    assert "snapshot" not in store.read(job.KIND_CRITICAL, "emin", date(2026, 12, 14))
    assert _monday_and_thursday(world).status == "ok"
    assert "snapshot" not in store.read(job.KIND_EVOLUTION, "emin", date(2026, 12, 10))


def test_thursday_uses_the_snapshot_even_when_the_monday_object_is_rewritten(world, caplog):
    with caplog.at_level(logging.WARNING):                                     # CT-3 was 31 when Monday's mail went out
        result = _monday_and_thursday(world, rewrite={"CT-1": 5, "CT-3": 3}, thursday_points={"CT-1": 40, "CT-3": 35})
    assert result.status == "ok"
    html = world.sent[-1][1]
    assert "+4,0" in html and "+32,0" not in html                              # CT-3: 31 -> 35 (the rewritten 3 -> 35 is +32)
    record = store.read(job.KIND_EVOLUTION, "emin", date(2026, 12, 10))
    assert record["baseline_source"] == "snapshot" and record["baseline_drift"] == 1
    assert any("changed in 1 unit(s)" in r.getMessage() for r in caplog.records)


def test_thursday_sends_from_the_snapshot_when_the_monday_object_is_gone(world):
    result = _monday_and_thursday(world, drop_object=True)
    assert result.status == "ok" and result.baseline_day == "2026-12-06"
    record = store.read(job.KIND_EVOLUTION, "emin", date(2026, 12, 10))
    assert record["baseline_source"] == "snapshot" and record.get("baseline_drift") is None


def test_an_unchanged_object_reports_no_drift(world):
    _monday_and_thursday(world)
    record = store.read(job.KIND_EVOLUTION, "emin", date(2026, 12, 10))
    assert record["baseline_source"] == "snapshot" and record["baseline_drift"] == 0


def test_a_monday_record_without_a_snapshot_falls_back_to_reading_the_day_again(world, caplog):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 5, "CT-3": 31}))
    _write(world.root, "2026-12-09", _rows("2026-12-09", **{"CT-1": 40, "CT-3": 12}))
    _monday_record("2026-12-06")                                               # an older record: no snapshot field
    with caplog.at_level(logging.WARNING):
        assert _run(world, job.KIND_EVOLUTION, date(2026, 12, 10)).status == "ok"
    assert store.read(job.KIND_EVOLUTION, "emin", date(2026, 12, 10))["baseline_source"] == "day object"
    assert any("no usable snapshot" in r.getMessage() for r in caplog.records)


def test_a_snapshot_taken_with_other_limits_is_not_used(world):
    from shared.risk_thresholds import risk_thresholds_override
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 5, "CT-3": 31}))
    _write(world.root, "2026-12-09", _rows("2026-12-09", **{"CT-1": 40, "CT-3": 12}))
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).status == "ok"
    with risk_thresholds_override(RiskThresholds(green_max=10, red_min=35)):
        assert _run(world, job.KIND_EVOLUTION, date(2026, 12, 10)).status == "ok"
    assert store.read(job.KIND_EVOLUTION, "emin", date(2026, 12, 10))["baseline_source"] == "day object"


def test_snapshot_round_trip_and_validation():
    limits = RiskThresholds()
    good = {"version": 1, "day": "2026-12-06", "run": RUN, "evidence_as_of": None, "green_max": 10, "red_min": 29,
            "units": {"CT-1": {"status": "observed", "x": 31, "y": 4}, "CT-2": {"status": "no_evidence", "x": None, "y": None}}}
    rebuilt = fh.day_from_snapshot(good, "2026-12-06", {"CT-1": 9.0}, limits)
    assert [(p.unit, p.x, p.y, p.level, p.zone) for p in rebuilt.positions] == [
        ("CT-1", 31.0, 9.0, "critical", "red"), ("CT-2", None, None, None, None)]   # y is the current one
    assert fh.snapshot_of(rebuilt)["units"]["CT-1"] == {"status": "observed", "x": 31.0, "y": 9.0}
    broken = [None, "x", {}, {**good, "version": 2}, {**good, "day": "2026-12-07"}, {**good, "units": {}},
              {**good, "red_min": 35}, {**good, "units": {"CT-1": {"status": "weird", "x": 1}}},
              {**good, "units": {"CT-1": {"status": "no_evidence", "x": 3}}}, {**good, "units": {"CT-1": "x"}},
              {**good, "units": {"CT-1": {"x": 1}}}]
    assert all(fh.day_from_snapshot(item, "2026-12-06", {}, limits) is None for item in broken)


# ── what counts as critical, zones, labels ────────────────────────────────────────────────────────
def test_critical_means_29_or_more_and_zones_use_the_shared_function():
    limits = RiskThresholds()
    at = lambda points, y=1.0: fh.position_of(_row("U", "2026-12-08", points), y, limits)
    assert not at(28.9).is_critical and at(29).is_critical and at(29.1).is_critical
    assert [zone_of(x, y, limits) for x, y in ((10, 10), (10.1, 5), (28.9, 28.9), (29, 0), (0, 29))] == [GREEN, YELLOW, YELLOW, RED, RED]
    assert at(10, 10).zone == GREEN and at(28.9, 28.9).zone == YELLOW and at(0, 29).zone == RED
    with pytest.raises(Exception):
        RiskThresholds(green_max=40, red_min=30)


def test_changing_the_shared_thresholds_changes_the_mail(world):
    from shared.risk_thresholds import risk_thresholds_override

    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 25}))
    with risk_thresholds_override(RiskThresholds(green_max=10, red_min=20)):
        day = fh.load_day("2026-12-06", HISTORY[0], world.root)
        html = fleet_mail.build_critical("emin", day).html
    assert [p.unit for p in day.critical] == ["CT-1"] and "Estos equipos tienen 20 o más Puntos de Riesgo" in html


def test_red_by_the_average_only_is_plotted_there_but_not_critical():
    day = fh.FleetDay("2026-12-08", RUN, None, (fh.position_of(_row("CT-2", "2026-12-08", 3), 40.0),), RiskThresholds())
    assert day.critical == [] and day.zone_counts() == {GREEN: 0, YELLOW: 0, RED: 1}


def test_units_without_evidence_or_a_null_axis_are_counted_and_never_plotted_or_classified():
    rows = [_row("A", "d", 40), _row("B", "d", None), _row("C", "d", 0, status="no_evidence"), _row("D", "d", 5, status="no_evidence"),
            _row("E", "d", 4, status="estimated"), _row("F", "d", 33, status="estimated"),
            _row("G", "d", 9, has_observation=True, estimated=True)]
    day = fh.FleetDay("2026-12-06", RUN, None, tuple(fh.position_of(r, 4.0) for r in rows), RiskThresholds())
    assert [p.unit for p in day.without_evidence] == ["B", "C", "D"]
    assert all(p.level is None and p.zone is None for p in day.without_evidence if p.unit in "CD")
    assert [p.unit for p in day.critical] == ["A", "F"]                       # estimated rows are listed too
    assert day.by_unit()["G"].status == "observed"                            # both flags true: Observada
    assert fh.level_counts(day) == {"critical": 2, "alert": 0, "monitor": 2, "clear": 0}
    html = fleet_mail.build_critical("emin", day).html
    assert "3 equipos sin evidencia en esa jornada" in html and "Estimada" in html and "Observada" in html


def test_a_unit_without_a_historical_average_is_listed_but_not_plotted():
    day = fh.FleetDay("2026-12-06", RUN, None, (fh.position_of(_row("A", "d", 40), None), fh.position_of(_row("B", "d", 3), 2.0)), RiskThresholds())
    assert day.plottable[0].unit == "B" and day.critical[0].unit == "A"
    html = fleet_mail.build_critical("emin", day).html
    assert "No disponible" in html and "1 equipo sin promedio histórico no se grafica" in html


def test_change_label_precedence_and_abnormal_set():
    pos = lambda unit, points: fh.position_of(_row(unit, "d", points), 1.0)
    cases = {"new": (5, 30, fh.NEW_CRITICAL), "left": (30, 5, fh.LEFT_CRITICAL), "still": (30, 40, fh.STILL_CRITICAL),
             "up": (0, 15, fh.WENT_UP), "down": (15, 3, fh.WENT_DOWN), "same": (15, 20, None), "same2": (0, 0, None)}
    for name, (before, after, label) in cases.items():
        assert fh.change_label(pos(name, before), pos(name, after)) == label, name
    base = fh.FleetDay("2026-12-06", RUN, None, tuple(pos(n, c[0]) for n, c in cases.items()), RiskThresholds())
    ref = fh.FleetDay("2026-12-09", RUN, None, tuple(pos(n, c[1]) for n, c in cases.items()), RiskThresholds())
    comparison = fh.compare(base, ref)
    assert [c.label for c in comparison.changes] == [fh.NEW_CRITICAL, fh.STILL_CRITICAL, fh.LEFT_CRITICAL, fh.WENT_UP, fh.WENT_DOWN]
    assert (comparison.new_critical, comparison.still_critical, comparison.left_critical, comparison.other_changes) == (1, 1, 1, 2)
    assert comparison.abnormal_units == {"new", "left", "still", "up", "down"}


def test_a_unit_without_evidence_on_either_day_is_not_compared():
    a = fh.FleetDay("2026-12-06", RUN, None, (fh.position_of(_row("A", "b", 40), 1.0), fh.position_of(_row("B", "b", 40, status="no_evidence"), 1.0)), RiskThresholds())
    b = fh.FleetDay("2026-12-09", RUN, None, (fh.position_of(_row("A", "r", 5, status="no_evidence"), 1.0), fh.position_of(_row("B", "r", 40), 1.0)), RiskThresholds())
    comparison = fh.compare(a, b)
    assert comparison.changes == () and comparison.without_evidence == ("A", "B")
    html = fleet_mail.build_evolution("emin", comparison).html
    assert "2 equipos sin evidencia en alguna de las dos jornadas" in html


# ── the e-mails ───────────────────────────────────────────────────────────────────────────────────
def _day(day, run=RUN, y=HISTORY[0], **points):
    return fh.FleetDay(day, run, "2026-12-10T10:00:00+00:00", tuple(fh.position_of(_row(u, day, v), y.get(u)) for u, v in points.items()), RiskThresholds())


def _text(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_critical_mail_lists_every_critical_unit_sorted_and_counts_them():
    day = _day("2026-12-06", **{"CT-1": 31, "CT-2": 40, "CT-3": 31, "CT-4": 3})
    content = fleet_mail.build_critical("emin", day, "https://poc.tds.coddi.ai/alerts-dashboard/")
    assert content.subject == "Emin · Problemas críticos · 3 equipos en estado crítico"
    text = _text(content.html)
    assert "3 equipos en estado crítico" in text and "Jornada del 06-12-2026 · Evidencia al 10-12-2026 07:00" in text
    rows = re.findall(r"<td valign=\"top\"[^>]*>\s*<div style=\"font-weight:bold;white-space:nowrap;\">(CT-\d)</div>", content.html)
    assert rows == ["CT-2", "CT-3", "CT-1"]            # points descending, then Promedio histórico descending (7.0 before 4.0)
    assert 'href="https://poc.tds.coddi.ai/alerts-dashboard/"' in content.html
    assert 'mailto:tds@coddi.ai' in content.html and "Estado de la flota" in text and "Equipos críticos" in text
    assert "Zona verde (hasta 10)" in text and "Zona amarilla (hasta 29)" in text and "Zona roja (desde 29)" in text
    assert content.meta["critical"] == 3


def test_critical_table_breaks_ties_by_the_historical_average_descending():
    day = _day("2026-12-06", **{"CT-1": 31, "CT-3": 31})
    assert [p.unit for p in day.critical] == ["CT-3", "CT-1"]                  # 7.0 before 4.0
    assert fleet_mail.build_critical("emin", _day("2026-12-06", **{"CT-9": 50})).meta["critical"] == 1


def test_critical_singular_none_and_empty_states():
    one = fleet_mail.build_critical("emin", _day("2026-12-06", **{"CT-1": 31}))
    assert one.subject.endswith("1 equipo en estado crítico") and "<h1" in one.html
    none = fleet_mail.build_critical("emin", _day("2026-12-06", **{"CT-1": 5}))
    text = _text(none.html)
    assert none.subject == "Emin · Problemas críticos · Sin unidades críticas"
    assert "Sin unidades críticas" in text and "Ningún equipo alcanzó 29 Puntos de Riesgo en la jornada del 06-12-2026." in text
    assert "Sin unidades críticas." in text and "Posición en la Flota" in text and "Promedio histórico</td>" not in none.html


def test_the_chart_is_html_inside_the_mail_not_an_image_and_its_alt_text_names_the_critical_units():
    content = fleet_mail.build_critical("emin", _day("2026-12-06", **{"CT-1": 31, "CT-2": 40, "CT-3": 3}))
    html = content.html
    assert "<img" not in html and "data:image" not in html and "<svg" not in html and "position:absolute" not in html
    label = re.search(r'<div role="img" aria-label="([^"]+)"', html).group(1)
    assert label == ("Gráfico de dispersión de la flota. Equipos por zona: verde 1, amarilla 0, roja 2. "
                     "Equipos críticos: CT-2, CT-1.")
    chart_html = html[html.index('<div role="img"'):html.index("</table>", html.index('<div role="img"'))]
    assert "Puntaje del corte (Puntos de Riesgo)" in html and "Promedio histórico anterior" in html
    assert chart_html.count('background-color:#dc2626') == 2                    # the two critical units, red
    assert "border-left:1px dashed" in chart_html and "border-top:1px dashed" in chart_html
    assert len(chart_html) < 40_000                                             # the whole mail stays under Gmail's 102 KB clip
    assert "CT-2" in chart_html and "CT-1" in chart_html                         # names next to the dots


def test_scatter_labels_at_most_fifteen_and_critical_units_are_red_the_rest_grey(monkeypatch):
    seen = {}
    monkeypatch.setattr(chart_html, "render_scatter", lambda limits, **kw: seen.update(kw) or "")
    many = {f"U-{i:02d}": 30 + i for i in range(20)}
    day = fh.FleetDay("2026-12-06", RUN, None, tuple(fh.position_of(_row(u, "d", v), 5.0) for u, v in {**many, "G": 3}.items()), RiskThresholds())
    fleet_mail.critical_scatter(day)
    assert len(seen["filled"]) == 20 and sum(m.label is not None for m in seen["filled"]) == 15
    assert [m.label for m in seen["filled"]][:2] == ["U-19", "U-18"]            # the highest first
    assert {m.fill for m in seen["filled"]} == {"#dc2626"} and [m.fill for m in seen["grey"]] == [chart_html.GREY]


def test_evolution_mail_summary_table_and_scatter_elements(monkeypatch):
    base = _day("2026-12-06", **{"CT-1": 31, "CT-2": 33, "CT-3": 5, "CT-4": 12, "CT-5": 3, "CT-6": 3})
    ref = _day("2026-12-09", **{"CT-1": 38.5, "CT-2": 8, "CT-3": 35, "CT-4": 3, "CT-5": 3, "CT-6": 3})
    comparison = fh.compare(base, ref)
    seen = {}
    real = chart_html.render_scatter
    monkeypatch.setattr(chart_html, "render_scatter", lambda limits, **kw: seen.update(kw) or real(limits, **kw))
    content = fleet_mail.build_evolution("emin", comparison, "https://poc.tds.coddi.ai/alerts-dashboard/")
    text = _text(content.html)
    assert content.subject == "Emin · Evolución de equipos críticos · de 2 a 2"
    assert "De 2 a 2 equipos críticos" in text and "Comparación entre las jornadas del 06-12-2026 y del 09-12-2026" in text
    assert (comparison.still_critical, comparison.new_critical, comparison.left_critical, comparison.other_changes) == (1, 1, 1, 1)
    assert [c.unit for c in comparison.changes] == ["CT-3", "CT-1", "CT-2", "CT-4"]  # new, still, left, down
    assert "+7,5" in text and "−25,0" in text and "+30,0" in text and "−9,0" in text   # decimal comma, real minus
    assert "Nuevo crítico" in text and "Sigue crítico" in text and "Dejó de ser crítico" in text and "Bajó de nivel" in text
    assert "06-12 09-12" in text and "Equipos con cambios" in text
    assert len(seen["arrows"]) == len(seen["hollow"]) == 4 and len(seen["filled"]) == 4
    assert [m.label for m in seen["filled"] if m.label] and all(m.label in {"CT-1", "CT-2", "CT-3", "CT-4"} for m in seen["filled"] if m.label)
    assert [m.fill for m in seen["grey"]] == [chart_html.GREY] * 2                       # CT-5 and CT-6: not abnormal
    assert "Jornada anterior" in text and "Equipos sin cambio" in text and "Las flechas van de la posición del 06-12-2026 a la del 09-12-2026" in text


def test_a_unit_that_did_not_move_is_a_dot_only(monkeypatch):
    seen = {}
    monkeypatch.setattr(chart_html, "render_scatter", lambda limits, **kw: seen.update(kw) or "")
    comparison = fh.compare(_day("2026-12-06", **{"CT-1": 31}), _day("2026-12-09", **{"CT-1": 31}))
    fleet_mail.evolution_scatter(comparison)
    assert seen["arrows"] == [] and seen["hollow"] == [] and len(seen["filled"]) == 1


def test_evolution_with_no_abnormal_unit():
    comparison = fh.compare(_day("2026-12-06", **{"CT-1": 5, "CT-3": 5}), _day("2026-12-09", **{"CT-1": 6, "CT-3": 5}))
    content = fleet_mail.build_evolution("emin", comparison)
    text = _text(content.html)
    assert "Sin cambios en los equipos críticos" in text and "Ningún equipo cambió de nivel ni está en estado crítico." in text
    assert "Ningún equipo con cambios" in content.html and "href=" not in content.html.split("<!-- Footer -->")[0].split("<!-- Button -->")[-1]


def test_values_from_the_data_are_html_escaped():
    day = _day("2026-12-06", **{"<b>X</b>": 40})
    html = fleet_mail.build_critical("emin", day).html
    assert "<b>X</b>" not in html and "&lt;b&gt;X&lt;/b&gt;" in html
    comparison = fh.compare(_day("2026-12-06", **{"<i>Z</i>": 1}), _day("2026-12-09", **{"<i>Z</i>": 40}))
    assert "<i>Z</i>" not in fleet_mail.build_evolution("emin", comparison).html


def test_the_footer_and_layout_rules():
    html = fleet_mail.build_critical("emin", _day("2026-12-06", **{"CT-1": 31}), "https://poc.tds.coddi.ai/alerts-dashboard/").html
    assert "Se envía los lunes a las 16:30 (hora de Santiago)" in _text(html) and 'max-width:640px' in html
    assert "padding:15px 24px" in html and "#1d4ed8" in html and "line-height:20px" in html   # a 50 px high button
    assert "width:100%;max-width:600px" in html and "<script" not in html
    evolution = fleet_mail.build_evolution("emin", fh.compare(_day("2026-12-06", **{"CT-1": 1}), _day("2026-12-09", **{"CT-1": 40}))).html
    assert "Se envía los jueves a las 18:00 (hora de Santiago) y compara con la jornada del correo del lunes" in _text(evolution)


def test_without_the_weekly_package_the_mail_still_goes_with_no_vertical_axis(world):
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 31}))
    result = job.run_check("emin", job.KIND_CRITICAL, date(2026, 12, 7), send=world.send, data_root=world.root, historical=({}, None))
    assert result.status == "ok" and "No disponible" in world.sent[0][1]


def test_historical_averages_read_the_published_previous_average_only():
    from types import SimpleNamespace

    report = {"rows": [{"unit": "A", "comparison": {"previous_average": 4.5}}, {"unit": "B", "comparison": {"previous_average": None}},
                       {"unit": "C", "comparison": {}}]}
    select = lambda: SimpleNamespace(bundle=SimpleNamespace(beta_report=report, run=RUN))
    assert fh.historical_averages(select) == ({"A": 4.5}, RUN)
    def broken():
        raise FileNotFoundError
    assert fh.historical_averages(broken) == ({}, None)


def test_formatting_helpers():
    assert fh.format_points(7.5, signed=True) == "+7,5" and fh.format_points(-7.5, signed=True) == "−7,5"
    assert fh.format_points(0.04, signed=True) == "0,0" and fh.format_points(None) is None and fh.format_points(36) == "36,0"
    assert fh.format_instant("2026-12-09T23:49:08Z") == "09-12-2026 20:49" and fh.format_instant("nonsense") is None
    assert fh.format_day("2026-12-08") == "08-12-2026"


# ── scheduler and manual send ─────────────────────────────────────────────────────────────────────
def test_scheduler_starts_each_due_fleet_mail_once_per_slot():
    calls = []
    scheduler = MailingScheduler(fleet_runner=lambda *a: calls.append(a), runner=lambda *a: None, severity_runner=lambda *a: None)
    now = datetime(2026, 12, 7, 16, 31, tzinfo=SANTIAGO)
    assert scheduler.tick_fleet_history(now) == [("emin", job.KIND_CRITICAL, date(2026, 12, 7))]
    assert scheduler.tick_fleet_history(now + timedelta(minutes=1)) == []     # already started in this process
    for worker in list(scheduler._workers):
        worker.join(2)
    assert calls == [("emin", job.KIND_CRITICAL, date(2026, 12, 7))]


def test_manual_send_uses_the_same_rules_and_reports_why_it_stopped(world, monkeypatch):
    from src.mailing import service
    from src.mailing.errors import MailingError

    monkeypatch.setattr(service, "require_admin", lambda user: "admin")
    monkeypatch.setattr(job, "prepare", lambda *a, **k: (_ for _ in ()).throw(job.FleetMailStopped("Faltan los puntajes diarios de la jornada 06-12-2026")))
    with pytest.raises(MailingError) as stopped:
        service.build_fleet_preview(job.KIND_CRITICAL, "emin", {}, datetime(2026, 12, 7, 9, 0, tzinfo=SANTIAGO))
    assert "Faltan los puntajes diarios" in stopped.value.user_message
    with pytest.raises(MailingError):
        service.build_fleet_preview(job.KIND_CRITICAL, "capstone", {}, datetime(2026, 12, 7, 9, 0, tzinfo=SANTIAGO))  # not enabled


def test_manual_send_goes_to_the_validated_selection_and_leaves_the_scheduled_record_alone(world, monkeypatch):
    from src.mailing import service

    monkeypatch.setattr(service, "require_admin", lambda user: "admin")
    monkeypatch.setattr(service.delivery, "send_email", world.send)
    monkeypatch.setattr(job.fh, "historical_averages", lambda: HISTORY)
    monkeypatch.setattr(job.scores, "list_available_days", lambda root=None: ["2026-12-06"])
    _write(world.root, "2026-12-06", _rows("2026-12-06", **{"CT-1": 31}))
    monkeypatch.setattr(job, "_load", lambda day, hist, root: fh.load_day(day, hist, world.root))
    result = service.send_manual_fleet(job.KIND_CRITICAL, "emin", ["tds@coddi.ai"], {}, datetime(2026, 12, 7, 9, 0, tzinfo=SANTIAGO))
    assert result["ok"] and world.sent[0][2] == ["tds@coddi.ai"]  # the validated selection (the optional contact was not picked)
    assert store.read(job.KIND_CRITICAL, "emin", date(2026, 12, 7)) is None


def test_the_catalogs_have_every_fleet_mail_key_in_both_languages():
    es = json.loads(open("src/i18n/locales/es.json", encoding="utf-8").read())
    en = json.loads(open("src/i18n/locales/en.json", encoding="utf-8").read())
    keys = {k for k in es if k.startswith("fleet_mail.")}
    assert keys and keys == {k for k in en if k.startswith("fleet_mail.")}


def test_the_admin_page_selects_the_report_and_routes_it(monkeypatch):
    from dashboard.callbacks import mailing_callbacks as page

    assert page.toggle_report_kind("EMIN") == ({}, "alert_summary")
    assert page.toggle_report_kind("CAPSTONE") == ({"display": "none"}, "alert_summary") and page.toggle_report_kind(None)[0] == {"display": "none"}
    assert page.is_fleet_kind("fleet_critical") and page.is_fleet_kind("fleet_evolution") and not page.is_fleet_kind("alert_summary")
    calls = []
    monkeypatch.setattr(page, "build_fleet_preview", lambda kind, client, user: calls.append((kind, client)) or {"html": "<p>x</p>", "subject": "s"})
    opened, html, subject, feedback = page.open_preview(1, "EMIN", {}, "custom subject", None, None, {}, "fleet_evolution")
    assert opened and calls == [("fleet_evolution", "EMIN")] and subject == "s" and feedback is None
    from src.mailing.errors import MailingError
    def stopped(*args):
        raise MailingError("Faltan los puntajes diarios")
    monkeypatch.setattr(page, "build_fleet_preview", stopped)
    opened, _, _, feedback = page.open_preview(1, "EMIN", {}, None, None, None, {}, "fleet_critical")
    assert not opened and feedback["detail"] == "Faltan los puntajes diarios"      # the reason reaches the person who clicked
    sends = []
    monkeypatch.setattr(page, "send_manual_fleet", lambda kind, client, selected, user: sends.append(kind) or {"total": 1, "sent": 1, "recipients": [{"email": "a", "status": "sent"}]})
    result = page.send_now(True, "EMIN", {}, [], ["tds@coddi.ai"], [], "emin", None, None, None, {}, "fleet_critical")
    assert sends == ["fleet_critical"] and result["kind"] == "success"


def test_chart_cells_follow_the_same_zones_as_zone_of():
    limits = RiskThresholds()
    tone = {"low": "#dcfce7", "mid": "#fef3c7", "high": "#fee2e2"}
    grid = chart_html._Chart(limits, 40, 40)
    cases = {(10, 10): GREEN, (10.1, 5): YELLOW, (5, 10.1): YELLOW, (28.9, 28.9): YELLOW, (29, 0): RED, (0, 29): RED,
             (0, 0): GREEN, (3, 3): GREEN, (35, 35): RED, (12, 20): YELLOW}
    for (x, y), zone in cases.items():
        assert zone_of(x, y, limits) == zone
        background = grid.background(grid.row_of(y), grid.col_of(x))
        assert background == tone[{GREEN: "low", YELLOW: "mid", RED: "high"}[zone]], (x, y)


def test_chart_columns_have_the_limits_as_edges_and_stay_few():
    for limits, x_max in ((RiskThresholds(), 38), (RiskThresholds(), 56.25), (RiskThresholds(green_max=9, red_min=20), 30)):
        grid = chart_html._Chart(limits, x_max, 40)
        assert limits.green_max + 1 in grid.edges or limits.green_max in grid.edges
        assert limits.red_min in grid.edges and grid.edges[0] == 0 and grid.edges[-1] >= x_max
        assert grid.cols <= 32 and all(grid.width_of(c) in (1, 2, 3) for c in range(grid.cols))


def test_chart_places_every_marker_and_arrows_with_heads_and_hollow_starts():
    html = chart_html.render_scatter(
        RiskThresholds(), x_title="X", y_title="Y", alt="alt <b>", grey=[chart_html.Marker(5, 5)], hollow=[chart_html.Marker(6, 6)],
        arrows=[chart_html.Arrow(6, 6, 33, 6)], filled=[chart_html.Marker(33, 6, "#dc2626", "CT-9<i>")])
    html = str(html)
    assert html.count("border-radius") == 3 and "border:2px solid #334155" in html           # grey, ring and red dot
    assert "border-top:2px solid #334155" in html and "\u25BA" in html or "►" in html     # the arrow's line and its head
    assert "CT-9&lt;i&gt;" in html and "<i>" not in html and 'aria-label="alt &lt;b&gt;"' in html


def test_chart_with_no_markers_still_draws_the_zones():
    html = str(chart_html.render_scatter(RiskThresholds(), x_title="X", y_title="Y", alt="vacío"))
    assert "#dcfce7" in html and "#fef3c7" in html and "#fee2e2" in html and "border-radius" not in html

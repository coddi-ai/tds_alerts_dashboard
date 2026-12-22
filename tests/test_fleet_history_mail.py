"""The two weekly fleet-history e-mails of EMIN on the cumulative scale of the condition model: Problemas críticos
(Monday 16:30) and Evolución (Thursday 18:00), plus the Monday 08:00 availability probe."""

import json
import logging
import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from shared.risk_thresholds import GREEN, RED, YELLOW, RiskThresholds, zone_of
from src.data import emin_historical
from src.mailing import config, delivery, fleet_history as fh, fleet_history_job as job, fleet_history_store as store
from src.mailing import fleet_mail, fleet_scatter_html as chart_html
from src.mailing.scheduler import MailingScheduler

SANTIAGO = ZoneInfo("America/Santiago")
RUN50 = "20261214T0000-0300-" + "a" * 64      # cut Sunday 2026-12-13, ISO week 2026-W50
RUN51 = "20261217T0000-0300-" + "b" * 64      # cut Wednesday 2026-12-16, ISO week 2026-W51
MONDAY, THURSDAY = date(2026, 12, 14), date(2026, 12, 17)
PUBLISHED = "2026-12-17T21:19:57+00:00"
FRESHNESS = {"basis": "last_record_not_coverage", "old_after_days": 14, "sources": {
    "alerts": {"age_days": 3, "last_record": "2026-12-13", "old": False},
    "events": {"age_days": 0, "last_record": "2026-12-16", "old": False},
    "hourmeter": {"age_days": 0, "last_record": "2026-12-16", "old": False},
    "maintenance": {"age_days": 1, "last_record": "2026-12-15", "old": False},
    "oil": {"age_days": 16, "last_record": "2026-11-30", "old": True}}}


def _level_for(points):
    if points is None:
        return None
    return "clear" if points < 1 else "monitor" if points <= 10 else "alert" if points < 29 else "critical"


def _bundle(run, cut, units, *, week=None, complete=False, published=PUBLISHED, evidence="2026-12-10T10:00:00+00:00",
            bands=(10, 29), freshness=FRESHNESS, earlier=None, model=True, beta_error=None):
    """A weekly package as the loader hands it over. ``units``: unit -> (points, previous_average[, level]);
    ``earlier``: day -> unit -> (points, level), the entries of ``recent_cutoffs`` before the cut."""
    rows = []
    for unit, spec in units.items():
        points, previous, *level = spec
        level = level[0] if level else _level_for(points)
        entries = {day: values[unit] for day, values in (earlier or {}).items() if unit in values}
        entries[cut] = (points, level)
        rows.append({"unit": unit, "current": {"points": points, "level": level}, "previous_average": previous,
                     "historical_points": previous, "scale": "risk_points_cumulative",
                     "recent_cutoffs": [{"day": d, "points": p, "level": l} for d, (p, l) in sorted(entries.items())]})
    condition_model = {"rows": rows, "bands": {"green_max": bands[0], "red_min": bands[1]}, "source_freshness": freshness,
                       "scale": "risk_points_cumulative"}
    report = {"cutoff": {"cutoff": cut, "complete": complete, "week": week or "x"},
              "condition_model": condition_model if model else None, "_online": {"unconfigured": [], "evidence_as_of": evidence}}
    return SimpleNamespace(run=run, beta_report=None if beta_error else report, beta_error=beta_error,
                           pointer={"run": run, "published_at": published, "week_year_iso": week})


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A production-like process: state dir in tmp, S3 refresh and transport faked, packages served from a dict."""
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEPLOY_STATUS", "POC")
    monkeypatch.setattr(job.data_sync, "sync_before_send", lambda *a, **k: True)
    sent, packages, reads = [], {}, []

    def send(subject, html, recipients):
        sent.append((subject, html, list(recipients)))
        return delivery.DeliveryResult(True)

    def load(week, data_root=None):
        reads.append(week)
        if week not in packages:
            raise FileNotFoundError(week)
        item = packages[week]
        if isinstance(item, Exception):
            raise item
        return item

    def pointer(week, data_root=None):
        item = packages.get(week)
        return dict(item.pointer) if hasattr(item, "pointer") else None

    monkeypatch.setattr(emin_historical, "load_week_package", load)
    monkeypatch.setattr(emin_historical, "read_week_pointer", pointer)
    return SimpleNamespace(sent=sent, send=staticmethod(send), packages=packages, reads=reads, root=tmp_path / "data")


def _run(world, kind, send_date, **extra):
    return job.run_check("emin", kind, send_date, send=world.send, data_root=world.root, **extra)


def _text(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def _monday_world(world, units=None, **extra):
    world.packages["2026-W50"] = _bundle(RUN50, "2026-12-13", units or {"CT-1": (5, 4.0), "CT-3": (31, 7.0)}, week="2026-W50", **extra)


def _pos(unit, points, previous, level="auto", limits=RiskThresholds()):
    level = _level_for(points) if level == "auto" else level
    plot = points is not None and level is not None and previous is not None
    return fh.UnitPosition(unit, None if points is None else float(points), previous, level,
                           zone_of(points, previous, limits) if plot else None)


def _fleet_day(cut, units, run=RUN50, complete=False, freshness=FRESHNESS, limits=RiskThresholds()):
    return fh.FleetDay(cut, run, "2026-12-10T10:00:00+00:00", tuple(_pos(u, *spec, limits=limits) for u, spec in units.items()),
                       limits, published_at=PUBLISHED, complete=complete, source_freshness=freshness)


# ── schedule, footer hour and gate ────────────────────────────────────────────────────────────────
def test_schedule_values_are_guarded():
    assert config.FLEET_HISTORY_SCHEDULES == {"probe": {"weekday": "monday", "time": "08:00"},
                                              "critical": {"weekday": "monday", "time": "16:30"},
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


def test_the_footer_hour_comes_from_the_schedule_constant(monkeypatch):
    day = _fleet_day("2026-12-13", {"CT-1": (31, 4.0)})
    comparison = fh.compare(_fleet_day("2026-12-13", {"CT-1": (1, 4.0)}), _fleet_day("2026-12-16", {"CT-1": (40, 4.0)}))
    assert "Se envía los lunes a las 16:30 (hora de Santiago)" in _text(fleet_mail.build_critical("emin", day).html)
    assert "Se envía los jueves a las 18:00 (hora de Santiago) y compara con la jornada del correo del lunes" in _text(
        fleet_mail.build_evolution("emin", comparison).html)
    monkeypatch.setitem(config.FLEET_HISTORY_SCHEDULES, "critical", {"weekday": "monday", "time": "09:15"})
    monkeypatch.setitem(config.FLEET_HISTORY_SCHEDULES, "evolution", {"weekday": "thursday", "time": "19:45"})
    assert "los lunes a las 09:15 (hora de Santiago)" in _text(fleet_mail.build_critical("emin", day).html)
    assert "los jueves a las 19:45 (hora de Santiago)" in _text(fleet_mail.build_evolution("emin", comparison).html)
    assert job.due_checks(datetime(2026, 12, 7, 9, 15, tzinfo=SANTIAGO)) == [("emin", job.KIND_CRITICAL, date(2026, 12, 7))]


def test_the_expected_cut_is_the_day_before_and_its_iso_week_is_read(world):
    assert job.expected_cut(MONDAY) == "2026-12-13" and job.week_of("2026-12-13") == "2026-W50"
    assert job.week_of("2026-12-16") == "2026-W51" and job.week_of("2027-01-03") == "2026-W53"      # an ISO year boundary
    _monday_world(world)
    result = _run(world, job.KIND_CRITICAL, MONDAY)
    assert result.status == "ok" and result.reference_day == "2026-12-13" and world.reads == ["2026-W50"]
    subject, html, recipients = world.sent[0]
    assert subject == "EMIN · Problemas críticos · 1 equipo en estado crítico"
    assert recipients == ["tds@coddi.ai", "warren@coddi.ai"]  # the weekly summary's recipients (technical only)


def test_the_package_is_read_again_at_every_call(world):
    _monday_world(world)
    assert job.resolve_reference(MONDAY) and job.resolve_reference(MONDAY)
    assert world.reads == ["2026-W50", "2026-W50"]


@pytest.mark.parametrize("cut, relation", [("2026-12-13", "equal"), ("2026-12-12", "earlier"), ("2026-12-14", "later")])
def test_gate_sends_only_when_the_cut_equals_the_day_before(world, caplog, cut, relation):
    world.packages["2026-W50"] = _bundle(RUN50, cut, {"CT-1": (31, 4.0)}, week="2026-W50")
    with caplog.at_level(logging.ERROR):
        result = _run(world, job.KIND_CRITICAL, MONDAY)
    if relation == "equal":
        assert result.status == "ok" and len(world.sent) == 1
        return
    assert result.status == "gated" and world.sent == []
    assert "13-12-2026" in result.detail and fh.format_day(cut) in result.detail and RUN50 in result.detail
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any(f"expected_day=2026-12-13 cut_found={cut} run={RUN50}" in m for m in errors)
    assert store.read(job.KIND_CRITICAL, "emin", MONDAY)["status"] == "gated"
    assert _run(world, job.KIND_CRITICAL, MONDAY).status == "skipped"                          # no retry


@pytest.mark.parametrize("kind", ["missing", "invalid", "no_model", "no_beta"])
def test_gate_stops_when_the_package_or_its_model_is_not_usable(world, caplog, kind):
    if kind == "invalid":
        world.packages["2026-W50"] = emin_historical.InvalidHistoricalBundle("provenance.run_id esperado 'a', encontrado 'b'")
    elif kind == "no_model":
        world.packages["2026-W50"] = _bundle(RUN50, "2026-12-13", {"CT-1": (31, 4.0)}, week="2026-W50", model=False)
    elif kind == "no_beta":
        world.packages["2026-W50"] = _bundle(RUN50, "2026-12-13", {}, week="2026-W50", beta_error="El informe Beta no es válido")
    with caplog.at_level(logging.ERROR):
        result = _run(world, job.KIND_CRITICAL, MONDAY)
    assert result.status == "gated" and world.sent == [] and "13-12-2026" in result.detail
    assert any("GATED" in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)


def test_a_failed_send_is_not_retried_and_a_slot_never_sends_twice(world):
    _monday_world(world)
    assert _run(world, job.KIND_CRITICAL, MONDAY).status == "ok"
    assert _run(world, job.KIND_CRITICAL, MONDAY).status == "skipped"   # a second worker / a restart
    assert len(world.sent) == 1
    failing = lambda *a: delivery.DeliveryResult(False, "rechazado")
    world.packages["2026-W51"] = _bundle(RUN51, "2026-12-20", {"CT-1": (31, 4.0)}, week="2026-W51")
    first = job.run_check("emin", job.KIND_CRITICAL, date(2026, 12, 21), send=failing, data_root=world.root)
    assert first.status == "failed" and first.detail == "rechazado"
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 21)).status == "skipped"
    assert len(world.sent) == 1


def test_a_transport_that_raises_ends_failed_without_crashing(world):
    _monday_world(world)
    def boom(*args):
        raise RuntimeError("secret ARN")
    result = job.run_check("emin", job.KIND_CRITICAL, MONDAY, send=boom, data_root=world.root)
    assert result.status == "failed" and "ARN" not in result.detail


def test_a_send_with_outcome_unknown_is_recorded_unknown_and_never_resent(world):
    """Spec 1, change 3: the transport did not answer in time; the mail may have gone out."""
    _monday_world(world)
    unknown = lambda *a: delivery.unknown_result()
    result = job.run_check("emin", job.KIND_CRITICAL, MONDAY, send=unknown, data_root=world.root)
    assert result.status == "unknown"
    assert store.read(job.KIND_CRITICAL, "emin", MONDAY)["status"] == "unknown"
    assert _run(world, job.KIND_CRITICAL, MONDAY).status == "skipped" and world.sent == []


def test_client_switch_and_production_only(world, monkeypatch):
    _monday_world(world)
    assert job.run_check("capstone", job.KIND_CRITICAL, MONDAY, send=world.send, data_root=world.root).status == "skipped"
    monkeypatch.setenv("DEPLOY_STATUS", "dev")
    assert _run(world, job.KIND_CRITICAL, MONDAY).status == "skipped"
    assert _run(world, job.KIND_PROBE, MONDAY).status == "skipped"
    assert world.sent == [] and store.read(job.KIND_CRITICAL, "emin", MONDAY) is None
    assert store.read(job.KIND_PROBE, "emin", MONDAY) is None
    monkeypatch.setattr(config, "FLEET_HISTORY_CLIENTS", frozenset({"emin", "capstone"}))
    assert config.fleet_history_enabled("CAPSTONE") and job.due_checks(datetime(2026, 12, 7, 16, 30, tzinfo=SANTIAGO))[0][0] == "capstone"


def test_neither_mail_reads_the_daily_objects():
    from pathlib import Path
    for name in ("fleet_history.py", "fleet_history_job.py", "fleet_history_store.py", "fleet_mail.py"):
        assert "emin_daily_scores" not in (Path("src/mailing") / name).read_text(encoding="utf-8"), name


# ── the record ────────────────────────────────────────────────────────────────────────────────────
def test_the_send_record_keeps_the_package_dates_the_freshness_and_a_snapshot(world):
    _monday_world(world, units={"CT-1": (5, 4.0), "CT-3": (31, 7.0), "CT-8": (None, 2.0), "CT-9": (12, None)})
    assert _run(world, job.KIND_CRITICAL, MONDAY).status == "ok"
    record = store.read(job.KIND_CRITICAL, "emin", MONDAY)
    assert record["reference_day"] == "2026-12-13" and record["run"] == RUN50 and record["published_at"] == PUBLISHED
    assert record["evidence_as_of"] == "2026-12-10T10:00:00+00:00" and record["source_freshness"] == FRESHNESS
    assert record["critical"] == 1 and record["without_evidence"] == 1 and record["sent_at"]
    snapshot = record["snapshot"]
    assert snapshot["version"] == 2 and snapshot["cut"] == "2026-12-13" and snapshot["run"] == RUN50
    assert snapshot["published_at"] == PUBLISHED and snapshot["evidence_as_of"] == record["evidence_as_of"]
    assert snapshot["source_freshness"] == FRESHNESS and (snapshot["green_max"], snapshot["red_min"]) == (10, 29)
    assert snapshot["units"]["CT-3"] == {"points": 31.0, "level": "critical", "previous_average": 7.0}
    assert snapshot["units"]["CT-8"] == {"points": None, "level": None, "previous_average": 2.0}
    assert snapshot["units"]["CT-9"] == {"points": 12.0, "level": "alert", "previous_average": None}
    assert len(json.dumps(snapshot)) < 6000


def test_no_snapshot_for_a_mail_that_did_not_go_out_nor_for_the_thursday_mail(world):
    assert _run(world, job.KIND_CRITICAL, date(2026, 12, 7)).status == "gated"           # nothing published
    assert "snapshot" not in store.read(job.KIND_CRITICAL, "emin", date(2026, 12, 7))
    assert _monday_and_thursday(world).status == "ok"
    assert "snapshot" not in store.read(job.KIND_EVOLUTION, "emin", THURSDAY)


# ── Thursday baseline ─────────────────────────────────────────────────────────────────────────────
def _thursday_world(world, units=None, earlier=None, **extra):
    world.packages["2026-W51"] = _bundle(
        RUN51, "2026-12-16", units or {"CT-1": (40, 4.5), "CT-3": (12, 6.0)}, week="2026-W51",
        earlier=earlier if earlier is not None else {"2026-12-13": {"CT-1": (5, "monitor"), "CT-3": (31, "critical")}}, **extra)


def _monday_and_thursday(world, thursday_units=None, earlier=None, monday_units=None):
    _monday_world(world, monday_units)
    assert _run(world, job.KIND_CRITICAL, MONDAY).status == "ok"
    _thursday_world(world, thursday_units, earlier)
    return _run(world, job.KIND_EVOLUTION, THURSDAY)


def _snapshot(units, cut="2026-12-13"):
    return {"version": 2, "cut": cut, "run": RUN50, "published_at": None, "evidence_as_of": None, "source_freshness": FRESHNESS,
            "green_max": 10, "red_min": 29,
            "units": {u: {"points": p, "level": _level_for(p), "previous_average": y} for u, p, y in units}}


def test_thursday_uses_the_snapshot_of_what_the_monday_mail_showed(world):
    result = _monday_and_thursday(world)
    assert result.status == "ok" and (result.baseline_day, result.reference_day) == ("2026-12-13", "2026-12-16")
    record = store.read(job.KIND_EVOLUTION, "emin", THURSDAY)
    assert record["baseline_source"] == "snapshot" and record["baseline_drift"] == 0 and record["baseline_run"] == RUN50
    assert record["run"] == RUN51 and record["published_at"] == PUBLISHED and record["source_freshness"] == FRESHNESS
    text = _text(world.sent[-1][1])
    assert "Nuevo crítico" in text and "Dejó de ser crítico" in text and "+35,0" in text and "−19,0" in text
    assert world.reads[-1] == "2026-W51"          # the Monday package is not read again: the snapshot is the baseline


def test_thursday_arrows_start_at_the_monday_average(world, monkeypatch):
    seen = {}
    real = chart_html.render_scatter
    monkeypatch.setattr(chart_html, "render_scatter", lambda limits, **kw: seen.update(kw) or real(limits, **kw))
    assert _monday_and_thursday(world).status == "ok"
    assert {(a.x0, a.y0) for a in seen["arrows"]} == {(5.0, 4.0), (31.0, 7.0)}
    assert {(a.x1, a.y1) for a in seen["arrows"]} == {(40.0, 4.5), (12.0, 6.0)}


def test_baseline_drift_is_logged_and_never_stops_the_send(world, caplog):
    earlier = {"2026-12-13": {"CT-1": (5, "monitor"), "CT-3": (30, "critical")}}       # CT-3 was republished: 31 -> 30
    with caplog.at_level(logging.WARNING):
        result = _monday_and_thursday(world, earlier=earlier)
    assert result.status == "ok" and store.read(job.KIND_EVOLUTION, "emin", THURSDAY)["baseline_drift"] == 1
    assert any("baseline_drift=1" in r.getMessage() for r in caplog.records)


def test_baseline_drift_compares_points_and_level_and_a_missing_entry_differs():
    kept = fh.day_from_snapshot(_snapshot([("CT-1", 5, 4.0), ("CT-3", 31, 7.0)]), "2026-12-13")
    units = {"CT-1": (40, 4.5), "CT-3": (12, 6.0)}
    same = {"2026-12-13": {"CT-1": (5, "monitor"), "CT-3": (31, "critical")}}
    level = {"2026-12-13": {"CT-1": (5, "alert"), "CT-3": (31, "critical")}}
    assert fh.baseline_drift(kept, fh.day_from_package(_bundle(RUN51, "2026-12-16", units, earlier=same))) == 0
    assert fh.baseline_drift(kept, fh.day_from_package(_bundle(RUN51, "2026-12-16", units, earlier=level))) == 1
    assert fh.baseline_drift(kept, fh.day_from_package(_bundle(RUN51, "2026-12-16", {"CT-1": (40, 4.5)}))) == 2


def test_without_a_monday_record_the_baseline_is_the_day_before_that_monday_from_recent_cutoffs(world, monkeypatch):
    seen = {}
    real = chart_html.render_scatter
    monkeypatch.setattr(chart_html, "render_scatter", lambda limits, **kw: seen.update(kw) or real(limits, **kw))
    _thursday_world(world)
    result = _run(world, job.KIND_EVOLUTION, THURSDAY)
    assert result.status == "ok" and result.baseline_day == "2026-12-13"
    record = store.read(job.KIND_EVOLUTION, "emin", THURSDAY)
    assert record["baseline_source"] == "recent_cutoffs (day before Monday)" and "baseline_drift" not in record
    text = _text(world.sent[0][1])
    assert "Posición anterior no disponible" in text
    assert seen["arrows"] == [] and seen["hollow"] == [] and len(seen["filled"]) == 2        # reference dots only
    assert "Jornada anterior" not in text and "Movimiento entre las dos jornadas" not in text
    assert "Nuevo crítico" in text                                                           # the table still compares the levels


def test_a_monday_mail_that_did_not_go_out_is_not_a_record(world):
    assert store.claim(job.KIND_CRITICAL, "emin", MONDAY)
    store.finish(job.KIND_CRITICAL, "emin", MONDAY, "failed", reference_day="2026-12-13")
    _thursday_world(world)
    assert _run(world, job.KIND_EVOLUTION, THURSDAY).status == "ok"
    assert store.read(job.KIND_EVOLUTION, "emin", THURSDAY)["baseline_source"] == "recent_cutoffs (day before Monday)"


def test_a_monday_record_without_a_usable_snapshot_reads_recent_cutoffs_for_its_day(world, caplog):
    assert store.claim(job.KIND_CRITICAL, "emin", MONDAY)
    store.finish(job.KIND_CRITICAL, "emin", MONDAY, "ok", reference_day="2026-12-13", snapshot={"version": 1, "day": "2026-12-13"})
    _thursday_world(world)
    with caplog.at_level(logging.WARNING):
        assert _run(world, job.KIND_EVOLUTION, THURSDAY).status == "ok"
    assert store.read(job.KIND_EVOLUTION, "emin", THURSDAY)["baseline_source"] == "recent_cutoffs (Monday record)"
    assert any("no usable snapshot" in r.getMessage() for r in caplog.records)


def test_fallback_without_an_entry_for_the_baseline_day_sends_nothing(world):
    _thursday_world(world, earlier={})                       # recent_cutoffs has only the cut itself
    result = _run(world, job.KIND_EVOLUTION, THURSDAY)
    assert result.status == "gated" and "No hay jornada de comparación" in result.detail and world.sent == []


def test_fallback_with_only_null_entries_sends_nothing(world):
    _thursday_world(world, earlier={"2026-12-13": {"CT-1": (None, None), "CT-3": (None, None)}})
    assert _run(world, job.KIND_EVOLUTION, THURSDAY).status == "gated" and world.sent == []


def test_the_reference_day_must_be_later_than_the_baseline(world):
    assert store.claim(job.KIND_CRITICAL, "emin", MONDAY)
    store.finish(job.KIND_CRITICAL, "emin", MONDAY, "ok", reference_day="2026-12-16", snapshot=_snapshot([("CT-1", 5, 4.0)], "2026-12-16"))
    _thursday_world(world)
    result = _run(world, job.KIND_EVOLUTION, THURSDAY)
    assert result.status == "gated" and "no es posterior" in result.detail and world.sent == []


def test_evolution_gate_uses_the_wednesday_cut(world):
    world.packages["2026-W51"] = _bundle(RUN51, "2026-12-15", {"CT-1": (40, 4.5)}, week="2026-W51",
                                         earlier={"2026-12-13": {"CT-1": (5, "monitor")}})
    result = _run(world, job.KIND_EVOLUTION, THURSDAY)
    assert result.status == "gated" and "16-12-2026" in result.detail and "15-12-2026" in result.detail


# ── the Monday availability probe ─────────────────────────────────────────────────────────────────
def test_the_probe_is_due_on_mondays_at_0800_only():
    at = lambda d, h, m: datetime(2026, 12, d, h, m, tzinfo=SANTIAGO)
    assert job.due_checks(at(14, 8, 0)) == [("emin", job.KIND_PROBE, date(2026, 12, 14))]
    assert job.due_checks(at(14, 8, 14)) == [("emin", job.KIND_PROBE, date(2026, 12, 14))]
    assert job.due_checks(at(15, 8, 0)) == [] and job.due_checks(at(17, 8, 0)) == [] and job.due_checks(at(14, 7, 59)) == []


def test_the_probe_records_whether_the_run_with_the_expected_cut_is_published(world):
    _monday_world(world)
    result = _run(world, job.KIND_PROBE, MONDAY)
    assert result.status == "ok" and world.sent == []
    record = store.read(job.KIND_PROBE, "emin", MONDAY)
    assert {k: record[k] for k in ("date", "expected_cut", "run", "cut_found", "published_at", "available")} == {
        "date": "2026-12-14", "expected_cut": "2026-12-13", "run": RUN50, "cut_found": "2026-12-13",
        "published_at": PUBLISHED, "available": True}
    assert _run(world, job.KIND_PROBE, MONDAY).status == "skipped"         # one worker per slot


@pytest.mark.parametrize("packages, found", [("none", None), ("earlier", "2026-12-12"), ("later", "2026-12-14")])
def test_the_probe_reports_a_run_that_is_missing_or_has_another_cut(world, caplog, packages, found):
    if packages != "none":
        world.packages["2026-W50"] = _bundle(RUN50, found, {"CT-1": (5, 4.0)}, week="2026-W50")
    with caplog.at_level(logging.WARNING):
        assert _run(world, job.KIND_PROBE, MONDAY).status == "ok"
    record = store.read(job.KIND_PROBE, "emin", MONDAY)
    assert record["available"] is False and record["cut_found"] == found and record["expected_cut"] == "2026-12-13"
    assert record["run"] == (None if packages == "none" else RUN50) and "run" in record and "published_at" in record
    assert any("available=False" in r.getMessage() for r in caplog.records) and world.sent == []


def test_the_probe_reads_the_pointer_published_at_not_the_clock(world):
    world.packages["2026-W50"] = _bundle(RUN50, "2026-12-13", {"CT-1": (5, 4.0)}, week="2026-W50", published="2026-12-14T11:02:03+00:00")
    _run(world, job.KIND_PROBE, MONDAY)
    assert store.read(job.KIND_PROBE, "emin", MONDAY)["published_at"] == "2026-12-14T11:02:03+00:00"


def test_the_probe_says_unavailable_when_the_package_cannot_be_read(world):
    world.packages["2026-W50"] = SimpleNamespace(pointer={"run": RUN50, "published_at": PUBLISHED})
    world.packages["2026-W50"].beta_report = None
    world.packages["2026-W50"].beta_error = "roto"
    _run(world, job.KIND_PROBE, MONDAY)
    record = store.read(job.KIND_PROBE, "emin", MONDAY)
    assert record["available"] is False and record["cut_found"] is None and record["run"] == RUN50


# ── what counts as critical, zones, labels ────────────────────────────────────────────────────────
def test_the_level_is_read_from_the_package_and_never_reclassified():
    rows = [{"unit": "A", "current": {"points": 28.9, "level": "critical"}, "previous_average": 1.0},
            {"unit": "B", "current": {"points": 40, "level": "monitor"}, "previous_average": 1.0},
            {"unit": "C", "current": {"points": 5, "level": "bogus"}, "previous_average": 1.0}]
    day = fh.day_from_package(SimpleNamespace(run=RUN50, pointer={}, beta_error=None, beta_report={
        "cutoff": {"cutoff": "2026-12-13", "complete": True}, "_online": {},
        "condition_model": {"rows": rows, "bands": {"green_max": 10, "red_min": 29}}}))
    assert [(p.unit, p.level) for p in day.positions] == [("A", "critical"), ("B", "monitor"), ("C", None)]
    assert [p.unit for p in day.critical] == ["A"] and [p.unit for p in day.without_evidence] == ["C"]


def test_zone_boundary_points_follow_the_published_bands():
    cases = {(10, 10): GREEN, (10.1, 5): YELLOW, (28.9, 28.9): YELLOW, (29, 0): RED, (0, 29): RED}
    rows = {f"U{i}": (x, y) for i, (x, y) in enumerate(cases)}
    day = fh.day_from_package(_bundle(RUN50, "2026-12-13", rows))
    assert [p.zone for p in day.positions] == list(cases.values())
    assert day.zone_counts() == {GREEN: 1, YELLOW: 2, RED: 2} and day.thresholds == RiskThresholds(10, 29)
    narrow = fh.day_from_package(_bundle(RUN50, "2026-12-13", {"A": (9.5, 9.5), "B": (20, 1)}, bands=(9, 20)))
    assert narrow.thresholds == RiskThresholds(9, 20) and [p.zone for p in narrow.positions] == [YELLOW, RED]
    text = _text(fleet_mail.build_critical("emin", narrow).html)
    assert "Zona verde (hasta 9)" in text and "Zona amarilla (hasta 20)" in text and "Zona roja (desde 20)" in text


def test_a_null_level_or_points_is_sin_evidencia_counted_never_plotted_or_listed():
    day = _fleet_day("2026-12-13", {"A": (40, 4.0), "B": (7, 4.0, None), "C": (None, 3.0), "D": (3, 4.0)})
    assert [p.unit for p in day.without_evidence] == ["B", "C"] and [p.unit for p in day.plottable] == ["A", "D"]
    assert [p.unit for p in day.critical] == ["A"] and fh.level_counts(day) == {"critical": 1, "alert": 0, "monitor": 1, "clear": 0}
    html = fleet_mail.build_critical("emin", day).html
    assert "2 equipos sin evidencia en esa jornada" in _text(html)
    assert ">B<" not in html and ">C<" not in html


def test_a_unit_with_a_level_but_no_average_shows_no_disponible_and_is_not_plotted():
    day = _fleet_day("2026-12-13", {"A": (40, None), "B": (3, 2.0)})
    assert day.plottable[0].unit == "B" and day.critical[0].unit == "A" and day.critical[0].zone is None
    html = fleet_mail.build_critical("emin", day).html
    assert "No disponible" in html and "1 equipo sin promedio histórico no se grafica" in _text(html)


def test_the_published_bands_set_the_critical_intro():
    day = fh.day_from_package(_bundle(RUN50, "2026-12-13", {"CT-1": (25, 1.0, "critical")}, bands=(10, 20)))
    assert [p.unit for p in day.critical] == ["CT-1"]
    assert "Estos equipos tienen 20 o más Puntos de Riesgo" in _text(fleet_mail.build_critical("emin", day).html)


def test_red_by_the_average_only_is_plotted_there_but_not_critical():
    day = _fleet_day("2026-12-13", {"CT-2": (3, 40.0)})
    assert day.critical == [] and day.zone_counts() == {GREEN: 0, YELLOW: 0, RED: 1}


def test_change_label_precedence_and_abnormal_set():
    pos = lambda unit, points: _pos(unit, points, 1.0)
    cases = {"new": (5, 30, fh.NEW_CRITICAL), "left": (30, 5, fh.LEFT_CRITICAL), "still": (30, 40, fh.STILL_CRITICAL),
             "up": (0, 15, fh.WENT_UP), "down": (15, 3, fh.WENT_DOWN), "same": (15, 20, None), "same2": (0, 0, None)}
    for name, (before, after, label) in cases.items():
        assert fh.change_label(pos(name, before), pos(name, after)) == label, name
    base = _fleet_day("2026-12-13", {n: (c[0], 1.0) for n, c in cases.items()})
    ref = _fleet_day("2026-12-16", {n: (c[1], 1.0) for n, c in cases.items()}, run=RUN51)
    comparison = fh.compare(base, ref)
    assert [c.label for c in comparison.changes] == [fh.NEW_CRITICAL, fh.STILL_CRITICAL, fh.LEFT_CRITICAL, fh.WENT_UP, fh.WENT_DOWN]
    assert (comparison.new_critical, comparison.still_critical, comparison.left_critical, comparison.other_changes) == (1, 1, 1, 2)
    assert comparison.abnormal_units == {"new", "left", "still", "up", "down"} and comparison.previous_position_available


def test_a_unit_without_evidence_on_either_day_is_not_compared():
    a = _fleet_day("2026-12-13", {"A": (40, 1.0), "B": (None, 1.0)})
    b = _fleet_day("2026-12-16", {"A": (None, 1.0), "B": (40, 1.0)}, run=RUN51)
    comparison = fh.compare(a, b)
    assert comparison.changes == () and comparison.without_evidence == ("A", "B")
    assert "2 equipos sin evidencia en alguna de las dos jornadas" in _text(fleet_mail.build_evolution("emin", comparison).html)


# ── the e-mails ───────────────────────────────────────────────────────────────────────────────────
def test_critical_mail_lists_every_critical_unit_sorted_with_the_four_columns_and_no_evidence_flags():
    day = _fleet_day("2026-12-13", {"CT-1": (31, 4.0), "CT-2": (40, 40.0), "CT-3": (31, 7.0), "CT-4": (3, 3.0)})
    content = fleet_mail.build_critical("emin", day, "https://poc.tds.coddi.ai/alerts-dashboard/")
    assert content.subject == "EMIN · Problemas críticos · 3 equipos en estado crítico"
    text = _text(content.html)
    assert "3 equipos en estado crítico" in text and "Jornada del 13-12-2026 · Evidencia al 10-12-2026 07:00" in text
    rows = re.findall(r"<td valign=\"top\"[^>]*>\s*<div style=\"font-weight:bold;white-space:nowrap;\">(CT-\d)</div>", content.html)
    assert rows == ["CT-2", "CT-3", "CT-1"]            # points descending, then Promedio histórico descending (7.0 before 4.0)
    heads = re.findall(r'font-size:12px;line-height:16px;font-weight:bold;color:#475569;">([^<]+)</td>', content.html)
    assert heads == ["Equipo", "Nivel", "Puntos de Riesgo", "Promedio histórico anterior"]
    assert "Observada" not in content.html and "Estimada" not in content.html and "Evidencia</td>" not in content.html
    assert 'href="https://poc.tds.coddi.ai/alerts-dashboard/"' in content.html and 'mailto:tds@coddi.ai' in content.html
    assert "Zona verde (hasta 10)" in text and "Zona amarilla (hasta 29)" in text and "Zona roja (desde 29)" in text
    assert content.meta["critical"] == 3 and content.meta["published_at"] == PUBLISHED


def test_the_freshness_line_and_the_partial_week_chip():
    html = fleet_mail.build_critical("emin", _fleet_day("2026-12-13", {"CT-1": (31, 4.0)}, complete=False)).html
    text = _text(html)
    # Spec 3, change 3.6: a box titled "Vigencia de las fuentes" with "{Fuente} al {dd-mm-aaaa}" items.
    assert ("Vigencia de las fuentes Alertas al 13-12-2026 · Mantención al 15-12-2026 · Eventos al 16-12-2026 · "
            "Horómetro al 16-12-2026 · Aceite al 30-11-2026 · antigua") in text
    assert "Jornada del 13-12-2026 · Evidencia al 10-12-2026 07:00 Semana parcial" in text
    complete = _text(fleet_mail.build_critical("emin", _fleet_day("2026-12-13", {"CT-1": (31, 4.0)}, complete=True)).html)
    assert "Semana parcial" not in complete and "Vigencia de las fuentes" in complete
    unknown = fleet_mail.build_critical("emin", _fleet_day("2026-12-13", {"CT-1": (31, 4.0)}, freshness=None, complete=None)).html
    assert "Vigencia de las fuentes" not in unknown and "Semana parcial" not in unknown
    both = fleet_mail.build_evolution("emin", fh.compare(_fleet_day("2026-12-13", {"CT-1": (1, 4.0)}),
                                                         _fleet_day("2026-12-16", {"CT-1": (40, 4.0)}, complete=False)))
    assert "Semana parcial" in both.html and "Aceite al 30-11-2026 · antigua" in _text(both.html)


def test_critical_table_breaks_ties_by_the_historical_average_descending():
    day = _fleet_day("2026-12-13", {"CT-1": (31, 4.0), "CT-3": (31, 7.0)})
    assert [p.unit for p in day.critical] == ["CT-3", "CT-1"]


def test_critical_singular_none_and_empty_states():
    one = fleet_mail.build_critical("emin", _fleet_day("2026-12-13", {"CT-1": (31, 4.0)}))
    assert one.subject.endswith("1 equipo en estado crítico") and "<h1" in one.html
    none = fleet_mail.build_critical("emin", _fleet_day("2026-12-13", {"CT-1": (5, 4.0)}))
    text = _text(none.html)
    assert none.subject == "EMIN · Problemas críticos · Sin unidades críticas"
    assert "Ningún equipo alcanzó 29 Puntos de Riesgo en la jornada del 13-12-2026." in text
    assert "Sin unidades críticas." in text and "Posición en la Flota" in text


def test_the_chart_is_html_inside_the_mail_not_an_image_and_its_alt_text_names_the_critical_units():
    content = fleet_mail.build_critical("emin", _fleet_day("2026-12-13", {"CT-1": (31, 4.0), "CT-2": (40, 40.0), "CT-3": (3, 2.0)}))
    html = content.html
    assert "<img" not in html and "data:image" not in html and "<svg" not in html and "position:absolute" not in html
    label = re.search(r'<div role="img" aria-label="([^"]+)"', html).group(1)
    assert label == ("Gráfico de dispersión de la flota. Equipos por zona: verde 1, amarilla 0, roja 2. "
                     "Equipos críticos: CT-2, CT-1.") and "stimada" not in label
    chart = html[html.index('<div role="img"'):html.index("</table>", html.index('<div role="img"'))]
    assert "Puntos de Riesgo (puntaje del corte)" in html and "Promedio histórico anterior" in html
    assert chart.count('background-color:#dc2626') == 2 and "border-left:1px dashed" in chart and "border-top:1px dashed" in chart
    assert len(chart) < 40_000 and "CT-2" in chart and "CT-1" in chart


def test_scatter_labels_at_most_fifteen_and_critical_units_are_red_the_rest_grey(monkeypatch):
    seen = {}
    monkeypatch.setattr(chart_html, "render_scatter", lambda limits, **kw: seen.update(kw) or "")
    many = {f"U-{i:02d}": (30 + i, 5.0) for i in range(20)}
    fleet_mail.critical_scatter(_fleet_day("2026-12-13", {**many, "G": (3, 5.0)}))
    assert len(seen["filled"]) == 20 and sum(m.label is not None for m in seen["filled"]) == 15
    assert [m.label for m in seen["filled"]][:2] == ["U-19", "U-18"]            # the highest first
    assert {m.fill for m in seen["filled"]} == {"#dc2626"} and [m.fill for m in seen["grey"]] == [chart_html.GREY]


def test_evolution_mail_summary_table_and_scatter_elements(monkeypatch):
    base = _fleet_day("2026-12-13", {"CT-1": (31, 4.0), "CT-2": (33, 4.0), "CT-3": (5, 4.0), "CT-4": (12, 4.0), "CT-5": (3, 4.0), "CT-6": (3, 4.0)})
    ref = _fleet_day("2026-12-16", {"CT-1": (38.5, 4.5), "CT-2": (8, 4.0), "CT-3": (35, 4.0), "CT-4": (3, 4.0), "CT-5": (3, 4.0), "CT-6": (3, 4.0)}, run=RUN51)
    comparison = fh.compare(base, ref)
    seen = {}
    real = chart_html.render_scatter
    monkeypatch.setattr(chart_html, "render_scatter", lambda limits, **kw: seen.update(kw) or real(limits, **kw))
    content = fleet_mail.build_evolution("emin", comparison, "https://poc.tds.coddi.ai/alerts-dashboard/")
    text = _text(content.html)
    assert content.subject == "EMIN · Evolución de equipos críticos · de 2 a 2"
    assert "De 2 a 2 equipos críticos" in text and "Comparación entre las jornadas del 13-12-2026 y del 16-12-2026" in text
    assert (comparison.still_critical, comparison.new_critical, comparison.left_critical, comparison.other_changes) == (1, 1, 1, 1)
    assert [c.unit for c in comparison.changes] == ["CT-3", "CT-1", "CT-2", "CT-4"]  # new, still, left, down
    assert "+7,5" in text and "−25,0" in text and "+30,0" in text and "−9,0" in text   # decimal comma, real minus
    assert "Nuevo crítico" in text and "Sigue crítico" in text and "Dejó de ser crítico" in text and "Bajó de nivel" in text
    assert "13-12 16-12" in text and "Equipos con cambios" in text and "Posición anterior no disponible" not in text
    assert len(seen["arrows"]) == len(seen["hollow"]) == 4 and len(seen["filled"]) == 4
    assert [m.fill for m in seen["grey"]] == [chart_html.GREY] * 2                       # CT-5 and CT-6: not abnormal
    assert "Jornada anterior" in text and "Las flechas van de la posición del 13-12-2026 a la del 16-12-2026" in text


def test_a_unit_that_did_not_move_is_a_dot_only(monkeypatch):
    seen = {}
    monkeypatch.setattr(chart_html, "render_scatter", lambda limits, **kw: seen.update(kw) or "")
    comparison = fh.compare(_fleet_day("2026-12-13", {"CT-1": (31, 4.0)}), _fleet_day("2026-12-16", {"CT-1": (31, 4.0)}))
    fleet_mail.evolution_scatter(comparison)
    assert seen["arrows"] == [] and seen["hollow"] == [] and len(seen["filled"]) == 1


def test_evolution_with_no_abnormal_unit():
    comparison = fh.compare(_fleet_day("2026-12-13", {"CT-1": (5, 4.0), "CT-3": (5, 4.0)}),
                            _fleet_day("2026-12-16", {"CT-1": (6, 4.0), "CT-3": (5, 4.0)}))
    content = fleet_mail.build_evolution("emin", comparison)
    text = _text(content.html)
    assert "Sin cambios en los equipos críticos" in text and "Ningún equipo cambió de nivel ni está en estado crítico." in text
    assert "Ningún equipo con cambios" in content.html


def test_values_from_the_data_are_html_escaped():
    html = fleet_mail.build_critical("emin", _fleet_day("2026-12-13", {"<b>X</b>": (40, 4.0)})).html
    assert "<b>X</b>" not in html and "&lt;b&gt;X&lt;/b&gt;" in html
    comparison = fh.compare(_fleet_day("2026-12-13", {"<i>Z</i>": (1, 4.0)}), _fleet_day("2026-12-16", {"<i>Z</i>": (40, 4.0)}))
    assert "<i>Z</i>" not in fleet_mail.build_evolution("emin", comparison).html


def test_layout_rules():
    html = fleet_mail.build_critical("emin", _fleet_day("2026-12-13", {"CT-1": (31, 4.0)}), "https://poc.tds.coddi.ai/alerts-dashboard/").html
    assert 'max-width:640px' in html and "padding:15px 24px" in html and "#1d4ed8" in html and "line-height:20px" in html
    assert "width:100%;max-width:600px" in html and "<script" not in html


def test_formatting_helpers():
    assert fh.format_points(7.5, signed=True) == "+7,5" and fh.format_points(-7.5, signed=True) == "−7,5"
    assert fh.format_points(0.04, signed=True) == "0,0" and fh.format_points(None) is None and fh.format_points(36) == "36,0"
    assert fh.format_instant("2026-12-09T23:49:08Z") == "09-12-2026 20:49" and fh.format_instant("nonsense") is None
    assert fh.format_day("2026-12-08") == "08-12-2026"


def test_snapshot_round_trip_and_validation():
    snapshot = fh.snapshot_of(_fleet_day("2026-12-13", {"CT-1": (31, 9.0), "CT-2": (None, None)}))
    rebuilt = fh.day_from_snapshot(json.loads(json.dumps(snapshot)), "2026-12-13")
    assert [(p.unit, p.x, p.y, p.level, p.zone) for p in rebuilt.positions] == [
        ("CT-1", 31.0, 9.0, "critical", "red"), ("CT-2", None, None, None, None)]
    assert rebuilt.source_freshness == FRESHNESS and rebuilt.published_at == PUBLISHED
    broken = [None, "x", {}, {**snapshot, "version": 1}, {**snapshot, "cut": "2026-12-14"}, {**snapshot, "units": {}},
              {**snapshot, "red_min": 5}, {**snapshot, "green_max": None}, {**snapshot, "units": {"CT-1": "x"}}]
    assert all(fh.day_from_snapshot(item, "2026-12-13") is None for item in broken)


def test_the_package_reader_builds_the_day_from_the_model_and_names_what_is_missing():
    day = fh.day_from_package(_bundle(RUN51, "2026-12-16", {"CT-1": (31, 4.0)}, week="2026-W51", complete=True))
    assert (day.day, day.run, day.complete, day.evidence_as_of) == ("2026-12-16", RUN51, True, "2026-12-10T10:00:00+00:00")
    assert day.published_at == PUBLISHED and day.source_freshness == FRESHNESS
    with pytest.raises(fh.ModelUnavailable, match="modelo"):
        fh.day_from_package(_bundle(RUN51, "2026-12-16", {}, model=False))
    with pytest.raises(fh.ModelUnavailable, match="informe Beta"):
        fh.day_from_package(_bundle(RUN51, "2026-12-16", {}, beta_error="malo"))
    assert [e["source"] for e in fh.freshness_entries(day)] == list(fh.FRESHNESS_ORDER)
    assert fh.freshness_entries(fh.day_from_package(_bundle(RUN51, "2026-12-16", {}, freshness=None))) == []


# ── the real reader of the week's package ─────────────────────────────────────────────────────────
def test_load_week_package_reads_one_week_from_disk_without_caching(tmp_path):
    from tests.test_emin_historical import RUN, _make_package
    _make_package(tmp_path, week="2026-W48", run=RUN, published_at="2026-11-25T12:00:00Z")
    pointer = emin_historical.read_week_pointer("2026-W48", tmp_path)
    assert pointer["run"] == RUN and emin_historical.read_week_pointer("2026-W49", tmp_path) is None
    assert emin_historical.read_week_pointer("not-a-week", tmp_path) is None
    first = emin_historical.load_week_package("2026-W48", tmp_path)
    assert first.run == RUN and first.pointer["published_at"] == "2026-11-25T12:00:00Z" and first.beta_error
    assert emin_historical.load_week_package("2026-W48", tmp_path) is not first          # read again, not cached
    with pytest.raises(FileNotFoundError):
        emin_historical.load_week_package("2026-W49", tmp_path)
    with pytest.raises(emin_historical.InvalidHistoricalBundle):
        emin_historical.load_week_package("junk", tmp_path)
    (tmp_path / "fleet_history" / "golden" / "emin" / "2026-W48" / f"{RUN}--daily.json").unlink()
    with pytest.raises(emin_historical.InvalidHistoricalBundle, match="todos sus archivos"):
        emin_historical.load_week_package("2026-W48", tmp_path)


# ── scheduler and manual send ─────────────────────────────────────────────────────────────────────
def test_scheduler_starts_each_due_fleet_slot_once():
    calls = []
    scheduler = MailingScheduler(fleet_runner=lambda *a: calls.append(a), runner=lambda *a: None, severity_runner=lambda *a: None)
    now = datetime(2026, 12, 7, 16, 31, tzinfo=SANTIAGO)
    assert scheduler.tick_fleet_history(now) == [("emin", job.KIND_CRITICAL, date(2026, 12, 7))]
    assert scheduler.tick_fleet_history(now + timedelta(minutes=1)) == []     # already started in this process
    assert scheduler.tick_fleet_history(datetime(2026, 12, 7, 8, 1, tzinfo=SANTIAGO)) == [("emin", job.KIND_PROBE, date(2026, 12, 7))]
    for worker in list(scheduler._workers):
        worker.join(2)
    assert sorted(calls) == sorted([("emin", job.KIND_CRITICAL, date(2026, 12, 7)), ("emin", job.KIND_PROBE, date(2026, 12, 7))])


def test_manual_send_uses_the_same_rules_and_reports_why_it_stopped(world, monkeypatch):
    from src.mailing import service
    from src.mailing.errors import MailingError

    monkeypatch.setattr(service, "require_admin", lambda user: "admin")
    with pytest.raises(MailingError) as stopped:        # no package published for the week of the day before
        service.build_fleet_preview(job.KIND_CRITICAL, "emin", {}, datetime(2026, 12, 14, 9, 0, tzinfo=SANTIAGO))
    assert "13-12-2026" in stopped.value.user_message and "2026-W50" in stopped.value.user_message
    with pytest.raises(MailingError):
        service.build_fleet_preview(job.KIND_CRITICAL, "capstone", {}, datetime(2026, 12, 14, 9, 0, tzinfo=SANTIAGO))  # not enabled


def test_manual_send_goes_to_the_validated_selection_and_leaves_the_scheduled_record_alone(world, monkeypatch):
    from src.mailing import service

    monkeypatch.setattr(service, "require_admin", lambda user: "admin")
    monkeypatch.setattr(service.delivery, "send_email", world.send)
    _monday_world(world)
    result = service.send_manual_fleet(job.KIND_CRITICAL, "emin", ["tds@coddi.ai"], {}, datetime(2026, 12, 14, 9, 0, tzinfo=SANTIAGO))
    assert result["ok"] and world.sent[0][2] == ["tds@coddi.ai"]  # the validated selection (the optional contact was not picked)
    assert store.read(job.KIND_CRITICAL, "emin", MONDAY) is None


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
        raise MailingError("Falta el paquete")
    monkeypatch.setattr(page, "build_fleet_preview", stopped)
    opened, _, _, feedback = page.open_preview(1, "EMIN", {}, None, None, None, {}, "fleet_critical")
    assert not opened and feedback["detail"] == "Falta el paquete"      # the reason reaches the person who clicked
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

"""Ranking por Jornada, the published-fields views without the condition model, and the delivery chrome."""

import json
import logging
from types import SimpleNamespace

import pytest

from dashboard.callbacks.emin_historical_callbacks import cutoff_header
from dashboard.components import emin_daily, emin_fleet, emin_refs, emin_ui
from dashboard.components.emin_unit import unit_summary
from src.data.emin_daily_scores import CONTRACT

RUN = "20261209T0000-0300-" + "d" * 64
OTHER = "20261209T0000-0300-" + "e" * 64


def _text(c):
    return " ".join(_raw(c).split())


def _raw(c):
    if c is None:
        return ""
    if isinstance(c, (str, int, float)):
        return str(c)
    if isinstance(c, (list, tuple)):
        return " ".join(_raw(x) for x in c)
    return _raw(getattr(c, "children", ""))


def _walk(c):
    if c is None or isinstance(c, (str, int, float)):
        return
    if isinstance(c, (list, tuple)):
        for x in c:
            yield from _walk(x)
        return
    yield c
    yield from _walk(getattr(c, "children", None))


def _row(unit, day, rank, points, observed=False, estimated=False):
    return {"unit": unit, "day": day, "rank": rank, "points": points, "has_observation": observed,
            "estimated": estimated, "alert_points": 0, "event_points": points if observed else 0,
            "oil_points": 0, "strongest_event": "Evento" if observed else "", "cutoff": "x"}


def _bundle(rows):
    return SimpleNamespace(run=RUN, daily=tuple(rows), manifest={"online": {"evidence_as_of": "2026-12-09T23:49:08+00:00"}})


def _write_partition(root, day, rows, run=RUN):
    folder = root / "fleet_history" / "golden" / "emin" / "daily_scores" / f"day={day}"
    folder.mkdir(parents=True)
    (folder / "scores.json").write_text(json.dumps({
        "contract": CONTRACT, "day": day, "cutoff": "2026-12-09T03:00:00+00:00", "run": run,
        "evidence_as_of": "2026-12-10T10:00:00+00:00", "scores": rows}), encoding="utf-8")


ROWS = [_row("CT-1", "2026-12-08", 1, 21, observed=True), _row("CT-2", "2026-12-08", 2, 6.5, estimated=True),
        _row("CT-3", "2026-12-08", 3, 0), _row("CT-1", "2026-12-07", 1, 9, observed=True)]


def test_days_come_from_the_run_and_default_to_the_day_before_the_cut():
    days = emin_daily.package_days(ROWS)
    assert days == ["2026-12-08", "2026-12-07"]
    assert emin_daily.default_day(days, "2026-12-08") == "2026-12-08"
    assert emin_daily.default_day(days, "2026-12-07") == "2026-12-07"
    assert emin_daily.default_day([], "2026-12-08") is None


def test_chips_tell_observed_estimated_and_no_evidence_apart(tmp_path):
    body = emin_daily.daily_body(_bundle(ROWS), "2026-12-08", tmp_path)
    text = _text(body)
    assert "1 observadas · 1 estimadas · 1 sin evidencia" in text
    chips = {c.children: c for c in _walk(body) if getattr(c, "className", "") == "eh-chip"}
    assert set(chips) == {"Observada", "Estimada", "Sin evidencia"}
    assert chips["Estimada"].title == "Estimación basada en los días observados de la semana anterior"
    assert "Evidencia al 09-12-2026 20:49" in text


def test_both_flags_true_shows_observed():
    row = _row("CT-9", "2026-12-08", 1, 5, observed=True, estimated=True)
    assert emin_daily.status_chip(row).children == "Observada"


def test_empty_day_message_and_null_points():
    assert _text(emin_daily.daily_body(_bundle(ROWS), "2026-11-01")) == "Sin datos para esta jornada."
    rows = [_row("CT-1", "2026-12-08", 1, None, observed=True)]
    assert "No disponible" in _text(emin_daily.daily_body(_bundle(rows), "2026-12-08"))


def test_no_evidence_with_zero_points_keeps_its_score_but_shows_no_split(tmp_path):
    body = emin_daily.daily_body(_bundle([_row("CT-3", "2026-12-08", 1, 0)]), "2026-12-08", tmp_path)
    cells = [_text(td) for td in _walk(body) if type(td).__name__ == "Td"]
    assert cells[2:] == ["0.0", "—", "—", "—", "—"]  # rank, status chip, score, then no measured split


def test_partition_of_the_same_run_is_read_fresh_and_another_run_is_never_mixed(tmp_path):
    bundle = _bundle(ROWS)
    base = [r for r in ROWS if r["day"] == "2026-12-08"]
    updated = [dict(r, points=r["points"] + 1) if r["unit"] == "CT-1" else r for r in base]
    _write_partition(tmp_path, "2026-12-08", updated)
    rows, evidence, source = emin_daily.rows_for_day(bundle, "2026-12-08", tmp_path)
    assert source == "partition" and rows[0]["points"] == 22 and evidence.startswith("2026-12-10")
    _write_partition(tmp_path, "2026-12-07", [_row("CT-1", "2026-12-07", 1, 99, observed=True)], run=OTHER)
    rows, _, source = emin_daily.rows_for_day(bundle, "2026-12-07", tmp_path)
    assert source == "package" and rows[0]["points"] == 9


def test_partition_with_other_units_falls_back_to_the_package(tmp_path):
    _write_partition(tmp_path, "2026-12-08", [_row("CT-9", "2026-12-08", 1, 1, observed=True)])
    assert emin_daily.rows_for_day(_bundle(ROWS), "2026-12-08", tmp_path)[2] == "package"


# ── published-fields views (no condition model) ──────────────────────────────────────────────────
def _beta(rows=None):
    rows = rows or [
        {"unit": "CT-1", "rank": 2, "points": 3.5, "priority": "high", "observed_weeks": 4, "observed_days": 20,
         "domains": {"Seguridad": 2.0, "Rodado": 1.5}, "groups": ["A"],
         "comparison": {"status": "worsened", "delta": 2.5, "missing": []},
         "scoring_review": {"level": "high", "finding_id": 7, "coverage": {"state": "preliminary"},
                            "finding_history": {"weeks": 3, "oil_weeks": 0, "safety_weeks": 3, "latest_week": "2026-W50"}}},
        {"unit": "CT-2", "rank": 1, "points": None, "priority": None, "observed_weeks": 0, "observed_days": 0,
         "domains": {}, "groups": ["B"], "comparison": {"status": "insufficient", "delta": None, "missing": ["x"]},
         "scoring_review": {"level": None, "finding_id": None, "coverage": {"state": "insufficient"}}}]
    return {"_run": RUN, "cutoff": {"cutoff": "2026-12-08", "week": "2026-W50", "complete": False}, "start": "2024-01-01",
            "rows": rows, "counts": {"worsened": 1, "stable": 0, "improved": 0, "insufficient": 1},
            "scoring_coverage": {"verified": 0, "preliminary": 1, "insufficient": 1},
            "weekly_review_order": ["CT-1"], "methodology": "# Metodología\n\nTexto",
            "units": {"CT-1": {"records": [{"id": 7, "day": "2026-12-08", "component": "Frenos", "description": "Falla",
                                            "category": "event", "kind": "event", "state": "high", "severity": "HIGH",
                                            "hours": None, "failures": None, "reference": None, "corrected_from": None,
                                            "week": "2026-W50"}],
                               "milestone_ids": [7, 999], "headline": [7, 998], "oil": [], "timeline": [],
                               "score_drivers": [{"domain": "Seguridad", "points": 2.0, "example_id": 7},
                                                 {"domain": "Rodado", "points": 1.5, "example_id": 997}],
                               "recurring_interventions": {}, "group_weeks": {}},
                      "CT-2": {"records": [], "milestone_ids": [], "headline": [], "oil": [], "timeline": [],
                               "score_drivers": [], "recurring_interventions": {}, "group_weeks": {}}},
            "groups": ["A", "B"]}


def test_summary_without_the_model_keeps_published_blocks_and_never_reads_quadrants():
    report = _beta()
    report["quadrants"] = {"counts": {"critical": 99}, "threshold": 5.1}  # published, but not read by any view
    text = _text(emin_fleet.fleet_summary(report))
    assert "Modelo de condiciones no disponible en este corte." in text
    assert "Cobertura del puntaje: 0 verificados · 1 preliminares · 1 insuficientes" in text
    assert "Revisión de la semana" in text and "heurístico" in text and "CT-1" in text and "Frenos" in text
    assert "99" not in text and "Metodología publicada" in text
    assert "Modelo de condiciones no disponible en este corte." in _text(emin_fleet.fleet_position(report))


def test_published_ranking_keeps_original_ranks_when_filtered_and_nulls_are_not_zero():
    report = _beta()
    everything = _text(emin_fleet.fleet_ranking(report, None))
    assert everything.index("#1") < everything.index("#2") and "No disponible" in everything
    filtered = _text(emin_fleet.fleet_ranking(report, "A"))
    assert "#2" in filtered and "#1" not in filtered and "CT-2" not in filtered  # CT-1 keeps rank 2
    assert "Alta" in filtered and "Seguridad 2.0" in filtered and "Empeoró +2.5" in filtered
    assert "Sin comparación" in everything


def test_unit_without_the_model_shows_published_values_and_domain_points():
    report = _beta()
    text = _text(unit_summary(report, "CT-1"))
    assert "Modelo de condiciones no disponible en este corte." in text
    assert "3.5" in text and "+2.0 pts" in text and "Semanas con hallazgos graves" in text


def test_unresolved_ids_are_omitted_and_logged_once_with_run_unit_and_id(caplog):
    emin_refs.reset_log_for_tests()
    report = _beta()
    with caplog.at_level(logging.WARNING, logger="dashboard.components.emin_refs"):
        emin_refs.audit_references(report, "CT-1")
        emin_refs.audit_references(report, "CT-1")
    lines = [r.getMessage() for r in caplog.records]
    for missing in ("999", "998", "997"):
        assert sum(f"run={RUN} unit=CT-1" in line and f"id={missing}" in line for line in lines) == 1
    text = _text(unit_summary(report, "CT-1"))
    assert "997" not in text and "998" not in text


# ── delivery chrome ──────────────────────────────────────────────────────────────────────────────
def test_header_shows_cut_validity_and_the_partial_week_chip_only_when_partial():
    bundle = SimpleNamespace(manifest={"online": {"evidence_as_of": "2026-12-09T23:49:08+00:00"}})
    report = _beta()
    partial = _text(cutoff_header(report, bundle))
    assert "08-12-2026" in partial and "Semana parcial" in partial and "Evidencia al 09-12-2026 20:49" in partial
    report["cutoff"]["complete"] = True
    assert "Semana parcial" not in _text(cutoff_header(report, bundle))


def test_fallback_banner_text_and_package_details():
    assert _text(emin_ui.fallback_banner("2026-11-25")) == (
        "Mostrando la última entrega compatible (corte 25-11-2026). La entrega más reciente no se pudo cargar.")
    bundle = SimpleNamespace(run=RUN, contract="coddi.emin.historical-dashboard.v5",
                             published_at="2026-12-09T23:57:27+00:00", manifest={"online": {}})
    details = _text(emin_ui.package_details(bundle, _beta()))
    for expected in (RUN, "coddi.emin.historical-dashboard.v5", "08-12-2026", "09-12-2026 20:57"):
        assert expected in details


def test_sources_pill_without_published_dates_says_not_available():
    rows = emin_ui.data_source_rows(None, [], __import__("datetime").date(2026, 12, 8))
    assert all(r.status == "unavailable" and r.last_record == "No disponible" for r in rows)


# ── scatter derived from the weekly averages (package without condition_model) ───────────────────
def _with_averages(report, pairs):
    for row, (current, previous) in zip(report["rows"], pairs):
        row["comparison"] = dict(row["comparison"], current_average=current, previous_average=previous)
    return report


def _traces(component):
    from dash import dcc
    graphs = []

    def walk(node):
        if isinstance(node, dcc.Graph):
            graphs.append(node)
        for child in (node.children if isinstance(getattr(node, "children", None), (list, tuple)) else [getattr(node, "children", None)]):
            if child is not None and not isinstance(child, (str, int, float)):
                walk(child)
    walk(component)
    return graphs[0].figure


def test_scatter_without_the_model_is_drawn_from_the_weekly_averages_with_the_shared_bands():
    report = _with_averages(_beta(), [(16.5, 7.6), (None, 30.0)])
    position = emin_fleet.fleet_position(report)
    text = _text(position)
    assert "Modelo de condiciones no disponible" not in text
    assert "escala diaria" in text and "1 equipos no se muestran en el gráfico porque no tienen días observados" in text
    figure = _traces(position)
    assert figure.layout.xaxis.title.text == "Promedio de la semana del corte (puntaje diario)"
    plotted = {trace.name: [c[0] for c in trace.customdata] for trace in figure.data if len(trace.x)}
    assert plotted == {"Alerta": ["CT-1"]}                    # 16.5 is Alerta on the 10 / 29 bands
    assert [zone["count"] for zone in figure.layout.meta["zones"]] == ["0 equipos", "1 equipo", "0 equipos"]


def test_scatter_without_the_model_and_without_averages_keeps_the_unavailable_note():
    assert "Modelo de condiciones no disponible" in _text(emin_fleet.fleet_position(_beta()))


def test_scatter_derivation_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(emin_fleet, "DERIVE_SCATTER_WITHOUT_MODEL", False)
    report = _with_averages(_beta(), [(16.5, 7.6), (3.0, 2.0)])
    assert "Modelo de condiciones no disponible" in _text(emin_fleet.fleet_position(report))


def test_derived_scatter_classifies_on_raw_values_and_a_model_still_wins():
    derived = emin_fleet.derived_scatter_model(_with_averages(_beta(), [(10.0, 3.0), (29.0, 1.0)]))
    assert [row["current"]["level"] for row in derived["rows"]] == ["monitor", "critical"]
    assert emin_fleet._zone_counts(derived, emin_fleet._scatter_rows(derived)) == {"green": 1, "yellow": 0, "red": 1}


# ── units with no observed day in the cut week use their latest observed week ────────────────────
def _day(unit, day, points, **flags):
    return {"unit": unit, "day": day, "points": points, "has_observation": True, "estimated": False, **flags}


def test_last_observed_week_mean_uses_observed_days_up_to_the_cut_only():
    daily = [_day("CT-2", "2026-11-30", 6), _day("CT-2", "2026-12-01", 12),          # 2026-W49: mean 9
             _day("CT-2", "2026-11-24", 30),                                         # W48, earlier
             _day("CT-2", "2026-12-02", 99, estimated=True),                         # estimated: ignored
             _day("CT-2", "2026-12-03", 99, has_observation=False),                  # no observation: ignored
             _day("CT-2", "2026-12-09", 50),                                         # W50 = after a W49 cut: ignored
             _day("CT-3", "2026-12-08", None)]                                       # no score: ignored
    assert emin_fleet.last_observed_weeks(daily, "2026-W49") == {"CT-2": ("2026-W49", 9.0, 2)}


def test_unit_without_cut_week_average_is_placed_with_its_latest_observed_week():
    report = _with_averages(_beta(), [(16.5, 7.6), (None, 2.0)])
    daily = [_day("CT-2", "2026-12-01", 12), _day("CT-2", "2026-12-02", 6)]
    model = emin_fleet.derived_scatter_model(report, daily)
    ct2 = model["rows"][1]
    assert ct2["current"]["points"] == 9.0 and ct2["x_week"] == "2026-W49" and ct2["x_days"] == 2
    assert ct2["current"]["level"] == "monitor" and model["rows"][0]["x_week"] is None
    position = emin_fleet.fleet_position(report, daily)
    text = _text(position)
    assert "1 equipos no tuvieron días observados en la semana del corte" in text
    assert "no se muestran en el gráfico" not in text
    figure = _traces(position)
    shown = {trace.name: (list(trace.marker.symbol), [c[1] for c in trace.customdata])
             for trace in figure.data if len(trace.x)}
    assert shown["Seguimiento"][0] == ["diamond"] and "última semana observada 2026-W49 (2 días)" in shown["Seguimiento"][1][0]
    assert shown["Alerta"][0] == ["circle"]


def test_unit_with_no_observed_day_anywhere_stays_out_and_is_counted():
    report = _with_averages(_beta(), [(16.5, 7.6), (None, 2.0)])
    text = _text(emin_fleet.fleet_position(report, [_day("CT-1", "2026-12-08", 16.5)]))
    assert "1 equipos no se muestran en el gráfico porque no tienen días observados ni en la semana del corte" in text

"""Análisis Histórico de Flota (EMIN): levels, Flota tab and Historial por equipo tab.

Presentation checks over a small synthetic report shaped like the published `beta_report`; the
dashboard formats the producer's values and never recomputes them.
"""

from datetime import date

import pytest
from dash import html

from dashboard.components import emin_fleet, emin_ui, emin_unit
from dashboard.components.emin_fleet import fleet_position, fleet_ranking, fleet_summary, position_figure
from dashboard.components.emin_unit import (
    evidence_support, oil_support, oil_top, unit_banner, unit_summary, unit_weekly, weekly_lanes,
)
from shared.severity import (
    CONDITION_LEVELS, NEUTRAL_TIER, SEVERITY_TIERS, STATUS_TIERS, classify_condition_level, condition_level_tone,
)
from src.i18n import t


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────
def _raw(component) -> str:
    if component is None:
        return ""
    if isinstance(component, (str, int, float)):
        return str(component)
    if isinstance(component, (list, tuple)):
        return " ".join(_raw(item) for item in component)
    return _raw(getattr(component, "children", None))


def _text(component) -> str:
    """The visible text, one space between words."""
    return " ".join(_raw(component).split())


def _walk(component):
    if component is None or isinstance(component, (str, int, float)):
        return
    if isinstance(component, (list, tuple)):
        for item in component:
            yield from _walk(item)
        return
    yield component
    yield from _walk(getattr(component, "children", None))


def _props(component) -> dict:
    return component.to_plotly_json()["props"]


def _find(component, **attrs):
    """Every component whose props include the given attributes (hyphenated names with underscores)."""
    found = []
    for node in _walk(component):
        props = _props(node)
        if all(props.get(name.replace("_", "-") if name.startswith(("data_", "aria_")) else name) == value
               for name, value in attrs.items()):
            found.append(node)
    return found


def _classes(component, name):
    return [node for node in _walk(component) if name in str(_props(node).get("className", "")).split()]


THRESHOLD, ALERT_MIN = 29, 11


def _condition_row(unit, points, historical, previous, rank, *, level="auto", quadrant=None, **current):
    if level == "auto":
        level = classify_condition_level(points, ALERT_MIN, THRESHOLD)
    current_view = None if points is None else {
        "level": level, "points": points, "movement": "stable", "changes": [], "active": [], "rate": None, **current}
    return {"unit": unit, "current": current_view, "historical_points": historical, "previous_average": previous,
            "rank": rank, "quadrant": quadrant if quadrant is not None else (
                None if points is None else ("healthy" if points < THRESHOLD else "recent_worsening")),
            "group_scopes": {}, "groups": [], "source_dates": {"alerts": "2026-11-20", "events": "2026-11-25",
                                                              "oil": "2026-11-09", "maintenance": "2026-11-09",
                                                              "hourmeter": "2026-11-25"}}


def _record(record_id, category, day, *, kind=None, state="recorded", component="", description="", reference=None,
            severity="", hours=None, week=None):
    week = week or "{}-W{:02d}".format(*date.fromisoformat(day).isocalendar()[:2])
    return {"id": record_id, "category": category, "kind": kind or {"event": "event", "oil": "oil",
            "downtime": "downtime_record", "intervention": "maintenance_golden_action"}[category], "day": day,
            "week": week, "state": state, "component": component, "description": description,
            "reference": reference, "severity": severity, "hours": hours, "failures": None, "corrected_from": None}


def _report(rows=None, units=None, *, model=True, limitations=("maintenance_classification",)):
    rows = rows if rows is not None else [
        _condition_row("CT-1", 36, 12.0, 8.0, 1), _condition_row("CT-2", 20, 9.0, 7.0, 2),
        _condition_row("CT-3", 5, 2.0, 1.0, 3), _condition_row("CT-4", 0, 0.0, 0.0, 4)]
    report = {
        "cutoff": {"cutoff": "2026-11-25", "week": "2026-W48", "complete": False}, "start": "2024-01-01",
        "rows": [{"unit": row["unit"], "groups": row["groups"], "rank": row["rank"], "points": 1.0} for row in rows],
        "units": units or {}, "groups": [],
    }
    if model:
        report["condition_model"] = {
            "version": 2, "threshold": THRESHOLD, "alert_threshold": ALERT_MIN, "rows": rows,
            "review_order": [], "classification": {"alerts_scored": 7, "alerts_not_scored": 2, "other_source_signals": 9},
            "source_dates": rows[0]["source_dates"] if rows else {},
            "provenance": {"preview": True, "coverage_limitations": list(limitations)}}
    return report


# ── levels ───────────────────────────────────────────────────────────────────────────────────────
def test_levels_are_classified_with_the_published_bands():
    levels = [classify_condition_level(points, ALERT_MIN, THRESHOLD) for points in (0, 7, 10.5, 11, 28, 29, 58)]
    assert levels == ["clear", "monitor", "monitor", "alert", "alert", "critical", "critical"]
    assert classify_condition_level(None, ALERT_MIN, THRESHOLD) is None
    # the bands are parameters: other thresholds move the levels without touching a view
    assert classify_condition_level(14, 15, 40) == "monitor"


def test_each_level_has_one_tone_and_always_its_word():
    assert condition_level_tone("critical") == SEVERITY_TIERS["alto"]
    assert condition_level_tone("alert") == SEVERITY_TIERS["atencion"]
    assert condition_level_tone("monitor") == SEVERITY_TIERS["bajo"]
    assert condition_level_tone("clear") == NEUTRAL_TIER and condition_level_tone(None) == NEUTRAL_TIER
    for level, word in zip(CONDITION_LEVELS, ("Crítico", "Alerta", "Seguimiento", "Sin hallazgos")):
        chip = emin_ui.level_chip(level)
        assert _text(chip) == word and _props(chip)["style"]["background"] == condition_level_tone(level)["bg"]
    assert _text(emin_ui.level_chip(None)) == "Sin evaluación"


# ── Flota: Resumen de Condición ──────────────────────────────────────────────────────────────────
def test_percentages_always_add_to_one_hundred():
    assert emin_fleet._percentages([10, 27, 12, 1]) == [20, 54, 24, 2]
    for counts in ([1, 1, 1], [3, 3, 3, 1], [7, 0, 0, 1], [0, 0, 0]):
        assert sum(emin_fleet._percentages(counts)) in (100, 0)


def test_summary_shows_four_level_tiles_with_counts_bands_and_a_known_zero():
    report = _report()
    summary = fleet_summary(report)
    tiles = _classes(summary, "eh-level-tile")
    assert [_text(tile.children[0]) for tile in tiles] == ["Crítico 29+ puntos", "Alerta 11–28 puntos",
                                                          "Seguimiento 1–10 puntos", "Sin hallazgos 0 puntos"]
    assert [tile.children[1].children for tile in tiles] == [1, 1, 1, 1]
    text = _text(summary)
    assert "25 % de la flota · 4 equipos" in text and "cero conocido" in text
    assert "Condición acumulada de los 4 equipos al corte de la semana 2026-W48" in text
    assert "Último registro: 25 Nov 2026" in text
    assert "Cómo se calculan los Puntos de Riesgo y el promedio histórico" in text
    assert "no una probabilidad de falla" in text
    assert "Ver otros cambios de condición" in text and "0 equipos con un hallazgo grave nuevo o agravado" in text


def test_a_fifth_neutral_tile_appears_only_for_units_without_evaluation():
    assert len(_classes(fleet_summary(_report()), "eh-level-tile")) == 4
    rows = [_condition_row("CT-1", 36, 12.0, 8.0, 1), _condition_row("CT-2", None, None, None, None)]
    tiles = _classes(fleet_summary(_report(rows)), "eh-level-tile")
    assert len(tiles) == 5 and _text(tiles[-1].children[0]).startswith("Sin evaluación")
    assert tiles[-1].children[1].children == 1


def test_no_card_uses_a_left_border_accent():
    report = _report(units={"CT-1": {"records": [], "timeline": [], "oil": [], "group_weeks": {}, "milestone_ids": []}})
    for component in (fleet_summary(report), fleet_position(report), fleet_ranking(report, "__all__"),
                      unit_summary(report, "CT-1"), unit_weekly(report, "CT-1")):
        for node in _walk(component):
            style = _props(node).get("style") or {}
            assert not any("border" in key.lower() and "left" in key.lower() for key in style)


def test_without_the_condition_model_the_cards_say_so_instead_of_breaking():
    report = _report(model=False)
    report["rows"] = [{"unit": "CT-1", "groups": [], "rank": 2, "points": 3.5}, {"unit": "CT-2", "groups": [], "rank": 1, "points": 4.0}]
    message = "Modelo de condiciones no disponible en este corte."
    assert message in _text(fleet_summary(report)) and message in _text(fleet_position(report))
    ranking = fleet_ranking(report, "__all__")
    assert message in _text(ranking)
    assert _text(ranking).index("CT-2") < _text(ranking).index("CT-1")  # ordered by the published rank
    assert emin_ui.limitations_of(report) == []


# ── Flota: Posición en la Flota ──────────────────────────────────────────────────────────────────
def _scatter(rows):
    model = _report(rows)["condition_model"]
    usable = emin_fleet._scatter_rows(model)
    return model, usable, position_figure(model, usable, emin_fleet._zone_counts(model, usable))


def test_scatter_axes_leave_room_for_both_upper_quadrants():
    _, _, figure = _scatter([_condition_row("A", 58, 18.9, 17.0, 1), _condition_row("B", 12, 3.0, 2.0, 2)])
    assert figure.layout.yaxis.range[1] == pytest.approx(max(29, 17.0) + 5)
    assert figure.layout.xaxis.range[1] >= 58 * 1.05
    _, _, low = _scatter([_condition_row("A", 5, 1.0, 1.0, 1)])
    assert low.layout.yaxis.range[1] == 34 and low.layout.xaxis.range[1] >= 29 * 1.05
    _, _, high_history = _scatter([_condition_row("A", 5, 31.0, 31.0, 1)])
    assert high_history.layout.yaxis.range[1] == pytest.approx(36)


def test_scatter_colours_dots_by_level_and_labels_only_the_top_ranked():
    rows = [_condition_row(f"U{rank}", points, 5.0 + rank, 4.0 + rank, rank)
            for rank, points in enumerate((40, 30, 20, 15, 12, 8, 3, 0), start=1)]
    model, usable, figure = _scatter(rows)
    assert [trace.name for trace in figure.data] == ["Crítico", "Alerta", "Seguimiento", "Sin hallazgos"]
    assert [trace.marker.color for trace in figure.data] == [condition_level_tone(level)["fill"] for level in CONDITION_LEVELS]
    assert all(trace.marker.line.color == "white" for trace in figure.data)
    assert sum(len(trace.x) for trace in figure.data) == 8
    labels = figure.layout.meta["fleetLabels"]
    assert {label["unit"] for label in labels if label["top"]} == {"U1", "U2", "U3", "U4", "U5"}
    assert figure.layout.meta["levels"] == list(CONDITION_LEVELS)
    zones = {zone["key"]: zone for zone in figure.layout.meta["zones"]}
    assert [zones[key]["label"] for key in ("green", "yellow", "red")] == [
        "Seguimiento · hasta 10", "Alerta · 11 a 28", "Crítico · desde 29"]
    # (x = cut points, y = previous average) per unit: U1 (40, 5) and U2 (30, 6) red; U3 (20, 7), U4 (15, 8),
    # U5 (12, 9), U7 (3, 11) and U8 (0, 12) yellow; U6 (8, 10) is the only green one (10 still counts as green).
    assert [zones[key]["count"] for key in ("green", "yellow", "red")] == ["1 equipo", "5 equipos", "2 equipos"]
    assert sum(shape.type == "rect" for shape in figure.layout.shapes) == 3
    assert "Umbral crítico · 29 puntos" not in [annotation.text for annotation in figure.layout.annotations]


def test_scatter_has_three_zones_painted_from_the_origin_and_no_quadrants():
    _, _, figure = _scatter([_condition_row("A", 5, 1.0, 1.0, 1), _condition_row("B", 40, 3.0, 2.0, 2)])
    rects = [shape for shape in figure.layout.shapes if shape.type == "rect"]
    tones = [condition_level_tone(level)["bg"] for level in ("critical", "alert", "monitor")]  # painted in this order
    assert [shape.fillcolor for shape in rects] == tones
    assert [(shape.x0, shape.y0) for shape in rects] == [(0, 0)] * 3
    assert [(shape.x1, shape.y1) for shape in rects[1:]] == [(29, 29), (10, 10)]
    lines = [shape for shape in figure.layout.shapes if shape.type == "line"]
    assert sorted((line.x0 == line.x1, line.x0 if line.x0 == line.x1 else line.y0) for line in lines) == [
        (False, 10), (False, 29), (True, 10), (True, 29)]
    assert all(line.line.dash == "dash" for line in lines)
    assert sorted(annotation.text for annotation in figure.layout.annotations) == ["10", "10", "29", "29"]
    names = " ".join(str(zone["label"]) for zone in figure.layout.meta["zones"])
    for old in ("Estables", "Mejoraron", "Empeoraron", "sostenidos"):
        assert old not in names


@pytest.mark.parametrize("points, average, zone", [
    (10, 10, "green"), (10.1, 5, "yellow"), (28.9, 28.9, "yellow"), (29, 0, "red"), (0, 29, "red")])
def test_scatter_zone_counts_follow_the_boundary_rule(points, average, zone):
    model, usable, _ = _scatter([_condition_row("A", points, average, average, 1)])
    counts = emin_fleet._zone_counts(model, usable)
    assert counts[zone] == 1 and sum(counts.values()) == 1


def test_a_low_score_with_a_high_historical_average_sits_in_the_red_zone_with_its_own_level_colour():
    rows = [_condition_row("A", 5, 31.0, 31.0, 1), _condition_row("B", 40, 3.0, 2.0, 2)]
    model, usable, figure = _scatter(rows)
    assert emin_fleet._zone_counts(model, usable)["red"] == 2
    a_trace = next(trace for trace in figure.data if "A" in [point[0] for point in trace.customdata])
    assert a_trace.name == "Seguimiento"  # not counted as critical: its level is the unit's own
    position = fleet_position(_report(rows))
    assert [_text(button) for button in _walk(position) if "data-eh-level-filter" in _props(button)] == [
        "Crítico 1", "Alerta 0", "Seguimiento 1", "Sin hallazgos 0"]


def test_scatter_thresholds_come_from_the_package_and_the_shared_constants():
    rows = [_condition_row("A", 8, 8.0, 8.0, 1)]
    model = _report(rows)["condition_model"]
    assert emin_fleet._zone_counts(model, emin_fleet._scatter_rows(model)) == {"green": 1, "yellow": 0, "red": 0}
    model["alert_threshold"], model["threshold"] = 6, 8  # the package publishes other limits: 5 and 8
    assert emin_fleet._zone_counts(model, emin_fleet._scatter_rows(model)) == {"green": 0, "yellow": 0, "red": 1}
    del model["alert_threshold"]  # not published any more: the shared constants (10, 29) apply
    assert emin_fleet._zone_counts(model, emin_fleet._scatter_rows(model)) == {"green": 1, "yellow": 0, "red": 0}


def test_filter_buttons_carry_counts_and_pressed_state_and_match_the_tiles():
    report = _report()
    position = fleet_position(report)
    buttons = _find(position, data_eh_level_filter="critical") + _find(position, data_eh_level_filter="clear")
    assert [_props(button)["aria-pressed"] for button in buttons] == ["true", "true"]
    all_buttons = [node for node in _walk(position) if "data-eh-level-filter" in _props(node)]
    assert [_text(button) for button in all_buttons] == ["Crítico 1", "Alerta 1", "Seguimiento 1", "Sin hallazgos 1"]
    graph = next(node for node in _walk(position) if type(node).__name__ == "Graph")
    wrapper = next(node for node in _walk(position) if _props(node).get("role") == "img")
    # CT-1 (36, 8) red, CT-2 (20, 7) yellow, CT-3 (5, 1) green, CT-4 (0, 0) green: the zones add up to 4.
    label = _props(wrapper)["aria-label"]
    assert "Seguimiento · hasta 10 2" in label and "Alerta · 11 a 28 1" in label and "Crítico · desde 29 1" in label
    assert graph.figure is not None
    checkbox = next(node for node in _walk(position) if _props(node).get("id") == "emin-beta-jackknife-show-names")
    assert _props(checkbox)["label"] == "Mostrar todos los nombres" and _props(checkbox)["value"] is False
    text = _text(position)
    assert "verde hasta 10 en ambos ejes" in text and "El color del punto es el nivel actual del equipo" in text
    for old in ("Estables", "Mejoraron", "Empeoraron", "Críticos sostenidos"):
        assert old not in text


def _many_units():
    rows, rank = [], 0
    for points, count in ((60, 9), (20, 5), (5, 3), (0, 1)):
        for index in range(count):
            rank += 1
            rows.append(_condition_row(f"U{rank:02d}", points - index * .5 if points else 0, 10.0 - rank * .1, 5.0, rank))
    return rows


def test_ranking_groups_by_level_sorts_by_points_and_collapses_the_long_groups():
    report = _report(_many_units())
    ranking = fleet_ranking(report, "__all__")
    assert [_text(th) for th in _classes(ranking, "eh-rank__group")] == [
        "Crítico · 9 equipos", "Alerta · 5 equipos", "Seguimiento · 3 equipos", "Sin hallazgos · 1 equipo"]
    visible = {}
    for body in (node for node in _walk(ranking) if type(node).__name__ == "Tbody"):
        rows = [row for row in body.children if "data-emin-fleet-unit" in _props(row)]
        visible[_props(body)["data-level"]] = (len(rows), sum(1 for row in rows if not _props(row).get("hidden")))
    assert visible == {"critical": (9, 7), "alert": (5, 3), "monitor": (3, 0), "clear": (1, 0)}
    buttons = [node for node in _walk(ranking) if "data-eh-expand" in _props(node)]
    assert [_text(button) for button in buttons] == [
        "Ver los 2 equipos críticos restantes", "Ver los 2 equipos en alerta restantes",
        "Mostrar los 3 equipos en seguimiento", "Mostrar el equipo sin hallazgos"]
    assert all(_props(button)["aria-expanded"] == "false" for button in buttons)
    critical = [_props(row)["data-emin-fleet-unit"] for row in _walk(ranking)
                if _props(row).get("data-emin-fleet-unit") and _props(row).get("data-eh-expandable") in (None, "rank-critical")][:3]
    assert critical == ["U01", "U02", "U03"]  # 60, 59.5, 59 points, descending


def test_ranking_columns_chips_and_removed_group_column():
    rows = [_condition_row("CT-1", 58, 18.9, 17.0, 2, rate=None), _condition_row("CT-2", 30, 14.7, 12.0, 9, rate=0.0)]
    rows[0]["group_scopes"] = {"Motor / Emisiones": "esta semana"}
    rows[0]["current"]["active"] = [{"points": 2, "evidence": [{"label": "['Freno']", "points": 2}]}]
    ranking = fleet_ranking(_report(rows), "__all__")
    headers = [_text(th) for th in _walk(ranking) if type(th).__name__ == "Th" and _props(th).get("scope") == "col"]
    assert headers == ["Puesto hist.", "Equipo", "Nivel actual", "Puntos", "Cambio semanal", "Principal aporte",
                       "Promedio acumulado semanal", "Puntos nuevos / 100 h"]
    text = _text(ranking)
    assert "#2" in text and "Top 5" in text and "58.0" in text and "Se mantuvo" in text
    assert "Tasa no disponible" in text and "Freno" in text and "18.9" in text
    row_header = next(th for th in _walk(ranking) if _props(th).get("scope") == "row")
    assert _props(row_header)["title"] == "1 grupos esta semana"  # today's "Grupo en el período" text
    assert _text(_find(ranking, scope="row")[1]).count("Top 5") == 0  # rank 9 is not top 5
    assert len(_classes(ranking, "eh-mini__tick")) == 2


def test_ranking_group_filter_and_the_blank_select_option():
    rows = _many_units()
    rows[0]["groups"] = ["Motor / Emisiones"]
    report = _report(rows)
    report["rows"][0]["groups"] = ["Motor / Emisiones"]
    filtered = fleet_ranking(report, "Motor / Emisiones")
    assert "Crítico · 1 equipo" in _text(filtered) and "Alerta" not in _text(filtered)
    assert "Crítico · 9 equipos" in _text(fleet_ranking(report, ""))  # the select's blank option means every group
    assert "No hay equipos" in _text(fleet_ranking(report, "Grupo inexistente"))


# ── Historial por equipo ─────────────────────────────────────────────────────────────────────────
def _unit_report():
    rows = [_condition_row("CT-226", 7, 5.6, 5.0, 38, previous_points=7)]
    rows[0]["historical_points"] = 5.6
    view = {
        "records": [
            _record(9, "downtime", "2026-11-09", description="Trabajo correctivo", reference="40470856", hours=1.0, severity="Cerrada"),
            _record(8, "downtime", "2026-11-09", description="Mantenimiento PM", reference="40465593", hours=4.0, severity="Cerrada"),
            _record(7, "event", "2026-11-14", state="high", component="Dirección", description="Control Estabilidad", severity="Alta", reference=None),
            _record(6, "event", "2026-11-13", state="high", component="Dirección", description="Control Estabilidad", severity="Alta", reference=None),
            _record(5, "intervention", "2026-08-07", state="recorded", component="Neumáticos", reference="36798103"),
            _record(4, "oil", "2026-11-09", state="alert", component="motor", description="Desgaste de Componentes", reference="OIL-4"),
            _record(3, "oil", "2026-11-09", state="normal", component="transmision", description="Normal", reference="OIL-3"),
            _record(2, "oil", "2026-06-16", state="alert", component="transmision", description="Contaminación Lubricante", reference="OIL-2"),
            _record(1, "oil", "2026-06-16", state="normal", component="motor", description="Normal", reference="OIL-1"),
            _record(0, "oil", "2026-06-16", state="normal", component="refrigerante", description="Normal", reference="OIL-0"),
            _record(10, "event", "2026-01-23", state="high", component="Frenos", description="Primer registro", reference=None),
        ],
        "milestone_ids": [9, 8, 7, 6, 5, 10],
        "timeline": [{"category": "event", "count": 12, "week": "2026-W46", "week_start": "2026-11-09", "state": "high"},
                     {"category": "intervention", "count": 1, "week": "2026-W32", "week_start": "2026-08-03", "state": "recorded"},
                     {"category": "downtime", "count": 2, "week": "2026-W46", "week_start": "2026-11-09", "state": "recorded"}],
        "oil": [{"component": "motor", "count": 1, "state": "alert", "week": "2026-W46", "week_start": "2026-11-09"},
                {"component": "transmision", "count": 1, "state": "normal", "week": "2026-W46", "week_start": "2026-11-09"},
                {"component": "motor", "count": 1, "state": "normal", "week": "2026-W25", "week_start": "2026-06-15"}],
        "group_weeks": {"Rodado / Neumáticos": ["2026-W40", "2026-W41", "2026-W48"],
                        "Seguridad / Frenos": ["2026-W44", "2026-W45"], "Solo una vez": ["2026-W10"]},
        "recurring_interventions": {"Rodado / Neumáticos": 5},
    }
    return _report(rows, {"CT-226": view})


@pytest.mark.parametrize("points, expected", [(0, 0.0), (7, 17.5), (19, 47.5), (36, 90.0), (55, 100.0)])
def test_points_gauge_marker_sits_at_value_over_forty(points, expected):
    gauge = emin_ui.banded_gauge(points, 40, (10, 28), ["0", "10", "28", "40+"], description="x")
    marker = next(node for node in _walk(gauge) if "eh-gauge__marker" in str(_props(node).get("className")))
    assert _props(marker)["style"]["left"] == f"{expected:.2f}%"
    assert [_text(tick) for tick in _classes(gauge, "eh-gauge__ticks")[0].children] == ["0", "10", "28", "40+"]


def test_condition_tiles_show_points_average_change_and_main_group():
    report = _unit_report()
    summary = unit_summary(report, "CT-226")
    text = _text(summary)
    assert "Puntos de Riesgo" in text and "7.0" in text and "Seguimiento" in text
    assert "Condiciones abiertas · umbral crítico: 29 puntos" in text
    assert "5.6" in text and "Promedio acumulado semanal" in text
    assert "Promedio de los puntos acumulados semanales, con la semana del corte · escala 0–40+" in text
    assert "escala 0–65" not in text  # the tile is on the cumulative scale, not the daily one
    gauge = next(node for node in _classes(summary, "eh-gauge") if "Promedio acumulado semanal" in str(_props(node)["aria-label"]))
    assert _classes(gauge, "eh-gauge__track--plain") and not _classes(gauge, "eh-gauge__segment")  # neutral colour
    assert _props(_classes(gauge, "eh-gauge__marker")[0])["style"]["left"] == "14.00%"  # 5.6 / 40
    assert [_text(tick) for tick in _classes(gauge, "eh-gauge__ticks")[0].children] == ["0", "10", "28", "40+"]
    assert "Se mantuvo" in text and "Estable" in text and "2026-W47 → 2026-W48 · sin señal nueva o agravada" in text
    assert "Principal aporte" in text and "3 semanas con señales · última 2026-W48" in text
    assert "Última evidencia: 25 Nov 2026" in text
    tiles = _classes(summary, "eh-kpi")
    assert len(tiles) == 4 and all("h-100" in _props(tile)["className"] for tile in tiles)


def test_highlights_list_recurring_groups_with_pending_points_instead_of_invented_ones():
    text = _text(unit_summary(_unit_report(), "CT-226"))
    assert text.index("Rodado / Neumáticos") < text.index("Seguridad / Frenos") and "Solo una vez" not in text
    assert "2 semanas con señales · última 2026-W45" in text
    assert "Intervención entre señales del mismo componente el 07-08-2026 · Registro de mantención 36798103" in text
    chips = _classes(unit_summary(_unit_report(), "CT-226"), "eh-chip--ghost")
    assert len(chips) == 2 and all(_text(chip).startswith("+n pts") for chip in chips)  # a ghost chip, never a number
    assert all("en desarrollo" in _text(chip) for chip in chips) and "está en desarrollo" in text
    assert "pendiente" not in text.lower()
    assert "Suma de aportes 1.0 puntos del promedio histórico diario" in text
    assert "Suma de condiciones abiertas" not in text and "Puntos de Riesgo · nivel" not in text
    assert "#evidencia" in str([_props(node).get("href") for node in _walk(unit_summary(_unit_report(), "CT-226"))])


@pytest.mark.parametrize("level, background, tier", [
    ("clear", "#ffffff", "normal"), ("monitor", "#ffffff", "normal"),
    ("alert", "#c2410c", "anormal"), ("critical", "#b91c1c", "critico")])
def test_banner_background_text_and_badge_follow_one_level(level, background, tier):
    banner = emin_ui.status_banner("CT-226", level, "2026-01-23", "2026-11-25", "emin-history-unit-banner")
    style = _props(banner)["style"]
    assert style["background"] == background == STATUS_TIERS[tier]["bg"] and style["color"] == STATUS_TIERS[tier]["text"]
    badge = _classes(banner, "eh-banner__badge")[0]
    assert _text(badge) == emin_ui.level_label(level)
    if tier != "normal":
        assert _props(badge)["style"]["color"] == "#ffffff"
    assert "Registros disponibles entre 23-01-2026 y 25-11-2026" in _text(banner)
    assert "UNIDAD EN ANÁLISIS" in _text(banner)


def test_unit_banner_uses_the_units_level_and_its_dated_records():
    banner = unit_banner(_unit_report(), "CT-226")
    assert _props(banner)["data-status-tier"] == "normal" and "Seguimiento" in _text(banner)
    assert "23-01-2026 y 14-11-2026" in _text(banner)  # first and last dated record of the unit
    assert "Selecciona un equipo" in _text(unit_banner(_unit_report(), "NO-UNIT"))


def test_weekly_axis_starts_at_the_first_record_week_not_at_the_analysis_start():
    report = _unit_report()
    weeks = emin_unit.unit_weeks(report["units"]["CT-226"], "2026-W48")
    assert weeks[0] == "2026-W04" and weeks[-1] == "2026-W48" and len(weeks) == 45
    assert "2024" not in " ".join(weeks)


def test_mark_diameter_grows_with_the_magnitude_and_stays_within_a_week_column():
    for kind, values in (("event", (1, 3, 9, 18, 60)), ("intervention", (1, 2, 3, 5)), ("downtime", (.5, 1, 4, 6, 29)),
                         ("oil", (1, 2, 3, 9))):
        sizes = [emin_unit._diameter(kind, value) for value in values]
        assert sizes == sorted(sizes) and all(16 <= size <= 24 for size in sizes), (kind, sizes)
    assert emin_unit._diameter("event", 1) == 16 and emin_unit._diameter("event", 18) == 23
    assert emin_unit._magnitude_text(29.4) == "29" and emin_unit._magnitude_text(1.5) == "1.5"
    assert emin_unit._magnitude_text(2.0) == "2"


def test_weekly_lanes_carry_numbers_hours_and_the_amber_oil_flag_with_a_text_tooltip():
    report = _unit_report()
    lanes = weekly_lanes(report["units"]["CT-226"])
    assert lanes["event"] == {"2026-W46": (12, False)} and lanes["intervention"] == {"2026-W32": (1, False)}
    assert lanes["downtime"] == {"2026-W46": (5.0, False)}  # 1.0 h + 4.0 h of the published stops
    assert lanes["oil"]["2026-W46"] == (2, True) and lanes["oil"]["2026-W25"] == (1, False)
    weekly = unit_weekly(report, "CT-226")
    marks = [node for node in _walk(weekly) if "data-eh-week" in _props(node)]
    assert all(_props(mark)["aria-pressed"] == "false" and _props(mark)["aria-label"] == _props(mark)["title"] for mark in marks)
    assert {_text(mark) for mark in marks if "eh-mark--downtime" in _props(mark)["className"]} == {"5"}
    flagged = [mark for mark in marks if "boxShadow" in _props(mark)["style"]]
    assert len(flagged) == 1 and "#f59e0b" in _props(flagged[0])["style"]["boxShadow"]
    assert "2026-W46 · Detenciones: 5 h" in [_props(mark)["title"] for mark in marks]
    text = _text(weekly)
    assert "En desarrollo Barras semanales de puntos por fuente" in text
    ghost = _classes(weekly, "eh-ghost--bars")[0]
    assert len(_classes(ghost, "eh-ghost__column")) == emin_unit.GHOST_WEEKS
    assert _props(next(node for node in _walk(weekly) if "eh-pending__preview" in str(_props(node).get("className"))))["aria-hidden"] == "true"
    assert "Cómo se calcula el puntaje diario" in text
    assert "Alertas" in text and "Eventos" in text and "Aceite" in text


def test_evidence_table_merges_identical_consecutive_records_but_never_different_references():
    report = _unit_report()
    rows, page, at_start, at_end, summary = evidence_support(report, "CT-226", None, 0)
    text = _text(rows)
    assert "×2" in text and "13-11 → 14-11-2026" in text and "Ver los 2 registros" in text
    assert text.count("Bitácora de detenciones · 40470856") >= 1 and text.count("Bitácora de detenciones · 40465593") >= 1
    detentions = [row for row in _walk(rows) if type(row).__name__ == "Tr" and "Bitácora" in _text(row)]
    assert len(detentions) == 2 and not any("×" in _text(row) for row in detentions)
    assert summary == "5 filas agrupadas de 6 registros"
    assert at_start and at_end and page == 0
    assert "6 registros en total · agrupados en" in text
    severity = [node for node in _walk(rows) if _props(node).get("className") == "eh-chip"]
    assert any(_text(chip) == "Cerrada" and _props(chip)["style"]["background"] == NEUTRAL_TIER["bg"] for chip in severity)
    assert any(_text(chip) == "Severidad alta" and _props(chip)["style"]["background"] == SEVERITY_TIERS["alto"]["bg"]
               for chip in severity)
    expanders = [node for node in _walk(rows) if "data-eh-expand" in _props(node)]
    assert len(expanders) == 1 and len([n for n in _walk(rows) if _props(n).get("data-eh-expandable") == _props(expanders[0])["data-eh-expand"]]) == 2


def test_evidence_table_filters_by_week_and_pages_thirty_records():
    report = _unit_report()
    rows, *_ = evidence_support(report, "CT-226", "2026-W46", 0)
    assert "Trabajo correctivo" in _text(rows) and "Control Estabilidad" in _text(rows)
    assert "36798103" not in _text(rows)
    august, *_ = evidence_support(report, "CT-226", "2026-W32", 0)
    assert "36798103" in _text(august) and "Trabajo correctivo" not in _text(august)
    empty = evidence_support(report, "CT-226", "2026-W01", 0)
    assert "No hay registros de esta semana" in _text(empty[0])
    many = _unit_report()
    many["units"]["CT-226"]["records"] = [_record(100 + n, "event", "2026-11-%02d" % (n % 28 + 1), state="high",
                                                  description=f"Evento {n}", component="Frenos") for n in range(75)]
    many["units"]["CT-226"]["milestone_ids"] = [100 + n for n in range(75)]
    first = evidence_support(many, "CT-226", None, 0)
    last = evidence_support(many, "CT-226", None, 9)
    assert first[1:4] == (0, True, False) and last[1] == 2 and last[3] is True
    assert "75 registros en total · se muestran los 30 más recientes" in _text(first[0])
    assert "registros 61–75" in _text(last[0])


def test_oil_matrix_shows_states_changes_and_missing_samples():
    top = oil_top(_unit_report(), "CT-226")
    text = _text(top)
    assert text.index("16-06-2026") < text.index("09-11-2026")  # oldest on the left
    assert "Contaminación Lubricante" in text and "Desgaste de Componentes" in text
    assert "Alerta → Normal" in text and "Normalizó entre ambas muestras" in text
    assert "Normal → Alerta" in text and "Alerta nueva en el último muestreo" in text
    assert "Sin muestra" in text and "Sin dato reciente" in text and "Última muestra el 16-06-2026" in text
    assert "Transmisión" in text and "Refrigerante" in text and "Motor" in text
    empty_cells = _classes(top, "eh-oil__cell--empty")
    assert len(empty_cells) == 1 and _text(empty_cells[0]) == "Sin muestra"
    assert "Oil" not in text
    cells = [node for node in _walk(top) if _props(node).get("title", "").startswith("Informe de aceite · ")]
    assert {_props(cell)["title"] for cell in cells} >= {"Informe de aceite · OIL-4", "Informe de aceite · OIL-2"}


def test_oil_matrix_keeps_the_six_latest_dates_and_hides_the_rest_behind_a_button():
    report = _unit_report()
    report["units"]["CT-226"]["records"] += [_record(200 + n, "oil", f"2025-{n + 1:02d}-10", state="normal",
                                                     component="motor", description="Normal", reference=f"O{n}")
                                              for n in range(8)]
    top = oil_top(report, "CT-226")
    headers = [node for node in _walk(top) if type(node).__name__ == "Th" and _props(node).get("scope") == "col"]
    dated = [h for h in headers if "-" in _text(h)]
    assert len(dated) == 10 and sum(1 for h in dated if _props(h).get("hidden")) == 4
    assert "Ver fechas anteriores (4)" in _text(top)


def test_oil_samples_table_can_show_only_samples_in_alert():
    report = _unit_report()
    everything = _text(oil_support(report, "CT-226", False, None, 0)[0])
    alerts = _text(oil_support(report, "CT-226", True, None, 0)[0])
    assert "OIL-3" in everything and "OIL-3" not in alerts and "OIL-4" in alerts and "OIL-2" in alerts
    assert "Compartimento" in alerts and "Anomalía informada" in alerts
    week = _text(oil_support(report, "CT-226", False, "2026-W46", 0)[0])
    assert "OIL-4" in week and "OIL-2" not in week
    calm = _unit_report()
    calm["units"]["CT-226"]["records"] = [r for r in calm["units"]["CT-226"]["records"] if r["state"] != "alert"]
    assert "No hay muestras en alerta" in _text(oil_support(calm, "CT-226", True, None, 0)[0])
    assert "OIL-3" in _text(oil_support(calm, "CT-226", False, None, 0)[0])


def test_a_unit_without_oil_or_records_shows_one_line_not_an_empty_chart():
    report = _unit_report()
    empty_view = {"records": [], "timeline": [], "oil": [], "group_weeks": {}, "milestone_ids": [],
                  "recurring_interventions": {}}
    report["units"]["CT-226"] = empty_view
    line = "Sin registros para este equipo hasta el corte."
    assert line in _text(oil_top(report, "CT-226"))
    assert line in _text(unit_weekly(report, "CT-226"))
    assert line in _text(evidence_support(report, "CT-226", None, 0)[0])
    assert "Sin registros fechados" in _text(unit_banner(report, "CT-226"))


def test_recent_stops_and_evidence_tiles_report_published_records():
    report = _unit_report()
    top = _text(emin_unit.evidence_top(report, "CT-226"))
    assert "Registros de evidencia 6" in top and "3 eventos y fallas · 1 intervenciones · 2 detenciones" in top
    assert "Detenciones en noviembre 5.0 h" in top and "2 detenciones · 09-11-2026" in top
    assert "Última intervención 07-08-2026" in top
    assert "Rodado / Neumáticos · Registro de mantención 36798103" in top
    stops = _classes(emin_unit.evidence_top(report, "CT-226"), "eh-stop")
    assert len(stops) == 2 and "Bitácora de detenciones · 40470856" in _text(stops[0])
    assert "En desarrollo Mapa de señales por componente y semana" in top
    heatmap = _classes(emin_unit.evidence_top(report, "CT-226"), "eh-ghost--heatmap")[0]
    assert len(_classes(heatmap, "eh-ghost__row")) == 3 and "pendiente" not in top.lower()


# ── Fuentes de Datos pill and data notice ────────────────────────────────────────────────────────
def test_sources_pill_counts_available_sources_and_flags_the_missing_classification():
    report = _unit_report()
    limits = emin_ui.limitations_of(report)
    dates = report["condition_model"]["source_dates"]
    pill = emin_ui.sources_pill(report, dates, limits)  # a delivery with no published freshness: plain dates, no age
    text = _text(pill)
    assert "Fuentes de Datos" in text and "4/5" in text
    badge = next(node for node in _walk(pill) if "ds-badge" in str(_props(node).get("className")))
    assert "ds-badge--warn" in _props(badge)["className"]
    assert "Último registro: 09-11-2026" in text and "Mantenciones y detenciones" in text
    complete = emin_ui.sources_pill(report, dates, [])
    assert "5/5" in _text(complete) and "ds-badge--ok" in str([_props(n).get("className") for n in _walk(complete)])
    # The published freshness is used as is: the "Antigua" chip follows the producer's flag, no age is computed here.
    published = {"alerts": {"last_record": "2026-10-09", "age_days": 47, "old": True},
                 "events": {"last_record": "2026-11-25", "age_days": 0, "old": False},
                 "oil": {"last_record": None, "age_days": None, "old": False}}
    rows = {row.key: row for row in emin_ui.data_source_rows(published, [])}
    assert rows["alerts"].status == "available" and rows["alerts"].flag == "Antigua" and rows["alerts"].days_since_update == 47
    assert rows["alerts"].reason == "Antiguo · hace 47 días" and rows["alerts"].last_record == "09-10-2026"
    assert rows["events"].flag is None and rows["events"].days_since_update == 0
    assert rows["oil"].status == "unavailable" and rows["oil"].last_record == "Sin registro"  # null triple
    assert rows["hourmeter"].status == "unavailable" and rows["hourmeter"].last_record == "Sin registro"  # not listed
    shown = _text(emin_ui.sources_pill({"condition_model": {"source_freshness": {"sources": published}}}, None, []))
    assert "Antigua" in shown and "Hace 47 días" in shown


def test_notice_appears_only_when_the_cut_lacks_the_classification_and_differs_per_tab():
    limits = ["maintenance_classification"]
    fleet = emin_ui.data_notice("fleet", limits)
    unit = emin_ui.data_notice("unit", limits)
    assert _props(fleet)["role"] == "status"
    assert "Clasificación de mantenciones y detenciones no disponible en este corte." in _text(fleet)
    assert "Esas fuentes no suman puntos hasta que exista una clasificación admisible." in _text(fleet)
    assert "Las detenciones se muestran como evidencia, pero no suman puntos." in _text(unit)
    assert emin_ui.data_notice("fleet", []) is None and emin_ui.data_notice("unit", []) is None


def test_header_subtitle_names_cut_history_start_and_iso_week():
    from dashboard.callbacks.emin_historical_callbacks import cutoff_caption
    assert cutoff_caption(_report()) == "Datos hasta el 25-11-2026 · Historial desde el 01-01-2024 · Semana 2026-W48"


def test_iso_week_helpers_agree_with_each_other():
    assert emin_ui.iso_week(date(2026, 11, 25)) == "2026-W48"
    assert emin_ui.previous_week("2026-W01") == "2025-W52"
    assert emin_ui.week_range(date(2026, 11, 9), date(2026, 11, 25)) == ["2026-W46", "2026-W47", "2026-W48"]
    assert emin_ui.long_day("2026-11-25") == "25 Nov 2026" and emin_ui.day_label("2026-11") == "11/2026"
    assert isinstance(emin_ui.status_banner("A", None, None, None, "x"), html.Div)

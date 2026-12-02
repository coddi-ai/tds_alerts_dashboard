"""Panel de Frecuencia, "Días | Horas" mode: the rules in Horas, what the page says and how the toggle behaves.

The hours come from ``sampling_frequency.parquet`` (written by the hour-meter pipeline, tested in
``test_hourmeter_pipeline.py``); here the file is written by hand under ``tmp_path`` so every figure can be
checked against the spec's examples. The Días mode is covered by ``test_sampling_frequency.py`` and
``test_oil_monitor_ui.py``; this file also pins that it does not change when the file is there.
"""

from __future__ import annotations

import json
import pathlib
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest
from dash.development.base_component import Component

from dashboard.components.oil_table import next_view
from src.data import sampling_frequency as sf

ROOT = pathlib.Path(__file__).resolve().parents[1]
TODAY = date(2026, 11, 23)


def walk(node):
    if isinstance(node, Component):
        yield node
        yield from walk(getattr(node, "children", None))
    elif isinstance(node, (list, tuple)):
        for child in node:
            yield from walk(child)


def text_of(node) -> str:
    parts = []
    for component in walk(node):
        children = getattr(component, "children", None)
        for child in children if isinstance(children, (list, tuple)) else [children]:
            if isinstance(child, (str, int, float)):
                parts.append(str(child))
    return " ".join(parts)


# ---------------------------------------------------------------------------------------------
# A small world: oil data + the pipeline's file
# ---------------------------------------------------------------------------------------------

def _days_ago(n):
    return pd.Timestamp(TODAY) - pd.Timedelta(days=n)


def _oil(unit, component, days_ago, *, machine="camion", normalized=None, site="Mina"):
    return {"unitId": unit, "machineName": machine, "componentName": component,
            "componentNameNormalized": normalized or component, "site": site, "sampleDate": _days_ago(days_ago),
            "reportDate": pd.Timestamp("2026-11-22"), "daysSincePrevious": 20, "machineHours": 1000.0}


def _hours(unit, component, days_ago, hours_since, *, quality="ok", source="meter", now=5120.0, normalized=None,
           avg_hours=310.0, meter_as_of=TODAY, processed_at=None, stored_days=0):
    return {
        "client": "cda", "unitId": unit, "machineName": "camion", "componentName": component,
        "componentNameNormalized": normalized or component, "lastSampleDate": _days_ago(days_ago).date(),
        "nSamples": 4, "asOfDate": TODAY, "daysSince": stored_days, "hoursSince": hours_since,
        "hoursSource": source if hours_since is not None else None,
        "hoursQuality": quality if hours_since is not None else "sin_dato",
        "hourmeterAtSample": None, "hourmeterNow": now, "meterAsOfDate": meter_as_of,
        "avgDaysBetweenSamples": 20.0, "avgHoursBetweenSamples": avg_hours,
        "processedAt": processed_at or pd.Timestamp.now(tz="UTC"),
    }


def _write_hours(tmp_path, rows, run=None):
    folder = tmp_path / "auxiliar" / "golden" / "cda"
    folder.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(rows)
    for column in ("hoursSince", "hourmeterAtSample", "hourmeterNow", "avgDaysBetweenSamples", "avgHoursBetweenSamples"):
        frame[column] = pd.array(frame[column].tolist(), dtype="Float64")
    frame.to_parquet(folder / "sampling_frequency.parquet", index=False)
    (folder / "hourmeter_run.json").write_text(
        json.dumps(run or {"client": "cda", "status": "ok", "manufacturers": ["CAT", "VOLVO"]}), encoding="utf-8")


def _world():
    """Oil rows and the matching hours rows (the same pairs, as the pipeline would write them)."""
    oil = [
        _oil("ACC1", "motor", 36), _oil("ACC1", "mando final izquierdo", 51, normalized="mando final"),
        _oil("ACC2", "motor", 25), _oil("ACC2", "transmision", 40),
        _oil("ACC3", "motor", 10),                                        # sampled, the meter gives no hours
        _oil("ACC4", "motor", 12),                                        # hours are an estimate
    ]
    hours = [
        _hours("ACC1", "motor", 36, 353.0),                               # 141 % of 250 h
        _hours("ACC1", "mando final izquierdo", 51, 600.0, normalized="mando final"),    # 60 % of 1000 h
        _hours("ACC2", "motor", 25, 203.0),                               # 81 % of 250 h
        _hours("ACC2", "transmision", 40, 100.0, quality="baja", source="oil_report"),   # an estimate from the report
        _hours("ACC3", "motor", 10, None),                                # sin horómetro
        _hours("ACC4", "motor", 12, 120.0, quality="baja"),               # an estimate
    ]
    return pd.DataFrame(oil), hours


@pytest.fixture
def panel(monkeypatch, tmp_path):
    from dashboard.components import oil_frequency as f

    oil, hours = _world()
    _write_hours(tmp_path, hours)
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(f, "get_settings", lambda: type("S", (), {"get_classified_reports_path": staticmethod(
        lambda client: type("P", (), {"exists": lambda self: True})())})())
    monkeypatch.setattr(f, "load_oil_classified", lambda client: oil.copy())
    f.tmp_path = tmp_path            # the tests that change the file reach the folder through the panel
    return f


def _data(panel, mode, site=None, **kwargs):
    return panel.build_frequency_data("cda", site, "camion", today=TODAY, mode=mode, **kwargs)


def _row(data, unit, component):
    return next(r for r in data["rows"] if r["unit_id"] == unit and r["component"] == component)


def _unit(data, unit_id):
    return next(u for u in data["units"] if u["unit_id"] == unit_id)


def _unit_bodies(block):
    return [c for c in walk(block) if type(c).__name__ == "Tbody" and getattr(c, "className", "") == "oil-unit"]


def _detail_rows(body):
    table = [c for c in walk(body.children[1]) if type(c).__name__ == "Table"][0]
    return [c for c in table.children if type(c).__name__ == "Tbody"][0].children


def _cells(row):
    return [text_of(c) for c in row.children if type(c).__name__ in ("Th", "Td")]


def _detail_of(panel, data, unit):
    block, _, _ = panel.render_frequency_table(data, None)
    body = next(b for b in _unit_bodies(block) if text_of(b.children[0].children[1]) == unit)
    return {_cells(r)[0]: _cells(r) for r in _detail_rows(body)}


# ---------------------------------------------------------------------------------------------
# The toggle
# ---------------------------------------------------------------------------------------------

def test_the_toggle_sits_above_the_title_opens_on_dias_and_exposes_aria_pressed():
    from dashboard.tabs.tab_frequency import create_frequency_tab

    layout = create_frequency_tab()
    nodes = list(walk(layout))
    toggle = next(c for c in nodes if getattr(c, "className", "") == "oil-mode-bar")
    title = next(c for c in nodes if type(c).__name__ == "H3")
    assert nodes.index(toggle) < nodes.index(title)                                  # above the title
    assert text_of(toggle).startswith("Medir en")
    days, hours = [c for c in walk(toggle) if type(c).__name__ == "Button"]
    assert (text_of(days), text_of(hours)) == ("Días", "Horas")
    assert days.to_plotly_json()["props"]["aria-pressed"] == "true"                   # Días by default
    assert hours.to_plotly_json()["props"]["aria-pressed"] == "false"
    group = next(c for c in walk(toggle) if getattr(c, "role", None) == "group")
    assert group.to_plotly_json()["props"]["aria-labelledby"] == "freq-mode-label"
    store = next(c for c in nodes if getattr(c, "id", None) == "freq-mode")
    assert store.data == "days"                                                       # and it is not persisted
    assert getattr(store, "storage_type", "memory") == "memory"
    # the page and its title keep the Preview pill
    assert "Preview" in text_of(title) or any(getattr(c, "className", "") == "oil-preview-pill" for c in walk(title))


def test_the_mode_only_becomes_horas_for_a_client_that_has_hours(panel):
    from dashboard.components.oil_frequency import next_mode

    assert next_mode("freq-mode-hours", "days", True) == "hours"
    assert next_mode("freq-mode-hours", "days", False) == "days"          # a disabled button never gets here; if it does
    assert next_mode("freq-mode-days", "hours", True) == "days"
    assert next_mode(None, "hours", True) == "hours"                      # a client change keeps Horas when it can
    assert next_mode(None, "hours", False) == "days"                      # ... and otherwise goes back to Días
    assert next_mode(None, None, True) == "days"                          # a page that just opened


def test_horas_is_available_only_with_the_file_and_at_least_one_hoursSince(panel, tmp_path):
    assert panel.hours_overview("cda")["available"] is True
    assert panel.hours_overview("nobody")["available"] is False           # no file for that client
    assert panel.hours_overview("")["available"] is False
    _write_hours(tmp_path, [_hours("ACC1", "motor", 36, None)])           # a file, but not a single hoursSince
    assert panel.hours_overview("cda")["available"] is False
    assert panel.build_frequency_data("cda", None, "camion", today=TODAY, mode="hours")["mode"] == "days"


def test_without_the_file_dias_keeps_its_own_calculation(monkeypatch, tmp_path):
    """Rollout safety: the pipeline has not produced the file yet -> the panel is what it was."""
    from dashboard.components import oil_frequency as f

    oil, _ = _world()
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(f, "get_settings", lambda: type("S", (), {"get_classified_reports_path": staticmethod(
        lambda client: type("P", (), {"exists": lambda self: True})())})())
    monkeypatch.setattr(f, "load_oil_classified", lambda client: oil.copy())
    data = f.build_frequency_data("cda", None, "camion", today=TODAY, mode="hours")
    assert data["mode"] == "days" and data["hours"]["available"] is False
    assert _row(data, "ACC1", "motor")["days_since"] == 36 and _row(data, "ACC1", "motor")["status"] == "solicitar"


def test_the_options_follow_the_mode():
    from dashboard.tabs.tab_frequency import group_options, status_options

    assert [o["label"] for o in group_options("days")] == ["Todas", "Cada 15 días", "Cada 30 días", "Cada 60 días"]
    assert [o["label"] for o in group_options("hours")] == ["Todas", "Cada 250 h", "Cada 500 h", "Cada 1000 h"]
    assert [o["label"] for o in status_options("days")] == [
        "Todos los estados", "Solicitar muestra", "Próxima a vencer", "Al día", "Sin muestra"]
    assert [o["label"] for o in status_options("hours")] == [
        "Todos los estados", "Solicitar muestra", "Próxima a vencer", "Al día", "Sin muestra", "Sin horómetro"]


def test_the_mode_buttons_remember_the_open_units_and_the_script_puts_them_back():
    from dashboard.tabs.tab_frequency import create_frequency_tab

    buttons = [c for c in walk(create_frequency_tab()) if getattr(c, "id", None) in ("freq-mode-days", "freq-mode-hours")]
    for button in buttons:
        props = button.to_plotly_json()["props"]
        assert props["data-oil-keep-expanded"] == "freq-table-container" and props["type"] == "button"
    script = (ROOT / "dashboard" / "assets" / "oil_expandable_rows.js").read_text(encoding="utf-8")
    for attribute in ("data-oil-keep-expanded", "data-oil-mode-target", "data-oil-mode", "aria-pressed"):
        assert attribute in script


def test_switching_the_mode_keeps_the_page_and_a_filter_change_goes_back_to_page_one():
    view = {"sort": {"col": "late", "dir": "asc"}, "page": 3, "rev": "a", "expanded": False}
    kept = next_view(view, {"kind": "data", "rev": "b", "keep": True}, total_rows=200, first_dirs={})
    assert (kept["page"], kept["sort"], kept["rev"]) == (3, view["sort"], "b")
    clamped = next_view(view, {"kind": "data", "rev": "c", "keep": True}, total_rows=50, first_dirs={})
    assert clamped["page"] == 1                                             # 50 rows = 2 pages: the last one
    fresh = next_view(view, {"kind": "data", "rev": "d"}, total_rows=200, first_dirs={})
    assert fresh["page"] == 0 and fresh["sort"] == view["sort"]


# ---------------------------------------------------------------------------------------------
# One source, the same rows
# ---------------------------------------------------------------------------------------------

def test_both_modes_list_the_same_units_and_components_for_the_same_filters(panel):
    days, hours = _data(panel, "days"), _data(panel, "hours")
    pairs = lambda data: sorted((r["unit_id"], r["component"]) for r in data["rows"])
    assert pairs(days) == pairs(hours) and len(pairs(days)) > 0
    assert sorted(u["unit_id"] for u in days["units"]) == sorted(u["unit_id"] for u in hours["units"])
    for filters in ({"component": "motor"}, {"group": "A"}, {"site": "Mina"}):
        assert (sorted((r["unit_id"], r["component"]) for r in _data(panel, "days", **filters)["rows"])
                == sorted((r["unit_id"], r["component"]) for r in _data(panel, "hours", **filters)["rows"]))
    assert (days["mode"], hours["mode"]) == ("days", "hours")


def test_dias_is_counted_from_the_sample_date_to_today_not_from_the_stored_days(panel, tmp_path):
    oil, hours = _world()
    hours[0]["daysSince"] = 999                                           # whatever the file says, today decides
    _write_hours(tmp_path, hours)
    data = _data(panel, "days")
    assert _row(data, "ACC1", "motor")["days_since"] == 36
    assert _row(data, "ACC1", "motor")["status"] == "solicitar"           # 36 days in a 15-day group


def test_dias_is_the_same_with_and_without_the_file(panel, tmp_path):
    with_file = _data(panel, "days")
    (tmp_path / "auxiliar" / "golden" / "cda" / "sampling_frequency.parquet").unlink()
    without = _data(panel, "days")
    keys = ("unit_id", "component", "group", "group_days", "last_sample", "days_since", "interval_pct", "due_date",
            "days_to_due", "status")
    pick = lambda data: sorted(tuple(r[k] for k in keys) for r in data["rows"] if r["status"] != "sin_muestra")
    assert pick(with_file) == pick(without) and with_file["counts"] == without["counts"]


# ---------------------------------------------------------------------------------------------
# The hours arithmetic (spec examples)
# ---------------------------------------------------------------------------------------------

def test_a_motor_of_250_h_with_353_hours_is_141_percent_and_overdue_by_103_h(panel):
    data = _data(panel, "hours")
    row = _row(data, "ACC1", "motor")
    assert row["status"] == "solicitar" and int(row["interval_pct"]) == 141
    cells = _detail_of(panel, data, "ACC1")["Motor"]
    assert "141 %" in cells[4] and "Vencida hace 103 h" in cells[6] and cells[8] == "Solicitar muestra"


def test_a_motor_with_203_hours_is_81_percent_and_due_in_47_h(panel):
    data = _data(panel, "hours")
    assert _row(data, "ACC2", "motor")["status"] == "proxima"
    cells = _detail_of(panel, data, "ACC2")["Motor"]
    assert "81 %" in cells[4] and "Vence en 47 h" in cells[6] and cells[8] == "Próxima a vencer"


def test_horometro_limite_is_the_current_meter_minus_the_hours_operated_plus_the_interval(panel):
    data = _data(panel, "hours")
    assert _row(data, "ACC1", "motor")["hourmeter_limit"] == 5120 - 353 + 250
    assert _detail_of(panel, data, "ACC1")["Motor"][5] == "5.017 h"


def test_the_thresholds_are_the_same_as_in_days(panel):
    config = sf.load_config()
    assert [sf.classify_interval(pct, config) for pct in (79.9, 80, 99.9, 100)] == ["al_dia", "proxima", "proxima", "solicitar"]


def test_hours_are_whole_numbers_with_a_dot_for_thousands():
    assert [sf.format_hours(v) for v in (1234, 5017, 0.4, 352.6, 999.5, None)] == [
        "1.234 h", "5.017 h", "0 h", "353 h", "1.000 h", "—"]
    assert sf.format_number(1234567) == "1.234.567"
    assert sf.round_half_up(102.5) == 103 and sf.round_half_up(-102.5) == -102


def test_a_fraction_of_an_hour_left_is_one_hour_not_now(panel):
    assert [sf.hours_to_whole(v) for v in (47.0, 0.4, 0.5, 0.0, -0.3, -102.6)] == [47, 1, 1, 0, 0, -103]
    assert [panel.vencimiento_hours_text(v) for v in (47.0, 0.4, 0.0, -0.3, -102.6, None)] == [
        "Vence en 47 h", "Vence en 1 h", "Vence ahora", "Vence ahora", "Vencida hace 103 h", "—"]


# ---------------------------------------------------------------------------------------------
# Estimates and "Sin horómetro"
# ---------------------------------------------------------------------------------------------

def test_a_low_quality_value_shows_the_approximation_sign(panel):
    cells = _detail_of(panel, _data(panel, "hours"), "ACC4")["Motor"]
    assert "≈ 120 h" in cells[3] and cells[8] == "Al día"
    assert "informe" not in cells[3]
    assert "≈" not in _detail_of(panel, _data(panel, "hours"), "ACC1")["Motor"][3]


def test_a_value_from_the_oil_report_shows_the_sign_and_informe_under_the_hours(panel):
    cells = _detail_of(panel, _data(panel, "hours"), "ACC2")[panel.component_label("transmision")]
    assert "≈ 100 h" in cells[3] and "40 d · informe" in cells[3]
    assert cells[3].index("100 h") < cells[3].index("40 d")                  # the days are the line below


def test_the_hours_cell_has_the_days_below_it(panel):
    cells = _detail_of(panel, _data(panel, "hours"), "ACC1")["Motor"]
    assert cells[3] == "353 h 36 d"


def test_a_component_with_a_sample_and_no_hours_is_sin_horometro_not_days(panel):
    data = _data(panel, "hours")
    row = _row(data, "ACC3", "motor")
    assert row["status"] == "sin_horometro" and row["hours_since"] is None
    cells = _detail_of(panel, data, "ACC3")["Motor"]
    assert cells[8] == "Sin horómetro"
    assert cells[3] == cells[4] == cells[5] == cells[6] == "—"               # a dash in every hour column
    assert "10" not in "".join(cells[3:7])                                   # and the 10 days are not shown instead


def test_sin_horometro_is_not_overdue_nor_close_nor_up_to_date_and_no_tile_counts_it(panel):
    data = _data(panel, "hours")
    counts = data["counts"]
    assert counts["sin_horometro"] == 1
    # ACC1 motor (overdue), ACC2 motor (due soon), ACC1 mando final + ACC2 transmision + ACC4 motor (up to date)
    assert (counts["solicitar"], counts["proxima"], counts["al_dia"]) == (1, 1, 3)
    assert data["total"] == sum(counts.values())
    tiles = panel.render_kpis(data)
    values = [text_of(c) for c in walk(tiles) if getattr(c, "className", "") == "kpi-value"]
    captions = [text_of(c) for c in walk(tiles) if getattr(c, "className", "") == "kpi-caption"]
    evaluable = counts["solicitar"] + counts["proxima"] + counts["al_dia"]        # 5: not the sin_muestra / sin_horometro rows
    assert evaluable < data["total"]
    assert len(values) == 4 and sum(int(v) for v in values[1:]) == evaluable
    assert captions[1:] == [f"de {evaluable} componentes"] * 3
    assert "Sin historial" not in text_of(tiles)


def test_sin_horometro_ranks_like_sin_muestra_in_the_unit_estado(panel):
    unit = _unit(_data(panel, "hours", component="motor"), "ACC3")
    assert unit["status"] == "sin_horometro" and unit["sin_horometro"] == 1 and unit["solicitar"] == 0
    assert sf.urgency_rank("sin_horometro") == sf.urgency_rank("sin_muestra") < sf.urgency_rank("proxima")
    assert unit["late_component"] is None                                    # nothing to measure
    assert unit["latest_sample"] is not None                                 # but it was sampled


def test_the_estado_filter_can_pick_sin_horometro_in_horas(panel):
    data = _data(panel, "hours", status="sin_horometro")
    assert [(r["unit_id"], r["component"]) for r in data["rows"]] == [("ACC3", "motor")]
    assert data["counts"]["sin_horometro"] == 1 and data["n_units"] == 1


# ---------------------------------------------------------------------------------------------
# The page in Horas
# ---------------------------------------------------------------------------------------------

def test_the_criteria_card_names_the_groups_in_hours_with_the_historical_average_in_hours(panel):
    rendered = text_of(panel.render_criteria_card(_data(panel, "hours")))
    for expected in ("Cada 250 h", "Cada 500 h", "Cada 1000 h", "promedio histórico 310 h", "Criterios de Criticidad"):
        assert expected in rendered
    assert "días" not in rendered.replace("Intervalo por componente; ajustable con el promedio histórico real entre muestras.", "")


def test_the_unit_list_speaks_hours_in_mas_atrasado_and_muestra_mas_reciente(panel):
    data = _data(panel, "hours")
    block, note, chip = panel.render_frequency_table(data, None)
    rows = {text_of(b.children[0].children[1]): _cells(b.children[0]) for b in _unit_bodies(block)}
    acc1 = rows["ACC1"]
    assert acc1[2] == "Solicitar muestra" and acc1[4] == "Motor · vencida hace 103 h"
    assert acc1[5] == f"{_days_ago(36).date()} · hace 36 d 353 h operadas"
    assert rows["ACC4"][4].startswith("Motor ·") and "≈" in rows["ACC4"][5]            # an estimate says so
    assert rows["ACC3"][5].endswith("Sin horómetro")
    assert rows["ACC3"][4] == "—"                                                      # nothing to be late at: a dash


def test_a_stale_meter_replaces_the_hours_operated_by_the_meters_date(panel, tmp_path):
    oil, hours = _world()
    for row in hours:
        if row["unitId"] == "ACC1":
            row["meterAsOfDate"] = TODAY - timedelta(days=12)                   # more than the 7 days of meterStaleDays
    _write_hours(tmp_path, hours)
    block, _, _ = panel.render_frequency_table(_data(panel, "hours"), None)
    rows = {text_of(b.children[0].children[1]): _cells(b.children[0]) for b in _unit_bodies(block)}
    assert rows["ACC1"][5].endswith(f"Horómetro al {TODAY - timedelta(days=12)}") and "h operadas" not in rows["ACC1"][5]
    assert "h operadas" in rows["ACC2"][5]


def test_the_detail_columns_become_horas_and_horometro_limite_and_criticidad_reads_the_hours(panel):
    data = _data(panel, "hours")
    block, _, _ = panel.render_frequency_table(data, None)
    body = next(b for b in _unit_bodies(block) if text_of(b.children[0].children[1]) == "ACC1")
    heads = [text_of(th) for th in walk(body.children[1]) if type(th).__name__ == "Th" and getattr(th, "scope", "") == "col"]
    assert heads == ["Componente", "Criticidad", "Última Muestra", "Horas", "Intervalo Consumido",
                     "Horómetro Límite", "Vencimiento", "Promedio", "Estado"]
    cells = _detail_of(panel, data, "ACC1")
    assert cells["Motor"][1] == "250 h" and cells["Mando Final Izquierdo"][1] == "1000 h"
    assert cells["Motor"][7] == "310 h"                                                # Promedio, in hours
    days_heads = [text_of(th) for th in walk(panel.render_frequency_table(_data(panel, "days"), None)[0])
                  if type(th).__name__ == "Th" and getattr(th, "scope", "") == "col"]
    assert "Días" in days_heads and "Fecha Límite" in days_heads and "Horas" not in days_heads


def test_the_stacked_bar_also_spells_out_the_components_without_a_meter(panel):
    unit = _unit(_data(panel, "hours"), "ACC3")
    label = panel._stack(unit).to_plotly_json()["props"]["aria-label"]
    assert "Sin horómetro: 1" in label


def test_the_freshness_line_adds_the_meter_date_in_horas_only(panel):
    days, hours = _data(panel, "days"), _data(panel, "hours")
    assert panel.freshness_text(days) == "Datos al 2026-11-22 (último reporte validado)"
    assert panel.freshness_text(hours) == (
        f"Datos al 2026-11-22 (último reporte validado). Horas según el horómetro del equipo, al {TODAY}.")


def test_the_estimate_note_shows_when_the_data_was_processed_in_horas_and_never_in_dias(panel, tmp_path):
    stamp = pd.Timestamp("2026-11-23 15:30", tz="UTC")                         # 12:30 in Santiago
    oil, hours = _world()
    for row in hours:
        row["processedAt"] = stamp
    _write_hours(tmp_path, hours)
    notes = text_of(panel.hours_notes(_data(panel, "hours")))
    assert "Las horas son una estimación basada en los últimos datos procesados (2026-11-23 12:30)." in notes
    assert panel.hours_notes(_data(panel, "days")) == []


def test_old_hours_data_or_a_failed_run_shows_the_stale_notice(panel, tmp_path):
    notice = "Datos de horas con más de 48 horas de antigüedad"
    assert notice not in text_of(panel.hours_notes(_data(panel, "hours")))                 # processed just now

    oil, hours = _world()
    old = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=49)
    for row in hours:
        row["processedAt"] = old
    _write_hours(tmp_path, hours)
    assert notice in text_of(panel.hours_notes(_data(panel, "hours")))
    assert panel.hours_notes(_data(panel, "days")) == []                                    # Días says nothing about hours

    for row in hours:
        row["processedAt"] = pd.Timestamp.now(tz="UTC")
    _write_hours(tmp_path, hours, run={"client": "cda", "status": "error", "errors": ["boom"]})
    assert notice in text_of(panel.hours_notes(_data(panel, "hours")))                      # the last run failed


def test_the_stale_threshold_is_configurable(monkeypatch, panel, tmp_path):
    oil, hours = _world()
    for row in hours:
        row["processedAt"] = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=10)
    _write_hours(tmp_path, hours)
    config = sf.parse_config({"groups": {"A": {"days": 15, "hours": 250}}, "mapping": {"camion": {"motor": "A"}},
                              "hours_data": {"stale_after_hours": 6}})
    assert config.stale_hours == 6
    monkeypatch.setattr(sf, "load_config", lambda path=None: config)
    notice = "Datos de horas con más de 6 horas de antigüedad"
    assert notice in text_of(panel.hours_notes(_data(panel, "hours")))


def test_the_meter_chip_names_the_client_the_manufacturers_and_the_date(panel):
    overview = _data(panel, "hours")["hours"]
    assert overview["manufacturers"] == ["CAT", "VOLVO"]
    assert text_of(panel.meter_chip("cda", overview)) == f"Horómetro CDA · CAT · VOLVO al {TODAY}"
    assert panel.meter_chip("cda", {"meter_as_of": None}) is None


def test_the_footnote_explains_the_hours_in_horas_only(panel):
    from src.i18n import t

    horas, dias = t("frequency.nota_al_pie_horas"), t("frequency.nota_al_pie")
    for word in ("Horas:", "≈", "informe", "Horómetro Límite", "últimos datos de horómetro procesados"):
        assert word in horas
    assert "Horómetro Límite" not in dias and "≈" not in dias


# ---------------------------------------------------------------------------------------------
# Intervals and overrides (the configuration)
# ---------------------------------------------------------------------------------------------

def _config(overrides=None):
    return sf.parse_config({
        "groups": {"A": {"days": 15, "hours": 250}, "B": {"days": 30, "hours": 500}, "C": {"days": 60, "hours": 1000}},
        "mapping": {"camion": {"motor diesel": "A", "motor": "A", "transmision": "B"}, "pala": {"motor": "A"}},
        "overrides": overrides or [],
    })


def test_each_group_holds_both_intervals_and_no_shipped_override_replaces_an_interval():
    config = sf.load_config()
    assert [(g.days, g.hours) for g in config.ordered_groups()] == [(15, 250), (30, 500), (60, 1000)]
    # the shipped overrides only pick a group (ENEX's two hydraulic systems); none changes an interval
    assert all(o.group and o.days is None and o.hours is None for o in config.overrides)
    assert config.has_hours and config.stale_hours == 48
    assert [(g.key, g.hours) for g in config.ordered_groups("hours")] == [("A", 250), ("B", 500), ("C", 1000)]


def test_an_override_changes_only_the_rows_it_names():
    config = _config([{"machineName": "camion", "componentNormalized": "motor diesel", "hours": 125}])
    assert config.interval_for("A", "cda", "camion", "motor diesel") == (15, 125)       # the override: hours only
    assert config.interval_for("A", "cda", "camion", "motor") == (15, 250)              # another component
    assert config.interval_for("A", "cda", "pala", "motor diesel") == (15, 250)         # another machine type
    assert config.interval_for("B", "cda", "camion", "transmision") == (30, 500)


def test_the_most_specific_override_wins_and_ties_go_to_the_last_listed():
    config = _config([
        {"componentNormalized": "motor diesel", "days": 20, "hours": 200},
        {"machineName": "camion", "componentNormalized": "motor diesel", "hours": 125},
        {"client": "emin", "machineName": "camion", "componentNormalized": "motor diesel", "hours": 100},
        {"componentNormalized": "motor diesel", "days": 21},
    ])
    assert config.interval_for("A", "emin", "camion", "motor diesel") == (21, 100)      # client+machine+component, then ...
    assert config.interval_for("A", "cda", "camion", "motor diesel") == (21, 125)       # machine+component beats component
    assert config.interval_for("A", "cda", "pala", "motor diesel") == (21, 200)         # component alone; the last tie wins days
    assert config.interval_for("A", "cda", "camion", "motor") == (15, 250)


def test_an_override_names_are_matched_ignoring_case_and_accents():
    config = _config([{"client": "CDA", "machineName": "Camión", "componentNormalized": "Motor Diesel", "days": 10}])
    assert config.interval_for("A", "cda", "camion", "motor diesel")[0] == 10


@pytest.mark.parametrize("overrides", [
    "x", [5], [{"days": 10}], [{"machineName": "camion"}], [{"machineName": "camion", "days": 0}],
    [{"machineName": "camion", "hours": "mucho"}], [{"machineName": "camion", "days": 10, "dias": 3}],
])
def test_a_malformed_override_is_reported(overrides):
    with pytest.raises(sf.FrequencyConfigError):
        _config(overrides)


def test_a_group_with_hours_means_all_groups_have_them():
    with pytest.raises(sf.FrequencyConfigError):
        sf.parse_config({"groups": {"A": {"days": 15, "hours": 250}, "B": {"days": 30}}, "mapping": {}})
    days_only = sf.parse_config({"groups": {"A": {"days": 15}}, "mapping": {}})
    assert not days_only.has_hours                                           # a file from before the hours: Horas is off


def test_an_override_changes_the_rows_of_the_panel_in_both_bases(panel, monkeypatch):
    config = sf.parse_config({
        "groups": {"A": {"days": 15, "hours": 250}, "B": {"days": 30, "hours": 500}, "C": {"days": 60, "hours": 1000}},
        "mapping": {"camion": {"motor": "A", "transmision": "B", "mando final": "C"}},
        "overrides": [{"machineName": "camion", "componentNormalized": "motor", "days": 40, "hours": 125}],
    })
    monkeypatch.setattr(sf, "load_config", lambda path=None: config)
    hours = _data(panel, "hours")
    assert _row(hours, "ACC1", "motor")["group_hours"] == 125 and _row(hours, "ACC1", "motor")["status"] == "solicitar"
    assert int(_row(hours, "ACC1", "motor")["interval_pct"]) == 282                       # 353 / 125
    assert _row(hours, "ACC2", "transmision")["group_hours"] == 500                       # untouched
    assert _detail_of(panel, hours, "ACC1")["Motor"][1] == "125 h"
    days = _data(panel, "days")
    assert _row(days, "ACC1", "motor")["group_days"] == 40 and _row(days, "ACC1", "motor")["status"] == "proxima"   # 36 / 40 = 90 %
    assert _row(days, "ACC1", "mando final izquierdo")["group_days"] == 60


def test_the_shipped_configuration_has_the_three_groups_in_both_units_and_valid_hours_data_settings():
    config = sf.load_config()
    assert config.groups["A"].hours == 250 and config.groups["B"].hours == 500 and config.groups["C"].hours == 1000
    raw = (ROOT / "config" / "sampling_frequency.yaml").read_text(encoding="utf-8")
    assert "stale_after_hours: 48" in raw


# ---------------------------------------------------------------------------------------------
# The reader
# ---------------------------------------------------------------------------------------------

def test_the_reader_returns_none_without_a_usable_file(tmp_path, monkeypatch):
    from src.data.hourmeter_reader import load_hours

    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    assert load_hours("cda") is None and load_hours(None) is None
    folder = tmp_path / "auxiliar" / "golden" / "cda"
    folder.mkdir(parents=True)
    (folder / "sampling_frequency.parquet").write_bytes(b"not a parquet file")
    assert load_hours("cda") is None                                          # unreadable: not offered, no crash
    pd.DataFrame({"unitId": ["A"]}).to_parquet(folder / "sampling_frequency.parquet")
    assert load_hours("cda") is None                                          # without its columns


def test_the_reader_exposes_when_and_from_what_the_hours_were_made(tmp_path, monkeypatch):
    from src.data.hourmeter_reader import load_hours

    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    stamp = pd.Timestamp("2026-11-20 10:00", tz="UTC")
    _, rows = _world()
    for row in rows:
        row["processedAt"] = stamp
    _write_hours(tmp_path, rows)
    data = load_hours("cda")
    assert data.has_hours and data.processed_at == stamp.to_pydatetime() and data.meter_as_of == TODAY
    assert data.manufacturers == ("CAT", "VOLVO")
    assert data.is_stale(48, now=datetime(2026, 11, 22, 11, 0, tzinfo=timezone.utc)) is True        # 49 h
    assert data.is_stale(48, now=datetime(2026, 11, 22, 9, 0, tzinfo=timezone.utc)) is False        # 47 h
    assert data.meter_stale_days == 7                       # "cda" has no hour-meter block: the pipeline's default

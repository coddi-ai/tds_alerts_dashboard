"""Alertas (Spec 1, changes 1-3): one fixed colour per system, no legends on the two Vista General
bar charts, and the treemap on a full-width row above them.
"""

import logging

import pandas as pd
import pytest

from dashboard.components import alerts_charts
from dashboard.components.alerts_charts import (
    SISTEMA_COLORS,
    SYSTEM_COLOR_TABLE,
    UNMAPPED_SYSTEM_COLOR,
    create_alerts_per_unit_chart,
    create_alerts_per_week_chart,
    create_system_signal_treemap,
    system_color,
    system_display_colors,
    system_display_order,
    translate_system_label,
)
from dashboard.tabs.tab_alerts_general import create_layout as create_general_layout
from src.i18n import forced_language

# The spec's table: colour -> the values stored in today's data.
SPEC_TABLE = {
    "#257de0": ["motor", "Motor", "Sistema de Motor"],
    "#f47230": ["Frenos", "Sistema de Frenado"],
    "#00b894": ["Tren de Fuerza"],
    "#f2a600": ["Sistema Hidráulico"],
    "#ee7fac": ["Sistema Electrónico y Comunicaciones"],
    "#008a17": ["Implemento / Herramienta de Trabajo"],
    "#6a4ce2": ["Direccion", "Dirección"],
    "#ec4647": ["Equipo"],
    "#a0527a": ["Estación del Operador - Cabina"],
}
# The systems each client really stores today.
CLIENT_SYSTEMS = {
    "capstone": ["motor"],
    "cda": ["Motor", "Frenos", "Tren de Fuerza", "Direccion"],
    "emin": [
        "Sistema de Motor", "Tren de Fuerza", "Sistema de Frenado", "Equipo",
        "Sistema Electrónico y Comunicaciones", "Implemento / Herramienta de Trabajo",
        "Sistema Hidráulico", "Estación del Operador - Cabina",
    ],
}


def _alerts(systems, repeat=2):
    rows = []
    for index, system in enumerate(systems):
        for n in range(repeat + index % 3):
            rows.append({
                "UnitId": f"U{index % 3}", "sistema": system, "subsistema": "Sub", "Trigger_Var": "sig",
                "Timestamp": pd.Timestamp("2026-07-06 12:00") + pd.Timedelta(days=7 * (n % 2)),
            })
    return pd.DataFrame(rows)


def _bar_colors(figure):
    """{system name: its (single) colour} of the bar traces that carry a system."""
    out = {}
    for trace in figure.data:
        if trace.type == "bar" and not str(trace.name).startswith("Otras"):
            color = trace.marker.color
            out[trace.name] = color if isinstance(color, str) else color[0]
    return out


def _treemap_roots(figure):
    node = figure.data[0]
    return {label: color for label, parent, color in zip(node.labels, node.parents, node.marker.colors) if parent == ""}


# --------------------------------------------------------------------------- the table


def test_the_table_is_the_spec_table():
    assert {color: list(values) for _name, color, values in SYSTEM_COLOR_TABLE} == SPEC_TABLE
    for color, values in SPEC_TABLE.items():
        for stored in values:
            assert SISTEMA_COLORS[stored] == color
            assert system_color(stored) == color


@pytest.mark.parametrize("stored", ["MOTOR", "  motor ", "tren de fuerza", "TREN DE  FUERZA", "direccion", "DIRECCIÓN",
                                    "estacion del operador - cabina", "sistema hidraulico"])
def test_a_stored_value_matches_ignoring_case_accents_and_spacing(stored):
    assert system_color(stored) != UNMAPPED_SYSTEM_COLOR


def test_an_unknown_system_is_light_grey_and_logged_once(caplog):
    with caplog.at_level(logging.WARNING):
        assert system_color("Sistema Nuevo X") == UNMAPPED_SYSTEM_COLOR
        assert system_color("sistema nuevo x") == UNMAPPED_SYSTEM_COLOR
    logged = [record for record in caplog.records if "Sistema Nuevo X" in record.getMessage()]
    assert len(logged) == 1
    # Light grey, and not the neutral "Otras" bar's grey.
    assert UNMAPPED_SYSTEM_COLOR != alerts_charts.PARETO_OTHERS_COLOR


def test_a_missing_system_is_grey_without_a_warning(caplog):
    with caplog.at_level(logging.WARNING):
        assert system_color(None) == UNMAPPED_SYSTEM_COLOR
        assert system_color(float("nan")) == UNMAPPED_SYSTEM_COLOR
        assert system_color("") == UNMAPPED_SYSTEM_COLOR
    assert not caplog.records


def test_no_system_in_todays_data_is_drawn_unmapped_grey():
    for client, systems in CLIENT_SYSTEMS.items():
        for stored in systems:
            assert system_color(stored) != UNMAPPED_SYSTEM_COLOR, (client, stored)


# --------------------------------------------------------------------------- one colour everywhere


@pytest.mark.parametrize("client", sorted(CLIENT_SYSTEMS))
def test_a_system_has_the_same_colour_in_every_chart(client):
    alerts = _alerts(CLIENT_SYSTEMS[client])
    unit = _bar_colors(create_alerts_per_unit_chart(alerts))
    week = _bar_colors(create_alerts_per_week_chart(alerts))
    roots = _treemap_roots(create_system_signal_treemap(alerts))
    expected = {translate_system_label(stored): system_color(stored) for stored in CLIENT_SYSTEMS[client]}
    assert unit == week == roots == expected


def test_the_colours_do_not_depend_on_the_language():
    alerts = _alerts(CLIENT_SYSTEMS["cda"])
    spanish = [system_color(stored) for stored in CLIENT_SYSTEMS["cda"]]
    with forced_language("en"):
        english_labels = system_display_colors(alerts["sistema"])
        english_unit = _bar_colors(create_alerts_per_unit_chart(alerts))
        english_roots = _treemap_roots(create_system_signal_treemap(alerts))
    # The labels are translated ("Powertrain"), the colours are the same.
    assert "Powertrain" in english_labels
    assert sorted(english_labels.values()) == sorted(spanish)
    assert sorted(english_unit.values()) == sorted(spanish) == sorted(english_roots.values())


def test_a_filter_or_selection_never_changes_a_colour():
    alerts = _alerts(CLIENT_SYSTEMS["emin"], repeat=3)
    full = _bar_colors(create_alerts_per_unit_chart(alerts))
    for kept in (["Equipo"], ["Sistema de Motor", "Sistema Hidráulico"], ["Estación del Operador - Cabina", "Tren de Fuerza"]):
        subset = alerts[alerts["sistema"].isin(kept)]
        for chart in (_bar_colors(create_alerts_per_unit_chart(subset)), _bar_colors(create_alerts_per_week_chart(subset)),
                      _treemap_roots(create_system_signal_treemap(subset))):
            assert all(full[name] == color for name, color in chart.items())
    # A selected unit fades the other bars, but the selected unit's bars keep the system colour.
    selected = create_alerts_per_unit_chart(alerts, selected_units=["U0"])
    for trace in selected.data:
        if trace.type == "bar" and not trace.name.startswith("Otras"):
            assert dict(zip(trace.x, trace.marker.color))["U0"] == full[trace.name]
    # A selected week and a selected system keep the colours as well.
    assert _bar_colors(create_alerts_per_week_chart(alerts, selected_week="2026-07-06")) == full
    # In the treemap the selected system keeps its colour (the others fade back into tints of theirs).
    selected_roots = _treemap_roots(create_system_signal_treemap(alerts, selected_system="Equipo"))
    assert selected_roots["Equipo"] == full["Equipo"]


def test_treemap_cells_below_a_system_keep_their_lighter_tints():
    alerts = _alerts(["Sistema de Motor", "Equipo"])
    node = create_system_signal_treemap(alerts).data[0]
    colors = dict(zip(node.ids, node.marker.colors))
    for system_id, label in ((i, l) for i, l, p in zip(node.ids, node.labels, node.parents) if p == ""):
        assert colors[system_id] == system_color({"Sistema de Motor": "Sistema de Motor", "Equipo": "Equipo"}[label])
        children = [colors[i] for i, p in zip(node.ids, node.parents) if p.startswith(system_id) and p != ""]
        assert children and all(child != colors[system_id] for child in children)


def test_the_others_bar_stays_neutral_and_hatched():
    alerts = pd.DataFrame(
        [{"UnitId": f"U{i:02d}", "sistema": "motor"} for i in range(20) for _ in range(30 - i)]
    )
    figure = create_alerts_per_unit_chart(alerts)
    others = next(trace for trace in figure.data if trace.type == "bar" and str(trace.x[0]).startswith("Otras"))
    assert others.marker.color == alerts_charts.PARETO_OTHERS_COLOR
    assert others.marker.pattern.shape == "/"


# --------------------------------------------------------------------------- stacking order


def test_the_bar_charts_stack_the_systems_in_the_order_of_the_table():
    # Listed out of order on purpose; an unknown system goes last.
    systems = ["Equipo", "Sistema Raro", "Tren de Fuerza", "Sistema de Frenado", "Sistema de Motor", "Sistema Hidráulico"]
    alerts = _alerts(systems)
    expected = ["Sistema de Motor", "Sistema de Frenado", "Tren de fuerza", "Sistema Hidráulico", "Equipo", "Sistema Raro"]
    assert system_display_order(alerts["sistema"]) == expected
    assert [t.name for t in create_alerts_per_unit_chart(alerts).data if t.type == "bar" and t.name in expected] == expected
    assert [t.name for t in create_alerts_per_week_chart(alerts).data] == expected


def test_the_order_does_not_follow_the_counts():
    few_motor = pd.DataFrame([{"UnitId": "U1", "sistema": "Equipo"}] * 9 + [{"UnitId": "U1", "sistema": "Sistema de Motor"}])
    assert system_display_order(few_motor["sistema"]) == ["Sistema de Motor", "Equipo"]


# --------------------------------------------------------------------------- legends


def test_the_two_vista_general_bar_charts_have_no_legend():
    alerts = _alerts(CLIENT_SYSTEMS["emin"])
    assert create_alerts_per_unit_chart(alerts).layout.showlegend is False
    assert create_alerts_per_week_chart(alerts, show_legend=False).layout.showlegend is False


def test_hover_still_names_the_system_and_the_count():
    alerts = _alerts(CLIENT_SYSTEMS["cda"])
    for trace in create_alerts_per_unit_chart(alerts).data:
        if trace.type == "bar" and not trace.name.startswith("Otras"):
            assert "%{fullData.name}" in trace.hovertemplate and "%{y}" in trace.hovertemplate
    for trace in create_alerts_per_week_chart(alerts, show_legend=False).data:
        assert "%{fullData.name}" in trace.hovertemplate and "%{y}" in trace.hovertemplate


def test_the_weekly_chart_of_resumen_unidad_keeps_its_legend():
    alerts = _alerts(CLIENT_SYSTEMS["cda"])
    # Default: the Resumen > Unidad call passes no show_legend.
    assert create_alerts_per_week_chart(alerts).layout.showlegend is True
    # One system: nothing to tell apart, as before.
    assert create_alerts_per_week_chart(_alerts(["motor"])).layout.showlegend is False


def test_the_general_tab_callback_asks_for_no_legend_on_the_weekly_chart():
    import inspect

    from dashboard.callbacks import alerts_callbacks

    source = inspect.getsource(alerts_callbacks.update_general_tab)
    assert "show_legend=False" in source
    from dashboard.components import unit_summary_content

    assert "show_legend" not in inspect.getsource(unit_summary_content)


# --------------------------------------------------------------------------- layout


def _walk(component):
    yield component
    children = getattr(component, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            if hasattr(child, "children") or hasattr(child, "id"):
                yield from _walk(child)
    elif children is not None and (hasattr(children, "children") or hasattr(children, "id")):
        yield from _walk(children)


def _chart_rows(layout):
    """The rows that hold the three charts, each as the list of chart ids and column widths."""
    import dash_bootstrap_components as dbc

    charts = {"alerts-system-distribution-chart", "alerts-unit-distribution-chart", "alerts-month-distribution-chart"}
    rows = []
    for row in (c for c in _walk(layout) if isinstance(c, dbc.Row)):
        cols = [c for c in row.children if isinstance(c, dbc.Col)]
        found = [(next(g.id for g in _walk(col) if getattr(g, "id", None) in charts), col.lg) for col in cols
                 if any(getattr(g, "id", None) in charts for g in _walk(col))]
        if found:
            rows.append(found)
    return rows


def test_the_treemap_has_a_full_width_row_above_the_two_bar_charts():
    rows = _chart_rows(create_general_layout())
    assert rows == [
        [("alerts-system-distribution-chart", 12)],
        [("alerts-unit-distribution-chart", 6), ("alerts-month-distribution-chart", 6)],
    ]


def test_the_chart_ids_the_callbacks_use_are_unchanged():
    from dashboard.callbacks import alerts_callbacks

    ids = {getattr(c, "id", None) for c in _walk(create_general_layout())}
    assert {"alerts-unit-distribution-chart", "alerts-month-distribution-chart", "alerts-system-distribution-chart"} <= ids
    assert alerts_callbacks._chart_click_filter(
        "alerts-system-distribution-chart", {"points": [{"customdata": ["system", "Motor"]}]}
    ) == ("system", "Motor")

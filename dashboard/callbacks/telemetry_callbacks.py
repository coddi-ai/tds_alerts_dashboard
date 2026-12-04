"""Callbacks of Monitoreo: Telemetría on the telemetry health views (src/data/telemetry_health.py)."""

from src.i18n import current_language, t

from datetime import date

import pandas as pd
from dash import ALL, callback, Input, Output, State, ctx, html, dash_table
from dash.exceptions import PreventUpdate
import dash_bootstrap_components as dbc

from src.data.telemetry_health import load_health_snapshot
from dashboard.components import telemetry_health_view as health_view
from dashboard.components.telemetry_health_charts import LOADED_DAYS, VISIBLE_DAYS, build_evidence_figure
from dashboard.tabs.tab_telemetry_fleet import create_telemetry_fleet_layout
from dashboard.tabs.tab_telemetry_unit_detail import create_telemetry_unit_detail_layout
from dashboard.components.source_status import render_service_data_sources
from src.utils.logger import get_logger

logger = get_logger(__name__)


# --- Header and fleet view: telemetry health views (src/data/telemetry_health.py, D-112 of the ETL) ---

@callback(Output('telemetry-availability-notice', 'children'), Input('client-selector', 'value'))
def update_telemetry_availability(client):
    if not client:
        return html.Div()
    if not load_health_snapshot(client).available:
        return html.Div([
            dbc.Alert([
                html.I(className="fas fa-info-circle me-2"),
                t("telemetry_callbacks.no_hay_datos_de_telemetria_disponibles", str_client_upper=str(client).upper())
            ], color="info"),
        ])
    return html.Div()


@callback(Output('telemetry-source-status', 'children'), Input('client-selector', 'value'))
def update_telemetry_source_status(client):
    """The "Fuentes de Datos" button and popover of the page header."""
    if not client:
        return None
    return render_service_data_sources(client, "monitoring-telemetry")


@callback(
    Output('telemetry-reference-date', 'children'),
    [Input('telemetry-health-tabs', 'value'), Input('client-selector', 'value')],
)
def update_reference_date(active_tab, client):
    """"Datos hasta <día del snapshot>", and a badge when the client's feed is paused."""
    if not client:
        raise PreventUpdate
    snapshot = load_health_snapshot(client)
    day = health_view.data_until(snapshot)
    if day is None:
        return html.Small(t("telemetry_callbacks.sin_datos_de_referencia"), className="text-muted")
    children = [html.Span([t("telemetry_health.data_until"), " ", html.Strong(f"{day:%d-%m-%Y}")],
                          className="small text-muted")]
    if health_view.feed_paused(snapshot):
        children.append(dbc.Badge(t("telemetry_health.feed_paused"), color="warning", text_color="dark",
                                  pill=True, className="ms-2"))
    return html.Div(children, className="d-flex align-items-center")


@callback(Output('telemetry-health-tab-content', 'children'), Input('telemetry-health-tabs', 'value'))
def render_telemetry_health_tab(active_tab):
    if active_tab == 'fleet-overview':
        return create_telemetry_fleet_layout()
    if active_tab == 'unit-detail':
        return create_telemetry_unit_detail_layout()
    return html.Div(t("telemetry_callbacks.seleccion_invalida"))


def _priority_cards(counts: dict) -> dbc.Row:
    """How many units per review priority (mockup: "Revisar ahora", "Programar revisión"...)."""
    cards = []
    for priority in health_view.PRIORITIES:
        style = health_view.PRIORITY_STYLE[priority]
        border, background = style["card"]
        cards.append(dbc.Col(html.Div([
            html.Span(str(counts.get(priority, 0)), className="me-2",
                      style={"fontSize": "26px", "fontWeight": "700", "color": style["color"]}),
            html.Span(health_view.priority_card_text(priority), style={"fontSize": "14px"}),
        ], style={"border": f"1px solid {border}", "background": background, "borderRadius": "10px",
                  "padding": "12px 16px"}), xs=6, md=3))
    return dbc.Row(cards, className="g-2")


def _fleet_table(rows: list[dict], components: list[str]):
    """One table in review order: a cell stands out only when it needs attention (mockup "1 · Flota")."""
    if not rows:
        return dbc.Alert(t("telemetry_callbacks.no_hay_unidades_para_los_filtros"), color="info")
    data = [dict(row, why_cell=f"**{row['why']}**" + (f"  \n{row['since']}" if row['since'] else "")) for row in rows]
    columns = [
        {"name": t("alerts_general.filter_unit"), "id": "unit"},
        *[{"name": health_view.component_text(code), "id": code} for code in components],
        {"name": t("fleet_overview.col_status"), "id": "status"},
        {"name": t("telemetry_health.col_priority"), "id": "priority"},
        {"name": t("telemetry_health.col_explains"), "id": "why_cell", "presentation": "markdown"},
    ]
    data_conditional = []
    for status in health_view.STATUSES:
        label = health_view.status_text(status)
        for code in components:
            data_conditional.append({"if": {"filter_query": f'{{{code}}} = "{label}"', "column_id": code},
                                     **health_view.STATUS_CELL[status]})
        data_conditional.append({"if": {"filter_query": f'{{status}} = "{label}"', "column_id": "status"},
                                 **health_view.STATUS_SOLID[status], "fontWeight": "700"})
    for priority in health_view.PRIORITIES:
        style = health_view.PRIORITY_STYLE[priority]
        data_conditional.append({
            "if": {"filter_query": f'{{priority}} = "{health_view.priority_text(priority)}"', "column_id": "priority"},
            "color": style["color"], "fontWeight": style["fontWeight"], "borderLeft": f"4px solid {style['dot']}",
        })
    return dash_table.DataTable(
        id="telemetry-fleet-status-table",
        columns=columns,
        data=data,
        active_cell=None,
        cell_selectable=True,
        markdown_options={"html": False},
        sort_action="none",
        page_action="native",
        page_size=25,
        style_table={"overflowX": "auto"},
        style_header={'backgroundColor': '#343a40', 'color': 'white', 'fontWeight': 'bold',
                      'textAlign': 'center', 'fontSize': '12px'},
        style_cell={'textAlign': 'center', 'padding': '8px 10px', 'fontSize': '12px', 'minWidth': '88px',
                    'whiteSpace': 'normal', 'height': 'auto'},
        style_cell_conditional=[
            {"if": {"column_id": "unit"}, "textAlign": "left", "fontWeight": "700", "minWidth": "70px"},
            {"if": {"column_id": "priority"}, "textAlign": "left", "whiteSpace": "nowrap"},
            {"if": {"column_id": "why_cell"}, "textAlign": "left", "minWidth": "240px"},
        ],
        style_data_conditional=data_conditional,
        css=[{"selector": ".dash-cell.column-why_cell p", "rule": "margin: 0;"}],
    )


@callback(
    [
        Output('telemetry-fleet-table-container', 'children'),
        Output('telemetry-fleet-priority-cards', 'children'),
        Output('telemetry-fleet-subtitle', 'children'),
    ],
    [
        Input('telemetry-health-tabs', 'value'),
        Input('client-selector', 'value'),
        Input('telemetry-fleet-status-filter', 'value'),
    ],
)
def update_fleet_overview(active_tab, client, statuses):
    if active_tab != 'fleet-overview' or not client:
        raise PreventUpdate
    try:
        snapshot = load_health_snapshot(client)
        rows = health_view.fleet_rows(snapshot, statuses)
        subtitle = t("telemetry_health.fleet_subtitle", count=len(rows))
        return (_fleet_table(rows, health_view.fleet_components(snapshot)),
                _priority_cards(health_view.priority_counts(rows)), subtitle)
    except Exception as exc:
        logger.exception("Error en Vista de Flota: %s", exc)
        error = dbc.Alert(t("telemetry_callbacks.error_cargando_datos_de_telemetria", exc=exc), color="danger")
        return error, None, None


@callback(
    [
        Output('telemetry-health-tabs', 'value', allow_duplicate=True),
        Output('telemetry-navigation-state', 'data', allow_duplicate=True),
    ],
    [Input('telemetry-fleet-status-table', 'active_cell')],
    [State('telemetry-fleet-status-table', 'data'), State('telemetry-fleet-status-table', 'derived_viewport_data')],
    prevent_initial_call=True,
)
def navigate_from_fleet(active_cell, table_data, visible_data):
    """A click on a unit's row opens its detail; on a component cell, with that component chosen."""
    target = fleet_navigation_target(active_cell, visible_data or table_data)
    if target is None:
        raise PreventUpdate
    return 'unit-detail', target


def fleet_navigation_target(active_cell, rows) -> dict | None:
    if not active_cell or not rows:
        return None
    index = active_cell.get('row', 0)
    if index >= len(rows):
        return None
    row = rows[index]
    column = active_cell.get('column_id')
    component = column if column and f"_{column}" in row else row.get('_dominant_component')
    # `system` keeps the key the unit detail reads until it moves to components (phase 2).
    return {'unit': row.get('unit'), 'component': component, 'system': component, 'signal': None,
            'source': 'fleet_matrix'}



# --- Unit detail: unit -> components (30 days) -> functional groups (mockup "2 · Unidad") ---

def _triggered_id():
    """The id that fired the running callback; ``None`` when called outside one (tests)."""
    try:
        return ctx.triggered_id
    except Exception:
        return None


def _status_pill(status: str, text: str | None = None) -> html.Span:
    return html.Span(text or health_view.status_text(status), className="badge rounded-pill",
                     style={**health_view.STATUS_SOLID.get(status, {}), "fontSize": "13px", "padding": "6px 12px"})


def _priority_mark(priority: str) -> html.Span:
    style = health_view.PRIORITY_STYLE.get(priority, health_view.PRIORITY_STYLE["ROUTINE"])
    return html.Span([
        html.Span(style={"display": "inline-block", "width": "8px", "height": "8px", "borderRadius": "4px",
                         "background": style["dot"], "marginRight": "8px"}),
        html.Span(health_view.priority_text(priority), style={"color": style["color"], "fontWeight": style["fontWeight"]}),
    ], style={"whiteSpace": "nowrap"})


def _ai_note(by_ai: bool) -> list:
    notes = []
    if by_ai:
        notes.append(html.Small(t("telemetry_health.ai_disclaimer"), className="text-muted d-block"))
    if current_language() != "es":
        notes.append(html.Small(t("telemetry_health.ai_spanish_only"), className="text-muted d-block"))
    return notes


@callback(
    [Output('telemetry-detail-unit-selector', 'options'), Output('telemetry-detail-unit-selector', 'value')],
    [Input('telemetry-health-tabs', 'value'), Input('client-selector', 'value'), Input('telemetry-navigation-state', 'data')],
    State('telemetry-detail-unit-selector', 'value'),
)
def populate_unit_selector(active_tab, client, navigation_state, current_value):
    if active_tab != 'unit-detail' or not client:
        raise PreventUpdate
    options = health_view.unit_options(load_health_snapshot(client))
    values = [item['value'] for item in options]
    for candidate in ((navigation_state or {}).get('unit'), current_value):
        if candidate in values:
            return options, candidate
    return options, (values[0] if values else None)


@callback(
    [
        Output('telemetry-detail-unit-header', 'children'),
        Output('telemetry-detail-unit-why', 'children'),
        Output('telemetry-detail-strip-legend', 'children'),
    ],
    [Input('telemetry-detail-unit-selector', 'value'), Input('client-selector', 'value')],
)
def update_unit_summary(unit, client):
    """The unit's status and priority, why it is so (the unit's text) and what to review."""
    if not unit or not client:
        raise PreventUpdate
    snapshot = load_health_snapshot(client)
    summary = health_view.unit_summary(snapshot, unit)
    if summary is None:
        return html.Div(), dbc.Alert(t("telemetry_health.unit_not_found"), color="info"), None
    subtitle = summary["line"] + (f" · {summary['reason']}" if summary["reason"] else "")
    header = html.Div([
        html.Div([
            html.Span(unit, style={"fontSize": "26px", "fontWeight": "700"}),
            _status_pill(summary["status"]),
            _priority_mark(summary["priority"]),
        ], className="d-flex flex-wrap align-items-center gap-3"),
        html.Div(subtitle, className="text-muted small mt-1"),
    ])
    checks = health_view.unit_checks(snapshot, unit)
    body = [html.P(paragraph, className="mb-2") for paragraph in summary["text"].split("\n") if paragraph.strip()]
    if not body:
        body = [html.P(t("telemetry_health.why_no_text"), className="text-muted mb-2")]
    blocks = [html.H5(t("telemetry_health.why_title", status=health_view.status_text(summary["status"]).lower()),
                      className="mb-3"), *body]
    if checks:
        blocks.append(html.Div([
            html.Div(t("telemetry_health.checks_title"), className="small fw-bold text-uppercase text-muted mb-2"),
            *[html.Div([html.Span(item["where"], className="fw-semibold me-2"), html.Span(item["check"])],
                       className="mb-1") for item in checks],
        ], className="p-3 rounded mt-2 mb-2", style={"background": "#f4f6fb", "borderLeft": "4px solid #2563eb"}))
    blocks.extend(_ai_note(summary["by_ai"]))
    why = dbc.Card(dbc.CardBody(blocks), className="shadow-sm mb-4")
    legend = html.Div([
        html.Span([html.Span(style={"display": "inline-block", "width": "10px", "height": "10px",
                                    "background": health_view.STRIP_COLOR[status], "marginRight": "6px",
                                    "borderRadius": "2px"}), health_view.status_text(status)], className="ms-3")
        for status in health_view.STATUSES
    ])
    return header, why, legend


@callback(
    Output('telemetry-detail-component', 'data'),
    [
        Input('telemetry-detail-unit-selector', 'value'),
        Input({'type': 'telemetry-component-row', 'component': ALL}, 'n_clicks'),
    ],
    [State('client-selector', 'value'), State('telemetry-navigation-state', 'data')],
)
def choose_component(unit, _clicks, client, navigation_state):
    """A click on a component row chooses it; a new unit starts on the component asked by the fleet view,
    or the one that explains the unit's status."""
    trigger = ctx.triggered_id
    if isinstance(trigger, dict):
        if not (ctx.triggered and ctx.triggered[0].get('value')):
            raise PreventUpdate          # rows rendered again, not clicked
        return trigger.get('component')
    if not unit or not client:
        raise PreventUpdate
    snapshot = load_health_snapshot(client)
    rows = health_view.component_rows(snapshot, unit)
    navigation_state = navigation_state or {}
    requested = navigation_state.get('component') if navigation_state.get('unit') == unit else None
    summary = snapshot.units[snapshot.units['unit_id'].eq(unit)] if snapshot.available else pd.DataFrame()
    dominant = summary.iloc[0].get('dominant_component') if not summary.empty else None
    return health_view.default_component(rows, requested, dominant)


def _strip(cells) -> html.Div:
    return html.Div([
        html.Span(title=f"{day:%d-%m}: {health_view.status_text(status) if status else '—'}",
                  style={"display": "inline-block", "width": "9px", "height": "18px", "marginRight": "2px",
                         "borderRadius": "2px",
                         "background": health_view.STRIP_COLOR.get(status, health_view.STRIP_EMPTY)})
        for day, status in cells
    ], style={"whiteSpace": "nowrap"})


@callback(
    Output('telemetry-detail-components', 'children'),
    [Input('telemetry-detail-component', 'data'), Input('telemetry-detail-unit-selector', 'value')],
    State('client-selector', 'value'),
)
def render_components(component, unit, client):
    if not unit or not client:
        raise PreventUpdate
    snapshot = load_health_snapshot(client)
    rows = health_view.component_rows(snapshot, unit)
    if not rows:
        return dbc.Alert(t("telemetry_health.no_components"), color="info")
    days = health_view.timeline_days(snapshot)
    head = html.Thead(html.Tr([
        html.Th(t("telemetry_health.col_component")),
        html.Th(t("fleet_overview.col_status")),
        html.Th(t("telemetry_health.col_last_days", start=f"{days[0]:%d-%m}", end=f"{days[-1]:%d-%m}")),
        html.Th(t("telemetry_health.col_main_group")),
        html.Th(t("telemetry_health.col_priority")),
    ]), style={"background": "#343a40", "color": "#ffffff"})
    body = []
    for row in rows:
        chosen = row["component"] == component
        body.append(html.Tr([
            html.Td(row["name"], className="fw-semibold"),
            html.Td(_status_pill(row["status"])),
            html.Td(_strip(row["strip"])),
            html.Td(row["group"] or "—", className="" if row["group"] else "text-muted"),
            html.Td(_priority_mark(row["priority"])),
        ], id={'type': 'telemetry-component-row', 'component': row["component"]}, n_clicks=0,
            className="table-primary" if chosen else None, style={"cursor": "pointer"}))
    return html.Div(html.Table([head, html.Tbody(body)], className="table table-sm align-middle mb-0"),
                    style={"overflowX": "auto"})


@callback(
    [Output('telemetry-detail-groups', 'children'), Output('telemetry-detail-group', 'data')],
    [Input('telemetry-detail-component', 'data'), Input('telemetry-detail-unit-selector', 'value'),
     Input('telemetry-detail-groups-expanded', 'data')],
    [State('client-selector', 'value'), State('telemetry-navigation-state', 'data'),
     State('telemetry-detail-group', 'data')],
)
def render_groups(component, unit, expanded, client, navigation_state, current_group):
    """The functional groups of the chosen component, those out of normal first, and the component's text.
    The others (normal or without data) are behind a button."""
    if not unit or not client or not component:
        return None, None
    snapshot = load_health_snapshot(client)
    rows = health_view.group_rows(snapshot, unit, component)
    summary = health_view.component_summary(snapshot, unit, component)
    navigation_state = navigation_state or {}
    requested = navigation_state.get('group') if navigation_state.get('unit') == unit else None
    if _triggered_id() == 'telemetry-detail-groups-expanded':
        requested = current_group           # opening or closing the list keeps the chosen group
    chosen = health_view.default_group(rows, requested, summary["dominant_group"])
    is_open = expanded == {"unit": unit, "component": component}
    shown = health_view.visible_groups(rows, is_open, chosen)
    hidden = len(rows) - len(shown)
    blocks = [html.H5(t("telemetry_health.groups_title", component=health_view.component_text(component)),
                      className="mb-1"),
              html.Small(t("telemetry_health.groups_subtitle"), className="text-muted d-block mb-3")]
    if summary["text"]:      # the note on AI texts is shown once, under the unit's text
        blocks.append(html.P(summary["text"], className="mb-1"))
    if not rows:
        blocks.append(dbc.Alert(t("telemetry_health.no_groups"), color="info", className="mt-3"))
        return dbc.Card(dbc.CardBody(blocks), className="shadow-sm mb-4"), None
    columns = [
        {"name": t("telemetry_health.col_group"), "id": "name"},
        {"name": t("fleet_overview.col_status"), "id": "status"},
        {"name": t("telemetry_health.col_out_of_normal"), "id": "out"},
        {"name": t("telemetry_health.col_minutes_over"), "id": "minutes"},
        {"name": t("telemetry_health.col_priority"), "id": "priority"},
    ]
    # Row tint first: the later rules win, so the status cell keeps its own colors.
    conditional = [{"if": {"filter_query": f'{{status}} = "{health_view.status_text(status)}"'},
                    "backgroundColor": background} for status, background in (("ABNORMAL", "#fdf3f4"),
                                                                               ("WARNING", "#fffaf0"))]
    conditional += [{"if": {"filter_query": f'{{status}} = "{health_view.status_text(status)}"', "column_id": "status"},
                     **health_view.STATUS_SOLID[status], "fontWeight": "700"} for status in health_view.STATUSES]
    table = dash_table.DataTable(
        id="telemetry-detail-group-table",
        columns=columns,
        data=shown,
        row_selectable="single",
        selected_rows=[[r["group"] for r in shown].index(chosen)] if chosen in [r["group"] for r in shown] else [],
        sort_action="none",
        style_table={"overflowX": "auto"},
        style_header={"backgroundColor": "#343a40", "color": "white", "fontWeight": "bold", "textAlign": "center"},
        style_cell={"textAlign": "center", "padding": "8px 10px", "fontSize": "13px", "whiteSpace": "normal",
                    "height": "auto"},
        style_cell_conditional=[
            {"if": {"column_id": "name"}, "textAlign": "left", "fontWeight": "600"},
        ],
        style_data_conditional=conditional,
    )
    blocks.append(html.Div(table, className="mt-3"))
    if hidden or (is_open and len(rows) > len(health_view.visible_groups(rows, False, chosen))):
        label = (t("telemetry_health.groups_hide_others") if is_open else
                 t("telemetry_health.groups_show_other_one") if hidden == 1 else
                 t("telemetry_health.groups_show_others", count=hidden))
        blocks.append(dbc.Button(label, id="telemetry-detail-groups-toggle", color="link", size="sm",
                                 className="px-0 mt-1"))
    blocks.append(html.Small(t("telemetry_health.groups_footnote"), className="text-muted d-block mt-2"))
    return dbc.Card(dbc.CardBody(blocks), className="shadow-sm mb-4"), chosen


@callback(
    Output('telemetry-detail-groups-expanded', 'data'),
    Input('telemetry-detail-groups-toggle', 'n_clicks'),
    [State('telemetry-detail-unit-selector', 'value'), State('telemetry-detail-component', 'data'),
     State('telemetry-detail-groups-expanded', 'data')],
    prevent_initial_call=True,
)
def toggle_groups(clicks, unit, component, expanded):
    if not clicks:
        raise PreventUpdate
    here = {"unit": unit, "component": component}
    return None if expanded == here else here


@callback(
    Output('telemetry-detail-group', 'data', allow_duplicate=True),
    Input('telemetry-detail-group-table', 'selected_rows'),
    State('telemetry-detail-group-table', 'data'),
    prevent_initial_call=True,
)
def choose_group(selected_rows, rows):
    if not selected_rows or not rows or selected_rows[0] >= len(rows):
        raise PreventUpdate
    return rows[selected_rows[0]]["group"]


# --- Evidence of the chosen group: its signals and the daily chart (mockup "3 · Evidencia") ---

@callback(
    [Output('telemetry-evidence-group', 'children'), Output('telemetry-evidence-signals', 'children'),
     Output('telemetry-evidence-group-card', 'style'), Output('telemetry-detail-signal', 'data')],
    [Input('telemetry-detail-group', 'data'), Input('telemetry-detail-component', 'data'),
     Input('telemetry-detail-unit-selector', 'value')],
    State('client-selector', 'value'),
)
def render_group_evidence(group, component, unit, client):
    """The chosen group: its status and what to review, then (after the chosen signal's text) its signals."""
    hide = {"display": "none"}
    if not unit or not client or not group:
        return None, None, hide, None
    snapshot = load_health_snapshot(client)
    header = health_view.group_header(snapshot, unit, component, group)
    rows = health_view.signal_rows(snapshot, unit, component, group)
    if header is None:
        return None, None, hide, None
    chosen = health_view.default_signal(rows, None)
    blocks = [
        html.Div([html.H5(header["name"], className="mb-0 me-3"), _status_pill(header["status"])],
                 className="d-flex align-items-center flex-wrap"),
        html.Small(header["line"], className="text-muted d-block mb-2"),
    ]
    if header["check"]:
        blocks.append(html.Div([
            html.Span(t("telemetry_health.checks_title"), className="small fw-bold text-uppercase text-muted me-2"),
            html.Span(header["check"]),
        ], className="p-2 rounded mb-2", style={"background": "#f4f6fb", "borderLeft": "4px solid #2563eb"}))
    if not rows:
        return blocks, dbc.Alert(t("telemetry_health.no_signals"), color="info"), {}, None
    conditional = [{"if": {"filter_query": f'{{status}} = "{health_view.status_text(status)}"'},
                    "backgroundColor": background} for status, background in (("ABNORMAL", "#fdf3f4"),
                                                                               ("WARNING", "#fffaf0"))]
    conditional += [{"if": {"filter_query": f'{{status}} = "{health_view.status_text(status)}"',
                            "column_id": "status"}, **health_view.STATUS_SOLID[status], "fontWeight": "700"}
                    for status in health_view.STATUSES]
    table = dash_table.DataTable(
        id="telemetry-evidence-signal-table",
        columns=[
            {"name": t("telemetry_health.col_signal"), "id": "name"},
            {"name": t("fleet_overview.col_status"), "id": "status"},
            {"name": t("telemetry_health.col_why"), "id": "why"},
            {"name": t("telemetry_health.col_median_fleet"), "id": "median"},
        ],
        data=rows,
        row_selectable="single",
        selected_rows=[[r["signal"] for r in rows].index(chosen)] if chosen else [],
        sort_action="none",
        style_table={"overflowX": "auto"},
        style_header={"backgroundColor": "#343a40", "color": "white", "fontWeight": "bold", "textAlign": "center"},
        style_cell={"textAlign": "center", "padding": "8px 10px", "fontSize": "13px", "whiteSpace": "normal",
                    "height": "auto"},
        style_cell_conditional=[
            {"if": {"column_id": "name"}, "textAlign": "left", "fontWeight": "600"},
            {"if": {"column_id": "why"}, "textAlign": "left", "minWidth": "280px"},
        ],
        style_data_conditional=conditional,
    )
    return blocks, html.Div(table, className="mt-2"), {}, chosen


@callback(
    Output('telemetry-detail-signal', 'data', allow_duplicate=True),
    Input('telemetry-evidence-signal-table', 'selected_rows'),
    State('telemetry-evidence-signal-table', 'data'),
    prevent_initial_call=True,
)
def choose_signal(selected_rows, rows):
    if not selected_rows or not rows or selected_rows[0] >= len(rows):
        raise PreventUpdate
    return rows[selected_rows[0]]["signal"]


def _evidence_daily(client, unit, signal, end, state=None):
    from src.data.telemetry_health import load_signal_daily

    return load_signal_daily(client, unit, signal, end, days=LOADED_DAYS, state=state)


@callback(
    [Output('telemetry-evidence-state', 'options'), Output('telemetry-evidence-state', 'value')],
    [Input('telemetry-detail-signal', 'data'), Input('telemetry-detail-unit-selector', 'value')],
    [State('client-selector', 'value'), State('telemetry-evidence-state', 'value')],
)
def update_state_options(signal, unit, client, current):
    """Operating states with data for this signal; operation first, as limits are learnt per state."""
    if not signal or not unit or not client:
        return [], None
    snapshot = load_health_snapshot(client)
    if snapshot.snapshot_date is None:
        return [], None
    states = health_view.state_options(_evidence_daily(client, unit, signal, snapshot.snapshot_date, state=None))
    return ([{"label": health_view.state_text(state), "value": state} for state in states],
            health_view.default_state(states, current))


def _evidence_card(card: dict) -> dbc.Col:
    return dbc.Col(html.Div([
        html.Div(card["title"], className="small fw-bold text-uppercase text-muted mb-1"),
        html.Div([html.Span(card["value"], style={"fontSize": "22px", "fontWeight": "700"}),
                  html.Span(f" {card['unit']}", className="text-muted")]),
        html.Small(card["note"], className="text-muted"),
    ], className="p-3 rounded h-100", style={"border": "1px solid #e5e7eb"}), xs=12, md=6, lg=3)


@callback(
    [
        Output('telemetry-evidence-title', 'children'),
        Output('telemetry-evidence-text', 'children'),
        Output('telemetry-evidence-graph', 'figure'),
        Output('telemetry-evidence-cards', 'children'),
    ],
    [Input('telemetry-detail-signal', 'data'), Input('telemetry-evidence-state', 'value'),
     Input('telemetry-evidence-window', 'value'), Input('telemetry-detail-unit-selector', 'value')],
    State('client-selector', 'value'),
)
def update_evidence(signal, state, window, unit, client):
    snapshot = load_health_snapshot(client) if client else None
    detail = health_view.signal_detail(snapshot, unit, signal) if snapshot and unit else None
    if detail is None or snapshot.snapshot_date is None:
        return (t("telemetry_health.evidence_choose"), None,
                build_evidence_figure(pd.DataFrame(), date.today()), None)
    daily = _evidence_daily(client, unit, signal, snapshot.snapshot_date, state=state or "ALL")
    observed = detail.get("trigger_observed_start")
    trigger_day = pd.Timestamp(observed).date() if observed is not None and not pd.isna(observed) else None
    figure = build_evidence_figure(daily, snapshot.snapshot_date, detail.get("uom"), trigger_day,
                                   visible_days=window or VISIBLE_DAYS)
    analysis = snapshot.analysis("SIGNAL", unit, signal_id=signal)
    text = []
    if analysis and analysis.get("ai_status") == "OK" and analysis.get("generated_by") == "LLM":
        text = [html.P(health_view.split_text(analysis.get("text")), className="mb-1")]
    title = t("telemetry_health.evidence_title", signal=detail["display_name_es"])
    cards = dbc.Row([_evidence_card(card) for card in health_view.evidence_cards(detail)], className="g-2")
    return title, text, figure, cards

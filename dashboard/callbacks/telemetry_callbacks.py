"""Callbacks of Monitor de Telemetría on the telemetry health views (src/data/telemetry_health.py).

The page is server-rendered: pure view models (``telemetry_health_view``), Dash builders
(``telemetry_health_ui``) and the chart (``telemetry_health_charts``) do the work; these callbacks read the
published snapshot and wire them together. The selection chain is unchanged: unit → component → group → signal
(``telemetry-detail-component`` / ``-group`` / ``-signal`` stores).
"""

from src.i18n import t

from datetime import date

import pandas as pd
from dash import ALL, callback, Input, Output, State, ctx, html
from dash.exceptions import PreventUpdate
import dash_bootstrap_components as dbc

from dash import dcc

from src.data.telemetry_health import fixed_state, load_health_snapshot, load_signal_daily, load_signal_series, series_published
from dashboard.components import telemetry_health_view as health_view
from dashboard.components import telemetry_health_ui as ui
from dashboard.components import telemetry_health_evidence as evidence
from dashboard.components import telemetry_health_charts as charts
from dashboard.components.telemetry_health_charts import LOADED_DAYS, VISIBLE_DAYS, build_evidence_figure
from dashboard.components.source_status import render_service_data_sources
from src.utils.dash_ids import from_id_text
from src.utils.logger import get_logger

logger = get_logger(__name__)


def _triggered_id():
    """The id that fired the running callback; ``None`` when called outside one (tests)."""
    try:
        return ctx.triggered_id
    except Exception:
        return None


def _clicked() -> bool:
    """True when the running callback was fired by a click (a real value), not by its buttons being rendered
    again."""
    try:
        return bool(ctx.triggered and ctx.triggered[0].get('value'))
    except Exception:
        return False


# --- Header and fleet view -------------------------------------------------------------------------------------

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


@callback(Output('telemetry-page-subtitle', 'children'), Input('client-selector', 'value'))
def update_page_subtitle(client):
    """The page subtitle; a client with a single component also names it (R1)."""
    base = t("tab_telemetry.monitoreo_de_salud_de_flota_basado")
    if not client:
        return base
    components = health_view.fleet_components(load_health_snapshot(client))
    if len(components) == 1:
        return f"{base} · " + t("telemetry_health.monitored_component", component=health_view.component_text(components[0]))
    return base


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


@callback(
    Output('telemetry-feed-banner', 'children'),
    [Input('telemetry-health-tabs', 'value'), Input('client-selector', 'value')],
)
def update_feed_banner(active_tab, client):
    """R1: a notice above the tabs of Vista de Flota when the feed is paused (never on the detail)."""
    if active_tab != 'fleet-overview' or not client:
        return None
    snapshot = load_health_snapshot(client)
    if not health_view.feed_paused(snapshot):
        return None
    return ui.feed_banner(client, health_view.data_until(snapshot))


@callback(Output('telemetry-health-tab-content', 'children'), Input('telemetry-health-tabs', 'value'))
def render_telemetry_health_tab(active_tab):
    from dashboard.tabs.tab_telemetry_fleet import create_telemetry_fleet_layout
    from dashboard.tabs.tab_telemetry_unit_detail import create_telemetry_unit_detail_layout

    if active_tab == 'fleet-overview':
        return create_telemetry_fleet_layout()
    if active_tab == 'unit-detail':
        return create_telemetry_unit_detail_layout()
    return html.Div(t("telemetry_callbacks.seleccion_invalida"))


@callback(
    [
        Output('telemetry-fleet-tiles', 'children'),
        Output('telemetry-fleet-sections', 'children'),
        Output('telemetry-fleet-subtitle', 'children'),
    ],
    [
        Input('telemetry-health-tabs', 'value'),
        Input('client-selector', 'value'),
        Input('telemetry-fleet-filter', 'data'),
        Input('telemetry-fleet-search', 'value'),
        Input('telemetry-fleet-sections-open', 'data'),
    ],
)
def update_fleet_overview(active_tab, client, tile, search, overrides):
    if active_tab != 'fleet-overview' or not client:
        raise PreventUpdate
    try:
        snapshot = load_health_snapshot(client)
        model = health_view.fleet_model(snapshot, tile, search)
        subtitle = t("telemetry_health.fleet_subtitle", count=model["total"])
        return ui.fleet_tiles(model, tile), ui.fleet_sections(model, overrides, tile, search), subtitle
    except Exception as exc:
        logger.exception("Error en Vista de Flota: %s", exc)
        error = dbc.Alert(t("telemetry_callbacks.error_cargando_datos_de_telemetria", exc=exc), color="danger")
        return None, error, None


@callback(
    Output('telemetry-fleet-filter', 'data'),
    Input({'type': ui.TILE_ID, 'key': ALL}, 'n_clicks'),
    State('telemetry-fleet-filter', 'data'),
    prevent_initial_call=True,
)
def toggle_fleet_filter(_clicks, current):
    """Clicking a tile filters the page to it; clicking it again clears the filter (one at a time)."""
    trigger = _triggered_id()
    if not isinstance(trigger, dict) or not _clicked():
        raise PreventUpdate                  # tiles rendered again, not clicked
    key = trigger.get('key')
    return None if key == current else key


@callback(
    Output('telemetry-fleet-sections-open', 'data'),
    Input({'type': ui.SECTION_ID, 'section': ALL}, 'n_clicks'),
    [State('telemetry-fleet-sections-open', 'data'), State('client-selector', 'value'),
     State('telemetry-fleet-filter', 'data'), State('telemetry-fleet-search', 'value')],
    prevent_initial_call=True,
)
def toggle_fleet_section(_clicks, overrides, client, tile, search):
    """Opens or closes a collapsible section (the choice is kept while the page is open)."""
    trigger = _triggered_id()
    if not isinstance(trigger, dict) or not _clicked() or not client:
        raise PreventUpdate
    key = trigger.get('section')
    model = health_view.fleet_model(load_health_snapshot(client), tile, search)
    section = next((s for s in model["sections"] if s["key"] == key), None)
    if section is None:
        raise PreventUpdate
    overrides = dict(overrides or {})
    now = health_view.section_open(key, section["count"], overrides, forced=tile == key)
    overrides[key] = not now
    return overrides


@callback(
    [
        Output('telemetry-health-tabs', 'value', allow_duplicate=True),
        Output('telemetry-navigation-state', 'data', allow_duplicate=True),
    ],
    Input({'type': ui.OPEN_ID, 'unit': ALL, 'component': ALL, 'slot': ALL}, 'n_clicks'),
    prevent_initial_call=True,
)
def navigate_from_fleet(_clicks):
    """A click on a unit's row opens its detail; on a component glyph, with that component chosen."""
    trigger = _triggered_id()
    target = fleet_navigation_target(trigger) if _clicked() else None
    if target is None:
        raise PreventUpdate
    return 'unit-detail', target


def fleet_navigation_target(trigger) -> dict | None:
    """The navigation state for a click on a row or a component glyph (the ids carry the unit and the
    component, ASCII-escaped); a row without a component opens the unit's dominant one."""
    if not isinstance(trigger, dict) or not trigger.get('unit'):
        return None
    unit = from_id_text(trigger['unit'])
    component = from_id_text(trigger.get('component') or '') or None
    # `system` keeps the key the unit detail reads until it moves to components (phase 2).
    return {'unit': unit, 'component': component, 'system': component, 'signal': None, 'source': 'fleet_matrix'}


# --- Unit detail: unit -> components (30 days) -> functional groups --------------------------------------------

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
    [Output('telemetry-detail-position', 'children'), Output('telemetry-detail-prev', 'disabled'),
     Output('telemetry-detail-next', 'disabled'), Output('telemetry-detail-nav', 'style')],
    [Input('telemetry-detail-unit-selector', 'value'), Input('client-selector', 'value')],
)
def update_unit_navigation(unit, client):
    """R6.1: "Unidad i de n que requieren atención"; hidden for a unit that is not on that list."""
    if not unit or not client:
        return None, True, True, {"display": "none"}
    snapshot = load_health_snapshot(client)
    position = health_view.unit_position(snapshot, unit)
    if position is None:
        return None, True, True, {"display": "none"}
    index, total = position
    return (t("telemetry_health.unit_position", index=index, total=total),
            index <= 1, index >= total, {})


@callback(
    Output('telemetry-detail-unit-selector', 'value', allow_duplicate=True),
    [Input('telemetry-detail-prev', 'n_clicks'), Input('telemetry-detail-next', 'n_clicks')],
    [State('telemetry-detail-unit-selector', 'value'), State('client-selector', 'value')],
    prevent_initial_call=True,
)
def step_unit(_prev, _next, unit, client):
    """The buttons walk the "Requieren Atención" list in review order."""
    trigger = _triggered_id()
    if trigger not in ('telemetry-detail-prev', 'telemetry-detail-next') or not _clicked() or not unit or not client:
        raise PreventUpdate
    target = health_view.neighbour_unit(load_health_snapshot(client), unit, -1 if trigger == 'telemetry-detail-prev' else 1)
    if target is None:
        raise PreventUpdate
    return target


@callback(
    [Output('telemetry-detail-unit-header', 'children'), Output('telemetry-detail-unit-why', 'children')],
    [Input('telemetry-detail-unit-selector', 'value'), Input('client-selector', 'value')],
)
def update_unit_summary(unit, client):
    """The status banner, why the unit is so (the unit's text) and what to review."""
    if not unit or not client:
        raise PreventUpdate
    snapshot = load_health_snapshot(client)
    summary = health_view.unit_summary(snapshot, unit)
    if summary is None:
        return html.Div(), dbc.Alert(t("telemetry_health.unit_not_found"), color="info")
    subtitle = summary["line"] + (f" · {summary['reason']}" if summary["reason"] else "")
    banner = ui.render_status_banner(unit, summary["status"], subtitle, summary["priority"])
    return banner, ui.why_card(summary, health_view.unit_checks(snapshot, unit), unit)


@callback(
    Output('telemetry-detail-component', 'data'),
    [
        Input('telemetry-detail-unit-selector', 'value'),
        Input({'type': ui.COMPONENT_ID, 'component': ALL}, 'n_clicks'),
    ],
    [State('client-selector', 'value'), State('telemetry-navigation-state', 'data')],
)
def choose_component(unit, _clicks, client, navigation_state):
    """A click on a component row chooses it; a new unit starts on the component asked by the fleet view,
    or the one that explains the unit's status."""
    trigger = _triggered_id()
    if isinstance(trigger, dict):
        if not _clicked():
            raise PreventUpdate          # rows rendered again, not clicked
        return from_id_text(trigger.get('component'))
    if not unit or not client:
        raise PreventUpdate
    snapshot = load_health_snapshot(client)
    rows = health_view.component_rows(snapshot, unit)
    navigation_state = navigation_state or {}
    requested = navigation_state.get('component') if navigation_state.get('unit') == unit else None
    summary = snapshot.units[snapshot.units['unit_id'].eq(unit)] if snapshot.available else pd.DataFrame()
    dominant = summary.iloc[0].get('dominant_component') if not summary.empty else None
    return health_view.default_component(rows, requested, dominant if health_view._present(dominant) else None)


@callback(
    Output('telemetry-detail-group', 'data'),
    [Input('telemetry-detail-component', 'data'), Input('telemetry-detail-unit-selector', 'value'),
     Input({'type': ui.GROUP_ID, 'group': ALL}, 'n_clicks')],
    [State('client-selector', 'value'), State('telemetry-navigation-state', 'data')],
)
def choose_group(component, unit, _clicks, client, navigation_state):
    """A click on a group chooses it; a new component or unit starts on the group the fleet view asked for or
    the one that explains the component (``dominant_functional_group``)."""
    trigger = _triggered_id()
    if isinstance(trigger, dict):
        if not _clicked():
            raise PreventUpdate
        return from_id_text(trigger.get('group'))
    if not unit or not client or not component:
        return None
    snapshot = load_health_snapshot(client)
    rows = health_view.group_rows(snapshot, unit, component)
    navigation_state = navigation_state or {}
    requested = navigation_state.get('group') if navigation_state.get('unit') == unit else None
    return health_view.default_group(rows, requested, health_view.component_dominant_group(snapshot, unit, component))


@callback(
    Output('telemetry-detail-tree', 'children'),
    [Input('telemetry-detail-component', 'data'), Input('telemetry-detail-group', 'data'),
     Input('telemetry-detail-unit-selector', 'value'), Input('telemetry-detail-groups-expanded', 'data'),
     Input('telemetry-detail-components-expanded', 'data')],
    State('client-selector', 'value'),
)
def render_tree(component, group, unit, groups_expanded, components_expanded, client):
    """The component and group tree (R7): every component with its 30-day strip; under the chosen one, its
    groups (those out of normal first; the others behind a button)."""
    if not unit or not client:
        raise PreventUpdate
    snapshot = load_health_snapshot(client)
    rows = health_view.component_rows(snapshot, unit)
    if not rows:
        return html.Div(t("telemetry_health.no_components"), className="tg-card tg-muted")
    groups = health_view.group_rows(snapshot, unit, component)
    return ui.component_tree(
        rows, component, groups, group,
        groups_open=groups_expanded == {"unit": unit, "component": component},
        components_open=components_expanded == {"unit": unit},
        days=health_view.timeline_days(snapshot))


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
    Output('telemetry-detail-components-expanded', 'data'),
    Input('telemetry-detail-components-toggle', 'n_clicks'),
    [State('telemetry-detail-unit-selector', 'value'), State('telemetry-detail-components-expanded', 'data')],
    prevent_initial_call=True,
)
def toggle_components(clicks, unit, expanded):
    if not clicks:
        raise PreventUpdate
    here = {"unit": unit}
    return None if expanded == here else here


# --- Verdict of the chosen group and signal (R8) -----------------------------------------------------------------

@callback(
    Output('telemetry-detail-signal', 'data'),
    [Input('telemetry-detail-group', 'data'), Input('telemetry-detail-component', 'data'),
     Input('telemetry-detail-unit-selector', 'value'), Input({'type': ui.SIGNAL_ID, 'signal': ALL}, 'n_clicks')],
    [State('client-selector', 'value'), State('telemetry-navigation-state', 'data')],
)
def choose_signal(group, component, unit, _clicks, client, navigation_state):
    """A click on a signal chooses it; a new group starts on its dominant signal."""
    trigger = _triggered_id()
    if isinstance(trigger, dict):
        if not _clicked():
            raise PreventUpdate
        return from_id_text(trigger.get('signal'))
    if not unit or not client or not group:
        return None
    snapshot = load_health_snapshot(client)
    rows = health_view.signal_rows(snapshot, unit, component, group)
    navigation_state = navigation_state or {}
    requested = navigation_state.get('signal') if navigation_state.get('unit') == unit else None
    return health_view.default_signal(rows, requested, health_view.group_dominant_signal(snapshot, unit, component, group))


def _group_daily(client, snapshot, unit, signals) -> dict:
    """The daily rows (operating state ALL) of each signal of the group: the list's matrix needs only these."""
    if snapshot.snapshot_date is None:
        return {}
    return {signal: load_signal_daily(client, unit, signal, snapshot.snapshot_date, days=LOADED_DAYS, state="ALL")
            for signal in signals}


def _local_day_of(dailies: dict):
    """A function that turns an instant into the client's local day (from the published day windows)."""
    reference = next((frame for frame in dailies.values() if frame is not None and not frame.empty), None)
    if reference is None:
        return None
    return lambda moment: (evidence.local_moment(moment, reference) or (None, moment.date()))[1]


@callback(
    [Output('telemetry-group-card', 'children'), Output('telemetry-evidence-group', 'children')],
    [Input('telemetry-detail-signal', 'data'), Input('telemetry-detail-group', 'data'),
     Input('telemetry-detail-component', 'data'), Input('telemetry-detail-unit-selector', 'value'),
     Input('telemetry-signals-expanded', 'data')],
    State('client-selector', 'value'),
)
def render_group_and_verdict(signal, group, component, unit, expanded, client):
    """The group card (the group header and its signals, urgent first, with a 14-day matrix each) and the
    verdict card (what the chosen signal did in plain words: headline, paragraph, rule meter)."""
    if not unit or not client or not group:
        return None, None
    snapshot = load_health_snapshot(client)
    header = health_view.group_header(snapshot, unit, component, group)
    if header is None:
        return None, None
    rows = health_view.signal_rows(snapshot, unit, component, group)
    chosen = signal if signal in [r["signal"] for r in rows] else health_view.default_signal(rows, None)
    detail = health_view.signal_detail(snapshot, unit, chosen)
    verdict = None
    if detail is not None:
        analysis = snapshot.analysis("SIGNAL", unit, signal_id=chosen)
        text = analysis.get("text") if analysis and analysis.get("ai_status") == "OK" else ""
        verdict = health_view.verdict(detail, text)
    dailies = _group_daily(client, snapshot, unit, [r["signal"] for r in rows])
    is_open = expanded == {"unit": unit, "component": component, "group": group}
    model = health_view.signal_list_model(snapshot, unit, component, group, chosen, is_open, _local_day_of(dailies))
    end = snapshot.snapshot_date
    cells_of = {r["signal"]: evidence.matrix_cells(dailies.get(r["signal"]), end) for r in rows} if end else {}
    days = [d["day"] for d in next(iter(cells_of.values()))] if cells_of else []
    card = ui.signal_list_card(model, chosen, header, header["name"], cells_of, days)
    alone = model["mode"] == "single"
    name = detail["display_name_es"] if detail is not None else ""
    return card, ui.verdict_card(name, verdict, header if alone else None, empty=not rows)


@callback(
    Output('telemetry-signals-expanded', 'data'),
    Input('telemetry-signals-toggle', 'n_clicks'),
    [State('telemetry-detail-unit-selector', 'value'), State('telemetry-detail-component', 'data'),
     State('telemetry-detail-group', 'data'), State('telemetry-signals-expanded', 'data')],
    prevent_initial_call=True,
)
def toggle_signals(clicks, unit, component, group, expanded):
    """Opens or closes the line that holds the group's normal signals."""
    if not clicks:
        raise PreventUpdate
    here = {"unit": unit, "component": component, "group": group}
    return None if expanded == here else here


# --- Evidence chart of the chosen signal (R9) and context tiles (R10) -------------------------------------------

def _evidence_daily(client, unit, signal, end, state=None):
    return load_signal_daily(client, unit, signal, end, days=LOADED_DAYS, state=state)


def _evidence_series(client, unit, signal, end, state=None):
    if not series_published(client, end, LOADED_DAYS):
        return pd.DataFrame(columns=["ts", "value", "operating_state"])
    return load_signal_series(client, unit, signal, end, days=LOADED_DAYS, state=state or "ALL")


def _no_usable_message(snapshot, unit) -> str:
    record = health_view.unit_record(snapshot, unit) or {}
    seen = record.get("data_last_seen_at")
    if health_view._present(seen):
        return t("telemetry_health.chart_no_usable", date=f"{pd.Timestamp(seen):%d-%m-%Y}")
    return t("telemetry_health.no_usable_data")


@callback(
    Output('telemetry-evidence-view', 'data'),
    Input({'type': ui.TAB_ID, 'tab': ALL}, 'n_clicks'),
    prevent_initial_call=True,
)
def choose_evidence_view(_clicks):
    """A click on a tab of the evidence card (kept while the signal, group or unit change)."""
    trigger = _triggered_id()
    if not isinstance(trigger, dict) or not _clicked():
        raise PreventUpdate
    return trigger.get('tab')


def _chart_box(figure, alt: str, name: str = "telemetry-evidence-graph") -> html.Div:
    return html.Div(dcc.Graph(id=name, figure=figure, config={"displayModeBar": False}), role="img", **{"aria-label": alt})


_HIDDEN = {"display": "none"}


def _evidence_panel(tab, detail, daily, limits_daily, series, end, days, smoothing, readings_on, minmax, snapshot, unit,
                    state, state_name) -> tuple:
    """(subtitle, chart children, smooth style, readings style, minmax style) of the active tab. ``daily``: the ``ALL``
    rows (counts, valid minutes); ``limits_daily`` and ``series``: the fixed operating state's rows and readings."""
    direction = detail.get("direction") if health_view._present(detail.get("direction")) else None
    uom = detail.get("uom")
    moment = health_view._trigger_moment(detail)
    verdict = health_view.verdict(detail)
    located = evidence.local_moment(moment, daily) if moment is not None else None
    day_of_trigger = located[1] if located else health_view.trigger_day(detail)
    sentence = ""
    if verdict["kind"] == "triggered" and day_of_trigger:
        sentence = t("telemetry_health.alt_trigger", headline=verdict["headline"], date=f"{day_of_trigger:%d-%m}")
    received = evidence.received(daily, end) is not None
    chart: list = []
    if tab in (evidence.TAB_TREND, evidence.TAB_DISTRIBUTION) and state is None:      # R4.5: neither state has rows
        return (None, [_message(t("telemetry_health.no_fixed_state"))], _HIDDEN, _HIDDEN, _HIDDEN)
    if tab == evidence.TAB_TREND and series is not None and not series.empty:
        figure = evidence.build_trend_figure(series, daily, end, uom, moment, days, smoothing, readings_on, direction,
                                             limits_daily)
        alt = evidence.trend_alt_text(series, daily, end, detail["display_name_es"], uom, sentence, days, smoothing,
                                      direction, state_name, limits_daily)
        resolution = evidence.resolution_minutes(evidence.prepare_readings(series, daily, end, days))
        chart.append(_chart_box(figure, alt))
        outside = evidence.trigger_outside(moment, daily, end, days)
        if outside:
            chart.append(html.Div(t("telemetry_health.trigger_outside", date=f"{outside:%d-%m-%Y}"), className="tg-note"))
        elif evidence.trigger_without_reading(moment, daily, series, end, days):
            chart.append(html.Div(t("telemetry_health.trigger_other_state", state=state_name), className="tg-note"))
        chart.append(ui.evidence_legend(tab, resolution, smoothing, evidence.shares(daily, end) is not None, received))
        chart.append(ui.how_to_read(evidence.how_to_read(tab, direction, smoothing, state_name)))
        return (t("telemetry_health.sub_trend", n=resolution, days=days, state=state_name), chart, {}, {}, _HIDDEN)
    if tab == evidence.TAB_TREND:           # until the readings exist: the daily chart, with the changes of R3.3
        if limits_daily is None or limits_daily.empty or limits_daily["p50"].dropna().empty:
            return (None, [_message(t("telemetry_health.no_readings_state", state=state_name))], _HIDDEN, _HIDDEN, _HIDDEN)
        figure = build_evidence_figure(limits_daily, end, uom, health_view.trigger_day(detail), visible_days=days,
                                       direction=direction, show_minmax=bool(minmax), all_daily=daily)
        alt = charts.figure_alt_text(limits_daily, end, detail["display_name_es"], uom, sentence, days, direction, daily)
        chart.append(_chart_box(figure, alt))
        if charts.trigger_outside_window(limits_daily, end, health_view.trigger_day(detail), days):
            chart.append(html.Div(t("telemetry_health.trigger_outside",
                                    date=f"{health_view.trigger_day(detail):%d-%m-%Y}"), className="tg-note"))
        chart.append(ui.chart_legend(bool(minmax), charts.has_zone_minutes(daily), received))
        return (t("telemetry_health.evidence_subtitle", days=days), chart, _HIDDEN, _HIDDEN, {})
    if tab == evidence.TAB_PERCENT:
        shares = evidence.shares(daily, end)
        figure = evidence.build_percent_figure(daily, end, uom, moment, days, direction, limits_daily)
        chart.append(ui.percent_headline(evidence.headline(shares, end)))
        chart.append(_chart_box(figure, evidence.percent_alt_text(daily, end, detail["display_name_es"], days)))
        outside = evidence.trigger_outside(moment, daily, end, days)
        if outside:
            chart.append(html.Div(t("telemetry_health.trigger_outside", date=f"{outside:%d-%m-%Y}"), className="tg-note"))
        chart.append(ui.evidence_legend(tab, with_received=received))
        chart.append(ui.how_to_read(evidence.how_to_read(tab, direction)))
        return (t("telemetry_health.sub_percent", days=days), chart, _HIDDEN, _HIDDEN, _HIDDEN)
    figure = evidence.build_distribution_figure(series, daily, end, uom, days, direction, limits_daily)
    alt = evidence.distribution_alt_text(series, daily, end, detail["display_name_es"], uom, days, state_name, limits_daily)
    weekly = days >= 28
    chart.append(_chart_box(figure, alt))
    chart.append(ui.evidence_legend(tab, with_received=received, direction=direction, weekly=weekly))
    chart.append(ui.how_to_read(evidence.how_to_read(tab, direction, state=state_name)))
    subtitle = t("telemetry_health.sub_distribution", weeks=days // 7, state=state_name) if weekly else \
        t("telemetry_health.sub_distribution_days", state=state_name)
    return (subtitle, chart, _HIDDEN, _HIDDEN, _HIDDEN)


def _message(text: str) -> html.Div:
    return dcc.Graph(figure=charts.empty_figure(text), config={"displayModeBar": False})


@callback(
    [
        Output('telemetry-evidence-title', 'children'),
        Output('telemetry-evidence-switcher', 'children'),
        Output('telemetry-evidence-subtitle', 'children'),
        Output('telemetry-evidence-chart', 'children'),
        Output('telemetry-evidence-tiles', 'children'),
        Output('telemetry-evidence-smooth-field', 'style'),
        Output('telemetry-evidence-readings-field', 'style'),
        Output('telemetry-evidence-minmax-field', 'style'),
        Output('telemetry-evidence-badge', 'children'),
    ],
    [Input('telemetry-detail-signal', 'data'), Input('telemetry-evidence-window', 'value'),
     Input('telemetry-evidence-minmax', 'value'), Input('telemetry-detail-unit-selector', 'value'),
     Input('telemetry-evidence-view', 'data'), Input('telemetry-evidence-smooth', 'value'),
     Input('telemetry-evidence-readings', 'value')],
    State('client-selector', 'value'),
)
def update_evidence(signal, window, minmax, unit, view_choice, smoothing, readings_on, client):
    """The evidence card. The percentage views and the matrix read the ``ALL`` rows; the charts that draw readings or
    limits read the fixed operating state (Operación, else Potencia): there is no state control (spec v3 R4)."""
    snapshot = load_health_snapshot(client) if client else None
    detail = health_view.signal_detail(snapshot, unit, signal) if snapshot and unit else None
    if detail is None or snapshot.snapshot_date is None:
        message = charts.empty_figure(t("telemetry_health.evidence_choose"), height=200)
        return (t("telemetry_health.evidence_title_empty"), None, None,
                dcc.Graph(figure=message, config={"displayModeBar": False}), None, _HIDDEN, _HIDDEN, _HIDDEN, None)
    days = window if window in evidence.WINDOWS else VISIBLE_DAYS
    end = snapshot.snapshot_date
    everything = _evidence_daily(client, unit, signal, end, state=None)
    daily = _evidence_daily(client, unit, signal, end, state="ALL")
    series_any = _evidence_series(client, unit, signal, end, state="ALL")
    states = set(everything["operating_state"].dropna()) if not everything.empty else set()
    states |= set(series_any["operating_state"].dropna()) if not series_any.empty else set()
    state = fixed_state(states)
    limits_daily = _evidence_daily(client, unit, signal, end, state=state) if state else pd.DataFrame()
    series = _evidence_series(client, unit, signal, end, state=state) if state else series_any.iloc[0:0]
    tabs = evidence.available_tabs(
        has_daily=not everything.empty and everything["p50"].notna().any(),
        has_counts=evidence.shares(daily, end) is not None,
        has_series=not series_any.empty)
    active = evidence.default_tab(tabs, view_choice)
    title = t("telemetry_health.evidence_title", signal=detail["display_name_es"])
    switcher = ui.evidence_switcher(tabs, active) if tabs else None
    decimals = charts.limit_decimals(limits_daily) if not limits_daily.empty else 1
    tiles = [html.Div(ui.context_tile(tile), className="tg-ctx-cell") for tile in health_view.context_tiles(detail, decimals)]
    badge = ui.received_badge(evidence.received_summary(daily, end, days))
    if detail.get("health_status") == "INSUFFICIENT_DATA":
        figure = charts.empty_figure(_no_usable_message(snapshot, unit))
        return title, switcher, None, dcc.Graph(figure=figure, config={"displayModeBar": False}), tiles, _HIDDEN, _HIDDEN, _HIDDEN, None
    if active is None:
        figure = charts.empty_figure(t("telemetry_health.no_usable_window", days=days))
        return title, None, None, dcc.Graph(figure=figure, config={"displayModeBar": False}), tiles, _HIDDEN, _HIDDEN, _HIDDEN, None
    received = evidence.received(daily, end)
    if received is not None and bool(received.nodata.loc[evidence.day_index(end, days)].all()):
        figure = charts.empty_figure(t("telemetry_health.no_usable_window", days=days))     # R6.7: controls stay
        return title, switcher, None, dcc.Graph(figure=figure, config={"displayModeBar": False}), tiles, _HIDDEN, _HIDDEN, _HIDDEN, badge
    state_name = health_view.state_text(state) if state else ""
    smoothing = smoothing if smoothing in (6, 12) else 6
    subtitle, chart, smooth_style, readings_style, minmax_style = _evidence_panel(
        active, detail, daily, limits_daily, series, end, days, smoothing, readings_on is not False and bool(readings_on),
        minmax, snapshot, unit, state, state_name)
    return title, switcher, subtitle, chart, tiles, smooth_style, readings_style, minmax_style, badge

"""Callbacks of the GPS Analytics views of Operación y rendimiento (dashboard/tabs/tab_operation_performance_gps.py):
Rutas, Caminos, Carga, combustible y frenos, Recorridos and the unit's GPS sheet. Registered on import, from
operation_performance_callbacks.

The four tabs are filled the first time they are opened after the page is built (a change of week or fleet builds
it again), so a page nobody opens them in never pays for their maps.
"""

from __future__ import annotations

from typing import Optional

import pandas as pd
from dash import ALL, Input, Output, State, callback, clientside_callback, ctx, html, no_update
from dash.exceptions import PreventUpdate

from dashboard.components import operation_performance_gps as parts
from dashboard.components import operation_performance_hauls as hauls_view
from dashboard.components import operation_performance_load as load
from dashboard.components import operation_performance_routes as routes_view
from dashboard.components import operation_performance_views as views
from dashboard.tabs import tab_operation_performance_gps as tab
from src.data import operation_performance as op
from src.data import operation_performance_gps as gd
from src.data import operation_performance_hauls as hauls
from src.data import operation_performance_routes as routes
from src.i18n import t
from src.utils.logger import get_logger

logger = get_logger(__name__)

PAGE_STATE = (State("client-selector", "value"), State("opp-week", "value"), State("opp-fleet", "value"))


def _week_data(client, folder, fleet) -> Optional[op.WeekData]:
    week = op.Week.parse(folder) if folder else None
    return op.filter_fleet(op.load_week(client, week), fleet) if client and week else None


def _gps(client) -> gd.GpsData:
    gps = gd.load_gps(client)
    if gps is None:
        raise PreventUpdate
    return gps


def _button_value(kind: str, key: str):
    """The value in the id of the table button that was clicked; None when the buttons were only redrawn."""
    trigger = ctx.triggered_id
    if not isinstance(trigger, dict) or trigger.get("type") != kind:
        return None
    return trigger.get(key) if ctx.triggered and ctx.triggered[0].get("value") else None


# ------------------------------------------------------------------------------------------------
# The tabs, filled when opened
# ------------------------------------------------------------------------------------------------

def _open(view: str, current: Optional[str], filled, build) -> list:
    if current != view or filled:
        raise PreventUpdate
    try:
        return build()
    except PreventUpdate:
        raise
    except Exception:
        logger.exception("Operación y rendimiento: could not render %s", view)
        return [views.empty_state(t("opp.empty.error_title"), t("opp.empty.error_text"), icon="fa-circle-exclamation")]


@callback(Output("opp-lazy-caminos", "children"), Input("opp-view-tabs", "value"), State("opp-lazy-caminos", "children"),
          State("client-selector", "value"))
def open_roads(view, filled, client):
    return _open("caminos", view, filled, lambda: tab.roads_view(client))


@callback(Output("opp-lazy-carga", "children"), Input("opp-view-tabs", "value"), State("opp-lazy-carga", "children"), *PAGE_STATE)
def open_load(view, filled, client, folder, fleet):
    def build():
        models = None
        if fleet not in (None, "all"):
            data = _week_data(client, folder, fleet)
            models = sorted(data.pasadas["modelo"].dropna().unique()) if data is not None and data.pasadas is not None else None
        return tab.load_view(client, models)
    return _open("carga", view, filled, build)


@callback(Output("opp-lazy-recorridos", "children"), Input("opp-view-tabs", "value"), State("opp-lazy-recorridos", "children"),
          State("opp-unit", "value"), *PAGE_STATE)
def open_routes(view, filled, unit, client, folder, fleet):
    def build():
        data = _week_data(client, folder, fleet)
        if data is None:
            raise PreventUpdate
        return tab.routes_tab(data, unit)
    return _open("recorridos", view, filled, build)


# ------------------------------------------------------------------------------------------------
# Caminos
# ------------------------------------------------------------------------------------------------

@callback(Output("opp-road-body", "children"), Input("opp-road-mode", "value"), State("client-selector", "value"))
def switch_roads(mode, client):
    gps = _gps(client)
    return tab.grade_body(gps) if mode == "pendiente" else tab.zones_body(gps)


@callback(
    Output("opp-road-sector", "data"),
    Input({"type": parts.SECTOR_BUTTON, "rank": ALL}, "n_clicks"),
    Input("opp-road-map", "clickData"),
    State("opp-road-sector", "data"),
    prevent_initial_call=True,
)
def select_sector(_clicks, map_click, current):
    """A sector's number in the table (again: none) or its dot on the map."""
    if ctx.triggered_id == "opp-road-map":
        try:
            kind, rank = map_click["points"][0]["customdata"]
        except (TypeError, KeyError, IndexError, ValueError):
            raise PreventUpdate
        if kind != "sector":
            raise PreventUpdate
        return rank
    rank = _button_value(parts.SECTOR_BUTTON, "rank")
    if rank is None:
        raise PreventUpdate
    return None if rank == current else rank


@callback(
    Output("opp-road-map", "figure"),
    Input("opp-road-zones", "value"),
    Input("opp-road-base", "value"),
    Input("opp-road-sector", "data"),
    State("client-selector", "value"),
)
def update_road_map(zones, base, sector, client):
    return parts.road_map_figure(_gps(client), base or "satelite", None if zones == "ninguna" else zones, sector)


@callback(
    Output("opp-road-sectors", "children"),
    Output("opp-road-sector-detail", "children"),
    Input("opp-road-sector", "data"),
    State("client-selector", "value"),
    prevent_initial_call=True,
)
def show_sector(sector, client):
    sectors = gd.sectors(_gps(client))
    return parts.sectors_table(sectors, sector), parts.sector_detail(sectors, sector)


@callback(
    Output("opp-grade-map", "figure"),
    Output("opp-grade-caption", "children"),
    Output("opp-grade-tables", "children"),
    Input("opp-grade-unit", "value"),
    Input("opp-grade-state", "value"),
    Input("opp-grade-reading", "value"),
    Input("opp-grade-low", "value"),
    Input("opp-grade-high", "value"),
    Input("opp-grade-min", "value"),
    Input("opp-grade-base", "value"),
    State("client-selector", "value"),
)
def update_grade(unit, state, reading, low, high, min_sections, base, client):
    reading = reading if reading in gd.READINGS else "pendiente"
    cells = gd.grade_cells(client, unit, state or gd.GRADE_STATES[0])
    if cells is None:
        return parts.grade_map_figure(None, reading), "", ""
    shown = gd.visible_cells(cells, reading, -15 if low is None else low, 15 if high is None else high, min_sections or gd.MIN_SECTIONS)
    caption = t("opp.gps.grade.caption", shown=parts.fmt(len(shown), 0), total=parts.fmt(len(cells), 0),
                sections=parts.fmt(shown["tramos"].sum(), 0))
    tables = [parts.grade_tiles(shown), html.Div(t("opp.gps.grade.by_grade"), className="opp-stat__label mb-1"),
              parts.speed_table(shown, "pendiente"),
              html.Div(t("opp.gps.grade.by_turn"), className="opp-stat__label mt-3 mb-1"), parts.speed_table(shown, "giro")]
    # The view stays while the coloring or the thresholds change; another truck fits the map again.
    return parts.grade_map_figure(shown, reading, base or "satelite", revision=f"grade-{client}-{unit}"), caption, tables


# ------------------------------------------------------------------------------------------------
# Carga, combustible y frenos
# ------------------------------------------------------------------------------------------------

@callback(
    Output("opp-load-unit", "value"),
    Input({"type": load.LOAD_BUTTON, "unit": ALL}, "n_clicks"),
    State("opp-load-unit", "value"),
    prevent_initial_call=True,
)
def select_load_unit(_clicks, current):
    unit = _button_value(load.LOAD_BUTTON, "unit")
    if unit is None:
        raise PreventUpdate
    return gd.ALL_UNITS if unit == current else unit


@callback(
    Output("opp-load-tiles", "children"),
    Output("opp-load-hist", "figure"),
    Output("opp-load-table", "children"),
    Output("opp-load-caption", "children"),
    Input("opp-load-target", "value"),
    Input("opp-load-unit", "value"),
    State("client-selector", "value"),
)
def update_load(target, unit, client):
    """Everything is worked out again with the target typed in."""
    gps = _gps(client)
    trips = gd.weighed_trips(gps)
    tonnes = trips["toneladas"] if unit in (None, gd.ALL_UNITS) else trips.loc[trips["unidad"] == unit, "toneladas"]
    try:
        target = float(target) if target else None
    except (TypeError, ValueError):
        target = None
    if not target or target <= 0:
        return "", load.load_histogram(tonnes, None), html.P(t("opp.load.empty_hist"), className="text-muted"), ""
    caption = t("opp.load.caption", who=t("opp.gps.fleet_all") if unit in (None, gd.ALL_UNITS) else unit,
                n=parts.fmt(len(tonnes), 0), target=parts.fmt(target, 0))
    rules = gd.load_by_unit(trips, target)
    return (load.load_tiles(gd.load_rule(tonnes, target), rules), load.load_histogram(tonnes, target),
            load.load_table(rules, gd.fuel_table(gps), unit), caption)


@callback(
    Output("opp-fuel-leaders", "children"),
    Output("opp-fuel-ranking", "figure"),
    Output("opp-fuel-table", "children"),
    Input("opp-fuel-figure", "value"),
    State("opp-fuel-models", "data"),
    State("client-selector", "value"),
)
def update_fuel(figure, models, client):
    """The leaders, the ranking and the table follow the figure chosen."""
    fuel = gd.fuel_table(_gps(client), models)
    figures = gd.fuel_figures(fuel)
    if not figures:
        raise PreventUpdate
    figure = figure if figure in figures else figures[0]
    ranking = gd.fuel_ranking(fuel, figure)
    return load.fuel_leaders(ranking, figure), load.fuel_figure(ranking, figure), load.fuel_table(ranking, figure)


@callback(
    Output("opp-trend-signal", "data"),
    Output("opp-trend-unit", "data", allow_duplicate=True),
    Input({"type": load.SIGNAL_BUTTON, "signal": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def select_signal(_clicks):
    signal = _button_value(load.SIGNAL_BUTTON, "signal")
    if signal not in gd.SIGNALS:
        raise PreventUpdate
    return signal, None                                  # another signal opens on its own furthest truck


@callback(
    Output("opp-trend-unit", "data"),
    Input({"type": load.TREND_BUTTON, "unit": ALL}, "n_clicks"),
    Input("opp-trend-days", "clickData"),
    State("opp-trend-signal", "data"),
    State("client-selector", "value"),
    prevent_initial_call=True,
)
def select_trend_unit(_clicks, click, signal, client):
    if ctx.triggered_id == "opp-trend-days":
        try:
            row = int(click["points"][0]["y"])
            return gd.trend_summary(gd.trend_days(_gps(client), signal))["unidad"].tolist()[::-1][row]       # the first at the top
        except (TypeError, KeyError, IndexError, ValueError):
            raise PreventUpdate
    unit = _button_value(load.TREND_BUTTON, "unit")
    if unit is None:
        raise PreventUpdate
    return unit


@callback(
    Output("opp-trend-cards", "children"),
    Output("opp-trend-days", "figure"),
    Output("opp-trend-legend", "children"),
    Output("opp-trend-table", "children"),
    Output("opp-trend-reading", "children"),
    Output("opp-trend-series", "figure"),
    Output("opp-trend-caption", "children"),
    Output("opp-trend-rule", "children"),
    Input("opp-trend-signal", "data"),
    Input("opp-trend-unit", "data"),
    State("client-selector", "value"),
)
def update_trends(signal, unit, client):
    """Without a truck chosen (or without days of it in the signal), the one furthest from the fleet."""
    gps = _gps(client)
    signal = signal if signal in gd.SIGNALS else gd.SIGNALS[0]
    days = gd.trend_days(gps, signal)
    cards = load.signal_cards(gd.trend_overview(gps), signal)
    if days.empty:
        return cards, load.trends_figure(days, signal), "", "", "", load.trend_series(days, signal, None), "", ""
    summary = gd.trend_summary(days)
    unit = unit if unit in set(summary["unidad"]) else summary.iloc[0]["unidad"]
    caption = t("opp.trend.caption", units=len(summary), days=days["dia"].nunique(), flagged=int((summary["dias_alto"] > 0).sum()))
    return (cards, load.trends_figure(days, signal, summary["unidad"].tolist(), unit), load.trends_legend(signal),
            load.trends_table(summary, signal, unit), [load.trend_reading(summary, signal, unit), load.trend_series_legend(days, signal, unit)], load.trend_series(days, signal, unit),
            caption, t(f"opp.trend.rule.{signal}", n=gd.MIN_DAY_SECTIONS))


# ------------------------------------------------------------------------------------------------
# Evidencia por unidad: the GPS sheet
# ------------------------------------------------------------------------------------------------

@callback(Output("opp-unit-gps", "children"), Input("opp-unit", "value"), State("client-selector", "value"), prevent_initial_call=True)
def update_unit_gps(unit, client):
    return parts.unit_gps(gd.load_gps(client), unit)


# ------------------------------------------------------------------------------------------------
# Rutas
# ------------------------------------------------------------------------------------------------

def _fleet_units(client, folder, fleet) -> Optional[list]:
    """The trucks of the selected fleet; None for the whole of it (also the ones without climbs that week)."""
    if fleet in (None, "all"):
        return None
    data = _week_data(client, folder, fleet)
    return data.camiones["unidad"].astype(str).tolist() if data is not None and data.camiones is not None else []


@callback(Output("opp-lazy-rutas", "children"), Input("opp-view-tabs", "value"), State("opp-lazy-rutas", "children"), *PAGE_STATE)
def open_hauls(view, filled, client, folder, fleet):
    def build():
        if not client or not folder:
            raise PreventUpdate
        return tab.hauls_tab(client, folder, _fleet_units(client, folder, fleet))
    return _open("rutas", view, filled, build)


@callback(
    Output("opp-haul-route", "value"),
    Output("opp-haul-unit", "value"),
    Input({"type": hauls_view.ROUTE_BUTTON, "route": ALL}, "n_clicks"),
    Input({"type": hauls_view.UNIT_BUTTON, "unit": ALL}, "n_clicks"),
    Input("opp-haul-way", "value"),
    State("opp-haul-route", "value"),
    State("opp-haul-unit", "value"),
    prevent_initial_call=True,
)
def choose_haul(_routes, _units, _way, route, unit):
    """A route or a truck clicked on its table is chosen; clicked again, all of them come back. The routes of one
    direction are not those of the other."""
    if ctx.triggered_id == "opp-haul-way":
        return "todas", no_update
    clicked = _button_value(hauls_view.ROUTE_BUTTON, "route")
    if clicked:
        return ("todas" if clicked == route else clicked), no_update
    clicked = _button_value(hauls_view.UNIT_BUTTON, "unit")
    if clicked:
        return no_update, ("todos" if clicked == unit else clicked)
    raise PreventUpdate


@callback(
    Output("opp-haul-top", "children"),
    Output("opp-haul-map", "figure"),
    Output("opp-haul-routes", "children"),
    Output("opp-haul-trucks", "children"),
    Output("opp-haul-times", "children"),
    Output("opp-haul-times-route", "children"),
    Output("opp-haul-caption", "children"),
    Output("opp-haul-route", "options"),
    Input("opp-haul-way", "value"),
    Input("opp-haul-unit", "value"),
    Input("opp-haul-route", "value"),
    Input("opp-haul-base", "value"),
    *PAGE_STATE,
)
def update_hauls(way, unit, route, base, client, folder, fleet):
    """The cards and the trucks' tables always read the whole fleet; the map and the routes, the truck chosen."""
    if not client or not folder:
        raise PreventUpdate
    legs = hauls.week_legs(client, folder, _fleet_units(client, folder, fleet))
    legs = legs[legs["sentido"] == way]
    everyone, trucks = hauls.summary(legs), hauls.by_truck(legs)
    overview = hauls.truck_overview(trucks)
    unit = unit if unit in set(legs["unidad"]) else None
    mine = legs[legs["unidad"] == unit] if unit else legs
    listed = hauls.summary(mine)
    selected = route if route in set(listed["ruta"]) else None
    # A route of a few trips clutters the map: it stays in the table, and is drawn when it is chosen.
    often = listed[listed["viajes"] >= hauls.MIN_TRIPS]
    drawn = [selected] if selected else (often if len(often) else listed)["ruta"].tolist()
    lines = hauls.usual_paths(client, folder, mine[mine["ruta"].isin(drawn)])
    sample = hauls.paths(client, folder, mine[mine["ruta"] == selected].head(hauls_view.DRAWN_TRIPS)) if selected else []
    timed = selected or (listed["ruta"].iloc[0] if len(listed) else None)
    figure = hauls_view.route_map(listed, lines, sample, selected, gd.load_gps(client), base,
                                  revision=f"haul-{client}-{folder}-{fleet}-{way}-{unit}-{selected}")
    who = t("opp.trend.reading.unit", unit=unit) if unit else t("opp.haul.all_units").lower()
    caption = t("opp.haul.caption_one", n=views.fmt(int((mine["ruta"] == selected).sum()), 0), route=hauls_view.route_label(selected),
                who=who) if selected else t("opp.haul.caption", n=views.fmt(len(mine), 0), routes=len(listed), who=who)
    return (hauls_view.cards(everyone, trucks, overview), figure, hauls_view.routes_table(listed, selected),
            hauls_view.matrix_table(everyone, trucks, overview, unit, selected), hauls_view.times_table(trucks, timed, unit),
            hauls_view.route_label(timed) if timed else "", caption, hauls_view.route_options(listed))


# ------------------------------------------------------------------------------------------------
# Recorridos
# ------------------------------------------------------------------------------------------------

@callback(
    Output("opp-rec-map", "figure"),
    Output("opp-rec-timeline", "figure"),
    Output("opp-rec-summary", "children"),
    Output("opp-rec-payload", "children"),
    Output("opp-rec-data", "data"),
    Output("opp-rec-t", "max"),
    Output("opp-rec-t", "value"),
    Output("opp-rec-caption", "children"),
    Output("opp-rec-t", "marks"),
    Output("opp-rec-top", "children"),
    Input("opp-rec-go", "n_clicks"),
    State("opp-rec-day", "date"),
    State("opp-rec-hour", "value"),
    State("opp-rec-horizon", "value"),
    State("opp-rec-units", "value"),
    State("client-selector", "value"),
)
def show_routes(_clicks, day, hour, horizon, units, client):
    """The trucks' paths from (horizon > 0) or up to (horizon < 0) the chosen hour. The clock starts at the chosen
    hour; the clientside callbacks below move the trucks with it. It also runs when the tab opens, on the day and
    trucks proposed there."""
    if not client or not day or not hour or not units:
        raise PreventUpdate
    try:
        result = routes.routes_for(client).consultar(list(units), f"{str(day)[:10]}T{hour}", float(horizon))
    except routes.ConsultaInvalida as exc:
        return (no_update,) * 7 + (html.Span(str(exc), className="text-danger"), no_update, no_update)
    gps = gd.load_gps(client)
    duration = (pd.Timestamp(result["hasta"]) - pd.Timestamp(result["desde"])).total_seconds()
    start = 0 if result["horizonte_min"] > 0 else duration
    caption = t("opp.rec.caption", direction=t("opp.rec.from" if result["horizonte_min"] > 0 else "opp.rec.until"),
                hour=pd.Timestamp(result["hora"]).strftime("%d-%m-%Y %H:%M"), start=result["desde"][11:16], end=result["hasta"][11:16])
    stretches = routes.intervalos(result)
    use = routes.uso_del_tiempo(result, stretches)
    payload = routes_view.payload_block(result, gd.nominal_load(gps))
    if payload is not None:
        payload = views.panel_card(t("opp.panel.routes_payload.title"), t("opp.panel.routes_payload.question"), payload,
                                   how_to_read=t("opp.panel.routes_payload.how"), icon="fa-weight-hanging")
    return (routes_view.route_map(result, gps), routes_view.timeline(result, stretches), routes_view.summary_table(result, use),
            payload, routes_view.client_store(result), duration, start, caption, routes_view.clock_marks(result),
            routes_view.highlights(result, use))


# The clock, in the browser: the trucks at the clock (the map's last trace), the timeline's cursor and the
# time. A whole query is never redone to move the clock.
clientside_callback(
    """
    function(seconds, store, mapFig, lineFig) {
        const nu = window.dash_clientside.no_update;
        if (!store || !mapFig || !mapFig.data || !mapFig.data.length) { return [nu, nu, nu]; }
        const lat = [], lon = [], text = [], hover = [], color = [];
        for (const e of store.equipos) {
            if (!e.t.length || seconds < e.t[0]) { continue; }
            let lo = 0, hi = e.t.length - 1;
            while (lo < hi) { const m = (lo + hi + 1) >> 1; if (e.t[m] <= seconds) { lo = m; } else { hi = m - 1; } }
            lat.push(e.lat[lo]); lon.push(e.lon[lo]); text.push(e.unidad); color.push(e.color);
            const state = store.labels[String(e.estado[lo])] || "";
            const load = e.payload ? " · " + (e.payload[lo] === null ? "—" : e.payload[lo] + " t") : "";
            hover.push(e.unidad + " · " + Math.round(e.v[lo]) + " km/h · " + state + load);
        }
        const data = mapFig.data.slice();
        const last = data.length - 1;
        data[last] = Object.assign({}, data[last], {lat: lat, lon: lon, text: text, hovertext: hover,
                                                     marker: Object.assign({}, data[last].marker, {color: color})});
        const map = Object.assign({}, mapFig, {data: data});
        let line = nu;
        if (lineFig && lineFig.layout && lineFig.layout.shapes && lineFig.layout.shapes.length) {
            const shapes = [Object.assign({}, lineFig.layout.shapes[0], {x0: seconds, x1: seconds})];
            line = Object.assign({}, lineFig, {layout: Object.assign({}, lineFig.layout, {shapes: shapes})});
        }
        const when = new Date(new Date(store.desde).getTime() + seconds * 1000);
        const clock = when.toLocaleString("es-CL", {weekday: "short", day: "2-digit", month: "2-digit",
                                                     hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"});
        return [map, line, clock];
    }
    """,
    Output("opp-rec-map", "figure", allow_duplicate=True),
    Output("opp-rec-timeline", "figure", allow_duplicate=True),
    Output("opp-rec-clock", "children"),
    Input("opp-rec-t", "value"),
    Input("opp-rec-data", "data"),
    State("opp-rec-map", "figure"),
    State("opp-rec-timeline", "figure"),
    prevent_initial_call=True,
)

# Play / pause: the interval drives the clock while it is on.
clientside_callback(
    """
    function(clicks, disabled, value, max) {
        const playing = disabled === false;
        const start = (!playing && value >= max) ? 0 : window.dash_clientside.no_update;   // replay from the start
        return [playing, start];
    }
    """,
    Output("opp-rec-tick", "disabled"),
    Output("opp-rec-t", "value", allow_duplicate=True),
    Input("opp-rec-play", "n_clicks"),
    State("opp-rec-tick", "disabled"),
    State("opp-rec-t", "value"),
    State("opp-rec-t", "max"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(_n, value, max, speed) {
        const next = Math.min(max, (value || 0) + speed * 0.2);
        // only the end stops it: writing "false" here would undo a pause pressed during this tick
        return [next, next >= max ? true : window.dash_clientside.no_update];
    }
    """,
    Output("opp-rec-t", "value", allow_duplicate=True),
    Output("opp-rec-tick", "disabled", allow_duplicate=True),
    Input("opp-rec-tick", "n_intervals"),
    State("opp-rec-t", "value"),
    State("opp-rec-t", "max"),
    State("opp-rec-speed", "value"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(disabled) {
        return disabled === false ? "fas fa-pause" : "fas fa-play";
    }
    """,
    Output("opp-rec-play-icon", "className"),
    Input("opp-rec-tick", "disabled"),
)

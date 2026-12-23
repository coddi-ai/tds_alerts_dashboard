"""Operación y rendimiento: the layout of what GPS Analytics publishes for the whole period.

    Rutas                 the routes of the week, from a loading area to a dumping area and back: map, trips per truck and
                          time against the other trucks on the same route (operation_performance_hauls)
    Caminos               "Zonas" (road map, portfolio of slow sectors, stop zones) or "Pendiente y velocidad"
                          (the whole network by direction of travel), chosen in a selector
    Carga, combustible    the load of each trip against an editable target (10/10/20 rule), fuel per truck, slip
    y frenos              and brakes day by day; a client without weighing or those signals reads so in a notice
    Recorridos            how one or several trucks moved, from the silver signals (operation_performance_routes)
    Ficha GPS             a card of Evidencia por unidad
    Supuestos y calidad   collapsed next to the method of the page

Caminos and Carga cover every comparable week and ignore the week filter: each card says which weeks it reads.
The four tabs are filled when they are opened (operation_performance_gps_callbacks). A table that is not
published yet shows an empty state. Data: src/data/operation_performance_gps.py.
"""

from __future__ import annotations

from typing import Optional

import dash_bootstrap_components as dbc
import pandas as pd
from dash import dcc, html

from dashboard.components import operation_performance_gps as parts
from dashboard.components import operation_performance_hauls as hauls_view
from dashboard.components import operation_performance_load as load
from dashboard.components import operation_performance_routes as routes_view
from dashboard.components import operation_performance_views as views
from src.data import operation_performance as op
from src.data import operation_performance_gps as gd
from src.data import operation_performance_hauls as hauls
from src.data import operation_performance_routes as routes
from src.i18n import t

MAP_BASES = ("satelite", "calles")
ROAD_MODES = ("zonas", "pendiente")
ZONE_CHOICES = ("ninguna", "todas", *gd.ZONE_TYPES)


def lazy_tab(view: str) -> dcc.Loading:
    """The body of a tab filled when it is opened."""
    return dcc.Loading(html.Div(id=f"opp-lazy-{view}", className="opp-lazy"), type="circle", delay_show=250)


def _radio(control_id: str, values, prefix: str, label: str, value: Optional[str] = None) -> html.Div:
    return views.control(label, dbc.RadioItems(id=control_id, value=value or values[0], inline=True,
                                               options=[{"label": t(f"{prefix}.{v}"), "value": v} for v in values]), control_id)


def _dropdown(control_id: str, options: list, value, label: str, width: int) -> html.Div:
    return views.control(label, dcc.Dropdown(id=control_id, options=options, value=value, clearable=False), control_id, width=width)


def _number(control_id: str, value, label: str, **attrs) -> html.Div:
    return views.control(label, dbc.Input(id=control_id, type="number", value=value, debounce=True, size="sm", **attrs), control_id, width=110)


def _graph(graph_id: str, **options):
    return dcc.Loading(views.graph(graph_id, **options), type="circle", delay_show=250)


def _period_note(gps: gd.GpsData, key: str) -> html.Div:
    return parts.notice(t(key, period=parts.period(gps)))


def _no_gps() -> list:
    return [views.empty_state(t("opp.gps.none_title"), t("opp.gps.none_text"), icon="fa-satellite")]


# ------------------------------------------------------------------------------------------------
# Caminos
# ------------------------------------------------------------------------------------------------

def roads_view(client: str) -> list:
    gps = gd.load_gps(client)
    if gps is None:
        return _no_gps()
    return [_period_note(gps, "opp.roads.period"),
            html.Div(_radio("opp-road-mode", ROAD_MODES, "opp.roads.mode", t("opp.roads.mode")), className="mb-3"),
            dcc.Loading(html.Div(id="opp-road-body"), type="circle", delay_show=250)]


def zones_body(gps: gd.GpsData) -> list:
    controls = [_dropdown("opp-road-zones", [{"label": t(f"opp.gps.zone.{z}"), "value": z} for z in ZONE_CHOICES], ZONE_CHOICES[0],
                          t("opp.gps.zone"), 200),
                _radio("opp-road-base", MAP_BASES, "opp.map.base", t("opp.map.base"))]
    road_map = views.panel_card(
        t("opp.panel.gps_map.title"), t("opp.panel.gps_map.question"), html.Div([_graph("opp-road-map"), parts.sector_legend(gd.sectors(gps))]), controls=controls,
        caption=parts.source_badge(gps, html.Span(parts.road_map_caption(gps))), how_to_read=t("opp.panel.gps_map.how"),
        icon="fa-map-location-dot", panel_id="opp-road-map-card")
    sectors = views.panel_card(
        t("opp.panel.gps_sectors.title"), t("opp.panel.gps_sectors.question"),
        html.Div([html.Div(parts.sectors_table(gd.sectors(gps)), id="opp-road-sectors"),
                  html.Div(parts.sector_detail(gd.sectors(gps), None), id="opp-road-sector-detail"),
                  dcc.Store(id="opp-road-sector", data=None)]),
        caption=parts.source_badge(gps), how_to_read=t("opp.panel.gps_sectors.how"), icon="fa-road-circle-exclamation")
    return [html.Div(parts.road_highlights(gps), className="mb-3"), dbc.Row([dbc.Col(road_map, xs=12, xl=7), dbc.Col(sectors, xs=12, xl=5)], className="opp-row")]


def grade_body(gps: gd.GpsData) -> list:
    units = gd.grade_units(gps.client)
    if not units:
        return [views.empty_state(t("opp.gps.not_published_title"), t("opp.gps.grade.empty"), icon="fa-mountain")]
    controls = [
        _dropdown("opp-grade-unit", [{"label": t("opp.gps.fleet_all"), "value": gd.ALL_UNITS}] + [{"label": u, "value": u} for u in units],
                  gd.ALL_UNITS, t("opp.gps.col.unit"), 170),
        _radio("opp-grade-state", gd.GRADE_STATES, "opp.gps.state", t("opp.gps.state")),
        _radio("opp-grade-reading", tuple(gd.READINGS), "opp.gps.reading", t("opp.gps.reading")),
        _number("opp-grade-low", -15, t("opp.gps.grade.low"), step=1), _number("opp-grade-high", 15, t("opp.gps.grade.high"), step=1),
        _number("opp-grade-min", gd.MIN_SECTIONS, t("opp.gps.grade.min"), min=gd.MIN_SECTIONS, step=1),
        _radio("opp-grade-base", MAP_BASES, "opp.map.base", t("opp.map.base")),
    ]
    grade_map = views.panel_card(
        t("opp.panel.grade.title"), t("opp.panel.grade.question"), _graph("opp-grade-map"), controls=controls,
        caption=parts.source_badge(gps, html.Span(id="opp-grade-caption")), how_to_read=t("opp.panel.grade.how"),
        icon="fa-mountain", panel_id="opp-grade-map-card")
    speeds = views.panel_card(
        t("opp.panel.grade_speed.title"), t("opp.panel.grade_speed.question"), html.Div(id="opp-grade-tables"),
        caption=parts.source_badge(gps), how_to_read=t("opp.panel.grade_speed.how"), icon="fa-gauge-high")
    return [dbc.Row([dbc.Col(grade_map, xs=12, xl=7), dbc.Col(speeds, xs=12, xl=5)], className="opp-row")]


# ------------------------------------------------------------------------------------------------
# Carga, combustible y frenos
# ------------------------------------------------------------------------------------------------

def load_view(client: str, models: Optional[list] = None) -> list:
    """`models`: the truck models of the fleet chosen at the top of the page (None: every one)."""
    gps = gd.load_gps(client)
    if gps is None:
        return _no_gps()
    trips, has_trends = gd.weighed_trips(gps), gd.present(gps.tendencias)
    children = [_period_note(gps, "opp.load.period")]
    unpublished = [name for name, frame in (("load", gps.viajes), ("slip", gps.tendencias)) if frame is None]
    absent = [name for name, frame in (("load", gps.viajes), ("trend", gps.tendencias)) if frame is not None and frame.empty]
    if absent:
        children.append(parts.notice(" ".join(t(f"opp.{name}.absent") for name in absent)))
    if not trips.empty:
        children.append(_load_card(gps, trips))
    children.append(_fuel_card(gps, gd.fuel_table(gps, models), models))
    if has_trends:
        children.append(_trend_card(gps))
    if unpublished:
        names = ", ".join(t(f"opp.panel.{name}.title") for name in unpublished)
        children.append(parts.notice(t("opp.gps.not_published", names=names)))
    return children


def _load_card(gps: gd.GpsData, trips: pd.DataFrame) -> dbc.Card:
    units = op.sort_units(trips["unidad"].unique())
    controls = [
        _number("opp-load-target", gd.nominal_load(gps), t("opp.load.target"), min=1, step=1),
        _dropdown("opp-load-unit", [{"label": t("opp.gps.fleet_all"), "value": gd.ALL_UNITS}] + [{"label": u, "value": u} for u in units],
                  gd.ALL_UNITS, t("opp.gps.col.unit"), 170),
        html.P(t("opp.load.target_hint", nominal=parts.fmt(gd.nominal_load(gps), 0)), className="opp-hint"),
    ]
    body = html.Div([html.Div(id="opp-load-tiles"), dbc.Row([
        dbc.Col(_graph("opp-load-hist"), xs=12, xl=5), dbc.Col(html.Div(id="opp-load-table"), xs=12, xl=7)], className="g-3")])
    return views.panel_card(t("opp.panel.load.title"), t("opp.panel.load.question"), body, controls=controls,
                            caption=parts.source_badge(gps, html.Span(id="opp-load-caption")), how_to_read=t("opp.panel.load.how"),
                            icon="fa-weight-hanging", panel_id="opp-load-card")


def _fuel_card(gps: gd.GpsData, fuel: pd.DataFrame, models: Optional[list] = None):
    if fuel.empty:
        return views.empty_state(t("opp.gps.not_published_title"), t("opp.fuel.empty"), icon="fa-gas-pump")
    hint = t("opp.fuel.hint", km=parts.fmt(gps.vistas.get("dia_operativo_km", 20), 0), cycles=", ".join(fuel["fuente_ciclos"].dropna().unique()))
    figures = gd.fuel_figures(fuel)
    controls = [_radio("opp-fuel-figure", figures, "opp.fuel.by", t("opp.fuel.by"), "l_km" if "l_km" in figures else None),
                html.P(hint, className="opp-hint")]
    body = html.Div([
        dcc.Store(id="opp-fuel-models", data=models), html.Div(id="opp-fuel-leaders"), load.fuel_legend(),
        dbc.Row([
            dbc.Col(html.Div(dcc.Graph(id="opp-fuel-ranking", config={**views.GRAPH_CONFIG, "displayModeBar": False},
                                       style={"height": f"{load.fuel_figure_height(len(fuel))}px"}),
                             className="opp-scroll-y", style={"maxHeight": f"{load.FUEL_HEIGHT}px"}), xs=12, xl=5),
            dbc.Col(html.Div(id="opp-fuel-table"), xs=12, xl=7)], className="g-3")])
    return views.panel_card(t("opp.panel.fuel.title"), t("opp.panel.fuel.question"), body, controls=controls, caption=parts.source_badge(gps),
                            how_to_read=t("opp.panel.fuel.how"), icon="fa-gas-pump", panel_id="opp-fuel-card")


def _trend_card(gps: gd.GpsData) -> dbc.Card:
    # A card per signal chooses what is shown below: the days of every truck next to the table, in the same order,
    # and the selected truck against the fleet.
    overview = gd.trend_overview(gps)
    signal = next(iter(overview), gd.SIGNALS[0])
    plain = {"displayModeBar": False}
    body = [
        dcc.Store(id="opp-trend-signal", data=signal), dcc.Store(id="opp-trend-unit", data=None),
        html.Div(load.signal_cards(overview, signal), id="opp-trend-cards"),
        html.P(id="opp-trend-rule", className="opp-hint mb-2"),
        dbc.Row([
            dbc.Col([_graph("opp-trend-days", scroll="x", config=plain), html.Div(id="opp-trend-legend")], xs=12, xxl=6),
            dbc.Col(html.Div(id="opp-trend-table"), xs=12, xxl=6)], className="g-3"),
        html.Div(id="opp-trend-reading", className="mt-3"),
        views.graph("opp-trend-series", scroll="x", config=plain),
    ]
    return views.panel_card(t("opp.panel.slip.title"), t("opp.panel.slip.question"), html.Div(body),
                            caption=parts.source_badge(gps, html.Span(id="opp-trend-caption")), how_to_read=t("opp.panel.slip.how"),
                            icon="fa-temperature-high", panel_id="opp-trend-card")


# ------------------------------------------------------------------------------------------------
# Recorridos
# ------------------------------------------------------------------------------------------------

HAUL_WAYS = (hauls.LOADED, hauls.EMPTY)


def hauls_tab(client: str, folder: str, units: Optional[list]) -> list:
    """Rutas: update_hauls fills the cards, the map and the tables for the direction, truck and route chosen."""
    legs = hauls.week_legs(client, folder, units)
    if legs.empty:
        return [views.empty_state(t("opp.haul.none_title"), t("opp.haul.none_text"), icon="fa-route")]
    controls = [
        _radio("opp-haul-way", HAUL_WAYS, "opp.haul.way", t("opp.haul.way")),
        _dropdown("opp-haul-unit", hauls_view.unit_options(legs), "todos", t("opp.gps.col.unit"), 180),
        _dropdown("opp-haul-route", [{"label": t("opp.haul.all_routes"), "value": "todas"}], "todas", t("opp.haul.col.route"), 210),
        _radio("opp-haul-base", MAP_BASES, "opp.map.base", t("opp.map.base")),
    ]
    route_map = views.panel_card(t("opp.panel.haul_map.title"), t("opp.panel.haul_map.question"), _graph("opp-haul-map"), controls=controls,
                                 caption=html.Span(id="opp-haul-caption"), how_to_read=t("opp.panel.haul_map.how"), icon="fa-map-location-dot",
                                 panel_id="opp-haul-map-card")
    listed = views.panel_card(t("opp.panel.haul_routes.title"), t("opp.panel.haul_routes.question"), html.Div(id="opp-haul-routes"),
                              how_to_read=t("opp.panel.haul_routes.how"), icon="fa-route")
    trucks = views.panel_card(t("opp.panel.haul_trucks.title"), t("opp.panel.haul_trucks.question"), html.Div(id="opp-haul-trucks"),
                              how_to_read=t("opp.panel.haul_trucks.how", n=hauls.MIN_TRIPS, peers=hauls.MIN_PEERS, compared=hauls.MIN_COMPARED), icon="fa-truck")
    times = views.panel_card(t("opp.panel.haul_times.title"), t("opp.panel.haul_times.question"), html.Div(id="opp-haul-times"),
                             caption=html.Strong(id="opp-haul-times-route"), how_to_read=t("opp.panel.haul_times.how"), icon="fa-stopwatch")
    return [html.Div(id="opp-haul-top", className="mb-4"), route_map, listed, trucks, times]


HORIZONS = (-480, -240, -120, -60, 60, 120, 240, 480, 720, 1440)     # minutes
OPENING_HOUR, OPENING_HORIZON = "04:00", 120
SPEEDS = (30, 120, 600)                                              # seconds of the window per second


def routes_tab(data: op.WeekData, unit: Optional[str]) -> list:
    # The query (day, hour, horizon, trucks, "Ver recorrido") on top; then what stands out; the map with its playback
    # clock; the timeline; how each truck spent its time; the material moved (with onboard weighing). It opens on a day
    # with trucks moving; the query runs then and on "Ver recorrido" (show_routes). The clock runs in the browser.
    span = routes.routes_for(data.client).rango()
    if not span:
        return [views.empty_state(t("opp.rec.no_signals_title"), t("opp.rec.no_signals_text"), icon="fa-route")]
    last = min(pd.Timestamp(span["hasta"]), pd.Timestamp(data.week.sunday) + pd.Timedelta(hours=23))
    first = max(pd.Timestamp(span["desde"]), pd.Timestamp(data.week.monday))
    default_day = last.date() if last >= first else data.week.monday
    selected = [unit] if unit and unit in span["unidades"] else span["unidades"][:1]
    if last >= first:
        day, active = routes.routes_for(data.client).sugerencia(first, last, OPENING_HOUR, OPENING_HORIZON, unit)
        default_day, selected = day or default_day, active or selected
    form = dbc.Row([
        dbc.Col(views.control(t("opp.rec.day"), dcc.DatePickerSingle(
            id="opp-rec-day", date=default_day, min_date_allowed=pd.Timestamp(span["desde"]).date(),
            max_date_allowed=pd.Timestamp(span["hasta"]).date(), display_format="DD-MM-YYYY", first_day_of_week=1),
            "opp-rec-day"), xs=6, md="auto"),
        dbc.Col(views.control(t("opp.rec.hour"), dcc.Dropdown(
            id="opp-rec-hour", value=OPENING_HOUR, clearable=False,
            options=[f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)]), "opp-rec-hour", width=110), xs=6, md="auto"),
        dbc.Col(views.control(t("opp.rec.horizon"), dcc.Dropdown(
            id="opp-rec-horizon", value=OPENING_HORIZON, clearable=False,
            options=[{"label": t("opp.rec.horizon_option", sign="+" if m > 0 else "−",
                                 h=f"{abs(m) / 60:g}".replace(".", ",")), "value": m} for m in HORIZONS]),
            "opp-rec-horizon", width=150), xs=6, md="auto"),
        dbc.Col(views.control(t("opp.rec.units"), dcc.Dropdown(
            id="opp-rec-units", value=selected, multi=True, options=routes_view.unit_options(span["unidades"], data.camiones)),
            "opp-rec-units", width=320), xs=12, md=True),
        dbc.Col(html.Button([html.I(className="fas fa-route me-2", **{"aria-hidden": "true"}), t("opp.rec.go")],
                            id="opp-rec-go", n_clicks=0, type="button", className="btn btn-primary"),
                xs=12, md="auto", className="d-flex align-items-end"),
    ], className="g-3 align-items-end")
    note = html.P(t("opp.rec.range", start=_stamp(span["desde"]), end=_stamp(span["hasta"])),
                  className="opp-hint mt-2 mb-0")
    query = dbc.Card(dbc.CardBody([form, note]), className="shadow-sm mb-4 opp-panel")
    play = html.Div([
        html.Button(html.I(id="opp-rec-play-icon", className="fas fa-play", **{"aria-hidden": "true"}), id="opp-rec-play", n_clicks=0,
                    type="button", className="btn btn-primary opp-rec__button",
                    title=t("opp.rec.play"), **{"aria-label": t("opp.rec.play")}),
        html.Div(dcc.Slider(id="opp-rec-t", min=0, max=1, step=1, value=0, marks=None, updatemode="drag",
                            allow_direct_input=False), className="opp-rec__slider"),
        html.Span("—", id="opp-rec-clock", className="opp-rec__clock"),
        dcc.Dropdown(id="opp-rec-speed", value=SPEEDS[1], clearable=False, searchable=False, style={"width": "90px"},
                     options=[{"label": f"×{s}", "value": s} for s in SPEEDS]),
        dcc.Interval(id="opp-rec-tick", interval=200, disabled=True),
        dcc.Store(id="opp-rec-data", storage_type="memory"),
    ], className="opp-rec__play")
    route_map = views.panel_card(
        t("opp.panel.routes_map.title"), t("opp.panel.routes_map.question"),
        html.Div([play, views.graph("opp-rec-map", figure=routes_view.route_map(None)), routes_view.map_legend()]),
        caption=html.Span(id="opp-rec-caption"), how_to_read=t("opp.panel.routes_map.how"),
        icon="fa-route", panel_id="opp-rec-map-card")
    summary = views.panel_card(
        t("opp.panel.routes_summary.title"), t("opp.panel.routes_summary.question"),
        dcc.Loading(html.Div(routes_view.summary_table(None), id="opp-rec-summary"), type="circle", delay_show=250),
        how_to_read=t("opp.panel.routes_summary.how"), icon="fa-list-check")
    line = views.panel_card(
        t("opp.panel.routes_timeline.title"), t("opp.panel.routes_timeline.question"),
        views.graph("opp-rec-timeline", figure=routes_view.timeline(None)),
        how_to_read=t("opp.panel.routes_timeline.how"), icon="fa-timeline")
    return [query, html.Div(id="opp-rec-top", className="mb-4"), route_map, line, summary, html.Div(id="opp-rec-payload")]


def _stamp(value: str) -> str:
    return pd.Timestamp(value).strftime("%d-%m-%Y %H:%M")


# ------------------------------------------------------------------------------------------------
# Pieces of the other tabs
# ------------------------------------------------------------------------------------------------

def unit_gps_card(client: str, unit: Optional[str]) -> dbc.Card:
    """Evidencia por unidad: rendered with the page's unit; update_unit_gps redraws it when the unit changes."""
    gps = gd.load_gps(client)
    return views.panel_card(
        t("opp.panel.unit_gps.title"), t("opp.panel.unit_gps.question"),
        dcc.Loading(html.Div(parts.unit_gps(gps, unit), id="opp-unit-gps"), type="circle", delay_show=250),
        caption=parts.source_badge(gps), how_to_read=t("opp.panel.unit_gps.how"), icon="fa-satellite", panel_id="opp-unit-gps-card")


def quality_item(client: str) -> dbc.AccordionItem:
    """"Supuestos y calidad", next to what IV and the decision mean."""
    return dbc.AccordionItem(html.Div(parts.quality(gd.load_gps(client)), id="opp-quality"), title=t("opp.gps.quality.title"), item_id="quality")


def persistence_note(client: str, units) -> Optional[html.Div]:
    """Under the fleet card's title: the units that go below their peers over the whole period."""
    gps = gd.load_gps(client)
    if gps is None or not gd.present(gps.vista_camion):
        return None
    found = gd.persistence(gps, units)
    text = "; ".join(t(f"opp.gps.persistence.list.{key}", units=", ".join(found[state]))
                     for state, key in ((gd.CONFIRMED, "confirmado"), (gd.TO_CONFIRM, "a_confirmar")) if found[state])
    return html.Div(t("opp.gps.persistence.note", period=parts.period(gps), text=text or t("opp.gps.persistence.none")),
                    className="opp-hint d-block mt-1", title=t("opp.gps.persistence.help"))

"""Operación y rendimiento > Rutas: map, cards and tables (data in src/data/operation_performance_hauls.py)."""

from __future__ import annotations

from typing import Dict, List, Optional

import pandas as pd
import plotly.graph_objects as go
from dash import html

from dashboard.components.operation_performance_charts import HOVER, _map_layout, empty_figure, fmt
from dashboard.components.operation_performance_gps import (AREA_FILL, BLUE_RGB, FUEL_COLOR, _fit, _joined, _set_view, bar_cell, cell, highlight,
                                                           highlights, missing, pct, shade, signed, table)
from src.data import operation_performance as op
from src.data import operation_performance_gps as gd
from src.data import operation_performance_hauls as hauls
from src.i18n import t

ROUTE_COLORS = ("#00b4ff", "#ff8c1a", "#39d353", "#ff3b6b", "#b388ff", "#ffe14d", "#ff6ef5", "#00e5c3")
OTHER_COLOR = "#cbd5e1"
MAP_HEIGHT = 560
DRAWN_TRIPS = 25                    # trips of the selected route drawn under its usual path
ROUTE_BUTTON, UNIT_BUTTON = "opp-haul-route-btn", "opp-haul-unit-btn"


def place(name: str) -> str:
    return t("opp.haul.elsewhere") if name == hauls.ELSEWHERE else name


def route_label(route: str) -> str:
    """"C1|D1" -> "C1 → D1"."""
    return " → ".join(place(p) for p in str(route).split("|"))


def route_colors(routes: pd.DataFrame) -> Dict[str, str]:
    """A color for each of the busiest routes; the rest share a gray one."""
    return dict(zip(routes["ruta"], ROUTE_COLORS))


def _difference(value) -> str:
    return "—" if missing(value) else f"{signed(100 * value, 0)} %"


def _tone(value) -> str:
    """More time than the others, warmer; less, bluer (the classes of the fuel tables: 5 % and 7.5 %)."""
    return gd.fuel_class(None if missing(value) else 1 + value) or "mid"


def _difference_cell(value) -> html.Td:
    if missing(value):
        return cell("—", title=t("opp.haul.dif_missing", n=hauls.MIN_TRIPS))
    _accent, background, ink = FUEL_COLOR[_tone(value)]
    return cell(html.Strong(_difference(value)), style={"background": background, "color": ink})


def _button(kind: str, key: str, value: str, label, title: str) -> html.Button:
    return html.Button(label, id={"type": kind, key: value}, n_clicks=0, type="button", className="oil-unit-btn", title=title)


# ------------------------------------------------------------------------------------------------

def cards(routes: pd.DataFrame, trucks: pd.DataFrame, overview: pd.DataFrame) -> Optional[html.Div]:
    """The busiest route, the longest one, how many concentrate the trips and the truck slowest on its own routes."""
    if routes.empty:
        return None
    first, often = routes.iloc[0], routes[routes["viajes"] >= hauls.MIN_TRIPS]
    longest = (often if not often.empty else routes).sort_values("km").iloc[-1]
    main = int((routes["parte"].cumsum() < 0.8).sum()) + 1
    out = [
        highlight("low1", t("opp.haul.top.most"), None, route_label(first["ruta"]),
                  t("opp.haul.top.most_detail", n=fmt(first["viajes"], 0), pct=pct(first["parte"]), units=int(first["camiones"]))),
        highlight("mid", t("opp.haul.top.longest"), None, route_label(longest["ruta"]),
                  t("opp.haul.top.longest_detail", km=fmt(longest["km"], 1), minutes=fmt(longest["minutos"], 0), n=fmt(longest["viajes"], 0))),
        highlight("mid", t("opp.haul.top.main"), None, t("opp.gps.top.of", n=main, total=len(routes)),
                  t("opp.haul.top.main_detail", pct=pct(routes["parte"].head(main).sum()))),
    ]
    known = overview[overview["dif"].notna()].sort_values("dif")
    if not known.empty:
        slow = known.iloc[-1]
        out.append(highlight(_tone(slow["dif"]), t("opp.haul.top.slow"), slow["unidad"], _difference(slow["dif"]), t("opp.haul.top.slow_detail")))
    return highlights(out)


def _base_layers(fig: go.Figure, gps: Optional[gd.GpsData]) -> None:
    if gps is None:
        return
    if gd.present(gps.mapa_tramos):
        lats, lons = _joined(gps.mapa_tramos[gps.mapa_tramos["tipo"] == "tramo"])
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "rgba(255,255,255,0.45)", "width": 1}, hoverinfo="skip", showlegend=False))
    if gd.present(gps.areas):
        for kind, frame in gps.areas.groupby("tipo"):
            lats, lons = _joined(frame, close=True)
            fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", fill="toself", fillcolor=AREA_FILL.get(kind, AREA_FILL["carga"]),
                                        line={"color": "rgba(255,255,255,0.8)", "width": 1}, hoverinfo="skip", showlegend=False))


def _place_labels(fig: go.Figure, gps: Optional[gd.GpsData], used: set) -> None:
    if gps is None or not gd.present(gps.areas):
        return
    names = hauls.area_names(gps.areas)
    areas = gps.areas.assign(nombre=gps.areas["area_id"].map(names))
    areas = areas[areas["nombre"].isin(used)]
    fig.add_trace(go.Scattermap(lat=areas["lat"], lon=areas["lon"], mode="markers+text", text=areas["nombre"], showlegend=False,
                                marker={"size": 26, "color": ["#e09f3e" if n.startswith("C") else "#2a9d8f" for n in areas["nombre"]]},
                                textfont={"size": 12, "color": "#1f2933"}, textposition="middle center",
                                hovertext=[t(f"opp.haul.place.{'load' if n.startswith('C') else 'dump'}", name=n) for n in areas["nombre"]], hoverinfo="text"))


def route_map(routes: pd.DataFrame, lines: Dict[str, dict], trips: List[dict], selected: Optional[str], gps: Optional[gd.GpsData],
              base: str, revision: str) -> go.Figure:
    """The usual path of each route, wider the more trips: the gray ones at the bottom, then the busiest, so that the
    others show on a shared road. With a route selected, only that one, over a sample of its trips."""
    shown = routes[routes["ruta"] == selected] if selected else routes
    shown = shown[shown["ruta"].map(lambda r: bool(lines.get(r, {}).get("lat")))]
    if shown.empty:
        return empty_figure(t("opp.haul.empty_map"), height=MAP_HEIGHT)
    fig, palette = go.Figure(), route_colors(routes)
    _base_layers(fig, gps)
    if trips:
        lats = [v for trip in trips for v in [*trip["lat"], None]]
        lons = [v for trip in trips for v in [*trip["lon"], None]]
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "#e2e8f0", "width": 1.5}, opacity=0.7,
                                    name=t("opp.haul.map.trips", n=len(trips)), hoverinfo="skip", showlegend=True))
    top = float(shown["viajes"].max())
    for r in sorted(shown.itertuples(), key=lambda r: r.ruta in palette):
        line = lines[r.ruta]
        text = t("opp.haul.map.hover", route=route_label(r.ruta), n=fmt(r.viajes, 0), units=r.camiones, km=fmt(r.km, 1), minutes=fmt(r.minutos, 0))
        fig.add_trace(go.Scattermap(lat=line["lat"], lon=line["lon"], mode="lines", name=route_label(r.ruta), text=[text] * len(line["lat"]),
                                    line={"color": palette.get(r.ruta, OTHER_COLOR), "width": 5 if selected else 2 + 9 * (r.viajes / top) ** 0.5},
                                    hoverinfo="text", showlegend=bool(selected) or r.ruta in palette))
    _place_labels(fig, gps, {p for r in shown["ruta"] for p in r.split("|")})
    points = pd.DataFrame({"lat": [v for r in shown["ruta"] for v in lines[r]["lat"] if v is not None],
                           "lon": [v for r in shown["ruta"] for v in lines[r]["lon"] if v is not None]})
    _map_layout(fig, points, base, revision=revision, legend=True)
    fig.update_layout(height=MAP_HEIGHT, hoverlabel=HOVER, legend={"title": {"text": t("opp.haul.map.legend_one" if selected else "opp.haul.map.legend")}})
    _set_view(fig, _fit(points["lat"], points["lon"], MAP_HEIGHT))
    return fig


def routes_table(routes: pd.DataFrame, selected: Optional[str]) -> html.Div:
    if routes.empty:
        return html.P(t("opp.haul.empty"), className="text-muted")
    palette, top = route_colors(routes), float(routes["viajes"].max())
    rows = [html.Tr([
        html.Th([html.Span(className="opp-gps__swatch me-2", style={"background": palette.get(r.ruta, OTHER_COLOR)}),
                 _button(ROUTE_BUTTON, "route", r.ruta, route_label(r.ruta), t("opp.haul.pick_route"))], scope="row", className="oil-col-left"),
        bar_cell(fmt(r.viajes, 0), r.viajes / top, BLUE_RGB), cell(pct(r.parte)), cell(fmt(r.camiones, 0)),
        cell(fmt(r.km, 1)), cell(fmt(r.minutos, 0)), cell(fmt(r.kmh, 0)),
    ], className="is-selected" if r.ruta == selected else None) for r in routes.itertuples()]
    return table([(t("opp.haul.col.route"), "left"), (t("opp.haul.col.trips"), "right"), (t("opp.haul.col.share"), "right"),
                  (t("opp.haul.col.trucks"), "right"), (t("opp.haul.col.km"), "right"), (t("opp.haul.col.minutes"), "right"),
                  (t("opp.haul.col.speed"), "right")], rows, label=t("opp.panel.haul_routes.title"), max_height=MAP_HEIGHT)


MATRIX_ROUTES = 8


def matrix_table(routes: pd.DataFrame, trucks: pd.DataFrame, overview: pd.DataFrame, unit: Optional[str], selected: Optional[str]) -> html.Div:
    """Trips of each truck on each of the busiest routes, darker the larger the share of the truck's own trips."""
    if overview.empty:
        return html.P(t("opp.haul.empty"), className="text-muted")
    columns = routes["ruta"].head(MATRIX_ROUTES).tolist()
    trips = trucks.pivot_table(index="unidad", columns="ruta", values="viajes", aggfunc="sum", fill_value=0)
    rows = []
    for r in overview.itertuples():
        mine = [int(trips.at[r.unidad, c]) if c in trips else 0 for c in columns]
        rest = r.viajes - sum(mine)
        rows.append(html.Tr([
            html.Th(_button(UNIT_BUTTON, "unit", r.unidad, r.unidad, t("opp.haul.pick_unit")), scope="row", className="oil-col-left"),
            *[cell(fmt(n, 0), style=shade(BLUE_RGB, n / r.viajes)) if n else cell("·", style={"color": "#94a3b8"}) for n in mine],
            *([cell(fmt(rest, 0) if rest else "·")] if len(routes) > len(columns) else []),
            cell(html.Strong(fmt(r.viajes, 0))), cell(fmt(r.rutas, 0)), _difference_cell(r.dif),
        ], className="is-selected" if r.unidad == unit else None))
    return table([(t("opp.gps.col.unit"), "left"), *[(route_label(c) + (" ▼" if c == selected else ""), "right") for c in columns],
                  *([(t("opp.haul.col.rest"), "right")] if len(routes) > len(columns) else []), (t("opp.haul.col.total"), "right"),
                  (t("opp.haul.col.routes"), "right"), (t("opp.haul.col.dif"), "right", t("opp.haul.col.dif_help"))],
                 rows, label=t("opp.panel.haul_trucks.title"), max_height=460)


def times_table(trucks: pd.DataFrame, route: Optional[str], unit: Optional[str]) -> html.Div:
    """The trucks of one route, the one that takes the longest against the others first."""
    mine = trucks[trucks["ruta"] == route]
    if mine.empty:
        return html.P(t("opp.haul.empty"), className="text-muted")
    rows = [html.Tr([
        html.Th(r.unidad, scope="row", className="oil-col-left"),
        cell(fmt(r.viajes, 0)), cell(fmt(r.km, 1)), cell(fmt(r.minutos, 1)), cell(fmt(r.otros, 1) if not missing(r.otros) else "—"), _difference_cell(r.dif),
    ], className="is-selected" if r.unidad == unit else None) for r in mine.itertuples()]
    return table([(t("opp.gps.col.unit"), "left"), (t("opp.haul.col.trips"), "right"), (t("opp.haul.col.km"), "right"), (t("opp.haul.col.minutes"), "right"),
                  (t("opp.haul.col.others"), "right"), (t("opp.haul.col.dif"), "right", t("opp.haul.col.dif_help"))],
                 rows, label=t("opp.panel.haul_times.title"), max_height=460)


def unit_options(legs: pd.DataFrame) -> list:
    return [{"label": t("opp.haul.all_units"), "value": "todos"}] + [{"label": u, "value": u} for u in op.sort_units(legs["unidad"].unique())]


def route_options(routes: pd.DataFrame) -> list:
    return [{"label": t("opp.haul.all_routes"), "value": "todas"}] + [
        {"label": f"{route_label(r.ruta)} ({fmt(r.viajes, 0)})", "value": r.ruta} for r in routes.itertuples()]

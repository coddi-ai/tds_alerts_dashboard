"""Operación y rendimiento: figures and tables of what GPS Analytics publishes for the whole period (data and
rules in src/data/operation_performance_gps.py): the road map, the portfolio of slow sectors, grade and speed
(Caminos); the unit's GPS sheet (Evidencia por unidad); and how solid the diagnosis is (Supuestos y calidad).

Pure functions: tables in, figures and components out. The cards around them are laid out in
dashboard/tabs/tab_operation_performance_gps.py.
"""

from __future__ import annotations

from typing import Optional, Sequence

import dash_bootstrap_components as dbc
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import html

from dashboard.components.oil_ui import NEUTRAL
from dashboard.components.operation_performance_charts import _map_layout, _style, empty_figure, fmt
from dashboard.components.operation_performance_views import _stat, graph
from shared.severity import SEVERITY_TIERS
from src.data import operation_performance_gps as gd
from src.i18n import t

SECTOR_BUTTON = "opp-road-sector-btn"       # pattern id type of a sector of the portfolio table
PARTIAL_TONE = {"bg": "#fef9c3", "text": "#854d0e", "border": "#fde68a"}
SOURCE_TONE = {"bg": "#dcfce7", "text": "#166534", "border": "#bbf7d0"}
# Loading and dumping are work: amber and green; the reds are the time stopped without either.
STOP_COLOR = {"carga": "#e09f3e", "descarga": "#2a9d8f", "espera": "#b3261e", "otra": "#dc8d80"}
HOVER = {"font": {"color": "#1f2933"}, "align": "left"}      # plotly takes the text color from the mark: pale on pale
# (bar, cell background, cell text) of each class: from well under the median of the model to well over it.
FUEL_COLOR = {"low2": ("#1f5f8b", "#c5dcea", "#123a56"), "low1": ("#8fb8d0", "#e6f0f6", "#1f4e6e"), "mid": ("#cbd2d9", "#f4f5f7", "#334155"),
              "high1": ("#f0c566", "#fdf0cd", "#6b4a00"), "high2": ("#e07b39", "#f9cfae", "#7a3300"), "high3": ("#b3261e", "#e79a90", "#5c0f0a"),
              "ok": ("#2a9d8f", "#d9f0eb", "#115e52")}
ORANGE_RGB, BLUE_RGB, GREEN_RGB = "224,123,57", "95,155,195", "42,157,143"


# ------------------------------------------------------------------------------------------------
# Shared pieces
# ------------------------------------------------------------------------------------------------

def missing(value) -> bool:
    return value is None or pd.isna(value)


def pct(share, decimals: int = 0) -> str:
    """0,23 -> "23 %"."""
    return "—" if missing(share) else f"{fmt(100 * share, decimals)} %"


def signed(value, decimals: int = 1) -> str:
    if missing(value):
        return "—"
    value = round(float(value), decimals) + 0.0         # a change that rounds to nothing has no sign
    return ("+" if value > 0 else "") + fmt(value, decimals)


def chip(text: str, tone: dict, title: Optional[str] = None) -> html.Span:
    return html.Span(text, className="kpi-chip opp-gps__chip", title=title,
                     style={"background": tone["bg"], "color": tone["text"], "borderColor": tone.get("border", tone["bg"])})


def table(headers: Sequence[tuple], rows: list, label: Optional[str] = None, max_height: Optional[int] = None) -> html.Div:
    """An .oil-table inside its own scroll; `headers` = (text, "left" | "right" | "center"[, title])."""
    head = html.Tr([html.Th(h[0], className=f"oil-col-{h[1]}", title=h[2] if len(h) > 2 else None) for h in headers])
    attrs = {"aria-label": label} if label else {}
    return html.Div(html.Table([html.Thead(head), html.Tbody(rows)], className="oil-table opp-gps__table", **attrs),
                    className="opp-ftable__scroll", style={"maxHeight": f"{max_height}px"} if max_height else None)


def cell(content, align: str = "right", **attrs) -> html.Td:
    return html.Td(content, className=f"oil-col-{align}", **attrs)


def shade(rgb: str, share: float) -> dict:
    """A cell darker the larger its share (0 to 1): a comparison between the rows shown, not a threshold."""
    return {"background": f"rgba({rgb},{0.08 + 0.6 * min(max(share, 0), 1):.2f})", "fontWeight": 700 if share >= 0.999 else 400}


def bar_cell(text: str, share: float, rgb: str = ORANGE_RGB) -> html.Td:
    """A figure over a bar as long as its share of the largest one."""
    width = 100 * min(max(share, 0), 1)
    return cell(text, style={"background": f"linear-gradient(90deg, rgba({rgb},0.45) {width:.0f}%, transparent {width:.0f}%)",
                             "fontWeight": 700 if share >= 0.999 else 400})


def highlight(tone: str, title: str, unit, value: str, detail, help_text: Optional[str] = None) -> html.Div:
    """A card of what stands out, in the color of its tone; `unit` goes before the figure."""
    accent, background, ink = FUEL_COLOR[tone]
    return html.Div([
        html.Div(title, className="opp-trend__name"),
        html.Div([html.Span(unit, className="opp-rec__unit") if unit else None, value], className="opp-fuel__rel"),
        html.Div(detail, className="opp-fuel__value"),
    ], className="opp-fuel__leader", title=help_text, style={"background": background, "borderColor": accent, "color": ink})


def highlights(cards: Sequence) -> html.Div:
    return html.Div([c for c in cards if c is not None], className="opp-fuel__leaders")


def week_label(week) -> str:
    """"2026-W44" or "W44" -> "S44" (W44 in English), like the rest of the page."""
    return t("opp.axis.week_short", n=str(week).split("-")[-1].lstrip("W"))


def period(gps: Optional[gd.GpsData]) -> str:
    """"S44–S48": the comparable weeks the tables cover."""
    weeks = gps.weeks if gps is not None else []
    return "—" if not weeks else week_label(weeks[0]) if len(weeks) == 1 else f"{week_label(weeks[0])}–{week_label(weeks[-1])}"


def source_badge(gps: Optional[gd.GpsData], extra=None) -> html.Div:
    """"GPS Analytics · W44–W48": the card's source and the weeks it covers (never the week filter's)."""
    badge = html.Span(t("opp.gps.source", period=period(gps)), className="kpi-chip opp-gps__chip",
                      style={"background": SOURCE_TONE["bg"], "color": SOURCE_TONE["text"], "borderColor": SOURCE_TONE["border"]})
    return html.Div([extra, badge] if extra is not None else [badge], className="opp-gps__caption")


def notice(text) -> html.Div:
    return html.Div([html.I(className="fas fa-circle-info me-2", **{"aria-hidden": "true"}), text],
                    className="alert alert-light border mb-4 opp-gps__notice")


def legend_row(items: Sequence[tuple]) -> html.Div:
    """Swatches under a figure: (color, text)."""
    return html.Div([html.Span([html.Span(className="opp-gps__swatch", style={"background": color}), text])
                     for color, text in items], className="opp-gps__legend")


def _joined(frame: pd.DataFrame, close: bool = False, lat: str = "lats", lon: str = "lons") -> tuple:
    """Every polyline (or polygon) of `frame` in one trace, separated by None."""
    lats, lons = [], []
    for la, lo in zip(frame[lat], frame[lon]):
        la, lo = list(la), list(lo)
        if close and la:
            la, lo = la + [la[0]], lo + [lo[0]]
        lats += la + [None]
        lons += lo + [None]
    return lats, lons


def _hover_lines(frame: pd.DataFrame, texts: Sequence[str]) -> tuple:
    lats, lons, hover = [], [], []
    for la, lo, text in zip(frame["lats"], frame["lons"], texts):
        lats += list(la) + [None]
        lons += list(lo) + [None]
        hover += [text] * len(la) + [None]
    return lats, lons, hover


def _points(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"lat": [v for la in frame["lats"] for v in la], "lon": [v for lo in frame["lons"] for v in lo]})


GPS_MAP_HEIGHT = 700
GPS_MAP_FIT_WIDTH = 640      # px of the map card (7 of 12 columns on a desktop)


def _fit(lat: pd.Series, lon: pd.Series, height: int = GPS_MAP_HEIGHT) -> dict:
    """Center and zoom that fit the network in a map GPS_MAP_FIT_WIDTH wide and `height` tall (512 px tiles)."""
    center_lat = float((lat.max() + lat.min()) / 2)
    lat_span = max(float(lat.max() - lat.min()), 0.002) / np.cos(np.radians(center_lat))
    lon_span = max(float(lon.max() - lon.min()), 0.002)
    fit = min(np.log2(GPS_MAP_FIT_WIDTH * 360 / (512 * lon_span)), np.log2(height * 360 / (512 * lat_span)))
    return {"center": {"lat": center_lat, "lon": float((lon.max() + lon.min()) / 2)},
            "zoom": float(np.clip(fit - np.log2(1.08), 9, 16.5))}


def _set_view(fig: go.Figure, view: dict) -> None:
    fig.update_layout(map={"center": view["center"], "zoom": view["zoom"]})


# ------------------------------------------------------------------------------------------------
# Caminos > Zonas
# ------------------------------------------------------------------------------------------------

AREA_FILL = {"carga": "rgba(224,159,62,0.45)", "descarga": "rgba(42,157,143,0.45)",
             "carga y descarga": "rgba(125,133,92,0.45)"}
SECTOR_SCALE = ("#fde68a", "#fbbf24", "#f97316", "#dc2626", "#7f1d1d")     # slow 1 week ... every week
TRAFFIC_WIDTHS = ((0.0, 1.5), (0.33, 3.0), (0.66, 4.5))                    # share of the busiest section -> px
SELECTED_ZOOM = 15.5


def lost_time(hours) -> str:
    """"1,2 h" or "4 min"."""
    if missing(hours):
        return "—"
    return f"{fmt(hours, 1)} h" if hours >= 1 else f"{fmt(60 * hours, 0 if hours >= 0.05 else 1)} min"


def priority_label(priority) -> str:
    return t(f"opp.gps.priority.{str(priority).replace(' ', '_')}")


def _areas(fig: go.Figure, gps: gd.GpsData) -> None:
    if not gd.present(gps.areas):
        return
    for kind, frame in gps.areas.groupby("tipo"):
        lats, lons = _joined(frame, close=True)
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", fill="toself",
                                    fillcolor=AREA_FILL.get(kind, "rgba(150,150,150,.4)"), line={"color": "#ffffff", "width": 1},
                                    name=t(f"opp.gps.map.area.{kind.replace(' ', '_')}"), hoverinfo="skip"))


def road_map_figure(gps: Optional[gd.GpsData], base: str = "satelite", zones: Optional[str] = None,
                    selected: Optional[int] = None) -> go.Figure:
    """GPS Analytics' clean road map: one line per road section (wider = more traffic), its slow parts (P08) in
    red, the loading and dumping areas, the portfolio's sectors as polygons colored by how many weeks they were
    slow (thick border: persistent) and, on request, the zones where trucks stop. A legend entry hides or shows
    its layer; `selected` (a sector's rank) is outlined and centered."""
    if gps is None or not gd.present(gps.mapa_tramos):
        return empty_figure(t("opp.gps.map.empty"), height=GPS_MAP_HEIGHT)
    pieces = gps.mapa_tramos
    fig = go.Figure()
    _areas(fig, gps)
    road = pieces[pieces["tipo"] == "tramo"]
    share = road["pasos"] / max(float(road["pasos"].max() or 1), 1.0)
    bounds = [b for b, _ in TRAFFIC_WIDTHS[1:]] + [1.01]
    for (low, width), high in zip(TRAFFIC_WIDTHS, bounds):
        lats, lons = _joined(road[(share >= low) & (share < high)])
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "#ffffff", "width": width},
                                    name=t("opp.gps.map.road"), legendgroup="road", showlegend=low == 0.0, hoverinfo="skip"))
    slow = pieces[pieces["tipo"] == "lento"]
    if not slow.empty:
        texts = [t("opp.gps.map.slow_hover", ratio=pct(r), lost=fmt((s or 0) / 60, 1))
                 for r, s in zip(slow["razon_velocidad"], slow["segundos_perdidos"].fillna(0))]
        lats, lons, hover = _hover_lines(slow, texts)
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "#d6271d", "width": 5},
                                    name=t("opp.gps.map.slow"), text=hover, hoverinfo="text"))
    sectors = gd.sectors(gps)
    if not sectors.empty:
        _sector_layer(fig, sectors, selected, "#ffffff" if base == "satelite" else "#1f2933")
    stops = gd.stop_zones(gps, zones)
    if not stops.empty:
        top = max(float(stops["horas"].max()), 0.01)
        for kind in gd.ZONE_TYPES:
            part = stops[stops["tipo_principal"] == kind]
            if part.empty:
                continue
            fig.add_trace(go.Scattermap(
                lat=part["lat"], lon=part["lon"], mode="markers", name=t("opp.gps.map.zone", kind=t(f"opp.gps.zone.{kind}").lower()),
                marker={"size": 6 + 22 * np.sqrt(part["horas"] / top), "color": STOP_COLOR[kind], "opacity": 0.85},
                text=[t("opp.gps.map.zone_hover", kind=t(f"opp.gps.zone.{kind}").lower(), hours=fmt(r.horas, 1), visits=fmt(r.visitas, 0),
                        units=int(r.unidades), load=fmt(r.horas_carga, 1), dump=fmt(r.horas_descarga, 1), wait=fmt(r.horas_espera, 1))
                      for r in part.itertuples()], hoverinfo="text"))
    points = _points(road)
    _map_layout(fig, points, base, revision=f"gps-{gps.client}-{selected}", legend=True)
    fig.update_layout(height=GPS_MAP_HEIGHT, legend={"title": {"text": t("opp.gps.map.legend")}})
    _set_view(fig, _fit(points["lat"], points["lon"]))
    if selected is not None and not sectors.empty:
        chosen = sectors[sectors["rango"] == selected]
        if not chosen.empty and not missing(chosen.iloc[0]["lat"]):
            _set_view(fig, {"center": {"lat": float(chosen.iloc[0]["lat"]), "lon": float(chosen.iloc[0]["lon"])}, "zoom": SELECTED_ZOOM})
    return fig


def road_highlights(gps: Optional[gd.GpsData]) -> html.Div:
    """What stands out on the roads: the sector that loses the most time, all of them, the persistent ones and the
    zone where trucks wait the most."""
    summary = gd.portfolio_summary(gd.sectors(gps))
    cards = []
    if summary:
        worst, lasting = summary["peor"], summary["persistentes"]
        weeks = len(gd.sector_weeks(worst)) or len(gps.weeks)
        cards += [
            highlight("high2", t("opp.gps.top.worst"), f"#{int(worst['rango'])}", lost_time(worst["horas_perdidas_semana"]),
                      t("opp.gps.top.worst_detail", n=int(worst["semanas_candidato"]), weeks=weeks or "—")),
            highlight("mid", t("opp.gps.top.total"), None, lost_time(summary["horas"]),
                      t("opp.gps.top.total_detail", n=summary["sectores"], top=min(gd.TOP_SECTORS, summary["sectores"]), pct=pct(summary["parte_peores"]))),
            highlight("high3" if lasting else "ok", t("opp.gps.top.persistent"), None, t("opp.gps.top.of", n=len(lasting), total=summary["sectores"]),
                      t("opp.gps.top.persistent_detail", sectors=_ranks(lasting)) if lasting else t("opp.gps.top.persistent_none")),
        ]
    zones = gd.stop_zones(gps, "todas")
    if not zones.empty and zones["horas_espera"].max() > 0:
        zone = zones.loc[zones["horas_espera"].idxmax()]
        cards.append(highlight("high1", t("opp.gps.top.wait"), None, f"{fmt(zone['horas_espera'], 1)} h",
                               t("opp.gps.top.wait_detail", kind=t(f"opp.gps.zone.{zone['tipo_principal']}").lower(), units=int(zone["unidades"]),
                                 total=fmt(zones["horas_espera"].sum(), 0))))
    return highlights(cards)


def _ranks(ranks: Sequence[int], most: int = 8) -> str:
    return ", ".join(f"#{r}" for r in ranks[:most]) + (" …" if len(ranks) > most else "")


def _sector_color(weeks: int, top: int) -> str:
    return SECTOR_SCALE[min(int((weeks - 1) / max(top - 1, 1) * (len(SECTOR_SCALE) - 1)), len(SECTOR_SCALE) - 1)]


def sector_legend(sectors: pd.DataFrame) -> Optional[html.Div]:
    """The color of a sector: how many weeks it was slow."""
    if sectors.empty:
        return None
    top = max(int(sectors["semanas_candidato"].max() or 1), 1)
    items = [(_sector_color(w, top), t("opp.gps.map.weeks_one" if w == 1 else "opp.gps.map.weeks", n=w)) for w in range(1, top + 1)]
    return html.Div([html.Span(t("opp.gps.map.weeks_title"), className="opp-hint me-2"), legend_row(items),
                     html.P(t("opp.gps.map.labels", n=gd.TOP_SECTORS), className="opp-hint mb-0")], className="mt-2")


def _sector_layer(fig: go.Figure, sectors: pd.DataFrame, selected: Optional[int], ink: str = "#ffffff") -> None:
    drawn = sectors[[p is not None and np.ndim(p) == 1 and len(p) >= 3 for p in sectors["poli_lats"]]]
    top = max(int(drawn["semanas_candidato"].max() or 1), 1) if not drawn.empty else 1
    step = drawn["semanas_candidato"].map(lambda w: _sector_color(int(w), top))
    first = True
    groups = drawn.groupby([step, drawn["persistente"].astype(bool)])
    for (color, persistent), part in sorted(groups, key=lambda g: (SECTOR_SCALE.index(g[0][0]), g[0][1])):
        lats, lons = _joined(part, close=True, lat="poli_lats", lon="poli_lons")
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", fill="toself", fillcolor=color, opacity=0.75,
                                    line={"color": "#1f2933", "width": 3 if persistent else 1}, name=t("opp.gps.map.sector"),
                                    legendgroup="sector", showlegend=first, hoverinfo="skip"))
        first = False
    if selected is not None:
        lats, lons = _joined(drawn[drawn["rango"] == selected], close=True, lat="poli_lats", lon="poli_lons")
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "#00e5ff", "width": 5},
                                    name=t("opp.gps.map.selected"), showlegend=False, hoverinfo="skip"))
    # Neighbors get their number on opposite sides: the map drops a text that touches another.
    named = sectors[sectors["rango"].isin(gd.portfolio_summary(sectors)["peores"])].sort_values("lat")
    for side, part in (("middle right", named.iloc[::2]), ("middle left", named.iloc[1::2])):
        fig.add_trace(go.Scattermap(lat=part["lat"], lon=part["lon"], mode="markers+text", marker={"size": 7, "color": "#1f2933"},
                                    text=[f" #{int(r)} " for r in part["rango"]], textposition=side, textfont={"color": ink, "size": 17},
                                    legendgroup="sector", showlegend=False, hoverinfo="skip"))
    # The polygon's own hover only answers on its border: a dot on each sector carries it, and the click.
    fig.add_trace(go.Scattermap(
        lat=sectors["lat"], lon=sectors["lon"], mode="markers", marker={"size": 7, "color": "#1f2933"}, legendgroup="sector",
        showlegend=False, name=t("opp.gps.map.sector"), customdata=[["sector", int(r)] for r in sectors["rango"]],
        text=[t("opp.gps.map.sector_hover", rank=int(r.rango), weeks=int(r.semanas_candidato), priority=priority_label(r.prioridad),
                lost=lost_time(r.horas_perdidas_semana)) for r in sectors.itertuples()], hoverinfo="text"))


def road_map_caption(gps: Optional[gd.GpsData]) -> str:
    if gps is None or not gd.present(gps.mapa_tramos):
        return ""
    pieces = gps.mapa_tramos
    return t("opp.gps.map.caption", sections=int(pieces.loc[pieces["tipo"] == "tramo", "tramo_id"].nunique()),
             slow=int((pieces["tipo"] == "lento").sum()), sectors=len(gd.sectors(gps)),
             areas=0 if gps.areas is None else len(gps.areas))


def _week_strip(sector, top: float) -> html.Div:
    """One square per comparable week, darker the more time was lost on the sector."""
    weeks = gd.sector_weeks(sector)
    if weeks.empty:
        return html.Span("—")
    return html.Div([html.Span(style={"background": f"rgba({ORANGE_RGB},{0.2 + 0.8 * (r.horas / top) ** 0.5:.2f})" if r.horas > 0 else "#eef1f4"},
                               title=f"{week_label(r.semana)}: {lost_time(r.horas)}") for r in weeks.itertuples()], className="opp-gps__weeks")


def sectors_table(sectors: pd.DataFrame, selected: Optional[int] = None) -> html.Div:
    """The road portfolio in its own order, with a bar for the time lost and a square per week; a click on a sector's
    number shows it on the map. The state of the field check is a column only once one sector has it."""
    if sectors.empty:
        return html.P(t("opp.gps.sectors.empty"), className="text-muted mb-0")
    field = sectors["confirmacion_terreno"].fillna("").astype(str) if "confirmacion_terreno" in sectors else pd.Series("", index=sectors.index)
    checked = not field.isin(["", "pendiente"]).all()
    most = max(float(sectors["horas_perdidas_semana"].max()), 1e-9)
    top_week = max([float(gd.sector_weeks(r)["horas"].max()) for _, r in sectors.iterrows() if not gd.sector_weeks(r).empty] or [0.0]) or 1.0
    tones = {"persistente": FUEL_COLOR["high3"], "intermitente": FUEL_COLOR["high1"]}
    rows = []
    for i, r in sectors.iterrows():
        rank = int(r["rango"])
        accent, background, ink = tones.get("persistente" if r["persistente"] else r["prioridad"], FUEL_COLOR["mid"])
        routes = [x.strip() for x in str(r["rutas"] or "").split(",") if x.strip() and x.strip() != "nan"]
        rows.append(html.Tr([
            html.Th(html.Button(f"#{rank}", id={"type": SECTOR_BUTTON, "rank": rank}, n_clicks=0, type="button",
                                className="oil-unit-btn", title=t("opp.gps.sectors.open")), scope="row", className="oil-col-left"),
            cell(chip(priority_label(r["prioridad"]), {"bg": background, "text": ink, "border": accent}), "center"),
            bar_cell(lost_time(r["horas_perdidas_semana"]), float(r["horas_perdidas_semana"] or 0) / most),
            cell(_week_strip(r, top_week), "center"),
            cell(fmt(r["equipos_max"], 0)),
            cell(html.Span(t("opp.gps.sectors.routes", n=len(routes)), title=", ".join(routes), className="opp-gps__help") if routes else "—"),
            *([cell(field[i] or "—", "center")] if checked else []),
        ], className="is-selected" if rank == selected else None))
    head = [("#", "left"), (t("opp.gps.sectors.col.priority"), "center"), (t("opp.gps.sectors.col.hours"), "right"),
            (t("opp.gps.sectors.col.weeks"), "center"), (t("opp.gps.sectors.col.units"), "right"), (t("opp.gps.sectors.col.routes"), "right"),
            *([(t("opp.gps.sectors.col.field"), "center")] if checked else [])]
    return html.Div([table(head, rows, label=t("opp.panel.gps_sectors.title"), max_height=430),
                     None if checked else html.P(t("opp.gps.sectors.unchecked"), className="opp-hint mt-1 mb-0")])


def sector_detail(sectors: pd.DataFrame, selected: Optional[int]) -> html.Div:
    """The hours lost in each comparable week: on the selected sector, with how slow it gets, or on all of them."""
    chosen = sectors[sectors["rango"] == selected] if not sectors.empty and selected is not None else sectors.iloc[:0]
    if chosen.empty:
        weeks = gd.portfolio_weeks(sectors)
        head = [html.Div(t("opp.gps.sector.all"), className="opp-stat__label mt-3 mb-1"),
                html.P(t("opp.gps.sector.choose"), className="opp-hint mb-1")]
    else:
        row = chosen.iloc[0]
        weeks = gd.sector_weeks(row)
        head = [html.Div(t("opp.gps.sector.title", rank=int(row["rango"]), priority=priority_label(row["prioridad"]).lower()),
                         className="opp-stat__label mt-3 mb-1"),
                html.P(t("opp.gps.sector.text", ratio=pct(row["razon_min"]), units=fmt(row["equipos_max"], 0),
                         routes=row["rutas"] or "—"), className="opp-hint mb-1")]
    if weeks.empty:
        return html.Div([*head, html.P(t("opp.gps.sector.no_series"), className="text-muted mb-0")])
    top = float(weeks["horas"].max())
    hours = top >= 2
    scale = 1 if hours else 60
    fig = go.Figure(go.Bar(x=[week_label(w) for w in weeks["semana"]], y=scale * weeks["horas"],
                           marker={"color": [FUEL_COLOR["high2"][0] if h == top and top > 0 else FUEL_COLOR["high1"][0] for h in weeks["horas"]]},
                           text=[lost_time(h) for h in weeks["horas"]], textposition="outside", cliponaxis=False,
                           hovertemplate="%{x}: %{text}<extra></extra>"))
    _style(fig, height=190, y=t("opp.gps.sector.axis_hours" if hours else "opp.gps.sector.axis"), legend=False, xaxis={"type": "category"},
           yaxis={"range": [0, max(scale * top * 1.25, 0.1)]})
    fig.update_layout(margin={"l": 48, "r": 12, "t": 12, "b": 28}, bargap=0.35, hoverlabel=HOVER)
    return html.Div([*head, graph(figure=fig, config={"displayModeBar": False})])


# ------------------------------------------------------------------------------------------------
# Caminos > Pendiente y velocidad
# ------------------------------------------------------------------------------------------------

CLASS_COLOR = {"down3": "#2166ac", "down2": "#67a9cf", "down1": "#d1e5f0", "up1": "#fddbc7", "up2": "#ef8a62", "up3": "#b2182b",
               "s1": "#d73027", "s2": "#fc8d59", "s3": "#fee08b", "s4": "#91cf60", "s5": "#1a9850",
               "t1": "#dadde3", "t2": "#c3aedb", "t3": "#8e6bbf", "t4": "#4b2a86"}
NO_DATA_COLOR = "#b8c0c8"
_HALF_M, _OFFSET_M = 25.0, 7.0       # half a 50 m cell, and how far right of its direction of travel it is drawn


def class_label(key: str) -> str:
    return t(f"opp.gps.class.{key}")


def _cell_lines(cells: pd.DataFrame) -> tuple:
    """Per cell, a short line along its direction of travel, moved to its right: the two directions of one road
    never cover each other."""
    angle = np.radians(cells["rumbo"].to_numpy(dtype=float) * 45)
    east, north = np.sin(angle), np.cos(angle)
    lat, lon = cells["lat"].to_numpy(dtype=float), cells["lon"].to_numpy(dtype=float)
    per_lat = 111_320.0
    per_lon = per_lat * np.cos(np.radians(lat))
    lat, lon = lat - east * _OFFSET_M / per_lat, lon + north * _OFFSET_M / per_lon
    dlat, dlon = north * _HALF_M / per_lat, east * _HALF_M / per_lon
    nothing = np.full(len(cells), np.nan)
    lats = np.round(np.column_stack([lat - dlat, lat + dlat, nothing]).ravel(), 6)
    lons = np.round(np.column_stack([lon - dlon, lon + dlon, nothing]).ravel(), 6)
    return [None if np.isnan(v) else v for v in lats], [None if np.isnan(v) else v for v in lons], lat, lon


def grade_map_figure(cells: Optional[pd.DataFrame], reading: str, base: str = "satelite", revision: str = "") -> go.Figure:
    """The whole network by direction of travel: one short line per 50 m cell colored by its grade, speed or turn."""
    if cells is None or cells.empty:
        return empty_figure(t("opp.gps.grade.empty_map" if cells is not None else "opp.gps.grade.empty"), height=GPS_MAP_HEIGHT)
    column, classes = gd.READINGS[reading]
    keys = gd.classify(cells[column], classes)
    fig = go.Figure()
    lats, lons, mid_lat, mid_lon = _cell_lines(cells)
    fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "rgba(15,25,35,0.65)", "width": 6},
                                showlegend=False, hoverinfo="skip"))
    groups = [(class_label(key), CLASS_COLOR[key], keys == key) for _low, _high, key in classes]
    groups.append((t("opp.gps.class.none"), NO_DATA_COLOR, keys.isna()))
    for name, color, mask in groups:
        part = cells[mask]
        if part.empty:
            continue
        lats, lons, _, _ = _cell_lines(part)
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": color, "width": 3.5}, name=name,
                                    hoverinfo="skip"))
    texts = [t("opp.gps.grade.hover", heading=t(f"opp.gps.heading.{int(r.rumbo)}"),
               grade=f"{signed(r.pend_p50)} %" if not missing(r.pend_p50) else t("opp.gps.class.none").lower(), speed=fmt(r.v_p50, 0),
               turn=f"{fmt(r.giro_p50, 0)}°" if not missing(r.giro_p50) else t("opp.gps.class.none").lower(),
               n=fmt(r.tramos, 0), units=int(r.unidades), weeks=int(r.semanas)) for r in cells.itertuples()]
    fig.add_trace(go.Scattermap(lat=mid_lat, lon=mid_lon, mode="markers", marker={"size": 9, "opacity": 0.01, "color": "#ffffff"},
                                text=texts, hoverinfo="text", showlegend=False))
    _map_layout(fig, cells, base, revision=revision, legend=True)
    fig.update_layout(height=GPS_MAP_HEIGHT, legend={"title": {"text": t(f"opp.gps.reading.{reading}")}},
                      hoverlabel={"font": {"color": "#1f2933"}, "align": "left"})      # not the invisible marker's color
    _set_view(fig, _fit(cells["lat"], cells["lon"]))
    return fig


def grade_tiles(cells: pd.DataFrame) -> html.Div:
    """The network's median grade and speed, and the kind of road (by grade, by turn) where trucks go the slowest."""
    grade, speed = (gd.weighted_median(cells[c], cells["tramos"]) for c in ("pend_p50", "v_p50"))
    cards = [highlight("mid", t("opp.gps.grade.kpi.grade"), None, "—" if grade is None else f"{signed(grade)} %", t("opp.gps.grade.kpi.shown")),
             highlight("low1", t("opp.gps.grade.kpi.speed"), None, "—" if speed is None else f"{fmt(speed, 1)} km/h", t("opp.gps.grade.kpi.shown"))]
    for reading, tone in (("pendiente", "high2"), ("giro", "high1")):
        frame = gd.speed_by_class(cells, reading).dropna(subset=["velocidad"])
        if len(frame) < 2:
            continue
        slow = frame.loc[frame["velocidad"].astype(float).idxmin()]
        cards.append(highlight(tone, t(f"opp.gps.grade.kpi.slow.{reading}"), None, f"{fmt(slow['velocidad'], 1)} km/h",
                               t("opp.gps.grade.kpi.slow_detail", kind=class_label(slow["clase"]), pct=pct(slow["secciones"] / frame["secciones"].sum()))))
    return highlights(cards)


def speed_table(cells: pd.DataFrame, reading: str) -> html.Div:
    """Speed (weighted median) of the visible cells in each class of grade or turn, against the fastest class."""
    frame = gd.speed_by_class(cells, reading)
    top = max(float(frame["velocidad"].max()) if frame["velocidad"].notna().any() else 1.0, 1.0)
    rows = []
    for r in frame.itertuples():
        color, speed = CLASS_COLOR[r.clase], r.velocidad
        rows.append(html.Tr([
            html.Th([html.Span(className="opp-gps__swatch", style={"background": color}), class_label(r.clase)], scope="row",
                    className="oil-col-left"),
            cell(fmt(r.secciones, 0), title=t("opp.gps.grade.cells", n=fmt(r.celdas, 0))),
            cell("—") if missing(speed) else bar_cell(f"{fmt(speed, 1)} km/h", 0.99 * float(speed) / top, BLUE_RGB),
            cell("—") if missing(r.dif) else cell(f"{signed(100 * r.dif, 0)} %", style=shade(ORANGE_RGB, -r.dif)),
        ]))
    return table([(t(f"opp.gps.reading.{reading}"), "left"), (t("opp.gps.grade.col.sections"), "right"), (t("opp.gps.reading.velocidad"), "right"),
                  (t("opp.gps.grade.col.gap"), "right")], rows)


# ------------------------------------------------------------------------------------------------
# One unit's GPS sheet (Evidencia por unidad)
# ------------------------------------------------------------------------------------------------

BUDGET_COLOR = {"movimiento": "#1f5f8b", "movimiento_cargado": "#1f5f8b", "movimiento_vacio": "#7fa7c9",
                "movimiento_sin_estado": "#c9d8e6", **{k: STOP_COLOR[k] for k in ("carga", "descarga", "espera")},
                "otras_detenciones": STOP_COLOR["otra"], "sin_gps": "#d3d9df", "resto": "#eef1f4"}
DARK_BUDGET = ("movimiento", "movimiento_cargado", "descarga", "espera")
SLOW_BANDS = ((0.85, "#b2182b"), (0.90, "#ef8a62"), (0.95, "#fdb99a"))     # below 85 %, 85-90 %, 90-95 % of peers
UNIT_MAP_HEIGHT = 560


def unit_slow_map(gps: gd.GpsData, unit: str) -> go.Figure:
    """The unit's links where it goes below 95 % of its peers, darker the slower, over the clean road."""
    if not gd.present(gps.mapa_tramos):
        return empty_figure(t("opp.gps.map.empty"), height=UNIT_MAP_HEIGHT)
    parts = gd.unit_slow_parts(gps, unit)
    road = gps.mapa_tramos[gps.mapa_tramos["tipo"] == "tramo"]
    fig = go.Figure()
    lats, lons = _joined(road)
    fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "rgba(255,255,255,0.85)", "width": 2},
                                name=t("opp.gps.map.road"), hoverinfo="skip"))
    previous = 0.0
    for upper, color in SLOW_BANDS:
        band = parts[(parts["v_rel_p50"] >= previous) & (parts["v_rel_p50"] < upper)] if not parts.empty else parts
        previous = upper
        if band.empty:
            continue
        lats, lons, hover = _hover_lines(band, [t("opp.gps.unit.slow_hover", pct=pct(r.v_rel_p50), climbs=int(r.pasadas),
                                                  weeks=int(r.semanas)) for r in band.itertuples()])
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": color, "width": 6},
                                    name=t(f"opp.gps.unit.band.{int(upper * 100)}"), text=hover, hoverinfo="text"))
    points = _points(parts if not parts.empty else road)
    _map_layout(fig, points, "satelite", revision=f"gps-unit-{unit}", legend=True)
    fig.update_layout(height=UNIT_MAP_HEIGHT, legend={"title": {"text": t("opp.gps.unit.legend")}})
    _set_view(fig, _fit(points["lat"], points["lon"], UNIT_MAP_HEIGHT))
    return fig


def budget_figure(sheet: dict) -> go.Figure:
    """Where the unit's time goes against the mean of its model's trucks: one stacked bar each."""
    labels = [sheet["unidad"], t("opp.gps.unit.fleet", model=sheet["modelo"])]
    fig = go.Figure()
    for key in sheet["keys"]:
        values = [0 if missing(v) else 100 * v for v in (sheet["unit"].get(key), sheet["fleet"].get(key))]
        name = t(f"opp.gps.budget.{key}")
        fig.add_trace(go.Bar(y=labels, x=values, orientation="h", name=name,
                             marker={"color": BUDGET_COLOR[key], "line": {"color": "#ffffff", "width": 1}},
                             text=[f"{fmt(v, 0)} %" if v >= 6 else "" for v in values], textposition="inside",
                             insidetextfont={"color": "#ffffff" if key in DARK_BUDGET else "#1f2933"},
                             hovertemplate="%{y}: %{x:.1f} %<extra>" + name + "</extra>"))
    _style(fig, height=270, x=t("opp.gps.unit.budget_axis"), xaxis={"range": [0, 100], "ticksuffix": " %"},
           yaxis={"autorange": "reversed", "type": "category"})
    fig.update_layout(barmode="stack", bargap=0.35, hoverlabel=HOVER, margin={"l": 16, "r": 16, "t": 88, "b": 40},
                      legend={"traceorder": "normal", "y": 1.02})
    return fig


def _loaded_line(sheet: dict) -> Optional[html.P]:
    if sheet["loaded"] is None:
        return None
    text = t("opp.gps.unit.loaded", loaded=pct(sheet["loaded"]), empty=pct(1 - sheet["loaded"]))
    if sheet["loaded_fleet"] is not None:
        text += " " + t("opp.gps.unit.loaded_fleet", loaded=pct(sheet["loaded_fleet"]))
    return html.P(text, className="opp-hint mb-0")


def unit_highlights(gps: gd.GpsData, sheet: dict) -> html.Div:
    """How much of its network the unit goes slow on, its slowest link, where it stops longer than its model and its
    fuel against its peers."""
    cards = []
    if sheet["links"]:
        share, fleet = sheet["slow_links"] / sheet["links"], sheet["slow_fleet"]
        tone = "mid" if fleet is None or share <= fleet else "high2" if share >= fleet + 0.10 else "high1"
        cards.append(highlight(tone, t("opp.gps.unit.top.slow"), None, pct(share),
                               t("opp.gps.unit.top.slow_detail", slow=sheet["slow_links"], links=sheet["links"], fleet=pct(fleet))))
    parts = gd.unit_slow_parts(gps, sheet["unidad"])
    if not parts.empty:
        worst = parts.iloc[0]
        cards.append(highlight("high3" if worst["v_rel_p50"] < 0.85 else "high2" if worst["v_rel_p50"] < 0.90 else "high1",
                               t("opp.gps.unit.top.worst"), None, pct(worst["v_rel_p50"]),
                               t("opp.gps.unit.top.worst_detail", climbs=int(worst["pasadas"]), weeks=int(worst["semanas"]))))
    gaps = gd.budget_gaps(sheet)
    gaps = gaps[gaps["clave"].isin(gd.STOPPED)] if not gaps.empty else gaps
    if not gaps.empty:
        gap = gaps.loc[gaps["dif"].idxmax()]
        cards.append(highlight("high1" if gap["dif"] >= 1 else "mid", t("opp.gps.unit.top.stop"), None, t("opp.gps.unit.points", n=signed(gap["dif"])),
                               t("opp.gps.unit.top.stop_detail", kind=t(f"opp.gps.budget.{gap['clave']}"), unit=pct(gap["unidad"], 1), fleet=pct(gap["flota"], 1))))
    routes, flag = sheet["fuel_routes"], sheet["fuel_flag"]
    if missing(routes) or not routes:
        cards.append(highlight("mid", t("opp.gps.unit.fuel_title"), None, "—", t("opp.gps.unit.fuel_none")))
    else:
        cards.append(highlight("high2" if flag else "mid", t("opp.gps.unit.fuel_title"), None, "—" if missing(sheet["fuel_diff"]) else f"{signed(sheet['fuel_diff'])} %",
                               [t("opp.gps.unit.fuel", more=int(sheet["fuel_more"] or 0), routes=int(routes)), " ",
                                html.Strong(t("opp.gps.unit.fuel_flag" if flag else "opp.gps.unit.fuel_ok"))], t("opp.gps.unit.fuel_help")))
    return highlights(cards)


def budget_gap_figure(sheet: dict) -> go.Figure:
    """Points of its time over or under the mean of its model, per kind: right, it spends more."""
    gaps = gd.budget_gaps(sheet)
    if gaps.empty:
        return empty_figure(t("opp.gps.solid.empty"), height=160)
    labels = [t(f"opp.gps.budget.{k}") for k in gaps["clave"]]
    span = max(float(gaps["dif"].abs().max()), 1.0) * 1.35
    fig = go.Figure(go.Bar(y=labels, x=gaps["dif"], orientation="h", marker={"color": [BUDGET_COLOR[k] for k in gaps["clave"]], "line": {"color": "#94a3b8", "width": 0.5}},
                           text=[signed(v) for v in gaps["dif"]], textposition="outside", cliponaxis=False,
                           hovertext=[t("opp.gps.unit.gap_hover", kind=label, unit=pct(r.unidad, 1), fleet=pct(r.flota, 1)) for label, r in zip(labels, gaps.itertuples())],
                           hoverinfo="text"))
    _style(fig, height=70 + 22 * len(gaps), x=t("opp.gps.unit.gap_axis"), legend=False,
           xaxis={"range": [-span, span], "zeroline": True, "zerolinecolor": "#1f2933", "zerolinewidth": 1.5},
           yaxis={"autorange": "reversed", "type": "category", "showgrid": False, "ticksuffix": " "})
    fig.update_layout(bargap=0.25, hoverlabel=HOVER, margin={"l": 150, "r": 16, "t": 4, "b": 40})
    return fig


def unit_gps(gps: Optional[gd.GpsData], unit: Optional[str]) -> html.Div:
    """The whole GPS sheet of the unit chosen at the top of the view."""
    if not unit:
        return html.P(t("opp.causes.select_unit"), className="text-muted mb-0")
    if gps is None:
        return html.P(t("opp.gps.none_text"), className="text-muted mb-0")
    sheet = gd.unit_sheet(gps, unit)
    if sheet is None:
        return html.P(t("opp.gps.unit.not_analysed", unit=unit), className="text-muted mb-0")
    left = html.Div([html.Div(t("opp.gps.unit.map_title"), className="opp-stat__label mb-1"),
                     graph(figure=unit_slow_map(gps, unit))])
    right = html.Div([html.Div(t("opp.gps.unit.budget_title"), className="opp-stat__label mb-1"),
                      html.P(t("opp.gps.unit.budget_hint", hours=fmt(sheet["horas"], 0), n=sheet["fleet_units"]), className="opp-hint mb-1"),
                      graph(figure=budget_figure(sheet), config={"displayModeBar": False}),
                      _loaded_line(sheet),
                      html.Div(t("opp.gps.unit.gap_title"), className="opp-stat__label mt-3 mb-1"),
                      graph(figure=budget_gap_figure(sheet), config={"displayModeBar": False})])
    return html.Div([unit_highlights(gps, sheet), dbc.Row([dbc.Col(left, xs=12, xl=7), dbc.Col(right, xs=12, xl=5)], className="g-4")])


# ------------------------------------------------------------------------------------------------
# Supuestos y calidad: cases against chance, the rules in force, their sensitivity and the base rate
# ------------------------------------------------------------------------------------------------

def chance_figure(base: dict) -> go.Figure:
    """Low-IV cases seen against the ones that appear by chance alone (days shuffled between trucks)."""
    seen, mean, sd = base.get("casos_observados"), base.get("casos_por_azar_media"), base.get("casos_por_azar_de") or 0
    if seen is None or mean is None:
        return empty_figure(t("opp.gps.solid.empty"), height=170)
    fig = go.Figure(go.Bar(
        y=[t("opp.gps.solid.chance"), t("opp.gps.solid.seen")], x=[mean, seen], orientation="h",
        marker={"color": ["#cbd5e1", "#1f5f8b"]}, text=[f"{fmt(mean, 1)} ± {fmt(sd, 1)}", fmt(seen, 0)], textposition="outside",
        cliponaxis=False, hovertemplate="%{y}: %{x}<extra></extra>"))
    _style(fig, height=170, x=t("opp.gps.solid.axis"), legend=False, xaxis={"range": [0, max(seen, mean + sd) * 1.3]})
    fig.update_layout(margin={"l": 16, "r": 48, "t": 8, "b": 40}, bargap=0.4)
    return fig


def _headline(base: dict) -> Optional[html.Div]:
    share, p = base.get("atribuible_a_camiones"), base.get("p")
    if share is None:
        return None
    own = share > 0 and p is not None and p < 0.05
    text = t("opp.gps.solid.own", pct=pct(share)) if own else t("opp.gps.solid.none")
    return html.Div([html.Span(text, className="opp-gps__headline"),
                     html.Span(t("opp.gps.solid.p", p=fmt(p, 3)), className="opp-hint ms-2")], className="mb-1")


def _dl(items: Sequence[tuple]) -> html.Dl:
    return html.Dl([part for k, v in items for part in (html.Dt(k), html.Dd(v))], className="opp-gps__dl mb-0")


def rules_list(solid: dict) -> html.Dl:
    u, rev = solid.get("umbrales", {}), solid.get("reglas_revisar", {})
    excluded = ", ".join(week_label(w) for w in solid.get("semanas_excluidas", [])) or "—"
    weeks = ", ".join(week_label(w) for w in solid.get("semanas", [])) or "—"
    return _dl([
        (t("opp.gps.rules.case"), t("opp.gps.rules.case_text", iv=fmt(u.get("iv_bajo", 0.95)), n=u.get("min_subidas", 5))),
        (t("opp.gps.rules.peers"), t("opp.gps.rules.peers_text")),
        (t("opp.gps.rules.sector"), t("opp.gps.rules.sector_text", ratio=pct(u.get("razon_sector_lento", 0.8)),
                                     n=u.get("camiones_sector_lento", 3))),
        (t("opp.gps.rules.truck"), t("opp.gps.rules.truck_text", margin=fmt(rev.get("margen", 0.03)), weeks=rev.get("semanas_bajo", 2))),
        (t("opp.gps.rules.weeks"), t("opp.gps.rules.weeks_text", weeks=weeks, excluded=excluded)),
    ])


VARIANTS = ("MOTOR_SHARE", "SECTOR_TIEMPO", "EXPOSICION_PP", "DETENCION_PP", "CARGA_MARGEN", "CONDUCCION_KMH", "IV_BAJO",
            "VEL_REL_NORMAL", "SECTOR_RAZON", "SECTOR_EQUIPOS", "MIN_PASADAS", "MIN_PARES", "MARGEN_MIXTO")


def variant_label(variant: str) -> str:
    """"IV_BAJO 0,93" -> "Índice de velocidad bajo: 0,93"; a rule this page does not know keeps its name."""
    name, _, value = str(variant).partition(" ")
    if name == "base":
        return t("opp.gps.sens.base")
    return f"{t(f'opp.gps.sens.rule.{name}')}: {value}" if name in VARIANTS else str(variant)


def sensitivity_table(frame: Optional[pd.DataFrame]) -> html.Div:
    if not gd.present(frame):
        return html.P("—", className="text-muted mb-0")
    most = max(float(pd.to_numeric(frame["casos_con_estado_distinto"], errors="coerce").max() or 0), 1e-9)
    rows = [html.Tr([html.Th(variant_label(r["variante"]), scope="row", className="oil-col-left"),
                     *[cell(fmt(r.get(c), 0)) for c in ("casos", "casos_entran", "casos_salen")],
                     cell(pct(r.get("casos_con_estado_distinto")), style=None if missing(r.get("casos_con_estado_distinto")) else
                          shade(BLUE_RGB, float(r["casos_con_estado_distinto"]) / most))]) for _, r in frame.iterrows()]
    return table([(t("opp.gps.sens.col.variant"), "left"), *[(t(f"opp.gps.sens.col.{k}"), "right")
                                                            for k in ("cases", "in", "out", "changed")]], rows, max_height=320)


CRITERIA = ("carga", "conduccion", "tramos_dificiles", "ruta_lenta", "sector_lento", "peor_en_ruta_lenta", "detenciones")


def readings_table(frame: Optional[pd.DataFrame]) -> html.Div:
    """Whether each criterion tells a slow truck apart: how often it holds with a low IV and without it."""
    if not gd.present(frame):
        return html.P(t("opp.gps.readings.empty"), className="text-muted mb-0")
    frame = frame[frame["criterio"].isin(CRITERIA)]
    frame = frame.assign(_o=frame["criterio"].map({c: i for i, c in enumerate(CRITERIA)})).sort_values("_o")
    rows = []
    for _, r in frame.iterrows():
        key = str(r["lectura"]).replace(" ", "_").replace("ó", "o")
        low, high = r["ic90_bajo"], r["ic90_alto"]
        rows.append(html.Tr([
            html.Th(html.Span(t(f"opp.gps.criterion.{r['criterio']}"), title=t(f"opp.gps.criterion.{r['criterio']}.help"),
                              className="opp-gps__help"), scope="row", className="oil-col-left"),
            *[cell(pct(r[k]), style=None if missing(r[k]) else shade(BLUE_RGB, 0.99 * float(r[k]))) for k in ("tasa_iv_bajo", "tasa_sin_iv_bajo")], cell(fmt(r["si_iv_bajo"], 0)),
            cell(fmt(r["lift_ruta_semana"], 1)), cell("—" if missing(low) or missing(high) else f"{fmt(low, 1)}–{fmt(high, 1)}"),
            cell(chip(t(f"opp.gps.reading_of.{key}"), SEVERITY_TIERS["atencion"] if key == "distingue_al_camion" else NEUTRAL,
                      t(f"opp.gps.reading_of.{key}.help")), "center"),
        ]))
    return table([(t("opp.gps.readings.col.criterion"), "left"),
                  *[(t(f"opp.gps.readings.col.{k}"), "right") for k in ("low", "normal", "cases", "lift", "interval")],
                  (t("opp.gps.readings.col.reading"), "center")], rows)


def quality(gps: Optional[gd.GpsData]) -> html.Div:
    """The body of "Supuestos y calidad"."""
    if gps is None or not gps.solidez:
        return html.P(t("opp.gps.solid.empty"), className="text-muted mb-0")
    solid = gps.solidez
    base, view = solid.get("linea_base", {}), solid.get("vista_camion", {})
    facts = []
    if view.get("rho_mitades") is not None:
        facts.append((t("opp.gps.solid.halves"), t("opp.gps.solid.halves_text", rho=fmt(view["rho_mitades"]),
                                                   fake=fmt(view.get("revisar_por_azar_media"), 1))))
    if solid.get("tasa_consumo_mas_flota") is not None:
        facts.append((t("opp.gps.solid.fuel"), t("opp.gps.solid.fuel_text", pct=pct(solid["tasa_consumo_mas_flota"], 1))))

    def title(key):
        return html.H6(t(key), className="opp-gps__subtitle")

    left = html.Div([title("opp.gps.solid.title"), _headline(base),
                     html.P(t("opp.gps.solid.lead", seen=base.get("casos_observados", "—"), chance=fmt(base.get("casos_por_azar_media"), 1),
                              n=base.get("permutaciones", "—")), className="opp-hint mb-1"),
                     graph(figure=chance_figure(base), config={"displayModeBar": False}), _dl(facts)])
    right = html.Div([title("opp.gps.rules.title"), rules_list(solid)])
    return html.Div([
        notice(t("opp.gps.quality.provisional")),
        dbc.Row([dbc.Col(left, xs=12, xl=6), dbc.Col(right, xs=12, xl=6)], className="g-4 mb-3"),
        dbc.Row([
            dbc.Col([title("opp.gps.readings.title"), html.P(t("opp.gps.readings.how"), className="opp-hint mb-2"),
                     readings_table(gps.tasa_base)], xs=12, xl=7),
            dbc.Col([title("opp.gps.sens.title"), html.P(t("opp.gps.sens.hint"), className="opp-hint mb-2"),
                     sensitivity_table(gps.sensibilidad)], xs=12, xl=5),
        ], className="g-4 mb-3"),
        title("opp.gps.howto.title"),
        html.Ul([html.Li(t(f"opp.gps.howto.{i}")) for i in range(1, 6)], className="opp-list mb-0"),
    ])

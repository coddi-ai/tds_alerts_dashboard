"""Operación y rendimiento > Recorridos: figures and tables (data in src/data/operation_performance_routes.py).

The same reading as GPS Analytics' prototype: one color per truck, a thick line while loaded and a thin one
empty (dotted without load state), stops colored by type, a ring where each truck was at the chosen hour,
the trucks' position at the clock (moved in the browser by a clientside callback), a timeline per truck,
a summary table and, where there is onboard weighing (CDA), the material moved per trip.
"""

from __future__ import annotations

from typing import List, Optional, Sequence

import dash_bootstrap_components as dbc
import pandas as pd
import plotly.graph_objects as go
from dash import dcc, html

from dashboard.components.operation_performance_charts import _map_layout, _style, empty_figure, fmt
from dashboard.components.operation_performance_gps import _fit, _joined, cell, legend_row, pct, table
from dashboard.components.operation_performance_load import BAND_COLOR, BLUE, FUEL_COLOR, HOVER
from src.data import operation_performance_gps as gd
from src.data import operation_performance_routes as routes
from src.i18n import t

TRUCK_COLORS = ("#00b4ff", "#ff8c1a", "#39d353", "#ff3b6b", "#b388ff", "#ffe14d", "#ff6ef5", "#00e5c3")
# Blues move, amber loads, green dumps; the reds are the time stopped without loading or dumping.
STOP_COLORS = {"carga": "#e09f3e", "descarga": "#2a9d8f", "espera": "#b3261e", "otra": "#dc8d80"}
TIMELINE_COLORS = {"cargado": "#1f5f8b", "vacio": "#8fb8d0", "movimiento": "#5b7f99", "detenido": "#f3cfc8", **STOP_COLORS}
ROUTE_MAP_HEIGHT = 620
POSITIONS = "positions"            # name of the last trace of the map: the trucks at the clock (moved client-side)


def colors(result: dict) -> dict:
    return {e["unidad"]: TRUCK_COLORS[i % len(TRUCK_COLORS)] for i, e in enumerate(result.get("equipos", []))}


def _segments(e: dict, keep) -> tuple:
    """The truck's line where `keep(i)` holds for the segment ending at point i, cut at signal gaps."""
    cuts = set(e["corte"])
    lats, lons, open_ = [], [], False
    for i in range(1, len(e["t"])):
        if i in cuts or not keep(i):
            if open_:
                lats.append(None); lons.append(None); open_ = False
            continue
        if not open_:
            lats.append(e["lat"][i - 1]); lons.append(e["lon"][i - 1])
        lats.append(e["lat"][i]); lons.append(e["lon"][i]); open_ = True
    return lats, lons


def _hour_index(e: dict, seconds: float) -> int:
    t_ = e["t"]
    best = 0
    for i, s in enumerate(t_):
        if s <= seconds:
            best = i
        else:
            break
    return best


def route_map(result: Optional[dict], gps=None) -> go.Figure:
    """Each truck's path over the clean road and the loading/dumping areas (GPS Analytics), its stops, a ring
    where it was at the chosen hour, and the trucks at the clock (the last trace, empty until the clock moves)."""
    if not result or not any(e["t"] for e in result.get("equipos", [])):
        return empty_figure(t("opp.rec.empty_map"), height=ROUTE_MAP_HEIGHT)
    fig = go.Figure()
    if gps is not None and gps.mapa_tramos is not None and not gps.mapa_tramos.empty:
        road = gps.mapa_tramos[gps.mapa_tramos["tipo"] == "tramo"]
        lats, lons = _joined(road)
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": "rgba(255,255,255,0.7)", "width": 1.5},
                                    name=t("opp.gps.map.road"), hoverinfo="skip", showlegend=False))
    if gps is not None and gps.areas is not None and not gps.areas.empty:
        lats, lons = _joined(gps.areas, close=True)
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", fill="toself", fillcolor="rgba(224,159,62,0.25)",
                                    line={"color": "rgba(255,255,255,0.8)", "width": 1}, name=t("opp.rec.areas"),
                                    hoverinfo="skip", showlegend=False))
    palette = colors(result)
    hour_s = 0.0 if result["horizonte_min"] > 0 else (pd.Timestamp(result["hasta"]) - pd.Timestamp(result["desde"])).total_seconds()
    for e in result["equipos"]:
        if not e["t"]:
            continue
        color, named = palette[e["unidad"]], False
        for state, width in ((1, 6), (2, 2.5), (0, 2)):
            lats, lons = _segments(e, lambda i, s=state: e["estado"][i] == s)
            if not any(v is not None for v in lats):
                continue
            fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": color, "width": width},
                                        opacity=0.95 if state else 0.6, legendgroup=e["unidad"],
                                        name=e["unidad"], showlegend=not named, hoverinfo="skip"))
            named = True
        # stops of the truck, colored by type, the size by how long
        if e["detenciones"]:
            stops = pd.DataFrame(e["detenciones"])
            fig.add_trace(go.Scattermap(
                lat=stops["lat"], lon=stops["lon"], mode="markers", legendgroup=e["unidad"], showlegend=False,
                marker={"size": (6 + (stops["segundos"] / 60) ** 0.5 * 3).clip(upper=22),
                        "color": [STOP_COLORS.get(k, STOP_COLORS["otra"]) for k in stops["tipo"]], "opacity": 0.9},
                text=[t("opp.rec.stop_hover", unit=e["unidad"], kind=t(f"opp.rec.stop.{k}"), start=s[11:16], end=f[11:16],
                        minutes=f"{sec / 60:.0f}") for k, s, f, sec in zip(stops["tipo"], stops["inicio"], stops["fin"], stops["segundos"])],
                hoverinfo="text", name=t("opp.rec.stops")))
        # loads and dumps with their tonnes (onboard weighing)
        for trip in e.get("viajes") or []:
            for event, key in ((trip.get("carga"), "load"), (trip.get("descarga"), "dump")):
                if not event:
                    continue
                label = f"▼ {fmt(trip['toneladas'], 0)} t" if key == "dump" else "▲"
                fig.add_trace(go.Scattermap(lat=[event["lat"]], lon=[event["lon"]], mode="markers+text", showlegend=False,
                                            marker={"size": 11, "color": STOP_COLORS["descarga" if key == "dump" else "carga"]},
                                            text=[label], textposition="middle right", textfont={"color": "#ffffff", "size": 12},
                                            hovertext=t(f"opp.rec.{key}_hover", unit=e["unidad"], hour=event["hora"][11:16],
                                                        tonnes=fmt(trip["toneladas"], 1)),
                                            hoverinfo="text", legendgroup=e["unidad"]))
        # where it was at the chosen hour: a white ring around a dot of its color
        i = _hour_index(e, hour_s)
        fig.add_trace(go.Scattermap(lat=[e["lat"][i]] * 2, lon=[e["lon"][i]] * 2, mode="markers", showlegend=False,
                                    marker={"size": [24, 12], "color": ["#ffffff", color]}, hoverinfo="text",
                                    text=[t("opp.rec.hour_hover", unit=e["unidad"], hour=result["hora"][11:16])] * 2,
                                    legendgroup=e["unidad"]))
    # the trucks at the clock: filled by the clientside callback as the clock moves
    fig.add_trace(go.Scattermap(lat=[], lon=[], mode="markers+text", name=POSITIONS, showlegend=False,
                                marker={"size": 16, "color": []}, text=[], textposition="top right",
                                textfont={"color": "#ffffff", "size": 13}, hoverinfo="text", hovertext=[]))
    points = pd.DataFrame({"lat": [v for e in result["equipos"] for v in e["lat"]],
                           "lon": [v for e in result["equipos"] for v in e["lon"]]})
    _map_layout(fig, points, "satelite", revision=f"routes-{result['desde']}-{len(result['equipos'])}", legend=True)
    fig.update_layout(height=ROUTE_MAP_HEIGHT, map=_fit(points["lat"], points["lon"], ROUTE_MAP_HEIGHT),
                      legend={"title": {"text": t("opp.rec.legend")}})
    return fig


def map_legend() -> html.Div:
    items = [(STOP_COLORS[k], t(f"opp.rec.legend.{k}")) for k in routes.DETENCIONES]
    return html.Div([legend_row(items), html.P(t("opp.rec.legend.lines"), className="opp-hint mb-0")], className="mt-2")


def clock_marks(result: dict) -> dict:
    """The hours under the playback bar."""
    start = pd.Timestamp(result["desde"])
    duration = (pd.Timestamp(result["hasta"]) - start).total_seconds()
    return {int(s): label for s, label in zip(*_hour_ticks(start, duration, most=9))}


def _hour_ticks(start: pd.Timestamp, duration: float, most: int) -> tuple:
    """Round hours (or fractions) from the start of the window, at most `most` of them."""
    step = next(s for s in (900, 1800, 3600, 7200, 10800, 14400, 21600) if duration / s < most)
    ticks = list(range(0, int(duration) + 1, step))
    return ticks, [(start + pd.Timedelta(seconds=s)).strftime("%H:%M") for s in ticks]


def timeline(result: Optional[dict], stretches: Optional[pd.DataFrame] = None) -> go.Figure:
    """One row per truck with signal across the window: moving loaded or empty, loading, dumping, waiting, other
    stops, stopped; blank where there is no signal. The vertical line is the clock (moved client-side)."""
    stretches = routes.intervalos(result) if stretches is None else stretches
    if stretches.empty:
        return empty_figure(t("opp.rec.empty_timeline"), height=160)
    start = pd.Timestamp(result["desde"])
    duration = (pd.Timestamp(result["hasta"]) - start).total_seconds()
    units = [e["unidad"] for e in result["equipos"] if e["t"]]
    fig = go.Figure()
    for kind in routes.TIPOS:
        rows = stretches[stretches["tipo"] == kind]
        if rows.empty:
            continue
        name = t(f"opp.rec.kind.{kind}")
        hover = [t("opp.rec.timeline_hover", unit=r.unidad, kind=name, start=(start + pd.Timedelta(seconds=r.inicio)).strftime("%H:%M"),
                   end=(start + pd.Timedelta(seconds=r.inicio + r.segundos)).strftime("%H:%M"), length=_length(r.segundos)) for r in rows.itertuples()]
        fig.add_trace(go.Bar(y=rows["unidad"], x=rows["segundos"], base=rows["inicio"], orientation="h", name=name,
                             marker={"color": TIMELINE_COLORS[kind], "line": {"width": 0}}, hovertext=hover, hoverinfo="text"))
    ticks, labels = _hour_ticks(start, duration, most=13)
    _style(fig, height=80 + 38 * len(units), legend=True,
           xaxis={"range": [0, duration], "tickvals": ticks, "ticktext": labels},
           yaxis={"categoryorder": "array", "categoryarray": units[::-1], "type": "category", "showgrid": False, "ticksuffix": " "})
    fig.update_layout(barmode="overlay", bargap=0.28, hoverlabel=HOVER, margin={"l": 56, "r": 16, "t": 40, "b": 32},
                      shapes=[{"type": "line", "xref": "x", "yref": "paper", "x0": 0, "x1": 0, "y0": 0, "y1": 1,
                               "line": {"color": "#1f2933", "width": 2}}])
    return fig


def _length(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 60 else _minutes(seconds / 60)


def _minutes(value) -> str:
    if value is None or pd.isna(value):
        return "—"
    value = int(round(float(value)))
    return f"{value // 60} h {value % 60:02d} min" if value >= 60 else f"{value} min"


def _swatch(unit: str, palette: dict) -> list:
    return [html.Span(className="opp-rec__swatch", style={"background": palette[unit]}), unit]


def _shade(rgb: str, share: float) -> dict:
    """A cell darker the larger its share (0 to 1): a comparison between the trucks shown, not a threshold."""
    return {"background": f"rgba({rgb},{0.08 + 0.6 * min(max(share, 0), 1):.2f})", "fontWeight": 700 if share >= 0.999 else 400}


ORANGE_RGB, BLUE_RGB = "224,123,57", "95,155,195"


def highlights(result: Optional[dict], use: Optional[pd.DataFrame] = None) -> html.Div:
    """What stands out in the window: trucks with signal, the one stopped the longest without loading or dumping,
    the one that went the furthest and the one that moved the most material (without weighing, the longest loaded)."""
    use = routes.uso_del_tiempo(result) if use is None else use
    if not result or use.empty:
        return html.Div()
    palette = colors(result)
    trucks = {e["unidad"]: e["resumen"] for e in result["equipos"] if e["resumen"]}
    silent = [e["unidad"] for e in result["equipos"] if not e["resumen"]]
    many = "many" if len(trucks) > 1 else "one"
    cards = [_card("mid", t("opp.rec.top.signal"), None, t("opp.rec.top.signal_value", n=len(trucks), total=len(result["equipos"])),
                   t("opp.rec.top.silent", units=", ".join(silent)) if silent else t("opp.rec.top.all_signal"))]
    idle = use.iloc[0]
    if idle["improductivo"] > 0:
        cards.append(_card("high2", t(f"opp.rec.top.idle.{many}"), _swatch(idle["unidad"], palette), pct(idle["parte"]),
                           t("opp.rec.top.idle_detail", time=_minutes(idle["improductivo"]))))
    unit = max(trucks, key=lambda u: trucks[u]["distancia_km"])
    cards.append(_card("low2", t(f"opp.rec.top.distance.{many}"), _swatch(unit, palette), f"{fmt(trucks[unit]['distancia_km'], 1)} km",
                       t("opp.rec.top.distance_detail", time=_minutes(trucks[unit]["movimiento_min"]))))
    weighed = {u: r for u, r in trucks.items() if r.get("toneladas")}
    if weighed:
        unit = max(weighed, key=lambda u: weighed[u]["toneladas"])
        cards.append(_card("low1", t(f"opp.rec.top.payload.{many}"), _swatch(unit, palette), f"{fmt(weighed[unit]['toneladas'], 0)} t",
                           t("opp.rec.top.payload_detail", n=weighed[unit]["viajes"])))
    elif not result.get("payload"):
        unit = max(trucks, key=lambda u: trucks[u]["cargado_min"])
        if trucks[unit]["cargado_min"] > 0:
            cards.append(_card("low1", t(f"opp.rec.top.loaded.{many}"), _swatch(unit, palette), _minutes(trucks[unit]["cargado_min"]),
                               t("opp.rec.top.loaded_detail")))
    return html.Div(cards, className="opp-fuel__leaders")


def _card(tone: str, title: str, unit, value: str, detail: str) -> html.Div:
    accent, background, ink = FUEL_COLOR[tone]
    return html.Div([
        html.Div(title, className="opp-trend__name"),
        html.Div([html.Span(unit, className="opp-rec__unit") if unit else None, value], className="opp-fuel__rel"),
        html.Div(detail, className="opp-fuel__value"),
    ], className="opp-fuel__leader", style={"background": background, "borderColor": accent, "color": ink})


def _use_bar(row) -> html.Div:
    return html.Div([html.Span(style={"width": f"{100 * row[k] / row['total']:.2f}%", "background": TIMELINE_COLORS[k]},
                               title=f"{t(f'opp.rec.kind.{k}')}: {_minutes(row[k])} ({pct(row[k] / row['total'])})")
                     for k in routes.TIPOS if row[k] > 0], className="opp-rec__use")


def summary_table(result: Optional[dict], use: Optional[pd.DataFrame] = None) -> html.Div:
    """One row per truck with signal, the one stopped the longest (without loading or dumping) first, with how it
    spent its time; the trucks without signal in a line below."""
    use = routes.uso_del_tiempo(result) if use is None else use
    if not result or not result.get("equipos"):
        return html.P(t("opp.rec.choose"), className="text-muted mb-0")
    if use.empty:
        return html.P(t("opp.rec.empty_timeline"), className="text-muted mb-0")
    palette = colors(result)
    trucks = {e["unidad"]: e["resumen"] for e in result["equipos"] if e["resumen"]}
    furthest = max(r["distancia_km"] for r in trucks.values()) or 1
    rows = []
    for _, u in use.iterrows():
        r, speed = trucks[u["unidad"]], trucks[u["unidad"]].get("vel_media_mov_kmh")
        stops = ", ".join(f"{n} {t(f'opp.rec.stop.{k}').lower()}" for k, n in (r.get("detenciones") or {}).items()) or "—"
        few = {} if u["suficiente"] else {"title": t("opp.rec.few_signal"), "className": "opp-gps__help"}
        rows.append(html.Tr([
            html.Th(_swatch(u["unidad"], palette), scope="row", className="oil-col-left"),
            cell(_use_bar(u), "center"),
            cell([pct(u["parte"]), " ", html.Small(_minutes(u["improductivo"]))], style=_shade(ORANGE_RGB, 1.6 * u["parte"]) if u["suficiente"] else None),
            cell(html.Span(_minutes(u["total"]) + ("" if u["suficiente"] else " ⚑"), **few)),
            cell(_minutes(r["cargado_min"])), cell(_minutes(r["vacio_min"])),
            cell(f"{fmt(r['distancia_km'], 1)} km", style=_shade(BLUE_RGB, r["distancia_km"] / furthest)),
            cell(f"{'—' if speed is None else fmt(speed, 0)} / {fmt(r['vel_max_kmh'], 0)} km/h"), cell(stops, "left"),
        ]))
    silent = [e["unidad"] for e in result["equipos"] if not e["resumen"]]
    used = [k for k in routes.TIPOS if use[k].sum() > 0]
    return html.Div([
        table([(t(f"opp.rec.col.{k}"), side) for k, side in (("unit", "left"), ("use", "center"), ("idle", "right"), ("signal", "right"), ("loaded", "right"),
               ("empty", "right"), ("distance", "right"), ("speed", "right"), ("stops", "left"))], rows, label=t("opp.panel.routes_summary.title")),
        html.Div(legend_row([(TIMELINE_COLORS[k], t(f"opp.rec.kind.{k}")) for k in used]), className="mt-2"),
        html.P(t("opp.rec.top.silent", units=", ".join(silent)), className="opp-hint mb-0") if silent else None,
    ])


def _dumped(e: dict) -> list:
    return [v for v in e.get("viajes") or [] if v["descarga"] is not None]


def payload_figure(trucks: Sequence[dict], target: Optional[float]) -> go.Figure:
    """One bar per truck, the most tonnes on top; each piece is a trip, colored by its load against the target."""
    order = [e["unidad"] for e in trucks]
    rows = pd.DataFrame([{"unidad": e["unidad"], "toneladas": v["toneladas"], "hora": v["descarga"]["hora"][11:16]} for e in trucks for v in _dumped(e)])
    if rows.empty:
        return empty_figure(t("opp.rec.no_trips"), height=200)
    rows["base"] = rows.groupby("unidad")["toneladas"].cumsum() - rows["toneladas"]
    rows["clase"] = gd.classify(rows["toneladas"] / target, gd.LOAD_BANDS) if target else "b2"
    fig = go.Figure()
    for _low, _high, key in gd.LOAD_BANDS:
        part = rows[rows["clase"] == key]
        if part.empty:
            continue
        fig.add_trace(go.Bar(y=part["unidad"], x=part["toneladas"], base=part["base"], orientation="h", name=t(f"opp.load.band.{key}"),
                             marker={"color": BAND_COLOR[key] if target else BLUE, "line": {"color": "#ffffff", "width": 2}},
                             text=[fmt(v, 0) for v in part["toneladas"]], textposition="inside", insidetextanchor="middle", textangle=0,
                             hovertext=[t("opp.rec.dump_hover", unit=r.unidad, hour=r.hora, tonnes=fmt(r.toneladas, 1)) for r in part.itertuples()],
                             hoverinfo="text", showlegend=bool(target)))
    totals = rows.groupby("unidad")["toneladas"].sum()
    fig.add_trace(go.Scatter(y=totals.index, x=totals, mode="text", text=[f"<b> {fmt(v, 0)} t</b>" for v in totals], textposition="middle right",
                             hoverinfo="skip", showlegend=False, cliponaxis=False))
    _style(fig, height=100 + 36 * len(order), x=t("opp.rec.payload_axis"), xaxis={"range": [0, 1.15 * float(totals.max())]},
           yaxis={"type": "category", "categoryorder": "array", "categoryarray": order[::-1], "range": [-0.5, len(order) - 0.5], "showgrid": False, "ticksuffix": " "})
    fig.update_layout(barmode="overlay", bargap=0.25, hoverlabel=HOVER, margin={"l": 48, "r": 16, "t": 40, "b": 44})
    return fig


def payload_block(result: Optional[dict], target: Optional[float] = None) -> Optional[html.Div]:
    """Material moved (onboard weighing, today CDA): trips dumped in the window, per truck and one by one."""
    if not result or not result.get("payload"):
        return None
    trucks = [e for e in result["equipos"] if e.get("resumen") and e.get("viajes") is not None]
    if not trucks:
        return None
    trucks.sort(key=lambda e: -(e["resumen"].get("toneladas") or 0))
    palette = colors(result)
    total = sum(e["resumen"].get("toneladas") or 0 for e in trucks)
    most = max((e["resumen"].get("toneladas") or 0 for e in trucks)) or 1
    per_truck = []
    for e in trucks:
        r = e["resumen"]
        per_truck.append(html.Tr([
            html.Th(_swatch(e["unidad"], palette), scope="row", className="oil-col-left"), cell(str(r.get("viajes", 0))),
            cell(f"{fmt(r.get('toneladas', 0), 0)} t", style=_shade(BLUE_RGB, (r.get("toneladas") or 0) / most)),
            cell("—" if r.get("t_por_viaje") is None else f"{fmt(r['t_por_viaje'], 0)} t"),
            cell("—" if r.get("t_por_hora") is None else f"{fmt(r['t_por_hora'], 0)} t/h"),
            cell(t("opp.rec.loaded_at_close") if r.get("cargado_al_cierre") else "", "left")]))
    trips = sorted(((e["unidad"], v) for e in trucks for v in e["viajes"]),
                   key=lambda x: (x[1].get("descarga") or x[1].get("carga") or {}).get("s", 1e12))
    trip_rows = [html.Tr([html.Th(_swatch(u, palette), scope="row", className="oil-col-left"),
                          cell(v["carga"]["hora"][11:16] if v.get("carga") else t("opp.rec.before"), "center"),
                          cell(v["descarga"]["hora"][11:16] if v.get("descarga") else t("opp.rec.after"), "center"),
                          cell(fmt(v["toneladas"], 1)), cell(_minutes(v["min_cargado"])), cell(fmt(v["km_cargado"], 1))]) for u, v in trips]
    lead = t("opp.rec.payload_lead", total=fmt(total, 0), trips=sum(len(_dumped(e)) for e in trucks))
    if target:
        lead += " " + t("opp.rec.payload_target", target=fmt(target, 0))
    return html.Div([
        html.P(lead, className="mb-2"),
        dbc.Row([
            dbc.Col(dcc.Graph(figure=payload_figure(trucks, target), config={"displayModeBar": False}), xs=12, xl=6),
            dbc.Col(table([(t(f"opp.rec.pcol.{k}"), side) for k, side in (("unit", "left"), ("trips", "right"), ("dumped", "right"), ("per_trip", "right"),
                           ("per_hour", "right"), ("note", "left"))], per_truck, label=t("opp.panel.routes_payload.title")), xs=12, xl=6),
        ], className="g-3"),
        html.Details([
            html.Summary(t("opp.rec.trips_detail", n=len(trips))),
            table([(t(f"opp.rec.tcol.{k}"), side) for k, side in (("unit", "left"), ("load", "center"), ("dump", "center"), ("tonnes", "right"),
                   ("loaded", "right"), ("km", "right"))], trip_rows, label=t("opp.rec.trips_detail", n=len(trips)), max_height=360),
        ], className="opp-rec__details mt-2"),
    ])


def client_store(result: Optional[dict]) -> Optional[dict]:
    """What the browser needs to move the trucks with the clock: times, positions, speed, state and payload."""
    if not result:
        return None
    palette = colors(result)
    labels = {"1": t("opp.rec.state.loaded"), "2": t("opp.rec.state.empty"), "0": t("opp.rec.state.none")}
    return {"desde": result["desde"], "labels": labels, "equipos": [
        {"unidad": e["unidad"], "color": palette[e["unidad"]], "t": e["t"], "lat": e["lat"], "lon": e["lon"],
         "v": e["v"], "estado": e["estado"], "payload": e.get("payload")} for e in result["equipos"] if e["t"]]}


def unit_options(units: List[str], camiones: Optional[pd.DataFrame]) -> list:
    info = {}
    if camiones is not None and not camiones.empty:
        info = {r["unidad"]: r for _, r in camiones.iterrows()}
    options = []
    for u in units:
        row = info.get(u)
        label = u if row is None else f"{u} · {row.get('flota', '')} · {row.get('decision', '')}"
        options.append({"label": label, "value": u})
    return options

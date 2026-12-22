"""Operación y rendimiento > Recorridos: figures and tables (data in src/data/operation_performance_routes.py).

The same reading as GPS Analytics' prototype: one color per truck, a thick line while loaded and a thin one
empty (dotted without load state), stops colored by type, a ring where each truck was at the chosen hour,
the trucks' position at the clock (moved in the browser by a clientside callback), a timeline per truck,
a summary table and, where there is onboard weighing (CDA), the material moved per trip.
"""

from __future__ import annotations

from typing import List, Optional

import dash_bootstrap_components as dbc
import pandas as pd
import plotly.graph_objects as go
from dash import html

from dashboard.components.operation_performance_charts import _map_layout, _style, empty_figure, fmt
from dashboard.components.operation_performance_gps import _fit, _joined
from src.i18n import t

TRUCK_COLORS = ("#00b4ff", "#ff8c1a", "#39d353", "#ff3b6b", "#b388ff", "#ffe14d", "#ff6ef5", "#00e5c3")
STOP_COLORS = {"carga": "#e09f3e", "descarga": "#c8553d", "espera": "#8e3b46", "otra": "#9aa5b1"}
TIMELINE_COLORS = {"cargado": "#1f5f8b", "vacio": "#a9c4d6", "movimiento": "#7f9bb0", "detenido": "#c9ced4", **STOP_COLORS}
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
                                    name=t("opp.gps.map.road"), hoverinfo="skip"))
    if gps is not None and gps.areas is not None and not gps.areas.empty:
        lats, lons = _joined(gps.areas, close=True)
        fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", fill="toself", fillcolor="rgba(224,159,62,0.25)",
                                    line={"color": "rgba(255,255,255,0.8)", "width": 1}, name=t("opp.rec.areas"),
                                    hoverinfo="skip"))
    palette = colors(result)
    hour_s = 0.0 if result["horizonte_min"] > 0 else (pd.Timestamp(result["hasta"]) - pd.Timestamp(result["desde"])).total_seconds()
    for e in result["equipos"]:
        if not e["t"]:
            continue
        color = palette[e["unidad"]]
        for state, width, dash_name in ((1, 5, "loaded"), (2, 2.5, "empty"), (0, 2, "nostate")):
            lats, lons = _segments(e, lambda i, s=state: e["estado"][i] == s)
            if not any(v is not None for v in lats):
                continue
            fig.add_trace(go.Scattermap(lat=lats, lon=lons, mode="lines", line={"color": color, "width": width},
                                        opacity=0.95 if state else 0.6, legendgroup=e["unidad"],
                                        name=f"{e['unidad']} · {t(f'opp.rec.line.{dash_name}')}", hoverinfo="skip"))
        # stops of the truck, colored by type, the size by how long
        if e["detenciones"]:
            stops = pd.DataFrame(e["detenciones"])
            fig.add_trace(go.Scattermap(
                lat=stops["lat"], lon=stops["lon"], mode="markers", legendgroup=e["unidad"], showlegend=False,
                marker={"size": (6 + (stops["segundos"] / 60) ** 0.5 * 3).clip(upper=22),
                        "color": [STOP_COLORS.get(k, "#9aa5b1") for k in stops["tipo"]], "opacity": 0.9},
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
                                            marker={"size": 11, "color": "#c8553d" if key == "dump" else "#e09f3e"},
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


def _category(e: dict, i: int, stops: list) -> str:
    s = e["t"][i]
    for d in stops:
        if d["s"] <= s <= d["s"] + d["segundos"]:
            return d["tipo"] if d["tipo"] in STOP_COLORS else "otra"
    if e["v"][i] < 2:
        return "detenido"
    return {1: "cargado", 2: "vacio"}.get(e["estado"][i], "movimiento")


def timeline(result: Optional[dict]) -> go.Figure:
    """One row per truck across the window: moving loaded or empty, loading, dumping, waiting, other stops,
    stopped; blank where there is no signal. The vertical line is the clock (moved client-side)."""
    if not result or not result.get("equipos"):
        return empty_figure(t("opp.rec.empty_timeline"), height=160)
    duration = (pd.Timestamp(result["hasta"]) - pd.Timestamp(result["desde"])).total_seconds()
    by_kind: dict = {}
    for e in result["equipos"]:
        if not e["t"]:
            continue
        cuts = set(e["corte"])
        start, kind = 0, _category(e, 0, e["detenciones"])
        for i in range(1, len(e["t"]) + 1):
            new = _category(e, i, e["detenciones"]) if i < len(e["t"]) else None
            if i == len(e["t"]) or new != kind or i in cuts:
                end = e["t"][i] if i < len(e["t"]) and i not in cuts else e["t"][i - 1]
                if end > e["t"][start]:
                    by_kind.setdefault(kind, []).append((e["unidad"], e["t"][start], end - e["t"][start]))
                start, kind = i, new
    fig = go.Figure()
    start_ts = pd.Timestamp(result["desde"])
    for kind in ("cargado", "vacio", "movimiento", "carga", "descarga", "espera", "otra", "detenido"):
        rows = by_kind.get(kind)
        if not rows:
            continue
        fig.add_trace(go.Bar(y=[r[0] for r in rows], x=[r[2] for r in rows], base=[r[1] for r in rows], orientation="h",
                             name=t(f"opp.rec.kind.{kind}"), marker={"color": TIMELINE_COLORS[kind], "line": {"width": 0}},
                             customdata=[(start_ts + pd.Timedelta(seconds=r[1])).strftime("%H:%M") for r in rows],
                             hovertemplate="%{y} · %{customdata} · %{x:.0f} s<extra>" + t(f"opp.rec.kind.{kind}") + "</extra>"))
    step = 3600 if duration > 4 * 3600 else 1800 if duration > 3600 else 900
    ticks = list(range(0, int(duration) + 1, step))
    units = [e["unidad"] for e in result["equipos"]]
    _style(fig, height=110 + 34 * len(units), legend=True,
           xaxis={"range": [0, duration], "tickvals": ticks,
                  "ticktext": [(start_ts + pd.Timedelta(seconds=s)).strftime("%H:%M") for s in ticks]},
           yaxis={"categoryorder": "array", "categoryarray": units[::-1], "type": "category"})
    fig.update_layout(barmode="overlay", bargap=0.35, margin={"l": 16, "r": 16, "t": 40, "b": 32},
                      shapes=[{"type": "line", "xref": "x", "yref": "paper", "x0": 0, "x1": 0, "y0": 0, "y1": 1,
                               "line": {"color": "#1f2933", "width": 2}}])
    return fig


def _minutes(value) -> str:
    if value is None or pd.isna(value):
        return "—"
    value = float(value)
    return f"{int(value // 60)} h {int(round(value % 60)):02d} min" if value >= 60 else f"{value:.0f} min"


def summary_table(result: Optional[dict]) -> html.Div:
    if not result or not result.get("equipos"):
        return html.P(t("opp.rec.choose"), className="text-muted mb-0")
    palette = colors(result)
    header = html.Tr([html.Th(t(f"opp.rec.col.{k}"), className="oil-col-left" if k in ("unit", "stops") else "oil-col-right")
                      for k in ("unit", "distance", "moving", "stopped", "loaded", "empty", "speed", "stops")])
    rows = []
    for e in result["equipos"]:
        swatch = html.Span(className="opp-rec__swatch", style={"background": palette[e["unidad"]]})
        r = e.get("resumen")
        if not r:
            rows.append(html.Tr([html.Th([swatch, e["unidad"]], scope="row", className="oil-col-left"),
                                 html.Td(t("opp.rec.no_signal"), colSpan=7, className="text-muted")]))
            continue
        stops = ", ".join(f"{n} {t(f'opp.rec.stop.{k}').lower()}" for k, n in (r.get("detenciones") or {}).items()) or "—"
        speed = r.get("vel_media_mov_kmh")
        rows.append(html.Tr([
            html.Th([swatch, e["unidad"]], scope="row", className="oil-col-left"),
            html.Td(f"{fmt(r['distancia_km'], 1)} km", className="oil-col-right"),
            html.Td(_minutes(r["movimiento_min"]), className="oil-col-right"),
            html.Td(_minutes(r["detenido_min"]), className="oil-col-right"),
            html.Td(_minutes(r["cargado_min"]), className="oil-col-right"),
            html.Td(_minutes(r["vacio_min"]), className="oil-col-right"),
            html.Td(f"{speed:.0f} / {r['vel_max_kmh']:.0f} km/h" if speed is not None else f"— / {r['vel_max_kmh']:.0f} km/h",
                    className="oil-col-right"),
            html.Td(stops, className="oil-col-left"),
        ]))
    return html.Div(html.Table([html.Thead(header), html.Tbody(rows)], className="oil-table opp-gps__table"),
                    className="opp-ftable__scroll")


def payload_block(result: Optional[dict]) -> Optional[html.Div]:
    """Material moved (onboard weighing, today CDA): trips dumped in the window, per truck and one by one."""
    if not result or not result.get("payload"):
        return None
    trucks = [e for e in result["equipos"] if e.get("resumen") and e.get("viajes") is not None]
    if not trucks:
        return None
    palette = colors(result)
    total = sum(e["resumen"].get("toneladas") or 0 for e in trucks)
    per_truck = [html.Tr([html.Th([html.Span(className="opp-rec__swatch", style={"background": palette[e["unidad"]]}), e["unidad"]],
                                  scope="row", className="oil-col-left"),
                          html.Td(str(e["resumen"].get("viajes", 0)), className="oil-col-right"),
                          html.Td(f"{fmt(e['resumen'].get('toneladas', 0), 0)} t", className="oil-col-right"),
                          html.Td("—" if e["resumen"].get("t_por_viaje") is None else f"{e['resumen']['t_por_viaje']:.0f} t", className="oil-col-right"),
                          html.Td("—" if e["resumen"].get("t_por_hora") is None else f"{fmt(e['resumen']['t_por_hora'], 0)} t/h", className="oil-col-right"),
                          html.Td(t("opp.rec.loaded_at_close") if e["resumen"].get("cargado_al_cierre") else "", className="oil-col-left")])
                 for e in trucks]
    trips = sorted(((e["unidad"], v) for e in trucks for v in e["viajes"]),
                   key=lambda x: (x[1].get("descarga") or x[1].get("carga") or {}).get("s", 1e12))
    trip_rows = [html.Tr([html.Th([html.Span(className="opp-rec__swatch", style={"background": palette[u]}), u], scope="row", className="oil-col-left"),
                          html.Td(v["carga"]["hora"][11:16] if v.get("carga") else t("opp.rec.before"), className="oil-col-center"),
                          html.Td(v["descarga"]["hora"][11:16] if v.get("descarga") else t("opp.rec.after"), className="oil-col-center"),
                          html.Td(fmt(v["toneladas"], 1), className="oil-col-right"),
                          html.Td(_minutes(v["min_cargado"]), className="oil-col-right"),
                          html.Td(fmt(v["km_cargado"], 1), className="oil-col-right")])
                 for u, v in trips]
    def table(head, rows):
        return html.Div(html.Table([html.Thead(html.Tr([html.Th(h, className="oil-col-left" if i == 0 else "oil-col-right") for i, h in enumerate(head)])),
                                    html.Tbody(rows)], className="oil-table opp-gps__table"), className="opp-ftable__scroll mb-3")
    return html.Div([
        html.P(t("opp.rec.payload_lead", total=fmt(total, 0)), className="mb-2"),
        table([t(f"opp.rec.pcol.{k}") for k in ("unit", "trips", "dumped", "per_trip", "per_hour", "note")], per_truck),
        table([t(f"opp.rec.tcol.{k}") for k in ("unit", "load", "dump", "tonnes", "loaded", "km")], trip_rows),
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

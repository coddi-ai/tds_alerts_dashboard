"""Building blocks of Monitoreo > Operación y rendimiento: panel cards, KPI tiles, the decision table
and empty states. Figures come from operation_performance_charts.py; data rules from
src/data/operation_performance.py.

Follows the Monitor de Aceite conventions (ui_notes_improved.md): KPI tiles are `oil_ui.kpi_tile`,
color is never the only signal (every decision chip carries its word) and metadata is a caption.
"""

from __future__ import annotations

import re
from typing import Optional

import dash_bootstrap_components as dbc
import numpy as np
import pandas as pd
from dash import dash_table, dcc, html

from dashboard.components.oil_table import ASC, DESC, sortable_th
from dashboard.components.oil_ui import NEUTRAL, kpi_tile, severity_chip
from dashboard.components.operation_performance_charts import (
    DEMAND_BANDS, MAX_CURVE_UNITS, STRESS_DECIMALS, demand_band, fmt, stress_label,
)
from shared.severity import SEVERITY_TIERS, STATUS_TIERS
from src.data import operation_performance as op
from src.i18n import t

GRAPH_CONFIG = {"displaylogo": False, "responsive": True,
                "modeBarButtonsToRemove": ["lasso2d", "select2d"]}


# Tall figures (a row per unit: 44 in Capstone) scroll inside their card instead of stretching the row.
SCROLL_HEIGHT = 620


def graph(graph_id: Optional[str] = None, figure=None, scroll: Optional[str] = None, config: Optional[dict] = None):
    """A figure (or an empty slot a callback fills) with the dashboard's loading spinner. `scroll="y"`
    keeps a tall figure inside SCROLL_HEIGHT px; `scroll="x"` lets a wide one (its minWidth set by its
    callback) scroll sideways. `config` adds to (or overrides) GRAPH_CONFIG."""
    props = {"config": {**GRAPH_CONFIG, **(config or {})}}
    if graph_id:
        props["id"] = graph_id
    if figure is not None:
        props["figure"] = figure
    loading = dcc.Loading(dcc.Graph(**props), type="circle", delay_show=250)
    if scroll == "y":
        return html.Div(loading, className="opp-scroll-y", style={"maxHeight": f"{SCROLL_HEIGHT}px"})
    if scroll == "x":
        return html.Div(loading, className="opp-scroll-x")
    return loading


def panel_card(title: str, question: str, body, *, how_to_read: Optional[str] = None, controls=None,
               caption=None, icon: str = "fa-chart-bar", panel_id: Optional[str] = None) -> dbc.Card:
    """A panel: its title and the question it answers, optional controls above the figure, and a
    "Cómo se lee" note below it."""
    header = html.Div([
        html.Div([
            html.Span(html.I(className=f"fas {icon}", **{"aria-hidden": "true"}), className="opp-panel__icon"),
            html.Div([
                html.H5(title, className="opp-panel__title mb-0"),
                html.P(question, className="opp-panel__question mb-0"),
            ]),
        ], className="opp-panel__heading"),
        html.Div(caption, className="opp-panel__caption") if caption is not None else None,
    ], className="opp-panel__header")
    children = [header]
    if controls is not None:
        children.append(html.Div(controls, className="opp-panel__controls"))
    children.append(body)
    # `is not None`: a component a callback fills (an empty Span) is falsy, Dash components count children.
    if how_to_read is not None and how_to_read != "":
        children.append(html.P([
            html.I(className="fas fa-circle-info me-2", **{"aria-hidden": "true"}),
            html.Strong(t("opp.how_to_read") + " "), how_to_read,
        ], className="opp-panel__howto mb-0"))
    attrs = {"id": panel_id} if panel_id else {}
    return dbc.Card(dbc.CardBody(children), className="shadow-sm mb-4 opp-panel", **attrs)


def control(label: str, component, control_id: str, *, width: Optional[int] = None) -> html.Div:
    """A panel control with its real <label for>."""
    style = {"minWidth": f"{width}px"} if width else None
    return html.Div([html.Label(label, htmlFor=control_id, className="oil-filter-label"), component],
                    className="opp-control", style=style)


def empty_state(title: str, text: str, icon: str = "fa-truck-moving") -> html.Div:
    return html.Div([
        html.I(className=f"fas {icon} opp-empty__icon", **{"aria-hidden": "true"}),
        html.H5(title, className="mt-3 mb-1"),
        html.P(text, className="text-muted mb-0"),
    ], className="opp-empty")


def decision_chip(decision) -> html.Span:
    """The decision word on its severity tint (neutral for "Sin datos suficientes")."""
    tier = op.DECISION_TIER.get(decision)
    tone = SEVERITY_TIERS[tier] if tier else NEUTRAL
    return html.Span(decision or "—", className="kpi-chip", style={"background": tone["bg"], "color": tone["text"]})


# ------------------------------------------------------------------------------------------------
# Ranking and the unit under analysis
# ------------------------------------------------------------------------------------------------

def decision_counts(camiones: Optional[pd.DataFrame]) -> html.Div:
    """"23 Conforme · 12 Seguimiento · 9 Revisar": one chip per decision present."""
    if camiones is None or camiones.empty:
        return html.Div()
    counts = camiones["decision"].value_counts()
    chips = [html.Span([html.Strong(f"{int(counts[d])} "), decision_chip(d)], className="opp-count")
             for d in op.DECISIONS if d in counts]
    return html.Div(chips, className="opp-counts")


def unit_options(camiones: Optional[pd.DataFrame]) -> list:
    """Every unit of the week in natural order (letters, then the number ascending), labelled with
    its decision."""
    if camiones is None or camiones.empty:
        return []
    decisions = dict(zip(camiones["unidad"], camiones["decision"]))
    return [{"label": f"{u} · {decisions[u]}", "value": u} for u in op.sort_units(decisions)]


def curve_unit_options(per_unit: pd.DataFrame, model: Optional[str], selected) -> list:
    """Units with loaded full-throttle climbs, in natural order. A unit of another model than the
    curve's, or any new one once MAX_CURVE_UNITS are selected, is listed but disabled."""
    selected = set(selected or [])
    several_models = per_unit["modelo"].nunique() > 1
    full = len(selected) >= MAX_CURVE_UNITS
    options = []
    for row in per_unit.itertuples():
        label = t("opp.curve.unit_option", unidad=row.unidad, n=int(row.pasadas))
        if several_models:
            label += f" · {row.modelo}"
        other_model = model is not None and row.modelo != model
        options.append({"label": label, "value": row.unidad,
                        "disabled": row.unidad not in selected and (other_model or full)})
    return options


def _leveled(value, level: Optional[str]):
    """A figure's value in its level's color (op.kpi_level: green good, amber watch, red bad); plain
    when the figure has no range of its own."""
    if not level:
        return value
    return html.Span(value, className=f"opp-level opp-level--{level}",
                     style={"color": SEVERITY_TIERS[level]["text"]})


def _stat(label: str, value, caption: Optional[str] = None, trend: Optional[tuple] = None,
          level: Optional[str] = None) -> html.Div:
    """A figure of the unit's card: its value in the color of its own range (`level`), and `trend` =
    (tier, text) from _trend: its change against the earlier weeks, a chip colored by that change
    alone (green better, amber / red worse, neutral about the same)."""
    tier, text = trend or (None, None)
    return html.Div([
        html.Div(label, className="opp-stat__label"),
        html.Div(_leveled(value, level), className="opp-stat__value"),
        html.Div(severity_chip(tier, text), className="opp-stat__trend") if text else None,
        html.Div(caption, className="opp-stat__caption") if caption else None,
    ], className="opp-stat")


def unit_focus(data: op.WeekData, unit: Optional[str]) -> html.Div:
    """What the selected unit's week looks like: decision and rank in its fleet, then its figures: IVs,
    climbs, minutes lost and what it operated (trips, seconds lost per trip, engine load against its
    fleet, hours climbing)."""
    row = op.unit_row(data.camiones, unit)
    if row is None:
        return html.P(t("opp.focus.none"), className="text-muted mb-0")
    fleet_size = int((data.camiones["flota"] == row["flota"]).sum())
    operation = op.unit_operation(data.pasadas, data.camiones)
    mine = operation[operation["unidad"] == unit].iloc[0]
    fleet_units = set(data.camiones.loc[data.camiones["flota"] == row["flota"], "unidad"])
    fleet_ops = operation[operation["unidad"].isin(fleet_units)]
    fleet_load = fleet_ops["carga_motor"].median()
    fleet_loss = fleet_ops["s_perdidos_viaje"].median()
    shares = op.unit_lost_shares(data.camiones, data.pasadas)
    fleet_share = shares.reindex(list(fleet_units)).median()
    rank = t("opp.focus.rank", n=int(row["ranking"]), total=fleet_size, flota=row["flota"])
    # Each figure against the unit's own earlier weeks (up to BASELINE_WEEKS).
    figures = op.unit_figures(data.camiones, data.pasadas, unit) or {}
    baseline = op.unit_baseline(data.client, data.week, unit)

    def trend(key, figure=None):
        return _trend(key, figures.get(figure or key), baseline)

    def level(key):
        reference = {"s_perdidos_viaje": fleet_loss, "lost_share": fleet_share}.get(key)
        return op.kpi_level(key, figures.get(key), reference)

    # One horizontal strip: who (decision, rank) · the figures.
    head = html.Div([
        html.Div(unit, className="opp-focus__unit"),
        html.Div(rank, className="opp-focus__rank mb-2"),
        decision_chip(row["decision"]),
    ], className="opp-focus__who")
    return dbc.Row([
        dbc.Col(head, xs=12, lg=3, xl=2, className="mb-3"),
        dbc.Col(html.Div([
            _stat(t("opp.focus.iv_rel"), fmt(row["iv_rel_p50"]), t("opp.focus.iv_rel_caption"), trend("iv_rel_p50"),
                  level("iv_rel_p50")),
            _stat(t("opp.focus.iv_curve"), fmt(row["iv_p50"]), t("opp.focus.iv_curve_caption"), trend("iv_p50"),
                  level("iv_p50")),
            _stat(t("opp.focus.climbs"), fmt(row["pasadas_capacidad"], 0), trend=trend("pasadas_capacidad")),
            # Minutes grow with how much it climbed: compared as a share of its time climbing at full throttle.
            _stat(t("opp.focus.lost"), fmt(row["min_perdidos_flota"], 0), t("opp.focus.lost_caption"),
                  trend("lost_share"), level("lost_share")),
            _stat(t("opp.focus.trips"), fmt(mine["viajes"], 0),
                  t("opp.focus.trips_caption", km=fmt(mine["km_subida"], 0)), trend("viajes")),
            _stat(t("opp.focus.loss_per_trip"), _seconds(mine["s_perdidos_viaje"]),
                  t("opp.focus.fleet_value", value=_seconds(fleet_loss)), trend("s_perdidos_viaje"),
                  level("s_perdidos_viaje")),
            _stat(t("opp.focus.engine_load"), _percent(mine["carga_motor"]),
                  t("opp.focus.fleet_value", value=_percent(fleet_load)), trend("carga_motor")),
            _stat(t("opp.focus.hours"), fmt(mine["h_subida"], 1), t("opp.focus.hours_caption"), trend("h_subida")),
        ], className="opp-stats opp-stats--wide"), xs=12, lg=9, xl=10, className="mb-3"),
    ], className="opp-focus g-3")


def unit_ramp_list(ramps: pd.DataFrame, selected: Optional[str]) -> html.Div:
    """The unit's ramps, most demanding first, next to its map: each a button (pattern id
    `opp-unit-ramp-btn`) with the ramp's demand band color, its grade and length, and the unit's IV
    against the curve and against its fleet there (flagged when it loses: relative IV < 0,97). A first
    button shows every ramp again. The selected one is marked."""
    all_button = html.Button(
        [html.I(className="fas fa-layer-group me-2", **{"aria-hidden": "true"}), t("opp.unit_ramps.all")],
        id={"type": "opp-unit-ramp-btn", "rampa": ""}, n_clicks=0,
        className="opp-ramp-btn opp-ramp-btn--all" + (" is-active" if not selected else ""),
    )
    if ramps is None or ramps.empty:
        return html.Div([all_button, html.P(t("opp.focus.no_ramps", n=op.MIN_UNIT_RAMP_CLIMBS),
                                            className="text-muted small mt-2 mb-0")], className="opp-ramp-list")
    buttons = [all_button]
    for r in ramps.itertuples():
        _low, _key, color, _width = DEMAND_BANDS[demand_band(r.pend_pct)]
        loses = pd.notna(r.iv_rel) and r.iv_rel < op.IV_REL_REVIEW
        buttons.append(html.Button([
            html.Span(className="opp-ramp-btn__swatch", style={"background": color}),
            html.Span([html.Span(r.rampa_id, className="opp-ramp-btn__id"),
                       html.Span(t("opp.unit_ramps.grade", pend=fmt(r.pend_pct, 1), km=fmt(r.km, 1)),
                                 className="opp-ramp-btn__name")]),
            html.Span([
                t("opp.unit_ramps.iv", iv=fmt(r.iv), rel=fmt(r.iv_rel), n=int(r.pasadas)),
                html.Span(t("opp.unit_ramps.loses"), className="opp-ramp-btn__flag") if loses else None,
            ], className="opp-ramp-btn__value"),
        ], id={"type": "opp-unit-ramp-btn", "rampa": r.rampa_id}, n_clicks=0,
            className="opp-ramp-btn" + (" is-active" if r.rampa_id == selected else ""),
            title=t("opp.unit_ramps.button_title")))
    return html.Div(buttons, className="opp-ramp-list")


# ------------------------------------------------------------------------------------------------
# Resumen
# ------------------------------------------------------------------------------------------------

def _seconds(value) -> str:
    return "—" if value is None or pd.isna(value) else f"{fmt(value, 0)} s"


def _percent(value) -> str:
    return "—" if value is None or pd.isna(value) else f"{fmt(value, 0)} %"


def _high_load_caption(kpis: dict) -> str:
    share, top = kpis.get("high_load_share"), kpis.get("high_load_top")
    text = t("opp.kpi.high_load_caption", pct=fmt(100 * share, 0) if share is not None else "—",
             load=fmt(op.HIGH_ENGINE_LOAD, 0), n=fmt(kpis.get("trips"), 0))
    if top:
        text += " · " + t("opp.kpi.high_load_top", unidad=top[0], h=fmt(top[1], 1))
    return text


def _weeks_label(baseline: Optional[dict]) -> str:
    weeks = (baseline or {}).get("weeks") or []
    if not weeks:
        return ""
    if len(weeks) == 1:
        return t("opp.kpi.vs_week", n=weeks[0].number)
    return t("opp.kpi.vs_weeks", first=weeks[0].number, last=weeks[-1].number)


def _trend(key: str, value, baseline: Optional[dict]):
    """(tier, chip text) of a figure's change against the earlier weeks: "▲ 12 % vs S43–S46", or
    "▼ 0,3 %" for an index. The tier is that change alone (op.kpi_trend): better green, worse amber /
    red, about the same (or a figure without a judgement) neutral. (None, None) without an earlier
    week. Where the figure itself stands is the value's color (_leveled), not the chip's."""
    trend = op.kpi_trend(key, value, (baseline or {}).get(key))
    if trend is None:
        return None, None
    change = trend["change"]
    if op.KPI_TREND[key]["relative"]:
        # An index moves by tenths of a percent: one decimal; other figures whole percents.
        decimals = 1 if key.startswith("iv") else 0
        shown = round(abs(100 * change), decimals)
        amount = f"{fmt(shown, decimals)} %"
    elif key == "carga_motor":
        shown = round(abs(change))
        amount = t("opp.kpi.points", n=fmt(shown, 0))       # percentage points of engine load
    else:
        shown = round(abs(change), 2)
        amount = fmt(shown)
    if shown == 0:
        # A change that rounds to nothing reads "0 %" (or "0 pts"): no arrow, no decimals.
        zero = t("opp.kpi.points", n="0") if key == "carga_motor" else "0 %"
        return trend["tier"], f"{zero} {_weeks_label(baseline)}"
    arrow = "▲" if change > 0 else "▼"
    return trend["tier"], f"{arrow} {amount} {_weeks_label(baseline)}"


def kpi_row(kpis: dict, measured_payload: bool, baseline: Optional[dict] = None) -> dbc.Row:
    """Minutes lost · the fleet's speed index · engine hours at high load · km climbed loaded. Each tile
    takes the color of how it compares with the mean of the earlier weeks (better green, worse amber or
    red, about the same neutral), with the change in its chip."""
    share = kpis.get("lost_share")
    lost_caption = (t("opp.kpi.lost_minutes_share", pct=fmt(100 * share, 1)) if share is not None
                    else t("opp.kpi.lost_minutes_caption"))
    if measured_payload and kpis.get("tonnes"):
        distance_caption = t("opp.kpi.distance_caption_tonnes", h=fmt(kpis["hours_loaded"], 0),
                             kt=fmt(kpis["tonnes"] / 1000, 1))
    else:
        per_trip = kpis["km_loaded"] / kpis["trips"] if kpis.get("trips") else None
        distance_caption = t("opp.kpi.distance_caption", h=fmt(kpis["hours_loaded"], 0), km=fmt(per_trip, 1))
    figures = [
        # Compared as their share of the climbing time: fewer minutes in a quieter week is not better.
        ("lost_share", t("opp.kpi.lost_minutes"), fmt(kpis["lost_minutes"], 0), "fa-clock", lost_caption),
        ("iv_weighted", t("opp.kpi.iv_fleet"), fmt(kpis.get("iv_weighted")), "fa-gauge-high",
         t("opp.kpi.iv_weighted_caption" if measured_payload else "opp.kpi.iv_weighted_caption_nominal",
           km=fmt(kpis.get("km_base"), 0), iv=fmt(kpis.get("iv_median")))),
        # Hours depend on how much the fleet worked: they are compared as a share of the time on ramps.
        ("high_load_share", t("opp.kpi.high_load"), f'{fmt(kpis.get("high_load_hours"), 0)} h', "fa-gauge-simple-high",
         _high_load_caption(kpis)),
        ("km_loaded", t("opp.kpi.distance"), f'{fmt(kpis.get("km_loaded"), 0)} km', "fa-mountain", distance_caption),
    ]
    tiles = []
    for key, label, value, icon, caption in figures:
        tier, chip = _trend(key, kpis.get(key), baseline)
        value = _leveled(value, op.kpi_level(key, kpis.get(key)))
        tiles.append(kpi_tile(label, value, icon=icon, tier=tier, chip=chip, caption=caption))
    return dbc.Row([dbc.Col(tile, xs=12, sm=6, xl=3, className="mb-3") for tile in tiles], className="mb-1")


# The fleet view's table: who goes to the bottom of the pit. The cause and the climbs are in the
# unit's evidence; here, performance and what each truck operated.
DECISION_TABLE_COLUMNS = (
    ("ranking", "opp.col.ranking"), ("unidad", "opp.col.unit"), ("flota", "opp.col.fleet"),
    ("iv_rel_p50", "opp.col.iv_rel"), ("iv_p50", "opp.col.iv_curve"), ("viajes", "opp.col.trips"),
    ("s_perdidos_viaje", "opp.col.loss_per_trip"), ("decision", "opp.col.decision"),
)
NUMERIC_COLUMNS = ("ranking", "iv_rel_p50", "iv_p50", "viajes", "s_perdidos_viaje")


def decision_rows(camiones: Optional[pd.DataFrame], decisions=None,
                  operation: Optional[pd.DataFrame] = None) -> list:
    """Rows of the decision table, by fleet and ranking (best first); IVs with 2 decimals. Each row's
    `id` is its unit, so a click on the row selects it."""
    if camiones is None or camiones.empty:
        return []
    df = camiones.copy()
    if operation is not None and not operation.empty:
        df = df.merge(operation[["unidad", "viajes", "s_perdidos_viaje"]], on="unidad", how="left")
    for column in ("viajes", "s_perdidos_viaje"):
        if column not in df:
            df[column] = np.nan
    if decisions:
        df = df[df["decision"].isin(decisions)]
    df = df.sort_values(["flota", "ranking"])
    rows = []
    for row in df.itertuples():
        rows.append({
            "id": row.unidad,
            "ranking": int(row.ranking) if pd.notna(row.ranking) else None,
            "unidad": row.unidad, "flota": row.flota,
            "iv_rel_p50": round(float(row.iv_rel_p50), 2) if pd.notna(row.iv_rel_p50) else None,
            "iv_p50": round(float(row.iv_p50), 2) if pd.notna(row.iv_p50) else None,
            "viajes": int(row.viajes) if pd.notna(row.viajes) else None,
            "s_perdidos_viaje": round(float(row.s_perdidos_viaje), 1) if pd.notna(row.s_perdidos_viaje) else None,
            "decision": row.decision,
        })
    return rows


def decision_table(table_id: str, rows: list, show_fleet: bool) -> dash_table.DataTable:
    """Sortable table; the decision cell takes its decision's tint (and keeps its word)."""
    columns = [
        {"name": t(label), "id": key, "type": "numeric" if key in NUMERIC_COLUMNS else "text"}
        for key, label in DECISION_TABLE_COLUMNS if show_fleet or key != "flota"
    ]
    conditional = [
        {"if": {"filter_query": f'{{decision}} = "{decision}"', "column_id": "decision"},
         "backgroundColor": (SEVERITY_TIERS[tier] if tier else NEUTRAL)["bg"],
         "color": (SEVERITY_TIERS[tier] if tier else NEUTRAL)["text"], "fontWeight": 700}
        for decision, tier in op.DECISION_TIER.items()
    ]
    return dash_table.DataTable(
        # Every truck on one scrolling list, the header kept in view (operation_performance.css), level
        # with the ranking next to it.
        id=table_id, columns=columns, data=rows, sort_action="native", page_action="none",
        style_as_list_view=True, cell_selectable=True,
        style_table={"overflowX": "auto", "overflowY": "auto", "maxHeight": f"{SCROLL_HEIGHT}px"},
        style_header={"backgroundColor": "#1e293b", "color": "#ffffff", "fontWeight": 600, "fontSize": 12,
                      "border": "none", "whiteSpace": "normal"},
        style_cell={"fontFamily": "inherit", "fontSize": 13, "padding": "8px 10px", "textAlign": "left",
                    "border": "none", "borderBottom": "1px solid #e2e8f0", "whiteSpace": "normal", "height": "auto"},
        style_cell_conditional=[{"if": {"column_id": c}, "textAlign": "right"} for c in NUMERIC_COLUMNS]
        + [{"if": {"column_id": "unidad"}, "fontWeight": 700, "cursor": "pointer"}],
        style_data_conditional=conditional + [
            {"if": {"state": "active"}, "backgroundColor": "#e0ecff", "border": "1px solid #2563eb"},
        ],
    )


def low_efficiency_card(camiones: Optional[pd.DataFrame]) -> Optional[dbc.Card]:
    """Clients without payload (Capstone): trucks whose median IV is below 1 at nominal load."""
    rows = op.low_efficiency(camiones)
    if rows.empty:
        body = html.P(t("opp.low_eff.none"), className="text-muted mb-0")
    else:
        body = html.Ul([
            html.Li([
                html.Strong(row.unidad), html.Span(f" · {row.flota}", className="text-muted"),
                html.Span(t("opp.low_eff.item", iv=fmt(row.iv_p50), pct=fmt(100 * row.pasadas_bajo_1, 0)),
                          className="ms-2"),
            ]) for row in rows.itertuples()
        ], className="opp-list mb-0")
    return panel_card(
        t("opp.low_eff.title"), t("opp.low_eff.question"), body,
        how_to_read=t("opp.low_eff.how"), icon="fa-weight-hanging",
    )


def method_accordion(measured_payload: bool, *more) -> dbc.Accordion:
    """What IV, relative IV and the decision mean, collapsed by default; `more`: other collapsed items."""
    load = t("opp.method.load_measured" if measured_payload else "opp.method.load_nominal")
    ok, review = fmt(op.IV_REL_OK), fmt(op.IV_REL_REVIEW)
    items = [
        html.Li([html.Strong(t("opp.method.iv_label") + " · "), t("opp.method.iv")]),
        html.Li([html.Strong(t("opp.method.iv_rel_label") + " · "), t("opp.method.iv_rel")]),
        html.Li([html.Strong(t("opp.method.base_label") + " · "), t("opp.method.base")]),
        html.Li([html.Strong(t("opp.method.load_label") + " · "), load]),
        html.Li([html.Strong(t("opp.method.decision_label") + " · "),
                 decision_chip(op.CONFORME), f" ≥ {ok} · ", decision_chip(op.SEGUIMIENTO), f" {review} – {ok} · ",
                 decision_chip(op.REVISAR), f" < {review} · ", decision_chip(op.SIN_DATOS), " ",
                 t("opp.method.min_climbs", n=op.MIN_CLIMBS)]),
    ]
    return dbc.Accordion(
        [dbc.AccordionItem(html.Ul(items, className="opp-list mb-0"), title=t("opp.method.title"), item_id="method"), *more],
        start_collapsed=True, className="mb-4 opp-method",
    )


# ------------------------------------------------------------------------------------------------
# Fleet table: who goes to the bottom of the pit (like the oil monitor's "Estado por Componente y Máquina")
# ------------------------------------------------------------------------------------------------

FLEET_TABLE = "opp-fleet"            # prefix of the table's pattern ids (opp-fleet-sort, opp-fleet-unit)
# Best relative IV first, like the decision; a header click sorts by its column.
FLEET_TABLE_SORT = {"col": "iv_rel_p50", "dir": DESC}
# Figures read against the fleet median: a tint from this far off it (15 %), orange above, blue below.
VS_FLEET_BAND = 0.15
MORE_TONE = {"bg": "#ffedd5", "text": "#9a3412", "border": "#fdba74"}
LESS_TONE = {"bg": "#dbeafe", "text": "#1e40af", "border": "#93c5fd"}
# Figures with a range of their own: a severity tint (op.kpi_level), not a comparison with the fleet.
PERIOD_STATE = "estado_periodo"     # below its peers over the whole period (GPS Analytics)
PERIOD_STATE_TIER = {"confirmado": "alto", "a confirmar": "atencion"}
LEVELED = ("iv_rel_p50", "iv_p50", "s_perdidos_viaje")
TEXT_COLUMNS = ("unidad", "decision", "flota", PERIOD_STATE)


def next_fleet_sort(sort: Optional[dict], col: str) -> dict:
    """A header click: the same column flips its direction; a new one starts A-Z for the unit, the
    decision (Conforme first) and the fleet, and highest first for a figure."""
    sort = sort or {}
    if sort.get("col") == col:
        return {"col": col, "dir": ASC if sort.get("dir") == DESC else DESC}
    return {"col": col, "dir": ASC if col in TEXT_COLUMNS else DESC}


def sort_fleet_rows(stress: pd.DataFrame, sort: Optional[dict]) -> pd.DataFrame:
    """The units in the requested order; a unit without the value goes last either way, ties by unit."""
    sort = sort or FLEET_TABLE_SORT
    col, ascending = sort.get("col"), sort.get("dir") == ASC
    if col not in stress.columns:
        col, ascending = FLEET_TABLE_SORT["col"], False
    if col == "decision":
        key = stress["decision"].map({d: i for i, d in enumerate(op.DECISIONS)})
    elif col == PERIOD_STATE:
        key = stress[col].map({s: i for i, s in enumerate(PERIOD_STATE_TIER)})
    elif col in TEXT_COLUMNS:
        key = stress[col].astype(str).str.casefold()
    else:
        key = pd.to_numeric(stress[col], errors="coerce")
    df = stress.assign(_key=key, _unit=stress["unidad"].astype(str))
    present = df[df["_key"].notna()].sort_values(["_key", "_unit"], ascending=[ascending, True], kind="stable")
    missing = df[df["_key"].isna()].sort_values("_unit")
    return pd.concat([present, missing]).drop(columns=["_key", "_unit"]).reset_index(drop=True)


def _cell_classes(sticky: Optional[int]) -> str:
    if sticky:
        return f"oil-col-center opp-ftable__sticky opp-ftable__sticky--{sticky}"
    return "oil-col-center opp-ftable__extra"


# The decision cell is painted whole, like "Estado Máquina" in the oil matrix: Conforme quiet white,
# Seguimiento the orange tier, Revisar the deep red one; "Sin datos suficientes" neutral.
DECISION_SURFACE = {op.CONFORME: "normal", op.SEGUIMIENTO: "anormal", op.REVISAR: "critico"}


def _decision_cell(decision) -> html.Td:
    surface = DECISION_SURFACE.get(decision)
    if surface is None:
        cell = {"background": NEUTRAL["bg"], "color": NEUTRAL["text"]}
        badge = {"background": "#ffffff", "color": NEUTRAL["text"]}
    else:
        tier = STATUS_TIERS[surface]
        cell = {"background": tier["bg"], "color": tier["text"]}
        badge = {"background": tier["badge_bg"], "color": tier["badge_text"]}
    return html.Td(html.Span(decision or "—", className="kpi-chip opp-ftable__decision", style=badge),
                   className=_cell_classes(2) + " opp-ftable__decision-cell", style=cell)


def _period_state(state) -> html.Span:
    tier = PERIOD_STATE_TIER.get(state) if isinstance(state, str) else None
    if tier is None:
        return html.Span("—", className="oil-cell-empty")
    key = state.replace(" ", "_")
    return html.Span(t(f"opp.gps.persistence.{key}"), className="kpi-chip", title=t(f"opp.gps.persistence.{key}.help"),
                     style={"background": SEVERITY_TIERS[tier]["bg"], "color": SEVERITY_TIERS[tier]["text"]})


def _fleet_cell(metric: str, row, medians: dict, sticky: Optional[int]) -> html.Td:
    """One figure of a unit: IVs and the loss per trip in the tint of their level (green / amber / red);
    the operation figures against the fleet median (orange more, blue less, plain about the same)."""
    value = pd.to_numeric(row.get(metric), errors="coerce")
    if pd.isna(value):
        return html.Td(html.Span("—", className="oil-cell-empty"), className=_cell_classes(sticky))
    text = fmt(value, STRESS_DECIMALS.get(metric, 2))
    tone, title = None, None
    median = medians.get((row.get("flota"), metric))
    if metric in LEVELED:
        reference = median if metric == "s_perdidos_viaje" else None
        level = op.kpi_level(metric, value, reference)
        tone = SEVERITY_TIERS[level] if level else None
    elif metric == "indice_estres" or (median is not None and median > 0):
        ratio = value if metric == "indice_estres" else value / median
        title = f"{fmt(ratio, 2)}× {t('opp.stress.vs_fleet_median')}"
        if ratio >= 1 + VS_FLEET_BAND:
            tone = MORE_TONE
        elif ratio <= 1 - VS_FLEET_BAND:
            tone = LESS_TONE
    style = {"background": tone["bg"], "color": tone["text"], "borderColor": tone["border"]} if tone else None
    tone_class = " opp-ftable__value--toned" if tone else ""
    return html.Td(html.Span(text, className="opp-ftable__value" + tone_class, style=style, title=title),
                   className=_cell_classes(sticky))


def fleet_table(stress: Optional[pd.DataFrame], fixed: list, extra: list, measured_payload: bool,
                sort: Optional[dict] = None) -> html.Div:
    """One row per unit: the unit (a click opens its evidence), its decision and the `fixed` figures
    (load and relative IV) stay pinned on the left; the `extra` ones (shown with "Más variables")
    scroll sideways behind them. The header stays on top while the rows scroll. Any column sorts."""
    if stress is None or stress.empty:
        return html.P(t("opp.empty.no_stress"), className="text-muted text-center py-4")
    sort = sort or FLEET_TABLE_SORT
    view = {"sort": sort}
    df = sort_fleet_rows(stress, sort)
    pinned = [m for m in fixed if m in df.columns]
    shown_extra = [m for m in extra if m in df.columns]
    medians = {}
    for metric in [*pinned, *shown_extra]:
        if metric in ("flota", PERIOD_STATE):
            continue
        for fleet, value in pd.to_numeric(df[metric], errors="coerce").groupby(df["flota"]).median().items():
            medians[(fleet, metric)] = value

    def th(col, label, sticky=None):
        cell = sortable_th(FLEET_TABLE, col, label, view, align="left" if col == "unidad" else "center")
        place = f"opp-ftable__sticky opp-ftable__sticky--{sticky}" if sticky else "opp-ftable__extra"
        cell.className = f"{cell.className} {place}"
        return cell

    def label(metric):
        if metric == PERIOD_STATE:
            return t("opp.gps.persistence.col")
        return t("opp.fleet.table.fleet") if metric == "flota" else stress_label(metric, measured_payload)

    header = html.Tr([
        th("unidad", t("opp.fleet.table.unit"), 1),
        th("decision", t("opp.heatmap.decision"), 2),
        *[th(m, label(m), 3 + i) for i, m in enumerate(pinned)],
        *[th(m, label(m)) for m in shown_extra],
    ])
    body = []
    for _, row in df.iterrows():
        unit = row["unidad"]
        cells = [
            html.Th(html.Button(unit, id={"type": f"{FLEET_TABLE}-unit", "unit": unit}, className="oil-unit-btn",
                                type="button", n_clicks=0, title=t("opp.fleet.table.open_unit", unit=unit)),
                    scope="row", className="oil-col-left opp-ftable__sticky opp-ftable__sticky--1"),
            _decision_cell(row["decision"]),
            *[_fleet_cell(m, row, medians, 3 + i) for i, m in enumerate(pinned)],
        ]
        for metric in shown_extra:
            if metric == "flota":
                cells.append(html.Td(row["flota"], className=_cell_classes(None)))
            elif metric == PERIOD_STATE:
                cells.append(html.Td(_period_state(row[metric]), className=_cell_classes(None)))
            else:
                cells.append(_fleet_cell(metric, row, medians, None))
        body.append(html.Tr(cells))
    return html.Div(
        html.Table([html.Thead(header), html.Tbody(body)],
                   className=f"oil-table opp-ftable__table opp-ftable__table--pinned-{2 + len(pinned)}",
                   **{"aria-label": t("opp.panel.heatmap.title")}),
        className="opp-ftable__scroll", style={"maxHeight": f"{SCROLL_HEIGHT}px"},
    )


# ------------------------------------------------------------------------------------------------
# The unit's possible causes (gold `verificacion`, OP-PE verificacion/)
# ------------------------------------------------------------------------------------------------

# Verdict chips: the confirmed cause in the deep red tier, the supported one amber, "Sin causa mecánica"
# neutral and an oil finding light blue: a risk for the engine that does not explain the loss.
OIL_FINDING_TONE = {"bg": "#e0f2fe", "text": "#075985", "border": "#7dd3fc"}
VERDICT_TONE = {
    op.CONFIRMADA: SEVERITY_TIERS["alto"], op.APOYADA: SEVERITY_TIERS["atencion"],
    op.SIN_CAUSA_MECANICA: NEUTRAL, op.HALLAZGO_ACEITE: OIL_FINDING_TONE,
}
VERDICT_KEY = {
    op.CONFIRMADA: "confirmada", op.APOYADA: "apoyada", op.SIN_CAUSA_MECANICA: "sin_causa_mecanica",
    op.HALLAZGO_ACEITE: "hallazgo_aceite", op.PARCIAL: "parcial", op.DESCARTADA: "descartada",
    op.SIN_VERIFICAR: "sin_datos",
}


def verdict_label(verdict) -> str:
    key = VERDICT_KEY.get(verdict)
    return t(f"opp.causes.verdict.{key}") if key else str(verdict or "—")


def verdict_chip(verdict) -> html.Span:
    tone = VERDICT_TONE.get(verdict, NEUTRAL)
    return html.Span(verdict_label(verdict), className="kpi-chip opp-causes__verdict",
                     style={"background": tone["bg"], "color": tone["text"], "borderColor": tone.get("border")},
                     title=t(f"opp.causes.verdict.{VERDICT_KEY[verdict]}.help") if verdict in VERDICT_KEY else None)


def _text(value) -> str:
    text = "" if value is None or (not isinstance(value, str) and pd.isna(value)) else str(value).strip()
    return "" if text in ("", "—") else text


_DECIMAL = re.compile(r"(?<![\w.,])(\d+)\.(\d+)(?![\w.])")
_PERCENTILE = re.compile(r"\(p(\d+)\)")
LOW_PERCENTILE, HIGH_PERCENTILE = 10, 90


def plain_evidence(text: str) -> str:
    """The pipeline's evidence in plain words: "112.5 vs 173.6 kPa (p0)" reads "112,5 vs 173,6 kPa · percentil 0, de
    los más bajos", with the decimals of the current language."""
    def percentile(match) -> str:
        n = int(match.group(1))
        side = "low" if n <= LOW_PERCENTILE else "high" if n >= HIGH_PERCENTILE else "middle"
        return "· " + t(f"opp.causes.percentile.{side}", n=n)

    text = _DECIMAL.sub(lambda m: fmt(float(m.group(0)), len(m.group(2))), text)
    text = re.sub(r"\bp(\d+) de la flota", lambda m: t("opp.causes.percentile.oil", n=m.group(1)), text)
    return _PERCENTILE.sub(percentile, text)


def _evidence(value) -> html.Div:
    """The pipeline joins several signals (or oil elements) with " · ": one line each."""
    parts = [p.strip() for p in _text(value).split(" · ") if p.strip()]
    if not parts:
        return html.Span("—", className="oil-cell-empty")
    help_text = t("opp.causes.percentile.help") if any(re.search(r"\bp\d+\b", p) for p in parts) else None
    return html.Div([html.Div(plain_evidence(p)) for p in parts], className="opp-causes__evidence", title=help_text)


def _checked_summary(checked: dict) -> str:
    total = sum(checked.values())
    parts = [t("opp.causes.checked", n=total)]
    parts += [f"{verdict_label(v)}: {checked[v]}" for v in op.VERDICTS if checked.get(v)]
    return " · ".join(parts)


def unit_causes(data: op.WeekData, unit: Optional[str]) -> html.Div:
    """The possible causes of the unit chosen at the top of the page. First the engine causes (OP-PE
    `verificacion`): one row each (cause, verdict, the telemetry and oil evidence, since when, and the pipeline's
    note), with how many hypotheses were checked below. Then, when GPS Analytics published the week's causes, a
    second table with the five operational causes of the checklist (`operational_causes`)."""
    mechanical = _mechanical_causes(data, unit)
    if data.causas is None:
        return mechanical
    return html.Div([
        html.H6(t("opp.causes.mechanical.title"), className="opp-causes__section-title"),
        mechanical,
        html.H6(t("opp.causes.operational.title"), className="opp-causes__section-title mt-4"),
        operational_causes(data, unit),
    ])


def _mechanical_causes(data: op.WeekData, unit: Optional[str]) -> html.Div:
    if data.verificacion is None:
        return html.P(t("opp.causes.not_verified"), className="text-muted mb-0")
    return html.Div(_unit_causes_body(data, unit))


# --- Operational causes (GPS Analytics `causas_unidad`, `causas_rampa`) -----------------------------------
# Verdict: can the loss be put down to the cause? Sí red, Revisar en terreno amber, No and Sin datos neutral.
OPERATIONAL_VERDICT_TONE = {op.OP_SI: SEVERITY_TIERS["alto"], op.OP_REVISAR: SEVERITY_TIERS["atencion"]}
OPERATIONAL_VERDICT_KEY = {op.OP_SI: "si", op.OP_REVISAR: "revisar", op.OP_NO: "no", op.OP_SIN_DATOS: "sin_datos"}
OPERATIONAL_PEER_RAMPS = 2      # ramps with the unit's value against its peers shown per cause


def operational_chip(verdict) -> html.Span:
    tone = OPERATIONAL_VERDICT_TONE.get(verdict, NEUTRAL)
    key = OPERATIONAL_VERDICT_KEY.get(verdict, "sin_datos")
    return html.Span(t(f"opp.causes.operational.verdict.{key}"), className="kpi-chip opp-causes__verdict",
                     style={"background": tone["bg"], "color": tone["text"], "borderColor": tone.get("border")},
                     title=t(f"opp.causes.operational.verdict.{key}.help"))


def _number(row, name) -> Optional[float]:
    value = pd.to_numeric(row.get(name), errors="coerce") if hasattr(row, "get") else None
    return None if value is None or pd.isna(value) else float(value)


def _lines(*lines) -> html.Div:
    lines = [x for x in lines if x]
    if not lines:
        return html.Span("—", className="oil-cell-empty")
    return html.Div([html.Div(x) for x in lines], className="opp-causes__evidence")


def _where(row) -> html.Div:
    """In how many of the unit's comparable ramps (and share of its climbs) the cause holds."""
    ramps, yes = int(_number(row, "rampas_evaluadas") or 0), int(_number(row, "rampas_si") or 0)
    if not ramps:
        return _lines(t("opp.causes.operational.where.none"))
    share = _number(row, "fraccion_si")
    lines = [t("opp.causes.operational.where.some", yes=yes, n=ramps, pct=fmt((share or 0) * 100, 0))
             if yes else t("opp.causes.operational.where.no", n=ramps)]
    ids = _text(row.get("rampas_si_ids"))
    if ids:
        lines.append(t("opp.causes.operational.where.ramps", ramps=ids.replace(",", ", ")))
    return _lines(*lines)


def _peers(data: op.WeekData, unit: str, cause: str) -> html.Div:
    """The unit's value against its peers on the ramps where it is a low-IV case (GPS Analytics measures them
    there), plus, for the stops, the minutes lost waiting and in other stops against the fleet (`modos_unidad`)."""
    lines = []
    ramps = op.operational_ramps(data.causas_rampa, unit, cause)
    measured = ramps[ramps["valor"].notna()] if not ramps.empty and "valor" in ramps else ramps.iloc[:0]
    for _, r in measured.head(OPERATIONAL_PEER_RAMPS).iterrows():
        metric, value, peers = _text(r.get("metrica")), _number(r, "valor"), _number(r, "valor_pares")
        if peers is not None:
            lines.append(t("opp.causes.operational.peers.vs", ramp=r["rampa_id"], metric=metric,
                           value=fmt(value, 1), peers=fmt(peers, 1)))
        else:
            lines.append(t("opp.causes.operational.peers.value", ramp=r["rampa_id"], metric=metric, value=fmt(value, 1)))
        detail = _text(r.get("detalle"))
        if detail:
            lines.append(detail)
    # Ramps where the cause holds but GPS Analytics did not measure it (not a low-IV case there): the unit's IV
    # against its peers' on that ramp.
    shown = set(measured.head(OPERATIONAL_PEER_RAMPS)["rampa_id"]) if not measured.empty else set()
    holds = ramps[ramps["estado"].eq("Sí") & ~ramps["rampa_id"].isin(shown)] if not ramps.empty else ramps
    for _, r in holds.head(max(0, OPERATIONAL_PEER_RAMPS - len(shown))).iterrows():
        lines.append(t("opp.causes.operational.peers.iv", ramp=r["rampa_id"], iv=fmt(_number(r, "iv_p50"), 2),
                       peers=fmt(_number(r, "iv_pares_p50"), 2), climbs=int(_number(r, "pasadas") or 0)))
    if cause == "detenciones" and data.modos is not None:
        modes = data.modos[(data.modos["unidad"] == unit) & data.modos["modo"].isin(["espera", "otras_detenciones"])]
        if not modes.empty:
            by = modes.set_index("modo")
            def minutes(mode, column):
                return fmt(float(by.loc[mode, column]), 0) if mode in by.index else fmt(0, 0)
            lines.append(t("opp.causes.operational.peers.stops", wait=minutes("espera", "minutos"),
                           other=minutes("otras_detenciones", "minutos"),
                           excess=fmt(float(pd.to_numeric(modes["minutos_exceso"], errors="coerce").fillna(0).sum()), 0)))
    if not lines:
        lines.append(t("opp.causes.operational.peers.none"))
    return _lines(*lines)


def operational_causes(data: op.WeekData, unit: Optional[str]) -> html.Div:
    """The five operational causes of the checklist for the unit (GPS Analytics, against its peers on the same
    ramps and week): its verdict and, instead of telemetry and oil, where the cause holds, the unit against its
    peers, the next step and what would confirm it, and since which week."""
    if not unit:
        return html.P(t("opp.causes.select_unit"), className="text-muted mb-0")
    causes = op.unit_operational_causes(data.causas, unit)
    if causes.empty:
        return html.P(t("opp.causes.operational.unit_missing", unit=unit), className="text-muted mb-0")
    since = op.operational_since(data.client, data.week, unit)
    header = html.Tr([
        html.Th(t("opp.causes.col.cause"), className="oil-col-left"),
        html.Th(t("opp.causes.col.verdict")),
        html.Th(t("opp.causes.operational.col.where"), className="oil-col-left"),
        html.Th(t("opp.causes.operational.col.peers"), className="oil-col-left"),
        html.Th(t("opp.causes.operational.col.next"), className="oil-col-left"),
        html.Th(t("opp.causes.col.since"), className="oil-col-left"),
    ])
    body = []
    for number, (_, row) in enumerate(causes.iterrows(), start=1):
        cause, verdict = row["criterio"], row["veredicto"]
        start = since.get(cause)
        if verdict in (op.OP_SI, op.OP_REVISAR) and start is not None:
            since_cell = (t("opp.causes.operational.since", n=start.number) if start != data.week
                          else t("opp.causes.operational.this_week"))
        else:
            since_cell = html.Span("—", className="oil-cell-empty")
        acts = verdict in (op.OP_SI, op.OP_REVISAR)
        next_step = _lines(t(f"opp.causes.operational.next.{cause}") if acts else t("opp.causes.operational.next.none"),
                           t(f"opp.causes.operational.confirm.{cause}") if acts else None)
        name = [html.Span(f"{number}. {t(f'opp.causes.operational.cause.{cause}')}"),
                html.Div(t(f"opp.causes.operational.cause.{cause}.question"), className="opp-causes__note")]
        body.append(html.Tr([
            html.Th(name, scope="row", className="oil-col-left"),
            html.Td(operational_chip(verdict), className="oil-col-center"),
            html.Td(_where(row), className="oil-col-left"),
            html.Td(_peers(data, unit, cause), className="oil-col-left"),
            html.Td(next_step, className="oil-col-left"),
            html.Td(since_cell, className="oil-col-left"),
        ], className="opp-causes__op-row" + (" opp-causes__row--quiet" if not acts else "")))
    table = html.Div(
        html.Table([html.Thead(header), html.Tbody(body)],
                   className="oil-table opp-causes__table opp-causes__table--operational",
                   **{"aria-label": t("opp.causes.operational.title")}),
        className="opp-ftable__scroll",
    )
    counts = causes["veredicto"].value_counts()
    summary = " · ".join([t("opp.causes.operational.checked", n=len(causes))]
                         + [f"{t('opp.causes.operational.verdict.' + OPERATIONAL_VERDICT_KEY[v])}: {int(counts[v])}"
                            for v in op.OPERATIONAL_VERDICTS if v in counts])
    return html.Div([
        html.P(t("opp.causes.operational.hint"), className="opp-hint mb-2"),
        table,
        html.P(summary, className="opp-hint mt-2 mb-0"),
    ])


def _unit_causes_body(data: op.WeekData, unit: Optional[str]):
    if not unit:
        return html.P(t("opp.causes.select_unit"), className="text-muted mb-0")
    checked = op.unit_checked(data.verificacion, unit)
    if not checked:
        return html.P(t("opp.causes.unit_not_verified", unit=unit), className="text-muted mb-0")
    causes = op.unit_causes(data.verificacion, unit)
    summary = html.P(_checked_summary(checked), className="opp-hint mt-2 mb-0")
    if causes.empty:
        return html.Div([
            html.P([html.I(className="fas fa-circle-check me-2", **{"aria-hidden": "true"}),
                    t("opp.causes.none", unit=unit)], className="mb-0 opp-causes__none"),
            summary,
        ])
    header = html.Tr([
        html.Th(t("opp.causes.col.cause"), className="oil-col-left"),
        html.Th(t("opp.causes.col.verdict")),
        html.Th(t("opp.causes.col.telemetry"), className="oil-col-left"),
        html.Th(t("opp.causes.col.oil"), className="oil-col-left"),
        html.Th(t("opp.causes.col.since"), className="oil-col-left"),
    ])
    body = []
    for _, row in causes.iterrows():
        note = _text(row.get("nota"))
        # The whole row turns the card to the cause's evidence; the cause is a real button inside it, so
        # the row is reachable with the keyboard (its click bubbles up to the row).
        cause = [html.Button([html.Span(row["causa"]),
                              html.I(className="fas fa-chart-line ms-2", **{"aria-hidden": "true"})],
                             type="button", className="opp-causes__open",
                             title=t("opp.cause_detail.open", cause=row["causa"]))]
        if note:
            cause.append(html.Div(note, className="opp-causes__note"))
        body.append(html.Tr([
            html.Th(cause, scope="row", className="oil-col-left"),
            html.Td(verdict_chip(row["veredicto"]), className="oil-col-center"),
            html.Td(_evidence(row.get("telemetria")), className="oil-col-left"),
            html.Td(_evidence(row.get("aceite")), className="oil-col-left"),
            html.Td(_text(row.get("desde")) or html.Span("—", className="oil-cell-empty"), className="oil-col-left"),
        ], id={"type": CAUSE_ROW, "hipotesis": row["hipotesis"]}, n_clicks=0, className="opp-causes__row"))
    table = html.Div(
        html.Table([html.Thead(header), html.Tbody(body)], className="oil-table opp-causes__table",
                   **{"aria-label": t("opp.panel.unit_causes.title")}),
        className="opp-ftable__scroll",
    )
    hint = html.P([html.I(className="fas fa-hand-pointer me-2", **{"aria-hidden": "true"}), t("opp.causes.row_hint")],
                  className="opp-hint mb-2")
    return html.Div([hint, table, summary])


# --- The back of the card: the evidence of one cause --------------------------------------------

CAUSE_ROW = "opp-cause-row"         # pattern id type of a row of the causes table


def _detail_section(title: str, hint: str, body) -> html.Div:
    return html.Div([
        html.H6(title, className="opp-cause-detail__title mb-1"),
        html.P(hint, className="opp-hint mb-2"),
        body,
    ], className="opp-cause-detail__section")


def _checked_table(checked: pd.DataFrame) -> html.Div:
    """Sin causa mecánica: the engine causes it sums up, each with its verdict and what the data showed."""
    rows = [html.Tr([
        html.Th(row["causa"], scope="row", className="oil-col-left"),
        html.Td(verdict_chip(row["veredicto"]), className="oil-col-center"),
        html.Td(_evidence(row.get("telemetria")), className="oil-col-left"),
        html.Td(_evidence(row.get("aceite")), className="oil-col-left"),
    ]) for _, row in checked.iterrows()]
    header = html.Tr([
        html.Th(t("opp.causes.col.cause"), className="oil-col-left"),
        html.Th(t("opp.causes.col.verdict")),
        html.Th(t("opp.causes.col.telemetry"), className="oil-col-left"),
        html.Th(t("opp.causes.col.oil"), className="oil-col-left"),
    ])
    return html.Div(html.Table([html.Thead(header), html.Tbody(rows)], className="oil-table opp-causes__table",
                               **{"aria-label": t("opp.cause_detail.checked_title")}),
                    className="opp-ftable__scroll")


def cause_detail(evidence) -> html.Div:
    """The cause, its verdict and note, then its evidence: at most two charts, the telemetry against the
    fleet day by day with the unit's IV below, and the oil samples. "Sin causa mecánica" has no series of
    its own: it lists the engine causes it sums up."""
    from dashboard.components import operation_performance_charts as charts

    if evidence is None:
        return html.P(t("opp.cause_detail.missing"), className="text-muted mb-0")
    row = evidence.row
    facts = [verdict_chip(row.get("veredicto"))]
    since = _text(row.get("desde"))
    if since:
        facts.append(html.Span(since, className="opp-cause-detail__fact"))
    if not evidence.no_mechanical_cause:
        start, end = evidence.window
        facts.append(html.Span(t("opp.cause_detail.window", start=start.strftime("%d-%m"),
                                 end=end.strftime("%d-%m-%Y")), className="opp-cause-detail__fact"))
    parts = [html.Div([
        html.H5(f"{evidence.unit} · {row.get('causa')}", className="opp-cause-detail__cause mb-1"),
        html.Div(facts, className="opp-cause-detail__facts"),
    ], className="opp-cause-detail__header")]
    note = _text(row.get("nota"))
    if note:
        parts.append(html.P(note, className="opp-causes__note mb-3"))
    if evidence.no_mechanical_cause:
        if not evidence.checked.empty:
            parts.append(_detail_section(t("opp.cause_detail.checked_title"), plain_evidence(_text(row.get("telemetria"))),
                                         _checked_table(evidence.checked)))
        return html.Div(parts, className="opp-cause-detail")
    if not evidence.published:
        parts.append(html.P(t("opp.cause_detail.not_published"), className="opp-cause-detail__notice"))
    if evidence.signals:
        # how the signals were measured, in plain words (all the signals of a cause share it)
        groups = dict.fromkeys(s.group for s in evidence.signals if s.group)
        captions = [html.Small(t(f"opp.cause_detail.measured.{group}"), className="opp-cause-detail__caption")
                    for group in groups]
        parts.append(_detail_section(
            t("opp.cause_detail.telemetry_title"), t("opp.cause_detail.telemetry_hint"),
            html.Div([graph(figure=charts.cause_signals_figure(evidence)), *captions])))
    if evidence.oil:
        parts.append(_detail_section(
            t("opp.cause_detail.oil_title"), t("opp.cause_detail.oil_hint"),
            graph(figure=charts.cause_oil_figure(evidence))))
    if evidence.empty and evidence.published:
        parts.append(html.P(t("opp.cause_detail.no_evidence"), className="text-muted mb-0"))
    return html.Div(parts, className="opp-cause-detail")


# --- The unit's alerts of the week (cross with Monitoreo > Alertas) -------------------------------

UNIT_ALERTS_SERVICE = "monitoring-alerts"


def _alert_cell(row) -> list:
    """The signal that fired, with its component and system below (the alert's id on hover)."""
    signal = _text(row.get("signal_display")) or "—"
    where = " · ".join(p for p in (_text(row.get("component_display")), _text(row.get("system_display"))) if p)
    cell = [html.Div(signal, className="opp-alerts__signal")]
    if where:
        cell.append(html.Div(where, className="opp-causes__note"))
    return cell


def _source_chip(raw) -> html.Span:
    from dashboard.components.labels import light_tint, source_style

    label, color = source_style(raw)
    return html.Span(label, className="kpi-chip opp-alerts__source",
                     style={"background": light_tint(color, 0.85), "color": color, "borderColor": color})


def unit_alerts(client: Optional[str], week: Optional[op.Week], unit: Optional[str]) -> html.Div:
    """The unit's alerts of the week, one short row each (alert, date, source, probable cause) with an
    "Ir" button that opens it in Monitoreo > Alertas > Vista Detallada."""
    from config.client_services import is_service_enabled
    from dashboard.components.alerts_report import prepare_alert_rows
    from dashboard.services_registry import alert_detail_path, relative_path
    from src.data.operation_performance_alerts import unit_week_alerts

    if not unit or week is None:
        return html.P(t("opp.alerts.select_unit"), className="text-muted mb-0")
    if not is_service_enabled(client, UNIT_ALERTS_SERVICE):
        return html.P(t("opp.alerts.no_service"), className="text-muted mb-0")
    rows = prepare_alert_rows(unit_week_alerts(client, week.monday, week.sunday, unit))
    period = t("opp.alerts.period", start=week.monday.strftime("%d-%m"), end=week.sunday.strftime("%d-%m-%Y"))
    if rows.empty:
        return html.P([html.I(className="fas fa-circle-check me-2", **{"aria-hidden": "true"}),
                       t("opp.alerts.none", unit=unit, period=period)], className="mb-0 opp-causes__none")
    header = html.Tr([
        html.Th(t("opp.alerts.col.alert"), className="oil-col-left"),
        html.Th(t("opp.alerts.col.date"), className="oil-col-left"),
        html.Th(t("opp.alerts.col.source")),
        html.Th(t("opp.alerts.col.cause"), className="oil-col-left"),
        html.Th(html.Span(t("opp.alerts.col.go"), className="visually-hidden")),
    ])
    body = []
    for _, row in rows.iterrows():
        alert_id = _text(row.get("FusionID"))
        cause = _text(row.get("cause_display")) or "—"
        go = dcc.Link(
            [t("opp.alerts.go"), html.I(className="fas fa-arrow-right ms-1", **{"aria-hidden": "true"})],
            href=relative_path(alert_detail_path(alert_id)), className="btn btn-sm btn-outline-primary opp-alerts__go",
            title=t("opp.alerts.go_title", alert=alert_id),
        ) if alert_id else html.Span("—", className="oil-cell-empty")
        body.append(html.Tr([
            html.Th(_alert_cell(row), scope="row", className="oil-col-left", title=alert_id or None),
            html.Td(_text(row.get("date_display")) or "—", className="oil-col-left opp-alerts__date"),
            html.Td(_source_chip(row.get("Trigger_type")), className="oil-col-center"),
            html.Td(html.Div(cause, className="opp-alerts__cause", title=cause), className="oil-col-left"),
            html.Td(go, className="oil-col-center"),
        ]))
    table = html.Div(
        html.Table([html.Thead(header), html.Tbody(body)], className="oil-table opp-causes__table opp-alerts__table",
                   **{"aria-label": t("opp.panel.unit_alerts.title")}),
        className="opp-ftable__scroll",
    )
    summary = html.P(t("opp.alerts.count", n=len(rows), unit=unit, period=period), className="opp-hint mb-2")
    return html.Div([summary, table])

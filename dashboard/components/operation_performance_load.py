"""Operación y rendimiento > Carga, combustible y frenos: figures and tables (data and rules in
src/data/operation_performance_gps.py): the load of every trip against an editable target (10/10/20 rule), the
fuel each truck burns, and transmission slip and brakes against the fleet, day by day.
"""

from __future__ import annotations

from typing import Dict, Optional

import dash_bootstrap_components as dbc
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import html

from dashboard.components.oil_ui import kpi_tile
from dashboard.components.operation_performance_charts import _style, empty_figure, fmt
from dashboard.components.operation_performance_gps import cell, chip, legend_row, missing, pct, signed, table, week_label
from shared.severity import SEVERITY_TIERS
from src.data import operation_performance as op
from src.data import operation_performance_gps as gd
from src.i18n import t

LOAD_BUTTON, TREND_BUTTON = "opp-load-unit-btn", "opp-trend-unit-btn"      # pattern id types of the tables' units
RED, ORANGE, BLUE, LIGHT = "#c8553d", "#e09f3e", "#1f5f8b", "#a9c4d6"
BAND_COLOR = {"b1": LIGHT, "b2": BLUE, "b3": ORANGE, "b4": RED}


def _unit_button(kind: str, unit: str) -> html.Button:
    return html.Button(unit, id={"type": kind, "unit": unit}, n_clicks=0, type="button", className="oil-unit-btn",
                       title=t("opp.load.open_unit", unit=unit))


# ------------------------------------------------------------------------------------------------
# Load per trip
# ------------------------------------------------------------------------------------------------

def load_tiles(rule: Optional[dict]) -> dbc.Row:
    if rule is None:
        return dbc.Row()
    tiles = [
        (t("opp.load.kpi.mean"), f"{fmt(rule['media'], 0)} t", t("opp.load.kpi.mean_caption", pct=pct(rule["media_rel"])),
         "fa-weight-hanging", rule["falla_media"]),
        (t("opp.load.kpi.over110"), pct(rule["sobre110"], 1), t("opp.load.kpi.over110_caption"), "fa-arrow-trend-up", rule["falla_110"]),
        (t("opp.load.kpi.over120"), fmt(rule["sobre120"], 0), t("opp.load.kpi.over120_caption"), "fa-triangle-exclamation", rule["falla_120"]),
    ]
    return dbc.Row([dbc.Col(kpi_tile(label, value, icon=icon, caption=caption, tier="alto" if fails else "bajo"), xs=12, sm=4)
                    for label, value, caption, icon, fails in tiles], className="g-3 mb-3")


BIN_T = 5


def load_histogram(tonnes: pd.Series, target: Optional[float]) -> go.Figure:
    """Trips by tonnes (5 t bars) in the color of their band against the target, and the normal curve of the same
    mean and deviation. The axis starts at 60 % of the target: lighter trips go together in the first bar."""
    if tonnes.empty or not target or target <= 0:
        return empty_figure(t("opp.load.empty_hist"), height=320)
    low = int(0.6 * target // BIN_T) * BIN_T
    high = int(np.ceil(max(float(tonnes.max()), 1.25 * target) / BIN_T)) * BIN_T
    bins = max(1, (high - low) // BIN_T)
    index = np.clip(((tonnes.to_numpy() - low) // BIN_T).astype(int), 0, bins - 1)
    counts = np.bincount(index, minlength=bins)
    starts = low + BIN_T * np.arange(bins)
    keys = gd.classify(pd.Series((starts + BIN_T / 2) / target), gd.LOAD_BANDS)
    fig = go.Figure()
    for _low, _high, key in gd.LOAD_BANDS:
        mask = (keys == key).to_numpy()
        hover = [t("opp.load.hover_first", to=s + BIN_T, n=fmt(n, 0)) if s == low else t("opp.load.hover", start=s, to=s + BIN_T, n=fmt(n, 0))
                 for s, n in zip(starts[mask], counts[mask])]
        fig.add_trace(go.Bar(x=starts[mask] + BIN_T / 2, y=counts[mask], width=BIN_T * 0.92, name=t(f"opp.load.band.{key}"),
                             marker={"color": BAND_COLOR[key]}, text=hover, textposition="none", hoverinfo="text"))
    deviation = float(tonnes.std(ddof=1)) if len(tonnes) > 1 else 0.0
    if deviation > 0:
        x = np.linspace(low, high, 121)
        y = len(tonnes) * BIN_T * np.exp(-0.5 * ((x - float(tonnes.mean())) / deviation) ** 2) / (deviation * np.sqrt(2 * np.pi))
        fig.add_trace(go.Scatter(x=x, y=y, mode="lines", line={"color": "#1f2933", "width": 1.5}, name=t("opp.load.normal"), hoverinfo="skip"))
    _style(fig, height=330, x=t("opp.load.axis_x"), y=t("opp.load.axis_y"), xaxis={"range": [low, high]})
    for factor in (0.9, 1.0, 1.1, 1.2):
        fig.add_vline(x=factor * target, line={"color": "#1f2933", "width": 1.5 if factor == 1 else 1, "dash": "solid" if factor == 1 else "dot"},
                      annotation={"text": f"{round(100 * factor)} %", "font": {"size": 11}, "yanchor": "bottom", "xanchor": "center"})
    fig.update_layout(bargap=0, margin={"l": 56, "r": 16, "t": 72, "b": 44}, legend={"y": 1.09})
    return fig


def _bands_bar(bands: Dict[str, float]) -> html.Div:
    return html.Div([html.Span(style={"width": f"{100 * share:.1f}%", "background": BAND_COLOR[key]},
                               title=f"{t(f'opp.load.band.{key}')}: {pct(share, 1)}") for key, share in bands.items()],
                    className="opp-load__bands")


def _failures(rule: dict) -> str:
    parts = [t("opp.load.fails.mean") if rule["falla_media"] else None, t("opp.load.fails.over110") if rule["falla_110"] else None,
             t("opp.load.fails.over120", n=rule["sobre120"]) if rule["falla_120"] else None]
    return " · ".join(p for p in parts if p)


def load_table(rules: Dict[str, dict], fuel: pd.DataFrame, selected: Optional[str]) -> html.Div:
    """One row per truck against the 10/10/20 rule; a flag marks the weeks its scale was discarded."""
    doubtful = {} if fuel.empty else dict(zip(fuel["unidad"], fuel["semanas_pesaje_dudoso"].fillna("")))
    rows = []
    for unit, rule in rules.items():
        weeks = str(doubtful.get(unit) or "")
        flag = html.Span(" ⚑", title=t("opp.load.doubtful", weeks=", ".join(week_label(w) for w in weeks.split(","))), className="opp-gps__help") if weeks else None
        verdict = (chip(t("opp.load.ok"), SEVERITY_TIERS["bajo"]) if rule["cumple"]
                   else chip(t("opp.load.not_ok"), SEVERITY_TIERS["alto"], _failures(rule)))
        rows.append(html.Tr([
            html.Th([_unit_button(LOAD_BUTTON, unit), flag], scope="row", className="oil-col-left"),
            cell(fmt(rule["viajes"], 0)), cell(f"{fmt(rule['media'], 0)} t ({pct(rule['media_rel'])})"),
            cell(_bands_bar(rule["bandas"]), "center"), cell(pct(rule["sobre110"], 1)), cell(fmt(rule["sobre120"], 0)),
            cell(verdict, "center"),
        ], className="is-selected" if unit == selected else None))
    return table([(t("opp.gps.col.unit"), "left"), (t("opp.load.col.trips"), "right"), (t("opp.load.col.mean"), "right"),
                  (t("opp.load.col.bands"), "center"), ("> 110 %", "right"), ("> 120 %", "right"), ("10/10/20", "center")], rows,
                 label=t("opp.panel.load.title"), max_height=430)


# ------------------------------------------------------------------------------------------------
# Fuel
# ------------------------------------------------------------------------------------------------

FUEL_DECIMALS = {"l_h": 0, "l_km": 2, "l_ciclo": 0, "l_t": 3}
# (bar, cell background, cell text) of each class: from well under the median of the model to well over it.
FUEL_COLOR = {"low2": ("#1f5f8b", "#c5dcea", "#123a56"), "low1": ("#8fb8d0", "#e6f0f6", "#1f4e6e"), "mid": ("#cbd2d9", "#f4f5f7", "#334155"),
              "high1": ("#f0c566", "#fdf0cd", "#6b4a00"), "high2": ("#e07b39", "#f9cfae", "#7a3300"), "high3": ("#b3261e", "#e79a90", "#5c0f0a")}
FUEL_TOP = 3
FUEL_HEIGHT = 560


def _relative(ratio) -> str:
    return f"{signed(100 * (ratio - 1), 0)} %"


def _fuel_value(row, figure: str) -> str:
    return f"{fmt(row['valor'], FUEL_DECIMALS[figure])} {t(f'opp.fuel.col.{figure}')}"


def fuel_leaders(ranking: pd.DataFrame, figure: str) -> html.Div:
    """The trucks that burn the most, each in its color, and how many are 5 % or more over their model."""
    known = ranking.dropna(subset=["ratio"]) if not ranking.empty else ranking
    if known.empty:
        return html.Div()
    over = known[known["clase"].isin(gd.HIGH_FUEL)]
    cards = []
    for place, (_, r) in enumerate(known[known["ratio"].round(2) > 1].head(FUEL_TOP).iterrows(), start=1):
        bar, background, ink = FUEL_COLOR[r["clase"]]
        extra = None if missing(r["litros_extra"]) else html.Div(
            t(f"opp.fuel.extra.{figure}", litres=fmt(r["litros_extra"], 0)), className="opp-fuel__extra")
        cards.append(html.Div([
            html.Div([html.Span(f"#{place}", className="opp-fuel__place"),
                      html.Span(r["unidad"], className="opp-fuel__unit"), html.Span(r["modelo"], className="opp-fuel__model")]),
            html.Div(_relative(r["ratio"]), className="opp-fuel__rel"),
            html.Div(t("opp.fuel.leader", value=_fuel_value(r, figure), median=fmt(r["valor"] / r["ratio"], FUEL_DECIMALS[figure])), className="opp-fuel__value"), extra,
        ], className="opp-fuel__leader", style={"background": background, "borderColor": bar, "color": ink}))
    cards.append(html.Div([
        html.Div(t("opp.fuel.over_title"), className="opp-stat__label"),
        html.Div(t("opp.fuel.over_count", n=len(over), total=len(known)), className="opp-fuel__rel"),
        html.Div(", ".join(over["unidad"]) or t("opp.fuel.over_none"), className="opp-fuel__value"),
    ], className="opp-fuel__leader opp-fuel__leader--count"))
    return html.Div(cards, className="opp-fuel__leaders")


def fuel_figure_height(trucks: int) -> int:
    return max(300, 24 * trucks + 70)


def fuel_figure(ranking: pd.DataFrame, figure: str) -> go.Figure:
    """One bar per truck from the median of its model (the 0 line): to the right it burns more. Worst on top."""
    known = ranking.dropna(subset=["ratio"]) if not ranking.empty else ranking
    if known.empty:
        return empty_figure(t("opp.fuel.empty"))
    known = known.assign(pct=100 * (known["ratio"] - 1))
    # A bar per truck in one trace: the order of the axis is the ranking's, whatever the colors.
    hover = [t("opp.fuel.hover", unit=r["unidad"], model=r["modelo"], value=_fuel_value(r, figure), diff=_relative(r["ratio"]))
             for _, r in known.iterrows()]
    fig = go.Figure(go.Bar(
        x=known["pct"], y=known["unidad"], orientation="h", marker={"color": [FUEL_COLOR[c][0] for c in known["clase"]]},
        text=[f"<b>{_relative(r)}</b>" if c in gd.HIGH_FUEL else _relative(r) for r, c in zip(known["ratio"], known["clase"])],
        textposition="outside", cliponaxis=False, hovertext=hover, hoverinfo="text"))
    span = max(3.0, float(known["pct"].abs().max())) * 1.25
    low = min(-0.35 * span, float(known["pct"].min()) - 0.22 * span)
    _style(fig, height=fuel_figure_height(len(known)), x=t("opp.fuel.axis", figure=t(f"opp.fuel.col.{figure}")), legend=False,
           xaxis={"range": [low, span], "ticksuffix": " %", "zeroline": True, "zerolinecolor": "#1f2933", "zerolinewidth": 1.5},
           yaxis={"type": "category", "categoryorder": "array", "categoryarray": known["unidad"].tolist()[::-1], "showgrid": False,
                  "ticksuffix": " "})
    fig.update_layout(bargap=0.22, margin={"l": 64, "r": 16, "t": 8, "b": 48})
    return fig


def fuel_legend() -> html.Div:
    return legend_row([(FUEL_COLOR[key][0], t(f"opp.fuel.class.{key}")) for _low, _high, key in reversed(gd.FUEL_CLASSES)])


def _fuel_cell(row, figure: str, chosen: bool) -> html.Td:
    """The figure and how far it is from the median of its model, on the color of that distance."""
    value, ratio = row.get(figure), row.get(f"{figure}_rel")
    if missing(value):
        return cell("—")
    key = gd.fuel_class(ratio)
    text = fmt(value, FUEL_DECIMALS[figure])
    if key is None:
        return cell(text)
    bar, background, ink = FUEL_COLOR[key]
    style = {"background": background, "color": ink, "fontWeight": 700 if key in gd.HIGH_FUEL else 400}
    if chosen:
        style["boxShadow"] = f"inset 4px 0 0 {bar}"
    return cell([text, " ", html.Small(_relative(ratio))], style=style)


def fuel_table(ranking: pd.DataFrame, figure: str) -> html.Div:
    """Every truck in the order of the ranking, each figure on the color of its distance from the model."""
    figures = gd.fuel_figures(ranking)
    rows = []
    for place, (_, r) in enumerate(ranking.iterrows(), start=1):
        out = "" if missing(r["dias_excluidos"]) or r["dias_excluidos"] <= 5 else " " + t("opp.fuel.days_out", n=fmt(r["dias_excluidos"], 0))
        key = r["clase"]
        badge = {"background": FUEL_COLOR[key][0], "color": FUEL_COLOR["mid"][2] if key in ("mid", "low1", "high1") else "#ffffff"} if key else None
        rows.append(html.Tr([
            cell(html.Span(place, className="opp-fuel__badge", style=badge), "center"),
            html.Th(r["unidad"], scope="row", className="oil-col-left"), cell(r["modelo"], "left"),
            *[_fuel_cell(r, f, f == figure) for f in figures],
            cell(f"{fmt(r['dias_operativos'], 0)}{out}"), cell(fmt(r["ciclos"], 0)), cell(pct(r["cobertura_combustible"]))]))
    return table([("#", "center"), (t("opp.gps.col.unit"), "left"), (t("opp.fuel.col.model"), "left"),
                  *[(t(f"opp.fuel.col.{f}") + (" ▼" if f == figure else ""), "right") for f in figures],
                  (t("opp.fuel.col.days"), "right"), (t("opp.fuel.col.cycles"), "right"), (t("opp.fuel.col.coverage"), "right")],
                 rows, label=t("opp.panel.fuel.title"), max_height=FUEL_HEIGHT)


# ------------------------------------------------------------------------------------------------
# Slip and brakes, day by day
# ------------------------------------------------------------------------------------------------

DEVIATION_COLOR = {"r1": LIGHT, "r2": "#e4e7eb", "r3": ORANGE, "r4": RED, "d1": LIGHT, "d2": "#e4e7eb", "d3": ORANGE, "d4": RED,
                   "a1": "#e4e7eb", "a2": "#f2d8a7", "a3": ORANGE, "a4": RED}


def signal_value(signal: str, value) -> str:
    if missing(value):
        return "—"
    return fmt(value, 2) if signal in gd.SLIP else f"{fmt(value, 0 if signal == 'freno_p95' else 1)} °C"


def _day(value) -> str:
    return pd.Timestamp(value).strftime("%d-%m")


def trends_figure(days: pd.DataFrame, signal: str, selected: Optional[str] = None) -> go.Figure:
    """One cell per truck and day, colored by how far it is from the fleet that day; a flagged day has a border and
    a ▲ marks the signal at its ceiling. A day with few sections is faded."""
    if days.empty:
        return empty_figure(t("opp.trend.empty"))
    units, dates = op.sort_units(days["unidad"].unique())[::-1], sorted(days["dia"].unique())
    x = {d: i for i, d in enumerate(dates)}
    y = {u: i for i, u in enumerate(units)}
    keys = [k for _l, _h, k in gd.DEVIATION_CLASSES[signal]]
    colors = [DEVIATION_COLOR[k] for k in keys]
    scale = [[(i + side) / len(colors), color] for i, color in enumerate(colors) for side in (0, 1)]
    fig = go.Figure()
    enough = days["tramos"] >= gd.MIN_DAY_SECTIONS
    for part, opacity in ((days[~enough], 0.35), (days[enough], 1.0)):
        if part.empty:
            continue
        z = np.full((len(units), len(dates)), np.nan)
        text = np.full(z.shape, "", dtype=object)
        for r in part.itertuples():
            i, j = y[r.unidad], x[r.dia]
            z[i, j] = keys.index(r.clase) if r.clase else np.nan
            marks = (" · " + t("opp.trend.flagged") if r.alto else "") + (" · " + t("opp.trend.at_top") if r.tope else "")
            text[i, j] = t("opp.trend.hover", unit=r.unidad, day=_day(r.dia), value=signal_value(signal, r.valor),
                           fleet=signal_value(signal, r.referencia), n=fmt(r.tramos, 0)) + marks
        fig.add_trace(go.Heatmap(z=z, x=list(range(len(dates))), y=list(range(len(units))), text=text, hoverinfo="text", opacity=opacity,
                                 colorscale=scale, zmin=-0.5, zmax=len(colors) - 0.5, showscale=False, xgap=1, ygap=2))
    flagged = days[days["alto"].astype(bool)]
    fig.add_trace(go.Scatter(x=flagged["dia"].map(x), y=flagged["unidad"].map(y), mode="markers", hoverinfo="skip",
                             marker={"symbol": "square-open", "size": 15, "color": "#1f2933", "line": {"width": 2}}))
    top = days[days["tope"].astype(bool)]
    fig.add_trace(go.Scatter(x=top["dia"].map(x), y=top["unidad"].map(y), mode="text", text=["▲"] * len(top), hoverinfo="skip",
                             textfont={"color": "#ffffff", "size": 10}))
    ticks = list(range(0, len(dates), 7))
    labels = [f"<b>{u}</b>" if u == selected else u for u in units]
    _style(fig, height=80 + 26 * len(units), legend=False,
           xaxis={"tickvals": ticks, "ticktext": [_day(dates[i]) for i in ticks], "showgrid": False, "side": "top", "zeroline": False},
           yaxis={"tickvals": list(range(len(units))), "ticktext": labels, "showgrid": False, "zeroline": False})
    fig.update_layout(margin={"l": 44, "r": 12, "t": 32, "b": 8})
    return fig


def trends_legend(signal: str) -> html.Div:
    items = [(DEVIATION_COLOR[k], t(f"opp.trend.class.{k}")) for _l, _h, k in gd.DEVIATION_CLASSES[signal]]
    notes = [t("opp.trend.legend.flagged"), *([t("opp.trend.legend.top")] if signal in gd.SLIP else []),
             t("opp.trend.legend.few", n=gd.MIN_DAY_SECTIONS)]
    return html.Div([legend_row(items), html.P(" · ".join(notes), className="opp-hint mb-0")])


def trends_table(summary: pd.DataFrame, signal: str, selected: Optional[str]) -> html.Div:
    slip = signal in gd.SLIP
    rows = []
    for r in summary.itertuples():
        days = html.Strong(fmt(r.dias_alto, 0), style={"color": SEVERITY_TIERS["alto"]["text"]}) if r.dias_alto else "0"
        rows.append(html.Tr([
            html.Th(_unit_button(TREND_BUTTON, r.unidad), scope="row", className="oil-col-left"), cell(fmt(r.dias, 0)), cell(days),
            *([cell(html.Strong(fmt(r.dias_tope, 0)) if r.dias_tope else "0")] if slip else []),
            cell(signal_value(signal, r.valor)), cell(signal_value(signal, r.referencia)),
        ], className="is-selected" if r.unidad == selected else None))
    return table([(t("opp.gps.col.unit"), "left"), (t("opp.trend.col.days"), "right"), (t("opp.trend.col.flagged"), "right"),
                  *([(t("opp.trend.col.top"), "right")] if slip else []), (t("opp.trend.col.median"), "right"),
                  (t("opp.trend.col.fleet"), "right")], rows, label=t("opp.panel.slip.title"), max_height=430)


def trend_series(days: pd.DataFrame, signal: str, unit: Optional[str]) -> go.Figure:
    """The selected truck's days against the fleet of the same day; flagged days in red."""
    mine = days[days["unidad"] == unit] if not days.empty else days
    if mine.empty:
        return empty_figure(t("opp.trend.choose"), height=230)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=mine["dia"], y=mine["referencia"], mode="lines", name=t("opp.trend.series_fleet"),
                             line={"color": "#6b7785", "width": 1.5, "dash": "dash"}, hovertemplate="%{x|%d-%m}: %{y:.2f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=mine["dia"], y=mine["valor"], mode="lines+markers", name=unit, line={"color": BLUE, "width": 2},
                             marker={"size": 4}, hovertemplate="%{x|%d-%m}: %{y:.2f}<extra></extra>"))
    marked = mine[mine["alto"].astype(bool) | mine["tope"].astype(bool)]
    if not marked.empty:
        fig.add_trace(go.Scatter(x=marked["dia"], y=marked["valor"], mode="markers", name=t("opp.trend.flagged"), hoverinfo="skip",
                                 marker={"color": RED, "size": 9, "symbol": ["triangle-up" if v else "circle" for v in marked["tope"]]}))
    _style(fig, height=250, y="" if signal in gd.SLIP else "°C", xaxis={"tickformat": "%d-%m"})
    return fig

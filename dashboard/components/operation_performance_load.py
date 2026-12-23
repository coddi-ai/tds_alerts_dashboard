"""Operación y rendimiento > Carga, combustible y frenos: figures and tables (data and rules in
src/data/operation_performance_gps.py): the load of every trip against an editable target (10/10/20 rule), the
fuel each truck burns, and transmission slip and brakes against the fleet, day by day.
"""

from __future__ import annotations

from typing import Dict, Optional, Sequence

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import html

from dashboard.components.operation_performance_charts import _style, empty_figure, fmt
from dashboard.components.operation_performance_gps import FUEL_COLOR, HOVER, ORANGE_RGB, cell, chip, highlight, highlights, legend_row, missing, pct, shade, signed, table, week_label
from shared.severity import SEVERITY_TIERS
from src.data import operation_performance as op
from src.data import operation_performance_gps as gd
from src.i18n import t

LOAD_BUTTON, TREND_BUTTON = "opp-load-unit-btn", "opp-trend-unit-btn"      # pattern id types of the tables' units
RED, ORANGE, BLUE, LIGHT = "#c8553d", "#e09f3e", "#1f5f8b", "#a9c4d6"
RED_RGB = "179,38,30"
BAND_COLOR = {"b1": LIGHT, "b2": BLUE, "b3": ORANGE, "b4": RED}


def _unit_button(kind: str, unit: str) -> html.Button:
    return html.Button(unit, id={"type": kind, "unit": unit}, n_clicks=0, type="button", className="oil-unit-btn",
                       title=t("opp.load.open_unit", unit=unit))


# ------------------------------------------------------------------------------------------------
# Load per trip
# ------------------------------------------------------------------------------------------------

def load_tiles(rule: Optional[dict], rules: Optional[Dict[str, dict]] = None) -> html.Div:
    """The three limits of the rule, green when met; and how many trucks meet it, with the one that overloads the most."""
    if rule is None:
        return html.Div()
    tiles = [
        highlight("high1" if rule["falla_media"] else "ok", t("opp.load.kpi.mean"), None, f"{fmt(rule['media'], 0)} t",
                  t("opp.load.kpi.mean_caption", pct=pct(rule["media_rel"]))),
        highlight("high2" if rule["falla_110"] else "ok", t("opp.load.kpi.over110"), None, pct(rule["sobre110"], 1), t("opp.load.kpi.over110_caption")),
        highlight("high3" if rule["falla_120"] else "ok", t("opp.load.kpi.over120"), None, fmt(rule["sobre120"], 0), t("opp.load.kpi.over120_caption")),
    ]
    if rules and len(rules) > 1:
        meet = sum(r["cumple"] for r in rules.values())
        worst = max(rules, key=lambda u: rules[u]["sobre110"])
        tiles.append(highlight("ok" if meet == len(rules) else "mid", t("opp.load.kpi.meet"), None, t("opp.load.kpi.meet_value", n=meet, total=len(rules)),
                               t("opp.load.kpi.meet_caption", unit=worst, pct=pct(rules[worst]["sobre110"], 1))))
    return highlights(tiles)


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
    fig.update_layout(bargap=0, hoverlabel=HOVER, margin={"l": 56, "r": 16, "t": 72, "b": 44}, legend={"y": 1.09})
    return fig


def _bands_bar(bands: Dict[str, float]) -> html.Div:
    return html.Div([html.Span(style={"width": f"{100 * share:.1f}%", "background": BAND_COLOR[key]},
                               title=f"{t(f'opp.load.band.{key}')}: {pct(share, 1)}") for key, share in bands.items()],
                    className="opp-load__bands")


def _failures(rule: dict) -> str:
    parts = [t("opp.load.fails.mean") if rule["falla_media"] else None, t("opp.load.fails.over110") if rule["falla_110"] else None,
             t("opp.load.fails.over120", n=rule["sobre120"]) if rule["falla_120"] else None]
    return " · ".join(p for p in parts if p)


def _limit_cell(text: str, fails: bool, tone: str) -> html.Td:
    _bar, background, ink = FUEL_COLOR[tone]
    return cell(text, style={"background": background, "color": ink} if fails else None)


def load_table(rules: Dict[str, dict], fuel: pd.DataFrame, selected: Optional[str]) -> html.Div:
    """One row per truck against the 10/10/20 rule, the one with the most trips over 110 % first; a flag marks the
    weeks its scale was discarded."""
    doubtful = {} if fuel.empty else dict(zip(fuel["unidad"], fuel["semanas_pesaje_dudoso"].fillna("")))
    rows = []
    most120 = max([r["sobre120"] for r in rules.values()] or [0]) or 1
    for unit, rule in sorted(rules.items(), key=lambda item: (-item[1]["sobre110"], -item[1]["sobre120"])):
        weeks = str(doubtful.get(unit) or "")
        flag = html.Span(" ⚑", title=t("opp.load.doubtful", weeks=", ".join(week_label(w) for w in weeks.split(","))), className="opp-gps__help") if weeks else None
        verdict = (chip(t("opp.load.ok"), SEVERITY_TIERS["bajo"]) if rule["cumple"]
                   else chip(t("opp.load.not_ok"), SEVERITY_TIERS["alto"], _failures(rule)))
        rows.append(html.Tr([
            html.Th([_unit_button(LOAD_BUTTON, unit), flag], scope="row", className="oil-col-left"),
            cell(fmt(rule["viajes"], 0)), _limit_cell(f"{fmt(rule['media'], 0)} t ({pct(rule['media_rel'])})", rule["falla_media"], "high1"),
            cell(_bands_bar(rule["bandas"]), "center"),
            cell(pct(rule["sobre110"], 1), style=shade(ORANGE_RGB, 1.6 * rule["sobre110"]) if rule["falla_110"] else None),
            cell(fmt(rule["sobre120"], 0), style=shade(RED_RGB, rule["sobre120"] / most120) if rule["falla_120"] else None),
            cell(verdict, "center"),
        ], className="is-selected" if unit == selected else None))
    return table([(t("opp.gps.col.unit"), "left"), (t("opp.load.col.trips"), "right"), (t("opp.load.col.mean"), "right"),
                  (t("opp.load.col.bands"), "center"), ("> 110 %", "right"), ("> 120 %", "right"), ("10/10/20", "center")], rows,
                 label=t("opp.panel.load.title"), max_height=430)


# ------------------------------------------------------------------------------------------------
# Fuel
# ------------------------------------------------------------------------------------------------

FUEL_DECIMALS = {"l_h": 0, "l_km": 2, "l_ciclo": 0, "l_t": 3}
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
    fig.update_layout(bargap=0.22, hoverlabel=HOVER, margin={"l": 64, "r": 16, "t": 8, "b": 48})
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

OVER, OVER_LIGHT, UNDER, USUAL = "#ee9a3a", "#f8dfae", "#a9cde0", "#e6e9ed"
FLAG = "#b3261e"
DEVIATION_COLOR = {"r1": UNDER, "r2": USUAL, "r3": OVER, "r4": FLAG, "d1": UNDER, "d2": USUAL, "d3": OVER, "d4": FLAG,
                   "a1": USUAL, "a2": OVER_LIGHT, "a3": OVER, "a4": FLAG}
# (accent, background, text) of a truck's or a signal's state.
STATE_TONE = {gd.FLAGGED: FUEL_COLOR["high3"], gd.ISOLATED: FUEL_COLOR["high2"], gd.ABOVE: FUEL_COLOR["high1"], gd.NORMAL: FUEL_COLOR["mid"]}
SIGNAL_BUTTON = "opp-trend-signal-btn"
SIGNAL_ICON = {"slip_trn": "fa-gears", "slip_lockup": "fa-lock", "freno_p95": "fa-temperature-high", "freno_asimetria": "fa-scale-unbalanced"}


def signal_value(signal: str, value) -> str:
    if missing(value):
        return "—"
    return fmt(value, 2) if signal in gd.SLIP else f"{fmt(value, 0 if signal == 'freno_p95' else 1)} °C"


def deviation_value(signal: str, deviation) -> str:
    """How far from the fleet: "3,21 veces", "+5 °C"; between left and right, the °C themselves."""
    if missing(deviation):
        return "—"
    if signal in gd.SLIP:
        return t("opp.trend.times", n=fmt(deviation, 2))
    return f"{signed(deviation, 0)} °C" if signal == "freno_p95" else f"{fmt(deviation, 1)} °C"


def _day(value) -> str:
    return pd.Timestamp(value).strftime("%d-%m")


def signal_cards(overview: Dict[str, pd.DataFrame], selected: str) -> html.Div:
    """One card per signal, in the color of its state: how many trucks have flagged days and which one is the
    furthest from the fleet. A click opens the signal below."""
    cards = []
    for signal, summary in overview.items():
        first, flagged, above = summary.iloc[0], summary[summary["dias_alto"] > 0], summary[summary["estado"] == gd.ABOVE]
        if len(flagged):
            state, headline = first["estado"], t(f"opp.trend.card.{first['estado']}", n=len(flagged), total=len(summary))
            detail = t("opp.trend.card.flagged_days", unit=first["unidad"], n=int(first["dias_alto"]), days=int(first["dias"]))
        elif len(above):
            state, headline = gd.ABOVE, t("opp.trend.card.above", n=len(above), total=len(summary))
            detail = t("opp.trend.card.above_units", units=", ".join(above["unidad"]))
        else:
            top = summary.sort_values("desvio", ascending=False).iloc[0]
            state, headline = gd.NORMAL, t("opp.trend.card.normal")
            detail = t("opp.trend.card.highest", unit=top["unidad"], value=deviation_value(signal, top["desvio"]))
        accent, background, ink = STATE_TONE[state]
        cards.append(html.Button([
            html.Div([html.I(className=f"fas {SIGNAL_ICON[signal]} me-2", **{"aria-hidden": "true"}), t(f"opp.trend.short.{signal}")],
                     className="opp-trend__name"),
            html.Div(headline, className="opp-trend__headline"), html.Div(detail, className="opp-trend__detail"),
        ], id={"type": SIGNAL_BUTTON, "signal": signal}, n_clicks=0, type="button", title=t(f"opp.trend.signal.{signal}"),
            className="opp-trend__card" + (" is-selected" if signal == selected else ""),
            style={"background": background, "borderLeftColor": accent, "color": ink}, **{"aria-pressed": str(signal == selected).lower()}))
    return html.Div(cards, className="opp-trend__cards")


def trends_figure(days: pd.DataFrame, signal: str, units: Sequence[str] = (), selected: Optional[str] = None) -> go.Figure:
    """One cell per truck (in the order of the table) and day, colored by how far it is from the fleet that day; red
    is a flagged day and ▲ marks the signal at its ceiling. A day with few sections is faded."""
    if days.empty:
        return empty_figure(t("opp.trend.empty"))
    units = list(units or op.sort_units(days["unidad"].unique()))[::-1]
    dates = [d.strftime("%Y-%m-%d") for d in pd.date_range(days["dia"].min(), days["dia"].max())]
    x = {d: i for i, d in enumerate(dates)}
    y = {u: i for i, u in enumerate(units)}
    keys = [k for _l, _h, k in gd.DEVIATION_CLASSES[signal]]
    colors = [DEVIATION_COLOR[k] for k in keys]
    scale = [[(i + side) / len(colors), color] for i, color in enumerate(colors) for side in (0, 1)]
    fig = go.Figure()
    enough = days["tramos"] >= gd.MIN_DAY_SECTIONS
    for part, opacity in ((days[~enough], 0.3), (days[enough], 1.0)):
        if part.empty:
            continue
        z = np.full((len(units), len(dates)), np.nan)
        text = np.full(z.shape, "", dtype=object)
        for r in part.itertuples():
            i, j = y[r.unidad], x[str(r.dia)[:10]]
            z[i, j] = keys.index(r.clase) if r.clase else np.nan
            marks = (" · " + t("opp.trend.flagged") if r.alto else "") + (" · " + t("opp.trend.at_top") if r.tope else "")
            text[i, j] = t("opp.trend.hover", unit=r.unidad, day=_day(r.dia), value=signal_value(signal, r.valor),
                           fleet=signal_value(signal, r.referencia), n=fmt(r.tramos, 0)) + marks
        fig.add_trace(go.Heatmap(z=z, x=list(range(len(dates))), y=list(range(len(units))), text=text, hoverinfo="text", opacity=opacity,
                                 colorscale=scale, zmin=-0.5, zmax=len(colors) - 0.5, showscale=False, xgap=2, ygap=4))
    top = days[days["tope"].astype(bool)]
    fig.add_trace(go.Scatter(x=top["dia"].astype(str).str[:10].map(x), y=top["unidad"].map(y), mode="text", text=["▲"] * len(top),
                             hoverinfo="skip", textfont={"color": "#ffffff", "size": 10}))
    mondays = [i for i, d in enumerate(dates) if pd.Timestamp(d).weekday() == 0]
    labels = [f"<b>{u}</b>" if u == selected else u for u in units]
    _style(fig, height=trends_height(len(units)), legend=False,
           xaxis={"tickvals": mondays, "ticktext": [_day(dates[i]) for i in mondays], "showgrid": False, "side": "top", "zeroline": False,
                  "range": [-0.5, len(dates) - 0.5]},
           yaxis={"tickvals": list(range(len(units))), "ticktext": labels, "showgrid": False, "zeroline": False, "ticksuffix": " ",
                  "range": [-0.5, len(units) - 0.5]})
    for i in mondays[1:]:
        fig.add_vline(x=i - 0.5, line={"color": "#94a3b8", "width": 1})
    if selected in y:
        fig.add_shape(type="rect", x0=-0.5, x1=len(dates) - 0.5, y0=y[selected] - 0.5, y1=y[selected] + 0.5, line={"color": BLUE, "width": 2})
    fig.update_layout(hoverlabel=HOVER, margin={"l": 48, "r": 8, "t": TREND_ROW, "b": 6})
    return fig


TREND_ROW = 37          # px of a row of the map and of its table (operation_performance.css): side by side, they line up


def trends_height(trucks: int) -> int:
    return TREND_ROW * (trucks + 1) + 6


def trends_legend(signal: str) -> html.Div:
    classes = gd.DEVIATION_CLASSES[signal]
    items = [(DEVIATION_COLOR[k], t(f"opp.trend.class.{k}")) for _l, _h, k in classes]
    items[-1] = (items[-1][0], f"{items[-1][1]} ({t('opp.trend.flagged').lower()})")
    notes = [*([t("opp.trend.legend.top")] if signal in gd.SLIP else []), t("opp.trend.legend.few", n=gd.MIN_DAY_SECTIONS), t("opp.trend.legend.blank")]
    return html.Div([legend_row(items), html.P(" · ".join(notes), className="opp-hint mb-0")])


def _tone_cell(content, tone: tuple, strong: bool = False) -> html.Td:
    return cell(content, style={"background": tone[1], "color": tone[2], "fontWeight": 700 if strong else 400})


def trends_table(summary: pd.DataFrame, signal: str, selected: Optional[str]) -> html.Div:
    """Every truck, the furthest from the fleet first: its state, its flagged days and its median deviation in color."""
    slip = signal in gd.SLIP
    tone_of = {key: FUEL_COLOR[c] for (_l, _h, key), c in zip(gd.DEVIATION_CLASSES[signal],
               ("mid", "high1", "high2", "high3") if signal == "freno_asimetria" else ("low1", "mid", "high1", "high3"))}
    rows = []
    for r in summary.itertuples():
        accent, background, ink = STATE_TONE[r.estado]
        state = chip(t(f"opp.trend.state.{r.estado}"), {"bg": background, "text": ink, "border": accent}, t(f"opp.trend.state.{r.estado}.help"))
        flagged = f"{fmt(r.dias_alto, 0)} / {fmt(r.dias, 0)}"
        rows.append(html.Tr([
            html.Th(_unit_button(TREND_BUTTON, r.unidad), scope="row", className="oil-col-left"), cell(state, "center"),
            _tone_cell(flagged, STATE_TONE[r.estado], True) if r.dias_alto else cell(flagged),
            *([cell(html.Strong(fmt(r.dias_tope, 0)) if r.dias_tope else "0")] if slip else []),
            cell(signal_value(signal, r.valor)), cell(signal_value(signal, r.referencia)),
            _tone_cell(deviation_value(signal, r.desvio), tone_of.get(r.clase, FUEL_COLOR["mid"]), r.estado != gd.NORMAL),
        ], className="is-selected" if r.unidad == selected else None))
    return table([(t("opp.gps.col.unit"), "left"), (t("opp.trend.col.state"), "center"), (t("opp.trend.col.flagged"), "right"),
                  *([(t("opp.trend.col.top"), "right", t("opp.trend.legend.top"))] if slip else []), (t("opp.trend.col.median"), "right"),
                  (t("opp.trend.col.fleet"), "right"), (t(f"opp.trend.col.deviation.{'side' if signal == 'freno_asimetria' else 'fleet'}"), "right")],
                 rows, label=t("opp.panel.slip.title"), max_height=460)


def trend_reading(summary: pd.DataFrame, signal: str, unit: Optional[str]) -> html.Div:
    """The selected truck in a sentence, on the color of its state."""
    row = summary[summary["unidad"] == unit] if not summary.empty else summary
    if row.empty:
        return html.Div()
    r = row.iloc[0]
    accent, background, ink = STATE_TONE[r["estado"]]
    text = [t(f"opp.trend.reading.{r['estado']}", n=int(r["dias_alto"] or r["dias_sobre"]), days=int(r["dias"])),
            t("opp.trend.reading.median", value=signal_value(signal, r["valor"]), fleet=signal_value(signal, r["referencia"]))]
    if r["dias_tope"]:
        text.append(t("opp.trend.reading.top", n=int(r["dias_tope"])))
    return html.Div([html.Strong(t("opp.trend.reading.unit", unit=unit), className="me-2"), " ".join(text)], className="opp-trend__reading",
                    style={"background": background, "borderLeftColor": accent, "color": ink})


def trend_series_legend(days: pd.DataFrame, signal: str, unit: Optional[str]) -> Optional[html.Div]:
    """The legend of `trend_series`, outside the figure: inside it, it covered the truck's line in a wide window."""
    mine = days[days["unidad"] == unit] if not days.empty else days
    if mine.empty:
        return None
    enough = mine["tramos"] >= gd.MIN_DAY_SECTIONS
    marked = mine[enough & mine["alto"].astype(bool)]
    items = [("━●━", BLUE, t("opp.trend.reading.unit", unit=unit))]
    if not marked.empty:
        items.append(("▲" if marked["tope"].any() else "●", FLAG, t("opp.trend.flagged")))
    items += [("┅┅", FLAG, t("opp.trend.series_limit")), ("╌╌", "#6b7785", t("opp.trend.series_fleet")),
              ("■", "#d9dee5", t("opp.trend.series_range"))]
    if not enough.all():
        items.append(("○", "#64748b", t("opp.trend.series_few", n=gd.MIN_DAY_SECTIONS)))
    return html.Div([html.Span([html.Span(mark, className="opp-trend__mark", style={"color": color}, **{"aria-hidden": "true"}), text])
                     for mark, color, text in items], className="opp-gps__legend mt-3")


def trend_series(days: pd.DataFrame, signal: str, unit: Optional[str]) -> go.Figure:
    """The selected truck's days over the fleet's usual range (band) and the limit from which a day is flagged. A day
    with few sections is a hollow point, out of the line: that day the fleet's figure is not reliable either."""
    mine = days[days["unidad"] == unit] if not days.empty else days
    if mine.empty:
        return empty_figure(t("opp.trend.choose"), height=280)
    enough = mine[mine["tramos"] >= gd.MIN_DAY_SECTIONS]
    few = mine[mine["tramos"] < gd.MIN_DAY_SECTIONS]
    limits = gd.trend_limits(enough, signal)
    value = ".2f" if signal in gd.SLIP else ".1f"
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=enough["dia"], y=limits["bajo"], mode="lines", line={"width": 0}, hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=enough["dia"], y=limits["alto_normal"], mode="lines", line={"width": 0}, fill="tonexty", fillcolor="rgba(148,163,184,0.28)",
                             hoverinfo="skip", name=t("opp.trend.series_range")))
    fig.add_trace(go.Scatter(x=enough["dia"], y=enough["referencia"], mode="lines", name=t("opp.trend.series_fleet"),
                             line={"color": "#6b7785", "width": 1.5, "dash": "dash"}, hovertemplate=f"%{{x|%d-%m}}: %{{y:{value}}}<extra></extra>"))
    fig.add_trace(go.Scatter(x=enough["dia"], y=limits["limite"], mode="lines", name=t("opp.trend.series_limit"),
                             line={"color": FLAG, "width": 1.5, "dash": "dot"}, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=enough["dia"], y=enough["valor"], mode="lines+markers", name=t("opp.trend.reading.unit", unit=unit),
                             line={"color": BLUE, "width": 2.5}, marker={"size": 6},
                             hovertemplate=f"%{{x|%d-%m}}: %{{y:{value}}}<extra></extra>"))
    marked = enough[enough["alto"].astype(bool)]
    if not marked.empty:
        fig.add_trace(go.Scatter(x=marked["dia"], y=marked["valor"], mode="markers", cliponaxis=False, name=t("opp.trend.flagged"), hoverinfo="skip",
                                 marker={"color": FLAG, "size": 11, "symbol": ["triangle-up" if v else "circle" for v in marked["tope"]],
                                         "line": {"color": "#ffffff", "width": 1}}))
    if not few.empty:
        fig.add_trace(go.Scatter(x=few["dia"], y=few["valor"], mode="markers", name=t("opp.trend.series_few", n=gd.MIN_DAY_SECTIONS),
                                 marker={"color": "#94a3b8", "size": 8, "symbol": "circle-open", "line": {"width": 1.5}},
                                 hovertemplate=f"%{{x|%d-%m}}: %{{y:{value}}}<extra></extra>"))
    highest = max([v for v in (limits["limite"].max(), mine["valor"].max()) if pd.notna(v)], default=1.0)
    axis = {"range": [-0.03 * highest, 1.1 * highest], "zeroline": False}       # room for the marks at 0 and at the ceiling
    if signal == "freno_p95" and not enough.empty:                              # a cold day with few sections does not set the scale
        axis = {"range": [min(limits["bajo"].min(), enough["valor"].min()) - 5, max(limits["limite"].max(), enough["valor"].max()) + 5]}
    _style(fig, height=300, y=t(f"opp.trend.short.{signal}") + ("" if signal in gd.SLIP else " (°C)"),
           xaxis={"tickformat": "%d-%m", "dtick": 7 * 86400000, "tick0": "2026-01-05"}, yaxis=axis)
    fig.update_layout(hoverlabel=HOVER, showlegend=False, margin={"t": 12, "b": 28})
    return fig

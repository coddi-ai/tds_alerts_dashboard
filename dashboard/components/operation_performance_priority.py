"""The card "Qué revisar primero" (Operación y rendimiento > Flota). Its rules: src/data/operation_performance_priority.py."""

from __future__ import annotations

from typing import List, Optional, Sequence

from dash import html

from dashboard.components import operation_performance_views as views
from dashboard.components.operation_performance_gps import FUEL_COLOR, cell, legend_row, pct, period, signed, table
from dashboard.components.operation_performance_charts import fmt
from src.data import operation_performance as op
from src.data import operation_performance_gps as gd
from src.data import operation_performance_priority as pr
from src.i18n import t

UNIT_BUTTON = "opp-priority-unit"
TOP_CARDS = 3
STRONG, WEAK = "high2", "high1"


def signal_text(signal: pr.Signal) -> str:
    v = signal.values
    if signal.key == "cause":
        return t("opp.priority.signal.cause", cause=v["cause"], verdict=views.verdict_label(v["verdict"]).lower())
    shown = {"iv": lambda x: fmt(x), "share": lambda x: pct(x), "diff": lambda x: signed(x, 0)}
    return t(f"opp.priority.signal.{signal.key}", **{k: shown.get(k, str)(x) for k, x in v.items()})


def _button(unit: str, place: str, children, class_name: str, style: Optional[dict] = None) -> html.Button:
    return html.Button(children, id={"type": UNIT_BUTTON, "unit": unit, "place": place}, n_clicks=0, type="button",
                       className=class_name, style=style, title=t("opp.priority.open", unit=unit))


def _card(rank: int, item: pr.Priority, total: int) -> html.Button:
    accent, background, ink = FUEL_COLOR["high3" if len(item.areas) > pr.MANY_AREAS else "high2"]
    return _button(item.unit, "card", [
        html.Div([html.Span(f"#{rank}", className="opp-fuel__place"), html.Span(item.unit, className="opp-fuel__unit"),
                  html.Span(item.fleet, className="opp-fuel__model")]),
        html.Div(t("opp.priority.areas", n=len(item.areas), total=total), className="opp-trend__headline"),
        html.Ul([html.Li([html.Strong(t(f"opp.priority.area.{area}") + ": "), signal_text(signals[0])])
                 for area, signals in item.areas.items()], className="opp-priority__reasons"),
    ], "opp-trend__card", {"background": background, "borderColor": accent, "color": ink})


def _area_cell(signals: Optional[Sequence[pr.Signal]]) -> html.Td:
    if not signals:
        return cell("—", "left", style={"color": "#64748b"})
    _accent, background, ink = FUEL_COLOR[STRONG if any(s.strong for s in signals) else WEAK]
    return cell([html.Div(signal_text(s)) for s in signals], "left", style={"background": background, "color": ink})


def _table(items: List[pr.Priority], areas: Sequence[str], first: int = 1) -> html.Div:
    rows = [html.Tr([
        cell(str(rank), "center"),
        html.Th(_button(item.unit, "row", item.unit, "oil-unit-btn"), scope="row", className="oil-col-left"),
        *[_area_cell(item.areas.get(area)) for area in areas],
    ]) for rank, item in enumerate(items, first)]
    return table([("#", "center"), (t("opp.gps.col.unit"), "left"), *[(t(f"opp.priority.area.{a}"), "left") for a in areas]], rows,
                 label=t("opp.priority.title"), max_height=420)


def priority_card(data: op.WeekData, gps: Optional[gd.GpsData]):
    """The trucks failing in the most areas as cards, every one with two or more in a table, and the others folded."""
    items = pr.priorities(data, gps, gd.nominal_load(gps))
    areas = pr.available_areas(data, gps)
    many = [i for i in items if len(i.areas) >= pr.MANY_AREAS]
    one = items[len(many):]
    trucks = len(data.camiones)
    accent, background, ink = FUEL_COLOR["mid"]
    count = html.Div([
        html.Div(t("opp.priority.count", n=pr.MANY_AREAS), className="opp-trend__name"),
        html.Div(t("opp.gps.top.of", n=len(many), total=trucks), className="opp-fuel__rel"),
        html.Div(t("opp.priority.count_detail", one=len(one), none=trucks - len(items)), className="opp-fuel__value"),
    ], className="opp-fuel__leader", style={"background": background, "borderColor": accent, "color": ink})
    body = html.Div([
        html.Div([*[_card(rank, item, len(areas)) for rank, item in enumerate(many[:TOP_CARDS], 1)], count], className="opp-trend__cards"),
        _table(many, areas) if many else html.P(t("opp.priority.none"), className="text-muted"),
        legend_row([(FUEL_COLOR[STRONG][0], t("opp.priority.legend.strong")), (FUEL_COLOR[WEAK][0], t("opp.priority.legend.weak"))]),
        html.Details([html.Summary(t("opp.priority.one", n=len(one))), _table(one, areas, len(many) + 1)],
                     className="opp-rec__details") if one else None,
    ])
    weeks = t("opp.priority.weeks", week=t("opp.axis.week_short", n=data.week.number), period=period(gps)) if gps is not None else None
    return views.panel_card(
        t("opp.priority.title"), t("opp.priority.question"), body, caption=weeks, icon="fa-list-check", panel_id="opp-priority-card",
        how_to_read=t("opp.priority.how", share=pct(pr.OVERLOAD_SHARE), margin=fmt(100 * pr.SLOW_LINKS_MARGIN, 0)))

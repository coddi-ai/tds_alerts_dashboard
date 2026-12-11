"""Evidence pieces of the unit page that read the producer's weekly fields (Análisis Histórico de Flota).

Three pieces, each switched on by the field that feeds it and left as the "En desarrollo" placeholder when the
loaded package does not carry it:

* weekly bars   <- ``units[u].weekly_scores``  (average daily points per ISO week, split by source)
* heat map      <- ``units[u].group_week_counts`` / ``group_intervention_weeks`` / ``ungrouped_week_counts``
* "+n pts"      <- ``units[u].group_points`` and ``ungrouped_domain_points``

Presentation only: nothing is derived here, values are drawn as published. The weekly mean uses only the days
that were observed (an observed 0 counts, a day without observation does not); a week with ``points = null`` has
no observed day and is drawn as a gap. The 29-point threshold is a cumulative-scale limit and is not drawn on
these bars.
"""

from __future__ import annotations

from typing import Optional

from dash import html

from dashboard.components.emin_ui import number
from src.i18n import t

SOURCES = (("alert_points", "alerts"), ("event_points", "events"), ("oil_points", "oil"))
SOURCE_COLORS = {"alerts": "#0f4c81", "events": "#7a4fb5", "oil": "#1f7a70"}
HEAT_COUNT_KEYS = ("alert", "event", "oil")
HEAT_MAX_GROUPS = 12
HEAT_BUCKETS = ((1, 1), (2, 2), (3, 4), (5, None))  # (low, high) record counts of the four tints
BAR_AXIS_STEP = 5


# ── Availability ─────────────────────────────────────────────────────────────────────────────────
def has_weekly_scores(view: dict) -> bool:
    return isinstance(view.get("weekly_scores"), list) and bool(view["weekly_scores"])


def has_group_counts(view: dict) -> bool:
    return isinstance(view.get("group_week_counts"), dict) and isinstance(view.get("group_weeks"), dict)


def has_group_points(view: dict) -> bool:
    return isinstance(view.get("group_points"), dict) and bool(view["group_points"])


def score_weeks(view: dict) -> list[str]:
    """Weeks of the unit that carry a published score or count (they may start before the first record)."""
    weeks = {item["week"] for item in view.get("weekly_scores") or []}
    for by_week in (view.get("group_week_counts") or {}).values():
        weeks.update(by_week)
    weeks.update(view.get("ungrouped_week_counts") or {})
    return sorted(weeks)


# ── Weekly bars ──────────────────────────────────────────────────────────────────────────────────
def _points(value) -> str:
    return number(value) if value is not None else "—"


def _bar_tooltip(item: dict) -> str:
    if item["points"] is None:
        return t("emin_view.bar_no_observation", week=item["week"])
    parts = [t("emin_view.bar_tooltip", week=item["week"], points=_points(item["points"]),
               alerts=_points(item["alert_points"]), events=_points(item["event_points"]),
               oil=_points(item["oil_points"]), days=item["observed_days"])]
    if item.get("estimated_days"):
        parts.append(t("emin_view.bar_estimated", count=item["estimated_days"]))
    if item.get("partial"):
        parts.append(t("emin_view.bar_partial"))
    return " · ".join(parts)


def _axis_top(highest: float) -> int:
    """The scale of the bars: the highest weekly mean, rounded up to a multiple of 5 (never below 10)."""
    top = BAR_AXIS_STEP * -(-max(highest, 1) // BAR_AXIS_STEP)
    return int(max(top, 10))


def weekly_bars(view: dict, weeks: list[str]) -> Optional[html.Div]:
    """One lane of stacked bars (alerts / events / oil) on the same week grid as the lanes under it.

    Returns None when the package has no ``weekly_scores``, so the caller keeps the placeholder."""
    if not has_weekly_scores(view):
        return None
    by_week = {item["week"]: item for item in view["weekly_scores"]}
    index_of = {week: index for index, week in enumerate(weeks)}
    observed = [item["points"] for item in by_week.values() if item["points"] is not None]
    top = _axis_top(max(observed) if observed else 0)
    cells = []
    for week, item in sorted(by_week.items()):
        if week not in index_of:
            continue
        style = {"gridColumn": index_of[week] + 2}
        tooltip = _bar_tooltip(item)
        if item["points"] is None:
            cells.append(html.Div(className="eh-wbar eh-wbar--gap", style=style, title=tooltip,
                                  role="img", **{"aria-label": tooltip}))
            continue
        segments = [html.Span(style={"height": f"{(item[field] or 0) / top * 100:.2f}%",
                                     "background": SOURCE_COLORS[source]}, className="eh-wbar__part")
                    for field, source in SOURCES if (item[field] or 0) > 0]
        cells.append(html.Div(segments, style=style, title=tooltip, role="img", **{"aria-label": tooltip},
                              className="eh-wbar" + (" eh-wbar--partial" if item.get("partial") else "")))
    label = html.Div([html.Strong(t("emin_view.bars_label")), html.Span(t("emin_view.bars_unit")),
                      html.Span(t("emin_view.bars_scale", top=top), className="eh-lane__scale")],
                     className="eh-lane__label")
    return html.Div([label, *cells], className="eh-lane eh-lane--bars")


def weekly_bars_note() -> html.P:
    return html.P(t("emin_view.bars_caption"), className="eh-note")


# ── Heat map ─────────────────────────────────────────────────────────────────────────────────────
def _total(counts: dict) -> int:
    return sum(counts.get(key, 0) for key in HEAT_COUNT_KEYS)


def _bucket(total: int) -> int:
    for index, (low, high) in enumerate(HEAT_BUCKETS):
        if total >= low and (high is None or total <= high):
            return index + 1
    return 1


def _heat_tooltip(week: str, counts: dict, marked: bool) -> str:
    text = t("emin_view.heat_tooltip", week=week, total=_total(counts), alerts=counts.get("alert", 0),
             events=counts.get("event", 0), oil=counts.get("oil", 0))
    return text + (" · " + t("emin_view.heat_intervention") if marked else "")


def _heat_row(label: str, by_week: dict, marked_weeks: set, index_of: dict, muted: bool = False) -> html.Div:
    cells, active, records = [], 0, 0
    for week in sorted(set(by_week) | marked_weeks):
        if week not in index_of:
            continue
        counts = by_week.get(week, {})
        total, marked = _total(counts), week in marked_weeks
        tooltip = _heat_tooltip(week, counts, marked)
        classes = "eh-heat" + (f" eh-heat--{_bucket(total)}" if total else " eh-heat--none")
        classes += " eh-heat--marked" if marked else ""
        active += 1 if total else 0
        records += total
        cells.append(html.Div(str(total) if total else "", className=classes, title=tooltip, role="img",
                              style={"gridColumn": index_of[week] + 2}, **{"aria-label": tooltip}))
    summary = t("emin_view.heat_row_label", group=label, records=records, weeks=active)
    return html.Div([html.Div(label, className="eh-lane__label eh-lane__label--group", title=summary), *cells],
                    className="eh-lane eh-lane--heat" + (" eh-lane--muted" if muted else ""), role="group",
                    **{"aria-label": summary})


def heat_map(view: dict, weeks: list[str], month_row: html.Div, recurring_min_weeks: int) -> Optional[html.Div]:
    """Rows = the unit's recurring groups (and "Sin grupo"), columns = ISO weeks, cell = records of that week
    (alerts + events + oil), with a mark on the weeks of an intervention of that group.

    Returns None when the package has no per-group counts, so the caller keeps the placeholder."""
    if not has_group_counts(view):
        return None
    index_of = {week: index for index, week in enumerate(weeks)}
    interventions = view.get("group_intervention_weeks") or {}
    groups = sorted(((group, weeks_) for group, weeks_ in view["group_weeks"].items() if len(weeks_) >= recurring_min_weeks),
                    key=lambda item: (-len(item[1]), item[0]))
    shown, hidden = groups[:HEAT_MAX_GROUPS], len(groups) - HEAT_MAX_GROUPS
    rows = [_heat_row(group, view["group_week_counts"].get(group, {}), set(interventions.get(group, ())), index_of)
            for group, _ in shown]
    ungrouped = view.get("ungrouped_week_counts") or {}
    if ungrouped:
        rows.append(_heat_row(t("emin_view.heat_ungrouped"), ungrouped, set(), index_of, muted=True))
    if not rows:
        return None
    swatches = [html.Span([html.Span(className=f"eh-swatch eh-heat--{index + 1}"),
                           str(low) if low == high else (f"{low}-{high}" if high else f"{low}+")],
                          className="eh-legend__item")
                for index, (low, high) in enumerate(HEAT_BUCKETS)]
    legend = html.Div([
        html.Span(t("emin_view.heat_legend_records"), className="eh-legend__title"), *swatches,
        html.Span([html.Span(className="eh-swatch eh-swatch--mark"), t("emin_view.heat_intervention")],
                  className="eh-legend__item"),
    ], className="eh-legend__items eh-heat__legend")
    grid = {"--eh-weeks": len(weeks)}
    return html.Div([
        html.Div(html.Div([*rows, month_row], className="eh-lanes eh-lanes--heat", style=grid),
                 className="eh-lanes__scroll", tabIndex=0, role="region", **{"aria-label": t("emin_view.heat_region")}),
        legend,
        html.P(t("emin_view.heat_caption"), className="eh-note"),
        html.P(t("emin_view.heat_hidden", count=hidden), className="eh-note") if hidden > 0 else None,
    ], className="eh-heat-map")


# ── "+n pts" per group ───────────────────────────────────────────────────────────────────────────
def group_points_chip(view: dict, group: str) -> Optional[html.Span]:
    """The "+n pts" chip of one group: its contribution to the Promedio histórico diario of the unit. None when
    the package has no points for that group (the caller then keeps the placeholder chip)."""
    points = (view.get("group_points") or {}).get(group)
    if points is None:
        return None
    text = "<0.1" if 0 < points < 0.05 else number(points)
    return html.Span(f"+{text} pts", className="eh-chip eh-chip--points", title=t("emin_view.points_group_hint"))


def ungrouped_points(view: dict) -> Optional[html.Div]:
    """The "Sin grupo" remainder, per domain, that keeps the groups' points adding up to each domain's total."""
    remainder = {domain: points for domain, points in (view.get("ungrouped_domain_points") or {}).items() if points}
    if not remainder:
        return None
    total = sum(remainder.values())
    detail = " · ".join(f"{domain} +{number(points)}" for domain, points in sorted(remainder.items(), key=lambda i: -i[1]))
    return html.Div([
        html.Div([html.Strong(t("emin_view.heat_ungrouped"), className="eh-highlight__name"),
                  html.Span(f"+{number(total)} pts", className="eh-chip eh-chip--points",
                            title=t("emin_view.points_group_hint"))], className="eh-highlight__head"),
        html.Div(detail, className="eh-highlight__caption"),
    ], className="eh-highlight eh-highlight--ungrouped")

"""Historial por equipo tab of Análisis Histórico de Flota.

Presentation only: it lays out the unit's published records, weeks and condition values. Weekly
averages of daily points by source, points per group and per-week record counts per group come from the
producer's `weekly_scores`, `group_points` and `group_week_counts` (see `emin_evidence`); a package that does
not carry them keeps the explicit "En desarrollo" placeholders (nothing is derived here). Counts and sums
shown (records by type, detention hours of the cut month) only add up the published records.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Optional

import dash_bootstrap_components as dbc
from dash import html

from dashboard.components.emin_evidence import (
    group_points_chip, has_group_counts, has_group_points, heat_map, score_weeks,
    ungrouped_points,
    weekly_bars, weekly_bars_note,
)
from dashboard.components.emin_fleet import is_new_or_worse, model_unavailable, movement_text, row_level
from dashboard.components.emin_refs import resolve_record, resolve_records
from dashboard.components.emin_ui import (
    UNIT_BANNER_ID, banded_gauge, card, day_label, disclosure, empty_note, expander, kpi_tile, level_bands,
    level_chip, level_label, long_day, meta_note, neutral_scale_gauge, number, plain_gauge, previous_week,
    status_banner, vigencia_block, week_monday, week_range,
)
from shared.risk_thresholds import from_condition_model
from shared.severity import NEUTRAL_TIER, SEVERITY_TIERS
from src.i18n import t

PAGE_SIZE = 30
POINTS_GAUGE_MAX = 40  # Puntos de Riesgo gauge: 0-40 (the last segment reads "40+")
AVERAGE_GAUGE_MAX = 65  # Promedio histórico gauge: the daily total runs 0-65
MAX_GROUPS = 3  # groups with recurring signals shown in "Qué destaca"
GROUP_MIN_WEEKS = 2
RECENT_STOPS = 4
OIL_VISIBLE_DATES = 6
MARK_MIN, MARK_MAX = 16, 24
LANE_COLORS = {"event": "#7a4fb5", "intervention": "#4b6584", "downtime": "#334155", "oil": "#1f7a70"}
SOURCE_COLORS = {"alerts": "#0f4c81", "events": "#7a4fb5", "oil": "#1f7a70"}
OIL_AMBER = "#f59e0b"
OIL_STATES = {"normal": ("#dcfce7", "#14532d"), "alert": ("#fde68a", "#78350f"), "abnormal": ("#fecaca", "#7f1d1d")}
OIL_TIER = {"normal": "bajo", "alert": "atencion", "abnormal": "alto"}
OIL_SEVERITY = {"normal": 0, "alert": 1, "abnormal": 2}
_ACCENTS = {"transmision": "transmisión", "hidraulico": "hidráulico", "direccion": "dirección",
            "rotacion": "rotación", "cubo": "cubo", "refrigeracion": "refrigeración"}


# ── Unit data ────────────────────────────────────────────────────────────────────────────────────
def unit_model_row(report: dict, unit: str) -> Optional[dict]:
    model = report.get("condition_model")
    return next((row for row in model["rows"] if row["unit"] == unit), None) if model else None


def _dated(records: list[dict]) -> list[dict]:
    """Records with a full date (the monthly summaries carry only a month)."""
    return [record for record in records if len(record["day"]) == 10]


def record_range(view: dict) -> tuple[Optional[str], Optional[str]]:
    days = [record["day"] for record in _dated(view["records"])]
    return (min(days), max(days)) if days else (None, None)


def component_label(component: Optional[str]) -> str:
    if not component:
        return t("emin_beta.unknown_component")
    words = [_ACCENTS.get(word, word) for word in component.split()]
    text = " ".join(words)
    return text[:1].upper() + text[1:]


def unit_weeks(view: dict, cutoff_week: str) -> list[str]:
    """Every ISO week from the unit's first record to the week of the cut (not from the start of the analysis)."""
    first, _ = record_range(view)
    starts = [date.fromisoformat(first)] if first else []
    starts += [week_monday(item["week"]) for key in ("timeline", "oil") for item in view.get(key, [])]
    if not starts:
        return []
    return week_range(min(starts), week_monday(cutoff_week))


def grid_weeks(view: dict, cutoff_week: str) -> list[str]:
    """The week columns of the unit's lanes, bars and heat map: from the first record or published score,
    whichever is earlier, to the week of the cut."""
    weeks = unit_weeks(view, cutoff_week)
    published = score_weeks(view)
    if published and (not weeks or published[0] < weeks[0]):
        weeks = week_range(week_monday(published[0]), week_monday(cutoff_week))
    return weeks


def _records_by_id(view: dict) -> dict:
    return {record["id"]: record for record in view["records"]}


def _is_stop(record: dict) -> bool:
    return record["category"] == "downtime"


def _milestones(view: dict) -> list[dict]:
    ids = set(view.get("milestone_ids", []))
    return [record for record in view["records"] if record["id"] in ids]


def recurring_groups(view: dict) -> list[tuple[str, list[str]]]:
    """Groups with signals in at least two weeks, most weeks first (the order of "Grupos con señales recurrentes")."""
    groups = [(group, weeks) for group, weeks in view.get("group_weeks", {}).items() if len(weeks) >= GROUP_MIN_WEEKS]
    return sorted(groups, key=lambda item: (-len(item[1]), item[0]))[:MAX_GROUPS]


def _reference_text(record: dict) -> str:
    source = t(f"emin_beta.source_{record['kind']}")
    return f"{source} · {record['reference']}" if record["reference"] else source


def _record_description(record: dict) -> str:
    parts = [record["description"]]
    if record["hours"] is not None:
        parts.append(t("emin_beta.hours", value=number(record["hours"])))
    if record["failures"] is not None:
        parts.append(t("emin_beta.failures", count=int(record["failures"])))
    return " · ".join(filter(None, parts)) or "—"


def _state_text(record: dict) -> str:
    if record["severity"] and record["state"] == "recorded":
        return record["severity"]
    return t(f"emin_beta.state_{record['state']}")


# ── E1: banner ───────────────────────────────────────────────────────────────────────────────────
def unit_banner(report: dict, unit: str):
    view = report["units"].get(unit)
    if view is None:
        return dbc.Alert(t("emin_beta.select_team"), color="light")
    row = unit_model_row(report, unit)
    level = row_level(row, report["condition_model"]) if row else None
    first, last = record_range(view)
    # Without the condition model there is no level to show: say so instead of "Sin evaluación".
    text = None if report.get("condition_model") else t("emin_view.not_available")
    return status_banner(unit, level, first, last, UNIT_BANNER_ID, level_text=text)


# ── E2: Resumen de Condición and Qué destaca ─────────────────────────────────────────────────────
def _change_chip(movement: str):
    word = t("emin_view.change_chip_stable") if movement == "stable" else t(f"emin_view.change_chip_{movement}")
    return level_chip(None, word)


def _condition_tiles(report: dict, view: dict, row: dict) -> html.Div:
    model = report["condition_model"]
    current = row["current"] or {}
    level = row_level(row, model)
    bands = level_bands(model)
    week = report["cutoff"]["week"]
    points, average = current.get("points"), row.get("historical_points")
    movement = current.get("movement", "insufficient")
    signal = any(is_new_or_worse(change) for change in current.get("changes", []))
    groups = recurring_groups(view)
    main = groups[0] if groups else None
    gauge_edges = (bands["alert"][0] - 1, bands["critical"][0] - 1)
    return html.Div([
        kpi_tile(t("emin_view.tile_points"), number(points), chip=level_chip(level),
                 gauge=banded_gauge(points, POINTS_GAUGE_MAX, gauge_edges,
                                    ["0", str(gauge_edges[0]), str(gauge_edges[1]), f"{POINTS_GAUGE_MAX}+"],
                                    description=t("emin_view.gauge_points", points=number(points),
                                                  scale=POINTS_GAUGE_MAX, level=level_label(level))),
                 caption=t("emin_view.tile_points_caption", threshold=from_condition_model(model).red_min)),
        kpi_tile(t("emin_view.tile_average"), number(average),
                 gauge=neutral_scale_gauge(average, POINTS_GAUGE_MAX, gauge_edges,
                                           ["0", str(gauge_edges[0]), str(gauge_edges[1]), f"{POINTS_GAUGE_MAX}+"],
                                           description=t("emin_view.gauge_average", value=number(average),
                                                         scale=POINTS_GAUGE_MAX)),
                 caption=t("emin_view.tile_average_caption", scale=POINTS_GAUGE_MAX)),
        kpi_tile(t("emin_view.tile_change"), html.Span([html.Span(className="eh-dot eh-dot--large", style={
            "background": "#64748b"}), movement_text(movement)], className="eh-kpi__phrase"),
                 chip=_change_chip(movement),
                 caption=t("emin_view.tile_change_caption", previous=previous_week(week), week=week,
                           signal=t("emin_view.signal_new" if signal else "emin_view.signal_none"))),
        kpi_tile(t("emin_view.tile_main"), html.Span(main[0] if main else "—", className="eh-kpi__phrase"),
                 caption=t("emin_view.group_weeks", count=len(main[1]), week=main[1][-1]) if main else None,
                 class_name="eh-kpi--main"),
    ], className="eh-tiles eh-tiles--2x2")


def _highlight_rows(report: dict, view: dict, row: Optional[dict], beta: Optional[dict] = None) -> html.Div:
    model = report.get("condition_model")
    records = _records_by_id(view)
    first, _ = record_range(view)
    total_weeks = len(week_range(date.fromisoformat(first), week_monday(report["cutoff"]["week"]))) if first else 0
    items = []
    for group, weeks in recurring_groups(view):
        intervention = records.get(view.get("recurring_interventions", {}).get(group))
        reference = intervention["reference"] if intervention else None
        note = (html.Div([html.I(className="fas fa-wrench", **{"aria-hidden": "true"}),
                          t("emin_view.intervention_between", date=day_label(intervention["day"]))
                          + (" · " + t("emin_view.maintenance_record", reference=reference) if reference else "")],
                         className="eh-highlight__note") if intervention else None)
        items.append(html.Li([
            html.Div([html.Strong(group, className="eh-highlight__name"),
                      group_points_chip(view, group) or html.Span(
                          [t("emin_view.points_dev_chip"),
                           html.Span(f" ({t('emin_view.in_development').lower()})", className="visually-hidden")],
                          className="eh-chip eh-chip--ghost", title=t("emin_view.points_dev_hint"))],
                     className="eh-highlight__head"),
            html.Div(html.Div(className="eh-bar__fill", style={
                "width": f"{min(len(weeks) / total_weeks, 1) * 100 if total_weeks else 0:.1f}%",
                "background": "#0f4c81"}), className="eh-bar", **{"aria-hidden": "true"}),
            html.Div(t("emin_view.group_weeks", count=len(weeks), week=weeks[-1]), className="eh-highlight__caption"),
            note,
        ], className="eh-highlight"))
    ungrouped = ungrouped_points(view) if items and has_group_points(view) else None
    if ungrouped is not None:
        items.append(html.Li(ungrouped.children, className="eh-highlight eh-highlight--ungrouped"))
    unit = beta["unit"] if beta else None
    current = (row or {}).get("current") or {}
    # The total is the sum of the contributions above: the unit's Promedio histórico diario (daily scale), no level.
    open_sum = (html.Div([html.Span(t("emin_view.open_sum")), html.Span(t("emin_view.open_sum_value",
                          points=number(beta.get("points"))))], className="eh-highlight__sum")
                if beta is not None and beta.get("points") is not None else None)
    return html.Div([
        html.Ul(items, className="eh-highlights") if items else empty_note(t("emin_view.no_recurring")),
        (html.P(t("emin_view.points_group_note"), className="eh-note") if has_group_points(view)
         else html.P(t("emin_view.points_dev_note"), className="eh-note")) if items else None,
        _domain_rows(report, unit, view, beta) if unit else None,
        _headline_records(report, unit, view) if unit else None,
        open_sum,
        html.Nav([html.A(t("emin_view.link_evidence"), href="#evidencia"),
                  html.A(t("emin_view.link_oil"), href="#aceite")], className="eh-links",
                 **{"aria-label": t("emin_beta.unit_quick_links")}),
    ])


def _beta_row(report: dict, unit: str) -> Optional[dict]:
    return next((row for row in report["rows"] if row["unit"] == unit), None)


def _published_tiles(report: dict, view: dict, row: dict) -> html.Div:
    """The unit's published values when the condition model is absent: Promedio histórico (`rows[].points`),
    the weekly change (`rows[].comparison`), the weeks with serious findings (`scoring_review`) and the
    domain that contributes most (`score_drivers`)."""
    comparison = row.get("comparison") or {}
    status = "insufficient" if comparison.get("missing") or not comparison.get("status") else comparison["status"]
    delta = comparison.get("delta")
    history = (row.get("scoring_review") or {}).get("finding_history")
    drivers = view.get("score_drivers") or []
    top = drivers[0] if drivers else None
    average = row.get("points")
    return html.Div([
        kpi_tile(t("emin_view.tile_average_daily"), number(average),
                 gauge=plain_gauge(average, AVERAGE_GAUGE_MAX,
                                   description=t("emin_view.gauge_average_daily", value=number(average),
                                                 scale=AVERAGE_GAUGE_MAX)),
                 caption=t("emin_view.tile_average_daily_caption", scale=AVERAGE_GAUGE_MAX)),
        kpi_tile(t("emin_view.tile_change"), html.Span([html.Span(className="eh-dot eh-dot--large", style={
            "background": "#64748b"}), movement_text(status)], className="eh-kpi__phrase"),
                 chip=_change_chip(status),
                 caption=(t("emin_view.tile_change_delta", previous=comparison.get("previous_bucket") or "—",
                            week=comparison.get("current_bucket") or report["cutoff"]["week"],
                            delta=f"{delta:+.1f}") if delta is not None and status != "insufficient"
                          else t("emin_view.tile_change_none"))),
        kpi_tile(t("emin_view.tile_findings"),
                 history["weeks"] if history else t("emin_view.not_available"),
                 caption=(t("emin_view.tile_findings_caption", week=history["latest_week"] or "—",
                            oil=history["oil_weeks"], safety=history["safety_weeks"]) if history else None)),
        kpi_tile(t("emin_view.tile_main"), html.Span(top["domain"] if top else t("emin_view.not_available"),
                                                      className="eh-kpi__phrase"),
                 caption=t("emin_view.main_domain_caption", points=number(top["points"])) if top else None,
                 class_name="eh-kpi--main"),
    ], className="eh-tiles eh-tiles--2x2")


def _domain_rows(report: dict, unit: str, view: dict, row: Optional[dict]):
    """Points of each domain in the historical average (`score_drivers`); the example record of a domain is
    shown when its id resolves, and left out (logged) when it does not."""
    drivers = view.get("score_drivers") or []
    if not drivers:
        return None
    index = {record["id"]: record for record in view["records"]}
    items = []
    for driver in drivers:
        example = resolve_record(report, unit, driver.get("example_id"), "score_drivers.example_id", index=index)
        note = (html.Div(" · ".join(filter(None, [day_label(example["day"]), example.get("component"),
                                                  example.get("description")])), className="eh-highlight__caption")
                if example else None)
        items.append(html.Li([
            html.Div([html.Strong(driver["domain"], className="eh-highlight__name"),
                      html.Span(f"+{number(driver['points'])} pts", className="eh-chip")], className="eh-highlight__head"),
            note,
        ], className="eh-highlight"))
    total = row.get("points") if row else None
    return html.Div([
        html.H4(t("emin_view.domains_title"), className="eh-subtitle"),
        html.Ul(items, className="eh-highlights"),
        html.P(t("emin_view.domains_note", total=number(total)), className="eh-note"),
    ], id="emin-unit-domains")


def _headline_records(report: dict, unit: str, view: dict):
    records = resolve_records(report, unit, view.get("headline") or [], "headline")
    if not records:
        return None
    return html.Div([
        html.H4(t("emin_view.headline_title"), className="eh-subtitle"),
        html.Ul([html.Li(" · ".join(filter(None, [day_label(record["day"]), component_label(record.get("component"))
                                                  if record.get("component") else None, record.get("description")])))
                 for record in records], className="eh-change-list"),
    ], id="emin-unit-headline")


def unit_summary(report: dict, unit: str):
    view, row = report["units"].get(unit), unit_model_row(report, unit)
    if view is None:
        return None
    if row is None:
        # No condition model: the summary card says so and keeps the published values; "Qué destaca" does
        # not depend on the model and stays.
        beta = _beta_row(report, unit)
        return html.Div([
            card([model_unavailable(), vigencia_block(report), _published_tiles(report, view, beta) if beta else None],
                 title=t("emin_view.summary_title"), icon="fas fa-tachometer-alt",
                 subtitle=t("emin_view.unit_summary_subtitle", unit=unit), card_id="emin-unit-summary"),
            card(_highlight_rows(report, view, None, beta), title=t("emin_view.highlights_title"),
                 icon="far fa-check-square", subtitle=t("emin_view.highlights_subtitle"),
                 card_id="emin-unit-highlights"),
        ], className="eh-pair")
    return html.Div([
        card([vigencia_block(report), _condition_tiles(report, view, row)], title=t("emin_view.summary_title"),
             icon="fas fa-tachometer-alt",
             subtitle=t("emin_view.unit_summary_subtitle", unit=unit),
             aside=meta_note(t("emin_view.last_evidence"), long_day(_last_evidence(row, report))),
             card_id="emin-unit-summary"),
        card(_highlight_rows(report, view, row, _beta_row(report, unit)), title=t("emin_view.highlights_title"),
             icon="far fa-check-square", subtitle=t("emin_view.highlights_subtitle"), card_id="emin-unit-highlights"),
    ], className="eh-pair")


def _last_evidence(row: dict, report: dict) -> str:
    days = [day for day in (row.get("source_dates") or {}).values() if day]
    return max(days) if days else report["cutoff"]["cutoff"]


# ── E3: Evolución Semanal y Evidencia ────────────────────────────────────────────────────────────
def _diameter(kind: str, magnitude: float) -> int:
    """Mark diameter: grows with the weekly magnitude, from 16 to 24 px."""
    size = {"event": 16 + 7 * min(magnitude / 18, 1), "intervention": 16 + 4 * (magnitude - 1),
            "downtime": 16 + 1.2 * min(magnitude, 6), "oil": 18 + magnitude}[kind]
    return round(min(max(size, MARK_MIN), MARK_MAX))


def _magnitude_text(value: float) -> str:
    """The number inside a mark; it must fit a 16-24 px circle, so values from 10 up show no decimals."""
    if float(value).is_integer() or value >= 10:
        return f"{round(value):d}"
    return f"{value:.1f}"


def weekly_lanes(view: dict) -> dict:
    """{kind: {week: (magnitude, flagged)}} from the published weekly entries; detention hours add up the
    published hours of that week's detentions."""
    lanes = {"event": {}, "intervention": {}, "downtime": {}, "oil": {}}
    for item in view.get("timeline", []):
        if item["category"] in ("event", "intervention"):
            lanes[item["category"]][item["week"]] = (item["count"], False)
    hours = Counter()
    for record in view["records"]:
        if _is_stop(record) and record.get("week") and record["hours"] is not None:
            hours[record["week"]] += record["hours"]
    lanes["downtime"] = {week: (value, False) for week, value in hours.items()}
    for item in view.get("oil", []):
        count, flagged = lanes["oil"].get(item["week"], (0, False))
        lanes["oil"][item["week"]] = (count + item["count"], flagged or item["state"] in {"alert", "abnormal"})
    return lanes


def _month_ticks(weeks: list[str]) -> list[tuple[int, str]]:
    months = t("emin_view.month_abbreviations").lower().split(",")
    ticks, previous = [], None
    for index, week in enumerate(weeks):
        month = week_monday(week).month
        if month != previous:
            ticks.append((index, months[month - 1]))
            previous = month
    return ticks


def _mark(kind: str, week: str, index: int, magnitude: float, flagged: bool) -> html.Button:
    size = _diameter(kind, magnitude)
    text = _magnitude_text(magnitude)
    tooltip = t(f"emin_view.mark_{kind}", week=week, value=f"{magnitude:g}" if float(magnitude).is_integer()
                else f"{magnitude:.1f}")
    style = {"gridColumn": index + 2, "width": f"{size}px", "height": f"{size}px", "background": LANE_COLORS[kind]}
    if flagged:
        style["boxShadow"] = f"0 0 0 2px #fff, 0 0 0 4px {OIL_AMBER}"
    return html.Button(text, type="button", className=f"eh-mark eh-mark--{kind}{' eh-mark--tight' if len(text) > 2 else ''}",
                       style=style, title=tooltip,
                       **{"data-eh-week": week, "aria-pressed": "false", "aria-label": tooltip})


def _lane(kind: str, weeks: list[str], data: dict) -> html.Div:
    index_of = {week: index for index, week in enumerate(weeks)}
    marks = [_mark(kind, week, index_of[week], *values) for week, values in sorted(data.items()) if week in index_of]
    return html.Div([
        html.Div([html.Strong(t(f"emin_beta.category_{kind}")), html.Span(t(f"emin_view.lane_unit_{kind}"))],
                 className="eh-lane__label"),
        *marks,
    ], className="eh-lane")


# Shapes of the ghost previews below are illustrative only (a fixed pattern, not the unit's data).
GHOST_WEEKS = 40
GHOST_BAR_PARTS = tuple((6 + (i * 7) % 9, 4 + (i * 5) % 7, 2 + (i * 3) % 4) for i in range(GHOST_WEEKS))


def _ghost_bars() -> html.Div:
    """Grey stacked bars (alerts / events / oil) with a dashed threshold line: the chart being built."""
    columns = [html.Div([html.Span(style={"height": f"{part * 2.4:.0f}%"}) for part in parts], className="eh-ghost__column")
               for parts in GHOST_BAR_PARTS]
    return html.Div([
        html.Span(t("emin_view.ghost_bars_axis"), className="eh-ghost__axis"),
        html.Div(columns, className="eh-ghost__bars"),
    ], className="eh-ghost eh-ghost--bars")


def _ghost_heatmap() -> html.Div:
    """Grey week cells in three rows, each with a label bar and one intervention marker."""
    rows = []
    for row in range(3):
        cells = [html.Span(className=f"eh-ghost__cell eh-ghost__cell--{(index * (row + 2) + row) % 5}")
                 for index in range(GHOST_WEEKS) if (index + row * 3) % 7 != 0 and index > row * 6]
        rows.append(html.Div([html.Span(className="eh-ghost__label"),
                              html.Div(cells, className="eh-ghost__cells"),
                              html.Span(className="eh-ghost__marker", style={"left": f"{30 + row * 12}%"})],
                             className="eh-ghost__row"))
    return html.Div(rows, className="eh-ghost eh-ghost--heatmap")


def _pending(title: str, text: str, ghost: html.Div) -> html.Div:
    """A section still in development: a grey preview of what it will show, never data.

    The preview is decorative (hidden from assistive technology); the words next to it carry the meaning."""
    return html.Div([
        html.Div([
            html.Span(t("emin_view.in_development"), className="eh-badge eh-badge--dev"),
            html.Strong(title), html.Div(text),
        ], className="eh-pending__text", role="status"),
        html.Div(ghost, className="eh-pending__preview", **{"aria-hidden": "true"}),
    ], className="eh-pending")


def _month_row(weeks: list[str]) -> html.Div:
    months = [html.Span(label, style={"gridColumn": index + 2}, className="eh-lane__month")
              for index, label in _month_ticks(weeks)]
    return html.Div([html.Span(), *months], className="eh-lane eh-lane--months")


def unit_weekly(report: dict, unit: str):
    view = report["units"].get(unit)
    if view is None:
        return None
    weeks = grid_weeks(view, report["cutoff"]["week"])
    lanes = weekly_lanes(view)
    legend = html.Div([html.Span([html.Span(className="eh-swatch", style={"background": SOURCE_COLORS[key]}),
                                  t(f"emin_view.legend_{key}")], className="eh-legend__item")
                       for key in ("alerts", "events", "oil")], className="eh-legend__items")
    bars = weekly_bars(view, weeks) if weeks else None
    if not weeks or (bars is None and not any(lanes.values())):
        body = [empty_note(t("emin_view.no_records_unit"))]
    else:
        grid = {"--eh-weeks": len(weeks)}
        body = [
            *([] if bars is not None else [_pending(t("emin_view.pending_bars_title"),
                                                    t("emin_view.pending_bars_text"), _ghost_bars())]),
            html.Div(html.Div([
                *([bars] if bars is not None else []),
                *[_lane(kind, weeks, lanes[kind]) for kind in ("event", "intervention", "downtime", "oil")],
                _month_row(weeks),
            ], className="eh-lanes", style=grid), className="eh-lanes__scroll", tabIndex=0, role="region",
                **{"aria-label": t("emin_view.lanes_label")}),
            html.Div([
                html.Span([html.Span(className="eh-swatch eh-swatch--circle", style={"background": LANE_COLORS["event"]}),
                           t("emin_beta.category_event")], className="eh-legend__item"),
                html.Span([html.Span(className="eh-swatch eh-swatch--square",
                                     style={"background": LANE_COLORS["intervention"]}),
                           t("emin_beta.category_intervention")], className="eh-legend__item"),
                html.Span([html.Span(className="eh-swatch eh-swatch--circle", style={"background": LANE_COLORS["downtime"]}),
                           t("emin_beta.category_downtime")], className="eh-legend__item"),
                html.Span([html.Span(className="eh-swatch eh-swatch--ring", style={"background": LANE_COLORS["oil"]}),
                           t("emin_view.legend_oil_ring")], className="eh-legend__item"),
            ], className="eh-legend__items"),
            html.P(t("emin_view.lanes_caption"), className="eh-note"),
            weekly_bars_note() if bars is not None else None,
        ]
    body.append(disclosure(t("emin_view.daily_how_title"), html.Ul([
        html.Li(t(f"emin_view.daily_how_{index}")) for index in range(1, 5)])))
    return card(body, title=t("emin_view.weekly_title"), icon="fas fa-chart-line",
                subtitle=t("emin_view.weekly_subtitle"), aside=legend, card_id="emin-unit-weekly")


# ── E4: Fallas, Cambios y Detenciones ────────────────────────────────────────────────────────────
def _list_days(days: list[str]) -> str:
    """'06-11 y 09-11-2026' for the distinct days of a month."""
    shorts = [date.fromisoformat(day).strftime("%d-%m") for day in sorted(set(days))]
    year = date.fromisoformat(max(days)).year
    if not shorts:
        return ""
    if len(shorts) == 1:
        return f"{shorts[0]}-{year}"
    return f"{', '.join(shorts[:-1])} {t('emin_view.and')} {shorts[-1]}-{year}"


def _last_intervention(view: dict) -> Optional[dict]:
    done = [record for record in _dated(view["records"]) if record["category"] == "intervention"
            and record["state"] == "recorded"]
    return max(done, key=lambda record: (record["day"], record["id"])) if done else None


def _evidence_tiles(report: dict, view: dict) -> html.Div:
    milestones = _milestones(view)
    kinds = Counter(record["category"] for record in milestones)
    cutoff = date.fromisoformat(report["cutoff"]["cutoff"])
    month = f"{cutoff.year}-{cutoff.month:02d}"
    stops = [record for record in _dated(view["records"]) if _is_stop(record) and record["day"].startswith(month)]
    hours = sum(record["hours"] or 0 for record in stops)
    month_name = t("emin_view.month_names").split(",")[cutoff.month - 1]
    last = _last_intervention(view)
    group = next((name for name, record_id in view.get("recurring_interventions", {}).items()
                  if last and record_id == last["id"]), None) or (last["component"] if last else None)
    return html.Div([
        kpi_tile(t("emin_view.tile_records"), len(milestones),
                 caption=t("emin_view.tile_records_caption", events=kinds["event"],
                           interventions=kinds["intervention"], stops=kinds["downtime"])),
        kpi_tile(t("emin_view.tile_stops", month=month_name), t("emin_view.hours_value", value=number(hours)),
                 caption=(t("emin_view.tile_stops_caption", count=len(stops), days=_list_days([r["day"] for r in stops]))
                          if stops else t("emin_view.tile_stops_none", month=month_name))),
        kpi_tile(t("emin_view.tile_last_intervention"), day_label(last["day"]) if last else "—",
                 caption=(" · ".join(filter(None, [group, t("emin_view.maintenance_record", reference=last["reference"])
                                                   if last["reference"] else None])) if last else
                          t("emin_view.no_intervention"))),
    ], className="eh-tiles eh-tiles--3")


def _recent_stops(view: dict) -> html.Div:
    stops = sorted((record for record in _dated(view["records"]) if _is_stop(record)),
                   key=lambda record: (record["day"], record["id"]), reverse=True)[:RECENT_STOPS]
    if not stops:
        return empty_note(t("emin_view.no_records_unit"))
    return html.Div([
        html.Div([
            html.Div(day_label(record["day"]), className="eh-stop__date"),
            html.Div(t("emin_view.hours_value", value=number(record["hours"])) if record["hours"] is not None else "—",
                     className="eh-stop__hours"),
            html.P(record["description"] or "—", className="eh-stop__text", title=record["description"]),
            html.Div(_reference_text(record), className="eh-stop__ref"),
        ], className="eh-stop") for record in stops
    ], className="eh-stops")


def evidence_top(report: dict, unit: str):
    view = report["units"].get(unit)
    if view is None:
        return None
    weeks = grid_weeks(view, report["cutoff"]["week"])
    heat = (heat_map(view, weeks, _month_row(weeks), GROUP_MIN_WEEKS)
            if weeks and has_group_counts(view) else None)
    return html.Div([
        _evidence_tiles(report, view),
        html.H4(t("emin_view.heatmap_title"), className="eh-subtitle"),
        heat if heat is not None else _pending(t("emin_view.pending_heatmap_title"),
                                               t("emin_view.pending_heatmap_text"), _ghost_heatmap()),
        html.H4(t("emin_view.stops_title"), className="eh-subtitle"),
        _recent_stops(view),
    ])


def _lane_dot(category: str) -> html.Span:
    return html.Span(className="eh-dot", style={"background": LANE_COLORS.get(category, "#64748b")})


def _condition_cell(record: dict):
    text, state = _state_text(record), record["state"]
    if state in {"high", "critical", "abnormal"}:
        tone = SEVERITY_TIERS["alto"]
    elif state == "alert":
        tone = SEVERITY_TIERS["atencion"]
    elif state == "normal":
        tone = SEVERITY_TIERS["bajo"]
    elif state == "recorded" and record["severity"]:
        tone = NEUTRAL_TIER
    else:
        tone = None
    chip = (html.Span(text, className="eh-chip", style={"background": tone["bg"], "color": tone["text"],
                                                       "borderColor": tone["border"]}) if tone else text)
    if record.get("corrected_from"):
        return html.Div([chip, html.Small(t("emin_beta.date_corrected"), className="d-block eh-muted")])
    return chip


def _range_label(days: list[str]) -> str:
    if len(days) == 1 or days[0] == days[-1]:
        return day_label(days[0])
    ordered = sorted(days)
    first, last = (date.fromisoformat(ordered[0]), date.fromisoformat(ordered[-1])) if len(days[0]) == 10 else (None, None)
    if first is None:
        return f"{day_label(ordered[0])} → {day_label(ordered[-1])}"
    start = first.strftime("%d-%m") if first.year == last.year else first.strftime("%d-%m-%Y")
    return f"{start} → {last.strftime('%d-%m-%Y')}"


def _group_consecutive(records: list[dict], key) -> list[list[dict]]:
    groups: list[list[dict]] = []
    for record in records:
        if groups and key(groups[-1][0]) == key(record):
            groups[-1].append(record)
        else:
            groups.append([record])
    return groups


def _evidence_key(record: dict):
    """Identical consecutive records merge; a different reference id never does."""
    return (record["category"], record["component"] or "", _state_text(record), _record_description(record),
            _reference_text(record), record.get("corrected_from"))


def _evidence_cells(record: dict, date_text: str, extra=None):
    return [
        html.Td(date_text),
        html.Td(html.Span([_lane_dot(record["category"]), t(f"emin_beta.category_{record['category']}")],
                          className="eh-type")),
        html.Td(record["component"] or "—"),
        html.Td(_condition_cell(record)),
        html.Td([_record_description(record), extra] if extra else _record_description(record)),
        html.Td(_reference_text(record)),
    ]


def _paging(count: int, requested: int):
    last = max(0, (count - 1) // PAGE_SIZE)
    page = max(0, min(requested or 0, last))
    return page, page == 0, page == last


def evidence_support(report: dict, unit: str, week: Optional[str], requested_page: int, prefix: str = "ev"):
    """(rows, page, previous disabled, next disabled, panel summary) of the grouped supporting table."""
    view = report["units"].get(unit, {"records": []})
    matches = [record for record in _milestones(view) if not week or record.get("week") == week] if view["records"] else []
    if not matches:
        return empty_note(t("emin_view.no_records_week" if week else "emin_view.no_records_unit")), 0, True, True, None
    page, at_start, at_end = _paging(len(matches), requested_page)
    chunk = matches[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    groups = _group_consecutive(chunk, _evidence_key)
    body = []
    for number_, members in enumerate(groups):
        first = members[0]
        if len(members) == 1:
            body.append(html.Tr(_evidence_cells(first, day_label(first["day"]))))
            continue
        key = f"{prefix}-g{page}-{number_}"
        extra = html.Div([html.Span(f"×{len(members)}", className="eh-badge"),
                          expander(t("emin_view.see_records", count=len(members)),
                                   t("emin_view.hide_records"), key, class_name="d-block")], className="eh-merged")
        body.append(html.Tr(_evidence_cells(first, _range_label([m["day"] for m in members]), extra)))
        body += [html.Tr(_evidence_cells(member, day_label(member["day"])), hidden=True, className="eh-subrow",
                         **{"data-eh-expandable": key}) for member in members]
    table = html.Div(html.Table([
        html.Thead(html.Tr([html.Th(t(f"emin_view.col_{name}"), scope="col") for name in (
            "date_period", "evidence_type", "component", "condition_severity", "description", "reference")])),
        html.Tbody(body),
    ], className="eh-table"), className="eh-table-wrap", role="region", tabIndex=0,
        **{"aria-label": t("emin_beta.milestone_table")})
    if len(matches) <= PAGE_SIZE:
        text = t("emin_view.support_line_all", total=len(matches), rows=len(groups))
    elif page == 0:
        text = t("emin_view.support_line", total=len(matches), shown=len(chunk), rows=len(groups))
    else:
        text = t("emin_view.support_line_page", total=len(matches), start=page * PAGE_SIZE + 1,
                 end=page * PAGE_SIZE + len(chunk), rows=len(groups))
    line = html.P(text, className="eh-note", role="status")
    return [line, table], page, at_start, at_end, t("emin_view.support_summary", rows=len(groups), total=len(matches))


# ── E5: Análisis de Aceite ───────────────────────────────────────────────────────────────────────
def _oil_records(view: dict) -> list[dict]:
    return [record for record in view["records"] if record["category"] == "oil"]


def _oil_state(record: dict) -> str:
    return record["state"] if record["state"] in OIL_SEVERITY else "unknown"


def oil_matrix_data(records: list[dict]):
    """{compartment: {date: worst sample of that date}} and the sampling dates, oldest first."""
    cells: dict[str, dict[str, dict]] = {}
    for record in records:
        by_date = cells.setdefault(record["component"] or "", {})
        current = by_date.get(record["day"])
        if current is None or OIL_SEVERITY.get(_oil_state(record), -1) > OIL_SEVERITY.get(_oil_state(current), -1):
            by_date[record["day"]] = record
    return cells, sorted({day for by_date in cells.values() for day in by_date})


def _state_name(state: str) -> str:
    return t(f"emin_beta.state_{state}")


def _oil_change(by_date: dict, latest_day: str):
    days = sorted(by_date)
    last = by_date[days[-1]]
    if days[-1] != latest_day:
        return html.Div([level_chip(None, t("emin_view.oil_no_recent")),
                         html.Div(t("emin_view.oil_last_sample", date=day_label(days[-1])), className="eh-oil__line")])
    current = _oil_state(last)
    if len(days) == 1:
        return html.Div([_oil_chip(current, _state_name(current)),
                         html.Div(t("emin_view.oil_first_sample"), className="eh-oil__line")])
    previous = _oil_state(by_date[days[-2]])
    chip = _oil_chip(current, f"{_state_name(previous)} → {_state_name(current)}")
    if current == "normal" and previous in {"alert", "abnormal"}:
        line = t("emin_view.oil_normalized")
    elif previous == "normal" and current in {"alert", "abnormal"}:
        line = t("emin_view.oil_new_alert")
    elif previous == current:
        line = t("emin_view.oil_same")
    elif OIL_SEVERITY.get(current, 0) > OIL_SEVERITY.get(previous, 0):
        line = t("emin_view.oil_worse")
    else:
        line = t("emin_view.oil_better")
    return html.Div([chip, html.Div(line, className="eh-oil__line")])


def _oil_chip(state: str, text: str) -> html.Span:
    tone = SEVERITY_TIERS[OIL_TIER[state]] if state in OIL_TIER else NEUTRAL_TIER
    return html.Span(text, className="eh-chip", style={"background": tone["bg"], "color": tone["text"],
                                                       "borderColor": tone["border"]})


def _oil_cell(record: Optional[dict], **props) -> html.Td:
    if record is None:
        return html.Td(t("emin_view.oil_no_sample"), className="eh-oil__cell eh-oil__cell--empty", **props)
    state = _oil_state(record)
    background, color = OIL_STATES.get(state, (NEUTRAL_TIER["bg"], NEUTRAL_TIER["text"]))
    detail = record["description"] if state in {"alert", "abnormal"} else None
    return html.Td([html.Strong(_state_name(state)), html.Div(detail, className="eh-oil__anomaly") if detail else None],
                   className="eh-oil__cell", style={"background": background, "color": color},
                   title=t("emin_view.oil_cell_title", reference=record["reference"] or "—"), **props)


def oil_top(report: dict, unit: str):
    view = report["units"].get(unit)
    if view is None:
        return None
    records = _oil_records(view)
    if not records:
        return empty_note(t("emin_view.no_records_unit"))
    cells, days = oil_matrix_data(records)
    latest = days[-1]
    hidden_days = days[:-OIL_VISIBLE_DATES] if len(days) > OIL_VISIBLE_DATES else []
    legend = html.Div([html.Span([html.Span(className="eh-swatch", style={"background": OIL_STATES[state][0]}),
                                  _state_name(state)], className="eh-legend__item") for state in OIL_STATES]
                      + [html.Span([html.Span(className="eh-swatch eh-swatch--dashed"), t("emin_view.oil_no_sample")],
                                   className="eh-legend__item")], className="eh-legend__items")
    head = html.Thead(html.Tr([
        html.Th(t("emin_beta.compartment"), scope="col"),
        *[html.Th(day_label(day), scope="col", **({"hidden": True, "data-eh-expandable": "oil-dates"}
                                                  if day in hidden_days else {})) for day in days],
        html.Th(t("emin_view.oil_change"), scope="col"),
    ]))
    rows = []
    for component, by_date in sorted(cells.items(), key=lambda item: -len(item[1])):
        rows.append(html.Tr([
            html.Th(component_label(component), scope="row"),
            *[_oil_cell(by_date.get(day), **({"hidden": True, "data-eh-expandable": "oil-dates"}
                                             if day in hidden_days else {})) for day in days],
            html.Td(_oil_change(by_date, latest), className="eh-oil__change"),
        ]))
    return html.Div([
        html.Div(legend, className="eh-oil__legend"),
        html.Div(html.Table([head, html.Tbody(rows)], className="eh-table eh-oil"), className="eh-table-wrap",
                 role="region", tabIndex=0, **{"aria-label": t("emin_view.oil_matrix_label")}),
        expander(t("emin_view.oil_earlier", count=len(hidden_days)), t("emin_view.oil_hide_earlier"), "oil-dates")
        if hidden_days else None,
    ])


def oil_support(report: dict, unit: str, only_alert: bool, week: Optional[str], requested_page: int):
    view = report["units"].get(unit, {"records": []})
    rows = [record for record in _oil_records(view)
            if (not week or record.get("week") == week) and (not only_alert or record["state"] != "normal")]
    if not rows:
        message = ("emin_view.no_alert_samples" if only_alert else
                   "emin_view.no_records_week" if week else "emin_view.no_records_unit")
        return empty_note(t(message)), 0, True, True, None
    page, at_start, at_end = _paging(len(rows), requested_page)
    chunk = rows[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    body = [html.Tr([
        html.Td(day_label(record["day"])), html.Td(component_label(record["component"])),
        html.Td(_condition_cell(record)), html.Td(record["description"] or "—"), html.Td(_reference_text(record)),
    ]) for record in chunk]
    table = html.Div(html.Table([
        html.Thead(html.Tr([html.Th(t(f"emin_view.oil_col_{name}"), scope="col") for name in (
            "date", "compartment", "condition", "anomaly", "reference")])),
        html.Tbody(body),
    ], className="eh-table"), className="eh-table-wrap", role="region", tabIndex=0,
        **{"aria-label": t("emin_beta.oil_table")})
    line = html.P(t("emin_beta.records_showing", start=page * PAGE_SIZE + 1, end=page * PAGE_SIZE + len(chunk),
                    total=len(rows)), className="eh-note", role="status")
    return [line, table], page, at_start, at_end, t("emin_view.oil_support_summary", count=len(rows))


def unit_week_options(report: dict, unit: str) -> list[tuple[str, str]]:
    """Weeks with any evidence for the unit, newest first: the choices of both "Semana de los registros" selects."""
    view = report["units"].get(unit)
    if not view:
        return []
    weeks = {record["week"] for record in view["records"] if record.get("week") and
             (record["category"] == "oil" or record["id"] in set(view.get("milestone_ids", [])))}
    return [(week, week_monday(week).isoformat()) for week in sorted(weeks, reverse=True)]

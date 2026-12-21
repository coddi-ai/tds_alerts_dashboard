"""Ranking por Jornada: the daily scores of one operating day, on the Flota tab.

Presentation only. The rows are the producer's: ``points`` is the daily score (0-65), never the cumulative
Puntos de Riesgo, and nothing is recomputed. A row with ``has_observation`` is **Observada**, one with
``estimated`` only is **Estimada**, and one with neither is **Sin evidencia**, even if ``points`` is 0.

One run per screen: the rows come from the ``daily_scores`` partition of the day only when it belongs to
the same run as the open package (the partition can be refreshed after publication, so it is read at every
render and never cached); otherwise the ``daily.json`` of the package is used.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Optional, Sequence

from dash import dcc, html

from dashboard.components.emin_ui import card, instant_label, number, unit_link
from src.data.emin_daily_scores import (
    ESTIMATED, NO_EVIDENCE, OBSERVED, DailyScoresError, read_daily_scores, row_status,
)
from src.i18n import t

logger = logging.getLogger(__name__)

STATUS_STYLE = {
    OBSERVED: {"background": "#dcfce7", "color": "#14532d", "borderColor": "#86efac"},
    ESTIMATED: {"background": "#e0e7ff", "color": "#312e81", "borderColor": "#a5b4fc"},
    NO_EVIDENCE: {"background": "#f1f5f9", "color": "#334155", "borderColor": "#cbd5e1"},
}
COLUMNS = ("rank", "unit", "status", "points", "alert_points", "event_points", "oil_points", "strongest_event")
DAY_SELECT_ID = "emin-daily-day"
BODY_ID = "emin-daily-body"


def package_days(daily_rows: Sequence[dict]) -> list[str]:
    """The operating days in the ``daily.json`` of the run, newest first."""
    return sorted({row["day"] for row in daily_rows}, reverse=True)


def default_day(days: Sequence[str], cutoff_day: Optional[str]) -> Optional[str]:
    """The operating day before the cut: the cut date of the Beta report (the last operating day it
    includes), or the latest listed day that is not after it."""
    if not days:
        return None
    if cutoff_day:
        eligible = [day for day in days if day <= cutoff_day]
        if eligible:
            return max(eligible)
    return max(days)


def day_options(days: Sequence[str]) -> list[dict]:
    weekdays = t("emin_view.weekday_abbreviations").split(",")
    return [{"label": f"{weekdays[date.fromisoformat(day).weekday()]} {date.fromisoformat(day).strftime('%d-%m-%Y')}",
             "value": day} for day in days]


def rows_for_day(bundle, day: str, data_root=None) -> tuple[list[dict], Optional[str], str]:
    """(rows, evidence_as_of, source) for one operating day.

    ``source`` is "partition" when the day's ``daily_scores`` object belongs to the open run and carries the
    same units, and "package" when the rows come from the run's ``daily.json``."""
    package_rows = [row for row in bundle.daily if row["day"] == day]
    package_evidence = (bundle.manifest.get("online") or {}).get("evidence_as_of")
    units = {row["unit"] for row in package_rows}
    if not units:
        return [], package_evidence, "package"
    try:
        scores = read_daily_scores(day, data_root, expected_run=bundle.run, expected_units=units)
    except DailyScoresError as exc:
        logger.info("EMIN daily view uses daily.json: run=%s day=%s reason=%s", bundle.run, day, exc)
        return package_rows, package_evidence, "package"
    return list(scores.rows), scores.evidence_as_of or package_evidence, "partition"


def status_chip(row: dict) -> html.Span:
    status = row_status(row)
    props = {"title": t("emin_view.daily_estimated_hint")} if status == ESTIMATED else {}
    return html.Span(t(f"emin_view.daily_{status}"), className="eh-chip", style=STATUS_STYLE[status],
                     **{"data-daily-status": status}, **props)


def _value(row: dict, field: str):
    value = row.get(field)
    return number(value) if field.endswith("points") else (value if value not in (None, "") else None)


def _cell(row: dict, field: str):
    status = row_status(row)
    if field == "unit":
        return html.Th(unit_link(row["unit"]), scope="row")
    if field == "status":
        return html.Td(status_chip(row))
    if field == "rank":
        return html.Td(f"#{row['rank']}" if row.get("rank") is not None else t("emin_view.not_available"))
    value = _value(row, field)
    if field == "strongest_event":
        return html.Td(value if value else "—", title=value or None)
    if field != "points" and status != OBSERVED:
        # The split into alerts, events and oil exists only for a day with observations; an estimate or a
        # day without evidence has no measured split, so a published 0 is not shown as one.
        return html.Td("—", className="eh-muted", title=t("emin_view.daily_no_split"))
    # An estimate or a day without evidence keeps its published score but reads as secondary.
    return html.Td(value, className="" if status == OBSERVED else "eh-muted")


def counts_line(rows: Sequence[dict]) -> str:
    counts = {OBSERVED: 0, ESTIMATED: 0, NO_EVIDENCE: 0}
    for row in rows:
        counts[row_status(row)] += 1
    return t("emin_view.daily_counts", observed=counts[OBSERVED], estimated=counts[ESTIMATED],
             none=counts[NO_EVIDENCE])


def daily_body(bundle, day: Optional[str], data_root=None):
    """The counts line, the evidence date and the table of one day (or the empty-day message)."""
    rows, evidence, _ = rows_for_day(bundle, day, data_root) if day else ([], None, "package")
    if not rows:
        return html.P(t("emin_view.daily_empty"), className="eh-empty", role="status")
    table = html.Div(html.Table([
        html.Thead(html.Tr([html.Th(t(f"emin_view.daily_col_{name}"), scope="col") for name in COLUMNS])),
        html.Tbody([html.Tr([_cell(row, name) for name in COLUMNS], **{"data-daily-unit": row["unit"]})
                    for row in rows]),
    ], className="eh-table eh-rank"), className="eh-table-wrap", role="region", tabIndex=0,
        **{"aria-label": t("emin_view.daily_table")})
    return html.Div([
        html.P(counts_line(rows), className="eh-daily__counts", role="status"),
        html.P(t("emin_view.daily_evidence_as_of", value=instant_label(evidence)), className="eh-note"),
        table,
        html.P(t("emin_view.daily_caption"), className="eh-note"),
    ])


def daily_card() -> html.Section:
    """The card shell: the day select and an empty body the callback fills."""
    select = html.Div([
        html.Label(t("emin_view.daily_select"), htmlFor=DAY_SELECT_ID, className="eh-label"),
        dcc.Dropdown(id=DAY_SELECT_ID, clearable=False, searchable=False, className="eh-select"),
    ], className="eh-ranking__filter")
    return card([dcc.Loading(html.Div(id=BODY_ID), type="circle")],
                title=t("emin_view.daily_title"), icon="fas fa-calendar-day", subtitle=t("emin_view.daily_subtitle"),
                aside=select, card_id="emin-history-daily")

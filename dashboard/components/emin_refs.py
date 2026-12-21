"""Resolution of the ids a Beta report points at, with a log line for each one that cannot be resolved.

The package refers to records by id (`milestone_ids`, `headline`, `example_id`, `finding_id`,
`recurring_interventions`, the `example_ids` of the weekly timeline). An id that does not resolve is left
out of the screen, never replaced by a guess, and is logged once per process with the run, the unit and the
id so the producer can be told. (`daily_ids`, `trend_ids` and `evidence_ids` are resolved by the reader in
`src/data/emin_historical.py`, which logs the same way.)

No Dash import: the same helpers serve views, tests and scripts.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

_LOGGED: set[tuple] = set()


def report_run(report: dict) -> str:
    """The run the report belongs to (set by the reader), or "unknown" for a report built by hand."""
    return str(report.get("_run") or "unknown")


def log_unresolved(run: str, unit: str, kind: str, record_id) -> None:
    key = (run, unit, kind, record_id)
    if key in _LOGGED:
        return
    _LOGGED.add(key)
    logger.warning("EMIN id not resolved, omitted from the screen: run=%s unit=%s kind=%s id=%s",
                   run, unit, kind, record_id)


def records_by_id(report: dict, unit: str) -> dict:
    return {record["id"]: record for record in (report.get("units", {}).get(unit) or {}).get("records", [])}


def resolve_record(report: dict, unit: str, record_id, kind: str, *, index: Optional[dict] = None) -> Optional[dict]:
    """The unit's record with that id, or ``None`` (logged) when there is none. ``None`` as an id is
    "nothing referenced" and is not an error."""
    if record_id is None:
        return None
    index = index if index is not None else records_by_id(report, unit)
    record = index.get(record_id)
    if record is None:
        log_unresolved(report_run(report), unit, kind, record_id)
    return record


def resolve_records(report: dict, unit: str, ids: Iterable, kind: str) -> list[dict]:
    index = records_by_id(report, unit)
    return [record for record in (resolve_record(report, unit, record_id, kind, index=index) for record_id in ids)
            if record is not None]


def audit_references(report: dict, unit: str) -> None:
    """Log every id of the unit's view that does not resolve to one of its records (logged once each)."""
    view = (report.get("units") or {}).get(unit)
    if not view:
        return
    index = records_by_id(report, unit)
    for kind in ("milestone_ids", "headline"):
        for record_id in view.get(kind) or []:
            resolve_record(report, unit, record_id, kind, index=index)
    for driver in view.get("score_drivers") or []:
        resolve_record(report, unit, driver.get("example_id"), "score_drivers.example_id", index=index)
    for group, record_id in (view.get("recurring_interventions") or {}).items():
        resolve_record(report, unit, record_id, "recurring_interventions", index=index)
    for group, record_id in (view.get("current_group_records") or {}).items():
        resolve_record(report, unit, record_id, "current_group_records", index=index)
    for week in view.get("timeline") or []:
        for record_id in week.get("example_ids") or []:
            resolve_record(report, unit, record_id, "timeline.example_ids", index=index)
    row = next((row for row in report.get("rows", []) if row.get("unit") == unit), None)
    finding = ((row or {}).get("scoring_review") or {}).get("finding_id")
    resolve_record(report, unit, finding, "finding_id", index=index)


def reset_log_for_tests() -> None:
    _LOGGED.clear()

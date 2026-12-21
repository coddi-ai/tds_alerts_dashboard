"""
Data side of the two fleet-history e-mails of EMIN: "Problemas críticos" (Monday) and "Evolución" (Thursday).

Requirement: ``documentation/mailing_spec_problemas_criticos_evolucion/spec_mailing_problemas_criticos_evolucion.md``.

Pure functions over what the pipeline publishes; nothing here sends, schedules or draws.

    :func:`load_day`      the rows of one operating day (``coddi.emin.daily-scores.v1``) as unit positions
    :func:`compare`       the baseline day against the reference day: abnormal units and their change label
    :func:`level_counts`  the four level counts of "Estado de la flota"

Where the two scatter axes come from (decision 1 of the requirement: "the same logic as the dashboard")
    * x, "Puntaje del corte" = the unit's published daily score of the operating day (``points``, 0-65). It is
      what the dashboard's "Ranking por Jornada" shows and what its scatter uses as x when the package has no
      ``condition_model`` (there, the average of the daily score of the cut week).
    * y, "Promedio histórico anterior" = ``beta_report.rows[].comparison.previous_average`` of the newest valid
      weekly package: the same published field the dashboard plots. The daily objects carry no historical
      average, so the SAME value is used for both days of the Thursday mail (the arrows are horizontal).
    * level and zone = ``shared.severity.classify_condition_level`` and ``shared.risk_thresholds.zone_of`` on the
      raw values, the very functions of the dashboard. The mail never hard-codes 10 or 29.
Nothing is recomputed: a missing value stays missing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Sequence
from zoneinfo import ZoneInfo

from shared.risk_thresholds import GREEN, RED, YELLOW, RiskThresholds, get_risk_thresholds, zone_of
from shared.severity import classify_condition_level
from src.data import emin_daily_scores as scores
from src.utils.logger import get_logger

logger = get_logger(__name__)

CRITICAL = "critical"
LEVEL_ORDER = ("clear", "monitor", "alert", "critical")  # Sin hallazgos < Seguimiento < Alerta < Crítico

# Change labels of the Thursday mail, in the order of the table.
NEW_CRITICAL, STILL_CRITICAL, LEFT_CRITICAL, WENT_UP, WENT_DOWN = (
    "new_critical", "still_critical", "left_critical", "went_up", "went_down")
CHANGE_ORDER = (NEW_CRITICAL, STILL_CRITICAL, LEFT_CRITICAL, WENT_UP, WENT_DOWN)


@dataclass(frozen=True)
class UnitPosition:
    """One unit on one operating day. ``x`` / ``y`` are ``None`` when the value is missing (never 0)."""

    unit: str
    status: str                       # observed | estimated | no_evidence
    x: Optional[float]                # Puntos de Riesgo: the daily score
    y: Optional[float]                # Promedio histórico anterior
    level: Optional[str]              # None without evidence or without a score
    zone: Optional[str]               # None unless both axes are there

    @property
    def has_score(self) -> bool:
        return self.status != scores.NO_EVIDENCE and self.x is not None

    @property
    def is_critical(self) -> bool:
        return self.level == CRITICAL

    @property
    def plottable(self) -> bool:
        return self.has_score and self.y is not None


@dataclass(frozen=True)
class FleetDay:
    day: str
    run: str
    evidence_as_of: Optional[str]
    positions: tuple[UnitPosition, ...]
    thresholds: RiskThresholds

    @property
    def scored(self) -> list[UnitPosition]:
        """Units with evidence and a score: the ones that have a level."""
        return [p for p in self.positions if p.has_score]

    @property
    def without_evidence(self) -> list[UnitPosition]:
        """Rows with no evidence or a missing (null) score: counted, never plotted or classified."""
        return [p for p in self.positions if not p.has_score]

    @property
    def critical(self) -> list[UnitPosition]:
        """Critical units, by Puntos de Riesgo descending and then Promedio histórico descending."""
        found = [p for p in self.positions if p.is_critical]
        return sorted(found, key=lambda p: (-p.x, -(p.y if p.y is not None else float("-inf")), p.unit))

    @property
    def plottable(self) -> list[UnitPosition]:
        return [p for p in self.positions if p.plottable]

    def by_unit(self) -> Dict[str, UnitPosition]:
        return {p.unit: p for p in self.positions}

    def zone_counts(self) -> Dict[str, int]:
        counts = {GREEN: 0, YELLOW: 0, RED: 0}
        for p in self.plottable:
            counts[p.zone] += 1
        return counts


SNAPSHOT_VERSION = 1
_STATUSES = (scores.OBSERVED, scores.ESTIMATED, scores.NO_EVIDENCE)


def snapshot_of(day: "FleetDay") -> dict:
    """What a mail showed for one operating day, as plain JSON for the send record: the day, the run, the limits in
    force and, per unit, its status and the two axes. The Thursday mail uses it as its baseline, so "before" is
    exactly what the Monday mail showed even if the daily object is rewritten afterwards."""
    return {"version": SNAPSHOT_VERSION, "day": day.day, "run": day.run, "evidence_as_of": day.evidence_as_of,
            "green_max": day.thresholds.green_max, "red_min": day.thresholds.red_min,
            "units": {p.unit: {"status": p.status, "x": p.x, "y": p.y} for p in day.positions}}


def day_from_snapshot(snapshot, expected_day: str, historical: Optional[Dict[str, float]] = None,
                      thresholds: Optional[RiskThresholds] = None) -> Optional["FleetDay"]:
    """The operating day rebuilt from a snapshot, or None when the snapshot cannot be trusted: wrong shape or version,
    another day, or limits that differ from ``thresholds`` (a level computed with other limits would not compare).

    The scores and statuses are the snapshot's; the Promedio histórico (y) is the current one in ``historical``, the
    same for both days of the Evolución mail, as the requirement says (a unit without one is not plotted)."""
    limits = thresholds or get_risk_thresholds()
    try:
        if (not isinstance(snapshot, dict) or snapshot.get("version") != SNAPSHOT_VERSION
                or snapshot.get("day") != expected_day or not isinstance(snapshot.get("units"), dict)
                or not snapshot["units"] or snapshot.get("green_max") != limits.green_max
                or snapshot.get("red_min") != limits.red_min):
            return None
        history = historical or {}
        positions = []
        for unit, entry in sorted(snapshot["units"].items()):
            status, x = entry["status"], _number(entry.get("x"))
            if status not in _STATUSES or (status == scores.NO_EVIDENCE and x is not None):
                return None
            y = _number(history.get(unit))
            level = classify_condition_level(x, limits.alert_min, limits.red_min) if x is not None else None
            zone = zone_of(x, y, limits) if x is not None and y is not None else None
            positions.append(UnitPosition(unit=str(unit), status=status, x=x, y=y, level=level, zone=zone))
        return FleetDay(day=expected_day, run=str(snapshot.get("run") or ""),
                        evidence_as_of=snapshot.get("evidence_as_of"), positions=tuple(positions), thresholds=limits)
    except (KeyError, TypeError, AttributeError):
        return None


def score_drift(kept: "FleetDay", current: "FleetDay") -> int:
    """Units whose status or score differ between two readings of the same operating day (an object rewritten after a
    mail used it)."""
    now = current.by_unit()
    return sum(1 for p in kept.positions
               if p.unit not in now or (p.status, p.x) != (now[p.unit].status, now[p.unit].x))


def _number(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return float(value)


def position_of(row: dict, y: Optional[float], thresholds: Optional[RiskThresholds] = None) -> UnitPosition:
    """One published row as a position. Level and zone come from the shared classifier and thresholds."""
    limits = thresholds or get_risk_thresholds()
    status = scores.row_status(row)
    x = _number(row.get("points")) if status != scores.NO_EVIDENCE else None
    level = classify_condition_level(x, limits.alert_min, limits.red_min) if x is not None else None
    zone = zone_of(x, y, limits) if x is not None and y is not None else None
    return UnitPosition(unit=str(row["unit"]), status=status, x=x, y=y, level=level, zone=zone)


def load_day(day: str, historical: Optional[Dict[str, float]] = None, data_root=None,
             thresholds: Optional[RiskThresholds] = None) -> FleetDay:
    """The operating day as positions. Raises the reader's errors (`DailyScoresNotFound`, `InvalidDailyScores`)."""
    published = scores.read_daily_scores(day, data_root)
    limits = thresholds or get_risk_thresholds()
    history = historical or {}
    positions = tuple(position_of(row, _number(history.get(str(row["unit"]))), limits) for row in published.rows)
    return FleetDay(day=published.day, run=published.run, evidence_as_of=published.evidence_as_of,
                    positions=positions, thresholds=limits)


# ---------------------------------------------------------------------------------------------------
# Level counts and comparison
# ---------------------------------------------------------------------------------------------------

def level_counts(day: FleetDay) -> Dict[str, int]:
    """Units per level (critical, alert, monitor, clear) among the units with a score."""
    counts = {level: 0 for level in ("critical", "alert", "monitor", "clear")}
    for p in day.scored:
        counts[p.level] += 1
    return counts


@dataclass(frozen=True)
class Change:
    """A unit that is abnormal between two days. ``before`` / ``after`` are its positions on each day."""

    unit: str
    label: str
    before: UnitPosition
    after: UnitPosition

    @property
    def delta(self) -> float:
        """Puntos de Riesgo of the reference day minus the baseline day."""
        return self.after.x - self.before.x

    @property
    def moved(self) -> bool:
        return (self.before.x, self.before.y) != (self.after.x, self.after.y)


@dataclass(frozen=True)
class Comparison:
    baseline: FleetDay
    reference: FleetDay
    changes: tuple[Change, ...]       # abnormal units, in the order of the table
    still_critical: int
    new_critical: int
    left_critical: int
    other_changes: int
    without_evidence: tuple[str, ...]  # units with no usable score on either day

    @property
    def abnormal_units(self) -> set[str]:
        return {c.unit for c in self.changes}


def change_label(before: UnitPosition, after: UnitPosition) -> Optional[str]:
    """The one label of a unit that has a score on both days, or None when it is not abnormal. Precedence:
    new critical, left critical, still critical, went up / went down (neither day critical)."""
    was, is_now = before.is_critical, after.is_critical
    if is_now and not was:
        return NEW_CRITICAL
    if was and not is_now:
        return LEFT_CRITICAL
    if was and is_now:
        return STILL_CRITICAL
    if before.level != after.level:
        return WENT_UP if LEVEL_ORDER.index(after.level) > LEVEL_ORDER.index(before.level) else WENT_DOWN
    return None


def compare(baseline: FleetDay, reference: FleetDay) -> Comparison:
    """Abnormal units between the two days: critical on either day, or level changed.

    A unit without a usable score on either day is not compared; it is returned in ``without_evidence``.
    """
    before, after = baseline.by_unit(), reference.by_unit()
    changes: List[Change] = []
    skipped: List[str] = []
    for unit in sorted(set(before) | set(after)):
        a, b = before.get(unit), after.get(unit)
        if a is None or b is None or not a.has_score or not b.has_score:
            skipped.append(unit)
            continue
        label = change_label(a, b)
        if label:
            changes.append(Change(unit, label, a, b))
    changes.sort(key=lambda c: (CHANGE_ORDER.index(c.label), -c.after.x, c.unit))
    counts = {label: sum(c.label == label for c in changes) for label in CHANGE_ORDER}
    return Comparison(
        baseline=baseline, reference=reference, changes=tuple(changes),
        still_critical=counts[STILL_CRITICAL], new_critical=counts[NEW_CRITICAL], left_critical=counts[LEFT_CRITICAL],
        other_changes=counts[WENT_UP] + counts[WENT_DOWN], without_evidence=tuple(skipped),
    )


# ---------------------------------------------------------------------------------------------------
# Formatting shared by the mails and the logs
# ---------------------------------------------------------------------------------------------------

def format_day(day: str) -> str:
    """``2026-12-08`` -> ``08-12-2026`` (the dashboard's date format)."""
    return date.fromisoformat(day).strftime("%d-%m-%Y")


def format_instant(value: Optional[str]) -> Optional[str]:
    """A package instant as Santiago time ``dd-mm-aaaa HH:MM``, as the dashboard formats it; None if unreadable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(ZoneInfo("America/Santiago")).strftime("%d-%m-%Y %H:%M")


def format_points(value: Optional[float], signed: bool = False) -> Optional[str]:
    """One decimal and a decimal comma; the sign (with the real minus) only when ``signed``. None stays None."""
    if value is None:
        return None
    rounded = round(value, 1)
    text = f"{abs(rounded):.1f}".replace(".", ",")
    if rounded < 0:
        return "−" + text
    return "+" + text if signed and rounded > 0 else text


# ---------------------------------------------------------------------------------------------------
# The historical average (y axis)
# ---------------------------------------------------------------------------------------------------

def historical_averages(select: Optional[Callable] = None) -> tuple[Dict[str, float], Optional[str]]:
    """``(unit -> Promedio histórico anterior, run)`` from the newest valid weekly package; ``({}, None)`` when none.

    Reads the published ``beta_report.rows[].comparison.previous_average`` only; a unit without one is absent
    (the mail then shows "No disponible" and does not plot it). Never raises.
    """
    try:
        if select is None:
            from src.data.emin_historical import select_emin_historical as select
        bundle = select().bundle
        report = bundle.beta_report
    except Exception as exc:  # noqa: BLE001 - a missing package must not stop the mail
        logger.warning("fleet mail: no weekly package for the historical average (%s)", type(exc).__name__)
        return {}, None
    if not report:
        logger.warning("fleet mail: the weekly package has no beta_report; the scatter has no vertical axis")
        return {}, getattr(bundle, "run", None)
    found = {}
    for row in report.get("rows", []):
        value = _number((row.get("comparison") or {}).get("previous_average"))
        if value is not None:
            found[str(row["unit"])] = value
    return found, bundle.run

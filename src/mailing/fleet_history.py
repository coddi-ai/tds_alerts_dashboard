"""
Data side of the two fleet-history e-mails of EMIN: "Problemas críticos" (Monday) and "Evolución" (Thursday).

Requirement: ``documentation/mailing_spec_problemas_criticos_evolucion/spec_mailing_problemas_criticos_evolucion.md``,
moved to the cumulative scale by ``documentation/historical_analysis/spec_historial_flota_condition_model_answers.md``.

Pure functions over what the pipeline publishes; nothing here sends, schedules or draws.

    :func:`day_from_package`  the reference day: ``condition_model.rows[]`` of the weekly package as unit positions
    :func:`compare`           the baseline day against the reference day: abnormal units and their change label
    :func:`level_counts`      the four level counts of "Estado de la flota"

Where the numbers come from (one scale, the cumulative one; nothing is recomputed or reclassified here)
    * x, "Puntos de Riesgo" = ``condition_model.rows[].current.points`` and the level = ``current.level``: the model's own
      classification, so a mail never disagrees with the dashboard.
    * y, "Promedio histórico anterior" = ``condition_model.rows[].previous_average``.
    * The zone lines come from ``condition_model.bands`` (``shared.risk_thresholds.from_condition_model``); the zone of
      a point is ``shared.risk_thresholds.zone_of``. The mail never hard-codes 10 or 29.
    * The daily objects (``daily_scores/``) are not read: they are on the daily scale, which has no bands.
A null value stays null: no points or no level is "Sin evidencia"; a level with no average is listed as "No disponible"
and not plotted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from shared.risk_thresholds import GREEN, RED, YELLOW, RiskThresholds, from_condition_model, zone_of
from src.utils.logger import get_logger

logger = get_logger(__name__)

CRITICAL = "critical"
LEVEL_ORDER = ("clear", "monitor", "alert", "critical")  # Sin hallazgos < Seguimiento < Alerta < Crítico

# Change labels of the Thursday mail, in the order of the table.
NEW_CRITICAL, STILL_CRITICAL, LEFT_CRITICAL, WENT_UP, WENT_DOWN = (
    "new_critical", "still_critical", "left_critical", "went_up", "went_down")
CHANGE_ORDER = (NEW_CRITICAL, STILL_CRITICAL, LEFT_CRITICAL, WENT_UP, WENT_DOWN)

# What the e-mail may ask of a source's freshness line, in this order (the dashboard's order too).
FRESHNESS_ORDER = ("alerts", "maintenance", "events", "hourmeter", "oil")


class ModelUnavailable(ValueError):
    """The package has no usable condition model for the day asked; the message says why."""


@dataclass(frozen=True)
class UnitPosition:
    """One unit on one day. ``x`` / ``y`` / ``level`` are ``None`` when the package publishes none (never 0)."""

    unit: str
    x: Optional[float]                # Puntos de Riesgo: current.points
    y: Optional[float]                # Promedio histórico anterior
    level: Optional[str]              # current.level, as published
    zone: Optional[str]               # None unless the unit is plottable

    @property
    def has_score(self) -> bool:
        """With a value and a level. Otherwise the unit is "Sin evidencia" (counted, never plotted)."""
        return self.x is not None and self.level is not None

    @property
    def is_critical(self) -> bool:
        return self.level == CRITICAL

    @property
    def plottable(self) -> bool:
        return self.has_score and self.y is not None


@dataclass(frozen=True)
class FleetDay:
    """The fleet on one cut. ``day`` is the cut (``beta_report.cutoff.cutoff``)."""

    day: str
    run: str
    evidence_as_of: Optional[str]
    positions: tuple[UnitPosition, ...]
    thresholds: RiskThresholds
    published_at: Optional[str] = None
    complete: Optional[bool] = None                 # cutoff.complete: False = "Semana parcial"
    source_freshness: Optional[dict] = None         # condition_model.source_freshness as published
    with_average: bool = True                       # False when the y axis is not known (the recent_cutoffs fallback)
    recent: Dict[str, Dict[str, tuple]] = field(default_factory=dict)   # unit -> day -> (points, level)

    @property
    def scored(self) -> list[UnitPosition]:
        """Units with points and a level."""
        return [p for p in self.positions if p.has_score]

    @property
    def without_evidence(self) -> list[UnitPosition]:
        """Units with null points or level: counted, never plotted or classified."""
        return [p for p in self.positions if not p.has_score]

    @property
    def critical(self) -> list[UnitPosition]:
        """Critical units, by Puntos de Riesgo descending and then Promedio histórico descending."""
        found = [p for p in self.positions if p.is_critical and p.x is not None]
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


def _number(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return float(value)


def _level(value) -> Optional[str]:
    return value if value in LEVEL_ORDER else None


def _position(row: dict, limits: RiskThresholds) -> UnitPosition:
    current = row.get("current") if isinstance(row.get("current"), dict) else {}
    x, level, y = _number(current.get("points")), _level(current.get("level")), _number(row.get("previous_average"))
    plottable = x is not None and level is not None and y is not None
    return UnitPosition(unit=str(row["unit"]), x=x, y=y, level=level, zone=zone_of(x, y, limits) if plottable else None)


def _recent_of(row: dict) -> Dict[str, tuple]:
    """``recent_cutoffs`` of a row as ``day -> (points, level)``; a null or unreadable entry is simply absent."""
    found = {}
    entries = row.get("recent_cutoffs")
    for entry in entries if isinstance(entries, list) else ():
        if isinstance(entry, dict) and isinstance(entry.get("day"), str):
            found[entry["day"]] = (_number(entry.get("points")), _level(entry.get("level")))
    return found


def day_from_package(bundle) -> FleetDay:
    """The reference day from a weekly package (``EminHistoricalBundle``), by the model's own fields.

    Raises :class:`ModelUnavailable` when the package has no valid Beta block or no valid condition model (the
    dashboard's loader drops a model that fails its checks, so a model that is there has passed them)."""
    report = bundle.beta_report
    if not report:
        raise ModelUnavailable(f"el paquete no tiene un informe Beta válido ({bundle.beta_error or 'sin informe'})")
    model = report.get("condition_model")
    if not isinstance(model, dict) or not isinstance(model.get("rows"), list):
        raise ModelUnavailable("el paquete no tiene un modelo de condiciones válido")
    cut = (report.get("cutoff") or {}).get("cutoff")
    if not isinstance(cut, str):
        raise ModelUnavailable("el paquete no declara el corte")
    limits = from_condition_model(model)
    rows = [row for row in model["rows"] if isinstance(row, dict) and row.get("unit") is not None]
    freshness = model.get("source_freshness") if isinstance(model.get("source_freshness"), dict) else None
    return FleetDay(
        day=cut, run=bundle.run, evidence_as_of=(report.get("_online") or {}).get("evidence_as_of"),
        positions=tuple(_position(row, limits) for row in rows), thresholds=limits,
        published_at=(bundle.pointer or {}).get("published_at"), complete=(report.get("cutoff") or {}).get("complete"),
        source_freshness=freshness, recent={str(row["unit"]): _recent_of(row) for row in rows})


# ---------------------------------------------------------------------------------------------------
# What a Monday mail showed (the baseline of that week's Thursday mail)
# ---------------------------------------------------------------------------------------------------

SNAPSHOT_VERSION = 2


def snapshot_of(day: "FleetDay") -> dict:
    """What a mail showed for its cut, as plain JSON for the send record: the cut, the run and its dates, the freshness of
    the sources and, per unit, its points, level and previous average. The Thursday mail uses it as its baseline, so
    "before" is exactly what the Monday mail showed even if the package is republished afterwards."""
    return {"version": SNAPSHOT_VERSION, "cut": day.day, "run": day.run, "published_at": day.published_at,
            "evidence_as_of": day.evidence_as_of, "source_freshness": day.source_freshness,
            "green_max": day.thresholds.green_max, "red_min": day.thresholds.red_min,
            "units": {p.unit: {"points": p.x, "level": p.level, "previous_average": p.y} for p in day.positions}}


def day_from_snapshot(snapshot, expected_day: str) -> Optional["FleetDay"]:
    """The day rebuilt from a snapshot, or None when it cannot be trusted: wrong shape or version, or another cut."""
    try:
        if (not isinstance(snapshot, dict) or snapshot.get("version") != SNAPSHOT_VERSION
                or snapshot.get("cut") != expected_day or not isinstance(snapshot.get("units"), dict)
                or not snapshot["units"]):
            return None
        limits = RiskThresholds(green_max=snapshot["green_max"], red_min=snapshot["red_min"])
        positions = []
        for unit, entry in sorted(snapshot["units"].items()):
            x, level, y = _number(entry.get("points")), _level(entry.get("level")), _number(entry.get("previous_average"))
            plottable = x is not None and level is not None and y is not None
            positions.append(UnitPosition(str(unit), x, y, level, zone_of(x, y, limits) if plottable else None))
        return FleetDay(day=expected_day, run=str(snapshot.get("run") or ""), evidence_as_of=snapshot.get("evidence_as_of"),
                        positions=tuple(positions), thresholds=limits, published_at=snapshot.get("published_at"),
                        source_freshness=snapshot.get("source_freshness"))
    except (KeyError, TypeError, AttributeError, ValueError):
        return None


def day_from_recent_cutoffs(reference: "FleetDay", baseline_day: str) -> Optional["FleetDay"]:
    """The baseline day read from the reference run's ``recent_cutoffs`` (points and level only: there is no average, so
    ``with_average`` is False and the chart shows no previous position). None when no unit has an entry for that day."""
    positions, found = [], False
    for p in reference.positions:
        points, level = reference.recent.get(p.unit, {}).get(baseline_day, (None, None))
        found = found or (points is not None and level is not None)
        positions.append(UnitPosition(p.unit, points, None, level, None))
    if not found:
        return None
    return FleetDay(day=baseline_day, run=reference.run, evidence_as_of=reference.evidence_as_of,
                    positions=tuple(positions), thresholds=reference.thresholds, published_at=reference.published_at,
                    with_average=False)


def baseline_drift(kept: "FleetDay", reference: "FleetDay") -> int:
    """Units whose points or level in ``kept`` (what the Monday mail showed) differ from the reference run's
    ``recent_cutoffs`` entry for that day. A unit with no entry is compared as "no value". Informative only."""
    return sum(1 for p in kept.positions
               if reference.recent.get(p.unit, {}).get(kept.day, (None, None)) != (p.x, p.level))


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

    @property
    def previous_position_available(self) -> bool:
        """False when the baseline has no Promedio histórico anterior (the recent_cutoffs fallback)."""
        return self.baseline.with_average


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


def freshness_entries(day: "FleetDay") -> list[dict]:
    """``[{source, last_record, old}]`` for the sources the run publishes, in the dashboard's order. A source the package
    lists with no last record comes with ``last_record`` None; one it does not list is left out."""
    sources = (day.source_freshness or {}).get("sources")
    if not isinstance(sources, dict):
        return []
    entries = []
    for name in (*FRESHNESS_ORDER, *sorted(set(sources) - set(FRESHNESS_ORDER))):
        entry = sources.get(name)
        if isinstance(entry, dict):
            last = entry.get("last_record")
            entries.append({"source": name, "last_record": last if isinstance(last, str) else None,
                            "old": entry.get("old") is True})
    return entries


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

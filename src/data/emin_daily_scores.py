"""Reader of the EMIN daily-scores objects (`coddi.emin.daily-scores.v1`).

The producer stores one object per Santiago operating day at
``fleet_history/golden/emin/daily_scores/day=YYYY-MM-DD/scores.json`` with ``day``, ``cutoff``, ``run``,
``evidence_as_of`` and ``scores`` (one row per unit). This module returns those rows exactly as published.

It does not depend on the UI framework, so the "Ranking por Jornada" view and the scheduled e-mails use the
same function. It never recomputes a score: ``points`` is the daily score (0-65) and a ``null`` stays
``None`` (missing, never 0).

A partition can be updated after it is published (D+1 alerts), so nothing here is cached: every call reads
the file as synced. A caller that mixes a partition with a weekly package passes ``expected_run`` and gets a
`DailyScoresRunMismatch` when the runs differ.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Optional

from src.data.catalog import dashboard_data_root

CONTRACT = "coddi.emin.daily-scores.v1"
OBSERVED, ESTIMATED, NO_EVIDENCE = "observed", "estimated", "no_evidence"

_DAY_FOLDER = re.compile(r"^day=([0-9]{4}-[0-9]{2}-[0-9]{2})$")
_RUN_PATTERN = re.compile(r"^[0-9]{8}T[0-9]{4}[+-][0-9]{4}-[0-9a-f]{64}$")
_NUMERIC_FIELDS = ("points", "alert_points", "event_points", "oil_points", "alerts", "events", "health_events",
                   "oil_samples", "stops", "reference_days", "rank")


class DailyScoresError(ValueError):
    """Base class of every problem found while reading a daily-scores object."""


class DailyScoresNotFound(DailyScoresError, FileNotFoundError):
    """The operating day has no object in the synced tree."""


class InvalidDailyScores(DailyScoresError):
    """The object is unreadable or does not match `coddi.emin.daily-scores.v1`."""


class DailyScoresRunMismatch(DailyScoresError):
    """The object belongs to another run than the one the caller requires."""


@dataclass(frozen=True)
class DailyScores:
    """One operating day. ``rows`` keep the published order and every published field."""

    day: str
    cutoff: str
    run: str
    evidence_as_of: Optional[str]
    rows: tuple[dict[str, Any], ...]

    def counts(self) -> dict[str, int]:
        """Rows per status: observed, estimated and without evidence (the three add up to ``len(rows)``)."""
        counts = {OBSERVED: 0, ESTIMATED: 0, NO_EVIDENCE: 0}
        for row in self.rows:
            counts[row_status(row)] += 1
        return counts


def row_status(row: dict) -> str:
    """Observed when ``has_observation`` is true (even if ``estimated`` is also true); estimated when only
    ``estimated`` is true; otherwise no evidence, even if ``points`` is 0."""
    if row.get("has_observation") is True:
        return OBSERVED
    if row.get("estimated") is True:
        return ESTIMATED
    return NO_EVIDENCE


def daily_scores_root(data_root: str | Path | None = None) -> Path:
    return dashboard_data_root(data_root) / "fleet_history" / "golden" / "emin" / "daily_scores"


def _valid_day(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("The operating day must be YYYY-MM-DD")
    date.fromisoformat(value)  # raises ValueError for an impossible date
    return value


def list_available_days(data_root: str | Path | None = None) -> list[str]:
    """Operating days that have a ``scores.json`` in the synced tree, oldest first."""
    root = daily_scores_root(data_root)
    try:
        folders = list(root.iterdir())
    except OSError:
        return []
    days = []
    for folder in folders:
        match = _DAY_FOLDER.fullmatch(folder.name)
        if not match or not (folder / "scores.json").is_file():
            continue
        try:
            days.append(_valid_day(match.group(1)))
        except ValueError:
            continue
    return sorted(days)


def read_daily_scores(
    day: str,
    data_root: str | Path | None = None,
    *,
    expected_run: Optional[str] = None,
    expected_units: Optional[Iterable[str]] = None,
) -> DailyScores:
    """The rows of one operating day plus ``day``, ``cutoff``, ``run`` and ``evidence_as_of``.

    Raises `DailyScoresNotFound` when the day has no object, `InvalidDailyScores` when it does not match the
    contract or the unit set, and `DailyScoresRunMismatch` when ``expected_run`` is given and differs.
    """
    try:
        day = _valid_day(day)
    except ValueError as exc:
        raise InvalidDailyScores(str(exc)) from None
    path = daily_scores_root(data_root) / f"day={day}" / "scores.json"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise DailyScoresNotFound(f"No hay puntajes diarios para {day}") from None
    except OSError as exc:
        raise InvalidDailyScores(f"No se puede leer los puntajes diarios de {day}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidDailyScores(f"Los puntajes diarios de {day} no son un JSON válido") from exc
    return parse_daily_scores(payload, day, expected_run=expected_run, expected_units=expected_units)


def parse_daily_scores(
    payload: Any,
    day: str,
    *,
    expected_run: Optional[str] = None,
    expected_units: Optional[Iterable[str]] = None,
) -> DailyScores:
    """Validate an already-loaded object (the reader and the tests share this path)."""
    if not isinstance(payload, dict) or payload.get("contract") != CONTRACT:
        raise InvalidDailyScores(f"El contrato de los puntajes diarios de {day} no es {CONTRACT}")
    run, cutoff, evidence_as_of = payload.get("run"), payload.get("cutoff"), payload.get("evidence_as_of")
    if payload.get("day") != day:
        raise InvalidDailyScores(f"El objeto declara la jornada {payload.get('day')!r}, no {day}")
    if not isinstance(run, str) or not _RUN_PATTERN.fullmatch(run):
        raise InvalidDailyScores(f"El identificador de corrida de {day} no es válido")
    if not isinstance(cutoff, str) or not cutoff:
        raise InvalidDailyScores(f"Falta el corte en los puntajes diarios de {day}")
    if evidence_as_of is not None and not isinstance(evidence_as_of, str):
        raise InvalidDailyScores(f"La vigencia de la evidencia de {day} no es válida")
    scores = payload.get("scores")
    if not isinstance(scores, list):
        raise InvalidDailyScores(f"Los puntajes de {day} no son una lista")
    units: list[str] = []
    for row in scores:
        if not isinstance(row, dict) or not isinstance(row.get("unit"), str) or not row["unit"]:
            raise InvalidDailyScores(f"Una fila de {day} no declara su equipo")
        if row.get("day") not in (None, day):
            raise InvalidDailyScores(f"Una fila de {day} declara otra jornada")
        if not isinstance(row.get("has_observation"), bool) or not isinstance(row.get("estimated"), bool):
            raise InvalidDailyScores(f"Una fila de {day} no declara has_observation y estimated")
        for field in _NUMERIC_FIELDS:
            value = row.get(field)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                raise InvalidDailyScores(f"El campo {field} de {day} no es numérico")
        units.append(row["unit"])
    if len(set(units)) != len(units):
        raise InvalidDailyScores(f"Los puntajes de {day} repiten equipos")
    if expected_units is not None and set(units) != set(expected_units):
        raise InvalidDailyScores(f"Los equipos de {day} no coinciden con los esperados")
    if expected_run is not None and run != expected_run:
        raise DailyScoresRunMismatch(f"La jornada {day} pertenece a la corrida {run}, no a {expected_run}")
    return DailyScores(day=day, cutoff=cutoff, run=run, evidence_as_of=evidence_as_of, rows=tuple(scores))

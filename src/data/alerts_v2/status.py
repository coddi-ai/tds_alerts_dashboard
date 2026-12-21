"""The two technique badges of a V2 alert: ``Telemetría: …`` and ``Aceite: última muestra: …``.

Pure rules, no I/O: the caller (``detail.py``) reads the tables and passes rows in. Nothing here
recalculates an alert's type or severity; severity is only read, to stop the page from contradicting
the alert it is describing (spec 2, change 7).

States are language-free codes (the page translates them): ``NORMAL``, ``ALERT``, ``ABNORMAL``,
``NO_DATA`` ("Sin datos" / "Sin muestra" for oil) and ``NOT_APPLICABLE`` ("No aplica").

Telemetry
---------
1. Base: the ``component_status`` row of the alert's day for the unit, component and position:
   ``NORMAL`` -> Normal, ``WARNING`` -> Alerta, ``ABNORMAL`` -> Anormal, ``INSUFFICIENT_DATA`` or no
   row -> Sin datos.
2. Telemetry trigger and the base says Normal / Sin datos: the alert's severity decides
   (``HIGH`` -> Anormal, anything else -> Alerta). The table and the alert can disagree because they
   use different rule versions; an alert that fired can never read as Normal on its own page.
3. Oil trigger with telemetry corroboration: the worst status on the days of the ``CORROBORATION``
   evidence; Normal / Sin datos there still reads Alerta, because the alert records corroboration.
4. A Normal that rests only on events (``evidence_basis = EVENTS``) reads "Normal · solo eventos".
5. Data after the alert never changes the badge: ``later`` carries the newest status after the alert
   day for a separate "Información posterior" note.

Oil
---
The sample shown decides: its ``report_status`` (Normal / Alerta / Anormal), or Sin muestra. A sample
reported after the alert goes to ``later``, never into the badge.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional, Sequence

import pandas as pd

TELEMETRY = "TELEMETRY"
OIL = "OIL"

NORMAL = "NORMAL"
ALERT = "ALERT"
ABNORMAL = "ABNORMAL"
NO_DATA = "NO_DATA"
NOT_APPLICABLE = "NOT_APPLICABLE"

_RANK = {NO_DATA: 0, NORMAL: 1, ALERT: 2, ABNORMAL: 3}

_FROM_COMPONENT_STATUS = {"NORMAL": NORMAL, "WARNING": ALERT, "ABNORMAL": ABNORMAL}
_FROM_OIL_STATUS = {"normal": NORMAL, "alerta": ALERT, "marginal": ALERT, "anormal": ABNORMAL,
                    "condenatorio": ABNORMAL, "critico": ABNORMAL, "crítico": ABNORMAL}
_HIGH_SEVERITIES = {"HIGH", "CRITICAL"}


@dataclass(frozen=True)
class Later:
    """Information dated after the alert: shown as a note, never in the badge."""

    when: Optional[pd.Timestamp]
    state: str
    sample: Optional[str] = None


@dataclass(frozen=True)
class Badge:
    technique: str                       # TELEMETRY / OIL
    state: str
    is_trigger: bool = False
    only_events: bool = False            # "Normal · solo eventos"
    basis: str = ""                      # which rule decided: component_status / severity / corroboration / sample
    later: Optional[Later] = None


def _missing(value: Any) -> bool:
    return value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)) or not str(value).strip()


def from_component_status(value: Any) -> str:
    """``NORMAL`` / ``WARNING`` / ``ABNORMAL`` -> state; anything else (``INSUFFICIENT_DATA``, empty) is Sin datos."""
    return _FROM_COMPONENT_STATUS.get(str(value).strip().upper(), NO_DATA) if not _missing(value) else NO_DATA


def from_oil_status(value: Any) -> str:
    return _FROM_OIL_STATUS.get(str(value).strip().casefold(), NO_DATA) if not _missing(value) else NO_DATA


def worst(states: Iterable[str]) -> str:
    """The worst of several states (Sin datos is the weakest; no state at all is Sin datos)."""
    states = [state for state in states if state in _RANK]
    return max(states, key=_RANK.__getitem__) if states else NO_DATA


def is_high(severity: Any) -> bool:
    return not _missing(severity) and str(severity).strip().upper() in _HIGH_SEVERITIES


def status_on(rows: Optional[pd.DataFrame], day: Any) -> Optional[pd.Series]:
    """The ``component_status`` row of ``day`` (None when there is none)."""
    if rows is None or rows.empty or _missing(day):
        return None
    wanted = pd.Timestamp(day).normalize()
    match = rows[pd.to_datetime(rows["date"]).dt.normalize().eq(wanted)]
    return None if match.empty else match.iloc[-1]


def later_status(rows: Optional[pd.DataFrame], alert_day: Any) -> Optional[Later]:
    """The newest status row after the alert's day, for the "Información posterior" note.

    Rows without a usable status (``INSUFFICIENT_DATA``) are skipped: a day the pipeline could not
    judge says nothing, and the note must not announce "Sin datos" as if it were a finding.
    """
    if rows is None or rows.empty or _missing(alert_day):
        return None
    after = rows[pd.to_datetime(rows["date"]).dt.normalize().gt(pd.Timestamp(alert_day).normalize())]
    after = after[after["status"].astype(str).str.upper().isin(_FROM_COMPONENT_STATUS)]
    if after.empty:
        return None
    last = after.sort_values("date").iloc[-1]
    return Later(when=pd.Timestamp(last["date"]), state=from_component_status(last["status"]))


def telemetry_badge(
    *,
    trigger_source: Any,
    severity: Any,
    status_rows: Optional[pd.DataFrame],
    alert_day: Any,
    corroborated: bool = False,
    corroboration_days: Sequence[Any] = (),
    applicable: bool = True,
    later_rows: Optional[pd.DataFrame] = None,
) -> Badge:
    """The telemetry badge (rules in the module docstring)."""
    is_trigger = str(trigger_source or "").strip().upper() == TELEMETRY
    if not applicable:
        return Badge(TELEMETRY, NOT_APPLICABLE, is_trigger=is_trigger, basis="not_applicable")

    row = status_on(status_rows, alert_day)
    state = from_component_status(None if row is None else row.get("status"))
    basis = "component_status"
    only_events = (
        state == NORMAL and row is not None and str(row.get("evidence_basis") or "").strip().upper() == "EVENTS"
    )

    if is_trigger:
        if state in (NORMAL, NO_DATA):
            state = ABNORMAL if is_high(severity) else ALERT
            basis, only_events = "severity", False
    elif corroborated and corroboration_days:
        states = []
        events_only = True
        for day in corroboration_days:
            day_row = status_on(status_rows, day)
            states.append(from_component_status(None if day_row is None else day_row.get("status")))
            if day_row is None or str(day_row.get("evidence_basis") or "").strip().upper() != "EVENTS":
                events_only = False
        state = worst(states)
        basis = "corroboration"
        only_events = state == NORMAL and events_only
        if state in (NORMAL, NO_DATA):
            state, basis, only_events = ALERT, "corroboration", False
    elif corroborated:
        # Corroborated but with no dated evidence to look at: the alert says telemetry confirmed it.
        if state in (NORMAL, NO_DATA):
            state, basis, only_events = ALERT, "corroboration", False

    return Badge(TELEMETRY, state, is_trigger=is_trigger, only_events=only_events, basis=basis,
                 later=later_status(later_rows if later_rows is not None else status_rows, alert_day))


def oil_badge(
    *,
    sample: Optional[pd.Series],
    is_trigger: bool,
    applicable: bool = True,
    newer: Optional[pd.Series] = None,
) -> Badge:
    """The oil badge: the status of the sample shown, Sin muestra, or No aplica."""
    if not applicable:
        return Badge(OIL, NOT_APPLICABLE, is_trigger=is_trigger, basis="not_applicable")
    later = None
    if newer is not None:
        number = newer.get("sampleNumber")
        later = Later(
            when=pd.Timestamp(newer.get("reportDate")) if not _missing(newer.get("reportDate")) else None,
            state=from_oil_status(newer.get("report_status")),
            sample=None if _missing(number) else str(number).strip(),
        )
    if sample is None:
        return Badge(OIL, NO_DATA, is_trigger=is_trigger, basis="sample", later=later)
    return Badge(OIL, from_oil_status(sample.get("report_status")), is_trigger=is_trigger, basis="sample", later=later)

"""Monitoreo > Operación y rendimiento: the unit's alerts of the week (cross with Monitoreo > Alertas).

The unit's view lists the alerts the unit raised in the selected week, so a possible cause can be read
next to what the alert pipeline already flagged, and each alert opens in Alertas > Vista Detallada.

Two things have to agree for that:

- the week: an OP-PE week is an ISO week in Chile time (Monday 00:00 to Sunday 24:00), alert
  timestamps are UTC-naive, so the bounds go through the same `to_utc_naive` the alerts module uses;
- the unit: the sources do not spell it the same way. Capstone writes ``CA-81`` in both; CDA writes
  ``09`` in OP-PE and ``T_9`` in the alerts. Both reduce to (prefix, number): the same prefix and
  number match, and a bare number (OP-PE's CDA units) matches that number with any prefix, since a
  client's trucks share one numbering.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Optional, Tuple

import pandas as pd

from src.utils.date_utils import to_utc_naive
from src.utils.logger import get_logger

logger = get_logger(__name__)

CHILE_TZ = "America/Santiago"
_UNIT_RE = re.compile(r"^([A-Z]*)[\s\-_]*0*(\d+)$")


def unit_key(value) -> Optional[Tuple[str, str]]:
    """(prefix, number) of a unit id: ``T_09``, ``T-9`` and ``T9`` -> ("T", "9"); ``09`` -> ("", "9").
    An id that is not letters plus a number keeps its whole text as the prefix."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    match = _UNIT_RE.match(text)
    if match:
        return match.group(1), str(int(match.group(2)))
    return re.sub(r"[\s\-_]+", "", text), ""


def same_unit(op_unit, alert_unit) -> bool:
    """Whether an OP-PE unit and an alert's UnitId are the same truck (see the module docstring)."""
    mine, theirs = unit_key(op_unit), unit_key(alert_unit)
    if mine is None or theirs is None:
        return False
    if mine == theirs:
        return True
    return mine[0] == "" and mine[1] != "" and mine[1] == theirs[1]


def week_bounds_utc(monday: date, sunday: date) -> Tuple[pd.Timestamp, pd.Timestamp]:
    """[Monday 00:00, the next Monday 00:00) in Chile time, as UTC-naive instants."""
    start = to_utc_naive(pd.Timestamp(monday), source_tz=CHILE_TZ)
    end = to_utc_naive(pd.Timestamp(sunday + timedelta(days=1)), source_tz=CHILE_TZ)
    return start, end


def unit_week_alerts(client: Optional[str], monday: date, sunday: date, unit: Optional[str]) -> pd.DataFrame:
    """The unit's alerts of the week (normalized alert rows, newest first); empty when there are none,
    when the client has no alerts or they cannot be read."""
    if not client or not unit:
        return pd.DataFrame()
    from src.data.loaders import load_alerts_for_scope     # the loaders read settings: imported on use

    try:
        alerts = load_alerts_for_scope(client, start_date=monday, end_date=sunday)
    except Exception:
        logger.exception("Operación y rendimiento: could not read the alerts of %s for %s", client, monday)
        return pd.DataFrame()
    if alerts is None or alerts.empty or "UnitId" not in alerts.columns:
        return pd.DataFrame()
    alerts = alerts[alerts["UnitId"].map(lambda u: same_unit(unit, u))]
    if "Timestamp" in alerts.columns:
        start, end = week_bounds_utc(monday, sunday)
        stamps = to_utc_naive(alerts["Timestamp"])
        if not (pd.isna(start) or pd.isna(end)):
            alerts = alerts[(stamps >= start) & (stamps < end)]
        alerts = alerts.sort_values("Timestamp", ascending=False)
    return alerts.reset_index(drop=True)

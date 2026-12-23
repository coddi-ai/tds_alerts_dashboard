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
from collections import Counter
from datetime import date, timedelta
from typing import Dict, Iterable, Optional, Tuple

import pandas as pd

from src.utils.date_utils import to_utc_naive
from src.utils.logger import get_logger

logger = get_logger(__name__)

CHILE_TZ = "America/Santiago"

# State of a truck by the alerts it raised in the days up to the end of the selected week (fleet scatter):
# 0-1 normal, 2-5 some, more than 5 abnormal.
ALERT_WINDOW_DAYS = 14
ALERTS_NORMAL, ALERTS_SOME, ALERTS_ABNORMAL = "normal", "algunas", "anormal"
ALERT_STATES = (ALERTS_NORMAL, ALERTS_SOME, ALERTS_ABNORMAL)
MAX_ALERTS_NORMAL, MAX_ALERTS_SOME = 1, 5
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


def alert_state(count: int) -> str:
    """0-1 alerts: normal; 2-5: some; more than 5: abnormal."""
    if count <= MAX_ALERTS_NORMAL:
        return ALERTS_NORMAL
    return ALERTS_SOME if count <= MAX_ALERTS_SOME else ALERTS_ABNORMAL


def alert_window(sunday: date, days: int = ALERT_WINDOW_DAYS) -> Tuple[date, date]:
    """First and last day (Chile) of the `days` days that end with the selected week."""
    return sunday - timedelta(days=days - 1), sunday


def alerts_until(client: Optional[str]) -> Optional[date]:
    """Sunday (UTC week, like the partitions) of the last week with alerts, or None when it is not known. After it
    a truck without alerts is not known to be quiet: the client's alerts may simply not have arrived."""
    if not client:
        return None
    from src.data.loaders import latest_alert_timestamp     # see unit_week_alerts

    try:
        newest = latest_alert_timestamp(client)
    except Exception:
        logger.exception("Operación y rendimiento: could not read the newest alert of %s", client)
        return None
    if newest is None or pd.isna(newest):
        return None
    return (newest + pd.Timedelta(days=6 - newest.weekday())).date()


def fleet_alert_counts(client: Optional[str], sunday: date, units: Iterable[str],
                       days: int = ALERT_WINDOW_DAYS) -> Optional[Dict[str, int]]:
    """Alerts each unit raised in the `days` days up to `sunday` (0 when it raised none). None when the client
    has no alerts at all, they end before those days or they cannot be read: "no alerts" and "not known" must not look the same. For the
    same reason a unit whose alerts this viewer may not see (src/data/unit_filter.py) is left out, not 0."""
    if not client:
        return None
    from src.data import unit_filter
    from src.data.loaders import client_has_alert_partitions, load_alerts_for_scope     # see unit_week_alerts

    units = unit_filter.filter_units(units, client)
    first, last = alert_window(sunday, days)
    try:
        if not client_has_alert_partitions(client):
            return None
        until = alerts_until(client)
        if until is not None and until < first:
            return None
        alerts = load_alerts_for_scope(client, start_date=first, end_date=last)
    except Exception:
        logger.exception("Operación y rendimiento: could not read the alerts of %s up to %s", client, sunday)
        return None
    if alerts is None or alerts.empty or not {"UnitId", "Timestamp"} <= set(alerts.columns):
        return {unit: 0 for unit in units}
    start, end = week_bounds_utc(first, last)
    stamps = to_utc_naive(alerts["Timestamp"])
    seen = Counter(alerts.loc[(stamps >= start) & (stamps < end), "UnitId"])
    return {unit: sum(n for theirs, n in seen.items() if same_unit(unit, theirs)) for unit in units}

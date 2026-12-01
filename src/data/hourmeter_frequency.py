"""Stage 2 of the hour-meter pipeline: hours operated since each component's last oil sample.

Input: the cleaned daily hour meter (Stage 1, ``hourmeter_cleaning``) and the client's oil
``classified.parquet``. Output: one row per unit + component with the last sample date, the hours the
machine operated since it, and the historical averages between samples - facts only. The Panel de
Frecuencia reads this file; intervals, mapping and thresholds live in the dashboard, never here.

How the hours are obtained (``hoursSource``):

* ``meter``: the last sample date is inside the unit's hour-meter history. ``hourmeterAtSample`` is the
  reading of that day, or a linear interpolation by date between the nearest earlier and later readings
  of the same epoch; ``hoursSince = hourmeterNow - hourmeterAtSample``.
* ``oil_report``: the last sample is older than the first reading of the unit, so the oil report's own
  ``machineHours`` stands in for it - accepted only if the result is between 0 and 24 x ``daysSince``.
* neither (``hoursQuality`` = ``sin_dato``, hours null): the unit has no hour meter, an epoch change (a
  meter reset) lies between the sample date and now, or the oil fallback failed its range check.

``hoursQuality`` is ``baja`` when the figure is an estimate (the readings used for an interpolation are
too far apart, a ``salto`` lies between the sample and the last reading, the meter is stale, or the
figure comes from the oil report), ``ok`` otherwise.

Pure functions over DataFrames: no I/O, no Dash.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Dict, List, NamedTuple, Optional, Tuple

import numpy as np
import pandas as pd

from src.data.hourmeter_cleaning import FLAG_SALTO
from src.data.hourmeter_config import ClientSettings

SOURCE_METER = "meter"
SOURCE_OIL = "oil_report"
QUALITY_OK = "ok"
QUALITY_LOW = "baja"
QUALITY_NONE = "sin_dato"

FREQUENCY_COLUMNS = [
    "client", "unitId", "machineName", "componentName", "componentNameNormalized", "lastSampleDate", "nSamples",
    "asOfDate", "daysSince", "hoursSince", "hoursSource", "hoursQuality", "hourmeterAtSample", "hourmeterNow",
    "meterAsOfDate", "avgDaysBetweenSamples", "avgHoursBetweenSamples", "processedAt",
]


def day_number(value) -> int:
    """A date as the number of days since 1970-01-01 (what the meter arrays are indexed by)."""
    return int(np.datetime64(pd.Timestamp(value).date(), "D").astype("int64"))


def _date_of(day: int) -> date:
    return (np.datetime64(int(day), "D").astype("datetime64[D]").item())


# ---------------------------------------------------------------------------------------------
# A unit's meter
# ---------------------------------------------------------------------------------------------

class Point(NamedTuple):
    value: Optional[float]   # None when a reset lies between the two readings around the date
    epoch: int               # epoch of the reading on or before the date
    gap_days: int            # days between the readings an interpolation used (0 for an exact reading)


@dataclass(frozen=True)
class UnitMeter:
    """One unit's cleaned readings, one per day, ascending."""

    unit_id: str
    days: np.ndarray
    values: np.ndarray
    epochs: np.ndarray
    salto_cumulative: np.ndarray   # cumulative number of `salto` rows, inclusive

    @property
    def first_day(self) -> int:
        return int(self.days[0])

    @property
    def last_day(self) -> int:
        return int(self.days[-1])

    @property
    def now_value(self) -> float:
        return float(self.values[-1])

    @property
    def now_epoch(self) -> int:
        return int(self.epochs[-1])

    def point(self, day: int) -> Optional[Point]:
        """The meter on ``day``: the reading of that day if there is one, otherwise the linear interpolation
        between the nearest earlier and later readings. None outside the unit's history."""
        n = len(self.days)
        i = int(np.searchsorted(self.days, day, side="left"))
        if i < n and self.days[i] == day:
            return Point(float(self.values[i]), int(self.epochs[i]), 0)
        if i == 0 or i == n:
            return None
        d0, d1 = int(self.days[i - 1]), int(self.days[i])
        if self.epochs[i - 1] != self.epochs[i]:
            return Point(None, int(self.epochs[i - 1]), d1 - d0)
        v0, v1 = float(self.values[i - 1]), float(self.values[i])
        return Point(v0 + (v1 - v0) * (day - d0) / (d1 - d0), int(self.epochs[i - 1]), d1 - d0)

    def saltos_after(self, day: int) -> int:
        """`salto` readings dated after ``day`` (up to the last reading)."""
        last_on_or_before = int(np.searchsorted(self.days, day, side="right")) - 1
        before = int(self.salto_cumulative[last_on_or_before]) if last_on_or_before >= 0 else 0
        return int(self.salto_cumulative[-1]) - before


def build_meters(daily: pd.DataFrame) -> Tuple[Dict[str, UnitMeter], List[str]]:
    """One :class:`UnitMeter` per ``unitId`` of the cleaned daily frame, and the ids shared by several assets.

    A unit normally has one asset. When two assets carry the same unit id (a code reused after a machine
    was replaced, or two manufacturers sending the same code) the one with the latest reading speaks for
    the unit, and the id is reported so someone can look at it."""
    meters: Dict[str, UnitMeter] = {}
    shared: List[str] = []
    if daily is None or daily.empty:
        return meters, shared
    frame = daily.assign(_day=pd.to_datetime(daily["date"]).values.astype("datetime64[D]").astype("int64"))
    for unit_id, rows in frame.groupby("unitId", sort=True):
        if rows["assetKey"].nunique() > 1:
            shared.append(str(unit_id))
            latest = rows.groupby("assetKey")["_day"].agg(["max", "size"]).sort_values(["max", "size"], ascending=False)
            rows = rows[rows["assetKey"] == latest.index[0]]
        rows = rows.sort_values("_day", kind="mergesort")
        meters[str(unit_id)] = UnitMeter(
            unit_id=str(unit_id),
            days=rows["_day"].to_numpy(dtype="int64"),
            values=rows["hourmeter"].to_numpy(dtype="float64"),
            epochs=rows["epoch"].to_numpy(dtype="int64"),
            salto_cumulative=np.cumsum((rows["flag"] == FLAG_SALTO).to_numpy(dtype="int64")),
        )
    return meters, shared


# ---------------------------------------------------------------------------------------------
# Hours since the last sample
# ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Hours:
    since: Optional[float] = None
    source: Optional[str] = None
    quality: str = QUALITY_NONE
    at_sample: Optional[float] = None


NO_HOURS = Hours()


def hours_since_sample(meter: Optional[UnitMeter], last_sample_day: int, days_since: int,
                       machine_hours: Optional[float], as_of_day: int, settings: ClientSettings) -> Hours:
    """The hours operated since ``last_sample_day`` (see the module docstring for the rules)."""
    if meter is None:
        return NO_HOURS
    stale = as_of_day - meter.last_day > settings.meter_stale_days

    if last_sample_day < meter.first_day:
        # The sample predates the unit's hour-meter history: fall back to the oil report's own machine hours.
        # A reset anywhere since the first reading puts the current meter in another epoch than the report.
        if meter.now_epoch > 0 or machine_hours is None or pd.isna(machine_hours):
            return NO_HOURS
        hours = meter.now_value - float(machine_hours)
        if 0 <= hours <= settings.max_hours_per_day * days_since:
            return Hours(since=hours, source=SOURCE_OIL, quality=QUALITY_LOW)
        return NO_HOURS

    if last_sample_day > meter.last_day:
        # The sample is newer than the last reading: nothing operated is on record since it. An estimate.
        return Hours(since=0.0, source=SOURCE_METER, quality=QUALITY_LOW, at_sample=meter.now_value)

    point = meter.point(last_sample_day)
    if point is None or point.value is None or meter.now_epoch > point.epoch:
        return NO_HOURS
    low = (point.gap_days > settings.max_interpolation_gap_days
           or meter.saltos_after(last_sample_day) > 0
           or stale)
    return Hours(since=max(0.0, meter.now_value - point.value), source=SOURCE_METER,
                 quality=QUALITY_LOW if low else QUALITY_OK, at_sample=point.value)


def average_hours_between(meter: Optional[UnitMeter], sample_days: List[int]) -> Optional[float]:
    """Mean hours between consecutive samples of a pair, from the meter at each sample date.

    A pair of consecutive samples counts only when the meter covers both dates (exact or interpolated) and
    no reset lies between them; the others are skipped. None when no pair remains."""
    if meter is None or len(sample_days) < 2:
        return None
    points = [meter.point(day) if meter.first_day <= day <= meter.last_day else None for day in sample_days]
    spans = [max(0.0, later.value - earlier.value)
             for earlier, later in zip(points, points[1:])
             if earlier and later and earlier.value is not None and later.value is not None
             and earlier.epoch == later.epoch]
    return float(np.mean(spans)) if spans else None


# ---------------------------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------------------------

def prepare_oil(classified: pd.DataFrame, settings: ClientSettings) -> pd.DataFrame:
    """The oil columns Stage 2 needs, with the unit id in the hour-meter spelling and the sample date as a day."""
    needed = ("unitId", "componentName", "sampleDate")
    if classified is None or classified.empty or not set(needed).issubset(classified.columns):
        return pd.DataFrame(columns=["unitId", "machineName", "componentName", "componentNameNormalized",
                                     "sampleDate", "machineHours", "daysSincePrevious"])
    oil = pd.DataFrame({
        "unitId": settings.normalize_series(classified["unitId"]),
        "machineName": classified["machineName"] if "machineName" in classified.columns else None,
        "componentName": classified["componentName"],
        "componentNameNormalized": (classified["componentNameNormalized"]
                                    if "componentNameNormalized" in classified.columns else classified["componentName"]),
        "sampleDate": pd.to_datetime(classified["sampleDate"], errors="coerce").dt.normalize(),
        "machineHours": (pd.to_numeric(classified["machineHours"], errors="coerce")
                         if "machineHours" in classified.columns else np.nan),
        "daysSincePrevious": (pd.to_numeric(classified["daysSincePrevious"], errors="coerce")
                              if "daysSincePrevious" in classified.columns else np.nan),
    })
    return oil.dropna(subset=["unitId", "componentName", "sampleDate"]).reset_index(drop=True)


def _text(value) -> Optional[str]:
    return None if value is None or pd.isna(value) else str(value)


def _nullable(values: List[Optional[float]]):
    return pd.array([None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v) for v in values],
                    dtype="Float64")


def build_sampling_frequency(classified: pd.DataFrame, daily: pd.DataFrame, settings: ClientSettings,
                             client: str, as_of: date, processed_at: Optional[datetime] = None
                             ) -> Tuple[pd.DataFrame, dict]:
    """One row per unit + component of the oil data (see the module docstring), and a report of the match.

    The report has ``unmatchedMeterUnits`` (units with hour-meter data and no oil sample),
    ``unmatchedOilUnits`` (units with oil samples and no hour-meter data) and ``sharedUnitIds``."""
    processed_at = processed_at or pd.Timestamp.now(tz="UTC")
    oil = prepare_oil(classified, settings)
    meters, shared = build_meters(daily)
    report = {
        "unmatchedMeterUnits": sorted(set(meters) - set(oil["unitId"])),
        "unmatchedOilUnits": sorted(set(oil["unitId"]) - set(meters)),
        "sharedUnitIds": shared,
    }
    if oil.empty:
        return pd.DataFrame({column: [] for column in FREQUENCY_COLUMNS}), report

    as_of_day = day_number(as_of)
    rows: List[dict] = []
    for (unit_id, component), group in oil.groupby(["unitId", "componentName"], sort=True):
        group = group.sort_values("sampleDate", kind="mergesort")
        last = group.iloc[-1]
        last_day = day_number(last["sampleDate"])
        days_since = max(0, as_of_day - last_day)
        meter = meters.get(unit_id)
        hours = hours_since_sample(meter, last_day, days_since, last["machineHours"], as_of_day, settings)
        sample_days = sorted({day_number(value) for value in group["sampleDate"]})
        averages = group["daysSincePrevious"].dropna()
        rows.append({
            "client": client.lower(), "unitId": unit_id,
            "machineName": _text(group["machineName"].iloc[0]), "componentName": component,
            "componentNameNormalized": _text(group["componentNameNormalized"].iloc[0]),
            "lastSampleDate": _date_of(last_day), "nSamples": int(len(group)),
            "asOfDate": as_of, "daysSince": int(days_since),
            "hoursSince": hours.since, "hoursSource": hours.source, "hoursQuality": hours.quality,
            "hourmeterAtSample": hours.at_sample,
            "hourmeterNow": meter.now_value if meter else None,
            "meterAsOfDate": _date_of(meter.last_day) if meter else None,
            "avgDaysBetweenSamples": float(averages.mean()) if len(averages) else None,
            "avgHoursBetweenSamples": average_hours_between(meter, sample_days),
            "processedAt": processed_at,
        })

    table = pd.DataFrame(rows, columns=FREQUENCY_COLUMNS)
    for column in ("hoursSince", "hourmeterAtSample", "hourmeterNow", "avgDaysBetweenSamples", "avgHoursBetweenSamples"):
        table[column] = _nullable(table[column].tolist())
    for column in ("unitId", "machineName", "componentName", "componentNameNormalized", "hoursSource", "hoursQuality"):
        table[column] = table[column].astype("string")
    table["nSamples"] = table["nSamples"].astype("int64")
    table["daysSince"] = table["daysSince"].astype("int64")
    return table, report

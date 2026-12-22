"""Data of "Evidencia de telemetría" (Monitoreo > Alertas > Vista Detallada), spec ``spec_alerts_telemetry_evidence``.

Three views, one rule about sources:

* **Readings** (minute and 10-minute values, gaps, the state of each minute) come from the weekly wide files
  ``Telemetry_Wide_With_States`` (:func:`src.data.alerts_v2.telemetry.minute_signals`), always, on every client.
* **Aggregates** (percentages, counts, "Datos recibidos", no-data days, pre-alerts) come from ``signal_daily`` rows with
  ``operating_state = ALL`` and from the pre-alerts table. They are never recomputed from the readings.
* **Limits** are flat: the levels the pre-alert's own ``limits_version`` publishes for ONE fixed operating state
  (the first of ``evidence.fixed_states`` that has readings and limits). A state is never guessed.

Everything returned is plain dataclasses of frames and numbers; the page decides how to draw them. Times are UTC and
naive, days are America/Santiago calendar days (midnight, naive).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import numpy as np
import pandas as pd

from src.data.alerts_v2 import config, telemetry
from src.data.alerts_v2 import detail as v2
from src.utils.date_utils import to_local_naive

logger = logging.getLogger(__name__)

MINUTES_PER_DAY = 1440
BUCKET = "10min"
LOADED_DAYS = 90                      # the longest "Ventana": one read covers every option
MEDIAN_MAX_JOIN = pd.Timedelta(hours=12)
MEDIAN_MIN_READINGS = 6               # an hour's worth of 10-minute values
HEADLINE_RECENT_DAYS, HEADLINE_PREVIOUS_DAYS = 7, 28

# Why the limits of a series cannot be drawn.
LIMITS_NO_VERSION = v2.LIMITS_NO_VERSION          # the pre-alert's limits_version is not in the limits folder
LIMITS_NO_STATE = "state"                         # no fixed state has both readings and limits
LIMITS_NO_READINGS = "readings"                   # no reading in a fixed state at all


# ----------------------------------------------------------------------------- what the client has
def has_minute_data(client) -> bool:
    """Does the client have weekly minute files at all? Decided from the data (``Week{WW}Year{YYYY}.parquet`` in the folder of
    ``minute_series``), never from the client's name: a client that gets minute files later changes behaviour with no code."""
    return config.has_minute_signals(client)


def events_mode(ctx: v2.AlertContext) -> bool:
    """Is the alert's "Análisis de criticidad" the daily event count by severity? Yes for every alert of a client without
    minute data (whatever the trigger) and for an event-triggered alert of any client."""
    return not has_minute_data(ctx.client) or not telemetry.has_signals(ctx.client) or ctx.trigger_kind == v2.EVENT


# ----------------------------------------------------------------------------- the fixed state
@dataclass(frozen=True)
class FixedState:
    key: str                                      # "operation" / "power" (the page names it)
    values: Tuple[str, ...]                       # the state values this name stands for
    state: str                                    # the one of ``values`` the readings and the limits carry


def choose_fixed_state(
    reading_states: Iterable[str], limit_states: Optional[Iterable[str]],
) -> Tuple[Optional[FixedState], Optional[str]]:
    """``(state, reason)``: the first of ``evidence.fixed_states`` that has readings and, when ``limit_states`` is given,
    limits. ``limit_states=None`` means the limits are not known at all: the state is then chosen on readings only
    (a chart can still draw its line) and the caller says the limits are missing."""
    readings = {str(item).upper() for item in reading_states}
    limits = None if limit_states is None else {str(item).upper() for item in limit_states}
    saw_readings = False
    for key, values in config.evidence_settings()["fixed_states"]:
        with_readings = [value for value in values if value in readings]
        if not with_readings:
            continue
        saw_readings = True
        if limits is None:
            return FixedState(key, values, with_readings[0]), None
        both = [value for value in with_readings if value in limits]
        if both:
            return FixedState(key, values, both[0]), None
    return None, (LIMITS_NO_STATE if saw_readings else LIMITS_NO_READINGS)


@dataclass(frozen=True)
class FlatLimit:
    level: str                                    # marginal / condemning / critical / warn / crit
    direction: str                                # ABOVE / BELOW
    value: float


def _limit_rows(limits: pd.DataFrame, group: Optional[str], signal: str) -> pd.DataFrame:
    if limits.empty:
        return limits
    rows = limits[limits["signal_id"].eq(signal)]
    if group is not None and not rows.empty and rows["model_group"].eq(group).any():
        return rows[rows["model_group"].eq(group)]
    if rows["model_group"].nunique() > 1:
        return rows.iloc[0:0]          # several model groups and the unit's is unknown: no limit is guessed
    return rows


def limit_states(limits: pd.DataFrame, group: Optional[str], signal: str) -> Set[str]:
    """The operating states the limits publish for ``signal``."""
    return {str(item).upper() for item in _limit_rows(limits, group, signal)["operating_state"]} if not limits.empty else set()


def flat_limits(limits: pd.DataFrame, levels: Sequence[str], group: Optional[str], signal: str, state: Optional[FixedState]) -> List[FlatLimit]:
    """The levels published for ``signal`` in the fixed state, mildest first; a level without a value is not listed."""
    if state is None or limits.empty:
        return []
    rows = _limit_rows(limits, group, signal)
    rows = rows[rows["operating_state"].astype(str).str.upper().eq(state.state)]
    out: List[FlatLimit] = []
    for level in levels:
        for _, row in rows.iterrows():
            value = pd.to_numeric(row.get(level), errors="coerce")
            if pd.notna(value):
                out.append(FlatLimit(level, str(row["direction"]).upper(), float(value)))
    return out


# ----------------------------------------------------------------------------- the limits the pre-alert recorded (spec 4, B-2)
PRE_ALERT_LEVELS = ("marginal", "condemning", "critical")
_SIDES = {"ABOVE": "ABOVE", "HIGH": "ABOVE", "BELOW": "BELOW", "LOW": "BELOW"}


@dataclass(frozen=True)
class PreAlertLimits:
    """What the trigger pre-alert itself says about its limits: the flat levels it was judged against, the minute of its
    peak and the minutes of its evaluated window per operating state."""

    limits: Tuple[FlatLimit, ...]
    peak_ts: Optional[pd.Timestamp]                # UTC naive
    minutes_by_state: Dict[str, int]               # as the pre-alert writes the states


def _number(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if np.isfinite(number) else None


def prealert_limits(ctx: v2.AlertContext) -> Optional[PreAlertLimits]:
    """The limits of a signal alert's trigger as its pre-alert recorded them (``metrics``: ``marginal_limit``,
    ``condemning_limit``, ``critical_limit``, ``direction``, ``peak_ts``, ``minutes_by_state``). They are the levels of the
    state the signal was in at its peak, so they are drawn as they are and never looked up again in the limits table. None
    when the alert is not a signal alert, has no pre-alert, or the pre-alert carries no limit: the page then falls back to
    the pre-alert's ``limits_version`` and, failing that, says the limits are not available."""
    pre = ctx.pre_alert
    if ctx.trigger_kind != v2.SIGNAL or pre is None or not str(pre.get("rule_id") or "").startswith("T_LIMIT_FRACTION"):
        return None
    metrics = ctx.metrics
    side = _SIDES.get(str(metrics.get("direction") or "").upper())
    if side is None:
        return None
    limits = tuple(FlatLimit(level, side, value) for level in PRE_ALERT_LEVELS if (value := _number(metrics.get(f"{level}_limit"))) is not None)
    if not limits:
        return None
    by_state = metrics.get("minutes_by_state")
    minutes = {str(state): int(count) for state, count in by_state.items() if _number(count) is not None} if isinstance(by_state, dict) else {}
    return PreAlertLimits(limits, v2._ts(metrics.get("peak_ts")), minutes)


def fired_state(own: PreAlertLimits, minutes: pd.DataFrame, aliases: Dict[str, str]) -> Optional[str]:
    """The operating state the pre-alert's limits belong to: the state of the minute of its peak (the limits written in the
    pre-alert match that state's row of the limits table in every case checked) or, when that minute has no reading, the state
    with most minutes in the window it evaluated. Never a guess beyond those two."""
    if own.peak_ts is not None and not minutes.empty and "operating_state" in minutes.columns:
        at_peak = minutes.loc[minutes["ts"].dt.floor("min").eq(own.peak_ts.floor("min")), "operating_state"].dropna().astype(str)
        if not at_peak.empty and at_peak.iloc[0].upper() != "UNKNOWN":
            return at_peak.iloc[0].upper()
    counts: Dict[str, int] = {}
    for state, count in own.minutes_by_state.items():
        key = telemetry.state_key(state, aliases)
        if key != "UNKNOWN":
            counts[key] = counts.get(key, 0) + count
    return max(counts, key=counts.__getitem__) if counts else None


def fixed_state_of(state: str) -> FixedState:
    """A :class:`FixedState` for the state a trigger fired in (named through ``evidence.state_names``)."""
    names = config.evidence_settings()["state_names"]
    return FixedState(names.get(state, state.lower()), (state,), state)


# ----------------------------------------------------------------------------- gaps
@dataclass(frozen=True)
class Gap:
    start: pd.Timestamp                           # first minute without a reading
    end: pd.Timestamp                             # the minute after the last one (exclusive)
    minutes: int


def gap_runs(grid: pd.DatetimeIndex, present: np.ndarray) -> List[Gap]:
    """Every run of consecutive minutes of ``grid`` without a valid reading (``present`` is False there)."""
    out: List[Gap] = []
    start = None
    for index, ok in enumerate(present):
        if not ok and start is None:
            start = index
        elif ok and start is not None:
            out.append(Gap(grid[start], grid[index - 1] + pd.Timedelta(minutes=1), index - start))
            start = None
    if start is not None:
        out.append(Gap(grid[start], grid[len(grid) - 1] + pd.Timedelta(minutes=1), len(grid) - start))
    return out


# ----------------------------------------------------------------------------- "Momento de la alerta"
@dataclass
class MomentSeries:
    signal_id: str
    role: str                                     # TRIGGER / CORROBORATING / SUPPORT / COMPONENT
    frame: pd.DataFrame                           # ts (every minute of the window), value (NaN = no reading), in_fixed
    gaps: List[Gap] = field(default_factory=list)
    limits: List[FlatLimit] = field(default_factory=list)
    fixed: Optional[FixedState] = None
    limits_reason: Optional[str] = None           # why there is no zone (None = drawn, or not asked for)
    has_limits: bool = True                       # False for supporting signals: they never carry zones


@dataclass
class Moment:
    start: pd.Timestamp
    end: pd.Timestamp
    alert_time: Optional[pd.Timestamp]            # None for an oil alert: it has a day, not a time
    series: List[MomentSeries] = field(default_factory=list)
    minutes: pd.DataFrame = field(default_factory=pd.DataFrame)
    fired: Optional[v2.FiredLine] = None
    reason: Optional[str] = None
    day: Optional[pd.Timestamp] = None
    from_corroboration: bool = False
    limits_version: Optional[str] = None
    limits_reason: Optional[str] = None           # of the window as a whole (no table for the version)
    minute_states: List[str] = field(default_factory=list)
    missing_signals: List[str] = field(default_factory=list)


def _pre_for_limits(ctx: v2.AlertContext) -> Optional[pd.Series]:
    return ctx.corroboration_pre_alert if ctx.trigger_kind == v2.OIL else ctx.pre_alert


def _version_of(ctx: v2.AlertContext, signals: Sequence[str], day: Optional[pd.Timestamp]) -> Tuple[Optional[str], bool]:
    """``(limits_version, live)``: the version of the pre-alert behind the chart; an oil alert without a telemetry pre-alert
    uses the version recorded on the daily row of the sampling day itself (never the version that is active today)."""
    pre = _pre_for_limits(ctx)
    if pre is not None and not v2._missing(pre.get("limits_version")):
        return str(pre.get("limits_version")).strip(), str(pre.get("rule_id") or "") == v2.LIVE_RULE
    if day is not None and signals:
        rows = telemetry.signal_daily(ctx.client, ctx.unit, list(signals), day.date(), day.date(), operating_state="ALL", extra=["limits_version"])
        versions = [str(item) for item in rows["limits_version"].dropna().unique()] if not rows.empty and "limits_version" in rows.columns else []
        if len(versions) == 1:
            return versions[0], False
    return None, False


def _limits(ctx: v2.AlertContext, signals: Sequence[str], day: Optional[pd.Timestamp]) -> Tuple[pd.DataFrame, Tuple[str, ...], Optional[str], Optional[str]]:
    version, live = _version_of(ctx, signals, day)
    table, levels = telemetry.limits_table(ctx.client, version, live=live)
    return table, levels, telemetry.model_group(ctx.client, ctx.unit), version


def _grid(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    return pd.date_range(pd.Timestamp(start).floor("min"), pd.Timestamp(end).floor("min"), freq="min")


def _moment_series(
    minutes: pd.DataFrame, grid: pd.DatetimeIndex, signal: str, role: str, table: pd.DataFrame, levels: Tuple[str, ...],
    group: Optional[str], with_limits: bool, no_table: bool, own: Optional[PreAlertLimits] = None, own_state: Optional[str] = None,
) -> Optional[MomentSeries]:
    if signal not in minutes.columns:
        return None
    raw = minutes[["ts", signal, "operating_state"]].copy()
    raw["value"] = pd.to_numeric(raw[signal], errors="coerce")
    raw["ts"] = raw["ts"].dt.floor("min")
    raw = raw.dropna(subset=["value"]).drop_duplicates("ts").set_index("ts")
    if raw.empty:
        return None
    frame = pd.DataFrame(index=grid)
    frame["value"] = raw["value"].reindex(grid)
    frame["state"] = raw["operating_state"].reindex(grid)
    series = MomentSeries(signal, role, frame.reset_index(names="ts"), has_limits=with_limits)
    series.gaps = gap_runs(grid, frame["value"].notna().to_numpy())
    series.frame["in_fixed"] = False
    if not with_limits:
        # A supporting signal carries no zone; its readings still split by the fixed state (the other states are drawn faded).
        fixed, _reason = choose_fixed_state(set(frame["state"].dropna().astype(str)), None)
        if fixed is not None:
            series.fixed = fixed
            series.frame["in_fixed"] = series.frame["state"].astype(str).str.upper().eq(fixed.state).to_numpy() & series.frame["value"].notna().to_numpy()
    if with_limits and own is not None:
        # The trigger's limits are the ones its pre-alert recorded, for the state it fired in (spec 4, B-2).
        if own_state is None:
            series.limits_reason = LIMITS_NO_STATE
            return series
        series.fixed = fixed_state_of(own_state)
        series.limits = list(own.limits)
        series.frame["in_fixed"] = series.frame["state"].astype(str).str.upper().eq(own_state).to_numpy() & series.frame["value"].notna().to_numpy()
        return series
    if with_limits:
        reading_states = set(frame["state"].dropna().astype(str))
        if no_table:
            # the limits are not known: the line is still drawn in a fixed state (chosen on the readings only), without zones
            series.limits_reason = LIMITS_NO_VERSION
            fixed, _reason = choose_fixed_state(reading_states, None)
        else:
            fixed, reason = choose_fixed_state(reading_states, limit_states(table, group, signal))
            series.limits_reason = reason
        if fixed is not None:
            series.fixed = fixed
            series.limits = [] if no_table else flat_limits(table, levels, group, signal, fixed)
            series.frame["in_fixed"] = series.frame["state"].astype(str).str.upper().eq(fixed.state).to_numpy() & series.frame["value"].notna().to_numpy()
    return series


def moment(ctx: v2.AlertContext) -> Moment:
    """"Momento de la alerta" for a signal alert (variant A, 90 min before and 10 after, or the evidence period) and an
    oil alert (variant C, the whole sampling day, or the day of the latest corroboration)."""
    oil = ctx.trigger_kind == v2.OIL
    if oil:
        day = ctx.corroboration_days[-1] if ctx.corroborated and ctx.corroboration_days else ctx.alert_day
        start, end_exclusive = v2.day_bounds_utc(day)
        end = end_exclusive - pd.Timedelta(minutes=1)
        result = Moment(start=start, end=end, alert_time=None, day=day, from_corroboration=bool(ctx.corroborated and ctx.corroboration_days))
        if not telemetry.has_signals(ctx.client):
            result.reason = v2.NO_SIGNALS
            return result
        component_signals = telemetry.component_signals(ctx.client, ctx.unit, ctx.component, ctx.position)
        ordered = list(dict.fromkeys([*ctx.corroboration_signals, *component_signals]))
    else:
        day = None
        start, end = v2.signal_period(ctx)
        result = Moment(start=start, end=end, alert_time=ctx.alert_time, fired=v2.fired_line(ctx))
        ordered = [s for s in dict.fromkeys([ctx.trigger_signal, *ctx.support_signals, *v2._other_subjects(ctx)]) if s]
    if not ordered:
        result.reason = v2.NO_SIGNALS
        return result
    minutes = telemetry.minute_signals(ctx.client, ctx.unit, start, end, ordered)
    if minutes.empty:
        result.reason = v2.NO_MINUTE_DATA
        return result
    result.minutes = minutes
    result.minute_states = sorted(set(minutes["operating_state"].dropna().astype(str))) if "operating_state" in minutes.columns else []
    own = None if oil else prealert_limits(ctx)
    if own is not None:
        # the trigger signal's limits come from its pre-alert: the limits table is not asked for (supports carry no limits)
        table, levels, group = pd.DataFrame(), (), None
        result.limits_version = _version_of(ctx, [], None)[0]
        own_state = fired_state(own, minutes, config.minute_state(ctx.client)[1])
    else:
        table, levels, group, result.limits_version = _limits(ctx, ordered, day)
        own_state = None
    no_table = table.empty
    grid = _grid(start, end)
    for signal in ordered:
        if oil:
            role = "CORROBORATING" if signal in ctx.corroboration_signals else "COMPONENT"
            with_limits = True
        else:
            role = "TRIGGER" if signal == ctx.trigger_signal else "SUPPORT"
            with_limits = role == "TRIGGER"
        series = _moment_series(minutes, grid, signal, role, table, levels, group, with_limits, no_table, own if role == "TRIGGER" else None, own_state)
        if series is not None:
            result.series.append(series)
        elif role in ("TRIGGER", "CORROBORATING"):
            result.missing_signals.append(signal)
    if no_table and own is None:
        result.limits_reason = LIMITS_NO_VERSION
    if not result.series:
        result.reason = v2.NO_SIGNAL_DATA
    return result


# ----------------------------------------------------------------------------- "Largo plazo"
@dataclass
class LongSeries:
    signal_id: str
    window_start: pd.Timestamp                    # UTC, start of the first Chile day of the 90-day range
    window_end: pd.Timestamp                      # UTC, the alert (or the end of the sampling day)
    readings: pd.DataFrame                        # ts (UTC bucket start), value: the 10-minute median of the fixed state
    fixed: Optional[FixedState] = None
    limits: List[FlatLimit] = field(default_factory=list)
    limits_reason: Optional[str] = None
    reason: Optional[str] = None                  # nothing to draw


def _files_signature(client: str, start: pd.Timestamp, end: pd.Timestamp) -> Tuple:
    folder = config.minute_series_dir(client)
    if folder is None or not folder.is_dir():
        return ()
    out = []
    for year, week in telemetry._iso_weeks(start, end):
        path = telemetry._week_file(folder, year, week)
        try:
            stat = path.stat()
            out.append((path.name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            continue
    return tuple(out)


@lru_cache(maxsize=24)
def _raw_minutes(client: str, unit: str, signal: str, start: pd.Timestamp, end: pd.Timestamp, _signature: Tuple) -> pd.DataFrame:
    minutes = telemetry.minute_signals(client, unit, start, end, [signal])
    if minutes.empty or signal not in minutes.columns:
        return pd.DataFrame(columns=["ts", "value", "state"])
    out = pd.DataFrame({"ts": minutes["ts"], "value": pd.to_numeric(minutes[signal], errors="coerce"), "state": minutes["operating_state"].astype(str).str.upper()})
    return out.dropna(subset=["value"]).reset_index(drop=True)


def raw_minutes(client: str, unit: str, signal: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """The minute readings of one signal of one unit over a range, read once per file state (changing "Ventana" or
    "Suavizado" never reads the files again)."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    return _raw_minutes(client, unit, signal, start, end, _files_signature(client, start, end))


def ten_minute_median(readings: pd.DataFrame, state_values: Iterable[str]) -> pd.DataFrame:
    """One value per 10-minute UTC bucket: the median of the valid readings of the fixed state in it; a bucket without
    such readings has no row."""
    if readings.empty:
        return pd.DataFrame(columns=["ts", "value"])
    wanted = readings[readings["state"].isin([str(item).upper() for item in state_values])]
    if wanted.empty:
        return pd.DataFrame(columns=["ts", "value"])
    grouped = wanted.groupby(wanted["ts"].dt.floor(BUCKET))["value"].median()
    return grouped.rename("value").rename_axis("ts").reset_index()


def rolling_median(ten_minute: pd.DataFrame, hours: int) -> pd.DataFrame:
    """The rolling median of the 10-minute series at every full hour that has data: the median of the values in
    ``(hour - window, hour]``, skipped when that interval holds less than an hour of readings; consecutive points further
    apart than 12 h are separated by a row with ``value = NaN`` so the line is cut there."""
    if ten_minute.empty:
        return pd.DataFrame(columns=["ts", "value"])
    series = ten_minute.set_index("ts")["value"].sort_index()
    window = f"{int(hours)}h"
    medians = series.rolling(window, closed="right").median()
    counts = series.rolling(window, closed="right").count()
    hours_index = pd.date_range(series.index.min().ceil("h"), series.index.max().floor("h"), freq="h")
    if len(hours_index) == 0:
        return pd.DataFrame(columns=["ts", "value"])
    # the value at a full hour is the rolling value of the last 10-minute bucket at or before it
    medians_at = medians.reindex(medians.index.union(hours_index)).ffill().reindex(hours_index)
    counts_at = counts.reindex(counts.index.union(hours_index)).ffill().reindex(hours_index)
    # a stale value (the last bucket is further back than the window) must not be carried across a gap
    last_seen = pd.Series(series.index, index=series.index).reindex(series.index.union(hours_index)).ffill().reindex(hours_index)
    fresh = (hours_index - pd.DatetimeIndex(last_seen)) < pd.Timedelta(hours=int(hours))
    keep = (counts_at.to_numpy() >= MEDIAN_MIN_READINGS) & fresh & medians_at.notna().to_numpy()
    points = pd.DataFrame({"ts": hours_index[keep], "value": medians_at.to_numpy()[keep]})
    return _cut_at_gaps(points)


def _cut_at_gaps(points: pd.DataFrame) -> pd.DataFrame:
    if len(points) < 2:
        return points.reset_index(drop=True)
    rows = []
    previous = None
    for ts, value in zip(points["ts"], points["value"]):
        if previous is not None and ts - previous > MEDIAN_MAX_JOIN:
            rows.append((previous + (ts - previous) / 2, np.nan))
        rows.append((ts, value))
        previous = ts
    return pd.DataFrame(rows, columns=["ts", "value"])


def long_window(ctx: v2.AlertContext) -> Tuple[pd.Timestamp, pd.Timestamp]:
    """``(start, end)`` in UTC of the longest "Ventana": 90 Chile days ending on the alert's day, nothing after the alert
    (an oil alert: nothing after the end of the sampling day)."""
    first = ctx.alert_day - pd.Timedelta(days=LOADED_DAYS - 1)
    start = v2.day_bounds_utc(first)[0]
    end = v2.day_bounds_utc(ctx.alert_day)[1] - pd.Timedelta(minutes=1) if ctx.trigger_kind == v2.OIL else ctx.alert_time
    return start, end


def long_series(ctx: v2.AlertContext, signal: str) -> LongSeries:
    """The 10-minute series of one signal over the whole 90-day range, in its fixed state, with the flat limits."""
    start, end = long_window(ctx)
    result = LongSeries(signal, start, end, pd.DataFrame(columns=["ts", "value"]))
    readings = raw_minutes(ctx.client, ctx.unit, signal, start, end)
    if readings.empty:
        result.reason = v2.NO_MINUTE_DATA
        return result
    day = ctx.alert_day if ctx.trigger_kind == v2.OIL else None
    table, levels, group, _version = _limits(ctx, [signal], day)
    fixed, reason = choose_fixed_state(set(readings["state"]), None if table.empty else limit_states(table, group, signal))
    result.fixed = fixed
    if table.empty:
        result.limits_reason = LIMITS_NO_VERSION
    elif fixed is None:
        result.limits_reason = reason
    else:
        result.limits = flat_limits(table, levels, group, signal, fixed)
        if not result.limits:
            result.limits_reason = LIMITS_NO_STATE
    if fixed is None:
        result.reason = v2.NO_SIGNAL_DATA
        return result
    result.readings = ten_minute_median(readings, fixed.values)
    if result.readings.empty:
        result.reason = v2.NO_SIGNAL_DATA
    return result


def slice_window(readings: pd.DataFrame, days: int, alert_day: pd.Timestamp) -> pd.DataFrame:
    """The part of a 90-day series inside the last ``days`` Chile days."""
    first = v2.day_bounds_utc(pd.Timestamp(alert_day) - pd.Timedelta(days=days - 1))[0]
    return readings[readings["ts"] >= first]


# ----------------------------------------------------------------------------- daily aggregates
@dataclass(frozen=True)
class Period:
    start: pd.Timestamp                           # first no-data day (Chile midnight)
    end: pd.Timestamp                             # last no-data day
    days: int


@dataclass
class DailyTable:
    days: List[pd.Timestamp]                      # Chile days, oldest first
    table: pd.DataFrame                           # index = day: n_valid, n_evaluated, n_marginal, n_condemning, n_critical
    signals: int                                  # how many signals the sums cover

    def received_share(self, days: Optional[Sequence[pd.Timestamp]] = None) -> Optional[float]:
        """``Σ valid minutes ÷ (1440 × days × signals)`` over ``days`` (default all), as a percentage."""
        chosen = list(self.days if days is None else days)
        if not chosen or not self.signals:
            return None
        valid = self.table.reindex(chosen)["n_valid"].fillna(0).sum()
        return float(min(100.0, 100.0 * valid / (MINUTES_PER_DAY * len(chosen) * self.signals)))

    def day_received(self, day: pd.Timestamp) -> float:
        """The share (0-100) of ``day`` that arrived."""
        if day not in self.table.index or not self.signals:
            return 0.0
        return float(min(100.0, 100.0 * self.table.at[day, "n_valid"] / (MINUTES_PER_DAY * self.signals)))

    def no_data(self, day: pd.Timestamp) -> bool:
        return day not in self.table.index or not self.table.at[day, "n_valid"] > 0

    def periods(self, days: Optional[Sequence[pd.Timestamp]] = None) -> List[Period]:
        """Runs of consecutive no-data days inside ``days``."""
        out: List[Period] = []
        run: List[pd.Timestamp] = []
        for day in (self.days if days is None else days):
            if self.no_data(day):
                run.append(day)
            elif run:
                out.append(Period(run[0], run[-1], len(run)))
                run = []
        if run:
            out.append(Period(run[0], run[-1], len(run)))
        return out


def daily_table(ctx: v2.AlertContext, signals: Sequence[str], first_day: pd.Timestamp, last_day: pd.Timestamp) -> DailyTable:
    """The daily rows (``operating_state = ALL``) of ``signals``, summed per Chile day; each row's valid minutes are capped at
    1440 (a daylight-saving day can carry 1441)."""
    days = list(pd.date_range(pd.Timestamp(first_day).normalize(), pd.Timestamp(last_day).normalize(), freq="D"))
    frame = telemetry.signal_daily(ctx.client, ctx.unit, list(signals), days[0].date(), days[-1].date(), operating_state="ALL")
    columns = ["n_valid", "n_evaluated", "n_marginal", "n_condemning", "n_critical"]
    if frame.empty:
        return DailyTable(days, pd.DataFrame(columns=columns, dtype=float), len(signals))
    frame = frame.copy()
    if "n_valid" not in frame.columns:      # the daily table of an older pipeline run: its minutes are the valid ones
        logger.warning("alerts v2: signal_daily has no n_valid; n_minutes is used for the data received")
        frame["n_valid"] = frame["n_minutes"]
    frame["n_valid"] = frame["n_valid"].clip(upper=MINUTES_PER_DAY)
    summed = frame.groupby("date")[columns].sum()
    summed.index = pd.DatetimeIndex(summed.index).normalize()
    return DailyTable(days, summed, len(signals))


def window_days_from(alert_day: pd.Timestamp, count: int) -> List[pd.Timestamp]:
    """The ``count`` Chile days ending on ``alert_day`` (oldest first)."""
    return list(pd.date_range(pd.Timestamp(alert_day) - pd.Timedelta(days=count - 1), pd.Timestamp(alert_day), freq="D"))


def window_days(ctx: v2.AlertContext, count: int) -> List[pd.Timestamp]:
    return window_days_from(ctx.alert_day, count)


# ----------------------------------------------------------------------------- "Análisis de criticidad" (signals)
SAME, UP, DOWN = "same", "up", "down"


def chip_of(recent: Optional[float], previous: Optional[float]) -> Optional[str]:
    """"Sube" / "Baja" / "Sin cambio" by comparing the two figures at the one decimal they are shown with; no chip when
    either is missing."""
    if recent is None or previous is None:
        return None
    a, b = round(recent, 1), round(previous, 1)
    return UP if a > b else DOWN if a < b else SAME


@dataclass
class Criticality:
    days: List[pd.Timestamp]
    yellow: List[Optional[float]]                 # % of evaluated time at Marginal only (None = no data that day)
    red: List[Optional[float]]                    # % at Condenatorio or Crítico
    received: List[float]                         # share of the day that arrived (0-100)
    no_data: List[bool]
    periods: List[Period]
    received_total: Optional[float]
    recent: Optional[float]
    previous: Optional[float]
    chip: Optional[str]
    prealerts: List[int]
    prealert_signals: bool
    scope: str                                    # trigger | component
    signals: List[str]
    marginal_limit: Optional[float] = None        # legend values (single signal only)
    red_limit: Optional[float] = None
    reason: Optional[str] = None


def _shares(table: pd.DataFrame, days: Sequence[pd.Timestamp]) -> Tuple[List[Optional[float]], List[Optional[float]]]:
    yellow: List[Optional[float]] = []
    red: List[Optional[float]] = []
    for day in days:
        if day not in table.index or not table.at[day, "n_evaluated"] > 0:
            yellow.append(None)
            red.append(None)
            continue
        evaluated = float(table.at[day, "n_evaluated"])
        marginal, condemning = float(table.at[day, "n_marginal"]), float(table.at[day, "n_condemning"])
        condemning = min(condemning, marginal)
        yellow.append(100.0 * (marginal - condemning) / evaluated)    # counts are cumulative: subtract (checked on both clients)
        red.append(100.0 * condemning / evaluated)
    return yellow, red


def _pooled(table: pd.DataFrame, days: Sequence[pd.Timestamp]) -> Optional[float]:
    part = table.reindex(list(days))
    evaluated = float(part["n_evaluated"].fillna(0).sum())
    return None if evaluated <= 0 else 100.0 * float(part["n_marginal"].fillna(0).sum()) / evaluated


def prealerts_per_day(ctx: v2.AlertContext, days: Sequence[pd.Timestamp]) -> List[int]:
    pre = telemetry.telemetry_pre_alerts(ctx.client, ctx.unit, ctx.component, v2.day_bounds_utc(days[0])[0], v2.day_bounds_utc(days[-1])[1])
    if pre.empty:
        return [0 for _ in days]
    counts = telemetry.local_day(pre["observed_at"]).value_counts().to_dict()
    return [int(counts.get(day, 0)) for day in days]


def _legend_limits(ctx: v2.AlertContext, signal: str) -> Tuple[Optional[float], Optional[float]]:
    """``(marginal, condemning-or-worse)`` limit values of the trigger signal in its fixed state, for the legend."""
    table, levels, group, _ = _limits(ctx, [signal], None)
    if table.empty:
        return None, None
    fixed, _reason = choose_fixed_state({state for _key, values in config.evidence_settings()["fixed_states"] for state in values}, limit_states(table, group, signal))
    limits = flat_limits(table, levels, group, signal, fixed)
    if not limits:
        return None, None
    marginal = next((limit.value for limit in limits if limit.level in ("marginal", "warn")), None)
    red = next((limit.value for limit in limits if limit.level in ("condemning", "crit")), None)
    return marginal, red


def criticality(ctx: v2.AlertContext, window: int) -> Criticality:
    """Daily criticality of the trigger signal (or of every signal of the component for an oil alert) over ``window`` days
    ending on the alert's day. The headline compares the last 7 days with the 28 before them and does not depend on
    ``window``. The daily counts are cumulative (``n_critical <= n_condemning <= n_marginal <= n_evaluated``): a day's
    yellow part is ``n_marginal - n_condemning`` and its red part ``n_condemning``, both over ``n_evaluated``."""
    scope = "trigger" if ctx.trigger_kind == v2.SIGNAL and ctx.trigger_signal else "component"
    signals = [ctx.trigger_signal] if scope == "trigger" else telemetry.component_signals(ctx.client, ctx.unit, ctx.component, ctx.position)
    days = window_days(ctx, window)
    result = Criticality(days, [], [], [], [], [], None, None, None, None, [], False, scope, list(signals))
    if not signals:
        result.reason = v2.NO_SIGNALS
        return result
    span = max(window, HEADLINE_RECENT_DAYS + HEADLINE_PREVIOUS_DAYS)
    table = daily_table(ctx, signals, ctx.alert_day - pd.Timedelta(days=span - 1), ctx.alert_day)
    result.yellow, result.red = _shares(table.table, days)
    result.no_data = [table.no_data(day) for day in days]
    result.received = [table.day_received(day) for day in days]
    result.periods = table.periods(days)
    result.received_total = table.received_share(days)
    recent_days = list(pd.date_range(ctx.alert_day - pd.Timedelta(days=HEADLINE_RECENT_DAYS - 1), ctx.alert_day, freq="D"))
    previous_days = list(pd.date_range(recent_days[0] - pd.Timedelta(days=HEADLINE_PREVIOUS_DAYS), recent_days[0] - pd.Timedelta(days=1), freq="D"))
    result.recent = _pooled(table.table, recent_days)
    result.previous = _pooled(table.table, previous_days) if result.recent is not None else None
    result.chip = chip_of(result.recent, result.previous)
    if len(signals) == 1:
        result.marginal_limit, result.red_limit = _legend_limits(ctx, signals[0])
    result.prealert_signals = True
    result.prealerts = prealerts_per_day(ctx, days)
    if all(result.no_data):
        result.reason = v2.NO_MINUTE_DATA
    return result


# ----------------------------------------------------------------------------- "Análisis de criticidad" (events)
@dataclass
class EventCriticality:
    days: List[pd.Timestamp]
    low: List[int]
    medium: List[int]
    high: List[int]
    recent: Optional[float]                       # share of events of Media or Alta severity, last 7 days
    previous: Optional[float]
    chip: Optional[str]
    reason: Optional[str] = None


def event_criticality(ctx: v2.AlertContext, window: int) -> EventCriticality:
    """Events of the unit (EMIN) or of the unit's component (CDA and Capstone) per Chile day by severity (INFO is not
    counted), over ``window`` days ending on the alert's day, and the share of Media or Alta of the last 7 days against
    the 28 before them."""
    days = window_days(ctx, window)
    result = EventCriticality(days, [0] * len(days), [0] * len(days), [0] * len(days), None, None, None)
    first, _last = telemetry.events_coverage(ctx.client)
    if first is None:
        result.reason = v2.NO_EVENTS
        return result
    span = max(window, HEADLINE_RECENT_DAYS + HEADLINE_PREVIOUS_DAYS)
    all_days = list(pd.date_range(ctx.alert_day - pd.Timedelta(days=span - 1), ctx.alert_day, freq="D"))
    component = None if ctx.client == "emin" else ctx.component
    events = telemetry.events(ctx.client, ctx.unit, v2.day_bounds_utc(all_days[0])[0], v2.day_bounds_utc(all_days[-1])[1], component=component)
    counts: Dict[Tuple[pd.Timestamp, str], int] = {}
    if not events.empty:
        events = events[~events["severity"].astype(str).str.upper().eq(telemetry.HIDDEN_EVENT_SEVERITY)]
        for day, severity in zip(telemetry.local_day(events["ts_start"]), events["severity"].astype(str).str.upper()):
            counts[(day, severity)] = counts.get((day, severity), 0) + 1
    result.low = [counts.get((day, "LOW"), 0) for day in days]
    result.medium = [counts.get((day, "MEDIUM"), 0) for day in days]
    result.high = [counts.get((day, "HIGH"), 0) for day in days]

    def share(part: Sequence[pd.Timestamp]) -> Optional[float]:
        total = sum(counts.get((day, s), 0) for day in part for s in ("LOW", "MEDIUM", "HIGH"))
        return None if total <= 0 else 100.0 * sum(counts.get((day, s), 0) for day in part for s in ("MEDIUM", "HIGH")) / total

    recent_days = list(pd.date_range(ctx.alert_day - pd.Timedelta(days=HEADLINE_RECENT_DAYS - 1), ctx.alert_day, freq="D"))
    previous_days = list(pd.date_range(recent_days[0] - pd.Timedelta(days=HEADLINE_PREVIOUS_DAYS), recent_days[0] - pd.Timedelta(days=1), freq="D"))
    result.recent = share(recent_days)
    result.previous = share(previous_days) if result.recent is not None else None
    result.chip = chip_of(result.recent, result.previous)
    if not any(result.low) and not any(result.medium) and not any(result.high):
        result.reason = v2.NO_EVENTS
    return result


def local(frame_or_series):
    """UTC-naive times to the America/Santiago wall clock the page shows."""
    return to_local_naive(frame_or_series)

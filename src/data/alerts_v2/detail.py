"""Everything the Vista Detallada needs about ONE V2 alert, computed from the V2 tables only.

``load_context`` reads the alert's own evidence (never the 12,000-row context evidence of a replay
alert: only the ``TRIGGER`` / ``SUPPORT`` / ``CORROBORATION`` roles), its trigger pre-alert and the oil
sample, and applies the badge rules of :mod:`src.data.alerts_v2.status`.

``signal_window`` / ``event_window`` / ``trend`` build the data of the two telemetry sub-tabs. They
return plain dataclasses of DataFrames and numbers: the page decides how to draw them, and every
"there is nothing to draw" case carries a reason code instead of an empty frame, so the page can
say why (spec 2, change 9: missing data is visible, never blank and never zero).

Times in every frame are UTC and naive; ``Chile days`` are America/Santiago calendar days.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from src.data.alerts_v2 import oil as oil_v2, status, store, telemetry
from src.utils.date_utils import to_local_naive, to_utc_naive

logger = logging.getLogger(__name__)

SIGNAL, EVENT, OIL = "SIGNAL", "EVENT", "OIL"
LIVE_RULE = telemetry.LIVE_RULE_ID
SANTIAGO = "America/Santiago"

# Reasons a view has nothing to draw (the page translates them).
NO_MINUTE_DATA = "no_minute_data"          # the period has no minute rows
NO_SIGNAL_DATA = "no_signal_data"          # the signals asked for are not in the minute table
NO_SIGNALS = "no_signals"                  # the component has no signal
NO_EVENTS = "no_events"
LIMITS_UNAVAILABLE = "limits_unavailable"

# Why the limits of a window cannot be drawn (the page words each one).
LIMITS_NO_VERSION = "version"              # the pre-alert's limits_version is not in the limits folder
LIMITS_NO_STATES = "states"                # the minutes' operating states are not the ones the limits are written for

WINDOW_BEFORE = pd.Timedelta(minutes=90)
WINDOW_AFTER = pd.Timedelta(minutes=10)
EVENT_WINDOW = pd.Timedelta(hours=24)
TREND_WEEKS = 12
RECENT_WEEKS = 4


def _missing(value: Any) -> bool:
    return value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)) or (isinstance(value, str) and not value.strip())


def _ts(value: Any) -> Optional[pd.Timestamp]:
    if _missing(value):
        return None
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert("UTC").tz_localize(None)
    return stamp


def local_day(utc_naive: pd.Timestamp) -> pd.Timestamp:
    return to_local_naive(utc_naive).normalize()


def day_bounds_utc(day: pd.Timestamp) -> Tuple[pd.Timestamp, pd.Timestamp]:
    """``[start, end)`` in UTC-naive of a Chile calendar day."""
    start = to_utc_naive(pd.Timestamp(day).normalize(), source_tz=SANTIAGO)
    end = to_utc_naive(pd.Timestamp(day).normalize() + pd.Timedelta(days=1), source_tz=SANTIAGO)
    if pd.isna(start):  # DST edge: midnight does not exist, use the next hour
        start = to_utc_naive(pd.Timestamp(day).normalize() + pd.Timedelta(hours=1), source_tz=SANTIAGO)
    if pd.isna(end):
        end = to_utc_naive(pd.Timestamp(day).normalize() + pd.Timedelta(days=1, hours=1), source_tz=SANTIAGO)
    return start, end


# ----------------------------------------------------------------------------- context
@dataclass
class FiredLine:
    """What fired the signal alert, from the trigger pre-alert's ``score`` and ``threshold``."""

    kind: str                          # FRACTION (share of minutes out of limit) | SCORE (points)
    score: Optional[float]
    threshold: Optional[float]
    level: Optional[str] = None        # MARGINAL / CONDEMNING / CRITICAL (FRACTION)
    direction: Optional[str] = None    # ABOVE / BELOW
    window_kind: Optional[str] = None  # ROLLING / LOCAL_DAY
    window_minutes: Optional[int] = None
    peak_value: Optional[float] = None


@dataclass
class AlertContext:
    client: str
    alert_id: str
    row: pd.Series
    trigger_kind: str
    evidence: pd.DataFrame
    pre_alert: Optional[pd.Series]
    metrics: Dict[str, Any]
    trigger_signal: Optional[str]
    corroborated: bool
    corroboration_days: List[pd.Timestamp]
    corroboration_signals: List[str]
    support_signals: List[str]
    trigger_event_ids: List[str]
    oil: oil_v2.OilContext
    oil_applicable: bool
    telemetry_applicable: bool
    telemetry_badge: status.Badge
    oil_badge: status.Badge
    report_date: Optional[pd.Timestamp] = None   # oil alerts: report date of the trigger sample
    corroboration_pre_alert: Optional[pd.Series] = None   # the telemetry pre-alert behind the CORROBORATION evidence

    @property
    def alert_day(self) -> pd.Timestamp:
        return pd.Timestamp(self.row["alert_date"]).normalize()

    @property
    def alert_time(self) -> pd.Timestamp:
        return pd.Timestamp(self.row["Timestamp"])

    @property
    def unit(self) -> str:
        return str(self.row["UnitId"])

    @property
    def component(self) -> str:
        return str(self.row.get("component") or "")

    @property
    def position(self) -> Optional[str]:
        value = self.row.get("position")
        return None if _missing(value) else str(value)


def _keys(row: pd.Series) -> Dict[str, Any]:
    return store.parse_json(row.get("keys"))


def _evidence_times(evidence: pd.DataFrame) -> pd.DataFrame:
    if evidence.empty:
        return evidence
    evidence = evidence.copy()
    for column in ("time_start", "time_end"):
        evidence[column] = telemetry.naive_utc(evidence[column])
    return evidence


def _signal_ids(rows: pd.DataFrame) -> List[str]:
    out: List[str] = []
    for keys in rows["keys"] if not rows.empty else []:
        for signal in _keys_signal_ids(keys):
            if signal not in out:
                out.append(signal)
    return out


def _keys_signal_ids(keys: Any) -> List[str]:
    ids = store.parse_json(keys).get("signal_ids") or []
    return [str(item) for item in ids if not _missing(item)]


def trigger_kind_of(row: pd.Series, evidence: pd.DataFrame) -> str:
    """SIGNAL / EVENT / OIL: what the trigger evidence is (the dashboard never infers it from labels)."""
    trigger = evidence[evidence["role"].eq("TRIGGER")] if not evidence.empty else evidence
    kinds = set(trigger["ref_type"]) if not trigger.empty else set()
    if "OIL_SAMPLE" in kinds:
        return OIL
    if "TELEMETRY_EVENT" in kinds:
        return EVENT
    if "TELEMETRY_SIGNAL_WINDOW" in kinds:
        return SIGNAL
    if str(row.get("trigger_source") or "").upper() == "OIL":
        return OIL
    return SIGNAL if not _missing(row.get("signal_id")) else EVENT


def load_context(client: str, row: pd.Series, oil_frame: Optional[pd.DataFrame] = None) -> AlertContext:
    """The detail context of one alert row (as served by the V2 loaders)."""
    client = str(client).casefold()
    alert_id = str(row["FusionID"])
    evidence = _evidence_times(store.read_evidence(client, alert_id, roles=["TRIGGER", "SUPPORT", "CORROBORATION"]))
    kind = trigger_kind_of(row, evidence)
    pre = store.read_pre_alert(client, row.get("trigger_pre_alert_id"))
    metrics = store.parse_json(None if pre is None else pre.get("metrics"))

    has_evidence = not evidence.empty
    trigger_rows = evidence[evidence["role"].eq("TRIGGER")] if has_evidence else evidence
    support_rows = evidence[evidence["role"].eq("SUPPORT") & evidence["ref_type"].eq("TELEMETRY_SIGNAL_WINDOW")] if has_evidence else evidence
    corroboration_rows = evidence[evidence["role"].eq("CORROBORATION")] if has_evidence else evidence

    trigger_signal = None
    if kind == SIGNAL:
        ids = _signal_ids(trigger_rows) or ([] if _missing(row.get("signal_id")) else [str(row["signal_id"])])
        trigger_signal = ids[0] if ids else None
    event_ids = [str(_keys(r).get("event_id")) for _, r in trigger_rows.iterrows() if _keys(r).get("event_id")] if kind == EVENT else []

    corroboration_days: List[pd.Timestamp] = []
    for _, item in corroboration_rows.iterrows():
        start, end = _ts(item.get("time_start")), _ts(item.get("time_end")) or _ts(item.get("time_start"))
        if start is None:
            continue
        for day in pd.date_range(local_day(start), local_day(end), freq="D"):
            if day not in corroboration_days:
                corroboration_days.append(day)
    corroborated = str(row.get("corroboration_status") or "").upper() == "CORROBORATED" or bool(corroboration_days)

    corroboration_pre = None
    for _, item in corroboration_rows.iterrows():
        corroboration_pre = store.read_pre_alert(client, item.get("pre_alert_id"))
        if corroboration_pre is not None:
            break

    # Oil.
    trigger_sample = oil_v2.trigger_sample_number(evidence, "TRIGGER") if has_evidence else None
    context_sample = oil_v2.trigger_sample_number(evidence, "SUPPORT") if has_evidence else None
    if oil_frame is None:
        from src.data import loaders

        oil_frame = loaders.load_oil_classified_unscoped(client)
    oil_ctx = oil_v2.oil_context(
        oil_frame, client, component=row.get("component"), position=row.get("position"), unit=row.get("UnitId"),
        alert_date=row.get("alert_date"), trigger_sample_number=trigger_sample, evidence_sample_number=context_sample,
    )
    oil_applicable = oil_ctx.reason not in (oil_v2.UNMAPPED, oil_v2.NO_OIL_DATA) or oil_ctx.sample is not None
    report_date = None
    if oil_ctx.sample is not None and kind == OIL and not _missing(oil_ctx.sample.get("reportDate")):
        report_date = pd.Timestamp(oil_ctx.sample.get("reportDate"))

    # Telemetry.
    # A telemetry-triggered alert is itself proof that telemetry applies to the component; only the other alerts depend
    # on the pipeline publishing a status for it ("No aplica" is for components that have no telemetry at all).
    telemetry_applicable = (
        str(row.get("trigger_source") or "").upper() == "TELEMETRY"
        or telemetry.covers_component(client, row.get("component"), row.get("position"))
    )
    alert_day = pd.Timestamp(row["alert_date"]).normalize()
    horizon = alert_day + pd.Timedelta(days=60)
    status_rows = pd.DataFrame()
    if telemetry_applicable:
        first_day = min([alert_day, *corroboration_days]) if corroboration_days else alert_day
        status_rows = telemetry.component_status(
            client, str(row["UnitId"]), str(row["component"]), None if _missing(row.get("position")) else str(row["position"]),
            first_day.date(), horizon.date(),
        )
    t_badge = status.telemetry_badge(
        trigger_source=row.get("trigger_source"), severity=row.get("severity"), status_rows=status_rows,
        alert_day=alert_day, corroborated=corroborated, corroboration_days=corroboration_days, applicable=telemetry_applicable,
    )
    o_badge = status.oil_badge(
        sample=oil_ctx.sample, is_trigger=str(row.get("trigger_source") or "").upper() == "OIL", applicable=oil_applicable,
        newer=oil_ctx.newer,
    )
    return AlertContext(
        client=client, alert_id=alert_id, row=row, trigger_kind=kind, evidence=evidence, pre_alert=pre, metrics=metrics,
        trigger_signal=trigger_signal, corroborated=corroborated, corroboration_days=corroboration_days,
        corroboration_signals=_signal_ids(corroboration_rows),
        support_signals=[s for s in _signal_ids(support_rows) if s != trigger_signal],
        trigger_event_ids=event_ids, oil=oil_ctx, oil_applicable=oil_applicable, telemetry_applicable=telemetry_applicable,
        telemetry_badge=t_badge, oil_badge=o_badge, report_date=report_date, corroboration_pre_alert=corroboration_pre,
    )


# ----------------------------------------------------------------------------- what fired
def fired_line(ctx: AlertContext) -> Optional[FiredLine]:
    """The one line "Disparo: ..." of a signal alert (None without a trigger pre-alert)."""
    pre = ctx.pre_alert
    if pre is None:
        return None
    rule = str(pre.get("rule_id") or "")
    metrics = ctx.metrics
    score = None if _missing(pre.get("score")) else float(pre["score"])
    threshold = None if _missing(pre.get("threshold")) else float(pre["threshold"])
    peak = metrics.get("peak_value")
    peak = None if _missing(peak) else float(peak)
    if rule == LIVE_RULE:
        return FiredLine("SCORE", score, threshold, direction=str(metrics.get("direction") or pre.get("finding") or "") or None,
                         window_minutes=metrics.get("window_minutes"), peak_value=peak)
    if rule.startswith("T_LIMIT_FRACTION"):
        return FiredLine("FRACTION", score, threshold, level=(str(metrics.get("trigger")) if metrics.get("trigger") else None),
                         direction=str(metrics.get("direction") or pre.get("finding") or "") or None,
                         window_kind=metrics.get("window_kind"), window_minutes=metrics.get("window_minutes"), peak_value=peak)
    return None


# ----------------------------------------------------------------------------- signal window
@dataclass
class SignalSeries:
    signal_id: str
    values: pd.DataFrame                              # ts (UTC naive), value, state
    role: str = "SUPPORT"                             # TRIGGER / CORROBORATING / SUPPORT / COMPONENT
    limits: Dict[Tuple[str, str], pd.DataFrame] = field(default_factory=dict)   # (direction, level) -> ts, limit


@dataclass
class SignalWindow:
    start: pd.Timestamp
    end: pd.Timestamp
    alert_time: pd.Timestamp
    series: List[SignalSeries] = field(default_factory=list)
    minutes: pd.DataFrame = field(default_factory=pd.DataFrame)       # context columns kept (GPS, state, engine)
    levels: Tuple[str, ...] = ()
    limits_ok: bool = False                           # the limits of the pre-alert's version could be resolved and matched
    limits_reason: Optional[str] = None               # LIMITS_NO_VERSION / LIMITS_NO_STATES when they could not
    minute_states: List[str] = field(default_factory=list)   # the operating states the minutes carry (named as the limits)
    missing_signals: List[str] = field(default_factory=list)  # asked for, but not a column of the minute files (or all empty)
    fired: Optional[FiredLine] = None
    reason: Optional[str] = None                      # why there is nothing to draw
    day: Optional[pd.Timestamp] = None                # the day shown (oil trigger)
    from_corroboration: bool = False


def signal_period(ctx: AlertContext) -> Tuple[pd.Timestamp, pd.Timestamp]:
    """The period of a signal alert's window: the whole evidence period, and at least 90 minutes
    before and 10 after the alert; a day rule shows the whole (Chile) day."""
    alert_time = ctx.alert_time
    start, end = alert_time - WINDOW_BEFORE, alert_time + WINDOW_AFTER
    trigger = ctx.evidence[ctx.evidence["role"].eq("TRIGGER")] if not ctx.evidence.empty else ctx.evidence
    for _, item in trigger.iterrows():
        a, b = _ts(item.get("time_start")), _ts(item.get("time_end"))
        if a is not None:
            start = min(start, a)
        if b is not None:
            end = max(end, b)
    if str(ctx.metrics.get("window_kind") or "").upper() == "LOCAL_DAY":
        day_start, day_end = day_bounds_utc(local_day(alert_time))
        start, end = min(start, day_start), max(end, day_end - pd.Timedelta(minutes=1))
    return start, end


def _limits_for(ctx: AlertContext) -> Tuple[pd.DataFrame, Tuple[str, ...], Optional[str]]:
    """``(limits, levels, model_group)`` of the pre-alert's own ``limits_version``: the trigger's for a
    signal alert, the corroborating telemetry pre-alert's for an oil alert (an oil pre-alert has no limits)."""
    pre = ctx.corroboration_pre_alert if ctx.trigger_kind == OIL else ctx.pre_alert
    live = pre is not None and str(pre.get("rule_id") or "") == LIVE_RULE
    version = None if pre is None else pre.get("limits_version")
    table, levels = telemetry.limits_table(ctx.client, version, live=live)
    return table, levels, telemetry.model_group(ctx.client, ctx.unit)


def _resolve_limits(ctx: AlertContext, minutes: pd.DataFrame, signals: Sequence[str]) -> Tuple[pd.DataFrame, Tuple[str, ...], Optional[str], bool, Optional[str]]:
    """``(limits, levels, model_group, ok, reason)`` for a window. The limits of the pre-alert's own version are matched
    to the minutes by operating state, and a state is never guessed: when none of the minutes' states is one the limits
    of the window's signals are written for, no limit is drawn and the reason says so."""
    limits, levels, group = _limits_for(ctx)
    if limits.empty:
        return limits, levels, group, False, LIMITS_NO_VERSION
    relevant = limits[limits["signal_id"].isin(list(signals))]
    if relevant.empty or "operating_state" not in minutes.columns:
        return limits, levels, group, True, None
    if not set(minutes["operating_state"].dropna().astype(str)) & set(relevant["operating_state"].astype(str)):
        return limits, levels, group, False, LIMITS_NO_STATES
    return limits, levels, group, True, None


def _series_for(
    minutes: pd.DataFrame, signal: str, role: str, limits: pd.DataFrame, levels: Tuple[str, ...], group: Optional[str],
    with_limits: bool,
) -> Optional[SignalSeries]:
    if signal not in minutes.columns:
        return None
    values = minutes[["ts", signal, "operating_state"]].rename(columns={signal: "value", "operating_state": "state"})
    values["value"] = pd.to_numeric(values["value"], errors="coerce")
    values = values.dropna(subset=["value"]).reset_index(drop=True)
    if values.empty:
        return None
    series = SignalSeries(signal, values, role)
    if with_limits and not limits.empty:
        applied = telemetry.limit_series(minutes, signal, limits, group)
        if not applied.empty:
            for direction, part in applied.groupby("direction"):
                for level in levels:
                    series.limits[(str(direction), level)] = part[["ts", level]].rename(columns={level: "limit"}).reset_index(drop=True)
    return series


def signal_window(ctx: AlertContext) -> SignalWindow:
    """Variant A (signal trigger) and variant C (oil trigger) of "Ventana de la alerta"."""
    if ctx.trigger_kind == OIL:
        return _oil_day_window(ctx)
    start, end = signal_period(ctx)
    window = SignalWindow(start=start, end=end, alert_time=ctx.alert_time, fired=fired_line(ctx))
    signals = [s for s in dict.fromkeys([ctx.trigger_signal, *ctx.support_signals, *_other_subjects(ctx)]) if s]
    if not signals:
        window.reason = NO_SIGNALS
        return window
    minutes = telemetry.minute_signals(ctx.client, ctx.unit, start, end, signals)
    if minutes.empty:
        window.reason = NO_MINUTE_DATA
        return window
    window.minutes = minutes
    limits, levels, group, window.limits_ok, window.limits_reason = _resolve_limits(ctx, minutes, signals)
    window.levels = levels
    window.minute_states = sorted(set(minutes["operating_state"].dropna().astype(str))) if "operating_state" in minutes.columns else []
    for signal in signals:
        series = _series_for(minutes, signal, "TRIGGER" if signal == ctx.trigger_signal else "SUPPORT", limits if window.limits_ok else limits.iloc[0:0], levels, group, True)
        if series is not None:
            window.series.append(series)
        else:
            window.missing_signals.append(signal)
    if not window.series:
        window.reason = NO_SIGNAL_DATA
    return window


def _other_subjects(ctx: AlertContext) -> List[str]:
    """The alert's subjects after the first (the trigger): signals that sit beside it."""
    subjects = ctx.row.get("subjects")
    if subjects is None or isinstance(subjects, str):
        return []
    try:
        return [str(item) for item in list(subjects)[1:] if not _missing(item)]
    except TypeError:
        return []


def _oil_day_window(ctx: AlertContext) -> SignalWindow:
    """Variant C: the component's signals on the sampling day (or on the day of the latest corroborating
    evidence), corroborating signals first."""
    day = ctx.corroboration_days[-1] if ctx.corroborated and ctx.corroboration_days else ctx.alert_day
    start, end = day_bounds_utc(day)
    window = SignalWindow(start=start, end=end, alert_time=ctx.alert_time, day=day, from_corroboration=bool(ctx.corroborated and ctx.corroboration_days))
    if not telemetry.has_signals(ctx.client):
        window.reason = NO_SIGNALS
        return window
    component_signals = telemetry.component_signals(ctx.client, ctx.unit, ctx.component, ctx.position)
    ordered = list(dict.fromkeys([*[s for s in ctx.corroboration_signals], *component_signals]))
    if not ordered:
        window.reason = NO_SIGNALS
        return window
    minutes = telemetry.minute_signals(ctx.client, ctx.unit, start, end - pd.Timedelta(minutes=1), ordered)
    if minutes.empty:
        window.reason = NO_MINUTE_DATA
        return window
    window.minutes = minutes
    limits, levels, group, window.limits_ok, window.limits_reason = _resolve_limits(ctx, minutes, ctx.corroboration_signals)
    window.levels = levels
    window.minute_states = sorted(set(minutes["operating_state"].dropna().astype(str))) if "operating_state" in minutes.columns else []
    for signal in ordered:
        role = "CORROBORATING" if signal in ctx.corroboration_signals else "COMPONENT"
        series = _series_for(minutes, signal, role, limits if window.limits_ok else limits.iloc[0:0], levels, group, signal in ctx.corroboration_signals)
        if series is not None:
            window.series.append(series)
        elif role == "CORROBORATING":
            window.missing_signals.append(signal)
    if not window.series:
        window.reason = NO_SIGNAL_DATA
    return window


# ----------------------------------------------------------------------------- event window
@dataclass
class EventWindow:
    start: pd.Timestamp
    end: pd.Timestamp
    alert_time: pd.Timestamp
    events: pd.DataFrame = field(default_factory=pd.DataFrame)   # + is_trigger
    reason: Optional[str] = None
    hidden_info: int = 0                                          # INFO events left out


def event_window(ctx: AlertContext) -> EventWindow:
    """Variant B: the events of the 24 hours before the alert, the trigger ones marked, INFO hidden.

    CDA and Capstone: events of the unit and component; EMIN: all events of the unit. The window is
    stretched back to include a trigger event older than 24 h (an EMIN cluster spans 72 h).
    """
    alert_time = ctx.alert_time
    start, end = alert_time - EVENT_WINDOW, alert_time
    component = None if ctx.client == "emin" else ctx.component
    events = telemetry.events(ctx.client, ctx.unit, start - pd.Timedelta(days=3), end + pd.Timedelta(minutes=1), component=component,
                              event_ids=ctx.trigger_event_ids)
    window = EventWindow(start=start, end=end, alert_time=alert_time)
    if events.empty:
        window.reason = NO_EVENTS
        return window
    events = events.copy()
    events["is_trigger"] = events["event_id"].isin(ctx.trigger_event_ids)
    trigger_starts = events.loc[events["is_trigger"], "ts_start"]
    if not trigger_starts.empty:
        window.start = min(start, trigger_starts.min())
        window.end = max(end, trigger_starts.max())
    inside = events[(events["ts_start"] >= window.start) & (events["ts_start"] <= window.end)]
    visible = inside[~inside["severity"].astype(str).str.upper().eq(telemetry.HIDDEN_EVENT_SEVERITY)]
    window.hidden_info = int(len(inside) - len(visible))
    window.events = visible.reset_index(drop=True)
    if window.events.empty:
        window.reason = NO_EVENTS
    return window


# ----------------------------------------------------------------------------- trend
@dataclass
class TrendWeek:
    start: pd.Timestamp                      # Monday (Chile day)
    end: pd.Timestamp                        # last day counted (the alert day for the last week)
    value: Optional[float] = None            # % out of limit (signals); None = sin datos
    evaluated: int = 0
    marginal: int = 0                        # minutes out of limit at ANY level (n_marginal counts the others: see below)
    condemning: int = 0                      # minutes at Condenatorio or Crítico level
    prealerts: Optional[int] = None
    low: Optional[int] = None
    medium: Optional[int] = None
    high: Optional[int] = None
    has_data: bool = False

    @property
    def events_total(self) -> Optional[int]:
        return None if self.low is None else int(self.low + self.medium + self.high)

    @property
    def red_value(self) -> Optional[float]:
        """% of evaluated time at Condenatorio or Crítico level (the red part of the bar)."""
        return None if not self.evaluated or not self.has_data else 100.0 * min(self.condemning, self.marginal) / self.evaluated

    @property
    def yellow_value(self) -> Optional[float]:
        """% of evaluated time out of limit at Marginal level only (the yellow part): the rest of ``value``."""
        return None if not self.evaluated or not self.has_data else 100.0 * max(self.marginal - self.condemning, 0) / self.evaluated


@dataclass
class Trend:
    kind: str                                # SIGNALS | EVENTS
    weeks: List[TrendWeek]
    scope: str = ""                          # trigger | component (SIGNALS)
    signals: List[str] = field(default_factory=list)
    recent: Optional[float] = None           # headline: last 4 weeks
    previous: Optional[float] = None         # headline: the 8 before
    reason: Optional[str] = None


def week_starts(alert_day: pd.Timestamp, weeks: int = TREND_WEEKS) -> List[pd.Timestamp]:
    """Mondays of the ``weeks`` weeks ending in the alert's week (oldest first)."""
    monday = pd.Timestamp(alert_day).normalize() - pd.Timedelta(days=pd.Timestamp(alert_day).weekday())
    return [monday - pd.Timedelta(weeks=offset) for offset in range(weeks - 1, -1, -1)]


def _pooled_share(weeks: Sequence[TrendWeek]) -> Optional[float]:
    evaluated = sum(week.evaluated for week in weeks)
    return None if evaluated <= 0 else 100.0 * sum(week.marginal for week in weeks) / evaluated


def trend(ctx: AlertContext) -> Trend:
    return event_trend(ctx) if not telemetry.has_signals(ctx.client) else signal_trend(ctx)


def signal_trend(ctx: AlertContext) -> Trend:
    """Weekly % of evaluated time out of limit (``signal_daily``, ``operating_state = ALL`` only) and
    the weekly telemetry pre-alerts of the component, 12 weeks ending in the alert's week and not
    after the alert's day.

    The daily counts are CUMULATIVE: ``n_marginal`` counts every minute out of limit, ``n_condemning`` those at
    Condenatorio level or worse, ``n_critical`` those at Crítico (``n_critical <= n_condemning <= n_marginal <=
    n_evaluated`` on every row of the replay data; adding the three would exceed ``n_evaluated``). So the bar's total
    is ``n_marginal / n_evaluated``, its red part ``n_condemning / n_evaluated`` and its yellow part the difference:
    a minute is never in both colours."""
    alert_day = ctx.alert_day
    starts = week_starts(alert_day)
    scope = "trigger" if ctx.trigger_kind == SIGNAL and ctx.trigger_signal else "component"
    signals = [ctx.trigger_signal] if scope == "trigger" else telemetry.component_signals(ctx.client, ctx.unit, ctx.component, ctx.position)
    result = Trend("SIGNALS", [TrendWeek(start=s, end=min(s + pd.Timedelta(days=6), alert_day)) for s in starts], scope=scope, signals=list(signals))
    if not signals:
        result.reason = NO_SIGNALS
        return result
    daily = telemetry.signal_daily(ctx.client, ctx.unit, signals, starts[0].date(), alert_day.date(), operating_state="ALL")
    if not daily.empty:
        daily = daily[daily["date"] <= alert_day].copy()
        daily["week"] = daily["date"] - pd.to_timedelta(daily["date"].dt.weekday, unit="D")
        grouped = daily.groupby("week")[["n_evaluated", "n_marginal", "n_condemning"]].sum()
        for week in result.weeks:
            if week.start in grouped.index:
                evaluated = int(grouped.loc[week.start, "n_evaluated"])
                week.evaluated, week.marginal = evaluated, int(grouped.loc[week.start, "n_marginal"])
                week.condemning = int(grouped.loc[week.start, "n_condemning"])
                week.has_data = evaluated > 0
                week.value = 100.0 * week.marginal / evaluated if evaluated > 0 else None
    pre = telemetry.telemetry_pre_alerts(
        ctx.client, ctx.unit, ctx.component, day_bounds_utc(starts[0])[0], day_bounds_utc(alert_day)[1],
    )
    counts: Dict[pd.Timestamp, int] = {}
    if not pre.empty:
        days = telemetry.local_day(pre["observed_at"])
        monday = days - pd.to_timedelta(days.dt.weekday, unit="D")
        counts = monday.value_counts().to_dict()
    for week in result.weeks:
        count = int(counts.get(week.start, 0))
        week.prealerts = count if (week.has_data or count) else None
    result.recent = _pooled_share(result.weeks[-RECENT_WEEKS:])
    result.previous = _pooled_share(result.weeks[:-RECENT_WEEKS])
    if not any(week.has_data for week in result.weeks):
        result.reason = NO_MINUTE_DATA
    return result


def event_trend(ctx: AlertContext) -> Trend:
    """EMIN: events of the unit per week by severity (Baja / Media / Alta; INFO is not counted)."""
    alert_day = ctx.alert_day
    starts = week_starts(alert_day)
    result = Trend("EVENTS", [TrendWeek(start=s, end=min(s + pd.Timedelta(days=6), alert_day)) for s in starts])
    first, last = telemetry.events_coverage(ctx.client)
    if first is None:
        result.reason = NO_EVENTS
        return result
    low_bound, high_bound = day_bounds_utc(starts[0])[0], day_bounds_utc(alert_day)[1]
    events = telemetry.events(ctx.client, ctx.unit, low_bound, high_bound)
    counts: Dict[Tuple[pd.Timestamp, str], int] = {}
    if not events.empty:
        events = events[~events["severity"].astype(str).str.upper().eq(telemetry.HIDDEN_EVENT_SEVERITY)]
        days = telemetry.local_day(events["ts_start"])
        monday = days - pd.to_timedelta(days.dt.weekday, unit="D")
        for week, severity in zip(monday, events["severity"].astype(str).str.upper()):
            counts[(week, severity)] = counts.get((week, severity), 0) + 1
    first_day, last_day = local_day(first), local_day(last)
    for week in result.weeks:
        # A week the events table cannot speak for (before its first or after its last event) is "sin datos".
        covered = week.end >= first_day and week.start <= last_day
        if not covered:
            continue
        week.low, week.medium, week.high = (counts.get((week.start, s), 0) for s in ("LOW", "MEDIUM", "HIGH"))
        week.has_data = True

    def share(weeks: Sequence[TrendWeek]) -> Optional[float]:
        total = sum(w.events_total or 0 for w in weeks)
        return None if total <= 0 else 100.0 * sum((w.medium or 0) + (w.high or 0) for w in weeks) / total

    result.recent, result.previous = share(result.weeks[-RECENT_WEEKS:]), share(result.weeks[:-RECENT_WEEKS])
    if not any(week.has_data for week in result.weeks):
        result.reason = NO_EVENTS
    return result

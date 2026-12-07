"""The three views of a signal's evidence (spec_telemetry_evidence_v3): Tendencia, % Fuera del Límite and
Distribución, and the 14-day matrix of the group's signal list.

Pure: data frames in, numbers and Plotly figures out (no Dash). Two sources feed them, and they are never mixed
(spec §5, rule 5):

* **D1**, ``signal_daily`` rows of ``operating_state = ALL``: minutes beyond each limit and valid minutes per day.
  Every zone percentage, the matrix, the headline and "Datos recibidos" come from it, always as *total over total*.
  The limits are NOT read from these rows: they belong to an operating state, so the charts that draw limits or
  readings take the rows of the **fixed operating state** (``limits_daily``; spec R4) and never fall back to ``ALL``.
* **D6**, the readings: 10-minute medians of the weekly silver files (``Telemetry_Wide_With_States``). Only the readings, the rolling median and the shape of the
  weekly distribution come from it. The rolling median is a display smoothing, not the rule's evidence.

Time. ``signal_daily`` days are local days (``window_start`` is the local midnight in UTC). The views place a
reading by its local time, so a column is one local day, labelled on its centre (noon).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from dashboard.components import telemetry_health_charts as base
from dashboard.components import telemetry_health_nodata as nodata
from dashboard.components.telemetry_health_charts import (
    ALERT_COLOR, ALERT_OUTLINE, CRITICAL_COLOR, LEVELS, LOADED_DAYS, PARTIAL_SHARE, PLOT_H, STRIP_H, GAP_H, TOP_H,
    BOTTOM_H, LEFT_W, RIGHT_W, ZONE_COLOR, empty_figure, level_label, level_series, limit_decimals, limit_sides,
    nice_ticks, spread_labels, tick_decimals, two_level, zone_minutes,
)
from dashboard.components.telemetry_health_view import format_number, limit_text, with_uom
from src.i18n import t

# --- Tabs --------------------------------------------------------------------------------------------------------

TAB_TREND, TAB_PERCENT, TAB_DISTRIBUTION = "trend", "percent", "distribution"
TABS = (TAB_TREND, TAB_PERCENT, TAB_DISTRIBUTION)

INK = "#0f172a"
READING_COLOR = "rgba(37,99,235,0.32)"
MEDIAN_COLOR = "#1e3a8a"
CELL_BG = "#f1f5f9"
WINDOWS = (14, 30, 60, 90)
SCALES_PCT = (10, 15, 20, 25, 30, 40, 50, 60, 80, 100)
DAY_MS = 86_400_000
GAP_BREAK_HOURS = 12
MATRIX_DAYS = 14
RIDGE_PITCH = 32                  # px per row (at least)
RIDGE_PEAK = 1.3                  # the tallest ridge, in rows
FEW_READINGS = 20                 # a row with fewer readings shows "Pocos datos" and no ridge
ROW_H = 16                        # the completeness row under a chart
DIST_LEFT, DIST_RIGHT = 92, 252
DIST_PLOT_PX = 808 - DIST_LEFT - DIST_RIGHT

MATRIX_COLOR = {"ok": "#bbf7d0", "alert": ALERT_COLOR, "critical": CRITICAL_COLOR}


def available_tabs(has_daily: bool, has_counts: bool, has_series: bool) -> list[str]:
    """The tabs whose data exists for the signal (R3.3). Until D6 ships Tendencia is the v1.0 chart, which needs
    only the daily rows; a tab without data is not rendered at all."""
    tabs = []
    if has_series or has_daily:
        tabs.append(TAB_TREND)
    if has_counts:
        tabs.append(TAB_PERCENT)
    if has_series and has_counts:
        tabs.append(TAB_DISTRIBUTION)
    return tabs


def default_tab(tabs: list[str], requested: Optional[str]) -> Optional[str]:
    if requested in tabs:
        return requested
    return tabs[0] if tabs else None


# --- Days, shares and the headline (D1) ----------------------------------------------------------------------

def day_index(end: date, days: int) -> pd.DatetimeIndex:
    return pd.date_range(end - timedelta(days=days - 1), end, freq="D")


def day_frame(daily: pd.DataFrame, end: date, days: int = LOADED_DAYS) -> pd.DataFrame:
    """One row per local day of the last ``days`` days (rows missing from the publication are all-NaN)."""
    index = day_index(end, days)
    if daily is None or daily.empty:
        return pd.DataFrame(index=index)
    frame = daily.assign(date=pd.to_datetime(daily["date"])).drop_duplicates("date", keep="last").set_index("date")
    return frame.reindex(index)


def valid_minutes(frame: pd.DataFrame) -> pd.Series:
    """The day's valid minutes; a day without them (or without a row) has no data. NaN, never zero."""
    column = "n_valid" if "n_valid" in frame else ("n_evaluated" if "n_evaluated" in frame else None)
    if column is None:
        return pd.Series(np.nan, index=frame.index)
    valid = pd.to_numeric(frame[column], errors="coerce")
    return valid.where(valid > 0)


@dataclass
class Shares:
    """The exclusive share of each day's valid minutes inside each zone (D1, ``ALL``)."""
    days: pd.DatetimeIndex
    valid: pd.Series              # valid minutes; NaN on a day without data
    minutes: pd.DataFrame         # exclusive minutes: marginal / condemning / critical
    pct: pd.DataFrame             # the same as a percentage of the valid minutes
    two: pd.DataFrame             # exclusive minutes in the two display levels: alert / critical (spec R5)
    two_pct: pd.DataFrame         # the same as a percentage of the valid minutes
    nodata: pd.Series             # no valid minutes (or counts not published for the day)
    partial: pd.Series            # fewer than PARTIAL_SHARE of the usual valid minutes
    usual: Optional[float]


def shares(daily: pd.DataFrame, end: date, days: int = LOADED_DAYS) -> Optional[Shares]:
    """``None`` when the ETL does not publish the counts (D1)."""
    frame = day_frame(daily, end, days)
    zones = zone_minutes(frame) if not frame.empty and len(frame.columns) else None
    if zones is None:
        return None
    valid = valid_minutes(frame)
    counted = zones["marginal"].notna()
    usable = valid.notna() & counted
    minutes = zones.where(usable)
    pct = minutes.div(valid.where(usable), axis=0) * 100
    two = two_level(minutes)
    two_pct = two.div(valid.where(usable), axis=0) * 100
    usual = float(valid.dropna().median()) if valid.notna().any() else None
    partial = usable & (valid < PARTIAL_SHARE * usual) if usual else pd.Series(False, index=frame.index)
    return Shares(days=frame.index, valid=valid, minutes=minutes, pct=pct, two=two, two_pct=two_pct, nodata=~usable,
                  partial=partial, usual=usual)


@dataclass
class Received:
    """The data received per day (D4): valid minutes of the ``ALL`` rows. A day without them is NaN, never zero."""
    days: pd.DatetimeIndex
    valid: pd.Series
    nodata: pd.Series
    share: pd.Series              # valid ÷ 1440, at most 1


def received(daily: pd.DataFrame, end: date, days: int = LOADED_DAYS) -> Optional[Received]:
    """``None`` when the ETL publishes no valid-minute count at all (no badge, no completeness row)."""
    frame = day_frame(daily, end, days)
    if frame.empty or ("n_valid" not in frame and "n_evaluated" not in frame):
        return None
    valid = valid_minutes(frame)
    return Received(days=frame.index, valid=valid, nodata=valid.isna(), share=nodata.shares_received(valid))


def received_summary(daily: pd.DataFrame, end: date, days: int) -> Optional[dict]:
    """The "Datos recibidos" badge of the window: total over total, the periods without data and the longest."""
    rc = received(daily, end)
    if rc is None:
        return None
    window = day_index(end, days)
    return nodata.summary(window, rc.valid.loc[window], rc.nodata.loc[window])


def out_share(s: Shares, first: date, last: date) -> Optional[float]:
    """Minutes beyond the lowest limit ÷ valid minutes over [first, last], total over total; ``None`` without
    valid minutes."""
    window = (s.days >= pd.Timestamp(first)) & (s.days <= pd.Timestamp(last)) & ~s.nodata.values
    valid = float(s.valid[window].sum())
    if valid <= 0:
        return None
    return float(s.minutes[window].sum().sum()) / valid * 100


def headline(s: Optional[Shares], end: date) -> dict:
    """The two figures of % Fuera del Límite: the last 7 days and the 28 days before, and the neutral chip."""
    if s is None:
        return {"last7": None, "prev28": None, "chip": None}
    last7 = out_share(s, end - timedelta(days=6), end)
    prev = out_share(s, end - timedelta(days=34), end - timedelta(days=7))
    chip = None
    if last7 is not None and prev is not None:
        a, b = round(last7, 1), round(prev, 1)
        chip = "up" if a > b else ("down" if a < b else "same")
    return {"last7": last7, "prev28": prev, "chip": chip}


def pct_text(value: Optional[float], decimals: int = 1) -> str:
    return "—" if value is None else format_number(value, decimals) + " %"


def pct_scale(largest_total: float) -> int:
    """The round top of the % axis: the smallest of the table that is ≥ 1,08 × the largest daily total; never
    below 10."""
    for candidate in SCALES_PCT:
        if candidate >= 1.08 * (largest_total or 0):
            return candidate
    return 100


# --- Matrix of the signal list ----------------------------------------------------------------------------------

def matrix_cells(daily: pd.DataFrame, end: date, days: int = MATRIX_DAYS) -> list[dict]:
    """Worst zone of each of the last ``days`` days of the ``ALL`` rows (R1.6): ``nodata`` without a row or valid
    minutes; ``unavailable`` when the zone counts are not published (grey, never shown as normal); else
    ``critical`` for a minute beyond the Condenatorio or Crítico limit, ``alert`` for one beyond Marginal, ``ok``
    for a valid day with nothing beyond a limit."""
    s = shares(daily, end)
    valid = valid_minutes(day_frame(daily, end))
    out = []
    for day in day_index(end, days):
        stamp = pd.Timestamp(day)
        if pd.isna(valid.get(stamp)):
            kind = "nodata"
        elif s is None or bool(s.nodata[stamp]):
            kind = "unavailable"
        else:
            m = s.two.loc[stamp]
            kind = "critical" if m["critical"] > 0 else "alert" if m["alert"] > 0 else "ok"
        out.append({"day": day.date(), "kind": kind})
    return out


def matrix_kind_text(kind: str) -> str:
    return {"ok": t("telemetry_health.matrix_ok"), "alert": t("telemetry_health.zone_alert"),
            "critical": t("telemetry_health.zone_critical"), "nodata": t("telemetry_health.matrix_nodata"),
            "unavailable": t("telemetry_health.limits_unavailable")}[kind]


def matrix_label(cells: list[dict]) -> str:
    """Text alternative: "Últimos 14 días, peor zona de cada día: 4 crítico, 6 alerta, 3 sin hallazgos, 1 sin datos"."""
    order = ("critical", "alert", "ok", "nodata", "unavailable")
    words = {kind: matrix_kind_text(kind).lower() for kind in order}
    parts = [f"{sum(1 for c in cells if c['kind'] == kind)} {words[kind]}" for kind in order
             if any(c["kind"] == kind for c in cells)]
    return t("telemetry_health.matrix_label", days=len(cells), parts=", ".join(parts))


# --- Local time -----------------------------------------------------------------------------------------------

def _offsets(daily: pd.DataFrame) -> Optional[pd.DataFrame]:
    if daily is None or daily.empty or "window_start" not in daily:
        return None
    rows = daily[["date", "window_start"]].dropna().copy()
    if rows.empty:
        return None
    rows["window_start"] = pd.to_datetime(rows["window_start"], utc=True).astype("datetime64[ns, UTC]")
    rows["date"] = pd.to_datetime(rows["date"]).astype("datetime64[ns]")
    return rows.sort_values("window_start").drop_duplicates("window_start").reset_index(drop=True)


def local_times(ts: pd.Series, daily: pd.DataFrame) -> pd.Series:
    """The readings' UTC instants as naive local times: ``date + (ts - window_start)`` of the local day that
    holds them (daylight saving included); one fixed offset for what lies outside the published days."""
    ts = pd.to_datetime(ts, utc=True)
    rows = _offsets(daily)
    if rows is None or ts.empty:
        return ts.dt.tz_localize(None)
    fixed = (rows["window_start"].dt.tz_localize(None) - rows["date"]).median()
    left = pd.DataFrame({"ts": ts.dt.as_unit("ns").values, "_i": np.arange(len(ts))}).sort_values("ts")
    left["ts"] = pd.to_datetime(left["ts"], utc=True).astype("datetime64[ns, UTC]")
    merged = pd.merge_asof(left, rows, left_on="ts", right_on="window_start", direction="backward")
    inside = merged["window_start"].notna() & ((merged["ts"] - merged["window_start"]) < pd.Timedelta(hours=25))
    local = (merged["date"] + (merged["ts"] - merged["window_start"])).where(inside, merged["ts"].dt.tz_localize(None) - fixed)
    result = pd.Series(local.values, index=merged["_i"].values).sort_index()
    result.index = ts.index
    return result


def local_moment(moment, daily: pd.DataFrame) -> Optional[tuple[pd.Timestamp, date]]:
    """(local time, local day) of one instant, e.g. ``trigger_observed_start``."""
    if moment is None or pd.isna(moment):
        return None
    series = pd.Series([pd.Timestamp(moment)])
    when = local_times(series, daily).iloc[0]
    return when, when.date()


# --- Readings (D6) ------------------------------------------------------------------------------------------------

def prepare_readings(series: pd.DataFrame, daily: pd.DataFrame, end: date, days: int) -> pd.DataFrame:
    """The readings of the visible days as ``x`` (local time) and ``value``, sorted."""
    if series is None or series.empty:
        return pd.DataFrame({"x": pd.to_datetime([]), "value": []})
    frame = pd.DataFrame({"x": local_times(series["ts"], daily).values,
                          "value": pd.to_numeric(series["value"], errors="coerce").values}).dropna()
    first = pd.Timestamp(end - timedelta(days=days - 1))
    frame = frame[(frame["x"] >= first) & (frame["x"] < pd.Timestamp(end) + pd.Timedelta(days=1))]
    return frame.sort_values("x").reset_index(drop=True)


def resolution_minutes(readings: pd.DataFrame) -> int:
    if len(readings) < 2:
        return 10
    gaps = readings["x"].diff().dropna().dt.total_seconds() / 60
    gaps = gaps[gaps > 0]
    return max(1, int(round(float(gaps.median())))) if not gaps.empty else 10


def rolling_median(readings: pd.DataFrame, window_hours: int, resolution: int) -> pd.DataFrame:
    """Median of the readings in (hour − window, hour] at every full hour that has data. The hour is skipped
    when the interval holds less than one hour's worth of readings. Consecutive points more than 12 h apart are
    separated by a NaN row (the line is cut); closer ones are joined."""
    if readings.empty:
        return pd.DataFrame({"x": pd.to_datetime([]), "median": []})
    x = readings["x"].values.astype("datetime64[ns]")
    v = readings["value"].to_numpy(dtype=float)
    need = max(1, int(round(60 / max(resolution, 1))))
    hours = pd.date_range(readings["x"].min().ceil("h"), readings["x"].max().floor("h"), freq="h")
    width = np.timedelta64(int(window_hours * 3600), "s")
    rows = []
    for hour in hours:
        h = hour.to_datetime64()
        lo, hi = np.searchsorted(x, h - width, side="right"), np.searchsorted(x, h, side="right")
        if hi - lo >= need:
            rows.append((hour, float(np.median(v[lo:hi]))))
    out = pd.DataFrame(rows, columns=["x", "median"])
    if len(out) < 2:
        return out
    cut = out["x"].diff() > pd.Timedelta(hours=GAP_BREAK_HOURS)
    pieces = []
    for index, row in out.iterrows():
        if cut.iloc[index]:
            pieces.append({"x": row["x"] - pd.Timedelta(minutes=1), "median": np.nan})
        pieces.append({"x": row["x"], "median": row["median"]})
    return pd.DataFrame(pieces)


def value_range(values: np.ndarray, limits: dict[str, dict[str, pd.Series]]) -> Optional[list[float]]:
    """The value range of Tendencia and Distribución (R4.2): the 0,5th–99,5th percentile of the readings,
    extended to the Marginal and Condenatorio limits (whatever they were within the window), with ~8 % of
    padding. The Crítico limit joins only when it lies within one data span of the nearest other limit, else its
    band is clipped at the edge (the label then carries an arrow). BELOW signals work the same, mirrored."""
    values = values[~np.isnan(values)]
    if values.size == 0:
        return None
    low, high = float(np.percentile(values, 0.5)), float(np.percentile(values, 99.5))
    span = (high - low) or max(abs(high) * 0.05, 1.0)
    found = [low, high]
    for side_levels in limits.values():
        for level in ("marginal", "condemning"):
            if level in side_levels:
                found += [float(side_levels[level].min()), float(side_levels[level].max())]
        if "critical" in side_levels:
            critical = float(side_levels["critical"].iloc[-1])
            nearest = side_levels.get("condemning", side_levels.get("marginal"))
            if nearest is None or abs(critical - float(nearest.iloc[-1])) <= span:
                found.append(critical)
    lo, hi = min(found), max(found)
    pad = (hi - lo) * 0.08 or max(abs(hi) * 0.05, 1.0)
    return [lo - pad, hi + pad]


# --- Shared drawing helpers ------------------------------------------------------------------------------------

def centres(days: pd.DatetimeIndex) -> pd.DatetimeIndex:
    return days + pd.Timedelta(hours=12)


def day_ticks(days: pd.DatetimeIndex) -> dict:
    """A label (dd-mm) every 7 days (every 2 with the 14-day window) and on the last day (bold), each on the centre of
    the day's column."""
    chosen = base.day_tick_days(days)
    return {"values": [d + pd.Timedelta(hours=12) for d in chosen],
            "text": [f"{d:%d-%m}" for d in chosen[:-1]] + [f"<b>{chosen[-1]:%d-%m}</b>"]}


def zone_shapes_for(days: pd.DatetimeIndex, limits, y_lo: float, y_hi: float) -> list[dict]:
    """Horizontal zones over day columns that start at midnight (the series of limits sit on the centres)."""
    shifted = {side: {level: series.set_axis(centres(series.index)) for level, series in levels.items()}
               for side, levels in limits.items()}
    shapes = []
    for side, levels in shifted.items():
        shapes += base._zone_shapes(centres(days), levels, side, y_lo, y_hi)
    return shapes


def zone_label_annotations(limits, y_lo: float, y_hi: float, height_px: float) -> list[dict]:
    labels = base._zone_labels(limits, y_lo, y_hi)
    if not labels:
        return []
    gap = base.LABEL_GAP_PX / height_px * (y_hi - y_lo)
    placed = spread_labels([l["y"] for l in labels], y_lo, y_hi, gap)
    return [{"xref": "paper", "yref": "y", "x": 1, "y": y, "xanchor": "left", "yanchor": "middle", "xshift": 10,
             "showarrow": False, "align": "left", "font": {"size": 11, "color": "#334155"},
             "text": f"<span style='color:{label['color']}'>■</span> {label['text']}"} for label, y in zip(labels, placed)]


def trigger_marks(moment, daily: pd.DataFrame, first: pd.Timestamp, last_day: pd.Timestamp) -> Optional[dict]:
    """Where the pre-alert fired: its exact local time and day, when inside the visible window."""
    located = local_moment(moment, daily)
    if located is None:
        return None
    when, day = located
    if not (first <= pd.Timestamp(day) <= last_day):
        return None
    return {"when": when, "day": pd.Timestamp(day)}


def trigger_shapes(mark: dict, x_range: list, top_paper: float = 1.0) -> tuple[list[dict], list[dict]]:
    day, when = mark["day"], mark["when"]
    shapes = [{"type": "rect", "xref": "x", "yref": "paper", "x0": day, "x1": day + pd.Timedelta(days=1), "y0": 0,
               "y1": 1, "fillcolor": "rgba(15,23,42,.06)", "line": {"width": 0}, "layer": "below"},
              {"type": "line", "xref": "x", "yref": "paper", "x0": when, "x1": when, "y0": 0, "y1": 1,
               "line": {"color": INK, "width": 1.4, "dash": "4px,3px"}}]
    position = (when - x_range[0]) / (x_range[1] - x_range[0])
    anchor = "left" if position < 0.12 else ("right" if position > 0.82 else "center")
    shift = 0 if anchor == "center" else (-4 if anchor == "right" else 4)
    pill = {"xref": "x", "yref": "paper", "x": when, "y": 1, "yshift": 8, "xshift": shift, "xanchor": anchor,
            "yanchor": "bottom", "showarrow": False, "text": t("telemetry_health.trigger_pill", date=f"{day:%d-%m}"),
            "font": {"size": 11, "color": "#ffffff"}, "bgcolor": INK, "borderpad": 4}
    return shapes, [pill]


def trigger_outside(moment, daily: pd.DataFrame, end: date, days: int) -> Optional[date]:
    """The local day of a pre-alert that fired before the visible window (None when it is inside or unknown)."""
    located = local_moment(moment, daily)
    if located is None:
        return None
    day = located[1]
    return day if day < end - timedelta(days=days - 1) or day > end else None


def _limits_of(frame: pd.DataFrame, direction: Optional[str]) -> dict[str, dict[str, pd.Series]]:
    return {side: level_series(frame, side) for side in limit_sides(direction, frame)}


# --- Strip and bars of D1 -----------------------------------------------------------------------------------------

def _min_height(pct: pd.DataFrame, top: float, pixels: float, px: float = 2.0) -> pd.DataFrame:
    """A segment above zero is drawn at least ``px`` tall: its displayed share is raised to that height."""
    floor = top * px / pixels
    return pct.where(~((pct > 0) & (pct < floor)), floor)


def _share_hover(day: pd.Timestamp, s: Shares, rc: Optional[Received] = None) -> str:
    """Tooltip of a day: the two shares (R7.5, R8.3), the total and the data received (or "Sin datos")."""
    head = f"<b>{day:%d-%m-%Y}</b>"
    share = None if rc is None else rc.share.get(day)
    if bool(s.nodata[day]) or (rc is not None and bool(rc.nodata[day])):
        return f"{head}<br>{t('telemetry_health.hover_no_data')}"
    p = s.two_pct.loc[day]
    lines = [head, f"{t('telemetry_health.hover_alert')}: {format_number(p['alert'], 1)} %",
             f"{t('telemetry_health.hover_critical')}: {format_number(p['critical'], 1)} %",
             t("telemetry_health.hover_total", total=format_number(float(p.sum()), 1), minutes=int(s.valid[day]))]
    if share is not None and pd.notna(share):
        lines.append(nodata.day_hover(day, share, None))
    return "<br>".join(lines)


def _zone_bars(figure: go.Figure, s: Shares, days: pd.DatetimeIndex, xaxis: str, yaxis: str, top: float,
               pixels: float, width: float) -> None:
    """The two exclusive segments of each day, Alerta below and Crítico above, 0,8 px white between them; a segment
    above zero is at least 2 px tall."""
    shown = _min_height(s.two_pct.loc[days].fillna(0), top, pixels)
    for level, color in (("alert", ALERT_COLOR), ("critical", CRITICAL_COLOR)):
        figure.add_trace(go.Bar(x=list(centres(days)), y=list(shown[level]), xaxis=xaxis, yaxis=yaxis,
                                showlegend=False, hoverinfo="skip", width=width,
                                marker={"color": color, "line": {"width": 0.8, "color": "#ffffff"}}))


def _largest(series: pd.Series) -> float:
    value = series.max()
    return 0.0 if pd.isna(value) else float(value)


def _limit_frame(limits_daily: Optional[pd.DataFrame], end: date, days: int) -> pd.DataFrame:
    """The rows that hold the limits: the fixed operating state's (never ``ALL``); empty when there are none."""
    if limits_daily is None or limits_daily.empty:
        return pd.DataFrame(index=day_index(end, days))
    return day_frame(limits_daily, end, days)


def _nodata_days(rc: Optional[Received], s: Optional[Shares], days_visible: pd.DatetimeIndex) -> pd.Series:
    """The days without a valid minute in ``ALL`` over the visible window (R6)."""
    if rc is not None:
        return rc.nodata.loc[days_visible]
    if s is not None:
        return s.nodata.loc[days_visible]
    return pd.Series(True, index=days_visible)


def _received_row(shapes: list, annotations: list, rc: Optional[Received], days_visible: pd.DatetimeIndex) -> int:
    """The completeness row under the chart (R6.4); returns the pixels it needs."""
    if rc is None:
        return 0
    shapes += nodata.completeness_cells(days_visible, rc.share.loc[days_visible])
    annotations.append(nodata.completeness_label())
    return ROW_H


# --- Tendencia (D6) ----------------------------------------------------------------------------------------------

def build_trend_figure(series: pd.DataFrame, daily: pd.DataFrame, end: date, uom: Optional[str] = None,
                       moment=None, days: int = 30, smoothing: int = 6, show_readings: bool = True,
                       direction: Optional[str] = None, limits_daily: Optional[pd.DataFrame] = None) -> go.Figure:
    """Readings (≤ 10 min) of the fixed state behind, a rolling median in front, its limit zones, and under them the
    share of each day's valid minutes beyond a limit in every state (``daily``: ``ALL`` rows). The limits come from
    ``limits_daily`` (the fixed state's rows); without them the readings are drawn without zones."""
    readings = prepare_readings(series, daily, end, days)
    if readings.empty:
        return empty_figure(t("telemetry_health.chart_no_readings"))
    days_visible = day_index(end, days)
    frame = _limit_frame(limits_daily, end, days)
    limits = _limits_of(frame, direction)
    y_lo, y_hi = value_range(readings["value"].to_numpy(dtype=float), limits)
    s = shares(daily, end)
    rc = received(daily, end)
    has_strip = s is not None
    resolution = resolution_minutes(readings)
    x_range = [pd.Timestamp(days_visible[0]), pd.Timestamp(end) + pd.Timedelta(days=1)]
    inner = PLOT_H + ((GAP_H + STRIP_H) if has_strip else 0)

    figure = go.Figure()
    shapes, annotations = [], []
    shapes += zone_shapes_for(days_visible, limits, y_lo, y_hi)
    annotations += zone_label_annotations(limits, y_lo, y_hi, PLOT_H)
    if not limits:
        annotations.append({"xref": "paper", "yref": "paper", "x": 0.5, "y": 0.92, "showarrow": False,
                            "text": t("telemetry_health.limits_unavailable"), "font": {"size": 12, "color": "#475569"},
                            "bgcolor": "rgba(255,255,255,.85)"})

    nd = _nodata_days(rc, s, days_visible)
    if rc is None and s is None:                        # no counts at all: a day without readings is a day without data
        counted = readings["x"].dt.floor("D").value_counts()
        nd = pd.Series([day not in counted.index for day in days_visible], index=days_visible)
    band_shapes, band_notes = nodata.band_shapes(
        nodata.periods(days_visible, nd), days, ["y domain"] + (["y2 domain"] if has_strip else []), 1 - PLOT_H / inner / 2)
    shapes += band_shapes
    annotations += band_notes

    if show_readings:
        figure.add_trace(go.Scattergl(
            x=readings["x"], y=readings["value"], mode="markers", showlegend=False, name="",
            marker={"size": 2.4, "color": READING_COLOR}, hovertemplate="%{x|%d-%m %H:%M}<br>%{y}<extra></extra>"))
    rolling = rolling_median(readings, smoothing, resolution)
    decimals = limit_decimals(frame) if len(frame.columns) else 1
    if not rolling.empty:
        figure.add_trace(go.Scatter(x=rolling["x"], y=rolling["median"], mode="lines", showlegend=False, hoverinfo="skip",
                                    connectgaps=False, line={"color": "#ffffff", "width": 4.6}, opacity=.85))
        figure.add_trace(go.Scatter(
            x=rolling["x"], y=rolling["median"], mode="lines", showlegend=False, connectgaps=False,
            line={"color": MEDIAN_COLOR, "width": 2.4}, name="",
            hovertext=[f"<b>{x:%d-%m %H:%M}</b><br>{t('telemetry_health.hover_rolling', hours=smoothing)}: "
                       f"{with_uom(m, uom, decimals)}" if pd.notna(m) else "" for x, m in zip(rolling["x"], rolling["median"])],
            hoverinfo="text"))

    mark = trigger_marks(moment, daily, x_range[0], pd.Timestamp(end))
    if mark:
        extra_shapes, extra_notes = trigger_shapes(mark, x_range)
        shapes += extra_shapes
        annotations += extra_notes

    ticks = nice_ticks(y_lo, y_hi)
    digits = tick_decimals(ticks)
    tick_x = day_ticks(days_visible)
    row = _received_row(shapes, annotations, rc, days_visible)
    axis_x = {"type": "date", "range": x_range, "fixedrange": True, "showline": True, "linecolor": "#cbd5e1",
              "mirror": True, "showgrid": False}
    tick_style = {"tickvals": tick_x["values"], "ticktext": tick_x["text"], "tickfont": {"size": 11, "color": "#475569"},
                  "ticklabelstandoff": row}
    layout = {"yaxis": {"domain": [1 - PLOT_H / inner, 1], "range": [y_lo, y_hi], "tickvals": ticks,
                        "ticktext": [format_number(v, digits) for v in ticks], "zeroline": False, "showgrid": True,
                        "gridcolor": "#eef2f7", "tickfont": {"size": 11, "color": "#475569"}, "fixedrange": True,
                        "showline": True, "linecolor": "#cbd5e1", "mirror": True, "anchor": "x"}}
    if uom:
        annotations.append({"xref": "paper", "yref": "paper", "x": 0, "y": 1, "xanchor": "right", "yanchor": "bottom",
                            "xshift": -6, "yshift": 4, "showarrow": False, "text": uom,
                            "font": {"size": 11, "color": "#475569"}})
    if has_strip:
        top = float(pct_scale(_largest(s.two_pct.loc[days_visible].sum(axis=1))))
        for day in days_visible:
            shapes.append({"type": "rect", "xref": "x", "yref": "y2", "x0": day + pd.Timedelta(hours=1),
                           "x1": day + pd.Timedelta(hours=23), "y0": 0, "y1": top, "fillcolor": CELL_BG,
                           "line": {"width": 0}, "layer": "below"})
        _zone_bars(figure, s, days_visible, "x2", "y2", top, STRIP_H, 0.8 * DAY_MS)
        figure.add_trace(go.Scatter(x=list(centres(days_visible)), y=[top / 2] * len(days_visible), xaxis="x2", yaxis="y2",
                                    mode="markers", showlegend=False, hoverinfo="text", marker={"size": 14, "opacity": 0},
                                    hovertext=[_share_hover(day, s, rc) for day in days_visible]))
        layout["xaxis2"] = {**axis_x, **tick_style, "domain": [0, 1], "anchor": "y2", "matches": "x"}
        layout["yaxis2"] = {"domain": [0, STRIP_H / inner], "range": [0, top], "showticklabels": False, "showgrid": False,
                            "zeroline": False, "fixedrange": True, "anchor": "x2"}
        layout["xaxis"] = {**axis_x, "showticklabels": False, "anchor": "y"}
        layout.update(barmode="stack", bargap=0)
        annotations += [
            {"xref": "paper", "yref": "paper", "x": 0, "y": STRIP_H / inner, "yanchor": "bottom", "xanchor": "left",
             "yshift": 8, "showarrow": False, "text": f"<b>{t('telemetry_health.strip_share_title')}</b>",
             "font": {"size": 12, "color": INK}},
            {"xref": "paper", "yref": "y2", "x": 1, "y": top, "xanchor": "left", "yanchor": "top", "xshift": 10,
             "showarrow": False, "text": f"{int(top)} %", "font": {"size": 11, "color": "#475569"}},
            {"xref": "paper", "yref": "y2", "x": 1, "y": 0, "xanchor": "left", "yanchor": "bottom", "xshift": 10,
             "showarrow": False, "text": "0", "font": {"size": 11, "color": "#475569"}}]
        height = TOP_H + inner + BOTTOM_H + row
    else:
        layout["xaxis"] = {**axis_x, **tick_style, "anchor": "y"}
        layout["barmode"] = "overlay"
        height = TOP_H + PLOT_H + BOTTOM_H + row
    figure.update_layout(template="plotly_white", height=height, hovermode="closest", showlegend=False,
                         margin={"l": LEFT_W, "r": RIGHT_W, "t": TOP_H, "b": BOTTOM_H + row}, paper_bgcolor="rgba(0,0,0,0)",
                         plot_bgcolor="#ffffff", shapes=shapes, annotations=annotations, font={"color": INK}, **layout)
    figure.layout.meta = {"resolution": resolution}
    return figure


def periods_text(count: int) -> str:
    return t("telemetry_health.alt_periods_one") if count == 1 else t("telemetry_health.alt_periods", count=count)


def trend_alt_text(series: pd.DataFrame, daily: pd.DataFrame, end: date, signal_name: str, uom: Optional[str],
                   trigger_sentence: str, days: int, smoothing: int, direction: Optional[str] = None,
                   state_name: str = "", limits_daily: Optional[pd.DataFrame] = None) -> str:
    """R7.6: "{señal} en estado {estado}, últimos {n} días. Mediana móvil entre {a} y {b} {uom}. {frase de disparo}.
    Entre {x} % y {y} % del tiempo de cada día fuera del límite. {k} períodos sin datos.»"""
    readings = prepare_readings(series, daily, end, days)
    if readings.empty:
        return t("telemetry_health.chart_no_readings")
    rolling = rolling_median(readings, smoothing, resolution_minutes(readings))["median"].dropna()
    decimals = limit_decimals(_limit_frame(limits_daily, end, days)) if limits_daily is not None and not limits_daily.empty else 1
    parts = [t("telemetry_health.alt_intro_state", signal=signal_name, state=state_name, days=days)]
    if not rolling.empty:
        parts.append(t("telemetry_health.alt_rolling", low=format_number(rolling.min(), decimals),
                       high=with_uom(rolling.max(), uom, decimals)))
    if trigger_sentence:
        parts.append(trigger_sentence)
    s = shares(daily, end)
    window = day_index(end, days)
    if s is not None:
        totals = s.two_pct.loc[window].sum(axis=1).dropna()
        if not totals.empty and totals.max() > 0:
            parts.append(t("telemetry_health.alt_share_range", low=format_number(totals.min(), 1),
                           high=format_number(totals.max(), 1)))
    rc = received(daily, end)
    if rc is not None:
        parts.append(periods_text(len(nodata.periods(window, rc.nodata.loc[window]))))
    return ". ".join(p.rstrip(".") for p in parts) + "."


# --- % Fuera del Límite (D1) -------------------------------------------------------------------------------------

def _worst_zone(s: Shares, day: pd.Timestamp) -> str:
    return "critical" if s.two.loc[day]["critical"] > 0 else "alert"


def limit_legend(limits: dict[str, dict[str, pd.Series]]) -> list[dict]:
    """The right-margin legend of % Fuera del Límite (R8.2), worst first: "Crítico ≥ {Condenatorio}" with its muted
    sub-label, "Alerta ≥ {Marginal}". With only two published levels the lower is Alerta and the upper Crítico.
    BELOW signals read "≤"; BOTH signals list each side."""
    entries = []
    for side, levels in limits.items():
        latest = {level: float(series.iloc[-1]) for level, series in levels.items() if pd.notna(series.iloc[-1])}
        present = [level for level in LEVELS if level in latest]
        if not present:
            continue
        operator = "≥" if side == "above" else "≤"
        if len(present) > 1:
            entries.append({"color": CRITICAL_COLOR, "text": f"{t('telemetry_health.zone_critical')} {operator} {limit_text(latest[present[1]])}",
                            "sub": t("telemetry_health.zone_critical_sub")})
        entries.append({"color": ALERT_COLOR, "text": f"{t('telemetry_health.zone_alert')} {operator} {limit_text(latest[present[0]])}",
                        "sub": t("telemetry_health.zone_alert_sub")})
    return entries


def build_percent_figure(daily: pd.DataFrame, end: date, uom: Optional[str] = None, moment=None, days: int = 30,
                         direction: Optional[str] = None, limits_daily: Optional[pd.DataFrame] = None) -> go.Figure:
    """One stacked bar per day over every state (``daily``: ``ALL`` rows): the share of its valid minutes in Alerta and
    in Crítico, exclusive. The limits of the legend come from ``limits_daily`` (the fixed state); without them the
    bars still draw from the ``ALL`` counts and the limit entries are left out (R4.5)."""
    s = shares(daily, end)
    if s is None:
        return empty_figure(t("telemetry_health.limits_unavailable"))
    days_visible = day_index(end, days)
    limits = _limits_of(_limit_frame(limits_daily, end, days), direction)
    rc = received(daily, end)
    top = float(pct_scale(_largest(s.two_pct.loc[days_visible].sum(axis=1))))
    x_range = [pd.Timestamp(days_visible[0]), pd.Timestamp(end) + pd.Timedelta(days=1)]
    figure = go.Figure()
    shapes, annotations = [], []
    nd = _nodata_days(rc, s, days_visible)
    band_shapes, band_notes = nodata.band_shapes(nodata.periods(days_visible, nd), days, ["y domain"], 0.5)
    shapes += band_shapes
    annotations += band_notes
    _zone_bars(figure, s, days_visible, "x", "y", top, PLOT_H, 0.64 * DAY_MS)
    figure.add_trace(go.Scatter(x=list(centres(days_visible)), y=[top / 2] * len(days_visible), mode="markers",
                                showlegend=False, hoverinfo="text", marker={"size": 16, "opacity": 0},
                                hovertext=[_share_hover(day, s, rc) for day in days_visible]))
    mark = trigger_marks(moment, daily, x_range[0], pd.Timestamp(end))
    if mark:
        extra_shapes, extra_notes = trigger_shapes(mark, x_range)
        shapes += extra_shapes
        annotations += extra_notes
    row = _received_row(shapes, annotations, rc, days_visible)
    ticks = nice_ticks(0, top)
    tick_x = day_ticks(days_visible)
    entries = limit_legend(limits)
    y = 1.0
    for entry in entries:
        annotations.append({"xref": "paper", "yref": "paper", "x": 1, "y": y, "xanchor": "left", "yanchor": "top",
                            "xshift": 10, "showarrow": False, "align": "left", "font": {"size": 11, "color": "#334155"},
                            "text": f"<span style='color:{entry['color']}'>■</span> <b>{entry['text']}</b><br>"
                                    f"<span style='color:#64748b'>{entry['sub']}</span>"})
        y -= 0.19
    annotations.append({"xref": "paper", "yref": "paper", "x": 1, "y": y, "xanchor": "left", "yanchor": "top", "xshift": 10,
                        "showarrow": False, "align": "left", "font": {"size": 11, "color": "#64748b"},
                        "text": t("telemetry_health.bar_note")})
    annotations.append({"xref": "paper", "yref": "paper", "x": 0, "y": 1, "xanchor": "left", "yanchor": "bottom",
                        "xshift": -LEFT_W + 8, "yshift": 8, "showarrow": False, "align": "left",
                        "text": t("telemetry_health.axis_percent"), "font": {"size": 11, "color": "#475569"}})
    figure.update_layout(
        template="plotly_white", height=TOP_H + 12 + PLOT_H + BOTTOM_H + row, barmode="stack",
        bargap=0, hovermode="closest", showlegend=False, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="#ffffff",
        margin={"l": LEFT_W, "r": RIGHT_W, "t": TOP_H + 12, "b": BOTTOM_H + row},
        font={"color": INK}, shapes=shapes, annotations=annotations,
        xaxis={"type": "date", "range": x_range, "fixedrange": True, "showline": True, "linecolor": "#cbd5e1",
               "showgrid": False, "tickvals": tick_x["values"], "ticktext": tick_x["text"],
               "tickfont": {"size": 11, "color": "#475569"}, "ticklabelstandoff": row},
        yaxis={"range": [0, top], "tickvals": ticks, "ticktext": [f"{format_number(v, tick_decimals(ticks))} %" for v in ticks],
               "zeroline": False, "showgrid": True, "gridcolor": "#eef2f7", "fixedrange": True, "showline": True,
               "linecolor": "#cbd5e1", "tickfont": {"size": 11, "color": "#475569"}})
    return figure


def percent_alt_text(daily: pd.DataFrame, end: date, signal_name: str, days: int) -> str:
    """R8.4: "Porcentaje del tiempo con datos que {señal} pasó fuera del límite, por día, en todos los estados,
    últimos {n} días. Casi todos los días entre {a} y {b} %; el {fecha} llega a {c} %, en {Alerta|Crítico}.
    {k} períodos sin datos.»"""
    s = shares(daily, end)
    if s is None:
        return t("telemetry_health.limits_unavailable")
    window = day_index(end, days)
    rc = received(daily, end)
    totals = s.two_pct.loc[window].sum(axis=1).where(~s.nodata.loc[window]).dropna()
    text = t("telemetry_health.alt_percent_intro", signal=signal_name, days=days)
    if not totals.empty:
        peak = totals[::-1].idxmax()                  # the latest day with the highest share
        text += ". " + t("telemetry_health.alt_percent_range", low=format_number(float(np.percentile(totals, 10)), 1),
                         high=format_number(float(np.percentile(totals, 90)), 1), date=f"{peak:%d-%m}",
                         peak=format_number(float(totals.max()), 1),
                         level=t("telemetry_health.zone_" + _worst_zone(s, peak)))
    nd = rc.nodata.loc[window] if rc is not None else s.nodata.loc[window]
    return text + ". " + periods_text(len(nodata.periods(window, nd))) + "."


# --- Distribución (D6 + D1) --------------------------------------------------------------------------------------

def week_blocks(end: date, days: int) -> list[tuple[date, date]]:
    """⌊days ÷ 7⌋ blocks of 7 days that end on the latest data day, oldest first (not calendar weeks)."""
    rows = days // 7
    return [(end - timedelta(days=7 * (rows - k) - 1), end - timedelta(days=7 * (rows - k - 1))) for k in range(rows)]


def distribution_rows(end: date, days: int) -> list[tuple[date, date]]:
    """The rows of Distribución (K5): one per day with the 14-day window, one per block of 7 days (4 / 8 / 12) with
    30 / 60 / 90 days. Oldest first."""
    if days < 28:
        return [(end - timedelta(days=days - 1 - k),) * 2 for k in range(days)]
    return week_blocks(end, days)


def silverman(values: np.ndarray) -> float:
    """One bandwidth for every row (Silverman's rule on all the readings of the window)."""
    n = values.size
    if n < 2:
        return 1.0
    std = float(np.std(values, ddof=1))
    iqr = float(np.subtract(*np.percentile(values, [75, 25])))
    sigma = min(std, iqr / 1.34) if iqr > 0 else std
    width = 0.9 * sigma * n ** -0.2
    if width <= 0:
        spread = float(values.max() - values.min())
        width = spread / 50 if spread > 0 else max(abs(float(values.mean())) * 0.01, 0.1)
    return width


def density(values: np.ndarray, grid: np.ndarray, bandwidth: float) -> np.ndarray:
    """Gaussian density on ``grid``, normalised to unit area over it."""
    if values.size == 0:
        return np.zeros_like(grid)
    total = np.zeros_like(grid)
    for start in range(0, values.size, 2000):
        chunk = values[start:start + 2000]
        total += np.exp(-0.5 * ((grid[None, :] - chunk[:, None]) / bandwidth) ** 2).sum(axis=0)
    total /= values.size * bandwidth * math.sqrt(2 * math.pi)
    area = float(np.trapezoid(total, grid)) if hasattr(np, "trapezoid") else float(np.trapz(total, grid))
    return total / area if area > 0 else total


def zone_intervals(side: str, levels: dict[str, float], lo: float, hi: float) -> list[tuple[str, float, float]]:
    """(level, from, to) of each zone on the failing side, the outermost one running to the plot edge."""
    ordered = sorted(levels.items(), key=lambda item: item[1], reverse=side == "below")
    out = []
    for i, (level, limit) in enumerate(ordered):
        edge = ordered[i + 1][1] if i + 1 < len(ordered) else (hi if side == "above" else lo)
        a, b = sorted((limit, edge))
        a, b = max(a, lo), min(b, hi)
        if b > a:
            out.append((level, a, b))
    return out


def _slice_polygon(grid: np.ndarray, curve: np.ndarray, baseline: float, a: float, b: float) -> tuple[list, list]:
    xs = [a] + [float(x) for x in grid if a < x < b] + [b]
    ys = [float(np.interp(x, grid, curve)) + baseline for x in xs]
    return xs + [b, a], ys + [baseline, baseline]


def block_stats(readings: pd.DataFrame, blocks: list[tuple[date, date]]) -> list[np.ndarray]:
    days = readings["x"].dt.floor("D")
    out = []
    for first, last in blocks:
        mask = (days >= pd.Timestamp(first)) & (days <= pd.Timestamp(last))
        out.append(readings.loc[mask, "value"].to_numpy(dtype=float))
    return out


def block_share(s: Optional[Shares], first: date, last: date) -> Optional[float]:
    return None if s is None else out_share(s, first, last)


def block_two(s: Optional[Shares], first: date, last: date) -> Optional[tuple[float, float]]:
    """(Alerta %, Crítico %) of a row of Distribución, total over total of the ``ALL`` counts."""
    if s is None:
        return None
    window = (s.days >= pd.Timestamp(first)) & (s.days <= pd.Timestamp(last)) & ~s.nodata.values
    valid = float(s.valid[window].sum())
    if valid <= 0:
        return None
    total = s.two[window].sum()
    return float(total["alert"]) / valid * 100, float(total["critical"]) / valid * 100


def block_received(rc: Optional[Received], first: date, last: date) -> Optional[float]:
    """Σ valid minutes ÷ (1440 × days of the row), as a percentage; ``None`` when the ETL publishes no counts."""
    if rc is None:
        return None
    window = (rc.days >= pd.Timestamp(first)) & (rc.days <= pd.Timestamp(last))
    return nodata.received_total(rc.valid[window], rc.nodata[window])


def limit_label_layout(latest: dict[str, dict[str, float]], lo: float, hi: float, plot_px: float) -> list[dict]:
    """Where the limit labels of Distribución go (R9.4): two staggered rows (a third one only when the limits are so close that both are taken) above the plot (Condenatorio on the upper
    one), each label running away from its line inside the plot, the Crítico one right-aligned to its line (mirrored for
    BELOW). No label may overlap another one; a conflict moves a label to the other row or the other side."""
    span = (hi - lo) or 1.0
    width = lambda text: 6.6 * len(text) + 8
    placed: list[dict] = []
    order = {"critical": 0, "condemning": 1, "marginal": 2}
    items = [(side, level, limit) for side, levels in latest.items() for level, limit in levels.items()]
    items.sort(key=lambda item: order[item[1]])
    for side, level, limit in items:
        x = min(max(limit, lo), hi)
        beyond = limit > hi if side == "above" else limit < lo
        operator = "≥" if side == "above" else "≤"
        text = f"{level_label(level)} {operator} {limit_text(limit)}" + (" →" if beyond and side == "above" else " ←" if beyond else "")
        px = (x - lo) / span * plot_px
        outward = "left" if side == "above" else "right"            # the label text runs to the right of an ABOVE line
        inward = "right" if side == "above" else "left"
        anchors = [inward, outward] if level == "critical" else [outward, inward]
        rows = [1, 0, 2] if level == "condemning" else [0, 1, 2]
        choice = None
        for row in rows:
            for anchor in anchors:
                a, b = (px + 3, px + 3 + width(text)) if anchor == "left" else (px - 3 - width(text), px - 3)
                if a < -2 or b > plot_px + 2:
                    continue
                if any(o["row"] == row and not (b < o["a"] or a > o["b"]) for o in placed):
                    continue
                choice = {"row": row, "anchor": anchor, "a": a, "b": b}
                break
            if choice:
                break
        if choice is None:
            choice = {"row": rows[0], "anchor": anchors[0], "a": px, "b": px + width(text)}
        placed.append({**choice, "x": x, "text": text, "level": level, "side": side})
    return placed


def build_distribution_figure(series: pd.DataFrame, daily: pd.DataFrame, end: date, uom: Optional[str] = None,
                              days: int = 90, direction: Optional[str] = None,
                              limits_daily: Optional[pd.DataFrame] = None) -> go.Figure:
    """A ridgeline of the fixed state's readings (R9): one row per day (14-day window) or per block of 7 days ending on
    the latest data day, oldest on top. The axis is fitted to the operating band; the first row with data is drawn as a
    dashed reference over the others; the medians and p95 ticks form a drift trail. The right-hand columns come from
    ``daily`` (``ALL`` rows); the limits from ``limits_daily`` (the fixed state's rows)."""
    readings = prepare_readings(series, daily, end, days)
    rows_def = distribution_rows(end, days)
    if readings.empty or not rows_def:
        return empty_figure(t("telemetry_health.chart_no_readings"))
    weekly = days >= 28
    frame = _limit_frame(limits_daily, end, days)
    limits = _limits_of(frame, direction)
    all_values = readings["value"].to_numpy(dtype=float)
    lo, hi = value_range(all_values, limits)
    clipped = float(((all_values < lo) | (all_values > hi)).mean()) * 100
    grid = np.linspace(lo, hi, 160)
    bandwidth = silverman(all_values)
    per_row = block_stats(readings, rows_def)
    kind = ["empty" if v.size == 0 else "few" if v.size < FEW_READINGS else "ok" for v in per_row]
    curves = [density(v, grid, bandwidth) if k == "ok" else None for v, k in zip(per_row, kind)]
    peak = max((float(c.max()) for c in curves if c is not None), default=0.0) or 1.0
    heights = [None if c is None else c / peak * RIDGE_PEAK for c in curves]
    rows = len(rows_def)
    s, rc = shares(daily, end), received(daily, end)
    reference = next((k for k, h in enumerate(heights) if h is not None), None)
    latest = {side: {level: float(series_.iloc[-1]) for level, series_ in levels.items() if pd.notna(series_.iloc[-1])}
              for side, levels in limits.items()}
    intervals = [(level, a, b) for side, levels in latest.items() for level, a, b in zone_intervals(side, levels, lo, hi)]
    decimals = limit_decimals(frame) if len(frame.columns) else 1
    sides = {"BELOW": ("p05",), "BOTH": ("p05", "p95")}.get(direction or "", ("p95",))

    figure = go.Figure()
    shapes, annotations = [], []
    for level, a, b in intervals:
        shapes.append({"type": "rect", "xref": "x", "yref": "paper", "x0": a, "x1": b, "y0": 0, "y1": 1,
                       "fillcolor": ZONE_COLOR[level][0], "opacity": .8, "line": {"width": 0}, "layer": "below"})
    for side, levels in latest.items():
        for level, limit in levels.items():
            if lo <= limit <= hi:
                shapes.append({"type": "line", "xref": "x", "yref": "paper", "x0": limit, "x1": limit, "y0": 0, "y1": 1,
                               "line": {"color": ZONE_COLOR[level][1], "width": 1.25}, "layer": "below"})
    for label in limit_label_layout(latest, lo, hi, DIST_PLOT_PX):
        annotations.append({"xref": "x", "yref": "paper", "x": label["x"], "y": 1, "yshift": 6 + 16 * label["row"],
                            "xanchor": label["anchor"], "yanchor": "bottom", "xshift": 3 if label["anchor"] == "left" else -3,
                            "showarrow": False, "font": {"size": 11, "color": ZONE_COLOR[label["level"]][1]},
                            "text": f"<b>{label['text']}</b>"})

    medians, ticks_hi, ticks_lo = [], [], []
    for k, (first, last) in enumerate(rows_def):                       # oldest first, so newer rows draw on top
        baseline = float(rows - 1 - k)
        newest = k == rows - 1
        share_in = block_received(rc, first, last)
        weak = share_in is not None and share_in / 100 < PARTIAL_SHARE
        bold = newest or weak
        out = block_two(s, first, last)
        out_total = block_share(s, first, last)
        label = f"{first:%d-%m}"
        annotations.append({"xref": "paper", "yref": "y", "x": 0, "y": baseline, "xanchor": "right", "yanchor": "bottom",
                            "xshift": -8, "showarrow": False, "font": {"size": 11, "color": INK if newest else "#475569"},
                            "text": f"<b>{label}</b>" if newest else label})
        for column, text, shift in ((0, pct_text(out_total), 14), (1, "—" if share_in is None else pct_text(share_in, 0), 124)):
            annotations.append({"xref": "paper", "yref": "y", "x": 1, "y": baseline, "xanchor": "left", "yanchor": "bottom",
                                "xshift": shift, "showarrow": False, "font": {"size": 12, "color": INK if bold else "#334155"},
                                "text": f"<b>{text}</b>" if bold else text})
        if kind[k] == "empty":
            shapes.append({"type": "rect", "xref": "paper", "yref": "y", "ysizemode": "pixel", "yanchor": baseline, "x0": 0,
                           "x1": 1, "y0": 0, "y1": 24, "fillcolor": nodata.NODATA_FILL, "line": {"width": 0}, "layer": "below"})
            annotations.append({"xref": "paper", "yref": "y", "x": 0.5, "y": baseline + 0.36, "showarrow": False,
                                "font": {"size": 11.5, "color": nodata.NODATA_TEXT}, "text": f"<b>{t('telemetry_health.nodata_title')}</b>"})
            continue
        shapes.append({"type": "line", "xref": "paper", "yref": "y", "x0": 0, "x1": 1, "y0": baseline, "y1": baseline,
                       "line": {"color": "rgba(148,163,184,.5)", "width": 1}, "layer": "below"})
        if kind[k] == "few":
            annotations.append({"xref": "paper", "yref": "y", "x": 0.5, "y": baseline + 0.1, "yanchor": "bottom", "showarrow": False,
                                "font": {"size": 11, "color": "#64748b"}, "text": t("telemetry_health.few_data")})
            continue
        height = heights[k]
        fill = "#e8effb" if weak else ("#8fb0ee" if newest else "#cddbf5")
        stroke = "#1e3a8a" if newest else "#5b7bc0"
        figure.add_trace(go.Scatter(
            x=list(grid) + [grid[-1], grid[0]], y=list(height + baseline) + [baseline, baseline], mode="lines", fill="toself",
            fillcolor=fill, line={"width": 0}, hoverinfo="skip", showlegend=False))
        for level, a, b in intervals:
            xs, ys = _slice_polygon(grid, height, baseline, a, b)
            if len(xs) > 4:
                figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", fill="toself", fillcolor=ZONE_COLOR[level][1],
                                            opacity=.92, line={"width": 0}, hoverinfo="skip", showlegend=False))
        figure.add_trace(go.Scatter(x=list(grid), y=list(height + baseline), mode="lines", hoverinfo="skip", showlegend=False,
                                    line={"color": stroke, "width": 1.7 if newest else 1.1, "dash": "dash" if weak else "solid"}))
        values = per_row[k]
        median = float(np.median(values))
        p05, p95 = (float(v) for v in np.percentile(values, [5, 95]))
        medians.append((median, baseline))
        if "p95" in sides:
            ticks_hi.append((p95, baseline))
        if "p05" in sides:
            ticks_lo.append((p05, baseline))
        zone_text = "" if out is None else "<br>" + t("telemetry_health.hover_zone_two", alert=format_number(out[0], 1),
                                                       critical=format_number(out[1], 1))
        span = f"{first:%d-%m}" if not weekly else f"{first:%d-%m} – {last:%d-%m}"
        figure.add_trace(go.Scatter(
            x=[median], y=[baseline], mode="markers", showlegend=False, hoverinfo="text",
            marker={"symbol": "diamond", "size": 9, "color": INK, "line": {"color": "#ffffff", "width": 1}},
            hovertext=f"<b>{span}</b><br>{t('telemetry_health.hover_median')}: {with_uom(median, uom, decimals)}"
                      f"<br>{t('telemetry_health.hover_p95')}: {with_uom(p95, uom, decimals)}"
                      f"<br>{t('telemetry_health.hover_range')}: {format_number(p05, decimals)} – {with_uom(p95, uom, decimals)}"
                      f"{zone_text}<br>{t('telemetry_health.hover_received_row', pct=pct_text(share_in, 0))}"))

    if reference is not None:                                          # the reference outline over every other ridge
        ref = heights[reference]
        xs, ys = [], []
        for k in range(rows):
            if k != reference and heights[k] is not None:
                xs += list(grid) + [None]
                ys += list(ref + float(rows - 1 - k)) + [None]
        if xs:
            figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip", showlegend=False, connectgaps=False,
                                        line={"color": "#475569", "width": 1, "dash": "dash"}))
        ref_median = float(np.median(per_row[reference]))
        shapes.append({"type": "line", "xref": "x", "yref": "paper", "x0": ref_median, "x1": ref_median, "y0": 0, "y1": 1,
                       "line": {"color": "rgba(71,85,105,.75)", "width": 1.2, "dash": "5px,3px"}})
    if len(medians) > 1:                                              # the drift trail, above every ridge
        figure.add_trace(go.Scatter(x=[m for m, _ in medians], y=[b for _, b in medians], mode="lines", hoverinfo="skip",
                                    showlegend=False, line={"color": "rgba(15,23,42,.6)", "width": 1.4}))
    for ticks in (ticks_hi, ticks_lo):
        if len(ticks) > 1:
            figure.add_trace(go.Scatter(x=[x for x, _ in ticks], y=[b for _, b in ticks], mode="lines", hoverinfo="skip",
                                        showlegend=False, line={"color": "rgba(30,58,138,.6)", "width": 1.1, "dash": "dot"}))
        if ticks:
            for color, width in (("#ffffff", 3.4), ("#1e3a8a", 1.8)):
                figure.add_trace(go.Scatter(x=[x for x, _ in ticks], y=[b + .12 for _, b in ticks], mode="markers", hoverinfo="skip",
                                            showlegend=False, marker={"symbol": "line-ns", "size": 12,
                                                                      "line": {"color": color, "width": width}}))
    if medians:
        figure.add_trace(go.Scatter(x=[m for m, _ in medians], y=[b for _, b in medians], mode="markers", hoverinfo="skip",
                                    showlegend=False, marker={"symbol": "diamond", "size": 9, "color": INK,
                                                              "line": {"color": "#ffffff", "width": 1}}))

    column = lambda text: "<b>" + text + "</b>"
    annotations += [
        {"xref": "paper", "yref": "paper", "x": 0, "y": 1, "xanchor": "left", "yanchor": "bottom", "xshift": -84, "yshift": 6,
         "showarrow": False, "font": {"size": 11, "color": "#475569"},
         "text": column(t("telemetry_health.week_from" if weekly else "telemetry_health.col_day"))},
        {"xref": "paper", "yref": "paper", "x": 1, "y": 1, "xanchor": "left", "yanchor": "bottom", "xshift": 14, "yshift": 6,
         "showarrow": False, "align": "left", "font": {"size": 11, "color": "#475569"},
         "text": column(t("telemetry_health.col_out_pct_2"))},
        {"xref": "paper", "yref": "paper", "x": 1, "y": 1, "xanchor": "left", "yanchor": "bottom", "xshift": 124, "yshift": 6,
         "showarrow": False, "align": "left", "font": {"size": 11, "color": "#475569"},
         "text": column(t("telemetry_health.col_received_2"))}]
    if clipped > 0:
        annotations.append({"xref": "paper", "yref": "paper", "x": 0, "y": 0, "xanchor": "left", "yanchor": "top", "yshift": -34,
                            "showarrow": False, "font": {"size": 11, "color": "#64748b"},
                            "text": t("telemetry_health.clipped_note", pct=format_number(clipped, 1))})
    ticks = nice_ticks(lo, hi)
    digits = tick_decimals(ticks)
    y_lo, y_hi = -0.45, rows - 1 + RIDGE_PEAK + 0.2
    plot_px = int((y_hi - y_lo) * RIDGE_PITCH)
    figure.update_layout(
        template="plotly_white", height=plot_px + 104 + 64, hovermode="closest", showlegend=False,
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="#ffffff", font={"color": INK},
        margin={"l": DIST_LEFT, "r": DIST_RIGHT, "t": 104, "b": 64}, shapes=shapes, annotations=annotations,
        xaxis={"range": [lo, hi], "tickvals": ticks, "ticktext": [format_number(v, digits) + (f" {uom}" if uom and v == ticks[-1] else "")
                                                                  for v in ticks], "showgrid": False,
               "zeroline": False, "fixedrange": True, "showline": True, "linecolor": "#cbd5e1",
               "tickfont": {"size": 11, "color": "#475569"}},
        yaxis={"range": [y_lo, y_hi], "visible": False, "fixedrange": True})
    return figure


def distribution_alt_text(series: pd.DataFrame, daily: pd.DataFrame, end: date, signal_name: str, uom: Optional[str],
                          days: int, state_name: str = "", limits_daily: Optional[pd.DataFrame] = None) -> str:
    """R9.11: the weekly (or daily) median range, the reference, the % out of limit per row and the weak rows."""
    readings = prepare_readings(series, daily, end, days)
    rows_def = distribution_rows(end, days)
    if readings.empty or not rows_def:
        return t("telemetry_health.chart_no_readings")
    per_row = block_stats(readings, rows_def)
    medians = [float(np.median(v)) for v in per_row if v.size >= FEW_READINGS]
    s, rc = shares(daily, end), received(daily, end)
    decimals = limit_decimals(_limit_frame(limits_daily, end, days)) if limits_daily is not None and not limits_daily.empty else 1
    listing = ", ".join(f"{first:%d-%m} {pct_text(block_share(s, first, last))}" for first, last in rows_def)
    weak = sum(1 for first, last in rows_def if (block_received(rc, first, last) or 100) / 100 < PARTIAL_SHARE)
    unit = "weeks" if days >= 28 else "days"
    return t("telemetry_health.alt_distribution_" + unit, signal=signal_name, state=state_name, count=len(rows_def),
             low=format_number(min(medians), decimals) if medians else "—",
             high=with_uom(max(medians), uom, decimals) if medians else "—",
             ref=with_uom(medians[0], uom, decimals) if medians else "—", list=listing, weak=weak)


def trigger_without_reading(moment, daily: pd.DataFrame, series: pd.DataFrame, end: date, days: int,
                            hours: float = 1.0) -> bool:
    """R4.7: the pre-alert fired inside the window but the fixed state has no reading within ±``hours`` h of it."""
    located = local_moment(moment, daily)
    if located is None:
        return False
    when, day = located
    if not (end - timedelta(days=days - 1) <= day <= end):
        return False
    readings = prepare_readings(series, daily, end, days)
    if readings.empty:
        return True
    return not bool(((readings["x"] - when).abs() <= pd.Timedelta(hours=hours)).any())


def how_to_read(tab: str, direction: Optional[str], smoothing: int = 6, state: str = "") -> str:
    if tab == TAB_TREND:
        return t("telemetry_health.how_trend", hours=smoothing, state=state)
    if tab == TAB_PERCENT:
        return t("telemetry_health.how_percent")
    below = direction == "BELOW"
    side = t("telemetry_health.how_side_left") if below else (
        t("telemetry_health.how_side_both") if direction == "BOTH" else t("telemetry_health.how_side_right"))
    return t("telemetry_health.how_distribution", side=side, state=state,
             tick=t("telemetry_health.how_tick_p05" if below else "telemetry_health.how_tick_p95"))



"""The evidence chart of a signal: one point per day from ``signal_daily`` (spec R9).

Two panels that share the day axis. Top: the fleet limits as coloured zones on the side where the signal fails
(``direction``), the daily range as one ribbon (p05–p95), the 7-day trend, the daily medians and the day the
pre-alert fired. Bottom (only when the ETL publishes the counts, D1): the minutes of each day the signal spent
inside each zone. 90 days are loaded, 30 or 90 are visible; there is no range slider.

Nothing is recalculated beyond what the spec allows: the 7-day rolling median and the exclusive minutes per
zone (subtracting cumulative counts).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

import pandas as pd
import plotly.graph_objects as go

from dashboard.components import telemetry_health_nodata as nodata
from dashboard.components.telemetry_health_view import (
    format_number, level_text, limit_text, value_decimals, with_uom,
)
from src.i18n import t

LOADED_DAYS = 90
VISIBLE_DAYS = 30
TREND_DAYS = 7
PARTIAL_SHARE = 0.5

# Zone colours (spec v3 §3, R5): two levels. "Alerta" is the Marginal limit; "Crítico" holds the Condenatorio and the
# Crítico limits (the three keep their published names and values in lines and labels; only the colour is two-level).
LEVELS = ("marginal", "condemning", "critical")
ALERT_COLOR, ALERT_OUTLINE, ALERT_TINT = "#e0a400", "#b88600", "#f9edcc"
CRITICAL_COLOR, CRITICAL_TINT = "#d62839", "#f8d8db"
# level -> (band tint, line / segment colour)
ZONE_COLOR = {"marginal": (ALERT_TINT, ALERT_COLOR), "condemning": (CRITICAL_TINT, CRITICAL_COLOR),
              "critical": (CRITICAL_TINT, CRITICAL_COLOR)}
TWO_LEVELS = ("alert", "critical")
LEVEL_NAME_KEY = {"marginal": "MARGINAL", "condemning": "CONDEMNING", "critical": "CRITICAL"}

RIBBON_COLOR = "rgba(157,184,232,0.55)"
TREND_COLOR = "#1e3a8a"
DOT_COLOR = "#2563eb"
MINMAX_COLOR = "#64748b"
INK = "#0f172a"
STRIP_CELL = "#f1f5f9"

# D1 (to confirm with the ETL, spec §7): per-day minutes beyond each limit in signal_daily. Cumulative
# ("beyond marginal" includes the minutes beyond the condemning limit) is assumed; a day whose counts are not
# monotonic proves they are exclusive, and they are then used as they come.
ZONE_COLUMNS = {"marginal": "n_marginal", "condemning": "n_condemning", "critical": "n_critical"}
ZONE_MINUTES_CUMULATIVE = True
STRIP_SCALES = (60, 120, 180, 240, 300, 360, 480, 600, 720, 900, 1200, 1440)

# Pixel layout (spec R9: top panel 230 px, strip 54 px at 808 px width).
PLOT_H, STRIP_H, GAP_H, TOP_H, BOTTOM_H, RIGHT_W, LEFT_W = 230, 54, 44, 44, 34, 168, 56
LABEL_GAP_PX = 16


def level_label(level: str) -> str:
    text = level_text(LEVEL_NAME_KEY[level])
    return text[:1].upper() + text[1:]


# --- Pure helpers ---------------------------------------------------------------------------------------------

def partial_days(frame: pd.DataFrame) -> pd.Series:
    """Days with less than half the usual valid minutes (the median of the loaded days with data)."""
    if "n_valid" not in frame or frame["n_valid"].dropna().empty:
        return pd.Series(False, index=frame.index)
    usual = frame["n_valid"].dropna().median()
    return frame["n_valid"].notna() & (frame["n_valid"] < PARTIAL_SHARE * usual)


def runs(mask: pd.Series) -> list[list[pd.Timestamp]]:
    """Runs of consecutive days where ``mask`` is true (a missing or partial day breaks a run)."""
    out, current = [], []
    for day, flag in mask.items():
        if flag:
            current.append(day)
        elif current:
            out.append(current)
            current = []
    if current:
        out.append(current)
    return out


def nice_ticks(low: float, high: float, max_ticks: int = 6) -> list[float]:
    """Round ticks inside [low, high]: the finest 1-2-2.5-5 step that gives at most ``max_ticks`` (4–6 for a
    usual span)."""
    span = high - low
    if span <= 0:
        return [low]
    base = 10 ** math.floor(math.log10(span / max_ticks))
    ticks: list[float] = [low]
    for step in (m * base * 10 ** k for k in (0, 1) for m in (1, 2, 2.5, 5)):
        first = math.ceil(low / step - 1e-9) * step
        ticks, value = [], first
        while value <= high + 1e-9:
            ticks.append(round(value, 10))
            value += step
        if len(ticks) <= max_ticks:
            break
    return ticks


def tick_decimals(ticks: list[float]) -> int:
    from dashboard.components.telemetry_health_view import exact_decimals

    return max((exact_decimals(v) for v in ticks), default=0)


def spread_labels(positions: list[float], low: float, high: float, min_gap: float) -> list[float]:
    """Moves label positions apart so neighbours are at least ``min_gap`` apart, inside [low, high]."""
    if not positions:
        return []
    order = sorted(range(len(positions)), key=lambda i: positions[i])
    placed = [positions[i] for i in order]
    for i in range(1, len(placed)):
        placed[i] = max(placed[i], placed[i - 1] + min_gap)
    overflow = placed[-1] - high
    if overflow > 0:
        placed[-1] = high
        for i in range(len(placed) - 2, -1, -1):
            placed[i] = min(placed[i], placed[i + 1] - min_gap)
    placed[0] = max(placed[0], low)
    for i in range(1, len(placed)):
        placed[i] = max(placed[i], placed[i - 1] + min_gap)
    result = [0.0] * len(positions)
    for slot, i in enumerate(order):
        result[i] = placed[slot]
    return result


def scale_max(total: float) -> int:
    """The round top of the minutes strip: never below 60."""
    for candidate in STRIP_SCALES:
        if total <= candidate:
            return candidate
    return int(math.ceil(total / 60.0) * 60)


def zone_minutes(frame: pd.DataFrame) -> Optional[pd.DataFrame]:
    """Exclusive minutes per zone and day (columns marginal / condemning / critical), or ``None`` when the
    ETL does not publish the counts (D1)."""
    present = {level: column for level, column in ZONE_COLUMNS.items() if column in frame}
    if not present or all(frame[column].dropna().empty for column in present.values()):
        return None
    counts = pd.DataFrame({level: pd.to_numeric(frame[present[level]], errors="coerce") if level in present
                           else 0.0 for level in LEVELS}, index=frame.index)
    cumulative = ZONE_MINUTES_CUMULATIVE
    if cumulative:
        marginal, condemning, critical = (counts[level].fillna(0) for level in LEVELS)
        if ((condemning > marginal) | (critical > condemning)).any():
            cumulative = False                      # a count above the previous one: they are exclusive
    if cumulative:
        exclusive = pd.DataFrame({
            "marginal": (counts["marginal"] - counts["condemning"].fillna(0)).clip(lower=0),
            "condemning": (counts["condemning"] - counts["critical"].fillna(0)).clip(lower=0),
            "critical": counts["critical"]}, index=frame.index)
        exclusive = exclusive.where(counts["marginal"].notna() | counts["condemning"].notna()
                                    | counts["critical"].notna())
    else:
        exclusive = counts.copy()
    return exclusive


def two_level(exclusive: pd.DataFrame) -> pd.DataFrame:
    """Alerta (beyond Marginal, below Condenatorio) and Crítico (beyond Condenatorio: Condenatorio and Crítico merged)
    from the exclusive minutes of three levels (spec v3 R5)."""
    return pd.DataFrame({"alert": exclusive["marginal"],
                         "critical": exclusive["condemning"].fillna(0) + exclusive["critical"].fillna(0)}
                        .copy()).where(exclusive["marginal"].notna() | exclusive["condemning"].notna() | exclusive["critical"].notna())


def limit_sides(direction: Optional[str], frame: pd.DataFrame) -> list[str]:
    """The sides of the signal's limits that exist for its ``direction``: ABOVE → above, BELOW → below,
    BOTH → both."""
    wanted = {"ABOVE": ("above",), "BELOW": ("below",)}.get(direction or "", ("above", "below"))
    sides = [s for s in wanted if any(f"{level}_{s}" in frame and frame[f"{level}_{s}"].notna().any()
                                      for level in LEVELS)]
    return sides


def level_series(frame: pd.DataFrame, side: str) -> dict[str, pd.Series]:
    """The limit of each level that exists, filled across days without a row so the zones stay continuous."""
    found = {}
    for level in LEVELS:
        column = f"{level}_{side}"
        if column in frame and frame[column].notna().any():
            found[level] = frame[column].ffill().bfill()
    return found


def y_limits(frame: pd.DataFrame, limits: dict[str, dict[str, pd.Series]], show_minmax: bool) -> Optional[list[float]]:
    """The y range: ribbon, medians (and min/max when shown) plus the Marginal and Condenatorio limits, with
    ~8 % of padding. The Crítico limit joins only when it is within one data span of the condemning limit;
    otherwise its band is clipped at the plot edge."""
    columns = ["p05", "p50", "p95"] + (["min", "max"] if show_minmax else [])
    data = pd.concat([frame[c] for c in columns if c in frame]).dropna() if columns else pd.Series(dtype=float)
    if data.empty:
        return None
    low, high = float(data.min()), float(data.max())
    span = (high - low) or max(abs(high) * 0.05, 1.0)
    values = [low, high]
    for side_levels in limits.values():
        for level in ("marginal", "condemning"):          # whatever they were within the window (they can step)
            if level in side_levels:
                values += [float(side_levels[level].min()), float(side_levels[level].max())]
        if "critical" in side_levels:
            critical = float(side_levels["critical"].iloc[-1])
            nearest = side_levels.get("condemning", side_levels.get("marginal"))
            if nearest is None or abs(critical - float(nearest.iloc[-1])) <= span:
                values.append(critical)
    lo, hi = min(values), max(values)
    pad = (hi - lo) * 0.08 or max(abs(hi) * 0.05, 1.0)
    return [lo - pad, hi + pad]


@dataclass
class Analysis:
    """What the chart shows, for the figure, the caption and the text alternative."""
    frame: pd.DataFrame            # visible days
    full: pd.DataFrame             # loaded days (trend is computed on them)
    partial: pd.Series
    trend: pd.Series
    zones: Optional[pd.DataFrame]
    sides: list[str]
    limits: dict[str, dict[str, pd.Series]]
    decimals: int
    trigger: Optional[date]
    trigger_visible: bool


def analyze(daily: pd.DataFrame, end: date, visible_days: int = VISIBLE_DAYS, trigger_day: Optional[date] = None,
            direction: Optional[str] = None) -> Analysis:
    days = pd.date_range(end - timedelta(days=LOADED_DAYS - 1), end, freq="D")
    frame = daily.assign(date=pd.to_datetime(daily["date"])).drop_duplicates("date", keep="last") \
        .set_index("date").reindex(days)
    partial = partial_days(frame)
    # A day with few minutes in the chosen state has a median that says little: out of the trend.
    trend = frame["p50"].where(~partial).rolling(TREND_DAYS, min_periods=3).median().where(frame["p50"].notna())
    first = pd.Timestamp(end) - pd.Timedelta(days=visible_days - 1)
    visible = frame.loc[first:]
    sides = limit_sides(direction, visible)
    limits = {side: level_series(visible, side) for side in sides}
    zones = zone_minutes(visible)
    return Analysis(frame=visible, full=frame, partial=partial.loc[first:], trend=trend.loc[first:], zones=zones,
                    sides=sides, limits=limits, decimals=limit_decimals(visible), trigger=trigger_day,
                    trigger_visible=trigger_day is not None and first.date() <= trigger_day <= end)


def limit_decimals(frame: pd.DataFrame) -> int:
    """Decimals for the values of a signal: one more than its finest limit needs (spec §3.6)."""
    values = [float(v) for level in LEVELS for side in ("above", "below") if f"{level}_{side}" in frame
              for v in frame[f"{level}_{side}"].dropna().unique()]
    return value_decimals(values)


def has_zone_minutes(daily: pd.DataFrame) -> bool:
    return daily is not None and not daily.empty and zone_minutes(daily) is not None


# --- Figure ---------------------------------------------------------------------------------------------------

def empty_figure(message: str, height: int = 260) -> go.Figure:
    figure = go.Figure()
    figure.add_annotation(text=message, showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper",
                          font={"size": 14, "color": "#475569"})
    figure.update_layout(template="plotly_white", height=height, xaxis={"visible": False}, yaxis={"visible": False},
                         margin={"l": 20, "r": 20, "t": 20, "b": 20}, paper_bgcolor="rgba(0,0,0,0)")
    return figure


def _hover(day, row, partial: bool, zones, limits, decimals: int, uom, usual, received: str = "") -> str:
    def val(key):
        return with_uom(row.get(key), uom, decimals)

    lines = [f"<b>{day:%d-%m-%Y}</b>", f"{t('telemetry_health.hover_median')}: {val('p50')}"]
    if pd.notna(row.get("p05")) and pd.notna(row.get("p95")):
        lines.append(f"{t('telemetry_health.hover_range')}: {format_number(row['p05'], decimals)} – "
                     f"{with_uom(row['p95'], uom, decimals)}")
    if pd.notna(row.get("min")) and pd.notna(row.get("max")):
        lines.append(f"{t('telemetry_health.hover_minmax')}: {format_number(row['min'], decimals)} / "
                     f"{with_uom(row['max'], uom, decimals)}")
    if zones is not None and day in zones.index and zones.loc[day].notna().any():
        z = zones.loc[day]
        lines.append(t("telemetry_health.hover_minutes", alert=int(z["alert"] or 0), critical=int(z["critical"] or 0)))
    if received:
        lines.append(received)
    parts = []
    for side, side_levels in limits.items():
        for level, series in side_levels.items():
            if day in series.index and pd.notna(series.loc[day]):
                parts.append(f"{level_label(level).lower()} {limit_text(series.loc[day])}")
    if parts:
        lines.append(f"{t('telemetry_health.hover_limits')}: " + " · ".join(parts))
    return "<br>".join(lines)


def build_evidence_figure(daily: pd.DataFrame, end: date, uom: Optional[str] = None,
                          trigger_day: Optional[date] = None, visible_days: int = VISIBLE_DAYS,
                          direction: Optional[str] = None, show_minmax: bool = False,
                          all_daily: Optional[pd.DataFrame] = None) -> go.Figure:
    """The interim chart until the readings (D6) exist. ``daily``: rows of one unit × signal in the fixed operating
    state (points and limit zones); ``all_daily``: the same signal's ``ALL`` rows, which hold the minutes beyond the
    limits, the valid minutes and so the periods without data (spec v3 R3.3). Without it ``daily`` serves both."""
    if daily is None or daily.empty or daily["p50"].dropna().empty:
        return empty_figure(t("telemetry_health.chart_no_readings"))
    a = analyze(daily, end, visible_days, trigger_day, direction)
    frame, partial = a.frame, a.partial
    decimals = a.decimals
    first = frame.index[0]
    x_range = [first - pd.Timedelta(hours=12), pd.Timestamp(end) + pd.Timedelta(hours=12)]
    y_span = y_limits(frame, a.limits, show_minmax)
    y_lo, y_hi = y_span if y_span else (0.0, 1.0)
    source = frame if all_daily is None or all_daily.empty else \
        all_daily.assign(date=pd.to_datetime(all_daily["date"])).drop_duplicates("date", keep="last") \
        .set_index("date").reindex(frame.index)
    zones_src = zone_minutes(source)
    two = two_level(zones_src) if zones_src is not None else None
    has_strip = two is not None
    has_valid = "n_valid" in source
    valid_src = pd.to_numeric(source["n_valid"], errors="coerce") if has_valid else pd.Series(float("nan"), index=frame.index)
    valid_src = valid_src.where(valid_src > 0)
    no_data = valid_src.isna() if has_valid else frame["p50"].isna()
    received = nodata.shares_received(valid_src)
    found = nodata.periods(frame.index, no_data)

    figure = go.Figure()
    shapes, annotations = [], []

    # 1. Limit zones, as stepped bands where the limits change within the window.
    for side, side_levels in a.limits.items():
        shapes += _zone_shapes(frame.index, side_levels, side, y_lo, y_hi)
    labels = _zone_labels(a.limits, y_lo, y_hi)
    if labels:
        gap = LABEL_GAP_PX / PLOT_H * (y_hi - y_lo)
        placed = spread_labels([l["y"] for l in labels], y_lo, y_hi, gap)
        for label, y in zip(labels, placed):
            annotations.append({"xref": "paper", "yref": "y", "x": 1, "y": y, "xanchor": "left", "yanchor": "middle",
                                "xshift": 10, "showarrow": False, "align": "left", "font": {"size": 11, "color": "#334155"},
                                "text": f"<span style='color:{label['color']}'>■</span> {label['text']}"})
    if not a.limits:
        annotations.append({"xref": "paper", "yref": "paper", "x": 0.5, "y": 0.92, "showarrow": False,
                            "text": t("telemetry_health.limits_unavailable"), "font": {"size": 12, "color": "#475569"},
                            "bgcolor": "rgba(255,255,255,.85)"})

    # 2. Range ribbon: p05–p95 as one area per run of valid days (an isolated day is a narrow bar).
    valid = frame["p05"].notna() & frame["p95"].notna() & ~partial if {"p05", "p95"} <= set(frame) else \
        pd.Series(False, index=frame.index)
    for run in runs(valid):
        if len(run) == 1:
            day = run[0]
            left, right = day - pd.Timedelta(hours=6), day + pd.Timedelta(hours=6)
            xs = [left, right, right, left]
            ys = [frame.at[day, "p95"], frame.at[day, "p95"], frame.at[day, "p05"], frame.at[day, "p05"]]
        else:
            xs = list(run) + list(reversed(run))
            ys = [frame.at[d, "p95"] for d in run] + [frame.at[d, "p05"] for d in reversed(run)]
        figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", fill="toself", fillcolor=RIBBON_COLOR,
                                    line={"width": 0}, hoverinfo="skip", showlegend=False))

    # 5. Min–max whiskers (optional).
    if show_minmax and {"min", "max"} <= set(frame):
        xs, ys = [], []
        for day, row in frame[["min", "max"]].dropna().iterrows():
            if partial.get(day, False):
                continue
            xs += [day, day, None]
            ys += [row["min"], row["max"], None]
        if xs:
            figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"color": MINMAX_COLOR, "width": 1},
                                        hoverinfo="skip", showlegend=False))

    # 3. Trend (breaks where a day is missing or partial) and 4. daily medians.
    figure.add_trace(go.Scatter(x=frame.index, y=a.trend, mode="lines", line={"color": TREND_COLOR, "width": 2.4},
                                connectgaps=False, hoverinfo="skip", showlegend=False))
    full_days = frame["p50"].where(~partial)
    figure.add_trace(go.Scatter(x=frame.index, y=full_days, mode="markers", showlegend=False, hoverinfo="skip",
                                marker={"color": DOT_COLOR, "size": 5.2, "line": {"color": "#ffffff", "width": 1}}))
    short = frame["p50"].where(partial)
    if short.notna().any():              # a day with few minutes is no longer a separate marker (R6.8): same dot
        figure.add_trace(go.Scatter(x=frame.index, y=short, mode="markers", showlegend=False, hoverinfo="skip",
                                    marker={"color": DOT_COLOR, "size": 5.2, "line": {"color": "#ffffff", "width": 1}}))
    usual = a.full["n_valid"].dropna().median() if "n_valid" in a.full and a.full["n_valid"].notna().any() else None
    with_data = frame[frame["p50"].notna()]
    figure.add_trace(go.Scatter(
        x=with_data.index, y=with_data["p50"], mode="markers", showlegend=False, hoverinfo="text",
        hovertext=[_hover(day, row, bool(partial.get(day, False)), two, a.limits, decimals, uom, usual,
                          nodata.day_hover(day, received.get(day), None))
                   for day, row in with_data.iterrows()],
        marker={"size": 18, "opacity": 0, "color": DOT_COLOR},
        hoverlabel={"bgcolor": "#ffffff", "font": {"color": INK, "size": 12}, "bordercolor": "#cbd5e1"}))

    # 6. Trigger marker across both panels.
    if a.trigger_visible:
        day = pd.Timestamp(a.trigger)
        shapes.append({"type": "rect", "xref": "x", "yref": "paper", "x0": day - pd.Timedelta(hours=12),
                       "x1": day + pd.Timedelta(hours=12), "y0": 0, "y1": 1, "fillcolor": "rgba(15,23,42,.06)",
                       "line": {"width": 0}, "layer": "below"})
        shapes.append({"type": "line", "xref": "x", "yref": "paper", "x0": day, "x1": day, "y0": 0, "y1": 1,
                       "line": {"color": INK, "width": 1.4, "dash": "4px,3px"}})
        position = (day - x_range[0]) / (x_range[1] - x_range[0])
        anchor = "left" if position < 0.12 else ("right" if position > 0.82 else "center")
        shift = 0 if anchor == "center" else (-4 if anchor == "right" else 4)
        annotations.append({"xref": "x", "yref": "paper", "x": day, "y": 1, "yshift": 8, "xshift": shift,
                            "xanchor": anchor, "yanchor": "bottom", "showarrow": False,
                            "text": t("telemetry_health.trigger_pill", date=f"{a.trigger:%d-%m}"),
                            "font": {"size": 11, "color": "#ffffff"}, "bgcolor": INK, "borderpad": 4})

    # Axes.
    ticks = nice_ticks(y_lo, y_hi)
    digits = tick_decimals(ticks)
    inner = PLOT_H + ((GAP_H + STRIP_H) if has_strip else 0)
    plot_domain = [1 - PLOT_H / inner, 1]
    layout_y = {"domain": plot_domain, "range": [y_lo, y_hi], "tickvals": ticks,
                "ticktext": [format_number(v, digits) for v in ticks], "zeroline": False, "showgrid": True,
                "gridcolor": "#eef2f7", "tickfont": {"size": 11, "color": "#475569"}, "fixedrange": True,
                "showline": True, "linecolor": "#cbd5e1", "mirror": True}
    layout_x = {"type": "date", "range": x_range, "fixedrange": True, "showline": True, "linecolor": "#cbd5e1",
                "mirror": True, "showgrid": False}
    day_ticks = _day_ticks(frame.index)
    tick_style = {"tickvals": day_ticks["values"], "ticktext": day_ticks["text"],
                  "tickfont": {"size": 11, "color": "#475569"}}
    if uom:
        annotations.append({"xref": "paper", "yref": "paper", "x": 0, "y": 1, "xanchor": "right", "yanchor": "bottom",
                            "xshift": -6, "yshift": 4, "showarrow": False, "text": uom,
                            "font": {"size": 11, "color": "#475569"}})

    pitch = pd.Timedelta(hours=12)             # the interim chart draws a day on its midnight: columns span ±12 h
    row_height = 16 if has_valid else 0          # the completeness row under the chart
    plot_label_y = 1 - PLOT_H / inner / 2
    band_shapes, band_notes = nodata.band_shapes(
        found, len(frame), ["y domain"] + (["y2 domain"] if has_strip else []), plot_label_y)
    shapes += [{**s, "x0": s["x0"] - pitch, "x1": s["x1"] - pitch} if s.get("x0") is not None else s for s in band_shapes]
    annotations += [{**n, "x": n["x"] - pitch} for n in band_notes]
    if has_valid:
        cell_days = frame.index - pitch
        shapes += nodata.completeness_cells(cell_days, pd.Series(received.values, index=cell_days))
        annotations.append(nodata.completeness_label())
    if has_strip:
        shapes += _strip_shapes(frame.index, two, frame["p50"])
        top = scale_max(float(two.sum(axis=1).max() or 0))
        for level in TWO_LEVELS:
            figure.add_trace(go.Bar(x=frame.index, y=two[level].where(~no_data, 0), xaxis="x2", yaxis="y2", showlegend=False,
                                    marker={"color": ALERT_COLOR if level == "alert" else CRITICAL_COLOR,
                                            "line": {"width": 0.8, "color": "#ffffff"}},
                                    hoverinfo="skip", width=0.8 * 86_400_000))
        strip_domain = [0, STRIP_H / inner]
        figure.update_layout(
            xaxis2={**layout_x, **tick_style, "domain": [0, 1], "anchor": "y2", "matches": "x", "showgrid": False,
                    "ticklabelstandoff": row_height},
            yaxis2={"domain": strip_domain, "range": [0, top], "showticklabels": False, "showgrid": False,
                    "zeroline": False, "fixedrange": True, "anchor": "x2"},
            xaxis={**layout_x, "showticklabels": False, "anchor": "y"}, barmode="stack", bargap=0)
        annotations.append({"xref": "paper", "yref": "paper", "x": 0, "y": STRIP_H / inner, "yanchor": "bottom",
                            "xanchor": "left", "yshift": 8, "showarrow": False,
                            "text": f"<b>{t('telemetry_health.strip_title_all')}</b>",
                            "font": {"size": 12, "color": INK}})
        annotations.append({"xref": "paper", "yref": "y2", "x": 1, "y": top, "xanchor": "left", "yanchor": "top",
                            "xshift": 10, "showarrow": False, "text": f"{top} min",
                            "font": {"size": 11, "color": "#475569"}})
        annotations.append({"xref": "paper", "yref": "y2", "x": 1, "y": 0, "xanchor": "left", "yanchor": "bottom",
                            "xshift": 10, "showarrow": False, "text": "0", "font": {"size": 11, "color": "#475569"}})
        height = TOP_H + inner + BOTTOM_H + row_height
    else:
        figure.update_layout(xaxis={**layout_x, **tick_style, "anchor": "y", "ticklabelstandoff": row_height})
        height = TOP_H + PLOT_H + BOTTOM_H + row_height
    figure.update_layout(
        template="plotly_white", height=height, hovermode="closest", showlegend=False,
        margin={"l": LEFT_W, "r": RIGHT_W, "t": TOP_H, "b": BOTTOM_H + row_height}, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="#ffffff", yaxis=layout_y, shapes=shapes, annotations=annotations, font={"color": INK})
    return figure


def day_tick_days(days: pd.DatetimeIndex) -> list[pd.Timestamp]:
    """The labelled days: the last one and every 7th before it (every 2nd with a 14-day window)."""
    step = 2 if len(days) <= 14 else 7
    last = days[-1]
    chosen = [d for d in days[:-1][::-1] if (last - d).days % step == 0 and (last - d).days >= step]
    return list(reversed(chosen)) + [last]


def _day_ticks(days: pd.DatetimeIndex) -> dict:
    """A label (dd-mm) every 7 days (every 2 with 14 days) and on the last day (bold)."""
    chosen = day_tick_days(days)
    return {"values": chosen, "text": [f"{d:%d-%m}" for d in chosen[:-1]] + [f"<b>{chosen[-1]:%d-%m}</b>"]}


def _runs_of_limits(days: pd.DatetimeIndex, side_levels: dict[str, pd.Series]) -> list[tuple[list, dict]]:
    """Groups consecutive days whose limits are identical: [(days, {level: value})]."""
    out, current, current_key = [], [], None
    for day in days:
        values = {level: float(series.loc[day]) for level, series in side_levels.items() if pd.notna(series.loc[day])}
        key = tuple(sorted(values.items()))
        if key != current_key and current:
            out.append((current, dict(current_key)))
            current = []
        current_key = key
        current.append(day)
    if current:
        out.append((current, dict(current_key or ())))
    return out


def _zone_shapes(days, side_levels: dict[str, pd.Series], side: str, y_lo: float, y_hi: float) -> list[dict]:
    """The coloured bands of one side: from each limit to the next one, the last one to the plot edge."""
    shapes = []
    sign = 1 if side == "above" else -1
    for run_days, values in _runs_of_limits(days, side_levels):
        x0, x1 = run_days[0] - pd.Timedelta(hours=12), run_days[-1] + pd.Timedelta(hours=12)
        ordered = [(level, values[level]) for level in LEVELS if level in values]
        ordered.sort(key=lambda item: sign * item[1])           # outward: marginal first
        for i, (level, limit) in enumerate(ordered):
            edge = ordered[i + 1][1] if i + 1 < len(ordered) else (y_hi if side == "above" else y_lo)
            lo, hi = sorted((limit, edge))
            lo, hi = max(lo, y_lo), min(hi, y_hi)
            if hi > lo:
                shapes.append({"type": "rect", "xref": "x", "yref": "y", "x0": x0, "x1": x1, "y0": lo, "y1": hi,
                               "fillcolor": ZONE_COLOR[level][0], "line": {"width": 0}, "layer": "below"})
            if y_lo <= limit <= y_hi:
                shapes.append({"type": "line", "xref": "x", "yref": "y", "x0": x0, "x1": x1, "y0": limit, "y1": limit,
                               "line": {"color": ZONE_COLOR[level][1], "width": 1.25}, "layer": "below"})
    return shapes


def _zone_labels(limits: dict[str, dict[str, pd.Series]], y_lo: float, y_hi: float) -> list[dict]:
    """One label per zone in the right margin, from the latest visible day, centred on its band; a zone beyond
    the plot edge keeps a label at the edge with an arrow."""
    labels = []
    for side, side_levels in limits.items():
        sign = 1 if side == "above" else -1
        latest = {level: float(series.iloc[-1]) for level, series in side_levels.items() if pd.notna(series.iloc[-1])}
        ordered = sorted(latest.items(), key=lambda item: sign * item[1])
        for i, (level, limit) in enumerate(ordered):
            edge = ordered[i + 1][1] if i + 1 < len(ordered) else (y_hi if side == "above" else y_lo)
            lo, hi = max(min(limit, edge), y_lo), min(max(limit, edge), y_hi)
            beyond = limit > y_hi if side == "above" else limit < y_lo
            operator = "≥" if side == "above" else "≤"
            text = f"{level_label(level)} {operator} {limit_text(limit)}"
            if beyond:
                labels.append({"y": y_hi if side == "above" else y_lo, "text": text + (" ↑" if side == "above" else " ↓"),
                               "color": ZONE_COLOR[level][1]})
            else:
                labels.append({"y": (lo + hi) / 2 if hi > lo else limit, "text": text, "color": ZONE_COLOR[level][1]})
    return labels


def _strip_shapes(days: pd.DatetimeIndex, zones: pd.DataFrame, medians: pd.Series) -> list[dict]:
    """The grey cell behind each day's column of the strip (``zones``: the two-level minutes)."""
    top = scale_max(float(zones.sum(axis=1).max() or 0))
    return [{"type": "rect", "xref": "x", "yref": "y2", "x0": day - pd.Timedelta(hours=11), "x1": day + pd.Timedelta(hours=11),
             "y0": 0, "y1": top, "fillcolor": STRIP_CELL, "line": {"width": 0}, "layer": "below"} for day in days]


# --- Text alternative and caption support ---------------------------------------------------------------------

def figure_alt_text(daily: pd.DataFrame, end: date, signal_name: str, uom: Optional[str],
                    trigger_sentence: str = "", visible_days: int = VISIBLE_DAYS,
                    direction: Optional[str] = None, all_daily: Optional[pd.DataFrame] = None) -> str:
    """"{señal}, últimos {n} días. Mediana entre {a} y {b} {uom}. {frase de disparo}. {minutos en zona}.\""""
    if daily is None or daily.empty or daily["p50"].dropna().empty:
        return t("telemetry_health.chart_no_readings")
    a = analyze(daily, end, visible_days, None, direction)
    medians = a.frame["p50"].dropna()
    parts = [t("telemetry_health.alt_intro", signal=signal_name, days=visible_days),
             t("telemetry_health.alt_range", low=format_number(medians.min(), a.decimals),
               high=with_uom(medians.max(), uom, a.decimals))]
    if trigger_sentence:
        parts.append(trigger_sentence)
    zones = a.zones
    if all_daily is not None and not all_daily.empty:
        everything = analyze(all_daily, end, visible_days, None, direction)
        zones = everything.zones
    if zones is not None:
        totals = two_level(zones).sum()
        if totals.sum() > 0:
            parts.append(t("telemetry_health.alt_minutes", alert=int(totals["alert"]), critical=int(totals["critical"])))
    return ". ".join(p.rstrip(".") for p in parts) + "."


def trigger_outside_window(daily: pd.DataFrame, end: date, trigger_day: Optional[date],
                           visible_days: int) -> bool:
    return trigger_day is not None and not (end - timedelta(days=visible_days - 1) <= trigger_day <= end)

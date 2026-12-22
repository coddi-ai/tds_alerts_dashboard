"""Figures of "Evidencia de telemetría" (spec ``spec_alerts_telemetry_evidence``): Momento de la alerta, Largo plazo,
Análisis de criticidad (days) and the daily pre-alert / event charts.

Pure builders: each takes the dataclasses of :mod:`src.data.alerts_v2.evidence` and returns a Plotly figure; nothing
here reads data. Colours, widths and label rules are the ones of the spec; every number that decides what is drawn
(y range, tick step, band labels) is a function of the data, so the tests can pin them.

Widths: a figure is responsive, so the label rule "by band width in px" assumes the nominal plot widths below.
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from dashboard.components.labels import light_tint
from src.data.alerts_v2 import evidence as ev
from src.i18n import t
from src.utils.date_utils import to_local_naive

# --- colours (spec: 3.4, 3.5, 6.3, 7.4, 8)
ZONE_ALERT, ZONE_CRITICAL = "#f9edcc", "#f8d8db"
LINE_ALERT, LINE_CRITICAL = "#e0a400", "#d62839"
OUTLINE_ALERT = "#b88600"
LINE_FIXED, LINE_OTHER = "#1e3a8a", "#94a3b8"
DOT_FIXED = "#2563eb"
GAP_FILL, GAP_LINE, GAP_TEXT = "rgba(226,232,240,0.9)", "#cbd5e1", "#475569"
MARKER, STRIP_FIXED, STRIP_TEXT = "#0f172a", "#bfdbfe", "#1e3a8a"
PRE_RECENT, PRE_OLD = "#34495e", "#8796a8"
# Event severity has two levels, drawn with the colours of Alerta and Crítico of the signal charts (one colour, one level): Baja is
# the lower level (yellow), Media and Alta the upper one (red). They are told apart by text, never by colour. INFO is not shown.
SEVERITY_LEVEL = {"LOW": "alert", "MEDIUM": "critical", "HIGH": "critical"}
CHIP_TEXT_ON_YELLOW, CHIP_TEXT_ON_RED = "#0f172a", "#ffffff"
UNKNOWN_SEVERITY = "#8a97ab"


def severity_color(severity) -> str:
    """Fill of an event of ``severity`` (Baja yellow; Media and Alta red; anything else a neutral grey, which is not a severity)."""
    level = SEVERITY_LEVEL.get(str(severity or "").upper())
    return LINE_ALERT if level == "alert" else LINE_CRITICAL if level == "critical" else UNKNOWN_SEVERITY


def severity_outline(severity) -> str:
    """Outline of that fill: yellow always carries ``#b88600`` (it is 2.2:1 on white), red its own colour."""
    return OUTLINE_ALERT if SEVERITY_LEVEL.get(str(severity or "").upper()) == "alert" else severity_color(severity)


def severity_chip(severity) -> dict:
    """``fill`` / ``text`` / ``border`` of a severity chip: yellow with dark text, red with white text (contrast >= 4.5:1)."""
    level = SEVERITY_LEVEL.get(str(severity or "").upper())
    return {"fill": severity_color(severity), "text": CHIP_TEXT_ON_YELLOW if level != "critical" else CHIP_TEXT_ON_RED, "border": severity_outline(severity)}


OLD_TINT = 0.55

# --- nominal sizes in px (the figure itself is responsive)
PLOT_PX_FULL, PLOT_PX_SMALL = 1100, 330
MARGIN_LEFT, MARGIN_RIGHT = 56, 150
MARGIN_RIGHT_BARS = 200
LABEL_MIN_GAP_PX = 16
RECENT_DAYS = 7
PCT_TOPS = (10, 15, 20, 25, 30, 40, 50, 60, 80, 100)
COUNT_TOPS = (5, 10, 15, 20, 25, 30, 40, 50, 60, 80, 100, 150, 200, 300, 400, 500)
BAR_SHARE = 0.64


class BufferedFigure(go.Figure):
    """A figure that collects its shapes and annotations and sets them once (``flush``): adding them one by one makes Plotly
    validate and copy the whole list each time, which costs seconds on a chart with a hundred shapes."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._shape_buffer: list = []
        self._annotation_buffer: list = []

    def add_shape(self, **kwargs):
        self._shape_buffer.append(kwargs)
        return self

    def add_annotation(self, **kwargs):
        self._annotation_buffer.append(kwargs)
        return self

    def flush(self) -> "BufferedFigure":
        self.update_layout(shapes=self._shape_buffer, annotations=self._annotation_buffer)
        return self


def _ms(days: float) -> float:
    return days * 86_400_000


# ----------------------------------------------------------------------------- numbers
def fmt(value: float) -> str:
    """A limit as published, with the fewest decimals that represent it (up to 3)."""
    text = f"{float(value):.3f}".rstrip("0").rstrip(".")
    return text or "0"


def nice_ticks(low: float, high: float, wanted: int = 5) -> List[float]:
    """4 to 6 round ticks inside ``[low, high]``."""
    span = high - low
    if span <= 0:
        return [low]
    raw = span / max(wanted - 1, 1)
    magnitude = 10 ** math.floor(math.log10(raw))
    best: List[float] = []
    for factor in (1, 2, 2.5, 5, 10):
        step = factor * magnitude
        first = math.ceil(low / step - 1e-9) * step
        ticks = [round(first + index * step, 10) for index in range(int((high - first) / step + 1e-9) + 1)]
        if 4 <= len(ticks) <= 6:
            return ticks
        if not best or abs(len(ticks) - wanted) < abs(len(best) - wanted):
            best = ticks
    return best


def level_class(level: str) -> str:
    """``alert`` for the mildest level of a rule, ``critical`` for the others (Condenatorio and Crítico are one colour)."""
    return "alert" if level in ("marginal", "warn") else "critical"


def level_name(level: str) -> str:
    return t(f"alerts_v2.level_{level}").capitalize()


def y_range(values: Sequence[float], limits: Sequence[ev.FlatLimit]) -> Tuple[float, float]:
    """``(low, high)`` of a signal chart: the 0.5th to 99.5th percentile of the visible readings, extended to include the
    Marginal and Condenatorio limits (the Crítico one only when it is within one data span of the previous one), plus
    about 8 % of padding. A limit left outside is clipped and labelled with an arrow."""
    data = np.asarray([v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))], dtype=float)
    if data.size == 0:
        return 0.0, 1.0
    low, high = float(np.percentile(data, 0.5)), float(np.percentile(data, 99.5))
    span = max(high - low, 1e-9)
    reached = {}
    for limit in sorted(limits, key=lambda item: (item.direction, _level_order(item.level))):
        previous = reached.get(limit.direction)
        if _level_order(limit.level) >= 2 and previous is not None and abs(limit.value - previous) > span:
            continue                                  # a Crítico limit far from the data stays outside (clipped, labelled with an arrow)
        reached[limit.direction] = limit.value
        low, high = min(low, limit.value), max(high, limit.value)
    pad = max((high - low) * 0.08, 1e-9)
    return low - pad, high + pad


def _level_order(level: str) -> int:
    return {"marginal": 0, "warn": 0, "condemning": 1, "crit": 1, "critical": 2}.get(level, 1)


def top_of(maximum: float, tops: Sequence[float], factor: float = 1.08, floor: Optional[float] = None) -> float:
    """The smallest of ``tops`` that is at least ``factor`` × ``maximum`` (never below ``floor``)."""
    needed = maximum * factor
    chosen = next((top for top in tops if top >= needed), math.ceil(needed))
    return max(chosen, floor) if floor is not None else chosen


def pct_top(max_total: float) -> float:
    """Top of a % axis: the smallest of 10, 15 ... 100 that is at least 1.08 × the largest daily total, never below 10."""
    return top_of(max_total, PCT_TOPS, floor=10)


def pct_ticks(top: float) -> List[float]:
    for step in (1, 2, 2.5, 5, 10, 20, 25, 50):
        ticks = [round(index * step, 10) for index in range(int(top / step) + 1)]
        if 4 <= len(ticks) <= 6:
            return ticks
    return [0, top]


def nudge(positions_px: Sequence[float], gap: float = LABEL_MIN_GAP_PX) -> List[float]:
    """Move labels (given as px from the bottom) apart until each is at least ``gap`` from the next, keeping their order."""
    order = sorted(range(len(positions_px)), key=lambda i: positions_px[i])
    placed = {}
    previous = None
    for index in order:
        value = positions_px[index]
        if previous is not None and value - previous < gap:
            value = previous + gap
        placed[index] = value
        previous = value
    return [placed[i] for i in range(len(positions_px))]


# ----------------------------------------------------------------------------- shared pieces
def _local(values) -> pd.Series:
    return to_local_naive(pd.Series(pd.to_datetime(values)))


def _band_text(width_px: float, unit: str, count: int, tall: bool, start: Optional[pd.Timestamp] = None, end: Optional[pd.Timestamp] = None) -> Tuple[Optional[str], float]:
    """``(text, angle)`` of a no-data band by its width. ``unit`` is ``min`` or ``days``."""
    nodata = t("alerts_v2.ev_no_data")
    if unit == "min":
        count_text = t("alerts_v2.ev_n_min", n=count)
        long_form = f"{nodata}<br>{count_text}"
        if width_px >= 56:
            return long_form, 0
        if width_px >= 12:
            return (f"{nodata} · {count_text}" if tall else nodata), -90
        return None, 0
    count_text = t("alerts_v2.ev_n_days", n=count)
    if width_px >= 120:
        span = t("alerts_v2.ev_range_days", start=start.strftime("%d-%m"), end=end.strftime("%d-%m"), n=count) if start is not None and end is not None else count_text
        return f"<b>{nodata}</b><br>{span}", 0
    if width_px >= 56:
        return f"<b>{nodata}</b><br>{count_text}", 0
    if width_px >= 12:
        return (nodata if count == 1 else f"{nodata} · {count_text}"), -90
    return None, 0


def add_band(fig: go.Figure, x0, x1, text: Optional[str], angle: float, hover: str, *, yref0: str = "paper", y0: float = 0.0, y1: float = 1.0, row_ref: str = "y", layer: str = "below") -> None:
    """One solid grey no-data band over the plot (and the strip when ``y0``..``y1`` span both)."""
    fig.add_shape(type="rect", xref="x", yref=yref0, x0=x0, x1=x1, y0=y0, y1=y1, fillcolor=GAP_FILL, line=dict(width=0), layer=layer)
    for edge in (x0, x1):
        fig.add_shape(type="line", xref="x", yref=yref0, x0=edge, x1=edge, y0=y0, y1=y1, line=dict(color=GAP_LINE, width=1), layer=layer)
    if text:
        fig.add_annotation(x=x0 + (x1 - x0) / 2, y=(y0 + y1) / 2 if yref0 == "paper" else y0 + (y1 - y0) / 2, xref="x", yref=yref0, text=text, showarrow=False,
                           textangle=angle, font=dict(size=11, color=GAP_TEXT), align="center")


def _hover_marker(fig: go.Figure, xs: list, ys: list, texts: list, yaxis: str = "y", hoverlabel: Optional[dict] = None) -> None:
    if xs:
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="markers", yaxis=yaxis, marker=dict(size=14, opacity=0), hovertext=texts, hoverinfo="text", showlegend=False,
                                 hoverlabel=hoverlabel))


def _marker_and_pill(fig: go.Figure, x, text: Optional[str], *, near_right: bool = True, strip: bool = False) -> None:
    fig.add_shape(type="line", xref="x", yref="paper", x0=x, x1=x, y0=0, y1=1, line=dict(color=MARKER, width=1.4, dash="4px,3px"), layer="above")
    if text:
        fig.add_annotation(x=x, y=1, xref="x", yref="paper", text=f"<b>{text}</b>", showarrow=False, xanchor="right" if near_right else "center", yanchor="bottom",
                           bgcolor=MARKER, font=dict(size=11, color="white"), borderpad=4)


def _time_ticks(start: pd.Timestamp, end: pd.Timestamp) -> Tuple[List[pd.Timestamp], List[str]]:
    """Round clock ticks: every 20 minutes up to 3 h, every hour up to 12 h, every 3 hours beyond."""
    span = end - start
    step = pd.Timedelta(minutes=20) if span <= pd.Timedelta(hours=3) else pd.Timedelta(hours=1) if span <= pd.Timedelta(hours=12) else pd.Timedelta(hours=3)
    first = start.ceil(step)
    ticks = list(pd.date_range(first, end, freq=step))
    pattern = "%d-%m %H:%M" if span > pd.Timedelta(hours=24) else "%H:%M"
    return ticks, [tick.strftime(pattern) for tick in ticks]


def _empty_note(fig: go.Figure, text: str) -> go.Figure:
    fig.add_annotation(text=text, xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font=dict(size=13, color="#64748b"))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.update_layout(template="plotly_white", height=140, margin=dict(l=10, r=10, t=10, b=10))
    return fig.flush()


# ----------------------------------------------------------------------------- Momento de la alerta
def reading_colors(values: np.ndarray, limits: Sequence[ev.FlatLimit]) -> np.ndarray:
    """0 = within limits, 1 = beyond the lowest level only (yellow), 2 = beyond Condenatorio or Crítico (red); each side
    (ABOVE / BELOW) is judged against its own levels."""
    kind = np.zeros(len(values), dtype=int)
    for direction in ("ABOVE", "BELOW"):
        side = [limit for limit in limits if limit.direction == direction]
        if not side:
            continue
        sign = 1.0 if direction == "ABOVE" else -1.0
        mild = [limit.value for limit in side if level_class(limit.level) == "alert"] or [side[0].value]
        strict = [limit.value for limit in side if level_class(limit.level) == "critical"]
        lowest = min(mild) * sign if direction == "ABOVE" else min(-v for v in mild)
        with np.errstate(invalid="ignore"):
            beyond = (values * sign) > lowest
            kind = np.where(beyond, np.maximum(kind, 1), kind)
            if strict:
                red_at = min(strict) if direction == "ABOVE" else min(-v for v in strict)
                kind = np.where((values * sign) > red_at, 2, kind)
    return kind


def _zones(fig: go.Figure, limits: Sequence[ev.FlatLimit], low: float, high: float) -> None:
    for limit in sorted(limits, key=lambda item: _level_order(item.level)):
        color = ZONE_ALERT if level_class(limit.level) == "alert" else ZONE_CRITICAL
        edge = high if limit.direction == "ABOVE" else low
        a, b = (limit.value, edge) if limit.direction == "ABOVE" else (edge, limit.value)
        a, b = max(a, low), min(b, high)
        if b > a:
            fig.add_shape(type="rect", xref="paper", yref="y", x0=0, x1=1, y0=a, y1=b, fillcolor=color, line=dict(width=0), layer="below")
    for limit in limits:
        if low <= limit.value <= high:
            fig.add_shape(type="line", xref="paper", yref="y", x0=0, x1=1, y0=limit.value, y1=limit.value, layer="below",
                          line=dict(color=LINE_ALERT if level_class(limit.level) == "alert" else LINE_CRITICAL, width=1.25))


def _limit_labels(fig: go.Figure, limits: Sequence[ev.FlatLimit], low: float, high: float, plot_px: float) -> None:
    """Right-margin labels (``Marginal ≥ 560``), at least 16 px apart; a limit outside the range sits on the edge with an arrow."""
    if not limits:
        return
    items = []
    for limit in limits:
        inside = low <= limit.value <= high
        shown = min(max(limit.value, low), high)
        sign = "≥" if limit.direction == "ABOVE" else "≤"
        arrow = "" if inside else (" ↑" if limit.value > high else " ↓")
        items.append((shown, f"{level_name(limit.level)} {sign} {fmt(limit.value)}{arrow}", level_class(limit.level)))
    px = nudge([(value - low) / (high - low) * plot_px for value, _, _ in items])
    for (value, text, kind), position in zip(items, px):
        fig.add_annotation(xref="paper", yref="y", x=1, y=low + position / plot_px * (high - low), text=text, showarrow=False, xanchor="left", xshift=6,
                           font=dict(size=11, color=("#7a5a00" if kind == "alert" else "#a31d2b")))


def moment_figure(
    series: ev.MomentSeries, moment: ev.Moment, *, plot_height: int = 300, full_width: bool = True, with_pill: bool = True,
    with_strip: bool = True, local_alert: Optional[pd.Timestamp] = None, state_name: str = "",
) -> go.Figure:
    """One signal of "Momento de la alerta": flat limit zones of the fixed state, no-data bands, the fixed-state line, the faded
    readings of other states, dots beyond a limit, the peak, the alert marker and (with limits) the state strip."""
    fig = BufferedFigure()
    frame = series.frame
    if frame["value"].notna().sum() == 0:
        return _empty_note(fig, t("alerts_v2.reason_no_signal_data"))
    plot_px = PLOT_PX_FULL if full_width else PLOT_PX_SMALL
    resolved = series.fixed is not None
    strip_px = 18 if (resolved and with_strip and series.has_limits) else 0
    gap_px = 8 if strip_px else 0
    top_px, bottom_px = 34 if with_pill else 14, 30
    inner = plot_height + gap_px + strip_px
    height = top_px + inner + bottom_px
    ts = to_local_naive(frame["ts"])
    values = frame["value"].to_numpy(dtype=float)
    in_fixed = frame["in_fixed"].to_numpy(dtype=bool) if resolved else np.zeros(len(frame), dtype=bool)
    visible_fixed = values[in_fixed] if resolved else values[~np.isnan(values)]
    low, high = y_range(visible_fixed if len(visible_fixed) else values[~np.isnan(values)], series.limits)
    clipped = np.clip(values, low, high)
    span_minutes = max((ts.iloc[-1] - ts.iloc[0]).total_seconds() / 60.0, 1.0)

    if resolved and series.limits:
        _zones(fig, series.limits, low, high)
    xs, texts = [], []
    for gap in series.gaps:
        x0, x1 = to_local_naive(gap.start), to_local_naive(gap.end)
        width = gap.minutes / span_minutes * plot_px
        text, angle = _band_text(width, "min", gap.minutes, plot_height >= 120)
        add_band(fig, x0, x1, text, angle, "")
        xs.append(x0 + (x1 - x0) / 2)
        texts.append(f"{t('alerts_v2.ev_no_data_minutes', n=gap.minutes)}<br>{x0.strftime('%H:%M')} – {x1.strftime('%H:%M')}")

    hover = "%{x|%H:%M} · %{customdata:.2f}<extra></extra>"
    if resolved:
        other = ~in_fixed & ~np.isnan(values)
        joined = other | np.r_[other[1:], False] | np.r_[False, other[:-1]]            # keep the boundary minute so the lines meet
        fig.add_trace(go.Scatter(x=ts, y=np.where(joined, clipped, np.nan), customdata=values, mode="lines", line=dict(color=LINE_OTHER, width=1.2),
                                 hovertemplate=hover, showlegend=False, connectgaps=False, name=t("alerts_v2.ev_leg_other")))
        main = np.where(in_fixed, clipped, np.nan)
    else:
        main = np.where(np.isnan(values), np.nan, clipped)
    fig.add_trace(go.Scatter(x=ts, y=main, customdata=values, mode="lines", line=dict(color=LINE_FIXED, width=1.7), hovertemplate=hover, showlegend=False,
                             connectgaps=False, name=t("alerts_v2.ev_leg_fixed", state=state_name)))
    if resolved and series.limits:
        kinds = reading_colors(values, series.limits)
        for kind, color, outline in ((1, LINE_ALERT, dict(color=OUTLINE_ALERT, width=0.8)), (2, LINE_CRITICAL, dict(color="white", width=0.7))):
            mask = in_fixed & (kinds == kind)
            if mask.any():
                fig.add_trace(go.Scatter(x=ts[mask], y=clipped[mask], customdata=values[mask], mode="markers", marker=dict(size=5.2, color=color, line=outline),
                                         hovertemplate=hover, showlegend=False))
    if resolved and in_fixed.any():
        sides = {limit.direction for limit in series.limits}
        use_min = sides == {"BELOW"}
        index = int(np.nanargmin(np.where(in_fixed, values, np.nan))) if use_min else int(np.nanargmax(np.where(in_fixed, values, np.nan)))
        fig.add_annotation(x=ts.iloc[index], y=clipped[index], text=t("alerts_v2.ev_peak", value=fmt(round(values[index], 2))), showarrow=False,
                           yshift=-12 if use_min else 12, font=dict(size=11, color="#334155"))
    if moment.alert_time is not None:
        alert_local = local_alert if local_alert is not None else to_local_naive(moment.alert_time)
        _marker_and_pill(fig, alert_local, t("alerts_v2.ev_pill_alert", when=alert_local.strftime("%H:%M")) if with_pill else None, near_right=alert_local > ts.iloc[0] + (ts.iloc[-1] - ts.iloc[0]) * 0.8)
    _hover_marker(fig, xs, [(low + high) / 2] * len(xs), texts)

    plot_bottom = (strip_px + gap_px) / inner
    ticks, labels = _time_ticks(ts.iloc[0], ts.iloc[-1])
    fig.update_layout(
        template="plotly_white", showlegend=False, height=height, hovermode="closest", paper_bgcolor="white", plot_bgcolor="white",
        margin=dict(l=MARGIN_LEFT, r=MARGIN_RIGHT if full_width else 20, t=top_px, b=bottom_px),
        yaxis=dict(domain=[plot_bottom, 1], range=[low, high], tickvals=nice_ticks(low, high), showgrid=True, gridcolor="rgba(148,163,184,.25)",
                   zeroline=False, tickfont=dict(size=11), anchor="x"),
        xaxis=dict(range=[ts.iloc[0], ts.iloc[-1]], tickvals=ticks, ticktext=labels, tickfont=dict(size=11), showgrid=False, zeroline=False,
                   anchor="y2" if strip_px else "y", showline=False),
    )
    if strip_px:
        fig.update_layout(yaxis2=dict(domain=[0, strip_px / inner], range=[0, 1], visible=False, anchor="x"))
        _strip(fig, series, ts, in_fixed, values, state_name, span_minutes, plot_px)
    if full_width:
        _limit_labels(fig, series.limits if resolved else [], low, high, plot_height)
    return fig.flush()


def _strip(fig: go.Figure, series: ev.MomentSeries, ts: pd.Series, in_fixed: np.ndarray, values: np.ndarray, state_name: str, span_minutes: float, plot_px: float) -> None:
    """The 14 px state strip: the fixed state in light blue, any other state white with an outline; gaps stay grey."""
    present = ~np.isnan(values)
    start = None
    kind = None
    for index in range(len(ts) + 1):
        current = None if index == len(ts) or not present[index] else bool(in_fixed[index])
        if current != kind:
            if start is not None and kind is not None:
                x0, x1 = ts.iloc[start], ts.iloc[index - 1] + pd.Timedelta(minutes=1)
                fig.add_shape(type="rect", xref="x", yref="y2", x0=x0, x1=x1, y0=0, y1=1, layer="above",
                              fillcolor=STRIP_FIXED if kind else "white", line=dict(color=LINE_OTHER if not kind else STRIP_FIXED, width=0.8))
                width = (index - start) / span_minutes * plot_px
                if width >= 58:
                    fig.add_annotation(x=x0 + (x1 - x0) / 2, y=0.5, xref="x", yref="y2", text=state_name if kind else t("alerts_v2.ev_other_states"), showarrow=False,
                                       font=dict(size=10, color=STRIP_TEXT if kind else "#475569"))
            start = index if current is not None else None
            kind = current
    fig.add_annotation(xref="paper", yref="y2", x=0, y=0.5, xanchor="right", xshift=-6, text=t("alerts_v2.ev_state_label"), showarrow=False, font=dict(size=11, color="#475569"))


# ----------------------------------------------------------------------------- Largo plazo
def _long_ticks(first_day: pd.Timestamp, last_day: pd.Timestamp, days: int, end_x: pd.Timestamp) -> Tuple[List[pd.Timestamp], List[str]]:
    """One label (dd-mm) every 7 days (every 2 with 14 días) counted back from the last day, the last one in bold."""
    step = 2 if days <= 14 else 7
    positions, labels = [], []
    day = last_day - pd.Timedelta(days=step)
    while day >= first_day:
        positions.append(day)
        labels.append(day.strftime("%d-%m"))
        day -= pd.Timedelta(days=step)
    positions.reverse()
    labels.reverse()
    positions.append(end_x)
    labels.append(f"<b>{last_day.strftime('%d-%m')}</b>")
    return positions, labels


def day_bands(fig: go.Figure, periods: Sequence[ev.Period], first_day: pd.Timestamp, count_days: int, plot_px: float, day_start, day_end) -> None:
    """Grey bands of the no-data periods, labelled by width. ``day_start`` / ``day_end`` map a Chile day to its x edges."""
    xs, texts = [], []
    for period in periods:
        x0, x1 = day_start(period.start), day_end(period.end)
        width = period.days / count_days * plot_px
        text, angle = _band_text(width, "days", period.days, True, period.start, period.end)
        add_band(fig, x0, x1, text, angle, "")
        xs.append(x0 + (x1 - x0) / 2)
        texts.append(f"{t('alerts_v2.ev_no_data')} · {period.start.strftime('%d-%m')} → {period.end.strftime('%d-%m')} · {t('alerts_v2.ev_n_days', n=period.days)}")
    return xs, texts


def long_figure(
    series: ev.LongSeries, daily: ev.DailyTable, days: int, smoothing_hours: int, show_dots: bool, alert_day: pd.Timestamp, *,
    oil: bool = False, plot_height: int = 300, full_width: bool = True,
) -> go.Figure:
    """"Largo plazo": the 10-minute readings of the fixed state, their rolling median, the lowest limit and the no-data periods."""
    fig = BufferedFigure()
    window_days = ev.window_days_from(alert_day, days)
    readings = ev.slice_window(series.readings, days, alert_day)
    if readings.empty:
        return _empty_note(fig, t("alerts_v2.reason_no_minute_data"))
    plot_px = PLOT_PX_FULL if full_width else PLOT_PX_SMALL
    ts = to_local_naive(readings["ts"])
    values = readings["value"].to_numpy(dtype=float)
    limit = next((item for item in series.limits if level_class(item.level) == "alert"), series.limits[0] if series.limits else None)
    shown_limits = [limit] if limit is not None else []
    low, high = y_range(values, shown_limits)
    first_edge = window_days[0]
    end_x = to_local_naive(pd.Timestamp(series.window_end))
    last_edge = max(end_x, ts.iloc[-1])
    if shown_limits:
        _zones(fig, shown_limits, low, high)
    periods = daily.periods(window_days)
    xs, texts = day_bands(fig, periods, first_edge, days, plot_px, pd.Timestamp, lambda day: min(pd.Timestamp(day) + pd.Timedelta(days=1), last_edge))
    clipped = np.clip(values, low, high)
    if show_dots:
        fig.add_trace(go.Scattergl(x=ts, y=clipped, customdata=values, mode="markers", marker=dict(size=3.4, color=DOT_FIXED, opacity=0.32), showlegend=False,
                                   hovertemplate="%{x|%d-%m %H:%M} · %{customdata:.2f}<extra></extra>", name=t("alerts_v2.ev_leg_ten")))
    median = ev.rolling_median(series.readings, smoothing_hours)          # over the whole range, so the window starts with its history
    median = median[median["ts"] >= ev.slice_window(series.readings, days, alert_day)["ts"].min()] if not median.empty else median
    if not median.empty:
        mx = to_local_naive(median["ts"])
        my = median["value"].to_numpy(dtype=float)
        fig.add_trace(go.Scatter(x=mx, y=np.clip(my, low, high), mode="lines", line=dict(color="rgba(255,255,255,0.85)", width=4.6), hoverinfo="skip", showlegend=False, connectgaps=False))
        fig.add_trace(go.Scatter(x=mx, y=np.clip(my, low, high), customdata=my, mode="lines", line=dict(color=LINE_FIXED, width=2.4), showlegend=False, connectgaps=False,
                                 hovertemplate="%{x|%d-%m %H:%M} · %{customdata:.2f}<extra></extra>", name=t("alerts_v2.ev_leg_median", n=smoothing_hours)))
    _hover_marker(fig, xs, [(low + high) / 2] * len(xs), texts)
    pill = t("alerts_v2.ev_pill_sample" if oil else "alerts_v2.ev_pill_alert", when=alert_day.strftime("%d-%m"))
    _marker_and_pill(fig, end_x, pill)
    positions, labels = _long_ticks(first_edge, pd.Timestamp(alert_day), days, end_x)
    fig.update_layout(
        template="plotly_white", showlegend=False, height=34 + plot_height + 30, hovermode="closest", paper_bgcolor="white", plot_bgcolor="white",
        margin=dict(l=MARGIN_LEFT, r=MARGIN_RIGHT if full_width else 20, t=34, b=30),
        yaxis=dict(range=[low, high], tickvals=nice_ticks(low, high), showgrid=True, gridcolor="rgba(148,163,184,.25)", zeroline=False, tickfont=dict(size=11)),
        xaxis=dict(range=[first_edge, last_edge], tickvals=positions, ticktext=labels, tickfont=dict(size=11), showgrid=False, zeroline=False),
    )
    if full_width:
        _limit_labels(fig, shown_limits, low, high, plot_height)
    return fig.flush()


# ----------------------------------------------------------------------------- Análisis de criticidad
def _day_x(day: pd.Timestamp) -> pd.Timestamp:
    return pd.Timestamp(day) + pd.Timedelta(hours=12)


def _day_axis(fig: go.Figure, days: Sequence[pd.Timestamp], window: int, alert_day: pd.Timestamp) -> None:
    step = 2 if window <= 14 else 7
    last = pd.Timestamp(alert_day)
    chosen = [day for day in days if (last - day).days % step == 0]
    fig.update_xaxes(range=[pd.Timestamp(days[0]), pd.Timestamp(days[-1]) + pd.Timedelta(days=1)], tickvals=[_day_x(d) for d in chosen],
                     ticktext=[(f"<b>{d.strftime('%d-%m')}</b>" if d == last else d.strftime("%d-%m")) for d in chosen], tickfont=dict(size=11), showgrid=False, zeroline=False)


def _period_bands(fig: go.Figure, periods: Sequence[ev.Period], count: int, plot_px: float, y_mid: float) -> None:
    xs, texts = [], []
    for period in periods:
        x0, x1 = pd.Timestamp(period.start), pd.Timestamp(period.end) + pd.Timedelta(days=1)
        text, angle = _band_text(period.days / count * plot_px, "days", period.days, True, period.start, period.end)
        add_band(fig, x0, x1, text, angle, "")
        xs.append(x0 + (x1 - x0) / 2)
        texts.append(f"{t('alerts_v2.ev_no_data')} · {period.start.strftime('%d-%m')} → {period.end.strftime('%d-%m')} · {t('alerts_v2.ev_n_days', n=period.days)}")
    _hover_marker(fig, xs, [y_mid] * len(xs), texts)


def _bar_legend(fig: go.Figure, rows: Sequence[tuple], note: str, *, step: float = 0.20) -> None:
    """Right-margin legend: ``(colour, bold text, muted text[, outline])`` per row, worst first, then a muted note. A row with an
    outline draws its swatch as a pixel-sized square (a text glyph cannot carry an outline)."""
    y = 0.97
    for row in rows:
        color, bold, muted = row[:3]
        outline = row[3] if len(row) > 3 else None
        sub = f"<br><span style='font-size:11px;color:#64748b'>{muted}</span>" if muted else ""
        if outline:
            fig.add_shape(type="rect", xref="paper", yref="paper", xanchor=1, yanchor=y, xsizemode="pixel", ysizemode="pixel", x0=10, x1=24, y0=-16, y1=-3,
                          fillcolor=color, line=dict(color=outline, width=0.8))
            text = f"<b>{bold}</b>{sub}"
            shift = 30
        else:
            text = f"<span style='color:{color};font-size:16px'>■</span> <b>{bold}</b>{sub}"
            shift = 10
        fig.add_annotation(xref="paper", yref="paper", x=1, y=y, xanchor="left", yanchor="top", xshift=shift, showarrow=False, align="left", text=text, font=dict(size=12, color="#1e293b"))
        y -= step
    fig.add_annotation(xref="paper", yref="paper", x=1, y=y - 0.02, xanchor="left", yanchor="top", xshift=10, showarrow=False, align="left", text=note, font=dict(size=11, color="#64748b"))


def criticality_figure(data: ev.Criticality, window: int, alert_day: pd.Timestamp, *, plot_height: int = 280, oil: bool = False) -> go.Figure:
    """Daily stacked bars: Alerta (yellow, bottom) + Crítico (red, top) as % of the evaluated time; the last 7 days in full
    colour, the days before lighter; no-data periods are grey bands, never zero bars."""
    fig = BufferedFigure()
    days = data.days
    totals = [(0 if y is None else y) + (0 if r is None else r) for y, r in zip(data.yellow, data.red)]
    top = pct_top(max(totals) if totals else 0)
    min_value = top * 2 / plot_height          # a segment above 0 is at least 2 px high
    recent_from = len(days) - RECENT_DAYS
    centers = [_day_x(day) for day in days]
    yellow_c = [LINE_ALERT if i >= recent_from else light_tint(LINE_ALERT, OLD_TINT) for i in range(len(days))]
    red_c = [LINE_CRITICAL if i >= recent_from else light_tint(LINE_CRITICAL, OLD_TINT) for i in range(len(days))]
    present = [i for i, flag in enumerate(data.no_data) if not flag and data.yellow[i] is not None]
    texts = []
    for i in present:
        texts.append(t("alerts_v2.ev_hover_day", date=days[i].strftime("%d-%m-%Y"), alert=f"{data.yellow[i]:.2f}", critical=f"{data.red[i]:.2f}",
                       total=f"{data.yellow[i] + data.red[i]:.2f}", received=f"{data.received[i]:.0f}"))
    width = _ms(BAR_SHARE)
    fig.add_trace(go.Bar(x=[centers[i] for i in present], y=[max(data.yellow[i], min_value) if data.yellow[i] > 0 else 0 for i in present], width=width,
                         marker=dict(color=[yellow_c[i] for i in present], line=dict(color=OUTLINE_ALERT, width=0.8)), hovertext=texts, hoverinfo="text", showlegend=False,
                         name=t("alerts_v2.ev_leg_alert", limit="")))
    fig.add_trace(go.Bar(x=[centers[i] for i in present], y=[max(data.red[i], min_value) if data.red[i] > 0 else 0 for i in present], width=width,
                         marker=dict(color=[red_c[i] for i in present], line=dict(color="white", width=0.8)), hoverinfo="skip", showlegend=False,
                         name=t("alerts_v2.ev_leg_crit", limit="")))
    plot_px = PLOT_PX_FULL
    _period_bands(fig, data.periods, len(days), plot_px, top / 2)
    # a day with data but no evaluated minute (no limit applied) has no bar and says so, instead of looking like a zero
    blank = [i for i, flag in enumerate(data.no_data) if not flag and data.yellow[i] is None]
    _hover_marker(fig, [centers[i] for i in blank], [top / 2] * len(blank),
                  [t("alerts_v2.ev_hover_not_evaluated", date=days[i].strftime("%d-%m-%Y"), received=f"{data.received[i]:.0f}") for i in blank])
    _marker_and_pill(fig, _day_x(alert_day), t("alerts_v2.ev_pill_sample" if oil else "alerts_v2.ev_pill_alert", when=alert_day.strftime("%d-%m")))
    fig.update_layout(
        template="plotly_white", showlegend=False, barmode="stack", height=34 + plot_height + 30, hovermode="x", paper_bgcolor="white", plot_bgcolor="white",
        margin=dict(l=MARGIN_LEFT, r=MARGIN_RIGHT_BARS, t=34, b=30),
        yaxis=dict(range=[0, top], tickvals=pct_ticks(top), ticktext=[f"{_num(v)} %" for v in pct_ticks(top)], showgrid=True, gridcolor="rgba(148,163,184,.25)", zeroline=False,
                   tickfont=dict(size=11)),
    )
    _day_axis(fig, days, window, alert_day)
    fig.add_annotation(xref="paper", yref="paper", x=0, y=1, xanchor="left", yanchor="bottom", showarrow=False, text=t("alerts_v2.ev_pct_axis"), font=dict(size=11, color="#475569"), xshift=-MARGIN_LEFT + 8, yshift=4)
    marginal = None if data.marginal_limit is None else fmt(data.marginal_limit)
    red = None if data.red_limit is None else fmt(data.red_limit)
    single = data.scope == "trigger" and len(data.signals) == 1
    _bar_legend(fig, [
        (LINE_CRITICAL, t("alerts_v2.ev_leg_crit", limit=red) if (single and red) else t("alerts_v2.ev_leg_crit_plain"), t("alerts_v2.ev_leg_crit_sub")),
        (LINE_ALERT, t("alerts_v2.ev_leg_alert", limit=marginal) if (single and marginal) else t("alerts_v2.ev_leg_alert_plain"), t("alerts_v2.ev_leg_alert_sub")),
    ], t("alerts_v2.ev_bar_sum"))
    return fig.flush()


def _num(value: float) -> str:
    return f"{value:g}"


def prealert_figure(data: ev.Criticality, alert_day: pd.Timestamp, window: int, *, plot_height: int = 120) -> go.Figure:
    """Pre-alerts of the component per day, aligned with the day columns of the criticality chart above."""
    fig = BufferedFigure()
    days = data.days
    top = max(4, max(data.prealerts) if data.prealerts else 0)
    recent_from = len(days) - RECENT_DAYS
    shown = [i for i, count in enumerate(data.prealerts) if count > 0]
    fig.add_trace(go.Bar(x=[_day_x(days[i]) for i in shown], y=[data.prealerts[i] for i in shown], width=_ms(BAR_SHARE),
                         marker=dict(color=[PRE_RECENT if i >= recent_from else PRE_OLD for i in shown]), showlegend=False,
                         hovertemplate="%{x|%d-%m-%Y}: %{y}<extra></extra>"))
    _period_bands(fig, data.periods, len(days), PLOT_PX_FULL, top / 2)
    fig.add_shape(type="line", xref="x", yref="paper", x0=_day_x(alert_day), x1=_day_x(alert_day), y0=0, y1=1, line=dict(color=MARKER, width=1.4, dash="4px,3px"))
    fig.update_layout(template="plotly_white", showlegend=False, height=14 + plot_height + 30, hovermode="x", paper_bgcolor="white", plot_bgcolor="white",
                      margin=dict(l=MARGIN_LEFT, r=MARGIN_RIGHT_BARS, t=14, b=30),
                      yaxis=dict(range=[0, top], tickvals=[0, top] if top <= 4 else nice_ticks(0, top), showgrid=False, zeroline=False, tickfont=dict(size=11)))
    _day_axis(fig, days, window, alert_day)
    return fig.flush()


def event_totals(data: ev.EventCriticality) -> dict:
    """The window's totals by severity: ``{"high": a, "medium": m, "low": b, "total": t}`` (the text alternative lists them)."""
    totals = {"high": sum(data.high), "medium": sum(data.medium), "low": sum(data.low)}
    totals["total"] = sum(totals.values())
    return totals


def event_hover(date: pd.Timestamp, low: int, medium: int, high: int) -> str:
    """The tooltip of one bar: Alta, Media, Baja and Total, always the three rows (zeros included), each with its swatch."""
    return t("alerts_v2.ev_hover_events", date=date.strftime("%d-%m-%Y"), low=low, medium=medium, high=high, total=low + medium + high, red=LINE_CRITICAL, yellow=LINE_ALERT)


def event_figure(data: ev.EventCriticality, window: int, alert_day: pd.Timestamp, *, plot_height: int = 260) -> go.Figure:
    """Events per day in two segments: Baja (yellow) at the bottom and Media + Alta (red) on top. A zero segment is not drawn and a
    day without events has no bar; the tooltip splits Media from Alta."""
    fig = BufferedFigure()
    days = data.days
    totals = [a + b + c for a, b, c in zip(data.low, data.medium, data.high)]
    top = top_of(max(totals) if totals else 0, COUNT_TOPS, floor=5)
    min_value = top * 2 / plot_height              # a segment above 0 is at least 2 px high
    centers = [_day_x(day) for day in days]
    upper = [m + h for m, h in zip(data.medium, data.high)]
    shown = [i for i, total in enumerate(totals) if total > 0]
    for severity, values, outline in (("LOW", data.low, dict(color=OUTLINE_ALERT, width=0.8)), ("HIGH", upper, dict(color="white", width=0.8))):
        drawn = [i for i in shown if values[i] > 0]
        fig.add_trace(go.Bar(x=[centers[i] for i in drawn], y=[max(values[i], min_value) for i in drawn], width=_ms(BAR_SHARE),
                             marker=dict(color=severity_color(severity), line=outline), showlegend=False, hoverinfo="skip"))
    _hover_marker(fig, [centers[i] for i in shown], [min(totals[i], top) / 2 for i in shown],
                  [event_hover(days[i], data.low[i], data.medium[i], data.high[i]) for i in shown],
                  hoverlabel=dict(bgcolor="white", bordercolor="#cbd5e1", font=dict(color="#0f172a", size=12)))     # the swatches must read on white
    fig.add_shape(type="line", xref="x", yref="paper", x0=_day_x(alert_day), x1=_day_x(alert_day), y0=0, y1=1, line=dict(color=MARKER, width=1.4, dash="4px,3px"))
    fig.add_annotation(x=_day_x(alert_day), y=1, xref="x", yref="paper", text=f"<b>{t('alerts_v2.ev_pill_alert', when=alert_day.strftime('%d-%m'))}</b>", showarrow=False,
                       xanchor="right", yanchor="bottom", bgcolor=MARKER, font=dict(size=11, color="white"), borderpad=4)
    fig.update_layout(template="plotly_white", showlegend=False, barmode="stack", height=34 + plot_height + 30, hovermode="x", paper_bgcolor="white", plot_bgcolor="white",
                      margin=dict(l=MARGIN_LEFT, r=MARGIN_RIGHT_BARS, t=34, b=30),
                      yaxis=dict(range=[0, top], tickvals=nice_ticks(0, top), showgrid=True, gridcolor="rgba(148,163,184,.25)", zeroline=False, tickfont=dict(size=11)))
    _day_axis(fig, days, window, alert_day)
    fig.add_annotation(xref="paper", yref="paper", x=0, y=1, xanchor="left", yanchor="bottom", showarrow=False, text=t("alerts_v2.ev_events_axis"), font=dict(size=11, color="#475569"), xshift=-MARGIN_LEFT + 8, yshift=4)
    _bar_legend(fig, [
        (LINE_CRITICAL, t("alerts_v2.ev_sev_high_medium"), "", "white"), (LINE_ALERT, t("alerts_v2.ev_sev_low"), "", OUTLINE_ALERT),
    ], t("alerts_v2.ev_events_sum"), step=0.12)
    return fig.flush()

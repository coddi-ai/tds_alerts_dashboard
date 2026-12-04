"""The evidence chart of a signal: one point per day from ``signal_daily`` (mockup "3 · Evidencia").

90 days are loaded and the last 30 are visible; the range slider moves over the 90. Per day: median, p05–p95,
minimum and maximum. On top: the 7-day rolling median (trend) and the fleet limits of each day (they can
change with the monthly limits version), and the day the pre-alert that explains the status fired.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

import pandas as pd
import plotly.graph_objects as go

from dashboard.components.telemetry_health_view import number
from src.i18n import t

LOADED_DAYS = 90
VISIBLE_DAYS = 30
TREND_DAYS = 7
LIMITS = (  # (column prefix, color, dash)
    ("critical", "#c9353f", "dash"),
    ("condemning", "#d97706", "dash"),
    ("marginal", "#6b7280", "dot"),
)


def _limit_label(prefix: str) -> str:
    return _cap({"critical": t("telemetry_health.level_critical"), "condemning": t("telemetry_health.level_condemning"),
            "marginal": t("telemetry_health.level_marginal")}[prefix])


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _empty(message: str) -> go.Figure:
    figure = go.Figure()
    figure.add_annotation(text=message, showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper",
                          font={"size": 14, "color": "#6b7280"})
    figure.update_layout(template="plotly_white", height=360, xaxis={"visible": False}, yaxis={"visible": False},
                         margin={"l": 40, "r": 20, "t": 20, "b": 20})
    return figure


def build_evidence_figure(daily: pd.DataFrame, end: date, uom: Optional[str] = None,
                          trigger_day: Optional[date] = None, visible_days: int = VISIBLE_DAYS) -> go.Figure:
    """``daily``: rows of one unit × signal × operating state (src.data.telemetry_health.load_signal_daily)."""
    if daily is None or daily.empty or daily["p50"].dropna().empty:
        return _empty(t("telemetry_health.chart_no_data"))
    days = pd.date_range(end - timedelta(days=LOADED_DAYS - 1), end, freq="D")
    frame = daily.assign(date=pd.to_datetime(daily["date"])).set_index("date").reindex(days)
    suffix = f" {uom}" if uom else ""
    figure = go.Figure()

    if {"p05", "p95"} <= set(frame.columns):
        band = frame[["p05", "p95"]].dropna()
        figure.add_trace(go.Bar(x=band.index, y=band["p95"] - band["p05"], base=band["p05"],
                                name=t("telemetry_health.legend_band"), marker_color="#bfd3f7",
                                width=0.55 * 86_400_000, hoverinfo="skip"))
    if {"min", "max"} <= set(frame.columns):
        xs, ys = [], []
        for day, row in frame[["min", "max"]].dropna().iterrows():
            xs += [day, day, None]
            ys += [row["min"], row["max"], None]
        if xs:
            figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"color": "#9ca3af", "width": 1},
                                        name=t("telemetry_health.legend_minmax"), hoverinfo="skip"))
    trend = frame["p50"].rolling(TREND_DAYS, min_periods=3).median()
    figure.add_trace(go.Scatter(x=frame.index, y=trend, mode="lines", line={"color": "#1e3a8a", "width": 2},
                                name=t("telemetry_health.legend_trend", days=TREND_DAYS), connectgaps=False,
                                hovertemplate="%{y:.1f}" + suffix + "<extra></extra>"))
    figure.add_trace(go.Scatter(x=frame.index, y=frame["p50"], mode="markers",
                                marker={"color": "#2563eb", "size": 7}, name=t("telemetry_health.legend_median"),
                                hovertemplate="%{x|%d-%m}: %{y:.1f}" + suffix + "<extra></extra>"))
    for prefix, color, dash in LIMITS:
        for side in ("above", "below"):
            column = f"{prefix}_{side}"
            if column not in frame or frame[column].dropna().empty:
                continue
            last = frame[column].dropna().iloc[-1]
            figure.add_trace(go.Scatter(x=frame.index, y=frame[column], mode="lines", line_shape="hv",
                                        line={"color": color, "width": 1.5, "dash": dash},
                                        name=f"{_limit_label(prefix)} {number(last)}{suffix}",
                                        hovertemplate=f"{_limit_label(prefix)}: %{{y:.1f}}{suffix}<extra></extra>"))
    if trigger_day is not None and days[0].date() <= trigger_day <= end:
        start = pd.Timestamp(trigger_day) - pd.Timedelta(hours=12)
        figure.add_vrect(x0=start, x1=start + pd.Timedelta(days=1), fillcolor="#c9353f", opacity=0.12, line_width=0,
                         annotation_text=t("telemetry_health.trigger_day", date=f"{trigger_day:%d-%m}"),
                         annotation_position="top right", annotation_font={"color": "#8f1d27", "size": 11})
    first_visible = pd.Timestamp(end) - pd.Timedelta(days=visible_days - 1) - pd.Timedelta(hours=12)
    figure.update_layout(
        template="plotly_white", height=440, barmode="overlay", hovermode="x unified",
        margin={"l": 50, "r": 20, "t": 30, "b": 20},
        legend={"orientation": "h", "y": -0.32, "x": 0, "font": {"size": 11}},
        xaxis={"range": [first_visible, pd.Timestamp(end) + pd.Timedelta(hours=12)],
               "rangeslider": {"visible": True, "thickness": 0.08}, "type": "date", "tickformat": "%d-%m"},
        yaxis={"title": uom or None, "zeroline": False},
    )
    return figure

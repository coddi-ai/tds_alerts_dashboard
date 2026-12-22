"""Periods without data and data received (spec_telemetry_evidence_v3 R6), shared by every chart of the evidence card.

Pure: numbers, Plotly shapes and annotations out. A *no-data day* has no valid minute (``n_valid`` = 0 or no row) in
the ``ALL`` rows; a *period* is a run of consecutive no-data days. Each period is one solid grey band (never a hatch),
the days' completeness is one cell per day under the chart, and "Datos recibidos" is the total over total of valid
minutes ÷ (1440 × days).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from src.i18n import t

NODATA_FILL = "#e2e8f0"
NODATA_LINE = "#cbd5e1"
NODATA_TEXT = "#475569"
RECEIVED_BLUE = "37,99,235"
MINUTES_PER_DAY = 1440
# The width of the plot the labels are chosen for: the 808 px chart of the spec less its margins. The page is
# responsive, so this is a reference, not a measurement.
REFERENCE_PLOT_PX = 808 - 56 - 168
CELL_PX = 9


@dataclass
class Period:
    first: pd.Timestamp
    last: pd.Timestamp
    days: int


def periods(days: pd.DatetimeIndex, nodata) -> list[Period]:
    """Runs of consecutive no-data days inside the window."""
    flags = np.asarray(nodata, dtype=bool)
    out, start = [], None
    for i, flag in enumerate(flags):
        if flag and start is None:
            start = i
        if start is not None and (not flag or i == len(flags) - 1):
            stop = i if flag else i - 1
            out.append(Period(days[start], days[stop], stop - start + 1))
            start = None
    return out


def shares_received(valid: pd.Series) -> pd.Series:
    """Valid minutes ÷ 1440 per day (at most 1: a 25-hour day can hold more); a no-data day is NaN, never zero."""
    return (valid / MINUTES_PER_DAY).clip(upper=1.0)


def received_total(valid: pd.Series, nodata) -> Optional[float]:
    """Σ valid minutes ÷ (1440 × days), total over total; a no-data day counts as no minutes received."""
    if len(valid) == 0:
        return None
    flags = np.asarray(nodata, dtype=bool)
    return min(100.0, float(valid.where(~flags).fillna(0).sum()) / (MINUTES_PER_DAY * len(valid)) * 100)


def summary(days: pd.DatetimeIndex, valid: pd.Series, nodata) -> dict:
    found = periods(days, nodata)
    return {"share": received_total(valid, nodata), "periods": len(found),
            "longest": max((p.days for p in found), default=0)}


def days_text(count: int) -> str:
    return t("telemetry_health.nodata_one_day") if count == 1 else t("telemetry_health.nodata_n_days", n=count)


def band_label(period: Period, width_px: float) -> Optional[tuple[str, bool]]:
    """(text, rotated) for a band of ``width_px``; ``None`` below 12 px (the tooltip names the period)."""
    title = t("telemetry_health.nodata_title")
    if width_px >= 120:
        span = f"{period.first:%d-%m} → {period.last:%d-%m} · {days_text(period.days)}" if period.days > 1 \
            else f"{period.first:%d-%m} · {days_text(1)}"
        return f"<b>{title}</b><br>{span}", False
    if width_px >= 56:
        return f"<b>{title}</b><br>{days_text(period.days)}", False
    if width_px >= 12:
        return (title if period.days == 1 else f"{title} · {days_text(period.days)}"), True
    return None


def band_shapes(found: list[Period], window: int, yrefs: list[str], label_y: Optional[float],
                plot_px: float = REFERENCE_PLOT_PX) -> tuple[list[dict], list[dict]]:
    """One solid band per period over each of ``yrefs`` (``"y domain"``, ``"y2 domain"``...), and its label
    centred on the first of them (``label_y`` as a paper fraction)."""
    shapes, notes = [], []
    for period in found:
        x0, x1 = period.first, period.last + pd.Timedelta(days=1)
        for ref in yrefs:
            shapes.append({"type": "rect", "xref": "x", "yref": ref, "x0": x0, "x1": x1, "y0": 0, "y1": 1,
                           "fillcolor": NODATA_FILL, "opacity": .9, "line": {"width": 0}, "layer": "below"})
            shapes += [{"type": "line", "xref": "x", "yref": ref, "x0": x, "x1": x, "y0": 0, "y1": 1,
                        "line": {"color": NODATA_LINE, "width": 1}, "layer": "below"} for x in (x0, x1)]
        width = period.days / max(window, 1) * plot_px
        label = band_label(period, width) if label_y is not None else None
        if label:
            text, rotated = label
            notes.append({"xref": "x", "yref": "paper", "x": x0 + (x1 - x0) / 2, "y": label_y, "showarrow": False,
                          "text": text, "font": {"size": 12 if not rotated else 11, "color": NODATA_TEXT},
                          "align": "center", "textangle": -90 if rotated else 0})
    return shapes, notes


def completeness_cells(days: pd.DatetimeIndex, share: pd.Series, xref: str = "x", anchor_y: float = 0.0) -> list[dict]:
    """The completeness row: one 9 px cell per day under the chart, blue at 0,15 + 0,85 × the share received; a
    no-data day is the grey cell with its outline."""
    shapes = []
    for day in days:
        value = share.get(day)
        if pd.isna(value):
            fill, line = NODATA_FILL, {"color": NODATA_LINE, "width": 0.8}
        else:
            fill, line = f"rgba({RECEIVED_BLUE},{0.15 + 0.85 * float(value):.3f})", {"width": 0}
        shapes.append({"type": "rect", "xref": xref, "yref": "paper", "ysizemode": "pixel", "yanchor": anchor_y,
                       "x0": day + pd.Timedelta(hours=1), "x1": day + pd.Timedelta(hours=23), "y0": -4, "y1": -4 - CELL_PX,
                       "fillcolor": fill, "line": line})
    return shapes


def completeness_label() -> dict:
    return {"xref": "paper", "yref": "paper", "x": 1, "y": 0, "xanchor": "left", "yanchor": "top", "xshift": 10,
            "yshift": -3, "showarrow": False, "text": t("telemetry_health.received_title"),
            "font": {"size": 11, "color": "#475569"}}


def day_hover(day: pd.Timestamp, share: Optional[float], valid: Optional[float]) -> str:
    if share is None or pd.isna(share):
        return t("telemetry_health.hover_no_data")
    return t("telemetry_health.hover_received", pct=f"{float(share) * 100:.0f}".replace(".", ","))

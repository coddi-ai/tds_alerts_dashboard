"""PDF of the fleet status of Predictivo (Resumen), A4 landscape: "Informe predictivo · <Componente> · Flota".

This module only draws. Everything printed arrives resolved in a `PredictiveFleetPdf`
(dashboard/callbacks/predictive_fleet_pdf_callbacks.py builds it from the same frames the Resumen tab reads),
so no state, ranking, hour or level is recomputed here. Pages:

  1. Corto Plazo: the fleet scatter (7-day vs 90-day ranking) with its four quadrants;
  2. Largo Plazo: one accumulated-ranking curve per unit over component hours, on the reference band's zones;
  3+. "Riesgo por modo de falla": every unit, grouped by combined state (Anormal, Alerta, Normal, Sin datos),
     highest 90-day average first, one column per failure mode coloured by its `risk_level`.

Both charts are drawn straight onto the page with ReportLab (vector: crisp at any zoom and in print), never
as a picture of the on-screen figure. Each chart takes its own state (short-term on page 1, long-term on
page 2); the matrix groups use the combined state of the KPI cards.

Every page has the same furniture: a running header (title, logos, blue rule) and a footer (generation line,
"Página N de M"). N de M needs the page count, so the footer is drawn in a second pass (`_FleetCanvas`).
Sizes are in points (1 px = 0.75 pt): matrix values are 9 pt (12 px) and its column headers 8.25 pt (11 px).
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from dashboard.components.labels import status_label
from dashboard.components.oil_report_pdf import FONT, FONT_BOLD, INK, MUTED, safe_text
from dashboard.components.pdf_common import NO_LOGOS, PdfLogos, logo_strip
from dashboard.components.predictive_state import (
    RISK_LEVEL_NO_DATA_COLOR,
    RISK_LEVEL_STYLE,
    RISK_LEVELS,
    STATE_COLORS,
    STATE_ZONE_FILL,
    STATE_ZONE_TEXT,
    risk_level_label,
)
from src.i18n import t

# ---------------------------------------------------------------------------
# Geometry and palette
# ---------------------------------------------------------------------------

PX = 0.75
PAGE_W, PAGE_H = landscape(A4)
MARGIN_X = 30.0                       # >= 10 mm on every side
MARGIN_Y = 31.0                       # nothing is drawn within 10 mm (28.35 pt) of a page edge
CONTENT_W = PAGE_W - 2 * MARGIN_X
HEADER_TOP = PAGE_H - MARGIN_Y        # the running header starts here...
HEADER_RULE_Y = HEADER_TOP - 34.0     # ...and its blue rule sits here
FRAME_TOP = HEADER_RULE_Y - 8.0
FOOTER_TEXT_Y = MARGIN_Y + 2.0
FOOTER_RULE_Y = FOOTER_TEXT_Y + 14.0
FRAME_BOTTOM = FOOTER_RULE_Y + 8.0
FRAME_H = FRAME_TOP - FRAME_BOTTOM

FONT_ITALIC = "Helvetica-Oblique"
BLUE = colors.HexColor("#0B5ED7")
GREY_RULE = colors.HexColor("#c4c9d2")
PILL_RULE = colors.HexColor("#9aa3b2")
HEAD_FILL = colors.HexColor("#eef1f6")
CELL_GREY = colors.HexColor("#f3f4f6")
GRID_LINE = colors.HexColor("#e5e8ee")
AXIS_INK = colors.HexColor("#4b5563")

# Matrix
ROW_H = 5 * 72 / 25.4                 # 5 mm
MATRIX_VALUE_PT = 9.0                 # 12 px
MATRIX_HEAD_PT = 8.25                 # 11 px
MATRIX_HEAD_LEADING = 9.6
UNIT_COL_W, AVG_COL_W, HOURS_COL_W = 46.0, 46.0, 52.0
CELL_PAD = 1.5
HEAD_PAD = 1.0                        # the longest header word (Turbocompresor) must fit a mode column

# the three states a chart or a group can carry, worst first, plus the matrix's "no data" group
STATES = ("Anormal", "Alerta", "Normal")
NO_DATA = "Sin Datos"
GROUP_ORDER = (*STATES, NO_DATA)

# Group bands: the tones the Estado badges of the on-screen failure-mode table use
# (tab_predictive_overview._status_colors); a test keeps the two in step.
BAND_STYLE = {
    "Anormal": dict(bg="#fcebeb", ink="#a32d2d"),
    "Alerta": dict(bg="#faeeda", ink="#854f0b"),
    "Normal": dict(bg="#eaf3de", ink="#3b6d11"),
    NO_DATA: dict(bg="#f0f0f0", ink="#444444"),
}

# Marker radius (pt) per state in the scatter: Anormal and Alerta stand out, Normal is quiet.
SCATTER_RADIUS = {"Anormal": 7.0, "Alerta": 6.0, "Normal": 3.0}
NORMAL_ALPHA = 0.5
LINE_WIDTH = {"Anormal": 2.5 * PX, "Alerta": 2.5 * PX, "Normal": 1.0 * PX}
NORMAL_LINE_ALPHA = 0.5
END_RADIUS = {"Anormal": 4.2, "Alerta": 3.8, "Normal": 2.2}
LABEL_PT = 9.0
TICK_PT = 8.25

X_STEP_DEFAULT = 5_000.0              # component hours between ticks
Y_STEP_DEFAULT = 200_000.0            # accumulated ranking between ticks


def _hex(color) -> str:
    return color if isinstance(color, str) else color.hexval().replace("0x", "#")


def _blend(css_color: str) -> colors.Color:
    """`rgba(r,g,b,a)` (the dashboard's translucent zone tints) as the opaque colour it shows over white
    paper; a plain hex passes through."""
    match = re.match(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+))?\s*\)", css_color or "")
    if not match:
        return colors.HexColor(css_color)
    red, green, blue = (float(match.group(i)) for i in (1, 2, 3))
    alpha = float(match.group(4)) if match.group(4) is not None else 1.0
    return colors.Color(*((255 - (255 - c) * alpha) / 255 for c in (red, green, blue)))


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScatterPoint:
    unit: str
    x: float
    y: float
    state: str                         # Anormal / Alerta / Normal (the short-term state)


@dataclass(frozen=True)
class ScatterChart:
    points: Tuple[ScatterPoint, ...]
    x_range: Tuple[float, float]       # axis ranges, as the on-screen chart computes them
    y_range: Tuple[float, float]
    x_label: str
    y_label: str
    thresholds: Optional[Tuple[float, float]]    # quadrant dividers; None = no quadrants

    def counts(self) -> Dict[str, int]:
        return {state: sum(1 for p in self.points if p.state == state) for state in STATES}


@dataclass(frozen=True)
class CurveSeries:
    unit: str
    hours: Tuple[float, ...]
    ranking: Tuple[float, ...]
    state: str                         # the long-term state of the unit's last point


@dataclass(frozen=True)
class LongChart:
    series: Tuple[CurveSeries, ...]
    x_max: float                       # the axis ends here (a multiple of the tick step)
    y_max: float
    x_step: float
    y_step: float
    zone_hours: Tuple[float, ...] = ()           # the reference band: hours grid,
    zone_alerta: Tuple[float, ...] = ()          # the Normal/Alerta edge (dashed)
    zone_umbral: Tuple[float, ...] = ()          # and the Alerta/Anormal edge (dotted), over that grid

    def counts(self) -> Dict[str, int]:
        return {state: sum(1 for s in self.series if s.state == state) for state in STATES}


@dataclass(frozen=True)
class UnitRow:
    unit: str
    state: str                         # the combined state of the KPI cards (or "Sin Datos")
    avg_90d: Optional[float]
    hours: Optional[float]
    # failure-mode key -> (score as the screen shows it, risk_level)
    modes: Dict[str, Tuple[Optional[float], Optional[str]]] = field(default_factory=dict)


@dataclass(frozen=True)
class PredictiveFleetPdf:
    client_name: str                   # "Capstone"
    component_title: str               # "Motor"
    model_date: str                    # ISO date of the model run
    generated_on: str                  # ISO date of the download
    scatter: Optional[ScatterChart]
    long: Optional[LongChart]
    modes: Tuple[Tuple[str, str], ...]           # (key, label), the matrix's column order
    rows: Tuple[UnitRow, ...]
    window_days: int = 90
    logos: PdfLogos = NO_LOGOS


# ---------------------------------------------------------------------------
# Axis helpers (the builder uses them too, so the model carries final limits)
# ---------------------------------------------------------------------------


def nice_step(maximum: float, preferred: float) -> float:
    """`preferred` when it gives 3 to 12 intervals up to `maximum`; else a 1/2/5 x 10^k step giving about 6."""
    if maximum > 0 and 3 <= maximum / preferred <= 12:
        return preferred
    raw = max(maximum, 1e-9) / 6.0
    magnitude = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        if raw <= factor * magnitude:
            return factor * magnitude
    return 10 * magnitude


def axis_limit(maximum: float, step: float) -> float:
    """The first multiple of `step` at or above `maximum` (at least one step)."""
    return max(math.ceil(maximum / step - 1e-9), 1) * step


def tick_values(low: float, high: float, step: float) -> List[float]:
    first = math.ceil(low / step - 1e-9)
    ticks, k = [], first
    while k * step <= high + 1e-9:
        ticks.append(k * step)
        k += 1
    return ticks


def format_thousands(value: float, separator: str = ".") -> str:
    """12345 -> "12.345" (the charts' Spanish thousands separator); the matrix hours pass ",""."""
    return f"{value:,.0f}".replace(",", separator)


# ---------------------------------------------------------------------------
# Label placement (pure)
# ---------------------------------------------------------------------------

Rect = Tuple[float, float, float, float]       # x0, y0, x1, y1


def _overlap(a: Rect, b: Rect) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    return width * height if width > 0 and height > 0 else 0.0


def _circle_rect(cx: float, cy: float, radius: float) -> Rect:
    return (cx - radius, cy - radius, cx + radius, cy + radius)


_EPSILON = 1e-6                                # smaller areas (pt^2) are rounding, not overlap

# direction (dx, dy) in preference order: right, above, below, left, then the diagonals
_DIRECTIONS = ((1, 0), (0, 1), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))


def _label_rect(cx: float, cy: float, radius: float, direction, width: float, height: float, gap: float) -> Rect:
    dx, dy = direction
    reach = radius + gap
    diagonal = reach * 0.72
    if dx == 0:
        x0 = cx - width / 2
    elif dy == 0:
        x0 = cx + reach if dx > 0 else cx - reach - width
    else:
        x0 = cx + diagonal if dx > 0 else cx - diagonal - width
    if dy == 0:
        y0 = cy - height / 2
    elif dx == 0:
        y0 = cy + reach if dy > 0 else cy - reach - height
    else:
        y0 = cy + diagonal if dy > 0 else cy - diagonal - height
    return (x0, y0, x0 + width, y0 + height)


def place_labels(anchors: Sequence[Tuple[float, float, float, str]], bounds: Rect, *,
                 font: str = FONT_BOLD, size: float = LABEL_PT, blocked: Sequence[Rect] = (),
                 obstacles: Sequence[Rect] = (), gap: float = 2.0) -> List[Rect]:
    """A rectangle for every label, in the order of `anchors` ((x, y, marker radius, text), most important
    first), none overlapping another label, a marker (`obstacles`: every marker of the chart), a `blocked`
    area (zone captions) or leaving `bounds`. The label goes beside its marker; when all eight sides are
    taken it moves further out, ring by ring, so every label is placed: when the chart is so crowded that
    nothing is free the least-overlapping spot wins (a label is never dropped)."""
    height = size * 1.0
    placed: List[Rect] = []
    for x, y, radius, text in anchors:
        width = stringWidth(safe_text(text), font, size)
        best: Optional[Tuple[float, Rect]] = None
        for ring in range(0, 6):
            for direction in _DIRECTIONS:
                rect = _label_rect(x, y, radius, direction, width, height, gap + ring * (size * 0.9))
                cost = sum(_overlap(rect, other) for other in (*placed, *blocked, *obstacles))
                outside = max(0.0, width * height - _overlap(rect, bounds))
                cost += outside * 4.0                            # leaving the plot costs more than touching a label
                cost = 0.0 if cost < _EPSILON else cost          # float noise is not an overlap
                if best is None or cost < best[0]:
                    best = (cost, rect)
                if cost == 0.0:
                    break
            if best is not None and best[0] == 0.0:
                break
        placed.append(best[1])
    return placed


# ---------------------------------------------------------------------------
# Drawing primitives
# ---------------------------------------------------------------------------


def _halo_text(canv, x: float, y: float, text: str, *, font: str, size: float, ink, halo=colors.white,
               halo_width: float = 2.8):
    """`text` with a white outline underneath it, so it reads over lines, zones and markers."""
    text = safe_text(text)
    canv.saveState()
    canv.setLineJoin(1)
    canv.setLineWidth(halo_width)
    canv.setStrokeColor(halo)
    canv.setFillColor(halo)
    outline = canv.beginText(x, y)
    outline.setFont(font, size)
    outline.setTextRenderMode(2)           # fill + stroke, both in the halo colour
    outline.textOut(text)
    outline.setTextRenderMode(0)           # "Tr" is graphics state: put it back, or the text below is outlined too
    canv.drawText(outline)
    canv.setFillColor(ink)
    plain = canv.beginText(x, y)
    plain.setFont(font, size)
    plain.textOut(text)
    canv.drawText(plain)
    canv.restoreState()


class _Painted(Flowable):
    """A block of the page drawn by `paint(canvas, width, height)` in its own origin (bottom-left)."""

    def __init__(self, width: float, height: float, paint: Callable):
        super().__init__()
        self.width, self.height, self._paint = width, height, paint

    def wrap(self, availWidth, availHeight):
        return self.width, self.height

    def draw(self):
        self.canv.saveState()
        self._paint(self.canv, self.width, self.height)
        self.canv.restoreState()


def _axis_frame(canv, plot: Rect, x_ticks: Sequence[float], y_ticks: Sequence[float], x_of, y_of,
                x_fmt, y_fmt, x_title: str, y_title: str):
    """Grid, tick labels, the plot's border and the axis titles."""
    x0, y0, x1, y1 = plot
    canv.setStrokeColor(GRID_LINE)
    canv.setLineWidth(0.5)
    for value in x_ticks:
        canv.line(x_of(value), y0, x_of(value), y1)
    for value in y_ticks:
        canv.line(x0, y_of(value), x1, y_of(value))
    canv.setFillColor(AXIS_INK)
    canv.setFont(FONT, TICK_PT)
    for value in x_ticks:
        canv.drawCentredString(x_of(value), y0 - 11, safe_text(x_fmt(value)))
    for value in y_ticks:
        canv.drawRightString(x0 - 5, y_of(value) - TICK_PT * 0.35, safe_text(y_fmt(value)))
    canv.setFont(FONT_BOLD, LABEL_PT)
    canv.drawCentredString((x0 + x1) / 2, y0 - 27, safe_text(x_title))
    canv.saveState()
    canv.translate(x0 - 44 if max((len(y_fmt(v)) for v in y_ticks), default=0) < 6 else x0 - 58, (y0 + y1) / 2)
    canv.rotate(90)
    canv.drawCentredString(0, 0, safe_text(y_title))
    canv.restoreState()
    canv.setStrokeColor(AXIS_INK)
    canv.setLineWidth(0.7)
    canv.rect(x0, y0, x1 - x0, y1 - y0, stroke=1, fill=0)


# ---------------------------------------------------------------------------
# Page 1: the Corto Plazo scatter
# ---------------------------------------------------------------------------


def _zone_captions() -> Dict[str, str]:
    return {
        "critical": t("predictive_charts.critica_sostenida"),
        "worsened": t("predictive_charts.empeoro_de_golpe"),
        "improved": t("predictive_charts.mejoro_recientemente"),
        "healthy": t("predictive_charts.zona_saludable"),
    }


_ZONE_STATE = {"critical": "Anormal", "worsened": "Alerta", "improved": "Alerta", "healthy": "Normal"}


def paint_scatter(canv, width: float, height: float, chart: ScatterChart):
    plot: Rect = (58.0, 40.0, width - 14.0, height - 10.0)
    x0, y0, x1, y1 = plot
    (lo_x, hi_x), (lo_y, hi_y) = chart.x_range, chart.y_range

    def x_of(value):
        return x0 + (value - lo_x) / (hi_x - lo_x) * (x1 - x0)

    def y_of(value):
        return y0 + (value - lo_y) / (hi_y - lo_y) * (y1 - y0)

    blocked: List[Rect] = []
    zone_captions: List[tuple] = []        # drawn after the markers, so a caption is never struck through by a dot
    if chart.thresholds is not None:
        tx, ty = chart.thresholds
        quadrants = {
            "critical": (tx, ty, hi_x, hi_y), "worsened": (tx, lo_y, hi_x, ty),
            "improved": (lo_x, ty, tx, hi_y), "healthy": (lo_x, lo_y, tx, ty),
        }
        captions = _zone_captions()
        for zone, (qx0, qy0, qx1, qy1) in quadrants.items():
            canv.setFillColor(_blend(STATE_ZONE_FILL[_ZONE_STATE[zone]]))
            canv.rect(x_of(qx0), y_of(qy0), x_of(qx1) - x_of(qx0), y_of(qy1) - y_of(qy0), stroke=0, fill=1)
    step_x = nice_step(hi_x - lo_x, 10.0)
    step_y = nice_step(hi_y - lo_y, 10.0)
    _axis_frame(canv, plot, tick_values(lo_x, hi_x, step_x), tick_values(lo_y, hi_y, step_y), x_of, y_of,
                lambda v: f"{v:.0f}", lambda v: f"{v:.0f}", chart.x_label, chart.y_label)
    if chart.thresholds is not None:
        tx, ty = chart.thresholds
        canv.saveState()
        canv.setStrokeColor(colors.Color(0, 0, 0, alpha=0.55))
        canv.setLineWidth(0.9)
        canv.setDash(5, 3)
        canv.line(x_of(tx), y0, x_of(tx), y1)
        canv.line(x0, y_of(ty), x1, y_of(ty))
        canv.restoreState()
        for zone, (qx0, qy0, qx1, qy1) in quadrants.items():
            text = captions[zone]
            state = _ZONE_STATE[zone]
            cx, cy = (x_of(qx0) + x_of(qx1)) / 2, (y_of(qy0) + y_of(qy1)) / 2
            w = stringWidth(safe_text(text), FONT_BOLD, LABEL_PT + 1)
            zone_captions.append((cx - w / 2, cy - 3, text, state))
            blocked.append((cx - w / 2 - 2, cy - 6, cx + w / 2 + 2, cy + 10))

    # clip to the plot: a point on the edge may not bleed over the axis titles
    canv.saveState()
    clip = canv.beginPath()
    clip.rect(x0 - 8, y0 - 8, x1 - x0 + 16, y1 - y0 + 16)
    canv.clipPath(clip, stroke=0, fill=0)
    points = sorted(chart.points, key=lambda p: (-STATES.index(p.state) if p.state in STATES else 0, p.unit))
    for point in points:                       # Normal first, so the severe ones sit on top
        px, py = x_of(point.x), y_of(point.y)
        color = colors.HexColor(STATE_COLORS[point.state])
        radius = SCATTER_RADIUS[point.state]
        if point.state == "Normal":
            canv.saveState()
            canv.setFillAlpha(NORMAL_ALPHA)
            canv.setFillColor(color)
            canv.circle(px, py, radius, stroke=0, fill=1)
            canv.restoreState()
        else:
            canv.setFillColor(color)
            canv.setStrokeColor(colors.white)
            canv.setLineWidth(1.5)
            canv.circle(px, py, radius, stroke=1, fill=1)
    canv.restoreState()

    for x, y, text, state in zone_captions:
        _halo_text(canv, x, y, text, font=FONT_BOLD, size=LABEL_PT + 1, ink=colors.HexColor(STATE_ZONE_TEXT[state]),
                   halo=_blend(STATE_ZONE_FILL[state]), halo_width=2.2)

    flagged = [p for p in chart.points if p.state in ("Anormal", "Alerta")]
    flagged.sort(key=lambda p: (STATES.index(p.state), p.unit))
    obstacles = [_circle_rect(x_of(p.x), y_of(p.y), SCATTER_RADIUS[p.state]) for p in chart.points
                 if p.state != "Normal"]
    anchors = [(x_of(p.x), y_of(p.y), SCATTER_RADIUS[p.state], p.unit) for p in flagged]
    rects = place_labels(anchors, (x0 - 4, y0 - 4, x1 + 4, y1 + 4), blocked=blocked, obstacles=obstacles)
    for point, rect in zip(flagged, rects):
        _halo_text(canv, rect[0], rect[1] + LABEL_PT * 0.22, point.unit, font=FONT_BOLD, size=LABEL_PT, ink=INK)


# ---------------------------------------------------------------------------
# Page 2: the Largo Plazo curves
# ---------------------------------------------------------------------------


def paint_long(canv, width: float, height: float, chart: LongChart):
    plot: Rect = (72.0, 40.0, width - 46.0, height - 10.0)
    x0, y0, x1, y1 = plot
    x_top, y_top = chart.x_max, chart.y_max

    def x_of(value):
        return x0 + value / x_top * (x1 - x0)

    def y_of(value):
        return y0 + value / y_top * (y1 - y0)

    # Zones: Normal below the dashed edge, Alerta between the edges, Anormal above the dotted one.
    if chart.zone_hours:
        canv.saveState()
        edge_clip = canv.beginPath()
        edge_clip.rect(x0, y0, x1 - x0, y1 - y0)         # a band that runs past the axis end is cut at the plot's border
        canv.clipPath(edge_clip, stroke=0, fill=0)
        grid, alerta, umbral = chart.zone_hours, chart.zone_alerta, chart.zone_umbral
        for state, lower, upper in (
            ("Normal", [0.0] * len(grid), alerta),
            ("Alerta", alerta, umbral),
            ("Anormal", umbral, [y_top] * len(grid)),
        ):
            path = canv.beginPath()
            path.moveTo(x_of(grid[0]), y_of(upper[0]))
            for h, v in zip(grid[1:], upper[1:]):
                path.lineTo(x_of(h), y_of(v))
            for h, v in zip(reversed(grid), reversed(lower)):
                path.lineTo(x_of(h), y_of(v))
            path.close()
            canv.setFillColor(_blend(STATE_ZONE_FILL[state]))
            canv.drawPath(path, stroke=0, fill=1)
        canv.restoreState()
    _axis_frame(
        canv, plot, tick_values(0, x_top, chart.x_step), tick_values(0, y_top, chart.y_step), x_of, y_of,
        format_thousands, format_thousands, t("predictive_charts.long_x_axis"), t("predictive_charts.long_y_axis"),
    )
    blocked: List[Rect] = []
    zone_captions: List[tuple] = []        # drawn after the curves, so a caption is never struck through by a line
    if chart.zone_hours:
        edge_a = [(x_of(h), y_of(v)) for h, v in zip(chart.zone_hours, chart.zone_alerta)]
        edge_u = [(x_of(h), y_of(v)) for h, v in zip(chart.zone_hours, chart.zone_umbral)]
        for points, dash, rgba in ((edge_a, (6, 3), (0.07, 0.09, 0.15, 0.6)), (edge_u, (1.5, 3), (0.78, 0.24, 0.16, 0.75))):
            canv.saveState()
            canv.setStrokeColor(colors.Color(*rgba[:3], alpha=rgba[3]))
            canv.setLineWidth(1.1)
            canv.setDash(*dash)
            path = canv.beginPath()
            path.moveTo(*points[0])
            for px, py in points[1:]:
                path.lineTo(px, py)
            canv.drawPath(path, stroke=1, fill=0)
            canv.restoreState()

        def interp(values, hours):
            return float(_interp(hours, chart.zone_hours, values))

        def zone_anchor(state):
            """(hours, ranking) where a zone's caption goes: well inside the zone, not on the plot's border."""
            if state == "Anormal":
                hours = x_top * 0.12
                return hours, interp(chart.zone_umbral, hours) + (y_top - interp(chart.zone_umbral, hours)) * 0.6
            if state == "Alerta":      # where the band between the two edges is tallest
                hours = max((x_top * i / 40 for i in range(4, 37)),
                            key=lambda h: interp(chart.zone_umbral, h) - interp(chart.zone_alerta, h))
                return hours, (interp(chart.zone_alerta, hours) + interp(chart.zone_umbral, hours)) / 2
            hours = x_top * 0.85
            return hours, interp(chart.zone_alerta, hours) * 0.25

        for state in ("Anormal", "Alerta", "Normal"):
            hours, ranking = zone_anchor(state)
            text = status_label(state)
            w = stringWidth(safe_text(text), FONT_BOLD, LABEL_PT + 1)
            cx, cy = x_of(hours), y_of(ranking)
            zone_captions.append((cx - w / 2, cy - 3, text, state))
            blocked.append((cx - w / 2 - 2, cy - 6, cx + w / 2 + 2, cy + 10))

    canv.saveState()
    clip = canv.beginPath()
    clip.rect(x0, y0 - 1, x1 - x0 + 1, y1 - y0 + 2)
    canv.clipPath(clip, stroke=0, fill=0)
    ordered = sorted(chart.series, key=lambda s: (-STATES.index(s.state) if s.state in STATES else -3, s.unit))
    for series in ordered:                       # Normal first, severe on top
        color = colors.HexColor(STATE_COLORS.get(series.state, "#6b7280"))
        thin = series.state == "Normal"
        canv.saveState()
        canv.setStrokeColor(color)
        canv.setLineWidth(LINE_WIDTH.get(series.state, LINE_WIDTH["Normal"]))
        canv.setLineJoin(1)
        canv.setLineCap(1)
        if thin:
            canv.setStrokeAlpha(NORMAL_LINE_ALPHA)
        path = canv.beginPath()
        path.moveTo(x_of(series.hours[0]), y_of(series.ranking[0]))
        for h, v in zip(series.hours[1:], series.ranking[1:]):
            path.lineTo(x_of(h), y_of(v))
        canv.drawPath(path, stroke=1, fill=0)
        canv.restoreState()
    for series in ordered:                       # end markers on top of every line
        color = colors.HexColor(STATE_COLORS.get(series.state, "#6b7280"))
        radius = END_RADIUS.get(series.state, END_RADIUS["Normal"])
        canv.saveState()
        if series.state == "Normal":
            canv.setFillAlpha(0.75)
        canv.setFillColor(color)
        canv.setStrokeColor(colors.white)
        canv.setLineWidth(1.0)
        canv.circle(x_of(series.hours[-1]), y_of(series.ranking[-1]), radius, stroke=1, fill=1)
        canv.restoreState()
    canv.restoreState()

    for x, y, text, state in zone_captions:
        _halo_text(canv, x, y, text, font=FONT_BOLD, size=LABEL_PT + 1, ink=colors.HexColor(STATE_ZONE_TEXT[state]),
                   halo=_blend(STATE_ZONE_FILL[state]), halo_width=2.2)

    flagged = [s for s in chart.series if s.state in ("Anormal", "Alerta")]
    flagged.sort(key=lambda s: (STATES.index(s.state), s.unit))
    obstacles = [_circle_rect(x_of(s.hours[-1]), y_of(s.ranking[-1]), END_RADIUS.get(s.state, END_RADIUS["Normal"]))
                 for s in chart.series]
    anchors = [(x_of(s.hours[-1]), y_of(s.ranking[-1]), END_RADIUS[s.state], s.unit) for s in flagged]
    rects = place_labels(anchors, (x0 - 4, y0 - 4, x1 + 40, y1 + 4), blocked=blocked, obstacles=obstacles)
    for series, rect in zip(flagged, rects):
        _halo_text(canv, rect[0], rect[1] + LABEL_PT * 0.22, series.unit, font=FONT_BOLD, size=LABEL_PT, ink=INK)


def _interp(x: float, xs: Sequence[float], ys: Sequence[float]) -> float:
    """Linear interpolation on an ascending grid, held flat past both ends."""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    span = xs[hi] - xs[lo]
    return ys[lo] if span == 0 else ys[lo] + (ys[hi] - ys[lo]) * (x - xs[lo]) / span


# ---------------------------------------------------------------------------
# Legends
# ---------------------------------------------------------------------------


class StatePills(Flowable):
    """Three outlined pills, each with a coloured dot and the state's count: "Anormal (3)"."""

    HEIGHT = 20.0

    def __init__(self, counts: Dict[str, int]):
        super().__init__()
        self.counts = counts
        self.height = self.HEIGHT

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        return availWidth, self.HEIGHT

    def draw(self):
        canv, x = self.canv, 0.0
        for state in STATES:
            text = safe_text(t("predictive_fleet_pdf.pill", state=status_label(state), count=self.counts.get(state, 0)))
            width = stringWidth(text, FONT_BOLD, LABEL_PT) + 30
            canv.setStrokeColor(PILL_RULE)
            canv.setLineWidth(0.8)
            canv.setFillColor(colors.white)
            canv.roundRect(x, 1, width, self.HEIGHT - 2, (self.HEIGHT - 2) / 2, stroke=1, fill=1)
            canv.setFillColor(colors.HexColor(STATE_COLORS[state]))
            canv.circle(x + 10, self.HEIGHT / 2, 4, stroke=0, fill=1)
            canv.setFillColor(colors.HexColor(STATE_ZONE_TEXT[state]))
            canv.setFont(FONT_BOLD, LABEL_PT)
            canv.drawString(x + 20, self.HEIGHT / 2 - LABEL_PT * 0.35, text)
            x += width + 8


class LevelLegend(Flowable):
    """Colour swatches of the five cell levels of the matrix."""

    HEIGHT = 16.0

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        return availWidth, self.HEIGHT

    def draw(self):
        canv, x = self.canv, 0.0
        items = [(risk_level_label(level), colors.HexColor(RISK_LEVEL_STYLE[level]["cell_bg"]),
                  colors.HexColor(RISK_LEVEL_STYLE[level]["cell_text"])) for level in RISK_LEVELS]
        items.append((t("predictive_fleet_pdf.legend_no_data"), colors.HexColor(RISK_LEVEL_NO_DATA_COLOR), AXIS_INK))
        for label, fill, ink in items:
            canv.setFillColor(fill)
            canv.setStrokeColor(GREY_RULE)
            canv.setLineWidth(0.6)
            canv.rect(x, 2, 18, 11, stroke=1, fill=1)
            canv.setFillColor(INK)
            canv.setFont(FONT, MATRIX_VALUE_PT)
            canv.drawString(x + 23, 4.5, safe_text(label))
            x += 23 + stringWidth(safe_text(label), FONT, MATRIX_VALUE_PT) + 16


# ---------------------------------------------------------------------------
# Matrix pages
# ---------------------------------------------------------------------------


def sorted_groups(rows: Sequence[UnitRow]) -> List[Tuple[str, List[UnitRow]]]:
    """[(state, rows)] in the order Anormal, Alerta, Normal and Sin datos (only when it has units); inside
    a group the highest 90-day average first, then the unit id ascending (natural order: CA-9 before CA-10)."""
    def natural(unit: str):
        return tuple(int(chunk) if chunk.isdigit() else chunk.lower() for chunk in re.split(r"(\d+)", unit or ""))

    groups = []
    for state in GROUP_ORDER:
        members = [row for row in rows if (row.state if row.state in STATES else NO_DATA) == state]
        if not members:
            continue
        members.sort(key=lambda r: (r.avg_90d is None, -(r.avg_90d if r.avg_90d is not None else 0.0), natural(r.unit)))
        groups.append((state, members))
    return groups


def paginate_matrix(groups: Sequence[Tuple[str, List[UnitRow]]], first_capacity: int, capacity: int):
    """Split the matrix into pages of at most `first_capacity` / `capacity` rows (bands count as rows).
    Items are ("band", state, total, continued) or ("row", UnitRow). A band is never the last row of a page
    (it moves to the next one), and a group that carries on onto a new page starts it with its band again
    ("continuación"), so a page never shows units without the state they belong to."""
    items: List[tuple] = []
    for state, members in groups:
        items.append(("band", state, len(members), False))
        items.extend(("row", row, state) for row in members)
    pages: List[List[tuple]] = []
    index, room = 0, max(first_capacity, 2)
    while index < len(items):
        page: List[tuple] = []
        if pages and items[index][0] == "row":                  # a group carried over from the last page
            state = items[index][2]
            total = next(item[2] for item in items if item[0] == "band" and item[1] == state)
            page.append(("band", state, total, True))
        while index < len(items) and len(page) < room:
            page.append(items[index])
            index += 1
        while len(page) > 1 and page[-1][0] == "band":          # a band is never alone at the bottom
            page.pop()
            index -= 1
        pages.append(page)
        room = max(capacity, 2)
    return pages


def _matrix_styles():
    base = dict(fontName=FONT, fontSize=MATRIX_VALUE_PT, leading=MATRIX_VALUE_PT + 1)
    return {
        "head": ParagraphStyle("pf_head", fontName=FONT, fontSize=MATRIX_HEAD_PT, leading=MATRIX_HEAD_LEADING,
                               textColor=colors.HexColor("#1f2937"), alignment=TA_CENTER),
        "head_left": ParagraphStyle("pf_head_left", fontName=FONT, fontSize=MATRIX_HEAD_PT,
                                    leading=MATRIX_HEAD_LEADING, textColor=colors.HexColor("#1f2937"), alignment=TA_LEFT),
        "body": ParagraphStyle("pf_body", textColor=INK, **base),
    }


def matrix_column_widths(n_modes: int) -> List[float]:
    free = CONTENT_W - UNIT_COL_W - AVG_COL_W - HOURS_COL_W
    return [UNIT_COL_W, AVG_COL_W, HOURS_COL_W] + [free / max(n_modes, 1)] * n_modes


def _head_paragraphs(model: PredictiveFleetPdf, widths: List[float]) -> Tuple[List[Paragraph], float]:
    styles = _matrix_styles()
    labels = [t("predictive_fleet_pdf.col_unit"), t("predictive_fleet_pdf.col_avg_90d"), t("predictive_fleet_pdf.col_hours")]
    labels += [label for _key, label in model.modes]
    cells, height = [], 0.0
    for index, label in enumerate(labels):
        style = styles["head_left"] if index == 0 else styles["head"]
        para = Paragraph(escape(safe_text(label)), style)
        _w, h = para.wrap(widths[index] - 2 * HEAD_PAD, 1000)
        height = max(height, h)
        cells.append(para)
    return cells, height + 8


def _cell_text(score: Optional[float]) -> str:
    return t("predictive_fleet_pdf.no_value") if score is None else f"{score:.0f}"


def _matrix_table(model: PredictiveFleetPdf, items: List[tuple], widths: List[float],
                  head: List[Paragraph], head_h: float) -> Table:
    """One page of the matrix: the column header, then bands and unit rows."""
    n_cols = len(widths)
    data: List[list] = [head]
    heights = [head_h]
    commands: list = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), CELL_PAD), ("RIGHTPADDING", (0, 0), (-1, -1), CELL_PAD),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("LEFTPADDING", (0, 0), (-1, 0), HEAD_PAD), ("RIGHTPADDING", (0, 0), (-1, 0), HEAD_PAD),
        ("BACKGROUND", (0, 0), (-1, 0), HEAD_FILL),
        ("LINEABOVE", (0, 0), (-1, 0), 0.8, GREY_RULE), ("LINEBELOW", (0, 0), (-1, 0), 0.8, GREY_RULE),
        ("GRID", (0, 1), (-1, -1), 0.4, colors.white),
    ]
    for item in items:
        r = len(data)
        if item[0] == "band":
            _kind, state, total, continued = item
            style = BAND_STYLE[state]
            key = "predictive_fleet_pdf.band_one" if total == 1 else "predictive_fleet_pdf.band_many"
            text = t(key, state=status_label(state).upper(), count=total)
            if continued:
                text += " " + t("predictive_fleet_pdf.band_continued")
            data.append([text] + [""] * (n_cols - 1))
            heights.append(ROW_H)
            commands += [
                ("SPAN", (0, r), (-1, r)),
                ("BACKGROUND", (0, r), (-1, r), colors.HexColor(style["bg"])),
                ("TEXTCOLOR", (0, r), (-1, r), colors.HexColor(style["ink"])),
                ("FONTNAME", (0, r), (-1, r), FONT_BOLD), ("FONTSIZE", (0, r), (-1, r), MATRIX_VALUE_PT),
                ("ALIGN", (0, r), (-1, r), "LEFT"),
            ]
            continue
        _kind, row, state = item
        ink = colors.HexColor(BAND_STYLE[state]["ink"])
        cells = [row.unit,
                 "–" if row.avg_90d is None else f"{row.avg_90d:.1f}",
                 "–" if row.hours is None else format_thousands(row.hours, ","),
                 ]
        commands += [
            ("FONTNAME", (0, r), (1, r), FONT_BOLD), ("FONTNAME", (2, r), (2, r), FONT),
            ("FONTSIZE", (0, r), (-1, r), MATRIX_VALUE_PT),
            ("TEXTCOLOR", (0, r), (0, r), INK),
            ("ALIGN", (0, r), (0, r), "LEFT"),
            ("ALIGN", (1, r), (1, r), "CENTER"), ("BACKGROUND", (1, r), (1, r), CELL_GREY),
            ("TEXTCOLOR", (1, r), (1, r), ink),
            ("ALIGN", (2, r), (2, r), "RIGHT"), ("TEXTCOLOR", (2, r), (2, r), INK),
        ]
        for offset, (key, _label) in enumerate(model.modes):
            col = 3 + offset
            score, level = row.modes.get(key, (None, None))
            style = RISK_LEVEL_STYLE.get(level) if level in RISK_LEVEL_STYLE else None
            if style is None:
                fill, text_ink, bold = colors.HexColor(RISK_LEVEL_NO_DATA_COLOR), AXIS_INK, False
            else:
                fill, text_ink = colors.HexColor(style["cell_bg"]), colors.HexColor(style["cell_text"])
                bold = level in ("Prioridad alta", "Critico")        # readable in grayscale
            cells.append(_cell_text(score))
            commands += [
                ("BACKGROUND", (col, r), (col, r), fill), ("TEXTCOLOR", (col, r), (col, r), text_ink),
                ("FONTNAME", (col, r), (col, r), FONT_BOLD if bold else FONT), ("ALIGN", (col, r), (col, r), "CENTER"),
            ]
        data.append(cells)
        heights.append(ROW_H)
    table = Table(data, colWidths=widths, rowHeights=heights, hAlign="LEFT")
    table.setStyle(TableStyle(commands))
    return table


# ---------------------------------------------------------------------------
# Page furniture
# ---------------------------------------------------------------------------


def running_title(model: PredictiveFleetPdf) -> str:
    return t("predictive_fleet_pdf.running_title", component=model.component_title, client=model.client_name)


def draw_running_header(canv, model: PredictiveFleetPdf):
    """Title (bold) on the left, the logos on the right, a thin blue rule underneath."""
    canv.saveState()
    canv.setFillColor(INK)
    canv.setFont(FONT_BOLD, 12)
    canv.drawString(MARGIN_X, HEADER_RULE_Y + 14, safe_text(running_title(model)))
    strip = logo_strip(model.logos)
    if strip is not None:
        slot, slot_w = strip
        _w, slot_h = slot.wrap(slot_w, 100)
        # the slot is 30 pt high (a 40 px logo) and ends at the top of the header zone, not above it
        slot.drawOn(canv, PAGE_W - MARGIN_X - slot_w, HEADER_RULE_Y + 4 + max(0.0, (30 - slot_h) / 2))
    canv.setStrokeColor(BLUE)
    canv.setLineWidth(1.2)
    canv.line(MARGIN_X, HEADER_RULE_Y, PAGE_W - MARGIN_X, HEADER_RULE_Y)
    canv.restoreState()


class _FleetCanvas(pdfcanvas.Canvas):
    """Draws the footer of every page once the page count is known ("Página N de M")."""

    def __init__(self, *args, model=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.model = model
        self._saved_pages: List[dict] = []

    def showPage(self):
        self._saved_pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_pages)
        for state in self._saved_pages:
            self.__dict__.update(state)
            self._draw_footer(self._pageNumber, total)
            super().showPage()
        super().save()

    def _draw_footer(self, page: int, total: int):
        model = self.model
        if model is None:
            return
        self.saveState()
        self.setStrokeColor(GREY_RULE)
        self.setLineWidth(0.6)
        self.line(MARGIN_X, FOOTER_RULE_Y, PAGE_W - MARGIN_X, FOOTER_RULE_Y)
        self.setFillColor(MUTED)
        self.setFont(FONT, MATRIX_VALUE_PT)
        self.drawString(MARGIN_X, FOOTER_TEXT_Y, safe_text(t(
            "predictive_fleet_pdf.footer_left", date=model.generated_on, client=model.client_name, days=model.window_days)))
        self.drawRightString(PAGE_W - MARGIN_X, FOOTER_TEXT_Y,
                             safe_text(t("predictive_fleet_pdf.footer_right", page=page, total=total)))
        self.restoreState()


# ---------------------------------------------------------------------------
# Story
# ---------------------------------------------------------------------------


def _styles() -> Dict[str, ParagraphStyle]:
    return {
        "title": ParagraphStyle("pf_title", fontName=FONT_BOLD, fontSize=20, leading=24, textColor=BLUE),
        "subtitle": ParagraphStyle("pf_subtitle", fontName=FONT, fontSize=10, leading=13.5, textColor=MUTED),
        "heading": ParagraphStyle("pf_heading", fontName=FONT_BOLD, fontSize=13, leading=17, textColor=INK),
        "caption": ParagraphStyle("pf_caption", fontName=FONT, fontSize=MATRIX_VALUE_PT, leading=12, textColor=MUTED),
        "note": ParagraphStyle("pf_note", fontName=FONT_ITALIC, fontSize=MATRIX_VALUE_PT, leading=12, textColor=MUTED),
        "empty": ParagraphStyle("pf_empty", fontName=FONT, fontSize=11, leading=15, textColor=MUTED, alignment=TA_CENTER),
    }


def _p(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(safe_text(text)), style)


def _height(flowables: Sequence[Flowable]) -> float:
    return sum(f.wrap(CONTENT_W, 10_000)[1] for f in flowables)


def _chart_page(heading: str, caption: str, counts: Dict[str, int], painter: Optional[Callable],
                note: str, empty_text: str, title_block: Sequence[Flowable] = ()) -> List[Flowable]:
    s = _styles()
    top: List[Flowable] = [*title_block, _p(heading, s["heading"]), Spacer(1, 2), _p(caption, s["caption"]), Spacer(1, 7)]
    if painter is None:                      # nothing to draw (no axes configured / no curve): say so, same page
        return [*top, Spacer(1, 40), _p(empty_text, s["empty"])]
    top += [StatePills(counts), Spacer(1, 8)]
    bottom: List[Flowable] = [Spacer(1, 6), _p(note, s["note"])]
    room = FRAME_H - _height(top) - _height(bottom) - 6
    return [*top, _Painted(CONTENT_W, room, painter), *bottom]


def _story(model: PredictiveFleetPdf) -> List[Flowable]:
    s = _styles()
    story: List[Flowable] = []
    date = model.model_date

    # Page 1 - Corto Plazo
    short = model.scatter
    title_block = [_p(t("predictive_fleet_pdf.s1_title", component=model.component_title), s["title"]), Spacer(1, 3),
                   _p(t("predictive_fleet_pdf.s1_subtitle", component=model.component_title.lower(), date=date), s["subtitle"]),
                   Spacer(1, 12)]
    story += _chart_page(
        t("predictive_fleet_pdf.short_heading"),
        t("predictive_fleet_pdf.short_caption", x=short.x_label if short else "", y=(short.y_label if short else "").lower()),
        short.counts() if short else {}, (lambda c, w, h: paint_scatter(c, w, h, short)) if short else None,
        t("predictive_fleet_pdf.short_note"), t("predictive_fleet_pdf.short_empty"), title_block,
    )
    story.append(PageBreak())

    # Page 2 - Largo Plazo
    long = model.long
    story += _chart_page(
        t("predictive_fleet_pdf.long_heading"), t("predictive_fleet_pdf.long_caption"),
        long.counts() if long else {}, (lambda c, w, h: paint_long(c, w, h, long)) if long else None,
        t("predictive_fleet_pdf.long_note"), t("predictive_fleet_pdf.long_empty"),
    )
    story.append(PageBreak())

    # Page 3+ - the matrix
    widths = matrix_column_widths(len(model.modes))
    head, head_h = _head_paragraphs(model, widths)
    intro = [_p(t("predictive_fleet_pdf.matrix_title", component=model.component_title), s["title"]), Spacer(1, 3),
             _p(t("predictive_fleet_pdf.matrix_subtitle", date=date), s["subtitle"]), Spacer(1, 8), LevelLegend(), Spacer(1, 6)]
    first_room = FRAME_H - _height(intro) - 4
    first_cap = int((first_room - head_h) // ROW_H)
    later_cap = int((FRAME_H - 4 - head_h) // ROW_H)
    pages = paginate_matrix(sorted_groups(model.rows), first_cap, later_cap)
    story += intro
    for index, items in enumerate(pages):
        if index:
            story.append(PageBreak())
        story.append(_matrix_table(model, items, widths, head, head_h))
    if not pages:
        story.append(_p(t("predictive_fleet_pdf.matrix_empty"), s["empty"]))
    return story


def render_predictive_fleet_pdf(model: PredictiveFleetPdf, *, compress: bool = True) -> bytes:
    """The fleet report as PDF bytes. `compress=False` leaves the page streams readable (tests)."""
    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer, pagesize=landscape(A4), leftMargin=MARGIN_X, rightMargin=MARGIN_X,
        topMargin=PAGE_H - FRAME_TOP, bottomMargin=FRAME_BOTTOM,
        title=safe_text(f"{running_title(model)} {model.model_date}"), author="", pageCompression=1 if compress else 0,
    )
    frame = Frame(MARGIN_X, FRAME_BOTTOM, CONTENT_W, FRAME_H, leftPadding=0, rightPadding=0, topPadding=0,
                  bottomPadding=0, id="body")
    doc.addPageTemplates([PageTemplate(id="page", frames=[frame], onPage=lambda canv, _doc: draw_running_header(canv, model))])

    def make_canvas(*args, **kwargs):
        return _FleetCanvas(*args, model=model, **kwargs)

    doc.build(_story(model), canvasmaker=make_canvas)
    return buffer.getvalue()

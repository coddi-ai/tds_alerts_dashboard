"""PDF of the fleet summary (Monitoreo > Aceite > Resumen de Máquinas), A4 landscape.

This module only draws. Everything it prints arrives already resolved in a `FleetSummaryPdf`
(dashboard/callbacks/fleet_summary_pdf_callbacks.py builds it from the same `build_fleet_matrix_data` the
table on screen reads), so statuses, days and the machine status are never recomputed here. The only
arithmetic is counting what the matrix already shows: the cards and the two summary rows
all come from `compute_stats`, at the level of the individual components (also those grouped
under "Otros componentes"), so they cannot disagree with the cells.

Columns: Unidad | Estado máquina | the selected components... | Otros componentes (N), in every mode
(the same columns as the table on screen).

Display mode, by the number of component columns (Otros counts as one):
  * full (up to `FULL_MAX_COLUMNS`): symbol + "N d", dashed border + clock when stale, horizontal headers,
    fixed identification columns and equal component columns;
  * compact (more): symbol + "N d" ("999+" above 999), dashed border alone, headers rotated 90 degrees
    (three lines, 12 px; the header row grows up to `C_HEADER_MAX_H` before a name is cut with an ellipsis),
    64 / 80 / 45 px columns.

Page flow: header (with the shared logo slot) -> three summary cards -> "Estado por componente y máquina"
with its legend -> the matrix -> note -> the Otros componentes detail. Header and cards are page 1 only; later
pages open with a compact running header. The matrix flows across pages between rows (a row never splits),
repeats its header row, and its summary rows never sit alone at the top of a page (the last machine row
moves with them). Up to `BLOCK_MAX_COLUMNS` component columns the matrix is never split by columns; above
that it is cut into balanced column blocks, each on a new page, each repeating Unidad and Estado máquina,
Otros always in the last. Every page carries the footer.

Rules the drawing follows:
  * Status is never carried by color alone: ◆ Anormal, ▲ Alerta, ● Normal are drawn shapes next to the
    word or the days, and a stale sample (more days than the threshold) has a dashed border, whatever its
    status. The page stays legible in grayscale.
  * No text under 9 pt (12 px at 96 dpi).
  * Fonts and number / date formatting are the oil report PDF's (Helvetica; "1.234", ISO dates).
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple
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
    KeepTogether,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from dashboard.components.oil_fleet_matrix import GROUP_COVERAGE_PCT, group_summary
from dashboard.components.oil_report_pdf import (
    FONT,
    FONT_BOLD,
    GRID,
    HEAD_FILL,
    INK,
    MUTED,
    RULE,
    canvas_shape,
    fit_one_line,
    format_number,
    safe_text,
    wrap_lines,
)
from dashboard.components.pdf_common import NO_LOGOS, PdfLogos, build_header
from src.i18n import t

# ---------------------------------------------------------------------------
# Geometry and palette
# ---------------------------------------------------------------------------

PX = 0.75                               # 1 px = 0.75 pt
PAGE_W, PAGE_H = landscape(A4)
MARGIN_X = 40 * PX
MARGIN_TOP = 24.0
MARGIN_BOTTOM = 50.0
CONTENT_W = PAGE_W - 2 * MARGIN_X
RUNNING_HEADER_H = 34.0                 # the compact header of pages 2+

MIN_FONT = 9.0                          # 12 px: nothing in the PDF is smaller
BASE = 9.5

FULL_MAX_COLUMNS = 8                    # component columns (Otros included) that keep the full mode
BLOCK_MAX_COLUMNS = 18                  # component columns per column block

# full mode: fixed identification columns, equal component columns
UNIT_W, STATUS_W = 62.0, 76.0
FULL_MIN_COMPONENT_W = 80 * PX          # full mode: the unit column never takes a component column below this
MAX_COMPONENT_W = 130.0
ROW_H = 20.0
ATTENTION_ROW_H = 28.0
STALE_ROW_H = 20.0
HEADER_MIN_H = 36.0
# compact mode: 64 / 80 px, components and Otros at least 45 px
C_UNIT_W, C_STATUS_W = 64 * PX, 80 * PX
C_MIN_COMPONENT_W = 45 * PX
C_MAX_COMPONENT_W = 60.0
C_ROW_H = 17.0
C_ATTENTION_ROW_H = 30.0
C_STALE_ROW_H = 26.0
C_HEADER_H = 120 * PX                   # rotated headers: about 120 px
C_HEADER_MAX_H = 180 * PX               # a header grows up to this before a name is cut
C_HEADER_LINES = 3                      # lines of a rotated header (33.75 pt columns hold three 9 pt lines)
C_HEADER_STEP = 6.0
C_DAYS_CAP = 999
UNIT_LINE_H = 10.5                      # a unit id too long for one line takes more
UNIT_MAX_LINES = 4

STATUSES = ("Anormal", "Alerta", "Normal")
RED = colors.HexColor("#b91c1c")
AMBER_INK = colors.HexColor("#8a4b08")
GREEN = colors.HexColor("#15803d")
STRONG_RULE = colors.HexColor("#94a3b8")
HEAD_INK = colors.HexColor("#374151")
BAR_COLORS = {"Anormal": "#b91c1c", "Alerta": "#e0a02a", "Normal": "#2f9e5a"}
SHAPES = {"Anormal": "diamond", "Alerta": "triangle", "Normal": "circle"}

# status -> (tint, thin border, text/shape ink, dashed border when stale)
CELL_STYLE = {
    "Anormal": dict(fill="#fde4e1", border="#eeaba2", ink="#b91c1c", dash="#b91c1c"),
    "Alerta": dict(fill="#fdeec3", border="#e6c35c", ink="#8a4b08", dash="#9a6a10"),
    "Normal": dict(fill=None, border=None, ink="#5b6472", dash="#374151"),
}
# the machine's status pill
PILL_STYLE = {
    "Anormal": dict(fill="#b91c1c", border="#b91c1c", ink="#ffffff"),
    "Alerta": dict(fill="#fdeec3", border="#e0a52b", ink="#8a4b08"),
    "Normal": dict(fill="#e3f4e8", border="#8cc79e", ink="#15803d"),
}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FleetCell:
    status: str                          # Normal / Alerta / Anormal, as the dashboard stores it
    days: int                            # days since the last sample


@dataclass
class FleetUnit:
    unit: str
    status: str                          # the machine status, as the dashboard shows it
    # component key -> cell; missing/None = "—". Holds the individual components AND the grouped ones.
    cells: Dict[str, Optional[FleetCell]] = field(default_factory=dict)


@dataclass
class FleetSummaryPdf:
    fleet_title: str                     # machine_name(s): the title and the footer
    client: str
    site_text: str                       # "Todos los sitios" or the site
    data_date: str                       # ISO: the reference day of every "N d" and of "Datos al"
    generated_on: str                    # ISO
    components: List[Tuple[str, str]]    # (key, label) of the components with a column of their own, as on screen
    units: List[FleetUnit]               # in the order of the screen (its sort)
    stale_days: int = 90
    logos: PdfLogos = NO_LOGOS
    grouped: List[Tuple[str, str]] = field(default_factory=list)   # (key, label) of "Otros componentes"
    order_text: str = ""                 # how the rows are ordered, for the note under the table
    group_by_status: bool = True         # rows are ordered by machine status: a rule marks each change of status
    units_text: str = ""                 # "N de M" when specific units are chosen on screen, else "" (no header item)


# ---------------------------------------------------------------------------
# Counting what the matrix shows
# ---------------------------------------------------------------------------


def canonical(status) -> Optional[str]:
    name = str(status or "").strip().casefold()
    return next((s for s in STATUSES if s.casefold() == name), None)


def is_stale(cell: Optional[FleetCell], threshold: int) -> bool:
    """Stale = days since the last sample greater than the threshold, whatever the status."""
    return cell is not None and cell.days > threshold


@dataclass
class Tally:
    abnormal: int = 0
    alert: int = 0
    stale: int = 0

    @property
    def attention(self) -> int:
        return self.abnormal + self.alert

    def add(self, cell: FleetCell, threshold: int):
        status = canonical(cell.status)
        if status == "Anormal":
            self.abnormal += 1
        elif status == "Alerta":
            self.alert += 1
        if is_stale(cell, threshold):
            self.stale += 1


@dataclass
class FleetStats:
    machines: int = 0
    by_status: Dict[str, int] = field(default_factory=lambda: {s: 0 for s in STATUSES})
    evaluated: int = 0                   # cells with a component and a value: "componentes evaluados"
    attention_stale: int = 0             # flagged (Alerta/Anormal) and also stale
    stale_units: int = 0                 # machines with at least one stale component
    total: Tally = field(default_factory=Tally)
    others: Tally = field(default_factory=Tally)               # the grouped components together (the Otros column)
    per_component: Dict[str, Tally] = field(default_factory=dict)
    per_unit: Dict[str, Tally] = field(default_factory=dict)


def compute_stats(model: FleetSummaryPdf) -> FleetStats:
    """The figures of the cards and the summary rows, from the cells of
    every selected component: the individual columns and the grouped ones alike, never from the Otros cell."""
    stats = FleetStats(machines=len(model.units))
    grouped_keys = {key for key, _ in model.grouped}
    every = list(model.components) + list(model.grouped)
    stats.per_component = {key: Tally() for key, _ in every}
    for unit in model.units:
        status = canonical(unit.status)
        if status:
            stats.by_status[status] += 1
        tally = stats.per_unit.setdefault(unit.unit, Tally())
        for key, _label in every:
            cell = unit.cells.get(key)
            if cell is None:
                continue
            stats.evaluated += 1
            targets = [tally, stats.total, stats.per_component[key]] + ([stats.others] if key in grouped_keys else [])
            for target in targets:
                target.add(cell, model.stale_days)
            if canonical(cell.status) in ("Anormal", "Alerta") and is_stale(cell, model.stale_days):
                stats.attention_stale += 1
        if tally.stale:
            stats.stale_units += 1
    return stats


def others_cell(unit: FleetUnit, grouped: Sequence[Tuple[str, str]]) -> Optional[Tuple[str, int]]:
    """The unit's "Otros componentes" cell, `(worst status, components with data)`, with the platform's own
    rule (`oil_fleet_matrix.group_summary`), or None when the unit has no data in the group."""
    cells = {key: {"s": cell.status} for key, cell in unit.cells.items() if cell is not None}
    return group_summary(cells, [key for key, _ in grouped])


# ---------------------------------------------------------------------------
# Modes and column blocks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Column:
    kind: str                            # "component" | "others"
    key: Optional[str]
    label: str


def column_list(model: FleetSummaryPdf) -> List[Column]:
    """Component columns left to right: the individual ones, then "Otros componentes (N)" last."""
    columns = [Column("component", key, label) for key, label in model.components]
    if model.grouped:
        columns.append(Column("others", None, t("oil_fleet.grupo_otros", n=len(model.grouped))))
    return columns


def is_compact(columns: int) -> bool:
    return columns > FULL_MAX_COLUMNS


def block_sizes(count: int, limit: int = BLOCK_MAX_COLUMNS) -> List[int]:
    """How many component columns go in each column block: one block up to `limit` columns, otherwise the
    fewest blocks, as even as possible (20 -> 10 + 10, 19 -> 10 + 9, 37 -> 13 + 12 + 12)."""
    if count <= limit:
        return [count]
    blocks = math.ceil(count / limit)
    base, extra = divmod(count, blocks)
    return [base + (1 if i < extra else 0) for i in range(blocks)]


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------


def days_text(days: int) -> str:
    return t("fleet_pdf.days", n=format_number(days, 0))


def fleet_title(fleets) -> str:
    """The title: the one fleet, several separated by " · ", or "Todas las flotas" with no selection."""
    if isinstance(fleets, str):
        fleets = [fleets]
    names = [str(f).strip() for f in (fleets or []) if str(f or "").strip()]
    return " · ".join(names) if names else t("fleet_pdf.all_fleets")


def _style(name: str, **kwargs) -> ParagraphStyle:
    base = dict(fontName=FONT, fontSize=BASE, leading=12, textColor=INK, alignment=TA_LEFT)
    base.update(kwargs)
    return ParagraphStyle(name, **base)


STYLES = {
    "eyebrow": _style("fleet_eyebrow", fontSize=MIN_FONT, leading=11, fontName=FONT_BOLD, textColor=MUTED),
    "title": _style("fleet_title", fontSize=21, leading=24, fontName=FONT_BOLD),
    "subtitle": _style("fleet_subtitle", fontSize=BASE, leading=12, textColor=colors.HexColor("#374151")),
    "note": _style("fleet_note", fontSize=MIN_FONT, leading=12, textColor=MUTED),
    "head": _style("fleet_head", fontSize=MIN_FONT, leading=11, fontName=FONT_BOLD, textColor=HEAD_INK, alignment=TA_CENTER),
    "head_left": _style("fleet_head_left", fontSize=MIN_FONT, leading=11, fontName=FONT_BOLD, textColor=HEAD_INK, leftIndent=6),
    "unit": _style("fleet_unit", fontName=FONT_BOLD, leftIndent=6),
    "label": _style("fleet_label", fontSize=MIN_FONT, leading=11, fontName=FONT_BOLD, textColor=HEAD_INK, leftIndent=6),
    "dash": _style("fleet_dash", textColor=MUTED, alignment=TA_CENTER),
    "number": _style("fleet_number", fontName=FONT_BOLD, alignment=TA_CENTER),
    "section": _style("fleet_section", fontName=FONT_BOLD, fontSize=11.5, leading=14),
    "body": _style("fleet_body", fontSize=BASE, leading=13, textColor=colors.HexColor("#374151")),
    "cell_text": _style("fleet_cell_text", leftIndent=6),
    "unit_compact": _style("fleet_unit_compact", fontName=FONT_BOLD, fontSize=MIN_FONT, leftIndent=2),
}


def _p(text, style: str) -> Paragraph:
    return Paragraph(escape(safe_text(text)), STYLES[style])


# ---------------------------------------------------------------------------
# Inline runs: shapes and words laid out on one line (legend, cards, counts)
# ---------------------------------------------------------------------------

SHAPE_W = 8.0
COMPACT_SHAPE_W = 7.0
CLOCK_W = 8.4


def _run_width(run) -> float:
    kind = run[0]
    if kind == "text":
        return stringWidth(safe_text(run[1]), run[2], run[3])
    if kind == "gap":
        return run[1]
    if kind == "shape":
        return run[3] if len(run) > 3 else SHAPE_W
    if kind == "clock":
        return CLOCK_W
    if kind == "stale_box":
        return 24.0
    return 0.0


def runs_width(runs: Sequence[tuple]) -> float:
    return sum(_run_width(run) for run in runs)


def draw_clock(canv, cx: float, cy: float, ink, r: float = 3.9):
    """A clock face: circle plus two hands (stale marker)."""
    canv.saveState()
    canv.setStrokeColor(ink)
    canv.setLineWidth(0.9)
    canv.setDash()
    canv.circle(cx, cy, r, stroke=1, fill=0)
    canv.line(cx, cy, cx, cy + r * 0.62)
    canv.line(cx, cy, cx + r * 0.5, cy)
    canv.restoreState()


def draw_marker(canv, status: str, cx: float, cy: float, ink, small: bool = False):
    """A status shape sized to sit beside 9-10 pt text (the Normal dot is the smallest)."""
    shape = SHAPES.get(status, "circle")
    radius = 2.3 if status == "Normal" else 3.0
    if small:
        radius -= 0.3
    canvas_shape(canv, shape, cx, cy, radius, fill=ink, stroke=None)


def draw_runs(canv, x: float, cy: float, runs: Sequence[tuple]) -> float:
    """Draw `runs` left to right, vertically centred on `cy`; return the x where they end."""
    for run in runs:
        kind = run[0]
        width = _run_width(run)
        if kind == "text":
            _, text, font, size, ink = run
            canv.saveState()
            canv.setFont(font, size)
            canv.setFillColor(ink)
            canv.drawString(x, cy - size * 0.34, safe_text(text))
            canv.restoreState()
        elif kind == "shape":
            draw_marker(canv, run[1], x + width / 2, cy, run[2], small=len(run) > 3)
        elif kind == "clock":
            draw_clock(canv, x + CLOCK_W / 2, cy, run[1])
        elif kind == "stale_box":
            draw_chip_frame(canv, x, cy - 6.5, width, 13, "Normal", True)
            if run[1]:                                          # the full mode adds the clock, compact is the dashes alone
                draw_clock(canv, x + width / 2, cy, colors.HexColor(CELL_STYLE["Normal"]["dash"]), r=3.4)
        x += width
    return x


# ---------------------------------------------------------------------------
# A matrix cell
# ---------------------------------------------------------------------------


def draw_chip_frame(canv, x: float, y: float, w: float, h: float, status: str, stale: bool):
    """The cell's fill and border: tint + thin border when flagged, a dashed border when stale (any status)."""
    style = CELL_STYLE.get(status, CELL_STYLE["Normal"])
    canv.saveState()
    if style["fill"]:
        canv.setFillColor(colors.HexColor(style["fill"]))
        canv.roundRect(x, y, w, h, 3, stroke=0, fill=1)
    if stale:
        canv.setStrokeColor(colors.HexColor(style["dash"]))
        canv.setLineWidth(0.95)
        canv.setDash(2.4, 1.8)
        canv.roundRect(x, y, w, h, 3, stroke=1, fill=0)
    elif style["border"]:
        canv.setStrokeColor(colors.HexColor(style["border"]))
        canv.setLineWidth(0.6)
        canv.roundRect(x, y, w, h, 3, stroke=1, fill=0)
    canv.restoreState()


def days_cell_text(days: int, compact: bool) -> str:
    """"N d" in both modes. Compact cells are narrow, so above 999 they print "999+" alone (no room for the d)."""
    if compact and days > C_DAYS_CAP:
        return f"{C_DAYS_CAP}+"
    return days_text(days)


def cell_runs(cell: FleetCell, stale: bool, compact: bool = False) -> List[tuple]:
    status = canonical(cell.status) or "Normal"
    style = CELL_STYLE[status]
    ink = colors.HexColor(style["ink"])
    bold = status != "Normal" or stale
    text_ink = INK if (status == "Normal" and stale) else ink
    marker_ink = GREEN if status == "Normal" else ink
    size = MIN_FONT if compact else BASE
    shape = ("shape", status, marker_ink, COMPACT_SHAPE_W) if compact else ("shape", status, marker_ink)
    runs: List[tuple] = [shape, ("gap", 2.2 if compact else 3.2),
                         ("text", days_cell_text(cell.days, compact), FONT_BOLD if bold else FONT, size, text_ink)]
    if stale and not compact:
        runs += [("gap", 3.2), ("clock", colors.HexColor(style["dash"]))]
    return runs


class CellMark(Flowable):
    """One component cell: symbol + "N d" (+ clock), tinted by status, dashed when stale. Compact mode
    drops the clock: the dashed border alone says stale."""

    def __init__(self, cell: FleetCell, stale: bool, compact: bool = False):
        super().__init__()
        self.cell, self.stale, self.compact = cell, stale, compact

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, C_ROW_H if self.compact else ROW_H
        return self.width, self.height

    def draw(self):
        canv = self.canv
        status = canonical(self.cell.status) or "Normal"
        runs = cell_runs(self.cell, self.stale, self.compact)
        inset_x = 0.8 if self.compact else (4.0 if self.width >= 56 else 2.0)
        inset_y = 1.6 if self.compact else 2.6
        draw_chip_frame(canv, inset_x, inset_y, self.width - 2 * inset_x, self.height - 2 * inset_y, status, self.stale)
        draw_runs(canv, (self.width - runs_width(runs)) / 2, self.height / 2, runs)


class OthersMark(Flowable):
    """The "Otros componentes" cell: the symbol of the worst status of the group plus ×n (components with
    data). Tinted like a component cell and never marked stale."""

    def __init__(self, status: str, count: int, compact: bool = False):
        super().__init__()
        self.status, self.count, self.compact = canonical(status) or "Normal", count, compact

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, C_ROW_H if self.compact else ROW_H
        return self.width, self.height

    def draw(self):
        canv = self.canv
        style = CELL_STYLE[self.status]
        ink = colors.HexColor(style["ink"])
        marker_ink = GREEN if self.status == "Normal" else ink
        size = MIN_FONT if self.compact else BASE
        shape = ("shape", self.status, marker_ink, COMPACT_SHAPE_W) if self.compact else ("shape", self.status, marker_ink)
        runs = [shape, ("gap", 2.2 if self.compact else 3.2),
                ("text", f"×{format_number(self.count, 0)}", FONT_BOLD if self.status != "Normal" else FONT, size, ink)]
        inset_x = 0.8 if self.compact else 4.0
        inset_y = 1.6 if self.compact else 2.6
        draw_chip_frame(canv, inset_x, inset_y, self.width - 2 * inset_x, self.height - 2 * inset_y, self.status, False)
        draw_runs(canv, (self.width - runs_width(runs)) / 2, self.height / 2, runs)


class StatusPill(Flowable):
    """The machine's status as a pill: ◆ Anormal (solid red, white), ▲ Alerta (amber tint), ● Normal."""

    def __init__(self, status, compact: bool = False):
        super().__init__()
        self.status = canonical(status)
        self.raw = status
        self.compact = compact

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, C_ROW_H if self.compact else ROW_H
        return self.width, self.height

    def draw(self):
        canv = self.canv
        if self.status is None:
            canv.setFont(FONT, MIN_FONT)
            canv.setFillColor(MUTED)
            canv.drawCentredString(self.width / 2, self.height / 2 - 3, safe_text(self.raw or "—"))
            return
        style = PILL_STYLE[self.status]
        ink = colors.HexColor(style["ink"])
        label = status_label(self.status)
        runs = [("shape", self.status, ink), ("gap", 3.6), ("text", label, FONT_BOLD, MIN_FONT, ink)]
        content_w = runs_width(runs)
        pill_w = min(content_w + 14, self.width - 1)            # the padding gives way in a narrow column
        pad = max((pill_w - content_w) / 2, 0)
        height = 13.6 if self.compact else 15.5
        x = (self.width - pill_w) / 2
        y = (self.height - height) / 2
        canv.saveState()
        canv.setFillColor(colors.HexColor(style["fill"]))
        canv.setStrokeColor(colors.HexColor(style["border"]))
        canv.setLineWidth(0.9)
        canv.roundRect(x, y, pill_w, height, height / 2, stroke=1, fill=1)
        canv.restoreState()
        draw_runs(canv, x + pad, self.height / 2, runs)


def status_label(status: str) -> str:
    return t({"Normal": "status.normal", "Alerta": "status.alert", "Anormal": "status.abnormal"}[status])


class AttentionStack(Flowable):
    """◆ n stacked over ▲ n (only the parts above zero, centred as a block), or a muted "0"."""

    LINE_H = 12.0

    def __init__(self, abnormal: int, alert: int, height: float):
        super().__init__()
        self.abnormal, self.alert, self.row_h = abnormal, alert, height

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, self.row_h
        return self.width, self.height

    def lines(self) -> List[List[tuple]]:
        out: List[List[tuple]] = []
        if self.abnormal:
            out.append([("shape", "Anormal", RED), ("gap", 2.6), ("text", format_number(self.abnormal, 0), FONT_BOLD, MIN_FONT, RED)])
        if self.alert:
            out.append([("shape", "Alerta", AMBER_INK), ("gap", 2.6), ("text", format_number(self.alert, 0), FONT_BOLD, MIN_FONT, AMBER_INK)])
        return out or [[("text", "0", FONT, MIN_FONT, MUTED)]]

    def draw(self):
        lines = self.lines()
        top = self.height / 2 + self.LINE_H * (len(lines) - 1) / 2
        for index, runs in enumerate(lines):
            draw_runs(self.canv, (self.width - runs_width(runs)) / 2, top - index * self.LINE_H, runs)


class RotatedHeader(Flowable):
    """A column header written bottom to top, up to three lines of 12 px in a header as tall as the longest
    name needs (up to `C_HEADER_MAX_H`); only beyond that is a name cut with an ellipsis."""

    LEADING = 10.6

    def __init__(self, label: str, height: float = C_HEADER_H):
        super().__init__()
        self.header_h = height
        self.lines, self.truncated = rotated_lines(label, height)

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, self.header_h
        return self.width, self.height

    def draw(self):
        canv = self.canv
        total = len(self.lines) * self.LEADING
        left = (self.width - total) / 2
        canv.saveState()
        canv.setFont(FONT_BOLD, MIN_FONT)
        canv.setFillColor(HEAD_INK)
        for index, line in enumerate(self.lines):
            canv.saveState()
            canv.translate(left + self.LEADING * (index + 1) - 2.6, 3)
            canv.rotate(90)
            canv.drawString(0, 0, safe_text(line))
            canv.restoreState()
        canv.restoreState()


def rotated_lines(label: str, height: float = C_HEADER_H) -> Tuple[List[str], bool]:
    """`(lines, truncated)` of a compact column header of this height: three lines at most, the last cut with "…"."""
    lines = wrap_lines(label, height - 4, FONT_BOLD, MIN_FONT, C_HEADER_LINES)
    return lines, "…" in "".join(lines) and "…" not in label


def compact_header_height(block: List[Column]) -> float:
    """The header row height of a compact block: the base height, grown in steps while a name would be cut."""
    height = C_HEADER_H
    while height < C_HEADER_MAX_H and any(rotated_lines(column.label, height)[1] for column in block):
        height = min(height + C_HEADER_STEP, C_HEADER_MAX_H)
    return height


# ---------------------------------------------------------------------------
# Summary cards
# ---------------------------------------------------------------------------

CARD_H = 76.0
CARD_GAP = 12.0
CARD_PAD = 12.0
CARD_BORDER = colors.HexColor("#d6dce8")


def _count_runs(abnormal: int, alert: int, normal: Optional[int] = None) -> List[tuple]:
    runs: List[tuple] = [
        ("shape", "Anormal", RED), ("gap", 3.4), ("text", status_label("Anormal"), FONT, BASE, INK), ("gap", 3.6),
        ("text", format_number(abnormal, 0), FONT_BOLD, BASE, INK), ("gap", 12),
        ("shape", "Alerta", AMBER_INK), ("gap", 3.4), ("text", status_label("Alerta"), FONT, BASE, INK), ("gap", 3.6),
        ("text", format_number(alert, 0), FONT_BOLD, BASE, INK),
    ]
    if normal is not None:
        runs += [("gap", 12), ("shape", "Normal", GREEN), ("gap", 3.4), ("text", status_label("Normal"), FONT, BASE, INK),
                 ("gap", 3.6), ("text", format_number(normal, 0), FONT_BOLD, BASE, INK)]
    return runs


class SummaryCards(Flowable):
    """The three cards: Máquinas, Componentes que requieren atención, Muestras desactualizadas."""

    def __init__(self, stats: FleetStats, stale_days: int, width: float):
        super().__init__()
        self.stats, self.stale_days, self.avail = stats, stale_days, width

    def wrap(self, availWidth, availHeight):
        self.width, self.height = self.avail, CARD_H
        return self.width, self.height

    def _box(self, x: float, w: float):
        canv = self.canv
        canv.saveState()
        canv.setStrokeColor(CARD_BORDER)
        canv.setFillColor(colors.white)
        canv.setLineWidth(0.8)
        canv.roundRect(x, 0, w, CARD_H, 7, stroke=1, fill=1)
        canv.restoreState()

    def _label(self, x: float, y: float, text: str):
        self.canv.saveState()
        self.canv.setFont(FONT, BASE + 0.25)
        self.canv.setFillColor(MUTED)
        self.canv.drawString(x, y, safe_text(text))
        self.canv.restoreState()

    def _big(self, x: float, y: float, text: str) -> float:
        self.canv.saveState()
        self.canv.setFont(FONT_BOLD, 21)
        self.canv.setFillColor(INK)
        self.canv.drawString(x, y, safe_text(text))
        self.canv.restoreState()
        return x + stringWidth(safe_text(text), FONT_BOLD, 21)

    def draw(self):
        canv, stats = self.canv, self.stats
        usable = self.width - 2 * CARD_GAP
        widths = [usable * 0.335, usable * 0.365, usable * 0.30]
        xs = [0.0, widths[0] + CARD_GAP, widths[0] + widths[1] + 2 * CARD_GAP]

        # 1 - Máquinas: total, proportional bar, counts by status
        x, w = xs[0], widths[0]
        self._box(x, w)
        left = x + CARD_PAD
        self._label(left, CARD_H - 25, t("fleet_pdf.card_machines"))
        self._big(left + stringWidth(safe_text(t("fleet_pdf.card_machines")), FONT, BASE + 0.25) + 8, CARD_H - 29,
                  format_number(stats.machines, 0))
        bar_y, bar_h, bar_w = CARD_H - 46, 7.0, w - 2 * CARD_PAD
        self._bar(left, bar_y, bar_w, bar_h)
        draw_runs(canv, left, CARD_H - 60, _count_runs(stats.by_status["Anormal"], stats.by_status["Alerta"], stats.by_status["Normal"]))

        # 2 - Componentes que requieren atención
        x, w = xs[1], widths[1]
        self._box(x, w)
        left = x + CARD_PAD
        self._label(left, CARD_H - 19, t("fleet_pdf.card_attention"))
        end = self._big(left, CARD_H - 41, format_number(stats.total.attention, 0))
        canv.saveState()
        canv.setFont(FONT, BASE + 0.5)
        canv.setFillColor(MUTED)
        canv.drawString(end + 6, CARD_H - 40, safe_text(t("fleet_pdf.of_evaluated", n=format_number(stats.evaluated, 0))))
        canv.restoreState()
        draw_runs(canv, left, CARD_H - 54, _count_runs(stats.total.abnormal, stats.total.alert))
        draw_runs(canv, left, CARD_H - 67, [
            ("clock", MUTED), ("gap", 4),
            ("text", t("fleet_pdf.with_stale", n=format_number(stats.attention_stale, 0)), FONT, BASE, MUTED),
        ])

        # 3 - Muestras desactualizadas
        x, w = xs[2], widths[2]
        self._box(x, w)
        left = x + CARD_PAD
        self._label(left, CARD_H - 19, t("fleet_pdf.card_stale", days=format_number(self.stale_days, 0)))
        end = self._big(left, CARD_H - 41, format_number(stats.total.stale, 0))
        canv.saveState()
        canv.setFont(FONT, BASE + 0.5)
        canv.setFillColor(MUTED)
        canv.drawString(end + 6, CARD_H - 40, safe_text(t("fleet_pdf.components_word")))
        canv.restoreState()
        draw_runs(canv, left, CARD_H - 54, [
            ("text", t("fleet_pdf.in_machines", n=format_number(stats.stale_units, 0), m=format_number(stats.machines, 0)),
             FONT, BASE, INK),
        ])

    def _bar(self, x: float, y: float, w: float, h: float):
        """Proportional bar of the machines by status (Anormal, Alerta, Normal), small gaps between segments."""
        canv = self.canv
        total = sum(self.stats.by_status.values())
        canv.saveState()
        if total <= 0:
            canv.setFillColor(GRID)
            canv.roundRect(x, y, w, h, h / 2, stroke=0, fill=1)
            canv.restoreState()
            return
        present = [(s, self.stats.by_status[s]) for s in STATUSES if self.stats.by_status[s]]
        gap = 1.6 if len(present) > 1 else 0
        usable = w - gap * (len(present) - 1)
        cursor = x
        for index, (status, count) in enumerate(present):
            seg = usable * count / total
            canv.setFillColor(colors.HexColor(BAR_COLORS[status]))
            # round only the outer ends of the bar
            if len(present) == 1:
                canv.roundRect(cursor, y, seg, h, h / 2, stroke=0, fill=1)
            else:
                canv.roundRect(cursor, y, seg, h, 1.2, stroke=0, fill=1)
            cursor += seg + gap
        canv.restoreState()


# ---------------------------------------------------------------------------
# Section caption: title + legend
# ---------------------------------------------------------------------------


class TableCaption(Flowable):
    """"Estado por componente y máquina" on the left, the legend of the matrix flowing on its right (it
    follows the mode: the stale symbol is a dashed box with a clock in full mode, the dashed box alone in
    compact mode; the Otros item exists only when the matrix has the column)."""

    TITLE_W = 182.0
    LINE_H = 13.0
    ITEM_GAP = 11.0

    def __init__(self, stale_days: int, width: float, *, compact: bool = False, has_others: bool = False):
        super().__init__()
        self.stale_days, self.avail, self.compact, self.has_others = stale_days, width, compact, has_others

    def items(self) -> List[List[tuple]]:
        muted = lambda text: ("text", text, FONT, MIN_FONT, MUTED)   # noqa: E731
        items = [
            [("shape", "Anormal", RED), ("gap", 3.4), muted(status_label("Anormal"))],
            [("shape", "Alerta", AMBER_INK), ("gap", 3.4), muted(status_label("Alerta"))],
            [("shape", "Normal", GREEN), ("gap", 3.4), muted(status_label("Normal"))],
            [muted(t("fleet_pdf.legend_figure"))],
            [("stale_box", not self.compact), ("gap", 4.5), muted(t("fleet_pdf.legend_stale", days=format_number(self.stale_days, 0)))],
            [muted("—"), ("gap", 4), muted(t("fleet_pdf.legend_no_component"))],
        ]
        if self.has_others:
            items.append([("text", "×n", FONT_BOLD, MIN_FONT, MUTED), ("gap", 4), muted(t("fleet_pdf.legend_others"))])
        return items

    def _lines(self) -> List[List[tuple]]:
        room = self.avail - self.TITLE_W - 12
        lines: List[List[tuple]] = []
        current: List[tuple] = []
        for item in self.items():
            width = runs_width(item)
            if current and runs_width(current) + self.ITEM_GAP + width > room:
                lines.append(current)
                current = []
            if current:
                current = current + [("gap", self.ITEM_GAP)]
            current = current + item
        if current:
            lines.append(current)
        return lines

    def wrap(self, availWidth, availHeight):
        self.width = self.avail
        self.height = max(2 * self.LINE_H, len(self._lines()) * self.LINE_H) + 4
        return self.width, self.height

    def draw(self):
        canv = self.canv
        canv.saveState()
        canv.setFont(FONT_BOLD, 10.5)
        canv.setFillColor(INK)
        for index, line in enumerate(wrap_lines(t("fleet_pdf.section"), self.TITLE_W, FONT_BOLD, 10.5, 2)):
            canv.drawString(0, self.height - 11 - index * self.LINE_H, safe_text(line))
        canv.restoreState()
        for index, runs in enumerate(self._lines()):
            draw_runs(canv, self.TITLE_W + 12, self.height - 8 - index * self.LINE_H, runs)


# ---------------------------------------------------------------------------
# The matrix
# ---------------------------------------------------------------------------


class SummaryLabel(Paragraph):
    """The label of a summary row. A class of its own so the table can tell these rows from the machines."""


class NoteLabel(SummaryLabel):
    """The note under the table, laid out as the table's last row: it moves with the summary rows."""


def _cut_chars(text: str, room: float, font: str, size: float) -> str:
    """`text` cut inside its words (an id has none to cut at) so that it plus an ellipsis fits `room`."""
    if stringWidth(text, font, size) <= room:
        return text
    for end in range(len(text), 0, -1):
        candidate = text[:end].rstrip() + "…"
        if stringWidth(candidate, font, size) <= room:
            return candidate
    return "…"


def fit_lines(text: str, room: float, font: str, size: float, max_lines: int = 2) -> List[str]:
    """`text` on one line or wrapped on up to `max_lines`; a word wider than the room is cut with an ellipsis."""
    text = safe_text(text)
    if any(stringWidth(word, font, size) > room for word in text.split(" ")):
        return [_cut_chars(text, room, font, size)]
    return wrap_lines(text, room, font, size, max_lines)


def _wrapped_cell(text: str, room: float, style: str, font: str, size: float, max_lines: int = 2) -> Tuple[Paragraph, int]:
    lines = fit_lines(text, room, font, size, max_lines)
    return Paragraph("<br/>".join(escape(line) for line in lines), STYLES[style]), len(lines)


def _unit_width(model: FleetSummaryPdf, count: int, compact: bool) -> float:
    """The width of the Unidad column: its base width, widened to the longest unit id as far as the other
    columns allow (the components keep their minimum width: 45 px compact, 80 px full)."""
    style = "unit_compact" if compact else "unit"
    size, indent = STYLES[style].fontSize, STYLES[style].leftIndent
    needed = max((stringWidth(safe_text(u.unit), FONT_BOLD, size) for u in model.units), default=0.0) + indent + 3
    if compact:
        base, others, minimum = C_UNIT_W, C_STATUS_W, C_MIN_COMPONENT_W
    else:
        base, others, minimum = UNIT_W, STATUS_W, FULL_MIN_COMPONENT_W
    return max(base, min(needed, CONTENT_W - others - count * minimum))


def _unit_cell(unit: str, compact: bool, width: float) -> Tuple[Paragraph, int]:
    """The unit id: on one line when the column is wide enough, else wrapped (up to `UNIT_MAX_LINES` lines, so two
    ids that differ at their end stay distinguishable; only beyond that is it cut with an ellipsis)."""
    style = "unit_compact" if compact else "unit"
    room = width - STYLES[style].leftIndent - 1.0
    return _wrapped_cell(unit, room, style, FONT_BOLD, STYLES[style].fontSize, UNIT_MAX_LINES)


def _number(value: int, ink, bold: bool) -> Paragraph:
    style = ParagraphStyle("fleet_num", parent=STYLES["number"], textColor=ink, fontName=FONT_BOLD if bold else FONT)
    return Paragraph(format_number(value, 0), style)


class MatrixTable(Table):
    """The matrix. When a page break would leave nothing but the summary rows on the next page, the last
    machine row moves there with them (and the rest starts a new page): they never sit alone at the top of a
    page."""

    @staticmethod
    def _is_summary(table, row: int) -> bool:
        return isinstance(table._cellvalues[row][0], SummaryLabel)

    def split(self, availWidth, availHeight):
        parts = super().split(availWidth, availHeight)
        if len(parts) != 2:
            return parts
        first, rest = parts
        rest_machines = [r for r in range(1, len(rest._cellvalues)) if not self._is_summary(rest, r)]
        has_summary_rest = any(self._is_summary(rest, r) for r in range(len(rest._cellvalues)))
        if rest_machines or not has_summary_rest:
            return parts
        # take back the summary rows already placed and one machine row
        used = sum(first._rowHeights)
        rows = list(range(len(first._cellvalues)))
        give_back = 0.0
        while rows and self._is_summary(first, rows[-1]):
            give_back += first._rowHeights[rows.pop()]
        if len(rows) <= 1:                                   # only the header row would stay: nothing to gain
            return parts
        give_back += first._rowHeights[rows.pop()]
        retry = super().split(availWidth, used - give_back + 0.01)
        if len(retry) != 2:
            return parts
        # the rest must open the next page: left to the frame, it would be tried on this page's leftover space
        # and split again, stranding the summary rows
        return [retry[0], PageBreak(), retry[1]]


def _matrix_table(model: FleetSummaryPdf, stats: FleetStats, block: List[Column], *, compact: bool,
                  notes: Sequence[str] = ()) -> Table:
    unit_w = _unit_width(model, len(block), compact)
    if compact:
        fixed = [unit_w, C_STATUS_W]
        comp_w = min((CONTENT_W - sum(fixed)) / len(block), C_MAX_COMPONENT_W)
        row_h, att_h, stale_h = C_ROW_H, C_ATTENTION_ROW_H, C_STALE_ROW_H
    else:
        fixed = [unit_w, STATUS_W]
        comp_w = min((CONTENT_W - sum(fixed)) / len(block), MAX_COMPONENT_W)
        row_h, att_h, stale_h = ROW_H, ATTENTION_ROW_H, STALE_ROW_H
    col_widths = fixed + [comp_w] * len(block)

    head: list = [_p(t("fleet_pdf.col_unit"), "head_left"), _p(t("fleet_pdf.col_status"), "head")]
    if compact:
        head_h = compact_header_height(block)
        head += [RotatedHeader(column.label, head_h) for column in block]
    else:
        head += [_p(column.label, "head") for column in block]
        head_h = max(HEADER_MIN_H, max(cell.wrap(w - 6, 1000)[1] for cell, w in zip(head, col_widths)) + 10)

    rows: list = [head]
    heights = [head_h]
    boundaries: List[int] = []                                  # rows where the machine status changes
    previous = None
    for unit in model.units:
        if model.group_by_status and previous is not None and canonical(unit.status) != previous:
            boundaries.append(len(rows))
        previous = canonical(unit.status)
        unit_cell, unit_lines = _unit_cell(unit.unit, compact, col_widths[0])
        row: list = [unit_cell, StatusPill(unit.status, compact)]
        for column in block:
            if column.kind == "others":
                summary = others_cell(unit, model.grouped)
                row.append(OthersMark(summary[0], summary[1], compact) if summary else _p("—", "dash"))
            else:
                cell = unit.cells.get(column.key)
                row.append(CellMark(cell, is_stale(cell, model.stale_days), compact) if cell else _p("—", "dash"))
        rows.append(row)
        heights.append(max(row_h, UNIT_LINE_H * unit_lines + 7) if unit_lines > 1 else row_h)

    # summary rows, after the last machine
    first_summary = len(rows)
    attention_row: list = [SummaryLabel(escape(safe_text(t("fleet_pdf.row_attention"))), STYLES["label"]), ""]
    stale_row: list = [SummaryLabel(escape(safe_text(t("fleet_pdf.row_stale"))), STYLES["label"]), ""]
    for column in block:
        tally = stats.others if column.kind == "others" else stats.per_component[column.key]
        attention_row.append(AttentionStack(tally.abnormal, tally.alert, att_h))
        stale_row.append(_number(tally.stale, INK if tally.stale else MUTED, bool(tally.stale)))
    rows += [attention_row, stale_row]
    heights += [att_h, stale_h]
    last_summary = len(rows) - 1
    if notes:                                                   # the note(s) close the table, outside its rules
        label = NoteLabel("<br/>".join(notes), STYLES["note"])
        rows.append([label] + [""] * (len(col_widths) - 1))
        heights.append(label.wrap(CONTENT_W, 1000)[1] + 8.0)

    table = MatrixTable(rows, colWidths=col_widths, rowHeights=heights, repeatRows=1, hAlign="LEFT")
    style = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("BACKGROUND", (0, 0), (-1, 0), HEAD_FILL),
        ("LINEABOVE", (0, 0), (-1, 0), 0.9, STRONG_RULE),
        ("LINEBELOW", (0, 0), (-1, 0), 0.9, STRONG_RULE),
        ("LINEBELOW", (0, 1), (-1, first_summary - 1), 0.5, GRID),
        ("BACKGROUND", (0, first_summary), (-1, last_summary), HEAD_FILL),
        ("LINEABOVE", (0, first_summary), (-1, first_summary), 0.9, STRONG_RULE),
        ("LINEBELOW", (0, last_summary), (-1, last_summary), 0.9, STRONG_RULE),
        ("SPAN", (0, first_summary), (1, first_summary)),
        ("SPAN", (0, first_summary + 1), (1, first_summary + 1)),
    ]
    if notes:
        style += [("SPAN", (0, last_summary + 1), (-1, last_summary + 1)), ("VALIGN", (0, last_summary + 1), (-1, last_summary + 1), "TOP"),
                  ("TOPPADDING", (0, last_summary + 1), (-1, last_summary + 1), 6)]
    if compact:
        style += [("VALIGN", (0, 0), (-1, 0), "BOTTOM"), ("BOTTOMPADDING", (0, 0), (1, 0), 5)]
    style += [("LINEABOVE", (0, row), (-1, row), 0.9, STRONG_RULE) for row in boundaries]
    for index, column in enumerate(block):                      # Otros: set apart from the components by a rule
        if column.kind == "others":
            style.append(("LINEBEFORE", (len(fixed) + index, 0), (len(fixed) + index, -1), 0.9, STRONG_RULE))
    table.setStyle(TableStyle(style))
    return table


def _truncated_names(block: List[Column]) -> List[str]:
    """The full names of a compact block's columns, when any of their headers had to be cut even at the tallest header."""
    height = compact_header_height(block)
    if not any(rotated_lines(column.label, height)[1] for column in block):
        return []
    return [column.label for column in block]


# ---------------------------------------------------------------------------
# "Otros componentes": the grouped components that need attention
# ---------------------------------------------------------------------------

DETAIL_ROW_H = 18.0
DETAIL_HEAD_H = 20.0
DETAIL_COLS = [62.0, 124.0, 80.0, 112.0]                         # Unidad | Componente | Estado | Días desde la muestra
DETAIL_UNIT_MAX_W, DETAIL_COMPONENT_MAX_W = 130.0, 190.0
DETAIL_GAP = 28.0
SIDE_BY_SIDE_MAX_H = 360.0


class StatusText(Flowable):
    """◆ Anormal / ▲ Alerta / ● Normal, shape plus word, in the status ink."""

    def __init__(self, status: str):
        super().__init__()
        self.status = canonical(status) or "Normal"

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, DETAIL_ROW_H
        return self.width, self.height

    def draw(self):
        ink = colors.HexColor(CELL_STYLE[self.status]["ink"])
        marker = GREEN if self.status == "Normal" else ink
        runs = [("shape", self.status, marker), ("gap", 4), ("text", status_label(self.status), FONT_BOLD, BASE, ink)]
        draw_runs(self.canv, 6, self.height / 2, runs)


class DaysChip(Flowable):
    """"N d", in a dashed box when the sample is stale."""

    def __init__(self, days: int, stale: bool):
        super().__init__()
        self.days, self.stale = days, stale

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, DETAIL_ROW_H
        return self.width, self.height

    def draw(self):
        canv = self.canv
        text = days_text(self.days)
        font = FONT_BOLD if self.stale else FONT
        text_w = stringWidth(safe_text(text), font, BASE)
        x = 6.0
        if self.stale:
            draw_chip_frame(canv, x - 4, 2.6, text_w + 8, self.height - 5.2, "Normal", True)
        canv.saveState()
        canv.setFont(font, BASE)
        canv.setFillColor(INK)
        canv.drawString(x, self.height / 2 - BASE * 0.34, safe_text(text))
        canv.restoreState()


def others_detail(model: FleetSummaryPdf) -> List[Tuple[str, str, FleetCell]]:
    """`(unit, component label, cell)` of every grouped component with data for the printed units, whatever its
    status (Normal included, so the rows add up to the ×n of the Otros column), in the matrix's row order and,
    within a unit, the group's own order."""
    out = []
    for unit in model.units:
        for key, label in model.grouped:
            cell = unit.cells.get(key)
            if cell is not None:
                out.append((unit.unit, label, cell))
    return out


def _others_section(model: FleetSummaryPdf) -> list:
    """The detail of "Otros componentes" (collapsed on screen): what the group is, and every one of its components
    with data for the printed units. Empty when the matrix has no such column (no grouped components, or the
    group is expanded and each of them has a column of its own)."""
    if not model.grouped:
        return []
    flagged = others_detail(model)
    names = " · ".join(label for _key, label in model.grouped)
    rule = t("oil_fleet.grupo_subtitulo", pct=GROUP_COVERAGE_PCT)
    unit_w = min(max(DETAIL_COLS[0], max((stringWidth(safe_text(u), FONT_BOLD, BASE) for u, _l, _c in flagged), default=0) + 12),
                 DETAIL_UNIT_MAX_W)
    comp_w = min(max(DETAIL_COLS[1], max((stringWidth(safe_text(label), FONT, BASE) for _u, label, _c in flagged), default=0) + 14),
                 DETAIL_COMPONENT_MAX_W)
    widths = [unit_w, comp_w, DETAIL_COLS[2], DETAIL_COLS[3]]
    table_w = sum(widths)

    def left_block(width: float) -> list:
        return [
            _p(t("oil_fleet.grupo_otros", n=len(model.grouped)), "section"),
            Spacer(1, 5),
            Paragraph(escape(safe_text(t("fleet_pdf.others_intro", rule=rule, names=names))), STYLES["body"]),
            Spacer(1, 5),
            Paragraph(escape(safe_text(t("fleet_pdf.others_read"))), STYLES["note"]),
        ]

    if not flagged:
        right: Flowable = Paragraph(escape(safe_text(t("fleet_pdf.others_none"))), STYLES["body"])
        right_h = 30.0
    else:
        head = [_p(t("fleet_pdf.col_unit"), "head_left"), _p(t("fleet_pdf.others_component"), "head_left"),
                _p(t("fleet_pdf.others_status"), "head_left"), _p(t("fleet_pdf.others_days"), "head_left")]
        data = [head]
        heights = [DETAIL_HEAD_H]
        for unit, label, cell in flagged:
            unit_cell, unit_lines = _wrapped_cell(unit, unit_w - STYLES["unit"].leftIndent - 1, "unit", FONT_BOLD, BASE)
            label_cell, label_lines = _wrapped_cell(label, comp_w - STYLES["cell_text"].leftIndent - 1, "cell_text", FONT, BASE)
            data.append([unit_cell, label_cell, StatusText(cell.status), DaysChip(cell.days, is_stale(cell, model.stale_days))])
            lines = max(unit_lines, label_lines)
            heights.append(max(DETAIL_ROW_H, UNIT_LINE_H * lines + 7) if lines > 1 else DETAIL_ROW_H)
        right = Table(data, colWidths=widths, rowHeights=heights, repeatRows=1, hAlign="LEFT")
        right.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("BACKGROUND", (0, 0), (-1, 0), HEAD_FILL),
            ("LINEABOVE", (0, 0), (-1, 0), 0.9, STRONG_RULE), ("LINEBELOW", (0, 0), (-1, 0), 0.9, STRONG_RULE),
            ("LINEBELOW", (0, 1), (-1, -1), 0.5, GRID), ("LINEBELOW", (0, -1), (-1, -1), 0.9, STRONG_RULE),
        ]))
        right_h = sum(heights)

    section: list = [Spacer(1, 12), _Rule(CONTENT_W), Spacer(1, 10)]
    if right_h <= SIDE_BY_SIDE_MAX_H:
        left_w = CONTENT_W - table_w - DETAIL_GAP
        outer = Table([[left_block(left_w), right]], colWidths=[left_w, table_w + DETAIL_GAP], hAlign="LEFT")
        outer.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (0, 0), (0, 0), 0),
            ("LEFTPADDING", (1, 0), (1, 0), DETAIL_GAP), ("RIGHTPADDING", (1, 0), (1, 0), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
        return [KeepTogether(section + [outer])]
    # a long list: the text first, then the table across as many pages as it needs
    return section + left_block(CONTENT_W) + [Spacer(1, 8), right]


# ---------------------------------------------------------------------------
# Page furniture and assembly
# ---------------------------------------------------------------------------


class _FleetCanvas(pdfcanvas.Canvas):
    """Canvas that draws the footer of every page once the page count is known ("Página X de Y")."""

    def __init__(self, *args, model=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.model = model
        self._saved_pages = []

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
        y = 31.0
        right_text = safe_text(t("fleet_pdf.footer_right", date=model.generated_on, page=page, total=total))
        left_text = safe_text(t("fleet_pdf.footer_left", fleet=model.fleet_title, date=model.data_date))
        right_w = stringWidth(right_text, FONT, MIN_FONT)
        left_room = CONTENT_W - right_w - 16
        if stringWidth(left_text, FONT, MIN_FONT) > left_room:
            fixed = safe_text(t("fleet_pdf.footer_left", fleet="", date=model.data_date))
            left_text = safe_text(t("fleet_pdf.footer_left", fleet=fit_one_line(
                model.fleet_title, max(left_room - stringWidth(fixed, FONT, MIN_FONT), 30), FONT, MIN_FONT),
                date=model.data_date))
        self.saveState()
        self.setStrokeColor(RULE)
        self.setLineWidth(0.6)
        self.line(MARGIN_X, y + 15, PAGE_W - MARGIN_X, y + 15)
        self.setFillColor(MUTED)
        self.setFont(FONT, MIN_FONT)
        self.drawString(MARGIN_X, y, left_text)
        self.drawRightString(PAGE_W - MARGIN_X, y, right_text)
        self.restoreState()


class _Rule(Flowable):
    def __init__(self, width: float, ink=RULE, thickness: float = 0.8):
        super().__init__()
        self.avail, self.ink, self.thickness = width, ink, thickness

    def wrap(self, availWidth, availHeight):
        self.width, self.height = self.avail, self.thickness
        return self.width, self.height

    def draw(self):
        self.canv.saveState()
        self.canv.setStrokeColor(self.ink)
        self.canv.setLineWidth(self.thickness)
        self.canv.line(0, 0, self.width, 0)
        self.canv.restoreState()


def draw_running_header(canv, model: FleetSummaryPdf):
    """The compact header of pages 2+: the label and the fleet name on the left, "{Cliente} · Datos al {date}"
    on the right, a rule below."""
    top = PAGE_H - MARGIN_TOP
    right = safe_text(t("fleet_pdf.running_right", client=model.client, date=model.data_date))
    right_w = stringWidth(right, FONT, MIN_FONT)
    label = safe_text(t("fleet_pdf.eyebrow").upper())
    label_w = stringWidth(label, FONT_BOLD, MIN_FONT)
    title = fit_one_line(model.fleet_title, CONTENT_W - right_w - label_w - 40, FONT_BOLD, 14)
    canv.saveState()
    canv.setFont(FONT_BOLD, MIN_FONT)
    canv.setFillColor(MUTED)
    canv.drawString(MARGIN_X, top - 16, label)
    canv.setFont(FONT_BOLD, 14)
    canv.setFillColor(INK)
    canv.drawString(MARGIN_X + label_w + 10, top - 17, safe_text(title))
    canv.setFont(FONT, MIN_FONT)
    canv.setFillColor(MUTED)
    canv.drawRightString(PAGE_W - MARGIN_X, top - 16, right)
    canv.setStrokeColor(RULE)
    canv.setLineWidth(0.8)
    canv.line(MARGIN_X, top - 25, PAGE_W - MARGIN_X, top - 25)
    canv.restoreState()


def _subtitle(model: FleetSummaryPdf) -> Paragraph:
    def part(label_key: str, value: str) -> str:
        return f"<font name='{FONT_BOLD}' color='#111827'>{escape(safe_text(t(label_key)))}</font> {escape(safe_text(value))}"

    parts = [
        part("fleet_pdf.client", model.client),
        part("fleet_pdf.site", model.site_text),
    ]
    if model.units_text:                                        # only when units were picked: no filter, no item
        parts.append(part("fleet_pdf.units", model.units_text))
    parts.append(part("fleet_pdf.data_at", model.data_date))
    return Paragraph(" · ".join(parts), STYLES["subtitle"])


def _note(model: FleetSummaryPdf) -> str:
    """The note under the table (escaped markup): days, the threshold, what "Atención" counts, the row order."""
    others = t("fleet_pdf.note_others") if model.grouped else ""
    order = model.order_text or t("fleet_pdf.order_default")
    return escape(safe_text(t("fleet_pdf.note", days=format_number(model.stale_days, 0), others=others, order=order)))


def _full_names(block: List[Column]) -> Optional[str]:
    """The full names of a compact block's columns (escaped markup) when a header had to be cut, else None."""
    names = _truncated_names(block)
    return escape(safe_text(t("fleet_pdf.full_names", names=" · ".join(names)))) if names else None


def _story(model: FleetSummaryPdf, stats: FleetStats) -> list:
    columns = column_list(model)
    compact = is_compact(len(columns))
    story: list = [
        NextPageTemplate("later"),
        build_header(_p(t("fleet_pdf.eyebrow").upper(), "eyebrow"), _p(model.fleet_title, "title"), _subtitle(model),
                     model.logos, CONTENT_W, gap_eyebrow=2, gap_title=3),
        Spacer(1, 7),
        _Rule(CONTENT_W),
        Spacer(1, 10),
        SummaryCards(stats, model.stale_days, CONTENT_W),
        Spacer(1, 10),
        TableCaption(model.stale_days, CONTENT_W, compact=compact, has_others=bool(model.grouped)),
        Spacer(1, 3),
    ]
    start = 0
    sizes = block_sizes(len(columns))
    for index, size in enumerate(sizes):
        block = columns[start:start + size]
        start += size
        if index:
            story.append(PageBreak())                           # every further block opens a page
        names = _full_names(block) if compact else None
        if index == len(sizes) - 1:                             # the note closes the last table, inside it
            story.append(_matrix_table(model, stats, block, compact=compact, notes=[n for n in (names, _note(model)) if n]))
        else:
            story.append(_matrix_table(model, stats, block, compact=compact))
            if names:
                story += [Spacer(1, 5), Paragraph(names, STYLES["note"])]
    story += _others_section(model)
    return story


def render_fleet_summary_pdf(model: FleetSummaryPdf, *, compress: bool = True) -> bytes:
    """The fleet summary as PDF bytes. `compress=False` leaves the page streams readable (tests)."""
    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer, pagesize=landscape(A4), leftMargin=MARGIN_X, rightMargin=MARGIN_X,
        topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
        title=safe_text(f"{t('fleet_pdf.eyebrow')} {model.fleet_title} {model.data_date}"),
        author="", pageCompression=1 if compress else 0,
    )
    first = Frame(MARGIN_X, MARGIN_BOTTOM, CONTENT_W, PAGE_H - MARGIN_TOP - MARGIN_BOTTOM,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="first")
    later = Frame(MARGIN_X, MARGIN_BOTTOM, CONTENT_W, PAGE_H - MARGIN_TOP - MARGIN_BOTTOM - RUNNING_HEADER_H,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="later")
    doc.addPageTemplates([
        PageTemplate(id="first", frames=[first]),
        PageTemplate(id="later", frames=[later], onPage=lambda canv, _doc: draw_running_header(canv, model)),
    ])

    def make_canvas(*args, **kwargs):
        return _FleetCanvas(*args, model=model, **kwargs)

    doc.build(_story(model, compute_stats(model)), canvasmaker=make_canvas)
    return buffer.getvalue()

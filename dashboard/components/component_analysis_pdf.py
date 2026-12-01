"""PDF of Monitoreo > Aceite > Análisis por Componente, A4 landscape.

This module only draws. Everything it prints arrives already resolved in a `ComponentAnalysisPdf`
(dashboard/callbacks/component_analysis_pdf_callbacks.py builds it with the SAME functions the tab renders
from: `build_source`, `ca.estado_counts`, `ca.age_buckets`, `ca.anomaly_counts`, `ca.essay_counts`,
`ca.shown_rows`, `ca.matrix_rows` and `ca.sort_matrix`), so counts, order, rankings and states are never
recomputed here.

Page flow: header (shared `build_header` with the logos; tags "VISTA PREVIA" and the criticality) -> five
summary cards -> "Antigüedad de la última muestra" -> the two ranking cards (about 40 % / 60 %) -> "Qué explica
el estado de cada <componente>" table. Page 1 holds everything but the table when it fits; the table starts on
the next page when its title, header row and two rows do not fit. Cards are single flowables, they never split;
the table repeats its header on every page and a row never splits. Pages 2+ open with the running header.

Test columns (one per essay, in the order of the screen):
  * up to `FULL_MAX_TESTS`: "Cond." / "Marg." chips;
  * more: the chips shrink to "C" / "M" (with a legend), headers are rotated (two lines at 12 px) and each
    column is at least 30 px wide;
  * more than `BLOCK_MAX_TESTS`: blocks of at most that many test columns, each on its own page, each repeating
    Unidad and Estado; the other columns appear in the first block only.

Rules the drawing follows:
  * condition is carried by the tokens of `component_palette` (the same as the screen) AND by a shape / word:
    ◆ Anormal, ▲ Alerta, ● Normal; "Cond." / "Marg."; stale is a dashed border + clock + hatch. The page is
    legible in grayscale;
  * nothing under 9 pt (12 px); numbers "1.234" / "2,8", ISO dates, percentages "57 %".
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import CondPageBreak, Flowable, PageBreak, Paragraph, Spacer, Table, TableStyle

from dashboard.components import component_palette as palette
from dashboard.components.oil_report_pdf import (
    FONT,
    FONT_BOLD,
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
from dashboard.components.pdf_page import (
    BASE,
    BODY_INK,
    CARD_BORDER,
    CONTENT_W,
    HEAD_INK,
    LATER_FRAME_H,
    MIN_FONT,
    PageFurniture,
    Rule,
    STYLES,
    Tag,
    TRACK,
    draw_arrow,
    draw_line,
    line_width,
    p,
    render_landscape_pdf,
    subtitle_flowable,
)
from src.i18n import t

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

FULL_MAX_TESTS = 8                      # up to this many test columns: full "Cond." / "Marg." chips
BLOCK_MAX_TESTS = 18                    # more: blocks of at most this many test columns
MIN_SEGMENT_PX = 6                      # the smallest visible segment of the age bar
INSIDE_TEXT_PX = 40                     # a segment this wide (about) holds its count and percentage
MIN_TEST_COL_PX = 30                    # compact mode: each test column at least this wide
PX = 0.75
MIN_SEGMENT_W = MIN_SEGMENT_PX * PX
INSIDE_TEXT_W = INSIDE_TEXT_PX * PX
MIN_TEST_COL_W = MIN_TEST_COL_PX * PX
FULL_MIN_TEST_W = 34.0                  # room for a "Cond." chip
GAP_W = palette.SEGMENT_GAP_PX * PX     # the white gap between segments

HEADER_H = 80.0                         # rotated test headers
HEADER_LEADING = 10.6
HEADER_LINE_LEN = HEADER_H - 6          # room for one rotated line
ROW_MIN_H = 26.0

STRONG_RULE = colors.HexColor("#94a3b8")
SLATE = colors.HexColor("#4b5563")
PREVIEW_INK, PREVIEW_FILL, PREVIEW_BORDER = (colors.HexColor("#5b3fb5"), colors.HexColor("#efeafb"),
                                              colors.HexColor("#b9a6f0"))

# first-block fixed columns: unit, estado, anomaly, essays, last sample, trend, component hours, oil hours
FIXED_FULL = (66.0, 60.0, 76.0, 74.0, 62.0, 80.0, 40.0, 40.0)
FIXED_COMPACT = (48.0, 54.0, 66.0, 52.0, 52.0, 66.0, 28.0, 28.0)
LATER_FIXED = (100.0, 72.0)             # blocks after the first: unit, estado


def _color(hex_color: str):
    return colors.HexColor(hex_color)


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CardPdf:
    """One of the five summary cards."""
    label: str
    symbol: str                         # square | diamond | triangle | circle | clock
    count: int
    share: float                        # 0-100: how much of the bar is filled
    caption: str
    ink: str                            # hex: label and symbol
    fill: str                           # hex: the bar
    hatched: bool = False


@dataclass(frozen=True)
class AgeSegmentPdf:
    legend: str                         # "30 días o menos: 12 (57 %)"
    count: int
    inside: str                         # "12 · 57 %"
    fill: str
    stale: bool = False


@dataclass(frozen=True)
class RankRowPdf:
    name: str
    figures: str
    parts: Tuple[Tuple[int, str], ...]  # (count, hex) stacked in the bar
    total: int
    chip: Optional[str] = None


@dataclass(frozen=True)
class RankingPdf:
    title: str
    subtitle: str
    rows: Tuple[RankRowPdf, ...]
    legend: Tuple[Tuple[str, str], ...]
    note: Optional[str] = None
    empty: Optional[str] = None


@dataclass(frozen=True)
class TableRowPdf:
    unit: str
    component: str
    estado: str                         # Normal | Alerta | Anormal
    anomaly: Optional[str]              # None -> a dash
    essays_text: str                    # "4 ensayos"
    levels_text: str                    # "4 cond. · 0 marg."
    sample_date: str
    days_text: str                      # "15 d"
    stale: bool
    trend: Optional[str]                # worsening | improving | unchanged | None
    trend_text: str
    trend_note: str
    component_hours: Optional[str]      # "1.234 h" or None
    oil_hours: Optional[str]
    levels: Dict[str, str]              # essay -> Condenatorio | Marginal


@dataclass(frozen=True)
class ComponentAnalysisPdf:
    client: str
    fleet_title: str                    # the fleet, or "Todas las flotas"
    component_title: str                # Motor
    singular: str                       # motor
    plural: str                         # motores
    criticality: str                    # "Criticidad del componente: Crítico"
    preview: bool
    data_date: str
    stale_days: int
    cards: Tuple[CardPdf, ...]
    age_title: str
    age_subtitle: str
    age: Tuple[AgeSegmentPdf, ...]
    age_note: str
    anomalies: RankingPdf
    essays: RankingPdf
    table_title: str
    table_chip: str                     # "4 de 21 motores"
    show_text: str                      # "Anormal y Alerta"
    include_text: str                   # "no incluidos"
    tests: Tuple[Tuple[str, str], ...]  # (essay key, header label), in the screen's order
    rows: Tuple[TableRowPdf, ...]
    empty_message: Optional[str]        # the screen's text when "Mostrar" leaves no row
    generated_on: str
    logos: PdfLogos = NO_LOGOS


# ---------------------------------------------------------------------------
# Pure layout rules (tested on their own)
# ---------------------------------------------------------------------------


def is_compact(n_tests: int) -> bool:
    """More than `FULL_MAX_TESTS` test columns: chips shrink to "C" / "M"."""
    return n_tests > FULL_MAX_TESTS


def test_blocks(n_tests: int) -> List[int]:
    """How many test columns go in each block: one up to `BLOCK_MAX_TESTS`, otherwise the fewest blocks, as
    even as possible (19 -> 10 + 9, 40 -> 14 + 13 + 13)."""
    if n_tests <= BLOCK_MAX_TESTS:
        return [n_tests]
    blocks = math.ceil(n_tests / BLOCK_MAX_TESTS)
    base, extra = divmod(n_tests, blocks)
    return [base + (1 if i < extra else 0) for i in range(blocks)]


def segment_widths(counts: Sequence[int], total_w: float, gap: float = GAP_W, min_w: float = MIN_SEGMENT_W) -> List[float]:
    """Widths of the age bar's segments: proportional to the counts, a segment with data never narrower
    than `min_w` (the surplus comes off the wider ones), the white gaps between visible segments left out of
    the total. A range with no samples has width 0."""
    visible = [i for i, c in enumerate(counts) if c > 0]
    widths = [0.0] * len(counts)
    if not visible:
        return widths
    room = total_w - gap * (len(visible) - 1)
    total = float(sum(counts[i] for i in visible))
    raw = {i: room * counts[i] / total for i in visible}
    small = [i for i in visible if raw[i] < min_w]
    if small and len(small) < len(visible):
        deficit = sum(min_w - raw[i] for i in small)
        big = [i for i in visible if i not in small]
        surplus = sum(raw[i] - min_w for i in big)
        for i in small:
            raw[i] = min_w
        if surplus > 0:
            for i in big:
                raw[i] -= deficit * (raw[i] - min_w) / surplus
    for i in visible:
        widths[i] = raw[i]
    return widths


def inside_label(width: float, full: str, count_text: str, size: float = MIN_FONT) -> str:
    """What a segment of `width` can hold: its count and percentage when they fit (and the segment is about
    40 px wide or more), else just the count, else nothing."""
    if width < INSIDE_TEXT_W:
        return ""
    for text in (full, count_text):
        if stringWidth(safe_text(text), FONT_BOLD, size) + 6 <= width:
            return text
    return ""


def column_widths(n_tests: int, *, first: bool, compact: bool) -> Tuple[List[float], float]:
    """`(fixed column widths, width of one test column)` of a block. The tests get their share of the page (at
    least 30 px each in compact mode, enough for a "Cond." chip in full mode, at most a comfortable width);
    what they do not use goes to the text columns so the table spans the page, and when the tests need more
    than their share the text columns give way."""
    fixed = list(FIXED_COMPACT if compact else FIXED_FULL) if first else list(LATER_FIXED)
    low = MIN_TEST_COL_W if compact else FULL_MIN_TEST_W
    high = 40.0 if compact else 54.0
    test_w = min(max((CONTENT_W - sum(fixed)) / max(n_tests, 1), low), high)
    room = CONTENT_W - test_w * n_tests
    if sum(fixed) > room:                                           # many tests: the text columns shrink
        scale = room / sum(fixed)
        fixed = [w * scale for w in fixed]
    else:
        stretch = [0, 1, 2, 3, 4, 5] if first else [0, 1]           # unit, estado, anomaly, essays, last, trend
        weights = [fixed[i] for i in stretch]
        for i, w in zip(stretch, weights):
            fixed[i] += (room - sum(fixed)) * w / sum(weights)
    return fixed, test_w


def rotated_lines(label: str) -> Tuple[List[str], bool]:
    """`(lines, truncated)` of a rotated header: two lines at most, the last cut with an ellipsis."""
    lines = wrap_lines(label, HEADER_LINE_LEN, FONT_BOLD, MIN_FONT, 2)
    return lines, ("…" in "".join(lines)) and ("…" not in label)


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------


def draw_clock(canv, cx: float, cy: float, ink, r: float = 3.9, width: float = 0.9):
    """A clock face: circle plus two hands (the stale marker)."""
    canv.saveState()
    canv.setStrokeColor(ink)
    canv.setLineWidth(width)
    canv.setDash()
    canv.circle(cx, cy, r, stroke=1, fill=0)
    canv.line(cx, cy, cx, cy + r * 0.62)
    canv.line(cx, cy, cx + r * 0.5, cy)
    canv.restoreState()


def draw_hatched(canv, x: float, y: float, w: float, h: float, fill, hatch, radius: float = 0.0):
    """A rectangle filled with `fill` and diagonal lines of `hatch` (the stale range's pattern)."""
    if w <= 0 or h <= 0:
        return
    canv.saveState()
    clip = canv.beginPath()
    clip.roundRect(x, y, w, h, min(radius, w / 2, h / 2))
    canv.clipPath(clip, stroke=0, fill=0)
    canv.setFillColor(fill)
    canv.rect(x, y, w, h, stroke=0, fill=1)
    canv.setStrokeColor(hatch)
    canv.setLineWidth(1.3)
    step = 4.6
    start = -h
    while start < w:
        canv.line(x + start, y, x + start + h, y + h)
        start += step
    canv.restoreState()


def _draw_text(canv, x, y, text, font=FONT, size=BASE, ink=INK, align="left"):
    draw_line(canv, x, y, text, font, size, ink, align)


def _draw_symbol(canv, symbol: str, cx: float, cy: float, ink):
    if symbol == "clock":
        draw_clock(canv, cx, cy, ink, r=4.2, width=1.0)
    else:
        radius = {"circle": 3.3, "square": 3.3, "triangle": 3.6, "diamond": 3.4}[symbol]
        canvas_shape(canv, symbol, cx, cy, radius, fill=ink, stroke=None)


# ---------------------------------------------------------------------------
# Summary cards
# ---------------------------------------------------------------------------

CARD_H = 94.0
CARD_GAP = 10.0
CARD_PAD = 12.0


class SummaryCards(Flowable):
    """The five cards: symbol and label, the big count, a bar with its share of the total, and a caption."""

    def __init__(self, cards: Sequence[CardPdf], width: float):
        super().__init__()
        self.cards, self.avail = list(cards), width

    def wrap(self, availWidth, availHeight):
        self.width, self.height = self.avail, CARD_H
        return self.width, self.height

    def draw(self):
        canv = self.canv
        n = max(len(self.cards), 1)
        card_w = (self.width - CARD_GAP * (n - 1)) / n
        for index, card in enumerate(self.cards):
            x = index * (card_w + CARD_GAP)
            canv.saveState()
            canv.setStrokeColor(CARD_BORDER)
            canv.setFillColor(colors.white)
            canv.setLineWidth(0.9)
            canv.roundRect(x, 0, card_w, CARD_H, 6, stroke=1, fill=1)
            canv.restoreState()
            inner = card_w - 2 * CARD_PAD
            ink = _color(card.ink)
            _draw_symbol(canv, card.symbol, x + CARD_PAD + 4, CARD_H - 15, ink)
            label_lines = wrap_lines(card.label.upper(), inner - 14, FONT_BOLD, MIN_FONT, 2)
            for line_no, line in enumerate(label_lines):
                _draw_text(canv, x + CARD_PAD + 14, CARD_H - 18 - line_no * 10.4, line, FONT_BOLD, MIN_FONT, ink)
            top = CARD_H - 18 - 10.4                       # the label always reserves two lines: the counts line up across cards
            _draw_text(canv, x + CARD_PAD, top - 25, format_number(card.count, 0), FONT_BOLD, 24, INK)
            bar_y = top - 38
            canv.saveState()
            canv.setFillColor(TRACK)
            canv.roundRect(x + CARD_PAD, bar_y, inner, 4.5, 2.25, stroke=0, fill=1)
            canv.restoreState()
            if card.count and card.share > 0:
                fill_w = max(inner * min(card.share, 100.0) / 100.0, 3.0)
                if card.hatched:
                    draw_hatched(canv, x + CARD_PAD, bar_y, fill_w, 4.5, _color(card.fill), _color(palette.STALE_HATCH), 2.25)
                else:
                    canv.saveState()
                    canv.setFillColor(_color(card.fill))
                    canv.roundRect(x + CARD_PAD, bar_y, fill_w, 4.5, 2.25, stroke=0, fill=1)
                    canv.restoreState()
            caption = wrap_lines(card.caption, inner, FONT, MIN_FONT, 2)
            for line_no, line in enumerate(caption):
                _draw_text(canv, x + CARD_PAD, bar_y - 12 - line_no * 10.4, line, FONT, MIN_FONT, MUTED)


# ---------------------------------------------------------------------------
# Antigüedad de la última muestra
# ---------------------------------------------------------------------------

AGE_BAR_H = 22.0


class AgeCard(Flowable):
    """The stacked bar of the age ranges, its legend (every figure in text) and the note under it."""

    def __init__(self, title: str, subtitle: str, segments: Sequence[AgeSegmentPdf], note: str, width: float):
        super().__init__()
        self.title, self.subtitle, self.segments, self.note, self.avail = title, subtitle, list(segments), note, width
        self.legend_rows = self._layout_legend(width - 2 * CARD_PAD)

    def _item_width(self, segment: AgeSegmentPdf) -> float:
        return 12 + (13 if segment.stale else 0) + stringWidth(safe_text(segment.legend), FONT, MIN_FONT) + 18

    def _layout_legend(self, room: float) -> List[List[AgeSegmentPdf]]:
        rows: List[List[AgeSegmentPdf]] = [[]]
        used = 0.0
        for segment in self.segments:
            width = self._item_width(segment)
            if rows[-1] and used + width > room:
                rows.append([])
                used = 0.0
            rows[-1].append(segment)
            used += width
        return rows

    def wrap(self, availWidth, availHeight):
        self.width = self.avail
        self.height = 12 + 16 + AGE_BAR_H + 10 + 14 * len(self.legend_rows) + 6 + 12 + 12
        return self.width, self.height

    def draw(self):
        canv = self.canv
        canv.saveState()
        canv.setStrokeColor(CARD_BORDER)
        canv.setFillColor(colors.white)
        canv.setLineWidth(0.9)
        canv.roundRect(0, 0, self.width, self.height, 6, stroke=1, fill=1)
        canv.restoreState()
        x0, inner = CARD_PAD, self.width - 2 * CARD_PAD
        y = self.height - 12 - 8
        _draw_text(canv, x0, y, self.title, FONT_BOLD, 11.5, INK)
        _draw_text(canv, x0 + stringWidth(safe_text(self.title), FONT_BOLD, 11.5) + 10, y, self.subtitle, FONT, MIN_FONT, MUTED)
        bar_y = y - 10 - AGE_BAR_H
        canv.saveState()
        canv.setFillColor(TRACK)
        canv.roundRect(x0, bar_y, inner, AGE_BAR_H, AGE_BAR_H / 2, stroke=0, fill=1)
        canv.restoreState()
        widths = segment_widths([s.count for s in self.segments], inner)
        # the bar's ends are rounded: clip every segment to the bar
        canv.saveState()
        clip = canv.beginPath()
        clip.roundRect(x0, bar_y, inner, AGE_BAR_H, AGE_BAR_H / 2)
        canv.clipPath(clip, stroke=0, fill=0)
        x = x0
        for segment, width in zip(self.segments, widths):
            if width <= 0:
                continue
            fill = _color(segment.fill)
            if segment.stale:
                draw_hatched(canv, x, bar_y, width, AGE_BAR_H, fill, _color(palette.STALE_HATCH))
            else:
                canv.setFillColor(fill)
                canv.rect(x, bar_y, width, AGE_BAR_H, stroke=0, fill=1)
            text = inside_label(width, segment.inside, format_number(segment.count, 0))
            if text:
                ink = _color(palette.ink_on(segment.fill))
                if segment.stale:                                   # a quiet plate behind the text over the hatch
                    plate = line_width(text, FONT_BOLD, MIN_FONT) + 6
                    canv.setFillColor(fill)
                    canv.roundRect(x + (width - plate) / 2, bar_y + AGE_BAR_H / 2 - 6.5, plate, 13, 3, stroke=0, fill=1)
                _draw_text(canv, x + width / 2, bar_y + AGE_BAR_H / 2 - 3.1, text, FONT_BOLD, MIN_FONT, ink, "center")
            x += width + GAP_W
        canv.restoreState()
        ly = bar_y - 16
        for row in self.legend_rows:
            lx = x0
            for segment in row:
                if segment.stale:
                    draw_hatched(canv, lx, ly - 2.5, 10, 10, _color(segment.fill), _color(palette.STALE_HATCH), 2)
                    lx += 14
                    draw_clock(canv, lx + 3.4, ly + 2.5, _color(palette.STALE_INK), r=3.6, width=0.95)
                    lx += 10
                else:
                    canv.saveState()
                    canv.setFillColor(_color(segment.fill))
                    canv.roundRect(lx, ly - 2.5, 10, 10, 2, stroke=0, fill=1)
                    canv.restoreState()
                    lx += 14
                _draw_text(canv, lx, ly, segment.legend, FONT, MIN_FONT, BODY_INK)
                lx += stringWidth(safe_text(segment.legend), FONT, MIN_FONT) + 18
            ly -= 14
        _draw_text(canv, x0, 12, self.note, FONT, MIN_FONT, MUTED)


# ---------------------------------------------------------------------------
# The two ranking cards
# ---------------------------------------------------------------------------

RANK_ROW_HEIGHTS = (25.0, 21.5)         # comfortable, then tight when a long ranking has to fit one page
RANK_HEAD_H = 40.0
RANK_FOOT_H = 34.0


class RankingCards(Flowable):
    """Tipos de anomalía (about 40 %) and Ensayos fuera de límite (about 60 %), side by side, one flowable
    so they never split and always have the same height."""
    LEFT_SHARE = 0.4
    GAP = 12.0

    def __init__(self, left: RankingPdf, right: RankingPdf, width: float):
        super().__init__()
        self.left, self.right, self.avail = left, right, width
        self.row_h = self._row_height(max(len(left.rows), len(right.rows)))
        self.capacity = self._capacity(self.row_h)
        self.left_rows, self.left_more = self._clip(left.rows)
        self.right_rows, self.right_more = self._clip(right.rows)

    @staticmethod
    def _capacity(row_h: float) -> int:
        """How many rows one card can hold on a page that has the running header (a card is never split)."""
        return max(int((LATER_FRAME_H - RANK_HEAD_H - RANK_FOOT_H - 8) // row_h), 1)

    def _row_height(self, n_rows: int) -> float:
        """The comfortable row height, or the tight one when the ranking would not fit a page otherwise."""
        for row_h in RANK_ROW_HEIGHTS:
            if n_rows <= self._capacity(row_h):
                return row_h
        return RANK_ROW_HEIGHTS[-1]

    def _clip(self, rows):
        if len(rows) <= self.capacity:
            return list(rows), 0
        return list(rows[: self.capacity - 1]), len(rows) - (self.capacity - 1)

    def wrap(self, availWidth, availHeight):
        self.width = self.avail
        n_rows = max(len(self.left_rows) + bool(self.left_more), len(self.right_rows) + bool(self.right_more), 1)
        self.height = RANK_HEAD_H + self.row_h * n_rows + RANK_FOOT_H
        return self.width, self.height

    def draw(self):
        card_w_left = (self.width - self.GAP) * self.LEFT_SHARE
        card_w_right = self.width - self.GAP - card_w_left
        self._card(0, card_w_left, self.left, self.left_rows, self.left_more)
        self._card(card_w_left + self.GAP, card_w_right, self.right, self.right_rows, self.right_more)

    def _card(self, x: float, w: float, card: RankingPdf, rows: Sequence[RankRowPdf], more: int):
        canv = self.canv
        canv.saveState()
        canv.setStrokeColor(CARD_BORDER)
        canv.setFillColor(colors.white)
        canv.setLineWidth(0.9)
        canv.roundRect(x, 0, w, self.height, 6, stroke=1, fill=1)
        canv.restoreState()
        pad = CARD_PAD
        inner = w - 2 * pad
        y = self.height - 20
        _draw_text(canv, x + pad, y, card.title, FONT_BOLD, 11.5, INK)
        _draw_text(canv, x + pad, y - 12, card.subtitle, FONT, MIN_FONT, MUTED)
        y = self.height - RANK_HEAD_H
        if not rows and card.empty:
            _draw_text(canv, x + pad, y - 14, card.empty, FONT, BASE, MUTED)
        top = max((r.total for r in rows), default=0)
        for row in rows:
            figures_w = line_width(row.figures, FONT, MIN_FONT)
            chip_w = (stringWidth(safe_text(row.chip), FONT, MIN_FONT) + 12 + 6) if row.chip else 0.0
            name_room = inner - figures_w - 10 - chip_w
            name = fit_one_line(row.name, max(name_room, 30), FONT_BOLD, BASE)
            text_y = y - (10 if self.row_h >= 25 else 8)
            _draw_text(canv, x + pad, text_y, name, FONT_BOLD, BASE, INK)
            if row.chip:
                cx = x + pad + stringWidth(safe_text(name), FONT_BOLD, BASE) + 6
                canv.saveState()
                canv.setStrokeColor(STRONG_RULE)
                canv.setFillColor(colors.white)
                canv.setLineWidth(0.7)
                canv.roundRect(cx, text_y - 3, chip_w - 6, 13, 6.5, stroke=1, fill=1)
                canv.restoreState()
                _draw_text(canv, cx + 6, text_y + 0.4, row.chip, FONT, MIN_FONT, BODY_INK)
            _draw_text(canv, x + pad + inner, text_y, row.figures, FONT, MIN_FONT, MUTED, "right")
            bar_y = y - self.row_h + 4.0
            canv.saveState()
            canv.setFillColor(TRACK)
            canv.roundRect(x + pad, bar_y, inner, 6, 3, stroke=0, fill=1)
            canv.restoreState()
            cursor = x + pad
            visible = [(c, h) for c, h in row.parts if c]
            for number, (count, hex_color) in enumerate(visible):
                seg_w = max(inner * count / top, 3.0) if top else 0
                canv.saveState()
                clip = canv.beginPath()
                clip.roundRect(x + pad, bar_y, inner, 6, 3)
                canv.clipPath(clip, stroke=0, fill=0)
                canv.setFillColor(_color(hex_color))
                canv.rect(cursor, bar_y, seg_w - (GAP_W if number < len(visible) - 1 else 0), 6, stroke=0, fill=1)
                canv.restoreState()
                cursor += seg_w
            y -= self.row_h
        if more:
            _draw_text(canv, x + pad, y - 10, t("component_pdf.more_rows", n=format_number(more, 0)), FONT, MIN_FONT, MUTED)
        # legend + note at the foot
        lx, ly = x + pad, 22.0
        for text, hex_color in card.legend:
            canv.saveState()
            canv.setFillColor(_color(hex_color))
            canv.roundRect(lx, ly - 2.5, 10, 10, 2, stroke=0, fill=1)
            canv.restoreState()
            lx += 14
            _draw_text(canv, lx, ly, text, FONT, MIN_FONT, BODY_INK)
            lx += stringWidth(safe_text(text), FONT, MIN_FONT) + 16
        if card.note:
            _draw_text(canv, x + pad, 9, card.note, FONT, MIN_FONT, MUTED)


# ---------------------------------------------------------------------------
# Table cells
# ---------------------------------------------------------------------------

_CELL = dict(fontName=FONT, fontSize=MIN_FONT + 0.5, leading=11.4, textColor=INK)


def _cell_style(name: str, **kwargs) -> ParagraphStyle:
    base = dict(_CELL)
    base.update(kwargs)
    return ParagraphStyle(name, **base)


def _cell_styles(compact: bool) -> Dict[str, ParagraphStyle]:
    """Paragraph styles of the table's cells: 9.5 pt, or 9 pt (12 px, the floor) when the table is compact."""
    size, leading = (MIN_FONT, 10.6) if compact else (MIN_FONT + 0.5, 11.4)
    return {
        "text": _cell_style(f"ca_cell_text_{compact}", fontSize=size, leading=leading),
        "center": _cell_style(f"ca_cell_center_{compact}", fontSize=size, leading=leading, alignment=1),
        "head": _cell_style(f"ca_head_{compact}", fontName=FONT_BOLD, fontSize=MIN_FONT, leading=10.6, textColor=HEAD_INK),
        "dash": _cell_style(f"ca_dash_{compact}", fontSize=size, leading=leading, textColor=MUTED, alignment=1),
    }


CELL_STYLES = {False: _cell_styles(False), True: _cell_styles(True)}


def _para(text: str, style: str = "text", compact: bool = False) -> Paragraph:
    return Paragraph(escape(safe_text(text)), CELL_STYLES[compact][style])


def _two_lines(first: str, second: str, compact: bool = False) -> Paragraph:
    """A bold first line and a muted second one (9 pt); either wraps inside its column."""
    markup = (f"<font name='{FONT_BOLD}'>{escape(safe_text(first))}</font><br/>"
              f"<font name='{FONT}' size='{MIN_FONT}' color='#5b6472'>{escape(safe_text(second))}</font>")
    return Paragraph(markup, CELL_STYLES[compact]["text"])


class EstadoPill(Flowable):
    """The estado as a pill: ◆ Anormal (solid red, white text), ▲ Alerta (amber tint), ● Normal (green tint)."""
    SHAPES = {"Anormal": "diamond", "Alerta": "triangle", "Normal": "circle"}
    KEYS = {"Normal": "status.normal", "Alerta": "status.alert", "Anormal": "status.abnormal"}

    def __init__(self, estado: str):
        super().__init__()
        self.estado = estado

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, 16.0
        return self.width, self.height

    def draw(self):
        canv = self.canv
        token = palette.CONDITION.get(self.estado)
        label = safe_text(t(self.KEYS.get(self.estado, "status.normal")) if token else self.estado)
        if token is None:
            _draw_text(canv, self.width / 2, 4, label, FONT, MIN_FONT, MUTED, "center")
            return
        solid = self.estado == "Anormal"
        ink = colors.white if solid else _color(token["ink"])
        fill = _color(token["solid"]) if solid else _color(token["tint"])
        border = _color(token["solid"]) if solid else _color(token["border"] if self.estado == "Alerta" else token["ink"])
        text_w = stringWidth(label, FONT_BOLD, MIN_FONT)
        content = 8 + 3 + text_w
        pill_w = min(content + 12, self.width - 1)
        pad = max((pill_w - content) / 2, 0)
        x = (self.width - pill_w) / 2
        canv.saveState()
        canv.setFillColor(fill)
        canv.setStrokeColor(border)
        canv.setLineWidth(0.9)
        canv.roundRect(x, 0.5, pill_w, 15, 7.5, stroke=1, fill=1)
        canv.restoreState()
        canvas_shape(canv, self.SHAPES[self.estado], x + pad + 3.4, 8, 3.0 if self.estado != "Normal" else 2.5, fill=ink, stroke=None)
        _draw_text(canv, x + pad + 11, 4.8, label, FONT_BOLD, MIN_FONT, ink)


class LevelChip(Flowable):
    """A test cell: "Cond." (red tint, bold) / "Marg." (amber tint, bold); "C" / "M" in compact mode."""

    def __init__(self, level: str, compact: bool):
        super().__init__()
        self.level, self.compact = level, compact

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, 15.0
        return self.width, self.height

    def draw(self):
        canv = self.canv
        token = palette.LEVEL[self.level]
        cond = self.level == "Condenatorio"
        word = t("component_analysis.nivel_cond_abrev" if cond else "component_analysis.nivel_marg_abrev")
        text = ("C" if cond else "M") if self.compact else word
        text_w = stringWidth(safe_text(text), FONT_BOLD, MIN_FONT)
        chip_w = min(text_w + (10 if self.compact else 12), self.width - 1)
        x = (self.width - chip_w) / 2
        canv.saveState()
        canv.setFillColor(_color(token["tint"]))
        canv.setStrokeColor(_color(token["border"]))
        canv.setLineWidth(0.7)
        canv.roundRect(x, 0.5, chip_w, 14, 7, stroke=1, fill=1)
        canv.restoreState()
        _draw_text(canv, self.width / 2, 4.3, text, FONT_BOLD, MIN_FONT, _color(token["ink"]), "center")


class LastSampleCell(Flowable):
    """The date, and under it "N d": a stale sample (older than the threshold) has the days in a dashed
    border with a clock, in the stale range's color."""

    def __init__(self, date_text: str, days_text: str, stale: bool, compact: bool = False):
        super().__init__()
        self.date_text, self.days_text, self.stale = date_text, days_text, stale
        self.size = MIN_FONT if compact else MIN_FONT + 0.5

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, 27.0
        return self.width, self.height

    def draw(self):
        canv = self.canv
        _draw_text(canv, 0, 16, self.date_text, FONT, self.size, INK)
        if not self.stale:
            _draw_text(canv, 0, 3, self.days_text, FONT, MIN_FONT, MUTED)
            return
        ink = _color(palette.STALE_INK)
        text_w = stringWidth(safe_text(self.days_text), FONT_BOLD, MIN_FONT)
        box_w = min(text_w + 8 + 11, self.width)
        canv.saveState()
        canv.setStrokeColor(ink)
        canv.setLineWidth(0.95)
        canv.setDash(2.4, 1.8)
        canv.roundRect(0, 0, box_w, 13.5, 3, stroke=1, fill=0)
        canv.restoreState()
        draw_clock(canv, 6.4, 6.8, ink, r=3.2, width=0.9)
        _draw_text(canv, 12.6, 3.3, self.days_text, FONT_BOLD, MIN_FONT, ink)


class TrendCell(Flowable):
    """"↑ Empeorando" / "→ Sin cambio" / "↓ Mejorando" with "Antes: {estado}" or "Estado: {estado}" under it. In a
    narrow column the word moves under the arrow and the note wraps: nothing is ever cut."""
    DIRECTION = {"worsening": "up", "unchanged": "right", "improving": "down"}
    INK = {"worsening": palette.ANORMAL, "improving": palette.NORMAL, "unchanged": "#374151"}
    LEAD = 10.6
    ARROW_GAP = 11.0

    def __init__(self, trend: str, text: str, note: str):
        super().__init__()
        self.trend, self.text, self.note = trend, text, note

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        self.beside = line_width(self.text, FONT_BOLD, MIN_FONT) + self.ARROW_GAP <= availWidth
        self.note_lines = wrap_lines(self.note, availWidth, FONT, MIN_FONT, 2)
        self.height = self.LEAD * ((1 if self.beside else 2) + len(self.note_lines)) + 3
        return self.width, self.height

    def draw(self):
        canv = self.canv
        ink = _color(self.INK[self.trend])
        y = self.height - self.LEAD
        draw_arrow(canv, 0, y - 0.8, MIN_FONT, ink, self.DIRECTION[self.trend], weight=1.1)
        if self.beside:
            _draw_text(canv, self.ARROW_GAP, y, self.text, FONT_BOLD, MIN_FONT, ink)
        else:
            y -= self.LEAD
            _draw_text(canv, 0, y, self.text, FONT_BOLD, MIN_FONT, ink)
        for line in self.note_lines:
            y -= self.LEAD
            _draw_text(canv, 0, y, line, FONT, MIN_FONT, MUTED)


class RotatedHead(Flowable):
    """A column header written bottom to top, two lines of 12 px at most."""

    def __init__(self, label: str):
        super().__init__()
        self.lines, self.truncated = rotated_lines(label)

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, HEADER_H
        return self.width, self.height

    def draw(self):
        canv = self.canv
        total = len(self.lines) * HEADER_LEADING
        left = (self.width - total) / 2
        canv.saveState()
        canv.setFont(FONT_BOLD, MIN_FONT)
        canv.setFillColor(HEAD_INK)
        for index, line in enumerate(self.lines):
            canv.saveState()
            canv.translate(left + HEADER_LEADING * (index + 1) - 2.6, 3)
            canv.rotate(90)
            canv.drawString(0, 0, safe_text(line))
            canv.restoreState()
        canv.restoreState()


class SectionTitle(Flowable):
    """"Qué explica el estado de cada motor" + its "N de M motores" chip on the left, the table's settings
    on the right."""
    HEIGHT = 22.0

    def __init__(self, title: str, chip: str, show_text: str, include_text: str, width: float):
        super().__init__()
        self.title, self.chip, self.show_text, self.include_text, self.avail = title, chip, show_text, include_text, width

    def wrap(self, availWidth, availHeight):
        self.width, self.height = self.avail, self.HEIGHT
        return self.width, self.height

    def draw(self):
        canv = self.canv
        _draw_text(canv, 0, 7, self.title, FONT_BOLD, 12.5, INK)
        x = stringWidth(safe_text(self.title), FONT_BOLD, 12.5) + 10
        chip_w = stringWidth(safe_text(self.chip), FONT_BOLD, MIN_FONT) + 14
        canv.saveState()
        canv.setStrokeColor(STRONG_RULE)
        canv.setFillColor(HEAD_FILL)
        canv.setLineWidth(0.8)
        canv.roundRect(x, 3.5, chip_w, 14.5, 7.25, stroke=1, fill=1)
        canv.restoreState()
        _draw_text(canv, x + 7, 7.4, self.chip, FONT_BOLD, MIN_FONT, INK)
        # settings, right aligned: "Mostrar: X  ·  Ensayos que no afectan el estado: Y"
        runs = [(t("component_pdf.show_label"), FONT_BOLD, INK), (" " + self.show_text, FONT, BODY_INK),
                ("   ·   ", FONT, MUTED),
                (t("component_pdf.include_label"), FONT_BOLD, INK), (" " + self.include_text, FONT, BODY_INK)]
        x = self.width - sum(line_width(text, font, MIN_FONT) for text, font, _ink in runs)
        for text, font, ink in runs:
            x += draw_line(canv, x, 7.4, text, font, MIN_FONT, ink)


class LevelLegend(Flowable):
    """"Nivel del ensayo: (Cond.) condenatorio (Marg.) marginal (…)  ·  — el ensayo no está fuera de límite"; in
    compact mode the chips are "C" / "M" and say so."""
    HEIGHT = 20.0

    def __init__(self, compact: bool, width: float):
        super().__init__()
        self.compact, self.avail = compact, width

    def wrap(self, availWidth, availHeight):
        self.width, self.height = self.avail, self.HEIGHT
        return self.width, self.height

    def draw(self):
        canv = self.canv
        x = 0.0
        x += _draw_returning(canv, x, 5, t("component_analysis.leyenda_nivel") + ":", FONT_BOLD, INK)
        for level, word_key in (("Condenatorio", "component_analysis.nivel_condenatorio"),
                                ("Marginal", "component_analysis.nivel_marginal")):
            token = palette.LEVEL[level]
            cond = level == "Condenatorio"
            chip = ("C" if cond else "M") if self.compact else t(
                "component_analysis.nivel_cond_abrev" if cond else "component_analysis.nivel_marg_abrev")
            chip_w = stringWidth(safe_text(chip), FONT_BOLD, MIN_FONT) + 14
            x += 6
            canv.saveState()
            canv.setFillColor(_color(token["tint"]))
            canv.setStrokeColor(_color(token["border"]))
            canv.setLineWidth(0.7)
            canv.roundRect(x, 2.5, chip_w, 14, 7, stroke=1, fill=1)
            canv.restoreState()
            _draw_text(canv, x + chip_w / 2, 6.3, chip, FONT_BOLD, MIN_FONT, _color(token["ink"]), "center")
            x += chip_w + 5
            x += _draw_returning(canv, x, 5, t(word_key), FONT, BODY_INK)
        x += 8
        x += _draw_returning(canv, x, 5, t("component_pdf.condenatorio_legend"), FONT, MUTED)
        x += _draw_returning(canv, x, 5, "   ·   —  " + t("component_pdf.zero_note"), FONT, BODY_INK)
        if self.compact:
            _draw_returning(canv, x, 5, "   ·   " + t("component_pdf.compact_legend"), FONT, BODY_INK)


def _draw_returning(canv, x: float, y: float, text: str, font: str, ink) -> float:
    return draw_line(canv, x, y, text, font, MIN_FONT, ink)


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


def _row_cells(row: TableRowPdf, tests: Sequence[Tuple[str, str]], *, first: bool, compact: bool) -> list:
    dash = lambda: _para("—", "dash", compact)
    cells: list = [_unit_cell(row.unit, row.component, compact), EstadoPill(row.estado)]
    if first:
        cells += [
            _para(row.anomaly, "text", compact) if row.anomaly else dash(),
            _two_lines(row.essays_text, row.levels_text, compact),
            LastSampleCell(row.sample_date, row.days_text, row.stale, compact),
            TrendCell(row.trend, row.trend_text, row.trend_note) if row.trend else dash(),
            _para(row.component_hours.replace(" ", "\u00a0"), "center", compact) if row.component_hours else dash(),
            _para(row.oil_hours.replace(" ", "\u00a0"), "center", compact) if row.oil_hours else dash(),
        ]
    for key, _label in tests:
        level = row.levels.get(key)
        cells.append(LevelChip(level, compact) if level else dash())
    return cells


def _unit_cell(unit: str, component: str, compact: bool) -> Paragraph:
    """The unit (bold, wraps) with its component name under it (muted 9 pt)."""
    markup = (f"<font name='{FONT_BOLD}'>{escape(safe_text(unit))}</font><br/>"
              f"<font name='{FONT}' size='{MIN_FONT}' color='#5b6472'>{escape(safe_text(component))}</font>")
    return Paragraph(markup, CELL_STYLES[compact]["text"])


def _header_cells(labels: Sequence[str], tests: Sequence[Tuple[str, str]], *, first: bool, compact: bool) -> list:
    head: list = [_para(labels[0], "head", compact), _para(labels[1], "head", compact)]
    if first:
        head += [_para(label, "head", compact) for label in labels[2:6]] + [RotatedHead(labels[6]), RotatedHead(labels[7])]
    head += [RotatedHead(label) for _key, label in tests]
    return head


def truncated_tests(tests: Sequence[Tuple[str, str]]) -> List[str]:
    """The full names of the tests whose rotated header had to be cut."""
    return [label for _key, label in tests if rotated_lines(label)[1]]


def build_table(model: ComponentAnalysisPdf, tests: Sequence[Tuple[str, str]], *, first: bool, compact: bool) -> Table:
    labels = [t("component_pdf.col_unit"), t("component_pdf.col_estado"), t("component_pdf.col_anomaly"),
              t("component_pdf.col_essays"), t("component_pdf.col_last"), t("component_pdf.col_trend"),
              t("component_pdf.col_component_hours"), t("component_pdf.col_oil_hours")]
    fixed, test_w = column_widths(len(tests), first=first, compact=compact)
    widths = fixed + [test_w] * len(tests)
    data = [_header_cells(labels, tests, first=first, compact=compact)]
    data += [_row_cells(row, tests, first=first, compact=compact) for row in model.rows]
    pad = 1.5 if compact else 3
    table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), HEAD_FILL),
        ("LINEBELOW", (0, 0), (-1, 0), 1.0, STRONG_RULE),
        ("LINEABOVE", (0, 0), (-1, 0), 0.6, RULE),
        ("LINEBELOW", (0, 1), (-1, -1), 0.5, RULE),
        ("VALIGN", (0, 0), (-1, 0), "BOTTOM"),
        ("VALIGN", (0, 1), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), pad), ("RIGHTPADDING", (0, 0), (-1, -1), pad),
        ("TOPPADDING", (0, 0), (-1, 0), 4), ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ("TOPPADDING", (0, 1), (-1, -1), 3), ("BOTTOMPADDING", (0, 1), (-1, -1), 3),
    ]
    table.setStyle(TableStyle(style))
    return table


def _note(text: str) -> Paragraph:
    return Paragraph(escape(safe_text(text)), STYLES["note"])


def table_section(model: ComponentAnalysisPdf) -> list:
    """Title, settings, legend, the table block(s) and the notes under it."""
    compact = is_compact(len(model.tests))
    items: list = [
        # the table opens on a new page when its title, header row and two rows would not fit
        CondPageBreak(22 + 20 + HEADER_H + 2 * ROW_MIN_H + 16),
        SectionTitle(model.table_title, model.table_chip, model.show_text, model.include_text, CONTENT_W),
        LevelLegend(compact, CONTENT_W),
    ]
    if model.empty_message or not model.rows:
        items += [Spacer(1, 6), _note(model.empty_message or "")]
        return items
    sizes = test_blocks(len(model.tests))
    start = 0
    for index, size in enumerate(sizes):
        block = list(model.tests[start:start + size])
        start += size
        if index:
            items += [PageBreak(), _note(t("component_pdf.block", i=index + 1, n=len(sizes))), Spacer(1, 4)]
        items.append(build_table(model, block, first=index == 0, compact=compact))
        names = truncated_tests(block)
        if names:
            items += [Spacer(1, 4), _note(t("component_pdf.full_names", names=" · ".join(names)))]
    items += [Spacer(1, 6), _note(table_note(model))]
    return items


def table_note(model: ComponentAnalysisPdf) -> str:
    """The notes under the table: how many rows, the order of the test columns and "—", the model's role in the
    state, what "vs muestra anterior" compares, and the stale marker."""
    parts = [t("component_pdf.showing", first=format_number(1 if model.rows else 0, 0),
               last=format_number(len(model.rows), 0), total=format_number(len(model.rows), 0)),
             t("component_analysis.matriz_nota"),
             t("component_pdf.stale_note", dias=format_number(model.stale_days, 0))]
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


def footer_left(model: ComponentAnalysisPdf) -> str:
    text = t("component_pdf.footer_left", componente=model.component_title, machine=model.fleet_title, date=model.data_date)
    if model.preview:
        text += " · " + t("component_pdf.footer_preview")
    return text


def furniture(model: ComponentAnalysisPdf) -> PageFurniture:
    return PageFurniture(
        eyebrow=t("component_pdf.eyebrow"),
        running_title=f"{t('component_analysis.titulo', componente=model.component_title)} · {model.fleet_title}",
        running_right=t("component_pdf.running_right", client=model.client, date=model.data_date),
        footer_left=footer_left(model),
        generated_on=model.generated_on,
        doc_title=f"{t('component_analysis.titulo', componente=model.component_title)} {model.fleet_title} {model.data_date}",
    )


def _title_block(model: ComponentAnalysisPdf) -> Flowable:
    """The title with its tags beside it: "VISTA PREVIA" (while in preview) and the criticality."""
    title = p(t("component_analysis.titulo", componente=model.component_title), "title")
    title_w = stringWidth(safe_text(t("component_analysis.titulo", componente=model.component_title)), FONT_BOLD, 21) + 8
    tags: list = []
    if model.preview:
        tags.append(Tag(t("component_pdf.vista_previa").upper(), PREVIEW_INK, PREVIEW_FILL, PREVIEW_BORDER))
    tags.append(Tag(model.criticality, INK, colors.white, STRONG_RULE))
    cells = [title, *tags]
    widths = [title_w] + [tag.width + 8 for tag in tags]
    table = Table([cells], colWidths=widths, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return table


def story(model: ComponentAnalysisPdf) -> list:
    subtitle = subtitle_flowable([
        (t("component_pdf.client"), model.client),
        (t("component_pdf.fleet"), model.fleet_title),
        (t("component_pdf.data_at"), t("component_pdf.data_date", date=model.data_date)),
        ("", t("component_pdf.state_note", singular=model.singular)),
    ], CONTENT_W - 230)
    items: list = [
        build_header(p(t("component_pdf.eyebrow").upper(), "eyebrow"), _title_block(model), subtitle,
                     model.logos, CONTENT_W, gap_eyebrow=2, gap_title=3),
        Spacer(1, 7), Rule(CONTENT_W), Spacer(1, 9),
        SummaryCards(model.cards, CONTENT_W), Spacer(1, 9),
        AgeCard(model.age_title, model.age_subtitle, model.age, model.age_note, CONTENT_W), Spacer(1, 9),
        RankingCards(model.anomalies, model.essays, CONTENT_W), Spacer(1, 12),
    ]
    items += table_section(model)
    return items


def render_component_analysis_pdf(model: ComponentAnalysisPdf, *, compress: bool = True) -> bytes:
    """The Análisis por Componente PDF as bytes. `compress=False` leaves the page streams readable (tests)."""
    return render_landscape_pdf(story(model), furniture(model), compress=compress)

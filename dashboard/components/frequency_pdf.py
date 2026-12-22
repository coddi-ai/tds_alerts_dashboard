"""Panel de Frecuencia > "Descargar PDF": the A4 landscape document (ReportLab).

Page 1 is a summary (header with the filters and both logos, four cards, the ten most overdue components,
the criticality criteria, the units with most pending samples and a note). The table "Estado de muestreo
por unidad" starts on page 2: one block per unit, always expanded, in the platform's urgency order.

The renderer draws a plain model (`FrequencyPdf`): every figure and every text in it was produced by the
platform's own functions (dashboard/callbacks/frequency_pdf_callbacks.py builds it), so nothing here
decides what a state or a number is. What IS decided here is only layout:

  * geometry is written in CSS px (1 px = 0.75 pt, A4 landscape = 1123 x 794 px) and converted;
  * no text under 9 pt (12 px); colors, widths and heights are the requirement's;
  * a state is always a pill with its word, and every bar has its number printed next to it;
  * the table is paginated here (row heights are known up front): a unit block (unit row + detail header +
    detail rows) stays on one page; a block taller than a page splits and the next page repeats the unit
    row with "(continuación)" and the detail header; the unit-level header row repeats on every table page.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Flowable, PageBreak, Paragraph, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from dashboard.components.oil_report_pdf import FONT, FONT_BOLD, fit_one_line, safe_text, wrap_lines
from dashboard.components.pdf_common import PdfLogos, build_header
from dashboard.components.pdf_page import (
    CONTENT_W,
    LATER_FRAME_H,
    MIN_FONT,
    PageFurniture,
    Rule,
    Tag,
    draw_line,
    line_width,
    render_landscape_pdf,
)
from src.i18n import t

PX = 0.75


def px(value: float) -> float:
    return value * PX


def _c(hex_value: str):
    return colors.HexColor(hex_value)


# ---------------------------------------------------------------------------
# Tokens (requirements 5 and 6)
# ---------------------------------------------------------------------------

INK = _c("#1A1D21")
SECONDARY = _c("#3D4650")
MUTED = _c("#5B6470")
PLACEHOLDER = _c("#8A94A0")
LINE_PANEL = _c("#D5DAE0")
LINE_ROW = _c("#E3E7EC")
LINE_DETAIL = _c("#EEF1F5")
LINE_HEAD = _c("#8A94A0")
HEAD_BG = _c("#F5F7FA")
DETAIL_BG = _c("#FAFBFC")
DETAIL_EDGE = _c("#C3CAD2")
TRACK = _c("#E3E7EC")

SOLICITAR, PROXIMA, AL_DIA, SIN_MUESTRA = "solicitar", "proxima", "al_dia", "sin_muestra"


@dataclass(frozen=True)
class StateStyle:
    label_key: str
    ink: object
    fill: object
    border: object
    bar: object


# Vencido / Próximo a vencer / Al día are the requirement's table. "Sin muestra" (a mapped component that was
# never sampled, which the screen also lists) has no row in it: it is the neutral tone, with its word.
STATES = {
    SOLICITAR: StateStyle("frequency.chip_solicitar_muestra", _c("#B42318"), _c("#FDECEA"), _c("#E3B5B0"), _c("#B42318")),
    PROXIMA: StateStyle("frequency.chip_atencion", _c("#8A4B00"), _c("#FFF4D6"), _c("#E6C77A"), _c("#E0A21B")),
    AL_DIA: StateStyle("frequency.chip_sin_accion", _c("#1B7F3B"), _c("#E7F4EA"), _c("#A9D6B5"), _c("#1B7F3B")),
    SIN_MUESTRA: StateStyle("frequency.estado_sin_muestra", _c("#3D4650"), _c("#F5F7FA"), _c("#C3CAD2"), _c("#9AA4B0")),
}
STACK_ORDER = (SOLICITAR, PROXIMA, AL_DIA, SIN_MUESTRA)

SMALL = MIN_FONT                # 12 px
BODY = 9.75                     # 13 px
HEADING = 11.25                 # 15 px
MARGIN_DETAIL = px(20)


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CardPdf:
    label: str
    value: int
    total: int
    state: str
    caption: str


@dataclass(frozen=True)
class RankRowPdf:
    position: int
    unit: str
    component: str
    criticality: str            # "15 días"
    days_over: int
    days_text: str              # "73 d"
    interval_text: str          # "586 %"


@dataclass(frozen=True)
class CriteriaPdf:
    title: str                  # "Cada 15 días · Motor Diesel"
    count_text: str             # "17 de 21 · 81 %"
    pct: float                  # 0-100, the bar
    average_text: str           # "Promedio histórico real: 35 d (exigido: 15 d)"


@dataclass(frozen=True)
class TopUnitPdf:
    unit: str
    count_text: str             # "6 de 6"
    counts: Tuple[Tuple[str, int], ...]     # (state, components) in stack order
    total: int


@dataclass(frozen=True)
class DetailRowPdf:
    component: str
    criticality: str
    last_sample: str
    days: str
    pct: Optional[float]
    pct_text: str               # "586 %"
    due_date: str
    due_text: str               # "Vencida hace 73 d"
    average: str
    state: str


@dataclass(frozen=True)
class UnitPdf:
    unit: str
    state: str
    count_text: str             # "6 de 6"
    counts: Tuple[Tuple[str, int], ...]
    total: int
    late_text: str
    latest_text: str
    rows: Tuple[DetailRowPdf, ...]


@dataclass(frozen=True)
class FrequencyPdf:
    client: str
    fleet_title: str
    subtitle: Tuple[Tuple[str, str], ...]   # (label, value) of the header's subtitle
    data_date: str
    generated_on: str
    preview: bool
    cards: Tuple[CardPdf, ...]
    ranking: Tuple[RankRowPdf, ...]
    criteria: Tuple[CriteriaPdf, ...]
    top_units: Tuple[TopUnitPdf, ...]
    units_note: str
    units: Tuple[UnitPdf, ...]
    n_components: int
    logos: PdfLogos


# ---------------------------------------------------------------------------
# Drawing primitives
# ---------------------------------------------------------------------------


def _baseline(y_bottom: float, height: float, size: float) -> float:
    """The baseline that centres a line of text of `size` in a box."""
    return y_bottom + height / 2 - size * 0.34


def _text(canv, x, y_bottom, height, text, font, size, ink, align="left"):
    return draw_line(canv, x, _baseline(y_bottom, height, size), text, font, size, ink, align)


def _spaced(canv, x: float, y: float, text: str, font: str, size: float, ink, spacing_em: float) -> float:
    """A line with letter-spacing (`spacing_em` x the font size). Returns the width drawn."""
    text = safe_text(text)
    spacing = size * spacing_em
    canv.saveState()                                    # the character spacing is graphics state: contain it
    canv.setFillColor(ink)
    obj = canv.beginText(x, y)
    obj.setFont(font, size)
    obj.setCharSpace(spacing)
    obj.textOut(text)
    canv.drawText(obj)
    canv.restoreState()
    return stringWidth(text, font, size) + spacing * len(text)


def spaced_width(text: str, font: str, size: float, spacing_em: float) -> float:
    return stringWidth(safe_text(text), font, size) + size * spacing_em * len(text)


def _bar(canv, x: float, y: float, width: float, height: float, fraction: float, fill) -> None:
    """A track with a filled part of `fraction` (clamped to 0..1): the fill never leaves the track."""
    canv.saveState()
    canv.setFillColor(TRACK)
    canv.roundRect(x, y, width, height, height / 2, stroke=0, fill=1)
    fraction = max(0.0, min(1.0, fraction if fraction == fraction else 0.0))
    if fraction > 0:
        filled = width * fraction
        canv.setFillColor(fill)
        canv.roundRect(x, y, filled, height, min(height / 2, filled / 2), stroke=0, fill=1)
    canv.restoreState()


def _stacked_bar(canv, x: float, y: float, width: float, height: float,
                 counts: Sequence[Tuple[str, int]], total: int) -> None:
    """The unit's components split by state (red overdue, amber upcoming, green up to date, neutral never
    sampled), clipped to a rounded track."""
    canv.saveState()
    path = canv.beginPath()
    path.roundRect(x, y, width, height, height / 2)
    canv.clipPath(path, stroke=0, fill=0)
    canv.setFillColor(TRACK)
    canv.rect(x, y, width, height, stroke=0, fill=1)
    cursor = x
    if total > 0:
        for state, count in counts:
            if count <= 0:
                continue
            segment = width * count / total
            canv.setFillColor(STATES[state].bar)
            canv.rect(cursor, y, segment, height, stroke=0, fill=1)
            cursor += segment
    canv.restoreState()


def pill_width(label: str, max_width: Optional[float] = None) -> Tuple[float, float]:
    """`(width, padding)` of a state pill: 8 px of padding each side, tighter only if the column is narrower."""
    text_w = stringWidth(safe_text(label), FONT_BOLD, SMALL)
    pad = px(8)
    if max_width is not None and text_w + 2 * pad > max_width:
        pad = max(px(3), (max_width - text_w) / 2)
    return text_w + 2 * pad, pad


def draw_pill(canv, x: float, y_center: float, state: str, max_width: Optional[float] = None) -> float:
    """A state pill (word + tint + 1 px border, fully rounded), its left edge at `x`. Returns its width."""
    style = STATES[state]
    label = safe_text(t(style.label_key))
    width, pad = pill_width(label, max_width)
    height = px(19)
    canv.saveState()
    canv.setFillColor(style.fill)
    canv.setStrokeColor(style.border)
    canv.setLineWidth(px(1))
    canv.roundRect(x, y_center - height / 2, width, height, height / 2, stroke=1, fill=1)
    canv.setFillColor(style.ink)
    canv.setFont(FONT_BOLD, SMALL)
    canv.drawString(x + pad, y_center - SMALL * 0.34, label)
    canv.restoreState()
    return width


def _hline(canv, x1: float, x2: float, y: float, ink, thickness: float = px(1)) -> None:
    canv.saveState()
    canv.setStrokeColor(ink)
    canv.setLineWidth(thickness)
    canv.line(x1, y, x2, y)
    canv.restoreState()


def _panel(canv, x: float, y: float, width: float, height: float) -> None:
    canv.saveState()
    canv.setStrokeColor(LINE_PANEL)
    canv.setLineWidth(px(1))
    canv.roundRect(x, y, width, height, px(8), stroke=1, fill=0)
    canv.restoreState()


def ratio(value: float, total: float) -> float:
    return value / total if total else 0.0


# ---------------------------------------------------------------------------
# Page 1: the summary
# ---------------------------------------------------------------------------

# Vertical metrics of the summary page, in px.
CARD_H = 100
CARD_PAD_X = 14
CARD_LINE = 14              # px of each extra label line of a card
GRID_GAP = 14
CARD_GAP = 12
PANEL_PAD_X = 16
PANEL_PAD_Y = 10
HEAD_H = 20                 # panel heading line
SUB_H = 16                  # panel subtitle line
RANK_HEAD_H = 26
RANK_ROW_H = 27
CRIT_BLOCK_H = 48
CRIT_BLOCK_GAP = 8
TOP_ROW_H = 20
NOTE_H = 16

RANK_COLS = (28, 66, 200, 64, 142)         # then Intervalo takes what is left of the panel
RANK_BAR_W, RANK_BAR_H = 80, 8
LIMIT = 10                                 # components in the ranking
TOP_LIMIT = 5                              # units in the units panel


class SummaryPage(Flowable):
    """Cards, panels and note of page 1, drawn on the canvas under the header. It fills the frame it is given
    so that the note sits at the bottom, just above the footer."""

    def __init__(self, model: FrequencyPdf):
        super().__init__()
        self.model = model
        self.card_w = (CONTENT_W - 3 * px(CARD_GAP)) / 4
        # The label shares its line with the state pill; when it does not fit beside it, it wraps. Every card
        # reserves the same number of lines so the four values stay level.
        self.label_lines = [self._label_lines_of(card) for card in model.cards]
        self.label_rows = max([len(lines) for lines in self.label_lines] or [1])

    def _label_room(self, card: CardPdf) -> float:
        pill = pill_width(t(STATES[card.state].label_key))[0]
        return self.card_w - 2 * px(CARD_PAD_X) - pill - px(8)

    def _label_lines_of(self, card: CardPdf) -> List[str]:
        """The label (upper case, letter-spaced) broken into at most two lines that fit beside the pill."""
        room = self._label_room(card)
        words, lines, current = safe_text(card.label.upper()).split(), [], ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if not current or spaced_width(candidate, FONT_BOLD, SMALL, 0.04) <= room:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
        if len(lines) > 2:                                  # never more than two: the rest is cut with an ellipsis
            lines = [lines[0], fit_one_line(" ".join(lines[1:]), room, FONT_BOLD, SMALL)]
        return lines

    def card_h(self) -> float:
        """Card height in px: the spec's 100 px with one label line, plus a line for each extra one."""
        return CARD_H + (self.label_rows - 1) * CARD_LINE

    # -- measures ---------------------------------------------------------

    def _left_h(self) -> float:
        rows = len(self.model.ranking)
        body = RANK_HEAD_H + RANK_ROW_H * rows if rows else 28
        return PANEL_PAD_Y + HEAD_H + SUB_H + 6 + body + PANEL_PAD_Y

    def _criteria_h(self) -> float:
        n = len(self.model.criteria)
        blocks = n * CRIT_BLOCK_H + max(0, n - 1) * CRIT_BLOCK_GAP
        return PANEL_PAD_Y + HEAD_H + SUB_H + 6 + blocks + PANEL_PAD_Y

    def _units_h(self) -> float:
        rows = len(self.model.top_units)
        return PANEL_PAD_Y + HEAD_H + SUB_H + 6 + TOP_ROW_H * rows + 6 + SUB_H + PANEL_PAD_Y

    def needed_height(self) -> float:
        """Height in pt of everything above the note, with the note."""
        if not self.model.units:
            grid = 64
        else:
            grid = max(self._left_h(), self._criteria_h() + GRID_GAP + self._units_h())
        return px(self.card_h() + CARD_GAP + grid + 10 + NOTE_H)

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        self.height = max(0.0, availHeight - 0.5)
        if self.needed_height() > self.height:
            raise ValueError(f"the summary page needs {self.needed_height():.0f} pt, the frame has {self.height:.0f} pt")
        return self.width, self.height

    # -- drawing ----------------------------------------------------------

    def draw(self):
        canv, model = self.canv, self.model
        top = self.height
        card_w, card_h = self.card_w, px(self.card_h())
        for index, card in enumerate(model.cards):
            self._card(canv, index * (card_w + px(CARD_GAP)), top - card_h, card_w, card_h, card, self.label_lines[index])
        grid_top = top - card_h - px(CARD_GAP)
        if not model.units:
            _text(canv, 0, grid_top - px(64), px(64), t("frequency_pdf.no_units"), FONT, BODY, SECONDARY)
        else:
            gap = px(GRID_GAP)
            left_w = (self.width - gap) * 1.55 / 2.55
            right_w = self.width - gap - left_w
            self._ranking(canv, 0, grid_top, left_w)
            right_x = left_w + gap
            self._criteria(canv, right_x, grid_top, right_w)
            self._units(canv, right_x, grid_top - px(self._criteria_h() + GRID_GAP), right_w)
        note = t("frequency_pdf.note", fecha=model.data_date)
        _text(canv, 0, 0, px(NOTE_H), note, FONT, SMALL, MUTED)

    def _card(self, canv, x, y, w, h, card: CardPdf, label_lines: Sequence[str]):
        _panel(canv, x, y, w, h)
        pad_x = px(CARD_PAD_X)
        style = STATES[card.state]
        first_line = y + h - px(8) - px(20)                     # the label's first line, and the pill's, 20 px tall
        for index, line in enumerate(label_lines):
            _spaced(canv, x + pad_x, _baseline(first_line - index * px(CARD_LINE), px(20), SMALL), line,
                    FONT_BOLD, SMALL, MUTED, 0.04)
        pill = pill_width(t(style.label_key))[0]
        draw_pill(canv, x + w - pad_x - pill, first_line + px(10), card.state)
        line_y = first_line - (self.label_rows - 1) * px(CARD_LINE)
        value_y = line_y - px(34)
        _text(canv, x + pad_x, value_y, px(34), f"{card.value:,}".replace(",", "."), FONT_BOLD, 21, INK)
        bar_y = value_y - px(4) - px(6)
        _bar(canv, x + pad_x, bar_y, w - 2 * pad_x, px(6), ratio(card.value, card.total), style.bar)
        _text(canv, x + pad_x, bar_y - px(4) - px(16), px(16), card.caption, FONT, SMALL, MUTED)

    def _heading(self, canv, x, top, width, title, subtitle) -> float:
        """Panel heading and subtitle; returns the y under them."""
        inner = x + px(PANEL_PAD_X)
        y = top - px(PANEL_PAD_Y)
        _text(canv, inner, y - px(HEAD_H), px(HEAD_H), title, FONT_BOLD, HEADING, INK)
        y -= px(HEAD_H)
        _text(canv, inner, y - px(SUB_H), px(SUB_H), fit_one_line(subtitle, width - 2 * px(PANEL_PAD_X), FONT, SMALL),
              FONT, SMALL, MUTED)
        return y - px(SUB_H) - px(6)

    def _ranking(self, canv, x, top, width):
        model = self.model
        height = px(self._left_h())
        bottom = top - height
        _panel(canv, x, bottom, width, height)
        y = self._heading(canv, x, top, width, t("frequency_pdf.ranking_title"), t("frequency_pdf.ranking_subtitle"))
        inner = x + px(PANEL_PAD_X)
        inner_w = width - 2 * px(PANEL_PAD_X)
        if not model.ranking:
            _text(canv, inner, y - px(28), px(28), t("frequency_pdf.ranking_empty"), FONT, BODY, SECONDARY)
            return
        offsets = [0]
        for w in RANK_COLS:
            offsets.append(offsets[-1] + px(w))
        # header row
        head_h = px(RANK_HEAD_H)
        canv.saveState()
        canv.setFillColor(HEAD_BG)
        canv.rect(inner, y - head_h, inner_w, head_h, stroke=0, fill=1)
        canv.restoreState()
        _hline(canv, inner, inner + inner_w, y, LINE_HEAD)
        _hline(canv, inner, inner + inner_w, y - head_h, LINE_HEAD)
        labels = ("#", t("frequency_pdf.col_unit"), t("frequency_pdf.col_component"), t("frequency_pdf.col_criticality"),
                  t("frequency_pdf.col_days_over"))
        pads = (px(6), 0, 0, 0, 0)
        for index, label in enumerate(labels):
            _text(canv, inner + offsets[index] + pads[index], y - head_h, head_h, label, FONT_BOLD, SMALL, SECONDARY)
        _text(canv, inner + inner_w - px(6), y - head_h, head_h, t("frequency_pdf.col_interval"), FONT_BOLD, SMALL,
              SECONDARY, "right")
        y -= head_h
        row_h = px(RANK_ROW_H)
        largest = max((row.days_over for row in model.ranking), default=0)
        for row in model.ranking:
            _text(canv, inner + offsets[0] + px(6), y - row_h, row_h, str(row.position), FONT, SMALL, MUTED)
            _text(canv, inner + offsets[1], y - row_h, row_h, row.unit, FONT_BOLD, SMALL, INK)
            _text(canv, inner + offsets[2], y - row_h, row_h,
                  fit_one_line(row.component, px(RANK_COLS[2] - 6), FONT, SMALL), FONT, SMALL, INK)
            _text(canv, inner + offsets[3], y - row_h, row_h, row.criticality, FONT, SMALL, SECONDARY)
            bar_w, bar_h = px(RANK_BAR_W), px(RANK_BAR_H)
            _bar(canv, inner + offsets[4], y - row_h / 2 - bar_h / 2, bar_w, bar_h,
                 ratio(row.days_over, largest), STATES[SOLICITAR].bar)
            _text(canv, inner + offsets[4] + bar_w + px(8), y - row_h, row_h, row.days_text, FONT_BOLD, SMALL, INK)
            _text(canv, inner + inner_w - px(6), y - row_h, row_h, row.interval_text, FONT, SMALL, SECONDARY, "right")
            y -= row_h
            _hline(canv, inner, inner + inner_w, y, LINE_DETAIL)

    def _criteria(self, canv, x, top, width):
        height = px(self._criteria_h())
        _panel(canv, x, top - height, width, height)
        y = self._heading(canv, x, top, width, t("frequency_pdf.criteria_title"), t("frequency_pdf.criteria_subtitle"))
        inner = x + px(PANEL_PAD_X)
        inner_w = width - 2 * px(PANEL_PAD_X)
        for level in self.model.criteria:
            line1 = y - px(18)
            right_w = line_width(level.count_text, FONT, BODY)
            _text(canv, inner + inner_w, line1, px(18), level.count_text, FONT, BODY, SECONDARY, "right")
            title = fit_one_line(level.title, inner_w - right_w - px(8), FONT_BOLD, BODY)
            _text(canv, inner, line1, px(18), title, FONT_BOLD, BODY, INK)
            bar_y = line1 - px(3) - px(8)
            _bar(canv, inner, bar_y, inner_w, px(8), level.pct / 100.0, STATES[SOLICITAR].bar)
            _text(canv, inner, bar_y - px(3) - px(16), px(16),
                  fit_one_line(level.average_text, inner_w, FONT, SMALL), FONT, SMALL, MUTED)
            y -= px(CRIT_BLOCK_H + CRIT_BLOCK_GAP)

    def _units(self, canv, x, top, width):
        height = px(self._units_h())
        _panel(canv, x, top - height, width, height)
        y = self._heading(canv, x, top, width, t("frequency_pdf.units_title"), t("frequency_pdf.units_subtitle"))
        inner = x + px(PANEL_PAD_X)
        row_h = px(TOP_ROW_H)
        for unit in self.model.top_units:
            _text(canv, inner, y - row_h, row_h, unit.unit, FONT_BOLD, BODY, INK)
            count_x = inner + px(66 + 10)
            _text(canv, count_x, y - row_h, row_h, unit.count_text, FONT, BODY, SECONDARY)
            _stacked_bar(canv, count_x + px(52 + 10), y - row_h / 2 - px(4), px(130), px(8), unit.counts, unit.total)
            y -= row_h
        y -= px(6)
        _text(canv, inner, y - px(SUB_H), px(SUB_H),
              fit_one_line(self.model.units_note, width - 2 * px(PANEL_PAD_X), FONT, SMALL), FONT, SMALL, MUTED)


# ---------------------------------------------------------------------------
# Pages 2+: the unit table
# ---------------------------------------------------------------------------

UNIT_COLS = (90, 140, 190, 330, 293)               # Unidad | Estado | Por solicitar | Más atrasado | Más reciente
DETAIL_COLS = (215, 70, 96, 44, 170, 96, 132, 62, 138)
HEADING_ROW_H = 28
UNIT_HEAD_H = 28
UNIT_ROW_H = 30
DETAIL_HEAD_H = 24
DETAIL_ROW_MIN = 24
DETAIL_LINE = 15                                   # px per wrapped line of a detail row
DETAIL_PAD_Y = 8
SLACK = 1.0                                        # pt kept free at the bottom of a frame


def _offsets(widths: Sequence[float]) -> List[float]:
    out = [0.0]
    for w in widths:
        out.append(out[-1] + px(w))
    return out


UNIT_X = _offsets(UNIT_COLS)
DETAIL_X = _offsets(DETAIL_COLS)
NAME_W = px(DETAIL_COLS[0] - 8 - 6)


def name_lines(name: str) -> List[str]:
    """The component name in the detail's first column: one line, or two when it is long."""
    return wrap_lines(name, NAME_W, FONT_BOLD, SMALL, 2)


def detail_row_height(row: DetailRowPdf) -> float:
    lines = len(name_lines(row.component))
    return px(max(DETAIL_ROW_MIN, DETAIL_PAD_Y + lines * DETAIL_LINE))


@dataclass(frozen=True)
class Item:
    """One drawable row of a table page."""
    kind: str                       # "unit" | "detail_head" | "detail"
    height: float
    unit: Optional[UnitPdf] = None
    row: Optional[DetailRowPdf] = None
    continued: bool = False


def _unit_items(unit: UnitPdf, continued: bool = False) -> List[Item]:
    return [Item("unit", px(UNIT_ROW_H), unit=unit, continued=continued), Item("detail_head", px(DETAIL_HEAD_H))]


def paginate(units: Sequence[UnitPdf], first_capacity: float, capacity: float) -> List[List[Item]]:
    """The items of each table page. `first_capacity` is what is left on the first table page after its
    heading, `capacity` a full page's (both without the unit-level header row, which every page repeats)."""
    pages: List[List[Item]] = [[]]
    free = first_capacity
    for unit in units:
        head = _unit_items(unit)
        rows = [Item("detail", detail_row_height(row), unit=unit, row=row) for row in unit.rows]
        block = sum(item.height for item in head) + sum(item.height for item in rows)
        if block <= free:
            pages[-1] += head + rows
            free -= block
            continue
        if block <= capacity and pages[-1]:                 # it fits a fresh page: it starts there
            pages.append(head + rows)
            free = capacity - block
            continue
        # Taller than a page (or than what an empty page has left): split between detail rows.
        continued = False
        pending = list(rows)
        while pending:
            head = _unit_items(unit, continued)
            head_h = sum(item.height for item in head)
            if pages[-1] and free < head_h + pending[0].height:
                pages.append([])
                free = capacity
            chunk, used = [], head_h
            while pending and used + pending[0].height <= free:
                used += pending[0].height
                chunk.append(pending.pop(0))
            if not chunk:                                    # a row taller than a page cannot happen; never loop
                row_item = pending.pop(0)
                chunk, used = [row_item], head_h + row_item.height
            pages[-1] += head + chunk
            free -= used
            if pending:
                pages.append([])
                free = capacity
                continued = True
    return [page for page in pages if page]


class TablePage(Flowable):
    """One page of the unit table: (the table heading on the first), the unit-level header row, then the items."""

    def __init__(self, model: FrequencyPdf, items: Sequence[Item], first: bool):
        super().__init__()
        self.model, self.items, self.first = model, list(items), first

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        self.height = self.used_height()
        return self.width, self.height

    def used_height(self) -> float:
        head = px(HEADING_ROW_H + 6) if self.first else 0.0
        return head + px(UNIT_HEAD_H) + sum(item.height for item in self.items)

    def draw(self):
        canv, model = self.canv, self.model
        y = self.height
        if self.first:
            y = self._heading_row(canv, y)
        y = self._unit_header(canv, y)
        for item in self.items:
            y -= item.height
            if item.kind == "unit":
                self._unit_row(canv, y, item)
            elif item.kind == "detail_head":
                self._detail_head(canv, y, item)
            else:
                self._detail_row(canv, y, item)

    # -- rows -------------------------------------------------------------

    def _heading_row(self, canv, top: float) -> float:
        model = self.model
        height = px(HEADING_ROW_H)
        y = top - height
        width = _text(canv, 0, y, height, t("frequency_pdf.table_title"), FONT_BOLD, HEADING, INK)
        chip = safe_text(t("frequency.n_unidades_m_componentes", n=len(model.units), m=model.n_components))
        chip_w = stringWidth(chip, FONT_BOLD, SMALL) + px(20)
        chip_h = px(20)
        cx = width + px(10)
        canv.saveState()
        canv.setFillColor(HEAD_BG)
        canv.setStrokeColor(DETAIL_EDGE)
        canv.setLineWidth(px(1))
        canv.roundRect(cx, y + (height - chip_h) / 2, chip_w, chip_h, chip_h / 2, stroke=1, fill=1)
        canv.restoreState()
        _text(canv, cx + px(10), y, height, chip, FONT_BOLD, SMALL, INK)
        _text(canv, CONTENT_W, y, height, t("frequency.ordenado_por_urgencia"), FONT, SMALL, MUTED, "right")
        return y - px(6)

    def _unit_header(self, canv, top: float) -> float:
        height = px(UNIT_HEAD_H)
        y = top - height
        canv.saveState()
        canv.setFillColor(HEAD_BG)
        canv.rect(0, y, CONTENT_W, height, stroke=0, fill=1)
        canv.restoreState()
        _hline(canv, 0, CONTENT_W, top, LINE_HEAD)
        _hline(canv, 0, CONTENT_W, y, LINE_HEAD)
        labels = (t("frequency_pdf.col_unit"), t("frequency_pdf.col_state"), t("frequency_pdf.col_pending"),
                  t("frequency_pdf.col_most_overdue"), t("frequency_pdf.col_latest"))
        for index, label in enumerate(labels):
            pad = px(8) if index == 0 else 0
            _text(canv, UNIT_X[index] + pad, y, height, label, FONT_BOLD, SMALL, SECONDARY)
        return y

    def _unit_row(self, canv, y: float, item: Item):
        unit, height = item.unit, item.height
        name = unit.unit + (f" {t('frequency_pdf.continued')}" if item.continued else "")
        _text(canv, UNIT_X[0] + px(8), y, height, name, FONT_BOLD, BODY, INK)
        draw_pill(canv, UNIT_X[1], y + height / 2, unit.state, px(UNIT_COLS[1] - 6))
        count_w = _text(canv, UNIT_X[2], y, height, unit.count_text, FONT_BOLD, BODY, INK)
        _stacked_bar(canv, UNIT_X[2] + count_w + px(8), y + height / 2 - px(4), px(110), px(8), unit.counts, unit.total)
        self._fitted(canv, UNIT_X[3], y, height, unit.late_text, px(UNIT_COLS[3] - 8), SECONDARY if unit.late_text != "—" else PLACEHOLDER)
        self._fitted(canv, UNIT_X[4], y, height, unit.latest_text, px(UNIT_COLS[4] - 8), INK if unit.latest_text != "—" else PLACEHOLDER)
        _hline(canv, 0, CONTENT_W, y, LINE_ROW)

    def _fitted(self, canv, x, y, height, text, width, ink):
        """A line at 13 px; at 12 px if it does not fit; cut with an ellipsis as the last resort."""
        for size in (BODY, SMALL):
            if line_width(text, FONT, size) <= width:
                _text(canv, x, y, height, text, FONT, size, ink)
                return
        _text(canv, x, y, height, fit_one_line(text, width, FONT, SMALL), FONT, SMALL, ink)

    def _detail_background(self, canv, y: float, height: float):
        x = MARGIN_DETAIL
        canv.saveState()
        canv.setFillColor(DETAIL_BG)
        canv.rect(x, y, CONTENT_W - x, height, stroke=0, fill=1)
        canv.setFillColor(DETAIL_EDGE)
        canv.rect(x, y, px(2), height, stroke=0, fill=1)
        canv.restoreState()

    def _detail_head(self, canv, y: float, item: Item):
        height = item.height
        self._detail_background(canv, y, height)
        base = MARGIN_DETAIL
        labels = (t("frequency_pdf.col_component"), t("frequency_pdf.col_criticality"), t("frequency_pdf.col_last_sample"),
                  t("frequency_pdf.col_days"), t("frequency_pdf.col_interval_used"), t("frequency_pdf.col_due_date"),
                  t("frequency_pdf.col_due"), t("frequency_pdf.col_average"), t("frequency_pdf.col_state"))
        for index, label in enumerate(labels):
            if index == 3:
                _text(canv, base + DETAIL_X[4] - px(6), y, height, label, FONT_BOLD, SMALL, SECONDARY, "right")
            else:
                pad = px(8) if index == 0 else 0
                _text(canv, base + DETAIL_X[index] + pad, y, height, label, FONT_BOLD, SMALL, SECONDARY)
        _hline(canv, base, CONTENT_W, y, LINE_ROW)

    def _detail_row(self, canv, y: float, item: Item):
        row, height = item.row, item.height
        self._detail_background(canv, y, height)
        base = MARGIN_DETAIL
        mid = y + height / 2
        lines = name_lines(row.component)
        lead = SMALL * 1.2
        first = mid + (len(lines) - 1) * lead / 2 - SMALL * 0.34
        for index, line in enumerate(lines):
            draw_line(canv, base + DETAIL_X[0] + px(8), first - index * lead, line, FONT_BOLD, SMALL, INK)
        _text(canv, base + DETAIL_X[1], y, height, row.criticality, FONT, SMALL, SECONDARY)
        self._plain(canv, base + DETAIL_X[2], y, height, row.last_sample)
        self._plain(canv, base + DETAIL_X[4] - px(6), y, height, row.days, "right")
        if row.pct is None:
            self._plain(canv, base + DETAIL_X[4], y, height, "—")
        else:
            _bar(canv, base + DETAIL_X[4], mid - px(4), px(110), px(8), row.pct / 100.0, STATES[row.state].bar)
            _text(canv, base + DETAIL_X[4] + px(110 + 8), y, height, row.pct_text, FONT_BOLD, SMALL, INK)
        self._plain(canv, base + DETAIL_X[5], y, height, row.due_date)
        self._plain(canv, base + DETAIL_X[6], y, height, row.due_text)
        self._plain(canv, base + DETAIL_X[7], y, height, row.average)
        draw_pill(canv, base + DETAIL_X[8], mid, row.state, px(DETAIL_COLS[8] - 4))
        _hline(canv, base, CONTENT_W, y, LINE_DETAIL)

    def _plain(self, canv, x, y, height, text, align="left"):
        _text(canv, x, y, height, text, FONT, SMALL, PLACEHOLDER if text == "—" else SECONDARY, align)


# ---------------------------------------------------------------------------
# Header and document
# ---------------------------------------------------------------------------


class SpacedLine(Flowable):
    """One line of letter-spaced text (the small label above the title)."""

    def __init__(self, text: str, font: str, size: float, ink, spacing_em: float):
        super().__init__()
        self.text, self.font, self.size, self.ink, self.spacing_em = safe_text(text), font, size, ink, spacing_em

    def wrap(self, availWidth, availHeight):
        self.width = stringWidth(self.text, self.font, self.size) + self.size * self.spacing_em * len(self.text)
        self.height = self.size * 1.3
        return self.width, self.height

    def draw(self):
        _spaced(self.canv, 0, self.size * 0.3, self.text, self.font, self.size, self.ink, self.spacing_em)


_TITLE_STYLE = ParagraphStyle("freq_pdf_title", fontName=FONT_BOLD, fontSize=19.5, leading=23, textColor=INK)
_SUBTITLE_STYLE = ParagraphStyle("freq_pdf_subtitle", fontName=FONT, fontSize=BODY, leading=13.5, textColor=SECONDARY)


def _subtitle(parts: Sequence[Tuple[str, str]]) -> Paragraph:
    """"**Cliente:** EMIN · **Flota:** Camion · ...": labels in bold."""
    bold = f"<font name='{FONT_BOLD}' color='#1A1D21'>"
    return Paragraph(" · ".join(f"{bold}{escape(safe_text(label))}</font> {escape(safe_text(value))}"
                                for label, value in parts), _SUBTITLE_STYLE)


def _title_block(preview: bool):
    title = t("frequency_pdf.title")
    paragraph = Paragraph(escape(safe_text(title)), _TITLE_STYLE)
    if not preview:
        return paragraph
    tag = Tag(t("frequency_pdf.preview").upper(), _c("#5B3FA8"), _c("#F1ECFB"), _c("#C9BDEB"))
    width = stringWidth(safe_text(title), FONT_BOLD, 19.5) + 6
    block = Table([[paragraph, tag]], colWidths=[width, tag.width + 10], hAlign="LEFT")
    block.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (0, 0), 0), ("LEFTPADDING", (1, 0), (1, 0), 10),
        ("RIGHTPADDING", (1, 0), (1, 0), 0), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return block


def build_story(model: FrequencyPdf) -> list:
    eyebrow = SpacedLine(t("frequency_pdf.eyebrow").upper(), FONT_BOLD, SMALL, MUTED, 0.08)
    header = build_header(eyebrow, _title_block(model.preview), _subtitle(model.subtitle), model.logos, CONTENT_W,
                          gap_eyebrow=px(2), gap_title=px(4))
    story: list = [header, Spacer(1, px(8)), Rule(CONTENT_W, LINE_PANEL, px(1)), Spacer(1, px(10)), SummaryPage(model)]
    if model.units:
        heading = px(HEADING_ROW_H + 6)
        # one unit-level header row per page is part of every page's height
        capacity = LATER_FRAME_H - px(UNIT_HEAD_H) - SLACK
        pages = paginate(model.units, capacity - heading, capacity)
        for index, items in enumerate(pages):
            story += [PageBreak(), TablePage(model, items, first=index == 0)]
    return story


def furniture_for(model: FrequencyPdf) -> PageFurniture:
    return PageFurniture(
        eyebrow=t("frequency_pdf.eyebrow"),
        running_title=t("frequency_pdf.running_title", flota=model.fleet_title),
        running_right=t("frequency_pdf.running_right", client=model.client, date=model.data_date),
        footer_left=t("frequency_pdf.footer_left", flota=model.fleet_title, date=model.data_date),
        generated_on=model.generated_on,
        doc_title=t("frequency_pdf.doc_title", flota=model.fleet_title),
        footer_center=t("frequency_pdf.footer_preview") if model.preview else "",
        running_title_size=15.0,
    )


def render_frequency_pdf(model: FrequencyPdf, *, compress: bool = True) -> bytes:
    """The PDF bytes for `model`. Nothing is written anywhere: a failure raises and no file exists."""
    return render_landscape_pdf(build_story(model), furniture_for(model), compress=compress)

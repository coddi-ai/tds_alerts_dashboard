"""Page furniture of the A4 landscape PDFs built after the fleet summary (Cumplimiento de Laboratorio and
Análisis por Componente): geometry, text styles, the running header of pages 2+, the footer with
"Página X de Y" and the document assembly.

What is NOT here: the first-page header. Every PDF opens with `pdf_common.build_header` (title block + the
client and Coddi logos), so a change to the logo slot applies to all of them.

Rules the furniture follows (requirements 3-5):
  * page 1 has the header with both logos; later pages a compact running header (label, title and
    "{Cliente} · {date or range}") without logos;
  * every page has the footer: "document · scope · date" on the left (two lines at most), and
    "Generado {YYYY-MM-DD} · Página X de Y" on the right;
  * nothing under 9 pt (12 px); fonts and number formatting are the oil PDF's (Helvetica, "1.234,5").
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import BaseDocTemplate, Flowable, Frame, NextPageTemplate, PageTemplate, Paragraph

from dashboard.components.oil_report_pdf import FONT, FONT_BOLD, INK, MUTED, RULE, fit_one_line, safe_text, wrap_lines
from src.i18n import t

PX = 0.75                               # 1 px = 0.75 pt (96 dpi)
PAGE_W, PAGE_H = landscape(A4)
MARGIN_X = 40 * PX
MARGIN_TOP = 24.0
MARGIN_BOTTOM = 50.0
CONTENT_W = PAGE_W - 2 * MARGIN_X
RUNNING_HEADER_H = 34.0
FIRST_FRAME_H = PAGE_H - MARGIN_TOP - MARGIN_BOTTOM
LATER_FRAME_H = FIRST_FRAME_H - RUNNING_HEADER_H

MIN_FONT = 9.0                          # 12 px: nothing in the PDF is smaller
BASE = 9.5
HEAD_INK = colors.HexColor("#374151")
BODY_INK = colors.HexColor("#374151")
CARD_BORDER = colors.HexColor("#d6dce8")
TRACK = colors.HexColor("#e5e7eb")


def _style(name: str, **kwargs) -> ParagraphStyle:
    base = dict(fontName=FONT, fontSize=BASE, leading=12, textColor=INK, alignment=TA_LEFT)
    base.update(kwargs)
    return ParagraphStyle(name, **base)


STYLES = {
    "eyebrow": _style("pg_eyebrow", fontSize=MIN_FONT, leading=11, fontName=FONT_BOLD, textColor=MUTED),
    "title": _style("pg_title", fontSize=21, leading=24, fontName=FONT_BOLD),
    "subtitle": _style("pg_subtitle", fontSize=BASE, leading=12, textColor=BODY_INK),
    "section": _style("pg_section", fontName=FONT_BOLD, fontSize=11.5, leading=14),
    "note": _style("pg_note", fontSize=MIN_FONT, leading=12, textColor=MUTED),
    "body": _style("pg_body", fontSize=BASE, leading=13, textColor=BODY_INK),
    "head_center": _style("pg_head_center", fontSize=MIN_FONT, leading=11, fontName=FONT_BOLD, textColor=HEAD_INK,
                          alignment=TA_CENTER),
}


def p(text, style: str = "body") -> Paragraph:
    """A paragraph of plain text (escaped; the standard fonts' alphabet only)."""
    return Paragraph(escape(safe_text(text)), STYLES[style])


def labelled_subtitle(parts: Sequence[Tuple[str, str]]) -> Paragraph:
    """"**Label:** value · **Label:** value": the subtitle under the title. A part whose label is empty is
    plain text."""
    def one(label: str, value: str) -> str:
        value_markup = escape(safe_text(value))
        if not label:
            return value_markup
        return f"<font name='{FONT_BOLD}' color='#111827'>{escape(safe_text(label))}</font> {value_markup}"

    return Paragraph(" · ".join(one(label, value) for label, value in parts if value or label), STYLES["subtitle"])


# ---------------------------------------------------------------------------
# Arrows. Helvetica (the standard PDF font) has no arrow glyph, so "→" is drawn as a vector in front of the
# text that follows it; every text drawn on the canvas goes through `draw_line` to get them.
# ---------------------------------------------------------------------------

ARROW = "→"
ARROW_FACTOR = 1.05                     # the arrow's width as a multiple of the font size


def arrow_width(size: float) -> float:
    return size * ARROW_FACTOR


def line_width(text: str, font: str, size: float) -> float:
    """Width of `text` in points, an arrow counting as drawn by `draw_arrow`."""
    parts = str(text).split(ARROW)
    return sum(stringWidth(safe_text(part), font, size) for part in parts) + (len(parts) - 1) * arrow_width(size)


def draw_arrow(canv, x: float, y: float, size: float, ink, direction: str = "right", *, weight: float = 0.9):
    """A drawn arrow whose box is `arrow_width(size)` wide and `size` tall, its baseline at `y`.
    `direction` is "right", "up" or "down"."""
    w = arrow_width(size)
    cx, cy = x + w / 2, y + size * 0.32
    half = w * 0.42
    head = size * 0.34
    canv.saveState()
    canv.setStrokeColor(ink)
    canv.setFillColor(ink)
    canv.setLineWidth(weight)
    canv.setLineCap(1)
    if direction == "right":
        canv.line(cx - half, cy, cx + half - head * 0.6, cy)
        tip = (cx + half, cy)
        base = [(cx + half - head, cy + head * 0.78), (cx + half - head, cy - head * 0.78)]
    elif direction == "up":
        canv.line(cx, cy - half * 0.9, cx, cy + half * 0.9 - head * 0.6)
        tip = (cx, cy + half * 0.9)
        base = [(cx - head * 0.78, cy + half * 0.9 - head), (cx + head * 0.78, cy + half * 0.9 - head)]
    else:
        canv.line(cx, cy + half * 0.9, cx, cy - half * 0.9 + head * 0.6)
        tip = (cx, cy - half * 0.9)
        base = [(cx - head * 0.78, cy - half * 0.9 + head), (cx + head * 0.78, cy - half * 0.9 + head)]
    path = canv.beginPath()
    path.moveTo(*tip)
    path.lineTo(*base[0])
    path.lineTo(*base[1])
    path.close()
    canv.drawPath(path, stroke=0, fill=1)
    canv.restoreState()


def draw_line(canv, x: float, y: float, text: str, font: str, size: float, ink, align: str = "left") -> float:
    """Draw one line of text (arrows included) with its baseline at `y`; `align` is "left", "right" or
    "center" about `x`. Returns the width drawn."""
    width = line_width(text, font, size)
    if align == "right":
        x -= width
    elif align == "center":
        x -= width / 2
    canv.saveState()
    canv.setFont(font, size)
    canv.setFillColor(ink)
    for index, part in enumerate(str(text).split(ARROW)):
        if index:
            draw_arrow(canv, x, y - size * 0.05, size, ink)
            x += arrow_width(size)
        canv.drawString(x, y, safe_text(part))
        x += stringWidth(safe_text(part), font, size)
    canv.restoreState()
    return width


class RichLine(Flowable):
    """One line of `(text, bold)` runs, arrows drawn; for a subtitle that holds a range ("a → b").
    `fits(width)` says whether it needs no wrapping."""

    def __init__(self, runs: Sequence[Tuple[str, bool]], size: float = BASE):
        super().__init__()
        self.runs, self.size = [(str(text), bool(bold)) for text, bold in runs], size

    def natural_width(self) -> float:
        return sum(line_width(text, FONT_BOLD if bold else FONT, self.size) for text, bold in self.runs)

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, 12.0
        return self.width, self.height

    def draw(self):
        x = 0.0
        for text, bold in self.runs:
            font = FONT_BOLD if bold else FONT
            x += draw_line(self.canv, x, 2.5, text, font, self.size, colors.HexColor("#111827") if bold else BODY_INK)


def labelled_runs(parts: Sequence[Tuple[str, str]]) -> List[Tuple[str, bool]]:
    """The runs of "**Label** value · **Label** value" (a part with no label is plain text)."""
    runs: List[Tuple[str, bool]] = []
    for index, (label, value) in enumerate(part for part in parts if part[0] or part[1]):
        if index:
            runs.append((" · ", False))
        if label:
            runs.append((label, True))
            runs.append((" " + value, False))
        else:
            runs.append((value, False))
    return runs


def subtitle_flowable(parts: Sequence[Tuple[str, str]], width: float) -> Flowable:
    """The subtitle: one drawn line (with arrows) when it fits `width`, else a wrapped paragraph in which an
    arrow is written "->" (the standard font has none)."""
    line = RichLine(labelled_runs(parts))
    return line if line.natural_width() <= width else labelled_subtitle(parts)


class Rule(Flowable):
    """A thin horizontal rule across the frame."""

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


class Tag(Flowable):
    """A small pill next to the title ("VISTA PREVIA", "Criticidad del componente: Crítico"): text on a
    tint with a thin border of the text's own color."""
    HEIGHT = 15.0

    def __init__(self, text: str, ink, fill, border, *, bold: bool = True):
        super().__init__()
        self.text, self.ink, self.fill, self.border, self.bold = safe_text(text), ink, fill, border, bold
        self.font = FONT_BOLD if bold else FONT
        self.width = stringWidth(self.text, self.font, MIN_FONT) + 16
        self.height = self.HEIGHT

    def wrap(self, availWidth, availHeight):
        return self.width, self.height

    def draw(self):
        canv = self.canv
        canv.saveState()
        canv.setFillColor(self.fill)
        canv.setStrokeColor(self.border)
        canv.setLineWidth(0.8)
        canv.roundRect(0, 0, self.width, self.height, self.height / 2, stroke=1, fill=1)
        canv.setFillColor(self.ink)
        canv.setFont(self.font, MIN_FONT)
        canv.drawString(8, self.height / 2 - MIN_FONT * 0.34, self.text)
        canv.restoreState()


# ---------------------------------------------------------------------------
# The document
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PageFurniture:
    """Text of the running header and the footer, resolved by the caller (nothing is computed here)."""
    eyebrow: str                # "ANÁLISIS POR COMPONENTE": the label of the running header
    running_title: str          # "Análisis de Motor · Dozer"
    running_right: str          # "{Cliente} · Datos al 2026-11-28" or "{Cliente} · {start} → {end}"
    footer_left: str            # "document · scope · date"
    generated_on: str           # YYYY-MM-DD
    doc_title: str = ""
    footer_center: str = ""     # centred between the left and right texts ("Vista en desarrollo: ..."); "" = none
    running_title_size: float = 14.0    # pt of the running header's title


class _FurnitureCanvas(pdfcanvas.Canvas):
    """Canvas that draws the footer of every page once the page count is known ("Página X de Y")."""

    def __init__(self, *args, furniture: Optional[PageFurniture] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.furniture = furniture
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
        furniture = self.furniture
        if furniture is None:
            return
        right = safe_text(t("pdf_page.footer_right", date=furniture.generated_on, page=page, total=total))
        right_w = stringWidth(right, FONT, MIN_FONT)
        left_room = CONTENT_W - right_w - 16
        center = safe_text(furniture.footer_center)
        if center:                                      # the left text may not run into the centred one
            left_room = min(left_room, PAGE_W / 2 - line_width(center, FONT, MIN_FONT) / 2 - 12 - MARGIN_X)
        if line_width(furniture.footer_left, FONT, MIN_FONT) <= left_room:
            left_lines = [furniture.footer_left]
        else:                                           # two lines at most; a long text loses its drawn arrows
            left_lines = wrap_lines(furniture.footer_left, left_room, FONT, MIN_FONT, 2)
        self.saveState()
        self.setStrokeColor(RULE)
        self.setLineWidth(0.6)
        self.line(MARGIN_X, 46, PAGE_W - MARGIN_X, 46)
        for index, line in enumerate(left_lines):
            draw_line(self, MARGIN_X, 33 - index * 11, line, FONT, MIN_FONT, MUTED)
        if center:
            draw_line(self, PAGE_W / 2, 33, center, FONT, MIN_FONT, MUTED, "center")
        self.setFillColor(MUTED)
        self.setFont(FONT, MIN_FONT)
        self.drawRightString(PAGE_W - MARGIN_X, 33, right)
        self.restoreState()


def draw_running_header(canv, furniture: PageFurniture):
    """Pages 2+: the label and the title on the left, "{Cliente} · {date or range}" on the right, a rule below."""
    top = PAGE_H - MARGIN_TOP
    right = furniture.running_right
    right_w = line_width(right, FONT, MIN_FONT)
    label = safe_text(furniture.eyebrow.upper())
    label_w = stringWidth(label, FONT_BOLD, MIN_FONT)
    size = furniture.running_title_size
    title = fit_one_line(furniture.running_title, CONTENT_W - right_w - label_w - 40, FONT_BOLD, size)
    canv.saveState()
    canv.setFont(FONT_BOLD, MIN_FONT)
    canv.setFillColor(MUTED)
    canv.drawString(MARGIN_X, top - 16, label)
    canv.setFont(FONT_BOLD, size)
    canv.setFillColor(INK)
    canv.drawString(MARGIN_X + label_w + 10, top - 17, safe_text(title))
    draw_line(canv, PAGE_W - MARGIN_X, top - 16, right, FONT, MIN_FONT, MUTED, "right")
    canv.setStrokeColor(RULE)
    canv.setLineWidth(0.8)
    canv.line(MARGIN_X, top - 25, PAGE_W - MARGIN_X, top - 25)
    canv.restoreState()


def render_landscape_pdf(story: list, furniture: PageFurniture, *, compress: bool = True) -> bytes:
    """Build the A4 landscape document: `story` starts under the first-page header it carries itself;
    the pages after the first get the running header; every page gets the footer."""
    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer, pagesize=landscape(A4), leftMargin=MARGIN_X, rightMargin=MARGIN_X,
        topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
        title=safe_text(furniture.doc_title or furniture.running_title), author="",
        pageCompression=1 if compress else 0,
    )
    first = Frame(MARGIN_X, MARGIN_BOTTOM, CONTENT_W, FIRST_FRAME_H,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="first")
    later = Frame(MARGIN_X, MARGIN_BOTTOM, CONTENT_W, LATER_FRAME_H,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="later")
    doc.addPageTemplates([
        PageTemplate(id="first", frames=[first]),
        PageTemplate(id="later", frames=[later], onPage=lambda canv, _doc: draw_running_header(canv, furniture)),
    ])

    def make_canvas(*args, **kwargs):
        return _FurnitureCanvas(*args, furniture=furniture, **kwargs)

    doc.build([NextPageTemplate("later"), *story], canvasmaker=make_canvas)
    return buffer.getvalue()

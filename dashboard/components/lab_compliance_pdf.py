"""PDF of Monitoreo > Aceite > Cumplimiento de Laboratorio, A4 landscape.

This module only draws. Everything it prints arrives already resolved in a `LabCompliancePdf`
(dashboard/callbacks/lab_compliance_pdf_callbacks.py builds it from the same frame, period rule, KPI
averages, weekly grouping, unit ranking and threshold the tab reads), so no figure is recomputed here.

Page flow: header (shared `build_header`, with the client and Coddi logos) -> two KPI cards -> the weekly
chart -> the per-unit chart. It is meant to be one page; a chart that does not fit moves to the next page
whole (a chart is one flowable, it never splits).

Rules the drawing follows:
  * weekly chart: one group of two bars per week (Tiempo de tránsito dark blue, Tiempo de laboratorio a
    lighter violet with a darker outline, so they also differ in lightness), a dashed threshold line named in
    the legend, a value label (one decimal) ONLY on bars above the threshold, a tick per week and the month
    ("jun 2026") at the first week of each month; more than `WEEKS_PER_CHART` weeks are cut into consecutive
    charts that share the Y scale;
  * unit chart: a value on every bar, names written bottom to top in at most two lines of 100 px (cut with
    "…" and listed in full under the chart when any is cut); more than `UNITS_SINGLE_CHART_MAX` units are cut
    into charts of `UNITS_PER_CHART` that share the Y scale;
  * the Y axis runs from 0 to the next even number at or above the largest value and the threshold, with a
    tick every 2 days (a taller scale widens the step so the numbers never collide);
  * nothing under 9 pt (12 px); numbers "2.549" / "2,8" as in the oil PDF; both series and the threshold are
    told apart without color (lightness, outline, position, dashes, legend words).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import List, Optional, Sequence, Tuple

from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Flowable, Paragraph, Spacer

from dashboard.components.oil_report_pdf import (
    FONT,
    FONT_BOLD,
    INK,
    MUTED,
    fit_one_line,
    format_number,
    safe_text,
    wrap_lines,
)
from dashboard.components.pdf_common import NO_LOGOS, PdfLogos, build_header
from dashboard.components.pdf_page import (
    BODY_INK,
    CARD_BORDER,
    CONTENT_W,
    MIN_FONT,
    PageFurniture,
    Rule,
    STYLES,
    p,
    render_landscape_pdf,
    subtitle_flowable,
)
from src.i18n import current_language, t

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

WEEKS_PER_CHART = 52                    # more weeks: consecutive charts of at most this many
UNITS_SINGLE_CHART_MAX = 30             # up to this many units: one chart
UNITS_PER_CHART = 20                    # more: charts of this many units
NAME_LINE_W = 100 * 0.75                # a unit name line is at most 100 px
NAME_MAX_LINES = 2
MAX_SLOT_W = 48.0                       # a week never gets a wider slot than this (few weeks stay readable)

TRANSIT_FILL = colors.HexColor("#1E4FBF")           # dark blue
LAB_FILL = colors.HexColor("#B9A8F2")               # lighter violet: far from the blue in grayscale
LAB_OUTLINE = colors.HexColor("#6A52C7")
THRESHOLD_INK = colors.HexColor("#C0392B")
GRID = colors.HexColor("#e6e9ef")
AXIS = colors.HexColor("#94a3b8")

CARD_H = 46.0
CARD_GAP = 12.0

MONTHS = {
    "es": ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"),
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
}


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LabWeek:
    """One week of the weekly chart: its Monday and the averages (days). Without the transit / lab split
    `transit` holds the diagnostic time and `lab` is None."""
    start: date
    transit: Optional[float]
    lab: Optional[float] = None


@dataclass(frozen=True)
class LabUnit:
    unit: str
    days: float


@dataclass(frozen=True)
class LabCompliancePdf:
    client: str                         # as shown ("EMIN"); the PDF's own wording never adds a placeholder
    start: str                          # ISO, first day of the period (fecha de reporte)
    end: str
    samples: int
    split: bool                         # transit / lab split, or only the diagnostic time
    transit_avg: Optional[float]        # first card: transit (or diagnostic) average, days
    lab_avg: Optional[float]            # second card: lab average (None without the split)
    threshold: float
    weeks: Tuple[LabWeek, ...]          # oldest first, only weeks with reports
    units: Tuple[LabUnit, ...]          # biggest delay first, already cut to the platform's limit
    units_total: int                    # units with a value, before the cut
    generated_on: str
    logos: PdfLogos = NO_LOGOS


# ---------------------------------------------------------------------------
# Scales and chunks (pure, tested on their own)
# ---------------------------------------------------------------------------


def axis_scale(values: Sequence[float], threshold: float, max_intervals: int) -> Tuple[float, float]:
    """`(top, step)` of a days axis: from 0 to the next even number at or above the largest value and the
    threshold, a tick every 2 days. When that would put more than `max_intervals` intervals on the axis the
    step grows by multiples of 2 (the top is then a multiple of the step) so the numbers stay readable."""
    largest = max([float(v) for v in values if v is not None and not math.isnan(float(v))] + [float(threshold), 0.0])
    top = max(2.0, 2.0 * math.ceil(largest / 2.0 - 1e-9))
    step = 2.0
    while top / step > max_intervals:
        step += 2.0
    return step * math.ceil(top / step - 1e-9), step


def week_slots(weeks: Sequence[LabWeek]) -> List[Tuple[date, Optional[LabWeek]]]:
    """`[(monday, week or None)]` for every week from the first to the last one with reports."""
    if not weeks:
        return []
    by_start = {w.start: w for w in weeks}
    first, last = min(by_start), max(by_start)
    return [(first + timedelta(days=7 * i), by_start.get(first + timedelta(days=7 * i)))
            for i in range(((last - first).days // 7) + 1)]


def chunks(items: Sequence, size: int) -> List[list]:
    """Consecutive slices of at most `size` items."""
    return [list(items[i:i + size]) for i in range(0, len(items), size)] or [[]]


def unit_chunks(units: Sequence[LabUnit]) -> List[List[LabUnit]]:
    """One chart up to `UNITS_SINGLE_CHART_MAX` units; more are split into charts of `UNITS_PER_CHART`."""
    return [list(units)] if len(units) <= UNITS_SINGLE_CHART_MAX else chunks(units, UNITS_PER_CHART)


def month_label(day: date) -> str:
    months = MONTHS.get(current_language(), MONTHS["es"])
    return f"{months[day.month - 1]} {day.year}"


def month_marks(slots: Sequence[date]) -> List[int]:
    """Indexes of the weeks that carry a month label: the first week of each month (the first one drawn
    always does)."""
    marks, previous = [], None
    for index, day in enumerate(slots):
        key = (day.year, day.month)
        if key != previous:
            marks.append(index)
            previous = key
    return marks


def visible_month_marks(marks: Sequence[int], widths: Sequence[float], slot_w: float, gap: float = 4.0) -> List[int]:
    """The month labels that can be written: each starts at its week's tick and runs right. When the next
    month begins before a label ends, the later month wins (a month seen for one week gives way to the next)."""
    kept: List[int] = []
    kept_w: List[float] = []
    for index, width in zip(marks, widths):
        while kept and kept[-1] * slot_w + kept_w[-1] + gap > index * slot_w:
            kept.pop()
            kept_w.pop()
        kept.append(index)
        kept_w.append(width)
    return kept


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------

LEFT_AXIS_W = 40.0                      # room for the Y labels and the rotated axis title
RIGHT_PAD = 6.0
HEADING_H = 15.0
LEGEND_H = 15.0
HEADROOM = 12.0                         # between the heading / legend row and the top of the plot: room for a value label


def _text(canv, x: float, y: float, text: str, font: str = FONT, size: float = MIN_FONT, ink=INK, align: str = "left"):
    canv.saveState()
    canv.setFont(font, size)
    canv.setFillColor(ink)
    text = safe_text(text)
    if align == "right":
        canv.drawRightString(x, y, text)
    elif align == "center":
        canv.drawCentredString(x, y, text)
    else:
        canv.drawString(x, y, text)
    canv.restoreState()


def _dashed_line(canv, x1: float, x2: float, y: float, ink=THRESHOLD_INK, width: float = 1.3):
    canv.saveState()
    canv.setStrokeColor(ink)
    canv.setLineWidth(width)
    canv.setDash(4, 3)
    canv.line(x1, y, x2, y)
    canv.restoreState()


def _legend_width(entries: Sequence[tuple]) -> float:
    """Width `_legend_runs` takes for these entries (the trailing gap included)."""
    total = 0.0
    for entry in entries:
        total += {"swatch": 9 + 4, "dash": 18 + 4}.get(entry[0], 0) + stringWidth(safe_text(entry[-1]), FONT, MIN_FONT) + 16
    return total


def _legend_runs(canv, x: float, y: float, entries: Sequence[tuple]) -> float:
    """Draw legend entries left to right: ("swatch", fill, outline) / ("dash",) + text. Returns the end x."""
    for entry in entries:
        kind, text = entry[0], entry[-1]
        if kind == "swatch":
            canv.saveState()
            canv.setFillColor(entry[1])
            if entry[2] is not None:
                canv.setStrokeColor(entry[2])
                canv.setLineWidth(0.7)
            canv.rect(x, y - 3, 9, 9, stroke=1 if entry[2] is not None else 0, fill=1)
            canv.restoreState()
            x += 9 + 4
        elif kind == "dash":
            _dashed_line(canv, x, x + 18, y + 1.5, width=1.4)
            x += 18 + 4
        _text(canv, x, y - 0.5, text, FONT, MIN_FONT, BODY_INK)
        x += stringWidth(safe_text(text), FONT, MIN_FONT) + 16
    return x


class Heading(Flowable):
    """A chart's title (bold) with, optionally, a muted note after it on the same line."""

    def __init__(self, title: str, note: Optional[str] = None):
        super().__init__()
        self.title, self.note = title, note

    def wrap(self, availWidth, availHeight):
        self.width, self.height = availWidth, HEADING_H
        return self.width, self.height

    def draw(self):
        _text(self.canv, 0, 3, self.title, FONT_BOLD, 11.5, INK)
        if self.note:
            _text(self.canv, stringWidth(safe_text(self.title), FONT_BOLD, 11.5) + 10, 3, self.note, FONT, MIN_FONT, MUTED)


# ---------------------------------------------------------------------------
# KPI cards
# ---------------------------------------------------------------------------


class KpiCards(Flowable):
    """The two cards: label and caption on the left, the big value on the right."""

    def __init__(self, cards: Sequence[Tuple[str, str, str]], width: float):
        super().__init__()
        self.cards, self.avail = list(cards), width

    def wrap(self, availWidth, availHeight):
        self.width, self.height = self.avail, CARD_H
        return self.width, self.height

    def draw(self):
        canv = self.canv
        card_w = (self.width - CARD_GAP * (len(self.cards) - 1)) / max(len(self.cards), 1)
        for index, (label, value, caption) in enumerate(self.cards):
            x = index * (card_w + CARD_GAP)
            canv.saveState()
            canv.setStrokeColor(CARD_BORDER)
            canv.setFillColor(colors.white)
            canv.setLineWidth(0.9)
            canv.roundRect(x, 0, card_w, CARD_H, 6, stroke=1, fill=1)
            canv.restoreState()
            value_w = stringWidth(safe_text(value), FONT_BOLD, 26)
            room = card_w - value_w - 36
            _text(canv, x + 14, CARD_H - 17, fit_one_line(label.upper(), room, FONT_BOLD, MIN_FONT), FONT_BOLD, MIN_FONT, BODY_INK)
            if caption:
                _text(canv, x + 14, 11, fit_one_line(caption, room, FONT, MIN_FONT), FONT, MIN_FONT, MUTED)
            _text(canv, x + card_w - 14, CARD_H / 2 - 9, value, FONT_BOLD, 26, INK, align="right")


# ---------------------------------------------------------------------------
# Weekly chart
# ---------------------------------------------------------------------------


class WeeklyChart(Flowable):
    """One chart of the weekly comparison (a slice of at most `WEEKS_PER_CHART` weeks)."""

    PLOT_H = 92.0
    FOOT_H = 32.0                               # ticks, month labels, axis title

    def __init__(self, slots: Sequence[Tuple[date, Optional[LabWeek]]], *, with_lab: bool, threshold: float, top: float,
                 step: float, slot_w: float, title: Optional[str], legend: Sequence[tuple], y_title: str, x_title: str):
        super().__init__()
        self.slots, self.with_lab, self.threshold = list(slots), with_lab, threshold
        self.top, self.step, self.slot_w = top, step, slot_w
        self.title, self.legend, self.y_title, self.x_title = title, list(legend), y_title, x_title

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        self.height = (HEADING_H if self.title else 0) + LEGEND_H + HEADROOM + self.PLOT_H + self.FOOT_H
        return self.width, self.height

    # -- geometry
    def _x(self, index: int) -> float:
        return LEFT_AXIS_W + index * self.slot_w

    def _y(self, value: float) -> float:
        return self.FOOT_H + self.PLOT_H * (value / self.top)

    def draw(self):
        canv = self.canv
        plot_right = self.width - RIGHT_PAD
        y = self.height
        if self.title:
            y -= HEADING_H
            _text(canv, 0, y + 3, self.title, FONT_BOLD, 11.5, INK)
        y -= LEGEND_H
        _legend_runs(canv, 0, y + 4, self.legend)

        # grid + Y labels
        tick = 0.0
        while tick <= self.top + 1e-9:
            level = self._y(tick)
            canv.saveState()
            canv.setStrokeColor(GRID if tick else AXIS)
            canv.setLineWidth(0.6)
            canv.line(LEFT_AXIS_W, level, plot_right, level)
            canv.restoreState()
            _text(canv, LEFT_AXIS_W - 4, level - 3, format_number(tick, 0), FONT, MIN_FONT, MUTED, "right")
            tick += self.step
        # rotated Y title
        canv.saveState()
        canv.translate(10, self.FOOT_H + self.PLOT_H / 2)
        canv.rotate(90)
        canv.setFont(FONT, MIN_FONT)
        canv.setFillColor(MUTED)
        canv.drawCentredString(0, 0, safe_text(self.y_title))
        canv.restoreState()

        # bars
        bar_w = min((self.slot_w * 0.8) / (2 if self.with_lab else 1), 14.0)
        labels: List[Tuple[float, float, str]] = []
        for index, (_, week) in enumerate(self.slots):
            centre = self._x(index) + self.slot_w / 2
            if week is None:
                continue
            series = [(week.transit, TRANSIT_FILL, None)] + ([(week.lab, LAB_FILL, LAB_OUTLINE)] if self.with_lab else [])
            left = centre - bar_w * len(series) / 2
            for position, (value, fill, outline) in enumerate(series):
                if value is None or math.isnan(value) or value <= 0:
                    continue
                x = left + position * bar_w
                height = self._y(min(value, self.top)) - self.FOOT_H
                canv.saveState()
                canv.setFillColor(fill)
                if outline is not None:
                    canv.setStrokeColor(outline)
                    canv.setLineWidth(0.7)
                canv.rect(x, self.FOOT_H, bar_w, height, stroke=1 if outline is not None else 0, fill=1)
                canv.restoreState()
                if value > self.threshold:
                    labels.append((x + bar_w / 2, self.FOOT_H + height, format_number(value, 1)))
        self._draw_value_labels(labels)

        _dashed_line(canv, LEFT_AXIS_W, plot_right, self._y(self.threshold), width=1.3)

        # X axis: a tick per week, the month at the first week of each month, the axis title
        marks = month_marks([day for day, _ in self.slots])
        shown = visible_month_marks(marks, [stringWidth(month_label(self.slots[i][0]), FONT, MIN_FONT) for i in marks],
                                    self.slot_w)
        for index, (day, _) in enumerate(self.slots):
            centre = self._x(index) + self.slot_w / 2
            canv.saveState()
            canv.setStrokeColor(AXIS)
            canv.setLineWidth(0.6)
            canv.line(centre, self.FOOT_H, centre, self.FOOT_H - (6 if index in marks else 3))
            canv.restoreState()
            if index in shown:
                _text(canv, centre - 2, self.FOOT_H - 17, month_label(day), FONT, MIN_FONT, BODY_INK)
        _text(canv, LEFT_AXIS_W + (plot_right - LEFT_AXIS_W) / 2, 2, self.x_title, FONT, MIN_FONT, MUTED, "center")

    def _draw_value_labels(self, labels: List[Tuple[float, float, str]]):
        """Value labels above their bars; a label that would sit on its neighbour moves up a line."""
        placed: List[Tuple[float, float, float]] = []                  # (left, right, bottom of the label)
        ceiling = self.FOOT_H + self.PLOT_H + HEADROOM - 10
        for centre, top_y, text in sorted(labels):
            width = stringWidth(text, FONT_BOLD, MIN_FONT)
            left, right = centre - width / 2, centre + width / 2
            bottom = top_y + 2
            for other_left, other_right, other_bottom in placed:
                if left < other_right + 1 and right > other_left - 1 and abs(bottom - other_bottom) < 10:
                    bottom = other_bottom + 10
            bottom = min(bottom, ceiling)
            placed.append((left, right, bottom))
            _text(self.canv, centre, bottom, text, FONT_BOLD, MIN_FONT, INK, "center")


# ---------------------------------------------------------------------------
# Unit chart
# ---------------------------------------------------------------------------


def unit_name_lines(name: str) -> Tuple[List[str], bool]:
    """`(lines, truncated)`: the unit's name in at most two lines of 100 px, cut with "…" when longer."""
    lines = wrap_lines(name, NAME_LINE_W, FONT, MIN_FONT, NAME_MAX_LINES)
    return lines, ("…" in "".join(lines)) and ("…" not in name)


class UnitChart(Flowable):
    """One chart of the average delay per unit (a slice of the ranking)."""

    PLOT_H = 76.0
    TITLE_H = 14.0
    LEADING = 10.6

    def __init__(self, units: Sequence[LabUnit], *, threshold: float, top: float, step: float, title: Optional[str],
                 note: Optional[str], legend: Sequence[tuple], y_title: str, x_title: str):
        super().__init__()
        self.units, self.threshold, self.top, self.step = list(units), threshold, top, step
        self.title, self.note, self.legend = title, note, list(legend)
        self.y_title, self.x_title = y_title, x_title
        self.names = [unit_name_lines(u.unit) for u in self.units]
        widest = max((stringWidth(safe_text(line), FONT, MIN_FONT) for lines, _ in self.names for line in lines), default=0)
        self.label_h = min(widest, NAME_LINE_W) + 8

    @property
    def truncated(self) -> List[str]:
        return [u.unit for u, (_, cut) in zip(self.units, self.names) if cut]

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        self.height = HEADING_H + HEADROOM + self.PLOT_H + 6 + self.label_h + self.TITLE_H
        return self.width, self.height

    def draw(self):
        canv = self.canv
        plot_right = self.width - RIGHT_PAD
        plot_w = plot_right - LEFT_AXIS_W
        base = self.TITLE_H + self.label_h + 6            # y of the zero line

        def level(value: float) -> float:
            return base + self.PLOT_H * (value / self.top)

        # heading row: the title on the left, the legend and the note on the right
        head_y = self.height - HEADING_H + 3
        if self.title:
            _text(canv, 0, head_y, self.title, FONT_BOLD, 11.5, INK)
        right_items = list(self.legend)
        if self.note:
            right_items.append(("text", self.note))
        title_end = stringWidth(safe_text(self.title or ""), FONT_BOLD, 11.5) + 24
        _legend_runs(canv, max(self.width - _legend_width(right_items) + 16, title_end), head_y + 1, right_items)

        tick = 0.0
        while tick <= self.top + 1e-9:
            y = level(tick)
            canv.saveState()
            canv.setStrokeColor(GRID if tick else AXIS)
            canv.setLineWidth(0.6)
            canv.line(LEFT_AXIS_W, y, plot_right, y)
            canv.restoreState()
            _text(canv, LEFT_AXIS_W - 4, y - 3, format_number(tick, 0), FONT, MIN_FONT, MUTED, "right")
            tick += self.step
        canv.saveState()
        canv.translate(10, base + self.PLOT_H / 2)
        canv.rotate(90)
        canv.setFont(FONT, MIN_FONT)
        canv.setFillColor(MUTED)
        canv.drawCentredString(0, 0, safe_text(self.y_title))
        canv.restoreState()

        slot_w = min(plot_w / max(len(self.units), 1), 64.0)
        bar_w = min(slot_w * 0.62, 30.0)
        for index, (unit, (lines, _)) in enumerate(zip(self.units, self.names)):
            centre = LEFT_AXIS_W + index * slot_w + slot_w / 2
            height = level(min(unit.days, self.top)) - base
            if height > 0:
                canv.saveState()
                canv.setFillColor(TRANSIT_FILL)
                canv.rect(centre - bar_w / 2, base, bar_w, height, stroke=0, fill=1)
                canv.restoreState()
            _text(canv, centre, base + max(height, 0) + 2.5, format_number(unit.days, 1), FONT_BOLD, MIN_FONT, INK, "center")
            total = len(lines) * self.LEADING
            left = centre - total / 2
            canv.saveState()
            canv.setFont(FONT, MIN_FONT)
            canv.setFillColor(BODY_INK)
            for line_no, line in enumerate(lines):
                canv.saveState()
                canv.translate(left + self.LEADING * (line_no + 1) - 2.6, base - 5)
                canv.rotate(90)
                canv.drawRightString(0, 0, safe_text(line))
                canv.restoreState()
            canv.restoreState()
        _dashed_line(canv, LEFT_AXIS_W, plot_right, level(self.threshold), width=1.3)
        _text(canv, LEFT_AXIS_W + plot_w / 2, 2, self.x_title, FONT, MIN_FONT, MUTED, "center")


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------


def threshold_text(model: LabCompliancePdf) -> str:
    return t("lab_compliance_callbacks.umbral_de_cumplimiento_dias", threshold_days=model.threshold)


def range_text(model: LabCompliancePdf) -> str:
    return f"{model.start} → {model.end}"


def kpi_cards(model: LabCompliancePdf) -> List[Tuple[str, str, str]]:
    """`(label, value, caption)` of the two cards, worded like the tab: one decimal, a dash when missing."""
    if model.split:
        return [
            (t("tab_lab_compliance.tiempo_de_transito_prom"), format_number(model.transit_avg, 1),
             t("tab_lab_compliance.dias_labdate_sampledate")),
            (t("tab_lab_compliance.tiempo_de_laboratorio_prom"), format_number(model.lab_avg, 1),
             t("tab_lab_compliance.dias_reportdate_labdate")),
        ]
    return [
        (t("lab_compliance_callbacks.tiempo_diagnostico_prom"), format_number(model.transit_avg, 1),
         t("lab_pdf.dias_reportdate_sampledate")),
        (t("lab_compliance_callbacks.lab_time_no_disponible").strip("()"), "—", ""),
    ]


def weekly_charts(model: LabCompliancePdf) -> list:
    """The weekly chart flowables: one per `WEEKS_PER_CHART` weeks, all on the same Y scale and slot width."""
    slots = week_slots(model.weeks)
    values = [v for w in model.weeks for v in (w.transit, w.lab) if v is not None]
    top, step = axis_scale(values, model.threshold, max_intervals=8)
    parts = chunks(slots, WEEKS_PER_CHART)
    slot_w = min((CONTENT_W - LEFT_AXIS_W - RIGHT_PAD) / max(len(parts[0]), 1), MAX_SLOT_W)
    series_name = t("lab_pdf.series_transit") if model.split else t("lab_pdf.series_diagnostic")
    legend: List[tuple] = [("swatch", TRANSIT_FILL, None, series_name)]
    if model.split:
        legend.append(("swatch", LAB_FILL, LAB_OUTLINE, t("lab_pdf.series_lab")))
    legend += [("dash", threshold_text(model)), ("text", t("lab_pdf.labels_note"))]
    title = t("lab_pdf.weekly_title") if model.split else t("lab_pdf.weekly_title_diagnostic")
    charts = []
    for index, part in enumerate(parts):
        heading = title if index == 0 else t("lab_pdf.continued", title=title, start=part[0][0].isoformat(),
                                             end=part[-1][0].isoformat())
        charts.append(WeeklyChart(part, with_lab=model.split, threshold=model.threshold, top=top, step=step, slot_w=slot_w,
                                  title=heading, legend=legend, y_title=t("lab_compliance_callbacks.dias_promedio"),
                                  x_title=t("alerts_general.filter_week")))
    return charts


def unit_note(model: LabCompliancePdf) -> str:
    """The same limit the screen applies: the units with the most delay, up to its cap."""
    if model.units_total > len(model.units):
        return t("lab_pdf.units_limited", n=format_number(len(model.units), 0))
    return t("lab_pdf.units_all", n=format_number(len(model.units), 0))


def unit_charts(model: LabCompliancePdf) -> list:
    """The per-unit chart flowables (one, or charts of `UNITS_PER_CHART` units), on the same Y scale, each
    followed by the full names of the units whose label was cut."""
    top, step = axis_scale([u.days for u in model.units], model.threshold, max_intervals=6)
    title = t("lab_pdf.unit_title")
    y_title = t("lab_pdf.axis_days")
    legend = [("swatch", TRANSIT_FILL, None, t("lab_pdf.avg_transit") if model.split else t("lab_pdf.avg_diagnostic")),
              ("dash", threshold_text(model))]
    out: list = []
    for index, part in enumerate(unit_chunks(model.units)):
        heading = title if index == 0 else t("lab_pdf.continued_plain", title=title)
        chart = UnitChart(part, threshold=model.threshold, top=top, step=step, title=heading,
                          note=unit_note(model) if index == 0 else None, legend=legend, y_title=y_title,
                          x_title=t("alerts_general.filter_unit"))
        out.append(chart)
        if chart.truncated:
            out += [Spacer(1, 3), Paragraph(
                _escape(t("lab_pdf.full_names", names=" · ".join(chart.truncated))), STYLES["note"])]
    return out


def _escape(text: str) -> str:
    from xml.sax.saxutils import escape
    return escape(safe_text(text))


def footer_left(model: LabCompliancePdf) -> str:
    return t("lab_pdf.footer_left", client=model.client, range=range_text(model))


def furniture(model: LabCompliancePdf) -> PageFurniture:
    return PageFurniture(
        eyebrow=t("lab_pdf.eyebrow"),
        running_title=t("tab_lab_compliance.cumplimiento_de_laboratorio"),
        running_right=t("lab_pdf.running_right", client=model.client, range=range_text(model)),
        footer_left=footer_left(model),
        generated_on=model.generated_on,
        doc_title=f"{t('tab_lab_compliance.cumplimiento_de_laboratorio')} {model.client} {range_text(model)}",
    )


def story(model: LabCompliancePdf) -> list:
    subtitle = subtitle_flowable([
        (t("lab_pdf.client"), model.client),
        (t("lab_pdf.range"), range_text(model)),
        (t("lab_pdf.samples"), format_number(model.samples, 0)),
    ], CONTENT_W - 220)
    items: list = [
        build_header(p(t("lab_pdf.eyebrow").upper(), "eyebrow"), p(t("tab_lab_compliance.cumplimiento_de_laboratorio"), "title"),
                     subtitle, model.logos, CONTENT_W, gap_eyebrow=2, gap_title=3),
        Spacer(1, 7), Rule(CONTENT_W), Spacer(1, 9),
        KpiCards(kpi_cards(model), CONTENT_W),
        Spacer(1, 9),
    ]
    for chart in weekly_charts(model):
        items += [chart, Spacer(1, 8)]
    items += unit_charts(model)
    return items


def render_lab_compliance_pdf(model: LabCompliancePdf, *, compress: bool = True) -> bytes:
    """The Cumplimiento de Laboratorio PDF as bytes. `compress=False` leaves the page streams readable (tests)."""
    return render_landscape_pdf(story(model), furniture(model), compress=compress)

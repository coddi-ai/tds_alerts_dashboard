"""
The "Posición en la Flota" scatter of the fleet-history e-mails, drawn as HTML (a table grid) inside the message.

No image: the mail transport carries only the HTML body, and mail clients (Gmail above all) do not show embedded
images. The chart is a table of one-unit cells (one column per Puntaje del corte point, one row per Promedio histórico
point), which every mail client renders: cell background = the zone tint, a glyph in the cell = a unit, and the
dashed boundary lines are cell borders. Runs of empty cells of one zone are merged (``colspan``), so a chart is about
15-25 KB (Gmail clips messages over ~102 KB).

Same chart as the dashboard's: three zones (green up to ``green_max``, yellow up to ``red_min``, red from ``red_min`` on
either axis) with the tints of the level mapping, the dashed lines (the edges of the green square, and full-length
lines at ``red_min`` on both axes), x = Puntaje del corte, y = Promedio histórico anterior. The zone of a unit is NOT
decided here (``shared.risk_thresholds.zone_of`` does it): this module places what it is given, so the picture cannot
disagree with the table. A cell covers ``(c, c + 1]`` below ``red_min`` and ``[c, c + 1)`` from it, so a value on a limit
sits on the side that ``zone_of`` gives it (10 is green, 29 is red).

Resolution: one unit of Promedio histórico per row; columns are two units of Puntaje del corte wide (one unit next to the red
limit, so that both limits are cell edges), which keeps the number of columns near 20 and the dots readable on a phone. Two units in the same cell show the most important one (filled dot, arrow head, start of an arrow,
path, grey dot); the table under the chart has all of them. ``alt`` becomes the ``aria-label`` of the chart.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import ceil, floor
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from markupsafe import Markup, escape

from shared.risk_thresholds import RiskThresholds
from shared.severity import condition_level_tone

MAX_LABELS = 15
X_STEP = 2.5                    # the dashboard's rounding step for the x maximum
ROW_PX = 13                     # height of a unit row
GREY = "#94a3b8"
GRID_LINE = "#334155"
TEXT = "#1f2937"
LABEL_PX = 12                   # font size of the names and the ticks
DOT_PX = 11                     # diameter of a dot (a div with a rounded border: Outlook draws a square)
HEAD_PX = 13                    # font size of an arrow head
LABEL_CHAR_PX = 7.4             # width of a name character (Arial 12 px, bold digits and capitals)
PHONE_WIDTH_PX = 340            # the chart's width on a 390 px phone: labels get enough columns for it
AXIS_COLUMN_PCT = 5             # share of the width of the column with the y ticks

# Priority of what a cell shows when several things land on it (the highest wins)
P_FILLED, P_HEAD, P_HOLLOW, P_PATH, P_GREY = 5, 4, 3, 2, 1


@dataclass(frozen=True)
class Marker:
    """A unit. ``label`` is its name, drawn next to the dot when set."""

    x: float
    y: float
    fill: str = GREY
    label: Optional[str] = None


@dataclass(frozen=True)
class Arrow:
    """From the baseline position (a hollow circle, a :class:`Marker` in ``hollow``) to the reference position."""

    x0: float
    y0: float
    x1: float
    y1: float
    color: str = GRID_LINE


def axis_limits(points: Iterable[Tuple[float, float]], limits: RiskThresholds) -> Tuple[float, float]:
    """``(x_max, y_max)`` by the dashboard's rule: y = max(red_min, highest y) + 5; x = max(red_min, highest x) with a
    5 % margin, rounded up to 2.5."""
    pairs = list(points)
    highest_y = max((y for _, y in pairs), default=0)
    highest_x = max((x for x, _ in pairs), default=0)
    return ceil(max(limits.red_min, highest_x) * 1.05 / X_STEP) * X_STEP, max(limits.red_min, highest_y) + 5


# ---------------------------------------------------------------------------------------------------
# Grid
# ---------------------------------------------------------------------------------------------------

@dataclass
class _Cell:
    priority: int = 0
    kind: str = ""               # dot | path | head
    glyph: str = ""              # an arrow head is a text glyph
    color: str = GRID_LINE
    hollow: bool = False         # a ring instead of a filled dot


class _Chart:
    def __init__(self, limits: RiskThresholds, x_max: float, y_max: float):
        self.green = int(ceil(limits.green_max))   # first column / row of the middle band
        self.red = int(ceil(limits.red_min))       # first column / row of the red band
        self.edges = self._edges(x_max)               # column edges in Puntaje del corte units; the limits are among them
        self.cols = len(self.edges) - 1
        self.rows = self.index(y_max) + 1
        self.cells: Dict[Tuple[int, int], _Cell] = {}      # (row from the top, column) -> content
        self.labels: Dict[Tuple[int, int], Tuple[int, str, str]] = {}  # (row, first column) -> (cells, text, background)
        self.reserved: set = set()
        tones = {name: condition_level_tone(level)["bg"] for name, level in (("low", "monitor"), ("mid", "alert"), ("high", "critical"))}
        self.tones = tones

    def _edges(self, x_max: float) -> List[int]:
        """Edges every 2 units below the red limit, the red limit itself, and 2-unit steps from there to cover ``x_max``."""
        low = {*range(0, self.red, 2), self.green, self.red}
        low = {e for e in low if e in (self.green, self.red) or abs(e - self.green) >= 2 and abs(e - self.red) >= 2 or e == 0}
        high = list(range(self.red + 2, int(ceil(x_max)) + 2, 2))
        return sorted(low) + high

    # value -> column / row index (0 = origin side). A cell covers (c, c + 1] below the red limit and [c, c + 1) from it.
    def index(self, value: float) -> int:
        if value >= self.red:
            return int(floor(value))
        return min(max(int(ceil(value)) - 1, 0), self.red - 1)

    def row_of(self, y: float) -> int:
        return self.rows - 1 - min(self.index(y), self.rows - 1)

    def col_of(self, x: float) -> int:
        """The column of a value: it covers (edge, next edge] below the red limit and [edge, next edge) from it."""
        if x >= self.red:
            column = bisect_right(self.edges, x) - 1
        else:
            column = bisect_left(self.edges, x) - 1
        return min(max(column, 0), self.cols - 1)

    def width_of(self, col: int) -> int:
        return self.edges[col + 1] - self.edges[col]

    def height_index(self, row: int) -> int:
        """The y index of a row counted from the bottom."""
        return self.rows - 1 - row

    def background(self, row: int, col: int) -> str:
        h, start = self.height_index(row), self.edges[col]
        if start >= self.red or h >= self.red:
            return self.tones["high"]
        if start < self.green and h < self.green:
            return self.tones["low"]
        return self.tones["mid"]

    def borders(self, row: int, col: int) -> str:
        """The dashed boundary lines as cell borders: the green square's edges and full-length lines at the red limit."""
        h = self.height_index(row)
        line = f"1px dashed {GRID_LINE}"
        parts = []
        start = self.edges[col]
        if start == self.red or (start == self.green and h < self.green):
            parts.append(f"border-left:{line}")
        if h == self.red - 1 or (h == self.green - 1 and start < self.green):
            parts.append(f"border-top:{line}")
        return ";".join(parts)

    def put(self, row: int, col: int, cell: _Cell) -> None:
        current = self.cells.get((row, col))
        if current is None or cell.priority > current.priority:
            self.cells[(row, col)] = cell

    # -- arrows ---------------------------------------------------------------------------------
    def path(self, a: Arrow) -> None:
        r0, c0, r1, c1 = self.row_of(a.y0), self.col_of(a.x0), self.row_of(a.y1), self.col_of(a.x1)
        steps = max(abs(r1 - r0), abs(c1 - c0))
        for i in range(1, steps):
            row, col = round(r0 + (r1 - r0) * i / steps), round(c0 + (c1 - c0) * i / steps)
            self.put(row, col, _Cell(P_PATH, "path", "", a.color))
        if steps >= 2:  # the head sits next to the end dot; with no room the dot alone shows the destination
            i = steps - 1
            row, col = round(r0 + (r1 - r0) * i / steps), round(c0 + (c1 - c0) * i / steps)
            dx, dy = c1 - c0, r1 - r0
            glyph = ("►" if dx > 0 else "◄") if abs(dx) >= abs(dy) else ("▼" if dy > 0 else "▲")
            self.put(row, col, _Cell(P_HEAD, "head", glyph, a.color))

    # -- labels ---------------------------------------------------------------------------------
    def place_labels(self, markers: Sequence[Marker]) -> None:
        unit_px = PHONE_WIDTH_PX * (100 - AXIS_COLUMN_PCT) / 100 / self.edges[-1]
        occupied = set(self.cells)

        def columns_for(first: int, step: int, need: float) -> int:
            """How many columns, from ``first`` going right (step 1) or left (step -1), hold ``need`` px on a phone."""
            used, count, col = 0.0, 0, first
            while used < need and 0 <= col < self.cols:
                used += self.width_of(col) * unit_px
                count += 1
                col += step
            return count

        for marker in markers:
            need = len(marker.label) * LABEL_CHAR_PX + 4
            row, col = self.row_of(marker.y), self.col_of(marker.x)
            right, left = columns_for(col + 1, 1, need), columns_for(col - 1, -1, need)
            options = [("left", row, col + 1, right), ("right", row, col - left, left),
                       ("left", row - 1, col, columns_for(col, 1, need)), ("right", row - 1, col - columns_for(col, -1, need) + 1, columns_for(col, -1, need)),
                       ("left", row + 1, col, columns_for(col, 1, need)), ("right", row + 1, col - columns_for(col, -1, need) + 1, columns_for(col, -1, need))]
            best = None
            for align, r, c, span in options:       # beside the dot, then above it, then below it
                if not (span >= 1 and 0 <= r < self.rows and 0 <= c and c + span <= self.cols):
                    continue
                covered = {(r, k) for k in range(c, c + span)}
                if covered & occupied or covered & self.reserved:
                    continue
                zones = {self.background(r, k) for k in range(c, c + span)}
                score = len(zones)                       # a name over one zone looks right; two zones is the fallback
                if best is None or score < best[0]:
                    best = (score, align, r, c, covered, span)
                if score == 1:
                    break
            if best is None:
                continue
            _, align, r, c, covered, span = best
            self.reserved |= covered
            occupied |= covered
            # The name sits in the first run of cells of one zone and overflows into the next ones (which keep their own
            # tint), so a name that crosses a zone limit never paints the wrong colour behind it.
            first = 1
            while first < span and self.background(r, c + first) == self.background(r, c):
                first += 1
            self.labels[(r, c)] = (first, marker.label, self.background(r, c))

    # -- HTML -----------------------------------------------------------------------------------
    def _row(self, row: int, y_label: str) -> str:
        """One row: the labels and the dots as they are, runs of empty (or path) cells of one look merged with ``colspan``."""
        out: List[str] = []
        run: Optional[list] = None   # [kind, background, border, path colour, count]

        def flush():
            nonlocal run
            if run is None:
                return
            kind, bg, border, color, count = run
            style = f' style="{border}"' if border else ""
            span = f' colspan="{count}"' if count > 1 else ""
            if kind == "path":
                rule = f'<div style="border-top:2px solid {color};height:0;font-size:0;line-height:0;"></div>'
                out.append(f'<td bgcolor="{bg}"{span} valign="middle"{style}>{rule}</td>')
            else:
                out.append(f'<td bgcolor="{bg}"{span}{style}></td>')
            run = None

        col = 0
        while col < self.cols:
            label = self.labels.get((row, col))
            if label:
                flush()
                span, text, bg = label
                out.append(f'<td bgcolor="{bg}" colspan="{span}" align="left" style="font-size:{LABEL_PX}px;color:#0f172a;'
                           f'white-space:nowrap;">{escape(text)}</td>')
                col += span
                continue
            cell = self.cells.get((row, col))
            bg, border = self.background(row, col), self.borders(row, col)
            if cell is None or cell.kind == "path":
                key = ["path" if cell else "empty", bg, border, cell.color if cell else ""]
                if run is not None and run[:4] == key:
                    run[4] += 1
                else:
                    flush()
                    run = [*key, 1]
            else:
                flush()
                edge = (border + ";") if border else ""
                if cell.kind == "head":
                    out.append(f'<td bgcolor="{bg}" align="center" style="color:{cell.color};font-size:{HEAD_PX}px;{edge}">{cell.glyph}</td>')
                else:
                    paint = (f"background-color:#ffffff;border:2px solid {cell.color};" if cell.hollow else f"background-color:{cell.color};")
                    side = DOT_PX - 4 if cell.hollow else DOT_PX
                    dot = (f'<div style="width:{side}px;height:{side}px;{paint}border-radius:{DOT_PX}px;margin:0 auto;'
                           f'font-size:0;line-height:0;"></div>')
                    out.append(f'<td bgcolor="{bg}" align="center" valign="middle" style="{edge}">{dot}</td>')
            col += 1
        flush()
        return (f'<tr><td height="{ROW_PX}" align="right" valign="middle" style="font-size:{LABEL_PX}px;color:{TEXT};padding-right:4px;'
                f'white-space:nowrap;">{y_label}</td>' + "".join(out) + "</tr>")

    def _x_axis(self) -> str:
        """Tick labels at the column edges 0, 10, 20 ... and at the red limit (29); each label starts at its edge."""
        ticks = [e for e in self.edges if e % 10 == 0 and abs(e - self.red) >= 3 or e in (self.green, self.red)]
        cells = []
        for i, tick in enumerate(ticks):
            first = self.edges.index(tick)
            last = self.edges.index(ticks[i + 1]) if i + 1 < len(ticks) else self.cols
            cells.append(f'<td colspan="{last - first}" align="left" style="font-size:{LABEL_PX}px;color:{TEXT};white-space:nowrap;'
                         f'padding-top:2px;">{tick}</td>')
        return "<tr><td></td>" + "".join(cells) + "</tr>"

    def _y_label(self, row: int) -> str:
        value = self.height_index(row) + 1       # the row covers (value - 1, value]
        ticks = {v for v in range(5, self.rows + 1, 5) if abs(v - self.red) >= 3} | {self.red, self.green}
        return f"{value:g}" if value in ticks else ""

    def render(self, alt: str, x_title: str, y_title: str) -> str:
        share = (100 - AXIS_COLUMN_PCT) / self.edges[-1]
        spacer = (f'<tr style="height:0;line-height:0;font-size:0;"><td width="{AXIS_COLUMN_PCT}%" style="font-size:0;line-height:0;"></td>'
                  + "".join(f'<td width="{self.width_of(c) * share:.3f}%" style="font-size:0;line-height:0;"></td>'
                            for c in range(self.cols)) + "</tr>")
        body = "".join(self._row(row, self._y_label(row)) for row in range(self.rows))
        title_style = f"font-size:{LABEL_PX}px;line-height:16px;color:{TEXT};"
        return (
            f'<div role="img" aria-label="{escape(alt)}" title="{escape(alt)}">'
            f'<div style="{title_style}padding-bottom:4px;">{escape(y_title)}</div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:100%;max-width:600px;table-layout:fixed;border-collapse:collapse;border:1px solid {GREY};line-height:{ROW_PX}px;">'
            f"{spacer}{body}{self._x_axis()}</table>"
            f'<div style="{title_style}text-align:center;padding-top:4px;">{escape(x_title)}</div>'
            "</div>")


def render_scatter(
    limits: RiskThresholds,
    *,
    x_title: str,
    y_title: str,
    alt: str,
    grey: Sequence[Marker] = (),
    arrows: Sequence[Arrow] = (),
    hollow: Sequence[Marker] = (),
    filled: Sequence[Marker] = (),
    axis: Optional[Tuple[float, float]] = None,
) -> Markup:
    """The scatter as e-mail-safe HTML.

    ``grey`` are the neutral dots, ``arrows`` and ``hollow`` the baseline positions of the abnormal units, ``filled`` the
    coloured dots (their names, at most 15, are the ones that carry a ``label``). ``axis`` is the ``(x_max, y_max)`` to use;
    by default the rule of :func:`axis_limits` over every marker.
    """
    pairs = [(m.x, m.y) for m in (*grey, *hollow, *filled)]
    x_max, y_max = axis or axis_limits(pairs, limits)
    chart = _Chart(limits, x_max, y_max)
    for marker in grey:
        chart.put(chart.row_of(marker.y), chart.col_of(marker.x), _Cell(P_GREY, "dot", "", marker.fill))
    for arrow in arrows:
        chart.path(arrow)
    for marker in hollow:
        chart.put(chart.row_of(marker.y), chart.col_of(marker.x), _Cell(P_HOLLOW, "dot", "", GRID_LINE, hollow=True))
    for marker in filled:
        chart.put(chart.row_of(marker.y), chart.col_of(marker.x), _Cell(P_FILLED, "dot", "", marker.fill))
    chart.place_labels([m for m in filled if m.label][:MAX_LABELS])
    return Markup(chart.render(alt, x_title, y_title))

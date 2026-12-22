"""Colors of Monitor de Aceite > Análisis por Componente: ONE source for the screen and the PDF.

Two families of color, with two different jobs (requirement 20-23):

  * **Condition** - Anormal / Condenatorio (red), Alerta / Marginal (amber) and Normal (green). They say
    how a component or an essay is doing, and nothing else: no other element of the tab may use them.
  * **Age** - how stale the last sample is, a progression from recent to stale (green -> lime -> amber ->
    burnt orange). The stale end is hatched and carries a clock, so it is never read as "Anormal" even
    though it is also a warm color.

The module has no Dash and no ReportLab import (plain hex strings), so the page's inline styles and the
PDF's drawing read exactly the same values. `contrast_ratio` / `simulate_deuteranopia` are here so the
tests (and anyone changing the palette) can check the criteria of requirement 22.
"""

from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

# ---------------------------------------------------------------------------------------------
# Condition tokens (status and test level). Reserved for condition.
# ---------------------------------------------------------------------------------------------

ANORMAL = "#B42318"                 # Anormal / Condenatorio
ANORMAL_TINT = "#FDE7E4"            # pale background of a red chip (text ANORMAL on it: 5.5:1)
ANORMAL_BORDER = "#F0A8A0"

ALERTA = "#E0A21B"                  # Alerta / Marginal: bars and symbols
ALERTA_INK = "#8A4B00"              # text of an amber chip (6.2:1 on ALERTA_TINT)
ALERTA_TINT = "#FFF4D6"
ALERTA_BORDER = "#E8C46A"

NORMAL = "#1B7F3B"                  # Normal
NORMAL_TINT = "#EBF7EF"             # text NORMAL on it: 4.6:1
NORMAL_BORDER = "#97D3A9"

CONDITION = {
    "Anormal": dict(solid=ANORMAL, ink=ANORMAL, tint=ANORMAL_TINT, border=ANORMAL_BORDER),
    "Alerta": dict(solid=ALERTA, ink=ALERTA_INK, tint=ALERTA_TINT, border=ALERTA_BORDER),
    "Normal": dict(solid=NORMAL, ink=NORMAL, tint=NORMAL_TINT, border=NORMAL_BORDER),
}
# An essay's level: Condenatorio is the red tier, Marginal the amber one (the same tokens).
LEVEL = {"Condenatorio": CONDITION["Anormal"], "Marginal": CONDITION["Alerta"]}

# ---------------------------------------------------------------------------------------------
# Age tokens ("Antigüedad de la última muestra")
# ---------------------------------------------------------------------------------------------

# Recent -> stale. The default configuration has four ranges (30 / 60 / 90 days and older).
AGE_RECENT = "#2E7D4F"
AGE_MID_GREEN = "#9CB83C"
AGE_MID_AMBER = "#E8A317"
STALE = "#C2410C"                   # older than the stale threshold: hatched, with a clock
STALE_HATCH = "#9A330A"
STALE_INK = "#9A330A"               # text/outline of the "Estado desactualizado" tile (7.4:1 on white)
STALE_TINT = "#FFEDE3"

_AGE_ANCHORS = (AGE_RECENT, AGE_MID_GREEN, AGE_MID_AMBER)

# Text colors of a segment: white or near-black, whichever reads better (at least 4.5:1, see `ink_on`).
LIGHT_INK = "#FFFFFF"
DARK_INK = "#111827"

# Never the only cue: the white gap between adjacent segments (px), 1-2 as the requirement allows.
SEGMENT_GAP_PX = 2

NEUTRAL_TRACK = "#E5E7EB"           # empty part of a bar


def age_fills(n_buckets: int) -> List[str]:
    """One fill per age range, recent to stale; the last one is always `STALE`.

    The four default ranges use the palette as is. A configuration with another number of ranges gets
    its non-stale ranges spread over the same green -> lime -> amber progression."""
    if n_buckets <= 0:
        return []
    if n_buckets == 1:
        return [STALE]
    fresh = n_buckets - 1
    if fresh <= len(_AGE_ANCHORS):
        picks = {1: [0], 2: [0, 2], 3: [0, 1, 2]}[fresh]
        return [_AGE_ANCHORS[i] for i in picks] + [STALE]
    fills = []
    for index in range(fresh):
        position = index / (fresh - 1) * (len(_AGE_ANCHORS) - 1)
        low = min(int(position), len(_AGE_ANCHORS) - 2)
        fills.append(_mix(_AGE_ANCHORS[low], _AGE_ANCHORS[low + 1], position - low))
    return fills + [STALE]


# ---------------------------------------------------------------------------------------------
# Checks (requirement 22)
# ---------------------------------------------------------------------------------------------

def _rgb(color: str) -> Tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def _hex(rgb: Sequence[float]) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02X}" for v in rgb)


def _mix(a: str, b: str, amount: float) -> str:
    return _hex([x + (y - x) * amount for x, y in zip(_rgb(a), _rgb(b))])


def _linear(channel: int) -> float:
    value = channel / 255
    return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4


def luminance(color: str) -> float:
    red, green, blue = (_linear(c) for c in _rgb(color))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(a: str, b: str) -> float:
    """WCAG contrast ratio between two colors (1 to 21)."""
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def ink_on(fill: str) -> str:
    """The text color (white or near-black) with the better contrast on `fill`."""
    return LIGHT_INK if contrast_ratio(fill, LIGHT_INK) >= contrast_ratio(fill, DARK_INK) else DARK_INK


_DEUTERANOPIA = ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881))


def simulate_deuteranopia(color: str) -> str:
    """The color as a person with deuteranopia sees it (Machado et al. 2009, full severity)."""
    linear = [_linear(c) for c in _rgb(color)]
    seen = [min(1.0, max(0.0, sum(row[j] * linear[j] for j in range(3)))) for row in _DEUTERANOPIA]
    encoded = [12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055 for v in seen]
    return _hex([v * 255 for v in encoded])


def color_distance(a: str, b: str) -> float:
    """CIE76 distance between two colors (about 10 or more: clearly different at a glance)."""
    def lab(color: str):
        r, g, b_ = (_linear(c) for c in _rgb(color))
        x = (0.4124 * r + 0.3576 * g + 0.1805 * b_) / 0.95047
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b_
        z = (0.0193 * r + 0.1192 * g + 0.9505 * b_) / 1.08883
        f = lambda v: v ** (1 / 3) if v > 0.008856 else 7.787 * v + 16 / 116
        fx, fy, fz = f(x), f(y), f(z)
        return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)

    return sum((p - q) ** 2 for p, q in zip(lab(a), lab(b))) ** 0.5


def css_variables() -> Dict[str, str]:
    """The tokens as CSS custom properties, for the few places the page styles through a stylesheet."""
    return {
        "--ca-anormal": ANORMAL, "--ca-anormal-tint": ANORMAL_TINT, "--ca-alerta": ALERTA,
        "--ca-alerta-ink": ALERTA_INK, "--ca-alerta-tint": ALERTA_TINT, "--ca-normal": NORMAL,
        "--ca-normal-tint": NORMAL_TINT, "--ca-stale": STALE, "--ca-stale-hatch": STALE_HATCH,
    }

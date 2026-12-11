"""The Puntos de Riesgo thresholds of Análisis Histórico de Flota, in one place.

The same two numbers feed three things, so they can never drift apart:

* the level classifier (`shared.severity.classify_condition_level`),
* the three background zones and the dashed lines of the "Posición en la Flota" scatter,
* the scheduled e-mails, which reuse the zone rule outside the UI.

Order of precedence for the values: what the package publishes (`condition_model.bands`, or the compatible
`alert_threshold` and `threshold`; see `from_condition_model`) and, when the package publishes none, the
constants below. Nothing here depends on Dash or on any other UI module.

Vocabulary: ``green_max`` is the highest value still in the lowest zone (10); ``red_min`` is the first
value of the highest zone (29). Everything in between is the middle zone.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional

GREEN = "green"
YELLOW = "yellow"
RED = "red"
ZONES = (GREEN, YELLOW, RED)

# Pilot bands (documentation/historical_analysis): 0 sin hallazgos, 1-10 Seguimiento, 11-28 Alerta,
# 29 or more Crítico. They stay fixed between cuts.
DEFAULT_GREEN_MAX = 10
DEFAULT_RED_MIN = 29


@dataclass(frozen=True)
class RiskThresholds:
    """`green_max` is inclusive for the lowest zone; `red_min` is inclusive for the highest."""

    green_max: float = DEFAULT_GREEN_MAX
    red_min: float = DEFAULT_RED_MIN

    def __post_init__(self):
        for value in (self.green_max, self.red_min):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
                raise ValueError("Risk thresholds must be numbers")
        if not 0 <= self.green_max < self.red_min:
            raise ValueError("The green limit must be at least 0 and below the red limit")

    @property
    def alert_min(self) -> float:
        """First whole number of the middle band (11 in the pilot). Points are whole numbers, so
        ``points >= alert_min`` is the same as ``points > green_max``."""
        return self.green_max + 1


_active = RiskThresholds()


def get_risk_thresholds() -> RiskThresholds:
    """The thresholds in force when the package publishes none."""
    return _active


def set_risk_thresholds(thresholds: RiskThresholds) -> RiskThresholds:
    """Replace the shared constants (one change moves the zones, the classifier and the lines together).
    Returns the previous value so a caller can restore it."""
    global _active
    previous, _active = _active, thresholds
    return previous


@contextmanager
def risk_thresholds_override(thresholds: RiskThresholds) -> Iterator[RiskThresholds]:
    """Temporarily replace the shared thresholds (tests, one-off reports)."""
    previous = set_risk_thresholds(thresholds)
    try:
        yield thresholds
    finally:
        set_risk_thresholds(previous)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def from_condition_model(model: Optional[dict]) -> RiskThresholds:
    """The thresholds the package publishes, in this order: `bands.green_max` / `bands.red_min` (the
    producer's own fields), then the compatible `alert_threshold` (first Alerta point) and `threshold`
    (first Crítico point). The shared constants when the model is absent or publishes neither."""
    if isinstance(model, dict):
        bands = model.get("bands")
        if isinstance(bands, dict):
            green, red = bands.get("green_max"), bands.get("red_min")
            if _is_number(green) and _is_number(red) and 0 <= green < red:
                return RiskThresholds(green_max=green, red_min=red)
        alert, critical = model.get("alert_threshold"), model.get("threshold")
        if _is_number(alert) and _is_number(critical) and 1 <= alert < critical:
            return RiskThresholds(green_max=alert - 1, red_min=critical)
    return get_risk_thresholds()


def zone_of(x: float, y: float, thresholds: Optional[RiskThresholds] = None) -> str:
    """Zone of one unit in the scatter, compared on the raw values.

    * red:    x >= red_min or y >= red_min
    * green:  x <= green_max and y <= green_max (a value equal to the limit is still green)
    * yellow: everything else

    (10, 10) is green, (10.1, 5) yellow, (28.9, 28.9) yellow, (29, 0) and (0, 29) red.
    """
    limits = thresholds or get_risk_thresholds()
    if x >= limits.red_min or y >= limits.red_min:
        return RED
    if x > limits.green_max or y > limits.green_max:
        return YELLOW
    return GREEN


def count_zones(points, thresholds: Optional[RiskThresholds] = None) -> dict:
    """{zone: units} for an iterable of (x, y) pairs; the three counts add up to the number of pairs."""
    counts = dict.fromkeys(ZONES, 0)
    for x, y in points:
        counts[zone_of(x, y, thresholds)] += 1
    return counts

"""System labels, fixed system colours and the first trigger signal of an alert (mailing Spec 3, change 1.2).

Moved out of ``dashboard/components/alerts_charts.py`` so the mails can use them without importing Dash or Plotly;
``alerts_charts`` imports them back, so the pages are unchanged.
"""

from __future__ import annotations

import ast
import unicodedata
from typing import Dict, Iterable, List, Optional

import pandas as pd

from src.charts.signals import SIGNAL_LABELS
from src.i18n import t, t_or  # noqa: F401 - t_or used by some label lookups
from src.utils.logger import get_logger

logger = get_logger("dashboard.components.alerts_charts")

FEATURE_NAMES_ES = SIGNAL_LABELS

# Keep raw values for filtering, but use one client-facing label in every
# alert chart. Capstone publishes ``motor`` while the dashboard presents it
# as ``Motor``.
SYSTEM_TRANSLATION = {
    'Tren de Fuerza': 'Tren de fuerza',
    'Tren de fuerza': 'Tren de fuerza',
    'tren de fuerza': 'Tren de fuerza',
    'Motor': 'Motor',
    'motor': 'Motor',
    'Frenos': 'Frenos',
    'frenos': 'Frenos',
    'Direccion': 'Dirección',
    'Dirección': 'Dirección',
}


def translate_system_label(value) -> str:
    """Return the display label for a raw alert system value."""
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return t("labels.no_system")
    raw = str(value).strip()
    if not raw:
        return t("labels.no_system")
    translated = SYSTEM_TRANSLATION.get(raw)
    if translated is not None:
        return _localized_system(translated)
    folded = raw.casefold()
    for key, label in SYSTEM_TRANSLATION.items():
        if key.casefold() == folded:
            return _localized_system(label)
    return raw


# Catalog key per canonical (Spanish) system label in SYSTEM_TRANSLATION.
_SYSTEM_LABEL_KEYS = {
    'Tren de fuerza': 'alerts_charts.system_powertrain',
    'Motor': 'alerts_charts.system_engine',
    'Frenos': 'alerts_charts.system_brakes',
    'Dirección': 'alerts_charts.system_steering',
}


def _localized_system(canonical_label: str) -> str:
    key = _SYSTEM_LABEL_KEYS.get(canonical_label)
    return t(key) if key else canonical_label


# ── One fixed colour per system ──────────────────────────────────────────────
# Every chart that colours by system (the three Vista General charts, the weekly chart in
# Resumen > Unidad, the alert summary mail) reads this one table. A row is the system's
# name, its colour and the *stored* ``sistema`` values it covers. The row order is the
# order both bar charts stack the systems in (first = bottom of the stack).
#
# A value is matched on what the alert stores, ignoring case and accents - never on the
# translated label - so a colour is the same in every language, and no filter, selection
# or sort order can move it.
SYSTEM_COLOR_TABLE = (
    ('Motor', '#257de0', ('motor', 'Motor', 'Sistema de Motor')),
    ('Frenos', '#f47230', ('Frenos', 'Sistema de Frenado')),
    ('Tren de fuerza', '#00b894', ('Tren de Fuerza',)),
    ('Hidráulico', '#f2a600', ('Sistema Hidráulico',)),
    ('Electrónico y comunicaciones', '#ee7fac', ('Sistema Electrónico y Comunicaciones',)),
    ('Implemento / Herramienta de trabajo', '#008a17', ('Implemento / Herramienta de Trabajo',)),
    ('Dirección', '#6a4ce2', ('Direccion', 'Dirección')),
    ('Equipo', '#ec4647', ('Equipo',)),
    ('Estación del Operador - Cabina', '#a0527a', ('Estación del Operador - Cabina',)),
)
# Stored value -> colour, for every spelling the table lists.
SISTEMA_COLORS = {
    stored: color for _name, color, stored_values in SYSTEM_COLOR_TABLE for stored in stored_values
}
# A system that is not in the table. It replaces the old automatic palette, whose colours
# changed between charts: one neutral colour, and the system is logged so it gets a row.
UNMAPPED_SYSTEM_COLOR = '#d0d5db'


def _fold_system(value) -> str:
    """Case- and accent-insensitive form of a stored system value."""
    text = unicodedata.normalize('NFKD', str(value).strip().casefold())
    return ' '.join(''.join(char for char in text if not unicodedata.combining(char)).split())


_SYSTEM_SLOTS = {
    _fold_system(stored): (position, color)
    for position, (_name, color, stored_values) in enumerate(SYSTEM_COLOR_TABLE)
    for stored in stored_values
}
_UNMAPPED_SYSTEMS_LOGGED: set = set()


def _is_missing(value) -> bool:
    return value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)) or not str(value).strip()


def system_color(stored) -> str:
    """The fixed colour of a stored ``sistema`` value; light grey (and logged once) when the
    table does not list it."""
    slot = _SYSTEM_SLOTS.get(_fold_system(stored)) if not _is_missing(stored) else None
    if slot is not None:
        return slot[1]
    if not _is_missing(stored):
        key = _fold_system(stored)
        if key not in _UNMAPPED_SYSTEMS_LOGGED:
            _UNMAPPED_SYSTEMS_LOGGED.add(key)
            logger.warning(
                "alerts: system %r has no fixed colour in SYSTEM_COLOR_TABLE; drawn light grey", str(stored).strip()
            )
    return UNMAPPED_SYSTEM_COLOR


def system_position(stored) -> int:
    """Where a stored ``sistema`` value stacks: its row in the table; a system the table does
    not list goes after every listed one."""
    slot = _SYSTEM_SLOTS.get(_fold_system(stored)) if not _is_missing(stored) else None
    return slot[0] if slot is not None else len(SYSTEM_COLOR_TABLE)


def _stored_systems(frame: pd.DataFrame) -> pd.Series:
    """The stored ``sistema`` column of an alerts frame (all missing when it has none)."""
    if 'sistema' in frame.columns:
        return frame['sistema']
    return pd.Series(None, index=frame.index, dtype=object)


def system_display_colors(stored: Iterable) -> Dict[str, str]:
    """``{displayed label: fixed colour}`` for the systems in ``stored``. The charts name their
    series by the translated label, but the colour comes from the stored value."""
    colors: Dict[str, str] = {}
    for value in pd.unique(pd.Series(list(stored), dtype=object)):
        colors.setdefault(translate_system_label(value), system_color(value))
    return colors


def system_display_order(stored: Iterable) -> List[str]:
    """The displayed labels of the systems in ``stored``, in the order the bar charts stack
    them: the table's order, then the systems it does not list (by label)."""
    position: Dict[str, int] = {}
    for value in pd.unique(pd.Series(list(stored), dtype=object)):
        label = translate_system_label(value)
        position[label] = min(position.get(label, len(SYSTEM_COLOR_TABLE)), system_position(value))
    return sorted(position, key=lambda label: (position[label], label.casefold()))


def first_signal_key(trigger_var) -> Optional[str]:
    """Return the raw (untranslated) code for only the *first* Señal/Variable
    on an alert row's ``Trigger_Var``.

    ``Trigger_Var`` is a real Golden-layer column but isn't uniform: Capstone
    stores a bare scalar code, CDA/Emin store a string-serialized Python list
    (mixed telemetry+tribology alerts can carry several signals in one row).
    One alert must size exactly one treemap leaf - so only the first value is
    kept and the rest are intentionally dropped here, rather than exploding
    one alert into multiple leaves.
    """
    if trigger_var is None or (not isinstance(trigger_var, (list, tuple, set)) and pd.isna(trigger_var)):
        return None
    parsed = trigger_var
    if isinstance(parsed, str):
        try:
            parsed = ast.literal_eval(parsed)
        except (ValueError, SyntaxError):
            pass
    if isinstance(parsed, (list, tuple, set)):
        parsed = next(iter(parsed), None)
    if parsed is None:
        return None
    signal_key = str(parsed).strip()
    return signal_key or None


def _first_signal_display(trigger_var) -> Optional[str]:
    """Return the Spanish display label for `first_signal_key`."""
    key = first_signal_key(trigger_var)
    if key is None:
        return None
    return FEATURE_NAMES_ES.get(key, key)


# Filter value for alerts that carry no trigger signal. The treemap draws them as a
# leaf like any other, so that leaf needs a clickable, non-empty filter value (an empty
# one would read as "no filter").
NO_SIGNAL_KEY = '__sin_senal__'

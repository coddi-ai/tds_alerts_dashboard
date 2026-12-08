"""Sistema and Subsistema of a V2 alert.

**Sistema** is ``alerts.component_display_es``, except that Transmisión, Diferencial and Convertidor
de torque group under "Tren de fuerza" (the legacy page already grouped them there). The colour of
each system is the fixed one of spec 1 (:data:`dashboard.components.alerts_charts.SYSTEM_COLOR_TABLE`).

**Subsistema** is the first rule that applies (``alert_group`` is always ``ALL``: it is never used):

1. the component is grouped under Tren de fuerza: the component's own name;
2. the trigger is oil: the oil compartment of the trigger sample;
3. the trigger is telemetry: ``subsystem`` of the trigger pre-alert, else ``subsystem`` of the
   trigger signal in ``signal_daily``;
4. otherwise there is none ("Sin subsistema": expected for several CDA components and for EMIN).

The value kept here is the stored one (a code such as ``COOLING``, a component name, a compartment);
the Spanish or English label is applied where it is drawn, so a cached frame serves both languages.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Optional

import pandas as pd

POWERTRAIN_SYSTEM = "Tren de fuerza"
POWERTRAIN_COMPONENT_CODES = frozenset({"TRANSMISSION", "DIFFERENTIAL", "TORQUE_CONVERTER"})

# The codes the telemetry pipeline writes in `subsystem`, in the order they are listed in the spec.
SUBSYSTEM_CODES = ("COOLING", "ECU", "LUBRICATION", "INTAKE", "CYLINDERS", "EXHAUST", "TURBO")

TELEMETRY = "TELEMETRY"
OIL = "OIL"


def _fold(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value).strip().casefold())
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


_POWERTRAIN_NAMES = frozenset({"transmision", "diferencial", "convertidor de torque"})


def _missing(value: Any) -> bool:
    return value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)) or not str(value).strip()


def is_powertrain(component_code: Any, display_name: Any) -> bool:
    """Is the component one of those grouped under Tren de fuerza (by code or by displayed name)?"""
    if not _missing(component_code) and str(component_code).strip().upper() in POWERTRAIN_COMPONENT_CODES:
        return True
    return not _missing(display_name) and _fold(display_name) in _POWERTRAIN_NAMES


def sistema_of(component_code: Any, display_name: Any) -> Optional[str]:
    """The Sistema of an alert (None when the alert carries no component name)."""
    if is_powertrain(component_code, display_name):
        return POWERTRAIN_SYSTEM
    return None if _missing(display_name) else str(display_name).strip()


def sentence_case(name: Any) -> Optional[str]:
    """``MOTOR DIESEL`` -> ``Motor diesel``: how an oil compartment is shown as a Subsistema."""
    if _missing(name):
        return None
    text = " ".join(str(name).split())
    return text[:1].upper() + text[1:].lower()


def subsistema_of(
    *,
    component_code: Any,
    display_name: Any,
    trigger_source: Any,
    oil_compartment: Any = None,
    pre_alert_subsystem: Any = None,
    signal_subsystem: Any = None,
) -> Optional[str]:
    """The stored Subsistema of an alert, or None for "Sin subsistema" (rules in the module docstring)."""
    if is_powertrain(component_code, display_name):
        return None if _missing(display_name) else str(display_name).strip()
    source = str(trigger_source or "").strip().upper()
    if source == OIL:
        return sentence_case(oil_compartment)
    if source == TELEMETRY:
        for candidate in (pre_alert_subsystem, signal_subsystem):
            if not _missing(candidate):
                return str(candidate).strip()
    return None

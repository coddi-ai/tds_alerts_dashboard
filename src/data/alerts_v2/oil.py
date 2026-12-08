"""The oil sample behind a V2 alert.

* An **oil-triggered** alert shows its trigger sample (the ``OIL_SAMPLE`` / ``TRIGGER`` evidence:
  ``keys.sample_number`` -> ``classified.sampleNumber``), marked "muestra gatillo".
* A **telemetry-triggered** alert shows the ``OIL_SAMPLE`` evidence when it carries one (none
  today), else the last sample of its unit and compartment reported by the alert date (spec 1's rule,
  :func:`src.data.alert_oil_sample.last_sample_in_compartment`), using ``alert_date``.

The compartment comes from the V2 table ``config/alert_oil_compartments_v2.yaml``: (component, position)
-> ``componentName``. It is explicit; a pair that is missing or set to ``null`` has no compartment,
and the page then says oil does not apply instead of guessing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import pandas as pd
import yaml

from src.data import alert_oil_sample
from src.data.alerts_v2 import config
from src.data.unit_ids import unit_matches

logger = logging.getLogger(__name__)

UNMAPPED = alert_oil_sample.UNMAPPED
NOT_REPORTED = alert_oil_sample.NOT_REPORTED
NO_OIL_DATA = alert_oil_sample.NO_OIL_DATA
TRIGGER_NOT_FOUND = "trigger_not_found"   # the trigger sample is not in the oil report


def _fold(value: Any) -> str:
    return alert_oil_sample._fold(value)


@lru_cache(maxsize=4)
def _load_table(path: str, _mtime_ns: int) -> Dict[Tuple[str, str, str], Optional[str]]:
    with open(path, encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    if not isinstance(raw, dict):
        raise ValueError("the top level must map each client to its components")
    table: Dict[Tuple[str, str, str], Optional[str]] = {}
    for client, components in raw.items():
        if not isinstance(components, dict):
            raise ValueError(f"'{client}' must map each component to its positions")
        for component, positions in components.items():
            if not isinstance(positions, dict):
                raise ValueError(f"'{client}' / '{component}' must map each position to a compartment")
            for position, compartment in positions.items():
                if compartment is not None and not (isinstance(compartment, str) and compartment.strip()):
                    raise ValueError(f"'{client}' / '{component}' / '{position}' must be a compartment name or null")
                table[(_fold(client), _fold(component), _fold(position))] = compartment.strip() if compartment else None
    return table


def compartment_table() -> Dict[Tuple[str, str, str], Optional[str]]:
    """The table as read from its file (re-read when it changes). A missing or broken file is logged
    and reads as "no compartment for anything": the page must not fail because of it."""
    path = Path(config.oil_compartments_path())
    try:
        return _load_table(str(path), path.stat().st_mtime_ns)
    except FileNotFoundError:
        logger.error("alerts v2: %s not found; oil does not apply to any component", path)
    except (ValueError, yaml.YAMLError, OSError) as exc:
        logger.error("alerts v2: %s is not usable (%s); oil does not apply to any component", path, exc)
    return {}


def compartment(client: Any, component: Any, position: Any) -> Optional[str]:
    """The oil ``componentName`` of a V2 (component, position), or None when it has none."""
    if component is None or (not isinstance(component, (list, tuple)) and pd.isna(component)):
        return None
    table = compartment_table()
    pos = "ALL" if position is None or (not isinstance(position, (list, tuple)) and pd.isna(position)) or not str(position).strip() else position
    found = table.get((_fold(client), _fold(component), _fold(pos)))
    if found is None and _fold(pos) != "all":
        # A wheel position that is not listed does not fall back to the component's `ALL`: a
        # position that was not settled stays unsettled.
        return None
    return found


@dataclass(frozen=True)
class OilContext:
    """What the oil section shows for an alert."""

    sample: Optional[pd.Series]        # the oil row, or None
    compartment: Optional[str]         # the compartment looked at (None when the component has none)
    reason: str = ""                   # why there is no sample (UNMAPPED / NOT_REPORTED / ...)
    is_trigger: bool = False           # the sample is the alert's trigger sample
    newer: Optional[pd.Series] = None  # first sample reported after the alert ("Información posterior")

    @property
    def status(self) -> Optional[str]:
        if self.sample is None:
            return None
        value = self.sample.get("report_status")
        return None if value is None or pd.isna(value) else str(value)


def sample_by_number(oil: Optional[pd.DataFrame], sample_number: Any) -> Optional[pd.Series]:
    if oil is None or oil.empty or sample_number is None or pd.isna(sample_number):
        return None
    wanted = str(sample_number).strip()
    matches = oil[oil["sampleNumber"].astype(str).str.strip().eq(wanted)]
    return None if matches.empty else matches.iloc[-1]


def oil_context(
    oil: Optional[pd.DataFrame], client: Any, *, component: Any, position: Any, unit: Any, alert_date: Any,
    trigger_sample_number: Any = None, evidence_sample_number: Any = None,
) -> OilContext:
    """Resolve the oil sample of an alert (rules in the module docstring).

    ``trigger_sample_number`` is the oil trigger's sample, ``evidence_sample_number`` an
    ``OIL_SAMPLE`` evidence of a telemetry-triggered alert (None when there is none).
    """
    mapped = compartment(client, component, position)
    explicit = trigger_sample_number if trigger_sample_number not in (None, "") else evidence_sample_number
    if explicit not in (None, ""):
        sample = sample_by_number(oil, explicit)
        if sample is None:
            return OilContext(None, mapped or None, TRIGGER_NOT_FOUND, is_trigger=trigger_sample_number not in (None, ""))
        name = str(sample.get("componentName") or mapped or "") or None
        newer = alert_oil_sample.first_sample_reported_after(oil, name, unit, sample.get("reportDate")) if name else None
        return OilContext(sample, name, "", is_trigger=trigger_sample_number not in (None, ""), newer=newer)
    if mapped is None:
        return OilContext(None, None, UNMAPPED)
    found = alert_oil_sample.last_sample_in_compartment(oil, mapped, unit, alert_date)
    newer = None
    if found.sample is not None or found.reason == NOT_REPORTED:
        newer = alert_oil_sample.first_sample_reported_after(oil, mapped, unit, alert_date)
    return OilContext(found.sample, found.compartment, found.reason, newer=newer)


def trigger_sample_number(evidence: Optional[pd.DataFrame], role: str = "TRIGGER") -> Optional[str]:
    """``keys.sample_number`` of the ``OIL_SAMPLE`` evidence with ``role`` (None when there is none)."""
    from src.data.alerts_v2.store import parse_json

    if evidence is None or evidence.empty:
        return None
    rows = evidence[evidence["ref_type"].eq("OIL_SAMPLE") & evidence["role"].eq(role)]
    for keys in rows["keys"]:
        number = parse_json(keys).get("sample_number")
        if number not in (None, ""):
            return str(number)
    return None


def sample_belongs_to_unit(sample: Optional[pd.Series], unit: Any) -> bool:
    """Sanity check used by tests: the oil row is of the alert's unit (spellings aside)."""
    if sample is None:
        return False
    return bool(unit_matches(pd.Series([sample.get("unitId")]), unit).iloc[0])

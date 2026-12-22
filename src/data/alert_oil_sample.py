"""The oil sample shown with an alert that does not reference one.

The Vista Detallada of an alert always carries an "Análisis de aceite" section. An alert that
references a sample (``TribologyID``) shows that sample. Any other alert shows the **last sample**
of its unit and oil compartment as of the alert date, so a technician looking at a telemetry alert
can see that the oil was Normal (or not).

Two rules live here, both pure (no Dash, no I/O beyond the config file):

* **Which compartment.** An explicit table per client, ``config/alert_oil_compartments.yaml``:
  (``sistema``, ``componente``) of the alert -> ``componentName`` of the oil report. Names are
  never compared for similarity; a pair that is missing, or set to ``null``, has no compartment.
* **Which sample.** Of the oil rows of the same unit and compartment, those with a ``reportDate``
  on or before the alert date (dates only, no time), then the one with the latest ``sampleDate``.
  A sample reported after the alert is never used, however recent its ``sampleDate``.
"""

from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import pandas as pd
import yaml

from src.data.unit_ids import unit_matches
from src.utils.date_utils import to_local_naive, to_utc_naive

logger = logging.getLogger(__name__)

# Patched by tests, like `src.data.unit_filter.CONFIG_PATH`.
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "alert_oil_compartments.yaml"

# Why a lookup found no sample.
UNMAPPED = "unmapped"            # the alert's component has no oil compartment in the table
NOT_REPORTED = "not_reported"    # mapped, but nothing of that unit/compartment was reported by the alert date
NO_OIL_DATA = "no_oil_data"      # mapped, but the client has no oil data at all


class OilCompartmentTableError(Exception):
    """``config/alert_oil_compartments.yaml`` exists but is not a valid table."""


def _fold(value: Any) -> str:
    """Case- and accent-insensitive, single-spaced form of a stored name."""
    text = unicodedata.normalize("NFKD", str(value).strip().casefold())
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


def _parse(raw: Any, source: str) -> Dict[Tuple[str, str, str], Optional[str]]:
    """``{(client, sistema, componente): compartment | None}``, every name folded."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise OilCompartmentTableError(f"{source}: the top level must map each client to its systems")
    table: Dict[Tuple[str, str, str], Optional[str]] = {}
    for client, systems in raw.items():
        if not isinstance(systems, dict):
            raise OilCompartmentTableError(f"{source}: '{client}' must map each sistema to its components")
        for system, components in systems.items():
            if not isinstance(components, dict):
                raise OilCompartmentTableError(f"{source}: '{client}' / '{system}' must map each componente to a compartment")
            for component, compartment in components.items():
                if compartment is not None and not (isinstance(compartment, str) and compartment.strip()):
                    raise OilCompartmentTableError(
                        f"{source}: '{client}' / '{system}' / '{component}' must be an oil compartment name or null"
                    )
                key = (_fold(client), _fold(system), _fold(component))
                if key in table and table[key] != (compartment and compartment.strip()):
                    raise OilCompartmentTableError(f"{source}: '{client}' / '{system}' / '{component}' is listed twice")
                table[key] = compartment.strip() if compartment else None
    return table


@lru_cache(maxsize=4)
def _load_table(path: str, mtime_ns: int) -> Dict[Tuple[str, str, str], Optional[str]]:
    with open(path, encoding="utf-8") as handle:
        return _parse(yaml.safe_load(handle), path)


def compartment_table() -> Dict[Tuple[str, str, str], Optional[str]]:
    """The table as read from the config file (re-read when the file changes).

    A missing or unreadable file must not break the Vista Detallada: it is logged and every
    component then reads as "without a compartment"."""
    path = Path(CONFIG_PATH)
    try:
        return _load_table(str(path), path.stat().st_mtime_ns)
    except FileNotFoundError:
        logger.error("alert oil compartments: %s not found; every component reads as unmapped", path)
    except (OilCompartmentTableError, yaml.YAMLError, OSError) as exc:
        logger.error("alert oil compartments: %s is not usable (%s); every component reads as unmapped", path, exc)
    return {}


def oil_compartment(client: Any, sistema: Any, componente: Any) -> Optional[str]:
    """The oil ``componentName`` an alert's component belongs to, or ``None`` when the table does
    not give it one."""
    if pd.isna(sistema) or pd.isna(componente):
        return None
    return compartment_table().get((_fold(client), _fold(sistema), _fold(componente)))


def alert_local_date(timestamp: Any) -> Optional[pd.Timestamp]:
    """The calendar day of an alert as the Vista Detallada header shows it (Chile wall clock), at
    midnight; ``None`` when the alert has no usable timestamp."""
    if timestamp is None or pd.isna(timestamp):
        return None
    try:
        utc = to_utc_naive(pd.Series([timestamp]))
        if utc.isna().all():
            return None
        return to_local_naive(utc).iloc[0].normalize()
    except (TypeError, ValueError):
        return None  # an unparseable timestamp has no day to compare with


@dataclass(frozen=True)
class OilSampleLookup:
    """Result of :func:`last_oil_sample`: the sample, or why there is none."""

    sample: Optional[pd.Series]
    compartment: Optional[str]
    reason: str = ""   # "" when a sample was found, else UNMAPPED / NOT_REPORTED / NO_OIL_DATA


def last_oil_sample(
    oil: Optional[pd.DataFrame], client: Any, unit: Any, sistema: Any, componente: Any, alert_date: Any,
) -> OilSampleLookup:
    """The last oil sample of the alert's unit and compartment that was reported by the alert date.

    ``alert_date`` is the alert's calendar day (see :func:`alert_local_date`); only dates are
    compared, so a sample reported at 14:35 on the alert's day counts. The unit is matched across
    spellings (``BULL-027`` in the alert, ``BULL_027`` in the oil report).
    """
    compartment = oil_compartment(client, sistema, componente)
    if compartment is None:
        return OilSampleLookup(None, None, UNMAPPED)
    return last_sample_in_compartment(oil, compartment, unit, alert_date)


def last_sample_in_compartment(oil: Optional[pd.DataFrame], compartment: str, unit: Any, alert_date: Any) -> OilSampleLookup:
    """:func:`last_oil_sample` once the compartment is known: the last sample of ``unit`` in
    ``compartment`` that was reported by ``alert_date`` (the V2 page names the compartment from its
    own component table and shares this half)."""
    if oil is None or oil.empty:
        return OilSampleLookup(None, compartment, NO_OIL_DATA)
    if alert_date is None or pd.isna(alert_date):
        return OilSampleLookup(None, compartment, NOT_REPORTED)

    target = _fold(compartment)
    names = oil["componentName"].astype(str)
    in_scope = oil[unit_matches(oil["unitId"], unit) & names.map(_fold).eq(target)]
    reported = pd.to_datetime(in_scope["reportDate"], errors="coerce").dt.normalize()
    candidates = in_scope[reported.le(pd.Timestamp(alert_date).normalize()).fillna(False)].copy()
    if candidates.empty:
        return OilSampleLookup(None, compartment, NOT_REPORTED)
    candidates["_sample_day"] = pd.to_datetime(candidates["sampleDate"], errors="coerce")
    candidates["_report_day"] = pd.to_datetime(candidates["reportDate"], errors="coerce")
    # Latest sampleDate; a tie goes to the later report, then to the higher sample number, so the
    # pick never depends on the row order of the file.
    candidates["_sample_key"] = candidates["sampleNumber"].astype(str)
    latest = candidates.sort_values(["_sample_day", "_report_day", "_sample_key"], na_position="first").iloc[-1]
    return OilSampleLookup(latest.drop(labels=["_sample_day", "_report_day", "_sample_key"]), compartment)


def days_before_alert(sample_date: Any, alert_date: Any) -> Optional[int]:
    """Whole days from the sample's day to the alert's day; ``None`` when either is unknown."""
    if sample_date is None or alert_date is None or pd.isna(sample_date) or pd.isna(alert_date):
        return None
    return int((pd.Timestamp(alert_date).normalize() - pd.Timestamp(sample_date).normalize()).days)


def first_sample_reported_after(oil: Optional[pd.DataFrame], compartment: str, unit: Any, report_date: Any) -> Optional[pd.Series]:
    """The first sample of ``unit`` in ``compartment`` reported after ``report_date`` (dates only):
    the information that came after an alert, kept apart from what the alert was built on."""
    if oil is None or oil.empty or report_date is None or pd.isna(report_date):
        return None
    names = oil["componentName"].astype(str)
    in_scope = oil[unit_matches(oil["unitId"], unit) & names.map(_fold).eq(_fold(compartment))]
    reported = pd.to_datetime(in_scope["reportDate"], errors="coerce").dt.normalize()
    later = in_scope[reported.gt(pd.Timestamp(report_date).normalize()).fillna(False)].copy()
    if later.empty:
        return None
    later["_report_day"] = pd.to_datetime(later["reportDate"], errors="coerce")
    later["_sample_day"] = pd.to_datetime(later["sampleDate"], errors="coerce")
    return later.sort_values(["_report_day", "_sample_day"]).iloc[0].drop(labels=["_report_day", "_sample_day"])

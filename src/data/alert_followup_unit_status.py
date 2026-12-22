"""The status of a unit in Seguimiento de alertas: where it comes from and how it is read (UI spec v2 §2.A.1).

The pill on cards, lists and the unit header, the "Estado" filter, the KPI subtitle and the ordering all use ONE status per
unit, read **when the page is drawn** (never stored in a follow-up event, so it cannot go stale). The source is a per-client
setting (``config/alert_followup.yaml: status_source``):

* ``fleet_history`` - the unit status of the Histórico de flota tab (EMIN). The level of a unit is read with the tab's own
  function (``dashboard.components.emin_fleet.row_level``) from the same delivery the tab opens, so both screens always
  agree. Crítico is Anormal; Alerta is Alerta; the two quiet levels (Seguimiento, Normal) are Normal; a unit the model did
  not evaluate has no status.
* ``general`` - the ``estado`` of the General tab (``fleet_status``), for clients that have no Histórico de flota.

A unit with open alertas but no status is "Sin estado" (neutral, listed last); it is never hidden.

No Dash import at module level: the one function reused from the tab is imported when first needed.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional

from src.data.alert_followup_config import (
    ALERTA,
    ANORMAL,
    STATUS_SOURCE_FLEET_HISTORY,
    STATUS_SOURCE_GENERAL,
    client_config,
)
from src.data.unit_ids import unit_key

logger = logging.getLogger(__name__)

NORMAL = "normal"
NO_STATUS = "none"                       # "Sin estado"
UNIT_STATUSES = (ANORMAL, ALERTA, NORMAL, NO_STATUS)     # the display and sort order
RANK = {status: index for index, status in enumerate(UNIT_STATUSES)}

# Condition-model level of the Histórico de flota tab -> unit status (Crítico = Anormal).
LEVEL_STATUS = {"critical": ANORMAL, "alert": ALERTA, "monitor": NORMAL, "clear": NORMAL}
# The General tab's ``estado`` values.
GENERAL_STATUS = {"anormal": ANORMAL, "crítico": ANORMAL, "critico": ANORMAL, "alerta": ALERTA, "normal": NORMAL}

CACHE_SECONDS = 15.0


@dataclass
class UnitStatuses:
    source: str                                            # fleet_history | general
    by_unit: Dict[str, str] = field(default_factory=dict)  # unit_key -> status
    week: Optional[str] = None                             # fleet_history: the ISO week of the delivery, "2026-W51"
    available: bool = False
    error: str = ""

    def status(self, unit: str) -> str:
        return self.by_unit.get(unit_key(unit), NO_STATUS)

    @property
    def signature(self) -> tuple:
        """What a cached review must be keyed on: the source, the week and every unit's status."""
        return (self.source, self.week or "", hash(tuple(sorted(self.by_unit.items()))))

    @property
    def week_number(self) -> str:
        """``"51"`` for ``"2026-W51"`` (the chip says "semana 51"); empty when unknown."""
        return self.week.rsplit("W", 1)[-1].lstrip("0") if self.week and "W" in self.week else ""


def rank(status: str) -> int:
    return RANK.get(status, RANK[NO_STATUS])


# --------------------------------------------------------------------------- readers


def _fleet_history() -> UnitStatuses:
    """The levels of the delivery the Histórico de flota tab opens, through the tab's own functions."""
    from dashboard.components.emin_fleet import row_level          # the tab's rule: not re-implemented here
    from src.data.emin_historical import InvalidHistoricalBundle, select_emin_historical

    try:
        bundle = select_emin_historical().bundle
    except (FileNotFoundError, InvalidHistoricalBundle, OSError) as exc:
        return UnitStatuses(STATUS_SOURCE_FLEET_HISTORY, error=f"{type(exc).__name__}")
    report = bundle.beta_report
    if not report or report.get("analysis_start") != "2024-01-01":      # the tab only shows a report of this scope
        return UnitStatuses(STATUS_SOURCE_FLEET_HISTORY, error="no usable Beta report")
    model = report.get("condition_model")
    if not isinstance(model, dict) or not isinstance(model.get("rows"), list):
        return UnitStatuses(STATUS_SOURCE_FLEET_HISTORY, error="no condition model")
    eligible = {row["unit"] for row in report.get("rows") or []}
    by_unit: Dict[str, str] = {}
    for row in model["rows"]:
        if row.get("unit") not in eligible:
            continue
        level = row_level(row, model)
        by_unit[unit_key(row["unit"])] = LEVEL_STATUS.get(str(level or "").lower(), NO_STATUS)
    week = str((report.get("cutoff") or {}).get("week") or getattr(bundle, "week", "") or "") or None
    return UnitStatuses(STATUS_SOURCE_FLEET_HISTORY, by_unit, week, True)


def _general(client: str) -> UnitStatuses:
    from src.data import fleet_status

    try:
        frame = fleet_status.load_fleet_status(client)
    except Exception as exc:  # noqa: BLE001 - a missing / unreadable golden file: every unit is "Sin estado"
        return UnitStatuses(STATUS_SOURCE_GENERAL, error=f"{type(exc).__name__}")
    if frame is None or frame.empty or "unit_id" not in frame.columns or "estado" not in frame.columns:
        return UnitStatuses(STATUS_SOURCE_GENERAL, error="no fleet status")
    by_unit = {unit_key(unit): GENERAL_STATUS.get(str(estado or "").strip().lower(), NO_STATUS)
               for unit, estado in zip(frame["unit_id"], frame["estado"])}
    return UnitStatuses(STATUS_SOURCE_GENERAL, by_unit, None, True)


# --------------------------------------------------------------------------- public API

_lock = threading.Lock()
_cache: Dict[tuple, tuple] = {}


def source_of(client: str) -> str:
    cfg = client_config(client)
    return cfg.status_source if cfg else STATUS_SOURCE_GENERAL


def load_unit_statuses(client: str) -> UnitStatuses:
    """The statuses of every unit of ``client``, as the current viewer may see them. Kept a few seconds only (one render
    asks for them from several callbacks), so a new delivery shows up on the next click, with no pipeline run."""
    from src.data import unit_filter

    client = str(client or "").strip().lower()
    source = source_of(client)
    key = (client, source, unit_filter.scope_token(client))
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        result = _fleet_history() if source == STATUS_SOURCE_FLEET_HISTORY else _general(client)
    except Exception as exc:  # noqa: BLE001 - the screen must open even when the status source is broken
        logger.exception("alert follow-up: the unit status (%s) of %s could not be read", source, client)
        result = UnitStatuses(source, error=f"{type(exc).__name__}")
    with _lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = (now, result)
    return result


def reset_cache() -> None:
    with _lock:
        _cache.clear()

"""Telemetry health views: the read path of *Monitoreo: Telemetría* (telemetry ETL, D-112).

The telemetry ETL publishes, per client, under one S3 root that the start-up mirror copies below the data
root (``MultiTechnique Alerts/<root>/`` -> ``data/<root>/``)::

    telemetry/{client}/gold/health_snapshot/{units,components,groups,signals,freshness,analyses}/
        part-0.parquet + _manifest.json        small files of ONE day, overwritten by each publication
    telemetry/{client}/gold/signal_daily/month=YYYY-MM/
        part-0.parquet + _manifest.json        one row per unit × signal × operating state × local day

The page reads only these. ``health_snapshot`` answers the fleet, unit, component, group and signal views;
``signal_daily`` the evidence chart. Nothing is recomputed here: statuses, priorities, reasons and texts
come as published (the ETL's ``health_views.md`` explains them).

Which root
----------
``TELEMETRY_HEALTH_ROOT`` names the folder below the data root: ``_prueba_modelo_v2`` (the test root,
default for now) or ``""``/``"."`` for the production root, which the mirror copies to the data root itself.

Scope
-----
Files are read and cached whole; the unit filter of the viewer is applied to what each call returns
(``unit_filter.restrict_frame``), as in the other loaders. The cache key of anything derived from a snapshot
is :attr:`HealthSnapshot.cache_key`, which already includes the viewer's scope.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

import pandas as pd
import pyarrow.dataset as ds
import yaml

from src.data import unit_filter
from src.data.loaders import _data_path
from src.utils.logger import get_logger

logger = get_logger(__name__)

ROOT_ENV = "TELEMETRY_HEALTH_ROOT"
DEFAULT_ROOT = "_prueba_modelo_v2"
SNAPSHOT_FILES = ("units", "components", "groups", "signals", "freshness", "analyses")
# The frames that carry units; freshness is one row per client and is not narrowed.
UNIT_COLUMN = {"units": "unit_id", "components": "unit_id", "groups": "unit_id", "signals": "unit_id",
               "analyses": "unit_id"}
ALL_STATES = "ALL"          # signal_daily's row over every evaluable minute of the day

STATUS_ORDER = {"ABNORMAL": 0, "WARNING": 1, "INSUFFICIENT_DATA": 2, "NORMAL": 3}
PRIORITY_ORDER = {"IMMEDIATE": 0, "SCHEDULE": 1, "WATCH": 2, "ROUTINE": 3}


def root_name() -> str:
    """The folder of TELEMETRY_HEALTH_ROOT below the data root; ``""`` for the production root."""
    name = os.getenv(ROOT_ENV, DEFAULT_ROOT).strip().strip("/")
    return "" if name in ("", ".") else name


def health_root() -> Path:
    """The folder that holds ``telemetry/{client}/gold/...`` for the health views."""
    name = root_name()
    return _data_path(name) if name else _data_path()


def gold_dir(client: str) -> Path:
    return health_root() / "telemetry" / (client or "").lower() / "gold"


def _manifest(folder: Path) -> Optional[dict]:
    path = folder / "_manifest.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        logger.warning("Unreadable health manifest %s: %s", path, error)
        return None


def _snapshot_versions(client: str) -> tuple:
    """(name, content_sha256) of each published snapshot file: changes whenever a file is replaced."""
    base = gold_dir(client) / "health_snapshot"
    return tuple((name, (_manifest(base / name) or {}).get("content_sha256", "")) for name in SNAPSHOT_FILES)


@lru_cache(maxsize=8)
def _read_snapshot(client: str, versions: tuple) -> dict:
    """The whole files of one client at the given versions (the key retires a replaced publication)."""
    base = gold_dir(client) / "health_snapshot"
    frames = {}
    for name, sha in versions:
        path = base / name / "part-0.parquet"
        if not sha or not path.is_file():
            frames[name] = pd.DataFrame()
            continue
        try:
            frames[name] = pd.read_parquet(path)
        except Exception as error:      # a broken file shows as "no data", never as a crash of the page
            logger.warning("Unreadable health snapshot %s: %s", path, error)
            frames[name] = pd.DataFrame()
    return frames


@dataclass(frozen=True)
class HealthSnapshot:
    client: str
    cache_key: str
    snapshot_date: Optional[date]
    run_id: Optional[str]
    units: pd.DataFrame = field(default_factory=pd.DataFrame)
    components: pd.DataFrame = field(default_factory=pd.DataFrame)
    groups: pd.DataFrame = field(default_factory=pd.DataFrame)
    signals: pd.DataFrame = field(default_factory=pd.DataFrame)
    freshness: pd.DataFrame = field(default_factory=pd.DataFrame)
    analyses: pd.DataFrame = field(default_factory=pd.DataFrame)

    @property
    def available(self) -> bool:
        return not self.units.empty

    def analysis(self, level: str, unit_id: str, component: str | None = None, position: str | None = None,
                 signal_id: str | None = None) -> Optional[dict]:
        """The text row of one subject (``level`` SIGNAL, COMPONENT or UNIT), or ``None``."""
        frame = self.analyses
        if frame.empty:
            return None
        hit = frame["level"].eq(level) & frame["unit_id"].eq(unit_id)
        if component is not None and "component" in frame:
            hit &= frame["component"].eq(component)
        if position is not None and "position" in frame:
            hit &= frame["position"].fillna("").eq(position or "")
        if signal_id is not None and "signal_id" in frame:
            hit &= frame["signal_id"].eq(signal_id)
        rows = frame[hit]
        return None if rows.empty else rows.iloc[0].to_dict()


def _first_date(frame: pd.DataFrame, column: str) -> Optional[date]:
    if frame.empty or column not in frame:
        return None
    values = pd.to_datetime(frame[column].dropna())
    return None if values.empty else values.max().date()


def load_health_snapshot(client: str) -> HealthSnapshot:
    """The published snapshot of a client, narrowed to what the current viewer may see."""
    normalized = (client or "").lower()
    versions = _snapshot_versions(normalized)
    raw = _read_snapshot(normalized, versions)
    frames = {}
    for name in SNAPSHOT_FILES:
        frame = raw.get(name, pd.DataFrame())
        if name in UNIT_COLUMN and not frame.empty:
            frame = unit_filter.restrict_frame(frame, normalized, UNIT_COLUMN[name])
        frames[name] = frame.copy()
    units = frames["units"]
    run_id = str(units["run_id"].iloc[0]) if not units.empty and "run_id" in units else None
    key = "|".join(filter(None, ("/".join(sha for _, sha in versions), unit_filter.scope_token(normalized))))
    return HealthSnapshot(client=normalized, cache_key=key, snapshot_date=_first_date(units, "date"),
                          run_id=run_id, **frames)


# The words of Resumen (config/estado_rules.py) for each health status.
RESUMEN_STATUS = {"ABNORMAL": "Anormal", "WARNING": "Alerta", "NORMAL": "Normal", "INSUFFICIENT_DATA": "Sin Datos"}


def unit_status_map(client: str) -> dict[str, str]:
    """{unit: Resumen status} of the published snapshot: Telemetría's column in Resumen > General."""
    units = load_health_snapshot(client).units
    if units.empty:
        return {}
    return {str(unit): RESUMEN_STATUS.get(status, "Sin Datos")
            for unit, status in zip(units["unit_id"], units["health_status"])}


def equipment_models(client: str) -> dict[str, str]:
    """{unit: model} from ``telemetry/config/{client}/equipment_registry.yaml`` below the data root
    (the snapshot carries no model yet)."""
    path = _data_path("telemetry", "config", (client or "").lower(), "equipment_registry.yaml")
    if not path.is_file():
        return {}
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as error:
        logger.warning("Unreadable equipment registry %s: %s", path, error)
        return {}
    return {item["name"]: item.get("model", "N/D") for item in payload.get("equipments", []) if item.get("name")}


def sort_fleet(units: pd.DataFrame) -> pd.DataFrame:
    """Review order: priority, then status, then longest in its status, then unit."""
    if units.empty:
        return units
    order = units.assign(
        _p=units["review_priority"].map(PRIORITY_ORDER).fillna(len(PRIORITY_ORDER)),
        _s=units["health_status"].map(STATUS_ORDER).fillna(len(STATUS_ORDER)),
        _d=-units["days_in_status"].fillna(0),
    )
    return order.sort_values(["_p", "_s", "_d", "unit_id"]).drop(columns=["_p", "_s", "_d"])


def _months(start: date, end: date) -> list[str]:
    months, current = [], date(start.year, start.month, 1)
    while current <= end:
        months.append(f"month={current:%Y-%m}")
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
    return months


@lru_cache(maxsize=64)
def _read_signal_daily(client: str, unit_id: str, signal_id: str, start: date, end: date, state: str,
                       versions: tuple) -> pd.DataFrame:
    base = gold_dir(client) / "signal_daily"
    files = [base / month / "part-0.parquet" for month, _ in versions if (base / month / "part-0.parquet").is_file()]
    if not files:
        return pd.DataFrame()
    dataset = ds.dataset([str(f) for f in files], format="parquet")
    expression = (ds.field("unit_id") == unit_id) & (ds.field("signal_id") == signal_id)
    if state:
        expression &= ds.field("operating_state") == state
    frame = dataset.to_table(filter=expression).to_pandas()
    if frame.empty:
        return frame
    frame["date"] = pd.to_datetime(frame["date"]).dt.date
    return frame[(frame["date"] >= start) & (frame["date"] <= end)].sort_values("date").reset_index(drop=True)


def load_signal_daily(client: str, unit_id: str, signal_id: str, end: date, days: int = 90,
                      state: str = ALL_STATES) -> pd.DataFrame:
    """Daily rows of one signal for the ``days`` days that end on ``end`` (the evidence chart).

    An empty frame when the unit is out of the viewer's scope, or nothing was published."""
    normalized = (client or "").lower()
    if not unit_filter.is_unit_visible(normalized, unit_id):
        return pd.DataFrame()
    start = end - timedelta(days=days - 1)
    base = gold_dir(normalized) / "signal_daily"
    versions = tuple((month, (_manifest(base / month) or {}).get("content_sha256", ""))
                     for month in _months(start, end))
    return _read_signal_daily(normalized, unit_id, signal_id, start, end, state, versions).copy()


def reset_cache() -> None:
    """Forget the parsed files (tests)."""
    _read_snapshot.cache_clear()
    _read_signal_daily.cache_clear()

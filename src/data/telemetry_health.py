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
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

import pandas as pd
import pyarrow.dataset as ds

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
# The state the evidence card draws readings and limits in (spec v3 R4): the first of these that has rows for the
# signal. Limits belong to an operating state, so the card never asks the reader to choose one. The values are the
# ones signal_daily publishes: Operación of CDA, Potencia of Capstone (O11).
OPERATING_STATE_PRIORITY = ("OPERATIONAL", "POTENCIA")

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


@lru_cache(maxsize=512)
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


# --- D6: the readings of one signal (Tendencia and Distribución) ---------------------------------------------------
#
# The ETL publishes no separate series table. The readings come from the weekly silver files,
# ``telemetry/silver/{client}/Telemetry_Wide_With_States/Week{ww}Year{yyyy}.parquet`` (ISO week; one row per unit and
# minute, one column per signal, plus the operating-state columns). The dashboard reads one unit and one signal at a
# time (column projection and a unit filter) and bins the minutes to ``SERIES_BUCKET_MINUTES`` (median).

SILVER_FOLDER = "Telemetry_Wide_With_States"
SERIES_COLUMNS = ("unit_id", "signal_id", "ts", "value", "operating_state")
SERIES_BUCKET_MINUTES = 10
# The silver column that carries the operating state, and how its values read in signal_daily.
STATE_COLUMN = {"capstone": "EstadoMaquina"}
DEFAULT_STATE_COLUMN = "Estado"
# The coarse ``Estado`` column (CDA) is written in Spanish in silver and in English in signal_daily; the machine-state
# column of Capstone keeps its names (POTENCIA, TRANSICION, RALENTI, ALTA_EN_VACIO).
STATE_ALIASES = {"OPERACIONAL": "OPERATIONAL", "RALENTI": "IDLE", "ND": "UNKNOWN"}
GATE_COLUMN = "AlertGatePassed"   # signal_daily's ALL row counts the minutes that passed the gate, when the file has it


def silver_dir(client: str) -> Path:
    return _data_path("telemetry", "silver", (client or "").lower(), SILVER_FOLDER)


def _state_key(value, aliases: Optional[dict] = None) -> str:
    """The operating state as signal_daily names it: accents off, upper case, spaces as underscores."""
    if value is None or (isinstance(value, float) and value != value):
        return "UNKNOWN"
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    key = "_".join(text.upper().split())
    return (aliases or {}).get(key, key or "UNKNOWN")


def _series_weeks(start: date, end: date) -> list[tuple[int, int]]:
    """The ISO (year, week) pairs that touch ``start`` to ``end``."""
    weeks: list[tuple[int, int]] = []
    day = start
    while day <= end:
        iso = day.isocalendar()
        if (iso[0], iso[1]) not in weeks:
            weeks.append((iso[0], iso[1]))
        day += timedelta(days=1)
    return weeks


def _series_files(client: str, start: date, end: date) -> tuple:
    """The weekly files of the window with their (mtime, size): the cache key of the parsed readings."""
    base = silver_dir(client)
    found = []
    for year, week in _series_weeks(start - timedelta(days=1), end + timedelta(days=2)):
        path = base / f"Week{week:02d}Year{year}.parquet"
        try:
            stat = path.stat()
        except OSError:
            continue
        found.append((str(path), stat.st_mtime_ns, stat.st_size))
    return tuple(found)


def series_published(client: str, end: date, days: int = 90) -> bool:
    """Whether the weekly silver files cover the loaded window for the client (any week of it)."""
    normalized = (client or "").lower()
    return bool(_series_files(normalized, end - timedelta(days=days - 1), end))


def _match_column(names: list[str], wanted: str) -> Optional[str]:
    if wanted in names:
        return wanted
    folded = {name.lower(): name for name in names}
    return folded.get(wanted.lower())


@lru_cache(maxsize=32)
def _read_minutes(client: str, unit_id: str, signal_id: str, files: tuple) -> pd.DataFrame:
    """The minute readings of one unit and signal: ``ts`` (UTC), ``value``, ``state`` and ``gated``."""
    state_column = STATE_COLUMN.get(client, DEFAULT_STATE_COLUMN)
    aliases = STATE_ALIASES if state_column == DEFAULT_STATE_COLUMN else None
    parts = []
    for path, _, _ in files:
        schema = ds.dataset(path, format="parquet").schema.names
        signal = _match_column(schema, signal_id)
        if signal is None or "Fecha" not in schema or "Unit" not in schema:
            continue
        wanted = ["Fecha", signal] + [c for c in (state_column, GATE_COLUMN) if c in schema]
        table = ds.dataset(path, format="parquet").to_table(filter=ds.field("Unit") == unit_id, columns=wanted)
        part = table.to_pandas()
        if part.empty:
            continue
        frame = pd.DataFrame({
            "ts": pd.to_datetime(part["Fecha"], utc=True),          # a timestamp without a zone is UTC (as in CDA)
            "value": pd.to_numeric(part[signal], errors="coerce"),
            "state": part[state_column].map(lambda v: _state_key(v, aliases)) if state_column in part else "UNKNOWN",
            "gated": part[GATE_COLUMN].fillna(False).astype(bool) if GATE_COLUMN in part else True,
        })
        parts.append(frame)
    if not parts:
        return pd.DataFrame(columns=["ts", "value", "state", "gated"])
    frame = pd.concat(parts, ignore_index=True).dropna(subset=["value"])
    return frame.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)


def _bucketed(minutes: pd.DataFrame, unit_id: str, signal_id: str) -> pd.DataFrame:
    if minutes.empty:
        return pd.DataFrame(columns=list(SERIES_COLUMNS))
    bucket = minutes["ts"].dt.floor(f"{SERIES_BUCKET_MINUTES}min").rename("bucket")
    median = minutes["value"].groupby(bucket).median()
    counts = minutes.groupby([bucket, "state"]).size().reset_index(name="n")      # the state of most minutes of the bucket
    dominant = counts.sort_values(["bucket", "n"], ascending=[True, False]).drop_duplicates("bucket").set_index("bucket")["state"]
    frame = pd.DataFrame({"unit_id": unit_id, "signal_id": signal_id, "ts": median.index,
                          "value": median.to_numpy(), "operating_state": dominant.reindex(median.index).to_numpy()})
    return frame[list(SERIES_COLUMNS)].reset_index(drop=True)


def load_signal_series(client: str, unit_id: str, signal_id: str, end: date, days: int = 90,
                       state: str = ALL_STATES) -> pd.DataFrame:
    """The readings (``ts`` UTC, ``value``, ``operating_state``) of one signal for the days that end on ``end``.

    Ten-minute medians of the silver minute data. "ALL" keeps the minutes that passed the alert gate when the file
    has the gate (as signal_daily's ALL row does); a state keeps the minutes of that state. Lazy, for the selected
    signal only. An empty frame when there are no weekly files, the unit is out of the viewer's scope or the signal
    has no readings in that state."""
    normalized = (client or "").lower()
    if not unit_filter.is_unit_visible(normalized, unit_id):
        return pd.DataFrame(columns=list(SERIES_COLUMNS))
    start = end - timedelta(days=days - 1)
    files = _series_files(normalized, start, end)
    if not files:
        return pd.DataFrame(columns=list(SERIES_COLUMNS))
    minutes = _read_minutes(normalized, unit_id, signal_id, files)
    if minutes.empty:
        return pd.DataFrame(columns=list(SERIES_COLUMNS))
    low = pd.Timestamp(start, tz="UTC") - pd.Timedelta(days=1)       # the local day can start the evening before
    high = pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=2)
    minutes = minutes[(minutes["ts"] >= low) & (minutes["ts"] < high)]
    if state and state != ALL_STATES:
        minutes = minutes[minutes["state"] == state]
    else:
        minutes = minutes[minutes["gated"]]
    return _bucketed(minutes, unit_id, signal_id)


def fixed_state(states) -> Optional[str]:
    """The fixed operating state of a signal: the first of ``OPERATING_STATE_PRIORITY`` among the states that have
    rows (readings or daily rows); ``None`` when there is none. There is no fallback to ``ALL``."""
    present = {str(state) for state in states if state is not None and state == state}
    return next((state for state in OPERATING_STATE_PRIORITY if state in present), None)


def reset_cache() -> None:
    """Forget the parsed files (tests)."""
    _read_snapshot.cache_clear()
    _read_signal_daily.cache_clear()
    _read_minutes.cache_clear()

"""Telemetry tables behind a V2 alert: minute signals, limits, daily summaries, events, component
status and the weekly counts of the trend.

Locations come from :mod:`src.data.alerts_v2.config` (the telemetry root of the client, and the live
limits folder). Each reader asks for one unit and one period and filters while reading: a week of
Capstone minutes is 40 MB, the daily summaries have a million rows.

Times are UTC and naive in every frame returned (the dashboard's one representation); the page shows
them in America/Santiago. Days (``date``) are Chile calendar days, as the tables store them.
"""

from __future__ import annotations

import datetime as dt
import logging
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd
import pyarrow.parquet as pq

from src.data.alerts_v2 import config, store
from src.utils.date_utils import to_local_naive

logger = logging.getLogger(__name__)

# Component status values as stored, and the labels the page shows for them.
STATUS_NORMAL, STATUS_WARNING, STATUS_ABNORMAL, STATUS_INSUFFICIENT = "NORMAL", "WARNING", "ABNORMAL", "INSUFFICIENT_DATA"
STATUS_RANK = {STATUS_NORMAL: 0, STATUS_WARNING: 1, STATUS_ABNORMAL: 2}   # worse = higher

# Limit levels, lowest first. Replay data has three, the live rule two.
REPLAY_LEVELS = ("marginal", "condemning", "critical")
LIVE_LEVELS = ("warn", "crit")
LIVE_RULE_ID = "T_LIMIT_SCORE"


def _root(client: Any) -> Optional[Path]:
    return config.telemetry_root(client)


def _table_dir(client: Any, layer: str, name: str) -> Optional[Path]:
    root = _root(client)
    return root / layer / name if root is not None else None


def _parquet_files(folder: Optional[Path]) -> List[Path]:
    if folder is None or not folder.is_dir():
        return []
    return sorted(folder.rglob("*.parquet"))


def _month_key(path: Path) -> Optional[str]:
    for part in path.parts:
        if part.startswith("month="):
            return part[len("month="):]
    return None


def _files_for_months(folder: Optional[Path], start: Optional[dt.date], end: Optional[dt.date]) -> List[Path]:
    """The files of a month-partitioned table whose month overlaps ``[start, end]`` (all when the
    table is not partitioned by month or the range is open)."""
    files = _parquet_files(folder)
    if start is None and end is None:
        return files
    lo = pd.Timestamp(start).strftime("%Y-%m") if start is not None else None
    hi = pd.Timestamp(end).strftime("%Y-%m") if end is not None else None
    kept = []
    for path in files:
        month = _month_key(path)
        if month is None or ((lo is None or month >= lo) and (hi is None or month <= hi)):
            kept.append(path)
    return kept


def _read(files: Sequence[Path], columns: Optional[Sequence[str]], filters=None) -> pd.DataFrame:
    frames = []
    for path in files:
        try:
            wanted = None
            if columns is not None:
                present = set(pq.ParquetFile(path).schema_arrow.names)
                wanted = [column for column in columns if column in present]
            frames.append(pq.read_table(path, columns=wanted, filters=filters).to_pandas())
        except Exception as exc:
            logger.error("alerts v2 telemetry: cannot read %s (%s)", path, exc)
    frames = [frame for frame in frames if not frame.empty]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=list(columns or []))


def naive_utc(series: pd.Series) -> pd.Series:
    converted = pd.to_datetime(series, utc=True, errors="coerce")
    return converted.dt.tz_convert("UTC").dt.tz_localize(None)


def local_day(utc_naive: pd.Series) -> pd.Series:
    """Chile calendar day (midnight) of UTC-naive times."""
    return to_local_naive(utc_naive).dt.normalize()


# ----------------------------------------------------------------------------- signal catalog
@lru_cache(maxsize=8)
def _catalog_cached(files: Tuple[str, ...]) -> pd.DataFrame:
    frame = _read([Path(path) for path in files[:1]], ["unit_id", "model_group", "signal_id", "component", "position", "subsystem"])
    return frame.drop_duplicates(["unit_id", "signal_id"]).reset_index(drop=True) if not frame.empty else frame


def signal_catalog(client: Any) -> pd.DataFrame:
    """``unit_id, model_group, signal_id, component, position, subsystem`` from one daily-summary
    partition (the catalog does not change between months). Empty for a client without signals."""
    files = _parquet_files(_table_dir(client, "gold", "signal_daily"))
    return _catalog_cached(tuple(str(path) for path in files)).copy()


def signal_subsystems(client: Any) -> Dict[str, str]:
    """``{signal_id: subsystem}`` of the signals that have one."""
    catalog = signal_catalog(client)
    if catalog.empty:
        return {}
    known = catalog.dropna(subset=["subsystem"]).drop_duplicates("signal_id")
    return dict(zip(known["signal_id"], known["subsystem"]))


def component_signals(client: Any, unit: str, component: str, position: Optional[str] = None) -> List[str]:
    """The signals of a unit's component (``position`` narrows wheel components), in catalog order."""
    catalog = signal_catalog(client)
    if catalog.empty:
        return []
    rows = catalog[catalog["unit_id"].eq(unit) & catalog["component"].eq(component)]
    if rows.empty:  # the unit may not be in the sampled partition: the component's signals are fleet-wide
        rows = catalog[catalog["component"].eq(component)]
    if position and str(position).upper() != "ALL" and "position" in rows.columns:
        narrowed = rows[rows["position"].eq(position)]
        rows = narrowed if not narrowed.empty else rows
    return list(dict.fromkeys(rows["signal_id"].tolist()))


def model_group(client: Any, unit: str) -> Optional[str]:
    catalog = signal_catalog(client)
    if catalog.empty:
        return None
    rows = catalog[catalog["unit_id"].eq(unit)]
    if not rows.empty:
        return str(rows["model_group"].iloc[0])
    return _group_from_daily(client, unit)


@lru_cache(maxsize=256)
def _group_from_daily(client: str, unit: str) -> Optional[str]:
    """The unit's model group read from its own daily rows (the catalogue is one sampled partition and may not hold the
    unit); the newest month that has the unit wins. None when the unit has no daily row."""
    for path in reversed(_parquet_files(_table_dir(client, "gold", "signal_daily"))):
        try:
            frame = pq.read_table(path, columns=["model_group"], filters=[("unit_id", "=", unit)]).slice(0, 1).to_pandas()
        except Exception as exc:
            logger.error("alerts v2 telemetry: cannot read %s (%s)", path, exc)
            continue
        if not frame.empty:
            return str(frame["model_group"].iloc[0])
    return None


# ----------------------------------------------------------------------------- minute signals
# The minute series comes from the weekly wide files of the telemetry pipeline
# (``telemetry/silver/{client}/Telemetry_Wide_With_States/Week{WW}Year{YYYY}.parquet``, see ``minute_series`` in
# config/alerts_v2.yaml): one row per unit and minute, one column per signal. ``Fecha`` is UTC (Capstone stores the
# zone; CDA stores no zone and its values are UTC: checked against the peak time of the daily events). A file's week
# is not always the UTC week of its rows (Capstone's weeks follow the Chile day), so the files of the day before and
# the day after the window are read too and the rows are cut to the window.
UNIT_COLUMN, TIME_COLUMN = "Unit", "Fecha"
MINUTE_CONTEXT_COLUMNS = {   # not signals: keys, states, GPS and the pipeline's own bookkeeping
    "Fecha", "Unit", "Estado", "EstadoMaquina", "EstadoCarga", "GPSLat", "GPSLon", "GPSElevation", "GroundSpeed",
    "AlertGatePassed", "OperationSessionId", "PreparationElapsedMin", "TriggeredRuleCount", "iso_year", "iso_week",
}
_GPS_RENAMES = {"GPSLat": "gps_lat", "GPSLon": "gps_lon", "GPSElevation": "gps_elevation_m"}


def _iso_weeks(start: pd.Timestamp, end: pd.Timestamp) -> List[Tuple[int, int]]:
    """The ISO (year, week) pairs that touch ``[start - 1 day, end + 1 day]``."""
    weeks: List[Tuple[int, int]] = []
    day = (start - pd.Timedelta(days=1)).normalize()
    last = (end + pd.Timedelta(days=1)).normalize()
    while day <= last:
        iso = day.isocalendar()
        key = (int(iso[0]), int(iso[1]))
        if key not in weeks:
            weeks.append(key)
        day += pd.Timedelta(days=1)
    return weeks


def _week_file(folder: Path, year: int, week: int) -> Path:
    return folder / f"Week{week:02d}Year{year}.parquet"


def state_key(value: Any, aliases: Optional[Dict[str, str]] = None) -> str:
    """An operating state written the way ``limits`` / ``signal_daily`` name it: accents off, upper case, spaces as
    underscores, then the client's renames (``Ralentí`` -> ``RALENTI`` -> ``IDLE``). Missing is ``UNKNOWN``."""
    if value is None or (isinstance(value, float) and value != value) or (not isinstance(value, str) and pd.isna(value)):
        return "UNKNOWN"
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    key = "_".join(text.upper().split()) or "UNKNOWN"
    return (aliases or {}).get(key, key)


def _match_column(names: Sequence[str], wanted: str) -> Optional[str]:
    if wanted in names:
        return wanted
    folded = {name.casefold(): name for name in names}
    return folded.get(str(wanted).casefold())


def _minute_dataset(path: Path):
    import pyarrow.dataset as ds

    return ds.dataset(str(path), format="parquet")


def minute_signals(
    client: Any, unit: str, start_utc: pd.Timestamp, end_utc: pd.Timestamp, signals: Optional[Sequence[str]] = None,
) -> pd.DataFrame:
    """The minute rows of ``unit`` in ``[start_utc, end_utc]`` (UTC, naive): ``ts``, ``operating_state`` (the state
    of the minute, named like the limits), ``gps_lat`` / ``gps_lon`` / ``gps_elevation_m`` and the requested signal
    columns that exist in the files (a signal that is not a column is simply absent). Only the unit, the window and
    the columns asked for are read: a Capstone week has about 400,000 rows and 68 columns. Empty when the client has
    no minute files for the period."""
    folder = config.minute_series_dir(client)
    if folder is None or not folder.is_dir():
        return pd.DataFrame()
    state_column, aliases = config.minute_state(client)
    start, end = pd.Timestamp(start_utc), pd.Timestamp(end_utc)
    frames = []
    for year, week in _iso_weeks(start, end):
        path = _week_file(folder, year, week)
        if not path.is_file():
            continue
        try:
            import pyarrow.dataset as ds

            dataset = _minute_dataset(path)
            names = dataset.schema.names
            if UNIT_COLUMN not in names or TIME_COLUMN not in names:
                continue
            wanted_signals = [name for name in (_match_column(names, signal) for signal in (signals or [])) if name]
            columns = list(dict.fromkeys([TIME_COLUMN, *[c for c in (state_column, *_GPS_RENAMES) if c in names], *wanted_signals]))
            low, high = start.tz_localize("UTC"), end.tz_localize("UTC")
            if str(dataset.schema.field(TIME_COLUMN).type).startswith("timestamp[") and dataset.schema.field(TIME_COLUMN).type.tz is None:
                low, high = start, end        # a file that stores no zone: its values are UTC
            table = dataset.to_table(
                columns=columns, filter=(ds.field(UNIT_COLUMN) == unit) & (ds.field(TIME_COLUMN) >= low) & (ds.field(TIME_COLUMN) <= high),
            )
            frames.append(table.to_pandas())
        except Exception as exc:
            logger.error("alerts v2 telemetry: cannot read %s (%s)", path, exc)
    frames = [frame for frame in frames if not frame.empty]
    if not frames:
        return pd.DataFrame()
    minutes = pd.concat(frames, ignore_index=True)
    out = pd.DataFrame({"ts": naive_utc(minutes[TIME_COLUMN])})
    out["operating_state"] = minutes[state_column].map(lambda value: state_key(value, aliases)) if state_column in minutes.columns else "UNKNOWN"
    for source, target in _GPS_RENAMES.items():
        if source in minutes.columns:
            out[target] = minutes[source]
    for column in minutes.columns:
        if column not in (TIME_COLUMN, state_column, *_GPS_RENAMES):
            out[column] = minutes[column]
    out = out.dropna(subset=["ts"]).drop_duplicates("ts")
    return out.sort_values("ts").reset_index(drop=True)


def minute_columns(client: Any) -> List[str]:
    """The signal columns of the client's newest weekly file (every column that is not a context one)."""
    folder = config.minute_series_dir(client)
    if folder is None or not folder.is_dir():
        return []
    files = sorted(folder.glob("Week*Year*.parquet"), key=lambda p: (p.stem[-4:], p.stem[4:6]))
    if not files:
        return []
    return [name for name in pq.ParquetFile(files[-1]).schema_arrow.names if name not in MINUTE_CONTEXT_COLUMNS]


# ----------------------------------------------------------------------------- limits
def _limits_folder(client: Any, live: bool) -> Optional[Path]:
    return config.live_limits_dir(client) if live else _table_dir(client, "gold", "limits")


@lru_cache(maxsize=16)
def _limits_cached(path: str, _mtime_ns: int) -> pd.DataFrame:
    return pd.read_parquet(path)


def limits_table(client: Any, limits_version: Any, *, live: bool) -> Tuple[pd.DataFrame, Tuple[str, ...]]:
    """The limits of one ``limits_version`` and the level names its rows carry.

    Returns ``(frame, levels)``: ``frame`` has ``model_group, signal_id, operating_state, direction`` and
    one column per level (``marginal / condemning / critical`` for the replay rule, ``warn / crit`` for
    the live one), with ``direction`` normalised to ``ABOVE`` / ``BELOW``. Empty when the version
    cannot be found: the page then says the limits are not available instead of using another version.
    """
    folder = _limits_folder(client, live)
    if folder is None or limits_version is None or str(limits_version).strip() == "":
        return pd.DataFrame(), ()
    path = folder / f"limits_version={str(limits_version).strip()}" / "limits.parquet"
    if not path.is_file():
        return pd.DataFrame(), ()
    frame = _limits_cached(str(path), path.stat().st_mtime_ns).copy()
    levels = LIVE_LEVELS if live else REPLAY_LEVELS
    renamed = {f"{level}_limit": level for level in levels}
    frame = frame.rename(columns=renamed)
    if not all(level in frame.columns for level in levels):
        return pd.DataFrame(), ()
    frame["direction"] = frame["direction"].astype(str).str.upper().replace({"HIGH": "ABOVE", "LOW": "BELOW"})
    return frame[["model_group", "signal_id", "operating_state", "direction", *levels]], levels


def limit_series(minutes: pd.DataFrame, signal_id: str, limits: pd.DataFrame, group: Optional[str]) -> pd.DataFrame:
    """The limits that apply to ``signal_id`` at each minute, by that minute's operating state.

    Returns ``ts, direction, <level columns>``: one row per minute and direction that has limits.
    A minute whose state has no limit simply has no row (the line breaks there instead of carrying a
    limit of another state).
    """
    if minutes.empty or limits.empty or "operating_state" not in minutes.columns:
        return pd.DataFrame()
    rows = limits[limits["signal_id"].eq(signal_id)]
    if group is not None and rows["model_group"].eq(group).any():
        rows = rows[rows["model_group"].eq(group)]
    if rows.empty:
        return pd.DataFrame()
    states = minutes[["ts", "operating_state"]].dropna()
    return states.merge(rows.drop(columns=["model_group", "signal_id"]), on="operating_state", how="inner").sort_values(["direction", "ts"])


# ----------------------------------------------------------------------------- daily summaries
def signal_daily(
    client: Any, unit: str, signals: Sequence[str], start: dt.date, end: dt.date, operating_state: Optional[str] = "ALL",
    extra: Sequence[str] = (),
) -> pd.DataFrame:
    """Daily summaries of ``signals`` of ``unit`` for the Chile days ``[start, end]``.

    Only ``operating_state = ALL`` rows are meant for weekly totals: the per-state rows describe the
    same minutes again, so adding them would count the time twice.
    """
    if not signals:
        return pd.DataFrame()
    filters = [
        ("unit_id", "=", unit), ("signal_id", "in", list(signals)),
        ("date", ">=", pd.Timestamp(start).date()), ("date", "<=", pd.Timestamp(end).date()),
    ]
    if operating_state:
        filters.append(("operating_state", "=", operating_state))
    columns = ["unit_id", "signal_id", "operating_state", "date", "n_minutes", "n_valid", "n_evaluated", "n_marginal", "n_condemning", "n_critical", *extra]
    frame = _read(_files_for_months(_table_dir(client, "gold", "signal_daily"), start, end), columns, filters)
    if not frame.empty:
        frame["date"] = pd.to_datetime(frame["date"])
    return frame


# ----------------------------------------------------------------------------- events
EVENT_COLUMNS = [
    "event_id", "unit_id", "origin", "event_type_id", "event_label", "domain", "component", "position", "subsystem",
    "severity", "ts_start", "ts_end", "duration_minutes", "signal_id", "operating_state_at_peak", "peak_value",
    "peak_ts", "peak_level", "marginal_limit", "condemning_limit", "critical_limit", "limits_version",
]
HIDDEN_EVENT_SEVERITY = "INFO"


def events(
    client: Any, unit: str, start_utc: pd.Timestamp, end_utc: pd.Timestamp, *, component: Optional[str] = None,
    event_ids: Optional[Sequence[str]] = None,
) -> pd.DataFrame:
    """Events of ``unit`` that started in ``[start_utc, end_utc]`` (UTC naive); ``component`` narrows
    them (CDA and Capstone); ``event_ids`` adds events by id whatever their time (the trigger ones)."""
    folder = _table_dir(client, "gold", "events")
    start, end = pd.Timestamp(start_utc), pd.Timestamp(end_utc)
    columns = EVENT_COLUMNS
    # Events are partitioned by the month of their start; the trigger ones may lie outside the range.
    months_start = (start - pd.Timedelta(days=1)).date()
    in_range = _read(
        _files_for_months(folder, months_start, (end + pd.Timedelta(days=1)).date()), columns,
        [("unit_id", "=", unit), ("ts_start", ">=", start.tz_localize("UTC")), ("ts_start", "<=", end.tz_localize("UTC"))],
    )
    if component and not in_range.empty:
        in_range = in_range[in_range["component"].eq(component)]
    if event_ids:
        by_id = _read(_parquet_files(folder), columns, [("event_id", "in", list(event_ids))])
        in_range = pd.concat([in_range, by_id], ignore_index=True) if not in_range.empty else by_id
        in_range = in_range.drop_duplicates("event_id")
    if in_range.empty:
        return in_range
    in_range["ts_start"] = naive_utc(in_range["ts_start"])
    in_range["ts_end"] = naive_utc(in_range["ts_end"])
    return in_range.sort_values("ts_start").reset_index(drop=True)


def events_coverage(client: Any) -> Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """First and last event of the whole events table: the span the weekly event counts can speak for."""
    files = _parquet_files(_table_dir(client, "gold", "events"))
    if not files:
        return None, None
    lows, highs = [], []
    for path in files:
        try:
            statistics = pq.ParquetFile(path).metadata
            column = pq.ParquetFile(path).schema_arrow.names.index("ts_start")
            for group in range(statistics.num_row_groups):
                stats = statistics.row_group(group).column(column).statistics
                if stats is not None and stats.has_min_max:
                    lows.append(pd.Timestamp(stats.min))
                    highs.append(pd.Timestamp(stats.max))
        except Exception as exc:
            logger.error("alerts v2 telemetry: cannot read statistics of %s (%s)", path, exc)
    if not lows:
        return None, None
    low, high = min(lows), max(highs)
    return (low.tz_convert("UTC").tz_localize(None) if low.tzinfo else low), (high.tz_convert("UTC").tz_localize(None) if high.tzinfo else high)


# ----------------------------------------------------------------------------- coverage
def has_signals(client: Any) -> bool:
    """Does the client have signal data (daily summaries, so limits)? EMIN has events only."""
    return bool(_parquet_files(_table_dir(client, "gold", "signal_daily")))


@lru_cache(maxsize=8)
def _known_components_cached(files: Tuple[str, ...], _sig: Tuple) -> frozenset:
    pairs = set()
    for path in files:
        try:
            frame = pq.read_table(path, columns=["component", "position"]).to_pandas()
        except Exception as exc:
            logger.error("alerts v2 telemetry: cannot read %s (%s)", path, exc)
            continue
        pairs.update(zip(frame["component"].astype(str), frame["position"].astype(str)))
    return frozenset(pairs)


def known_components(client: Any) -> frozenset:
    """``{(component, position)}`` the telemetry pipeline publishes a status for: a component outside
    it has no telemetry at all ("No aplica"), as opposed to a day without data ("Sin datos")."""
    files = _parquet_files(_table_dir(client, "gold", "component_status"))
    return _known_components_cached(tuple(str(path) for path in files), store.signature(files))


def covers_component(client: Any, component: Any, position: Any = None) -> bool:
    known = known_components(client)
    if not known or component is None:
        return False
    if position and str(position).strip() and any(c == str(component) and p == str(position) for c, p in known):
        return True
    return any(c == str(component) for c, _ in known)


# ----------------------------------------------------------------------------- component status
def component_status(
    client: Any, unit: str, component: str, position: Optional[str], start: dt.date, end: dt.date,
) -> pd.DataFrame:
    """Component-status rows of ``unit`` / ``component`` / ``position`` for the Chile days ``[start, end]``."""
    filters = [
        ("unit_id", "=", unit), ("component", "=", component),
        ("date", ">=", pd.Timestamp(start).date()), ("date", "<=", pd.Timestamp(end).date()),
    ]
    if position:
        filters.append(("position", "=", position))
    columns = ["unit_id", "component", "position", "date", "status", "status_reason", "evidence_basis"]
    frame = _read(_files_for_months(_table_dir(client, "gold", "component_status"), start, end), columns, filters)
    if not frame.empty:
        frame["date"] = pd.to_datetime(frame["date"])
        frame = frame.sort_values("date").reset_index(drop=True)
    return frame


# ----------------------------------------------------------------------------- pre-alerts
def telemetry_pre_alerts(client: Any, unit: str, component: str, start_utc: pd.Timestamp, end_utc: pd.Timestamp) -> pd.DataFrame:
    """Telemetry pre-alerts of a unit's component observed in ``[start_utc, end_utc]``."""
    files = store.pre_alert_files(client)
    if not files:
        return pd.DataFrame()
    filters = [
        ("unit_id", "=", unit), ("component", "=", component),
        ("observed_at", ">=", pd.Timestamp(start_utc).tz_localize("UTC")), ("observed_at", "<=", pd.Timestamp(end_utc).tz_localize("UTC")),
    ]
    frame = _read(files, ["pre_alert_id", "unit_id", "component", "source", "severity", "observed_at"], filters)
    if frame.empty:
        return frame
    frame = frame[frame["source"].astype(str).str.upper().eq("TELEMETRY")].copy()
    frame["observed_at"] = naive_utc(frame["observed_at"])
    return frame.reset_index(drop=True)


def worst_status(statuses: Iterable[str]) -> Optional[str]:
    """The worst of the ``NORMAL`` / ``WARNING`` / ``ABNORMAL`` values (None when there is none)."""
    ranked = [status for status in statuses if status in STATUS_RANK]
    return max(ranked, key=STATUS_RANK.__getitem__) if ranked else None

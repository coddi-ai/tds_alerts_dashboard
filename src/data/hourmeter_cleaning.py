"""Stage 1 of the hour-meter pipeline: a manufacturer's raw file -> one cleaned row per asset and day.

The manufacturer files are long-format telematics extracts with many measures. Only the engine hour
meter is kept. Readings arrive about twice a day (a lot more for some manufacturers), with gaps, small
backward steps, occasional jumps, and unit codes that differ from the oil data (``BULL-040`` against
``BULL_040``) or change over time. This module reads a file, keeps the hour meter, identifies the unit,
collapses to one row per asset and day and flags what looks wrong. It never fills the days without
readings (the interpolation is Stage 2's job, ``hourmeter_frequency``).

Everything is computed per asset (VIN, or the normalized code without one); assets never mix across
manufacturers because each file is cleaned on its own. All thresholds and column names come from
``config/hourmeter.yaml`` (``hourmeter_config``).

Pure functions over DataFrames (the only I/O is :func:`read_raw`): no Dash, no scheduler.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from src.data.hourmeter_config import ALL_FIELDS, REQUIRED_FIELDS, ClientSettings, FileSettings

FLAG_OK = "ok"
FLAG_RETROCESO = "retroceso"
FLAG_SALTO = "salto"
FLAG_RESET = "reset"
FLAGS = (FLAG_OK, FLAG_RETROCESO, FLAG_SALTO, FLAG_RESET)

DAILY_COLUMNS = [
    "client", "unitId", "assetKey", "unitCode", "manufacturer", "date", "hourmeter", "hourmeterRaw",
    "readings", "gapDays", "epoch", "flag", "sourceFile", "processedAt",
]


class HourmeterFileError(ValueError):
    """A manufacturer file cannot be used: unreadable, or without a required column. The run skips the file
    and is ``partial``."""


@dataclass
class FileReport:
    """What happened to one input file (goes to the run status)."""

    file: str
    manufacturer: str
    rows: int = 0                        # rows of the file
    meter_rows: int = 0                  # rows of the hour-meter measure
    assets: int = 0
    daily_rows: int = 0
    dropped: Dict[str, int] = field(default_factory=dict)
    flag_counts: Dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------------------------

def resolve_columns(names: List[str], settings: FileSettings, file: str) -> Dict[str, Optional[str]]:
    """The file's real column behind each canonical field (first alias present, ignoring case).

    Raises :class:`HourmeterFileError` when a required field has no column."""
    by_lower = {name.casefold(): name for name in names}
    found: Dict[str, Optional[str]] = {}
    for name in ALL_FIELDS:
        found[name] = next((by_lower[alias.casefold()] for alias in settings.columns[name]
                            if alias.casefold() in by_lower), None)
    missing = [name for name in REQUIRED_FIELDS if found[name] is None]
    if missing:
        wanted = "; ".join(f"{name}: {'/'.join(settings.columns[name])}" for name in missing)
        raise HourmeterFileError(f"{file}: required column not found ({wanted})")
    return found


def read_raw(path: Path, settings: FileSettings) -> pd.DataFrame:
    """The file's useful columns, renamed to the canonical fields (``unitCode date measure value timestamp vin``).

    Raises :class:`HourmeterFileError` when the file cannot be read or lacks a required column."""
    try:
        names = pq.read_schema(path).names
    except Exception as exc:  # noqa: BLE001 - corrupt, truncated or not a parquet file
        raise HourmeterFileError(f"{path.name}: cannot be read ({type(exc).__name__}: {exc})") from exc
    found = resolve_columns(names, settings, path.name)
    columns = [column for column in found.values() if column]
    try:
        frame = pd.read_parquet(path, columns=columns)
    except Exception as exc:  # noqa: BLE001
        raise HourmeterFileError(f"{path.name}: cannot be read ({type(exc).__name__}: {exc})") from exc
    frame = frame.rename(columns={real: canonical for canonical, real in found.items() if real})
    for optional in ("timestamp", "vin"):
        if optional not in frame.columns:
            frame[optional] = pd.NA if optional == "vin" else pd.NaT
    return frame


def read_aliases(path: Optional[Path], settings: ClientSettings) -> Dict[str, str]:
    """``unit_aliases.csv`` (``from,to``) as ``{normalized from: normalized to}``; empty without the file."""
    if path is None or not path.is_file():
        return {}
    aliases: Dict[str, str] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            lowered = {str(key).strip().casefold(): value for key, value in row.items() if key}
            source, target = settings.normalize(lowered.get("from")), settings.normalize(lowered.get("to"))
            if source and target:
                aliases[source] = target
    return aliases


# ---------------------------------------------------------------------------------------------
# Cleaning of one asset's series
# ---------------------------------------------------------------------------------------------

def clean_series(days: np.ndarray, raw: np.ndarray, noise: float, jump_per_day: float, jump_extra: float
                 ) -> Tuple[np.ndarray, List[str], np.ndarray, np.ndarray]:
    """Clean one asset's daily readings, in date order.

    ``days`` are day numbers, ``raw`` the last reading of each day. Returns ``(hourmeter, flags, epoch, gap)``.

    * lower than the previous accepted value by at most ``noise`` -> the previous value is kept, ``retroceso``;
    * lower by more -> ``reset`` and a new epoch (hours are not comparable across epochs);
    * higher by more than ``jump_per_day`` x elapsed days + ``jump_extra`` -> kept, ``salto``;
    * otherwise ``ok``. ``gap`` is the days since the previous row (-1 on the first).
    """
    count = len(raw)
    clean = np.empty(count, dtype="float64")
    flags: List[str] = [FLAG_OK] * count
    epoch = np.zeros(count, dtype="int64")
    gap = np.full(count, -1, dtype="int64")
    current_epoch = 0
    for i in range(count):
        if i == 0:
            clean[0] = raw[0]
            continue
        elapsed = int(days[i] - days[i - 1])
        gap[i] = elapsed
        previous, value = clean[i - 1], raw[i]
        if value < previous:
            if previous - value <= noise:
                clean[i] = previous
                flags[i] = FLAG_RETROCESO
            else:
                clean[i] = value
                flags[i] = FLAG_RESET
                current_epoch += 1
        else:
            clean[i] = value
            if value - previous > jump_per_day * elapsed + jump_extra:
                flags[i] = FLAG_SALTO
        epoch[i] = current_epoch
    return clean, flags, epoch, gap


# ---------------------------------------------------------------------------------------------
# One manufacturer
# ---------------------------------------------------------------------------------------------

def _drop(frame: pd.DataFrame, mask: pd.Series, reason: str, dropped: Dict[str, int]) -> pd.DataFrame:
    count = int(mask.sum())
    if count:
        dropped[reason] = dropped.get(reason, 0) + count
    return frame[~mask]


def clean_manufacturer(raw: pd.DataFrame, manufacturer: str, source_file: str, client: str,
                       settings: ClientSettings, file_settings: FileSettings,
                       aliases: Optional[Dict[str, str]] = None,
                       processed_at: Optional[datetime] = None) -> Tuple[pd.DataFrame, FileReport]:
    """Stage 1 for one manufacturer: the cleaned daily frame (``DAILY_COLUMNS``) and what happened to the file.

    ``raw`` is the output of :func:`read_raw`. The steps follow the spec in order: keep the hour meter,
    identify the unit (asset key, then the unit id from the asset's latest code), deduplicate, collapse to
    one row per asset and day, clean each asset's series."""
    report = FileReport(file=source_file, manufacturer=manufacturer, rows=len(raw))
    dropped = report.dropped
    processed_at = processed_at or pd.Timestamp.now(tz="UTC")

    # 3. Keep only the hour meter. Every other measure (HorasTrabajo, HorasOperacion...) is ignored.
    measure = raw["measure"].astype("string").str.strip().str.casefold()
    frame = raw.loc[measure == file_settings.measure.strip().casefold(),
                    ["unitCode", "date", "value", "timestamp", "vin"]].copy()
    report.meter_rows = len(frame)

    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
    frame = _drop(frame, frame["value"].isna(), "nonNumeric", dropped)
    if settings.min_valid_hours is not None:
        frame = _drop(frame, frame["value"] <= settings.min_valid_hours, "invalidValue", dropped)

    stamp = pd.to_datetime(frame["timestamp"], errors="coerce")
    if getattr(stamp.dt, "tz", None) is not None:
        stamp = stamp.dt.tz_localize(None)
    day = pd.to_datetime(frame["date"], errors="coerce")
    if getattr(day.dt, "tz", None) is not None:
        day = day.dt.tz_localize(None)
    frame["timestamp"] = stamp
    frame["date"] = day.fillna(stamp).dt.normalize()
    frame = _drop(frame, frame["date"].isna(), "noDate", dropped)

    # 4. Identify the unit. The asset is the VIN when the file has one (the code can change over time),
    # otherwise the normalized code.
    frame["code_raw"] = frame["unitCode"].astype("string").str.strip().replace("", pd.NA)
    frame["code"] = settings.normalize_series(frame["unitCode"])
    vin = frame["vin"].astype("string").str.strip().str.upper().replace("", pd.NA)
    frame["assetKey"] = vin.fillna(frame["code"])
    frame = _drop(frame, frame["assetKey"].isna(), "noAsset", dropped)

    frame = frame.sort_values(["assetKey", "date", "timestamp"], kind="mergesort", na_position="first")
    latest_code = frame.dropna(subset=["code"]).groupby("assetKey")["code"].last()
    if aliases:
        latest_code = latest_code.map(lambda code: aliases.get(code, code))
    frame["unitId"] = frame["assetKey"].map(latest_code)
    frame = _drop(frame, frame["unitId"].isna(), "noUnitCode", dropped)

    # 5. Deduplicate on (asset, timestamp), or (asset, date, value) for a reading without a timestamp.
    stamped = frame["timestamp"].notna()
    duplicate = pd.Series(False, index=frame.index)
    duplicate[stamped] = frame[stamped].duplicated(["assetKey", "timestamp"], keep="last")
    duplicate[~stamped] = frame[~stamped].duplicated(["assetKey", "date", "value"], keep="last")
    frame = _drop(frame, duplicate, "duplicate", dropped)

    if frame.empty:
        report.dropped = {k: v for k, v in dropped.items() if v}
        return _empty_daily(), report

    # 6. One row per asset and day: the last reading of the day, and how many there were.
    grouped = frame.groupby(["assetKey", "date"], sort=True)
    daily = grouped.agg(
        unitId=("unitId", "last"), unitCode=("code_raw", "last"),
        hourmeterRaw=("value", "last"), readings=("value", "size"),
    ).reset_index()

    # 7. Clean each asset's series in date order.
    days = daily["date"].values.astype("datetime64[D]").astype("int64")
    raw_values = daily["hourmeterRaw"].to_numpy(dtype="float64")
    keys = daily["assetKey"].to_numpy()
    starts = np.flatnonzero(np.r_[True, keys[1:] != keys[:-1]])
    ends = np.r_[starts[1:], len(daily)]
    hourmeter = np.empty(len(daily), dtype="float64")
    epoch = np.zeros(len(daily), dtype="int64")
    gap = np.full(len(daily), -1, dtype="int64")
    flags: List[str] = [FLAG_OK] * len(daily)
    for start, end in zip(starts, ends):
        h, f, e, g = clean_series(days[start:end], raw_values[start:end], settings.noise_tolerance_hours,
                                  settings.max_hours_per_day, settings.jump_tolerance_hours)
        hourmeter[start:end], epoch[start:end], gap[start:end] = h, e, g
        flags[start:end] = f

    result = pd.DataFrame({
        "client": client.lower(),
        "unitId": daily["unitId"].astype("string"),
        "assetKey": daily["assetKey"].astype("string"),
        "unitCode": daily["unitCode"].astype("string"),
        "manufacturer": manufacturer,
        "date": daily["date"].dt.date,
        "hourmeter": hourmeter,
        "hourmeterRaw": raw_values,
        "readings": daily["readings"].astype("int64"),
        "gapDays": pd.array([None if g < 0 else int(g) for g in gap], dtype="Int64"),
        "epoch": epoch,
        "flag": pd.Series(flags, dtype="string"),
        "sourceFile": source_file,
        "processedAt": processed_at,
    })[DAILY_COLUMNS]

    report.assets = int(daily["assetKey"].nunique())
    report.daily_rows = len(result)
    report.dropped = {k: v for k, v in dropped.items() if v}
    counts = result["flag"].value_counts()
    report.flag_counts = {flag: int(counts.get(flag, 0)) for flag in (FLAG_RETROCESO, FLAG_SALTO, FLAG_RESET)}
    return result, report


def _empty_daily() -> pd.DataFrame:
    return pd.DataFrame({column: [] for column in DAILY_COLUMNS})


def combine(frames: List[pd.DataFrame]) -> pd.DataFrame:
    """Every manufacturer's daily rows in one frame, ordered by unit and date."""
    frames = [frame for frame in frames if frame is not None and not frame.empty]
    if not frames:
        return _empty_daily()
    result = pd.concat(frames, ignore_index=True)
    return result.sort_values(["unitId", "assetKey", "date"], kind="mergesort").reset_index(drop=True)

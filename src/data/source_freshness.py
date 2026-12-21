"""How recent the data inside a source is.

Reads the date column a source is configured with (`config/service_data_sources.py::
SOURCE_DATE_FIELDS`) and returns the date closest to today without being in the future.
This is the date of the data, not the file's last-modified time: a file rewritten today
with old rows is old data.

Reading never raises: a missing file, missing column or unparseable values give ``None``.
Only the one column is read, and the distinct days are cached until the files change.
"""

from __future__ import annotations

import bisect
import json
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd

from config.service_data_sources import DateField
from src.utils.logger import get_logger

logger = get_logger(__name__)

DISPLAY_TIMEZONE = "America/Santiago"


def _zone() -> Optional[ZoneInfo]:
    try:
        return ZoneInfo(DISPLAY_TIMEZONE)
    except ZoneInfoNotFoundError:
        return None


def today_local() -> date:
    return datetime.now(_zone()).date()


def _days_of(values: pd.Series) -> set[date]:
    """Distinct calendar days of a column. Timestamps with an offset are read in Chile
    time; naive ones already are local and keep their own date."""
    try:
        parsed = pd.to_datetime(values, errors="coerce")
    except (ValueError, TypeError):
        parsed = pd.to_datetime(values, errors="coerce", utc=True)
    if getattr(parsed.dt, "tz", None) is not None:
        parsed = parsed.dt.tz_convert(_zone() or "UTC")
    return set(parsed.dropna().dt.date)


# Another name a table may give a configured date column: the V2 alert tables date an alert by
# `first_observed_at` where the weekly alert files say `Timestamp`.
_COLUMN_ALIASES = {"Timestamp": ("first_observed_at",)}


def _parquet_column(path: Path, column: str) -> str:
    import pyarrow.parquet as pq

    names = set(pq.ParquetFile(path).schema_arrow.names)
    return next((name for name in (column, *_COLUMN_ALIASES.get(column, ())) if name in names), column)


def _read_column(path: Path, column: str) -> pd.Series:
    if path.suffix == ".parquet":
        column = _parquet_column(path, column)
        return pd.read_parquet(path, columns=[column])[column]
    if path.suffix == ".csv":
        return pd.read_csv(path, usecols=[column], dtype=str)[column]
    if path.suffix == ".json":
        value = json.loads(path.read_text(encoding="utf-8")).get(column)
        return pd.Series([] if value is None else [value])
    raise ValueError(f"unsupported source file type: {path.suffix}")


@lru_cache(maxsize=64)
def _distinct_days(files: tuple[tuple[str, int, int], ...], column: str) -> tuple[date, ...]:
    """Sorted distinct days found in `column` across `files`, keyed by (path, mtime, size)
    so a rewritten file is read again and an untouched one never is."""
    days: set[date] = set()
    for file, _mtime, _size in files:
        try:
            days |= _days_of(_read_column(Path(file), column))
        except Exception:
            logger.warning("Could not read date column %r from %s", column, file, exc_info=True)
    return tuple(sorted(days))


def latest_data_date(source_path: Optional[str], field: DateField, today: Optional[date] = None) -> Optional[date]:
    """The date in the source's data closest to `today` that is not after it, or ``None``
    when it cannot be resolved."""
    if not source_path:
        return None
    root = Path(source_path)
    try:
        paths = sorted(root.glob(field.glob)) if field.glob else [root]
        files = tuple(
            (str(p), stat.st_mtime_ns, stat.st_size)
            for p in paths
            if p.is_file()
            for stat in (p.stat(),)
        )
    except OSError:
        return None
    if not files:
        return None
    days = _distinct_days(files, field.column)
    cut = bisect.bisect_right(days, today or today_local())
    return days[cut - 1] if cut else None


def days_since(data_date: Optional[date], today: Optional[date] = None) -> Optional[int]:
    if data_date is None:
        return None
    return ((today or today_local()) - data_date).days


def newest_week_partition(base: Optional[Path]) -> Optional[Path]:
    """The newest `year=YYYY/week=WW` folder under `base` that holds a Parquet file, or ``None``.

    Order is numeric (year, then week), so `week=9` is older than `week=10`. A partitioned
    predictive table carries its newest data in this folder, so a source's freshness only needs
    to read it and never the whole history."""
    if base is None or not Path(base).is_dir():
        return None
    found = []
    for week_dir in Path(base).glob("year=*/week=*"):
        try:
            key = (int(week_dir.parent.name.split("=", 1)[1]), int(week_dir.name.split("=", 1)[1]))
        except (IndexError, ValueError):
            continue
        if week_dir.is_dir() and any(week_dir.glob("*.parquet")):
            found.append((key, week_dir))
    return max(found)[1] if found else None

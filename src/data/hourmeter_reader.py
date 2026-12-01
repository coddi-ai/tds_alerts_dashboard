"""What the dashboard reads of the hour-meter pipeline: ``sampling_frequency.parquet`` and ``hourmeter_run.json``.

The pipeline (``hourmeter_pipeline``) writes them; the Panel de Frecuencia only reads them, and never
computes hours. :func:`load_hours` returns None whenever the file is not there (a client with no hour
meter, a fresh deployment before the first run, a file the S3 mirror removed): the panel then keeps its
Días mode working on the oil data alone and offers no Horas mode.

No Dash import.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from functools import lru_cache
from typing import Optional, Tuple

import pandas as pd

from src.data import hourmeter_config as cfg
from src.data import unit_filter
from src.data.hourmeter_pipeline import STATUS_ERROR, read_run_status
from src.utils.logger import get_logger

logger = get_logger(__name__)

REQUIRED_COLUMNS = ("unitId", "componentName", "lastSampleDate", "hoursSince")
DEFAULT_METER_STALE_DAYS = 7


@dataclass(frozen=True)
class HoursData:
    """The client's hours, as the last run left them."""

    client: str
    frame: pd.DataFrame                  # sampling_frequency.parquet, as written
    processed_at: Optional[datetime]     # when the file was produced (timezone-aware, UTC)
    meter_as_of: Optional[date]          # the latest hour-meter date of any unit
    manufacturers: Tuple[str, ...]       # the manufacturer files the run read
    run: dict = field(default_factory=dict)
    meter_stale_days: int = DEFAULT_METER_STALE_DAYS

    @property
    def has_hours(self) -> bool:
        """At least one component has the hours since its last sample (what "Horas" needs to be offered)."""
        return bool(self.frame["hoursSince"].notna().any())

    def is_stale(self, stale_hours: int, now: Optional[datetime] = None) -> bool:
        """The hours are older than ``stale_hours`` hours, or the last run failed."""
        if self.run.get("status") == STATUS_ERROR:
            return True
        if self.processed_at is None:
            return True
        now = now or datetime.now(timezone.utc)
        return (now - self.processed_at).total_seconds() > stale_hours * 3600


@lru_cache(maxsize=8)
def _read_cached(path: str, mtime_ns: int, size: int) -> pd.DataFrame:
    """One generation of the file, keyed by what identifies it so the next run is picked up without a restart.
    The cached frame is read-only by convention (callers copy before changing it)."""
    return pd.read_parquet(path)


def load_hours(client: Optional[str], root=None) -> Optional[HoursData]:
    """The client's ``sampling_frequency.parquet`` and run status, or None when there is no usable file."""
    if not client:
        return None
    path = cfg.frequency_path(client, root)
    try:
        stat = path.stat()
    except OSError:
        return None
    try:
        frame = _read_cached(str(path), stat.st_mtime_ns, stat.st_size)
    except Exception:  # noqa: BLE001 - a corrupt or half-synced file is "not available", whatever pyarrow says
        logger.exception("hourmeter: %s cannot be read; the Horas mode is not offered", path)
        return None
    missing = [column for column in REQUIRED_COLUMNS if column not in frame.columns]
    if missing or frame.empty:
        if missing:
            logger.error("hourmeter: %s lacks the columns %s; the Horas mode is not offered", path, missing)
        return None
    # The file holds every unit (the pipeline never filters); a viewer who may only see some units of the
    # client gets those rows, and every date below is derived from them (`src/data/unit_filter.py`).
    frame = unit_filter.restrict_frame(frame, client, "unitId")
    if frame.empty:
        return None

    run = read_run_status(client, root) or {}
    processed = pd.to_datetime(frame["processedAt"], errors="coerce", utc=True).max() if "processedAt" in frame.columns else pd.NaT
    meter_dates = pd.to_datetime(frame["meterAsOfDate"], errors="coerce") if "meterAsOfDate" in frame.columns else pd.Series(dtype="datetime64[ns]")
    settings = cfg.client_settings(client)
    return HoursData(
        client=client.lower(),
        frame=frame,
        processed_at=None if pd.isna(processed) else processed.to_pydatetime(),
        meter_as_of=None if meter_dates.dropna().empty else meter_dates.max().date(),
        manufacturers=tuple(run.get("manufacturers") or ()),
        run=run,
        meter_stale_days=settings.meter_stale_days if settings else DEFAULT_METER_STALE_DAYS,
    )

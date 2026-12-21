"""Readers of the V2 alert tables: alerts, evidence, AI analyses and pre-alerts.

Every table can sit in the data root as one file (``alerts.parquet``) or as a folder of month
partitions (``alert_evidence/month=2026-11/part-0.parquet``); both are read the same way, and the
locations come from :mod:`src.data.alerts_v2.config`, never from here.

The evidence table of a replay holds hundreds of thousands of rows (one alert can own over 12,000),
so it is never loaded whole: :func:`read_evidence` asks for one alert and the roles / reference
types it needs, and the filter is applied while reading.
"""

from __future__ import annotations

import json
import logging
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd
import pyarrow.parquet as pq

from src.data.alerts_v2 import config

logger = logging.getLogger(__name__)

ALERTS = "alerts"
EVIDENCE = "alert_evidence"
ANALYSES = "ai_analyses"

Signature = Tuple[Tuple[str, int, int], ...]


def dataset_files(folder: Path, name: str) -> List[Path]:
    """The parquet files of table ``name`` under ``folder``: ``{name}.parquet`` and/or every
    parquet file below a ``{name}/`` folder (month partitions), in a stable order."""
    files: List[Path] = []
    single = folder / f"{name}.parquet"
    if single.is_file():
        files.append(single)
    directory = folder / name
    if directory.is_dir():
        files.extend(sorted(directory.rglob("*.parquet")))
    return files


def signature(files: Iterable[Path]) -> Signature:
    """What changes when any of ``files`` is rewritten (path, mtime, size): the cache key."""
    out = []
    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue
        out.append((str(path), stat.st_mtime_ns, stat.st_size))
    return tuple(out)


def _read_files(files: Sequence[Path], columns: Optional[Sequence[str]] = None, filters=None) -> pd.DataFrame:
    frames = []
    for path in files:
        try:
            wanted = None
            if columns is not None:
                present = set(pq.ParquetFile(path).schema_arrow.names)
                wanted = [column for column in columns if column in present]
            table = pq.read_table(path, columns=wanted, filters=filters)
        except Exception as exc:  # a broken partition must not take the page down
            logger.error("alerts v2: cannot read %s (%s)", path, exc)
            continue
        frames.append(table.to_pandas())
    frames = [frame for frame in frames if not frame.empty]
    if not frames:
        return pd.DataFrame(columns=list(columns or []))
    return pd.concat(frames, ignore_index=True)


def alert_files(client: Any, table: str) -> List[Path]:
    return dataset_files(config.alerts_dir(client), table)


def alerts_signature(client: Any) -> Signature:
    """Signature of every file the alert frame of ``client`` is built from."""
    files = alert_files(client, ALERTS) + alert_files(client, ANALYSES)
    pre = config.pre_alerts_dir(client)
    if pre is not None and pre.is_dir():
        files += sorted(pre.rglob("*.parquet"))
    return signature(files)


# ----------------------------------------------------------------------------- alerts
@lru_cache(maxsize=8)
def _alerts_cached(files: Tuple[str, ...], _sig: Signature) -> pd.DataFrame:
    frame = _read_files([Path(path) for path in files])
    if frame.empty:
        return frame
    return frame.drop_duplicates("alert_id", keep="last").reset_index(drop=True)


def read_alerts(client: Any) -> pd.DataFrame:
    """Every alert of the client's alert set, one row per ``alert_id`` (a copy)."""
    files = alert_files(client, ALERTS)
    return _alerts_cached(tuple(str(path) for path in files), signature(files)).copy()


# ----------------------------------------------------------------------------- evidence
def read_evidence(
    client: Any, alert_id: Optional[str] = None, *, roles: Optional[Sequence[str]] = None,
    ref_types: Optional[Sequence[str]] = None,
) -> pd.DataFrame:
    """The evidence rows of ONE alert, optionally narrowed to some roles / reference types.

    Without ``alert_id`` the rows of every alert are returned, which is only meant for a narrow
    ``roles`` / ``ref_types`` request (the oil trigger samples of the whole set, say).
    """
    if alert_id is None and not (roles or ref_types):
        raise ValueError("read_evidence needs an alert_id or a role / ref_type filter")
    filters = [("alert_id", "=", str(alert_id))] if alert_id is not None else []
    if roles:
        filters.append(("role", "in", list(roles)))
    if ref_types:
        filters.append(("ref_type", "in", list(ref_types)))
    frame = _read_files(alert_files(client, EVIDENCE), filters=filters)
    if frame.empty:
        return frame
    return frame.sort_values(["time_start", "evidence_id"]).reset_index(drop=True)


def parse_json(value: Any) -> Dict[str, Any]:
    """The dict inside a ``keys`` / ``snapshot`` / ``metrics`` JSON string ({} when empty or broken)."""
    if isinstance(value, dict):
        return value
    if value is None or (not isinstance(value, (list, tuple)) and pd.isna(value)):
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


# ----------------------------------------------------------------------------- analyses
@lru_cache(maxsize=8)
def _analyses_cached(files: Tuple[str, ...], _sig: Signature) -> pd.DataFrame:
    columns = ["analysis_id", "alert_id", "language", "status", "text", "generated_at", "model", "prompt_version"]
    frame = _read_files([Path(path) for path in files], columns=columns)
    return frame.reset_index(drop=True)


def read_analyses(client: Any) -> pd.DataFrame:
    """Every AI analysis row of the alert set (several per alert in production)."""
    files = alert_files(client, ANALYSES)
    return _analyses_cached(tuple(str(path) for path in files), signature(files)).copy()


def latest_ok_analysis(analyses: pd.DataFrame, language: str = "es") -> pd.DataFrame:
    """Per alert, the analysis with the latest ``generated_at`` among those with ``status = OK`` in
    ``language``. A ``FAILED`` analysis (no text) is never returned; an alert whose analyses all
    failed has no row."""
    if analyses is None or analyses.empty:
        return pd.DataFrame(columns=["alert_id", "text", "generated_at"])
    usable = analyses[
        analyses["status"].astype(str).str.upper().eq("OK")
        & analyses["language"].astype(str).str.casefold().eq(language)
        & analyses["text"].notna()
        & analyses["text"].astype(str).str.strip().ne("")
    ]
    if usable.empty:
        return pd.DataFrame(columns=["alert_id", "text", "generated_at"])
    ordered = usable.sort_values(["alert_id", "generated_at", "analysis_id"])
    return ordered.drop_duplicates("alert_id", keep="last")[["alert_id", "text", "generated_at"]].reset_index(drop=True)


# ----------------------------------------------------------------------------- pre-alerts
def pre_alert_files(client: Any) -> List[Path]:
    folder = config.pre_alerts_dir(client)
    return sorted(folder.rglob("*.parquet")) if folder is not None and folder.is_dir() else []


@lru_cache(maxsize=16)
def _pre_alert_columns_cached(files: Tuple[str, ...], columns: Tuple[str, ...], _sig: Signature) -> pd.DataFrame:
    frame = _read_files([Path(path) for path in files], columns=columns)
    if frame.empty:
        return frame
    return frame.drop_duplicates("pre_alert_id", keep="last").reset_index(drop=True)


def read_pre_alert_columns(client: Any, columns: Sequence[str]) -> pd.DataFrame:
    """A few columns of every pre-alert of the client's set (``pre_alert_id`` is always added)."""
    wanted = tuple(dict.fromkeys(["pre_alert_id", *columns]))
    files = pre_alert_files(client)
    return _pre_alert_columns_cached(tuple(str(path) for path in files), wanted, signature(files)).copy()


def read_pre_alert(client: Any, pre_alert_id: Any) -> Optional[pd.Series]:
    """One full pre-alert row, or None when no pre-alert table holds it."""
    if pre_alert_id is None or (not isinstance(pre_alert_id, (list, tuple)) and pd.isna(pre_alert_id)) or not str(pre_alert_id):
        return None
    frame = _read_files(pre_alert_files(client), filters=[("pre_alert_id", "=", str(pre_alert_id))])
    if frame.empty:
        return None
    return frame.sort_values("last_computed_at").iloc[-1] if "last_computed_at" in frame.columns else frame.iloc[-1]


_lock = threading.Lock()


def clear_caches() -> None:
    """Drop every cached table (tests, and a manual refresh)."""
    with _lock:
        _alerts_cached.cache_clear()
        _analyses_cached.cache_clear()
        _pre_alert_columns_cached.cache_clear()

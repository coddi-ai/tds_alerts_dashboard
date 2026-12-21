"""Script A: the hour-meter pipeline of one client, with its safety rules.

    data/auxiliar/hourmeters/{client}/*.parquet            (read: one file per manufacturer)
    data/oil/golden/{client}/classified.parquet            (read)
 -> data/auxiliar/golden/{client}/hourmeter_daily.parquet      Stage 1: one row per asset and day, cleaned
 -> data/auxiliar/golden/{client}/sampling_frequency.parquet   Stage 2: hours since the last sample, per unit + component
 -> data/auxiliar/golden/{client}/hourmeter_run.json           what the run did (the dashboard reads it too)

The dashboard only reads these files; it never computes hours. The job is idempotent: every run rebuilds
the outputs completely. The two stages live in ``hourmeter_cleaning`` and ``hourmeter_frequency``, the
rules in ``config/hourmeter.yaml`` (``hourmeter_config``). What this module adds is how a run is made safe:

* **Change detection.** A run records a fingerprint (size and modification time of every input file, of
  ``classified.parquet`` and of the alias file, plus the effective configuration) and the run date. If both
  equal the last successful run's, the run is skipped. ``force`` (the midnight run) never skips, because
  ``daysSince`` and the staleness of the meter depend on the date.
* **Single execution.** An OS file lock (``.hourmeter.lock``) lets one worker run the job at a time; the others
  skip. The lock dies with its process, so a crashed run never blocks the next one.
* **Atomic writes.** Every output is written to a temporary file in the same folder, read back and moved into
  place, so the dashboard never reads a partial file. ``hourmeter_run.json`` goes last.
* **Failure handling.** An error leaves the previous outputs untouched and records ``status: "error"`` with
  the message in ``hourmeter_run.json``. A file that cannot be read or lacks a required column is skipped and
  the run is ``partial``; any other failure is an error.

Clients that are not configured, or have no folder under ``data/auxiliar/hourmeters/``, are skipped silently.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow.parquet as pq

from src.data import hourmeter_config as cfg
from src.data.hourmeter_cleaning import (
    FLAG_RESET, FLAG_RETROCESO, FLAG_SALTO, HourmeterFileError, clean_manufacturer, combine, read_aliases, read_raw,
)
from src.data.hourmeter_frequency import FREQUENCY_COLUMNS, build_sampling_frequency
from src.utils.logger import get_logger

logger = get_logger(__name__)

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_ERROR = "error"
STATUS_SKIPPED = "skipped"     # an outcome of a call, never written to hourmeter_run.json

CLASSIFIED_COLUMNS = ["unitId", "machineName", "componentName", "componentNameNormalized", "sampleDate",
                      "machineHours", "daysSincePrevious"]


@dataclass
class RunOutcome:
    client: str
    status: str
    reason: Optional[str] = None
    run: Optional[dict] = None
    errors: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------
# Single execution: an OS file lock
# ---------------------------------------------------------------------------------------------

@contextmanager
def file_lock(path: Path) -> Iterator[bool]:
    """Try to take the exclusive lock on ``path`` without waiting; yields whether it was taken.

    The operating system releases the lock when the process ends, however it ends, so there is no stale lock
    to clean up. The file itself stays (empty)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_RDWR | os.O_CREAT)
    locked = False
    try:
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(handle, 0, os.SEEK_SET)
                msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError:
            locked = False
        yield locked
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(handle, 0, os.SEEK_SET)
                    msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(handle)


# ---------------------------------------------------------------------------------------------
# Inputs and change detection
# ---------------------------------------------------------------------------------------------

def input_files(folder: Path) -> List[Path]:
    """Every ``*.parquet`` directly inside the client's hour-meter folder (temporary dot-files left out)."""
    return sorted((p for p in folder.glob("*.parquet") if p.is_file() and not p.name.startswith(".")),
                  key=lambda p: p.name.casefold())


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds")


def _stat(path: Path) -> Optional[dict]:
    try:
        info = path.stat()
    except OSError:
        return None
    return {"file": path.name, "size": info.st_size, "mtimeNs": info.st_mtime_ns, "modified": _iso(info.st_mtime)}


def compute_fingerprint(files: List[Path], classified: Path, alias: Optional[Path], settings: cfg.ClientSettings) -> str:
    """Size and modification time of every input, plus the configuration that shapes the outputs."""
    parts = {
        "files": [_stat(path) for path in files],
        "classified": _stat(classified),
        "aliases": _stat(alias) if alias else None,
        "config": settings.config_hash(),
    }
    blob = json.dumps(parts, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def read_run_status(client: str, root=None) -> Optional[dict]:
    """``hourmeter_run.json`` of the client, or None when there is none or it cannot be read."""
    try:
        data = json.loads(cfg.run_path(client, root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _outputs_exist(client: str, root) -> bool:
    return cfg.daily_path(client, root).is_file() and cfg.frequency_path(client, root).is_file()


# ---------------------------------------------------------------------------------------------
# Atomic writes
# ---------------------------------------------------------------------------------------------

def _temporary(path: Path) -> Path:
    return path.with_name(f".{path.name}.{os.getpid()}.tmp")


def write_parquet_atomic(frame: pd.DataFrame, path: Path) -> None:
    """Write ``frame`` beside ``path``, read it back and swap it in with one atomic replace. Any failure leaves
    the previous file as it was and no partial file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(path)
    try:
        frame.to_parquet(temporary, index=False)
        if pq.read_metadata(temporary).num_rows != len(frame):
            raise OSError(f"{path.name}: the file written does not read back with {len(frame)} rows")
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def write_json_atomic(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(path)
    try:
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------------------------

def _validate(daily: pd.DataFrame, frequency: pd.DataFrame) -> None:
    """The outputs must be what the dashboard expects before they replace the previous ones."""
    if daily.empty:
        raise ValueError("the hour-meter files gave no usable reading")
    if daily.duplicated(["assetKey", "date"]).any():
        raise ValueError("the daily table has two rows for one asset and day")
    if list(frequency.columns) != FREQUENCY_COLUMNS:
        raise ValueError("the sampling frequency table lacks its columns")
    if frequency.duplicated(["unitId", "componentName"]).any():
        raise ValueError("the sampling frequency table has two rows for one unit and component")


def _utc_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _build_run(client: str, settings: cfg.ClientSettings, root, files: List[Path], classified_file: Path,
               alias_file: Optional[Path], started: datetime, run_date: date, fingerprint: str) -> dict:
    """Read, clean and compute everything, write the three outputs. Returns the run status (ok / partial).

    Raises when the run cannot produce valid outputs; nothing has been replaced then."""
    errors: List[str] = []
    reports = []
    frames = []
    aliases = read_aliases(alias_file, settings)
    processed_at = pd.Timestamp(started).tz_convert("UTC")

    for path in files:
        manufacturer = path.stem.upper()
        try:
            raw = read_raw(path, settings.for_file(path.stem))
            daily_part, report = clean_manufacturer(
                raw, manufacturer, path.name, client, settings, settings.for_file(path.stem), aliases, processed_at)
        except HourmeterFileError as exc:
            logger.error("hourmeter %s: skipping %s: %s", client, path.name, exc)
            errors.append(str(exc))
            continue
        frames.append(daily_part)
        reports.append(report)
        logger.info("hourmeter %s: %s: %d rows, %d hour-meter readings, %d assets, %d daily rows",
                    client, path.name, report.rows, report.meter_rows, report.assets, report.daily_rows)

    daily = combine(frames)
    if not reports or daily.empty:
        raise ValueError("no hour-meter file gave a usable reading" + (f" ({'; '.join(errors)})" if errors else ""))

    if not classified_file.is_file():
        raise FileNotFoundError(f"the oil file {classified_file.name} of {client} was not found")
    available = set(pq.read_schema(classified_file).names)
    classified = pd.read_parquet(classified_file, columns=[c for c in CLASSIFIED_COLUMNS if c in available])
    frequency, match = build_sampling_frequency(classified, daily, settings, client, run_date, processed_at)
    _validate(daily, frequency)

    out = cfg.output_dir(client, root)
    write_parquet_atomic(daily, cfg.daily_path(client, root))
    write_parquet_atomic(frequency, cfg.frequency_path(client, root))

    dropped: Dict[str, int] = {}
    flag_counts = {FLAG_RETROCESO: 0, FLAG_SALTO: 0, FLAG_RESET: 0}
    for report in reports:
        for reason, count in report.dropped.items():
            dropped[reason] = dropped.get(reason, 0) + count
        for flag, count in report.flag_counts.items():
            flag_counts[flag] = flag_counts.get(flag, 0) + count

    rows_by_file = {report.file: report for report in reports}
    inputs = []
    for path in files:
        entry = {key: value for key, value in (_stat(path) or {"file": path.name}).items() if key != "mtimeNs"}
        report = rows_by_file.get(path.name)
        entry["rows"] = report.rows if report else None
        entry["used"] = report is not None
        inputs.append(entry)
    classified_stat = {key: value for key, value in (_stat(classified_file) or {}).items() if key != "mtimeNs"}
    classified_stat["rows"] = len(classified)
    inputs.append(classified_stat)

    meter_dates = pd.to_datetime(daily["date"])
    quality = frequency["hoursQuality"].value_counts()
    finished = datetime.now(timezone.utc)
    run = {
        "client": client.lower(),
        "status": STATUS_PARTIAL if errors else STATUS_OK,
        "startedAt": _utc_iso(started),
        "finishedAt": _utc_iso(finished),
        "inputs": inputs,
        "manufacturers": sorted({report.manufacturer for report in reports}),
        "fingerprint": fingerprint,
        "runDate": run_date.isoformat(),
        "rowsDaily": int(len(daily)),
        "unitsWithMeter": int(daily["unitId"].nunique()),
        "pairs": int(len(frequency)),
        "meterAsOfMax": meter_dates.max().date().isoformat(),
        "unmatchedMeterUnits": match["unmatchedMeterUnits"],
        "unmatchedOilUnits": match["unmatchedOilUnits"],
        "sharedUnitIds": match["sharedUnitIds"],
        "droppedRows": {"total": int(sum(dropped.values())), **dropped},
        "flagCounts": flag_counts,
        "hoursQualityCounts": {name: int(quality.get(name, 0)) for name in ("ok", "baja", "sin_dato")},
        "errors": errors,
    }
    write_json_atomic(run, cfg.run_path(client, root))
    logger.info("hourmeter %s: %s: %d daily rows, %d units, %d pairs (hours quality %s)",
                client, run["status"], run["rowsDaily"], run["unitsWithMeter"], run["pairs"], run["hoursQualityCounts"])
    return run


def _record_error(client: str, root, started: datetime, run_date: date, fingerprint: Optional[str], message: str) -> dict:
    """The run failed: the previous outputs stay; the run status says so (and what the last good run was)."""
    previous = read_run_status(client, root) or {}
    run = {
        "client": client.lower(), "status": STATUS_ERROR,
        "startedAt": _utc_iso(started), "finishedAt": _utc_iso(datetime.now(timezone.utc)),
        "fingerprint": fingerprint, "runDate": run_date.isoformat(), "errors": [message],
        "manufacturers": previous.get("manufacturers", []),      # the outputs that stay were made from these
        "lastSuccessfulRun": (previous.get("lastSuccessfulRun") if previous.get("status") == STATUS_ERROR else
                              ({"finishedAt": previous.get("finishedAt"), "runDate": previous.get("runDate"),
                                "status": previous.get("status")} if previous else None)),
    }
    try:
        write_json_atomic(run, cfg.run_path(client, root))
    except OSError:
        logger.exception("hourmeter %s: could not record the error in %s", client, cfg.RUN_FILE)
    return run


def run_client(client: str, root=None, force: bool = False, now: Optional[datetime] = None,
               config_path: Optional[Path] = None) -> RunOutcome:
    """Run the pipeline for one client.

    Returns ``ok`` / ``partial`` (outputs written), ``error`` (previous outputs untouched) or ``skipped``
    (``reason``: ``not configured``, ``no folder``, ``locked`` or ``unchanged``)."""
    client = str(client).lower()
    settings = cfg.client_settings(client, config_path)
    if settings is None:
        return RunOutcome(client, STATUS_SKIPPED, "not configured")
    folder = cfg.input_dir(client, root)
    if folder is None:
        return RunOutcome(client, STATUS_SKIPPED, "no folder")

    started = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    run_date = started.astimezone(ZoneInfo(settings.timezone)).date()

    with file_lock(cfg.lock_path(client, root)) as locked:
        if not locked:
            logger.info("hourmeter %s: another worker is running the job; skipping", client)
            return RunOutcome(client, STATUS_SKIPPED, "locked")
        fingerprint = None
        try:
            files = input_files(folder)
            classified_file = cfg.classified_path(client, root)
            alias_file = folder / settings.alias_file if settings.alias_file else None
            fingerprint = compute_fingerprint(files, classified_file, alias_file, settings)
            previous = read_run_status(client, root)
            if (not force and previous and previous.get("status") in (STATUS_OK, STATUS_PARTIAL)
                    and previous.get("fingerprint") == fingerprint and previous.get("runDate") == run_date.isoformat()
                    and _outputs_exist(client, root)):
                logger.info("hourmeter %s: inputs and date unchanged since the last run; skipping", client)
                return RunOutcome(client, STATUS_SKIPPED, "unchanged", run=previous)
            run = _build_run(client, settings, root, files, classified_file, alias_file, started, run_date, fingerprint)
        except Exception as exc:  # noqa: BLE001 - whatever fails, the previous outputs stay and the status says why
            logger.exception("hourmeter %s: the run failed; the previous outputs stay", client)
            message = f"{type(exc).__name__}: {exc}"
            return RunOutcome(client, STATUS_ERROR, message,
                              run=_record_error(client, root, started, run_date, fingerprint, message), errors=[message])
    return RunOutcome(client, run["status"], run=run, errors=list(run["errors"]))


def run_clients(clients: Optional[List[str]] = None, root=None, force: bool = False, now: Optional[datetime] = None,
                config_path: Optional[Path] = None) -> List[RunOutcome]:
    """Every client in ``clients`` (default: every configured one), each on its own: one failing does not stop the rest."""
    names = [str(c).lower() for c in (clients or cfg.configured_clients(config_path))]
    return [run_client(name, root, force, now, config_path) for name in names]

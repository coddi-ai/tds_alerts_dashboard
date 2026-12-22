"""The partitioner run record (mailing Spec 2, change 3; plan §8.2): one object per run, in the mailing state store.

    partitioner/{environment}/runs/{date}/{slot}.json        written ``running`` at the start, finished at the end
    partitioner/{environment}/clients/{client}/latest.json   the newest run that ended with the client complete

Fields: ``contract`` (``partitioner-run.v2``), ``run_id``, ``environment``, ``date``, ``slot``, ``scheduled_slots`` (the
slot list in force that day: the gate picks the slot from it, not from today's ``ALERT_PARTITIONS_TIMES``),
``started_at`` / ``finished_at`` (UTC), ``status`` (``running`` / ``finished`` / ``crashed``), ``exit_code``,
``code_version``, ``host``, and per client ``status``, ``s3``, ``source``, ``index_fingerprint``, ``weeks_written``.

The environment segment is the process's own (``config.environment_name``): only a production process writes under
``production``. The run record is written only with ``PARTITIONER_RUN_RECORD=true`` (default off); the file marker
under ``logs/partitions`` keeps being written either way, until Spec 3 completes.
"""

from __future__ import annotations

import hashlib
import os
import socket
import uuid
from datetime import date, datetime, time as day_time, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from src.utils import environment as env_config
from src.utils.logger import get_logger

logger = get_logger(__name__)

CONTRACT = "partitioner-run.v2"
STATUS_RUNNING, STATUS_FINISHED, STATUS_CRASHED = "running", "finished", "crashed"
CLIENT_FIELDS = ("status", "s3", "source", "index_fingerprint", "weeks_written")


def enabled() -> bool:
    return env_config.env_flag("PARTITIONER_RUN_RECORD", False)


def _env() -> str:
    return env_config.environment_name()


def run_key(day: date, slot: str, environment: Optional[str] = None) -> str:
    return f"partitioner/{environment or _env()}/runs/{day.isoformat()}/{slot}.json"


def latest_key(client: str, environment: Optional[str] = None) -> str:
    return f"partitioner/{environment or _env()}/clients/{client.lower()}/latest.json"


def file_fingerprint(path: Path) -> Optional[str]:
    """``sha256:<hex>`` of a file, or None when it does not exist."""
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return f"sha256:{digest.hexdigest()}"
    except FileNotFoundError:
        return None


def code_version() -> str:
    return (env_config.get_env("GIT_COMMIT") or env_config.get_env("IMAGE_TAG") or env_config.get_env("APP_VERSION")
            or "unknown")


def _backend():
    from src.stores import backend as store_backend

    return store_backend.get_backend()


def new_run_id(day: date, slot: str) -> str:
    return f"{day.isoformat()}_{slot}_{uuid.uuid4().hex[:8]}"


def start(day: date, slot: str, scheduled_slots: Sequence[day_time]) -> Optional[dict]:
    """Write the ``running`` record. Returns it, or None when the record is off or could not be written (logged)."""
    if not enabled():
        return None
    try:
        host = socket.gethostname() or "unknown"
    except OSError:
        host = "unknown"
    record = {
        "contract": CONTRACT, "run_id": new_run_id(day, slot), "environment": _env(), "date": day.isoformat(),
        "slot": slot, "scheduled_slots": [at.strftime("%H:%M") for at in scheduled_slots],
        "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None, "status": STATUS_RUNNING,
        "exit_code": None, "code_version": code_version(), "host": host, "pid": os.getpid(), "clients": {},
    }
    try:
        _backend().put(run_key(day, slot), record)
    except Exception as exc:  # noqa: BLE001 - the run itself must go on; the gate then finds no record and blocks
        logger.error("partitioner: run record NOT written at the start (date=%s slot=%s): %s", day, slot, exc)
        return None
    return record


def finish(record: Optional[dict], status: str, exit_code: Optional[int], clients: Optional[Dict[str, dict]]) -> None:
    """Close the record and move each complete client's ``latest.json`` to it. Never raises."""
    if record is None:
        return
    from src.data.partition_scheduler import client_complete

    record = dict(record)
    record.update(status=status, exit_code=exit_code, finished_at=datetime.now(timezone.utc).isoformat(),
                  clients={name: {k: info[k] for k in CLIENT_FIELDS if k in info} for name, info in (clients or {}).items()})
    day = date.fromisoformat(record["date"])
    try:
        backend = _backend()
        backend.put(run_key(day, record["slot"]), record)
        for name, info in (clients or {}).items():
            if client_complete(info):
                backend.put(latest_key(name), {"run_id": record["run_id"], "date": record["date"], "slot": record["slot"],
                                               "key": run_key(day, record["slot"]),
                                               "index_fingerprint": info.get("index_fingerprint"),
                                               "finished_at": record["finished_at"]})
    except Exception as exc:  # noqa: BLE001
        logger.error("partitioner: run record NOT written at the end (date=%s slot=%s): %s", day, record["slot"], exc)


def records_of_day(day: date) -> List[dict]:
    """Every run record of ``day`` (this environment). Raises the store's error when it cannot be read."""
    backend = _backend()
    prefix = f"partitioner/{_env()}/runs/{day.isoformat()}/"
    records = []
    for key in backend.list(prefix):
        item = backend.get(key)
        if item:
            records.append(item[0])
    return records

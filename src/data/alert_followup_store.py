"""Event store of "Seguimiento de alertas": immutable JSON events, S3 first, one object per event.

Layout (``Settings.get_technique_path("alert_followup", "bronze", client)``)::

    data/alert_followup/bronze/{client}/events/dt=YYYY-MM-DD/{utc_ts}_{event_id}.json
    data/alert_followup/bronze/{client}/deliveries/dt=YYYY-MM-DD/{utc_ts}_{delivery_id}.json

Everything the screens show (current state of an item, unit roll-ups, KPIs, "as of" views) is computed from
these events (``alert_followup_model``); no file is ever updated in place, so two writers can never lose each
other's data. The design follows ``src/campbell_ai/persistence.py``: S3 is the durable copy, a local mirror sits
next to it, keys are derived by the server.

Write rules (spec §4.5)
-----------------------
* **S3 first, then the local mirror.** A save succeeds only after the S3 put succeeded. If S3 fails the result
  says so, NOTHING is written locally (a local-only file would be deleted by the S3 mirror at the next start and
  must never be reported as saved) and the caller keeps the user's input.
* **A machine that must not write to the shared bucket** (a development machine) writes to local disk only: the
  same idea as ``--sync-s3`` of the other scripts. S3 is on by default in production (``DEPLOY_STATUS``); anywhere
  else it needs ``ALERT_FOLLOWUP_SYNC_S3=true``. ``storage_mode()`` tells the screen which one applies.
* **Idempotent on ``event_id``.** The caller may generate the id (the screen does, so a double click sends the same
  one); a second save with a known id writes nothing and answers with the first event.
* **Read-your-write.** Events written by this process are kept in memory too, so the screen reflects a save at
  once, before the S3 mirror of the file system catches up.

Bucket, prefix and credentials are defined once, in ``alert_followup_s3`` (the screen and the data pipeline share them):
``ALERT_FOLLOWUP_S3_BUCKET`` (falls back to ``BUCKET_NAME``), ``ALERT_FOLLOWUP_S3_PREFIX`` (default
``MultiTechnique Alerts/alert_followup``, under the prefix the start-up download mirrors into ``data/``).

The pipeline writes with ``keep_local_on_s3_failure=True`` and retries (1 s, 3 s, 9 s): an event of the system is rebuilt
from the data anyway, and its local file is what the next run's outbox sweep uploads. The screen never does: a response
that is not in S3 is reported as NOT saved and the user keeps what they typed.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from config.settings import get_settings
from src.data.alert_followup_s3 import default_client as _default_s3_client
from src.data.alert_followup_s3 import put_with_retry, reset_client, s3_target

logger = logging.getLogger(__name__)

TECHNIQUE = "alert_followup"
LAYER = "bronze"
EVENTS = "events"
DELIVERIES = "deliveries"
SCHEMA_VERSION = 1

_CLIENT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
_EVENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")
_RECENT_LIMIT = 5000


class FollowupStoreError(Exception):
    """A write that cannot even be attempted (a malformed event)."""


# --------------------------------------------------------------------------- time


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    """``2026-12-10T15:02:11.123456Z``: sortable, always UTC."""
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_iso(value: Any) -> Optional[datetime]:
    """An ISO-8601 instant as an aware UTC datetime; ``None`` when it is not one. Naive values are UTC."""
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def file_stamp(moment: datetime) -> str:
    """``YYYYMMDDTHHMMSSffffffZ``: file names sort chronologically."""
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


# --------------------------------------------------------------------------- paths


def normalize_client(client: Any) -> str:
    key = str(client or "").strip().lower()
    if not _CLIENT.match(key):
        raise FollowupStoreError(f"not a valid client id: {client!r}")
    return key


def client_root(client: str) -> Path:
    """``data/alert_followup/bronze/{client}``, resolved through the settings like every technique."""
    return get_settings().get_technique_path(TECHNIQUE, LAYER, normalize_client(client))


def relative_key(kind: str, moment: datetime, record_id: str) -> str:
    """``events/dt=2026-12-10/20261210T150211123456Z_<id>.json``: the S3 key (under its prefix) and the local path."""
    day = moment.astimezone(timezone.utc).strftime("%Y-%m-%d")
    return f"{kind}/dt={day}/{file_stamp(moment)}_{record_id}.json"


# --------------------------------------------------------------------------- where it is written


def storage_mode() -> str:
    """``"s3"`` when saves go to S3 first, ``"local"`` when this machine writes to its own disk only."""
    from src.utils import environment as env_config

    flag = env_config.get_env("ALERT_FOLLOWUP_SYNC_S3")
    if flag is not None:
        return "s3" if env_config.env_flag("ALERT_FOLLOWUP_SYNC_S3") else "local"
    return "s3" if env_config.is_production() else "local"


# --------------------------------------------------------------------------- results


@dataclass
class SaveResult:
    ok: bool
    record: Optional[dict] = None
    mode: str = "local"           # "s3": the object is in S3; "local": written to this machine only
    duplicate: bool = False       # the id was already saved: nothing was written
    error: str = ""               # a short, user-safe reason (never an exception text with keys in it)
    local: bool = False           # a copy is on this machine's disk (also true when S3 failed and the caller asked to keep it)

    @property
    def synced(self) -> bool:
        return self.ok and self.mode == "s3"


# --------------------------------------------------------------------------- in-memory state

_lock = threading.RLock()
# client -> kind -> id -> record. Everything this process wrote (read-your-write) and has not yet seen on disk.
_RECENT: Dict[str, Dict[str, "OrderedDict[str, dict]"]] = {}
# path -> (record). A file name is immutable, so a parsed file is never parsed again.
_FILE_CACHE: Dict[str, dict] = {}
_INFLIGHT: set = set()


def reset_memory() -> None:
    """Forget everything held in memory (tests)."""
    with _lock:
        _RECENT.clear()
        _FILE_CACHE.clear()
        _INFLIGHT.clear()


def _remember(client: str, kind: str, record: dict, id_field: str) -> None:
    with _lock:
        bucket = _RECENT.setdefault(client, {}).setdefault(kind, OrderedDict())
        bucket[record[id_field]] = record
        while len(bucket) > _RECENT_LIMIT:
            bucket.popitem(last=False)


def _recent(client: str, kind: str) -> Dict[str, dict]:
    with _lock:
        return dict(_RECENT.get(client, {}).get(kind, {}))


# --------------------------------------------------------------------------- writing


def new_event(client: str, event_type: str, item_id: str, *, event_id: Optional[str] = None,
              occurred_at: Optional[datetime] = None, **fields: Any) -> dict:
    """A well-formed event with the common fields filled in (``fields`` are the type's own)."""
    return {
        "event_id": event_id or str(uuid.uuid4()),
        "event_type": event_type,
        "client": normalize_client(client),
        "item_id": item_id,
        "occurred_at": iso(occurred_at or utc_now()),
        "schema_version": SCHEMA_VERSION,
        **fields,
    }


def _validate(record: dict, id_field: str, required: Tuple[str, ...]) -> Tuple[str, str, datetime]:
    if not isinstance(record, dict):
        raise FollowupStoreError("a record must be a mapping")
    missing = [name for name in required if not record.get(name)]
    if missing:
        raise FollowupStoreError(f"record without {', '.join(missing)}")
    record_id = str(record[id_field])
    if not _EVENT_ID.match(record_id):
        raise FollowupStoreError(f"not a valid {id_field}: {record_id!r}")
    when = parse_iso(record.get("occurred_at") or record.get("sent_at"))
    if when is None:
        raise FollowupStoreError("the record has no valid timestamp")
    return normalize_client(record["client"]), record_id, when


def _write_local(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(body)
    os.replace(tmp, path)


def _find_saved(client: str, kind: str, record_id: str, around: datetime) -> Optional[Path]:
    """The file of a record already on disk (the day of its timestamp and the days next to it)."""
    root = client_root(client) / kind
    for delta in (0, -1, 1):
        day = (around + timedelta(days=delta)).astimezone(timezone.utc).strftime("%Y-%m-%d")
        folder = root / f"dt={day}"
        if folder.is_dir():
            for match in folder.glob(f"*_{record_id}.json"):
                return match
    return None


def reset_s3_client() -> None:
    """Forget the cached S3 client (tests)."""
    reset_client()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _save(kind: str, record: dict, id_field: str, required: Tuple[str, ...],
          s3_client: Any = None, mode: Optional[str] = None, *, retry_delays: Sequence[float] = (),
          keep_local_on_s3_failure: bool = False, sleep: Optional[Callable[[float], None]] = None) -> SaveResult:
    try:
        client, record_id, moment = _validate(record, id_field, required)
    except FollowupStoreError as exc:
        logger.error("alert follow-up: refused a malformed %s: %s", kind, exc)
        return SaveResult(False, error="invalid")
    mode = mode or storage_mode()
    token = (client, kind, record_id)
    with _lock:
        known = _recent(client, kind).get(record_id)
        if known is not None or token in _INFLIGHT:
            return SaveResult(True, known or record, mode, duplicate=True, local=True)
        existing = _find_saved(client, kind, record_id, moment)
        if existing is not None:
            return SaveResult(True, record, mode, duplicate=True, local=True)
        _INFLIGHT.add(token)
    try:
        relative = relative_key(kind, moment, record_id)
        body = json.dumps(record, ensure_ascii=False, indent=2, default=str).encode("utf-8")
        s3_failed = False
        if mode == "s3":
            try:
                target = s3_target()
                put_with_retry(s3_client or _default_s3_client(target.region), target.bucket, target.key(client, relative), body,
                               delays=retry_delays, sleep=sleep or _sleep)
            except Exception as exc:  # noqa: BLE001 - botocore, a missing bucket, no credentials...
                # The exception text can carry bucket names or keys: log it, show a generic reason.
                logger.error("alert follow-up: the S3 put of a %s FAILED (%s): %s", kind, type(exc).__name__, exc)
                if not keep_local_on_s3_failure:
                    return SaveResult(False, error="s3")
                s3_failed = True
        # The object is durable (or this is a machine that writes locally on purpose): now the mirror.
        local_ok = True
        try:
            _write_local(client_root(client) / relative, body)
        except OSError as exc:
            local_ok = False
            logger.warning("alert follow-up: the local copy of a %s could not be written (%s); it is in %s",
                           kind, exc, "memory only" if s3_failed or mode != "s3" else "S3")
        _remember(client, kind, record, id_field)
        if s3_failed:
            # Not durable: the file stays on disk for the next run's outbox sweep, but the caller must count it as failed.
            return SaveResult(False, record, mode, error="s3", local=local_ok)
        return SaveResult(True, record, mode, local=local_ok)
    finally:
        with _lock:
            _INFLIGHT.discard(token)


def save_event(event: dict, *, s3_client: Any = None, mode: Optional[str] = None, retry_delays: Sequence[float] = (),
               keep_local_on_s3_failure: bool = False, sleep: Optional[Callable[[float], None]] = None) -> SaveResult:
    """Write one event, S3 first (see the module docstring). Never raises.

    ``retry_delays`` / ``keep_local_on_s3_failure`` / ``sleep`` are for the data pipeline (a system event may stay on disk
    when S3 fails, to be uploaded by the next run); the screen leaves them at their defaults."""
    return _save(EVENTS, event, "event_id", ("event_id", "event_type", "client", "item_id", "occurred_at"),
                 s3_client, mode, retry_delays=retry_delays, keep_local_on_s3_failure=keep_local_on_s3_failure, sleep=sleep)


def save_delivery(delivery: dict, *, s3_client: Any = None, mode: Optional[str] = None) -> SaveResult:
    """Write one delivery record (an e-mail that went out), S3 first. Never raises."""
    return _save(DELIVERIES, delivery, "delivery_id", ("delivery_id", "client", "sent_at"), s3_client, mode)


def new_delivery(client: str, *, kind: str, sent_at: Optional[datetime] = None, period: Optional[dict] = None,
                 items: Optional[list] = None, report: str = "alert_summary", channel: str = "email") -> dict:
    """A delivery record. It carries unit ids and alert ids only: never a recipient address."""
    return {
        "delivery_id": str(uuid.uuid4()),
        "client": normalize_client(client),
        "channel": channel,
        "report": report,
        "sent_at": iso(sent_at or utc_now()),
        "kind": kind,
        "period": period or {},
        "items": items or [],
        "schema_version": SCHEMA_VERSION,
    }


# --------------------------------------------------------------------------- reading


def _iter_files(folder: Path) -> Iterator[Path]:
    if not folder.is_dir():
        return
    try:
        days = sorted((entry for entry in os.scandir(folder) if entry.is_dir() and entry.name.startswith("dt=")),
                      key=lambda entry: entry.name)
    except OSError:
        return
    for day in days:
        try:
            names = sorted(entry.name for entry in os.scandir(day.path) if entry.name.endswith(".json"))
        except OSError:
            continue
        for name in names:
            yield Path(day.path) / name


def _read_kind(client: str, kind: str, id_field: str, sort_field: str) -> List[dict]:
    client = normalize_client(client)
    records: Dict[str, dict] = {}
    for path in _iter_files(client_root(client) / kind):
        key = str(path)
        record = _FILE_CACHE.get(key)
        if record is None:
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                logger.warning("alert follow-up: skipping an unreadable file %s", path.name)
                continue
            if not isinstance(record, dict) or not record.get(id_field):
                continue
            with _lock:
                _FILE_CACHE[key] = record
        records[str(record[id_field])] = record
    for record_id, record in _recent(client, kind).items():
        records.setdefault(record_id, record)
    return sorted(records.values(), key=lambda r: (str(r.get(sort_field, "")), str(r.get(id_field, ""))))


def load_events(client: str) -> List[dict]:
    """Every event of a client, oldest first (disk plus what this process wrote and disk has not shown yet)."""
    return _read_kind(client, EVENTS, "event_id", "occurred_at")


def load_deliveries(client: str) -> List[dict]:
    """Every delivery record of a client, oldest first."""
    return _read_kind(client, DELIVERIES, "delivery_id", "sent_at")


def signature(records: List[dict], id_field: str = "event_id") -> Tuple[int, str]:
    """What changes whenever a record is added: the model caches its fold on it."""
    return (len(records), str(records[-1].get(id_field, "")) if records else "")


# --------------------------------------------------------------------------- the e-mail hook


def record_delivery(client: str, *, kind: str, items: list, period: Optional[dict] = None,
                    report: str = "alert_summary") -> None:
    """Log that an e-mail with these items went out (spec §3.3). Called AFTER a successful send.

    A failure to write the record is logged and swallowed: it must never fail or retry the e-mail.
    """
    try:
        if not items:
            return
        result = save_delivery(new_delivery(client, kind=kind, period=period, items=items, report=report))
        if not result.ok:
            logger.error("alert follow-up: the delivery record of an e-mail was NOT written (client=%s)", client)
    except Exception:  # noqa: BLE001 - never let this reach the mailing pipeline
        logger.exception("alert follow-up: could not write the delivery record (client=%s)", client)

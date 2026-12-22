"""The mailing state store (mailing Spec 2, change 1): claims, send records and the per-alert ledger in ONE place.

One object per slot (``claims/{service}/{client}/{slot_key}.json``) or per alert
(``ledger/{service}/{client}/{source}/{alert_id}.json``), under ``mailing/{environment}/`` of the store backend
(``store_backend``). A claim is a conditional create: exactly one creator wins across processes, containers and
machines. A record moves ``claimed -> sent | failed | unknown`` (``gated`` when a gate stopped it), carrying what the
file markers held (gate result, run used, counts, attempts, times).

Migration (plan phases 2-3), two environment switches; the defaults are today's behaviour:

=========================  =================  ===================================================================
``MAILING_STATE_DUAL_WRITE``  ``false``        ``true``: every claim and record the file modules write is also written here.
``MAILING_STATE_READ``        ``files``        ``store``: the store decides every claim (fail closed) and is what is
                                               read; the files keep being written. ``files`` returns to the files.
=========================  =================  ===================================================================

The file modules (``state``, ``fleet_history_store``, ``high_severity_store``) stay the file side and call
:func:`coordinate_claim` / :func:`coordinate_finish` so the switches apply to all of them the same way.

Fail closed: when the store decides (``MAILING_STATE_READ=store``) and cannot be reached, the claim is refused, nothing
is sent and the reason is logged. When the files decide, a failed dual-write only logs.

Every record carries ``source`` (``v1`` / ``v2``) for the alert data it was built on; today it is always ``v1``.
"""

from __future__ import annotations

import os
import socket
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional

from src.utils.logger import get_logger

from . import config, store_backend
from .store_backend import StoreUnavailable

logger = get_logger(__name__)

STATUS_CLAIMED = "claimed"
STATUS_SENT = "sent"
STATUS_FAILED = "failed"
STATUS_UNKNOWN = "unknown"
STATUS_GATED = "gated"
STATUS_BASELINE = "baseline"
FINAL_STATUSES = (STATUS_SENT, STATUS_FAILED, STATUS_UNKNOWN, STATUS_GATED, STATUS_BASELINE)

SOURCE_V1 = "v1"

READ_FILES, READ_STORE = "files", "store"
STUCK_AFTER = timedelta(hours=1)
_REPLACE_TRIES = 8


# --------------------------------------------------------------------------- switches


def dual_write() -> bool:
    return config.env_flag("MAILING_STATE_DUAL_WRITE", False)


def read_source() -> str:
    value = (config.get_env("MAILING_STATE_READ", READ_FILES) or READ_FILES).lower()
    return READ_STORE if value == READ_STORE else READ_FILES


def store_decides() -> bool:
    return read_source() == READ_STORE


def store_written() -> bool:
    """Is the store written at all (dual-write, or reads from it)?"""
    return dual_write() or store_decides()


# --------------------------------------------------------------------------- keys


def _segment(value: str) -> str:
    text = str(value).strip()
    if not text or "/" in text or text in (".", ".."):
        raise ValueError(f"not a key segment: {value!r}")
    return text


def claim_key(service: str, client: str, slot_key: str, environment: Optional[str] = None) -> str:
    env = environment or store_backend.environment()
    return (f"mailing/{_segment(env)}/claims/{_segment(service)}/{_segment(config.normalize_client(client))}/"
            f"{_segment(slot_key)}.json")


def ledger_prefix(service: str, client: str, source: str = SOURCE_V1, environment: Optional[str] = None) -> str:
    env = environment or store_backend.environment()
    return f"mailing/{_segment(env)}/ledger/{_segment(service)}/{_segment(config.normalize_client(client))}/{_segment(source)}/"


def ledger_key(service: str, client: str, alert_id: str, source: str = SOURCE_V1, environment: Optional[str] = None) -> str:
    return ledger_prefix(service, client, source, environment) + f"{_segment(alert_id)}.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _origin() -> dict:
    try:
        host = socket.gethostname() or "unknown"
    except OSError:
        host = "unknown"
    return {"host": host, "pid": os.getpid()}


# --------------------------------------------------------------------------- claims and records


def claim(service: str, client: str, slot_key: str, fields: Optional[dict] = None, *, backend=None) -> bool:
    """Create the slot's claim. True for exactly one caller. Raises ``StoreUnavailable`` (callers fail closed)."""
    backend = backend or store_backend.get_backend()
    record = {"service": service, "client": config.normalize_client(client), "slot_key": slot_key,
              "status": STATUS_CLAIMED, "claimed_at": _now(), "source": SOURCE_V1, **_origin()}
    record.update({k: v for k, v in (fields or {}).items() if v is not None})
    record["status"] = STATUS_CLAIMED
    record["history"] = [{"status": STATUS_CLAIMED, "at": record["claimed_at"]}]
    return backend.create(claim_key(service, client, slot_key), record)


def _update(key: str, change: Callable[[dict], Optional[dict]], *, backend, create_if_missing: Optional[dict] = None) -> Optional[dict]:
    """Read-modify-write with the version read (``If-Match``); retried on a concurrent change."""
    for _ in range(_REPLACE_TRIES):
        found = backend.get(key)
        if found is None:
            if create_if_missing is None:
                return None
            base = dict(create_if_missing)
            new = change(base)
            if new is None:
                return None
            if backend.create(key, new):
                return new
            continue
        current, version = found
        new = change(dict(current))
        if new is None:
            return current
        if backend.replace(key, new, version):
            return new
    raise StoreUnavailable(f"{key}: changed concurrently {_REPLACE_TRIES} times")


def finish(service: str, client: str, slot_key: str, status: str, *, backend=None, **fields) -> Optional[dict]:
    """Record the outcome of a claimed slot (``sent`` / ``failed`` / ``unknown`` / ``gated``, or a service status)."""
    backend = backend or store_backend.get_backend()
    stamp = _now()

    def change(record: dict) -> dict:
        record.update({k: v for k, v in fields.items() if v is not None})
        record["status"] = status
        record["finished_at"] = stamp
        record.setdefault("history", []).append({"status": status, "at": stamp})
        return record

    missing = {"service": service, "client": config.normalize_client(client), "slot_key": slot_key,
               "source": SOURCE_V1, "note": "finished without a claim in the store", **_origin()}
    return _update(claim_key(service, client, slot_key), change, backend=backend, create_if_missing=missing)


def read(service: str, client: str, slot_key: str, *, backend=None) -> Optional[dict]:
    backend = backend or store_backend.get_backend()
    found = backend.get(claim_key(service, client, slot_key))
    return found[0] if found else None


def mirror(service: str, client: str, slot_key: str, record: dict, *, backend=None) -> None:
    """Write a record as the files hold it (dual-write and the legacy import). Unconditional."""
    backend = backend or store_backend.get_backend()
    body = {"service": service, "client": config.normalize_client(client), "slot_key": slot_key, "source": SOURCE_V1}
    body.update(record)
    backend.put(claim_key(service, client, slot_key), body)


def list_claims(service: Optional[str] = None, client: Optional[str] = None, *, backend=None) -> List[str]:
    backend = backend or store_backend.get_backend()
    prefix = f"mailing/{store_backend.environment()}/claims/"
    if service:
        prefix += f"{_segment(service)}/"
        if client:
            prefix += f"{_segment(config.normalize_client(client))}/"
    return backend.list(prefix)


def stuck_claims(now: Optional[datetime] = None, *, backend=None) -> List[dict]:
    """Claims still ``claimed`` over an hour after they were made: a process died between the claim and the transport's
    answer. Never re-sent (the mail may have gone out); reported so a person looks at them."""
    backend = backend or store_backend.get_backend()
    now = now or datetime.now(timezone.utc)
    found = []
    for key in list_claims(backend=backend):
        item = backend.get(key)
        if not item:
            continue
        record = item[0]
        if record.get("status") != STATUS_CLAIMED:
            continue
        try:
            since = datetime.fromisoformat(record.get("claimed_at", ""))
        except ValueError:
            since = None
        if since is None or now - since > STUCK_AFTER:
            found.append({"key": key, **{k: record.get(k) for k in ("service", "client", "slot_key", "claimed_at", "host")}})
    return found


def report_stuck(*, backend=None) -> List[dict]:
    """Log every stuck claim as an error (called when a scheduler starts). Never raises."""
    try:
        stuck = stuck_claims(backend=backend)
    except Exception as exc:  # noqa: BLE001
        logger.warning("mailing state store: could not look for stuck claims (%s)", type(exc).__name__)
        return []
    for item in stuck:
        logger.error("mailing state store: claim left 'claimed' by a process that did not finish, NOT re-sent "
                     "(service=%s client=%s slot=%s claimed_at=%s host=%s): check the inbox and the mail service log",
                     item["service"], item["client"], item["slot_key"], item["claimed_at"], item["host"])
    return stuck


# --------------------------------------------------------------------------- ledger (one object per alert)


def ledger_create(service: str, client: str, alert_id: str, status: str, *, source: str = SOURCE_V1, backend=None,
                  **fields) -> bool:
    backend = backend or store_backend.get_backend()
    stamp = _now()
    record = {"service": service, "client": config.normalize_client(client), "alert_id": str(alert_id), "source": source,
              "status": status, "at": stamp, "history": [{"status": status, "at": stamp}], **_origin()}
    record.update({k: v for k, v in fields.items() if v is not None})
    return backend.create(ledger_key(service, client, alert_id, source), record)


def ledger_transition(service: str, client: str, alert_id: str, from_statuses: Iterable[str], to_status: str, *,
                      source: str = SOURCE_V1, backend=None, **fields) -> bool:
    """Move an alert from one of ``from_statuses`` to ``to_status``. False when it is not in one of them."""
    backend = backend or store_backend.get_backend()
    allowed = tuple(from_statuses)
    stamp = _now()
    moved = {"done": False}

    def change(record: dict) -> Optional[dict]:
        if record.get("status") not in allowed:
            return None
        record.update({k: v for k, v in fields.items() if v is not None})
        record["status"] = to_status
        record["at"] = stamp
        record.setdefault("history", []).append({"status": to_status, "at": stamp})
        moved["done"] = True
        return record

    _update(ledger_key(service, client, alert_id, source), change, backend=backend)
    return moved["done"]


def ledger_get(service: str, client: str, alert_id: str, *, source: str = SOURCE_V1, backend=None) -> Optional[dict]:
    backend = backend or store_backend.get_backend()
    found = backend.get(ledger_key(service, client, alert_id, source))
    return found[0] if found else None


def ledger_entries(service: str, client: str, *, source: str = SOURCE_V1, backend=None) -> Dict[str, dict]:
    backend = backend or store_backend.get_backend()
    entries = {}
    for key in backend.list(ledger_prefix(service, client, source)):
        item = backend.get(key)
        if item and "alert_id" in item[0]:
            entries[str(item[0]["alert_id"])] = item[0]
    return entries


def ledger_put(service: str, client: str, alert_id: str, record: dict, *, source: str = SOURCE_V1, backend=None) -> None:
    """Unconditional write of an alert's entry (dual-write and the legacy import)."""
    backend = backend or store_backend.get_backend()
    body = {"service": service, "client": config.normalize_client(client), "alert_id": str(alert_id), "source": source}
    body.update(record)
    backend.put(ledger_key(service, client, alert_id, source), body)


# --------------------------------------------------------------------------- coordination with the file modules


def coordinate_claim(service: str, client: str, slot_key: str, file_claim: Callable[[], bool],
                     fields: Optional[dict] = None) -> bool:
    """Who owns a slot, under the migration switches.

    ``MAILING_STATE_READ=store``: the store decides (fail closed); the file marker is still written by the winner.
    Otherwise the file decides; with dual-write the winner also creates the store claim (a failure only logs)."""
    if store_decides():
        try:
            won = claim(service, client, slot_key, fields)
        except (StoreUnavailable, ValueError) as exc:
            logger.error("mailing state store unreachable: NOTHING is sent (service=%s client=%s slot=%s): %s",
                         service, client, slot_key, exc)
            return False
        if won:
            try:
                file_claim()  # the files keep being written for one more week (plan phase 3)
            except Exception as exc:  # noqa: BLE001
                logger.warning("mailing: file marker not written alongside the store claim (service=%s client=%s slot=%s): %s",
                               service, client, slot_key, type(exc).__name__)
        return won
    won = file_claim()
    if won and dual_write():
        try:
            if not claim(service, client, slot_key, fields):
                logger.warning("mailing dual-write: the store already held a claim the files did not "
                               "(service=%s client=%s slot=%s)", service, client, slot_key)
        except (StoreUnavailable, ValueError) as exc:
            logger.warning("mailing dual-write: store claim not written (service=%s client=%s slot=%s): %s",
                           service, client, slot_key, exc)
    return won


def coordinate_finish(service: str, client: str, slot_key: str, status: str, file_finish: Callable[[], None],
                      **fields) -> None:
    """Record an outcome in the files and, when the store is written, in the store. Never raises."""
    try:
        file_finish()
    except Exception as exc:  # noqa: BLE001
        logger.warning("mailing: file record not written (service=%s client=%s slot=%s): %s",
                       service, client, slot_key, type(exc).__name__)
    if not store_written():
        return
    try:
        finish(service, client, slot_key, status, **fields)
    except (StoreUnavailable, ValueError) as exc:
        log = logger.error if store_decides() else logger.warning
        log("mailing state store: outcome not recorded (service=%s client=%s slot=%s status=%s): %s",
            service, client, slot_key, status, exc)


def coordinate_read(service: str, client: str, slot_key: str, file_read: Callable[[], Optional[dict]]) -> Optional[dict]:
    """The record of a slot from where reads come. A store that cannot be read gives None (callers treat it as
    "not sent", which for the reads that matter - the Monday snapshot - means the documented fallback)."""
    if store_decides():
        try:
            return read(service, client, slot_key)
        except (StoreUnavailable, ValueError) as exc:
            logger.error("mailing state store: could not read (service=%s client=%s slot=%s): %s",
                         service, client, slot_key, exc)
            return None
    return file_read()

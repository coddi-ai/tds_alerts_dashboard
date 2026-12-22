"""
Persistent "handled" list of the one-e-mail-per-high-severity-alert feature (one file per client).

An entry is keyed by the alert's ``FusionID`` and says what became of it:

``baseline``  it was already in the data when the feature was first switched on for the client: recorded, never mailed.
``sending``   a check took it and is handing the message to the mail transport right now.
``sent``      the transport accepted the message (with the time). Only then is an alert ``sent``.

An alert that is in the list is never mailed again, so the list decides "never twice" (change 4 of the requirement).
That puts three demands on where it lives and how it is written:

* It lives under ``config.get_state_dir()`` (``logs/mailing`` by default, ``MAILING_STATE_DIR``), NOT under the data
  root. The S3 -> EFS mirror that refreshes ``data/`` deletes every local file S3 does not have; the list is
  not in S3 and is outside that folder, so the refresh cannot touch it. It is the same folder as the exactly-once
  markers of the scheduled e-mails, so it is visible to every worker or machine that can run the check exactly
  when those are.
* Every change is read-modify-write under a lock file (``O_CREAT | O_EXCL``) and written atomically (temp file +
  ``os.replace``), so two workers can neither lose each other's entries nor read a half-written file.
* A file that cannot be read is an ERROR (:class:`StoreError`), never "empty": treating a damaged list as empty
  would mail the whole history again, or silently re-baseline it.

``begin_send`` is the claim: it adds the ``sending`` entry and tells the caller whether it owns the alert. A
transport failure releases it (the alert is pending again for the next check); a process that dies in the middle
of a send leaves it ``sending``, which keeps the alert from being mailed twice (at most once, like every claim of
the mailing service) and is reported by :func:`stuck` so a person can look at it.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional

from src.utils.logger import get_logger

from . import config

logger = get_logger(__name__)

STATUS_BASELINE = "baseline"
STATUS_SENDING = "sending"
STATUS_SENT = "sent"

SUBDIR = "high_severity"
LOCK_WAIT_SECONDS = 30.0
LOCK_STALE_SECONDS = 120.0
STUCK_AFTER = timedelta(hours=1)

_thread_lock = threading.Lock()  # the file lock is per process too: one thread at a time inside it


class StoreError(RuntimeError):
    """The handled list could not be read or written. The check that meets it sends nothing."""


def _safe_client(client: str) -> str:
    key = config.normalize_client(client)
    if not re.fullmatch(r"[a-z0-9_\-]+", key):
        raise StoreError(f"not a client key: {client!r}")
    return key


def path_for(client: str) -> Path:
    return config.get_state_dir() / SUBDIR / f"{_safe_client(client)}.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# File access
# ---------------------------------------------------------------------------

@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Exclusive access to the client's list across threads, workers and machines that share the folder."""
    lock = path.with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    with _thread_lock:
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    stale = time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS
                except OSError:
                    continue  # it vanished between the two calls: try again
                if stale:
                    logger.warning("high-severity list: removing a stale lock %s", lock.name)
                    lock.unlink(missing_ok=True)
                    continue
                if time.monotonic() > deadline:
                    raise StoreError(f"could not take the lock {lock.name} in {LOCK_WAIT_SECONDS:.0f}s")
                time.sleep(0.05)
                continue
            except OSError as exc:
                raise StoreError(f"could not take the lock {lock.name}: {exc}") from exc
            os.close(fd)
            break
        try:
            yield
        finally:
            lock.unlink(missing_ok=True)


def _read(path: Path) -> Optional[dict]:
    """The stored document, or None when the client has no list yet (never activated)."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StoreError(f"could not read {path.name}: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise StoreError(f"{path.name} is not valid JSON ({exc})") from exc
    if not isinstance(data, dict) or not isinstance(data.get("handled"), dict):
        raise StoreError(f"{path.name} does not hold a handled list")
    return data


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        for attempt in range(6):  # a reader holding the file open can make the first tries fail on Windows
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * (2 ** attempt))
    except OSError as exc:
        raise StoreError(f"could not write {path.name}: {exc}") from exc
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------

def is_activated(client: str) -> bool:
    """Has the feature been switched on (and baselined) for this client before?"""
    return _read(path_for(client)) is not None


def handled_ids(client: str) -> frozenset:
    """Every FusionID that is in the list, whatever its status."""
    data = _read(path_for(client))
    return frozenset((data or {}).get("handled", {}))


def entries(client: str) -> Dict[str, dict]:
    return dict((_read(path_for(client)) or {}).get("handled", {}))


def activate(client: str, baseline_ids: Iterable[str]) -> int:
    """First activation: record every alert already high-severity as ``baseline`` (nothing is mailed).

    Creates the list. Returns how many alerts were recorded. Calling it for a client that already has a list adds
    nothing and returns 0 (two workers racing: the second finds the first one's list).
    """
    path = path_for(client)
    with _locked(path):
        if _read(path) is not None:
            return 0
        stamp = _now()
        handled = {str(fid): {"status": STATUS_BASELINE, "at": stamp} for fid in baseline_ids}
        _write(path, {"client": _safe_client(client), "activated_at": stamp, "handled": handled})
        return len(handled)


def begin_send(client: str, fusion_id: str) -> bool:
    """Claim the alert for sending. True for exactly one caller; False when it is already in the list."""
    path = path_for(client)
    with _locked(path):
        data = _read(path)
        if data is None:
            raise StoreError(f"{client}: the handled list does not exist; activate it first")
        if fusion_id in data["handled"]:
            return False
        data["handled"][fusion_id] = {"status": STATUS_SENDING, "at": _now()}
        _write(path, data)
        return True


def mark_sent(client: str, fusion_id: str) -> None:
    """The transport accepted the message: the alert is now ``sent`` (with the time)."""
    path = path_for(client)
    with _locked(path):
        data = _read(path)
        if data is None:
            raise StoreError(f"{client}: the handled list does not exist")
        data["handled"][fusion_id] = {"status": STATUS_SENT, "at": _now()}
        _write(path, data)


def release(client: str, fusion_id: str) -> None:
    """The message was NOT accepted: take the claim back so the next check sends it. Never touches a ``sent`` entry."""
    path = path_for(client)
    with _locked(path):
        data = _read(path)
        if data is None:
            return
        if data["handled"].get(fusion_id, {}).get("status") == STATUS_SENDING:
            del data["handled"][fusion_id]
            _write(path, data)


def stuck(client: str, now: Optional[datetime] = None) -> List[str]:
    """Alerts left ``sending`` for over an hour: a process died between claiming and recording the result.

    They are never mailed again (the message may have gone out); a person decides, by looking at the transport
    log, whether to delete the entry from the file.
    """
    now = now or datetime.now(timezone.utc)
    found = []
    for fusion_id, entry in entries(client).items():
        if entry.get("status") != STATUS_SENDING:
            continue
        try:
            since = datetime.fromisoformat(entry["at"])
        except (KeyError, ValueError):
            since = None
        if since is None or now - since > STUCK_AFTER:
            found.append(fusion_id)
    return sorted(found)


# ---------------------------------------------------------------------------
# State store (mailing Spec 2, change 1): one ledger object per alert
# ---------------------------------------------------------------------------
#
# ``ledger/high_severity/{client}/v1/{FusionID}.json`` with the same statuses, plus ``failed`` (a rejected send: pending
# again, never deleted) and ``unknown`` (the transport did not answer: never re-sent). The activation is the claim
# ``claims/high_severity_activation/{client}/activated.json``. The switches of ``state_store`` decide which side owns
# the decision; the functions above are the file side and keep their names for callers and tests.

from . import state_store as _state_store  # noqa: E402

LEDGER_SERVICE = "high_severity"
ACTIVATION_SERVICE = "high_severity_activation"
STATUS_FAILED = "failed"
STATUS_UNKNOWN = "unknown"
_PENDING_STATUSES = (STATUS_FAILED,)  # in the store: a rejected send stays as data, and is pending again

_file_is_activated, _file_handled_ids, _file_entries = is_activated, handled_ids, entries
_file_activate, _file_begin_send, _file_mark_sent, _file_release, _file_stuck = activate, begin_send, mark_sent, release, stuck


def _store_call(what: str, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (_state_store.StoreUnavailable, ValueError) as exc:
        raise StoreError(f"state store unreachable ({what}): {exc}") from exc


def _dual(what: str, fn, *args, **kwargs) -> None:
    if not _state_store.dual_write() or _state_store.store_decides():
        return
    try:
        fn(*args, **kwargs)
    except (_state_store.StoreUnavailable, ValueError) as exc:
        logger.warning("high-severity list dual-write: %s not written to the state store: %s", what, exc)


def is_activated(client: str) -> bool:  # noqa: F811
    if _state_store.store_decides():
        return _store_call("activation", _state_store.read, ACTIVATION_SERVICE, client, "activated") is not None
    return _file_is_activated(client)


def entries(client: str) -> Dict[str, dict]:  # noqa: F811
    if _state_store.store_decides():
        return _store_call("entries", _state_store.ledger_entries, LEDGER_SERVICE, client)
    return _file_entries(client)


def handled_ids(client: str) -> frozenset:  # noqa: F811
    """Every FusionID that is handled (never mailed again). In the store a ``failed`` entry is pending, not handled."""
    if _state_store.store_decides():
        return frozenset(fid for fid, entry in entries(client).items() if entry.get("status") not in _PENDING_STATUSES)
    return _file_handled_ids(client)


def _store_activate(client: str, baseline_ids) -> int:
    if not _state_store.claim(ACTIVATION_SERVICE, client, "activated", {"baseline": len(baseline_ids)}):
        return 0
    for fid in baseline_ids:
        _state_store.ledger_create(LEDGER_SERVICE, client, str(fid), STATUS_BASELINE)
    _state_store.finish(ACTIVATION_SERVICE, client, "activated", "activated", baseline=len(baseline_ids))
    return len(baseline_ids)


def activate(client: str, baseline_ids: Iterable[str]) -> int:  # noqa: F811
    ids = [str(fid) for fid in baseline_ids]
    if _state_store.store_decides():
        count = _store_call("activate", _store_activate, client, ids)
        try:
            _file_activate(client, ids)
        except StoreError as exc:
            logger.warning("high-severity list: file copy of the activation not written: %s", exc)
        return count
    count = _file_activate(client, ids)
    if count:
        _dual("activation", _store_activate, client, ids)
    return count


def _store_begin(client: str, fusion_id: str) -> bool:
    if _state_store.ledger_create(LEDGER_SERVICE, client, fusion_id, STATUS_SENDING):
        return True
    return _state_store.ledger_transition(LEDGER_SERVICE, client, fusion_id, _PENDING_STATUSES, STATUS_SENDING)


def begin_send(client: str, fusion_id: str) -> bool:  # noqa: F811
    """Claim the alert for sending. True for exactly one caller. The store decides under ``MAILING_STATE_READ=store``
    (unreachable -> :class:`StoreError`: the check stops and sends nothing)."""
    if _state_store.store_decides():
        won = _store_call("begin_send", _store_begin, client, fusion_id)
        if won:
            try:
                if fusion_id not in _file_entries(client):
                    _file_begin_send(client, fusion_id)
            except StoreError as exc:
                logger.warning("high-severity list: file copy of the claim not written: %s", exc)
        return won
    won = _file_begin_send(client, fusion_id)
    if won:
        _dual("claim", _store_begin, client, fusion_id)
    return won


def mark_sent(client: str, fusion_id: str) -> None:  # noqa: F811
    if _state_store.store_decides():
        _store_call("mark_sent", _state_store.ledger_transition, LEDGER_SERVICE, client, fusion_id, (STATUS_SENDING,), STATUS_SENT)
        try:
            _file_mark_sent(client, fusion_id)
        except StoreError as exc:
            logger.warning("high-severity list: file copy of 'sent' not written: %s", exc)
        return
    _file_mark_sent(client, fusion_id)
    _dual("sent", _state_store.ledger_transition, LEDGER_SERVICE, client, fusion_id, (STATUS_SENDING,), STATUS_SENT)


def release(client: str, fusion_id: str) -> None:  # noqa: F811
    """The message was NOT accepted (rejected): pending again. In the store the entry becomes ``failed`` (kept)."""
    if _state_store.store_decides():
        _store_call("release", _state_store.ledger_transition, LEDGER_SERVICE, client, fusion_id, (STATUS_SENDING,), STATUS_FAILED)
        try:
            _file_release(client, fusion_id)
        except StoreError as exc:
            logger.warning("high-severity list: file copy of the release not written: %s", exc)
        return
    _file_release(client, fusion_id)
    _dual("failed", _state_store.ledger_transition, LEDGER_SERVICE, client, fusion_id, (STATUS_SENDING,), STATUS_FAILED)


def mark_unknown(client: str, fusion_id: str) -> None:
    """The transport did not answer: the alert is never re-sent. The file keeps ``sending`` (which already blocks a
    re-send); the store records ``unknown``. Never raises."""
    if not _state_store.store_written():
        return
    try:
        _state_store.ledger_transition(LEDGER_SERVICE, client, fusion_id, (STATUS_SENDING,), STATUS_UNKNOWN)
    except (_state_store.StoreUnavailable, ValueError) as exc:
        logger.error("high-severity list: 'unknown' not recorded in the state store (client=%s FusionID=%s): %s",
                     client, fusion_id, exc)


def stuck(client: str, now: Optional[datetime] = None) -> List[str]:  # noqa: F811
    if not _state_store.store_decides():
        return _file_stuck(client, now)
    now = now or datetime.now(timezone.utc)
    found = []
    for fusion_id, entry in entries(client).items():
        if entry.get("status") != STATUS_SENDING:
            continue
        try:
            since = datetime.fromisoformat(entry["at"])
        except (KeyError, ValueError):
            since = None
        if since is None or now - since > STUCK_AFTER:
            found.append(fusion_id)
    return sorted(found)

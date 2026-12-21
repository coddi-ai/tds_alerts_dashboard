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

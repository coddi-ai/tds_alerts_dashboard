"""
Ledger of the per-alert mail engine (mailing Spec 4 change 3): one entry per ``(source, client, alert_id)``.

States
    baseline   present when the engine was first activated for the client, imported from the legacy handled list,
               or held by the re-issue guard (``reason`` says which). Never mailed, unless the guard's release turns
               a held one back into a candidate (the entry is removed while the alert is still within 24 hours).
    excluded   a criterion failed (``criterion`` names it). Evaluated again while the alert is within 24 hours.
    claimed    one check owns the alert and is handing it to the transport.
    sent       the transport accepted it (in shadow mode: "would send", ``delivery: shadow``).
    failed     the transport rejected it; retried while the age is at most 24 hours.
    unknown    the outcome is not known (timeout, crash while claimed): never retried.
    expired    passed 24 hours without being sent (``reason`` says why, e.g. "held back: gate failed at ...").

How "at most once" holds across processes and machines
    * An entry is created with a **conditional create**: the whole document is written to a temp file and hard-linked
      to its final name, which fails if the name exists. Exactly one creator wins, and a reader never sees half a file.
    * A state change (``excluded``/``failed`` -> ``claimed``, ``claimed`` -> ``sent`` ...) is made under the entry's
      lock file (``O_CREAT | O_EXCL``) and only if the entry is still in an expected state, so two checks cannot both
      claim a retried alert.
    * An entry that cannot be read is an error (:class:`LedgerError`), never "no entry": a damaged ledger must stop the
      check, not mail again.

Where it lives: ``<mailing state dir>/per_alert/<mode>/<source>/<client>/`` (``logs/mailing`` by default), outside the
data folder the S3 mirror rewrites, next to the legacy handled list and the slot markers. Shadow mode has its own tree
(``mode = shadow``), so the live ledger of Spec 5 starts from its own activation. This local backend is what exists until
Spec 2's state store: the engine uses only the methods of :class:`Ledger`, so a store-backed class with the same
methods (conditional create = S3 ``If-None-Match``) replaces it.

Times are stored in UTC (ISO 8601).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence

from src.utils.logger import get_logger

from . import config

logger = get_logger(__name__)

SOURCE_V1 = "v1"

BASELINE = "baseline"
EXCLUDED = "excluded"
CLAIMED = "claimed"
SENT = "sent"
FAILED = "failed"
UNKNOWN = "unknown"
EXPIRED = "expired"
STATES = (BASELINE, EXCLUDED, CLAIMED, SENT, FAILED, UNKNOWN, EXPIRED)

REASON_ACTIVATION = "activation"
REASON_LEGACY = "legacy handled list"
REASON_GUARD = "re-issue guard"

LOCK_WAIT_SECONDS = 30.0
LOCK_STALE_SECONDS = 120.0
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,150}$")
_thread_lock = threading.Lock()


class LedgerError(RuntimeError):
    """The ledger could not be read or written. The check that meets it stops and sends nothing."""


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: Optional[datetime]) -> Optional[str]:
    return None if moment is None else moment.astimezone(timezone.utc).isoformat()


def file_name(alert_id: str) -> str:
    """The entry's file name: the id itself when it is a plain token, otherwise a digest (the id is stored inside)."""
    text = str(alert_id)
    if _SAFE_ID.match(text) and text not in (".", ".."):
        return f"{text}.json"
    return f"x-{hashlib.sha256(text.encode('utf-8')).hexdigest()[:40]}.json"


def _safe_client(client: str) -> str:
    key = config.normalize_client(client)
    if not re.fullmatch(r"[a-z0-9_\-]+", key):
        raise LedgerError(f"not a client key: {client!r}")
    return key


class Ledger:
    """The ledger of one ``(mode, source, client)``."""

    def __init__(self, client: str, *, mode: str = "shadow", source: str = SOURCE_V1, root: Optional[Path] = None):
        self.client = _safe_client(client)
        self.mode = mode
        self.source = source
        base = Path(root) if root is not None else config.get_state_dir() / "per_alert"
        self.directory = base / mode / source / self.client
        self.entries_dir = self.directory / "entries"

    # -- files ----------------------------------------------------------------
    def _entry_path(self, alert_id: str) -> Path:
        return self.entries_dir / file_name(alert_id)

    @staticmethod
    def _read_json(path: Path) -> Optional[dict]:
        for attempt in range(5):
            try:
                raw = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return None
            except PermissionError:  # Windows: a writer is replacing it right now
                time.sleep(0.02 * (2 ** attempt))
                continue
            except OSError as exc:
                raise LedgerError(f"could not read {path.name}: {exc}") from exc
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise LedgerError(f"{path.name} is not valid JSON ({exc})") from exc
            if not isinstance(data, dict):
                raise LedgerError(f"{path.name} is not a ledger document")
            return data
        raise LedgerError(f"could not read {path.name}: still locked by a writer")

    @staticmethod
    def _create(path: Path, data: dict) -> bool:
        """Conditional create: True only for the caller that made the file (the content is complete when visible)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            try:
                os.link(tmp, path)
                return True
            except FileExistsError:
                return False
            except (AttributeError, NotImplementedError, OSError):
                # A file system without hard links: exclusive create, then write (a reader retries a half file).
                try:
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    return False
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(tmp.read_text(encoding="utf-8"))
                return True
        except OSError as exc:
            raise LedgerError(f"could not create {path.name}: {exc}") from exc
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _replace(path: Path, data: dict) -> None:
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            for attempt in range(6):
                try:
                    os.replace(tmp, path)
                    return
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.05 * (2 ** attempt))
        except OSError as exc:
            raise LedgerError(f"could not write {path.name}: {exc}") from exc
        finally:
            tmp.unlink(missing_ok=True)

    @contextmanager
    def _locked(self, path: Path) -> Iterator[None]:
        lock = path.with_name(path.name + ".lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        with _thread_lock:
            while True:
                try:
                    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    try:
                        stale = time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS
                    except OSError:
                        continue
                    if stale:
                        logger.warning("per-alert ledger: removing a stale lock %s", lock.name)
                        lock.unlink(missing_ok=True)
                        continue
                    if time.monotonic() > deadline:
                        raise LedgerError(f"could not take the lock {lock.name} in {LOCK_WAIT_SECONDS:.0f}s")
                    time.sleep(0.02)
                    continue
                except OSError as exc:
                    raise LedgerError(f"could not take the lock {lock.name}: {exc}") from exc
                os.close(fd)
                break
            try:
                yield
            finally:
                lock.unlink(missing_ok=True)

    # -- activation -----------------------------------------------------------
    @property
    def activation_path(self) -> Path:
        return self.directory / "activation.json"

    def activation(self) -> Optional[dict]:
        return self._read_json(self.activation_path)

    def is_activated(self) -> bool:
        return self.activation() is not None

    def activate(self, present_ids: Iterable[str], legacy: Optional[Dict[str, str]] = None,
                 at: Optional[datetime] = None) -> Optional[int]:
        """First activation: every alert already present is ``baseline`` (nothing is sent), legacy-handled ones marked so.

        Recorded as one document (conditional create), so two instances racing produce one activation. Returns how many
        alerts were baselined, or None when another instance had already activated the client.
        """
        legacy = {str(key): str(value) for key, value in (legacy or {}).items()}
        ids = sorted({str(item) for item in present_ids if str(item).strip()} | set(legacy))
        stamp = _iso(at or now_utc())
        document = {
            "source": self.source, "client": self.client, "mode": self.mode, "activated_at": stamp,
            "baseline_ids": ids, "legacy": legacy,
        }
        if not self._create(self.activation_path, document):
            return None
        return len(ids)

    def baseline_ids(self) -> frozenset:
        return frozenset((self.activation() or {}).get("baseline_ids", ()))

    # -- entries --------------------------------------------------------------
    def get(self, alert_id: str) -> Optional[dict]:
        return self._read_json(self._entry_path(alert_id))

    def state_of(self, alert_id: str, baseline: Optional[frozenset] = None) -> Optional[str]:
        """The alert's state: its entry's, ``baseline`` when the activation lists it, else None (no entry)."""
        entry = self.get(alert_id)
        if entry is not None:
            return entry.get("state")
        if alert_id in (baseline if baseline is not None else self.baseline_ids()):
            return BASELINE
        return None

    def _document(self, alert_id: str, state: str, at: datetime, **fields) -> dict:
        stamp = _iso(at)
        body = {"source": self.source, "client": self.client, "alert_id": str(alert_id), "state": state,
                "created_at": stamp, "updated_at": stamp, "history": [{"state": state, "at": stamp,
                                                                     "reason": fields.get("reason")}]}
        body.update({key: value for key, value in fields.items() if value is not None})
        return body

    def create(self, alert_id: str, state: str, *, at: Optional[datetime] = None, **fields) -> bool:
        """Conditional create of the alert's entry in ``state``. False when an entry already exists (someone else's)."""
        if state not in STATES:
            raise ValueError(f"unknown ledger state {state!r}")
        return self._create(self._entry_path(alert_id), self._document(alert_id, state, at or now_utc(), **fields))

    def transition(self, alert_id: str, expected: Sequence[str], state: str, *, at: Optional[datetime] = None,
                   **fields) -> bool:
        """Move an existing entry from one of ``expected`` to ``state`` (under its lock). False when it is elsewhere."""
        if state not in STATES:
            raise ValueError(f"unknown ledger state {state!r}")
        path = self._entry_path(alert_id)
        with self._locked(path):
            entry = self._read_json(path)
            if entry is None or entry.get("state") not in expected:
                return False
            stamp = _iso(at or now_utc())
            entry["history"] = list(entry.get("history") or []) + [
                {"state": state, "at": stamp, "reason": fields.get("reason")}]
            entry.update({key: value for key, value in fields.items() if value is not None})
            entry["state"], entry["updated_at"] = state, stamp
            self._replace(path, entry)
            return True

    def claim(self, alert_id: str, *, at: Optional[datetime] = None, **fields) -> bool:
        """Own the alert for sending: a new ``claimed`` entry, or ``excluded``/``failed`` -> ``claimed``. One winner."""
        if self.create(alert_id, CLAIMED, at=at, **fields):
            return True
        return self.transition(alert_id, (EXCLUDED, FAILED), CLAIMED, at=at, **fields)

    def record_excluded(self, alert_id: str, criterion: str, reason: str, verdicts: List[dict],
                        at: Optional[datetime] = None, **fields) -> bool:
        if self.create(alert_id, EXCLUDED, at=at, criterion=criterion, reason=reason, verdicts=verdicts, **fields):
            return True
        return self.transition(alert_id, (EXCLUDED, FAILED), EXCLUDED, at=at, criterion=criterion, reason=reason,
                               verdicts=verdicts, **fields)

    def release_guard(self, alert_id: str) -> bool:
        """Remove a guard-held ``baseline`` entry so the alert is a candidate again (the caller checks its age)."""
        path = self._entry_path(alert_id)
        with self._locked(path):
            entry = self._read_json(path)
            if entry is None or entry.get("state") != BASELINE or entry.get("reason") != REASON_GUARD:
                return False
            try:
                path.unlink()
            except OSError as exc:
                raise LedgerError(f"could not remove {path.name}: {exc}") from exc
            return True

    def entries(self) -> List[dict]:
        """Every entry (reports and admin actions; a check never lists the whole ledger)."""
        if not self.entries_dir.is_dir():
            return []
        found = []
        for path in sorted(self.entries_dir.glob("*.json")):
            data = self._read_json(path)
            if data is not None:
                found.append(data)
        return found

    # -- check bookkeeping ----------------------------------------------------
    @property
    def _checks_path(self) -> Path:
        return self.directory / "checks.json"

    def check_state(self) -> dict:
        """``{"watermark": <UTC ISO of the last passed check's start>, "gate_failures": [labels since then]}``."""
        return self._read_json(self._checks_path) or {}

    def record_gate_failure(self, label: str) -> None:
        with self._locked(self._checks_path):
            data = self.check_state()
            failures = list(data.get("gate_failures") or [])
            if label not in failures:
                failures.append(label)
            data["gate_failures"] = failures
            self._replace(self._checks_path, data)

    def record_passed_check(self, check_start: datetime) -> None:
        """The watermark only moves forward; the gate failures it covered are cleared."""
        with self._locked(self._checks_path):
            data = self.check_state()
            previous = data.get("watermark")
            if previous is None or datetime.fromisoformat(previous) < check_start:
                data["watermark"] = _iso(check_start)
            data["gate_failures"] = []
            self._replace(self._checks_path, data)

    def append_log(self, record: dict) -> None:
        """One line per check (the shadow-mode comparison report reads it)."""
        path = self.directory / "checks.log.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
        try:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            logger.warning("per-alert ledger: could not append to %s", path.name)

    def read_log(self) -> List[dict]:
        path = self.directory / "checks.log.jsonl"
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        records = []
        for line in lines:
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
        return records

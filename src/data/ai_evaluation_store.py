"""Files of "Evaluación IA": rounds, frozen examples, one JSON file per graded report, and the master that guides them.

Layout (``data/ai_evaluations/`` under the data root, ``DASHBOARD_DATA_ROOT``)::

    oil/active_round.json
    oil/rounds/{round_id}/round.json
    oil/rounds/{round_id}/examples.parquet
    oil/rounds/{round_id}/master.json
    oil/rounds/{round_id}/evaluations/{report_key}.json

The same relative path, under ``MultiTechnique Alerts/ai_evaluations/``, is the S3 key. The start-up mirror
(``src/data/s3_downloader.py``) downloads that prefix into ``data/`` and DELETES every local file S3 does not have, so a file
that exists only on disk can vanish at the next start. Every file of this view is therefore written to S3 FIRST and to the disk
second (the pattern of ``src/campbell_ai/persistence.py`` and ``src/data/alert_followup_store.py``), and a grade counts as saved
only when S3 accepted it.

Rules this module owns
----------------------
* **The evaluation files are the source of truth.** ``master.json`` is derived from them (``rebuild_master``); it is patched after
  every save, but it can be deleted and rebuilt and gives the same pending / resolved reports.
* **One report, one file.** Different reports never share a file. A save carries the revision the user opened; if someone saved
  the report since, the save is rejected and the stored evaluation comes back (``SaveOutcome.status == "conflict"``).
* **Partial input is never stored.** A file exists only for a complete evaluation, so "has a file" is "resolved".
* **Concurrency.** A lock per report covers "check the revision, write the file"; a lock on the master covers "patch the master".
  Locks are small files on the (shared) disk, outside S3, with a stale timeout.
* **Where it is written.** ``storage_mode()``: ``"s3"`` (S3 first, then disk) in production or with ``AI_EVALUATION_SYNC_S3=true``;
  ``"local"`` (disk only) anywhere else, so a development machine never writes to the shared bucket by accident. The screen says
  "modo local" in that case.

Bucket / prefix: ``AI_EVALUATION_S3_BUCKET`` (falls back to ``BUCKET_NAME``), ``AI_EVALUATION_S3_PREFIX`` (default
``MultiTechnique Alerts/ai_evaluations``). Credentials are the ones of the other S3 code.
"""

from __future__ import annotations

import copy
import io
import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence

import pandas as pd

from src.data.alert_followup_s3 import default_client as _default_s3_client
from src.data.alert_followup_s3 import is_not_found, put_with_retry

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
TECHNIQUE = "oil"
DEFAULT_S3_PREFIX = "MultiTechnique Alerts/ai_evaluations"
CONTENT_TYPE = "application/json; charset=utf-8"

GRADE_MIN, GRADE_MAX = 1, 7
MAX_JUSTIFICATION_CHARS = 4000
GOOD, BAD = "good", "bad"
LABEL_VALUES = (GOOD, BAD)
PENDING, RESOLVED = "pending", "resolved"

# Round ids are v1, v2... (named by the team) or r001, r002... (numbered by the command); a report key is "{client}__{sample number}"
# with anything unsafe escaped (see report_key()).
_ROUND_ID = re.compile(r"^(?:r\d{3,6}|v\d{1,4})$")


def round_number(round_id: str) -> int:
    """``v1`` -> 1, ``r002`` -> 2."""
    return int(re.sub(r"\D", "", check_round_id(round_id)))
_REPORT_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}__[A-Za-z0-9._~-]{1,120}$")

JSON_COLUMNS = ("values_json", "previous_json", "limits_json", "history_json")
META_COLUMNS = (
    "report_key", "client", "sample_number", "sample_date", "unit_id", "machine_name", "component_name",
    "report_status", "anomaly_type", "tracking_state",
)

EVALUATION_FIELDS = (
    "report_key", "round_id", "client", "sample_number", "ai_comment_grade", "ai_comment_justification",
    "sample_condition", "anomaly_type", "tracking_state", "graded_values", "created_by", "created_at",
    "updated_by", "updated_at", "revision", "schema_version",
)


class StoreError(Exception):
    """A write that failed. ``code`` is ``"s3"`` (S3 did not accept it), ``"local"`` or ``"lock"``; ``str()`` is never shown to the user."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class RoundError(Exception):
    """A round cannot be created or found (no eligible reports, duplicate sample numbers, an id that does not exist)."""


# --------------------------------------------------------------------------- time


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    """``2026-12-14T15:02:11.123456Z``: sortable, always UTC."""
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


# --------------------------------------------------------------------------- where it is written


def storage_mode() -> str:
    """``"s3"`` when saves go to S3 first, ``"local"`` when this machine writes to its own disk only."""
    from src.utils import environment as env_config

    flag = env_config.get_env("AI_EVALUATION_SYNC_S3")
    if flag is not None:
        return "s3" if env_config.env_flag("AI_EVALUATION_SYNC_S3") else "local"
    return "s3" if env_config.is_production() else "local"


@dataclass(frozen=True)
class S3Target:
    bucket: str
    prefix: str = DEFAULT_S3_PREFIX
    region: str = "us-east-1"

    def key(self, relative: str) -> str:
        """``MultiTechnique Alerts/ai_evaluations/oil/rounds/r001/round.json`` for ``oil/rounds/r001/round.json``."""
        return f"{self.prefix.strip('/')}/{relative}"


def s3_target() -> S3Target:
    """Bucket and prefix of the evaluations; raises ``StoreError("s3")`` when no bucket is configured."""
    from src.utils import environment as env_config

    bucket = env_config.get_env("AI_EVALUATION_S3_BUCKET") or env_config.get_env("BUCKET_NAME")
    if not bucket:
        raise StoreError("s3", "no S3 bucket configured: set AI_EVALUATION_S3_BUCKET (or BUCKET_NAME)")
    return S3Target(
        bucket=bucket,
        prefix=(env_config.get_env("AI_EVALUATION_S3_PREFIX") or DEFAULT_S3_PREFIX).strip("/"),
        region=os.getenv("AWS_DEFAULT_REGION") or "us-east-1",
    )


def ai_root() -> Path:
    """``data/ai_evaluations`` under the data root the loaders read (``DASHBOARD_DATA_ROOT``)."""
    return Path(os.getenv("DASHBOARD_DATA_ROOT", "data")).expanduser() / "ai_evaluations"


def local_path(relative: str) -> Path:
    parts = [part for part in relative.replace("\\", "/").split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise StoreError("local", f"not a valid relative path: {relative!r}")
    return ai_root().joinpath(*parts)


# --------------------------------------------------------------------------- relative paths


def oil_prefix() -> str:
    return TECHNIQUE


def active_round_relative() -> str:
    return f"{TECHNIQUE}/active_round.json"


def round_relative(round_id: str, *parts: str) -> str:
    return "/".join([TECHNIQUE, "rounds", check_round_id(round_id), *parts])


def check_round_id(round_id: Any) -> str:
    text = str(round_id or "")
    if not _ROUND_ID.match(text):
        raise RoundError(f"not a valid round id: {round_id!r}")
    return text


def check_report_key(key: Any) -> str:
    text = str(key or "")
    if not _REPORT_KEY.match(text):
        raise RoundError(f"not a valid report key: {key!r}")
    return text


def _escape_segment(value: Any) -> str:
    """Sample numbers are plain ASCII in practice; anything else is escaped (``~`` + hex) so a key is always a safe file name."""
    out = []
    for char in str(value).strip():
        out.append(char if re.match(r"[A-Za-z0-9._-]", char) else "".join(f"~{byte:02x}" for byte in char.encode("utf-8")))
    return "".join(out)


def report_key(client: Any, sample_number: Any) -> str:
    """The identity of a report: client + sample number (``emin__2310011417``). Reversible escaping, so two reports never share a key."""
    return f"{str(client).strip().lower()}__{_escape_segment(sample_number)}"


# --------------------------------------------------------------------------- locks


class LockTimeout(StoreError):
    def __init__(self, name: str = ""):
        super().__init__("lock", f"could not take the lock {name}")


_THREAD_LOCKS: Dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def _thread_lock(name: str) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        return _THREAD_LOCKS.setdefault(name, threading.Lock())


@contextmanager
def file_lock(path: Path, *, timeout: float = 30.0, stale: float = 180.0) -> Iterator[None]:
    """A lock between threads (a lock object) and between processes sharing the disk (an exclusively created file).

    The file is the lock: ``O_CREAT | O_EXCL`` either creates it or fails, on POSIX and on Windows. A lock older than ``stale``
    seconds belongs to a process that died and is taken over. The files live next to the data, outside S3, and are never uploaded.
    """
    thread_lock = _thread_lock(str(path))
    if not thread_lock.acquire(timeout=timeout):
        raise LockTimeout(path.name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout
        while True:
            try:
                descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(descriptor, f"{os.getpid()}".encode("ascii"))
                finally:
                    os.close(descriptor)
                break
            except FileExistsError:
                try:
                    age = time.time() - path.stat().st_mtime
                except FileNotFoundError:
                    continue
                if age > stale:
                    logger.warning("ai evaluation: taking over a stale lock %s (%.0f s old)", path.name, age)
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    continue
                if time.monotonic() > deadline:
                    raise LockTimeout(path.name)
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                path.unlink()
            except OSError:
                pass
    finally:
        thread_lock.release()


def _report_lock_path(round_id: str, key: str) -> Path:
    return local_path(round_relative(round_id, ".locks", f"{check_report_key(key)}.lock"))


def _master_lock_path(round_id: str) -> Path:
    return local_path(round_relative(round_id, ".locks", "master.lock"))


# --------------------------------------------------------------------------- writing (S3 first, then the disk)


def _write_local(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(body)
    os.replace(tmp, path)


@dataclass
class WriteResult:
    s3: bool = False        # S3 accepted the object
    local: bool = False     # the disk copy exists


def write_file(relative: str, body: bytes, *, mode: Optional[str] = None, s3_client: Any = None, content_type: str = CONTENT_TYPE,
               retry_delays: Sequence[float] = ()) -> WriteResult:
    """Write one file, S3 first. Raises ``StoreError("s3")`` when S3 did not accept it (nothing is written locally then).

    In ``"local"`` mode only the disk is written. When S3 accepted the object but the disk write failed the result says so
    (``local=False``): the data is durable, the caller keeps it in memory.
    """
    mode = mode or storage_mode()
    result = WriteResult()
    if mode == "s3":
        try:
            target = s3_target()
            put_with_retry(s3_client or _default_s3_client(target.region), target.bucket, target.key(relative), body,
                           delays=retry_delays, content_type=content_type)
        except StoreError:
            raise
        except Exception as exc:  # noqa: BLE001 - botocore, no credentials, a network error
            # The text can carry bucket names or keys: log it, never show it.
            logger.error("ai evaluation: the S3 put of %s FAILED (%s): %s", relative, type(exc).__name__, exc)
            raise StoreError("s3") from exc
        result.s3 = True
    try:
        _write_local(local_path(relative), body)
        result.local = True
    except OSError as exc:
        if mode != "s3":
            raise StoreError("local") from exc
        logger.error("ai evaluation: S3 has %s but the disk copy could not be written (%s)", relative, exc)
    return result


def put_s3(relative: str, body: bytes, *, s3_client: Any = None, content_type: str = CONTENT_TYPE, retry_delays: Sequence[float] = ()) -> None:
    """Upload one file to S3 only (the disk is not touched). Raises ``StoreError("s3")``."""
    try:
        target = s3_target()
        put_with_retry(s3_client or _default_s3_client(target.region), target.bucket, target.key(relative), body,
                       delays=retry_delays, content_type=content_type)
    except StoreError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("ai evaluation: the S3 put of %s FAILED (%s): %s", relative, type(exc).__name__, exc)
        raise StoreError("s3") from exc


def s3_object_size(relative: str, *, s3_client: Any = None) -> Optional[int]:
    """The size of the object in S3, ``None`` when it does not exist. Any other failure raises ``StoreError("s3")``."""
    try:
        target = s3_target()
        head = (s3_client or _default_s3_client(target.region)).head_object(Bucket=target.bucket, Key=target.key(relative))
        return int(head.get("ContentLength"))
    except StoreError:
        raise
    except Exception as exc:  # noqa: BLE001
        if is_not_found(exc):
            return None
        logger.error("ai evaluation: the S3 check of %s FAILED (%s): %s", relative, type(exc).__name__, exc)
        raise StoreError("s3") from exc


def json_bytes(document: Any, *, indent: Optional[int] = 2) -> bytes:
    separators = None if indent else (",", ":")
    return json.dumps(document, ensure_ascii=False, indent=indent, separators=separators, default=str).encode("utf-8")


def write_json(relative: str, document: Any, *, indent: Optional[int] = 2, **kwargs: Any) -> WriteResult:
    return write_file(relative, json_bytes(document, indent=indent), **kwargs)


def read_s3_json(relative: str, *, s3_client: Any = None) -> Optional[dict]:
    """The object in S3, ``None`` when it does not exist. Any other failure raises ``StoreError("s3")``."""
    try:
        target = s3_target()
        response = (s3_client or _default_s3_client(target.region)).get_object(Bucket=target.bucket, Key=target.key(relative))
        document = json.loads(response["Body"].read().decode("utf-8"))
    except StoreError:
        raise
    except Exception as exc:  # noqa: BLE001
        if is_not_found(exc):
            return None
        logger.error("ai evaluation: the S3 read of %s FAILED (%s): %s", relative, type(exc).__name__, exc)
        raise StoreError("s3") from exc
    return document if isinstance(document, dict) else None


def _read_local_json(path: Path) -> Optional[dict]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return document if isinstance(document, dict) else None


# --------------------------------------------------------------------------- active round and rounds


def read_active_round() -> Optional[dict]:
    """``{"round_id": "r001", "activated_at": ...}`` or ``None`` when no round was created yet."""
    document = _read_local_json(local_path(active_round_relative()))
    if not document:
        return None
    try:
        check_round_id(document.get("round_id"))
    except RoundError:
        return None
    return document


def read_round(round_id: str) -> Optional[dict]:
    return _read_local_json(local_path(round_relative(round_id, "round.json")))


def list_rounds() -> List[dict]:
    """Every complete round on this disk (one with a ``round.json``), oldest first."""
    folder = ai_root() / TECHNIQUE / "rounds"
    rounds: List[dict] = []
    if folder.is_dir():
        for entry in sorted(folder.iterdir()):
            if entry.is_dir() and _ROUND_ID.match(entry.name):
                document = _read_local_json(entry / "round.json")
                if document:
                    rounds.append(document)
    return sorted(rounds, key=lambda item: (int(item.get("number") or 0), str(item.get("round_id"))))


def round_label(round_doc: Optional[dict]) -> str:
    return f"{int((round_doc or {}).get('number') or 0)}"


def active_round() -> Optional[dict]:
    """The ``round.json`` of the active round, or ``None``."""
    pointer = read_active_round()
    return read_round(pointer["round_id"]) if pointer else None


# --------------------------------------------------------------------------- examples


def examples_path(round_id: str) -> Path:
    return local_path(round_relative(round_id, "examples.parquet"))


_META_CACHE: Dict[str, tuple] = {}
_META_LOCK = threading.Lock()


def read_examples_meta(round_id: str) -> pd.DataFrame:
    """The light columns of every example (no JSON payloads), cached until the file changes."""
    path = examples_path(round_id)
    try:
        stat = path.stat()
    except OSError:
        return pd.DataFrame(columns=list(META_COLUMNS))
    signature = (stat.st_mtime_ns, stat.st_size)
    with _META_LOCK:
        cached = _META_CACHE.get(str(path))
        if cached and cached[0] == signature:
            return cached[1].copy()
    frame = pd.read_parquet(path, columns=list(META_COLUMNS))
    frame["sample_date"] = pd.to_datetime(frame["sample_date"])
    with _META_LOCK:
        _META_CACHE[str(path)] = (signature, frame)
    return frame.copy()


def read_example(round_id: str, key: str) -> Optional[dict]:
    """One frozen example with its JSON payloads decoded (``values``, ``previous``, ``limits``, ``history``), or ``None``."""
    key = check_report_key(key)
    path = examples_path(round_id)
    if not path.exists():
        return None
    frame = pd.read_parquet(path, filters=[("report_key", "==", key)])
    if frame.empty:
        return None
    row = frame.iloc[0].to_dict()
    for column in JSON_COLUMNS:
        raw = row.pop(column, None)
        try:
            row[column[: -len("_json")]] = json.loads(raw) if isinstance(raw, str) and raw else None
        except ValueError:
            row[column[: -len("_json")]] = None
    for name, value in list(row.items()):
        if isinstance(value, float) and value != value:
            row[name] = None
        elif value is pd.NaT:
            row[name] = None
    return row


# --------------------------------------------------------------------------- evaluations


def is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, float) and value != value) or str(value).strip() == ""


def valid_evaluation(document: Any) -> bool:
    """A readable, complete evaluation: grade 1-7, a justification and a Bien / Mal condition. Anything else is not "resolved"."""
    if not isinstance(document, dict):
        return False
    grade = document.get("ai_comment_grade")
    if isinstance(grade, bool) or not isinstance(grade, int) or not GRADE_MIN <= grade <= GRADE_MAX:
        return False
    if is_blank(document.get("ai_comment_justification")):
        return False
    if document.get("sample_condition") not in LABEL_VALUES:
        return False
    for name in ("anomaly_type", "tracking_state"):
        if document.get(name) not in (None, *LABEL_VALUES):
            return False
    return bool(document.get("report_key")) and isinstance(document.get("revision"), int)


def evaluations_dir(round_id: str) -> Path:
    return local_path(round_relative(round_id, "evaluations"))


def evaluation_relative(round_id: str, key: str) -> str:
    return round_relative(round_id, "evaluations", f"{check_report_key(key)}.json")


_EVAL_CACHE: Dict[str, tuple] = {}
_EVAL_LOCK = threading.Lock()
# What this process wrote: the screen reflects a save at once even if the disk copy could not be written.
_RECENT: Dict[tuple, dict] = {}


def reset_memory() -> None:
    """Forget everything held in memory (tests)."""
    with _EVAL_LOCK:
        _EVAL_CACHE.clear()
        _RECENT.clear()
    with _META_LOCK:
        _META_CACHE.clear()
    _MASTER_STATE.clear()
    _MASTER_CACHE.clear()


def _read_evaluation_file(path: Path) -> Optional[dict]:
    try:
        stat = path.stat()
    except OSError:
        return None
    signature = (stat.st_mtime_ns, stat.st_size)
    with _EVAL_LOCK:
        cached = _EVAL_CACHE.get(str(path))
        if cached and cached[0] == signature:
            return cached[1]
    document = _read_local_json(path)
    if not valid_evaluation(document):
        if document is not None or path.exists():
            logger.warning("ai evaluation: skipping an unreadable or incomplete file %s", path.name)
        return None
    with _EVAL_LOCK:
        _EVAL_CACHE[str(path)] = (signature, document)
    return document


def read_evaluation(round_id: str, key: str) -> Optional[dict]:
    """The stored evaluation of one report (this disk, plus what this process wrote), or ``None``: the report is pending."""
    document = _read_evaluation_file(local_path(evaluation_relative(round_id, key)))
    recent = _RECENT.get((round_id, key))
    if recent is not None and (document is None or int(recent.get("revision", 0)) > int(document.get("revision", 0))):
        return recent
    return document


def load_evaluations(round_id: str) -> Dict[str, dict]:
    """``{report_key: evaluation}`` of every resolved report of the round. Unchanged files are not parsed again."""
    folder = evaluations_dir(round_id)
    found: Dict[str, dict] = {}
    if folder.is_dir():
        try:
            names = [entry.name for entry in os.scandir(folder) if entry.is_file() and entry.name.endswith(".json")]
        except OSError:
            names = []
        for name in names:
            document = _read_evaluation_file(folder / name)
            if document is not None:
                found[str(document["report_key"])] = document
    for (recent_round, key), document in list(_RECENT.items()):
        if recent_round == round_id and (key not in found or int(document.get("revision", 0)) > int(found[key].get("revision", 0))):
            found[key] = document
    return found


# --------------------------------------------------------------------------- master


MASTER_FIELDS = (
    "report_key", "client", "sample_number", "unit", "machine", "component", "sample_date", "report_status", "status",
    "updated_by", "updated_at",
)
_MASTER_STATE: Dict[str, float] = {}      # round id -> monotonic time of the last failed attempt to persist a rebuilt master
_PERSIST_BACKOFF_SECONDS = 60.0


def master_relative(round_id: str) -> str:
    return round_relative(round_id, "master.json")


def _master_rows(round_id: str, evaluations: Dict[str, dict], meta: Optional[pd.DataFrame] = None) -> List[dict]:
    meta = read_examples_meta(round_id) if meta is None else meta
    rows: List[dict] = []
    for record in meta.sort_values(["sample_date", "report_key"], ascending=[False, True]).to_dict("records"):
        key = record["report_key"]
        evaluation = evaluations.get(key)
        sample_date = record.get("sample_date")
        rows.append({
            "report_key": key,
            "client": record["client"],
            "sample_number": str(record["sample_number"]),
            "unit": record["unit_id"],
            "machine": record["machine_name"],
            "component": record["component_name"],
            "sample_date": None if pd.isna(sample_date) else pd.Timestamp(sample_date).strftime("%Y-%m-%d"),
            "report_status": record["report_status"],
            "status": RESOLVED if evaluation else PENDING,
            "updated_by": evaluation.get("updated_by") if evaluation else None,
            "updated_at": evaluation.get("updated_at") if evaluation else None,
        })
    return rows


def _master_document(round_id: str, rows: List[dict]) -> dict:
    resolved = sum(1 for row in rows if row["status"] == RESOLVED)
    return {
        "schema_version": SCHEMA_VERSION,
        "round_id": round_id,
        "generated_at": iso(utc_now()),
        "total": len(rows),
        "resolved": resolved,
        "pending": len(rows) - resolved,
        "reports": rows,
    }


def build_master(round_id: str, meta: Optional[pd.DataFrame] = None) -> dict:
    """The master as the evaluation files say it is (nothing is written). ``meta`` is the examples frame when it is not on disk yet."""
    return _master_document(round_id, _master_rows(round_id, load_evaluations(round_id), meta))


def rebuild_master(round_id: str, *, mode: Optional[str] = None, s3_client: Any = None, persist: bool = True) -> dict:
    """Recompute the master from the evaluation files and (by default) write it, S3 first. Deleting ``master.json`` and calling this
    gives the same pending and resolved reports. A failed write is logged and the rebuilt master is still returned."""
    try:
        with file_lock(_master_lock_path(round_id)):
            document = build_master(round_id)
            if persist:
                _persist_master(round_id, document, mode, s3_client)
            return document
    except LockTimeout:
        logger.warning("ai evaluation: the master of %s is busy; returning it unsaved", round_id)
        return build_master(round_id)


def _persist_master(round_id: str, document: dict, mode: Optional[str], s3_client: Any) -> None:
    try:
        write_json(master_relative(round_id), document, indent=None, mode=mode, s3_client=s3_client)
        _MASTER_STATE.pop(round_id, None)
    except StoreError as exc:
        _MASTER_STATE[round_id] = time.monotonic()
        logger.warning("ai evaluation: the rebuilt master of %s was not written (%s)", round_id, exc.code)


_MASTER_CACHE: Dict[str, tuple] = {}


def read_master(round_id: str) -> Optional[dict]:
    """The master on this disk (cached until the file changes). Treat the result as read-only; ``copy.deepcopy`` it to change it."""
    path = local_path(master_relative(round_id))
    try:
        stat = path.stat()
    except OSError:
        return None
    signature = (stat.st_mtime_ns, stat.st_size)
    cached = _MASTER_CACHE.get(str(path))
    if cached and cached[0] == signature:
        return cached[1]
    document = _read_local_json(path)
    if not document or not isinstance(document.get("reports"), list):
        return None
    _MASTER_CACHE[str(path)] = (signature, document)
    return document


def _resolved_count(round_id: str) -> int:
    """Evaluation files on disk, plus what this process wrote that the disk does not show: what the master has to agree with."""
    folder = evaluations_dir(round_id)
    names: set = set()
    if folder.is_dir():
        try:
            names = {entry.name for entry in os.scandir(folder) if entry.is_file() and entry.name.endswith(".json")}
        except OSError:
            names = set()
    extra = sum(1 for (recent_round, key) in list(_RECENT) if recent_round == round_id and f"{key}.json" not in names)
    return len(names) + extra


def load_master(round_id: str, *, mode: Optional[str] = None, s3_client: Any = None) -> dict:
    """The master the screen reads. It is rebuilt when it is missing, or when the number of evaluation files and the number of
    resolved reports it lists disagree (a save whose master update failed): the files win."""
    document = read_master(round_id)
    if document is None:
        return rebuild_master(round_id, mode=mode, s3_client=s3_client)
    if int(document.get("resolved", 0)) != _resolved_count(round_id):
        last_failure = _MASTER_STATE.get(round_id)
        persist = last_failure is None or time.monotonic() - last_failure > _PERSIST_BACKOFF_SECONDS
        return rebuild_master(round_id, mode=mode, s3_client=s3_client, persist=persist)
    return document


def _update_master(round_id: str, evaluation: dict, *, mode: Optional[str], s3_client: Any) -> None:
    """Patch one row of the master from the newest evaluation of that report. Never raises: the evaluation is already saved, and a
    master that falls behind is rebuilt from the files by ``load_master``."""
    try:
        with file_lock(_master_lock_path(round_id)):
            key = evaluation["report_key"]
            latest = read_evaluation(round_id, key)
            if latest is None or int(latest.get("revision", 0)) < int(evaluation.get("revision", 0)):
                latest = evaluation
            document = read_master(round_id)
            if document is None:
                document = build_master(round_id)
            else:
                document = copy.deepcopy(document)
                for row in document["reports"]:
                    if row["report_key"] == key:
                        row["status"] = RESOLVED
                        row["updated_by"] = latest.get("updated_by")
                        row["updated_at"] = latest.get("updated_at")
                        break
                document = _master_document(round_id, document["reports"])
            write_json(master_relative(round_id), document, indent=None, mode=mode, s3_client=s3_client)
    except Exception as exc:  # noqa: BLE001 - see the docstring
        logger.warning("ai evaluation: the master of %s was not updated (%s)", round_id, type(exc).__name__)


# --------------------------------------------------------------------------- saving


@dataclass
class SaveOutcome:
    status: str                         # "saved" | "conflict" | "invalid" | "error" | "locked"
    evaluation: Optional[dict] = None   # the stored evaluation ("saved": the new one; "conflict": the one that is there now)
    mode: str = "local"
    error: str = ""                     # a short code: s3 | local | lock | grade | justification | condition | anomaly | tracking | report | round
    duplicate: bool = False

    @property
    def ok(self) -> bool:
        return self.status == "saved"

    @property
    def synced(self) -> bool:
        return self.ok and self.mode == "s3"


def _applicable(value: Any) -> bool:
    return not is_blank(value)


def _same_content(evaluation: dict, fields: dict) -> bool:
    return all(evaluation.get(name) == value for name, value in fields.items())


def validate_input(example: dict, *, grade: Any, justification: Any, sample_condition: Any, anomaly_type: Any, tracking_state: Any) -> tuple:
    """``(fields, error)``. ``fields`` is what would be stored; ``error`` is the first missing or invalid item, ``""`` when complete.

    A label the data has no value for (``anomalyType`` / ``trackingState`` empty) is not asked: it is stored as null whatever the
    browser sent. The three labels are otherwise required, and Bien / Mal are the only values.
    """
    try:
        grade_value = int(grade)
        if isinstance(grade, bool) or str(grade).strip() != str(grade_value) or not GRADE_MIN <= grade_value <= GRADE_MAX:
            raise ValueError
    except (TypeError, ValueError):
        return {}, "grade"
    text = str(justification or "").strip()
    if not text:
        return {}, "justification"
    if sample_condition not in LABEL_VALUES:
        return {}, "condition"
    anomaly, tracking = None, None
    if _applicable(example.get("anomaly_type")):
        if anomaly_type not in LABEL_VALUES:
            return {}, "anomaly"
        anomaly = anomaly_type
    if _applicable(example.get("tracking_state")):
        if tracking_state not in LABEL_VALUES:
            return {}, "tracking"
        tracking = tracking_state
    return {
        "ai_comment_grade": grade_value,
        "ai_comment_justification": text[:MAX_JUSTIFICATION_CHARS],
        "sample_condition": sample_condition,
        "anomaly_type": anomaly,
        "tracking_state": tracking,
    }, ""


def _current_evaluation(round_id: str, key: str, mode: str, s3_client: Any) -> Optional[dict]:
    """What is stored for the report now. In S3 mode S3 is the truth (an object it lacks does not exist), on a disk-only machine the disk."""
    if mode == "s3":
        document = read_s3_json(evaluation_relative(round_id, key), s3_client=s3_client)
        return document if valid_evaluation(document) else None
    return read_evaluation(round_id, key)


def save_evaluation(round_id: str, key: str, *, user: str, grade: Any, justification: Any, sample_condition: Any, anomaly_type: Any = None,
                    tracking_state: Any = None, base_revision: Any = 0, mode: Optional[str] = None, s3_client: Any = None,
                    now: Optional[datetime] = None, retry_delays: Sequence[float] = ()) -> SaveOutcome:
    """Create or update the evaluation of one report. Never raises.

    ``base_revision`` is the revision the user opened (0: the report was pending). If the stored revision is another one, somebody saved
    since: nothing is written and the stored evaluation comes back (``status == "conflict"``). The same user saving the same content
    twice (a double click) is not a conflict. The file is written to S3 first; if S3 does not accept it nothing is stored and
    ``status == "error"`` (``error == "s3"``) so the screen keeps the form filled.
    """
    mode = mode or storage_mode()
    try:
        round_id, key = check_round_id(round_id), check_report_key(key)
    except RoundError:
        return SaveOutcome("invalid", mode=mode, error="report")
    try:
        example = read_example(round_id, key)
    except Exception:  # noqa: BLE001 - an unreadable examples file
        logger.exception("ai evaluation: examples of %s could not be read", round_id)
        return SaveOutcome("error", mode=mode, error="round")
    if example is None:
        return SaveOutcome("invalid", mode=mode, error="report")
    fields, problem = validate_input(example, grade=grade, justification=justification, sample_condition=sample_condition,
                                     anomaly_type=anomaly_type, tracking_state=tracking_state)
    if problem:
        return SaveOutcome("invalid", mode=mode, error=problem)
    try:
        base = int(base_revision or 0)
    except (TypeError, ValueError):
        base = 0
    moment = iso(now or utc_now())
    try:
        with file_lock(_report_lock_path(round_id, key)):
            current = _current_evaluation(round_id, key, mode, s3_client)
            current_revision = int(current.get("revision", 0)) if current else 0
            if base != current_revision:
                if current and current.get("updated_by") == user and _same_content(current, fields):
                    return SaveOutcome("saved", current, mode, duplicate=True)
                return SaveOutcome("conflict", current, mode)
            document = {
                "report_key": key,
                "round_id": round_id,
                "client": example["client"],
                "sample_number": str(example["sample_number"]),
                **fields,
                "graded_values": {
                    "ai_recommendation": example.get("ai_recommendation"),
                    "report_status": example.get("report_status"),
                    "anomalyType": None if is_blank(example.get("anomaly_type")) else example.get("anomaly_type"),
                    "trackingState": None if is_blank(example.get("tracking_state")) else example.get("tracking_state"),
                },
                "created_by": current.get("created_by", user) if current else user,
                "created_at": current.get("created_at", moment) if current else moment,
                "updated_by": user,
                "updated_at": moment,
                "revision": current_revision + 1,
                "schema_version": SCHEMA_VERSION,
            }
            write_json(evaluation_relative(round_id, key), document, mode=mode, s3_client=s3_client, retry_delays=retry_delays)
            with _EVAL_LOCK:
                _RECENT[(round_id, key)] = document
    except LockTimeout:
        return SaveOutcome("locked", mode=mode, error="lock")
    except StoreError as exc:
        return SaveOutcome("error", mode=mode, error=exc.code)
    except Exception:  # noqa: BLE001 - never let a save raise into a callback
        logger.exception("ai evaluation: unexpected failure while saving %s", key)
        return SaveOutcome("error", mode=mode, error="s3" if mode == "s3" else "local")
    _update_master(round_id, document, mode=mode, s3_client=s3_client)
    return SaveOutcome("saved", document, mode)

"""S3 side of "Seguimiento de alertas": ONE definition of bucket, prefix and credentials, used by the screen's writes
(``alert_followup_store``) and by the data pipeline (``alert_followup_pipeline``, ``scripts/build_alert_followup.py``).

    data/alert_followup/bronze/{client}/events/dt=YYYY-MM-DD/{utc_ts}_{event_id}.json
 -> s3://{bucket}/MultiTechnique Alerts/alert_followup/bronze/{client}/events/dt=YYYY-MM-DD/{utc_ts}_{event_id}.json

The key mirrors the local layout under the prefix the app's start-up download mirrors (``MultiTechnique Alerts/`` ->
``data/``), so a started instance receives the events exactly where the dashboard reads them. That mirror DELETES every
local file S3 does not have: a file that exists only on disk can vanish at the next start, which is why nothing counts as
written before it is in S3 and why the pipeline sweeps what is local-only (``outbox_sweep``).

What this module offers (every function takes the S3 client as an argument, so tests pass a stub):

* ``pull_missing``   additive download of the events S3 has and the disk lacks. It never deletes a local file.
* ``outbox_sweep``   upload the local events S3 does not have (left by a failed put or a run without ``--sync-s3``).
* ``verify``         reconcile local against S3: ``missing_in_s3`` / ``missing_local`` / size or ETag differences.
* ``acquire_lock``   cross-machine run lock: a conditional put (``If-None-Match: *``) outside the mirrored prefix.

Nothing here ever deletes an event, locally or in S3 (a lock object is the only thing it deletes, and it is its own).

Bucket: ``ALERT_FOLLOWUP_S3_BUCKET`` (falls back to ``BUCKET_NAME``); prefix: ``ALERT_FOLLOWUP_S3_PREFIX`` (default
``MultiTechnique Alerts/alert_followup``; the layer ``bronze`` and the client follow it). Credentials are the ones of the
other S3 scripts (``ACCESS_KEY`` / ``SECRET_KEY``, else the task role).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

LAYER = "bronze"
EVENTS = "events"
DEFAULT_S3_PREFIX = "MultiTechnique Alerts/alert_followup"
CONTENT_TYPE = "application/json; charset=utf-8"
PUT_RETRY_DELAYS = (1.0, 3.0, 9.0)      # a failed put of the pipeline is tried again after 1 s, 3 s and 9 s
LOCK_PREFIX = "locks/alert_followup"
LOCK_TTL = timedelta(hours=2)


class FollowupS3Error(Exception):
    """No bucket is configured, or S3 refused something the caller cannot go on without."""


class LockHeld(Exception):
    """Another run holds the client's lock (and it is younger than the TTL)."""

    def __init__(self, holder: dict):
        super().__init__(f"locked by {holder.get('host', '?')} pid={holder.get('pid', '?')} since {holder.get('started_at', '?')}")
        self.holder = holder


# --------------------------------------------------------------------------- target + client


@dataclass(frozen=True)
class S3Target:
    bucket: str
    prefix: str = DEFAULT_S3_PREFIX
    region: str = "us-east-1"

    def client_prefix(self, client: str, kind: str = EVENTS) -> str:
        """``MultiTechnique Alerts/alert_followup/bronze/emin/events/``: everything of one kind of one client."""
        return f"{self.prefix.strip('/')}/{LAYER}/{client}/{kind}/"

    def key(self, client: str, relative: str) -> str:
        """The key of a file whose path under ``data/alert_followup/bronze/{client}/`` is ``relative``."""
        return f"{self.prefix.strip('/')}/{LAYER}/{client}/{relative}"

    def relative(self, client: str, key: str) -> str:
        base = f"{self.prefix.strip('/')}/{LAYER}/{client}/"
        return key[len(base):] if key.startswith(base) else key

    def lock_key(self, client: str) -> str:
        """Outside the mirrored prefix, so the start-up download never brings a lock onto the disk."""
        return f"{LOCK_PREFIX}/{client}.json"


def s3_target() -> S3Target:
    """Bucket and prefix of the follow-up events; raises when no bucket is configured."""
    from src.utils import environment as env_config

    bucket = env_config.get_env("ALERT_FOLLOWUP_S3_BUCKET") or env_config.get_env("BUCKET_NAME")
    if not bucket:
        raise FollowupS3Error("no S3 bucket configured: set ALERT_FOLLOWUP_S3_BUCKET (or BUCKET_NAME)")
    return S3Target(
        bucket=bucket,
        prefix=(env_config.get_env("ALERT_FOLLOWUP_S3_PREFIX") or DEFAULT_S3_PREFIX).strip("/"),
        region=os.getenv("AWS_DEFAULT_REGION") or "us-east-1",
    )


_client = None
_client_lock = threading.Lock()


def default_client(region: str = "us-east-1"):
    """A boto3 S3 client from the credential sources of the other S3 code (``ACCESS_KEY`` / ``SECRET_KEY`` or the role)."""
    global _client
    with _client_lock:
        if _client is None:
            import boto3
            from botocore.config import Config

            kwargs: Dict[str, Any] = {
                "region_name": region,
                "config": Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=5, read_timeout=30),
            }
            access, secret = os.getenv("ACCESS_KEY"), os.getenv("SECRET_KEY")
            if access and secret:
                kwargs.update(aws_access_key_id=access, aws_secret_access_key=secret)
            _client = boto3.client("s3", **kwargs)
        return _client


def reset_client() -> None:
    """Forget the cached client (tests)."""
    global _client
    with _client_lock:
        _client = None


def error_code(exc: BaseException) -> str:
    """The S3 error code of a botocore ``ClientError`` (or of a stub that mimics one), ``""`` otherwise."""
    response = getattr(exc, "response", None) or {}
    return str((response.get("Error") or {}).get("Code") or "")


def is_not_found(exc: BaseException) -> bool:
    return error_code(exc) in ("404", "NoSuchKey", "NotFound") or isinstance(exc, FileNotFoundError)


def is_precondition_failed(exc: BaseException) -> bool:
    response = getattr(exc, "response", None) or {}
    status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return error_code(exc) in ("PreconditionFailed", "ConditionalRequestConflict") or status in (409, 412)


# --------------------------------------------------------------------------- put (with retry)


def put_with_retry(s3: Any, bucket: str, key: str, body: bytes, *, delays: Sequence[float] = (),
                   sleep: Callable[[float], None] = time.sleep, content_type: str = CONTENT_TYPE, **extra: Any) -> None:
    """One ``PutObject`` of the whole body under its final key. A failure is tried again after each delay; the last one raises."""
    attempt = 0
    while True:
        try:
            s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType=content_type, **extra)
            return
        except Exception as exc:  # noqa: BLE001 - botocore, a stub's, a network error
            if attempt >= len(delays):
                raise
            logger.warning("alert follow-up: the S3 put of %s failed (%s); trying again in %.0f s", key, type(exc).__name__, delays[attempt])
            sleep(delays[attempt])
            attempt += 1


# --------------------------------------------------------------------------- local files


def local_event_files(local_root: Path, kind: str = EVENTS) -> Dict[str, Path]:
    """``{relative path: file}`` of every event file under ``local_root/events`` (``events/dt=…/….json``)."""
    found: Dict[str, Path] = {}
    folder = Path(local_root) / kind
    if not folder.is_dir():
        return found
    try:
        days = [entry for entry in os.scandir(folder) if entry.is_dir() and entry.name.startswith("dt=")]
    except OSError:
        return found
    for day in days:
        try:
            for entry in os.scandir(day.path):
                if entry.is_file() and entry.name.endswith(".json"):
                    found[f"{kind}/{day.name}/{entry.name}"] = Path(entry.path)
        except OSError:
            continue
    return found


def _write_atomic(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
    tmp.write_bytes(body)
    os.replace(tmp, path)


def md5_of(body: bytes) -> str:
    return hashlib.md5(body).hexdigest()  # noqa: S324 - compared with S3's ETag, not a security use


# --------------------------------------------------------------------------- listing


def list_remote(s3: Any, target: S3Target, client: str, kind: str = EVENTS) -> Dict[str, dict]:
    """``{relative path: {"size": n, "etag": "md5"}}`` of every object of one kind of one client in S3."""
    prefix = target.client_prefix(client, kind)
    found: Dict[str, dict] = {}
    token: Optional[str] = None
    while True:
        kwargs: Dict[str, Any] = {"Bucket": target.bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        page = s3.list_objects_v2(**kwargs)
        for item in page.get("Contents") or []:
            key = str(item.get("Key") or "")
            if key.endswith(".json"):
                found[target.relative(client, key)] = {"size": int(item.get("Size", 0)), "etag": str(item.get("ETag", "")).strip('"')}
        token = page.get("NextContinuationToken") if page.get("IsTruncated") else None
        if not token:
            return found


# --------------------------------------------------------------------------- pull (additive)


@dataclass
class PullResult:
    remote: int = 0
    downloaded: int = 0
    failed: List[str] = field(default_factory=list)


def pull_missing(s3: Any, target: S3Target, client: str, local_root: Path, kind: str = EVENTS) -> PullResult:
    """Download every object S3 has and the disk lacks. Events are immutable, so the name alone says "already here".

    Additive only: a local file is never replaced, deleted or touched. This is what lets a run on any machine see the
    events written by the screen, by the dashboard job or by an earlier backfill."""
    result = PullResult()
    remote = list_remote(s3, target, client, kind)
    result.remote = len(remote)
    for relative in sorted(remote):
        path = Path(local_root) / relative
        if path.exists():
            continue
        try:
            body = s3.get_object(Bucket=target.bucket, Key=target.key(client, relative))["Body"].read()
            _write_atomic(path, body)
            result.downloaded += 1
        except Exception as exc:  # noqa: BLE001 - one object must not stop the others
            logger.error("alert follow-up: could not download %s (%s)", relative, type(exc).__name__)
            result.failed.append(relative)
    return result


# --------------------------------------------------------------------------- outbox sweep


@dataclass
class OutboxResult:
    local: int = 0
    uploaded: int = 0
    failed: List[str] = field(default_factory=list)


def outbox_sweep(s3: Any, target: S3Target, client: str, local_root: Path, *, delays: Sequence[float] = (),
                 sleep: Callable[[float], None] = time.sleep, kind: str = EVENTS) -> OutboxResult:
    """Upload every local event file S3 does not have (a failed put, an interrupted run, a run without ``--sync-s3``)."""
    result = OutboxResult()
    remote = list_remote(s3, target, client, kind)
    local = local_event_files(local_root, kind)
    result.local = len(local)
    for relative in sorted(local):
        if relative in remote:
            continue
        try:
            put_with_retry(s3, target.bucket, target.key(client, relative), local[relative].read_bytes(), delays=delays, sleep=sleep)
            result.uploaded += 1
        except Exception as exc:  # noqa: BLE001
            logger.error("alert follow-up: could not upload %s (%s)", relative, type(exc).__name__)
            result.failed.append(relative)
    return result


# --------------------------------------------------------------------------- verify


def verify(s3: Any, target: S3Target, client: str, local_root: Path, kind: str = EVENTS) -> dict:
    """Reconcile the disk against S3. ``missing_in_s3`` counts the local files S3 lacks or holds with another size / ETag
    (the ETag of a single-part object is the MD5 of its body); ``missing_local`` the objects the disk lacks."""
    remote = list_remote(s3, target, client, kind)
    local = local_event_files(local_root, kind)
    missing_in_s3: List[str] = []
    for relative, path in sorted(local.items()):
        entry = remote.get(relative)
        if entry is None:
            missing_in_s3.append(relative)
            continue
        body = path.read_bytes()
        etag = entry.get("etag", "")
        if entry.get("size") != len(body) or ("-" not in etag and etag and etag != md5_of(body)):
            missing_in_s3.append(relative)
    missing_local = sorted(set(remote) - set(local))
    return {
        "local_files": len(local), "s3_files": len(remote),
        "missing_in_s3": len(missing_in_s3), "missing_local": len(missing_local),
        "examples_missing_in_s3": missing_in_s3[:5], "examples_missing_local": missing_local[:5],
    }


# --------------------------------------------------------------------------- cross-machine run lock


@dataclass
class Lock:
    key: str
    held: bool                     # False when conditional writes are not supported: the run goes on without a lock
    body: dict = field(default_factory=dict)

    def release(self, s3: Any, target: S3Target) -> None:
        """Delete the lock object. Best effort: a lock that stays is replaced after the TTL."""
        if not self.held:
            return
        try:
            s3.delete_object(Bucket=target.bucket, Key=self.key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("alert follow-up: could not release the lock %s (%s); it expires by itself", self.key, type(exc).__name__)


def acquire_lock(s3: Any, target: S3Target, client: str, *, mode: str, now: Optional[datetime] = None,
                 ttl: timedelta = LOCK_TTL) -> Lock:
    """Take ``s3://{bucket}/locks/alert_followup/{client}.json`` with a conditional put (``If-None-Match: *``).

    Raises ``LockHeld`` when another run holds it and it is younger than ``ttl``; an older lock is stale and is replaced.
    When the installed boto3 / the bucket cannot do conditional writes the run goes on WITHOUT a lock (``held=False``, a
    warning): the tolerant reader (duplicates are no-ops) and the operating rule "no manual run in working hours" cover it."""
    now = now or datetime.now(timezone.utc)
    key = target.lock_key(client)
    body = {"host": socket.gethostname(), "pid": os.getpid(), "mode": mode, "started_at": now.isoformat()}
    payload = json.dumps(body).encode("utf-8")
    for _ in range(3):
        try:
            s3.put_object(Bucket=target.bucket, Key=key, Body=payload, ContentType="application/json", IfNoneMatch="*")
            return Lock(key, True, body)
        except Exception as exc:  # noqa: BLE001
            if type(exc).__name__ in ("ParamValidationError", "TypeError"):
                logger.warning("alert follow-up: conditional writes are not supported here; %s runs without the S3 lock", client)
                return Lock(key, False, body)
            if not is_precondition_failed(exc):
                raise
        holder = _read_lock(s3, target, key)
        if holder is None:      # it vanished between the put and the read: take it
            continue
        started = _parse(holder.get("started_at"))
        if started is not None and now - started < ttl:
            raise LockHeld(holder)
        logger.warning("alert follow-up: replacing a stale lock of %s (%s)", client, holder.get("started_at"))
        try:
            s3.delete_object(Bucket=target.bucket, Key=key)
        except Exception as exc:  # noqa: BLE001
            if not is_not_found(exc):
                raise
    raise LockHeld({"host": "?", "pid": "?", "started_at": "?"})


def _read_lock(s3: Any, target: S3Target, key: str) -> Optional[dict]:
    try:
        raw = s3.get_object(Bucket=target.bucket, Key=key)["Body"].read()
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        if is_not_found(exc):
            return None
        return {}          # unreadable: it has no start time to trust, so it counts as stale


def _parse(value: Any) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)

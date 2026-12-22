"""Storage under the mailing state store, the config store and the partitioner run record (mailing Spec 2).

Neutral module (``src/stores``): the partitioner and the mails both use it; ``src/mailing/store_backend.py`` is an alias.

Two backends with the SAME key layout (plan §11.2), so code and tests never care which one is behind:

    mailing/{environment}/claims/{service}/{client}/{slot_key}.json
    mailing/{environment}/ledger/{service}/{client}/{source}/{alert_id}.json
    mailing/{environment}/config/current.json            (+ config/versions/, config/audit/)
    partitioner/{environment}/runs/{date}/{slot}.json
    partitioner/{environment}/clients/{client}/latest.json

* ``S3Backend``  production. Objects under ``MAILING_STORE_PREFIX`` (default: none, so keys start with ``mailing/`` and
  ``partitioner/``), which is OUTSIDE ``MultiTechnique Alerts/``: the app's mirror never downloads or deletes them.
  ``create`` is a conditional put (``If-None-Match: *``): exactly one creator wins across processes, containers and
  machines. ``replace`` is a conditional put (``If-Match: <etag>``).
* ``FileBackend`` development and tests. Files under ``MAILING_STORE_DIR`` (default ``logs/store``); ``create`` is
  ``O_CREAT | O_EXCL``, ``replace`` compares a content hash under a lock file.

Every operation that cannot reach the store raises :class:`StoreUnavailable`. Callers decide: the state store fails
closed (nothing is sent), the config store fails soft (last good version for 24 hours).

Which backend: ``MAILING_STORE_BACKEND`` = ``file`` (default) | ``s3``. Bucket: ``MAILING_STORE_BUCKET`` (falls back to
``BUCKET_NAME``). Nothing here logs object bodies: the config object holds e-mail addresses.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.utils import environment as config
from src.utils.logger import get_logger

logger = get_logger(__name__)

CONTENT_TYPE = "application/json; charset=utf-8"
BACKEND_FILE, BACKEND_S3 = "file", "s3"
MIRRORED_PREFIX = "MultiTechnique Alerts/"  # the app's S3 -> data/ mirror; the store must never live under it


class StoreUnavailable(RuntimeError):
    """The store could not be reached or answered something unusable."""


def dumps(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")


def _loads(raw: bytes, key: str) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise StoreUnavailable(f"{key} is not valid JSON ({type(exc).__name__})") from exc
    if not isinstance(data, dict):
        raise StoreUnavailable(f"{key} does not hold an object")
    return data


class Backend:
    """What the stores need. ``version`` is opaque (an ETag or a content hash)."""

    name = "abstract"

    def create(self, key: str, data: dict) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def get(self, key: str) -> Optional[Tuple[dict, str]]:  # pragma: no cover
        raise NotImplementedError

    def replace(self, key: str, data: dict, version: str) -> bool:  # pragma: no cover
        raise NotImplementedError

    def put(self, key: str, data: dict) -> None:  # pragma: no cover
        raise NotImplementedError

    def list(self, prefix: str) -> List[str]:  # pragma: no cover
        raise NotImplementedError

    def describe(self) -> str:  # pragma: no cover
        raise NotImplementedError


# --------------------------------------------------------------------------- files


class FileBackend(Backend):
    name = BACKEND_FILE
    _lock = threading.Lock()

    def __init__(self, root: os.PathLike | str):
        self.root = Path(root)

    def describe(self) -> str:
        return f"file:{self.root}"

    def _path(self, key: str) -> Path:
        if ".." in key.split("/") or key.startswith("/"):
            raise StoreUnavailable(f"not a store key: {key!r}")
        return self.root / key

    @staticmethod
    def _version(raw: bytes) -> str:
        return hashlib.sha256(raw).hexdigest()

    def create(self, key: str, data: dict) -> bool:
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        except OSError as exc:
            raise StoreUnavailable(f"could not create {key}: {type(exc).__name__}") from exc
        with os.fdopen(fd, "wb") as handle:
            handle.write(dumps(data))
        return True

    def get(self, key: str) -> Optional[Tuple[dict, str]]:
        path = self._path(key)
        for attempt in range(5):
            try:
                raw = path.read_bytes()
            except FileNotFoundError:
                return None
            except PermissionError:  # Windows: a writer is replacing it right now
                time.sleep(0.02 * (attempt + 1))
                continue
            except OSError as exc:
                raise StoreUnavailable(f"could not read {key}: {type(exc).__name__}") from exc
            if not raw:  # created by O_EXCL, body not written yet
                time.sleep(0.02 * (attempt + 1))
                continue
            return _loads(raw, key), self._version(raw)
        raise StoreUnavailable(f"could not read {key}: busy")

    def _write(self, path: Path, raw: bytes) -> None:
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_bytes(raw)
            for attempt in range(6):
                try:
                    os.replace(tmp, path)
                    return
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.05 * (2 ** attempt))
        finally:
            tmp.unlink(missing_ok=True)

    def _locked(self, path: Path):
        backend = self

        class _Lock:
            def __enter__(self_inner):
                lock = path.with_name(path.name + ".lock")
                deadline = time.monotonic() + 10
                backend._lock.acquire()
                while True:
                    try:
                        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                        self_inner.lock = lock
                        return self_inner
                    except FileExistsError:
                        try:
                            if time.time() - lock.stat().st_mtime > 60:
                                lock.unlink(missing_ok=True)
                                continue
                        except OSError:
                            continue
                        if time.monotonic() > deadline:
                            backend._lock.release()
                            raise StoreUnavailable(f"could not lock {path.name}")
                        time.sleep(0.02)

            def __exit__(self_inner, *exc):
                self_inner.lock.unlink(missing_ok=True)
                backend._lock.release()

        return _Lock()

    def replace(self, key: str, data: dict, version: str) -> bool:
        path = self._path(key)
        try:
            with self._locked(path):
                try:
                    current = path.read_bytes()
                except FileNotFoundError:
                    return False
                if self._version(current) != version:
                    return False
                self._write(path, dumps(data))
                return True
        except StoreUnavailable:
            raise
        except OSError as exc:
            raise StoreUnavailable(f"could not replace {key}: {type(exc).__name__}") from exc

    def put(self, key: str, data: dict) -> None:
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with self._locked(path):
                self._write(path, dumps(data))
        except StoreUnavailable:
            raise
        except OSError as exc:
            raise StoreUnavailable(f"could not write {key}: {type(exc).__name__}") from exc

    def list(self, prefix: str) -> List[str]:
        base = self._path(prefix.rstrip("/")) if prefix else self.root
        if not base.exists():
            return []
        keys = []
        for path in base.rglob("*.json"):
            if path.is_file():
                keys.append(path.relative_to(self.root).as_posix())
        return sorted(keys)


# --------------------------------------------------------------------------- S3


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None) or {}
    return str((response.get("Error") or {}).get("Code") or "")


def _http_status(exc: Exception) -> Optional[int]:
    response = getattr(exc, "response", None) or {}
    return (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")


class S3Backend(Backend):
    name = BACKEND_S3

    def __init__(self, client: Any, bucket: str, prefix: str = ""):
        self.client = client
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        if (self.prefix + "/").startswith(MIRRORED_PREFIX):
            raise StoreUnavailable(f"the store prefix must not be under {MIRRORED_PREFIX!r} (the app mirror deletes it)")

    def describe(self) -> str:
        return f"s3:{self.prefix or '(root)'}"  # never the bucket name in logs

    def _key(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def create(self, key: str, data: dict) -> bool:
        try:
            self.client.put_object(Bucket=self.bucket, Key=self._key(key), Body=dumps(data),
                                   ContentType=CONTENT_TYPE, IfNoneMatch="*")
            return True
        except Exception as exc:  # noqa: BLE001
            code, status = _error_code(exc), _http_status(exc)
            if code == "PreconditionFailed" or status == 412:
                return False
            if code == "ConditionalRequestConflict" or status == 409:
                return False  # another create of the same key is in flight: it wins
            raise StoreUnavailable(f"could not create {key}: {type(exc).__name__} {code}".strip()) from exc

    def get(self, key: str) -> Optional[Tuple[dict, str]]:
        try:
            answer = self.client.get_object(Bucket=self.bucket, Key=self._key(key))
            raw = answer["Body"].read()
        except Exception as exc:  # noqa: BLE001
            if _error_code(exc) in ("NoSuchKey", "404", "NotFound") or _http_status(exc) == 404:
                return None
            raise StoreUnavailable(f"could not read {key}: {type(exc).__name__} {_error_code(exc)}".strip()) from exc
        return _loads(raw, key), str(answer.get("ETag", ""))

    def replace(self, key: str, data: dict, version: str) -> bool:
        try:
            self.client.put_object(Bucket=self.bucket, Key=self._key(key), Body=dumps(data),
                                   ContentType=CONTENT_TYPE, IfMatch=version)
            return True
        except Exception as exc:  # noqa: BLE001
            code, status = _error_code(exc), _http_status(exc)
            if code in ("PreconditionFailed", "ConditionalRequestConflict", "NoSuchKey") or status in (404, 409, 412):
                return False
            raise StoreUnavailable(f"could not replace {key}: {type(exc).__name__} {code}".strip()) from exc

    def put(self, key: str, data: dict) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=self._key(key), Body=dumps(data), ContentType=CONTENT_TYPE)
        except Exception as exc:  # noqa: BLE001
            raise StoreUnavailable(f"could not write {key}: {type(exc).__name__} {_error_code(exc)}".strip()) from exc

    def list(self, prefix: str) -> List[str]:
        full = self._key(prefix)
        keys: List[str] = []
        try:
            paginator = self.client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=full):
                for item in page.get("Contents", []) or []:
                    key = item["Key"]
                    keys.append(key[len(self.prefix) + 1:] if self.prefix else key)
        except Exception as exc:  # noqa: BLE001
            raise StoreUnavailable(f"could not list {prefix}: {type(exc).__name__} {_error_code(exc)}".strip()) from exc
        return sorted(k for k in keys if k.endswith(".json"))


# --------------------------------------------------------------------------- selection

_BACKEND: Optional[Backend] = None
_BACKEND_KEY: Optional[tuple] = None
_FORCED: Optional[Backend] = None
_SELECT_LOCK = threading.Lock()


def default_dir() -> Path:
    configured = config.get_env("MAILING_STORE_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "logs" / "store"


def backend_name() -> str:
    return (config.get_env("MAILING_STORE_BACKEND", BACKEND_FILE) or BACKEND_FILE).lower()


def _make_s3_client():
    import boto3
    from botocore.config import Config

    kwargs: Dict[str, Any] = {
        "region_name": os.getenv("AWS_DEFAULT_REGION") or "us-east-1",
        "config": Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=5, read_timeout=20),
    }
    access, secret = os.getenv("ACCESS_KEY"), os.getenv("SECRET_KEY")
    if access and secret:
        kwargs.update(aws_access_key_id=access, aws_secret_access_key=secret)
    return boto3.client("s3", **kwargs)


def get_backend() -> Backend:
    """The backend the environment selects (cached; re-selected when the environment changes, e.g. in tests)."""
    global _BACKEND, _BACKEND_KEY
    if _FORCED is not None:
        return _FORCED
    name = backend_name()
    key = (name, str(default_dir()), config.get_env("MAILING_STORE_BUCKET") or config.get_env("BUCKET_NAME"),
           config.get_env("MAILING_STORE_PREFIX", ""))
    with _SELECT_LOCK:
        if _BACKEND is not None and _BACKEND_KEY == key:
            return _BACKEND
        if name == BACKEND_S3:
            bucket = key[2]
            if not bucket:
                raise StoreUnavailable("MAILING_STORE_BACKEND=s3 but no MAILING_STORE_BUCKET (or BUCKET_NAME) is set")
            _BACKEND = S3Backend(_make_s3_client(), bucket, key[3] or "")
        elif name == BACKEND_FILE:
            _BACKEND = FileBackend(default_dir())
        else:
            raise StoreUnavailable(f"unknown MAILING_STORE_BACKEND {name!r} (file or s3)")
        _BACKEND_KEY = key
        return _BACKEND


def set_backend(backend: Optional[Backend]) -> None:
    """Tests: force a backend (None goes back to the environment's)."""
    global _FORCED
    _FORCED = backend


def environment() -> str:
    """The environment segment of every key: ``production`` only for a production process."""
    return config.environment_name()

"""Test support for the mailing stores: an in-memory S3 with conditional writes, and a hermetic store fixture."""

from __future__ import annotations

import hashlib
import io
import threading

import pytest


class _ClientError(Exception):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}


class ConditionalS3:
    """``put_object`` with ``IfNoneMatch='*'`` / ``IfMatch=<etag>``, ``get_object``, ``list_objects_v2`` paginator."""

    def __init__(self):
        self.objects: dict = {}
        self.lock = threading.Lock()
        self.down = False
        self.calls: list = []

    def _check(self):
        if self.down:
            raise _ClientError("ServiceUnavailable", 503)

    def put_object(self, Bucket, Key, Body, ContentType=None, IfNoneMatch=None, IfMatch=None):
        self._check()
        with self.lock:
            self.calls.append(("put", Key))
            current = self.objects.get((Bucket, Key))
            if IfNoneMatch == "*" and current is not None:
                raise _ClientError("PreconditionFailed", 412)
            if IfMatch is not None and (current is None or current[1] != IfMatch):
                raise _ClientError("PreconditionFailed", 412)
            body = Body if isinstance(Body, bytes) else Body.encode()
            etag = '"' + hashlib.md5(body).hexdigest() + '"'
            self.objects[(Bucket, Key)] = (body, etag)
            return {"ETag": etag}

    def get_object(self, Bucket, Key):
        self._check()
        with self.lock:
            self.calls.append(("get", Key))
            found = self.objects.get((Bucket, Key))
        if found is None:
            raise _ClientError("NoSuchKey", 404)
        return {"Body": io.BytesIO(found[0]), "ETag": found[1]}

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        s3 = self

        class _Paginator:
            def paginate(self, Bucket, Prefix):
                s3._check()
                with s3.lock:
                    keys = sorted(k for (b, k) in s3.objects if b == Bucket and k.startswith(Prefix))
                yield {"Contents": [{"Key": k} for k in keys]}

        return _Paginator()


@pytest.fixture
def store_env(monkeypatch, tmp_path):
    """A hermetic store: file backend under tmp, every switch at its default, caches cleared."""
    from src.mailing import config_store, store_backend

    monkeypatch.setenv("MAILING_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MAILING_STORE_BACKEND", "file")
    for name in ("MAILING_STATE_DUAL_WRITE", "MAILING_STATE_READ", "MAILING_CONFIG_SOURCE", "MAILING_GATE_SOURCE",
                 "MAILING_PRESEND_PULL", "PARTITIONER_RUN_RECORD"):
        monkeypatch.delenv(name, raising=False)
    store_backend.set_backend(None)
    config_store.reset_cache()
    yield tmp_path / "store"
    store_backend.set_backend(None)
    config_store.reset_cache()

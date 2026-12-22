"""
Send record of the two fleet-history e-mails (one file per mail, client and send date).

Like the exactly-once markers of the other scheduled e-mails (``state.py``) the record is a file created atomically
(``O_CREAT | O_EXCL``): whoever creates it owns the slot, every other worker or restart gets ``False``. It lives under
``config.get_state_dir()`` (``logs/mailing``, a mounted volume), NOT under the data root, so the S3 -> EFS refresh that
deletes local files S3 does not have cannot touch it, and every machine that shares the folder sees it.

The record says what the requirement asks for: date, status, reference day (the cut), baseline day (Evolución), the
package ``run``, its ``published_at``, ``evidence_as_of`` and ``source_freshness``, units critical, units without
evidence and the time it was sent. A Problemas críticos record also keeps ``snapshot``, what the mail showed per unit
(points, level, previous average), which is the baseline of that week's Evolución mail. The Monday availability probe
(``fleet_probe``) is recorded here too: ``date``, ``expected_cut``, ``run``, ``cut_found``, ``published_at``, ``available``. A mail is
recorded as ``ok`` only after the mail transport accepted it. The claim is made BEFORE sending (at most once): a process
that dies mid-send leaves ``running`` and nothing re-sends it.

Statuses: ``running`` -> ``ok`` (sent) | ``failed`` (the send failed) | ``unknown`` (the transport did not answer in
time: the mail may have gone out; never re-sent) | ``gated`` (the data rule stopped it, nothing sent).
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from . import config, state_store

SUBDIR = "fleet_history"
STATUS_RUNNING, STATUS_OK, STATUS_FAILED, STATUS_GATED = "running", "ok", "failed", "gated"
STATUS_UNKNOWN = "unknown"


def _path(kind: str, client: str, send_date: date) -> Path:
    key = config.normalize_client(client)
    if not re.fullmatch(r"[a-z0-9_\-]+", key) or not re.fullmatch(r"[a-z_]+", kind):
        raise ValueError(f"not a valid record key: {kind!r} {client!r}")
    return config.get_state_dir() / SUBDIR / f"{kind}_{key}_{send_date.isoformat()}.json"


def _file_claim(kind: str, client: str, send_date: date) -> bool:
    path = _path(kind, client, send_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"kind": kind, "client": config.normalize_client(client), "send_date": send_date.isoformat(),
                   "status": STATUS_RUNNING, "claimed_at": datetime.now(timezone.utc).isoformat(), "pid": os.getpid()}, handle)
    return True


def claim(kind: str, client: str, send_date: date) -> bool:
    """Take the slot. True for exactly one caller (thread, worker or restart). Under the state-store switches the
    store decides (``state_store.coordinate_claim``; service = ``kind``, slot = the send date)."""
    _path(kind, client, send_date)  # validates the key before anything is written anywhere
    return state_store.coordinate_claim(kind, client, send_date.isoformat(), lambda: _file_claim(kind, client, send_date),
                                        {"send_date": send_date.isoformat()})


def finish(kind: str, client: str, send_date: date, status: str, null_fields: tuple = (), **fields) -> None:
    """Record the outcome and the data behind the mail. Best effort: the claim holds either way. A ``None`` field is left
    out, except those named in ``null_fields``, which are written as ``null`` (the availability probe: "no run" is data).
    The Monday ``snapshot`` travels with the record into the state store too."""
    store_fields = {key: value for key, value in fields.items() if value is not None}
    state_store.coordinate_finish(kind, client, send_date.isoformat(), status,
                                  lambda: _file_finish(kind, client, send_date, status, null_fields, **fields),
                                  **store_fields)


def _file_finish(kind: str, client: str, send_date: date, status: str, null_fields: tuple = (), **fields) -> None:
    path = _path(kind, client, send_date)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"kind": kind, "client": config.normalize_client(client), "send_date": send_date.isoformat()}
    data.update({key: value for key, value in fields.items() if value is not None or key in null_fields})
    data.update(status=status, finished_at=datetime.now(timezone.utc).isoformat())
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


def _file_read(kind: str, client: str, send_date: date) -> Optional[dict]:
    try:
        return json.loads(_path(kind, client, send_date).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read(kind: str, client: str, send_date: date) -> Optional[dict]:
    """The record, from where reads come (files, or the state store with ``MAILING_STATE_READ=store``)."""
    return state_store.coordinate_read(kind, client, send_date.isoformat(), lambda: _file_read(kind, client, send_date))


def monday_record(client: str, thursday: date) -> Optional[dict]:
    """The record of the Monday mail of the Thursday's week (three days earlier), whatever its status."""
    return read("fleet_critical", client, thursday - timedelta(days=3))

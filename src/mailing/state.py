"""
Persisted exactly-once marker for scheduled sends, keyed by `(client, scheduled date)` on disk, and by the ISO week of
the period in the state store (mailing Spec 2, changes 1 and 5).

A marker is a file created atomically (`O_CREAT | O_EXCL`): whichever process or thread
creates it owns that scheduled run, every other one gets `False` from :func:`claim`. The
file lives on disk (default `logs/mailing`, a mounted volume), so it is shared by all
workers and survives restarts. The claim is made BEFORE sending, which makes the run
at-most-once: if the process dies mid-send, nothing re-sends it (that would be the
catch-up flow, out of scope).

The weekly summary is also guarded by the ISO week of its period (``week``): with a configurable send day, a key by
date alone would let a mail go twice in one week when the day is moved after a send (Wednesday sent, then moved to
Friday). The week marker (``week_{client}_{YYYY-Www}.json``, and ``weekly_summary/{client}/{YYYY-Www}`` in the store)
makes that impossible. Markers written before the week guard existed are honoured: a date marker of any send day of the
same week counts as the week's claim.

The state-store switches (``state_store``: dual-write, read source) apply here through ``coordinate_claim`` /
``coordinate_finish``.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from . import config, state_store


KIND_SCHEDULED = "scheduled"
KIND_ERRATUM = "erratum"  # the one-time correction send has its own marker: it never touches the scheduled one

SERVICE_WEEKLY = "weekly_summary"
SERVICE_ERRATUM = "weekly_summary_erratum"
SERVICE_HIGH_SEVERITY_CHECK = "high_severity_check"


def _marker_path(client: str, scheduled_date: date, kind: str = KIND_SCHEDULED) -> Path:
    client = config.normalize_client(client)
    return config.get_state_dir() / f"{kind}_{client}_{scheduled_date.isoformat()}.json"


def _week_path(client: str, week: str) -> Path:
    return config.get_state_dir() / f"week_{config.normalize_client(client)}_{week}.json"


def period_week(period_start: date) -> str:
    """``2026-12-07`` (a Monday) -> ``2026-W50``: the key of the weekly summary of that period."""
    year, number, _ = period_start.isocalendar()
    return f"{year}-W{number:02d}"


def store_slot(client: str, scheduled_date: date, kind: str, week: Optional[str]) -> tuple:
    """``(service, slot_key)`` of a marker in the state store."""
    if kind == KIND_SCHEDULED:
        return SERVICE_WEEKLY, week or scheduled_date.isoformat()
    if kind == KIND_ERRATUM:
        return SERVICE_ERRATUM, scheduled_date.isoformat()
    if kind.startswith("high_severity_"):
        return SERVICE_HIGH_SEVERITY_CHECK, f"{scheduled_date.isoformat()}_{kind.rsplit('_', 1)[-1]}"
    return kind, scheduled_date.isoformat()


def _create(path: Path, body: dict) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(body, handle)
    return True


def _send_days_of_week(scheduled_date: date):
    """The seven send days whose period is the same week as ``scheduled_date``'s (its Monday to Sunday)."""
    monday = scheduled_date - timedelta(days=scheduled_date.weekday())
    return [monday + timedelta(days=offset) for offset in range(7)]


def _week_already_claimed_on_disk(client: str, scheduled_date: date) -> bool:
    return any(_marker_path(client, day).exists() for day in _send_days_of_week(scheduled_date) if day != scheduled_date)


def claim(
    client: str,
    scheduled_date: date,
    kind: str = KIND_SCHEDULED,
    initial_status: str = "sending",
    week: Optional[str] = None,
) -> bool:
    """Atomically take ownership of a scheduled run. True for exactly one caller.

    `initial_status` is what the marker says until `finish` records the outcome. ``week`` (weekly summary only): the
    ISO week of the period; the run is refused when that week was already claimed, whatever the day."""
    body = {
        "client": config.normalize_client(client),
        "scheduled_date": scheduled_date.isoformat(),
        "claimed_at": datetime.now(timezone.utc).isoformat(),
        "pid": os.getpid(),
        "status": initial_status,
    }
    if week:
        body["week"] = week

    def file_claim() -> bool:
        if week and kind == KIND_SCHEDULED:
            if _week_already_claimed_on_disk(client, scheduled_date):
                return False
            if not _create(_week_path(client, week), body):
                return False
        return _create(_marker_path(client, scheduled_date, kind), body)

    service, slot_key = store_slot(client, scheduled_date, kind, week)
    return state_store.coordinate_claim(service, client, slot_key, file_claim,
                                        {"scheduled_date": scheduled_date.isoformat(), "week": week})


def _file_finish(path: Path, client: str, scheduled_date: date, status: str, detail: Optional[str]) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"client": config.normalize_client(client), "scheduled_date": scheduled_date.isoformat()}
    data.update(status=status, finished_at=datetime.now(timezone.utc).isoformat())
    if detail:
        data["detail"] = detail
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


def finish(
    client: str, scheduled_date: date, status: str, detail: Optional[str] = None, kind: str = KIND_SCHEDULED,
    week: Optional[str] = None, **fields,
) -> None:
    """Record the outcome (`sent` / `failed` / `unknown`) in the marker. Best effort: the claim holds."""
    path = _marker_path(client, scheduled_date, kind)
    service, slot_key = store_slot(client, scheduled_date, kind, week)
    state_store.coordinate_finish(
        service, client, slot_key, status,
        lambda: _file_finish(path, client, scheduled_date, status, detail),
        detail=detail, scheduled_date=scheduled_date.isoformat(), **fields,
    )


def read(client: str, scheduled_date: date, kind: str = KIND_SCHEDULED) -> Optional[dict]:
    try:
        return json.loads(_marker_path(client, scheduled_date, kind).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

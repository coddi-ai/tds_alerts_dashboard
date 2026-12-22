"""How fresh the data of "Seguimiento de alertas" is, source by source (UI v2 spec §2.B.4).

Two halves:

* **Writer** (``record_run``): the runner leaves ``data/alert_followup/run_status/{client}.json`` after every real run, so the
  page can say when each source last refreshed and whether the last run failed. The file is not an event (nothing reads it
  to decide anything) and is not synced to S3: it describes THIS machine's runs, which is the machine that serves the page.
  A source that is failing keeps the time of its last success, so "last successful run" survives a bad run.
* **Reader** (``strip``): one chip per source enabled for the client. A chip is **late** (amber) when the last successful
  run is older than the latest scheduled slot and that slot is more than ``LATE_AFTER_MINUTES`` past; **failed** (red) when
  the last run of the source failed; **unknown** (neutral) when this machine has never recorded a run.

The page only talks to ``strip``; the schedule is the job's own (``alert_followup_job.load_settings``).
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from src.data import alert_followup_config as config
from src.data import alert_followup_store as store

logger = logging.getLogger(__name__)

STATUS_DIR = "run_status"
LATE_AFTER_MINUTES = 30

STATE_OK = "ok"
STATE_LATE = "late"
STATE_FAILED = "failed"
STATE_UNKNOWN = "unknown"

_RUN_OK = ("ok", "guarded")      # the source was read; "guarded" only held a resolution back


# --------------------------------------------------------------------------- writer


def status_path(client: str) -> Path:
    key = store.normalize_client(client)
    return store.client_root(key).parent.parent / STATUS_DIR / f"{key}.json"


def load_status(client: str) -> dict:
    """The recorded status of the client's last run, ``{}`` when there is none or the file is unreadable."""
    try:
        data = json.loads(status_path(client).read_text(encoding="utf-8"))
    except (OSError, ValueError, store.FollowupStoreError):
        return {}
    return data if isinstance(data, dict) else {}


def _short(text: Any, limit: int = 240) -> str:
    return " ".join(str(text or "").split())[:limit]


def build_status(previous: dict, result: dict, finished_at: datetime, mode: str) -> dict:
    """The status document of a run, carrying forward each source's last success from ``previous``."""
    run_status = str(result.get("status") or "")
    sources_in = result.get("sources") or {}
    any_source_failed = any(str((info or {}).get("status")) == "failed" for info in sources_in.values())
    infrastructure_failed = run_status == "failed" and not any_source_failed       # S3 / configuration: nothing was published
    finished = store.iso(finished_at)
    sources_out: Dict[str, dict] = {}
    for source, info in sources_in.items():
        info = info or {}
        kept = ((previous.get("sources") or {}).get(source) or {})
        ok_now = str(info.get("status")) in _RUN_OK and not infrastructure_failed
        sources_out[source] = {
            "status": "failed" if (str(info.get("status")) == "failed" or infrastructure_failed) else "ok",
            "data_as_of": info.get("data_as_of") or kept.get("data_as_of"),
            "ok_at": finished if ok_now else kept.get("ok_at"),
            "error": None if ok_now else _short(info.get("error") or result.get("error") or "the run failed"),
        }
    return {"client": result.get("client"), "finished_at": finished, "mode": mode, "status": run_status,
            "error": _short(result.get("error")) or None, "sources": sources_out}


def record_run(client: str, result: dict, *, finished_at: Optional[datetime] = None, mode: str = "incremental") -> None:
    """Write the status file of a finished run. Never raises: a missing status line must not fail a pipeline run."""
    try:
        if str(result.get("status")) == "locked":       # another run owns the client: it will record itself
            return
        path = status_path(client)
        document = build_status(load_status(client), dict(result, client=store.normalize_client(client)),
                                finished_at or datetime.now(timezone.utc), mode)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(document, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001
        logger.exception("alert follow-up: could not record the run status of %s", client)


# --------------------------------------------------------------------------- the schedule


def latest_slot(now: datetime, settings: Any = None) -> Optional[datetime]:
    """The most recent scheduled run time (aware) at or before ``now``, looking back a week; ``None`` without a schedule."""
    try:
        if settings is None:
            from src.data import alert_followup_job as job

            settings = job.load_settings()
        zone = ZoneInfo(settings.timezone)
    except Exception:  # noqa: BLE001
        return None
    local = now.astimezone(zone)
    best: Optional[datetime] = None
    for back in range(0, 8):
        day = (local - timedelta(days=back)).date()
        if day.weekday() not in settings.days:
            continue
        for slot in settings.times:
            start = datetime.combine(day, slot, tzinfo=zone)
            if start <= local and (best is None or start > best):
                best = start
        if best is not None:
            break
    return best


# --------------------------------------------------------------------------- reader


@dataclass(frozen=True)
class Chip:
    source: str
    state: str                          # ok | late | failed | unknown
    when: Optional[datetime] = None     # the last successful run (aware, UTC)
    week: str = ""                      # the data week, Histórico de flota
    detail: str = ""                    # tooltip: what is wrong (the error summary only when the viewer may see it)


@dataclass(frozen=True)
class Strip:
    chips: List[Chip] = field(default_factory=list)
    as_of: Optional[datetime] = None    # the OLDEST last-successful-run among the sources


def _parse(value: Any) -> Optional[datetime]:
    return store.parse_iso(value)


def strip(client: str, *, now: Optional[datetime] = None, fleet_week: str = "", show_errors: bool = False,
          settings: Any = None) -> Strip:
    """One chip per source enabled for the client (``alert_followup.yaml``), in the configured order."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cfg = config.client_config(client)
    sources = cfg.sources if cfg else ()
    status = load_status(client)
    slot = latest_slot(now, settings)
    overdue = slot is not None and now > slot.astimezone(timezone.utc) + timedelta(minutes=LATE_AFTER_MINUTES)
    chips: List[Chip] = []
    whens: List[datetime] = []
    for source in sources:
        info = (status.get("sources") or {}).get(source) or {}
        ok_at = _parse(info.get("ok_at"))
        week = fleet_week if source == "fleet_history" else ""
        if not status:
            chips.append(Chip(source, STATE_UNKNOWN, None, week))
            continue
        if ok_at is not None:
            whens.append(ok_at)
        if info.get("status") == "failed":
            detail = _short(info.get("error")) if show_errors else ""
            chips.append(Chip(source, STATE_FAILED, ok_at, week, detail))
        elif ok_at is None:
            chips.append(Chip(source, STATE_UNKNOWN, None, week))
        elif overdue and ok_at < slot.astimezone(timezone.utc):
            chips.append(Chip(source, STATE_LATE, ok_at, week))
        else:
            chips.append(Chip(source, STATE_OK, ok_at, week))
    return Strip(chips, min(whens) if whens else None)

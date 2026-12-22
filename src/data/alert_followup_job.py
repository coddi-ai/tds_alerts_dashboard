"""The hourly refresh of "Seguimiento de alertas" inside the dashboard: WHEN the pipeline runs and how one run is supervised.

What a run does is ``scripts/build_alert_followup.py --incremental --sync-s3`` (``alert_followup_pipeline`` /
``alert_followup_runner``); this module only decides when it starts, exactly once, and what its outcome means. It rides on
the app's one scheduler (``partition_scheduler.PartitionScheduler``, which polls the clock and calls ``due_jobs`` /
``run_job`` here), the way the fleet status does: one clock, one marker per slot per day shared by the workers, a
subprocess that never blocks a request. Production only (``partition_scheduler.disabled_reason``).

Schedule (America/Santiago; every value is an environment variable)
    ALERT_FOLLOWUP_SCHEDULER_ENABLED  true
    ALERT_FOLLOWUP_TIMES              08:15,09:15,10:15,11:15,12:15,13:15,14:15,15:15,16:15,17:15   (10 runs)
    ALERT_FOLLOWUP_DAYS               mon-fri   (Monday 08:15 picks up the weekend: a run computes the state from the DATA)
    ALERT_FOLLOWUP_TIMEZONE           America/Santiago
    ALERT_FOLLOWUP_CLIENTS            emin,capstone,cda
    ALERT_FOLLOWUP_TIMEOUT_SECONDS    3600
    ALERT_FOLLOWUP_GRACE_MINUTES      15   (a restart inside the grace still runs the slot; a longer outage is a missed run)

One marker per (slot, day) (``partition_scheduler.claim``): two workers or a restart never run a slot twice. A run is ``ok``
only if the script exits 0 AND no client is failed or guarded; a failure is logged as an error and the next hour is the retry.
A slot that finds a partitioner run of ANOTHER process still going is recorded ``deferred`` (not a failure): the next hour
covers it. Inside this process the run waits for the partitioner / fleet-status run to finish (they share ``_RUN_LOCK``).
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from src.data import partition_scheduler as ps
from src.utils import environment as env_config
from src.utils.logger import get_logger

logger = get_logger(__name__)

SCRIPT_PATH = ps.REPOSITORY_ROOT / "scripts" / "build_alert_followup.py"
JOB_PREFIX = "alert_followup_"
STATUS_DEFERRED = "deferred"

DEFAULT_TIMES = "08:15,09:15,10:15,11:15,12:15,13:15,14:15,15:15,16:15,17:15"
DEFAULT_DAYS = "mon-fri"
DEFAULT_CLIENTS = "emin,capstone,cda"
DEFAULT_GRACE_MINUTES = 15
DEFAULT_TIMEOUT_SECONDS = 3600.0

_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class JobSettings:
    enabled: bool
    times: Tuple[day_time, ...]
    days: Tuple[int, ...]           # Monday = 0
    timezone: str
    clients: Tuple[str, ...]
    timeout_seconds: float
    grace_minutes: int


def parse_days(value: str) -> Tuple[int, ...]:
    """``mon-fri``, ``mon,wed,fri`` or ``daily`` -> the weekday numbers (Monday = 0). A bad value raises ``ValueError``."""
    text = (value or "").strip().lower()
    if text in ("daily", "all", "*"):
        return tuple(range(7))
    days = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start, _, end = part.partition("-")
            a, b = _WEEKDAYS.index(start.strip()[:3]), _WEEKDAYS.index(end.strip()[:3])
            days.update(range(a, b + 1) if a <= b else list(range(a, 7)) + list(range(0, b + 1)))
        else:
            days.add(_WEEKDAYS.index(part[:3]))
    if not days:
        raise ValueError(f"no weekday in {value!r}")
    return tuple(sorted(days))


def load_settings() -> JobSettings:
    def number(name: str, default: float) -> float:
        try:
            return max(0.0, float(env_config.get_env(name, str(default))))
        except ValueError:
            return default

    try:
        times = ps.parse_times(env_config.get_env("ALERT_FOLLOWUP_TIMES", DEFAULT_TIMES))
    except ValueError:
        logger.error("alert follow-up: ALERT_FOLLOWUP_TIMES is not a list of HH:MM times; using the default %s", DEFAULT_TIMES)
        times = ps.parse_times(DEFAULT_TIMES)
    try:
        days = parse_days(env_config.get_env("ALERT_FOLLOWUP_DAYS", DEFAULT_DAYS))
    except ValueError:
        logger.error("alert follow-up: ALERT_FOLLOWUP_DAYS is not a list of weekdays; using the default %s", DEFAULT_DAYS)
        days = parse_days(DEFAULT_DAYS)
    clients = tuple(part.strip().lower() for part in env_config.get_env("ALERT_FOLLOWUP_CLIENTS", DEFAULT_CLIENTS).split(",") if part.strip())
    return JobSettings(
        enabled=env_config.env_flag("ALERT_FOLLOWUP_SCHEDULER_ENABLED", True),
        times=times, days=days,
        timezone=env_config.get_env("ALERT_FOLLOWUP_TIMEZONE", ps.DEFAULT_TIMEZONE),
        clients=clients or tuple(DEFAULT_CLIENTS.split(",")),
        timeout_seconds=number("ALERT_FOLLOWUP_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS),
        grace_minutes=int(number("ALERT_FOLLOWUP_GRACE_MINUTES", DEFAULT_GRACE_MINUTES)),
    )


def enabled() -> bool:
    return load_settings().enabled


# --------------------------------------------------------------------------- the schedule


def followup_job(slot: day_time) -> str:
    """The job (and marker name) of a slot: ``alert_followup_0815``."""
    return f"{JOB_PREFIX}{slot.strftime('%H%M')}"


def is_followup_job(job: str) -> bool:
    digits = job[len(JOB_PREFIX):]
    return job.startswith(JOB_PREFIX) and len(digits) == 4 and digits.isdigit()


def slot_of(job: str) -> day_time:
    digits = job[len(JOB_PREFIX):]
    return day_time(int(digits[:2]), int(digits[2:4]))


def due_jobs(now: datetime, settings: Optional[JobSettings] = None) -> List[Tuple[str, date]]:
    """The ``(job, date)`` due right now: from the slot until ``grace_minutes`` later, on the allowed weekdays only (the wall
    clock is built in the zone, so it holds across daylight-saving changes)."""
    settings = settings or load_settings()
    zone = ZoneInfo(settings.timezone)
    local = now.astimezone(zone)
    if local.weekday() not in settings.days:
        return []
    grace = timedelta(minutes=settings.grace_minutes)
    due = []
    for slot in settings.times:
        start = datetime.combine(local.date(), slot, tzinfo=zone)
        if start <= local < start + grace:
            due.append((followup_job(slot), local.date()))
    return due


# --------------------------------------------------------------------------- one run


def result_file(job: str, day: date) -> Path:
    """Where the script leaves the per-client outcome of this run (read into the marker, then deleted)."""
    return ps.get_state_dir() / f"result_{job}_{day.isoformat()}.json"


def build_command(job: str, day: date, settings: Optional[JobSettings] = None) -> List[str]:
    settings = settings or load_settings()
    command = [sys.executable, str(SCRIPT_PATH), "--incremental", "--sync-s3"]
    for client in settings.clients:
        command += ["--client", client]
    return command + ["--result-file", str(result_file(job, day))]


def _read_result(job: str, day: date) -> Optional[dict]:
    """The per-client outcome the script wrote, reduced to what the marker keeps; the file is consumed."""
    path = result_file(job, day)
    try:
        raw = json.loads(path.read_text(encoding="utf-8")).get("clients") or {}
    except (OSError, ValueError):
        return None
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return {name: {"status": info.get("status"), "events": sum((info.get("events") or {}).values()),
                   "open_items": info.get("open_items"), "s3_failed": info.get("s3_failed")}
            for name, info in raw.items() if isinstance(info, dict)}


def partitioner_busy(day: date, now: Optional[datetime] = None, stale_after: float = ps.DEFAULT_TIMEOUT_SECONDS) -> Optional[str]:
    """Why a partitioner run of ANOTHER process is still going (the newest slot of ``day`` whose marker says ``running`` and
    is younger than the run timeout; an older one is a run that died), or ``None``."""
    now = now or datetime.now(timezone.utc)
    settings = ps.load_settings()
    local_time = now.astimezone(ZoneInfo(settings.timezone)).time()
    slot = ps.latest_slot_before(local_time, settings)
    if slot is None:
        return None
    data = ps.read(ps.slot_job(slot), day)
    if not data or data.get("status") != ps.STATUS_RUNNING:
        return None
    try:
        started = datetime.fromisoformat(str(data.get("started_at")))
    except ValueError:
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    if (now - started).total_seconds() > stale_after:
        return None
    return f"the partitioner run of {slot.strftime('%H:%M')} is still running (pid {data.get('pid')})"


def run_job(job: str, day: Optional[date] = None, runner: Optional[Callable[[Sequence[str], float], int]] = None,
            now: Optional[datetime] = None) -> str:
    """Run the scheduled refresh of one slot. Returns ``ok``, ``failed``, ``skipped`` (another worker owns the marker) or
    ``deferred`` (a partitioner run of another process is going: the next hour covers it). Never raises."""
    job_settings = load_settings()
    day = day or ps.now_local(ps.load_settings()).date()
    if not ps.claim(job, day):
        logger.info("alert follow-up: %s already claimed (date=%s)", job, day)
        return "skipped"
    command = build_command(job, day, job_settings)
    with ps._RUN_LOCK:      # never overlaps a partitioner / fleet-status run of this process
        busy = partitioner_busy(day, now)
        if busy:
            ps.finish(job, day, STATUS_DEFERRED, detail=busy)
            logger.info("alert follow-up: %s deferred (date=%s): %s; the next run covers it", job, day, busy)
            return "deferred"
        logger.info("alert follow-up: %s run started (date=%s clients=%s)", job, day, ",".join(job_settings.clients))
        started = datetime.now(timezone.utc)
        try:
            code = (runner or ps._run_subprocess)(command, job_settings.timeout_seconds)
        except Exception as exc:  # noqa: BLE001 - a scheduler thread must survive anything
            logger.exception("alert follow-up: %s run crashed (date=%s)", job, day)
            ps.finish(job, day, ps.STATUS_FAILED, detail=type(exc).__name__)
            return "failed"
    seconds = (datetime.now(timezone.utc) - started).total_seconds()
    clients = _read_result(job, day)
    bad = sorted(name for name, info in (clients or {}).items() if info.get("status") in ("failed", "guarded"))
    if code == 0 and not bad:
        ps.finish(job, day, ps.STATUS_OK, exit_code=0, clients=clients)
        logger.info("alert follow-up: %s run finished OK in %.0fs (date=%s) | %s", job, seconds, day,
                    ", ".join(f"{n}={i.get('status')}/{i.get('events')}ev" for n, i in sorted((clients or {}).items())) or "no per-client result")
        return "ok"
    detail = f"failed or guarded: {', '.join(bad)}" if bad else None
    ps.finish(job, day, ps.STATUS_FAILED, exit_code=code, detail=detail, clients=clients)
    logger.error("alert follow-up: %s run FAILED with exit status %s after %.0fs (date=%s)%s: 1 = a source failed / the resolve guard "
                 "held something back, 2 = S3; nothing retries it, the next hour does", job, code, seconds, day,
                 f" ({detail})" if detail else "")
    return "failed"

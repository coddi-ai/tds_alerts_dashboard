"""
In-app schedule of the alert partitioner (the only scheduler it has).

``scripts/partition_alerts.py`` reconciles every client's weekly Parquet partitions with its
``consolidated_alerts.csv`` and syncs them to S3; it is the only code that does, and it stays a manual tool too
(``--backfill``, ``--validate``, ``--sync-s3``, ``--verify-s3``). THIS module decides *when* the app runs it, the
same way ``src/mailing`` decides when it sends: one daemon thread wakes every ``POLL_SECONDS``, asks which job is
due *right now in the configured time zone* and starts it. Nothing here decides who runs: the persisted marker
(:func:`claim`) does, so several workers (or a restart around the scheduled time) cannot run a job twice.

Jobs (``America/Santiago``; every value is an environment variable, defaults below)
    partition  every day 08:00, 12:00, 16:00 and 20:00   every client with a ``consolidated_alerts.csv``
               ``ALERT_PARTITIONS_TIMES`` (comma separated ``HH:MM``). There is no client list: a new client
               folder is picked up by the script's discovery. Each slot is its own job (``partition_0800`` ...)
               with its own marker, so each slot runs once per day whatever the workers and restarts do.
    fleet      every day 10:30   every client            ``FLEET_STATUS_TIME`` / ``FLEET_STATUS_SCHEDULER_ENABLED``
The upstream alert creation runs at 07:00 (the capstone CSV lands about 07:30, EMIN's about 11:10); the four slots
re-check the partitions against the CSV all day, so an alert that arrives late is picked up by the next slot. An
alert-summary e-mail leaves the slot it depends on at least 30 minutes (``src/mailing/config.py``).

The ``fleet`` job is not a partitioner: it runs ``scripts/build_fleet_status.py``, which builds the golden
file of the General tab (``src/data/fleet_status.py``) 30 minutes after the 10:00 source update. It rides
on this scheduler because it needs the same things (one clock, one marker per day shared by the workers,
a subprocess that never blocks a request) and a second scheduler would be a second place to get wrong.
Its run is a marker like the others (``partitions_fleet_status_<date>.json``), but nothing reads it: a
failed run just leaves the previous file in place. :func:`catch_up_fleet_status` also runs the script when the app
starts, once the S3 mirror is done, for the clients that have no file: the mirror removes every local file S3 does
not have, so a fresh container - or any run that mirrors S3 - has none until the next 10:30.

Why a subprocess. The job runs ``python scripts/partition_alerts.py`` in its own process: the
existing logic is reused untouched, its exit status (0 ok, 1 build/validation/incomplete, 2 S3 error) is
the run's outcome, and the CSV rebuild (hundreds of MB of telemetry) neither holds the GIL of, nor
adds to the memory of, the process that serves the dashboard. The web request threads are never
blocked.

Run status. The marker of a run records ``running`` -> ``ok`` / ``failed`` (with the exit code) and, for each
client, how it ended (``complete`` / ``repaired`` / ``incomplete``, and whether S3 matched), read from the file the
script writes (``--result-file``). The e-mail reads it through :func:`partition_run_problem` and is NOT sent unless
the newest run scheduled at or before its send time finished ``ok`` AND its client was complete in it. Nothing
retries: a failed run is logged as an error and waits for the next slot (or a manual script run).

Runs only in production (``DEPLOY_STATUS``); ``ALERT_PARTITIONS_SCHEDULER_ENABLED=false`` also turns
it off there.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo

from src.utils import environment as env_config
from src.utils.logger import get_logger

logger = get_logger(__name__)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPOSITORY_ROOT / "scripts" / "partition_alerts.py"
FLEET_SCRIPT_PATH = REPOSITORY_ROOT / "scripts" / "build_fleet_status.py"

JOB_PARTITION_PREFIX = "partition_"  # + HHMM of the slot: partition_0800, partition_1200, ...
JOB_FLEET = "fleet_status"
JOB_FLEET_STARTUP = "fleet_status_startup"
FLEET_JOBS = (JOB_FLEET, JOB_FLEET_STARTUP)

STATUS_RUNNING = "running"
STATUS_OK = "ok"
STATUS_FAILED = "failed"

DEFAULT_TIMEZONE = "America/Santiago"
DEFAULT_TIMES = "08:00,12:00,16:00,20:00"
# The sources of the General tab are updated at 10:00; the fleet status is built half an hour later.
DEFAULT_FLEET_TIME = "10:30"
DEFAULT_GRACE_MINUTES = 15
DEFAULT_TIMEOUT_SECONDS = 3600.0
POLL_SECONDS = 30.0

def parse_time(value: str) -> day_time:
    parts = value.strip().split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"time must be HH:MM, got {value!r}")
    return day_time(int(parts[0]), int(parts[1]), int(parts[2]) if len(parts) == 3 else 0)


def parse_times(value: str) -> Tuple[day_time, ...]:
    """``"08:00, 12:00"`` -> the sorted, distinct times. An empty list or a bad entry is an error."""
    times = sorted({parse_time(part) for part in (value or "").split(",") if part.strip()})
    if not times:
        raise ValueError(f"at least one HH:MM time is needed, got {value!r}")
    return tuple(times)


def slot_job(at: day_time) -> str:
    """The job (and marker name) of the slot at ``at``: ``partition_0800``."""
    return f"{JOB_PARTITION_PREFIX}{at.strftime('%H%M')}"


def is_partition_job(job: str) -> bool:
    return job.startswith(JOB_PARTITION_PREFIX)


@dataclass(frozen=True)
class Settings:
    timezone: str
    times: Tuple[day_time, ...]
    grace_minutes: int
    timeout_seconds: float
    refresh_source: bool = True
    fleet_time: day_time = day_time(10, 30)
    fleet_enabled: bool = True


def load_settings() -> Settings:
    def number(name: str, default: float) -> float:
        try:
            return max(0.0, float(env_config.get_env(name, str(default))))
        except ValueError:
            return default

    try:
        times = parse_times(env_config.get_env("ALERT_PARTITIONS_TIMES", DEFAULT_TIMES))
    except ValueError:
        # A typo must not stop the partitioner for good (a tick that raises never runs anything).
        logger.error("partitioner: ALERT_PARTITIONS_TIMES is not a list of HH:MM times; using the default %s", DEFAULT_TIMES)
        times = parse_times(DEFAULT_TIMES)
    return Settings(
        timezone=env_config.get_env("ALERT_PARTITIONS_TIMEZONE", DEFAULT_TIMEZONE),
        times=times,
        grace_minutes=int(number("ALERT_PARTITIONS_GRACE_MINUTES", DEFAULT_GRACE_MINUTES)),
        timeout_seconds=number("ALERT_PARTITIONS_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS),
        refresh_source=env_config.env_flag("ALERT_PARTITIONS_REFRESH_SOURCE", True),
        fleet_time=parse_time(env_config.get_env("FLEET_STATUS_TIME", DEFAULT_FLEET_TIME)),
        fleet_enabled=env_config.env_flag("FLEET_STATUS_SCHEDULER_ENABLED", True),
    )


def disabled_reason() -> Optional[str]:
    """Why the schedule does not run on this machine, or None when it does (same rule as the mailer)."""
    if not env_config.is_production():
        return "the environment is not production"
    if not env_config.env_flag("ALERT_PARTITIONS_SCHEDULER_ENABLED", True):
        return "ALERT_PARTITIONS_SCHEDULER_ENABLED=false"
    return None


def get_state_dir() -> Path:
    """Where the run markers live. Must survive restarts and be shared by the workers (``logs/`` is a
    mounted volume)."""
    configured = env_config.get_env("ALERT_PARTITIONS_STATE_DIR")
    return Path(configured) if configured else REPOSITORY_ROOT / "logs" / "partitions"


def now_local(settings: Optional[Settings] = None) -> datetime:
    return datetime.now(ZoneInfo((settings or load_settings()).timezone))


# ---------------------------------------------------------------------------
# Run markers: exactly-once per (job, date) and the run status the e-mail reads
# ---------------------------------------------------------------------------

def _marker_path(job: str, day: date) -> Path:
    return get_state_dir() / f"partitions_{job}_{day.isoformat()}.json"


def claim(job: str, day: date) -> bool:
    """Atomically take ownership of a run (``O_CREAT | O_EXCL``). True for exactly one caller.

    The claim is made BEFORE running: if the process dies mid-run nothing re-runs it (the marker
    stays ``running`` and the e-mail refuses to send until a run finishes ``ok``).
    """
    path = _marker_path(job, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"job": job, "date": day.isoformat(), "status": STATUS_RUNNING, "pid": os.getpid(),
                   "started_at": datetime.now(timezone.utc).isoformat()}, handle)
    return True


def finish(job: str, day: date, status: str, exit_code: Optional[int] = None, detail: Optional[str] = None,
           clients: Optional[dict] = None) -> None:
    """Record the outcome of the run. Written atomically; best effort (the claim holds)."""
    path = _marker_path(job, day)
    data = read(job, day) or {"job": job, "date": day.isoformat()}
    data.update(status=status, finished_at=datetime.now(timezone.utc).isoformat())
    if exit_code is not None:
        data["exit_code"] = exit_code
    if detail:
        data["detail"] = detail
    if clients is not None:
        data["clients"] = clients
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        logger.warning("partitioner: could not write the run status %s", path.name)


def read(job: str, day: date) -> Optional[dict]:
    try:
        return json.loads(_marker_path(job, day).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


COMPLETE_STATUSES = ("complete", "repaired")


def client_complete(info: Optional[dict]) -> bool:
    """A client's record in a run: its alerts match the CSV (as found or after the repair) AND S3 holds them."""
    return bool(info) and info.get("status") in COMPLETE_STATUSES and info.get("s3") == "ok"


def latest_slot_before(send_time: day_time, settings: Optional[Settings] = None) -> Optional[day_time]:
    """The newest partitioner slot scheduled at or before ``send_time`` (same wall clock), or None."""
    settings = settings or load_settings()
    earlier = [at for at in settings.times if at <= send_time]
    return max(earlier) if earlier else None


GATE_MARKER, GATE_RECORD = "marker", "record"


def gate_source() -> str:
    """Where the gate reads the run status: ``marker`` (default: ``logs/partitions``) or ``record`` (the run record in
    the state store, Spec 2 change 3). ``MAILING_GATE_SOURCE``; ``marker`` is the rollback."""
    value = (env_config.get_env("MAILING_GATE_SOURCE", GATE_MARKER) or GATE_MARKER).lower()
    return GATE_RECORD if value == GATE_RECORD else GATE_MARKER


@dataclass
class GateDecision:
    """One gate decision, logged as plan §8.5 and stored in the slot's record."""

    service: str
    client: str
    check_at: str
    result: str = "gated"                 # pass | gated
    reason: Optional[str] = None
    slot_used: Optional[str] = None
    run_id: Optional[str] = None
    run_status: Optional[str] = None
    client_status: Optional[str] = None
    s3: Optional[str] = None
    fingerprint: str = "n/a"              # match | mismatch | n/a
    source: str = GATE_MARKER

    def as_dict(self) -> dict:
        return {key: value for key, value in self.__dict__.items()}

    def log_line(self) -> str:
        return (f"mail gate | service={self.service} client={self.client} check_at={self.check_at} "
                f"slot_used={self.slot_used or '-'} run_id={self.run_id or '-'} run_status={self.run_status or '-'} "
                f"client_status={self.client_status or '-'} s3={self.s3 or '-'} fingerprint={self.fingerprint} "
                f"source={self.source} | result={self.result}" + (f" reason={self.reason}" if self.reason else ""))


_LAST_DECISIONS: dict = {}
_LAST_LOCK = threading.Lock()


def last_decision(service: str, client: str, send_date: date) -> Optional[GateDecision]:
    """The newest decision taken for ``(service, client, date)`` in this process (to store it in the slot's record)."""
    with _LAST_LOCK:
        return _LAST_DECISIONS.get((service, client, send_date))


def _decide_from_run(decision: GateDecision, client: str, label: str, status: Optional[str], clients: dict,
                     exit_code, finished: bool, crashed: bool) -> GateDecision:
    """The per-client rule (Spec 1, change 2), shared by the marker and the run record."""
    if not finished:
        decision.reason = f"the {label} has not finished (status {status!r}): still running or interrupted (client {client})"
        return decision
    if not clients:
        if crashed:
            decision.reason = f"the {label} failed (exit status {exit_code}) with no per-client result (client {client})"
        else:
            decision.reason = f"the {label} has no result recorded for any client (client {client})"
        return decision
    info = clients.get(client)
    decision.client_status = (info or {}).get("status", "no result recorded")
    decision.s3 = (info or {}).get("s3", "unknown")
    if not client_complete(info):
        decision.reason = (f"{client} was not complete in the {label} (alerts: {decision.client_status}, S3: {decision.s3}): "
                           "the partitions may be missing alerts")
        return decision
    failed = crashed or (exit_code not in (None, 0))
    if failed or status == STATUS_FAILED:
        others = sorted(name for name, other in clients.items() if name != client and not client_complete(other))
        if not others:
            decision.reason = (f"the {label} failed (exit status {exit_code}) although every client is complete in it: "
                               f"the cause is not a client's partitions, so no e-mail goes (client {client})")
            return decision
        logger.info("partitioner gate: the %s failed (exit status %s) because %s not complete; %s is complete in it, "
                    "its e-mail may go", label, exit_code, ", ".join(others), client)
    decision.result = "pass"
    return decision


def _gate_from_marker(decision: GateDecision, client: str, send_date: date, send_time: day_time) -> GateDecision:
    slot = latest_slot_before(send_time)
    if slot is None:
        decision.reason = f"no partitioner run is scheduled at or before {send_time.strftime('%H:%M')} (client {client})"
        return decision
    job = slot_job(slot)
    decision.slot_used = slot.strftime("%H:%M")
    label = f"partitioner run of {send_date.isoformat()} {slot.strftime('%H:%M')}"
    data = read(job, send_date)
    if not data:
        decision.reason = f"the {label} was not found: it did not run (client {client})"
        return decision
    status = data.get("status")
    decision.run_status = status
    decision.run_id = f"{send_date.isoformat()}_{job}"
    finished = status in (STATUS_OK, STATUS_FAILED)
    clients = data.get("clients") or {}
    exit_code = data.get("exit_code")
    crashed = status == STATUS_FAILED and not clients
    if status == STATUS_FAILED and exit_code is None and clients:
        exit_code = 1
    return _decide_from_run(decision, client, label, status, clients, exit_code if status == STATUS_FAILED else 0,
                            finished, crashed)


def _gate_from_record(decision: GateDecision, client: str, send_date: date, send_time: day_time,
                      check_moment: datetime, verify_fingerprint: bool) -> GateDecision:
    from src.data import partition_run_record as run_record

    try:
        records = run_record.records_of_day(send_date)
    except Exception as exc:  # noqa: BLE001 - an unreadable store gates (fail closed)
        decision.reason = f"the partitioner run records could not be read ({type(exc).__name__}) (client {client})"
        return decision
    slots_in_force = None
    for item in records:
        if item.get("scheduled_slots"):
            slots_in_force = item["scheduled_slots"]
    try:
        slots = sorted({parse_time(value) for value in slots_in_force}) if slots_in_force else list(load_settings().times)
    except ValueError:
        slots = list(load_settings().times)
    earlier = [at for at in slots if at <= send_time]
    if not earlier:
        decision.reason = f"no partitioner run is scheduled at or before {send_time.strftime('%H:%M')} (client {client})"
        return decision
    slot = max(earlier)
    job = slot_job(slot)
    decision.slot_used = slot.strftime("%H:%M")
    label = f"partitioner run of {send_date.isoformat()} {slot.strftime('%H:%M')}"
    record = next((item for item in records if item.get("slot") == job), None)
    if record is None:
        decision.reason = f"the {label} was not found: it did not run (client {client})"
        return decision
    decision.run_id = record.get("run_id")
    decision.run_status = record.get("status")
    status = record.get("status")
    finished = status in (run_record.STATUS_FINISHED, run_record.STATUS_CRASHED)
    if finished and record.get("finished_at"):
        try:
            if datetime.fromisoformat(record["finished_at"]) > check_moment.astimezone(timezone.utc):
                finished = False  # it finished after the check instant: at the check it had not
        except ValueError:
            pass
    crashed = status == run_record.STATUS_CRASHED
    decision = _decide_from_run(decision, client, label, status, record.get("clients") or {}, record.get("exit_code"),
                                finished, crashed)
    if decision.result != "pass" or not verify_fingerprint:
        return decision
    expected = ((record.get("clients") or {}).get(client) or {}).get("index_fingerprint")
    if not expected:
        return decision
    from src.data import partition_pull

    matches = partition_pull.ensure_partitions_match(client, record, expected)
    decision.fingerprint = "match" if matches else "mismatch"
    if not matches:
        decision.result = "gated"
        decision.reason = f"local partitions do not match run {decision.run_id} (client {client})"
    return decision


def gate_decision(client: str, send_date: date, send_time: day_time, service: str = "mail",
                  verify_fingerprint: bool = True) -> GateDecision:
    """Decide whether the mail of ``client`` checked at ``send_time`` on ``send_date`` may read the partitions.

    The newest partitioner run scheduled at or before the check that day decides, judged PER CLIENT (Spec 1,
    change 2): running/unfinished or no per-client result blocks every client; otherwise the client's own record
    decides, and a ``failed`` run lets a complete client through only when other clients explain the failure. With
    ``MAILING_GATE_SOURCE=record`` the slot comes from the run records of that day (``scheduled_slots``), the run must
    have finished before the check, and the local partitions must match the run's ``index_fingerprint`` (after a
    targeted pull from S3 when they do not). Every decision is logged (plan §8.5) and kept for the slot's record."""
    zone = ZoneInfo(load_settings().timezone)
    check_moment = datetime.combine(send_date, send_time, tzinfo=zone)
    decision = GateDecision(service=service, client=client, check_at=check_moment.isoformat(), source=gate_source())
    if decision.source == GATE_RECORD:
        decision = _gate_from_record(decision, client, send_date, send_time, check_moment, verify_fingerprint)
    else:
        decision = _gate_from_marker(decision, client, send_date, send_time)
    (logger.info if decision.result == "pass" else logger.error)("%s", decision.log_line())
    with _LAST_LOCK:
        _LAST_DECISIONS[(service, client, send_date)] = decision
        if len(_LAST_DECISIONS) > 500:
            for key in list(_LAST_DECISIONS)[:250]:
                _LAST_DECISIONS.pop(key, None)
    return decision


def partition_run_problem(client: str, send_date: date, send_time: day_time, service: str = "mail") -> Optional[str]:
    """Why the e-mail of ``client`` due on ``send_date`` at ``send_time`` must NOT be built from the partitions, or None.
    See :func:`gate_decision`. The reason always names the run (date and slot) and the client."""
    decision = gate_decision(client, send_date, send_time, service)
    return None if decision.result == "pass" else decision.reason


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

_RUN_LOCK = threading.Lock()  # one partitioner at a time in this process (slots, fleet status and start-up never overlap)

Runner = Callable[[Sequence[str], float], int]


def result_file(job: str, day: date) -> Path:
    """Where the script leaves the per-client outcome of this run (merged into the marker, then deleted)."""
    return get_state_dir() / f"result_{job}_{day.isoformat()}.json"


def build_command(job: str, settings: Optional[Settings] = None, day: Optional[date] = None) -> List[str]:
    """A partition slot runs every client (the script discovers them): the normal (non ``--backfill``) run, which
    reconciles with the CSV and syncs to S3, after updating the local CSV from S3 and leaving the per-client result."""
    settings = settings or load_settings()
    if job in FLEET_JOBS:
        # Every client. The start-up catch-up only builds the ones that have no file yet and keeps them local; the
        # daily job also publishes to S3, so the next start of every instance receives the file instead of losing it.
        return [sys.executable, str(FLEET_SCRIPT_PATH)] + (["--only-missing"] if job == JOB_FLEET_STARTUP else ["--sync-s3"])
    command = [sys.executable, str(SCRIPT_PATH)]
    if settings.refresh_source:
        command.append("--refresh-source")
    if day is not None:
        command += ["--result-file", str(result_file(job, day))]
    return command


def _run_subprocess(command: Sequence[str], timeout_seconds: float) -> int:
    """Run the script, stream its log lines into the app log, return its exit status."""
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    label = "fleet status" if str(FLEET_SCRIPT_PATH) in command else "partitioner"
    if any(Path(str(part)).name == "build_alert_followup.py" for part in command):
        label = "alert follow-up"
    process = subprocess.Popen(
        list(command), cwd=str(REPOSITORY_ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    timer = threading.Timer(timeout_seconds, process.kill) if timeout_seconds > 0 else None
    if timer:
        timer.start()
    try:
        for line in process.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            if line:
                (logger.error if " ERROR " in line or "Traceback" in line else logger.info)("%s | %s", label, line)
        return process.wait()
    finally:
        if timer:
            timer.cancel()
        if process.poll() is None:
            process.kill()


def _read_result(job: str, day: date) -> Optional[dict]:
    """The per-client outcome the script wrote, reduced to what the e-mail needs; the file is consumed."""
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
    keep = ("status", "s3", "source_rows", "partition_rows", "index_rows", "missing", "extra", "different", "repaired",
            "source", "index_fingerprint", "weeks_written")
    return {name: {key: info[key] for key in keep if key in info} for name, info in raw.items() if isinstance(info, dict)}


def run_job(job: str, day: Optional[date] = None, runner: Optional[Runner] = None) -> str:
    """Run one scheduled job (a partitioner slot or the fleet status). Returns ``ok``, ``failed`` or ``skipped``.

    ``skipped``: another worker (or an earlier run) already owns the marker of ``(job, day)``.
    A failure is logged as an error and recorded in the marker; nothing retries it. A partitioner run is ``ok``
    only if the script exited 0 AND no client it reports is incomplete or missing from S3.
    """
    settings = load_settings()
    day = day or now_local(settings).date()
    if not claim(job, day):
        logger.info("partitioner: %s run already claimed (date=%s)", job, day)
        return "skipped"

    command = build_command(job, settings, day)
    from src.data import partition_run_record  # the run record in the state store (Spec 2, change 3; off by default)

    record = partition_run_record.start(day, job, settings.times) if is_partition_job(job) else None
    with _RUN_LOCK:
        logger.info("partitioner: %s run started (date=%s clients=all)", job, day)
        started = datetime.now(timezone.utc)
        try:
            code = (runner or _run_subprocess)(command, settings.timeout_seconds)
        except Exception as exc:  # noqa: BLE001 - a scheduler thread must survive anything
            logger.exception("partitioner: %s run crashed (date=%s)", job, day)
            finish(job, day, STATUS_FAILED, detail=type(exc).__name__)
            partition_run_record.finish(record, partition_run_record.STATUS_CRASHED, None, None)
            return "failed"
    seconds = (datetime.now(timezone.utc) - started).total_seconds()
    clients = None if job in FLEET_JOBS else _read_result(job, day)
    partition_run_record.finish(record, partition_run_record.STATUS_FINISHED if clients else partition_run_record.STATUS_CRASHED,
                                code, clients)
    not_complete = sorted(name for name, info in (clients or {}).items() if not client_complete(info))
    if code == 0 and not not_complete:
        finish(job, day, STATUS_OK, exit_code=0, clients=clients)
        logger.info("partitioner: %s run finished OK in %.0fs (date=%s) | %s", job, seconds, day,
                    ", ".join(f"{n}={i.get('status')}" for n, i in sorted((clients or {}).items())) or "no per-client result")
        return "ok"
    if code == 0:  # the script said 0 but its own result disagrees: believe the result
        finish(job, day, STATUS_FAILED, exit_code=code, detail=f"not complete: {', '.join(not_complete)}", clients=clients)
        logger.error("partitioner: %s run FAILED after %.0fs (date=%s): exit status 0 but %s not complete; the e-mail that "
                     "depends on it will not be sent", job, seconds, day, not_complete)
        return "failed"
    finish(job, day, STATUS_FAILED, exit_code=code, clients=clients)
    if job in FLEET_JOBS:
        logger.error(
            "fleet status: %s run FAILED with exit status %s after %.0fs (date=%s): the General tab keeps showing "
            "the file of the last successful run", job, code, seconds, day,
        )
    else:
        logger.error(
            "partitioner: %s run FAILED with exit status %s after %.0fs (date=%s): 1 = build/validation/incomplete, "
            "2 = S3 sync or verification error; the e-mail that depends on it will not be sent", job, code, seconds, day,
        )
    return "failed"


# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------

def due_job_dates(now: datetime, settings: Optional[Settings] = None) -> List[Tuple[str, date]]:
    """The ``(job, date)`` due right now: from the scheduled moment until ``grace_minutes`` later
    (absorbs scheduler jitter and a quick restart; a longer outage is a missed run, not a catch-up).
    The wall-clock time is built in the zone, so it holds across daylight-saving changes."""
    settings = settings or load_settings()
    zone = ZoneInfo(settings.timezone)
    local = now.astimezone(zone)
    day = local.date()
    grace = timedelta(minutes=settings.grace_minutes)
    due: List[Tuple[str, date]] = []
    candidates = [(slot_job(at), True, at) for at in settings.times]
    candidates.append((JOB_FLEET, settings.fleet_enabled, settings.fleet_time))
    for job, on_day, at in candidates:
        if not on_day:
            continue
        start = datetime.combine(day, at, tzinfo=zone)
        if start <= local < start + grace:
            due.append((job, day))
    return due


class PartitionScheduler:
    def __init__(
        self,
        poll_seconds: float = POLL_SECONDS,
        runner: Optional[Callable[[str, date], str]] = None,
        clock: Optional[Callable[[], datetime]] = None,
        followup: bool = False,
        followup_runner: Optional[Callable[[str, date], str]] = None,
    ):
        """``followup`` also schedules the hourly alert follow-up refresh (``alert_followup_job``: 08:15 - 17:15 on working
        days): opt-in, so a scheduler built for the partition jobs alone (tests, tools) behaves exactly as before."""
        self.poll_seconds = poll_seconds
        self._followup = followup
        self._followup_runner = followup_runner
        self._runner = runner or (lambda job, day: run_job(job, day))
        self._clock = clock or now_local
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._handled: Set[Tuple[str, date]] = set()
        self._workers: list = []

    def tick(self, now: Optional[datetime] = None) -> list:
        """Start every job due at ``now`` in its own thread. Returns the ``(job, date)`` started."""
        now = now or self._clock()
        started = []
        due = list(due_job_dates(now))
        if self._followup:
            due += self._followup_due(now)
        for job, day in due:
            if (job, day) in self._handled:
                continue
            self._handled.add((job, day))
            worker = threading.Thread(target=self._run_one, args=(job, day), name=f"partitioner-{job}", daemon=True)
            self._workers.append(worker)
            worker.start()
            started.append((job, day))
        self._workers = [w for w in self._workers if w.is_alive()]
        self._handled = {(j, d) for (j, d) in self._handled if (now.date() - d).days <= 2}
        return started

    @staticmethod
    def _followup_due(now: datetime) -> list:
        try:
            from src.data import alert_followup_job as followup_job

            return followup_job.due_jobs(now) if followup_job.enabled() else []
        except Exception:  # noqa: BLE001 - a follow-up problem must never stop the partition jobs
            logger.exception("partitioner: the alert follow-up schedule could not be evaluated")
            return []

    def _run_one(self, job: str, day: date) -> None:
        try:
            from src.data import alert_followup_job as followup_job

            if followup_job.is_followup_job(job):
                (self._followup_runner or followup_job.run_job)(job, day)
                return
            self._runner(job, day)
        except Exception:  # noqa: BLE001
            logger.exception("partitioner: scheduled run crashed (job=%s date=%s)", job, day)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the loop must keep going
                logger.exception("partitioner: scheduler tick failed")
            self._stop.wait(self.poll_seconds)

    def start(self) -> "PartitionScheduler":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="partitioner-scheduler", daemon=True)
        self._thread.start()
        settings = load_settings()
        logger.info(
            "partitioner scheduler started (tz=%s, every client at %s; fleet status: %s)",
            settings.timezone, ", ".join(at.strftime("%H:%M") for at in settings.times),
            settings.fleet_time.strftime("%H:%M") if settings.fleet_enabled else "off",
        )
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)


_SCHEDULER: Optional[PartitionScheduler] = None
_LOCK = threading.Lock()


def start_partition_scheduler() -> Optional[PartitionScheduler]:
    """Start the schedule in this process if enabled. Idempotent; None when disabled."""
    global _SCHEDULER
    with _LOCK:
        if _SCHEDULER is not None:
            return _SCHEDULER
        reason = disabled_reason()
        if reason is not None:
            logger.info("partitioner scheduler not started: %s", reason)
            return None
        _SCHEDULER = PartitionScheduler(followup=True).start()
        return _SCHEDULER


def catch_up_fleet_status(
    runner: Optional[Runner] = None,
    clients: Optional[Sequence[str]] = None,
) -> Optional[threading.Thread]:
    """After the S3 mirror, build the General tab's file for the clients that have none (see the module docstring).

    Call it once the data folder has been mirrored (`dashboard/app.py` does, right after the sync): the mirror deletes
    every local file S3 does not have, the golden files included, and the build reads that same folder. Runs in its own
    thread, so the app does not wait for it, and in every environment - a development run that mirrors S3 loses the files
    exactly as a deployment does. Unlike the scheduled jobs it takes no once-a-day marker: it is a repair of "the file is
    not there", every start that finds it missing needs it, and the script itself only builds what is missing, so two
    workers doing it at once just write the same file. Returns the thread, or None when the switch is off or nothing is
    missing. A run that fails is logged; the scheduled job tries again at its time, and the tab says the data is not
    available in the meantime - it never rebuilds it itself."""
    settings = load_settings()
    if not settings.fleet_enabled:
        return None
    try:
        from config.settings import get_settings
        from src.data import fleet_status

        names = list(clients) if clients is not None else [c.lower() for c in get_settings().clients]
        missing = fleet_status.missing_clients(names)
    except Exception:  # noqa: BLE001 - the app must start whatever this finds
        logger.exception("fleet status: could not check which clients have no file")
        return None
    if not missing:
        return None
    logger.info("fleet status: no file yet for %s: building them now", missing)
    command = build_command(JOB_FLEET_STARTUP, settings)
    run = runner or _run_subprocess

    def work() -> None:
        started = datetime.now(timezone.utc)
        try:
            with _RUN_LOCK:
                code = run(command, settings.timeout_seconds)
        except Exception:  # noqa: BLE001 - a background thread must survive anything
            logger.exception("fleet status: the start-up run crashed")
            return
        seconds = (datetime.now(timezone.utc) - started).total_seconds()
        if code == 0:
            logger.info("fleet status: start-up run finished OK in %.0fs", seconds)
        else:
            logger.error(
                "fleet status: start-up run FAILED with exit status %s after %.0fs: the General tab says its data is not "
                "available until the next run", code, seconds,
            )

    worker = threading.Thread(target=work, name="fleet-status-catch-up", daemon=True)
    worker.start()
    return worker


def stop_partition_scheduler() -> None:
    global _SCHEDULER
    with _LOCK:
        if _SCHEDULER is not None:
            _SCHEDULER.stop()
        _SCHEDULER = None

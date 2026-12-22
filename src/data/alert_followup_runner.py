"""Runs the follow-up data pipeline for one or more clients: the historical run and the hourly refresh share this code.

Spec: ``documentation/Seguimiento de alertas - spec/.../spec_seguimiento_alertas_data_pipeline.md`` (§2.2, §2.5 - §2.9).

For ONE client, in this order (``run_client``):

  1. lock        (with ``sync_s3``) the cross-machine run lock; a client held by another run is skipped (``locked``)
  2. pull        (with ``sync_s3``) download the events S3 has and the disk lacks, ADDITIVELY (nothing local is deleted)
  3. outbox      (with ``sync_s3``) upload the local events S3 lacks (a failed put, an earlier run without ``--sync-s3``)
  4. read        every configured source ONCE (``alert_followup_sources``)
  5. preflight   a backfill stops when a source is missing or older than its limit (``--allow-stale`` lifts it)
  6. replay      ``alert_followup_pipeline.run_as_of`` once per step (the hourly run is one step at "now"; a backfill one
                 per local day, oldest first), writing each event S3 first, and folding what was written back into the
                 state, so day k sees what day k-1 wrote
  7. verify      (with ``sync_s3`` / ``verify_s3``) every local event file must be in S3 with the same size / ETag
  8. unlock

Without ``sync_s3`` NOTHING is written to S3: the run is local only and says so (a development machine cannot overwrite
the shared bucket by accident). The runner never raises: a problem of a client is its ``status`` and the exit status.

Exit status: 0 ok, 1 a source failed / the resolve guard held something back / the preflight stopped a backfill,
2 any S3 problem (a put that failed, an object that could not be pulled, a file missing in S3 after the run).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from src.data import alert_followup_config as config
from src.data import alert_followup_freshness as freshness
from src.data import alert_followup_model as model
from src.data import alert_followup_pipeline as pipeline
from src.data import alert_followup_s3 as s3mod
from src.data import alert_followup_sources as sources_mod
from src.data import alert_followup_store as store

logger = logging.getLogger(__name__)

MODE_INCREMENTAL = "incremental"
MODE_BACKFILL = "backfill"
MODE_PREFLIGHT = "preflight"

STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_GUARDED = "guarded"
STATUS_LOCKED = "locked"

DEFAULT_BACKFILL_DAYS = 14
_RANK = {pipeline.NOT_AVAILABLE: 0, pipeline.OK: 1, pipeline.GUARDED: 2, pipeline.FAILED: 3}


@dataclass
class RunOptions:
    clients: Optional[Sequence[str]] = None      # default: every client of config/alert_followup.yaml
    mode: str = MODE_INCREMENTAL
    days: int = DEFAULT_BACKFILL_DAYS
    end_date: Optional[date] = None
    sync_s3: bool = False
    verify_s3: bool = False
    dry_run: bool = False
    force_resolve: bool = False
    allow_stale: bool = False
    # injectable for tests
    now: Optional[datetime] = None
    s3_client: Any = None
    retry_delays: Sequence[float] = s3mod.PUT_RETRY_DELAYS
    sleep: Callable[[float], None] = time.sleep


@dataclass
class RunReport:
    result: dict
    exit_code: int


# --------------------------------------------------------------------------- steps


def floor_minute(moment: datetime) -> datetime:
    """The instant of an incremental run: now, to the minute (a repeat of the same minute replays the very same step)."""
    return moment.astimezone(timezone.utc).replace(second=0, microsecond=0)


def plan_steps(mode: str, now: datetime, days: int = DEFAULT_BACKFILL_DAYS, end_date: Optional[date] = None) -> List[Tuple[datetime, str]]:
    """``[(T, step key)]`` oldest first. Incremental: one step at ``now``, keyed by its local minute. Backfill: the last
    ``days`` local days ending at ``end_date`` (default today): each as of the END of its day, except today, which is
    as of ``now``."""
    now = floor_minute(now)
    if mode != MODE_BACKFILL:
        return [(now, now.astimezone(model.LOCAL_TZ).strftime("%Y-%m-%dT%H:%M"))]
    today = now.astimezone(model.LOCAL_TZ).date()
    end = min(end_date or today, today)
    steps: List[Tuple[datetime, str]] = []
    for offset in range(max(days, 1) - 1, -1, -1):
        day = end - timedelta(days=offset)
        moment = now if day == today else model.end_of_local_day(day)
        steps.append((moment, day.isoformat()))
    return steps


# --------------------------------------------------------------------------- preflight


def preflight_report(client: str, cfg: config.ClientConfig, data: Dict[str, Any], as_of: datetime, allow_stale: bool) -> Tuple[dict, List[str]]:
    """Per source: rows / units read, newest data timestamp and its age. ``problems`` lists what stops a backfill: a source
    that is missing or failed, or whose newest data is older than its limit (``preflight_max_age_days``)."""
    settings = config.get_config()
    report: Dict[str, dict] = {}
    problems: List[str] = []
    for source in cfg.sources:
        facts = sources_mod.describe(source, data[source], as_of)
        limit = settings.max_age_days(source)
        facts["limit_days"] = limit
        problem = ""
        if facts["status"] != pipeline.OK:
            problem = f"{client}/{source}: {facts['status']}" + (f" ({facts['error']})" if facts.get("error") else "")
        elif facts.get("age_days") is None:
            problem = f"{client}/{source}: no data timestamp"
        elif facts["age_days"] > limit and not allow_stale:
            problem = f"{client}/{source}: newest data is {facts['age_days']:g} days old (limit {limit}); use --allow-stale to run anyway"
        facts["problem"] = problem
        report[source] = facts
        if problem:
            problems.append(problem)
    return report, problems


# --------------------------------------------------------------------------- one client


def _s3_down(result: dict, client: str, phase: str, exc: BaseException) -> dict:
    """S3 could not be used (``phase``): the client is failed and the run's exit status is 2."""
    logger.error("alert follow-up: %s: S3 is not usable (%s): %s: %s", client, phase, type(exc).__name__, exc)
    result["s3_failed"] += 1
    result.update(status=STATUS_FAILED, error=f"S3 ({phase}): {type(exc).__name__}"[:300])
    return result


def _new_client_result() -> dict:
    return {"status": STATUS_OK, "sources": {}, "events": pipeline.counts_by_type([]), "open_items": 0, "s3_failed": 0,
            "duplicates": 0, "seconds": 0.0}


def _merge_outcome(into: Dict[str, dict], source: str, outcome: pipeline.SourceOutcome) -> None:
    entry = into.setdefault(source, {"status": pipeline.NOT_AVAILABLE, "data_as_of": None, "candidates": 0})
    if _RANK[outcome.status] >= _RANK[entry["status"]]:
        entry["status"] = outcome.status
    entry["candidates"] = outcome.candidates
    entry["data_as_of"] = outcome.data_as_of or entry.get("data_as_of")
    if outcome.error:
        entry["error"] = outcome.error
    if outcome.held_back:
        entry["held_back"] = entry.get("held_back", 0) + outcome.held_back


def run_client(client: str, opts: RunOptions, *, data: Optional[Dict[str, Any]] = None) -> dict:
    """Run one client. Returns its result dict (``status`` ok / failed / guarded / locked); never raises.
    ``data`` replaces the source reads (tests)."""
    started = time.monotonic()
    result = _new_client_result()
    now = opts.now or datetime.now(timezone.utc)
    lock: Optional[s3mod.Lock] = None
    target: Optional[s3mod.S3Target] = None
    s3: Any = None
    try:
        key = store.normalize_client(client)
        cfg = config.client_config(key)
        if cfg is None:
            result.update(status=STATUS_FAILED, error=f"{key}: not configured in alert_followup.yaml")
            return result
        local_root: Path = store.client_root(key)
        online = (opts.sync_s3 or opts.verify_s3) and not opts.dry_run and opts.mode != MODE_PREFLIGHT
        if online:
            target = s3mod.s3_target()
            s3 = opts.s3_client or s3mod.default_client(target.region)
        writing = opts.sync_s3 and not opts.dry_run and opts.mode != MODE_PREFLIGHT

        if writing:
            try:
                lock = s3mod.acquire_lock(s3, target, key, mode=opts.mode, now=now)
            except s3mod.LockHeld as held:
                logger.warning("alert follow-up: %s is held by another run (%s): skipped", key, held)
                result.update(status=STATUS_LOCKED, error=str(held))
                return result
            except Exception as exc:  # noqa: BLE001 - no credentials, no network, a refused bucket
                return _s3_down(result, key, "lock", exc)
            try:
                pulled = s3mod.pull_missing(s3, target, key, local_root)
                outbox = s3mod.outbox_sweep(s3, target, key, local_root, delays=opts.retry_delays, sleep=opts.sleep)
            except Exception as exc:  # noqa: BLE001
                return _s3_down(result, key, "pull / upload", exc)
            result["pull"] = {"remote": pulled.remote, "downloaded": pulled.downloaded, "failed": len(pulled.failed)}
            result["outbox"] = {"local": outbox.local, "uploaded": outbox.uploaded, "failed": len(outbox.failed)}
            result["s3_failed"] += len(pulled.failed) + len(outbox.failed)

        steps = plan_steps(opts.mode if opts.mode != MODE_PREFLIGHT else MODE_BACKFILL, now, opts.days, opts.end_date)
        earliest, latest = steps[0][0], steps[-1][0]
        if data is None:
            data = sources_mod.read_sources(key, cfg.sources, earliest, latest)

        if opts.mode in (MODE_BACKFILL, MODE_PREFLIGHT):
            report, problems = preflight_report(key, cfg, data, latest, opts.allow_stale)
            result["preflight"] = report
            if problems:
                result.update(status=STATUS_FAILED, error="; ".join(problems))
                for problem in problems:
                    logger.error("alert follow-up: preflight: %s", problem)
                return result
        if opts.mode == MODE_PREFLIGHT:
            return result

        log = store.load_events(key)
        for as_of, step_key in steps:
            state = pipeline.state_as_of(log, as_of)
            step = pipeline.run_as_of(key, as_of, data, state, step_key=step_key, sources=cfg.sources, force_resolve=opts.force_resolve)
            for source, outcome in step.sources.items():
                _merge_outcome(result["sources"], source, outcome)
            written: List[dict] = []
            for event in step.events:
                if opts.dry_run:
                    written.append(event)
                    continue
                saved = store.save_event(event, s3_client=s3, mode="s3" if opts.sync_s3 else "local", retry_delays=opts.retry_delays,
                                         keep_local_on_s3_failure=opts.sync_s3, sleep=opts.sleep)
                if saved.duplicate:
                    result["duplicates"] += 1
                    continue
                if not saved.ok:
                    result["s3_failed"] += 1
                if saved.ok or saved.local:
                    written.append(event)      # on disk (even if S3 failed): the next step and the outbox sweep rely on it
            for event_type, count in pipeline.counts_by_type(written).items():
                result["events"][event_type] = result["events"].get(event_type, 0) + count
            log = pipeline.apply_events(log, written)

        result["open_items"] = sum(1 for item in model.fold(log).values() if item.is_open)
        if opts.dry_run:
            result["dry_run"] = True

        if online and (opts.sync_s3 or opts.verify_s3):
            try:
                result["verify"] = s3mod.verify(s3, target, key, local_root)
            except Exception as exc:  # noqa: BLE001
                _s3_down(result, key, "verify", exc)
            else:
                if result["verify"]["missing_in_s3"]:
                    logger.error("alert follow-up: %s: %d local event file(s) are NOT in S3 after the run", key, result["verify"]["missing_in_s3"])

        statuses = {entry["status"] for entry in result["sources"].values()}
        if pipeline.FAILED in statuses:
            result["status"] = STATUS_FAILED
        elif pipeline.GUARDED in statuses:
            result["status"] = STATUS_GUARDED
        if _s3_problem(result):
            result["status"] = STATUS_FAILED
            result.setdefault("error", f"{result['s3_failed']} failed upload(s), "
                                       f"{(result.get('verify') or {}).get('missing_in_s3', 0)} file(s) missing in S3")
        return result
    except Exception as exc:  # noqa: BLE001 - the scheduler thread and the script must survive anything
        logger.exception("alert follow-up: %s could not be run", client)
        result.update(status=STATUS_FAILED, error=f"{type(exc).__name__}: {exc}"[:300])
        if isinstance(exc, s3mod.FollowupS3Error):      # no bucket configured: an S3 problem, not a build one
            result["s3_failed"] += 1
        return result
    finally:
        if lock is not None:
            lock.release(s3, target)
        result["seconds"] = round(time.monotonic() - started, 1)


# --------------------------------------------------------------------------- every client


def _s3_problem(info: dict) -> bool:
    """A failed put / pull / sweep, or a local event file that S3 does not have after the run."""
    return bool(info.get("s3_failed") or (info.get("verify") or {}).get("missing_in_s3"))


def exit_code_of(result: dict, mode: str) -> int:
    """2 any S3 problem, else 1 any failed / guarded client (a locked one only in a backfill, which must be complete), else 0."""
    clients = result.get("clients", {})
    if any(_s3_problem(info) for info in clients.values()):
        return 2
    for info in clients.values():
        status = info.get("status")
        if status in (STATUS_FAILED, STATUS_GUARDED) or (status == STATUS_LOCKED and mode == MODE_BACKFILL):
            return 1
    return 0


def run(opts: RunOptions, *, data_by_client: Optional[Dict[str, Dict[str, Any]]] = None) -> RunReport:
    """Run the pipeline for every client of the options. A client that fails never skips the others."""
    now = opts.now or datetime.now(timezone.utc)
    opts.now = now
    names = [name.strip().lower() for name in (opts.clients or config.enabled_clients())]
    s3_on = bool(opts.sync_s3) and not opts.dry_run and opts.mode != MODE_PREFLIGHT
    if not s3_on:
        logger.warning("alert follow-up: LOCAL ONLY: nothing is written to S3 (%s)",
                       "dry run" if opts.dry_run else "pass --sync-s3 to publish")
    result: dict = {
        "mode": opts.mode, "as_of": now.astimezone(model.LOCAL_TZ).isoformat(timespec="seconds"),
        "s3": "on" if s3_on else "off", "clients": {},
    }
    for name in names:
        info = run_client(name, opts, data=(data_by_client or {}).get(name))
        result["clients"][name] = info
        if not opts.dry_run and opts.mode != MODE_PREFLIGHT:
            freshness.record_run(name, info, finished_at=datetime.now(timezone.utc), mode=opts.mode)     # the page's freshness strip
        logger.info("alert follow-up: %s %s events=%s sources=%s open_items=%s s3_failed=%s in %.1fs", name, info["status"],
                    info["events"], {src: entry["status"] for src, entry in info["sources"].items()}, info["open_items"],
                    info["s3_failed"], info["seconds"])
        if info["status"] in (STATUS_FAILED, STATUS_GUARDED):
            logger.error("alert follow-up: %s FAILED: %s", name, info.get("error") or "see the source statuses above")
    code = exit_code_of(result, opts.mode)
    result["exit_code"] = code
    return RunReport(result, code)

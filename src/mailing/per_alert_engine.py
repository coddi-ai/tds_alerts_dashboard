"""
Per-alert mail engine with a 24-hour maximum age (mailing Spec 4). **Shadow mode only: it never sends a mail.**

One mail per alert, for alerts at most 24 hours old, measured from the alert's creation time (``first_seen_at`` from the
partitioner's index, or a producer ``created_at`` when the data has one). In this spec the engine runs the whole decision
- gate, activation, eligibility, ledger, re-issue guard - and in place of sending it records "would send" in a ledger of
its own and in the log. The mail content and the switch from the legacy high-severity mail are Spec 5.

The pieces
    :func:`due_checks`   which ``(client, date, slot)`` checks are due now: after the partitioner run of the slot has
                         finished, and in any case at slot + 30 minutes. One claim per ``(client, date, slot)``.
    :func:`run_check`    one check (below). Never raises.
    ``per_alert_criteria``  the ordered criteria (``max_age`` 24 h, ``not_already_mailed``, ``unit_visible_for_mail``,
                         then the client's added ones)
    ``per_alert_ledger``    one entry per ``(source, client, alert_id)``: the "at most once" record
    ``per_alert_context``   the data object of an eligible alert (for Spec 5's template)
    :func:`release_held`  admin operation "release held alerts for {client}"

One check, in order
    1. Claim ``(client, date, slot)`` (``state.claim``): one instance runs it, whatever the workers and machines.
    2. Gate: the newest partitioner run at or before the check must be ok and have found the client complete
       (``partition_scheduler.partition_run_problem``, the rule of the weekly summary). If not, NOTHING is read; the slot
       is remembered as a gate failure and the next passing check evaluates what was held back at its own time.
    3. Read the index's light columns (id, unit, week, creation time). Not the alerts' history: only the rows whose
       creation time is after (previous passed check - 24 h) are looked at, and only those that are candidates are read in
       full, from their weeks.
    4. First activation: every alert present is ``baseline`` (the legacy handled list is imported too); nothing else.
    5. Expire: a candidate past 24 hours (never evaluated, or ``failed``) becomes ``expired`` with the reason
       ("held back: gate failed at {slots}" when a gate failure kept it from an earlier check). It is never mailed.
    6. Re-issue guard: if one partitioner run brought more than *N* new ids, they are recorded ``baseline``, an error is
       logged and nothing is evaluated or sent for the client in this check.
    7. Evaluate the criteria; record ``excluded`` with the failed criterion, or claim, build the context, "send" and
       record the outcome: accepted -> ``sent``, rejected -> ``failed`` (retried while within 24 hours), unknown ->
       ``unknown`` (never retried).
    8. The check's start becomes the watermark of the next one.

Reads V1 only (``data/alerts/golden/<client>``, the partitioner's files) and never through the loaders' Alerts V2
delegation, so the V2 switch changes nothing here. Production only, per-client switch off by default
(``config/per_alert_mail.yaml``). Times are stored in UTC; log lines also give America/Santiago times.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import pandas as pd
import pyarrow.parquet as pq

from src.utils.logger import get_logger

from . import config, config_store, periods, state
from . import per_alert_config as settings_module
from . import per_alert_criteria as criteria
from . import per_alert_ledger as ledger_module
from .per_alert_ledger import Ledger, LedgerError

logger = get_logger(__name__)

KIND_PREFIX = "per_alert_"

STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"
STATUS_GATE = "gate_failed"
STATUS_GUARD = "guard"

OUTCOME_ACCEPTED = "accepted"
OUTCOME_REJECTED = "rejected"
OUTCOME_UNKNOWN = "unknown"

FIRST_SEEN = "first_seen_at"
CREATED_AT = "created_at"
CLAIM_STUCK_AFTER = timedelta(minutes=30)
INDEX_COLUMNS = ("FusionID", "UnitId", "week", FIRST_SEEN, CREATED_AT)


# ---------------------------------------------------------------------------
# Transport (shadow only)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Outcome:
    status: str                 # accepted | rejected | unknown
    reason: str = ""
    delivery: str = "shadow"


Transport = Callable[[dict, List[str]], Outcome]


def render_shadow_mail(context: dict) -> None:
    """Spec 2, change 8.1: render the mail the alert would get and keep it in the context, which the ledger stores with the
    ``sent`` (would-send) entry. Subject and HTML only: no recipient address. A rendering failure is logged and leaves the
    entry without a mail; it never changes the outcome."""
    try:
        from .per_alert_mail import build_mail

        mail = build_mail(context)
        context["shadow_mail"] = {"subject": mail.subject, "html": mail.html, "meta": mail.meta}
    except Exception:  # noqa: BLE001 - the review copy is a convenience, never a reason to fail the check
        logger.exception("per-alert mail: shadow rendering failed (client=%s alert=%s)", context.get("client"),
                         context.get("alert_id"))


def shadow_transport(context: dict, recipients: List[str]) -> Outcome:
    """Shadow mode: render the mail for review, log what would be sent and accept. Never hands anything to the mail
    transport."""
    render_shadow_mail(context)
    logger.info(
        "per-alert mail: WOULD SEND (shadow, nothing sent) | client=%s alert=%s unit=%s system=%s age=%sh created=%s (%s) "
        "recipients=%d", context.get("client"), context.get("alert_id"), context.get("unit"), context.get("system"),
        context.get("age_hours"), context.get("creation_time_local"), context.get("creation_basis"), len(recipients),
    )
    return Outcome(OUTCOME_ACCEPTED, "shadow mode: recorded, not sent")


# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------

def marker_kind(mode: str, slot: day_time) -> str:
    return f"{KIND_PREFIX}{mode}_{slot.strftime('%H%M')}"


def latest_moment(day: date, slot: day_time) -> datetime:
    """slot + 30 minutes (Chile wall clock): the check runs by then even if the partitioner run has not finished."""
    return datetime.combine(day, slot, tzinfo=periods.chile_tz()) + timedelta(minutes=settings_module.CHECK_OFFSET_MINUTES)


def _run_finished_at(day: date, slot: day_time) -> Optional[datetime]:
    from src.data import partition_scheduler

    run = partition_scheduler.read(partition_scheduler.slot_job(slot), day) or {}
    if run.get("status") not in (partition_scheduler.STATUS_OK, partition_scheduler.STATUS_FAILED):
        return None
    try:
        return datetime.fromisoformat(run["finished_at"])
    except (KeyError, TypeError, ValueError):
        return None


def due_checks(now: datetime, grace_minutes: Optional[int] = None,
               clients: Optional[Sequence[str]] = None) -> List[Tuple[str, date, day_time]]:
    """The ``(client, date, slot)`` checks due at ``now``: from the end of the slot's partitioner run (or slot + 30 min,
    whichever comes first) until slot + 30 min + grace."""
    from src.data import partition_scheduler

    grace = timedelta(minutes=config_store.grace_minutes() if grace_minutes is None else grace_minutes)
    zone = periods.chile_tz()
    local = now.astimezone(zone)
    day = local.date()
    names = list(clients) if clients is not None else settings_module.clients_to_check()
    due: List[Tuple[str, date, day_time]] = []
    for client in sorted(names):
        for slot in partition_scheduler.load_settings().times:
            slot_start = datetime.combine(day, slot, tzinfo=zone)
            latest = latest_moment(day, slot)
            start = latest
            finished = _run_finished_at(day, slot)
            if finished is not None:
                finished = finished.astimezone(zone)
                if slot_start <= finished < latest:
                    start = finished
            if start <= local < latest + grace:
                due.append((client, day, slot))
    return due


def gate_problem(client: str, day: date, check_start: datetime) -> Optional[str]:
    """Why the alerts must not be read at ``check_start``, or None (the weekly summary's partitioner rule)."""
    from src.data import partition_scheduler

    local = check_start.astimezone(periods.chile_tz())
    return partition_scheduler.partition_run_problem(client, day, local.time().replace(microsecond=0), service="per_alert")


# ---------------------------------------------------------------------------
# Reading V1
# ---------------------------------------------------------------------------

def client_directory(client: str) -> Path:
    import os

    from src.data import alert_partitions

    return alert_partitions.client_dir(config.normalize_client(client), os.getenv("DASHBOARD_DATA_ROOT", "data"))


class DataUnavailable(RuntimeError):
    pass


def read_index(client: str) -> pd.DataFrame:
    """The light columns of the client's alert index (V1). Raises :class:`DataUnavailable` when there is none."""
    from src.data import alert_partitions

    path = alert_partitions.index_path(client_directory(client))
    if not path.is_file():
        raise DataUnavailable(f"no alert index at {path}")
    names = pq.ParquetFile(path).schema_arrow.names
    return pq.read_table(path, columns=[name for name in INDEX_COLUMNS if name in names]).to_pandas()


def read_rows(client: str, ids: Sequence[str], weeks: Sequence[str]) -> pd.DataFrame:
    """The published rows (V1) of ``ids``, read from their weeks only; the first row of each id."""
    from src.data import alert_partitions

    if not ids:
        return pd.DataFrame()
    frame = alert_partitions.read_scope(client_directory(client), sorted(set(weeks)))
    if frame.empty or "FusionID" not in frame.columns:
        return pd.DataFrame()
    frame = frame[frame["FusionID"].astype(str).isin(set(ids))]
    return frame.drop_duplicates("FusionID", keep="first").reset_index(drop=True)


def schema_columns(client: str) -> List[str]:
    from src.data import alert_partitions

    return alert_partitions.schema_columns(client_directory(client))


def _utc(value) -> Optional[datetime]:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    stamp = pd.Timestamp(value)
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return stamp.to_pydatetime()


def creation_times(index: pd.DataFrame) -> pd.DataFrame:
    """Adds ``creation`` (aware UTC or None) and ``basis``: the producer ``created_at`` when set, else ``first_seen_at``."""
    frame = index.copy()
    first = [_utc(v) for v in frame[FIRST_SEEN]] if FIRST_SEEN in frame.columns else [None] * len(frame)
    created = [_utc(v) for v in frame[CREATED_AT]] if CREATED_AT in frame.columns else [None] * len(frame)
    use_created = [value is not None for value in created]
    # object columns: an unknown time stays None (a datetime column would turn it into NaT, which is "not None")
    frame["creation"] = pd.Series([c if flag else f for c, f, flag in zip(created, first, use_created)],
                                  index=frame.index, dtype=object)
    frame["basis"] = ["created_at" if flag else "first_seen_at" for flag in use_created]
    frame["first_seen"] = pd.Series(list(first), index=frame.index, dtype=object)
    frame["FusionID"] = frame["FusionID"].map(lambda value: "" if value is None or pd.isna(value) else str(value).strip())
    return frame[frame["FusionID"] != ""]


# ---------------------------------------------------------------------------
# One check
# ---------------------------------------------------------------------------

@dataclass
class CheckResult:
    client: str
    day: date
    slot: day_time
    status: str = STATUS_OK
    detail: Optional[str] = None
    check_start: Optional[datetime] = None
    looked_at: int = 0
    candidates: int = 0
    baseline: int = 0
    excluded: int = 0
    would_send: int = 0
    failed: int = 0
    unknown: int = 0
    expired: int = 0
    guard_held: int = 0
    excluded_by: Dict[str, int] = field(default_factory=dict)

    def as_log(self) -> dict:
        return {
            "client": self.client, "date": self.day.isoformat(), "slot": self.slot.strftime("%H:%M"),
            "status": self.status, "detail": self.detail,
            "check_start_utc": None if self.check_start is None else self.check_start.isoformat(),
            "looked_at": self.looked_at, "candidates": self.candidates, "baseline": self.baseline,
            "excluded": self.excluded, "would_send": self.would_send, "failed": self.failed, "unknown": self.unknown,
            "expired": self.expired, "guard_held": self.guard_held, "excluded_by": self.excluded_by,
        }


@dataclass
class Dependencies:
    """What a check talks to. Tests replace any of them; production uses the defaults."""

    index_reader: Callable[[str], pd.DataFrame] = read_index
    rows_reader: Callable[[str, Sequence[str], Sequence[str]], pd.DataFrame] = read_rows
    gate: Callable[[str, date, datetime], Optional[str]] = gate_problem
    transport: Transport = shadow_transport
    unit_visible: Optional[Callable[[str, str], bool]] = None
    legacy_entries: Optional[Callable[[str], Dict[str, dict]]] = None
    enrich: Optional[Callable[[str, pd.DataFrame], pd.DataFrame]] = None
    recipients: Optional[Callable[[settings_module.ClientSettings], List[str]]] = None
    ledger_root: Optional[Path] = None


def _legacy_handled(client: str) -> Dict[str, dict]:
    from . import high_severity_store

    return high_severity_store.entries(client)


def _local_text(moment: datetime) -> str:
    return moment.astimezone(periods.chile_tz()).strftime("%Y-%m-%d %H:%M %Z")


def _expire_reason(gate_failures: List[str], creation: Optional[datetime], check_start: datetime,
                   previous_state: Optional[str]) -> str:
    if gate_failures:
        return f"held back: gate failed at {', '.join(gate_failures)}"
    if previous_state == ledger_module.FAILED:
        return "rejected by the transport and not accepted within 24 hours"
    hours = (check_start - creation).total_seconds() / 3600 if creation else float("nan")
    return f"older than 24 hours when first evaluated ({hours:.1f} h)"


def _execute(client: str, day: date, slot: day_time, settings: settings_module.ClientSettings,
             deps: Dependencies, check_start: datetime) -> CheckResult:
    result = CheckResult(client, day, slot, check_start=check_start)
    ledger = Ledger(client, mode=settings.mode, root=deps.ledger_root)
    label = f"{day.isoformat()} {slot.strftime('%H:%M')}"

    # 2. Gate: nothing is read while it fails.
    problem = deps.gate(client, day, check_start)
    if problem:
        ledger.record_gate_failure(label)
        result.status, result.detail = STATUS_GATE, f"partitioner dependency: {problem}"
        logger.error("per-alert mail: check NOT RUN, partitioner dependency not met (client=%s slot=%s): %s",
                     client, label, problem)
        return result

    # 3. The index's light columns.
    try:
        index = deps.index_reader(client)
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.exception("per-alert mail: could not read the alert index (client=%s)", client)
        result.status, result.detail = STATUS_FAILED, f"alerts unavailable ({type(exc).__name__}: {exc})"
        return result
    if FIRST_SEEN not in index.columns:
        result.status = STATUS_FAILED
        result.detail = "the alert index has no first_seen_at column (the partitioner has not recorded creation times yet)"
        logger.error("per-alert mail: %s (client=%s): nothing is evaluated", result.detail, client)
        return result
    frame = creation_times(index)

    # 4. First activation.
    if not ledger.is_activated():
        legacy_reader = deps.legacy_entries or _legacy_handled
        try:
            legacy = {fid: str((entry or {}).get("status", "handled")) for fid, entry in legacy_reader(client).items()}
        except Exception as exc:  # noqa: BLE001 - activating without the legacy list could treat a mailed alert as new
            result.status, result.detail = STATUS_FAILED, f"legacy handled list unreadable: {exc}"
            logger.error("per-alert mail: activation of %s postponed: %s", client, result.detail)
            return result
        count = ledger.activate(frame["FusionID"], legacy, at=check_start)
        ledger.record_passed_check(check_start)
        result.baseline = count or 0
        result.detail = ("activated: existing alerts recorded as baseline, none evaluated" if count is not None
                         else "already activated by another instance")
        logger.info("per-alert mail: activated for %s at %s: %d alert(s) recorded as baseline (%d from the legacy "
                    "handled list), nothing evaluated", client, _local_text(check_start), result.baseline, len(legacy))
        return result

    baseline = ledger.baseline_ids()
    check_state = ledger.check_state()
    watermark = datetime.fromisoformat(check_state.get("watermark") or (ledger.activation() or {})["activated_at"])
    gate_failures = list(check_state.get("gate_failures") or [])
    lower = watermark - settings.max_age
    window = frame[frame["creation"].map(lambda value: value is not None and value > lower)]
    window = window[~window["FusionID"].isin(baseline)].drop_duplicates("FusionID", keep="first")
    window = window.sort_values("creation", key=lambda s: s.map(lambda v: v.timestamp()), kind="stable")
    result.looked_at = len(window)

    # 5. Classify: skip, expire, or candidate.
    candidates: List[pd.Series] = []
    new_ids: List[pd.Series] = []
    for _, row in window.iterrows():
        fid, creation = row["FusionID"], row["creation"]
        entry = ledger.get(fid)
        current = None if entry is None else entry.get("state")
        within = criteria.within_max_age(creation, check_start)
        if current == ledger_module.CLAIMED:
            since = datetime.fromisoformat(entry.get("updated_at"))
            if check_start - since > CLAIM_STUCK_AFTER:
                ledger.transition(fid, (ledger_module.CLAIMED,), ledger_module.UNKNOWN, at=check_start,
                                  reason="claimed by a check that did not finish: outcome unknown, never retried")
                result.unknown += 1
            continue
        if current in (ledger_module.SENT, ledger_module.UNKNOWN, ledger_module.EXPIRED, ledger_module.BASELINE):
            continue
        if not within:
            if current in (None, ledger_module.FAILED):
                reason = _expire_reason(gate_failures, creation, check_start, current)
                done = (ledger.create(fid, ledger_module.EXPIRED, at=check_start, reason=reason,
                                      creation_time=creation.isoformat(), creation_basis=row["basis"])
                        if current is None else
                        ledger.transition(fid, (ledger_module.FAILED,), ledger_module.EXPIRED, at=check_start,
                                          reason=reason))
                if done:
                    result.expired += 1
                    logger.warning("per-alert mail: EXPIRED, never mailed (client=%s alert=%s): %s", client, fid, reason)
            continue  # an excluded alert past 24 hours simply stays excluded
        candidates.append(row)
        if current is None and row["first_seen"] is not None and row["first_seen"] > watermark:
            new_ids.append(row)

    # 6. Re-issue guard: a run (one first_seen_at value) that brought more than N new ids.
    groups: Dict[datetime, List[pd.Series]] = {}
    for row in new_ids:
        groups.setdefault(row["first_seen"], []).append(row)
    flooded = {stamp: rows for stamp, rows in groups.items() if len(rows) > settings.reissue_guard_max_new_ids}
    if flooded:
        for stamp, rows in flooded.items():
            for row in rows:
                if ledger.create(row["FusionID"], ledger_module.BASELINE, at=check_start, reason=ledger_module.REASON_GUARD,
                                 run_first_seen_at=stamp.isoformat(), creation_time=row["creation"].isoformat(),
                                 creation_basis=row["basis"]):
                    result.guard_held += 1
        runs = ", ".join(f"{_local_text(stamp)}: {len(rows)} ids" for stamp, rows in sorted(flooded.items()))
        result.status = STATUS_GUARD
        result.detail = (f"re-issue guard: a partitioner run brought more than {settings.reissue_guard_max_new_ids} new "
                         f"ids ({runs}); held as baseline, nothing sent for {client} in this check")
        logger.error("per-alert mail: %s. Release them with the admin operation 'release held alerts for %s' if they are "
                     "genuine (only while within 24 hours)", result.detail, client)
        ledger.record_passed_check(check_start)
        return result

    result.candidates = len(candidates)
    if not candidates:
        ledger.record_passed_check(check_start)
        return result

    # 7. Read the candidates in full, check the columns the criteria need, evaluate.
    chain = criteria.build_chain(
        settings, check_start, lambda fid: ledger.state_of(fid, baseline), deps.unit_visible,
    )
    needed = criteria.required_columns(chain)
    ids = [row["FusionID"] for row in candidates]
    weeks = [str(row["week"]) for row in candidates if "week" in row.index]
    try:
        rows = deps.rows_reader(client, ids, weeks)
    except Exception as exc:  # noqa: BLE001
        logger.exception("per-alert mail: could not read the candidate alerts (client=%s)", client)
        result.status, result.detail = STATUS_FAILED, f"alerts unavailable ({type(exc).__name__})"
        return result
    missing_columns = [column for column in needed if column not in rows.columns]
    if missing_columns:
        result.status = STATUS_FAILED
        result.detail = f"the alerts have no {missing_columns} column(s), needed by the configured criteria"
        logger.error("per-alert mail: the feature is on for %s but %s: nothing is evaluated or sent (an error in every "
                     "check until the data has it)", client, result.detail)
        return result

    enrich = deps.enrich
    if enrich is None:
        from .per_alert_context import enrich as default_enrich

        enrich = default_enrich
    try:
        prepared = enrich(client, rows) if not rows.empty else rows
    except Exception:  # noqa: BLE001 - the context degrades; the decision does not depend on it
        logger.exception("per-alert mail: could not prepare the alert rows (client=%s); the raw rows are used", client)
        prepared = rows
    by_id = {str(row["FusionID"]).strip(): row for _, row in prepared.iterrows()} if not prepared.empty else {}
    recipient_list = (deps.recipients or settings_module.resolve_recipients)(settings)

    for row in candidates:
        fid = row["FusionID"]
        candidate = criteria.Candidate(fid, str(row.get("UnitId") or ""), row["creation"], row["basis"], by_id.get(fid))
        eligible, verdicts = criteria.evaluate(chain, candidate)
        verdict_dicts = [verdict.as_dict() for verdict in verdicts]
        if not eligible:
            failed = verdicts[-1]
            if failed.criterion == "not_already_mailed":
                continue  # another instance holds it now
            if failed.criterion == "max_age":
                if ledger.create(fid, ledger_module.EXPIRED, at=check_start, reason=failed.reason, verdicts=verdict_dicts):
                    result.expired += 1
                continue
            if ledger.record_excluded(fid, failed.criterion, failed.reason, verdict_dicts, at=check_start,
                                      creation_time=row["creation"].isoformat(), creation_basis=row["basis"]):
                result.excluded += 1
                result.excluded_by[failed.criterion] = result.excluded_by.get(failed.criterion, 0) + 1
            continue
        if candidate.row is None:
            result.failed += 1
            logger.error("per-alert mail: alert %s of %s is in the index but not in its week's partition; not evaluated",
                         fid, client)
            continue
        if not ledger.claim(fid, at=check_start, verdicts=verdict_dicts, creation_time=row["creation"].isoformat(),
                            creation_basis=row["basis"], check=label):
            continue
        try:
            from .per_alert_context import build_context

            context = build_context(client, candidate.row, alert_id=fid, creation_time=row["creation"],
                                    creation_basis=row["basis"], check_time=check_start)
        except Exception as exc:  # noqa: BLE001 - nothing was handed to the transport: retry is safe
            logger.exception("per-alert mail: could not build the alert context (client=%s alert=%s)", client, fid)
            ledger.transition(fid, (ledger_module.CLAIMED,), ledger_module.FAILED, at=check_start,
                              reason=f"context could not be built: {type(exc).__name__}")
            result.failed += 1
            continue
        try:
            outcome = deps.transport(context, recipient_list)
        except Exception as exc:  # noqa: BLE001 - the message may have left: unknown, never retried
            logger.exception("per-alert mail: the transport raised (client=%s alert=%s)", client, fid)
            outcome = Outcome(OUTCOME_UNKNOWN, f"transport raised {type(exc).__name__}")
        if outcome.status == OUTCOME_ACCEPTED:
            ledger.transition(fid, (ledger_module.CLAIMED,), ledger_module.SENT, at=check_start, reason=outcome.reason,
                              delivery=outcome.delivery, recipients=len(recipient_list), context=context)
            result.would_send += 1
        elif outcome.status == OUTCOME_REJECTED:
            ledger.transition(fid, (ledger_module.CLAIMED,), ledger_module.FAILED, at=check_start, reason=outcome.reason)
            result.failed += 1
            logger.error("per-alert mail: rejected, retried while within 24 hours (client=%s alert=%s): %s",
                         client, fid, outcome.reason)
        else:
            ledger.transition(fid, (ledger_module.CLAIMED,), ledger_module.UNKNOWN, at=check_start, reason=outcome.reason)
            result.unknown += 1
            logger.error("per-alert mail: outcome UNKNOWN, never retried (client=%s alert=%s): %s",
                         client, fid, outcome.reason)

    ledger.record_passed_check(check_start)
    if result.failed:
        result.status = STATUS_FAILED
    return result


def run_check(
    client: str,
    day: Optional[date] = None,
    slot: Optional[day_time] = None,
    *,
    now: Optional[datetime] = None,
    deps: Optional[Dependencies] = None,
    settings: Optional[settings_module.ClientSettings] = None,
    claim: bool = True,
) -> CheckResult:
    """Run one check of ``client`` for the partitioner ``slot`` of ``day``. Never raises.

    ``skipped``: the switch is off for the client, this is not production, or another instance owns the slot. ``now``,
    ``deps``, ``settings`` and ``claim=False`` are for tests and the shadow tooling.
    """
    key = config.normalize_client(client)
    if slot is None:
        raise ValueError("a check belongs to a partitioner slot")
    day = day or periods.today_local()
    result = CheckResult(key, day, slot, status=STATUS_SKIPPED)
    try:
        settings = settings or settings_module.load_client(key)
    except settings_module.ConfigError as exc:
        result.status, result.detail = STATUS_FAILED, f"invalid settings: {exc}"
        logger.error("per-alert mail: the settings of %s are invalid, nothing is run: %s", key, exc)
        return result
    if not settings.enabled:
        return result
    if settings.mode != settings_module.MODE_SHADOW:  # unreachable through the loader; a hard stop all the same
        result.status, result.detail = STATUS_FAILED, f"mode {settings.mode!r} is not available in this version"
        return result
    if not config.is_production():
        result.detail = "not production"
        logger.info("per-alert mail: not production, nothing is run (client=%s)", key)
        return result
    kind = marker_kind(settings.mode, slot)
    if claim and not state.claim(key, day, kind=kind, initial_status="running"):
        logger.info("per-alert mail: slot already claimed (client=%s date=%s slot=%s)", key, day, slot.strftime("%H:%M"))
        return result
    check_start = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    deps = deps or Dependencies()
    try:
        result = _execute(key, day, slot, settings, deps, check_start)
    except LedgerError as exc:
        logger.error("per-alert mail: the ledger is unusable (client=%s): %s", key, exc)
        result = CheckResult(key, day, slot, status=STATUS_FAILED, detail=f"ledger: {exc}", check_start=check_start)
    except Exception as exc:  # noqa: BLE001 - a scheduler thread must survive anything
        logger.exception("per-alert mail: the check crashed (client=%s date=%s slot=%s)", key, day, slot)
        result = CheckResult(key, day, slot, status=STATUS_FAILED, detail=type(exc).__name__, check_start=check_start)
    if claim:
        state.finish(key, day, result.status, result.detail, kind=kind)
    try:
        Ledger(key, mode=settings.mode, root=deps.ledger_root).append_log(result.as_log())
    except LedgerError:
        pass
    log = logger.info if result.status in (STATUS_OK, STATUS_SKIPPED) else logger.error
    log(
        "per-alert mail check %s (shadow) | client=%s slot=%s %s check_start=%s looked_at=%d candidates=%d would_send=%d "
        "excluded=%d failed=%d unknown=%d expired=%d guard_held=%d baseline=%d%s",
        result.status.upper(), key, day.isoformat(), slot.strftime("%H:%M"), _local_text(check_start), result.looked_at,
        result.candidates, result.would_send, result.excluded, result.failed, result.unknown, result.expired,
        result.guard_held, result.baseline, f" detail={result.detail!r}" if result.detail else "",
    )
    return result


# ---------------------------------------------------------------------------
# Admin operation
# ---------------------------------------------------------------------------

@dataclass
class ReleaseResult:
    client: str
    released: List[str] = field(default_factory=list)
    too_old: List[str] = field(default_factory=list)


def release_held(client: str, *, now: Optional[datetime] = None, mode: str = settings_module.MODE_SHADOW,
                 ledger_root: Optional[Path] = None, actor: str = "admin") -> ReleaseResult:
    """"Release held alerts for {client}": the alerts the re-issue guard held become candidates again for the next check,
    but only those still within 24 hours of their creation time. Older ones stay held (and are never mailed)."""
    key = config.normalize_client(client)
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ledger = Ledger(key, mode=mode, root=ledger_root)
    outcome = ReleaseResult(key)
    for entry in ledger.entries():
        if entry.get("state") != ledger_module.BASELINE or entry.get("reason") != ledger_module.REASON_GUARD:
            continue
        creation = datetime.fromisoformat(entry["creation_time"]) if entry.get("creation_time") else None
        fid = entry["alert_id"]
        if criteria.within_max_age(creation, moment) and ledger.release_guard(fid):
            outcome.released.append(fid)
        else:
            outcome.too_old.append(fid)
    logger.warning("per-alert mail: %s released %d held alert(s) of %s (%d past 24 hours stay held)",
                   actor, len(outcome.released), key, len(outcome.too_old))
    ledger.append_log({"client": key, "status": "release", "actor": actor, "at_utc": moment.isoformat(),
                       "released": len(outcome.released), "too_old": len(outcome.too_old)})
    return outcome

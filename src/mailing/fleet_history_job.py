"""
Scheduling, gate and send of the two fleet-history e-mails of EMIN (requirement of 2026-12-09).

    Problemas críticos   Monday   16:30  America/Santiago   (``critical``)
    Evolución            Thursday 18:00  America/Santiago   (``evolution``)

The pieces
    :func:`due_checks`   which ``(client, kind, date)`` are due right now (the scheduler calls it)
    :func:`prepare`      the data rules and the e-mail: the gate, the reference and baseline days, the content. Pure of
                         side effects on the record, so a manual send and a scheduled send apply the very same rules
    :func:`run_check`    one scheduled slot: claim it, refresh from S3, prepare, send, record
    ``fleet_history_store``  the record that makes "a slot never produces two mails"

The data rules
    * Reference day: the latest operating day with a published, valid daily-scores object at send time.
    * Gate: the object of the operating day BEFORE the send date (Sunday for Monday, Wednesday for Thursday) must exist and
      be valid. If not, nothing is sent, the reason is an error in the log (expected day, latest day found), no retry. It
      replaces the alert-partitioner gate: these mails read no alerts.
    * Baseline (Evolución): the reference day the Monday mail of the same week used (its record, only if it was sent),
      taken from the snapshot of what that mail showed (scores and statuses per unit) that the Monday record keeps, so
      "before" is exactly what the Monday mail showed even if the daily object is rewritten later. A Monday record
      without a usable snapshot falls back to reading that day's object again; without a Monday record, the operating
      day before that Monday, if published; without either, nothing is sent. The reference day must be later than the
      baseline. When both the snapshot and the object are there and differ, a warning says how many units changed.
    * Only production sends; the source objects are only read.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, List, Optional, Tuple

from src.data import emin_daily_scores as scores
from src.utils.logger import get_logger

from . import config, data_sync, delivery, fleet_history as fh, fleet_history_store as store, periods, recipients
from . import fleet_mail
from .report import ReportContent

logger = get_logger(__name__)

KIND_CRITICAL, KIND_EVOLUTION = "fleet_critical", "fleet_evolution"
KINDS = (KIND_CRITICAL, KIND_EVOLUTION)
SCHEDULE_KEY = {KIND_CRITICAL: "critical", KIND_EVOLUTION: "evolution"}
MAIL_LABEL = {KIND_CRITICAL: "Problemas críticos", KIND_EVOLUTION: "Evolución"}

STATUS_OK, STATUS_FAILED, STATUS_GATED, STATUS_SKIPPED = store.STATUS_OK, store.STATUS_FAILED, store.STATUS_GATED, "skipped"


class FleetMailStopped(Exception):
    """A data rule stops the mail. ``reason`` is safe to show to the person who triggered a manual send."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Prepared:
    content: ReportContent
    reference: fh.FleetDay
    baseline: Optional[fh.FleetDay]
    historical_run: Optional[str]
    baseline_source: Optional[str] = None   # "snapshot" | "day object" | "day before Monday"
    baseline_drift: Optional[int] = None    # units whose score changed in the object after the snapshot was taken

    @property
    def critical(self) -> int:
        return len(self.reference.critical)

    @property
    def without_evidence(self) -> int:
        return len(self.reference.without_evidence)


@dataclass
class CheckResult:
    client: str
    kind: str
    send_date: date
    status: str = STATUS_SKIPPED
    detail: Optional[str] = None
    reference_day: Optional[str] = None
    baseline_day: Optional[str] = None


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------

def slot_moment(kind: str, send_date: date) -> datetime:
    """The wall-clock instant (Santiago) at which ``kind`` leaves on ``send_date``."""
    return datetime.combine(send_date, periods.parse_time(config.FLEET_HISTORY_SCHEDULES[SCHEDULE_KEY[kind]]["time"]),
                            tzinfo=periods.chile_tz())


def is_send_day(kind: str, day: date) -> bool:
    return day.weekday() == config.WEEKDAYS.index(config.FLEET_HISTORY_SCHEDULES[SCHEDULE_KEY[kind]]["weekday"])


def due_checks(now: datetime, grace_minutes: Optional[int] = None) -> List[Tuple[str, str, date]]:
    """``(client, kind, send_date)`` due at ``now``: from the send time until ``grace_minutes`` later (scheduler jitter
    and a quick restart; a longer outage is a missed mail, never a late one)."""
    grace = timedelta(minutes=config.get_scheduler_grace_minutes() if grace_minutes is None else grace_minutes)
    local = now.astimezone(periods.chile_tz())
    day = local.date()
    due = []
    for client in sorted(config.FLEET_HISTORY_CLIENTS):
        for kind in KINDS:
            if not is_send_day(kind, day):
                continue
            start = slot_moment(kind, day)
            if start <= local < start + grace:
                due.append((client, kind, day))
    return due


# ---------------------------------------------------------------------------
# The data rules
# ---------------------------------------------------------------------------

def _latest_found(days: List[str], send_date: date, historical, data_root) -> str:
    """The latest published day (up to the send date) whose object is valid, for the log; ``ninguno`` when none is."""
    for day in sorted((d for d in days if d <= send_date.isoformat()), reverse=True):
        try:
            _load(day, historical, data_root)
            return day
        except scores.DailyScoresError:
            continue
    return "ninguno"


def _load(day: str, historical, data_root):
    return fh.load_day(day, historical, data_root)


def resolve_reference(send_date: date, historical, data_root=None) -> fh.FleetDay:
    """The reference day, after the gate. Raises :class:`FleetMailStopped` with the expected and the latest day found."""
    expected = (send_date - timedelta(days=1)).isoformat()
    days = scores.list_available_days(data_root)
    try:
        _load(expected, historical, data_root)
    except scores.DailyScoresError as exc:
        latest = _latest_found(days, send_date, historical, data_root)
        raise FleetMailStopped(
            f"Faltan los puntajes diarios de la jornada {fh.format_day(expected)} "
            f"(último día publicado: {fh.format_day(latest) if latest != 'ninguno' else latest}): {exc}"
        ) from None
    # The latest operating day published at send time; the expected one when a later object cannot be read.
    for day in sorted((d for d in days if expected < d <= send_date.isoformat()), reverse=True):
        try:
            return _load(day, historical, data_root)
        except scores.DailyScoresError:
            logger.warning("fleet mail: the daily scores of %s are not usable; looking at the day before", day)
    return _load(expected, historical, data_root)


SOURCE_SNAPSHOT, SOURCE_OBJECT, SOURCE_BEFORE_MONDAY = "snapshot", "day object", "day before Monday"


def resolve_baseline(client: str, send_date: date, reference: fh.FleetDay, historical, data_root=None
                     ) -> Tuple[fh.FleetDay, str, Optional[int]]:
    """The Thursday baseline as ``(day, source, drift)``: what the Monday mail showed (its snapshot), else the Monday
    mail's reference day read again, else the operating day before that Monday. ``drift`` is the number of units whose
    score differs between the snapshot and the object now (None when only one of them was read)."""
    record = store.monday_record(client, send_date)
    monday = send_date - timedelta(days=3)
    sent = bool(record and record.get("status") == STATUS_OK and record.get("reference_day"))
    day, label = ((record["reference_day"], "Monday record") if sent
                  else ((monday - timedelta(days=1)).isoformat(), "operating day before Monday"))
    kept = None
    if sent:
        kept = fh.day_from_snapshot(record.get("snapshot"), day, historical, reference.thresholds)
        if kept is None:
            logger.warning("fleet mail: the Monday record has no usable snapshot for %s; reading that day's object", day)
    try:
        current = _load(day, historical, data_root)  # read again now: a partition can have been updated
    except scores.DailyScoresError as exc:
        if kept is None:
            raise FleetMailStopped(f"No hay jornada de comparación: faltan los puntajes diarios de "
                                   f"{fh.format_day(day)} ({label}): {exc}") from None
        current = None  # the snapshot is enough: the mail that was sent is the baseline
    drift = fh.score_drift(kept, current) if kept is not None and current is not None else None
    if drift:
        logger.warning("fleet mail: the daily scores of %s changed in %d unit(s) after the Monday mail used them; "
                       "the mail's own snapshot is the baseline", day, drift)
    baseline = kept or current
    source = SOURCE_SNAPSHOT if kept is not None else (SOURCE_OBJECT if sent else SOURCE_BEFORE_MONDAY)
    if baseline.day >= reference.day:
        raise FleetMailStopped(
            f"La jornada de referencia ({fh.format_day(reference.day)}) no es posterior a la de comparación "
            f"({fh.format_day(baseline.day)}).")
    return baseline, source, drift


def prepare(client: str, kind: str, send_date: date, *, data_root=None, historical: Optional[Tuple] = None) -> Prepared:
    """Apply the data rules and build the e-mail. Raises :class:`FleetMailStopped` when a rule stops it.

    ``historical`` is ``(unit -> Promedio histórico anterior, run)``; by default it is read from the newest weekly package.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown fleet mail {kind!r}")
    averages, average_run = historical if historical is not None else fh.historical_averages()
    reference = resolve_reference(send_date, averages, data_root)
    url = config.fleet_history_button_url()
    if not url:
        logger.warning("fleet mail: DASHBOARD_URL is not set; the e-mail goes without the button")
    if kind == KIND_CRITICAL:
        return Prepared(fleet_mail.build_critical(client, reference, url), reference, None, average_run)
    baseline, source, drift = resolve_baseline(client, send_date, reference, averages, data_root)
    comparison = fh.compare(baseline, reference)
    return Prepared(fleet_mail.build_evolution(client, comparison, url), reference, baseline, average_run, source, drift)


# ---------------------------------------------------------------------------
# One scheduled slot
# ---------------------------------------------------------------------------

def _log(result: CheckResult, prepared: Optional[Prepared]) -> None:
    runs = ""
    if prepared:
        runs = f" run={prepared.reference.run}" + (f" baseline_run={prepared.baseline.run}" if prepared.baseline else "")
        runs += f" evidence_as_of={prepared.reference.evidence_as_of} critical={prepared.critical} without_evidence={prepared.without_evidence}"
        if prepared.baseline_source:
            runs += f" baseline_source={prepared.baseline_source} baseline_drift={prepared.baseline_drift}"
    log = logger.info if result.status == STATUS_OK else logger.error
    log("fleet mail %s | client=%s mail=%s slot=%s reference_day=%s baseline_day=%s%s%s",
        result.status.upper(), result.client, MAIL_LABEL[result.kind], result.send_date,
        result.reference_day, result.baseline_day, runs, f" detail={result.detail!r}" if result.detail else "")


def run_check(
    client: str,
    kind: str,
    send_date: Optional[date] = None,
    *,
    send: Optional[Callable] = None,
    data_root=None,
    historical: Optional[Tuple] = None,
) -> CheckResult:
    """Run one scheduled slot of ``kind`` for ``client``. Never raises.

    ``skipped`` (nothing happened): the mail is off for the client, this is not production, or another worker already
    owns the slot. Otherwise the record goes ``running`` -> ``ok`` / ``failed`` (the send failed) / ``gated`` (a data rule
    stopped it; the reason is logged as an error). No retry. ``send``, ``data_root`` and ``historical`` replace the real
    transport, data folder and weekly package (tests).
    """
    key = config.normalize_client(client)
    send_date = send_date or periods.today_local()
    result = CheckResult(key, kind, send_date)
    if not config.fleet_history_enabled(key):
        return result
    if not config.is_production():
        logger.info("fleet mail: not production, nothing is sent (client=%s mail=%s)", key, kind)
        result.detail = "not production"
        return result
    if not store.claim(kind, key, send_date):
        logger.info("fleet mail: slot already claimed (client=%s mail=%s date=%s)", key, kind, send_date)
        return result

    prepared: Optional[Prepared] = None
    try:
        data_sync.sync_before_send(send_date, key=(send_date, kind))  # fresh files; a failure only logs
        prepared = prepare(key, kind, send_date, data_root=data_root, historical=historical)
        result.reference_day = prepared.reference.day
        result.baseline_day = prepared.baseline.day if prepared.baseline else None
        emails = recipients.scheduled_emails(key)
        try:
            outcome = (send or delivery.send_email)(prepared.content.subject, prepared.content.html, emails)
        except Exception as exc:  # noqa: BLE001 - the transport must never take the check down
            logger.exception("fleet mail: the transport raised (client=%s mail=%s)", key, kind)
            outcome = delivery.DeliveryResult(False, type(exc).__name__)
        if outcome.ok:
            result.status = STATUS_OK
        else:
            result.status, result.detail = STATUS_FAILED, outcome.reason
    except FleetMailStopped as exc:
        result.status, result.detail = STATUS_GATED, exc.reason
    except Exception as exc:  # noqa: BLE001 - a scheduler thread must survive anything
        logger.exception("fleet mail: the check crashed (client=%s mail=%s date=%s)", key, kind, send_date)
        result.status, result.detail = STATUS_FAILED, type(exc).__name__

    store.finish(
        kind, key, send_date, result.status, detail=result.detail,
        reference_day=result.reference_day, baseline_day=result.baseline_day,
        run=prepared.reference.run if prepared else None,
        baseline_run=prepared.baseline.run if prepared and prepared.baseline else None,
        historical_run=prepared.historical_run if prepared else None,
        evidence_as_of=prepared.reference.evidence_as_of if prepared else None,
        critical=prepared.critical if prepared else None,
        without_evidence=prepared.without_evidence if prepared else None,
        baseline_source=prepared.baseline_source if prepared else None,
        baseline_drift=prepared.baseline_drift if prepared else None,
        # What the Monday mail showed: Thursday's baseline (only a mail that went out is ever read back).
        snapshot=(fh.snapshot_of(prepared.reference) if prepared and kind == KIND_CRITICAL
                  and result.status == STATUS_OK else None),
        sent_at=datetime.now().astimezone().isoformat() if result.status == STATUS_OK else None,
    )
    _log(result, prepared)
    return result

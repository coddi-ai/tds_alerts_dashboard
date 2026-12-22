"""
Scheduling, gate and send of the two fleet-history e-mails of EMIN, on the cumulative scale of the condition model
(``documentation/historical_analysis/spec_historial_flota_condition_model_answers.md``, change 6).

    Disponibilidad       Monday   08:00  America/Santiago   (``probe``: sends nothing, records whether the run exists)
    Problemas críticos   Monday   16:30  America/Santiago   (``critical``)
    Evolución            Thursday 18:00  America/Santiago   (``evolution``)

The pieces
    :func:`due_checks`   which ``(client, kind, date)`` are due right now (the scheduler calls it)
    :func:`prepare`      the data rules and the e-mail: the gate, the reference and baseline days, the content. Pure of
                         side effects on the record, so a manual send and a scheduled send apply the very same rules
    :func:`run_check`    one scheduled slot: claim it, refresh from S3, prepare, send, record (or the probe)
    ``fleet_history_store``  the record that makes "a slot never produces two mails"

The data rules
    * Reference day E = the day before the send date (Sunday for Monday, Wednesday for Thursday). At send time the pointer
      ``golden/emin/<ISO week of E>/latest.json`` and its package are read straight from disk, uncached.
    * Gate: the run's cut (``beta_report.cutoff.cutoff``) must equal E and its condition model must be valid (same run in
      the four files, same contract, provenance that matches the manifest: the loader's checks). Otherwise nothing is sent,
      an error names the expected day, the cut found and the run, and there is no retry. A cut earlier or later than E
      stops the mail alike.
    * Per unit, x = ``current.points``, level = ``current.level``, y = ``previous_average``. The mail reads the level and
      does not reclassify.
    * Baseline (Evolución): the snapshot of what the Monday mail showed (the Monday record, only if it was sent), with
      ``baseline_drift`` logged against the Thursday run's ``recent_cutoffs`` (it never stops the send). Without a usable
      Monday record the baseline day is the day before that Monday, read from ``recent_cutoffs``: no average, so the chart
      shows no previous position. If no unit has an entry for that day, nothing is sent. The reference day must be later
      than the baseline day.
    * Only production sends; the source files are only read. Neither mail reads ``daily_scores/``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, List, Optional, Tuple

from src.data import emin_historical
from src.utils.logger import get_logger

from . import config, config_store, data_sync, delivery, fleet_history as fh, fleet_history_store as store, periods, recipients
from . import fleet_mail, targeted_pull
from .report import ReportContent

logger = get_logger(__name__)

KIND_CRITICAL, KIND_EVOLUTION, KIND_PROBE = "fleet_critical", "fleet_evolution", "fleet_probe"
KINDS = (KIND_CRITICAL, KIND_EVOLUTION)          # the two e-mails
SLOTS = (*KINDS, KIND_PROBE)                     # everything the scheduler starts
SCHEDULE_KEY = {KIND_CRITICAL: "critical", KIND_EVOLUTION: "evolution", KIND_PROBE: "probe"}
MAIL_LABEL = {KIND_CRITICAL: "Problemas críticos", KIND_EVOLUTION: "Evolución", KIND_PROBE: "Disponibilidad"}

STATUS_OK, STATUS_FAILED, STATUS_GATED, STATUS_SKIPPED = store.STATUS_OK, store.STATUS_FAILED, store.STATUS_GATED, "skipped"
STATUS_UNKNOWN = store.STATUS_UNKNOWN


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
    baseline_source: Optional[str] = None   # "snapshot" | "recent_cutoffs (Monday record)" | "recent_cutoffs (day before Monday)"
    baseline_drift: Optional[int] = None    # units whose points or level differ from recent_cutoffs (snapshot baseline only)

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
    probe: Optional[dict] = None             # the availability probe's record


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------

def _schedule(kind: str, client: str = "emin") -> dict:
    """``{weekday, time}`` of the slot: from the config store when ``MAILING_CONFIG_SOURCE=store``, else the constant."""
    return config_store.fleet_schedule(client, SCHEDULE_KEY[kind]) or dict(config.FLEET_HISTORY_SCHEDULES[SCHEDULE_KEY[kind]])


def slot_moment(kind: str, send_date: date, client: str = "emin") -> datetime:
    """The wall-clock instant (Santiago) at which ``kind`` leaves on ``send_date``."""
    return datetime.combine(send_date, periods.parse_time(_schedule(kind, client)["time"]), tzinfo=periods.chile_tz())


def is_send_day(kind: str, day: date, client: str = "emin") -> bool:
    return day.weekday() == config.WEEKDAYS.index(_schedule(kind, client)["weekday"])


def due_checks(now: datetime, grace_minutes: Optional[int] = None) -> List[Tuple[str, str, date]]:
    """``(client, kind, send_date)`` due at ``now``: from the send time until ``grace_minutes`` later (scheduler jitter
    and a quick restart; a longer outage is a missed mail, never a late one)."""
    grace = timedelta(minutes=config_store.grace_minutes() if grace_minutes is None else grace_minutes)
    local = now.astimezone(periods.chile_tz())
    day = local.date()
    due = []
    for client in config_store.fleet_clients():
        for kind in SLOTS:
            if not is_send_day(kind, day, client):
                continue
            start = slot_moment(kind, day, client)
            if start <= local < start + grace:
                due.append((client, kind, day))
    return due


# ---------------------------------------------------------------------------
# The data rules
# ---------------------------------------------------------------------------

def week_of(day: str) -> str:
    """The ISO week folder of a day: ``2026-12-20`` -> ``2026-W51``."""
    year, week, _ = date.fromisoformat(day).isocalendar()
    return f"{year}-W{week:02d}"


def expected_cut(send_date: date) -> str:
    """The cut a mail sent on ``send_date`` must report: the day before."""
    return (send_date - timedelta(days=1)).isoformat()


def _cut_of(bundle) -> Optional[str]:
    report = bundle.beta_report
    cut = (report.get("cutoff") or {}).get("cutoff") if report else None
    return cut if isinstance(cut, str) else None


def _stop(expected: str, found: Optional[str], run: Optional[str], why: str) -> "FleetMailStopped":
    logger.error("fleet mail gate: expected_day=%s cut_found=%s run=%s reason=%s", expected, found or "ninguno",
                 run or "ninguno", why)
    return FleetMailStopped(
        f"{why} (jornada esperada: {fh.format_day(expected)}; corte encontrado: "
        f"{fh.format_day(found) if found else 'ninguno'}; corrida: {run or 'ninguna'})")


def resolve_reference(send_date: date, data_root=None) -> fh.FleetDay:
    """The reference day, after the gate. Raises :class:`FleetMailStopped` with the expected day, the cut found and the run."""
    expected = expected_cut(send_date)
    week = week_of(expected)
    try:
        bundle = emin_historical.load_week_package(week, data_root)
    except FileNotFoundError:
        raise _stop(expected, None, None, f"No hay un paquete histórico publicado para la semana {week}") from None
    except emin_historical.InvalidHistoricalBundle as exc:
        pointer = emin_historical.read_week_pointer(week, data_root) or {}
        raise _stop(expected, None, pointer.get("run"), f"El paquete histórico de la semana {week} no es válido: {exc}") from None
    cut = _cut_of(bundle)
    if cut != expected:
        raise _stop(expected, cut, bundle.run, "El corte del paquete no es el de la jornada esperada")
    try:
        return fh.day_from_package(bundle)
    except fh.ModelUnavailable as exc:
        raise _stop(expected, cut, bundle.run, f"El modelo de condiciones no es válido: {exc}") from None


SOURCE_SNAPSHOT = "snapshot"
SOURCE_RECENT_RECORD = "recent_cutoffs (Monday record)"
SOURCE_RECENT_BEFORE_MONDAY = "recent_cutoffs (day before Monday)"


def resolve_baseline(client: str, send_date: date, reference: fh.FleetDay) -> Tuple[fh.FleetDay, str, Optional[int]]:
    """The Thursday baseline as ``(day, source, drift)``: the snapshot of what the Monday mail showed (per unit: points,
    level and previous average), else the Thursday run's ``recent_cutoffs`` for the Monday mail's day (its record is
    there but has no usable snapshot) or for the day before that Monday (no Monday mail was sent). ``drift`` is the
    number of snapshot units whose points or level differ from ``recent_cutoffs`` now; None without a snapshot."""
    record = store.monday_record(client, send_date)
    monday = send_date - timedelta(days=3)
    sent = bool(record and record.get("status") == STATUS_OK and record.get("reference_day"))
    day = record["reference_day"] if sent else (monday - timedelta(days=1)).isoformat()
    kept = fh.day_from_snapshot(record.get("snapshot"), day) if sent else None
    drift = None
    if kept is not None:
        baseline, source = kept, SOURCE_SNAPSHOT
        drift = fh.baseline_drift(kept, reference)
        if drift:
            logger.warning("fleet mail: baseline_drift=%d unit(s) of the Monday mail of %s differ from recent_cutoffs of run %s "
                           "(points or level); the mail's own snapshot is the baseline", drift, day, reference.run)
    else:
        if sent:
            logger.warning("fleet mail: the Monday record has no usable snapshot for %s; reading recent_cutoffs", day)
        baseline = fh.day_from_recent_cutoffs(reference, day)
        source = SOURCE_RECENT_RECORD if sent else SOURCE_RECENT_BEFORE_MONDAY
        if baseline is None:
            raise FleetMailStopped(
                f"No hay jornada de comparación: la corrida {reference.run} no trae la jornada {fh.format_day(day)} en "
                f"recent_cutoffs ({'correo del lunes' if sent else 'jornada anterior al lunes'}).")
    if baseline.day >= reference.day:
        raise FleetMailStopped(
            f"La jornada de referencia ({fh.format_day(reference.day)}) no es posterior a la de comparación "
            f"({fh.format_day(baseline.day)}).")
    return baseline, source, drift


def prepare(client: str, kind: str, send_date: date, *, data_root=None) -> Prepared:
    """Apply the data rules and build the e-mail. Raises :class:`FleetMailStopped` when a rule stops it."""
    if kind not in KINDS:
        raise ValueError(f"unknown fleet mail {kind!r}")
    reference = resolve_reference(send_date, data_root)
    url = config.fleet_history_button_url()
    if not url:
        logger.warning("fleet mail: DASHBOARD_URL is not set; the e-mail goes without the button")
    if kind == KIND_CRITICAL:
        return Prepared(fleet_mail.build_critical(client, reference, url), reference, None)
    baseline, source, drift = resolve_baseline(client, send_date, reference)
    comparison = fh.compare(baseline, reference)
    return Prepared(fleet_mail.build_evolution(client, comparison, url), reference, baseline, source, drift)


# ---------------------------------------------------------------------------
# One scheduled slot
# ---------------------------------------------------------------------------

def _log(result: CheckResult, prepared: Optional[Prepared]) -> None:
    runs = ""
    if prepared:
        runs = f" run={prepared.reference.run} published_at={prepared.reference.published_at}"
        runs += f" baseline_run={prepared.baseline.run}" if prepared.baseline else ""
        runs += f" evidence_as_of={prepared.reference.evidence_as_of} critical={prepared.critical} without_evidence={prepared.without_evidence}"
        if prepared.baseline_source:
            runs += f" baseline_source={prepared.baseline_source} baseline_drift={prepared.baseline_drift}"
    log = logger.info if result.status == STATUS_OK else logger.error
    log("fleet mail %s | client=%s mail=%s slot=%s reference_day=%s baseline_day=%s%s%s",
        result.status.upper(), result.client, MAIL_LABEL[result.kind], result.send_date,
        result.reference_day, result.baseline_day, runs, f" detail={result.detail!r}" if result.detail else "")


def run_probe(client: str, send_date: date, *, data_root=None) -> CheckResult:
    """The Monday availability probe: is the run whose cut is the day before the send date published? Sends nothing, reads
    only. Records ``{date, expected_cut, run, cut_found, published_at, available}`` (``published_at`` is the pointer's)."""
    key = config.normalize_client(client)
    result = CheckResult(key, KIND_PROBE, send_date)
    expected = expected_cut(send_date)
    week = week_of(expected)
    run = cut = published_at = None
    pointer = emin_historical.read_week_pointer(week, data_root)
    if pointer:
        run, published_at = pointer.get("run"), pointer.get("published_at")
        try:
            cut = _cut_of(emin_historical.load_week_package(week, data_root))
        except (emin_historical.InvalidHistoricalBundle, FileNotFoundError, OSError) as exc:
            result.detail = f"package not readable: {exc}"
    probe = {"date": send_date.isoformat(), "expected_cut": expected, "run": run, "cut_found": cut,
             "published_at": published_at, "available": cut == expected}
    result.probe, result.status, result.reference_day = probe, STATUS_OK, expected
    store.finish(KIND_PROBE, key, send_date, STATUS_OK, null_fields=("run", "cut_found", "published_at"),
                 detail=result.detail, **probe)
    (logger.info if probe["available"] else logger.warning)(
        "fleet probe | client=%s date=%s expected_cut=%s run=%s cut_found=%s published_at=%s available=%s",
        key, send_date, expected, run, cut, published_at, probe["available"])
    return result


def run_check(
    client: str,
    kind: str,
    send_date: Optional[date] = None,
    *,
    send: Optional[Callable] = None,
    data_root=None,
) -> CheckResult:
    """Run one scheduled slot of ``kind`` for ``client``. Never raises.

    ``skipped`` (nothing happened): the mail is off for the client, this is not production, or another worker already
    owns the slot. Otherwise the record goes ``running`` -> ``ok`` / ``failed`` (the send failed) / ``gated`` (a data rule
    stopped it; the reason is logged as an error). No retry. ``send`` and ``data_root`` replace the real transport and data
    folder (tests). The probe slot (``fleet_probe``) sends nothing and is recorded ``ok`` whether or not the run is there.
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

    if kind == KIND_PROBE:
        try:
            data_sync.sync_before_send(send_date, key=(send_date, kind))  # fresh files; a failure only logs
            return run_probe(key, send_date, data_root=data_root)
        except Exception as exc:  # noqa: BLE001 - a scheduler thread must survive anything
            logger.exception("fleet probe crashed (client=%s date=%s)", key, send_date)
            result.status, result.detail = STATUS_FAILED, type(exc).__name__
            store.finish(kind, key, send_date, result.status, detail=result.detail)
            return result

    prepared: Optional[Prepared] = None
    try:
        data_sync.sync_before_send(send_date, key=(send_date, kind))  # fresh files; a failure only logs
        if targeted_pull.targeted():  # Spec 2, change 4: only the week package the mail reads, nothing deleted
            targeted_pull.pull_fleet_week(week_of((send_date - timedelta(days=1)).isoformat()), key)
        prepared = prepare(key, kind, send_date, data_root=data_root)
        result.reference_day = prepared.reference.day
        result.baseline_day = prepared.baseline.day if prepared.baseline else None
        emails = recipients.scheduled_emails(key, service=recipients.fleet_list(kind))
        try:
            outcome = (send or delivery.send_email)(prepared.content.subject, prepared.content.html, emails)
        except Exception as exc:  # noqa: BLE001 - the transport must never take the check down
            logger.exception("fleet mail: the transport raised (client=%s mail=%s)", key, kind)
            outcome = delivery.DeliveryResult(False, type(exc).__name__)
        if outcome.ok:
            result.status = STATUS_OK
        elif getattr(outcome, "unknown", False):
            # The transport did not answer in time: the mail may have gone out. Recorded, never re-sent.
            result.status, result.detail = STATUS_UNKNOWN, outcome.reason
        else:
            result.status, result.detail = STATUS_FAILED, outcome.reason
    except FleetMailStopped as exc:
        result.status, result.detail = STATUS_GATED, exc.reason
    except Exception as exc:  # noqa: BLE001 - a scheduler thread must survive anything
        logger.exception("fleet mail: the check crashed (client=%s mail=%s date=%s)", key, kind, send_date)
        result.status, result.detail = STATUS_FAILED, type(exc).__name__

    reference = prepared.reference if prepared else None
    store.finish(
        kind, key, send_date, result.status, detail=result.detail,
        reference_day=result.reference_day, baseline_day=result.baseline_day,
        run=reference.run if reference else None,
        baseline_run=prepared.baseline.run if prepared and prepared.baseline else None,
        published_at=reference.published_at if reference else None,
        source_freshness=reference.source_freshness if reference else None,
        evidence_as_of=reference.evidence_as_of if reference else None,
        critical=prepared.critical if prepared else None,
        without_evidence=prepared.without_evidence if prepared else None,
        baseline_source=prepared.baseline_source if prepared else None,
        baseline_drift=prepared.baseline_drift if prepared else None,
        # What the Monday mail showed: Thursday's baseline (only a mail that went out is ever read back).
        snapshot=(fh.snapshot_of(reference) if reference and kind == KIND_CRITICAL and result.status == STATUS_OK else None),
        sent_at=datetime.now().astimezone().isoformat() if result.status == STATUS_OK else None,
    )
    _log(result, prepared)
    return result

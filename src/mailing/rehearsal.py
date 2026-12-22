"""Mail rehearsal: one production run that sends every mail once to a fixed list of Coddi addresses.

What it is for: checking, in production and with real data, that each mail is built and delivered (partitioner gate,
data, templates, Lambda) without touching the real sends. Each rollout phase can be rehearsed the same way.

How it runs
    ``MAILING_REHEARSAL_AT``          local Chile date and time of the run, e.g. ``2026-12-29T11:00``. Unset = off.
    ``MAILING_REHEARSAL_RECIPIENTS``  comma-separated addresses; every one must be a Coddi address (``@coddi.ai``).
    The mail scheduler starts it once, inside ``[at, at + grace)`` (no catch-up, as for every mail), in the process
    that hosts the schedulers, in production only. ``scripts/mailing_rehearsal.py --now`` runs it by hand.

What it sends (each with ``[PRUEBA]`` in front of the subject)
    * the weekly summary of every configured client (disabled ones included, marked as such);
    * the two fleet mails of every fleet client (critical from the last Monday, evolution from the last Thursday);
    * the high-severity mail of its newest high-severity alert;
    * the per-alert mail of its newest alert;
    * a final report to the same list: per mail, the gate decision, the outcome and the reason.

What it never does
    * Send to anyone else: the transport itself refuses any recipient outside the list (``delivery.restricted_to``).
    * Write what the real mails read: no weekly claim, no per-alert or high-severity record, no fleet record, no
      "Seguimiento de alertas" delivery. Its only record is its own claim (service ``rehearsal``).
    * Send from data the real mail would not use: when the partitioner gate stops a mail, it is not built.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Callable, List, Optional

from src.utils.logger import get_logger

from . import config, config_store, delivery, periods, state_store

logger = get_logger(__name__)

SERVICE = "rehearsal"
CLIENT_ALL = "all"
ENV_AT = "MAILING_REHEARSAL_AT"
ENV_RECIPIENTS = "MAILING_REHEARSAL_RECIPIENTS"
ALLOWED_DOMAIN = "coddi.ai"
MAX_RECIPIENTS = 5
SUBJECT_PREFIX = "[PRUEBA] "

STATUS_SENT, STATUS_FAILED, STATUS_UNKNOWN = "sent", "failed", "unknown"
STATUS_GATED, STATUS_STOPPED, STATUS_SKIPPED = "gated", "stopped", "skipped"

_EMAIL = re.compile(r"^[^@\s,;]+@([^@\s,;]+)$")


class RehearsalConfigError(ValueError):
    pass


@dataclass
class Item:
    mail: str
    client: str
    status: str
    detail: str = ""
    subject: str = ""
    notes: List[str] = field(default_factory=list)


@dataclass
class Result:
    slot: str
    started_at: str
    items: List[Item] = field(default_factory=list)
    finished_at: Optional[str] = None
    report_status: Optional[str] = None

    def counts(self) -> dict:
        out: dict = {}
        for item in self.items:
            out[item.status] = out.get(item.status, 0) + 1
        return out


# --------------------------------------------------------------------------- configuration


def recipients() -> List[str]:
    """The validated list. Raises :class:`RehearsalConfigError`: empty, too long, malformed or not a Coddi address."""
    raw = config.get_env(ENV_RECIPIENTS, "") or ""
    emails, seen = [], set()
    for part in re.split(r"[,;\s]+", raw):
        email = part.strip()
        if not email:
            continue
        match = _EMAIL.match(email)
        if not match:
            raise RehearsalConfigError(f"{ENV_RECIPIENTS}: an entry is not an e-mail address")
        if match.group(1).lower() != ALLOWED_DOMAIN:
            raise RehearsalConfigError(f"{ENV_RECIPIENTS}: only @{ALLOWED_DOMAIN} addresses are allowed")
        if email.lower() not in seen:
            seen.add(email.lower())
            emails.append(email)
    if not emails:
        raise RehearsalConfigError(f"{ENV_RECIPIENTS} is empty")
    if len(emails) > MAX_RECIPIENTS:
        raise RehearsalConfigError(f"{ENV_RECIPIENTS}: at most {MAX_RECIPIENTS} addresses")
    return emails


def scheduled_at() -> Optional[datetime]:
    """``MAILING_REHEARSAL_AT`` as an aware Chile datetime, or None when unset. Raises on a malformed value."""
    raw = (config.get_env(ENV_AT, "") or "").strip()
    if not raw:
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise RehearsalConfigError(f"{ENV_AT} must look like 2026-12-29T11:00") from exc
    tz = periods.chile_tz()
    return moment.replace(tzinfo=tz) if moment.tzinfo is None else moment.astimezone(tz)


def slot_key(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H%M")


def due(now: datetime) -> Optional[datetime]:
    """The configured moment when ``now`` is inside its window, else None. A bad configuration logs and gives None."""
    try:
        moment = scheduled_at()
    except RehearsalConfigError as exc:
        logger.error("mail rehearsal: not run, %s", exc)
        return None
    if moment is None:
        return None
    if moment <= now < moment + timedelta(minutes=config_store.grace_minutes()):
        return moment
    return None


def allowed_here() -> Optional[str]:
    """Why a rehearsal must not send from this machine, or None. Production, or the dry-run transport anywhere."""
    if config.is_production() or config.dry_run_transport():
        return None
    return "the environment is not production (set MAILING_TRANSPORT=dry-run to try it elsewhere)"


# --------------------------------------------------------------------------- claim


def _claim_path(slot: str) -> Path:
    return config.get_state_dir() / SERVICE / f"{slot}.json"


def claim(slot: str) -> bool:
    """Exactly one process runs a given rehearsal slot (its own file, and the store when the switches say so)."""
    path = _claim_path(slot)

    def file_claim() -> bool:
        import os

        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"slot": slot, "status": "claimed", "host": config.get_hostname()}, handle)
        return True

    return state_store.coordinate_claim(SERVICE, CLIENT_ALL, slot, file_claim, {"kind": SERVICE})


def _finish(result: Result) -> None:
    summary = {"slot": result.slot, "status": "done", "started_at": result.started_at, "finished_at": result.finished_at,
               "counts": result.counts(), "report": result.report_status,
               "items": [{k: v for k, v in asdict(item).items() if k != "subject"} for item in result.items]}

    def file_finish() -> None:
        _claim_path(result.slot).write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    state_store.coordinate_finish(SERVICE, CLIENT_ALL, result.slot, "done", file_finish,
                                  counts=summary["counts"], report=result.report_status)


# --------------------------------------------------------------------------- one mail


def _send(item: Item, subject: str, html: str, emails: List[str]) -> Item:
    item.subject = SUBJECT_PREFIX + subject
    outcome = delivery.send_email(item.subject, html, emails)
    if outcome.ok:
        item.status = STATUS_SENT
    elif getattr(outcome, "outcome", None) == delivery.OUTCOME_UNKNOWN:
        item.status, item.detail = STATUS_UNKNOWN, outcome.reason or "no answer from the transport"
    else:
        item.status, item.detail = STATUS_FAILED, outcome.reason or "rejected"
    return item


def _gate(client: str, now: datetime) -> Optional[str]:
    from src.data import partition_scheduler

    return partition_scheduler.partition_run_problem(client, now.date(), now.time().replace(microsecond=0),
                                                     service=SERVICE)


def _last_weekday(today: date, weekday: int) -> date:
    return today - timedelta(days=(today.weekday() - weekday) % 7)


def rehearse_weekly(client: str, now: datetime, emails: List[str]) -> Item:
    from . import service

    item = Item("weekly_summary", client, STATUS_SKIPPED)
    schedule = config_store.weekly_schedule(client, include_disabled=True)
    if schedule is None:
        item.detail = "no schedule"
        return item
    if not schedule.get("enabled", True) or config_store.weekly_schedule(client) is None:
        item.notes.append("disabled: the real summary is not sent")
    if client in config.MAILING_PARTITION_DEPENDENCY:
        problem = _gate(client, now)
        if problem:
            item.status, item.detail = STATUS_GATED, problem
            return item
    if config_store.require_alerts(client):
        problem = service.alerts_generated_problem(client, now.date())
        if problem:
            item.notes.append(f"the real summary would be skipped: {problem}")
    content = service._build_report(client, schedule, now.date())
    return _send(item, content.subject, content.html, emails)


def rehearse_fleet(client: str, kind: str, now: datetime, emails: List[str]) -> Item:
    from . import fleet_history_job

    item = Item(kind, client, STATUS_SKIPPED)
    weekday = 0 if kind == fleet_history_job.KIND_CRITICAL else 3   # Monday / Thursday, the real send days
    send_date = _last_weekday(now.date(), weekday)
    item.notes.append(f"built as on {send_date.isoformat()}")
    try:
        prepared = fleet_history_job.prepare(client, kind, send_date)
    except fleet_history_job.FleetMailStopped as exc:
        item.status, item.detail = STATUS_STOPPED, str(exc)
        return item
    return _send(item, prepared.content.subject, prepared.content.html, emails)


def rehearse_high_severity(client: str, now: datetime, emails: List[str]) -> Item:
    import pandas as pd

    from src.alerts_display.rows import prepare_alert_rows
    from src.i18n import forced_language

    from . import high_severity_alert as hs

    item = Item("high_severity", client, STATUS_SKIPPED)
    problem = _gate(client, now)
    if problem:
        item.status, item.detail = STATUS_GATED, problem
        return item
    rows = hs.high_rows(hs.mailable(client, hs.load_alerts(client)))
    if rows.empty:
        item.detail = "no high-severity alert to show"
        return item
    if "Timestamp" in rows.columns:
        rows = rows.assign(_order=pd.to_datetime(rows["Timestamp"], errors="coerce")).sort_values("_order")
    newest = rows.tail(1)
    with forced_language("es"):
        prepared = prepare_alert_rows(newest)
    alert = hs.alert_from_row(prepared.iloc[0])
    item.notes.append(f"alert {alert.fusion_id}")
    content = hs.build_content(client, alert, hs.alert_url(alert.fusion_id))
    return _send(item, content.subject, content.html, emails)


def rehearse_per_alert(client: str, now: datetime, emails: List[str]) -> Item:
    from src.data import unit_filter

    from . import per_alert_context, per_alert_engine as engine
    from .per_alert_mail import build_mail

    item = Item("per_alert", client, STATUS_SKIPPED)
    problem = _gate(client, now)
    if problem:
        item.status, item.detail = STATUS_GATED, problem
        return item
    index = engine.creation_times(engine.read_index(client))
    index = index[index["FusionID"] != ""]
    if "UnitId" in index.columns:
        index = index[index["UnitId"].map(lambda unit: unit_filter.is_unit_visible(client, unit, for_mail=True))]
    known = index[index["creation"].map(lambda value: value is not None)]
    if known.empty:
        item.notes.append("no alert has a creation time: the newest week's last alert is used")
        known = index.sort_values("week") if "week" in index.columns else index
    else:
        known = known.assign(_order=known["creation"].map(lambda value: value.timestamp())).sort_values("_order")
    if known.empty:
        item.detail = "no alert to show"
        return item
    pick = known.iloc[-1]
    rows = engine.read_rows(client, [pick["FusionID"]], [pick["week"]] if "week" in known.columns else [])
    if rows.empty:
        item.detail = f"alert {pick['FusionID']} not found in its week"
        return item
    prepared = per_alert_context.enrich(client, rows)
    context = per_alert_context.build_context(client, prepared.iloc[0], alert_id=pick["FusionID"],
                                              creation_time=pick["creation"], creation_basis=pick["basis"],
                                              check_time=now)
    item.notes.append(f"alert {pick['FusionID']}")
    content = build_mail(context)
    return _send(item, content.subject, content.html, emails)


# --------------------------------------------------------------------------- the run


def _safely(item_factory: Callable[[], Item], mail: str, client: str) -> Item:
    try:
        return item_factory()
    except Exception as exc:  # noqa: BLE001 - one mail failing never stops the others
        logger.exception("mail rehearsal: %s of %s could not be built", mail, client)
        return Item(mail, client, STATUS_FAILED, f"could not be built ({type(exc).__name__}: {exc})"[:300])


def plan() -> List[tuple]:
    """``(mail, client)`` pairs a rehearsal covers, from the effective configuration."""
    pairs = [("weekly_summary", c) for c in sorted(config_store.weekly_schedules(include_disabled=True))]
    for client in sorted(config_store.fleet_clients()):
        pairs += [("fleet_critical", client), ("fleet_evolution", client)]
    pairs += [("high_severity", c) for c in sorted(set(config.HIGH_SEVERITY_ALERT_CLIENTS)) if config.high_severity_enabled(c)]
    pairs += [("per_alert", c) for c in sorted(config_store.per_alert_clients())]
    return pairs


def _builder(mail: str, client: str, now: datetime, emails: List[str]) -> Callable[[], Item]:
    if mail == "weekly_summary":
        return lambda: rehearse_weekly(client, now, emails)
    if mail.startswith("fleet_"):
        return lambda: rehearse_fleet(client, mail, now, emails)   # the mail name is the fleet kind
    if mail == "high_severity":
        return lambda: rehearse_high_severity(client, now, emails)
    return lambda: rehearse_per_alert(client, now, emails)


STATUS_LABELS = {STATUS_SENT: "Enviado", STATUS_FAILED: "Falló", STATUS_UNKNOWN: "Resultado desconocido",
                 STATUS_GATED: "Detenido por el control del particionador", STATUS_STOPPED: "Detenido por la regla de datos",
                 STATUS_SKIPPED: "Omitido"}


def report_html(result: Result) -> str:
    rows = "".join(
        "<tr>" + "".join(f'<td style="border:1px solid #cbd5e1;padding:6px;">{escape(str(v))}</td>' for v in (
            item.mail, item.client, STATUS_LABELS.get(item.status, item.status), item.detail,
            "; ".join(item.notes), item.subject)) + "</tr>"
        for item in result.items)
    head = "".join(f'<th style="border:1px solid #cbd5e1;padding:6px;background:#f1f5f9;text-align:left;">{h}</th>'
                   for h in ("Correo", "Cliente", "Resultado", "Motivo", "Notas", "Asunto"))
    counts = ", ".join(f"{STATUS_LABELS.get(k, k)}: {v}" for k, v in sorted(result.counts().items()))
    return ('<!DOCTYPE html><html lang="es"><body style="font-family:Arial,sans-serif;font-size:13px;color:#0f172a;">'
            f"<h2>Ensayo de correos {escape(result.slot)}</h2>"
            f"<p>Entorno: {escape(config.environment_name())} · transporte: "
            f"{'dry-run' if config.dry_run_transport() else 'lambda'} · {escape(counts)}</p>"
            f'<table style="border-collapse:collapse;">{head}{rows}</table>'
            "<p>Ninguno de estos correos cambia los envíos reales: no se registran como enviados ni como avisados.</p>"
            "</body></html>")


def run(moment: datetime, *, now: Optional[datetime] = None, slot: Optional[str] = None) -> Optional[Result]:
    """Claim the slot and rehearse every mail. None when this process does not own the slot or must not send."""
    reason = allowed_here()
    if reason:
        logger.error("mail rehearsal: not run, %s", reason)
        return None
    try:
        emails = recipients()
    except RehearsalConfigError as exc:
        logger.error("mail rehearsal: not run, %s", exc)
        return None
    slot = slot or slot_key(moment)
    if not claim(slot):
        logger.info("mail rehearsal %s: already claimed, nothing to do", slot)
        return None
    now = now or periods.now_local()
    result = Result(slot, datetime.now().astimezone().isoformat())
    logger.warning("mail rehearsal %s: started (%d recipient(s), transport=%s)", slot, len(emails),
                   "dry-run" if config.dry_run_transport() else "lambda")
    from . import data_sync

    data_sync.sync_before_send(now.date(), key=(now.date(), SERVICE, slot))  # what the real sends do; a failure only logs
    with delivery.restricted_to(emails):
        for mail, client in plan():
            item = _safely(_builder(mail, client, now, emails), mail, client)
            result.items.append(item)
            logger.info("mail rehearsal %s | mail=%s client=%s | status=%s detail=%s notes=%s", slot, item.mail,
                        item.client, item.status, item.detail or "-", "; ".join(item.notes) or "-")
        outcome = delivery.send_email(f"{SUBJECT_PREFIX}Ensayo de correos {slot}: resultado", report_html(result), emails)
        result.report_status = STATUS_SENT if outcome.ok else (outcome.reason or STATUS_FAILED)
    result.finished_at = datetime.now().astimezone().isoformat()
    _finish(result)
    logger.warning("mail rehearsal %s: finished %s (report: %s)", slot, result.counts(), result.report_status)
    return result

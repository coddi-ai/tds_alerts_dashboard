"""
One e-mail per alert whose ``severity`` is ``high`` (requirement of 2026-12-09, "EMIN: one e-mail per high-severity alert").

A second alert-based mail next to the weekly summary (``alert_summary.py``, which this module never touches): after
every partitioner run the dashboard looks at the client's alerts, and each high-severity alert it has not handled
before is mailed on its own, telling the client which unit raised it and asking them to check it.

The pieces, from the clock to the inbox
    :func:`due_checks`          which ``(client, date, slot)`` checks are due right now (08:30, 12:30, 16:30, 20:30)
    :func:`run_check`           one check: claim the slot, gate on the partitioner run, refresh from S3, read the
                                alerts, baseline on first activation, send one e-mail per pending alert
    :func:`select_pending`      which alerts are mailed (pure: a frame and the handled list in, rows out)
    :func:`build_content`       the e-mail of one alert (pure: no I/O)
    ``high_severity_store``     the persistent handled list that makes "never twice" true

Who decides what
    * WHEN: the mailing scheduler (``scheduler.py``) calls :func:`due_checks`; the persisted slot marker
      (``state.claim``) decides which worker runs it, so a restart or a second machine cannot run a slot twice.
    * WHETHER the data may be trusted: the same gate as the weekly summary (``service.partition_dependency_problem``
      -> ``partition_scheduler.partition_run_problem``): the newest partitioner run scheduled at or before the check
      must be ``ok`` and have found the client complete. If not, nothing is sent and the reason is an error in the
      log. The alerts stay pending; the next check picks them up. There is no other retry.
    * WHICH alerts: ``severity`` matches ``high`` (ignoring case, accents and spaces) AND the ``FusionID`` is not in the
      client's handled list. The alert's date plays no part (a late alert with an old date is mailed like any other)
      and the severity is read from the current data in every check, as published, never recalculated.
    * WHETHER it was sent: only the mail transport's acceptance records an alert as ``sent``.

Production only: :func:`run_check` refuses to run anywhere else, so no development machine can mail real people.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time as day_time, timedelta
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from urllib.parse import quote

import jinja2
import pandas as pd
from markupsafe import Markup, escape

from src.i18n import forced_language, t
from src.utils.date_utils import to_local_naive
from src.utils.logger import get_logger

from . import config, config_store, data_sync, delivery, periods, recipients, state
from . import high_severity_store as store
from .report import ReportContent

logger = get_logger(__name__)

TEMPLATE_DIR = Path(__file__).parent / "templates"
TEMPLATE = "high_severity_alert.html"

KIND_PREFIX = "high_severity_"  # + HHMM of the partitioner slot: one marker per client, date and slot

STATUS_OK = "ok"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"

SEVERITY_CHIP = "#d62839"          # the "Alta" chip (the e-mail's own wording) (white text, 4.9:1)
LIGHT_GREY_DOT = "#d0d5db"         # a system with no fixed colour, or no system: the Alertas page's own grey
ALERTS_PAGE_PATH = "/monitoring/alerts"  # dashboard/pages/monitoring_alerts.py; `?alert=<FusionID>` opens Vista Detallada
_SUPPORT_TOKEN = "SUPPORTADDRESSTOKEN"
_NO_SYSTEM_STORED = {"", "desconocido"}  # the loader fills a missing `sistema` with "Desconocido"

_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=jinja2.select_autoescape(["html"]),  # every value from the data is escaped
    undefined=jinja2.StrictUndefined,
)


# ---------------------------------------------------------------------------
# Which alerts
# ---------------------------------------------------------------------------

def fold(value) -> str:
    """Case-, accent- and space-insensitive form of a text (``" ALTA "`` and ``"álta"`` fold alike)."""
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return ""
    text = unicodedata.normalize("NFKD", str(value).strip().casefold())
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


def is_high(value) -> bool:
    """Is this ``severity`` the one that triggers an e-mail? Any other value, or an empty one, never does."""
    return fold(value) == config.HIGH_SEVERITY_VALUE


class SeverityColumnMissing(RuntimeError):
    """The client's alerts have no ``severity`` column: the feature cannot work on this data."""


def high_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """The rows of ``frame`` that are high severity and have a usable ``FusionID`` (the first of each id).

    Raises :class:`SeverityColumnMissing` when the column is not there: that is a problem to report, not "no alerts".
    """
    column = config.HIGH_SEVERITY_COLUMN
    if frame is None or column not in frame.columns:
        raise SeverityColumnMissing(f"the alerts have no '{column}' column")
    if "FusionID" not in frame.columns:
        raise SeverityColumnMissing("the alerts have no 'FusionID' column")
    rows = frame[frame[column].map(is_high)].copy()
    ids = rows["FusionID"].map(lambda value: "" if pd.isna(value) else str(value).strip())
    blank = int((ids == "").sum())
    if blank:
        logger.warning("high-severity alerts: %d high-severity alert(s) without a FusionID cannot be mailed", blank)
    rows["FusionID"] = ids
    rows = rows[ids != ""]
    return rows.drop_duplicates("FusionID", keep="first")


def select_pending(frame: pd.DataFrame, handled: frozenset) -> pd.DataFrame:
    """High-severity alerts whose ``FusionID`` is not handled yet, oldest first (the date is only the order)."""
    rows = high_rows(frame)
    rows = rows[~rows["FusionID"].isin(handled)]
    if "Timestamp" in rows.columns:
        rows = rows.sort_values("Timestamp", kind="stable", na_position="last")
    return rows


# ---------------------------------------------------------------------------
# The e-mail of one alert
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HighSeverityAlert:
    """What the e-mail needs from one alert, already as the Alertas page shows it."""

    fusion_id: str
    unit: str
    system_stored: str = ""          # `sistema` as stored ("" = none); the dot colour is looked up from it
    system_label: str = ""           # the system as the Alertas page names it ("" = none)
    event: str = ""                  # the trigger as the page shows it ("" = none)
    observed: Optional[datetime] = None  # naive wall-clock time in America/Santiago
    diagnosis: str = ""              # `mensaje_ia` as published ("" = none)


def _text(value) -> str:
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return ""
    return str(value).strip()


def _one_line(value: str) -> str:
    """A value that goes into the subject: one line, no control characters."""
    return " ".join(str(value).split())


def alert_from_row(row: pd.Series) -> HighSeverityAlert:
    """The alert of a PREPARED row (`prepare_alert_rows`): the very labels the Alertas page shows."""
    from src.alerts_display.systems import NO_SIGNAL_KEY

    stored = _text(row.get("sistema"))
    has_system = fold(stored) not in _NO_SYSTEM_STORED
    has_event = _text(row.get("signal_key")) not in ("", NO_SIGNAL_KEY)
    stamp = row.get("Timestamp")
    observed = None
    if stamp is not None and not pd.isna(stamp):
        observed = to_local_naive(pd.Timestamp(stamp)).to_pydatetime()
    return HighSeverityAlert(
        fusion_id=str(row["FusionID"]).strip(),
        unit=_one_line(_text(row.get("UnitId"))),
        system_stored=stored if has_system else "",
        system_label=_one_line(_text(row.get("system_display")) or stored) if has_system else "",
        event=_one_line(_text(row.get("signal_display"))) if has_event else "",
        observed=observed,
        diagnosis=_text(row.get("mensaje_ia")),
    )


def alert_url(fusion_id: str) -> Optional[str]:
    """Monitoreo > Alertas > Vista Detallada with this alert selected (the page's own `?alert=` deep link)."""
    base = config.DASHBOARD_URL
    if not base:
        return None
    return f"{base.rstrip('/')}{ALERTS_PAGE_PATH}?alert={quote(fusion_id, safe='')}"


def _system_dot(alert: HighSeverityAlert) -> str:
    if not alert.system_label:
        return LIGHT_GREY_DOT
    from src.alerts_display.systems import system_color  # logs a system that has no fixed colour

    return system_color(alert.system_stored or alert.system_label)


def _diagnosis_html(text: str) -> Markup:
    """The message as published (not re-cased, not shortened): escaped, with its line breaks kept."""
    return Markup("<br>").join(escape(line) for line in text.splitlines()) if text else Markup("")


def _footer_html(client_label: str) -> Markup:
    text = str(escape(t("high_severity_mail.footer", client=client_label, support=_SUPPORT_TOKEN)))
    address = config.HIGH_SEVERITY_SUPPORT_EMAIL
    link = (
        f'<a href="mailto:{escape(address)}" style="color:#1d4ed8;text-decoration:underline;">{escape(address)}</a>'
    )
    return Markup(text.replace(_SUPPORT_TOKEN, link))


def build_content(client: str, alert: HighSeverityAlert, button_url: Optional[str] = None) -> ReportContent:
    """Subject and HTML of the e-mail of one alert, in Spanish (EMIN's language, whatever the machine's). Pure."""
    with forced_language("es"):
        label = config.client_display_name(client)
        observed = alert.observed
        when_date = observed.strftime("%d-%m-%Y") if observed else ""
        when_time = observed.strftime("%H:%M") if observed else ""
        when = f"{when_date} {when_time}".strip()

        if alert.system_label:
            subject = t("high_severity_mail.subject", client=label, unit=alert.unit, system=alert.system_label)
        else:
            subject = t("high_severity_mail.subject_no_system", client=label, unit=alert.unit)
        if alert.event and when:
            preview = t("high_severity_mail.preview", event=alert.event, when=when)
        elif when:
            preview = t("high_severity_mail.preview_no_event", when=when)
        elif alert.event:
            preview = t("high_severity_mail.preview_no_date", event=alert.event)
        else:
            preview = t("high_severity_mail.preview_bare")

        rows = [
            {"label": t("high_severity_mail.row_unit"), "value": alert.unit, "chip": None, "dot": None},
            {"label": t("high_severity_mail.row_severity"), "value": t("high_severity_mail.severity_high"),
             "chip": SEVERITY_CHIP, "dot": None},
            {"label": t("high_severity_mail.row_system"),
             "value": alert.system_label or t("high_severity_mail.no_system"), "chip": None, "dot": _system_dot(alert)},
            {"label": t("high_severity_mail.row_event"),
             "value": alert.event or t("high_severity_mail.no_event"), "chip": None, "dot": None},
            {"label": t("high_severity_mail.row_observed"),
             "value": when or t("high_severity_mail.unavailable"), "chip": None, "dot": None},
        ]
        context = {
            "subject": subject,
            "preview": preview,
            "header_label": t("high_severity_mail.header_label", client=label).upper(),
            "headline": t("high_severity_mail.headline", unit=alert.unit),
            "subtitle": (t("high_severity_mail.subtitle", date=when_date, time=when_time) if observed
                         else t("high_severity_mail.subtitle_no_date")),
            "intro": t("high_severity_mail.intro"),
            "rows": rows,
            "diagnosis_title": t("high_severity_mail.diagnosis_title"),
            "diagnosis": _diagnosis_html(alert.diagnosis) or t("high_severity_mail.unavailable"),
            "ai_note": t("high_severity_mail.ai_note") if alert.diagnosis else "",
            "button_url": button_url,
            "button_label": t("high_severity_mail.button"),
            "footer": _footer_html(label),
        }
    html = _env.get_template(TEMPLATE).render(**context)
    meta = {"report": "high_severity_alert", "client": config.normalize_client(client), "fusion_id": alert.fusion_id,
            "unit": alert.unit}
    return ReportContent(subject=subject, html=html, meta=meta)


# ---------------------------------------------------------------------------
# One check
# ---------------------------------------------------------------------------

@dataclass
class CheckResult:
    client: str
    day: date
    slot: day_time
    status: str = STATUS_OK          # ok | failed | skipped
    pending: int = 0
    sent: int = 0
    failed: int = 0
    unknown: int = 0                 # sends whose outcome the transport did not confirm (never retried)
    baseline: int = 0
    detail: Optional[str] = None


def marker_kind(slot: day_time) -> str:
    return f"{KIND_PREFIX}{slot.strftime('%H%M')}"


def check_moment(day: date, slot: day_time) -> datetime:
    """The wall-clock instant (Chile) of the check that follows the partitioner ``slot`` of ``day``."""
    return datetime.combine(day, slot, tzinfo=periods.chile_tz()) + timedelta(
        minutes=config.HIGH_SEVERITY_CHECK_OFFSET_MINUTES
    )


def due_checks(now: datetime, grace_minutes: Optional[int] = None) -> List[Tuple[str, date, day_time]]:
    """The ``(client, date, slot)`` checks due right now: from the check moment until ``grace_minutes`` later
    (absorbs scheduler jitter and a quick restart; a longer outage is a missed check, the next one catches up)."""
    from src.data import partition_scheduler  # imported here: the data layer imports this package's config

    grace = timedelta(minutes=config_store.grace_minutes() if grace_minutes is None else grace_minutes)
    local = now.astimezone(periods.chile_tz())
    day = local.date()
    due: List[Tuple[str, date, day_time]] = []
    for client in config_store.per_alert_clients():
        for slot in partition_scheduler.load_settings().times:
            start = check_moment(day, slot)
            if start <= local < start + grace:
                due.append((client, day, slot))
    return due


def partition_gate(client: str, day: date, slot: day_time) -> Optional[str]:
    """Why this check must not read the alerts, or None: the SAME rule as the weekly summary (the newest partitioner
    run scheduled at or before the check time must be ok and have found the client complete)."""
    from src.data import partition_scheduler

    return partition_scheduler.partition_run_problem(client, day, check_moment(day, slot).time(), service="high_severity")


def _partition_run_label(day: date, slot: day_time) -> str:
    from src.data import partition_scheduler

    used = partition_scheduler.latest_slot_before(check_moment(day, slot).time())
    if used is None:
        return "none"
    run = partition_scheduler.read(partition_scheduler.slot_job(used), day) or {}
    return f"{partition_scheduler.slot_job(used)} status={run.get('status', 'not found')} finished_at={run.get('finished_at', '-')}"


def load_alerts(client: str) -> pd.DataFrame:
    """The client's whole alert history through the loaders the Alertas page uses (the partitions).

    Whole history on purpose: eligibility does not depend on the alert's date, so a late alert with an old date is
    found, and the first activation needs every alert already high-severity to baseline it.
    """
    from .alerts_v1 import client_has_alert_partitions, load_alerts_for_scope  # V1 always (Spec 1, change 4)

    with forced_language("es"):
        frame = load_alerts_for_scope(client, purpose="high-severity mail")
    if frame is None or frame.empty:
        # An empty frame is also what a client without partitions returns: that is "unavailable", not "no alerts".
        if not client_has_alert_partitions(client):
            raise RuntimeError("the client has no alert partitions")
        return pd.DataFrame()
    return frame


def mailable(client: str, rows: pd.DataFrame) -> pd.DataFrame:
    """Drop the alerts of units an e-mail of this client may not mention (the temporary unit filter, as the weekly
    summary does). Everything else is left as it is."""
    from src.data import unit_filter

    if rows.empty or not unit_filter.is_restricted(client, for_mail=True):
        return rows
    keep = rows["UnitId"].map(lambda unit: unit_filter.is_unit_visible(client, unit, for_mail=True))
    if int((~keep).sum()):
        logger.info("high-severity alerts: unit filter applied (client=%s): %d alert(s) not mailed", client, int((~keep).sum()))
    return rows[keep]


def _record_followup(client: str, alert: HighSeverityAlert) -> None:
    """Log that this alert went out by e-mail, for "Seguimiento de alertas" (never fails or delays the e-mail)."""
    try:
        from src.data import alert_followup_store

        alert_followup_store.record_delivery(
            client, kind="scheduled", report="high_severity", items=[{"unit": alert.unit, "alert_ids": [alert.fusion_id]}],
        )
    except Exception:  # noqa: BLE001
        logger.exception("high-severity alerts: could not log the delivery for the alert follow-up (client=%s)", client)


def _send_pending(client: str, pending: pd.DataFrame, result: CheckResult, send: Callable) -> None:
    """One e-mail per pending alert. A failure on one alert never stops the others."""
    from src.alerts_display.rows import prepare_alert_rows

    emails = recipients.scheduled_emails(client, service=recipients.SERVICE_PER_ALERT)
    with forced_language("es"):
        prepared = prepare_alert_rows(pending)
    for _, row in prepared.iterrows():
        fusion_id = str(row["FusionID"]).strip()
        try:
            alert = alert_from_row(row)
            url = alert_url(fusion_id)
            if not url:
                logger.warning("high-severity alerts: DASHBOARD_URL is not set; the e-mail goes without the button")
            content = build_content(client, alert, url)
        except Exception:  # noqa: BLE001 - one alert that cannot be built must not stop the rest
            logger.exception("high-severity alerts: could not build the e-mail (client=%s FusionID=%s)", client, fusion_id)
            result.failed += 1
            continue
        try:
            if not store.begin_send(client, fusion_id):
                result.pending -= 1  # another worker took it between the read and now
                continue
        except store.StoreError as exc:
            logger.error("high-severity alerts: the handled list is unusable, stopping (client=%s): %s", client, exc)
            result.failed += 1
            result.detail = f"handled list: {exc}"
            return
        try:
            outcome = send(content.subject, content.html, emails)
        except Exception as exc:  # noqa: BLE001 - the transport must never take the check down
            logger.exception("high-severity alerts: the transport raised (client=%s FusionID=%s)", client, fusion_id)
            outcome = delivery.DeliveryResult(False, type(exc).__name__)
        if getattr(outcome, "unknown", False):
            # The transport did not answer in time: the mail may have gone out. The entry stays `sending`, which
            # keeps it from being mailed again; a person checks the inbox (Spec 1, change 3).
            result.unknown += 1
            store.mark_unknown(client, fusion_id)
            logger.error(
                "high-severity alerts: outcome UNKNOWN, not retried (client=%s FusionID=%s unit=%s): %s",
                client, fusion_id, alert.unit, outcome.reason,
            )
            continue
        if not outcome.ok:
            store.release(client, fusion_id)  # pending again for the next check
            result.failed += 1
            logger.error(
                "high-severity alerts: NOT SENT, stays pending (client=%s FusionID=%s unit=%s): %s",
                client, fusion_id, alert.unit, outcome.reason,
            )
            continue
        try:
            store.mark_sent(client, fusion_id)
        except store.StoreError as exc:
            # The message went out; the entry stays `sending`, which still keeps it from being mailed again.
            logger.error("high-severity alerts: SENT but not recorded (client=%s FusionID=%s): %s", client, fusion_id, exc)
        result.sent += 1
        _record_followup(client, alert)
        logger.info(
            "high-severity alerts: sent (client=%s FusionID=%s unit=%s subject=%r recipients=%s)",
            client, fusion_id, alert.unit, content.subject, emails,
        )


def _execute(
    client: str, day: date, slot: day_time, loader: Callable[[str], pd.DataFrame], send: Callable,
) -> CheckResult:
    result = CheckResult(client, day, slot)

    problem = partition_gate(client, day, slot)
    if problem:
        result.status, result.detail = STATUS_FAILED, f"partitioner dependency: {problem}"
        logger.error(
            "high-severity alerts: check NOT RUN, partitioner dependency not met (client=%s date=%s slot=%s): %s",
            client, day, slot.strftime("%H:%M"), problem,
        )
        return result

    data_sync.sync_before_send(day, key=(day, marker_kind(slot)))  # fresh files; a failure only logs

    try:
        frame = loader(client)
    except Exception as exc:  # noqa: BLE001 - fail closed: nothing is recorded or sent on data that cannot be read
        logger.exception("high-severity alerts: could not read the alerts (client=%s)", client)
        result.status, result.detail = STATUS_FAILED, f"alerts unavailable ({type(exc).__name__})"
        return result

    try:
        high = high_rows(frame)
    except SeverityColumnMissing as exc:
        logger.error(
            "high-severity alerts: the feature is on for %s but %s: nothing is sent (an error in every check until it has it)",
            client, exc,
        )
        result.status, result.detail = STATUS_FAILED, str(exc)
        return result

    try:
        if not store.is_activated(client):
            # First activation: what is already there is never mailed. It is recorded only now that the data was
            # read and has the column, so a failed or column-less first check cannot turn the backlog into mail.
            result.baseline = store.activate(client, high["FusionID"])
            logger.info(
                "high-severity alerts: activated for %s: %d existing high-severity alert(s) recorded as baseline, none mailed",
                client, result.baseline,
            )
            return result
        stuck = store.stuck(client)
        if stuck:
            logger.error(
                "high-severity alerts: %d alert(s) of %s are stuck as 'sending' (a process died mid-send); they are NOT mailed "
                "again, check the mail transport log and edit the handled list by hand: %s", len(stuck), client, stuck[:20],
            )
        pending = mailable(client, select_pending(frame, store.handled_ids(client)))
    except store.StoreError as exc:
        logger.error("high-severity alerts: the handled list is unusable (client=%s): %s", client, exc)
        result.status, result.detail = STATUS_FAILED, f"handled list: {exc}"
        return result

    result.pending = len(pending)
    if len(pending):
        _send_pending(client, pending, result, send)
    if result.failed or result.unknown:
        result.status = STATUS_FAILED
    if result.unknown and not result.detail:
        result.detail = f"{result.unknown} e-mail(s) with outcome unknown: check the inbox; never re-sent"
    return result


def run_check(
    client: str,
    day: Optional[date] = None,
    slot: Optional[day_time] = None,
    *,
    loader: Optional[Callable[[str], pd.DataFrame]] = None,
    send: Optional[Callable] = None,
) -> CheckResult:
    """Run one check of ``client`` for the partitioner ``slot`` of ``day``. Never raises.

    ``skipped`` (nothing happened): the feature is off for the client, this is not production, or another worker
    already owns the slot's marker. Otherwise the marker records ``running`` -> ``ok`` / ``failed`` and the log line
    says the client, the slot, the partitioner run used and how many alerts were pending, sent, failed and baselined.
    ``loader`` and ``send`` replace the real readers and transport (tests).
    """
    key = config.normalize_client(client)
    day = day or periods.today_local()
    if slot is None:
        raise ValueError("a check belongs to a partitioner slot")
    result = CheckResult(key, day, slot, status=STATUS_SKIPPED)
    if not config.high_severity_enabled(key):
        return result
    if not config.is_production():
        logger.info("high-severity alerts: not production, nothing is sent (client=%s)", key)
        result.detail = "not production"
        return result
    kind = marker_kind(slot)
    if not state.claim(key, day, kind=kind, initial_status="running"):
        logger.info("high-severity alerts: slot already claimed (client=%s date=%s slot=%s)", key, day, slot.strftime("%H:%M"))
        return result
    try:
        result = _execute(key, day, slot, loader or load_alerts, send or delivery.send_email)
    except Exception as exc:  # noqa: BLE001 - a scheduler thread must survive anything
        logger.exception("high-severity alerts: the check crashed (client=%s date=%s slot=%s)", key, day, slot)
        result = CheckResult(key, day, slot, status=STATUS_FAILED, detail=type(exc).__name__)
    from src.data import partition_scheduler

    decision = partition_scheduler.last_decision("high_severity", key, day)
    state.finish(key, day, result.status, result.detail, kind=kind, sent=result.sent, unknown=result.unknown,
                 pending=result.pending, gate=decision.as_dict() if decision else None)
    log = logger.info if result.status == STATUS_OK else logger.error
    log(
        "high-severity alerts check %s | client=%s slot=%s partition_run=%s pending=%d sent=%d failed=%d unknown=%d baseline=%d%s",
        result.status.upper(), key, slot.strftime("%H:%M"), _safe_run_label(day, slot),
        result.pending, result.sent, result.failed, result.unknown, result.baseline,
        f" detail={result.detail!r}" if result.detail else "",
    )
    return result


def _safe_run_label(day: date, slot: day_time) -> str:
    try:
        return _partition_run_label(day, slot)
    except Exception:  # noqa: BLE001 - a log aid, never a reason to fail
        return "unknown"

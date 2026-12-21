"""
Alert summary report builder (02_alert_summary_email_template.md).

`build_alert_summary(request)` turns a client's alerts inside a period into the email
subject + HTML. The alerts are loaded and prepared with the very same functions the Alertas
page uses (`load_alerts_for_scope`, `prepare_alert_rows`, `filter_prepared_rows`), so counts match
the page for the same client and range. The alerts come from the weekly Parquet partitions (the
weeks the period touches), resolved below the same data root as the dashboard. The email is always in Spanish, whatever language the
requesting admin's browser uses, so the preview equals the scheduled send.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import List, Optional

import jinja2
import pandas as pd

from src.i18n import forced_language
from src.utils.date_utils import to_utc_naive
from src.utils.logger import get_logger

from . import alert_stats as stats
from . import config, periods
from .errors import MailingError
from .report import ALERT_SUMMARY, ReportContent, ReportRequest, register_report_builder

logger = get_logger(__name__)

TEMPLATE_DIR = Path(__file__).parent / "templates"

SOURCE_CHIPS = {  # label -> (background, text)
    "Telemetría": ("#dbeafe", "#1e40af"),
    "Tribología": ("#fef3c7", "#92400e"),
    "Multitécnica": ("#ede9fe", "#5b21b6"),
}
DEFAULT_CHIP = ("#f1f5f9", "#334155")

_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=jinja2.select_autoescape(["html"]),  # every alert text is escaped
    undefined=jinja2.StrictUndefined,
)


# --------------------------------------------------------------------------- data


def system_colors(names: List[str], stored: Optional[dict] = None) -> dict:
    """Bar color per system label: the one fixed color the Alertas page gives that system
    (`dashboard.components.alerts_charts.SYSTEM_COLOR_TABLE`).

    The color is looked up from the system as the alert stores it (`stored` maps a label to its
    stored `sistema` value, as `AlertRecord.system_key` carries it), ignoring case and accents. A
    label without a stored value is looked up as written, which covers the Spanish labels this
    e-mail always uses. A system the table does not list is light grey, as on the page."""
    from dashboard.components.alerts_charts import system_color

    stored = stored or {}
    # An alert without a system is drawn under the "—" row: light grey, nothing to log.
    return {name: system_color(None if name == stats.MISSING else stored.get(name) or name) for name in names}


# Chile is at most 4 h from UTC, so one day of margin around a period would be enough; two also
# covers a daylight-saving change. The exact Chile-day filter below still decides what is kept.
PREFILTER_MARGIN_DAYS = 2


def slice_to_period(alerts: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    """Keep only the raw alerts that CAN fall in `[start, end]` (Chile days), margin included.

    `prepare_alert_rows` parses the AI message and builds display text for every row, which is by
    far the slowest step (about 1 ms per alert). Preparing the whole history to keep one week
    spent seconds on rows that were thrown away one step later; this slices first. It only drops
    rows that the exact date filter would drop anyway, so the result is the same.
    """
    if "Timestamp" not in alerts.columns:
        return alerts
    stamps = to_utc_naive(alerts["Timestamp"])  # the normaliser `prepare_alert_rows` uses (idempotent)
    low = pd.Timestamp(start) - pd.Timedelta(days=PREFILTER_MARGIN_DAYS)
    high = pd.Timestamp(end) + pd.Timedelta(days=PREFILTER_MARGIN_DAYS + 1)
    return alerts[(stamps >= low) & (stamps < high)]


DATA_UNAVAILABLE_MESSAGE = "No se pudieron cargar las alertas del cliente; el resumen no se envió."


@dataclass(frozen=True)
class PeriodLoad:
    """What a successful load of a period produced, with the count left after each step.

    `loaded` = rows of the weekly partitions the period touches (whole weeks); `in_window` = after the
    coarse cut around the period; `records` = after the exact Chile-day filter.
    """

    records: List[stats.AlertRecord]
    loaded: int
    in_window: int


def _data_unavailable(client: str, start: date, end: date, why: str) -> MailingError:
    """The failure of a load, as an error: it must never be mistaken for a period without alerts."""
    logger.error(
        "mailing: alert data UNAVAILABLE, nothing is built (client=%s period=%s..%s): %s", client, start, end, why
    )
    return MailingError(DATA_UNAVAILABLE_MESSAGE, code="data_unavailable")


def load_period_data(client: str, start: date, end: date) -> PeriodLoad:
    """The client's alerts with a Chile date in `[start, end]`, as plain records, with the counts per step.

    Same pipeline as the Alertas page: `load_alerts_for_scope` -> `prepare_alert_rows` ->
    `filter_prepared_rows` (Chile calendar days, both ends inclusive). Only the weekly partitions
    that overlap the period are read, and the raw alerts are sliced to the period before they are
    prepared (see `slice_to_period`).

    Every alert of the client comes back, whatever its unit: this is also what
    `service.alerts_generated_problem` counts to check the alert CREATION ran, which a temporary unit
    filter must not change. What an e-mail may mention is decided by `mailable_records`.

    "No alerts" and "could not load" are different outcomes. A load that works and finds nothing
    returns an empty `PeriodLoad`; a load that fails (an unreadable partition) or that cannot have
    worked (the client has no alert partitions at all: a misspelled client, a missing data root, a
    source that was never built) raises `MailingError(code="data_unavailable")`, so no e-mail is built.
    """
    # Imported here: the dashboard components are heavy and only the builder needs them.
    from dashboard.components.alerts_report import filter_prepared_rows, prepare_alert_rows
    from src.data.loaders import client_has_alert_partitions, load_alerts_for_scope

    try:
        with forced_language("es"):
            alerts = load_alerts_for_scope(client, start_date=start, end_date=end)
            loaded = 0 if alerts is None else len(alerts)
            if alerts is None or alerts.empty:
                # An empty frame is also what a client without partitions returns: tell them apart.
                if not client_has_alert_partitions(client):
                    raise _data_unavailable(client, start, end, "the client has no alert partitions")
                return PeriodLoad([], 0, 0)
            alerts = slice_to_period(alerts, start, end)
            in_window = len(alerts)
            if alerts.empty:
                return PeriodLoad([], loaded, 0)
            frame = filter_prepared_rows(prepare_alert_rows(alerts), start_date=start, end_date=end)
    except MailingError:
        raise
    except Exception as exc:  # noqa: BLE001 - any failure to read or prepare is "data unavailable"
        logger.exception("mailing: loading the alerts failed (client=%s period=%s..%s)", client, start, end)
        raise _data_unavailable(client, start, end, type(exc).__name__) from exc
    if frame.empty:
        return PeriodLoad([], loaded, in_window)

    local = (
        pd.to_datetime(frame["Timestamp"]).dt.tz_localize("UTC").dt.tz_convert(config.MAILING_TIMEZONE)
    )
    records: List[stats.AlertRecord] = []
    for position, (_, row) in enumerate(frame.iterrows()):
        if pd.isna(local.iloc[position]):
            continue
        records.append(stats.AlertRecord(
            unit=str(row["UnitId"]).strip(),
            when=local.iloc[position].to_pydatetime(),
            system=_text(row.get("system_display")),
            component=_text(row.get("component_display")),
            source=_text(row.get("source_display")),
            is_multi=str(row.get("Trigger_type", "")).strip() == "Mixto",
            diagnosis=_text(row.get("diagnosis_display")),
            system_key=_text(row.get("sistema")),
            alert_id=_text(row.get("FusionID")) or _text(row.get("alert_id")),
        ))
    return PeriodLoad(records, loaded, in_window)


def load_period_records(client: str, start: date, end: date) -> List[stats.AlertRecord]:
    """The records of `load_period_data` (see it for what raises)."""
    return load_period_data(client, start, end).records


def _text(value) -> str:
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)):
        return ""
    return str(value).strip()


def mailable_records(client: str, records: List[stats.AlertRecord]) -> List[stats.AlertRecord]:
    """The records an e-mail of this client may mention.

    A client with a temporary unit filter (`config/unit_filter.yaml`, `src/data/unit_filter.py`) keeps
    only the alerts of its approved units. Everything the e-mail shows (totals, affected units, the
    unit ranking, the system split, the featured alerts, the summary sentence) is computed from what
    this returns, so a hidden unit appears nowhere in it: not as an individual alert, not in a digest
    row, not in a count. The summary is ONE e-mail to every recipient of the client (client contacts
    and Coddi alike), which is why the rule asks who the client is and never who receives it.

    Alerts are still created and stored for every unit; only what is mailed is narrowed. A client
    with no filter (or with it switched off) gets `records` back unchanged.
    """
    from src.data import unit_filter

    if not unit_filter.is_restricted(client, for_mail=True):
        return records
    kept = [record for record in records if unit_filter.is_unit_visible(client, record.unit, for_mail=True)]
    logger.info(
        "mailing: unit filter applied (client=%s): %d of %d alert(s) kept for the e-mail",
        client, len(kept), len(records),
    )
    return kept


# --------------------------------------------------------------------------- rendering


def client_display_name(client: str) -> str:
    return config.client_display_name(client)


def _period_texts(period: periods.Period, frequency: str, schedule: dict):
    start, end = periods.format_date(period.start), periods.format_date(period.end)
    if period.days == 1:
        subtitle_period, footer_period = f"Período {start}", f"el {start}"
    else:
        subtitle_period, footer_period = f"Período {start} – {end}", f"entre el {start} y el {end}"
    if frequency == periods.WEEKLY:
        day = periods.WEEKDAY_ES[schedule["weekday"].lower()]
        cadence = f"cada {day}"
    else:
        cadence = "todos los días"
    when = periods.parse_time(schedule["time"]).strftime("%H:%M")
    footer = (
        f"Este resumen se genera automáticamente {cadence} a las {when} (hora de Chile) "
        f"y cubre las alertas registradas {footer_period}."
    )
    return subtitle_period, footer


def _period_caption(period: periods.Period, frequency: str) -> str:
    """The small caption under the total: matches the period, whatever its length."""
    if period.days == 1:
        return "último día" if frequency == periods.DAILY else "1 día"
    if period.days == 7 and period.start.weekday() == 0:
        return "lunes a domingo"
    return f"{period.days} días"


# One-time notice of a correction send (`erratum=True`), approved text. Regular e-mails never carry it.
ERRATUM_NOTICE_TITLE = "FE DE ERRATA:"
ERRATUM_NOTICE_TEXT = (
    "El correo enviado anteriormente con el resumen de alertas fue generado con datos incompletos, "
    "debido a los cambios conversados en la reunión de ayer. Este correo contiene la información "
    "corregida contemplando la flota completa y reemplaza al anterior. Considerar que estas alertas "
    "también serán afectadas por la decisión de disminuir el tamaño de la flota."
)


def render_alert_summary(
    client: str,
    schedule: dict,
    period: periods.Period,
    send_date: date,
    records: List[stats.AlertRecord],
    button_url: Optional[str] = None,
    subject: Optional[str] = None,
    erratum: bool = False,
) -> ReportContent:
    """Pure rendering: records in, `ReportContent` out (no I/O).

    `erratum` adds the FE DE ERRATA notice at the top and the `[FE DE ERRATA]` subject prefix; with
    it off (the default) the output is exactly the regular e-mail.
    """
    frequency = schedule["frequency"]
    subject = subject or periods.build_subject(send_date, erratum=erratum)
    subtitle_period, footer = _period_texts(period, frequency, schedule)
    total = len(records)
    units = len(stats.unit_counts(records))

    context = {
        "subject": subject,
        "title": periods.report_title(frequency),
        "subtitle": f"Flota {client_display_name(client)} · {subtitle_period}",
        "headline": stats.headline(total, units),
        "empty": total == 0,
        "sentence": stats.summary_sentence(records) if total else "",
        "total": total,
        "button_url": button_url,
        "footer": footer,
        "erratum_title": ERRATUM_NOTICE_TITLE if erratum else "",
        "erratum_text": ERRATUM_NOTICE_TEXT if erratum else "",
        "kpis": [], "unit_rows": [], "unit_note": False, "system_rows": [], "featured": [],
    }

    meta = {"report": ALERT_SUMMARY, "variant": frequency, "total_alerts": total, "affected_units": units}
    if erratum:
        meta["erratum"] = True
    if total:
        systems = [
            {"name": r.name, "count": r.count, "bar_pct": r.bar_pct, "pct": r.pct, "color": ""}
            for r in stats.system_rows(records)
        ]
        palette = system_colors(
            [row["name"] for row in systems],
            {record.system: record.system_key for record in records if record.system and record.system_key},
        )
        for row in systems:
            row["color"] = palette[row["name"]]
        main = systems[0]
        unit_rows = stats.unit_rows(records)
        context.update(
            kpis=[
                {"label": "Total de Alertas", "value": total, "size": 26,
                 "caption": _period_caption(period, frequency),
                 "bg": "#fee2e2", "fg": "#b91c1c"},
                {"label": "Unidades Afectadas", "value": units, "size": 26,
                 "caption": "con al menos 1 alerta", "bg": "#dbeafe", "fg": "#1d4ed8"},
                {"label": "Sistema Principal", "value": main["name"], "size": 16,
                 "caption": f"{main['count']} alertas · {main['pct']}%" if main["count"] != 1
                 else f"1 alerta · {main['pct']}%", "bg": "#f1f5f9", "fg": "#1e3a5f"},
            ],
            unit_rows=[r.__dict__ for r in unit_rows],
            unit_note=stats.has_compressed_rows(unit_rows),
            system_rows=systems,
            featured=[_featured_row(r) for r in stats.featured_alerts(records)],
        )
    html = _env.get_template("alert_summary.html").render(**context)
    return ReportContent(subject=subject, html=html, meta=meta)


def _featured_row(record: stats.AlertRecord) -> dict:
    chip_bg, chip_fg = SOURCE_CHIPS.get(record.source, DEFAULT_CHIP)
    return {
        "date": record.when.strftime("%d/%m"),
        "unit": record.unit,
        "source": record.source or stats.MISSING,
        "chip_bg": chip_bg,
        "chip_fg": chip_fg,
        "system": record.system or stats.MISSING,
        "component": record.component or stats.MISSING,
        "diagnosis": stats.truncate_diagnosis(record.diagnosis),
    }


# --------------------------------------------------------------------------- builder


ALERTS_PAGE_PATH = "/monitoring/alerts"  # dashboard/pages/monitoring_alerts.py


def get_dashboard_alerts_url() -> Optional[str]:
    """Button target: `config.DASHBOARD_URL` (public base, prefix included) + the Alertas page."""
    base = config.DASHBOARD_URL
    return f"{base.rstrip('/')}{ALERTS_PAGE_PATH}" if base else None


def build_alert_summary(request: ReportRequest) -> ReportContent:
    """Report builder registered for the mailing service."""
    schedule = config.get_schedule(request.client)
    if schedule is None:
        raise MailingError("Este cliente no tiene envío de resúmenes configurado.", code="not_configured")
    period = periods.Period(request.period_start, request.period_end)
    loaded = load_period_data(request.client, period.start, period.end)  # raises when the data is unavailable
    records = mailable_records(request.client, loaded.records)

    url = get_dashboard_alerts_url()
    if not url:
        logger.warning("mailing: DASHBOARD_URL is not set; the email goes without the button")
    content = render_alert_summary(
        request.client, schedule, period, request.send_date, records, url, request.subject,
        erratum=request.erratum,
    )
    # What the send log records for every e-mail (service._log_attempt): which data fed it.
    meta = {
        **content.meta,
        "client": request.client,
        "period_start": period.start.isoformat(),
        "period_end": period.end.isoformat(),
        "alerts_loaded": loaded.loaded,
        "alerts_in_window": loaded.in_window,
        "alerts_after_filters": len(records),
        # Which units and alerts the e-mail carried: the follow-up log (alert_followup_store.record_delivery).
        "followup_items": followup_items(records),
    }
    content = replace(content, meta=meta)
    logger.info("mailing: alert summary built (client=%s meta=%s)", request.client, meta)
    if not records:
        # A load that WORKED and found nothing (a failed one raised above). It is a legitimate result, but a
        # quiet client that "normally has alerts" is exactly how the empty EMIN e-mail went unnoticed.
        logger.warning(
            "mailing: the summary has ZERO alerts (client=%s period=%s..%s alerts_loaded=%d alerts_in_window=%d "
            "newest_alert_in_data=%s)",
            request.client, period.start, period.end, loaded.loaded, loaded.in_window, _newest_alert(request.client),
        )
    return content


def followup_items(records: List[stats.AlertRecord]) -> List[dict]:
    """``[{"unit": "CA-81", "alert_ids": ["F-1", ...]}]``: the units and alert ids an e-mail carried (ids only, no addresses)."""
    by_unit: dict = {}
    for record in records:
        ids = by_unit.setdefault(record.unit, [])
        if record.alert_id and record.alert_id not in ids:
            ids.append(record.alert_id)
    return [{"unit": unit, "alert_ids": ids} for unit, ids in by_unit.items()]


def _newest_alert(client: str) -> str:
    """When the newest alert of the client is (UTC), to tell "quiet" from "the data stops before the period"."""
    try:
        from src.data.loaders import latest_alert_timestamp

        newest = latest_alert_timestamp(client)
    except Exception:  # noqa: BLE001 - a diagnostic aid, never a reason to fail the build
        return "unknown"
    return "none" if newest is None or pd.isna(newest) else str(newest)


register_report_builder(ALERT_SUMMARY, build_alert_summary)

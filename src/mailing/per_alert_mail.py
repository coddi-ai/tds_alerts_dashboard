"""
The per-alert mail (mailing Spec 2): one mail per eligible alert, built from the alert context of the PL-4 engine
(:mod:`per_alert_context`) plus the two pieces of evidence that context does not carry.

    :func:`build_mail`        context in, subject + HTML out (reads the evidence; never raises for a missing block)
    :func:`event_evidence`    events per day by severity: the dashboard's own "Análisis de criticidad" count
    :func:`oil_evidence`      the last oil samples of the alert's unit and compartment against the limit that made the
                              trigger sample abnormal

What the mail says, in order: header, six summary rows, "Qué ocurrió", "Posibles causas" with its facts, "Evidencia
principal", button and footer. A block without data says so ("No disponible", "Sin eventos en los últimos 14 días", ...)
and never stops the mail (Functional Rule 3). Nothing is recomputed differently from the dashboard:

* the event counts come from :func:`src.data.alerts_v2.evidence.event_criticality`, the function the Alertas page uses
  for EMIN's "Análisis de criticidad" (engineering check 2: its source is ``telemetry/emin/gold/events``);
* the oil limit is the one the published classification recorded for the trigger sample (``breached_essays``: the
  analyte, its value and the limit it broke), so the mail shows the limit that made the sample abnormal in the
  dashboard's oil section (engineering check 3).

The charts are HTML tables with inline styles, like the fleet scatter: no image, no attachment, no change to the mail
transport (decision D-9). Every value from the data is escaped by the template's autoescape; the only markup built here
is assembled from escaped parts.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Optional, Sequence

import jinja2
import pandas as pd
from markupsafe import Markup, escape

from src.i18n import forced_language, t
from src.utils.logger import get_logger

from . import config
from .per_alert_context import TRIGGER_EVENT, TRIGGER_MIXED, TRIGGER_OIL
from .report import ReportContent

logger = get_logger(__name__)

TEMPLATE_DIR = Path(__file__).parent / "templates"
TEMPLATE = "per_alert.html"
SUPPORT_EMAIL = "tds@coddi.ai"
_SUPPORT_TOKEN = "SUPPORTADDRESSTOKEN"

EVENT_WINDOW_DAYS = 14                 # proposal O-4: readable at 390 px
OIL_SAMPLES = 4                        # proposal O-4
SEVERITY_CHIP = "#d62839"              # Alta and Media (white text, 4.9:1)
SEVERITY_LOW_CHIP = "#475569"          # Baja: neutral; the spec names only Alta and Media (open point)
NO_SYSTEM_DOT = "#d0d5db"
# Event severity in charts (spec_event_severity_colours.md)
EVENT_HIGH, EVENT_MEDIUM, EVENT_LOW, EVENT_LOW_OUTLINE = "#b3122a", "#e5590a", "#e0a400", "#b88600"
OIL_OVER, OIL_UNDER = "#d62839", "#257de0"
CHART_PX = 160                         # plot height of both charts
PPM_GROUPS = {"desgaste", "contaminante", "aditivo"}   # spectrometric elements, read in ppm

_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=jinja2.select_autoescape(["html"]),
    undefined=jinja2.StrictUndefined,
)


# ---------------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------------

def _local(moment: Optional[datetime]) -> Optional[datetime]:
    from . import periods

    return None if moment is None else moment.astimezone(periods.chile_tz())


def _parse_utc(text) -> Optional[datetime]:
    if not text:
        return None
    try:
        stamp = pd.Timestamp(text)
    except (TypeError, ValueError):
        return None
    if pd.isna(stamp):
        return None
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return stamp.to_pydatetime()


def _fmt_dt(moment: Optional[datetime]) -> Optional[str]:
    local = _local(moment)
    return None if local is None else local.strftime("%d-%m-%Y %H:%M")


def _fmt_number(value: float, decimals: int = 1) -> str:
    text = f"{value:.{decimals}f}".rstrip("0").rstrip(".") if decimals else f"{value:.0f}"
    return text.replace(".", ",")


def _clean(text: Optional[str]) -> Optional[str]:
    """A published text as published: only the markdown emphasis marks are dropped (they would show as asterisks)."""
    if text is None:
        return None
    cleaned = str(text).replace("**", "").strip()
    return cleaned or None


def _system_dot(context: dict) -> str:
    from src.alerts_display.systems import system_color

    if not context.get("system"):
        return NO_SYSTEM_DOT
    color = system_color(context["system"])  # the table also lists the Spanish display labels
    return color or NO_SYSTEM_DOT


def severity_chip(severity: Optional[str]) -> Optional[dict]:
    key = (severity or "").strip().lower()
    if key in ("high", "medium"):
        return {"text": t(f"per_alert_mail.severity_{key}"), "bg": SEVERITY_CHIP}
    if key == "low":
        return {"text": t("per_alert_mail.severity_low"), "bg": SEVERITY_LOW_CHIP}
    return None


# ---------------------------------------------------------------------------------------------------
# Evidence 1: events per day by severity
# ---------------------------------------------------------------------------------------------------

@dataclass
class EventEvidence:
    days: List[pd.Timestamp]
    low: List[int]
    medium: List[int]
    high: List[int]
    recent: Optional[float]
    previous: Optional[float]
    chip: Optional[str]
    empty: bool
    data_until: Optional[pd.Timestamp] = None   # last event day the source holds (Chile day); None when unknown


def event_evidence(client: str, unit: str, alert_day: pd.Timestamp) -> Optional[EventEvidence]:
    """The dashboard's count for ``unit``, 14 days ending on ``alert_day`` (INFO not counted); None when it cannot be read."""
    from src.data.alerts_v2 import evidence as ev

    try:
        ctx = SimpleNamespace(client=config.normalize_client(client), unit=unit, alert_day=pd.Timestamp(alert_day).normalize(),
                              component=None)
        data = ev.event_criticality(ctx, EVENT_WINDOW_DAYS)
    except Exception:  # noqa: BLE001 - a missing block is stated, never fatal
        logger.exception("per-alert mail: events per day unavailable (client=%s unit=%s)", client, unit)
        return None
    empty = not any(data.low) and not any(data.medium) and not any(data.high)
    until = None
    try:
        from src.data.alerts_v2 import telemetry

        _first, last = telemetry.events_coverage(config.normalize_client(client))
        until = None if last is None else pd.Timestamp(telemetry.local_day(pd.Series([pd.Timestamp(last)])).iloc[0])
    except Exception:  # noqa: BLE001 - the coverage note is optional
        logger.warning("per-alert mail: events coverage unknown (client=%s)", client)
    return EventEvidence(list(data.days), list(data.low), list(data.medium), list(data.high), data.recent, data.previous,
                         data.chip, empty, until)


def nice_top(highest: float) -> int:
    """The smallest round value at or above 1.08 times the largest total (1-2-5 steps)."""
    target = max(1.0, highest * 1.08)
    exponent = 10 ** int(math.floor(math.log10(target)))
    for step in (1, 2, 2.5, 5, 10):
        top = step * exponent
        if top >= target:
            return int(math.ceil(top))
    return int(math.ceil(target))


def _px(value: float, top: float) -> int:
    if value <= 0 or top <= 0:
        return 0
    return max(2, int(round(value / top * CHART_PX)))  # a segment above 0 is at least 2 px high


def event_chart(data: EventEvidence) -> dict:
    """The columns of the stacked-bar table: per day the segment heights (px, top to bottom), its total and its label."""
    totals = [l + m + h for l, m, h in zip(data.low, data.medium, data.high)]
    top = nice_top(max(totals) if totals else 0)
    alert_index = len(data.days) - 1
    columns = []
    for index, day in enumerate(data.days):
        segments = []
        for count, color, outline in ((data.high[index], EVENT_HIGH, None), (data.medium[index], EVENT_MEDIUM, None),
                                      (data.low[index], EVENT_LOW, EVENT_LOW_OUTLINE)):
            height = _px(count, top)
            if height:
                segments.append({"height": height, "color": color, "outline": outline})
        bar = sum(s["height"] for s in segments)
        labelled = (alert_index - index) % 2 == 0
        columns.append({
            "segments": segments, "space": max(0, CHART_PX - bar), "total": totals[index] or "",
            "label": day.strftime("%d-%m") if labelled else "", "bold": index == alert_index,
            "alert": index == alert_index,
        })
    return {"columns": columns, "top": top, "mid": _fmt_number(top / 2, 1), "height": CHART_PX,
            "pill": t("per_alert_mail.pill", day=data.days[alert_index].strftime("%d-%m"))}


def _share(value: Optional[float]) -> str:
    """As the dashboard writes it: one decimal, comma, " %"; "—" when there is nothing to compare."""
    return "—" if value is None else f"{value:.1f}".replace(".", ",") + " %"


def _trend_chip(chip: Optional[str]) -> Optional[str]:
    from src.data.alerts_v2 import evidence as ev

    return {ev.UP: t("per_alert_mail.chip_up"), ev.DOWN: t("per_alert_mail.chip_down"),
            ev.SAME: t("per_alert_mail.chip_same")}.get(chip) if chip else None


# ---------------------------------------------------------------------------------------------------
# Evidence 2: the oil sample against its limit
# ---------------------------------------------------------------------------------------------------

@dataclass
class OilEvidence:
    found: bool
    compartment: Optional[str] = None
    oil_hours: Optional[float] = None
    status: Optional[str] = None
    anomaly: Optional[str] = None
    sample_date: Optional[pd.Timestamp] = None
    analyte: Optional[str] = None
    symbol: Optional[str] = None
    unit: str = ""
    limit: Optional[float] = None
    direction: str = "upper"
    samples: List[dict] = field(default_factory=list)   # [{"date": Timestamp, "value": float}] oldest first


def _essay_catalog() -> Dict[str, dict]:
    from src.data.loaders import _data_path  # noqa: PLC0415 - the dashboard's own data root

    try:
        frame = pd.read_excel(_data_path("oil", "essays_elements.xlsx"))
    except Exception:  # noqa: BLE001 - only the symbol and the unit depend on it
        return {}
    catalog = {}
    for _, row in frame.iterrows():
        name = row.get("ElementNameSpanish")
        if isinstance(name, str) and name.strip():
            catalog[name.strip()] = {"symbol": str(row.get("Element") or "").strip(),
                                     "group": str(row.get("GroupElement") or "").strip().casefold()}
    return catalog


def _breach_of(sample: pd.Series) -> Optional[dict]:
    """The analyte that classified the sample: the classifying breach with the most points (the first on a tie), else
    any breach with the most points. None when the sample records no breach."""
    try:
        breaches = json.loads(sample.get("breached_essays") or "[]")
    except (TypeError, ValueError):
        return None
    breaches = [b for b in breaches if isinstance(b, dict) and b.get("essay")]
    if not breaches:
        return None
    classifying = [b for b in breaches if b.get("use_for_classification") == 1] or breaches
    return max(classifying, key=lambda b: (b.get("points") or 0))  # max keeps the first of equal points


def oil_evidence(client: str, reference: Optional[str]) -> OilEvidence:
    """The trigger sample ``reference`` and the last samples of its unit and compartment (up to and including it)."""
    if not reference:
        return OilEvidence(False)
    try:
        from src.alerts_display.labels import status_label
        from src.data.emin_alert_evidence import alert_reference
        from src.data.loaders import load_oil_classified

        oil = load_oil_classified(config.normalize_client(client))
        if oil is None or oil.empty or "sampleNumber" not in oil.columns:
            return OilEvidence(False)
        match = oil[oil["sampleNumber"].map(alert_reference) == alert_reference(reference)]
        if match.empty:
            return OilEvidence(False)
        sample = match.iloc[0]
        result = OilEvidence(True, compartment=_clean(sample.get("componentName")),
                             oil_hours=None if pd.isna(sample.get("oilMeter")) else float(sample.get("oilMeter")),
                             status=status_label(sample.get("report_status")) if pd.notna(sample.get("report_status")) else None,
                             anomaly=_clean(sample.get("anomalyType")) if pd.notna(sample.get("anomalyType")) else None,
                             sample_date=pd.Timestamp(sample.get("sampleDate")) if pd.notna(sample.get("sampleDate")) else None)
        breach = _breach_of(sample)
        if breach is None or breach["essay"] not in oil.columns:
            return result
        essay = breach["essay"]
        info = _essay_catalog().get(essay, {})
        result.analyte, result.symbol = essay, info.get("symbol") or None
        result.unit = "ppm" if info.get("group") in PPM_GROUPS else ""
        result.limit = float(breach["limit"]) if isinstance(breach.get("limit"), (int, float)) else None
        result.direction = "lower" if breach.get("direction") == "lower" else "upper"
        same = oil[(oil["unitId"] == sample.get("unitId")) & (oil["componentName"] == sample.get("componentName"))]
        same = same[pd.to_datetime(same["sampleDate"]) <= pd.Timestamp(sample.get("sampleDate"))]
        same = same.sort_values("sampleDate").tail(OIL_SAMPLES)
        result.samples = [{"date": pd.Timestamp(r["sampleDate"]), "value": float(r[essay])}
                          for _, r in same.iterrows() if pd.notna(r.get(essay))]
        return result
    except Exception:  # noqa: BLE001 - a missing block is stated, never fatal
        logger.exception("per-alert mail: oil evidence unavailable (client=%s sample=%s)", client, reference)
        return OilEvidence(False)


def _breaks(value: float, limit: Optional[float], direction: str) -> bool:
    if limit is None:
        return False
    return value >= limit if direction == "upper" else value <= limit


def oil_chart(data: OilEvidence) -> dict:
    """The columns of the oil table: per sample its bands (top to bottom), each with a height, whether the bar covers it,
    whether it carries the value label, and whether the dashed limit line runs along its top edge."""
    values = [s["value"] for s in data.samples]
    top = nice_top(max(values + ([data.limit] if data.limit is not None else [])) if values else 0)
    limit_px = _px(data.limit, top) if data.limit is not None else None
    label_px = 18
    columns = []
    for sample in data.samples:
        bar_px = _px(sample["value"], top)
        # The value label sits on the bar; when the limit line would cut through it, the label goes just above the line,
        # so its cell is never split into a sliver that the text would stretch (the line would then be misaligned).
        label_low = bar_px
        if limit_px is not None and bar_px < limit_px <= bar_px + label_px:
            label_low = min(limit_px, CHART_PX)
        label_high = min(CHART_PX + label_px, label_low + label_px)
        edges = {CHART_PX + label_px, 0, bar_px, label_low, label_high}
        if limit_px is not None:
            edges.add(limit_px)
        ordered = sorted(edges, reverse=True)
        bands = []
        for upper, lower in zip(ordered, ordered[1:]):
            if upper == lower:
                continue
            bands.append({"height": upper - lower, "bar": upper <= bar_px,
                          "label": lower == label_low and upper == label_high,
                          "line": limit_px is not None and upper == limit_px})
        over = _breaks(sample["value"], data.limit, data.direction)
        unit = f" {data.unit}" if data.unit else ""
        columns.append({"bands": bands, "color": OIL_OVER if over else OIL_UNDER, "over": over,
                        "value": f"{_fmt_number(sample['value'])}{unit}", "date": sample["date"].strftime("%d-%m")})
    # Fewer samples than slots: the empty slots go first (oldest side), so a bar keeps its width and the line runs on.
    for _ in range(max(0, OIL_SAMPLES - len(columns))):
        edges = sorted({CHART_PX + label_px, 0} | ({limit_px} if limit_px is not None else set()), reverse=True)
        bands = [{"height": upper - lower, "bar": False, "label": False, "line": limit_px is not None and upper == limit_px}
                 for upper, lower in zip(edges, edges[1:]) if upper != lower]
        columns.insert(0, {"bands": bands, "color": OIL_UNDER, "over": False, "value": "", "date": ""})
    return {"columns": columns}


# ---------------------------------------------------------------------------------------------------
# The mail
# ---------------------------------------------------------------------------------------------------

def _facts_event(context: dict) -> List[dict]:
    causes = context.get("causes") or {}
    facts = []
    if causes.get("dominio"):
        facts.append({"label": t("per_alert_mail.fact_domain"), "value": causes["dominio"]})
    if causes.get("grupo_evento"):
        facts.append({"label": t("per_alert_mail.fact_group"), "value": causes["grupo_evento"]})
    maintenance = causes.get("maintenance_evidence") or {}
    if maintenance.get("has_maintenance") and maintenance.get("summary"):
        facts.append({"label": t("per_alert_mail.fact_maintenance"), "value": maintenance["summary"]})
    return facts


def _facts_oil(oil: OilEvidence) -> List[dict]:
    facts = []
    if oil.compartment:
        facts.append({"label": t("per_alert_mail.fact_compartment"), "value": oil.compartment.capitalize()})
    if oil.oil_hours is not None:
        facts.append({"label": t("per_alert_mail.fact_oil_hours"), "value": f"{_fmt_number(oil.oil_hours, 0)} h"})
    if oil.status:
        facts.append({"label": t("per_alert_mail.fact_status"), "value": oil.status})
    return facts


def headline_text(unit: str, system: Optional[str]) -> str:
    """``{unidad} generó una alerta en el sistema {sistema}``. EMIN's labels already start with "Sistema" ("Sistema de
    Motor"): the word is then not repeated ("en el sistema de Motor")."""
    if not system:
        return t("per_alert_mail.headline_no_system", unit=unit)
    words = system.split(" ", 1)
    if len(words) == 2 and words[0].casefold() == "sistema":
        return t("per_alert_mail.headline", unit=unit, system=words[1])
    return t("per_alert_mail.headline", unit=unit, system=system)


def _footer(client: str) -> Markup:
    text = str(escape(t("per_alert_mail.footer", client=config.client_display_name(client), support=_SUPPORT_TOKEN)))
    link = f'<a href="mailto:{SUPPORT_EMAIL}" style="color:#1d4ed8;text-decoration:underline;">{SUPPORT_EMAIL}</a>'
    return Markup(text.replace(_SUPPORT_TOKEN, link))


def _paragraphs(text: Optional[str]) -> List[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def build_mail(context: dict, *, events: Optional[EventEvidence] = None, oil: Optional[OilEvidence] = None,
               load_evidence: bool = True) -> ReportContent:
    """Subject and HTML of the mail of one alert. ``events`` / ``oil`` can be passed in (tests, shadow tooling); otherwise
    they are read when ``load_evidence`` is true."""
    with forced_language("es"):
        client = config.normalize_client(context.get("client"))
        label = config.client_display_name(client)
        kind = context.get("trigger_kind") or TRIGGER_EVENT
        unit = context.get("unit") or t("per_alert_mail.unavailable")
        system = context.get("system")
        observed = _parse_utc(context.get("observation_time_utc"))
        detected = _parse_utc(context.get("creation_time_utc"))

        wants_events, wants_oil = kind in (TRIGGER_EVENT, TRIGGER_MIXED), kind in (TRIGGER_OIL, TRIGGER_MIXED)
        if load_evidence and wants_oil and oil is None:
            oil = oil_evidence(client, context.get("oil_reference"))
        if load_evidence and wants_events and events is None and observed is not None and context.get("unit"):
            day = pd.Timestamp(_local(observed).date())
            events = event_evidence(client, context["unit"], day)

        causes = context.get("causes") or {}
        event_label = (oil.anomaly if (kind == TRIGGER_OIL and oil and oil.anomaly) else causes.get("trigger_var_labels"))
        if kind == TRIGGER_OIL and oil and oil.sample_date is not None:
            observed_text = t("per_alert_mail.oil_observed", day=oil.sample_date.strftime("%d-%m-%Y"))
        else:
            observed_text = _fmt_dt(observed) or t("per_alert_mail.unavailable")
        detected_text = _fmt_dt(detected) or t("per_alert_mail.unavailable")

        subject = (t("per_alert_mail.subject", client=label, unit=unit, system=system) if system
                   else t("per_alert_mail.subject_no_system", client=label, unit=unit))
        preview_when = observed_text if not (kind == TRIGGER_OIL) else observed_text[:1].lower() + observed_text[1:]
        preview = (t("per_alert_mail.preview", event=event_label, when=preview_when) if event_label
                   else t("per_alert_mail.preview_no_event", when=preview_when))
        local_detected = _local(detected)
        subtitle = (t("per_alert_mail.subtitle", day=local_detected.strftime("%d-%m-%Y"), hour=local_detected.strftime("%H:%M"))
                    if local_detected else "")

        rows = [{"label": t("per_alert_mail.row_unit"), "value": unit, "bold": True}]
        chip = severity_chip(context.get("severity"))
        if chip:
            rows.append({"label": t("per_alert_mail.row_severity"), "chip": chip})
        rows.append({"label": t("per_alert_mail.row_system"), "value": system or t("per_alert_mail.no_system"),
                     "dot": _system_dot(context)})
        rows.append({"label": t("per_alert_mail.row_event"), "value": event_label or t("per_alert_mail.no_event")})
        rows.append({"label": t("per_alert_mail.row_observed"), "value": observed_text})
        rows.append({"label": t("per_alert_mail.row_detected"), "value": detected_text})

        rows = [{"value": "", "bold": False, "chip": None, "dot": None, **row} for row in rows]

        sections = context.get("diagnosis") or {}
        diagnosis, cause = _clean(sections.get("diagnostico")), _clean(sections.get("causa_probable"))
        facts = (_facts_event(context) if wants_events else []) + (_facts_oil(oil) if (wants_oil and oil and oil.found) else [])

        blocks = []
        if wants_events:
            block = {"kind": "events", "title": t("per_alert_mail.events_title"),
                     "subtitle": t("per_alert_mail.events_subtitle", unit=unit)}
            # The source stops before the alert's day: the empty days are missing data, not zero events.
            if events is not None and events.data_until is not None and events.days \
                    and events.data_until.normalize() < events.days[-1].normalize():
                block["data_note"] = t("per_alert_mail.events_data_until", day=events.data_until.strftime("%d-%m-%Y"))
            if events is None:
                block["message"] = t("per_alert_mail.unavailable")
            elif events.empty:
                block["message"] = t("per_alert_mail.no_events")
            else:
                block["chart"] = event_chart(events)
                block["recent"] = _share(events.recent)
                block["previous"] = _share(events.previous) if (events.previous is not None or events.recent is None) else None
                block["trend"] = _trend_chip(events.chip)
            blocks.append(block)
        if wants_oil:
            if oil and oil.found and oil.analyte and oil.samples:
                name = f"{oil.analyte} ({oil.symbol})" if oil.symbol else oil.analyte
                unit_text = f" {oil.unit}" if oil.unit else ""
                last_over = _breaks(oil.samples[-1]["value"], oil.limit, oil.direction)
                title_key = "per_alert_mail.oil_title_one" if len(oil.samples) == 1 else "per_alert_mail.oil_title"
                block = {"kind": "oil", "title": t(title_key, analyte=name, compartment=(oil.compartment or "").lower(),
                                                   n=len(oil.samples)),
                         "chart": oil_chart(oil), "unit": oil.unit}
                if oil.limit is not None:
                    limit = f"{_fmt_number(oil.limit)}{unit_text}"
                    block["limit_label"] = t("per_alert_mail.limit_label", limit=limit)
                    caption = t("per_alert_mail.oil_caption", limit=limit)
                    if last_over:
                        caption += " " + t("per_alert_mail.oil_caption_over" if oil.direction == "upper"
                                           else "per_alert_mail.oil_caption_under")
                    block["caption"] = caption
                else:
                    block["no_limit"] = t("per_alert_mail.no_limit")
                    block["caption"] = t("per_alert_mail.oil_caption_plain")
            else:
                block = {"kind": "oil", "title": t("per_alert_mail.oil_title_plain"), "message": t("per_alert_mail.unavailable")}
            blocks.append(block)

        block_keys = {"subtitle": "", "message": "", "data_note": "", "chart": None, "recent": "", "previous": None, "trend": None,
                      "limit_label": "", "no_limit": "", "caption": "", "unit": ""}
        blocks = [{**block_keys, **block} for block in blocks]

        context_html = {
            "subject": subject,
            "preview": preview,
            "header_label": t("per_alert_mail.header_label", client=label).upper(),
            "headline": headline_text(unit, system),
            "subtitle": subtitle,
            "intro": t("per_alert_mail.intro"),
            "rows": rows,
            "what_title": t("per_alert_mail.section_what"),
            "what": _paragraphs(diagnosis) or [t("per_alert_mail.unavailable")],
            "causes_title": t("per_alert_mail.section_causes"),
            "causes": _paragraphs(cause) or [t("per_alert_mail.unavailable")],
            "ai_note": t("per_alert_mail.ai_note") if (diagnosis or cause) else "",
            "facts": facts,
            "evidence_title": t("per_alert_mail.section_evidence"),
            "blocks": blocks,
            "labels": {"last7": t("per_alert_mail.last7"), "prev28": t("per_alert_mail.prev28"),
                       "share": t("per_alert_mail.share_caption"), "axis": t("per_alert_mail.axis_events"),
                       "high": t("per_alert_mail.severity_high"), "medium": t("per_alert_mail.severity_medium"),
                       "low": t("per_alert_mail.severity_low"), "bar_sum": t("per_alert_mail.bar_sum"),
                       "events_caption": t("per_alert_mail.events_caption")},
            "colors": {"high": EVENT_HIGH, "medium": EVENT_MEDIUM, "low": EVENT_LOW, "low_outline": EVENT_LOW_OUTLINE,
                       "limit": OIL_OVER},
            "button_url": context.get("deep_link"),
            "button_label": t("per_alert_mail.button"),
            "footer": _footer(client),
        }
    html = _env.get_template(TEMPLATE).render(**context_html)
    meta = {"report": "per_alert", "client": client, "alert_id": context.get("alert_id"), "trigger_kind": kind,
            "events": None if events is None else ("empty" if events.empty else "chart"),
            "oil": None if oil is None else ("chart" if (oil.found and oil.analyte and oil.samples) else "unavailable"),
            "diagnosis": bool(diagnosis), "cause": bool(cause)}
    return ReportContent(subject=subject, html=html, meta=meta)

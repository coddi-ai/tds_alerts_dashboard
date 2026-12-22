"""
The data of one eligible alert, for the per-alert mail's template (mailing Spec 4 change 6; Plan §9.2.4).

:func:`build_context` turns one published V1 alert row into a plain dictionary. Spec 5 designs the template from it;
nothing here formats a mail. The values are the ones the Alertas page shows for the alert:

* labels (system, component, trigger type, signals) through ``prepare_alert_rows``, the page's own preparation;
* the diagnosis split into sections by ``parse_ia_message_sections``, the page's parser;
* EMIN's maintenance evidence through the loader's enrichment (the page's "evidencia de mantención");
* the deep link ``/monitoring/alerts?alert=<id>`` (Vista Detallada with the alert selected).

A value the data does not have is ``None`` and its name is listed in ``missing``. Nothing is invented: no placeholder
text ("Sin diagnóstico ..."), no default system, no guessed date. The visualization data is not part of this spec.

Times: every ``*_utc`` value is ISO 8601 in UTC; the ``*_local`` values are America/Santiago wall-clock times, for people.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional
from urllib.parse import quote

import pandas as pd

from src.i18n import forced_language

from . import config

ALERTS_PAGE_PATH = "/monitoring/alerts"
_NO_VALUE = {"", "nan", "none", "null", "<na>", "desconocido", "-"}

CONTEXT_FIELDS = (
    "client", "client_label", "source", "alert_id", "unit", "system", "component", "trigger_type",
    "creation_time_utc", "creation_time_local", "creation_basis", "age_hours", "observation_time_utc",
    "observation_time_local", "severity", "diagnosis", "causes", "deep_link", "trigger_kind", "oil_reference",
)

# How the alert was raised, from the published ``Trigger_type`` (mailing Spec 2, change 5; engineering check 1 found
# ``Telemetria`` and ``Mixto`` in EMIN's data). An unknown value is treated as an event alert.
TRIGGER_EVENT, TRIGGER_OIL, TRIGGER_MIXED = "event", "oil", "mixed"
_TRIGGER_KINDS = {"telemetria": TRIGGER_EVENT, "telemetry": TRIGGER_EVENT, "tribologia": TRIGGER_OIL,
                  "tribology": TRIGGER_OIL, "mixto": TRIGGER_MIXED, "mixed": TRIGGER_MIXED}


def trigger_kind(raw) -> str:
    import unicodedata

    text = "".join(c for c in unicodedata.normalize("NFKD", str(raw or "")) if not unicodedata.combining(c))
    return _TRIGGER_KINDS.get(text.strip().casefold(), TRIGGER_EVENT)


def _value(raw) -> Optional[str]:
    if raw is None or (not isinstance(raw, (list, tuple, dict)) and pd.isna(raw)):
        return None
    text = str(raw).strip()
    return None if text.casefold() in _NO_VALUE else text


def _local(moment: Optional[datetime]) -> Optional[str]:
    if moment is None:
        return None
    from . import periods

    return moment.astimezone(periods.chile_tz()).strftime("%Y-%m-%d %H:%M")


def deep_link(alert_id: str) -> Optional[str]:
    base = config.DASHBOARD_URL
    if not base:
        return None
    return f"{base.rstrip('/')}{ALERTS_PAGE_PATH}?alert={quote(str(alert_id), safe='')}"


def _signals(raw) -> Optional[List[str]]:
    """``Trigger_Var`` as published is a list written as text (``"['A', 'B']"``); returned as the list of names."""
    text = _value(raw)
    if text is None:
        return None
    try:
        import ast

        parsed = ast.literal_eval(text)
        if isinstance(parsed, (list, tuple)):
            names = [str(item).strip() for item in parsed if str(item).strip()]
            return names or None
    except (ValueError, SyntaxError):
        pass
    return [text]


def _oil_reference(row: pd.Series) -> Optional[str]:
    """The oil report the alert names (``TribologyID``; EMIN may publish it as ``OilReportNumber``), or None."""
    from src.data.emin_alert_evidence import oil_report_reference

    return oil_report_reference(row) or None


def enrich(client: str, frame: pd.DataFrame) -> pd.DataFrame:
    """The page's preparation of the rows read from the partitions: the loader normalization (and EMIN's evidence),
    then ``prepare_alert_rows``. Read straight from V1, so the Alerts V2 switch plays no part."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    from src.alerts_display.rows import prepare_alert_rows
    from src.data import loaders

    with forced_language("es"):
        normalized = loaders._normalize_alerts_frame(frame.reset_index(drop=True).copy())
        if config.normalize_client(client) == "emin":
            try:
                normalized = loaders._enrich_emin_alerts(normalized)
            except Exception:  # noqa: BLE001 - the evidence is context; its absence is stated, not fatal
                from src.utils.logger import get_logger

                get_logger(__name__).exception("per-alert context: EMIN maintenance evidence unavailable")
        return prepare_alert_rows(normalized)


def build_context(
    client: str,
    row: pd.Series,
    *,
    alert_id: str,
    creation_time: Optional[datetime],
    creation_basis: str,
    check_time: datetime,
    source: str = "v1",
) -> Dict[str, object]:
    """The context of one alert from a row prepared by :func:`enrich`."""
    from src.alerts_display.ia_message import parse_ia_message_sections

    key = config.normalize_client(client)
    missing: List[str] = []

    def keep(name: str, value):
        if value is None or value == {} or value == []:
            missing.append(name)
            return None
        return value

    stamp = row.get("Timestamp")
    observed = None
    if stamp is not None and not pd.isna(stamp):
        observed = pd.Timestamp(stamp).tz_localize("UTC").to_pydatetime() if pd.Timestamp(stamp).tzinfo is None \
            else pd.Timestamp(stamp).tz_convert("UTC").to_pydatetime()

    with forced_language("es"):
        raw_message = _value(row.get("mensaje_ia"))
        sections = parse_ia_message_sections(raw_message) if raw_message else {}
    diagnosis = {name: (_value(text)) for name, text in sections.items()} if sections else {}
    diagnosis_missing = [name for name, text in diagnosis.items() if text is None]

    maintenance = None
    if "has_maintenance" in row.index:
        maintenance = {
            "has_maintenance": bool(row.get("has_maintenance")),
            "summary": _value(row.get("maintenance_evidence_summary")),
            "tasks": _value(row.get("maintenance_evidence_tasks")),
            "weeks": _value(row.get("maintenance_evidence_weeks")),
            "status": _value(row.get("maintenance_evidence_status")),
            "window_start": _value(row.get("maintenance_window_start")),
            "window_end": _value(row.get("maintenance_window_end")),
        }

    signals = _signals(row.get("Trigger_Var"))
    causes = {
        "mensaje_ia": raw_message,
        "mensaje_ia_sections": diagnosis or None,
        "dominio": _value(row.get("dominio")),
        "grupo_evento": _value(row.get("grupo_evento")),
        "trigger_var": signals,
        "trigger_var_labels": _value(row.get("signal_display")),
        "maintenance_evidence": maintenance,
    }
    for name in ("mensaje_ia", "dominio", "grupo_evento", "trigger_var", "maintenance_evidence"):
        if causes[name] is None:
            missing.append(f"causes.{name}")

    age = None if creation_time is None else round((check_time - creation_time).total_seconds() / 3600, 2)
    system = _value(row.get("system_display")) if _value(row.get("sistema")) else None
    component = _value(row.get("component_display")) if _value(row.get("componente")) else None
    context: Dict[str, object] = {
        "client": key,
        "client_label": config.client_display_name(key),
        "source": source,
        "alert_id": str(alert_id),
        "unit": keep("unit", _value(row.get("UnitId"))),
        "system": keep("system", system),
        "component": keep("component", component),
        "trigger_type": keep("trigger_type", _value(row.get("source_display")) or _value(row.get("Trigger_type"))),
        "creation_time_utc": keep("creation_time_utc", None if creation_time is None
                                  else creation_time.astimezone(timezone.utc).isoformat()),
        "creation_time_local": _local(creation_time),
        "creation_basis": creation_basis,
        "age_hours": keep("age_hours", age),
        "observation_time_utc": keep("observation_time_utc", None if observed is None else observed.isoformat()),
        "observation_time_local": _local(observed),
        "severity": keep("severity", _value(row.get("severity"))),
        "diagnosis": keep("diagnosis", diagnosis or None),
        "causes": causes,
        "deep_link": keep("deep_link", deep_link(alert_id)),
        # For the per-alert mail's evidence (Spec 2, change 5): how the alert was raised and the oil report it names.
        "trigger_kind": trigger_kind(row.get("Trigger_type")),
        "oil_reference": _oil_reference(row),
    }
    missing += [f"diagnosis.{name}" for name in diagnosis_missing]
    context["missing"] = sorted(set(missing))
    return context

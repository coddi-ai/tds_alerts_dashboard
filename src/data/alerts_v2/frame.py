"""The V2 alert frame: what every consumer of the Alertas page reads when V2 is released.

One row per ``alert_id``, built from the V2 tables only (never from today's alert files). It carries
the columns the rest of the dashboard already reads (``FusionID``, ``UnitId``, ``Timestamp`` ...,
filled from V2) plus the V2 ones (``alert_type``, ``trigger_source``, ``severity`` ...), so Resumen >
Unidad, Hot Sheet, Menace Control, the e-mail, the reports, fleet status and Campbell AI keep working
without knowing which generation they read.

| Column | V2 source |
|---|---|
| ``FusionID`` / ``alert_id`` | ``alerts.alert_id`` |
| ``UnitId`` | ``alerts.unit_id`` |
| ``Timestamp`` | ``first_observed_at`` (UTC, naive: the one representation the dashboard compares) |
| ``alert_date`` | ``alerts.alert_date`` (what filters and counts use; the sampling day of an oil alert) |
| ``Trigger_type`` | ``alert_type``: TELEMETRY -> Telemetria, OIL -> Tribologia, MULTI_TECHNIQUE -> Mixto |
| ``Trigger_Var`` | ``subject_labels[0]``: the signal or event (telemetry) or the anomaly type (oil) |
| ``sistema`` / ``subsistema`` | :mod:`src.data.alerts_v2.systems` |
| ``mensaje_ia`` | the latest ``OK`` Spanish analysis, as the JSON the legacy readers understand |

The frame is built once per change of the V2 files and served from a cache; the unit filter is applied
by the loader that serves it (the cache never depends on who is looking).
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from src.data.alerts_v2 import config, store, systems
from src.data.alerts_v2.analysis_text import parse_analysis

logger = logging.getLogger(__name__)

TRIGGER_TYPE_BY_ALERT_TYPE = {"TELEMETRY": "Telemetria", "OIL": "Tribologia", "MULTI_TECHNIQUE": "Mixto"}
MULTI_TECHNIQUE = "MULTI_TECHNIQUE"

# The columns of an empty frame: consumers index them even when a client has no alert.
FRAME_COLUMNS = [
    "FusionID", "alert_id", "UnitId", "Timestamp", "alert_date", "last_observed_at", "TelemetryID", "TribologyID",
    "Trigger_type", "Trigger_Var", "mensaje_ia", "mensaje_ia_eng", "sistema", "subsistema", "componente",
    "SourceType", "Semana_Resumen_Mantencion", "has_telemetry", "has_tribology", "Month",
    "alert_type", "trigger_source", "severity", "priority", "component", "position", "corroboration_status",
    "signal_id", "subjects", "trigger_pre_alert_id", "trigger_sample", "oil_compartment", "report_date", "title", "summary",
    "ai_diagnosis", "ai_checks", "ai_has_analysis", "repeat_count",
]


def _naive_utc(series: pd.Series) -> pd.Series:
    """A tz-aware (or naive) datetime column as naive UTC."""
    converted = pd.to_datetime(series, utc=True, errors="coerce")
    return converted.dt.tz_convert("UTC").dt.tz_localize(None)


def _first(values: Any) -> Optional[str]:
    if values is None or (not hasattr(values, "__len__")):
        return None
    for value in list(values):
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _empty() -> pd.DataFrame:
    frame = pd.DataFrame({column: pd.Series(dtype=object) for column in FRAME_COLUMNS})
    frame["Timestamp"] = pd.to_datetime(frame["Timestamp"])
    return frame


def _legacy_message(diagnosis: Optional[str], checks: List[str]) -> str:
    """The analysis in the JSON shape the legacy readers decode (``diagnostic`` / ``recommended_actions``):
    the mail, Hot Sheet and the unit summary show the diagnosis and the checks without a cause."""
    if not diagnosis and not checks:
        return ""
    return json.dumps({"diagnostic": diagnosis or "", "recommended_actions": list(checks)}, ensure_ascii=False)


def _oil_trigger_samples(client: str) -> Dict[str, str]:
    """``{alert_id: sample_number}`` of every oil trigger of the alert set (one read, narrow filter)."""
    evidence = store.read_evidence(client, roles=["TRIGGER"], ref_types=["OIL_SAMPLE"])
    out: Dict[str, str] = {}
    for alert_id, keys in zip(evidence.get("alert_id", []), evidence.get("keys", [])):
        number = store.parse_json(keys).get("sample_number")
        if number not in (None, ""):
            out.setdefault(str(alert_id), str(number))
    return out


def _build(client: str) -> pd.DataFrame:
    from src.data import loaders

    raw = store.read_alerts(client)
    if str(client).strip().lower() == 'emin':
        if 'tipo_alerta' not in raw.columns:
            return _empty()
        raw = raw.loc[raw['tipo_alerta'].eq('Mecánica').fillna(False)]
    if raw.empty:
        return _empty()

    frame = pd.DataFrame(index=raw.index)
    frame["FusionID"] = raw["alert_id"].astype(str)
    frame["alert_id"] = frame["FusionID"]
    frame["UnitId"] = raw["unit_id"].astype(str)
    frame["Timestamp"] = _naive_utc(raw["first_observed_at"])
    frame["last_observed_at"] = _naive_utc(raw["last_observed_at"])
    frame["alert_date"] = pd.to_datetime(raw["alert_date"], errors="coerce").dt.normalize()
    frame["alert_type"] = raw["alert_type"].astype(str)
    frame["trigger_source"] = raw["trigger_source"].astype(str)
    frame["Trigger_type"] = frame["alert_type"].map(TRIGGER_TYPE_BY_ALERT_TYPE).fillna("Telemetria")
    frame["has_telemetry"] = frame["Trigger_type"].isin(["Telemetria", "Mixto"])
    frame["has_tribology"] = frame["Trigger_type"].isin(["Tribologia", "Mixto"])
    frame["SourceType"] = frame["trigger_source"].map({"OIL": "Oil"}).fillna("Telemetry")
    frame["severity"] = raw["severity"].astype(str)
    frame["priority"] = raw["priority"].astype(str)
    frame["component"] = raw["component"].astype(str)
    frame["position"] = raw["position"].astype(str)
    frame["corroboration_status"] = raw["corroboration_status"].astype(str)
    frame["trigger_pre_alert_id"] = raw["trigger_pre_alert_id"].astype(object)
    frame["title"] = raw["title"].astype(object)
    frame["summary"] = raw["summary"].astype(object)
    frame["repeat_count"] = pd.to_numeric(raw.get("repeat_count"), errors="coerce")

    # The trigger: the first subject. A telemetry signal keeps its id too (the charts need it).
    labels = raw["subject_labels"].map(_first)
    frame["Trigger_Var"] = labels
    frame["subjects"] = [[str(item) for item in list(items)] if items is not None and not isinstance(items, str) else [] for items in raw["subjects"]]
    frame["signal_id"] = [
        _first(subjects) if str(source).upper() == "TELEMETRY" and str(detection).upper() != "EVENT_CLUSTER" else None
        for subjects, source, detection in zip(raw["subjects"], raw["trigger_source"], raw["trigger_detection_type"])
    ]

    # Sistema / Subsistema.
    display = raw["component_display_es"].astype(object)
    frame["componente"] = display
    frame["sistema"] = [systems.sistema_of(code, name) for code, name in zip(raw["component"], display)]

    pre = store.read_pre_alert_columns(client, ["subsystem", "rule_id"])
    pre_subsystem = dict(zip(pre["pre_alert_id"], pre["subsystem"])) if not pre.empty else {}
    signal_map: Optional[Dict[str, str]] = None

    oil_samples = _oil_trigger_samples(client)
    frame["trigger_sample"] = frame["FusionID"].map(oil_samples)
    frame["TribologyID"] = frame["trigger_sample"].fillna("")
    oil_names: Dict[str, str] = {}
    oil_reports: Dict[str, Any] = {}
    if oil_samples:
        classified = loaders.load_oil_classified_unscoped(client)
        if not classified.empty:
            numbers = classified["sampleNumber"].astype(str).str.strip()
            oil_names = dict(zip(numbers, classified["componentName"].astype(str)))
            if "reportDate" in classified.columns:
                oil_reports = dict(zip(numbers, pd.to_datetime(classified["reportDate"], errors="coerce")))
    frame["oil_compartment"] = frame["trigger_sample"].map(oil_names)
    frame["report_date"] = pd.to_datetime(frame["trigger_sample"].map(oil_reports), errors="coerce")

    subsystems: List[Optional[str]] = []
    for index, row in frame.iterrows():
        pre_value = pre_subsystem.get(row["trigger_pre_alert_id"])
        signal_value = None
        needs_signal = (
            row["trigger_source"].upper() == systems.TELEMETRY and row["signal_id"]
            and systems._missing(pre_value) and not systems.is_powertrain(row["component"], row["componente"])
        )
        if needs_signal:
            if signal_map is None:
                from src.data.alerts_v2 import telemetry
                signal_map = telemetry.signal_subsystems(client)
            signal_value = signal_map.get(str(row["signal_id"]))
        subsystems.append(systems.subsistema_of(
            component_code=row["component"], display_name=row["componente"], trigger_source=row["trigger_source"],
            oil_compartment=row["oil_compartment"], pre_alert_subsystem=pre_value, signal_subsystem=signal_value,
        ))
    frame["subsistema"] = subsystems

    # The AI analysis: latest OK Spanish text, split into its two parts; the alert's own summary when
    # there is none.
    latest = store.latest_ok_analysis(store.read_analyses(client), "es")
    texts = dict(zip(latest["alert_id"], latest["text"]))
    parsed = {alert_id: parse_analysis(text) for alert_id, text in texts.items()}
    frame["ai_has_analysis"] = frame["FusionID"].isin(parsed)
    frame["ai_diagnosis"] = [
        parsed[alert_id].diagnosis if alert_id in parsed and parsed[alert_id].diagnosis else (summary if isinstance(summary, str) and summary.strip() else None)
        for alert_id, summary in zip(frame["FusionID"], frame["summary"])
    ]
    frame["ai_checks"] = [list(parsed[alert_id].checks) if alert_id in parsed else [] for alert_id in frame["FusionID"]]
    message = [_legacy_message(diagnosis, checks) for diagnosis, checks in zip(frame["ai_diagnosis"], frame["ai_checks"])]
    frame["mensaje_ia"] = message
    # The English interface shows the Spanish analysis until the pipeline delivers an English one.
    frame["mensaje_ia_eng"] = message

    # Fields of today's alerts that V2 does not carry stay empty: they are never taken from the legacy
    # files (CDA's maintenance week is the example).
    frame["TelemetryID"] = ""
    frame["Semana_Resumen_Mantencion"] = None
    frame["Month"] = frame["Timestamp"].dt.to_period("M")
    if 'tipo_alerta' in raw.columns:
        frame['tipo_alerta'] = raw['tipo_alerta']
    columns = FRAME_COLUMNS + (['tipo_alerta'] if 'tipo_alerta' in frame.columns else [])
    return frame[columns].sort_values("Timestamp", ascending=False).reset_index(drop=True)


# --------------------------------------------------------------------------------------- cache
_lock = threading.Lock()
_built: Dict[str, Tuple[Any, pd.DataFrame]] = {}


def _oil_signature(client: str) -> Any:
    from src.data import loaders

    try:
        path = loaders._data_path("oil", "golden", (client or "").lower(), "classified.parquet")
        stat = path.stat()
        return (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


def alert_frame(client: str) -> pd.DataFrame:
    """The V2 alert frame of ``client`` (a copy; unit filtering is the caller's, see the loaders)."""
    key = (config.source_name(client), store.alerts_signature(client), _oil_signature(client), str(config.CONFIG_PATH))
    name = str(client).casefold()
    with _lock:
        cached = _built.get(name)
        if cached is not None and cached[0] == key:
            return cached[1].copy()
    frame = _build(name)
    with _lock:
        _built[name] = (key, frame)
    return frame.copy()


def clear_caches() -> None:
    with _lock:
        _built.clear()
    store.clear_caches()

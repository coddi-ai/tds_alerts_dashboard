"""Presentation view models for the telemetry reportability views.

The telemetry pipeline already produces the health, deviation, event, trend and
AI datasets needed by the dashboard.  This module only joins and orders those
results for display; it does not recalculate health scores or diagnostics.
"""

from src.i18n import current_language, t, vocab
from src.i18n.data_text import localized_value
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
from typing import Any, Dict, Iterable, Optional

import pandas as pd
import yaml

from src.data.loaders import (
    load_telemetry_ai_comments,
    load_telemetry_deviation_results,
    load_telemetry_events,
    load_telemetry_limits,
    load_telemetry_manifest,
    load_telemetry_system_health,
    load_telemetry_trends,
    load_telemetry_unit_health,
)
from src.data import unit_filter
from src.data.loaders import _data_path
from dashboard.components.telemetry_charts import load_signal_registry, translate_signal, translate_system, translate_trend


@dataclass(frozen=True)
class TelemetrySnapshot:
    """Latest materialized telemetry results for one client/evaluation."""

    client: str
    cache_key: str
    manifest: Dict[str, Any]
    unit_health: pd.DataFrame
    system_health: pd.DataFrame
    deviation: pd.DataFrame
    events: pd.DataFrame
    trends: pd.DataFrame
    limits: pd.DataFrame
    unit_comments: pd.DataFrame
    system_comments: pd.DataFrame
    signal_comments: pd.DataFrame
    signal_registry: Dict[str, str]
    signal_metadata: Dict[str, Dict[str, Any]]
    equipment_models: Dict[str, str]


def _snapshot_copy(df: pd.DataFrame) -> pd.DataFrame:
    """Return a defensive copy while preserving empty frames."""
    return df.copy(deep=True) if isinstance(df, pd.DataFrame) else pd.DataFrame()


def _load_signal_metadata(client: str) -> Dict[str, Dict[str, Any]]:
    path = _data_path("telemetry", "config", client.lower(), "signal_registry.yaml")
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle) or {}
        return {
            item.get("name"): item
            for item in payload.get("signals", [])
            if item.get("name")
        }
    except (OSError, yaml.YAMLError):
        return {}


def _load_equipment_models(client: str) -> Dict[str, str]:
    path = _data_path("telemetry", "config", client.lower(), "equipment_registry.yaml")
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle) or {}
        return {
            item.get("name"): item.get("model", "N/D")
            for item in payload.get("equipments", [])
            if item.get("name")
        }
    except (OSError, yaml.YAMLError):
        return {}


def _manifest_cache_key(manifest: Dict[str, Any]) -> str:
    """Use the materialized execution identity to invalidate the snapshot."""
    if not manifest:
        return "missing"
    return "|".join(
        str(manifest.get(key, ""))
        for key in ("evaluation_year", "evaluation_week", "execution_timestamp", "baseline_version")
    )


@lru_cache(maxsize=8)
def _load_snapshot_cached(client: str, cache_key: str, include_detail: bool = False) -> TelemetrySnapshot:
    """Load the light fleet snapshot, optionally enriching it for unit detail.

    The event parquet is the largest telemetry artifact and is not needed for
    availability, the fleet matrix, or the evaluation header.  Keep those
    interactions responsive on small production machines by loading only the
    health and system comment outputs first.  Detail outputs are read only
    when the user opens a unit/system view; event intervals remain lazy even
    then and are loaded by the selected signal chart.
    """
    if include_detail:
        # Reuse the already cached light snapshot instead of rereading health
        # and system comments when a user opens the detail view.
        base = _load_snapshot_cached(client, cache_key, False)
    else:
        manifest = load_telemetry_manifest(client)
        base = TelemetrySnapshot(
            client=client,
            cache_key=cache_key,
            manifest=manifest,
            unit_health=_snapshot_copy(load_telemetry_unit_health(client)),
            system_health=_snapshot_copy(load_telemetry_system_health(client)),
            deviation=pd.DataFrame(),
            events=pd.DataFrame(),
            trends=pd.DataFrame(),
            limits=pd.DataFrame(),
            unit_comments=_snapshot_copy(load_telemetry_ai_comments(client, "unit")),
            system_comments=_snapshot_copy(load_telemetry_ai_comments(client, "system")),
            signal_comments=pd.DataFrame(),
            signal_registry=load_signal_registry(client),
            signal_metadata=_load_signal_metadata(client),
            equipment_models=_load_equipment_models(client),
        )
    if not include_detail:
        return base
    return TelemetrySnapshot(
        **{
            **base.__dict__,
            "deviation": _snapshot_copy(load_telemetry_deviation_results(client)),
            "trends": _snapshot_copy(load_telemetry_trends(client)),
            "limits": _snapshot_copy(load_telemetry_limits(client)),
            "signal_comments": _snapshot_copy(load_telemetry_ai_comments(client, "signal")),
        }
    )


def load_telemetry_snapshot(client: str, include_detail: bool = False) -> TelemetrySnapshot:
    """Load the current snapshot, keeping detail artifacts opt-in."""
    normalized = (client or "").lower()
    manifest = load_telemetry_manifest(normalized)
    # The scope is part of the key every telemetry cache derives from the snapshot (events, event stats,
    # recent signals): the frames are read through the unit filter, and a whole-fleet snapshot must not
    # be served to a viewer who sees only some units (`unit_filter.scope_token`).
    cache_key = "|".join(filter(None, (_manifest_cache_key(manifest), unit_filter.scope_token(normalized))))
    return _load_snapshot_cached(normalized, cache_key, include_detail)


@lru_cache(maxsize=8)
def _load_events_cached(client: str, cache_key: str) -> pd.DataFrame:
    """Load event intervals only when a signal chart requests them."""
    return _snapshot_copy(load_telemetry_events(client))


def _snapshot_events(snapshot: TelemetrySnapshot) -> pd.DataFrame:
    """Use injected test events or lazily load production event intervals."""
    if isinstance(snapshot.events, pd.DataFrame) and not snapshot.events.empty:
        return snapshot.events
    return _load_events_cached(snapshot.client, snapshot.cache_key)


def client_facing_manifest(manifest: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Return only evaluation metadata that is useful to a dashboard reader.

    ``latest.json`` also contains pipeline implementation details such as
    ``baseline_version``.  Those values remain available to the internal
    snapshot/cache, but are deliberately excluded from client-facing labels.
    """
    payload = manifest or {}
    return {
        key: payload.get(key)
        for key in ("evaluation_week", "evaluation_year", "execution_timestamp")
        if payload.get(key) not in (None, "")
    }


def _latest_per_signal(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or "signal" not in df.columns:
        return df.copy()
    result = df.copy()
    if {"year", "week"}.issubset(result.columns):
        result = result.sort_values(["year", "week"], ascending=False)
        result = result.drop_duplicates(subset=[c for c in ("unit", "system", "signal") if c in result.columns])
    return result


@lru_cache(maxsize=32)
def _events_for_signal_cached(
    client: str,
    cache_key: str,
    unit: str,
    signal: str,
) -> pd.DataFrame:
    """Return materialized event intervals for one unit/signal.

    Signal evidence is requested by both the signal table and the selected
    chart.  Cache the filtered slice so the multi-million-row event frame is
    not scanned twice for the same selection.
    """
    events = _snapshot_events(load_telemetry_snapshot(client))
    if events.empty or "unit" not in events.columns:
        return pd.DataFrame()
    signal_col = "signal" if "signal" in events.columns else "feature"
    if signal_col not in events.columns:
        return pd.DataFrame()
    mask = (
        events["unit"].astype(str).eq(str(unit))
        & events[signal_col].astype(str).str.strip().str.casefold().eq(str(signal).strip().casefold())
    )
    return events.loc[mask].copy()


def _aggregate_event_stats(events: pd.DataFrame) -> dict:
    """Aggregate event counts per unit and signal.

    Pure on purpose: the cached wrapper below reloads the snapshot from disk, which
    made this logic impossible to exercise with an in-memory snapshot and silently
    returned zeros for any caller that built one.
    """
    if events is None or events.empty:
        return {}
    feature_col = "feature" if "feature" in events.columns else "signal"
    if "unit" not in events.columns or feature_col not in events.columns:
        return {}
    columns = [
        column for column in (
            "unit", feature_col, "event_id", "event_type_weighted", "duration_minutes"
        ) if column in events.columns
    ]
    frame = events[columns].copy()
    frame["__signal_key"] = frame[feature_col].astype(str).str.strip().str.casefold()
    frame["__warning"] = frame.get(
        "event_type_weighted", pd.Series("", index=frame.index)
    ).astype(str).str.casefold().eq("warning")
    grouped = frame.groupby(["unit", "__signal_key"], sort=False)
    stats = grouped.size().rename("total_events").to_frame()
    if "event_id" in frame.columns:
        stats["total_events"] = grouped["event_id"].nunique()
    stats["warnings"] = grouped["__warning"].sum()
    if "duration_minutes" in frame.columns:
        stats["longest_episode"] = grouped["duration_minutes"].max()
    return stats.to_dict("index")


@lru_cache(maxsize=8)
def _event_stats_cached(client: str, cache_key: str) -> dict:
    """Aggregate event counts once per materialized snapshot."""
    return _aggregate_event_stats(_snapshot_events(load_telemetry_snapshot(client)))


def _event_stats(snapshot: "TelemetrySnapshot") -> dict:
    """Event stats for a snapshot, using its own frame when it carries one.

    A snapshot built in memory (tests, ad-hoc analysis) must be aggregated directly;
    only a snapshot materialized from disk can go through the cache.
    """
    events = _snapshot_events(snapshot)
    if events is not None and not events.empty:
        return _aggregate_event_stats(events)
    return _event_stats_cached(snapshot.client, snapshot.cache_key)


def filter_fleet_snapshot(
    snapshot: TelemetrySnapshot,
    model: Optional[str] = None,
    statuses: Optional[Iterable[str]] = None,
    systems: Optional[Iterable[str]] = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Apply presentation filters consistently to unit and system tables."""
    units = snapshot.unit_health.copy()
    systems_df = snapshot.system_health.copy()
    allowed_statuses = set(statuses or [])
    allowed_systems = set(systems or [])

    if model and model != "ALL":
        selected_units = [u for u, m in snapshot.equipment_models.items() if m == model]
        units = units[units.get("unit", pd.Series(dtype=str)).isin(selected_units)]
    if allowed_statuses and "overall_status" in units.columns:
        units = units[units["overall_status"].isin(allowed_statuses)]
    if allowed_systems and "system" in systems_df.columns:
        systems_df = systems_df[systems_df["system"].map(translate_system).isin(allowed_systems)]
    if "unit" in units.columns and "unit" in systems_df.columns:
        systems_df = systems_df[systems_df["unit"].isin(units["unit"].tolist())]
    return units, systems_df


def _text(row: Any, *fields: str) -> Optional[str]:
    if row is None:
        return None
    for field in fields:
        try:
            value = localized_value(row, field, "")
        except AttributeError:
            value = ""
        if value is not None and not pd.isna(value) and str(value).strip():
            return str(value)
    return None


# Rewrites that keep internal score/confidence numbers out of client-facing IA text. Each rule is
# (pattern, Spanish replacement, English replacement); the replacement follows the UI language, so a
# match never injects a word of the other language into the sentence.
_SCORE = r"\d+(?:[.,]\d+)?"
_OF_SCORE_ES = rf"(?:\s*(?:/|sobre|de)\s*{_SCORE})?"
_OF_SCORE_EN = rf"(?:\s*(?:/|out\s+of)\s*{_SCORE})?"
_SHARED_RULES = (
    (rf"\b(?:un|una)\s+puntaje\s+de\s+prioridad\s*(?:de|del|:)?\s*{_SCORE}", "una prioridad asignada", "an assigned priority"),
    (rf"\bpuntaje\s+de\s+prioridad\s*(?:de|del|:)?\s*{_SCORE}", "prioridad asignada", "assigned priority"),
    (rf"\b(?:puntaje\s+de\s+riesgo|puntaje\s+riesgo|risk\s+score)\s*(?:de|del|:)?\s*{_SCORE}{_OF_SCORE_ES}",
     "nivel de riesgo", "risk level"),
    (rf"\bscores?\s+de\s+riesgo\b[^.;]*?{_SCORE}{_OF_SCORE_ES}", "niveles de riesgo", "risk levels"),
    (rf"\b(?:riesgo|risk)\s+(?:constante\s+|alto\s+|elevado\s+|crítico\s+)?(?:de|del|en)\s*{_SCORE}{_OF_SCORE_ES}",
     "riesgo elevado", "elevated risk"),
    (rf"\b(?:confianza|confidence)\s*(?:(?:del|de)\s*)?{_SCORE}(?:\s*(?:/|sobre)\s*{_SCORE}|\s*%)?"
     rf"(?:\s*(?:y|a)\s*{_SCORE}\s*%)?", "evidencia disponible", "available evidence"),
    (r"\b(?:criticidad|criticality)(?:\s+es|\s+de|\s*:)?\s*\d+",
     "criticidad definida por el análisis", "criticality defined by the analysis"),
    (rf"\briesgos?\s+(?:de\s+)?{_SCORE}(?:\s+y\s+{_SCORE})+(?:\s+respectivamente)?", "niveles de riesgo", "risk levels"),
    (rf"\b(?:oscila(?:ndo)?|varía)\s+entre\s+{_SCORE}\s*%?\s*(?:y|a)\s*{_SCORE}\s*%?",
     "se mantiene en un rango", "stays within a range"),
)
# English phrasings of the same things; only used when the UI is in English (they would never match
# the Spanish text, and Spanish output must stay exactly as before).
_ENGLISH_RULES = (
    (rf"\b(?:a|an)\s+priority\s+score\s*(?:of|:)?\s*{_SCORE}", "an assigned priority"),
    (rf"\bpriority\s+score\s*(?:of|:)?\s*{_SCORE}", "assigned priority"),
    (rf"\b(?:risk\s+score|risk\s+rating)\s*(?:of|:|is|was)?\s*{_SCORE}{_OF_SCORE_EN}", "risk level"),
    (rf"\brisk\s+scores?\b[^.;]*?{_SCORE}{_OF_SCORE_EN}", "risk levels"),
    (rf"\b(?:(?:constant|high|elevated|critical)\s+)?risk\s+(?:of|at|in)\s*{_SCORE}{_OF_SCORE_EN}", "elevated risk"),
    (rf"\bconfidence\s*(?:of\s*)?{_SCORE}(?:\s*(?:/|out\s+of)\s*{_SCORE}|\s*%)?(?:\s*(?:and|to)\s*{_SCORE}\s*%)?",
     "available evidence"),
    (r"\bcriticality(?:\s+is|\s+of|\s*:)?\s*\d+", "criticality defined by the analysis"),
    (rf"\brisks?\s+(?:of\s+)?{_SCORE}(?:\s+and\s+{_SCORE})+(?:\s+respectively)?", "risk levels"),
    (rf"\b(?:ranges?|ranging|oscillat(?:es|ing)|varies)\s+between\s+{_SCORE}\s*%?\s*(?:and|to)\s*{_SCORE}\s*%?",
     "stays within a range"),
)


def client_facing_text(value: Any, signal_registry: Optional[Dict[str, str]] = None) -> str:
    """Hide internal score/confidence numbers from materialized IA text."""
    text = "" if value is None or (isinstance(value, float) and pd.isna(value)) else str(value)
    if not text.strip():
        return ""
    english = current_language() == "en"
    if english:
        for pattern, replacement in _ENGLISH_RULES:
            text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    for pattern, spanish, english_replacement in _SHARED_RULES:
        text = re.sub(pattern, english_replacement if english else spanish, text, flags=re.IGNORECASE)
    text = re.sub(r"\s+([,.;])", r"\1", text)
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    text = re.sub(r"\b(?:confianza|confidence)\b",
                  "evidence consistency" if english else "consistencia de la evidencia", text, flags=re.IGNORECASE)
    if english:
        # The comment is already English: signal names get their English label and the Spanish
        # "Engine -> Motor" style rewrites below must not run on it.
        for raw, label in sorted((signal_registry or {}).items(), key=lambda item: len(str(item[0])), reverse=True):
            if raw and label and raw != vocab(label):
                text = re.sub(rf"\b{re.escape(str(raw))}\b", str(vocab(label)), text)
        for label in set(vocab(v) for v in (signal_registry or {}).values()):
            if label:
                text = text.replace(f"{label} ({label})", str(label))
        return text
    # Algunos comentarios materializados conservan el nombre legible en inglés
    # aunque la tabla ya utilice la traducción del registro de señales.
    english_signal_aliases = {
        "Transmission Slip": "Deslizamiento de la transmisión",
    }
    for english_name, display_name in english_signal_aliases.items():
        text = re.sub(rf"\b{re.escape(english_name)}\b", display_name, text, flags=re.IGNORECASE)
    for raw, label in sorted((signal_registry or {}).items(), key=lambda item: len(str(item[0])), reverse=True):
        if raw and label and raw != label:
            text = re.sub(rf"\b{re.escape(str(raw))}\b", str(label), text)
    for raw_system, label in {
        "Engine": "Motor", "Transmission": "Transmisión", "Brakes": "Frenos", "Steering": "Dirección",
    }.items():
        text = re.sub(rf"\b{raw_system}\b", label, text)
    # Al traducir una referencia con formato "nombre (alias)" ambos lados
    # pueden quedar iguales; conservar una sola mención mejora la lectura.
    for label in set((signal_registry or {}).values()) | set(english_signal_aliases.values()):
        if label:
            text = text.replace(f"{label} ({label})", str(label))
    return text


def _comment_text(row: Any, signal_registry: Optional[Dict[str, str]], *fields: str) -> Optional[str]:
    value = _text(row, *fields)
    cleaned = client_facing_text(value, signal_registry)
    return cleaned or None


def _comment_row(df: pd.DataFrame, key: str, value: Any, **filters: Any) -> Optional[pd.Series]:
    if df.empty or key not in df.columns:
        return None
    rows = df[df[key] == value]
    for filter_key, filter_value in filters.items():
        if filter_key in rows.columns:
            rows = rows[rows[filter_key] == filter_value]
    return rows.iloc[0] if not rows.empty else None


_SIGNAL_STATUSES = {"Normal", "Alerta", "Anormal", "InsufficientData"}


def _materialized_signal_status(
    snapshot: TelemetrySnapshot,
    unit: str,
    raw_system: str,
    signal: str,
    fallback_status: Any,
    reference_row: Any = None,
) -> str:
    """Return the status from the same materialized evaluation as the system.

    ``deviation_summary`` and ``ai_signal_comments`` are both pipeline outputs,
    but they can be written a few minutes apart.  The system card is based on
    ``system_health`` while the signal table historically used only
    ``deviation_summary``.  When a current signal comment is available, use its
    materialized status so the two views cannot disagree for the same signal.
    Older comments from a previous run are ignored when an evaluation timestamp
    is available; the deviation status remains the safe fallback.
    """
    fallback = str(fallback_status or "InsufficientData")
    if fallback not in _SIGNAL_STATUSES:
        fallback = "InsufficientData"
    comment = _comment_row(
        snapshot.signal_comments,
        "signal",
        signal,
        unit=unit,
        system=raw_system,
    )
    comment_status = _text(comment, "status")
    if comment is None or comment_status not in _SIGNAL_STATUSES:
        return fallback

    # Prefer the comment only when it belongs to the manifest period.  This is
    # also a guard for legacy rows that do not carry an execution timestamp.
    comment_year = _text(comment, "evaluation_year", "year")
    comment_week = _text(comment, "evaluation_week", "week")
    manifest_year = _text(snapshot.manifest, "evaluation_year")
    manifest_week = _text(snapshot.manifest, "evaluation_week")
    if (
        comment_year and comment_week and manifest_year and manifest_week
        and (str(comment_year), str(comment_week)) != (str(manifest_year), str(manifest_week))
    ):
        return fallback

    # The AI comment may be generated shortly after system_health.  Accept it
    # only when it belongs to that same evaluation; this prevents an old partial
    # run from changing the status shown for a current signal.
    comment_ts = pd.to_datetime(
        _text(comment, "evaluation_timestamp", "execution_timestamp"),
        errors="coerce",
        utc=True,
    )
    reference_ts = pd.to_datetime(
        _text(reference_row, "evaluation_timestamp", "execution_timestamp")
        or _text(snapshot.manifest, "execution_timestamp"),
        errors="coerce",
        utc=True,
    )
    if pd.notna(comment_ts) and pd.notna(reference_ts):
        if abs(comment_ts - reference_ts) > pd.Timedelta(minutes=15):
            return fallback
    return comment_status


def build_fleet_priority_rows(
    snapshot: TelemetrySnapshot,
    unit_health: Optional[pd.DataFrame] = None,
    system_health: Optional[pd.DataFrame] = None,
) -> list[dict]:
    """Build the executive priority table from existing health results."""
    units = (unit_health if unit_health is not None else snapshot.unit_health).copy()
    systems = (system_health if system_health is not None else snapshot.system_health).copy()
    if units.empty:
        return []

    systems = systems.copy()
    if not systems.empty and "system_score" in systems.columns:
        systems = systems.sort_values("system_score", ascending=False)
    rows = []
    deviation = _latest_per_signal(snapshot.deviation)
    for _, unit_row in units.sort_values("priority_score", ascending=False, na_position="last").iterrows():
        unit = unit_row.get("unit", "")
        unit_systems = systems[systems.get("unit", pd.Series(dtype=str)) == unit] if not systems.empty else pd.DataFrame()
        top_system = unit_systems.iloc[0] if not unit_systems.empty else None
        unit_dev = deviation[deviation.get("unit", pd.Series(dtype=str)) == unit] if not deviation.empty else pd.DataFrame()
        top_signal = None
        if top_system is not None and _text(top_system, "top_signal"):
            top_signal = _text(top_system, "top_signal")
        elif not unit_dev.empty and "risk_score" in unit_dev.columns:
            top_signal = unit_dev.sort_values("risk_score", ascending=False).iloc[0].get("signal")
        comment = _comment_row(snapshot.unit_comments, "unit", unit)
        rows.append({
            "unit": unit,
            "model": snapshot.equipment_models.get(unit, "N/D"),
            "overall_status": unit_row.get("overall_status", "InsufficientData"),
            "priority_score": round(float(unit_row.get("priority_score", 0) or 0), 1),
            "systems_in_alert": int((unit_row.get("n_anormal_systems", 0) or 0) + (unit_row.get("n_alerta_systems", 0) or 0)),
            "top_system": translate_system(top_system.get("system", "-")) if top_system is not None else "-",
            "top_system_raw": top_system.get("system", "") if top_system is not None else "",
            "top_system_status": top_system.get("system_status", "-") if top_system is not None else "-",
            "top_system_score": round(float(top_system.get("system_score", 0) or 0), 1) if top_system is not None else 0,
            "top_system_confidence": round(float(top_system.get("confidence", 0) or 0), 1) if top_system is not None else 0,
            "top_signal": top_signal or "-",
            "top_signal_display": snapshot.signal_registry.get(top_signal, translate_signal(top_signal or "-")),
            "urgency": _text(comment, "urgency") or "-",
            "description": _comment_text(comment, snapshot.signal_registry, "description", "comment") or client_facing_text(_text(unit_row, "executive_summary"), snapshot.signal_registry) or t("telemetry_callbacks.operando_dentro_de_parametros_normales"),
            "explaining": _comment_text(comment, snapshot.signal_registry, "explaining"),
            "recommended_action": _comment_text(comment, snapshot.signal_registry, "recommended_action"),
        })
    return rows


def build_fleet_matrix_rows(
    snapshot: TelemetrySnapshot,
    unit_health: Optional[pd.DataFrame] = None,
    system_health: Optional[pd.DataFrame] = None,
    visible_systems: Optional[list[str]] = None,
) -> tuple[list[dict], list[str]]:
    """Build the single fleet matrix used by the client-facing fleet report.

    Internal scores are used only to order rows.  Every system cell keeps the
    materialized state and its system-level IA action in a tooltip, matching the
    compact component matrix used by the oil report.
    """
    units = (unit_health if unit_health is not None else snapshot.unit_health).copy()
    systems = (system_health if system_health is not None else snapshot.system_health).copy()
    if units.empty:
        return [], []

    all_systems = sorted({translate_system(value) for value in systems.get("system", pd.Series(dtype=str)).dropna()})
    selected = [value for value in (visible_systems or all_systems) if value in all_systems]
    if not selected:
        selected = all_systems

    status_order = {"InsufficientData": 0, "Normal": 1, "Alerta": 2, "Anormal": 3}
    units["_severity"] = units.get("overall_status", pd.Series("InsufficientData", index=units.index)).map(status_order).fillna(0)
    units = units.sort_values(
        ["_severity", "priority_score"] if "priority_score" in units.columns else ["_severity"],
        ascending=[False, False] if "priority_score" in units.columns else [False],
        na_position="last",
    )

    system_lookup = {}
    for _, row in systems.iterrows():
        unit = row.get("unit")
        display = translate_system(row.get("system", ""))
        if unit and display:
            comment = _comment_row(snapshot.system_comments, "system", row.get("system"), unit=unit)
            system_lookup[(unit, display)] = {
                "status": row.get("system_status", "InsufficientData"),
                "action": _comment_text(comment, snapshot.signal_registry, "recommended_action")
                    or t("telemetry_report.sin_accion_recomendada_registrada"),
                "raw": row.get("system", ""),
                "score": float(row.get("system_score", 0) or 0),
            }

    rows = []
    for _, unit_row in units.iterrows():
        unit = unit_row.get("unit", "")
        item = {
            "unit": unit,
            "model": snapshot.equipment_models.get(unit, "N/D"),
            "overall_status": unit_row.get("overall_status", "InsufficientData"),
            "_system_map": {},
            "_system_actions": {},
        }
        for display in selected:
            cell = system_lookup.get((unit, display), {
                "status": "InsufficientData",
                "action": t("telemetry_report.no_system_evidence"),
                "raw": "",
                "score": 0,
            })
            item[display] = cell["status"]
            item["_system_map"][display] = cell["raw"]
            item["_system_actions"][display] = cell["action"]
        top = max(
            (system_lookup.get((unit, display)) for display in all_systems),
            key=lambda value: (status_order.get(value.get("status"), 0), value.get("score", 0)) if value else (0, 0),
            default=None,
        )
        item["_top_system_raw"] = top.get("raw", "") if top else ""
        rows.append(item)
    return rows, selected


def build_system_rows(snapshot: TelemetrySnapshot, unit: str) -> list[dict]:
    """Build system rows with existing score, confidence and signal evidence."""
    if snapshot.system_health.empty or "unit" not in snapshot.system_health.columns:
        return []
    systems = snapshot.system_health[snapshot.system_health["unit"] == unit].copy()
    if systems.empty:
        return []
    deviation = _latest_per_signal(snapshot.deviation)
    rows = []
    for _, row in systems.sort_values("system_score", ascending=False, na_position="last").iterrows():
        raw_system = row.get("system", "")
        system_dev = deviation[(deviation.get("unit", pd.Series(dtype=str)) == unit) & (deviation.get("system", pd.Series(dtype=str)) == raw_system)] if not deviation.empty else pd.DataFrame()
        alert_count = 0
        if not system_dev.empty:
            for _, signal_row in system_dev.iterrows():
                signal_status = _materialized_signal_status(
                    snapshot,
                    unit,
                    raw_system,
                    signal_row.get("signal", ""),
                    signal_row.get("status", "InsufficientData"),
                    reference_row=row,
                )
                alert_count += int(signal_status in {"Alerta", "Anormal"})
        comment = _comment_row(snapshot.system_comments, "system", raw_system, unit=unit)
        rows.append({
            "system": translate_system(raw_system),
            "system_raw": raw_system,
            "system_status": row.get("system_status", "InsufficientData"),
            "system_score": round(float(row.get("system_score", 0) or 0), 1),
            "confidence": round(float(row.get("confidence", 0) or 0), 1),
            "signals_in_alert": alert_count,
            "top_signal": _text(row, "top_signal") or "-",
            "top_signal_display": snapshot.signal_registry.get(_text(row, "top_signal"), translate_signal(_text(row, "top_signal") or "-")),
            "n_techniques_triggered": row.get("n_techniques_triggered", 0),
            "description": _comment_text(comment, snapshot.signal_registry, "description", "comment") or client_facing_text(_text(row, "explanation"), snapshot.signal_registry),
            "explaining": _comment_text(comment, snapshot.signal_registry, "explaining"),
            "recommended_action": _comment_text(comment, snapshot.signal_registry, "recommended_action"),
        })
    return rows


def build_signal_rows(snapshot: TelemetrySnapshot, unit: str, system: str) -> list[dict]:
    """Build signal rows with existing deviation, event and trend metrics."""
    if snapshot.deviation.empty:
        return []
    raw_system = next((key for key, value in {
        "Engine": "Motor", "Transmission": "Transmisión", "Brakes": "Frenos", "Steering": "Dirección"
    }.items() if value == system), system)
    dev = snapshot.deviation[(snapshot.deviation.get("unit", pd.Series(dtype=str)) == unit) & (snapshot.deviation.get("system", pd.Series(dtype=str)) == raw_system)].copy()
    dev = _latest_per_signal(dev)
    if dev.empty:
        return []
    trends = snapshot.trends.copy()
    event_stats = _event_stats(snapshot)
    system_health = snapshot.system_health[
        (snapshot.system_health.get("unit", pd.Series(dtype=str)) == unit)
        & (snapshot.system_health.get("system", pd.Series(dtype=str)) == raw_system)
    ] if not snapshot.system_health.empty else pd.DataFrame()
    system_health_row = system_health.iloc[0] if not system_health.empty else None
    rows = []
    for _, row in dev.sort_values("risk_score", ascending=False, na_position="last").iterrows():
        signal = row.get("signal", "")
        stats = event_stats.get((unit, str(signal).strip().casefold()), {})
        trend_rows = trends[(trends.get("unit", pd.Series(dtype=str)) == unit) & (trends.get("signal", pd.Series(dtype=str)) == signal)] if not trends.empty else pd.DataFrame()
        if not trend_rows.empty and {"is_significant", "is_good_fit"}.issubset(trend_rows.columns):
            good_trends = trend_rows[(trend_rows["is_significant"] == True) & (trend_rows["is_good_fit"] == True)]
        else:
            good_trends = pd.DataFrame()
        best_trend = good_trends.sort_values("r2", ascending=False).iloc[0] if not good_trends.empty else None
        comment = _comment_row(snapshot.signal_comments, "signal", signal, unit=unit, system=raw_system)
        display_status = _materialized_signal_status(
            snapshot,
            unit,
            raw_system,
            signal,
            row.get("status", "InsufficientData"),
            reference_row=system_health_row,
        )
        rows.append({
            "signal": snapshot.signal_registry.get(signal, translate_signal(signal)),
            "signal_raw": signal,
            "status": display_status,
            "risk_score": round(float(row.get("risk_score", 0) or 0), 1),
            "confidence_score": round(float(row.get("confidence_score", 0) or 0), 1),
            "abnormal_pct": round(float(row.get("abnormal_pct", 0) or 0), 2),
            "abnormal_pct_display": f"{float(row.get('abnormal_pct', 0) or 0):.2f}%",
            "total_minutes_evaluated": row.get("total_minutes_evaluated", 0),
            "total_events": int(stats.get("total_events", 0) or 0),
            "warnings": int(stats.get("warnings", 0) or 0),
            "longest_episode": int(stats.get("longest_episode", 0) or 0),
            "trend_detected": t("common.yes") if best_trend is not None else t("common.no"),
            "trend_direction": translate_trend(best_trend.get("trend_interpretation", "-")) if best_trend is not None else "-",
            "trend_formula": f"{float(best_trend.get('slope_per_day', 0)):+.2f}/día (R²={float(best_trend.get('r2', 0)):.2f})" if best_trend is not None else "-",
            "description": _comment_text(comment, snapshot.signal_registry, "description", "comment") or t("telemetry_report.sin_comentario_ia_disponible"),
            "explaining": _comment_text(comment, snapshot.signal_registry, "explaining"),
            "unit_label": snapshot.signal_metadata.get(signal, {}).get("unit", ""),
        })
    return rows


def format_urgency(value: Any) -> str:
    return {
        "routine": t("telemetry_report.rutina"),
        "monitor": t("telemetry_report.monitorear"),
        "schedule_inspection": t("telemetry_report.programar_inspeccion"),
        "immediate": t("telemetry_report.accion_inmediata"),
    }.get(str(value), str(value or "-"))

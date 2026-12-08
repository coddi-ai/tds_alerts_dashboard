"""Test support: a small, self-contained Alerts V2 world written under ``tmp_path``.

The tests of the V2 page never read the sample data of the repository: they build the tables the
pipeline would write (alerts, evidence, AI analyses, pre-alerts, component status, daily summaries,
minute signals, limits, events, oil) with a handful of alerts whose every field is known, and point
``config/alerts_v2.yaml``'s loader at them. The folder names below are NOT the ones of the real
sources (``test/``, ``_prueba_modelo_v2/``): the code must follow the config file, nothing else.

Alerts (all times UTC; Chile is UTC-3 in November):

| alert_id | unit | kind | first_observed_at | alert_date (Chile day) |
|---|---|---|---|---|
| al_sig_eng | T_18 | telemetry signal, ENGINE, coolant_temp_c, fraction rule, HIGH | 2026-11-10 14:00 | 2026-11-10 |
| al_sig_trans | T_18 | telemetry signal, TRANSMISSION (powertrain) | 2026-11-12 15:00 | 2026-11-12 |
| al_sig_late | T_20 | telemetry signal, ENGINE, signal without catalogue subsystem | 2026-11-12 01:30 | 2026-11-11 (Chile) |
| al_oil_eng | T_20 | oil, ENGINE, sample S-100 | 2026-11-09 12:00 | 2026-11-09 |
| al_multi | T_18 | multi-technique, oil trigger S-101, corroborated by telemetry | 2026-11-11 12:00 | 2026-11-11 |
| al_failed_ai | T_20 | telemetry signal, ENGINE, only a FAILED analysis | 2026-11-13 13:00 | 2026-11-13 |
| al_emin_evt | BULL-035 | (emin) telemetry event cluster | 2026-11-17 15:43 | 2026-11-17 |
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

REPO = Path(__file__).resolve().parents[1]
OIL_COMPARTMENTS = REPO / "config" / "alert_oil_compartments_v2.yaml"

UTC = "UTC"


def ts(value: str) -> pd.Timestamp:
    return pd.Timestamp(value, tz=UTC)


def write_parquet(path: Path, frame: pd.DataFrame, schema: Optional[pa.Schema] = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(frame, schema=schema, preserve_index=False)
    pq.write_table(table, path)
    return path


# ----------------------------------------------------------------------------- config
def config_text(*, enabled: bool = True) -> str:
    return yaml.safe_dump(
        {
            "enabled": enabled,
            "sources": {
                "set_a": {"alerts": "v2/{client}/alerts_a", "pre_alerts": "v2/{client}/pre_a"},
                "set_b": {"alerts": "v2/{client}/alerts_b"},
            },
            "telemetry": {"default": "v2/{client}/telemetry"},
            "minute_series": {
                "path": "v2/{client}/wide",
                "state_column": "Estado",
                "state_aliases": {"OPERACIONAL": "OPERATIONAL", "RALENTI": "IDLE", "ND": "UNKNOWN"},
                "clients": {"emin": {"state_column": "EstadoMaquina", "state_aliases": {}}},
            },
            "live_limits": "v2/{client}/live_limits",
            "oil_compartments": str(OIL_COMPARTMENTS),
            "clients": {
                "cda": {"alert_source": "set_a"},
                "emin": {"alert_source": "set_a", "telemetry": "v2/emin/events_only"},
            },
        },
        sort_keys=False,
    )


# ----------------------------------------------------------------------------- alerts
ALERT_COLUMNS = [
    "alert_id", "client", "unit_id", "asset_id", "equipment_type", "component", "position", "alert_group",
    "component_display_es", "component_criticality", "alert_type", "trigger_source", "trigger_pre_alert_id",
    "trigger_detection_type", "corroboration_status", "severity", "priority", "raise_reason", "repeat_count",
    "previous_alert_id", "first_observed_at", "last_observed_at", "alert_date", "raised_at", "n_pre_alerts",
    "n_pre_alerts_telemetry", "n_pre_alerts_oil", "detection_types", "subjects", "subject_labels", "title",
    "summary", "policy_id", "policy_version", "reference_version", "run_id",
]


def alert_row(
    alert_id: str, *, client: str = "cda", unit: str, component: str = "ENGINE", display: str = "Motor",
    position: str = "ALL", alert_type: str = "TELEMETRY", trigger_source: Optional[str] = None,
    pre_alert: Optional[str] = None, detection: str = "LIMIT_FRACTION", corroboration: str = "NONE",
    severity: str = "HIGH", first: str, last: Optional[str] = None, alert_date: str,
    subjects: Iterable[str] = (), labels: Optional[Iterable[str]] = None, summary: Optional[str] = None,
) -> Dict[str, Any]:
    source = trigger_source or ("OIL" if alert_type == "OIL" else "TELEMETRY")
    subjects = list(subjects)
    return {
        "alert_id": alert_id, "client": client, "unit_id": unit, "asset_id": unit, "equipment_type": "TRUCK",
        "component": component, "position": position, "alert_group": component, "component_display_es": display,
        "component_criticality": "HIGH", "alert_type": alert_type, "trigger_source": source,
        "trigger_pre_alert_id": pre_alert, "trigger_detection_type": detection, "corroboration_status": corroboration,
        "severity": severity, "priority": "P2", "raise_reason": "NEW", "repeat_count": 1, "previous_alert_id": None,
        "first_observed_at": ts(first), "last_observed_at": ts(last or first), "alert_date": pd.Timestamp(alert_date).date(),
        "raised_at": ts(first), "n_pre_alerts": 1, "n_pre_alerts_telemetry": 1 if source == "TELEMETRY" else 0,
        "n_pre_alerts_oil": 1 if source == "OIL" else 0, "detection_types": [detection], "subjects": subjects,
        "subject_labels": list(labels) if labels is not None else subjects,
        "title": f"title {alert_id}", "summary": summary if summary is not None else f"summary {alert_id}",
        "policy_id": "p", "policy_version": "1", "reference_version": "r", "run_id": "run",
    }


def evidence_row(
    alert_id: str, evidence_id: str, *, role: str, ref_type: str, keys: Dict[str, Any], start: str,
    end: Optional[str] = None, pre_alert: Optional[str] = None, client: str = "cda",
) -> Dict[str, Any]:
    return {
        "alert_id": alert_id, "evidence_id": evidence_id, "client": client, "role": role, "source": "TELEMETRY",
        "pre_alert_id": pre_alert, "ref_type": ref_type, "dataset": "d", "partitions": [], "dataset_version": "1",
        "keys": json.dumps(keys), "time_start": ts(start), "time_end": ts(end or start), "snapshot": "{}",
        "label": evidence_id, "added_at": ts(start), "is_revised": False,
    }


def analysis_row(alert_id: str, analysis_id: str, *, language: str = "es", status: str = "OK", text: Optional[str],
                 generated: str, client: str = "cda") -> Dict[str, Any]:
    return {
        "analysis_id": analysis_id, "client": client, "alert_id": alert_id, "language": language, "status": status,
        "text": text, "model": "m", "prompt_id": "p", "prompt_version": "1", "input_hash": "h", "input_evidence_ids": [],
        "generated_at": ts(generated), "error": None if status == "OK" else "boom", "tokens_in": 1, "tokens_out": 1,
    }


def pre_alert_row(
    pre_alert_id: str, *, client: str = "cda", unit: str, component: str = "ENGINE", position: str = "ALL",
    subsystem: Optional[str] = None, source: str = "TELEMETRY", rule_id: str = "T_LIMIT_FRACTION_HOUR",
    severity: str = "HIGH", observed: str, score: Optional[float] = None, threshold: Optional[float] = None,
    metrics: Optional[Dict[str, Any]] = None, limits_version: Optional[str] = "v1", signal: str = "coolant_temp_c",
) -> Dict[str, Any]:
    return {
        "pre_alert_id": pre_alert_id, "content_hash": "h", "client": client, "unit_id": unit, "component": component,
        "position": position, "subsystem": subsystem, "source": source, "detection_type": "LIMIT_FRACTION",
        "rule_id": rule_id, "rule_version": "1", "severity": severity, "severity_rank": 3, "subject_type": "SIGNAL",
        "subject_ids": [signal], "subject_labels": [signal], "finding": "ABOVE", "observed_start": ts(observed),
        "observed_end": ts(observed), "observed_at": ts(observed), "time_precision": "MINUTE", "available_at": ts(observed),
        "first_detected_at": ts(observed), "last_computed_at": ts(observed), "score": score, "threshold": threshold,
        "metrics": json.dumps(metrics or {}), "summary": "s", "evidence_refs": "[]", "limits_version": limits_version,
        "run_id": "run", "reference_version": "r", "contract_version": "1",
    }


# ----------------------------------------------------------------------------- the world
@dataclass
class World:
    root: Path                  # the data root (DASHBOARD_DATA_ROOT)
    config_path: Path

    def alerts_dir(self, client: str = "cda", source: str = "alerts_a") -> Path:
        return self.root / "v2" / client / source

    def telemetry_dir(self, client: str = "cda") -> Path:
        return self.root / "v2" / client / "telemetry"


def build_world(tmp_path: Path, monkeypatch, *, enabled: bool = True, partitioned_evidence: bool = True,
                with_minutes: bool = True) -> World:
    """Write the V2 world under ``tmp_path`` and aim the code at it (config file + data root)."""
    from src.data import loaders
    from src.data.alerts_v2 import config, frame as frame_v2, store

    root = tmp_path / "data"
    root.mkdir()
    config_path = tmp_path / "alerts_v2.yaml"
    config_path.write_text(config_text(enabled=enabled), encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATH", config_path)
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(root))
    monkeypatch.delenv(config.ENABLED_ENV, raising=False)
    monkeypatch.delenv(config.SOURCES_ENV, raising=False)
    config._cache.update(key=None, value=None)
    world = World(root=root, config_path=config_path)

    _write_cda(world, partitioned_evidence=partitioned_evidence, with_minutes=with_minutes)
    _write_emin(world)
    _write_oil(world)

    store.clear_caches()
    frame_v2.clear_caches()
    for name in ("_load_oil_classified_cached",):
        cached = getattr(loaders, name, None)
        if hasattr(cached, "cache_clear"):
            cached.cache_clear()
    return world


def clear_caches() -> None:
    from src.data.alerts_v2 import evidence, frame as frame_v2, store, telemetry

    store.clear_caches()
    frame_v2.clear_caches()
    for module in (telemetry, evidence):
        for value in vars(module).values():
            if hasattr(value, "cache_clear"):
                value.cache_clear()


ANALYSIS_WITH_HEADERS = (
    "Alerta: Temperatura de refrigerante alta\n"
    "Fuente: Telemetría\n"
    "Severidad: Alta | Prioridad: P2\n"
    "Análisis: La temperatura del refrigerante superó el límite condenatorio.\n"
    "Segunda línea del diagnóstico.\n"
    "Hechos observados y evidencia:\n- 63 % del tiempo sobre el límite\n"
    "Contexto de decisión: revisar hoy.\n"
    "Comprobaciones recomendadas:\n- Revisar el nivel de refrigerante\n- Inspeccionar el radiador\n"
    "Limitaciones: sin datos de aceite.\n"
    "Acción: detener la unidad\n"
)
ANALYSIS_NO_HEADERS = "Texto libre sin secciones: la transmisión muestra una temperatura alta sostenida."


def _write_cda(world: World, *, partitioned_evidence: bool, with_minutes: bool) -> None:
    alerts = [
        alert_row("al_sig_eng", unit="T_18", pre_alert="pre_sig_eng", first="2026-11-10 14:00", alert_date="2026-11-10",
                  subjects=["coolant_temp_c"], labels=["Temperatura de refrigerante"]),
        alert_row("al_sig_trans", unit="T_18", component="TRANSMISSION", display="Transmisión", pre_alert="pre_sig_trans",
                  first="2026-11-12 15:00", alert_date="2026-11-12", severity="MEDIUM", subjects=["trans_oil_temp_c"]),
        alert_row("al_sig_late", unit="T_20", pre_alert="pre_sig_late", first="2026-11-12 01:30", alert_date="2026-11-11",
                  severity="MEDIUM", subjects=["mystery_sig"]),
        alert_row("al_oil_eng", unit="T_20", alert_type="OIL", detection="OIL_ANOMALY", first="2026-11-09 12:00",
                  alert_date="2026-11-09", subjects=["S-100"], labels=["Desgaste de metales"]),
        alert_row("al_multi", unit="T_18", alert_type="MULTI_TECHNIQUE", trigger_source="OIL", detection="OIL_ANOMALY",
                  corroboration="CORROBORATED", first="2026-11-11 12:00", alert_date="2026-11-11", subjects=["S-101"],
                  labels=["Contaminación"]),
        alert_row("al_failed_ai", unit="T_20", pre_alert="pre_sig_failed", first="2026-11-13 13:00", alert_date="2026-11-13",
                  severity="LOW", subjects=["coolant_temp_c"]),
    ]
    out = world.alerts_dir()
    write_parquet(out / "alerts.parquet", pd.DataFrame(alerts, columns=ALERT_COLUMNS))

    evidence = [
        evidence_row("al_sig_eng", "e1", role="TRIGGER", ref_type="TELEMETRY_SIGNAL_WINDOW", keys={"signal_ids": ["coolant_temp_c"]},
                     start="2026-11-10 13:30", end="2026-11-10 14:00", pre_alert="pre_sig_eng"),
        evidence_row("al_sig_eng", "e2", role="SUPPORT", ref_type="TELEMETRY_SIGNAL_WINDOW", keys={"signal_ids": ["coolant_pressure_psi"]},
                     start="2026-11-10 13:30", end="2026-11-10 14:00"),
        evidence_row("al_oil_eng", "e3", role="TRIGGER", ref_type="OIL_SAMPLE", keys={"sample_number": "S-100"}, start="2026-11-09 12:00"),
        evidence_row("al_multi", "e4", role="TRIGGER", ref_type="OIL_SAMPLE", keys={"sample_number": "S-101"}, start="2026-11-11 12:00"),
        evidence_row("al_multi", "e5", role="CORROBORATION", ref_type="TELEMETRY_SIGNAL_WINDOW", keys={"signal_ids": ["coolant_temp_c"]},
                     start="2026-11-10 14:00", end="2026-11-10 15:00", pre_alert="pre_sig_corr"),
        evidence_row("al_sig_trans", "e6", role="TRIGGER", ref_type="TELEMETRY_SIGNAL_WINDOW", keys={"signal_ids": ["trans_oil_temp_c"]},
                     start="2026-11-12 14:00", end="2026-11-12 15:00", pre_alert="pre_sig_trans"),
    ]
    evidence_frame = pd.DataFrame(evidence)
    if partitioned_evidence:
        evidence_frame["month"] = evidence_frame["time_start"].dt.strftime("%Y-%m")
        for month, part in evidence_frame.groupby("month"):
            write_parquet(out / "alert_evidence" / f"month={month}" / "part-0.parquet", part.drop(columns="month"))
    else:
        write_parquet(out / "alert_evidence.parquet", evidence_frame)

    analyses = [
        analysis_row("al_sig_eng", "a1", text="analisis viejo", generated="2026-11-10 15:00"),
        analysis_row("al_sig_eng", "a2", text=ANALYSIS_WITH_HEADERS, generated="2026-11-10 16:00"),
        analysis_row("al_sig_eng", "a3", status="FAILED", text=None, generated="2026-11-10 17:00"),
        analysis_row("al_sig_eng", "a4", language="en", text="English text", generated="2026-11-10 16:30"),
        analysis_row("al_sig_trans", "a5", text=ANALYSIS_NO_HEADERS, generated="2026-11-12 16:00"),
        analysis_row("al_failed_ai", "a6", status="FAILED", text=None, generated="2026-11-13 14:00"),
    ]
    write_parquet(out / "ai_analyses.parquet", pd.DataFrame(analyses))

    pre = [
        pre_alert_row("pre_sig_eng", unit="T_18", subsystem="COOLING", observed="2026-11-10 14:00", score=0.63, threshold=0.30,
                      metrics={"trigger": "CONDEMNING", "direction": "ABOVE", "window_kind": "ROLLING", "window_minutes": 60,
                               "peak_value": 109.0}),
        pre_alert_row("pre_sig_trans", unit="T_18", component="TRANSMISSION", subsystem="LUBRICATION",
                      observed="2026-11-12 15:00", signal="trans_oil_temp_c"),
        pre_alert_row("pre_sig_late", unit="T_20", observed="2026-11-12 01:30", signal="mystery_sig"),
        pre_alert_row("pre_sig_failed", unit="T_20", observed="2026-11-13 13:00"),
        pre_alert_row("pre_sig_corr", unit="T_18", observed="2026-11-10 14:30", subsystem="COOLING"),
    ]
    write_parquet(world.root / "v2" / "cda" / "pre_a" / "source=TELEMETRY" / "month=2026-11" / "part-0.parquet", pd.DataFrame(pre))

    _write_cda_telemetry(world, with_minutes=with_minutes)


# Days of T_18's daily table with no row (three in a row) and one with a row whose valid minutes are 0: two periods without data.
NO_DATA_DAYS = {pd.Timestamp("2026-10-20"), pd.Timestamp("2026-10-21"), pd.Timestamp("2026-10-22")}
ZERO_VALID_DAY = pd.Timestamp("2026-10-25")


def _write_cda_telemetry(world: World, *, with_minutes: bool) -> None:
    base = world.telemetry_dir()
    # Daily summaries: coolant_temp_c of T_18, 12 weeks of 7 days ending on the alert's day. Week k (0 = oldest)
    # evaluates 100 minutes a day and has k marginal minutes a day, so the weekly share is exactly k * 1 %.
    rows: List[Dict[str, Any]] = []
    first_monday = pd.Timestamp("2026-11-09") - pd.Timedelta(weeks=11)
    for week in range(12):
        for day in range(7):
            date = first_monday + pd.Timedelta(weeks=week, days=day)
            if date in NO_DATA_DAYS:                # a period without data: the pipeline wrote no row at all
                continue
            live = 0 if date == ZERO_VALID_DAY else 1            # a row with no valid minute evaluates nothing
            for state, scale in (("ALL", 1), ("OPERATIONAL", 1)):   # the per-state row repeats the same minutes
                rows.append({
                    "client": "cda", "unit_id": "T_18", "model_group": "G1", "signal_id": "coolant_temp_c",
                    "signal_class": "T", "component": "ENGINE", "position": "ALL", "subsystem": "COOLING",
                    "operating_state": state, "date": date.date(), "n_minutes": 100, "n_valid": 0 if date == ZERO_VALID_DAY else 100,
                    "n_evaluated": 100 * scale * live,
                    # the counts are cumulative (marginal >= condemning >= critical): week k has k minutes out of limit a
                    # day, k // 2 of them at Condenatorio or worse and k // 4 at Crítico
                    "n_marginal": week * scale * live, "n_condemning": (week // 2) * scale * live, "n_critical": (week // 4) * scale * live,
                })
    rows.append({
        "client": "cda", "unit_id": "T_20", "model_group": "G1", "signal_id": "mystery_sig", "signal_class": "T",
        "component": "ENGINE", "position": "ALL", "subsystem": None, "operating_state": "ALL",
        "date": pd.Timestamp("2026-11-11").date(), "n_minutes": 10, "n_valid": 10, "n_evaluated": 10, "n_marginal": 0, "n_condemning": 0, "n_critical": 0,
    })
    daily = pd.DataFrame(rows)
    daily["month"] = pd.to_datetime(daily["date"]).dt.strftime("%Y-%m")
    for month, part in daily.groupby("month"):
        write_parquet(base / "gold" / "signal_daily" / f"month={month}" / "part-0.parquet", part.drop(columns="month"))

    status_rows = []
    for day, state in (("2026-11-10", "ABNORMAL"), ("2026-11-12", "NORMAL"), ("2026-11-20", "WARNING")):
        status_rows.append({
            "client": "cda", "unit_id": "T_18", "component": "ENGINE", "position": "ALL", "date": pd.Timestamp(day).date(),
            "status": state, "status_reason": "r", "evidence_basis": "SIGNALS",
        })
    status_rows.append({
        "client": "cda", "unit_id": "T_20", "component": "ENGINE", "position": "ALL", "date": pd.Timestamp("2026-11-11").date(),
        "status": "NORMAL", "status_reason": "r", "evidence_basis": "EVENTS",
    })
    status_frame = pd.DataFrame(status_rows)
    status_frame["month"] = pd.to_datetime(status_frame["date"]).dt.strftime("%Y-%m")
    for month, part in status_frame.groupby("month"):
        write_parquet(base / "gold" / "component_status" / f"month={month}" / "part-0.parquet", part.drop(columns="month"))

    limits = pd.DataFrame([{
        "client": "cda", "limits_version": "v1", "model_group": "G1", "signal_id": "coolant_temp_c", "operating_state": "OPERATIONAL",
        "direction": "ABOVE", "marginal_limit": 95.0, "condemning_limit": 100.0, "critical_limit": 105.0,
    }])
    write_parquet(base / "gold" / "limits" / "limits_version=v1" / "limits.parquet", limits)

    if with_minutes:
        write_wide_week(world.root / "v2" / "cda" / "wide", "T_18", "2026-11-10 12:00", "2026-11-10 15:30")


def write_wide_week(folder: Path, unit: str, start: str, end: str, *, naive: bool = False, other_unit: Optional[str] = "T_99") -> Path:
    """One weekly wide file as the telemetry pipeline writes it (``Week{WW}Year{YYYY}.parquet``): ``Unit`` + ``Fecha`` (UTC)
    + the state columns + GPS + one column per signal. ``naive`` writes ``Fecha`` without a zone, as CDA does; a row of
    ``other_unit`` is added at the same minutes (the reader must keep only the unit asked for)."""
    minutes = pd.date_range(start, end, freq="min", tz=None if naive else UTC)
    frame = pd.DataFrame({
        "Fecha": minutes, "Unit": unit, "Estado": "Operacional", "EstadoMaquina": "Potencia", "EstadoCarga": "ND",
        "GPSLat": -23.5, "GPSLon": -70.4, "GPSElevation": 1200.0, "AlertGatePassed": True,
        "coolant_temp_c": [90.0 + (i % 30) for i in range(len(minutes))], "coolant_pressure_psi": 40.0,
    })
    if other_unit:
        other = frame.copy()
        other["Unit"], other["coolant_temp_c"] = other_unit, 1.0
        frame = pd.concat([frame, other], ignore_index=True)
    iso = pd.Timestamp(start).isocalendar()
    return write_parquet(folder / f"Week{int(iso[1]):02d}Year{int(iso[0])}.parquet", frame)


def _write_emin(world: World) -> None:
    out = world.alerts_dir("emin")
    alerts = [alert_row("al_emin_evt", client="emin", unit="BULL-035", component="TRANSMISSION", display="Transmisión",
                        detection="EVENT_CLUSTER", pre_alert="pre_evt", first="2026-11-17 15:43", alert_date="2026-11-17",
                        subjects=["ev_cluster"], labels=["Cluster de eventos"])]
    write_parquet(out / "alerts.parquet", pd.DataFrame(alerts, columns=ALERT_COLUMNS))
    evidence = [evidence_row("al_emin_evt", "ee1", role="TRIGGER", ref_type="TELEMETRY_EVENT", keys={"event_id": "ev_trigger"},
                             start="2026-11-16 15:00", end="2026-11-17 15:00", client="emin")]
    write_parquet(out / "alert_evidence.parquet", pd.DataFrame(evidence))
    write_parquet(out / "ai_analyses.parquet", pd.DataFrame(
        [analysis_row("al_emin_evt", "ea1", text=ANALYSIS_NO_HEADERS, generated="2026-11-17 16:00", client="emin")]))
    write_parquet(world.root / "v2" / "emin" / "pre_a" / "source=TELEMETRY" / "month=2026-11" / "part-0.parquet", pd.DataFrame([
        pre_alert_row("pre_evt", client="emin", unit="BULL-035", component="TRANSMISSION", observed="2026-11-17 15:43",
                      rule_id="T_EVENT_CLUSTER", limits_version=None, signal="ev_cluster")]))

    base = world.root / "v2" / "emin" / "events_only"
    events = []
    # 2026-11-17 is a Tuesday: week of Monday 2026-11-16. Two HIGH and one INFO inside the 24 h before the alert, one
    # MEDIUM in the previous week, one LOW 5 weeks before.
    for event_id, start, severity in (
        ("ev_trigger", "2026-11-16 20:00", "HIGH"), ("ev_two", "2026-11-17 02:00", "HIGH"), ("ev_info", "2026-11-17 05:00", "INFO"),
        ("ev_prev", "2026-11-10 10:00", "MEDIUM"), ("ev_old", "2026-10-12 10:00", "LOW"),
    ):
        events.append({
            "event_id": event_id, "client": "emin", "unit_id": "BULL-035", "origin": "ECU", "event_type_id": "t", "event_label": event_id,
            "domain": "d", "is_health_relevant": True, "review_status": "NEW", "component": "TRANSMISSION", "position": "ALL",
            "subsystem": None, "severity": severity, "severity_source": "x", "fault_type": None, "ts_start": ts(start),
            "ts_end": ts(start) + pd.Timedelta(minutes=30), "duration_minutes": 30.0, "n_raw_events": 1, "raw_event_ids": [],
            "signal_id": None, "operating_state_at_peak": None, "peak_value": None, "peak_ts": None, "peak_level": None,
            "marginal_limit": None, "condemning_limit": None, "critical_limit": None, "n_condemning_minutes": 0,
            "n_critical_minutes": 0, "limits_version": None, "run_id": "run", "reference_version": "r",
        })
    frame = pd.DataFrame(events)
    frame["month"] = frame["ts_start"].dt.strftime("%Y-%m")
    for month, part in frame.groupby("month"):
        write_parquet(base / "gold" / "events" / f"month={month}" / "part-0.parquet", part.drop(columns="month"))
    write_parquet(base / "gold" / "component_status" / "month=2026-11" / "part-0.parquet", pd.DataFrame([{
        "client": "emin", "unit_id": "BULL-035", "component": "TRANSMISSION", "position": "ALL",
        "date": pd.Timestamp("2026-11-17").date(), "status": "WARNING", "status_reason": "r", "evidence_basis": "EVENTS"}]))


def _write_oil(world: World) -> None:
    oil = pd.DataFrame([
        {"sampleNumber": "S-100", "unitId": "T_20", "componentName": "MOTOR", "reportDate": pd.Timestamp("2026-11-09"),
         "sampleDate": pd.Timestamp("2026-11-07"), "report_status": "alerta"},
        {"sampleNumber": "S-101", "unitId": "T_18", "componentName": "MOTOR", "reportDate": pd.Timestamp("2026-11-11"),
         "sampleDate": pd.Timestamp("2026-11-09"), "report_status": "anormal"},
        {"sampleNumber": "S-090", "unitId": "T_18", "componentName": "TRANSMISION", "reportDate": pd.Timestamp("2026-11-01"),
         "sampleDate": pd.Timestamp("2026-10-30"), "report_status": "normal"},
    ])
    write_parquet(world.root / "oil" / "golden" / "cda" / "classified.parquet", oil)

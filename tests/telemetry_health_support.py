"""A small publication of the telemetry health views, as the start-up mirror leaves it below the data root.

The shape follows the telemetry ETL contracts (telemetry §4.9-4.13 there): only the columns the dashboard
reads are written. Rows: CDA, snapshot of 2026-10-18; T_12 needs review now (ABNORMAL, IMMEDIATE), T_15 is
WARNING, T_10 has no data, T_11 is NORMAL.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

DAY = date(2026, 10, 18)
RUN = "run_test"

UNITS = [
    # unit, status, priority, days, dominant component, group, signal
    ("T_10", "INSUFFICIENT_DATA", "ROUTINE", 7, None, None, None),
    ("T_11", "NORMAL", "ROUTINE", 30, None, None, None),
    ("T_12", "ABNORMAL", "IMMEDIATE", 4, "ENGINE", "COOLING", "EngCoolTemp"),
    ("T_15", "WARNING", "SCHEDULE", 2, "ENGINE", "OIL_PRESSURE", "EngOilPres"),
]
GROUPS = {"COOLING": ("Refrigeración", 1, "EngCoolTemp", "Temperatura de refrigerante", "°C"),
          "OIL_PRESSURE": ("Presión de aceite", 2, "EngOilPres", "Presión de aceite del motor", "kPa")}
COMPONENT_OF = {"COOLING": "ENGINE", "OIL_PRESSURE": "ENGINE", "TRANS_OIL_TEMP": "TRANSMISSION"}
# The transmission is always normal: it shows the order of the components and a group that explains nothing.
TRANSMISSION_GROUP = ("TRANS_OIL_TEMP", "Temperatura de aceite", 1, "TrnOilTemp", "Temperatura de aceite de transmisión", "°C")


def _write(folder: Path, frame: pd.DataFrame) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(folder / "part-0.parquet", index=False)
    sha = hashlib.sha256((folder / "part-0.parquet").read_bytes()).hexdigest()
    (folder / "_manifest.json").write_text(json.dumps({"content_sha256": sha, "row_count": len(frame)}),
                                           encoding="utf-8")


def _group_status(unit_status: str, dominant: str | None, group: str) -> str:
    if unit_status == "INSUFFICIENT_DATA":
        return "INSUFFICIENT_DATA"
    return unit_status if group == dominant else "NORMAL"


def publish(root: Path, client: str = "cda") -> Path:
    """Write the publication under ``root`` (the folder named by TELEMETRY_HEALTH_ROOT) and return its gold."""
    gold = root / "telemetry" / client / "gold"
    units, components, groups, signals, analyses, daily = [], [], [], [], [], []
    for unit, status, priority, days, component, group, signal in UNITS:
        units.append({"client": client, "unit_id": unit, "model": None, "date": DAY, "is_partial_day": False,
                      "status_today": status,
                      "health_status": status, "days_in_status": days, "status_since": DAY - timedelta(days=days - 1),
                      "dominant_component": component, "dominant_functional_group": group,
                      "dominant_signal_id": signal, "review_priority": priority,
                      "priority_reason": None if priority == "ROUTINE" else "Componente crítico fuera de normal",
                      "data_last_seen_at": None if status == "INSUFFICIENT_DATA" else pd.Timestamp("2026-10-19T02:59Z"),
                      "data_age_days": 12.0 if status == "INSUFFICIENT_DATA" else 0.1, "feed_status": "ACTIVE",
                      "run_id": RUN})
        for offset in range(30):
            when = DAY - timedelta(days=offset)
            components.append({"client": client, "unit_id": unit, "component": "ENGINE", "date": when,
                               "status": status if offset < days else "NORMAL", "criticality": "HIGH",
                               "dominant_functional_group": group, "dominant_functional_group_name_es":
                               GROUPS[group][0] if group else None, "review_priority": priority,
                               "snapshot_date": DAY, "run_id": RUN})
        for offset in range(30):
            when = DAY - timedelta(days=offset)
            components.append({"client": client, "unit_id": unit, "component": "TRANSMISSION", "date": when,
                               "status": "INSUFFICIENT_DATA" if status == "INSUFFICIENT_DATA" else "NORMAL",
                               "criticality": "HIGH", "dominant_functional_group": None,
                               "dominant_functional_group_name_es": None, "review_priority": "ROUTINE",
                               "snapshot_date": DAY, "run_id": RUN})
        trans_key, *trans = TRANSMISSION_GROUP
        for key, (name, order, sig, sig_name, uom) in [*GROUPS.items(), (trans_key, tuple(trans))]:
            g_status = _group_status(status, group, key)
            out = 1 if g_status in ("ABNORMAL", "WARNING") else 0
            groups.append({"client": client, "unit_id": unit, "component": COMPONENT_OF[key], "functional_group": key,
                           "display_name_es": name, "sort_order": order, "date": DAY, "health_status": g_status,
                           "days_in_status": days, "dominant_signal_id": sig, "dominant_signal_name_es": sig_name,
                           "n_signals_mapped": 1, "n_signals_available": 1, "n_signals_evaluated": 1,
                           "n_signals_abnormal": out if g_status == "ABNORMAL" else 0,
                           "n_signals_warning": out if g_status == "WARNING" else 0,
                           "max_exceedance_ratio": 21.0 if out else 0.5,
                           "review_priority": priority if key == group else "ROUTINE",
                           "check_es": "Revisar el radiador." if key == "COOLING" else
                           ("Revisar la bomba de aceite." if key == "OIL_PRESSURE" else None), "run_id": RUN})
            signals.append({"client": client, "unit_id": unit, "component": COMPONENT_OF[key], "position": None, "direction": "ABOVE",
                            "functional_group": key, "signal_id": sig, "display_name_es": sig_name, "uom": uom,
                            "date": DAY, "health_status": g_status,
                            "status_reason": {"ABNORMAL": "HIGH_PRE_ALERT", "WARNING": "MEDIUM_PRE_ALERT",
                                              "INSUFFICIENT_DATA": "NOT_EVALUATED"}.get(g_status,
                                                                                         "NO_ACTIVE_PRE_ALERTS"),
                            "days_in_status": days, "p50": 92.3, "fleet_p50": 85.4, "fleet_n_units": 4,
                            "own_baseline_p50": 88.1, "delta_vs_baseline": 4.2, "valid_ratio": 0.9,
                            "is_flatlined": False, "limits_version": "20261001",
                            "exceedance_ratio": 21.0 if g_status in ("ABNORMAL", "WARNING") else 0.5,
                            "trigger_level": "CRITICAL" if g_status == "ABNORMAL" else
                            ("CONDEMNING" if g_status == "WARNING" else None),
                            "trigger_window_kind": "ROLLING" if g_status in ("ABNORMAL", "WARNING") else None,
                            "trigger_fraction": 0.68 if g_status in ("ABNORMAL", "WARNING") else None,
                            "trigger_threshold": 0.5 if g_status in ("ABNORMAL", "WARNING") else None,
                            "trigger_observed_start": pd.Timestamp("2026-10-17T14:00Z")
                            if g_status in ("ABNORMAL", "WARNING") else None,
                            "run_id": RUN})
            for offset in range(60):
                if offset == 5:
                    continue          # a day without data: a gap in the chart
                when = DAY - timedelta(days=offset)
                for state in ("ALL", "OPERATIONAL"):
                    daily.append({"client": client, "unit_id": unit, "signal_id": sig, "operating_state": state,
                                  "date": when, "p50": 90.0 + offset % 5, "p05": 80.0, "p95": 99.0,
                                  "min": 70.0, "max": 104.0,
                                  "marginal_above": 100.0, "condemning_above": 105.0, "critical_above": 110.0,
                                  "n_valid": 1200, "run_id": RUN})
        if status in ("ABNORMAL", "WARNING"):
            # The ETL appends "Qué revisar" to the text; the page shows the checks on their own.
            analyses.append({"client": client, "level": "UNIT", "unit_id": unit, "component": None,
                             "position": None, "signal_id": None, "date": DAY, "health_status": status,
                             "language": "es", "generated_by": "LLM", "ai_status": "OK",
                             "text": f"{status.title()} en {unit}.\nQué revisar: Revisar el radiador.", "run_id": RUN})
            analyses.append({"client": client, "level": "SIGNAL", "unit_id": unit, "component": "ENGINE",
                             "position": None, "signal_id": signal, "date": DAY, "health_status": status,
                             "language": "es", "generated_by": "LLM", "ai_status": "OK",
                             "text": f"{status.title()}: sobre el límite el 68 % de la hora.", "run_id": RUN})
            analyses.append({"client": client, "level": "COMPONENT", "unit_id": unit, "component": "ENGINE",
                             "position": None, "signal_id": None, "date": DAY, "health_status": status,
                             "language": "es", "generated_by": "LLM", "ai_status": "OK",
                             "text": f"Motor {status.lower()} por {GROUPS[group][0].lower()}.", "run_id": RUN})
        else:
            analyses.append({"client": client, "level": "UNIT", "unit_id": unit, "component": None,
                             "position": None, "signal_id": None, "date": DAY, "health_status": status,
                             "language": "es", "generated_by": "TEMPLATE", "ai_status": "OK",
                             "text": "Normal: sin pre-alertas activas." if status == "NORMAL" else
                             "Datos insuficientes: sin datos utilizables.", "run_id": RUN})
    snapshot = gold / "health_snapshot"
    _write(snapshot / "units", pd.DataFrame(units))
    _write(snapshot / "components", pd.DataFrame(components))
    _write(snapshot / "groups", pd.DataFrame(groups))
    _write(snapshot / "signals", pd.DataFrame(signals))
    _write(snapshot / "analyses", pd.DataFrame(analyses))
    _write(snapshot / "freshness", pd.DataFrame([{"client": client, "source": "signals_minute", "date": DAY,
                                                 "last_ts": pd.Timestamp("2026-10-19T02:59Z"),
                                                 "feed_status": "ACTIVE", "n_units_catalog": 4,
                                                 "n_units_with_data_7d": 3, "run_id": RUN}]))
    frame = pd.DataFrame(daily)
    for month, part in frame.groupby(pd.to_datetime(frame["date"]).dt.strftime("%Y-%m")):
        _write(gold / "signal_daily" / f"month={month}", part)
    return gold

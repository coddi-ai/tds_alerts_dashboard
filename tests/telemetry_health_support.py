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

import numpy as np
import pandas as pd

DAY = date(2026, 10, 18)
RUN = "run_test"

UNITS = [
    # unit, status, priority, days, dominant component, group, signal
    ("T_10", "INSUFFICIENT_DATA", "ROUTINE", 7, None, None, None),
    ("T_11", "NORMAL", "ROUTINE", 30, None, None, None),
    ("T_12", "ABNORMAL", "IMMEDIATE", 4, "ENGINE", "COOLING", "EngCoolTemp"),
    ("T_13", "WARNING", "WATCH", 1, "ENGINE", "COOLING", "EngCoolTemp"),
    ("T_15", "WARNING", "SCHEDULE", 2, "ENGINE", "OIL_PRESSURE", "EngOilPres"),
]
# A second component out of normal (the "también en…" line of the fleet table).
SECOND_COMPONENT = {"T_13": ("TRANSMISSION", "WARNING")}
# The side of the limit: a coolant temperature fires above, an oil pressure below, a transmission both ways.
DIRECTION = {"EngCoolTemp": "ABOVE", "EngOilPres": "BELOW", "TrnOilTemp": "BOTH"}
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


EXTRA_COMPONENTS = ("TORQUE_CONVERTER", "DIFFERENTIAL", "FINAL_DRIVE", "BRAKES", "STEERING", "HYDRAULIC",
                    "ELECTRICAL", "IMPLEMENT")


def _daily_rows(client: str, unit: str, sig: str, zone_minutes: bool, shift: int = 0, days: int = 60) -> list:
    """The signal's days: operating states ALL and OPERATIONAL, local days (window_start = local midnight in UTC,
    UTC-3). Day 5 has no row; day 3 has few valid minutes. Counts are cumulative, as the ETL publishes them."""
    rows = []
    for offset in range(days):
        if offset == 5:
            continue          # a day without data: a gap in the chart
        when = DAY - timedelta(days=offset)
        start = pd.Timestamp(when, tz="UTC") + pd.Timedelta(hours=3)
        for state in ("ALL", "OPERATIONAL"):
            row = {"client": client, "unit_id": unit, "signal_id": sig, "operating_state": state,
                   "date": when, "window_start": start, "window_end": start + pd.Timedelta(days=1),
                   "p50": 90.0 + offset % 5, "p05": 80.0, "p95": 99.0, "min": 70.0, "max": 104.0,
                   "marginal_above": 100.0, "condemning_above": 105.0, "critical_above": 110.0,
                   "marginal_below": 75.0, "condemning_below": 70.0, "critical_below": 60.0,
                   "n_valid": 300 if offset == 3 else 1200, "run_id": RUN}      # day 3: few hours
            if zone_minutes:
                row.update({"n_evaluated": 1200, "n_marginal": 40 if (offset + shift) % 7 == 0 else 0,
                            "n_condemning": 15 if (offset + shift) % 7 == 0 else 0,
                            "n_critical": 5 if offset + shift == 0 else 0})
            rows.append(row)
    return rows


def _extra_signals(count: int, template: dict) -> list:
    """More signals for one group (the Capstone case: 18 cylinders): the first two are out of normal (one longer
    than the other), one has no data and the rest are normal."""
    out = []
    for index in range(2, count + 1):
        status = "ABNORMAL" if index == 2 else "WARNING" if index == 3 else "INSUFFICIENT_DATA" if index == 4 else "NORMAL"
        row = dict(template)
        row.update({"signal_id": f"CoolT{index}", "display_name_es": f"Temperatura de refrigerante {index}",
                    "health_status": status, "_shift": index,
                    "status_reason": {"ABNORMAL": "HIGH_PRE_ALERT", "WARNING": "MEDIUM_PRE_ALERT",
                                      "INSUFFICIENT_DATA": "NOT_EVALUATED"}.get(status, "NO_ACTIVE_PRE_ALERTS"),
                    "trigger_level": {"ABNORMAL": "CRITICAL", "WARNING": "CONDEMNING"}.get(status),
                    "trigger_window_kind": "ROLLING" if status in ("ABNORMAL", "WARNING") else None,
                    "trigger_fraction": 0.53 if status in ("ABNORMAL", "WARNING") else None,
                    "trigger_threshold": 0.5 if status in ("ABNORMAL", "WARNING") else None,
                    "trigger_observed_start": pd.Timestamp("2026-10-12T14:00Z" if index == 2 else "2026-10-15T14:00Z")
                    if status in ("ABNORMAL", "WARNING") else None})
        out.append(row)
    return out


def _minute_rows(frame: pd.DataFrame, days: int = 60) -> pd.DataFrame:
    """The silver minute rows of every unit × signal of ``frame`` (its ALL rows), one wide row per unit and minute, as
    the weekly silver files hold them: a naive UTC ``Fecha`` (as in CDA), ``Estado`` Operacional between 07:00 and
    19:00 local (UTC-3) and Ralenti otherwise; no readings on the day without a row and none 02:00-04:00."""
    stamps = pd.date_range(pd.Timestamp(DAY, tz="UTC") + pd.Timedelta(days=1, hours=3) - pd.Timedelta(days=days),
                           pd.Timestamp(DAY, tz="UTC") + pd.Timedelta(days=1, hours=3), freq="1min", inclusive="left")
    local = stamps - pd.Timedelta(hours=3)
    gap_days = {pd.Timestamp(DAY - timedelta(days=5))}
    keep = ~(local.floor("D").tz_localize(None).isin(gap_days)) & ~((local.hour >= 2) & (local.hour < 4))
    stamps, local = stamps[keep], local[keep]
    hour = local.hour + local.minute / 60
    state = np.where((hour >= 7) & (hour < 19), "Operacional", "Ralenti")
    wave = np.sin(np.arange(len(stamps)) / 11.0)
    out = []
    for unit, signals in frame.groupby("unit_id")["signal_id"].unique().items():
        wide = pd.DataFrame({"Fecha": stamps.tz_localize(None), "Unit": unit, "Estado": state})
        for signal in signals:
            wide[signal] = 92.0 + 5 * wave
        out.append(wide)
    return pd.concat(out, ignore_index=True)


def write_silver(data_root: Path, client: str, frame: pd.DataFrame) -> Path:
    """Write the weekly silver files (``Week{ww}Year{yyyy}.parquet``) of the minute rows of ``frame`` below the data root."""
    folder = data_root / "telemetry" / "silver" / client / "Telemetry_Wide_With_States"
    folder.mkdir(parents=True, exist_ok=True)
    minutes = _minute_rows(frame)
    iso = minutes["Fecha"].dt.isocalendar()
    for (year, week), part in minutes.groupby([iso["year"], iso["week"]]):
        part.reset_index(drop=True).to_parquet(folder / f"Week{int(week):02d}Year{int(year)}.parquet", index=False)
    return folder


def publish(root: Path, client: str = "cda", component_codes: tuple = ("ENGINE", "TRANSMISSION"),
            zone_minutes: bool = False, feed_status: str = "ACTIVE", cooling_signals: int = 1) -> Path:
    """Write the publication under ``root`` (the folder named by TELEMETRY_HEALTH_ROOT) and return its gold.

    ``component_codes``: what the client publishes (ENGINE and TRANSMISSION carry groups and signals; any other
    code only a status per day)."""
    gold = root / "telemetry" / client / "gold"
    with_transmission = "TRANSMISSION" in component_codes
    units, components, groups, signals, analyses, daily = [], [], [], [], [], []
    components_published = tuple(component_codes)
    for unit, status, priority, days, component, group, signal in UNITS:
        units.append({"client": client, "unit_id": unit, "model": None, "date": DAY, "is_partial_day": False,
                      "status_today": status,
                      "health_status": status, "days_in_status": days, "status_since": DAY - timedelta(days=days - 1),
                      "dominant_component": component, "dominant_functional_group": group,
                      "dominant_signal_id": signal, "review_priority": priority,
                      "priority_reason": None if priority == "ROUTINE" else "Componente crítico fuera de normal",
                      "data_last_seen_at": None if status == "INSUFFICIENT_DATA" else pd.Timestamp("2026-10-19T02:59Z"),
                      "data_age_days": 12.0 if status == "INSUFFICIENT_DATA" else 0.1, "feed_status": feed_status,
                      "run_id": RUN})
        for offset in range(30):
            when = DAY - timedelta(days=offset)
            components.append({"client": client, "unit_id": unit, "component": "ENGINE", "date": when,
                               "status": status if offset < days else "NORMAL", "criticality": "HIGH",
                               "dominant_functional_group": group, "dominant_functional_group_name_es":
                               GROUPS[group][0] if group else None, "review_priority": priority,
                               "snapshot_date": DAY, "run_id": RUN})
        second = SECOND_COMPONENT.get(unit)
        for code in (c for c in components_published if c != "ENGINE"):
            for offset in range(30):
                when = DAY - timedelta(days=offset)
                other = second and second[0] == code and offset < 2
                components.append({"client": client, "unit_id": unit, "component": code, "date": when,
                                   "status": second[1] if other else
                                   ("INSUFFICIENT_DATA" if status == "INSUFFICIENT_DATA" else "NORMAL"),
                                   "criticality": "HIGH", "dominant_functional_group": None,
                                   "dominant_functional_group_name_es": None,
                                   "review_priority": "WATCH" if other else "ROUTINE",
                                   "snapshot_date": DAY, "run_id": RUN})
        trans_key, *trans = TRANSMISSION_GROUP
        group_items = [*GROUPS.items()] + ([(trans_key, tuple(trans))] if with_transmission else [])
        for key, (name, order, sig, sig_name, uom) in group_items:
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
            signals.append({"client": client, "unit_id": unit, "component": COMPONENT_OF[key], "position": None, "direction": DIRECTION[sig],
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
                            "trigger_observed_start": (pd.Timestamp("2026-08-20T14:00Z") if unit == "T_15" else
                                                       pd.Timestamp("2026-10-17T14:00Z"))
                            if g_status in ("ABNORMAL", "WARNING") else None,
                            "run_id": RUN})
            daily += _daily_rows(client, unit, sig, zone_minutes)
            if unit == "T_12" and key == "COOLING":
                for extra in _extra_signals(cooling_signals, signals[-1]):
                    signals.append(extra)
                    daily += _daily_rows(client, unit, extra["signal_id"], zone_minutes, shift=extra["_shift"])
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
    _write(snapshot / "signals", pd.DataFrame(signals).drop(columns=["_shift"], errors="ignore"))
    _write(snapshot / "analyses", pd.DataFrame(analyses))
    _write(snapshot / "freshness", pd.DataFrame([{"client": client, "source": "signals_minute", "date": DAY,
                                                 "last_ts": pd.Timestamp("2026-10-19T02:59Z"),
                                                 "feed_status": feed_status, "n_units_catalog": 5,
                                                 "n_units_with_data_7d": 3, "run_id": RUN}]))
    frame = pd.DataFrame(daily)
    for month, part in frame.groupby(pd.to_datetime(frame["date"]).dt.strftime("%Y-%m")):
        _write(gold / "signal_daily" / f"month={month}", part)
    return gold


def load(tmp_path: Path, monkeypatch, client: str = "cda", name: str = "root", **options):
    """Publish a variant below ``tmp_path/name``, point the data root at it and return its snapshot."""
    from src.data import telemetry_health as th

    root = tmp_path / name
    series = options.pop("series", False)          # D6: the weekly silver files with the minute readings
    gold = publish(root / "_prueba_modelo_v2", client, **options)
    if series:
        daily = pd.concat([pd.read_parquet(f) for f in sorted((gold / "signal_daily").rglob("*.parquet"))])
        write_silver(root, client, daily[daily["operating_state"] == "ALL"])
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(root))
    monkeypatch.delenv(th.ROOT_ENV, raising=False)
    th.reset_cache()
    return th.load_health_snapshot(client)


def walk(node):
    """Every component below ``node`` (children, and the option labels of checklists)."""
    yield node
    children = getattr(node, "children", None)
    if children is None:
        children = []
    elif not isinstance(children, (list, tuple)):
        children = [children]
    for option in getattr(node, "options", None) or []:
        if isinstance(option, dict) and not isinstance(option.get("label"), str):
            children = [*children, option.get("label")]
    for child in children:
        if child is not None and not isinstance(child, (str, int, float)):
            yield from walk(child)


def find(node, predicate):
    return [c for c in walk(node) if predicate(c)]


def text_of(node) -> str:
    """The visible text below a component."""
    parts = []
    for c in walk(node):
        children = getattr(c, "children", None)
        for child in children if isinstance(children, (list, tuple)) else [children]:
            if isinstance(child, (str, int, float)):
                parts.append(str(child))
    return " ".join(parts)

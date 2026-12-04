"""View model of the telemetry health views (*Monitoreo: Telemetría*).

Turns the published snapshot (src/data/telemetry_health.py) into what the tables show. Nothing is
recomputed: statuses, priorities and "what explains it" come as the telemetry ETL published them; this
module only picks, orders and words them for the reader's language. Raw codes stay in ``_``-prefixed
fields for filters, styles and navigation.
"""

from __future__ import annotations

from datetime import date
from typing import Iterable, Optional

import pandas as pd

from src.data.telemetry_health import HealthSnapshot, sort_fleet
from src.i18n import t, t_or

STATUSES = ("ABNORMAL", "WARNING", "INSUFFICIENT_DATA", "NORMAL")
PRIORITIES = ("IMMEDIATE", "SCHEDULE", "WATCH", "ROUTINE")
NON_NORMAL = ("ABNORMAL", "WARNING")
# The order of reference/_shared/components.csv in the telemetry ETL.
COMPONENT_ORDER = ("ENGINE", "TRANSMISSION", "TORQUE_CONVERTER", "DIFFERENTIAL", "FINAL_DRIVE", "BRAKES",
                   "STEERING", "HYDRAULIC", "ELECTRICAL", "IMPLEMENT", "TIRES", "OTHER")

# Colors of the mockup (Main.dc.html): a cell only stands out when it needs attention.
STATUS_CELL = {
    "ABNORMAL": {"backgroundColor": "#f6d6d9", "color": "#8f1d27", "fontWeight": "700"},
    "WARNING": {"backgroundColor": "#fcf1cf", "color": "#6b4f00", "fontWeight": "600"},
    "INSUFFICIENT_DATA": {"color": "#6b7280", "fontStyle": "italic"},
    "NORMAL": {"color": "#2f7d3a"},
}
STATUS_SOLID = {
    "ABNORMAL": {"backgroundColor": "#c9353f", "color": "#ffffff"},
    "WARNING": {"backgroundColor": "#f2bf3a", "color": "#1f2937"},
    "INSUFFICIENT_DATA": {"backgroundColor": "#eef0f2", "color": "#4b5563"},
    "NORMAL": {"backgroundColor": "#e6f2e8", "color": "#1d5e2c"},
}
PRIORITY_STYLE = {
    "IMMEDIATE": {"color": "#8f1d27", "fontWeight": "700", "dot": "#c9353f", "card": ("#efb7bd", "#fdf3f4")},
    "SCHEDULE": {"color": "#8a4b00", "fontWeight": "600", "dot": "#e08a00", "card": ("#f1d29b", "#fff8ec")},
    "WATCH": {"color": "#6b4f00", "fontWeight": "500", "dot": "#f2bf3a", "card": ("#e5e7eb", "#ffffff")},
    "ROUTINE": {"color": "#6b7280", "fontWeight": "400", "dot": "#c7cdd4", "card": ("#e5e7eb", "#ffffff")},
}


def status_text(raw: Optional[str]) -> str:
    return {
        "ABNORMAL": t("telemetry_health.status_abnormal"),
        "WARNING": t("telemetry_health.status_warning"),
        "NORMAL": t("telemetry_health.status_normal"),
    }.get(raw or "", t("telemetry_health.status_no_data"))


def priority_text(raw: Optional[str]) -> str:
    return {
        "IMMEDIATE": t("telemetry_health.priority_immediate"),
        "SCHEDULE": t("telemetry_health.priority_schedule"),
        "WATCH": t("telemetry_health.priority_watch"),
    }.get(raw or "", t("telemetry_health.priority_routine"))


def priority_card_text(raw: str) -> str:
    """The wording of the cards above the table (ROUTINE reads as "no findings" there)."""
    return {
        "IMMEDIATE": t("telemetry_health.card_immediate"),
        "SCHEDULE": t("telemetry_health.card_schedule"),
        "WATCH": t("telemetry_health.card_watch"),
    }.get(raw, t("telemetry_health.card_routine"))


def component_text(code: Optional[str]) -> str:
    if not code:
        return ""
    return t_or(f"telemetry_health.component_{str(code).lower()}", str(code).replace("_", " ").title())


def _present(value) -> bool:
    return value is not None and not (isinstance(value, float) and pd.isna(value)) and value != ""


def fleet_components(snapshot: HealthSnapshot) -> list[str]:
    """Component columns: those with a status on the snapshot day, in the reference order."""
    frame = _day_components(snapshot)
    found = set(frame["component"].dropna()) if not frame.empty else set()
    ordered = [code for code in COMPONENT_ORDER if code in found]
    return ordered + sorted(found - set(ordered))


def _day_components(snapshot: HealthSnapshot) -> pd.DataFrame:
    frame = snapshot.components
    if frame.empty or snapshot.snapshot_date is None:
        return pd.DataFrame(columns=["unit_id", "component", "status"])
    days = pd.to_datetime(frame["date"]).dt.date
    return frame[days == snapshot.snapshot_date]


def _group_name(snapshot: HealthSnapshot, unit: str, component: Optional[str], group: Optional[str]) -> Optional[str]:
    groups = snapshot.groups
    if groups.empty or not group:
        return None
    hit = groups[groups["unit_id"].eq(unit) & groups["functional_group"].eq(group)]
    if component and "component" in hit:
        hit = hit[hit["component"].eq(component)]
    return None if hit.empty else hit.iloc[0].get("display_name_es")


def explanation(snapshot: HealthSnapshot, unit: dict) -> str:
    """"Motor › Refrigeración": the component and functional group that explain the unit's status."""
    status = unit.get("health_status")
    component = unit.get("dominant_component")
    if status == "NORMAL":
        return t("telemetry_health.no_findings")
    if status == "INSUFFICIENT_DATA" and not _present(component):
        return t("telemetry_health.no_usable_data")
    parts = [component_text(component)] if _present(component) else []
    group = _group_name(snapshot, unit["unit_id"], component, unit.get("dominant_functional_group"))
    if group:
        parts.append(group)
    return " › ".join(parts) or status_text(status)


def since_text(unit: dict, snapshot_day: Optional[date]) -> str:
    """How long the unit has been in its status, or since when it has no data."""
    status = unit.get("health_status")
    if status == "INSUFFICIENT_DATA":
        seen = unit.get("data_last_seen_at")
        if _present(seen) and not pd.isna(pd.Timestamp(seen)):
            return t("telemetry_health.no_data_since", date=f"{pd.Timestamp(seen):%d-%m-%Y}")
        return ""
    if status not in NON_NORMAL:
        return ""
    days = unit.get("days_in_status")
    if not _present(days) or pd.isna(days):
        return ""
    days = int(days)
    if days <= 1:
        return t("telemetry_health.since_today", status=status_text(status).lower())
    return t("telemetry_health.since_days", status=status_text(status).lower(), count=days)


def fleet_rows(snapshot: HealthSnapshot, models: dict, model: Optional[str] = None,
               statuses: Optional[Iterable[str]] = None) -> list[dict]:
    """One row per unit, in review order. ``model`` and ``statuses`` (raw codes) filter the rows."""
    if not snapshot.available:
        return []
    by_unit: dict[str, dict] = {}
    for row in _day_components(snapshot).to_dict("records"):
        by_unit.setdefault(row["unit_id"], {})[row["component"]] = row["status"]
    wanted = set(statuses or ())
    rows = []
    for unit in sort_fleet(snapshot.units).to_dict("records"):
        unit_id = unit["unit_id"]
        unit_model = models.get(unit_id) or (unit.get("model") if _present(unit.get("model")) else None)
        if model and unit_model != model:
            continue
        if wanted and unit["health_status"] not in wanted:
            continue
        row = {"unit": unit_id, "model": unit_model or "—", "_status": unit["health_status"],
               "status": status_text(unit["health_status"]), "_priority": unit["review_priority"],
               "priority": priority_text(unit["review_priority"]), "why": explanation(snapshot, unit),
               "since": since_text(unit, snapshot.snapshot_date),
               "_dominant_component": unit.get("dominant_component") if _present(unit.get("dominant_component")) else None}
        for component, status in by_unit.get(unit_id, {}).items():
            row[component] = status_text(status)
            row[f"_{component}"] = status
        rows.append(row)
    return rows


def priority_counts(rows: list[dict]) -> dict[str, int]:
    counts = {priority: 0 for priority in PRIORITIES}
    for row in rows:
        counts[row["_priority"] if row["_priority"] in counts else "ROUTINE"] += 1
    return counts


def model_options(snapshot: HealthSnapshot, models: dict) -> list[str]:
    if not snapshot.available:
        return []
    found = {models.get(u) or m for u, m in zip(snapshot.units["unit_id"], snapshot.units.get("model", [None] * len(snapshot.units)))}
    return sorted(m for m in found if _present(m))


def data_until(snapshot: HealthSnapshot) -> Optional[date]:
    return snapshot.snapshot_date


def feed_paused(snapshot: HealthSnapshot) -> bool:
    frame = snapshot.freshness
    return not frame.empty and "feed_status" in frame and (frame["feed_status"] == "PAUSED").any()

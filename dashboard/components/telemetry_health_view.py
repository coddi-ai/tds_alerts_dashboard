"""View model of the telemetry health views (*Monitor de Telemetría*).

Turns the published snapshot (src/data/telemetry_health.py) into what the page shows. Nothing is
recomputed: statuses, priorities and "what explains it" come as the telemetry ETL published them; this
module only picks, groups, orders and words them for the reader's language. Raw codes stay in
``_``-prefixed fields for styles, filters and navigation. It builds no Dash components (see
``telemetry_health_ui``) so everything here is unit-testable without the app.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Callable, Optional

import pandas as pd

from shared.severity import STATUS_TIERS
from src.data.telemetry_health import PRIORITY_ORDER, STATUS_ORDER, HealthSnapshot, sort_fleet
from src.i18n import t, t_or

STATUSES = ("ABNORMAL", "WARNING", "INSUFFICIENT_DATA", "NORMAL")
PRIORITIES = ("IMMEDIATE", "SCHEDULE", "WATCH", "ROUTINE")
NON_NORMAL = ("ABNORMAL", "WARNING")
# The order of reference/_shared/components.csv in the telemetry ETL.
COMPONENT_ORDER = ("ENGINE", "TRANSMISSION", "TORQUE_CONVERTER", "DIFFERENTIAL", "FINAL_DRIVE", "BRAKES",
                   "STEERING", "HYDRAULIC", "ELECTRICAL", "IMPLEMENT", "TIRES", "OTHER")

# --- State palette (spec §3.1) ------------------------------------------------------------------------------
# The ETL word Anormal (ABNORMAL) is the guide's `critico` colour tier and Advertencia (WARNING) its `anormal`
# tier; "no data" is the neutral `sin_datos` tier. A single status value picks every colour below.
STATE_TIER = {"ABNORMAL": "critico", "WARNING": "anormal", "NORMAL": "normal", "INSUFFICIENT_DATA": "sin_datos"}
STATE_SLUG = {"ABNORMAL": "abnormal", "WARNING": "warning", "NORMAL": "normal", "INSUFFICIENT_DATA": "no-data"}
STATE_CHIP = {"ABNORMAL": ("#fee2e2", "#991b1b"), "WARNING": ("#ffedd5", "#9a3412"),
              "NORMAL": ("#dcfce7", "#166534"), "INSUFFICIENT_DATA": ("#f1f5f9", "#475569")}
STRIP_COLOR = {"ABNORMAL": "#dc2626", "WARNING": "#ea580c", "NORMAL": "#bbf7d0", "INSUFFICIENT_DATA": "#e2e8f0"}
STRIP_EMPTY = "#f1f5f9"
ROW_TINT = {"ABNORMAL": "#fff7f7", "WARNING": "#fffaf5"}
# What a signal's meter fill is drawn with: the colour of its state.
METER_FILL = {"ABNORMAL": "#dc2626", "WARNING": "#ea580c"}

PRIORITY_STYLE = {
    "IMMEDIATE": {"dot": "#dc2626", "fontWeight": "700"},
    "SCHEDULE": {"dot": "#ea580c", "fontWeight": "600"},
    "WATCH": {"dot": "#2563eb", "fontWeight": "500"},
    "ROUTINE": {"dot": "#94a3b8", "fontWeight": "400"},
}

# Fleet tiles (R3): key, background, border, number colour, label colour, dashed border.
TILE_KEYS = ("IMMEDIATE", "SCHEDULE", "WATCH", "NO_FINDINGS", "NO_DATA")
TILE_STYLE = {
    "IMMEDIATE": ("#fef2f2", "#fecaca", "#b91c1c", "#7f1d1d", False),
    "SCHEDULE": ("#fff7ed", "#fed7aa", "#c2410c", "#7c2d12", False),
    "WATCH": ("#eff6ff", "#bfdbfe", "#1d4ed8", "#1e3a8a", False),
    "NO_FINDINGS": ("#f0fdf4", "#bbf7d0", "#15803d", "#14532d", False),
    "NO_DATA": ("#f8fafc", "#94a3b8", "#475569", "#334155", True),
}
ATTENTION_TILES = ("IMMEDIATE", "SCHEDULE", "WATCH")

# Thresholds chosen by design (spec O7).
NO_DATA_OPEN_MAX = 10          # "Sin Datos" starts open up to this many units
NO_FINDINGS_IDS_MAX = 5        # the closed "Sin Hallazgos" line lists the ids up to this many units
COMPONENT_COLUMNS_MAX = 8      # above it the fleet table switches to one "Componentes" column
COMPONENT_LIST_COLLAPSE = 6    # above it the tree folds the components that are normal or without data
CHIPS_VISIBLE = 3


def tier_of(status: Optional[str]) -> dict:
    """The colours of ``STATUS_TIERS`` for an ETL health status (never drifts from the banner's tier)."""
    return STATUS_TIERS[STATE_TIER.get(status or "", "sin_datos")]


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


def tile_text(key: str) -> str:
    return {
        "IMMEDIATE": t("telemetry_health.tile_immediate"),
        "SCHEDULE": t("telemetry_health.tile_schedule"),
        "WATCH": t("telemetry_health.tile_watch"),
        "NO_FINDINGS": t("telemetry_health.tile_no_findings"),
        "NO_DATA": t("telemetry_health.tile_no_data"),
    }[key]


def component_text(code: Optional[str]) -> str:
    if not code:
        return ""
    return t_or(f"telemetry_health.component_{str(code).lower()}", str(code).replace("_", " ").title())


def _present(value) -> bool:
    if value is None or value == "":
        return False
    try:
        return not bool(pd.isna(value))
    except (TypeError, ValueError):
        return True


def _date_text(value) -> str:
    return f"{pd.Timestamp(value):%d-%m-%Y}" if _present(value) else "—"


# --- Numbers (spec §3.5, §3.6) -----------------------------------------------------------------------------

MINUS = "−"


def format_number(value, decimals: int = 1, signed: bool = False) -> str:
    """A figure the way the reader writes it: decimal comma in Spanish, a real minus sign, and no sign at all
    on a value that rounds to zero ("0,00", never "−0,0"). ``signed`` adds "+" to positive values."""
    if not _present(value):
        return "—"
    from src.i18n import current_language

    number_ = round(float(value), decimals)
    if number_ == 0:
        number_ = 0.0                                   # drops the sign of -0.0
    text = f"{abs(number_):.{decimals}f}"
    if current_language() == "es":
        text = text.replace(".", ",")
    if number_ < 0:
        return MINUS + text
    return ("+" + text) if signed and number_ > 0 else text


number = format_number          # name kept for the chart helpers


def exact_decimals(value, cap: int = 3) -> int:
    """The fewest decimals (up to ``cap``) that represent ``value`` exactly: 0.3 -> 1, 540 -> 0."""
    if not _present(value):
        return 0
    for decimals in range(cap + 1):
        if abs(round(float(value), decimals) - float(value)) < 1e-9:
            return decimals
    return cap


def value_decimals(limits) -> int:
    """Values with units are shown with one more decimal than the finest limit of the signal needs, capped at
    3 (limits 0,3 / 0,4 / 0,8 -> 2 decimals; 540 / 570 / 620 -> 1). Without limits: 1."""
    found = [exact_decimals(v) for v in limits if _present(v)]
    return min(max(found) + 1, 3) if found else 1


def limit_text(value) -> str:
    """A limit with the fewest decimals that represent it exactly."""
    return format_number(value, exact_decimals(value))


def with_uom(value, uom, decimals: int = 1, signed: bool = False) -> str:
    text = format_number(value, decimals, signed)
    return f"{text} {uom}" if text != "—" and _present(uom) else text


# --- Fleet (R3-R5) ------------------------------------------------------------------------------------------

def fleet_components(snapshot: HealthSnapshot) -> list[str]:
    """Component columns: those with a status on the snapshot day, in the reference order."""
    frame = _day_components(snapshot)
    found = set(frame["component"].dropna()) if not frame.empty else set()
    ordered = [code for code in COMPONENT_ORDER if code in found]
    return ordered + sorted(found - set(ordered))


def column_mode(count: int) -> str:
    """How the fleet table shows components: none (one component: it is named in the subtitle), one narrow
    column each (2-8) or one "Componentes" column listing those out of normal."""
    if count <= 1:
        return "none"
    return "columns" if count <= COMPONENT_COLUMNS_MAX else "chips"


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


def explanation(snapshot: HealthSnapshot, unit: dict, with_component: bool = True) -> str:
    """"Motor › Refrigeración": the component and functional group that explain the unit's status (only the
    group when the client has a single component)."""
    status = unit.get("health_status")
    component = unit.get("dominant_component")
    if status == "NORMAL":
        return t("telemetry_health.no_findings")
    if status == "INSUFFICIENT_DATA" and not _present(component):
        return t("telemetry_health.no_usable_data")
    parts = [component_text(component)] if _present(component) and with_component else []
    group = _group_name(snapshot, unit["unit_id"], component, unit.get("dominant_functional_group"))
    if group:
        parts.append(group)
    if not parts and not with_component and _present(component):
        parts.append(component_text(component))
    return " › ".join(parts) or status_text(status)


def since_text(unit: dict, snapshot_day: Optional[date] = None) -> str:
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
    if not _present(days):
        return ""
    days = int(days)
    if days <= 1:
        return t("telemetry_health.since_today", status=status_text(status).lower())
    return t("telemetry_health.since_days", status=status_text(status).lower(), count=days)


def tile_of(unit: dict) -> str:
    """The one tile (and section) a unit belongs to: the priority tiles first, then Sin Datos / Sin Hallazgos.
    A unit out of normal whose priority is routine is not expected (O6); it is counted under Vigilar."""
    priority = unit.get("review_priority")
    if priority in ATTENTION_TILES:
        return priority
    status = unit.get("health_status")
    if status == "INSUFFICIENT_DATA":
        return "NO_DATA"
    if status == "NORMAL":
        return "NO_FINDINGS"
    return "WATCH"


def section_of(tile: str) -> str:
    return "ATTENTION" if tile in ATTENTION_TILES else tile


def matches_unit(unit_id: str, text: Optional[str]) -> bool:
    """Case-insensitive substring match on the unit id, tolerant of "_" vs "-" (T-12 finds T_12)."""
    needle = (text or "").strip().lower().replace("-", "_")
    return not needle or needle in str(unit_id).lower().replace("-", "_")


def other_components(snapshot: HealthSnapshot, unit: dict) -> list[tuple[str, str]]:
    """Components out of normal today other than the one that explains the unit, most severe first."""
    day = _day_components(snapshot)
    if day.empty:
        return []
    mine = day[day["unit_id"].eq(unit["unit_id"]) & day["status"].isin(NON_NORMAL)]
    dominant = unit.get("dominant_component")
    found = [(row["component"], row["status"]) for row in mine.to_dict("records") if row["component"] != dominant]

    def order(item):
        code, status = item
        return STATUS_ORDER.get(status, 9), COMPONENT_ORDER.index(code) if code in COMPONENT_ORDER else 99

    return sorted(found, key=order)


def also_text(others: list[tuple[str, str]]) -> str:
    if not others:
        return ""
    if len(others) == 1:
        code, status = others[0]
        return t("telemetry_health.also_in", component=component_text(code), status=status_text(status).lower())
    return t("telemetry_health.more_components", count=len(others))


def attention_row(snapshot: HealthSnapshot, unit: dict, components: list[str], by_unit: dict) -> dict:
    """A row of "Requieren Atención" (R5)."""
    mode = column_mode(len(components))
    states = by_unit.get(unit["unit_id"], {})
    others = other_components(snapshot, unit)
    since = since_text(unit, snapshot.snapshot_date)
    row = {"unit": unit["unit_id"], "_status": unit["health_status"], "status": status_text(unit["health_status"]),
           "_priority": unit["review_priority"], "priority": priority_text(unit["review_priority"]),
           "why": explanation(snapshot, unit, with_component=mode != "none"), "since": since,
           "also": also_text(others),
           "_dominant_component": unit.get("dominant_component") if _present(unit.get("dominant_component")) else None}
    if mode == "columns":
        row["cells"] = [{"component": code, "name": component_text(code),
                         "status": states.get(code) or "INSUFFICIENT_DATA"} for code in components]
    elif mode == "chips":
        out = [(code, states[code]) for code in components if states.get(code) in NON_NORMAL]
        out.sort(key=lambda item: STATUS_ORDER.get(item[1], 9))
        row["chips"] = [{"component": code, "name": component_text(code), "status": status} for code, status in out]
    return row


def fleet_model(snapshot: HealthSnapshot, tile: Optional[str] = None, search: Optional[str] = None) -> dict:
    """Everything the fleet view shows. ``counts`` always describe the whole fleet; ``tile`` (one filter at a
    time) and ``search`` only narrow the sections."""
    components = fleet_components(snapshot)
    model = {"available": snapshot.available, "components": components, "mode": column_mode(len(components)),
             "total": 0, "counts": {key: 0 for key in TILE_KEYS}, "sections": [], "no_match": False,
             "snapshot_date": snapshot.snapshot_date}
    if not snapshot.available:
        return model
    by_unit: dict[str, dict] = {}
    for row in _day_components(snapshot).to_dict("records"):
        by_unit.setdefault(row["unit_id"], {})[row["component"]] = row["status"]
    attention, no_data, no_findings = [], [], []
    for unit in sort_fleet(snapshot.units).to_dict("records"):
        key = tile_of(unit)
        model["counts"][key] += 1
        model["total"] += 1
        if tile and key != tile:
            continue
        if not matches_unit(unit["unit_id"], search):
            continue
        if key in ATTENTION_TILES:
            attention.append(attention_row(snapshot, unit, components, by_unit))
        elif key == "NO_DATA":
            seen = unit.get("data_last_seen_at")
            no_data.append({"unit": unit["unit_id"], "last_seen": _date_text(seen),
                            "_seen": pd.Timestamp(seen) if _present(seen) else pd.Timestamp.min,
                            "detail": t("telemetry_health.no_usable_data")})
        else:
            no_findings.append({"unit": unit["unit_id"], "_status": unit["health_status"],
                                "status": status_text(unit["health_status"]),
                                "why": t("telemetry_health.no_findings")})
    no_data.sort(key=lambda row: (-row["_seen"].value, row["unit"]))        # latest last data first
    for key, rows in (("ATTENTION", attention), ("NO_DATA", no_data), ("NO_FINDINGS", no_findings)):
        if rows:
            model["sections"].append({"key": key, "count": len(rows), "rows": rows})
    model["no_match"] = bool((search or "").strip()) and not model["sections"]
    return model


def section_open(key: str, count: int, overrides: Optional[dict], forced: bool = False) -> bool:
    """Whether a collapsible section is open: the reader's choice, else the design default (Sin Datos open up to
    ``NO_DATA_OPEN_MAX`` units, Sin Hallazgos closed). A tile filter opens the section it shows."""
    if key == "ATTENTION" or forced:
        return True
    if overrides and key in overrides:
        return bool(overrides[key])
    return key == "NO_DATA" and count <= NO_DATA_OPEN_MAX


def no_findings_line(rows: list[dict]) -> str:
    if len(rows) <= NO_FINDINGS_IDS_MAX:
        return t("telemetry_health.no_findings_ids", ids=", ".join(r["unit"] for r in rows))
    return t("telemetry_health.no_findings_many", count=len(rows))


def no_data_line(count: int, snapshot_date: Optional[date]) -> str:
    key = "telemetry_health.no_data_one" if count == 1 else "telemetry_health.no_data_many"
    return t(key, date=f"{snapshot_date:%d-%m-%Y}" if snapshot_date else "—")


def data_until(snapshot: HealthSnapshot) -> Optional[date]:
    return snapshot.snapshot_date


def feed_paused(snapshot: HealthSnapshot) -> bool:
    frame = snapshot.freshness
    return not frame.empty and "feed_status" in frame and (frame["feed_status"] == "PAUSED").any()


def attention_units(snapshot: HealthSnapshot) -> list[str]:
    """The units of "Requieren Atención", in review order (what the previous / next buttons walk)."""
    if not snapshot.available:
        return []
    return [u["unit_id"] for u in sort_fleet(snapshot.units).to_dict("records") if tile_of(u) in ATTENTION_TILES]


# --- Unit detail (R6) ---------------------------------------------------------------------------------------

CHECK_MARK = "\nQué revisar:"      # the telemetry ETL appends the check to every text; the page shows it apart
TIMELINE_DAYS = 30


def _rank(frame: pd.DataFrame, priority: str = "review_priority", status: str = "health_status") -> pd.DataFrame:
    return frame.assign(_p=frame[priority].map(PRIORITY_ORDER).fillna(9),
                        _s=frame[status].map(STATUS_ORDER).fillna(9))


def _unit(snapshot: HealthSnapshot, unit_id: str) -> Optional[dict]:
    if not snapshot.available or not unit_id:
        return None
    rows = snapshot.units[snapshot.units["unit_id"].eq(unit_id)]
    return None if rows.empty else rows.iloc[0].to_dict()


def unit_record(snapshot: HealthSnapshot, unit_id: str) -> Optional[dict]:
    return _unit(snapshot, unit_id)


def unit_options(snapshot: HealthSnapshot) -> list[dict]:
    """The unit selector, in review order."""
    if not snapshot.available:
        return []
    return [{"label": unit, "value": unit} for unit in sort_fleet(snapshot.units)["unit_id"]]


def unit_position(snapshot: HealthSnapshot, unit_id: str) -> Optional[tuple[int, int]]:
    """(index from 1, total) of a unit in the attention list, or ``None`` when it is not on it."""
    units = attention_units(snapshot)
    return (units.index(unit_id) + 1, len(units)) if unit_id in units else None


def neighbour_unit(snapshot: HealthSnapshot, unit_id: str, step: int) -> Optional[str]:
    units = attention_units(snapshot)
    if unit_id not in units:
        return None
    index = units.index(unit_id) + step
    return units[index] if 0 <= index < len(units) else None


def split_text(text: Optional[str]) -> str:
    """The explanation without the "Qué revisar" the ETL appends (the page lists the checks itself)."""
    if not _present(text):
        return ""
    return str(text).split(CHECK_MARK, 1)[0].strip()


def unit_summary(snapshot: HealthSnapshot, unit_id: str) -> Optional[dict]:
    unit = _unit(snapshot, unit_id)
    if unit is None:
        return None
    status = unit["health_status"]
    if status == "INSUFFICIENT_DATA":
        line = since_text(unit, snapshot.snapshot_date) or status_text(status)
    else:
        since, days = unit.get("status_since"), unit.get("days_in_status")
        if _present(since) and _present(days):
            line = t("telemetry_health.header_since", status=status_text(status),
                     date=f"{pd.Timestamp(since):%d-%m-%Y}", count=int(days))
        else:
            line = status_text(status)
    reason = unit.get("priority_reason")
    analysis = snapshot.analysis("UNIT", unit_id)
    return {"unit": unit_id, "status": status, "priority": unit["review_priority"], "line": line,
            "reason": reason if _present(reason) else None,
            "text": split_text(analysis.get("text")) if analysis and analysis.get("ai_status") == "OK" else "",
            "by_ai": bool(analysis and analysis.get("generated_by") == "LLM" and analysis.get("ai_status") == "OK")}


def unit_checks(snapshot: HealthSnapshot, unit_id: str) -> list[dict]:
    """What to review: the check of each group out of normal, most urgent first, each check once."""
    groups = snapshot.groups
    if groups.empty:
        return []
    rows = groups[groups["unit_id"].eq(unit_id) & groups["health_status"].isin(NON_NORMAL)]
    if rows.empty or "check_es" not in rows:
        return []
    out, seen = [], set()
    for row in _rank(rows).sort_values(["_p", "_s", "sort_order"]).to_dict("records"):
        check = row.get("check_es")
        if not _present(check) or check in seen:
            continue
        seen.add(check)
        out.append({"component": component_text(row["component"]), "group": row["display_name_es"], "check": check,
                    "where": f"{component_text(row['component'])} · {row['display_name_es']}"})
    return out


# --- Tree of components and groups (R7) ---------------------------------------------------------------------

def _timeline(snapshot: HealthSnapshot, unit_id: str) -> pd.DataFrame:
    frame = snapshot.components
    if frame.empty:
        return frame
    rows = frame[frame["unit_id"].eq(unit_id)].copy()
    rows["date"] = pd.to_datetime(rows["date"]).dt.date
    return rows


def timeline_days(snapshot: HealthSnapshot) -> list[date]:
    if snapshot.snapshot_date is None:
        return []
    return [snapshot.snapshot_date - timedelta(days=offset) for offset in range(TIMELINE_DAYS - 1, -1, -1)]


def strip_label(strip: list[tuple]) -> str:
    """Text alternative of a 30-day strip: "Últimos 30 días: 14 sin datos, 14 normal, 2 advertencia"."""
    counts = {status: 0 for status in ("INSUFFICIENT_DATA", "NORMAL", "WARNING", "ABNORMAL")}
    for _, status in strip:
        counts[status if status in counts else "INSUFFICIENT_DATA"] += 1
    parts = [f"{count} {status_text(status).lower()}" for status, count in counts.items() if count]
    return t("telemetry_health.strip_label", days=len(strip), parts=", ".join(parts))


def component_rows(snapshot: HealthSnapshot, unit_id: str) -> list[dict]:
    """Every component of the client (reference order): status today, 30 days of status and the group that
    explains it. A component the unit has no row for reads "Sin datos", never Normal."""
    rows = _timeline(snapshot, unit_id)
    codes = fleet_components(snapshot)
    if not codes:
        return []
    days = timeline_days(snapshot)
    out = []
    for code in codes:
        mine = rows[rows["component"].eq(code)] if not rows.empty else rows
        history = mine.set_index("date")["status"].to_dict() if not mine.empty else {}
        today = mine[mine["date"].eq(snapshot.snapshot_date)] if not mine.empty else mine
        row = today.iloc[0].to_dict() if not today.empty else {}
        status = row.get("status") if _present(row.get("status")) else "INSUFFICIENT_DATA"
        group = row.get("dominant_functional_group_name_es")
        strip = [(day, history.get(day)) for day in days]
        out.append({"component": code, "name": component_text(code), "status": status,
                    "priority": row.get("review_priority") or "ROUTINE",
                    "group": group if _present(group) and status in NON_NORMAL else None,
                    "strip": strip, "strip_label": strip_label(strip)})
    return out


def visible_components(rows: list[dict], expanded: bool, chosen: Optional[str] = None) -> list[dict]:
    """With more than ``COMPONENT_LIST_COLLAPSE`` components the ones that are normal or without data fold
    behind a button (the chosen one stays)."""
    if len(rows) <= COMPONENT_LIST_COLLAPSE or expanded:
        return rows
    shown = [r for r in rows if r["status"] in NON_NORMAL or r["component"] == chosen]
    return shown or rows


def default_component(rows: list[dict], requested: Optional[str], dominant: Optional[str]) -> Optional[str]:
    codes = [r["component"] for r in rows]
    for candidate in (requested, dominant):
        if candidate in codes:
            return candidate
    out = [r["component"] for r in rows if r["status"] in NON_NORMAL]
    return (out or codes or [None])[0]


def group_rows(snapshot: HealthSnapshot, unit_id: str, component: Optional[str]) -> list[dict]:
    """The functional groups of a component: those out of normal first, then the reference order."""
    groups = snapshot.groups
    if groups.empty or not component:
        return []
    rows = _rank(groups[groups["unit_id"].eq(unit_id) & groups["component"].eq(component)]) \
        .sort_values(["_p", "_s", "sort_order"])
    out = []
    for row in rows.to_dict("records"):
        out_of_normal = int((row.get("n_signals_abnormal") or 0) + (row.get("n_signals_warning") or 0))
        available = row.get("n_signals_available")
        out.append({"group": row["functional_group"], "name": row["display_name_es"],
                    "_status": row["health_status"], "status": status_text(row["health_status"]),
                    "out": "—" if row["health_status"] == "INSUFFICIENT_DATA" else
                    t("telemetry_health.signals_out_of", count=out_of_normal,
                      total=int(available) if _present(available) else "—"),
                    "_priority": row.get("review_priority") or "ROUTINE",
                    "priority": priority_text(row.get("review_priority")),
                    "check": row.get("check_es") if _present(row.get("check_es")) else ""})
    return out


def visible_groups(rows: list[dict], expanded: bool, chosen: Optional[str] = None) -> list[dict]:
    """The groups shown before "see the others": those out of normal (and the chosen one). All of them when
    expanded, or when none is out of normal."""
    attention = [r for r in rows if r["_status"] in NON_NORMAL or r["group"] == chosen]
    return rows if expanded or not attention else attention


def default_group(rows: list[dict], requested: Optional[str], dominant: Optional[str]) -> Optional[str]:
    codes = [r["group"] for r in rows]
    for candidate in (requested, dominant):
        if candidate in codes:
            return candidate
    out = [r["group"] for r in rows if r["_status"] in NON_NORMAL]
    return (out or codes or [None])[0]


def component_dominant_group(snapshot: HealthSnapshot, unit_id: str, component: Optional[str]) -> Optional[str]:
    rows = _timeline(snapshot, unit_id)
    if rows.empty or not component:
        return None
    today = rows[rows["component"].eq(component) & rows["date"].eq(snapshot.snapshot_date)]
    if not today.empty and _present(today.iloc[0].get("dominant_functional_group")):
        return today.iloc[0]["dominant_functional_group"]
    return None


# --- Verdict of a signal (R8) -------------------------------------------------------------------------------

STATE_ORDER = ("OPERATIONAL", "IDLE", "OFF", "ALL")
LEVEL_KEYS = ("MARGINAL", "CONDEMNING", "CRITICAL")


def level_key(level) -> Optional[str]:
    text = str(level).strip().upper() if _present(level) else ""
    return text if text in LEVEL_KEYS else None


def level_text(level: Optional[str]) -> str:
    return {"MARGINAL": t("telemetry_health.level_marginal"), "CONDEMNING": t("telemetry_health.level_condemning"),
            "CRITICAL": t("telemetry_health.level_critical")}.get(level_key(level) or "", "")


def window_text(kind: Optional[str]) -> str:
    return {"ROLLING": t("telemetry_health.window_rolling"), "LOCAL_DAY": t("telemetry_health.window_local_day"),
            "CLOCK": t("telemetry_health.window_clock"),
            "STATE_SEGMENT": t("telemetry_health.window_state_segment")}.get(kind or "", kind or "")


def window_during_text(kind: Optional[str]) -> str:
    return {"ROLLING": t("telemetry_health.during_rolling"), "LOCAL_DAY": t("telemetry_health.during_local_day"),
            "CLOCK": t("telemetry_health.during_clock"),
            "STATE_SEGMENT": t("telemetry_health.during_state_segment")}.get(kind or "", t("telemetry_health.during_other"))


def state_text(state: str) -> str:
    return {"OPERATIONAL": t("telemetry_health.state_operational"), "IDLE": t("telemetry_health.state_idle"),
            "OFF": t("telemetry_health.state_off"), "ALL": t("telemetry_health.state_all"),
            "POTENCIA": t("telemetry_health.state_power")}.get(state, state)


def side_text(direction: Optional[str]) -> str:
    """Which side of the limit the signal is at risk on: "sobre" a high limit, "bajo" a low one, "fuera de"
    either (``direction`` of signal_health_daily; a coolant pressure fires below its limit, not above)."""
    return {"ABOVE": t("telemetry_health.side_above"), "BELOW": t("telemetry_health.side_below")}.get(
        direction or "", t("telemetry_health.side_both"))


def side_word(direction: Optional[str]) -> str:
    return {"ABOVE": t("telemetry_health.side_word_above"), "BELOW": t("telemetry_health.side_word_below")}.get(
        direction or "", t("telemetry_health.side_word_both"))


def reason_text(signal: dict) -> str:
    """Why the signal is in its status: the rule that fired it, or why it has no status."""
    reason = signal.get("status_reason")
    if reason in ("HIGH_PRE_ALERT", "MEDIUM_PRE_ALERT") and _present(signal.get("trigger_fraction")):
        return t("telemetry_health.reason_rule", side=side_text(signal.get("direction")),
                 level=level_text(signal.get("trigger_level")),
                 pct=round(float(signal["trigger_fraction"]) * 100),
                 window=window_text(signal.get("trigger_window_kind")),
                 threshold=round(float(signal.get("trigger_threshold") or 0) * 100))
    return {"HIGH_PRE_ALERT": t("telemetry_health.reason_high"),
            "MEDIUM_PRE_ALERT": t("telemetry_health.reason_medium"),
            "NO_ACTIVE_PRE_ALERTS": t("telemetry_health.reason_none_active"),
            "NOT_ON_UNIT": t("telemetry_health.reason_not_on_unit"),
            "NOT_EVALUATED": t("telemetry_health.reason_not_evaluated"),
            "FLATLINED": t("telemetry_health.reason_flatlined"),
            "LOW_VALIDITY": t("telemetry_health.reason_low_validity")}.get(reason or "", "")


def _signals(snapshot: HealthSnapshot, unit_id: str, component: Optional[str], group: Optional[str]) -> pd.DataFrame:
    frame = snapshot.signals
    if frame.empty or not group:
        return pd.DataFrame()
    hit = frame["unit_id"].eq(unit_id) & frame["functional_group"].eq(group)
    if component:
        hit &= frame["component"].eq(component)
    return frame[hit]


def group_header(snapshot: HealthSnapshot, unit_id: str, component: Optional[str], group: Optional[str]) -> Optional[dict]:
    groups = snapshot.groups
    if groups.empty or not group:
        return None
    hit = groups[groups["unit_id"].eq(unit_id) & groups["functional_group"].eq(group)]
    if component:
        hit = hit[hit["component"].eq(component)]
    if hit.empty:
        return None
    row = hit.iloc[0].to_dict()
    signals = _signals(snapshot, unit_id, component, group)
    out = int(signals["health_status"].isin(NON_NORMAL).sum()) if not signals.empty else 0
    count = t("telemetry_health.signals_one") if len(signals) == 1 else \
        t("telemetry_health.signals_many", count=len(signals))
    line = t("telemetry_health.group_line", signals=count, out=out,
             priority=priority_text(row.get("review_priority")).lower())
    return {"name": row["display_name_es"], "status": row["health_status"], "line": line,
            "parent": t("telemetry_health.group_of", component=component_text(row["component"])),
            "count": len(signals)}


def signal_rows(snapshot: HealthSnapshot, unit_id: str, component: Optional[str], group: Optional[str]) -> list[dict]:
    """The signals of a group for the selector: name, state and the reason text of each."""
    signals = _signals(snapshot, unit_id, component, group)
    if signals.empty:
        return []
    out = []
    for row in _rank(signals.assign(review_priority="ROUTINE")).sort_values(["_s", "signal_id"]).to_dict("records"):
        out.append({"signal": row["signal_id"], "name": row["display_name_es"], "_status": row["health_status"],
                    "status": status_text(row["health_status"]), "why": reason_text(row)})
    return out


def natural_key(text) -> list:
    """Sorts "cilindro 2" before "cilindro 10"."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(text))]


def since_signal_text(status: Optional[str], start, latest: Optional[date], day_of: Optional[Callable] = None) -> str:
    """"Anormal desde hace 6 días" / "desde hoy", from the trigger's start to the client's latest data day.
    Empty when the signal has no start date."""
    if not _present(start) or latest is None:
        return ""
    moment = pd.Timestamp(start)
    day = day_of(moment) if day_of else moment.date()
    days = max((latest - day).days, 0)
    word = status_text(status)
    if days == 0:
        return t("telemetry_health.since_today", status=word)
    return t("telemetry_health.row_since_one" if days == 1 else "telemetry_health.since_days", status=word, count=days)


def limit_line(signal: dict) -> str:
    """"Límite crítico · 50 %": the level that fired and how much of the window it was beyond; the signal's
    reason text when either is missing."""
    level, fraction = level_key(signal.get("trigger_level")), signal.get("trigger_fraction")
    if level and _present(fraction):
        return t("telemetry_health.row_limit", level=level_text(level), pct=round(float(fraction) * 100))
    return reason_text(signal)


def signal_list_model(snapshot: HealthSnapshot, unit_id: str, component: Optional[str], group: Optional[str],
                      chosen: Optional[str], expanded: bool = False, day_of: Optional[Callable] = None) -> dict:
    """The group's signal list (R1): urgent signals first (state, then the longest running, then name); the
    others collapse behind one button. ``mode``: ``single`` (one signal, no list card), ``flat`` (up to three, no
    collapse), ``open`` (none out of normal: all listed), or ``collapse``. An ABNORMAL or WARNING signal is never
    hidden."""
    frame = _signals(snapshot, unit_id, component, group)
    rows = []
    for record in frame.to_dict("records") if not frame.empty else []:
        start = record.get("trigger_observed_start")
        rows.append({"signal": record["signal_id"], "name": record["display_name_es"], "_status": record["health_status"],
                     "status": status_text(record["health_status"]), "why": reason_text(record),
                     "since": since_signal_text(record["health_status"], start, snapshot.snapshot_date, day_of)
                     if record["health_status"] in NON_NORMAL else "",
                     "limit": limit_line(record) if record["health_status"] in NON_NORMAL else reason_text(record),
                     "_start": pd.Timestamp(start) if _present(start) else pd.Timestamp.max.tz_localize("UTC")})
    urgent = sorted((r for r in rows if r["_status"] in NON_NORMAL),
                    key=lambda r: (STATUS_ORDER.get(r["_status"], 9), r["_start"], natural_key(r["name"])))
    others = sorted((r for r in rows if r["_status"] not in NON_NORMAL), key=lambda r: natural_key(r["name"]))
    total, out = len(rows), len(urgent)
    mode = "single" if total == 1 else "flat" if total <= 3 else "open" if out == 0 else "collapse"
    pinned = next((r for r in others if r["signal"] == chosen), None) if mode == "collapse" and not expanded else None
    hidden = [r for r in others if r is not pinned] if mode == "collapse" else []
    return {"mode": mode, "total": total, "out": out, "urgent": urgent, "others": others, "pinned": pinned,
            "hidden": hidden, "expanded": bool(expanded) and mode == "collapse",
            "summary": " · ".join(r["name"] for r in hidden)}


def default_signal(rows: list[dict], requested: Optional[str], dominant: Optional[str] = None) -> Optional[str]:
    codes = [r["signal"] for r in rows]
    for candidate in (requested, dominant):
        if candidate in codes:
            return candidate
    out = [r["signal"] for r in rows if r["_status"] in NON_NORMAL]
    return (out or codes or [None])[0]


def group_dominant_signal(snapshot: HealthSnapshot, unit_id: str, component: Optional[str],
                          group: Optional[str]) -> Optional[str]:
    groups = snapshot.groups
    if groups.empty or not group or "dominant_signal_id" not in groups:
        return None
    hit = groups[groups["unit_id"].eq(unit_id) & groups["functional_group"].eq(group)]
    if component:
        hit = hit[hit["component"].eq(component)]
    value = None if hit.empty else hit.iloc[0].get("dominant_signal_id")
    return value if _present(value) else None


def signal_detail(snapshot: HealthSnapshot, unit_id: str, signal_id: Optional[str]) -> Optional[dict]:
    frame = snapshot.signals
    if frame.empty or not signal_id:
        return None
    hit = frame[frame["unit_id"].eq(unit_id) & frame["signal_id"].eq(signal_id)]
    return None if hit.empty else hit.iloc[0].to_dict()


def _trigger_moment(signal: dict) -> Optional[pd.Timestamp]:
    observed = signal.get("trigger_observed_start")
    return pd.Timestamp(observed) if _present(observed) else None


def trigger_day(signal: dict) -> Optional[date]:
    moment = _trigger_moment(signal)
    return moment.date() if moment is not None else None


def verdict(signal: dict, analysis_text: str = "") -> dict:
    """What the signal did, in plain words, from the published fields only (no AI, no recalculation).

    ``headline``: the verdict line; ``paragraph``: the ETL's signal text, or a sentence built from the
    trigger fields when there is none; ``meter``: the rule evidence, only when the signal has a trigger."""
    status = signal.get("health_status")
    reason = signal.get("status_reason")
    direction = signal.get("direction")
    level = level_key(signal.get("trigger_level"))
    has_fraction = _present(signal.get("trigger_fraction"))
    out = {"status": status, "kind": "reason", "headline": reason_text(signal), "paragraph": "", "meter": None}
    if status in NON_NORMAL:
        out["kind"] = "triggered"
        if level:
            key = {"ABOVE": "verdict_above", "BELOW": "verdict_below"}.get(direction or "", "verdict_both")
            out["headline"] = t(f"telemetry_health.{key}", level=level_text(level))
        else:
            out["headline"] = t("telemetry_health.verdict_generic")
    elif status == "NORMAL" and reason == "NO_ACTIVE_PRE_ALERTS":
        out["kind"] = "normal"
        out["headline"] = t("telemetry_health.verdict_normal")
    paragraph = split_text(analysis_text)
    if not paragraph and out["kind"] == "triggered" and has_fraction:
        moment = _trigger_moment(signal)
        paragraph = t("telemetry_health.verdict_fallback",
                      date=f"{moment:%d-%m}" if moment is not None else "—",
                      time=f"{moment:%H:%M}" if moment is not None else "—",
                      window=window_during_text(signal.get("trigger_window_kind")),
                      side=side_word(direction), level=level_text(level) or "—",
                      pct=round(float(signal["trigger_fraction"]) * 100),
                      threshold=round(float(signal.get("trigger_threshold") or 0) * 100))
    out["paragraph"] = paragraph
    if out["kind"] == "triggered" and has_fraction and _present(signal.get("trigger_threshold")):
        out["meter"] = rule_meter(signal)
    return out


def rule_meter(signal: dict) -> dict:
    """The rule evidence: how much of the window the signal spent on the failing side against the threshold."""
    fraction = round(float(signal["trigger_fraction"]) * 100)
    threshold = round(float(signal["trigger_threshold"]) * 100)
    moment = _trigger_moment(signal)
    rolling = signal.get("trigger_window_kind") == "ROLLING"
    unit_key = {"ABOVE": "meter_unit_above", "BELOW": "meter_unit_below"}.get(signal.get("direction") or "",
                                                                             "meter_unit_both")
    chip = None
    if fraction == threshold:
        chip = t("telemetry_health.meter_equal")
    elif fraction > threshold:
        chip = t("telemetry_health.meter_above")
    return {"label": t("telemetry_health.meter_worst_hour" if rolling else "telemetry_health.meter_rule"),
            "value": fraction, "unit": t(f"telemetry_health.{unit_key}"), "threshold": threshold,
            "threshold_text": t("telemetry_health.meter_threshold", threshold=threshold), "chip": chip,
            "when": f"{moment:%d-%m-%Y %H:%M}" if moment is not None else "", "fill": METER_FILL.get(
                signal.get("health_status"), "#2563eb")}


# --- Context tiles (R10) ------------------------------------------------------------------------------------

def _comparison_chip(delta, decimals: int, above: str, below: str, equal: str) -> Optional[str]:
    if not _present(delta):
        return None
    shown = round(float(delta), decimals)
    return equal if shown == 0 else (above if shown > 0 else below)


def context_tiles(signal: dict, decimals: int = 1) -> list[dict]:
    """Three tiles below the chart: against the fleet, against its own history, data quality. The comparisons
    carry neutral chips only (the ETL defines no "relevant" difference, spec O3)."""
    uom = signal.get("uom")
    p50, fleet = signal.get("p50"), signal.get("fleet_p50")
    delta_fleet = float(p50) - float(fleet) if _present(p50) and _present(fleet) else None
    n_units = signal.get("fleet_n_units")
    fleet_tile = {
        "key": "fleet", "label": t("telemetry_health.tile_fleet"), "gauge": None,
        "chip": _comparison_chip(delta_fleet, decimals, t("telemetry_health.chip_fleet_above"),
                                 t("telemetry_health.chip_fleet_below"), t("telemetry_health.chip_fleet_equal")),
        "value": with_uom(delta_fleet, uom, decimals, signed=True), "sub": t("telemetry_health.tile_fleet_sub"),
        "caption": t("telemetry_health.tile_fleet_caption", unit=with_uom(p50, uom, decimals),
                     fleet=with_uom(fleet, uom, decimals), count=int(n_units)) if _present(fleet) and _present(n_units)
        else (t("telemetry_health.tile_fleet_caption_short", unit=with_uom(p50, uom, decimals))
              if _present(p50) else "")}
    delta = signal.get("delta_vs_baseline")
    baseline = signal.get("own_baseline_p50")
    history_tile = {
        "key": "history", "label": t("telemetry_health.tile_history"), "gauge": None,
        "chip": _comparison_chip(float(delta) if _present(delta) else None, decimals,
                                 t("telemetry_health.chip_history_above"), t("telemetry_health.chip_history_below"),
                                 t("telemetry_health.chip_history_equal")),
        "value": with_uom(delta, uom, decimals, signed=True), "sub": t("telemetry_health.tile_history_sub"),
        "caption": t("telemetry_health.tile_history_caption", median=with_uom(baseline, uom, decimals))
        if _present(baseline) else ""}
    valid = signal.get("valid_ratio")
    flat = bool(signal.get("is_flatlined")) if _present(signal.get("is_flatlined")) else False
    version = signal.get("limits_version")
    quality_tile = {
        "key": "quality", "label": t("telemetry_health.tile_quality"), "chip": None,
        "gauge": round(float(valid) * 100) if _present(valid) else None,
        "value": f"{round(float(valid) * 100)} %" if _present(valid) else "—",
        "sub": t("telemetry_health.tile_quality_sub"),
        "caption": t("telemetry_health.card_quality_flat" if flat else "telemetry_health.card_quality_ok")
        + (f" · {t('telemetry_health.limits_version', version=version)}" if _present(version) else "")}
    return [fleet_tile, history_tile, quality_tile]

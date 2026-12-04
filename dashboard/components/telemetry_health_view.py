"""View model of the telemetry health views (*Monitoreo: Telemetría*).

Turns the published snapshot (src/data/telemetry_health.py) into what the tables show. Nothing is
recomputed: statuses, priorities and "what explains it" come as the telemetry ETL published them; this
module only picks, orders and words them for the reader's language. Raw codes stay in ``_``-prefixed
fields for filters, styles and navigation.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable, Optional

import pandas as pd

from src.data.telemetry_health import PRIORITY_ORDER, STATUS_ORDER, HealthSnapshot, sort_fleet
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


def fleet_rows(snapshot: HealthSnapshot, statuses: Optional[Iterable[str]] = None) -> list[dict]:
    """One row per unit, in review order. ``statuses`` (raw codes) filter the rows."""
    if not snapshot.available:
        return []
    by_unit: dict[str, dict] = {}
    for row in _day_components(snapshot).to_dict("records"):
        by_unit.setdefault(row["unit_id"], {})[row["component"]] = row["status"]
    wanted = set(statuses or ())
    rows = []
    for unit in sort_fleet(snapshot.units).to_dict("records"):
        unit_id = unit["unit_id"]
        if wanted and unit["health_status"] not in wanted:
            continue
        row = {"unit": unit_id, "_status": unit["health_status"],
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


def data_until(snapshot: HealthSnapshot) -> Optional[date]:
    return snapshot.snapshot_date


def feed_paused(snapshot: HealthSnapshot) -> bool:
    frame = snapshot.freshness
    return not frame.empty and "feed_status" in frame and (frame["feed_status"] == "PAUSED").any()


# --- Unit detail (mockup "2 · Unidad") -------------------------------------------------------------------

CHECK_MARK = "\nQué revisar:"      # the telemetry ETL appends the check to every text; the page shows it apart
TIMELINE_DAYS = 30
STRIP_COLOR = {"ABNORMAL": "#c9353f", "WARNING": "#f2bf3a", "NORMAL": "#cfe5d3", "INSUFFICIENT_DATA": "#e5e7eb"}
STRIP_EMPTY = "#f3f4f6"


def _rank(frame: pd.DataFrame, priority: str = "review_priority", status: str = "health_status") -> pd.DataFrame:
    return frame.assign(_p=frame[priority].map(PRIORITY_ORDER).fillna(9),
                        _s=frame[status].map(STATUS_ORDER).fillna(9))


def _unit(snapshot: HealthSnapshot, unit_id: str) -> Optional[dict]:
    if not snapshot.available or not unit_id:
        return None
    rows = snapshot.units[snapshot.units["unit_id"].eq(unit_id)]
    return None if rows.empty else rows.iloc[0].to_dict()


def unit_options(snapshot: HealthSnapshot) -> list[dict]:
    """The unit selector, in review order."""
    if not snapshot.available:
        return []
    return [{"label": unit, "value": unit} for unit in sort_fleet(snapshot.units)["unit_id"]]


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
        if _present(since) and _present(days) and not pd.isna(days):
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
        out.append({"where": f"{component_text(row['component'])} · {row['display_name_es']}", "check": check})
    return out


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


def component_rows(snapshot: HealthSnapshot, unit_id: str) -> list[dict]:
    """Each component of the unit: status today, 30 days of status, the group that explains it, priority."""
    rows = _timeline(snapshot, unit_id)
    if rows.empty:
        return []
    days = timeline_days(snapshot)
    today = rows[rows["date"].eq(snapshot.snapshot_date)]
    out = []
    for row in _rank(today, status="status").to_dict("records"):
        history = rows[rows["component"].eq(row["component"])].set_index("date")["status"].to_dict()
        group = row.get("dominant_functional_group_name_es")
        out.append({"component": row["component"], "name": component_text(row["component"]),
                    "status": row["status"], "priority": row.get("review_priority") or "ROUTINE",
                    "group": group if _present(group) and row["status"] in NON_NORMAL else None,
                    "strip": [(day, history.get(day)) for day in days],
                    "_order": (row["_p"], row["_s"], COMPONENT_ORDER.index(row["component"])
                               if row["component"] in COMPONENT_ORDER else 99)})
    out.sort(key=lambda r: r["_order"])
    return out


def default_component(rows: list[dict], requested: Optional[str], dominant: Optional[str]) -> Optional[str]:
    codes = [r["component"] for r in rows]
    for candidate in (requested, dominant):
        if candidate in codes:
            return candidate
    return codes[0] if codes else None


def _usual_pct(snapshot: HealthSnapshot, unit_id: str, signal_id: Optional[str]) -> int:
    """% of minutes over the marginal limit of a healthy fleet: 2 %, or 4 % for signals at risk both ways."""
    signals = snapshot.signals
    if signals.empty or not signal_id or "direction" not in signals:
        return 2
    hit = signals[signals["unit_id"].eq(unit_id) & signals["signal_id"].eq(signal_id)]
    return 4 if not hit.empty and hit.iloc[0]["direction"] == "BOTH" else 2


def minutes_over_marginal(ratio, usual: int) -> Optional[int]:
    """exceedance_ratio × the healthy share: the % of the day's minutes over the marginal limit."""
    if not _present(ratio) or pd.isna(ratio):
        return None
    return int(round(float(ratio) * usual))


def group_rows(snapshot: HealthSnapshot, unit_id: str, component: Optional[str]) -> list[dict]:
    """The functional groups of a component, in reference order (signals that measure the same thing)."""
    groups = snapshot.groups
    if groups.empty or not component:
        return []
    rows = _rank(groups[groups["unit_id"].eq(unit_id) & groups["component"].eq(component)]) \
        .sort_values(["_p", "_s", "sort_order"])            # what needs attention first, then reference order
    out = []
    for row in rows.to_dict("records"):
        out_of_normal = int((row.get("n_signals_abnormal") or 0) + (row.get("n_signals_warning") or 0))
        available = row.get("n_signals_available")
        usual = _usual_pct(snapshot, unit_id, row.get("dominant_signal_id"))
        pct = minutes_over_marginal(row.get("max_exceedance_ratio"), usual)
        out.append({"group": row["functional_group"], "name": row["display_name_es"],
                    "_status": row["health_status"], "status": status_text(row["health_status"]),
                    "out": "—" if row["health_status"] == "INSUFFICIENT_DATA" else
                    t("telemetry_health.signals_of", count=out_of_normal,
                      total=int(available) if _present(available) and not pd.isna(available) else "—"),
                    "minutes": f"{pct} %" if pct is not None else "—", "usual": f"{usual} %",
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


def component_summary(snapshot: HealthSnapshot, unit_id: str, component: Optional[str]) -> dict:
    analysis = snapshot.analysis("COMPONENT", unit_id, component=component) if component else None
    ok = bool(analysis and analysis.get("ai_status") == "OK")
    dominant = None
    rows = _timeline(snapshot, unit_id)
    if not rows.empty and component:
        today = rows[rows["component"].eq(component) & rows["date"].eq(snapshot.snapshot_date)]
        if not today.empty and _present(today.iloc[0].get("dominant_functional_group")):
            dominant = today.iloc[0]["dominant_functional_group"]
    return {"text": split_text(analysis.get("text")) if ok else "",
            "by_ai": ok and analysis.get("generated_by") == "LLM", "dominant_group": dominant}


# --- Evidence of a functional group (mockup "3 · Evidencia") ---------------------------------------------

STATE_ORDER = ("OPERATIONAL", "IDLE", "OFF", "ALL")


def number(value, decimals: int = 1) -> str:
    """A figure the way the reader writes it: decimal comma in Spanish."""
    if not _present(value) or pd.isna(value):
        return "—"
    from src.i18n import current_language

    text = f"{float(value):.{decimals}f}"
    return text.replace(".", ",") if current_language() == "es" else text


def _with_uom(value, uom) -> str:
    text = number(value)
    return f"{text} {uom}" if text != "—" and _present(uom) else text


def level_text(level: Optional[str]) -> str:
    return {"MARGINAL": t("telemetry_health.level_marginal"), "CONDEMNING": t("telemetry_health.level_condemning"),
            "CRITICAL": t("telemetry_health.level_critical")}.get(level or "", level or "")


def window_text(kind: Optional[str]) -> str:
    return {"ROLLING": t("telemetry_health.window_rolling"), "LOCAL_DAY": t("telemetry_health.window_local_day"),
            "CLOCK": t("telemetry_health.window_clock"),
            "STATE_SEGMENT": t("telemetry_health.window_state_segment")}.get(kind or "", kind or "")


def state_text(state: str) -> str:
    return {"OPERATIONAL": t("telemetry_health.state_operational"), "IDLE": t("telemetry_health.state_idle"),
            "OFF": t("telemetry_health.state_off"), "ALL": t("telemetry_health.state_all")}.get(state, state)


def side_text(direction: Optional[str]) -> str:
    """Which side of the limit the signal is at risk on: "sobre" a high limit, "bajo" a low one, "fuera de"
    either (``direction`` of signal_health_daily; a coolant pressure fires below its limit, not above)."""
    return {"ABOVE": t("telemetry_health.side_above"), "BELOW": t("telemetry_health.side_below")}.get(
        direction or "", t("telemetry_health.side_both"))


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
    line = t("telemetry_health.group_line", component=component_text(row["component"]).lower(),
             signals=count, out=out, priority=priority_text(row.get("review_priority")).lower())
    return {"name": row["display_name_es"], "status": row["health_status"], "line": line,
            "check": row.get("check_es") if _present(row.get("check_es")) else None}


def signal_rows(snapshot: HealthSnapshot, unit_id: str, component: Optional[str], group: Optional[str]) -> list[dict]:
    signals = _signals(snapshot, unit_id, component, group)
    if signals.empty:
        return []
    out = []
    for row in _rank(signals.assign(review_priority="ROUTINE")).sort_values(["_s", "signal_id"]).to_dict("records"):
        usual = 4 if row.get("direction") == "BOTH" else 2
        pct = minutes_over_marginal(row.get("exceedance_ratio"), usual)
        fleet = row.get("fleet_p50")
        median = _with_uom(row.get("p50"), row.get("uom"))
        out.append({"signal": row["signal_id"], "name": row["display_name_es"],
                    "_status": row["health_status"], "status": status_text(row["health_status"]),
                    "why": reason_text(row), "minutes": f"{pct} %" if pct is not None else "—",
                    "median": t("telemetry_health.median_vs_fleet", median=median, fleet=_with_uom(fleet, row.get("uom")))
                    if _present(fleet) and not pd.isna(fleet) else median})
    return out


def default_signal(rows: list[dict], requested: Optional[str]) -> Optional[str]:
    codes = [r["signal"] for r in rows]
    if requested in codes:
        return requested
    out = [r["signal"] for r in rows if r["_status"] in NON_NORMAL]
    return (out or codes or [None])[0]


def signal_detail(snapshot: HealthSnapshot, unit_id: str, signal_id: Optional[str]) -> Optional[dict]:
    frame = snapshot.signals
    if frame.empty or not signal_id:
        return None
    hit = frame[frame["unit_id"].eq(unit_id) & frame["signal_id"].eq(signal_id)]
    return None if hit.empty else hit.iloc[0].to_dict()


def evidence_cards(signal: dict) -> list[dict]:
    """The four figures behind the status: the rule, the fleet, its own history, the quality of the data."""
    uom = signal.get("uom")
    cards = []
    if _present(signal.get("trigger_fraction")):
        observed = signal.get("trigger_observed_start")
        when = f"{pd.Timestamp(observed):%d-%m %H:%M}" if _present(observed) else "—"
        cards.append({"title": t("telemetry_health.card_rule"),
                      "value": f"{round(float(signal['trigger_fraction']) * 100)} %",
                      "unit": t("telemetry_health.card_rule_unit", window=window_text(signal.get("trigger_window_kind")),
                                side=side_text(signal.get("direction")).lower(),
                                level=level_text(signal.get("trigger_level"))),
                      "note": t("telemetry_health.card_rule_note",
                                threshold=round(float(signal.get("trigger_threshold") or 0) * 100), when=when)})
    else:
        cards.append({"title": t("telemetry_health.card_rule"), "value": "—",
                      "unit": t("telemetry_health.card_rule_none"), "note": ""})
    cards.append({"title": t("telemetry_health.card_fleet"), "value": _with_uom(signal.get("p50"), uom),
                  "unit": t("telemetry_health.card_fleet_unit", fleet=_with_uom(signal.get("fleet_p50"), uom)),
                  "note": t("telemetry_health.card_fleet_note", count=int(signal["fleet_n_units"]))
                  if _present(signal.get("fleet_n_units")) and not pd.isna(signal.get("fleet_n_units")) else ""})
    delta = signal.get("delta_vs_baseline")
    cards.append({"title": t("telemetry_health.card_history"),
                  "value": ("+" if _present(delta) and not pd.isna(delta) and float(delta) > 0 else "")
                  + _with_uom(delta, uom),
                  "unit": t("telemetry_health.card_history_unit"),
                  "note": t("telemetry_health.card_history_note", median=_with_uom(signal.get("own_baseline_p50"), uom))
                  if _present(signal.get("own_baseline_p50")) and not pd.isna(signal.get("own_baseline_p50")) else ""})
    valid = signal.get("valid_ratio")
    flat = bool(signal.get("is_flatlined")) if _present(signal.get("is_flatlined")) else False
    cards.append({"title": t("telemetry_health.card_quality"),
                  "value": f"{round(float(valid) * 100)} %" if _present(valid) and not pd.isna(valid) else "—",
                  "unit": t("telemetry_health.card_quality_unit"),
                  "note": (t("telemetry_health.card_quality_flat") if flat else t("telemetry_health.card_quality_ok"))
                  + (f" · {t('telemetry_health.limits_version', version=signal['limits_version'])}"
                     if _present(signal.get("limits_version")) else "")})
    return cards


def state_options(daily: pd.DataFrame) -> list[str]:
    found = set(daily["operating_state"]) if not daily.empty else set()
    return [state for state in STATE_ORDER if state in found] or ["ALL"]


def default_state(states: list[str], requested: Optional[str]) -> str:
    if requested in states:
        return requested
    return "OPERATIONAL" if "OPERATIONAL" in states else states[0]

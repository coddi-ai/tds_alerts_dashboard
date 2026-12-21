"""What the Revisión and Resumen screens do with a ``Review`` before drawing it: source / classification / search
filters, the KPI-tile filters, previous / next, the evidence table rows and the "sent by" text.

Pure functions (no Dash): the screens, the Excel and the tests share them, so they cannot disagree.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.data import alert_followup_model as model
from src.data.alert_followup_config import (
    ALERTA,
    ANORMAL,
    SOURCE_ALERTS,
    SOURCE_FLEET_HISTORY,
    SOURCE_PREDICTIVE,
    STATUS_ORDER,
    client_config,
)
from src.data.unit_ids import normalize_unit_id, unit_key

ALL = "all"
KPI_INFORMED = "informed"
KPI_KEYS = (KPI_INFORMED,) + tuple(STATUS_ORDER)


# --------------------------------------------------------------------------- filters


def enabled_sources(client: str) -> Tuple[str, ...]:
    cfg = client_config(client)
    return tuple(cfg.sources) if cfg else ()


def restrict_source(review: model.Review, source: Optional[str]) -> model.Review:
    """The review as if only one source existed: its units, roll-ups and KPIs are rebuilt from that source's items."""
    if not source or source == ALL:
        return review
    items = {key: item for key, item in review.items.items() if item.source == source}
    rows = model.build_units(items, review.ctx, review.cutoff)
    return model.Review(review.client, review.cutoff, items, rows, model.summarize(rows), review.index, review.ctx)


def restrict(review: model.Review, source: Optional[str] = None, classification: str = ALL) -> model.Review:
    """A review narrowed by source (items rebuilt) and by unit classification (units kept); its summary is recomputed,
    so tiles, charts, table and Excel built from it always agree."""
    narrowed = restrict_source(review, source)
    if classification not in (ANORMAL, ALERTA):
        return narrowed
    rows = [row for row in narrowed.rows if row.classification == classification]
    return model.Review(narrowed.client, narrowed.cutoff, narrowed.items, rows, model.summarize(rows), narrowed.index, narrowed.ctx)


def load_review(client: str, day_value: Any = None, source: Optional[str] = None, classification: str = ALL) -> model.Review:
    """The review "as of" a day (``"today"``/empty = now) for the current viewer, narrowed like the screens do."""
    clean_source = source if source in enabled_sources(client) else ALL
    return restrict(model.get_review(client, cutoff_for(day_value)), clean_source, classification)


def matches_query(unit: str, query: str) -> bool:
    """``CT-184`` matches "184", "ct 184" is not a thing: the query is compared as a unit spelling fragment."""
    text = str(query or "").strip()
    if not text:
        return True
    return (normalize_unit_id(text).casefold() in normalize_unit_id(unit).casefold()
            or unit_key(text).casefold() in unit_key(unit).casefold())


def _kpi_matches(row: model.UnitRow, kpi: Optional[str]) -> bool:
    if not kpi or kpi == ALL:
        return True
    if kpi == KPI_INFORMED:
        return row.informed
    return row.status == kpi


def filter_rows(rows: Sequence[model.UnitRow], query: str = "", classification: str = ALL,
                kpi: Optional[str] = None) -> List[model.UnitRow]:
    out = []
    for row in rows:
        if classification in (ANORMAL, ALERTA) and row.classification != classification:
            continue
        if not matches_query(row.unit, query) or not _kpi_matches(row, kpi):
            continue
        out.append(row)
    return out


def units_without_items(review: model.Review, names: Sequence[str], query: str = "") -> List[str]:
    """The "Sin alertas" block: known units the viewer may see that have no open item (any source)."""
    with_items = {unit_key(item.unit) for item in review.items.values() if item.is_open}
    out = []
    for name in names:
        unit = normalize_unit_id(name)
        if unit_key(unit) in with_items or not review.ctx.unit_visible(unit) or not matches_query(unit, query):
            continue
        out.append(unit)
    return out


def neighbours(rows: Sequence[model.UnitRow], unit: Optional[str]) -> Dict[str, Any]:
    """Previous / next unit in ``rows`` order and the "1 / 13" position (``position`` is 0 when the unit is not listed)."""
    names = [row.unit for row in rows]
    if unit not in names:
        return {"prev": None, "next": None, "position": 0, "total": len(names)}
    index = names.index(unit)
    return {
        "prev": names[index - 1] if index > 0 else None,
        "next": names[index + 1] if index < len(names) - 1 else None,
        "position": index + 1,
        "total": len(names),
    }


def item_neighbours(row: model.UnitRow, item_id: Optional[str]) -> Dict[str, Any]:
    ids = [item.item_id for item in row.items]
    if item_id not in ids:
        return {"prev": None, "next": None, "position": 0, "total": len(ids)}
    index = ids.index(item_id)
    return {
        "prev": ids[index - 1] if index > 0 else None,
        "next": ids[index + 1] if index < len(ids) - 1 else None,
        "position": index + 1,
        "total": len(ids),
    }


def system_counts(row: model.UnitRow) -> List[Tuple[str, int]]:
    """``(system label, items)`` for the "Sistema" chips of a unit, in item order (one item per system and source)."""
    counts: Dict[str, int] = {}
    for item in row.items:
        counts[item.system_label] = counts.get(item.system_label, 0) + 1
    return list(counts.items())


# --------------------------------------------------------------------------- dates


def parse_day(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def cutoff_for(value: Any) -> Optional[datetime]:
    """``"today"``/empty -> now (``None``); a ``YYYY-MM-DD`` day -> the end of that Santiago calendar day."""
    day = parse_day(value)
    if day is None or day >= datetime.now(model.LOCAL_TZ).date():
        return None
    return model.end_of_local_day(day)


def previous_review_date(days: Sequence[date], selected: Optional[date]) -> Optional[date]:
    """The review date right before ``selected`` (``days`` newest first); with no selection (``Hoy``) the newest."""
    ordered = sorted(days, reverse=True)
    if selected is None:
        return ordered[0] if ordered else None
    return next((day for day in ordered if day < selected), None)


# --------------------------------------------------------------------------- evidence table


@dataclass
class EvidenceRow:
    when: str                 # ISO instant (UTC) or "" - shown through the local display conversion
    label: str                # the "Alerta" column: system · type text
    classification: str       # the "Severidad" pill: for alerts the unit's status (the item's), not a per-alert level
    sent: List[str]           # sent_at of the e-mails that carried it
    platform: bool
    alert_id: Optional[str]   # alerts only: the row links to /monitoring/alerts?alert=<id>


def evidence_rows(item: model.Item, index: model.DeliveryIndex, platform: bool) -> List[EvidenceRow]:
    """The read-only "Alertas incluidas" table of an item, newest first."""
    rows: List[EvidenceRow] = []
    for ref in item.evidence:
        sent = model.evidence_email_dates(item, ref, index)
        if item.source == SOURCE_ALERTS:
            label = " · ".join(part for part in (item.system_label, str(ref.get("trigger") or "")) if part)
            rows.append(EvidenceRow(str(ref.get("ts") or ""), label, item.classification, sent, platform,
                                    str(ref.get("alert_id") or "") or None))
        elif item.source == SOURCE_FLEET_HISTORY:
            level = str(ref.get("level") or "").lower()
            cls = ANORMAL if level in ("high", "alta", "critical") else ALERTA
            week = str(ref.get("week") or "").strip()
            text = str(ref.get("text") or item.title or item.system_label)
            rows.append(EvidenceRow(str(ref.get("ts") or ""), f"{week} · {text}" if week else text, cls, sent, platform, None))
        else:
            ranking = ref.get("ranking")
            tail = f" · ranking {ranking:g}" if isinstance(ranking, (int, float)) else ""
            mode = str(ref.get("peor_modo") or "").replace("_", " ").title()
            label = f"{item.system_label}: {mode}{tail}" if mode else f"{item.system_label}{tail}"
            rows.append(EvidenceRow(str(ref.get("ts") or ""), label, str(ref.get("estado") or item.classification)
                                    if str(ref.get("estado") or "") in (ANORMAL, ALERTA) else item.classification,
                                    sent, platform, None))
    rows.sort(key=lambda r: r.when, reverse=True)
    return rows


def newest_evidence_day(item: model.Item) -> Optional[date]:
    """The day of the newest evidence of an item (the "Alertas · 07/12" caption of its chip)."""
    stamp = item.evidence_at or max((str(ref.get("ts") or "") for ref in item.evidence), default="")
    return model.local_date(stamp) if stamp else None


def source_tag_key(source: str) -> str:
    return {SOURCE_ALERTS: "alert_followup.source.alerts", SOURCE_FLEET_HISTORY: "alert_followup.source.fleet_history",
            SOURCE_PREDICTIVE: "alert_followup.source.predictive"}.get(source, "alert_followup.source.alerts")

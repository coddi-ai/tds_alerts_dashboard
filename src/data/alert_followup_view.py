"""What the Revisión and Resumen screens do with a ``Review`` before drawing it: scope / status / system / source / search
filters, the KPI-tile filters, previous / next, "next pending", the evidence rows and the freshness strip.

Pure functions (no Dash): the screens, the Excel and the tests share them, so they cannot disagree.

Sources are read through ``ADAPTERS`` (UI v2 spec §2.C.2): one adapter per source says what its evidence rows look like, how
an alerta's evidence is summarised in one line and which chip names it, so a new source is one adapter and the screens do not
change.
"""

from __future__ import annotations

import ast
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from src.data import alert_followup_freshness as freshness
from src.data import alert_followup_model as model
from src.data import alert_followup_unit_status as unit_status
from src.data.alert_followup_config import (
    ALERTA,
    ANORMAL,
    SOURCE_ALERTS,
    SOURCE_FLEET_HISTORY,
    SOURCE_PREDICTIVE,
    STATUS_ORDER,
    STATUS_SOURCE_FLEET_HISTORY,
    client_config,
)
from src.data.unit_ids import normalize_unit_id, unit_key
from src.i18n import t

ALL = "all"
KPI_INFORMED = "informed"
KPI_KEYS = (KPI_INFORMED,) + tuple(STATUS_ORDER)

SCOPE_NEWS, SCOPE_PENDING, SCOPE_ALL = "news", "pending", "all"
SCOPES = (SCOPE_NEWS, SCOPE_PENDING, SCOPE_ALL)
DEFAULT_SCOPE = SCOPE_NEWS

STATUS_FILTERS = (ANORMAL, ALERTA, unit_status.NORMAL)      # what the "Estado" control offers besides "Todos"
EVIDENCE_SHOWN = 3                                           # screen 3 lists the most recent detections
CARD_DETECTIONS_SHOWN = 5                                    # a unit card lists this many detections, then "+N más"


# --------------------------------------------------------------------------- filters


def enabled_sources(client: str) -> Tuple[str, ...]:
    cfg = client_config(client)
    return tuple(cfg.sources) if cfg else ()


def shows_informed(client: str) -> bool:
    cfg = client_config(client)
    return bool(cfg and cfg.show_informed)


def _rebuilt(review: model.Review, items: Dict[str, model.Item]) -> model.Review:
    rows = model.build_units(items, review.ctx, review.cutoff, review.statuses)
    return model.Review(review.client, review.cutoff, items, rows, model.summarize(rows), review.index, review.ctx, review.statuses)


def restrict_source(review: model.Review, source: Optional[str]) -> model.Review:
    """The review as if only one source existed: its units, roll-ups and KPIs are rebuilt from that source's items."""
    if not source or source == ALL:
        return review
    return _rebuilt(review, {key: item for key, item in review.items.items() if item.source == source})


def restrict_system(review: model.Review, system: Optional[str]) -> model.Review:
    """The review as if only the alertas of one (canonical) system existed: units without one disappear, the others count
    only that system's alertas (spec §2.B.3)."""
    if not system or system == ALL:
        return review
    return _rebuilt(review, {key: item for key, item in review.items.items() if item.system_label == system})


def restrict(review: model.Review, source: Optional[str] = None, classification: str = ALL, system: Optional[str] = None) -> model.Review:
    """A review narrowed by source and system (items rebuilt) and by unit status (units kept); its summary is recomputed,
    so tiles, charts, table and Excel built from it always agree."""
    narrowed = restrict_system(restrict_source(review, source), system)
    if classification not in unit_status.UNIT_STATUSES:
        return narrowed
    rows = [row for row in narrowed.rows if row.classification == classification]
    return model.Review(narrowed.client, narrowed.cutoff, narrowed.items, rows, model.summarize(rows), narrowed.index, narrowed.ctx,
                        narrowed.statuses)


def load_review(client: str, day_value: Any = None, source: Optional[str] = None, classification: str = ALL,
                system: Optional[str] = None) -> model.Review:
    """The review "as of" a day (``"today"``/empty = now) for the current viewer, narrowed like the screens do. The unit
    status is today's (Histórico de flota is not kept per day)."""
    clean_source = source if source in enabled_sources(client) else ALL
    return restrict(model.get_review(client, cutoff_for(day_value)), clean_source, classification, system)


def systems_in(review: model.Review) -> List[str]:
    """The canonical system names present in the alertas of the review, in natural order (the "Sistema" options)."""
    names = {item.system_label for item in review.items.values() if item.is_open and review.ctx.unit_visible(item.unit)}
    return sorted((name for name in names if name), key=model.natural_key)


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


def in_scope(row: model.UnitRow, scope: Optional[str], reference: Optional[model.Reference]) -> bool:
    if scope == SCOPE_PENDING:
        return row.pending > 0
    if scope == SCOPE_NEWS and reference is not None:
        return model.row_news(row, reference) > 0
    return True


def scope_counts(rows: Sequence[model.UnitRow], reference: model.Reference) -> Dict[str, int]:
    """Units in each scope (the numbers of "Con novedades N · Pendientes N · Todas N")."""
    return {SCOPE_NEWS: model.news_units(rows, reference), SCOPE_PENDING: model.pending_units(rows), SCOPE_ALL: len(rows)}


def filter_rows(rows: Sequence[model.UnitRow], query: str = "", classification: str = ALL, kpi: Optional[str] = None,
                scope: Optional[str] = None, reference: Optional[model.Reference] = None) -> List[model.UnitRow]:
    """``rows`` (already in review order) narrowed by search, unit status, KPI tile and scope; the order is kept."""
    out = []
    for row in rows:
        if classification in unit_status.UNIT_STATUSES and row.classification != classification:
            continue
        if not matches_query(row.unit, query) or not _kpi_matches(row, kpi) or not in_scope(row, scope, reference):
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


# --------------------------------------------------------------------------- the alertas of a unit


def last_detection(item: model.Item) -> str:
    """The instant of the newest evidence of an alerta (ISO), ``""`` without any."""
    return item.evidence_at or max((str(ref.get("ts") or "") for ref in item.evidence), default="")


def ordered_items(row: model.UnitRow, reference: Optional[model.Reference] = None) -> List[model.Item]:
    """The alertas of a unit as the screens list them (spec §2.B.5): those with a novedad first, then by the newest
    detection, newest first. Previous / next and "next pending" walk this order."""
    items = sorted(row.items, key=lambda item: (model.natural_key(item.system_label), item.item_id))
    items.sort(key=last_detection, reverse=True)                  # stable: ties keep the system order
    if reference is not None:
        items.sort(key=lambda item: 0 if model.item_news(item, reference) else 1)
    return items


def item_neighbours(row: model.UnitRow, item_id: Optional[str], reference: Optional[model.Reference] = None) -> Dict[str, Any]:
    ids = [item.item_id for item in ordered_items(row, reference)]
    if item_id not in ids:
        return {"prev": None, "next": None, "position": 0, "total": len(ids)}
    index = ids.index(item_id)
    return {
        "prev": ids[index - 1] if index > 0 else None,
        "next": ids[index + 1] if index < len(ids) - 1 else None,
        "position": index + 1,
        "total": len(ids),
    }


def pending_items(row: model.UnitRow, reference: Optional[model.Reference] = None) -> List[model.Item]:
    return [item for item in ordered_items(row, reference) if not item.answer]


def next_pending(rows: Sequence[model.UnitRow], unit: str, item_id: Optional[str],
                 reference: Optional[model.Reference] = None) -> Optional[Tuple[str, str]]:
    """Where "Guardar y siguiente pendiente" goes (spec §2.B.8): the next alerta without a response in the same unit (the
    ones after the current alerta first, then any before it), else the first alerta without a response of the first unit,
    in the order of ``rows`` (the list in scope, in A.2 order), that has one. ``None`` when nothing is pending: the
    review is complete. The alerta just saved is never offered again."""
    row = next((r for r in rows if r.unit == unit), None)
    if row is not None:
        ordered = ordered_items(row, reference)
        ids = [item.item_id for item in ordered]
        start = ids.index(item_id) + 1 if item_id in ids else 0
        for item in ordered[start:] + ordered[:start]:
            if not item.answer and item.item_id != item_id:
                return row.unit, item.item_id
    for other in rows:
        if other.unit == unit:
            continue
        first = next(iter(pending_items(other, reference)), None)
        if first is not None:
            return other.unit, first.item_id
    return None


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


def newest_evidence_day(item: model.Item) -> Optional[date]:
    """The day of the newest evidence of an item (the "Última alerta 19/12" of a card, the date of a list row)."""
    stamp = last_detection(item)
    return model.local_date(stamp) if stamp else None


@dataclass(frozen=True)
class UnitDetection:
    """One detection of a unit, whatever its system or source: a row of the unit's chronological list."""
    item: model.Item          # the alerta it belongs to (its answer is the detection's answer)
    when: str                 # ISO instant (UTC) or ""
    label: str                # what raised it in a few words: the signal, or the finding
    trigger: str
    detail: str
    is_new: bool
    alert_id: Optional[str]   # alerts only: links to /monitoring/alerts?alert=<id>


def unit_detections(row: model.UnitRow, reference: Optional[model.Reference] = None, pending_only: bool = False) -> List[UnitDetection]:
    """Every detection of a unit in ONE list, newest first, not grouped by system. ``pending_only`` leaves out those of the
    alertas somebody already answered."""
    out: List[UnitDetection] = []
    for item in ordered_items(row):
        if pending_only and item.answer:
            continue
        source = adapter(item.source)
        for ref in item.evidence:
            trigger, detail = source.evidence_row(item, ref)
            label = (_signal(ref.get("variable")) or item.system_label) if source.links_to_alert else (detail or trigger)
            out.append(UnitDetection(
                item, str(ref.get("ts") or ""), label, trigger, detail,
                bool(reference is not None and model.evidence_is_new(ref, reference)),
                str(ref.get("alert_id") or "") or None if source.links_to_alert else None))
    out.sort(key=lambda d: d.when, reverse=True)              # stable: ties keep the order of the alertas
    return out


# --------------------------------------------------------------------------- sources: evidence through adapters


@dataclass
class EvidenceRow:
    when: str                 # ISO instant (UTC) or "" - shown through the local display conversion
    trigger: str              # "Qué disparó la alerta": what raised it, in words
    detail: str               # "Detalle": what it says
    is_new: bool              # arrived after the review reference day
    sent: List[str]           # sent_at of the e-mails that carried it
    platform: bool
    alert_id: Optional[str]   # alerts only: the trigger links to /monitoring/alerts?alert=<id>


Formatter = Callable[[str, str], str]       # (ISO instant, strftime pattern) -> text in the platform's display time


@dataclass(frozen=True)
class SourceAdapter:
    key: str
    name_key: str                                            # i18n key of the chip text ("Alertas")
    icon: str                                                # Font Awesome classes of the chip
    count_key: str                                           # i18n key of "N detecciones" style counts (singular / plural suffix _one/_many)
    evidence_row: Callable[[model.Item, dict], Tuple[str, str]]     # ref -> (trigger text, detail text)
    evidence_line: Callable[[model.Item, Formatter], str]           # the alerta's evidence in one line (screen 2)
    links_to_alert: bool = False


_TRIGGER_NAMES = {"telemetria": "Telemetría", "tribologia": "Tribología", "oil": "Aceite", "aceite": "Aceite"}


def _plain(text: Any) -> str:
    return " ".join(str(text or "").split())


def _unmarked(text: Any) -> str:
    """An alert message as plain text: the model writes some of them with Markdown bold (``**DIAGNÓSTICO:**``)."""
    return _plain(str(text or "").replace("**", ""))


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


def _signal(value: Any) -> str:
    """The first signal of a ``variable`` stored as a code or as the text of a list (``"['Neumáticos']"``), by its catalogue label."""
    parsed: Any = value
    if isinstance(parsed, str):
        try:
            parsed = ast.literal_eval(parsed)
        except (ValueError, SyntaxError):
            pass
    if isinstance(parsed, (list, tuple, set)):
        parsed = next(iter(parsed), None)
    code = _plain(parsed)
    if not code:
        return ""
    try:
        from src.charts.signals import signal_label

        return signal_label(code) or code
    except Exception:  # noqa: BLE001 - a missing catalogue must not break a screen
        return code


def _alerts_trigger(item: model.Item, ref: dict) -> Tuple[str, str]:
    kind = _plain(ref.get("trigger"))
    kind = _TRIGGER_NAMES.get(_fold(kind), kind)
    signal = _signal(ref.get("variable")) or _plain(ref.get("subsistema")) or _plain(ref.get("componente"))
    text = " · ".join(part for part in (kind, signal) if part) or item.system_label
    return text, _unmarked(ref.get("detail"))


def _plural_text(n: int, key: str) -> str:
    return t(f"{key}_one") if n == 1 else t(f"{key}_many", count=n)


def _alerts_line(item: model.Item, fmt: Formatter) -> str:
    last = last_detection(item)
    text = _plural_text(len(item.evidence), "alert_followup.detections")
    return f"{text} · {t('alert_followup.last_detection', when=fmt(last, '%d/%m %H:%M'))}" if last else text


def _week_number(week: Any) -> str:
    text = _plain(week)
    return text.rsplit("W", 1)[-1].lstrip("0") if "W" in text else text


def _level_text(level: Any) -> str:
    key = _plain(level).lower()
    return t(f"alert_followup.level.{key}") if key in ("critical", "high", "alert", "alta", "critico") else _plain(level)


def _fleet_trigger(item: model.Item, ref: dict) -> Tuple[str, str]:
    week = _week_number(ref.get("week"))
    head = t("alert_followup.evidence.fleet_week", week=week, level=_level_text(ref.get("level"))) if week else _level_text(ref.get("level"))
    return head, _plain(ref.get("text") or item.title)


def _newest_ref(item: model.Item) -> dict:
    return max(item.evidence, key=lambda r: str(r.get("ts") or ""), default={})


def _fleet_line(item: model.Item, fmt: Formatter) -> str:
    ref = _newest_ref(item)
    week = _week_number(ref.get("week"))
    return t("alert_followup.evidence.fleet_week", week=week, level=_level_text(ref.get("level"))) if week else _plain(item.title)


def _ranking_text(ref: dict) -> str:
    ranking, delta = ref.get("ranking"), ref.get("delta_ranking")
    if not isinstance(ranking, (int, float)):
        return ""
    text = t("alert_followup.evidence.ranking", value=f"{ranking:g}")
    if isinstance(delta, (int, float)) and delta:
        text += " " + t("alert_followup.evidence.ranking_delta", delta=f"{delta:+.1f}".replace(".", ","))
    return text


def _predictive_trigger(item: model.Item, ref: dict) -> Tuple[str, str]:
    mode = _plain(ref.get("peor_modo")).replace("_", " ").title()
    head = f"{item.system_label}: {mode}" if mode else item.system_label
    return head, _ranking_text(ref)


def _predictive_line(item: model.Item, fmt: Formatter) -> str:
    return _ranking_text(_newest_ref(item)) or _plain(item.title) or item.system_label


ADAPTERS: Dict[str, SourceAdapter] = {
    SOURCE_ALERTS: SourceAdapter(SOURCE_ALERTS, "alert_followup.source.alerts", "far fa-bell", "alert_followup.detections",
                                 _alerts_trigger, _alerts_line, links_to_alert=True),
    SOURCE_FLEET_HISTORY: SourceAdapter(SOURCE_FLEET_HISTORY, "alert_followup.source.fleet_history", "fas fa-clock-rotate-left",
                                        "alert_followup.records", _fleet_trigger, _fleet_line),
    SOURCE_PREDICTIVE: SourceAdapter(SOURCE_PREDICTIVE, "alert_followup.source.predictive", "fas fa-chart-line",
                                     "alert_followup.records", _predictive_trigger, _predictive_line),
}


def adapter(source: str) -> SourceAdapter:
    return ADAPTERS.get(source, ADAPTERS[SOURCE_ALERTS])


def source_tag_key(source: str) -> str:
    return adapter(source).name_key


def evidence_line(item: model.Item, fmt: Formatter) -> str:
    return adapter(item.source).evidence_line(item, fmt)


def evidence_rows(item: model.Item, index: model.DeliveryIndex, platform: bool,
                  reference: Optional[model.Reference] = None) -> List[EvidenceRow]:
    """Every detection of an alerta, newest first (screens show the first ``EVIDENCE_SHOWN`` unless "Ver todas")."""
    source = adapter(item.source)
    rows: List[EvidenceRow] = []
    for ref in item.evidence:
        trigger, detail = source.evidence_row(item, ref)
        alert_id = str(ref.get("alert_id") or "") or None if source.links_to_alert else None
        rows.append(EvidenceRow(str(ref.get("ts") or ""), trigger, detail,
                                bool(reference is not None and model.evidence_is_new(ref, reference)),
                                model.evidence_email_dates(item, ref, index), platform, alert_id))
    rows.sort(key=lambda r: r.when, reverse=True)
    return rows


# --------------------------------------------------------------------------- freshness strip


def data_strip(client: str, *, show_errors: bool = False, now: Optional[datetime] = None) -> freshness.Strip:
    """The chips of the "Datos al ..." strip: one per source enabled for the client (spec §2.B.4)."""
    week = ""
    if SOURCE_FLEET_HISTORY in enabled_sources(client):
        if unit_status.source_of(client) == STATUS_SOURCE_FLEET_HISTORY:
            week = unit_status.load_unit_statuses(client).week_number
    return freshness.strip(client, now=now or datetime.now(timezone.utc), fleet_week=week, show_errors=show_errors)

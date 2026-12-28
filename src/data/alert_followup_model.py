"""Read model of "Seguimiento de alertas": every number the screens show, computed from the events.

Nothing here is stored. ``fold`` replays the immutable events of ``alert_followup_store`` into items; the rest are
pure functions over those items (unit roll-up, KPIs, "as of" views, quality figures), so the screen, the Resumen tab
and the Excel always agree, and any of it can be rebuilt at any time.

Vocabulary (spec §1.4): an *item* is one (client, unit, source, system) and may group several alerts. That is what the
events and the pipeline work with (``fold``). The screens answer each detection on its own, so a ``Review`` holds the items
split by ``split_detections``: one ``Item`` per piece of evidence. A *response* is a ``response_saved`` event; the *unit status* is the roll-up of §4.3; a unit is *informed* when it is visible to the
client on the platform or was e-mailed (§3.3).

No Dash import here: the job, the screen and the Excel all use it.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time as day_time, timedelta, timezone
from functools import lru_cache
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from src.data import alert_followup_store as store
from src.data import alert_followup_unit_status as unit_status
from src.data.alert_followup_config import (
    ALERTA,
    ANORMAL,
    SOURCE_ALERTS,
    SOURCE_FLEET_HISTORY,
    SOURCE_PREDICTIVE,
    STATUS_CON_ACCION,
    STATUS_EN_EVALUACION,
    STATUS_NO,
    STATUS_SIN_RESPUESTA,
    STATUS_ORDER,
    canonical_system,
)
from src.data.unit_ids import normalize_unit_id, unit_key

LOCAL_TZ = ZoneInfo("America/Santiago")

EVENT_DETECTED = "item_detected"
EVENT_EVIDENCE = "item_evidence_added"
EVENT_RESOLVED = "item_resolved"
EVENT_REOPENED = "item_reopened"
EVENT_RECLASSIFIED = "item_reclassified"   # the classification changed and no evidence did (data pipeline spec §2.4)
EVENT_RESPONSE = "response_saved"

CLASS_RANK = {ANORMAL: 2, ALERTA: 1}

# The service that shows each source to the client on the platform. Predictive is one service per component
# (``predictive-motor``): the item's system is the component key.
SOURCE_SERVICE = {
    SOURCE_ALERTS: "monitoring-alerts",
    SOURCE_FLEET_HISTORY: "overview-emin-historical",
}


# --------------------------------------------------------------------------- identity


def item_id_for(client: str, unit: str, source: str, system: str) -> str:
    """Deterministic id of an item (spec §3.4): the same (client, unit, source, system) is always the same item.

    The unit is compared by identity (``CT_184`` = ``CT-184``) and the system ignoring case and outer spaces, so a
    spelling change in a source never creates a second item for the same thing."""
    raw = "|".join((str(client).strip().lower(), unit_key(unit), str(source).strip(), str(system).strip().casefold()))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def evidence_key(source: str, ref: dict) -> str:
    """What identifies one piece of evidence, to tell "already recorded" from "new"."""
    if source == SOURCE_ALERTS:
        return f"a|{ref.get('alert_id')}"
    if source == SOURCE_FLEET_HISTORY:
        return f"f|{ref.get('week')}|{ref.get('finding_id')}"
    return f"p|{ref.get('component')}|{ref.get('fecha')}"


@lru_cache(maxsize=200_000)
def _moment(text: str) -> Optional[datetime]:
    return store.parse_iso(text)


def moment(value: Any) -> Optional[datetime]:
    return _moment(value) if isinstance(value, str) else store.parse_iso(value)


def local_date(value: Any) -> Optional[date]:
    """The America/Santiago calendar day of an instant (the day a meeting is dated by)."""
    when = moment(value)
    return when.astimezone(LOCAL_TZ).date() if when else None


def end_of_local_day(day: date) -> datetime:
    """The last instant of a Santiago calendar day, in UTC (the cut-off of "as of that day")."""
    nxt = datetime.combine(day + timedelta(days=1), day_time.min, tzinfo=LOCAL_TZ)
    return (nxt - timedelta(microseconds=1)).astimezone(timezone.utc)


def natural_key(text: str) -> tuple:
    return tuple(int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", str(text)))


# --------------------------------------------------------------------------- items


@dataclass
class Item:
    item_id: str
    client: str
    unit: str
    source: str
    system: str
    title: str = ""
    summary: str = ""               # what the item says now ("5 alertas en Motor (últimos 30 días); última 07/12"): "Esta semana" in the Excel
    classification: str = ALERTA
    is_open: bool = True
    detected_at: str = ""
    resolved_at: Optional[str] = None
    evidence: List[dict] = field(default_factory=list)
    evidence_at: Optional[str] = None
    responses: List[dict] = field(default_factory=list)   # oldest first
    seen_counts: List[int] = field(default_factory=list)  # per response: how many pieces of evidence existed when it was saved
    retired: frozenset = frozenset()                      # evidence keys closed by a resolution and not flagged again on reopening
    parent_id: str = ""                                   # set on a split item: the ``item_id`` its events are written to
    detection_id: str = ""                                # set on a split item: which piece of evidence it is

    @property
    def latest_response(self) -> Optional[dict]:
        return self.responses[-1] if self.responses else None

    @property
    def answer(self) -> Optional[str]:
        latest = self.latest_response
        return latest.get("answer") if latest else None

    @property
    def system_label(self) -> str:
        return system_label(self.source, self.system, self.client)

    @property
    def new_evidence(self) -> int:
        """Evidence newer than what the last response had seen (the "N nuevas" badge); 0 without a response."""
        latest = self.latest_response
        if not latest:
            return 0
        seen = moment(latest.get("evidence_seen_at"))
        if seen is None:
            return 0
        return sum(1 for ref in self.evidence if (moment(ref.get("ts")) or seen) > seen)


PREDICTIVE_LABELS = {"motor": "Motor", "transmision": "Transmisión"}


def system_label(source: str, system: str, client: str = "") -> str:
    """What the system chip says: the stored text, with the predictive component key written properly and the client's
    ``system_aliases`` applied (two spellings of one system are one name, so the "Sistema" filter lists it once)."""
    if source == SOURCE_PREDICTIVE:
        return PREDICTIVE_LABELS.get(str(system).lower(), str(system).replace("_", " ").title())
    return canonical_system(client, str(system)) if client else str(system)


def _extend_evidence(item: Item, refs: Iterable[dict]) -> None:
    seen = {evidence_key(item.source, ref) for ref in item.evidence}
    for ref in refs or []:
        key = evidence_key(item.source, ref)
        if key not in seen:
            seen.add(key)
            item.evidence.append(ref)


def _touch_evidence_at(item: Item, value: Any) -> None:
    when = moment(value)
    if when and (item.evidence_at is None or when > (moment(item.evidence_at) or when)):
        item.evidence_at = value


def fold(events: Sequence[dict], cutoff: Optional[datetime] = None) -> Dict[str, Item]:
    """Replay events (oldest first) into items. With ``cutoff`` only what had happened by then counts."""
    items: Dict[str, Item] = {}
    for event in events:
        if cutoff is not None:
            when = moment(event.get("occurred_at"))
            if when is None or when > cutoff:
                continue
        kind = event.get("event_type")
        item_id = event.get("item_id")
        if not item_id:
            continue
        if kind == EVENT_DETECTED:
            existing = items.get(item_id)
            if existing is not None:
                # A second detection of an item the log already knows is a duplicate (two writers emitted the same
                # logical event under different ids, or a late partial backfill dated a detection the full one dated
                # earlier; spec §2.4.7). It never reopens a closed item and never re-dates the first detection. What it
                # says is what an evidence event of that moment would have said (the newer evidence, classification and
                # summary of an item that is open), so the items come out the same however the history was replayed.
                _extend_evidence(existing, event.get("evidence"))
                _touch_evidence_at(existing, event.get("evidence_at"))
                if existing.is_open:
                    existing.classification = event.get("classification") or existing.classification
                    existing.summary = event.get("summary") or existing.summary
                continue
            item = Item(
                item_id=item_id, client=event.get("client", ""), unit=normalize_unit_id(event.get("unit", "")),
                source=event.get("source", ""), system=event.get("system", ""),
            )
            item.title = event.get("title") or item.title
            item.summary = event.get("summary") or item.summary
            item.classification = event.get("classification") or item.classification
            item.is_open = True
            item.detected_at = event.get("occurred_at", "")
            _extend_evidence(item, event.get("evidence"))
            _touch_evidence_at(item, event.get("evidence_at"))
            items[item_id] = item
            continue
        item = items.get(item_id)
        if item is None:
            continue  # an event of an item this view (a cut-off, a hidden source) never saw
        if kind == EVENT_EVIDENCE:
            _extend_evidence(item, event.get("evidence"))
            _touch_evidence_at(item, event.get("evidence_at"))
            item.classification = event.get("classification") or item.classification
            item.summary = event.get("summary") or item.summary
        elif kind == EVENT_RECLASSIFIED:
            item.classification = event.get("to") or event.get("classification") or item.classification
            item.summary = event.get("summary") or item.summary
        elif kind == EVENT_RESOLVED:
            item.is_open = False
            item.resolved_at = event.get("occurred_at")
        elif kind == EVENT_REOPENED:
            flagged = {evidence_key(item.source, ref) for ref in event.get("evidence") or []}
            item.retired = frozenset(evidence_key(item.source, ref) for ref in item.evidence) - flagged
            item.is_open = True
            item.resolved_at = None
            item.classification = event.get("classification") or item.classification
            item.summary = event.get("summary") or item.summary
            _extend_evidence(item, event.get("evidence"))
            _touch_evidence_at(item, event.get("evidence_at"))
        elif kind == EVENT_RESPONSE:
            item.responses.append(event)
            item.seen_counts.append(len(item.evidence))
        # any other event type is ignored: a newer writer may know types this reader does not (spec §2.4.7)
    return items


# --------------------------------------------------------------------------- one item per detection


def detection_id_for(source: str, ref: dict) -> str:
    return hashlib.sha1(evidence_key(source, ref).encode("utf-8")).hexdigest()[:12]


def split_detections(items: Dict[str, Item]) -> Dict[str, Item]:
    """The items as the screens answer them: one per detection, each with its own responses.

    A response names the detections it answers (``detection_ids``). One saved before that field existed answered the whole
    system, so it counts for every detection the system had at that moment and for none that arrived later. Detections closed
    by a resolution stay closed when the system is flagged again. An item without evidence is left whole."""
    out: Dict[str, Item] = {}
    for item in items.values():
        if not item.evidence:
            out[item.item_id] = item
            continue
        summary = item_summary(item)
        for position, ref in enumerate(item.evidence):
            if evidence_key(item.source, ref) in item.retired:
                continue
            detection_id = detection_id_for(item.source, ref)
            responses = [
                response for response, seen in zip(item.responses, item.seen_counts)
                if (detection_id in response["detection_ids"] if response.get("detection_ids") else position < seen)
            ]
            split = replace(item, item_id=f"{item.item_id}-{detection_id}", parent_id=item.item_id, detection_id=detection_id,
                            summary=summary, evidence=[ref], evidence_at=ref.get("ts") or item.evidence_at,
                            responses=responses, seen_counts=[1] * len(responses), retired=frozenset())
            out[split.item_id] = split
    return out


# --------------------------------------------------------------------------- state cache

_STATE: Dict[str, Tuple[tuple, List[dict], Dict[str, Item]]] = {}
_ASOF: Dict[Tuple[str, tuple, str], Dict[str, Item]] = {}


def clear_cache() -> None:
    _STATE.clear()
    _ASOF.clear()
    _REVIEWS.clear()


def load_state(client: str) -> Tuple[List[dict], Dict[str, Item]]:
    """``(events, items)`` of a client as of now, cached on the newest event (the fold of 6 months is not redone per click)."""
    events = store.load_events(client)
    sig = store.signature(events)
    cached = _STATE.get(client)
    if cached and cached[0] == sig:
        return cached[1], cached[2]
    items = fold(events)
    _STATE[client] = (sig, events, items)
    for key in [k for k in _ASOF if k[0] == client]:
        _ASOF.pop(key, None)
    return events, items


def items_as_of(client: str, cutoff: Optional[datetime]) -> Dict[str, Item]:
    """The items as they were at ``cutoff`` (``None`` = now)."""
    events, items = load_state(client)
    if cutoff is None:
        return items
    key = (client, store.signature(events), store.iso(cutoff))
    cached = _ASOF.get(key)
    if cached is None:
        if len(_ASOF) > 64:
            _ASOF.clear()
        cached = _ASOF[key] = fold(events, cutoff)
    return cached


# --------------------------------------------------------------------------- context: who sees what


@dataclass
class Context:
    """The three things that depend on who is looking and what was e-mailed (all injectable for tests)."""

    client: str
    unit_visible: Callable[[str], bool] = lambda unit: True              # the VIEWER may see this unit
    platform_visible: Callable[["Item"], bool] = lambda item: True       # a CLIENT USER sees it on the platform
    deliveries: Sequence[dict] = ()


def default_context(client: str, deliveries: Optional[Sequence[dict]] = None) -> Context:
    """The real rules: the viewer's unit filter, and the visibility a client user of this client has."""
    from config.client_services import is_service_enabled
    from src.data import unit_filter

    def unit_visible(unit: str) -> bool:
        return unit_filter.is_unit_visible(client, unit)

    def platform_visible(item: Item) -> bool:
        service = SOURCE_SERVICE.get(item.source) or f"predictive-{str(item.system).lower()}"
        if not is_service_enabled(client, service):
            return False
        with unit_filter.viewing_as(admin=False):
            return unit_filter.is_unit_visible(client, item.unit)

    return Context(client, unit_visible, platform_visible,
                   store.load_deliveries(client) if deliveries is None else deliveries)


@dataclass
class DeliveryIndex:
    by_alert: Dict[Tuple[str, str], List[str]] = field(default_factory=dict)   # (unit key, alert id) -> sent_at
    by_unit: Dict[str, List[str]] = field(default_factory=dict)                # unit key -> sent_at (no alert ids)


def delivery_index(deliveries: Sequence[dict], cutoff: Optional[datetime] = None) -> DeliveryIndex:
    """Which e-mails mentioned what (spec §3.3): alerts by (unit, alert id), the other sources by unit."""
    index = DeliveryIndex()
    for delivery in deliveries:
        sent = delivery.get("sent_at")
        when = moment(sent)
        if when is None or (cutoff is not None and when > cutoff):
            continue
        for entry in delivery.get("items") or []:
            key = unit_key(entry.get("unit", ""))
            alert_ids = [str(a) for a in (entry.get("alert_ids") or [])]
            for alert_id in alert_ids:
                index.by_alert.setdefault((key, alert_id), []).append(sent)
            if not alert_ids:
                index.by_unit.setdefault(key, []).append(sent)
    return index


def email_dates(item: Item, index: DeliveryIndex) -> List[str]:
    """The ``sent_at`` of every e-mail that carried this item, oldest first."""
    key = unit_key(item.unit)
    if item.source == SOURCE_ALERTS:
        sent: List[str] = []
        for ref in item.evidence:
            sent.extend(index.by_alert.get((key, str(ref.get("alert_id"))), []))
    else:
        sent = list(index.by_unit.get(key, []))
    return sorted(set(sent))


def evidence_email_dates(item: Item, ref: dict, index: DeliveryIndex) -> List[str]:
    """The e-mails that carried one evidence row (an alert), or the unit-level ones for the other sources."""
    key = unit_key(item.unit)
    if item.source == SOURCE_ALERTS:
        return sorted(set(index.by_alert.get((key, str(ref.get("alert_id"))), [])))
    return sorted(set(index.by_unit.get(key, [])))


# --------------------------------------------------------------------------- unit roll-up


def rollup_status(items: Sequence[Item]) -> str:
    """The unit status (spec §4.3): any Sí -> Con acción; else any En evaluación; else all No -> No; else Sin respuesta."""
    answers = [item.answer for item in items]
    if "si" in answers:
        return STATUS_CON_ACCION
    if "en_evaluacion" in answers:
        return STATUS_EN_EVALUACION
    if answers and all(answer == "no" for answer in answers):
        return STATUS_NO
    return STATUS_SIN_RESPUESTA


def item_status(item: Item) -> str:
    return {"si": STATUS_CON_ACCION, "en_evaluacion": STATUS_EN_EVALUACION, "no": STATUS_NO}.get(item.answer or "", STATUS_SIN_RESPUESTA)


def worst_classification(items: Sequence[Item]) -> str:
    return max((item.classification for item in items), key=lambda c: CLASS_RANK.get(c, 0), default=ALERTA)


@dataclass
class UnitRow:
    unit: str
    classification: str                     # the UNIT STATUS (anormal / alerta / normal / none), see ``alert_followup_unit_status``
    items: List[Item]                       # open items, worst classification first
    status: str
    pending: int
    answered: int
    informed: bool
    platform: bool
    emailed: List[str]                      # sent_at of every e-mail that carried any of its items
    latest_response: Optional[dict]         # the most recently saved response among its items

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def last_email_date(self) -> Optional[date]:
        return local_date(self.emailed[-1]) if self.emailed else None


def sort_key(row: UnitRow) -> tuple:
    """Order of every list of units (UI v2 §2.A.2): Anormal, Alerta, Normal, Sin estado; the unit with more pending alertas
    first; then the unit id in natural order, ignoring case. It is fixed: there is no "Ordenar por"."""
    return (unit_status.rank(row.classification), -row.pending, natural_key(row.unit))


def item_order(item: Item) -> tuple:
    return (-CLASS_RANK.get(item.classification, 0), natural_key(item.system_label), item.source)


def build_units(items: Dict[str, Item], ctx: Context, cutoff: Optional[datetime] = None,
                statuses: Optional[unit_status.UnitStatuses] = None) -> List[UnitRow]:
    """One row per unit that has open items the viewer may see, in review order. The unit status is the one of
    ``statuses`` (Histórico de flota / General); without it (tests, a caller that has none) it falls back to the worst
    classification of the unit's items."""
    index = delivery_index(ctx.deliveries, cutoff)
    by_unit: Dict[str, List[Item]] = {}
    for item in items.values():
        if item.is_open and ctx.unit_visible(item.unit):
            by_unit.setdefault(item.unit, []).append(item)
    rows: List[UnitRow] = []
    for unit, group in by_unit.items():
        group.sort(key=item_order)
        emailed = sorted({sent for item in group for sent in email_dates(item, index)})
        platform = any(ctx.platform_visible(item) for item in group)
        responses = [item.latest_response for item in group if item.latest_response]
        latest = max(responses, key=lambda r: (str(r.get("occurred_at")), str(r.get("event_id"))), default=None)
        answered = sum(1 for item in group if item.answer)
        rows.append(UnitRow(
            unit=unit, classification=statuses.status(unit) if statuses is not None else worst_classification(group),
            items=group, status=rollup_status(group),
            pending=len(group) - answered, answered=answered, informed=platform or bool(emailed), platform=platform,
            emailed=emailed, latest_response=latest,
        ))
    rows.sort(key=sort_key)
    return rows


def pending_units(rows: Sequence[UnitRow]) -> int:
    """Units with at least one unanswered item (the "Pendientes" scope of the Revisión tab)."""
    return sum(1 for row in rows if row.pending)


# --------------------------------------------------------------------------- novedades (UI v2 §2.B.1)


@dataclass(frozen=True)
class Reference:
    """The date the meeting list is measured from: a *novedad* is evidence that arrived AFTER ``day``.

    ``day`` is the latest Santiago day before today on which the client saved a response (a day, not an instant, so the list
    does not move while a meeting is in progress); ``None`` when there was no earlier review, and then everything is new.
    ``since`` is the date the screens print ("desde el 14/12"): ``day``, or the start of the data window without one."""

    day: Optional[date]
    since: Optional[date]


def today_local() -> date:
    return datetime.now(LOCAL_TZ).date()


def review_reference(items: Iterable[Item], today: Optional[date] = None) -> Reference:
    today = today or today_local()
    days, evidence_days = set(), []
    for item in items:
        for response in item.responses:
            day = local_date(response.get("occurred_at"))
            if day and day < today:
                days.add(day)
        for ref in item.evidence:
            day = local_date(ref.get("ts"))
            if day:
                evidence_days.append(day)
    if days:
        latest = max(days)
        return Reference(latest, latest)
    return Reference(None, min(evidence_days) if evidence_days else today)


def client_reference(client: str, today: Optional[date] = None) -> Reference:
    """The reference of a client, from its whole event log (not narrowed to what the viewer may see)."""
    return review_reference(load_state(str(client).strip().lower())[1].values(), today)


def evidence_is_new(ref: dict, reference: Reference) -> bool:
    day = local_date(ref.get("ts"))
    if day is None:
        return False
    return reference.day is None or day > reference.day


def item_news(item: Item, reference: Reference) -> int:
    """How many pieces of evidence of the alerta arrived after the reference day."""
    return sum(1 for ref in item.evidence if evidence_is_new(ref, reference))


def row_news(row: UnitRow, reference: Reference) -> int:
    """How many alertas of the unit have a novedad (the "N nuevas" of its card)."""
    return sum(1 for item in row.items if item_news(item, reference))


def news_units(rows: Sequence[UnitRow], reference: Reference) -> int:
    """Units with at least one novedad: the number of the sidebar badge and of the Revisión tab badge."""
    return sum(1 for row in rows if row_news(row, reference))


# --------------------------------------------------------------------------- KPIs


def _status_counts(rows: Sequence[UnitRow]) -> Dict[str, int]:
    counts = {status: 0 for status in STATUS_ORDER}
    for row in rows:
        counts[row.status] += 1
    return counts


def summarize(rows: Sequence[UnitRow]) -> dict:
    """Every figure of the KPI tiles and of the "Respuesta por clasificación" chart (all of them unit level)."""
    informed = [row for row in rows if row.informed]
    status = _status_counts(rows)
    items = [item for row in rows for item in row.items]
    answered_items = sum(1 for item in items if item.answer)
    informed_status = _status_counts(informed)
    by_class = {}
    for classification in unit_status.UNIT_STATUSES:
        group = [row for row in rows if row.classification == classification]
        by_class[classification] = {
            "units": len(group),
            "informed": sum(1 for row in group if row.informed),
            "status": _status_counts(group),
        }
    return {
        "units": len(rows),
        "anormal": by_class[ANORMAL]["units"],
        "alerta": by_class[ALERTA]["units"],
        "normal": by_class[unit_status.NORMAL]["units"],
        "no_status": by_class[unit_status.NO_STATUS]["units"],
        "informed": len(informed),
        "emailed": sum(1 for row in rows if row.emailed),
        "status": status,
        "items": len(items),
        "items_answered": answered_items,
        "progress_pct": round(100 * answered_items / len(items)) if items else 0,
        "con_accion_pct_of_informed": round(100 * informed_status[STATUS_CON_ACCION] / len(informed)) if informed else 0,
        "con_accion_pct_of_units": round(100 * status[STATUS_CON_ACCION] / len(rows)) if rows else 0,
        "sin_respuesta_informed": informed_status[STATUS_SIN_RESPUESTA],
        "sin_respuesta_not_informed": status[STATUS_SIN_RESPUESTA] - informed_status[STATUS_SIN_RESPUESTA],
        "by_classification": by_class,
        "pending_units": pending_units(rows),
    }


def quality_counts(rows: Sequence[UnitRow]) -> dict:
    """Perceived quality (spec §4.10.5): the latest response of each item that carries quality answers."""
    real = {"si": 0, "parcial": 0, "no": 0}
    clarity = {"claro": 0, "confuso": 0, "incompleto": 0}
    evaluated = 0
    for row in rows:
        for item in row.items:
            latest = item.latest_response
            if not latest:
                continue
            q_real, q_clarity = latest.get("quality_real_condition"), latest.get("quality_clarity")
            if q_real in real:
                real[q_real] += 1
            if q_clarity in clarity:
                clarity[q_clarity] += 1
            if q_real in real or q_clarity in clarity:
                evaluated += 1
    return {"real": real, "clarity": clarity, "evaluated": evaluated}


def deltas(current: dict, previous: Optional[dict]) -> Dict[str, int]:
    """``KPI(as of A) - KPI(as of B)`` for Con acción / En evaluación / No; empty without a comparison."""
    if previous is None:
        return {}
    return {
        status: current["status"][status] - previous["status"][status]
        for status in (STATUS_CON_ACCION, STATUS_EN_EVALUACION, STATUS_NO)
        if current["status"][status] != previous["status"][status]
    }


# --------------------------------------------------------------------------- review dates and history


def response_events(items: Iterable[Item]) -> List[dict]:
    return sorted((r for item in items for r in item.responses), key=lambda r: (str(r.get("occurred_at")), str(r.get("event_id"))))


def review_dates(items: Dict[str, Item], unit_visible: Callable[[str], bool] = lambda unit: True) -> List[date]:
    """The days (Santiago) on which at least one response was saved, newest first (spec §9.4)."""
    days = set()
    for item in items.values():
        if not unit_visible(item.unit):
            continue
        for response in item.responses:
            day = local_date(response.get("occurred_at"))
            if day:
                days.add(day)
    return sorted(days, reverse=True)


def unit_review_dates(row: UnitRow) -> List[date]:
    days = {local_date(r.get("occurred_at")) for item in row.items for r in item.responses}
    return sorted((d for d in days if d), reverse=True)


def unit_history(row: UnitRow) -> List[Tuple[Item, dict]]:
    """Every response of the unit's items, newest first, each with the item it answered."""
    pairs = [(item, response) for item in row.items for response in item.responses]
    pairs.sort(key=lambda pair: (str(pair[1].get("occurred_at")), str(pair[1].get("event_id"))), reverse=True)
    unique = {str(response.get("event_id")): (item, response) for item, response in reversed(pairs)}   # one event may answer several
    return list(reversed(list(unique.values())))


# --------------------------------------------------------------------------- text of one unit (table and Excel)


def item_summary(item: Item) -> str:
    """What an item says now ("Esta semana" of the Excel): the summary its source gave it, else one line built from the
    evidence ("Motor: 3 alertas" / "Motor: Blowby Risk · ranking 35") for items written before summaries existed."""
    if item.summary:
        return item.summary
    if item.source == SOURCE_ALERTS:
        n = len(item.evidence)
        return f"{item.system_label}: {n} alerta{'s' if n != 1 else ''}"
    if item.source == SOURCE_PREDICTIVE and item.evidence:
        ref = max(item.evidence, key=lambda r: str(r.get("fecha")))
        ranking = ref.get("ranking")
        tail = f" · ranking {ranking:g}" if isinstance(ranking, (int, float)) else ""
        return f"{item.system_label}: {item.title or 'modelo predictivo'}{tail}"
    return f"{item.system_label}: {item.title or 'hallazgo del histórico de flota'}"


def one_system(row: UnitRow) -> bool:
    return len({item.system_label for item in row.items}) <= 1


def unit_texts(row: UnitRow) -> Dict[str, str]:
    """The text cells of a unit: with one system its text as it is, with several ``"<System>: <text>"`` lines (spec §4.10.6).
    The same text on several detections of a system is written once."""
    single = one_system(row)

    def joined(field_name: str) -> str:
        parts = []
        for item in row.items:
            latest = item.latest_response
            text = str((latest or {}).get(field_name) or "").strip()
            if text:
                parts.append(text if single else f"{item.system_label}: {text}")
        return "\n".join(dict.fromkeys(parts))

    latest = row.latest_response or {}
    return {
        "action": joined("action_taken"),
        "feedback": joined("result_feedback"),
        "improvement": joined("improvement"),
        "followup": str(latest.get("followup_status") or ""),
        "responsible": str(latest.get("responsible") or ""),
        "this_week": "\n".join(dict.fromkeys(item_summary(item) for item in row.items)),
    }


# --------------------------------------------------------------------------- the whole review, cached


@dataclass
class Review:
    """Everything a screen needs for one client, one viewer and one cut-off: built once, shared by every callback."""

    client: str
    cutoff: Optional[datetime]
    items: Dict[str, Item]
    rows: List[UnitRow]
    summary: dict
    index: DeliveryIndex
    ctx: Context
    statuses: Optional[unit_status.UnitStatuses] = None

    def row(self, unit: str) -> Optional[UnitRow]:
        return next((r for r in self.rows if r.unit == unit), None)

    def item(self, item_id: str) -> Optional[Item]:
        return self.items.get(item_id)


_REVIEWS: Dict[tuple, Review] = {}


def get_review(client: str, cutoff: Optional[datetime] = None, ctx: Optional[Context] = None,
               statuses: Optional[unit_status.UnitStatuses] = None) -> Review:
    """The review of a client as the CURRENT viewer sees it (their unit filter), cached on what can change it:
    the events, the delivery log, the viewer's scope, the cut-off and the unit statuses (read now: they change with the
    Histórico de flota delivery, not with an event). Pass ``ctx`` to bypass the cache (tests)."""
    from src.data import unit_filter

    client = str(client).strip().lower()
    events, items_now = load_state(client)
    deliveries = store.load_deliveries(client)
    statuses = statuses if statuses is not None else unit_status.load_unit_statuses(client)
    key = (client, store.signature(events), store.signature(deliveries, "delivery_id"),
           unit_filter.scope_token(client), store.iso(cutoff) if cutoff else "", statuses.signature)
    if ctx is None:
        cached = _REVIEWS.get(key)
        if cached is not None:
            return cached
    ctx = ctx or default_context(client, deliveries)
    items = split_detections(items_as_of(client, cutoff))
    rows = build_units(items, ctx, cutoff, statuses)
    review = Review(client, cutoff, items, rows, summarize(rows), delivery_index(ctx.deliveries, cutoff), ctx, statuses)
    if ctx is not None and key not in _REVIEWS:
        if len(_REVIEWS) > 48:
            _REVIEWS.clear()
        if getattr(ctx, "deliveries", None) is deliveries:
            _REVIEWS[key] = review
    return review


def known_units(client: str) -> List[str]:
    """Every unit of the client the viewer may see (for the "Sin alertas" block): the fleet status file, else the alert index."""
    names: List[str] = []
    try:
        from src.data import fleet_status

        names = [normalize_unit_id(u) for u in fleet_status.load_fleet_status(client)["unit_id"].dropna().astype(str)]
    except Exception:  # noqa: BLE001 - the file may not exist yet; the alert index is the fallback
        try:
            from src.data import loaders

            names = [normalize_unit_id(u) for u in loaders.load_alert_units(client)]
        except Exception:  # noqa: BLE001
            names = []
    return sorted(dict.fromkeys(names), key=natural_key)

"""Data pipeline of "Seguimiento de alertas", the pure core: from what the sources said at an instant ``T`` to the events
that bring the stored items in line with it.

Spec: ``documentation/Seguimiento de alertas - spec/.../spec_seguimiento_alertas_data_pipeline.md`` (§2.2 - §2.4).

One function serves the historical run and the hourly refresh::

    run_as_of(client, T, data, items, ...) -> StepResult(events, per-source outcome)

* Nothing here reads a clock, a file or S3. The caller (``alert_followup_runner``) reads each source ONCE, puts it in the
  holders below and hands the instant to replay; the adapters slice what they hold by ``T``. A backfill is that call
  once per local day, oldest first, with the state rebuilt in between; the hourly job is that call once with ``T`` = now.
  So after a backfill an immediate incremental run emits nothing.
* A source that could not be read says ``failed`` and creates no event of its own, in particular no ``item_resolved``
  (an outage must never look like "everything cleared"). ``not_available`` (no data to look at, e.g. a predictive
  component that is not migrated) is not an error but resolves nothing either.
* The resolve guard holds back a mass resolution (>= 50 % of a source's open items and at least 5) unless forced.
* Event ids are deterministic (``event_id_for``): the same logical event of the same step always has the same id.

The pipeline writes system events only (``item_detected``, ``item_evidence_added``, ``item_reclassified``,
``item_resolved``, ``item_reopened``); it never writes a response, never edits or deletes an event.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import pandas as pd

from config.estado_rules import ALERTS_WINDOW_DAYS
from src.data import alert_followup_model as model
from src.data import alert_followup_store as store
from src.data.alert_followup_config import ALERTA, ANORMAL, SOURCE_ALERTS, SOURCE_FLEET_HISTORY, SOURCE_PREDICTIVE
from src.data.alert_followup_model import (
    EVENT_DETECTED, EVENT_EVIDENCE, EVENT_RECLASSIFIED, EVENT_REOPENED, EVENT_RESOLVED, Item, evidence_key, item_id_for,
)
from src.data.unit_ids import normalize_unit_id

# Source statuses of one step (the result file of the run repeats them).
OK = "ok"
FAILED = "failed"
GUARDED = "guarded"
NOT_AVAILABLE = "not_available"

SYSTEM_EVENT_TYPES = (EVENT_DETECTED, EVENT_EVIDENCE, EVENT_RECLASSIFIED, EVENT_RESOLVED, EVENT_REOPENED)

FLEET_SYSTEM = "Histórico de flota"
SUMMARY_MAX_CHARS = 280
EVIDENCE_DETAIL_CHARS = 240         # the alert message kept with each evidence row (screen 3's "Detalle" column)
GUARD_RATIO = 0.5
GUARD_MIN_ITEMS = 5


# --------------------------------------------------------------------------- what an adapter returns


@dataclass
class Candidate:
    """One thing a source flags at ``T``: it becomes (or updates) the item of ``(unit, source, system)``."""

    unit: str
    system: str
    classification: str          # "anormal" | "alerta"
    title: str
    summary: str
    evidence: List[dict]         # each ref carries ``ts`` (ISO, UTC)
    evidence_at: str


@dataclass
class SourceResult:
    """What one source said at one instant."""

    status: str = OK
    candidates: List[Candidate] = field(default_factory=list)
    error: str = ""
    data_as_of: Optional[str] = None             # ISO UTC of the newest data the answer is based on
    # Systems that could not be read inside an otherwise good source (one predictive component): never resolved.
    protected_systems: Set[str] = field(default_factory=set)


@dataclass
class SourceOutcome:
    """What the step reports of a source (it goes to the result file)."""

    status: str = OK
    candidates: int = 0
    data_as_of: Optional[str] = None
    error: str = ""
    held_back: int = 0           # resolutions the guard did not write


@dataclass
class StepResult:
    as_of: datetime
    step_key: str
    events: List[dict] = field(default_factory=list)
    sources: Dict[str, SourceOutcome] = field(default_factory=dict)


# --------------------------------------------------------------------------- small helpers


def iso(moment: datetime) -> str:
    return store.iso(moment)


def to_iso(value: Any) -> Optional[str]:
    """A source timestamp (UTC, naive or aware) as the ISO text the events carry; ``None`` when it is not a date."""
    stamp = pd.Timestamp(value) if value is not None else pd.NaT
    if pd.isna(stamp):
        return None
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return store.iso(stamp.to_pydatetime())


def text_of(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, (list, tuple, dict)) and pd.isna(value):
        return ""
    return str(value).strip()


def number_of(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or pd.isna(value):
        return None
    return float(value)


def naive_utc(moment: datetime) -> pd.Timestamp:
    """``T`` in the clock the alert ``Timestamp`` column uses (UTC, no zone)."""
    return pd.Timestamp(moment.astimezone(timezone.utc).replace(tzinfo=None))


def nice(value: Any) -> str:
    """``thermal_imbalance_risk`` -> ``Thermal Imbalance Risk``."""
    return text_of(value).replace("_", " ").title()


def cut(text: str, limit: int = SUMMARY_MAX_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def local_dm(moment_iso: str) -> str:
    day = model.local_date(moment_iso)
    return day.strftime("%d/%m") if day else ""


# --------------------------------------------------------------------------- the source data (read once, sliced by T)


@dataclass
class AlertsData:
    """Alerts of the client, normalized once. ``frame`` columns: unit, ukey, system, alert_id, ts (naive UTC datetime),
    trigger, variable, subsistema, componente, mensaje. ``error`` set means the source could not be read."""

    frame: pd.DataFrame = field(default_factory=pd.DataFrame)
    error: str = ""
    newest: Optional[pd.Timestamp] = None     # the newest alert of the WHOLE history (how fresh the feed is), naive UTC


@dataclass
class FleetRun:
    """One weekly EMIN delivery: when it was published, its Beta report (``None`` when it could not be opened) and why not."""

    published_at: datetime
    week: str
    report: Optional[dict] = None
    error: str = ""


@dataclass
class FleetHistoryData:
    runs: List[FleetRun] = field(default_factory=list)      # oldest published first
    error: str = ""


@dataclass
class Snapshot:
    """A weekly ``unit_status_summary`` of one predictive component. ``cutoff`` is the end (Santiago) of its newest ``Fecha``."""

    week: str
    cutoff: datetime
    frame: pd.DataFrame


@dataclass
class PredictiveData:
    snapshots: Dict[str, List[Snapshot]] = field(default_factory=dict)   # component -> oldest first
    errors: Dict[str, str] = field(default_factory=dict)                 # component -> why it could not be read
    components: Tuple[str, ...] = ()


SourceData = Any   # AlertsData | FleetHistoryData | PredictiveData


# --------------------------------------------------------------------------- adapter: alerts


def alerts_status_at(alerts: pd.DataFrame, as_of: datetime) -> Dict[str, str]:
    """``{unit_key: "anormal" | "alerta"}``: the unit's alerts status at ``as_of``, by the General tab's own function.

    ``fleet_status.calculate_alert_criticality_score`` is the one formula (score = alerts x (1 + 0.5 x components with
    alerts), up to ``ALERTS_ALERTA_MAX_SCORE`` is Alerta, above it Crítico = Anormal); it is given the instant to end
    the window at instead of the wall clock, so a past day is judged exactly as the General tab would have on it."""
    from src.data.fleet_status import calculate_alert_criticality_score

    if alerts.empty:
        return {}
    now = naive_utc(as_of)
    window = alerts[(alerts["ts"] >= now - pd.Timedelta(days=ALERTS_WINDOW_DAYS)) & (alerts["ts"] <= now)]
    if window.empty:
        return {}
    scoring = pd.DataFrame({"UnitId": window["ukey"].values, "componente": window["componente"].values, "Timestamp": window["ts"].values})
    scores = calculate_alert_criticality_score(scoring, ALERTS_WINDOW_DAYS, now=now.to_pydatetime())
    if scores.empty:
        return {}
    return {str(unit): (ANORMAL if status == "Crítico" else ALERTA) for unit, status in zip(scores["equipo"], scores["status"])}


def alerts_at(data: AlertsData, as_of: datetime) -> SourceResult:
    """One candidate per (unit, sistema) with at least one alert in ``[T - 30 days, T]`` (spec §2.3.1)."""
    if data.error:
        return SourceResult(FAILED, error=data.error)
    frame = data.frame
    now = naive_utc(as_of)
    window = frame[(frame["ts"] >= now - pd.Timedelta(days=ALERTS_WINDOW_DAYS)) & (frame["ts"] <= now)] if not frame.empty else frame
    newest = to_iso(window["ts"].max()) if not window.empty else None
    if window.empty:
        return SourceResult(OK, [], data_as_of=newest)
    status = alerts_status_at(frame, as_of)
    candidates: List[Candidate] = []
    # One group per unit IDENTITY (``T_09`` and ``T_9`` are one unit) and per sistema ignoring case, as ``item_id_for`` does.
    window = window.assign(skey=window["system"].str.casefold())
    for (_ukey, _skey), group in window.groupby(["ukey", "skey"], sort=True):
        group = group.sort_values("ts")
        system = group["system"].iloc[-1]
        unit = group["unit"].iloc[-1]
        refs, seen = [], set()
        for row in group.itertuples(index=False):
            if row.alert_id in seen:
                continue
            seen.add(row.alert_id)
            refs.append({"alert_id": row.alert_id, "ts": to_iso(row.ts), "trigger": row.trigger, "variable": row.variable,
                         "sistema": row.system, "subsistema": row.subsistema, "componente": text_of(row.componente),
                         "detail": cut(text_of(row.mensaje), EVIDENCE_DETAIL_CHARS)})
        last = group.iloc[-1]
        evidence_at = refs[-1]["ts"]
        count = len(refs)
        summary = f"{count} {'alerta' if count == 1 else 'alertas'} en {system} (últimos {ALERTS_WINDOW_DAYS} días); última {local_dm(evidence_at)}"
        if last["mensaje"]:
            summary += "\n" + cut(last["mensaje"])
        candidates.append(Candidate(unit, system, status.get(group["ukey"].iloc[0], ALERTA), system, summary, refs, evidence_at))
    return SourceResult(OK, candidates, data_as_of=newest)


# --------------------------------------------------------------------------- adapter: fleet history (EMIN)


def _fleet_level(level: str) -> Optional[str]:
    return {"critical": ANORMAL, "alert": ALERTA}.get(text_of(level).lower())


def _headline(report: dict, unit: str) -> str:
    """The unit's first ``headline`` entry of the Beta report, as the text of the record it names."""
    units = report.get("units") or {}
    entry = units.get(unit)
    if entry is None:
        entry = next((value for key, value in units.items() if normalize_unit_id(key) == normalize_unit_id(unit)), None)
    entry = entry or {}
    headline = entry.get("headline") or []
    if not headline:
        return ""
    first = headline[0]
    if isinstance(first, dict):
        return text_of(first.get("description") or first.get("text") or first.get("title"))
    for record in entry.get("records") or []:
        if record.get("id") == first:
            return text_of(record.get("description")) or text_of(record.get("component"))
    return ""


def fleet_history_at(data: FleetHistoryData, as_of: datetime) -> SourceResult:
    """One candidate per unit whose condition-model level is critical (Anormal) or alert (Alerta), from the newest weekly
    delivery published at or before ``T``. ``monitor`` and ``clear`` create no item (spec §2.3.2)."""
    if data.error:
        return SourceResult(FAILED, error=data.error)
    published = [run for run in data.runs if run.published_at <= as_of]
    if not published:
        return SourceResult(NOT_AVAILABLE, error="no EMIN delivery was published yet")
    run = published[-1]
    if run.report is None:
        return SourceResult(FAILED, error=run.error or f"the EMIN delivery {run.week} could not be opened")
    report = run.report
    model_block = report.get("condition_model")
    if not isinstance(model_block, dict) or not isinstance(model_block.get("rows"), list):
        return SourceResult(FAILED, error=f"the EMIN delivery {run.week} has no condition model")
    cutoff = report.get("cutoff") or {}
    week = text_of(cutoff.get("week")) or run.week
    cutoff_day = text_of(cutoff.get("cutoff"))
    day = model.local_date(f"{cutoff_day}T12:00:00+00:00") if cutoff_day else None
    evidence_at = iso(model.end_of_local_day(day)) if day else iso(run.published_at)
    findings = {normalize_unit_id(row.get("unit", "")): (row.get("scoring_review") or {}).get("finding_id")
                for row in report.get("rows") or [] if row.get("unit")}
    candidates: List[Candidate] = []
    for row in model_block["rows"]:
        unit = normalize_unit_id(row.get("unit", ""))
        current = row.get("current") or {}
        classification = _fleet_level(current.get("level"))
        if not unit or classification is None:
            continue
        level_word = "Crítico" if classification == ANORMAL else "Alerta"
        headline = _headline(report, row.get("unit", ""))
        summary = f"{headline}. Nivel {level_word}" if headline else f"Nivel {level_word}"
        ref = {"week": week, "finding_id": findings.get(unit), "level": text_of(current.get("level")).lower(),
               "points": number_of(current.get("points")), "cutoff": cutoff_day, "ts": evidence_at, "text": headline or FLEET_SYSTEM}
        candidates.append(Candidate(unit, FLEET_SYSTEM, classification, f"{FLEET_SYSTEM} · semana {week}", summary, [ref], evidence_at))
    return SourceResult(OK, candidates, data_as_of=evidence_at)


# --------------------------------------------------------------------------- adapter: predictive (Capstone, CDA)


def predictive_at(data: PredictiveData, as_of: datetime) -> SourceResult:
    """Per enabled component, one candidate per unit whose ``estado`` is anormal or alerta in the newest weekly snapshot
    whose cutoff is at or before ``T`` (spec §2.3.3). A component with nothing to read is ``not_available`` and is
    never resolved; the source is ``not_available`` when no component has data."""
    candidates: List[Candidate] = []
    protected: Set[str] = set()
    newest: Optional[str] = None
    read = 0
    failed: List[str] = []
    for component in data.components:
        if component in data.errors:
            protected.add(component)
            failed.append(f"{component}: {data.errors[component]}")
            continue
        chosen = [snap for snap in data.snapshots.get(component, []) if snap.cutoff <= as_of]
        if not chosen:
            protected.add(component)
            continue
        snapshot = chosen[-1]
        frame = snapshot.frame
        if frame is None or frame.empty or "estado" not in frame.columns or "Unit" not in frame.columns:
            protected.add(component)
            continue
        read += 1
        for row in frame.to_dict("records"):
            estado = text_of(row.get("estado")).lower()
            if estado not in (ANORMAL, ALERTA):
                continue
            unit = normalize_unit_id(text_of(row.get("Unit")))
            stamp = to_iso(row.get("Fecha"))
            if not unit or stamp is None:
                continue
            reading_day = model.local_date(stamp.replace("T00:00:00", "T12:00:00")) or model.local_date(stamp)
            evidence_at = iso(model.end_of_local_day(reading_day)) if reading_day else stamp
            ranking, delta = number_of(row.get("ranking")), number_of(row.get("delta_ranking"))
            ref = {"component": component, "fecha": stamp[:10], "estado": estado, "estado_previo": text_of(row.get("estado_previo")).lower() or None,
                   "ranking": ranking, "delta_ranking": delta, "peor_modo": text_of(row.get("peor_modo")),
                   "snapshot_week": snapshot.week, "ts": evidence_at}
            mode = nice(row.get("peor_modo"))
            summary = f"{mode} en {'Anormal' if estado == ANORMAL else 'Alerta'}"
            if ranking is not None:
                summary += f". Ranking {ranking:.0f}" + (f" ({delta:+.1f} vs semana anterior)" if delta is not None else "")
            candidates.append(Candidate(unit, component, estado, mode or component, summary, [ref], evidence_at))
            newest = max(newest or "", evidence_at)
    if failed and not read:
        return SourceResult(FAILED, error="; ".join(failed), protected_systems=protected)
    if not read:
        return SourceResult(NOT_AVAILABLE, error="no predictive component has a snapshot to read", protected_systems=protected)
    return SourceResult(OK, candidates, data_as_of=newest, protected_systems=protected, error="; ".join(failed))


ADAPTERS: Dict[str, Callable[[Any, datetime], SourceResult]] = {
    SOURCE_ALERTS: alerts_at,
    SOURCE_FLEET_HISTORY: fleet_history_at,
    SOURCE_PREDICTIVE: predictive_at,
}


# --------------------------------------------------------------------------- events


def event_id_for(client: str, item_id: str, event_type: str, step_key: str, evidence_keys: Iterable[str]) -> str:
    """Deterministic id: the same logical event of the same step is always the same id (and the same object in S3), so a
    run that is repeated after a crash can only overwrite, never duplicate (spec §2.4.3)."""
    raw = "|".join((str(client).lower(), item_id, event_type, step_key, ",".join(sorted(evidence_keys))))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def reconcile(client: str, source: str, result: SourceResult, items: Dict[str, Item], as_of: datetime, step_key: str) -> List[dict]:
    """The events that bring the stored items of ``source`` in line with what the source says at ``T`` (spec §2.4.1)."""
    events: List[dict] = []

    def make(event_type: str, item_id: str, refs_for_id: Sequence[dict], **fields: Any) -> dict:
        keys = [evidence_key(source, ref) for ref in refs_for_id]
        return store.new_event(client, event_type, item_id, event_id=event_id_for(client, item_id, event_type, step_key, keys),
                               occurred_at=as_of, **fields)

    seen: Set[str] = set()
    for cand in result.candidates:
        item_id = item_id_for(client, cand.unit, source, cand.system)
        if item_id in seen:
            continue
        seen.add(item_id)
        item = items.get(item_id)
        if item is None:
            events.append(make(EVENT_DETECTED, item_id, cand.evidence, unit=cand.unit, source=source, system=cand.system,
                               classification=cand.classification, title=cand.title, summary=cand.summary,
                               evidence=cand.evidence, evidence_at=cand.evidence_at))
            continue
        known = {evidence_key(source, ref) for ref in item.evidence}
        new = [ref for ref in cand.evidence if evidence_key(source, ref) not in known]
        if not item.is_open:
            events.append(make(EVENT_REOPENED, item_id, new, classification=cand.classification, summary=cand.summary,
                               evidence=new, evidence_at=cand.evidence_at))
        elif new:
            events.append(make(EVENT_EVIDENCE, item_id, new, classification=cand.classification, summary=cand.summary,
                               evidence=new, evidence_at=cand.evidence_at))
        elif cand.classification != item.classification:
            events.append(make(EVENT_RECLASSIFIED, item_id, [], **{"from": item.classification, "to": cand.classification},
                               summary=cand.summary))
    # "Source read OK" only: a failed or empty-because-missing read says nothing about what is gone.
    if result.status == OK:
        reason = "source_cleared" if source == SOURCE_ALERTS else "source_normal"
        protected = {system.casefold() for system in result.protected_systems}
        for item_id, item in items.items():
            if item.source == source and item.is_open and item_id not in seen and item.system.casefold() not in protected:
                events.append(make(EVENT_RESOLVED, item_id, [], reason=reason))
    return events


def guard_resolutions(events: List[dict], open_items: int, *, force: bool) -> Tuple[List[dict], int]:
    """The resolve guard (spec §2.4.5): a step that would resolve at least half of a source's open items, and at least
    five, is probably an outage that looks like "everything cleared". Returns ``(events without the resolutions, held back)``."""
    resolutions = [event for event in events if event["event_type"] == EVENT_RESOLVED]
    if force or len(resolutions) < GUARD_MIN_ITEMS or len(resolutions) < GUARD_RATIO * max(open_items, 1):
        return events, 0
    return [event for event in events if event["event_type"] != EVENT_RESOLVED], len(resolutions)


def run_as_of(client: str, as_of: datetime, data: Dict[str, SourceData], items: Dict[str, Item], *, step_key: str,
              sources: Sequence[str], force_resolve: bool = False) -> StepResult:
    """The events of ONE step: every configured source of the client, replayed at ``as_of`` against ``items`` (the state
    as of ``as_of``). Pure: no clock, no I/O, no exception from a source (it becomes ``failed``)."""
    step = StepResult(as_of, step_key)
    for source in sources:
        adapter = ADAPTERS[source]
        try:
            result = adapter(data[source], as_of) if source in data else SourceResult(FAILED, error="the source was not read")
        except Exception as exc:  # noqa: BLE001 - one source must not stop the others
            result = SourceResult(FAILED, error=f"{type(exc).__name__}: {exc}"[:300])
        events = reconcile(client, source, result, items, as_of, step_key)
        open_items = sum(1 for item in items.values() if item.source == source and item.is_open)
        events, held_back = guard_resolutions(events, open_items, force=force_resolve)
        status = GUARDED if held_back else result.status
        step.sources[source] = SourceOutcome(status, len(result.candidates), result.data_as_of, result.error, held_back)
        step.events.extend(events)
    return step


def apply_events(state_events: List[dict], new_events: Sequence[dict]) -> List[dict]:
    """The event log with ``new_events`` in it, in the order ``fold`` replays them (by time, then id)."""
    known = {event.get("event_id") for event in state_events}
    merged = state_events + [event for event in new_events if event.get("event_id") not in known]
    merged.sort(key=lambda event: (str(event.get("occurred_at", "")), str(event.get("event_id", ""))))
    return merged


def state_as_of(events: Sequence[dict], as_of: datetime) -> Dict[str, Item]:
    """The items as they were at ``as_of``: only what had happened by then counts (so a replay of an old day does not see
    what a later run wrote)."""
    return model.fold(list(events), cutoff=as_of)


def counts_by_type(events: Iterable[dict]) -> Dict[str, int]:
    out = {event_type: 0 for event_type in SYSTEM_EVENT_TYPES}
    for event in events:
        out[event["event_type"]] = out.get(event["event_type"], 0) + 1
    return out


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, indent=2)

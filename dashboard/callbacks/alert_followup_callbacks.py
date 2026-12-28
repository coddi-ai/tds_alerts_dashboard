"""Callbacks of Seguimiento de alertas (route /monitoring/alert-followup).

Who the user is, which client they may use and what role they save under are decided here from the server-side session
(``src/data/alert_followup_access.py``), never from what the browser sends. Every figure comes from the read model
(``src/data/alert_followup_model.py``) as the *viewing* user sees it (``unit_filter``), and a response is one new event
written S3-first (``src/data/alert_followup_store.py``). A "bulk" answer is several such events (one per alerta) sharing a
``batch_id`` and a timestamp; their ids are derived from the batch, so a repeated click writes nothing twice.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from dash import ALL, Input, Output, State, callback, ctx, no_update
from dash.exceptions import PreventUpdate

from dashboard.components import followup_widgets as widgets
from dashboard.layout import ERP_NAV_REFRESH_STORE_ID
from dashboard.tabs import tab_alert_followup as tab
from dashboard.tabs.tab_alert_followup import DEFAULT_FILTERS, DEFAULT_NAV, FOLLOWUP_NONE, IDS
from src.data import alert_followup_access as access
from src.data import alert_followup_model as model
from src.data import alert_followup_store as store
from src.data import alert_followup_view as view
from src.data.alert_followup_config import (
    ANSWERS,
    FOLLOWUP_STATUSES,
    MAX_TEXT_CHARS,
    QUALITY_CLARITY,
    QUALITY_REAL,
)
from src.i18n import t
from src.utils.dash_ids import from_id_text

logger = logging.getLogger(__name__)

NAV_PATTERN = {"type": widgets.NAV_TYPE, "action": ALL, "target": ALL}
QUICK_PATTERN = {"type": tab.QUICK_TYPE, "answer": ALL, "item": ALL}
UNIT_ACTIONS = ("card", "unit", "unit-prev", "unit-next")
ITEM_ACTIONS = ("item", "item-prev", "item-next", "open")
DUPLICATE_WINDOW_SECONDS = 10
APPLY_OTHERS = "apply"


# --------------------------------------------------------------------------- shared helpers


def _client(selected_client: Any, user_data: Optional[dict]) -> Optional[str]:
    """The client this request may work with and for which the page is enabled; ``None`` otherwise."""
    client = access.resolve_client(selected_client, user_data)
    return client if access.page_enabled(client) else None


def _nav(value: Optional[dict]) -> dict:
    nav = dict(DEFAULT_NAV)
    if isinstance(value, dict):
        nav.update({k: value.get(k) for k in DEFAULT_NAV if k in value})
    nav["bulk"] = bool(nav.get("bulk"))
    nav["all_ev"] = bool(nav.get("all_ev"))
    return nav


def _filters(client: str, value: Optional[dict]) -> dict:
    filters = dict(DEFAULT_FILTERS)
    if isinstance(value, dict):
        filters.update({k: value.get(k) for k in DEFAULT_FILTERS if k in value})
    if filters["cls"] not in (view.ALL, *view.STATUS_FILTERS):
        filters["cls"] = view.ALL
    if filters["source"] not in view.enabled_sources(client):
        filters["source"] = view.ALL
    if filters["kpi"] not in view.KPI_KEYS:
        filters["kpi"] = None
    if filters["scope"] not in view.SCOPES:
        filters["scope"] = view.DEFAULT_SCOPE
    filters["system"] = str(filters.get("system") or view.ALL)[:120]
    filters["q"] = str(filters.get("q") or "")[:80]
    return filters


def _review(client: str, filters: dict) -> model.Review:
    """The review of the current viewer, narrowed to the Fuente and Sistema filters (the unit status filter and the scope are
    applied by each screen). A system the viewer no longer has is ignored."""
    narrowed = view.restrict_source(model.get_review(client), filters["source"])
    system = filters["system"] if filters["system"] in view.systems_in(narrowed) else view.ALL
    return view.restrict_system(narrowed, system)


def _scope_rows(review: model.Review, filters: dict, reference: model.Reference, unit: Optional[str] = None) -> List[model.UnitRow]:
    """The units of the list in scope, in review order; the open unit stays in it even after its last pending alerta is
    answered (so the left list and Anterior / Siguiente do not jump)."""
    listed = view.filter_rows(review.rows, query=filters["q"], classification=filters["cls"], kpi=filters["kpi"],
                              scope=filters["scope"], reference=reference)
    names = {row.unit for row in listed}
    if unit and unit not in names:
        return [row for row in review.rows if row.unit in names or row.unit == unit]
    return listed


def _selected(review: model.Review, nav: dict):
    """``(row, item)`` the navigation points at, dropping what the viewer cannot see or no longer exists."""
    row = review.row(nav["unit"]) if nav.get("unit") else None
    item = None
    if row is not None and nav.get("item"):
        item = next((it for it in row.items if it.item_id == nav["item"]), None)
    return row, item


def _find_item(review: model.Review, item_id: str) -> Optional[model.Item]:
    """An item the viewer may see (never one of a hidden unit)."""
    for row in review.rows:
        for item in row.items:
            if item.item_id == item_id:
                return item
    return None


def _actor_label(user_data: Optional[dict]) -> Optional[str]:
    actor = access.resolve_actor(user_data)
    return actor.role if actor else None


# --------------------------------------------------------------------------- tabs


@callback(
    Output(IDS["tab_store"], "data"),
    Output(IDS["tab_review"], "className"),
    Output(IDS["tab_summary"], "className"),
    Output(IDS["review_panel"], "style"),
    Output(IDS["summary_panel"], "style"),
    Input(IDS["tab_review"], "n_clicks"),
    Input(IDS["tab_summary"], "n_clicks"),
    prevent_initial_call=True,
)
def _switch_tab(_review_clicks, _summary_clicks):
    active = "summary" if ctx.triggered_id == IDS["tab_summary"] else "review"
    return (
        active,
        "fu-tab" + (" fu-tab--active" if active == "review" else ""),
        "fu-tab" + (" fu-tab--active" if active == "summary" else ""),
        {"display": "block"} if active == "review" else {"display": "none"},
        {"display": "block"} if active == "summary" else {"display": "none"},
    )


@callback(
    Output(IDS["tab_badge"], "children"),
    Output(IDS["tab_badge"], "hidden"),
    Input(IDS["refresh_store"], "data"),
    Input("client-selector", "value"),
    State("user-info-store", "data"),
)
def _tab_badge(_refresh, selected_client, user_data):
    """Units with a novedad for the viewer: the same number as the sidebar badge, hidden at 0 (spec §2.B.1.4)."""
    client = _client(selected_client, user_data)
    if not client:
        return "", True
    count = model.news_units(model.get_review(client).rows, model.client_reference(client))
    return str(count), count == 0


@callback(
    Output(IDS["strip"], "children"),
    Input(IDS["refresh_store"], "data"),
    Input("client-selector", "value"),
    State("user-info-store", "data"),
)
def _freshness_strip(_refresh, selected_client, user_data):
    """"Datos al ..." and one chip per source with its last successful run; the error text only for the CODDI team."""
    client = _client(selected_client, user_data)
    if not client:
        return []
    return tab.render_strip(view.data_strip(client, show_errors=_actor_label(user_data) == "coddi"), client)


# --------------------------------------------------------------------------- Operador (session-scoped, like the ERP pages)


@callback(Output(IDS["operator_input"], "value"), Input("user-info-store", "data"), State(IDS["operator_store"], "data"))
def _restore_operator(_user_data, stored):
    """Fills the field on page load; ``user-info-store`` is only the on-load trigger, the value is the stored one."""
    return stored or ""


@callback(Output(IDS["operator_store"], "data"), Input(IDS["operator_input"], "value"), prevent_initial_call=True)
def _save_operator(value):
    return value


@callback(
    Output(IDS["form_footer"], "children"),
    Input(IDS["operator_input"], "value"),
    Input("user-info-store", "data"),
)
def _footer(operator, user_data):
    return tab.form_footer(_actor_label(user_data), operator)


# --------------------------------------------------------------------------- filters


@callback(
    Output(IDS["source"], "options"),
    Output(IDS["sum_source"], "options"),
    Output(IDS["source_field"], "style"),
    Input("client-selector", "value"),
    State("user-info-store", "data"),
)
def _source_options(selected_client, user_data):
    """The Fuente filter lists the client's sources and is hidden when there is only one (spec §2.C.3)."""
    client = _client(selected_client, user_data)
    options = [{"label": t("alert_followup.all_f"), "value": view.ALL}]
    sources = view.enabled_sources(client) if client else ()
    options += [{"label": tab.source_name(source), "value": source} for source in sources]
    return options, options, ({"display": "none"} if len(sources) <= 1 else {})


@callback(
    Output(IDS["system"], "options"),
    Output(IDS["system"], "value"),
    Input(IDS["refresh_store"], "data"),
    Input("client-selector", "value"),
    State(IDS["system"], "value"),
    State("user-info-store", "data"),
)
def _system_options(_refresh, selected_client, current, user_data):
    """The Sistema filter lists the canonical system names present in the client's alertas (spec §2.B.3)."""
    client = _client(selected_client, user_data)
    options = [{"label": t("alert_followup.all_m"), "value": view.ALL}]
    if not client:
        return options, view.ALL
    names = view.systems_in(model.get_review(client))
    options += [{"label": name, "value": name} for name in names]
    return options, (current if current in names else view.ALL)


@callback(
    Output(IDS["filters_store"], "data"),
    Input(IDS["search"], "value"),
    Input(IDS["cls"], "value"),
    Input(IDS["source"], "value"),
    Input(IDS["system"], "value"),
    State(IDS["filters_store"], "data"),
)
def _update_filters(query, state, source, system, current):
    current = current if isinstance(current, dict) else dict(DEFAULT_FILTERS)
    updated = {**DEFAULT_FILTERS, **current, "q": str(query or "").strip()[:80], "cls": state or view.ALL,
               "source": source or view.ALL, "system": system or view.ALL}
    if updated == current:
        raise PreventUpdate
    return updated


@callback(Output(IDS["search_side"], "value"), Input(IDS["search"], "value"), State(IDS["search_side"], "value"), prevent_initial_call=True)
def _mirror_search_to_side(value, other):
    if (value or "") == (other or ""):
        raise PreventUpdate
    return value or ""


@callback(Output(IDS["search"], "value"), Input(IDS["search_side"], "value"), State(IDS["search"], "value"), prevent_initial_call=True)
def _mirror_search_from_side(value, other):
    if (value or "") == (other or ""):
        raise PreventUpdate
    return value or ""


# --------------------------------------------------------------------------- navigation


@callback(
    Output(IDS["nav_store"], "data"),
    Output(IDS["filters_store"], "data", allow_duplicate=True),
    Input(NAV_PATTERN, "n_clicks"),
    State(IDS["nav_store"], "data"),
    State(IDS["filters_store"], "data"),
    prevent_initial_call=True,
)
def _navigate(_clicks, nav, filters):
    triggered = ctx.triggered_id
    # The buttons are re-created on every render: a fresh one reports n_clicks 0 and must not navigate.
    if not isinstance(triggered, dict) or not ctx.triggered or not ctx.triggered[0].get("value"):
        raise PreventUpdate
    action, target = triggered.get("action"), from_id_text(triggered.get("target", ""))
    nav = _nav(nav)
    current = dict(DEFAULT_FILTERS, **(filters if isinstance(filters, dict) else {}))
    if action in UNIT_ACTIONS:
        if target in ("", "-"):
            raise PreventUpdate
        return {**DEFAULT_NAV, "unit": target}, no_update
    if action == "close":
        return dict(DEFAULT_NAV), no_update
    if action == "overview":
        return {**nav, "item": None, "bulk": False, "all_ev": False}, no_update
    if action in ITEM_ACTIONS:
        if target in ("", "-"):
            raise PreventUpdate
        return {**nav, "item": target, "bulk": False, "all_ev": False}, no_update
    if action == "bulk":
        return {**DEFAULT_NAV, "unit": target or nav["unit"], "bulk": True}, no_update
    if action == "evidence-all":
        return {**nav, "all_ev": not nav["all_ev"]}, no_update
    if action in ("scope", "scope-tile"):
        if target not in view.SCOPES:
            raise PreventUpdate
        current["scope"] = target
        return no_update, current
    if action == "kpi":
        current["kpi"] = None if current.get("kpi") == target else target
        if current["kpi"]:
            current["scope"] = view.SCOPE_ALL       # a tile's number equals the cards it shows
        return no_update, current
    raise PreventUpdate


# --------------------------------------------------------------------------- Revisión: render


@callback(
    Output(IDS["s1_kpis"], "children"),
    Output(IDS["s1_head"], "children"),
    Output(IDS["s1_note"], "children"),
    Output(IDS["s1_cards"], "children"),
    Output(IDS["s1_empty"], "children"),
    Input(IDS["filters_store"], "data"),
    Input(IDS["refresh_store"], "data"),
    Input("client-selector", "value"),
    State("user-info-store", "data"),
)
def _render_screen1(filters, _refresh, selected_client, user_data):
    client = _client(selected_client, user_data)
    if not client:
        raise PreventUpdate
    filters = _filters(client, filters)
    review = _review(client, filters)
    reference = model.client_reference(client)
    names = view.units_without_items(review, model.known_units(client), filters["q"])
    out = tab.render_screen1(review, filters, names, reference, view.shows_informed(client))
    return out["kpis"], out["head"], out["note"], out["cards"], out["empty"]


@callback(
    Output(IDS["screen1"], "style"),
    Output(IDS["screen23"], "style"),
    Output(IDS["search_wrap"], "style"),
    Output(IDS["left_caption"], "children"),
    Output(IDS["left_list"], "children"),
    Output(IDS["left_foot"], "children"),
    Output(IDS["unit_head"], "children"),
    Output(IDS["detail_top"], "children"),
    Output(IDS["form_wrap"], "style"),
    Output(IDS["detail_bottom"], "children"),
    Input(IDS["nav_store"], "data"),
    Input(IDS["filters_store"], "data"),
    Input(IDS["refresh_store"], "data"),
    Input("client-selector", "value"),
    State("user-info-store", "data"),
)
def _render_unit_screens(nav, filters, _refresh, selected_client, user_data):
    client = _client(selected_client, user_data)
    if not client:
        raise PreventUpdate
    filters = _filters(client, filters)
    nav = _nav(nav)
    review = _review(client, filters)
    row, item = _selected(review, nav)
    hidden = {"display": "none"}
    if row is None:
        # Screen 1: the unit screens keep whatever they showed, they are hidden.
        return {"display": "block"}, hidden, no_update, no_update, no_update, no_update, no_update, no_update, hidden, no_update
    reference = model.client_reference(client)
    listed = _scope_rows(review, filters, reference, row.unit)
    nb = view.neighbours(listed, row.unit)
    head = tab.render_unit_head(row, nb, reference, client, view.shows_informed(client))
    if item is None and not nav["bulk"]:
        left = tab.render_left_units(listed, row.unit, reference, filters["scope"])
        top, form_style, bottom, search_style = [tab.render_unit_body(row, reference)], hidden, None, {"display": "block"}
    else:
        left = tab.render_left_items(row, item.item_id if item else None, reference)
        if item is None:
            top, bottom = [tab.render_bulk_head(row, reference)], None
        else:
            top, bottom = [tab.render_item_detail(review, row, item, reference, nav["all_ev"])], tab.render_item_history(item)
        form_style, search_style = {"display": "block"}, hidden
    return ({"display": "none"}, {"display": "grid"}, search_style, left["caption"], left["list"], left["foot"], head, top, form_style, bottom)


# --------------------------------------------------------------------------- the response form


def _form_values(item: Optional[model.Item]) -> tuple:
    latest = item.latest_response if item else None
    if not latest:
        return None, "", "", "", FOLLOWUP_NONE, None, None, ""
    followup = latest.get("followup_status") or FOLLOWUP_NONE
    return (latest.get("answer"), latest.get("action_taken") or "", latest.get("result_feedback") or "",
            latest.get("responsible") or "", followup if followup in (*FOLLOWUP_STATUSES, FOLLOWUP_NONE) else FOLLOWUP_NONE,
            latest.get("quality_real_condition"), latest.get("quality_clarity"), latest.get("improvement") or "")


@callback(
    Output(IDS["answer"], "value"),
    Output(IDS["action"], "value"),
    Output(IDS["result"], "value"),
    Output(IDS["responsible"], "value"),
    Output(IDS["followup"], "value"),
    Output(IDS["real"], "value"),
    Output(IDS["clarity"], "value"),
    Output(IDS["improve"], "value"),
    Output(IDS["event_store"], "data"),
    Output(IDS["form_version"], "children"),
    Output(IDS["form_error"], "children"),
    Output(IDS["apply_others"], "options"),
    Output(IDS["apply_others"], "value"),
    Output(IDS["apply_wrap"], "style"),
    Output(IDS["save"], "children"),
    Output(IDS["save_next"], "style"),
    Input(IDS["nav_store"], "data"),
    Input(IDS["cancel"], "n_clicks"),
    Input(IDS["refresh_store"], "data"),
    State(IDS["filters_store"], "data"),
    State("client-selector", "value"),
    State("user-info-store", "data"),
    State(IDS["event_store"], "data"),
    State(IDS["form_version"], "children"),
    prevent_initial_call=True,
)
def _prefill_form(nav, _cancel, _refresh, filters, selected_client, user_data, event_state, version):
    """Fills the form from the item's latest response (the saved state) and issues the event id of the next save. In "answer
    all" mode the form is empty and the event names every pending alerta of the unit."""
    client = _client(selected_client, user_data)
    if not client:
        raise PreventUpdate
    nav = _nav(nav)
    filters = _filters(client, filters)
    review = _review(client, filters)
    reference = model.client_reference(client)
    row, item = _selected(review, nav)
    bulk_row = row if (nav["bulk"] and item is None and row is not None and view.pending_items(row, reference)) else None
    same_item = bool(event_state) and bool(item) and event_state.get("item_id") == item.item_id
    same_bulk = bool(event_state) and bool(bulk_row) and bool(event_state.get("batch")) and event_state.get("unit") == bulk_row.unit
    if ctx.triggered_id == IDS["nav_store"] and (same_item or same_bulk or (item is None and bulk_row is None and not event_state)):
        raise PreventUpdate   # a change that keeps the item (more evidence shown): the form is left as it is
    next_version = str(int(version or 0) + 1) if str(version or "0").isdigit() else "1"
    hide_apply, show_apply = {"display": "none"}, {"display": "block"}
    save_label = t("alert_followup.save")
    if bulk_row is not None:
        pending = view.pending_items(bulk_row, reference)
        event = {"event_id": str(uuid.uuid4()), "batch": True, "unit": bulk_row.unit, "item_ids": [it.item_id for it in pending], "client": client}
        return (*_form_values(None), event, next_version, "", [], [], hide_apply,
                t("alert_followup.save_bulk", count=len(pending)), {"display": "none"})
    if item is None:
        return (*_form_values(None), None, next_version, "", [], [], hide_apply, save_label, {})
    others = [it.item_id for it in view.pending_items(row, reference) if it.item_id != item.item_id]
    event = {"event_id": str(uuid.uuid4()), "item_id": item.item_id, "client": client, "others": others,
             "seen": view.last_detection(item) or None}
    label = t("alert_followup.apply_others_one" if len(others) == 1 else "alert_followup.apply_others_many", count=len(others), unit=row.unit)
    options = [{"label": label, "value": APPLY_OTHERS}] if others else []
    return (*_form_values(item), event, next_version, "", options, [], show_apply if others else hide_apply, save_label, {})


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _form_fields(answer, action, result, responsible, followup, real, clarity, improve) -> tuple:
    """``(fields, error)`` - the validated response fields, or the translated reason they are not acceptable."""
    if answer not in ANSWERS:
        return None, t("alert_followup.error.answer_required")
    texts = {"action_taken": _clean_text(action), "result_feedback": _clean_text(result), "improvement": _clean_text(improve)}
    responsible_text = _clean_text(responsible)
    if any(len(text) > MAX_TEXT_CHARS for text in texts.values()) or len(responsible_text) > 200:
        return None, t("alert_followup.error.too_long", count=MAX_TEXT_CHARS)
    status = "" if followup in (None, FOLLOWUP_NONE, "") else followup
    if status not in FOLLOWUP_STATUSES:
        return None, t("alert_followup.error.invalid")
    if real not in (None, *QUALITY_REAL) or clarity not in (None, *QUALITY_CLARITY):
        return None, t("alert_followup.error.invalid")
    return {"answer": answer, **texts, "responsible": responsible_text, "followup_status": status,
            "quality_real_condition": real or None, "quality_clarity": clarity or None}, ""


def _is_recent_duplicate(item: model.Item, fields: dict, user: str) -> bool:
    """The same content from the same user seconds ago (a double click that slipped past the disabled button)."""
    latest = item.latest_response
    if not latest or latest.get("actor_user_id") != user:
        return False
    saved = model.moment(latest.get("occurred_at"))
    if saved is None or (store.utc_now() - saved).total_seconds() > DUPLICATE_WINDOW_SECONDS:
        return False
    return all(latest.get(key) == value for key, value in fields.items())


def _toast(message: str, kind: str = "success") -> tuple:
    """``(is_open, children, className, duration)`` of the page toast; errors stay on screen longer."""
    return True, message, f"fu-toast fu-toast--{kind}", 4000 if kind == "success" else 9000


def _response_event(client: str, items: List[model.Item], fields: dict, actor: Any, operator: Any, *, event_id: Optional[str] = None,
                    seen: Optional[str] = None, occurred_at: Optional[datetime] = None, batch_id: Optional[str] = None) -> dict:
    """One response to one or several detections of the SAME stored item (unit, source, system): ``detection_ids`` names them."""
    first = items[0]
    extra: dict = {"batch_id": batch_id} if batch_id else {}
    detection_ids = [item.detection_id for item in items if item.detection_id]
    if detection_ids:
        extra["detection_ids"] = detection_ids
    return store.new_event(
        client, model.EVENT_RESPONSE, first.parent_id or first.item_id, event_id=event_id, occurred_at=occurred_at,
        unit=first.unit, source=first.source, system=first.system, **fields,
        actor_role=actor.role, actor_user_id=actor.username, operator_name=_clean_text(operator)[:120] or None,
        evidence_seen_at=seen if seen is not None else (max(view.last_detection(item) for item in items) or None), **extra,
    )


def _batch_events(client: str, items: List[model.Item], fields: dict, actor: Any, operator: Any, batch_id: str, occurred_at: datetime) -> List[dict]:
    """One event per stored item, naming its detections: answering 60 alertas of a unit writes a handful of files, not 60."""
    groups: Dict[str, List[model.Item]] = {}
    for item in items:
        groups.setdefault(item.parent_id or item.item_id, []).append(item)
    return [_response_event(client, group, fields, actor, operator, event_id=str(uuid.uuid5(uuid.UUID(batch_id), parent)),
                            occurred_at=occurred_at, batch_id=batch_id) for parent, group in groups.items()]


def _save_all(events: List[dict], client: str) -> tuple:
    """Writes the events one by one; returns ``(saved, failed, synced)``, counted in alertas. A failed put never counts as
    saved (spec §4.5.2)."""
    saved = failed = 0
    synced = True
    for event in events:
        answered = len(event.get("detection_ids") or [None])
        result = store.save_event(event)
        if result.ok:
            saved += answered
            synced = synced and (result.synced or result.duplicate)
        else:
            failed += answered
            logger.error("alert follow-up: response not saved client=%s item=%s: %s", client, event.get("item_id"), result.error)
    return saved, failed, synced


@callback(
    Output(IDS["toast"], "is_open"),
    Output(IDS["toast"], "children"),
    Output(IDS["toast"], "className"),
    Output(IDS["toast"], "duration"),
    Output(IDS["form_error"], "children", allow_duplicate=True),
    Output(IDS["refresh_store"], "data"),
    Output(ERP_NAV_REFRESH_STORE_ID, "data", allow_duplicate=True),
    Output(IDS["nav_store"], "data", allow_duplicate=True),
    Input(IDS["save"], "n_clicks"),
    Input(IDS["save_next"], "n_clicks"),
    State("client-selector", "value"),
    State("user-info-store", "data"),
    State(IDS["nav_store"], "data"),
    State(IDS["filters_store"], "data"),
    State(IDS["event_store"], "data"),
    State(IDS["operator_input"], "value"),
    State(IDS["answer"], "value"),
    State(IDS["action"], "value"),
    State(IDS["result"], "value"),
    State(IDS["responsible"], "value"),
    State(IDS["followup"], "value"),
    State(IDS["real"], "value"),
    State(IDS["clarity"], "value"),
    State(IDS["improve"], "value"),
    State(IDS["apply_others"], "value"),
    State(IDS["refresh_store"], "data"),
    prevent_initial_call=True,
    running=[(Output(IDS["save"], "disabled"), True, False), (Output(IDS["save_next"], "disabled"), True, False)],
)
def _save_response(_save_clicks, _next_clicks, selected_client, user_data, nav, filters, event_state, operator, answer, action, result,
                   responsible, followup, real, clarity, improve, apply_values, refresh):
    if not ctx.triggered or not ctx.triggered[0].get("value"):
        raise PreventUpdate
    go_next = ctx.triggered_id == IDS["save_next"]

    def failure(message: str):
        return (*_toast(message, "danger"), message, no_update, no_update, no_update)

    client = _client(selected_client, user_data)
    actor = access.resolve_actor(user_data)
    if not client or actor is None:
        return failure(t("alert_followup.error.not_allowed"))
    fields, error = _form_fields(answer, action, result, responsible, followup, real, clarity, improve)
    if fields is None:
        return failure(error)
    nav = _nav(nav)
    filters = _filters(client, filters)
    review = _review(client, filters)
    reference = model.client_reference(client)
    if not event_state or not event_state.get("event_id"):
        return failure(t("alert_followup.error.item_gone"))
    occurred = store.utc_now()
    batch_id = str(event_state["event_id"])
    current_item_id: Optional[str] = None

    if event_state.get("batch"):
        # "Responder los N pendientes a la vez": one response per alerta that is STILL pending, one shared timestamp.
        row = review.row(event_state.get("unit")) if event_state.get("unit") else None
        wanted = set(event_state.get("item_ids") or [])
        pending = [it for it in view.pending_items(row, reference) if it.item_id in wanted] if row is not None else []
        if not pending:
            # Nothing left to write: fine when this very batch already wrote them (a repeated click), an error otherwise.
            done = [it for it in (row.items if row is not None else []) if it.item_id in wanted
                    and (it.latest_response or {}).get("batch_id") == batch_id]
            if not done:
                return failure(t("alert_followup.error.item_gone"))
            events = []
        else:
            events = _batch_events(client, pending, fields, actor, operator, batch_id, occurred)
    else:
        _, item = _selected(review, nav)
        if item is None or event_state.get("item_id") != item.item_id:
            return failure(t("alert_followup.error.item_gone"))   # the item was resolved / hidden since the form was filled
        current_item_id = item.item_id
        if _is_recent_duplicate(item, fields, actor.username):
            events = []
        else:
            extra = []
            if APPLY_OTHERS in (apply_values or []):
                row, _ = _selected(review, nav)
                wanted = set(event_state.get("others") or [])
                extra = [it for it in view.pending_items(row, reference) if it.item_id in wanted and it.item_id != item.item_id] if row else []
            shared = batch_id if extra else None
            events = [_response_event(client, [item], fields, actor, operator, event_id=batch_id, seen=event_state.get("seen"),
                                      occurred_at=occurred, batch_id=shared)]
            events += _batch_events(client, extra, fields, actor, operator, batch_id, occurred)

    saved, failed, synced = _save_all(events, client)
    if failed:
        message = t("alert_followup.error.save_failed") if not saved else t("alert_followup.error.save_partial", saved=saved, total=saved + failed)
        return (*_toast(message, "danger"), message, int(refresh or 0) + 1 if saved else no_update, time.time() if saved else no_update, no_update)
    if saved > 1:
        message = t("alert_followup.saved_many", count=saved) if synced else t("alert_followup.saved_many_local", count=saved)
    else:
        message = t("alert_followup.saved") if synced or not events else t("alert_followup.saved_local")
    next_nav: Any = no_update
    if go_next:
        fresh = _review(client, filters)
        rows = _scope_rows(fresh, filters, reference, nav.get("unit"))
        target = view.next_pending(rows, nav.get("unit") or "", current_item_id, reference)
        if target:
            next_nav = {**DEFAULT_NAV, "unit": target[0], "item": target[1]}
        else:
            next_nav = dict(DEFAULT_NAV)
            message = t("alert_followup.review_complete")
    elif event_state.get("batch"):
        next_nav = {**DEFAULT_NAV, "unit": nav.get("unit")}      # back to the unit: its table shows every alerta answered
    return (*_toast(message), "", int(refresh or 0) + 1, time.time(), next_nav)


@callback(
    Output(IDS["toast"], "is_open", allow_duplicate=True),
    Output(IDS["toast"], "children", allow_duplicate=True),
    Output(IDS["toast"], "className", allow_duplicate=True),
    Output(IDS["toast"], "duration", allow_duplicate=True),
    Output(IDS["refresh_store"], "data", allow_duplicate=True),
    Output(ERP_NAV_REFRESH_STORE_ID, "data", allow_duplicate=True),
    Input(QUICK_PATTERN, "n_clicks"),
    State("client-selector", "value"),
    State("user-info-store", "data"),
    State(IDS["filters_store"], "data"),
    State(IDS["operator_input"], "value"),
    State(IDS["refresh_store"], "data"),
    prevent_initial_call=True,
)
def _quick_answer(_clicks, selected_client, user_data, filters, operator, refresh):
    """Sí / En evaluación / No on a row: ONE response with the answer only (texts empty), the row updates in place."""
    triggered = ctx.triggered_id
    if not isinstance(triggered, dict) or not ctx.triggered or not ctx.triggered[0].get("value"):
        raise PreventUpdate
    client = _client(selected_client, user_data)
    actor = access.resolve_actor(user_data)
    if not client or actor is None:
        return (*_toast(t("alert_followup.error.not_allowed"), "danger"), no_update, no_update)
    fields, error = _form_fields(triggered.get("answer"), "", "", "", FOLLOWUP_NONE, None, None, "")
    if fields is None:
        return (*_toast(error, "danger"), no_update, no_update)
    item = _find_item(_review(client, _filters(client, filters)), from_id_text(triggered.get("item", "")))
    if item is None:
        return (*_toast(t("alert_followup.error.item_gone"), "danger"), no_update, no_update)
    if item.answer:                                  # answered meanwhile (another tab, another person): show it, write nothing
        return (*_toast(t("alert_followup.already_answered")), int(refresh or 0) + 1, no_update)
    saved = store.save_event(_response_event(client, [item], fields, actor, operator))
    if not saved.ok:
        logger.error("alert follow-up: quick response not saved client=%s item=%s: %s", client, item.item_id, saved.error)
        return (*_toast(t("alert_followup.error.save_failed"), "danger"), no_update, no_update)
    return (*_toast(t("alert_followup.saved") if saved.synced else t("alert_followup.saved_local")), int(refresh or 0) + 1, time.time())


# --------------------------------------------------------------------------- Resumen


def _day_label(day: date) -> str:
    return day.strftime("%d/%m/%Y")


@callback(
    Output(IDS["sum_date"], "options"),
    Output(IDS["sum_date"], "value"),
    Input(IDS["tab_store"], "data"),
    Input(IDS["refresh_store"], "data"),
    Input("client-selector", "value"),
    State(IDS["sum_date"], "value"),
    State("user-info-store", "data"),
)
def _date_options(active, _refresh, selected_client, current, user_data):
    if active != "summary":
        raise PreventUpdate
    client = _client(selected_client, user_data)
    if not client:
        raise PreventUpdate
    today = datetime.now(model.LOCAL_TZ).date()
    all_days = model.review_dates(model.load_state(client)[1], model.get_review(client).ctx.unit_visible)
    days = [d for d in all_days if d != today]          # "Hoy" stands for today's date
    options = [{"label": t("alert_followup.today"), "value": "today"}] + [{"label": _day_label(d), "value": d.isoformat()} for d in days]
    valid = {option["value"] for option in options}
    default = "today" if (not all_days or all_days[0] == today) else days[0].isoformat()
    return options, current if current in valid else default


@callback(
    Output(IDS["sum_compare"], "options"),
    Output(IDS["sum_compare"], "value"),
    Input(IDS["sum_date"], "value"),
    Input(IDS["sum_date"], "options"),
    State(IDS["sum_compare"], "value"),
    State("client-selector", "value"),
    State("user-info-store", "data"),
)
def _compare_options(selected, date_options, current, selected_client, user_data):
    client = _client(selected_client, user_data)
    if not client or not selected:
        raise PreventUpdate
    chosen = view.parse_day(selected) if selected != "today" else None
    review_days = [view.parse_day(o["value"]) for o in (date_options or []) if o["value"] != "today"]
    older = sorted((d for d in review_days if d and (chosen is None or d < chosen)), reverse=True)
    previous = view.previous_review_date(older, chosen)
    options = [{"label": t("alert_followup.no_comparison"), "value": "none"}]
    for day in older:
        label = _day_label(day) + (f" {t('alert_followup.previous_meeting')}" if day == previous else "")
        options.append({"label": label, "value": day.isoformat()})
    valid = {option["value"] for option in options}
    default = previous.isoformat() if previous else "none"
    # Choosing another "Revisión al" resets the comparison to that date's own previous meeting; a refresh keeps the choice.
    reset = f"{IDS['sum_date']}.value" in ctx.triggered_prop_ids or not current
    return options, (default if reset or current not in valid else current)


@callback(
    Output(IDS["sum_kpis"], "children"),
    Output(IDS["sum_charts"], "children"),
    Output(IDS["sum_table"], "children"),
    Input(IDS["tab_store"], "data"),
    Input(IDS["sum_date"], "value"),
    Input(IDS["sum_compare"], "value"),
    Input(IDS["sum_cls"], "value"),
    Input(IDS["sum_source"], "value"),
    Input(IDS["sum_search"], "value"),
    Input(IDS["refresh_store"], "data"),
    Input("client-selector", "value"),
    State("user-info-store", "data"),
)
def _render_summary(active, day_value, compare_value, classification, source, query, _refresh, selected_client, user_data):
    if active != "summary" or not day_value:
        raise PreventUpdate
    client = _client(selected_client, user_data)
    if not client:
        raise PreventUpdate
    current = view.load_review(client, day_value, source, classification or view.ALL)
    compare, label = None, ""
    compare_day = view.parse_day(compare_value) if compare_value not in (None, "none") else None
    if compare_day is not None:
        compare = view.load_review(client, compare_day.isoformat(), source, classification or view.ALL)
        label = widgets.fmt_day(compare_day)
    out = tab.render_summary(current, compare, label, str(query or ""))
    return out["kpis"], out["charts"], out["table"]


@callback(
    Output(IDS["download"], "data"),
    Output(IDS["toast"], "is_open", allow_duplicate=True),
    Output(IDS["toast"], "children", allow_duplicate=True),
    Output(IDS["toast"], "className", allow_duplicate=True),
    Output(IDS["toast"], "duration", allow_duplicate=True),
    Input(IDS["sum_download"], "n_clicks"),
    State(IDS["sum_date"], "value"),
    State(IDS["sum_compare"], "value"),
    State(IDS["sum_cls"], "value"),
    State(IDS["sum_source"], "value"),
    State("client-selector", "value"),
    State("user-info-store", "data"),
    prevent_initial_call=True,
)
def _download_excel(n_clicks, day_value, compare_value, classification, source, selected_client, user_data):
    if not n_clicks:
        raise PreventUpdate
    client = _client(selected_client, user_data)
    if not client:
        raise PreventUpdate
    try:
        from dash import dcc

        from src.data import alert_followup_export as export

        content, filename = export.build_workbook(client, day_value or "today", compare_value, classification or view.ALL, source or view.ALL)
    except Exception:  # noqa: BLE001 - a failed export is reported, never a stack trace in the page
        logger.exception("alert follow-up: the Excel could not be built client=%s", client)
        return (no_update, *_toast(t("alert_followup.error.export_failed"), "danger"))
    return dcc.send_bytes(content, filename), no_update, no_update, no_update, no_update

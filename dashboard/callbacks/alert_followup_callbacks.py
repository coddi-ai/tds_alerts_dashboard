"""Callbacks of Seguimiento de alertas (route /monitoring/alert-followup).

Who the user is, which client they may use and what role they save under are decided here from the server-side session
(``src/data/alert_followup_access.py``), never from what the browser sends. Every figure comes from the read model
(``src/data/alert_followup_model.py``) as the *viewing* user sees it (``unit_filter``), and a response is one new event
written S3-first (``src/data/alert_followup_store.py``).
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import date, datetime
from typing import Any, Optional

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
    ANORMAL,
    ALERTA,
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
UNIT_ACTIONS = ("card", "unit", "unit-prev", "unit-next")
ITEM_ACTIONS = ("item", "item-prev", "item-next", "open")
DUPLICATE_WINDOW_SECONDS = 10


# --------------------------------------------------------------------------- shared helpers


def _client(selected_client: Any, user_data: Optional[dict]) -> Optional[str]:
    """The client this request may work with and for which the page is enabled; ``None`` otherwise."""
    client = access.resolve_client(selected_client, user_data)
    return client if access.page_enabled(client) else None


def _nav(value: Optional[dict]) -> dict:
    nav = dict(DEFAULT_NAV)
    if isinstance(value, dict):
        nav.update({k: value.get(k) for k in DEFAULT_NAV if k in value})
    nav["system"] = nav.get("system") or view.ALL
    return nav


def _filters(client: str, value: Optional[dict]) -> dict:
    filters = dict(DEFAULT_FILTERS)
    if isinstance(value, dict):
        filters.update({k: value.get(k) for k in DEFAULT_FILTERS if k in value})
    if filters["cls"] not in (view.ALL, ANORMAL, ALERTA):
        filters["cls"] = view.ALL
    if filters["source"] not in view.enabled_sources(client):
        filters["source"] = view.ALL
    if filters["kpi"] not in view.KPI_KEYS:
        filters["kpi"] = None
    filters["q"] = str(filters.get("q") or "")[:80]
    return filters


def _review(client: str, filters: dict) -> model.Review:
    """The review of the current viewer, narrowed to the Fuente filter (classification is applied by each screen)."""
    return view.restrict_source(model.get_review(client), filters["source"])


def _selected(review: model.Review, nav: dict):
    """``(row, item)`` the navigation points at, dropping what the viewer cannot see or no longer exists."""
    row = review.row(nav["unit"]) if nav.get("unit") else None
    item = None
    if row is not None and nav.get("item"):
        item = next((it for it in row.items if it.item_id == nav["item"]), None)
        if item is not None and nav["system"] != view.ALL and item.system_label != nav["system"]:
            item = None
    return row, item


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
    """Units with at least one pending item for the viewer: the same number as the sidebar badge, hidden at 0."""
    client = _client(selected_client, user_data)
    if not client:
        return "", True
    count = model.pending_units(model.get_review(client).rows)
    return str(count), count == 0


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
    Input("client-selector", "value"),
    State("user-info-store", "data"),
)
def _source_options(selected_client, user_data):
    client = _client(selected_client, user_data)
    options = [{"label": t("alert_followup.all_f"), "value": view.ALL}]
    if client:
        options += [{"label": tab.source_name(source), "value": source} for source in view.enabled_sources(client)]
    return options, options


@callback(
    Output(IDS["filters_store"], "data"),
    Input(IDS["search"], "value"),
    Input(IDS["cls"], "value"),
    Input(IDS["source"], "value"),
    State(IDS["filters_store"], "data"),
)
def _update_filters(query, classification, source, current):
    current = current if isinstance(current, dict) else dict(DEFAULT_FILTERS)
    updated = {**DEFAULT_FILTERS, **current, "q": str(query or "").strip()[:80], "cls": classification or view.ALL,
               "source": source or view.ALL}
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
    if action in UNIT_ACTIONS:
        if target in ("", "-"):
            raise PreventUpdate
        return {"unit": target, "item": None, "system": view.ALL}, no_update
    if action == "close":
        return dict(DEFAULT_NAV), no_update
    if action == "overview":
        return {**nav, "item": None}, no_update
    if action in ITEM_ACTIONS:
        if target in ("", "-"):
            raise PreventUpdate
        return {**nav, "item": target}, no_update
    if action == "system":
        return {**nav, "system": target or view.ALL, "item": None}, no_update
    if action == "kpi":
        current = dict(DEFAULT_FILTERS, **(filters if isinstance(filters, dict) else {}))
        current["kpi"] = None if current.get("kpi") == target else target
        return no_update, current
    raise PreventUpdate


# --------------------------------------------------------------------------- Revisión: render


@callback(
    Output(IDS["s1_kpis"], "children"),
    Output(IDS["s1_title"], "children"),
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
    names = view.units_without_items(review, model.known_units(client), filters["q"])
    out = tab.render_screen1(review, filters, names)
    return out["kpis"], out["title"], out["cards"], out["empty"]


@callback(
    Output(IDS["screen1"], "style"),
    Output(IDS["screen23"], "style"),
    Output(IDS["left_caption"], "children"),
    Output(IDS["left_list"], "children"),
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
    if row is None:
        # Screen 1: the unit screens keep whatever they showed, they are hidden.
        return {"display": "block"}, {"display": "none"}, no_update, no_update, no_update, no_update, {"display": "none"}, no_update
    listed = view.filter_rows(review.rows, query=filters["q"], classification=filters["cls"], kpi=filters["kpi"])
    nb = view.neighbours(listed if row.unit in [r.unit for r in listed] else review.rows, row.unit)
    left = tab.render_left(review, listed, row.unit, None)
    top = [tab._system_chips(row, nav["system"]), tab._item_chips(row, nav["system"], item.item_id if item else None)]
    if item is None:
        top.append(tab.render_overview(row))
        form_style, bottom = {"display": "none"}, None
    else:
        top.append(tab.render_item_detail(review, row, item))
        form_style, bottom = {"display": "block"}, tab.render_item_history(item)
    return ({"display": "none"}, {"display": "grid"}, left["caption"], left["list"], tab.render_unit_head(row, nb),
            top, form_style, bottom)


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
    """Fills the form from the item's latest response (the saved state) and issues the event id of the next save."""
    client = _client(selected_client, user_data)
    if not client:
        raise PreventUpdate
    nav = _nav(nav)
    review = _review(client, _filters(client, filters))
    _, item = _selected(review, nav)
    same_item = bool(event_state) and bool(item) and event_state.get("item_id") == item.item_id
    if ctx.triggered_id == IDS["nav_store"] and (same_item or (item is None and not event_state)):
        raise PreventUpdate   # a system-chip or unit-level change that keeps the item: the form is left as it is
    next_version = str(int(version or 0) + 1) if str(version or "0").isdigit() else "1"
    if item is None:
        return (*_form_values(None), None, next_version, "")
    event = {"event_id": str(uuid.uuid4()), "item_id": item.item_id,
             "client": client, "seen": item.evidence_at or max((str(r.get("ts") or "") for r in item.evidence), default="") or None}
    return (*_form_values(item), event, next_version, "")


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


@callback(
    Output(IDS["toast"], "is_open"),
    Output(IDS["toast"], "children"),
    Output(IDS["toast"], "className"),
    Output(IDS["toast"], "duration"),
    Output(IDS["form_error"], "children", allow_duplicate=True),
    Output(IDS["refresh_store"], "data"),
    Output(ERP_NAV_REFRESH_STORE_ID, "data", allow_duplicate=True),
    Input(IDS["save"], "n_clicks"),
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
    State(IDS["refresh_store"], "data"),
    prevent_initial_call=True,
    running=[(Output(IDS["save"], "disabled"), True, False)],
)
def _save_response(n_clicks, selected_client, user_data, nav, filters, event_state, operator, answer, action, result, responsible,
                   followup, real, clarity, improve, refresh):
    if not n_clicks:
        raise PreventUpdate

    def failure(message: str):
        return (*_toast(message, "danger"), message, no_update, no_update)

    client = _client(selected_client, user_data)
    actor = access.resolve_actor(user_data)
    if not client or actor is None:
        return failure(t("alert_followup.error.not_allowed"))
    fields, error = _form_fields(answer, action, result, responsible, followup, real, clarity, improve)
    if fields is None:
        return failure(error)
    nav = _nav(nav)
    review = _review(client, _filters(client, filters))
    _, item = _selected(review, nav)
    if item is None or not event_state or event_state.get("item_id") != item.item_id:
        return failure(t("alert_followup.error.item_gone"))   # the item was resolved / hidden since the form was filled
    if _is_recent_duplicate(item, fields, actor.username):
        return (*_toast(t("alert_followup.saved")), "", int(refresh or 0) + 1, time.time())
    event = store.new_event(
        client, model.EVENT_RESPONSE, item.item_id, event_id=event_state.get("event_id"),
        unit=item.unit, source=item.source, system=item.system, **fields,
        actor_role=actor.role, actor_user_id=actor.username, operator_name=_clean_text(operator)[:120] or None,
        evidence_seen_at=event_state.get("seen"),
    )
    saved = store.save_event(event)
    if not saved.ok:
        # In S3 mode ``ok`` means the object is in the bucket; a failed put never reports success (spec §4.5.2).
        logger.error("alert follow-up: response not saved client=%s item=%s: %s", client, item.item_id, saved.error)
        return failure(t("alert_followup.error.save_failed"))
    message = t("alert_followup.saved") if saved.synced else t("alert_followup.saved_local")
    return (*_toast(message), "", int(refresh or 0) + 1, time.time())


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

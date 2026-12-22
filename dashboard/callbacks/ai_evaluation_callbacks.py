"""Callbacks of Evaluación IA · Reportes de aceite (route /evaluation/oil).

Who the user is, and whether they may use the page at all, is decided here from the server-side session
(``src/data/ai_evaluation_access.py``), never from what the browser sends: every callback that reads or writes an evaluation starts with
that check. The report list comes from the round's master file, a report from its frozen example, and a grade is one JSON file written S3
first (``src/data/ai_evaluation_store.py``). Nothing here touches the oil data, the AI comments or any other page.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

import dash_bootstrap_components as dbc
from dash import ALL as DASH_ALL
from dash import ClientsideFunction, Input, Output, State, callback, clientside_callback, ctx, html, no_update
from dash.exceptions import PreventUpdate

from dashboard.tabs import tab_ai_evaluation as tab
from dashboard.tabs.tab_ai_evaluation import ALL, IDS, ITEM_TYPE, LIST_WINDOW, TAB_PANEL, TAB_SUMMARY, VIEW_PENDING, VIEW_RESOLVED
from src.data import ai_evaluation_access as access
from src.data import ai_evaluation_store as store
from src.data import ai_evaluation_view as view
from src.i18n import t

logger = logging.getLogger(__name__)

USER = State("user-info-store", "data")


# --------------------------------------------------------------------------- shared helpers


def _round() -> Optional[dict]:
    return store.active_round()


def _guard(user_data: Optional[dict]) -> dict:
    """The active round when this request is allowed to use the page; ``PreventUpdate`` otherwise."""
    if not access.can_evaluate(user_data):
        logger.warning("ai evaluation: a callback was refused (role)")
        raise PreventUpdate
    round_doc = _round()
    if round_doc is None:
        raise PreventUpdate
    return round_doc


def _filter(value: Any) -> Optional[str]:
    return None if value in (None, "", ALL) else str(value)


def _master_reports(round_doc: dict) -> List[dict]:
    return store.load_master(round_doc["round_id"])["reports"]


def _nonce() -> int:
    return time.time_ns()


# --------------------------------------------------------------------------- tabs


@callback(
    Output(IDS["tab_store"], "data"), Output(IDS["tab_panel"], "className"), Output(IDS["tab_summary"], "className"),
    Output(IDS["panel_view"], "style"), Output(IDS["summary_view"], "style"),
    Input(IDS["tab_panel"], "n_clicks"), Input(IDS["tab_summary"], "n_clicks"),
    prevent_initial_call=True,
)
def switch_tab(_panel_clicks, _summary_clicks):
    active = TAB_SUMMARY if ctx.triggered_id == IDS["tab_summary"] else TAB_PANEL
    return (
        active,
        "aie-tab" + (" aie-tab--active" if active == TAB_PANEL else ""),
        "aie-tab" + (" aie-tab--active" if active == TAB_SUMMARY else ""),
        {"display": "grid"} if active == TAB_PANEL else {"display": "none"},
        {"display": "block"} if active == TAB_SUMMARY else {"display": "none"},
    )


# --------------------------------------------------------------------------- filters and the list


@callback(
    Output(IDS["f_client"], "options"), Output(IDS["f_machine"], "options"), Output(IDS["f_component"], "options"),
    Input(IDS["f_client"], "value"), Input(IDS["f_machine"], "value"), Input(IDS["refresh"], "data"), USER,
)
def filter_options(client, machine, _refresh, user_data):
    round_doc = _guard(user_data)
    options = view.filter_options(_master_reports(round_doc), client=_filter(client), machine=_filter(machine))
    return (
        tab.select_options(options["clients"], "ai_eval.client_all"),
        tab.select_options(options["machines"], "ai_eval.machine_all"),
        tab.select_options(options["components"], "ai_eval.component_all"),
    )


@callback(
    Output(IDS["f_machine"], "value"), Output(IDS["f_component"], "value"),
    Input(IDS["f_client"], "value"), prevent_initial_call=True,
)
def reset_machine_and_component(_client):
    """A new client clears the two filters below it: a machine type of one client is not one of the other."""
    return ALL, ALL


@callback(Output(IDS["f_component"], "value", allow_duplicate=True), Input(IDS["f_machine"], "value"), prevent_initial_call=True)
def reset_component(_machine):
    return ALL


@callback(
    Output(IDS["list"], "data"), Output(IDS["view"], "options"), Output(IDS["progress"], "children"),
    Input(IDS["view"], "value"), Input(IDS["f_client"], "value"), Input(IDS["f_machine"], "value"), Input(IDS["f_component"], "value"),
    Input(IDS["refresh"], "data"), USER,
)
def compute_list(view_value, client, machine, component, _refresh, user_data):
    round_doc = _guard(user_data)
    master = store.load_master(round_doc["round_id"])
    reports = master["reports"]
    filters = dict(client=_filter(client), machine=_filter(machine), component=_filter(component))
    pending = view.filter_master(reports, status=VIEW_PENDING, **filters)
    resolved = view.filter_master(reports, status=VIEW_RESOLVED, **filters)
    chosen = resolved if view_value == VIEW_RESOLVED else pending
    return (
        {"keys": [row["report_key"] for row in chosen], "view": VIEW_RESOLVED if view_value == VIEW_RESOLVED else VIEW_PENDING},
        tab.toggle_options(len(pending), len(resolved)),
        tab.progress_block(round_doc, master),
    )


@callback(
    Output(IDS["list_items"], "children"), Output(IDS["list_caption"], "children"),
    Input(IDS["list"], "data"), Input(IDS["selected"], "data"), USER,
)
def render_list(list_data, selected, user_data):
    round_doc = _guard(user_data)
    keys = (list_data or {}).get("keys") or []
    if not keys:
        return [html.P(t("ai_eval.list_empty"), className="aie-caption aie-list__empty")], ""
    position = keys.index(selected) if selected in keys else 0
    start = 0 if position < LIST_WINDOW - 20 else position - 20
    window = keys[start:start + LIST_WINDOW]
    by_key = {row["report_key"]: row for row in _master_reports(round_doc)}
    rows = [by_key[key] for key in window if key in by_key]
    evaluations = store.load_evaluations(round_doc["round_id"]) if (list_data or {}).get("view") == VIEW_RESOLVED else {}
    return tab.list_items(rows, selected, evaluations, total=len(keys), window_start=start), tab.list_caption(len(keys), len(rows))


# --------------------------------------------------------------------------- navigation


@callback(
    Output(IDS["selected"], "data"),
    Input({"type": ITEM_TYPE, "key": DASH_ALL}, "n_clicks"), Input(IDS["nav_prev"], "n_clicks"), Input(IDS["nav_next"], "n_clicks"),
    Input(IDS["goto"], "data"), Input(IDS["list"], "data"),
    State(IDS["selected"], "data"), USER,
    prevent_initial_call=True,
)
def navigate(_item_clicks, _prev, _next, goto, list_data, selected, user_data):
    """The one place that decides which report is open: a click on a card, the previous / next buttons, the jump after a save, or
    the list changing under the open report (it keeps it when it is still there, else opens the first one, else none)."""
    _guard(user_data)
    keys = (list_data or {}).get("keys") or []
    triggered = [item for item in (ctx.triggered or []) if item.get("value") is not None]
    ids = {item["prop_id"].split(".")[0] for item in triggered}
    if IDS["goto"] in ids:
        target = (goto or {}).get("key")
        return target if target in keys else (keys[0] if keys else None)
    clicked = ctx.triggered_id
    if isinstance(clicked, dict) and clicked.get("type") == ITEM_TYPE:
        if not any(item.get("value") for item in triggered):
            raise PreventUpdate
        return clicked.get("key") if clicked.get("key") in keys else no_update
    if clicked in (IDS["nav_prev"], IDS["nav_next"]):
        if selected not in keys:
            return keys[0] if keys else None
        step = -1 if clicked == IDS["nav_prev"] else 1
        target = keys.index(selected) + step
        return keys[target] if 0 <= target < len(keys) else no_update
    # the list changed
    if selected in keys:
        return no_update
    return keys[0] if keys else None


@callback(
    Output(IDS["nav_count"], "children"), Output(IDS["nav_prev"], "disabled"), Output(IDS["nav_next"], "disabled"),
    Input(IDS["selected"], "data"), Input(IDS["list"], "data"),
)
def nav_state(selected, list_data):
    keys = (list_data or {}).get("keys") or []
    if selected not in keys:
        return "", True, True
    position = keys.index(selected)
    return t("ai_eval.nav_count", n=position + 1, total=len(keys)), position == 0, position == len(keys) - 1


# --------------------------------------------------------------------------- the open report and its form


def _notice(kind: str, text: str) -> html.Div:
    return html.Div(text, className=f"aie-notice aie-notice--{kind}", role="alert" if kind == "error" else "status")


def _conflict_text(evaluation: Optional[dict]) -> str:
    if not evaluation:
        return t("ai_eval.conflict_generic")
    return t("ai_eval.conflict", user=evaluation.get("updated_by") or "?", at=tab.day_text(str(evaluation.get("updated_at") or "")[:10]),
             grade=evaluation.get("ai_comment_grade"))


@callback(
    Output(IDS["head"], "children"), Output(IDS["center"], "children"),
    Output(IDS["grade"], "value"), Output(IDS["justification"], "value"), Output(IDS["condition"], "value"),
    Output(IDS["anomaly"], "value"), Output(IDS["tracking"], "value"),
    Output(IDS["sys_condition"], "children"), Output(IDS["sys_anomaly"], "children"), Output(IDS["sys_tracking"], "children"),
    Output(IDS["anomaly_block"], "className"), Output(IDS["tracking_block"], "className"),
    Output(IDS["form_meta"], "data"), Output(IDS["save"], "children"), Output(IDS["notice"], "children"),
    Input(IDS["selected"], "data"), Input(IDS["reload"], "data"), USER,
)
def render_detail(selected, reload_data, user_data):
    round_doc = _guard(user_data)
    round_id = round_doc["round_id"]
    example = store.read_example(round_id, selected) if selected else None
    if example is None:
        return (html.Div(), tab.empty_center(), None, "", None, None, None, "", "", "", "aie-form-block", "aie-form-block", None,
                t("ai_eval.form.save_next"), None)
    evaluation = store.read_evaluation(round_id, selected)
    anomaly_applies = not store.is_blank(example.get("anomaly_type"))
    tracking_applies = not store.is_blank(example.get("tracking_state"))
    notice = None
    if ctx.triggered_id == IDS["reload"] and isinstance(reload_data, dict) and reload_data.get("notice"):
        kind = reload_data["notice"].get("kind")
        notice = _notice("warning", _conflict_text(evaluation)) if kind == "conflict" else _notice("info", t("ai_eval.updated"))
    return (
        tab.report_head(example),
        html.Div([tab.ai_comment(example), tab.values_table(example, round_doc.get("essay_groups") or {})]),
        evaluation["ai_comment_grade"] if evaluation else None,
        evaluation["ai_comment_justification"] if evaluation else "",
        evaluation["sample_condition"] if evaluation else None,
        evaluation.get("anomaly_type") if evaluation else None,
        evaluation.get("tracking_state") if evaluation else None,
        example.get("report_status") or "",
        example.get("anomaly_type") if anomaly_applies else t("ai_eval.no_data"),
        example.get("tracking_state") if tracking_applies else t("ai_eval.no_data"),
        "aie-form-block" + ("" if anomaly_applies else " aie-form-block--nodata"),
        "aie-form-block" + ("" if tracking_applies else " aie-form-block--nodata"),
        {"round_id": round_id, "key": selected, "revision": int(evaluation["revision"]) if evaluation else 0,
         "anomaly": anomaly_applies, "tracking": tracking_applies},
        t("ai_eval.form.update") if evaluation else t("ai_eval.form.save_next"),
        notice,
    )


@callback(
    Output(IDS["chart_group"], "options"), Output(IDS["chart_group"], "value"),
    Input(IDS["selected"], "data"), State(IDS["chart_group"], "value"), USER,
)
def chart_group_options(selected, current, user_data):
    """The trend selector lists the groups of the open report (not of the round); the chosen group stays when the next report has it."""
    round_doc = _guard(user_data)
    example = store.read_example(round_doc["round_id"], selected) if selected else None
    if example is None:
        return [], None
    options = tab.trend_group_options(example, round_doc.get("essay_groups") or {})
    values = [option["value"] for option in options]
    return options, current if current in values else (values[0] if values else None)


@callback(
    Output(IDS["charts"], "children"), Output(IDS["charts_note"], "children"),
    Input(IDS["selected"], "data"), Input(IDS["chart_group"], "value"), USER,
)
def render_charts(selected, group, user_data):
    round_doc = _guard(user_data)
    example = store.read_example(round_doc["round_id"], selected) if selected else None
    if example is None:
        return [], ""
    return tab.trend_charts(example, round_doc.get("essay_groups") or {}, group), tab.trend_note(example)


clientside_callback(
    ClientsideFunction(namespace="aie", function_name="completeness"),
    Output(IDS["save"], "disabled"), Output(IDS["missing"], "children"),
    Input(IDS["grade"], "value"), Input(IDS["justification"], "value"), Input(IDS["condition"], "value"),
    Input(IDS["anomaly"], "value"), Input(IDS["tracking"], "value"), Input(IDS["form_meta"], "data"),
)


# --------------------------------------------------------------------------- saving


@callback(
    Output(IDS["goto"], "data"), Output(IDS["refresh"], "data"), Output(IDS["reload"], "data"),
    Output(IDS["toast"], "is_open"), Output(IDS["toast"], "children"), Output(IDS["notice"], "children", allow_duplicate=True),
    Input(IDS["save"], "n_clicks"),
    State(IDS["form_meta"], "data"), State(IDS["grade"], "value"), State(IDS["justification"], "value"), State(IDS["condition"], "value"),
    State(IDS["anomaly"], "value"), State(IDS["tracking"], "value"), State(IDS["list"], "data"), State(IDS["refresh"], "data"), USER,
    prevent_initial_call=True,
)
def save(n_clicks, meta, grade, justification, condition, anomaly, tracking, list_data, refresh, user_data):
    if not n_clicks or not meta:
        raise PreventUpdate
    user = access.evaluator_name(user_data)
    round_doc = _round()
    if not user or round_doc is None:
        raise PreventUpdate
    failed = (no_update, no_update, no_update, no_update, no_update)
    if meta.get("round_id") != round_doc["round_id"]:
        return (*failed, _notice("error", t("ai_eval.round_changed")))
    outcome = store.save_evaluation(
        meta["round_id"], meta["key"], user=user, grade=grade, justification=justification, sample_condition=condition,
        anomaly_type=anomaly if meta.get("anomaly") else None, tracking_state=tracking if meta.get("tracking") else None,
        base_revision=meta.get("revision") or 0,
    )
    if outcome.status == "saved":
        text = t("ai_eval.saved")
        was_pending = int(meta.get("revision") or 0) == 0
        goto: Any = no_update
        reload: Any = {"n": _nonce(), "notice": {"kind": "updated"}} if not was_pending else no_update
        if was_pending and (list_data or {}).get("view") == VIEW_PENDING:
            goto = {"key": view.next_pending_key((list_data or {}).get("keys") or [], meta["key"]), "n": _nonce()}
        return goto, int(refresh or 0) + 1, reload, True, text, None
    if outcome.status == "conflict":
        return no_update, int(refresh or 0) + 1, {"n": _nonce(), "notice": {"kind": "conflict"}}, False, no_update, no_update
    if outcome.status == "invalid":
        return (*failed, _notice("error", t("ai_eval.error.invalid")))
    return (*failed, _notice("error", t("ai_eval.save_failed")))


# --------------------------------------------------------------------------- Resumen


@callback(
    Output(IDS["s_client"], "options"), Output(IDS["s_machine"], "options"), Output(IDS["s_component"], "options"), Output(IDS["s_evaluator"], "options"),
    Input(IDS["tab_store"], "data"), Input(IDS["refresh"], "data"), USER,
)
def summary_options(active_tab, _refresh, user_data):
    round_doc = _guard(user_data)
    if active_tab != TAB_SUMMARY:
        raise PreventUpdate
    options = view.summary_options(store.load_evaluations(round_doc["round_id"]), store.read_examples_meta(round_doc["round_id"]))
    return (
        tab.select_options(options["clients"], "ai_eval.client_all"),
        tab.select_options(options["machines"], "ai_eval.machine_all"),
        tab.select_options(options["components"], "ai_eval.component_all"),
        tab.select_options(options["evaluators"], "ai_eval.evaluator_all"),
    )


@callback(
    Output(IDS["s_kpis"], "children"), Output(IDS["s_dist"], "figure"),
    Output(IDS["s_means_title"], "children"), Output(IDS["s_means"], "children"),
    Output(IDS["s_table_title"], "children"), Output(IDS["s_table"], "children"),
    Input(IDS["s_client"], "value"), Input(IDS["s_machine"], "value"), Input(IDS["s_component"], "value"), Input(IDS["s_evaluator"], "value"),
    Input(IDS["s_dates"], "start_date"), Input(IDS["s_dates"], "end_date"), Input(IDS["s_group"], "value"),
    Input(IDS["tab_store"], "data"), Input(IDS["refresh"], "data"), USER,
)
def render_summary(client, machine, component, evaluator, date_from, date_to, group_by, active_tab, _refresh, user_data):
    round_doc = _guard(user_data)
    if active_tab != TAB_SUMMARY:
        raise PreventUpdate
    filters = view.Filters(client=_filter(client), machine=_filter(machine), component=_filter(component), evaluator=_filter(evaluator),
                           date_from=(date_from or None), date_to=(date_to or None))
    summary = view.summarize(store.load_evaluations(round_doc["round_id"]), store.read_examples_meta(round_doc["round_id"]), filters, group_by or "machine")
    group_name = t(f"ai_eval.group_by.{summary['group_by']}").lower()
    return (
        tab.summary_kpis(summary), tab.distribution_figure(summary),
        t("ai_eval.summary.mean_by", group=group_name), tab.means_bars(summary),
        t("ai_eval.summary.detail_by", group=group_name), tab.detail_table(summary),
    )

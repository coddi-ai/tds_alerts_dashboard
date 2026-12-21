"""Seguimiento de alertas: the page (layout, renderers), its callbacks (navigation, form, save), the Excel and the access rules.

The store, the read model and the job are covered by ``test_alert_followup_data.py``; here everything runs over a temp
data root with the real callbacks called as Dash would call them (callback context set by hand, a Flask request with a
session user).
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import dash
import flask
import pytest
from dash import dcc, html
from dash._callback_context import context_value
from dash._utils import AttributeDict
from openpyxl import load_workbook

from config.client_services import is_service_enabled
from dashboard.callbacks import alert_followup_callbacks as cb
from dashboard.tabs import tab_alert_followup as tab
from src.data import alert_followup_access as access
from src.data import alert_followup_export as export
from src.data import alert_followup_model as model
from src.data import alert_followup_store as store
from src.data import alert_followup_view as view
from src.utils.dash_ids import id_text

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def _at(days_ago, hour=12):
    return (NOW - timedelta(days=days_ago)).replace(hour=hour, minute=10, second=0)


# --------------------------------------------------------------------------- a small world


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("ALERT_FOLLOWUP_SYNC_S3", raising=False)
    monkeypatch.setenv("DEPLOY_STATUS", "development")
    store.reset_memory()
    store.reset_s3_client()
    model.clear_cache()
    yield tmp_path
    store.reset_memory()
    model.clear_cache()


@pytest.fixture
def app():
    flask_app = dash.Dash(__name__).server
    flask_app.secret_key = "test"
    return flask_app


def _event(kind, item_id, when, **fields):
    event = store.new_event("emin", kind, item_id, occurred_at=when, **fields)
    assert store.save_event(event, mode="local").ok
    return event


def _detect(unit, source, system, classification, refs, when=None):
    item_id = model.item_id_for("emin", unit, source, system)
    _event(model.EVENT_DETECTED, item_id, when or _at(7), unit=unit, source=source, system=system, classification=classification,
           title=system, evidence=refs, evidence_at=refs[-1]["ts"])
    return item_id


def _alert_refs(*ids, days_ago=2, severity="high"):
    return [{"alert_id": i, "ts": store.iso(_at(days_ago)), "severity": severity, "trigger": "Temperatura alta"} for i in ids]


@pytest.fixture
def seeded(world):
    ids = {
        "ct_motor": _detect("CT-184", "alerts", "Motor", "anormal", _alert_refs("A1", "A2")),
        "ct_frenos": _detect("CT-184", "alerts", "Frenos", "alerta", _alert_refs("A3", severity="medium")),
        "mot": _detect("MOT-12", "alerts", "Motor", "alerta", _alert_refs("B1", severity="medium")),
        "exc": _detect("EXC-3", "alerts", "Hidráulico", "anormal", _alert_refs("C1")),
        "bull": _detect("BULL-27", "fleet_history", "Eléctrico", "alerta",
                        [{"week": "2026-W50", "finding_id": 3, "level": "low", "ts": store.iso(_at(1)), "text": "Arnés"}]),
    }
    _event(model.EVENT_RESPONSE, ids["ct_motor"], _at(3), answer="si", action_taken="Cambio de motor", result_feedback="Ruido confirmado",
           responsible="Planificación", followup_status="en_seguimiento", quality_real_condition="si", quality_clarity="claro",
           improvement="", actor_role="coddi", actor_user_id="admin", operator_name=None, unit="CT-184",
           evidence_seen_at=store.iso(_at(5)))
    _event(model.EVENT_RESPONSE, ids["exc"], _at(4), answer="no", action_taken="", result_feedback="Sin ventana", responsible="",
           followup_status="", quality_real_condition="parcial", quality_clarity="confuso", improvement="Indicar umbral",
           actor_role="client", actor_user_id="emin_user", operator_name=None, unit="EXC-3", evidence_seen_at=store.iso(_at(5)))
    delivery = store.new_delivery("emin", kind="scheduled", sent_at=_at(2), items=[{"unit": "CT-184", "alert_ids": ["A1"]}])
    assert store.save_delivery(delivery, mode="local").ok
    return ids


def _as(app, user):
    context = app.test_request_context("/")
    context.push()
    flask.session["dashboard_user"] = user
    return context


@pytest.fixture
def admin(app):
    context = _as(app, "admin")
    yield {"username": "admin"}
    context.pop()


def _fire(function, prop_id, value, *args, **kwargs):
    context_value.set(AttributeDict(triggered_inputs=[{"prop_id": prop_id, "value": value}]))
    try:
        return function(*args, **kwargs)
    finally:
        context_value.set({})


def _walk(node):
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    elif children is not None and not isinstance(children, (str, int, float)):
        yield from _walk(children)


def _ids(node):
    return [repr(n.id) for n in _walk(node) if getattr(n, "id", None) is not None]


def _text(node) -> str:
    return " ".join(str(getattr(n, "children", n)) for n in _walk(node) if isinstance(getattr(n, "children", n), (str, int)))


# --------------------------------------------------------------------------- access and navigation


def test_the_service_is_on_for_emin_and_off_for_the_other_clients():
    assert is_service_enabled("EMIN", "monitoring-alert-followup")
    assert not is_service_enabled("CDA", "monitoring-alert-followup")
    assert not is_service_enabled("CAPSTONE", "monitoring-alert-followup")


def test_the_route_belongs_to_the_service_so_a_disabled_client_is_blocked():
    from dashboard.services_registry import nav_id_for_pathname, resolve_service_id_for_pathname

    assert resolve_service_id_for_pathname("monitoring/alert-followup") == "monitoring-alert-followup"
    assert nav_id_for_pathname("/monitoring/alert-followup") == "monitoring-alert-followup"


def test_the_page_is_registered_with_the_app():
    import dash

    import dashboard.app  # noqa: F401 - registers every page module

    registered = {page["path"] for page in dash.page_registry.values()}
    assert "/monitoring/alert-followup" in registered


def test_the_role_comes_from_the_user_not_from_the_page(app):
    for user, role in (("admin", "coddi"), ("emin_user", "client")):
        context = _as(app, user)
        try:
            assert access.resolve_actor({"username": user}).role == role
            # a page that claims to be somebody else is not that somebody
            assert access.resolve_actor({"username": "admin" if user != "admin" else "emin_user"}) is None
        finally:
            context.pop()
    with app.test_request_context("/"):
        assert access.resolve_actor({"username": "admin"}) is None     # no session, no signed proof


def test_a_user_can_only_work_with_their_own_client(app):
    context = _as(app, "emin_user")
    try:
        assert access.resolve_client("EMIN", {"username": "emin_user"}) == "emin"
        assert access.resolve_client("CDA", {"username": "emin_user"}) is None     # tampered selector is refused, not widened
        assert access.resolve_client(None, {"username": "emin_user"}) == "emin"
    finally:
        context.pop()


# --------------------------------------------------------------------------- view helpers


def test_filters_search_classification_and_kpi_tiles(admin, seeded):
    rows = model.get_review("emin").rows
    assert [r.unit for r in rows] == ["CT-184", "EXC-3", "BULL-27", "MOT-12"]            # items desc, Anormal first, id
    assert [r.unit for r in view.filter_rows(rows, classification="alerta")] == ["BULL-27", "MOT-12"]
    assert [r.unit for r in view.filter_rows(rows, query="ct 184")] == []                    # not a fragment of an id
    assert [r.unit for r in view.filter_rows(rows, query="184")] == ["CT-184"]
    assert [r.unit for r in view.filter_rows(rows, query="ct_184")] == ["CT-184"]            # either separator
    assert [r.unit for r in view.filter_rows(rows, kpi="con_accion")] == ["CT-184"]
    assert [r.unit for r in view.filter_rows(rows, kpi="no")] == ["EXC-3"]
    assert {r.unit for r in view.filter_rows(rows, kpi="sin_respuesta")} == {"BULL-27", "MOT-12"}


def test_restricting_to_one_source_rebuilds_the_units_from_that_source(admin, seeded):
    review = model.get_review("emin")
    only_fleet = view.restrict_source(review, "fleet_history")
    assert [r.unit for r in only_fleet.rows] == ["BULL-27"] and only_fleet.summary["units"] == 1
    only_alerts = view.restrict_source(review, "alerts")
    ct = only_alerts.row("CT-184")
    assert ct.total == 2 and ct.status == "con_accion"
    assert view.restrict(review, None, "anormal").summary["units"] == 2


def test_previous_and_next_follow_the_list_order(admin, seeded):
    rows = model.get_review("emin").rows
    assert view.neighbours(rows, "CT-184") == {"prev": None, "next": "EXC-3", "position": 1, "total": 4}
    assert view.neighbours(rows, "MOT-12")["next"] is None
    assert view.neighbours(rows, "NOPE")["position"] == 0
    ct = model.get_review("emin").row("CT-184")
    assert view.item_neighbours(ct, ct.items[0].item_id)["prev"] is None


def test_review_dates_and_cutoffs():
    today = datetime.now(model.LOCAL_TZ).date()
    assert view.cutoff_for("today") is None and view.cutoff_for(today.isoformat()) is None
    past = view.cutoff_for((today - timedelta(days=5)).isoformat())
    local = past.astimezone(model.LOCAL_TZ)               # the end of that Santiago calendar day (stored as a UTC instant)
    assert (local.date(), local.hour, local.minute) == (today - timedelta(days=5), 23, 59)
    days = [today - timedelta(days=2), today - timedelta(days=9)]
    assert view.previous_review_date(days, None) == days[0]
    assert view.previous_review_date(days, days[0]) == days[1]
    assert view.previous_review_date(days, days[1]) is None


# --------------------------------------------------------------------------- layout and renderers


def test_the_layout_has_every_static_id_once():
    layout = tab.create_layout()
    ids = [n.id for n in _walk(layout) if isinstance(getattr(n, "id", None), str)]
    assert len(ids) == len(set(ids))
    for name in ("search", "search_side", "cls", "source", "answer", "action", "result", "responsible", "followup", "real", "clarity",
                 "improve", "save", "cancel", "nav_store", "filters_store", "refresh_store", "operator_input", "download", "toast"):
        assert tab.IDS[name] in ids, name
    assert "fu-source-status" in ids                              # the Fuentes de Datos slot
    assert "modo local" in _text(layout).casefold() or "Modo local" in _text(layout)   # dev machine: the local-mode notice


def test_no_click_target_id_repeats_on_a_page_that_shows_every_screen(admin, seeded):
    review = model.get_review("emin")
    row = review.row("CT-184")
    item = row.items[0]
    s1 = tab.render_screen1(review, dict(tab.DEFAULT_FILTERS), [])
    left = tab.render_left(review, review.rows, "CT-184", None)
    nb = view.neighbours(review.rows, "CT-184")
    pieces = [s1["kpis"], s1["cards"], left["list"], tab.render_unit_head(row, nb), tab._system_chips(row, "all"),
              tab._item_chips(row, "all", item.item_id), tab.render_overview(row), tab.render_item_detail(review, row, item)]
    ids = [i for piece in pieces for i in _ids(html.Div(piece))]
    assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1][:4]
    assert all(n.id["target"].isascii() for piece in pieces for n in _walk(html.Div(piece))
               if isinstance(getattr(n, "id", None), dict))


def test_screen_one_tiles_add_up_and_the_cards_follow_the_review_order(admin, seeded):
    review = model.get_review("emin")
    out = tab.render_screen1(review, dict(tab.DEFAULT_FILTERS), ["SIN-1", "SIN-2"])
    text = _text(html.Div(out["kpis"]))
    assert "2 de 5" in text and "Anormal 2" in text
    assert [n.id["target"] for n in out["cards"]] == [id_text(u) for u in ("CT-184", "EXC-3", "BULL-27", "MOT-12")]
    assert "Sin alertas · 2 unidades" in _text(out["empty"])
    filtered = tab.render_screen1(review, {**tab.DEFAULT_FILTERS, "kpi": "sin_respuesta"}, ["SIN-1"])
    assert len(filtered["cards"]) == 2 and filtered["empty"] is None        # a tile filter hides the "Sin alertas" block
    assert summary_matches(review.summary)


def summary_matches(summary):
    return sum(summary["status"].values()) == summary["units"]


def test_the_alert_table_links_each_row_to_the_alerts_page_and_says_how_it_was_sent(admin, seeded):
    review = model.get_review("emin")
    row = review.row("CT-184")
    motor = next(i for i in row.items if i.system == "Motor")
    detail = tab.render_item_detail(review, row, motor)
    links = [n.href for n in _walk(detail) if isinstance(n, dcc.Link)]
    assert sorted(h.split("alert=")[1] for h in links) == ["A1", "A2"]
    assert "Correo" in _text(detail) and "Plataforma" in _text(detail)


def test_new_evidence_shows_the_badge_and_a_saved_response_clears_it(admin, seeded):
    row = model.get_review("emin").row("CT-184")
    motor = next(i for i in row.items if i.system == "Motor")
    assert motor.new_evidence == 2                                 # both alerts are newer than what the response had seen
    assert "2 nuevas" in _text(tab._item_chips(row, "all", None))
    _event(model.EVENT_RESPONSE, motor.item_id, NOW, answer="si", unit="CT-184", actor_role="coddi", actor_user_id="admin",
           evidence_seen_at=store.iso(NOW))
    model.clear_cache()
    assert next(i for i in model.get_review("emin").row("CT-184").items if i.system == "Motor").new_evidence == 0


def test_the_unit_overview_consolidates_the_items(admin, seeded):
    row = model.get_review("emin").row("CT-184")
    text = _text(tab.render_overview(row))
    assert "Con acción" in text and "1 alerta sin respuesta" in text
    assert "Taller" not in text and "Planificación" in text and "Seleccione una alerta" in text


def test_the_summary_numbers_agree_with_the_review_and_deltas_use_the_comparison(admin, seeded):
    today = datetime.now(model.LOCAL_TZ).date()
    current = view.load_review("emin", "today")
    before = view.load_review("emin", (today - timedelta(days=6)).isoformat())      # before every response
    out = tab.render_summary(current, before, "04/12")
    text = _text(html.Div(out["kpis"]))
    assert "+1" in text and "vs 04/12" in text                                       # Con acción went 0 -> 1
    assert current.summary["status"]["con_accion"] == 1 and before.summary["status"]["con_accion"] == 0
    assert str(len(current.rows)) in _text(out["table"]) or "Mostrando 4 de 4" in _text(out["table"])
    assert model.deltas(current.summary, None) == {}


# --------------------------------------------------------------------------- callbacks


def _nav_fire(action, target, nav=None, filters=None, clicks=1):
    prop = '{"action":"%s","target":"%s","type":"fu-nav"}.n_clicks' % (action, id_text(target))
    return _fire(cb._navigate, prop, clicks, [clicks], nav or dict(tab.DEFAULT_NAV), filters or dict(tab.DEFAULT_FILTERS))


def test_navigation_buttons_move_between_the_screens():
    assert _nav_fire("card", "CT-184")[0] == {"unit": "CT-184", "item": None, "system": "all"}
    with_unit = {"unit": "CT-184", "item": None, "system": "all"}
    assert _nav_fire("item", "abc", with_unit)[0]["item"] == "abc"
    assert _nav_fire("overview", "", {**with_unit, "item": "abc"})[0]["item"] is None
    assert _nav_fire("close", "", {**with_unit, "item": "abc"})[0] == tab.DEFAULT_NAV
    assert _nav_fire("system", "Motor", {**with_unit, "item": "abc"})[0] == {"unit": "CT-184", "item": None, "system": "Motor"}
    nav, filters = _nav_fire("kpi", "sin_respuesta")
    assert filters["kpi"] == "sin_respuesta"
    assert _nav_fire("kpi", "sin_respuesta", filters=filters)[1]["kpi"] is None            # the second click clears it


def test_a_freshly_rendered_button_does_not_navigate_and_a_disabled_end_does_nothing():
    with pytest.raises(dash.exceptions.PreventUpdate):
        _nav_fire("card", "CT-184", clicks=0)
    with pytest.raises(dash.exceptions.PreventUpdate):
        _nav_fire("unit-next", "-")


def test_the_form_is_filled_from_the_latest_response_and_each_fill_issues_a_new_event_id(admin, seeded):
    row = model.get_review("emin").row("CT-184")
    motor = next(i for i in row.items if i.system == "Motor")
    nav = {"unit": "CT-184", "item": motor.item_id, "system": "all"}
    out = _fire(cb._prefill_form.__wrapped__ if hasattr(cb._prefill_form, "__wrapped__") else cb._prefill_form,
                f"{tab.IDS['cancel']}.n_clicks", 1, nav, 1, 0, None, "EMIN", admin, None, "0")
    answer, action, result, responsible, followup, real, clarity, improve, event, version, error = out
    assert (answer, action, responsible, followup, real, clarity) == ("si", "Cambio de motor", "Planificación", "en_seguimiento", "si", "claro")
    assert event["item_id"] == motor.item_id and event["seen"] and version == "1" and error == ""
    other = _fire(cb._prefill_form, f"{tab.IDS['cancel']}.n_clicks", 1, nav, 2, 0, None, "EMIN", admin, event, "1")
    assert other[8]["event_id"] != event["event_id"]
    # an item without a response starts empty
    frenos = next(i for i in row.items if i.system == "Frenos")
    blank = _fire(cb._prefill_form, f"{tab.IDS['cancel']}.n_clicks", 1, {**nav, "item": frenos.item_id}, 1, 0, None, "EMIN", admin, None, "0")
    assert blank[0] is None and blank[1] == "" and blank[4] == tab.FOLLOWUP_NONE
    # a system chip that keeps the same item must not wipe what the user is typing
    with pytest.raises(dash.exceptions.PreventUpdate):
        _fire(cb._prefill_form, f"{tab.IDS['nav_store']}.data", nav, nav, 1, 0, None, "EMIN", admin, event, "1")


def _save(user_data, nav, event, *, answer="si", action="Revisión de pastillas", client="EMIN", filters=None, operator="Ana",
          refresh=0, **extra):
    fields = dict(result="", responsible="Taller", followup=tab.FOLLOWUP_NONE, real="parcial", clarity="claro", improve="")
    fields.update(extra)
    return _fire(cb._save_response, f"{tab.IDS['save']}.n_clicks", 1, 1, client, user_data, nav,
                 filters or dict(tab.DEFAULT_FILTERS), event, operator, answer, action, fields["result"], fields["responsible"],
                 fields["followup"], fields["real"], fields["clarity"], fields["improve"], refresh)


def _frenos(admin):
    row = model.get_review("emin").row("CT-184")
    item = next(i for i in row.items if i.system == "Frenos")
    return item, {"unit": "CT-184", "item": item.item_id, "system": "all"}, {"event_id": "11111111-aaaa-bbbb-cccc-000000000001",
                                                                             "item_id": item.item_id, "seen": store.iso(_at(2))}


def _responses(world, item_id):
    return [e for e in store.load_events("emin") if e["event_type"] == model.EVENT_RESPONSE and e["item_id"] == item_id]


def test_saving_writes_one_event_with_the_server_side_actor_and_updates_the_review(admin, seeded, world):
    item, nav, event = _frenos(admin)
    opened, message, klass, _, error, refresh, nav_refresh = _save(admin, nav, event)
    assert opened and "guardada" in message and klass.endswith("success") and error == "" and refresh == 1 and nav_refresh
    assert "local" in message                                       # a development machine: saved, but visibly not synced
    saved = _responses(world, item.item_id)
    assert len(saved) == 1
    got = saved[0]
    assert (got["answer"], got["actor_role"], got["actor_user_id"], got["operator_name"], got["unit"]) == ("si", "coddi", "admin", "Ana", "CT-184")
    assert got["event_id"] == event["event_id"] and got["evidence_seen_at"] == event["seen"]
    assert got["quality_real_condition"] == "parcial" and got["followup_status"] == ""
    after = model.get_review("emin")
    assert next(i for i in after.row("CT-184").items if i.system == "Frenos").answer == "si"
    assert after.row("CT-184").status == "con_accion" and after.summary["items_answered"] == 3


def test_a_client_user_saves_as_client_and_cannot_choose_the_role(app, seeded, world):
    context = _as(app, "emin_user")
    try:
        user = {"username": "emin_user", "role": "coddi", "actor_role": "coddi"}       # whatever the page claims
        item, nav, event = _frenos(user)
        _save(user, nav, event)
        assert _responses(world, item.item_id)[0]["actor_role"] == "client"
        assert _responses(world, item.item_id)[0]["actor_user_id"] == "emin_user"
    finally:
        context.pop()


def test_double_submit_with_the_same_event_id_creates_one_event(admin, seeded, world):
    item, nav, event = _frenos(admin)
    _save(admin, nav, event)
    again = _save(admin, nav, event)
    assert again[0] and "guardada" in again[1]
    assert len(_responses(world, item.item_id)) == 1
    # same content again with a NEW id a moment later (a double click that slipped past the disabled button)
    third = _save(admin, nav, {**event, "event_id": "22222222-aaaa-bbbb-cccc-000000000002"})
    assert third[0] and len(_responses(world, item.item_id)) == 1


def test_save_without_an_answer_or_with_too_much_text_is_refused_and_keeps_the_form(admin, seeded, world):
    item, nav, event = _frenos(admin)
    no_answer = _save(admin, nav, event, answer=None)
    assert no_answer[2].endswith("danger") and "acción" in no_answer[4] and no_answer[5] is dash.no_update
    too_long = _save(admin, nav, event, action="x" * 2001)
    assert too_long[2].endswith("danger") and "2000" in too_long[4]
    assert _save(admin, nav, event, real="quizás")[2].endswith("danger")
    assert _responses(world, item.item_id) == []


def test_a_failed_s3_write_reports_an_error_and_saves_nothing(admin, seeded, world, monkeypatch):
    monkeypatch.setattr(store, "storage_mode", lambda: "s3")
    monkeypatch.setattr(store, "_default_s3_client", lambda region: (_ for _ in ()).throw(RuntimeError("no network s3://bucket")))
    item, nav, event = _frenos(admin)
    opened, message, klass, _, error, refresh, nav_refresh = _save(admin, nav, event)
    assert opened and klass.endswith("danger") and "No se pudo guardar" in message and error == message
    assert "bucket" not in message and refresh is dash.no_update           # the form (and its content) stays as it is
    assert _responses(world, item.item_id) == []                              # and no mirror file was written either
    assert not [p for p in world.rglob("*.json") if "response" in p.read_text(encoding="utf-8") and item.item_id in p.read_text(encoding="utf-8")]


def test_a_unit_the_viewer_cannot_see_cannot_be_saved_to(admin, seeded, world, monkeypatch):
    item, nav, event = _frenos(admin)
    from src.data import unit_filter

    real = unit_filter.is_unit_visible
    monkeypatch.setattr(unit_filter, "is_unit_visible", lambda client, unit, *a, **k: unit != "CT-184" and real(client, unit, *a, **k))
    model.clear_cache()
    result = _save(admin, nav, event)
    assert result[2].endswith("danger") and _responses(world, item.item_id) == []


def test_saving_for_another_client_is_refused(app, seeded, world):
    context = _as(app, "emin_user")
    try:
        user = {"username": "emin_user"}
        item, nav, event = _frenos(user)
        result = _save(user, nav, event, client="CDA")
        assert result[2].endswith("danger") and _responses(world, item.item_id) == []
    finally:
        context.pop()


# --------------------------------------------------------------------------- badge and mail hook


def test_the_sidebar_badge_counts_units_with_pending_items_and_hides_at_zero(admin, seeded, monkeypatch):
    from dashboard import layout

    assert layout._followup_pending_count("EMIN") == 3              # CT-184 (Frenos), BULL-27, MOT-12; EXC-3 is answered
    assert layout._followup_pending_count("") is None
    from src.data import unit_filter

    monkeypatch.setattr(unit_filter, "is_unit_visible", lambda client, unit, *a, **k: False)
    model.clear_cache()
    assert layout._followup_pending_count("EMIN") is None          # nothing the viewer may see -> no badge


def test_an_email_that_went_out_is_logged_without_addresses_and_a_log_failure_never_fails_it(world, monkeypatch):
    from src.mailing import service
    from src.mailing.alert_stats import AlertRecord
    from src.mailing.alert_summary import followup_items

    assert {f.name for f in AlertRecord.__dataclass_fields__.values()} >= {"alert_id"}
    content = type("Content", (), {"meta": {"followup_items": [{"unit": "CT-184", "alert_ids": ["A1"]}],
                                            "period_start": "2026-12-03", "period_end": "2026-12-09"}})()
    service._record_followup("emin", service.TRIGGER_SCHEDULED, content)
    logged = store.load_deliveries("emin")
    assert len(logged) == 1 and logged[0]["items"] == [{"unit": "CT-184", "alert_ids": ["A1"]}]
    assert "@" not in str(logged[0]) and logged[0]["kind"] == "scheduled"
    monkeypatch.setattr(store, "record_delivery", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk gone")))
    service._record_followup("emin", service.TRIGGER_MANUAL, content)          # must not raise
    service._record_followup("emin", service.TRIGGER_MANUAL, None)
    assert followup_items([]) == []


# --------------------------------------------------------------------------- Excel


def _sheet_rows(workbook, name):
    return [list(r) for r in workbook[name].iter_rows(values_only=True) if any(c is not None for c in r)]


def test_the_excel_has_a_sheet_per_classification_the_sheet_columns_and_formula_kpis(admin, seeded):
    content, filename = export.build_workbook("emin", "today", None, "all", "all")
    assert filename == f"resumen_alertas_retroalimentacion_emin_{datetime.now(model.LOCAL_TZ):%Y%m%d}.xlsx"
    book = load_workbook(io.BytesIO(content))
    assert book.sheetnames == ["Anormal", "Alerta", "Guía sesión"]
    rows = _sheet_rows(book, "Anormal")
    header = next(r for r in rows if r[0] == "Unidad")
    assert header[1:3] == ["Estado", "Informada al cliente"] and header[3].startswith("Esta semana (informe ")
    assert header[4] == "Reunión anterior" and header[5:] == [
        "¿Acción tomada?", "Acción concreta realizada", "Retroalimentación del cliente", "Beneficios", "¿Qué debemos mejorar?",
        "Estado seguimiento", "Responsable"]
    table = rows[rows.index(header) + 1:]
    assert [r[0] for r in table] == ["CT-184", "EXC-3"]
    ct, exc = table
    assert ct[5] == "Sí" and "Cambio de motor" in ct[6] and ct[8] is None and ct[10] == "En seguimiento"
    assert exc[5] == "No" and "Indicar umbral" in exc[9] and "Precisión: Parcial; Claridad: Confuso" in exc[9]
    kpi_formulas = [c for c in rows[3] if c]
    assert kpi_formulas[0] == "=COUNTA($A$10:$A$11)" and kpi_formulas[1].startswith("=COUNTIF($C$10:$C$11")
    assert all(f.startswith("=") for f in kpi_formulas)
    assert _sheet_rows(book, "Alerta")[5][0] == "BULL-27"


def test_the_excel_honours_the_filters_the_comparison_and_the_viewers_units(admin, seeded, monkeypatch):
    previous = (datetime.now(model.LOCAL_TZ).date() - timedelta(days=5)).isoformat()
    book = load_workbook(io.BytesIO(export.build_workbook("emin", "today", previous, "anormal", "alerts")[0]))
    assert book.sheetnames == ["Anormal", "Guía sesión"]
    header = next(r for r in _sheet_rows(book, "Anormal") if r[0] == "Unidad")
    assert header[4] == f"Reunión anterior ({datetime.fromisoformat(previous):%d/%m})"
    from src.data import unit_filter

    monkeypatch.setattr(unit_filter, "is_unit_visible", lambda client, unit, *a, **k: unit != "EXC-3")
    model.clear_cache()
    rows = _sheet_rows(load_workbook(io.BytesIO(export.build_workbook("emin", "today")[0])), "Anormal")
    assert [r[0] for r in rows if r[0] in ("CT-184", "EXC-3")] == ["CT-184"]       # a hidden unit is not in the file


def test_the_session_guide_sheet_takes_its_content_from_the_owners_file_when_it_exists(admin, seeded, tmp_path, monkeypatch):
    guide = tmp_path / "guide.yaml"
    guide.write_text("title: Guía sesión\nrows:\n  - [Paso 1, Revisar las unidades]\n  - [Paso 2, Registrar la respuesta]\n", encoding="utf-8")
    monkeypatch.setattr(export, "GUIDE_PATH", guide)
    book = load_workbook(io.BytesIO(export.build_workbook("emin")[0]))
    assert _sheet_rows(book, "Guía sesión")[1:] == [["Paso 1", "Revisar las unidades"], ["Paso 2", "Registrar la respuesta"]]

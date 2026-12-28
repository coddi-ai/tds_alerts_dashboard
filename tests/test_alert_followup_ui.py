"""Seguimiento de alertas: the page (layout, renderers), its callbacks (navigation, form, save, quick and bulk answers), the Excel and
the access rules, as redrawn by the UI v2 spec (unit status from Histórico de flota, meeting scope, one table per unit, master-detail).

The store, the read model and the job are covered by ``test_alert_followup_data.py``; the v2 data rules (configuration, unit status,
freshness) by ``test_alert_followup_v2.py``. Here everything runs over a temp data root with the real callbacks called as Dash would call
them (callback context set by hand, a Flask request with a session user).
"""

from __future__ import annotations

import dataclasses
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
from src.data import alert_followup_unit_status as unit_status
from src.data import alert_followup_view as view
from src.data.unit_ids import unit_key
from src.utils.dash_ids import id_text

NOW = datetime.now(timezone.utc).replace(microsecond=0)

# The unit status each unit has in this world (Histórico de flota). OLD-1 and the units added by a test have none: "Sin estado".
STATUSES = {"CT-184": "anormal", "EXC-3": "anormal", "BULL-27": "alerta", "MOT-12": "normal"}


def _at(days_ago, hour=12):
    return (NOW - timedelta(days=days_ago)).replace(hour=hour, minute=10, second=0)


# --------------------------------------------------------------------------- a small world


def fake_statuses(extra=None):
    mapping = {**STATUSES, **(extra or {})}
    return unit_status.UnitStatuses("fleet_history", {unit_key(u): s for u, s in mapping.items()}, "2026-W51", True)


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("ALERT_FOLLOWUP_SYNC_S3", raising=False)
    monkeypatch.setenv("DEPLOY_STATUS", "development")
    monkeypatch.setattr(unit_status, "load_unit_statuses", lambda client: fake_statuses())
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


def _alert_refs(*ids, days_ago=2, variable="['Temp. aceite freno']", detail="Temperatura sobre el rango durante 12 min"):
    return [{"alert_id": i, "ts": store.iso(_at(days_ago)), "trigger": "Telemetria", "variable": variable, "sistema": "x",
             "subsistema": "y", "componente": "z", "detail": detail} for i in ids]


@pytest.fixture
def seeded(world):
    ids = {
        "ct_motor": _detect("CT-184", "alerts", "Motor", "anormal", _alert_refs("A1", "A2")),
        "ct_frenos": _detect("CT-184", "alerts", "Frenos", "alerta", _alert_refs("A3")),
        "mot": _detect("MOT-12", "alerts", "Motor", "alerta", _alert_refs("B1")),
        "exc": _detect("EXC-3", "alerts", "Hidráulico", "anormal", _alert_refs("C1")),
        "bull": _detect("BULL-27", "fleet_history", "Eléctrico", "alerta",
                        [{"week": "2026-W50", "finding_id": 3, "level": "critical", "ts": store.iso(_at(1)), "text": "Arnés"}]),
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


@pytest.fixture
def quiet(seeded):
    """A unit whose only alerta is older than the last review: pending, but no novedad."""
    return _detect("OLD-1", "alerts", "Motor", "alerta", _alert_refs("Z1", days_ago=12), when=_at(12))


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
    if isinstance(node, (list, tuple)):
        for part in node:
            yield from _walk(part)
        return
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


def _ref():
    return model.client_reference("emin")


def _item(row, system):
    return next(i for i in row.items if i.system == system)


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


# --------------------------------------------------------------------------- unit status, order, scope


def test_units_are_ordered_by_status_then_pending_alertas_then_id(admin, seeded):
    rows = model.get_review("emin").rows
    assert [(r.unit, r.classification) for r in rows] == [("CT-184", "anormal"), ("EXC-3", "anormal"), ("BULL-27", "alerta"), ("MOT-12", "normal")]
    assert [r.pending for r in rows[:2]] == [1, 0]               # tie on Anormal: the unit with more pending alertas first


def test_a_unit_without_a_status_is_listed_last_as_sin_estado_and_is_never_hidden(admin, quiet):
    rows = model.get_review("emin").rows
    assert rows[-1].unit == "OLD-1" and rows[-1].classification == unit_status.NO_STATUS
    assert "Sin estado" in _text(tab.class_pill(rows[-1].classification))
    assert [r.unit for r in view.filter_rows(rows, classification="normal")] == ["MOT-12"]       # "Estado: Normal"


def test_ties_are_broken_by_natural_unit_order_ignoring_case(admin, world, monkeypatch):
    for unit in ("ct-10", "CT-9", "BULL-035", "BULL-034"):
        _detect(unit, "alerts", "Motor", "alerta", _alert_refs(f"X-{unit}"))
    monkeypatch.setattr(unit_status, "load_unit_statuses",
                        lambda client: fake_statuses({u: "alerta" for u in ("ct-10", "CT-9", "BULL-035", "BULL-034")}))
    assert [r.unit for r in model.get_review("emin").rows] == ["BULL-034", "BULL-035", "CT-9", "ct-10"]


def test_the_status_filter_search_and_kpi_tiles(admin, seeded):
    rows = model.get_review("emin").rows
    assert [r.unit for r in view.filter_rows(rows, classification="alerta")] == ["BULL-27"]
    assert [r.unit for r in view.filter_rows(rows, query="ct 184")] == []                    # not a fragment of an id
    assert [r.unit for r in view.filter_rows(rows, query="184")] == ["CT-184"]
    assert [r.unit for r in view.filter_rows(rows, query="ct_184")] == ["CT-184"]            # either separator
    assert [r.unit for r in view.filter_rows(rows, kpi="con_accion")] == ["CT-184"]
    assert [r.unit for r in view.filter_rows(rows, kpi="no")] == ["EXC-3"]
    assert {r.unit for r in view.filter_rows(rows, kpi="sin_respuesta")} == {"BULL-27", "MOT-12"}


def test_restricting_to_one_source_keeps_the_unit_status_and_rebuilds_the_units(admin, seeded):
    review = model.get_review("emin")
    only_fleet = view.restrict_source(review, "fleet_history")
    assert [r.unit for r in only_fleet.rows] == ["BULL-27"] and only_fleet.rows[0].classification == "alerta"
    only_alerts = view.restrict_source(review, "alerts")
    ct = only_alerts.row("CT-184")
    assert ct.total == 3 and ct.status == "con_accion" and ct.classification == "anormal"
    assert view.restrict(review, None, "anormal").summary["units"] == 2


def test_the_system_filter_limits_the_units_and_the_alertas_inside_them(admin, seeded):
    review = model.get_review("emin")
    assert view.systems_in(review) == ["Eléctrico", "Frenos", "Hidráulico", "Motor"]
    motor = view.restrict_system(review, "Motor")
    assert [r.unit for r in motor.rows] == ["CT-184", "MOT-12"] and motor.row("CT-184").total == 2
    assert view.restrict_system(review, "all") is review


def test_the_reference_day_is_the_last_day_before_today_with_a_response(admin, seeded):
    ref = _ref()
    assert ref.day == model.local_date(store.iso(_at(3))) == ref.since
    _event(model.EVENT_RESPONSE, _item(model.get_review("emin").row("BULL-27"), "Eléctrico").item_id, NOW, answer="no", unit="BULL-27",
           actor_role="coddi", actor_user_id="admin")             # a response saved TODAY (a meeting in progress) does not move it
    model.clear_cache()
    assert _ref() == ref


def test_without_any_response_everything_is_new_since_the_start_of_the_data(admin, world):
    _detect("CT-1", "alerts", "Motor", "alerta", _alert_refs("A1", days_ago=9))
    ref = _ref()
    assert ref.day is None and ref.since == model.local_date(store.iso(_at(9)))
    row = model.get_review("emin").row("CT-1")
    assert model.row_news(row, ref) == 1


def test_scope_counts_and_filters_use_novedades_and_pending(admin, quiet):
    review, ref = model.get_review("emin"), _ref()
    assert view.scope_counts(review.rows, ref) == {"news": 4, "pending": 4, "all": 5}
    assert "OLD-1" not in [r.unit for r in view.filter_rows(review.rows, scope="news", reference=ref)]
    assert "EXC-3" not in [r.unit for r in view.filter_rows(review.rows, scope="pending", reference=ref)]     # EXC-3 is answered
    assert len(view.filter_rows(review.rows, scope="all", reference=ref)) == 5
    assert model.news_units(review.rows, ref) == 4                      # the number of both badges


def test_alertas_of_a_unit_list_novedades_first_then_the_newest_detection(admin, quiet):
    _detect("CT-184", "alerts", "Dirección", "alerta", _alert_refs("D1", days_ago=11), when=_at(11))
    review, ref = model.get_review("emin"), _ref()
    row = review.row("CT-184")
    ordered = [i.system for i in view.ordered_items(row, ref)]
    assert ordered[-1] == "Dirección" and set(ordered[:2]) == {"Motor", "Frenos"}
    assert view.item_neighbours(row, view.ordered_items(row, ref)[0].item_id, ref)["prev"] is None


def test_next_pending_walks_the_unit_then_the_list_and_ends_when_nothing_is_pending(admin, seeded):
    review, ref = model.get_review("emin"), _ref()
    ct = review.row("CT-184")
    frenos, motor = _item(ct, "Frenos"), _item(ct, "Motor")
    assert view.next_pending(review.rows, "CT-184", motor.item_id, ref) == ("CT-184", frenos.item_id)        # same unit first
    nxt = view.next_pending(review.rows, "CT-184", frenos.item_id, ref)                                       # nothing else pending there
    assert nxt[0] == "BULL-27"                                                                                # next unit with pending, in list order
    exc = review.row("EXC-3")
    assert view.next_pending([exc], "EXC-3", exc.items[0].item_id, ref) is None                               # review complete


def test_previous_and_next_follow_the_list_order(admin, seeded):
    rows = model.get_review("emin").rows
    assert view.neighbours(rows, "CT-184") == {"prev": None, "next": "EXC-3", "position": 1, "total": 4}
    assert view.neighbours(rows, "MOT-12")["next"] is None
    assert view.neighbours(rows, "NOPE")["position"] == 0


def test_evidence_rows_say_what_fired_and_mark_what_is_new(admin, seeded):
    review, ref = model.get_review("emin"), _ref()
    motor = _item(review.row("CT-184"), "Motor")
    rows = view.evidence_rows(motor, review.index, True, ref)
    assert len(rows) == 1 and rows[0].alert_id in ("A1", "A2")              # one alerta = one detection
    assert rows[0].trigger.startswith("Telemetría · ") and rows[0].detail == "Temperatura sobre el rango durante 12 min"
    assert all(r.is_new for r in rows)
    marked = _item(review.row("CT-184"), "Motor")
    marked = dataclasses.replace(marked, evidence=[{**marked.evidence[0], "detail": "**DIAGNÓSTICO:**  Presión   baja"}])
    assert view.evidence_rows(marked, review.index, True, ref)[0].detail == "DIAGNÓSTICO: Presión baja"        # no Markdown marks, one space
    fleet = view.evidence_rows(_item(review.row("BULL-27"), "Eléctrico"), review.index, True, ref)[0]
    assert fleet.trigger == "Semana 50 · nivel Crítico" and fleet.detail == "Arnés" and fleet.alert_id is None


def test_the_systems_aliases_of_a_client_are_applied_to_the_label(admin, world, monkeypatch):
    import dataclasses

    from src.data import alert_followup_config as config

    cfg = config.client_config("emin")
    aliased = dataclasses.replace(cfg, system_aliases=(("motor", "Sistema de Motor"),))
    monkeypatch.setattr(config, "client_config", lambda client: aliased if str(client).lower() == "emin" else cfg)
    assert model.system_label("alerts", "Motor", "emin") == "Sistema de Motor" and model.system_label("alerts", "Frenos", "emin") == "Frenos"
    assert model.system_label("alerts", "Motor") == "Motor"                       # no client, no aliases


# --------------------------------------------------------------------------- layout and renderers


def test_the_layout_has_every_static_id_once():
    layout = tab.create_layout()
    ids = [n.id for n in _walk(layout) if isinstance(getattr(n, "id", None), str)]
    assert len(ids) == len(set(ids))
    for name in ("search", "search_side", "cls", "source", "system", "answer", "action", "result", "responsible", "followup", "real",
                 "clarity", "improve", "save", "save_next", "cancel", "apply_others", "nav_store", "filters_store", "refresh_store",
                 "operator_input", "download", "toast", "strip"):
        assert tab.IDS[name] in ids, name
    assert "Modo local" in _text(layout)                          # a development machine: the local-mode notice


def test_the_local_mode_notice_is_never_shown_in_production(monkeypatch):
    assert tab.is_local_banner_needed()                            # development + saves on this machine
    monkeypatch.setenv("DEPLOY_STATUS", "production")
    assert not tab.is_local_banner_needed()
    assert "Modo local" not in _text(tab.create_layout())


def test_no_click_target_id_repeats_on_a_page_that_shows_every_screen(admin, seeded):
    review, ref = model.get_review("emin"), _ref()
    row = review.row("CT-184")
    item = row.items[0]
    s1 = tab.render_screen1(review, dict(tab.DEFAULT_FILTERS), [], ref)
    nb = view.neighbours(review.rows, "CT-184")
    pieces = [s1["kpis"], s1["head"], s1["cards"], s1["empty"], tab.render_left_units(review.rows, "CT-184", ref, "news")["list"],
              tab.render_left_items(row, item.item_id, ref)["list"], tab.render_unit_head(row, nb, ref, "emin"),
              tab.render_unit_body(row, ref), tab.render_item_detail(review, row, item, ref), tab.render_bulk_head(row, ref)]
    ids = [i for piece in pieces for i in _ids(html.Div(piece))]
    assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1][:4]
    assert all(str(v).isascii() for piece in pieces for n in _walk(html.Div(piece)) if isinstance(getattr(n, "id", None), dict)
               for v in n.id.values())


def test_screen_one_tiles_add_up_and_the_cards_follow_the_review_order(admin, seeded):
    review, ref = model.get_review("emin"), _ref()
    out = tab.render_screen1(review, dict(tab.DEFAULT_FILTERS), ["SIN-1", "SIN-2"], ref)
    text = _text(html.Div(out["kpis"]))
    assert "3 de 6" in text and "Anormal 2" in text and "Alerta 1" in text and "Normal 1" in text
    assert "Con novedades" in text and "alertas nuevas desde el" in text
    assert [n.id["target"] for n in out["cards"]] == [id_text(u) for u in ("CT-184", "EXC-3", "BULL-27", "MOT-12")]
    assert "Sin alertas" in _text(out["empty"]) and "2 unidades" in _text(out["empty"])
    filtered = tab.render_screen1(review, {**tab.DEFAULT_FILTERS, "kpi": "sin_respuesta"}, ["SIN-1"], ref)
    assert len(filtered["cards"]) == 2 and not filtered["empty"]            # a tile filter hides the "Sin alertas" block
    assert sum(review.summary["status"].values()) == review.summary["units"]
    assert "Informadas" not in text                                        # EMIN does not show the "Informadas" tile


def test_the_default_scope_lists_units_with_novedades_and_a_collapsed_block_holds_the_quiet_ones(admin, quiet):
    review, ref = model.get_review("emin"), _ref()
    news = tab.render_screen1(review, dict(tab.DEFAULT_FILTERS), [], ref)
    assert "OLD-1" not in [n.id["target"] for n in news["cards"]] and len(news["cards"]) == 4
    block = _text(news["empty"])
    assert "Sin novedades desde el" in block and "pendientes de reuniones anteriores" in block and "OLD-1" in block
    head = html.Div(news["head"])
    assert [n.children for n in _walk(head) if getattr(n, "className", "") == "fu-scope__n"] == ["4", "4", "5"]
    assert all(word in _text(head) for word in ("Con novedades", "Pendientes", "Todas"))
    assert "Ordenadas por estado: Anormal, Alerta, Normal" in _text(head)
    pending = tab.render_screen1(review, {**tab.DEFAULT_FILTERS, "scope": "pending"}, [], ref)
    assert [n.id["target"] for n in pending["cards"]][-1] == id_text("OLD-1") and "Sin novedades" not in _text(pending["empty"])
    everything = tab.render_screen1(review, {**tab.DEFAULT_FILTERS, "scope": "all"}, [], ref)
    assert len(everything["cards"]) == 5


def test_an_empty_scope_says_why_and_how_to_see_the_rest(admin, world):
    _detect("OLD-2", "alerts", "Motor", "alerta", _alert_refs("Y1", days_ago=12), when=_at(12))
    _event(model.EVENT_RESPONSE, model.item_id_for("emin", "OLD-2", "alerts", "Motor"), _at(5), answer="no", unit="OLD-2",
           actor_role="coddi", actor_user_id="admin")
    review, ref = model.get_review("emin"), _ref()
    out = tab.render_screen1(review, dict(tab.DEFAULT_FILTERS), [], ref)
    assert "No hay unidades con novedades" in _text(out["cards"]) and "Pendientes" in _text(out["cards"])


def test_cards_show_progress_novedades_and_the_follow_up_chip_only_when_there_are_responses(admin, seeded):
    review, ref = model.get_review("emin"), _ref()
    ct = _text(tab.unit_card(review.row("CT-184"), ref))
    assert "3 alertas · 2 respondidas" in ct and "3 nuevas" in ct and "Alertas sin respuesta · 1" in ct and "Con acción" in ct and "Anormal" in ct
    bull = _text(tab.unit_card(review.row("BULL-27"), ref))
    assert "Sin respuesta" not in bull and "nformada" not in bull and "1 nueva" in bull and "Alerta" in bull
    card = tab.unit_card(review.row("EXC-3"), ref)
    assert "fu-unitcard--anormal" in card.className


def test_the_answer_no_reads_sin_accion_as_a_status_and_no_as_an_answer(admin, seeded):
    assert tab.status_label("no") == "Sin acción" and tab.answer_label("no") == "No"
    tiles = _text(html.Div(tab.render_screen1(model.get_review("emin"), dict(tab.DEFAULT_FILTERS), [], _ref())["kpis"]))
    assert "Sin acción" in tiles


def _pending_lines(card):
    return [_text(n) for n in _walk(card) if getattr(n, "className", "") == "fu-card__pending-row"]


def _refs_on(prefix, *days, variable="Presión de aceite"):
    return [ref for d in sorted(days, reverse=True) for ref in _alert_refs(f"{prefix}{d}", days_ago=d, variable=f"['{variable}']")]


def _ids_in(items):
    return [view.headline(i).alert_id for i in items]


def _answer_event(item_id, when, answer="si", **fields):
    return _event(model.EVENT_RESPONSE, item_id, when, answer=answer, unit="CARD-1", actor_role="coddi", actor_user_id="admin", **fields)


def test_a_unit_lists_its_alertas_by_date_and_not_by_system(admin, world):
    motor = _detect("CARD-1", "alerts", "Motor", "alerta", _refs_on("M", 1, 3, 5), when=_at(5))
    _detect("CARD-1", "alerts", "Frenos", "alerta", _refs_on("F", 2, 4, 6), when=_at(6))
    ref, row = _ref(), model.get_review("emin").row("CARD-1")
    assert _ids_in(view.ordered_items(row, ref)) == ["M1", "F2", "M3", "F4", "M5", "F6"]                     # systems interleaved
    card = tab.unit_card(row, ref)
    assert len(_pending_lines(card)) == view.CARD_ALERTS_SHOWN
    assert "Alertas sin respuesta · 6" in _text(card) and "+1 más" in _text(card) and "6 alertas · 0 respondidas" in _text(card)

    m3 = next(i for i in row.items if view.headline(i).alert_id == "M3")
    _answer_event(motor, _at(0), "no", detection_ids=[m3.detection_id])
    row = model.get_review("emin").row("CARD-1")
    assert _ids_in(view.pending_items(row)) == ["M1", "F2", "F4", "M5", "F6"]              # only that detection, not its system
    assert (row.answered, row.pending) == (1, 5)
    for item in list(row.items):
        _answer_event(item.parent_id, _at(0), detection_ids=[item.detection_id])
    card = tab.unit_card(model.get_review("emin").row("CARD-1"), ref)
    assert not _pending_lines(card) and "Todas las alertas tienen respuesta" in _text(card)


def test_a_response_saved_by_system_counts_for_the_detections_it_had_seen(admin, world):
    motor = _detect("CARD-1", "alerts", "Motor", "alerta", _refs_on("M", 6, 8), when=_at(6, hour=13))
    _answer_event(motor, _at(5), "si", action_taken="Cambio de filtro")                    # no detection_ids: the format of before
    later = _refs_on("N", 2)
    _event(model.EVENT_EVIDENCE, motor, _at(2, hour=13), evidence=later, evidence_at=later[-1]["ts"])
    row = model.get_review("emin").row("CARD-1")
    assert _ids_in(view.pending_items(row)) == ["N2"] and row.answered == 2
    assert model.unit_texts(row)["action"] == "Cambio de filtro"                           # one text, not one per detection
    assert len(model.unit_history(row)) == 1


def test_detections_closed_by_a_resolution_do_not_come_back_as_pending(admin, world):
    motor = _detect("CARD-1", "alerts", "Motor", "alerta", _refs_on("M", 8, 9), when=_at(8, hour=13))
    _event(model.EVENT_RESOLVED, motor, _at(5))
    assert model.get_review("emin").row("CARD-1") is None
    again = _refs_on("N", 1)
    _event(model.EVENT_REOPENED, motor, _at(1, hour=13), evidence=again, evidence_at=again[-1]["ts"])
    assert _ids_in(model.get_review("emin").row("CARD-1").items) == ["N1"]


def test_answering_all_writes_one_event_per_system_that_names_every_detection(admin, world):
    _detect("CARD-1", "alerts", "Motor", "alerta", _refs_on("M", 1, 3, 5), when=_at(5))
    _detect("CARD-1", "alerts", "Frenos", "alerta", _refs_on("F", 2, 4), when=_at(4))
    row = model.get_review("emin").row("CARD-1")
    event = {"event_id": "77777777-aaaa-bbbb-cccc-000000000007", "batch": True, "unit": "CARD-1",
             "item_ids": [i.item_id for i in row.items], "client": "emin"}
    result = _save(admin, {**tab.DEFAULT_NAV, "unit": "CARD-1", "bulk": True}, event, answer="no", action="")
    assert result[2].endswith("success") and "5 alertas" in result[1]
    written = [e for e in store.load_events("emin") if e["event_type"] == model.EVENT_RESPONSE]
    assert sorted(len(e["detection_ids"]) for e in written) == [2, 3]
    assert model.get_review("emin").row("CARD-1").pending == 0


def test_no_informada_is_only_an_exception_for_clients_that_show_it(admin, seeded):
    review, ref = model.get_review("emin"), _ref()
    row = review.row("MOT-12")
    assert "nformada" not in _text(tab.unit_card(row, ref, show_informed=False))
    uninformed = [r for r in review.rows if not r.informed]
    if uninformed:
        assert "No informada" in _text(tab.unit_card(uninformed[0], ref, show_informed=True))
    assert "Informadas" in _text(html.Div(tab.render_screen1(review, dict(tab.DEFAULT_FILTERS), [], ref, show_informed=True)["kpis"]))


def test_the_unit_screen_lists_each_alerta_once_with_quick_answers_only_while_pending(admin, seeded):
    row, ref = model.get_review("emin").row("CT-184"), _ref()
    body = tab.render_unit_body(row, ref)
    table = next(n for n in _walk(body) if getattr(n, "className", "") == "fu-table fu-table--alerts")
    table_rows = [n for n in _walk(table) if isinstance(n, html.Tr)][1:]                    # without the header
    assert len(table_rows) == row.total == 3
    quick = [n.id for n in _walk(body) if isinstance(getattr(n, "id", None), dict) and n.id.get("type") == tab.QUICK_TYPE]
    assert len(quick) == 3 and {q["answer"] for q in quick} == {"si", "en_evaluacion", "no"}         # only Frenos is pending
    text = _text(body)
    assert "3 alertas · 1 pendiente" in text and "Con acción" in text and "Abrir" in text and "Resumen de la unidad" in text
    assert "Responder los" not in text                                                       # one pending: nothing to answer "at once"


def test_the_bulk_button_appears_with_two_or_more_pending_alertas_and_names_how_many(admin, seeded):
    _detect("CT-184", "alerts", "Dirección", "alerta", _alert_refs("D1"))
    row, ref = model.get_review("emin").row("CT-184"), _ref()
    assert "Responder los 2 pendientes a la vez" in _text(tab.render_unit_body(row, ref))
    assert "2 alertas pendientes de CT-184" in _text(tab.render_bulk_head(row, ref))


def test_the_unit_summary_exists_only_once_the_unit_has_a_response_and_has_no_empty_rows(admin, seeded):
    review = model.get_review("emin")
    assert tab.render_unit_summary(review.row("BULL-27")) is None
    text = _text(tab.render_unit_summary(review.row("CT-184")))
    assert "Planificación" in text and "En seguimiento" in text and "Última respuesta" in text and "Ver historial" in text
    exc = _text(tab.render_unit_summary(review.row("EXC-3")))
    assert "Responsable" not in exc and "Seguimiento" not in exc                              # nothing saved there: no empty rows


def test_the_unit_header_says_where_the_status_comes_from_and_how_many_have_novedades(admin, seeded):
    review, ref = model.get_review("emin"), _ref()
    row = review.row("CT-184")
    text = _text(tab.render_unit_head(row, view.neighbours(review.rows, "CT-184"), ref, "emin"))
    assert "Anterior" in text and "Siguiente" in text and "Cerrar" in text and "1 / 4" in text
    assert "3 alertas" in text and "2 respondidas" in text and "3 con novedades desde el" in text
    assert "Estado según" in text and "Histórico de flota" in text


def test_the_alerta_screen_shows_its_own_detection_and_links_to_it(admin, seeded):
    review, ref = model.get_review("emin"), _ref()
    row = review.row("CT-184")
    screens = [tab.render_item_detail(review, row, i, ref) for i in row.items if i.system == "Motor"]
    text = _text(screens[0])
    assert "Evidencia" in text and "Ver todas" not in text and "Nueva" in text and " de 3" in text
    assert "Qué disparó la alerta" in text and "Detalle" in text and "Temperatura sobre el rango" in text
    links = [n.href for screen in screens for n in _walk(screen) if isinstance(n, dcc.Link)]
    assert sorted(h.split("alert=")[1] for h in links) == ["A1", "A2"]                        # each detection opens in Alertas


def test_the_left_column_of_the_alerta_screen_lists_the_units_alertas(admin, seeded):
    row, ref = model.get_review("emin").row("CT-184"), _ref()
    left = tab.render_left_items(row, _item(row, "Frenos").item_id, ref)
    assert "Alertas de CT-184" in _text(html.Div(left["caption"])) and "2 de 3 respondidas" in _text(html.Div(left["caption"]))
    assert len(left["list"]) == 3 and "Volver a la unidad" in _text(left["foot"]) and "Nueva" in _text(html.Div(left["list"]))


def test_the_freshness_strip_has_one_chip_per_source_and_says_which_one_is_late_or_failed(admin, seeded):
    from src.data import alert_followup_freshness as freshness

    when = datetime(2026, 12, 21, 11, 15, tzinfo=timezone.utc)
    strip = freshness.Strip([freshness.Chip("alerts", "ok", when), freshness.Chip("fleet_history", "late", when, "51")], when)
    text = _text(html.Div(tab.render_strip(strip, "emin")))
    assert "Datos al 21/12/2026" in text and "Alertas" in text and "Histórico de flota" in text and "semana 51" in text and "atrasado" in text
    failed = freshness.Strip([freshness.Chip("alerts", "failed", when, "", "boom")], when)
    chips = [n for n in _walk(html.Div(tab.render_strip(failed, "emin"))) if getattr(n, "className", "") == "fu-strip__chip fu-strip__chip--failed"]
    assert chips and "boom" in chips[0].title and "con error" in _text(html.Div(tab.render_strip(failed, "emin")))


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
    chart = _text(html.Div(out["charts"]))
    assert "Anormal" in chart and "Alerta" in chart and "Normal" in chart            # Normal appears because a unit is Normal


# --------------------------------------------------------------------------- callbacks: navigation


def _nav_fire(action, target, nav=None, filters=None, clicks=1):
    prop = '{"action":"%s","target":"%s","type":"fu-nav"}.n_clicks' % (action, id_text(target))
    return _fire(cb._navigate, prop, clicks, [clicks], nav or dict(tab.DEFAULT_NAV), filters or dict(tab.DEFAULT_FILTERS))


def test_navigation_buttons_move_between_the_screens():
    unit = {"unit": "CT-184", "item": None, "bulk": False, "all_ev": False}
    assert _nav_fire("card", "CT-184")[0] == unit
    assert _nav_fire("item", "abc", unit)[0]["item"] == "abc"
    assert _nav_fire("overview", "", {**unit, "item": "abc"})[0]["item"] is None
    assert _nav_fire("close", "", {**unit, "item": "abc"})[0] == tab.DEFAULT_NAV
    assert _nav_fire("bulk", "CT-184")[0] == {**unit, "bulk": True}
    assert _nav_fire("evidence-all", "", {**unit, "item": "abc"})[0]["all_ev"] is True
    assert _nav_fire("evidence-all", "", {**unit, "item": "abc", "all_ev": True})[0]["all_ev"] is False
    nav, filters = _nav_fire("kpi", "sin_respuesta")
    assert filters["kpi"] == "sin_respuesta" and filters["scope"] == "all"                 # a tile's number equals the cards it shows
    assert _nav_fire("kpi", "sin_respuesta", filters=filters)[1]["kpi"] is None            # the second click clears it
    assert _nav_fire("scope", "pending")[1]["scope"] == "pending"
    with pytest.raises(dash.exceptions.PreventUpdate):
        _nav_fire("scope", "everything")


def test_a_freshly_rendered_button_does_not_navigate_and_a_disabled_end_does_nothing():
    with pytest.raises(dash.exceptions.PreventUpdate):
        _nav_fire("card", "CT-184", clicks=0)
    with pytest.raises(dash.exceptions.PreventUpdate):
        _nav_fire("unit-next", "-")


def test_filters_are_cleaned_before_use():
    clean = cb._filters("emin", {"cls": "bogus", "source": "nope", "kpi": "x", "scope": "all-the-things", "system": None, "q": "x" * 200})
    assert clean["cls"] == "all" and clean["source"] == "all" and clean["kpi"] is None and clean["scope"] == "news"
    assert clean["system"] == "all" and len(clean["q"]) == 80
    assert cb._filters("emin", {"cls": "normal", "scope": "pending"})["cls"] == "normal"


def test_the_screen_callbacks_render_the_three_screens(admin, seeded):
    review = model.get_review("emin")
    row = review.row("CT-184")
    frenos = _item(row, "Frenos")
    user = {"username": "admin"}
    screen1 = cb._render_screen1(dict(tab.DEFAULT_FILTERS), 0, "EMIN", user)
    assert len(screen1) == 5 and len(screen1[3]) == 4                                       # kpis, head, note, cards, blocks
    assert "Histórico de flota" in _text(html.Div(screen1[2]))
    unit = cb._render_unit_screens({**tab.DEFAULT_NAV, "unit": "CT-184"}, dict(tab.DEFAULT_FILTERS), 0, "EMIN", user)
    assert unit[0] == {"display": "none"} and unit[1] == {"display": "grid"} and unit[8] == {"display": "none"}        # form hidden
    assert "Alertas de la unidad" in _text(html.Div(unit[7])) and "ordenadas por estado" in _text(html.Div(unit[3]))
    item = cb._render_unit_screens({**tab.DEFAULT_NAV, "unit": "CT-184", "item": frenos.item_id}, dict(tab.DEFAULT_FILTERS), 0, "EMIN", user)
    assert item[8] == {"display": "block"} and item[2] == {"display": "none"} and "Volver a la unidad" in _text(item[5])
    bulk = cb._render_unit_screens({**tab.DEFAULT_NAV, "unit": "CT-184", "bulk": True}, dict(tab.DEFAULT_FILTERS), 0, "EMIN", user)
    assert bulk[8] == {"display": "block"}
    nothing = cb._render_unit_screens(dict(tab.DEFAULT_NAV), dict(tab.DEFAULT_FILTERS), 0, "EMIN", user)
    assert nothing[0] == {"display": "block"} and nothing[1] == {"display": "none"}


def test_the_open_unit_stays_in_the_left_list_even_when_it_is_out_of_scope(admin, quiet):
    review, ref = model.get_review("emin"), _ref()
    filters = cb._filters("emin", dict(tab.DEFAULT_FILTERS))
    assert "OLD-1" not in [r.unit for r in cb._scope_rows(review, filters, ref)]
    kept = cb._scope_rows(review, filters, ref, "OLD-1")
    assert kept[-1].unit == "OLD-1" and [r.unit for r in kept][:4] == ["CT-184", "EXC-3", "BULL-27", "MOT-12"]


# --------------------------------------------------------------------------- callbacks: the form, save, quick and bulk answers


def _prefill(nav, event=None, version="0", trigger=None, filters=None):
    return _fire(cb._prefill_form, trigger or f"{tab.IDS['cancel']}.n_clicks", 1, nav, 1, 0, filters or dict(tab.DEFAULT_FILTERS), "EMIN",
                 {"username": "admin"}, event, version)


def test_the_form_is_filled_from_the_latest_response_and_each_fill_issues_a_new_event_id(admin, seeded):
    row = model.get_review("emin").row("CT-184")
    motor = _item(row, "Motor")
    nav = {**tab.DEFAULT_NAV, "unit": "CT-184", "item": motor.item_id}
    out = _prefill(nav)
    (answer, action, result, responsible, followup, real, clarity, improve, event, version, error,
     options, applied, apply_style, save_label, next_style) = out
    assert (answer, action, responsible, followup, real, clarity) == ("si", "Cambio de motor", "Planificación", "en_seguimiento", "si", "claro")
    assert event["item_id"] == motor.item_id and event["seen"] and version == "1" and error == ""
    assert options and "otra alerta pendiente de CT-184" in options[0]["label"] and applied == [] and apply_style == {"display": "block"}
    assert save_label == "Guardar respuesta" and next_style == {}
    assert event["others"] == [_item(row, "Frenos").item_id]
    other = _prefill(nav, event, "1")
    assert other[8]["event_id"] != event["event_id"]
    # an item without a response starts empty
    frenos = _item(row, "Frenos")
    blank = _prefill({**nav, "item": frenos.item_id})
    assert blank[0] is None and blank[1] == "" and blank[4] == tab.FOLLOWUP_NONE
    assert blank[11] == [] and blank[13] == {"display": "none"}                              # nothing else pending: no "Aplicar también"
    # more evidence shown (same item) must not wipe what the user is typing
    with pytest.raises(dash.exceptions.PreventUpdate):
        _prefill({**nav, "all_ev": True}, event, "1", trigger=f"{tab.IDS['nav_store']}.data")


def test_the_answer_all_form_is_empty_and_names_every_pending_alerta(admin, seeded):
    _detect("CT-184", "alerts", "Dirección", "alerta", _alert_refs("D1"))
    nav = {**tab.DEFAULT_NAV, "unit": "CT-184", "bulk": True}
    out = _prefill(nav)
    event = out[8]
    assert event["batch"] and event["unit"] == "CT-184" and len(event["item_ids"]) == 2
    assert out[0] is None and out[11] == [] and out[13] == {"display": "none"}
    assert out[14] == "Guardar en las 2 pendientes" and out[15] == {"display": "none"}       # no "Guardar y siguiente" in this mode
    with pytest.raises(dash.exceptions.PreventUpdate):
        _prefill(nav, event, "1", trigger=f"{tab.IDS['nav_store']}.data")


def _save(user_data, nav, event, *, answer="si", action="Revisión de pastillas", client="EMIN", filters=None, operator="Ana",
          refresh=0, apply=None, go_next=False, **extra):
    fields = dict(result="", responsible="Taller", followup=tab.FOLLOWUP_NONE, real="parcial", clarity="claro", improve="")
    fields.update(extra)
    prop = tab.IDS["save_next" if go_next else "save"]
    return _fire(cb._save_response, f"{prop}.n_clicks", 1, 1, 1, client, user_data, nav,
                 filters or dict(tab.DEFAULT_FILTERS), event, operator, answer, action, fields["result"], fields["responsible"],
                 fields["followup"], fields["real"], fields["clarity"], fields["improve"], apply or [], refresh)


def _frenos(admin):
    row = model.get_review("emin").row("CT-184")
    item = _item(row, "Frenos")
    others = [i.item_id for i in row.items if not i.answer and i.item_id != item.item_id]
    nav = {**tab.DEFAULT_NAV, "unit": "CT-184", "item": item.item_id}
    return item, nav, {"event_id": "11111111-aaaa-bbbb-cccc-000000000001", "item_id": item.item_id, "seen": store.iso(_at(2)), "others": others}


def _responses(world, item_id):
    """The saved responses of one alerta: events are written to its stored item and name the detections they answer."""
    parent, _, detection = item_id.partition("-")
    return [e for e in store.load_events("emin") if e["event_type"] == model.EVENT_RESPONSE and e["item_id"] == parent
            and (not detection or detection in e.get("detection_ids", []))]


def test_saving_writes_one_event_with_the_server_side_actor_and_updates_the_review(admin, seeded, world):
    item, nav, event = _frenos(admin)
    opened, message, klass, _, error, refresh, nav_refresh, nav_out = _save(admin, nav, event)
    assert opened and "guardada" in message and klass.endswith("success") and error == "" and refresh == 1 and nav_refresh
    assert "local" in message                                       # a development machine: saved, but visibly not synced
    assert nav_out is dash.no_update                                # "Guardar" stays on the alerta
    saved = _responses(world, item.item_id)
    assert len(saved) == 1
    got = saved[0]
    assert (got["answer"], got["actor_role"], got["actor_user_id"], got["operator_name"], got["unit"]) == ("si", "coddi", "admin", "Ana", "CT-184")
    assert got["event_id"] == event["event_id"] and got["evidence_seen_at"] == event["seen"] and "batch_id" not in got
    assert got["quality_real_condition"] == "parcial" and got["followup_status"] == ""
    after = model.get_review("emin")
    assert _item(after.row("CT-184"), "Frenos").answer == "si"
    assert after.row("CT-184").status == "con_accion" and after.summary["items_answered"] == 4 and got["detection_ids"] == [item.detection_id]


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
    opened, message, klass, _, error, refresh, nav_refresh, nav_out = _save(admin, nav, event)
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


def test_apply_to_the_other_pending_alertas_writes_one_response_each_with_a_shared_batch(admin, seeded, world):
    _detect("CT-184", "alerts", "Dirección", "alerta", _alert_refs("D1"))
    item, nav, event = _frenos(admin)
    assert len(event["others"]) == 1
    result = _save(admin, nav, event, apply=["apply"])
    assert result[2].endswith("success") and "2 alertas" in result[1]
    direccion = _item(model.get_review("emin").row("CT-184"), "Dirección")
    first, second = _responses(world, item.item_id)[0], _responses(world, direccion.item_id)[0]
    assert first["batch_id"] == second["batch_id"] == event["event_id"] and first["occurred_at"] == second["occurred_at"]
    assert (first["answer"], first["action_taken"]) == (second["answer"], second["action_taken"]) == ("si", "Revisión de pastillas")
    assert first["event_id"] != second["event_id"]
    assert model.get_review("emin").row("CT-184").pending == 0
    # without the box only the open alerta is written
    again = _save(admin, nav, {**event, "event_id": "33333333-aaaa-bbbb-cccc-000000000003"}, apply=[])
    assert again[0]


def test_answering_all_the_pending_writes_one_response_per_alerta_once(admin, seeded, world):
    _detect("CT-184", "alerts", "Dirección", "alerta", _alert_refs("D1"))
    row = model.get_review("emin").row("CT-184")
    pending = [i.item_id for i in row.items if not i.answer]
    event = {"event_id": "44444444-aaaa-bbbb-cccc-000000000004", "batch": True, "unit": "CT-184", "item_ids": pending, "client": "emin"}
    nav = {**tab.DEFAULT_NAV, "unit": "CT-184", "bulk": True}
    result = _save(admin, nav, event, answer="no", action="")
    assert result[2].endswith("success") and "2 alertas" in result[1] and result[7] == {**tab.DEFAULT_NAV, "unit": "CT-184"}
    written = [_responses(world, item_id) for item_id in pending]
    assert [len(w) for w in written] == [1, 1] and {w[0]["batch_id"] for w in written} == {event["event_id"]}
    assert len({w[0]["occurred_at"] for w in written}) == 1 and all(w[0]["answer"] == "no" for w in written)
    repeat = _save(admin, nav, event, answer="no", action="")              # the same click again: nothing is written twice, no error
    assert repeat[2].endswith("success") and [len(_responses(world, item_id)) for item_id in pending] == [1, 1]
    other = _save(admin, nav, {**event, "event_id": "66666666-aaaa-bbbb-cccc-000000000006"}, answer="no", action="")
    assert other[2].endswith("danger")                                      # another batch with nothing pending: refused, not silent


def test_save_and_next_goes_to_the_next_pending_alerta_then_ends_the_review(admin, seeded, world):
    item, nav, event = _frenos(admin)
    result = _save(admin, nav, event, go_next=True)
    next_nav = result[7]
    assert next_nav["unit"] == "BULL-27" and next_nav["item"] and next_nav["bulk"] is False          # CT-184 is done, EXC-3 answered
    # the review of a one-unit list ends with "Revisión completa" and back to screen 1
    _detect("CT-190", "alerts", "Motor", "alerta", _alert_refs("E1"))
    other = model.get_review("emin").row("CT-190").items[0].item_id
    nav2 = {**tab.DEFAULT_NAV, "unit": "CT-190", "item": other}
    only_this = {**tab.DEFAULT_FILTERS, "q": "190"}
    done = _save(admin, nav2, {"event_id": "55555555-aaaa-bbbb-cccc-000000000005", "item_id": other, "seen": None, "others": []},
                 go_next=True, filters=only_this)
    assert done[7] == tab.DEFAULT_NAV and "Revisión completa" in done[1]


def test_a_failed_save_never_moves_on(admin, seeded, world, monkeypatch):
    monkeypatch.setattr(store, "storage_mode", lambda: "s3")
    monkeypatch.setattr(store, "_default_s3_client", lambda region: (_ for _ in ()).throw(RuntimeError("down")))
    item, nav, event = _frenos(admin)
    result = _save(admin, nav, event, go_next=True)
    assert result[2].endswith("danger") and result[7] is dash.no_update


def _quick(answer, item_id, user_data=None, filters=None, client="EMIN"):
    prop = '{"answer":"%s","item":"%s","type":"fu-quick"}.n_clicks' % (answer, id_text(item_id))
    return _fire(cb._quick_answer, prop, 1, [1], client, user_data or {"username": "admin"}, filters or dict(tab.DEFAULT_FILTERS), "Ana", 4)


def test_a_quick_answer_saves_one_response_with_the_answer_only(admin, seeded, world):
    item, _, _ = _frenos(admin)
    opened, message, klass, _, refresh, nav_refresh = _quick("en_evaluacion", item.item_id)
    assert opened and klass.endswith("success") and "guardada" in message and refresh == 5 and nav_refresh
    saved = _responses(world, item.item_id)
    assert len(saved) == 1
    assert (saved[0]["answer"], saved[0]["action_taken"], saved[0]["result_feedback"], saved[0]["responsible"], saved[0]["followup_status"]) \
        == ("en_evaluacion", "", "", "", "")
    assert (saved[0]["actor_role"], saved[0]["operator_name"], saved[0]["unit"]) == ("coddi", "Ana", "CT-184")
    again = _quick("si", item.item_id)                       # answered meanwhile: shown, not overwritten
    assert "ya tenía una respuesta" in again[1] and len(_responses(world, item.item_id)) == 1
    assert _item(model.get_review("emin").row("CT-184"), "Frenos").answer == "en_evaluacion"


def test_a_quick_answer_is_refused_for_a_hidden_unit_a_bad_answer_or_another_client(admin, seeded, world, monkeypatch):
    item, _, _ = _frenos(admin)
    assert _quick("quizás", item.item_id)[2].endswith("danger")
    assert _quick("si", item.item_id, client="CDA")[2].endswith("danger")
    from src.data import unit_filter

    monkeypatch.setattr(unit_filter, "is_unit_visible", lambda client, unit, *a, **k: unit != "CT-184")
    model.clear_cache()
    assert _quick("si", item.item_id)[2].endswith("danger") and _responses(world, item.item_id) == []


# --------------------------------------------------------------------------- badge and mail hook


def test_the_sidebar_badge_counts_units_with_novedades_and_hides_at_zero(admin, quiet, monkeypatch):
    from dashboard import layout

    assert layout._followup_pending_count("EMIN") == 4              # OLD-1 is pending but has no novedad
    assert layout._followup_pending_count("") is None
    from src.data import unit_filter

    monkeypatch.setattr(unit_filter, "is_unit_visible", lambda client, unit, *a, **k: False)
    model.clear_cache()
    assert layout._followup_pending_count("EMIN") is None          # nothing the viewer may see -> no badge


def test_the_tab_badge_is_the_same_number(admin, quiet):
    assert cb._tab_badge(0, "EMIN", {"username": "admin"}) == ("4", False)


def test_the_header_strip_callback_renders_one_chip_per_source(admin, seeded):
    chips = [n for n in _walk(html.Div(cb._freshness_strip(0, "EMIN", {"username": "admin"}))) if "fu-strip__chip " in str(getattr(n, "className", "") + " ")]
    assert [c.className.split("--")[-1] for c in chips] == ["unknown", "unknown"]          # a machine that has never run the job
    assert [c.children[1].children for c in chips] == ["Alertas", "Histórico de flota"]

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


def test_the_excel_has_a_sheet_per_unit_status_the_sheet_columns_and_formula_kpis(admin, seeded):
    content, filename = export.build_workbook("emin", "today", None, "all", "all")
    assert filename == f"resumen_alertas_retroalimentacion_emin_{datetime.now(model.LOCAL_TZ):%Y%m%d}.xlsx"
    book = load_workbook(io.BytesIO(content))
    assert book.sheetnames == ["Anormal", "Alerta", "Normal", "Guía sesión"]                # Normal only because a unit is Normal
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
    assert _sheet_rows(book, "Alerta")[5][0] == "BULL-27" and _sheet_rows(book, "Normal")[5][0] == "MOT-12"


def test_a_unit_without_a_status_gets_a_sheet_of_its_own(admin, quiet):
    book = load_workbook(io.BytesIO(export.build_workbook("emin")[0]))
    assert book.sheetnames == ["Anormal", "Alerta", "Normal", "Sin estado", "Guía sesión"]
    assert _sheet_rows(book, "Sin estado")[5][0] == "OLD-1"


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


"""Detalle de Unidad of Monitor de Telemetría (spec R6–R7)."""

from datetime import date
from unittest.mock import patch

import pytest
from dash import html
from flask import Flask

from dashboard.components import telemetry_health_ui as ui
from dashboard.components import telemetry_health_view as view
from shared.severity import STATUS_TIERS
from src.data import telemetry_health as th
from src.i18n import LANGUAGE_COOKIE
from tests import telemetry_health_support as support


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    yield support.load(tmp_path, monkeypatch)
    th.reset_cache()


def _english():
    return Flask(__name__).test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=en"})


# --- Unit selector, previous / next ----------------------------------------------------------------------------

def test_unit_selector_is_in_review_order_without_the_model(snapshot):
    options = view.unit_options(snapshot)
    assert [o["value"] for o in options] == ["T_12", "T_15", "T_13", "T_10", "T_11"]
    assert options[0]["label"] == "T_12"


def test_previous_and_next_walk_the_attention_list_and_stop_at_the_ends(snapshot):
    assert view.attention_units(snapshot) == ["T_12", "T_15", "T_13"]
    assert view.neighbour_unit(snapshot, "T_12", -1) is None and view.neighbour_unit(snapshot, "T_12", 1) == "T_15"
    assert view.neighbour_unit(snapshot, "T_13", 1) is None and view.neighbour_unit(snapshot, "T_13", -1) == "T_15"
    assert view.unit_position(snapshot, "T_15") == (2, 3)
    assert view.unit_position(snapshot, "T_11") is None and view.neighbour_unit(snapshot, "T_11", 1) is None


def test_the_navigation_caption_and_buttons(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    caption, prev_disabled, next_disabled, style = cb.update_unit_navigation("T_12", "cda")
    assert caption == "Unidad 1 de 3 que requieren atención, en orden de revisión"
    assert prev_disabled and not next_disabled and style == {}
    assert cb.update_unit_navigation("T_13", "cda")[1:3] == (False, True)
    hidden = cb.update_unit_navigation("T_11", "cda")                               # not on the list
    assert hidden[0] is None and hidden[3] == {"display": "none"}

    class _Next:
        triggered_id = "telemetry-detail-next"
        triggered = [{"value": 1}]

    with patch.object(cb, "ctx", _Next()):
        assert cb.step_unit(1, None, "T_12", "cda") == "T_15"


def test_populate_selector_starts_on_the_unit_asked_by_the_fleet(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    options, value = cb.populate_unit_selector("unit-detail", "cda", {"unit": "T_15"}, None)
    assert value == "T_15" and len(options) == 5
    assert cb.populate_unit_selector("unit-detail", "cda", {}, None)[1] == "T_12"


# --- Banner and why ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status,tier", [("ABNORMAL", "critico"), ("WARNING", "anormal"), ("NORMAL", "normal"),
                                         ("INSUFFICIENT_DATA", "sin_datos")])
def test_the_banner_takes_all_its_colours_from_one_status(status, tier):
    banner = ui.render_status_banner("T_11", status, "subtítulo", "WATCH")
    palette = STATUS_TIERS[tier]
    assert banner.style["background"] == palette["bg"] and banner.style["color"] == palette["text"]
    assert banner.style["border"] == f"1px solid {palette['border']}"
    badge = support.find(banner, lambda c: getattr(c, "className", "") == "tg-banner__badge")[0]
    assert badge.style["background"] == palette["badge_bg"] and badge.style["color"] == palette["badge_text"]
    assert support.text_of(badge) == view.status_text(status)
    assert "Vigilar" in support.text_of(banner) and "subtítulo" in support.text_of(banner)


def test_the_banner_tiers_are_the_specified_ones():
    assert STATUS_TIERS["anormal"]["bg"] == "#c2410c" and STATUS_TIERS["critico"]["bg"] == "#b91c1c"
    assert STATUS_TIERS["normal"]["bg"] == "#ffffff" and STATUS_TIERS["sin_datos"]["bg"] == "#f1f5f9"
    assert view.tier_of("WARNING") is STATUS_TIERS["anormal"] and view.tier_of(None) is STATUS_TIERS["sin_datos"]


def test_summary_says_since_when_and_shows_the_text_without_its_check(snapshot):
    summary = view.unit_summary(snapshot, "T_12")
    assert summary["status"] == "ABNORMAL" and summary["priority"] == "IMMEDIATE"
    assert summary["line"] == "Anormal desde el 15-10-2026 (4 días)"
    assert summary["reason"] == "Componente crítico fuera de normal"
    assert summary["text"] == "Abnormal en T_12." and summary["by_ai"]
    normal = view.unit_summary(snapshot, "T_11")
    assert normal["text"] == "Normal: sin pre-alertas activas." and not normal["by_ai"]
    assert view.unit_summary(snapshot, "T_99") is None


def test_checks_come_from_the_groups_out_of_normal(snapshot):
    assert view.unit_checks(snapshot, "T_12") == [{"component": "Motor", "group": "Refrigeración",
                                                   "check": "Revisar el radiador.",
                                                   "where": "Motor · Refrigeración"}]
    assert view.unit_checks(snapshot, "T_15")[0]["check"] == "Revisar la bomba de aceite."
    assert view.unit_checks(snapshot, "T_11") == []


def test_the_why_card_has_a_labelled_checklist_and_one_ai_note(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    banner, why = cb.update_unit_summary("T_12", "cda")
    assert "Por Qué Está en Anormal" in support.text_of(why)
    boxes = support.find(why, lambda c: type(c).__name__ == "Checklist")
    assert len(boxes) == 1 and boxes[0].value == []                                 # unticked on every render
    assert "Revisar el radiador." in support.text_of(why) and "Motor · Refrigeración." in support.text_of(why)
    assert "1 chequeo, del más urgente al menos" in support.text_of(why)
    assert support.text_of(why).count("Texto redactado por IA") == 1
    assert "border-left" not in str(why).lower() and "borderLeft" not in str(why)   # no left-border accent card


def test_a_unit_without_checks_gives_the_text_the_full_width(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    _, why = cb.update_unit_summary("T_11", "cda")
    assert "tg-why--two" not in str(why) and not support.find(why, lambda c: type(c).__name__ == "Checklist")
    assert "Por Qué Está en Normal" in support.text_of(why)


# --- Tree: components, groups, strips ----------------------------------------------------------------------------

def test_components_have_30_days_in_reference_order_and_the_group_that_explains_them(snapshot):
    rows = view.component_rows(snapshot, "T_12")
    assert [r["component"] for r in rows] == ["ENGINE", "TRANSMISSION"]
    engine = rows[0]
    assert engine["status"] == "ABNORMAL" and engine["group"] == "Refrigeración"
    assert len(engine["strip"]) == 30 and engine["strip"][-1] == (date(2026, 10, 18), "ABNORMAL")
    assert engine["strip"][0] == (date(2026, 9, 19), "NORMAL")
    assert engine["strip_label"] == "Últimos 30 días: 26 normal, 4 anormal"
    assert rows[1]["group"] is None
    assert view.default_component(rows, "TRANSMISSION", "ENGINE") == "TRANSMISSION"
    assert view.default_component(rows, None, "ENGINE") == "ENGINE"
    assert view.default_component(rows, "NOPE", None) == "ENGINE"


def test_a_unit_without_data_has_no_data_components_never_normal(snapshot):
    rows = view.component_rows(snapshot, "T_10")
    assert {r["status"] for r in rows} == {"INSUFFICIENT_DATA"}
    assert rows[0]["strip_label"] == "Últimos 30 días: 7 sin datos, 23 normal" and "30 sin datos" in rows[1]["strip_label"]


def test_the_tree_text_alternative_counts_missing_days_as_no_data():
    strip = [(date(2026, 10, 1), None)] * 14 + [(date(2026, 10, 2), "NORMAL")] * 14 + [(date(2026, 10, 3), "WARNING")] * 2
    assert view.strip_label(strip) == "Últimos 30 días: 14 sin datos, 14 normal, 2 advertencia"


def test_groups_out_of_normal_come_first_and_the_others_wait_behind_a_button(snapshot):
    rows = view.group_rows(snapshot, "T_15", "ENGINE")
    assert [r["group"] for r in rows] == ["OIL_PRESSURE", "COOLING"]
    assert [r["group"] for r in view.visible_groups(rows, False)] == ["OIL_PRESSURE"]
    assert len(view.visible_groups(rows, True)) == 2
    assert len(view.visible_groups(rows, False, chosen="COOLING")) == 2            # the chosen group stays visible
    normal = view.group_rows(snapshot, "T_11", "ENGINE")
    assert len(view.visible_groups(normal, False)) == 2                              # nothing out of normal: all of them
    assert view.group_rows(snapshot, "T_10", "ENGINE")[0]["out"] == "—"             # no data is not "0 of N"
    assert rows[0]["out"] == "1 de 1 señal(es) fuera de lo normal"
    assert view.default_group(rows, None, "COOLING") == "COOLING" and view.default_group(rows, None, None) == "OIL_PRESSURE"


def _tree(snapshot, unit, component, group, groups_open=False, components_open=False):
    return ui.component_tree(view.component_rows(snapshot, unit), component, view.group_rows(snapshot, unit, component),
                             group, groups_open, components_open, view.timeline_days(snapshot))


def test_the_tree_lists_every_component_with_a_labelled_strip_and_only_the_chosen_ones_groups(snapshot):
    tree = _tree(snapshot, "T_15", "ENGINE", "OIL_PRESSURE")
    comps = support.find(tree, lambda c: "tg-comp" in (getattr(c, "className", "") or "").split())
    assert len(comps) == 2 and comps[0].to_plotly_json()["props"]["aria-current"] == "true"
    strips = support.find(tree, lambda c: getattr(c, "className", "") == "tg-strip")
    assert len(strips) == 2 and "Últimos 30 días" in strips[0].to_plotly_json()["props"]["aria-label"]
    assert len(support.find(strips[0], lambda c: getattr(c, "className", "") == "tg-strip__cell")) == 30
    groups = support.find(tree, lambda c: "tg-group" in (getattr(c, "className", "") or "").split())
    assert len(groups) == 1 and "is-selected" in groups[0].className                # the others are folded
    assert "Ver el otro grupo (normal o sin datos)" in support.text_of(tree)
    assert "Estado actual y últimos 30 días (19-09 → 18-10)" in support.text_of(tree)
    opened = _tree(snapshot, "T_15", "ENGINE", "OIL_PRESSURE", groups_open=True)
    assert len(support.find(opened, lambda c: "tg-group" in (getattr(c, "className", "") or "").split())) == 2
    assert "Ocultar los grupos normales o sin datos" in support.text_of(opened)


def test_a_client_with_one_component_shows_no_component_list(tmp_path, monkeypatch):
    snap = support.load(tmp_path, monkeypatch, component_codes=("ENGINE",))
    tree = _tree(snap, "T_12", "ENGINE", "COOLING")
    assert not support.find(tree, lambda c: getattr(c, "className", "") == "tg-comp")
    assert support.text_of(tree).startswith("Motor") and len(support.find(tree, lambda c: getattr(c, "className", "") == "tg-strip")) == 1
    assert len(support.find(tree, lambda c: "tg-group" in (getattr(c, "className", "") or "").split())) == 1


def test_many_components_fold_the_normal_ones_behind_a_toggle():
    def row(code, status):
        return {"component": code, "status": status}

    rows = [row("ENGINE", "WARNING")] + [row(f"C{i}", "NORMAL") for i in range(7)]
    assert [r["component"] for r in view.visible_components(rows, False)] == ["ENGINE"]
    assert len(view.visible_components(rows, True)) == 8
    assert [r["component"] for r in view.visible_components(rows, False, chosen="C3")] == ["ENGINE", "C3"]
    assert len(view.visible_components(rows[:6], False)) == 6                          # up to six: all visible


def test_the_selection_chain_keeps_its_semantics(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    class _Unit:
        triggered_id = "telemetry-detail-unit-selector"
        triggered = [{"value": "T_12"}]

    with patch.object(cb, "ctx", _Unit()):
        assert cb.choose_component("T_12", [], "cda", {"unit": "T_12", "component": "TRANSMISSION"}) == "TRANSMISSION"
        assert cb.choose_component("T_12", [], "cda", {"unit": "T_15", "component": "TRANSMISSION"}) == "ENGINE"
        assert cb.choose_group("ENGINE", "T_12", [], "cda", {}) == "COOLING"                  # the dominant group
        assert cb.choose_group("ENGINE", "T_15", [], "cda", {}) == "OIL_PRESSURE"
        assert cb.choose_signal("COOLING", "ENGINE", "T_12", [], "cda", {}) == "EngCoolTemp"
        assert cb.choose_signal(None, "ENGINE", "T_12", [], "cda", {}) is None

    class _Component:
        triggered_id = {"type": ui.COMPONENT_ID, "component": "TRANSMISSION"}
        triggered = [{"value": 1}]

    class _Group:
        triggered_id = {"type": ui.GROUP_ID, "group": "COOLING"}
        triggered = [{"value": 1}]

    class _Signal:
        triggered_id = {"type": ui.SIGNAL_ID, "signal": "EngOilPres"}
        triggered = [{"value": 1}]

    with patch.object(cb, "ctx", _Component()):
        assert cb.choose_component("T_12", [0, 1], "cda", {}) == "TRANSMISSION"
    with patch.object(cb, "ctx", _Group()):
        assert cb.choose_group("ENGINE", "T_15", [1], "cda", {}) == "COOLING"
    with patch.object(cb, "ctx", _Signal()):
        assert cb.choose_signal("COOLING", "ENGINE", "T_15", [1], "cda", {}) == "EngOilPres"


def test_the_tree_callback_and_its_toggles(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    closed = cb.render_tree("ENGINE", "OIL_PRESSURE", "T_15", None, None, "cda")
    assert "Ver el otro grupo" in support.text_of(closed) and "telemetry-detail-groups-toggle" in str(closed)
    opened = cb.render_tree("ENGINE", "OIL_PRESSURE", "T_15", {"unit": "T_15", "component": "ENGINE"}, None, "cda")
    assert "Ocultar los grupos normales" in support.text_of(opened)
    assert cb.toggle_groups(1, "T_15", "ENGINE", None) == {"unit": "T_15", "component": "ENGINE"}
    assert cb.toggle_groups(2, "T_15", "ENGINE", {"unit": "T_15", "component": "ENGINE"}) is None
    assert cb.toggle_components(1, "T_15", None) == {"unit": "T_15"}


def test_english_labels_keep_spanish_texts(snapshot):
    with _english():
        assert view.unit_summary(snapshot, "T_12")["line"] == "Abnormal since 15-10-2026 (4 days)"
        assert view.group_rows(snapshot, "T_12", "ENGINE")[0]["out"] == "1 of 1 signal(s) out of normal"
        assert view.strip_label(view.component_rows(snapshot, "T_12")[0]["strip"]) == "Last 30 days: 26 normal, 4 abnormal"

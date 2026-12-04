"""Detalle de Unidad of Monitoreo: Telemetría on the telemetry health views (mockup "2 · Unidad")."""

from datetime import date
from unittest.mock import patch

import pytest
from dash import dash_table
from flask import Flask

from dashboard.components import telemetry_health_view as view
from src.data import telemetry_health as th
from src.i18n import LANGUAGE_COOKIE
from tests import telemetry_health_support as support


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    support.publish(tmp_path / "_prueba_modelo_v2")
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv(th.ROOT_ENV, raising=False)
    th.reset_cache()
    yield th.load_health_snapshot("cda")
    th.reset_cache()


def _english():
    return Flask(__name__).test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=en"})


def test_unit_selector_is_in_review_order_without_the_model(snapshot):
    options = view.unit_options(snapshot)
    assert [o["value"] for o in options] == ["T_12", "T_15", "T_10", "T_11"]
    assert options[0]["label"] == "T_12"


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
    assert view.unit_checks(snapshot, "T_12") == [{"where": "Motor · Refrigeración", "check": "Revisar el radiador."}]
    assert view.unit_checks(snapshot, "T_15") == [{"where": "Motor · Presión de aceite",
                                                   "check": "Revisar la bomba de aceite."}]
    assert view.unit_checks(snapshot, "T_11") == []


def test_components_have_30_days_and_the_group_that_explains_them(snapshot):
    rows = view.component_rows(snapshot, "T_12")
    assert [r["component"] for r in rows] == ["ENGINE", "TRANSMISSION"]
    engine = rows[0]
    assert engine["status"] == "ABNORMAL" and engine["group"] == "Refrigeración"
    assert len(engine["strip"]) == 30 and engine["strip"][-1] == (date(2026, 10, 18), "ABNORMAL")
    assert engine["strip"][0] == (date(2026, 9, 19), "NORMAL")
    assert rows[1]["group"] is None
    assert view.default_component(rows, "TRANSMISSION", "ENGINE") == "TRANSMISSION"
    assert view.default_component(rows, None, "ENGINE") == "ENGINE"
    assert view.default_component(rows, "NOPE", None) == "ENGINE"


def test_groups_read_as_time_over_the_marginal_limit(snapshot):
    rows = view.group_rows(snapshot, "T_12", "ENGINE")
    assert [r["group"] for r in rows] == ["COOLING", "OIL_PRESSURE"]
    cooling = rows[0]
    assert cooling["status"] == "Anormal" and cooling["out"] == "1 de 1"
    assert cooling["minutes"] == "42 %" and cooling["usual"] == "2 %"      # 21 × the healthy 2 %
    assert cooling["check"] == "Revisar el radiador." and rows[1]["out"] == "0 de 1"
    assert view.default_group(rows, None, "COOLING") == "COOLING"
    assert view.default_group(rows, None, None) == "COOLING"                  # the first out of normal
    summary = view.component_summary(snapshot, "T_12", "ENGINE")
    assert summary["text"] == "Motor abnormal por refrigeración." and summary["dominant_group"] == "COOLING"


def test_english_labels_keep_spanish_texts(snapshot):
    with _english():
        assert view.unit_summary(snapshot, "T_12")["line"] == "Abnormal since 15-10-2026 (4 days)"
        assert view.group_rows(snapshot, "T_12", "ENGINE")[0]["out"] == "1 of 1"


def test_callbacks_render_the_unit(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    options, value = cb.populate_unit_selector("unit-detail", "cda", {"unit": "T_15"}, None)
    assert value == "T_15" and len(options) == 4
    header, why, legend = cb.update_unit_summary("T_12", "cda")
    assert "Revisar el radiador." in str(why) and "Qué revisar" in str(why)
    table = cb.render_components("ENGINE", "T_12", "cda")
    assert "Refrigeración" in str(table) and "telemetry-component-row" in str(table)
    assert "redactado por IA" in str(why)                        # the note on AI texts: once, under the unit
    groups, chosen = cb.render_groups("ENGINE", "T_12", "cda", {})
    assert chosen == "COOLING" and "telemetry-detail-group-table" in str(groups)
    assert "Motor abnormal por refrigeración." in str(groups) and "redactado por IA" not in str(groups)
    assert cb.choose_group([1], view.group_rows(snapshot, "T_12", "ENGINE")) == "OIL_PRESSURE"


def test_the_component_comes_from_the_fleet_click_or_the_unit(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    class _Ctx:
        triggered_id = "telemetry-detail-unit-selector"
        triggered = [{"value": "T_12"}]

    with patch.object(cb, "ctx", _Ctx()):
        assert cb.choose_component("T_12", [], "cda", {"unit": "T_12", "component": "TRANSMISSION"}) == "TRANSMISSION"
        assert cb.choose_component("T_12", [], "cda", {"unit": "T_15", "component": "TRANSMISSION"}) == "ENGINE"

    class _Click:
        triggered_id = {"type": "telemetry-component-row", "component": "TRANSMISSION"}
        triggered = [{"value": 1}]

    with patch.object(cb, "ctx", _Click()):
        assert cb.choose_component("T_12", [0, 1], "cda", {}) == "TRANSMISSION"

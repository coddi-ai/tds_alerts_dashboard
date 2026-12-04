"""Vista de Flota of Monitoreo: Telemetría on the telemetry health views (mockup "1 · Flota")."""

from datetime import date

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
    app = Flask(__name__)
    return app.test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=en"})


def test_rows_follow_review_priority_and_say_what_explains_them(snapshot):
    rows = view.fleet_rows(snapshot, {"T_12": "789C"})
    assert [r["unit"] for r in rows] == ["T_12", "T_15", "T_10", "T_11"]
    first = rows[0]
    assert first["model"] == "789C" and rows[1]["model"] == "—"
    assert first["status"] == "Anormal" and first["priority"] == "Revisar ahora"
    assert first["why"] == "Motor › Refrigeración" and first["since"] == "anormal desde hace 4 días"
    assert first["ENGINE"] == "Anormal" and first["_ENGINE"] == "ABNORMAL"
    assert rows[1]["why"] == "Motor › Presión de aceite" and rows[1]["since"] == "advertencia desde hace 2 días"
    assert rows[2]["why"] == "Sin datos utilizables" and rows[2]["since"] == ""
    assert rows[3]["why"] == "Sin hallazgos" and rows[3]["since"] == ""


def test_component_columns_come_from_the_snapshot_day(snapshot):
    assert view.fleet_components(snapshot) == ["ENGINE", "TRANSMISSION"]


def test_filters_use_raw_codes(snapshot):
    assert [r["unit"] for r in view.fleet_rows(snapshot, {}, statuses=["ABNORMAL", "WARNING"])] == ["T_12", "T_15"]
    assert [r["unit"] for r in view.fleet_rows(snapshot, {"T_11": "789D"}, model="789D")] == ["T_11"]
    assert view.model_options(snapshot, {"T_11": "789D", "T_12": "789C"}) == ["789C", "789D"]


def test_priority_cards_count_every_level(snapshot):
    counts = view.priority_counts(view.fleet_rows(snapshot, {}))
    assert counts == {"IMMEDIATE": 1, "SCHEDULE": 1, "WATCH": 0, "ROUTINE": 2}


def test_the_reader_language_changes_labels_not_codes(snapshot):
    with _english():
        rows = view.fleet_rows(snapshot, {})
        assert rows[0]["status"] == "Abnormal" and rows[0]["priority"] == "Review now"
        assert rows[0]["why"] == "Engine › Refrigeración"          # group names are reference data (Spanish)
        assert rows[0]["since"] == "abnormal for 4 days" and rows[0]["_status"] == "ABNORMAL"
        assert view.priority_card_text("ROUTINE") == "No findings"


def test_header_knows_the_day_and_a_paused_feed(snapshot):
    assert view.data_until(snapshot) == date(2026, 10, 18) and not view.feed_paused(snapshot)


def test_navigation_opens_the_clicked_component_or_the_one_that_explains(snapshot):
    from dashboard.callbacks.telemetry_callbacks import fleet_navigation_target

    rows = view.fleet_rows(snapshot, {})
    on_cell = fleet_navigation_target({"row": 0, "column_id": "ENGINE"}, rows)
    assert on_cell["unit"] == "T_12" and on_cell["component"] == "ENGINE"
    on_unit = fleet_navigation_target({"row": 1, "column_id": "unit"}, rows)
    assert on_unit["unit"] == "T_15" and on_unit["component"] == "ENGINE"
    assert fleet_navigation_target({"row": 3, "column_id": "unit"}, rows)["component"] is None
    assert fleet_navigation_target(None, rows) is None and fleet_navigation_target({"row": 9}, rows) is None


def test_the_callback_renders_cards_and_one_table(snapshot):
    from dashboard.callbacks.telemetry_callbacks import update_fleet_overview

    table, cards, subtitle = update_fleet_overview("fleet-overview", "cda", None, None)
    assert isinstance(table, dash_table.DataTable) and table.id == "telemetry-fleet-status-table"
    assert [c["id"] for c in table.columns] == ["unit", "model", "ENGINE", "TRANSMISSION", "status", "priority", "why_cell"]
    assert table.data[0]["why_cell"] == "**Motor › Refrigeración**  \nanormal desde hace 4 días"
    assert subtitle.startswith("4 unidades") and cards is not None
    empty, _, _ = update_fleet_overview("fleet-overview", "cda", "XYZ", None)
    assert not isinstance(empty, dash_table.DataTable)


def test_every_label_key_exists_in_both_languages():
    import json
    from pathlib import Path

    keys = {f"telemetry_health.component_{c.lower()}" for c in view.COMPONENT_ORDER}
    for language in ("es", "en"):
        catalog = json.loads((Path("src/i18n/locales") / f"{language}.json").read_text(encoding="utf-8"))
        assert keys <= set(catalog)

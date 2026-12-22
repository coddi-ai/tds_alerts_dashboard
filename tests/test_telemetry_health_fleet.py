"""Vista de Flota of Monitor de Telemetría (spec R1, R3–R5)."""

from datetime import date
from unittest.mock import patch

import pytest
from flask import Flask

from dashboard.components import telemetry_health_ui as ui
from dashboard.components import telemetry_health_view as view
from src.data import telemetry_health as th
from src.i18n import LANGUAGE_COOKIE
from tests import telemetry_health_support as support


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    yield support.load(tmp_path, monkeypatch)
    th.reset_cache()


def _english():
    return Flask(__name__).test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=en"})


# --- Tiles: five groups, every unit in exactly one --------------------------------------------------------------

def test_tiles_count_every_unit_once_and_add_up(snapshot):
    model = view.fleet_model(snapshot)
    assert model["counts"] == {"IMMEDIATE": 1, "SCHEDULE": 1, "WATCH": 1, "NO_FINDINGS": 1, "NO_DATA": 1}
    assert sum(model["counts"].values()) == model["total"] == 5


def test_no_unit_without_data_is_counted_or_listed_as_without_findings(snapshot):
    model = view.fleet_model(snapshot)
    sections = {s["key"]: [r["unit"] for r in s["rows"]] for s in model["sections"]}
    assert sections == {"ATTENTION": ["T_12", "T_15", "T_13"], "NO_DATA": ["T_10"], "NO_FINDINGS": ["T_11"]}
    assert "T_10" not in sections["NO_FINDINGS"]


def test_precedence_priority_first_then_no_data_or_no_findings():
    unit = {"review_priority": "WATCH", "health_status": "INSUFFICIENT_DATA"}
    assert view.tile_of(unit) == "WATCH"                                          # a priority tile wins
    assert view.tile_of({"review_priority": "ROUTINE", "health_status": "INSUFFICIENT_DATA"}) == "NO_DATA"
    assert view.tile_of({"review_priority": "ROUTINE", "health_status": "NORMAL"}) == "NO_FINDINGS"
    # O6: out of normal with a routine priority is not expected; it is counted under Vigilar.
    assert view.tile_of({"review_priority": "ROUTINE", "health_status": "WARNING"}) == "WATCH"


def test_a_tile_filters_to_its_section_and_counts_do_not_change(snapshot):
    model = view.fleet_model(snapshot, tile="NO_DATA")
    assert [s["key"] for s in model["sections"]] == ["NO_DATA"]
    assert model["counts"] == view.fleet_model(snapshot)["counts"]


def test_search_tolerates_underscore_and_dash_and_never_changes_counts(snapshot):
    assert view.matches_unit("T_12", "t-12") and view.matches_unit("T-12", "T_12") and view.matches_unit("T_12", "")
    assert not view.matches_unit("T_12", "T_15")
    model = view.fleet_model(snapshot, search="T-12")
    assert [r["unit"] for s in model["sections"] for r in s["rows"]] == ["T_12"]
    assert model["counts"] == view.fleet_model(snapshot)["counts"] and not model["no_match"]
    assert view.fleet_model(snapshot, search="zzz")["no_match"]


# --- Sections ----------------------------------------------------------------------------------------------------

def test_attention_rows_follow_review_order_and_explain_themselves(snapshot):
    rows = view.fleet_model(snapshot)["sections"][0]["rows"]
    assert [r["unit"] for r in rows] == ["T_12", "T_15", "T_13"]
    first = rows[0]
    assert first["status"] == "Anormal" and first["priority"] == "Revisar ahora"
    assert first["why"] == "Motor › Refrigeración" and first["since"] == "anormal desde hace 4 días" and first["also"] == ""
    assert rows[1]["why"] == "Motor › Presión de aceite" and rows[1]["since"] == "advertencia desde hace 2 días"
    assert rows[2]["since"] == "advertencia desde hoy"
    assert rows[2]["also"] == "Transmisión también en advertencia"


def test_more_than_one_other_component_collapses_into_a_count(snapshot):
    unit = {"unit_id": "T_13", "dominant_component": "ENGINE"}
    others = [("TRANSMISSION", "WARNING"), ("BRAKES", "ABNORMAL")]
    assert view.also_text(others) == "+2 componentes más fuera de lo normal"
    assert view.also_text(others[:1]) == "Transmisión también en advertencia" and view.also_text([]) == ""
    assert view.other_components(snapshot, unit) == [("TRANSMISSION", "WARNING")]


def test_no_data_rows_show_the_last_data_and_a_one_unit_wording(snapshot):
    row = view.fleet_model(snapshot)["sections"][1]["rows"][0]
    assert row["unit"] == "T_10" and row["detail"] == "Sin datos utilizables" and row["last_seen"] == "—"
    assert view.no_data_line(1, date(2026, 10, 18)) == "Dejó de enviar datos antes del 18-10-2026"
    assert view.no_data_line(7, date(2026, 10, 18)) == "Dejaron de enviar datos antes del 18-10-2026"


def test_sections_open_and_close_by_default_as_designed():
    assert view.section_open("ATTENTION", 99, None)
    assert view.section_open("NO_DATA", 10, None) and not view.section_open("NO_DATA", 11, None)
    assert not view.section_open("NO_FINDINGS", 1, None)
    assert view.section_open("NO_FINDINGS", 1, {"NO_FINDINGS": True})
    assert not view.section_open("NO_DATA", 3, {"NO_DATA": False})
    assert view.section_open("NO_FINDINGS", 1, {}, forced=True)                     # a tile shows it open


def test_the_closed_no_findings_line_lists_ids_up_to_five_units():
    few = [{"unit": f"T_{i}"} for i in range(5)]
    assert view.no_findings_line(few) == "Normal en todos sus componentes: T_0, T_1, T_2, T_3, T_4"
    assert view.no_findings_line(few + [{"unit": "T_9"}]) == "Normal en todos sus componentes · ver las 6 unidades"


# --- Adaptive columns --------------------------------------------------------------------------------------------

def test_component_columns_adapt_to_the_clients_components():
    assert [view.column_mode(n) for n in (1, 2, 6, 8, 9)] == ["none", "columns", "columns", "columns", "chips"]


def test_two_components_give_one_glyph_cell_each(snapshot):
    model = view.fleet_model(snapshot)
    assert model["components"] == ["ENGINE", "TRANSMISSION"] and model["mode"] == "columns"
    cells = model["sections"][0]["rows"][0]["cells"]
    assert [(c["component"], c["status"]) for c in cells] == [("ENGINE", "ABNORMAL"), ("TRANSMISSION", "NORMAL")]


def test_one_component_has_no_component_columns_and_no_prefix_in_the_explanation(tmp_path, monkeypatch):
    snap = support.load(tmp_path, monkeypatch, component_codes=("ENGINE",))
    model = view.fleet_model(snap)
    row = model["sections"][0]["rows"][0]
    assert model["mode"] == "none" and "cells" not in row and "chips" not in row
    assert row["why"] == "Refrigeración" and row["also"] == ""
    table = ui.attention_table(model)
    headers = [support.text_of(th_) for th_ in support.find(table, lambda c: type(c).__name__ == "Th")]
    assert headers == ["Unidad", "Estado", "Prioridad", "Lo explica"]


def test_six_components_have_full_name_headers(tmp_path, monkeypatch):
    snap = support.load(tmp_path, monkeypatch, component_codes=("ENGINE", "TRANSMISSION", *support.EXTRA_COMPONENTS[:4]))
    table = ui.attention_table(view.fleet_model(snap))
    headers = [support.text_of(c) for c in support.find(table, lambda c: type(c).__name__ == "Th")]
    assert headers[1:7] == ["Motor", "Transmisión", "Convertidor de torque", "Diferencial", "Mando final", "Frenos"]


def test_more_than_eight_components_list_only_those_out_of_normal(tmp_path, monkeypatch):
    snap = support.load(tmp_path, monkeypatch, component_codes=("ENGINE", "TRANSMISSION", *support.EXTRA_COMPONENTS))
    model = view.fleet_model(snap)
    assert model["mode"] == "chips"
    rows = {r["unit"]: r for r in model["sections"][0]["rows"]}
    assert [c["component"] for c in rows["T_12"]["chips"]] == ["ENGINE"]
    assert [c["component"] for c in rows["T_13"]["chips"]] == ["ENGINE", "TRANSMISSION"] or \
        {c["component"] for c in rows["T_13"]["chips"]} == {"ENGINE", "TRANSMISSION"}
    table = ui.attention_table(model)
    headers = [support.text_of(c) for c in support.find(table, lambda c: type(c).__name__ == "Th")]
    assert headers == ["Unidad", "Componentes", "Estado", "Prioridad", "Lo explica"]


# --- Components: tiles, table and sections ------------------------------------------------------------------------

def test_tiles_are_equal_height_buttons_with_aria_pressed(snapshot):
    tiles = ui.fleet_tiles(view.fleet_model(snapshot), "NO_DATA")
    buttons = support.find(tiles, lambda c: type(c).__name__ == "Button")
    assert len(buttons) == 5
    pressed = {b.id["key"]: b.to_plotly_json()["props"]["aria-pressed"] for b in buttons}
    assert pressed == {"IMMEDIATE": "false", "SCHEDULE": "false", "WATCH": "false", "NO_FINDINGS": "false",
                       "NO_DATA": "true"}
    assert support.text_of(buttons[0]).replace("  ", " ") == "Revisar Ahora 1 unidad"


def test_every_state_has_its_own_glyph_shape_and_text_label():
    classes = {s: ui.glyph(s).className for s in view.STATUSES}
    assert len(set(classes.values())) == 4
    assert ui.glyph("ABNORMAL").to_plotly_json()["props"]["aria-label"] == "Anormal"          # alone: named
    assert ui.glyph("ABNORMAL", named=False).to_plotly_json()["props"]["aria-hidden"] == "true"  # in a chip: decorative
    chip = ui.status_chip("WARNING")
    assert "Advertencia" in support.text_of(chip) and chip.style["background"] == "#ffedd5"
    assert "Revisar ahora" in support.text_of(ui.priority_mark("IMMEDIATE"))


def test_sections_render_collapsible_lists_and_hide_empty_ones(snapshot):
    model = view.fleet_model(snapshot)
    page = ui.fleet_sections(model, {}, None, "")
    toggles = support.find(page, lambda c: type(c).__name__ == "Button" and getattr(c, "className", "") == "tg-toggle")
    assert [t_.to_plotly_json()["props"]["aria-expanded"] for t_ in toggles] == ["true", "false"]    # Sin Datos open
    only_attention = view.fleet_model(snapshot, search="T_12")
    assert len(support.find(ui.fleet_sections(only_attention, {}, None, "T_12"),
                            lambda c: getattr(c, "className", "") == "tg-toggle")) == 0
    assert "Ninguna unidad coincide con «zzz»" in support.text_of(
        ui.fleet_sections(view.fleet_model(snapshot, search="zzz"), {}, None, "zzz"))


def test_an_empty_attention_list_says_so(tmp_path, monkeypatch):
    snap = support.load(tmp_path, monkeypatch)
    model = view.fleet_model(snap)
    model["sections"] = [s for s in model["sections"] if s["key"] != "ATTENTION"]
    assert "Ninguna unidad requiere atención." in support.text_of(ui.fleet_sections(model, {}, None, ""))


# --- Header: paused feed and the one-component subtitle ---------------------------------------------------------------

def test_feed_banner_appears_on_the_fleet_tab_only_when_paused(tmp_path, monkeypatch):
    from dashboard.callbacks import telemetry_callbacks as cb

    support.load(tmp_path, monkeypatch, name="paused", feed_status="PAUSED")
    banner = cb.update_feed_banner("fleet-overview", "cda")
    assert "El feed de CDA está pausado" in support.text_of(banner) and "18-10-2026" in support.text_of(banner)
    assert cb.update_feed_banner("unit-detail", "cda") is None
    support.load(tmp_path, monkeypatch, name="active", feed_status="ACTIVE")
    assert cb.update_feed_banner("fleet-overview", "cda") is None


def test_the_subtitle_names_the_component_only_when_there_is_one(tmp_path, monkeypatch):
    from dashboard.callbacks import telemetry_callbacks as cb

    support.load(tmp_path, monkeypatch, name="one", component_codes=("ENGINE",))
    assert cb.update_page_subtitle("cda").endswith("· Componente monitoreado: Motor")
    support.load(tmp_path, monkeypatch, name="two")
    assert "Componente monitoreado" not in cb.update_page_subtitle("cda")


# --- Callbacks ---------------------------------------------------------------------------------------------------

def test_the_fleet_callback_renders_tiles_sections_and_subtitle(snapshot):
    from dashboard.callbacks.telemetry_callbacks import update_fleet_overview

    tiles, sections, subtitle = update_fleet_overview("fleet-overview", "cda", None, "", {})
    assert subtitle.startswith("5 unidades") and len(tiles.children) == 5
    assert "T_12" in support.text_of(sections)
    filtered = update_fleet_overview("fleet-overview", "cda", "NO_DATA", "", {})[1]
    assert "Último Dato" in support.text_of(filtered) and "T_12" not in support.text_of(filtered)
    assert "tg-toggle" in str(filtered)


def test_tile_and_section_clicks_toggle_state(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    class _Tile:
        triggered_id = {"type": ui.TILE_ID, "key": "WATCH"}
        triggered = [{"value": 1}]

    with patch.object(cb, "ctx", _Tile()):
        assert cb.toggle_fleet_filter([1], None) == "WATCH"
        assert cb.toggle_fleet_filter([1], "WATCH") is None                           # again clears it

    class _Rendered(_Tile):
        triggered = [{"value": 0}]

    with patch.object(cb, "ctx", _Rendered()), pytest.raises(Exception):
        cb.toggle_fleet_filter([0], None)                                             # rendered, not clicked

    class _Section:
        triggered_id = {"type": ui.SECTION_ID, "section": "NO_FINDINGS"}
        triggered = [{"value": 1}]

    with patch.object(cb, "ctx", _Section()):
        assert cb.toggle_fleet_section([1], {}, "cda", None, "") == {"NO_FINDINGS": True}
        assert cb.toggle_fleet_section([1], {"NO_FINDINGS": True}, "cda", None, "") == {"NO_FINDINGS": False}


def test_navigation_opens_the_clicked_component_or_the_one_that_explains(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    on_cell = cb.fleet_navigation_target({"type": ui.OPEN_ID, "unit": "T_12", "component": "TRANSMISSION", "slot": "c"})
    assert on_cell["unit"] == "T_12" and on_cell["component"] == "TRANSMISSION"
    on_row = cb.fleet_navigation_target({"type": ui.OPEN_ID, "unit": "T_15", "component": "", "slot": "unit"})
    assert on_row["unit"] == "T_15" and on_row["component"] is None                    # the detail picks the dominant
    assert cb.fleet_navigation_target(None) is None and cb.fleet_navigation_target("x") is None

    class _Click:
        triggered_id = {"type": ui.OPEN_ID, "unit": "T_15", "component": "", "slot": "why"}
        triggered = [{"value": 1}]

    with patch.object(cb, "ctx", _Click()):
        assert cb.navigate_from_fleet([1]) == ("unit-detail", on_row | {"unit": "T_15"})


def test_the_reader_language_changes_labels_not_codes(snapshot):
    with _english():
        model = view.fleet_model(snapshot)
        first = model["sections"][0]["rows"][0]
        assert first["status"] == "Abnormal" and first["priority"] == "Review now"
        assert first["why"] == "Engine › Refrigeración"                                # group names are reference data
        assert first["since"] == "abnormal for 4 days" and first["_status"] == "ABNORMAL"
        assert first["also"] == "" and model["sections"][0]["rows"][2]["also"] == "Transmission also in warning"
        assert view.tile_text("NO_DATA") == "No Data"
        assert "No unit matches “zzz”" in support.text_of(ui.fleet_sections(view.fleet_model(snapshot, search="zzz"), {}, None, "zzz"))


def test_header_knows_the_day_and_a_paused_feed(snapshot):
    assert view.data_until(snapshot) == date(2026, 10, 18) and not view.feed_paused(snapshot)


def test_every_label_key_exists_in_both_languages():
    import json
    from pathlib import Path

    keys = {f"telemetry_health.component_{c.lower()}" for c in view.COMPONENT_ORDER}
    for language in ("es", "en"):
        catalog = json.loads((Path("src/i18n/locales") / f"{language}.json").read_text(encoding="utf-8"))
        assert keys <= set(catalog)

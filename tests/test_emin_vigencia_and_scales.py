"""Histórico de Flota: "Vigencia y cobertura", the neutral gauge, the provenance rows of "Fuentes de Datos" and the
sentences of the methodology (spec_historial_flota_condition_model_answers.md, changes 3 and 4)."""

from types import SimpleNamespace

from dash import html

from dashboard.components import emin_fleet, emin_ui
from src.i18n import t

FRESH = {"alerts": {"age_days": 3, "last_record": "2026-12-13", "old": False},
         "events": {"age_days": 0, "last_record": "2026-12-16", "old": False},
         "hourmeter": {"age_days": 0, "last_record": "2026-12-16", "old": False},
         "maintenance": {"age_days": 1, "last_record": "2026-12-15", "old": False},
         "oil": {"age_days": 16, "last_record": "2026-11-30", "old": True}}


def _walk(component):
    yield component
    children = getattr(component, "children", None)
    for child in children if isinstance(children, (list, tuple)) else ([children] if children is not None else []):
        yield from _walk(child)


def _text(component) -> str:
    return " ".join(str(node) for node in _walk(component) if isinstance(node, str))


def _report(complete=False, unconfigured=("alert_coverage", "corrective"), freshness=FRESH, **model):
    condition_model = {"source_freshness": {"sources": freshness} if freshness is not None else None, **model}
    return {"cutoff": {"cutoff": "2026-12-16", "complete": complete}, "condition_model": condition_model,
            "_online": {"unconfigured": list(unconfigured), "evidence_as_of": "2026-12-17T21:08:01Z"}}


def test_freshness_is_read_as_published_and_none_when_absent():
    assert emin_ui.freshness_of(_report()) == FRESH
    assert emin_ui.freshness_of(_report(freshness=None)) is None
    assert emin_ui.freshness_of({"cutoff": {}}) is None and emin_ui.freshness_of(None) is None


def test_coverage_items_name_the_unconfigured_inputs_and_keep_unknown_keys():
    assert emin_ui.coverage_items(_report(unconfigured=("alert_coverage", "corrective", "downtime", "new_thing"))) == [
        "cobertura de alertas", "correctivas", "detenciones", "new_thing"]
    assert emin_ui.coverage_items({}) == []


def test_vigencia_block_lists_each_source_flags_the_old_one_and_shows_the_partial_week_chip():
    block = emin_ui.vigencia_block(_report(complete=False))
    text = _text(block)
    assert "Semana parcial" in text and "Vigencia de las fuentes" in text
    assert "Alertas al 13-12-2026" in text and "Aceite al 30-11-2026" in text and "antigua" in text
    assert "Cobertura limitada: cobertura de alertas, correctivas" in text
    items = {node.__dict__.get("data-source"): node.className for node in _walk(block)
             if getattr(node, "className", None) and "eh-vigencia__item" in node.className}
    assert items["oil"].endswith("--old") and not items["alerts"].endswith("--old") and len(items) == 5
    assert block.role == "note"


def test_vigencia_block_without_partial_week_and_without_anything_to_say():
    assert "Semana parcial" not in _text(emin_ui.vigencia_block(_report(complete=True)))
    assert emin_ui.vigencia_block(_report(complete=True, unconfigured=(), freshness=None)) is None
    only_chip = emin_ui.vigencia_block(_report(complete=False, unconfigured=(), freshness=None))
    assert "Semana parcial" in _text(only_chip) and "Vigencia de las fuentes" not in _text(only_chip)


def test_a_source_the_package_lists_without_a_record_reads_sin_registro():
    fresh = {**FRESH, "oil": {"age_days": None, "last_record": None, "old": False}}
    assert "Aceite: sin registro" in _text(emin_ui.vigencia_block(_report(freshness=fresh)))


def test_neutral_scale_gauge_places_the_marker_on_the_scale_and_clamps_it():
    gauge = lambda value: emin_ui.neutral_scale_gauge(value, 40, [10, 28], ["0", "10", "28", "40+"], description="d")
    marker = lambda g: next((n for n in _walk(g) if getattr(n, "className", None) == "eh-gauge__marker"), None)
    assert marker(gauge(14.0)).style == {"left": "35.00%"}
    assert marker(gauge(55.0)).style == {"left": "100.00%"} and marker(gauge(-3.0)).style == {"left": "0.00%"}
    assert marker(gauge(None)) is None
    ticks = [n for n in _walk(gauge(5)) if getattr(n, "className", None) == "eh-gauge__ticks"][0]
    assert [s.children for s in ticks.children] == ["0", "10", "28", "40+"]
    assert [s.style["left"] for s in ticks.children] == ["0.00%", "25.00%", "70.00%", "100.00%"]
    assert gauge(5).role == "img" and "eh-gauge__track--plain" in _text(str(gauge(5).to_plotly_json()))


def test_package_details_add_the_provenance_version_and_the_history_basis():
    bundle = SimpleNamespace(run="run-1", contract="coddi.emin.historical-dashboard.v5", published_at="2026-12-17T21:19:57+00:00",
                             manifest={"online": {"evidence_as_of": "2026-12-17T21:08:01Z"}})
    report = _report(provenance_version=2, provenance={"history_basis": "retrospective_occurrence_date"})
    text = _text(emin_ui.package_details(bundle, report))
    assert t("emin_view.package_provenance") in text and " 2" in text
    assert t("emin_view.history_basis_retrospective_occurrence_date") in text
    bare = _text(emin_ui.package_details(bundle, _report()))
    assert bare.count(t("emin_view.not_available")) >= 2          # a delivery without both says so, it does not invent them
    unknown = _text(emin_ui.package_details(bundle, _report(provenance={"history_basis": "something_else"})))
    assert "something_else" in unknown


def test_the_methodology_adds_the_stale_alerts_sentence_and_the_retrospective_one_only_for_that_basis():
    model = {"classification": {}, "provenance": {"history_basis": "retrospective_occurrence_date"}}
    text = _text(emin_fleet._how_it_works(model))
    assert t("emin_view.how_stale_alerts") in text and t("emin_view.how_retrospective") in text
    assert t("emin_view.how_average_daily") in text
    other = _text(emin_fleet._how_it_works({"classification": {}, "provenance": {"history_basis": "as_known"}}))
    assert t("emin_view.how_stale_alerts") in other and t("emin_view.how_retrospective") not in other


def test_ranking_headers_carry_the_scale_in_a_tooltip():
    head = emin_fleet._ranking_head()
    ths = {th.children: th for th in _walk(head) if isinstance(th, html.Th)}
    assert ths[t("emin_view.col_average")].title == t("emin_view.col_average_hint")
    assert ths[t("emin_view.col_rank")].title == t("emin_view.col_rank_hint")
    assert ths[t("emin_view.col_unit")].title is None
    assert t("emin_view.col_average") == "Promedio acumulado semanal" and "0–40+" in t("emin_view.col_average_hint")
    assert "no es el promedio histórico diario" in t("emin_view.col_average_hint").lower()


def test_each_average_is_named_with_its_scale_in_both_languages():
    from src.i18n import forced_language
    for lang, daily, cumulative in (("es", "Promedio histórico diario", "Promedio acumulado semanal"),
                                    ("en", "Daily historical average", "Weekly cumulative average")):
        with forced_language(lang):
            assert t("emin_view.col_average_daily") == daily and t("emin_view.tile_average_daily") == daily
            assert t("emin_view.col_average") == cumulative and t("emin_view.tile_average") == cumulative

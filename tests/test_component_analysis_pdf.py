"""Análisis por Componente > "Descargar PDF": the model built from the tab's own functions, the layout rules
(cards, age bar, rankings, table, compact mode, blocks), the page furniture and the fallbacks."""

from __future__ import annotations

import json
import re

import pandas as pd
import pytest
from reportlab.lib.colors import HexColor

from dashboard.callbacks import component_analysis_pdf_callbacks as cb
from dashboard.components import component_analysis_pdf as cp
from dashboard.components import component_palette as palette
from dashboard.components.pdf_common import NO_LOGOS, PdfLogos
from src.data import component_analysis as ca
from src.i18n import forced_language, load_catalog

fitz = pytest.importorskip("pymupdf")

TODAY = pd.Timestamp("2026-12-01").date()


# ---- A synthetic client ------------------------------------------------------------------------------------


def _breach(essay, threshold="Marginal", group="Desgaste", use=1):
    return {"essay": essay, "value": 1.0, "threshold": threshold, "limit": 1.0, "points": 1, "group": group,
            "use_for_classification": use, "direction": "upper"}


ESSAYS = [f"Ensayo {i:02d}" for i in range(24)]


def _sample(unit, days_ago, status="Normal", breaches=(), anomaly=None, previous=None, fleet="dozer", component="motor diesel",
            hours=1234.0):
    when = pd.Timestamp(TODAY) - pd.Timedelta(days=days_ago)
    return {
        "unitId": unit, "machineName": fleet, "componentName": component, "componentNameNormalized": "motor diesel",
        "sampleDate": when, "reportDate": when + pd.Timedelta(days=1),
        "previousSampleDate": pd.Timestamp(TODAY) - pd.Timedelta(days=previous) if previous is not None else pd.NaT,
        "report_status": status, "anomalyType": anomaly if anomaly is not None else (None if status != "Normal" else "Normal"),
        "componentHours": hours, "oilMeter": 321.0, "breached_essays": json.dumps(list(breaches)),
    }


def _frame(n_units: int = 12, n_essays: int = 6) -> pd.DataFrame:
    rows = []
    for i in range(n_units):
        status = "Anormal" if i % 6 == 0 else "Alerta" if i % 3 == 0 else "Normal"
        breaches = [] if status == "Normal" else [
            _breach(ESSAYS[(i + k) % n_essays], "Condenatorio" if (i + k) % 2 == 0 else "Marginal") for k in range(1 + i % 3)]
        age = 5 + 20 * (i % 6)                                         # 5, 25, 45, 65, 85, 105 days
        rows.append(_sample(f"U{i:03d}", age, status, breaches, "Desgaste de Componentes" if status != "Normal" else None,
                            previous=age + 30))
        rows.append(_sample(f"U{i:03d}", age + 30, "Normal"))           # the previous sample: Normal -> worsening
    return pd.DataFrame(rows)


def _source(frame=None, fleet="dozer") -> dict:
    frame = _frame() if frame is None else frame
    config = ca.load_config()
    rows = ca.build_component_rows(frame, config.spec("motor"), fleet)
    return {"rev": "x", "message": None, "component": "motor", "as_of": "2026-11-28", "fleet": fleet, "rows": rows}


def _build(source=None, **kwargs) -> cp.ComponentAnalysisPdf:
    kwargs.setdefault("today", TODAY)
    kwargs.setdefault("logos", NO_LOGOS)
    kwargs.setdefault("generated_on", "2026-12-01")
    return cb.build_component_analysis("acme", "dozer", "motor", source=source or _source(), **kwargs)


def _render(model) -> "fitz.Document":
    return fitz.open(stream=cp.render_component_analysis_pdf(model, compress=False), filetype="pdf")


def _text(document) -> str:
    return "\n".join(page.get_text() for page in document)


def _synthetic(n_tests: int, n_rows: int = 6, **kwargs) -> cp.ComponentAnalysisPdf:
    """A model with `n_tests` essay columns and `n_rows` rows, no data layer involved."""
    tests = tuple((f"E{i}", f"Ensayo {i}") for i in range(n_tests))
    rows = tuple(cp.TableRowPdf(
        unit=f"TDZ{r:03d}", component="Motor Diesel", estado=("Anormal", "Alerta", "Normal")[r % 3], anomaly="Desgaste de Componentes",
        essays_text="3 ensayos", levels_text="2 cond. · 1 marg.", sample_date="2026-11-16", days_text=f"{15 + r * 7} d",
        stale=r % 4 == 3, trend=("worsening", "unchanged", "improving", None)[r % 4], trend_text="Empeorando",
        trend_note="Antes: Normal", component_hours=None, oil_hours="594 h",
        levels={f"E{k}": ("Condenatorio" if (r + k) % 2 else "Marginal") for k in range(0, n_tests, 2)}) for r in range(n_rows))
    base = dict(
        client="ACME", fleet_title="Dozer", component_title="Motor", singular="motor", plural="motores",
        criticality="Criticidad del componente: Crítico", preview=True, data_date="2026-11-28", stale_days=90,
        cards=(cp.CardPdf("Motores", "square", 21, 100, "en la flota seleccionada", "#4B5563", "#4B5563"),
               cp.CardPdf("Anormal", "diamond", 2, 9.5, "10 % de los motores", palette.ANORMAL, palette.ANORMAL),
               cp.CardPdf("Alerta", "triangle", 2, 9.5, "10 % de los motores", palette.ALERTA_INK, palette.ALERTA),
               cp.CardPdf("Normal", "circle", 17, 81, "81 % de los motores", palette.NORMAL, palette.NORMAL),
               cp.CardPdf("Estado desactualizado", "clock", 4, 19, "con última muestra de más de 90 días",
                          palette.STALE_INK, palette.STALE, hatched=True)),
        age_title="Antigüedad de la última muestra", age_subtitle="Días desde la última muestra de cada motor",
        age=(cp.AgeSegmentPdf("30 días o menos: 12 (57 %)", 12, "12 · 57 %", palette.age_fills(4)[0]),
             cp.AgeSegmentPdf("31 a 60 días: 4 (19 %)", 4, "4 · 19 %", palette.age_fills(4)[1]),
             cp.AgeSegmentPdf("61 a 90 días: 0 (0 %)", 0, "0 · 0 %", palette.age_fills(4)[2]),
             cp.AgeSegmentPdf("Más de 90 días: 5 (24 %)", 5, "5 · 24 %", palette.STALE, stale=True)),
        age_note="Con más de 90 días, el estado puede no reflejar la condición actual del motor.",
        anomalies=cp.RankingPdf("Tipos de anomalía más frecuentes", "Motores en Alerta o Anormal",
                                (cp.RankRowPdf("Desgaste de Componentes", "3 · 1 anormal · 2 alerta",
                                               ((1, palette.ANORMAL), (2, palette.ALERTA)), 3),),
                                ((("Anormal", palette.ANORMAL)), ("Alerta", palette.ALERTA))),
        essays=cp.RankingPdf("Ensayos fuera de límite más frecuentes", "Motores en Alerta o Anormal",
                             (cp.RankRowPdf("Hierro", "4 muestras · 3 cond. · 1 marg.", ((3, palette.ANORMAL), (1, palette.ALERTA)), 4,
                                            chip="Desgaste"),),
                             (("Condenatorio", palette.ANORMAL), ("Marginal", palette.ALERTA)),
                             note="El condenatorio incluye valores críticos"),
        table_title="Qué explica el estado de cada motor", table_chip=f"{n_rows} de 21 motores", show_text="Anormal y Alerta",
        include_text="no incluidos", tests=tests, rows=rows, empty_message=None, generated_on="2026-12-01", logos=NO_LOGOS)
    base.update(kwargs)
    return cp.ComponentAnalysisPdf(**base)


# ---- Pure layout rules -------------------------------------------------------------------------------------


@pytest.mark.parametrize("n, compact", [(0, False), (8, False), (9, True), (18, True)])
def test_up_to_8_test_columns_keep_the_full_chips_and_more_use_the_compact_ones(n, compact):
    assert cp.is_compact(n) is compact


@pytest.mark.parametrize("n, sizes", [(6, [6]), (18, [18]), (19, [10, 9]), (36, [18, 18]), (37, [13, 12, 12])])
def test_more_than_18_test_columns_are_split_into_the_fewest_even_blocks_of_at_most_18(n, sizes):
    assert cp.test_blocks(n) == sizes and all(size <= 18 for size in sizes)


def test_segments_are_proportional_with_a_visible_minimum_of_6_px_and_a_gap_between_them():
    widths = cp.segment_widths([12, 4, 0, 4], 600)
    assert widths[2] == 0 and all(w > 0 for i, w in enumerate(widths) if i != 2)
    assert sum(widths) + cp.GAP_W * 2 == pytest.approx(600)
    assert widths[0] / widths[1] == pytest.approx(3.0, rel=1e-6)
    tiny = cp.segment_widths([1000, 1, 0, 0], 600)
    assert tiny[1] == pytest.approx(cp.MIN_SEGMENT_W) and sum(tiny) + cp.GAP_W == pytest.approx(600)
    assert cp.segment_widths([0, 0, 0, 0], 600) == [0, 0, 0, 0]


def test_counts_and_percentages_go_inside_a_segment_wide_enough_and_the_count_alone_when_tight():
    assert cp.inside_label(300, "12 · 57 %", "12") == "12 · 57 %"
    assert cp.inside_label(cp.INSIDE_TEXT_W - 1, "12 · 57 %", "12") == ""              # under about 40 px: legend only
    assert cp.inside_label(32, "1.234 · 100 %", "1.234") == "1.234"


@pytest.mark.parametrize("n_tests, first, compact", [(0, True, False), (4, True, False), (8, True, False), (9, True, True),
                                                      (12, True, True), (18, True, True), (18, False, True), (3, False, False)])
def test_column_widths_fill_the_page_and_give_every_test_column_enough_room(n_tests, first, compact):
    fixed, test_w = cp.column_widths(n_tests, first=first, compact=compact)
    assert sum(fixed) + test_w * n_tests == pytest.approx(cp.CONTENT_W, abs=0.5) or sum(fixed) + test_w * n_tests < cp.CONTENT_W
    assert sum(fixed) + test_w * n_tests <= cp.CONTENT_W + 0.5
    if compact:
        assert test_w >= cp.MIN_TEST_COL_PX * 0.75 - 1e-6                                # at least 30 px
    elif n_tests:
        assert test_w >= 34 - 1e-6                                                       # room for a "Cond." chip


def test_a_long_test_name_is_cut_in_two_rotated_lines_and_flagged():
    lines, cut = cp.rotated_lines("Índice de contaminación por partículas metálicas de desgaste en suspensión del aceite lubricante")
    assert len(lines) == 2 and cut and lines[-1].endswith("…")
    assert cp.rotated_lines("Hierro") == (["Hierro"], False)


def test_the_file_name_is_the_component_the_fleet_and_the_data_date():
    assert cb.pdf_filename("Motor", "dozer", "2026-11-28") == "Analisis-Motor_dozer_2026-11-28.pdf"
    assert cb.pdf_filename("Transmisión", "Rock Drilling Machine", "2026-11-28") == "Analisis-Transmision_Rock-Drilling-Machine_2026-11-28.pdf"


def test_generate_names_the_file_after_the_component_the_fleet_and_the_data_date(monkeypatch):
    monkeypatch.setattr(cb, "build_source", lambda client, fleet, component: _source())
    pdf, name = cb.generate_component_analysis_pdf("acme", "dozer", "motor")
    assert pdf.startswith(b"%PDF") and name == "Analisis-Motor_Dozer_2026-11-28.pdf"


def test_the_button_is_enabled_only_with_a_fleet_and_data():
    assert cb.can_export(_source()) is True
    assert cb.can_export({"message": "component_analysis.seleccione_una_flota", "rows": []}) is False
    assert cb.can_export({"message": None, "rows": []}) is False
    assert cb.can_export(None) is False


# ---- The page ----------------------------------------------------------------------------------------------


def test_page_one_has_the_header_tags_cards_age_bar_rankings_and_the_footer():
    document = _render(_synthetic(6))
    assert round(document[0].rect.width) == 842 and round(document[0].rect.height) == 595
    page = " ".join(document[0].get_text().split())                    # captions wrap: compare the flat text
    for expected in ("ANÁLISIS POR COMPONENTE", "Análisis de Motor", "VISTA PREVIA", "Criticidad del componente: Crítico",
                     "Cliente:", "ACME", "Flota:", "Dozer", "Datos al", "2026-11-28 (último reporte validado)",
                     "El estado corresponde a la última muestra de cada motor",
                     "MOTORES", "ANORMAL", "ALERTA", "NORMAL", "ESTADO DESACTUALIZADO", "en la flota seleccionada",
                     "10 % de los motores", "81 % de los motores", "con última muestra de más de 90 días",
                     "Antigüedad de la última muestra", "12 · 57 %", "30 días o menos: 12 (57 %)",
                     "61 a 90 días: 0 (0 %)", "Más de 90 días: 5 (24 %)",
                     "Con más de 90 días, el estado puede no reflejar la condición actual del motor.",
                     "Tipos de anomalía más frecuentes", "3 · 1 anormal · 2 alerta", "Ensayos fuera de límite más frecuentes",
                     "Hierro", "Desgaste", "4 muestras · 3 cond. · 1 marg.", "El condenatorio incluye valores críticos",
                     "Análisis de Motor · Dozer · Datos al 2026-11-28 · Vista en desarrollo: los criterios y cálculos pueden cambiar",
                     "Generado 2026-12-01", "Página 1 de 2"):
        assert expected in page, expected
    assert "Qué explica el estado" not in page                       # the table starts on the next page


def test_the_explanatory_paragraph_under_the_title_is_not_in_the_pdf():
    text = _text(_render(_synthetic(6)))
    assert "Estado actual de los motores de la flota seleccionada" not in text


def test_the_table_has_its_title_chip_settings_legend_columns_and_notes():
    document = _render(_synthetic(6))
    page = document[1].get_text()
    for expected in ("Qué explica el estado de cada motor", "6 de 21 motores", "Mostrar:", "Anormal y Alerta",
                     "Ensayos que no afectan el estado:", "no incluidos", "Nivel del ensayo:", "Cond.", "Condenatorio", "Marg.",
                     "Marginal", "(el condenatorio incluye valores críticos)", "el ensayo no está fuera de límite",
                     "Unidad", "Estado", "Tipo de", "anomalía", "Última", "muestra", "TDZ000", "Motor Diesel", "Anormal", "Alerta",
                     "Normal", "3 ensayos", "2 cond. · 1 marg.", "2026-11-16", "15 d", "Empeorando", "Antes: Normal", "594 h",
                     "Ensayo 0", "Ensayo 5", "Mostrando 1–6 de 6.", "vs Muestra Anterior",
                     "Más de 90 d de antigüedad se marca con borde discontinuo y un reloj."):
        assert expected in page, expected
    assert "C = condenatorio" not in page                              # full chips, no compact legend


def test_with_more_than_8_test_columns_the_chips_shrink_to_C_and_M_with_a_legend():
    page = _render(_synthetic(12))[1].get_text()
    assert "C = condenatorio · M = marginal" in page
    assert not re.search(r"\bCond\.\s*\n?\s*Cond\.", page)
    assert page.count("Cond.") <= 2                                     # only the legend names "Cond."


def test_more_than_18_test_columns_make_blocks_that_repeat_unit_and_estado_only():
    document = _render(_synthetic(25, n_rows=4))
    text = _text(document)
    assert "Ensayos fuera de límite: bloque 2 de 2" in text
    pages_with_unit_rows = [i for i, page in enumerate(document) if "TDZ000" in page.get_text()]
    assert len(pages_with_unit_rows) == 2                               # both blocks repeat the unit
    first, second = (document[i].get_text() for i in pages_with_unit_rows)
    assert "Última" in first and "Última" not in second                 # the other columns only in the first block
    assert "Ensayo 0" in first and "Ensayo 24" in second and "Ensayo 24" not in first


def test_the_header_row_repeats_on_every_page_and_a_row_never_splits():
    document = _render(_synthetic(6, n_rows=40))
    table_pages = [page.get_text() for page in document if "TDZ0" in page.get_text()]
    assert len(table_pages) >= 2
    assert all("Unidad" in page for page in table_pages)
    full = _text(document)
    for r in range(40):
        assert full.count(f"TDZ{r:03d}") == 1                           # once: never cut across two pages


def test_a_table_that_cannot_open_with_two_rows_starts_on_a_new_page():
    """Page 1 filled by long rankings: the table title is not stranded at the foot of a page."""
    essays = tuple(cp.RankRowPdf(f"Ensayo {i}", "1 muestra · 1 cond. · 0 marg.", ((1, palette.ANORMAL),), 1, chip="Desgaste")
                   for i in range(5))
    model = _synthetic(6, essays=cp.RankingPdf("Ensayos fuera de límite más frecuentes", "Motores en Alerta o Anormal", essays,
                                               (("Condenatorio", palette.ANORMAL),)))
    document = _render(model)
    holder = next(i for i, page in enumerate(document) if "Qué explica el estado" in page.get_text())
    assert "TDZ000" in document[holder].get_text() and "TDZ001" in document[holder].get_text()


def test_the_pages_after_the_first_have_the_running_header_without_logos():
    document = _render(_synthetic(6))
    second = document[1].get_text()
    assert "ANÁLISIS POR COMPONENTE" in second and "Análisis de Motor · Dozer" in second and "ACME · Datos al 2026-11-28" in second
    assert "Página 2 de 2" in second and not document[1].get_images()


def test_once_the_tab_leaves_preview_the_tag_and_the_footer_note_go_away():
    text = _text(_render(_synthetic(6, preview=False)))
    assert "VISTA PREVIA" not in text and "Vista en desarrollo" not in text
    assert "Criticidad del componente: Crítico" in text


def test_no_placeholder_and_nothing_under_12_px():
    document = _render(_synthetic(12))
    text = _text(document)
    for placeholder in ("[Cliente]", "[ Logo", "Mockup"):
        assert placeholder not in text
    sizes = {round(span["size"], 1) for page in document for block in page.get_text("dict")["blocks"]
             for line in block.get("lines", []) for span in line["spans"] if span["text"].strip()}
    assert min(sizes) >= 8.95


def test_without_a_client_logo_the_client_name_stands_in_and_the_pdf_still_builds():
    assert len(_render(_synthetic(6, logos=PdfLogos(client_name="ACME")))) == 2


def test_an_empty_mostrar_selection_prints_the_screens_message_instead_of_a_table():
    model = _synthetic(6, rows=(), empty_message="No hay motores que coincidan con la opción elegida en «Mostrar».")
    text = _text(_render(model))
    assert "No hay motores que coincidan" in text and "TDZ" not in text


def test_the_palette_tokens_are_what_the_page_paints():
    """The colors of the condition tokens and the age ranges are in the page's drawing commands."""
    document = fitz.open(stream=cp.render_component_analysis_pdf(_synthetic(6), compress=False), filetype="pdf")
    stream = b"\n".join(document.xref_stream(xref) or b"" for xref in range(1, document.xref_length())).decode("latin-1")
    painted = [tuple(float(v) for v in m.groups()) for m in re.finditer(r"([\d.]+) ([\d.]+) ([\d.]+) (?:rg|RG)", stream)]

    def used(hex_color):
        target = HexColor(hex_color)
        return any(abs(r - target.red) < 0.004 and abs(g - target.green) < 0.004 and abs(b - target.blue) < 0.004
                   for r, g, b in painted)

    for token in (palette.ANORMAL, palette.ALERTA, palette.NORMAL, palette.STALE, palette.STALE_HATCH,
                  *palette.age_fills(4)[:3], palette.ANORMAL_TINT, palette.ALERTA_TINT):
        assert used(token), token


# ---- The model equals the screen ---------------------------------------------------------------------------


def test_the_model_counts_and_rankings_are_the_tabs_own():
    source = _source()
    model = _build(source)
    rows = source["rows"]
    counts = ca.estado_counts(rows)
    assert [c.count for c in model.cards] == [len(rows), counts["Anormal"], counts["Alerta"], counts["Normal"],
                                              ca.stale_count(rows, ca.load_config(), TODAY)]
    assert [s.count for s in model.age] == [b["count"] for b in ca.age_buckets(rows, ca.load_config(), TODAY)]
    assert [r.name for r in model.anomalies.rows] == [e["type"] for e in ca.anomaly_counts(rows, unclassified="Sin clasificar")]
    assert [r.total for r in model.essays.rows] == [e["n"] for e in ca.essay_counts(rows)]
    assert [key for key, _ in model.tests] == [e["essay"] for e in ca.essay_counts(rows)]
    assert [c.symbol for c in model.cards] == ["square", "diamond", "triangle", "circle", "clock"]
    assert model.cards[1].caption.endswith("% de los motores") and "%" in model.cards[2].caption


def test_the_table_rows_follow_the_screens_order_sort_and_mostrar():
    source = _source()
    config = ca.load_config()
    for show in ("alerta_anormal", "anormal", "todos"):
        shown = ca.shown_rows(source["rows"], show)
        expected = ca.matrix_rows(shown, config, include_all=False, today=TODAY)
        model = _build(source, show=show)
        assert [(r.unit, r.estado) for r in model.rows] == [(r["unit_id"], r["estado"]) for r in expected]
        assert model.table_chip == f"{len(shown)} de {len(source['rows'])} motores"
    for sort in ({"col": "unit", "dir": "desc"}, {"col": "last", "dir": "asc"}, {"col": "trend", "dir": "desc"}):
        expected = ca.sort_matrix(ca.matrix_rows(ca.shown_rows(source["rows"], "todos"), config, today=TODAY),
                                  sort["col"], sort["dir"] == "desc")
        model = _build(source, show="todos", view={"sort": sort})
        assert [r.unit for r in model.rows] == [r["unit_id"] for r in expected]


def test_the_settings_of_the_table_are_stated_and_the_checkbox_changes_the_columns():
    source = _source(_frame(n_essays=3))
    for row in source["rows"]:                                          # one essay that does not take part in the state
        row["breaches"] = [*row["breaches"], {"essay": "Silicio", "level": "Marginal", "group": "Contaminante", "counts": False}] \
            if row["estado"] != "Normal" else row["breaches"]
    off, on = _build(source, include_all=False), _build(source, include_all=True)
    assert off.include_text == "no incluidos" and on.include_text == "incluidos"
    assert "Silicio" not in [key for key, _ in off.tests] and "Silicio" in [key for key, _ in on.tests]
    assert _build(source, show="todos").show_text == "Todos" and off.show_text == "Anormal y Alerta"


def test_the_row_texts_are_the_screens_own():
    model = _build(_source(), show="todos")
    worsening = next(r for r in model.rows if r.trend == "worsening")
    assert worsening.trend_text == "Empeorando" and worsening.trend_note == "Antes: Normal"
    assert re.fullmatch(r"\d+ d", worsening.days_text) and re.fullmatch(r"[\d.]+ h", worsening.oil_hours)
    stale = [r for r in model.rows if r.stale]
    assert stale and all(int(r.days_text.split()[0]) > 90 for r in stale)
    assert all(r.anomaly is None for r in model.rows if r.estado == "Normal")
    assert all(r.component == "Motor Diesel" for r in model.rows)


def test_the_title_nouns_and_criticality_follow_the_selected_component():
    config = ca.load_config()
    frame = _frame()
    frame["componentNameNormalized"] = "transmision"
    rows = ca.build_component_rows(frame, config.spec("transmision"), "dozer")
    source = {"rev": "x", "message": None, "component": "transmision", "as_of": "2026-11-28", "fleet": "dozer", "rows": rows}
    model = cb.build_component_analysis("acme", "dozer", "transmision", source=source, today=TODAY, logos=NO_LOGOS,
                                        generated_on="2026-12-01")
    assert (model.component_title, model.singular, model.plural) == ("Transmisión", "transmisión", "transmisiones")
    assert model.cards[0].label == "Transmisiones" and model.table_title == "Qué explica el estado de cada transmisión"
    assert "de las transmisiones" in model.cards[1].caption or "las transmisiones" in model.cards[1].caption
    assert model.criticality == "Criticidad del componente: " + model.criticality.split(": ")[1]
    text = _text(_render(model))
    assert "Análisis de Transmisión" in text and "cada transmisión" in text


def test_a_click_sends_the_file_and_a_failure_shows_the_error_instead(monkeypatch):
    from dash.exceptions import PreventUpdate

    monkeypatch.setattr(cb, "build_source", lambda client, fleet, component: _source())
    data, feedback = cb.download_response(1, "acme", "dozer", "motor", "alerta_anormal", False, None)
    assert feedback is None and data["filename"] == "Analisis-Motor_Dozer_2026-11-28.pdf"
    with pytest.raises(PreventUpdate):
        cb.download_response(0, "acme", "dozer", "motor", None, False, None)
    monkeypatch.setattr(cb, "build_source", lambda client, fleet, component: {"message": "component_analysis.seleccione_una_flota", "rows": []})
    data, feedback = cb.download_response(1, "acme", None, "motor", None, False, None)           # no Flota selected
    assert data is None and "No se pudo generar el PDF del análisis por componente" in feedback.children
    monkeypatch.setattr(cb, "generate_component_analysis_pdf", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    data, feedback = cb.download_response(1, "acme", "dozer", "motor", None, False, None)
    assert data is None and feedback.color == "danger"


def test_no_fleet_or_no_data_is_nothing_to_export():
    with pytest.raises(cb.NothingToExport):
        cb.build_component_analysis("acme", None, "motor", source={"message": "component_analysis.seleccione_una_flota", "rows": []})
    with pytest.raises(cb.NothingToExport):
        cb.build_component_analysis("acme", "dozer", "motor", source={"message": None, "rows": []})


def test_without_a_fleet_name_the_title_says_all_the_fleets():
    model = cb.build_component_analysis("acme", "", "motor", source=_source(), today=TODAY, logos=NO_LOGOS)
    assert model.fleet_title == "Todas las flotas"


def test_labels_follow_the_language_and_dates_stay_iso():
    with forced_language("en"):
        model = _build(_source())
        text = _text(_render(model))
    assert "Generated 2026-12-01" in text and "Page 1 of" in text and "2026-11-28" in text


def test_the_pdf_of_a_real_looking_source_renders_end_to_end():
    pdf = cp.render_component_analysis_pdf(_build(_source(_frame(n_units=60, n_essays=20)), show="todos", include_all=True))
    document = fitz.open(stream=pdf, filetype="pdf")
    assert pdf.startswith(b"%PDF") and len(document) >= 3
    for number in range(1, len(document) + 1):
        assert f"Página {number} de {len(document)}" in document[number - 1].get_text()


def test_every_new_translation_key_exists_in_both_catalogs():
    es, en = load_catalog("es"), load_catalog("en")
    keys = {k for k in es if k.startswith("component_pdf.")} | {
        "component_analysis.descargar_pdf", "component_analysis.generando_pdf", "component_analysis.error_pdf"}
    assert keys and keys <= set(en) and keys <= set(es)

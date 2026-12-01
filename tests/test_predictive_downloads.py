"""Predictivo downloads: the whole-fleet PDF (Resumen), the raw-evidence .xlsx (Evidencia) and "Ver reporte".

PDF: model -> A4 landscape pages, furniture, pagination, state grouping and colours. Excel: sheet layout, window,
variables and file names. Ver reporte: Reportabilidad opened filtered by unit. The pure parts run on synthetic
data; the end-to-end ones on the local Capstone mirror and skip when it is absent."""

from __future__ import annotations

import io
import re
from datetime import datetime, timezone

import numpy as np
import openpyxl
import pandas as pd
import pytest

from dashboard import report_files
from dashboard.callbacks import predictive_downloads_callbacks as cb
from dashboard.callbacks import reporting_callbacks as rc
from dashboard.components import predictive_charts as charts
from dashboard.components import predictive_downloads_ui as ui
from dashboard.components import predictive_evidence_export as ex
from dashboard.components import predictive_fleet_pdf as pdf
from dashboard.components.pdf_common import NO_LOGOS
from dashboard.components.predictive_state import RISK_LEVEL_NO_DATA_COLOR, RISK_LEVEL_STYLE
from dashboard.components.reporting_views import unit_link
from dashboard.tabs import tab_predictive_overview as overview
from src.data import report_store
from src.data.report_store import ReportStore

fitz = pytest.importorskip("pymupdf")


@pytest.fixture(scope="module", autouse=True)
def dash_app():
    """The pages (`dash.register_page`) and `dash.get_relative_path` need the app to exist."""
    import dashboard.app as dashboard_app

    return dashboard_app.app

# ---------------------------------------------------------------------------
# A synthetic fleet
# ---------------------------------------------------------------------------

MODES = tuple((f"mode_{i}", label) for i, label in enumerate((
    "Falla de Lubricación", "Contaminación por Refrigerante", "Degradación de Aceite", "Falla de Turbocompresor",
    "Desgaste de Cojinetes", "Desbalance Térmico entre Bancos", "Combustión / Inyectores",
    "Blow-by / Desgaste de Anillos", "Desgaste Abrasivo", "Desgaste Acelerado")))
LEVELS = ("Saludable", "Monitoreo", "Prioridad alta", "Critico", None)


def _rows(counts=(("Anormal", 5), ("Alerta", 7), ("Normal", 37), ("Sin Datos", 1))):
    rows, n = [], 30
    for state, count in counts:
        for k in range(count):
            modes = {key: (None if (n + i) % 11 == 0 else float((n * 7 + i * 3) % 90), LEVELS[(n + i) % len(LEVELS)])
                     for i, (key, _) in enumerate(MODES)}
            rows.append(pdf.UnitRow(f"CA-{n}", state, None if n % 17 == 0 else 60.0 - k * 0.7 - (n % 3) * 0.01,
                                    None if n % 19 == 0 else 1000.0 + n * 137.0, modes))
            n += 1
    return tuple(rows)


def _scatter(rows):
    points = tuple(pdf.ScatterPoint(r.unit, 5.0 + (i * 7) % 85, 4.0 + (i * 11) % 60, r.state)
                   for i, r in enumerate(rows) if r.state in pdf.STATES)
    return pdf.ScatterChart(points, (0.0, 92.0), (0.0, 70.0), "Ranking 7 días", "Ranking 90 días", (50.0, 50.0))


def _long(rows):
    grid = tuple(float(x) for x in range(0, 35001, 5000))
    series = tuple(
        pdf.CurveSeries(r.unit, tuple(float(h) for h in range(0, 30001, 5000)),
                        tuple(float(h) * (20 + i) for h in range(0, 30001, 5000)), r.state)
        for i, r in enumerate(rows) if r.state in pdf.STATES)
    return pdf.LongChart(series, 35_000.0, 1_200_000.0, 5_000.0, 200_000.0, grid,
                         tuple(g * 20.0 for g in grid), tuple(g * 33.0 for g in grid))


def _model(rows=None, **kwargs) -> pdf.PredictiveFleetPdf:
    rows = _rows() if rows is None else rows
    base = dict(client_name="Capstone", component_title="Motor", model_date="2026-11-22", generated_on="2026-12-01",
                scatter=_scatter(rows), long=_long(rows), modes=MODES, rows=rows, logos=NO_LOGOS)
    base.update(kwargs)
    return pdf.PredictiveFleetPdf(**base)


def _doc(model) -> "fitz.Document":
    return fitz.open(stream=pdf.render_predictive_fleet_pdf(model, compress=False), filetype="pdf")


def _spans(page):
    return [span for block in page.get_text("dict")["blocks"] if block["type"] == 0
            for line in block["lines"] for span in line["spans"]]


# ---------------------------------------------------------------------------
# PDF: file, furniture, pages
# ---------------------------------------------------------------------------


def test_pdf_is_a4_landscape_with_the_three_sections():
    doc = _doc(_model())
    assert doc.page_count >= 3
    assert all(round(p.rect.width) == 842 and round(p.rect.height) == 595 for p in doc)
    assert "Posición en la flota — Corto Plazo" in doc[0].get_text()
    assert "Posición en la flota — Largo Plazo" in doc[1].get_text()
    assert "Riesgo por modo de falla — Motor" in doc[2].get_text()


def test_every_page_has_the_running_header_the_footer_and_page_numbers():
    doc = _doc(_model())
    total = doc.page_count
    for number, page in enumerate(doc, start=1):
        text = page.get_text()
        assert "Informe predictivo · Motor · Flota · Capstone" in text
        assert "Generado 2026-12-01 · Capstone · Ventana de análisis: 90 días" in text
        assert f"Página {number} de {total}" in text


def test_nothing_is_drawn_within_10_mm_of_a_page_edge():
    from dashboard.components.pdf_common import resolve_logos

    model = _model(logos=resolve_logos("capstone"))
    doc = _doc(model)
    edge = 10 * 72 / 25.4
    for page in doc:
        boxes = [fitz.Rect(s["bbox"]) for s in _spans(page)] + [fitz.Rect(i["bbox"]) for i in page.get_image_info()]
        for box in boxes:
            assert box.x0 >= edge - 0.5 and box.x1 <= page.rect.width - edge + 0.5, box
            assert box.y0 >= edge - 0.5 and box.y1 <= page.rect.height - edge + 0.5, box


def test_page_one_titles_pills_and_footnote():
    page = _doc(_model())[0]
    text = page.get_text()
    for expected in ("Estado de flota — Motor",
                     "Resumen de riesgo operacional por unidad · componente motor · Datos predictivos al 2026-11-22",
                     "Ranking 7 días vs ranking 90 días. Se destacan y etiquetan las unidades en estado Anormal y Alerta.",
                     "Anormal (5)", "Alerta (7)", "Normal (37)",
                     "Mejor en la última semana", "Crítica sostenida", "Peor en la última semana", "Zona saludable",
                     "Ranking 7 días", "Ranking 90 días",
                     "El nivel de riesgo de estos marcadores es el estado propio de esta vista (corto plazo)"):
        assert expected in re.sub(r"\s+", " ", text), expected


def test_only_anormal_and_alerta_units_are_labelled_on_the_charts():
    rows = _rows()
    doc = _doc(_model(rows))
    flagged = {r.unit for r in rows if r.state in ("Anormal", "Alerta")}
    quiet = {r.unit for r in rows if r.state == "Normal"}
    for page in (doc[0], doc[1]):
        words = set(re.findall(r"CA-\d+", page.get_text()))
        assert flagged <= words
        assert not (quiet & words)


def test_page_two_counts_axes_and_the_zone_captions():
    text = re.sub(r"\s+", " ", _doc(_model())[1].get_text())
    for expected in ("Ranking acumulado ajustado vs horas de componente, una serie por unidad.", "Horas de componente",
                     "Ranking acumulado ajustado", "35.000", "1.200.000", "5.000", "200.000", "Anormal (5)",
                     "Las curvas Normal se muestran atenuadas y sin etiqueta;"):
        assert expected in text, expected
    assert "Anormal" in text and "Alerta" in text and "Normal" in text


def test_chart_page_without_a_curve_says_so_instead_of_drawing():
    doc = _doc(_model(long=None))
    assert "no tiene curva acumulada" in doc[1].get_text()
    assert doc.page_count >= 3


def test_labels_never_overlap_markers_or_each_other_even_when_crowded():
    anchors = [(100.0 + (i % 3) * 4, 100.0 + (i // 3) * 3, 6.0, f"CA-{i}") for i in range(9)]
    rects = pdf.place_labels(anchors, (0, 0, 400, 400), obstacles=[pdf._circle_rect(x, y, r) for x, y, r, _ in anchors])
    assert len(rects) == len(anchors)                          # a label is never dropped
    placed = [r for r in rects]
    clear = sum(1 for i, a in enumerate(placed) for b in placed[i + 1:] if pdf._overlap(a, b) == 0)
    assert clear == len(placed) * (len(placed) - 1) // 2       # no two labels overlap


def test_a_lone_label_sits_beside_its_marker():
    (rect,) = pdf.place_labels([(200.0, 200.0, 7.0, "CA-80")], (0, 0, 400, 400))
    assert rect[0] >= 207.0 and abs((rect[1] + rect[3]) / 2 - 200.0) < 1.0     # right of the marker, centred on it


# ---------------------------------------------------------------------------
# PDF: the matrix
# ---------------------------------------------------------------------------


def test_matrix_groups_come_in_state_order_sorted_by_90_day_average_then_unit():
    rows = (pdf.UnitRow("CA-10", "Alerta", 40.0, 1.0), pdf.UnitRow("CA-9", "Alerta", 40.0, 1.0),
            pdf.UnitRow("CA-2", "Normal", 10.0, 1.0), pdf.UnitRow("CA-3", "Anormal", 30.0, 1.0),
            pdf.UnitRow("CA-4", "Anormal", 55.0, 1.0), pdf.UnitRow("CA-5", "Alerta", 41.0, 1.0),
            pdf.UnitRow("CA-6", "Normal", None, 1.0))
    groups = pdf.sorted_groups(rows)
    assert [state for state, _ in groups] == ["Anormal", "Alerta", "Normal"]            # no "Sin datos" group without units
    assert [r.unit for r in groups[0][1]] == ["CA-4", "CA-3"]
    assert [r.unit for r in groups[1][1]] == ["CA-5", "CA-9", "CA-10"]                  # ties by unit, natural order
    assert [r.unit for r in groups[2][1]] == ["CA-2", "CA-6"]                           # no average sorts last


def test_sin_datos_group_comes_last_and_only_when_a_unit_has_that_state():
    groups = pdf.sorted_groups(_rows())
    assert [state for state, _ in groups] == ["Anormal", "Alerta", "Normal", "Sin Datos"]
    assert [len(members) for _, members in groups] == [5, 7, 37, 1]
    assert [state for state, _ in pdf.sorted_groups(_rows((("Normal", 3),)))] == ["Normal"]


def test_band_texts_and_group_counts_are_in_the_matrix():
    text = "".join(p.get_text() for p in _doc(_model()))
    for expected in ("ANORMAL · 5 unidades", "ALERTA · 7 unidades", "NORMAL · 37 unidades", "SIN DATOS · 1 unidad"):
        assert expected in text
    order = [re.search(rf"(?<![A-Z]){band} ·", text).start() for band in ("ANORMAL", "ALERTA", "NORMAL", "SIN DATOS")]
    assert order == sorted(order)


def test_matrix_columns_in_order_without_a_state_column():
    text = re.sub(r"\s+", " ", _doc(_model())[2].get_text())
    legend, header = text.split("Sin dato", 1)
    for label in ("Saludable", "Monitoreo", "Prioridad alta", "Crítico"):
        assert label in legend
    labels = ["Unidad", "Prom. 90 d", "Horas comp.", *(label for _key, label in MODES)]
    positions = [header.index(label) for label in labels]
    assert positions == sorted(positions)                   # the 3 fixed columns, then the 10 modes in the screen's order
    assert "Estado" not in header.split("Falla de Lubricación")[0]    # no per-row state column: the bands carry it


def test_hours_use_a_comma_thousands_separator_and_scores_are_integers():
    text = _doc(_model())[2].get_text()
    assert re.search(r"\b\d{2},\d{3}\b|\b\d,\d{3}\b", text)
    assert "." not in "".join(re.findall(r"\b\d+,\d{3}\b", text))


def test_matrix_type_sizes_meet_the_minimums():
    doc = _doc(_model())
    for page in list(doc)[2:]:
        for span in _spans(page):
            if span["text"].strip() and span["size"] > 0:
                assert span["size"] >= 8.25 - 0.01, span


def test_cell_colours_are_the_on_screen_levels_and_critical_cells_are_bold():
    doc = _doc(_model())
    fills = set()
    for page in list(doc)[2:]:
        for d in page.get_drawings():
            if d.get("fill") is not None:
                fills.add(tuple(round(c * 255) for c in d["fill"]))
    wanted = {tuple(int(RISK_LEVEL_STYLE[level]["cell_bg"][i:i + 2], 16) for i in (1, 3, 5)) for level in RISK_LEVEL_STYLE}
    wanted.add(tuple(int(RISK_LEVEL_NO_DATA_COLOR[i:i + 2], 16) for i in (1, 3, 5)))
    assert all(any(max(abs(a - b) for a, b in zip(w, f)) <= 1 for f in fills) for w in wanted)
    bold_sizes = [s for page in list(doc)[2:] for s in _spans(page) if "Bold" in s["font"] and s["text"].strip().isdigit()]
    assert bold_sizes                                                                    # Prioridad alta / Crítico scores


def test_matrix_flows_onto_more_pages_repeating_the_header_and_never_ending_on_a_band():
    rows = _rows((("Anormal", 14), ("Alerta", 19), ("Normal", 61), ("Sin Datos", 3)))
    doc = _doc(_model(rows))
    matrix_pages = list(doc)[2:]
    assert len(matrix_pages) >= 3
    for page in matrix_pages:
        text = re.sub(r"\s+", " ", page.get_text())
        assert "Prom. 90 d" in text and "Horas comp." in text and "Desgaste Acelerado" in text     # header on every page
    first = pdf.paginate_matrix(pdf.sorted_groups(rows), 24, 31)
    assert len(first) == len(matrix_pages)
    assert all(page[-1][0] != "band" for page in first)
    assert sum(1 for page in first for item in page if item[0] == "row") == len(rows)


def test_paginate_moves_a_trailing_band_to_the_next_page_and_continues_a_split_group():
    groups = pdf.sorted_groups(_rows((("Anormal", 3), ("Alerta", 6))))
    pages = pdf.paginate_matrix(groups, 4, 5)       # band + 3 rows fill page 1; the Alerta band must not sit alone below them
    assert [item[0] for item in pages[0]] == ["band", "row", "row", "row"]
    assert pages[1][0][:2] == ("band", "Alerta") and pages[1][0][3] is False
    pages = pdf.paginate_matrix(groups, 6, 4)       # Alerta starts on page 1 and carries on: its band is repeated
    assert pages[1][0][0] == "band" and pages[1][0][1] == "Alerta" and pages[1][0][3] is True
    assert pages[1][0][2] == 6                      # still the group's total


def test_empty_fleet_still_produces_the_report():
    doc = _doc(_model(rows=(), scatter=None, long=None))
    assert doc.page_count >= 3
    assert "No hay unidades para mostrar" in doc[2].get_text()


def test_band_colours_follow_the_failure_mode_tables_state_badges():
    for state in ("Anormal", "Alerta", "Normal"):
        expected = overview._status_colors(state)
        assert (pdf.BAND_STYLE[state]["bg"], pdf.BAND_STYLE[state]["ink"]) == (expected["bg"], expected["text"])


# ---------------------------------------------------------------------------
# PDF: axis helpers and names
# ---------------------------------------------------------------------------


def test_axis_helpers():
    assert pdf.nice_step(33_607, pdf.X_STEP_DEFAULT) == 5_000
    assert pdf.axis_limit(33_607, 5_000) == 35_000
    assert pdf.nice_step(1_083_564 * 1.06, pdf.Y_STEP_DEFAULT) == 200_000
    assert pdf.axis_limit(1_083_564 * 1.06, 200_000) == 1_200_000
    assert pdf.nice_step(900, 5_000) in (100, 200, 500)           # a small client: ticks that fit its range
    assert pdf.format_thousands(1_200_000) == "1.200.000" and pdf.format_thousands(24186, ",") == "24,186"
    assert pdf.tick_values(0, 35_000, 5_000) == [0, 5_000, 10_000, 15_000, 20_000, 25_000, 30_000, 35_000]


def test_fleet_pdf_file_name_follows_the_per_unit_naming():
    assert cb.fleet_pdf_filename("motor", "2026-12-01") == "informe_predictivo_flota_motor_20261201.pdf"


def test_client_display_name():
    assert cb.client_display_name("capstone") == "Capstone" and cb.client_display_name("CDA") == "CDA"


# ---------------------------------------------------------------------------
# PDF end to end on the local mirror
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def capstone_model():
    try:
        model = cb.build_fleet_pdf_model("capstone", "motor")
    except Exception as exc:                                    # no local data mirror
        pytest.skip(f"Capstone predictive data not available: {exc}")
    if not model.rows:
        pytest.skip("no Capstone units")
    return model


def test_model_from_the_real_data_matches_the_resumen_kpi_counts(capstone_model):
    latest = overview.attach_general_status(
        overview.attach_component_hours(overview.attach_status(
            overview._load_component_data(overview._discover_components("capstone")["motor"], "motor", "capstone")[1],
            "capstone", "motor"), overview.load_active_curve("capstone", "motor")),
        overview.load_active_curve("capstone", "motor"))
    counts = latest["general_status"].value_counts()
    by_state = {state: len(members) for state, members in pdf.sorted_groups(capstone_model.rows)}
    for state in ("Anormal", "Alerta", "Normal"):
        assert by_state.get(state, 0) == counts.get(state, 0)
    assert len(capstone_model.rows) == len(latest)
    assert [key for key, _ in capstone_model.modes] == [k for k in
                                                         __import__("dashboard.components.predictive_config", fromlist=["x"])
                                                         .resolve_failure_modes("motor", "capstone")
                                                         if k not in overview.FAILURE_TABLE_HIDDEN_MODES]


def test_real_pdf_renders_every_unit_once(capstone_model):
    doc = _doc(capstone_model)
    assert doc.page_count >= 3
    matrix_text = "\n".join(p.get_text() for p in list(doc)[2:])
    for row in capstone_model.rows:
        assert len(re.findall(rf"(?<![\w-]){re.escape(row.unit)}(?![\w-])", matrix_text)) == 1, row.unit


# ---------------------------------------------------------------------------
# Excel: names, sheets, window, variables
# ---------------------------------------------------------------------------

LABELS = {"Hierro": "Hierro (ppm)", "Plomo": "Plomo (ppm)", "Cobre": "Cobre (ppm)", "Hollín": "Hollín (%)"}
SIGNAL_LABELS = {"oil_press": "Presión de aceite del riel", "oil_temp": "Temperatura del aceite", "egt": "EGT"}


def test_file_names():
    assert ex.evidence_filename("CA-30", "Falla de Lubricación", "2026-12-01") == "evidencia_ca-30_falla-de-lubricacion_20261201.xlsx"
    assert ex.evidence_filename("CA-30", "Blow-by / Desgaste de Anillos", "2026-12-01") == "evidencia_ca-30_blow-by-desgaste-de-anillos_20261201.xlsx"
    assert ex.evidence_filename("CA-30", "Combustión / Inyectores", "2026-12-01") == "evidencia_ca-30_combustion-inyectores_20261201.xlsx"
    assert ex.evidence_filename("CA-30", None, "2026-12-01") == "evidencia_ca-30_todos-los-modos_20261201.xlsx"


def _samples(dates, **assays):
    frame = pd.DataFrame({"unitId": "CA-30", "sampleDate": pd.to_datetime(dates), "sampleNumber": range(len(dates))})
    for name, values in assays.items():
        frame[name] = values
    return frame


def test_oil_sheet_is_wide_ascending_with_two_decimals_and_empty_cells_for_missing_assays():
    samples = _samples(["2026-11-20", "2026-09-10", "2026-10-15"], Hierro=[7.126, 5.5, 6.004],
                       Plomo=[1.0, np.nan, 2.5], Hollín=[0.2, 0.3, np.nan])
    sheet = ex.oil_sheet(samples, "CA-30", ("Hierro", "Plomo", "Cobre", "Hollín"), LABELS)
    assert list(sheet.columns) == ["Unidad", "Fecha de muestra", "Hierro (ppm)", "Plomo (ppm)", "Hollín (%)"]   # Cobre: not in the data
    assert list(sheet["Fecha de muestra"]) == list(pd.to_datetime(["2026-09-10", "2026-10-15", "2026-11-20"]))
    assert list(sheet["Hierro (ppm)"]) == [5.5, 6.0, 7.13]
    assert sheet["Plomo (ppm)"].isna().tolist() == [True, False, False]
    assert set(sheet["Unidad"]) == {"CA-30"}


def test_oil_window_is_the_charts_own():
    dates = pd.date_range("2026-01-01", periods=12, freq="30D")
    frame = _samples(dates, Hierro=range(12)).sort_values("sampleDate")
    window = charts.oil_window(frame, "sampleDate")
    assert window["sampleDate"].min() >= dates[-1] - pd.Timedelta(days=90)
    assert len(window) == 4                                     # 90 days back from the last sample covers 4 samples (30 d apart)
    sparse = _samples(["2025-01-01", "2025-06-01", "2026-11-20"], Hierro=[1, 2, 3])
    assert len(charts.oil_window(sparse.sort_values("sampleDate"), "sampleDate")) == 3     # the last 3 samples reach further back
    sheet = ex.oil_sheet(sparse, "CA-30", ("Hierro",), LABELS)
    assert len(sheet) == 3


def test_oil_sheet_without_samples_is_header_only():
    assert list(ex.oil_sheet(None, "CA-30", ("Hierro",), LABELS).columns) == ["Unidad", "Fecha de muestra", "Hierro (ppm)"]
    assert len(ex.oil_sheet(None, "CA-30", ("Hierro",), LABELS)) == 0


def _signals():
    days = pd.date_range("2026-08-01", "2026-11-22", freq="D")
    rows = []
    for day in days:
        if day.day % 5 == 0:
            continue                                            # days without any data
        for name in ("oil_temp", "oil_press", "egt", "other"):
            if (day, name) == (pd.Timestamp("2026-11-21"), "oil_press"):
                continue                                        # replaced below by a row with no values
            rows.append(("CA-30", day, name, 4.2 + (day.day % 3) * 0.04, 0.0 if name != "egt" else np.nan))
    rows.append(("CA-31", pd.Timestamp("2026-11-22"), "oil_temp", 9.9, 9.9))
    rows.append(("CA-30", pd.Timestamp("2026-11-21"), "oil_press", np.nan, np.nan))   # present but empty: no row
    return pd.DataFrame(rows, columns=["Unit", "Fecha", "signal_name", "pct_time_alert", "pct_time_critical"])


def test_telemetry_sheet_is_long_sorted_by_date_then_signal_order_with_no_filled_days():
    sheet = ex.telemetry_sheet(_signals(), "CA-30", ("oil_press", "oil_temp", "egt"), SIGNAL_LABELS)
    assert list(sheet.columns) == ["Unidad", "Fecha", "Señal", "% tiempo en Alerta", "% tiempo en Crítico"]
    assert "other" not in set(sheet["Señal"]) and set(sheet["Unidad"]) == {"CA-30"}
    first_day = sheet[sheet["Fecha"] == sheet["Fecha"].min()]["Señal"].tolist()
    assert first_day == ["Presión de aceite del riel", "Temperatura del aceite", "EGT"]       # on-screen order
    assert sheet["Fecha"].is_monotonic_increasing
    assert sheet["Fecha"].min() >= pd.Timestamp("2026-11-22") - pd.Timedelta(days=90)           # the charts' 90-day window
    assert not (sheet["Fecha"].dt.day % 5 == 0).any()                                           # no row for a day without data
    assert (sheet["% tiempo en Alerta"].round(1) == sheet["% tiempo en Alerta"]).all()          # one decimal
    egt = sheet[sheet["Señal"] == "EGT"]
    assert egt["% tiempo en Crítico"].isna().all() and egt["% tiempo en Alerta"].notna().all()  # a missing half stays empty
    assert not ((sheet["Fecha"] == pd.Timestamp("2026-11-21")) & (sheet["Señal"] == "Presión de aceite del riel")).any()


def test_telemetry_sheet_without_data_or_signals_is_header_only():
    for sheet in (ex.telemetry_sheet(None, "CA-30", ("oil_temp",), SIGNAL_LABELS),
                  ex.telemetry_sheet(_signals(), "CA-30", (), SIGNAL_LABELS),
                  ex.telemetry_sheet(_signals(), "CA-99", ("oil_temp",), SIGNAL_LABELS)):
        assert len(sheet) == 0 and len(sheet.columns) == 5


def test_workbook_has_exactly_two_sheets_with_a_frozen_header_on_row_one():
    oil = ex.oil_sheet(_samples(["2026-11-20"], Hierro=[7.126]), "CA-30", ("Hierro",), LABELS)
    telemetry = ex.telemetry_sheet(_signals(), "CA-30", ("oil_temp",), SIGNAL_LABELS)
    book = openpyxl.load_workbook(io.BytesIO(ex.build_workbook(oil, telemetry)))
    assert book.sheetnames == ["Aceite", "Telemetría"]
    for sheet in book:
        assert sheet.freeze_panes == "A2" and sheet["A1"].value == "Unidad"
        assert sheet["A1"].font.bold
    assert book["Aceite"]["B2"].number_format == "yyyy-mm-dd" and book["Aceite"]["C2"].number_format == "0.00"
    assert book["Aceite"]["C2"].value == 7.13 and book["Aceite"]["B2"].value == datetime(2026, 11, 20)
    assert [c.value for c in book["Telemetría"][1]] == ["Unidad", "Fecha", "Señal", "% tiempo en Alerta", "% tiempo en Crítico"]
    assert book["Telemetría"]["D2"].number_format == "0.0"


def test_a_header_only_workbook_still_has_both_sheets():
    book = openpyxl.load_workbook(io.BytesIO(ex.build_workbook(ex.oil_sheet(None, "CA-30", (), LABELS),
                                                               ex.telemetry_sheet(None, "CA-30", (), SIGNAL_LABELS))))
    assert book.sheetnames == ["Aceite", "Telemetría"] and book["Aceite"].max_row == 1 and book["Telemetría"].max_row == 1


def test_all_modes_variables_are_the_union_each_once_in_selector_order(monkeypatch):
    oil = {"a": ["Hierro", "Plomo"], "b": ["Plomo", "Cobre"], "c": []}
    sig = {"a": ["oil_temp"], "b": ["oil_temp", "egt"], "c": ["oil_press"]}
    monkeypatch.setattr(ex, "get_oil_variables_for_mode", lambda mode, component, client: oil[mode])
    monkeypatch.setattr(ex, "get_telemetry_signals_for_mode", lambda mode, component, client: sig[mode])
    assert ex.collect_variables("capstone", "motor", ["a", "b", "c"]) == ex.Variables(("Hierro", "Plomo", "Cobre"), ("oil_temp", "egt", "oil_press"))
    assert ex.collect_variables("capstone", "motor", ["b"]) == ex.Variables(("Plomo", "Cobre"), ("oil_temp", "egt"))


def test_export_reads_every_variable_of_the_mode_not_the_screens_filter(monkeypatch):
    oil = {"a": ["Hierro", "Plomo", "Cobre"], "b": ["Hollín"]}
    monkeypatch.setattr(ex, "resolve_failure_modes", lambda component, client: {"a": "Falla de Lubricación", "b": "Combustión / Inyectores"})
    monkeypatch.setattr(ex, "get_oil_variables_for_mode", lambda mode, component, client: oil[mode])
    monkeypatch.setattr(ex, "get_telemetry_signals_for_mode", lambda mode, component, client: ["oil_temp"] if mode == "a" else ["egt"])
    samples = _samples(["2026-11-20", "2026-10-20"], Hierro=[1.0, 2.0], Plomo=[3.0, 4.0], Cobre=[5.0, 6.0], Hollín=[0.1, 0.2])
    monkeypatch.setattr(ex, "load_real_oil_samples", lambda client, component, unit: samples)
    monkeypatch.setattr(ex, "_labels", lambda client: (LABELS, SIGNAL_LABELS))

    class _Layout:
        signal_daily_status = True

    monkeypatch.setattr(ex.predictive_v2, "discover_predictive_layout", lambda client: {"motor": _Layout()})
    monkeypatch.setattr(ex.predictive_v2, "load_signal_daily_status", lambda client, component: _signals())
    data, name = ex.build_evidence_export("capstone", "motor", "CA-30", "a", "2026-12-01")
    assert name == "evidencia_ca-30_falla-de-lubricacion_20261201.xlsx"
    book = openpyxl.load_workbook(io.BytesIO(data))
    assert [c.value for c in book["Aceite"][1]] == ["Unidad", "Fecha de muestra", "Hierro (ppm)", "Plomo (ppm)", "Cobre (ppm)"]
    assert {r[2] for r in book["Telemetría"].iter_rows(min_row=2, values_only=True)} == {"Temperatura del aceite"}
    data, name = ex.build_evidence_export("capstone", "motor", "CA-30", None, "2026-12-01")
    assert name == "evidencia_ca-30_todos-los-modos_20261201.xlsx"
    book = openpyxl.load_workbook(io.BytesIO(data))
    assert [c.value for c in book["Aceite"][1]][2:] == ["Hierro (ppm)", "Plomo (ppm)", "Cobre (ppm)", "Hollín (%)"]
    assert {r[2] for r in book["Telemetría"].iter_rows(min_row=2, values_only=True)} == {"Temperatura del aceite", "EGT"}
    with pytest.raises(ex.UnknownMode):
        ex.build_evidence_export("capstone", "motor", "CA-30", "zzz", "2026-12-01")


def test_real_export_matches_the_values_the_charts_read():
    from dashboard.components.predictive_config import load_real_oil_samples

    samples = load_real_oil_samples("capstone", "motor", "CA-30")
    if samples is None:
        pytest.skip("no Capstone oil data")
    data, name = ex.build_evidence_export("capstone", "motor", "CA-30", "lubrication_failure_risk", "2026-12-01")
    book = openpyxl.load_workbook(io.BytesIO(data))
    rows = list(book["Aceite"].iter_rows(min_row=2, values_only=True))
    window = charts.oil_window(samples.sort_values(["sampleDate", "sampleNumber"]), "sampleDate")
    assert len(rows) == len(window)
    assert [r[0] for r in rows] == ["CA-30"] * len(rows)
    assert [r[2] for r in rows] == [round(float(v), 2) for v in window["Hierro"]]
    assert [r[1] for r in rows] == sorted(r[1] for r in rows)


# ---------------------------------------------------------------------------
# Ver reporte / Reportabilidad prefiltered by unit
# ---------------------------------------------------------------------------

KEYS = [f"test_chatbot/capstone/reports/{d}/informe_predictivo_{u}_{d.replace('-', '')}.pdf"
        for d, u in (("2026-11-22", "ca-83"), ("2026-11-15", "ca-83"), ("2026-11-22", "ca-90"))]
KEYS.append("test_chatbot/capstone/reports/2026-11-22/informe_predictivo_ca-83_transmision_20261122.pdf")


class _FakeS3:
    def get_paginator(self, name):
        class _P:
            def paginate(self, Bucket, Prefix):
                yield {"Contents": [{"Key": k, "Size": 1, "LastModified": datetime(2026, 11, 22, tzinfo=timezone.utc)}
                                    for k in KEYS if k.startswith(Prefix)]}

        return _P()


@pytest.fixture
def fake_store(monkeypatch):
    monkeypatch.setattr(report_store, "_store", ReportStore("bucket", _FakeS3(), root="test_chatbot"))
    monkeypatch.setattr(report_files, "reporting_available", lambda client: True)
    monkeypatch.setattr(report_files, "visible_systems", lambda client, technique: ["motor"])


def test_unit_has_report_by_unit_and_system(fake_store):
    assert report_files.unit_has_report("capstone", "motor", "CA-83")
    assert report_files.unit_has_report("capstone", "motor", "ca_83")          # same unit, other spelling
    assert not report_files.unit_has_report("capstone", "motor", "CA-30")      # no report: the button is disabled
    assert not report_files.unit_has_report("capstone", "transmision", "CA-83")   # that system is not visible here


def test_unit_has_report_is_false_without_storage_or_service(monkeypatch):
    monkeypatch.setattr(report_store, "_store", None)
    monkeypatch.setattr(report_store, "get_report_store", lambda: None)
    monkeypatch.setattr(report_files, "get_report_store", lambda: None)
    monkeypatch.setattr(report_files, "reporting_available", lambda client: True)
    monkeypatch.setattr(report_files, "visible_systems", lambda client, technique: ["motor"])
    assert not report_files.unit_has_report("capstone", "motor", "CA-83")
    monkeypatch.setattr(report_files, "reporting_available", lambda client: False)
    assert not report_files.unit_has_report("capstone", "motor", "CA-83")


def test_report_target_is_the_filtered_reportabilidad_link(fake_store, monkeypatch):
    monkeypatch.setattr(cb, "unit_has_report", report_files.unit_has_report)
    href = cb.report_target("capstone", "motor", "CA-83")
    assert href is not None and href.endswith("/reporting?unit=CA-83&system=motor")
    assert cb.report_target("capstone", "motor", "CA-30") is None
    assert cb.report_target("", "motor", "CA-83") is None and cb.report_target("capstone", "motor", None) is None


def test_unit_link():
    assert unit_link("CA-83", "motor").endswith("/reporting?unit=CA-83&system=motor")
    assert unit_link("T_9").endswith("/reporting?unit=T_9")


OPTS = {"unit": [{"label": "Todas", "value": "all"}, {"label": "CA-83", "value": "CA-83"}, {"label": "T_9", "value": "T_9"}],
        "system": [{"label": "Todos", "value": "all"}, {"label": "Motor", "value": "motor"}]}


def test_reportabilidad_preset_selects_the_unit_and_system_that_exist_in_the_catalog():
    assert rc.preset_filters({"unit": "CA-83", "system": "motor"}, OPTS) == ("CA-83", "motor")
    assert rc.preset_filters({"unit": "ca_83", "system": "motor"}, OPTS) == ("CA-83", "motor")
    assert rc.preset_filters({"unit": "T-09"}, OPTS) == ("T_9", "all")
    assert rc.preset_filters({"unit": "CA-30", "system": "motor"}, OPTS) == ("all", "all")      # unknown unit: nothing filtered
    assert rc.preset_filters({"unit": "CA-83", "system": "transmision"}, OPTS) == ("CA-83", "all")
    assert rc.preset_filters({}, OPTS) == ("all", "all") and rc.preset_filters(None, OPTS) == ("all", "all")


def test_reportabilidad_opens_on_the_history_when_asked_for_a_unit():
    from dashboard.pages import reporting_main

    layout = reporting_main.layout(unit="CA-83", system="Motor")
    found = {}

    def walk(node):
        if getattr(node, "id", None) in ("reporting-view-store", "reporting-preset-store"):
            found[node.id] = node.data
        for child in (node.children if isinstance(getattr(node, "children", None), list) else []):
            walk(child)

    walk(layout)
    assert found["reporting-view-store"]["tab"] == "history" and found["reporting-preset-store"] == {"unit": "CA-83", "system": "motor"}
    found.clear()
    walk(reporting_main.layout())
    assert found["reporting-view-store"]["tab"] == "current" and found["reporting-preset-store"] == {"unit": None, "system": None}
    found.clear()
    walk(reporting_main.layout(report="2026-11-22/informe_predictivo_ca-83_20261122.pdf", unit="CA-83"))
    assert found["reporting-view-store"]["tab"] == "current"        # a report key wins: the viewer opens


# ---------------------------------------------------------------------------
# The controls
# ---------------------------------------------------------------------------


def _find(node, wanted):
    if getattr(node, "id", None) == wanted:
        return node
    children = getattr(node, "children", None)
    for child in (children if isinstance(children, (list, tuple)) else [children]):
        if child is not None and not isinstance(child, str):
            hit = _find(child, wanted)
            if hit is not None:
                return hit
    return None


def _text(node) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    children = getattr(node, "children", None)
    return " ".join(_text(c) for c in (children if isinstance(children, (list, tuple)) else [children]))


def test_fleet_pdf_control_labels_ids_and_download_target():
    control = ui.fleet_pdf_control()
    button = _find(control, ui.FLEET_PDF_BUTTON)
    assert "Descargar reporte de flota (PDF)" in _text(button) and "Generando PDF…" in _text(button)
    assert button.className == ui.PRIMARY_IDLE
    assert _find(control, ui.FLEET_PDF_DOWNLOAD) is not None and _find(control, ui.FLEET_PDF_FEEDBACK) is not None


def test_resumen_header_carries_the_button_whichever_sub_tab_is_active():
    source = open(overview.__file__, encoding="utf-8").read()
    hero = source.split("hero = html.Div([", 1)[1].split("risk_section", 1)[0]       # the header is above the Corto/Largo tabs
    assert "fleet_pdf_control()" in hero and hero.index("fleet_pdf_control()") < hero.index("create_kpi_row")


def test_failure_mode_card_keeps_the_dropdown_id_and_adds_both_buttons_with_helper_text():
    card = ui.failure_mode_selector_card([{"label": "A", "value": "a"}], "CA-30")
    assert _find(card, ui.FAILURE_MODE_DROPDOWN) is not None
    assert "Descargar este modo" in _text(_find(card, ui.MODE_BUTTON)) and ".xlsx" in _text(_find(card, ui.MODE_BUTTON))
    assert "Descargar todos los modos" in _text(_find(card, ui.ALL_BUTTON))
    text = _text(_find(card, ui.EXPORT_HELP))
    assert "Valores crudos de CA-30 · últimos 90 días · hojas «Aceite» y «Telemetría»." in text
    assert "no solo las elegidas en el filtro «Variables de aceite»" in text
    for node_id in (ui.MODE_DOWNLOAD, ui.ALL_DOWNLOAD, ui.MODE_FEEDBACK, ui.ALL_FEEDBACK):
        assert _find(card, node_id) is not None


def test_every_place_that_builds_the_mode_card_uses_the_one_definition():
    from dashboard.callbacks import predictive_callbacks
    from dashboard.tabs import tab_predictive_component, tab_predictive_evidence

    for module in (predictive_callbacks, tab_predictive_component, tab_predictive_evidence):
        assert "failure_mode_selector_card(" in open(module.__file__, encoding="utf-8").read(), module.__name__
        assert 'id="predictive-ev-failure-mode"' not in open(module.__file__, encoding="utf-8").read(), module.__name__


def test_report_button_enabled_link_and_disabled_state():
    on = ui.report_button("/reporting?unit=CA-83&system=motor", "CA-83")
    link = _find(on, ui.REPORT_BUTTON)
    assert link.href == "/reporting?unit=CA-83&system=motor" and "Ver reporte" in _text(link)
    tooltip = [c for c in on.children if type(c).__name__ == "Tooltip"][0]
    assert tooltip.target == ui.REPORT_BUTTON and "Abre Reportabilidad filtrado por CA-83" in _text(tooltip)
    assert "hover" in tooltip.trigger and "focus" in tooltip.trigger
    off = ui.report_button(None, "CA-30")
    assert _find(off, ui.REPORT_BUTTON) is None and "Sin reporte disponible" in _text(off)
    assert "pf-report--disabled" in off.children.className


def test_callbacks_register_without_clashes():
    import dash

    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    cb.register_predictive_downloads_callbacks(app)
    outputs = " ".join(str(c) for c in app.callback_map)
    for wanted in (ui.FLEET_PDF_DOWNLOAD, ui.MODE_DOWNLOAD, ui.ALL_DOWNLOAD, ui.EXPORT_HELP):
        assert wanted in outputs


def test_spanish_and_english_catalogs_carry_the_same_new_keys():
    from src.i18n import load_catalog

    es, en = load_catalog("es"), load_catalog("en")
    keys = [k for k in es if k.startswith(("predictive_downloads.", "predictive_export.", "predictive_fleet_pdf."))]
    assert keys and all(k in en for k in keys)
    assert es["predictive_downloads.fleet_pdf"] == "Descargar reporte de flota (PDF)"
    assert es["predictive_downloads.fleet_pdf_busy"] == "Generando PDF…"
    assert (es["predictive_export.sheet_oil"], es["predictive_export.sheet_telemetry"]) == ("Aceite", "Telemetría")


# ---------------------------------------------------------------------------
# What a click answers: the file, or an error that leaves the button usable
# ---------------------------------------------------------------------------


def test_clicks_without_a_press_do_nothing():
    from dash.exceptions import PreventUpdate

    for call in (lambda: cb.fleet_pdf_response(0, "capstone", "motor"),
                 lambda: cb.evidence_response(None, "CA-30", "m", "capstone", "motor", False)):
        with pytest.raises(PreventUpdate):
            call()


def test_a_failed_fleet_pdf_answers_with_an_alert_and_no_download(monkeypatch):
    def boom(client, component):
        raise RuntimeError("no data")

    monkeypatch.setattr(cb, "generate_fleet_pdf", boom)
    download, feedback = cb.fleet_pdf_response(1, "capstone", "motor")
    assert download is None and feedback.color == "danger"
    assert "No se pudo generar el PDF de la flota" in _text(feedback)


def test_a_fleet_pdf_click_answers_with_the_file(monkeypatch):
    monkeypatch.setattr(cb, "generate_fleet_pdf", lambda client, component: (b"%PDF-1.4", "informe_predictivo_flota_motor_20261201.pdf"))
    download, feedback = cb.fleet_pdf_response(1, "capstone", "motor")
    assert feedback is None and download["filename"] == "informe_predictivo_flota_motor_20261201.pdf"
    assert download["type"] == "application/pdf"


def test_evidence_clicks_answer_with_the_file_or_an_alert(monkeypatch):
    calls = []

    def fake(client, component, unit, mode, day):
        calls.append(mode)
        return b"xlsx", f"evidencia_{unit.lower()}_{mode or 'todos-los-modos'}_{day.replace('-', '')}.xlsx"

    monkeypatch.setattr(cb, "build_evidence_export", fake)
    download, feedback = cb.evidence_response(1, "CA-30", "lubrication_failure_risk", "capstone", "motor", False)
    assert feedback is None and download["filename"].startswith("evidencia_ca-30_lubrication_failure_risk_")
    download, feedback = cb.evidence_response(1, "CA-30", "lubrication_failure_risk", "capstone", "motor", True)
    assert calls == ["lubrication_failure_risk", None]                      # the all-modes button ignores the selected mode
    assert download["filename"].startswith("evidencia_ca-30_todos-los-modos_")
    download, feedback = cb.evidence_response(1, None, None, "capstone", "motor", False)       # nothing selected yet
    assert download is None and "Selecciona una unidad" in _text(feedback)
    monkeypatch.setattr(cb, "build_evidence_export", lambda *a: (_ for _ in ()).throw(ValueError("x")))
    download, feedback = cb.evidence_response(1, "CA-30", "m", "capstone", "motor", True)
    assert download is None and "No se pudo generar el archivo de evidencia" in _text(feedback)

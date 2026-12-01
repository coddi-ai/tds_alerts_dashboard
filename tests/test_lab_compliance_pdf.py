"""Cumplimiento de Laboratorio > "Descargar PDF": the model built from the tab's own functions, the chart rules
(scale, weeks, months, units, chunks), the page furniture and the fallbacks."""

from __future__ import annotations

import re
from datetime import date, timedelta

import pandas as pd
import pytest

import dashboard.callbacks.lab_compliance_callbacks as tab
from dashboard.callbacks import lab_compliance_pdf_callbacks as cb
from dashboard.components import lab_compliance_pdf as lp
from dashboard.components.pdf_common import NO_LOGOS, PdfLogos
from src.i18n import forced_language, load_catalog

fitz = pytest.importorskip("pymupdf")


# ---- Helpers ----------------------------------------------------------------------------------------------


def _week(offset: int, transit, lab=None) -> lp.LabWeek:
    return lp.LabWeek(date(2026, 1, 5) + timedelta(days=7 * offset), transit, lab)


def _model(**kwargs) -> lp.LabCompliancePdf:
    base = dict(
        client="ACME", start="2026-01-05", end="2026-03-29", samples=2549, split=True, transit_avg=2.8, lab_avg=0.8,
        threshold=2.0,
        weeks=(_week(0, 1.0, 0.5), _week(1, 2.5, 0.7), _week(2, 3.0, 2.2), _week(3, 1.9, 0.4)),
        units=(lp.LabUnit("UNIT_A", 7.7), lp.LabUnit("UNIT_B", 6.6), lp.LabUnit("UNIT_C", 1.4)),
        units_total=3, generated_on="2026-12-01", logos=NO_LOGOS)
    base.update(kwargs)
    return lp.LabCompliancePdf(**base)


def _render(model) -> "fitz.Document":
    return fitz.open(stream=lp.render_lab_compliance_pdf(model, compress=False), filetype="pdf")


def _text(document) -> str:
    return "\n".join(page.get_text() for page in document)


def _words(document) -> list:
    return [w[4] for page in document for w in page.get_text("words")]


# ---- Pure rules -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("values, threshold, expected", [
    ([10.1, 3.0], 2, (12, 2)),           # the next even number at or above the largest value
    ([1.2], 2, (2, 2)),                  # the threshold counts too
    ([2.0], 2, (2, 2)),
    ([3.0], 2, (4, 2)),
    ([0.0], 5, (6, 2)),                  # the threshold above every value
    ([12.0], 2, (12, 2)),
])
def test_the_y_axis_runs_to_the_next_even_number_with_a_tick_every_2_days(values, threshold, expected):
    assert lp.axis_scale(values, threshold, max_intervals=8) == expected


def test_a_tall_scale_widens_the_step_so_the_labels_never_collide_and_keeps_a_whole_top():
    top, step = lp.axis_scale([38.5], 2, max_intervals=8)
    assert step > 2 and top / step <= 8 and top >= 38.5 and top % step == 0


def test_weeks_are_every_monday_between_the_first_and_the_last_with_reports():
    slots = lp.week_slots((_week(0, 1.0), _week(3, 2.0)))
    assert [day for day, _ in slots] == [date(2026, 1, 5) + timedelta(days=7 * i) for i in range(4)]
    assert [week is not None for _, week in slots] == [True, False, False, True]


def test_more_than_52_weeks_are_cut_into_consecutive_charts_of_at_most_52():
    parts = lp.chunks(list(range(120)), lp.WEEKS_PER_CHART)
    assert [len(p) for p in parts] == [52, 52, 16] and sum(parts, []) == list(range(120))


def test_units_are_one_chart_up_to_30_and_charts_of_20_beyond():
    units = lambda n: [lp.LabUnit(f"U{i}", float(n - i)) for i in range(n)]
    assert [len(c) for c in lp.unit_chunks(units(20))] == [20]
    assert [len(c) for c in lp.unit_chunks(units(30))] == [30]
    assert [len(c) for c in lp.unit_chunks(units(31))] == [20, 11]
    assert [len(c) for c in lp.unit_chunks(units(45))] == [20, 20, 5]


def test_the_month_is_written_at_the_first_week_of_each_month_and_a_one_week_month_gives_way():
    days = [date(2026, 5, 25), date(2026, 6, 1), date(2026, 6, 8), date(2026, 6, 15), date(2026, 6, 22), date(2026, 6, 29),
            date(2026, 7, 6)]
    marks = lp.month_marks(days)
    assert marks == [0, 1, 6]
    assert lp.month_label(date(2026, 6, 1)) == "jun 2026"
    widths = [38.0] * len(marks)
    shown = lp.visible_month_marks(marks, widths, slot_w=27.0)
    assert 0 not in shown and 1 in shown          # May (one week, 27 px before June) gives way to June


def test_a_unit_name_wraps_to_two_lines_of_100_px_and_a_longer_one_is_cut_with_an_ellipsis():
    short, cut_short = lp.unit_name_lines("Lomas Bayas 2 _ RACK 2")
    assert len(short) <= 2 and not cut_short
    lines, cut = lp.unit_name_lines("A very long unit name that cannot possibly fit in two lines of one hundred pixels")
    assert len(lines) == 2 and cut and lines[-1].endswith("…")


def test_the_file_name_is_the_range_start_and_end():
    assert cb.pdf_filename("2026-05-28", "2026-11-28") == "Cumplimiento-laboratorio_2026-05-28_2026-11-28.pdf"


@pytest.mark.parametrize("text, expected", [("2.549", False), ("2549", True), ("—", False), ("0", False), ("", False),
                                            (None, False), ("12", True)])
def test_the_button_is_enabled_only_when_the_tab_shows_a_sample_count(text, expected):
    assert cb.can_export(text) is expected


# ---- The PDF ----------------------------------------------------------------------------------------------


def test_the_page_has_the_header_cards_both_charts_and_the_footer_on_one_a4_landscape_page():
    document = _render(_model())
    assert len(document) == 1 and round(document[0].rect.width) == 842 and round(document[0].rect.height) == 595
    text = _text(document)
    for expected in ("REPORTE DE LABORATORIO", "Cumplimiento de Laboratorio", "Cliente:", "ACME",
                     "Rango de fechas (fecha de reporte):", "2026-01-05", "2026-03-29", "Muestras en el rango:", "2.549",
                     "TIEMPO DE TRÁNSITO PROMEDIO", "TIEMPO DE LABORATORIO PROMEDIO", "2,8", "0,8",
                     "Comparación semanal: tiempo de tránsito vs. tiempo de laboratorio",
                     "Tiempo de tránsito", "Tiempo de laboratorio", "Umbral de cumplimiento (2 días)",
                     "Se rotulan las barras sobre el umbral", "Días (promedio)", "Semana", "ene 2026",
                     "Demora promedio por unidad", "Unidad", "3 unidades, de mayor a menor demora",
                     "Generado 2026-12-01", "Página 1 de 1"):
        assert expected in text, expected


def test_value_labels_appear_only_on_bars_above_the_threshold():
    words = _words(_render(_model()))
    # weeks: transit 1.0 / 2.5 / 3.0 / 1.9, lab 0.5 / 0.7 / 2.2 / 0.4 -> above 2: 2,5 and 3,0 and the lab 2,2
    for shown in ("2,5", "3,0", "2,2"):
        assert shown in words, shown
    for hidden in ("1,0", "1,9", "0,5", "0,7", "0,4"):
        assert hidden not in words, hidden


def test_the_unit_chart_has_a_value_on_every_bar_even_below_the_threshold():
    words = _words(_render(_model()))
    assert {"7,7", "6,6", "1,4"} <= set(words)


def test_the_page_has_no_mockup_placeholder_and_nothing_smaller_than_12_px():
    document = _render(_model())
    text = _text(document)
    for placeholder in ("[Cliente]", "[ Logo", "Mockup"):
        assert placeholder not in text
    sizes = {round(span["size"], 1) for page in document for block in page.get_text("dict")["blocks"]
             for line in block.get("lines", []) for span in line["spans"] if span["text"].strip()}
    assert min(sizes) >= 8.95            # 9 pt = 12 px


def test_without_a_client_logo_the_pdf_still_generates_and_shows_the_client_name_as_text():
    document = _render(_model(client="ACME", logos=PdfLogos(client_name="ACME", client_logo=None, coddi_logo=None)))
    assert len(document) == 1
    assert "ACME" in " ".join(w for w in _words(document))


def test_an_unreadable_logo_cannot_fail_the_export(tmp_path):
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    document = _render(_model(logos=PdfLogos(client_name="ACME", client_logo=broken, coddi_logo=broken)))
    assert len(document) == 1


def test_diagnostic_mode_has_one_series_and_says_the_lab_time_is_not_available():
    model = _model(split=False, lab_avg=None, weeks=(_week(0, 8.0), _week(1, 9.5)))
    text = _text(_render(model))
    assert "TIEMPO DE DIAGNÓSTICO PROMEDIO" in text and "TIEMPO DE LABORATORIO NO DISPONIBLE" in text
    assert "Tiempo de laboratorio" not in text.replace("TIEMPO DE LABORATORIO", "")


def test_more_than_52_weeks_make_a_second_chart_and_every_page_has_the_footer_with_the_total():
    weeks = tuple(_week(i, 1.0 + (i % 5)) for i in range(120))
    document = _render(_model(weeks=weeks))
    assert len(document) >= 2
    text = _text(document)
    assert "continuación" in text
    for number in range(1, len(document) + 1):
        assert f"Página {number} de {len(document)}" in text
    # the pages after the first have the running header (label, title, "{Cliente} · {range}"), without logos
    second = document[1].get_text()
    assert "REPORTE DE LABORATORIO" in second and "ACME" in second


def test_more_than_30_units_are_split_into_charts_of_20_with_the_same_scale():
    units = tuple(lp.LabUnit(f"U{i:02d}", 14.0 - i * 0.25) for i in range(35))
    charts = [c for c in lp.unit_charts(_model(units=units, units_total=35)) if isinstance(c, lp.UnitChart)]
    assert [len(c.units) for c in charts] == [20, 15]
    assert charts[0].top == charts[1].top and charts[0].step == charts[1].step


def test_truncated_unit_names_are_listed_in_full_under_the_chart():
    long_name = "Lomas Bayas Camión de extracción número uno sector norte _ RACK 2"
    model = _model(units=(lp.LabUnit(long_name, 7.7), lp.LabUnit("SHORT", 3.0)), units_total=2)
    assert "Nombres completos de las unidades" in _text(_render(model))
    assert "SHORT" not in lp.unit_charts(model)[0].truncated


def test_a_cut_ranking_says_so_the_way_the_screen_limits_it():
    model = _model(units_total=257, units=tuple(lp.LabUnit(f"U{i}", 9.0 - i * 0.1) for i in range(20)))
    assert "20 unidades con mayor demora" in _text(_render(model))


def test_the_labels_follow_the_language_and_dates_stay_iso():
    with forced_language("en"):
        text = _text(_render(_model()))
    assert "Generated 2026-12-01" in text and "Page 1 of 1" in text and "2026-01-05" in text


# ---- The model equals the screen ---------------------------------------------------------------------------


def _raw(rows):
    return pd.DataFrame(rows, columns=["unitId", "sampleDate", "labDate", "reportDate"])


@pytest.fixture()
def classified(monkeypatch):
    """Eleven weeks of reports, five units, with a lab time; 2 units tie for the same delay."""
    rows = []
    base = pd.Timestamp("2026-01-05")
    for week in range(11):
        for unit_index, unit in enumerate(["U1", "U2", "U3", "U4", "U5"]):
            if week in (4, 5) and unit_index < 3:
                continue                                           # a quiet fortnight
            report = base + pd.Timedelta(days=7 * week + unit_index)
            transit = 1 + (unit_index % 3) + (week % 4)
            rows.append((unit, report - pd.Timedelta(days=transit + 1), report - pd.Timedelta(days=1), report))
    frame = _raw(rows)
    monkeypatch.setattr(tab, "load_oil_classified", lambda client: frame.copy())
    return frame


def test_the_kpis_the_weeks_and_the_units_are_the_screens_own(classified):
    model = cb.build_lab_compliance("acme", "2026-01-01", "2026-04-30", logos=NO_LOGOS, generated_on="2026-12-01")
    kpis = tab.update_kpis("2026-01-01", "2026-04-30", "acme", "lab-compliance")
    assert f"{model.transit_avg:.1f}" == kpis[1] and f"{model.lab_avg:.1f}" == kpis[3] and str(model.samples) == kpis[4]

    figure, _title = tab.update_weekly_chart("2026-01-01", "2026-04-30", "acme", "lab-compliance")
    transit, lab = figure.data
    assert [w.start for w in model.weeks] == [pd.Timestamp(x).date() for x in transit.x]
    assert [w.transit for w in model.weeks] == pytest.approx(list(transit.y))
    assert [w.lab for w in model.weeks] == pytest.approx(list(lab.y))

    chart = tab.update_unit_chart("2026-01-01", "2026-04-30", "acme", "lab-compliance")
    assert [u.unit for u in model.units] == list(chart.data[0].x)
    assert [u.days for u in model.units] == pytest.approx(list(chart.data[0].y))
    assert model.threshold == 2.0 and model.start == "2026-01-01" and model.end == "2026-04-30"


def test_the_period_is_the_tabs_default_when_no_dates_are_given(classified):
    model = cb.build_lab_compliance("acme", None, None, logos=NO_LOGOS)
    assert model.end == "2026-03-20" and model.start == "2026-01-05"      # newest report; floored at the oldest


def test_the_threshold_is_the_clients_own(classified, monkeypatch):
    from config.settings import get_settings

    monkeypatch.setattr(get_settings(), "lab_compliance_threshold_days_by_client", {"ACME": 3.5})
    model = cb.build_lab_compliance("acme", None, None, logos=NO_LOGOS)
    assert model.threshold == 3.5
    assert "Umbral de cumplimiento (3.5 días)" in _text(_render(model))


def test_no_report_in_the_period_is_nothing_to_export(classified):
    with pytest.raises(cb.NothingToExport):
        cb.build_lab_compliance("acme", "2030-01-01", "2030-02-01")
    with pytest.raises(cb.NothingToExport):
        cb.build_lab_compliance("", None, None)


def test_generate_returns_the_pdf_and_its_file_name(classified):
    pdf, name = cb.generate_lab_compliance_pdf("acme", "2026-01-01", "2026-04-30")
    assert pdf.startswith(b"%PDF") and name == "Cumplimiento-laboratorio_2026-01-01_2026-04-30.pdf"


def test_a_click_sends_the_file_and_a_failure_shows_the_error_instead(classified, monkeypatch):
    from dash.exceptions import PreventUpdate

    data, feedback = cb.download_response(1, "acme", "2026-01-01", "2026-04-30")
    assert feedback is None and data["filename"] == "Cumplimiento-laboratorio_2026-01-01_2026-04-30.pdf"
    with pytest.raises(PreventUpdate):
        cb.download_response(0, "acme", None, None)
    data, feedback = cb.download_response(1, "acme", "2030-01-01", "2030-02-01")           # nothing in the period
    assert data is None and "No se pudo generar el PDF de cumplimiento de laboratorio" in feedback.children
    monkeypatch.setattr(cb, "generate_lab_compliance_pdf", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    data, feedback = cb.download_response(1, "acme", None, None)
    assert data is None and feedback.color == "danger"


def test_every_new_translation_key_exists_in_both_catalogs():
    keys = {k for k in load_catalog("es") if k.startswith(("lab_pdf.", "pdf_page."))}
    assert keys and keys <= set(load_catalog("en"))
    for key in ("tab_lab_compliance.descargar_pdf", "tab_lab_compliance.generando_pdf", "tab_lab_compliance.error_pdf"):
        assert key in load_catalog("es") and key in load_catalog("en")

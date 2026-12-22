"""Resumen de Máquinas > "Descargar resumen en PDF": the model built from the page's filters, the PDF's
figures, layout, pagination and fallbacks (spec: fleet summary PDF + logos)."""

from __future__ import annotations

import re

import pandas as pd
import pytest

from dashboard.callbacks import fleet_summary_pdf_callbacks as cb
from dashboard.components import fleet_summary_pdf as fs
from dashboard.components.oil_fleet_matrix import GROUP_COVERAGE_PCT
from dashboard.components.pdf_common import NO_LOGOS, PdfLogos, resolve_logos
from src.i18n import forced_language, load_catalog

fitz = pytest.importorskip("pymupdf")

A, L, N = "Anormal", "Alerta", "Normal"
COMPONENTS = [("compresor", "Compresor"), ("mfd", "Mando Final Derecho"), ("motor", "Motor Diesel"),
              ("hid", "Sistema Hidráulico"), ("cab", "Cabezal Rotación"), ("pto", "Pto"),
              ("mfdi", "Mando Final Delantero Izquierdo"), ("mfi", "Mando Final Izquierdo")]
# The reference case of the mockup: (machine status, one (status, days) per component or None).
DATA = {
    "BHD005": (A, [(A, 55), (N, 91), (N, 15), (A, 14), (N, 124), (A, 55), (N, 55), None]),
    "BHD007": (A, [(N, 603), (N, 603), (N, 587), (N, 603), (N, 611), (A, 621), (N, 734), None]),
    "BHD008": (A, [(A, 48), (A, 48), (A, 15), (A, 48), None, None, (N, 60), None]),
    "BHD010": (A, [(N, 18), (N, 18), (L, 18), (A, 18), (A, 18), (N, 50), None, (N, 60)]),
    "BHD013": (A, [(A, 29), (N, 29), (N, 29), (A, 29), (N, 29), (N, 29), (N, 127), None]),
    "BHD014": (A, [(N, 45), (N, 45), (A, 17), (N, 45), None, None, None, (N, 66)]),
    "BHD015": (A, [(N, 84), (N, 84), (N, 30), (N, 84), (A, 102), (N, 84), None, None]),
    "BHD009": (L, [(N, 33), (N, 97), (N, 33), (L, 15), (N, 33), (N, 33), None, (N, 33)]),
    "BHD011": (L, [(L, 44), (N, 255), (N, 28), (N, 44), None, None, None, (N, 44)]),
    "BHD012": (L, [(N, 38), (N, 38), (L, 38), (L, 38), (N, 70), (L, 38), (N, 178), None]),
}


def _units(data=DATA, components=COMPONENTS):
    return [fs.FleetUnit(u, status, {key: (fs.FleetCell(*cell) if cell else None) for (key, _), cell in zip(components, cells)})
            for u, (status, cells) in data.items()]


def _model(**kwargs) -> fs.FleetSummaryPdf:
    base = dict(fleet_title="Rock Drilling Machine", client="CDA", site_text="Todos los sitios",
                data_date="2026-11-30", generated_on="2026-11-30",
                components=COMPONENTS, units=_units(), stale_days=90, logos=NO_LOGOS)
    base.update(kwargs)
    return fs.FleetSummaryPdf(**base)


def _render(model) -> fitz.Document:
    return fitz.open(stream=fs.render_fleet_summary_pdf(model, compress=False), filetype="pdf")


def _text(document) -> str:
    return "\n".join(page.get_text() for page in document)


def _generated(count_units: int, count_components: int, count_grouped: int = 0):
    """`count_components` columns of their own plus `count_grouped` components under "Otros componentes"."""
    components = [(f"c{i}", f"Componente {i}") for i in range(count_components)]
    grouped = [(f"g{i}", f"Otro {i}") for i in range(count_grouped)]
    units = []
    for i in range(count_units):
        status = (A, L, N)[i % 3]
        cells = {key: fs.FleetCell((N, N, L, A)[(i + j) % 4], (5, 40, 95, 300)[(i * 3 + j) % 4])
                 for j, (key, _) in enumerate(components)}
        for j, (key, _) in enumerate(grouped):
            if (i + j) % 3 == 0:                                        # sparse: a third of the units
                cells[key] = fs.FleetCell((N, L, A)[(i // 3 + j) % 3], (7, 120, 420)[(i // 3 + 2 * j) % 3])
        units.append(fs.FleetUnit(f"U{i:03d}", status, cells))
    units.sort(key=lambda u: ({A: 0, L: 1, N: 2}[u.status], u.unit))
    return _model(components=components, grouped=grouped, units=units)


# ---- the figures ---------------------------------------------------------------------------------


def test_the_figures_of_the_reference_case():
    stats = fs.compute_stats(_model())
    assert stats.machines == 10 and stats.by_status == {A: 7, L: 3, N: 0}
    assert stats.evaluated == 63
    assert (stats.total.abnormal, stats.total.alert, stats.total.attention) == (14, 6, 20)
    assert stats.total.stale == 14 and stats.stale_units == 7
    assert stats.attention_stale == 2                                     # the two flagged cells that are also stale
    assert [stats.per_unit[u].attention for u in DATA] == [3, 1, 4, 3, 2, 1, 1, 1, 1, 3]
    assert [stats.per_unit[u].stale for u in DATA] == [2, 7, 0, 0, 1, 0, 1, 1, 1, 1]
    # per component: the two summary rows
    assert [(t.abnormal, t.alert) for t in stats.per_component.values()] == [(3, 1), (1, 0), (2, 2), (4, 2), (2, 0), (2, 1), (0, 0), (0, 0)]
    assert [t.stale for t in stats.per_component.values()] == [1, 4, 1, 1, 3, 1, 3, 0]
    # the columns' totals are the totals of the rows
    assert sum(t.attention for t in stats.per_component.values()) == sum(t.attention for t in stats.per_unit.values()) == 20
    assert sum(t.stale for t in stats.per_component.values()) == sum(t.stale for t in stats.per_unit.values()) == 14


def test_stale_is_strictly_more_than_the_threshold_and_independent_of_status():
    assert not fs.is_stale(fs.FleetCell(N, 90), 90) and fs.is_stale(fs.FleetCell(N, 91), 90)
    assert fs.is_stale(fs.FleetCell(A, 91), 90) and not fs.is_stale(None, 90)
    assert fs.compute_stats(_model(stale_days=30)).total.stale > fs.compute_stats(_model()).total.stale


def test_evaluated_components_are_the_cells_with_a_value():
    units = [fs.FleetUnit("U1", N, {"compresor": fs.FleetCell(N, 5), "mfd": None})]       # "mfd" missing: not evaluated
    stats = fs.compute_stats(_model(units=units))
    assert stats.evaluated == 1 and stats.per_unit["U1"].attention == 0


def test_the_title_names_the_fleet_or_all_of_them():
    assert fs.fleet_title("Rock Drilling Machine") == "Rock Drilling Machine"
    assert fs.fleet_title(["Camión", "Pala"]) == "Camión · Pala"
    assert fs.fleet_title(None) == fs.fleet_title([]) == "Todas las flotas"


# ---- the page ------------------------------------------------------------------------------------


def test_the_reference_case_is_one_a4_landscape_page_with_every_section():
    document = _render(_model())
    assert len(document) == 1
    page = document[0]
    assert round(page.rect.width) == 842 and round(page.rect.height) == 595                 # A4 landscape
    text = page.get_text()
    for expected in ("RESUMEN DE FLOTA", "Rock Drilling Machine", "Cliente:", "CDA", "Sitio / Área:", "Todos los sitios",
                     "Datos al", "2026-11-30", "Máquinas", "de 63 evaluados",
                     "Componentes que requieren atención", "con muestra desactualizada", "en 7 de 10 máquinas",
                     "Muestras desactualizadas (más de 90 d)", "Estado por componente y máquina", "Más de 90 d sin muestra",
                     "Sin componente", "Unidad", "Estado máquina", "Requieren atención",
                     "Cifra = días desde la última muestra", "umbral configurable", "Generado 2026-11-30 · Página 1 de 1",
                     "Resumen de flota · Rock Drilling Machine · Datos al 2026-11-30"):
        assert expected in text, expected
    for unit in DATA:
        assert text.count(unit) == 1
    assert "Estado:" not in text and "Todos los estados" not in text and "Unidades:" not in text   # no Estado filter, no pick
    assert "[Cliente]" not in text and "[ Logo ]" not in text and "Mockup" not in text and "umbral de 90 d ilustrativo" not in text


def test_no_text_is_under_12_px():
    document = _render(_generated(12, 11))
    sizes = {round(span["size"], 2) for page in document for block in page.get_text("dict")["blocks"] if block["type"] == 0
             for line in block["lines"] for span in line["spans"] if span["text"].strip()}
    assert sizes and min(sizes) >= 9.0                                    # 12 px at 96 dpi = 9 pt


def test_every_cell_shows_days_and_the_dash_when_there_is_no_component():
    page = _render(_model())[0]
    words = page.get_text()
    days = re.findall(r"^(\d[\d.]*) d$", words, flags=re.M)
    expected = sum(1 for _s, cells in DATA.values() for cell in cells if cell)
    assert len(days) == expected == 63
    assert "603" in days and "621" in days
    missing = sum(1 for _s, cells in DATA.values() for cell in cells if cell is None)
    # the legend's "—" + one per missing cell
    assert words.count("—") == missing + 1


def test_rows_follow_the_order_they_were_given_machine_status_then_unit():
    page = _render(_model())[0]
    placed = sorted(((page.search_for(u)[0].y0, u) for u in DATA))
    assert [u for _y, u in placed] == list(DATA)


def test_a_stale_cell_has_a_dashed_border_and_a_clock_whatever_its_status():
    page = _render(_model())[0]
    dashed = [d for d in page.get_drawings() if d.get("dashes") and "[" in str(d["dashes"]) and str(d["dashes"]).strip() != "[] 0"]
    # 14 stale cells + the legend's sample
    assert len(dashed) == 14 + 1
    # the flagged-and-stale cells keep their status tint under the dashed border
    red_dashed = [d for d in dashed if d.get("color") and d["color"][0] > 0.6 and d["color"][1] < 0.2]
    assert len(red_dashed) == 2


def test_status_is_shape_plus_word_not_color_only():
    page = _render(_model())[0]
    text = page.get_text()
    for word in ("Anormal", "Alerta"):
        assert word in text
    # the shapes are vector paths: many more drawings than the stale borders alone
    assert len(page.get_drawings()) > 150


def test_the_threshold_is_configurable_and_shown():
    document = _render(_model(stale_days=30))
    text = _text(document)
    assert "más de 30 d" in text and "Más de 30 d sin muestra" in text and "más de 30 d sin muestra" in text
    assert "(más de 90 d)" not in text


def test_english_pdf_uses_the_english_labels():
    with forced_language("en"):
        text = _text(_render(_model()))
    assert "FLEET SUMMARY" in text and "Components needing attention" in text and "Page 1 of 1" in text
    assert "Resumen" not in text


# ---- columns and modes ----------------------------------------------------------------------------


def _flat(page_or_text) -> str:
    text = page_or_text if isinstance(page_or_text, str) else page_or_text.get_text()
    return re.sub(r"\s+", " ", text)


def _x(page, text):
    """The x of `text` in the table's header row (the cards and notes say "atención" too)."""
    line_y = page.search_for("Estado máquina")[0].y0
    return min((r for r in page.search_for(text) if abs(r.y0 - line_y) < 40), key=lambda r: abs(r.y0 - line_y)).x0


def _rotated_lines(page):
    return [line for block in page.get_text("dict")["blocks"] if block["type"] == 0 for line in block["lines"]
            if line["dir"] != (1.0, 0.0)]


def _dashed(page):
    return [d for d in page.get_drawings() if d.get("dashes") and str(d["dashes"]).strip() != "[] 0"]


def test_column_order_is_unit_status_then_the_components():
    page = _render(_generated(5, 4, 3))[0]
    order = [_x(page, name) for name in ("Unidad", "Estado máquina", "Componente 0", "Componente 3",
                                         "Otros componentes (3)")]
    assert order == sorted(order) and len(set(order)) == 5
    text = page.get_text()
    assert "Desact." not in text and "Atención" not in text    # no Atención / Desact. columns


def test_full_mode_up_to_8_columns_counting_otros_has_horizontal_headers_and_days_with_unit():
    assert not fs.is_compact(8) and fs.is_compact(9)
    page = _render(_generated(6, 7, 2))[0]                                   # 7 + Otros = 8 columns: full
    assert re.search(r"^\d+ d$", page.get_text(), flags=re.M)
    assert page.search_for("Componente 6") and page.search_for("Otros componentes (2)")
    assert not _rotated_lines(page)


def test_compact_mode_over_8_columns_keeps_the_n_d_text_and_rotates_the_headers():
    page = _render(_generated(6, 9))[0]                                      # 9 columns: compact
    text = page.get_text()
    assert re.search(r"^\d+ d$", text, flags=re.M)                           # symbol + "N d", as in full mode
    rotated = _rotated_lines(page)
    assert len(rotated) >= 9                                                 # every component
    assert all(span["size"] >= 9.0 for line in rotated for span in line["spans"])
    assert max(len(line["spans"][0]["text"]) for line in rotated) > 0


def test_compact_cells_cap_the_days_at_999_plus():
    assert fs.days_cell_text(1234, True) == "999+" and fs.days_cell_text(999, True) == "999 d" and fs.days_cell_text(12, True) == "12 d"
    assert fs.days_cell_text(1234, False) == "1.234 d"
    model = _generated(4, 9)
    model.units[0].cells["c0"] = fs.FleetCell(N, 1500)
    assert "999+" in _render(model)[0].get_text()


def test_compact_column_widths_follow_the_requirement():
    assert (fs.C_UNIT_W, fs.C_STATUS_W) == (48.0, 60.0)                                                      # 64 / 80 px
    assert fs.C_MIN_COMPONENT_W == 33.75 and fs.C_HEADER_H == 90.0                                          # 45 px, 120 px
    widest = fs.CONTENT_W - (fs.C_UNIT_W + fs.C_STATUS_W)
    assert widest / fs.BLOCK_MAX_COLUMNS >= fs.C_MIN_COMPONENT_W                                             # 18 columns fit


def test_a_long_header_grows_the_header_row_instead_of_being_cut():
    name = "Mando Final Delantero Izquierdo Superior Trasero Auxiliar"
    model = _generated(4, 9)
    model.components[0] = ("c0", name)
    block = fs.column_list(model)
    assert fs.rotated_lines(name)[1]                                                       # too long for the base header...
    height = fs.compact_header_height(block)
    assert fs.C_HEADER_H < height <= fs.C_HEADER_MAX_H and not fs.rotated_lines(name, height)[1]   # ...fits the grown one
    assert fs.compact_header_height(fs.column_list(_generated(4, 9))) == fs.C_HEADER_H     # short names: the base height
    text = _text(_render(model))
    assert "…" not in text and "Componentes, en orden" not in text                          # nothing cut: nothing to repeat


def test_a_header_beyond_the_tallest_row_is_cut_and_the_full_names_are_printed():
    long_name = " ".join(["Mando Final Delantero Izquierdo Superior Trasero Auxiliar"] * 3)
    model = _generated(4, 9)
    model.components[0] = ("c0", long_name)
    text = _text(_render(model))
    assert fs.compact_header_height(fs.column_list(model)) == fs.C_HEADER_MAX_H
    assert fs.rotated_lines(long_name, fs.C_HEADER_MAX_H)[1] and not fs.rotated_lines("Motor Diesel")[1]
    assert "…" in text and f"Componentes, en orden: {long_name}" in text.replace("\n", " ")
    assert "Componentes, en orden" not in _text(_render(_generated(4, 9)))                  # nothing cut: nothing to repeat


def test_the_legend_has_the_otros_item_only_with_an_otros_column():
    assert "Otros: n componentes con dato" not in _text(_render(_generated(4, 5)))
    assert "Otros: n componentes con dato" in _text(_render(_generated(4, 5, 2)))
    assert "×n" in _text(_render(_generated(4, 9, 2)))


def test_compact_stale_cells_are_dashed_without_a_clock():
    model = _generated(4, 9)
    stale = sum(1 for u in model.units for c in u.cells.values() if c and c.days > 90)
    page = _render(model)[0]
    assert len(_dashed(page)) == stale + 1                                                   # + the legend's sample


def test_long_unit_ids_widen_the_unit_column_instead_of_being_cut():
    model = _generated(4, 6)
    model.units[0].unit = "Lomas Bayas 1 _ RACK 1"
    model.units[1].unit = "220_FDR_101"
    text = _flat(_render(model)[0])
    assert "Lomas Bayas 1 _ RACK 1" in text and "220_FDR_101" in text and "…" not in text
    assert fs._unit_width(model, 6, False) > fs.UNIT_W
    # the columns keep their minimum widths: 45 px compact, 80 px full
    compact = _generated(4, 17)
    compact.units[0].unit = "Lomas Bayas 1 _ RACK 1"
    width = fs._unit_width(compact, 17, True)
    assert (fs.CONTENT_W - width - fs.C_STATUS_W) / 17 >= fs.C_MIN_COMPONENT_W - 1e-6
    # at 18 columns there is no room: the id wraps on two lines but every character is still printed
    wide = _generated(4, 18)
    wide.units[0].unit = "Lomas Bayas 1 _ RACK 1"
    flat = _flat(_render(wide)[0])
    assert "Lomas Bayas" in flat and "RACK 1" in flat


def test_the_otros_detail_keeps_long_unit_and_component_names_on_their_rows():
    unit = fs.FleetUnit("Lomas Bayas 1 _ RACK 1", A, {"c0": fs.FleetCell(N, 5), "g0": fs.FleetCell(A, 12)})
    page = _render(_model(components=[("c0", "Uno")], grouped=[("g0", "Mando Final Delantero Izquierdo Superior")],
                          units=[unit]))[0]
    text = _flat(page)
    assert text.count("Lomas Bayas 1 _ RACK 1") == 2                                        # the matrix row + the detail row
    assert "Mando Final Delantero Izquierdo Superior" in text


# ---- Otros componentes ----------------------------------------------------------------------------


def test_every_count_comes_from_the_components_including_the_grouped_ones():
    model = _generated(9, 3, 4)
    stats = fs.compute_stats(model)
    every = [key for key, _ in model.components + model.grouped]
    flagged = [c for u in model.units for k in every if (c := u.cells.get(k)) and c.status in (A, L)]
    assert stats.total.attention == len(flagged)
    assert stats.evaluated == sum(1 for u in model.units for k in every if u.cells.get(k))
    assert sum(t.attention for t in stats.per_unit.values()) == stats.total.attention
    assert sum(t.attention for t in stats.per_component.values()) == stats.total.attention
    others = [u.cells[k] for u in model.units for k, _ in model.grouped if u.cells.get(k)]
    assert (stats.others.abnormal, stats.others.alert) == (sum(c.status == A for c in others), sum(c.status == L for c in others))
    assert stats.others.stale == sum(c.days > 90 for c in others)


def test_the_otros_cell_is_the_worst_status_and_the_number_of_components_with_data():
    unit = fs.FleetUnit("U", N, {"g0": fs.FleetCell(N, 5), "g1": fs.FleetCell(A, 400), "g2": None, "g3": fs.FleetCell(L, 9)})
    group = [("g0", "a"), ("g1", "b"), ("g2", "c"), ("g3", "d")]
    assert fs.others_cell(unit, group) == ("Anormal", 3)                                    # the platform's own group_summary
    assert fs.others_cell(fs.FleetUnit("V", N, {}), group) is None
    page = _render(_generated(6, 3, 3))[0]
    assert re.search(r"×\d", page.get_text())


def test_the_otros_cell_carries_no_stale_marker():
    unit = fs.FleetUnit("U1", A, {"c0": fs.FleetCell(N, 5), "g0": fs.FleetCell(A, 900)})
    page = _render(_model(components=[("c0", "Uno")], grouped=[("g0", "Raro")], units=[unit]))[0]
    # the legend's sample and the detail's 900 d (a component, stale) are dashed; the Otros cell itself is not
    assert len(_dashed(page)) == 2


def test_the_otros_detail_lists_every_grouped_component_with_data_in_matrix_order():
    model = _generated(12, 4, 3)
    page_text = _text(_render(model))
    detail = fs.others_detail(model)
    assert {cell.status for _u, _label, cell in detail} == {N, L, A}                       # Normal rows are in it too
    assert [(u, label) for u, label, _c in detail] == [(u.unit, label) for u in model.units for k, label in model.grouped
                                                       if u.cells.get(k)]
    # the rows add up to the ×n of the Otros column
    assert len(detail) == sum(fs.others_cell(u, model.grouped)[1] for u in model.units if fs.others_cell(u, model.grouped))
    flagged = detail
    assert "Otros componentes (3)" in page_text and f"datos en menos del {GROUP_COVERAGE_PCT} % de las unidades" in page_text
    assert "Otro 0 · Otro 1 · Otro 2" in page_text.replace("\n", " ")
    assert "Días desde la muestra" in page_text
    for _unit, label, _cell in flagged[:3]:
        assert label in page_text


def test_the_otros_detail_marks_stale_days_with_a_dashed_box():
    unit = fs.FleetUnit("U1", A, {"c0": fs.FleetCell(N, 5), "g0": fs.FleetCell(A, 900), "g1": fs.FleetCell(L, 12)})
    page = _render(_model(components=[("c0", "Uno")], grouped=[("g0", "Raro"), ("g1", "Otro")], units=[unit]))[0]
    assert len(_dashed(page)) == 2                                                           # the legend's sample + the 900 d
    assert "900 d" in page.get_text() and "12 d" in page.get_text()


def test_a_normal_grouped_component_is_in_the_detail():
    unit = fs.FleetUnit("U1", N, {"c0": fs.FleetCell(N, 5), "g0": fs.FleetCell(N, 9)})
    model = _model(components=[("c0", "Uno")], grouped=[("g0", "Raro")], units=[unit])
    text = _text(_render(model))
    assert fs.others_detail(model) == [("U1", "Raro", fs.FleetCell(N, 9))]
    assert "Ningún componente de Otros" not in text and "Otros componentes (1)" in text and "9 d" in text


def test_when_no_grouped_component_has_data_the_section_says_so():
    unit = fs.FleetUnit("U1", N, {"c0": fs.FleetCell(N, 5), "g0": None})
    text = _text(_render(_model(components=[("c0", "Uno")], grouped=[("g0", "Raro")], units=[unit])))
    assert "Ningún componente de Otros tiene datos en las unidades impresas" in text and "Otros componentes (1)" in text


def test_without_an_otros_column_there_is_no_otros_section():
    text = _text(_render(_model()))
    assert "Otros componentes" not in text and "Ningún componente de Otros" not in text


def test_a_long_otros_list_still_renders_across_pages():
    model = _generated(120, 4, 6)
    document = _render(model)
    assert len(document) >= 3 and all(f"Página {n} de {len(document)}" in p.get_text() for n, p in enumerate(document, 1))
    assert len(fs.others_detail(model)) > 20


# ---- pagination ----------------------------------------------------------------------------------


def test_rows_never_split_and_the_header_repeats_and_summary_closes_the_table():
    model = _generated(60, 8)
    document = _render(model)
    assert len(document) > 1
    for number, page in enumerate(document, start=1):
        text = page.get_text()
        assert f"Página {number} de {len(document)}" in text
        assert "Unidad" in text and "Estado máquina" in _flat(text)                       # header row on every page
        if number > 1:
            assert "Componentes que requieren atención" not in text                      # cards: page 1 only
            assert "Máquinas" not in text and "Cliente: " not in text
            assert "RESUMEN DE FLOTA" in text and "CDA · Datos al 2026-11-30" in text    # the running header
    full = _text(document)
    assert all(full.count(u.unit) == 1 for u in model.units)                              # a row is in one piece
    last = document[-1]
    summary = last.search_for("Requieren atención")[0]
    assert all(last.search_for(u.unit)[0].y0 < summary.y0 for u in model.units if last.search_for(u.unit))
    assert full.count("Requieren atención") == 2 and full.count("Muestras desactualizadas") >= 1      # the row + the footnote that explains it


def test_the_summary_rows_never_sit_alone_at_the_top_of_a_page():
    checked = 0
    for units in range(8, 60):
        document = _render(_generated(units, 8))
        last = document[-1]
        assert last.search_for("Requieren atención")
        machines_on_last = [f"U{i:03d}" for i in range(units) if last.search_for(f"U{i:03d}")]
        if len(document) > 1:
            assert machines_on_last, f"{units} machines: the summary rows are alone on page {len(document)}"
            checked += 1
    assert checked > 10


def test_up_to_18_columns_are_never_split_by_columns():
    for columns in (9, 14, 18):
        model = _generated(30, columns - 1, 2)                                            # + Otros
        document = _render(model)
        text = _text(document)
        assert len(fs.column_list(model)) == columns and fs.block_sizes(columns) == [columns]
        in_detail = [unit for unit, _label, _cell in fs.others_detail(model)]
        assert all(text.count(u.unit) == 1 + in_detail.count(u.unit) for u in model.units)   # one matrix row each
        closing = next(i for i, page in enumerate(document) if page.search_for("Requieren atención") and page.search_for("Estado máquina"))
        assert all(page.search_for("Estado máquina") for page in document[:closing + 1])        # the header row repeats until the summary


def _dozer():
    """21 machines, 17 components with a column of their own and 5 under Otros (6 machines have data there)."""
    model = _generated(21, 17, 5)
    for index, unit in enumerate(model.units):
        for key, _ in model.grouped:
            unit.cells.pop(key, None)
        if index % 4 == 0:
            unit.cells["g0"] = fs.FleetCell((A, L, N)[index % 3], 30 + index * 9)
    return model


def test_the_dozer_case_18_columns_is_two_pages():
    model = _dozer()
    document = _render(model)
    assert len(fs.column_list(model)) == 18 and len(document) == 2
    first, second = document
    assert first.search_for("Máquinas") and not second.search_for("Máquinas")
    assert "Otros componentes (5)" in _flat(second) and "Días desde la muestra" in _flat(second)


def test_blocks_above_18_columns_are_balanced_and_each_starts_a_page():
    assert fs.block_sizes(18) == [18] and fs.block_sizes(19) == [10, 9] and fs.block_sizes(20) == [10, 10]
    assert fs.block_sizes(36) == [18, 18] and fs.block_sizes(37) == [13, 12, 12]
    for count in range(19, 80):
        sizes = fs.block_sizes(count)
        assert sum(sizes) == count and max(sizes) <= 18 and max(sizes) - min(sizes) <= 1
    model = _generated(6, 19, 2)                                                          # 19 + Otros = 20
    columns = fs.column_list(model)
    assert len(columns) == 20 and columns[-1].kind == "others"
    document = _render(model)
    assert len(document) >= 2
    first, second = document[0], document[1]
    for page in (first, second):
        for name in ("Unidad", "Estado máquina"):
            assert name in _flat(page), name                                              # each block repeats them
        assert _rotated_lines(page)
    full_first, full_second = _flat(first), _flat(second)
    assert "Componente 0" in full_first and "Componente 18" not in full_first
    assert "Componente 18" in full_second and "Otros componentes (2)" in full_second
    assert "Otros componentes (2)" not in full_first                                       # Otros is in the last block


# ---- logos ---------------------------------------------------------------------------------------


def _png(path, size, color):
    from PIL import Image

    Image.new("RGB", size, color).save(path)
    return path


def test_both_logos_in_the_top_right_client_first_and_without_distortion(tmp_path):
    logos = PdfLogos(client_name="CDA", client_logo=_png(tmp_path / "c.png", (500, 120), (10, 60, 120)),
                     coddi_logo=_png(tmp_path / "k.png", (300, 100), (40, 40, 40)))
    page = _render(_model(logos=logos))[0]
    rects = sorted((page.get_image_rects(i[0])[0] for i in page.get_images()), key=lambda r: r.x0)
    assert len(rects) == 2
    client, coddi = rects
    assert client.x1 <= coddi.x0 and coddi.x1 > page.rect.width * 0.9 and coddi.y0 < page.rect.height * 0.15
    assert all(r.height <= 30.01 and r.width <= 90.01 for r in rects)                       # the 120 x 40 px slot
    assert abs(client.width / client.height - 500 / 120) < 0.01 and abs(coddi.width / coddi.height - 3) < 0.01


def test_without_a_client_logo_the_name_is_text_and_the_pdf_still_builds(tmp_path):
    for client_logo in (None, tmp_path / "missing.png"):
        logos = PdfLogos(client_name="ACME MINERA", client_logo=client_logo, coddi_logo=_png(tmp_path / "k.png", (300, 100), (40, 40, 40)))
        page = _render(_model(client="ACME MINERA", logos=logos))[0]
        assert len(page.get_images()) == 1 and "ACME MINERA" in page.get_text()


def test_the_real_assets_work_for_every_client_with_a_file():
    for client in ("CDA", "EMIN", "CAPSTONE"):
        page = _render(_model(client=client, logos=resolve_logos(client)))[0]
        assert len(page.get_images()) == 2
    # ENEX's file is white on transparent (made for the dark top bar): it is retrieved and printed on a dark chip
    logos = resolve_logos("ENEX")
    assert logos.client_logo is not None and logos.client_logo.name == "enex.png"
    enex = _render(_model(client="ENEX", logos=logos))[0]
    assert len(enex.get_images()) == 2
    rects = sorted((enex.get_image_rects(i[0])[0] for i in enex.get_images()), key=lambda r: r.x0)
    assert all(r.height <= 30.01 and r.width <= 90.01 for r in rects)


# ---- the page's filters -> the model --------------------------------------------------------------


def _classified():
    rows = []
    layout = {"U1": {"motor": ("Anormal", "2026-06-01"), "freno": ("Normal", "2026-11-20")},
              "U2": {"motor": ("Alerta", "2026-11-10")},
              "U3": {"motor": ("Normal", "2026-11-10")}}
    for unit, components in layout.items():
        for component, (status, day) in components.items():
            rows.append({"unitId": unit, "machineName": "camion", "componentName": component, "site": "Mina",
                         "sampleDate": pd.Timestamp(day), "report_status": status, "ai_recommendation": ""})
    return pd.DataFrame(rows)


@pytest.fixture
def fleet(monkeypatch):
    from dashboard.components import oil_fleet_matrix as m

    classified = _classified()

    class _Path:
        def exists(self):
            return True

    class _Settings:
        get_classified_reports_path = get_machine_status_path = staticmethod(lambda client: _Path())

    monkeypatch.setattr(m, "get_settings", lambda: _Settings())
    monkeypatch.setattr(m, "load_oil_classified", lambda client: classified.copy())
    monkeypatch.setattr(m, "load_machine_status_for_client", lambda client: pd.DataFrame(
        {"unit_id": ["U1", "U2", "U3"], "overall_status": ["Anormal", "Alerta", "Normal"]}))
    return m


def test_the_model_is_the_dashboards_own_matrix(fleet):
    from dashboard.components.oil_fleet_matrix import build_fleet_matrix_data

    selection = ["motor", "freno"]
    model = cb.build_fleet_summary("cda", None, "camion", None, selection, today="2026-11-30", logos=NO_LOGOS)
    screen = build_fleet_matrix_data("cda", None, "camion", None, selection, today="2026-11-30")
    assert [k for k, _ in model.components] == screen["columns"]                            # the order of the screen
    assert [k for k, _ in model.grouped] == screen["grouped"]                               # "Otros componentes", from the platform's rule
    assert [u.unit for u in model.units] == [r["id"] for r in screen["rows"]] == ["U1", "U2", "U3"]
    assert [u.status for u in model.units] == ["Anormal", "Alerta", "Normal"]
    assert model.units[0].cells["motor"] == fs.FleetCell("Anormal", 182)                    # days as the screen computes them
    assert model.units[0].cells["freno"] == fs.FleetCell("Normal", 10)
    assert "freno" not in model.units[1].cells                                              # no component: "—"
    assert (model.fleet_title, model.client, model.data_date) == ("Camión", "CDA", "2026-11-30")
    assert model.site_text == "Todos los sitios" and model.units_text == ""                  # no pick: no Unidades item
    assert model.stale_days == 90


def test_the_rows_follow_the_sort_applied_on_screen_and_the_note_says_so(fleet):
    default = cb.build_fleet_summary("cda", None, "camion", None, ["motor", "freno"], today="2026-11-30", logos=NO_LOGOS)
    by_unit = cb.build_fleet_summary("cda", None, "camion", None, ["motor", "freno"], {"sort": {"col": "unit_id", "dir": "desc"}},
                                     today="2026-11-30", logos=NO_LOGOS)
    by_motor = cb.build_fleet_summary("cda", None, "camion", None, ["motor", "freno"], {"sort": {"col": "motor", "dir": "asc"}},
                                      today="2026-11-30", logos=NO_LOGOS)
    assert [u.unit for u in default.units] == ["U1", "U2", "U3"] and default.order_text == "Estado Máquina (peor estado primero), luego Unidad (ascendente)"
    assert [u.unit for u in by_unit.units] == ["U3", "U2", "U1"] and by_unit.order_text == "Unidad (descendente)"
    assert [u.unit for u in by_motor.units] == ["U3", "U2", "U1"] and by_motor.order_text == "Motor (mejor estado primero)"
    assert "Orden: Unidad (descendente)." in _flat(_render(by_unit)[0])
    assert cb.order_text({"col": "unit_id", "dir": "asc"}) == "Unidad (ascendente)"
    assert cb.order_text({"col": "machine_status", "dir": "desc"}) == "Estado Máquina (peor estado primero)"
    # a rule marks each change of machine status only when the rows are ordered by it
    assert default.group_by_status and not by_unit.group_by_status and not by_motor.group_by_status
    assert cb.build_fleet_summary("cda", None, "camion", None, ["motor"], {"sort": {"col": "machine_status", "dir": "desc"}},
                                  today="2026-11-30", logos=NO_LOGOS).group_by_status


def test_the_export_needs_a_machine_and_a_component():
    data = {"message": None, "rows": [{"id": "U1"}]}
    assert cb.can_export(data, ["motor"])
    assert not cb.can_export(data, []) and not cb.can_export(data, None)
    assert not cb.can_export({"message": "x", "rows": []}, ["motor"]) and not cb.can_export(None, ["motor"])


def test_the_filters_reach_the_model(fleet):
    model = cb.build_fleet_summary("cda", "Mina", "camion", ["U2", "U1"], ["motor"], today="2026-11-30", logos=NO_LOGOS)
    assert model.site_text == "Mina" and model.units_text == "2 de 3"
    assert [k for k, _ in model.components] == ["motor"] and [u.unit for u in model.units] == ["U1", "U2"]
    stats = fs.compute_stats(model)
    assert (stats.machines, stats.evaluated, stats.total.attention, stats.total.stale) == (2, 2, 2, 1)   # U1 motor: 182 d


def test_no_machine_means_nothing_to_export(fleet):
    for args in (("cda", None, None, None, ["motor"]), ("cda", "Nowhere", "camion", None, ["motor"]),
                 ("cda", None, "camion", None, []), ("cda", None, "camion", None, None)):       # no machine / no component
        with pytest.raises(cb.NothingToExport):
            cb.build_fleet_summary(*args, today="2026-11-30", logos=NO_LOGOS)
    assert not cb.has_machines(None) and not cb.has_machines({"message": "x", "rows": []}) and not cb.has_machines({"rows": []})
    assert cb.has_machines({"message": None, "rows": [{"id": "U1"}]})


def test_the_file_name():
    assert cb.pdf_filename("Rock Drilling Machine", "2026-11-30") == "Resumen-flota_Rock-Drilling-Machine_2026-11-30.pdf"
    assert cb.pdf_filename("Camión", "2026-11-30") == "Resumen-flota_Camión_2026-11-30.pdf"
    assert cb.pdf_filename("Camión · Pala", "2026-11-30") == "Resumen-flota_Camión-Pala_2026-11-30.pdf"


def test_generate_returns_a_real_pdf_and_its_name(fleet, monkeypatch):
    monkeypatch.setattr(cb, "resolve_logos", lambda client: NO_LOGOS)
    pdf, name = cb.generate_fleet_summary_pdf("cda", None, "camion", None, ["motor", "freno"])
    assert pdf[:5] == b"%PDF-" and name == f"Resumen-flota_Camión_{pd.Timestamp.now().strftime('%Y-%m-%d')}.pdf"


def test_the_button_is_wired_into_the_page_and_the_app():
    from dashboard.tabs.tab_machines import create_machines_tab

    ids = set()

    def walk(node):
        if getattr(node, "id", None) and isinstance(node.id, str):
            ids.add(node.id)
        children = getattr(node, "children", None)
        for child in children if isinstance(children, (list, tuple)) else [children]:
            if hasattr(child, "children") or hasattr(child, "id"):
                walk(child)

    walk(create_machines_tab())
    assert {"fleet-pdf-button", "fleet-pdf-loading", "fleet-pdf-feedback", "fleet-pdf-download"} <= ids
    source = open("dashboard/app.py", encoding="utf-8").read()
    assert "register_fleet_summary_pdf_callbacks(app)" in source


def test_catalogs_have_every_pdf_key_in_both_languages():
    keys = [k for k in load_catalog("es") if k.startswith("fleet_pdf.")] + [
        "tab_machines.descargar_resumen_pdf", "tab_machines.generando_resumen_pdf", "tab_machines.error_resumen_pdf"]
    assert len(keys) > 25
    assert all(k in load_catalog("en") for k in keys)


# ---- the screen state: Unidades, the sort, "Otros componentes" expanded or collapsed -------------------------


def _build(fleet, units=None, components=("motor", "freno"), view=None):
    return cb.build_fleet_summary("cda", None, "camion", units, list(components), view, today="2026-11-30", logos=NO_LOGOS)


def test_the_header_has_no_estado_item_and_shows_unidades_only_when_units_are_picked(fleet):
    plain = _flat(_render(_build(fleet))[0])
    assert "Estado:" not in plain and "Unidades:" not in plain
    assert "Cliente: CDA · Sitio / Área: Todos los sitios · Datos al 2026-11-30" in plain
    picked = _flat(_render(_build(fleet, ["U2", "U3"]))[0])
    assert "Cliente: CDA · Sitio / Área: Todos los sitios · Unidades: 2 de 3 · Datos al 2026-11-30" in picked
    assert "Estado:" not in picked
    with forced_language("en"):
        assert "Units: 2 of 3" in _flat(_render(_build(fleet, ["U2", "U3"]))[0])


def test_only_the_picked_units_are_printed_and_every_total_is_recomputed_from_them(fleet):
    everyone = _build(fleet)
    picked = _build(fleet, ["U3", "U2"])
    assert [u.unit for u in picked.units] == ["U2", "U3"]                                  # the screen's order, not the pick's
    text = _text(_render(picked))
    assert "U2" in text and "U3" in text and "U1" not in text
    full, part = fs.compute_stats(everyone), fs.compute_stats(picked)
    assert (full.machines, part.machines) == (3, 2)
    assert part.by_status == {"Anormal": 0, "Alerta": 1, "Normal": 1}
    assert part.total.attention == 1 and part.evaluated == 2                                  # U1's cells are not counted


def test_an_empty_pick_means_every_unit(fleet):
    assert [u.unit for u in _build(fleet, []).units] == [u.unit for u in _build(fleet, None).units] == ["U1", "U2", "U3"]
    assert _build(fleet, []).units_text == ""


def test_a_pick_that_matches_no_unit_has_nothing_to_export(fleet):
    with pytest.raises(cb.NothingToExport):
        _build(fleet, ["nope"])


def test_the_estado_filter_is_gone_from_the_page_and_the_callbacks():
    from dashboard.tabs.tab_machines import create_machines_tab

    ids = set()

    def walk(node):
        if getattr(node, "id", None) and isinstance(node.id, str):
            ids.add(node.id)
        children = getattr(node, "children", None)
        for child in children if isinstance(children, (list, tuple)) else [children]:
            if hasattr(child, "children") or hasattr(child, "id"):
                walk(child)

    walk(create_machines_tab())
    assert "fleet-status-filter" not in ids
    assert {"fleet-site-filter", "fleet-machine-type-filter", "fleet-unit-filter", "fleet-unit-scope",
            "fleet-pdf-button-wrap", "fleet-pdf-scope"} <= ids
    for path in ("dashboard/callbacks/machines_callbacks.py", "dashboard/callbacks/fleet_summary_pdf_callbacks.py"):
        assert "fleet-status-filter" not in open(path, encoding="utf-8").read()


def test_the_selected_count_chip_is_translated_in_both_multi_selects():
    from dashboard.tabs.tab_machines import create_machines_tab
    from src.i18n import t

    found = {}

    def walk(node):
        if getattr(node, "id", None) in ("fleet-unit-filter", "fleet-component-columns-selector"):
            found[node.id] = node.labels
        children = getattr(node, "children", None)
        for child in children if isinstance(children, (list, tuple)) else [children]:
            if hasattr(child, "children") or hasattr(child, "id"):
                walk(child)

    walk(create_machines_tab())
    assert set(found) == {"fleet-unit-filter", "fleet-component-columns-selector"}
    for labels in found.values():
        assert labels["selected_count"] == t("tab_machines.seleccionadas") and "{num_selected}" in labels["selected_count"]


def test_group_collapsed_on_screen_is_one_column_plus_a_detail_with_every_grouped_component(fleet):
    model = _build(fleet, view={"expanded": False})
    assert [k for k, _ in model.components] == ["motor"] and [k for k, _ in model.grouped] == ["freno"]
    detail = fs.others_detail(model)
    assert detail == [("U1", "Freno", fs.FleetCell(N, 10))]                               # a Normal component is listed
    text = _flat(_render(model)[0])
    assert "Otros componentes (1)" in text and "Días desde la muestra" in text and "×1" in text


def test_group_expanded_on_screen_is_one_column_per_component_and_no_detail(fleet):
    model = _build(fleet, view={"expanded": True})
    assert [k for k, _ in model.components] == ["motor", "freno"] and model.grouped == []
    text = _flat(_render(model)[0])
    assert "Otros componentes" not in text and "Días desde la muestra" not in text and "×" not in text
    assert "Motor" in text and "Freno" in text
    assert fs.column_list(model)[-1].kind == "component"
    stats = fs.compute_stats(model)
    collapsed = fs.compute_stats(_build(fleet, view={"expanded": False}))
    assert (stats.total.attention, stats.total.stale, stats.evaluated) == (collapsed.total.attention, collapsed.total.stale,
                                                                          collapsed.evaluated)


def test_expanded_without_grouped_components_changes_nothing(fleet):
    collapsed, expanded = _build(fleet, None, ["motor"], {"expanded": False}), _build(fleet, None, ["motor"], {"expanded": True})
    assert collapsed.grouped == expanded.grouped == [] and collapsed.components == expanded.components


def test_the_printed_columns_are_exactly_the_selected_components_in_screen_order(fleet):
    screen = fleet.build_fleet_matrix_data("cda", None, "camion", None, ["freno", "motor"], today="2026-11-30")
    model = _build(fleet, components=["freno", "motor"], view={"expanded": True})
    assert [k for k, _ in model.components] == screen["columns"] + screen["grouped"]
    assert {k for u in model.units for k in u.cells} <= {"freno", "motor"}


def test_the_row_order_and_the_footnote_follow_the_screen_sort(fleet):
    model = _build(fleet, view={"sort": {"col": "unit_id", "dir": "asc"}})
    assert [u.unit for u in model.units] == ["U1", "U2", "U3"] and model.order_text == "Unidad (ascendente)"
    assert "Orden: Unidad (ascendente)." in _flat(_render(model)[0])
    desc = _build(fleet, view={"sort": {"col": "unit_id", "dir": "desc"}})
    assert [u.unit for u in desc.units] == ["U3", "U2", "U1"] and "Orden: Unidad (descendente)." in _flat(_render(desc)[0])
    assert "estado, luego unidad" not in _flat(_render(desc)[0])


def test_rows_are_all_pages_of_the_table_not_the_visible_one(fleet, monkeypatch):
    from dashboard.components import oil_fleet_matrix as m

    many = pd.DataFrame([{"unitId": f"U{i:03d}", "machineName": "camion", "componentName": "motor", "site": "Mina",
                          "sampleDate": pd.Timestamp("2026-11-20"), "report_status": "Normal", "ai_recommendation": ""}
                         for i in range(m.PAGE_SIZE * 2 + 5)])
    monkeypatch.setattr(m, "load_oil_classified", lambda client: many.copy())
    model = _build(fleet, components=["motor"], view={"page": 1})
    assert len(model.units) == m.PAGE_SIZE * 2 + 5


def test_nothing_is_cut_off_with_many_rows_and_many_columns(fleet):
    model = _generated(70, 25, 6)
    document = _render(model)
    text = _text(document)
    assert len(document) >= 4
    assert all(text.count(u.unit) >= 1 for u in model.units)
    assert all(label in _flat(text) for _key, label in model.components if len(label) <= 14)       # every column is somewhere
    for page in document[1:]:
        assert page.search_for("Unidad")                                                   # every page repeats a header row
    matrix_pages = [page for page in document if page.search_for("Estado máquina")]
    assert len(matrix_pages) >= 3 and all(page.search_for("Estado máquina") for page in matrix_pages)


# ---- the button: the sentence, the reason it is off -------------------------------------------------------


def _data(rows=3, fleet_units=3):
    return {"message": None, "rows": [{"id": f"U{i}"} for i in range(rows)], "fleet_units": fleet_units}


def test_the_scope_sentence_counts_units_and_components():
    assert cb.scope_text(_data(14, 14), None, ["a"] * 5) == "El PDF incluye las 14 unidades de la flota y los 5 componentes que ves en pantalla."
    assert cb.scope_text(_data(14, 14), [], ["a"] * 5) == cb.scope_text(_data(14, 14), None, ["a"] * 5)
    assert cb.scope_text(_data(2, 14), ["U1", "U2"], ["a"] * 3) == "El PDF incluye las 2 unidades elegidas y los 3 componentes que ves en pantalla."
    with forced_language("en"):
        assert "all 14 units of the fleet and the 5 components" in cb.scope_text(_data(14, 14), None, ["a"] * 5)


def test_the_button_is_off_with_a_reason_when_there_is_no_fleet_no_unit_or_no_component():
    ok = _data()
    assert cb.export_blocker("camion", ok, ["motor"]) is None
    assert cb.export_blocker(None, ok, ["motor"]) == "tab_machines.resumen_pdf_sin_flota"
    assert cb.export_blocker("camion", {"message": "x", "rows": []}, ["motor"]) == "tab_machines.resumen_pdf_sin_unidades"
    assert cb.export_blocker("camion", None, ["motor"]) == "tab_machines.resumen_pdf_sin_unidades"
    assert cb.export_blocker("camion", ok, []) == "tab_machines.resumen_pdf_sin_componentes"
    assert cb.export_blocker("camion", ok, None) == "tab_machines.resumen_pdf_sin_componentes"
    for key in ("sin_flota", "sin_unidades", "sin_componentes"):
        assert load_catalog("es")[f"tab_machines.resumen_pdf_{key}"] and load_catalog("en")[f"tab_machines.resumen_pdf_{key}"]


def test_the_scope_sentence_is_a_13px_grey_sentence_beside_the_button():
    css = open("dashboard/assets/fleet_filters.css", encoding="utf-8").read()
    block = css[css.index(".fleet-pdf-scope"):]
    assert "font-size: 13px" in block and "color: #6c757d" in block


# ---- the Unidades filter ---------------------------------------------------------------------------------


def test_the_unit_list_is_the_fleets_units_in_the_site_ordered_by_id(fleet):
    assert fleet.fleet_unit_ids("cda", None, "camion") == ["U1", "U2", "U3"]
    assert fleet.fleet_unit_ids("cda", "Mina", "camion") == ["U1", "U2", "U3"]
    assert fleet.fleet_unit_ids("cda", "Otro sitio", "camion") == []
    assert fleet.fleet_unit_ids("cda", None, None) == [] and fleet.fleet_unit_ids(None, None, "camion") == []


def test_unit_ids_are_ordered_ascending_whatever_their_case(fleet, monkeypatch):
    frame = _classified()
    frame["unitId"] = frame["unitId"].map({"U1": "b10", "U2": "A2", "U3": "b2"})
    monkeypatch.setattr(fleet, "load_oil_classified", lambda client: frame.copy())
    assert fleet.fleet_unit_ids("cda", None, "camion") == ["A2", "b10", "b2"]


def test_the_unit_filter_states(fleet, monkeypatch):
    from dashboard.callbacks import machines_callbacks as mc

    monkeypatch.setattr(mc, "fleet_unit_ids", fleet.fleet_unit_ids)
    # 1. no fleet: disabled, asks for one, nothing to pick
    options, value, disabled, placeholder, scope = mc.unit_filter_state("cda", None, None, ["U1"], None)
    assert (options, value, disabled, placeholder, scope) == ([], [], True, "Elige una flota primero", None)
    # 2. a fleet, no pick: enabled, "Todas las unidades…", the fleet's units
    options, value, disabled, placeholder, scope = mc.unit_filter_state("cda", None, "camion", [], None)
    assert [o["value"] for o in options] == ["U1", "U2", "U3"] and value == [] and not disabled
    assert placeholder == "Todas las unidades…" and scope == {"client": "cda", "fleet": "camion"}
    # the same fleet again keeps the pick; a new site keeps only the units it still has
    assert mc.unit_filter_state("cda", None, "camion", ["U2"], scope)[1] == ["U2"]
    assert mc.unit_filter_state("cda", "Mina", "camion", ["U2", "ghost"], scope)[1] == ["U2"]
    # a new fleet or client empties the pick (units belong to one fleet)
    assert mc.unit_filter_state("cda", None, "pala", ["U2"], scope)[1] == []
    assert mc.unit_filter_state("emin", None, "camion", ["U2"], scope)[1] == []
    # an unknown scope (first render) starts empty
    assert mc.unit_filter_state("cda", None, "camion", ["U2"], None)[1] == []

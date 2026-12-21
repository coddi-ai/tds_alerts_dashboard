"""Panel de Frecuencia > "Descargar PDF": the model built from the platform's own data (ranking rule, cards,
criteria, units panel, unit blocks), the pagination (a unit stays together, a tall one splits and continues,
the unit-level header repeats), the page furniture, the fallbacks and the button's state."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from dashboard.callbacks import frequency_pdf_callbacks as cb
from dashboard.components import frequency_pdf as fp
from dashboard.components.oil_frequency import serialize_rows
from dashboard.components.pdf_common import NO_LOGOS, PdfLogos
from src.data import sampling_frequency as sf

fitz = pytest.importorskip("pymupdf")

TODAY = date(2026, 12, 1)
GROUPS = {"motor": (15, "Motor Diesel"), "trans": (30, "Transmisión"), "mando": (60, "Mando Final")}


# ---- Synthetic platform data ---------------------------------------------------------------------------------


def _component(unit, name, group, days_since, avg=20.0, *, normalized=None):
    """One row of the platform's frame (the shape `build_frequency_rows` returns)."""
    interval = GROUPS[group][0]
    row = {column: None for column in sf.ROW_COLUMNS}
    row.update(unit_id=unit, machine="dozer", site="Faena", component=name, component_normalized=normalized or name,
               group=group, group_days=interval)
    if days_since is None:                      # "Sin muestra"
        row.update(status=sf.SIN_MUESTRA, last_sample=pd.NaT, interval_pct=float("nan"), due_date=pd.NaT)
        return row
    pct = days_since * 100.0 / interval
    status = sf.SOLICITAR if pct >= 100 else sf.PROXIMA if pct >= 80 else sf.AL_DIA
    last = pd.Timestamp(TODAY) - pd.Timedelta(days=days_since)
    row.update(status=status, last_sample=last, days_since=days_since, interval_pct=pct,
               due_date=last + pd.Timedelta(days=interval), days_to_due=interval - days_since, avg_hist=avg)
    return row


def platform_data(specs) -> dict:
    """The payload `build_frequency_data` returns, from `specs` = [(unit, [(name, group, days_since[, avg]), ...])]."""
    records = [_component(unit, *comp[:3], *(comp[3:4] or [20.0])) for unit, comps in specs for comp in comps]
    frame = pd.DataFrame(records, columns=sf.ROW_COLUMNS)
    frame["days_since"] = frame["days_since"].astype("Int64")
    frame["days_to_due"] = frame["days_to_due"].astype("Int64")
    frame["avg_hist"] = frame["avg_hist"].astype("Float64")
    for column in ("group_hours", "hours_since", "hours_pct", "hours_to_due", "hourmeter_limit", "avg_hours", "hourmeter_now"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("Float64")
    frame["meter_as_of"] = pd.to_datetime(frame["meter_as_of"], errors="coerce")
    rows = sf.sort_rows(frame)
    units = sf.summarize_units(rows)
    groups = []
    for key, (days, label) in GROUPS.items():
        mine = rows[rows["group"] == key]
        groups.append({
            "key": key, "days": days, "hours": None, "total": len(mine),
            "overdue": int((mine["status"] == sf.SOLICITAR).sum()),
            "components": sorted({str(c) for c in mine["component_normalized"]}),
            "avg": float(mine["avg_hist"].dropna().astype("float64").mean()) if len(mine) else None,
        })
    return {
        "rev": 1, "message": None, "as_of": "2026-11-28", "mode": "days", "hours": {}, "keep_view": False,
        "today": TODAY.isoformat(), "rows": serialize_rows(rows), "units": units, "counts": sf.status_counts(rows),
        "total": len(rows), "n_units": len(units), "pending_units": sum(1 for u in units if u["solicitar"]),
        "groups": groups,
    }


# The reference unit of the requirement (WDZ003, Datos al 2026-12-01).
WDZ003 = ("WDZ003", [("Motor Diesel", "motor", 88, 18.0), ("Transmisión", "trans", 114, 21.0),
                     ("Mando Final Delantero Derecho", "mando", 180, 111.0),
                     ("Mando Final Delantero Izquierdo", "mando", 160, 60.0),
                     ("Mando Final Trasero Izquierdo", "mando", 136, 79.0),
                     ("Mando Final Trasero Derecho", "mando", 114, 70.0)])


def _build(data, **kwargs):
    return cb.build_frequency_pdf("enex", None, "dozer", None, "all", "all", data=data, logos=NO_LOGOS,
                                  generated_on="2026-12-01", **kwargs)


def _render(model, compress=False):
    return fitz.open(stream=fp.render_frequency_pdf(model, compress=compress), filetype="pdf")


def _text(document) -> str:
    return "\n".join(page.get_text() for page in document)


def many_units(n_units, per_unit=6):
    names = [("Motor Diesel", "motor"), ("Transmisión", "trans"), ("Mando Final Derecho", "mando"),
             ("Mando Final Izquierdo", "mando"), ("Mando Final Trasero", "mando"), ("Mando Final Delantero", "mando")]
    return [(f"U{index:03d}", [(name, group, (index * 7 + k * 13) % 200, 30.0) for k, (name, group) in enumerate(names[:per_unit])])
            for index in range(n_units)]


# ---- Reference values of the requirement -----------------------------------------------------------------------


def test_the_reference_unit_reproduces_the_requirements_detail_table():
    model = _build(platform_data([WDZ003]))
    unit = model.units[0]
    assert unit.unit == "WDZ003" and unit.count_text == "6 de 6"
    assert unit.late_text == "Motor Diesel · vencida hace 73 d"
    assert unit.latest_text == "2026-09-04 · hace 88 d"
    table = [(r.component, r.criticality, r.last_sample, r.days, r.pct_text, r.due_date, r.due_text, r.average)
             for r in unit.rows]
    assert table == [
        ("Motor Diesel", "15 días", "2026-09-04", "88", "586 %", "2026-09-19", "Vencida hace 73 d", "18 d"),
        ("Transmisión", "30 días", "2026-08-09", "114", "380 %", "2026-09-08", "Vencida hace 84 d", "21 d"),
        ("Mando Final Delantero Derecho", "60 días", "2026-06-04", "180", "300 %", "2026-08-03", "Vencida hace 120 d", "111 d"),
        ("Mando Final Delantero Izquierdo", "60 días", "2026-06-24", "160", "266 %", "2026-08-23", "Vencida hace 100 d", "60 d"),
        ("Mando Final Trasero Izquierdo", "60 días", "2026-07-18", "136", "226 %", "2026-09-16", "Vencida hace 76 d", "79 d"),
        ("Mando Final Trasero Derecho", "60 días", "2026-08-09", "114", "190 %", "2026-10-08", "Vencida hace 54 d", "70 d"),
    ]
    assert {r.state for r in unit.rows} == {sf.SOLICITAR}


def test_the_ranking_rule_puts_the_longer_delay_first_even_with_a_lower_interval():
    """criticidad 15 / 88 días = 73 d de atraso, 586 %; criticidad 60 / 620 días = 560 d de atraso, 1.033 %."""
    data = platform_data([("A", [("Motor Diesel", "motor", 88)]), ("B", [("Mando Final", "mando", 620)])])
    ranked = cb.ranking(data["rows"])
    assert [(r.unit, r.days_over, r.interval_text) for r in ranked] == [("B", 560, "1.033 %"), ("A", 73, "586 %")]


def test_the_cards_use_the_screens_counts_and_denominators():
    model = _build(platform_data([WDZ003, ("X", [("Motor Diesel", "motor", 13), ("Transmisión", "trans", 5),
                                                   ("Mando Final", "mando", None)])]))
    values = [(c.label, c.value, c.total, c.state, c.caption) for c in model.cards]
    assert values == [
        ("Unidades con pendientes", 1, 2, sf.SOLICITAR, "de 2 unidades"),
        ("Componentes vencidos", 6, 8, sf.SOLICITAR, "de 8 componentes"),       # Sin muestra is not in the denominator
        ("Próximos a vencer", 1, 8, sf.PROXIMA, "de 8 componentes"),
        ("Al día", 1, 8, sf.AL_DIA, "de 8 componentes"),
    ]


def test_criteria_counts_percentages_and_averages_come_from_the_platform_groups():
    data = platform_data([("A", [("Motor Diesel", "motor", 88, 35.0), ("Mando Final", "mando", 10, 71.0)]),
                          ("B", [("Motor Diesel", "motor", 3, 35.0), ("Mando Final", "mando", 130, 71.0)])])
    levels = {c.title.split(" · ")[0]: c for c in cb._criteria(data)}
    motor = levels["Cada 15 días"]
    assert motor.count_text == "1 de 2 · 50 %" and motor.pct == 50.0
    assert motor.average_text == "Promedio histórico real: 35 d (exigido: 15 d)"
    assert levels["Cada 60 días"].title.endswith("Mando Final")


def test_the_percentage_of_a_level_rounds_to_the_nearest_integer():
    """17 of 21 = 80.95 -> 81; 10 of 21 = 47.6 -> 48; 35 of 54 = 64.8 -> 65."""
    data = {"groups": [{"days": 15, "total": 21, "overdue": 17, "components": ["Motor Diesel"], "avg": 35.0},
                       {"days": 30, "total": 21, "overdue": 10, "components": ["Transmisión"], "avg": 33.0},
                       {"days": 60, "total": 54, "overdue": 35, "components": ["Mando Final"], "avg": 71.0}]}
    assert [c.count_text for c in cb._criteria(data)] == ["17 de 21 · 81 %", "10 de 21 · 48 %", "35 de 54 · 65 %"]


# ---- Ranking details -------------------------------------------------------------------------------------------


def test_the_ranking_lists_only_overdue_components_at_most_ten_in_order_of_delay():
    specs = [(f"U{index:02d}", [("Motor Diesel", "motor", 15 + index * 3), ("Transmisión", "trans", 10)]) for index in range(14)]
    ranked = cb.ranking(platform_data(specs)["rows"])
    assert len(ranked) == 10
    assert [r.days_over for r in ranked] == sorted((r.days_over for r in ranked), reverse=True)
    assert ranked[0].unit == "U13" and ranked[0].position == 1 and ranked[-1].position == 10
    assert all(r.component == "Motor Diesel" for r in ranked)               # no "Al día" Transmisión in the list


def test_ranking_ties_break_by_interval_then_unit_then_component():
    # 60 d of delay four times: 120/60 (200 %), 75/15 (500 %), twice 75/15 in units B and A (same interval)
    data = platform_data([("B", [("Motor Diesel", "motor", 75)]), ("A", [("Motor Diesel", "motor", 75), ("Zeta", "mando", 120)]),
                          ("C", [("Mando Final", "mando", 120)])])
    ranked = cb.ranking(data["rows"])
    assert [(r.unit, r.component, r.interval_text) for r in ranked] == [
        ("A", "Motor Diesel", "500 %"), ("B", "Motor Diesel", "500 %"), ("A", "Zeta", "200 %"), ("C", "Mando Final", "200 %")]


def test_the_ranking_bar_is_proportional_to_the_largest_delay():
    model = _build(platform_data([("A", [("Motor Diesel", "motor", 75)]), ("B", [("Mando Final", "mando", 120)])]))
    assert [r.days_over for r in model.ranking] == [60, 60]
    # the renderer scales by the largest value; a lone zero-delay "vence hoy" component must not divide by zero
    zero = _build(platform_data([("A", [("Motor Diesel", "motor", 15)])]))
    assert [r.days_over for r in zero.ranking] == [0]
    assert _render(zero).page_count >= 2


def test_with_nothing_overdue_the_ranking_says_so():
    model = _build(platform_data([("A", [("Motor Diesel", "motor", 3), ("Transmisión", "trans", 28)])]))
    assert model.ranking == ()
    assert "Ningún componente vencido." in _render(model)[0].get_text()


# ---- Units panel and unit rows ----------------------------------------------------------------------------------


def test_the_units_panel_takes_the_first_five_units_of_the_platforms_order():
    data = platform_data(many_units(12))
    model = _build(data)
    assert [u.unit for u in model.top_units] == [u["unit_id"] for u in data["units"][:5]]
    assert [u.unit for u in model.units] == [u["unit_id"] for u in data["units"]]        # the table keeps the order
    assert all(u.count_text == f"{u.counts[0][1]} de {u.total}" for u in model.top_units)


@pytest.mark.parametrize("specs, text", [
    ([("A", [("Motor Diesel", "motor", 99)]), ("B", [("Motor Diesel", "motor", 5)])],
     "1 de 2 unidades tienen al menos un componente por solicitar."),
    ([("A", [("Motor Diesel", "motor", 99)]), ("B", [("Motor Diesel", "motor", 5), ("Transmisión", "trans", 10)])],
     "1 de 2 unidades tienen al menos un componente por solicitar."),
    ([("A", [("Motor Diesel", "motor", 99)]), ("B", [("Motor Diesel", "motor", 98)])],
     "Las 2 unidades tienen al menos un componente por solicitar."),
    ([("A", [("Motor Diesel", "motor", 99)])], "La unidad tiene al menos un componente por solicitar."),
])
def test_the_units_note(specs, text):
    assert _build(platform_data(specs)).units_note == text


def test_a_component_without_a_sample_is_listed_with_dashes_and_a_neutral_pill():
    model = _build(platform_data([("A", [("Motor Diesel", "motor", 99), ("Mando Final", "mando", None)])]))
    never = [row for row in model.units[0].rows if row.state == sf.SIN_MUESTRA][0]
    assert (never.last_sample, never.days, never.pct, never.due_date, never.due_text) == ("—", "—", None, "—", "—")
    text = _text(_render(model))
    assert "Sin muestra" in text and fp.STATES[sf.SIN_MUESTRA].label_key == "frequency.estado_sin_muestra"


def test_no_component_is_ranked_without_a_sample():
    assert cb.ranking(platform_data([("A", [("Mando Final", "mando", None)])])["rows"]) == ()


# ---- Document ---------------------------------------------------------------------------------------------------


def test_page_one_is_the_summary_and_the_table_starts_on_page_two():
    document = _render(_build(platform_data([WDZ003])))
    assert document.page_count == 2
    first, second = document[0].get_text(), document[1].get_text()
    for expected in ("PANEL DE FRECUENCIA", "Estado de muestreo", "VISTA PREVIA", "UNIDADES CON", "PENDIENTES", "COMPONENTES",
                     "VENCIDOS", "PRÓXIMOS A VENCER", "AL DÍA", "Prioridades: los 10 componentes más vencidos", "Criterios de criticidad",
                     "Unidades con más pendientes", "«Días» y «hace N d» se calculan al 2026-12-01."):
        assert expected in first
    assert "Estado de muestreo por unidad" not in first and "Estado de muestreo por unidad" in second


def test_the_subtitle_names_the_five_filters_and_the_reference_date():
    first = _render(_build(platform_data([WDZ003])))[0].get_text().replace("\n", " ")
    for part in ("Cliente: ENEX", "Flota: Dozer", "Sitio / Área: Todos", "Componente: Todos los componentes",
                 "Criticidad: Todas", "Estado de frecuencia: Todos los estados", "Datos al: 2026-12-01"):
        assert part in first


def test_active_filters_are_spelled_in_the_subtitle():
    data = platform_data([WDZ003])
    model = cb.build_frequency_pdf("enex", "Faena", "dozer", "Motor Diesel", "A", "solicitar", data=data, logos=NO_LOGOS)
    values = dict(model.subtitle)
    assert values["Sitio / Área:"] == "Faena" and values["Componente:"] == "Motor Diesel"
    assert values["Criticidad:"] == "Cada 15 días" and values["Estado de frecuencia:"] == "Solicitar muestra"


def test_footer_and_running_header():
    document = _render(_build(platform_data(many_units(12))))
    assert document.page_count >= 3
    for index, page in enumerate(document, start=1):
        text = page.get_text()
        assert f"Generado 2026-12-01 · Página {index} de {document.page_count}" in text
        assert "Panel de frecuencia · Dozer · Datos al 2026-12-01" in text.replace("\n", " ")
        assert "Vista en desarrollo: los criterios y cálculos pueden cambiar" in text
        if index > 1:
            assert "Estado de muestreo · Dozer" in text and "ENEX · Datos al 2026-12-01" in text


def test_no_text_is_smaller_than_12_px():
    document = _render(_build(platform_data(many_units(15))))
    sizes = {round(span["size"], 2) for page in document for block in page.get_text("dict")["blocks"]
             for line in block.get("lines", []) for span in line["spans"] if span["text"].strip()}
    assert min(sizes) >= 9.0 - 1e-6


def test_the_page_is_a4_landscape():
    rect = _render(_build(platform_data([WDZ003])))[0].rect
    assert (round(rect.width), round(rect.height)) == (842, 595)


def test_no_placeholder_text_ships():
    text = _text(_render(_build(platform_data([WDZ003]))))
    for placeholder in ("[Cliente]", "[ Logo", "Logo cliente", "Logo Coddi", "None", "nan"):
        assert placeholder not in text


def test_the_client_name_stands_in_for_a_missing_logo():
    model = cb.build_frequency_pdf("enex", None, "dozer", None, None, None, data=platform_data([WDZ003]),
                                   logos=PdfLogos(client_name="ENEX", client_logo=None, coddi_logo=None))
    assert _render(model).page_count == 2


def test_an_unreadable_logo_does_not_stop_the_pdf(tmp_path):
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    model = cb.build_frequency_pdf("enex", None, "dozer", None, None, None, data=platform_data([WDZ003]),
                                   logos=PdfLogos(client_name="ENEX", client_logo=broken, coddi_logo=broken))
    assert "ENEX" in _render(model)[0].get_text()


def test_without_units_the_pdf_says_so_instead_of_panels_and_table():
    data = {"rev": 1, "message": "frequency.sin_filas", "as_of": "2026-11-28", "mode": "days", "today": TODAY.isoformat(),
            "rows": [], "units": []}
    document = _render(cb.build_frequency_pdf("enex", None, "dozer", None, "all", "all", data=data, logos=NO_LOGOS))
    assert document.page_count == 1
    text = document[0].get_text()
    assert "No hay unidades para los filtros seleccionados." in text
    assert "Prioridades" not in text and "Estado de muestreo por unidad" not in text


# ---- Pagination ------------------------------------------------------------------------------------------------


def _table_pages(model):
    capacity = fp.LATER_FRAME_H - fp.px(fp.UNIT_HEAD_H) - fp.SLACK
    return fp.paginate(model.units, capacity - fp.px(fp.HEADING_ROW_H + 6), capacity)


def test_a_unit_block_stays_on_one_page():
    model = _build(platform_data(many_units(40)))
    pages = _table_pages(model)
    assert len(pages) > 3
    seen = {}
    for number, items in enumerate(pages):
        for item in items:
            if item.kind == "unit":
                assert item.unit.unit not in seen, "a unit started on two pages"
                seen[item.unit.unit] = number
        assert items[0].kind == "unit"                       # a page never opens on a detail row
        assert items[1].kind == "detail_head"
    assert len(seen) == 40
    # every unit carries all its detail rows on its own page
    for items in pages:
        owners = {}
        for item in items:
            if item.kind == "detail":
                owners[item.unit.unit] = owners.get(item.unit.unit, 0) + 1
        assert all(count == len(next(u for u in model.units if u.unit == name).rows) for name, count in owners.items())


def test_a_block_taller_than_a_page_splits_and_continues():
    big = ("BIG", [(f"Componente largo {n}", "mando", 70 + n) for n in range(40)])
    model = _build(platform_data([big, ("SMALL", [("Motor Diesel", "motor", 20)])]))
    pages = _table_pages(model)
    big_pages = [items for items in pages if any(i.unit.unit == "BIG" for i in items)]
    assert len(big_pages) >= 2
    assert [i.continued for items in big_pages for i in items if i.kind == "unit" and i.unit.unit == "BIG"] == \
        [False] + [True] * (len(big_pages) - 1)
    for items in big_pages:
        assert items[1].kind == "detail_head"                # the detail header repeats
    assert sum(1 for items in pages for i in items if i.kind == "detail" and i.unit.unit == "BIG") == 40
    document = _render(model)
    assert document.page_count == 1 + len(pages)
    assert "BIG (continuación)" in _text(document)


def test_the_unit_level_header_repeats_on_every_table_page():
    document = _render(_build(platform_data(many_units(40))))
    assert document.page_count >= 5
    for page in list(document)[1:]:
        text = page.get_text()
        assert "Componentes por solicitar" in text and "Muestra más reciente" in text


def test_a_long_component_name_grows_its_row():
    long_name = "Mando Final Delantero Izquierdo Auxiliar Con Nombre Muy Largo"
    short = fp.DetailRowPdf("Motor", "15 días", "2026-01-01", "1", 5.0, "5 %", "2026-01-16", "Vence en 14 d", "20 d", sf.AL_DIA)
    long = fp.DetailRowPdf(long_name, "15 días", "2026-01-01", "1", 5.0, "5 %", "2026-01-16", "Vence en 14 d", "20 d", sf.AL_DIA)
    assert len(fp.name_lines(long_name)) == 2
    assert fp.detail_row_height(long) > fp.detail_row_height(short) == fp.px(24)


def test_100_units_and_600_components_generate():
    data = platform_data(many_units(100))
    assert len(data["rows"]) == 600
    model = _build(data)
    document = _render(model, compress=True)
    assert document.page_count > 20
    text = _text(document)
    assert text.count("Solicitar muestra") > 100            # the table is complete
    assert f"Página {document.page_count} de {document.page_count}" in text
    assert all(f"U{index:03d}" in text for index in (0, 57, 99))


def test_interval_bars_never_leave_their_track():
    """The printed percentage may exceed 100 %; the bar's fill is clamped to its track."""
    drawn = []

    class Canvas:
        def saveState(self): pass
        def restoreState(self): pass
        def setFillColor(self, *a): pass
        def roundRect(self, x, y, w, h, r, **kw): drawn.append((x, w))

    fp._bar(Canvas(), 10.0, 0.0, 100.0, 6.0, 5.86, fp.STATES[sf.SOLICITAR].bar)
    assert drawn == [(10.0, 100.0), (10.0, 100.0)]            # track, then a fill no wider than the track
    drawn.clear()
    fp._bar(Canvas(), 10.0, 0.0, 100.0, 6.0, float("nan"), fp.STATES[sf.SOLICITAR].bar)
    assert drawn == [(10.0, 100.0)]


# ---- Button, filename and callbacks -----------------------------------------------------------------------------


@pytest.mark.parametrize("fleet, expected", [
    ("Dozer", "Panel-frecuencia_Dozer_2026-12-01.pdf"),
    ("Dump Truck", "Panel-frecuencia_Dump-Truck_2026-12-01.pdf"),
    ("Camión", "Panel-frecuencia_Camion_2026-12-01.pdf"),
    ("Todas las flotas", "Panel-frecuencia_Todas-las-flotas_2026-12-01.pdf"),
])
def test_file_name(fleet, expected):
    assert cb.pdf_filename(fleet, "2026-12-01") == expected


def test_the_button_exists_only_with_a_unit_listed_in_days():
    data = platform_data([WDZ003])
    assert cb.can_export(data)
    assert not cb.can_export(None) and not cb.can_export({})
    assert not cb.can_export({**data, "units": []})
    assert not cb.can_export({**data, "message": "frequency.seleccione_una_flota"})
    assert not cb.can_export({**data, "mode": "hours"})


def test_the_pdf_is_never_built_for_the_hours_mode():
    with pytest.raises(cb.NothingToExport):
        cb.build_frequency_pdf("enex", None, "dozer", None, "all", "all", mode="hours", data=platform_data([WDZ003]))


def test_the_tab_carries_the_button_in_the_filters_row():
    from dashboard.tabs.tab_frequency import create_frequency_tab

    def walk(node):
        yield node
        children = getattr(node, "children", None)
        for child in children if isinstance(children, (list, tuple)) else [children] if children is not None else []:
            if hasattr(child, "to_plotly_json"):
                yield from walk(child)

    layout = create_frequency_tab()
    nodes = list(walk(layout))
    button = [n for n in nodes if getattr(n, "id", None) == "freq-pdf-button"]
    assert len(button) == 1 and button[0].disabled is True
    assert "Descargar PDF" in str(button[0].children)
    assert any(getattr(n, "id", None) == "freq-pdf-download" for n in nodes)
    row = [n for n in nodes if any(getattr(c, "id", None) == "freq-pdf-button" for c in walk(n)) and
           any(getattr(c, "id", None) == "freq-status-filter" for c in walk(n))]
    assert row, "the button must sit in the same row as the filters"


def test_download_response_sends_the_pdf_and_reports_failures(monkeypatch):
    from dash.exceptions import PreventUpdate

    with pytest.raises(PreventUpdate):
        cb.download_response(0, "enex", None, "dozer", None, "all", "all")
    monkeypatch.setattr(cb, "generate_frequency_pdf", lambda *args: (b"%PDF-1.4 test", "Panel-frecuencia_Dozer_2026-12-01.pdf"))
    download, feedback = cb.download_response(1, "enex", None, "dozer", None, "all", "all")
    assert feedback is None and download["filename"] == "Panel-frecuencia_Dozer_2026-12-01.pdf"

    def boom(*args):
        raise RuntimeError("renderer failed")

    monkeypatch.setattr(cb, "generate_frequency_pdf", boom)
    download, feedback = cb.download_response(1, "enex", None, "dozer", None, "all", "all")
    assert download is None and "No se pudo generar el PDF" in str(feedback.children)


def test_a_failure_leaves_no_partial_file():
    """The renderer returns bytes only at the end: an exception while drawing produces nothing to download."""
    broken = _build(platform_data([WDZ003]))
    object.__setattr__(broken, "cards", (None,))
    with pytest.raises(Exception):
        fp.render_frequency_pdf(broken)


def test_button_state_follows_the_tabs_data_in_the_same_response():
    data = platform_data([WDZ003])
    assert cb.button_state(data) == (False, "")
    assert cb.button_state(None)[0] is True and cb.button_state({**data, "units": []})[0] is True
    disabled, title = cb.button_state({**data, "mode": "hours"})
    assert disabled is True and "modo Días" in title


def test_the_data_callback_drives_the_button_so_no_chained_callback_can_lag():
    from dash import Dash
    from dashboard.callbacks.frequency_callbacks import register_frequency_callbacks
    from dashboard.callbacks.frequency_pdf_callbacks import register_frequency_pdf_callbacks

    app = Dash(__name__, suppress_callback_exceptions=True)
    register_frequency_callbacks(app)
    register_frequency_pdf_callbacks(app)
    owners = [key for key in app.callback_map if "freq-pdf-button.disabled" in key]
    assert len(owners) == 1                      # only the data callback registers it (the download's `running` is separate)
    assert any(key.startswith("..freq-data.data...freq-pdf-button.disabled") for key in owners)

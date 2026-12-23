"""Operación y rendimiento > Caminos, Carga, combustible y frenos, ficha GPS and Supuestos y calidad: GPS Analytics'
period tables, the rules applied to them, their empty states and their callbacks."""

import json

import numpy as np
import pandas as pd
import pytest
from dash.exceptions import PreventUpdate

from src.data import operation_performance as op
from src.data import operation_performance_gps as gd

CLIENT = "testgps"
WEEKS = ["2026-W25", "2026-W26", "2026-W27", "2026-W28"]
LINE = dict(lats=[-26.50, -26.51], lons=[-70.30, -70.31])
AREA = [-26.50, -26.51, -26.51, -26.50], [-70.30, -70.30, -70.31, -70.30]


def _tables() -> dict:
    fractions = ("carga", "descarga", "espera", "otras_detenciones", "sin_gps", "resto")
    sheet = pd.DataFrame({"modelo": "789C", "unidad": ["9", "10"], "frac_movimiento": 0.7, **{f"frac_{f}": 0.05 for f in fractions},
                          "horas_con_datos": 100.0, "rutas_semana_con_lectura": [10, 10], "rutas_semana_consume_mas": [6, 0],
                          "diferencia_consumo_pct": [8.0, 0.0], "consumo_sobre_azar": [True, False],
                          "frac_movimiento_cargado": [0.4, 0.2], "frac_movimiento_vacio": [0.2, 0.4], "frac_movimiento_sin_estado": 0.1,
                          "enlaces_medidos": [20, 20], "enlaces_lentos": [5, 0]})
    cells = pd.DataFrame({"unidad": "todos", "estado": "cargado", "rumbo": 0, "lat": -26.5, "lon": -70.3,
                          "pend_p50": [8.0, 8.0, -4.0, 20.0, np.nan, 7.0], "v_p50": [10.0, 20.0, 30.0, 12.0, 15.0, 11.0],
                          "giro_p50": [2.0, 20.0, 40.0, 2.0, 2.0, 2.0], "tramos": [10, 4, 5, 9, 9, 2], "unidades": 2, "semanas": 4})
    cells = pd.concat([cells, cells.iloc[:1].assign(unidad="9", estado="vacio")], ignore_index=True)
    fuel = pd.DataFrame({"unidad": ["10", "9"], "modelo": "789C", "fuente_ciclos": "viajes por pesaje", "ciclos": 100.0,
                         "dias_operativos": 20, "dias_excluidos": 0, "cobertura_combustible": 0.9, "semanas_pesaje_dudoso": ["2026-W26", ""],
                         **{c: 10.0 for c in gd.FUEL_FIGURES}, **{f"{c}_rel": 1.0 for c in gd.FUEL_FIGURES}})
    days = pd.DataFrame({"unidad": ["9", "9", "10"], "dia": ["2026-06-15", "2026-06-16", "2026-06-15"], "senal": "slip_trn",
                         "valor": [1.6, 1.0, 1.0], "referencia": 1.0, "tramos": 50, "frac_tope": 0.0,
                         "alto": [True, False, False], "tope": [True, False, False]})
    return {
        "vista_camion": pd.DataFrame({"modelo": "789C", "unidad": ["9", "10", "11"], "dif_contraida": [-0.05, -0.08, 0.02],
                                      "estado": ["confirmado", "a confirmar", None]}),
        "sectores": pd.DataFrame({"rango": [2, 1], "prioridad": ["intermitente", "persistente"], "persistente": [False, True],
                                  "semanas_candidato": [2, 4], "horas_perdidas_semana": [0.1, 1.5], "horas_perdidas_total": [0.4, 6.0],
                                  "rutas": ["S1", "S1;S2"], "equipos_max": [3.0, 5.0], "razon_min": [0.75, 0.6], "lat": -26.5, "lon": -70.3,
                                  "poli_lats": [AREA[0]] * 2, "poli_lons": [AREA[1]] * 2, "serie_semanas": [WEEKS] * 2,
                                  "serie_horas": [[0.4, 0.0, 0.0, 0.0], [3.0, 1.0, 1.0, 1.0]], "confirmacion_terreno": ""}),
        "mapa_tramos": pd.DataFrame({"tramo_id": ["a", "b"], "tipo": ["camino", "lento"], "pasos": 10.0, "largo_m": 200.0,
                                     "lats": [LINE["lats"]] * 2, "lons": [LINE["lons"]] * 2, "razon_velocidad": [1.0, 0.7],
                                     "segundos_perdidos": [0.0, 90.0]}),
        "areas": pd.DataFrame({"area_id": ["A1"], "tipo": ["carga"], "lats": [AREA[0]], "lons": [AREA[1]], "zonas": 1, "horas_carga": 9.0,
                               "horas_descarga": 0.0, "horas_espera": 1.0, "lat": -26.5, "lon": -70.3}),
        "zonas": pd.DataFrame({"zona_id": ["z1", "z2", "z3"], "tipo_principal": ["espera", "carga", "espera"], "visitas": 9,
                               "unidades": [3, 5, 2], "horas": [1.0, 5.0, 9.0], "semanas": 4, "lat": -26.5, "lon": -70.3,
                               **{f"horas_{k}": 1.0 for k in gd.ZONE_TYPES}}),
        "ficha_camion": sheet,
        "lento_camion": pd.DataFrame({"unidad": ["9", "9"], "arista_uid": ["e1", "e2"], "v_rel_p50": [0.9, 0.8], "pasadas": 9, "semanas": 3,
                                      "tramo_id": ["a", "b"], "lats": [LINE["lats"]] * 2, "lons": [LINE["lons"]] * 2}),
        "tendencias": days,
        "viajes": pd.DataFrame({"unidad": ["9"] * 10 + ["10"] * 3, "toneladas": [170.0] * 9 + [200.0, 180.0, 215.0, 900.0],
                                "pesaje_valido": [True] * 12 + [False]}),
        "consumo_camion": fuel,
        gd.GRADE_TABLE: cells,
    }


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The period folder of a client with every table but the ones of Supuestos y calidad."""
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    path = tmp_path / op.ROOT_FOLDER / CLIENT / op.GPS_ANALYTICS / gd.PERIOD_FOLDER
    path.mkdir(parents=True)
    for name, frame in _tables().items():
        frame.to_parquet(path / f"{name}.parquet")
    (path / "vistas.json").write_text(json.dumps({"semanas": WEEKS, "carga_nominal_t": {"789C": 177.0}, "dia_operativo_km": 20}), encoding="utf-8")
    return path


def _walk(node):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
    elif node is not None:
        yield node
        if not isinstance(node, str):
            yield from _walk(getattr(node, "children", None))


def _ids(node) -> set:
    return {getattr(n, "id", None) for n in _walk(node) if isinstance(getattr(n, "id", None), str)}


def _text(node) -> str:
    return " ".join(n for n in _walk(node) if isinstance(n, str))


# --- rules ---------------------------------------------------------------------------------------

def test_the_period_and_the_units_below_their_peers(folder):
    from dashboard.components import operation_performance_gps as parts

    gps = gd.load_gps(CLIENT)
    assert gps.weeks == ["W25", "W26", "W27", "W28"]
    assert parts.period(gps) == "S25–S28"                                     # like the rest of the page in Spanish
    assert gd.persistence(gps) == {"confirmado": ["9"], "a confirmar": ["10"]}
    assert gd.persistence(gps, ["10"]) == {"confirmado": [], "a confirmar": ["10"]}


def test_sectors_keep_the_portfolio_order_and_their_weekly_hours(folder):
    sectors = gd.sectors(gd.load_gps(CLIENT))
    assert sectors["rango"].tolist() == [1, 2]
    assert gd.sector_weeks(sectors.iloc[0])["horas"].tolist() == [3.0, 1.0, 1.0, 1.0]
    assert gd.sector_weeks({"rango": 1}).empty                                 # published before the series existed


def test_the_portfolio_names_the_sector_that_loses_the_most_time(folder):
    sectors = gd.sectors(gd.load_gps(CLIENT))
    sectors["horas_perdidas_semana"] = [0.1, 0.3]                              # the persistent one (#1) loses the least
    summary = gd.portfolio_summary(sectors)
    assert int(summary["peor"]["rango"]) == 2 and summary["peores"] == [2, 1] and summary["persistentes"] == [1]
    assert summary["horas"] == pytest.approx(0.4) and summary["parte_peores"] == pytest.approx(1)
    assert gd.portfolio_weeks(sectors)["horas"].tolist() == pytest.approx([3.4, 1.0, 1.0, 1.0])
    assert gd.portfolio_summary(sectors.iloc[:0]) is None and gd.portfolio_weeks(sectors.iloc[:0]).empty


def test_stop_zones_need_three_trucks(folder):
    gps = gd.load_gps(CLIENT)
    assert gd.stop_zones(gps, "todas")["zona_id"].tolist() == ["z2", "z1"]
    assert gd.stop_zones(gps, "espera")["zona_id"].tolist() == ["z1"]
    assert gd.stop_zones(gps, None).empty


def test_cells_out_of_range_or_with_few_sections_are_hidden(folder):
    cells = gd.grade_cells(CLIENT)
    assert gd.visible_cells(cells, "pendiente")["pend_p50"].tolist() == [8.0, 8.0, -4.0]
    assert len(gd.visible_cells(cells, "velocidad")) == 4                      # the one without a grade shows too
    assert len(gd.visible_cells(cells, "pendiente", high=25)) == 4
    assert len(gd.visible_cells(cells, "pendiente", min_sections=1)) == 3      # never under the table's own minimum
    assert gd.grade_cells(CLIENT, "9").empty


def test_speeds_are_medians_weighted_by_sections(folder):
    assert gd.weighted_median(pd.Series([10.0, 20.0]), pd.Series([10, 4])) == 10
    assert gd.weighted_median(pd.Series([10.0, 20.0]), pd.Series([1, 4])) == 20
    assert gd.weighted_median(pd.Series([np.nan]), pd.Series([1])) is None
    speeds = gd.speed_by_class(gd.visible_cells(gd.grade_cells(CLIENT), "pendiente"), "pendiente").set_index("clase")
    assert (speeds.loc["up3", "celdas"], speeds.loc["up3", "secciones"], speeds.loc["up3", "velocidad"]) == (2, 14, 10)
    assert speeds.loc["down2", "velocidad"] == 30 and speeds.loc["up1", "celdas"] == 0


@pytest.mark.parametrize("tonnes, fails", [
    ([100.0] * 10, []),
    ([101.0] * 10, ["falla_media"]),
    ([90.0] * 9 + [115.0], []),                                                # exactly 10 % over 110 %
    ([90.0] * 8 + [115.0] * 2, ["falla_110"]),
    ([90.0] * 19 + [121.0], ["falla_120"]),
])
def test_the_10_10_20_rule(tonnes, fails):
    rule = gd.load_rule(pd.Series(tonnes), 100)
    assert [k for k in ("falla_media", "falla_110", "falla_120") if rule[k]] == fails
    assert rule["cumple"] == (not fails)
    assert sum(rule["bandas"].values()) == pytest.approx(1)


def test_load_uses_valid_weighings_and_the_target_given(folder):
    gps = gd.load_gps(CLIENT)
    trips = gd.weighed_trips(gps)
    assert len(trips) == 12 and gd.nominal_load(gps) == 177
    rules = gd.load_by_unit(trips, 177)
    assert list(rules) == ["9", "10"] and rules["9"]["cumple"] and not rules["10"]["cumple"]
    assert gd.load_rule(trips["toneladas"], None) is None and gd.load_rule(trips["toneladas"], 0) is None


def test_fuel_ranks_the_trucks_that_burn_the_most_first(folder):
    fuel = pd.DataFrame({"unidad": ["1", "2", "3", "4"], "litros": 1000.0, "l_km": [10.0, 12.5, 9.0, np.nan], "l_km_rel": [1.0, 1.25, 0.9, np.nan],
                         "l_ciclo": 5.0, "l_ciclo_rel": 1.1, "l_t": np.nan})
    ranking = gd.fuel_ranking(fuel, "l_km")
    assert ranking["unidad"].tolist() == ["2", "1", "3", "4"]
    assert ranking["clase"].tolist() == ["high3", "mid", "low2", None]
    assert ranking["litros_extra"].iloc[0] == pytest.approx(200)               # 1000 L, 800 at the median's rate
    assert gd.fuel_ranking(fuel, "l_ciclo")["litros_extra"].isna().all()
    assert gd.fuel_figures(fuel) == ["l_km", "l_ciclo"]                        # no L/t without weighing


@pytest.mark.parametrize("ratio, expected", [(1.046, "high2"), (1.044, "high1"), (1.076, "high3"), (1.0, "mid"), (0.953, "low2"), (0.97, "low1"), (None, None)])
def test_the_fuel_color_follows_the_percentage_shown(ratio, expected):
    assert gd.fuel_class(ratio) == expected


def test_trends_compare_each_day_with_the_fleet(folder):
    days = gd.trend_days(gd.load_gps(CLIENT), "slip_trn")
    assert days.loc[days["unidad"] == "9", "clase"].tolist() == ["r4", "r2"]
    first = gd.trend_summary(days).iloc[0]
    assert (first["unidad"], first["dias"], first["dias_alto"], first["dias_tope"]) == ("9", 2, 1, 1)
    assert gd.trend_summary(gd.trend_days(gd.load_gps(CLIENT), "freno_p95")).empty


def test_a_truck_is_flagged_isolated_above_or_normal():
    days = pd.DataFrame({"unidad": ["1"] * 4 + ["2"] * 4 + ["3"] * 4, "dia": ["2026-06-15", "2026-06-16", "2026-06-17", "2026-06-18"] * 3,
                         "senal": "slip_trn", "valor": [1.0, 1.0, 1.0, 1.3] + [1.3, 1.3, 1.0, 1.0] + [1.0, 1.0, 1.0, 1.6], "referencia": 1.0,
                         "tramos": 50, "alto": [False] * 11 + [True], "tope": False})
    days["desvio"] = days["valor"]
    days["clase"] = gd.classify(days["desvio"], gd.DEVIATION_CLASSES["slip_trn"])
    summary = gd.trend_summary(days)
    assert list(zip(summary["unidad"], summary["estado"])) == [("3", gd.ISOLATED), ("2", gd.ABOVE), ("1", gd.NORMAL)]
    days.loc[days["unidad"] == "2", "alto"] = [True, True, True, False]
    assert gd.trend_summary(days)[["unidad", "estado"]].iloc[0].tolist() == ["2", gd.FLAGGED]


@pytest.mark.parametrize("signal, expected", [("slip_trn", (8.0, 12.5, 15.0)), ("freno_p95", (5.0, 15.0, 25.0)), ("freno_asimetria", (0.0, 3.0, 10.0))])
def test_the_limits_drawn_are_the_ones_of_the_classes(signal, expected):
    limits = gd.trend_limits(pd.DataFrame({"referencia": [10.0]}), signal).iloc[0]
    assert (limits["bajo"], limits["alto_normal"], limits["limite"]) == pytest.approx(expected)


def test_unit_sheet_splits_loaded_and_empty(folder):
    gps = gd.load_gps(CLIENT)
    sheet = gd.unit_sheet(gps, "9")
    assert sheet["keys"] == gd.BUDGET_SPLIT and sheet["fleet_units"] == 2
    assert sheet["loaded"] == pytest.approx(2 / 3) and sheet["loaded_fleet"] == pytest.approx(0.5)
    gaps = gd.budget_gaps(sheet)
    assert gaps["dif"].sum() == pytest.approx(100 * (gaps["unidad"].sum() - gaps["flota"].sum())) and 0 <= sheet["slow_fleet"] <= 1
    assert sheet["fuel_flag"] and (sheet["slow_links"], sheet["links"]) == (5, 20)
    assert gd.unit_sheet(gps, "99") is None
    assert gd.unit_slow_parts(gps, "9")["v_rel_p50"].tolist() == [0.8, 0.9]
    gps.ficha_camion = gps.ficha_camion.drop(columns=[c for c in gps.ficha_camion if c.startswith("frac_movimiento_")])
    assert gd.unit_sheet(gps, "9")["keys"] == gd.BUDGET_WHOLE                  # an older export: movement in one piece


# --- views ---------------------------------------------------------------------------------------

def test_without_the_period_folder_every_view_says_so(tmp_path, monkeypatch):
    from dashboard.tabs import tab_operation_performance_gps as tab
    from src.i18n import t

    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    assert gd.load_gps(CLIENT) is None and gd.load_gps(None) is None
    for view in (tab.roads_view(CLIENT), tab.load_view(CLIENT)):
        assert t("opp.gps.none_title") in _text(view)
    assert _text(tab.unit_gps_card(CLIENT, "9")) and _text(tab.quality_item(CLIENT))
    assert tab.persistence_note(CLIENT, ["9"]) is None


@pytest.mark.parametrize("missing", [*gd.TABLES, gd.GRADE_TABLE, "vistas"])
def test_a_missing_table_never_breaks_a_view(folder, missing):
    from dashboard.callbacks import operation_performance_gps_callbacks as cb
    from dashboard.components import operation_performance_gps as parts
    from dashboard.tabs import tab_operation_performance_gps as tab

    for path in folder.glob(f"{missing}.*"):
        path.unlink()
    gps = gd.load_gps(CLIENT)
    for built in (tab.roads_view(CLIENT), tab.zones_body(gps), tab.grade_body(gps), tab.load_view(CLIENT),
                  tab.unit_gps_card(CLIENT, "9"), tab.quality_item(CLIENT)):
        assert _text(built)
    parts.road_map_figure(gps, "satelite", "todas", 1)
    cb.update_grade(None, "cargado", "pendiente", -15, 15, 3, "satelite", CLIENT)


def test_a_client_without_weighing_or_slip_reads_so(folder):
    from dashboard.tabs import tab_operation_performance_gps as tab
    from src.i18n import t

    assert {"opp-load-card", "opp-fuel-card", "opp-trend-card"} <= _ids(tab.load_view(CLIENT))
    for name in ("viajes", "tendencias"):
        _tables()[name].iloc[:0].to_parquet(folder / f"{name}.parquet")
    view = tab.load_view(CLIENT)
    assert _ids(view) & {"opp-load-card", "opp-fuel-card", "opp-trend-card"} == {"opp-fuel-card"}
    assert t("opp.load.absent") in _text(view) and t("opp.trend.absent") in _text(view)
    (folder / "viajes.parquet").unlink()                                       # not published is not "does not record it"
    assert t("opp.load.absent") not in _text(tab.load_view(CLIENT))


# --- callbacks -----------------------------------------------------------------------------------

def test_a_tab_is_filled_once_when_it_is_opened(folder):
    from dashboard.callbacks import operation_performance_gps_callbacks as cb

    assert "opp-road-mode" in _ids(cb.open_roads("caminos", None, CLIENT))
    assert "opp-load-target" in _ids(cb.open_load("carga", None, CLIENT, None, "all"))
    with pytest.raises(PreventUpdate):
        cb.open_roads("flota", None, CLIENT)
    with pytest.raises(PreventUpdate):
        cb.open_roads("caminos", ["already there"], CLIENT)


def test_road_callbacks(folder):
    from dashboard.callbacks import operation_performance_gps_callbacks as cb

    assert "opp-road-map" in _ids(cb.switch_roads("zonas", CLIENT))
    assert "opp-grade-map" in _ids(cb.switch_roads("pendiente", CLIENT))
    plain = cb.update_road_map("ninguna", "satelite", None, CLIENT)
    assert len(cb.update_road_map("todas", "satelite", 1, CLIENT).data) > len(plain.data)
    table, detail = cb.show_sector(1, CLIENT)
    assert "#1" in _text(table) and "S1" in _text(detail)
    figure, caption, tables = cb.update_grade(gd.ALL_UNITS, "cargado", "pendiente", None, None, None, None, CLIENT)
    assert figure.data and "3" in caption and _text(tables)


def test_the_load_is_worked_out_again_with_another_target(folder):
    from dashboard.callbacks import operation_performance_gps_callbacks as cb
    from src.i18n import t

    _tiles, _hist, table, caption = cb.update_load(177, gd.ALL_UNITS, CLIENT)
    assert "177" in caption and t("opp.load.ok") in _text(table)
    assert _text(table).index("50,0") < _text(table).index("10,0")              # the most trips over 110 % first
    _tiles, _hist, table, caption = cb.update_load(150, "9", CLIENT)
    assert "150" in caption and t("opp.load.ok") not in _text(table)
    for bad in (None, "", 0, "x"):
        assert cb.update_load(bad, gd.ALL_UNITS, CLIENT)[3] == ""


def test_the_fuel_card_follows_the_figure_chosen(folder):
    from dashboard.callbacks import operation_performance_gps_callbacks as cb

    fuel = _tables()["consumo_camion"].assign(litros=1000.0, l_km_rel=[1.2, 0.8], l_h_rel=[0.9, 1.1])
    fuel.to_parquet(folder / "consumo_camion.parquet")
    leaders, figure, table = cb.update_fuel("l_km", None, CLIENT)
    assert list(figure.layout.yaxis.categoryarray)[-1] == "10" and "+20 %" in _text(leaders)      # the worst on top
    assert _text(table).index("10") < _text(table).index("+20 %")
    leaders, figure, _table = cb.update_fuel("l_h", None, CLIENT)
    assert list(figure.layout.yaxis.categoryarray)[-1] == "9" and "+10 %" in _text(leaders)
    assert cb.update_fuel("unknown", ["789C"], CLIENT)[1].data
    fuel.assign(l_km=[12.0, np.nan], l_km_rel=[1.0, np.nan]).to_parquet(folder / "consumo_camion.parquet")
    assert "—" in _text(cb.update_fuel("l_km", None, CLIENT)[2])               # a truck without the figure keeps its row
    with pytest.raises(PreventUpdate):
        cb.update_fuel("l_km", ["other model"], CLIENT)


def test_trend_and_unit_callbacks(folder):
    from dashboard.callbacks import operation_performance_gps_callbacks as cb

    cards, figure, _legend, table, reading, series, caption, rule = cb.update_trends("slip_trn", None, CLIENT)
    assert figure.data and series.data and caption and rule and "9" in _text(table) and "9" in _text(reading)
    assert len([n for n in _walk(cards) if isinstance(getattr(n, "id", None), dict)]) == 1         # only the signals with days
    assert list(figure.layout.yaxis.ticktext)[-1] == "<b>9</b>"                # the worst truck, on top and selected
    assert series.layout.showlegend is False and "▲" in _text(reading)        # its legend never covers the line
    low, high = series.layout.yaxis.range
    assert low < 0 and high > 1.6                                              # the marks at 0 and at the ceiling fit
    assert cb.update_trends("freno_p95", None, CLIENT)[3] == ""                # a signal without days
    assert _text(cb.update_unit_gps("9", CLIENT)) and _text(cb.update_unit_gps("99", CLIENT))


def test_the_fleet_table_gets_the_state_over_the_period(folder, tmp_path, monkeypatch):
    from dashboard.tabs import tab_operation_performance as tab

    stress = pd.DataFrame({"unidad": ["9", "11"], "iv_p50": [0.9, 1.0]})
    marked = tab.with_period_state(stress, CLIENT)
    assert marked["estado_periodo"].iloc[0] == "confirmado" and pd.isna(marked["estado_periodo"].iloc[1])
    assert tab.fleet_table_extra(marked)[0] == "estado_periodo"
    assert "estado_periodo" not in tab.with_period_state(stress, "other")
    assert "estado_periodo" not in tab.fleet_table_extra(stress)


def test_the_texts_have_no_raw_keys_in_either_language(folder):
    from dashboard.callbacks import operation_performance_gps_callbacks as cb
    from dashboard.tabs import tab_operation_performance_gps as tab

    gps = gd.load_gps(CLIENT)
    text = _text([tab.roads_view(CLIENT), tab.zones_body(gps), tab.grade_body(gps), tab.load_view(CLIENT), tab.unit_gps_card(CLIENT, "9"),
                  tab.quality_item(CLIENT), cb.show_sector(1, CLIENT), cb.update_load(177, None, CLIENT)[2]])
    assert "opp." not in text

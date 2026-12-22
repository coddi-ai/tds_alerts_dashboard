"""Operación y rendimiento > Recorridos: the window from an hour and a horizon, the query over silver signals
(filtered by truck and time), payload trips, the figures and the query callback."""

import numpy as np
import pandas as pd
import pytest

from src.data import operation_performance as op
from src.data import operation_performance_routes as routes

CLIENT = "testrec"
WEEK = op.Week(year=2026, number=25)


@pytest.fixture
def routes_root(tmp_path, monkeypatch):
    """One truck of CDA, 09:00–11:00 every 5 s, loaded between 10:00 and 10:30 (payload 190 t), one stop."""
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    base = tmp_path / op.ROOT_FOLDER / CLIENT
    silver = base / op.SILVER / WEEK.folder
    silver.mkdir(parents=True)
    t = pd.date_range("2026-06-17 09:00", "2026-06-17 11:00", freq="5s")
    loaded = (t >= pd.Timestamp("2026-06-17 10:00")) & (t <= pd.Timestamp("2026-06-17 10:30"))
    pd.DataFrame({"unidad": "11", "t": t.astype("datetime64[us]"), "lat": -26.50 - np.arange(len(t)) * 5e-5, "lon": -70.3,
                  "vel_kmh": 4.0, "gps_fresco": True, "salto_gps": False,
                  "payload_t": np.where(loaded, 190.0, 0.0)}).to_parquet(silver / "senales.parquet")
    pd.DataFrame({"unidad": ["11"], "t0": [pd.Timestamp("2026-06-17 10:00")], "t1": [pd.Timestamp("2026-06-17 10:30")],
                  "estado": ["cargado"]}).to_parquet(silver / "pasadas.parquet")
    stops = base / "gps_analytics" / "detenciones"
    stops.mkdir(parents=True)
    pd.DataFrame({"unidad": ["11"], "inicio": [pd.Timestamp("2026-06-17 10:40")], "fin": [pd.Timestamp("2026-06-17 10:45")],
                  "segundos": [300.0], "lat": [-26.55], "lon": [-70.3], "tipo": ["descarga"], "espera_s": [60.0]}).to_parquet(
        stops / f"{WEEK.folder}.parquet")
    routes._routes.cache_clear()
    return tmp_path


def test_positive_horizon_looks_forward_and_negative_backward():
    assert routes.ventana("2026-06-17T10:00", 90) == (pd.Timestamp("2026-06-17 10:00"), pd.Timestamp("2026-06-17 11:30"))
    assert routes.ventana("2026-06-17T10:00", -30) == (pd.Timestamp("2026-06-17 09:30"), pd.Timestamp("2026-06-17 10:00"))
    with pytest.raises(routes.ConsultaInvalida):
        routes.ventana("2026-06-17T10:00", 0)
    with pytest.raises(routes.ConsultaInvalida):
        routes.ventana("ayer", 60)


def test_query_reads_the_window_with_state_stops_and_payload(routes_root):
    rec = routes.routes_for(CLIENT)
    assert rec.rango()["unidades"] == ["11"]
    ahead = rec.consultar(["11"], "2026-06-17T10:00", 60)
    truck = ahead["equipos"][0]
    assert (truck["resumen"]["primera"], truck["resumen"]["ultima"]) == ("2026-06-17T10:00:00", "2026-06-17T11:00:00")
    assert truck["resumen"]["cargado_min"] == pytest.approx(30, abs=0.5)
    assert truck["detenciones"][0]["tipo"] == "descarga"
    assert ahead["payload"] and truck["resumen"]["viajes"] == 1          # loaded when the window opens, dumped inside it
    before = rec.consultar(["11"], "2026-06-17T10:00", -30)["equipos"][0]
    assert before["resumen"]["ultima"] == "2026-06-17T10:00:00" and before["resumen"]["cargado_min"] == 0
    with pytest.raises(routes.ConsultaInvalida):
        rec.consultar(["99"], "2026-06-17T10:00", 60)
    with pytest.raises(routes.ConsultaInvalida):
        rec.consultar([str(i) for i in range(9)], "2026-06-17T10:00", 60)


def test_a_trip_is_counted_where_it_is_dumped(routes_root):
    result = routes.routes_for(CLIENT).consultar(["11"], "2026-06-17T09:50", 60)
    trip = result["equipos"][0]["viajes"][0]
    assert trip["toneladas"] == 190 and trip["carga"]["hora"] == "2026-06-17T10:00:00"
    assert trip["descarga"]["hora"] == "2026-06-17T10:30:00"


def test_time_is_split_by_what_the_truck_did(routes_root):
    result = routes.routes_for(CLIENT).consultar(["11"], "2026-06-17T10:00", 60)
    use = routes.uso_del_tiempo(result).iloc[0]
    assert (use["cargado"], use["descarga"]) == (pytest.approx(30, abs=0.2), pytest.approx(5, abs=0.2))
    assert use["total"] == pytest.approx(60, abs=0.2) and use["improductivo"] == 0 and use["suficiente"]
    assert routes.uso_del_tiempo(routes.routes_for(CLIENT).consultar(["11"], "2026-06-17T20:00", 60)).empty


def test_stopped_without_loading_or_dumping_is_ranked_first_and_gaps_do_not_count():
    def truck(unit, speeds, cut=()):
        return dict(unidad=unit, t=[600.0 * i for i in range(len(speeds))], v=speeds, estado=[0] * len(speeds), corte=list(cut), detenciones=[])
    result = dict(horizonte_min=60, equipos=[truck("1", [10, 10, 10, 0, 0, 10, 10]), truck("2", [0, 0, 0, 10, 10, 10, 10], cut=[4]), truck("3", [0, 0])])
    use = routes.uso_del_tiempo(result)
    assert use["unidad"].tolist() == ["2", "1", "3"]                     # truck 3: too little signal to be compared
    assert use["total"].tolist() == [50, 60, 10] and use["improductivo"].tolist() == [30, 20, 10]


def test_it_opens_on_a_day_with_trucks_moving(routes_root):
    rec = routes.routes_for(CLIENT)
    assert rec.sugerencia("2026-06-15", "2026-06-20", "09:00", 60, "11") == (pd.Timestamp("2026-06-17").date(), ["11"])
    assert rec.sugerencia("2026-06-15", "2026-06-20", "20:00", 60) == (None, [])
    path = rec.index()[0]["ruta"]
    pd.read_parquet(path).assign(gps_fresco=False).to_parquet(path)         # signals, but no valid position
    assert rec.sugerencia("2026-06-15", "2026-06-20", "09:00", 60, "11") == (None, [])


def test_figures_and_callback(routes_root):
    from dashboard.callbacks import operation_performance_gps_callbacks as cb
    from dashboard.components import operation_performance_routes as view

    result = routes.routes_for(CLIENT).consultar(["11"], "2026-06-17T10:00", 60)
    figure = view.route_map(result)
    assert figure.data[-1].name == view.POSITIONS                       # the clientside clock fills the last trace
    assert len(view.timeline(result).layout.shapes) == 1                # the clock's cursor
    store = view.client_store(result)
    assert store["equipos"][0]["unidad"] == "11" and store["labels"]["1"]
    assert view.payload_block(result, 180.0) is not None
    assert len(view.highlights(result).children) == 3 and len(view.highlights(None).children or []) == 0
    # (never stopped without loading or dumping: no card for it)
    assert view.clock_marks(result) == {0: "10:00", 900: "10:15", 1800: "10:30", 2700: "10:45", 3600: "11:00"}
    assert len(view.route_map(None).data) == 0                           # before a query: an empty map with its hint
    out = cb.show_routes(1, "2026-06-17", "10:00", 60, ["11"], CLIENT)
    assert out[5] == 3600 and out[6] == 0                                # the clock spans the window, from the hour

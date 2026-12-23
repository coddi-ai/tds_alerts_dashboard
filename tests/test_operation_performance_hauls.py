"""Rutas: the legs between a load and a dump, their routes, the time against the other trucks and the tab."""

import pandas as pd
import pytest

from src.data import operation_performance as op
from src.data import operation_performance_gps as gd
from src.data import operation_performance_hauls as hauls

CLIENT, WEEK = "testhaul", op.Week(2026, 28)
START = pd.Timestamp("2026-07-06 00:00")
UNITS = ("1", "2", "3", "4")


def _square(lat, lon, side=0.002):
    return [lat, lat, lat + side, lat + side, lat], [lon, lon + side, lon + side, lon, lon]


def _areas() -> pd.DataFrame:
    places = [("A0", "carga", 10.0, 0.0, -26.50, -70.30), ("A1", "carga", 90.0, 0.0, -26.52, -70.30), ("A2", "descarga", 0.0, 50.0, -26.54, -70.30)]
    rows = [dict(area_id=a, tipo=k, horas_carga=c, horas_descarga=d, lat=la + 0.001, lon=lo + 0.001, lats=_square(la, lo)[0], lons=_square(la, lo)[1])
            for a, k, c, d, la, lo in places]
    return pd.DataFrame(rows)


def _week() -> tuple:
    """Six loaded trips per truck from A1 to A2 (20 min; truck 4, 24), each with two loads in a row, and a last one to
    a place outside the areas."""
    stops, sections = [], []
    for unit in UNITS:
        now, minutes = START, 24 if unit == "4" else 20
        for trip in range(7):
            for _ in range(2):
                stops.append((unit, "carga", now, now + pd.Timedelta(minutes=2), -26.519, -70.299)); now += pd.Timedelta(minutes=3)
            now -= pd.Timedelta(minutes=1)                                       # the end of the second load
            for k in range(20):
                sections.append((unit, now + pd.Timedelta(minutes=minutes * k / 20), 100.0, -26.519 - k * 0.001, -70.299))
            now += pd.Timedelta(minutes=minutes)
            stops.append((unit, "descarga", now, now + pd.Timedelta(minutes=1), -26.539 if trip < 6 else -26.60, -70.299))
            now += pd.Timedelta(minutes=5)                                       # 4 min back without sections: 0 km
    return (pd.DataFrame(stops, columns=["unidad", "tipo", "inicio", "fin", "lat", "lon"]),
            pd.DataFrame(sections, columns=["unidad", "t0", "dist_m", "lat", "lon"]))


@pytest.fixture
def week_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    base = tmp_path / op.ROOT_FOLDER / CLIENT
    stops, sections = _week()
    for folder in (base / op.GPS_ANALYTICS / "detenciones", base / op.GPS_ANALYTICS / gd.PERIOD_FOLDER, base / op.SILVER / WEEK.folder):
        folder.mkdir(parents=True)
    stops.to_parquet(base / op.GPS_ANALYTICS / "detenciones" / f"{WEEK.folder}.parquet")
    sections.to_parquet(base / op.SILVER / WEEK.folder / "tramos.parquet")
    _areas().to_parquet(base / op.GPS_ANALYTICS / gd.PERIOD_FOLDER / "areas.parquet")
    return base


def _walk(node):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
    elif node is not None:
        yield node
        if not isinstance(node, str):
            yield from _walk(getattr(node, "children", None))


def _text(node) -> str:
    return " ".join(n for n in _walk(node) if isinstance(n, str))


def test_areas_are_named_by_their_hours():
    assert hauls.area_names(_areas()) == {"A1": "C1", "A0": "C2", "A2": "D1"}
    assert hauls.area_names(None) == {}


def test_a_leg_goes_from_the_last_load_to_the_first_dump():
    legs = hauls.build_legs(*_week(), _areas())
    assert set(legs["sentido"]) == {hauls.LOADED}                                # the way back has no distance: left out
    assert legs["ruta"].value_counts().to_dict() == {"C1|D1": 24, "C1|otro": 4}
    first = legs[legs["unidad"] == "1"].iloc[0]
    assert first["minutos"] == pytest.approx(20) and first["km"] == pytest.approx(2.0)
    lost = hauls.build_legs(_week()[0], _week()[1].assign(dist_m=1.0), _areas())
    assert lost.empty                                                            # under MIN_KM
    assert set(hauls.build_legs(*_week(), None)["ruta"]) == {"otro|otro"}         # without areas there are still trips


def test_a_truck_is_compared_with_the_others_on_the_same_route():
    legs = hauls.build_legs(*_week(), _areas())
    routes, trucks = hauls.summary(legs), hauls.by_truck(legs)
    assert routes["ruta"].tolist() == ["C1|D1", "C1|otro"] and routes["camiones"].tolist() == [4, 4]
    assert routes["parte"].sum() == pytest.approx(1) and routes["kmh"].iloc[0] == pytest.approx(6, abs=0.1)
    slow = trucks[(trucks["ruta"] == "C1|D1")].iloc[0]
    assert slow["unidad"] == "4" and slow["dif"] == pytest.approx(0.2) and slow["otros"] == pytest.approx(20)
    assert trucks[trucks["ruta"] == "C1|otro"]["dif"].isna().all()                # one trip each
    overview = hauls.truck_overview(trucks)
    assert overview["unidad"].tolist() == list(UNITS) and overview["dif"].isna().all()       # 6 compared of the 10 asked
    more = trucks.assign(viajes=trucks["viajes"] * 2)
    assert hauls.truck_overview(more).set_index("unidad").at["4", "dif"] == pytest.approx(0.2)


def test_the_path_is_cut_where_the_signal_jumps(week_root):
    legs = hauls.week_legs(CLIENT, WEEK.folder)
    assert len(legs) == 28 and set(hauls.week_legs(CLIENT, WEEK.folder, ["2"])["unidad"]) == {"2"}
    path = hauls.paths(CLIENT, WEEK.folder, legs.head(1))[0]
    assert len(path["lat"]) == 20 and None not in path["lat"]
    tramos = week_root / op.SILVER / WEEK.folder / "tramos.parquet"
    frame = pd.read_parquet(tramos)
    frame.loc[(frame["unidad"] == "1") & (frame.index % 20 >= 10), "lat"] -= 0.01
    frame.to_parquet(tramos)
    legs = hauls.week_legs(CLIENT, WEEK.folder)                                   # the file changed: read again
    assert hauls.paths(CLIENT, WEEK.folder, legs[legs["unidad"] == "1"].head(1))[0]["lat"].count(None) == 1
    assert None not in hauls.usual_paths(CLIENT, WEEK.folder, legs)["C1|D1"]["lat"]          # another trip is drawn
    assert hauls.week_legs(CLIENT, "Week01Year2020").empty


def test_the_tab_and_its_callbacks(week_root, monkeypatch):
    from types import SimpleNamespace

    from dash.exceptions import PreventUpdate

    from dashboard.callbacks import operation_performance_gps_callbacks as cb
    from dashboard.tabs import tab_operation_performance as page
    from dashboard.tabs import tab_operation_performance_gps as tab
    from src.i18n import t

    assert "rutas" in page.VIEWS
    ids = {n.id for n in _walk(tab.hauls_tab(CLIENT, WEEK.folder, None)) if isinstance(getattr(n, "id", None), str)}
    assert {"opp-haul-map", "opp-haul-routes", "opp-haul-trucks", "opp-haul-times", "opp-haul-unit", "opp-haul-route"} <= ids
    assert t("opp.haul.none_title") in _text(tab.hauls_tab(CLIENT, "Week01Year2020", None))

    args = ("satelite", CLIENT, WEEK.folder, "all")
    top, figure, listed, trucks, times, timed, caption, options = cb.update_hauls(hauls.LOADED, "todos", "todas", *args)
    assert "C1 → D1" in _text(top) and timed == "C1 → D1" and "28" in caption and len(options) == 3
    assert [tr.name for tr in figure.data if tr.name] == ["C1 → D1"]              # the route of 4 trips is only in the table
    assert t("opp.haul.elsewhere") in _text(listed) and "+20 %" in _text(times) and "4" in _text(trucks)
    _top, figure, *_rest, caption, _options = cb.update_hauls(hauls.LOADED, "4", "C1|otro", *args)
    assert "C1 → " + t("opp.haul.elsewhere") in [tr.name for tr in figure.data] and caption.startswith("1 ")
    empty = cb.update_hauls(hauls.EMPTY, "todos", "todas", *args)
    assert empty[0] is None and t("opp.haul.empty") in _text(empty[2])

    def trigger(value, clicks=1, **key):
        monkeypatch.setattr(cb, "ctx", SimpleNamespace(triggered_id=key or value, triggered=[{"value": clicks}]))

    trigger(None, type=cb.hauls_view.ROUTE_BUTTON, route="C1|D1")
    assert cb.choose_haul([1], [], hauls.LOADED, "todas", "todos")[0] == "C1|D1"
    assert cb.choose_haul([1], [], hauls.LOADED, "C1|D1", "todos")[0] == "todas"               # again: all of them
    trigger(None, type=cb.hauls_view.UNIT_BUTTON, unit="4")
    assert cb.choose_haul([], [1], hauls.LOADED, "todas", "todos")[1] == "4"
    trigger(None, clicks=0, type=cb.hauls_view.UNIT_BUTTON, unit="4")
    with pytest.raises(PreventUpdate):
        cb.choose_haul([], [0], hauls.LOADED, "todas", "todos")
    trigger("opp-haul-way")
    assert cb.choose_haul([], [], hauls.EMPTY, "C1|D1", "4")[0] == "todas"

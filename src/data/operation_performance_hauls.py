"""Operación y rendimiento > Rutas: which routes the trucks drive in the week, from where to where and how long they take.

Nothing new is published for it. GPS Analytics' stops (`gps_analytics/detenciones`) say when and where each truck
loaded and dumped, its areas (`periodo/areas`) give each place a name, and the 100 m sections of the silver signals
(`tramos`) the path and the distance:

    leg      from the end of a load to the start of the next dump (loaded), or from a dump to the next load (empty)
    route    the legs with the same area of origin and destination, whatever road they take

Legs under MIN_KM, over MAX_MINUTES (the signal was lost in between: Capstone sends no data after 09:30) or within one
area are left out. The areas are the ones of GPS Analytics' comparable weeks: a stop outside them is ELSEWHERE.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from src.data import operation_performance as op
from src.data import operation_performance_gps as gd

LOADED, EMPTY = "cargado", "vacio"
ELSEWHERE = "otro"
MIN_KM, MAX_MINUTES = 0.3, 120
MIN_TRIPS, MIN_PEERS = 5, 3         # trips of a truck on a route, and other trucks with as many, to compare its time
MIN_COMPARED = 10                   # trips compared that way from which a truck gets a figure of its own
JUMP_M = 250                        # two consecutive sections further apart than this are not joined
LEG_COLUMNS = ["unidad", "sentido", "sale", "llega", "origen", "destino", "ruta", "km", "minutos"]


def area_names(areas: Optional[pd.DataFrame]) -> Dict[str, str]:
    """{area_id: "C1"}: loading areas C1, C2… and dumping areas D1, D2…, the ones with the most hours first."""
    if not gd.present(areas):
        return {}
    out: Dict[str, str] = {}
    for letter, hours, frame in (("C", "horas_carga", areas[areas["tipo"] != "descarga"]), ("D", "horas_descarga", areas[areas["tipo"] == "descarga"])):
        ordered = frame.sort_values([hours, "area_id"], ascending=[False, True])
        out.update({a: f"{letter}{i}" for i, a in enumerate(ordered["area_id"], start=1)})
    return out


def _inside(lat: np.ndarray, lon: np.ndarray, lats: Sequence[float], lons: Sequence[float]) -> np.ndarray:
    """Which points fall inside a polygon (ray casting)."""
    ys, xs = np.asarray(lats, float), np.asarray(lons, float)
    inside = np.zeros(len(lat), bool)
    for i in range(len(xs)):
        j = i - 1
        if ys[i] == ys[j]:
            continue
        crosses = (ys[i] > lat) != (ys[j] > lat)
        inside ^= crosses & (lon < (xs[j] - xs[i]) * (lat - ys[i]) / (ys[j] - ys[i]) + xs[i])
    return inside


def _place(stops: pd.DataFrame, areas: Optional[pd.DataFrame]) -> np.ndarray:
    out = np.full(len(stops), ELSEWHERE, dtype=object)
    names = area_names(areas)
    lat, lon = stops["lat"].to_numpy(float), stops["lon"].to_numpy(float)
    for area in areas.itertuples() if names else ():
        out[(out == ELSEWHERE) & _inside(lat, lon, area.lats, area.lons)] = names[area.area_id]
    return out


def build_legs(stops: pd.DataFrame, sections: pd.DataFrame, areas: Optional[pd.DataFrame]) -> pd.DataFrame:
    """One row per leg. Several loads (or dumps) in a row are one: it leaves after the last and arrives at the first."""
    stops = stops[stops["tipo"].isin(["carga", "descarga"]) & stops["lat"].notna()].sort_values(["unidad", "inicio"])
    if stops.empty or sections.empty:
        return pd.DataFrame(columns=LEG_COLUMNS)
    stops = stops.assign(lugar=_place(stops, areas), unidad=stops["unidad"].astype(str))
    new = stops["tipo"].ne(stops["tipo"].shift()) | stops["unidad"].ne(stops["unidad"].shift())
    runs = stops.groupby(new.cumsum()).agg(unidad=("unidad", "first"), tipo=("tipo", "first"), llega=("inicio", "first"), sale=("fin", "last"),
                                           entra=("lugar", "first"), deja=("lugar", "last")).reset_index(drop=True)
    after = runs.shift(-1)
    legs = pd.DataFrame({"unidad": runs["unidad"], "sentido": np.where(runs["tipo"] == "carga", LOADED, EMPTY), "sale": runs["sale"],
                         "llega": after["llega"], "origen": runs["deja"], "destino": after["entra"]})[runs["unidad"] == after["unidad"]]
    legs["minutos"] = (legs["llega"] - legs["sale"]).dt.total_seconds() / 60
    legs["km"] = 0.0
    by_unit = {str(u): g.sort_values("t0") for u, g in sections.groupby("unidad")}
    for unit, rows in legs.groupby("unidad"):
        mine = by_unit.get(unit)
        if mine is None:
            continue
        start, total = mine["t0"].to_numpy("datetime64[ns]"), np.r_[0, mine["dist_m"].fillna(0).cumsum()]
        first, last = (np.searchsorted(start, rows[c].to_numpy("datetime64[ns]")) for c in ("sale", "llega"))
        legs.loc[rows.index, "km"] = (total[np.maximum(last, first)] - total[first]) / 1000
    legs = legs[(legs["km"] >= MIN_KM) & legs["minutos"].between(0, MAX_MINUTES, inclusive="right")
                & ((legs["origen"] != legs["destino"]) | (legs["origen"] == ELSEWHERE))]
    return legs.assign(ruta=legs["origen"] + "|" + legs["destino"])[LEG_COLUMNS].reset_index(drop=True)


SECTION_COLUMNS = ["unidad", "t0", "dist_m", "lat", "lon"]


def _files(client: str, folder: str, root=None) -> list:
    base = op.client_root(client, root)
    return [base / op.GPS_ANALYTICS / "detenciones" / f"{folder}.parquet", base / op.SILVER / folder / "tramos.parquet",
            base / op.GPS_ANALYTICS / gd.PERIOD_FOLDER / "areas.parquet"]


@lru_cache(maxsize=6)
def _week(paths: tuple, _stamps: tuple) -> tuple:
    stops, sections, areas = paths
    sections = pd.read_parquet(sections, columns=SECTION_COLUMNS).dropna(subset=["lat", "lon", "t0"])
    areas = pd.read_parquet(areas) if areas else None
    return build_legs(pd.read_parquet(stops), sections, areas), sections.sort_values(["unidad", "t0"]).reset_index(drop=True)


def _load(client: str, folder: str, root=None) -> tuple:
    stops, sections, areas = _files(client, folder, root)
    if not stops.is_file() or not sections.is_file():
        return pd.DataFrame(columns=LEG_COLUMNS), pd.DataFrame(columns=SECTION_COLUMNS)
    files = [stops, sections] + ([areas] if areas.is_file() else [])
    paths = (str(stops), str(sections), str(areas) if areas.is_file() else None)
    return _week(paths, tuple((f.stat().st_mtime_ns, f.stat().st_size) for f in files))


def week_legs(client: str, folder: str, units: Optional[Sequence[str]] = None, root=None) -> pd.DataFrame:
    """The legs of the week, of `units` only when given (one fleet)."""
    legs = _load(client, folder, root)[0]
    return legs if units is None else legs[legs["unidad"].isin({str(u) for u in units})]


def summary(legs: pd.DataFrame) -> pd.DataFrame:
    """One row per route, the busiest first: trips, share of the trips, trucks and the median km, minutes and km/h."""
    if legs.empty:
        return pd.DataFrame(columns=["ruta", "origen", "destino", "viajes", "camiones", "km", "minutos", "parte", "kmh"])
    out = legs.groupby(["ruta", "origen", "destino"]).agg(viajes=("km", "size"), camiones=("unidad", "nunique"), km=("km", "median"),
                                                         minutos=("minutos", "median")).reset_index()
    out["parte"] = out["viajes"] / out["viajes"].sum()
    out["kmh"] = 60 * out["km"] / out["minutos"]
    return out.sort_values(["viajes", "ruta"], ascending=[False, True]).reset_index(drop=True)


def by_truck(legs: pd.DataFrame) -> pd.DataFrame:
    """One row per route and truck: trips, median km and minutes, and `dif`, how much longer it takes than the median of
    the other trucks on the same route (NaN without MIN_TRIPS trips of its own or MIN_PEERS trucks to compare with)."""
    if legs.empty:
        return pd.DataFrame(columns=["ruta", "unidad", "viajes", "km", "minutos", "otros", "dif"])
    out = legs.groupby(["ruta", "unidad"]).agg(viajes=("km", "size"), km=("km", "median"), minutos=("minutos", "median")).reset_index()
    enough = out[out["viajes"] >= MIN_TRIPS]
    groups = {r: g for r, g in enough.groupby("ruta")}

    def others(row) -> float:
        peers = groups.get(row["ruta"])
        if peers is None or row["viajes"] < MIN_TRIPS:
            return np.nan
        peers = peers[peers["unidad"] != row["unidad"]]
        return float(peers["minutos"].median()) if len(peers) >= MIN_PEERS else np.nan

    out["otros"] = out.apply(others, axis=1).astype(float)
    out["dif"] = out["minutos"] / out["otros"] - 1
    return out.sort_values(["ruta", "dif"], ascending=[True, False], na_position="last").reset_index(drop=True)


def truck_overview(trucks: pd.DataFrame) -> pd.DataFrame:
    """One row per truck: trips, routes and `dif`, its difference on each route weighted by its trips there: a truck sent
    to longer routes is not slower for it. NaN with fewer than MIN_COMPARED trips compared."""
    rows = []
    for unit, mine in trucks.groupby("unidad"):
        known = mine[mine["dif"].notna()]
        rows.append(dict(unidad=unit, viajes=int(mine["viajes"].sum()), rutas=len(mine),
                         dif=float(np.average(known["dif"], weights=known["viajes"])) if known["viajes"].sum() >= MIN_COMPARED else np.nan))
    out = pd.DataFrame(rows, columns=["unidad", "viajes", "rutas", "dif"])
    order = {u: i for i, u in enumerate(op.sort_units(out["unidad"]))}
    return out.sort_values("unidad", key=lambda s: s.map(order)).reset_index(drop=True)


CANDIDATES = 12                     # legs of a route closest to its median distance among which its path is chosen


def typical(legs: pd.DataFrame, count: int = CANDIDATES) -> pd.DataFrame:
    """The `count` legs whose distance is closest to the median one: how the route is usually driven."""
    return legs.loc[(legs["km"] - legs["km"].median()).abs().sort_values(kind="stable").index[:count]] if len(legs) else legs


def usual_paths(client: str, folder: str, legs: pd.DataFrame, root=None) -> Dict[str, dict]:
    """{route: path}: of the typical trips of each route, the one whose signal jumps the least."""
    if legs.empty:
        return {}
    chosen = pd.concat([typical(g) for _, g in legs.groupby("ruta")])
    out: Dict[str, dict] = {}
    for route, path in zip(chosen["ruta"], paths(client, folder, chosen, root)):
        best = out.get(route)
        if path["lat"] and (best is None or path["lat"].count(None) < best["lat"].count(None)):
            out[route] = path
    return out


def paths(client: str, folder: str, legs: pd.DataFrame, root=None) -> List[dict]:
    """The path of each leg, {"lat": [...], "lon": [...]}, cut (None) where the signal jumps."""
    sections = _load(client, folder, root)[1]
    by_unit = {str(u): sections[sections["unidad"].astype(str) == u] for u in legs["unidad"].unique()}
    out = []
    for leg in legs.itertuples():
        mine = by_unit[leg.unidad]
        mine = mine[(mine["t0"] >= leg.sale) & (mine["t0"] < leg.llega)]
        lat, lon = mine["lat"].to_numpy(float), mine["lon"].to_numpy(float)
        far = np.hypot(np.diff(lat) * 111_320, np.diff(lon) * 111_320 * np.cos(np.radians(lat[:-1]))) > JUMP_M if len(lat) > 1 else np.array([], bool)
        at = np.nonzero(far)[0] + 1
        as_list = lambda v: [None if np.isnan(x) else round(float(x), 6) for x in np.insert(v, at, np.nan)]  # noqa: E731
        out.append({"lat": as_list(lat), "lon": as_list(lon)})
    return out

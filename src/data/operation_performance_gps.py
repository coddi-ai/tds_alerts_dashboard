"""Operación y rendimiento: the tables GPS Analytics publishes for the whole period of comparable weeks
(`<client>/gps_analytics/periodo/`), read by Caminos, Carga, combustible y frenos, the unit's GPS sheet and
Supuestos y calidad. The method is GPS Analytics' own; here they are only read, filtered and summarised, with the
same rules as its local dashboard (gps_analytics/tablero). Contract: documentation/operation_performance/
data_contracts.md, "Vistas de GPS Analytics".

Unlike the rest of the page these views do not follow the week filter: they cover every comparable week
(`GpsData.weeks`), and each card says which.

    vista_camion          unit: how far below its peers over the period, and whether it repeats
    sectores              road portfolio (slow 200 m sectors), their polygon and their hours lost per week
    mapa_tramos, areas    clean road map: visible pieces, slow parts, loading and dumping areas
    zonas                 zones where trucks stop, with their hours by type
    ficha_camion          unit: time budget, fuel against its peers
    lento_camion          unit x link where it goes below 95 % of its peers
    pendiente_velocidad   50 m cell x direction x unit x state: grade, speed and turn
    tendencias            unit x day x signal: transmission slip and brakes against the fleet (CDA)
    viajes                one row per weighed trip (CDA)
    consumo_camion        unit: fuel per hour, km, cycle and tonne
    tasa_base, sensibilidad, solidez.json, vistas.json   how solid it is, and the rules in force

A missing table is None (its card shows an empty state); a table without rows means that the client does not
record that signal.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from src.data import operation_performance as op

PERIOD_FOLDER = "periodo"
TABLES = ("vista_camion", "tasa_base", "sectores", "mapa_tramos", "areas", "zonas", "ficha_camion", "lento_camion",
          "sensibilidad", "tendencias", "viajes", "consumo_camion")
GRADE_TABLE = "pendiente_velocidad"       # 190.000 rows in Capstone: read only by the view that draws it

CONFIRMED, TO_CONFIRM = "confirmado", "a confirmar"


@dataclass
class GpsData:
    """GPS Analytics' period tables of a client."""

    client: str
    vista_camion: Optional[pd.DataFrame] = None
    tasa_base: Optional[pd.DataFrame] = None
    sectores: Optional[pd.DataFrame] = None
    mapa_tramos: Optional[pd.DataFrame] = None
    areas: Optional[pd.DataFrame] = None
    zonas: Optional[pd.DataFrame] = None
    ficha_camion: Optional[pd.DataFrame] = None
    lento_camion: Optional[pd.DataFrame] = None
    sensibilidad: Optional[pd.DataFrame] = None
    tendencias: Optional[pd.DataFrame] = None
    viajes: Optional[pd.DataFrame] = None
    consumo_camion: Optional[pd.DataFrame] = None
    solidez: dict = field(default_factory=dict)
    vistas: dict = field(default_factory=dict)

    @property
    def weeks(self) -> List[str]:
        """The comparable weeks the tables cover: ["W44", ..., "W48"]."""
        weeks = self.vistas.get("semanas") or self.solidez.get("semanas") or []
        return [str(w).split("-")[-1] for w in weeks]


def _period_path(client: str, name: str, root=None):
    return op.client_root(client, root) / op.GPS_ANALYTICS / PERIOD_FOLDER / name


def _read(path) -> Optional[pd.DataFrame]:
    try:
        stat = path.stat()
        return op._read_parquet_cached(str(path), stat.st_mtime_ns, stat.st_size, None).copy(deep=False)
    except FileNotFoundError:
        return None
    except Exception:
        op.logger.exception("Operación y rendimiento: could not read %s", path)
        return None


def load_gps(client: Optional[str], root=None) -> Optional[GpsData]:
    """The period tables of the client; None when GPS Analytics published none."""
    if not client or not _period_path(client, "", root).is_dir():
        return None
    data = GpsData(client=client, **{name: _read(_period_path(client, f"{name}.parquet", root)) for name in TABLES})
    for name in ("solidez", "vistas"):
        try:
            setattr(data, name, json.loads(_period_path(client, f"{name}.json", root).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return data


def present(frame: Optional[pd.DataFrame]) -> bool:
    return frame is not None and not frame.empty


# ------------------------------------------------------------------------------------------------
# Which units go below their peers over the whole period
# ------------------------------------------------------------------------------------------------

def persistence(gps: Optional[GpsData], units: Optional[Sequence[str]] = None) -> Dict[str, List[str]]:
    """{"confirmado": [units], "a confirmar": [units]}, the furthest below its peers first."""
    out = {CONFIRMED: [], TO_CONFIRM: []}
    if gps is None or not present(gps.vista_camion):
        return out
    view = gps.vista_camion.sort_values("dif_contraida")
    if units is not None:
        view = view[view["unidad"].isin(set(units))]
    for state in out:
        out[state] = view.loc[view["estado"] == state, "unidad"].tolist()
    return out


# ------------------------------------------------------------------------------------------------
# Roads: portfolio, stop zones, grade and speed
# ------------------------------------------------------------------------------------------------

ZONE_TYPES = ("espera", "carga", "descarga", "otra")
MIN_ZONE_UNITS = 3          # a zone fewer trucks used is one truck's stop, not a place


def sectors(gps: Optional[GpsData]) -> pd.DataFrame:
    """The road portfolio in GPS Analytics' own order (`rango`)."""
    if gps is None or not present(gps.sectores):
        return pd.DataFrame()
    return gps.sectores.sort_values("rango").reset_index(drop=True)


def sector_weeks(sector) -> pd.DataFrame:
    """Hours lost per comparable week on one sector (semana, horas); empty before that series was published."""
    weeks, hours = sector.get("serie_semanas"), sector.get("serie_horas")
    if weeks is None or hours is None or np.ndim(weeks) == 0:
        return pd.DataFrame(columns=["semana", "horas"])
    return pd.DataFrame({"semana": list(weeks), "horas": pd.to_numeric(pd.Series(list(hours)), errors="coerce").fillna(0.0)})


def portfolio_weeks(sectors: pd.DataFrame) -> pd.DataFrame:
    """Hours lost per comparable week on every sector together (semana, horas)."""
    series = [sector_weeks(row) for _, row in sectors.iterrows()]
    series = [s for s in series if not s.empty]
    if not series:
        return pd.DataFrame(columns=["semana", "horas"])
    return pd.concat(series).groupby("semana", as_index=False)["horas"].sum()


TOP_SECTORS = 5


def portfolio_summary(sectors: pd.DataFrame) -> Optional[dict]:
    """The hours lost per week on all the sectors, the share of the TOP_SECTORS worst ones, the one that loses the
    most and the ranks of the persistent ones. Not the portfolio's order: a persistent sector can lose little."""
    if sectors.empty:
        return None
    by_time = sectors.sort_values("horas_perdidas_semana", ascending=False)
    total = float(by_time["horas_perdidas_semana"].sum())
    top = by_time.head(TOP_SECTORS)
    return dict(sectores=len(sectors), horas=total, peores=[int(r) for r in top["rango"]],
                parte_peores=float(top["horas_perdidas_semana"].sum()) / total if total > 0 else None, peor=by_time.iloc[0],
                persistentes=[int(r) for r in sectors.loc[sectors["persistente"].astype(bool), "rango"]])


def stop_zones(gps: Optional[GpsData], kind: Optional[str]) -> pd.DataFrame:
    """The zones whose main type is `kind` ("todas": every type) used by MIN_ZONE_UNITS trucks or more."""
    if gps is None or not present(gps.zonas) or not kind:
        return pd.DataFrame()
    zones = gps.zonas[gps.zonas["unidades"] >= MIN_ZONE_UNITS]
    if kind != "todas":
        zones = zones[zones["tipo_principal"] == kind]
    return zones.sort_values("horas", ascending=False).reset_index(drop=True)


ALL_UNITS = "todos"
GRADE_STATES = ("cargado", "vacio", "todos")
MIN_SECTIONS = 3            # 100 m sections a cell needs (GPS Analytics' own minimum)
# Classes of each reading, (from, to, label key); the sign of the grade is the direction of travel's.
GRADE_CLASSES = ((-np.inf, -6, "down3"), (-6, -3, "down2"), (-3, 0, "down1"), (0, 3, "up1"), (3, 6, "up2"), (6, np.inf, "up3"))
SPEED_CLASSES = ((-np.inf, 10, "s1"), (10, 20, "s2"), (20, 30, "s3"), (30, 40, "s4"), (40, np.inf, "s5"))
TURN_CLASSES = ((-np.inf, 5, "t1"), (5, 15, "t2"), (15, 30, "t3"), (30, np.inf, "t4"))
READINGS = {"pendiente": ("pend_p50", GRADE_CLASSES), "velocidad": ("v_p50", SPEED_CLASSES), "giro": ("giro_p50", TURN_CLASSES)}


def grade_units(client: str, root=None) -> List[str]:
    frame = _read(_period_path(client, f"{GRADE_TABLE}.parquet", root))
    return [] if frame is None else op.sort_units(u for u in frame["unidad"].unique() if u != ALL_UNITS)


def grade_cells(client: str, unit: Optional[str] = None, state: str = "cargado", root=None) -> Optional[pd.DataFrame]:
    """The cells of one truck (or the whole fleet) in one load state; None when the table is not published."""
    frame = _read(_period_path(client, f"{GRADE_TABLE}.parquet", root))
    if frame is None:
        return None
    return frame[(frame["unidad"] == (unit or ALL_UNITS)) & (frame["estado"] == state)].reset_index(drop=True)


def visible_cells(cells: pd.DataFrame, reading: str, low: float = -15, high: float = 15,
                  min_sections: int = MIN_SECTIONS) -> pd.DataFrame:
    """Cells with enough sections and a grade in range. One without a valid grade shows only when the map is
    colored by speed or turn."""
    grade = cells["pend_p50"]
    keep = grade.between(low, high) | (grade.isna() & (reading != "pendiente"))
    return cells[keep & (cells["tramos"] >= max(MIN_SECTIONS, min_sections or MIN_SECTIONS))].reset_index(drop=True)


def weighted_median(values: pd.Series, weights: pd.Series) -> Optional[float]:
    pairs = pd.DataFrame({"v": values, "w": weights}).dropna().sort_values("v", kind="stable")
    if pairs.empty:
        return None
    return float(pairs["v"].iloc[int(np.argmax((pairs["w"].cumsum() >= pairs["w"].sum() / 2).to_numpy()))])


def classify(values: pd.Series, classes) -> pd.Series:
    """The class key of each value ([from, to)); None without a value."""
    out = pd.Series([None] * len(values), index=values.index, dtype=object)
    for low, high, key in classes:
        out[(values >= low) & (values < high)] = key
    return out


def speed_by_class(cells: pd.DataFrame, reading: str) -> pd.DataFrame:
    """Median speed (weighted by sections) of the visible cells in each class of grade or turn."""
    column, classes = READINGS[reading]
    keys = classify(cells[column], classes)
    rows = []
    for _low, _high, key in classes:
        part = cells[keys == key]
        rows.append(dict(clase=key, celdas=len(part), secciones=int(part["tramos"].sum()),
                         velocidad=weighted_median(part["v_p50"], part["tramos"])))
    out = pd.DataFrame(rows)
    speeds = pd.to_numeric(out["velocidad"], errors="coerce")
    out["dif"] = speeds / speeds.max() - 1                # against the fastest class
    return out


# ------------------------------------------------------------------------------------------------
# Load per trip (10/10/20 rule) and fuel
# ------------------------------------------------------------------------------------------------

LOAD_BANDS = ((-np.inf, 0.9, "b1"), (0.9, 1.1, "b2"), (1.1, 1.2, "b3"), (1.2, np.inf, "b4"))   # x the target load


def nominal_load(gps: Optional[GpsData]) -> Optional[float]:
    """The data-sheet load of the client's model: the starting target, to be confirmed with the mine."""
    if gps is None or not present(gps.consumo_camion):
        return None
    nominal = gps.vistas.get("carga_nominal_t") or {}
    return next((nominal[m] for m in sorted(gps.consumo_camion["modelo"].dropna().unique()) if nominal.get(m)), None)


def weighed_trips(gps: Optional[GpsData]) -> pd.DataFrame:
    """The trips with a valid weighing (GPS Analytics discards the days, or weeks, the scale fails)."""
    if gps is None or not present(gps.viajes):
        return pd.DataFrame(columns=["unidad", "toneladas"])
    return gps.viajes[gps.viajes["pesaje_valido"].astype(bool)].reset_index(drop=True)


def load_rule(tonnes: pd.Series, target: Optional[float]) -> Optional[dict]:
    """The 10/10/20 rule: mean at or under the target, at most 10 % of the trips over 110 % and none over 120 %."""
    if not target or target <= 0 or tonnes is None or tonnes.empty:
        return None
    ratio = tonnes / target
    mean, over110, over120 = float(tonnes.mean()), float((ratio > 1.1).mean()), int((ratio > 1.2).sum())
    return dict(viajes=len(tonnes), media=mean, media_rel=mean / target, sobre110=over110, sobre120=over120,
                bandas={key: float(((ratio >= low) & (ratio < high)).mean()) for low, high, key in LOAD_BANDS},
                falla_media=mean > target, falla_110=over110 > 0.1, falla_120=over120 > 0,
                cumple=not (mean > target or over110 > 0.1 or over120 > 0))


def load_by_unit(trips: pd.DataFrame, target: Optional[float]) -> Dict[str, dict]:
    groups = dict(tuple(trips.groupby("unidad")["toneladas"])) if not trips.empty else {}
    rules = {u: load_rule(groups[u], target) for u in op.sort_units(groups)}
    return {u: r for u, r in rules.items() if r}


FUEL_FIGURES = ("l_h", "l_km", "l_ciclo", "l_t")


def fuel_table(gps: Optional[GpsData], models: Optional[Sequence[str]] = None) -> pd.DataFrame:
    """Fuel per truck over the period (all of its movement, operating days only); `models` keeps one fleet."""
    if gps is None or not present(gps.consumo_camion):
        return pd.DataFrame()
    fuel = gps.consumo_camion
    if models:
        fuel = fuel[fuel["modelo"].isin(set(models))]
    order = {u: i for i, u in enumerate(op.sort_units(fuel["unidad"]))}
    return fuel.assign(_o=fuel["unidad"].map(order)).sort_values("_o").drop(columns="_o").reset_index(drop=True)


# How far a truck is from the median of its model, as a ratio rounded to 1 % (the figure shown and its color agree).
FUEL_CLASSES = ((-np.inf, 0.955, "low2"), (0.955, 0.985, "low1"), (0.985, 1.015, "mid"), (1.015, 1.045, "high1"),
                (1.045, 1.075, "high2"), (1.075, np.inf, "high3"))
HIGH_FUEL = ("high2", "high3")                  # from +5 %
EXTRA_LITRES = ("l_h", "l_km")                  # per cycle or tonne the difference is mostly the length of its routes


def fuel_figures(fuel: pd.DataFrame) -> List[str]:
    """The figures the client has: L/t only with onboard weighing."""
    return [f for f in FUEL_FIGURES if f in fuel and fuel[f].notna().any()]


def fuel_class(ratio) -> Optional[str]:
    if ratio is None or pd.isna(ratio):
        return None
    return classify(pd.Series([round(float(ratio), 2)]), FUEL_CLASSES).iloc[0]


def fuel_ranking(fuel: pd.DataFrame, figure: str) -> pd.DataFrame:
    """The trucks from the one furthest above the median of its model to the one furthest below, with `valor`,
    `ratio`, `clase` and `litros_extra`: what it burned over that median, at the same hours or km (None for the
    other figures). Trucks without the figure go last."""
    if fuel.empty or figure not in fuel:
        return pd.DataFrame()
    out = fuel.assign(valor=fuel[figure], ratio=fuel[f"{figure}_rel"])
    out["clase"] = pd.Series([fuel_class(r) for r in out["ratio"]], index=out.index, dtype=object)
    out["litros_extra"] = out["litros"] * (1 - 1 / out["ratio"]) if figure in EXTRA_LITRES and "litros" in out else np.nan
    return out.sort_values("ratio", ascending=False, kind="stable", na_position="last").reset_index(drop=True)


# ------------------------------------------------------------------------------------------------
# Slip and brakes: each day against the fleet
# ------------------------------------------------------------------------------------------------

SIGNALS = ("slip_trn", "slip_lockup", "freno_p95", "freno_asimetria")
SLIP = ("slip_trn", "slip_lockup")
MIN_DAY_SECTIONS = 30
# How far each day is from the fleet: a ratio (slip), a difference in °C (temperature) or the °C itself (asymmetry).
_RATIO = ((-np.inf, 0.8, "r1"), (0.8, 1.25, "r2"), (1.25, 1.5, "r3"), (1.5, np.inf, "r4"))
_DIFF = ((-np.inf, -5, "d1"), (-5, 5, "d2"), (5, 15, "d3"), (15, np.inf, "d4"))
_ABS = ((-np.inf, 3, "a1"), (3, 6, "a2"), (6, 10, "a3"), (10, np.inf, "a4"))
DEVIATION_CLASSES = {"slip_trn": _RATIO, "slip_lockup": _RATIO, "freno_p95": _DIFF, "freno_asimetria": _ABS}


def trend_days(gps: Optional[GpsData], signal: str) -> pd.DataFrame:
    """One row per truck and day of the signal, with its deviation from the fleet (`desvio`) and class (`clase`)."""
    if gps is None or not present(gps.tendencias):
        return pd.DataFrame()
    days = gps.tendencias[gps.tendencias["senal"] == signal].copy()
    if signal in SLIP:
        days["desvio"] = days["valor"] / days["referencia"].where(days["referencia"] != 0)
    elif signal == "freno_p95":
        days["desvio"] = days["valor"] - days["referencia"]
    else:
        days["desvio"] = days["valor"]
    days["clase"] = classify(days["desvio"], DEVIATION_CLASSES[signal])
    return days.sort_values(["unidad", "dia"]).reset_index(drop=True)


FLAGGED, ISOLATED, ABOVE, NORMAL = "marcado", "aislado", "sobre", "normal"
REPEATED_DAYS = 3           # flagged days from which a truck is flagged; fewer are isolated


def trend_summary(days: pd.DataFrame) -> pd.DataFrame:
    """Per truck: days, flagged days, days at the signal's ceiling, days over the fleet's usual range (the two upper
    classes), its median, the fleet's and the median deviation. `estado`: flagged (REPEATED_DAYS flagged days or
    more), isolated (fewer), above (half of its days or more over the usual range) or normal. The one furthest from the fleet first."""
    if days.empty:
        return pd.DataFrame()
    classes = DEVIATION_CLASSES[days["senal"].iloc[0]]
    over = {key for _low, _high, key in classes[2:]}
    out = days.assign(_sobre=days["clase"].isin(over)).groupby("unidad").agg(
        dias=("dia", "size"), dias_alto=("alto", "sum"), dias_tope=("tope", "sum"), dias_sobre=("_sobre", "sum"),
        valor=("valor", "median"), referencia=("referencia", "median"), desvio=("desvio", "median")).reset_index()
    out["clase"] = classify(out["desvio"], classes)
    out["estado"] = np.select([out["dias_alto"] >= REPEATED_DAYS, out["dias_alto"] > 0, out["dias_sobre"] * 2 >= out["dias"]],
                              [FLAGGED, ISOLATED, ABOVE], NORMAL)
    return out.sort_values(["dias_alto", "dias_sobre", "desvio", "unidad"], ascending=[False, False, False, True]).reset_index(drop=True)


def trend_overview(gps: Optional[GpsData]) -> Dict[str, pd.DataFrame]:
    """The summary of every signal with data."""
    summaries = {signal: trend_summary(trend_days(gps, signal)) for signal in SIGNALS}
    return {signal: summary for signal, summary in summaries.items() if not summary.empty}


def trend_limits(days: pd.DataFrame, signal: str) -> pd.DataFrame:
    """Per day, the fleet's usual range (`bajo`, `alto_normal`) and the value from which a day is flagged (`limite`)."""
    classes, ref = DEVIATION_CLASSES[signal], days["referencia"]
    low, high, limit = classes[0][1], classes[1][1], classes[-1][0]
    if signal in SLIP:
        return pd.DataFrame({"bajo": ref * low, "alto_normal": ref * high, "limite": ref * limit})
    if signal == "freno_p95":
        return pd.DataFrame({"bajo": ref + low, "alto_normal": ref + high, "limite": ref + limit})
    return pd.DataFrame({"bajo": 0.0, "alto_normal": float(low), "limite": float(limit)}, index=days.index)


# ------------------------------------------------------------------------------------------------
# One unit's GPS sheet (Evidencia por unidad)
# ------------------------------------------------------------------------------------------------

_REST = ("carga", "descarga", "espera", "otras_detenciones", "sin_gps", "resto")
BUDGET_SPLIT = ("movimiento_cargado", "movimiento_vacio", "movimiento_sin_estado", *_REST)
BUDGET_WHOLE = ("movimiento", *_REST)           # an export from before the movement was split


def _share(part, whole) -> Optional[float]:
    return float(part) / float(whole) if pd.notna(whole) and whole else None


STOPPED = ("carga", "descarga", "espera", "otras_detenciones")


def budget_gaps(sheet: dict) -> pd.DataFrame:
    """Points of its time each kind takes over (or under) the mean of its model: clave, unidad, flota, dif."""
    rows = [dict(clave=k, unidad=sheet["unit"].get(k), flota=sheet["fleet"].get(k)) for k in sheet["keys"]]
    out = pd.DataFrame(rows).dropna().reset_index(drop=True)
    out["dif"] = 100 * (out["unidad"] - out["flota"]) if not out.empty else None
    return out


def unit_sheet(gps: Optional[GpsData], unit: Optional[str]) -> Optional[dict]:
    """The unit's time budget against the mean of its model, its fuel against its peers and how many links it was
    measured (and is slow) on, over the comparable weeks. None without the unit."""
    if gps is None or not present(gps.ficha_camion) or not unit:
        return None
    sheet = gps.ficha_camion
    row = sheet[sheet["unidad"] == unit]
    if row.empty:
        return None
    row = row.iloc[0]
    fleet = sheet[sheet["modelo"] == row["modelo"]]
    keys = BUDGET_SPLIT if "frac_movimiento_cargado" in sheet else BUDGET_WHOLE

    def loaded_share(loaded, empty):
        return loaded / (loaded + empty) if pd.notna(loaded) and pd.notna(empty) and loaded + empty > 0 else None

    split = "frac_movimiento_cargado" in sheet
    return dict(unidad=unit, modelo=row["modelo"], keys=keys,
                unit={k: row.get(f"frac_{k}") for k in keys},
                fleet={k: fleet[f"frac_{k}"].mean() for k in keys if f"frac_{k}" in fleet},
                loaded=loaded_share(row["frac_movimiento_cargado"], row["frac_movimiento_vacio"]) if split else None,
                loaded_fleet=loaded_share(fleet["frac_movimiento_cargado"].mean(), fleet["frac_movimiento_vacio"].mean())
                if split else None,
                fleet_units=int(len(fleet)), horas=row.get("horas_con_datos"),
                fuel_routes=row.get("rutas_semana_con_lectura"), fuel_more=row.get("rutas_semana_consume_mas"),
                fuel_diff=row.get("diferencia_consumo_pct"), fuel_flag=bool(row.get("consumo_sobre_azar") or False),
                slow_fleet=_share(fleet["enlaces_lentos"].sum(), fleet["enlaces_medidos"].sum()) if "enlaces_medidos" in fleet else None,
                links=int(row.get("enlaces_medidos") or 0), slow_links=int(row.get("enlaces_lentos") or 0))


def unit_slow_parts(gps: Optional[GpsData], unit: Optional[str]) -> pd.DataFrame:
    if gps is None or gps.lento_camion is None or not unit:
        return pd.DataFrame()
    return gps.lento_camion[gps.lento_camion["unidad"] == unit].sort_values("v_rel_p50").reset_index(drop=True)

"""Operación y rendimiento > Explicación del desempeño: why each unit performs as it does, and which
probable causes affect the most units. It joins two products, and recalculates neither:

- OP-PE (gold, already read by src/data/operation_performance.py): the decision of each unit (relative IV)
  and the verification of the engine causes (`verificacion`, rules 0.3-motor);
- GPS Analytics (`<client>/gps_analytics/`, documentation/operation_performance/causas_operacionales.md):
  the operational criteria of each unit against its peers on each ramp (load, driving, hard sections),
  the road context (route slow for everyone, slow sector) and the stops, plus whether each criterion
  tells a slow truck apart (base rate) and whether the unit's loss repeats over the weeks.

Folder layout (a mirror of S3 `MultiTechnique Alerts/operation-performance/<client>/gps_analytics/`):

    gps_analytics/WeekNNYearYYYY/unidades.parquet       unit: climbs, IV against its peers (week)
    gps_analytics/WeekNNYearYYYY/causas_unidad.parquet  unit x criterion: state in the week
    gps_analytics/WeekNNYearYYYY/causas_rampa.parquet   unit x ramp x criterion
    gps_analytics/periodo/vista_camion.parquet          unit: persistence over the comparable weeks
    gps_analytics/periodo/tasa_base.parquet             criterion: does it tell the truck apart?
    gps_analytics/periodo/sectores.parquet              road portfolio (slow sectors)
    gps_analytics/manifest.json

A week GPS Analytics did not analyse (not comparable, e.g. Capstone W43/W49) has no folder: the view then
shows the engine causes only and says so.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd

from src.data import operation_performance as op

GPS_FOLDER = "gps_analytics"
PERIOD_FOLDER = "periodo"
WEEK_TABLES = ("unidades", "causas_unidad", "causas_rampa")
PERIOD_TABLES = ("vista_camion", "tasa_base", "sectores")

# Criteria in the order they are shown, by family (causas_operacionales.md sections 3 to 5).
OPERACION, CAMINO, PRODUCTIVIDAD, MOTOR = "operacion", "camino", "productividad", "motor"
CRITERIA = (
    ("carga", OPERACION), ("conduccion", OPERACION), ("tramos_dificiles", OPERACION),
    ("ruta_lenta", CAMINO), ("sector_lento", CAMINO), ("peor_en_ruta_lenta", CAMINO),
    ("detenciones", PRODUCTIVIDAD),
)
FAMILY = dict(CRITERIA)
UNIT_CRITERIA = tuple(c for c, f in CRITERIA if f == OPERACION)   # the ones that can explain a "Revisar"

# States of a criterion for a unit in the week (GPS Analytics, causas_operacionales.md 3.4).
SI, PARCIAL, NO, SIN_DATOS, NO_DESCARTABLE = "Sí", "Parcial", "No", "Sin datos", "No descartable"
DISTINGUE = "distingue al camión"      # base-rate reading under which a "Sí" explains the loss (3.5)

# What explains a unit's loss, and what is only present (motor verdicts of OP-PE verificacion).
MOTOR_EXPLICA = (op.CONFIRMADA, op.APOYADA)
MOTOR_PRESENTE = (op.PARCIAL, op.HALLAZGO_ACEITE)

# Conclusion of a unit (the "Causa" column of the per-unit table).
C_MOTOR, C_OPERACION, C_SIN_CAUSA, C_SIN_VERIFICAR, C_NO_APLICA = (
    "motor", "operacion", "sin_causa", "sin_verificar", "no_aplica")

POPULATIONS = ("revisar", "con_perdida", "flota")     # Revisar / Revisar y Seguimiento / whole fleet


@dataclass
class GpsData:
    """The GPS Analytics tables of one week of a client (None when GPS Analytics did not analyse it)."""

    week_folder: str
    analizada: bool = True       # False: the week has no GPS folder (not comparable); period tables only
    unidades: Optional[pd.DataFrame] = None
    causas_unidad: Optional[pd.DataFrame] = None
    causas_rampa: Optional[pd.DataFrame] = None
    vista_camion: Optional[pd.DataFrame] = None
    tasa_base: Optional[pd.DataFrame] = None
    sectores: Optional[pd.DataFrame] = None
    manifest: dict = field(default_factory=dict)

    @property
    def readings(self) -> Dict[str, str]:
        """criterion -> base-rate reading ("distingue al camión", "no distingue", ...)."""
        if self.tasa_base is None or self.tasa_base.empty:
            return {}
        return dict(zip(self.tasa_base["criterio"], self.tasa_base["lectura"].astype(str)))


def _read(path) -> Optional[pd.DataFrame]:
    try:
        stat = path.stat()
    except OSError:
        return None
    try:
        return op._read_parquet_cached(str(path), stat.st_mtime_ns, stat.st_size, None).copy()
    except Exception:
        op.logger.exception("Operación y rendimiento: could not read %s", path)
        return None


def gps_root(client: str, root=None):
    return op.client_root(client, root) / GPS_FOLDER


def load_gps(client: str, week: op.Week, root=None) -> Optional[GpsData]:
    """GPS Analytics tables of the week and of its period; None when the client has no GPS Analytics output."""
    base = gps_root(client, root)
    folder = base / week.folder
    if not base.is_dir():
        return None
    # A week GPS Analytics did not analyse keeps the period tables (persistence, base rate, sectors).
    data = GpsData(week_folder=week.folder, analizada=folder.is_dir())
    for name in WEEK_TABLES:
        setattr(data, name, _read(folder / f"{name}.parquet") if data.analizada else None)
    for name in PERIOD_TABLES:
        setattr(data, name, _read(base / PERIOD_FOLDER / f"{name}.parquet"))
    try:
        data.manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data.manifest = {}
    return data


def gps_weeks(client: str, root=None) -> List[str]:
    base = gps_root(client, root)
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and op.Week.parse(p.name))


# ------------------------------------------------------------------------------------------------
# One row per unit: decision, engine, operation, road, stops, persistence and conclusion
# ------------------------------------------------------------------------------------------------

def _motor(verificacion: Optional[pd.DataFrame]) -> pd.DataFrame:
    """Per unit: the engine causes that explain (Confirmada, Apoyada), the ones only present (Parcial,
    Hallazgo en aceite), and whether the week was verified."""
    if verificacion is None or verificacion.empty:
        return pd.DataFrame(columns=["unidad", "motor_explica", "motor_presente", "motor_verificado"])
    rows = verificacion[verificacion["hipotesis"] != op.NO_MECHANICAL_CAUSE]
    out = []
    for unit, group in rows.groupby("unidad"):
        order = group.assign(_o=group["veredicto"].map({v: i for i, v in enumerate(op.VERDICTS)})).sort_values("_o")
        out.append(dict(
            unidad=unit,
            motor_explica=list(order.loc[order["veredicto"].isin(MOTOR_EXPLICA), "causa"]),
            motor_veredicto=next(iter(order.loc[order["veredicto"].isin(MOTOR_EXPLICA), "veredicto"]), None),
            motor_presente=list(order.loc[order["veredicto"].isin(MOTOR_PRESENTE), "causa"]),
            motor_verificado=bool((group["veredicto"] != op.SIN_VERIFICAR).any()),
        ))
    return pd.DataFrame(out)


def explanation(data: op.WeekData, gps: Optional[GpsData]) -> pd.DataFrame:
    """One row per unit of the week (already filtered to the fleet): its decision and relative IV, the
    engine verdict, the state of each GPS criterion, its persistence and the conclusion. Units with a
    loss (Revisar, then Seguimiento) first, lowest relative IV first."""
    if data.camiones is None or data.camiones.empty:
        return pd.DataFrame()
    cols = [c for c in ("unidad", "flota", "decision", "iv_rel_p50", "iv_p50", "min_perdidos_flota") if c in data.camiones]
    table = data.camiones[cols].copy()
    motor = _motor(data.verificacion)
    table = table.merge(motor, on="unidad", how="left")
    for column in ("motor_explica", "motor_presente"):
        table[column] = table[column].apply(lambda v: v if isinstance(v, list) else [])
    table["motor_verificado"] = table["motor_verificado"].fillna(False).astype(bool)

    readings = gps.readings if gps else {}
    states = gps.causas_unidad if gps is not None and gps.causas_unidad is not None else pd.DataFrame()
    for criterion, _family in CRITERIA:
        if states.empty:
            table[criterion] = None
            continue
        part = states.loc[states["criterio"] == criterion].set_index("unidad")
        table[criterion] = table["unidad"].map(part["estado"]) if not part.empty else None
    table["gps"] = gps is not None and not states.empty

    if gps is not None and gps.vista_camion is not None and not gps.vista_camion.empty:
        view = gps.vista_camion.set_index("unidad")
        table["persistencia"] = table["unidad"].map(view["estado"]).fillna("")
        table["dif_contraida"] = table["unidad"].map(view["dif_contraida"])
    else:
        table["persistencia"], table["dif_contraida"] = "", None

    def explains(row) -> List[str]:
        return [c for c in UNIT_CRITERIA if row.get(c) == SI and readings.get(c) == DISTINGUE]

    table["operacion_explica"] = table.apply(explains, axis=1)
    table["causa"] = table.apply(_conclusion, axis=1)
    rank = {op.REVISAR: 0, op.SEGUIMIENTO: 1, op.CONFORME: 2, op.SIN_DATOS: 3}
    table["_r"] = table["decision"].map(rank).fillna(4)
    return table.sort_values(["_r", "iv_rel_p50"], na_position="last").drop(columns="_r").reset_index(drop=True)


def _conclusion(row) -> str:
    """causas_operacionales.md 3.6: engine first, then operation; a unit in Revisar that neither explains
    is "sin causa identificada"."""
    if row.get("decision") != op.REVISAR:
        return C_NO_APLICA
    if row.get("motor_explica"):
        return C_MOTOR
    if row.get("operacion_explica"):
        return C_OPERACION
    if not row.get("motor_verificado") and not row.get("gps"):
        return C_SIN_VERIFICAR
    return C_SIN_CAUSA


def population(table: pd.DataFrame, which: str) -> pd.DataFrame:
    if table.empty or which == "flota":
        return table
    decisions = (op.REVISAR,) if which == "revisar" else (op.REVISAR, op.SEGUIMIENTO)
    return table[table["decision"].isin(decisions)]


def cause_ranking(table: pd.DataFrame, gps: Optional[GpsData]) -> pd.DataFrame:
    """Which probable causes affect the most units of `table`: one row per cause with the units where it
    explains the loss (`explica`) and the ones where it is present but does not explain it (`presente`).

    - Engine (OP-PE verificacion): explains = Confirmada or Apoyada; present = Parcial or Hallazgo en aceite.
    - GPS criteria: explains = "Sí" and the criterion tells the truck apart (base rate); present = "Sí"
      otherwise, or "Parcial". Road and stops never explain a "Revisar" (the relative IV already discounts
      the ramp; a stop cuts the pass): they are present at most.
    """
    rows = []
    if table.empty:
        return pd.DataFrame(columns=["familia", "causa", "explica", "presente", "unidades_explica", "unidades_presente"])
    motor_causes = sorted({c for v in table["motor_explica"] for c in v} | {c for v in table["motor_presente"] for c in v})
    for cause in motor_causes:
        yes = table.loc[table["motor_explica"].apply(lambda v: cause in v), "unidad"].tolist()
        some = table.loc[table["motor_presente"].apply(lambda v: cause in v), "unidad"].tolist()
        rows.append(dict(familia=MOTOR, causa=cause, unidades_explica=yes, unidades_presente=some))
    readings = gps.readings if gps else {}
    for criterion, family in CRITERIA:
        if criterion not in table or table[criterion].isna().all():
            continue
        state = table[criterion]
        can_explain = family == OPERACION and readings.get(criterion) == DISTINGUE
        yes = table.loc[state.eq(SI) & can_explain, "unidad"].tolist()
        some = table.loc[(state.eq(SI) & (not can_explain)) | state.eq(PARCIAL), "unidad"].tolist()
        rows.append(dict(familia=family, causa=criterion, unidades_explica=yes, unidades_presente=some))
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    out["explica"] = out["unidades_explica"].apply(len)
    out["presente"] = out["unidades_presente"].apply(len)
    out = out[(out["explica"] + out["presente"]) > 0]
    return out.sort_values(["explica", "presente"], ascending=False).reset_index(drop=True)


def conclusion_counts(table: pd.DataFrame) -> Dict[str, int]:
    """How many units in Revisar end in each conclusion, and how many are persistent (confirmado)."""
    if table.empty:
        return {}
    revisar = table[table["decision"] == op.REVISAR]
    counts = {k: int((revisar["causa"] == k).sum()) for k in (C_MOTOR, C_OPERACION, C_SIN_CAUSA, C_SIN_VERIFICAR)}
    counts["revisar"] = int(len(revisar))
    counts["persistentes"] = int((table["persistencia"] == "confirmado").sum())
    return counts


def top_sectors(gps: Optional[GpsData], n: int = 10) -> pd.DataFrame:
    if gps is None or gps.sectores is None or gps.sectores.empty:
        return pd.DataFrame()
    frame = gps.sectores.sort_values(["persistente", "horas_perdidas_semana"], ascending=[False, False])
    return frame.head(n).reset_index(drop=True)

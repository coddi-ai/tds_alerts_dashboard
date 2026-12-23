"""Evidence behind each possible cause of Operación y rendimiento > Evidencia por unidad.

Everything comes from the week's gold, written by OP-PE's verification of causes next to its verdicts
(OP-PE verificacion/evidencia.py; columns in documentation/operation_performance/causas_motor.md, annex A.6):

    verificacion_senales.parquet   per unit, hypothesis and signal: the week's value, the fleet median, the
                                   percentile, the correlation with the IV and the thresholds that decide
                                   (`umbral_pct`, `umbral_desvio`), with the condition the signal is measured in
    evidencia_senales.parquet      per unit, signal and day of the window (the week and the 3 before): the
                                   unit's daily median, the p10-p90 of the rest of its fleet, the IV of the day
                                   (`senal == "iv_rel_p50"`) and the file each row came from (`fuente`)
    verificacion_aceite.parquet    per unit, hypothesis and oil element: mean, fleet median, breaches
    evidencia_aceite.parquet       per unit, element and sample: value, limit breached, whether it counts
    verificacion_fuentes.json      rules version, windows, conditions and every file read (also in the
                                   manifest, section `verificacion`)

Rules 0.3-motor check eight engine causes per client, each with 1 to 4 signals and up to 3 oil elements,
so one cause draws at most two charts: its telemetry (with the unit's IV below) and its oil samples. The
conclusion "Sin causa mecánica" has no evidence of its own: it shows the verdicts of the causes it sums up.

The dashboard does not recompute anything: the charts show the series the verdict was decided on. The
evidence files are written with one row group per unit, so a click reads only that unit (a filtered read).
No Dash import.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import pandas as pd

from src.data import operation_performance as op
from src.data import unit_filter
from src.utils.logger import get_logger

logger = get_logger(__name__)

SIGNALS_TABLE = "evidencia_senales"
OIL_TABLE = "evidencia_aceite"
TRACE_FILE = "verificacion_fuentes.json"
IV = "iv_rel_p50"                   # the IV travels in evidencia_senales as one more signal
OIL_DAYS = 60                       # an oil sample out of limits counts up to 60 days before the week
MIN_R = 0.3                         # OP-PE catalogo.MIN_R: from here a signal goes with the slow days
MIN_DAYS_R = 8                      # OP-PE catalogo.MIN_DIAS_R: days needed for that correlation

# Spanish description of each signal (OP-PE verificacion/catalogo.py ETIQUETAS). Data values, like the
# causes and notes of the table, are not translated.
SIGNAL_LABELS = {
    # CDA (Cat 789C)
    "restriccion_admision_kPa": "Restricción de admisión (atmosférica − entrada del turbo)",
    "AirFltr": "Restricción del filtro de aire",
    "BoostPres": "Presión de sobrealimentación (boost)",
    "TrboOutPres": "Presión de salida del turbocompresor",
    "RAftrclrTemp": "Temperatura del posenfriador derecho",
    "aftercooler_sobre_amb_C": "Temperatura del posenfriador sobre la ambiente",
    "dif_escape_abs_C": "Diferencia de escape izquierda/derecha (valor absoluto)",
    "EngCoolTemp": "Temperatura del refrigerante del motor",
    "EngOilPres": "Presión de aceite del motor",
    "EngOilFltr": "Diferencial del filtro de aceite",
    "CnkcasePres": "Presión del cárter (blow-by)",
    # Capstone (Komatsu 830E)
    "turbo_speed_rpm": "Velocidad del turbo",
    "imp_media_psi": "Presión de admisión (promedio de bancos)",
    "imt_media_c": "Temperatura de admisión (promedio de los 4 sensores)",
    "imt_sobre_compresor_c": "Temperatura de admisión sobre la entrada del compresor",
    "egt_disp_c": "Dispersión de escape entre cilindros",
    "coolant_temp_c": "Temperatura del refrigerante",
    "oil_temp_c": "Temperatura del aceite",
    "engine_load_pct": "Carga del motor",
    "rifle_oil_pressure_psi": "Presión de aceite en la galería principal",
    "oil_filter_dp_psi": "Diferencial del filtro de aceite",
    "crankcase_pressure_inh2o": "Presión del cárter (blow-by)",
    "fuel_pump_intake_pressure_psi": "Presión a la entrada de la bomba de combustible",
    "coolant_pressure_psi": "Presión del refrigerante",
}


def signal_label(signal: str) -> str:
    return SIGNAL_LABELS.get(signal, signal)


def window(week: op.Week) -> Tuple[pd.Timestamp, pd.Timestamp]:
    """First and last day (inclusive) of the evaluated week and the 3 before it."""
    return pd.Timestamp(week.monday) - pd.Timedelta(weeks=3), pd.Timestamp(week.sunday)


# ------------------------------------------------------------------------------------------------
# Reading one unit
# ------------------------------------------------------------------------------------------------

def _path(client: str, week: op.Week, name: str, root=None):
    return op.client_root(client, root) / op.GOLD / week.folder / name


def read_unit(client: str, week: op.Week, table: str, unit: str, root=None, **equals) -> Optional[pd.DataFrame]:
    """One unit's rows of an evidence table (a filtered read: one row group per unit); None when the week
    has no such table (processed before the evidence existed) or the viewer may not see the unit
    (src/data/unit_filter.py)."""
    if not unit_filter.is_unit_visible(client, unit):
        return None
    path = _path(client, week, f"{table}.parquet", root)
    if not path.is_file():
        return None
    filters = [("unidad", "==", str(unit))]
    for column, values in equals.items():
        filters.append((column, "in", list(values)))
    try:
        frame = pd.read_parquet(path, filters=filters)
    except Exception:
        logger.exception("Operación y rendimiento: could not read %s", path)
        return None
    for column in ("dia", "fecha_muestra"):
        if column in frame:
            frame[column] = pd.to_datetime(frame[column])
    return frame


def read_trace(client: str, week: op.Week, root=None) -> dict:
    """verificacion_fuentes.json of the week ({} when absent)."""
    try:
        return json.loads(_path(client, week, TRACE_FILE, root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def has_evidence(client: str, week: op.Week, root=None) -> bool:
    return _path(client, week, f"{SIGNALS_TABLE}.parquet", root).is_file()


# ------------------------------------------------------------------------------------------------
# One cause of one unit
# ------------------------------------------------------------------------------------------------

@dataclass
class SignalEvidence:
    signal: str
    label: str
    direction: str                  # alto | bajo: the abnormal side
    unit_of_measure: str
    value: Optional[float]          # the unit's median in the week
    fleet_value: Optional[float]
    percentile: Optional[float]
    r_iv: Optional[float]           # oriented correlation with the IV: > 0 the IV drops as the signal worsens
    days_r: int
    abnormal: bool
    threshold: Optional[float]      # the week's value the unit must cross to be abnormal (percentile and 3 %,
                                    # or, against its own history, its base +- the catalog's minimum change)
    condition: str                  # OP-PE's technical description (kept for traceability, not shown)
    group: str                      # plena | oper | pot | pasadas: how the signal was measured
    daily: pd.DataFrame             # dia, valor, n, cuenta, flota_p10..p90, flota_n, referencia, fuente
    own_history: bool = False       # compared with the unit's own 3 months before (rules 0.3), not the fleet
    base_value: Optional[float] = None   # the unit's median over those 3 months


@dataclass
class OilEvidence:
    component: str
    element: str
    samples: pd.DataFrame           # fecha_muestra, numero_muestra, valor, nivel_limite, valor_limite, sentido, cuenta
    fleet_median: Optional[float]
    percentile: Optional[float]
    breaches: int


@dataclass
class CauseEvidence:
    client: str
    week: op.Week
    unit: str
    hypothesis: str
    row: dict                                   # the verificacion row (causa, veredicto, nota...)
    window: Tuple[pd.Timestamp, pd.Timestamp]
    signals: List[SignalEvidence] = field(default_factory=list)
    iv: pd.DataFrame = field(default_factory=pd.DataFrame)      # dia, iv_rel_p50, pasadas, cuenta
    oil: List[OilEvidence] = field(default_factory=list)
    checked: pd.DataFrame = field(default_factory=pd.DataFrame)  # Sin causa mecánica: causa, veredicto of the rest
    sources: List[str] = field(default_factory=list)            # files the rows came from
    rules_version: str = ""
    published: bool = True                      # False: the week has no evidence tables yet

    @property
    def empty(self) -> bool:
        return not self.signals and not self.oil and self.checked.empty

    @property
    def no_mechanical_cause(self) -> bool:
        return self.hypothesis == op.NO_MECHANICAL_CAUSE


def _num(value) -> Optional[float]:
    value = pd.to_numeric(value, errors="coerce")
    return None if pd.isna(value) else float(value)


def _threshold(row) -> Optional[float]:
    """Both conditions must hold (percentile and 3 % from the fleet median): the stricter line decides."""
    values = [v for v in (_num(row.get("umbral_pct")), _num(row.get("umbral_desvio"))) if v is not None]
    if not values:
        return None
    return min(values) if row.get("direccion") == "bajo" else max(values)


def _checked_causes(verificacion: pd.DataFrame, unit: str) -> pd.DataFrame:
    """The engine causes behind "Sin causa mecánica": each with its verdict, strongest first."""
    rows = verificacion[(verificacion["unidad"] == unit) & (verificacion["hipotesis"] != op.NO_MECHANICAL_CAUSE)]
    order = {v: i for i, v in enumerate(op.VERDICTS)}
    rows = rows.assign(_orden=rows["veredicto"].map(order).fillna(len(order)))
    rows = rows.sort_values(["_orden", "causa"], kind="stable")
    return rows[["hipotesis", "causa", "veredicto", "telemetria", "aceite"]].reset_index(drop=True)


def cause_evidence(data: op.WeekData, unit: Optional[str], hypothesis: Optional[str],
                   root=None) -> Optional[CauseEvidence]:
    """Everything the back of the card draws for one cause of one unit; None when the week has no
    verification or the unit no such hypothesis."""
    if data is None or data.verificacion is None or not unit or not hypothesis:
        return None
    match = data.verificacion[(data.verificacion["unidad"] == unit) & (data.verificacion["hipotesis"] == hypothesis)]
    if match.empty:
        return None
    client, week = data.client, data.week
    row = match.iloc[0].to_dict()
    evidence = CauseEvidence(client=client, week=week, unit=unit, hypothesis=hypothesis, row=row, window=window(week),
                             rules_version=str(row.get("reglas_version") or ""),
                             published=has_evidence(client, week, root))
    sources = set()
    if evidence.no_mechanical_cause:
        evidence.checked = _checked_causes(data.verificacion, unit)
        evidence.published = True               # it comes from the verdicts themselves
        return evidence

    signals = op.load_table(client, week, "verificacion_senales", root=root)
    if signals is not None and not signals.empty:
        signals = signals[(signals["unidad"] == unit) & (signals["hipotesis"] == hypothesis)]
    names = list(signals["senal"]) if signals is not None and not signals.empty else []
    # The IV is drawn under the signals: a cause without telemetry (oil, thermocouples) does not read it.
    daily = read_unit(client, week, SIGNALS_TABLE, unit, root, senal=[*names, IV]) if names else None
    if daily is not None and not daily.empty:
        sources |= set(daily["fuente"].dropna())
        iv = daily[daily["senal"] == IV]
        evidence.iv = iv.rename(columns={"valor": "iv_rel_p50", "n": "pasadas"})[
            ["dia", "iv_rel_p50", "pasadas", "cuenta"]].sort_values("dia").reset_index(drop=True)
    for _, s in (signals.iterrows() if names else []):
        series = daily[daily["senal"] == s["senal"]].sort_values("dia").reset_index(drop=True) \
            if daily is not None and not daily.empty else pd.DataFrame()
        evidence.signals.append(SignalEvidence(
            signal=s["senal"], label=signal_label(s["senal"]), direction=str(s.get("direccion") or ""),
            unit_of_measure=str(s.get("unidad_medida") or ""), value=_num(s.get("valor_unidad")),
            fleet_value=_num(s.get("mediana_flota")), percentile=_num(s.get("pct_semana")),
            r_iv=_num(s.get("r_iv")), days_r=int(_num(s.get("dias_r")) or 0),
            abnormal=bool(s.get("anormal")) if pd.notna(s.get("anormal")) else False,
            threshold=_threshold(s), condition=str(s.get("condicion") or ""), group=str(s.get("grupo") or ""),
            daily=series, own_history=s.get("referencia") == "propia", base_value=_num(s.get("valor_base")),
        ))

    oil_rows = op.load_table(client, week, "verificacion_aceite", root=root)
    if oil_rows is not None and not oil_rows.empty:
        oil_rows = oil_rows[(oil_rows["unidad"] == unit) & (oil_rows["hipotesis"] == hypothesis)]
    if oil_rows is not None and not oil_rows.empty:
        samples = read_unit(client, week, OIL_TABLE, unit, root, elemento=list(oil_rows["elemento"].unique()))
        for _, o in oil_rows.iterrows():
            mine = pd.DataFrame() if samples is None else samples[
                (samples["componente"] == o["componente"]) & (samples["elemento"] == o["elemento"])]
            if mine.empty:
                continue
            sources |= set(mine["fuente"].dropna())
            evidence.oil.append(OilEvidence(
                component=str(o["componente"]), element=str(o["elemento"]),
                samples=mine.sort_values("fecha_muestra").reset_index(drop=True),
                fleet_median=_num(o.get("mediana_flota")), percentile=_num(o.get("pct")),
                breaches=int(_num(o.get("n_fuera_limite")) or 0),
            ))

    evidence.sources = sorted(sources)
    return evidence

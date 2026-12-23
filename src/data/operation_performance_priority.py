"""Which trucks to review first (Operación y rendimiento > Flota): the signals the page's own cards show, one row per truck.

The signals are grouped in areas, because several of one area tell the same story (the week's index, the whole period and
the slow links are all speed). A truck goes first by how many areas it fails in, then by how many of them have a strong
signal, then by its relative speed index. Each signal keeps the threshold of its card; the ones only used here are provisional, to be
validated with Operaciones.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd

from src.data import operation_performance as op
from src.data import operation_performance_gps as gd

AREAS = ("velocidad", "motor", "consumo", "carga", "frenos")
OVERLOAD_SHARE = 0.20       # share of trips over 110 % of the target: twice what the 10/10/20 rule allows
SLOW_LINKS_MARGIN = 0.10    # share of links it is slow on, over its model's: the orange of the unit's GPS sheet
MANY_AREAS = 2              # areas from which a truck is among the first to review


@dataclass(frozen=True)
class Signal:
    """One thing out of line: its key (the text's), the figures the text needs and whether it is a strong one."""

    key: str
    values: dict
    strong: bool = True


@dataclass
class Priority:
    unit: str
    fleet: str
    iv_rel: Optional[float]
    areas: Dict[str, List[Signal]] = field(default_factory=dict)

    @property
    def strong_areas(self) -> int:
        return sum(any(s.strong for s in signals) for signals in self.areas.values())


def _by_unit(frame: Optional[pd.DataFrame]) -> Dict[str, pd.Series]:
    return {} if frame is None or frame.empty else {str(r["unidad"]): r for _, r in frame.iterrows()}


def _speed(row, view, sheet) -> List[Signal]:
    out = []
    if row["decision"] == op.REVISAR:
        out.append(Signal("week", {"iv": float(row["iv_rel_p50"])}))
    if view is not None and view["estado"] in (gd.CONFIRMED, gd.TO_CONFIRM):
        confirmed = view["estado"] == gd.CONFIRMED
        out.append(Signal("period" if confirmed else "period_open", {}, confirmed))
    if sheet and sheet["links"] and sheet["slow_fleet"] is not None:
        share = sheet["slow_links"] / sheet["links"]
        if share >= sheet["slow_fleet"] + SLOW_LINKS_MARGIN:
            out.append(Signal("links", {"share": share}))
    return out


def _engine(verdicts: Optional[pd.DataFrame], unit: str) -> List[Signal]:
    if verdicts is None or verdicts.empty:
        return []
    mine = verdicts[verdicts["unidad"] == unit]
    causes = mine[mine["veredicto"].isin([op.CONFIRMADA, op.APOYADA])]
    oil = mine[mine["veredicto"] == op.HALLAZGO_ACEITE]
    return ([Signal("cause", {"cause": r["causa"], "verdict": r["veredicto"]}) for _, r in causes.iterrows()]
            + [Signal("oil", {"cause": r["causa"]}, False) for _, r in oil.iterrows()])


def _trends(gps) -> Dict[str, List[Signal]]:
    out: Dict[str, List[Signal]] = {}
    for signal, summary in gd.trend_overview(gps).items():
        for _, r in summary[summary["estado"] == gd.FLAGGED].iterrows():
            out.setdefault(str(r["unidad"]), []).append(Signal(f"trend.{signal}", {"days": int(r["dias_alto"])}))
    return out


def available_areas(data: op.WeekData, gps: Optional[gd.GpsData]) -> List[str]:
    """The areas the client has data for: Capstone has no onboard weighing nor slip or brake signals."""
    has = {"velocidad": True, "motor": gd.present(data.verificacion), "consumo": gps is not None and gd.present(gps.consumo_camion),
           "carga": not gd.weighed_trips(gps).empty, "frenos": gps is not None and gd.present(gps.tendencias)}
    return [a for a in AREAS if has[a]]


def priorities(data: Optional[op.WeekData], gps: Optional[gd.GpsData], target: Optional[float] = None) -> List[Priority]:
    """The trucks of the week (already restricted to its fleet) with something out of line, the first to review first."""
    if data is None or data.camiones is None or data.camiones.empty:
        return []
    views = _by_unit(gps.vista_camion if gps is not None else None)
    fuel = _by_unit(gd.fuel_table(gps))
    loads = gd.load_by_unit(gd.weighed_trips(gps), target)
    trends = _trends(gps)
    out = []
    for _, row in data.camiones.iterrows():
        unit = str(row["unidad"])
        ratio = fuel[unit].get("l_km_rel") if unit in fuel else None
        load = loads.get(unit)
        areas = {
            "velocidad": _speed(row, views.get(unit), gd.unit_sheet(gps, unit)),
            "motor": _engine(data.verificacion, unit),
            "consumo": [Signal("fuel", {"diff": 100 * (float(ratio) - 1)})] if gd.fuel_class(ratio) in gd.HIGH_FUEL else [],
            "carga": [Signal("load", {"share": load["sobre110"]})] if load and load["sobre110"] >= OVERLOAD_SHARE else [],
            "frenos": trends.get(unit, []),
        }
        areas = {k: v for k, v in areas.items() if v}
        if areas:
            iv = row.get("iv_rel_p50")
            out.append(Priority(unit, str(row.get("flota") or ""), None if pd.isna(iv) else float(iv), areas))
    order = {u: i for i, u in enumerate(op.sort_units([p.unit for p in out]))}
    return sorted(out, key=lambda p: (-len(p.areas), -p.strong_areas, p.iv_rel if p.iv_rel is not None else 9, order[p.unit]))

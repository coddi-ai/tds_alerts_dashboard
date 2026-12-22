"""What the Evaluación IA screens show, computed from a frozen example and from the evaluation files (no Dash in here).

* ``table_groups``   the "Valores de la muestra por grupo de ensayo" table: Actual, Anterior, Marginal, Condenatorio and Estado per essay,
                     grouped by essay group, with the lower limits where an essay has them.
* ``chart_series``   the trend of one essay up to the sample date, with the limits of the sample.
* ``summarize``      the Resumen tab: KPIs, grade distribution and the per-group table over the RESOLVED reports of the round.

The example already carries the limits the oil report applied to the sample (component and oil-hour range) and the samples of the default
trend window; nothing here reads the live oil data, so a later pipeline run cannot change what an evaluator saw.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

import pandas as pd

from src.campbell_ai.oil_limits import OIL_GROUP_ORDER, classify_four_limit
from src.data import ai_evaluation_store as store
from src.data.oil_limits_lookup import fold

# Estado of an essay value against its limits (the oil report's five tiers).
ESTADO_NORMAL = "normal"
ESTADO_MARGINAL = "marginal"
ESTADO_CONDENATORIO = "condenatorio"
ESTADO_MARGINAL_LOW = "marginal_low"
ESTADO_CONDENATORIO_LOW = "condenatorio_low"

_ESTADO_BY_TIER = {
    "Normal": ESTADO_NORMAL,
    "Superior Marginal": ESTADO_MARGINAL,
    "Superior Condenatorio": ESTADO_CONDENATORIO,
    "Inferior Marginal": ESTADO_MARGINAL_LOW,
    "Inferior Condenatorio": ESTADO_CONDENATORIO_LOW,
}

SORT_ESTADO = {ESTADO_CONDENATORIO: 0, ESTADO_CONDENATORIO_LOW: 0, ESTADO_MARGINAL: 1, ESTADO_MARGINAL_LOW: 1, ESTADO_NORMAL: 2}


# --------------------------------------------------------------------------- numbers


def number_text(value: Any, decimals: int = 2, *, decimal_comma: bool = True, fixed: bool = False) -> str:
    """``12.5`` -> ``"12,5"``, ``3120.0`` -> ``"3120"``, ``None`` -> ``"—"``. Trailing zeros are dropped unless ``fixed`` (a mean
    grade is always ``"5,0"``, never ``"5"``)."""
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "—"
    text = f"{float(value):.{decimals}f}"
    if not fixed and "." in text:
        text = text.rstrip("0").rstrip(".")
        text = text if text not in ("", "-0") else "0"
    return text.replace(".", ",") if decimal_comma else text


# --------------------------------------------------------------------------- groups


def ordered_groups(essay_groups: Dict[str, str]) -> List[str]:
    """The groups of the round in reading order: wear first, then contaminants, additives, physico-chemical, the rest."""
    present = list(dict.fromkeys(essay_groups.values()))
    ranked = [group for group in OIL_GROUP_ORDER if group in present]
    return ranked + sorted(group for group in present if group not in OIL_GROUP_ORDER)


def group_essays(essay_groups: Dict[str, str], group: str) -> List[str]:
    return [essay for essay, name in essay_groups.items() if name == group]


# --------------------------------------------------------------------------- the values table


@dataclass
class EssayRow:
    essay: str
    value: float
    previous: Optional[float] = None
    lic: Optional[float] = None
    lim: Optional[float] = None
    lsm: Optional[float] = None
    lsc: Optional[float] = None
    estado: Optional[str] = None            # None: no limits, so no state
    has_limits: bool = False

    @property
    def has_lower(self) -> bool:
        return self.lic is not None and self.lim is not None

    @property
    def marginal(self) -> tuple:
        """Marginal band as (low, high); ``low`` is None when the essay has no lower limit."""
        return (self.lim if self.has_lower else None, self.lsm)

    @property
    def condenatorio(self) -> tuple:
        return (self.lic if self.has_lower else None, self.lsc)


@dataclass
class GroupTable:
    group: str
    rows: List[EssayRow] = field(default_factory=list)
    without_limits: List[str] = field(default_factory=list)        # essays with a value but no limit: not rows (the oil report omits them)


def estado_of(value: float, band: Dict[str, Any]) -> Optional[str]:
    """Estado of a value against a band, by the oil report's own boundaries; ``None`` when the band cannot classify."""
    if not band or band.get("LSM") is None:
        return None
    lsc = band.get("LSC")
    tier = classify_four_limit(value, band.get("LIC"), band.get("LIM"), band["LSM"], band["LSM"] if lsc is None else lsc)
    return _ESTADO_BY_TIER.get(tier)


def table_groups(example: dict, essay_groups: Dict[str, str]) -> List[GroupTable]:
    """One table per group, in reading order, with the rows the oil report ("Último Ensayo") shows: an essay of the group that has a value
    in the sample AND a limit band for the component and oil-hour range. A value of 0 is a value. Essays with a value but no limit are
    not rows (the report leaves them out); they are listed in ``without_limits`` so the evaluator still knows they exist.

    When the whole sample has no limits (component without a calibration) every essay with a value is a row without state, so the
    evaluator is not left with an empty table.
    """
    values = example.get("values") or {}
    previous = ((example.get("previous") or {}).get("values")) or {}
    limits = (example.get("limits") or {}).get("essays") or {}
    no_limits_at_all = bool(values) and not limits and not (example.get("limits") or {}).get("found", True)
    tables: List[GroupTable] = []
    for group in ordered_groups(essay_groups):
        table = GroupTable(group)
        for essay in group_essays(essay_groups, group):
            if essay not in values:
                continue
            band = limits.get(essay)
            row = EssayRow(essay=essay, value=float(values[essay]), previous=previous.get(essay))
            if band and band.get("LSM") is not None:
                row.lic, row.lim, row.lsm, row.lsc = band.get("LIC"), band.get("LIM"), band.get("LSM"), band.get("LSC")
                row.has_limits = True
                row.estado = estado_of(row.value, band)
                table.rows.append(row)
            elif no_limits_at_all:
                table.rows.append(row)
            else:
                table.without_limits.append(essay)
        if table.rows or table.without_limits:
            tables.append(table)
    return tables


def limits_problem(example: dict) -> Optional[str]:
    """Why the whole sample has no limits (``client`` / ``machine`` / ``component``), or ``None`` when the component has them."""
    limits = example.get("limits") or {}
    return None if limits.get("found", True) else (limits.get("failed") or "component")


# --------------------------------------------------------------------------- the trend charts


def chart_series(example: dict, essay: str) -> dict:
    """``{"dates", "values", "sample_value", "band", "window"}``: the essay's samples in the window, up to the sample date only."""
    history = example.get("history") or {}
    dates, values = [], []
    for item in history.get("samples") or []:
        value = (item.get("values") or {}).get(essay)
        if value is not None and item.get("date"):
            dates.append(item["date"]); values.append(float(value))
    band = ((example.get("limits") or {}).get("essays") or {}).get(essay)
    return {
        "dates": dates, "values": values,
        "sample_value": (example.get("values") or {}).get(essay),
        "band": band if band and band.get("LSM") is not None else None,
        "window": history.get("window") or {},
    }


def chart_groups(example: dict, essay_groups: Dict[str, str]) -> List[str]:
    """The groups of this sample that have something to plot (an essay with a value in the window or in the sample), in reading order."""
    return [group for group in ordered_groups(essay_groups) if chart_essays(example, essay_groups, group)]


def chart_essays(example: dict, essay_groups: Dict[str, str], group: str) -> List[str]:
    """The essays of a group that have a value somewhere in the window."""
    history = (example.get("history") or {}).get("samples") or []
    present = {essay for item in history for essay in (item.get("values") or {})} | set(example.get("values") or {})
    return [essay for essay in group_essays(essay_groups, group) if essay in present]


# --------------------------------------------------------------------------- the list of reports


def filter_master(reports: Sequence[dict], *, status: str, client: Optional[str] = None, machine: Optional[str] = None,
                  component: Optional[str] = None) -> List[dict]:
    """Rows of the master in one status that match the filters, newest sample first (then by key, so the order is stable)."""
    rows = [
        row for row in reports
        if row["status"] == status
        and (not client or row["client"] == client)
        and (not machine or row["machine"] == machine)
        and (not component or fold(row["component"]) == fold(component))
    ]
    rows.sort(key=lambda row: row["report_key"])
    rows.sort(key=lambda row: row.get("sample_date") or "", reverse=True)
    return rows


def filter_options(reports: Sequence[dict], *, client: Optional[str] = None, machine: Optional[str] = None) -> dict:
    """Values of the three filters, each narrowed by the choices above it (client -> machine -> component)."""
    clients = sorted({row["client"] for row in reports})
    in_client = [row for row in reports if not client or row["client"] == client]
    machines = sorted({row["machine"] for row in in_client})
    in_machine = [row for row in in_client if not machine or row["machine"] == machine]
    return {"clients": clients, "machines": machines, "components": component_options(row["component"] for row in in_machine)}


def component_options(names: Iterable[Any]) -> List[str]:
    """The component names to offer, one per component: spellings that differ only in case, accents or spaces ("transmisión",
    "Transmision ") are one component, shown with the spelling that has most reports."""
    spellings: Dict[str, Dict[str, int]] = {}
    for name in names:
        if name is None or str(name).strip() == "":
            continue
        counts = spellings.setdefault(fold(name), {})
        counts[str(name)] = counts.get(str(name), 0) + 1
    return sorted((max(counts, key=lambda spelling: (counts[spelling], spelling)) for counts in spellings.values()), key=fold)


def next_pending_key(ordered_pending: Sequence[str], current: Optional[str]) -> Optional[str]:
    """The report to open after saving ``current``: the next one of the pending list after its position (the list as it was before
    the save), or the first one when it was the last or is not in the list. ``None`` when nothing else is pending."""
    keys = [key for key in ordered_pending if key != current]
    if not keys:
        return None
    if current in ordered_pending:
        position = list(ordered_pending).index(current)
        after = [key for key in ordered_pending[position + 1:] if key != current]
        if after:
            return after[0]
    return keys[0]


# --------------------------------------------------------------------------- Resumen

LABELS = ("sample_condition", "anomaly_type", "tracking_state")
GROUP_BY = ("machine", "component", "machine_component", "client", "anomaly_type", "evaluator")


def evaluation_frame(evaluations: Dict[str, dict], meta: pd.DataFrame) -> pd.DataFrame:
    """One row per RESOLVED report: its example metadata plus the grade, the three labels and the evaluator (the last editor)."""
    if not evaluations or meta.empty:
        return pd.DataFrame(columns=["report_key", "client", "machine", "component", "sample_date", "grade", "sample_condition",
                                     "anomaly_label", "tracking_label", "anomaly_type", "evaluator"])
    rows = []
    by_key = meta.set_index("report_key")
    for key, evaluation in evaluations.items():
        if key not in by_key.index:
            continue
        record = by_key.loc[key]
        graded = evaluation.get("graded_values") or {}
        rows.append({
            "report_key": key,
            "client": record["client"],
            "machine": record["machine_name"],
            "component": record["component_name"],
            "sample_date": pd.Timestamp(record["sample_date"]).normalize(),
            "grade": int(evaluation["ai_comment_grade"]),
            "sample_condition": evaluation.get("sample_condition"),
            "anomaly_label": evaluation.get("anomaly_type"),
            "tracking_label": evaluation.get("tracking_state"),
            "anomaly_type": graded.get("anomalyType") or record.get("anomaly_type"),
            "evaluator": evaluation.get("updated_by"),
        })
    return pd.DataFrame(rows)


@dataclass
class Filters:
    client: Optional[str] = None
    machine: Optional[str] = None
    component: Optional[str] = None
    evaluator: Optional[str] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None


def _apply(frame: pd.DataFrame, filters: Filters, *, evaluator: bool) -> pd.DataFrame:
    if frame.empty:
        return frame
    keep = pd.Series(True, index=frame.index)
    if filters.client:
        keep &= frame["client"] == filters.client
    if filters.machine:
        keep &= frame["machine"] == filters.machine
    if filters.component:
        keep &= frame["component"].map(fold) == fold(filters.component)
    if evaluator and filters.evaluator:
        keep &= frame["evaluator"] == filters.evaluator
    if filters.date_from:
        keep &= frame["sample_date"] >= pd.Timestamp(filters.date_from).normalize()
    if filters.date_to:
        keep &= frame["sample_date"] <= pd.Timestamp(filters.date_to).normalize()
    return frame[keep]


def _bien(series: pd.Series) -> dict:
    """``{"good": n, "applicable": m, "pct": 0-100 or None}``: Bien among the reports that have this label (a missing one is excluded)."""
    applicable = int(series.notna().sum())
    good = int((series == store.GOOD).sum())
    return {"good": good, "applicable": applicable, "pct": None if applicable == 0 else 100.0 * good / applicable}


def _group_key(frame: pd.DataFrame, group_by: str) -> pd.Series:
    if group_by == "machine_component":
        return frame["machine"].astype(str) + " · " + frame["component"].astype(str)
    return frame[group_by].fillna("—").astype(str)


def summarize(evaluations: Dict[str, dict], meta: pd.DataFrame, filters: Optional[Filters] = None, group_by: str = "machine") -> dict:
    """KPIs, grade distribution and per-group rows of the resolved reports under ``filters``.

    ``total`` is how many reports of the round match the client / machine / component / date filters (the evaluator filter cannot narrow
    it: a pending report has no evaluator), so "evaluated of total" stays meaningful under every filter.
    """
    filters = filters or Filters()
    group_by = group_by if group_by in GROUP_BY else "machine"
    universe = meta.rename(columns={"machine_name": "machine", "component_name": "component"})
    total = len(_apply(universe.assign(evaluator=None), filters, evaluator=False))
    frame = _apply(evaluation_frame(evaluations, meta), filters, evaluator=True)
    evaluated = len(frame)
    distribution = {grade: int((frame["grade"] == grade).sum()) if evaluated else 0 for grade in range(store.GRADE_MIN, store.GRADE_MAX + 1)}
    result = {
        "total": total,
        "evaluated": evaluated,
        "evaluated_pct": None if total == 0 else 100.0 * evaluated / total,
        "mean_grade": float(frame["grade"].mean()) if evaluated else None,
        "condition": _bien(frame["sample_condition"]) if evaluated else {"good": 0, "applicable": 0, "pct": None},
        "anomaly": _bien(frame["anomaly_label"]) if evaluated else {"good": 0, "applicable": 0, "pct": None},
        "tracking": _bien(frame["tracking_label"]) if evaluated else {"good": 0, "applicable": 0, "pct": None},
        "distribution": distribution,
        "group_by": group_by,
        "groups": [],
    }
    if evaluated:
        keyed = frame.assign(_group=_group_key(frame, group_by))
        for name, part in keyed.groupby("_group", sort=False):
            result["groups"].append({
                "group": name, "n": len(part), "mean": float(part["grade"].mean()),
                "condition": _bien(part["sample_condition"]), "anomaly": _bien(part["anomaly_label"]), "tracking": _bien(part["tracking_label"]),
            })
        result["groups"].sort(key=lambda item: (-item["n"], item["group"]))
    return result


def summary_options(evaluations: Dict[str, dict], meta: pd.DataFrame) -> dict:
    """Choices of the Resumen filters: every client / machine / component of the round, and the people who have evaluated."""
    return {
        "clients": sorted(meta["client"].unique()) if not meta.empty else [],
        "machines": sorted(meta["machine_name"].unique()) if not meta.empty else [],
        "components": component_options(meta["component_name"]) if not meta.empty else [],
        "evaluators": sorted({str(item.get("updated_by")) for item in evaluations.values() if item.get("updated_by")}),
    }

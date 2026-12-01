"""Predictivo > Evidencia: raw-evidence download (.xlsx) of one unit, for one failure mode or for all of them.

What the file holds is what the charts of Evidencia draw, as numbers and nothing else (no charts, scores,
thresholds, states or analysis text):

  * sheet "Aceite", wide: `Unidad | Fecha de muestra | <assay label>...`, one row per lab sample of the
    window, oldest first. The samples are the ones the oil chart reads (`load_real_oil_samples`, the oil
    golden layer) and the window is the chart's own (`predictive_charts.oil_window`: the last 90 days of the
    unit's samples, stretched to cover its last 3 real samples). An assay not measured in a sample is an empty
    cell. Headers are the on-screen assay labels (they carry their unit: "Hierro (ppm)", "Hollín (%)").
    Values have the two decimals of the "Resumen de variables" table.
  * sheet "Telemetría", long: `Unidad | Fecha | Señal | % tiempo en Alerta | % tiempo en Crítico`, one row per
    day and signal that has data, oldest first and, within a day, in the order the signals appear on screen.
    The values are `signal_daily_status` as delivered (0-100, one decimal) over the chart's window (the last 90
    days of the unit's telemetry, `telemetry_window`). A day without data has no row; it is never filled with 0.

Both sheets are always there, even when one only has its header row. The variables are every oil variable
and telemetry signal the catalog associates with the failure mode (all modes: the union, each once, in the
order of first appearance following the mode selector) - never the "Variables de aceite" filter on screen.

`build_evidence_export` is the one entry point the callbacks use; the other functions are pure so the layout
of the file can be tested without any data.
"""

from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from dashboard.components.predictive_charts import _oil_date_col, oil_window
from dashboard.components.predictive_config import (
    OIL_LABELS,
    TELEMETRY_LABELS,
    get_oil_variables_for_mode,
    get_telemetry_signals_for_mode,
    load_real_oil_samples,
    resolve_failure_modes,
)
from src.charts.signals import SIGNAL_LABELS
from src.data import predictive_v2
from src.i18n import t

TELEMETRY_WINDOW_DAYS = 90
OIL_DECIMALS = 2          # the "Resumen de variables" table's precision
TELEMETRY_DECIMALS = 1
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ALL_MODES_SLUG = "todos-los-modos"


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def slugify(text) -> str:
    """Lower case, no accents, runs of anything that is not a letter or digit as one hyphen:
    "Falla de Lubricación" -> "falla-de-lubricacion", "Blow-by / Desgaste de Anillos" ->
    "blow-by-desgaste-de-anillos"."""
    folded = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")


def evidence_filename(unit, mode_label: Optional[str], day: str) -> str:
    """`evidencia_<unidad>_<modo>_YYYYMMDD.xlsx`; `mode_label` None is the all-modes file
    (`evidencia_ca-30_todos-los-modos_20261201.xlsx`). `day` is an ISO date."""
    mode = slugify(mode_label) if mode_label else ALL_MODES_SLUG
    stamp = str(day).replace("-", "")[:8]
    return f"evidencia_{slugify(unit) or 'unidad'}_{mode or 'modo'}_{stamp}.xlsx"


# ---------------------------------------------------------------------------
# Which variables
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Variables:
    """The oil variables and telemetry signals of the chosen mode(s): each once, in the order of first
    appearance following the order of the modes."""
    oil: Tuple[str, ...] = ()
    signals: Tuple[str, ...] = ()


def _union(groups: Iterable[Iterable[str]]) -> Tuple[str, ...]:
    seen: Dict[str, None] = {}
    for group in groups:
        for item in group or ():
            seen.setdefault(item, None)
    return tuple(seen)


def collect_variables(client: str, component: str, mode_keys: Sequence[str]) -> Variables:
    """Everything the catalog associates with `mode_keys` (a single mode, or every mode of the selector in
    its order for the all-modes file)."""
    return Variables(
        oil=_union(get_oil_variables_for_mode(key, component, client) for key in mode_keys),
        signals=_union(get_telemetry_signals_for_mode(key, component, client) for key in mode_keys),
    )


# ---------------------------------------------------------------------------
# The two sheets, as frames
# ---------------------------------------------------------------------------


def oil_headers(labels: Sequence[str]) -> List[str]:
    return [t("predictive_export.col_unit"), t("predictive_export.col_sample_date"), *labels]


def telemetry_headers() -> List[str]:
    return [t("predictive_export.col_unit"), t("predictive_export.col_date"), t("predictive_export.col_signal"),
            t("predictive_export.col_pct_alert"), t("predictive_export.col_pct_critical")]


def oil_sheet(samples: Optional[pd.DataFrame], unit: str, variables: Sequence[str], labels) -> pd.DataFrame:
    """Wide oil frame: one row per sample of the chart's window, one column per assay of `variables` the
    samples carry (the ones the screen could draw), oldest first. Header-only when there is nothing."""
    if samples is None or samples.empty:
        # no samples: the header still names the assays the file is about
        return pd.DataFrame(columns=oil_headers([labels.get(v, v) for v in variables]))
    date_col = _oil_date_col(samples)
    # sampleNumber breaks the tie between two samples of the same day, so the order is stable
    keys = [date_col] + (["sampleNumber"] if "sampleNumber" in samples.columns else [])
    ordered = samples.sort_values(keys, kind="stable")
    window = oil_window(ordered, date_col)
    assays = [v for v in variables if v in window.columns]
    unit_header, date_header = oil_headers([])
    frame = pd.DataFrame({
        unit_header: [unit] * len(window),
        date_header: pd.to_datetime(window[date_col]).dt.normalize().to_numpy(),
    })
    for var in assays:
        frame[labels.get(var, var)] = pd.to_numeric(window[var], errors="coerce").round(OIL_DECIMALS).to_numpy()
    return frame


def telemetry_window(df_unit_signals: pd.DataFrame) -> pd.DataFrame:
    """The telemetry the signal charts of Evidencia show: the last `TELEMETRY_WINDOW_DAYS` days before the
    unit's latest day of any signal. `df_unit_signals` is one unit's `signal_daily_status` rows."""
    if df_unit_signals is None or df_unit_signals.empty:
        return df_unit_signals
    end = df_unit_signals["Fecha"].max()
    return df_unit_signals[df_unit_signals["Fecha"] >= end - pd.Timedelta(days=TELEMETRY_WINDOW_DAYS)]


def telemetry_sheet(signal_status: Optional[pd.DataFrame], unit: str, signals: Sequence[str], labels) -> pd.DataFrame:
    """Long telemetry frame: one row per day and signal (of `signals`) that has data in the window, sorted
    by date then by the signals' order. Header-only when there is nothing."""
    empty = pd.DataFrame(columns=telemetry_headers())
    if (signal_status is None or signal_status.empty or not signals
            or not {"Unit", "Fecha", "signal_name"}.issubset(signal_status.columns)):
        return empty
    window = telemetry_window(signal_status[signal_status["Unit"] == unit])
    if window is None or window.empty:
        return empty
    order = {signal: i for i, signal in enumerate(signals)}
    rows = window[window["signal_name"].isin(order)].copy()
    for column in ("pct_time_alert", "pct_time_critical"):
        rows[column] = pd.to_numeric(rows[column], errors="coerce") if column in rows.columns else float("nan")
    rows = rows[rows["pct_time_alert"].notna() | rows["pct_time_critical"].notna()]   # no data, no row
    if rows.empty:
        return empty
    rows["_order"] = rows["signal_name"].map(order)
    rows = rows.sort_values(["Fecha", "_order"], kind="stable")
    headers = telemetry_headers()
    return pd.DataFrame({
        headers[0]: [unit] * len(rows),
        headers[1]: pd.to_datetime(rows["Fecha"]).dt.normalize().to_numpy(),
        headers[2]: [labels.get(s, s) for s in rows["signal_name"]],
        headers[3]: rows["pct_time_alert"].round(TELEMETRY_DECIMALS).to_numpy(),
        headers[4]: rows["pct_time_critical"].round(TELEMETRY_DECIMALS).to_numpy(),
    })


# ---------------------------------------------------------------------------
# The workbook
# ---------------------------------------------------------------------------


def _cell(value):
    """A frame value as a cell: NaN / NaT / NA -> empty, timestamps -> dates."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime().date()
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):          # numpy scalar
        value = value.item()
    if isinstance(value, datetime):
        return value.date()
    return value


def _write_sheet(ws, frame: pd.DataFrame, number_formats: Dict[int, str], widths: Dict[int, float]):
    """Header in row 1 (bold, frozen), then the frame's rows. `number_formats` / `widths`: 1-based column."""
    ws.append(list(frame.columns))
    for row in frame.itertuples(index=False, name=None):
        ws.append([_cell(v) for v in row])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws.freeze_panes = "A2"
    for index, header in enumerate(frame.columns, start=1):
        letter = get_column_letter(index)
        ws.column_dimensions[letter].width = widths.get(index, max(12.0, min(len(str(header)) + 4, 36)))
        fmt = number_formats.get(index)
        if fmt:
            for cell in ws[letter][1:]:
                cell.number_format = fmt


def build_workbook(oil: pd.DataFrame, telemetry: pd.DataFrame) -> bytes:
    """The .xlsx with exactly two sheets, "Aceite" then "Telemetría", header on row 1 of each, frozen."""
    wb = Workbook()
    ws_oil = wb.active
    ws_oil.title = t("predictive_export.sheet_oil")
    _write_sheet(
        ws_oil, oil,
        number_formats={2: "yyyy-mm-dd", **{i: "0.00" for i in range(3, len(oil.columns) + 1)}},
        widths={1: 12.0, 2: 17.0},
    )
    ws_tel = wb.create_sheet(t("predictive_export.sheet_telemetry"))
    _write_sheet(
        ws_tel, telemetry,
        number_formats={2: "yyyy-mm-dd", 4: "0.0", 5: "0.0"},
        widths={1: 12.0, 2: 13.0, 3: 38.0, 4: 22.0, 5: 22.0},
    )
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _labels(client: str):
    """The on-screen assay and signal labels of `client` (Evidencia's own resolution)."""
    key = (client or "cda").lower()
    return (OIL_LABELS.get(key, OIL_LABELS["cda"]),
            {**SIGNAL_LABELS, **TELEMETRY_LABELS.get(key, TELEMETRY_LABELS["cda"])})


class UnknownMode(ValueError):
    """The requested failure mode is not one of the component's modes."""


def build_evidence_export(client: str, component: str, unit: str, mode_key: Optional[str], day: str) -> Tuple[bytes, str]:
    """(.xlsx bytes, file name) of `unit`'s raw evidence for `mode_key`, or for every mode when it is None.
    `day` (ISO) stamps the file name."""
    modes = resolve_failure_modes(component, client)
    if mode_key is not None and mode_key not in modes:
        raise UnknownMode(mode_key)
    variables = collect_variables(client, component, [mode_key] if mode_key else list(modes))
    oil_labels, telemetry_labels = _labels(client)

    oil = oil_sheet(load_real_oil_samples(client, component, unit) if variables.oil else None,
                    unit, variables.oil, oil_labels)
    layout = predictive_v2.discover_predictive_layout(client) if client else {}
    has_signals = bool(layout.get(component)) and layout[component].signal_daily_status
    signals = (predictive_v2.load_signal_daily_status(client, component)
               if variables.signals and has_signals else None)
    telemetry = telemetry_sheet(signals, unit, variables.signals, telemetry_labels)
    return build_workbook(oil, telemetry), evidence_filename(unit, modes[mode_key] if mode_key else None, day)

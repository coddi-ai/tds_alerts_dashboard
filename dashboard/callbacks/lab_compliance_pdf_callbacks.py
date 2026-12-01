"""Cumplimiento de Laboratorio > "Descargar PDF".

`build_lab_compliance` turns the tab's filters (client + date range of the report date) into the PDF model
using the SAME pieces the tab is built with: the cached classified frame and the durations
(`_load_compliance_data`), the shared period rule (`resolve_lab_period` / `filter_lab_period`), the shared
transit / lab split rule, the KPI averages computed as the tab computes them, the weekly grouping and the
unit ranking from `src/data/lab_kpis.py` (`weekly_averages`, `unit_averages`: the same functions the tab's
charts call) and the client's compliance threshold from the settings. Nothing is recomputed on its own.
`generate_lab_compliance_pdf` renders it; the callbacks at the bottom wire the button (enabled only while the
tab shows data, loading state, error message).
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

import dash_bootstrap_components as dbc
import pandas as pd
from dash import Input, Output, State, dcc
from dash.exceptions import PreventUpdate

from config.settings import get_settings
from dashboard.callbacks.lab_compliance_callbacks import _load_compliance_data
from dashboard.callbacks.oil_report_pdf_callbacks import _today_iso
from dashboard.components.lab_compliance_pdf import LabCompliancePdf, LabUnit, LabWeek, render_lab_compliance_pdf
from dashboard.components.pdf_common import PdfLogos, resolve_logos
from src.data.lab_kpis import (
    filter_lab_period,
    has_positive_lab_time,
    resolve_lab_period,
    unit_averages,
    weekly_averages,
)
from src.i18n import t
from src.utils.logger import get_logger

logger = get_logger(__name__)

# The tab's own ids (tab_lab_compliance.py / lab_compliance_callbacks.py).
BUTTON = "lab-pdf-button"
LOADING = "lab-pdf-loading"
FEEDBACK = "lab-pdf-feedback"
DOWNLOAD = "lab-pdf-download"
TOTAL_SAMPLES = "lab-kpi-total-samples"           # "—" until the tab has data, then the number of samples in range
DATE_RANGE = "lab-compliance-date-range"


class NothingToExport(Exception):
    """The client / period leave no published report, so there is nothing to print."""


def pdf_filename(start: str, end: str) -> str:
    """`Cumplimiento-laboratorio_{YYYY-MM-DD}_{YYYY-MM-DD}.pdf` (start and end of the range)."""
    return f"Cumplimiento-laboratorio_{start}_{end}.pdf"


def can_export(total_text) -> bool:
    """The download exists only while the tab shows data: its sample counter holds a number above zero."""
    text = str(total_text or "").strip()
    return bool(re.fullmatch(r"\d+", text)) and int(text) > 0


def _number(value) -> Optional[float]:
    return None if value is None or pd.isna(value) else float(value)


def build_lab_compliance(client, start_date, end_date, *, logos: Optional[PdfLogos] = None,
                         generated_on: Optional[str] = None, threshold: Optional[float] = None) -> LabCompliancePdf:
    """The PDF model for this client and date range. Raises `NothingToExport` with no report in the period."""
    if not client:
        raise NothingToExport("no client")
    frame = _load_compliance_data(client)
    if frame.empty:
        raise NothingToExport("no data")
    period = resolve_lab_period(frame, start_date, end_date)             # the tab's own period rule
    scoped = filter_lab_period(frame, period)
    if scoped.empty:
        raise NothingToExport("no reports in the period")

    split = has_positive_lab_time(scoped)
    # The KPI averages exactly as the tab computes them (`.dropna().mean()` of the column).
    if split:
        transit_avg, lab_avg = scoped["transit_time"].dropna().mean(), scoped["lab_time"].dropna().mean()
    else:
        transit_avg, lab_avg = scoped["diagnostic_time"].dropna().mean(), None

    weekly = weekly_averages(scoped, split)
    if split:
        weeks = tuple(LabWeek(row.week.date(), _number(row.transit), _number(row.lab)) for row in weekly.itertuples())
    else:
        weeks = tuple(LabWeek(row.week.date(), _number(row.diagnostic)) for row in weekly.itertuples())
    by_unit, total_units = unit_averages(scoped, split)

    return LabCompliancePdf(
        client=str(client).upper(),
        start=period.start.date().isoformat() if period.start is not None else scoped["reportDate"].min().date().isoformat(),
        end=period.end.date().isoformat() if period.end is not None else scoped["reportDate"].max().date().isoformat(),
        samples=int(len(scoped)),
        split=split,
        transit_avg=_number(transit_avg),
        lab_avg=_number(lab_avg),
        threshold=float(threshold if threshold is not None else get_settings().get_lab_compliance_threshold_days(client)),
        weeks=weeks,
        units=tuple(LabUnit(str(unit), float(days)) for unit, days in by_unit.items()),
        units_total=total_units,
        generated_on=generated_on or _today_iso(),
        logos=logos if logos is not None else resolve_logos(client),
    )


def generate_lab_compliance_pdf(client, start_date, end_date) -> Tuple[bytes, str]:
    """(PDF bytes, suggested file name) for the current client and range."""
    model = build_lab_compliance(client, start_date, end_date)
    return render_lab_compliance_pdf(model), pdf_filename(model.start, model.end)


# ---------------------------------------------------------------------------
# Dash wiring
# ---------------------------------------------------------------------------


def register_lab_compliance_pdf_callbacks(app):
    @app.callback(
        Output(BUTTON, "disabled"),
        Input(TOTAL_SAMPLES, "children", allow_optional=True),
    )
    def toggle_button(total_text):
        """The download exists only while the tab shows data."""
        return not can_export(total_text)

    @app.callback(
        [Output(DOWNLOAD, "data"), Output(FEEDBACK, "children")],
        Input(BUTTON, "n_clicks"),
        [State("client-selector", "value", allow_optional=True),
         State(DATE_RANGE, "start_date", allow_optional=True),
         State(DATE_RANGE, "end_date", allow_optional=True)],
        running=[
            (Output(BUTTON, "disabled"), True, False),
            (Output(LOADING, "style"), {"display": "inline-flex", "alignItems": "center"}, {"display": "none"}),
        ],
        prevent_initial_call=True,
    )
    def download_pdf(n_clicks, client, start_date, end_date):
        return download_response(n_clicks, client, start_date, end_date)


def download_response(n_clicks, client, start_date, end_date):
    """`(download, feedback)` of a click: the PDF of what the tab shows; on failure the file is not sent and an error
    message takes its place."""
    if not n_clicks:
        raise PreventUpdate
    try:
        pdf, filename = generate_lab_compliance_pdf(client, start_date, end_date)
    except NothingToExport:
        return None, _error(t("tab_lab_compliance.error_pdf"))
    except Exception:
        logger.exception("Could not generate the laboratory compliance PDF: client=%s range=%s..%s",
                         client, start_date, end_date)
        return None, _error(t("tab_lab_compliance.error_pdf"))
    return dcc.send_bytes(pdf, filename, type="application/pdf"), None


def _error(message: str):
    # dbc.Alert renders role="alert" itself, so a screen reader announces the failure.
    return dbc.Alert(message, color="danger", className="py-2 mb-2 small")

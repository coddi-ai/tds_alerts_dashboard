"""Resumen de Máquinas > "Descargar resumen en PDF".

`build_fleet_summary` turns the page's filters (Sitio / Área, Flota, Estado, Componentes) into the PDF
model by calling the SAME `build_fleet_matrix_data` the table on screen is built with (and its own
`sort_matrix_rows` for the sort the user applied), so the cells, the days, the machine statuses, the row
order, the component order and the split into individual columns / "Otros componentes" are the dashboard's
own. Nothing about a status is recomputed here. `generate_fleet_summary_pdf` renders it; the callbacks at
the bottom wire the button (enabled only while the table has machines and a component is selected, loading
state, error message).
"""

from __future__ import annotations

import re
from typing import Iterable, Optional, Tuple

import dash_bootstrap_components as dbc
import pandas as pd
from dash import Input, Output, State, dcc
from dash.exceptions import PreventUpdate

from config.settings import get_settings
from dashboard.callbacks.oil_report_pdf_callbacks import _display_name, _today_iso
from dashboard.components.fleet_summary_pdf import (
    FleetCell,
    FleetSummaryPdf,
    FleetUnit,
    STATUSES,
    canonical,
    fleet_title,
    render_fleet_summary_pdf,
    status_label,
)
from dashboard.components.labels import display_component_name
from dashboard.components.oil_fleet_matrix import STATUS_COL, UNIT_COL, build_fleet_matrix_data, sort_matrix_rows
from dashboard.components.oil_table import DESC
from dashboard.components.pdf_common import PdfLogos, resolve_logos
from src.i18n import t
from src.utils.logger import get_logger

logger = get_logger(__name__)

# The page's own ids (tab_machines.py / machines_callbacks.py).
FLEET_DATA = "fleet-data"
BUTTON = "fleet-pdf-button"
LOADING = "fleet-pdf-loading"
FEEDBACK = "fleet-pdf-feedback"
DOWNLOAD = "fleet-pdf-download"
FLEET_VIEW = "fleet-view"                   # the table's sort and page, as the user left them
COMPONENTS = "fleet-component-columns-selector"


class NothingToExport(Exception):
    """The filters leave no machine, so there is no summary to print."""


def pdf_filename(title: str, day: str) -> str:
    """`Resumen-flota_{machine_name}_{YYYY-MM-DD}.pdf`: Resumen-flota_Rock-Drilling-Machine_2026-11-30.pdf.
    `title` is the PDF's title (the fleet name, or "Todas las flotas")."""
    name = re.sub(r"[^\w\-]+", "-", str(title).strip(), flags=re.UNICODE).strip("-") or "flota"
    return f"Resumen-flota_{name}_{day}.pdf"


def _status_filter_text(statuses: Optional[Iterable[str]]) -> str:
    picked = {canonical(s) for s in (statuses or [])} - {None}
    if not picked:
        return t("fleet_pdf.all_states")
    return " · ".join(status_label(s) for s in STATUSES if s in picked)


def has_machines(data: Optional[dict]) -> bool:
    """True when the stored matrix has at least one machine (no empty-state message, at least one row)."""
    return bool(data) and not data.get("message") and bool(data.get("rows"))


def can_export(data: Optional[dict], selected_components) -> bool:
    """The download needs at least one machine in the table and at least one component selected."""
    return has_machines(data) and bool(selected_components)


def order_text(sort: Optional[dict]) -> str:
    """How the rows are ordered, for the note: the default (machine status, then unit) or the sort applied."""
    if not sort or not sort.get("col"):
        return t("fleet_pdf.order_default")
    col, descending = sort["col"], sort.get("dir") == DESC
    if col == UNIT_COL:
        column = t("alerts_general.filter_unit")
        direction = t("fleet_pdf.order_za" if descending else "fleet_pdf.order_az")
    else:
        column = t("machines_callbacks.estado_maquina") if col == STATUS_COL else display_component_name(col)
        direction = t("fleet_pdf.order_worst" if descending else "fleet_pdf.order_best")
    return t("fleet_pdf.order_sorted", column=column, direction=direction)


def build_fleet_summary(client, site, fleet, statuses, selected_components, view: Optional[dict] = None, *,
                        today=None, stale_days: Optional[int] = None, logos: Optional[PdfLogos] = None,
                        generated_on: Optional[str] = None) -> FleetSummaryPdf:
    """The PDF model for these filters and this sort. Raises `NothingToExport` when no machine passes them
    or no component is selected."""
    if not selected_components:
        raise NothingToExport("no component selected")
    data = build_fleet_matrix_data(client, site, fleet, statuses, selected_components, today=today)
    if not has_machines(data):
        raise NothingToExport(data.get("message") if data else "no data")
    sort = (view or {}).get("sort")

    reference = pd.Timestamp.now().normalize() if today is None else pd.Timestamp(today).normalize()
    rows = sort_matrix_rows(data["rows"], sort)                                    # all pages, the sort on screen
    units = [
        FleetUnit(
            unit=str(row["id"]),
            status=canonical(row["machine_status"]) or str(row["machine_status"] or ""),
            cells={key: FleetCell(canonical(cell["s"]) or str(cell["s"]), int(cell["d"]))
                   for key, cell in row["cells"].items() if cell},
        )
        for row in rows
    ]
    return FleetSummaryPdf(
        fleet_title=fleet_title(_display_name(fleet) if fleet else None),
        client=str(client or "").upper(),
        site_text=str(site) if site else t("fleet_pdf.all_sites"),
        status_text=_status_filter_text(statuses),
        data_date=reference.strftime("%Y-%m-%d"),
        generated_on=generated_on or _today_iso(),
        components=[(key, display_component_name(key)) for key in data["columns"]],
        grouped=[(key, display_component_name(key)) for key in data.get("grouped") or []],
        units=units,
        order_text=order_text(sort),
        stale_days=int(stale_days if stale_days is not None else get_settings().fleet_summary_stale_days),
        logos=logos if logos is not None else resolve_logos(client),
    )


def generate_fleet_summary_pdf(client, site, fleet, statuses, selected_components,
                               view: Optional[dict] = None) -> Tuple[bytes, str]:
    """(PDF bytes, suggested file name) for the current filters and sort."""
    model = build_fleet_summary(client, site, fleet, statuses, selected_components, view)
    return render_fleet_summary_pdf(model), pdf_filename(model.fleet_title, model.data_date)


# ---------------------------------------------------------------------------
# Dash wiring
# ---------------------------------------------------------------------------


def register_fleet_summary_pdf_callbacks(app):
    @app.callback(
        Output(BUTTON, "disabled"),
        [Input(FLEET_DATA, "data", allow_optional=True),
         Input(COMPONENTS, "value", allow_optional=True)],
    )
    def toggle_button(data, selected_components):
        """The download exists only while the table has a machine and a component is selected."""
        return not can_export(data, selected_components)

    @app.callback(
        [Output(DOWNLOAD, "data"), Output(FEEDBACK, "children")],
        Input(BUTTON, "n_clicks"),
        [State("client-selector", "value", allow_optional=True),
         State("fleet-site-filter", "value", allow_optional=True),
         State("fleet-machine-type-filter", "value", allow_optional=True),
         State("fleet-status-filter", "value", allow_optional=True),
         State(COMPONENTS, "value", allow_optional=True),
         State(FLEET_VIEW, "data", allow_optional=True)],
        running=[
            (Output(BUTTON, "disabled"), True, False),
            (Output(LOADING, "style"), {"display": "inline-flex", "alignItems": "center"}, {"display": "none"}),
        ],
        prevent_initial_call=True,
    )
    def download_summary(n_clicks, client, site, fleet, statuses, components, view):
        """Generate the PDF of what the table shows and hand it to the browser; on failure say so."""
        if not n_clicks:
            raise PreventUpdate
        try:
            pdf, filename = generate_fleet_summary_pdf(client, site, fleet, statuses, components, view)
        except NothingToExport:
            return None, _error(t("tab_machines.error_resumen_pdf"))
        except Exception:
            logger.exception("Could not generate the fleet summary PDF: client=%s site=%s fleet=%s statuses=%s",
                             client, site, fleet, statuses)
            return None, _error(t("tab_machines.error_resumen_pdf"))
        return dcc.send_bytes(pdf, filename, type="application/pdf"), None


def _error(message: str):
    # dbc.Alert renders role="alert" itself, so a screen reader announces the failure.
    return dbc.Alert(message, color="danger", className="py-2 mb-2 small")

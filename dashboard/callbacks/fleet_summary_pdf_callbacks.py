"""Resumen de Máquinas > "Descargar resumen en PDF".

`build_fleet_summary` turns the page's state (Sitio / Área, Flota, Unidades, Componentes, and the table's
sort and "Otros componentes" toggle) into the PDF model by calling the SAME `build_fleet_matrix_data` the table
on screen is built with (and its own `sort_matrix_rows` for the sort the user applied), so the cells, the days,
the machine statuses, the row order, the component order and the split into individual columns / "Otros
componentes" are the dashboard's own. Nothing about a status is recomputed here. The PDF prints what the
screen shows at the click: the picked units (all pages), the selected components, and "Otros componentes" as
one column or as one column per component, as it is on screen. `generate_fleet_summary_pdf` renders it; the
callbacks at the bottom wire the button (enabled only with a fleet, a unit and a component; the reason when
it is not; the sentence that says what it will print; loading state; error message).
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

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
    canonical,
    fleet_title,
    render_fleet_summary_pdf,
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
UNITS = "fleet-unit-filter"
FLEET = "fleet-machine-type-filter"
BUTTON_WRAP = "fleet-pdf-button-wrap"       # carries the tooltip: a disabled button gets no pointer events
SCOPE = "fleet-pdf-scope"                   # the sentence that says what the PDF will contain


class NothingToExport(Exception):
    """The filters leave no machine, so there is no summary to print."""


def pdf_filename(title: str, day: str) -> str:
    """`Resumen-flota_{machine_name}_{YYYY-MM-DD}.pdf`: Resumen-flota_Rock-Drilling-Machine_2026-11-30.pdf.
    `title` is the PDF's title (the fleet name, or "Todas las flotas")."""
    name = re.sub(r"[^\w\-]+", "-", str(title).strip(), flags=re.UNICODE).strip("-") or "flota"
    return f"Resumen-flota_{name}_{day}.pdf"


def has_machines(data: Optional[dict]) -> bool:
    """True when the stored matrix has at least one machine (no empty-state message, at least one row)."""
    return bool(data) and not data.get("message") and bool(data.get("rows"))


def export_blocker(fleet, data: Optional[dict], selected_components) -> Optional[str]:
    """Why the download is not available: the i18n key of the explanation, or None when it is.
    In this order: no fleet, no unit (the filters return none), no component."""
    if not fleet:
        return "tab_machines.resumen_pdf_sin_flota"
    if not has_machines(data):
        return "tab_machines.resumen_pdf_sin_unidades"
    if not selected_components:
        return "tab_machines.resumen_pdf_sin_componentes"
    return None


def can_export(data: Optional[dict], selected_components) -> bool:
    """The download needs at least one machine in the table and at least one component selected."""
    return has_machines(data) and bool(selected_components)


def scope_text(data: Optional[dict], units, selected_components) -> str:
    """What the PDF will contain, in a sentence: all the fleet's units or the N chosen, and the C components
    selected. M is the units of the fleet (after Sitio / Área), as the stored data counts them."""
    components = len(selected_components or [])
    if units:
        return t("tab_machines.resumen_pdf_alcance_elegidas", n=len(units), c=components)
    data = data or {}
    return t("tab_machines.resumen_pdf_alcance_todas", m=data.get("fleet_units") or len(data.get("rows") or []),
             c=components)


def units_header_text(units, fleet_units: int) -> str:
    """"N de M" for the header when units were picked; empty with no pick (no filter, no item)."""
    return t("fleet_pdf.units_of", n=len(units), m=fleet_units) if units else ""


def order_text(sort: Optional[dict]) -> str:
    """How the rows are ordered, for the note: the sort applied ("Unidad (ascendente)") or, with none, the
    table's own default order (machine status, then unit)."""
    if not sort or not sort.get("col"):
        return t("fleet_pdf.order_default")
    col, descending = sort["col"], sort.get("dir") == DESC
    if col == UNIT_COL:
        column = t("alerts_general.filter_unit")
        direction = t("fleet_pdf.order_desc" if descending else "fleet_pdf.order_asc")
    else:
        column = t("machines_callbacks.estado_maquina") if col == STATUS_COL else display_component_name(col)
        direction = t("fleet_pdf.order_worst" if descending else "fleet_pdf.order_best")
    return t("fleet_pdf.order_sorted", column=column, direction=direction)


def build_fleet_summary(client, site, fleet, units, selected_components, view: Optional[dict] = None, *,
                        today=None, stale_days: Optional[int] = None, logos: Optional[PdfLogos] = None,
                        generated_on: Optional[str] = None) -> FleetSummaryPdf:
    """The PDF model for this screen state: `units` are the ids picked in Unidades (none = every unit of the
    fleet), `view` the table's sort and whether "Otros componentes" is expanded. Raises `NothingToExport` when
    no machine passes the filters or no component is selected."""
    if not selected_components:
        raise NothingToExport("no component selected")
    data = build_fleet_matrix_data(client, site, fleet, units, selected_components, today=today)
    if not has_machines(data):
        raise NothingToExport(data.get("message") if data else "no data")
    sort = (view or {}).get("sort")
    columns, grouped = list(data["columns"]), list(data.get("grouped") or [])
    if grouped and (view or {}).get("expanded"):
        # "Otros componentes" is open on screen: every grouped component is a column of its own (same order as the
        # screen: the individual columns, then the group's) and there is no group column nor detail table
        columns, grouped = columns + grouped, []

    reference = pd.Timestamp.now().normalize() if today is None else pd.Timestamp(today).normalize()
    rows = sort_matrix_rows(data["rows"], sort)                                    # all pages, the sort on screen
    printed = [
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
        units_text=units_header_text(units, int(data.get("fleet_units") or len(data["rows"]))),
        data_date=reference.strftime("%Y-%m-%d"),
        generated_on=generated_on or _today_iso(),
        components=[(key, display_component_name(key)) for key in columns],
        grouped=[(key, display_component_name(key)) for key in grouped],
        units=printed,
        order_text=order_text(sort),
        group_by_status=not sort or not sort.get("col") or sort["col"] == STATUS_COL,
        stale_days=int(stale_days if stale_days is not None else get_settings().fleet_summary_stale_days),
        logos=logos if logos is not None else resolve_logos(client),
    )


def generate_fleet_summary_pdf(client, site, fleet, units, selected_components,
                               view: Optional[dict] = None) -> Tuple[bytes, str]:
    """(PDF bytes, suggested file name) for the current filters, sort and group state."""
    model = build_fleet_summary(client, site, fleet, units, selected_components, view)
    return render_fleet_summary_pdf(model), pdf_filename(model.fleet_title, model.data_date)


# ---------------------------------------------------------------------------
# Dash wiring
# ---------------------------------------------------------------------------


def register_fleet_summary_pdf_callbacks(app):
    @app.callback(
        [Output(BUTTON, "disabled"),
         Output(BUTTON_WRAP, "title"),
         Output(SCOPE, "children")],
        [Input(FLEET_DATA, "data", allow_optional=True),
         Input(FLEET, "value", allow_optional=True),
         Input(UNITS, "value", allow_optional=True),
         Input(COMPONENTS, "value", allow_optional=True)],
    )
    def toggle_button(data, fleet, units, selected_components):
        """The download exists only with a fleet, a machine in the table and a selected component. Disabled, the
        button's wrapper says why; enabled, the sentence beside it says what the PDF will contain."""
        blocker = export_blocker(fleet, data, selected_components)
        if blocker:
            return True, t(blocker), ""
        return False, None, scope_text(data, units, selected_components)

    @app.callback(
        [Output(DOWNLOAD, "data"), Output(FEEDBACK, "children")],
        Input(BUTTON, "n_clicks"),
        [State("client-selector", "value", allow_optional=True),
         State("fleet-site-filter", "value", allow_optional=True),
         State(FLEET, "value", allow_optional=True),
         State(UNITS, "value", allow_optional=True),
         State(COMPONENTS, "value", allow_optional=True),
         State(FLEET_VIEW, "data", allow_optional=True)],
        running=[
            (Output(BUTTON, "disabled"), True, False),
            (Output(LOADING, "style"), {"display": "inline-flex", "alignItems": "center"}, {"display": "none"}),
        ],
        prevent_initial_call=True,
    )
    def download_summary(n_clicks, client, site, fleet, units, components, view):
        """Generate the PDF of what the table shows and hand it to the browser; on failure say so."""
        if not n_clicks:
            raise PreventUpdate
        try:
            pdf, filename = generate_fleet_summary_pdf(client, site, fleet, units, components, view)
        except NothingToExport:
            return None, _error(t("tab_machines.error_resumen_pdf"))
        except Exception:
            logger.exception("Could not generate the fleet summary PDF: client=%s site=%s fleet=%s units=%s",
                             client, site, fleet, units)
            return None, _error(t("tab_machines.error_resumen_pdf"))
        return dcc.send_bytes(pdf, filename, type="application/pdf"), None


def _error(message: str):
    # dbc.Alert renders role="alert" itself, so a screen reader announces the failure.
    return dbc.Alert(message, color="danger", className="py-2 mb-2 small")

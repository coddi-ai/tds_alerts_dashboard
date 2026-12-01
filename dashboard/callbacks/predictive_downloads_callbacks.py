"""Predictivo: the downloads of Resumen and Evidencia and the "Ver reporte" target.

  * `build_fleet_pdf_model` turns the data Resumen reads (the same frames, in the same functions, with the same
    state rules) into the model `predictive_fleet_pdf` draws: the WHOLE fleet, whatever "Unidades visibles"
    selection, sub-tab or "Ordenar por" the screen shows. Nothing is recomputed for the PDF.
  * `register_predictive_downloads_callbacks` wires the PDF button, the two .xlsx buttons (generating state,
    error message, file name) and the helper text of Evidencia.
  * `report_target` decides what "Ver reporte" links to.

Downloads are open to whoever can see the view: no permission of their own. The data goes through the same
loaders (and so the same temporary unit filter) as the screen, so a restricted viewer's file holds only the
units the viewer sees.
"""

from __future__ import annotations

from typing import Optional, Tuple

import dash_bootstrap_components as dbc
import numpy as np
import pandas as pd
from dash import Input, Output, State, dcc
from dash.exceptions import PreventUpdate

from config.settings import get_settings
from dashboard.callbacks.oil_report_pdf_callbacks import _today_iso
from dashboard.components import predictive_downloads_ui as ui
from dashboard.components.predictive_charts import (
    SCATTER_AXIS_FIELDS,
    _axis_range,
    long_view_zone_edges,
    scatter_axis_columns,
)
from dashboard.components.predictive_config import resolve_failure_modes
from dashboard.components.predictive_evidence_export import XLSX_MIME, build_evidence_export, slugify
from dashboard.components.predictive_fleet_pdf import (
    NO_DATA,
    STATES,
    X_STEP_DEFAULT,
    Y_STEP_DEFAULT,
    CurveSeries,
    LongChart,
    PredictiveFleetPdf,
    ScatterChart,
    ScatterPoint,
    UnitRow,
    axis_limit,
    nice_step,
    render_predictive_fleet_pdf,
)
from dashboard.components.predictive_state import normalize_state
from dashboard.components.pdf_common import resolve_logos
from dashboard.report_files import unit_has_report
from dashboard.components.reporting_views import unit_link
from dashboard.tabs import tab_predictive_overview as overview
from src.data.loaders import get_model_run_date
from src.i18n import t
from src.utils.logger import get_logger

logger = get_logger(__name__)

CLIENT_STORE = "predictive-ev-client-store"
COMPONENT_STORE = "predictive-ev-component-store"
UNIT_DROPDOWN = "predictive-ev-unit"

# Clients whose name is an acronym; any other is written as a name ("Capstone").
_ACRONYM_CLIENTS = {"cda", "emin", "enex"}


class NothingToExport(Exception):
    """The client/component has no Predictivo data to put in the report."""


def client_display_name(client: str) -> str:
    key = str(client or "").strip().lower()
    return key.upper() if key in _ACRONYM_CLIENTS else key.title()


def _iso(value) -> str:
    try:
        return pd.Timestamp(value).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return "—"


# ---------------------------------------------------------------------------
# Fleet PDF: the model
# ---------------------------------------------------------------------------


def _scatter_chart(latest: pd.DataFrame, client: str, component: str) -> Optional[ScatterChart]:
    """The Short View's scatter of the whole fleet: the units it can draw, positioned by the axis fields the
    screen uses, with the screen's axis ranges and quadrant thresholds. None when nothing can be drawn."""
    axes = get_settings().get_fleet_scatter_axes(client, component)
    if axes is None:
        return None
    drawable, _universe, _groups = overview._short_view_model(latest, client, component)
    if drawable.empty:
        return None
    x_col, y_col = scatter_axis_columns(axes)
    thresholds = get_settings().get_fleet_scatter_threshold(client, component)
    x_thresh, y_thresh = thresholds if thresholds is not None else (None, None)
    points = tuple(
        ScatterPoint(str(row["Unit"]), float(row[x_col]), float(row[y_col]), normalize_state(row["status"]))
        for _, row in drawable.iterrows()
    )
    return ScatterChart(
        points=points,
        x_range=_axis_range(drawable[x_col].astype(float), x_thresh, 5),
        y_range=_axis_range(drawable[y_col].astype(float), y_thresh, 2),
        x_label=t(SCATTER_AXIS_FIELDS[axes[0]][1]),
        y_label=t(SCATTER_AXIS_FIELDS[axes[1]][1]),
        thresholds=tuple(thresholds) if thresholds is not None else None,
    )


def _long_chart(active: Optional[pd.DataFrame]) -> Optional[LongChart]:
    """The Long View's curves of the whole fleet (one polyline per unit over its active cycle), the axis limits
    on the tick steps of the report and the reference band's zone edges. None when the client has no curve."""
    if active is None or active.empty:
        return None
    df = (active.dropna(subset=["componentHours_filled", "ranking_acumulado_ajustado"])
          .sort_values(["Unit", "Fecha", "componentHours_filled"]))
    if df.empty:
        return None
    x_step = nice_step(float(df["componentHours_filled"].max()), X_STEP_DEFAULT)
    y_step = nice_step(float(df["ranking_acumulado_ajustado"].max()) * 1.06, Y_STEP_DEFAULT)
    x_max = axis_limit(float(df["componentHours_filled"].max()), x_step)
    y_max = axis_limit(float(df["ranking_acumulado_ajustado"].max()) * 1.06, y_step)
    series = tuple(
        CurveSeries(
            unit=str(unit),
            hours=tuple(g["componentHours_filled"].astype(float).tolist()),
            ranking=tuple(g["ranking_acumulado_ajustado"].astype(float).tolist()),
            state=normalize_state(g["estado"].iloc[-1]) or "",
        )
        for unit, g in df.groupby("Unit", sort=True)
    )
    grid, alerta, umbral = _zones_up_to(long_view_zone_edges(active, df, x_max, y_max), x_max)
    return LongChart(series=series, x_max=x_max, y_max=y_max, x_step=x_step, y_step=y_step,
                     zone_hours=grid, zone_alerta=alerta, zone_umbral=umbral)


def _zones_up_to(edges, x_max: float):
    """The reference band's (hours, Normal/Alerta edge, Alerta/Anormal edge) cut at the axis end: the band's own
    grid can run past the last hour any unit has reached, and the report's axis stops at `x_max`."""
    if edges is None:
        return (), (), ()
    grid, alerta, umbral = (np.asarray(e, dtype=float) for e in edges)
    inside = grid < x_max
    cut = np.append(grid[inside], x_max)
    return (tuple(cut.tolist()), tuple(np.append(alerta[inside], np.interp(x_max, grid, alerta)).tolist()),
            tuple(np.append(umbral[inside], np.interp(x_max, grid, umbral)).tolist()))


def _unit_rows(latest: pd.DataFrame, modes, risk_levels) -> Tuple[UnitRow, ...]:
    """One row per unit with what the failure-mode table shows at its default window (the 90-day average):
    the combined state, the 90-day ranking, the component hours and, per mode, the score and its level."""
    window = overview.FAILURE_TABLE_DEFAULT_WINDOW
    suffix = overview.WINDOW_SUFFIX[window]
    rows = []
    for _, r in latest.iterrows():
        unit = r["Unit"]
        state = r["general_status"] if "general_status" in r.index else r["status"]
        cells = {}
        for key, _label in modes:
            col = f"{key}{suffix}"
            score = float(r[col]) if col in r.index and pd.notna(r[col]) else None
            level = None
            if risk_levels is not None and unit in risk_levels.index and key in risk_levels.columns:
                value = risk_levels.at[unit, key]
                level = value if isinstance(value, str) else None
            cells[key] = (score, level)
        rows.append(UnitRow(
            unit=str(unit),
            state=state if state in STATES else NO_DATA,
            avg_90d=float(r[window]) if window in r.index and pd.notna(r[window]) else None,
            hours=float(r["component_hours"]) if "component_hours" in r.index and pd.notna(r["component_hours"]) else None,
            modes=cells,
        ))
    return tuple(rows)


def build_fleet_pdf_model(client: str, component: str, *, generated_on: Optional[str] = None) -> PredictiveFleetPdf:
    """The report model of `client`/`component`'s whole fleet. Raises NothingToExport when the pair has no data."""
    filepath = overview._discover_components(client).get(component) if client else None
    if not filepath:
        raise NothingToExport(f"no predictive data for {client}/{component}")
    _, df_latest, _ = overview._load_component_data(filepath, component, client)
    if df_latest is None or df_latest.empty:
        raise NothingToExport(f"no units for {client}/{component}")

    # The frame Resumen builds its KPI cards and its table from (short state, combined state, component hours)
    active = overview.load_active_curve(client, component)
    status_frame = overview.attach_status(df_latest, client, component)
    latest = overview.attach_general_status(overview.attach_component_hours(status_frame, active), active)

    modes = tuple((key, label) for key, label in resolve_failure_modes(component, client).items()
                  if key not in overview.FAILURE_TABLE_HIDDEN_MODES)
    return PredictiveFleetPdf(
        client_name=client_display_name(client),
        component_title=component.title(),
        model_date=_iso(get_model_run_date(client, component)),
        generated_on=generated_on or _today_iso(),
        scatter=_scatter_chart(status_frame, client, component),
        long=_long_chart(active),
        modes=modes,
        rows=_unit_rows(latest.sort_values("Unit"), modes, overview.load_latest_risk_levels(client, component)),
        logos=resolve_logos(client),
    )


def fleet_pdf_filename(component: str, day: str) -> str:
    """`informe_predictivo_flota_motor_20261201.pdf`: the per-unit naming, for the fleet."""
    return f"informe_predictivo_flota_{slugify(component)}_{str(day).replace('-', '')[:8]}.pdf"


def generate_fleet_pdf(client: str, component: str) -> Tuple[bytes, str]:
    model = build_fleet_pdf_model(client, component)
    return render_predictive_fleet_pdf(model), fleet_pdf_filename(component, model.generated_on)


# ---------------------------------------------------------------------------
# Ver reporte
# ---------------------------------------------------------------------------


def report_target(client: str, component: str, unit: str) -> Optional[str]:
    """Where "Ver reporte" goes for `unit`: Reportabilidad's Historial filtered by the unit (and the component's
    system), or None when the unit has no report there."""
    if not client or not component or not unit or not unit_has_report(client, component, unit):
        return None
    return unit_link(unit, component)


# ---------------------------------------------------------------------------
# Dash wiring
# ---------------------------------------------------------------------------


def _error(message: str):
    # dbc.Alert renders role="alert" itself, so a screen reader announces the failure.
    return dbc.Alert(message, color="danger", className="py-2 mt-2 mb-0 small")


def fleet_pdf_response(n_clicks, client, component):
    """(download, feedback) of a click on the PDF button: the file, or the error message when it cannot be made."""
    if not n_clicks:
        raise PreventUpdate
    try:
        pdf, filename = generate_fleet_pdf(client, component)
    except Exception:
        logger.exception("Could not generate the predictive fleet PDF: client=%s component=%s", client, component)
        return None, _error(t("predictive_downloads.fleet_pdf_error"))
    return dcc.send_bytes(pdf, filename, type="application/pdf"), None


def evidence_response(n_clicks, unit, mode, client, component, whole_component: bool):
    """(download, feedback) of a click on one of the .xlsx buttons (`whole_component`: "todos los modos")."""
    if not n_clicks:
        raise PreventUpdate
    if not unit or not client or not component or (not whole_component and not mode):
        return None, _error(t("predictive_downloads.xlsx_pick"))
    try:
        data, filename = build_evidence_export(client, component, unit, None if whole_component else mode, _today_iso())
    except Exception:
        logger.exception("Could not build the evidence export: client=%s component=%s unit=%s mode=%s",
                         client, component, unit, None if whole_component else mode)
        return None, _error(t("predictive_downloads.xlsx_error"))
    return dcc.send_bytes(data, filename, type=XLSX_MIME), None


def register_predictive_downloads_callbacks(app):
    @app.callback(
        [Output(ui.FLEET_PDF_DOWNLOAD, "data"), Output(ui.FLEET_PDF_FEEDBACK, "children")],
        Input(ui.FLEET_PDF_BUTTON, "n_clicks"),
        [State(CLIENT_STORE, "data"), State(COMPONENT_STORE, "data")],
        running=[
            (Output(ui.FLEET_PDF_BUTTON, "disabled"), True, False),
            (Output(ui.FLEET_PDF_BUTTON, "className"), ui.PRIMARY_BUSY, ui.PRIMARY_IDLE),
        ],
        prevent_initial_call=True,
    )
    def download_fleet_pdf(n_clicks, client, component):
        """Generate the whole-fleet PDF and hand it to the browser; on failure say so and re-enable the button."""
        return fleet_pdf_response(n_clicks, client, component)

    def register_xlsx(button, download, feedback, whole_component: bool):
        @app.callback(
            [Output(download, "data"), Output(feedback, "children")],
            Input(button, "n_clicks"),
            [State(UNIT_DROPDOWN, "value"), State(ui.FAILURE_MODE_DROPDOWN, "value"),
             State(CLIENT_STORE, "data"), State(COMPONENT_STORE, "data")],
            running=[
                (Output(button, "disabled"), True, False),
                (Output(button, "className"),
                 ui.SECONDARY_BUSY + (" pf-btn--all" if whole_component else " pf-btn--mode"),
                 ui.SECONDARY_IDLE + (" pf-btn--all" if whole_component else " pf-btn--mode")),
            ],
            prevent_initial_call=True,
        )
        def download_evidence(n_clicks, unit, mode, client, component):
            return evidence_response(n_clicks, unit, mode, client, component, whole_component)

    register_xlsx(ui.MODE_BUTTON, ui.MODE_DOWNLOAD, ui.MODE_FEEDBACK, whole_component=False)
    register_xlsx(ui.ALL_BUTTON, ui.ALL_DOWNLOAD, ui.ALL_FEEDBACK, whole_component=True)

    @app.callback(
        Output(ui.EXPORT_HELP, "children"),
        Input(UNIT_DROPDOWN, "value"),
    )
    def update_export_help(unit):
        """The helper text names the unit the file is about, and follows the unit selector."""
        return ui.export_help(unit)

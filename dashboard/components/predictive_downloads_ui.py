"""Predictivo: the three download / access controls and their ids.

  * Resumen > "Descargar reporte de flota (PDF)" in the header of "Estado de Flota" (`fleet_pdf_control`);
  * Evidencia > "Seleccionar Modo de Falla": the dropdown plus "Descargar este modo" / "Descargar todos los
    modos" (.xlsx) (`failure_mode_selector_card`, the one definition of that card);
  * Evidencia > unit header card: "Ver reporte" (`report_button`).

Pure builders: the callbacks that answer them are in dashboard/callbacks/predictive_downloads_callbacks.py.
Styles: assets/predictive_downloads.css. While a download is being generated the callback (`running=`) disables
its button and swaps its class to `BUSY` so the spinner and "Generando PDF…" take the place of icon and label.
"""

from __future__ import annotations

from typing import Optional

from dash import dcc, html

from src.i18n import t

# ── Resumen: fleet PDF ──
FLEET_PDF_BUTTON = "predictive-fleet-pdf-button"
FLEET_PDF_DOWNLOAD = "predictive-fleet-pdf-download"
FLEET_PDF_FEEDBACK = "predictive-fleet-pdf-feedback"
PRIMARY_IDLE = "pf-btn pf-btn--primary"
PRIMARY_BUSY = "pf-btn pf-btn--primary pf-btn--busy"

# ── Evidencia: raw evidence (.xlsx) ──
FAILURE_MODE_DROPDOWN = "predictive-ev-failure-mode"
EXPORT_HELP = "predictive-ev-export-help"
SECONDARY_IDLE = "pf-btn pf-btn--secondary"
SECONDARY_BUSY = "pf-btn pf-btn--secondary pf-btn--busy"
MODE_BUTTON, ALL_BUTTON = "predictive-ev-xlsx-mode-button", "predictive-ev-xlsx-all-button"
MODE_DOWNLOAD, ALL_DOWNLOAD = "predictive-ev-xlsx-mode-download", "predictive-ev-xlsx-all-download"
MODE_FEEDBACK, ALL_FEEDBACK = "predictive-ev-xlsx-mode-feedback", "predictive-ev-xlsx-all-feedback"

# ── Evidencia: unit header card ──
REPORT_BUTTON = "predictive-ev-report-button"


def _icon(name: str) -> html.I:
    return html.I(className=f"fas {name}", **{"aria-hidden": "true"})


def _busy(label: str) -> html.Span:
    return html.Span([html.Span(className="pf-spinner", **{"aria-hidden": "true"}), html.Span(label)],
                     className="pf-btn__busy-content", role="status")


def fleet_pdf_control() -> html.Div:
    """The primary button of the Resumen header, its Download target and the error slot beneath it."""
    return html.Div([
        html.Button([
            html.Span([_icon("fa-download"), html.Span(t("predictive_downloads.fleet_pdf"))], className="pf-btn__content"),
            _busy(t("predictive_downloads.fleet_pdf_busy")),
        ], id=FLEET_PDF_BUTTON, type="button", n_clicks=0, className=PRIMARY_IDLE),
        dcc.Download(id=FLEET_PDF_DOWNLOAD),
        html.Div(id=FLEET_PDF_FEEDBACK, className="pf-feedback"),
    ], className="pf-fleet-pdf")


def _secondary_button(button_id: str, label_key: str, extra_class: str, describedby: str) -> html.Button:
    return html.Button([
        html.Span([_icon("fa-download"), html.Span(t(label_key)),
                   html.Span(t("predictive_downloads.xlsx_badge"), className="pf-badge")], className="pf-btn__content"),
        _busy(t("predictive_downloads.xlsx_busy")),
    ], id=button_id, type="button", n_clicks=0, className=f"{SECONDARY_IDLE} {extra_class}",
        **{"aria-describedby": describedby})


def export_help(unit: Optional[str]) -> list:
    """The helper text under the row: what the file holds for one mode and, shown instead while the "todos" button
    is hovered or focused (CSS), for every mode. Both are always in the page, so either button can describe itself."""
    unit = unit or "—"
    return [
        html.Span(t("predictive_downloads.help_mode", unit=unit), id=f"{EXPORT_HELP}-mode", className="pf-help__mode"),
        html.Span(t("predictive_downloads.help_all", unit=unit), id=f"{EXPORT_HELP}-all", className="pf-help__all"),
    ]


def failure_mode_selector_card(options, unit: Optional[str] = None) -> html.Div:
    """"Seleccionar Modo de Falla": the dropdown (left, flexible, at least ~360 px) and the two export buttons to
    its right, wrapping below it on narrow widths, with the helper text under the row. The dropdown keeps its id,
    so every callback reading the mode is unaffected."""
    return html.Div([
        html.Div([
            html.H5([html.I(className="fas fa-cogs me-2"), t("tab_predictive_component.seleccionar_modo_de_falla")], className="mb-2"),
            html.P(t("tab_predictive_component.elige_un_modo_de_falla_para"), className="text-muted mb-2", style={"fontSize": "12px"}),
        ]),
        html.Div([
            html.Div(dcc.Dropdown(
                id=FAILURE_MODE_DROPDOWN, options=options, value=None, clearable=False, className="ev-unit-dropdown",
            ), className="pf-mode-dropdown"),
            html.Div([
                _secondary_button(MODE_BUTTON, "predictive_downloads.xlsx_mode", "pf-btn--mode", f"{EXPORT_HELP}-mode"),
                _secondary_button(ALL_BUTTON, "predictive_downloads.xlsx_all", "pf-btn--all", f"{EXPORT_HELP}-all"),
            ], className="pf-actions"),
        ], className="pf-mode-row"),
        html.Div(export_help(unit), id=EXPORT_HELP, className="pf-help"),
        html.Div(id=MODE_FEEDBACK, className="pf-feedback"),
        html.Div(id=ALL_FEEDBACK, className="pf-feedback"),
        dcc.Download(id=MODE_DOWNLOAD),
        dcc.Download(id=ALL_DOWNLOAD),
    ], className="card shadow-sm pf-mode-card", style={"marginBottom": "1.5rem", "padding": "16px"})


def report_button(href: Optional[str], unit: str) -> html.Div:
    """"Ver reporte" for the unit header card: an outline link into Reportabilidad (new filter on this unit) with
    its tooltip on hover and keyboard focus; greyed out and reading "Sin reporte disponible" when the unit has no
    report (`href` None)."""
    import dash_bootstrap_components as dbc

    if href is None:
        return html.Div(
            html.Span([_icon("fa-file-alt"), html.Span(t("predictive_downloads.report_none"))],
                      className="pf-report pf-report--disabled", role="link", **{"aria-disabled": "true"}),
            className="pf-report-wrap",
        )
    return html.Div([
        dcc.Link([_icon("fa-file-alt"), html.Span(t("predictive_downloads.report")),
                  _icon("fa-arrow-up-right-from-square")], href=href, id=REPORT_BUTTON, className="pf-report"),
        dbc.Tooltip(t("predictive_downloads.report_tooltip", unit=unit), target=REPORT_BUTTON,
                    placement="bottom", trigger="hover focus"),
    ], className="pf-report-wrap")

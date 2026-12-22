"""Telemetry fleet view: which unit to review first, and why (spec R3–R5).

Five filter tiles and a unit search on top; below, "Requieren Atención" and the collapsible "Sin Datos" and
"Sin Hallazgos" lists. The sections are rendered by ``update_fleet_overview``.
"""

from src.i18n import t
from dash import html, dcc


def create_telemetry_fleet_layout() -> html.Div:
    return html.Div([
        dcc.Store(id="telemetry-fleet-filter"),              # the tile that filters the page (one at a time)
        dcc.Store(id="telemetry-fleet-sections-open", data={}),   # the reader's choice per collapsible section
        html.Div([
            html.Div([
                html.Div([
                    html.H2(t("telemetry_health.fleet_title"), className="tg-card__title"),
                    html.Div(id="telemetry-fleet-subtitle", className="tg-card__sub"),
                ]),
                html.Div([
                    html.Label(t("telemetry_health.search_label"), htmlFor="telemetry-fleet-search", className="tg-field__label"),
                    dcc.Input(id="telemetry-fleet-search", type="search", debounce=0.3, value="", autoComplete="off",
                              placeholder=t("telemetry_health.search_placeholder"), className="tg-input"),
                ], className="tg-field tg-fleet__search"),
            ], className="tg-fleet__head"),
            html.Div(id="telemetry-fleet-tiles"),
            dcc.Loading(html.Div(id="telemetry-fleet-sections"), type="circle"),
            html.Div(t("telemetry_health.fleet_footnote"), className="tg-footnote"),
        ], className="tg-card tg-fleet"),
    ], className="tg-page")

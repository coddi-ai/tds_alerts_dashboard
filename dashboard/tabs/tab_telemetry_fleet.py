"""Telemetry fleet view: which unit to review first, and why (mockup "1 · Flota")."""

from src.i18n import t
from dash import html, dcc
import dash_bootstrap_components as dbc

from dashboard.components.telemetry_health_view import STATUSES, status_text


def create_telemetry_fleet_layout() -> html.Div:
    """Filters, the priority cards and one table ordered by review priority."""
    return html.Div([
        dbc.Card([
            dbc.CardBody([
                dbc.Row([
                    dbc.Col([
                        html.H5(t("telemetry_health.fleet_title"), className="mb-1"),
                        html.Div(id="telemetry-fleet-subtitle", className="small text-muted"),
                    ], md=6),
                    dbc.Col([
                        html.Label(t("tab_telemetry_fleet.modelo_de_equipo"), className="small fw-bold"),
                        dcc.Dropdown(
                            id="telemetry-fleet-model-filter",
                            placeholder=t("tab_telemetry_fleet.todos_los_modelos"),
                            clearable=True,
                            options=[],
                        ),
                    ], md=3),
                    dbc.Col([
                        html.Label(t("tab_telemetry_fleet.estado"), className="small fw-bold"),
                        dcc.Dropdown(
                            id="telemetry-fleet-status-filter",
                            placeholder=t("tab_telemetry_fleet.todos_los_estados"),
                            multi=True,
                            options=[{"label": status_text(code), "value": code} for code in STATUSES],
                        ),
                    ], md=3),
                ], className="g-3 align-items-end"),
                html.Div(id="telemetry-fleet-priority-cards", className="mt-3"),
                dcc.Loading(
                    html.Div(id="telemetry-fleet-table-container", className="mt-3"),
                    type="circle",
                ),
                html.Small(t("telemetry_health.fleet_footnote"), className="text-muted d-block mt-2"),
            ])
        ], className="shadow-sm mb-4"),
    ])

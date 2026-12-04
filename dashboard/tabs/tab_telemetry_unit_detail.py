"""Telemetry unit detail: why the unit is in its status and what to review (mockup "2 · Unidad").

Unit -> components (30 days) -> functional groups of the chosen component. The evidence of a group (its
signals and the daily chart of one of them) follows on the same page.
"""

from src.i18n import t
from dash import html, dcc
import dash_bootstrap_components as dbc


def create_telemetry_unit_detail_layout() -> html.Div:
    return html.Div([
        dcc.Store(id="telemetry-detail-component"),
        dcc.Store(id="telemetry-detail-group"),
        dcc.Store(id="telemetry-detail-groups-expanded"),
        dbc.Card([
            dbc.CardBody([
                dbc.Row([
                    dbc.Col([
                        html.Label(t("tab_alerts_detail.unidad"), className="fw-bold small"),
                        dcc.Dropdown(
                            id="telemetry-detail-unit-selector",
                            placeholder=t("tab_telemetry_unit_detail.seleccione_una_unidad"),
                            clearable=False,
                            searchable=True,
                        ),
                    ], md=3),
                    dbc.Col(html.Div(id="telemetry-detail-unit-header"), md=9),
                ], className="g-3 align-items-center"),
            ]),
        ], className="shadow-sm mb-4"),

        dcc.Loading(html.Div(id="telemetry-detail-unit-why"), type="circle"),

        dbc.Card([
            dbc.CardBody([
                dbc.Row([
                    dbc.Col([
                        html.H5(t("telemetry_health.components_title"), className="mb-1"),
                        html.Small(t("telemetry_health.components_subtitle"), className="text-muted"),
                    ], md=7),
                    dbc.Col(html.Div(id="telemetry-detail-strip-legend", className="text-md-end small"), md=5),
                ], className="mb-3 align-items-end"),
                dcc.Loading(html.Div(id="telemetry-detail-components"), type="circle"),
            ]),
        ], className="shadow-sm mb-4"),

        dcc.Loading(html.Div(id="telemetry-detail-groups"), type="circle"),

        # Evidence of the chosen group (mockup "3 · Evidencia"): its signals, then the daily chart of one.
        dcc.Store(id="telemetry-detail-signal"),
        dbc.Card(dbc.CardBody([
            # The group (status, what to review), the chosen signal's text, then the group's signals.
            dcc.Loading(html.Div(id="telemetry-evidence-group"), type="circle"),
            html.Div(id="telemetry-evidence-text"),
            html.Div(id="telemetry-evidence-signals"),
        ]), id="telemetry-evidence-group-card", className="shadow-sm mb-4", style={"display": "none"}),
        dbc.Card([
            dbc.CardBody([
                dbc.Row([
                    dbc.Col([
                        html.H5(id="telemetry-evidence-title", className="mb-1"),
                    ], md=8),
                    dbc.Col([
                        html.Label(t("telemetry_health.state_label"), className="small fw-bold"),
                        dcc.Dropdown(id="telemetry-evidence-state", clearable=False, searchable=False, options=[]),
                        dbc.RadioItems(
                            id="telemetry-evidence-window",
                            options=[{"label": t("telemetry_health.window_30"), "value": 30},
                                     {"label": t("telemetry_health.window_90"), "value": 90}],
                            value=30,
                            className="segmented-control btn-group w-100 mt-2",
                            inputClassName="btn-check",
                            labelClassName="btn btn-outline-primary btn-sm",
                            labelCheckedClassName="active",
                        ),
                    ], md=4),
                ], className="g-3 mb-2"),
                dcc.Loading(dcc.Graph(id="telemetry-evidence-graph", config={"displaylogo": False}), type="circle"),
                html.Small(t("telemetry_health.chart_reading"), className="text-muted d-block"),
                html.Div(id="telemetry-evidence-cards", className="mt-3"),
            ]),
        ], className="shadow-sm mb-4"),
    ])

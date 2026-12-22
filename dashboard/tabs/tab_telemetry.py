"""Main Telemetry tab with executive fleet and unit evidence views."""

from src.i18n import t
from dash import html, dcc
import dash_bootstrap_components as dbc


def create_layout(client: str = 'cda') -> html.Div:
    """
    Create unified telemetry health monitor layout with internal tabs.
    """
    return html.Div([
        # Header
        dbc.Row([
            dbc.Col([
                html.H2([
                    html.I(className="fas fa-heartbeat me-3"),
                    t("tab_telemetry.monitoreo_de_salud_de_la_flota")
                ], className="text-primary mb-1"),
                html.P(
                    t("tab_telemetry.monitoreo_de_salud_de_flota_basado"),
                    className="text-muted", id="telemetry-page-subtitle"
                )
            ], xs=12, sm=True),
            # Evaluation reference + "Fuentes de Datos" button/popover (update_telemetry_source_status).
            dbc.Col([
                html.Div(id='telemetry-reference-date', className="text-end"),
                html.Div(id='telemetry-source-status'),
            ], xs=12, sm="auto", className="ds-header-slot align-items-center flex-wrap gap-3")
        ], className="mb-4"),

        # Availability notice is populated from the selected client's data.
        html.Div(id='telemetry-availability-notice', className="mb-4"),

        # Paused-feed notice: Vista de Flota only (update_feed_banner).
        html.Div(id='telemetry-feed-banner'),

        # Internal Tabs
        dcc.Tabs(
            id='telemetry-health-tabs',
            value='fleet-overview',
            children=[
                dcc.Tab(
                    label=t("tab_telemetry.vista_de_flota"),
                    value='fleet-overview',
                    className='tg-tab',
                    selected_className='tg-tab--selected'
                ),
                dcc.Tab(
                    label=t("tab_telemetry.detalle_de_unidad"),
                    value='unit-detail',
                    className='tg-tab',
                    selected_className='tg-tab--selected'
                )
            ],
            className='tg-tabs mb-4'
        ),

        # Navigation context shared by the fleet and unit detail views.
        dcc.Store(
            id='telemetry-navigation-state',
            data={'unit': None, 'system': None, 'signal': None, 'source': None}
        ),

        # Tab content container
        html.Div(id='telemetry-health-tab-content')

    ], className="container-fluid p-4")

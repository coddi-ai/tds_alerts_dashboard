"""
Callbacks of the Panel de Frecuencia (Monitor de Aceite).

Filters + the "Días | Horas" mode (`freq-mode`) -> `freq-data` (components, units, KPI counts, group
summaries) -> KPI tiles, criticality card and notes; `freq-data` + `freq-view` (sort, page) -> unit list.
Switching the mode rebuilds the data in the other basis and keeps the filters, the page and (browser side)
the units that are open. Opening a unit's detail is done in the
browser (assets/oil_expandable_rows.js). A click on "Última Muestra" opens that sample's Detalle de
Reporte through the same navigation as a cell of Visión de Flota, resolved from the unit and component
written in the clicked button's own id (never from the row's position in the page).
"""

from dash import ALL, Input, Output, State, ctx, html, no_update
from dash.exceptions import PreventUpdate

from dashboard.callbacks.frequency_pdf_callbacks import button_state
from dashboard.callbacks.machines_callbacks import report_navigation
from dashboard.components.labels import display_component_name
from dashboard.components.oil_frequency import (
    FIRST_DIRS,
    TABLE,
    build_frequency_data,
    filter_options,
    freshness_text,
    hours_notes,
    hours_overview,
    is_hours,
    meter_chip,
    next_mode,
    render_criteria_card,
    render_frequency_table,
    render_kpis,
)
from dashboard.components.oil_table import register_view_controller
from dashboard.tabs.tab_frequency import MODE_BUTTONS, MODE_STORE, group_options, status_options
from src.data import sampling_frequency as sf
from src.i18n import t
from src.utils.dash_ids import from_id_text
from src.utils.logger import get_logger

logger = get_logger(__name__)


def _as_filter(value):
    """The dropdowns' "all" option means no restriction."""
    return None if value in (None, "", "all") else value


def register_frequency_callbacks(app):
    """Register every callback of the Panel de Frecuencia."""

    # Filter cascade: client -> site -> fleet -> component
    @app.callback(
        Output('freq-site-filter', 'options'),
        Input('client-selector', 'value'),
    )
    def populate_sites(client):
        return [{'label': s, 'value': s} for s in filter_options(client)['sites']]

    @app.callback(
        [Output('freq-fleet-filter', 'options'),
         Output('freq-fleet-filter', 'value')],
        [Input('client-selector', 'value'),
         Input('freq-site-filter', 'value')],
    )
    def populate_fleets(client, site):
        """Fleet options for the site; a single fleet is selected for the user."""
        fleets = filter_options(client, site)['fleets']
        options = [{'label': f.title(), 'value': f} for f in fleets]
        return options, (fleets[0] if len(fleets) == 1 else None)

    @app.callback(
        [Output('freq-component-filter', 'options'),
         Output('freq-component-filter', 'value')],
        [Input('client-selector', 'value'),
         Input('freq-site-filter', 'value'),
         Input('freq-fleet-filter', 'value')],
    )
    def populate_components(client, site, fleet):
        components = filter_options(client, site, fleet)['components']
        return [{'label': display_component_name(c), 'value': c} for c in components], None

    # Filters -> data
    @app.callback(
        [Output(f'{TABLE}-data', 'data'),
         Output('freq-pdf-button', 'disabled'),
         Output('freq-pdf-button', 'title')],
        [Input('client-selector', 'value'),
         Input('freq-site-filter', 'value'),
         Input('freq-fleet-filter', 'value'),
         Input('freq-component-filter', 'value'),
         Input('freq-group-filter', 'value'),
         Input('freq-status-filter', 'value'),
         Input(MODE_STORE, 'data')],
    )
    def update_frequency_data(client, site, fleet, component, group, status, mode):
        # Only the mode changed: the user is looking at the same filters, so keep the page they are on.
        only_mode = set(ctx.triggered_prop_ids) == {f"{MODE_STORE}.data"}
        data = build_frequency_data(client, site, fleet, component, _as_filter(group), _as_filter(status),
                                    mode=mode or sf.DAYS, keep_view=only_mode)
        # The "Descargar PDF" button follows the same data in the same response (frequency_pdf_callbacks).
        return (data, *button_state(data))

    # Días | Horas: the chosen mode, the buttons' state and what sits beside them
    @app.callback(
        [Output(MODE_STORE, 'data'),
         Output(MODE_BUTTONS[sf.DAYS], 'aria-pressed'),
         Output(MODE_BUTTONS[sf.HOURS], 'aria-pressed'),
         Output(MODE_BUTTONS[sf.HOURS], 'disabled'),
         Output(MODE_BUTTONS[sf.HOURS], 'aria-disabled'),
         Output('freq-mode-note', 'children'),
         Output('freq-meter-chip', 'children')],
        [Input(MODE_BUTTONS[sf.DAYS], 'n_clicks'),
         Input(MODE_BUTTONS[sf.HOURS], 'n_clicks'),
         Input('client-selector', 'value')],
        State(MODE_STORE, 'data'),
    )
    def choose_mode(_days_clicks, _hours_clicks, client, current):
        """"Horas" is offered only to a client that has hours; otherwise its button is disabled, a note says so
        and the panel stays in Días. A client change keeps the chosen mode if the new client can show it."""
        overview = hours_overview(client)
        available = overview["available"]
        mode = next_mode(ctx.triggered_id, current, available)
        note = t("frequency.horas_no_disponible") if client and not available else ""
        chip = meter_chip(client, overview) if mode == sf.HOURS else None
        return (mode, str(mode == sf.DAYS).lower(), str(mode == sf.HOURS).lower(),
                not available, "false" if available else "true", note, chip)

    # The group and status filters follow the mode (hours labels; "Sin horómetro" only in Horas); what the user
    # picked stays picked, except a status that does not exist in Días.
    @app.callback(
        [Output('freq-group-filter', 'options'),
         Output('freq-status-filter', 'options'),
         Output('freq-status-filter', 'value')],
        Input(MODE_STORE, 'data'),
        State('freq-status-filter', 'value'),
    )
    def follow_mode(mode, status):
        mode = mode or sf.DAYS
        value = "all" if mode != sf.HOURS and status == sf.SIN_HOROMETRO else no_update
        return group_options(mode), status_options(mode), value

    # Data -> KPI tiles, criticality card, freshness line, notes and footnote
    @app.callback(
        [Output('freq-kpis', 'children'),
         Output('freq-groups', 'children'),
         Output('freq-data-as-of', 'children'),
         Output('freq-hours-notes', 'children'),
         Output('freq-footnote', 'children')],
        Input(f'{TABLE}-data', 'data'),
    )
    def render_summary(data):
        footnote = t("frequency.nota_al_pie_horas" if is_hours(data) else "frequency.nota_al_pie")
        if not data:
            return html.Div(), html.Div(), "", [], footnote
        as_of = freshness_text(data)
        notes = hours_notes(data)
        if data.get("counts") is None:       # nothing to summarize (no client / no fleet / error)
            return html.Div(), html.Div(), as_of, notes, footnote
        return render_kpis(data), render_criteria_card(data), as_of, notes, footnote

    # Sort / page controller and unit list (the list pages by unit, not by component)
    register_view_controller(app, TABLE, FIRST_DIRS, rows_of=lambda data: len((data or {}).get("units", [])))

    @app.callback(
        [Output('freq-table-container', 'children'),
         Output('freq-sort-note', 'children'),
         Output('freq-count-chip', 'children')],
        Input(f'{TABLE}-view', 'data'),
        State(f'{TABLE}-data', 'data'),
    )
    def render_table(view, data):
        return render_frequency_table(data, view)

    # Última Muestra -> Detalle de Reporte
    @app.callback(
        [Output('oil-internal-tabs', 'value', allow_duplicate=True),
         Output('navigation-state', 'data', allow_duplicate=True)],
        Input({'type': f'{TABLE}-open', 'unit': ALL, 'component': ALL}, 'n_clicks'),
        State('client-selector', 'value'),
        prevent_initial_call=True,
    )
    def open_report(_n_clicks, client):
        clicked = ctx.triggered_id
        if not isinstance(clicked, dict) or not ctx.triggered or not ctx.triggered[0].get('value') or not client:
            raise PreventUpdate
        return report_navigation(client, from_id_text(clicked.get('unit', '')), from_id_text(clicked.get('component', '')))

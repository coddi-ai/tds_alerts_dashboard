"""Callbacks of the Alerts V2 detail view that are not tied to a figure's data.

The telemetry evidence has two sub-tabs ("Tendencia" / "Análisis de criticidad"). "Tendencia" of a signal alert has two views
("Momento de la alerta" / "Largo plazo"). The panels exist with the alert and the switches run in the browser: a chart that was
drawn while hidden has no width, so each switch also asks Plotly to measure the charts again once the panel is shown.

"Largo plazo" and "Análisis de criticidad" are drawn by the server callbacks below, and only when they are on screen, so the 90
days of minute readings are read when somebody asks for them. "Ventana" is one value shared by both views (``EV_WINDOW``);
changing it or "Suavizado" redraws from data that is already loaded. Selecting another alert rebuilds the section, which starts
again from the defaults.
"""

import logging

from dash import Input, Output, State, callback, clientside_callback, html
from dash.exceptions import PreventUpdate

from dashboard.components import alerts_v2_evidence as evid
from dashboard.components.alerts_v2_detail import TAB_TREND, TEL_SELECTOR_ID, TEL_TREND_ID, TEL_WINDOW_ID, _note
from src.i18n import t

logger = logging.getLogger(__name__)

clientside_callback(
    """
    function(view) {
        const shown = {display: 'block'};
        const hidden = {display: 'none'};
        [50, 400].forEach(function(delay) {
            window.setTimeout(function() { window.dispatchEvent(new Event('resize')); }, delay);
        });
        return view === '%s' ? [hidden, shown] : [shown, hidden];
    }
    """ % TAB_TREND,
    Output(TEL_WINDOW_ID, "style"),
    Output(TEL_TREND_ID, "style"),
    Input(TEL_SELECTOR_ID, "value"),
    prevent_initial_call=True,
)

# "Momento de la alerta" | "Largo plazo": the view store, the two panels and the tablist's own state.
clientside_callback(
    """
    function(clicksMoment, clicksLong) {
        const trigger = window.dash_clientside.callback_context.triggered_id;
        const long = trigger === '%(long_btn)s';
        const on = '%(on)s', off = '%(off)s';
        [50, 400].forEach(function(delay) {
            window.setTimeout(function() { window.dispatchEvent(new Event('resize')); }, delay);
        });
        return [
            long ? '%(long)s' : '%(moment)s',
            long ? {display: 'none'} : {display: 'block'},
            long ? {display: 'block'} : {display: 'none'},
            long ? off : on, long ? 'false' : 'true', long ? -1 : 0,
            long ? on : off, long ? 'true' : 'false', long ? 0 : -1,
        ];
    }
    """ % {"long_btn": evid.EV_BTN_LONG, "long": evid.VIEW_LONG, "moment": evid.VIEW_MOMENT, "on": evid.SEG_ON, "off": evid.SEG_OFF},
    Output(evid.EV_VIEW, "data"),
    Output(evid.EV_MOMENT, "style"),
    Output(evid.EV_LONG, "style"),
    Output(evid.EV_BTN_MOMENT, "className"),
    Output(evid.EV_BTN_MOMENT, "aria-selected"),
    Output(evid.EV_BTN_MOMENT, "tabIndex"),
    Output(evid.EV_BTN_LONG, "className"),
    Output(evid.EV_BTN_LONG, "aria-selected"),
    Output(evid.EV_BTN_LONG, "tabIndex"),
    Input(evid.EV_BTN_MOMENT, "n_clicks"),
    Input(evid.EV_BTN_LONG, "n_clicks"),
    prevent_initial_call=True,
)

# "Ventana" is one value for both views: whichever control was used writes the store and the other control.
clientside_callback(
    """
    function(longValue, critValue, current) {
        const trigger = window.dash_clientside.callback_context.triggered_id;
        const keep = window.dash_clientside.no_update;
        const value = trigger === '%(crit)s' ? critValue : longValue;
        return [longValue === value ? keep : value, critValue === value ? keep : value, current === value ? keep : value];
    }
    """ % {"crit": evid.EV_WIN_CRIT},
    Output(evid.EV_WIN_LONG, "value"),
    Output(evid.EV_WIN_CRIT, "value"),
    Output(evid.EV_WINDOW, "data"),
    Input(evid.EV_WIN_LONG, "value"),
    Input(evid.EV_WIN_CRIT, "value"),
    State(evid.EV_WINDOW, "data"),
    prevent_initial_call=True,
)

# "Mostrar señales adicionales" of "Momento de la alerta": the charts exist already, the button only shows them.
clientside_callback(
    """
    function(clicks) {
        const open = (clicks || 0) % 2 === 1;
        [50, 400].forEach(function(delay) {
            window.setTimeout(function() { window.dispatchEvent(new Event('resize')); }, delay);
        });
        return [open ? {display: 'block'} : {display: 'none'}, open ? 'true' : 'false'];
    }
    """,
    Output(evid.EV_MORE_BODY, "style"),
    Output(evid.EV_MORE_BTN, "aria-expanded"),
    Input(evid.EV_MORE_BTN, "n_clicks"),
    prevent_initial_call=True,
)


def _context(key):
    if not key or not key.get("client") or not key.get("alert_id"):
        raise PreventUpdate
    return evid.context_for(key["client"], key["alert_id"])


@callback(
    Output(evid.EV_LONG_BODY, "children"),
    Output("alert-v2-ev-long-title", "children"),
    Output(evid.EV_LONG_MORE_BTN, "style"),
    Output(evid.EV_LONG_MORE_BTN, "aria-expanded"),
    Input(evid.EV_VIEW, "data"),
    Input(evid.EV_WINDOW, "data"),
    Input(evid.EV_SMOOTH, "value"),
    Input(evid.EV_DOTS, "value"),
    Input(evid.EV_LONG_MORE_BTN, "n_clicks"),
    State(evid.EV_KEY, "data"),
    prevent_initial_call=True,
)
def draw_long_term(view, window, smoothing, dots, more_clicks, key):
    """"Largo plazo": drawn when the view is shown and again when its controls change (the readings are cached)."""
    if view != evid.VIEW_LONG:
        raise PreventUpdate
    try:
        ctx = _context(key)
        window = int(window or evid.config.evidence_settings()["default_window"])
        smoothing = int(smoothing or evid.config.evidence_settings()["default_smoothing_hours"])
        more = int(more_clicks or 0)
        body = evid.long_body(ctx, window, smoothing, bool(dots), more)
        title, _ = evid.subtitles(ctx, window)
        has_extra = evid.long_has_extra(ctx)
        return body, title, {"display": "inline-block" if has_extra else "none"}, "true" if more % 2 else "false"
    except PreventUpdate:
        raise
    except Exception as exc:  # noqa: BLE001 - the view says what failed, the page keeps working
        logger.exception("alerts v2: Largo plazo failed")
        return _note(t("alerts_v2.section_error", section=t("alerts_v2.ev_view_long"), error=str(exc)), "danger"), "", {"display": "none"}, "false"


@callback(
    Output(evid.EV_CRIT_BODY, "children"),
    Output("alert-v2-ev-crit-subtitle", "children"),
    Input(evid.EV_WINDOW, "data"),
    State(evid.EV_KEY, "data"),
    prevent_initial_call=True,
)
def draw_criticality(window, key):
    """"Análisis de criticidad": built with the section for the default window, and redrawn here whenever "Ventana" changes
    (from either view). It never depends on which tab is open."""
    try:
        ctx = _context(key)
        window = int(window or evid.config.evidence_settings()["default_window"])
        return evid.safe_criticality_body(ctx, window), evid.subtitles(ctx, window)[1]
    except PreventUpdate:
        raise
    except Exception:  # noqa: BLE001 - the alert could not even be read: the controls stay and the card says so
        logger.exception("alerts v2: Análisis de criticidad failed")
        return _note(t("alerts_v2.ev_crit_error"), "danger", "fa-triangle-exclamation", "mb-0 mt-2"), ""


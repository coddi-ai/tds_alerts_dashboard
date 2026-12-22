"""The limited-view notice of the temporary unit filter.

A client whose fleet is narrowed on the platform (`config/unit_filter.yaml`, `src/data/unit_filter.py`) tells
its users so, on every page, in Spanish, with the text written in that same config. The banner is a
container in the dashboard shell (`dashboard/layout.py`, id `UNIT_FILTER_NOTICE_ID`); this callback fills it.

Who sees it is decided here, on the server, from the signed-in user (the Flask session), never from
anything the browser sends: `unit_filter.notice_for` answers only for a viewer who is not an admin and only for
a client that has a filter and a notice. An admin, a user of another client, and everyone once the
filter or its notice is removed from the config, get an empty container.

The text is shown exactly as configured: it is NOT run through the translation catalogs, because the notice
is required to be in Spanish whatever language the interface is set to.
"""

from __future__ import annotations

import dash
from dash import Input, Output, html

from dashboard.auth import allowed_clients
from src.data import unit_filter

UNIT_FILTER_NOTICE_ID = "unit-filter-notice"


def notice_banner(text: str) -> html.Div:
    """The visible banner for `text`."""
    return html.Div(
        [
            html.I(className="fas fa-info-circle unit-filter-notice__icon", **{"aria-hidden": "true"}),
            html.Span(text, className="unit-filter-notice__text"),
        ],
        className="unit-filter-notice",
        role="status",
    )


def notice_content(selected_client, user_data):
    """The banner for the client the user is looking at, or ``None`` (nothing to show)."""
    if not user_data:
        return None
    # The selector value comes from the browser: only a client the user is actually granted counts.
    granted = allowed_clients(user_data)
    client = selected_client if selected_client in granted else (granted[0] if granted else None)
    if not client:
        return None
    text = unit_filter.notice_for(client)
    return notice_banner(text) if text else None


def register_unit_filter_callbacks(app: dash.Dash) -> None:
    @app.callback(
        Output(UNIT_FILTER_NOTICE_ID, "children"),
        Input("client-selector", "value"),
        Input("user-info-store", "data"),
    )
    def update_unit_filter_notice(selected_client, user_data):
        return notice_content(selected_client, user_data)

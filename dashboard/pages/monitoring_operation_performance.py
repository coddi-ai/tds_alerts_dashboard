from src.i18n import page_title, t
import dash
from dash import html

from dashboard.auth import verified_is_admin
from dashboard.services_registry import requires_admin
from dashboard.tabs.tab_operation_performance import create_layout

SERVICE_ID = "monitoring-operation-performance"


def layout(**kwargs):
    # Admin-only while this service is in the switch (services_registry.ADMIN_ONLY_SERVICES; remove it there to open
    # the page to every user of the clients that have it, nothing to change here). The route guard already keeps
    # everyone else out; re-check on the server, from the session, so a tampered page state cannot open this page.
    if requires_admin(SERVICE_ID) and not verified_is_admin():
        return html.Div(t("opp.forbidden"), className="text-muted mt-4", role="alert")
    return create_layout()


dash.register_page(
    __name__,
    path="/monitoring/operation-and-performance",
    title=page_title("page.title.monitoring_operation_performance"),
    layout=layout,
)

"""
Centralized route guard for the dashboard.

Dash Pages auto-injects `dcc.Location(id="_pages_location", refresh="callback-nav")`
into `dash.page_container` (only present in the DOM once the user is logged
in, since it's nested inside create_main_dashboard). This is the one and
only callback that writes back to its `pathname` - it decides, for every
navigation, whether the requested page can be shown:

- "/" (root) resolves to the client's first enabled service (spec 2.7).
- "/admin/*" requires the admin role, independent of client services.
- "/evaluation/*" (Evaluación IA) requires a role allowed by src/data/ai_evaluation_access.py (admin today), checked on the server from
  the verified session, independent of client services. Without this branch an unknown route is let through (see below).
- any other known service route requires the currently selected client to
  have that service enabled (config/client_services.py::is_service_enabled).
  An admin-only service (services_registry.requires_admin: the switch is
  ADMIN_ONLY_SERVICES, today Operación y rendimiento) also requires the admin
  role, checked on the server from the verified session.
- a service enabled but marked "dummy" for the client redirects to the
  shared placeholder page (/sin-servicios) instead of its real content
  (config/client_services.py::is_service_dummy).

Hiding a nav link is not authorization - this callback is what actually
enforces it against direct URL access, per spec 2.6.
"""

import dash
from dash import Input, Output, State
from dash.exceptions import PreventUpdate

from dashboard.auth import allowed_clients, is_admin, verified_is_admin
from dashboard.services_registry import (
    EVALUATION_ROUTE_PREFIX, LEGACY_USER_ACTIVITY_PATH, NAV_PATHS, first_enabled_service_path, requires_admin,
    resolve_service_id_for_pathname,
)
from src.data.ai_evaluation_access import can_evaluate
from config.client_services import is_service_dummy, is_service_enabled
from src.utils.logger import get_logger

logger = get_logger(__name__)


def register_access_control_callbacks(app: dash.Dash) -> None:
    """Register the centralized route guard callback."""

    @app.callback(
        Output("_pages_location", "pathname"),
        Input("_pages_location", "pathname"),
        State("user-info-store", "data"),
        State("client-selector", "value"),
    )
    def guard_route(pathname, user_data, selected_client):
        if not user_data:
            raise PreventUpdate

        rel_path = dash.strip_relative_path(pathname) or ""
        # The selector is admin-only in the UI, but the value it carries comes from the
        # browser: only honour a client the user is actually granted.
        user_clients = allowed_clients(user_data)
        effective_client = selected_client if selected_client in user_clients else (
            user_clients[0] if user_clients else None
        )

        def _fallback():
            target = first_enabled_service_path(effective_client)
            return dash.get_relative_path(target) if target else dash.get_relative_path("/sin-servicios")

        if rel_path == "":
            target = first_enabled_service_path(effective_client)
            if target is None:
                return dash.get_relative_path("/sin-servicios")
            return dash.get_relative_path(target)

        if rel_path.startswith("admin"):
            if not is_admin(user_data):
                logger.warning(f"Blocked non-admin access to '{rel_path}' for user {user_data.get('username')}")
                return _fallback()
            if rel_path == LEGACY_USER_ACTIVITY_PATH.strip("/"):
                # Renamed section: only the pathname changes, so the Location keeps its
                # `search` and bookmarks such as ?client=cda&period=7 survive the redirect.
                return dash.get_relative_path(NAV_PATHS["admin-user-registry"])
            raise PreventUpdate

        if rel_path == EVALUATION_ROUTE_PREFIX or rel_path.startswith(EVALUATION_ROUTE_PREFIX + "/"):
            if not can_evaluate(user_data):
                logger.warning(f"Blocked non-admin access to '{rel_path}' for user {user_data.get('username')}")
                return _fallback()
            raise PreventUpdate

        service_id = resolve_service_id_for_pathname(rel_path)
        if service_id is None:
            # Not a client-service-gated route (e.g. /sin-servicios, unknown path) - leave as-is.
            raise PreventUpdate

        # Admin-only service (the switch: services_registry.ADMIN_ONLY_SERVICES); out of it, the checks below decide.
        if requires_admin(service_id) and not verified_is_admin(user_data):
            logger.warning(f"Blocked non-admin access to '{rel_path}' for user {user_data.get('username')}")
            return _fallback()

        if not is_service_enabled(effective_client, service_id):
            logger.warning(
                f"Blocked access to service '{service_id}' for client '{effective_client}' "
                f"(user {user_data.get('username')})"
            )
            return _fallback()

        if is_service_dummy(effective_client, service_id):
            return dash.get_relative_path("/sin-servicios")

        raise PreventUpdate

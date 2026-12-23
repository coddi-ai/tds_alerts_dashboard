"""
Central nav/service registry.

Single source of truth mapping each client-gated service id to its URL,
label, icon, and parent nav section - used by both the sidebar builder
(dashboard/layout.py) and the centralized route guard
(dashboard/callbacks/access_control_callbacks.py), so the two never drift.

Admin routes (admin-main, admin-user-registry, admin-mailing) are role-gated, not
client-service-gated, and are kept separate from KNOWN_SERVICE_IDS.
"""

from src.i18n import t
from typing import Optional
from urllib.parse import quote, urlencode

import dash

from config.client_services import KNOWN_SERVICE_IDS, is_service_dummy, is_service_enabled

# Nav sections in display order (Reportes before Conexión ERP, per 04_sidebar_menu_reorder). Each service id here must be one of
# config.client_services.KNOWN_SERVICE_IDS. 'predictive' is a section on its
# own, built dynamically per client from the per-component
# `predictive-<component>` service ids (dashboard/layout.py::build_navigation_items),
# not listed here.
SERVICE_SECTIONS = [
    {
        "section": "overview",
        "label": "Resumen",
        "icon": "fas fa-tachometer-alt",
        "services": ["overview-general", "overview-emin-historical"],
    },
    {
        "section": "monitoring",
        "label": "Monitoreo",
        "icon": "fas fa-chart-line",
        "services": [
            "monitoring-alerts", "monitoring-alert-followup", "monitoring-telemetry", "monitoring-oil",
            "monitoring-mantenciones", "monitoring-operation-performance",
        ],
    },
    {
        "section": "agents",
        "label": "Agentes",
        "icon": "fas fa-robot",
        "services": ["agents-campbell-ai", "agents-troubleshooting"],
    },
    {
        "section": "reporting",
        "label": "Reportes",
        "icon": "fas fa-file-alt",
        "services": ["reporting-main", "reporting-informe-falla"],
    },
    {
        "section": "integration",
        "label": "Conexión ERP",
        "icon": "fas fa-plug",
        "services": ["integration-validacion-avisos", "integration-seguimiento-avisos"],
    },
]

SERVICE_LABELS = {
    "overview-general": "General",
    "overview-emin-historical": "Histórico de flota · Beta",
    "monitoring-alerts": "Alertas",
    "monitoring-alert-followup": "Seguimiento de alertas",
    "monitoring-telemetry": "Telemetría",
    "monitoring-oil": "Aceite",
    "monitoring-mantenciones": "Informe de confiabilidad",
    "monitoring-operation-performance": "Operación y rendimiento",
    "predictive-motor": "Predictivo - Motor",
    "predictive-transmision": "Predictivo - Transmisión",
    "agents-campbell-ai": "Campbell AI",
    "agents-troubleshooting": "Troubleshooting",
    "integration-validacion-avisos": "Validación de Avisos",
    "integration-seguimiento-avisos": "Seguimiento de Avisos",
    "reporting-main": "Reportabilidad",
    "reporting-informe-falla": "Informe preliminar de falla",
}

# service id / admin nav id -> URL path.
NAV_PATHS = {
    "overview-general": "/overview/general",
    "overview-emin-historical": "/overview/emin-historical",
    "monitoring-alerts": "/monitoring/alerts",
    "monitoring-alert-followup": "/monitoring/alert-followup",
    "monitoring-telemetry": "/monitoring/telemetry",
    "monitoring-oil": "/monitoring/oil",
    "monitoring-mantenciones": "/monitoring/mantenciones",
    "monitoring-operation-performance": "/monitoring/operation-and-performance",
    "predictive-motor": "/predictive/motor",
    "predictive-transmision": "/predictive/transmision",
    "agents-campbell-ai": "/agents/campbell-ai",
    "agents-troubleshooting": "/agents/troubleshooting",
    "integration-validacion-avisos": "/integration/validacion-avisos",
    "integration-seguimiento-avisos": "/integration/seguimiento-avisos",
    "reporting-main": "/reporting",
    "reporting-informe-falla": "/reporting/informe-falla",
    "admin-main": "/admin",
    "admin-user-registry": "/admin/actividad-usuarios",   # renamed from /admin/registro-usuarios (redirected)
    "admin-mailing": "/admin/mailing",
    "evaluation-oil": "/evaluation/oil",                  # Evaluación IA: role-gated like admin, not a client service
}

# One Font Awesome icon per sidebar link. Every entry is unique, and none repeats a
# section icon (SERVICE_SECTIONS plus the predictive/admin sections built in
# dashboard/layout.py), so a link is never mistaken for its own section in the rail.
NAV_ICONS = {
    "overview-general": "fas fa-th-large",
    "overview-emin-historical": "fas fa-history",
    "monitoring-alerts": "fas fa-bell",
    "monitoring-alert-followup": "fas fa-clipboard-check",
    "monitoring-telemetry": "fas fa-wave-square",
    "monitoring-oil": "fas fa-oil-can",
    "monitoring-mantenciones": "fas fa-tools",
    "monitoring-operation-performance": "fas fa-truck-moving",
    "predictive-motor": "fas fa-cog",
    "predictive-transmision": "fas fa-exchange-alt",
    "agents-campbell-ai": "fas fa-comments",
    "agents-troubleshooting": "fas fa-stethoscope",
    "integration-validacion-avisos": "fas fa-check-double",
    "integration-seguimiento-avisos": "fas fa-route",
    "reporting-main": "fas fa-chart-pie",
    "reporting-informe-falla": "fas fa-diagram-project",   # el mismo del titulo de la pagina
    "admin-main": "fas fa-sliders-h",
    "admin-user-registry": "fas fa-users",
    "admin-mailing": "fas fa-envelope",
    "evaluation-oil": "fas fa-star-half-alt",
}

# Evaluación IA (AI evaluation of reports): a sidebar section of its own, last, below Administración. Like the admin routes it is
# gated by role (dashboard/callbacks/access_control_callbacks.py, src/data/ai_evaluation_access.py), not by client services, so it is
# not in SERVICE_SECTIONS, KNOWN_SERVICE_IDS or client_services.json.
EVALUATION_SECTION = "evaluation"
EVALUATION_SECTION_ICON = "fas fa-clipboard-list"
EVALUATION_ROUTE_PREFIX = "evaluation"
EVALUATION_NAV_IDS = ("evaluation-oil",)

# --- Admin-only services: THE switch ----------------------------------------------------------------------------------
# A service listed here is shown only to admins (role "admin" in config/users.py), on top of being enabled for the
# client (config/client_services.json). Every check reads this set through `requires_admin` below, so this is the one
# line to edit; nothing else in the code changes:
#   - sidebar: the entry is hidden from anyone else (dashboard/layout.py::build_navigation_items)
#   - route guard: anyone else who types the URL is sent away (dashboard/callbacks/access_control_callbacks.py)
#   - page and callbacks: re-check the role on the server, from the verified session, never the role the browser
#     sends (dashboard.auth.verified_is_admin). Only Operación y rendimiento has these two checks so far
#     (dashboard/pages/monitoring_operation_performance.py, dashboard/callbacks/operation_performance_callbacks.py)
#   - landing: never the first page shown after login (first_enabled_service_path), who is landing is not known there
#
# To open a service to EVERY user of the clients that have it: delete its line (none left: `frozenset()`).
#   1. Which clients have it is still decided by config/client_services.json, as for any other service.
#   2. Update its text in the Campbell AI guide, src/campbell_ai/prompts/dashboard_guide.md. Operación y rendimiento
#      read "(solo empresas con este módulo, hoy CDA y Capstone)" before it was made admin-only.
#      tests/test_operation_performance.py::test_the_campbell_guide_follows_the_switch fails until the guide matches.
#   3. A client user then sees only the units approved for them (src/data/unit_filter.py); that is already applied.
# To make another service admin-only: add its id. Sidebar, route guard and landing follow at once; give its page and
# callbacks the server-side re-check too (see the two Operación y rendimiento files above).
ADMIN_ONLY_SERVICES = frozenset({
    "monitoring-operation-performance",     # Operación y rendimiento
})


def requires_admin(service_id: Optional[str]) -> bool:
    """True while the service is shown only to admins (ADMIN_ONLY_SERVICES, the switch above)."""
    return service_id in ADMIN_ONLY_SERVICES

# Route guard resolution: stripped pathname ('dash.strip_relative_path' form,
# no leading/trailing slash) -> service id.
SERVICE_EXACT_ROUTES = {
    "overview/general": "overview-general",
    "overview/emin-historical": "overview-emin-historical",
    "monitoring/alerts": "monitoring-alerts",
    "monitoring/alert-followup": "monitoring-alert-followup",
    "monitoring/telemetry": "monitoring-telemetry",
    "monitoring/oil": "monitoring-oil",
    "monitoring/mantenciones": "monitoring-mantenciones",
    "monitoring/operation-and-performance": "monitoring-operation-performance",
    "agents/campbell-ai": "agents-campbell-ai",
    "agents/troubleshooting": "agents-troubleshooting",
    "integration/validacion-avisos": "integration-validacion-avisos",
    "integration/seguimiento-avisos": "integration-seguimiento-avisos",
    "reporting": "reporting-main",
    "reporting/informe-falla": "reporting-informe-falla",
}


# The admin "Registro de Usuarios" section was renamed "Actividad de Usuarios" (TR-7): the old
# route still resolves and redirects here, query string included, so bookmarks keep working.
LEGACY_USER_ACTIVITY_PATH = "/admin/registro-usuarios"


# Unit Summary drill-down (Phase 2, documentation/general/general_specs/
# 02_unit_summary_navigation_shell.md) - not a sidebar nav item (reached
# only via a Fleet Overview card or lateral nav within the view itself), so
# it's kept out of NAV_PATHS/SERVICE_LABELS, but it's gated by the same
# 'overview-general' service as its parent view (see
# resolve_service_id_for_pathname below).
UNIT_SUMMARY_PATH_TEMPLATE = "/overview/unit/<unit_id>"


def section_label(section_id: str) -> str:
    """Translated label of a nav section (the Spanish source text is in SERVICE_SECTIONS)."""
    return t(f"nav.section.{section_id}")


def service_label(service_id: str) -> str:
    """Translated label of a nav item (the Spanish source text is in SERVICE_LABELS)."""
    return t(f"nav.service.{service_id}")


def nav_path(nav_id: str) -> str:
    """Resolve a nav-item id to its URL path (predictive component ids are dynamic)."""
    if nav_id.startswith("predictive-"):
        return f"/predictive/{nav_id.split('predictive-', 1)[1]}"
    return NAV_PATHS[nav_id]


def nav_icon(nav_id: str) -> str:
    """Icon of a sidebar link; a predictive component added later still gets a neutral one."""
    return NAV_ICONS.get(nav_id, "fas fa-microchip")


def nav_id_for_pathname(pathname: Optional[str]) -> Optional[str]:
    """
    Sidebar link that "owns" a URL, for the active-link indicator.

    A page listed in the sidebar owns its own path. A drill-down that no link
    points at falls to the link of the service that gates it (see
    resolve_service_id_for_pathname), so a unit's Unit Summary keeps
    Resumen > General highlighted. Anything else (e.g. /sin-servicios) owns none.
    """
    if not pathname:
        return None
    try:
        rel_path = dash.strip_relative_path(pathname) or ""
    except AttributeError:  # no Dash app yet (unit tests), same fallback as relative_path()
        rel_path = pathname.strip("/")
    for nav_id, path in NAV_PATHS.items():
        if rel_path == path.strip("/"):
            return nav_id
    return resolve_service_id_for_pathname(rel_path)


def unit_summary_path(unit_id: str) -> str:
    """URL for a unit's Unit Summary drill-down (Phase 2). `unit_id` is
    quoted since raw unit identifiers (e.g. from Alerts/Telemetry) aren't
    guaranteed to be URL-safe as-is."""
    return f"/overview/unit/{quote(str(unit_id), safe='')}"


def _path_with_query(path: str, **params: str) -> str:
    """`path?a=1&b=2`, every value percent-encoded (unit ids, alert ids and components are
    not guaranteed to be URL-safe as they are)."""
    return f"{path}?{urlencode(params, quote_via=quote)}"


# Drill-downs from the Unit Detail into a technique's own tab. Each target page reads these query
# parameters when it is built and opens with them applied (and visible), so the user can change
# them afterwards; no other filter is set.

def alerts_unit_path(unit_id: str) -> str:
    """Monitoreo > Alertas > General, filtered to one unit."""
    return _path_with_query(NAV_PATHS["monitoring-alerts"], unit=str(unit_id))


def alert_detail_path(alert_id: str) -> str:
    """Monitoreo > Alertas > Vista Detallada, with one alert open."""
    return _path_with_query(NAV_PATHS["monitoring-alerts"], alert=str(alert_id))


def oil_evidence_path(unit_id: str, component: str) -> str:
    """Monitoreo > Aceite > Detalle de Reporte, for one unit and component (`component` is the
    oil data's own component name). The report opens on its latest sample."""
    return _path_with_query(NAV_PATHS["monitoring-oil"], unit=str(unit_id), component=str(component))


def predictive_detail_path(component: str, unit_id: str) -> str:
    """Predictivo > <component> > Evidencia, for one unit (the component is the page)."""
    return _path_with_query(nav_path(f"predictive-{component}"), unit=str(unit_id))


def relative_path(path: str) -> str:
    """`dash.get_relative_path`, tolerant of running before the Dash app
    singleton exists (e.g. unit tests that call the card/page builders
    directly without booting the full app via dashboard/app.py) - falls
    back to the raw path, which is exactly what `get_relative_path` would
    return whenever DASH_PATH_PREFIX is unset (the common case)."""
    try:
        return dash.get_relative_path(path)
    except AttributeError:
        return path


def resolve_service_id_for_pathname(rel_path: str) -> Optional[str]:
    """
    Resolve a stripped pathname (as returned by dash.strip_relative_path) to
    a service id, or None if it isn't a client-service-gated route.

    /predictive/<component> resolves to its own `predictive-<component>`
    service id, one per component, so access can be granted independently
    per component instead of via a single umbrella service.

    /overview/unit/<unit_id> (Phase 2's Unit Summary) resolves to the same
    'overview-general' service as the Fleet Overview it drills down from -
    a client without Fleet Overview enabled can't reach a unit's summary
    either.
    """
    if rel_path in SERVICE_EXACT_ROUTES:
        return SERVICE_EXACT_ROUTES[rel_path]

    if rel_path.startswith("predictive/"):
        component = rel_path.split("/", 2)[1]
        if component:
            return f"predictive-{component}"

    if rel_path.startswith("overview/unit/"):
        return "overview-general"

    return None


def first_enabled_service_path(client_id: str) -> Optional[str]:
    """
    First enabled, non-dummy service's path for a client, in canonical
    order, or None if none qualify. Dummy services are skipped here since
    landing on one would just bounce straight to /sin-servicios anyway (see
    access_control_callbacks.py). Admin-only services (requires_admin) are
    skipped too: who is landing is not known here.
    """
    for service_id in KNOWN_SERVICE_IDS:
        if requires_admin(service_id):
            continue
        if is_service_enabled(client_id, service_id) and not is_service_dummy(client_id, service_id):
            return NAV_PATHS[service_id]
    return None

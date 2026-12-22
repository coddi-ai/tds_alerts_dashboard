"""
Main Dash application for Multi-Technical-Alerts dashboard.

Run this file to start the dashboard server.
"""

import sys
import os
from pathlib import Path
import logging

# Add project root to Python path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler('logs/dashboard.log')
    ]
)

logger = logging.getLogger(__name__)

import dash
import dash_bootstrap_components as dbc
from flask import request, send_from_directory
from dashboard.layout import create_app_layout
from dashboard.callbacks.auth_callbacks import register_auth_callbacks
from dashboard.callbacks.navigation_callbacks import register_navigation_callbacks
from dashboard.callbacks.limits_callbacks import register_limits_callbacks
from dashboard.callbacks.machines_callbacks import register_machines_callbacks
from dashboard.callbacks.reports_callbacks import register_reports_callbacks
from dashboard.callbacks.oil_report_pdf_callbacks import register_oil_report_pdf_callbacks
from dashboard.callbacks.fleet_summary_pdf_callbacks import register_fleet_summary_pdf_callbacks
from dashboard.callbacks.lab_compliance_pdf_callbacks import register_lab_compliance_pdf_callbacks
from dashboard.callbacks.component_analysis_pdf_callbacks import register_component_analysis_pdf_callbacks
from dashboard.callbacks.frequency_callbacks import register_frequency_callbacks
from dashboard.callbacks.frequency_pdf_callbacks import register_frequency_pdf_callbacks
from dashboard.callbacks.component_analysis_callbacks import register_component_analysis_callbacks
from dashboard.callbacks.mantenciones_general_callbacks import register_mantenciones_general_callbacks
from dashboard.callbacks.overview_general_callbacks import register_overview_general_callbacks
from dashboard.callbacks.emin_historical_callbacks import register_emin_historical_callbacks
from dashboard.callbacks.unit_summary_callbacks import register_unit_summary_callbacks
from dashboard.components.language_selector import register_language_callbacks

# Import alerts callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.alerts_callbacks

# Alerts V2: detail sub-tab switch (the V2 page itself is released by config/alerts_v2.yaml)
import dashboard.callbacks.alerts_v2_callbacks

# Import telemetry health callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.telemetry_callbacks

# Import oil callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.oil_callbacks

# Import Operación y rendimiento callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.operation_performance_callbacks

# "Fuentes de Datos" popover of the remaining pages (auto-registered on import)
import dashboard.callbacks.data_sources_callbacks

# Import lab compliance callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.lab_compliance_callbacks

# Import menace control callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.menace_control_callbacks

# Import hot sheet callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.hot_sheet_callbacks

# Import Conexión ERP callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.integration_avisos_callbacks

# Import Seguimiento de alertas callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.alert_followup_callbacks

# Import Evaluación IA callbacks (uses @callback decorator, auto-registered on import)
import dashboard.callbacks.ai_evaluation_callbacks

# Import health index callbacks module
from dashboard.callbacks.health_index_callbacks import register_health_index_callbacks


# Import predictive callbacks
from dashboard.callbacks.predictive_callbacks import register_callbacks as register_predictive_callbacks
from dashboard.callbacks.predictive_downloads_callbacks import register_predictive_downloads_callbacks
from dashboard.campbell_ai.callbacks import register_campbell_ai_callbacks
from dashboard.campbell_ai.stream import register_campbell_ai_stream
from config.settings import get_settings

# Import component hours callbacks
from dashboard.callbacks.component_hours_callbacks import register_component_hours_callbacks

# Import predictive pages callbacks (reactive content for /predictive/* pages)
from dashboard.callbacks.predictive_pages_callbacks import register_predictive_pages_callbacks

# Import admin callbacks (login events chart)
from dashboard.callbacks.admin_callbacks import register_admin_callbacks
from dashboard.callbacks.mailing_callbacks import register_mailing_callbacks

# Page-view capture (TR-6): Flask hook on the callback endpoint; on by default, AUTH_EVENTS_PAGE_VIEWS=0 turns it off
from dashboard.page_view_capture import register_page_view_capture

# Import the centralized route guard (role + client-service route protection)
from dashboard.callbacks.access_control_callbacks import register_access_control_callbacks

# Import the reactive sidebar (re-renders nav when the selected client changes)
from dashboard.callbacks.sidebar_callbacks import register_sidebar_callbacks

# Limited-view notice of the temporary unit filter (config/unit_filter.yaml)
from dashboard.callbacks.unit_filter_callbacks import register_unit_filter_callbacks

# Troubleshooting agent tab (card callback + signed handoff route to the agent)
from dashboard.callbacks.troubleshooting_callbacks import register_troubleshooting_callbacks
from dashboard.troubleshooting_handoff import register_troubleshooting_handoff

# Reportabilidad: S3 report browser + Flask route that streams each PDF
from dashboard.callbacks.reporting_callbacks import register_reporting_callbacks
from dashboard.report_files import register_report_files

# Informe preliminar de falla: formulario, generacion en segundo plano (src/informe_falla) y ruta Flask que entrega el PDF
from dashboard.callbacks.informe_falla_callbacks import register_informe_falla_callbacks
from dashboard.informe_falla_files import register_informe_falla_files

# Validate the client service register at startup - critical structural
# errors raise (fail fast); field-level issues are logged, not fatal.
from config.client_services import validate_startup_config
validate_startup_config()

# The temporary unit filter (config/unit_filter.yaml): read once at start-up so a broken file stops the app here,
# not at the first request. Logs which clients are narrowed to which units. A missing file just means "no filter".
from src.data import unit_filter
unit_filter.validate_startup_config()


def normalize_prefix(prefix: str | None) -> str:
    """
    Normalizes a URL prefix for Dash:
    - None / empty → "/"
    - ensures leading slash
    - ensures trailing slash
    """
    if not prefix:
        return "/"

    prefix = prefix.strip()

    if not prefix.startswith("/"):
        prefix = f"/{prefix}"
    if not prefix.endswith("/"):
        prefix = f"{prefix}/"

    return prefix

PATH_PREFIX = normalize_prefix(os.getenv("DASH_PATH_PREFIX"))

# Initialize Dash app with Bootstrap theme
app = dash.Dash(
    __name__,
    # Per-request UI strings for clientside JS (language comes from the cookie); loaded ahead
    # of the app's own assets so `window.appI18n.messages` exists when callbacks first run.
    external_scripts=[{"src": f"{PATH_PREFIX}_i18n/messages.js"}],
    use_pages=True,
    pages_folder="",  # Pages are registered explicitly below, no folder auto-discovery
    external_stylesheets=[dbc.themes.BOOTSTRAP, dbc.icons.FONT_AWESOME],
    suppress_callback_exceptions=True,
    title="CODDI ASSET HEALTH",
    url_base_pathname=PATH_PREFIX,
    serve_locally=True
)

# Campbell AI inherits the authenticated dashboard identity from this signed session.
app.server.secret_key = get_settings().secret_key
app.server.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
)

# Explicit WSGI export for Gunicorn and other production servers.
server = app.server

# Import page modules so their dash.register_page() calls run (must happen
# after the app is created since register_page() looks up the active app).
import dashboard.pages.index
import dashboard.pages.overview_general
import dashboard.pages.overview_emin_historical
import dashboard.pages.overview_unit_summary
import dashboard.pages.monitoring_alerts
import dashboard.pages.monitoring_alert_followup
import dashboard.pages.monitoring_telemetry
import dashboard.pages.monitoring_oil
import dashboard.pages.monitoring_mantenciones
import dashboard.pages.monitoring_operation_performance
import dashboard.pages.predictive_motor
import dashboard.pages.predictive_transmision
import dashboard.pages.agents_campbell_ai
import dashboard.pages.agents_troubleshooting
import dashboard.pages.integration_validacion_avisos
import dashboard.pages.integration_seguimiento_avisos
import dashboard.pages.reporting_main
import dashboard.pages.reporting_informe_falla
import dashboard.pages.admin_main
import dashboard.pages.admin_user_registry
import dashboard.pages.admin_mailing
import dashboard.pages.evaluation_oil
import dashboard.pages.no_services

# Set app layout
#
# El callable, no su resultado: Dash lo invoca en cada peticion de `_dash-layout`, y eso es
# lo que le permite a `user-info-store` nacer con la identidad de la sesion de Flask activa.
# Evaluado una sola vez al importar no habria request desde el cual leerla, y toda pestana
# nueva arrancaria sin identidad. Reconstruirlo cuesta ~0.3 ms.
app.layout = create_app_layout

@app.server.route(f"{PATH_PREFIX}_i18n/messages.js")
def i18n_messages_script():
    """JS strings for the language of the requesting browser (see src/i18n.js_messages)."""
    from flask import Response
    import json as _json

    from src.i18n import current_language, js_messages

    body = (
        "window.appI18n = window.appI18n || {};\n"
        f"window.appI18n.language = {_json.dumps(current_language())};\n"
        f"window.appI18n.messages = {_json.dumps(js_messages(), ensure_ascii=True)};\n"
    )
    return Response(body, mimetype="application/javascript")


# Add health check endpoint for ALB
@app.server.route('/alerts-dashboard/health')
def health_check():
    return {'status': 'healthy'}, 200

# Add route to serve client logos from dashboard/logos/
@app.server.route('/logos/<path:filename>')
def serve_logo(filename):
    """
    Serve client logo files from dashboard/logos/ directory.
    
    Args:
        filename: Logo filename (e.g., 'enex.png')
    
    Returns:
        Logo file or 404 if not found
    """
    logos_dir = Path(__file__).parent / 'logos'
    logger.info(f"Serving logo file: {filename} from {logos_dir}")
    
    try:
        return send_from_directory(logos_dir, filename)
    except FileNotFoundError:
        logger.warning(f"Logo file not found: {filename}")
        # Return 404 - the callback will handle hiding the logo
        return "Logo not found", 404

# Register all callbacks
register_auth_callbacks(app)
register_language_callbacks(app)
register_navigation_callbacks(app)
register_limits_callbacks(app)
register_machines_callbacks(app)
register_reports_callbacks(app)
register_oil_report_pdf_callbacks(app)
register_fleet_summary_pdf_callbacks(app)
register_lab_compliance_pdf_callbacks(app)
register_component_analysis_pdf_callbacks(app)
register_frequency_callbacks(app)
register_frequency_pdf_callbacks(app)
register_component_analysis_callbacks(app)
register_mantenciones_general_callbacks(app)
register_overview_general_callbacks(app)
register_emin_historical_callbacks(app)
register_unit_summary_callbacks(app)
register_health_index_callbacks(app)
register_predictive_callbacks(app)
register_predictive_downloads_callbacks(app)
register_component_hours_callbacks(app)
register_predictive_pages_callbacks(app)
register_campbell_ai_callbacks(app)
# Same-origin SSE proxy for progressive Campbell AI answers; inert unless
# CAMPBELL_AI_STREAMING is enabled.
register_campbell_ai_stream(app)
register_admin_callbacks(app)
register_mailing_callbacks(app)
register_access_control_callbacks(app)
# One page_view event per page/tab opening of a signed-in user, buffered and written in batches.
register_page_view_capture(app)
register_sidebar_callbacks(app)
register_unit_filter_callbacks(app)
register_troubleshooting_callbacks(app)
# Flask route {PATH_PREFIX}handoff/troubleshooting: signs the agent token on click.
register_troubleshooting_handoff(app)
register_reporting_callbacks(app)
register_informe_falla_callbacks(app)
# Flask route {PATH_PREFIX}reports/file: re-checks access and streams the PDF from S3.
register_report_files(app)
# Flask route {PATH_PREFIX}informe-falla/file: re-checks access and serves a generated informe preliminar PDF.
register_informe_falla_files(app)

# Automatic alert-summary emails (Capstone weekly Wednesday 08:30, Emin weekly Wednesday 12:30, America/Santiago).
# Only in production (DEPLOY_STATUS); MAILING_SCHEDULER_ENABLED=false also turns it off there.
# Several workers are safe (persisted marker). Not started when the module is imported by the test suite.
if "pytest" not in sys.modules:
    from src.mailing import start_mailing_scheduler
    start_mailing_scheduler()

# Alert partitioner (weekly Parquet partitions + S3 sync): the app runs it itself, in the background, so its
# schedule lives next to the mailing one and the e-mail can wait for it. Every day at 08:00, 12:00, 16:00 and 20:00
# (America/Santiago) for every client with a consolidated CSV: each run compares the CSV with the partitions and
# repairs what differs. The alert-summary e-mail (Capstone 08:30, Emin 12:30) only goes out if the run just before
# it finished OK and found its client complete. Runs `scripts/partition_alerts.py` in a subprocess, so it never
# blocks a request. Same rules as the mailing scheduler: production only, a persisted marker makes each run happen
# once across workers/restarts.
# ALERT_PARTITIONS_SCHEDULER_ENABLED=false turns it off. See src/data/partition_scheduler.py.
if "pytest" not in sys.modules:
    from src.data.partition_scheduler import start_partition_scheduler
    # The same scheduler also builds the General tab's golden file (scripts/build_fleet_status.py) every day
    # at 10:30, half an hour after the 10:00 source update. (The build for a start that finds the file missing
    # is below, after the S3 mirror.)
    start_partition_scheduler()


@app.server.after_request
def _do_not_cache_the_app_shell(response):
    """Keep the page and the callback graph out of every cache; keep assets in.

    Dash already cache-busts files under `assets/` by appending the file's mtime to
    their URL, so a deploy gives them fresh URLs. That only helps if the browser
    re-fetches the *page* carrying those URLs — and the index was going out with no
    cache headers at all, which leaves browsers and proxies free to apply heuristic
    caching. The result after an update is a stale page asking for the previous build's
    JavaScript, against a server running the new callbacks: clientside functions that no
    longer exist, callbacks wired to components that moved. It looks like the app is
    broken, and a hard reload "fixes" it, which is the tell.

    Three things must never be cached, all of them descriptions of the current build:
    the index, the layout, and the dependency graph. Everything else — the fingerprinted
    assets and the bundled component libraries — is safe to cache and worth caching,
    since those are the large files.
    """
    path = request.path or ""
    never_cache = (
        path in ("/", "")
        or path.endswith("/_dash-layout")
        or path.endswith("/_dash-dependencies")
        or path.endswith("/_dash-update-component")
        # Any page route: this is a multi-page app served from the same shell.
        or not (path.startswith("/assets/") or path.startswith("/_dash-component-suites/"))
    )
    if never_cache:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


if __name__ == '__main__':
    # Get host and port from environment or use defaults
    host = os.getenv('DASHBOARD_HOST', '0.0.0.0')
    port = int(os.getenv('DASHBOARD_PORT', '8080'))
    debug = os.getenv('DEBUG', 'False').lower() == 'true'
    sync_data = os.getenv('SYNC_DATA', 'True').lower() == 'true'

    # Sync data folder from S3 on every startup (unless disabled via SYNC_DATA=False)
    if sync_data:
        data_folder = project_root / 'data'
        logger.info(f"Syncing data folder at: {data_folder}")

        try:
            from src.data.s3_downloader import main as s3_sync
            logger.info("Starting S3 data synchronization...")
            s3_sync()
            logger.info("S3 synchronization completed successfully")
        except ImportError as e:
            logger.error(f"Failed to import s3_downloader: {e}")
            logger.warning("Continuing without S3 sync. Some features may not work.")
        except Exception as e:
            logger.error(f"Error during S3 synchronization: {e}")
            logger.warning("Continuing without S3 sync. Some features may not work.")
    else:
        logger.info("SYNC_DATA is disabled. Skipping S3 sync.")

    # The mirror above deletes every local file S3 does not have, the General tab's golden files included
    # (src/data/fleet_status.py), so build the ones that are missing now - after it, never before - instead of
    # showing "not available" until the next 10:30 run. Only builds what is missing; FLEET_STATUS_SCHEDULER_ENABLED=false
    # turns it off.
    from src.data.partition_scheduler import catch_up_fleet_status
    catch_up_fleet_status()

    # Hour-meter pipeline (script A): builds data/auxiliar/golden/{client}/{hourmeter_daily,sampling_frequency}.parquet
    # that the Panel de Frecuencia's "Horas" mode reads. Starts here for the same reason as the line above: the mirror
    # would delete its outputs, so the first run (at start) must come after it. Then every scheduleMinutes and once after
    # midnight (config/hourmeter.yaml), in a subprocess so a request never waits for it.
    # HOURMETER_SCHEDULER_ENABLED=false turns it off. See src/data/hourmeter_scheduler.py.
    from src.data.hourmeter_scheduler import start_hourmeter_scheduler
    start_hourmeter_scheduler()
    
    # Run server
    logger.info("Starting Multi-Technical-Alerts Dashboard...")
    logger.info(f"Dashboard accessible at http://{host}:{port}")
    
    app.run(
        host=host,
        port=port,
        debug=debug,
        threaded=True,
    )

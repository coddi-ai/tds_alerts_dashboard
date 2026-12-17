"""
Configuration for the mailing service: recipient registry, schedules and environment.

Everything a person may need to edit lives here: who receives what, and when.
Nothing in this module talks to the network.

Client keys match the identifiers of the per-client configuration (``config/clients/*.yaml``
``client_id``), lower-case. The dashboard's selector uses upper-case values (``EMIN``,
``CAPSTONE``); every public operation normalises with :func:`normalize_client`.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Recipients (hardcoded on purpose: no database)
# ---------------------------------------------------------------------------

MAILING_RECIPIENTS: Dict[str, List[dict]] = {
    "emin": [
        {"name": "Diego Contreras", "email": "dcontrerasr@emin.cl", "send_email": True},
        {"name": "Felipe Cubillos", "email": "fcubillos@emin.cl", "send_email": True},
        {"name": "Sergio Suarez", "email": "ssuarezp@emin.cl", "send_email": True},
    ],
    "capstone": [
        {"name": "Martina Olivares", "email": "Martina.Olivares@capstonecopper.com", "send_email": True},
        {"name": "Rodrigo Gonzalez", "email": "rodrigo.gonzalez@capstonecopper.com", "send_email": True},
        {"name": "Michael Rojas", "email": "michael.rojas@capstonecopper.com", "send_email": True},
        {"name": "Juan Avello", "email": "juan.avello@capstonecopper.com", "send_email": True},
        {"name": "Hector Sanchez", "email": "hector.sanchez@capstonecopper.com", "send_email": True},
        {"name": "Marco Chanes", "email": "Marco.Chanes@capstonecopper.com", "send_email": True},
        {"name": "Kevin Tapia", "email": "Kevin.Tapia@capstonecopper.com", "send_email": True},
        {"name": "Robert Lobos", "email": "Robert.Lobos@capstonecopper.com", "send_email": True},
        {"name": "Benito Gonzalez", "email": "Benito.Gonzalez@capstonecopper.com", "send_email": True},
        {"name": "Milya Bordones", "email": "milya.bordones@capstonecopper.com", "send_email": True},
    ],
}

CODDI_RECIPIENTS: Dict[str, List[dict]] = {
    "technical": [
        {"name": "Equipo Técnico", "email": "tds@coddi.ai", "send_email": True},
        # `optional`: selected by default and always in the scheduled send, but the admin can uncheck
        # it for a manual send. The contacts without it are locked (always included).
        {"name": "Warren", "email": "warren@coddi.ai", "send_email": True, "optional": True},
    ],
    "management": [
        {"name": "Eduardo", "email": "eduardo@coddi.ai", "send_email": True},
        {"name": "Pedro", "email": "pedro@coddi.ai", "send_email": True},
    ],
}

# Recipient groups, in display order. The value is the label shown in the admin screen.
GROUP_CLIENT = "client"
GROUP_TECHNICAL = "coddi_technical"
GROUP_MANAGEMENT = "coddi_management"
GROUP_ORDER = (GROUP_CLIENT, GROUP_TECHNICAL, GROUP_MANAGEMENT)

# ---------------------------------------------------------------------------
# Schedules
# ---------------------------------------------------------------------------

MAILING_TIMEZONE = "America/Santiago"

# The schedules live in code ON PURPOSE: they cannot be overridden from `.env`, the UI or a local
# file. A temporary test schedule must never be committed (manual send is the way to test; a test
# in tests/test_mailing.py guards these exact values).
MAILING_SCHEDULES: Dict[str, dict] = {
    # EMIN is WEEKLY, like capstone (ticket 05). It used to be daily ("the previous calendar day") and
    # went out empty: EMIN's alerts reach the server with a median delay of ~53 h (34 h at best; of 35
    # new alerts measured, only 2 were there the next morning), so the previous day was empty at send
    # time almost every time. A whole previous Monday-Sunday week is what the data can honestly fill.
    # 12:30: EMIN's CSV reaches S3 around 11:10 and the partitioner reconciles at 12:00 (four runs a day,
    # src/data/partition_scheduler.py), so the e-mail leaves that run 30 minutes. It was 12:00, which was the
    # time of the run itself. What keeps the order is MAILING_PARTITION_DEPENDENCY, not the clock.
    "emin": {"frequency": "weekly", "weekday": "wednesday", "time": "12:30"},
    # 08:30: the 08:00 partitioner run follows the 07:00 alert creation by an hour (the capstone CSV lands about
    # 07:30) and leaves the e-mail 30 minutes. The time leaves the partitioner time to finish; it is NOT what keeps
    # the order: see MAILING_PARTITION_DEPENDENCY.
    "capstone": {"frequency": "weekly", "weekday": "wednesday", "time": "08:30"},
}

# The clients whose scheduled e-mail depends on the partitioner. Before building, the scheduled send looks at the
# newest partitioner run scheduled at or before its send time that day (the 08:00 run for capstone's 08:30, the 12:00
# run for EMIN's 12:30): that run must have finished OK AND have found the client's alerts complete in the partitions
# and in S3. Otherwise the e-mail is NOT sent and the reason is logged as an error. No retry.
# A client missing here has no dependency (the check is not made).
MAILING_PARTITION_DEPENDENCY: frozenset = frozenset({"emin", "capstone"})

# Clients whose scheduled e-mail also needs ALERTS to exist: before building, the period's partitions must hold
# at least one alert of the client, otherwise the e-mail is NOT sent (error logged, no retry): the weekly
# alert creation (07:00) either did not run or did not reach the partitions, and an e-mail built on that
# would be the incomplete one of 25/11. Capstone only. EMIN is NOT here on purpose: its alerts are sparse
# and a quiet period is a real result, so it still gets its (empty-state) e-mail; the build logs a WARNING
# with the client and the period whenever an e-mail has zero alerts (alert_summary.build_alert_summary).
# The cost: a week in which capstone truly has zero alerts sends nothing (an error is logged instead).
MAILING_REQUIRE_ALERTS: frozenset = frozenset({"capstone"})

# >>> TEMPORARY, EMIN IN TEST: the SCHEDULED email of these clients goes ONLY to the Coddi technical
# >>> contacts (CODDI_RECIPIENTS["technical"]); no client contact and no Gerencia. Capstone keeps the
# >>> real audience. To put Emin live, make this `frozenset()`. It never affects the manual send,
# >>> where the admin picks the recipients (any registry contact, every environment).
SCHEDULED_TECHNICAL_ONLY_CLIENTS = frozenset({"emin"})

# ---------------------------------------------------------------------------
# One e-mail per high-severity alert (requirement of 2026-12-09, "EMIN: one e-mail per high-severity alert")
# ---------------------------------------------------------------------------

# The clients that get ONE e-mail per alert whose `severity` is `high`. A client that is not listed gets nothing:
# the feature is OFF by default, and turning it on for another client is adding its key here (no code change), as
# long as that client's consolidated_alerts.csv has the `severity` column. The recipients are the ones of the
# client's weekly summary (`recipients.scheduled_emails`), so they follow `SCHEDULED_TECHNICAL_ONLY_CLIENTS` too.
HIGH_SEVERITY_ALERT_CLIENTS: frozenset = frozenset({"emin"})

# The check runs this long after each partitioner slot (08:00, 12:00, 16:00 and 20:00 -> 08:30, 12:30, 16:30 and
# 20:30): the same offset the weekly summary uses. What keeps the order is the partitioner-run gate, not the clock.
HIGH_SEVERITY_CHECK_OFFSET_MINUTES = 30

# The published column and the value that triggers an e-mail. The value is compared ignoring case, accents and
# surrounding spaces; any other value (or an empty one) never triggers one.
HIGH_SEVERITY_COLUMN = "severity"
HIGH_SEVERITY_VALUE = "high"

# Support contact printed in the footer of the e-mail (a `mailto:` link).
HIGH_SEVERITY_SUPPORT_EMAIL = "tds@coddi.ai"


def high_severity_enabled(client: Optional[str]) -> bool:
    """Is the one-e-mail-per-high-severity-alert feature on for this client?"""
    return normalize_client(client) in HIGH_SEVERITY_ALERT_CLIENTS


# ---------------------------------------------------------------------------
# Fleet-history e-mails of EMIN (requirement of 2026-12-09, "weekly e-mails Problemas críticos and Evolución")
# ---------------------------------------------------------------------------

# The clients that get the two weekly fleet-history e-mails. OFF by default: a client that is not listed gets nothing, and
# turning it on for another one is adding its key here (it also needs `daily_scores` objects). The recipients are the ones
# of the client's weekly summary (`recipients.scheduled_emails`), so they follow `SCHEDULED_TECHNICAL_ONLY_CLIENTS` too.
FLEET_HISTORY_CLIENTS: frozenset = frozenset({"emin"})

# Fixed in code on purpose, like MAILING_SCHEDULES (America/Santiago): a test in tests/test_fleet_history_mail.py guards
# these exact values. "critical" = Problemas críticos (Monday), "evolution" = Evolución (Thursday), "probe" = the Monday
# availability probe (sends nothing: records whether the run whose cut is Sunday is published). The footer of each e-mail
# prints its hour from here.
FLEET_HISTORY_SCHEDULES: Dict[str, dict] = {
    "probe": {"weekday": "monday", "time": "08:00"},
    "critical": {"weekday": "monday", "time": "16:30"},
    "evolution": {"weekday": "thursday", "time": "18:00"},
}

# Support contact printed in the footer of both e-mails (a `mailto:` link).
FLEET_HISTORY_SUPPORT_EMAIL = "tds@coddi.ai"


def fleet_history_enabled(client: Optional[str]) -> bool:
    """Are the two fleet-history e-mails on for this client?"""
    return normalize_client(client) in FLEET_HISTORY_CLIENTS


def fleet_history_button_url() -> Optional[str]:
    """Where the e-mails' button goes: the dashboard's home (no deep link to a tab), taken from `DASHBOARD_URL`."""
    return f"{DASHBOARD_URL.rstrip('/')}/" if DASHBOARD_URL else None


# Refresh `data/` from S3 (the app's own startup sync) right before a scheduled email is built, so a
# process that has been up for days does not send a summary from stale files. Failure never blocks
# the email. The app-wide `SYNC_DATA=false` switch also turns it off. See data_sync.py.
SYNC_DATA_BEFORE_SCHEDULED_SEND = True

WEEKDAYS = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
)  # index == datetime.weekday()

# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------

# Public base URL of the dashboard (prefix included). The email button points at its Alertas page.
DASHBOARD_URL = "https://poc.tds.coddi.ai/alerts-dashboard"

# The app's existing environment flag is DEPLOY_STATUS ("POC" = production, anything else or
# unset = non-production). It only changes the default selection of the manual screen, the
# confirmation in the front and the `environment` field of the logs. It never changes who
# receives a scheduled email or who an admin may select.
PRODUCTION_DEPLOY_STATUSES = frozenset({"poc", "production"})

DEFAULT_RETRY_DELAYS: Tuple[float, ...] = (30.0, 120.0, 300.0)  # 3 retries, growing waits
DEFAULT_MANUAL_COOLDOWN_SECONDS = 5.0
DEFAULT_SCHEDULER_POLL_SECONDS = 30.0
DEFAULT_SCHEDULER_GRACE_MINUTES = 15
DEFAULT_LAMBDA_TIMEOUT = (5.0, 60.0)  # (connect, read) seconds; read must stay below the Lambda timeout


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _load_dotenv_once() -> None:
    """Make `.env` visible to `os.environ` when the process was not started with it."""
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True
    try:
        from dotenv import load_dotenv

        load_dotenv(_project_root() / ".env")  # never overrides variables already set
    except Exception:  # noqa: BLE001 - optional convenience
        pass


_DOTENV_LOADED = False


def get_env(name: str, default: Optional[str] = None) -> Optional[str]:
    """Read a setting, tolerating stray whitespace and quotes around the value."""
    _load_dotenv_once()
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().strip('"').strip("'").strip()
    return value if value else default


def env_flag(name: str, default: bool = False) -> bool:
    value = get_env(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on", "si", "sí"}


def get_lambda_function_name() -> Optional[str]:
    """ARN of the email Lambda (`LAMBDA_FUNCTION_NAME`). Never log it or put it in an error."""
    return get_env("LAMBDA_FUNCTION_NAME")


def is_production() -> bool:
    return (get_env("DEPLOY_STATUS", "") or "").lower() in PRODUCTION_DEPLOY_STATUSES


def environment_name() -> str:
    return "production" if is_production() else "development"


def scheduler_disabled_reason() -> Optional[str]:
    """Why the automatic send does not run on this machine, or None when it does.

    The automatic send runs ONLY in production (`DEPLOY_STATUS` = POC / production). Anywhere else
    (a local machine, a development or test server) it never starts, whatever else is configured, so
    a non-production run can never email real people on schedule. In production,
    `MAILING_SCHEDULER_ENABLED=false` still switches it off on that machine.
    """
    if not is_production():
        return "the environment is not production"
    if not env_flag("MAILING_SCHEDULER_ENABLED", True):
        return "MAILING_SCHEDULER_ENABLED=false"
    return None


def scheduler_enabled() -> bool:
    """True only in production (and not switched off). See `scheduler_disabled_reason`."""
    return scheduler_disabled_reason() is None


def get_hostname() -> str:
    """Machine name, logged with every send attempt so the origin of an email can be traced."""
    try:
        return socket.gethostname() or "unknown"
    except OSError:
        return "unknown"


def get_state_dir() -> Path:
    """Where scheduled-send markers live. Must survive restarts and be shared by workers.

    Defaults to ``logs/mailing``: ``logs/`` is a mounted volume in docker-compose.
    """
    configured = get_env("MAILING_STATE_DIR")
    path = Path(configured) if configured else _project_root() / "logs" / "mailing"
    return path


def _float_list(raw: Optional[str], default: Tuple[float, ...]) -> Tuple[float, ...]:
    if not raw:
        return default
    try:
        values = tuple(float(part) for part in raw.split(",") if part.strip())
    except ValueError:
        return default
    return values or default


def get_retry_delays() -> Tuple[float, ...]:
    """Seconds to wait before each retry of a scheduled send (its length = retries)."""
    return _float_list(get_env("MAILING_RETRY_DELAYS"), DEFAULT_RETRY_DELAYS)


def get_manual_cooldown_seconds() -> float:
    raw = get_env("MAILING_MANUAL_COOLDOWN_SECONDS")
    try:
        return max(0.0, float(raw)) if raw is not None else DEFAULT_MANUAL_COOLDOWN_SECONDS
    except ValueError:
        return DEFAULT_MANUAL_COOLDOWN_SECONDS


def get_scheduler_grace_minutes() -> int:
    raw = get_env("MAILING_SCHEDULER_GRACE_MINUTES")
    try:
        return max(0, int(raw)) if raw is not None else DEFAULT_SCHEDULER_GRACE_MINUTES
    except ValueError:
        return DEFAULT_SCHEDULER_GRACE_MINUTES


CLIENT_DISPLAY_NAMES = {"emin": "Emin", "capstone": "Capstone"}


def client_display_name(client: Optional[str]) -> str:
    """`emin` -> `Emin`; a client without a nice name keeps the dashboard's upper-case id."""
    key = normalize_client(client)
    return CLIENT_DISPLAY_NAMES.get(key, key.upper())


def normalize_client(client: Optional[str]) -> str:
    """`EMIN`, ` emin ` and `emin` are the same client."""
    return (client or "").strip().lower()


def get_schedule(client: str) -> Optional[dict]:
    return MAILING_SCHEDULES.get(normalize_client(client))

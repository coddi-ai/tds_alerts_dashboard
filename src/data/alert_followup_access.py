"""Who is saving a response, and under which role (spec §4.6). Everything here is decided on the server.

The role is never chosen on the screen and never read from what the browser sends: the user is resolved from the
Flask session (or the signed identity proof), the role comes from the registry (``user_type`` ``internal`` -> CODDI,
``client`` -> Client) and, for a user the registry does not know, from the server-side user table (``admin`` -> CODDI).
The client is the one the user may use; a value tampered with in the page cannot widen it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from config.client_services import is_service_enabled
from src.data.alert_followup_config import SERVICE_ID

logger = logging.getLogger(__name__)

ROLE_CODDI = "coddi"
ROLE_CLIENT = "client"


@dataclass(frozen=True)
class Actor:
    username: str
    role: str       # "coddi" | "client"


def resolve_actor(user_data: Optional[dict]) -> Optional[Actor]:
    """The authenticated user and their role, or ``None`` when the identity cannot be verified."""
    from config.users import USERS
    from dashboard.auth import resolve_authenticated_username
    from src.auth_events.registry import get_registry_or_none, resolve_user

    username = resolve_authenticated_username(user_data)
    if not username:
        return None
    user_type = "unmapped"
    try:
        user_type, _ = resolve_user(get_registry_or_none(), username)
    except Exception:  # noqa: BLE001 - an unreachable registry falls back to the user table
        logger.warning("alert follow-up: the user registry could not be read; using the user table")
    if user_type == "internal":
        return Actor(username, ROLE_CODDI)
    if user_type == "client":
        return Actor(username, ROLE_CLIENT)
    return Actor(username, ROLE_CODDI if (USERS.get(username) or {}).get("role") == "admin" else ROLE_CLIENT)


def resolve_client(selected: Any, user_data: Optional[dict]) -> Optional[str]:
    """The client this request may work with (lower-case), or ``None``.

    The selector's value must be one of the user's own clients (a value tampered with in the page is refused, never
    widened); an empty selector means the user's first client."""
    from dashboard.auth import allowed_clients

    allowed = {str(c).lower(): str(c) for c in allowed_clients(user_data)}
    if not allowed:
        return None
    wanted = str(selected or "").strip().lower()
    if not wanted:
        return next(iter(allowed))
    return wanted if wanted in allowed else None


def page_enabled(client: Optional[str]) -> bool:
    return bool(client) and is_service_enabled(client, SERVICE_ID)

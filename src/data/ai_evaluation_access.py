"""Who may use "Evaluación IA": admin users only, decided on the server.

The permission lives in ONE place, ``ALLOWED_ROLES`` / ``role_allows``, so it can be widened later (another role, a client) without
touching the route guard, the sidebar or the callbacks. ``can_evaluate`` is what every callback that reads or writes an evaluation and the
route guard call: it resolves the user from the Flask session (or the signed identity proof) and takes the role from the server-side user
table, never from what the browser sent. The sidebar uses ``role_allows`` on the role it already shows the menu for: hiding a link is not
authorization, ``can_evaluate`` is.
"""

from __future__ import annotations

from typing import Any, Optional

ALLOWED_ROLES = frozenset({"admin"})


def role_allows(role: Any) -> bool:
    """True when this role may use the section. The one function to change to widen the permission."""
    return str(role or "") in ALLOWED_ROLES


def verified_username(user_data: Optional[dict]) -> Optional[str]:
    """The authenticated user, or ``None`` when the identity cannot be verified (no session, a tampered or expired proof)."""
    from dashboard.auth import resolve_authenticated_username

    return resolve_authenticated_username(user_data)


def can_evaluate(user_data: Optional[dict]) -> bool:
    """True when the request comes from a verified user whose server-side role is allowed."""
    from config.users import USERS

    username = verified_username(user_data)
    return bool(username) and role_allows((USERS.get(username) or {}).get("role"))


def evaluator_name(user_data: Optional[dict]) -> Optional[str]:
    """The session user to record as ``created_by`` / ``updated_by``, or ``None`` when the request is not allowed."""
    username = verified_username(user_data)
    return username if username and can_evaluate(user_data) else None

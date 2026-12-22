"""Access check of the mailing management frontend (mailing Spec 3, change 4.4).

Coddi admins only: the same people who have the admin role today (``config/users.py``). Admins do not log in twice:
the frontend verifies the dashboard's signed Flask session (cookie ``session``, key ``dashboard_user``, signed with the
same ``SECRET_KEY``) or, for a Dash callback, the dashboard's signed identity proof (``_identity_proof``, the same salt
and maximum age as ``dashboard/auth.py``). Without a valid admin session nothing is returned.

The ``role`` a browser sends is never trusted: the role comes from the user registry.
"""

from __future__ import annotations

import os
from typing import Optional

IDENTITY_PROOF_FIELD = "_identity_proof"
IDENTITY_PROOF_SALT = "tds-dashboard-identity-v1"  # the dashboard's (dashboard/auth.py)


def _users() -> dict:
    from config.users import USERS

    return USERS


def is_admin(username: Optional[str]) -> bool:
    user = _users().get(username or "")
    return bool(user) and user.get("role") == "admin"


def authenticated_username(user_data: Optional[dict] = None) -> Optional[str]:
    """The username of the request: the signed session first, else a valid identity proof. None otherwise."""
    from flask import current_app, has_request_context, session as flask_session
    from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

    if not has_request_context():
        return None
    users = _users()
    claimed = str((user_data or {}).get("username", "")).strip() if isinstance(user_data, dict) else ""
    session_user = str(flask_session.get("dashboard_user", "")).strip()
    if session_user:
        if session_user not in users or (claimed and claimed != session_user):
            return None
        return session_user
    if not claimed or claimed not in users:
        return None
    proof = str((user_data or {}).get(IDENTITY_PROOF_FIELD, "")).strip()
    if not proof or not current_app.secret_key:
        return None
    try:
        payload = URLSafeTimedSerializer(current_app.secret_key, salt=IDENTITY_PROOF_SALT).loads(
            proof, max_age=int(os.getenv("DASHBOARD_IDENTITY_MAX_AGE_SECONDS", "43200")))
    except (BadSignature, SignatureExpired):
        return None
    return claimed if str(payload.get("username", "")).strip() == claimed else None


def resolve_admin(user_data: Optional[dict] = None) -> Optional[str]:
    """The verified admin username, or None."""
    username = authenticated_username(user_data)
    return username if is_admin(username) else None

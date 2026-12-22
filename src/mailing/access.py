"""Who may run the mailing's admin operations (preview, manual send, configuration) — mailing Spec 3, change 1.3.

The mail code does not import the dashboard's auth or user registry. It asks a resolver: a function that, inside a
request, returns the verified admin username or None. The default resolver is the management frontend's own access
check (``src/mailing_frontend/access.py``), which verifies the dashboard's signed session (and the dashboard's signed
identity proof) and the admin role; a host may register another one with :func:`register_admin_resolver`.

Fail closed: no resolver, an error, or no admin -> None, and the caller refuses.
"""

from __future__ import annotations

from typing import Callable, Optional

from src.utils.logger import get_logger

logger = get_logger(__name__)

Resolver = Callable[[Optional[dict]], Optional[str]]
_resolver: Optional[Resolver] = None


def register_admin_resolver(resolver: Optional[Resolver]) -> None:
    global _resolver
    _resolver = resolver


def verified_admin(user_data: Optional[dict]) -> Optional[str]:
    resolver = _resolver
    if resolver is None:
        from src.mailing_frontend.access import resolve_admin as resolver  # the frontend's own check
    try:
        return resolver(user_data)
    except Exception as exc:  # noqa: BLE001 - an access check that fails denies
        logger.warning("mailing: admin check failed (%s); denied", type(exc).__name__)
        return None

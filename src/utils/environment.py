"""Environment helpers shared by every part of the app (mailing Spec 3, change 1.1).

Moved out of ``src/mailing/config.py`` so the partitioner and the data modules no longer import the mailing package
for them. ``src/mailing/config.py`` keeps the same functions (it uses :func:`read_env`), so the mail code is unchanged.

* :func:`get_env` reads a setting, tolerating stray whitespace and quotes; ``.env`` at the repository root is loaded
  once into ``os.environ`` when the process was not started with it (it never overrides a variable already set).
* :func:`env_flag` reads a boolean.
* :func:`is_production` / :func:`environment_name`: ``DEPLOY_STATUS`` = ``POC`` or ``production`` is production.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

PRODUCTION_DEPLOY_STATUSES = frozenset({"poc", "production"})
_TRUE = {"1", "true", "yes", "on", "si", "sí"}
_DOTENV_LOADED = False


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _load_dotenv_once() -> None:
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True
    try:
        from dotenv import load_dotenv

        load_dotenv(_project_root() / ".env")
    except Exception:  # noqa: BLE001 - optional convenience
        pass


def read_env(name: str, default: Optional[str] = None) -> Optional[str]:
    """``os.environ[name]`` cleaned of whitespace and quotes, without loading ``.env``."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().strip('"').strip("'").strip()
    return value if value else default


def get_env(name: str, default: Optional[str] = None) -> Optional[str]:
    _load_dotenv_once()
    return read_env(name, default)


def env_flag(name: str, default: bool = False) -> bool:
    value = get_env(name)
    if value is None:
        return default
    return value.lower() in _TRUE


def is_production() -> bool:
    return (get_env("DEPLOY_STATUS", "") or "").lower() in PRODUCTION_DEPLOY_STATUSES


def environment_name() -> str:
    return "production" if is_production() else "development"

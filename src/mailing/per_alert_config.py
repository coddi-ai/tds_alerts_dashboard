"""
Settings of the per-alert mail engine (mailing Spec 4): one entry per client, read from ``config/per_alert_mail.yaml``.

The file stands in for Spec 2's config store (key ``per_alert/<client>``), which does not exist yet: the engine only
calls :func:`load_client` / :func:`load_all`, so moving the values to the store later replaces this module's reader and
nothing else. ``PER_ALERT_MAIL_CONFIG`` points to another file (tests).

What a client entry may say, and what it may not
    enabled                    the per-client switch. **Off by default**: a client with no entry, or ``enabled: false``,
                               is never checked. The engine also runs only in production.
    mode                       ``shadow`` is the only mode: the engine fills its ledger and logs "would send", and
                               never hands anything to the mail transport. ``live`` belongs to Spec 5 and is refused.
    recipients                 who the mail would go to; ``null`` = today's audience (``recipients.scheduled_emails``).
    reissue_guard_max_new_ids  *N* of the re-issue guard (seed 20).
    criteria                   ADDED criteria, evaluated after the three fixed ones. Today one type: ``severity_in``.

The fixed criteria - ``max_age`` (24 hours), ``not_already_mailed`` and ``unit_visible_for_mail`` - are not settings.
Any key or criterion that names them, or tries to switch them off or change the limit, makes the whole client entry
invalid (:class:`ConfigError`), and an invalid entry is never run: the check logs the error instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

from . import config

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = REPOSITORY_ROOT / "config" / "per_alert_mail.yaml"
SECTION = "per_alert"

MAX_AGE = timedelta(hours=24)                  # fixed: not a setting (Spec 4 change 2)
FIXED_CRITERIA = ("max_age", "not_already_mailed", "unit_visible_for_mail")
MODE_SHADOW = "shadow"
MODES = (MODE_SHADOW,)                         # "live" is Spec 5
DEFAULT_GUARD = 20
CHECK_OFFSET_MINUTES = 30                      # the check runs at slot + 30 min at the latest

_ALLOWED_KEYS = {"enabled", "mode", "recipients", "reissue_guard_max_new_ids", "criteria"}
# Keys someone might write to loosen a fixed rule. Named so the error says why, not just "unknown key".
_FORBIDDEN_KEYS = {"max_age", "max_age_hours", "max_age_minutes", "fixed_criteria", "disable_fixed", "disabled_criteria",
                   "not_already_mailed", "unit_visible_for_mail", "skip_fixed", "bypass"}


class ConfigError(ValueError):
    """A client entry that cannot be used. The engine runs nothing for that client and logs this."""


@dataclass(frozen=True)
class CriterionSpec:
    """One added criterion as configured: its type and its parameters."""

    type: str
    params: Tuple[Tuple[str, object], ...] = ()

    def param(self, name: str, default=None):
        return dict(self.params).get(name, default)


@dataclass(frozen=True)
class ClientSettings:
    client: str
    enabled: bool = False
    mode: str = MODE_SHADOW
    recipients: Optional[Tuple[str, ...]] = None   # None = today's audience
    reissue_guard_max_new_ids: int = DEFAULT_GUARD
    criteria: Tuple[CriterionSpec, ...] = field(default_factory=tuple)

    @property
    def max_age(self) -> timedelta:
        return MAX_AGE


def config_path() -> Path:
    configured = config.get_env("PER_ALERT_MAIL_CONFIG")
    return Path(configured) if configured else DEFAULT_PATH


def _read_raw(path: Optional[Path] = None) -> dict:
    path = path or config_path()
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path.name} cannot be read: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} does not hold a mapping")
    section = data.get(SECTION) or {}
    if not isinstance(section, dict):
        raise ConfigError(f"{path.name}: '{SECTION}' is not a mapping of clients")
    return section


def _criterion(raw, position: int) -> CriterionSpec:
    from . import per_alert_criteria  # the registry of added types lives with the criteria

    if not isinstance(raw, dict) or "type" not in raw:
        raise ConfigError(f"criterion #{position}: needs a 'type'")
    kind = str(raw["type"]).strip()
    if kind in FIXED_CRITERIA:
        raise ConfigError(f"criterion #{position}: '{kind}' is a fixed criterion; it is always applied first and cannot be "
                          "configured, removed, changed or disabled")
    if raw.get("enabled") is False or raw.get("disabled") is True:
        raise ConfigError(f"criterion #{position}: remove the entry instead of disabling it")
    params = {key: value for key, value in raw.items() if key != "type"}
    per_alert_criteria.validate_added(kind, params, position)  # raises ConfigError for an unknown type or bad params
    return CriterionSpec(kind, tuple(sorted(params.items(), key=lambda item: item[0])))


def validate_client(client: str, raw) -> ClientSettings:
    """The settings of one client entry, or :class:`ConfigError`. Pure (tests call it directly)."""
    key = config.normalize_client(client)
    if raw is None:
        return ClientSettings(key)
    if not isinstance(raw, dict):
        raise ConfigError(f"{key}: the entry is not a mapping")
    forbidden = sorted(set(raw) & _FORBIDDEN_KEYS)
    if forbidden:
        raise ConfigError(f"{key}: {forbidden} cannot be set: max_age (24 hours), not_already_mailed and "
                          "unit_visible_for_mail are fixed")
    unknown = sorted(set(raw) - _ALLOWED_KEYS)
    if unknown:
        raise ConfigError(f"{key}: unknown key(s) {unknown}")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ConfigError(f"{key}: 'enabled' must be true or false")
    mode = str(raw.get("mode", MODE_SHADOW)).strip().lower()
    if mode not in MODES:
        raise ConfigError(f"{key}: mode {mode!r} is not available; only 'shadow' exists until Spec 5")
    recipients = raw.get("recipients")
    if recipients is not None:
        if not isinstance(recipients, list) or not all(isinstance(item, str) and "@" in item for item in recipients):
            raise ConfigError(f"{key}: 'recipients' must be null or a list of e-mail addresses")
        recipients = tuple(item.strip() for item in recipients)
    guard = raw.get("reissue_guard_max_new_ids", DEFAULT_GUARD)
    if isinstance(guard, bool) or not isinstance(guard, int) or guard < 1:
        raise ConfigError(f"{key}: 'reissue_guard_max_new_ids' must be a whole number of at least 1")
    criteria = raw.get("criteria") or []
    if not isinstance(criteria, list):
        raise ConfigError(f"{key}: 'criteria' must be a list")
    specs = tuple(_criterion(item, position) for position, item in enumerate(criteria, start=1))
    return ClientSettings(key, enabled, mode, recipients, guard, specs)


def load_all(path: Optional[Path] = None) -> Tuple[Dict[str, ClientSettings], Dict[str, str]]:
    """Every configured client: ``(settings, errors)``. An entry that fails validation is in ``errors`` only."""
    settings: Dict[str, ClientSettings] = {}
    errors: Dict[str, str] = {}
    try:
        section = _read_raw(path)
    except ConfigError as exc:
        return {}, {"*": str(exc)}
    for client, raw in section.items():
        key = config.normalize_client(str(client))
        try:
            settings[key] = validate_client(key, raw)
        except ConfigError as exc:
            errors[key] = str(exc)
    return settings, errors


def load_client(client: str, path: Optional[Path] = None) -> ClientSettings:
    """One client's settings (off when it has no entry). Raises :class:`ConfigError` for an invalid entry or file."""
    key = config.normalize_client(client)
    section = _read_raw(path)
    raw = None
    for name, value in section.items():
        if config.normalize_client(str(name)) == key:
            raw = value
    return validate_client(key, raw)


def clients_to_check(path: Optional[Path] = None) -> List[str]:
    """Clients the scheduler starts checks for: the enabled ones, plus any with an invalid entry (its check logs why)."""
    settings, errors = load_all(path)
    return sorted({name for name, item in settings.items() if item.enabled} | {name for name in errors if name != "*"})


def resolve_recipients(settings: ClientSettings) -> List[str]:
    """Who the mail of this client would go to. Seed (``recipients: null``): the audience of today's alert mails."""
    if settings.recipients is not None:
        return list(settings.recipients)
    from . import recipients

    return recipients.scheduled_emails(settings.client, service=recipients.SERVICE_PER_ALERT)


__all__ = [
    "ClientSettings", "ConfigError", "CriterionSpec", "FIXED_CRITERIA", "MAX_AGE", "MODE_SHADOW",
    "clients_to_check", "config_path", "load_all", "load_client", "resolve_recipients", "validate_client",
]

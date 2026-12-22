"""Configuration of the alert follow-up pipeline (``config/alert_followup.yaml``) and the fixed vocabularies.

One small file decides which sources each client's items are built from, so adding a client or a
source is configuration. The file is re-read when its modification time changes. How an alert becomes an
``anormal`` / ``alerta`` item is NOT configuration: it is the unit's alerts status of the General tab (see
``alert_followup_pipeline``), so the view and that tab always agree.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import yaml

logger = logging.getLogger(__name__)

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "alert_followup.yaml"

SERVICE_ID = "monitoring-alert-followup"

# Item sources (spec §1.4) and the service that shows each one to the client on the platform
# (spec §3.3: an item is "informed" when it is visible to the client there).
SOURCE_ALERTS = "alerts"
SOURCE_FLEET_HISTORY = "fleet_history"
SOURCE_PREDICTIVE = "predictive"
SOURCES = (SOURCE_ALERTS, SOURCE_FLEET_HISTORY, SOURCE_PREDICTIVE)

# Classifications that create an item (the other values of `status_scale` never do).
ANORMAL = "anormal"
ALERTA = "alerta"
CLASSIFICATIONS = (ANORMAL, ALERTA)

# Client answers (§1.4) and the unit-level roll-up values (§4.3).
ANSWERS = ("si", "en_evaluacion", "no")
STATUS_CON_ACCION = "con_accion"
STATUS_EN_EVALUACION = "en_evaluacion"
STATUS_NO = "no"
STATUS_SIN_RESPUESTA = "sin_respuesta"
STATUS_ORDER = (STATUS_CON_ACCION, STATUS_EN_EVALUACION, STATUS_NO, STATUS_SIN_RESPUESTA)

# "Estado de seguimiento" (decided in the spec, §9.6): empty, "En seguimiento", "Cerrado".
FOLLOWUP_STATUSES = ("", "en_seguimiento", "cerrado")
QUALITY_REAL = ("si", "parcial", "no")
QUALITY_CLARITY = ("claro", "confuso", "incompleto")

# Longest text of a response field (§4.9.7).
MAX_TEXT_CHARS = 2000

DEFAULT_PREFLIGHT_MAX_AGE_DAYS = 3

# Where the unit status of a client comes from (UI spec v2 §2.A.1 / §2.C.1).
STATUS_SOURCE_FLEET_HISTORY = "fleet_history"
STATUS_SOURCE_GENERAL = "general"
STATUS_SOURCES = (STATUS_SOURCE_FLEET_HISTORY, STATUS_SOURCE_GENERAL)


@dataclass(frozen=True)
class ClientConfig:
    client: str                 # lower-case
    sources: Tuple[str, ...]
    status_source: str = STATUS_SOURCE_GENERAL
    show_informed: bool = False                           # kpis.informed
    system_aliases: Tuple[Tuple[str, str], ...] = ()      # (casefolded raw name, canonical name)
    pipeline: bool = True

    def canonical_system(self, name: str) -> str:
        """The canonical name of a raw system name (an unknown name stays as it is)."""
        text = str(name or "").strip()
        return dict(self.system_aliases).get(text.casefold(), text)


@dataclass(frozen=True)
class FollowupConfig:
    clients: Dict[str, ClientConfig]
    # source -> days; the key "default" applies to a source that has no entry of its own.
    preflight_max_age_days: Dict[str, int] = field(default_factory=lambda: {"default": DEFAULT_PREFLIGHT_MAX_AGE_DAYS})

    def max_age_days(self, source: str) -> int:
        return self.preflight_max_age_days.get(source, self.preflight_max_age_days.get("default", DEFAULT_PREFLIGHT_MAX_AGE_DAYS))


class FollowupConfigError(ValueError):
    """``config/alert_followup.yaml`` is not a valid definition."""


def _parse(raw: Any) -> FollowupConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise FollowupConfigError("alert_followup.yaml: the top level must be a mapping")
    clients: Dict[str, ClientConfig] = {}
    for name, entry in (raw.get("clients") or {}).items():
        client = str(name).strip().lower()
        if not client or not isinstance(entry, dict):
            raise FollowupConfigError(f"alert_followup.yaml: client {name!r} must be a mapping")
        sources = tuple(str(s).strip() for s in (entry.get("sources") or []))
        unknown = [s for s in sources if s not in SOURCES]
        if unknown:
            raise FollowupConfigError(f"alert_followup.yaml: client {name!r} has unknown source(s) {unknown}")
        status_source = str(entry.get("status_source") or STATUS_SOURCE_GENERAL).strip()
        if status_source not in STATUS_SOURCES:
            raise FollowupConfigError(f"alert_followup.yaml: client {name!r} has an unknown status_source {status_source!r}")
        kpis = entry.get("kpis") or {}
        aliases = entry.get("system_aliases") or {}
        if not isinstance(kpis, dict) or not isinstance(aliases, dict):
            raise FollowupConfigError(f"alert_followup.yaml: client {name!r}: kpis and system_aliases must be mappings")
        clients[client] = ClientConfig(
            client, sources, status_source, bool(kpis.get("informed", False)),
            tuple((str(raw).strip().casefold(), str(canonical).strip()) for raw, canonical in aliases.items()),
            bool(entry.get("pipeline", True)),
        )
    ages: Dict[str, int] = {"default": DEFAULT_PREFLIGHT_MAX_AGE_DAYS}
    for key, value in (raw.get("preflight_max_age_days") or {}).items():
        if str(key) != "default" and str(key) not in SOURCES:
            raise FollowupConfigError(f"alert_followup.yaml: preflight_max_age_days has an unknown source {key!r}")
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise FollowupConfigError(f"alert_followup.yaml: preflight_max_age_days.{key} must be a positive integer")
        ages[str(key)] = value
    return FollowupConfig(clients, ages)


_lock = threading.Lock()
_cache: Optional[FollowupConfig] = None
_cache_sig: Any = None


def get_config() -> FollowupConfig:
    """The parsed config; the last good copy is kept when the file becomes unreadable."""
    global _cache, _cache_sig
    try:
        stat = CONFIG_PATH.stat()
        signature = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        signature = None
    with _lock:
        if _cache is not None and signature == _cache_sig:
            return _cache
        try:
            if signature is None:
                parsed = FollowupConfig({})
            else:
                with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
                    parsed = _parse(yaml.safe_load(handle))
        except (OSError, yaml.YAMLError, FollowupConfigError) as exc:
            if _cache is not None:
                logger.error("alert follow-up: %s is not valid (%s); keeping the last good configuration", CONFIG_PATH.name, exc)
                return _cache
            raise
        _cache, _cache_sig = parsed, signature
        return parsed


def reset_cache() -> None:
    """Forget the parsed config (tests)."""
    global _cache, _cache_sig
    with _lock:
        _cache, _cache_sig = None, None


def client_config(client: str) -> Optional[ClientConfig]:
    return get_config().clients.get(str(client or "").strip().lower())


def enabled_clients() -> list:
    """The clients the pipeline runs for by default (``pipeline: true``)."""
    return sorted(name for name, cfg in get_config().clients.items() if cfg.pipeline)


def canonical_system(client: str, name: str) -> str:
    cfg = client_config(client)
    return cfg.canonical_system(name) if cfg else str(name or "").strip()

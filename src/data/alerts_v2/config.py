"""``config/alerts_v2.yaml``: every V2 location, each client's alert set and the release switch.

This is the only module that reads the file and the only place a folder of the V2 data is named.
The file is re-read when its mtime changes, so a change of location needs no restart.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import yaml

logger = logging.getLogger(__name__)

# Patched by tests, like `src.data.unit_filter.CONFIG_PATH`.
CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "alerts_v2.yaml"

ENABLED_ENV = "ALERTS_V2_ENABLED"
SOURCES_ENV = "ALERTS_V2_SOURCES"        # "capstone=live,cda=test": a per-process override
_TRUE = {"1", "true", "yes", "on", "si", "sí"}
_FALSE = {"0", "false", "no", "off"}


# The operating states the pipelines write and the name key of the page's text for each (``alerts_v2.ev_state_*``);
# ``evidence.state_names`` in the file adds or replaces entries.
DEFAULT_STATE_NAMES = {"OPERATIONAL": "operation", "POTENCIA": "power", "IDLE": "idle", "RALENTI": "idle", "TRANSICION": "transition"}


class AlertsV2ConfigError(Exception):
    """``config/alerts_v2.yaml`` is missing or is not a valid definition."""


_lock = threading.Lock()
_cache: Dict[str, Any] = {"key": None, "value": None}


def _read(path: Path) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise AlertsV2ConfigError(f"{path}: the top level must be a mapping")
    for key in ("sources", "clients", "telemetry"):
        if not isinstance(raw.get(key), dict):
            raise AlertsV2ConfigError(f"{path}: '{key}' must be a mapping")
    for name, source in raw["sources"].items():
        if not isinstance(source, dict) or not source.get("alerts"):
            raise AlertsV2ConfigError(f"{path}: source '{name}' needs an 'alerts' folder")
    for client, entry in raw["clients"].items():
        if not isinstance(entry, dict) or entry.get("alert_source") not in raw["sources"]:
            raise AlertsV2ConfigError(f"{path}: client '{client}' names an alert_source that is not in 'sources'")
    return raw


def settings() -> Dict[str, Any]:
    """The parsed file (cached until it changes). A file that cannot be read keeps the last good
    version; with none, the error is raised: the page must not guess where the data is."""
    path = Path(CONFIG_PATH)
    try:
        stat = path.stat()
    except OSError as exc:
        raise AlertsV2ConfigError(f"{path} not found") from exc
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _lock:
        if _cache["key"] == key:
            return _cache["value"]
        try:
            value = _read(path)
        except (AlertsV2ConfigError, yaml.YAMLError, OSError) as exc:
            if _cache["value"] is not None:
                logger.error("alerts v2: %s is not usable (%s); keeping the last good version", path, exc)
                return _cache["value"]
            raise AlertsV2ConfigError(str(exc)) from exc
        _cache["key"], _cache["value"] = key, value
        return value


def enabled() -> bool:
    """Is the V2 page released? One switch for every client (never per client).

    ``ALERTS_V2_ENABLED`` wins over the file. A missing or unusable file means "not released":
    production keeps today's page."""
    override = os.getenv(ENABLED_ENV, "").strip().casefold()
    if override in _TRUE:
        return True
    if override in _FALSE:
        return False
    try:
        return bool(settings().get("enabled", False))
    except AlertsV2ConfigError:
        return False


def data_root() -> Path:
    return Path(os.getenv("DASHBOARD_DATA_ROOT", "data"))


def _client_key(client: Any) -> str:
    return str(client or "").strip().casefold()


def active(client: Any) -> bool:
    """Does ``client`` read the V2 alerts right now: the page is released and the client has an alert
    set in the file. Every consumer (page, loaders, e-mail, reports ...) asks this one question."""
    if not enabled():
        return False
    try:
        return _client_key(client) in settings()["clients"]
    except AlertsV2ConfigError:
        return False


def _fill(template: str, client: str) -> Path:
    return data_root() / template.format(client=client)


def _source_override(client: str) -> Optional[str]:
    for part in os.getenv(SOURCES_ENV, "").split(","):
        name, _, value = part.partition("=")
        if _client_key(name) == client and value.strip():
            return value.strip()
    return None


def client_entry(client: Any) -> Dict[str, Any]:
    entry = settings()["clients"].get(_client_key(client))
    if entry is None:
        raise AlertsV2ConfigError(f"client '{client}' is not in {CONFIG_PATH.name}")
    return entry


def is_configured(client: Any) -> bool:
    try:
        return _client_key(client) in settings()["clients"]
    except AlertsV2ConfigError:
        return False


def source_name(client: Any) -> str:
    """The alert set the client reads (``test`` / ``live`` ...)."""
    key = _client_key(client)
    name = _source_override(key) or client_entry(key)["alert_source"]
    if name not in settings()["sources"]:
        raise AlertsV2ConfigError(f"alert source '{name}' of client '{client}' is not in 'sources'")
    return name


def alerts_dir(client: Any) -> Path:
    """Folder of the client's three alert tables."""
    return _fill(settings()["sources"][source_name(client)]["alerts"], _client_key(client))


def pre_alerts_dir(client: Any) -> Optional[Path]:
    template = settings()["sources"][source_name(client)].get("pre_alerts")
    return _fill(template, _client_key(client)) if template else None


def telemetry_root(client: Any) -> Optional[Path]:
    key = _client_key(client)
    template = client_entry(key).get("telemetry") or settings()["telemetry"].get("default")
    return _fill(template, key) if template else None


def minute_series_dir(client: Any) -> Optional[Path]:
    """Folder of the client's weekly wide minute files (``Week{WW}Year{YYYY}.parquet``), or None when the
    file does not define one."""
    template = (settings().get("minute_series") or {}).get("path")
    return _fill(template, _client_key(client)) if template else None


def minute_state(client: Any) -> Tuple[str, Dict[str, str]]:
    """``(column, aliases)``: the weekly file's operating-state column of the client and the renames that
    bring its values to the names of the limits."""
    section = settings().get("minute_series") or {}
    chosen = {**{k: section.get(k) for k in ("state_column", "state_aliases")}, **((section.get("clients") or {}).get(_client_key(client)) or {})}
    aliases = chosen.get("state_aliases") or {}
    return str(chosen.get("state_column") or "Estado"), {str(k).upper(): str(v).upper() for k, v in aliases.items()}


def evidence_settings() -> Dict[str, Any]:
    """The ``evidence`` section with its defaults: the "Ventana" options, the smoothing options, the ordered
    ``fixed_states`` (OPERATING_STATE_PRIORITY) as ``[(name, (state values...))]`` and the ``state_names`` the page
    uses for the state a trigger fired in."""
    section = settings().get("evidence") or {}
    windows = [int(item) for item in (section.get("windows") or [14, 30, 60, 90])]
    smoothing = [int(item) for item in (section.get("smoothing_hours") or [6, 12])]
    fixed = [
        (str(item.get("name")), tuple(str(value).upper() for value in (item.get("values") or [])))
        for item in (section.get("fixed_states") or [{"name": "operation", "values": ["OPERATIONAL"]}, {"name": "power", "values": ["POTENCIA"]}])
        if isinstance(item, dict) and item.get("name")
    ]
    default_window = int(section.get("default_window") or 30)
    default_smoothing = int(section.get("default_smoothing_hours") or smoothing[0])
    # state value -> name key of the text the page shows ("operation", "power", ...); the fixed states name themselves
    state_names = {**DEFAULT_STATE_NAMES, **{value: name for name, values in fixed for value in values}}
    state_names.update({str(state).upper(): str(name) for state, name in (section.get("state_names") or {}).items()})
    return {
        "windows": windows, "default_window": default_window if default_window in windows else windows[0],
        "smoothing_hours": smoothing, "default_smoothing_hours": default_smoothing if default_smoothing in smoothing else smoothing[0],
        "fixed_states": fixed, "state_names": state_names,
    }


def has_minute_signals(client: Any) -> bool:
    """Does the client have minute signals (and so limits)? EMIN has events only."""
    folder = minute_series_dir(client)
    return bool(folder and folder.is_dir() and any(folder.glob("Week*Year*.parquet")))


def live_limits_dir(client: Any) -> Optional[Path]:
    template = settings().get("live_limits")
    return _fill(template, _client_key(client)) if template else None


def oil_compartments_path() -> Path:
    """The V2 component -> oil compartment table (a repository file, not under the data root)."""
    relative = Path(settings().get("oil_compartments", "config/alert_oil_compartments_v2.yaml"))
    return relative if relative.is_absolute() else Path(CONFIG_PATH).resolve().parents[1] / relative

"""Temporary per-client unit filter: which units a client's users see and its e-mails mention.

Capstone reduced its monitored fleet for the rest of the year. The pipelines keep collecting every
unit; this module decides what the PLATFORM shows. The approved units, the on/off switch and the
notice text live in ONE file, ``config/unit_filter.yaml``, read here and nowhere else, so the
dashboard and the mailing service can never disagree about the list.

Two scopes, one list
--------------------
* **Dashboard scope** (the default): applies to whoever is looking at the page. An admin (an
  internal Coddi user) sees the whole fleet; every other user of a filtered client sees only the
  approved units. Who is looking is resolved on the server, never from anything the browser sends:
  the Flask session of the active request, or an explicit :func:`viewing_as` block (used by the
  Campbell AI service, which has no Flask session). Code that runs with neither (the partitioners,
  the hour-meter pipeline, the schedulers) is not a viewer and is never filtered: the pipelines
  stay as they are.
* **Mail scope** (``for_mail=True``): applies to the client, whoever receives the message. The alert
  summary is ONE e-mail sent to every recipient of the client, so there is no recipient to ask.

Excluded units
--------------
A second, independent rule (``excluded_units`` in the config): a unit that a client asked to remove
from the platform. Unlike the allow-list it applies to EVERY viewer, admins included, and not to the alert
e-mail. A pipeline, scheduler or script is still not a viewer, so the Gold files and the fleet-status
build keep the unit. Both rules go through the same functions below (``restrict_frame``, ``scoped``,
``filter_units``, ``is_unit_visible``, ``scope_token``), so every place that already narrows Capstone
excludes the unit too.

Fail closed, in the places it can matter
----------------------------------------
* A request whose user cannot be resolved is treated as a non-admin: it gets the filtered view.
* A frame that has none of the unit columns the caller named is returned EMPTY (and logged), not
  untouched: it cannot be shown to be free of hidden units.
* A config file that exists but cannot be read keeps the last good version; with none, reading it
  raises :class:`UnitFilterConfigError` (the mail is not sent, the Capstone page errors out) instead of
  quietly showing everything. A file that is simply not there means "no filter".

Removing the filter
-------------------
``enabled: false`` or deleting the file (or one client's entry): the file is re-read when its mtime
changes, so no code change and no restart. See ``config/unit_filter.yaml``.

How units are compared
----------------------
Sources spell the same unit differently (``CA-90`` in the data, ``CA90`` in the approved list).
:func:`unit_scope_key` drops case, separators and zero padding, so all of those are one unit.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import logging
import re
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, ContextManager, Dict, Iterable, Iterator, List, Optional, Sequence, TypeVar, Union

import pandas as pd
import yaml

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])

# Patched by tests, like `config.client_services.CONFIG_PATH`.
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "unit_filter.yaml"

ColumnSpec = Union[str, Sequence[str]]


class UnitFilterConfigError(Exception):
    """``config/unit_filter.yaml`` exists but is not a valid filter definition."""


# --------------------------------------------------------------------------- unit identity

_NON_ALNUM = re.compile(r"[^0-9A-Za-z]+")
_PADDED = re.compile(r"^([A-Z]+)0+(\d+)$")


def unit_scope_key(unit: Any) -> str:
    """What two spellings of a unit are compared by: ``CA90``, ``CA-90``, ``ca_090`` -> ``CA90``."""
    text = _NON_ALNUM.sub("", str(unit)).upper()
    match = _PADDED.match(text)
    return f"{match.group(1)}{match.group(2)}" if match else text


# --------------------------------------------------------------------------- configuration


@dataclass(frozen=True)
class UnitFilter:
    """The rules of one client, as written in the config.

    Two independent rules: an allow-list (``units``: non-admin viewers see only these) and an exclusion
    list (``excluded``: NO viewer sees these, admins included). A client may have either or both.
    """

    client: str                 # lower-case client id (`capstone`)
    units: tuple                # approved units, as written (for display and logs); () = no allow-list
    keys: frozenset             # the same units as :func:`unit_scope_key` values
    notice: str                 # Spanish notice for the client's users; "" = no notice
    excluded: tuple = ()        # excluded units, as written
    excluded_keys: frozenset = frozenset()  # the same units as :func:`unit_scope_key` values

    def allows(self, unit: Any) -> bool:
        key = unit_scope_key(unit)
        if key in self.excluded_keys:
            return False
        return key in self.keys if self.units else True


def normalize_client(client: Any) -> str:
    """``CAPSTONE``, `` capstone `` and ``capstone`` are the same client."""
    return str(client or "").strip().lower()


def _require_bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise UnitFilterConfigError(f"{where} must be true or false (got {value!r})")
    return value


def _parse(raw: Any, source: str) -> Dict[str, UnitFilter]:
    """Validate the YAML document into ``{client: UnitFilter}`` (only the active entries)."""
    if raw is None:
        return {}  # an empty file is a switched-off filter
    if not isinstance(raw, dict):
        raise UnitFilterConfigError(f"{source}: the top level must be a mapping (enabled / clients / excluded_units)")
    enabled = _require_bool(raw.get("enabled", True), f"{source}: 'enabled'")

    # `enabled` is the switch of the allow-lists only: an exclusion is a standing request of the client
    # and is removed by deleting its entry, never by a switch meant for another rule.
    excluded = _parse_excluded(raw.get("excluded_units"), source)

    clients = raw.get("clients") if enabled else None
    if clients is not None and not isinstance(clients, dict):
        raise UnitFilterConfigError(f"{source}: 'clients' must be a mapping of client id -> filter")

    parsed: Dict[str, UnitFilter] = {}
    for client_id, entry in (clients or {}).items():
        client = normalize_client(client_id)
        where = f"{source}: client '{client_id}'"
        if not client:
            raise UnitFilterConfigError(f"{source}: a client id is empty")
        if not isinstance(entry, dict):
            raise UnitFilterConfigError(f"{where} must be a mapping with 'units' (and optionally 'notice')")
        if not _require_bool(entry.get("enabled", True), f"{where}: 'enabled'"):
            continue

        units_raw = entry.get("units")
        if not isinstance(units_raw, list) or not units_raw:
            raise UnitFilterConfigError(
                f"{where}: 'units' must be a non-empty list. To remove the filter of this client delete "
                "its entry or set 'enabled: false'; an empty list would hide the whole fleet."
            )
        units: List[str] = []
        for unit in units_raw:
            text = str(unit).strip()
            if not text or not unit_scope_key(text):
                raise UnitFilterConfigError(f"{where}: 'units' has an empty or unusable entry ({unit!r})")
            units.append(text)

        notice = entry.get("notice")
        if notice is not None and not isinstance(notice, str):
            raise UnitFilterConfigError(f"{where}: 'notice' must be text")
        parsed[client] = UnitFilter(
            client=client,
            units=tuple(dict.fromkeys(units)),
            keys=frozenset(unit_scope_key(u) for u in units),
            notice=(notice or "").strip(),
        )

    for client, units in excluded.items():
        base = parsed.get(client)
        keys = frozenset(unit_scope_key(u) for u in units)
        if base is None:
            parsed[client] = UnitFilter(
                client=client, units=(), keys=frozenset(), notice="", excluded=units, excluded_keys=keys
            )
        else:
            parsed[client] = replace(base, excluded=units, excluded_keys=keys)
    return parsed


def _parse_excluded(raw: Any, source: str) -> Dict[str, tuple]:
    """``excluded_units`` -> ``{client: (unit, ...)}``. A client with an empty list has no exclusion."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise UnitFilterConfigError(f"{source}: 'excluded_units' must be a mapping of client id -> list of units")
    result: Dict[str, tuple] = {}
    for client_id, units_raw in raw.items():
        client = normalize_client(client_id)
        where = f"{source}: excluded_units '{client_id}'"
        if not client:
            raise UnitFilterConfigError(f"{source}: an excluded_units client id is empty")
        if units_raw is None or units_raw == []:
            continue  # nothing excluded for this client
        if not isinstance(units_raw, list):
            raise UnitFilterConfigError(f"{where} must be a list of units")
        units: List[str] = []
        for unit in units_raw:
            text = str(unit).strip()
            if not text or not unit_scope_key(text):
                raise UnitFilterConfigError(f"{where} has an empty or unusable entry ({unit!r})")
            units.append(text)
        result[client] = tuple(dict.fromkeys(units))
    return result


_lock = threading.Lock()
_loaded: Optional[Dict[str, UnitFilter]] = None   # last good parse (None: never loaded)
_loaded_sig: Any = "unset"                        # (mtime_ns, size) it came from; None = no file
_failed_sig: Any = None                           # signature of the last unreadable version (log it once)


def _read_signature() -> Any:
    try:
        stat = CONFIG_PATH.stat()
    except FileNotFoundError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def get_filters() -> Dict[str, UnitFilter]:
    """The active filters, ``{client: UnitFilter}``; ``{}`` when the filter is off or the file is gone.

    Re-read whenever the file changes. See the module docstring for what happens when it is broken.
    """
    global _loaded, _loaded_sig, _failed_sig
    try:
        signature = _read_signature()
    except OSError as exc:
        if _loaded is not None:
            logger.error("unit filter: cannot stat %s (%s); keeping the last good configuration", CONFIG_PATH, exc)
            return _loaded
        raise UnitFilterConfigError(f"cannot read {CONFIG_PATH}: {type(exc).__name__}: {exc}") from exc

    if _loaded is not None and signature == _loaded_sig:
        return _loaded

    with _lock:
        if _loaded is not None and signature == _loaded_sig:
            return _loaded
        if signature is None:
            filters: Dict[str, UnitFilter] = {}
        else:
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
                    filters = _parse(yaml.safe_load(handle), str(CONFIG_PATH))
            except (yaml.YAMLError, UnitFilterConfigError, OSError, UnicodeDecodeError) as exc:
                if _loaded is not None:
                    if signature != _failed_sig:
                        _failed_sig = signature
                        logger.error(
                            "unit filter: %s is not valid (%s); keeping the last good configuration",
                            CONFIG_PATH, exc,
                        )
                    return _loaded
                if isinstance(exc, UnitFilterConfigError):
                    raise
                raise UnitFilterConfigError(f"cannot parse {CONFIG_PATH}: {type(exc).__name__}: {exc}") from exc

        if _loaded is None or filters != _loaded:
            _log_state(filters)
        _loaded, _loaded_sig, _failed_sig = filters, signature, None
        return _loaded


def _log_state(filters: Dict[str, UnitFilter]) -> None:
    if not filters:
        logger.info("unit filter: OFF (no active entry in %s)", CONFIG_PATH.name)
        return
    for flt in filters.values():
        if flt.units:
            logger.warning(
                "unit filter: ACTIVE for %s -> %d unit(s): %s",
                flt.client.upper(), len(flt.units), ", ".join(flt.units),
            )
        if flt.excluded:
            logger.warning(
                "unit exclusion: ACTIVE for %s -> %d unit(s) hidden from every viewer: %s",
                flt.client.upper(), len(flt.excluded), ", ".join(flt.excluded),
            )


def validate_startup_config() -> Dict[str, UnitFilter]:
    """Read the config once at start-up so a broken file stops the app instead of the first request.

    Returns the active filters (``{}`` when off). Raises :class:`UnitFilterConfigError`.
    """
    return get_filters()


def reset_cache() -> None:
    """Forget the parsed config (tests)."""
    global _loaded, _loaded_sig, _failed_sig
    with _lock:
        _loaded, _loaded_sig, _failed_sig = None, "unset", None


def get_filter(client: Any) -> Optional[UnitFilter]:
    """The configured filter of a client, whoever is looking; ``None`` when it has none."""
    return get_filters().get(normalize_client(client))


# --------------------------------------------------------------------------- who is looking

_NO_VIEWER, _ADMIN_VIEWER, _USER_VIEWER, _JOB_VIEWER = "none", "admin", "user", "job"

_VIEWER_OVERRIDE: ContextVar[Optional[str]] = ContextVar("unit_filter_viewer_kind", default=None)


@contextmanager
def _declared_viewer(kind: str) -> Iterator[None]:
    token = _VIEWER_OVERRIDE.set(kind)
    try:
        yield
    finally:
        try:
            _VIEWER_OVERRIDE.reset(token)
        except ValueError:  # closed from another context (an async generator finalised elsewhere)
            _VIEWER_OVERRIDE.set(None)


def viewing_as(*, admin: bool) -> ContextManager[None]:
    """Declare who is looking for the code run inside the block (and the tasks/threads it copies).

    For callers with no Flask session, such as the Campbell AI service, which knows its user's role
    from the signed dashboard identity. ``admin=True`` is the whole fleet, ``admin=False`` the filtered view.
    The declaration wins over the Flask session. Nothing outside a block or a request is a viewer.
    """
    return _declared_viewer(_ADMIN_VIEWER if admin else _USER_VIEWER)


def as_dashboard_job() -> ContextManager[None]:
    """Mark the code run inside the block as work done FOR the dashboard (a report being generated in a
    worker thread, which has no Flask request) so that excluded units stay excluded from it, fleet-level
    figures included. It applies the exclusions only: the allow-list is decided at the request that queued
    the work, as before. A pipeline must not use this: it is for what a viewer asked the dashboard to produce.
    """
    return _declared_viewer(_JOB_VIEWER)


def _viewer_kind() -> str:
    """Who is looking: a pipeline/script (``none``), an admin, or any other user (see the module docstring)."""
    override = _VIEWER_OVERRIDE.get()
    if override is not None:
        return override
    try:
        from flask import has_request_context
    except ImportError:  # pragma: no cover - flask is a hard dependency of the app
        return _NO_VIEWER
    if not has_request_context():
        return _NO_VIEWER  # a pipeline / scheduler / script: not a viewer
    from config.users import is_admin
    from dashboard.auth import resolve_authenticated_username

    username = resolve_authenticated_username()
    return _ADMIN_VIEWER if (username and is_admin(username)) else _USER_VIEWER


def _viewer_is_restricted() -> bool:
    """True when whoever is looking must get the allow-list view (see the module docstring)."""
    return _viewer_kind() == _USER_VIEWER


def visible_keys(client: Any, *, for_mail: bool = False) -> Optional[frozenset]:
    """The approved unit keys (allow-list) that apply here, or ``None`` when no allow-list narrows the view.

    ``for_mail=True`` ignores the viewer (see "Two scopes, one list" in the module docstring). Exclusions
    are a separate rule: see :func:`hidden_keys`.
    """
    flt = get_filter(client)
    if flt is None or not flt.units:
        return None
    if not for_mail and not _viewer_is_restricted():
        return None
    return flt.keys


def hidden_keys(client: Any, *, for_mail: bool = False) -> frozenset:
    """The excluded unit keys that apply here: hidden from every viewer, admins included.

    Applies to whoever is looking at the dashboard (a request, or a :func:`viewing_as` block such as the
    Campbell AI service's); a pipeline, scheduler or script is not a viewer and keeps every unit, so the
    Gold files stay whole. The alert e-mail (``for_mail=True``) is outside this rule.
    """
    flt = get_filter(client)
    if flt is None or not flt.excluded_keys or for_mail:
        return frozenset()
    return flt.excluded_keys if _viewer_kind() != _NO_VIEWER else frozenset()


def is_restricted(client: Any, *, for_mail: bool = False) -> bool:
    """True when the current scope hides some units of this client."""
    return visible_keys(client, for_mail=for_mail) is not None or bool(hidden_keys(client, for_mail=for_mail))


def is_unit_visible(client: Any, unit: Any, *, for_mail: bool = False) -> bool:
    """May this unit be shown (as a selection, a link target, a file...) in the current scope?"""
    key = unit_scope_key(unit)
    if key in hidden_keys(client, for_mail=for_mail):
        return False
    keys = visible_keys(client, for_mail=for_mail)
    return keys is None or key in keys


def filter_units(units: Iterable[Any], client: Any, *, for_mail: bool = False) -> list:
    """The units of a list that may be shown, in their order (a plain ``list``)."""
    items = list(units)
    keys = visible_keys(client, for_mail=for_mail)
    hidden = hidden_keys(client, for_mail=for_mail)
    if keys is None and not hidden:
        return items
    return [
        unit for unit in items
        if unit_scope_key(unit) not in hidden and (keys is None or unit_scope_key(unit) in keys)
    ]


def restrict_frame(
    df: Any,
    client: Any,
    column: ColumnSpec,
    *,
    for_mail: bool = False,
) -> Any:
    """Keep only the rows of approved units (whatever the unit column spells).

    ``column`` is the unit column, or the candidate names of it (the first one present is used).
    Returns ``df`` itself when nothing is hidden for this client/viewer; never modifies ``df`` (the
    loaders cache their frames). A non-empty frame with none of the candidate columns comes back
    EMPTY and logged: it cannot be shown to be free of hidden units. A row with no unit is hidden.
    """
    keys = visible_keys(client, for_mail=for_mail)
    hidden = hidden_keys(client, for_mail=for_mail)
    if (keys is None and not hidden) or not isinstance(df, pd.DataFrame) or df.empty:
        return df

    candidates = [column] if isinstance(column, str) else list(column)
    name = next((c for c in candidates if c in df.columns), None)
    if name is None:
        logger.warning(
            "unit filter: frame for %s has none of the unit columns %s (columns: %s); returning no rows",
            normalize_client(client), candidates, list(df.columns)[:12],
        )
        return df.iloc[0:0]

    series = df[name]
    approved = [
        value for value in series.dropna().unique()
        if unit_scope_key(value) not in hidden and (keys is None or unit_scope_key(value) in keys)
    ]
    kept = df[series.isin(approved)]
    if isinstance(df.index, pd.RangeIndex):
        kept = kept.reset_index(drop=True)  # callers that align by position keep working
    return kept


def scoped(column: ColumnSpec, *, client_arg: str = "client") -> Callable[[F], F]:
    """Decorator for a loader that returns a frame of one client's units: apply the dashboard scope to it.

    The wrapped function keeps reading and caching the WHOLE file; the narrowing is applied to what it
    returns, per call, because who is looking changes between calls. ``client_arg`` names the parameter
    that holds the client (found by name, positional or keyword). A result that is not a DataFrame (or
    an empty one) passes through. Every use is greppable: ``@unit_filter.scoped(``.
    """
    def decorate(function: F) -> F:
        parameters = inspect.signature(function).parameters
        if client_arg not in parameters:
            raise TypeError(f"{function.__name__} has no parameter named {client_arg!r}")
        position = list(parameters).index(client_arg)
        default = parameters[client_arg].default  # e.g. "cda" when the caller leaves the client out

        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            result = function(*args, **kwargs)
            if client_arg in kwargs:
                client = kwargs[client_arg]
            elif position < len(args):
                client = args[position]
            else:
                client = default
            return restrict_frame(result, client, column)

        return wrapper  # type: ignore[return-value]

    return decorate


def scope_token(client: Any) -> str:
    """A string that names the scope a viewer sees this client's data in; ``""`` for the whole fleet.

    Part of the key of any cache that stores something DERIVED from a scoped loader (a catalog, a
    repository, a figure), so a filtered view can never be served to an admin or the other way round.
    It also changes when the approved list is edited, which retires what was cached under the old list.
    Caches of the raw file contents need no token: the scope is applied after them.
    """
    keys = visible_keys(client)
    hidden = hidden_keys(client)
    if keys is None and not hidden:
        return ""
    parts = ("|".join(sorted(keys)) if keys is not None else "*", "|".join(sorted(hidden)))
    digest = hashlib.sha1("#".join(parts).encode("utf-8")).hexdigest()[:12]
    return f"unit-filter:{digest}"


def notice_for(client: Any) -> Optional[str]:
    """The Spanish limited-view notice for whoever is looking at this client, or ``None``.

    Shown only when the filter is active for the client, the viewer is restricted (never an admin) and
    the config has a notice text.
    """
    flt = get_filter(client)
    if flt is None or not flt.notice or not _viewer_is_restricted():
        return None
    return flt.notice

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
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, TypeVar, Union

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
    """The filter of one client, as written in the config."""

    client: str                 # lower-case client id (`capstone`)
    units: tuple                # approved units, as written (for display and logs)
    keys: frozenset             # the same units as :func:`unit_scope_key` values
    notice: str                 # Spanish notice for the client's users; "" = no notice

    def allows(self, unit: Any) -> bool:
        return unit_scope_key(unit) in self.keys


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
        raise UnitFilterConfigError(f"{source}: the top level must be a mapping (enabled / clients)")
    if not _require_bool(raw.get("enabled", True), f"{source}: 'enabled'"):
        return {}

    clients = raw.get("clients")
    if clients is None:
        return {}
    if not isinstance(clients, dict):
        raise UnitFilterConfigError(f"{source}: 'clients' must be a mapping of client id -> filter")

    parsed: Dict[str, UnitFilter] = {}
    for client_id, entry in clients.items():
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
    return parsed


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
        logger.warning(
            "unit filter: ACTIVE for %s -> %d unit(s): %s",
            flt.client.upper(), len(flt.units), ", ".join(flt.units),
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

_VIEWER_OVERRIDE: ContextVar[Optional[bool]] = ContextVar("unit_filter_viewer_restricted", default=None)


@contextmanager
def viewing_as(*, admin: bool) -> Iterator[None]:
    """Declare who is looking for the code run inside the block (and the tasks/threads it copies).

    For callers with no Flask session, such as the Campbell AI service, which knows its user's role
    from the signed dashboard identity. ``admin=True`` is the whole fleet, ``admin=False`` the filtered view.
    The declaration wins over the Flask session. Nothing outside a block or a request is a viewer.
    """
    token = _VIEWER_OVERRIDE.set(not admin)
    try:
        yield
    finally:
        try:
            _VIEWER_OVERRIDE.reset(token)
        except ValueError:  # closed from another context (an async generator finalised elsewhere)
            _VIEWER_OVERRIDE.set(None)


def _viewer_is_restricted() -> bool:
    """True when whoever is looking must get the filtered view (see the module docstring)."""
    override = _VIEWER_OVERRIDE.get()
    if override is not None:
        return override
    try:
        from flask import has_request_context
    except ImportError:  # pragma: no cover - flask is a hard dependency of the app
        return False
    if not has_request_context():
        return False  # a pipeline / scheduler / script: not a viewer
    from config.users import is_admin
    from dashboard.auth import resolve_authenticated_username

    username = resolve_authenticated_username()
    return not (username and is_admin(username))


def visible_keys(client: Any, *, for_mail: bool = False) -> Optional[frozenset]:
    """The approved unit keys that apply here, or ``None`` when every unit is visible.

    ``for_mail=True`` ignores the viewer (see "Two scopes, one list" in the module docstring).
    """
    flt = get_filter(client)
    if flt is None:
        return None
    if not for_mail and not _viewer_is_restricted():
        return None
    return flt.keys


def is_restricted(client: Any, *, for_mail: bool = False) -> bool:
    """True when the current scope hides some units of this client."""
    return visible_keys(client, for_mail=for_mail) is not None


def is_unit_visible(client: Any, unit: Any, *, for_mail: bool = False) -> bool:
    """May this unit be shown (as a selection, a link target, a file...) in the current scope?"""
    keys = visible_keys(client, for_mail=for_mail)
    return keys is None or unit_scope_key(unit) in keys


def filter_units(units: Iterable[Any], client: Any, *, for_mail: bool = False) -> list:
    """The units of a list that may be shown, in their order (a plain ``list``)."""
    items = list(units)
    keys = visible_keys(client, for_mail=for_mail)
    if keys is None:
        return items
    return [unit for unit in items if unit_scope_key(unit) in keys]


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
    if keys is None or not isinstance(df, pd.DataFrame) or df.empty:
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
    approved = [value for value in series.dropna().unique() if unit_scope_key(value) in keys]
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
    if keys is None:
        return ""
    digest = hashlib.sha1("|".join(sorted(keys)).encode("utf-8")).hexdigest()[:12]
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

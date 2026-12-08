"""The one lookup of a component's oil limits in ``stewart_limits_four.parquet``.

``load_stewart_limits_four`` returns ``{client: {machine: {component: {essay: ...}}}}`` with the keys exactly as the file
stores them (``CDA``, ``camion``, ``transmision``). Every screen that reads those limits asks the sample's own client,
machine and component, whose spelling is not always the file's: the client selector holds ``cda`` where the file has
``CDA``, a component may carry an accent or another case. An exact-text match then fails silently and the screen says
the limits do not exist when they do.

``find_component_limits`` matches each key ignoring case, accents and surrounding or repeated spaces, and when nothing
matches it says WHICH step failed (client, machine or component) so the page can name the key instead of a bare
"not available". It never picks a neighbour: a key that is not there is not there.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Sequence, Union

FAILED_CLIENT, FAILED_MACHINE, FAILED_COMPONENT = "client", "machine", "component"


def fold(value: Any) -> str:
    """A key without case, accents or extra spaces: ``" Transmisión  "`` -> ``"transmision"``."""
    if value is None or (isinstance(value, float) and value != value):
        return ""
    text = unicodedata.normalize("NFKD", str(value).strip().casefold())
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


@dataclass(frozen=True)
class LimitsMatch:
    """The limits of one component, or the step that failed.

    ``limits`` is ``{essay: limits}`` (empty when not found); ``client`` / ``machine`` / ``component`` are the keys as
    the file stores them once matched (the asked ones for the step that failed and the ones after it)."""

    limits: Dict[str, Any] = field(default_factory=dict)
    failed: Optional[str] = None
    client: str = ""
    machine: str = ""
    component: str = ""

    @property
    def found(self) -> bool:
        return self.failed is None


def _match(keys: Any, wanted: Any) -> Optional[Any]:
    target = fold(wanted)
    if not target:
        return None
    exact = next((key for key in keys if key == wanted), None)
    if exact is not None:
        return exact
    return next((key for key in keys if fold(key) == target), None)


def find_component_limits(
    limits: Optional[Dict[str, Any]], client: Any, machine: Any, component: Union[Any, Sequence[Any]],
) -> LimitsMatch:
    """The limits of ``component`` of ``machine`` of ``client``. ``component`` may be a list of spellings to try in order
    (``componentNameNormalized`` first, then ``componentName``); the first that matches wins."""
    candidates = list(component) if isinstance(component, (list, tuple)) else [component]
    asked_component = next((str(c) for c in candidates if fold(c)), "")
    if not limits:
        return LimitsMatch(failed=FAILED_CLIENT, client=str(client or ""), machine=str(machine or ""), component=asked_component)
    client_key = _match(limits.keys(), client)
    if client_key is None:
        return LimitsMatch(failed=FAILED_CLIENT, client=str(client or ""), machine=str(machine or ""), component=asked_component)
    machines = limits[client_key] or {}
    machine_key = _match(machines.keys(), machine)
    if machine_key is None:
        return LimitsMatch(failed=FAILED_MACHINE, client=str(client_key), machine=str(machine or ""), component=asked_component)
    components = machines[machine_key] or {}
    for candidate in candidates:
        component_key = _match(components.keys(), candidate)
        if component_key is not None:
            return LimitsMatch(limits=components[component_key], client=str(client_key), machine=str(machine_key), component=str(component_key))
    return LimitsMatch(failed=FAILED_COMPONENT, client=str(client_key), machine=str(machine_key), component=asked_component)

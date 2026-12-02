"""Oil sampling frequency: which units and components are due a new sample.

Feeds the Monitor de Aceite > Panel de Frecuencia. Everything is derived from the client's oil data plus
`config/sampling_frequency.yaml` (intervals, thresholds, overrides and the machine/component -> group
mapping, owned by the dashboard team). The panel measures the time since the last sample in one of two
bases (the "Días | Horas" toggle):

* `DAYS`: calendar days since the last sample, counted against "today" every time the panel renders.
* `HOURS`: hours the machine operated since it, read from `sampling_frequency.parquet` (written by the
  hour-meter pipeline, `src/data/hourmeter_pipeline.py`). The dashboard never computes hours; its only
  hours arithmetic is the interval consumed, the time to the limit and the "Horómetro Límite".

Both bases read the same rows (the pairs of that file when it exists, else the ones derived from
`classified.parquet`), so they always list the same units and components. Nothing is stored: changing
the configuration or the date changes the result without a pipeline run.

No Dash import: the rules are tested on their own (tests/test_sampling_frequency.py).

Row identity is the (unit, component) pair. `component` is the oil data's own `componentName`
(so a "mando final" mapping covers its left and right side); a unit that was never sampled for a
mapped component has no `componentName` of its own, so the normalized name stands in for it.

A row frame carries both families of columns. The Días ones (`group_days`, `days_since`, `due_date`,
`days_to_due`, `avg_hist`) never change meaning; the hours ones (`group_hours`, `hours_since`,
`hours_to_due`, `hourmeter_limit`, `avg_hours`...) are filled when the hours file is there. `status` and
`interval_pct` are the ones of the requested basis: every rule below that reads them (filtering, sorting,
counting) is written once and works on either.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yaml

from shared.severity import classify_severity
from src.data.hourmeter_config import normalize_unit_code

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "sampling_frequency.yaml"

DAYS = "days"
HOURS = "hours"
BASES = (DAYS, HOURS)

# Row states, in the order the panel lists them by default (see `urgency_rank`).
SOLICITAR = "solicitar"        # Solicitar muestra: the interval is used up (>= 100 %)
SIN_MUESTRA = "sin_muestra"    # Sin muestra: a mapped component this unit was never sampled for
SIN_HOROMETRO = "sin_horometro"  # Sin horómetro (Horas only): sampled, but the hour meter gives no hours for it
PROXIMA = "proxima"            # Próxima a vencer: 80 % up to 100 %
AL_DIA = "al_dia"              # Al día: below 80 %
STATUSES = (SOLICITAR, SIN_MUESTRA, PROXIMA, AL_DIA)
HOURS_STATUSES = (SOLICITAR, SIN_MUESTRA, SIN_HOROMETRO, PROXIMA, AL_DIA)
# "Sin horómetro" ranks like "Sin muestra" (the unit's Estado, the order of a unit's components).
_URGENCY = {SOLICITAR: 0, SIN_MUESTRA: 1, SIN_HOROMETRO: 1, PROXIMA: 2, AL_DIA: 3}
# A component that has no figure to measure: it is neither overdue, nor close to it, nor up to date.
UNMEASURED = (SIN_MUESTRA, SIN_HOROMETRO)

QUALITY_LOW = "baja"
SOURCE_OIL_REPORT = "oil_report"
DEFAULT_STALE_HOURS = 48

# The severity tier that colors each state (shared/severity.py). "Sin muestra" is not a severity.
SEVERITY_BY_STATUS = {SOLICITAR: "alto", PROXIMA: "atencion", AL_DIA: "bajo"}
_STATUS_BY_SEVERITY = {tier: status for status, tier in SEVERITY_BY_STATUS.items()}

DEFAULT_PROXIMA_PCT = 80.0
DEFAULT_VENCIDA_PCT = 100.0
_DISPLAY_TIMEZONE = "America/Santiago"


class FrequencyConfigError(ValueError):
    """The frequency configuration file is missing or malformed."""


@dataclass(frozen=True)
class Group:
    """A criticality group: the same component interval in both bases (`hours` is None in a file that has
    not been given the hours yet; the Horas mode then has nothing to measure against)."""

    key: str
    days: int
    hours: Optional[int] = None


@dataclass(frozen=True)
class Override:
    """An entry that replaces what the group (or the mapping) says for the rows it matches. Each of `client`,
    `unit`, `machine` and `component` that is set must match (names compared like the mapping's: ignoring case
    and accents; `unit` is a normalized unit code, see `normalize_unit_code`). It can:

    * set the criticality `group` of the rows (it then always names a `component`), and / or
    * replace the group's `days` and / or `hours`."""

    client: Optional[str] = None
    machine: Optional[str] = None
    component: Optional[str] = None
    days: Optional[int] = None
    hours: Optional[int] = None
    unit: Optional[str] = None
    group: Optional[str] = None

    @property
    def specificity(self) -> int:
        """Client + unit + component beats client + machine + component, which beats machine + component, which
        beats component alone (and so on): a bigger number is more specific. Unit outweighs component, component
        outweighs machine, machine outweighs client."""
        return ((1 if self.client else 0) + (2 if self.machine else 0) + (4 if self.component else 0)
                + (8 if self.unit else 0))

    def matches(self, client: Optional[str], machine_key: str, component_key: str, unit_key: str = "") -> bool:
        return ((not self.client or normalize_name(client) == self.client)
                and (not self.unit or unit_key == self.unit)
                and (not self.machine or machine_key == self.machine)
                and (not self.component or component_key == self.component))


# What a client-level mapping weighs against the overrides above: it is "client + component".
CLIENT_MAPPING_SPECIFICITY = 1 + 4


@dataclass(frozen=True)
class ClientRules:
    """How one client's components are assigned to a group, whatever their machine type.

    `components` maps the component's own name (`componentName`, normalized like every name here: case,
    accents and repeated spaces ignored, nothing else: exact match only) to a group key; `default_group`
    is the group of every component of the client that no other rule names."""

    default_group: Optional[str] = None
    components: Dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.default_group or self.components)


@dataclass(frozen=True)
class FrequencyConfig:
    groups: Dict[str, Group]
    mapping: Dict[Tuple[str, str], str]   # (machine, component) normalized -> group key
    proxima_pct: float = DEFAULT_PROXIMA_PCT
    vencida_pct: float = DEFAULT_VENCIDA_PCT
    overrides: Tuple[Override, ...] = ()
    stale_hours: int = DEFAULT_STALE_HOURS   # hours data older than this (hours) is flagged as stale
    clients: Dict[str, ClientRules] = field(default_factory=dict)   # normalized client -> its own rules

    def rules_for(self, client: Optional[str]) -> ClientRules:
        return self.clients.get(normalize_name(client), ClientRules())

    def can_assign(self, client: Optional[str]) -> bool:
        """Whether anything at all can give this client's components a group."""
        return bool(self.mapping or self.rules_for(client) or any(o.group for o in self.overrides))

    def group_for(self, client: Optional[str], machine_key: str, component_key: str, unit_key: str = "",
                  name_key: Optional[str] = None) -> Optional[str]:
        """The criticality group of one unit's component, or None when no rule gives it one (it is then not
        listed in the panel). From the most specific rule to the least:

        1. an override that sets a group and names the client + unit + component, 2. client + machine type +
        component, 3. machine type + component, 4. the client's own mapping of the component (client +
        component; an override with that specificity wins a tie), 5. an override on the component alone,
        6. the client's default group, 7. the global `mapping` (machine type + component).

        `component_key` is the normalized `componentNameNormalized` (what overrides and the global mapping use);
        `name_key` is the normalized `componentName` (what the client mapping uses; it falls back to the former)."""
        name_key = component_key if name_key is None else name_key
        rules = self.rules_for(client)
        best: Optional[Tuple[int, str]] = None
        for override in self.overrides:
            if override.group and override.matches(client, machine_key, component_key, unit_key):
                if best is None or override.specificity >= best[0]:        # of equals, the last one listed wins
                    best = (override.specificity, override.group)
        mapped = rules.components.get(name_key)
        if mapped and (best is None or best[0] < CLIENT_MAPPING_SPECIFICITY):
            return mapped
        if best is not None:
            return best[1]
        return rules.default_group or self.mapping.get((machine_key, component_key))

    def ordered_groups(self, basis: str = DAYS) -> List[Group]:
        """Groups from the shortest interval to the longest (ties by key), in the basis' own interval."""
        if basis == HOURS and self.has_hours:
            return sorted(self.groups.values(), key=lambda g: (g.hours, g.days, g.key))
        return sorted(self.groups.values(), key=lambda g: (g.days, g.key))

    @property
    def has_hours(self) -> bool:
        """Whether every group has its interval in hours (the Horas mode needs them all)."""
        return bool(self.groups) and all(group.hours for group in self.groups.values())

    def components_by_machine(self) -> Dict[str, Dict[str, str]]:
        by_machine: Dict[str, Dict[str, str]] = {}
        for (machine, component), group in self.mapping.items():
            by_machine.setdefault(machine, {})[component] = group
        return by_machine

    def interval_for(self, group_key: str, client: Optional[str] = None, machine_key: str = "",
                     component_key: str = "", unit_key: str = "") -> Tuple[int, Optional[int]]:
        """The `(days, hours)` of a row: its group's, replaced field by field by the most specific override
        that matches it and sets that field (a tie goes to the one listed last)."""
        group = self.groups[group_key]
        days, hours = group.days, group.hours
        matching = sorted((o for o in self.overrides if o.matches(client, machine_key, component_key, unit_key)),
                          key=lambda o: o.specificity)       # stable: of equals, the last one listed ends up last
        for override in matching:
            if override.days:
                days = override.days
            if override.hours:
                hours = override.hours
        return days, hours


def normalize_name(value) -> str:
    """`Mando Final ` -> `mando final`; accents, case and repeated spaces never separate two names."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.strip().casefold())


# ---------------------------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------------------------

_config_cache: Dict[Path, Tuple[int, FrequencyConfig]] = {}


def parse_config(raw) -> FrequencyConfig:
    """Validate the parsed YAML and turn it into a FrequencyConfig (raises FrequencyConfigError)."""
    if not isinstance(raw, dict):
        raise FrequencyConfigError("la configuración debe ser un mapa con 'groups' y 'mapping'")

    groups: Dict[str, Group] = {}
    for key, body in (raw.get("groups") or {}).items():
        days = body.get("days") if isinstance(body, dict) else body
        if not _is_interval(days):
            raise FrequencyConfigError(f"el grupo '{key}' necesita un intervalo 'days' entero y positivo")
        hours = body.get("hours") if isinstance(body, dict) else None
        if hours is not None and not _is_interval(hours):
            raise FrequencyConfigError(f"el grupo '{key}' necesita un intervalo 'hours' entero y positivo")
        groups[str(key)] = Group(str(key), int(days), None if hours is None else int(hours))
    if not groups:
        raise FrequencyConfigError("falta al menos un grupo en 'groups'")
    with_hours = [group.key for group in groups.values() if group.hours]
    if with_hours and len(with_hours) != len(groups):
        raise FrequencyConfigError("si un grupo define 'hours', todos los grupos deben definirlo")

    thresholds = raw.get("thresholds") or {}
    proxima = float(thresholds.get("proxima_pct", DEFAULT_PROXIMA_PCT))
    vencida = float(thresholds.get("vencida_pct", DEFAULT_VENCIDA_PCT))
    if not 0 < proxima <= vencida:
        raise FrequencyConfigError("los umbrales deben cumplir 0 < proxima_pct <= vencida_pct")

    mapping: Dict[Tuple[str, str], str] = {}
    for machine, components in (raw.get("mapping") or {}).items():
        if not isinstance(components, dict):
            raise FrequencyConfigError(f"'mapping.{machine}' debe asignar componentes a grupos")
        for component, group in components.items():
            if str(group) not in groups:
                raise FrequencyConfigError(f"'{machine} / {component}' usa el grupo '{group}', que no existe")
            mapping[(normalize_name(machine), normalize_name(component))] = str(group)

    hours_data = raw.get("hours_data") or {}
    stale = hours_data.get("stale_after_hours", DEFAULT_STALE_HOURS) if isinstance(hours_data, dict) else None
    if not _is_interval(stale):
        raise FrequencyConfigError("'hours_data.stale_after_hours' debe ser un número entero positivo de horas")
    return FrequencyConfig(groups=groups, mapping=mapping, proxima_pct=proxima, vencida_pct=vencida,
                           overrides=_parse_overrides(raw.get("overrides"), groups), stale_hours=int(stale),
                           clients=_parse_clients(raw.get("clients"), groups))


def _is_interval(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and value > 0 and int(value) == value


def _parse_clients(raw, groups: Dict[str, Group]) -> Dict[str, ClientRules]:
    """The optional `clients` block: per client, its `default_group` and its own `components` -> group mapping."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise FrequencyConfigError("'clients' debe asignar a cada cliente sus reglas")
    parsed: Dict[str, ClientRules] = {}
    for client, body in raw.items():
        label = f"clients.{client}"
        if not isinstance(body, dict):
            raise FrequencyConfigError(f"{label} debe ser un mapa con 'default_group' y/o 'components'")
        unknown = sorted(set(body) - {"default_group", "components"})
        if unknown:
            raise FrequencyConfigError(f"{label} tiene claves desconocidas: {unknown}; válidas: ['components', 'default_group']")
        default = body.get("default_group")
        if default is not None and str(default) not in groups:
            raise FrequencyConfigError(f"{label}.default_group usa el grupo '{default}', que no existe")
        components = body.get("components") or {}
        if not isinstance(components, dict):
            raise FrequencyConfigError(f"{label}.components debe asignar componentes a grupos")
        mapped: Dict[str, str] = {}
        for component, group in components.items():
            if str(group) not in groups:
                raise FrequencyConfigError(f"{label}.components '{component}' usa el grupo '{group}', que no existe")
            mapped[normalize_name(component)] = str(group)
        parsed[normalize_name(client)] = ClientRules(None if default is None else str(default), mapped)
    return parsed


_OVERRIDE_KEYS = {"client", "unitId", "machineName", "componentNormalized", "group", "days", "hours"}


def _parse_overrides(raw, groups: Optional[Dict[str, Group]] = None) -> Tuple[Override, ...]:
    """The optional `overrides` list: each entry names who it applies to (`client`, `unitId`, `machineName`,
    `componentNormalized`: at least one) and what it changes: the criticality `group` (which needs a
    `componentNormalized`) and / or the `days` and / or `hours` that replace the group's."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise FrequencyConfigError("'overrides' debe ser una lista")
    parsed = []
    for position, entry in enumerate(raw, start=1):
        label = f"overrides[{position}]"
        if not isinstance(entry, dict):
            raise FrequencyConfigError(f"{label} debe ser un mapa")
        unknown = sorted(set(entry) - _OVERRIDE_KEYS)
        if unknown:
            raise FrequencyConfigError(f"{label} tiene claves desconocidas: {unknown}; válidas: {sorted(_OVERRIDE_KEYS)}")
        if not any(entry.get(key) for key in ("client", "unitId", "machineName", "componentNormalized")):
            raise FrequencyConfigError(f"{label} necesita 'client', 'unitId', 'machineName' o 'componentNormalized'")
        if entry.get("group") is None and entry.get("days") is None and entry.get("hours") is None:
            raise FrequencyConfigError(f"{label} necesita 'group', 'days' y/o 'hours'")
        if entry.get("group") is not None:
            if groups is not None and str(entry["group"]) not in groups:
                raise FrequencyConfigError(f"{label} usa el grupo '{entry['group']}', que no existe")
            if not entry.get("componentNormalized"):
                raise FrequencyConfigError(f"{label}: un 'group' necesita 'componentNormalized'")
        for key in ("days", "hours"):
            if entry.get(key) is not None and not _is_interval(entry[key]):
                raise FrequencyConfigError(f"{label}: '{key}' debe ser un entero positivo")
        parsed.append(Override(
            client=normalize_name(entry.get("client")) or None,
            machine=normalize_name(entry.get("machineName")) or None,
            component=normalize_name(entry.get("componentNormalized")) or None,
            days=None if entry.get("days") is None else int(entry["days"]),
            hours=None if entry.get("hours") is None else int(entry["hours"]),
            unit=normalize_unit_code(entry.get("unitId")),
            group=None if entry.get("group") is None else str(entry["group"]),
        ))
    return tuple(parsed)


def load_config(path: Optional[Path] = None) -> FrequencyConfig:
    """The configuration, re-read whenever the file changes (so edits need no restart)."""
    path = Path(path or CONFIG_PATH)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError as exc:
        raise FrequencyConfigError(f"no se encontró {path.name}") from exc
    cached = _config_cache.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise FrequencyConfigError(f"{path.name} no es un YAML válido: {exc}") from exc
    config = parse_config(raw)
    _config_cache[path] = (stamp, config)
    return config


def local_today() -> date:
    """Today's calendar date where the plant is (the server may run in UTC)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(_DISPLAY_TIMEZONE)).date()
    except Exception:  # pragma: no cover - no tz database: fall back to the server's own date
        return date.today()


# ---------------------------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------------------------

def interval_consumed_pct(days_since: int, group_days: int) -> float:
    """Días / group days, as a percentage (unrounded: this is what classification uses)."""
    return days_since * 100.0 / group_days


def classify_interval(pct: float, config: FrequencyConfig) -> str:
    """Al día / Próxima a vencer / Solicitar muestra for an Intervalo Consumido percentage."""
    tier = classify_severity(pct, low_max=config.proxima_pct, high_min=config.vencida_pct)
    return _STATUS_BY_SEVERITY[tier]


def urgency_rank(status: str) -> int:
    return _URGENCY.get(status, len(_URGENCY))


DAYS_COLUMNS = [
    "unit_id", "machine", "site", "component", "component_normalized", "group", "group_days",
    "last_sample", "days_since", "interval_pct", "due_date", "days_to_due", "avg_hist", "status",
]
# The hours family. `hours_pct` / `hours_status` are the hours basis' own `interval_pct` / `status`
# (the generic pair above holds the requested basis' figures). `hourmeter_limit` is the "Horómetro Límite".
HOURS_COLUMNS = [
    "group_hours", "hours_since", "hours_pct", "hours_to_due", "hourmeter_limit", "avg_hours", "hours_status",
    "hours_quality", "hours_source", "hourmeter_now", "meter_as_of",
]
ROW_COLUMNS = DAYS_COLUMNS + HOURS_COLUMNS

# What the rows read from `sampling_frequency.parquet`: the key, the sample and the hours of each pair.
_FILE_COLUMNS = ["unitId", "componentName", "componentNameNormalized", "lastSampleDate", "avgDaysBetweenSamples",
                 "hoursSince", "hoursQuality", "hoursSource", "hourmeterNow", "meterAsOfDate", "avgHoursBetweenSamples"]


def _empty_rows() -> pd.DataFrame:
    return pd.DataFrame({column: [] for column in ROW_COLUMNS})


def _numeric(frame: pd.DataFrame, column: str) -> pd.Series:
    """A column as plain floats (`<NA>` -> NaN); NaN for every row when the frame lacks it."""
    if column not in frame.columns:
        return pd.Series(float("nan"), index=frame.index, dtype="float64")
    return pd.to_numeric(frame[column], errors="coerce").astype("float64")


def _pairs_from_classified(df: pd.DataFrame) -> pd.DataFrame:
    """One row per unit + component of the oil data: the last sample and the historical average between samples."""
    pairs = df.groupby(["unit_id", "component"], sort=False).agg(
        last_sample=("sample_date", "max"), component_normalized=("component_normalized", "first"),
        avg_hist=("days_prev", "mean"),
    ).reset_index()
    pairs["last_sample"] = pairs["last_sample"].dt.normalize()
    for column in ("hours_since", "avg_hours", "hourmeter_now"):
        pairs[column] = float("nan")
    for column in ("hours_quality", "hours_source", "meter_as_of"):
        pairs[column] = None
    return pairs


def _pairs_from_file(hours: pd.DataFrame, units: pd.DataFrame) -> pd.DataFrame:
    """The same table from `sampling_frequency.parquet`. The file spells a unit the way the hour meter does
    (`BULL_027`); the panel keeps the oil data's own spelling, found through the same normalization."""
    display: Dict[str, str] = {}
    for unit_id in units.index:
        display.setdefault(normalize_unit_code(unit_id), unit_id)
    frame = hours.dropna(subset=["unitId", "componentName", "lastSampleDate"])
    unit_ids = frame["unitId"].map(lambda value: display.get(normalize_unit_code(value)))
    known = unit_ids.notna()          # a unit the oil data does not know is not a unit of this panel
    frame, unit_ids = frame[known], unit_ids[known]
    pairs = pd.DataFrame({
        "unit_id": unit_ids.to_numpy(),
        "component": frame["componentName"].astype(object).to_numpy(),
        "component_normalized": (frame["componentNameNormalized"] if "componentNameNormalized" in frame.columns
                                 else frame["componentName"]).astype(object).to_numpy(),
        "last_sample": pd.to_datetime(frame["lastSampleDate"], errors="coerce").dt.normalize().to_numpy(),
        "avg_hist": _numeric(frame, "avgDaysBetweenSamples").to_numpy(),
        "hours_since": _numeric(frame, "hoursSince").to_numpy(),
        "avg_hours": _numeric(frame, "avgHoursBetweenSamples").to_numpy(),
        "hourmeter_now": _numeric(frame, "hourmeterNow").to_numpy(),
        "hours_quality": frame["hoursQuality"].astype(object).where(frame["hoursQuality"].notna(), None).to_numpy()
        if "hoursQuality" in frame.columns else None,
        "hours_source": frame["hoursSource"].astype(object).where(frame["hoursSource"].notna(), None).to_numpy()
        if "hoursSource" in frame.columns else None,
        "meter_as_of": pd.to_datetime(frame["meterAsOfDate"], errors="coerce").to_numpy()
        if "meterAsOfDate" in frame.columns else pd.NaT,
    })
    return pairs.dropna(subset=["last_sample"]).reset_index(drop=True)


def build_frequency_rows(classified: pd.DataFrame, config: FrequencyConfig, today: Optional[date] = None, *,
                         client: Optional[str] = None, hours: Optional[pd.DataFrame] = None,
                         basis: str = DAYS) -> pd.DataFrame:
    """One row per unit + component of the client that the configuration maps to a group.

    `classified` is the client's classified oil frame (it names the units, their machine type and site).
    `hours` is the client's `sampling_frequency.parquet`: when given, it is where the pairs, their last
    sample and their averages come from - the same rows whichever the `basis` - and it carries the hours
    since each sample. Without it the pairs come from `classified` and the hours columns are empty
    (only the `DAYS` basis can be asked for). `client` selects the overrides that name a client.

    Rows are returned in no particular order; see `sort_rows`. Sampled rows carry the last sample, the
    days since it, the interval consumed, the limit and the historical average of the requested `basis`
    (both families are filled, `status` and `interval_pct` are the basis' own); "Sin muestra" rows carry none.
    """
    if basis not in BASES:
        raise ValueError(f"basis must be one of {BASES}, got {basis!r}")
    if basis == HOURS and hours is None:
        raise ValueError("the hours basis needs the sampling frequency file")
    if classified is None or classified.empty or not config.can_assign(client):
        return _empty_rows()
    today = today or local_today()
    needed = {"unitId", "machineName", "componentName", "sampleDate"}
    if not needed.issubset(classified.columns):
        return _empty_rows()

    df = pd.DataFrame({
        "unit_id": classified["unitId"],
        "machine": classified["machineName"],
        "site": classified["site"] if "site" in classified.columns else None,
        "component": classified["componentName"],
        "component_normalized": (classified["componentNameNormalized"]
                                 if "componentNameNormalized" in classified.columns else classified["componentName"]),
        "sample_date": pd.to_datetime(classified["sampleDate"], errors="coerce"),
        "days_prev": (pd.to_numeric(classified["daysSincePrevious"], errors="coerce")
                      if "daysSincePrevious" in classified.columns else float("nan")),
    })
    df = df.dropna(subset=["unit_id", "machine", "component", "sample_date"])
    if df.empty:
        return _empty_rows()

    df["machine_key"] = df["machine"].map(normalize_name)
    df["component_key"] = df["component_normalized"].map(normalize_name)
    # The unit's machine type and site never change; the first row speaks for it.
    units = df.drop_duplicates("unit_id").set_index("unit_id")[["machine", "machine_key", "site"]]

    pairs = _pairs_from_classified(df) if hours is None else _pairs_from_file(hours, units)
    pairs["machine_key"] = pairs["unit_id"].map(units["machine_key"])
    pairs["component_key"] = pairs["component_normalized"].map(normalize_name)
    pairs["name_key"] = pairs["component"].map(normalize_name)          # the component's own name, for a client's mapping
    pairs["unit_key"] = pairs["unit_id"].map(lambda value: normalize_unit_code(value) or "")
    # The group of each pair: the client's and the unit's own rules first, the global mapping last (`group_for`).
    pairs["group"] = [config.group_for(client, machine_key, component_key, unit_key, name_key)
                      for machine_key, component_key, unit_key, name_key
                      in zip(pairs["machine_key"], pairs["component_key"], pairs["unit_key"], pairs["name_key"])]
    sampled = pairs[pairs["group"].notna()].copy()
    today_ts = pd.Timestamp(today)

    # The interval of each row: its group's, or the most specific override's (in each basis).
    resolved = [config.interval_for(group, client, machine_key, component_key, unit_key)
                for group, machine_key, component_key, unit_key
                in zip(sampled["group"], sampled["machine_key"], sampled["component_key"], sampled["unit_key"])]
    sampled["group_days"] = [days for days, _ in resolved]
    sampled["group_hours"] = [float("nan") if hours_interval is None else float(hours_interval)
                              for _, hours_interval in resolved]

    # Días: calendar days since the last sample, counted up to today.
    # A sample dated in the future is a data slip: it counts as taken today, not as a negative age.
    sampled["days_since"] = (today_ts - sampled["last_sample"]).dt.days.clip(lower=0)
    sampled["interval_pct"] = sampled["days_since"] * 100.0 / sampled["group_days"]
    sampled["due_date"] = sampled["last_sample"] + pd.to_timedelta(sampled["group_days"], unit="D")
    sampled["days_to_due"] = sampled["group_days"] - sampled["days_since"]
    sampled["status"] = sampled["interval_pct"].map(lambda pct: classify_interval(pct, config))

    # Horas: hours operated since it, from the hour meter. A sampled component without them is "Sin horómetro".
    sampled["hours_pct"] = sampled["hours_since"] * 100.0 / sampled["group_hours"]
    sampled["hours_to_due"] = sampled["group_hours"] - sampled["hours_since"]
    sampled["hourmeter_limit"] = sampled["hourmeter_now"] - sampled["hours_since"] + sampled["group_hours"]
    sampled["hours_status"] = sampled["hours_pct"].map(
        lambda pct: SIN_HOROMETRO if pd.isna(pct) else classify_interval(pct, config))
    if basis == HOURS:
        sampled["interval_pct"] = sampled["hours_pct"]
        sampled["status"] = sampled["hours_status"]

    sampled["machine"] = sampled["unit_id"].map(units["machine"])
    sampled["site"] = sampled["unit_id"].map(units["site"])
    rows: List[dict] = sampled.reindex(columns=ROW_COLUMNS).to_dict("records")

    # "Sin muestra": a mapped component this unit has no row for, provided the client's fleet of that
    # machine type does have it (otherwise the name is just spelled differently in this client).
    fleet_has = sampled.groupby("machine_key")["component_key"].agg(set).to_dict()
    unit_has = sampled.groupby("unit_id")["component_key"].agg(set).to_dict()
    expected = config.components_by_machine()
    for unit_id, unit in units.iterrows():
        listed = expected.get(unit["machine_key"], {})
        unit_key = normalize_unit_code(unit_id) or ""
        for component_key, mapped_group in listed.items():
            if component_key in unit_has.get(unit_id, set()) or component_key not in fleet_has.get(unit["machine_key"], set()):
                continue
            # It has no name of its own: the normalized one stands in (like the `component` of the row below).
            group = config.group_for(client, unit["machine_key"], component_key, unit_key) or mapped_group
            days, hours_interval = config.interval_for(group, client, unit["machine_key"], component_key, unit_key)
            rows.append({
                "unit_id": unit_id, "machine": unit["machine"], "site": unit["site"],
                "component": component_key, "component_normalized": component_key,
                "group": group, "group_days": days, "group_hours": hours_interval,
                "last_sample": pd.NaT, "days_since": None, "interval_pct": float("nan"),
                "due_date": pd.NaT, "days_to_due": None, "avg_hist": None, "status": SIN_MUESTRA,
                "hours_status": SIN_MUESTRA,
            })

    if not rows:
        return _empty_rows()
    result = pd.DataFrame(rows, columns=ROW_COLUMNS)
    result["days_since"] = result["days_since"].astype("Int64")
    result["days_to_due"] = result["days_to_due"].astype("Int64")
    result["avg_hist"] = result["avg_hist"].astype("Float64")
    for column in ("group_hours", "hours_since", "hours_pct", "hours_to_due", "hourmeter_limit", "avg_hours",
                   "hourmeter_now"):
        result[column] = pd.to_numeric(result[column], errors="coerce").astype("Float64")
    result["meter_as_of"] = pd.to_datetime(result["meter_as_of"], errors="coerce")
    return result


# ---------------------------------------------------------------------------------------------
# Filtering, ordering, summaries
# ---------------------------------------------------------------------------------------------

def filter_rows(rows: pd.DataFrame, site=None, fleet=None, component=None, group=None, status=None) -> pd.DataFrame:
    """Rows matching the panel's filters; a falsy filter does not restrict."""
    if rows.empty:
        return rows
    mask = pd.Series(True, index=rows.index)
    if site:
        mask &= rows["site"] == site
    if fleet:
        mask &= rows["machine"] == fleet
    if component:
        mask &= rows["component"] == component
    if group:
        mask &= rows["group"] == group
    if status:
        mask &= rows["status"] == status
    return rows[mask]


def sort_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """The components in the order a unit's detail lists them.

    Solicitar muestra first (highest Intervalo Consumido first), then Sin muestra, Próxima a vencer and
    Al día (each by highest Intervalo Consumido). Ties fall back to the unit and component so the order
    is deterministic.
    """
    if rows.empty:
        return rows
    frame = rows.assign(_urgency=rows["status"].map(urgency_rank),
                        _pct=-rows["interval_pct"].astype("float64"))
    ordered = frame.sort_values(["_urgency", "_pct", "unit_id", "component"], na_position="last", kind="mergesort")
    return ordered.drop(columns=["_urgency", "_pct"])


# ---------------------------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------------------------
#
# The unit is the primary row of the panel; its components are the detail. A unit summary is a
# plain dict (JSON-safe, so it can sit in a dcc.Store as is) computed over the rows it is given:
# with the filters applied, M is the number of *matching* components and every figure follows.

def _text_date(value) -> Optional[str]:
    return None if pd.isna(value) else pd.Timestamp(value).strftime("%Y-%m-%d")


def summarize_units(rows: pd.DataFrame, basis: str = DAYS) -> List[dict]:
    """One summary per unit of `rows`, in the default order (see `sort_units`).

    Keys: `unit_id`, `machine`, `site`; `status` (the worst component status, in the order Solicitar
    muestra, Sin muestra, Próxima a vencer, Al día); `total` (components, Sin muestra included) and
    one count per status (`solicitar`, `sin_muestra`, `proxima`, `al_dia`); `max_pct` (the highest
    Intervalo Consumido); `late_component`, `late_days_to_due`, `late_pct` ("Más Atrasado": the
    overdue component with the highest Intervalo Consumido or, with none overdue, the one nearest to
    expire; None without a sampled component); `latest_sample` and `latest_days` (the most recent
    Última Muestra of the unit and its age in days).

    In the `HOURS` basis the same summary is measured in hours: a "Sin horómetro" component (sampled, but
    with no hours) is counted under `sin_horometro` and ranks like "Sin muestra"; it has no figure to
    measure, so it never is the "Más Atrasado" nor counts for `max_pct`, but its sample is still the unit's
    latest if it is the most recent. `late_days_to_due` is then `late_hours_to_due`, and the unit also
    carries `latest_hours` (the hours operated since the most recent sample, of that component),
    `latest_estimate` (whether that figure is an estimate) and `meter_as_of` (the unit's hour-meter date).
    """
    if rows is None or rows.empty:
        return []
    hours = basis == HOURS
    count_keys = HOURS_STATUSES if hours else STATUSES
    due_column = "hours_to_due" if hours else "days_to_due"
    late_key = "late_hours_to_due" if hours else "late_days_to_due"
    units: List[dict] = []
    for unit_id, group in rows.groupby("unit_id", sort=False):
        statuses = group["status"].tolist()
        counts = {status: statuses.count(status) for status in count_keys}
        with_sample = group[group["status"] != SIN_MUESTRA]
        sampled = with_sample[~with_sample["status"].isin(UNMEASURED)].assign(
            _pct=lambda frame: frame["interval_pct"].astype("float64"),
            _due=lambda frame: frame[due_column].astype("float64"),
        )
        unit = {
            "unit_id": unit_id, "machine": group["machine"].iloc[0],
            "site": None if pd.isna(group["site"].iloc[0]) else group["site"].iloc[0],
            "status": min(statuses, key=urgency_rank), "total": len(statuses),
            "solicitar": counts[SOLICITAR], "sin_muestra": counts[SIN_MUESTRA],
            "proxima": counts[PROXIMA], "al_dia": counts[AL_DIA],
            "max_pct": None, "late_component": None, late_key: None, "late_pct": None,
            "latest_sample": None, "latest_days": None,
        }
        if hours:
            unit.update(sin_horometro=counts[SIN_HOROMETRO], latest_hours=None, latest_estimate=False, meter_as_of=None)
        if not sampled.empty:
            overdue = sampled[sampled["status"] == SOLICITAR]
            if not overdue.empty:
                late = overdue.sort_values(["_pct", "component"], ascending=[False, True], kind="mergesort").iloc[0]
            else:
                late = sampled.sort_values(["_due", "_pct", "component"], ascending=[True, False, True],
                                           kind="mergesort").iloc[0]
            unit.update(
                max_pct=float(sampled["_pct"].max()),
                late_component=late["component"], late_pct=float(late["_pct"]),
            )
            unit[late_key] = hours_to_whole(late["_due"])
            if hours:
                unit["late_estimate"] = is_estimate(late["hours_quality"], late["hours_source"])
        if not with_sample.empty:
            unit.update(latest_sample=_text_date(with_sample["last_sample"].max()),
                        latest_days=int(with_sample["days_since"].min()))
            if hours:
                latest = with_sample.sort_values(["last_sample", "component"], ascending=[False, True],
                                                 kind="mergesort").iloc[0]
                since = latest["hours_since"]
                unit.update(
                    latest_hours=None if pd.isna(since) else float(since),
                    latest_estimate=is_estimate(latest["hours_quality"], latest["hours_source"]),
                    meter_as_of=_text_date(group["meter_as_of"].max()) if group["meter_as_of"].notna().any() else None,
                )
        units.append(unit)
    return sort_units(units, basis=basis)


def _default_order(unit: dict) -> tuple:
    # Most components to request first; ties by the highest Intervalo Consumido (a unit with none sorts last).
    pct = unit["max_pct"] if unit["max_pct"] is not None else -1.0
    return (-unit["solicitar"], -pct, unit["unit_id"].casefold(), unit["unit_id"])


# Sortable columns of the unit list (column id -> sort key; None sorts last in either direction).
UNIT_SORT_KEYS = {
    "unit_id": lambda unit: unit["unit_id"].casefold(),
    "status": lambda unit: urgency_rank(unit["status"]),
    "pending": lambda unit: (unit["solicitar"], unit["total"]),
    "late": lambda unit: unit["late_hours_to_due"] if "late_hours_to_due" in unit else unit["late_days_to_due"],
    "latest": lambda unit: unit["latest_sample"],         # ISO dates sort as text
}                                                         # ("late": most overdue first when ascending)


def sort_units(units: List[dict], column: Optional[str] = None, ascending: bool = True, basis: str = DAYS) -> List[dict]:
    """The units in the default order (no column given) or sorted by one column.

    Default order: most components in Solicitar muestra first, ties by the highest Intervalo Consumido.
    A column sort keeps the default order among equal values, and units with nothing to sort on (no
    sampled component) go last whichever the direction. `basis` is only a reminder of what the units
    were measured in: the summaries carry it in their own keys (`late_hours_to_due`).
    """
    ordered = sorted(units, key=_default_order)
    key = UNIT_SORT_KEYS.get(column or "")
    if key is None:
        return ordered
    valued = [unit for unit in ordered if key(unit) is not None]
    missing = [unit for unit in ordered if key(unit) is None]
    valued.sort(key=key, reverse=not ascending)           # a reversed sort is still stable
    return valued + missing


def status_counts(rows: pd.DataFrame, basis: str = DAYS) -> Dict[str, int]:
    """Rows per status; the Horas basis also counts "Sin horómetro"."""
    counts = {status: 0 for status in (HOURS_STATUSES if basis == HOURS else STATUSES)}
    if not rows.empty:
        for status, count in rows["status"].value_counts().items():
            counts[status] = int(count)
    return counts


@dataclass(frozen=True)
class GroupSummary:
    group: Group
    total: int
    overdue: int                   # rows in Solicitar muestra
    components: List[str]          # normalized names, sorted
    avg_between_samples: Optional[float]   # days, or hours in the Horas basis


def group_summaries(rows: pd.DataFrame, config: FrequencyConfig, basis: str = DAYS) -> List[GroupSummary]:
    """One summary per configured group, over the given (already filtered) rows; the historical average is
    in the basis' own unit (days, or the hours between samples)."""
    summaries = []
    average_column = "avg_hours" if basis == HOURS else "avg_hist"
    for group in config.ordered_groups(basis):
        mine = rows[rows["group"] == group.key] if not rows.empty else rows
        if mine.empty:
            summaries.append(GroupSummary(group, 0, 0, [], None))
            continue
        averages = mine[average_column].dropna().astype("float64")
        summaries.append(GroupSummary(
            group=group,
            total=len(mine),
            overdue=int((mine["status"] == SOLICITAR).sum()),
            components=sorted({str(c) for c in mine["component_normalized"].dropna()}),
            avg_between_samples=float(averages.mean()) if len(averages) else None,
        ))
    return summaries


def data_as_of(classified: pd.DataFrame) -> Optional[pd.Timestamp]:
    """The latest `reportDate` of the client ("Datos al ..."), or None without reports."""
    if classified is None or classified.empty or "reportDate" not in classified.columns:
        return None
    latest = pd.to_datetime(classified["reportDate"], errors="coerce").max()
    return None if pd.isna(latest) else latest.normalize()


def format_days(value: Optional[float]) -> str:
    """`N d` for a number of days (whole days, rounded), or an em dash without one."""
    if value is None or (isinstance(value, float) and math.isnan(value)) or pd.isna(value):
        return "—"
    return f"{int(round(float(value)))} d"


def round_half_up(value) -> int:
    """Whole number, halves away from zero's neighbour upwards (Python's `round` goes to the even one: 102.5 -> 102)."""
    return int(math.floor(float(value) + 0.5))


def hours_to_whole(hours) -> int:
    """The time left, in whole hours: rounded, except that a fraction of an hour that has not run out yet is
    one hour, not "now" (a component at 99 % must not read "Vence ahora")."""
    whole = round_half_up(hours)
    return 1 if whole == 0 and float(hours) > 0 else whole


def format_number(value) -> str:
    """A whole number with a dot as thousands separator, the way the panel's Spanish reads: 5017 -> `5.017`."""
    return f"{round_half_up(value):,}".replace(",", ".")


def format_hours(value: Optional[float]) -> str:
    """`1.234 h` for a number of hours (whole hours, rounded, thousands separated by a dot), or an em dash."""
    if value is None or pd.isna(value):
        return "—"
    return f"{format_number(value)} h"


def is_estimate(quality, source) -> bool:
    """Whether an hours figure is an estimate (shown with a "≈"): low-quality, or taken from the oil report."""
    return bool((not pd.isna(quality) and quality == QUALITY_LOW)
                or (not pd.isna(source) and source == SOURCE_OIL_REPORT))

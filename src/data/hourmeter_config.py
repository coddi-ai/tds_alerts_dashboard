"""Configuration of the hour-meter pipeline (``config/hourmeter.yaml``) and the paths of its files.

One block per client, with the defaults underneath it. Nothing here reads data: the pipeline
(``hourmeter_pipeline``), its two stages and the dashboard all take their rules from this module, so a
threshold, a column alias or a manufacturer is changed in the YAML and nowhere else.

The same module owns the unit-code rule (``BULL-040`` -> ``BULL_040``) because the dashboard has to
apply exactly the rule the pipeline applied when it matches the oil units against the hour-meter ones.

No Dash import: data modules and the dashboard both use it.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import time as day_time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import pandas as pd
import yaml

from src.data.catalog import dashboard_data_root

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "hourmeter.yaml"

DAILY_FILE = "hourmeter_daily.parquet"
FREQUENCY_FILE = "sampling_frequency.parquet"
RUN_FILE = "hourmeter_run.json"
LOCK_FILE = ".hourmeter.lock"
HOURMETERS_FOLDER = "hourmeters"

# The canonical field names the stages work with, and which of them a file must provide.
REQUIRED_FIELDS = ("unitCode", "date", "measure", "value")
OPTIONAL_FIELDS = ("timestamp", "vin")
ALL_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS


class HourmeterConfigError(ValueError):
    """The hour-meter configuration is missing or malformed."""


@dataclass(frozen=True)
class FileSettings:
    """What one manufacturer's file is read with."""

    measure: str
    columns: Mapping[str, Tuple[str, ...]]


@dataclass(frozen=True)
class ClientSettings:
    client: str
    measure: str
    columns: Mapping[str, Tuple[str, ...]]
    upper: bool
    replacements: Tuple[Tuple[str, str], ...]
    alias_file: Optional[str]
    min_valid_hours: Optional[float]
    noise_tolerance_hours: float
    jump_tolerance_hours: float
    max_hours_per_day: float
    max_interpolation_gap_days: int
    meter_stale_days: int
    schedule_minutes: float
    midnight_time: day_time
    timezone: str
    manufacturers: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # file stem (casefolded) -> overrides

    def for_file(self, stem: str) -> FileSettings:
        """The reading rules of the file named ``stem`` (``CAT``, ``Volvo``...), case-insensitive."""
        override = self.manufacturers.get(stem.casefold(), {})
        columns = dict(self.columns)
        columns.update(override.get("columns", {}))
        return FileSettings(measure=override.get("measure", self.measure), columns=columns)

    def normalize(self, value) -> Optional[str]:
        """One unit code in the client's spelling; None for an empty / missing one."""
        return normalize_unit_code(value, self.upper, self.replacements)

    def normalize_series(self, values: pd.Series) -> pd.Series:
        """Vectorised :meth:`normalize` (``<NA>`` where the code is empty)."""
        text = values.astype("string").str.strip()
        text = text.mask(text == "")
        if self.upper:
            text = text.str.upper()
        for old, new in self.replacements:
            text = text.str.replace(old, new, regex=False)
        return text

    def identity(self) -> dict:
        """Everything that changes what a run produces. Hashed into the run's fingerprint, so editing the
        YAML makes the next run rebuild even though no data changed."""
        return {
            "measure": self.measure, "columns": {k: list(v) for k, v in sorted(self.columns.items())},
            "upper": self.upper, "replacements": [list(pair) for pair in self.replacements],
            "aliasFile": self.alias_file, "minValidHours": self.min_valid_hours,
            "noiseToleranceHours": self.noise_tolerance_hours, "jumpToleranceHours": self.jump_tolerance_hours,
            "maxHoursPerDay": self.max_hours_per_day, "maxInterpolationGapDays": self.max_interpolation_gap_days,
            "meterStaleDays": self.meter_stale_days, "timezone": self.timezone,
            "manufacturers": {
                stem: {"measure": body.get("measure"),
                       "columns": {k: list(v) for k, v in sorted(body.get("columns", {}).items())}}
                for stem, body in sorted(self.manufacturers.items())
            },
        }

    def config_hash(self) -> str:
        return hashlib.sha256(json.dumps(self.identity(), sort_keys=True).encode("utf-8")).hexdigest()[:16]


def normalize_unit_code(value, upper: bool = True,
                        replacements: Sequence[Tuple[str, str]] = (("-", "_"), (" ", "_"))) -> Optional[str]:
    """``' bull-040 '`` -> ``BULL_040``. The default arguments are the rule of every client today; a client's
    own rule comes from :meth:`ClientSettings.normalize`."""
    if value is None or (isinstance(value, float) and math.isnan(value)) or value is pd.NA:
        return None
    text = str(value).strip()
    if not text:
        return None
    if upper:
        text = text.upper()
    for old, new in replacements:
        text = text.replace(old, new)
    return text


# ---------------------------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------------------------

_cache: Dict[Path, Tuple[int, Dict[str, ClientSettings]]] = {}


def _aliases(raw, label: str) -> Tuple[str, ...]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)) or not raw or not all(isinstance(item, str) and item.strip() for item in raw):
        raise HourmeterConfigError(f"{label} must be a non-empty list of column names")
    return tuple(item.strip() for item in raw)


def _columns(raw, label: str, require_all: bool) -> Dict[str, Tuple[str, ...]]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise HourmeterConfigError(f"{label} must map a field to its column aliases")
    unknown = sorted(set(raw) - set(ALL_FIELDS))
    if unknown:
        raise HourmeterConfigError(f"{label}: unknown field(s) {unknown}; valid: {list(ALL_FIELDS)}")
    columns = {name: _aliases(body, f"{label}.{name}") for name, body in raw.items()}
    if require_all:
        missing = [name for name in ALL_FIELDS if name not in columns]
        if missing:
            raise HourmeterConfigError(f"{label} lacks the field(s) {missing}")
    return columns


def _number(raw: Mapping[str, Any], key: str, minimum: float = 0.0, integer: bool = False, nullable: bool = False):
    value = raw.get(key)
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < minimum or (integer and int(value) != value):
        kind = "an integer" if integer else "a number"
        raise HourmeterConfigError(f"'{key}' must be {kind} >= {minimum:g}, got {value!r}")
    return int(value) if integer else float(value)


def _parse_time(value) -> day_time:
    parts = str(value).strip().split(":")
    try:
        return day_time(int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)
    except (ValueError, IndexError) as exc:
        raise HourmeterConfigError(f"'midnightTime' must be HH:MM, got {value!r}") from exc


def _manufacturers(raw) -> Dict[str, Dict[str, Any]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise HourmeterConfigError("'manufacturers' must map a file name to its overrides")
    result: Dict[str, Dict[str, Any]] = {}
    for stem, body in raw.items():
        if not isinstance(body, dict):
            raise HourmeterConfigError(f"manufacturers.{stem} must be a map")
        entry: Dict[str, Any] = {}
        if body.get("measure") is not None:
            entry["measure"] = str(body["measure"])
        if body.get("columns") is not None:
            entry["columns"] = _columns(body["columns"], f"manufacturers.{stem}.columns", require_all=False)
        result[str(stem).casefold()] = entry
    return result


def parse_config(raw) -> Dict[str, ClientSettings]:
    """Validate the parsed YAML; returns ``{client (lowercase): ClientSettings}``."""
    if not isinstance(raw, dict) or not isinstance(raw.get("defaults"), dict):
        raise HourmeterConfigError("the file needs a 'defaults' map and a 'clients' map")
    clients_raw = raw.get("clients") or {}
    if not isinstance(clients_raw, dict):
        raise HourmeterConfigError("'clients' must map a client to its overrides")

    result: Dict[str, ClientSettings] = {}
    for name, override in clients_raw.items():
        if override is not None and not isinstance(override, dict):
            raise HourmeterConfigError(f"clients.{name} must be a map")
        merged: Dict[str, Any] = {**raw["defaults"], **(override or {})}
        columns = {**_columns(raw["defaults"].get("columns"), "defaults.columns", require_all=True),
                   **_columns((override or {}).get("columns"), f"clients.{name}.columns", require_all=False)}
        normalization = merged.get("unitNormalization") or {}
        replacements = normalization.get("replace") or {}
        if not isinstance(replacements, dict) or not all(isinstance(k, str) and k and isinstance(v, str)
                                                          for k, v in replacements.items()):
            raise HourmeterConfigError("'unitNormalization.replace' must map text to its replacement")
        measure = merged.get("measure")
        if not isinstance(measure, str) or not measure.strip():
            raise HourmeterConfigError("'measure' must be the name of the hour-meter measure")
        alias_file = merged.get("aliasFile")
        result[str(name).lower()] = ClientSettings(
            client=str(name).lower(),
            measure=measure.strip(),
            columns=columns,
            upper=bool(normalization.get("upper", True)),
            replacements=tuple((str(k), str(v)) for k, v in replacements.items()),
            alias_file=str(alias_file) if alias_file else None,
            min_valid_hours=_number(merged, "minValidHours", minimum=-math.inf, nullable=True),
            noise_tolerance_hours=_number(merged, "noiseToleranceHours"),
            jump_tolerance_hours=_number(merged, "jumpToleranceHours"),
            max_hours_per_day=_number(merged, "maxHoursPerDay", minimum=0.0001),
            max_interpolation_gap_days=_number(merged, "maxInterpolationGapDays", integer=True),
            meter_stale_days=_number(merged, "meterStaleDays", integer=True),
            schedule_minutes=_number(merged, "scheduleMinutes", minimum=1),
            midnight_time=_parse_time(merged.get("midnightTime", "00:05")),
            timezone=str(merged.get("timezone") or "America/Santiago"),
            manufacturers=_manufacturers(merged.get("manufacturers")),
        )
    return result


def load_config(path: Optional[Path] = None) -> Dict[str, ClientSettings]:
    """Every configured client, re-read whenever the file changes (so an edit needs no restart)."""
    path = Path(path or CONFIG_PATH)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError as exc:
        raise HourmeterConfigError(f"{path.name} was not found") from exc
    cached = _cache.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise HourmeterConfigError(f"{path.name} is not valid YAML: {exc}") from exc
    parsed = parse_config(raw)
    _cache[path] = (stamp, parsed)
    return parsed


def configured_clients(path: Optional[Path] = None) -> List[str]:
    return sorted(load_config(path))


def client_settings(client: str, path: Optional[Path] = None) -> Optional[ClientSettings]:
    """The client's block, or None when the client is not configured (the job then leaves it alone)."""
    return load_config(path).get(str(client).lower())


# ---------------------------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------------------------

def input_dir(client: str, root=None) -> Optional[Path]:
    """``data/auxiliar/hourmeters/{client}/``, or None when the client has no such folder.

    The folder is found ignoring case: the data lands as ``EMIN`` while the app names clients in lowercase,
    and a Linux container tells the two apart."""
    base = dashboard_data_root(root) / "auxiliar" / HOURMETERS_FOLDER
    try:
        for entry in base.iterdir():
            if entry.is_dir() and entry.name.casefold() == str(client).casefold():
                return entry
    except OSError:
        return None
    return None


def output_dir(client: str, root=None) -> Path:
    """``data/auxiliar/golden/{client}/`` (lowercase, like every other golden folder)."""
    return dashboard_data_root(root) / "auxiliar" / "golden" / str(client).lower()


def daily_path(client: str, root=None) -> Path:
    return output_dir(client, root) / DAILY_FILE


def frequency_path(client: str, root=None) -> Path:
    return output_dir(client, root) / FREQUENCY_FILE


def run_path(client: str, root=None) -> Path:
    return output_dir(client, root) / RUN_FILE


def lock_path(client: str, root=None) -> Path:
    return output_dir(client, root) / LOCK_FILE


def classified_path(client: str, root=None) -> Path:
    return dashboard_data_root(root) / "oil" / "golden" / str(client).lower() / "classified.parquet"

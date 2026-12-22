"""Read-only adapter for the dashboard's existing multi-client data layout."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.campbell_ai.errors import CampbellDataError
from src.campbell_ai.oil_limits import (
    FOUR_LIMIT_ESSAY_STATES,
    LIMIT_BASIS_AVERAGED,
    LIMIT_BASIS_LABELS,
    classify_four_limit,
    four_limit_reference,
)
from src.campbell_ai.oil_entities import (
    LEVEL_COMPONENT,
    LEVEL_MACHINE,
    SAMPLE_DATE_COLUMNS,
    SAMPLE_ID_COLUMNS,
    SCOPE_HISTORY,
    SCOPE_LATEST,
    SCOPE_LATEST_IN_PERIOD,
    latest_sample_per_component,
    resolve_catalog_key,
    sample_scope_payload,
)
from src.campbell_ai.signals import state_series
from src.data import alert_partitions as alert_store
from src.data import telemetry_partitions as telemetry_store
from src.data.lab_kpis import compute_lab_kpis, lab_kpis_by_unit
from src.data import unit_filter
from src.data.alert_scope import scope_alerts
from src.data.maintenance_fleet import rebuild_fleet_daily
from src.campbell_ai.identity import normalize_client_id
from src.campbell_ai import maintenance_kpis
from src.campbell_ai.resources import CACHES, MEGABYTE, FrameCache, budget_from_env
from src.campbell_ai import index as vocabulary_index
from src.campbell_ai.schema import declared_columns
from src.campbell_ai.temporal import DEFAULT_TIMEZONE, current_temporal_context
from src.charts.signals import signal_label

logger = logging.getLogger("campbell_ai.data")

# Read size for the row counter below. Measured across the largest datasets here, going
# above ~512 KB buys no speed (the cost is the byte scan, not syscalls) while each read
# allocates a buffer this size, so the smaller value is strictly better. Peak stays under
# a megabyte regardless of file size.
_COUNT_CHUNK_BYTES = 512 * 1024


def count_csv_data_rows(file_path: Path, chunk_bytes: int = _COUNT_CHUNK_BYTES) -> int:
    """Count data rows in a CSV without parsing it, in constant memory.

    Row counts are needed for dataset validation and catalogue descriptions, and the
    obvious way to get one - ``len(pd.read_csv(path, usecols=[0]))`` - is a trap: CSV is
    not columnar, so pandas tokenizes *every* field of every row to find the column
    boundaries, and under ``low_memory=False`` holds the whole file as one block. On the
    largest file here (25 MB, 128 columns) that is a full parse to answer a question about
    file structure. Measured across these datasets, scanning bytes instead is ~9x faster
    (0.47s to 0.05s for CDA's three large CSVs) with a flat ~1 MB peak.

    Newlines inside quoted fields are excluded, which is the reason a plain
    ``.count(b'\\n')`` was not already being used. Chunks are split on the quote character
    and only segments outside quotes are counted, with the quote state carried across
    chunk boundaries; RFC 4180 escaped quotes ('""') flip parity twice and net out
    correctly.

    Args:
        file_path: Path to the CSV file
        chunk_bytes: Read size; only affects the memory/syscall trade-off

    Returns:
        Number of data rows, excluding the header. 0 for a missing, empty or header-only
        file.
    """
    try:
        total_lines = 0
        inside_quotes = False
        last_byte = b""

        with open(file_path, "rb") as handle:
            while True:
                chunk = handle.read(chunk_bytes)
                if not chunk:
                    break
                last_byte = chunk[-1:]

                if b'"' not in chunk and not inside_quotes:
                    # Overwhelmingly the common case; let the C implementation do it.
                    total_lines += chunk.count(b"\n")
                    continue

                for index, segment in enumerate(chunk.split(b'"')):
                    # Even segments sit outside quotes once `inside_quotes` is folded in.
                    if (index % 2 == 0) != inside_quotes:
                        total_lines += segment.count(b"\n")
                # An odd number of quotes in this chunk leaves the state flipped.
                if chunk.count(b'"') % 2 == 1:
                    inside_quotes = not inside_quotes

        if not last_byte:
            return 0
        # A final line with no trailing newline still holds a row.
        if last_byte != b"\n":
            total_lines += 1
        # The header is a line but not a row.
        return max(0, total_lines - 1)

    except OSError as exc:
        logger.warning("Could not count rows in %s: %s", file_path, exc)
        return 0


@dataclass(frozen=True)
class DatasetSpec:
    key: str
    path_template: str
    label: str
    required_column_groups: tuple[tuple[str, ...], ...] = ()


DATASETS: tuple[DatasetSpec, ...] = (
    DatasetSpec(
        "alerts",
        # Weekly partitions written by scripts/partition_alerts.py; this path is their index, which
        # exists exactly when the client has alert partitions. The whole history is read through
        # `_read_alert_partitions`, never as a CSV.
        "alerts/golden/{client}/" + alert_store.INDEX_FILE,
        "Alertas consolidadas",
        (("UnitId", "Unit", "unit_id"), ("Timestamp", "Fecha", "event_ts")),
    ),
    DatasetSpec(
        "oil_classified",
        "oil/golden/{client}/classified.parquet",
        "Muestras de aceite clasificadas",
        (("unitId", "unit_id", "UnitId"), ("sampleDate", "reportDate")),
    ),
    DatasetSpec(
        "oil_machine_status",
        "oil/golden/{client}/machine_status.parquet",
        "Estado de equipos por aceite",
        (("unit_id", "unitId", "UnitId"), ("overall_status", "report_status")),
    ),
    DatasetSpec(
        "oil_limits",
        "oil/golden/{client}/stewart_limits.parquet",
        "Limites de aceite (tres umbrales, formato legacy)",
    ),
    DatasetSpec(
        "oil_limits_four",
        "oil/golden/{client}/stewart_limits_four.parquet",
        "Limites de aceite vigentes (LIC/LIM/LSM/LSC)",
        (("client",), ("component",), ("essay",), ("LSM",), ("LSC",)),
    ),
    DatasetSpec(
        "telemetry_machine_status",
        "telemetry/golden/{client}/machine_status.parquet",
        "Estado de equipos por telemetria",
        (("unit_id", "unitId", "UnitId"), ("overall_status", "component_status")),
    ),
    DatasetSpec(
        "telemetry_classified",
        "telemetry/golden/{client}/classified.parquet",
        "Componentes clasificados por telemetria",
        (("unit_id", "unitId", "UnitId"), ("component_status", "overall_status")),
    ),
    DatasetSpec(
        "maintenance_actions",
        "mantentions/golden/{client}/Maintance_Labeler_Views/query_3_actions_all_equipment.parquet",
        "Acciones de mantenimiento",
        (("machine_code", "machine_id", "UnitId"), ("change_date", "event_ts")),
    ),
    DatasetSpec(
        "maintenance_summary",
        "mantentions/golden/{client}/Resumen_Semanal_Completo.csv",
        "Resumen semanal de mantenimiento",
        (("UnitId", "machine_code", "machine_id"), ("Summary", "Tasks_List")),
    ),
    # The three sources behind the KPI cards of Monitoreo > Mantenciones. Query 8 is required
    # by the KPI analysis; query 5 adds MTBF/MTTR and query 9 the fleet-wide calendar some
    # clients' availability is divided by, and the analysis degrades without either.
    DatasetSpec(
        "maintenance_hours_monthly",
        "mantentions/golden/{client}/Maintance_Labeler_Views/query_8_intervention_hours_monthly.parquet",
        "Horas detenidas por equipo y mes",
        (("machine_code",), ("year_month",), ("intervention_hours",), ("calendar_hours_month",)),
    ),
    DatasetSpec(
        "maintenance_reliability",
        "mantentions/golden/{client}/Maintance_Labeler_Views/query_5_reliability_monthly.parquet",
        "Confiabilidad mensual por equipo (fallas, MTBF, MTTR)",
        (("machine_code",), ("year_month",), ("n_failures",), ("total_downtime_hours",)),
    ),
    DatasetSpec(
        "maintenance_fleet_daily",
        "mantentions/golden/{client}/Maintance_Labeler_Views/query_9_fleet_intervention_daily.parquet",
        "Horas detenidas de la flota por dia",
        (("day",), ("intervention_hours",), ("calendar_hours_fleet",)),
    ),
    DatasetSpec(
        "alerts_detail",
        # Weekly partitions written by scripts/partition_alerts.py; this path is their index, which
        # exists exactly when the client has telemetry partitions. The rows are read through
        # `alerts_detail_rows`, never as a file (see src/data/telemetry_partitions.py).
        "alerts/golden/{client}/" + telemetry_store.INDEX_FILE,
        "Detalle de senales por alerta",
        (("AlertID",), ("Unit", "UnitId", "unit_id"), ("Trigger",)),
    ),
    DatasetSpec(
        "predictive_motor",
        "predictive/golden/{client}/motor.csv",
        "Modelo predictivo de motor",
        (("Unit", "unitId", "unit_id"), ("ranking",)),
    ),
    DatasetSpec(
        "predictive_transmission",
        "predictive/golden/{client}/transmision.csv",
        "Modelo predictivo de transmision",
        (("Unit", "unitId", "unit_id"), ("ranking",)),
    ),
)

DATASET_MAP = {spec.key: spec for spec in DATASETS}

# Which agent tool reads each dataset; surfaced by `describe_catalog` so the analyst
# escalates to the right tool instead of assuming a source is unreachable.
DATASET_TOOLS: dict[str, str] = {
    "alerts": "query_alerts",
    "alerts_detail": "query_alert_detail",
    "oil_machine_status": "query_oil_status",
    "oil_classified": "query_oil_components",
    "oil_limits": "describe_oil_limits (formato legacy de tres umbrales)",
    "oil_limits_four": "describe_oil_limits",
    "telemetry_machine_status": "query_telemetry_health",
    "telemetry_classified": "query_telemetry_components",
    "maintenance_actions": "query_maintenance",
    "maintenance_summary": "query_maintenance_summary",
    "maintenance_hours_monthly": "query_maintenance_kpis",
    "maintenance_reliability": "query_maintenance_kpis",
    "maintenance_fleet_daily": "query_maintenance_kpis",
    "predictive_motor": "query_predictive_risk(domain='motor')",
    "predictive_transmission": "query_predictive_risk(domain='transmision')",
}

@dataclass(frozen=True)
class FilterSpec:
    """A tool parameter that filters a dataset, and the columns it resolves against."""

    parameter: str
    columns: tuple[str, ...]
    # "category" filters expose their vocabulary so a failed guess can be corrected.
    kind: str = "category"


# Declared once so the schema tool and the error hints cannot drift from the
# filters the query methods actually apply.
DATASET_FILTERS: dict[str, tuple[FilterSpec, ...]] = {
    "alerts": (
        FilterSpec("unit_id", ("UnitId", "Unit", "unit_id"), "unit"),
        FilterSpec("system", ("sistema", "System", "system")),
        FilterSpec("subsystem", ("subsistema", "SubSystem", "Subsystem")),
        FilterSpec("component", ("componente", "Component", "component")),
        FilterSpec("trigger_type", ("Trigger_type", "Trigger", "trigger_type")),
        FilterSpec("trigger_var", ("Trigger_Var", "trigger_var")),
    ),
    "alerts_detail": (
        FilterSpec("unit_id", ("Unit", "UnitId", "unit_id"), "unit"),
        FilterSpec("trigger", ("Trigger", "trigger")),
        FilterSpec("alert_id", ("AlertID", "alert_id"), "identifier"),
    ),
    "maintenance_actions": (
        FilterSpec("unit_id", ("machine_code", "machine_id", "UnitId"), "unit"),
        FilterSpec("system", ("action_system_name", "job_system_name")),
        FilterSpec("component", ("component_names", "componentName")),
        FilterSpec("action_type", ("action_type_name", "action_type")),
    ),
    "maintenance_summary": (
        FilterSpec("unit_id", ("UnitId", "machine_code", "machine_id"), "unit"),
    ),
    "maintenance_hours_monthly": (
        FilterSpec("unit_id", ("machine_code",), "unit"),
    ),
    "maintenance_reliability": (
        FilterSpec("unit_id", ("machine_code",), "unit"),
    ),
    "oil_machine_status": (
        FilterSpec("unit_id", ("unit_id", "unitId", "UnitId"), "unit"),
    ),
    "oil_classified": (
        FilterSpec("unit_id", ("unitId", "unit_id", "UnitId"), "unit"),
        FilterSpec("component", ("componentNameNormalized", "componentName")),
        FilterSpec("status", ("report_status", "overall_status")),
    ),
    "oil_limits_four": (
        FilterSpec("component", ("component",)),
        FilterSpec("essay", ("essay",)),
        FilterSpec("machine", ("machine",)),
        FilterSpec("oil_hour_range", ("oilHourRange",)),
    ),
    "telemetry_machine_status": (
        FilterSpec("unit_id", ("unit_id", "unitId", "UnitId"), "unit"),
    ),
    "telemetry_classified": (
        FilterSpec("unit_id", ("unit_id", "unitId", "UnitId"), "unit"),
        FilterSpec("component", ("component", "componentName")),
        FilterSpec("status", ("component_status", "overall_status")),
    ),
    "predictive_motor": (
        FilterSpec("unit_id", ("Unit", "unitId", "unit_id"), "unit"),
    ),
    "predictive_transmission": (
        FilterSpec("unit_id", ("Unit", "unitId", "unit_id"), "unit"),
    ),
}

def unit_columns(key: str) -> tuple[str, ...]:
    """The columns a dataset spells its unit in (the ones its ``unit_id`` filter resolves against), or ``()``
    when the dataset has no unit (oil limits). The unit filter (`src/data/unit_filter.py`) narrows by them."""
    for spec in DATASET_FILTERS.get(key, ()):
        if spec.parameter == "unit_id":
            return spec.columns
    return ()


# Which dataset each tool reads, so an error can name the source to inspect.
TOOL_DATASETS: dict[str, str] = {
    "query_alerts": "alerts",
    "query_alert_detail": "alerts_detail",
    "query_alert_signals": "alerts_detail",
    "query_maintenance": "maintenance_actions",
    "query_maintenance_summary": "maintenance_summary",
    "query_maintenance_kpis": "maintenance_hours_monthly",
    "query_oil_status": "oil_machine_status",
    "query_oil_components": "oil_classified",
    "query_lab_kpis": "oil_classified",
    "describe_oil_limits": "oil_classified",
    "query_telemetry_health": "telemetry_machine_status",
    "query_telemetry_components": "telemetry_classified",
    "query_predictive_risk": "predictive_motor",
}

@dataclass(frozen=True)
class AnalysisCapability:
    """One kind of analysis, and the datasets it cannot work without."""

    key: str
    label: str
    tools: tuple[str, ...]
    requires: tuple[str, ...]
    requires_predictive_module: bool = False
    # Dashboard service this analysis belongs to. Data being present is not permission: a
    # company that has turned off Monitoreo > Aceite must not be offered oil analyses just
    # because the parquet is on disk. Empty means the analysis is not gated by a service.
    requires_services: tuple[str, ...] = ()
    # Columns one analysis needs from a dataset that other analyses can use without them.
    # `DatasetSpec.required_column_groups` cannot express this: it gates the whole source, so
    # demanding `labDate` there would make the oil file invalid for every client whose lab
    # does not record reception, and take component condition down with it. Each entry is
    # (dataset key, alternative column names).
    requires_columns: tuple[tuple[str, tuple[str, ...]], ...] = ()


# Clients do not all carry the same techniques: EMIN has no telemetry, ENEX only
# oil, capstone no maintenance. Declaring what each analysis needs lets the agent
# learn its limits up front instead of discovering them through failures.
ANALYSIS_CAPABILITIES: tuple[AnalysisCapability, ...] = (
    AnalysisCapability(
        "alerts", "Alertas consolidadas", ("query_alerts",), ("alerts",),
        requires_services=("monitoring-alerts",),
    ),
    AnalysisCapability(
        "alert_detail",
        "Valor medido y umbral de la señal que disparó una alerta",
        ("query_alert_detail", "query_alert_signals"),
        ("alerts_detail",),
        requires_services=("monitoring-alerts",),
    ),
    AnalysisCapability(
        "alert_sensor_trend",
        "Series de las senales de una alerta contra sus limites",
        ("render_dashboard_chart(alert_sensor_trend)",),
        ("alerts_detail",),
        requires_services=("monitoring-alerts",),
    ),
    AnalysisCapability(
        "maintenance",
        "Acciones de mantenimiento",
        ("query_maintenance",),
        ("maintenance_actions",),
        requires_services=("monitoring-mantenciones",),
    ),
    AnalysisCapability(
        "maintenance_summary",
        "Resumen semanal de mantenimiento",
        ("query_maintenance_summary",),
        ("maintenance_summary",),
        requires_services=("monitoring-mantenciones",),
    ),
    AnalysisCapability(
        "maintenance_kpis",
        "KPIs de mantenimiento: disponibilidad, horas detenidas, MTBF, MTTR y equipos más detenidos",
        (
            "query_maintenance_kpis",
            "render_dashboard_chart(maintenance_kpi_summary)",
            "render_dashboard_chart(maintenance_downtime_ranking)",
        ),
        # Only the hours are indispensable: without query 5 the answer still carries
        # availability and downtime, and reports MTBF/MTTR as unavailable.
        ("maintenance_hours_monthly",),
        requires_services=("monitoring-mantenciones",),
    ),
    AnalysisCapability(
        "oil_fleet",
        "Condición de la flota por análisis de aceite",
        ("query_oil_status",),
        ("oil_machine_status",),
        requires_services=("monitoring-oil",),
    ),
    AnalysisCapability(
        "oil_components",
        "Condición por componente y ensayos fuera de límite",
        ("query_oil_components",),
        ("oil_classified",),
        requires_services=("monitoring-oil",),
    ),
    AnalysisCapability(
        "oil_limits",
        "Comparación de ensayos contra sus límites de referencia vigentes",
        ("describe_oil_limits", "render_dashboard_chart(oil_essay_group_radar)"),
        # The four-limit file is the one every consumer actually reads; requiring only the
        # legacy three-threshold file advertised this analysis for a client that could not
        # run it and hid it for one that could.
        ("oil_classified", "oil_limits_four"),
        requires_services=("monitoring-oil",),
    ),
    AnalysisCapability(
        "oil_lab_kpis",
        "Tiempos de laboratorio: tránsito, laboratorio y diagnóstico",
        ("query_lab_kpis",),
        ("oil_classified",),
        # Announced only where the two dates the KPI needs exist. `labDate` is deliberately
        # not required: without it transit and lab time are unavailable and the diagnostic
        # time still answers the question.
        requires_columns=(
            ("oil_classified", ("sampleDate",)),
            ("oil_classified", ("reportDate",)),
        ),
        requires_services=("monitoring-oil",),
    ),
    AnalysisCapability(
        "telemetry_fleet",
        "Condición de la flota por telemetría",
        ("query_telemetry_health",),
        ("telemetry_machine_status",),
        requires_services=("monitoring-telemetry",),
    ),
    AnalysisCapability(
        "telemetry_components",
        "Componentes y señales disparadoras por telemetría",
        ("query_telemetry_components",),
        ("telemetry_classified",),
        requires_services=("monitoring-telemetry",),
    ),
    AnalysisCapability(
        "predictive_motor",
        "Modelo predictivo de motor",
        ("query_predictive_risk(domain='motor')",),
        ("predictive_motor",),
        requires_predictive_module=True,
        requires_services=("predictive-motor",),
    ),
    AnalysisCapability(
        "predictive_transmission",
        "Modelo predictivo de transmisión",
        ("query_predictive_risk(domain='transmision')",),
        ("predictive_transmission",),
        requires_predictive_module=True,
        requires_services=("predictive-transmision",),
    ),
)


# Shared bands so predictive ranking is read identically by every consumer.
PREDICTIVE_BANDS: tuple[tuple[float, str], ...] = (
    (35.0, "Saludable"),
    (55.0, "Monitoreo"),
    (75.0, "Prioridad alta"),
    (float("inf"), "Critico"),
)


def predictive_band(value: float) -> str:
    """Map a predictive ranking score to its health band."""
    for threshold, label in PREDICTIVE_BANDS:
        if value < threshold:
            return label
    return "Critico"


def client_service_enabled(client: str, service_id: str) -> bool:
    """Is this dashboard service displayed for the client?

    Delegates to `config.client_services`, the single authorization check the dashboard uses
    for navigation and routes, so the assistant offers exactly what the company can open.

    A configuration that cannot be read denies rather than allows: advertising an analysis the
    company has switched off is the failure being prevented, while the opposite mistake only
    costs a suggestion.
    """
    try:
        from config.client_services import is_service_enabled

        return bool(is_service_enabled(normalize_client_id(client), service_id))
    except Exception:
        logger.warning(
            "Campbell AI no pudo leer los servicios habilitados de %s", client, exc_info=True
        )
        return False


def enabled_services(client: str) -> Optional[frozenset[str]]:
    """Every service this client has switched on, in one lookup. ``None`` if unreadable.

    `client_service_enabled` answers the same question for one service, but each call
    re-checks the configuration file's mtime to pick up edits - so asking it once per
    capability cost thirteen `stat` calls on every session opening, against a file that is the
    same for all thirteen. Fetching the set once and testing membership in memory is the same
    authorization with one filesystem touch.

    ``None`` rather than an empty set when the configuration cannot be read, because the two
    mean opposite things: "nothing is enabled" is an answer, "we do not know" must deny
    without being mistaken for one.
    """
    try:
        from config.client_services import get_enabled_services

        return frozenset(get_enabled_services(normalize_client_id(client)))
    except Exception:
        logger.warning(
            "Campbell AI no pudo leer los servicios habilitados de %s", client, exc_info=True
        )
        return None


def predictive_module_allows(client: str) -> bool:
    """Honour the dashboard's Predictive module allowlist for the requested client.

    Predictive access is granted per component (service ids
    'predictive-<component>'), so this returns True if the client has at
    least one predictive component enabled - callers here care about the
    module as a whole, not which specific component.
    """
    normalized = normalize_client_id(client)
    try:
        from config.client_services import get_enabled_services

        return any(
            service_id.startswith("predictive-")
            for service_id in get_enabled_services(normalized)
        )
    except Exception:
        # Older deployments carried this as a Settings field. Keep the fallback
        # tolerant so Campbell AI initialization does not fail if either config shape
        # is absent or temporarily unreadable.
        from config.settings import get_settings

        allowed = {
            str(value).strip().lower()
            for value in getattr(get_settings(), "predictive_allowed_clients", [])
        }
        return normalized in allowed


# Default budget for the frame cache, chosen against measured working sets rather than
# picked round: loading all 11 datasets holds 112 MB for CDA, 25 MB for ENEX, 12 MB for
# CAPSTONE and 6 MB for EMIN - 155 MB for all four, which is what the previous unbounded
# dict retained once a day's traffic had touched every client.
#
# 192 MB therefore holds the largest single client's entire working set with headroom,
# which is the property that matters: a budget below it would evict CDA's own frames
# while answering CDA's questions, trading memory for the repeated cold reads this is
# meant to prevent.
#
# Retune with CAMPBELL_AI_FRAME_CACHE_MB as the data grows. The diagnostics endpoint
# reports `fill_pct`, `evictions` and `hits` for exactly this: many evictions with few
# hits means the working set no longer fits and the budget should go up.
DEFAULT_FRAME_CACHE_MB = 192

# Whether a declared dataset is actually *usable* right now.
#
# `validate_client` trusts the declaration for *columns*, which is what made opening a chat
# cheap. It also trusted it for existence, and that went too far: a client whose files had not
# synced - or a deployment pointed at the wrong data root - still advertised every analysis,
# and the suggestion buttons offered questions that could not run.
#
# Checking existence alone was not enough either. A zero-byte or truncated parquet exists, so
# the capability was still announced and the tool then failed with
def _iso_now() -> str:
    from datetime import datetime, timezone as _timezone

    return datetime.now(_timezone.utc).isoformat(timespec="seconds")




# Probes are two small lists; the cap only exists so a long-lived process cannot
# accumulate them without limit if the dataset registry ever grows or files are
# re-synced under new mtimes all day.
_MAX_PROBE_ENTRIES = 256

_SHARED_FRAME_CACHE: FrameCache | None = None
_SHARED_PROBE_CACHE: dict[tuple[str, int], dict[str, Any]] | None = None
_SHARED_CACHE_LOCK = threading.Lock()

# Guards every mutation of the probe cache. Module-level, not per-repository, because the
# cache it protects is process-wide: a lock held on the instance would let two repositories
# interleave their read-modify-write, and - the real exposure - the janitor's `clear()`
# runs on its own thread and would race the trim loop below while a request is probing.
_PROBE_LOCK = threading.RLock()


def shared_frame_cache() -> FrameCache:
    """The process-wide frame cache, created and registered once.

    Shared rather than per-instance on purpose. Every repository instance holding its
    own cache is how a bounded cache stops being bounded: the registry would only be
    able to clear the most recently registered one, and any earlier instance's frames
    would be unreclaimable for the life of the process. Cache keys carry the absolute
    path, so sharing across repositories with different roots is safe.
    """
    global _SHARED_FRAME_CACHE
    with _SHARED_CACHE_LOCK:
        if _SHARED_FRAME_CACHE is None:
            _SHARED_FRAME_CACHE = CACHES.register_cache(
                FrameCache(
                    budget_from_env(
                        "CAMPBELL_AI_FRAME_CACHE_MB", DEFAULT_FRAME_CACHE_MB
                    ),
                    name="campbell_ai.frames",
                )
            )
        return _SHARED_FRAME_CACHE


def shared_probe_cache() -> dict[tuple[str, int], dict[str, Any]]:
    """The process-wide probe cache, created and registered once.

    Shared for the same reason as the frame cache: registering a per-instance clear
    callback under a fixed name means every new repository silently makes the previous
    one's cache unreclaimable. These entries are two small lists each, so the stake is
    lower - but a leak that only leaks a little is still the pattern this fix exists to
    remove, and having one of each is simpler than reasoning about which is which.
    """
    global _SHARED_PROBE_CACHE
    with _SHARED_CACHE_LOCK:
        if _SHARED_PROBE_CACHE is None:
            cache: dict[tuple[str, int], dict[str, Any]] = {}

            def clear() -> int:
                # Called by the janitor from its own thread, so it takes the same lock
                # the probe path takes.
                with _PROBE_LOCK:
                    count = len(cache)
                    cache.clear()
                    return count

            CACHES.register(
                "campbell_ai.probes", clear, lambda: {"entries": len(cache)}
            )
            _SHARED_PROBE_CACHE = cache
        return _SHARED_PROBE_CACHE


# Four-limit thresholds, cached by file and mtime.
#
# `load_stewart_limits_four` reads the whole parquet and walks it with `iterrows()` to build a
# nested dict of every client, machine, component, essay and hour range - and the caller then
# keeps one component out of it. Uncached, every oil radar and every oil history grid paid that
# again: disk read plus thousands of small dict allocations, which is the allocation pattern
# that fragments a heap most and returns least to the kernel.
#
# Keyed on mtime so replacing the file is picked up without a restart, exactly like the frame
# cache. Two entries is enough for any real deployment - one file per client - and the ceiling
# only exists so a mistake here cannot become the memory problem this package was hardened
# against.
_FOUR_LIMIT_CACHE: dict[tuple[str, int], dict[str, Any]] = {}
_FOUR_LIMIT_LOCK = threading.Lock()
_FOUR_LIMIT_MAX_ENTRIES = 4


def clear_four_limit_cache() -> int:
    """Forget the parsed thresholds. Returns how many files were dropped."""
    with _FOUR_LIMIT_LOCK:
        dropped = len(_FOUR_LIMIT_CACHE)
        _FOUR_LIMIT_CACHE.clear()
    return dropped


def four_limit_cache_stats() -> dict[str, Any]:
    with _FOUR_LIMIT_LOCK:
        return {"files": len(_FOUR_LIMIT_CACHE), "max_files": _FOUR_LIMIT_MAX_ENTRIES}


def _load_four_limits(path: Path) -> dict[str, Any]:
    """Parsed four-limit thresholds for one file, read at most once per version."""
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return {}
    with _FOUR_LIMIT_LOCK:
        cached = _FOUR_LIMIT_CACHE.get(key)
    if cached is not None:
        return cached

    from src.data.loaders import load_stewart_limits_four

    limits = load_stewart_limits_four(path)
    if not limits:
        # Not cached: an empty result is usually a file that is not there yet, and memoizing it
        # would keep answering "no limits" after it arrives.
        return {}
    with _FOUR_LIMIT_LOCK:
        if len(_FOUR_LIMIT_CACHE) >= _FOUR_LIMIT_MAX_ENTRIES:
            _FOUR_LIMIT_CACHE.pop(next(iter(_FOUR_LIMIT_CACHE)), None)
        _FOUR_LIMIT_CACHE[key] = limits
    return limits


CACHES.register("oil_four_limits", clear_four_limit_cache, four_limit_cache_stats)


# Thresholds derived from the alert evidence for the continuous telemetry source. Built once
# per client because building it walks the whole evidence table, and read on every continuous
# series chart.
_TELEMETRY_LIMIT_CACHE: dict[str, dict[str, Any]] = {}
_TELEMETRY_LIMIT_LOCK = threading.Lock()
_TELEMETRY_LIMIT_MAX_CLIENTS = 4


def clear_telemetry_limit_cache() -> int:
    """Forget the derived thresholds. Returns how many clients were dropped."""
    with _TELEMETRY_LIMIT_LOCK:
        dropped = len(_TELEMETRY_LIMIT_CACHE)
        _TELEMETRY_LIMIT_CACHE.clear()
    return dropped


CACHES.register(
    "telemetry_signal_limits",
    clear_telemetry_limit_cache,
    lambda: {"clients": len(_TELEMETRY_LIMIT_CACHE)},
)


class DashboardDataRepository:
    """Access dashboard datasets in place; files are never copied or rewritten."""

    def __init__(
        self,
        data_root: Path | str,
        timezone: str = DEFAULT_TIMEZONE,
        frame_cache: FrameCache | None = None,
        probe_cache: dict[tuple[str, int], dict[str, Any]] | None = None,
    ):
        self.data_root = Path(data_root).expanduser().resolve()
        # Resolved dataset paths, per (dataset, client). Bounded by the catalogue: eleven
        # datasets times the clients this process serves.
        self._path_cache: dict[tuple[str, str], Path] = {}
        # Alerts V2 (config/alerts_v2.yaml): the folder of a client's V2 alert set -> the client. The
        # alerts dataset of such a client is that folder, read through the V2 loaders, not the weekly partitions.
        self._v2_alert_clients: dict[Path, str] = {}
        # Parsed manifest status, against the generation of the file it came from.
        self._manifest_cache: Optional[tuple[tuple, dict[str, Any]]] = None
        self.timezone = timezone or DEFAULT_TIMEZONE
        # Both caches are injection points for tests that need isolation (or a tiny
        # budget to exercise eviction) without touching the process-wide ones.
        self._frames = frame_cache if frame_cache is not None else shared_frame_cache()
        self._probe_cache = (
            probe_cache if probe_cache is not None else shared_probe_cache()
        )

    def temporal_context(self) -> dict[str, str]:
        return current_temporal_context(self.timezone)

    def _today_timestamp(self) -> pd.Timestamp:
        return pd.Timestamp(self.temporal_context()["today"])

    def dataset_path(self, key: str, client: str) -> Path:
        """Absolute, authorized path of one dataset for one client.

        Memoized per (dataset, client), and that is not a micro-optimization: `.resolve()`
        touches the filesystem on Linux - it walks the path resolving symlinks - so this was
        eleven real round trips per validation pass, on top of the eleven the probe already
        did. Measured inside the container, `validate_client` spent 22 of its 24 filesystem
        operations here, producing a path that cannot change: the template is a constant and
        `data_root` is resolved once in the constructor.

        Discovered by running in Docker. On Windows `Path.resolve()` did not show up as a
        filesystem call at all, so the local measurement said this was free. It is not, on the
        platform that matters.

        The traversal guard still runs on every distinct pair, before anything is cached.
        """
        try:
            spec = DATASET_MAP[key]
        except KeyError as exc:
            raise CampbellDataError(f"Dataset no registrado: {key}") from exc

        normalized_client = normalize_client_id(client)
        cached = self._path_cache.get((key, normalized_client))
        if cached is not None:
            return cached

        path = (self.data_root / spec.path_template.format(client=normalized_client)).resolve()
        if key == "alerts":
            path = self._alerts_v2_path(normalized_client) or path
        try:
            path.relative_to(self.data_root)
        except ValueError as exc:
            raise CampbellDataError("Ruta de datos fuera del directorio autorizado") from exc
        self._path_cache[(key, normalized_client)] = path
        return path

    def _alerts_v2_path(self, client: str) -> Path | None:
        """The folder of ``client``'s V2 alert set when the V2 page is released for it, else None.

        The alerts dataset of a V2 client has no weekly partitions: it is the V2 alert frame, the one the
        dashboard shows (``src/data/alerts_v2``), so the assistant and the page always count the same alerts."""
        from src.data.alerts_v2 import config as alerts_v2_config

        if not alerts_v2_config.active(client):
            return None
        directory = alerts_v2_config.alerts_dir(client).resolve()
        try:
            directory.relative_to(self.data_root)
        except ValueError:
            return None
        self._v2_alert_clients[directory] = client
        return directory

    def _read_alerts_v2(self, path: Path, client: str) -> pd.DataFrame:
        from src.data.alerts_v2 import frame as alerts_v2_frame, store as alerts_v2_store

        cache_key = (str(path), hash(alerts_v2_store.alerts_signature(client)))
        cached = self._frames.get(cache_key)
        if cached is not None:
            return cached.copy(deep=False)
        try:
            frame = alerts_v2_frame.alert_frame(client)
        except Exception as exc:  # noqa: BLE001 - same translation as the other readers
            logger.warning("Campbell AI no pudo leer las alertas V2 de %s", client, exc_info=True)
            raise CampbellDataError(
                f"Las alertas de {client} existen pero no se pudieron leer ({type(exc).__name__})."
            ) from exc
        self._frames.invalidate_where(lambda key: key[0] == str(path) and key != cache_key)
        self._frames.put(cache_key, frame)
        return frame.copy(deep=False)

    def _read_frame(self, path: Path) -> pd.DataFrame:
        v2_client = self._v2_alert_clients.get(path)
        if v2_client is not None:
            return self._read_alerts_v2(path, v2_client)
        if path.name == telemetry_store.INDEX_FILE:
            raise CampbellDataError(
                "alerts_detail se lee por particiones semanales (alerts_detail_rows), no como un archivo"
            )
        if not path.exists():
            # The primary signal that a declared dataset did not arrive, now that validation
            # assumes presence. Worth being specific: this message is what an operator reads
            # instead of "la sesion no abre".
            raise CampbellDataError(
                f"Fuente de datos no disponible: {path.name}. Se esperaba en {path.parent}; "
                "si el dataset deberia existir, la sincronizacion de datos no lo trajo."
            )
        is_alerts = path.name == alert_store.INDEX_FILE
        # The alerts frame is made of every weekly partition, so its generation is the newest
        # mtime among them and the index, not the index's alone.
        mtime_ns = alert_store.generation_ns(path.parent) if is_alerts else path.stat().st_mtime_ns
        cache_key = (str(path), mtime_ns)
        cached = self._frames.get(cache_key)
        if cached is not None:
            return cached.copy(deep=False)

        # Un fallo de lectura se traduce, no se deja escapar. Ahora que la validacion confia
        # en la declaracion y no comprueba los archivos, esta es la unica vez que alguien mira
        # de verdad - y un archivo truncado, vacio o corrupto lanza el error de la libreria
        # (`ArrowInvalid: Parquet file size is 0 bytes`), que la API convierte en un 500 sin
        # explicacion. Traducido, es un 503 que nombra el archivo y dice que revisar.
        try:
            if is_alerts:
                directory = path.parent
                frame = alert_store.read_scope(directory, alert_store.list_weeks(directory))
            elif path.suffix.lower() == ".csv":
                frame = pd.read_csv(path, low_memory=False)
            elif path.suffix.lower() == ".parquet":
                frame = pd.read_parquet(path)
            else:
                raise CampbellDataError(f"Formato no soportado: {path.suffix}")
        except CampbellDataError:
            raise
        except Exception as exc:  # noqa: BLE001 - cualquier fallo del lector es el mismo hecho
            logger.warning("Campbell AI no pudo leer %s", path, exc_info=True)
            raise CampbellDataError(
                f"La fuente {path.name} existe pero no se pudo leer "
                f"({type(exc).__name__}). Puede estar vacia, truncada o a medio sincronizar."
            ) from exc

        # Retire the previous generation of this file before inserting the new one, so a
        # re-synced dataset does not keep its stale copy resident until LRU pressure
        # happens to reach it.
        path_prefix = str(path)
        self._frames.invalidate_where(
            lambda key: key[0] == path_prefix and key != cache_key
        )
        self._frames.put(cache_key, frame)
        return frame.copy(deep=False)

    def load(self, key: str, client: str) -> pd.DataFrame:
        """Return a dataset the caller may filter and modify freely.

        **Do not add a defensive `.copy()` on the result.** Every query method used to open
        with `self.load(...).copy()`, and `.copy()` with no argument means `deep=True`: that
        duplicated the entire dataset before any filter narrowed it, to return twenty rows.
        Measured on this data, three concurrent queries over `alerts_detail` held an extra
        59.8 MB for nothing - which was the whole per-user cost of concurrency.

        It protected nothing. What comes back here is already a distinct object (a shallow
        copy, so it owns its own column index), and pandas 3 enforces Copy-on-Write
        unconditionally, so writing to it copies the affected column lazily and leaves the
        cached frame untouched. Verified against the cache for column replacement, new
        columns and positional `.iloc` writes.

        The one thing CoW cannot protect is mutation through the underlying numpy buffer
        (`frame.values[0, 0] = x` and friends). Nothing here does that, and nothing should.
        """
        frame = self._read_frame(self.dataset_path(key, client))
        if key == 'alerts':
            frame = scope_alerts(frame, client)
        # Whoever is asking (`unit_filter.viewing_as`, set around every tool call) sees only the units
        # their client's temporary filter allows. The cache above holds the whole file; the narrowing is
        # applied to what is handed out, so one user's view never becomes another's.
        if key == "maintenance_fleet_daily" and unit_filter.is_restricted(client):
            return self._fleet_daily_for_visible_units(client, frame)
        columns = unit_columns(key)
        return unit_filter.restrict_frame(frame, client, columns) if columns else frame

    def _fleet_daily_for_visible_units(self, client: str, observed: pd.DataFrame) -> pd.DataFrame:
        """Query 9 (a fleet-wide aggregate with no unit column) rebuilt from the equipment-day rows of the
        units the asker may see, so no hidden unit adds to a total, a count or a percentage."""
        directory = self.dataset_path("maintenance_fleet_daily", client).parent

        def visible(filename: str) -> pd.DataFrame:
            path = directory / filename
            if not path.exists():
                return pd.DataFrame()
            return unit_filter.restrict_frame(self._read_frame(path), client, ("machine_code",))

        hours = visible("query_7_intervention_hours_daily.parquet")
        roster = visible("query_10_equipment_status.parquet")
        if roster.empty and not hours.empty:
            roster = hours
        count = int(roster["machine_code"].dropna().nunique()) if "machine_code" in roster.columns else 0
        return rebuild_fleet_daily(observed, hours, count)

    @staticmethod
    def read_columns(path: Path) -> list[str]:
        """Column names of a dataset file, read from its header or footer.

        The one place that knows how to get columns off disk. `_probe_frame` uses it when the
        schema is not declared, and `schema.build` / `schema.verify_against_disk` use it to
        generate and to check that declaration - so what is declared and what is verified can
        never be produced by two different readers that disagree.
        """
        if path.name == telemetry_store.INDEX_FILE:
            # The telemetry columns, from one partition's footer: the index only locates rows.
            return telemetry_store.schema_columns(path.parent)
        if path.name == alert_store.INDEX_FILE:
            # Same for the alerts: the index has six light columns, the partitions the CSV's.
            return alert_store.schema_columns(path.parent)
        if path.is_dir():
            # The folder of a V2 alert set (see `_alerts_v2_path`): the columns of the V2 alert frame.
            from src.data.alerts_v2 import frame as alerts_v2_frame

            return list(alerts_v2_frame.FRAME_COLUMNS)
        suffix = path.suffix.lower()
        if suffix == ".parquet":
            import pyarrow.parquet as pq

            return [str(name) for name in pq.ParquetFile(path).schema_arrow.names]
        if suffix == ".csv":
            header = pd.read_csv(path, nrows=0, low_memory=False)
            return [str(column) for column in header.columns]
        raise CampbellDataError(f"Formato no soportado: {path.suffix}")

    def _probe_frame(
        self,
        path: Path,
        *,
        count_rows: bool = False,
        dataset_key: str = "",
        client: str = "",
    ) -> dict[str, Any]:
        """Shape of a dataset without materializing it: columns, size, optionally row count.

        ``count_rows`` is off by default, and that default is the fix for a real production
        symptom. Counting rows in a CSV means reading every byte of it, and validation walks
        the whole catalogue on every initialization: for CDA that is 11 files and 71 MB, of
        which 67 MB are read *only* to fill a row count - three large CSVs whose totals nobody
        needs at that moment. On local disk the walk costs ~1.7 s; on network storage whose
        throughput has collapsed to its baseline it is the difference between a session that
        opens at once and one that sits on "Leyendo datos" for over a minute.

        Parquet keeps its count regardless: it comes from the file footer, so it is free.

        The count is not lost, only deferred. `describe_datasets` still asks for it, and a
        cached entry probed without rows is upgraded in place the first time somebody does -
        so the expensive read happens when a caller actually wants the number, once per file
        version, instead of on every session opening.
        """
        v2_client = self._v2_alert_clients.get(path)
        if v2_client is not None:
            from src.data.alerts_v2 import frame as alerts_v2_frame, store as alerts_v2_store

            rows = int(len(alerts_v2_frame.alert_frame(v2_client))) if count_rows else None
            return {
                "columns": list(alerts_v2_frame.FRAME_COLUMNS), "rows": rows,
                "size_bytes": sum(file.stat().st_size for file in alerts_v2_store.alert_files(v2_client, alerts_v2_store.ALERTS)),
                "columns_from": "alerts_v2",
            }
        if path.name == telemetry_store.INDEX_FILE:
            return self._probe_telemetry(path)
        if path.name == alert_store.INDEX_FILE:
            return self._probe_alerts(path, count_rows=count_rows, dataset_key=dataset_key, client=client)
        stat = path.stat()
        mtime_ns = stat.st_mtime_ns
        cache_key = (str(path), mtime_ns)
        with _PROBE_LOCK:
            cached = self._probe_cache.get(cache_key)
            if cached is not None and not (count_rows and cached.get("rows") is None):
                return cached
        frame = self._frames.get(cache_key)
        if frame is not None:
            # The whole frame is already resident, so the count costs nothing.
            probe = {
                "columns": [str(column) for column in frame.columns],
                "rows": int(len(frame)),
                "size_bytes": stat.st_size,
                "columns_from": "frame",
            }
        elif (
            not count_rows
            and dataset_key
            and client
            and (
                declared := declared_columns(client, dataset_key, path.suffix)
            )
            is not None
        ):
            # Declared columns: the file is never opened, only `stat`-ed. This is the whole
            # point of the frozen schema - on network storage an open is a round trip, and
            # validation used to pay eleven of them per session opening to rediscover columns
            # that do not change. See `src/campbell_ai/schema/__init__.py` for the two lines
            # of defence that make trusting the declaration safe.
            probe = {
                "columns": declared,
                "rows": None,
                "size_bytes": stat.st_size,
                "columns_from": "declared",
            }
        elif path.suffix.lower() == ".parquet":
            import pyarrow.parquet as pq

            metadata = pq.ParquetFile(path)
            # From the footer, not from the data: cheap enough to always include.
            probe = {
                "columns": [str(name) for name in metadata.schema_arrow.names],
                "rows": int(metadata.metadata.num_rows),
                "size_bytes": stat.st_size,
                "columns_from": "footer",
            }
        elif path.suffix.lower() == ".csv":
            columns = self.read_columns(path)
            # Count rows by scanning bytes rather than parsing a column. `read_csv`
            # with `usecols=[0]` still tokenizes every field of every row to find the
            # boundaries and allocates the whole file as one block under
            # `low_memory=False`; measured across these datasets that is ~9x slower and
            # holds the file in memory to answer a question about its shape. See
            # `count_csv_data_rows` for how quoted newlines stay correct.
            probe = {
                "columns": columns,
                "rows": (count_csv_data_rows(path) if columns else 0) if count_rows else None,
                "size_bytes": stat.st_size,
                "columns_from": "header",
            }
        else:
            raise CampbellDataError(f"Formato no soportado: {path.suffix}")

        with _PROBE_LOCK:
            stale = [key for key in self._probe_cache if key[0] == str(path) and key != cache_key]
            for key in stale:
                self._probe_cache.pop(key, None)
            # Oldest-first trim; insertion order is good enough for entries this small.
            while len(self._probe_cache) >= _MAX_PROBE_ENTRIES:
                self._probe_cache.pop(next(iter(self._probe_cache)))
            previous = self._probe_cache.get(cache_key)
            if previous is not None and probe.get("rows") is None:
                # A concurrent caller already paid for the count; keep it rather than
                # replacing it with a probe that skipped it.
                probe = {**probe, "rows": previous.get("rows")}
            self._probe_cache[cache_key] = probe
        return probe

    def _probe_alerts(
        self, path: Path, *, count_rows: bool = False, dataset_key: str = "", client: str = ""
    ) -> dict[str, Any]:
        """Shape of the partitioned alerts without reading any rows, with the same rules as any
        other dataset: declared columns are trusted without opening a file (the row count is then
        unknown), otherwise the columns come from one partition's footer and the row count from
        the index's. Cached per generation of the partitions."""
        directory = path.parent
        cache_key = (str(path), alert_store.generation_ns(directory))
        with _PROBE_LOCK:
            cached = self._probe_cache.get(cache_key)
            if cached is not None and not (count_rows and cached.get("rows") is None):
                return cached
        declared = (
            declared_columns(client, dataset_key, path.suffix)
            if not count_rows and dataset_key and client
            else None
        )
        if declared is not None:
            probe = {
                "columns": declared,
                "rows": None,
                "size_bytes": path.stat().st_size,
                "columns_from": "declared",
            }
        else:
            probe = {
                "columns": alert_store.schema_columns(directory),
                # Counted only on request (it opens the index): validation never asks.
                "rows": alert_store.total_rows(directory) if count_rows else None,
                "size_bytes": alert_store.partitions_size(directory),
                "columns_from": "partitions",
            }
        with _PROBE_LOCK:
            for key in [key for key in self._probe_cache if key[0] == str(path) and key != cache_key]:
                self._probe_cache.pop(key, None)
            self._probe_cache[cache_key] = probe
        return probe

    def _probe_telemetry(self, path: Path) -> dict[str, Any]:
        """Shape of the partitioned telemetry without reading any rows: the columns come from one
        partition's footer, the row count from the index. Cached per index generation, which
        changes whenever any partition does."""
        directory = path.parent
        cache_key = (str(path), path.stat().st_mtime_ns)
        with _PROBE_LOCK:
            cached = self._probe_cache.get(cache_key)
        if cached is not None:
            return cached
        size = 0
        for week in telemetry_store.list_weeks(directory):
            try:
                size += telemetry_store.partition_path(directory, week).stat().st_size
            except OSError:
                pass
        probe = {
            "columns": telemetry_store.schema_columns(directory),
            "rows": telemetry_store.total_rows(directory),
            "size_bytes": size,
            "columns_from": "partitions",
        }
        with _PROBE_LOCK:
            for key in [key for key in self._probe_cache if key[0] == str(path) and key != cache_key]:
                self._probe_cache.pop(key, None)
            self._probe_cache[cache_key] = probe
        return probe

    # -- alerts_detail: the weekly telemetry partitions ---------------------------------------
    #
    # The wide per-alert telemetry is partitioned by the week of its *alert* (see
    # src/data/telemetry_partitions.py). A reader never loads "the dataset": it asks the index
    # which weeks can hold its rows, reads only those, and then applies the very same row filters
    # it always applied. The index carries the source's own AlertID / Unit / Trigger values, so a
    # filter run on the index selects a superset of the rows the same filter selects in the data.

    def _telemetry_directory(self, client: str) -> Path:
        path = self.dataset_path("alerts_detail", client)
        if not path.exists():
            raise CampbellDataError(
                f"Fuente de datos no disponible: {path.name}. Se esperaba en {path.parent}; "
                "si el dataset deberia existir, la sincronizacion de datos no lo trajo."
            )
        return path.parent

    def alerts_detail_index(self, client: str) -> pd.DataFrame:
        """One row per (AlertID, Unit, Trigger, Alert_TimeStart) of the telemetry, with its
        ``rows`` count and the ``week`` that holds it. Reads no partition."""
        return unit_filter.restrict_frame(
            telemetry_store.read_index(self._telemetry_directory(client)), client, unit_columns("alerts_detail"),
        )

    def alerts_detail_columns(self, client: str) -> list[str]:
        """Column names of the telemetry (from one partition's footer)."""
        names = telemetry_store.schema_columns(self._telemetry_directory(client))
        if not names:
            raise CampbellDataError(
                "La fuente alerts_detail existe pero no tiene particiones legibles. "
                "Puede estar vacia o a medio sincronizar."
            )
        return names

    def alerts_detail_rows(
        self,
        client: str,
        narrow: Any = None,
        columns: list[str] | None = None,
        *,
        cache: bool = True,
    ) -> pd.DataFrame:
        """`_alerts_detail_rows` narrowed to the units the asker may see (`unit_filter`): the weeks it reads
        hold every unit's rows, and so does the cache they are kept in."""
        if not unit_filter.is_restricted(client):
            return self._alerts_detail_rows(client, narrow, columns, cache=cache)
        unit_cols = unit_columns("alerts_detail")
        wanted = list(columns) if columns else None
        # A projection without the unit column cannot be narrowed row by row: read it too, drop it after.
        read = wanted if wanted is None or set(unit_cols) & set(wanted) else [*wanted, unit_cols[0]]
        frame = unit_filter.restrict_frame(
            self._alerts_detail_rows(client, narrow, read, cache=cache), client, unit_cols
        )
        return frame if wanted is None else frame[[c for c in wanted if c in frame.columns]]

    def _alerts_detail_rows(
        self,
        client: str,
        narrow: Any = None,
        columns: list[str] | None = None,
        *,
        cache: bool = True,
    ) -> pd.DataFrame:
        """Telemetry rows of the weeks that hold the index rows ``narrow(index)`` selects.

        ``narrow`` maps the index to the rows a caller can possibly need (``None``: all of them,
        for full-history readers). Whole weeks come back, in the source's row order; the caller
        applies its exact filters. With no selected week the result is an empty frame that still
        has the telemetry's columns, like a filtered CSV frame. ``columns`` projects the read.
        """
        directory = self._telemetry_directory(client)
        index = telemetry_store.read_index(directory)
        scoped = narrow(index) if narrow is not None else index
        weeks = tuple(telemetry_store.weeks_of(scoped))
        signature = telemetry_store.index_signature(directory)
        wanted = tuple(columns) if columns else None
        key = (("alerts_detail", str(directory), weeks, wanted), signature)
        if cache:
            cached = self._frames.get(key)
            if cached is not None:
                return cached.copy(deep=False)
        try:
            frame = telemetry_store.read_weeks(directory, weeks, wanted)
        except Exception as exc:  # noqa: BLE001 - same translation as `_read_frame`
            logger.warning("Campbell AI no pudo leer la telemetria en %s", directory, exc_info=True)
            raise CampbellDataError(
                "La telemetria de alertas existe pero no se pudo leer "
                f"({type(exc).__name__}). Puede estar a medio sincronizar."
            ) from exc
        if not len(frame.columns):
            frame = pd.DataFrame(
                {name: pd.Series(dtype=object) for name in (wanted or telemetry_store.schema_columns(directory))}
            )
        if cache:
            # Retire the previous generation of these partitions before keeping the new one.
            self._frames.invalidate_where(
                lambda other: isinstance(other[0], tuple)
                and other[0][:2] == ("alerts_detail", str(directory))
                and other[1] != signature
            )
            self._frames.put(key, frame)
            return frame.copy(deep=False)
        return frame

    def _telemetry_vocabulary_frame(self, client: str) -> pd.DataFrame:
        """The telemetry's AlertID / Unit / Trigger, one row per telemetry row, built from the
        index (each group repeated by its row count) so listing the values a filter admits reads
        no partition at all."""
        index = self.alerts_detail_index(client)
        keep = [name for name in ("AlertID", "Unit", "Trigger") if name in index.columns]
        counts = index["rows"].to_numpy() if "rows" in index.columns else None
        if counts is None:
            return index[keep]
        return index.loc[index.index.repeat(counts), keep].reset_index(drop=True)

    @staticmethod
    def _resolve_name(columns: list[str], candidates: tuple[str, ...]) -> str | None:
        exact = {str(column): str(column) for column in columns}
        lowered = {str(column).lower(): str(column) for column in columns}
        for candidate in candidates:
            if candidate in exact:
                return exact[candidate]
            if candidate.lower() in lowered:
                return lowered[candidate.lower()]
        return None

    @classmethod
    def _resolve_column(cls, frame: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
        return cls._resolve_name([str(column) for column in frame.columns], candidates)

    def _validate_columns(self, columns: list[str], spec: DatasetSpec) -> list[str]:
        missing = []
        for alternatives in spec.required_column_groups:
            if self._resolve_name(columns, alternatives) is None:
                missing.append(" | ".join(alternatives))
        return missing

    def _manifest_status(self) -> dict[str, Any]:
        """Whether the data manifest is present and parseable, cached per file generation.

        Read and parsed at most once per version of the file. It used to be read on every
        session opening - one `open` plus a JSON parse - which is the same class of work the
        declared schema removed for the datasets: the manifest changes when the data syncs,
        not when somebody opens a chat. A `stat` is enough to notice that it moved.
        """
        manifest_path = self.data_root / "auxiliar" / "manifest.json"
        try:
            stat = manifest_path.stat()
            generation: tuple = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            generation = ()

        cached = self._manifest_cache
        if cached is not None and cached[0] == generation:
            return dict(cached[1])

        status: dict[str, Any] = {
            "path": str(manifest_path),
            "exists": False,
            "valid": False,
        }
        if generation:
            status["exists"] = True
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                # Present but unreadable or malformed: a different fact from absent, and the
                # caller distinguishes them.
                payload = None
            status["valid"] = isinstance(payload, dict)
        self._manifest_cache = (generation, dict(status))
        return status

    def validate_client(self, client: str) -> dict[str, Any]:
        normalized_client = normalize_client_id(client)
        datasets: dict[str, Any] = {}
        available_count = 0
        for spec in DATASETS:
            path = self.dataset_path(spec.key, normalized_client)

            # La declaracion es la fuente de verdad: que datasets tiene este cliente y con
            # que columnas. Si el JSON lo declara, se asume presente y no se toca el disco.
            #
            # Esta linea se movio tres veces y la historia explica la eleccion. Primero la
            # validacion leia cada archivo, conteo de filas incluido: 93 operaciones de disco
            # y 67 MB de CSV para abrir un chat. Se reemplazo por confiar en la declaracion,
            # lo que arreglo la latencia. El intento siguiente comprobaba usabilidad archivo
            # por archivo para no anunciar analisis sobre data que no habia sincronizado, y
            # eso devolvio el costo al camino de la sesion - 28 operaciones por apertura.
            #
            # Queda lo primero, a sabiendas. Un archivo declarado que no llego no se detecta
            # aca: aparece al leerlo, con el error explicito de `_read_frame`, y la auditoria
            # de fondo lo reporta en `/diagnostics` sin bloquear a nadie.
            declared = declared_columns(normalized_client, spec.key, path.suffix)
            if declared is not None:
                # The declaration answers "which columns are expected", never "is this file
                # usable right now". Usability is judged against the file itself - present, not
                # empty, header readable - and the required columns are then checked against
                # that header, so a source whose schema changed under the declaration stops
                # being advertised instead of failing mid-answer.
                missing = self._validate_columns(declared, spec)
                if not missing:
                    available_count += 1
                datasets[spec.key] = {
                    "label": spec.label,
                    "path": str(path),
                    "exists": True,
                    "valid": not missing,
                    "missing_columns": missing,
                    # Unknown without touching the file, and deliberately not guessed. Both
                    # are informational; `describe_dataset` reads the real numbers on demand.
                    "rows": None,
                    "size_bytes": None,
                    "size_mb": None,
                    "columns": declared,
                    # Columns reported from the declaration; validity judged on the file.
                    "presence": "declared",
                }
                continue

            # No declarado para este cliente, asi que no hay nada en que confiar: se mira.
            # Es el unico caso que toca disco, y solo alcanza a clientes con declaracion
            # parcial. No se cachea el negativo: un dataset que empieza a llegar quedaria sin
            # descubrirse hasta regenerar el JSON.
            item: dict[str, Any] = {
                "label": spec.label,
                "path": str(path),
                "exists": path.exists(),
                "valid": False,
                "missing_columns": [],
                "presence": "checked",
            }
            if item["exists"]:
                try:
                    # No row count here: validation only has to answer "is this source
                    # present and does it carry the columns we need", and the count is what
                    # makes the walk expensive. `size_mb` gives the same sense of volume for
                    # free, from the same `stat` the probe already does.
                    probe = self._probe_frame(
                        path, dataset_key=spec.key, client=normalized_client
                    )
                    missing = self._validate_columns(probe["columns"], spec)
                    item.update(
                        {
                            "valid": not missing,
                            "missing_columns": missing,
                            "rows": probe.get("rows"),
                            "size_bytes": int(probe.get("size_bytes", 0)),
                            "size_mb": round(probe.get("size_bytes", 0) / MEGABYTE, 2),
                            "columns": probe["columns"],
                        }
                    )
                    if item["valid"]:
                        available_count += 1
                except Exception as exc:
                    item["error"] = type(exc).__name__
            datasets[spec.key] = item

        return {
            "company_id": normalized_client,
            "data_root": str(self.data_root),
            "data_ready": available_count > 0,
            "available_datasets": available_count,
            "manifest": self._manifest_status(),
            "datasets": datasets,
        }

    @staticmethod
    def _clamp(value: int, minimum: int, maximum: int) -> int:
        return max(minimum, min(int(value), maximum))

    _STRINGIFIED_LIST = re.compile(r"^\[\s*(.*?)\s*\]$", re.DOTALL)

    @classmethod
    def _flatten_cell(cls, value: Any) -> Any:
        """Render list-like cells (real or already stringified) as readable text."""
        if isinstance(value, (list, tuple, set, np.ndarray)):
            return ", ".join(str(item) for item in value)
        if isinstance(value, str):
            match = cls._STRINGIFIED_LIST.match(value.strip())
            if match:
                inner = match.group(1)
                if not inner:
                    return ""
                parts = [part.strip().strip("'\"") for part in inner.split(",")]
                return ", ".join(part for part in parts if part)
        return value

    @staticmethod
    def _is_textual(series: pd.Series) -> bool:
        """True for object/string columns under both pandas 2 (object) and 3 (str)."""
        dtype = series.dtype
        return not (
            pd.api.types.is_numeric_dtype(dtype)
            or pd.api.types.is_bool_dtype(dtype)
            or pd.api.types.is_datetime64_any_dtype(dtype)
        )

    @classmethod
    def _categorical(cls, series: pd.Series) -> pd.Series:
        """Make a column safe for value_counts even when cells hold lists or arrays."""
        if not cls._is_textual(series):
            return series
        return series.map(cls._flatten_cell)

    def _distribution(self, frame: pd.DataFrame, column: str | None, top: int = 10) -> dict:
        if not column or column not in frame.columns or frame.empty:
            return {}
        return {
            str(key): int(value)
            for key, value in self._categorical(frame[column])
            .value_counts()
            .head(top)
            .items()
        }

    @staticmethod
    def _normalize_unit(value: Any) -> str:
        """Normalize equipment identifiers so T_9, T_09, T-9 and T9 all compare equal."""
        text = str(value or "").strip().upper()
        if not text:
            return ""
        match = re.match(r"^([A-Z]*)[\s\-_]*0*(\d+)$", text)
        if match:
            return f"{match.group(1)}{int(match.group(2))}"
        return re.sub(r"[\s\-_]+", "", text)

    _FUSION_ID = re.compile(r"^F-(\d+)-\d+$", re.IGNORECASE)

    @classmethod
    def _normalize_alert_id(cls, alert_id: str) -> str:
        """Accept a FusionID and return the numeric id used by the detail table."""
        text = str(alert_id or "").strip()
        match = cls._FUSION_ID.match(text)
        return match.group(1) if match else text

    @staticmethod
    def _fold(value: Any) -> str:
        """Casefold and strip accents so 'Refrigeración' matches 'Refrigeracion'."""
        text = unicodedata.normalize("NFKD", str(value or ""))
        return "".join(char for char in text if not unicodedata.combining(char)).casefold()

    def _filter_contains(
        self, frame: pd.DataFrame, column: str | None, needle: str
    ) -> pd.DataFrame:
        """Substring filter that ignores case and accents, as users type either form."""
        if not needle or not column or column not in frame.columns:
            return frame
        target = self._fold(needle).strip()
        if not target:
            return frame
        folded = self._categorical(frame[column]).map(self._fold)
        return frame[folded.str.contains(re.escape(target), na=False)]

    def _filter_hints(
        self,
        frame: pd.DataFrame,
        applied: list[tuple[str, str, str]],
    ) -> dict[str, Any]:
        """When a filter empties the result, expose the values that do exist.

        Without this, a near-miss such as searching a system name that is really a
        subsystem is indistinguishable from "this never happened".
        """
        hints: dict[str, Any] = {
            "detail": (
                "Ningun registro coincide con los filtros aplicados. Revisa los valores "
                "existentes antes de concluir que el evento no ocurrio; el termino buscado "
                "puede pertenecer a otra columna."
            ),
            "applied": {name: value for name, value, _ in applied},
            "available_values": {},
        }
        for name, _, column in applied:
            if column and column in frame.columns:
                values = list(self._distribution(frame, column, top=12))
                hints["available_values"][name] = values
                if name == "trigger_var":
                    # These are raw signal codes; translate them the same way the
                    # happy-path fields do, so a filter-hint retry doesn't leak an
                    # untranslated code into the agent's answer either.
                    hints["available_values_labels"] = {
                        "trigger_var": {
                            code: self._translate_signal_list(code) or code
                            for code in values
                        }
                    }
        return hints

    def _filter_unit(
        self, frame: pd.DataFrame, unit_col: str | None, unit_id: str
    ) -> pd.DataFrame:
        """Filter by equipment id tolerating the id formats used across techniques."""
        if not unit_id or not unit_col:
            return frame
        target = self._normalize_unit(unit_id)
        normalized = frame[unit_col].map(self._normalize_unit)
        return frame[normalized == target]

    def filter_date_window(
        self,
        frame: pd.DataFrame,
        date_col: str | None,
        *,
        days: int = 60,
        start_date: str = "",
        end_date: str = "",
    ) -> tuple[pd.DataFrame, pd.Series | None, dict[str, Any]]:
        """Apply an explicit or relative date window and return public window metadata."""
        if not date_col:
            if start_date or end_date:
                raise CampbellDataError("La fuente no contiene una fecha para aplicar la ventana")
            return frame, None, {"mode": "unavailable"}

        dates = pd.to_datetime(frame[date_col], errors="coerce", utc=True).dt.tz_localize(None)
        valid_dates = dates.dropna()
        if valid_dates.empty:
            raise CampbellDataError("La fuente no contiene fechas válidas")

        def parse_boundary(value: str, label: str) -> pd.Timestamp | None:
            if not str(value or "").strip():
                return None
            try:
                parsed = pd.to_datetime(value, errors="raise", utc=True)
            except (ValueError, TypeError) as exc:
                raise CampbellDataError(f"{label} no tiene un formato de fecha válido") from exc
            return pd.Timestamp(parsed).tz_convert(None)

        start = parse_boundary(start_date, "start_date")
        end = parse_boundary(end_date, "end_date")
        if start is not None and end is not None and start > end:
            raise CampbellDataError("start_date no puede ser posterior a end_date")

        relative_end_exclusive = False
        if start is None and end is None:
            resolved_days = self._clamp(days, 1, 3650)
            today = self._today_timestamp().normalize()
            end = today + pd.Timedelta(days=1)
            start = end - pd.Timedelta(days=resolved_days)
            mode = "relative"
            relative_end_exclusive = True
        else:
            resolved_days = None
            mode = "explicit"

        mask = dates.notna()
        if start is not None:
            mask &= dates >= start
        if end is not None:
            raw_end = str(end_date or "").strip()
            if relative_end_exclusive:
                mask &= dates < end
            elif raw_end and len(raw_end) <= 10:
                mask &= dates < end + pd.Timedelta(days=1)
            else:
                mask &= dates <= end
        filtered = frame.loc[mask].copy()
        filtered_dates = dates.loc[filtered.index]
        temporal = self.temporal_context()
        metadata = {
            "mode": mode,
            "today": temporal["today"],
            "timezone": temporal["timezone"],
            "start_date": start.isoformat() if start is not None else None,
            "end_date": (
                (end - pd.Timedelta(days=1)).isoformat()
                if relative_end_exclusive and end is not None
                else end.isoformat()
                if end is not None
                else None
            ),
            "days": resolved_days,
            "data_min": (
                filtered_dates.min().isoformat() if not filtered_dates.dropna().empty else None
            ),
            "data_max": (
                filtered_dates.max().isoformat() if not filtered_dates.dropna().empty else None
            ),
            # Absolute coverage of the source, so a caller can tell "no records in the
            # window" apart from "this source simply stops earlier than the others".
            "source_coverage": {
                "first": valid_dates.min().isoformat(),
                "last": valid_dates.max().isoformat(),
            },
        }
        return filtered, filtered_dates, metadata

    @staticmethod
    def _translate_signal_list(value: Any, separators: str = ",;") -> str | None:
        """Translate one signal code or a delimited list of them into Spanish.

        Alerts and components can be triggered by more than one signal at once
        (e.g. a telemetry signal alongside a tribology variable), stored as a single
        delimited string. Each token is looked up independently so a mixed-trigger
        value like "AirFltr,Hierro" becomes "Restricción del filtro de aire, Hierro"
        instead of reaching the model as raw codes it must guess at or translate
        itself.
        """
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        text = str(value).strip()
        if not text:
            return None
        tokens = [token.strip() for token in re.split(f"[{re.escape(separators)}]", text) if token.strip()]
        if not tokens:
            return None
        return ", ".join(signal_label(token) or token for token in tokens)

    @classmethod
    def _records(cls, frame: pd.DataFrame, columns: list[str], limit: int) -> list[dict[str, Any]]:
        selected = list(
            dict.fromkeys(
                column for column in columns if column and column in frame.columns
            )
        )
        if not selected:
            selected = [str(column) for column in frame.columns[:8]]
        subset = frame[selected].head(limit).copy()
        for column in subset.columns:
            subset[column] = cls._categorical(subset[column])
        return json.loads(subset.to_json(orient="records", date_format="iso", force_ascii=False))

    @staticmethod
    def _compact_breached_essays(raw: Any, top: int = 6) -> list[dict[str, Any]] | None:
        """Reduce the verbose breached-essay payload to the fields an analyst needs."""
        if raw is None or (isinstance(raw, float) and pd.isna(raw)):
            return None
        items = raw
        if isinstance(items, str):
            try:
                items = json.loads(items)
            except json.JSONDecodeError:
                return None
        if isinstance(items, np.ndarray):
            items = items.tolist()
        if not isinstance(items, list):
            return None
        compact = [
            {
                "essay": item.get("essay"),
                "value": item.get("value"),
                "limit": item.get("limit"),
                "threshold": item.get("threshold"),
                "group": item.get("group"),
                "classifies": bool(item.get("use_for_classification")),
            }
            for item in items
            if isinstance(item, dict)
        ]
        compact.sort(key=lambda item: (not item["classifies"], -float(item.get("value") or 0)))
        return compact[:top] or None

    def describe_catalog(self, client: str) -> str:
        """Describe which sources exist, naming the tool that reads each one."""
        validation = self.validate_client(client)
        predictive_allowed = predictive_module_allows(client)
        compact = {}
        for key, value in validation["datasets"].items():
            # Do not advertise a source the active client is not allowed to read.
            if key.startswith("predictive_") and not predictive_allowed:
                continue
            columns = value.get("columns", [])
            compact[key] = {
                "available": value["exists"],
                "valid": value["valid"],
                # None means "not counted during validation", not "empty". The agent has
                # `describe_datasets` when it needs the real number; size gives it the sense
                # of volume without reading every byte of every file.
                "rows": value.get("rows"),
                "size_mb": value.get("size_mb"),
                "read_with": DATASET_TOOLS.get(key, "sin herramienta directa"),
                "columns": columns[:40],
                "columns_truncated": len(columns) > 40,
            }
        return json.dumps(compact, ensure_ascii=False, default=str)

    def four_limit_thresholds(
        self, client: str, machine: str, component: str
    ) -> dict[str, Any]:
        """Four-limit oil thresholds (LIC/LIM/LSM/LSC) for one machine family/component.

        Kept out of `DATASETS` on purpose. That registry describes tabular sources the agent
        may query directly, and this one is a nested dict keyed
        client → machine → component → essay → oilHourRange: it answers "what are the bands
        for this component", never "give me rows". Exposing it as a queryable dataset would
        invite the agent to try filtering it like a table.

        Returns an empty dict when the file or any key is missing, so a caller decides
        whether to degrade or to raise; a chart with no reference bands is a legitimate
        outcome for a client that has not been calibrated yet.
        """
        thresholds, _report = self._four_limit_thresholds_with_resolution(
            client, machine=machine, component=component
        )
        return thresholds

    def _four_limit_thresholds_with_resolution(
        self, client: str, *, machine: Any, component: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """`four_limit_thresholds` plus how the machine and component names were matched."""
        normalized_client = normalize_client_id(client)
        path = (
            self.data_root / "oil" / "golden" / normalized_client / "stewart_limits_four.parquet"
        ).resolve()
        try:
            path.relative_to(self.data_root)
        except ValueError as exc:
            raise CampbellDataError("Ruta de datos fuera del directorio autorizado") from exc
        absent = {"machine_match": "missing", "component_match": "missing"}
        if not path.exists():
            return {}, absent

        limits = _load_four_limits(path)
        if not limits:
            return {}, absent
        # The client key in this parquet is upper-case, unlike every other path in this
        # package. Looking it up with the normalized lower-case id silently returns {} and the
        # chart renders without a single reference ring.
        by_client = limits.get(normalized_client.upper()) or limits.get(normalized_client, {})
        return self._resolve_four_limit_component(by_client, machine, component)

    @staticmethod
    def _resolve_four_limit_component(
        by_client: dict[str, Any], machine: Any, component: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Locate one component's bands, tolerating how its name is spelled.

        The sample side groups components by a canonical identity (trimmed, case-folded), so
        indexing the calibration with the raw stored text disagreed with it: a component
        recorded as `"motor "` reported "no calibration" while `"motor"` found its bands.

        Returns the bands and a resolution report, so an answer can say whether the match was
        exact, recovered from a spelling difference, or genuinely absent - and never claim a
        missing calibration when only the writing differed.
        """
        report: dict[str, Any] = {"machine_match": "missing", "component_match": "missing"}
        machine_key, machine_status = resolve_catalog_key(by_client, machine)
        report["machine_match"] = machine_status
        if machine_key is None:
            report["machines_available"] = sorted(by_client)[:25]
            return {}, report
        report["machine_resolved"] = machine_key

        by_component = by_client.get(machine_key) or {}
        component_key, component_status = resolve_catalog_key(by_component, component)
        report["component_match"] = component_status
        if component_key is None:
            report["components_available"] = sorted(by_component)[:25]
            return {}, report
        report["component_resolved"] = component_key
        return by_component.get(component_key) or {}, report

    # Operating-state prefixes differ per client ("Operacional Alto", "OPERACIONAL_CON_CARGA"),
    # so a telemetry variable's exceedance columns are matched by suffix instead of by an
    # enumerated list of states.
    _TELEMETRY_RATE_SUFFIXES = ("_critic_rate", "_alert_rate")

    @staticmethod
    def _isoformat_or_none(value: Any) -> str | None:
        """ISO date for a cell that may be a timestamp, text, or missing."""
        if value is None:
            return None
        parsed = pd.to_datetime(value, errors="coerce")
        return None if pd.isna(parsed) else pd.Timestamp(parsed).isoformat()

    def _explain_predictive_risk(
        self,
        row: "pd.Series",
        *,
        mode_key: str,
        score: float,
        client: str,
        component: str,
    ) -> dict[str, Any]:
        """A named risk, the variables its model considers, and the readings on that row.

        Three things kept apart on purpose, because conflating them is how a prediction turns
        into an invented diagnosis:

        - ``model_variables``: what the documented catalog says this mode *considers*. An
          association, per client and per component - CDA's oil degradation reads viscosity
          and soot, while iron belongs to abrasive wear.
        - ``observations``: values the source actually carries for those variables on this
          row. Absent readings are simply absent; nothing is filled in.
        - ``contribution_available``: the model publishes no per-variable contribution, so no
          attribution or causality may be stated. Always False today, and stated rather than
          left to be inferred.
        """
        from src.data.predictive_catalog import (
            get_failure_mode_label,
            get_failure_mode_methodology,
            get_oil_variables_for_mode,
            get_telemetry_variables_for_mode,
        )

        normalized_client = normalize_client_id(client)
        # `top_risks` strips the `_risk` suffix the source columns carry, while the catalog is
        # keyed with it. Resolve both spellings rather than depending on which side is passed.
        catalog_key = mode_key if mode_key.endswith("_risk") else f"{mode_key}_risk"
        oil_variables = list(
            get_oil_variables_for_mode(catalog_key, component, normalized_client)
        )
        telemetry_variables = list(
            get_telemetry_variables_for_mode(catalog_key, component, normalized_client)
        )
        label = get_failure_mode_label(catalog_key, component, normalized_client)
        if label == catalog_key:
            label = get_failure_mode_label(mode_key, component, normalized_client)
        methodology = get_failure_mode_methodology(
            catalog_key, component, normalized_client
        )

        observations: list[dict[str, Any]] = []
        for variable in oil_variables:
            if variable not in row.index or pd.isna(row.get(variable)):
                continue
            entry: dict[str, Any] = {
                "variable": variable,
                "variable_label": signal_label(variable) or variable,
                "technique": "aceite",
                "value": self._scalar(row.get(variable)),
                # The sample the reading comes from, which is not the model's evaluation
                # date. Coerced here because this source stores it as text.
                "observed_at": self._isoformat_or_none(row.get("sampleDate")),
            }
            for derived, key in (("_ratio", "evolution_ratio"), ("_slope", "trend_slope")):
                column = f"{variable}{derived}"
                if column in row.index and pd.notna(row.get(column)):
                    entry[key] = self._scalar(row.get(column))
            observations.append(entry)

        for variable in telemetry_variables:
            # Telemetry arrives as time-above-limit rates per operating state, not as a
            # reading. Reported as a rate and named as one; calling it a measured value would
            # be a different claim.
            best: dict[str, Any] | None = None
            for column in row.index:
                name = str(column)
                for suffix in self._TELEMETRY_RATE_SUFFIXES:
                    if not name.endswith(f"{variable}{suffix}"):
                        continue
                    value = row.get(column)
                    if pd.isna(value):
                        continue
                    numeric = float(value)
                    if best is None or numeric > float(best["rate"]):
                        best = {
                            "variable": variable,
                            "variable_label": signal_label(variable) or variable,
                            "technique": "telemetria",
                            "rate": round(numeric, 4),
                            "rate_kind": suffix.strip("_"),
                            "operating_state": name[: -len(f"{variable}{suffix}")].strip("_ "),
                            "rate_meaning": (
                                "Proporcion del tiempo sobre el limite en ese estado de "
                                "maquina; no es una lectura instantanea."
                            ),
                        }
            if best is not None:
                observations.append(best)

        explanation: dict[str, Any] = {
            "risk": mode_key,
            "risk_label": label,
            "score": round(float(score), 1),
            "model_variables": {
                "aceite": oil_variables,
                "telemetria": telemetry_variables,
            },
            "model_variables_meaning": (
                "Variables que este modo de falla considera segun el catalogo documentado "
                "para este cliente y componente. Es una asociacion, no una contribucion "
                "medida ni una causa."
            ),
            "observations": observations,
            "contribution_available": False,
            "contribution_note": (
                "El modelo no publica la contribucion de cada variable al puntaje. No "
                "atribuyas el riesgo a una variable ni afirmes causalidad."
            ),
        }
        if methodology:
            explanation["methodology"] = methodology
        if not oil_variables and not telemetry_variables:
            explanation["detail"] = (
                f"No hay catalogo de variables para {mode_key!r} en este cliente y "
                "componente. Nombra el riesgo y di que no se dispone de sus variables "
                "documentadas; no las supongas."
            )
        elif not observations:
            explanation["detail"] = (
                "El catalogo declara las variables de este modo, pero esta consulta no trae "
                "sus lecturas. Explica que variables considera el modelo y di que no se "
                "dispone de sus valores aqui."
            )
        return explanation

    def query_lab_kpis(
        self,
        client: str,
        start_date: str = "",
        end_date: str = "",
        unit_id: str = "",
        limit: int = 15,
    ) -> str:
        """Laboratory turnaround times, computed by the same code as Monitoring > Oil > Laboratorio.

        Delegates to `src.data.lab_kpis`, which the dashboard tab also calls, so the totals,
        denominators and averages reported here are the ones a user sees on that screen
        rather than a second implementation of the same formulas.

        The period filters on `reportDate` and defaults to six months up to the newest report
        present; it is always stated in the answer. Aggregate KPIs need a period - this is not
        the latest-sample rule that applies to a component's condition.
        """
        frame = self.load("oil_classified", client)
        unit_col = self._resolve_column(frame, ("unitId", "unit_id", "UnitId"))
        if unit_id:
            if not unit_col:
                raise CampbellDataError("La fuente de aceite no permite filtrar por equipo")
            frame = self._filter_unit(frame, unit_col, unit_id)

        threshold = None
        try:
            from config.settings import get_settings

            threshold = get_settings().get_lab_compliance_threshold_days(
                normalize_client_id(client)
            )
        except Exception:
            # A configured reference threshold is informational; its absence must not stop
            # the KPI from being reported.
            logger.debug("Umbral de laboratorio no disponible para %s", client)

        payload = compute_lab_kpis(
            frame, start_date=start_date, end_date=end_date, threshold_days=threshold
        )
        payload["dashboard_reference"] = "Monitoreo > Aceite > Laboratorio"
        if unit_id:
            payload["unit_id"] = unit_id
        elif payload.get("metrics_available"):
            by_unit = lab_kpis_by_unit(
                frame, start_date=start_date, end_date=end_date, top=self._clamp(limit, 1, 30)
            )
            if not by_unit.empty:
                payload["slowest_units"] = {
                    str(unit): round(float(value), 1) for unit, value in by_unit.items()
                }
                payload["slowest_units_metric"] = (
                    "transit_time"
                    if payload.get("reporting_mode") == "transito_y_laboratorio"
                    else "diagnostic_time"
                )
        return json.dumps(payload, ensure_ascii=False, default=str)

    def describe_oil_limits(
        self,
        client: str,
        unit_id: str,
        component: str = "",
        essay: str = "",
        limit: int = 20,
    ) -> str:
        """Which reference each essay of a sample was compared against, and how it was obtained.

        Answers the question behind C06 - "what exactly is this value being compared to" -
        with the calibration actually in service rather than the one a path in the code
        suggests: the file's own `calculation_date` travels as its version, and each band says
        whether it is calibrated for this sample's oil-hour range, calibrated for all ranges,
        or an average across ranges (an approximation, labelled as such).

        No filesystem path is returned. The user gets the client, machine family, component,
        oil-hour range, version and thresholds; the path is an internal detail.
        """
        samples = self.load("oil_classified", client)
        unit_col = self._resolve_column(samples, ("unitId", "unit_id", "UnitId"))
        component_col = self._resolve_column(samples, ("componentName", "component"))
        normalized_col = self._resolve_column(samples, ("componentNameNormalized",))
        date_col = self._resolve_column(samples, SAMPLE_DATE_COLUMNS)
        sample_id_col = self._resolve_column(samples, SAMPLE_ID_COLUMNS)

        if not str(unit_id or "").strip():
            raise CampbellDataError(
                'describe_oil_limits requiere unit_id (por ejemplo unit_id="T_15")'
            )
        scoped = self._filter_unit(samples, unit_col, unit_id)
        if component and (normalized_col or component_col):
            scoped = self._filter_contains(
                scoped, normalized_col or component_col, component
            )
        if scoped.empty:
            return json.dumps(
                {
                    "unit_id": unit_id,
                    "component": component or None,
                    "limits_available": False,
                    "detail": (
                        "Sin muestras de aceite para ese equipo y componente, asi que no hay "
                        "una referencia aplicable que describir."
                    ),
                },
                ensure_ascii=False,
            )
        # Same deterministic pick as every other oil path: newest sample, undated rows never
        # winning, ties broken by sample id.
        selected = latest_sample_per_component(
            scoped,
            unit_col=unit_col,
            component_col=normalized_col or component_col,
            date_col=date_col,
            sample_id_col=sample_id_col,
        )
        # One component per answer: the bands are per component and mixing two of them in one
        # table is how a reference gets attributed to the wrong position.
        if len(selected) > 1:
            available = list(
                self._distribution(selected, normalized_col or component_col, top=25)
            )
            return json.dumps(
                {
                    "unit_id": unit_id,
                    "limits_available": False,
                    "components_found": available,
                    "detail": (
                        "Ese equipo tiene varios componentes con muestra. Los limites son por "
                        "componente: repite la consulta indicando uno de components_found."
                    ),
                },
                ensure_ascii=False,
            )

        row = selected.iloc[0]
        machine = str(row.get("machineName") or "")
        resolved_component = str(
            row.get(normalized_col) if normalized_col else row.get(component_col) or ""
        )
        hour_range = str(row.get("oilHourRange") or "UNKNOWN")
        component_limits, resolution = self._four_limit_thresholds_with_resolution(
            client, machine=machine, component=resolved_component
        )
        payload: dict[str, Any] = {
            "unit_id": self._scalar(row.get(unit_col)) if unit_col else unit_id,
            "sample_number": self._scalar(row.get(sample_id_col)) if sample_id_col else None,
            "sample_date": (
                row[date_col].isoformat()
                if date_col and pd.notna(row.get(date_col))
                else None
            ),
            "machine_family": machine or None,
            "component": resolved_component or None,
            "oil_hour_range": hour_range,
            "reference_scope": "current_calibration",
            "historical_calibration_verified": False,
            "calibration_note": (
                "Estas bandas proceden de la calibracion vigente consultada ahora. "
                "No se ha verificado que esa version fuera la aplicada al emitir el informe "
                "historico de la muestra. Su fecha de extraccion no fecha la calibracion."
            ),
            "limit_contract": (
                "Cuatro limites: LIC (inferior condenatorio), LIM (inferior marginal), "
                "LSM (superior marginal), LSC (superior condenatorio). Un limite inferior "
                "ausente es ausente, nunca cero."
            ),
            "classification_states": list(FOUR_LIMIT_ESSAY_STATES),
            "limit_source_recorded_in_sample": self._scalar(row.get("limit_source")),
            "limit_source_inferior_recorded_in_sample": self._scalar(
                row.get("limit_source_inferior")
            ),
        }
        payload["component_resolution"] = resolution
        if "canonical_duplicate" in (
            resolution.get("machine_match"),
            resolution.get("component_match"),
        ):
            # Resolved, but the source lists the same identity twice. Worth saying: it is a
            # data defect even when both copies happen to carry the same bands.
            payload["source_warning"] = (
                "La fuente de limites lista esa familia o componente mas de una vez, con "
                "escrituras distintas y el mismo contenido. Se uso esa calibracion, pero "
                "conviene corregir la fuente."
            )
        if not component_limits:
            payload["limits_available"] = False
            if "ambiguous" in (
                resolution.get("machine_match"),
                resolution.get("component_match"),
            ):
                payload["detail"] = (
                    "La fuente de limites tiene mas de una entrada que solo difiere en "
                    "espacios o mayusculas para esa familia o componente, asi que elegir una "
                    "seria adivinar. Informalo como un problema de la fuente, no como falta "
                    "de calibracion."
                )
            else:
                payload["detail"] = (
                    "No hay limites calibrados para esa familia de maquina y componente en la "
                    "fuente vigente. Informalo como falta de calibracion: sin referencia no se "
                    "puede afirmar que un ensayo este dentro o fuera de limite."
                )
            return json.dumps(payload, ensure_ascii=False, default=str)

        requested = str(essay or "").strip()
        essays = sorted(component_limits)
        if requested:
            essays = [
                name for name in essays if requested.casefold() in str(name).casefold()
            ]
            if not essays:
                payload["limits_available"] = False
                payload["available_essays"] = sorted(component_limits)[:40]
                payload["detail"] = (
                    f"El ensayo {requested!r} no tiene limites para ese componente. Revisa "
                    "available_essays."
                )
                return json.dumps(payload, ensure_ascii=False, default=str)

        references: list[dict[str, Any]] = []
        versions: set[str] = set()
        approximated = 0
        for name in essays[: self._clamp(limit, 1, 40)]:
            thresholds, basis, provenance = four_limit_reference(
                component_limits, name, hour_range
            )
            entry: dict[str, Any] = {
                "essay": str(name),
                "basis": basis,
                "basis_detail": LIMIT_BASIS_LABELS.get(basis, ""),
            }
            measured = row.get(name)
            if measured is not None and pd.notna(measured):
                entry["measured_value"] = self._scalar(measured)
            if thresholds is None:
                entry["limits"] = None
                references.append(entry)
                continue
            for key in ("LIC", "LIM", "LSM", "LSC"):
                value = thresholds.get(key)
                entry[key] = None if value is None else float(value)
            entry["element_group"] = thresholds.get("GroupElement")
            entry["sample_count"] = self._scalar(thresholds.get("sample_count"))
            # Provenance travels for every basis, so an approximated band can be traced back
            # to the ranges and calibration versions it was derived from. An averaged band has
            # no `calculation_date` of its own: reporting one would invent it.
            entry["source_ranges"] = provenance.get("source_ranges") or []
            entry_versions = provenance.get("versions") or []
            if entry_versions:
                versions.update(entry_versions)
                if len(entry_versions) == 1:
                    entry["limit_version"] = entry_versions[0]
                else:
                    entry["limit_versions"] = entry_versions
                    entry["mixed_versions"] = True
            if provenance.get("averaged_from"):
                entry["averaged_from"] = provenance["averaged_from"]
            if basis == LIMIT_BASIS_AVERAGED:
                approximated += 1
            if (
                entry.get("measured_value") is not None
                and entry.get("LSM") is not None
                and entry.get("LSC") is not None
            ):
                entry["classification"] = classify_four_limit(
                    float(entry["measured_value"]),
                    entry.get("LIC"),
                    entry.get("LIM"),
                    float(entry["LSM"]),
                    float(entry["LSC"]),
                )
            references.append(entry)

        payload["limits_available"] = True
        payload["references"] = references
        payload["essays_with_approximated_reference"] = approximated
        payload["limit_versions"] = sorted(versions)
        payload["note"] = (
            "basis dice como se obtuvo cada banda. promedio_entre_rangos es una "
            "APROXIMACION: dilo cuando la uses, y source_ranges/averaged_from indican de que "
            "rangos salio. Una banda promediada no tiene fecha de calculo propia; si "
            "mixed_versions es true, se derivo de mas de una version de la calibracion y no "
            "debes citar una sola fecha. La clasificacion de ensayo tiene cinco estados "
            "propios y no se mezcla con el estado del componente, el del equipo ni con la "
            "banda de riesgo predictivo."
        )
        return json.dumps(payload, ensure_ascii=False, default=str)

    def client_capabilities(
        self, client: str, validation: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Which analyses are possible for this client, and why the rest are not.

        Data coverage differs per company, so an agent that assumes CDA's catalogue
        will promise analyses that cannot run. Resolving capability once, from the
        datasets that are actually present, turns those into an upfront limitation
        instead of a mid-answer failure.
        """
        normalized = normalize_client_id(client)
        # Reused when the caller already has it. `initialize` validates and then asks for
        # capabilities microseconds later; recomputing here doubled the whole pass.
        validation = validation or self.validate_client(normalized)
        datasets = validation["datasets"]
        # Fetched once for the whole pass: see `enabled_services`.
        available_services = enabled_services(normalized)
        # Derived from the same set instead of asking the configuration again. Falls back to
        # the dedicated helper only when the set is unavailable, which is also where the
        # older settings-based shape is still honoured.
        predictive_allowed = (
            any(service.startswith("predictive-") for service in available_services)
            if available_services is not None
            else predictive_module_allows(normalized)
        )

        available: list[dict[str, Any]] = []
        unavailable: list[dict[str, Any]] = []
        for capability in ANALYSIS_CAPABILITIES:
            missing = [
                DATASET_MAP[key].label
                for key in capability.requires
                if not datasets.get(key, {}).get("valid")
            ]
            for dataset_key, alternatives in capability.requires_columns:
                entry_columns = datasets.get(dataset_key, {}).get("columns") or []
                if self._resolve_name([str(column) for column in entry_columns], alternatives):
                    continue
                missing.append(
                    f"{DATASET_MAP[dataset_key].label} sin columna "
                    f"{' | '.join(alternatives)}"
                )
            blocked_module = (
                capability.requires_predictive_module and not predictive_allowed
            )
            # Data on disk is not authorization. A company that has this section turned off
            # must not be offered its analyses, and the suggestion buttons read this list.
            blocked_services = [
                service
                for service in capability.requires_services
                # `available_services` is None when the configuration could not be read, and
                # then every service is treated as blocked - denying is the safe direction:
                # offering an analysis the company switched off is the failure being
                # prevented, while the opposite only costs a suggestion.
                if available_services is None or service not in available_services
            ]
            entry = {
                "key": capability.key,
                "label": capability.label,
                "tools": list(capability.tools),
            }
            if blocked_module:
                unavailable.append(
                    {
                        **entry,
                        "reason": "El módulo predictivo no está habilitado para este cliente",
                    }
                )
            elif blocked_services:
                unavailable.append(
                    {
                        **entry,
                        "reason": (
                            "El servicio no esta habilitado para esta empresa: "
                            f"{', '.join(blocked_services)}"
                        ),
                    }
                )
            elif missing:
                unavailable.append(
                    {**entry, "reason": f"Faltan fuentes: {', '.join(missing)}"}
                )
            else:
                available.append(entry)

        # When the sources behind these capabilities were last looked at. Reported rather
        # than implied: a stored capability payload is a snapshot, and a reader has to be able
        # to tell how old it is instead of assuming it is current.
        return {
            "company_id": normalized,
            "available": available,
            "unavailable": unavailable,
            # Cuando se armo este payload, no cuando se miro cada archivo: la validacion ya
            # no consulta el disco. Sigue respondiendo lo que el campo promete - que edad
            # tiene esta instantanea - sin sugerir una verificacion que no ocurrio.
            "sources_checked_at": _iso_now(),
            "techniques": {
                "alertas": any(item["key"].startswith("alert") for item in available),
                "aceite": any(item["key"].startswith("oil") for item in available),
                "telemetria": any(
                    item["key"].startswith("telemetry") for item in available
                ),
                "mantenimiento": any(
                    item["key"].startswith("maintenance") for item in available
                ),
                "predictivo": any(
                    item["key"].startswith("predictive") for item in available
                ),
            },
        }

    def describe_capabilities(self, client: str) -> str:
        """Client capabilities as JSON, with instructions for the agent."""
        payload = self.client_capabilities(client)
        payload["note"] = (
            "Solo prometas los análisis listados en 'available'. Para los de "
            "'unavailable', informa la limitación con su motivo y ofrece la "
            "alternativa más cercana entre los disponibles; no los sustituyas por "
            "otra fuente ni reintentes sus herramientas."
        )
        return json.dumps(payload, ensure_ascii=False, default=str)

    def describe_dataset(self, client: str, dataset: str = "") -> str:
        """Schema plus the real filter vocabulary, so a failed guess can be corrected.

        This is the recovery step: when a query returns no rows or rejects an
        argument, the agent reads the actual values a column holds instead of
        guessing again. Values come from the data, never from a hardcoded list.
        """
        requested = str(dataset or "").strip().lower()
        if requested and requested not in DATASET_MAP:
            raise CampbellDataError(
                f"Dataset no registrado: {requested}. "
                f"Disponibles: {', '.join(sorted(DATASET_MAP))}"
            )
        keys = [requested] if requested else list(DATASET_MAP)
        predictive_allowed = predictive_module_allows(client)

        described: dict[str, Any] = {}
        for key in keys:
            if key.startswith("predictive_") and not predictive_allowed:
                continue
            path = self.dataset_path(key, client)
            entry: dict[str, Any] = {
                "label": DATASET_MAP[key].label,
                "available": path.exists(),
                "read_with": DATASET_TOOLS.get(key, "sin herramienta directa"),
            }
            if not path.exists():
                entry["detail"] = "La fuente no existe para el cliente activo"
                described[key] = entry
                continue
            try:
                # Here the count is the point: the agent is asking how much data exists.
                probe = self._probe_frame(path, count_rows=True)
                entry["rows"] = probe["rows"]
                if unit_filter.is_restricted(client) and unit_columns(key):
                    # The probe counts the whole file; this asker is told how many rows THEY can read.
                    entry["rows"] = self._visible_row_count(key, client)
                entry["columns"] = probe["columns"][:60]
                entry["columns_truncated"] = len(probe["columns"]) > 60
                # Vocabulary is only read when a single dataset is requested: it needs
                # the full frame, and the whole catalogue would be needlessly heavy.
                if requested:
                    entry["filters"] = self._filter_vocabulary(key, client)
            except Exception as exc:
                entry["error"] = type(exc).__name__
            described[key] = entry

        return json.dumps(
            {
                "datasets": described,
                "note": (
                    "Usa estos nombres y valores exactos al reintentar. Los filtros de "
                    "texto ignoran mayusculas y acentos. Si un valor no aparece aqui, "
                    "no existe en la fuente: dilo en lugar de aproximar."
                ),
            },
            ensure_ascii=False,
            default=str,
        )

    def _visible_row_count(self, key: str, client: str) -> int:
        """Rows of a dataset among the units the asker may see (unit filter)."""
        if key == "alerts_detail":
            index = self.alerts_detail_index(client)
            return int(index["rows"].sum()) if "rows" in index.columns else int(len(index))
        return int(len(self.load(key, client)))

    def _filter_vocabulary(self, key: str, client: str) -> dict[str, Any]:
        """Allowed values for each filter parameter of one dataset.

        Served from the persisted index when it was derived from this exact file version, which
        is what removes a full frame read from a schema query - up to 17,6 MB for
        `alerts_detail`. A fingerprint that does not match reads the frame and rewrites the
        entry: the index never answers for a file it has not seen.
        """
        specs = DATASET_FILTERS.get(key, ())
        if not specs:
            return {}
        path = self.dataset_path(key, client)
        # The persisted index is shared by every user and built from the whole file. A viewer who sees only
        # some units neither reads from it (it lists hidden units) nor writes to it (it would hide units
        # from everyone else): their vocabulary is computed from the narrowed frame, every time.
        narrowed = unit_filter.is_restricted(client)
        indexed = None if narrowed else vocabulary_index.lookup(client, key, path)
        if indexed is not None:
            return indexed
        frame = (
            self._telemetry_vocabulary_frame(client)
            if key == "alerts_detail"
            else self.load(key, client)
        )
        vocabulary: dict[str, Any] = {}
        for spec in specs:
            column = self._resolve_column(frame, spec.columns)
            if not column:
                vocabulary[spec.parameter] = {"supported": False}
                continue
            entry: dict[str, Any] = {"supported": True, "column": column}
            if spec.kind in {"category", "unit"}:
                values = list(self._distribution(frame, column, top=25))
                entry["values"] = values
                entry["values_truncated"] = len(values) >= 25
            vocabulary[spec.parameter] = entry
        if not narrowed:
            vocabulary_index.store(client, key, path, vocabulary)
        return vocabulary

    def query_alerts(
        self,
        client: str,
        days: int = 60,
        unit_id: str = "",
        system: str = "",
        component: str = "",
        trigger_type: str = "",
        subsystem: str = "",
        trigger_var: str = "",
        start_date: str = "",
        end_date: str = "",
        limit: int = 20,
    ) -> str:
        frame = self.load("alerts", client)
        source_frame = frame.copy(deep=False)
        date_col = self._resolve_column(frame, ("Timestamp", "Fecha", "event_ts"))
        unit_col = self._resolve_column(frame, ("UnitId", "Unit", "unit_id"))
        system_col = self._resolve_column(frame, ("sistema", "System", "system"))
        subsystem_col = self._resolve_column(frame, ("subsistema", "SubSystem", "Subsystem"))
        component_col = self._resolve_column(frame, ("componente", "Component", "component"))
        trigger_col = self._resolve_column(frame, ("Trigger_type", "Trigger", "trigger_type"))
        trigger_var_col = self._resolve_column(frame, ("Trigger_Var", "Trigger", "trigger_var"))
        alert_id_col = self._resolve_column(frame, ("FusionID", "AlertID", "alert_id"))
        if frame.empty and str(client).strip().lower() == 'emin':
            dates, window = None, {"mode": "unavailable"}
        else:
            frame, dates, window = self.filter_date_window(
                frame,
                date_col,
                days=days,
                start_date=start_date,
                end_date=end_date,
            )
        windowed = frame
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        filters = (
            ("system", system, system_col),
            ("subsystem", subsystem, subsystem_col),
            ("component", component, component_col),
            ("trigger_type", trigger_type, trigger_col),
            ("trigger_var", trigger_var, trigger_var_col),
        )
        for _, value, column in filters:
            if value and column:
                frame = self._filter_contains(frame, column, value)
        if date_col:
            frame = frame.sort_values(date_col, ascending=False)

        summary: dict[str, Any] = {"total": int(len(frame)), "window": window}
        if frame.empty:
            summary["filter_hints"] = self._filter_hints(
                windowed,
                [(name, value, column) for name, value, column in filters if value and column]
                + ([("unit_id", unit_id, unit_col)] if unit_id and unit_col else []),
            )
        for label, column in (
            ("by_unit", unit_col),
            ("by_system", system_col),
            ("by_subsystem", subsystem_col),
            ("by_component", component_col),
            ("by_trigger_type", trigger_col),
            ("by_trigger_var", trigger_var_col),
            ("by_source_type", self._resolve_column(frame, ("SourceType", "source_type"))),
        ):
            if column:
                summary[label] = self._distribution(frame, column)
        if trigger_var_col and summary.get("by_trigger_var"):
            # Spanish label per code, keyed the same as by_trigger_var, so the agent
            # reports "Restricción del filtro de aire" instead of the raw "AirFltr".
            summary["by_trigger_var_labels"] = {
                code: self._translate_signal_list(code) or code
                for code in summary["by_trigger_var"]
            }
        if date_col and dates is not None and not frame.empty:
            aligned = dates.loc[frame.index].dropna()
            if not aligned.empty:
                summary["by_month"] = {
                    str(key): int(value)
                    for key, value in aligned.dt.to_period("M").astype(str).value_counts().sort_index().items()
                }
        record_columns = [
            alert_id_col,
            self._resolve_column(frame, ("TelemetryID", "telemetry_id")),
            date_col,
            unit_col,
            system_col,
            subsystem_col,
            component_col,
            trigger_col,
            trigger_var_col,
            self._resolve_column(frame, ("mensaje_ia", "Description", "Descripcion")),
        ]
        summary["records"] = self._records(
            frame, [value for value in record_columns if value], self._clamp(limit, 1, 50)
        )
        if trigger_var_col:
            for record in summary["records"]:
                record["trigger_var_label"] = self._translate_signal_list(
                    record.get(trigger_var_col)
                )
        if (
            summary["total"] == 0
            and window.get("mode") == "relative"
            and date_col
            and not start_date
            and not end_date
        ):
            source_last = pd.to_datetime(
                window.get("source_coverage", {}).get("last"), errors="coerce"
            )
            requested_start = pd.to_datetime(window.get("start_date"), errors="coerce")
            if pd.notna(source_last) and pd.notna(requested_start) and source_last < requested_start:
                fallback = self._latest_available_alert_summary(
                    source_frame,
                    date_col=date_col,
                    unit_col=unit_col,
                    system_col=system_col,
                    subsystem_col=subsystem_col,
                    component_col=component_col,
                    trigger_col=trigger_col,
                    trigger_var_col=trigger_var_col,
                    alert_id_col=alert_id_col,
                    days=int(window.get("days") or days),
                    unit_id=unit_id,
                    filters=filters,
                    limit=limit,
                )
                if fallback.get("total", 0) > 0:
                    summary["latest_available_window"] = fallback
        summary["note"] = (
            "records es una muestra ordenada de mas reciente a mas antigua; "
            "usa total y las distribuciones para conteos y rankings. "
            "trigger_var_label (y by_trigger_var_labels) trae el nombre en espanol "
            "de cada senal disparadora: usalo en la respuesta al usuario en vez del "
            "codigo tecnico de Trigger_Var. "
            "Para el valor medido de la senal que disparo una alerta llama a "
            "query_alert_detail pasando unit_id y, si la conoces, la variable de "
            "Trigger_Var como trigger. El identificador de union con el detalle es "
            "TelemetryID y solo es unico dentro de un mismo equipo, por lo que unit_id "
            "es obligatorio para no mezclar equipos."
        )
        return json.dumps(summary, ensure_ascii=False, default=str)

    def _latest_available_alert_summary(
        self,
        frame: pd.DataFrame,
        *,
        date_col: str,
        unit_col: str | None,
        system_col: str | None,
        subsystem_col: str | None,
        component_col: str | None,
        trigger_col: str | None,
        trigger_var_col: str | None,
        alert_id_col: str | None,
        days: int,
        unit_id: str,
        filters: tuple[tuple[str, str, str | None], ...],
        limit: int,
    ) -> dict[str, Any]:
        source_dates = pd.to_datetime(frame[date_col], errors="coerce", utc=True).dt.tz_localize(None)
        valid_dates = source_dates.dropna()
        if valid_dates.empty:
            return {}
        latest_end = valid_dates.max().normalize()
        latest_start = latest_end + pd.Timedelta(days=1) - pd.Timedelta(
            days=self._clamp(days, 1, 3650)
        )
        latest, latest_dates, latest_window = self.filter_date_window(
            frame,
            date_col,
            start_date=latest_start.date().isoformat(),
            end_date=latest_end.date().isoformat(),
        )
        if unit_id and unit_col:
            latest = self._filter_unit(latest, unit_col, unit_id)
        for _, value, column in filters:
            if value and column:
                latest = self._filter_contains(latest, column, value)
        if date_col:
            latest = latest.sort_values(date_col, ascending=False)

        latest_window["mode"] = "latest_available"
        payload: dict[str, Any] = {
            "total": int(len(latest)),
            "window": latest_window,
        }
        for label, column in (
            ("by_unit", unit_col),
            ("by_system", system_col),
            ("by_subsystem", subsystem_col),
            ("by_component", component_col),
            ("by_trigger_type", trigger_col),
            ("by_trigger_var", trigger_var_col),
            ("by_source_type", self._resolve_column(latest, ("SourceType", "source_type"))),
        ):
            if column:
                payload[label] = self._distribution(latest, column)
        if trigger_var_col and payload.get("by_trigger_var"):
            payload["by_trigger_var_labels"] = {
                code: self._translate_signal_list(code) or code
                for code in payload["by_trigger_var"]
            }
        if date_col and latest_dates is not None and not latest.empty:
            aligned = latest_dates.loc[latest.index].dropna()
            if not aligned.empty:
                payload["by_month"] = {
                    str(key): int(value)
                    for key, value in aligned.dt.to_period("M").astype(str).value_counts().sort_index().items()
                }
        record_columns = [
            alert_id_col,
            self._resolve_column(latest, ("TelemetryID", "telemetry_id")),
            date_col,
            unit_col,
            system_col,
            subsystem_col,
            component_col,
            trigger_col,
            trigger_var_col,
            self._resolve_column(latest, ("mensaje_ia", "Description", "Descripcion")),
        ]
        payload["records"] = self._records(
            latest, [value for value in record_columns if value], self._clamp(limit, 1, 50)
        )
        if trigger_var_col:
            for record in payload["records"]:
                record["trigger_var_label"] = self._translate_signal_list(
                    record.get(trigger_var_col)
                )
        return payload

    def query_maintenance(
        self,
        client: str,
        unit_id: str = "",
        days: int = 60,
        system: str = "",
        component: str = "",
        action_type: str = "",
        start_date: str = "",
        end_date: str = "",
        limit: int = 20,
    ) -> str:
        frame = self.load("maintenance_actions", client)
        date_col = self._resolve_column(frame, ("change_date", "event_ts", "Timestamp"))
        unit_col = self._resolve_column(frame, ("machine_code", "machine_id", "UnitId"))
        system_col = self._resolve_column(frame, ("action_system_name", "job_system_name"))
        component_col = self._resolve_column(frame, ("component_names", "componentName"))
        action_col = self._resolve_column(frame, ("action_type_name", "action_type"))
        frame, _, window = self.filter_date_window(
            frame,
            date_col,
            days=days,
            start_date=start_date,
            end_date=end_date,
        )
        windowed = frame
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        filters = (
            ("system", system, system_col),
            ("component", component, component_col),
            ("action_type", action_type, action_col),
        )
        for _, value, column in filters:
            if value and column:
                frame = self._filter_contains(frame, column, value)
        if date_col:
            frame = frame.sort_values(date_col, ascending=False)
        columns = [
            date_col,
            unit_col,
            action_col,
            system_col,
            component_col,
            self._resolve_column(frame, ("action_detail_clean", "record_original_text")),
        ]
        payload: dict[str, Any] = {
            "total": int(len(frame)),
            "window": window,
            "by_unit": self._distribution(frame, unit_col),
            "by_system": self._distribution(frame, system_col),
            "by_component": self._distribution(frame, component_col),
            "by_action_type": self._distribution(frame, action_col),
            "records": self._records(
                frame, [value for value in columns if value], self._clamp(limit, 1, 50)
            ),
        }
        if frame.empty:
            payload["filter_hints"] = self._filter_hints(
                windowed,
                [(name, value, column) for name, value, column in filters if value and column]
                + ([("unit_id", unit_id, unit_col)] if unit_id and unit_col else []),
            )
        return json.dumps(payload, ensure_ascii=False, default=str)

    def query_oil_status(self, client: str, unit_id: str = "", limit: int = 20) -> str:
        """Machine-level oil aggregate: one row per unit, never one sample.

        `overall_status` here is computed upstream by weighting the unit's components, so it
        is not the result of any single sample and must not be presented as one. When the
        source publishes `component_details`, the contributing components and their weights
        travel with the row; nothing is recomputed or re-weighted here.
        """
        frame = self.load("oil_machine_status", client)
        unit_col = self._resolve_column(frame, ("unit_id", "unitId", "UnitId"))
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        priority_col = self._resolve_column(frame, ("priority_score", "machine_score"))
        status_col = self._resolve_column(frame, ("overall_status", "report_status"))
        if priority_col:
            frame = frame.sort_values(priority_col, ascending=False)
        columns = [
            unit_col,
            self._resolve_column(frame, ("latest_sample_date",)),
            status_col,
            self._resolve_column(frame, ("machine_score",)),
            priority_col,
            self._resolve_column(frame, ("components_alerta",)),
            self._resolve_column(frame, ("components_anormal",)),
            self._resolve_column(frame, ("machine_ai_recommendation",)),
        ]
        resolved_limit = self._clamp(limit, 1, 50)
        payload: dict[str, Any] = {
            "total_units": int(len(frame)),
            "level": LEVEL_MACHINE,
            "aggregation": (
                "Estado agregado de equipo, calculado aguas arriba ponderando sus "
                "componentes. No es una muestra ni el estado de un componente."
            ),
            "by_status": self._distribution(frame, status_col, top=12),
            "records": self._records(
                frame, [value for value in columns if value], resolved_limit
            ),
            "note": (
                "Una fila por equipo con su ESTADO AGREGADO de aceite. latest_sample_date es "
                "la fecha de la muestra mas reciente que alimenta ese agregado, no un "
                "resultado de muestra. Para la condicion de un componente o los ensayos "
                "fuera de limite usa query_oil_components; no atribuyas este agregado a un "
                "componente en particular."
            ),
        }
        date_col = self._resolve_column(frame, ("latest_sample_date",))
        payload["scope_detail"] = sample_scope_payload(
            frame, scope="machine_aggregate", level=LEVEL_MACHINE, date_col=date_col
        )
        details_col = self._resolve_column(frame, ("component_details",))
        if details_col:
            # Only what the source published: which components were weighed into the
            # aggregate and with what weight. An explanation may attribute the machine status
            # to these and to nothing else.
            contributors = frame[details_col].head(resolved_limit).tolist()
            for record, raw in zip(payload["records"], contributors):
                record.pop(details_col, None)
                summarized = self._contributing_components(raw)
                if summarized:
                    record["contributing_components"] = summarized
        if date_col and not frame.empty:
            sample_dates = pd.to_datetime(frame[date_col], errors="coerce").dropna()
            if not sample_dates.empty:
                payload["sample_window"] = {
                    "oldest": sample_dates.min().isoformat(),
                    "newest": sample_dates.max().isoformat(),
                }
        return json.dumps(payload, ensure_ascii=False, default=str)

    @staticmethod
    def _contributing_components(raw: Any, top: int = 8) -> list[dict[str, Any]] | None:
        """Components the upstream aggregate weighed, with their published weight.

        Reproduced, never recomputed: the weights belong to the process that writes
        `machine_status.parquet`. Rows without a usable structure are dropped rather than
        guessed at, so an explanation cannot attribute the machine status to a component the
        source did not name.
        """
        if raw is None or (isinstance(raw, float) and pd.isna(raw)):
            return None
        items = raw
        if isinstance(items, str):
            try:
                items = json.loads(items)
            except json.JSONDecodeError:
                return None
        if isinstance(items, np.ndarray):
            items = items.tolist()
        if not isinstance(items, (list, tuple)):
            return None
        summarized: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            entry = {
                key: item.get(key)
                for key in ("component", "status", "severity_score", "weight", "sample_date")
                if item.get(key) is not None
            }
            if entry:
                summarized.append(entry)
        if not summarized:
            return None
        # Heaviest contributors first; ties keep source order so the list is reproducible.
        summarized.sort(
            key=lambda entry: (
                -float(entry.get("weight") or 0.0),
                -float(entry.get("severity_score") or 0.0),
            )
        )
        return summarized[:top]

    def query_telemetry_health(
        self,
        client: str,
        unit_id: str = "",
        latest_only: bool = True,
        limit: int = 20,
    ) -> str:
        """Return telemetry machine health, by default only the latest evaluated week."""
        frame = self.load("telemetry_machine_status", client)
        unit_col = self._resolve_column(frame, ("unit_id", "unitId", "UnitId"))
        week_col = self._resolve_column(frame, ("evaluation_week",))
        year_col = self._resolve_column(frame, ("evaluation_year",))
        status_col = self._resolve_column(frame, ("overall_status", "component_status"))
        priority_col = self._resolve_column(frame, ("priority_score", "machine_score"))
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)

        evaluated: dict[str, Any] = {}
        if latest_only and unit_col and week_col:
            order = [column for column in (year_col, week_col) if column]
            ranked = frame.copy()
            for column in order:
                ranked[column] = pd.to_numeric(ranked[column], errors="coerce")
            ranked = ranked.sort_values(order, ascending=True)
            frame = ranked.groupby(unit_col, dropna=False).tail(1).copy()
            if not frame.empty:
                evaluated = {
                    "latest_year": self._scalar(frame[year_col].max()) if year_col else None,
                    "latest_week": self._scalar(frame[week_col].max()) if week_col else None,
                    "weeks_present": sorted(
                        {self._scalar(value) for value in frame[week_col].dropna().unique()}
                    )[:12],
                }
        if priority_col:
            frame = frame.sort_values(priority_col, ascending=False)

        columns = [
            unit_col,
            week_col,
            year_col,
            status_col,
            self._resolve_column(frame, ("machine_score",)),
            priority_col,
            self._resolve_column(frame, ("components_alerta",)),
            self._resolve_column(frame, ("components_anormal",)),
            self._resolve_column(frame, ("components_insufficient",)),
        ]
        return json.dumps(
            {
                "total_rows": int(len(frame)),
                "scope": "ultima semana evaluada por equipo" if latest_only else "historico completo",
                "evaluation": evaluated,
                "by_status": self._distribution(frame, status_col, top=12),
                "records": self._records(
                    frame, [value for value in columns if value], self._clamp(limit, 1, 50)
                ),
                "note": (
                    "components_anormal y components_alerta son conteos. Para saber QUE "
                    "componente y QUE senal lo dispara usa query_telemetry_components."
                ),
            },
            ensure_ascii=False,
            default=str,
        )

    @staticmethod
    def _scalar(value: Any) -> Any:
        """Convert a numpy/pandas scalar into a JSON-friendly Python value."""
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        if hasattr(value, "item"):
            try:
                return value.item()
            except (AttributeError, ValueError):
                return str(value)
        return value

    def query_telemetry_components(
        self,
        client: str,
        unit_id: str = "",
        component: str = "",
        status: str = "",
        latest_only: bool = True,
        limit: int = 25,
    ) -> str:
        """Component-level telemetry condition including the signals that triggered it."""
        frame = self.load("telemetry_classified", client)
        unit_col = self._resolve_column(frame, ("unit_id", "unitId", "UnitId"))
        component_col = self._resolve_column(frame, ("component", "componentName"))
        status_col = self._resolve_column(frame, ("component_status", "overall_status"))
        week_col = self._resolve_column(frame, ("evaluation_week",))
        year_col = self._resolve_column(frame, ("evaluation_year",))

        if latest_only and unit_col and component_col and week_col:
            ranked = frame.copy()
            order = [column for column in (year_col, week_col) if column]
            for column in order:
                ranked[column] = pd.to_numeric(ranked[column], errors="coerce")
            frame = (
                ranked.sort_values(order, ascending=True)
                .groupby([unit_col, component_col], dropna=False)
                .tail(1)
                .copy()
            )
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        for value, column in ((component, component_col), (status, status_col)):
            if value and column:
                frame = self._filter_contains(frame, column, value)

        severity = {"Anormal": 0, "Alerta": 1, "Insuficiente": 2, "Normal": 3}
        if status_col and not frame.empty:
            frame = frame.assign(
                __severity=frame[status_col].map(lambda value: severity.get(str(value), 4))
            ).sort_values("__severity")
        triggering_signals_col = self._resolve_column(frame, ("triggering_signals",))
        columns = [
            unit_col,
            component_col,
            status_col,
            self._resolve_column(frame, ("component_score",)),
            self._resolve_column(frame, ("criticality",)),
            triggering_signals_col,
            self._resolve_column(frame, ("signal_coverage",)),
            week_col,
            year_col,
        ]
        payload: dict[str, Any] = {
            "total_rows": int(len(frame)),
            "scope": "ultima semana evaluada por equipo y componente" if latest_only else "historico",
            "by_status": self._distribution(frame, status_col, top=12),
            "by_component": self._distribution(frame, component_col, top=15),
            "records": self._records(
                frame, [value for value in columns if value], self._clamp(limit, 1, 60)
            ),
            "note": (
                "triggering_signals nombra, ya traducidas al espanol, las senales que "
                "llevaron el componente a ese estado; no es una lectura instantanea del "
                "sensor."
            ),
        }
        if triggering_signals_col:
            # Purely informational (never used as a filter value elsewhere), so it is
            # safe to translate in place rather than adding a sibling field.
            for record in payload["records"]:
                record[triggering_signals_col] = self._translate_signal_list(
                    record.get(triggering_signals_col)
                )
        if status_col and component_col and unit_col and not frame.empty:
            flagged = frame[frame[status_col].astype(str).isin(("Anormal", "Alerta"))]
            payload["flagged_units"] = (
                self._distribution(flagged, unit_col, top=15) if not flagged.empty else {}
            )
        return json.dumps(payload, ensure_ascii=False, default=str)

    def query_oil_components(
        self,
        client: str,
        unit_id: str = "",
        component: str = "",
        status: str = "",
        latest_only: bool = True,
        limit: int = 25,
        start_date: str = "",
        end_date: str = "",
    ) -> str:
        """Component-level oil condition with breached essays and severity.

        `latest_only` is the *current condition* scope: one sample per (unit, component),
        the newest one, with no implicit date window - a component sampled eight months ago
        still has a current condition, and windowing it away answered "no data" for a
        component that simply is not sampled often.

        A `start_date`/`end_date` pair is honoured in both scopes and they mean different
        things: with `latest_only` it is "the newest sample *within* that period", without it
        "every sample *of* that period". The resolved scope travels in the payload so the
        answer can state which one it used.
        """
        frame = self.load("oil_classified", client)
        unit_col = self._resolve_column(frame, ("unitId", "unit_id", "UnitId"))
        component_col = self._resolve_column(frame, ("componentName", "component"))
        normalized_col = self._resolve_column(frame, ("componentNameNormalized",))
        status_col = self._resolve_column(frame, ("report_status", "overall_status"))
        date_col = self._resolve_column(frame, SAMPLE_DATE_COLUMNS)
        sample_id_col = self._resolve_column(frame, SAMPLE_ID_COLUMNS)

        if date_col:
            frame[date_col] = pd.to_datetime(frame[date_col], errors="coerce")
        period: dict[str, Any] = {}
        if (start_date or end_date) and date_col:
            frame, _, period = self.filter_date_window(
                frame, date_col, start_date=start_date, end_date=end_date
            )
        # Ordered on purpose: the newest sample is chosen *before* condition, severity or
        # anomaly are filtered. Filtering first would let an old abnormal sample outrank the
        # recent normal one that actually describes the component today.
        if latest_only:
            frame = latest_sample_per_component(
                frame,
                unit_col=unit_col,
                component_col=normalized_col or component_col,
                date_col=date_col,
                sample_id_col=sample_id_col,
            )
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        selected_rows = int(len(frame))
        for value, column in (
            (component, normalized_col or component_col),
            (status, status_col),
        ):
            if value and column:
                frame = self._filter_contains(frame, column, value)

        severity = {"Anormal": 0, "Alerta": 1, "Normal": 2}
        if status_col and not frame.empty:
            frame = frame.assign(
                __severity=frame[status_col].map(lambda value: severity.get(str(value), 3))
            ).sort_values(["__severity", date_col] if date_col else ["__severity"])
        columns = [
            unit_col,
            # The sample id makes the answer auditable: it is the key a user can look up in
            # the lab report, and it is what tells two same-day samples apart.
            sample_id_col,
            component_col,
            normalized_col,
            status_col,
            date_col,
            self._resolve_column(frame, ("severity_score",)),
            self._resolve_column(frame, ("breached_essays",)),
            self._resolve_column(frame, ("anomalyType",)),
            self._resolve_column(frame, ("oilHourRange",)),
            # Which calibration the classification compared against, so a reference can be
            # traced instead of assumed. See `describe_oil_limit_sources`.
            self._resolve_column(frame, ("limit_source",)),
            self._resolve_column(frame, ("limit_source_inferior",)),
            self._resolve_column(frame, ("daysSincePrevious",)),
            self._resolve_column(frame, ("ai_recommendation",)),
        ]
        # Three scopes, named identically here and in the charts: the current condition, the
        # newest sample inside a requested period, and the history of that period.
        if latest_only:
            scope = SCOPE_LATEST_IN_PERIOD if period else SCOPE_LATEST
        else:
            scope = SCOPE_HISTORY
        payload: dict[str, Any] = {
            "total_rows": int(len(frame)),
            "scope": scope,
            "scope_detail": sample_scope_payload(
                frame, scope=scope, level=LEVEL_COMPONENT, date_col=date_col
            ),
            "by_status": self._distribution(frame, status_col, top=12),
            "by_component": self._distribution(frame, normalized_col or component_col, top=15),
            "records": self._records(
                frame, [value for value in columns if value], self._clamp(limit, 1, 60)
            ),
            "note": (
                "Una fila es una muestra de un componente, no el estado del equipo: para el "
                "agregado de la maquina usa query_oil_status y no atribuyas su resultado a "
                "esta muestra. breached_essays lista los ensayos fuera de limite de esa "
                "muestra, con su valor y umbral; classifies indica si pesa en la "
                "clasificacion del estado. limit_source nombra la calibracion aplicada. "
                "ai_recommendation es una recomendacion automatica, no trabajo ejecutado."
            ),
        }
        if period:
            payload["requested_period"] = period
        essays_col = self._resolve_column(frame, ("breached_essays",))
        if essays_col:
            source = frame[essays_col].head(self._clamp(limit, 1, 60)).tolist()
            for record, raw in zip(payload["records"], source):
                record[essays_col] = self._compact_breached_essays(raw)
        if date_col and not frame.empty:
            valid = frame[date_col].dropna()
            if not valid.empty:
                payload["sample_window"] = {
                    "oldest": valid.min().isoformat(),
                    "newest": valid.max().isoformat(),
                }
        if frame.empty:
            # "No sample matched" and "this component has no data" read the same in an empty
            # records list, and the difference is what the user asked about. Naming what the
            # scope did contain lets the answer say which one happened.
            payload["filter_hints"] = self._oil_component_hints(
                client,
                unit_id=unit_id,
                component=component,
                status=status,
                selected_rows=selected_rows,
            )
        return json.dumps(payload, ensure_ascii=False, default=str)

    def _oil_component_hints(
        self,
        client: str,
        *,
        unit_id: str,
        component: str,
        status: str,
        selected_rows: int,
    ) -> dict[str, Any]:
        """What the requested scope did contain, so an empty result can be explained."""
        available = self.load("oil_classified", client)
        unit_col = self._resolve_column(available, ("unitId", "unit_id", "UnitId"))
        component_col = self._resolve_column(
            available, ("componentNameNormalized", "componentName")
        )
        status_col = self._resolve_column(available, ("report_status", "overall_status"))
        if unit_id and unit_col:
            available = self._filter_unit(available, unit_col, unit_id)
        hints: dict[str, Any] = {
            "rows_before_component_and_status_filters": selected_rows,
            "available_components": list(self._distribution(available, component_col, top=25)),
            "available_statuses": list(self._distribution(available, status_col, top=12)),
        }
        if unit_id and available.empty:
            hints["detail"] = (
                f"El equipo {unit_id} no tiene muestras de aceite en la fuente. Informalo "
                "como falta de datos, no como condicion normal."
            )
        elif component:
            hints["detail"] = (
                f"Ningun componente coincide con {component!r} en ese alcance. Revisa "
                "available_components: el nombre puede diferir o ese componente puede no "
                "tener muestras. Sin datos no equivale a condicion normal."
            )
        elif status:
            hints["detail"] = (
                f"Ninguna muestra del alcance quedo en estado {status!r}. Eso significa que "
                "no hay componentes en esa condicion, no que falten datos."
            )
        else:
            hints["detail"] = (
                "El alcance solicitado no contiene muestras. Informa falta de datos y no la "
                "sustituyas por otra fuente."
            )
        return hints

    def query_alert_detail(
        self,
        client: str,
        alert_id: str = "",
        unit_id: str = "",
        trigger: str = "",
        limit: int = 10,
    ) -> str:
        """Measured value and applicable limit for the signal that raised an alert."""
        names = self.alerts_detail_columns(client)
        alert_col = self._resolve_name(names, ("AlertID", "alert_id"))
        unit_col = self._resolve_name(names, ("Unit", "UnitId", "unit_id"))
        trigger_col = self._resolve_name(names, ("Trigger", "trigger"))
        time_col = self._resolve_name(names, ("TimeStart", "Alert_TimeStart", "Fecha"))
        state_col = self._resolve_name(names, ("State",))

        if not (alert_id or unit_id or trigger):
            raise CampbellDataError(
                "query_alert_detail requiere alert_id, unit_id o trigger"
            )

        def narrow(index: pd.DataFrame) -> pd.DataFrame:
            # The same three filters, run on the index: only the weeks that can hold a match
            # are read. A filter whose column the index lacks is skipped (a wider selection).
            if unit_id and unit_col in index.columns:
                index = self._filter_unit(index, unit_col, unit_id)
            if alert_id and alert_col in index.columns:
                resolved = self._normalize_alert_id(alert_id)
                index = index[index[alert_col].astype(str).str.casefold() == resolved.casefold()]
            if trigger and trigger_col in index.columns:
                index = self._filter_contains(index, trigger_col, trigger)
            return index

        frame = self.alerts_detail_rows(client, narrow)
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        if alert_id and alert_col:
            # The alerts source exposes FusionID ("F-63-1783624380") while the detail table
            # keys on the numeric telemetry id, and that id repeats across units.
            resolved = self._normalize_alert_id(alert_id)
            frame = frame[frame[alert_col].astype(str).str.casefold() == resolved.casefold()]
        if trigger and trigger_col:
            frame = self._filter_contains(frame, trigger_col, trigger)
        if frame.empty:
            available = self._telemetry_vocabulary_frame(client)
            if unit_id and unit_col:
                available = self._filter_unit(available, unit_col, unit_id)
            available_triggers = list(self._distribution(available, trigger_col, top=15))
            return json.dumps(
                {
                    "alerts_matched": 0,
                    "records": [],
                    "filter_hints": {
                        "detail": (
                            "Sin filas de detalle para ese filtro. El identificador de union "
                            "es TelemetryID (no FusionID) y solo es unico dentro de un equipo. "
                            "Reintenta con unit_id mas el nombre exacto de la senal. "
                            "available_triggers_labels trae el nombre en espanol de cada "
                            "codigo listado en available_triggers."
                        ),
                        "available_triggers": available_triggers,
                        "available_triggers_labels": {
                            code: self._translate_signal_list(code) or code
                            for code in available_triggers
                        },
                    },
                },
                ensure_ascii=False,
            )
        if time_col:
            frame[time_col] = pd.to_datetime(frame[time_col], errors="coerce")

        # The wide detail table is a per-sample time series; summarize one row per alert
        # so the analyst reports a peak against its limit instead of raw sample noise.
        # Unit is part of the key because AlertID is only unique within a unit.
        group_keys = [column for column in (unit_col, alert_col, trigger_col) if column]
        if not group_keys:
            raise CampbellDataError("El detalle de alertas no expone AlertID ni Trigger")

        rows: list[dict[str, Any]] = []
        grouped = frame.groupby(group_keys, dropna=False, sort=False)
        for keys, chunk in grouped:
            keys = keys if isinstance(keys, tuple) else (keys,)
            mapping = dict(zip(group_keys, keys))
            signal = str(mapping.get(trigger_col, "")) if trigger_col else ""
            value_col = f"{signal}_Value" if signal else None

            record: dict[str, Any] = {
                "alert_id": self._scalar(mapping.get(alert_col)) if alert_col else None,
                "unit_id": (
                    self._scalar(chunk[unit_col].dropna().iloc[0])
                    if unit_col and not chunk[unit_col].dropna().empty
                    else None
                ),
                "trigger": signal or None,
                "trigger_label": self._translate_signal_list(signal),
                "samples": int(len(chunk)),
            }
            if time_col:
                valid = chunk[time_col].dropna()
                record["start"] = valid.min().isoformat() if not valid.empty else None
                record["end"] = valid.max().isoformat() if not valid.empty else None
            if state_col:
                record["machine_states"] = self._distribution(chunk, state_col, top=4)

            if value_col and value_col in chunk.columns:
                values = pd.to_numeric(chunk[value_col], errors="coerce")
                valid = values.notna()
                if valid.any():
                    peak_index = values.idxmax()
                    record.update(
                        {
                            "peak_value": round(float(values.max()), 3),
                            "min_value": round(float(values.min()), 3),
                            "mean_value": round(float(values.mean()), 3),
                        }
                    )
                    if state_col:
                        record["state_at_peak"] = self._scalar(
                            chunk.loc[peak_index, state_col]
                        )
                    # The threshold is state-dependent (a machine at idle has a lower
                    # ceiling than one operating), so each sample is compared against
                    # its own limit. Collapsing the column to its maximum reported zero
                    # exceedances for alerts that did breach their idle limit.
                    for suffix, key, comparison in (
                        ("_Upper_Limit", "upper", "above"),
                        ("_Lower_Limit", "lower", "below"),
                    ):
                        column = f"{signal}{suffix}" if signal else None
                        if not column or column not in chunk.columns:
                            continue
                        limits = pd.to_numeric(chunk[column], errors="coerce")
                        if limits.notna().sum() == 0:
                            continue
                        breaches = (
                            (values > limits) if comparison == "above" else (values < limits)
                        )
                        breaches = breaches & valid & limits.notna()
                        distinct = sorted(
                            {round(float(value), 3) for value in limits.dropna().unique()}
                        )
                        record[f"{key}_limit_at_peak"] = (
                            round(float(limits.loc[peak_index]), 3)
                            if pd.notna(limits.loc[peak_index])
                            else None
                        )
                        record[f"{key}_limit_values"] = distinct
                        record[f"samples_{comparison}_limit"] = int(breaches.sum())
                        if breaches.any():
                            worst = values[breaches]
                            margin = (values - limits)[breaches]
                            record[f"worst_{comparison}_value"] = round(
                                float(worst.max() if comparison == "above" else worst.min()),
                                3,
                            )
                            record[f"max_{comparison}_exceedance"] = round(
                                float(margin.max() if comparison == "above" else -margin.min()),
                                3,
                            )
            rows.append(record)

        rows.sort(key=lambda item: str(item.get("end") or ""), reverse=True)
        by_trigger = self._distribution(frame, trigger_col)
        payload = {
            "alerts_matched": len(rows),
            "detail_rows_scanned": int(len(frame)),
            "by_trigger": by_trigger,
            "by_trigger_labels": {
                code: self._translate_signal_list(code) or code for code in by_trigger
            },
            "records": rows[: self._clamp(limit, 1, 30)],
            "note": (
                "Una fila por alerta y senal. peak_value es la lectura maxima registrada. "
                "trigger_label (y by_trigger_labels) trae el nombre en espanol de la senal: "
                "usalo en la respuesta al usuario en vez del codigo tecnico de trigger. "
                "El umbral depende del estado de maquina: upper_limit_values lista los "
                "umbrales aplicados durante la alerta y upper_limit_at_peak el vigente en "
                "el pico. samples_above_limit compara cada muestra contra SU propio "
                "umbral, asi que puede ser mayor que cero aunque el pico no supere el "
                "umbral mas alto. Si el umbral viene vacio, no lo inventes, y no afirmes "
                "unidades de medida que la fuente no declara."
            ),
        }
        return json.dumps(payload, ensure_ascii=False, default=str)

    # Operating context rather than monitored signals; the dashboard omits them too.
    _CONTEXT_SIGNALS = ("GroundSpd", "EngLoad", "Payload")

    def alert_signal_series(
        self,
        client: str,
        alert_id: str = "",
        unit_id: str = "",
        signals: tuple[str, ...] = (),
        max_signals: int = 4,
    ) -> dict[str, Any]:
        """Per-signal time series of one alert, with the limits the source publishes.

        The wide detail table samples every sensor during an alert, so plotting all of
        them yields a dozen unreadable panels. The triggering signal is the default and
        the caller may name more; `signals_available` lists what actually has values so
        the choice is informed rather than guessed.
        """
        names = self.alerts_detail_columns(client)
        alert_col = self._resolve_name(names, ("AlertID", "alert_id"))
        unit_col = self._resolve_name(names, ("Unit", "UnitId", "unit_id"))
        trigger_col = self._resolve_name(names, ("Trigger", "trigger"))
        time_col = self._resolve_name(names, ("TimeStart", "Alert_TimeStart", "Fecha"))
        if not (alert_col and time_col):
            raise CampbellDataError(
                "El detalle de alertas no expone AlertID ni una marca de tiempo"
            )
        if not (alert_id and alert_col) and not unit_id:
            raise CampbellDataError(
                "alert_signal_series requiere alert_id o unit_id"
            )

        def narrow(index: pd.DataFrame) -> pd.DataFrame:
            if unit_id and unit_col in index.columns:
                index = self._filter_unit(index, unit_col, unit_id)
            if alert_id and alert_col in index.columns:
                resolved = self._normalize_alert_id(alert_id)
                index = index[index[alert_col].astype(str).str.casefold() == resolved.casefold()]
            return index

        frame = self.alerts_detail_rows(client, narrow)
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        if alert_id and alert_col:
            resolved = self._normalize_alert_id(alert_id)
            frame = frame[frame[alert_col].astype(str).str.casefold() == resolved.casefold()]
        if frame.empty:
            raise CampbellDataError(
                "Sin filas de detalle para esa alerta o equipo"
            )

        # Without an explicit alert, use the most recent one for that unit.
        frame[time_col] = pd.to_datetime(frame[time_col], errors="coerce")
        if not alert_id and alert_col:
            latest_alert = (
                frame.sort_values(time_col).iloc[-1][alert_col]
            )
            frame = frame[frame[alert_col] == latest_alert]
        frame = frame.sort_values(time_col)

        catalogued = [
            str(column)[: -len("_Value")]
            for column in frame.columns
            if str(column).endswith("_Value")
        ]
        # Only signals with captured values can be plotted; a column that carries
        # limits but no readings would render an empty panel.
        with_values = [
            signal
            for signal in catalogued
            if frame[f"{signal}_Value"].notna().any()
        ]
        with_limits = [
            signal
            for signal in with_values
            if any(
                f"{signal}{suffix}" in frame.columns
                and frame[f"{signal}{suffix}"].notna().any()
                for suffix in ("_Upper_Limit", "_Lower_Limit")
            )
        ]
        trigger = ""
        if trigger_col and not frame[trigger_col].dropna().empty:
            trigger = str(frame[trigger_col].dropna().iloc[0])

        # Signal codes are fixed identifiers, so resolve them ignoring case and
        # accents: a transcription slip like "engcooltemp" should not abort the chart,
        # while a genuinely unknown signal still fails below.
        by_folded = {self._fold(signal): signal for signal in with_values}
        requested = [str(item).strip() for item in signals if str(item).strip()]
        resolved = [(item, by_folded.get(self._fold(item))) for item in requested]
        unknown = [item for item, match in resolved if match is None]
        selected = [match for _, match in resolved if match is not None]
        if requested and not selected:
            # Falling back to the trigger here would plot a different signal than the
            # one asked for, and the answer would describe the wrong series.
            raise CampbellDataError(
                f"Ninguna de las senales solicitadas ({', '.join(requested)}) tiene "
                f"valores capturados en esta alerta. Disponibles: "
                f"{', '.join(with_values)}"
            )
        if not selected:
            selected = [trigger] if trigger in with_values else []
        if not selected:
            selected = [
                signal for signal in with_limits if signal not in self._CONTEXT_SIGNALS
            ][:1] or with_values[:1]
        selected = list(dict.fromkeys(selected))[: max(1, min(int(max_signals), 6))]

        # Operating state per sample, so a chart can colour the line by it instead of asking
        # the reader to hold the load context in their head.
        states = state_series(frame)

        panels: list[dict[str, Any]] = []
        for signal in selected:
            values = pd.to_numeric(frame[f"{signal}_Value"], errors="coerce")
            mask = values.notna()
            if not mask.any():
                continue

            def limit(suffix: str) -> list[float] | None:
                column = f"{signal}{suffix}"
                if column not in frame.columns:
                    return None
                series = pd.to_numeric(frame.loc[mask, column], errors="coerce")
                if series.notna().sum() == 0:
                    return None
                # Returned as a series, one value per sample, because a limit is not always a
                # constant: `EngOilPres_Lower_Limit` is a function of engine speed and moves on
                # every alert that carries it. Gaps are filled from the neighbouring samples,
                # which arrive sparse, but the variation itself is preserved.
                return [float(value) for value in series.ffill().bfill()]

            panels.append(
                {
                    "signal": signal,
                    "times": [stamp.isoformat() for stamp in frame.loc[mask, time_col]],
                    "values": [float(value) for value in values[mask]],
                    # Operating state per sample. The reading alone does not say whether the
                    # machine was working: the same temperature means different things under
                    # load and at idle, and the evidence records which it was.
                    "states": [str(state) for state in states[mask]],
                    "upper": limit("_Upper_Limit"),
                    "lower": limit("_Lower_Limit"),
                }
            )

        # The instant the alert fired, so a chart can mark it. The sampling window extends
        # past it, and without the mark the reader cannot tell what led to the alert from
        # what merely followed it.
        alert_time = ""
        if "Alert_TimeStart" in frame.columns:
            stamps = pd.to_datetime(frame["Alert_TimeStart"], errors="coerce").dropna()
            if not stamps.empty:
                alert_time = stamps.iloc[0].isoformat()

        return {
            "alert_time": alert_time,
            "alert_id": self._scalar(frame[alert_col].iloc[0]) if alert_col else None,
            "unit_id": (
                self._scalar(frame[unit_col].dropna().iloc[0])
                if unit_col and not frame[unit_col].dropna().empty
                else None
            ),
            "trigger": trigger or None,
            "samples": int(len(frame)),
            "window": {
                "start": frame[time_col].min().isoformat(),
                "end": frame[time_col].max().isoformat(),
            },
            "signals_selected": selected,
            "signals_available": with_values,
            "signals_with_limits": with_limits,
            "signals_unknown": unknown,
            "panels": panels,
        }

    def query_alert_signals(
        self, client: str, alert_id: str = "", unit_id: str = ""
    ) -> str:
        """Which signals of an alert have captured values, and which have limits."""
        payload = self.alert_signal_series(client, alert_id=alert_id, unit_id=unit_id)
        summary = {
            key: payload[key]
            for key in (
                "alert_id",
                "unit_id",
                "trigger",
                "samples",
                "window",
                "signals_available",
                "signals_with_limits",
            )
        }
        summary["trigger_label"] = self._translate_signal_list(payload.get("trigger"))
        # Parallel Spanish labels, same order as signals_available/signals_with_limits.
        # Codes stay as-is: they are still needed verbatim as the signal= argument to
        # alert_signal_series/render_dashboard_chart.
        summary["signals_available_labels"] = [
            self._translate_signal_list(code) or code for code in payload["signals_available"]
        ]
        summary["signals_with_limits_labels"] = [
            self._translate_signal_list(code) or code for code in payload["signals_with_limits"]
        ]
        summary["note"] = (
            "signals_available son las senales con valores capturados en esta alerta; "
            "sus nombres en espanol estan en signals_available_labels (mismo orden) y "
            "trigger_label traduce trigger. Usa los nombres en espanol al responder al "
            "usuario y los codigos solo como argumentos de otras herramientas. "
            "Para graficarlas usa render_dashboard_chart(alert_sensor_trend) indicando "
            "unit_id, alert_id y opcionalmente signal. GroundSpd, EngLoad y Payload son "
            "contexto de operacion, no senales monitoreadas."
        )
        return json.dumps(summary, ensure_ascii=False, default=str)

    # Columns that are operating context or position, not monitored signals.
    _TELEMETRY_WIDE_EXCLUDED = {
        "Unit", "Fecha", "Estado", "EstadoMaquina", "EstadoCarga",
        "GPSLat", "GPSLon", "GPSElevation",
    }

    def _telemetry_wide_paths(self, client: str) -> list[Path]:
        """Weekly telemetry files, one per ISO-ish week, unregistered in DATASETS
        because they are a partitioned directory rather than a single file."""
        normalized = normalize_client_id(client)
        directory = (
            self.data_root / "telemetry" / "silver" / normalized / "Telemetry_Wide_With_States"
        )
        if not directory.exists():
            return []
        return sorted(directory.glob("Week*Year*.parquet"))

    def _telemetry_wide_frame(
        self, client: str, start: pd.Timestamp, end: pd.Timestamp
    ) -> pd.DataFrame:
        """Concatenate the weekly files overlapping [start, end].

        Filenames encode a locally-numbered week/year (not always the ISO week
        boundary), so rather than compute exact week numbers from a date this reads
        every file for the spanned years plus a one-year margin, then filters rows
        by their real timestamp. A margin because a window near a year boundary can
        touch a "week 1" file dated the following calendar year.
        """
        years = range(start.year - 1, end.year + 2)
        candidates = [
            path
            for path in self._telemetry_wide_paths(client)
            if any(f"Year{year}" in path.name for year in years)
        ]
        frames = []
        for path in candidates:
            try:
                frame = pd.read_parquet(path)
            except Exception:
                continue
            frames.append(frame)
        if not frames:
            return pd.DataFrame()
        combined = pd.concat(frames, ignore_index=True)
        date_col = self._resolve_column(combined, ("Fecha",))
        if not date_col:
            return pd.DataFrame()
        combined[date_col] = pd.to_datetime(combined[date_col], errors="coerce")
        # Dropped to naive local time before comparing. capstone's weekly files store `Fecha`
        # as `datetime64[us, UTC]` while CDA's are naive, and comparing a tz-aware column
        # against a naive bound raises TypeError - which made this whole chart unavailable for
        # capstone rather than merely off by an offset. Converted rather than localized on the
        # other side because every other date in this package is naive local time, and one
        # tz-aware column reaching a caller would move the inconsistency instead of removing it.
        if isinstance(combined[date_col].dtype, pd.DatetimeTZDtype):
            combined[date_col] = combined[date_col].dt.tz_convert(None)
        return combined[(combined[date_col] >= start) & (combined[date_col] <= end)]

    # Limits for the *continuous* telemetry source, which publishes none of its own.
    #
    # A raw series without its threshold is hard to read: 80 degrees is either normal or an
    # alarm depending on a number the chart does not show. The thresholds do exist in the
    # repository, in the alert evidence, as `<signal>_Upper_Limit` columns - and they are not
    # per-alert values but a published configuration: across all of CDA's evidence, every one
    # of them takes exactly one value per (unit, machine sub-state, signal).
    #
    # That makes the join exact rather than approximate, and the key lines up on both sides:
    # the evidence calls the sub-state `SubState` and the raw source calls it `EstadoMaquina`,
    # and the two vocabularies are identical - the same six values, with nothing on either side
    # the other lacks.
    #
    # One signal is deliberately excluded. `EngOilPres_Lower_Limit` is a function of engine
    # speed and takes thousands of distinct values even within a single sub-state; there is no
    # table that reproduces it, so it is reported as unavailable instead of approximated.
    _LIMIT_AMBIGUITY_CEILING = 1

    def telemetry_signal_limits(self, client: str) -> dict[str, Any]:
        """Per-unit, per-sub-state thresholds for the continuous telemetry signals.

        Shape: ``{signal: {"upper"|"lower": {(unit, substate): value}}}``. A signal whose
        threshold is not a function of that key is left out entirely rather than averaged.
        """
        normalized = normalize_client_id(client)
        cached = _TELEMETRY_LIMIT_CACHE.get(normalized)
        if cached is not None:
            return cached

        try:
            names = self.alerts_detail_columns(normalized)
        except CampbellDataError:
            return {}

        unit_col = self._resolve_name(names, ("Unit", "UnitId", "unit_id"))
        state_col = self._resolve_name(names, ("SubState", "State"))
        if not unit_col or not state_col:
            return {}

        # Every unit and week, but only the columns the table is made of: the unit, the
        # sub-state and the limits. The projection is what makes the whole history cheap to read.
        limit_columns = [name for name in names if name.endswith(("_Upper_Limit", "_Lower_Limit"))]
        try:
            evidence = self.alerts_detail_rows(
                normalized, columns=[unit_col, state_col, *limit_columns], cache=False
            )
        except CampbellDataError:
            return {}

        table: dict[str, Any] = {}
        for column in evidence.columns:
            name = str(column)
            for side, suffix in (("upper", "_Upper_Limit"), ("lower", "_Lower_Limit")):
                if not name.endswith(suffix):
                    continue
                signal = name[: -len(suffix)]
                frame = evidence[[unit_col, state_col, name]].dropna(subset=[name])
                if frame.empty:
                    continue
                grouped = frame.groupby([unit_col, state_col])[name]
                if grouped.nunique().max() > self._LIMIT_AMBIGUITY_CEILING:
                    # Not a function of (unit, sub-state): reporting one value would be a
                    # guess drawn as a fact.
                    continue
                table.setdefault(signal, {})[side] = {
                    (str(unit), str(state)): float(value)
                    for (unit, state), value in grouped.first().items()
                }

        with _TELEMETRY_LIMIT_LOCK:
            if len(_TELEMETRY_LIMIT_CACHE) >= _TELEMETRY_LIMIT_MAX_CLIENTS:
                _TELEMETRY_LIMIT_CACHE.pop(next(iter(_TELEMETRY_LIMIT_CACHE)), None)
            _TELEMETRY_LIMIT_CACHE[normalized] = table
        return table

    def query_telemetry_series(
        self,
        client: str,
        unit_id: str,
        signals: str = "",
        days: int = 30,
        start_date: str = "",
        end_date: str = "",
        max_signals: int = 4,
    ) -> str:
        """Continuous raw telemetry series for a unit, any signal, any date window.

        Unlike alert_signal_series (scoped to one alert's own sampling window),
        this reads the raw weekly telemetry source directly so the agent can plot
        signals the user asks about even when none of them triggered an alert —
        e.g. a signal related to, but not the cause of, a known problem.
        """
        if not unit_id:
            raise CampbellDataError("query_telemetry_series requiere unit_id")
        end = self._today_timestamp().normalize() + pd.Timedelta(days=1)
        start = end - pd.Timedelta(days=self._clamp(days, 1, 90))
        if start_date:
            parsed = pd.to_datetime(start_date, errors="coerce")
            if pd.notna(parsed):
                start = parsed
        if end_date:
            parsed = pd.to_datetime(end_date, errors="coerce")
            if pd.notna(parsed):
                end = parsed + pd.Timedelta(days=1)
        if start >= end:
            raise CampbellDataError("start_date debe ser anterior a end_date")

        frame = self._telemetry_wide_frame(client, start, end)
        if frame.empty:
            raise CampbellDataError(
                "No hay telemetria cruda disponible para ese cliente o periodo"
            )
        unit_col = self._resolve_column(frame, ("Unit", "unit_id", "UnitId"))
        date_col = self._resolve_column(frame, ("Fecha",))
        if not unit_col or not date_col:
            raise CampbellDataError("La fuente de telemetria no expone Unit o Fecha")
        frame = self._filter_unit(frame, unit_col, unit_id)
        if frame.empty:
            raise CampbellDataError(
                f"Sin telemetria cruda para el equipo {unit_id} en ese periodo"
            )
        frame = frame.sort_values(date_col)

        catalogued = [
            column
            for column in frame.columns
            if column not in self._TELEMETRY_WIDE_EXCLUDED
            and pd.api.types.is_numeric_dtype(frame[column])
            and frame[column].notna().any()
        ]
        by_folded = {self._fold(column): column for column in catalogued}
        requested = [
            item.strip() for item in signals.replace(";", ",").split(",") if item.strip()
        ]
        resolved = [(item, by_folded.get(self._fold(item))) for item in requested]
        unknown = [item for item, match in resolved if match is None]
        selected = [match for _, match in resolved if match is not None]
        if requested and not selected:
            raise CampbellDataError(
                f"Ninguna de las senales solicitadas ({', '.join(requested)}) esta "
                f"disponible. Disponibles: {', '.join(sorted(catalogued))}"
            )
        if not selected:
            selected = catalogued[:1]
        selected = list(dict.fromkeys(selected))[: max(1, min(int(max_signals), 6))]

        # Operating state per sample, so a chart can colour the line by it. This source is the
        # weekly `Telemetry_Wide_With_States` directory, which carries it; which column holds it
        # differs by client, so the resolution is delegated rather than hardcoded here.
        states = state_series(frame)

        # Thresholds for this source, keyed by (unit, sub-state). The sub-state column is the
        # join key and is named differently here than in the evidence the table comes from;
        # when it is missing the lookup simply finds nothing and the panels carry no limits.
        limit_table = self.telemetry_signal_limits(client)
        substate_col = self._resolve_column(frame, ("EstadoMaquina", "SubState"))
        substates = (
            frame[substate_col].astype("string").fillna("ND")
            if substate_col
            else pd.Series(["ND"] * len(frame), index=frame.index)
        )
        units = frame[unit_col].astype("string")

        def limits_for(signal: str, side: str, mask: pd.Series) -> list[float] | None:
            lookup = (limit_table.get(signal) or {}).get(side)
            if not lookup:
                return None
            series = [
                lookup.get((unit, state))
                for unit, state in zip(units[mask], substates[mask])
            ]
            # All-or-nothing per panel: a threshold drawn for part of the window and absent for
            # the rest reads as the limit having changed, which is a different claim.
            return series if all(value is not None for value in series) else None

        panels: list[dict[str, Any]] = []
        without_limits: list[str] = []
        for signal in selected:
            values = pd.to_numeric(frame[signal], errors="coerce")
            mask = values.notna()
            if not mask.any():
                continue
            upper = limits_for(signal, "upper", mask)
            lower = limits_for(signal, "lower", mask)
            if upper is None and lower is None:
                without_limits.append(signal)
            panels.append(
                {
                    "signal": signal,
                    "times": [stamp.isoformat() for stamp in frame.loc[mask, date_col]],
                    "values": [float(value) for value in values[mask]],
                    "states": [str(state) for state in states[mask]],
                    "upper": upper,
                    "lower": lower,
                }
            )
        if not panels:
            raise CampbellDataError(
                "Las senales seleccionadas no tienen valores capturados en ese periodo"
            )

        return json.dumps(
            {
                "unit_id": unit_id,
                "window": {
                    "start": frame[date_col].min().isoformat(),
                    "end": frame[date_col].max().isoformat(),
                },
                "samples": int(len(frame)),
                "signals_selected": selected,
                "signals_selected_labels": [
                    self._translate_signal_list(code) or code for code in selected
                ],
                "signals_available": catalogued,
                "signals_available_labels": [
                    self._translate_signal_list(code) or code for code in catalogued
                ],
                "signals_unknown": unknown,
                "panels": panels,
                "signals_without_limits": without_limits,
                "note": (
                    "Serie continua de telemetria cruda para el periodo solicitado, "
                    "independiente de cualquier alerta especifica: sirve para pedir "
                    "senales adicionales a la que disparo una alerta. Usa las listas "
                    "*_labels para nombrar cada senal en espanol. Los limites no vienen "
                    "en esta fuente: se derivan de la configuracion publicada en el "
                    "detalle de alertas, que fija un valor por unidad y estado de "
                    "maquina. Las senales en signals_without_limits no tienen un limite "
                    "reproducible - la presion de aceite del motor depende del regimen y "
                    "no se puede tabular - y se grafican sin umbral."
                ),
            },
            ensure_ascii=False,
            default=str,
        )

    def query_maintenance_summary(
        self, client: str, unit_id: str = "", limit: int = 10
    ) -> str:
        """Weekly natural-language maintenance summaries per unit."""
        frame = self.load("maintenance_summary", client)
        unit_col = self._resolve_column(frame, ("UnitId", "machine_code", "machine_id"))
        week_col = self._resolve_column(frame, ("Semana", "Week", "week"))
        summary_col = self._resolve_column(frame, ("Summary", "Resumen"))
        tasks_col = self._resolve_column(frame, ("Tasks_List", "Tareas"))
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        if week_col:
            frame = frame.sort_values(week_col, ascending=False)
        columns = [value for value in (unit_col, week_col, summary_col, tasks_col) if value]
        return json.dumps(
            {
                "total_rows": int(len(frame)),
                "by_unit": (
                    self._distribution(frame, unit_col, top=15)
                ),
                "records": self._records(frame, columns, self._clamp(limit, 1, 20)),
                "note": (
                    "Resumen redactado por semana. Para conteos por tipo de accion, sistema "
                    "o fecha exacta usa query_maintenance."
                ),
            },
            ensure_ascii=False,
            default=str,
        )

    def _optional_load(self, key: str, client: str) -> pd.DataFrame:
        """A source the analysis can do without: absent or unreadable means empty."""
        try:
            return self.load(key, client)
        except CampbellDataError:
            logger.info("Campbell AI: %s no disponible para %s", key, client)
            return pd.DataFrame()

    def maintenance_kpi_inputs(self, client: str) -> dict[str, Any]:
        """Frames and period context shared by the KPI tool and the maintenance charts.

        Query 8 is required (the error names the file); query 5 and query 9 are optional.
        """
        hours = self.load("maintenance_hours_monthly", client)
        reliability = self._optional_load("maintenance_reliability", client)
        fleet_daily = self._optional_load("maintenance_fleet_daily", client)
        scoped = maintenance_kpis._for_client(hours, normalize_client_id(client))
        months = maintenance_kpis.available_months(scoped)
        if not months:
            raise CampbellDataError("La fuente de horas de mantenimiento no tiene meses con datos")
        reference = maintenance_kpis.reference_day(fleet_daily)
        return {
            "client": normalize_client_id(client),
            "hours": hours,
            "reliability": reliability,
            "fleet_daily": fleet_daily,
            "months": months,
            "reference_day": reference,
            "default_period": maintenance_kpis.default_period(months, reference),
        }

    @staticmethod
    def resolve_maintenance_period(inputs: dict[str, Any], period: str = "") -> str:
        """Validate a requested YYYY-MM (or any date inside it) against the months present."""
        if not str(period or "").strip():
            return inputs["default_period"]
        try:
            resolved = str(pd.Period(str(period).strip()[:7], freq="M"))
        except (ValueError, TypeError) as exc:
            raise CampbellDataError(
                f"Periodo no valido: {period}. Usa el formato AAAA-MM, por ejemplo 2026-05"
            ) from exc
        months = inputs["months"]
        if resolved not in months:
            # The usual cause is a period computed from today's date while the source lags
            # months behind. Name the month to use, so the retry does not land on the newest
            # month present - which is often partial (three days of data reading as a month).
            suggestion = inputs["default_period"]
            reference = inputs.get("reference_day")
            lag = (
                f" El dato llega hasta {reference.date().isoformat()}."
                if reference is not None else ""
            )
            raise CampbellDataError(
                f"No hay horas de mantenimiento para {resolved}. Meses disponibles: "
                f"{months[0]} a {months[-1]}.{lag} El ultimo mes completo con datos es "
                f"{suggestion}: reintenta sin period para usarlo y declara esa fecha al usuario."
            )
        return resolved

    def _maintenance_unit(self, inputs: dict[str, Any], unit_id: str) -> str | None:
        """The source's own code for a user-typed unit ("ca30" -> "CA-30"), or None."""
        target = self._normalize_unit(unit_id)
        for code in inputs["hours"]["machine_code"].dropna().astype(str).unique():
            if self._normalize_unit(code) == target:
                return code
        return None

    def query_maintenance_kpis(
        self,
        client: str,
        period: str = "",
        months: int = 1,
        unit_id: str = "",
        top_n: int = 10,
    ) -> str:
        """KPI cards of Monitoreo > Mantenciones, with trend, baseline and most-stopped units.

        Formulas live in `src.campbell_ai.maintenance_kpis`, which mirrors the tab, so the
        chat and the tab report the same availability, downtime, MTBF and MTTR.
        """
        inputs = self.maintenance_kpi_inputs(client)
        name = inputs["client"]
        selected = self.resolve_maintenance_period(inputs, period)
        window = maintenance_kpis.month_window(selected, self._clamp(months, 1, maintenance_kpis.MAX_MONTHS))

        resolved_unit = ""
        if unit_id:
            resolved_unit = self._maintenance_unit(inputs, unit_id) or ""
            if not resolved_unit:
                return json.dumps(
                    {
                        "unit_id": unit_id,
                        "unit_found": False,
                        "filter_hints": {
                            "detail": "El equipo no aparece en la fuente de horas de mantenimiento.",
                            "available_values": {
                                "unit_id": sorted(inputs["hours"]["machine_code"].dropna().astype(str).unique())[:40]
                            },
                        },
                    },
                    ensure_ascii=False,
                )

        def kpis_for(months_: list[str]) -> dict[str, Any]:
            time = maintenance_kpis.time_kpis(name, inputs["hours"], inputs["fleet_daily"], months_, resolved_unit)
            reliability = maintenance_kpis.reliability_kpis(name, inputs["reliability"], months_, resolved_unit)
            return {**time, **reliability}

        current = kpis_for(window)
        # Months before the window, so a number can be read as better or worse than usual.
        previous = [m for m in inputs["months"] if m < window[0]][-11:]
        baseline = kpis_for(previous) if previous else None
        if baseline and baseline.get("downtime_hours") is not None:
            baseline["downtime_hours_per_month"] = round(baseline["downtime_hours"] / len(previous), 1)

        trend_months = maintenance_kpis.month_window(selected, 12)
        trend = []
        for month in trend_months:
            if month not in inputs["months"]:
                continue
            values = kpis_for([month])
            trend.append({
                "month": month,
                "availability_pct": values["availability_pct"],
                "downtime_hours": values["downtime_hours"],
                "failures": values["failures"],
                "mtbf_hours": values["mtbf_hours"],
                "mttr_hours": values["mttr_hours"],
                "partial_month": maintenance_kpis.is_partial_month(month, inputs["reference_day"]),
            })

        reference = inputs["reference_day"]
        payload: dict[str, Any] = {
            "dashboard_reference": "Monitoreo > Mantenciones",
            "period": {
                "selected": selected,
                "months": window,
                "partial_month": any(maintenance_kpis.is_partial_month(m, reference) for m in window),
                "data_until": reference.date().isoformat() if reference is not None else None,
                "available": f"{inputs['months'][0]} a {inputs['months'][-1]}",
                "default_rule": "Sin periodo se usa el ultimo mes completo con datos.",
            },
            "unit_id": resolved_unit or None,
            "kpis": current,
            "baseline_previous_months": (
                {"months": f"{previous[0]} a {previous[-1]}", **baseline} if baseline else None
            ),
            "monthly_trend": trend,
            "reliability_quality": {
                "rows": current["rows"],
                "low_confidence_rows": current["low_confidence_rows"],
                "all_low_confidence": bool(current["rows"]) and current["low_confidence_rows"] == current["rows"],
                "reliability_source_present": not inputs["reliability"].empty,
            },
            "definitions": {
                "availability_pct": (
                    "Disponibilidad CALENDARIO: (horas calendario - horas detenidas) / horas "
                    "calendario. No es disponibilidad operacional."
                ),
                "availability_source": current["source"],
                "downtime_hours": "Horas-equipo intervenidas, deduplicadas por equipo y dia.",
                "mtbf_hours": "Promedio ponderado por intervalos entre fallas (query_5).",
                "mttr_hours": "Horas detenidas por falla / numero de fallas (query_5).",
            },
        }
        if not resolved_unit:
            payload["units_with_downtime"] = maintenance_kpis.units_with_downtime(name, inputs["hours"], window)
            payload["top_units_by_downtime"] = maintenance_kpis.unit_ranking(
                name, inputs["hours"], inputs["reliability"], window, self._clamp(top_n, 1, 30)
            )
        return json.dumps(payload, ensure_ascii=False, default=str)

    _PREDICTIVE_DATASETS = {
        "motor": "predictive_motor",
        "transmision": "predictive_transmission",
        "transmission": "predictive_transmission",
    }

    def query_predictive_risk(
        self,
        client: str,
        domain: str = "motor",
        unit_id: str = "",
        limit: int = 15,
    ) -> str:
        """Latest predictive-model ranking and failure-mode risks per unit."""
        key = self._PREDICTIVE_DATASETS.get(str(domain or "").strip().lower())
        if key is None:
            raise CampbellDataError(
                "domain de query_predictive_risk debe ser 'motor' o 'transmision'"
            )
        # Mirror the dashboard's module access control: the Predictive section is limited to
        # an allowlist of clients, so the agent must not read it for anyone else.
        if not predictive_module_allows(client):
            raise CampbellDataError(
                "El modulo predictivo no esta habilitado para el cliente activo"
            )
        frame = self.load(key, client)
        unit_col = self._resolve_column(frame, ("Unit", "unitId", "unit_id"))
        date_col = self._resolve_column(frame, ("Fecha", "sampleDate"))
        ranking_col = self._resolve_column(frame, ("ranking",))
        if ranking_col is None:
            raise CampbellDataError("La fuente predictiva no expone la columna ranking")

        resolved_domain = "transmision" if key.endswith("transmission") else "motor"
        risk_columns = [
            str(column) for column in frame.columns if str(column).endswith("_risk")
        ]
        frame[ranking_col] = pd.to_numeric(frame[ranking_col], errors="coerce")
        ranked_rows = int(frame[ranking_col].notna().sum())
        if ranked_rows == 0:
            # The source exists but the model has not published a ranking for this domain.
            # Say so explicitly instead of letting a caller substitute another source.
            return json.dumps(
                {
                    "domain": resolved_domain,
                    "source_available": True,
                    "ranking_available": False,
                    "total_units": 0,
                    "risk_modes_available": risk_columns,
                    "records": [],
                    "note": (
                        "La fuente predictiva de este dominio existe pero no tiene ranking "
                        "calculado. Informalo asi al usuario y no lo sustituyas por telemetria, "
                        "aceite o alertas como si fuera un resultado predictivo."
                    ),
                },
                ensure_ascii=False,
            )
        frame = frame[frame[ranking_col].notna()]
        if date_col:
            frame[date_col] = pd.to_datetime(frame[date_col], errors="coerce")
        if unit_col and date_col:
            frame = (
                frame.sort_values(date_col, ascending=True)
                .groupby(unit_col, dropna=False)
                .tail(1)
                .copy()
            )
        if unit_id and unit_col:
            frame = self._filter_unit(frame, unit_col, unit_id)
        if frame.empty:
            return json.dumps(
                {
                    "domain": resolved_domain,
                    "source_available": True,
                    "ranking_available": True,
                    "total_units": 0,
                    "records": [],
                    "note": "Sin filas para el filtro solicitado.",
                },
                ensure_ascii=False,
            )
        frame = frame.sort_values(ranking_col, ascending=False)
        rows: list[dict[str, Any]] = []
        for _, row in frame.head(self._clamp(limit, 1, 30)).iterrows():
            score = float(row[ranking_col])
            risks = {
                column.removesuffix("_risk"): self._scalar(row.get(column))
                for column in risk_columns
                if pd.notna(row.get(column))
            }
            top_risks = {
                name: round(float(value), 1)
                for name, value in sorted(
                    (
                        (name, value)
                        for name, value in risks.items()
                        if isinstance(value, (int, float))
                    ),
                    key=lambda item: item[1],
                    reverse=True,
                )[:5]
            }
            rows.append(
                {
                    "unit_id": self._scalar(row.get(unit_col)) if unit_col else None,
                    "evaluated_at": (
                        row[date_col].isoformat()
                        if date_col and pd.notna(row.get(date_col))
                        else None
                    ),
                    "ranking": round(score, 2),
                    "band": predictive_band(score),
                    "oil_hour_range": self._scalar(row.get("oilHourRange")),
                    "top_risks": top_risks,
                    # What each leading risk actually means, with the variables the model
                    # documents for it and whatever readings the same row carries. Named
                    # risks with no explanation were the whole of C03.
                    "risk_explanations": [
                        self._explain_predictive_risk(
                            row, mode_key=name, score=value, client=client,
                            component=resolved_domain,
                        )
                        for name, value in list(top_risks.items())[:3]
                    ],
                }
            )

        bands: dict[str, int] = {}
        for value in frame[ranking_col]:
            bands[predictive_band(float(value))] = bands.get(predictive_band(float(value)), 0) + 1
        return json.dumps(
            {
                "domain": resolved_domain,
                "source_available": True,
                "ranking_available": True,
                "total_units": int(len(frame)),
                "ranking_direction": "mayor ranking = mayor prioridad de riesgo",
                "bands": {
                    "definicion": "<35 Saludable, 35-54.9 Monitoreo, 55-74.9 Prioridad alta, >=75 Critico",
                    "distribucion": bands,
                },
                "risk_modes_available": risk_columns,
                "records": rows,
                "note": (
                    "Salida de un modelo predictivo, no una alerta confirmada ni una medicion "
                    "directa. Requiere validacion en terreno antes de intervenir. "
                    "ranking es un ORDEN DE PRIORIDAD, no una probabilidad de falla: no lo "
                    "conviertas en porcentaje. En risk_explanations, model_variables son las "
                    "variables que el modo considera (asociacion documentada por cliente y "
                    "componente), observations son lecturas reales de la fuente, y la "
                    "contribucion de cada variable NO esta publicada: no afirmes que una "
                    "variable causa el riesgo. Para comparar una lectura de aceite contra su "
                    "limite usa describe_oil_limits; sin esa referencia no digas que un valor "
                    "esta alto."
                ),
            },
            ensure_ascii=False,
            default=str,
        )

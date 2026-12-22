"""Read-only catalog of the data sources exposed by the dashboard.

The production data lake is intentionally treated as immutable here.  This
module only probes the mounted tree and returns derived metadata that the UI,
diagnostics and tests can consume.  Keeping path compatibility in one place
prevents individual callbacks from silently disagreeing about whether a
source exists.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import os
import time
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from src.data import alert_partitions as alert_store
from src.data.telemetry_partitions import INDEX_FILE as TELEMETRY_INDEX_FILE


CLIENTS = ("CDA", "EMIN", "ENEX", "CAPSTONE")
_CATALOG_CACHE_TTL_SECONDS = 15


@dataclass(frozen=True)
class SourceProbe:
    client: str
    technique: str
    source: str
    status: str
    path: str | None
    candidates: tuple[str, ...]
    size_bytes: int = 0
    modified_utc: str | None = None
    note: str = ""

    @property
    def available(self) -> bool:
        return self.status in {"available", "partial"}


def dashboard_data_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Resolve the mounted data root without reading or creating anything."""

    if explicit:
        return Path(explicit).expanduser().resolve()
    configured = os.getenv("DASHBOARD_DATA_ROOT")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[2] / "data"


def _file_candidates(root: Path, technique: str, client: str, filename: str) -> tuple[Path, ...]:
    client_lower = client.lower()
    if technique == "auxiliar":
        return (
            root / "auxiliar" / client_lower / filename,
            root / "auxiliar" / "golden" / client_lower / filename,
            root / "auxiliar" / "shadow" / client_lower / filename,
        )
    return (root / technique / "golden" / client_lower / filename,)


def resolve_data_file(
    technique: str,
    client: str,
    filename: str,
    root: str | os.PathLike[str] | Path | None = None,
) -> Path | None:
    """Return the first existing compatible file for a client/source."""

    for candidate in _file_candidates(dashboard_data_root(root), technique, client, filename):
        if candidate.is_file():
            return candidate
    return None


def _probe_file(
    client: str,
    technique: str,
    source: str,
    candidates: Iterable[Path],
    *,
    note: str = "",
) -> SourceProbe:
    candidates = tuple(candidates)
    match = next((path for path in candidates if path.is_file()), None)
    if match is None:
        return SourceProbe(
            client=client.upper(),
            technique=technique,
            source=source,
            status="missing",
            path=None,
            candidates=tuple(str(path) for path in candidates),
            note=note,
        )
    stat = match.stat()
    modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    return SourceProbe(
        client=client.upper(),
        technique=technique,
        source=source,
        status="available",
        path=str(match),
        candidates=tuple(str(path) for path in candidates),
        size_bytes=stat.st_size,
        modified_utc=modified,
        note=note,
    )


def _probe_partitioned(
    client: str,
    technique: str,
    source: str,
    candidates: Iterable[Path],
    *,
    note: str = "",
) -> SourceProbe:
    candidates = tuple(candidates)
    match = next((path for path in candidates if path.is_dir()), None)
    if match is None:
        return SourceProbe(
            client=client.upper(), technique=technique, source=source,
            status="missing", path=None,
            candidates=tuple(str(path) for path in candidates), note=note,
        )
    files = tuple(path for path in match.rglob("*") if path.is_file())
    if not files:
        return SourceProbe(
            client=client.upper(), technique=technique, source=source,
            status="partial", path=str(match),
            candidates=tuple(str(path) for path in candidates), note="Directorio sin archivos de datos.",
        )
    stat = max((path.stat() for path in files), key=lambda item: item.st_mtime)
    modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    return SourceProbe(
        client=client.upper(), technique=technique, source=source,
        status="available", path=str(match),
        candidates=tuple(str(path) for path in candidates),
        size_bytes=sum(path.stat().st_size for path in files),
        modified_utc=modified, note=note,
    )


def _dir_has_files(path: Path) -> bool:
    return path.is_dir() and any(item.is_file() for item in path.rglob("*"))


def _with_data_first(candidates: Iterable[Path]) -> tuple[Path, ...]:
    """The candidate folders that hold data come first, so a loader's fallback location
    (an empty primary folder, a populated legacy one) is the one probed."""
    candidates = tuple(candidates)
    return tuple(sorted(candidates, key=lambda path: not _dir_has_files(path)))


def telemetry_health_root_name() -> str:
    """TELEMETRY_HEALTH_ROOT as src/data/telemetry_health.py reads it (imported here, not at the top:
    that module imports src/data/loaders.py, which imports this one)."""
    from src.data.telemetry_health import root_name

    return root_name()


def _probe_maintenance_weekly(client: str, root: Path) -> SourceProbe:
    """Weekly maintenance snapshots `<WW-YYYY>.csv` next to the Parquet contract folder."""
    files = (
        sorted(path for path in root.glob("*.csv") if path.stem != "Resumen_Semanal_Completo" and path.stem[:2].isdigit())
        if root.is_dir() else []
    )
    base = dict(client=client.upper(), technique="mantentions", source="maintenance_weekly", candidates=(str(root),))
    if not files:
        return SourceProbe(**base, status="missing", path=None, note="No hay snapshots semanales de mantención.")
    return SourceProbe(
        **base, status="available", path=str(root),
        size_bytes=sum(path.stat().st_size for path in files),
        modified_utc=datetime.fromtimestamp(max(path.stat().st_mtime for path in files), tz=timezone.utc).isoformat(),
        note=f"{len(files)} snapshots semanales.",
    )


# Reliability report (Informe de Confiabilidad): one Parquet per query of the maintenance contract.
MAINTENANCE_QUERY_FILES = {
    "maintenance_query_1": "query_1_component_maintenance.parquet",
    "maintenance_query_2": "query_2_unit_records_actions.parquet",
    "maintenance_query_3": "query_3_actions_all_equipment.parquet",
    "maintenance_query_4": "query_4_business_kpis.parquet",
    "maintenance_query_5": "query_5_reliability_monthly.parquet",
    "maintenance_query_6": "query_6_component_failure_ranking.parquet",
    "maintenance_query_7": "query_7_intervention_hours_daily.parquet",
    "maintenance_query_8": "query_8_intervention_hours_monthly.parquet",
    "maintenance_query_9": "query_9_fleet_intervention_daily.parquet",
    "maintenance_query_10": "query_10_equipment_status.parquet",
}

# Conexión ERP keeps one Parquet per lifecycle state: data/warnings/<client>/<state>.parquet.
ERP_WARNING_STATES = ("pending", "validated", "rejected", "sent")


def _probe_erp_warnings(client: str, root: Path) -> SourceProbe:
    """The warning store of one client: available when it holds at least one state file."""
    candidates = tuple(root / "warnings" / client.lower() / f"{state}.parquet" for state in ERP_WARNING_STATES)
    present = [path for path in candidates if path.is_file()]
    base = dict(
        client=client.upper(), technique="warnings", source="erp_warnings",
        candidates=tuple(str(path) for path in candidates),
    )
    if not present:
        return SourceProbe(**base, status="missing", path=None, note="No hay avisos del ERP para este cliente.")
    return SourceProbe(
        **base, status="available", path=str(present[0].parent),
        size_bytes=sum(path.stat().st_size for path in present),
        modified_utc=datetime.fromtimestamp(max(path.stat().st_mtime for path in present), tz=timezone.utc).isoformat(),
        note=f"Estados con datos: {', '.join(path.stem for path in present)}.",
    )


def _build_client_availability_uncached(
    client: str,
    root: str | os.PathLike[str] | Path | None = None,
) -> dict[str, SourceProbe]:
    """Probe every source used by the current dashboard pages."""

    root_path = dashboard_data_root(root)
    client = (client or "").upper()
    client_lower = client.lower()
    result: dict[str, SourceProbe] = {}

    def file_probe(technique: str, source: str, filename: str, note: str = "") -> None:
        result[source] = _probe_file(
            client, technique, source,
            _file_candidates(root_path, technique, client, filename), note=note,
        )

    file_probe("oil", "oil_classified", "classified.parquet")
    file_probe("oil", "oil_machine_status", "machine_status.parquet")
    file_probe("oil", "oil_limits", "stewart_limits.parquet")
    file_probe("oil", "oil_limits_four", "stewart_limits_four.parquet")
    file_probe("oil", "oil_component_hours", "cleaned_component_hours.parquet")
    # The alerts are read from weekly partitions (src/data/alert_partitions.py). The probe is the
    # newest dated week's file: it exists once the weekly run has partitioned the client, and its
    # Timestamp column dates the feed (the newest week holds the newest alert).
    alerts_dir = root_path / "alerts" / "golden" / client_lower
    alerts_candidates = (alert_store.newest_partition(alerts_dir) or alert_store.index_path(alerts_dir),)
    from src.data.alerts_v2 import config as alerts_v2_config, store as alerts_v2_store

    if alerts_v2_config.active(client_lower):
        # Alerts V2 (config/alerts_v2.yaml): the alerts are the V2 table; its newest file dates the feed.
        v2_files = sorted(alerts_v2_store.alert_files(client_lower, alerts_v2_store.ALERTS), key=str)
        alerts_candidates = (v2_files[-1],) if v2_files else (alerts_v2_config.alerts_dir(client_lower) / "alerts.parquet",)
    result["alerts_consolidated"] = _probe_file(client, "alerts", "alerts_consolidated", alerts_candidates)
    # The telemetry of each alert is read from weekly partitions beside the alerts ones
    # (src/data/telemetry_partitions.py); their index is the probe: it exists once the weekly run
    # has partitioned the client's telemetry, and its Alert_TimeStart column dates the data.
    result["telemetry_alert_detail"] = _probe_file(
        client, "telemetry", "telemetry_alert_detail",
        (root_path / "alerts" / "golden" / client_lower / TELEMETRY_INDEX_FILE,),
    )
    if alerts_v2_config.active(client_lower):
        # Alerts V2: the telemetry behind an alert is the V2 telemetry tables, not the per-alert wide partitions.
        telemetry_v2 = alerts_v2_config.telemetry_root(client_lower)
        result["telemetry_alert_detail"] = _probe_partitioned(
            client, "telemetry", "telemetry_alert_detail",
            (telemetry_v2 / "gold" / "component_status",) if telemetry_v2 is not None else (),
            note="Tablas de telemetría de Alertas V2 (estado de componente, resúmenes diarios, eventos, minutos).",
        )
    file_probe("auxiliar", "data_freshness", "Data_Date_Last_Update.csv")
    file_probe("predictive", "predictive_ai", "analisis_inteligente.parquet")

    # Monitoreo: Telemetría reads the telemetry health views below TELEMETRY_HEALTH_ROOT
    # (src/data/telemetry_health.py): the snapshot of one day and the daily signal history.
    health_name = telemetry_health_root_name()
    health_gold = (root_path / health_name if health_name else root_path) / "telemetry" / client_lower / "gold"
    result["telemetry_health_snapshot"] = _probe_partitioned(
        client, "telemetry", "telemetry_health_snapshot", (health_gold / "health_snapshot",),
        note="Vista de Flota y Detalle de Unidad de Telemetría; estado de Telemetría en Resumen.",
    )
    result["telemetry_signal_daily"] = _probe_partitioned(
        client, "telemetry", "telemetry_signal_daily", (health_gold / "signal_daily",),
        note="Gráfico de evidencia de Telemetría.",
    )

    result["maintenance_weekly"] = _probe_maintenance_weekly(
        client, root_path / "mantentions" / "golden" / client_lower,
    )

    predictive_root = root_path / "predictive" / "golden" / client_lower
    predictive_files = tuple(sorted(predictive_root.glob("*.csv"))) if predictive_root.is_dir() else ()
    predictive_probe = _probe_partitioned(
        client, "predictive", "predictive_components", (predictive_root,),
        note=f"Componentes CSV detectados: {', '.join(path.stem for path in predictive_files) or 'ninguno'}.",
    )
    if predictive_probe.status == "available" and not predictive_files:
        predictive_probe = SourceProbe(
            **{
                **asdict(predictive_probe),
                "status": "partial",
                "note": "Existe la carpeta predictiva, pero no hay CSV de componentes navegables.",
            }
        )
    result["predictive_components"] = predictive_probe

    maintenance_root = root_path / "mantentions" / "golden" / client_lower
    maintenance_contract = maintenance_root / "Maintance_Labeler_Views"
    weekly_files = tuple(sorted(maintenance_root.glob("*.csv"))) if maintenance_root.is_dir() else ()
    result["maintenance_contract"] = _probe_partitioned(
        client, "mantentions", "maintenance_contract", (maintenance_contract,),
        note="Contrato Parquet de acciones/KPIs esperado por Resumen General.",
    )
    if result["maintenance_contract"].status == "missing" and weekly_files:
        result["maintenance_contract"] = SourceProbe(
            **{
                **asdict(result["maintenance_contract"]),
                "status": "partial",
                "path": str(maintenance_root),
                "note": f"Se detectaron {len(weekly_files)} CSV semanales, pero no el contrato Parquet esperado.",
            }
        )

    # Sources of the pages added to the popover later (data_sources_documentation_dashboard.md):
    # Informe de Confiabilidad, Campbell AI, Conexión ERP and Administración > Mailing.
    for source, filename in MAINTENANCE_QUERY_FILES.items():
        views = (
            root_path / "mantentions" / "golden" / client_lower / "Maintance_Labeler_Views",
            root_path / "mantentions" / "golden" / client / "Maintance_Labeler_Views",
        )
        result[source] = _probe_file(
            client, "mantentions", source, tuple(view / filename for view in views),
        )
    file_probe("mantentions", "maintenance_summary", "Resumen_Semanal_Completo.csv")
    file_probe("telemetry", "telemetry_machine_status", "machine_status.parquet")
    file_probe("telemetry", "telemetry_classified", "classified.parquet")
    file_probe("predictive", "predictive_legacy_motor", "motor.csv")
    file_probe("predictive", "predictive_legacy_transmision", "transmision.csv")
    result["campbell_manifest"] = _probe_file(
        client, "auxiliar", "campbell_manifest", (root_path / "auxiliar" / "manifest.json",),
    )
    result["erp_warnings"] = _probe_erp_warnings(client, root_path)

    # Operación y rendimiento (OP-PE): the weekly gold tables of the panels and the silver data
    # quality, one folder per week (src/data/operation_performance.py).
    op_pe_root = root_path / "operation-performance" / client_lower
    result["op_pe_gold"] = _probe_partitioned(
        client, "operation-performance", "op_pe_gold", (op_pe_root / "gold",),
        note="Tablas oro semanales de Operación y rendimiento.",
    )
    result["op_pe_quality"] = _probe_partitioned(
        client, "operation-performance", "op_pe_quality", (op_pe_root / "silver",),
        note="Calidad de datos semanal (capa plata).",
    )

    return result


@lru_cache(maxsize=32)
def _build_client_availability_cached(
    client: str,
    root: str,
    refresh_bucket: int,
    health_root: str = "",
) -> dict[str, SourceProbe]:
    """Cache immutable source probes for a short refresh window.

    The catalog is rendered by several callbacks during a single client
    switch.  A bounded time bucket prevents each callback from recursively
    scanning EFS partitions while still making source changes visible without
    restarting the process. ``health_root`` (TELEMETRY_HEALTH_ROOT) is part of the key: it changes
    where the telemetry health views are probed.
    """

    return _build_client_availability_uncached(client, root)


def build_client_availability(
    client: str,
    root: str | os.PathLike[str] | Path | None = None,
) -> dict[str, SourceProbe]:
    """Probe sources, reusing the catalog during the current refresh window."""

    root_path = dashboard_data_root(root)
    refresh_bucket = int(time.monotonic() // _CATALOG_CACHE_TTL_SECONDS)
    return _build_client_availability_cached(
        (client or "").upper(), str(root_path), refresh_bucket, telemetry_health_root_name()
    )


def clear_availability_cache() -> None:
    """Clear the process-local catalog cache for tests or an explicit refresh."""

    _build_client_availability_cached.cache_clear()


def availability_status(probes: dict[str, SourceProbe]) -> str:
    """Summarize a source set for a client-facing status banner."""

    if not probes:
        return "missing"
    statuses = {probe.status for probe in probes.values()}
    if statuses == {"available"}:
        return "available"
    if "available" in statuses or "partial" in statuses:
        return "partial"
    return "missing"


def availability_as_dict(client: str, root: str | os.PathLike[str] | Path | None = None) -> dict:
    """Serialize the catalog for Dash stores and audit scripts."""

    probes = build_client_availability(client, root)
    return {
        "client": (client or "").upper(),
        "data_root": str(dashboard_data_root(root)),
        "status": availability_status(probes),
        "sources": {name: asdict(probe) for name, probe in probes.items()},
    }

"""A safety net for the temporary unit filter: a data reader added later cannot skip it unnoticed.

The filter is applied where the data is read (`src/data/unit_filter.py`). These tests do not prove a view is
correct; they make the places that have to be decided explicit. A new public loader, or a new module that reads
a data file directly, fails here until someone either narrows it by unit or writes down why it needs no narrowing.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Public loaders of src/data/loaders.py that return no per-unit rows (or are narrowed inside their body), and why.
LOADERS_WITHOUT_DECORATOR = {
    "load_essays_mapping": "essay name table, no units",
    "load_cda_data": "legacy raw reader for CDA (a client with no filter)",
    "load_emin_data": "legacy raw reader for EMIN (a client with no filter)",
    "load_stewart_limits": "oil limits per machine family / component / essay, no units",
    "load_stewart_limits_four": "oil limits per machine family / component / essay, no units",
    "load_classified_reports": "path-based legacy reader, no caller",
    "load_machine_status": "path-based legacy reader, no caller",
    "load_stewart_limits_for_client": "oil limits, no units",
    "load_silver_data": "path-based legacy reader, no caller",
    "load_component_hours": "narrows inside its body (by the client of the golden folder it is handed)",
    "get_latest_component_hours": "built on load_component_hours",
    "load_alert_units": "narrows inside its body (a list, not a frame)",
    "latest_alert_timestamp": "narrows inside its body (a scalar)",
    "load_emin_maintenance_evidence": "EMIN-only weekly evidence (a client with no filter)",
    "load_component_mapping": "telemetry component to feature mapping, no units",
    "load_feature_names": "signal names, no units",
    "load_telemetry_limits": "signal limits per model, no units",
    "load_telemetry_baselines": "signal baselines per model, no units",
    "load_maintenance_fleet_intervention_daily": "query 9 is a fleet aggregate: rebuilt from query 7 inside its body",
    "load_oil_classified_unscoped": "oil rows for values derived once and cached for every viewer (the Alerts V2 frame names an oil alert's compartment); anything shown to a person goes through load_oil_classified (scoped)",
}

# Files that read data without going through src/data/loaders.py, and why each needs no narrowing of its own.
DIRECT_READERS = {
    "dashboard/callbacks/data_freshness_callbacks.py": "its public loader is decorated (unit_filter.scoped)",
    "dashboard/callbacks/health_index_callbacks.py": "Health Index is not a client service (config/client_services.py)",
    "dashboard/callbacks/limits_callbacks.py": "oil limits per machine family / component, no units",
    "src/data/ai_evaluation_store.py": "reads the frozen examples.parquet of a round, built under the admin viewer (units the platform excludes never enter a round)",
    "src/auth_events/migration.py": "login events, no units",
    "src/auth_events/parquet_io.py": "login events, no units",
    "src/campbell_ai/data.py": "narrowed in DashboardDataRepository.load / alerts_detail_* (viewing_as)",
    "src/campbell_ai/oil_limits.py": "oil limits, no units",
    "src/data/alert_partition_builder.py": "pipeline (partitioner): never filtered",
    "src/data/alert_partitions.py": "partition reader, used through src/data/loaders.py",
    "src/data/alerts_v2/store.py": "Alerts V2 tables: the views reach them through the scoped loaders (alerts_v2/readers.py via src/data/loaders.py), the assistant through DashboardDataRepository.load; one alert's evidence is read only after that alert was served",
    "src/data/alerts_v2/telemetry.py": "Alerts V2 telemetry of ONE unit (minute signals, events, status), asked for by the alert detail after the scoped loaders served the alert itself",
    "src/data/erp_warning_store.py": "read_visible / read_warnings / find_by_id narrow; read stays whole for writes",
    "src/data/fast_io.py": "generic reader",
    "src/data/fleet_status.py": "load_fleet_status narrows; the build is a pipeline",
    "src/data/hourmeter_cleaning.py": "pipeline: never filtered",
    "src/data/hourmeter_pipeline.py": "pipeline: never filtered",
    "src/data/hourmeter_reader.py": "load_hours narrows",
    "src/data/loaders.py": "the loaders (see test above)",
    "src/data/maintenance_loaders.py": "pipeline helpers for the maintenance views",
    "src/data/maintenance_repository.py": "reads only through src/data/loaders.py; keyed by scope",
    "src/data/operation_performance.py": "load_table narrows every table with a `unidad` column (restrict_frame), and fuel_per_km its fuel frames; holds whether or not the page is admin-only (services_registry.ADMIN_ONLY_SERVICES)",
    "src/data/operation_performance_evidence.py": "evidence of ONE unit: read_unit checks is_unit_visible before reading",
    "src/data/predictive_v2.py": "its loaders are decorated (unit_filter.scoped)",
    "src/data/source_freshness.py": "freshness DATE of a source: file metadata, not unit data (documented limit)",
    "src/data/telemetry_health.py": "load_health_snapshot / load_signal_daily narrow (restrict_frame, is_unit_visible)",
    "src/data/telemetry_partition_builder.py": "pipeline (partitioner): never filtered",
    "src/data/telemetry_partitions.py": "partition reader, used through src/data/loaders.py",
    "src/informe_falla/curva.py": "report of ONE unit, which service.iniciar / validar_disponibilidad check",
    "src/mailing/per_alert_mail.py": "the per-alert engine already checks the alert's unit with unit_visible_for_mail (criterion 3) before the mail is rendered; the oil evidence is read for that same unit and compartment only, and the analyte catalog holds no unit data",
    "src/mailing/per_alert_engine.py": "per-alert mail engine (Spec 4): reads the V1 index and partitions directly (never the V2 delegation); every alert passes the fixed unit_visible_for_mail criterion (unit_filter.is_unit_visible, for_mail=True) before it can be mailed",
    "src/informe_falla/fuentes.py": "report of ONE unit, which service.iniciar / validar_disponibilidad check",
    "src/utils/file_utils.py": "generic reader",
}

READ_CALL = re.compile(
    r"\bread_(?:parquet|csv|excel|table)\(|pyarrow\.dataset|\bsafe_read_(?:parquet|excel)\(|"
    r"\bfast_read_(?:parquet|csv)\(|\bread_parquet\b"
)


def _decorated_with_scoped(function: ast.FunctionDef) -> bool:
    for decorator in function.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Attribute) and target.attr == "scoped":
            return True
    return False


def test_every_public_loader_narrows_by_unit_or_says_why_not():
    tree = ast.parse((ROOT / "src" / "data" / "loaders.py").read_text(encoding="utf-8"))
    loaders = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
        and re.match(r"(load|get_latest|latest)_", node.name)
    ]
    assert len(loaders) > 30
    unexplained = sorted(
        node.name for node in loaders
        if not _decorated_with_scoped(node) and node.name not in LOADERS_WITHOUT_DECORATOR
    )
    assert not unexplained, (
        f"loaders with no unit scope and no reason: {unexplained}. Decorate them with "
        "@unit_filter.scoped(<unit column>) or add them to LOADERS_WITHOUT_DECORATOR with the reason."
    )
    stale = sorted(name for name in LOADERS_WITHOUT_DECORATOR if name not in {n.name for n in loaders})
    assert not stale, f"exemptions of loaders that no longer exist: {stale}"


def test_no_module_reads_data_files_without_a_decision_about_the_unit_filter():
    found = set()
    for folder in ("dashboard", "src"):
        for path in (ROOT / folder).rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            if READ_CALL.search(path.read_text(encoding="utf-8")):
                found.add(path.relative_to(ROOT).as_posix())
    unexplained = sorted(found - set(DIRECT_READERS))
    assert not unexplained, (
        f"modules that read data files directly and are not in DIRECT_READERS: {unexplained}. "
        "Narrow what they return with src/data/unit_filter.py, or add them with the reason they need none."
    )
    assert not sorted(set(DIRECT_READERS) - found), "DIRECT_READERS lists a file that no longer reads data"


def test_the_caches_of_derived_data_are_the_known_ones():
    """`scope_token` keys every cache of something DERIVED from a scoped loader: list who uses it, so a new cache
    of derived data is added to this list on purpose."""
    users = sorted(
        path.relative_to(ROOT).as_posix()
        for folder in ("dashboard", "src")
        for path in (ROOT / folder).rglob("*.py")
        if "scope_token(" in path.read_text(encoding="utf-8") and path.name != "unit_filter.py"
    )
    assert users == [
        "dashboard/callbacks/alerts_callbacks.py",
        "dashboard/components/fleet_overview.py",
        "dashboard/tabs/tab_predictive_overview.py",
        "src/data/alert_followup_model.py",
        "src/data/alert_followup_unit_status.py",
        "src/data/fleet_status.py",
        "src/data/maintenance_repository.py",
        "src/data/operation_performance.py",
        "src/data/predictive_v2.py",
        "src/data/telemetry_health.py",
        "src/informe_falla/aceite.py",
        "src/informe_falla/mantenciones.py",
    ]

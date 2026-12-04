"""Contract tests for the read-only source catalog."""

from pathlib import Path

from src.data.catalog import (
    build_client_availability,
    clear_availability_cache,
    resolve_data_file,
)


def test_auxiliary_loader_accepts_golden_layout(tmp_path: Path):
    expected = tmp_path / "auxiliar" / "golden" / "capstone" / "Data_Date_Last_Update.csv"
    expected.parent.mkdir(parents=True)
    expected.write_text("Data,Ultima Fecha de Actualizacion\nTelemetria,2026-08-01\n", encoding="utf-8")

    assert resolve_data_file("auxiliar", "CAPSTONE", "Data_Date_Last_Update.csv", tmp_path) == expected
    assert build_client_availability("CAPSTONE", tmp_path)["data_freshness"].status == "available"


def test_maintenance_weekly_csv_is_partial_contract(tmp_path: Path):
    maintenance = tmp_path / "mantentions" / "golden" / "emin"
    maintenance.mkdir(parents=True)
    (maintenance / "2026-W01.csv").write_text("machine_code,status\nU1,OK\n", encoding="utf-8")

    probe = build_client_availability("EMIN", tmp_path)["maintenance_contract"]

    assert probe.status == "partial"
    assert "contrato Parquet" in probe.note


def test_predictive_directory_without_component_csv_is_partial(tmp_path: Path):
    predictive = tmp_path / "predictive" / "golden" / "cda"
    predictive.mkdir(parents=True)
    (predictive / "analisis_inteligente.parquet").write_bytes(b"derived")

    probe = build_client_availability("CDA", tmp_path)["predictive_components"]

    assert probe.status == "partial"
    assert "no hay CSV" in probe.note


def test_telemetry_health_views_are_probed_below_their_root(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TELEMETRY_HEALTH_ROOT", raising=False)
    gold = tmp_path / "_prueba_modelo_v2" / "telemetry" / "cda" / "gold"
    source = gold / "health_snapshot" / "units" / "part-0.parquet"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"snapshot")

    probes = build_client_availability("CDA", tmp_path)

    assert probes["telemetry_health_snapshot"].status == "available"
    assert probes["telemetry_health_snapshot"].path == str(gold / "health_snapshot")
    assert probes["telemetry_signal_daily"].status == "missing"
    assert source.read_bytes() == b"snapshot"
    assert "telemetry_unit_health" not in probes


def test_the_production_health_root_is_the_data_root(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TELEMETRY_HEALTH_ROOT", "")
    daily = tmp_path / "telemetry" / "cda" / "gold" / "signal_daily" / "month=2026-11" / "part-0.parquet"
    daily.parent.mkdir(parents=True)
    daily.write_bytes(b"daily")

    assert build_client_availability("CDA", tmp_path)["telemetry_signal_daily"].status == "available"


def test_catalog_cache_can_be_refreshed_after_new_source(tmp_path: Path):
    assert build_client_availability("CDA", tmp_path)["oil_classified"].status == "missing"

    source = tmp_path / "oil" / "golden" / "cda" / "classified.parquet"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"derived")
    clear_availability_cache()

    assert build_client_availability("CDA", tmp_path)["oil_classified"].status == "available"

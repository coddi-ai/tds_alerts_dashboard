"""Alerts V2 (spec 2): configuration, V2 tables, Sistema / Subsistema, the alert frame and the loaders.

Every test builds its own V2 world under ``tmp_path`` (``tests/alerts_v2_support.py``); nothing reads the
sample data of the repository.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pytest

from src.data import loaders
from src.data.alerts_v2 import analysis_text, config, frame as frame_v2, readers, store, systems
from src.utils.date_utils import to_local_naive

from tests import alerts_v2_support as sup

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def world(tmp_path, monkeypatch):
    return sup.build_world(tmp_path, monkeypatch)


# ----------------------------------------------------------------------------- configuration
def test_shipped_config_is_valid_and_not_released():
    parsed = config._read(REPO / "config" / "alerts_v2.yaml")
    assert parsed["enabled"] is False, "spec 2 does not deploy: spec 3 flips the switch"
    assert set(parsed["clients"]) == {"cda", "capstone", "emin"}
    for entry in parsed["clients"].values():
        assert entry["alert_source"] in parsed["sources"]


def test_one_global_switch_and_the_environment_overrides_it(world, monkeypatch):
    assert config.enabled() is True
    assert config.active("cda") and config.active("EMIN")
    assert not config.active("capstone"), "a client without an alert set in the file never reads V2"
    monkeypatch.setenv(config.ENABLED_ENV, "0")
    assert not config.enabled() and not config.active("cda")
    monkeypatch.setenv(config.ENABLED_ENV, "1")
    assert config.enabled()


def test_a_file_that_says_not_released_keeps_production(tmp_path, monkeypatch):
    sup.build_world(tmp_path, monkeypatch, enabled=False)
    assert not config.enabled()
    assert not config.active("cda") and not loaders._alerts_v2_active("cda")


def test_locations_come_from_the_file_only(world):
    assert config.alerts_dir("cda") == world.root / "v2" / "cda" / "alerts_a"
    assert config.pre_alerts_dir("cda") == world.root / "v2" / "cda" / "pre_a"
    assert config.telemetry_root("cda") == world.root / "v2" / "cda" / "telemetry"
    assert config.telemetry_root("emin") == world.root / "v2" / "emin" / "events_only"
    assert config.has_minute_signals("cda") and not config.has_minute_signals("emin")
    assert config.minute_series_dir("cda") == world.root / "v2" / "cda" / "wide"
    assert config.minute_state("cda") == ("Estado", {"OPERACIONAL": "OPERATIONAL", "RALENTI": "IDLE", "ND": "UNKNOWN"})
    assert config.minute_state("emin") == ("EstadoMaquina", {})


def test_a_client_can_read_another_alert_set_with_an_override(world, monkeypatch):
    monkeypatch.setenv(config.SOURCES_ENV, "cda=set_b")
    assert config.source_name("cda") == "set_b"
    assert config.alerts_dir("cda") == world.root / "v2" / "cda" / "alerts_b"
    assert config.pre_alerts_dir("cda") is None


def test_an_invalid_file_is_reported_not_guessed(tmp_path, monkeypatch):
    bad = tmp_path / "bad.yaml"
    bad.write_text("sources: {a: {alerts: x}}\ntelemetry: {}\nclients: {cda: {alert_source: nope}}\n", encoding="utf-8")
    with pytest.raises(config.AlertsV2ConfigError):
        config._read(bad)


def test_no_code_outside_the_config_names_a_v2_sample_folder():
    """The sample locations live in config/alerts_v2.yaml and nowhere else. (`telemetry_health` is the
    pre-existing Telemetry health feature with its own, separately configurable root.)"""
    pattern = re.compile(r"_prueba_modelo_v2|subsets[/\\]+test")
    offenders = []
    for folder in ("src", "dashboard", "scripts"):
        for path in (REPO / folder).rglob("*.py"):
            if path.name == "telemetry_health.py":
                continue
            if pattern.search(path.read_text(encoding="utf-8", errors="ignore")):
                offenders.append(str(path.relative_to(REPO)))
    assert offenders == []


# ----------------------------------------------------------------------------- the V2 tables
def test_single_files_and_month_partitions_are_both_read(tmp_path, monkeypatch):
    for partitioned in (True, False):
        folder = tmp_path / f"p{partitioned}"
        folder.mkdir()
        sup.build_world(folder, monkeypatch, partitioned_evidence=partitioned)
        evidence = store.read_evidence("cda", "al_sig_eng")
        assert sorted(evidence["evidence_id"]) == ["e1", "e2"], f"partitioned={partitioned}"
        files = store.alert_files("cda", store.EVIDENCE)
        assert bool(files) and (len(files) == 1)  # one month in the fixture, or the single file
        assert ("month=2026-11" in str(files[0])) is partitioned


def test_evidence_is_read_for_one_alert_and_filtered_by_role_and_type(world):
    rows = store.read_evidence("cda", "al_sig_eng", roles=["TRIGGER"], ref_types=["TELEMETRY_SIGNAL_WINDOW"])
    assert list(rows["evidence_id"]) == ["e1"]
    assert store.read_evidence("cda", "al_nope").empty
    with pytest.raises(ValueError):
        store.read_evidence("cda")   # the whole evidence table is never read unfiltered
    trigger_samples = store.read_evidence("cda", roles=["TRIGGER"], ref_types=["OIL_SAMPLE"])
    assert sorted(trigger_samples["alert_id"]) == ["al_multi", "al_oil_eng"]


def test_one_row_per_alert_id_even_when_a_file_repeats_it(world):
    path = world.alerts_dir() / "alerts.parquet"
    rows = pd.read_parquet(path)
    sup.write_parquet(path, pd.concat([rows, rows.iloc[[0]]], ignore_index=True))
    store.clear_caches()
    assert store.read_alerts("cda")["alert_id"].is_unique
    assert len(frame_v2.alert_frame("cda")) == len(rows)


def test_latest_ok_analysis_never_returns_a_failed_one(world):
    latest = store.latest_ok_analysis(store.read_analyses("cda"), "es").set_index("alert_id")
    assert latest.loc["al_sig_eng", "text"] == sup.ANALYSIS_WITH_HEADERS, "the FAILED row is newer but never shown"
    assert "al_failed_ai" not in latest.index, "an alert whose analyses all failed has no analysis"
    english = store.latest_ok_analysis(store.read_analyses("cda"), "en").set_index("alert_id")
    assert english.loc["al_sig_eng", "text"] == "English text"


# ----------------------------------------------------------------------------- the analysis text
def test_analysis_with_headers_goes_to_the_two_boxes():
    parsed = analysis_text.parse_analysis(sup.ANALYSIS_WITH_HEADERS)
    assert parsed.diagnosis == "La temperatura del refrigerante superó el límite condenatorio.\nSegunda línea del diagnóstico."
    assert parsed.checks == ["Revisar el nivel de refrigerante", "Inspeccionar el radiador"]
    text = "\n".join([parsed.diagnosis, *parsed.checks])
    for dropped in ("Limitaciones", "Acción", "detener la unidad", "sin datos de aceite", "Contexto de decisión"):
        assert dropped not in text, "no probable cause / action / limitations box"


def test_headers_are_matched_without_case_or_accents():
    parsed = analysis_text.parse_analysis("ANALISIS: todo bien\ncomprobaciones RECOMENDADAS:\n1) uno\n2) dos")
    assert parsed.diagnosis == "todo bien"
    assert parsed.checks == ["uno", "dos"]


def test_a_text_without_headers_goes_whole_into_the_diagnosis():
    parsed = analysis_text.parse_analysis(sup.ANALYSIS_NO_HEADERS)
    assert parsed.diagnosis == sup.ANALYSIS_NO_HEADERS and parsed.checks == []


@pytest.mark.parametrize("empty", [None, float("nan"), "", "   "])
def test_an_empty_text_has_no_diagnosis(empty):
    parsed = analysis_text.parse_analysis(empty)
    assert parsed.diagnosis is None and parsed.checks == []


# ----------------------------------------------------------------------------- Sistema / Subsistema
@pytest.mark.parametrize("code,name", [
    ("TRANSMISSION", "Transmisión"), ("DIFFERENTIAL", "Diferencial"), ("TORQUE_CONVERTER", "Convertidor de torque"),
    ("OTHER", "Transmision"), ("OTHER", "TRANSMISIÓN"), ("OTHER", " convertidor de  torque "),
])
def test_the_three_powertrain_components_make_the_tren_de_fuerza_system(code, name):
    assert systems.sistema_of(code, name) == "Tren de fuerza"
    assert systems.subsistema_of(component_code=code, display_name=name, trigger_source="TELEMETRY",
                                 pre_alert_subsystem="COOLING") == name.strip(), "the subsystem is the component's own name"


def test_other_components_keep_their_name_as_system():
    assert systems.sistema_of("ENGINE", "Motor") == "Motor"
    assert systems.sistema_of("ENGINE", None) is None


def test_subsystem_rules_by_trigger():
    common = dict(component_code="ENGINE", display_name="Motor")
    # oil trigger: the oil compartment, sentence case
    assert systems.subsistema_of(**common, trigger_source="OIL", oil_compartment="MOTOR DIESEL",
                                 pre_alert_subsystem="COOLING") == "Motor diesel"
    assert systems.subsistema_of(**common, trigger_source="OIL", oil_compartment=None) is None
    # telemetry trigger: the pre-alert's subsystem first, then the signal's
    assert systems.subsistema_of(**common, trigger_source="TELEMETRY", pre_alert_subsystem="COOLING",
                                 signal_subsystem="ECU") == "COOLING"
    assert systems.subsistema_of(**common, trigger_source="TELEMETRY", pre_alert_subsystem=None,
                                 signal_subsystem="ECU") == "ECU"
    assert systems.subsistema_of(**common, trigger_source="TELEMETRY") is None


def test_subsystem_codes_have_the_seven_spanish_labels():
    from dashboard.components.alerts_v2_general import subsystem_label

    expected = {"COOLING": "Refrigeración", "ECU": "ECU", "LUBRICATION": "Lubricación", "INTAKE": "Admisión",
                "CYLINDERS": "Cilindros", "EXHAUST": "Escape", "TURBO": "Turbo"}
    assert set(expected) == set(systems.SUBSYSTEM_CODES)
    for code, label in expected.items():
        assert subsystem_label(code) == label
    assert subsystem_label(None) == subsystem_label("") == "Sin subsistema"
    assert subsystem_label("Transmisión") == "Transmisión"


# ----------------------------------------------------------------------------- the frame
def test_the_frame_has_one_row_per_alert_with_the_legacy_columns(world):
    frame = frame_v2.alert_frame("cda")
    assert len(frame) == 6 and frame["FusionID"].is_unique
    assert list(frame.columns) == frame_v2.FRAME_COLUMNS
    assert (frame["FusionID"] == frame["alert_id"]).all()
    assert frame["Timestamp"].is_monotonic_decreasing
    assert frame["Timestamp"].dt.tz is None, "the dashboard compares UTC-naive timestamps"


def test_alert_date_is_the_chile_day_of_the_first_observation(world):
    frame = frame_v2.alert_frame("cda")
    local_day = to_local_naive(frame["Timestamp"]).dt.normalize()
    assert (frame["alert_date"] == local_day).all()
    late = frame.set_index("FusionID").loc["al_sig_late"]
    assert late["Timestamp"] == pd.Timestamp("2026-11-12 01:30") and late["alert_date"] == pd.Timestamp("2026-11-11")


def test_trigger_type_follows_the_alert_type_never_a_recount(world):
    frame = frame_v2.alert_frame("cda").set_index("FusionID")
    assert frame.loc["al_sig_eng", "Trigger_type"] == "Telemetria"
    assert frame.loc["al_oil_eng", "Trigger_type"] == "Tribologia"
    assert frame.loc["al_multi", "Trigger_type"] == "Mixto"
    assert frame.loc["al_multi", ["has_telemetry", "has_tribology"]].tolist() == [True, True]
    assert frame.loc["al_oil_eng", ["has_telemetry", "has_tribology"]].tolist() == [False, True]
    assert frame.loc["al_oil_eng", "trigger_source"] == "OIL" and frame.loc["al_multi", "trigger_source"] == "OIL"


def test_sistema_and_subsistema_in_the_frame(world):
    frame = frame_v2.alert_frame("cda").set_index("FusionID")
    assert frame.loc["al_sig_eng", ["sistema", "subsistema"]].tolist() == ["Motor", "COOLING"]
    assert frame.loc["al_sig_trans", ["sistema", "subsistema"]].tolist() == ["Tren de fuerza", "Transmisión"]
    assert frame.loc["al_failed_ai", "subsistema"] == "COOLING", "no pre-alert subsystem: the signal's one (signal_daily)"
    assert frame.loc["al_sig_late", "subsistema"] is None or pd.isna(frame.loc["al_sig_late", "subsistema"])
    assert frame.loc["al_oil_eng", "subsistema"] == "Motor", "oil trigger: the oil compartment of the sample"
    assert frame.loc["al_oil_eng", "oil_compartment"] == "MOTOR"
    assert frame.loc["al_oil_eng", "report_date"] == pd.Timestamp("2026-11-09")
    assert pd.isna(frame.loc["al_sig_eng", "report_date"]), "only oil alerts carry a report date"


def test_the_analysis_columns_follow_the_two_box_rule(world):
    frame = frame_v2.alert_frame("cda").set_index("FusionID")
    eng = frame.loc["al_sig_eng"]
    assert eng["ai_has_analysis"] and eng["ai_checks"] == ["Revisar el nivel de refrigerante", "Inspeccionar el radiador"]
    assert eng["mensaje_ia"] == eng["mensaje_ia_eng"], "English shows the Spanish analysis until one exists"
    assert "FAILED" not in str(eng["mensaje_ia"])
    trans = frame.loc["al_sig_trans"]
    assert trans["ai_diagnosis"] == sup.ANALYSIS_NO_HEADERS and trans["ai_checks"] == []
    failed = frame.loc["al_failed_ai"]
    assert not failed["ai_has_analysis"] and failed["ai_diagnosis"] == "summary al_failed_ai", "no OK analysis: the alert's summary"


def test_the_frame_is_rebuilt_when_a_file_changes(world):
    assert len(frame_v2.alert_frame("cda")) == 6
    path = world.alerts_dir() / "alerts.parquet"
    rows = pd.read_parquet(path)
    sup.write_parquet(path, rows.iloc[:4])
    assert len(frame_v2.alert_frame("cda")) == 4


def test_a_client_with_no_alert_files_has_an_empty_frame_with_every_column(world):
    for path in store.alert_files("cda", store.ALERTS):
        path.unlink()
    store.clear_caches()
    frame_v2.clear_caches()
    frame = frame_v2.alert_frame("cda")
    assert frame.empty and list(frame.columns) == frame_v2.FRAME_COLUMNS


# ----------------------------------------------------------------------------- the loaders
def test_loaders_serve_the_v2_frame_for_a_released_client(world):
    scope = loaders.load_alerts_for_scope("cda")
    assert len(scope) == 6
    narrowed = loaders.load_alerts_for_scope("cda", units=["T_20"], start_date="2026-11-11", end_date="2026-11-12")
    assert sorted(narrowed["FusionID"]) == ["al_sig_late"]
    assert loaders.load_alert_units("cda") == ["T_18", "T_20"]
    assert loaders.latest_alert_timestamp("cda") == pd.Timestamp("2026-11-13 13:00")
    assert loaders.client_has_alert_partitions("cda") is True
    assert loaders.load_alert_by_id("cda", "al_multi")["FusionID"].tolist() == ["al_multi"]
    assert loaders.load_alert_by_id("cda", "al_nope").empty
    index = loaders.load_alert_index("cda")
    assert list(index.columns) == readers.INDEX_COLUMNS and len(index) == 6
    assert loaders.load_alerts_since("cda", pd.Timestamp("2026-11-12"))["FusionID"].tolist() == ["al_failed_ai", "al_sig_trans", "al_sig_late"]


def test_a_unit_filter_hides_units_from_the_v2_loaders_too(world, unit_filter_config):
    from src.data import unit_filter

    unit_filter_config("enabled: true\nclients:\n  cda:\n    units: [T_20]\n")
    with unit_filter.viewing_as(admin=False):
        assert set(loaders.load_alerts_for_scope("cda")["UnitId"]) == {"T_20"}
        assert loaders.load_alert_units("cda") == ["T_20"]
        assert loaders.load_alert_by_id("cda", "al_multi").empty, "a direct link to a hidden unit's alert finds nothing"
        assert set(loaders.load_alert_index("cda")["UnitId"]) == {"T_20"}
        assert loaders.latest_alert_timestamp("cda") == pd.Timestamp("2026-11-13 13:00")
    with unit_filter.viewing_as(admin=True):
        assert loaders.load_alert_units("cda") == ["T_18", "T_20"]

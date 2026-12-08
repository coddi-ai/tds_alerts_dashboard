"""Alertas (Spec 1, change 4): the oil section is shown on every alert.

An alert that references a sample shows it, as before. Any other alert shows the unit's last sample
of the oil compartment of its component, reported on or before the alert date; or "Sin muestra".
"""

import pandas as pd
import pytest
import yaml
from dash import html

from src.data import alert_oil_sample as lookup
from src.i18n import forced_language


# --------------------------------------------------------------------------- helpers


def _oil(*rows):
    """Oil report rows; each is (unit, compartment, sampleNumber, sampleDate, reportDate, status)."""
    return pd.DataFrame([{
        "unitId": unit, "componentName": compartment, "componentNameNormalized": compartment.upper(),
        "machineName": "M-1", "sampleNumber": number, "sampleDate": pd.Timestamp(sampled),
        "reportDate": pd.Timestamp(reported), "report_status": status, "oilMeter": 310.0, "oilHourRange": "LT_1000",
    } for unit, compartment, number, sampled, reported, status in rows])


def _walk(component):
    yield component
    children = getattr(component, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            if hasattr(child, "children") or hasattr(child, "id"):
                yield from _walk(child)
    elif children is not None and (hasattr(children, "children") or hasattr(children, "id")):
        yield from _walk(children)


def _visible(component):
    if isinstance(component, str):
        return component
    if isinstance(component, (list, tuple)):
        return "\n".join(_visible(item) for item in component)
    return _visible(getattr(component, "children", []))


def _badges(component):
    """{badge text: bootstrap colour} of every badge in a component tree."""
    import dash_bootstrap_components as dbc

    return {_visible(node): node.color for node in _walk(component) if isinstance(node, dbc.Badge)}


# --------------------------------------------------------------------------- the compartment table


def test_capstone_maps_all_nineteen_components_to_the_only_compartment():
    table = {key: value for key, value in lookup.compartment_table().items() if key[0] == "capstone"}
    assert len(table) == 19
    assert set(table.values()) == {"MOTOR DIESEL"}
    assert lookup.oil_compartment("capstone", "motor", "cylinder_01") == "MOTOR DIESEL"
    assert lookup.oil_compartment("CAPSTONE", "Motor", "ENGINE_BANKS") == "MOTOR DIESEL"


def test_cda_maps_each_checked_pair_and_leaves_brakes_and_steering_unmapped():
    assert lookup.oil_compartment("cda", "Motor", "MOTOR") == "motor"
    assert lookup.oil_compartment("cda", "Tren de Fuerza", "TRANSMISION") == "transmision"
    assert lookup.oil_compartment("cda", "Tren de Fuerza", "CONVERTIDOR") == "convertidor"
    assert lookup.oil_compartment("cda", "Tren de Fuerza", "DIFERENCIAL TRASERO") == "diferencial trasero"
    # None of the six component values is a brake or steering part: a Frenos / Direccion pair is
    # never given a compartment because its component's name looks like one.
    for pair in (("Frenos", "MANDO FINAL TRASERO DERECHO"), ("Frenos", "MANDO FINAL TRASERO IZQUIERDO"),
                 ("Direccion", "TRANSMISION")):
        assert lookup.oil_compartment("cda", *pair) is None
    # The component alone is not the key: the same component under another system is another pair.
    assert lookup.oil_compartment("cda", "Direccion", "MOTOR") is None


def test_every_compartment_in_the_table_is_a_real_oil_compartment_when_the_data_is_available():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "data" / "oil" / "golden"
    checked = 0
    for client in ("capstone", "cda", "emin"):
        path = root / client / "classified.parquet"
        if not path.exists():
            continue
        real = {lookup._fold(name) for name in pd.read_parquet(path, columns=["componentName"])["componentName"].unique()}
        wanted = {lookup._fold(v) for (c, *_), v in lookup.compartment_table().items() if c == client and v}
        assert wanted <= real, (client, wanted - real)
        checked += 1
    if not checked:
        pytest.skip("no local oil data")


def test_the_table_is_never_matched_by_similarity():
    assert lookup.oil_compartment("emin", "Sistema de Motor", "Aceite Motor") == "motor"
    # Close names, different pairs: none of them is mapped.
    for component in ("Aceite Motor 2", "Aceite", "Motor", "Aceite del Motor"):
        assert lookup.oil_compartment("emin", "Sistema de Motor", component) is None
    assert lookup.oil_compartment("emin", "Equipo", "Aceite Motor") is None
    assert lookup.oil_compartment("enex", "motor", "MOTOR") is None  # a client without a table


def test_the_table_is_read_when_the_file_changes(tmp_path, monkeypatch):
    path = tmp_path / "table.yaml"
    path.write_text(yaml.safe_dump({"cda": {"Motor": {"MOTOR": "motor"}}}), encoding="utf-8")
    monkeypatch.setattr(lookup, "CONFIG_PATH", path)
    assert lookup.oil_compartment("cda", "Motor", "MOTOR") == "motor"
    path.write_text(yaml.safe_dump({"cda": {"Motor": {"MOTOR": "otro"}}}), encoding="utf-8")
    import os

    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 5_000_000_000))
    assert lookup.oil_compartment("cda", "Motor", "MOTOR") == "otro"


def test_a_missing_or_broken_table_leaves_every_component_unmapped(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(lookup, "CONFIG_PATH", tmp_path / "absent.yaml")
    assert lookup.oil_compartment("cda", "Motor", "MOTOR") is None
    broken = tmp_path / "broken.yaml"
    broken.write_text("cda:\n  Motor:\n    MOTOR: [1, 2]\n", encoding="utf-8")
    monkeypatch.setattr(lookup, "CONFIG_PATH", broken)
    assert lookup.oil_compartment("cda", "Motor", "MOTOR") is None
    assert any("not usable" in record.getMessage() for record in caplog.records)


# --------------------------------------------------------------------------- which sample


ALERT_DAY = pd.Timestamp("2026-11-20")


def test_the_last_sample_is_the_latest_sample_date_reported_by_the_alert_date():
    oil = _oil(
        ("T_15", "motor", "A", "2026-10-01", "2026-10-05", "Normal"),
        ("T_15", "motor", "B", "2026-11-10", "2026-11-12", "Alerta"),   # the one
        ("T_15", "motor", "C", "2026-11-15", "2026-11-25", "Anormal"),  # newer sample, reported after the alert
    )
    result = lookup.last_oil_sample(oil, "cda", "T_15", "Motor", "MOTOR", ALERT_DAY)
    assert result.sample["sampleNumber"] == "B" and result.reason == "" and result.compartment == "motor"


def test_a_sample_reported_after_the_alert_is_never_used():
    oil = _oil(("T_15", "motor", "C", "2026-11-18", "2026-11-21", "Normal"))
    result = lookup.last_oil_sample(oil, "cda", "T_15", "Motor", "MOTOR", ALERT_DAY)
    assert result.sample is None and result.reason == lookup.NOT_REPORTED and result.compartment == "motor"


def test_only_dates_are_compared_so_a_report_later_the_same_day_still_counts():
    oil = _oil(("T_15", "motor", "S", "2026-11-18", "2026-11-20 14:35:46", "Normal"))
    assert lookup.last_oil_sample(oil, "cda", "T_15", "Motor", "MOTOR", pd.Timestamp("2026-11-20")).sample is not None
    assert lookup.last_oil_sample(oil, "cda", "T_15", "Motor", "MOTOR", pd.Timestamp("2026-11-19")).sample is None


def test_a_tie_on_the_sample_date_goes_to_the_later_report():
    oil = _oil(
        ("T_15", "motor", "A", "2026-11-10", "2026-11-12", "Normal"),
        ("T_15", "motor", "B", "2026-11-10", "2026-11-14", "Alerta"),
    )
    assert lookup.last_oil_sample(oil, "cda", "T_15", "Motor", "MOTOR", ALERT_DAY).sample["sampleNumber"] == "B"
    assert lookup.last_oil_sample(oil.iloc[::-1], "cda", "T_15", "Motor", "MOTOR", ALERT_DAY).sample["sampleNumber"] == "B"


def test_the_sample_belongs_to_the_unit_and_the_compartment_of_the_alert():
    oil = _oil(
        ("T_16", "motor", "OTHER-UNIT", "2026-11-15", "2026-11-16", "Anormal"),
        ("T_15", "transmision", "OTHER-COMPARTMENT", "2026-11-15", "2026-11-16", "Anormal"),
        ("T_15", "motor", "MINE", "2026-11-01", "2026-11-02", "Normal"),
    )
    assert lookup.last_oil_sample(oil, "cda", "T_15", "Motor", "MOTOR", ALERT_DAY).sample["sampleNumber"] == "MINE"


def test_an_emin_alert_unit_with_a_hyphen_finds_the_underscore_unit_of_the_oil_report():
    oil = _oil(("BULL_031", "transmision", "X1", "2026-11-01", "2026-11-03", "Normal"))
    result = lookup.last_oil_sample(oil, "emin", "BULL-031", "Tren de Fuerza", "Aceite Transmisión", ALERT_DAY)
    assert result.sample["sampleNumber"] == "X1"
    # And zero padding does not split a unit either (the same rule the other views use).
    assert lookup.last_oil_sample(oil, "emin", "BULL-31", "Tren de Fuerza", "Aceite Transmisión", ALERT_DAY).sample is not None


def test_an_unmapped_component_has_no_compartment_and_the_reason_says_so():
    oil = _oil(("T_15", "motor", "A", "2026-11-01", "2026-11-02", "Normal"))
    result = lookup.last_oil_sample(oil, "cda", "T_15", "Frenos", "MANDO FINAL TRASERO DERECHO", ALERT_DAY)
    assert result.sample is None and result.compartment is None and result.reason == lookup.UNMAPPED


def test_no_oil_data_and_no_alert_date():
    assert lookup.last_oil_sample(pd.DataFrame(), "cda", "T_15", "Motor", "MOTOR", ALERT_DAY).reason == lookup.NO_OIL_DATA
    oil = _oil(("T_15", "motor", "A", "2026-11-01", "2026-11-02", "Normal"))
    assert lookup.last_oil_sample(oil, "cda", "T_15", "Motor", "MOTOR", None).reason == lookup.NOT_REPORTED


def test_the_alert_date_is_the_local_day_the_header_shows():
    # 02:30 UTC on the 21st is still the 20th in Chile (UTC-3 in summer, UTC-4 in winter).
    assert lookup.alert_local_date("2026-11-21T02:30:00+00:00") == pd.Timestamp("2026-11-20")
    assert lookup.alert_local_date("2026-11-21 04:00:00") == pd.Timestamp("2026-11-21")
    assert lookup.alert_local_date(None) is None and lookup.alert_local_date("not a date") is None


def test_days_before_the_alert():
    assert lookup.days_before_alert("2026-11-09", ALERT_DAY) == 11
    assert lookup.days_before_alert(pd.Timestamp("2026-11-20 08:00"), ALERT_DAY) == 0
    assert lookup.days_before_alert(None, ALERT_DAY) is None


# --------------------------------------------------------------------------- the section


@pytest.fixture
def callbacks(monkeypatch):
    from dashboard.callbacks import alerts_callbacks as module

    # The charts are exercised on their own below; here only the section's own content matters.
    monkeypatch.setattr(module, "_oil_charts", lambda *args, **kwargs: html.Div("CHARTS"))
    return module


def _alert(**changes):
    return pd.Series({
        "FusionID": "F-1", "Timestamp": "2026-11-20T15:00:00", "UnitId": "T_15", "sistema": "Motor",
        "componente": "MOTOR", "Trigger_type": "Telemetria", "TribologyID": None, **changes,
    })


def _serve(monkeypatch, callbacks, oil):
    monkeypatch.setattr(callbacks, "load_oil_classified", lambda client: oil.copy())


def test_a_telemetry_alert_shows_the_last_sample_with_its_status_and_dates(monkeypatch, callbacks):
    _serve(monkeypatch, callbacks, _oil(("T_15", "motor", "R120-1", "2026-11-09", "2026-11-12", "Normal")))
    section = callbacks.create_oil_evidence_section(_alert(), "cda")
    text = _visible(section)
    assert "Análisis de Aceite" in text
    badges = _badges(section)
    assert badges["Última muestra: Normal"] == "success"
    assert "ID Muestra: R120-1" in badges
    assert "Muestreo 09/11/2026 · 11 días antes de la alerta" in badges
    assert "Informe 12/11/2026" in badges
    assert "Horas Aceite: 310.0h" in badges and "Aceite Fresco (<1000h)" in badges
    assert "CHARTS" in text
    assert "Estado:" not in text  # that wording is the referenced sample's


@pytest.mark.parametrize("status,color", [("Normal", "success"), ("Alerta", "warning"), ("Anormal", "danger")])
def test_the_status_badge_colours_are_green_amber_and_red(monkeypatch, callbacks, status, color):
    _serve(monkeypatch, callbacks, _oil(("T_15", "motor", "S", "2026-11-09", "2026-11-12", status)))
    badges = _badges(callbacks.create_oil_evidence_section(_alert(), "cda"))
    assert badges[f"Última muestra: {status}"] == color


def test_alerta_is_amber_for_a_referenced_sample_too(monkeypatch, callbacks):
    _serve(monkeypatch, callbacks, _oil(("T_15", "motor", "R120-1", "2026-11-09", "2026-11-12", "Alerta")))
    section = callbacks.create_oil_evidence_section(_alert(Trigger_type="Mixto", TribologyID="R120-1"), "cda")
    assert _badges(section)["Estado: Alerta"] == "warning"


def test_a_referenced_sample_is_shown_as_before_and_not_replaced_by_the_last_one(monkeypatch, callbacks):
    _serve(monkeypatch, callbacks, _oil(
        ("T_15", "motor", "R120-1", "2026-10-01", "2026-10-03", "Anormal"),   # the referenced one
        ("T_15", "motor", "R120-2", "2026-11-09", "2026-11-12", "Normal"),    # the last one
    ))
    section = callbacks.create_oil_evidence_section(_alert(Trigger_type="Mixto", TribologyID="R120-1"), "cda")
    badges = _badges(section)
    assert badges["Estado: Anormal"] == "danger" and "ID Muestra: R120-1" in badges
    assert not any(text.startswith("Última muestra") for text in badges)
    assert not any(text.startswith("Muestreo") for text in badges)  # no new date chips on a referenced sample


def test_a_referenced_sample_that_cannot_be_found_keeps_its_warning_and_gets_no_substitute(monkeypatch, callbacks):
    _serve(monkeypatch, callbacks, _oil(("T_15", "motor", "R120-2", "2026-11-09", "2026-11-12", "Normal")))
    section = callbacks.create_oil_evidence_section(_alert(Trigger_type="Mixto", TribologyID="R120-9"), "cda")
    text = _visible(section)
    assert "Reporte no encontrado para muestra: R120-9" in text
    assert "Última muestra" not in text and "R120-2" not in text


def test_a_sample_reported_after_the_alert_is_not_shown(monkeypatch, callbacks):
    _serve(monkeypatch, callbacks, _oil(
        ("T_15", "motor", "OLD", "2026-10-01", "2026-10-03", "Normal"),
        ("T_15", "motor", "NEW", "2026-11-18", "2026-11-23", "Anormal"),
    ))
    text = _visible(callbacks.create_oil_evidence_section(_alert(), "cda"))
    assert "ID Muestra: OLD" in text and "NEW" not in text and "Última muestra: Normal" in text


def test_an_unmapped_component_shows_sin_muestra_with_its_reason_and_reads_no_oil(monkeypatch, callbacks):
    monkeypatch.setattr(callbacks, "load_oil_classified", lambda client: pytest.fail("no compartment, no oil needed"))
    section = callbacks.create_oil_evidence_section(
        _alert(sistema="Frenos", componente="MANDO FINAL TRASERO DERECHO"), "cda")
    assert _badges(section)["Sin muestra"] == "secondary"
    assert "Sin muestra: componente sin compartimento de aceite asociado" in _visible(section)
    assert "CHARTS" not in _visible(section)


def test_a_mapped_component_with_nothing_reported_yet_says_so(monkeypatch, callbacks):
    _serve(monkeypatch, callbacks, _oil(("T_15", "motor", "S", "2026-11-18", "2026-11-23", "Normal")))
    section = callbacks.create_oil_evidence_section(_alert(), "cda")
    assert _badges(section)["Sin muestra"] == "secondary"
    assert "Sin muestra: no hay muestras informadas a la fecha de la alerta" in _visible(section)


def test_an_emin_bull_unit_finds_its_oil_samples(monkeypatch, callbacks):
    _serve(monkeypatch, callbacks, _oil(("BULL_031", "transmision", "2610005", "2026-10-30", "2026-11-02", "Alerta")))
    alert = _alert(UnitId="BULL-031", sistema="Tren de Fuerza", componente="Aceite Transmisión", TribologyID="")
    badges = _badges(callbacks.create_oil_evidence_section(alert, "emin"))
    assert badges["Última muestra: Alerta"] == "warning" and "ID Muestra: 2610005" in badges


def test_the_texts_come_from_the_catalog_in_both_languages(monkeypatch, callbacks):
    _serve(monkeypatch, callbacks, _oil(("T_15", "motor", "S", "2026-11-09", "2026-11-12", "Alerta")))
    with forced_language("en"):
        section = callbacks.create_oil_evidence_section(_alert(), "cda")
        unmapped = callbacks.create_oil_evidence_section(_alert(sistema="Frenos", componente="MANDO FINAL TRASERO DERECHO"), "cda")
    badges = _badges(section)
    assert "Last sample: Alert" in badges and "Sampled 09/11/2026 · 11 days before the alert" in badges
    assert "No sample: the component has no associated oil compartment" in _visible(unmapped)


# --------------------------------------------------------------------------- the charts


def test_missing_limits_or_essays_only_replace_the_charts(monkeypatch, tmp_path):
    from dashboard.callbacks import alerts_callbacks as module

    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))   # no essays_elements.xlsx here
    monkeypatch.setattr(module, "load_oil_classified", lambda client: _oil(("T_15", "motor", "S", "2026-11-09", "2026-11-12", "Normal")))
    section = module.create_oil_evidence_section(_alert(), "cda")
    text = _visible(section)
    assert "Última muestra: Normal" in text and "ID Muestra: S" in text    # the sample is still described
    assert "essays_elements" in text                                       # and the charts carry the warning
    # The same holds for a referenced sample.
    referenced = module.create_oil_evidence_section(_alert(Trigger_type="Mixto", TribologyID="S"), "cda")
    assert "Estado: Normal" in _visible(referenced) and "essays_elements" in _visible(referenced)


def _prepare_chart_inputs(monkeypatch, tmp_path, module, captured):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    (tmp_path / "oil").mkdir()
    (tmp_path / "oil" / "essays_elements.xlsx").write_bytes(b"")
    limits_file = tmp_path / "limits.parquet"
    limits_file.write_bytes(b"")
    monkeypatch.setattr(module, "load_essays_mapping", lambda path: pd.DataFrame())
    monkeypatch.setattr("src.data.loaders.load_stewart_limits_four", lambda path: {"cda": {"M-1": {"MOTOR": {"Hierro": {}}}}})

    class _Settings:
        def get_stewart_limits_four_path(self, client):
            return limits_file

    monkeypatch.setattr("config.settings.get_settings", lambda: _Settings())
    monkeypatch.setattr(module, "build_oil_radar_view", lambda *args, **kwargs: html.Div("RADAR"))

    def tendencia(history, limits, hour_range, start_date, end_date):
        captured.update(start=start_date, end=end_date, samples=list(history["sampleNumber"]))
        return [html.Div("TENDENCIA")]

    monkeypatch.setattr(module, "_build_oil_tendencia_view", tendencia)


def test_tendencia_extends_its_range_to_a_last_sample_older_than_the_default(monkeypatch, tmp_path):
    from dashboard.callbacks import alerts_callbacks as module

    captured = {}
    _prepare_chart_inputs(monkeypatch, tmp_path, module, captured)
    oil = _oil(
        ("T_15", "motor", "OLD", "2025-01-10", "2025-01-12", "Normal"),   # more than 12 months before the history's end
        ("T_15", "motor", "NEW", "2026-11-25", "2026-11-26", "Normal"),   # reported after the alert: only in the history
    )
    chart = module._oil_charts(oil, oil.iloc[0], "cda", extend_to=oil.iloc[0]["sampleDate"])
    assert captured["end"] == "2026-11-25" and captured["start"] == "2025-01-10"
    assert captured["samples"] == ["OLD", "NEW"]   # the history of the unit and compartment, as today
    assert "RADAR" in _visible(chart) and "TENDENCIA" in _visible(chart)


def test_tendencia_keeps_its_default_range_when_the_sample_is_inside_it(monkeypatch, tmp_path):
    from dashboard.callbacks import alerts_callbacks as module

    captured = {}
    _prepare_chart_inputs(monkeypatch, tmp_path, module, captured)
    oil = _oil(("T_15", "motor", "S", "2026-09-10", "2026-09-12", "Normal"), ("T_15", "motor", "T", "2026-11-25", "2026-11-26", "Normal"))
    module._oil_charts(oil, oil.iloc[0], "cda", extend_to=oil.iloc[0]["sampleDate"])
    assert captured["start"] == "2025-11-25" and captured["end"] == "2026-11-25"
    module._oil_charts(oil, oil.iloc[0], "cda")   # a referenced sample: no extension at all
    assert captured["start"] == "2025-11-25"


# --------------------------------------------------------------------------- the whole detail view


def test_a_telemetry_alert_in_the_detail_view_shows_the_oil_section_without_becoming_multitechnical(monkeypatch, callbacks):
    row = pd.DataFrame([{
        "FusionID": "F-1", "Timestamp": "2026-11-20T15:00:00", "UnitId": "T_15", "sistema": "Motor",
        "componente": "MOTOR", "Trigger_type": "Telemetria", "TribologyID": None, "mensaje_ia": "",
        "Trigger_Var": "['EngCoolTemp']", "Semana_Resumen_Mantencion": None,
        "has_telemetry": True, "has_tribology": False, "has_maintenance": False,
    }])
    monkeypatch.setattr(callbacks, "load_alert_by_id", lambda client, fusion_id: row)
    monkeypatch.setattr(callbacks, "create_telemetry_evidence_section", lambda *args: html.Div("TELEMETRY-SECTION"))
    _serve(monkeypatch, callbacks, _oil(("T_15", "motor", "S", "2026-11-09", "2026-11-12", "Normal")))
    detail = callbacks.update_detail_view("F-1", "cda", None)
    text = _visible(detail)
    assert "TELEMETRY-SECTION" in text and "Última muestra: Normal" in text
    # Order: the alert, the telemetry evidence, then the oil section.
    assert text.index("TELEMETRY-SECTION") < text.index("Análisis de Aceite")
    # The alert's sources are what the data says: telemetry only, no oil chip, still "Telemetría".
    header = _visible(detail.children[0])
    assert "Telemetría" in header and "Tribología" not in header and "Multitécnica" not in header

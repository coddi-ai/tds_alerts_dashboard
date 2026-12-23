"""Monitoreo > Operación y rendimiento (OP-PE): week discovery, the rules of the panels
(src/data/operation_performance.py), the figures, the tab layouts, the callbacks and the
registration of the service."""

import json
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import pytest

from src.data import operation_performance as op

CLIENT = "TESTCO"


# ------------------------------------------------------------------------------------------------
# Fixture: a client with two complete weeks and one still being written (no manifest)
# ------------------------------------------------------------------------------------------------

def _camiones(week):
    rows = [
        # unidad, flota, iv_rel, iv, climbs, decision, cause, lost vs fleet, lost vs curve, ranking
        ("T1", "F1", 1.04, 1.06, 40, op.CONFORME, None, 2.0, 1.0, 1),
        ("T2", "F1", 0.98, 0.99, 35, op.SEGUIMIENTO, "Sin causa en señales (camino, tráfico o carga)", 8.0, 6.0, 2),
        ("T3", "F1", 0.94, 0.95, 30, op.REVISAR, "Turbo / admisión (presión de turbo baja)", 20.5, 15.0, 3),
        ("T4", "F2", 1.01, 0.97, 25, op.CONFORME, None, 1.0, 0.0, 1),
        ("T5", "F2", 0.99, 1.00, 4, op.SIN_DATOS, None, 0.5, 0.0, 2),
    ]
    frame = pd.DataFrame(rows, columns=["unidad", "flota", "iv_rel_p50", "iv_p50", "pasadas_capacidad", "decision",
                                        "causa_principal", "min_perdidos_flota", "min_perdidos_curva", "ranking"])
    frame["pasadas_bajo_1"] = [0.1, 0.5, 0.8, 0.6, 0.4]
    frame["semana"] = week
    return frame


def _pasadas(day):
    rows = []
    model = {"T1": "M1", "T2": "M1", "T3": "M1", "T4": "M2", "T5": "M2"}
    for i, unit in enumerate(["T1", "T2", "T3", "T4", "T5"]):
        flota = "F1" if model[unit] == "M1" else "F2"
        # loaded full-throttle climbs on the main ramp (S1) and one on S2
        for k in range(3):
            rows.append(dict(unidad=unit, flota=flota, modelo=model[unit], sentido="subida", estado="cargado",
                             capacidad=True, rampa_id="S1", dia=day, turno="día", pend_pct=8.0, dist_m=500.0,
                             v_kmh=12.0 + i + k, gvw_t=380.0, fuerza_req_t=36.0, iv=1.0 - 0.02 * i, iv_rel=1.0 - 0.02 * i,
                             hp_pendiente=2000.0 + 10 * i, v_max_retardo_kmh=None, curva_retardo=None,
                             exceso_retardo=False, bajo_flota=unit == "T3", payload_t_media=200.0,
                             causa="Turbo / admisión (presión de turbo baja)" if unit == "T3" else None))
        rows.append(dict(rows[-1], rampa_id="S2", bajo_flota=False, causa=None))
        # not in the base population: empty climb, not full throttle, a descent
        rows.append(dict(rows[-1], estado="vacío", rampa_id="S2"))
        rows.append(dict(rows[-1], estado="cargado", capacidad=False, rampa_id="S2"))
        rows.append(dict(rows[-1], sentido="bajada", rampa_id="B1", capacidad=False, v_max_retardo_kmh=30.0,
                         v_kmh=32.0 if unit == "T1" else 25.0, curva_retardo="continuo",
                         exceso_retardo=unit == "T1", iv=None, iv_rel=None, hp_pendiente=None))
    # one slow climb of T2 without engine cause
    rows.append(dict(rows[0], unidad="T2", bajo_flota=True, causa="Sin causa en señales (camino, tráfico o carga)"))
    frame = pd.DataFrame(rows)
    frame["dia"] = pd.to_datetime(frame["dia"]).dt.date
    frame["pasada_id"] = [f"{u}_{i:03d}" for i, u in enumerate(frame["unidad"])]
    # Two passes per trip, in each unit's order: 3 trips with a loaded climb (T2: 4, its extra climb).
    frame["viaje"] = frame.groupby("unidad").cumcount() // 2 + 1
    frame["dur_s"] = 100.0
    frame["carga_motor_pct_media"] = [80.0 if u == "T3" else 95.0 for u in frame["unidad"]]
    return frame


RAMP_START = {"S1": (-26.50, -70.30), "S2": (-26.52, -70.30), "B1": (-26.51, -70.31)}


def _tramos(pasadas):
    """Four 100 m segments per pass along its ramp; T3 is 20 % slower than the others."""
    rows = []
    for p in pasadas.itertuples():
        lat0, lon0 = RAMP_START[p.rampa_id]
        for k in range(4):
            rows.append(dict(pasada_id=p.pasada_id, tramo=10 + k, lat=lat0 - 0.001 * k, lon=lon0 - 0.0005 * k,
                             pend_pct=6.0 + k, v_kmh=(12.0 if p.unidad == "T3" else 15.0) - 0.5 * k,
                             carga_motor_pct_media=80.0 if p.unidad == "T3" else 95.0, rpm_media=1700.0 + 10 * k))
    return pd.DataFrame(rows)


def _camion_dia(days, iv_rel_t3):
    rows = []
    for day in days:
        for unit, flota in (("T1", "F1"), ("T2", "F1"), ("T3", "F1"), ("T4", "F2"), ("T5", "F2")):
            rows.append(dict(flota=flota, unidad=unit, dia=day, pasadas=10,
                             iv_rel_p50=iv_rel_t3 if unit == "T3" else 1.0, iv_p50=1.0, hp_pendiente_p50=2000.0,
                             eficiencia_p50=0.8, payload_t_media=None))
    frame = pd.DataFrame(rows)
    frame["dia"] = pd.to_datetime(frame["dia"]).dt.date
    return frame


def _rampas(week):
    return pd.DataFrame([
        dict(rampa_id="S1", sentido="subida", pasadas=15, camiones=5, lat0=-26.50, lon0=-70.30, lat1=-26.51,
             lon1=-70.31, orden=1, nombre="Subida 8,0 % · 0,5 km", semana=week),
        dict(rampa_id="B1", sentido="bajada", pasadas=5, camiones=5, lat0=-26.51, lon0=-70.31, lat1=-26.52,
             lon1=-70.32, orden=2, nombre="Bajada 6,0 % · 0,6 km", semana=week),
        dict(rampa_id="S2", sentido="subida", pasadas=5, camiones=5, lat0=-26.52, lon0=-70.30, lat1=-26.53,
             lon1=-70.31, orden=3, nombre="Subida 7,0 % · 0,4 km", semana=week),
    ])


def _curvas():
    rows = []
    for model in ("M1", "M2"):
        for v in range(1, 40):
            rows.append(dict(v_kmh=float(v), fuerza_t=900.0 / v, marcha=0, modelo=model, tipo="propulsión",
                             curva=f"{model} propulsión", largo_max_m=None))
        rows.append(dict(v_kmh=20.0, fuerza_t=30.0, marcha=0, modelo=model, tipo="retardo",
                         curva=f"{model} retardo", largo_max_m=None))
    return pd.DataFrame(rows)


def _escape():
    rows = []
    for unit, flota in (("T1", "F1"), ("T3", "F1")):
        for c in range(1, 17):
            value = 5.0
            if unit == "T3" and c == 4:
                value = 45.0
            if unit == "T1" and c == 9:
                value = 400.0     # dropped reading
            rows.append(dict(flota=flota, unidad=unit, cilindro=f"{c:02d}", desv_cilindro_c=value, patron_flota_c=0.0,
                             desv_vs_flota_c=value, sensor_sospechoso=abs(value) > 150, alerta=abs(value) > 30,
                             pasadas=10))
    return pd.DataFrame(rows)


def _calidad(days):
    rows = []
    for day in days:
        for unit in ("T1", "T2", "T3", "T4", "T5"):
            rows.append(dict(unidad=unit, dia=day, horas_con_datos=20, horas_con_gps=0 if unit == "T5" else 18,
                             horas_en_movimiento=12.0, sin_gps=unit == "T5"))
    frame = pd.DataFrame(rows)
    frame["dia"] = pd.to_datetime(frame["dia"]).dt.date
    return frame


def _verificacion(week):
    """The pipeline's verification of causes (rules 0.2-motor and later): T3 with a confirmed, a supported and a
    partial cause; T1 with everything ruled out; T4 slow with no engine cause that explains it."""
    def row(unidad, flota, hipotesis, causa, veredicto, telemetria="—", aceite="—", desde="", nota=""):
        return dict(semana=week, unidad=unidad, flota=flota, hipotesis=hipotesis, causa=causa, veredicto=veredicto,
                    orden=op.VERDICTS.index(veredicto), telemetria=telemetria, aceite=aceite, desde=desde, nota=nota)
    return pd.DataFrame([
        row("T3", "F1", "temperatura", "Derrateo por temperatura", op.APOYADA,
            "Temperatura del refrigerante 87.3 vs 82.2 °C (p97)", desde="solo en la semana"),
        row("T3", "F1", "turbo", "Turbo / admisión de aire", op.CONFIRMADA,
            "Boost 128.9 vs 175.6 kPa (p0) · Salida turbo 218.5 vs 268.1 kPa (p0)",
            "Silicio 12.0 fuera de límite (21-may)", "crónico (ya en los 3 meses previos)"),
        row("T3", "F1", "filtro", "Filtro de aire restringido", op.PARCIAL, "Restricción 4.75 vs 3.58 kPa (p100)"),
        row("T1", "F1", "temperatura", "Derrateo por temperatura", op.DESCARTADA, "normal contra la flota"),
        row("T1", "F1", "turbo", "Turbo / admisión de aire", op.DESCARTADA, "normal contra la flota"),
        row("T4", "F2", op.NO_MECHANICAL_CAUSE, "Pérdida de rendimiento no justificada por la mecánica del motor",
            op.SIN_CAUSA_MECANICA, "1 de 1 causas del motor con datos y ninguna explica la pérdida",
            nota="revisar dato, operación y tren de potencia"),
        row("T4", "F2", "turbo", "Turbo / admisión de aire", op.DESCARTADA, "normal contra la flota"),
    ])


def _write_week(base, folder, *, manifest=True, iv_rel_t3=0.94, with_escape=False):
    gold = base / "gold" / folder
    silver = base / "silver" / folder
    gold.mkdir(parents=True)
    silver.mkdir(parents=True)
    week = op.Week.parse(folder)
    days = [week.monday, date.fromordinal(week.monday.toordinal() + 1)]
    # Written with the pipeline's own name for the best decision; load_week shows it as "Conforme".
    _camiones(folder).replace({"decision": {op.CONFORME: "Fondo de mina"}}).to_parquet(gold / "camiones.parquet")
    pasadas = _pasadas(days[0])
    pasadas.to_parquet(gold / "pasadas_eval.parquet")
    _tramos(pasadas).to_parquet(silver / "tramos.parquet")
    _camion_dia(days, iv_rel_t3).to_parquet(gold / "camion_dia.parquet")
    _rampas(folder).to_parquet(gold / "rampas.parquet")
    _curvas().to_parquet(gold / "curvas.parquet")
    if with_escape:
        _escape().to_parquet(gold / "escape.parquet")
        _verificacion(folder).to_parquet(gold / "verificacion.parquet")     # week 47 only: 46 predates it
    _calidad(days).to_parquet(silver / "calidad.parquet")
    if manifest:
        for folder_path in (gold, silver):
            (folder_path / "manifest.json").write_text(json.dumps({
                "cliente": "testco", "semana": week.iso, "carpeta": folder, "lunes": str(week.monday),
                "generado_utc": "2026-11-24T16:24:17+00:00",
            }), encoding="utf-8")


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    base = tmp_path / "operation-performance" / "testco"
    _write_week(base, "Week46Year2026", iv_rel_t3=0.99)
    _write_week(base, "Week47Year2026", with_escape=True)
    _write_week(base, "Week48Year2026", manifest=False)     # still being written
    yield tmp_path


@pytest.fixture
def week47(data_root):
    return op.load_week(CLIENT, op.Week(2026, 47))


@pytest.fixture(autouse=True)
def callbacks_as_admin(monkeypatch):
    """While the page is admin-only every callback re-checks the role on the server. These tests call the
    callbacks directly, with no request, as an admin would; the check itself is tested in "Admin only"."""
    from dashboard.callbacks import operation_performance_callbacks as cb

    monkeypatch.setattr(cb, "verified_is_admin", lambda: True)


# ------------------------------------------------------------------------------------------------
# Weeks
# ------------------------------------------------------------------------------------------------

def test_week_folder_names_parse_to_iso_weeks():
    week = op.Week.parse("Week47Year2026")
    assert (week.iso, week.folder) == ("2026-W47", "Week47Year2026")
    assert week.monday == date(2026, 11, 16) and week.sunday == date(2026, 11, 22)
    assert op.Week.parse("Week7Year2026").folder == "Week07Year2026"
    assert op.Week.parse("Week54Year2026") is None
    assert op.Week.parse("2026-W47") is None
    assert op.Week.parse(None) is None


def test_only_weeks_with_manifest_are_listed_oldest_first(data_root):
    assert [w.iso for w in op.available_weeks(CLIENT)] == ["2026-W46", "2026-W47"]
    assert op.latest_week(CLIENT).iso == "2026-W47"
    assert [w.iso for w in op.available_weeks("lower-case-unknown")] == []
    assert op.available_weeks("") == []


def test_a_client_folder_is_lower_case(data_root):
    assert op.available_weeks("testco") == op.available_weeks("TESTCO")


def test_load_week_reads_gold_and_silver_and_leaves_missing_tables_as_none(week47):
    assert len(week47.camiones) == 5
    assert week47.frenos is None and week47.potencia is None
    assert week47.escape is not None and week47.calidad is not None
    assert week47.manifest["semana"] == "2026-W47"
    assert pd.api.types.is_datetime64_any_dtype(week47.pasadas["dia"])
    assert week47.measured_payload
    assert week47.fleets == ["F1", "F2"]
    assert week47.models == ["M1", "M2"]


def test_loaded_tables_are_copies(week47):
    week47.camiones.drop(week47.camiones.index, inplace=True)
    assert len(op.load_week(CLIENT, op.Week(2026, 47)).camiones) == 5


# ------------------------------------------------------------------------------------------------
# Rules
# ------------------------------------------------------------------------------------------------

def test_base_population_is_loaded_full_throttle_climbs(week47):
    climbs = op.base_climbs(week47.pasadas)
    assert set(climbs["sentido"]) == {"subida"} and set(climbs["estado"]) == {"cargado"}
    assert climbs["capacidad"].all()
    assert len(climbs) == 5 * 4 + 1
    assert op.base_climbs(None).empty


def test_week_kpis(week47):
    kpis = op.week_kpis(week47.camiones, week47.pasadas)
    assert kpis["trucks"] == 5
    assert kpis["evaluated"] == 4          # "Sin datos suficientes" is not evaluated
    assert kpis["to_review"] == 1 and kpis["follow_up"] == 1
    assert kpis["lost_minutes"] == pytest.approx(32.0)
    assert kpis["iv_median"] == pytest.approx(op.base_climbs(week47.pasadas)["iv"].median())


def test_week_kpis_tie_performance_to_the_operation(week47):
    kpis = op.week_kpis(week47.camiones, week47.pasadas)
    climbs = op.base_climbs(week47.pasadas)
    assert kpis["trips"] == 4 * 3 + 4                       # T2 has one more trip with a loaded climb
    assert kpis["loss_per_trip_s"] == pytest.approx(32.0 * 60 / 16)
    # 21 full-throttle climbs of 100 s: the 32 minutes lost are 32 / 35 of that time
    assert kpis["lost_share"] == pytest.approx(32.0 / 35.0)
    assert kpis["km_loaded"] == pytest.approx(26 * 0.5)      # every loaded climb, at full throttle or not
    assert kpis["km_base"] == pytest.approx(21 * 0.5)
    assert kpis["iv_weighted"] == pytest.approx(climbs["iv"].mean())   # same distance: the plain mean
    assert kpis["tonnes"] == pytest.approx(5 * 4 * 200.0)    # one payload per loaded trip


def test_week_kpis_without_climbs():
    kpis = op.week_kpis(None, None)
    assert kpis["iv_median"] is None and kpis["trucks"] == 0
    assert kpis["trips"] == 0 and kpis["loss_per_trip_s"] is None and kpis["lost_share"] is None
    assert kpis["iv_weighted"] is None and kpis["tonnes"] is None


def test_unit_operation(week47):
    table = op.unit_operation(week47.pasadas, week47.camiones).set_index("unidad")
    t3 = table.loc["T3"]
    assert t3["viajes"] == 3 and t3["km_subida"] == pytest.approx(2.5)
    assert t3["carga_motor"] == pytest.approx(80.0) and table.loc["T1", "carga_motor"] == pytest.approx(95.0)
    assert t3["s_perdidos_viaje"] == pytest.approx(20.5 * 60 / 3)
    assert table.loc["T2", "viajes"] == 4
    # Without trip ids (an older pipeline) the per-trip figures are missing, not an error.
    bare = op.unit_operation(week47.pasadas.drop(columns=["viaje"]), week47.camiones)
    assert bare["viajes"].isna().all() and bare["s_perdidos_viaje"].isna().all()
    assert op.unit_operation(None, None).empty


@pytest.mark.parametrize("iv_rel, climbs, expected", [
    (1.00, 10, op.CONFORME), (1.05, 50, op.CONFORME), (0.99, 10, op.SEGUIMIENTO),
    (0.97, 10, op.SEGUIMIENTO), (0.969, 10, op.REVISAR), (1.10, 9, op.SIN_DATOS), (None, 30, op.SIN_DATOS),
])
def test_decision_thresholds(iv_rel, climbs, expected):
    assert op.decision_of(iv_rel, climbs) == expected


def test_every_decision_has_a_tier_from_the_shared_scale():
    from shared.severity import SEVERITY_TIERS

    assert set(op.DECISION_TIER) == set(op.DECISIONS)
    assert all(tier is None or tier in SEVERITY_TIERS for tier in op.DECISION_TIER.values())


def test_main_ramp_is_the_one_with_most_base_climbs(week47):
    options = op.ramp_options(week47.pasadas, week47.rampas)
    assert [o["rampa_id"] for o in options] == ["S1", "S2"]
    assert options[0] == {"rampa_id": "S1", "nombre": "Subida 8,0 % · 0,5 km", "pasadas": 16}
    assert op.main_ramp(week47.pasadas) == "S1"
    assert len(op.ramp_climbs(week47.pasadas, "S1")) == 16
    assert op.ramp_climbs(week47.pasadas, None).empty


def test_causes_count_slow_climbs_with_the_neutral_cause_last(week47):
    counts = op.cause_counts(week47.pasadas)
    assert counts.groupby("unidad")["pasadas"].sum().to_dict() == {"T3": 3, "T2": 1}
    assert counts["unidad"].iloc[0] == "T3"      # most passes first
    order = op.cause_order(counts)
    assert order[-1].startswith("Sin causa")
    assert op.is_neutral_cause("Fuera del motor (propulsión, carga o camino)")
    assert not op.is_neutral_cause("Motor: turbo / admisión")


def test_units_in_a_decision_worst_first(week47):
    assert op.units_in(week47.camiones, op.REVISAR) == ["T3"]
    assert op.units_in(None, op.REVISAR) == []


def test_fleet_filter_reaches_every_table(week47):
    f2 = op.filter_fleet(week47, "F2")
    assert set(f2.camiones["unidad"]) == {"T4", "T5"}
    assert set(f2.pasadas["unidad"]) == {"T4", "T5"}
    assert set(f2.calidad["unidad"]) == {"T4", "T5"}          # no `flota` column: through the units
    assert set(f2.curvas["modelo"]) == {"M2"}                 # the fleet's model curve only
    assert f2.escape.empty
    assert op.filter_fleet(week47, "all") is week47
    assert op.filter_fleet(week47, None) is week47


def test_descents_and_retarder_excess(week47):
    descents = op.descents(week47.pasadas)
    assert set(descents["sentido"]) == {"bajada"} and len(descents) == 5
    assert int(descents["exceso_retardo"].sum()) == 1


def test_low_efficiency_lists_trucks_below_1_at_nominal_load(week47):
    rows = op.low_efficiency(week47.camiones)
    assert rows["unidad"].tolist() == ["T3", "T4", "T2"]


def test_history_joins_every_complete_week(data_root):
    history = op.load_history(CLIENT)
    assert set(history["semana"]) == {"Week46Year2026", "Week47Year2026"}
    assert len(history) == 2 * 2 * 5                     # 2 weeks x 2 days x 5 trucks
    assert op.trend_metrics(history)[:2] == ["iv_rel_p50", "iv_p50"]
    assert "payload_t_media" not in op.trend_metrics(history)   # all empty: not offered
    assert set(op.load_history(CLIENT, "F2")["unidad"]) == {"T4", "T5"}


def test_unit_stress(week47):
    stress = op.unit_stress(week47.pasadas, week47.camiones).set_index("unidad")
    # The fixture has trips, distance, payload, engine load, grade; no power, rpm or fuel.
    assert op.stress_metrics(stress.reset_index()) == ["viajes", "km_rampa", "carga_t", "h_carga_alta",
                                                       "carga_motor", "carga_motor_cargado", "pend_subida"]
    assert stress.loc["T2", "viajes"] == 4 and stress.loc["T3", "viajes"] == 3
    assert stress.loc["T1", "km_rampa"] == pytest.approx(7 * 0.5)            # every ramp pass
    assert stress.loc["T1", "carga_t"] == pytest.approx(200.0)
    # Every T1 pass is at 95 % engine load (>= 90): 7 passes of 100 s; T3 runs at 80 %, never high.
    assert stress.loc["T1", "h_carga_alta"] == pytest.approx(700 / 3600)
    assert stress.loc["T3", "h_carga_alta"] == 0
    # Engine load on loaded climbs only (full throttle or not), time-weighted: T3 runs at 80 %.
    assert stress.loc["T1", "carga_motor_cargado"] == pytest.approx(95.0)
    assert stress.loc["T3", "carga_motor_cargado"] == pytest.approx(80.0)
    # Worked like its fleet on everything = index 1; T3's lower engine load puts it under.
    assert stress.loc["T3", "indice_estres"] < 1
    # The loaded engine load repeats `carga_motor`: shown, but not averaged into the index.
    ratios = []
    for metric in ["viajes", "km_rampa", "carga_t", "h_carga_alta", "carga_motor", "pend_subida"]:
        median = stress.groupby("flota")[metric].transform("median")
        ratios.append(stress[metric] / median.where(median > 0))
    assert stress["indice_estres"].tolist() == pytest.approx(pd.concat(ratios, axis=1).mean(axis=1).tolist())
    assert set(op.PERFORMANCE_METRICS) <= set(stress.columns)
    assert op.unit_stress(None, None).empty


def test_week_kpis_count_engine_hours_at_high_load(week47):
    kpis = op.week_kpis(week47.camiones, week47.pasadas)
    # T3 (80 %) never counts; the other four units: 7 passes each (T2: 8) of 100 s
    assert kpis["high_load_hours"] == pytest.approx((7 * 3 + 8) * 100 / 3600)
    assert kpis["high_load_top"][0] == "T2"
    assert 0 < kpis["high_load_share"] < 1


def test_performance_by_load_bins(week47):
    assert op.load_variables(week47.pasadas) == ["carga_t", "pend_pct", "carga_motor_pct_media"]
    bins = op.performance_by_load(week47.pasadas, "carga_motor_pct_media", "iv_p50", "T3", bins=2)
    assert len(bins) == 2 and bins["n"].sum() == 26                          # every loaded climb
    assert bins["unidad"].notna().sum() == 1                                  # T3 only in its own bin
    # The payload is the same on every climb: one value, no bins to draw.
    assert op.performance_by_load(week47.pasadas, "carga_t", "iv_p50").empty
    assert op.performance_by_load(None, "carga_t").empty


def test_weekly_history_stops_at_the_selected_week(data_root):
    history = op.load_weekly_history(CLIENT, op.Week(2026, 47))
    assert sorted(history["semana"].unique()) == ["Week46Year2026", "Week47Year2026"]
    assert op.CONFORME in set(history["decision"]) and "Fondo de mina" not in set(history["decision"])
    assert (history["mitad"] - history["lunes"]).dt.days.eq(3).all()
    assert set(op.load_weekly_history(CLIENT, op.Week(2026, 46))["semana"]) == {"Week46Year2026"}
    assert set(op.load_weekly_history(CLIENT, None, "F2")["flota"]) == {"F2"}
    assert op.load_weekly_history("NODATA").empty


def test_history_keeps_the_newest_week_for_a_repeated_day(data_root):
    base = data_root / "operation-performance" / "testco" / "gold"
    older = pd.read_parquet(base / "Week46Year2026" / "camion_dia.parquet")
    newer = pd.read_parquet(base / "Week47Year2026" / "camion_dia.parquet")
    pd.concat([older, newer.assign(iv_rel_p50=0.5)]).to_parquet(base / "Week46Year2026" / "camion_dia.parquet")
    history = op.load_history(CLIENT)
    assert not history.duplicated(["unidad", "dia"]).any()
    repeated = history[history["dia"].isin(pd.to_datetime(newer["dia"]))]
    assert set(repeated["semana"]) == {"Week47Year2026"}
    assert (repeated["iv_rel_p50"] != 0.5).all()


def test_escape_matrix_leaves_suspicious_sensors_out_of_the_scale(week47):
    matrix, suspicious = op.escape_matrix(week47.escape)
    assert matrix.index.tolist() == ["T3", "T1"]          # largest deviation first, suspicious not counted
    assert pd.isna(matrix.loc["T1", "09"]) and suspicious.loc["T1", "09"] == 400.0
    assert matrix.loc["T3", "04"] == 45.0
    assert suspicious.stack().dropna().size == 1


def test_quality_matrix(week47):
    matrix = op.quality_matrix(week47.calidad)
    assert matrix.shape == (5, 2)
    assert (matrix.loc["T5"] == 0).all()
    assert op.quality_matrix(None).empty


# ------------------------------------------------------------------------------------------------
# Figures
# ------------------------------------------------------------------------------------------------

def _unit_map_inputs(unit):
    week = op.load_week(CLIENT, op.Week(2026, 47))
    points, segments = op.ramp_map_data(CLIENT, op.Week(2026, 47))
    return segments, op.unit_stretches(points, unit, week.curvas), op.unit_ramp_table(week.pasadas, week.rampas, unit)


def test_unit_map_shows_one_ramp_when_selected(data_root):
    from dashboard.components import operation_performance_charts as charts

    segments, stretches, ramps = _unit_map_inputs("T1")
    figure = charts.unit_ramp_map_figure(segments, stretches, ramps, "T1", "iv", "S1")
    points = next(trace for trace in figure.data if trace.mode == "markers" and trace.marker.colorbar)
    assert set(points.customdata[:, 0]) == {"S1"}
    bands = [trace for trace in figure.data if trace.showlegend is not False and trace.name]
    used = [trace.name for trace in bands if any(v is not None for v in trace.lat)]
    assert used == [charts.t("opp.map.band.high")]                    # S1: 8 % median grade
    effort = charts.unit_ramp_map_figure(segments, stretches, ramps, "T1", "carga_motor", None)
    points = next(trace for trace in effort.data if trace.mode == "markers" and trace.marker.colorbar)
    assert points.marker.colorscale[0][1] == charts.EFFORT_SCALE[0][1]


def test_every_panel_figure_builds(week47, data_root):
    from dashboard.components import operation_performance_charts as charts

    figures = [
        charts.ranking_figure(week47.camiones, show_fleet=True),
        charts.causes_figure(op.cause_counts(week47.pasadas)),
        charts.lost_minutes_figure(week47.camiones),
        charts.escape_figure(week47.escape),
        charts.curve_figure(week47.pasadas, week47.curvas, "M1", ["T3"]),
        charts.ramp_box_figure(op.ramp_climbs(week47.pasadas, "S1"), week47.camiones),
        charts.ramp_map_figure(op.ramp_map_data(CLIENT, op.Week(2026, 47))[1], "pendiente"),
        charts.fleet_ramp_map_figure(op.ramp_map_data(CLIENT, op.Week(2026, 47))[1], "satelite", "S1"),
        charts.unit_history_figure(op.load_weekly_history(CLIENT, op.Week(2026, 47)), op.load_history(CLIENT),
                                   "T3", "iv_rel_p50", op.Week(2026, 47)),
        charts.unit_history_figure(op.load_weekly_history(CLIENT), op.load_history(CLIENT), "T3", "iv_p50"),
        charts.unit_ramp_map_figure(*_unit_map_inputs("T3"), "T3", "iv", None),
        charts.trend_figure(op.load_history(CLIENT), "iv_rel_p50", ["T3"]),
        charts.retarder_figure(week47.pasadas),
        charts.quality_figure(week47.calidad, "horas_con_datos"),
    ]
    for figure in figures:
        assert isinstance(figure, go.Figure)
        assert figure.data, figure.layout
        figure.to_json()


def test_missing_tables_give_a_message_not_an_error():
    from dashboard.components import operation_performance_charts as charts

    for figure in (charts.power_figure(None), charts.brakes_figure(None), charts.escape_figure(None),
                   charts.ranking_figure(None), charts.trend_figure(pd.DataFrame(), "iv_rel_p50"),
                   charts.retarder_figure(None), charts.quality_figure(None),
                   charts.fleet_ramp_map_figure(pd.DataFrame()),
                   charts.unit_history_figure(pd.DataFrame(), None, "T3"),
                   charts.unit_history_figure(op.load_weekly_history("NODATA"), None, None)):
        assert not figure.data and figure.layout.annotations


def charts_colors():
    from dashboard.components import operation_performance_charts as charts

    return charts.MAP_COLORS


def test_fleet_map_colors_each_stretch_by_its_speed(data_root):
    from dashboard.components import operation_performance_charts as charts

    segments = op.ramp_map_data(CLIENT, op.Week(2026, 47))[1]
    figure = charts.fleet_ramp_map_figure(segments, "satelite", "S1", "velocidad")
    path = next(trace for trace in figure.data if trace.mode == "markers" and trace.marker.colorbar)
    assert list(path.marker.color) == segments["v_kmh"].tolist()           # one speed per 100 m stretch
    assert path.marker.colorbar.title.text == charts.t("opp.map.colorbar_speed")
    assert path.marker.cmax - path.marker.cmin >= 4
    labels = next(trace for trace in figure.data if trace.mode == "markers+text")
    assert all(text.endswith("km/h") for text in labels.text)          # "S1 · 12,3 km/h"
    assert "v_kmh" in charts.ramp_demand(segments).columns
    assert charts.speed_range(pd.Series(dtype=float)) == (0.0, 1.0)


def test_fleet_map_puts_demand_under_the_fleet_performance(data_root):
    from dashboard.components import operation_performance_charts as charts

    segments = op.ramp_map_data(CLIENT, op.Week(2026, 47))[1]
    figure = charts.fleet_ramp_map_figure(segments, "satelite", "S1")
    # S1 stretches are 6, 7, 8, 9 %: its three 100 m links average 6.5, 7.5, 8.5 % -> bands mid, mid, high
    bands = {trace.name: trace for trace in figure.data if trace.showlegend}
    assert list(bands) == [charts.t(key) for _, key, _, _ in charts.DEMAND_BANDS]
    widths = [trace.line.width for trace in bands.values()]
    assert widths == sorted(widths)                                   # steeper: wider
    mid = bands[charts.t("opp.map.band.mid")]
    assert sum(v is None for v in mid.lat) >= 2
    performance = next(trace for trace in figure.data if trace.mode == "markers" and trace.marker.colorbar)
    assert list(performance.customdata[:, 0]).count("S1") == 4        # a click gives the ramp id
    labels = next(trace for trace in figure.data if trace.mode == "markers+text")
    assert all(" · " in text for text in labels.text)                 # "S1 · 0,96": the ramp and its IV
    assert figure.layout.showlegend
    assert charts.demand_band(5.9) == 0 and charts.demand_band(6.0) == 1 and charts.demand_band(12) == 3
    hardest = charts.ramp_demand(segments)
    assert hardest["pend_pct"].is_monotonic_decreasing


def test_unit_history_is_a_3_day_moving_mean_against_the_fleet_median(data_root):
    from dashboard.components import operation_performance_charts as charts

    weekly = op.load_weekly_history(CLIENT, op.Week(2026, 47))
    daily = op.load_history(CLIENT)
    figure = charts.unit_history_figure(weekly, daily, "T3", "iv_rel_p50", op.Week(2026, 47))
    assert [trace.mode for trace in figure.data] == ["lines", "lines"]      # no band, no points
    fleet, unit = figure.data
    # T3's days: 0,99 (week 46) and 0,94 (week 47), two days each; 3-day window, equal weights.
    assert list(unit.y) == pytest.approx([0.99, 0.99, 0.94, 0.94])
    # F1's daily median is 1,00 every day (T1, T2 at 1,00; T3 lower).
    assert list(fleet.y) == pytest.approx([1.0] * 4)
    assert list(figure.layout.xaxis.ticktext) == [charts.t("opp.axis.week_short", n=46),
                                                  charts.t("opp.axis.week_short", n=47)]
    assert figure.layout.shapes                                        # thresholds and the shaded week
    # A day with more climbs weighs more in the moving mean.
    days = pd.DataFrame({"dia": pd.to_datetime(["2026-11-16", "2026-11-17"]), "iv_rel_p50": [1.0, 0.9],
                         "pasadas": [30, 10]})
    assert charts._rolling(days, "iv_rel_p50").iloc[-1] == pytest.approx((30 * 1.0 + 10 * 0.9) / 40)


def test_ranking_colors_follow_the_decision(week47):
    from dashboard.components import operation_performance_charts as charts
    from shared.severity import SEVERITY_TIERS

    figure = charts.ranking_figure(week47.camiones)
    colors = {trace.name: trace.marker.color for trace in figure.data}
    assert colors[op.REVISAR] == SEVERITY_TIERS["alto"]["fill"]
    assert colors[op.CONFORME] == SEVERITY_TIERS["bajo"]["fill"]
    # highest relative IV on top: the category array runs bottom to top
    assert list(figure.layout.yaxis.categoryarray)[-1] == "T1"


def test_curve_highlights_only_trucks_of_the_model(week47):
    from dashboard.components import operation_performance_charts as charts

    figure = charts.curve_figure(week47.pasadas, week47.curvas, "M1", ["T3", "T4"])
    names = [trace.name for trace in figure.data]
    assert any("T3" in name for name in names)
    assert not any("T4" in name for name in names)       # T4 is an M2 truck
    assert figure.layout.yaxis.type == "log"


def test_numbers_follow_the_language():
    from dashboard.components import operation_performance_charts as charts
    from src.i18n import forced_language

    with forced_language("es"):
        assert charts.fmt(1234.567) == "1.234,57" and charts.separators() == ",."
    with forced_language("en"):
        assert charts.fmt(1234.567) == "1,234.57" and charts.separators() == ".,"
    assert charts.fmt(None) == "—" and charts.fmt(float("nan")) == "—"


# ------------------------------------------------------------------------------------------------
# Layout and callbacks
# ------------------------------------------------------------------------------------------------

def _walk(component):
    yield component
    children = getattr(component, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    elif children is not None and not isinstance(children, str):
        yield from _walk(children)


def _ids(component):
    return {node.id for node in _walk(component) if isinstance(getattr(node, "id", None), str)}


def test_page_layout_has_its_filters_and_source_slot():
    from dashboard.tabs import tab_operation_performance as tab

    ids = _ids(tab.create_layout())
    assert {"opp-week", "opp-fleet", "opp-page-content", "opp-source-status", "opp-week-caption"} <= ids
    assert "opp-view" in ids                      # the open view survives a rebuild of the page


FLEET_IDS = {
    "opp-fleet-view", "opp-fleet-graph", "opp-fleet-graph-wrap", "opp-fleet-how", "opp-fleet-table",
    "opp-fleet-sort", "opp-fleet-more", "opp-fleet-more-wrap", "opp-fleet-more-label",
    "opp-scatter-x", "opp-scatter-x-wrap", "opp-map", "opp-map-base", "opp-map-caption", "opp-ramp-select", "opp-ramp-metric", "opp-ramp-graph",
    "opp-ramp-caption", "opp-ramp-how", "opp-map-color", "opp-map-how",
}
# Off the page in this version (their figures stay in operation_performance_charts.py).
HIDDEN_IDS = {"opp-ranking-graph", "opp-go-unit", "opp-decision-table", "opp-decision-filter", "opp-stress-graph",
              "opp-stress-view", "opp-curve-units", "opp-history-metric", "opp-unit-map-base", "opp-scatter-graph",
              "opp-heatmap-graph", "opp-scatter-y", "opp-scatter-y-wrap", "opp-heatmap-extra",
              "opp-heatmap-extra-wrap"}
UNIT_IDS = {
    "opp-unit", "opp-unit-focus", "opp-curve-graph", "opp-curve-caption", "opp-history-graph",
    "opp-history-caption", "opp-unit-map", "opp-unit-map-color", "opp-unit-map-caption", "opp-unit-ramps",
    "opp-unit-ramp",
}
PAGE_IDS = FLEET_IDS | UNIT_IDS | {"opp-view-tabs"}


def _view(page, value):
    tabs = next(n for n in _walk(page) if getattr(n, "id", None) == "opp-view-tabs")
    return next(tab for tab in tabs.children if tab.value == value)


@pytest.mark.parametrize("fleet", [None, "F1", "F2"])
def test_the_page_builds_with_every_control_its_callbacks_read(week47, fleet):
    from dashboard.tabs import tab_operation_performance as tab

    page = tab.build_page(op.filter_fleet(week47, fleet), all_fleets=fleet is None)
    assert PAGE_IDS <= _ids(page)
    assert not HIDDEN_IDS & _ids(page)


def test_fleet_and_unit_evidence_are_two_views(week47):
    from dashboard.tabs import tab_operation_performance as tab

    page = tab.build_page(week47, all_fleets=True)
    assert FLEET_IDS <= _ids(_view(page, "flota")) and not UNIT_IDS & _ids(_view(page, "flota"))
    assert UNIT_IDS <= _ids(_view(page, "unidad")) and not FLEET_IDS & _ids(_view(page, "unidad"))
    tabs = next(n for n in _walk(page) if getattr(n, "id", None) == "opp-view-tabs")
    assert tabs.value == "flota"
    assert next(n for n in _walk(tab.build_page(week47, True, "unidad"))
                if getattr(n, "id", None) == "opp-view-tabs").value == "unidad"
    assert next(n for n in _walk(tab.build_page(week47, True, "nope"))
                if getattr(n, "id", None) == "opp-view-tabs").value == "flota"


def test_the_week_figures_are_operational(week47):
    from dashboard.tabs import tab_operation_performance as tab
    from src.i18n import t

    # The week's figures sit inside the fleet view.
    fleet = _view(tab.build_page(week47, all_fleets=True), "flota")
    labels = [n.children for n in _walk(fleet) if getattr(n, "className", None) == "kpi-label"]
    # Minutes lost first, the fleet's speed index second.
    assert labels == [t("opp.kpi.lost_minutes"), t("opp.kpi.iv_fleet"), t("opp.kpi.high_load"), t("opp.kpi.distance")]
    # Week 47 against week 46 (the fixture's only earlier week): each tile carries its change.
    chips = [n.children for n in _walk(fleet) if getattr(n, "className", None) == "kpi-chip"
             and t("opp.kpi.vs_week", n=46) in str(n.children)]
    assert len(chips) == 4


def test_the_page_opens_on_the_worst_unit(week47):
    from dashboard.tabs import tab_operation_performance as tab

    page = tab.build_page(week47, all_fleets=True)
    unit = next(n for n in _walk(page) if getattr(n, "id", None) == "opp-unit")
    assert unit.value == "T3" == op.default_unit(week47.camiones)


def test_diagnosis_trend_descent_and_quality_are_off_the_page(week47):
    from dashboard.tabs import tab_operation_performance as tab
    from src.i18n import t

    titles = {n.children for n in _walk(tab.build_page(week47, True))
              if "opp-panel__title" in str(getattr(n, "className", ""))}
    texts = " | ".join(titles)
    for key in ("opp.panel.causes.title", "opp.panel.lost.title", "opp.panel.escape.title",
                "opp.panel.trend.title", "opp.panel.retarder.title", "opp.panel.quality.title"):
        assert t(key) not in texts, key
    assert t("opp.panel.ranking.title") not in texts
    assert {t("opp.panel.heatmap.title"), t("opp.panel.map.title")} <= set(titles)


def test_weeks_callback_lists_newest_first(data_root):
    from dashboard.callbacks import operation_performance_callbacks as cb

    options, value = cb.populate_weeks(CLIENT)
    assert [o["value"] for o in options] == ["Week47Year2026", "Week46Year2026"]
    assert value == "Week47Year2026"
    assert cb.populate_weeks(None) == ([], None)


def test_fleet_callback(data_root):
    from dashboard.callbacks import operation_performance_callbacks as cb

    options, value, disabled = cb.populate_fleets(CLIENT, "Week47Year2026", "F2")
    assert [o["value"] for o in options] == ["all", "F1", "F2"]
    assert (value, disabled) == ("F2", False)
    options, value, disabled = cb.populate_fleets(CLIENT, None, None)
    assert (value, disabled) == ("all", True)


def test_page_for_a_client_without_data_is_an_empty_state(data_root):
    from dashboard.callbacks import operation_performance_callbacks as cb
    from src.i18n import t

    rendered = cb.render_opp_page("NODATA", None, "all")
    texts = " ".join(str(getattr(n, "children", "")) for n in _walk(rendered))
    assert t("opp.empty.no_weeks_title") in texts


def _trigger(prop_id, value):
    from dash._callback_context import context_value
    from dash._utils import AttributeDict

    context_value.set(AttributeDict(triggered_inputs=[{"prop_id": prop_id, "value": value}]))


def test_unit_callbacks(data_root):
    from dash.exceptions import PreventUpdate

    from dashboard.callbacks import operation_performance_callbacks as cb

    folder = "Week47Year2026"
    options = [{"value": u} for u in ("T1", "T2", "T3", "T4", "T5")]
    # A unit clicked on the fleet card (a scatter bubble: customdata[0]; a unit of the table: its
    # button's id) becomes the unit under analysis, and its evidence opens.
    _trigger("opp-fleet-graph.clickData", {})
    assert cb.select_unit({"points": [{"customdata": ["T2", 3]}]}, [], options) == ("T2", "unidad")
    assert cb.select_unit({"points": [{"customdata": "T4"}]}, [], options) == ("T4", "unidad")
    with pytest.raises(PreventUpdate):
        cb.select_unit({"points": [{"customdata": ["ZZ", 1]}]}, [], options)
    with pytest.raises(PreventUpdate):
        cb.select_unit(None, [], options)
    _trigger('{"type":"opp-fleet-unit","unit":"T5"}.n_clicks', 1)
    assert cb.select_unit(None, [1], options) == ("T5", "unidad")
    _trigger('{"type":"opp-fleet-unit","unit":"T5"}.n_clicks', 0)
    with pytest.raises(PreventUpdate):                                # the table redrawn is not a click
        cb.select_unit(None, [0], options)
    assert cb.remember_view("unidad") == "unidad"
    assert cb.update_unit_focus("T2", CLIENT, folder, "all") is not None
    figure, caption = cb.update_curve("T4", CLIENT, folder, "all")
    assert "M2" in caption and "T4" in caption and any("T4" in trace.name for trace in figure.data)
    figure, caption = cb.update_curve("T3", CLIENT, folder, "all")
    assert "M1" in caption and not any("T1" in (trace.name or "") for trace in figure.data)
    figure, caption = cb.update_history("T3", CLIENT, folder, "all")
    assert figure.data and "T3" in caption and "2" in caption
    # Week 46 alone: its history stops there.
    figure, caption = cb.update_history("T3", CLIENT, "Week46Year2026", "all")
    assert "1" in caption


def test_the_pipeline_decision_name_is_shown_as_conforme(week47):
    assert "Fondo de mina" not in set(week47.camiones["decision"])
    assert set(week47.camiones["decision"]) == {op.CONFORME, op.SEGUIMIENTO, op.REVISAR, op.SIN_DATOS}


def test_units_are_listed_letters_first_then_by_number():
    assert op.sort_units(["CA-81", "CA-9", "CA-30", "CA-100"]) == ["CA-9", "CA-30", "CA-81", "CA-100"]
    assert op.sort_units(["101", "11", "9"]) == ["9", "11", "101"]
    assert op.sort_units(["B2", "A10", "A2", "X"]) == ["A2", "A10", "B2", "X"]


def test_unit_selectors_use_the_natural_order(week47):
    from dashboard.components import operation_performance_views as views

    camiones = week47.camiones.assign(unidad=["CA-81", "CA-9", "CA-30", "CA-100", "CA-31"])
    assert [o["value"] for o in views.unit_options(camiones)] == ["CA-9", "CA-30", "CA-31", "CA-81", "CA-100"]
    per_unit = op.unit_climbs(week47.pasadas)
    assert list(per_unit["unidad"]) == ["T1", "T2", "T3", "T4", "T5"]
    # Once MAX_CURVE_UNITS are selected, the other units of the model are disabled too.
    many = pd.DataFrame({"unidad": [f"U{i}" for i in range(1, 8)], "modelo": "M1", "pasadas": 12})
    chosen = [f"U{i}" for i in range(1, 6)]
    options = views.curve_unit_options(many, "M1", chosen)
    assert [o["value"] for o in options if o["disabled"]] == ["U6", "U7"]
    assert options[0]["label"] == "U1 · 12 subidas"


def test_map_labels_carry_a_marker_and_the_view_fits_the_paths(week47):
    """A text-only Scattermap makes MapLibre reject the layer (text-offset NaN) and the map then
    ignores every later update, so the ramp labels must carry a (transparent) marker."""
    from dashboard.components import operation_performance_charts as charts

    segments = op.ramp_map_data(CLIENT, op.Week(2026, 47))[1]
    figure = charts.ramp_map_figure(segments, "pendiente")
    assert all(trace.mode != "text" for trace in figure.data)
    # Every point inside the map: MapLibre's world is 512·2^zoom px wide (Web Mercator).
    import numpy as np
    lat = pd.Series([-26.60, -26.51]); lon = pd.Series([-70.32, -70.29])
    view = charts._map_view(lat, lon)
    px_per_deg = 512 * 2 ** view["zoom"] / 360
    height = (lat.max() - lat.min()) / np.cos(np.radians(view["center"]["lat"])) * px_per_deg
    width = (lon.max() - lon.min()) * px_per_deg
    assert height <= charts.MAP_HEIGHT and width <= charts.MAP_FIT_WIDTH


def test_unit_focus_has_no_probable_cause_and_no_ramps(week47):
    from dashboard.components import operation_performance_views as views
    from src.i18n import t

    focus = views.unit_focus(week47, "T3")
    assert not [n.id for n in _walk(focus) if isinstance(getattr(n, "id", None), dict)]
    texts = " ".join(str(getattr(n, "children", "")) for n in _walk(focus))
    assert "Turbo" not in texts and t("opp.col.cause") not in texts
    assert views.unit_focus(week47, None) is not None


def test_unit_ramps_most_demanding_first(week47):
    from dashboard.components import operation_performance_views as views

    ramps = op.unit_ramp_table(week47.pasadas, week47.rampas, "T1")
    assert list(ramps["rampa_id"]) == ["S1"]                  # S2: one full-throttle climb, below 3
    assert ramps.loc[0, "pend_pct"] == pytest.approx(8.0) and ramps.loc[0, "km"] == pytest.approx(0.5)
    two = pd.DataFrame({"rampa_id": ["A", "B"], "nombre": "", "pend_pct": [6.5, 10.2], "km": 1.0,
                        "pasadas": 5, "iv": [1.0, 0.9], "iv_rel": [1.0, 0.95], "iv_flota": 1.0})
    listed = views.unit_ramp_list(two.sort_values("pend_pct", ascending=False), "A")
    ids = [n.id["rampa"] for n in _walk(listed) if isinstance(getattr(n, "id", None), dict)]
    assert ids == ["", "B", "A"]                               # "all", then by grade
    active = [n.id["rampa"] for n in _walk(listed) if "is-active" in str(getattr(n, "className", ""))]
    assert active == ["A"]
    flags = [n for n in _walk(listed) if getattr(n, "className", None) == "opp-ramp-btn__flag"]
    assert len(flags) == 1                                     # B: relative IV 0,95 < 0,97
    assert op.unit_ramp_table(None, None, "T1").empty


def test_stretch_iv_follows_the_manufacturer_curve(week47):
    curve = pd.DataFrame({"v_kmh": [5.0, 10.0, 20.0], "fuerza_t": [80.0, 40.0, 20.0]})
    # 30 t: between 40 t at 10 km/h and 20 t at 20 km/h -> 15 km/h; above 80 t: no speed.
    assert list(op.expected_speed([30.0, 40.0, 10.0], curve)) == pytest.approx([15.0, 10.0, 20.0])
    assert pd.isna(op.expected_speed([90.0], curve)[0])
    points = pd.DataFrame({"modelo": ["M"], "gvw_t": [300.0], "pend_pct": [8.5], "rr_pct": [1.5], "v_kmh": [12.0]})
    curvas = curve.assign(modelo="M", tipo="propulsión")
    assert op.stretch_iv(points, curvas).iloc[0] == pytest.approx(12.0 / 15.0)


def test_unit_stretches(data_root, week47):
    points, _segments = op.ramp_map_data(CLIENT, op.Week(2026, 47))
    stretches = op.unit_stretches(points, "T3", week47.curvas)
    assert set(stretches["rampa_id"]) == {"S1"} and list(stretches["k"]) == [0, 1, 2, 3]
    assert (stretches["pasadas"] == 3).all() and (stretches["carga_motor"] == 80.0).all()
    assert stretches["iv"].between(0.2, 1.0).all()                 # T3 climbs slower than its curve
    assert op.unit_stretches(points, None, week47.curvas).empty




@pytest.mark.parametrize("view, shown", [("dispersion", (True, False, True, False)),
                                         ("tabla", (False, True, False, True))])
def test_fleet_card_shows_what_its_view_uses(data_root, view, shown):
    """(scatter x selector, "Más variables", graph, table) shown for each view."""
    from dash import no_update

    from dashboard.callbacks import operation_performance_callbacks as cb

    figure, how, *styles = cb.update_fleet(view, "km_rampa", CLIENT, "Week47Year2026", "all")
    assert how
    assert (figure is no_update) == (view == "tabla")
    assert [style is None for style in styles] == list(shown)


def test_fleet_card_figures(data_root):
    from dashboard.callbacks import operation_performance_callbacks as cb
    from dashboard.components import operation_performance_charts as charts

    folder = "Week47Year2026"
    figure = cb.update_fleet("dispersion", "km_rampa", CLIENT, folder, "all")[0]
    assert figure.layout.xaxis.title.text == charts.stress_label("km_rampa")
    # The vertical axis is always the IV against the curve, with the curve's 1,00 marked.
    assert figure.layout.yaxis.title.text == charts.stress_label("iv_p50")
    assert any(shape.y0 == 1.0 and shape.y1 == 1.0 for shape in figure.layout.shapes)
    # The default (and the fallback for an unknown axis) is the engine load on loaded climbs.
    figure = cb.update_fleet("dispersion", "nope", CLIENT, folder, "all")[0]
    assert figure.layout.xaxis.title.text == charts.stress_label("carga_motor_cargado")


def test_scatter_color_follows_the_curve_iv():
    from dashboard.components import operation_performance_charts as charts

    stress = pd.DataFrame({
        "unidad": ["A", "B", "C", "D"], "flota": "F", "viajes": 10, "km_rampa": [1.0, 2.0, 3.0, 4.0],
        # B is over the curve though its relative IV says "Revisar"; D has too few climbs
        "decision": [op.CONFORME, op.REVISAR, op.REVISAR, op.SIN_DATOS],
        "iv_p50": [1.02, 1.05, 0.90, 0.80],
    })
    figure = charts.stress_scatter_figure(stress, "km_rampa", "iv_p50")
    units = {trace.name: list(trace.text) for trace in figure.data}
    assert units == {charts.curve_band_label(op.CURVE_OVER): ["A", "B"],
                     charts.curve_band_label(op.CURVE_UNDER): ["C"], op.SIN_DATOS: ["D"]}
    colors = {trace.name: trace.marker.color for trace in figure.data}
    assert colors[charts.curve_band_label(op.CURVE_OVER)] == charts.decision_color(op.CONFORME)
    assert colors[charts.curve_band_label(op.CURVE_UNDER)] == charts.decision_color(op.REVISAR)
    assert op.curve_band(0.98) == op.CURVE_NEAR
    assert any(shape.y0 == op.IV_REL_REVIEW for shape in figure.layout.shapes)


def test_scatter_and_table_without_payload_use_the_distance(week47):
    from dashboard.tabs import tab_operation_performance as tab

    nominal = op.filter_fleet(week47, None)
    nominal.pasadas = nominal.pasadas.drop(columns=["payload_t_media"])
    assert not nominal.measured_payload
    assert tab.scatter_x_options(nominal) == ["carga_motor_cargado", "km_rampa"]
    # Without the engine load signal, only what the client has.
    nominal.pasadas = nominal.pasadas.drop(columns=["carga_motor_pct_media"])
    assert tab.scatter_x_options(nominal) == ["km_rampa"]
    stress = op.unit_stress(nominal.pasadas, nominal.camiones)
    assert tab.fleet_table_columns(stress, False) == ["km_rampa", "iv_rel_p50"]
    assert "km_rampa" not in tab.fleet_table_extra(stress, False)
    # Capstone's apparent mass (an estimate) is never the default load column.
    with_mass = stress.assign(carga_t=330.0)
    assert tab.fleet_table_columns(with_mass, False) == ["km_rampa", "iv_rel_p50"]


def test_fleet_window_joins_the_earlier_weeks(week47):
    """Capstone's fleet card reads 2 weeks: the climbs of both, the medians and the decision over them."""
    one = op.fleet_window(week47, 1)
    assert one is week47 and one.window == ()                     # a window of 1 is the week itself
    two = op.fleet_window(week47, 2)
    assert [w.folder for w in two.window] == ["Week46Year2026", "Week47Year2026"]
    assert len(two.pasadas) == 2 * len(week47.pasadas)
    camiones = two.camiones.set_index("unidad")
    # Twice the climbs; the fixture's weeks are alike, so the medians stay and so does the decision.
    assert camiones.loc["T1", "pasadas_capacidad"] == 2 * 4
    assert camiones.loc["T3", "iv_rel_p50"] == pytest.approx(0.96)
    assert camiones.loc["T3", "decision"] == op.decision_of(camiones.loc["T3", "iv_rel_p50"], 8)
    assert camiones.loc["T1", "min_perdidos_flota"] == pytest.approx(2 * 2.0)   # summed over the weeks
    # Trip ids restart every week: made unique, so trips add up.
    stress = op.unit_stress(two.pasadas, two.camiones).set_index("unidad")
    assert stress.loc["T2", "viajes"] == 2 * 4
    # The first week has nothing before it: the week itself.
    first = op.load_week(CLIENT, op.Week(2026, 46))
    assert op.fleet_window(first, 2) is first
    # A fleet-restricted week keeps its units.
    assert set(op.fleet_window(op.filter_fleet(week47, "F2"), 2).camiones["unidad"]) == {"T4", "T5"}


def test_fleet_card_reads_the_clients_window(data_root, monkeypatch):
    from dashboard.callbacks import operation_performance_callbacks as cb
    from dashboard.tabs import tab_operation_performance as tab

    assert op.fleet_window_weeks("Capstone") == 2 and op.fleet_window_weeks("cda") == 1
    assert cb.fleet_card_data(CLIENT, "Week47Year2026").window == ()
    monkeypatch.setitem(op.FLEET_WINDOW_WEEKS, CLIENT.lower(), 2)
    data = cb.fleet_card_data(CLIENT, "Week47Year2026", "all")
    assert len(data.window) == 2
    assert tab.window_caption(data) == tab.t("opp.fleet.window", weeks="46", last="47")
    assert tab.window_caption(op.load_week(CLIENT, op.Week(2026, 47))) is None
    page = tab.build_page(op.load_week(CLIENT, op.Week(2026, 47)), all_fleets=True)
    texts = " ".join(str(getattr(n, "children", "")) for n in _walk(page))
    assert tab.t("opp.fleet.window", weeks="46", last="47") in texts
    assert cb.update_fleet("dispersion", None, CLIENT, "Week47Year2026", "all")[0].data


def test_fleet_heatmap_puts_the_best_unit_on_top(week47):
    from dashboard.components import operation_performance_charts as charts

    stress = op.unit_stress(week47.pasadas, week47.camiones)
    figure = charts.fleet_heatmap_figure(stress, ["carga_t", "iv_rel_p50", "viajes"])
    # One trace per column, each at its own x (the decision at 0), so cells and their text line up.
    assert [list(trace.x) for trace in figure.data] == [[0], [1], [2], [3]]
    assert list(figure.layout.yaxis.ticktext)[0] == "T1" and list(figure.layout.yaxis.ticktext)[-1] == "T3"
    decision = figure.data[0]
    assert decision.text[0][0] == op.CONFORME and figure.layout.yaxis.autorange == "reversed"
    # The IV column on the performance scale, load and trips against the fleet median.
    assert [trace.coloraxis for trace in figure.data[1:]] == ["coloraxis2", "coloraxis", "coloraxis2"]
    assert all(trace.text is not None and len(trace.text) == len(stress) for trace in figure.data)
    assert figure.data[2].customdata[0][0] == "T1"                       # a click gives the unit
    # Read, not zoomed.
    assert figure.layout.xaxis.fixedrange and figure.layout.yaxis.fixedrange and figure.layout.dragmode is False
    assert not charts.fleet_heatmap_figure(pd.DataFrame(), ["carga_t"]).data


def test_the_fleet_card_opens_on_the_scatter(week47):
    from dashboard.tabs import tab_operation_performance as tab

    page = tab.build_page(week47, all_fleets=True)
    view = next(n for n in _walk(page) if getattr(n, "id", None) == "opp-fleet-view")
    assert view.value == "dispersion" and [o["value"] for o in view.options] == ["dispersion", "tabla"]
    x = next(n for n in _walk(page) if getattr(n, "id", None) == "opp-scatter-x")
    assert type(x).__name__ == "Dropdown"


def test_unit_figures_and_their_trend(data_root):
    from dashboard.components import operation_performance_views as views
    from src.i18n import t

    week47 = op.load_week(CLIENT, op.Week(2026, 47))
    figures = op.unit_figures(week47.camiones, week47.pasadas, "T3")
    assert figures["iv_rel_p50"] == pytest.approx(0.94) and figures["viajes"] == 3
    # 20,5 min lost over 4 full-throttle climbs of 100 s
    assert figures["lost_share"] == pytest.approx(20.5 / (4 * 100 / 60))
    assert op.unit_figures(week47.camiones, week47.pasadas, "ZZ") is None
    base = op.unit_baseline(CLIENT, op.Week(2026, 47), "T3")
    assert [w.number for w in base["weeks"]] == [46] and base["iv_rel_p50"] == pytest.approx(0.94)
    assert op.unit_baseline(CLIENT, op.Week(2026, 46), "T3") is None
    # Every figure of the card carries its change against week 46.
    focus = views.unit_focus(week47, "T3")
    chips = [n for n in _walk(focus) if getattr(n, "className", None) == "kpi-chip"
             and t("opp.kpi.vs_week", n=46) in str(n.children)]
    assert len(chips) == 8
    # Without an earlier week there is nothing to compare: no chip.
    week46 = op.load_week(CLIENT, op.Week(2026, 46))
    assert not [n for n in _walk(views.unit_focus(week46, "T3")) if "vs" in str(getattr(n, "children", ""))
                and getattr(n, "className", None) == "kpi-chip"]


def test_the_value_shows_its_level_and_the_chip_its_change(data_root):
    """Unit 11 in CDA: relative IV 0,95 both weeks. The value is red (under 0,97, Revisar); the chip,
    which only says how it moved, is neutral."""
    from dashboard.components import operation_performance_views as views
    from shared.severity import SEVERITY_TIERS

    assert op.kpi_level("iv_rel_p50", 0.95) == "alto"
    assert op.kpi_level("iv_rel_p50", 0.985) == "atencion" and op.kpi_level("iv_rel_p50", 1.02) == "bajo"
    assert op.kpi_level("iv_p50", 0.99) == "atencion"
    assert op.kpi_level("s_perdidos_viaje", 41, 21) == "alto"         # twice its fleet
    assert op.kpi_level("s_perdidos_viaje", 25, 21) is None and op.kpi_level("s_perdidos_viaje", 20, 21) == "bajo"
    assert op.kpi_level("lost_share", 0.08, 0.04) == "alto"          # loses twice its fleet's share
    assert op.kpi_level("lost_share", 0.08, None) is None
    assert op.kpi_level("viajes", 50) is None
    week47 = op.load_week(CLIENT, op.Week(2026, 47))
    shares = op.unit_lost_shares(week47.camiones, week47.pasadas)
    assert shares["T3"] == pytest.approx(20.5 / (4 * 100 / 60))

    # T3: relative IV 0,94 in weeks 46 and 47.
    stats = [n for n in _walk(views.unit_focus(week47, "T3")) if getattr(n, "className", None) == "opp-stat"]
    value = next(n for n in _walk(stats[0]) if "opp-level" in str(getattr(n, "className", "")))
    assert value.style["color"] == SEVERITY_TIERS["alto"]["text"]
    chip = next(n for n in _walk(stats[0]) if getattr(n, "className", None) == "kpi-chip")
    assert chip.style["background"] != SEVERITY_TIERS["alto"]["bg"]          # steady: neutral chip
    assert chip.children.startswith("0 % vs")                               # no change: "0 %", no arrow
    # Trips have no range of their own: a plain value.
    assert not [n for n in _walk(stats[4]) if "opp-level" in str(getattr(n, "className", ""))]
    # Without an earlier week: the value still shows its level, and there is no chip.
    week46 = op.load_week(CLIENT, op.Week(2026, 46))
    stats = [n for n in _walk(views.unit_focus(week46, "T3")) if getattr(n, "className", None) == "opp-stat"]
    assert [n for n in _walk(stats[0]) if "opp-level" in str(getattr(n, "className", ""))]
    assert not [n for n in _walk(stats[0]) if getattr(n, "className", None) == "kpi-chip"]


def test_kpi_baseline_and_trend(data_root):
    base = op.kpi_baseline(CLIENT, op.Week(2026, 47))
    assert [w.number for w in base["weeks"]] == [46]
    assert op.kpi_baseline(CLIENT, op.Week(2026, 46)) is None             # no earlier week
    week46 = op.load_week(CLIENT, op.Week(2026, 46))
    assert base["lost_minutes"] == pytest.approx(op.week_kpis(week46.camiones, week46.pasadas)["lost_minutes"])
    # Minutes (as a share of the time): lower is better; +10 % is worth attention, +25 % bad.
    assert op.kpi_trend("lost_share", 0.9, 1.0)["tier"] == "bajo"
    assert op.kpi_trend("lost_share", 1.02, 1.0)["tier"] is None
    assert op.kpi_trend("lost_share", 1.10, 1.0)["tier"] == "atencion"
    assert op.kpi_trend("lost_share", 1.25, 1.0)["tier"] == "alto"
    # The speed index: higher is better, its change in % (1 % about the same, 3 % bad).
    assert op.kpi_trend("iv_weighted", 1.03, 1.01)["tier"] == "bajo"
    assert op.kpi_trend("iv_weighted", 0.97, 1.01)["tier"] == "alto"
    assert op.kpi_trend("iv_weighted", 0.99, 1.01)["change"] == pytest.approx(-0.02 / 1.01)
    # The distance is volume: its change is shown without a judgement.
    assert op.kpi_trend("km_loaded", 50.0, 100.0) == {"change": -0.5, "tier": None}
    assert op.kpi_trend("lost_share", None, 1.0) is None and op.kpi_trend("lost_share", 1.0, None) is None


def test_stress_figures(week47):
    from dashboard.components import operation_performance_charts as charts

    stress = op.unit_stress(week47.pasadas, week47.camiones)
    heat = charts.stress_heatmap_figure(stress, True, "T3")
    assert list(heat.data[0].y)[0] == stress.sort_values("indice_estres")["unidad"].iloc[0]
    assert heat.data[0].x[-1] == charts.t("opp.stress.metric.indice_estres")
    assert "<b>▶ T3</b>" in heat.layout.yaxis.ticktext
    scatter = charts.stress_scatter_figure(stress, "viajes", "iv_rel_p50", True, "T3")
    assert {trace.name for trace in scatter.data} == set(stress["decision"])
    bars = charts.stress_bars_figure(stress, "viajes", True, "T3")
    assert list(bars.layout.xaxis.categoryarray)[0] == "T2"                   # most trips first
    # Without payload the load is the apparent mass, and says so.
    assert charts.stress_label("carga_t", False) != charts.stress_label("carga_t", True)


def test_fleet_ramp_selection_follows_the_map_and_the_unit(data_root):
    from dashboard.callbacks import operation_performance_callbacks as cb

    folder = "Week47Year2026"
    options = [{"value": "S1"}, {"value": "S2"}]

    def fire(prop_id, value, *args):
        _trigger(prop_id, value)
        return cb.select_ramp(*args, options, CLIENT, folder, "all")

    click = {"points": [{"customdata": ["S2", "Subida", "0–100 m", 6, 6, 15, 5]}]}
    assert fire("opp-map.clickData", click, "T1", click) == "S2"
    assert fire("opp-unit.value", "T3", "T3", None) == "S1"


def test_unit_ramp_selection(data_root):
    from dash.exceptions import PreventUpdate

    from dashboard.callbacks import operation_performance_callbacks as cb

    button = '{"rampa":"S1","type":"opp-unit-ramp-btn"}.n_clicks'
    _trigger(button, 1)
    assert cb.select_unit_ramp([1], None, "T3") == "S1"
    _trigger('{"rampa":"","type":"opp-unit-ramp-btn"}.n_clicks', 1)
    assert cb.select_unit_ramp([1], None, "T3") is None               # "Todas las rampas"
    _trigger(button, 0)
    with pytest.raises(PreventUpdate):                                # the list redrawn is not a click
        cb.select_unit_ramp([0], None, "T3")
    click = {"points": [{"customdata": ["S1", "x"]}]}
    _trigger("opp-unit-map.clickData", click)
    assert cb.select_unit_ramp([], click, "T3") == "S1"
    _trigger("opp-unit.value", "T2")
    assert cb.select_unit_ramp([], click, "T2") is None              # a new unit shows every ramp
    listed = cb.update_unit_ramps("T3", "S1", CLIENT, "Week47Year2026", "all")
    assert [n.id["rampa"] for n in _walk(listed) if isinstance(getattr(n, "id", None), dict)] == ["", "S1"]


def test_ramp_and_map_callbacks(data_root):
    from dash.exceptions import PreventUpdate

    from dashboard.callbacks import operation_performance_callbacks as cb

    folder = "Week47Year2026"
    figure, caption, style, how = cb.update_ramp("S1", "iv", "T3", CLIENT, folder, "all")
    assert any("T3" in trace.name for trace in figure.data) and caption and how
    assert style == {"minWidth": f"{cb.BOX_PX_PER_UNIT * 5 + 120}px"}          # wide enough for 5 boxes
    # Speed per climb on the ramp: its own axis and explanation.
    figure, _caption, _style, speed_how = cb.update_ramp("S1", "v_kmh", "T3", CLIENT, folder, "all")
    assert figure.layout.yaxis.title.text == cb.t("opp.metric.v_kmh") and speed_how != how
    assert cb.update_ramp("S1", "nope", "T3", CLIENT, folder, "all")[0].layout.yaxis.title.text == cb.t("opp.metric.hp_pendiente")
    for base in ("satelite", "calles"):
        for color in charts_colors():
            figure, caption, how = cb.update_map(base, "S1", color, CLIENT, folder, "all")
            assert figure.data and "S1" in caption and how
    satellite = cb.update_map("satelite", "S1", "iv", CLIENT, folder, "all")[0]
    assert satellite.layout.map.layers[0].sourcetype == "raster"
    # Speed or IV chosen in the ramp boxes colors the map the same way; power has no value per 100 m.
    assert cb.follow_ramp_metric("v_kmh") == "velocidad" and cb.follow_ramp_metric("iv") == "iv"
    with pytest.raises(PreventUpdate):
        cb.follow_ramp_metric("hp_pendiente")
    # A unit without enough climbs on the map's ramps gets a message, never another coloring.
    for color in ("iv", "carga_motor", "rpm"):
        figure, caption = cb.update_unit_map(color, "T3", None, CLIENT, folder, "all")
        assert figure.data and "T3" in caption
    figure, caption = cb.update_unit_map("iv", "T3", "S1", CLIENT, folder, "all")
    assert "4 de 4" in caption or "4 of 4" in caption                 # every S1 stretch below its curve
    # A unit without enough climbs on the map's ramps gets a message, never another coloring.
    figure, caption = cb.update_unit_map("iv", "ZZ", None, CLIENT, folder, "all")
    assert not figure.data and figure.layout.annotations and caption == ""
    # The decision table is off the page; its rows (kept for when it returns) still carry the operation.
    from dashboard.components import operation_performance_views as views
    data = op.load_week(CLIENT, op.Week(2026, 47))
    rows = views.decision_rows(data.camiones, [op.REVISAR], op.unit_operation(data.pasadas, data.camiones))
    assert rows[0]["id"] == "T3" and rows[0]["viajes"] == 3 and rows[0]["s_perdidos_viaje"] == pytest.approx(410.0)


def test_map_paths_and_unit_speed(data_root):
    points, segments = op.ramp_map_data(CLIENT, op.Week(2026, 47))
    assert set(segments["rampa_id"]) == {"S1", "S2"}             # climb ramps with full-throttle climbs
    s1 = segments[segments["rampa_id"] == "S1"]
    assert s1["k"].tolist() == [0, 1, 2, 3] and s1["pend_pct"].tolist() == [6.0, 7.0, 8.0, 9.0]
    speed = op.unit_segment_speed(points, "T3")
    assert set(speed["rampa_id"]) == {"S1"}                      # T3 climbed S2 only once
    assert (speed["rel"] < 1).all()                              # T3 is slower than the fleet
    assert op.unit_segment_speed(points, None).empty
    # F2 alone climbed S2 twice: below the minimum climbs a point needs, so only S1 is drawn
    assert set(op.ramp_map_data(CLIENT, op.Week(2026, 47), "F2")[1]["rampa_id"]) == {"S1"}


# ------------------------------------------------------------------------------------------------
# Registration
# ------------------------------------------------------------------------------------------------

def test_service_is_registered_under_monitoring():
    from config.client_services import KNOWN_SERVICE_IDS
    from dashboard import services_registry as reg

    service = "monitoring-operation-performance"
    assert service in KNOWN_SERVICE_IDS
    monitoring = next(s for s in reg.SERVICE_SECTIONS if s["section"] == "monitoring")
    assert monitoring["services"][-1] == service
    assert reg.NAV_PATHS[service] == "/monitoring/operation-and-performance"
    assert reg.resolve_service_id_for_pathname("monitoring/operation-and-performance") == service
    assert reg.nav_id_for_pathname("/monitoring/operation-and-performance") == service
    assert reg.SERVICE_LABELS[service] == "Operación y rendimiento"


def test_service_is_enabled_for_the_clients_with_op_pe_data():
    from config.client_services import is_service_dummy, is_service_enabled

    for client in ("CDA", "CAPSTONE"):
        assert is_service_enabled(client, "monitoring-operation-performance")
        assert not is_service_dummy(client, "monitoring-operation-performance")
    for client in ("EMIN", "ENEX", "CENTINELA"):
        assert not is_service_enabled(client, "monitoring-operation-performance")


def test_data_sources_are_probed(data_root):
    from config.service_data_sources import data_sources_for_service
    from src.data.catalog import build_client_availability, clear_availability_cache

    assert data_sources_for_service("monitoring-operation-performance") == ("op_pe_gold", "op_pe_quality")
    clear_availability_cache()
    try:
        probes = build_client_availability(CLIENT, data_root)
    finally:
        clear_availability_cache()
    assert probes["op_pe_gold"].status == "available"
    assert probes["op_pe_quality"].status == "available"


# ------------------------------------------------------------------------------------------------
# Admin only: on top of being enabled for the client, the page is shown to admins and nobody else,
# while it is in the switch (services_registry.ADMIN_ONLY_SERVICES). Each test sets the switch
# itself (admin_only / open_to_every_user), so they hold whichever way it is set today.
# ------------------------------------------------------------------------------------------------

SERVICE = "monitoring-operation-performance"
PAGE_PATH = "/monitoring/operation-and-performance"
CLIENT_USER = "capstone_user"     # role "client" (config/users.py), a client that has the service
OTHER_CLIENT_USER = "emin_user"   # role "client", a client without the service (config/client_services.json)
ADMIN_USER = "admin"


@pytest.fixture
def admin_only(monkeypatch):
    """The switch ON for this page, whatever services_registry.ADMIN_ONLY_SERVICES holds today."""
    from dashboard import services_registry as reg

    monkeypatch.setattr(reg, "ADMIN_ONLY_SERVICES", frozenset({SERVICE}))


@pytest.fixture
def open_to_every_user(monkeypatch):
    """The switch OFF: the page taken out of services_registry.ADMIN_ONLY_SERVICES."""
    from dashboard import services_registry as reg

    monkeypatch.setattr(reg, "ADMIN_ONLY_SERVICES", frozenset())


@pytest.fixture
def signed_in():
    """`signed_in(username)`: a request whose Flask session belongs to that user (as after a login)."""
    import dash
    import flask

    app = dash.Dash(__name__).server       # a Dash app: the route guard builds its redirects with it
    app.secret_key = "test"
    contexts = []

    def sign_in(username):
        context = app.test_request_context("/")
        context.push()
        flask.session["dashboard_user"] = username
        contexts.append(context)

    yield sign_in
    while contexts:
        contexts.pop().pop()


def _browser_user(username, role):
    return {"username": username, "role": role, "clients": ["CDA", "CAPSTONE"]}


def _sidebar_links(role, client="CAPSTONE", username=None):
    from dashboard import layout

    user = _browser_user(username or (ADMIN_USER if role == "admin" else CLIENT_USER), role)
    return [sub["id"] for section in layout.build_navigation_items(client, user) for sub in section["subsections"]]


def _route_guard():
    """The route guard's callback (access_control_callbacks), registered on a stand-in app."""
    from dashboard.callbacks import access_control_callbacks as access_control

    class Recorder:
        def callback(self, *args, **kwargs):
            def decorate(function):
                self.guard = function
                return function
            return decorate

    recorder = Recorder()
    access_control.register_access_control_callbacks(recorder)
    return recorder.guard


def test_the_sidebar_shows_the_page_only_to_an_admin(admin_only, monkeypatch):
    from dashboard import services_registry as reg

    assert SERVICE in _sidebar_links("admin")
    assert SERVICE not in _sidebar_links("client")
    assert "monitoring-alerts" in _sidebar_links("client")   # the rest of Monitoreo stays as it was
    # Never a landing page, not even for a client whose only service it were.
    monkeypatch.setattr(reg, "is_service_enabled", lambda client, service: service == SERVICE)
    assert reg.first_enabled_service_path("CAPSTONE") is None


def test_the_route_guard_sends_a_non_admin_away_even_if_the_browser_says_admin(admin_only, signed_in):
    from dash.exceptions import PreventUpdate

    guard = _route_guard()
    signed_in(CLIENT_USER)
    redirected = guard(PAGE_PATH, _browser_user(CLIENT_USER, "admin"), "CAPSTONE")   # the browser CLAIMS admin
    assert redirected and "operation-and-performance" not in redirected
    signed_in(ADMIN_USER)
    with pytest.raises(PreventUpdate):                       # an admin stays on the page
        guard(PAGE_PATH, _browser_user(ADMIN_USER, "admin"), "CAPSTONE")


def test_the_page_layout_denies_a_non_admin_and_an_anonymous_visitor(admin_only, signed_in):
    import flask
    from dashboard.pages import monitoring_operation_performance as page
    from src.i18n import t

    with flask.Flask(__name__).test_request_context("/"):
        assert page.layout().children == t("opp.forbidden")
    signed_in(CLIENT_USER)
    assert page.layout().children == t("opp.forbidden")
    signed_in(ADMIN_USER)
    assert "opp-week" in str(page.layout())


def test_every_callback_refuses_a_non_admin_on_the_server(admin_only, data_root, signed_in, monkeypatch):
    import ast
    import inspect

    from dash.exceptions import PreventUpdate
    from dashboard import auth
    from dashboard.callbacks import operation_performance_callbacks as cb

    wrapped = []
    for node in ast.parse(inspect.getsource(cb)).body:
        if isinstance(node, ast.FunctionDef):
            names = [getattr(d.func if isinstance(d, ast.Call) else d, "id", None) for d in node.decorator_list]
            if "callback" in names:
                assert names[-1] == "_admin_gate", f"{node.name} does not re-check the role"
                wrapped.append(node.name)
    assert len(wrapped) >= 20

    monkeypatch.setattr(cb, "verified_is_admin", auth.verified_is_admin)    # the real check, not the fixture's admin
    with pytest.raises(PreventUpdate):                                     # no session at all
        cb.populate_weeks(CLIENT)
    signed_in(CLIENT_USER)
    with pytest.raises(PreventUpdate):
        cb.populate_weeks(CLIENT)
    with pytest.raises(PreventUpdate):
        cb.render_opp_page(CLIENT, "Week47Year2026", "all")
    signed_in(ADMIN_USER)
    assert cb.populate_weeks(CLIENT)[1] == "Week47Year2026"


def test_out_of_the_switch_every_user_of_a_client_with_the_service_gets_the_page(
        open_to_every_user, data_root, signed_in, monkeypatch):
    """Taking the page out of services_registry.ADMIN_ONLY_SERVICES is all it takes to open it: sidebar, route
    guard, page and callbacks follow. Which clients have it is still config/client_services.json's call."""
    from dash.exceptions import PreventUpdate
    from dashboard import auth
    from dashboard import services_registry as reg
    from dashboard.callbacks import operation_performance_callbacks as cb
    from dashboard.pages import monitoring_operation_performance as page

    assert SERVICE in _sidebar_links("client")
    assert SERVICE not in _sidebar_links("client", client="EMIN", username=OTHER_CLIENT_USER)   # EMIN has no OP-PE
    guard = _route_guard()
    signed_in(CLIENT_USER)
    with pytest.raises(PreventUpdate):                       # the client user stays on the page
        guard(PAGE_PATH, _browser_user(CLIENT_USER, "client"), "CAPSTONE")
    assert "opp-week" in str(page.layout())
    monkeypatch.setattr(cb, "verified_is_admin", auth.verified_is_admin)    # the real check, not the fixture's admin
    assert cb.populate_weeks(CLIENT)[1] == "Week47Year2026"
    signed_in(OTHER_CLIENT_USER)
    redirected = guard(PAGE_PATH, {"username": OTHER_CLIENT_USER, "role": "client", "clients": ["EMIN"]}, "EMIN")
    assert redirected and "operation-and-performance" not in redirected
    # It may now be a landing page, like any other service.
    monkeypatch.setattr(reg, "is_service_enabled", lambda client, service: service == SERVICE)
    assert reg.first_enabled_service_path("CAPSTONE") == reg.NAV_PATHS[SERVICE]


def test_the_campbell_guide_follows_the_switch():
    """Campbell AI tells users where to look: its guide must say the page is for admins exactly while it is in
    services_registry.ADMIN_ONLY_SERVICES. Flipping the switch means editing the guide too."""
    from dashboard import services_registry as reg
    from src.campbell_ai.prompts import load_prompt

    entry = load_prompt("dashboard_guide.md").split("**Operación y rendimiento**", 1)[1].split("\n  - **", 1)[0]
    admin_only = reg.requires_admin(SERVICE)
    assert ("administradores" in entry) == admin_only, (
        "src/campbell_ai/prompts/dashboard_guide.md, Operación y rendimiento: "
        + ("say it is shown only to Coddi admin users" if admin_only else
           "the page is open to every user now: drop 'solo visible para usuarios administradores...', e.g. back to "
           "'(solo empresas con este módulo, hoy CDA y Capstone)'"))


def test_tables_hold_only_the_units_the_viewer_may_see(data_root, unit_filter_config, signed_in):
    unit_filter_config("enabled: true\nclients:\n  testco:\n    units: [T1, T3]\nexcluded_units:\n  testco: [T4]\n")
    week = op.Week(2026, 47)
    assert sorted(op.load_week(CLIENT, week).camiones["unidad"]) == ["T1", "T2", "T3", "T4", "T5"]   # no viewer
    signed_in(ADMIN_USER)
    assert sorted(op.load_week(CLIENT, week).camiones["unidad"]) == ["T1", "T2", "T3", "T5"]          # the exclusion only
    signed_in(CLIENT_USER)
    data = op.load_week(CLIENT, week)
    assert sorted(data.camiones["unidad"]) == ["T1", "T3"]
    assert set(data.pasadas["unidad"]) <= {"T1", "T3"} and set(data.camion_dia["unidad"]) <= {"T1", "T3"}
    assert not data.curvas.empty                             # per truck model, no units: untouched


def test_a_hidden_unit_has_no_evidence(evidence_root, unit_filter_config, signed_in):
    from src.data import operation_performance_evidence as evidence_data

    assert evidence_data.read_unit("cda", EV_WEEK, evidence_data.SIGNALS_TABLE, "11") is not None
    unit_filter_config("enabled: true\nclients: {}\nexcluded_units:\n  cda: ['11']\n")
    signed_in(ADMIN_USER)                                    # an exclusion hides the unit from admins too
    assert evidence_data.read_unit("cda", EV_WEEK, evidence_data.SIGNALS_TABLE, "11") is None
    assert evidence_data.read_unit("cda", EV_WEEK, evidence_data.SIGNALS_TABLE, "12") is not None


# ------------------------------------------------------------------------------------------------
# The downloaded data, when present (skipped otherwise)
# ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("client", ["CDA", "CAPSTONE"])
def test_real_weeks_render_the_page(client, monkeypatch):
    monkeypatch.delenv("DASHBOARD_DATA_ROOT", raising=False)
    week = op.latest_week(client)
    if week is None:
        pytest.skip(f"no operation-performance data for {client}")
    from dashboard.tabs import tab_operation_performance as tab

    data = op.load_week(client, week)
    assert data.camiones is not None and data.pasadas is not None
    from dashboard.components import operation_performance_charts as charts

    for fleet in [None, *data.fleets]:
        assert PAGE_IDS <= _ids(tab.build_page(op.filter_fleet(data, fleet), all_fleets=fleet is None))
        points, segments = op.ramp_map_data(client, week, fleet)
        assert not segments.empty
        unit = op.default_unit(op.filter_fleet(data, fleet).camiones)
        charts.ramp_map_figure(segments, "unidad", "satelite", op.unit_segment_speed(points, unit), unit).to_json()
        charts.fleet_ramp_map_figure(segments, "satelite", segments["rampa_id"].iloc[0]).to_json()
        weekly = op.load_weekly_history(client, week, fleet)
        charts.unit_history_figure(weekly, op.load_history(client, fleet), unit, "iv_rel_p50", week).to_json()
        fleet_data = op.filter_fleet(data, fleet)
        stretches = op.unit_stretches(points, unit, fleet_data.curvas)
        ramps = op.unit_ramp_table(fleet_data.pasadas, fleet_data.rampas, unit)
        assert not stretches.empty and stretches["iv"].notna().mean() > 0.9
        assert ramps["pend_pct"].is_monotonic_decreasing
        charts.unit_ramp_map_figure(segments, stretches, ramps, unit, "iv", ramps["rampa_id"].iloc[0]).to_json()
        kpis = op.week_kpis(op.filter_fleet(data, fleet).camiones, op.filter_fleet(data, fleet).pasadas)
        assert kpis["trips"] > 0 and kpis["km_loaded"] > 0 and kpis["high_load_hours"] > 0
        fleet_data = op.filter_fleet(data, fleet)
        stress = op.unit_stress(fleet_data.pasadas, fleet_data.camiones)
        assert {"viajes", "km_rampa", "carga_t", "carga_motor", "rpm"} <= set(op.stress_metrics(stress))
        charts.stress_heatmap_figure(stress, data.measured_payload, unit).to_json()
        charts.stress_scatter_figure(stress, "carga_t", "iv_rel_p50", data.measured_payload, unit).to_json()
        bins = op.performance_by_load(fleet_data.pasadas, "carga_t", "iv_p50", unit)
        assert len(bins) == op.LOAD_BINS
        charts.load_performance_figure(bins, "carga_t", "iv_p50", unit, data.measured_payload).to_json()


def _cells(row):
    return [c for c in row.children]


def test_fleet_table_pins_the_main_figures_and_hides_the_rest(week47):
    """Like the oil monitor's matrix: unit, decision, load and relative IV pinned on the left; the other
    figures behind "Más variables" (hidden by the wrapper's class), the best relative IV on top."""
    from dashboard.components import operation_performance_views as views
    from dashboard.tabs import tab_operation_performance as tab
    from shared.severity import SEVERITY_TIERS

    stress = op.unit_stress(week47.pasadas, week47.camiones)
    fixed, extra = tab.fleet_table_columns(stress), tab.fleet_table_extra(stress)
    assert fixed == ["carga_t", "iv_rel_p50"]
    assert extra[:2] == ["iv_p50", "s_perdidos_viaje"] and "viajes" in extra and not set(fixed) & set(extra)
    assert extra[-1] == "flota"                                   # two fleets in the fixture

    table = views.fleet_table(stress, fixed, extra, True)
    head = next(n for n in _walk(table) if type(n).__name__ == "Thead").children
    classes = [th.className for th in head.children]
    assert all("opp-ftable__sticky--" in c for c in classes[:4])
    assert all("opp-ftable__extra" in c for c in classes[4:]) and len(classes) == 4 + len(extra)
    sorts = [n.id["col"] for n in _walk(head) if isinstance(getattr(n, "id", None), dict)]
    assert sorts == ["unidad", "decision", *fixed, *extra]
    rows = next(n for n in _walk(table) if type(n).__name__ == "Tbody").children
    units = [next(n for n in _walk(r) if isinstance(getattr(n, "id", None), dict)).id for r in rows]
    assert units[0] == {"type": "opp-fleet-unit", "unit": "T1"} and units[-1]["unit"] == "T3"
    assert len(rows) == len(stress) and all(len(_cells(r)) == 4 + len(extra) for r in rows)
    # T3's relative IV (0,94) in the red of Revisar.
    t3 = _cells(rows[-1])[3]
    assert t3.children.style["color"] == SEVERITY_TIERS["alto"]["text"]


def test_fleet_table_sorts_by_any_column(week47):
    from dashboard.components import operation_performance_views as views

    stress = op.unit_stress(week47.pasadas, week47.camiones)
    assert views.next_fleet_sort(None, "viajes") == {"col": "viajes", "dir": "desc"}
    assert views.next_fleet_sort({"col": "viajes", "dir": "desc"}, "viajes") == {"col": "viajes", "dir": "asc"}
    assert views.next_fleet_sort({"col": "viajes", "dir": "desc"}, "unidad") == {"col": "unidad", "dir": "asc"}
    by_trips = views.sort_fleet_rows(stress, {"col": "viajes", "dir": "desc"})
    trips = by_trips["viajes"].dropna().tolist()
    assert trips == sorted(trips, reverse=True)
    by_decision = views.sort_fleet_rows(stress, {"col": "decision", "dir": "asc"})
    order = [op.DECISIONS.index(d) for d in by_decision["decision"]]
    assert order == sorted(order)
    # An unknown column falls back to the best relative IV first.
    fallback = views.sort_fleet_rows(stress, {"col": "nope", "dir": "asc"})
    assert fallback["unidad"].iloc[0] == "T1"


def test_fleet_table_callbacks(data_root):
    from dash.exceptions import PreventUpdate

    from dashboard.callbacks import operation_performance_callbacks as cb

    _trigger('{"col":"viajes","type":"opp-fleet-sort"}.n_clicks', 1)
    table, sort = cb.sort_fleet_table([1], None, CLIENT, "Week47Year2026", "all")
    assert sort == {"col": "viajes", "dir": "desc"} and table is not None
    _trigger('{"col":"viajes","type":"opp-fleet-sort"}.n_clicks', 0)
    with pytest.raises(PreventUpdate):                            # headers redrawn, not a click
        cb.sort_fleet_table([0], sort, CLIENT, "Week47Year2026", "all")
    assert cb.toggle_fleet_columns(0)[0] == "opp-ftable"
    expanded = cb.toggle_fleet_columns(1)
    assert expanded[0] == "opp-ftable opp-ftable--expanded" and expanded[2] == "true"
    assert cb.toggle_fleet_columns(2)[0] == "opp-ftable"


# ------------------------------------------------------------------------------------------------
# The unit's possible causes (gold `verificacion`)
# ------------------------------------------------------------------------------------------------

def test_load_week_reads_the_verification_when_the_week_has_it(data_root, week47):
    assert len(week47.verificacion) == 7
    assert op.load_week(CLIENT, op.Week(2026, 46)).verificacion is None
    f2 = op.filter_fleet(week47, "F2")
    assert set(f2.verificacion["unidad"]) == {"T4"}


def test_unit_causes_lists_the_possible_ones_strongest_first(week47):
    causes = op.unit_causes(week47.verificacion, "T3")
    assert causes["veredicto"].tolist() == [op.CONFIRMADA, op.APOYADA]     # Parcial only counted
    assert op.unit_checked(week47.verificacion, "T3") == {op.CONFIRMADA: 1, op.APOYADA: 1, op.PARCIAL: 1}


def test_no_mechanical_cause_is_listed_but_not_counted_as_a_hypothesis(week47):
    assert op.unit_causes(week47.verificacion, "T1").empty
    assert op.unit_checked(week47.verificacion, "T1") == {op.DESCARTADA: 2}
    assert op.unit_causes(week47.verificacion, "T4")["veredicto"].tolist() == [op.SIN_CAUSA_MECANICA]
    assert op.unit_checked(week47.verificacion, "T4") == {op.DESCARTADA: 1}
    assert op.unit_causes(None, "T3").empty and op.unit_causes(week47.verificacion, None).empty


def test_unit_causes_table(data_root, week47):
    from dashboard.components import operation_performance_views as views
    from src.i18n import t

    def texts(component):
        found = []
        for node in _walk(component):
            children = getattr(node, "children", None)
            found += [c for c in (children if isinstance(children, (list, tuple)) else [children])
                      if isinstance(c, str)]
        return found

    table = views.unit_causes(week47, "T3")
    rows = [n for n in _walk(table) if type(n).__name__ == "Tr"]
    assert len(rows) == 3                                                  # header + 2 causes
    shown = texts(table)
    assert "Turbo / admisión de aire" in shown and "Filtro de aire restringido" not in shown
    # Several signals of one cause: one line each.
    assert "Boost 128.9 vs 175.6 kPa (p0)" in shown and "Salida turbo 218.5 vs 268.1 kPa (p0)" in shown
    assert any(t("opp.causes.checked", n=3) in x for x in shown)
    assert any(t("opp.causes.none", unit="T1") in x for x in texts(views.unit_causes(week47, "T1")))
    week46 = op.load_week(CLIENT, op.Week(2026, 46))
    assert texts(views.unit_causes(week46, "T3")) == [t("opp.causes.not_verified")]
    assert texts(views.unit_causes(week47, None)) == [t("opp.causes.select_unit")]
    assert texts(views.unit_causes(week47, "T2")) == [t("opp.causes.unit_not_verified", unit="T2")]


def test_unit_causes_show_only_the_selected_unit(week47):
    from dashboard.components import operation_performance_views as views

    assert op.unit_causes(week47.verificacion, "T2").empty                # a unit the week did not verify
    # No strip of other units: only the unit chosen at the top of the page.
    card = views.unit_causes(week47, "T4")
    assert not [n for n in _walk(card) if type(n).__name__ == "Button" and "T3" in str(n.children)]
    assert "T3" not in str(card)


def test_unit_causes_callback_follows_the_unit(data_root):
    from dashboard.callbacks import operation_performance_callbacks as cb

    redrawn = cb.update_unit_causes("T4", CLIENT, "Week47Year2026", "all")
    assert any(getattr(n, "children", None) == "Pérdida de rendimiento no justificada por la mecánica del motor"
               for n in _walk(redrawn))


# ------------------------------------------------------------------------------------------------
# Operational causes (GPS Analytics `gps_analytics/WeekNNYearYYYY/causas_unidad.parquet`)
# ------------------------------------------------------------------------------------------------

def _cause(unit, criterio, estado, *, ramps=3, yes=0, climbs=60, climbs_yes=0, ids=""):
    return dict(cliente="testco", semana="", modelo="M1", unidad=unit, criterio=criterio, familia="operacion",
                estado=estado, rampas_evaluadas=ramps, rampas_si=yes, subidas_evaluadas=climbs, subidas_si=climbs_yes,
                fraccion_si=climbs_yes / climbs if climbs else None, rampas_si_ids=ids)


def _causas(week):
    """T3: Sí in the hard segments, Parcial on the road, No descartable in the load, No in the rest; T4 only
    Parcial in the stops. `ruta_lenta` is not one of the five: never listed."""
    return pd.DataFrame([
        _cause("T3", "tramos_dificiles", "Sí", yes=2, climbs_yes=45, ids="R1,R2"),
        _cause("T3", "sector_lento", "Parcial", yes=1, climbs_yes=10, ids="R3"),
        _cause("T3", "detenciones", "No"),
        _cause("T3", "carga", "No descartable", ramps=0, climbs=0),
        _cause("T3", "conduccion", "No"),
        _cause("T3", "ruta_lenta", "Sí", yes=3, climbs_yes=60),
        _cause("T4", "detenciones", "Parcial", yes=1, climbs_yes=20, ids="R1"),
    ]).assign(semana=op.Week.parse(week).iso)


def _causas_rampa():
    row = dict(cliente="testco", semana="", modelo="M1", iv_p50=0.9, iv_pares_p50=1.0, pares=3, caso=True,
               familia="operacion", detalle=None)
    return pd.DataFrame([
        dict(row, unidad="T3", rampa_id="R1", criterio="tramos_dificiles", estado="Sí", pasadas=30,
             metrica="% tiempo en tramos duros", valor=56.5, valor_pares=40.2, detalle="velocidad a igual tramo: 97%"),
        dict(row, unidad="T3", rampa_id="R3", criterio="sector_lento", estado="Sí", pasadas=10,
             metrica="% de la distancia en sectores lentos", valor=12.0, valor_pares=None),
        dict(row, unidad="T3", rampa_id="R2", criterio="tramos_dificiles", estado="Sí", pasadas=15, metrica=None,
             valor=None, valor_pares=None, caso=False),
    ])


@pytest.fixture
def causes_root(data_root):
    base = data_root / "operation-performance" / "testco" / op.GPS_ANALYTICS
    for folder in ("Week46Year2026", "Week47Year2026"):
        (base / folder).mkdir(parents=True)
        _causas(folder).to_parquet(base / folder / "causas_unidad.parquet")
        _causas_rampa().to_parquet(base / folder / "causas_rampa.parquet")
        (base / folder / "manifest.json").write_text("{}", encoding="utf-8")
    pd.DataFrame([dict(unidad="T4", modelo="M1", modo="espera", minutos=90.0, minutos_exceso=20.0),
                  dict(unidad="T4", modelo="M1", modo="otras_detenciones", minutos=60.0, minutos_exceso=15.0)]
                 ).to_parquet(base / "Week47Year2026" / "modos_unidad.parquet")
    return data_root


def test_operational_verdict_maps_the_diagnosis_state():
    assert op.operational_verdict("Sí") == op.OP_SI
    assert op.operational_verdict("Parcial") == op.OP_REVISAR
    assert op.operational_verdict("No descartable") == op.OP_REVISAR     # load without weighing: look on site
    assert op.operational_verdict("No") == op.OP_NO
    assert op.operational_verdict("Sin datos") == op.OP_SIN_DATOS
    assert op.operational_verdict(None) == op.OP_SIN_DATOS


def test_load_week_reads_the_five_causes_in_the_checklist_order(causes_root):
    week47 = op.load_week(CLIENT, op.Week(2026, 47))
    causes = op.unit_operational_causes(week47.causas, "T3")
    assert causes["criterio"].tolist() == list(op.OPERATIONAL_CAUSES)        # ruta_lenta left out
    assert causes["veredicto"].tolist() == [op.OP_SI, op.OP_REVISAR, op.OP_NO, op.OP_REVISAR, op.OP_NO]
    t4 = op.unit_operational_causes(week47.causas, "T4")
    assert t4.set_index("criterio")["veredicto"].to_dict()["carga"] == op.OP_SIN_DATOS   # no row: Sin datos
    assert op.unit_operational_causes(week47.causas, "T2").empty
    assert set(op.filter_fleet(week47, "F2").causas["unidad"]) == {"T4"}
    assert op.load_week(CLIENT, op.Week(2026, 48)).causas is None
    ramps = op.operational_ramps(week47.causas_rampa, "T3", "tramos_dificiles")
    assert ramps["rampa_id"].tolist() == ["R1", "R2"]                          # the measured one first


def test_operational_since_follows_the_unbroken_run(causes_root):
    since = op.operational_since(CLIENT, op.Week(2026, 47), "T3")
    assert since == {"tramos_dificiles": op.Week(2026, 46), "sector_lento": op.Week(2026, 46),
                     "carga": op.Week(2026, 46)}


def test_possible_causes_card_has_a_mechanical_and_an_operational_table(causes_root):
    from dashboard.components import operation_performance_views as views
    from src.i18n import t

    week47 = op.load_week(CLIENT, op.Week(2026, 47))
    card = views.unit_causes(week47, "T3")
    tables = [n for n in _walk(card) if type(n).__name__ == "Table"]
    assert len(tables) == 2
    mechanical, operational = tables
    assert t("opp.causes.col.oil") in str(mechanical) and t("opp.causes.col.oil") not in str(operational)
    rows = [n for n in _walk(operational) if type(n).__name__ == "Tr"]
    assert len(rows) == 6                                                   # header + 5 causes
    text = str(operational)
    assert "1. " + t("opp.causes.operational.cause.tramos_dificiles") in text
    assert t("opp.causes.operational.verdict.si") in text and t("opp.causes.operational.verdict.revisar") in text
    assert t("opp.causes.operational.where.some", yes=2, n=3, pct="75") in text
    assert t("opp.causes.operational.peers.vs", ramp="R1", metric="% tiempo en tramos duros", value="56,5",
             peers="40,2") in text
    assert t("opp.causes.operational.next.tramos_dificiles") in text
    assert t("opp.causes.operational.peers.iv", ramp="R2", iv="0,90", peers="1,00", climbs=15) in text   # not measured
    assert t("opp.causes.operational.since", n=46) in text
    assert t("opp.causes.operational.title") in str(card) and t("opp.causes.mechanical.title") in str(card)
    # The mechanical rows still open their evidence; the operational ones do not.
    assert len([n for n in _walk(card) if isinstance(getattr(n, "id", None), dict)]) == 2
    # The stops are backed by the minutes of the modes.
    t4 = str(views.unit_causes(week47, "T4"))
    assert t("opp.causes.operational.peers.stops", wait="90", other="60", excess="35") in t4
    assert t("opp.causes.operational.unit_missing", unit="T1") in str(views.unit_causes(week47, "T1"))
    week46 = op.load_week(CLIENT, op.Week(2026, 46))
    card46 = views.unit_causes(week46, "T3")
    assert t("opp.causes.not_verified") in str(card46)
    assert len([n for n in _walk(card46) if type(n).__name__ == "Table"]) == 1


# ------------------------------------------------------------------------------------------------
# The evidence of a cause (back of the "Posibles causas" card), read from gold
# ------------------------------------------------------------------------------------------------

EV_WEEK = op.Week(2026, 47)
EV_UNITS = ["09", "10", "11", "12", "13"]


def _per_unit(frame, path):
    """Like OP-PE escribir_por_unidad: sorted by unit, one row group per unit."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    frame = frame.sort_values(["unidad"], kind="stable").reset_index(drop=True)
    table = pa.Table.from_pandas(frame, preserve_index=False)
    with pq.ParquetWriter(path, table.schema) as writer:
        for unit in frame["unidad"].unique():
            writer.write_table(pa.Table.from_pandas(frame[frame["unidad"] == unit], preserve_index=False,
                                                    schema=table.schema))


def _write_evidence_client(root, evidence=True):
    """A CDA week with its verdict for unit 11 (turbo: low boost, Silicio out of limits) and, unless
    `evidence` is False, the evidence OP-PE publishes next to it."""
    from src.data import operation_performance_evidence as ev

    gold = root / "operation-performance" / "cda" / "gold" / EV_WEEK.folder
    gold.mkdir(parents=True)
    pd.DataFrame({"unidad": EV_UNITS, "flota": "789C", "decision": op.CONFORME, "iv_rel_p50": 1.0}).to_parquet(
        gold / "camiones.parquet")
    (gold / "manifest.json").write_text("{}", encoding="utf-8")
    pd.DataFrame([dict(semana=EV_WEEK.folder, unidad="11", flota="789C", hipotesis="turbo",
                       causa="Turbo / admisión de aire", veredicto=op.CONFIRMADA, orden=0,
                       telemetria="Presión de sobrealimentación (boost) 120.0 vs 181.0 kPa (p0)",
                       aceite="Silicio 12.0 fuera de límite (10-nov)", desde="", nota="",
                       reglas_version="v1"),
                  dict(semana=EV_WEEK.folder, unidad="12", flota="789C", hipotesis=op.NO_MECHANICAL_CAUSE,
                       causa="Pérdida de rendimiento no justificada por la mecánica del motor",
                       veredicto=op.SIN_CAUSA_MECANICA, orden=2,
                       telemetria="1 de 1 causas del motor con datos y ninguna explica la pérdida",
                       aceite="—", desde="", nota="revisar dato, operación y tren de potencia", reglas_version="v1"),
                  dict(semana=EV_WEEK.folder, unidad="12", flota="789C", hipotesis="turbo",
                       causa="Turbo / admisión de aire", veredicto=op.DESCARTADA, orden=6,
                       telemetria="normal contra la flota", aceite="—", desde="", nota="",
                       reglas_version="v1")]).to_parquet(gold / "verificacion.parquet")
    pd.DataFrame([dict(semana=EV_WEEK.folder, unidad="11", hipotesis="turbo", senal="BoostPres", direccion="bajo",
                       unidad_medida="kPa", valor_unidad=120.0, mediana_flota=181.0, pct_semana=0.0, pct_base=0.0,
                       r_iv=0.6, dias_r=24, anormal=True, umbral_pct=179.0, umbral_desvio=181.0 * 0.97,
                       grupo="plena", condicion="cargado y a fondo")]).to_parquet(gold / "verificacion_senales.parquet")
    pd.DataFrame([dict(semana=EV_WEEK.folder, unidad="11", hipotesis="turbo", componente="motor", elemento="Silicio",
                       media_unidad=9.0, mediana_flota=4.0, pct=100.0, n_fuera_limite=1,
                       primera_fuera_limite=pd.Timestamp("2026-11-10"))]).to_parquet(gold / "verificacion_aceite.parquet")
    if not evidence:
        return
    start, _ = ev.window(EV_WEEK)
    wide = "datos_externos/telemetry/silver/cda/Telemetry_Wide_With_States/{}.parquet"
    boost = {u: 120.0 if u == "11" else 170.0 + int(u) for u in EV_UNITS}
    rows = []
    for k in range(28):
        day = start + pd.Timedelta(days=k)
        folder = op.Week(*day.isocalendar()[:2]).folder
        for u in EV_UNITS:
            q = pd.Series([v for x, v in boost.items() if x != u]).quantile([.1, .25, .5, .75, .9]).tolist()
            base = dict(semana=EV_WEEK.folder, unidad=u, flota="789C", dia=day,
                        en_semana=day >= pd.Timestamp(EV_WEEK.monday), flota_n=4.0, referencia=float("nan"))
            rows.append({**base, "senal": "BoostPres", "grupo": "plena", "valor": boost[u], "n": 60.0, "cuenta": True,
                         "flota_p10": q[0], "flota_p25": q[1], "flota_p50": q[2], "flota_p75": q[3], "flota_p90": q[4],
                         "fuente": wide.format(folder)})
            rows.append({**base, "senal": ev.IV, "grupo": "iv", "valor": 0.95 if u == "11" else 1.0,
                         "n": 3.0 if k % 7 == 0 else 10.0, "cuenta": k % 7 != 0, "flota_p10": 1.0, "flota_p25": 1.0,
                         "flota_p50": 1.0, "flota_p75": 1.0, "flota_p90": 1.0,
                         "fuente": f"oro/cda/{folder}/camion_dia.parquet"})
            rows.append({**base, "senal": "EngCoolTemp", "grupo": "oper", "valor": 90.0, "n": 60.0, "cuenta": True,
                         "flota_p10": 90.0, "flota_p25": 90.0, "flota_p50": 90.0, "flota_p75": 90.0, "flota_p90": 90.0,
                         "fuente": wide.format(folder)})
    _per_unit(pd.DataFrame(rows), gold / f"{ev.SIGNALS_TABLE}.parquet")
    oil = "datos_externos/oil/golden/cda/classified.parquet"
    _per_unit(pd.DataFrame([
        dict(semana=EV_WEEK.folder, unidad="11", flota="789C", componente="motor", elemento="Silicio",
             fecha_muestra=pd.Timestamp("2026-11-10"), numero_muestra="A1", valor=12.0, nivel_limite="Condenatorio",
             valor_limite=10.0, sentido="alto", cuenta=True, fuente=oil),
        dict(semana=EV_WEEK.folder, unidad="11", flota="789C", componente="motor", elemento="Silicio",
             fecha_muestra=pd.Timestamp("2026-08-01"), numero_muestra="A0", valor=11.0, nivel_limite="Critico",
             valor_limite=10.0, sentido="alto", cuenta=False, fuente=oil),            # older than 60 days
        dict(semana=EV_WEEK.folder, unidad="11", flota="789C", componente="motor", elemento="Hierro",
             fecha_muestra=pd.Timestamp("2026-11-10"), numero_muestra="A1", valor=30.0, nivel_limite=None,
             valor_limite=float("nan"), sentido=None, cuenta=False, fuente=oil),        # not in this cause
        dict(semana=EV_WEEK.folder, unidad="10", flota="789C", componente="motor", elemento="Silicio",
             fecha_muestra=pd.Timestamp("2026-11-10"), numero_muestra="B1", valor=4.0, nivel_limite=None,
             valor_limite=float("nan"), sentido=None, cuenta=False, fuente=oil),
    ]), gold / f"{ev.OIL_TABLE}.parquet")
    (gold / ev.TRACE_FILE).write_text(json.dumps({"reglas_version": "v1", "fuentes": []}), encoding="utf-8")


@pytest.fixture
def evidence_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    _write_evidence_client(tmp_path)
    yield tmp_path


def test_evidence_window_is_the_week_and_the_three_before():
    from src.data import operation_performance_evidence as ev

    start, end = ev.window(EV_WEEK)
    assert start == pd.Timestamp("2026-10-26") and end == pd.Timestamp("2026-11-22")


def test_read_unit_reads_only_that_unit_and_those_signals(evidence_root):
    from src.data import operation_performance_evidence as ev

    rows = ev.read_unit("cda", EV_WEEK, ev.SIGNALS_TABLE, "11", senal=["BoostPres"])
    assert set(rows["unidad"]) == {"11"} and set(rows["senal"]) == {"BoostPres"} and len(rows) == 28
    assert pd.api.types.is_datetime64_any_dtype(rows["dia"])
    assert ev.read_unit("cda", op.Week(2026, 40), ev.SIGNALS_TABLE, "11") is None     # no such week
    assert ev.has_evidence("cda", EV_WEEK) and ev.read_trace("cda", EV_WEEK)["reglas_version"] == "v1"
    assert ev.read_trace("cda", op.Week(2026, 40)) == {}


def test_cause_evidence_draws_the_signal_the_iv_and_the_oil(evidence_root):
    from src.data import operation_performance_evidence as ev

    data = op.load_week("cda", EV_WEEK)
    evidence = ev.cause_evidence(data, "11", "turbo")
    [signal] = evidence.signals                                # EngCoolTemp is not in this cause
    assert signal.label == "Presión de sobrealimentación (boost)" and signal.r_iv == 0.6
    assert signal.threshold == pytest.approx(181.0 * 0.97)     # bajo: both must hold, the lower line decides
    assert signal.condition == "cargado y a fondo" and signal.group == "plena"
    daily = signal.daily
    assert len(daily) == 28 and (daily["valor"] == 120).all() and daily["flota_p50"].iloc[0] == 181.0
    # The week's median is the verdict's value (verificacion_senales.valor_unidad).
    assert daily.loc[daily["en_semana"], "valor"].median() == pytest.approx(signal.value)
    assert len(evidence.iv) == 28 and evidence.iv["cuenta"].sum() == 24
    assert list(evidence.iv.columns) == ["dia", "iv_rel_p50", "pasadas", "cuenta"]
    [oil] = evidence.oil
    assert oil.element == "Silicio" and oil.samples["numero_muestra"].tolist() == ["A0", "A1"]
    assert oil.samples["cuenta"].tolist() == [False, True] and oil.breaches == 1
    assert evidence.published and evidence.rules_version == "v1"
    assert any(s.endswith("classified.parquet") for s in evidence.sources)
    assert any("Telemetry_Wide_With_States" in s for s in evidence.sources)
    assert ev.cause_evidence(data, "11", "filtro") is None
    assert ev.cause_evidence(data, None, "turbo") is None


def test_threshold_is_the_stricter_line():
    from src.data import operation_performance_evidence as ev

    assert ev._threshold({"direccion": "bajo", "umbral_pct": 170.0, "umbral_desvio": 174.6}) == 170.0
    assert ev._threshold({"direccion": "alto", "umbral_pct": 95.0, "umbral_desvio": 92.7}) == 95.0
    assert ev._threshold({"direccion": "alto", "umbral_pct": float("nan"), "umbral_desvio": 92.7}) == 92.7
    assert ev._threshold({"direccion": "alto"}) is None


def test_a_week_without_evidence_still_shows_the_verdict(tmp_path, monkeypatch):
    from dashboard.components import operation_performance_views as views
    from src.data import operation_performance_evidence as ev

    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    _write_evidence_client(tmp_path, evidence=False)
    evidence = ev.cause_evidence(op.load_week("cda", EV_WEEK), "11", "turbo")
    assert not evidence.published and evidence.signals[0].daily.empty and evidence.oil == []
    texts = [n.children for n in _walk(views.cause_detail(evidence)) if isinstance(getattr(n, "children", None), str)]
    assert t_("opp.cause_detail.not_published") in texts


def test_cause_detail_and_figures(evidence_root):
    from dashboard.components import operation_performance_charts as charts
    from dashboard.components import operation_performance_views as views
    from src.data import operation_performance_evidence as ev

    evidence = ev.cause_evidence(op.load_week("cda", EV_WEEK), "11", "turbo")
    signals = charts.cause_signals_figure(evidence)
    names = {tr.name for tr in signals.data}
    assert names >= {"11", t_("opp.cause_detail.fleet_median"), t_("opp.cause_detail.iv_day"),
                     t_("opp.cause_detail.threshold")}
    # no week-value line; the fleet band starts hidden (a click on its legend entry shows it)
    band = [tr for tr in signals.data if tr.legendgroup == "band"]
    assert band and all(tr.visible == "legendonly" for tr in band)
    [threshold] = [tr for tr in signals.data if tr.name == t_("opp.cause_detail.threshold")]
    assert list(threshold.y) == pytest.approx([181.0 * 0.97] * 2)   # over the evaluated week only
    oil = charts.cause_oil_figure(evidence)
    oil_names = [tr.name for tr in oil.data]
    assert oil_names.count(t_("opp.cause_detail.oil_breach")) == 1    # only the breach that counts is marked
    [breach] = [tr for tr in oil.data if tr.name == t_("opp.cause_detail.oil_breach")]
    assert len(breach.x) == 1
    detail = views.cause_detail(evidence)
    graphs = [n for n in _walk(detail) if type(n).__name__ == "Graph"]
    assert len(graphs) == 2                                    # telemetry + oil: never more
    texts = " ".join(n.children for n in _walk(detail) if isinstance(getattr(n, "children", None), str))
    # how it was measured, in plain words; no file names nor rule versions (the user has no access to them)
    assert t_("opp.cause_detail.measured.plena") in texts
    assert ".parquet" not in texts and "datos_externos" not in texts and "Reglas" not in texts
    title = charts._signal_title(evidence.signals[0])
    assert t_("opp.cause_detail.standing.low") in title and t_("opp.cause_detail.follows") in title
    assert views.cause_detail(None) is not None


def test_no_mechanical_cause_lists_the_causes_it_sums_up(evidence_root):
    from dashboard.components import operation_performance_views as views
    from src.data import operation_performance_evidence as ev

    evidence = ev.cause_evidence(op.load_week("cda", EV_WEEK), "12", op.NO_MECHANICAL_CAUSE)
    assert evidence.no_mechanical_cause and evidence.published and not evidence.empty
    assert evidence.checked[["causa", "veredicto"]].values.tolist() == [["Turbo / admisión de aire", op.DESCARTADA]]
    assert evidence.signals == [] and evidence.oil == []
    detail = views.cause_detail(evidence)
    assert not [n for n in _walk(detail) if type(n).__name__ == "Graph"]      # no charts: a table
    texts = [n.children for n in _walk(detail) if isinstance(getattr(n, "children", None), str)]
    assert t_("opp.cause_detail.checked_title") in texts and "Turbo / admisión de aire" in texts
    assert t_("opp.cause_detail.no_evidence") not in texts


def t_(key, **kwargs):
    from src.i18n import t

    return t(key, **kwargs)


def test_cause_rows_turn_the_card(evidence_root):
    from dash.exceptions import PreventUpdate

    from dashboard.callbacks import operation_performance_callbacks as cb

    table = cb.update_unit_causes("11", "cda", EV_WEEK.folder, "all")
    rows = [n for n in _walk(table) if isinstance(getattr(n, "id", None), dict) and n.id.get("type") == "opp-cause-row"]
    assert [r.id["hipotesis"] for r in rows] == ["turbo"]
    _trigger('{"hipotesis":"turbo","type":"opp-cause-row"}.n_clicks', 1)
    assert cb.select_cause([1], 0, "11") == "turbo"
    _trigger('{"hipotesis":"turbo","type":"opp-cause-row"}.n_clicks', 0)
    with pytest.raises(PreventUpdate):                         # the table redrawn is not a click
        cb.select_cause([0], 0, "11")
    _trigger("opp-cause-back-btn.n_clicks", 1)
    assert cb.select_cause([0], 1, "11") is None
    _trigger("opp-unit.value", "12")
    assert cb.select_cause([0], 1, "12") is None               # another unit: back to the table
    detail, flip = cb.show_cause("turbo", "11", "cda", EV_WEEK.folder, "all")
    assert flip == "opp-flip opp-flip--back" and detail is not None
    assert cb.show_cause(None, "11", "cda", EV_WEEK.folder, "all") == (None, "opp-flip")


REAL_DATA = __import__("pathlib").Path(__file__).resolve().parents[1] / "data"


@pytest.mark.parametrize("client, number", [("cda", 29), ("capstone", 47)])
def test_real_evidence_matches_the_verdict_and_draws(client, number, monkeypatch):
    """With the gold synced from S3: for every possible cause, the week's median of the published daily
    series is the verdict's value, and the back of the card builds."""
    from dashboard.components import operation_performance_views as views
    from src.data import operation_performance_evidence as ev

    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(REAL_DATA))
    week = op.Week(2026, number)
    if not ev.has_evidence(client, week):
        pytest.skip("no local evidence of the week")
    data = op.load_week(client, week)
    checked = 0
    for unit, hypothesis in data.verificacion[["unidad", "hipotesis"]].drop_duplicates().itertuples(index=False):
        evidence = ev.cause_evidence(data, unit, hypothesis)
        for s in evidence.signals:
            if s.value is None or s.daily.empty:
                continue
            week_days = s.daily[s.daily["en_semana"]]["valor"].dropna()
            assert float(week_days.median()) == pytest.approx(s.value, rel=1e-6), (unit, hypothesis, s.signal)
            checked += 1
        assert views.cause_detail(evidence) is not None
    assert checked > 20


# ------------------------------------------------------------------------------------------------
# The unit's alerts of the week (cross with Monitoreo > Alertas)
# ------------------------------------------------------------------------------------------------

def test_alert_units_match_across_spellings():
    from src.data.operation_performance_alerts import same_unit

    assert same_unit("CA-81", "CA-81") and same_unit("T_09", "T_9") and same_unit("T-9", "T9")
    assert same_unit("09", "T_9")                       # CDA: bare number in OP-PE, T_ in the alerts
    assert not same_unit("CA-8", "CA-81") and not same_unit("T_9", "CA-9") and not same_unit("09", "T_19")
    assert not same_unit(None, "T_9") and not same_unit("09", float("nan"))


def _alerts_frame():
    # 2026-W47 is 16-11 to 22-11; Chile is UTC-3 then, so the week is [16-11 03:00, 23-11 03:00) UTC.
    return pd.DataFrame({
        "FusionID": ["A-in", "A-other-unit", "A-before", "A-sunday-night", "A-after"],
        "UnitId": ["T_3", "T_4", "T_3", "T_03", "T_3"],
        "Timestamp": pd.to_datetime(["2026-11-18 10:00", "2026-11-18 11:00", "2026-11-16 02:59",
                                     "2026-11-23 02:30", "2026-11-23 03:00"]),
        "Trigger_type": ["Telemetria", "Telemetria", "Telemetria", "Mixto", "Tribologia"],
        "sistema": ["Motor"] * 5, "componente": ["Motor"] * 5, "Trigger_Var": ["['boost']"] * 5,
        "mensaje_ia": [""] * 5, "has_telemetry": [True] * 5, "has_tribology": [False] * 5,
    })


@pytest.fixture
def alerts_scope(monkeypatch):
    import config.client_services as services
    import src.data.loaders as loaders

    asked = {}

    def fake_scope(client, *, units=None, start_date=None, end_date=None):
        asked.update(client=client, start=start_date, end=end_date)
        return _alerts_frame()

    monkeypatch.setattr(loaders, "load_alerts_for_scope", fake_scope)
    monkeypatch.setattr(services, "is_service_enabled", lambda client, service: True)
    return asked


def test_unit_week_alerts_keeps_the_units_alerts_of_the_chile_week(alerts_scope):
    from src.data.operation_performance_alerts import unit_week_alerts

    week = op.Week(2026, 47)
    found = unit_week_alerts(CLIENT, week.monday, week.sunday, "3")
    assert found["FusionID"].tolist() == ["A-sunday-night", "A-in"]          # newest first
    assert alerts_scope == {"client": CLIENT, "start": week.monday, "end": week.sunday}
    assert unit_week_alerts(CLIENT, week.monday, week.sunday, None).empty


# ------------------------------------------------------------------------------------------------
# Fleet scatter: fuel per km (GPS Analytics) and alerts of the last two weeks
# ------------------------------------------------------------------------------------------------

@pytest.fixture
def fuel_root(data_root):
    folder = data_root / "operation-performance" / "testco" / op.GPS_ANALYTICS / op.FUEL_FOLDER
    folder.mkdir(parents=True)
    pd.DataFrame({"unidad": ["T1", "T2", "T3"], "litros": [1000.0, 500.0, 900.0], "km_con_dato": [100.0, 50.0, 0.0],
                  "dias_operativos": [3, 1, 0]}).to_parquet(folder / "Week46Year2026.parquet")
    pd.DataFrame({"unidad": ["T1", "T2", "T3"], "litros": [600.0, 700.0, 900.0], "km_con_dato": [100.0, 50.0, 90.0],
                  "dias_operativos": [2, 1, 1]}).to_parquet(folder / "Week47Year2026.parquet")
    return data_root


def test_fuel_per_km_adds_the_window_before_dividing(fuel_root):
    data = op.load_week(CLIENT, op.Week(2026, 47))
    one = op.fuel_per_km(data)
    assert one["T1"] == pytest.approx(6.0)
    assert pd.isna(one["T2"])                                    # a single good day is not enough
    two = op.fuel_per_km(op.fleet_window(data, 2))
    assert two["T1"] == pytest.approx(8.0)                       # 1600 l / 200 km, not the mean of 10 and 6
    assert two["T2"] == pytest.approx(12.0)
    assert pd.isna(two["T3"])


def test_fuel_holds_only_the_units_the_viewer_may_see(fuel_root, unit_filter_config, signed_in):
    """fuel_per_km reads GPS Analytics on its own, not through load_table: it narrows the same way."""
    unit_filter_config("enabled: true\nclients:\n  testco:\n    units: [T3]\nexcluded_units:\n  testco: [T2]\n")
    signed_in(ADMIN_USER)
    data = op.load_week(CLIENT, op.Week(2026, 47))
    assert sorted(op.fuel_per_km(op.fleet_window(data, 2)).index) == ["T1", "T3"]      # the exclusion only
    signed_in(CLIENT_USER)
    assert list(op.fuel_per_km(op.fleet_window(data, 2)).index) == ["T3"]


def test_fuel_is_the_default_axis_only_when_published(week47):
    from dashboard.tabs import tab_operation_performance as tab

    assert op.fuel_per_km(week47).empty
    assert op.FUEL_METRIC not in tab.scatter_x_options(week47)


def test_scatter_opens_on_the_fuel_and_names_the_units_without_it(fuel_root, alerts_scope, monkeypatch):
    import src.data.loaders as loaders
    from dashboard.callbacks import operation_performance_callbacks as cb
    from dashboard.components import operation_performance_charts as charts
    from dashboard.tabs import tab_operation_performance as tab

    monkeypatch.setattr(loaders, "client_has_alert_partitions", lambda client: True)
    assert tab.scatter_x_options(op.load_week(CLIENT, op.Week(2026, 47)))[0] == op.FUEL_METRIC
    figure, how, *_ = cb.update_fleet("dispersion", None, CLIENT, "Week47Year2026", "all")
    assert figure.layout.xaxis.title.text == charts.stress_label(op.FUEL_METRIC)
    drawn = {row[0] for trace in figure.data if trace.customdata is not None for row in trace.customdata}
    assert drawn == {"T1"}
    assert "T2" in how and "09-11-2026" in how and "22-11-2026" in how


def test_alert_states_and_radius():
    from dashboard.components import operation_performance_charts as charts
    from src.data import operation_performance_alerts as oa

    assert [oa.alert_state(n) for n in (0, 1, 2, 5, 6)] == [
        oa.ALERTS_NORMAL, oa.ALERTS_NORMAL, oa.ALERTS_SOME, oa.ALERTS_SOME, oa.ALERTS_ABNORMAL]
    assert charts.ALERT_SIZE[oa.ALERTS_ABNORMAL] == 2 * charts.ALERT_SIZE[oa.ALERTS_NORMAL]
    stress = pd.DataFrame({"unidad": ["A", "B", "C"], "flota": "F", "decision": op.CONFORME, "iv_p50": [1.1, 1.2, 1.3],
                           "l_km": [10.0, 11.0, 12.0], "viajes": [5, 50, 9]})
    figure = charts.stress_scatter_figure(stress, "l_km", "iv_p50", alerts={"A": 1, "B": 3, "C": 9})
    size = dict(zip([row[0] for row in figure.data[0].customdata], figure.data[0].marker.size))
    assert size == {"A": 14, "B": 21, "C": 28}
    assert len(figure.data) == 1 + len(oa.ALERT_STATES)          # and what each size means
    plain = charts.stress_scatter_figure(stress, "l_km", "iv_p50")
    assert set(plain.data[0].marker.size) == {14} and len(plain.data) == 1
    # A truck whose alerts are not known is hollow, never "0 alerts".
    partial = charts.stress_scatter_figure(stress, "l_km", "iv_p50", alerts={"A": 0, "B": 3}).data[0]
    look = {row[0]: (symbol, row[2]) for row, symbol in zip(partial.customdata, partial.marker.symbol)}
    assert look["C"][0] == "circle-open" and charts.t("opp.scatter.alerts_no_data") in look["C"][1]
    assert look["A"][0] == "circle"


def test_fleet_alert_counts_covers_the_two_weeks(monkeypatch):
    import src.data.loaders as loaders
    from src.data.operation_performance_alerts import fleet_alert_counts

    asked = {}

    def scope(client, *, units=None, start_date=None, end_date=None):
        asked.update(start=start_date, end=end_date)
        return pd.DataFrame({"UnitId": ["T_9", "T_9", "T_9", "T_10", "T_9"], "Timestamp": pd.to_datetime([
            "2026-11-09 03:00", "2026-11-23 02:59", "2026-11-09 02:59", "2026-11-15 12:00", "2026-11-23 03:00"])})

    monkeypatch.setattr(loaders, "load_alerts_for_scope", scope)
    monkeypatch.setattr(loaders, "client_has_alert_partitions", lambda client: True)
    week = op.Week(2026, 47)
    assert fleet_alert_counts("cda", week.sunday, ["09", "10", "11"]) == {"09": 2, "10": 1, "11": 0}
    assert asked == {"start": date(2026, 11, 9), "end": week.sunday}
    monkeypatch.setattr(loaders, "client_has_alert_partitions", lambda client: False)
    assert fleet_alert_counts("cda", week.sunday, ["09"]) is None


def test_fleet_alert_counts_leaves_out_the_units_the_viewer_may_not_see(monkeypatch, tmp_path):
    import src.data.loaders as loaders
    from src.data import unit_filter
    from src.data.operation_performance_alerts import fleet_alert_counts

    path = tmp_path / "unit_filter.yaml"
    path.write_text("enabled: true\nclients:\n  testco:\n    units: [T1]\n", encoding="utf-8")
    monkeypatch.setattr(unit_filter, "CONFIG_PATH", path)
    unit_filter.reset_cache()
    monkeypatch.setattr(loaders, "client_has_alert_partitions", lambda client: True)
    monkeypatch.setattr(loaders, "load_alerts_for_scope", lambda client, **_: pd.DataFrame())
    try:
        with unit_filter.viewing_as(admin=False):
            assert fleet_alert_counts("testco", date(2026, 11, 22), ["T1", "T2"]) == {"T1": 0}
        with unit_filter.viewing_as(admin=True):
            assert fleet_alert_counts("testco", date(2026, 11, 22), ["T1", "T2"]) == {"T1": 0, "T2": 0}
    finally:
        monkeypatch.undo()
        unit_filter.reset_cache()


def test_unit_alerts_table_links_each_alert_to_its_detail(alerts_scope):
    from dash import dcc

    from dashboard.components import operation_performance_views as views
    from src.i18n import t

    week = op.Week(2026, 47)
    table = views.unit_alerts(CLIENT, week, "T3")
    links = [n for n in _walk(table) if isinstance(n, dcc.Link)]
    assert [link.href for link in links] == ["/monitoring/alerts?alert=A-sunday-night", "/monitoring/alerts?alert=A-in"]
    rows = [n for n in _walk(table) if type(n).__name__ == "Tr"]
    assert len(rows) == 3                                                   # header + 2 alerts
    none = views.unit_alerts(CLIENT, week, "T9")
    assert t("opp.alerts.none", unit="T9", period=t("opp.alerts.period", start="16-11", end="22-11-2026")) in str(none)
    assert t("opp.alerts.select_unit") in str(views.unit_alerts(CLIENT, week, None))


def test_unit_alerts_without_the_alerts_service(monkeypatch):
    import config.client_services as services
    from dashboard.components import operation_performance_views as views
    from src.i18n import t

    monkeypatch.setattr(services, "is_service_enabled", lambda client, service: False)
    assert t("opp.alerts.no_service") in str(views.unit_alerts(CLIENT, op.Week(2026, 47), "T3"))


def test_unit_alerts_callback_follows_the_unit(data_root, alerts_scope):
    from dash import dcc

    from dashboard.callbacks import operation_performance_callbacks as cb

    redrawn = cb.update_unit_alerts("T3", CLIENT, "Week47Year2026", "all")
    assert len([n for n in _walk(redrawn) if isinstance(n, dcc.Link)]) == 2


def test_oil_finding_is_listed_after_no_mechanical_cause_and_has_its_chip():
    """Rules 0.3: an oil limit breached that nothing ties to the slow days is listed (a risk for the engine),
    after "Sin causa mécanica", with its own chip."""
    from dashboard.components import operation_performance_views as views

    verificacion = pd.DataFrame([
        {"unidad": "T4", "hipotesis": "refrigerante", "causa": "Refrigerante en el aceite", "veredicto": op.HALLAZGO_ACEITE},
        {"unidad": "T4", "hipotesis": op.NO_MECHANICAL_CAUSE, "causa": "Pérdida no justificada",
         "veredicto": op.SIN_CAUSA_MECANICA},
        {"unidad": "T4", "hipotesis": "turbo", "causa": "Turbo degradado", "veredicto": op.DESCARTADA},
    ])
    assert op.unit_causes(verificacion, "T4")["veredicto"].tolist() == [op.SIN_CAUSA_MECANICA, op.HALLAZGO_ACEITE]
    assert op.unit_checked(verificacion, "T4") == {op.HALLAZGO_ACEITE: 1, op.DESCARTADA: 1}
    chip = views.verdict_chip(op.HALLAZGO_ACEITE)
    assert chip.children == t_("opp.causes.verdict.hallazgo_aceite") != "opp.causes.verdict.hallazgo_aceite"
    assert chip.style["background"] == views.OIL_FINDING_TONE["bg"]


def test_signal_against_its_own_history_says_so_and_draws_its_base():
    from dataclasses import replace

    import numpy as np

    from dashboard.components import operation_performance_charts as charts
    from src.data import operation_performance_evidence as ev

    week = op.Week(2026, 47)
    dias = pd.date_range(week.monday, week.sunday)
    daily = pd.DataFrame({"dia": dias, "valor": 49.0, "n": 60, "cuenta": True, "flota_p25": 60.0, "flota_p50": 70.0,
                          "flota_p75": 76.0, "flota_n": 20, "referencia": np.nan, "fuente": "x"})
    signal = ev.SignalEvidence(signal="fuel_pump_intake_pressure_psi", label=ev.signal_label("fuel_pump_intake_pressure_psi"),
                               direction="bajo", unit_of_measure="psi", value=49.0, fleet_value=70.0, percentile=5.0,
                               r_iv=None, days_r=0, abnormal=True, threshold=65.2, condition="", group="pot",
                               daily=daily, own_history=True, base_value=70.2)
    title = charts._signal_title(signal)
    assert t_("opp.cause_detail.own.changed") in title and t_("opp.cause_detail.standing.low") not in title
    evidence = ev.CauseEvidence(client="capstone", week=week, unit="CA-49", hypothesis="combustible", row={},
                                window=ev.window(week), signals=[signal])
    fig = charts.cause_signals_figure(evidence)
    [base] = [tr for tr in fig.data if tr.name == t_("opp.cause_detail.own.base")]
    assert list(base.y) == [70.2, 70.2]
    assert charts._signal_title(replace(signal, abnormal=False)).count(t_("opp.cause_detail.own.stable")) == 1

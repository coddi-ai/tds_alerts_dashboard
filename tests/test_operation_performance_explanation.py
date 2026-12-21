"""Operación y rendimiento > Explicación del desempeño: OP-PE's engine verification joined with GPS Analytics'
operational criteria (src/data/operation_performance_explanation.py), its figures and tables, the view in
the tab and its callback."""

import json

import pandas as pd
import pytest

from src.data import operation_performance as op
from src.data import operation_performance_explanation as ex

CLIENT = "testexp"
WEEK = op.Week(year=2026, number=26)


def _camiones():
    return pd.DataFrame([
        # T1: engine explains (turbo Confirmada); T2: no engine cause, operation explains (load distinguishes);
        # T3: nothing explains it; T4: Seguimiento; T5: Conforme
        dict(unidad="T1", flota="F1", decision=op.REVISAR, iv_rel_p50=0.90, iv_p50=0.92, min_perdidos_flota=20.0),
        dict(unidad="T2", flota="F1", decision=op.REVISAR, iv_rel_p50=0.94, iv_p50=0.95, min_perdidos_flota=12.0),
        dict(unidad="T3", flota="F1", decision=op.REVISAR, iv_rel_p50=0.95, iv_p50=0.97, min_perdidos_flota=9.0),
        dict(unidad="T4", flota="F1", decision=op.SEGUIMIENTO, iv_rel_p50=0.98, iv_p50=0.99, min_perdidos_flota=3.0),
        dict(unidad="T5", flota="F1", decision=op.CONFORME, iv_rel_p50=1.03, iv_p50=1.04, min_perdidos_flota=0.0),
    ])


def _verificacion():
    rows = []
    for unit in ("T1", "T2", "T3", "T4", "T5"):
        rows.append(dict(unidad=unit, hipotesis="turbo", causa="Turbo degradado",
                         veredicto=op.CONFIRMADA if unit == "T1" else op.DESCARTADA))
        rows.append(dict(unidad=unit, hipotesis="aftercooler", causa="Aftercooler sucio o con fuga",
                         veredicto=op.PARCIAL if unit == "T3" else op.DESCARTADA))
    for unit in ("T2", "T3"):
        rows.append(dict(unidad=unit, hipotesis=op.NO_MECHANICAL_CAUSE, causa="Sin causa mecánica",
                         veredicto=op.SIN_CAUSA_MECANICA))
    return pd.DataFrame(rows)


def _causas_unidad():
    states = {
        # unit: {criterion: state}
        "T1": {"carga": "No", "sector_lento": "Parcial"},
        "T2": {"carga": "Sí", "sector_lento": "Sí", "detenciones": "Sí"},
        "T3": {"tramos_dificiles": "Sí", "ruta_lenta": "Sí"},
        "T4": {"conduccion": "Parcial"},
        "T5": {},
    }
    rows = []
    for unit, given in states.items():
        for criterion, family in ex.CRITERIA:
            rows.append(dict(cliente=CLIENT, semana="2026-W26", modelo="M1", unidad=unit, criterio=criterion,
                             familia=family, estado=given.get(criterion, "No")))
    return pd.DataFrame(rows)


def _tasa_base():
    reading = {"carga": "distingue al camión", "tramos_dificiles": "no distingue", "sector_lento": "distingue la ruta",
               "ruta_lenta": "por construcción", "detenciones": "no distingue"}
    return pd.DataFrame([dict(cliente=CLIENT, criterio=c, familia=f, tasa_iv_bajo=0.2, tasa_sin_iv_bajo=0.05,
                              lift_ruta_semana=2.0 if c == "carga" else 0.8, lectura=reading.get(c, "poca muestra"))
                         for c, f in ex.CRITERIA])


@pytest.fixture
def exp_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    base = tmp_path / op.ROOT_FOLDER / CLIENT
    gold = base / op.GOLD / WEEK.folder
    gold.mkdir(parents=True)
    _camiones().to_parquet(gold / "camiones.parquet")
    _verificacion().to_parquet(gold / "verificacion.parquet")
    (gold / op.MANIFEST).write_text(json.dumps({"cliente": CLIENT}), encoding="utf-8")
    other = base / op.GOLD / op.Week(year=2026, number=27).folder        # a week GPS Analytics did not analyse
    other.mkdir(parents=True)
    _camiones().to_parquet(other / "camiones.parquet")
    (other / op.MANIFEST).write_text("{}", encoding="utf-8")
    gps = base / ex.GPS_FOLDER
    (gps / WEEK.folder).mkdir(parents=True)
    (gps / ex.PERIOD_FOLDER).mkdir(parents=True)
    _causas_unidad().to_parquet(gps / WEEK.folder / "causas_unidad.parquet")
    _tasa_base().to_parquet(gps / ex.PERIOD_FOLDER / "tasa_base.parquet")
    pd.DataFrame([dict(unidad="T1", estado="confirmado", dif_contraida=-0.05),
                  dict(unidad="T3", estado="a confirmar", dif_contraida=-0.03)]).to_parquet(
        gps / ex.PERIOD_FOLDER / "vista_camion.parquet")
    pd.DataFrame([dict(rango=1, sector_uid="S1", prioridad="persistente", semanas_candidato=4,
                       horas_perdidas_semana=1.5, persistente=True, rutas="S1A", confirmacion_terreno="pendiente")]).to_parquet(
        gps / ex.PERIOD_FOLDER / "sectores.parquet")
    (gps / "manifest.json").write_text("{}", encoding="utf-8")
    op._read_parquet_cached.cache_clear()
    return tmp_path


def _table():
    data = op.load_week(CLIENT, WEEK)
    gps = ex.load_gps(CLIENT, WEEK)
    return data, gps, ex.explanation(data, gps)


def test_engine_first_then_operation_then_no_identified_cause(exp_root):
    _data, _gps, table = _table()
    conclusion = dict(zip(table["unidad"], table["causa"]))
    assert conclusion == {"T1": ex.C_MOTOR, "T2": ex.C_OPERACION, "T3": ex.C_SIN_CAUSA,
                          "T4": ex.C_NO_APLICA, "T5": ex.C_NO_APLICA}
    t2 = table.set_index("unidad").loc["T2"]
    assert t2["operacion_explica"] == ["carga"]          # load distinguishes; stops and road never explain
    assert list(table["unidad"][:3]) == ["T1", "T2", "T3"]    # Revisar first, slowest on top


def test_a_criterion_that_does_not_tell_the_truck_apart_does_not_explain(exp_root):
    _data, _gps, table = _table()
    t3 = table.set_index("unidad").loc["T3"]
    assert t3["tramos_dificiles"] == ex.SI and t3["operacion_explica"] == []


def test_ranking_counts_units_where_each_cause_explains_or_is_present(exp_root):
    _data, gps, table = _table()
    ranking = ex.cause_ranking(ex.population(table, "revisar"), gps).set_index("causa")
    assert ranking.loc["Turbo degradado", "unidades_explica"] == ["T1"]
    assert ranking.loc["Aftercooler sucio o con fuga", "unidades_presente"] == ["T3"]
    assert ranking.loc["carga", "unidades_explica"] == ["T2"]
    # road and stops are present at most, never an explanation
    for criterion in ("sector_lento", "ruta_lenta", "detenciones"):
        assert ranking.loc[criterion, "explica"] == 0 and ranking.loc[criterion, "presente"] >= 1
    assert "conduccion" not in ranking.index                  # T4 is not in Revisar
    full = ex.cause_ranking(ex.population(table, "con_perdida"), gps).set_index("causa")
    assert full.loc["conduccion", "unidades_presente"] == ["T4"]


def test_counts_and_persistence(exp_root):
    _data, _gps, table = _table()
    counts = ex.conclusion_counts(table)
    assert counts == {ex.C_MOTOR: 1, ex.C_OPERACION: 1, ex.C_SIN_CAUSA: 1, ex.C_SIN_VERIFICAR: 0,
                      "revisar": 3, "persistentes": 1}


def test_a_week_gps_did_not_analyse_keeps_engine_and_persistence(exp_root):
    week = op.Week(year=2026, number=27)
    data, gps = op.load_week(CLIENT, week), ex.load_gps(CLIENT, week)
    assert gps is not None and not gps.analizada and gps.causas_unidad is None
    table = ex.explanation(data, gps)
    assert table["carga"].isna().all()
    assert dict(zip(table["unidad"], table["persistencia"]))["T1"] == "confirmado"


def test_no_gps_output_at_all(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    assert ex.load_gps("nadie", WEEK) is None


def test_view_and_callback_render(exp_root):
    from dashboard.callbacks import operation_performance_callbacks as cb
    from dashboard.components import operation_performance_explanation as explain
    from dashboard.tabs import tab_operation_performance as tab

    data = op.load_week(CLIENT, WEEK)
    view = tab._explanation_view(data)       # the whole page needs the other views' tables too
    assert "explicacion" in tab.VIEWS and len(view) == 4      # no notice: GPS Analytics analysed the week
    figure, caption, units = cb.update_explanation("revisar", CLIENT, WEEK.folder, "all")
    assert len(figure.data) == 4 and "3" in caption           # explains, present, and the two legend swatches
    ids = [c.id for c in _walk(units) if isinstance(getattr(c, "id", None), dict)]
    assert {i["unit"] for i in ids if i["type"] == explain.UNIT_BUTTON} == {"T1", "T2", "T3"}


def _walk(component):
    yield component
    children = getattr(component, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    elif children is not None and hasattr(children, "children"):
        yield from _walk(children)

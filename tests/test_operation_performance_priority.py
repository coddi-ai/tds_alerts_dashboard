"""Qué revisar primero: the signals of each area, their order and the card."""

import pandas as pd
import pytest

from src.data import operation_performance as op
from src.data import operation_performance_gps as gd
from src.data import operation_performance_priority as pr

WEEK = op.Week(2026, 28)


def _data() -> op.WeekData:
    trucks = pd.DataFrame({"unidad": ["1", "2", "3", "4", "5"], "flota": "789C", "iv_rel_p50": [1.0, 0.90, 0.99, 1.02, 0.98],
                           "decision": [op.CONFORME, op.REVISAR, op.SEGUIMIENTO, op.CONFORME, op.SEGUIMIENTO]})
    verdicts = pd.DataFrame({"unidad": ["2", "3", "4", "1"], "causa": ["Turbo", "Refrigerante", "Refrigerante", "Filtro"],
                             "veredicto": [op.CONFIRMADA, op.HALLAZGO_ACEITE, op.HALLAZGO_ACEITE, op.DESCARTADA]})
    return op.WeekData(client="testco", week=WEEK, camiones=trucks, verificacion=verdicts)


def _gps() -> gd.GpsData:
    units = ["1", "2", "3", "4", "5"]
    days = pd.DataFrame({"unidad": ["4"] * 3 + ["5"] * 2, "dia": ["2026-07-06", "2026-07-07", "2026-07-08", "2026-07-06", "2026-07-07"],
                         "senal": "slip_trn", "valor": 1.6, "referencia": 1.0, "alto": True, "tope": False})
    return gd.GpsData(
        client="testco", tendencias=days,
        vista_camion=pd.DataFrame({"unidad": units, "estado": [None, "confirmado", "a confirmar", None, None]}),
        ficha_camion=pd.DataFrame({"unidad": units, "modelo": "789C", "enlaces_medidos": 100, "enlaces_lentos": [5, 60, 5, 5, 5],
                                   **{f"frac_{k}": 0.1 for k in gd.BUDGET_WHOLE}}),
        consumo_camion=pd.DataFrame({"unidad": units, "modelo": "789C", "l_km": 10.0, "l_km_rel": [1.0, 1.08, 1.06, 1.04, 0.9]}),
        viajes=pd.DataFrame({"unidad": ["2"] * 10 + ["4"] * 10, "toneladas": [200.0] * 2 + [170.0] * 8 + [200.0] + [170.0] * 9, "pesaje_valido": True}),
        vistas={"carga_nominal_t": {"789C": 177.0}, "semanas": ["2026-W25", "2026-W28"]})


def _walk(node):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
    elif node is not None:
        yield node
        if not isinstance(node, str):
            yield from _walk(getattr(node, "children", None))


def test_trucks_go_by_areas_then_strong_areas():
    items = pr.priorities(_data(), _gps(), 177)
    # 3: speed (to confirm), oil finding and fuel; 4: oil finding and slip. 5 has only two flagged days: isolated.
    assert [i.unit for i in items] == ["2", "3", "4"]
    first, second, third = items
    assert set(first.areas) == {"velocidad", "motor", "consumo", "carga"} and first.strong_areas == 4
    assert [s.key for s in first.areas["velocidad"]] == ["week", "period", "links"]
    assert first.areas["carga"][0].values["share"] == pytest.approx(0.2)             # truck 4, at 10 %, is not flagged
    assert set(second.areas) == {"velocidad", "motor", "consumo"} and second.strong_areas == 1
    assert set(third.areas) == {"motor", "frenos"}


def test_what_the_client_does_not_measure_is_not_an_area():
    data, gps = _data(), _gps()
    assert pr.available_areas(data, gps) == list(pr.AREAS)
    gps.viajes, gps.tendencias = gps.viajes.iloc[:0], gps.tendencias.iloc[:0]
    assert pr.available_areas(data, gps) == ["velocidad", "motor", "consumo"]
    assert pr.available_areas(data, None) == ["velocidad", "motor"]
    assert [i.unit for i in pr.priorities(data, None)] == ["2", "3", "4"]            # the week alone still sorts
    assert pr.priorities(None, None) == [] and pr.priorities(op.WeekData("testco", WEEK), gps) == []


def test_the_card_shows_the_first_ones_and_folds_the_rest():
    from dashboard.components.operation_performance_priority import UNIT_BUTTON, priority_card
    from src.i18n import t

    nodes = list(_walk(priority_card(_data(), _gps())))
    ids = [n.id for n in nodes if isinstance(getattr(n, "id", None), dict)]
    assert [i["unit"] for i in ids if i["place"] == "card"] == ["2", "3", "4"]
    assert len({(i["unit"], i["place"]) for i in ids}) == len(ids) and {i["type"] for i in ids} == {UNIT_BUTTON}
    text = " ".join(n for n in nodes if isinstance(n, str))
    assert "Turbo" in text and "+8 % de L/km" in text and "opp.priority" not in text
    assert t("opp.gps.top.of", n=3, total=5) in text
    alone = list(_walk(priority_card(_data(), None)))                                  # without GPS Analytics
    assert t("opp.priority.one", n=2) in " ".join(n for n in alone if isinstance(n, str))


def test_a_click_opens_the_evidence_and_a_redraw_does_not(monkeypatch):
    from types import SimpleNamespace

    from dash.exceptions import PreventUpdate

    from dashboard.callbacks import operation_performance_callbacks as cb

    options = [{"value": "2"}]

    def trigger(unit, value):
        monkeypatch.setattr(cb, "ctx", SimpleNamespace(triggered_id={"type": cb.UNIT_BUTTON, "unit": unit, "place": "card"},
                                                       triggered=[{"value": value}]))

    trigger("2", 1)
    assert cb.open_priority_unit([1], options) == ("2", "unidad")
    for unit, value in (("2", 0), ("9", 1)):
        trigger(unit, value)
        with pytest.raises(PreventUpdate):
            cb.open_priority_unit([value], options)

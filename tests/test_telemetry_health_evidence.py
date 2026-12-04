"""Evidence of a functional group in Monitoreo: Telemetría (mockup "3 · Evidencia")."""

from datetime import date

import pandas as pd
import pytest
from flask import Flask

from dashboard.components import telemetry_health_view as view
from dashboard.components.telemetry_health_charts import build_evidence_figure
from src.data import telemetry_health as th
from src.i18n import LANGUAGE_COOKIE
from tests import telemetry_health_support as support


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    support.publish(tmp_path / "_prueba_modelo_v2")
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv(th.ROOT_ENV, raising=False)
    th.reset_cache()
    yield th.load_health_snapshot("cda")
    th.reset_cache()


def _english():
    return Flask(__name__).test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=en"})


def test_group_header_counts_its_signals(snapshot):
    header = view.group_header(snapshot, "T_12", "ENGINE", "COOLING")
    assert header["name"] == "Refrigeración" and header["status"] == "ABNORMAL"
    assert header["line"] == "Grupo funcional del motor · 1 señal, 1 fuera de lo normal · revisar ahora"
    assert header["check"] == "Revisar el radiador."
    assert view.group_header(snapshot, "T_12", "ENGINE", "NOPE") is None


def test_signals_say_why_with_the_rule_and_the_fleet(snapshot):
    rows = view.signal_rows(snapshot, "T_12", "ENGINE", "COOLING")
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "Anormal"
    assert row["why"] == "Sobre el límite crítico el 68 % de una hora móvil (la regla exige 50 %)"
    assert row["median"] == "92,3 °C · flota 85,4 °C"
    normal = view.signal_rows(snapshot, "T_12", "ENGINE", "OIL_PRESSURE")[0]
    assert normal["why"] == "Sin pre-alertas activas"
    missing = view.signal_rows(snapshot, "T_10", "ENGINE", "COOLING")[0]
    assert missing["why"] == "Sin minutos evaluados ese día"
    assert view.default_signal(rows, None) == "EngCoolTemp"


def test_four_cards_back_the_status(snapshot):
    cards = view.evidence_cards(view.signal_detail(snapshot, "T_12", "EngCoolTemp"))
    assert [c["title"] for c in cards] == ["Regla que lo activó", "Frente a la flota", "Frente a su historia",
                                           "Calidad del dato"]
    assert cards[0]["value"] == "68 %" and cards[0]["unit"] == "de una hora móvil, sobre el límite crítico"
    assert cards[0]["note"] == "Exige 50 % · 17-10 14:00"
    assert cards[1]["value"] == "92,3 °C" and cards[1]["unit"] == "vs 85,4 °C en la flota"
    assert cards[2]["value"] == "+4,2 °C" and cards[3]["value"] == "90 %"
    assert cards[3]["note"] == "Sin señal plana · límites v20261001"
    no_rule = view.evidence_cards(view.signal_detail(snapshot, "T_12", "EngOilPres"))
    assert no_rule[0]["value"] == "—"


def test_english_numbers_use_a_decimal_point(snapshot):
    with _english():
        row = view.signal_rows(snapshot, "T_12", "ENGINE", "COOLING")[0]
        assert row["median"] == "92.3 °C · fleet 85.4 °C"
        assert row["why"] == "Above the critical limit 68 % of a rolling hour (the rule requires 50 %)"


def test_operating_states_put_operation_first():
    daily = pd.DataFrame({"operating_state": ["ALL", "IDLE", "OPERATIONAL"]})
    states = view.state_options(daily)
    assert states == ["OPERATIONAL", "IDLE", "ALL"] and view.default_state(states, None) == "OPERATIONAL"
    assert view.default_state(states, "IDLE") == "IDLE" and view.state_options(pd.DataFrame()) == ["ALL"]


def test_chart_shows_30_of_90_days_with_limits_trend_and_trigger(snapshot):
    daily = th.load_signal_daily("cda", "T_12", "EngCoolTemp", date(2026, 10, 18), days=90)
    figure = build_evidence_figure(daily, date(2026, 10, 18), "°C", date(2026, 10, 17))
    names = [trace.name for trace in figure.data]
    assert "Mediana del día" in names and "p05–p95" in names and "Mínimo y máximo" in names
    assert any(n.startswith("Tendencia") for n in names)
    assert "Crítico 110,0 °C" in names and "Marginal 100,0 °C" in names
    assert figure.layout.xaxis.rangeslider.visible
    start, end = (pd.Timestamp(v) for v in figure.layout.xaxis.range)
    assert (end - start).days == 30
    assert len(figure.data[3].x) == 90                                         # median: 90 days loaded
    assert any("activó la pre-alerta (17-10)" in (s.text or "") for s in figure.layout.annotations)
    wide = build_evidence_figure(daily, date(2026, 10, 18), "°C", None, visible_days=90)
    assert (pd.Timestamp(wide.layout.xaxis.range[1]) - pd.Timestamp(wide.layout.xaxis.range[0])).days == 90


def test_chart_without_data_says_so():
    figure = build_evidence_figure(pd.DataFrame(), date(2026, 10, 18))
    assert "No hay datos diarios" in figure.layout.annotations[0].text


def test_callbacks_render_the_evidence(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    header, signals, style, signal = cb.render_group_evidence("COOLING", "ENGINE", "T_12", "cda")
    assert signal == "EngCoolTemp" and "Refrigeración" in str(header) and style == {}
    assert "telemetry-evidence-signal-table" in str(signals) and "Tiempo" not in str(signals)
    assert cb.render_group_evidence(None, "ENGINE", "T_12", "cda")[2] == {"display": "none"}
    options, state = cb.update_state_options("EngCoolTemp", "T_12", "cda", None)
    assert state == "OPERATIONAL" and {o["value"] for o in options} == {"OPERATIONAL", "ALL"}
    title, text, figure, cards = cb.update_evidence("EngCoolTemp", "OPERATIONAL", 30, "T_12", "cda")
    assert title == "Evidencia · Temperatura de refrigerante" and "68 %" in str(text)
    assert "redactado por IA" not in str(text)
    assert len(figure.data) > 3 and "Regla que lo activó" in str(cards)
    assert cb.choose_signal([0], [{"signal": "EngCoolTemp"}]) == "EngCoolTemp"
    empty_title, *_ = cb.update_evidence(None, None, 30, "T_12", "cda")
    assert empty_title.startswith("Seleccione")


def _daily(values, n_valid=None, start=date(2026, 10, 9)):
    days = pd.date_range(start, periods=len(values), freq="D")
    frame = pd.DataFrame({"date": days.date, "p50": values, "p05": [v - 10 if v == v else None for v in values],
                          "p95": [v + 10 if v == v else None for v in values], "marginal_above": 400.0})
    if n_valid is not None:
        frame["n_valid"] = n_valid
    return frame.dropna(subset=["p50"])


def _trace(figure, name):
    return next(trace for trace in figure.data if trace.name == name)


def test_the_trend_breaks_where_a_day_has_no_data():
    nan = float("nan")
    values = [300.0] * 4 + [nan] * 3 + [310.0] * 3
    figure = build_evidence_figure(_daily(values), date(2026, 10, 18), "°C")
    y = list(_trace(figure, "Tendencia (mediana móvil 7 días)").y)
    assert all(v != v for v in y[-6:-3])                                   # no line over the three empty days
    assert y[-1] == pytest.approx(310.0)                                   # median of 300, 310, 310, 310


def test_days_with_few_minutes_are_hollow_and_left_out_of_the_trend():
    values = [300.0] * 9 + [150.0]
    figure = build_evidence_figure(_daily(values, n_valid=[600] * 9 + [80]), date(2026, 10, 18), "°C")
    full = list(_trace(figure, "Mediana del día").y)
    short = list(_trace(figure, "Día con pocas horas").y)
    assert full[-1] != full[-1] and short[-1] == 150.0
    assert list(_trace(figure, "Tendencia (mediana móvil 7 días)").y)[-1] == pytest.approx(300.0)
    without = build_evidence_figure(_daily(values), date(2026, 10, 18), "°C")
    assert "Día con pocas horas" not in [trace.name for trace in without.data]


def test_the_legend_is_above_and_the_axis_fits_the_data_and_limits():
    figure = build_evidence_figure(_daily([300.0] * 10), date(2026, 10, 18), "°C")
    assert figure.layout.legend.y > 1
    low, high = figure.layout.yaxis.range
    assert 250 < low < 290 and 400 < high < 420                            # not from 0; the limit at 400 fits


def test_the_side_of_the_limit_follows_the_signal_direction():
    base = {"status_reason": "MEDIUM_PRE_ALERT", "trigger_level": "CONDEMNING", "trigger_fraction": 0.49,
            "trigger_threshold": 0.3, "trigger_window_kind": "LOCAL_DAY"}
    assert view.reason_text(dict(base, direction="BELOW")) == \
        "Bajo el límite condenatorio el 49 % del día (la regla exige 30 %)"      # a coolant pressure fires low
    assert view.reason_text(dict(base, direction="BOTH")).startswith("Fuera del límite condenatorio")
    assert view.evidence_cards(dict(base, direction="BELOW"))[0]["unit"] == "del día, bajo el límite condenatorio"

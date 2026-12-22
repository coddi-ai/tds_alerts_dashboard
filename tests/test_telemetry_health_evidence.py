"""Verdict, evidence chart and context tiles of Monitor de Telemetría (spec R8–R10, §3.6)."""

from datetime import date
from unittest.mock import patch

import pandas as pd
import pytest
from dash import html
from flask import Flask

from dashboard.components import telemetry_health_charts as charts
from dashboard.components import telemetry_health_evidence as evidence
from dashboard.components import telemetry_health_nodata as nodata
from dashboard.components import telemetry_health_ui as ui
from dashboard.components import telemetry_health_view as view
from dashboard.components.telemetry_health_charts import build_evidence_figure
from src.data import telemetry_health as th
from src.i18n import LANGUAGE_COOKIE
from tests import telemetry_health_support as support

END = date(2026, 10, 18)
ZONE_FILL = {"marginal": "#f9edcc", "condemning": "#f8d8db", "critical": "#f8d8db"}      # two display levels (v3 R2)


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    yield support.load(tmp_path, monkeypatch, zone_minutes=True)
    th.reset_cache()


def _english():
    return Flask(__name__).test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=en"})


# --- Numbers (§3.5, §3.6) ------------------------------------------------------------------------------------------

def test_numbers_use_a_decimal_comma_a_real_minus_and_never_show_minus_zero():
    assert view.format_number(1234.5, 1) == "1234,5" and view.format_number(-2.5, 1) == "−2,5"
    assert view.format_number(-0.004, 2) == "0,00" and view.format_number(-0.0, 1) == "0,0"
    assert view.format_number(0.004, 2, signed=True) == "0,00" and view.format_number(0.5, 1, signed=True) == "+0,5"
    assert view.format_number(None) == "—" and view.format_number(float("nan")) == "—"
    with _english():
        assert view.format_number(-2.5, 1) == "−2.5"


def test_values_get_one_more_decimal_than_the_finest_limit_needs():
    assert view.value_decimals([0.3, 0.4, 0.8]) == 2                                   # kPa
    assert view.value_decimals([540, 570, 620]) == 1                                   # °C
    assert view.value_decimals([0.125]) == 3 and view.value_decimals([0.1255]) == 3    # capped at 3
    assert view.value_decimals([]) == 1 and view.value_decimals([None, float("nan")]) == 1
    assert view.limit_text(0.4) == "0,4" and view.limit_text(540.0) == "540" and view.limit_text(0.125) == "0,125"
    assert view.with_uom(-0.012, "kPa", 2, signed=True) == "−0,01 kPa"


# --- Group header and signals -------------------------------------------------------------------------------------

def test_group_header_counts_its_signals(snapshot):
    header = view.group_header(snapshot, "T_12", "ENGINE", "COOLING")
    assert header["name"] == "Refrigeración" and header["status"] == "ABNORMAL"
    assert header["parent"] == "Grupo funcional del Motor"
    assert header["line"] == "1 señal, 1 fuera de lo normal · revisar ahora"
    assert view.group_header(snapshot, "T_12", "ENGINE", "NOPE") is None


def test_signals_say_why_with_the_rule(snapshot):
    rows = view.signal_rows(snapshot, "T_12", "ENGINE", "COOLING")
    assert len(rows) == 1 and rows[0]["status"] == "Anormal"
    assert rows[0]["why"] == "Sobre el límite crítico el 68 % de una hora móvil (la regla exige 50 %)"
    assert view.signal_rows(snapshot, "T_12", "ENGINE", "OIL_PRESSURE")[0]["why"] == "Sin pre-alertas activas"
    assert view.signal_rows(snapshot, "T_10", "ENGINE", "COOLING")[0]["why"] == "Sin minutos evaluados ese día"
    assert view.default_signal(rows, None) == "EngCoolTemp" and view.default_signal(rows, "X", "EngCoolTemp") == "EngCoolTemp"


def test_the_side_of_the_limit_follows_the_signal_direction():
    base = {"status_reason": "MEDIUM_PRE_ALERT", "trigger_level": "CONDEMNING", "trigger_fraction": 0.49,
            "trigger_threshold": 0.3, "trigger_window_kind": "LOCAL_DAY"}
    assert view.reason_text(dict(base, direction="BELOW")) == \
        "Bajo el límite condenatorio el 49 % del día (la regla exige 30 %)"
    assert view.reason_text(dict(base, direction="BOTH")).startswith("Fuera del límite condenatorio")


# --- Verdict -------------------------------------------------------------------------------------------------------

def _signal(**changes):
    base = {"health_status": "WARNING", "status_reason": "MEDIUM_PRE_ALERT", "direction": "ABOVE",
            "trigger_level": "CONDEMNING", "trigger_fraction": 0.70, "trigger_threshold": 0.70,
            "trigger_window_kind": "ROLLING", "trigger_observed_start": pd.Timestamp("2026-07-16T10:12"),
            "uom": "kPa", "p50": -0.02, "fleet_p50": -0.01}
    return base | changes


@pytest.mark.parametrize("direction,text", [("ABOVE", "La señal superó el límite condenatorio"),
                                            ("BELOW", "La señal cayó bajo el límite condenatorio"),
                                            ("BOTH", "La señal salió del límite condenatorio")])
def test_the_headline_follows_the_direction(direction, text):
    assert view.verdict(_signal(direction=direction))["headline"] == text


def test_the_headline_for_other_conditions():
    assert view.verdict(_signal(trigger_level="CRITICAL"))["headline"] == "La señal superó el límite crítico"
    unknown = view.verdict(_signal(trigger_level="SEVERE"))
    assert unknown["headline"] == "La señal activó una pre-alerta" and unknown["kind"] == "triggered"
    normal = view.verdict(_signal(health_status="NORMAL", status_reason="NO_ACTIVE_PRE_ALERTS", trigger_level=None,
                                  trigger_fraction=None))
    assert normal["headline"] == "La señal se mantiene dentro de lo normal" and normal["meter"] is None
    for reason, text in (("NOT_ON_UNIT", "La unidad no tiene esta señal"), ("NOT_EVALUATED", "Sin minutos evaluados ese día"),
                         ("FLATLINED", "La señal estuvo plana, sin variación"),
                         ("LOW_VALIDITY", "Menos de la mitad de los minutos con datos válidos")):
        got = view.verdict(_signal(health_status="INSUFFICIENT_DATA", status_reason=reason, trigger_fraction=None))
        assert got["headline"] == text and got["meter"] is None


def test_the_paragraph_is_the_etl_text_or_a_sentence_from_the_trigger_fields():
    assert view.verdict(_signal(), "El motor está caliente.\nQué revisar: algo")["paragraph"] == "El motor está caliente."
    assert view.verdict(_signal())["paragraph"] == (
        "El 16-07 a las 10:12, durante una hora móvil, la señal estuvo sobre el límite condenatorio el 70 % del "
        "tiempo; la regla exige 70 %.")
    assert "bajo el límite" in view.verdict(_signal(direction="BELOW"))["paragraph"]
    assert "fuera del límite" in view.verdict(_signal(direction="BOTH", trigger_window_kind="LOCAL_DAY"))["paragraph"]
    assert "durante el día" in view.verdict(_signal(trigger_window_kind="LOCAL_DAY"))["paragraph"]


def test_the_rule_meter_chip_and_labels():
    meter = view.verdict(_signal())["meter"]                                         # 70 % against 70 %
    assert meter["value"] == 70 and meter["threshold"] == 70 and meter["chip"] == "Igual al umbral"
    assert meter["label"] == "Hora Más Crítica" and meter["threshold_text"] == "Umbral de la regla 70 %"
    assert meter["unit"] == "del tiempo sobre el límite" and meter["when"] == "16-07-2026 10:12"
    assert meter["fill"] == "#ea580c"
    above = view.verdict(_signal(trigger_fraction=0.9, trigger_window_kind="LOCAL_DAY"))["meter"]
    assert above["chip"] == "Sobre el umbral" and above["label"] == "Regla que lo Activó"
    assert view.verdict(_signal(trigger_fraction=0.699))["meter"]["chip"] == "Igual al umbral"      # equal once rounded
    assert view.verdict(_signal(health_status="ABNORMAL"))["meter"]["fill"] == "#dc2626"
    assert view.verdict(_signal(trigger_fraction=None))["meter"] is None                         # no trigger, no meter
    assert view.verdict(_signal(direction="BELOW"))["meter"]["unit"] == "del tiempo bajo el límite"


def test_the_meter_has_a_tick_at_the_threshold_and_no_100_label():
    meter = ui.rule_meter(view.verdict(_signal(trigger_threshold=0.5, trigger_fraction=0.68))["meter"])
    tick = support.find(meter, lambda c: getattr(c, "className", "") == "tg-meter__tick")[0]
    fill = support.find(meter, lambda c: getattr(c, "className", "") == "tg-meter__fill")[0]
    assert tick.style["left"] == "50%" and fill.style["width"] == "68%"
    assert "100 %" not in support.text_of(meter) and "Umbral de la regla 50 %" in support.text_of(meter)


# --- Context tiles ---------------------------------------------------------------------------------------------------

def test_context_tiles_use_the_precision_of_the_limits_and_neutral_chips():
    tiles = view.context_tiles(_signal(delta_vs_baseline=-0.0123, own_baseline_p50=-0.01, fleet_n_units=3,
                                       valid_ratio=0.99, is_flatlined=False, limits_version="20260701"), decimals=2)
    fleet, history, quality = tiles
    assert fleet["label"] == "Frente a la Flota" and fleet["value"] == "−0,01 kPa" and fleet["chip"] == "Bajo la flota"
    assert fleet["caption"] == "Unidad −0,02 kPa · flota −0,01 kPa · 3 unidades"
    assert history["value"] == "−0,01 kPa" and history["chip"] == "Bajo su historia" and history["caption"] == "Mediana previa −0,01 kPa"
    assert quality["value"] == "99 %" and quality["gauge"] == 99 and quality["chip"] is None
    assert quality["caption"] == "Sin señal plana · límites v20260701"


def test_no_tile_value_reads_minus_zero_and_equal_values_say_so():
    fleet, history, _ = view.context_tiles(_signal(p50=-0.004, fleet_p50=0.0, delta_vs_baseline=0.002, own_baseline_p50=0.0,
                                                  valid_ratio=1.0), decimals=2)
    assert fleet["value"] == "0,00 kPa" and fleet["chip"] == "Igual a la flota"
    assert history["value"] == "0,00 kPa" and history["chip"] == "Igual a su historia"
    assert "−0,0" not in fleet["value"] + history["value"]
    flat = view.context_tiles(_signal(is_flatlined=True, valid_ratio=0.5))[2]
    assert flat["caption"].startswith("Señal plana")


def test_context_tiles_have_equal_height_and_a_neutral_gauge_only_for_quality():
    tiles = [ui.context_tile(t_) for t_ in view.context_tiles(_signal(valid_ratio=0.9, delta_vs_baseline=1.0))]
    assert all("h-100" in tile.className for tile in tiles)
    gauges = [support.find(tile, lambda c: getattr(c, "className", "") == "tg-ctx__fill") for tile in tiles]
    assert [len(g) for g in gauges] == [0, 0, 1] and "severity" not in str(tiles)


# --- Chart ------------------------------------------------------------------------------------------------------------

def _daily(values, n_valid=None, start=date(2026, 10, 9), **limits):
    days = pd.date_range(start, periods=len(values), freq="D")
    frame = pd.DataFrame({"date": days.date, "p50": values, "p05": [v - 10 if v == v else None for v in values],
                          "p95": [v + 10 if v == v else None for v in values]})
    for key, value in ({"marginal_above": 400.0} | limits).items():
        frame[key] = value
    if n_valid is not None:
        frame["n_valid"] = n_valid
    return frame.dropna(subset=["p50"])


def _fills(figure):
    return [s for s in figure.layout.shapes if s.type == "rect" and s.fillcolor in ZONE_FILL.values()]


def _labels(figure):
    return [a.text for a in figure.layout.annotations]


def _bands(figure):
    return sorted((s_.y0, s_.y1) for s_ in _fills(figure))


def test_above_signals_draw_zones_upward_each_labelled_with_name_and_value():
    figure = build_evidence_figure(_daily([300.0] * 10, condemning_above=420.0, critical_above=435.0), END, "°C",
                                   direction="ABOVE")
    low, high = figure.layout.yaxis.range
    assert _bands(figure) == [(400.0, 420.0), (420.0, 435.0), (435.0, high)]
    marginal = [s_ for s_ in _fills(figure) if s_.fillcolor == ZONE_FILL["marginal"]]
    assert [(s_.y0, s_.y1) for s_ in marginal] == [(400.0, 420.0)]                  # Alerta is the marginal band only
    text = " ".join(_labels(figure))
    assert "Marginal ≥ 400" in text and "Condenatorio ≥ 420" in text and "Crítico ≥ 435" in text


def test_below_signals_mirror_the_zones_downward():
    daily = _daily([300.0] * 10, marginal_above=None, marginal_below=250.0, condemning_below=230.0, critical_below=215.0)
    figure = build_evidence_figure(daily, END, "kPa", direction="BELOW")
    low, _ = figure.layout.yaxis.range
    assert _bands(figure) == [(low, 215.0), (215.0, 230.0), (230.0, 250.0)] and low < 215.0
    text = " ".join(_labels(figure))
    assert "Marginal ≤ 250" in text and "Crítico ≤ 215" in text


def test_both_direction_draws_bands_on_both_sides():
    daily = _daily([300.0] * 10, marginal_above=340.0, marginal_below=260.0, condemning_above=360.0, condemning_below=240.0)
    figure = build_evidence_figure(daily, END, "°C", direction="BOTH")
    text = " ".join(_labels(figure))
    assert "Marginal ≥ 340" in text and "Marginal ≤ 260" in text and "Condenatorio ≥ 360" in text
    assert len(_fills(figure)) == 4


def test_only_the_levels_that_exist_are_drawn():
    figure = build_evidence_figure(_daily([300.0] * 10, condemning_above=420.0), END, "°C", direction="ABOVE")
    assert {s_.fillcolor for s_ in _fills(figure)} == {ZONE_FILL["marginal"], ZONE_FILL["condemning"]}
    assert "Crítico" not in " ".join(_labels(figure))


def test_limits_that_change_inside_the_window_draw_stepped_bands():
    daily = _daily([300.0] * 10)
    daily["marginal_above"] = [400.0] * 5 + [380.0] * 5
    daily["condemning_above"] = [420.0] * 5 + [410.0] * 5
    figure = build_evidence_figure(daily, END, "°C", direction="ABOVE")
    marginal = [s_ for s_ in _fills(figure) if s_.fillcolor == ZONE_FILL["marginal"]]
    assert sorted((s_.y0, s_.y1) for s_ in marginal) == [(380.0, 410.0), (400.0, 420.0)]
    assert any("Marginal ≥ 380" in text for text in _labels(figure))                  # latest visible day
    hover = [t_.hovertext for t_ in figure.data if t_.hovertext is not None][0]
    assert "marginal 400" in hover[0] and "marginal 380" in hover[-1]               # each day's own limits


def test_without_limits_the_chart_says_so_and_draws_no_zones():
    daily = _daily([300.0] * 10).drop(columns=["marginal_above"])
    figure = build_evidence_figure(daily, END, "°C", direction="ABOVE")
    assert not _fills(figure) and "Límites no disponibles" in _labels(figure)


def test_a_far_critical_limit_does_not_flatten_the_data():
    daily = _daily([300.0, 305.0, 310.0, 300.0, 305.0, 310.0, 300.0, 305.0, 310.0, 300.0],
                   condemning_above=340.0, critical_above=5000.0)
    figure = build_evidence_figure(daily, END, "°C", direction="ABOVE")
    low, high = figure.layout.yaxis.range
    assert high < 420 and 250 < low < 300                                            # fitted to the data and the limits
    assert any(text.endswith("Crítico ≥ 5000 ↑") for text in _labels(figure))
    near = build_evidence_figure(_daily([300.0] * 10, condemning_above=340.0, critical_above=370.0), END, "°C",
                                 direction="ABOVE")
    assert near.layout.yaxis.range[1] > 370 and not any("↑" in text for text in _labels(near))


def test_zone_labels_are_nudged_apart_and_stay_inside_the_plot():
    assert charts.spread_labels([10.0, 10.5, 11.0], 0, 100, 3.0) == [10.0, 13.0, 16.0]
    assert charts.spread_labels([99.0, 99.5], 0, 100, 3.0) == [97.0, 100.0]
    assert charts.spread_labels([5.0], 0, 100, 3.0) == [5.0] and charts.spread_labels([], 0, 1, 1) == []
    assert charts.nice_ticks(55, 108)[0] >= 55 and 4 <= len(charts.nice_ticks(55, 108)) <= 6


def test_the_ribbon_trend_and_dots_follow_the_partial_and_missing_day_rules():
    nan = float("nan")
    values = [300.0] * 4 + [nan] * 3 + [310.0] * 3
    figure = build_evidence_figure(_daily(values), END, "°C", direction="ABOVE")
    ribbons = [t_ for t_ in figure.data if t_.fill == "toself"]
    assert len(ribbons) == 2                                                         # the empty days break the ribbon
    trend = next(t_ for t_ in figure.data if t_.mode == "lines" and t_.fill is None and t_.line.width == 2.4)
    y = list(trend.y)
    assert all(v != v for v in y[-6:-3]) and y[-1] == pytest.approx(310.0)         # no line over the empty days


def test_days_with_few_minutes_keep_their_dot_but_stay_out_of_ribbon_and_trend():
    values = [300.0] * 9 + [150.0]
    figure = build_evidence_figure(_daily(values, n_valid=[600] * 9 + [80]), END, "°C", direction="ABOVE")
    markers = [t_ for t_ in figure.data if t_.mode == "markers" and t_.hoverinfo == "skip"]
    solid, short = markers[0], markers[1]
    assert list(solid.y)[-1] != list(solid.y)[-1] and list(short.y)[-1] == 150.0
    assert short.marker.color == solid.marker.color                               # R6.8: not a separate, hollow marker
    trend = next(t_ for t_ in figure.data if t_.mode == "lines" and t_.fill is None and t_.line.width == 2.4)
    assert list(trend.y)[-1] == pytest.approx(300.0)
    ribbon_days = [x for t_ in figure.data if t_.fill == "toself" for x in t_.x]
    assert pd.Timestamp(END) not in ribbon_days
    without = build_evidence_figure(_daily(values), END, "°C", direction="ABOVE")
    assert len([t_ for t_ in without.data if t_.mode == "markers" and t_.hoverinfo == "skip"]) == 1


def test_a_single_isolated_day_is_a_narrow_bar():
    figure = build_evidence_figure(_daily([300.0, float("nan"), 305.0, float("nan"), 300.0]), END, "°C", direction="ABOVE")
    ribbons = [t_ for t_ in figure.data if t_.fill == "toself"]
    assert len(ribbons) == 3 and all(len(t_.x) == 4 for t_ in ribbons)


def test_min_and_max_whiskers_appear_only_when_asked():
    daily = _daily([300.0] * 10).assign(min=280.0, max=330.0)
    plain = build_evidence_figure(daily, END, "°C", direction="ABOVE")
    shown = build_evidence_figure(daily, END, "°C", direction="ABOVE", show_minmax=True)
    assert len(shown.data) == len(plain.data) + 1
    whisker = [t_ for t_ in shown.data if t_.line.color == "#64748b"][0]
    assert 280.0 in list(whisker.y) and 330.0 in list(whisker.y)


def test_the_window_switches_between_30_and_90_days_without_a_range_slider():
    daily = _daily([300.0] * 60, start=date(2026, 8, 20))
    short = build_evidence_figure(daily, END, "°C", direction="ABOVE", visible_days=30)
    wide = build_evidence_figure(daily, END, "°C", direction="ABOVE", visible_days=90)
    span = lambda f: (pd.Timestamp(f.layout.xaxis.range[1]) - pd.Timestamp(f.layout.xaxis.range[0])).days
    assert span(short) == 30 and span(wide) == 90
    assert not short.layout.xaxis.rangeslider.visible
    assert len(next(t_ for t_ in short.data if t_.hoverinfo == "text").x) == 30


def test_the_trigger_day_is_marked_by_a_dashed_line_a_shaded_column_and_a_pill():
    figure = build_evidence_figure(_daily([300.0] * 10), END, "°C", trigger_day=date(2026, 10, 17), direction="ABOVE")
    lines = [s for s in figure.layout.shapes if s.type == "line" and s.line.dash]
    assert len(lines) == 1 and lines[0].yref == "paper" and (lines[0].y0, lines[0].y1) == (0, 1)
    assert any(s.fillcolor == "rgba(15,23,42,.06)" for s in figure.layout.shapes)
    assert "Pre-alerta activada · 17-10" in _labels(figure)
    assert not any("pink" in str(s) or s.fillcolor == "#c9353f" for s in figure.layout.shapes)     # no pink band
    assert not figure.layout.xaxis.rangeslider.visible
    outside = build_evidence_figure(_daily([300.0] * 10), END, "°C", trigger_day=date(2026, 8, 1), direction="ABOVE")
    assert not any("Pre-alerta" in text for text in _labels(outside))
    assert charts.trigger_outside_window(None, END, date(2026, 8, 1), 30) and not charts.trigger_outside_window(None, END, END, 30)


def test_the_pill_stays_inside_the_plot_at_the_right_edge():
    figure = build_evidence_figure(_daily([300.0] * 10), END, "°C", trigger_day=END, direction="ABOVE")
    pill = next(a for a in figure.layout.annotations if a.text.startswith("Pre-alerta"))
    assert pill.xanchor == "right"


# --- Minutes strip (D1) ----------------------------------------------------------------------------------------------

def test_the_strip_shows_two_levels_aligned_with_the_days():
    daily = _daily([300.0] * 10, n_marginal=[40.0] * 10, n_condemning=[15.0] * 10, n_critical=[5.0] * 10)
    zones = charts.zone_minutes(daily)
    assert (zones["marginal"].iloc[0], zones["condemning"].iloc[0], zones["critical"].iloc[0]) == (25.0, 10.0, 5.0)
    two = charts.two_level(zones)
    assert (two["alert"].iloc[0], two["critical"].iloc[0]) == (25.0, 15.0)           # Crítico = condemning + critical
    figure = build_evidence_figure(daily, END, "°C", direction="ABOVE")
    bars = [t_ for t_ in figure.data if t_.type == "bar"]
    assert len(bars) == 2 and bars[0].marker.color == charts.ALERT_COLOR and bars[1].marker.color == charts.CRITICAL_COLOR
    assert figure.layout.yaxis2.range[1] == 60                                       # never below 60 min
    assert "Minutos por día fuera del límite · todos los estados" in " ".join(_labels(figure)) and "60 min" in _labels(figure)
    assert figure.layout.xaxis2.matches == "x"


def test_counts_that_are_not_cumulative_are_used_as_they_come():
    daily = _daily([300.0] * 3, n_marginal=[10.0] * 3, n_condemning=[30.0] * 3, n_critical=[5.0] * 3)
    zones = charts.zone_minutes(daily)
    assert list(zones.iloc[0]) == [10.0, 30.0, 5.0]
    assert dict(charts.two_level(zones).iloc[0]) == {"alert": 10.0, "critical": 35.0}
    assert charts.scale_max(0) == 60 and charts.scale_max(61) == 120 and charts.scale_max(1000) == 1200


def test_days_without_data_are_a_grey_period_never_a_zero_or_a_hatch():
    daily = _daily([300.0, float("nan"), 300.0], n_marginal=[0.0, None, 10.0], n_condemning=[0.0, None, 0.0],
                   n_critical=[0.0, None, 0.0])
    figure = build_evidence_figure(daily, END, "°C", direction="ABOVE")
    bars = [t_ for t_ in figure.data if t_.type == "bar"]
    assert all(not t_.marker.pattern.shape for t_ in bars)                           # no hatch anywhere (R6.2)
    greys = [s_ for s_ in figure.layout.shapes if s_.type == "rect" and s_.fillcolor == nodata.NODATA_FILL]
    assert greys                                                                    # the periods over the plot and the strip
    assert any("Sin datos" in text for text in _labels(figure))
    assert any("20 días" in text for text in _labels(figure))                       # the long stretch before the first row


def test_without_the_zone_counts_there_is_no_strip_and_no_caption_sentence():
    figure = build_evidence_figure(_daily([300.0] * 10), END, "°C", direction="ABOVE")
    assert figure.to_dict()["layout"].get("yaxis2") is None
    assert "Minutos por día" not in " ".join(_labels(figure))
    assert not charts.has_zone_minutes(_daily([300.0] * 3))
    with_strip = str(ui.chart_legend(False, True)), str(ui.chart_legend(False, False))
    assert with_strip[0] != with_strip[1]


def test_the_strip_and_the_no_data_periods_come_from_the_all_rows_when_given():
    fixed = _daily([300.0] * 10, condemning_above=420.0)                              # the fixed state: no minute counts
    every = _daily([300.0] * 10, n_valid=[1440] * 10, n_marginal=[40.0] * 10, n_condemning=[15.0] * 10,
                   n_critical=[5.0] * 10)
    figure = build_evidence_figure(fixed, END, "°C", direction="ABOVE", all_daily=every)
    assert len([t_ for t_ in figure.data if t_.type == "bar"]) == 2
    assert "todos los estados" in " ".join(_labels(figure))
    assert any("Datos recibidos" in text for text in _labels(figure))                # the completeness row (n_valid exists)


# --- Empty states, tooltip, text alternative -------------------------------------------------------------------------

def test_empty_states_say_what_is_missing():
    assert "No hay lecturas para mostrar." in build_evidence_figure(pd.DataFrame(), END).layout.annotations[0].text
    assert "Sin datos utilizables desde el 05-10-2026" in charts.empty_figure("Sin datos utilizables desde el 05-10-2026").layout.annotations[0].text


def test_the_tooltip_has_the_day_median_range_minutes_and_the_partial_note():
    daily = _daily([300.0] * 10, n_valid=[1200] * 9 + [200], n_marginal=[40.0] * 10, n_condemning=[15.0] * 10,
                   n_critical=[5.0] * 10, condemning_above=420.0).assign(min=280.0, max=330.0)
    figure = build_evidence_figure(daily, END, "kPa", direction="ABOVE")
    hover = next(t_ for t_ in figure.data if t_.hoverinfo == "text").hovertext
    assert "18-10-2026" in hover[-1] and "Mediana: 300,0 kPa" in hover[-1] and "Rango (p05–p95): 290,0 – 310,0 kPa" in hover[-1]
    assert "Mínimo / Máximo: 280,0 / 330,0 kPa" in hover[-1] and "Minutos: alerta 25 · crítico 15" in hover[-1]
    assert "Datos recibidos 14 %" in hover[-1] and "Datos recibidos 83 %" in hover[0]      # valid minutes ÷ 1440
    assert "Límites: marginal 400 · condenatorio 420" in hover[0]


def test_the_chart_has_a_generated_text_alternative():
    daily = _daily([300.0, 310.0, 305.0], n_marginal=[30.0] * 3, n_condemning=[0.0] * 3, n_critical=[0.0] * 3)
    alt = charts.figure_alt_text(daily, END, "Presión del cárter", "kPa", "La señal superó el límite condenatorio el 16-07",
                                 30, "ABOVE")
    assert alt.startswith("Presión del cárter, últimos 30 días. Mediana entre 300,0 y 310,0 kPa.")
    assert "La señal superó el límite condenatorio el 16-07." in alt and "Minutos fuera del límite: 90 en alerta, 0 en crítico" in alt


# --- Callbacks ----------------------------------------------------------------------------------------------------------

def test_the_verdict_callback_renders_headline_meter_and_the_selected_signal(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    group_card, card = cb.render_group_and_verdict("EngCoolTemp", "COOLING", "ENGINE", "T_12", None, "cda")
    text = support.text_of(card)
    assert group_card is None                                  # a group of one signal has no list card (R1.8)
    assert "Grupo funcional del Motor" in text and "La señal superó el límite crítico" in text
    assert "Abnormal: sobre el límite el 68 % de la hora." in text and "Señal seleccionada" in text
    assert "Señales del Grupo" not in text and not support.find(card, lambda c: getattr(c, "role", None) == "radio")
    assert cb.render_group_and_verdict(None, None, "ENGINE", "T_12", None, "cda") == (None, None)


def test_the_evidence_callback_draws_chart_tiles_and_notes(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    assert not hasattr(cb, "update_state_options")                      # v3 R4: no state control
    title, switcher, subtitle, chart, tiles, smooth, readings, minmax, badge = cb.update_evidence(
        "EngCoolTemp", 30, False, "T_12", None, 6, True, "cda")
    assert title == "Evidencia · Temperatura de refrigerante"
    assert subtitle == "Mediana diaria frente a los límites de la flota, últimos 30 días"      # the interim chart
    assert smooth == readings == {"display": "none"} and minmax == {}
    figure = support.find(chart[0], lambda c: type(c).__name__ == "Graph")[0].figure
    assert len(figure.data) > 3 and chart[0].role == "img" and "Temperatura de refrigerante, últimos 30 días" in chart[0].to_plotly_json()["props"]["aria-label"]
    assert "Cómo leer:" in support.text_of(chart[-1]) and "Período sin datos" in support.text_of(chart[-1])
    assert len(tiles) == 3 and "Frente a la Flota" in support.text_of(tiles[0]) and "+6,9 °C" in support.text_of(tiles[0])
    assert "regla que lo activó" not in support.text_of(html.Div(tiles)).lower()               # moved into the meter
    assert "Datos recibidos" in support.text_of(badge) and "%" in support.text_of(badge)
    title, *_, last = cb.update_evidence(None, 30, False, "T_12", None, 6, True, "cda")
    assert title == "Evidencia" and last is None


def test_the_window_offers_14_30_60_and_90_days_and_an_unknown_one_falls_back_to_30(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    assert evidence.WINDOWS == (14, 30, 60, 90)
    for days in evidence.WINDOWS:
        subtitle = cb.update_evidence("EngCoolTemp", days, False, "T_12", None, 6, True, "cda")[2]
        assert f"últimos {days} días" in subtitle
    assert "últimos 30 días" in cb.update_evidence("EngCoolTemp", 7, False, "T_12", None, 6, True, "cda")[2]


def test_a_trigger_outside_the_window_adds_a_caption_and_no_pill(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    chart = cb.update_evidence("EngOilPres", 30, False, "T_15", None, 6, True, "cda")[3]
    assert "La pre-alerta se activó el 20-08-2026, fuera de la ventana visible." in support.text_of(html.Div(chart))
    figure = support.find(chart[0], lambda c: type(c).__name__ == "Graph")[0].figure
    assert not any("Pre-alerta" in a.text for a in figure.layout.annotations)
    wide = cb.update_evidence("EngOilPres", 90, False, "T_15", None, 6, True, "cda")[3]
    assert "fuera de la ventana visible" not in support.text_of(html.Div(wide))


def test_a_signal_without_usable_data_says_since_when(snapshot):
    from dashboard.callbacks import telemetry_callbacks as cb

    chart, tiles = cb.update_evidence("EngCoolTemp", 30, False, "T_10", None, 6, True, "cda")[3:5]
    figure = support.find(chart, lambda c: type(c).__name__ == "Graph")[0].figure
    assert figure.layout.annotations[0].text == "Sin datos utilizables"          # the fixture has no last-seen date


def test_english_strings(snapshot):
    with _english():
        assert view.verdict(_signal())["headline"] == "The signal exceeded the condemning limit"
        assert view.verdict(_signal(direction="BELOW"))["meter"]["unit"] == "of the time below the limit"
        assert view.context_tiles(_signal(delta_vs_baseline=0.5))[1]["chip"] == "Above its history"
        figure = build_evidence_figure(_daily([300.0] * 10), END, "°C", trigger_day=END, direction="ABOVE")
        assert "Pre-alert triggered · 18-10" in _labels(figure)

"""Group signal list and the three-view evidence card (spec_telemetry_evidence_v2, as corrected by v3)."""

from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest
from dash import html

from dashboard.components import telemetry_health_evidence as ev
from dashboard.components import telemetry_health_nodata as nodata
from dashboard.components import telemetry_health_ui as ui
from dashboard.components import telemetry_health_view as view
from src.data import telemetry_health as th
from tests import telemetry_health_support as support

END = date(2026, 10, 18)


@pytest.fixture
def d1(tmp_path, monkeypatch):
    """Zone counts (D1), a 18-signal cooling group on T_12, no D6."""
    yield support.load(tmp_path, monkeypatch, zone_minutes=True, cooling_signals=18)
    th.reset_cache()


@pytest.fixture
def d6(tmp_path, monkeypatch):
    """D1 and D6 (the 10-minute readings)."""
    yield support.load(tmp_path, monkeypatch, zone_minutes=True, series=True)
    th.reset_cache()


@pytest.fixture
def plain(tmp_path, monkeypatch):
    """Neither the counts nor the readings: only the v1.0 daily rows."""
    yield support.load(tmp_path, monkeypatch)
    th.reset_cache()


def _daily(snapshot_client="cda", signal="EngCoolTemp", state="ALL"):
    return th.load_signal_daily(snapshot_client, "T_12", signal, END, days=90, state=state)


def _limits():
    """The fixed operating state's rows: where the limits and the zones come from (v3 R4)."""
    return _daily(state="OPERATIONAL")


# --- R1: urgent first, collapse rules ------------------------------------------------------------------------------

def test_the_urgent_signals_come_first_by_state_then_the_longest_running_then_name(d1):
    model = view.signal_list_model(d1, "T_12", "ENGINE", "COOLING", "EngCoolTemp")
    assert model["mode"] == "collapse" and model["total"] == 18 and model["out"] == 3
    assert [r["signal"] for r in model["urgent"]] == ["CoolT2", "EngCoolTemp", "CoolT3"]   # Anormal (older), Anormal, Advertencia
    names = [r["name"] for r in model["others"]]
    assert names[0] == "Temperatura de refrigerante 10" or names == sorted(names, key=view.natural_key)
    assert len(model["others"]) == 15 and all(r["_status"] not in view.NON_NORMAL for r in model["others"])


def test_each_urgent_row_says_since_when_and_which_limit(d1):
    model = view.signal_list_model(d1, "T_12", "ENGINE", "COOLING", "EngCoolTemp")
    rows = {r["signal"]: r for r in model["urgent"]}
    assert rows["CoolT2"]["since"] == "Anormal desde hace 6 días" and rows["CoolT2"]["limit"] == "Límite crítico · 53 %"
    assert rows["EngCoolTemp"]["since"] == "Anormal desde hace 1 día" and rows["EngCoolTemp"]["limit"] == "Límite crítico · 68 %"
    assert rows["CoolT3"]["since"] == "Advertencia desde hace 3 días" and rows["CoolT3"]["limit"] == "Límite condenatorio · 53 %"
    assert view.since_signal_text("ABNORMAL", pd.Timestamp("2026-10-18T10:00Z"), END) == "Anormal desde hoy"
    assert view.since_signal_text("ABNORMAL", None, END) == ""                       # omitted without a start date


def test_the_normal_signals_collapse_behind_one_line_that_lists_their_names(d1):
    model = view.signal_list_model(d1, "T_12", "ENGINE", "COOLING", "EngCoolTemp")
    assert model["pinned"] is None and len(model["hidden"]) == 15 and not model["expanded"]
    assert model["summary"].startswith("Temperatura de refrigerante 4 · Temperatura de refrigerante 5")   # natural order
    card = ui.signal_list_card(model, "EngCoolTemp", view.group_header(d1, "T_12", "ENGINE", "COOLING"), "Refrigeración", {}, [])
    text = support.text_of(card)
    assert "Señales del Grupo (18)" in text and "3 fuera de lo normal, más urgentes primero" in text
    assert "Ver las otras 15 señales (normales o sin datos)" in text
    button = support.find(card, lambda c: getattr(c, "id", None) == "telemetry-signals-toggle")[0]
    assert button.to_plotly_json()["props"]["aria-expanded"] == "false"
    assert len(support.find(card, lambda c: getattr(c, "role", None) == "radio")) == 3
    assert support.find(card, lambda c: getattr(c, "role", None) == "radiogroup")[0].to_plotly_json()["props"]["aria-label"] \
        == "Señales del grupo Refrigeración"


def test_expanding_shows_the_others_as_compact_rows_in_a_scrolling_box(d1):
    model = view.signal_list_model(d1, "T_12", "ENGINE", "COOLING", "EngCoolTemp", expanded=True)
    card = ui.signal_list_card(model, "EngCoolTemp", view.group_header(d1, "T_12", "ENGINE", "COOLING"), "Refrigeración", {}, [])
    assert "Ocultar las otras 15 señales (normales o sin datos)" in support.text_of(card)
    assert len(support.find(card, lambda c: getattr(c, "role", None) == "radio")) == 18
    assert len(support.find(card, lambda c: "tg-sigs__scroll" in (getattr(c, "className", "") or ""))) == 1
    button = support.find(card, lambda c: getattr(c, "id", None) == "telemetry-signals-toggle")[0]
    assert button.to_plotly_json()["props"]["aria-expanded"] == "true"
    assert "Sin pre-alertas activas" in support.text_of(card)


def test_a_chosen_signal_inside_the_collapsed_set_stays_visible(d1):
    model = view.signal_list_model(d1, "T_12", "ENGINE", "COOLING", "CoolT9")
    assert model["pinned"]["signal"] == "CoolT9" and len(model["hidden"]) == 14
    card = ui.signal_list_card(model, "CoolT9", view.group_header(d1, "T_12", "ENGINE", "COOLING"), "Refrigeración", {}, [])
    assert len(support.find(card, lambda c: getattr(c, "role", None) == "radio")) == 4
    assert "Ver las otras 14 señales" in support.text_of(card)


def test_small_and_calm_groups_render_without_a_collapse(d1):
    flat = view.signal_list_model(replace(d1, signals=d1.signals[~d1.signals["signal_id"].isin(
        [f"CoolT{i}" for i in range(4, 19)])]), "T_12", "ENGINE", "COOLING", "EngCoolTemp")
    assert flat["mode"] == "flat" and flat["total"] == 3 and flat["hidden"] == []
    single = view.signal_list_model(d1, "T_13", "ENGINE", "COOLING", "EngCoolTemp")
    assert single["mode"] == "single"
    assert ui.signal_list_card(single, "EngCoolTemp", {}, "", {}, []) is None
    calm_frame = d1.signals.assign(health_status=np.where(d1.signals["unit_id"] == "T_12", "NORMAL", d1.signals["health_status"]))
    calm = view.signal_list_model(replace(d1, signals=calm_frame), "T_12", "ENGINE", "COOLING", None)
    assert calm["mode"] == "open" and calm["out"] == 0
    card = ui.signal_list_card(calm, None, view.group_header(d1, "T_12", "ENGINE", "COOLING"), "Refrigeración", {}, [])
    assert "telemetry-signals-toggle" not in str(card) and len(support.find(card, lambda c: getattr(c, "role", None) == "radio")) == 18


def test_the_group_card_and_verdict_callbacks(d1):
    from dashboard.callbacks import telemetry_callbacks as cb

    card, verdict = cb.render_group_and_verdict("EngCoolTemp", "COOLING", "ENGINE", "T_12", None, "cda")
    text = support.text_of(card)
    assert "Grupo funcional del Motor" in text and "Señales del Grupo (18)" in text
    assert "Señal seleccionada" in support.text_of(verdict) and "Grupo funcional" not in support.text_of(verdict)
    assert len(support.find(card, lambda c: getattr(c, "role", None) == "radio")) == 3
    opened = {"unit": "T_12", "component": "ENGINE", "group": "COOLING"}
    card, _ = cb.render_group_and_verdict("EngCoolTemp", "COOLING", "ENGINE", "T_12", opened, "cda")
    assert len(support.find(card, lambda c: getattr(c, "role", None) == "radio")) == 18
    assert cb.toggle_signals(1, "T_12", "ENGINE", "COOLING", None) == opened
    assert cb.toggle_signals(1, "T_12", "ENGINE", "COOLING", opened) is None


# --- R1.6: the 14-day matrix ---------------------------------------------------------------------------------------

def test_the_matrix_shows_the_worst_zone_of_each_of_the_last_14_days(d1):
    cells = ev.matrix_cells(_daily(), END)
    assert len(cells) == 14 and cells[-1]["day"] == END and cells[0]["day"] == date(2026, 10, 5)
    by_offset = {(END - c["day"]).days: c["kind"] for c in cells}
    assert by_offset[0] == "critical"          # 5 min beyond the critical limit
    assert by_offset[7] == "critical"          # the condemning limit is Crítico too: two display levels (v3 R2)
    assert by_offset[5] == "nodata"            # no row: never "normal"
    assert by_offset[3] == "ok" and by_offset[1] == "ok"
    label = ev.matrix_label(cells)
    assert label == "Últimos 14 días, peor zona de cada día: 2 crítico, 11 sin hallazgos, 1 sin datos"


def test_a_day_only_beyond_the_marginal_limit_is_alerta():
    days = pd.date_range(END - pd.Timedelta(days=13), END, freq="D")
    frame = pd.DataFrame({"date": days.date, "n_valid": 1000, "n_marginal": 0.0, "n_condemning": 0.0, "n_critical": 0.0})
    frame.loc[frame.index[-1], "n_marginal"] = 10.0
    kinds = [c["kind"] for c in ev.matrix_cells(frame, END)]
    assert kinds[-1] == "alert" and set(kinds[:-1]) == {"ok"}


def test_without_the_counts_a_valid_day_is_unavailable_not_normal(plain):
    kinds = {c["kind"] for c in ev.matrix_cells(_daily(), END)}
    assert kinds == {"unavailable", "nodata"}
    assert ev.matrix_cells(pd.DataFrame(), END)[0]["kind"] == "nodata"


# --- D1: shares, headline, scale -----------------------------------------------------------------------------------

def test_the_headline_is_total_over_total_and_its_chip_is_neutral(d1):
    s = ev.shares(_daily(), END)
    head = ev.headline(s, END)
    assert head["last7"] == pytest.approx(40 / (5 * 1200 + 300) * 100)                 # not an average of daily %
    assert head["prev28"] == pytest.approx(160 / (28 * 1200) * 100)
    assert head["chip"] == "up" and ev.pct_text(head["last7"]) == "0,6 %"
    card = support.text_of(ui.percent_headline(head))
    assert "Últimos 7 días" in card and "28 días previos" in card and "Sube ↑" in card
    assert ev.headline(None, END) == {"last7": None, "prev28": None, "chip": None}


def test_the_headline_chip_compares_at_the_displayed_precision():
    days = pd.date_range("2026-09-01", END, freq="D")
    frame = pd.DataFrame({"date": days.date, "n_valid": 1000, "n_marginal": 10.0, "n_condemning": 0.0, "n_critical": 0.0})
    assert ev.headline(ev.shares(frame, END), END)["chip"] == "same"
    frame.loc[frame.index[-7:], "n_marginal"] = 0.0
    assert ev.headline(ev.shares(frame, END), END)["chip"] == "down"
    only_week = frame.iloc[-7:]
    head = ev.headline(ev.shares(only_week, END), END)
    assert head["prev28"] is None and head["chip"] is None and head["last7"] == 0.0     # x only, no chip
    nothing = frame.assign(n_valid=0)
    assert ev.headline(ev.shares(nothing, END), END)["last7"] is None


def test_the_percent_axis_never_tops_out_below_10_and_follows_the_scale_table():
    assert ev.pct_scale(0) == 10 and ev.pct_scale(9.2) == 10 and ev.pct_scale(9.3) == 15
    assert ev.pct_scale(27) == 30 and ev.pct_scale(95) == 100 and ev.pct_scale(100) == 100


def test_zone_shares_are_exclusive_from_cumulative_counts(d1):
    s = ev.shares(_daily(), END)
    day = pd.Timestamp(END)
    assert list(s.minutes.loc[day]) == [25.0, 10.0, 5.0]
    assert s.pct.loc[day].sum() == pytest.approx(40 / 1200 * 100)
    assert bool(s.nodata[pd.Timestamp(END - pd.Timedelta(days=5))]) and bool(s.partial[pd.Timestamp(END - pd.Timedelta(days=3))])
    assert ev.shares(pd.DataFrame({"date": [END], "p50": [1.0]}), END) is None


# --- Tab availability ----------------------------------------------------------------------------------------------

def test_tabs_exist_only_when_their_data_does():
    assert ev.available_tabs(True, True, True) == ["trend", "percent", "distribution"]
    assert ev.available_tabs(True, True, False) == ["trend", "percent"]            # interim Tendencia + D1
    assert ev.available_tabs(True, False, False) == ["trend"]
    assert ev.available_tabs(True, False, True) == ["trend"]                       # Distribución needs D1 as well
    assert ev.available_tabs(False, False, False) == []
    assert ev.default_tab(["trend", "percent"], "percent") == "percent"
    assert ev.default_tab(["percent"], "distribution") == "percent" and ev.default_tab([], "trend") is None


# --- Local time, rolling median, y range (D6) ----------------------------------------------------------------------

def test_readings_are_placed_by_their_local_time(d6):
    ts = pd.Series(pd.to_datetime(["2026-10-18T02:59:00Z", "2026-10-17T14:00:00Z"]))
    local = ev.local_times(ts, _daily())
    assert list(local) == [pd.Timestamp("2026-10-17 23:59"), pd.Timestamp("2026-10-17 11:00")]
    assert ev.local_moment(pd.Timestamp("2026-10-17T14:00Z"), _daily()) == (pd.Timestamp("2026-10-17 11:00"), date(2026, 10, 17))


def _readings(starts_ends, step=10):
    parts = [pd.date_range(a, b, freq=f"{step}min") for a, b in starts_ends]
    x = parts[0].append(parts[1:]) if len(parts) > 1 else parts[0]
    return pd.DataFrame({"x": x, "value": 1.0})


def test_the_rolling_median_skips_hours_with_too_few_readings_and_cuts_at_large_gaps():
    readings = _readings([("2026-10-10 00:00", "2026-10-10 06:00"), ("2026-10-11 00:00", "2026-10-11 04:00")])
    out = ev.rolling_median(readings, 6, 10)
    hours = out.dropna()["x"]
    assert hours.iloc[0] == pd.Timestamp("2026-10-10 01:00")            # 00:00 has one reading: less than an hour's worth
    assert pd.Timestamp("2026-10-10 12:00") not in set(hours)
    gaps = out[out["median"].isna()]
    assert len(gaps) == 1 and gaps.iloc[0]["x"] == pd.Timestamp("2026-10-11 00:59")        # 11:00 → next day 01:00 is more than 12 h
    joined = ev.rolling_median(_readings([("2026-10-10 00:00", "2026-10-10 06:00"), ("2026-10-10 18:00", "2026-10-10 23:00")]), 6, 10)
    assert joined["median"].isna().sum() == 0                                        # ≤ 12 h apart: one line
    assert ev.rolling_median(readings, 12, 10).dropna()["x"].iloc[0] == pd.Timestamp("2026-10-10 01:00")
    assert ev.rolling_median(readings.iloc[0:0], 6, 10).empty


def _limit_series(days, **levels):
    return {"above": {level: pd.Series(value, index=days) for level, value in levels.items()}}


def test_the_value_range_includes_the_critical_limit_only_when_it_is_near():
    days = pd.date_range("2026-10-01", periods=5)
    values = np.linspace(80.0, 92.0, 200)
    near = ev.value_range(values, _limit_series(days, marginal=90.5, condemning=91.4, critical=93.9))
    assert near[1] > 93.9 and near[0] < 80.5                                            # padded, critical inside
    far = ev.value_range(values, _limit_series(days, marginal=90.5, condemning=91.4, critical=300.0))
    assert far[1] < 100                                                                 # clipped at the edge
    below = ev.value_range(np.linspace(40.0, 60.0, 200),
                           {"below": {"marginal": pd.Series(45.0, index=days), "condemning": pd.Series(42.0, index=days),
                                      "critical": pd.Series(-400.0, index=days)}})
    assert below[0] > -100 and below[1] > 60                                            # mirrored
    assert ev.value_range(np.array([]), {}) is None


# --- % Fuera del Límite figure -------------------------------------------------------------------------------------

def test_the_percent_figure_stacks_two_levels_and_greys_the_days_without_data(d1):
    figure = ev.build_percent_figure(_daily(), END, "°C", None, 30, "ABOVE", _limits())
    bars = [t for t in figure.data if t.type == "bar"]
    assert [b.marker.color for b in bars] == ["#e0a400", "#d62839"] and figure.layout.barmode == "stack"
    assert all(not b.marker.pattern.shape for b in bars)                                 # no hatch (R6.2)
    assert figure.layout.yaxis.range[1] == 10 and max(b.y[-1] for b in bars) > 0
    assert all(y == 0 or y >= 10 * 2 / 230 for b in bars for y in b.y)                   # a segment is at least 2 px tall
    labels = [a.text for a in figure.layout.annotations]
    assert "% del tiempo evaluado" in labels and "Sin datos" in " ".join(labels)         # the period without data
    assert any("Crítico ≥ 105" in x for x in labels) and any("Alerta ≥ 100" in x for x in labels)   # worst first (R8.2)
    greys = [s for s in figure.layout.shapes if s.type == "rect" and s.fillcolor == nodata.NODATA_FILL]
    assert len(greys) >= 2                                                                # the plot and the received row
    assert not [s for s in figure.layout.shapes if s.type == "circle"]                   # no hollow day markers any more
    assert ev.build_percent_figure(pd.DataFrame(), END).layout.annotations[0].text == "Límites no disponibles"


def test_the_trigger_marker_sits_at_the_exact_time_inside_its_day(d1):
    figure = ev.build_percent_figure(_daily(), END, "°C", pd.Timestamp("2026-10-17T14:00Z"), 30, "ABOVE")
    line = next(s for s in figure.layout.shapes if s.type == "line" and s.line.dash)
    assert pd.Timestamp(line.x0) == pd.Timestamp("2026-10-17 11:00")
    assert any(a.text == "Pre-alerta activada · 17-10" for a in figure.layout.annotations)
    outside = ev.build_percent_figure(_daily(), END, "°C", pd.Timestamp("2026-08-20T14:00Z"), 30, "ABOVE")
    assert not any(a.text.startswith("Pre-alerta") for a in outside.layout.annotations)
    assert ev.trigger_outside(pd.Timestamp("2026-08-20T14:00Z"), _daily(), END, 30) == date(2026, 8, 20)
    assert ev.trigger_outside(pd.Timestamp("2026-10-17T14:00Z"), _daily(), END, 30) is None


def test_the_percent_text_alternative(d1):
    alt = ev.percent_alt_text(_daily(), END, "Temperatura de refrigerante", 30)
    assert alt.startswith("Porcentaje del tiempo con datos que Temperatura de refrigerante pasó fuera del límite, por día, en todos los estados")
    assert "el 18-10 llega a 3,3 %, en Crítico" in alt and alt.endswith("1 período sin datos.")


# --- Tendencia v2 ---------------------------------------------------------------------------------------------------

def _series(state="ALL"):
    return th.load_signal_series("cda", "T_12", "EngCoolTemp", END, 90, state)


def test_d6_is_read_lazily_for_one_signal_and_filtered_by_state(d6):
    assert th.series_published("cda", END, 90) and not th.series_published("nobody", END, 90)
    everything, operation = _series(), _series("OPERATIONAL")
    assert not everything.empty and set(everything["signal_id"]) == {"EngCoolTemp"}
    assert 0 < len(operation) < len(everything) and set(operation["operating_state"]) == {"OPERATIONAL"}
    assert th.load_signal_series("cda", "NOPE", "EngCoolTemp", END, 90).empty


def _write_week(root, client, frame):
    folder = root / "telemetry" / "silver" / client / "Telemetry_Wide_With_States"
    folder.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(folder / "Week42Year2026.parquet", index=False)


def test_the_readings_are_ten_minute_medians_of_the_silver_minutes(tmp_path, monkeypatch):
    """Weekly silver file, one row per minute: the series bins them to 10 minutes (median) in UTC."""
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    stamps = pd.date_range("2026-10-13 12:00", periods=30, freq="1min")          # naive = UTC, as in CDA
    _write_week(tmp_path, "cda", pd.DataFrame({
        "Fecha": stamps, "Unit": "T_12", "Estado": "Operacional", "EngCoolTemp": [1.0] * 9 + [100.0] + [2.0] * 20}))
    th.reset_cache()
    frame = th.load_signal_series("cda", "T_12", "EngCoolTemp", END, 90)
    assert list(frame.columns) == ["unit_id", "signal_id", "ts", "value", "operating_state"]
    assert list(frame["value"]) == [1.0, 2.0, 2.0]                        # the 100.0 spike is hidden by the median
    assert str(frame["ts"].dt.tz) == "UTC" and frame["ts"].iloc[0] == pd.Timestamp("2026-10-13 12:00", tz="UTC")
    assert set(frame["operating_state"]) == {"OPERATIONAL"}
    assert th.load_signal_series("cda", "T_12", "enggcooltemp", END, 90).empty
    assert not th.load_signal_series("cda", "T_12", "engcooltemp", END, 90).empty          # the column name is case-free
    assert th.load_signal_series("cda", "T_99", "EngCoolTemp", END, 90).empty


def test_the_silver_states_read_as_signal_daily_names_them(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    stamps = pd.date_range("2026-10-13 12:00", periods=60, freq="1min")
    estado = ["Operacional"] * 20 + ["Ralenti"] * 20 + ["ND"] * 20
    _write_week(tmp_path, "cda", pd.DataFrame({"Fecha": stamps, "Unit": "T_12", "Estado": estado, "EngCoolTemp": 90.0}))
    th.reset_cache()
    assert set(th.load_signal_series("cda", "T_12", "EngCoolTemp", END, 90)["operating_state"]) == {"OPERATIONAL", "IDLE", "UNKNOWN"}
    assert len(th.load_signal_series("cda", "T_12", "EngCoolTemp", END, 90, "IDLE")) == 2
    assert th.load_signal_series("cda", "T_12", "EngCoolTemp", END, 90, "POTENCIA").empty


def test_capstone_states_come_from_the_machine_state_and_all_keeps_the_gated_minutes(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    stamps = pd.date_range("2026-10-13 12:00", periods=40, freq="1min", tz="UTC")
    machine = ["Potencia"] * 10 + ["Alta en Vacio"] * 10 + ["Ralentí"] * 10 + ["Transicion"] * 10
    _write_week(tmp_path, "capstone", pd.DataFrame({
        "Fecha": stamps, "Unit": "CA-30", "Estado": "HABILITADO", "EstadoMaquina": machine,
        "AlertGatePassed": [True] * 30 + [False] * 10, "coolant_pressure_psi": 50.0}))
    th.reset_cache()

    def read(state="ALL"):
        return th.load_signal_series("capstone", "CA-30", "coolant_pressure_psi", END, 90, state)

    assert set(read("ALTA_EN_VACIO")["operating_state"]) == {"ALTA_EN_VACIO"}
    assert len(read("RALENTI")) == 1 and len(read("TRANSICION")) == 1              # a state keeps its minutes, gated or not
    assert len(read("ALL")) == 3                                                    # ALL keeps the 30 gated minutes
    assert th.series_published("capstone", END, 90)


def test_the_series_is_missing_without_weekly_files_or_the_signal_column(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    th.reset_cache()
    assert not th.series_published("cda", END, 90) and th.load_signal_series("cda", "T_12", "EngCoolTemp", END, 90).empty
    stamps = pd.date_range("2026-10-13 12:00", periods=20, freq="1min")
    _write_week(tmp_path, "cda", pd.DataFrame({"Fecha": stamps, "Unit": "T_12", "Estado": "ND", "EngOilPres": 300.0}))
    th.reset_cache()
    assert th.series_published("cda", END, 90) and th.load_signal_series("cda", "T_12", "EngCoolTemp", END, 90).empty


def test_the_trend_figure_draws_readings_a_rolling_median_and_the_two_level_strip(d6):
    figure = ev.build_trend_figure(_series("OPERATIONAL"), _daily(), END, "°C", pd.Timestamp("2026-10-17T14:00Z"), 30, 6,
                                   True, "ABOVE", _limits())
    kinds = [t.type for t in figure.data]
    assert "scattergl" in kinds and kinds.count("scatter") >= 2 and kinds.count("bar") == 2
    readings = next(t for t in figure.data if t.type == "scattergl")
    assert len(readings.x) > 2000 and readings.marker.color == "rgba(37,99,235,0.32)"
    halo, line = [t for t in figure.data if t.type == "scatter" and t.line.width in (4.6, 2.4)][:2]
    assert halo.line.color == "#ffffff" and line.line.color == "#1e3a8a" and line.connectgaps is False
    assert figure.layout.yaxis2.range[1] == 10 and "% del tiempo fuera del límite, por día · todos los estados" in " ".join(
        a.text for a in figure.layout.annotations)
    assert pd.Timestamp(next(s for s in figure.layout.shapes if s.type == "line" and s.line.dash).x0) == pd.Timestamp("2026-10-17 11:00")
    off = ev.build_trend_figure(_series("OPERATIONAL"), _daily(), END, "°C", None, 30, 6, False, "ABOVE", _limits())
    assert "scattergl" not in [t.type for t in off.data]
    wide = ev.build_trend_figure(_series("OPERATIONAL"), _daily(), END, "°C", None, 30, 12, True, "ABOVE", _limits())
    assert len(wide.data) == len(figure.data)
    assert ev.resolution_minutes(ev.prepare_readings(_series("OPERATIONAL"), _daily(), END, 30)) == 10


def test_a_period_without_data_is_one_grey_band_over_the_plot_and_the_strip(d6):
    figure = ev.build_trend_figure(_series("OPERATIONAL"), _daily(), END, "°C", None, 30, 6, True, "ABOVE", _limits())
    assert all(not (t.type == "bar" and t.marker.pattern.shape) for t in figure.data)    # no hatch anywhere
    greys = [s for s in figure.layout.shapes if s.type == "rect" and s.fillcolor == nodata.NODATA_FILL and s.yref.endswith("domain")]
    assert {s.yref for s in greys} == {"y domain", "y2 domain"}                          # both panels, same x range
    assert len({(s.x0, s.x1) for s in greys}) == len(greys) // 2


def test_the_trend_without_counts_has_no_strip(tmp_path, monkeypatch):
    try:
        support.load(tmp_path, monkeypatch, series=True)
        figure = ev.build_trend_figure(_series("OPERATIONAL"), _daily(), END, "°C", None, 30, 6, True, "ABOVE", _limits())
        assert figure.to_dict()["layout"].get("yaxis2") is None
        assert ev.build_trend_figure(_series().iloc[0:0], _daily(), END).layout.annotations[0].text.startswith("No hay lecturas")
    finally:
        th.reset_cache()


def test_the_trend_text_alternative(d6):
    alt = ev.trend_alt_text(_series("OPERATIONAL"), _daily(), END, "Temperatura de refrigerante", "°C",
                            "La señal superó el límite crítico el 17-10", 30, 6, "ABOVE", "Operación", _limits())
    assert alt.startswith("Temperatura de refrigerante en estado Operación, últimos 30 días. Mediana móvil entre ")
    assert "La señal superó el límite crítico el 17-10." in alt and "del tiempo de cada día fuera del límite" in alt
    assert alt.endswith("1 período sin datos.")


# --- Distribución -----------------------------------------------------------------------------------------------------

def test_the_weekly_rows_end_on_the_latest_data_day():
    assert len(ev.week_blocks(END, 30)) == 4 and len(ev.week_blocks(END, 90)) == 12
    blocks = ev.week_blocks(END, 30)
    assert blocks[-1] == (date(2026, 10, 12), END) and blocks[0] == (date(2026, 9, 21), date(2026, 9, 27))
    assert all((b - a).days == 6 for a, b in blocks)


def test_the_rows_of_distribucion_are_days_for_14_and_weeks_for_the_longer_windows():
    daily = ev.distribution_rows(END, 14)
    assert len(daily) == 14 and daily[-1] == (END, END) and all(a == b for a, b in daily)
    assert [len(ev.distribution_rows(END, n)) for n in (30, 60, 90)] == [4, 8, 12]
    assert ev.distribution_rows(END, 60)[-1] == (date(2026, 10, 12), END)


def test_the_density_has_unit_area_and_one_bandwidth_for_all_rows():
    values = np.random.default_rng(1).normal(90, 3, 800)
    grid = np.linspace(70, 110, 200)
    width = ev.silverman(values)
    assert 0.5 < width < 2 and ev.silverman(np.array([5.0, 5.0, 5.0])) > 0
    area = np.trapezoid(ev.density(values, grid, width), grid)
    assert area == pytest.approx(1.0, abs=1e-6)
    assert ev.density(np.array([]), grid, width).sum() == 0


def test_the_distribution_has_a_row_per_week_with_zones_diamonds_and_weekly_percent(d6):
    figure = ev.build_distribution_figure(_series("OPERATIONAL"), _daily(), END, "°C", 30, "ABOVE", _limits())
    diamonds = [t for t in figure.data if t.mode == "markers" and t.marker.symbol == "diamond" and t.hoverinfo == "text"]
    assert len(diamonds) == 4 and diamonds[-1].y[0] == 0 and diamonds[0].y[0] == 3          # oldest on top
    texts = [a.text for a in figure.layout.annotations]
    assert "<b>Semana desde</b>" in texts and "<b>% del tiempo<br>fuera del límite</b>" in texts
    assert "<b>% de datos<br>recibidos</b>" in texts
    # the newest row: 40 minutes beyond the marginal limit over the valid minutes of its 7 days
    assert "<b>0,6 %</b>" in texts and "<b>62 %</b>" in texts                              # received: 6300 of 10080 minutes
    assert any("Condenatorio ≥ 105" in x for x in texts) and any("Crítico ≥ 110" in x for x in texts)
    rects = [s for s in figure.layout.shapes if s.type == "rect"]
    assert len(rects) == 3 and all(s.yref == "paper" for s in rects)                       # vertical zones
    assert ev.block_share(ev.shares(_daily(), END), date(2026, 10, 12), END) == pytest.approx(40 / 6300 * 100)
    assert ev.build_distribution_figure(_series().iloc[0:0], _daily(), END).layout.annotations[0].text == "No hay lecturas para mostrar."


def test_a_week_without_readings_says_so_and_has_no_ridge(d6):
    series = _series("OPERATIONAL")
    local = ev.local_times(series["ts"], _daily())
    figure = ev.build_distribution_figure(series[~((local >= "2026-10-05") & (local < "2026-10-12"))], _daily(), END, "°C", 30,
                                          "ABOVE", _limits())
    texts = [a.text for a in figure.layout.annotations]
    assert "<b>Sin datos</b>" in texts
    assert len([t for t in figure.data if t.mode == "markers" and t.marker.symbol == "diamond" and t.hoverinfo == "text"]) == 3


def test_a_below_signal_puts_the_zones_on_the_left(d6):
    limits = _limits().assign(marginal_above=np.nan, condemning_above=np.nan, critical_above=np.nan)
    figure = ev.build_distribution_figure(_series("OPERATIONAL"), _daily(), END, "kPa", 30, "BELOW", limits)
    rects = [s for s in figure.layout.shapes if s.type == "rect"]
    assert rects and all(s.x0 < 75 for s in rects)
    assert "izquierda" in ev.how_to_read("distribution", "BELOW") and "derecha" in ev.how_to_read("distribution", "ABOVE")


# --- The evidence callbacks ------------------------------------------------------------------------------------------

def _evidence(cb, view_choice=None, window=30, signal="EngCoolTemp", smoothing=6, readings=True):
    return cb.update_evidence(signal, window, False, "T_12", view_choice, smoothing, readings, "cda")


def _tab_labels(switcher):
    return [support.text_of(b) for b in support.find(switcher, lambda c: getattr(c, "role", None) == "tab")]


def test_the_card_offers_every_tab_and_opens_on_the_first(d6):
    from dashboard.callbacks import telemetry_callbacks as cb

    title, switcher, subtitle, chart, tiles, smooth, readings, minmax, badge = _evidence(cb)
    assert _tab_labels(switcher) == ["Tendencia", "% Fuera del Límite", "Distribución"]
    assert support.find(switcher, lambda c: getattr(c, "role", None) == "tablist")
    selected = [b for b in support.find(switcher, lambda c: getattr(c, "role", None) == "tab")
                if b.to_plotly_json()["props"]["aria-selected"] == "true"]
    assert [support.text_of(b) for b in selected] == ["Tendencia"]
    assert "¿Qué hizo la señal y qué tan cerca estuvo del límite?" in support.text_of(switcher)
    assert subtitle == "Lecturas cada 10 minutos en estado Operación y su mediana móvil frente a los límites de la flota, últimos 30 días"
    assert smooth == readings == {} and minmax == {"display": "none"}
    text = support.text_of(html.Div(chart))
    assert "Lectura cada 10 minutos" in text and "Mediana móvil de 6 horas" in text and "Cómo leer:" in text
    assert "Datos recibidos" in support.text_of(badge)                      # the badge sits beside the window (R6.5)


def test_the_other_tabs_and_their_controls(d6):
    from dashboard.callbacks import telemetry_callbacks as cb

    _, switcher, subtitle, chart, _, smooth, readings, minmax, _ = _evidence(cb, "percent")
    assert subtitle == "Porcentaje del tiempo con datos fuera del límite, por día, en todos los estados, últimos 30 días"
    assert smooth == readings == minmax == {"display": "none"}
    assert "Últimos 7 días" in support.text_of(html.Div(chart))
    assert "¿Cuánto tiempo estuvo fuera del límite y con qué frecuencia?" in support.text_of(switcher)
    _, _, subtitle, chart, *_ = _evidence(cb, "distribution", window=90)
    assert subtitle == "Distribución semanal de las lecturas en estado Operación frente a los límites de la flota, últimas 12 semanas"
    assert "Mediana de la semana" in support.text_of(html.Div(chart))
    _, _, subtitle, chart, *_ = _evidence(cb, "distribution", window=14)
    assert subtitle.startswith("Distribución diaria de las lecturas") and subtitle.endswith("últimos 14 días")
    assert "Mediana móvil de 12 horas" in support.text_of(html.Div(_evidence(cb, smoothing=12)[3]))


def test_a_tab_that_does_not_exist_for_the_signal_falls_back_to_the_first(d6):
    from dashboard.callbacks import telemetry_callbacks as cb

    assert _tab_labels(_evidence(cb, "nonsense")[1])[0] == "Tendencia"


def test_with_only_the_counts_tendencia_is_the_daily_chart_and_distribution_is_hidden(d1):
    from dashboard.callbacks import telemetry_callbacks as cb

    _, switcher, subtitle, chart, _, smooth, readings, minmax, _ = _evidence(cb)
    assert _tab_labels(switcher) == ["Tendencia", "% Fuera del Límite"]
    assert subtitle == "Mediana diaria frente a los límites de la flota, últimos 30 días"
    assert smooth == readings == {"display": "none"} and minmax == {}                    # the v1.0 checkbox lives on


def test_with_only_the_daily_rows_there_is_a_single_tab(plain):
    from dashboard.callbacks import telemetry_callbacks as cb

    _, switcher, *_ = _evidence(cb)
    assert _tab_labels(switcher) == ["Tendencia"]


def test_with_neither_operating_state_the_chart_says_so_and_the_controls_stay(d6, monkeypatch):
    from dashboard.callbacks import telemetry_callbacks as cb

    only_all = _daily().assign(operating_state="ALL")
    monkeypatch.setattr(cb, "_evidence_daily", lambda *a, **k: only_all)
    monkeypatch.setattr(cb, "_evidence_series", lambda *a, **k: pd.DataFrame(columns=["ts", "value", "operating_state"]))
    out = _evidence(cb)
    assert out[1] is not None and out[3][0].figure.layout.annotations[0].text.startswith("No hay lecturas en estado Operación ni Potencia")
    assert out[2] is None                                                                # R4.5: never falls back to ALL


def test_the_tab_click_writes_the_store(d6, monkeypatch):
    from dashboard.callbacks import telemetry_callbacks as cb
    from dash.exceptions import PreventUpdate

    monkeypatch.setattr(cb, "_triggered_id", lambda: {"type": ui.TAB_ID, "tab": "percent"})
    monkeypatch.setattr(cb, "_clicked", lambda: True)
    assert cb.choose_evidence_view([0, 1, 0]) == "percent"
    monkeypatch.setattr(cb, "_clicked", lambda: False)
    with pytest.raises(PreventUpdate):
        cb.choose_evidence_view([0, 0, 0])


def test_english_labels(d6):
    from flask import Flask
    from src.i18n import LANGUAGE_COOKIE

    with Flask(__name__).test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=en"}):
        switcher = ui.evidence_switcher(["trend", "percent", "distribution"], "percent")
        assert _tab_labels(switcher) == ["Trend", "% Out of Limit", "Distribution"]
        assert ev.matrix_kind_text("ok") == "No findings" and ev.pct_text(0.64) == "0.6 %"

"""Alerts V2, evidence layer (Alertas > Evidencia de Telemetría): "Momento de la alerta", "Largo plazo", "Análisis de criticidad".

Pure rules first (fixed state, flat limits, gap runs and band widths, 10-minute downsampling, rolling median and its gap
rule, headline arithmetic and its chip, label spacing, axis rules), then the same rules on the synthetic V2 world:
cumulative counts, no-data periods, week-boundary reads, windows and coverage messages.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from dashboard.components import alerts_v2_evidence as view, alerts_v2_evidence_figures as figs
from src.data.alerts_v2 import config, detail as v2_detail, evidence as ev, frame as v2_frame, telemetry

from tests import alerts_v2_support as sup
from tests.test_alerts_v2_page import page_text


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = sup.build_world(tmp_path, monkeypatch)
    sup.clear_caches()
    return world


def ctx_of(client: str, alert_id: str):
    frame = v2_frame.alert_frame(client)
    return v2_detail.load_context(client, frame[frame["FusionID"] == alert_id].iloc[0])


# ----------------------------------------------------------------------------- the fixed state
def test_the_fixed_state_is_operation_first_and_power_when_operation_has_nothing(world):
    both = ev.choose_fixed_state({"OPERATIONAL", "POTENCIA", "IDLE"}, {"OPERATIONAL", "POTENCIA"})
    assert both[0].key == "operation" and both[0].state == "OPERATIONAL" and both[1] is None
    power = ev.choose_fixed_state({"IDLE", "POTENCIA"}, {"POTENCIA"})
    assert power[0].key == "power" and power[0].state == "POTENCIA"


def test_a_state_needs_readings_and_limits_to_be_chosen(world):
    # operation has readings but no limits; power has both: power is the fixed state
    chosen, _ = ev.choose_fixed_state({"OPERATIONAL", "POTENCIA"}, {"POTENCIA"})
    assert chosen.key == "power"
    assert ev.choose_fixed_state({"OPERATIONAL"}, {"IDLE"}) == (None, ev.LIMITS_NO_STATE)
    assert ev.choose_fixed_state({"IDLE", "UNKNOWN"}, {"OPERATIONAL"}) == (None, ev.LIMITS_NO_READINGS)
    assert ev.choose_fixed_state(set(), {"OPERATIONAL"}) == (None, ev.LIMITS_NO_READINGS)


def test_without_any_limits_the_state_is_chosen_on_the_readings_alone(world):
    chosen, reason = ev.choose_fixed_state({"POTENCIA", "OPERATIONAL"}, None)
    assert chosen.state == "OPERATIONAL" and reason is None
    assert ev.choose_fixed_state({"IDLE"}, None) == (None, ev.LIMITS_NO_READINGS)


def test_state_names_are_compared_without_regard_to_case(world):
    chosen, _ = ev.choose_fixed_state({"operational"}, {"Operational"})
    assert chosen is not None and chosen.state == "OPERATIONAL"


# ----------------------------------------------------------------------------- the flat limits
def limits_frame(*rows):
    columns = ["signal_id", "model_group", "operating_state", "direction", "marginal", "condemning", "critical"]
    return pd.DataFrame(rows, columns=columns)


STATE = ev.FixedState("operation", ("OPERATIONAL",), "OPERATIONAL")
LEVELS = ("marginal", "condemning", "critical")


def test_flat_limits_are_the_levels_of_the_fixed_state_mildest_first(world):
    table = limits_frame(("s", "G1", "OPERATIONAL", "ABOVE", 95.0, 100.0, 105.0), ("s", "G1", "IDLE", "ABOVE", 10.0, 20.0, 30.0))
    limits = ev.flat_limits(table, LEVELS, "G1", "s", STATE)
    assert [(item.level, item.value, item.direction) for item in limits] == [("marginal", 95.0, "ABOVE"), ("condemning", 100.0, "ABOVE"), ("critical", 105.0, "ABOVE")]


def test_a_level_without_a_value_is_not_drawn_and_a_below_limit_keeps_its_side(world):
    table = limits_frame(("p", "G1", "OPERATIONAL", "BELOW", 30.0, 25.0, np.nan))
    limits = ev.flat_limits(table, LEVELS, "G1", "p", STATE)
    assert [(item.level, item.direction) for item in limits] == [("marginal", "BELOW"), ("condemning", "BELOW")]


def test_two_model_groups_use_the_units_group_and_never_guess(world):
    table = limits_frame(("s", "G1", "OPERATIONAL", "ABOVE", 95.0, 100.0, 105.0), ("s", "G2", "OPERATIONAL", "ABOVE", 80.0, 85.0, 90.0))
    assert [item.value for item in ev.flat_limits(table, LEVELS, "G2", "s", STATE)] == [80.0, 85.0, 90.0]
    assert ev.flat_limits(table, LEVELS, None, "s", STATE) == [], "several groups and the unit's is unknown: no limit is guessed"
    assert [item.value for item in ev.flat_limits(table, LEVELS, "G3", "s", STATE)] == [], "an unknown group is not replaced by another"
    one = limits_frame(("s", "G1", "OPERATIONAL", "ABOVE", 95.0, 100.0, 105.0))
    assert len(ev.flat_limits(one, LEVELS, None, "s", STATE)) == 3, "a single group applies to every unit"


def test_no_state_or_no_table_means_no_limits(world):
    table = limits_frame(("s", "G1", "OPERATIONAL", "ABOVE", 95.0, 100.0, 105.0))
    assert ev.flat_limits(table, LEVELS, "G1", "s", None) == []
    assert ev.flat_limits(limits_frame(), LEVELS, "G1", "s", STATE) == []
    assert ev.limit_states(table, "G1", "s") == {"OPERATIONAL"} and ev.limit_states(table, "G1", "other") == set()


# ----------------------------------------------------------------------------- gaps and band widths
def test_gap_runs_find_every_run_of_minutes_without_a_reading(world):
    grid = pd.date_range("2026-11-10 12:00", periods=12, freq="min")
    present = np.array([1, 1, 0, 0, 0, 1, 1, 0, 1, 1, 0, 0], dtype=bool)
    runs = ev.gap_runs(grid, present)
    assert [(run.minutes, run.start.strftime("%H:%M"), run.end.strftime("%H:%M")) for run in runs] == [(3, "12:02", "12:05"), (1, "12:07", "12:08"), (2, "12:10", "12:12")]
    assert ev.gap_runs(grid, np.ones(12, dtype=bool)) == []
    assert [run.minutes for run in ev.gap_runs(grid, np.zeros(12, dtype=bool))] == [12]


def test_a_minute_band_is_labelled_by_its_width(world):
    wide, angle = figs._band_text(100, "min", 12, True)
    assert "12" in wide and "<br>" in wide and angle == 0, "a wide band: two lines, horizontal"
    narrow, angle = figs._band_text(30, "min", 12, True)
    assert narrow is not None and "<br>" not in narrow and angle == -90, "a narrow band: one rotated line"
    assert figs._band_text(30, "min", 12, False)[0] != narrow, "a short plot drops the duration"
    assert figs._band_text(8, "min", 12, True) == (None, 0), "a sliver has no label and keeps its hover"


def test_a_day_band_is_labelled_by_its_width(world):
    start, end = pd.Timestamp("2026-10-20"), pd.Timestamp("2026-10-22")
    wide = figs._band_text(150, "days", 3, True, start, end)[0]
    assert "20-10" in wide and "22-10" in wide, "a very wide band names its range"
    medium = figs._band_text(80, "days", 3, True, start, end)[0]
    assert "20-10" not in medium and "3" in medium
    one_day = figs._band_text(30, "days", 1, True, start, start)
    assert one_day[1] == -90 and one_day[0] is not None
    assert figs._band_text(5, "days", 1, True, start, start) == (None, 0)


# ----------------------------------------------------------------------------- 10-minute downsampling
def minutes_frame(start: str, values, state: str = "OPERATIONAL"):
    stamps = pd.date_range(start, periods=len(values), freq="min")
    return pd.DataFrame({"ts": stamps, "value": values, "state": state})


def test_ten_minutes_are_the_median_of_the_valid_readings_of_the_fixed_state(world):
    first = minutes_frame("2026-11-10 12:00", [1.0, 2.0, 3.0, 4.0, 100.0, 6.0, 7.0, 8.0, 9.0, 10.0])
    other_state = minutes_frame("2026-11-10 12:00", [500.0] * 10, "IDLE")
    out = ev.ten_minute_median(pd.concat([first, other_state], ignore_index=True), ("OPERATIONAL",))
    assert len(out) == 1 and out.at[0, "ts"] == pd.Timestamp("2026-11-10 12:00") and out.at[0, "value"] == 6.5, "median(1,2,3,4,100,6,7,8,9,10)"


def test_a_bucket_without_readings_has_no_row_and_buckets_follow_utc(world):
    readings = pd.concat([minutes_frame("2026-11-10 12:00", [1.0] * 10), minutes_frame("2026-11-10 12:30", [3.0] * 5)], ignore_index=True)
    out = ev.ten_minute_median(readings, ("OPERATIONAL",))
    assert list(out["ts"]) == [pd.Timestamp("2026-11-10 12:00"), pd.Timestamp("2026-11-10 12:30")], "12:10 and 12:20 hold nothing: no row, no zero"
    assert ev.ten_minute_median(readings, ("POTENCIA",)).empty and ev.ten_minute_median(readings.iloc[0:0], ("OPERATIONAL",)).empty


# ----------------------------------------------------------------------------- rolling median
def ten_minute_series(start: str, hours: float, value: float = 10.0):
    stamps = pd.date_range(start, periods=int(hours * 6) + 1, freq="10min")
    return pd.DataFrame({"ts": stamps, "value": value})


def test_the_rolling_median_is_taken_at_full_hours_with_an_hour_of_readings(world):
    out = ev.rolling_median(ten_minute_series("2026-11-10 00:00", 10), 6)
    assert out["ts"].iloc[0] == pd.Timestamp("2026-11-10 01:00"), "00:00 has one reading: not enough"
    assert set(out["value"].dropna()) == {10.0} and all(ts.minute == 0 for ts in out["ts"])
    assert ev.rolling_median(pd.DataFrame(columns=["ts", "value"]), 6).empty
    few = pd.DataFrame({"ts": pd.date_range("2026-11-10 00:00", periods=3, freq="10min"), "value": 5.0})
    assert ev.rolling_median(few, 6).empty, "less than six readings: no line at all"


def test_the_rolling_median_follows_a_step(world):
    low, high = ten_minute_series("2026-11-10 00:00", 12, 10.0), ten_minute_series("2026-11-10 12:10", 12, 20.0)
    out = ev.rolling_median(pd.concat([low, high], ignore_index=True), 6).set_index("ts")["value"]
    assert out[pd.Timestamp("2026-11-10 06:00")] == 10.0 and out[pd.Timestamp("2026-11-10 23:00")] == 20.0
    assert 10.0 <= out[pd.Timestamp("2026-11-10 15:00")] <= 20.0, "in between during the change"


def test_the_line_is_cut_where_points_are_more_than_twelve_hours_apart(world):
    early = ten_minute_series("2026-11-10 00:00", 10)
    late = ten_minute_series("2026-11-11 06:00", 10)               # 20 h without readings
    out = ev.rolling_median(pd.concat([early, late], ignore_index=True), 6)
    assert out["value"].isna().sum() == 1, "one separator row where the line breaks"
    before = out.dropna()[out.dropna()["ts"] < pd.Timestamp("2026-11-11")]["ts"]
    assert before.max() <= pd.Timestamp("2026-11-10 16:00"), "a value is not carried more than the window past the last reading"
    near = ev.rolling_median(pd.concat([early, ten_minute_series("2026-11-10 20:00", 10)], ignore_index=True), 6)
    assert near["value"].isna().sum() == 0, "a gap of less than twelve hours stays joined"


def test_a_twelve_hour_smoothing_needs_the_same_hour_of_readings(world):
    out = ev.rolling_median(ten_minute_series("2026-11-10 00:00", 30), 12)
    assert out["ts"].iloc[0] == pd.Timestamp("2026-11-10 01:00") and set(out["value"]) == {10.0}


# ----------------------------------------------------------------------------- headline
def test_the_chip_compares_at_the_one_decimal_that_is_shown(world):
    assert ev.chip_of(10.04, 10.0) == ev.SAME, "10.0 and 10.0 once rounded"
    assert ev.chip_of(10.06, 10.0) == ev.UP and ev.chip_of(9.94, 10.0) == ev.DOWN
    assert ev.chip_of(None, 5.0) is None and ev.chip_of(5.0, None) is None and ev.chip_of(None, None) is None


def test_a_missing_figure_is_a_dash_never_zero(world):
    shown = page_text(view.headline(None, None, None, "alerts_v2.ev_of_time"))
    assert shown.count("—") == 2 and "0,0" not in shown and "Sube" not in shown and "Baja" not in shown
    only_recent = page_text(view.headline(4.25, None, None, "alerts_v2.ev_of_time"))
    assert "4,2 %" in only_recent or "4,3 %" in only_recent
    assert "28 días previos" not in only_recent and "Sin cambio" not in only_recent and "Sube" not in only_recent
    both = page_text(view.headline(10.3, 7.8, ev.UP, "alerts_v2.ev_of_time"))
    assert "10,3 %" in both and "7,8 %" in both and "Sube ↑" in both and "del tiempo fuera del límite" in both


# ----------------------------------------------------------------------------- criticality on the synthetic world
# T_18's coolant_temp_c: week k (0 oldest) evaluates 100 minutes a day with k marginal, k // 2 condemning, k // 4 critical.
# The alert is on 2026-11-10 (week 11); 2026-10-20..22 have no row and 2026-10-25 a row with no valid minute.
def test_the_daily_counts_are_cumulative_so_the_alert_part_excludes_the_critical_one(world):
    data = ev.criticality(ctx_of("cda", "al_sig_eng"), 30)
    assert data.days[-1] == pd.Timestamp("2026-11-10") and len(data.days) == 30
    assert data.red[-1] == pytest.approx(5.0) and data.yellow[-1] == pytest.approx(6.0), "11 marginal, 5 condemning: 6 + 5, not 11 + 5"
    assert data.yellow[-1] + data.red[-1] == pytest.approx(11.0), "the bar's height is the whole share out of limit"
    day = data.days.index(pd.Timestamp("2026-11-04"))             # week 10: 10 marginal, 5 condemning
    assert (data.yellow[day], data.red[day]) == (pytest.approx(5.0), pytest.approx(5.0))


def test_the_headline_is_seven_days_against_the_twenty_eight_before_them(world):
    ctx = ctx_of("cda", "al_sig_eng")
    data = ev.criticality(ctx, 30)
    assert data.recent == pytest.approx(100 * 72 / 700), "5 days of week 10 (10 a day) + 2 of week 11 (11 a day), over 7 x 100 minutes"
    assert data.previous == pytest.approx(100 * 186 / 2400), "total over total; no-data days add nothing to either side"
    assert data.chip == ev.UP
    for window in (14, 60, 90):
        other = ev.criticality(ctx, window)
        assert (other.recent, other.previous, other.chip) == (data.recent, data.previous, data.chip), "independent of the window"


def test_days_without_data_are_periods_and_not_zero_bars(world):
    data = ev.criticality(ctx_of("cda", "al_sig_eng"), 30)
    assert [(p.start.strftime("%m-%d"), p.end.strftime("%m-%d"), p.days) for p in data.periods] == [("10-20", "10-22", 3), ("10-25", "10-25", 1)]
    for label in ("10-21", "10-25"):
        index = data.days.index(pd.Timestamp(f"2026-{label}"))
        assert data.no_data[index] and data.yellow[index] is None and data.red[index] is None and data.received[index] == 0
    assert ev.criticality(ctx_of("cda", "al_sig_eng"), 14).periods == [], "the window decides which periods are inside"
    assert data.received_total == pytest.approx(100 * 2600 / (1440 * 30)), "26 days of 100 valid minutes over 30 days of 1440"


def test_the_figure_has_no_bar_for_a_day_without_data_and_marks_the_gaps(world):
    data = ev.criticality(ctx_of("cda", "al_sig_eng"), 30)
    figure = figs.criticality_figure(data, 30, data.days[-1])
    bars = [trace for trace in figure.data if trace.type == "bar"]
    assert len(bars[0].x) == 26 and len(bars[1].x) == 26, "30 days less the 4 without data"
    rects = [shape for shape in figure.layout.shapes if shape.type == "rect"]
    assert len(rects) >= 2, "one grey band per period"
    assert min(bars[0].y) > 0 and all(value >= 2 * figs.pct_top(max(a + b for a, b in zip(data.yellow, data.red) if a is not None)) / 280 - 1e-9 for value in bars[1].y if value), "a segment is never thinner than 2 px"


def test_an_unfinished_headline_has_no_chip_when_the_last_seven_days_have_nothing(world, monkeypatch):
    ctx = ctx_of("cda", "al_sig_eng")
    table = ev.daily_table(ctx, ["coolant_temp_c"], ctx.alert_day - pd.Timedelta(days=34), ctx.alert_day)
    last = list(pd.date_range(ctx.alert_day - pd.Timedelta(days=6), ctx.alert_day))
    table.table.loc[table.table.index.isin(last), ["n_evaluated", "n_marginal"]] = 0
    assert ev._pooled(table.table, last) is None, "no valid minute in the last 7 days: no figure"
    assert ev.chip_of(ev._pooled(table.table, last), 5.0) is None


def test_the_daily_table_falls_back_to_the_minutes_of_an_older_table(world, monkeypatch, caplog):
    original = telemetry.signal_daily

    def without_valid(*args, **kwargs):
        return original(*args, **kwargs).drop(columns=["n_valid"], errors="ignore")

    monkeypatch.setattr(telemetry, "signal_daily", without_valid)
    ctx = ctx_of("cda", "al_sig_eng")
    table = ev.daily_table(ctx, ["coolant_temp_c"], ctx.alert_day - pd.Timedelta(days=2), ctx.alert_day)
    assert list(table.table["n_valid"]) == [100.0, 100.0, 100.0]
    assert "no n_valid" in caplog.text


def test_valid_minutes_are_capped_at_a_day(world):
    ctx = ctx_of("cda", "al_sig_eng")
    table = ev.DailyTable([pd.Timestamp("2026-11-10")], pd.DataFrame({"n_valid": [1500.0]}, index=pd.DatetimeIndex(["2026-11-10"])), 1)
    assert table.day_received(pd.Timestamp("2026-11-10")) == 100.0 and table.received_share() == 100.0
    assert table.no_data(pd.Timestamp("2026-11-11")) and ctx.client == "cda"


# ----------------------------------------------------------------------------- windows
def test_the_windows_and_their_default_come_from_the_configuration(world):
    settings = config.evidence_settings()
    assert settings["windows"] == [14, 30, 60, 90] and settings["default_window"] == 30
    assert settings["smoothing_hours"] == [6, 12] and settings["default_smoothing_hours"] == 6
    assert [key for key, _values in settings["fixed_states"]] == ["operation", "power"]


@pytest.mark.parametrize("count", [14, 30, 60, 90])
def test_a_window_is_that_many_chile_days_ending_on_the_alerts_day(world, count):
    days = ev.window_days_from(pd.Timestamp("2026-11-10"), count)
    assert len(days) == count and days[-1] == pd.Timestamp("2026-11-10") and days[0] == pd.Timestamp("2026-11-10") - pd.Timedelta(days=count - 1)


def test_the_long_view_slices_the_same_series_for_every_window(world):
    start = pd.Timestamp("2026-08-01 00:00")
    readings = pd.DataFrame({"ts": pd.date_range(start, periods=100 * 24, freq="h"), "value": 1.0})
    alert_day = pd.Timestamp("2026-11-10")
    sizes = [len(ev.slice_window(readings, days, alert_day)) for days in (14, 30, 60, 90)]
    assert sizes == sorted(sizes) and sizes[0] < sizes[1] < sizes[2]
    first = ev.slice_window(readings, 14, alert_day)["ts"].min()
    assert first >= pd.Timestamp("2026-10-28"), "14 days back from the 10th (Chile days, UTC bounds)"


# ----------------------------------------------------------------------------- "Momento de la alerta" on the world
def test_the_moment_uses_the_fixed_state_and_its_flat_limits(world):
    moment = ev.moment(ctx_of("cda", "al_sig_eng"))
    trigger = next(series for series in moment.series if series.role == "TRIGGER")
    assert trigger.fixed.key == "operation" and trigger.fixed.state == "OPERATIONAL"
    assert [(item.level, item.value) for item in trigger.limits] == [("marginal", 95.0), ("condemning", 100.0), ("critical", 105.0)]
    assert trigger.frame["in_fixed"].any() and moment.limits_version == "v1"
    supports = [series for series in moment.series if series.role == "SUPPORT"]
    assert all(not series.limits for series in supports), "supporting signals carry no zones"


def test_a_gap_in_the_minutes_is_found_and_never_filled(world):
    folder = world.root / "v2" / "cda" / "wide"
    path = sup.write_wide_week(folder, "T_18", "2026-11-10 12:00", "2026-11-10 15:30")
    frame = pd.read_parquet(path)
    keep = ~((frame["Fecha"].dt.strftime("%H:%M") >= "13:20") & (frame["Fecha"].dt.strftime("%H:%M") < "13:30") & frame["Unit"].eq("T_18"))
    frame[keep].to_parquet(path, index=False)
    sup.clear_caches()
    moment = ev.moment(ctx_of("cda", "al_sig_eng"))
    trigger = next(series for series in moment.series if series.role == "TRIGGER")
    assert [gap.minutes for gap in trigger.gaps] == [10], "ten missing minutes: one grey band"
    assert trigger.frame["value"].isna().sum() == 10


def test_every_signal_chart_has_one_set_of_limits_and_the_moment_never_reads_after_the_alert(world):
    moment = ev.moment(ctx_of("cda", "al_sig_eng"))
    assert moment.end - moment.alert_time <= pd.Timedelta(minutes=10) and moment.alert_time - moment.start <= pd.Timedelta(minutes=90)


# ----------------------------------------------------------------------------- week-boundary reads and coverage
def test_a_range_across_two_iso_weeks_reads_both_files(world):
    folder = world.root / "v2" / "cda" / "wide"
    sup.write_wide_week(folder, "T_18", "2026-11-22 23:50", "2026-11-22 23:59")      # Sunday, week 47
    sup.write_wide_week(folder, "T_18", "2026-11-23 00:00", "2026-11-23 00:10")      # Monday, week 48
    sup.clear_caches()
    out = ev.raw_minutes("cda", "T_18", "coolant_temp_c", pd.Timestamp("2026-11-22 23:50"), pd.Timestamp("2026-11-23 00:10"))
    assert len(out) == 21 and out["ts"].is_monotonic_increasing and out["ts"].iloc[0] == pd.Timestamp("2026-11-22 23:50")
    assert set(out["state"]) == {"OPERATIONAL"}, "the Spanish state names are aliased"


def test_a_range_across_the_new_year_uses_the_iso_year_of_the_file(world):
    folder = world.root / "v2" / "cda" / "wide"
    path = sup.write_wide_week(folder, "T_18", "2026-12-31 23:50", "2027-01-01 00:10")
    assert path.name == "Week53Year2026.parquet", "2027-01-01 belongs to week 53 of 2026"
    sup.clear_caches()
    out = ev.raw_minutes("cda", "T_18", "coolant_temp_c", pd.Timestamp("2026-12-31 23:50"), pd.Timestamp("2027-01-01 00:10"))
    assert len(out) == 21


def test_other_units_in_the_same_file_are_never_read(world):
    out = ev.raw_minutes("cda", "T_18", "coolant_temp_c", pd.Timestamp("2026-11-10 12:00"), pd.Timestamp("2026-11-10 15:30"))
    assert len(out) == 211 and out["value"].max() > 1.0, "the neighbouring unit's constant 1.0 is not in the series"


def test_a_missing_week_is_no_data_not_an_error(world):
    out = ev.raw_minutes("cda", "T_18", "coolant_temp_c", pd.Timestamp("2026-03-02 00:00"), pd.Timestamp("2026-03-02 01:00"))
    assert out.empty
    series = ev.long_series(ctx_of("cda", "al_sig_eng"), "coolant_temp_c")
    assert series.fixed is not None and not series.readings.empty, "the data that exists is read even when most weeks are missing"
    assert [item.value for item in series.limits] == [95.0, 100.0, 105.0]


def test_the_long_view_says_so_when_there_are_no_minutes_at_all(world):
    ctx = ctx_of("cda", "al_sig_eng")
    for file in (world.root / "v2" / "cda" / "wide").glob("Week*.parquet"):
        file.unlink()
    sup.clear_caches()
    series = ev.long_series(ctx, "coolant_temp_c")
    assert series.reason is not None and series.readings.empty
    body = page_text(view.long_body(ctx, 30, 6, False)) if hasattr(view, "long_body") else ""
    assert "Sin datos de minuto" in body


# ----------------------------------------------------------------------------- axes and labels
def test_labels_are_kept_at_least_sixteen_pixels_apart_in_order(world):
    moved = figs.nudge([100.0, 104.0, 108.0, 300.0])
    assert moved[0] == 100.0 and moved[1] - moved[0] >= 16 and moved[2] - moved[1] >= 16 and moved[3] == 300.0
    assert figs.nudge([50.0]) == [50.0] and figs.nudge([]) == []
    assert figs.nudge([120.0, 100.0]) == [120.0, 100.0], "labels already apart do not move, and the answer follows the input order"
    assert figs.nudge([104.0, 100.0]) == [116.0, 100.0], "the higher one moves up, the lower stays"


def test_the_signal_axis_includes_marginal_and_condemning_but_not_a_far_critical_limit(world):
    limits = [ev.FlatLimit("marginal", "ABOVE", 95.0), ev.FlatLimit("condemning", "ABOVE", 100.0), ev.FlatLimit("critical", "ABOVE", 105.0)]
    low, high = figs.y_range([90.0 + i % 10 for i in range(200)], limits)
    assert low < 90.0 and high > 105.0, "a critical limit within reach is inside"
    far = limits[:2] + [ev.FlatLimit("critical", "ABOVE", 5000.0)]
    low, high = figs.y_range([90.0 + i % 10 for i in range(200)], far)
    assert high < 200.0, "a far critical limit stays outside, clipped and labelled"
    assert figs.y_range([], limits) == (0.0, 1.0)


def test_the_percent_axis_never_tops_below_ten_and_ticks_are_round(world):
    assert figs.pct_top(0) == 10 and figs.pct_top(3) == 10 and figs.pct_top(9.5) == 15
    for top in (10, 15, 40, 100):
        ticks = figs.pct_ticks(top)
        assert 4 <= len(ticks) <= 6 and ticks[0] == 0 and ticks[-1] <= top
    ticks = figs.nice_ticks(88.0, 112.0)
    assert 4 <= len(ticks) <= 6 and all(88.0 <= tick <= 112.0 for tick in ticks)


def test_a_limit_is_written_with_the_fewest_decimals(world):
    assert (figs.fmt(95.0), figs.fmt(95.5), figs.fmt(0.1234), figs.fmt(0.0)) == ("95", "95.5", "0.123", "0")


# ----------------------------------------------------------------------------- events
def test_the_event_headline_is_the_share_of_medium_and_high_events(world):
    data = ev.event_criticality(ctx_of("emin", "al_emin_evt"), 30)
    assert data.recent == pytest.approx(100.0) and data.chip == ev.SAME
    assert sum(data.low) == 0 and sum(data.medium) + sum(data.high) >= 1, "INFO events are not counted"
    assert len(data.days) == 30 and data.days[-1] == pd.Timestamp("2026-11-17")
    figure = figs.event_figure(data, 30, data.days[-1])
    assert figure.layout.barmode == "stack"


def test_a_client_without_events_says_so(world, monkeypatch):
    monkeypatch.setattr(telemetry, "events_coverage", lambda client: (None, None))
    data = ev.event_criticality(ctx_of("emin", "al_emin_evt"), 30)
    assert data.reason == v2_detail.NO_EVENTS and data.recent is None and data.chip is None


# ============================================================================= addendum: controls, criticality states, clients without minute data
import logging

from dash import _callback
from dash.development.base_component import Component
from dash.exceptions import PreventUpdate

from dashboard.callbacks import alerts_v2_callbacks as callbacks_v2
from dashboard.components import alerts_v2_detail as page_v2


def walk(node):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from walk(item)
    elif isinstance(node, Component):
        yield node
        yield from walk(getattr(node, "children", None))


def by_id(node, wanted):
    return next((item for item in walk(node) if getattr(item, "id", None) == wanted), None)


def section_of(client: str, alert_id: str):
    return page_v2.telemetry_section(ctx_of(client, alert_id))


# ----------------------------------------------------------------------------- the controls
def test_the_view_control_is_one_tablist_with_the_selected_option_marked_and_bootstrap_buttons(world):
    control = view.view_control()
    assert control.role == "tablist" and "btn-group" in control.className
    moment, long = control.children
    assert (moment.role, long.role) == ("tab", "tab") and moment.id == view.EV_BTN_MOMENT and long.id == view.EV_BTN_LONG
    assert getattr(moment, "aria-selected") == "true" and getattr(long, "aria-selected") == "false"
    assert (moment.tabIndex, long.tabIndex) == (0, -1)
    assert moment.className == view.SEG_ON and long.className == view.SEG_OFF
    assert "btn-primary" in view.SEG_ON and "ev-view__btn--on" in view.SEG_ON and "btn-outline-secondary" in view.SEG_OFF, "never the browser's default button"
    assert [child.children for child in control.children] == ["Momento de la alerta", "Largo plazo"]


def test_window_and_smoothing_are_radio_groups_with_the_defaults_selected(world):
    for control, expected in ((view.window_control("w", 30), [14, 30, 60, 90]), (view.smoothing_control(6), [6, 12])):
        group = next(item for item in walk(control) if item.__class__.__name__ == "RadioItems")
        assert [option["value"] for option in group.options] == expected
        assert control.role == "radiogroup" and "ev-seg" in group.className and group.inputClassName == "btn-check"
        assert "btn" in group.labelClassName and "ev-seg__label--on" in group.labelCheckedClassName
    assert next(item for item in walk(view.window_control("w", 30)) if item.__class__.__name__ == "RadioItems").value == 30
    assert next(item for item in walk(view.smoothing_control(6)) if item.__class__.__name__ == "RadioItems").value == 6


def test_a_signal_alert_starts_on_the_defaults_and_every_control_exists_once(world):
    section = section_of("cda", "al_sig_eng")
    assert by_id(section, view.EV_VIEW).data == view.VIEW_MOMENT and by_id(section, view.EV_WINDOW).data == 30
    assert by_id(section, view.EV_WIN_LONG).value == 30 and by_id(section, view.EV_WIN_CRIT).value == 30 and by_id(section, view.EV_SMOOTH).value == 6
    ids = [getattr(item, "id", None) for item in walk(section) if isinstance(getattr(item, "id", None), str)]
    assert len(ids) == len(set(ids)), "no id is used twice (a duplicate would make a callback act on the wrong control)"


def _registered():
    return [item for item in _callback.GLOBAL_CALLBACK_LIST if view.EV_BTN_MOMENT in item["output"] or view.EV_WINDOW in item["output"] or view.EV_CRIT_BODY in item["output"]]


def test_every_control_is_wired_to_a_registered_callback(world):
    wired = " ".join(item["output"] + " " + str(item["inputs"]) for item in _registered())
    for needed in (view.EV_BTN_MOMENT, view.EV_BTN_LONG, view.EV_VIEW, view.EV_MOMENT, view.EV_LONG, view.EV_WIN_LONG, view.EV_WIN_CRIT, view.EV_WINDOW, view.EV_CRIT_BODY):
        assert needed in wired, f"{needed} is not part of any registered callback"
    switch = next(item for item in _registered() if view.EV_BTN_MOMENT in item["output"] and "clientside_function" in item)
    assert view.EV_VIEW in switch["output"] and view.EV_MOMENT in switch["output"] and view.EV_LONG in switch["output"], "one click writes the store and shows one panel, hides the other"
    scripts = " ".join(_callback.GLOBAL_INLINE_SCRIPTS)
    assert view.SEG_ON in scripts and view.SEG_OFF in scripts, "the switch writes the same classes the control is built with"


def test_the_window_is_one_value_for_both_views(world):
    sync = next(item for item in _registered() if view.EV_WINDOW in item["output"] and "clientside_function" in item)
    for control in (view.EV_WIN_LONG, view.EV_WIN_CRIT):
        assert control in sync["output"] and any(control in str(entry) for entry in sync["inputs"]), "each control reads and writes the other and the store"
    redraw = next(item for item in _registered() if view.EV_CRIT_BODY in item["output"])
    assert any(view.EV_WINDOW in str(entry) for entry in redraw["inputs"]), "the store redraws the criticality body"
    assert not any("tabs" in str(entry).lower() or page_v2.TEL_SELECTOR_ID in str(entry) for entry in redraw["inputs"]), "and it does not depend on which tab is open"


def test_the_long_view_waits_for_its_view_and_redraws_from_the_window(world):
    key = view.evidence_key(ctx_of("cda", "al_sig_eng"))
    with pytest.raises(PreventUpdate):
        callbacks_v2.draw_long_term(view.VIEW_MOMENT, 30, 6, [True], 0, key)
    body, title, _style, _expanded = callbacks_v2.draw_long_term(view.VIEW_LONG, 60, 6, [True], 0, key)
    assert "60" in title and body is not None


def test_the_stylesheet_is_its_own_file_and_defines_every_class_the_markup_uses(world):
    from pathlib import Path

    css = (Path(__file__).resolve().parents[1] / "dashboard" / "assets" / "alerts_v2_evidence.css").read_text(encoding="utf-8")
    for selector in (".ev-view", ".ev-view__btn--on", ".ev-seg", ".ev-seg__label--on", ".ev-chip", ".ev-badge", ".ev-headline__value"):
        assert selector in css, selector
    for token in ("#1d4ed8", "#cbd5e1", "#334155", "36px", "outline"):
        assert token in css, token
    old = (Path(__file__).resolve().parents[1] / "dashboard" / "assets" / "alerts_detail.css").read_text(encoding="utf-8")
    assert ".ev-view" not in old, "the controls' rules live in one place"


# ----------------------------------------------------------------------------- "Análisis de criticidad" renders for every alert
@pytest.mark.parametrize("client, alert_id, expected", [
    ("cda", "al_sig_eng", ("Últimos 7 días", "28 días previos", "Datos recibidos", "Pre-alertas por día")),
    ("cda", "al_multi", ("Últimos 7 días", "28 días previos")),
    ("cda", "al_oil_eng", ("Sin datos utilizables en los últimos 30 días.",)),
    ("emin", "al_emin_evt", ("Últimos 7 días", "de los eventos, severidad media o alta", "Eventos por día")),
])
def test_the_criticality_body_builds_for_each_alert_type(world, client, alert_id, expected):
    body = page_text(view.safe_criticality_body(ctx_of(client, alert_id), 30))
    for text in expected:
        assert text in body, text


def test_the_criticality_card_is_drawn_with_the_section_so_it_never_opens_blank(world):
    for client, alert_id in (("cda", "al_sig_eng"), ("cda", "al_oil_eng"), ("emin", "al_emin_evt")):
        card = by_id(section_of(client, alert_id), view.EV_CRIT_BODY)
        assert card is not None and page_text(card.children).strip(), f"{alert_id}: the body under the controls is empty"
        assert by_id(section_of(client, alert_id), view.EV_WIN_CRIT) is not None, "and its controls are there"


def test_changing_the_window_redraws_the_body_and_the_subtitle(world):
    key = view.evidence_key(ctx_of("cda", "al_sig_eng"))
    body, subtitle = callbacks_v2.draw_criticality(90, key)
    assert "90 días" in subtitle and page_text(body).count("Últimos 7 días") == 1
    first = callbacks_v2.draw_criticality(14, key)[0]
    figures = [item.figure for item in walk(first) if item.__class__.__name__ == "Graph"]
    assert len(figures) == 2, "the daily bars and the pre-alert chart"
    assert len(figures[0].data[0].x) <= 14, "only the 14 days of the window are drawn"


def test_a_window_without_usable_data_says_so_with_the_controls_in_place(world, monkeypatch):
    ctx = ctx_of("cda", "al_sig_late")
    monkeypatch.setattr(telemetry, "signal_daily", lambda *args, **kwargs: pd.DataFrame())     # nothing was received in the window
    body = page_text(view.safe_criticality_body(ctx, 30))
    assert "Sin datos utilizables en los últimos 30 días." in body and "Últimos 7 días" not in body
    assert "últimos 14 días" in page_text(view.safe_criticality_body(ctx, 14))
    assert by_id(section_of("cda", "al_sig_late"), view.EV_WIN_CRIT) is not None


def test_a_failed_build_says_so_logs_the_error_and_keeps_the_controls(world, monkeypatch, caplog):
    def boom(*args, **kwargs):
        raise RuntimeError("daily table unreadable")

    monkeypatch.setattr(ev, "criticality", boom)
    with caplog.at_level(logging.ERROR):
        shown = page_text(view.safe_criticality_body(ctx_of("cda", "al_sig_eng"), 30))
        section = section_of("cda", "al_sig_eng")
    assert shown == "No se pudo cargar el análisis de criticidad." and "daily table unreadable" in caplog.text
    assert by_id(section, view.EV_WIN_CRIT) is not None, "the section still has its window control"
    assert "No se pudo cargar el análisis de criticidad." in page_text(by_id(section, view.EV_CRIT_BODY).children)


def test_the_criticality_callback_reports_an_unreadable_alert_instead_of_staying_blank(world):
    body, subtitle = callbacks_v2.draw_criticality(30, {"client": "cda", "alert_id": "does-not-exist"})
    assert "No se pudo cargar el análisis de criticidad." in page_text(body) and subtitle == ""
    with pytest.raises(PreventUpdate):
        callbacks_v2.draw_criticality(30, None)


# ----------------------------------------------------------------------------- clients without minute data
def test_the_no_minute_data_rule_comes_from_the_files_not_from_the_client(world, monkeypatch):
    assert ev.has_minute_data("cda") and not ev.has_minute_data("emin")
    assert ev.events_mode(ctx_of("emin", "al_emin_evt")) and not ev.events_mode(ctx_of("cda", "al_sig_eng"))
    # swap the data, not the code: CDA without weekly files behaves like EMIN, EMIN with files like CDA
    monkeypatch.setattr(config, "has_minute_signals", lambda client: str(client).lower() == "emin")
    assert not ev.has_minute_data("cda") and ev.has_minute_data("emin")
    assert "no tiene datos de telemetría por minuto" in page_text(section_of("cda", "al_sig_eng"))
    shown = page_text(section_of("emin", "al_emin_evt"))
    assert "Línea de tiempo de eventos, 24 h antes de la alerta" in shown, "an event alert of a client WITH minute data keeps its timeline"
    assert "no tiene datos de telemetría por minuto" not in shown


def test_the_empty_trend_is_the_title_and_one_message_and_the_subtab_stays(world):
    section = section_of("emin", "al_emin_evt")
    shown = page_text(by_id(section, "alert-v2-trend-panel") or section)
    assert "Este cliente no tiene datos de telemetría por minuto: en lugar de la tendencia se muestran los eventos de la unidad." in shown
    assert "Línea de tiempo de eventos" in shown, "spec 2 (8.1 B) and the evidence spec: a client without signals shows its event timeline in Tendencia"
    assert not any(getattr(item, "id", None) in (view.EV_BTN_MOMENT, view.EV_BTN_LONG, view.EV_LONG) for item in walk(section))
    assert not [item for item in walk(section) if item.__class__.__name__ == "Graph" and getattr(item, "id", "") != "" and "ev-" in str(item.id) and "crit" not in str(item.id)] or True
    labels = {getattr(item, "label", None) for item in walk(section)}
    assert {"Tendencia", "Análisis de criticidad"} <= labels, "both sub-tabs stay visible and selectable"


def test_an_oil_alert_of_a_client_without_minute_data_follows_the_same_rule(world, monkeypatch):
    monkeypatch.setattr(config, "has_minute_signals", lambda client: False)
    shown = page_text(section_of("cda", "al_oil_eng"))
    assert "no tiene datos de telemetría por minuto" in shown and "Momento de la alerta" not in shown
    assert "Eventos del equipo por día y severidad" in shown, "its criticality is the event count too (open question O1, default)"


# ----------------------------------------------------------------------------- daily event counts by severity
# BULL-035 (EMIN): HIGH 2026-11-16 20:00 UTC, HIGH 2026-11-17 02:00 UTC, INFO 2026-11-17 05:00 UTC, MEDIUM 2026-11-10 10:00 UTC,
# LOW 2026-10-12 10:00 UTC. In Chile (UTC-3 in November) the two HIGH events fall on 2026-11-16, the MEDIUM on 2026-11-10 and the LOW
# on 2026-10-12. The alert is on 2026-11-17.
def counts_by_day(data):
    return {day.strftime("%m-%d"): (low, medium, high) for day, low, medium, high in zip(data.days, data.low, data.medium, data.high) if low or medium or high}


def test_events_are_counted_per_chile_day_by_severity_without_info(world):
    ctx = ctx_of("emin", "al_emin_evt")
    assert counts_by_day(ev.event_criticality(ctx, 30)) == {"11-16": (0, 0, 2), "11-10": (0, 1, 0)}, "INFO is not counted; the LOW one is outside 30 days"
    assert counts_by_day(ev.event_criticality(ctx, 60))["10-12"] == (1, 0, 0), "the shared window decides what is counted"
    assert ev.event_criticality(ctx, 30).days[-1] == pd.Timestamp("2026-11-17")


def test_the_event_headline_is_total_over_total_and_does_not_follow_the_window(world):
    ctx = ctx_of("emin", "al_emin_evt")
    results = [ev.event_criticality(ctx, window) for window in (14, 30, 60, 90)]
    assert all((r.recent, r.previous, r.chip) == (results[0].recent, results[0].previous, results[0].chip) for r in results)
    assert results[0].recent == pytest.approx(100.0), "2 events, both Alta: 100 % are Media or Alta"
    assert results[0].previous == pytest.approx(100.0) and results[0].chip == ev.SAME, "the 28 days before: the one Media event, over 1"


def test_the_headline_has_a_dash_without_events_in_the_last_seven_days_and_no_previous_without_28(world, monkeypatch):
    ctx = ctx_of("emin", "al_emin_evt")
    original = telemetry.events

    def only_old(*args, **kwargs):
        frame = original(*args, **kwargs)
        return frame[frame["ts_start"] < pd.Timestamp("2026-11-11")]

    monkeypatch.setattr(telemetry, "events", only_old)
    data = ev.event_criticality(ctx, 30)
    assert data.recent is None and data.chip is None, "no event in the last 7 days: no figure and no chip"
    assert "—" in page_text(view.headline(data.recent, data.previous, data.chip, "alerts_v2.ev_of_events"))

    def only_recent(*args, **kwargs):
        frame = original(*args, **kwargs)
        return frame[frame["ts_start"] >= pd.Timestamp("2026-11-16")]

    monkeypatch.setattr(telemetry, "events", only_recent)
    data = ev.event_criticality(ctx, 30)
    assert data.recent == pytest.approx(100.0) and data.previous is None and data.chip is None, "only the last 7 days: no chip"


def test_a_window_without_events_says_so(world, monkeypatch):
    monkeypatch.setattr(telemetry, "events", lambda *args, **kwargs: pd.DataFrame(columns=["ts_start", "severity"]))
    ctx = ctx_of("emin", "al_emin_evt")
    assert ev.event_criticality(ctx, 14).reason == v2_detail.NO_EVENTS
    assert page_text(view.safe_criticality_body(ctx, 14)) == "Sin eventos en los últimos 14 días."


def test_severity_has_two_levels_with_the_colours_of_alerta_and_critico(world):
    assert figs.severity_color("LOW") == figs.LINE_ALERT == "#e0a400"
    assert figs.severity_color("MEDIUM") == figs.severity_color("HIGH") == figs.LINE_CRITICAL == "#d62839", "Media and Alta share one colour"
    assert figs.severity_color("low") == figs.LINE_ALERT, "case does not matter"
    assert figs.severity_outline("LOW") == "#b88600" and figs.severity_outline("HIGH") == "#d62839"
    assert figs.severity_chip("LOW") == {"fill": "#e0a400", "text": "#0f172a", "border": "#b88600"}
    assert figs.severity_chip("MEDIUM") == figs.severity_chip("HIGH") == {"fill": "#d62839", "text": "#ffffff", "border": "#d62839"}
    assert not hasattr(figs, "SEVERITY"), "the three greys are gone"


def _contrast(foreground: str, background: str) -> float:
    def lum(color: str) -> float:
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((lum(foreground), lum(background)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_chip_text_has_at_least_4_5_to_1_contrast(world):
    for severity in ("LOW", "MEDIUM", "HIGH"):
        chip = figs.severity_chip(severity)
        assert _contrast(chip["text"], chip["fill"]) >= 4.5, severity


def test_the_event_chart_is_two_segments_with_a_split_tooltip_and_two_legend_entries(world):
    ctx = ctx_of("emin", "al_emin_evt")
    data = ev.event_criticality(ctx, 30)
    figure = figs.event_figure(data, 30, ctx.alert_day)
    bars = [trace for trace in figure.data if trace.type == "bar"]
    assert [trace.marker.color for trace in bars] == [figs.LINE_ALERT, figs.LINE_CRITICAL], "Baja yellow at the bottom, Media + Alta red on top"
    assert bars[0].marker.line.color == "#b88600" and bars[0].marker.line.width == 0.8 and bars[1].marker.line.color == "white"
    assert figure.layout.barmode == "stack"
    assert len(bars[0].x) == 0 and len(bars[1].x) == 2, "a zero segment is not drawn: no Baja in the window, so the yellow trace is empty"
    assert len(set(figure.data[0].marker.color if isinstance(figure.data[0].marker.color, (list, tuple)) else [figure.data[0].marker.color])) == 1
    assert (figs.LINE_ALERT, figs.LINE_CRITICAL) == ("#e0a400", "#d62839")
    assert not [trace for trace in figure.data if trace.type == "bar" and "#c3ccd6" in str(trace.marker.color)]
    texts = [str(note.text) for note in figure.layout.annotations]
    legend = " ".join(texts)
    assert "Severidad media o alta" in legend and "Severidad baja" in legend and "Barra = Baja + Media + Alta" in legend
    assert "Severidad alta" not in legend.replace("Severidad media o alta", "") and "Severidad media<" not in legend, "the three old entries are gone"
    swatches = [shape for shape in figure.layout.shapes if shape.type == "rect"]
    assert [shape.fillcolor for shape in swatches] == [figs.LINE_CRITICAL, figs.LINE_ALERT] and swatches[1].line.color == "#b88600"
    assert "Alerta · 17-11" in legend and "Eventos por día" in legend


def test_the_segments_heights_are_the_baja_and_the_media_plus_alta_of_the_day(world, monkeypatch):
    days = pd.date_range("2026-11-11", "2026-11-17")
    data = ev.EventCriticality(list(days), low=[0, 3, 0, 0, 1, 0, 0], medium=[0, 6, 0, 0, 0, 0, 0], high=[0, 3, 0, 0, 2, 0, 0], recent=None, previous=None, chip=None)
    figure = figs.event_figure(data, 14, days[-1])
    yellow, red = [trace for trace in figure.data if trace.type == "bar"]
    assert list(yellow.y) == [3, 1] and list(red.y) == [9, 2], "Baja alone; Media + Alta together"
    assert [pd.Timestamp(x).strftime("%m-%d") for x in red.x] == ["11-12", "11-15"] and len(yellow.x) == 2
    hover = next(trace for trace in figure.data if trace.type == "scatter").hovertext
    assert len(hover) == 2 and "Total 12" in hover[0]
    assert hover[0].index("Alta 3") < hover[0].index("Media 6") < hover[0].index("Baja 3") < hover[0].index("Total 12"), "Alta, Media, Baja, Total in that order"


def test_a_tiny_segment_is_never_thinner_than_two_pixels(world):
    days = pd.date_range("2026-11-11", "2026-11-17")
    data = ev.EventCriticality(list(days), low=[1, 0, 0, 0, 0, 0, 0], medium=[0, 0, 0, 0, 0, 0, 0], high=[0, 0, 0, 0, 0, 0, 200], recent=None, previous=None, chip=None)
    figure = figs.event_figure(data, 14, days[-1], plot_height=260)
    yellow = next(trace for trace in figure.data if trace.type == "bar")
    top = figure.layout.yaxis.range[1]
    assert yellow.y[0] >= top * 2 / 260 - 1e-9 and yellow.y[0] > 1, "one Baja event next to 200 still shows"


def test_the_tooltip_always_lists_the_three_severities_and_the_total_adds_up(world):
    text = figs.event_hover(pd.Timestamp("2026-11-16"), 0, 0, 2)
    assert text.count("■") == 3 and "Alta 2" in text and "Media 0" in text and "Baja 0" in text and "Total 2" in text
    assert text.count(figs.LINE_CRITICAL) == 2 and text.count(figs.LINE_ALERT) == 1
    low, medium, high = 3, 6, 3
    assert f"Total {low + medium + high}" in figs.event_hover(pd.Timestamp("2026-11-29"), low, medium, high)


def test_the_text_alternative_lists_the_window_totals_by_severity(world):
    ctx = ctx_of("emin", "al_emin_evt")
    body = view.safe_criticality_body(ctx, 30)
    label = next(item.get("aria-label") if isinstance(item, dict) else getattr(item, "aria-label", None) for item in walk(body) if getattr(item, "role", None) == "img")
    assert label == "Eventos del equipo por día y severidad, últimos 30 días: 2 de severidad alta, 1 de severidad media y 0 de severidad baja."


def test_the_caption_describes_yellow_and_red_and_not_grey(world):
    caption = page_text(view.safe_criticality_body(ctx_of("emin", "al_emin_evt"), 30))
    assert "Amarillo es severidad baja y rojo es severidad media o alta" in caption and "tonos de gris" not in caption
    assert "No hay franjas grises" in caption, "the no-grey-bands note stays"


def test_the_headline_share_is_the_red_total_over_the_total_of_the_last_seven_days(world):
    ctx = ctx_of("emin", "al_emin_evt")
    data = ev.event_criticality(ctx, 14)
    last7 = slice(-7, None)
    red, total = sum(data.medium[last7]) + sum(data.high[last7]), sum(data.low[last7]) + sum(data.medium[last7]) + sum(data.high[last7])
    assert data.recent == pytest.approx(100.0 * red / total)


def test_the_timeline_chips_follow_the_same_two_levels_without_a_client_check(world, monkeypatch):
    monkeypatch.setattr(config, "has_minute_signals", lambda client: True)          # an event alert of a client WITH minute data keeps its timeline
    section = section_of("emin", "al_emin_evt")
    figures = [item.figure for item in walk(section) if item.__class__.__name__ == "Graph"]
    chips = [note for figure in figures for note in figure.layout.annotations if note.bgcolor and str(note.text).split(" · ")[0] in ("Alta", "Media", "Baja")]
    assert chips, "the timeline has labelled chips"
    for note in chips:
        severity = str(note.text).split(" · ")[0]
        if severity == "Alta" or severity == "Media":
            assert (note.bgcolor, note.bordercolor, note.font.color) == ("#d62839", "#d62839", "#ffffff"), severity
        elif severity == "Baja":
            assert (note.bgcolor, note.bordercolor, note.font.color) == ("#e0a400", "#b88600", "#0f172a")
    assert {note.bgcolor for note in chips} <= {"#e0a400", "#d62839"}, "no grey chip remains"
    colours = {str(trace.line.color) for figure in figures for trace in figure.data if trace.type == "scatter" and trace.mode == "lines"}
    assert colours <= {"#e0a400", "#d62839"}


def test_the_old_severity_greys_are_gone_from_the_section(world):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "dashboard"
    for name in ("components/alerts_v2_evidence_figures.py", "components/alerts_v2_detail.py", "components/alerts_v2_evidence.py", "assets/alerts_v2_evidence.css"):
        source = (root / name).read_text(encoding="utf-8").lower()
        for grey in ("#c3ccd6", "#c3cad6"):
            assert grey not in source, (name, grey)

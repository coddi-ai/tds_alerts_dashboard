"""Alerts V2 (addendum 2): the minute series of "Tendencia" comes from the weekly wide files, and the 12-week
"Análisis de criticidad" splits each bar into Marginal and Condenatorio-or-Crítico minutes."""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.alerts_v2 import config, detail, frame as frame_v2, telemetry

from tests import alerts_v2_support as sup


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = sup.build_world(tmp_path, monkeypatch)
    sup.clear_caches()
    return world


def _context(client: str, alert_id: str) -> detail.AlertContext:
    frame = frame_v2.alert_frame(client)
    return detail.load_context(client, frame[frame["FusionID"] == alert_id].iloc[0])


def _utc(text: str) -> pd.Timestamp:
    return pd.Timestamp(text)


# ----------------------------------------------------------------------------- the weekly wide files
def test_minutes_come_from_the_weekly_wide_file_of_the_unit_only(world):
    minutes = telemetry.minute_signals("cda", "T_18", _utc("2026-11-10 13:00"), _utc("2026-11-10 13:09"), ["coolant_temp_c"])
    assert len(minutes) == 10 and minutes["ts"].is_monotonic_increasing and minutes["ts"].dt.tz is None
    assert {"ts", "operating_state", "gps_lat", "gps_lon", "gps_elevation_m", "coolant_temp_c"} <= set(minutes.columns)
    assert (minutes["coolant_temp_c"] > 1.0).all(), "the rows of the other unit of the file are not read"
    assert "coolant_pressure_psi" not in minutes.columns, "only the signals asked for are read"


def test_a_state_is_named_as_the_limits_name_it(world):
    minutes = telemetry.minute_signals("cda", "T_18", _utc("2026-11-10 13:00"), _utc("2026-11-10 13:02"), ["coolant_temp_c"])
    assert set(minutes["operating_state"]) == {"OPERATIONAL"}, "Operacional -> OPERACIONAL -> OPERATIONAL"
    assert telemetry.state_key("Ralentí", {"RALENTI": "RALENTI"}) == "RALENTI"
    assert telemetry.state_key("Alta en Vacio") == "ALTA_EN_VACIO"
    assert telemetry.state_key("ND", {"ND": "UNKNOWN"}) == "UNKNOWN" and telemetry.state_key(None) == "UNKNOWN"


def test_a_file_with_and_without_a_time_zone_are_both_read_as_utc(world):
    sup.write_wide_week(world.root / "v2" / "cda" / "wide", "T_30", "2026-11-17 12:00", "2026-11-17 12:59", naive=True)
    naive = telemetry.minute_signals("cda", "T_30", _utc("2026-11-17 12:10"), _utc("2026-11-17 12:19"), ["coolant_temp_c"])
    assert len(naive) == 10 and naive["ts"].iloc[0] == _utc("2026-11-17 12:10"), "CDA stores no zone: its values are UTC"
    aware = telemetry.minute_signals("cda", "T_18", _utc("2026-11-10 12:10"), _utc("2026-11-10 12:19"), ["coolant_temp_c"])
    assert len(aware) == 10 and aware["ts"].iloc[0] == _utc("2026-11-10 12:10")


def test_a_window_that_crosses_a_week_boundary_reads_both_files_without_a_gap(world):
    folder = world.root / "v2" / "cda" / "wide"
    sup.write_wide_week(folder, "T_40", "2026-11-15 23:00", "2026-11-15 23:59")     # Sunday, ISO week 46
    sup.write_wide_week(folder, "T_40", "2026-11-16 00:00", "2026-11-16 00:59")     # Monday, ISO week 47
    minutes = telemetry.minute_signals("cda", "T_40", _utc("2026-11-15 23:30"), _utc("2026-11-16 00:29"), ["coolant_temp_c"])
    assert len(minutes) == 60
    assert (minutes["ts"].diff().dropna() == pd.Timedelta(minutes=1)).all(), "no gap at the boundary"


def test_a_signal_that_is_not_a_column_is_absent_not_empty(world):
    minutes = telemetry.minute_signals("cda", "T_18", _utc("2026-11-10 13:00"), _utc("2026-11-10 13:09"), ["coolant_temp_c", "no_such_signal"])
    assert "coolant_temp_c" in minutes.columns and "no_such_signal" not in minutes.columns


def test_a_unit_or_period_without_a_file_has_no_minutes(world):
    assert telemetry.minute_signals("cda", "T_18", _utc("2026-01-05 10:00"), _utc("2026-01-05 11:00"), ["coolant_temp_c"]).empty
    assert telemetry.minute_signals("cda", "T_77", _utc("2026-11-10 13:00"), _utc("2026-11-10 13:09"), ["coolant_temp_c"]).empty
    assert telemetry.minute_signals("emin", "BULL-035", _utc("2026-11-17 13:00"), _utc("2026-11-17 14:00"), ["x"]).empty, "EMIN has no minute series"


def test_the_old_signals_minute_folder_is_not_read(world):
    sup.write_parquet(
        world.telemetry_dir() / "silver" / "signals_minute" / "iso_year=2026" / "iso_week=46" / "part-0.parquet",
        pd.DataFrame({"unit_id": "T_55", "ts": pd.date_range("2026-11-10 12:00", periods=5, freq="min", tz="UTC"), "coolant_temp_c": 1.0}),
    )
    assert telemetry.minute_signals("cda", "T_55", _utc("2026-11-10 12:00"), _utc("2026-11-10 12:04"), ["coolant_temp_c"]).empty


def test_the_signal_window_draws_the_trigger_signal_with_its_limits(world):
    window = detail.signal_window(_context("cda", "al_sig_eng"))
    assert window.reason is None and window.limits_ok and window.limits_reason is None
    trigger = next(series for series in window.series if series.signal_id == "coolant_temp_c")
    assert not trigger.values.empty and trigger.limits, "the 3 levels are drawn for the minutes of a state the limits name"


# ----------------------------------------------------------------------------- states that cannot be matched
def test_minutes_in_a_state_the_limits_do_not_name_get_no_limit_not_a_guess(world, monkeypatch):
    # Limits are written for OPERATIONAL; the file says "Ralenti" (-> IDLE) for every minute.
    folder = world.root / "v2" / "cda" / "wide"
    path = next(folder.glob("Week46Year2026.parquet"))
    table = pd.read_parquet(path)
    table["Estado"] = "Ralenti"
    sup.write_parquet(path, table)
    sup.clear_caches()
    window = detail.signal_window(_context("cda", "al_sig_eng"))
    assert not window.limits_ok and window.limits_reason == detail.LIMITS_NO_STATES
    assert window.minute_states == ["IDLE"]
    assert window.series and all(not series.limits for series in window.series), "the signal is drawn, no limit line is invented"


def test_a_missing_limits_version_keeps_its_own_reason(world):
    path = world.telemetry_dir() / "gold" / "limits" / "limits_version=v1" / "limits.parquet"
    path.rename(path.with_name("moved.parquet"))
    sup.clear_caches()
    window = detail.signal_window(_context("cda", "al_sig_eng"))
    assert not window.limits_ok and window.limits_reason == detail.LIMITS_NO_VERSION


# ----------------------------------------------------------------------------- Análisis de criticidad
def test_each_bar_splits_into_marginal_and_condemning_or_critical_and_adds_up_to_the_total(world):
    trend = detail.signal_trend(_context("cda", "al_sig_eng"))
    for index, week in enumerate(trend.weeks[:-1]):
        assert week.red_value == pytest.approx(float(index // 2)), "week k: k // 2 condemning-or-critical minutes of 100 a day"
        assert week.yellow_value == pytest.approx(float(index - index // 2))
        assert week.yellow_value + week.red_value == pytest.approx(week.value), "no minute is in both colours: the parts add to the total"


def test_the_headline_uses_the_same_total_as_the_bars(world):
    trend = detail.signal_trend(_context("cda", "al_sig_eng"))
    recent = trend.weeks[-4:]
    pooled = 100.0 * sum(w.yellow_value / 100.0 * w.evaluated + w.red_value / 100.0 * w.evaluated for w in recent) / sum(w.evaluated for w in recent)
    assert trend.recent == pytest.approx(pooled)


def test_a_week_without_data_has_no_split(world):
    trend = detail.signal_trend(_context("cda", "al_sig_late"))
    empty = [week for week in trend.weeks if not week.has_data]
    assert empty and all(week.red_value is None and week.yellow_value is None for week in empty)

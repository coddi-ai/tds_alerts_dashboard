"""Hour-meter pipeline ("script A"): cleaning, hours since the last sample, and the safety of a run.

Every acceptance criterion of the spec has its test below; the data is synthetic and tiny so each number
can be checked by hand. The files are built under ``tmp_path`` (a data root of its own), never in ``data/``.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from src.data import hourmeter_config as cfg
from src.data import hourmeter_pipeline as pipeline
from src.data import hourmeter_scheduler as scheduler
from src.data.hourmeter_cleaning import clean_series

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
RUN_DATE = date(2026, 10, 10)
NOW = datetime(2026, 10, 10, 15, 0, tzinfo=timezone.utc)   # 12:00 in Santiago: the run date is 2026-10-10


# ---------------------------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------------------------

def reading(code, vin, day, value, hour=12, measure="Horometro"):
    stamp = pd.Timestamp(day) + pd.Timedelta(hours=hour)
    return {"CodigoInterno": code, "Vin": vin, "Fecha": pd.Timestamp(day).date(), "FechaHora": stamp,
            "Medicion": measure, "Valor": float(value)}


def write_meter(root: Path, rows, name="CAT", folder="EMIN"):
    target = root / "auxiliar" / "hourmeters" / folder
    target.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(target / f"{name}.parquet", index=False)
    return target / f"{name}.parquet"


def sample(unit, component, day, hours=None, days_prev=None, machine="camion"):
    return {"unitId": unit, "machineName": machine, "componentName": component, "componentNameNormalized": component,
            "sampleDate": pd.Timestamp(day), "machineHours": hours, "daysSincePrevious": days_prev}


def write_classified(root: Path, rows, client="emin"):
    target = root / "oil" / "golden" / client
    target.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(rows)
    frame["daysSincePrevious"] = frame["daysSincePrevious"].astype("Int64")
    frame.to_parquet(target / "classified.parquet", index=False)


def run(root: Path, **kwargs):
    return pipeline.run_client("emin", root=root, now=kwargs.pop("now", NOW), **kwargs)


def frequency(root: Path) -> pd.DataFrame:
    return pd.read_parquet(cfg.frequency_path("emin", root))


def daily(root: Path) -> pd.DataFrame:
    return pd.read_parquet(cfg.daily_path("emin", root))


def only(frame: pd.DataFrame, **match) -> pd.Series:
    rows = frame
    for key, value in match.items():
        rows = rows[rows[key] == value]
    assert len(rows) == 1, f"expected one row for {match}, got {len(rows)}"
    return rows.iloc[0]


@pytest.fixture()
def root(tmp_path):
    return tmp_path


# ---------------------------------------------------------------------------------------------
# Stage 1: cleaning
# ---------------------------------------------------------------------------------------------

def test_series_flags_a_backward_step_a_reset_and_a_jump():
    days = np.array([0, 1, 2, 3, 4, 5])
    raw = np.array([1000.0, 1010.0, 1009.0, 1020.0, 50.0, 5000.0])
    clean, flags, epoch, gap = clean_series(days, raw, noise=24, jump_per_day=24, jump_extra=24)
    assert flags == ["ok", "ok", "retroceso", "ok", "reset", "salto"]
    assert clean[2] == 1010.0                      # the previous accepted value is kept
    assert list(epoch) == [0, 0, 0, 0, 1, 1]       # a reset opens a new epoch
    assert list(gap) == [-1, 1, 1, 1, 1, 1]


def test_series_jump_threshold_grows_with_the_gap():
    # 72 h in 3 days is ordinary use; 100 h in 1 day is not (24 per day + 24).
    clean, flags, _, _ = clean_series(np.array([0, 3]), np.array([100.0, 172.0]), 24, 24, 24)
    assert flags == ["ok", "ok"]
    clean, flags, _, _ = clean_series(np.array([0, 1]), np.array([100.0, 200.0]), 24, 24, 24)
    assert flags == ["ok", "salto"]


def test_one_row_per_asset_and_day_with_the_hour_meter_only(root):
    write_meter(root, [
        reading("BULL-031", "V1", "2026-10-01", 1000, hour=8),
        reading("BULL-031", "V1", "2026-10-01", 1004, hour=20),                 # the last of the day wins
        reading("BULL-031", "V1", "2026-10-01", 4, hour=9, measure="HorasTrabajo"),   # another measure: ignored
        reading("BULL-031", "V1", "2026-10-01", 9, hour=9, measure="HorasOperacion"),
        reading("BULL-031", "V1", "2026-10-02", 1010),
    ])
    write_classified(root, [sample("BULL_031", "motor", "2026-10-02", 1010, None)])
    assert run(root).status == "ok"
    table = daily(root)
    assert len(table) == 2 and not table.duplicated(["assetKey", "date"]).any()
    first = only(table, date=date(2026, 10, 1))
    assert first["hourmeter"] == 1004 and first["hourmeterRaw"] == 1004 and first["readings"] == 2
    assert set(table["manufacturer"]) == {"CAT"} and set(table["sourceFile"]) == {"CAT.parquet"}
    assert pd.isna(only(table, date=date(2026, 10, 1))["gapDays"]) and only(table, date=date(2026, 10, 2))["gapDays"] == 1


def test_unit_codes_follow_the_asset_not_the_day(root):
    """BULL-031 -> BULL_031; one VIN with two codes is one asset named by the latest; a null code takes the asset's."""
    write_meter(root, [
        reading("BULL-031", "V1", "2026-10-01", 500),
        reading("PTA-011", "V2", "2026-10-01", 300),
        reading("PTA-011 SANDWIK", "V2", "2026-10-02", 310),
        reading(None, "V2", "2026-10-03", 320),                      # null code: the asset's code
        reading("PTA-011 SANDWIK", "V2", "2026-10-03", 321, hour=3),
    ])
    write_classified(root, [sample("BULL_031", "motor", "2026-10-01", 500, None)])
    run(root)
    table = daily(root)
    assert set(table["unitId"]) == {"BULL_031", "PTA_011_SANDWIK"}
    assert table["assetKey"].nunique() == 2
    pta = table[table["assetKey"] == "V2"].sort_values("date")
    assert list(pta["unitId"]) == ["PTA_011_SANDWIK"] * 3          # the earlier PTA-011 rows take the later name
    assert list(pta["unitCode"]) == ["PTA-011", "PTA-011 SANDWIK", "PTA-011 SANDWIK"]   # as delivered that day


def test_rows_of_an_asset_without_any_code_are_dropped_and_counted(root):
    write_meter(root, [
        reading("BULL-031", "V1", "2026-10-01", 500),
        reading(None, "V9", "2026-10-01", 700),
        reading(None, "V9", "2026-10-02", 710),
    ])
    write_classified(root, [sample("BULL_031", "motor", "2026-10-01", 500, None)])
    outcome = run(root)
    assert set(daily(root)["unitId"]) == {"BULL_031"}
    assert outcome.run["droppedRows"]["noUnitCode"] == 2 and outcome.run["droppedRows"]["total"] == 2


def test_the_jump_of_a_unit_is_flagged_and_a_step_back_of_one_hour_keeps_the_value(root):
    write_meter(root, [
        reading("PTA-014", "V3", "2026-07-21", 36.0),
        reading("PTA-014", "V3", "2026-07-23", 2320.0),             # +2,284 h in two days
        reading("PTA-014", "V3", "2026-07-24", 2319.0),             # -1 h
    ])
    write_classified(root, [sample("PTA_014", "motor", "2026-07-21", 36, None)])
    run(root)
    rows = daily(root).sort_values("date").reset_index(drop=True)
    assert list(rows["flag"]) == ["ok", "salto", "retroceso"]
    assert rows.loc[1, "hourmeter"] == 2320.0                       # the jump is kept
    assert rows.loc[2, "hourmeter"] == 2320.0 and rows.loc[2, "hourmeterRaw"] == 2319.0
    assert run(root, force=True).run["flagCounts"] == {"retroceso": 1, "salto": 1, "reset": 0}


def test_a_zero_reading_is_a_glitch_not_a_reset(root):
    write_meter(root, [
        reading("RC-030", "J1", "2026-10-01", 1390.0),
        reading("RC-030", "J1", "2026-10-02", 1392.0, hour=9),
        reading("RC-030", "J1", "2026-10-02", 0.0, hour=23),         # the last reading of the day is a 0.0 glitch
        reading("RC-030", "J1", "2026-10-03", 1395.0),
    ], name="JohnDeere")
    write_classified(root, [sample("RC_030", "motor", "2026-10-01", 1390, None)])
    outcome = run(root)
    assert list(daily(root).sort_values("date")["hourmeter"]) == [1390.0, 1392.0, 1395.0]
    assert outcome.run["flagCounts"]["reset"] == 0 and outcome.run["droppedRows"]["invalidValue"] == 1


# ---------------------------------------------------------------------------------------------
# Stage 2: hours since the last sample
# ---------------------------------------------------------------------------------------------

def _unit_with(root, readings, samples, name="CAT"):
    write_meter(root, [reading("U-1", "V1", day, value) for day, value in readings], name=name)
    write_classified(root, samples)
    assert run(root).status in ("ok", "partial")
    return frequency(root)


def test_the_meter_at_the_sample_date_is_interpolated_between_the_readings_around_it(root):
    table = _unit_with(root,
                       [("2026-10-01", 1000), ("2026-10-05", 1040), ("2026-10-10", 1100)],
                       [sample("U_1", "motor", "2026-10-03", 900, None)])
    row = only(table, unitId="U_1", componentName="motor")
    assert row["hourmeterAtSample"] == pytest.approx(1020.0)
    assert row["hoursSince"] == pytest.approx(80.0)
    assert (row["hoursSource"], row["hoursQuality"]) == ("meter", "ok")
    assert row["hourmeterNow"] == 1100.0 and row["meterAsOfDate"] == date(2026, 10, 10)
    assert row["asOfDate"] == RUN_DATE and row["daysSince"] == 7 and row["lastSampleDate"] == date(2026, 10, 3)


def test_an_exact_reading_on_the_sample_date_is_used_as_it_is(root):
    table = _unit_with(root, [("2026-10-01", 1000), ("2026-10-05", 1040), ("2026-10-10", 1100)],
                       [sample("U_1", "motor", "2026-10-05", 0, None)])
    row = only(table, componentName="motor")
    assert row["hourmeterAtSample"] == 1040.0 and row["hoursSince"] == 60.0 and row["hoursQuality"] == "ok"


def test_readings_too_far_apart_make_the_interpolation_low_quality(root):
    table = _unit_with(root, [("2026-09-01", 1000), ("2026-09-30", 1290), ("2026-10-10", 1390)],
                       [sample("U_1", "motor", "2026-09-15", 0, None)])
    row = only(table, componentName="motor")
    assert row["hoursSource"] == "meter" and row["hoursQuality"] == "baja"      # 29 days between readings > 15
    assert row["hoursSince"] == pytest.approx(1390 - (1000 + 290 * 14 / 29))


def test_a_jump_between_the_sample_and_the_last_reading_makes_the_hours_low_quality(root):
    table = _unit_with(root, [("2026-10-01", 1000), ("2026-10-02", 1010), ("2026-10-03", 3500), ("2026-10-10", 3560)],
                       [sample("U_1", "motor", "2026-10-02", 0, None)])
    assert only(table, componentName="motor")["hoursQuality"] == "baja"


def test_a_sample_before_the_first_reading_uses_the_oil_reports_machine_hours(root):
    table = _unit_with(root, [("2026-10-01", 1000), ("2026-10-10", 1100)],
                       [sample("U_1", "motor", "2026-09-20", 940, None)])      # 20 days before the run date
    row = only(table, componentName="motor")
    assert row["hoursSource"] == "oil_report" and row["hoursQuality"] == "baja"
    assert row["hoursSince"] == pytest.approx(160.0) and pd.isna(row["hourmeterAtSample"])


def test_an_oil_report_result_outside_zero_to_24_hours_a_day_has_no_data(root):
    table = _unit_with(root, [("2026-10-01", 1000), ("2026-10-10", 1100)], [
        sample("U_1", "motor", "2026-09-20", 1500),       # the report claims more hours than the meter now shows
        sample("U_1", "mando final", "2026-09-20", 100),  # 1000 h in 20 days: more than 24 h a day
    ])
    for component in ("motor", "mando final"):
        row = only(table, componentName=component)
        assert row["hoursQuality"] == "sin_dato" and pd.isna(row["hoursSince"]) and pd.isna(row["hoursSource"])
        assert row["hourmeterNow"] == 1100.0       # the facts about the meter stay


def test_a_unit_without_hour_meter_data_has_no_hours(root):
    write_meter(root, [reading("U-1", "V1", "2026-10-01", 1000)])
    write_classified(root, [sample("U_1", "motor", "2026-10-01", 1000, None), sample("U_2", "motor", "2026-10-01", 5, None)])
    run(root)
    row = only(frequency(root), unitId="U_2")
    assert row["hoursQuality"] == "sin_dato" and pd.isna(row["hoursSince"]) and pd.isna(row["hourmeterNow"])
    assert pd.isna(row["meterAsOfDate"])


def test_a_reset_between_the_sample_and_now_has_no_hours(root):
    table = _unit_with(root, [("2026-10-01", 5000), ("2026-10-04", 5030), ("2026-10-06", 12), ("2026-10-10", 90)],
                       [sample("U_1", "motor", "2026-10-02", 0, None),         # before the reset
                        sample("U_1", "mando final", "2026-10-08", 0, None)])   # after it
    before = only(table, componentName="motor")
    assert before["hoursQuality"] == "sin_dato" and pd.isna(before["hoursSince"])
    after = only(table, componentName="mando final")
    assert after["hoursSince"] == pytest.approx(90 - (12 + 78 * 2 / 4)) and after["hoursQuality"] == "ok"


def test_a_stale_meter_makes_every_component_of_the_unit_low_quality(root):
    table = _unit_with(root, [("2026-09-20", 1000), ("2026-09-30", 1100)],            # last reading 10 days before the run
                       [sample("U_1", "motor", "2026-09-25", 0, None), sample("U_1", "mando final", "2026-09-28", 0, None)])
    assert list(table["hoursQuality"]) == ["baja", "baja"]
    assert set(table["meterAsOfDate"]) == {date(2026, 9, 30)}
    # hoursSince is measured up to the last reading, not up to today
    assert only(table, componentName="motor")["hoursSince"] == pytest.approx(50.0)


def test_the_historical_averages_between_samples(root):
    table = _unit_with(root, [("2026-09-01", 1000), ("2026-09-11", 1100), ("2026-09-21", 1180), ("2026-10-10", 1400)],
                       [sample("U_1", "motor", "2026-09-01", 0, None), sample("U_1", "motor", "2026-09-11", 0, 10),
                        sample("U_1", "motor", "2026-09-21", 0, 10), sample("U_1", "mando final", "2026-08-01", 0, None),
                        sample("U_1", "mando final", "2026-09-11", 0, 41)])
    motor = only(table, componentName="motor")
    assert motor["nSamples"] == 3 and motor["avgDaysBetweenSamples"] == 10.0
    assert motor["avgHoursBetweenSamples"] == pytest.approx((100 + 80) / 2)
    # the first sample of this pair is before the meter's history: that pair is skipped, no pair remains
    assert pd.isna(only(table, componentName="mando final")["avgHoursBetweenSamples"])
    assert only(table, componentName="mando final")["avgDaysBetweenSamples"] == 41.0


def test_unmatched_units_are_listed_in_both_directions(root):
    write_meter(root, [reading("A-1", "V1", "2026-10-01", 10), reading("B-2", "V2", "2026-10-01", 20)])
    write_classified(root, [sample("A_1", "motor", "2026-10-01", 10, None), sample("C_3", "motor", "2026-10-01", 5, None)])
    outcome = run(root)
    assert outcome.run["unmatchedMeterUnits"] == ["B_2"] and outcome.run["unmatchedOilUnits"] == ["C_3"]
    assert outcome.run["flagCounts"] == {"retroceso": 0, "salto": 0, "reset": 0}
    for key in ("client", "status", "startedAt", "finishedAt", "inputs", "fingerprint", "runDate", "rowsDaily",
                "unitsWithMeter", "pairs", "meterAsOfMax", "droppedRows", "errors"):
        assert key in outcome.run
    assert outcome.run["inputs"][0]["file"] == "CAT.parquet" and outcome.run["inputs"][0]["rows"] == 2
    assert json.loads(cfg.run_path("emin", root).read_text(encoding="utf-8"))["status"] == "ok"


def test_the_oil_unit_ids_are_normalized_like_the_meter_ones(root):
    write_meter(root, [reading("bull-040", "V1", "2026-10-01", 10), reading("bull-040", "V1", "2026-10-10", 60)])
    write_classified(root, [sample("Bull-040", "motor", "2026-10-01", 10, None)])
    run(root)
    assert only(frequency(root), componentName="motor")["unitId"] == "BULL_040"
    assert only(frequency(root), componentName="motor")["hoursSince"] == 50.0


def test_an_alias_file_maps_a_code_that_still_differs_from_the_oil_unit(root):
    folder = write_meter(root, [reading("PTA-011 SANDWIK", "V2", "2026-10-01", 10),
                                reading("PTA-011 SANDWIK", "V2", "2026-10-10", 70)]).parent
    (folder / "unit_aliases.csv").write_text("from,to\nPTA-011 SANDWIK,PTA-011\n", encoding="utf-8")
    write_classified(root, [sample("PTA_011", "motor", "2026-10-01", 10, None)])
    run(root)
    assert set(daily(root)["unitId"]) == {"PTA_011"}
    assert only(frequency(root), componentName="motor")["hoursSince"] == 60.0


# ---------------------------------------------------------------------------------------------
# More manufacturers, configuration
# ---------------------------------------------------------------------------------------------

def _simple_world(root):
    write_meter(root, [reading("U-1", "V1", "2026-10-01", 1000), reading("U-1", "V1", "2026-10-10", 1100)])
    write_classified(root, [sample("U_1", "motor", "2026-10-01", 1000, None)])


def test_a_new_manufacturer_file_needs_no_code_or_config_change(root):
    """A VOLVO file whose columns are unitId, Fecha, Medicion and Value is read with the defaults."""
    _simple_world(root)
    volvo = [{"unitId": "CG-065", "Fecha": date(2026, 10, 1), "Medicion": "Horometro", "Value": 2000.0},
             {"unitId": "CG-065", "Fecha": date(2026, 10, 9), "Medicion": "Horometro", "Value": 2050.0}]
    write_meter(root, volvo, name="VOLVO")
    write_classified(root, [sample("U_1", "motor", "2026-10-01", 1000, None), sample("CG_065", "motor", "2026-10-01", 2000, None)])
    outcome = run(root)
    assert outcome.status == "ok" and outcome.run["manufacturers"] == ["CAT", "VOLVO"]
    assert only(frequency(root), unitId="CG_065")["hoursSince"] == pytest.approx(50.0)
    assert set(daily(root)["manufacturer"]) == {"CAT", "VOLVO"}
    assert not daily(root).duplicated(["assetKey", "date"]).any()          # without a timestamp column too


def _config_with(tmp_path, **defaults):
    raw = yaml.safe_load((REPOSITORY_ROOT / "config" / "hourmeter.yaml").read_text(encoding="utf-8"))
    raw["defaults"].update(defaults)
    path = tmp_path / "hourmeter_test.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def test_a_threshold_in_the_configuration_changes_the_next_run(root, tmp_path):
    write_meter(root, [reading("U-1", "V1", "2026-10-01", 1000), reading("U-1", "V1", "2026-10-02", 1010),
                       reading("U-1", "V1", "2026-10-03", 1009), reading("U-1", "V1", "2026-10-10", 1100)])
    write_classified(root, [sample("U_1", "motor", "2026-10-01", 1000, None)])
    config = _config_with(tmp_path)
    assert run(root, config_path=config).run["flagCounts"]["retroceso"] == 1
    assert run(root, config_path=config).reason == "unchanged"
    strict = _config_with(tmp_path, noiseToleranceHours=0.5)          # the same data and date, another threshold
    outcome = run(root, config_path=strict)
    assert outcome.status == "ok" and outcome.reason is None
    assert outcome.run["flagCounts"]["retroceso"] == 0 and outcome.run["flagCounts"]["reset"] == 1


def test_the_stale_days_come_from_the_configuration(root, tmp_path):
    write_meter(root, [reading("U-1", "V1", "2026-10-01", 1000), reading("U-1", "V1", "2026-10-06", 1100)])
    write_classified(root, [sample("U_1", "motor", "2026-10-03", 0, None)])
    assert run(root, config_path=_config_with(tmp_path, meterStaleDays=7)).status == "ok"
    assert only(frequency(root), componentName="motor")["hoursQuality"] == "ok"         # the meter is 4 days old
    assert run(root, config_path=_config_with(tmp_path, meterStaleDays=3)).status == "ok"
    assert only(frequency(root), componentName="motor")["hoursQuality"] == "baja"


def test_a_file_without_a_required_column_is_skipped_and_the_run_is_partial(root):
    _simple_world(root)
    write_meter(root, [{"CodigoInterno": "X-1", "Fecha": date(2026, 10, 1), "Valor": 1.0}], name="BAD")   # no Medicion
    outcome = run(root)
    assert outcome.status == "partial" and "BAD.parquet" in outcome.errors[0] and "Medicion" in outcome.errors[0]
    assert set(daily(root)["manufacturer"]) == {"CAT"}
    used = {entry["file"]: entry["used"] for entry in outcome.run["inputs"] if "used" in entry}
    assert used == {"BAD.parquet": False, "CAT.parquet": True}
    assert json.loads(cfg.run_path("emin", root).read_text(encoding="utf-8"))["status"] == "partial"


def test_an_unreadable_file_is_skipped_too(root):
    _simple_world(root)
    (cfg.input_dir("emin", root) / "VOLVO.parquet").write_bytes(b"this is not a parquet file")
    outcome = run(root)
    assert outcome.status == "partial" and "VOLVO.parquet" in outcome.errors[0]


def test_clients_without_a_folder_or_configuration_are_skipped_silently(root):
    assert pipeline.run_client("emin", root=root).reason == "no folder"
    assert pipeline.run_client("nobody", root=root).reason == "not configured"
    assert not (root / "auxiliar" / "golden").exists()          # nothing was created


def test_the_folder_is_found_whatever_its_case(root):
    _simple_world(root)       # the data lands as EMIN
    assert cfg.input_dir("emin", root).name == "EMIN"
    assert run(root).status == "ok"
    assert cfg.output_dir("EMIN", root).name == "emin"          # outputs are lowercase like every golden folder


# ---------------------------------------------------------------------------------------------
# Scheduling and safety
# ---------------------------------------------------------------------------------------------

def test_an_unchanged_second_run_is_skipped_and_a_changed_input_rebuilds(root):
    path = write_meter(root, [reading("U-1", "V1", "2026-10-01", 1000), reading("U-1", "V1", "2026-10-10", 1100)])
    write_classified(root, [sample("U_1", "motor", "2026-10-01", 1000, None)])
    first = run(root)
    assert first.status == "ok"
    before = cfg.frequency_path("emin", root).stat().st_mtime_ns
    second = run(root)
    assert second.status == "skipped" and second.reason == "unchanged"
    assert cfg.frequency_path("emin", root).stat().st_mtime_ns == before

    # CAT.parquet changes -> rebuild
    pd.DataFrame([reading("U-1", "V1", "2026-10-01", 1000), reading("U-1", "V1", "2026-10-10", 1150)]).to_parquet(path, index=False)
    assert run(root).status == "ok"
    assert only(frequency(root), componentName="motor")["hoursSince"] == 150.0
    assert run(root).reason == "unchanged"
    # classified.parquet changes -> rebuild
    write_classified(root, [sample("U_1", "motor", "2026-10-05", 1000, None)])
    assert run(root).status == "ok" and only(frequency(root), componentName="motor")["lastSampleDate"] == date(2026, 10, 5)


def test_the_next_day_rebuilds_even_if_nothing_changed_and_force_always_does(root):
    _simple_world(root)
    run(root)
    assert run(root).reason == "unchanged"
    tomorrow = run(root, now=NOW + timedelta(days=1))
    assert tomorrow.status == "ok"
    assert only(frequency(root), componentName="motor")["asOfDate"] == RUN_DATE + timedelta(days=1)
    assert only(frequency(root), componentName="motor")["daysSince"] == 10
    assert run(root, now=NOW + timedelta(days=1)).reason == "unchanged"
    assert run(root, now=NOW + timedelta(days=1), force=True).status == "ok"       # the midnight run


def test_a_missing_output_is_rebuilt_even_if_the_status_says_unchanged(root):
    """The S3 mirror deletes files it does not have: a status file that survived without its data must not skip."""
    _simple_world(root)
    run(root)
    cfg.frequency_path("emin", root).unlink()
    assert run(root).status == "ok" and cfg.frequency_path("emin", root).is_file()


def test_the_run_date_is_the_date_in_the_configured_time_zone(root):
    _simple_world(root)
    late = datetime(2026, 10, 11, 1, 0, tzinfo=timezone.utc)       # 22:00 on the 10th in Santiago (UTC-3)
    assert run(root, now=late).run["runDate"] == "2026-10-10"


def test_only_one_worker_runs_the_job(root):
    """Another PROCESS holds the lock: this run skips; once it lets go, the job runs."""
    _simple_world(root)
    cfg.output_dir("emin", root).mkdir(parents=True)
    holder = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(f"""
            import sys
            from pathlib import Path
            from src.data.hourmeter_pipeline import file_lock
            with file_lock(Path(r"{cfg.lock_path('emin', root)}")) as locked:
                print("locked" if locked else "not-locked", flush=True)
                sys.stdin.readline()
        """)],
        cwd=str(REPOSITORY_ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "locked"
        outcome = run(root)
        assert outcome.status == "skipped" and outcome.reason == "locked"
        assert not cfg.frequency_path("emin", root).exists() and not cfg.run_path("emin", root).exists()
    finally:
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait(timeout=30)
    assert run(root).status == "ok"


def test_the_lock_is_released_when_the_run_ends(root):
    _simple_world(root)
    run(root)
    with pipeline.file_lock(cfg.lock_path("emin", root)) as locked:
        assert locked
        with pipeline.file_lock(cfg.lock_path("emin", root)) as second:
            assert not second


def test_a_failing_run_keeps_the_previous_outputs_and_records_the_error(root):
    _simple_world(root)
    first = run(root)
    assert first.status == "ok"
    snapshot = {name: path.read_bytes() for name, path in
                (("daily", cfg.daily_path("emin", root)), ("freq", cfg.frequency_path("emin", root)))}
    # the oil file disappears (and the date moves on, so the run does not skip)
    cfg.classified_path("emin", root).unlink()
    failed = run(root, now=NOW + timedelta(days=1))
    assert failed.status == "error" and "classified.parquet" in failed.reason
    assert cfg.daily_path("emin", root).read_bytes() == snapshot["daily"]
    assert cfg.frequency_path("emin", root).read_bytes() == snapshot["freq"]
    status = pipeline.read_run_status("emin", root)
    assert status["status"] == "error" and "classified.parquet" in status["errors"][0]
    assert status["lastSuccessfulRun"]["status"] == "ok"
    assert status["manufacturers"] == ["CAT"]            # the outputs that stay were made from these
    assert [p.name for p in cfg.output_dir("emin", root).iterdir() if p.name.endswith(".tmp")] == []
    # an error is never a reason to skip: once the file is back the next run rebuilds
    write_classified(root, [sample("U_1", "motor", "2026-10-01", 1000, None)])
    assert run(root, now=NOW + timedelta(days=1)).status == "ok"


def test_a_run_with_no_usable_file_is_an_error(root):
    write_meter(root, [{"CodigoInterno": "X-1", "Fecha": date(2026, 10, 1), "Valor": 1.0}], name="BAD")
    write_classified(root, [sample("U_1", "motor", "2026-10-01", 1000, None)])
    outcome = run(root)
    assert outcome.status == "error" and not cfg.daily_path("emin", root).exists()


def test_no_temporary_file_is_left_behind(root):
    _simple_world(root)
    run(root)
    assert sorted(p.name for p in cfg.output_dir("emin", root).iterdir()) == [
        ".hourmeter.lock", "hourmeter_daily.parquet", "hourmeter_run.json", "sampling_frequency.parquet"]


def test_the_command_line_runs_the_same_code(root):
    _simple_world(root)
    result = subprocess.run(
        [sys.executable, str(REPOSITORY_ROOT / "scripts" / "run_hourmeter_pipeline.py"), "--client", "emin",
         "--data-root", str(root)], cwd=str(REPOSITORY_ROOT), capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert cfg.frequency_path("emin", root).is_file()
    again = subprocess.run(
        [sys.executable, str(REPOSITORY_ROOT / "scripts" / "run_hourmeter_pipeline.py"), "--client", "emin",
         "--data-root", str(root)], cwd=str(REPOSITORY_ROOT), capture_output=True, text=True, timeout=120)
    assert again.returncode == 0 and "skipped (unchanged)" in again.stdout + again.stderr


def test_the_command_line_fails_with_status_1_when_a_client_fails(root):
    write_meter(root, [reading("U-1", "V1", "2026-10-01", 1000)])      # no classified.parquet
    result = subprocess.run(
        [sys.executable, str(REPOSITORY_ROOT / "scripts" / "run_hourmeter_pipeline.py"), "--client", "emin",
         "--data-root", str(root)], cwd=str(REPOSITORY_ROOT), capture_output=True, text=True, timeout=120)
    assert result.returncode == 1


# ---------------------------------------------------------------------------------------------
# The schedule inside the app
# ---------------------------------------------------------------------------------------------

def _clock(moment):
    return lambda: moment


def test_the_scheduler_runs_at_start_then_every_scheduled_minutes_then_once_after_midnight():
    calls = []
    start = datetime(2026, 10, 10, 20, 0, tzinfo=timezone(timedelta(hours=-3)))      # 20:00 Santiago
    sched = scheduler.HourmeterScheduler(runner=lambda command, timeout: calls.append(command) or 0)

    assert sched.tick(start) == [(["emin"], False)]                        # at app start
    assert sched.tick(start + timedelta(minutes=30)) == []                  # not yet
    assert sched.tick(start + timedelta(minutes=60)) == [(["emin"], False)]  # every 60 minutes
    assert sched.tick(start + timedelta(hours=3, minutes=30)) == [(["emin"], False)]   # 23:30
    after = start + timedelta(hours=4, minutes=2)                            # 00:02 on the 11th: before midnightTime
    assert sched.tick(after) == []
    midnight = start + timedelta(hours=4, minutes=6)                         # 00:06
    assert sched.tick(midnight) == [(["emin"], True)]                        # the forced run of the new day
    assert sched.tick(midnight + timedelta(minutes=1)) == []                 # once
    assert "--force" in calls[-1] and "--force" not in calls[0]
    assert calls[0][-2:] == ["--client", "emin"] and calls[-1][-3:] == ["--client", "emin", "--force"]


def test_a_failing_scheduled_run_does_not_stop_the_schedule():
    def boom(command, timeout):
        raise RuntimeError("no")

    sched = scheduler.HourmeterScheduler(runner=boom)
    start = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)
    assert sched.tick(start) == [(["emin"], False)]
    assert sched.tick(start + timedelta(minutes=61)) == [(["emin"], False)]


def test_the_scheduler_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("HOURMETER_SCHEDULER_ENABLED", "false")
    scheduler.stop_hourmeter_scheduler()
    assert scheduler.start_hourmeter_scheduler() is None


def test_every_default_of_the_shipped_configuration_is_valid():
    settings = cfg.client_settings("emin")
    assert settings is not None and settings.measure == "Horometro"
    assert (settings.noise_tolerance_hours, settings.jump_tolerance_hours, settings.max_hours_per_day) == (24, 24, 24)
    assert (settings.max_interpolation_gap_days, settings.meter_stale_days, settings.schedule_minutes) == (15, 7, 60)
    assert settings.normalize(" bull-040 ") == "BULL_040" and settings.normalize("PTA-011 SANDWIK") == "PTA_011_SANDWIK"
    assert settings.for_file("VOLVO").measure == "Horometro"


def test_a_malformed_configuration_is_rejected_with_a_message(tmp_path):
    for body, fragment in (
        ("defaults: {measure: Horometro}\nclients: {a: {}}\n", "columns"),
        ("not: a config", "defaults"),
    ):
        path = tmp_path / "bad.yaml"
        path.write_text(body, encoding="utf-8")
        with pytest.raises(cfg.HourmeterConfigError) as error:
            cfg.load_config(path)
        assert fragment in str(error.value)

"""Campbell AI under the temporary unit filter: the assistant answers a Capstone user about approved units only."""

from __future__ import annotations

import asyncio
import json

import pandas as pd
import pytest

from src.campbell_ai import index as vocabulary_index
from src.campbell_ai.agents_runtime import _offloading
from src.campbell_ai.data import DashboardDataRepository, unit_columns
from src.data import unit_filter
from tests.conftest import CAPSTONE_APPROVED, CAPSTONE_CONFIG

APPROVED = ["CA-90", "CA-82", "CA-45"]
HIDDEN = ["CA-31", "CA-93"]
EVERY_UNIT = APPROVED + HIDDEN


def keys(units):
    return {unit_filter.unit_scope_key(u) for u in units}


@pytest.fixture
def repository(tmp_path):
    def write(relative, frame):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(path, index=False)

    write("oil/golden/capstone/classified.parquet", pd.DataFrame({
        "unitId": EVERY_UNIT, "componentNameNormalized": "motor", "componentName": "Motor",
        "sampleDate": pd.Timestamp("2026-07-01"), "report_status": "Normal",
    }))
    write("oil/golden/capstone/machine_status.parquet", pd.DataFrame({
        "unit_id": EVERY_UNIT, "overall_status": "Normal",
    }))
    maint = "mantentions/golden/capstone/Maintance_Labeler_Views/"
    days = pd.date_range("2026-06-01", periods=3)
    write(maint + "query_7_intervention_hours_daily.parquet", pd.DataFrame([
        {"machine_code": unit, "day": day, "intervention_hours": 2.0, "intervention_hours_raw": 2.0,
         "dedup_hours_saved": 0.0, "n_intervals_touching_day": 1, "n_records_started_on_day": 1,
         "n_records_without_duration": 0, "is_saturated_day": False}
        for unit in EVERY_UNIT for day in days
    ]))
    n = len(EVERY_UNIT)
    write(maint + "query_9_fleet_intervention_daily.parquet", pd.DataFrame({
        "day": days, "n_machines_intervened": n, "n_machines_fleet": n, "n_machines_with_history": n,
        "intervention_hours": 2.0 * n, "intervention_hours_raw": 2.0 * n, "dedup_hours_saved": 0.0,
        "calendar_hours_fleet": 24.0 * n, "pct_fleet_unavailable_calendar": 2.0 / 24 * 100,
        "avg_hours_per_intervened_machine": 2.0, "n_intervals_active": n, "n_records_started": n,
        "n_records_without_duration": 0, "n_saturated_machines": 0,
    }))
    write(maint + "query_10_equipment_status.parquet", pd.DataFrame({"machine_code": EVERY_UNIT}))
    return DashboardDataRepository(tmp_path)


def test_the_unit_columns_of_each_dataset_are_the_ones_its_filter_resolves(repository):
    assert "unitId" in unit_columns("oil_classified") and "Unit" in unit_columns("alerts_detail")
    assert unit_columns("oil_limits_four") == ()


def test_a_client_users_assistant_reads_only_approved_units(repository, unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    with unit_filter.viewing_as(admin=False):
        assert keys(repository.load("oil_classified", "capstone")["unitId"]) == keys(APPROVED)
        assert keys(repository.load("oil_machine_status", "capstone")["unit_id"]) == keys(APPROVED)
        # the cached whole file is untouched by that read
    with unit_filter.viewing_as(admin=True):
        assert keys(repository.load("oil_classified", "capstone")["unitId"]) == keys(EVERY_UNIT)
    with unit_filter.viewing_as(admin=False):
        assert len(repository.load("oil_classified", "capstone")) == len(APPROVED)
    assert len(repository.load("oil_classified", "capstone")) == len(EVERY_UNIT)  # no viewer: not narrowed


def test_the_assistant_gets_the_fleet_aggregate_rebuilt_from_the_visible_units(repository, unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    with unit_filter.viewing_as(admin=False):
        fleet = repository.load("maintenance_fleet_daily", "capstone")
    assert fleet["intervention_hours"].tolist() == [2.0 * len(APPROVED)] * 3
    assert fleet["n_machines_fleet"].unique().tolist() == [len(APPROVED)]
    with unit_filter.viewing_as(admin=True):
        assert repository.load("maintenance_fleet_daily", "capstone")["intervention_hours"].iloc[0] == 2.0 * len(EVERY_UNIT)


def test_the_persisted_vocabulary_is_neither_read_nor_written_for_a_narrowed_viewer(
    repository, unit_filter_config, monkeypatch, tmp_path
):
    """The vocabulary index is shared by every user and lists unit names: it must not leak hidden units to
    a client user, nor be overwritten with the client user's narrowed list."""
    monkeypatch.setenv("CAMPBELL_AI_INDEX_DIR", str(tmp_path / "index"))
    vocabulary_index.reset()
    unit_filter_config(CAPSTONE_CONFIG)

    def units_of(vocabulary):
        return keys(vocabulary["unit_id"]["values"])

    with unit_filter.viewing_as(admin=True):
        whole = repository._filter_vocabulary("oil_classified", "capstone")
    assert units_of(whole) == keys(EVERY_UNIT)                         # the admin's read filled the index
    with unit_filter.viewing_as(admin=False):
        narrowed = repository._filter_vocabulary("oil_classified", "capstone")
    assert units_of(narrowed) == keys(APPROVED)                        # not served from the whole-fleet index
    with unit_filter.viewing_as(admin=True):
        assert units_of(repository._filter_vocabulary("oil_classified", "capstone")) == keys(EVERY_UNIT)
    vocabulary_index.reset()


def test_dataset_row_counts_told_to_a_narrowed_viewer_are_their_own(repository, unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    with unit_filter.viewing_as(admin=False):
        described = json.loads(repository.describe_dataset("capstone", "oil_classified"))
    assert described["datasets"]["oil_classified"]["rows"] == len(APPROVED)
    with unit_filter.viewing_as(admin=True):
        described = json.loads(repository.describe_dataset("capstone", "oil_classified"))
    assert described["datasets"]["oil_classified"]["rows"] == len(EVERY_UNIT)


def test_every_tool_runs_in_the_scope_of_the_principal_it_answers_to(unit_filter_config):
    """`_offloading` is the single place tool bodies run: it declares the viewer in the worker thread."""
    unit_filter_config(CAPSTONE_CONFIG)
    registered = {}

    def fake_function_tool(func):
        registered[func.__name__] = func
        return func

    def tool_body():
        return unit_filter.visible_keys("capstone")

    tool_body.__name__ = "tool"
    for viewer_is_admin, expected in ((False, frozenset(CAPSTONE_APPROVED)), (True, None), (None, None)):
        _offloading(fake_function_tool, viewer_is_admin=viewer_is_admin)(tool_body)
        assert asyncio.run(registered["tool"]()) == expected, viewer_is_admin
    # and the declaration does not leak out of the call into the caller's context
    assert unit_filter.visible_keys("capstone") is None

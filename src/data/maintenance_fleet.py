"""Query 9 (the fleet-day maintenance aggregate) rebuilt for a smaller fleet.

Query 9 of the maintenance views is already summed over the whole fleet and has no unit column, so a unit
filter (`src/data/unit_filter.py`) cannot be applied to it. Query 7 is the same data one row per equipment and
day, and query 9 is its per-day aggregate (checked on the Capstone export: hours, machine counts and the
calendar denominator reproduce exactly), so for a viewer who only sees some units the aggregate is rebuilt from
the equipment-day rows of those units. Shared by the dashboard loaders and the Campbell AI repository.
"""

from __future__ import annotations

import pandas as pd


def rebuild_fleet_daily(
    observed: pd.DataFrame, hours_daily: pd.DataFrame, fleet_size: int
) -> pd.DataFrame:
    """Query 9 as it would read for a smaller fleet: the day rows of ``observed`` with every figure
    recomputed from the equipment-day rows of ``hours_daily`` (query 7).

    Query 9 is already summed over the whole fleet, so a unit filter cannot be applied to it. Query 7 is
    the same data one row per equipment and day, and query 9 is its per-day aggregate (checked on the
    Capstone export: hours, machine counts and the calendar denominator reproduce exactly), so the
    aggregate is rebuilt from the units that may be shown. ``observed`` keeps its days (including the
    ones with no intervention); ``fleet_size`` is the number of equipment in the scope.
    """
    result = observed.copy()
    daily = hours_daily.copy() if hours_daily is not None else pd.DataFrame()
    if not daily.empty and {"day", "machine_code", "intervention_hours"}.issubset(daily.columns):
        daily["day"] = pd.to_datetime(daily["day"], errors="coerce")
        hours = pd.to_numeric(daily["intervention_hours"], errors="coerce").fillna(0.0)
        daily = daily.assign(_hours=hours, _active=hours.gt(0))
        grouped = daily.groupby("day")

        def total(column: str) -> pd.Series:
            if column not in daily.columns:
                return pd.Series(0.0, index=grouped.size().index)
            return grouped[column].apply(lambda values: pd.to_numeric(values, errors="coerce").fillna(0).sum())

        sums = pd.DataFrame({
            "intervention_hours": grouped["_hours"].sum(),
            "intervention_hours_raw": total("intervention_hours_raw"),
            "dedup_hours_saved": total("dedup_hours_saved"),
            "n_machines_intervened": grouped["_active"].sum(),
            "n_intervals_active": total("n_intervals_touching_day"),
            "n_records_started": total("n_records_started_on_day"),
            "n_records_without_duration": total("n_records_without_duration"),
            "n_saturated_machines": total("is_saturated_day"),
        })
    else:
        sums = pd.DataFrame(columns=[
            "intervention_hours", "intervention_hours_raw", "dedup_hours_saved", "n_machines_intervened",
            "n_intervals_active", "n_records_started", "n_records_without_duration", "n_saturated_machines",
        ])
        sums.index = pd.DatetimeIndex([], name="day")

    days = pd.to_datetime(result["day"], errors="coerce")
    aligned = sums.reindex(days).fillna(0.0)
    aligned.index = result.index
    for column in aligned.columns:
        if column in result.columns:
            result[column] = aligned[column]
    for column in ("n_machines_intervened", "n_intervals_active", "n_records_started",
                   "n_records_without_duration", "n_saturated_machines"):
        if column in result.columns:
            result[column] = result[column].round().astype("int64")

    calendar = float(fleet_size) * 24.0
    if "n_machines_fleet" in result.columns:
        result["n_machines_fleet"] = int(fleet_size)
    if "n_machines_with_history" in result.columns:
        result["n_machines_with_history"] = int(fleet_size)
    if "calendar_hours_fleet" in result.columns:
        result["calendar_hours_fleet"] = calendar
    if "pct_fleet_unavailable_calendar" in result.columns:
        result["pct_fleet_unavailable_calendar"] = (
            result["intervention_hours"] / calendar * 100.0 if calendar > 0 else 0.0
        )
    if "avg_hours_per_intervened_machine" in result.columns:
        intervened = result["n_machines_intervened"].where(result["n_machines_intervened"] > 0)
        result["avg_hours_per_intervened_machine"] = (result["intervention_hours"] / intervened).fillna(0.0)
    return result

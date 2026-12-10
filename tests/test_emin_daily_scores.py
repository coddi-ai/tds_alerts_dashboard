"""The framework-free reader of `coddi.emin.daily-scores.v1` and the shared Puntos de Riesgo thresholds."""

import json
import subprocess
import sys

import pytest

from shared.risk_thresholds import (
    GREEN, RED, YELLOW, RiskThresholds, count_zones, from_condition_model, get_risk_thresholds,
    risk_thresholds_override, zone_of,
)
from shared.severity import classify_condition_level
from src.data.emin_daily_scores import (
    CONTRACT, ESTIMATED, NO_EVIDENCE, OBSERVED, DailyScoresNotFound, DailyScoresRunMismatch, InvalidDailyScores,
    list_available_days, read_daily_scores, row_status,
)

RUN = "20261209T0000-0300-" + "d" * 64
OTHER_RUN = "20261209T0000-0300-" + "e" * 64


def _row(unit, day="2026-12-08", **values):
    row = {"unit": unit, "day": day, "points": 0, "rank": 1, "has_observation": False, "estimated": False,
           "alert_points": 0, "event_points": 0, "oil_points": 0}
    row.update(values)
    return row


def _write(root, folder_day, rows=None, **overrides):
    day = folder_day
    payload = {"contract": CONTRACT, "day": folder_day, "cutoff": "2026-12-09T03:00:00+00:00", "run": RUN,
               "evidence_as_of": "2026-12-09T18:00:35+00:00",
               "scores": rows if rows is not None else [
                   _row("CT-1", day, points=21, has_observation=True),
                   _row("CT-2", day, points=4, estimated=True),
                   _row("CT-3", day)]}
    payload.update(overrides)
    folder = root / "fleet_history" / "golden" / "emin" / "daily_scores" / f"day={folder_day}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "scores.json").write_text(json.dumps(payload), encoding="utf-8")


def test_day_present_returns_rows_and_metadata(tmp_path):
    _write(tmp_path, "2026-12-08")
    scores = read_daily_scores("2026-12-08", tmp_path)
    assert (scores.day, scores.run, scores.cutoff) == ("2026-12-08", RUN, "2026-12-09T03:00:00+00:00")
    assert scores.evidence_as_of == "2026-12-09T18:00:35+00:00"
    assert [row["unit"] for row in scores.rows] == ["CT-1", "CT-2", "CT-3"]  # published order
    assert scores.counts() == {OBSERVED: 1, ESTIMATED: 1, NO_EVIDENCE: 1}


def test_available_days_are_listed_oldest_first(tmp_path):
    for day in ("2026-12-08", "2026-12-01", "2026-12-07"):
        _write(tmp_path, day)
    (tmp_path / "fleet_history" / "golden" / "emin" / "daily_scores" / "day=2026-12-02").mkdir()  # no scores.json
    (tmp_path / "fleet_history" / "golden" / "emin" / "daily_scores" / "notes").mkdir()
    assert list_available_days(tmp_path) == ["2026-12-01", "2026-12-07", "2026-12-08"]
    assert list_available_days(tmp_path / "missing") == []


def test_missing_day_is_reported(tmp_path):
    _write(tmp_path, "2026-12-08")
    with pytest.raises(DailyScoresNotFound):
        read_daily_scores("2026-12-05", tmp_path)


@pytest.mark.parametrize("overrides", [
    {"contract": "coddi.emin.daily-scores.v2"},
    {"contract": None},
    {"day": "2026-12-07"},
    {"run": "not-a-run"},
    {"scores": {"CT-1": {}}},
])
def test_invalid_contract_or_header_is_rejected(tmp_path, overrides):
    _write(tmp_path, "2026-12-08", **overrides)
    with pytest.raises(InvalidDailyScores):
        read_daily_scores("2026-12-08", tmp_path)


def test_unit_set_is_validated(tmp_path):
    _write(tmp_path, "2026-12-08", rows=[_row("CT-1"), _row("CT-1")])
    with pytest.raises(InvalidDailyScores):
        read_daily_scores("2026-12-08", tmp_path)
    _write(tmp_path, "2026-12-08")
    with pytest.raises(InvalidDailyScores):
        read_daily_scores("2026-12-08", tmp_path, expected_units={"CT-1", "CT-2"})
    assert len(read_daily_scores("2026-12-08", tmp_path, expected_units={"CT-1", "CT-2", "CT-3"}).rows) == 3


def test_run_mismatch_is_reported_and_match_passes(tmp_path):
    _write(tmp_path, "2026-12-08")
    with pytest.raises(DailyScoresRunMismatch):
        read_daily_scores("2026-12-08", tmp_path, expected_run=OTHER_RUN)
    assert read_daily_scores("2026-12-08", tmp_path, expected_run=RUN).run == RUN


def test_null_is_missing_not_zero(tmp_path):
    _write(tmp_path, "2026-12-08", rows=[_row("CT-1", points=None, has_observation=True, oil_points=None)])
    row = read_daily_scores("2026-12-08", tmp_path).rows[0]
    assert row["points"] is None and row["oil_points"] is None
    assert row["has_observation"] is True


def test_both_flags_false_is_no_evidence_even_with_zero_points(tmp_path):
    _write(tmp_path, "2026-12-08", rows=[_row("CT-1", points=0)])
    row = read_daily_scores("2026-12-08", tmp_path).rows[0]
    assert row["points"] == 0 and (row["has_observation"], row["estimated"]) == (False, False)
    assert row_status(row) == NO_EVIDENCE


def test_both_flags_true_reads_as_observed(tmp_path):
    _write(tmp_path, "2026-12-08", rows=[_row("CT-1", has_observation=True, estimated=True)])
    row = read_daily_scores("2026-12-08", tmp_path).rows[0]
    assert (row["has_observation"], row["estimated"]) == (True, True)  # both flags are kept as published
    assert row_status(row) == OBSERVED


def test_flags_are_required_on_every_row(tmp_path):
    row = _row("CT-1")
    del row["estimated"]
    _write(tmp_path, "2026-12-08", rows=[row])
    with pytest.raises(InvalidDailyScores):
        read_daily_scores("2026-12-08", tmp_path)


def test_day_argument_cannot_escape_the_tree(tmp_path):
    with pytest.raises(InvalidDailyScores):
        read_daily_scores("../2026-12-08", tmp_path)


def test_reader_does_not_import_the_ui_framework():
    code = ("import sys; import src.data.emin_daily_scores, shared.risk_thresholds; "
            "bad = [m for m in ('dash', 'dash_bootstrap_components', 'plotly', 'flask') if m in sys.modules]; "
            "sys.exit(1 if bad else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


# ── Shared thresholds and the zone rule ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("x, y, zone", [
    (10, 10, GREEN), (10.1, 5, YELLOW), (5, 10.1, YELLOW), (28.9, 28.9, YELLOW), (29, 0, RED), (0, 29, RED),
    (0, 0, GREEN), (29, 29, RED), (100, 3, RED),
])
def test_zone_rule_on_the_boundaries(x, y, zone):
    assert zone_of(x, y) == zone


def test_zone_counts_add_up_to_the_number_of_units():
    points = [(10, 10), (10.1, 5), (28.9, 28.9), (29, 0), (0, 29)]
    counts = count_zones(points)
    assert counts == {GREEN: 1, YELLOW: 2, RED: 2} and sum(counts.values()) == len(points)


def test_changing_the_shared_thresholds_moves_zones_and_classifier_together():
    assert get_risk_thresholds() == RiskThresholds(10, 29)
    assert (zone_of(20, 20), classify_condition_level(20)) == (YELLOW, "alert")
    with risk_thresholds_override(RiskThresholds(green_max=5, red_min=15)):
        assert (zone_of(20, 20), classify_condition_level(20)) == (RED, "critical")
        assert (zone_of(7, 7), classify_condition_level(7)) == (YELLOW, "alert")
        assert (zone_of(5, 5), classify_condition_level(5)) == (GREEN, "monitor")
    assert (zone_of(20, 20), classify_condition_level(20)) == (YELLOW, "alert")


def test_published_thresholds_win_over_the_constants():
    published = from_condition_model({"alert_threshold": 6, "threshold": 20})
    assert (published.green_max, published.red_min) == (5, 20)
    assert from_condition_model(None) == get_risk_thresholds()
    assert from_condition_model({"alert_threshold": "x", "threshold": 20}) == get_risk_thresholds()
    assert classify_condition_level(8, 6, 20) == "alert"  # explicit values still take precedence


def test_invalid_thresholds_are_refused():
    for green, red in ((29, 10), (-1, 5), (float("nan"), 5)):
        with pytest.raises(ValueError):
            RiskThresholds(green, red)

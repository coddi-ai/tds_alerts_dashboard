"""EMIN historical package, delivery of 2026-12-10: weekly bars, heat map, "+n pts", published bands.

The three evidence pieces switch on by the producer's field (``weekly_scores``, ``group_week_counts``,
``group_points``) and keep the "En desarrollo" placeholder when the loaded package lacks it. Everything
is drawn as published; nothing is derived.
"""

import copy

import pytest

from dashboard.components import emin_evidence, emin_fleet, emin_unit
from dashboard.components.emin_unit import evidence_top, unit_summary, unit_weekly
from shared.risk_thresholds import RiskThresholds, from_condition_model, get_risk_thresholds
from src.data.emin_historical import InvalidHistoricalBundle, _validate_condition_model
from test_emin_history_redesign import _classes, _props, _text, _unit_report


def _week(week, alert, event, oil, observed=7, estimated=0, partial=False, points="sum"):
    total = round(alert + event + oil, 6) if points == "sum" else points
    return {"week": week, "week_start": "2026-01-01", "alert_points": alert, "event_points": event,
            "oil_points": oil, "points": total, "observed_days": observed, "estimated_days": estimated,
            "no_evidence_days": 0, "partial": partial}


def _with_fields(report):
    view = report["units"]["CT-226"]
    view["weekly_scores"] = [
        _week("2026-W45", 1.0, 3.0, 0.0), _week("2026-W46", 0.0, 12.0, 0.0, estimated=2, observed=5),
        _week("2026-W47", 0, 0, 0, observed=0, points=None),
        _week("2026-W48", 2.0, 4.0, 1.0, observed=3, partial=True)]
    view["group_week_counts"] = {"Rodado / Neumáticos": {"2026-W40": {"alert": 1, "event": 2},
                                                        "2026-W41": {"oil": 1}, "2026-W48": {"event": 7}},
                                 "Seguridad / Frenos": {"2026-W44": {"alert": 2}, "2026-W45": {"event": 6}}}
    view["group_intervention_weeks"] = {"Rodado / Neumáticos": ["2026-W41", "2026-W32"]}
    view["ungrouped_week_counts"] = {"2026-W46": {"alert": 1}}
    view["group_points"] = {"Rodado / Neumáticos": 3.03, "Seguridad / Frenos": 0.01}
    view["ungrouped_domain_points"] = {"Tribología": 0.07, "Alertas sin dominio asignado": 0.24}
    return report


# ── weekly bars ──────────────────────────────────────────────────────────────────────────────────
def test_weekly_bars_stack_the_three_sources_and_show_gaps_and_partial_weeks():
    view = _with_fields(_unit_report())["units"]["CT-226"]
    weeks = ["2026-W44", "2026-W45", "2026-W46", "2026-W47", "2026-W48"]
    lane = emin_evidence.weekly_bars(view, weeks)
    bars = _classes(lane, "eh-wbar")
    assert [_props(bar)["style"]["gridColumn"] for bar in bars] == [3, 4, 5, 6]  # same grid as the lanes
    assert len(_classes(bars[1], "eh-wbar__part")) == 1  # only the event part is > 0 in W46
    assert "eh-wbar--gap" in _props(bars[2])["className"] and _classes(bars[2], "eh-wbar__part") == []
    assert "eh-wbar--partial" in _props(bars[3])["className"]
    first = [_props(part)["style"] for part in _classes(bars[0], "eh-wbar__part")]
    assert [style["background"] for style in first] == ["#0f4c81", "#7a4fb5"]  # alerts then events, oil is 0
    assert "2 días estimados" in _props(bars[1])["title"] and "semana parcial" in _props(bars[3])["title"]
    assert "sin días observados" in _props(bars[2])["title"]


def test_weekly_bar_scale_is_the_highest_weekly_mean_rounded_up_and_has_no_threshold():
    assert emin_evidence._axis_top(7.1) == 10 and emin_evidence._axis_top(12.0) == 15
    assert emin_evidence._axis_top(15.01) == 20 and emin_evidence._axis_top(0) == 5  # no fixed floor for a threshold
    view = _with_fields(_unit_report())["units"]["CT-226"]
    lane = emin_evidence.weekly_bars(view, ["2026-W45", "2026-W46"])
    heights = [float(_props(part)["style"]["height"].rstrip("%")) for part in _classes(lane, "eh-wbar__part")]
    assert max(heights) == pytest.approx(12 / 15 * 100, abs=0.01)
    assert "29" not in _text(lane)


def test_unit_weekly_keeps_the_placeholder_until_the_package_carries_weekly_scores():
    report = _unit_report()
    assert _classes(unit_weekly(report, "CT-226"), "eh-ghost--bars")
    live = unit_weekly(_with_fields(report), "CT-226")
    assert not _classes(live, "eh-ghost--bars") and _classes(live, "eh-lane--bars")
    assert "promedio de puntos diarios" in _text(live)


# ── heat map ─────────────────────────────────────────────────────────────────────────────────────
def test_heat_map_counts_alerts_events_and_oil_and_marks_interventions():
    top = evidence_top(_with_fields(_unit_report()), "CT-226")
    assert not _classes(top, "eh-ghost--heatmap")
    by_week = {}
    for cell in _classes(top, "eh-heat"):
        by_week.setdefault(_props(cell)["title"].split(" · ")[0], []).append(cell)
    tires_w40 = next(c for c in by_week["2026-W40"] if _text(c) == "3")  # 1 alert + 2 events
    assert "eh-heat--2" in _props(tires_w40)["className"]            # steps: 1, 2-4, 5-9, 10+
    assert _props(tires_w40)["title"] == "2026-W40 · Rodado / Neumáticos · 3 registros"
    assert [_props(c)["title"].split(" · ")[0] for c in _classes(top, "eh-heat--marked")] == ["2026-W32", "2026-W41"]
    assert any("Intervención del grupo" in _props(c)["title"] for c in _classes(top, "eh-heat--marked"))


def test_heat_map_rows_are_the_recurring_groups_plus_a_muted_ungrouped_row():
    view = _with_fields(_unit_report())["units"]["CT-226"]
    view["group_weeks"] = {"Rodado / Neumáticos": ["2026-W40", "2026-W41", "2026-W48"],
                           "Seguridad / Frenos": ["2026-W44", "2026-W45"], "Solo una vez": ["2026-W10"]}
    heat = emin_evidence.heat_map(view, ["2026-W40", "2026-W41", "2026-W44", "2026-W45", "2026-W46", "2026-W48"],
                                  emin_unit._month_row(["2026-W40"]), 2)
    labels = [_text(node) for node in _classes(heat, "eh-lane__label--group")]
    assert labels == ["Rodado / Neumáticos", "Seguridad / Frenos", "Sin grupo"]
    assert len(_classes(heat, "eh-lane--muted")) == 1
    assert emin_evidence.heat_map({"group_weeks": {}}, [], None, 2) is None  # no counts published: placeholder stays


def test_heat_bucket_boundaries():
    assert [emin_evidence._bucket(n) for n in (1, 2, 4, 5, 9, 10, 231)] == [1, 2, 2, 3, 3, 4, 4]


# ── "+n pts" ─────────────────────────────────────────────────────────────────────────────────────
def test_highlights_show_group_points_and_the_ungrouped_remainder():
    summary = unit_summary(_with_fields(_unit_report()), "CT-226")
    chips = [_text(chip) for chip in _classes(summary, "eh-chip--points")]
    assert chips[:2] == ["+3.0 pts", "+<0.1 pts"] and chips[2] == "+0.3 pts"  # last one is "Sin grupo"
    assert not _classes(summary, "eh-chip--ghost")
    assert "Sin grupo" in _text(summary) and "Tribología +0.1" in _text(summary)
    assert "aporte de cada grupo al Promedio histórico diario" in _text(summary)


def test_highlights_keep_the_ghost_chip_without_group_points():
    summary = unit_summary(_unit_report(), "CT-226")
    assert len(_classes(summary, "eh-chip--ghost")) == 2 and not _classes(summary, "eh-chip--points")


def test_a_group_missing_from_group_points_keeps_its_ghost_chip():
    report = _with_fields(_unit_report())
    del report["units"]["CT-226"]["group_points"]["Seguridad / Frenos"]
    summary = unit_summary(report, "CT-226")
    assert len(_classes(summary, "eh-chip--ghost")) == 1 and len(_classes(summary, "eh-chip--points")) == 2


# ── published bands, latest week, provenance ─────────────────────────────────────────────────────
def test_bands_fields_win_over_the_compatible_thresholds_and_the_constants():
    assert from_condition_model({"bands": {"green_max": 8, "red_min": 25}, "alert_threshold": 11, "threshold": 29}) \
        == RiskThresholds(green_max=8, red_min=25)
    assert from_condition_model({"bands": None, "alert_threshold": 11, "threshold": 29}) == RiskThresholds(10, 29)
    assert from_condition_model({"bands": {"green_max": 30, "red_min": 20}}) == get_risk_thresholds()  # invalid
    assert from_condition_model({"bands": {"green_max": True, "red_min": 29}}) == get_risk_thresholds()


def test_derived_scatter_uses_the_latest_fields_before_computing_from_daily_rows():
    report = _unit_report()
    report["rows"][0]["comparison"] = {"current_average": None, "previous_average": 4.0, "latest_average": 16.2,
                                       "latest_bucket": "2026-W49", "latest_days": 5}
    daily = [{"unit": "CT-226", "day": "2026-11-10", "points": 99, "has_observation": True, "estimated": False}]
    row = emin_fleet.derived_scatter_model(report, daily)["rows"][0]
    assert (row["x_week"], row["x_days"], row["current"]["points"]) == ("2026-W49", 5, 16.2)
    del report["rows"][0]["comparison"]["latest_average"]
    assert emin_fleet.derived_scatter_model(report, daily)["rows"][0]["x_week"] == "2026-W46"  # computed fallback


DIGEST = "a" * 64


def _model(**provenance):
    base = {"run_id": "alert-run", "sha256": DIGEST, "manifest_sha256": DIGEST, "cutoff": "2026-12-09",
            "alerts_rows": 789, "coverage_limitations": ["maintenance_classification"],
            "detail_version": "v", "history_basis": "retrospective_occurrence_date"}
    base.update(provenance)
    row = {"unit": "CT-1", "historical_points": 1.0, "current": {"level": "monitor", "movement": "stable", "points": 1,
                                                                   "changes": [], "active": []},
           "weeks": [], "source_dates": {}}
    model = {"version": 2, "threshold": 29, "alert_threshold": 11, "rows": [row], "provenance": dict(base)}
    report = {"rows": [{"unit": "CT-1"}], "cutoff": {"week": "2026-W50", "cutoff": "2026-12-09"}}
    return model, base, report


def test_current_provenance_without_the_retired_base_package_fields_is_accepted():
    model, manifest, report = _model()
    _validate_condition_model(model, dict(manifest), report)


@pytest.mark.parametrize("change", [{"run_id": "other"}, {"sha256": "x"}, {"cutoff": "2026-12-08"},
                                    {"preview": "yes"}, {"alerts_rows": -1}, {"source_columns_sha256": "short"},
                                    {"base_package_files_sha256": {"daily.json": DIGEST}}])
def test_provenance_fields_that_are_present_are_still_checked(change):
    model, manifest, report = _model()
    if "run_id" in change or "sha256" in change or "cutoff" in change:
        model["provenance"].update(change)  # model disagrees with the manifest
    else:
        model["provenance"].update(change)
        manifest.update(change)
    with pytest.raises(InvalidHistoricalBundle):
        _validate_condition_model(model, dict(manifest), report)


def test_base_package_run_is_checked_only_when_the_model_carries_it():
    model, manifest, report = _model()
    manifest["base_package_run"] = "run-x"
    _validate_condition_model(model, dict(manifest), report)  # the model does not name one: nothing to compare
    model["provenance"]["base_package_run"] = "run-y"
    with pytest.raises(InvalidHistoricalBundle, match="base_package_run"):
        _validate_condition_model(model, dict(manifest), report)


@pytest.mark.parametrize("field, wrong", [("run_id", "other-run"), ("sha256", "b" * 64), ("manifest_sha256", "c" * 64),
                                          ("cutoff", "2026-12-08")])
def test_a_required_provenance_field_that_disagrees_is_named_with_expected_and_found(field, wrong):
    model, manifest, report = _model()
    model["provenance"][field] = wrong
    with pytest.raises(InvalidHistoricalBundle) as caught:
        _validate_condition_model(model, dict(manifest), report)
    message = str(caught.value)
    assert f"provenance.{field}" in message and repr(wrong) in message and repr(manifest[field]) in message


def test_provenance_version_other_than_2_loads_with_a_warning_and_absent_is_accepted(caplog):
    import logging
    from src.data.emin_historical import _check_provenance_version
    for model, warns in (({"provenance_version": 2}, False), ({}, False), ({"provenance_version": 3}, True),
                         ({"provenance": {"provenance_version": 1}}, True)):
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            _check_provenance_version(model, "run-x")
        assert any("provenance_version=" in r.getMessage() and "run-x" in r.getMessage() for r in caplog.records) is warns

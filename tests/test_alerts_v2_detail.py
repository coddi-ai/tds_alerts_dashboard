"""Alerts V2 (spec 2): technique badges, the detail context, the telemetry windows and the 12-week trend."""

from __future__ import annotations

import pandas as pd
import pytest

from src.data.alerts_v2 import detail, frame as frame_v2, status, telemetry

from tests import alerts_v2_support as sup


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = sup.build_world(tmp_path, monkeypatch)
    sup.clear_caches()
    return world


def _row(client: str, alert_id: str) -> pd.Series:
    frame = frame_v2.alert_frame(client)
    return frame[frame["FusionID"] == alert_id].iloc[0]


def _context(client: str, alert_id: str) -> detail.AlertContext:
    return detail.load_context(client, _row(client, alert_id))


def _status_rows(*pairs, basis="SIGNALS"):
    return pd.DataFrame([{"date": pd.Timestamp(day), "status": state, "evidence_basis": basis} for day, state in pairs])


# ----------------------------------------------------------------------------- telemetry badge rules
def test_status_values_map_to_the_three_states_and_sin_datos():
    assert [status.from_component_status(v) for v in ("NORMAL", "WARNING", "ABNORMAL")] == [status.NORMAL, status.ALERT, status.ABNORMAL]
    for unusable in ("INSUFFICIENT_DATA", None, "", float("nan")):
        assert status.from_component_status(unusable) == status.NO_DATA


def test_a_telemetry_triggered_alert_never_reads_normal_or_sin_datos():
    kwargs = dict(trigger_source="TELEMETRY", alert_day="2026-11-10")
    for rows in (_status_rows(("2026-11-10", "NORMAL")), _status_rows(("2026-11-10", "INSUFFICIENT_DATA")), None):
        high = status.telemetry_badge(severity="HIGH", status_rows=rows, **kwargs)
        other = status.telemetry_badge(severity="MEDIUM", status_rows=rows, **kwargs)
        assert (high.state, other.state) == (status.ABNORMAL, status.ALERT)
        assert high.basis == "severity" and not high.only_events and high.is_trigger
    kept = status.telemetry_badge(severity="LOW", status_rows=_status_rows(("2026-11-10", "ABNORMAL")), **kwargs)
    assert kept.state == status.ABNORMAL and kept.basis == "component_status", "a worse table value is never lowered"


def test_an_oil_triggered_alert_reads_the_table_of_its_day_and_marks_events_only():
    normal_events = status.telemetry_badge(trigger_source="OIL", severity="HIGH", alert_day="2026-11-10",
                                           status_rows=_status_rows(("2026-11-10", "NORMAL"), basis="EVENTS"))
    assert normal_events.state == status.NORMAL and normal_events.only_events and not normal_events.is_trigger
    normal_signals = status.telemetry_badge(trigger_source="OIL", severity="HIGH", alert_day="2026-11-10",
                                            status_rows=_status_rows(("2026-11-10", "NORMAL")))
    assert normal_signals.state == status.NORMAL and not normal_signals.only_events
    no_row = status.telemetry_badge(trigger_source="OIL", severity="HIGH", alert_day="2026-11-10", status_rows=None)
    assert no_row.state == status.NO_DATA, "no row is Sin datos, never Normal"


def test_corroboration_takes_the_worst_status_on_the_corroborating_days():
    rows = _status_rows(("2026-11-08", "NORMAL"), ("2026-11-09", "WARNING"), ("2026-11-10", "NORMAL"))
    badge = status.telemetry_badge(trigger_source="OIL", severity="LOW", alert_day="2026-11-10", status_rows=rows,
                                   corroborated=True, corroboration_days=[pd.Timestamp("2026-11-08"), pd.Timestamp("2026-11-09")])
    assert badge.state == status.ALERT and badge.basis == "corroboration"
    quiet = status.telemetry_badge(trigger_source="OIL", severity="LOW", alert_day="2026-11-10",
                                   status_rows=_status_rows(("2026-11-08", "NORMAL")), corroborated=True,
                                   corroboration_days=[pd.Timestamp("2026-11-08")])
    assert quiet.state == status.ALERT, "the alert records corroboration: it cannot read Normal"


def test_not_applicable_is_not_sin_datos():
    badge = status.telemetry_badge(trigger_source="OIL", severity="LOW", alert_day="2026-11-10", status_rows=None, applicable=False)
    assert badge.state == status.NOT_APPLICABLE
    assert status.oil_badge(sample=None, is_trigger=False, applicable=False).state == status.NOT_APPLICABLE


def test_later_information_is_a_note_and_never_changes_the_badge():
    rows = _status_rows(("2026-11-10", "WARNING"), ("2026-11-14", "INSUFFICIENT_DATA"), ("2026-11-20", "ABNORMAL"))
    badge = status.telemetry_badge(trigger_source="TELEMETRY", severity="MEDIUM", alert_day="2026-11-10", status_rows=rows)
    assert badge.state == status.ALERT
    assert badge.later is not None and badge.later.state == status.ABNORMAL and badge.later.when == pd.Timestamp("2026-11-20")
    assert status.telemetry_badge(trigger_source="TELEMETRY", severity="MEDIUM", alert_day="2026-11-20",
                                  status_rows=rows).later is None


def test_oil_badge_is_the_status_of_the_sample_or_sin_muestra():
    for report_status, state in (("normal", status.NORMAL), ("alerta", status.ALERT), ("anormal", status.ABNORMAL)):
        badge = status.oil_badge(sample=pd.Series({"report_status": report_status}), is_trigger=False)
        assert badge.state == state
    assert status.oil_badge(sample=None, is_trigger=False).state == status.NO_DATA
    newer = pd.Series({"sampleNumber": "S-9", "reportDate": pd.Timestamp("2026-11-30"), "report_status": "anormal"})
    badge = status.oil_badge(sample=pd.Series({"report_status": "normal"}), is_trigger=False, newer=newer)
    assert badge.state == status.NORMAL and badge.later.state == status.ABNORMAL and badge.later.sample == "S-9"


# ----------------------------------------------------------------------------- the detail context
def test_a_signal_alert_context(world):
    ctx = _context("cda", "al_sig_eng")
    assert ctx.trigger_kind == detail.SIGNAL and ctx.trigger_signal == "coolant_temp_c"
    assert ctx.support_signals == ["coolant_pressure_psi"]
    assert ctx.telemetry_applicable and ctx.telemetry_badge.state == status.ABNORMAL and ctx.telemetry_badge.is_trigger
    assert ctx.oil_applicable and ctx.oil_badge.state == status.NO_DATA, "the oil table has no sample of T_18's engine reported by the day"
    assert ctx.pre_alert is not None and ctx.pre_alert["pre_alert_id"] == "pre_sig_eng"


def test_an_oil_alert_context_marks_the_trigger_sample_and_the_report_date(world):
    ctx = _context("cda", "al_oil_eng")
    assert ctx.trigger_kind == detail.OIL
    assert ctx.oil.is_trigger and ctx.oil.sample["sampleNumber"] == "S-100"
    assert ctx.oil_badge.state == status.ALERT and ctx.oil_badge.is_trigger
    assert ctx.report_date == pd.Timestamp("2026-11-09")
    assert ctx.telemetry_badge.state == status.NO_DATA and not ctx.telemetry_badge.is_trigger


def test_a_multitechnique_alert_is_corroborated_and_reads_the_corroborating_pre_alert(world):
    ctx = _context("cda", "al_multi")
    assert ctx.trigger_kind == detail.OIL and ctx.corroborated
    assert ctx.corroboration_signals == ["coolant_temp_c"]
    assert ctx.corroboration_pre_alert is not None and ctx.corroboration_pre_alert["pre_alert_id"] == "pre_sig_corr"
    # the corroborating evidence is on 2026-11-10, a day the component status calls ABNORMAL
    assert ctx.telemetry_badge.state == status.ABNORMAL and ctx.telemetry_badge.basis == "corroboration"
    assert not ctx.telemetry_badge.is_trigger and ctx.oil_badge.state == status.ABNORMAL and ctx.oil_badge.is_trigger


def test_a_component_the_pipeline_does_not_cover_is_not_applicable(world):
    row = _row("cda", "al_oil_eng").copy()
    row["component"] = "BRAKES"
    ctx = detail.load_context("cda", row)
    assert not ctx.telemetry_applicable and ctx.telemetry_badge.state == status.NOT_APPLICABLE


# ----------------------------------------------------------------------------- what fired
def test_fired_line_of_a_fraction_rule_reads_score_and_threshold_as_fractions(world):
    fired = detail.fired_line(_context("cda", "al_sig_eng"))
    assert fired.kind == "FRACTION" and fired.score == pytest.approx(0.63) and fired.threshold == pytest.approx(0.30)
    assert fired.level == "CONDEMNING" and fired.direction == "ABOVE" and fired.window_minutes == 60
    assert fired.peak_value == pytest.approx(109.0)


def test_fired_line_of_the_live_rule_is_a_score_and_a_missing_pre_alert_has_none(world):
    ctx = _context("cda", "al_sig_eng")
    live = pd.Series({**ctx.pre_alert.to_dict(), "rule_id": detail.LIVE_RULE, "score": 5.0, "threshold": 3.0})
    ctx.pre_alert = live
    assert detail.fired_line(ctx).kind == "SCORE"
    ctx.pre_alert = None
    assert detail.fired_line(ctx) is None


# ----------------------------------------------------------------------------- signal window (variant A)
def test_signal_window_period_is_at_least_90_before_and_10_after(world):
    ctx = _context("cda", "al_sig_eng")
    start, end = detail.signal_period(ctx)
    alert = pd.Timestamp("2026-11-10 14:00")
    assert start == alert - pd.Timedelta(minutes=90), "the evidence starts 30 minutes before: 90 wins"
    assert end == alert + pd.Timedelta(minutes=10)


def test_signal_window_has_the_trigger_first_the_support_signal_and_the_three_limit_levels(world):
    window = detail.signal_window(_context("cda", "al_sig_eng"))
    assert window.reason is None and window.limits_ok and window.levels == telemetry.REPLAY_LEVELS
    assert [s.signal_id for s in window.series] == ["coolant_temp_c", "coolant_pressure_psi"]
    trigger = window.series[0]
    assert {level for (_, level) in trigger.limits} == {"marginal", "condemning", "critical"}
    assert set(trigger.limits) == {("ABOVE", "marginal"), ("ABOVE", "condemning"), ("ABOVE", "critical")}
    assert trigger.limits[("ABOVE", "condemning")]["limit"].unique().tolist() == [100.0]
    assert window.series[1].limits == {}, "a signal with no limit row draws no line"


def test_signal_window_says_so_when_there_is_no_minute_data(tmp_path, monkeypatch):
    sup.build_world(tmp_path, monkeypatch, with_minutes=False)
    sup.clear_caches()
    window = detail.signal_window(_context("cda", "al_sig_eng"))
    assert window.reason == detail.NO_MINUTE_DATA and window.series == []


def test_a_missing_limits_version_is_reported_not_replaced_by_another(world):
    ctx = _context("cda", "al_sig_eng")
    ctx.pre_alert = pd.Series({**ctx.pre_alert.to_dict(), "limits_version": "v999"})
    window = detail.signal_window(ctx)
    assert window.series and not window.limits_ok
    assert all(series.limits == {} for series in window.series), "no other version's limits are drawn"


# ----------------------------------------------------------------------------- oil trigger window (variant C)
def test_oil_trigger_window_shows_the_component_signals_with_the_corroborating_ones_first(world):
    window = detail.signal_window(_context("cda", "al_multi"))
    assert window.reason is None
    assert window.day == pd.Timestamp("2026-11-10"), "the day of the corroborating evidence"
    assert window.series[0].signal_id == "coolant_temp_c" and window.series[0].role == "CORROBORATING"
    assert any(limit for limit in window.series[0].limits), "limits come from the corroborating pre-alert"


def test_oil_trigger_without_telemetry_signals_says_so(world):
    window = detail.signal_window(_context("cda", "al_oil_eng"))
    assert window.day == pd.Timestamp("2026-11-09") and window.reason in (detail.NO_MINUTE_DATA, detail.NO_SIGNALS)


# ----------------------------------------------------------------------------- the 12-week trend
def test_week_starts_are_twelve_mondays_ending_in_the_alert_week():
    starts = detail.week_starts(pd.Timestamp("2026-11-12"))
    assert len(starts) == 12 and starts[-1] == pd.Timestamp("2026-11-09") and starts[0] == pd.Timestamp("2026-08-24")
    assert all(day.weekday() == 0 for day in starts)


def test_signal_trend_is_the_weekly_share_from_the_all_rows_only(world):
    trend = detail.signal_trend(_context("cda", "al_sig_eng"))
    assert trend.kind == "SIGNALS" and trend.scope == "trigger" and trend.signals == ["coolant_temp_c"]
    values = [week.value for week in trend.weeks]
    # Week k evaluates 100 minutes a day with k marginal minutes a day: exactly k %. The OPERATIONAL rows repeat the same
    # minutes; adding them would not change a share but would double the evaluated minutes.
    assert values[:-1] == pytest.approx([float(k) for k in range(11)])
    assert trend.weeks[0].evaluated == 700 and trend.weeks[0].marginal == 0
    assert trend.weeks[3].evaluated == 700 and trend.weeks[3].marginal == 21


def test_the_last_week_stops_at_the_alert_day(world):
    last = detail.signal_trend(_context("cda", "al_sig_eng")).weeks[-1]
    assert last.start == pd.Timestamp("2026-11-09") and last.end == pd.Timestamp("2026-11-10")
    assert last.evaluated == 200, "Monday and Tuesday only: nothing after the alert's day is counted"
    assert last.value == pytest.approx(11.0)


def test_headline_pools_the_minutes_of_the_last_four_weeks_against_the_eight_before(world):
    trend = detail.signal_trend(_context("cda", "al_sig_eng"))
    recent = trend.weeks[-4:]
    previous = trend.weeks[:-4]
    assert trend.recent == pytest.approx(100.0 * sum(w.marginal for w in recent) / sum(w.evaluated for w in recent))
    assert trend.previous == pytest.approx(100.0 * sum(w.marginal for w in previous) / sum(w.evaluated for w in previous))
    simple_mean = sum(w.value for w in recent) / 4
    assert trend.recent != pytest.approx(simple_mean), "pooled minutes, not an average of weekly percentages"


def test_weeks_without_data_are_sin_datos_never_zero(world):
    trend = detail.signal_trend(_context("cda", "al_sig_late"))    # T_20: one daily row on 2026-11-11
    assert [week.has_data for week in trend.weeks].count(True) == 1
    empty = [week for week in trend.weeks if not week.has_data]
    assert len(empty) == 11 and all(week.value is None for week in empty)
    assert trend.recent == 0.0 and trend.previous is None, "no evaluated minutes before: no previous share, not 0 %"


def test_a_component_trend_uses_every_signal_of_the_component(world):
    trend = detail.signal_trend(_context("cda", "al_multi"))      # oil trigger: the component's signals
    assert trend.scope == "component" and "coolant_temp_c" in trend.signals


# ----------------------------------------------------------------------------- events (EMIN)
def test_event_window_hides_info_and_marks_the_trigger_events(world):
    ctx = _context("emin", "al_emin_evt")
    window = detail.event_window(ctx)
    assert window.reason is None and window.hidden_info == 1
    assert sorted(window.events["event_id"]) == ["ev_trigger", "ev_two"]
    assert window.events.set_index("event_id")["is_trigger"].to_dict() == {"ev_trigger": True, "ev_two": False}
    assert "INFO" not in set(window.events["severity"])


def test_event_trend_counts_events_per_week_by_severity_and_shares_media_alta(world):
    trend = detail.event_trend(_context("emin", "al_emin_evt"))
    assert trend.kind == "EVENTS" and len(trend.weeks) == 12
    last, previous = trend.weeks[-1], trend.weeks[-2]
    assert (last.low, last.medium, last.high) == (0, 0, 2) and last.events_total == 2, "INFO is not counted"
    assert (previous.low, previous.medium, previous.high) == (0, 1, 0)
    assert trend.recent == pytest.approx(100.0), "Media + Alta over all events of the last four weeks"
    assert trend.previous == pytest.approx(0.0)           # the LOW event of five weeks ago
    # Weeks before the first event of the table cannot speak: sin datos, never 0.
    first = [week for week in trend.weeks if week.events_total is None]
    assert first and all(not week.has_data for week in first)


def test_emin_uses_the_event_trend_and_cda_the_signal_trend(world):
    assert detail.trend(_context("emin", "al_emin_evt")).kind == "EVENTS"
    assert detail.trend(_context("cda", "al_sig_eng")).kind == "SIGNALS"


# ----------------------------------------------------------------------------- the chart
def _panel(levels):
    from dashboard.components.alert_signal_grid import LimitLevel, SignalPanel

    times = pd.date_range("2026-11-10 10:30", periods=60, freq="min")
    values = pd.DataFrame({"TimeStart": times, "value": [90.0 + i * 0.3 for i in range(60)],
                           "state_label": "Operacional", "state_color": "#1f77b4"})
    lines = [LimitLevel(label, color, pd.DataFrame({"TimeStart": times, "limit": [limit] * 60}), at_alert=limit)
             for label, color, limit in levels]
    return SignalPanel("coolant_temp_c", "Temperatura del refrigerante", values, is_trigger=True, level_lines=lines,
                       window=(times[0], times[-1] + pd.Timedelta(minutes=10)))


def _limit_traces(figure):
    return [trace for trace in figure.data if trace.mode == "lines" and trace.line.dash == "dash"]


@pytest.mark.parametrize("levels", [
    [("Marginal", "#e0a800", 95.0), ("Condenatorio", "#e8590c", 100.0), ("Crítico", "#c92a2a", 105.0)],
    [("Advertencia", "#e0a800", 95.0), ("Crítico", "#c92a2a", 105.0)],
])
def test_the_chart_draws_one_line_per_limit_level_of_the_rule(levels):
    from dashboard.components.alert_signal_grid import build_signal_figure

    figure = build_signal_figure(_panel(levels), pd.Timestamp("2026-11-10 11:00"), featured=True)
    drawn = _limit_traces(figure)
    assert len(drawn) == len(levels), "3 levels for the replay rule, 2 for the live one"
    assert sorted(trace.y[0] for trace in drawn) == sorted(level[2] for level in levels)
    lo, hi = figure.layout.yaxis.range
    assert lo <= 90.0 and hi >= max(level[2] for level in levels), "the axis shows every limit line"


def test_without_levels_the_chart_is_the_legacy_one():
    from dashboard.components.alert_signal_grid import build_signal_figure

    figure = build_signal_figure(_panel([]), pd.Timestamp("2026-11-10 11:00"))
    assert _limit_traces(figure) == []


# ----------------------------------------------------------------------------- the event timeline
def test_crowded_events_keep_the_worst_pill_and_the_rest_become_markers():
    from dashboard.components.alerts_v2_detail import _pill_flags

    start = pd.Timestamp("2026-11-16 12:00")
    row = pd.DataFrame({
        "start": [start + pd.Timedelta(minutes=minutes) for minutes in (0, 10, 20, 600)],
        "severity": ["LOW", "HIGH", "MEDIUM", "LOW"],
    })
    assert _pill_flags(row, start, span=86400.0) == {1: True, 0: False, 2: False, 3: True}


def test_the_timeline_says_how_many_events_lost_their_label_and_still_draws_every_event():
    from dashboard.components.alerts_v2_detail import event_timeline_figure

    alert = pd.Timestamp("2026-11-17 15:00")
    events = pd.DataFrame({
        "event_id": [f"e{i}" for i in range(5)], "event_label": "Presión del cárter", "event_type_id": "t",
        "severity": ["HIGH", "MEDIUM", "LOW", "LOW", "HIGH"], "is_trigger": [True, False, False, False, False],
        "ts_start": [alert - pd.Timedelta(hours=10, minutes=minutes) for minutes in (0, 5, 10, 15, 600)],
    })
    events["ts_end"] = events["ts_start"] + pd.Timedelta(minutes=2)
    window = detail.EventWindow(start=alert - pd.Timedelta(hours=24), end=alert, alert_time=alert, events=events)
    figure = event_timeline_figure(window)
    markers = [trace for trace in figure.data if trace.mode == "markers"]
    assert len(markers) == 5, "every event is on the chart, labelled or not"
    # trigger row: one event, labelled. Other row: 4 events, the 3 close together share one pill, the far one has its own.
    assert len(figure.layout.annotations) == 3
    assert figure.layout.meta["unlabelled"] == 2


# ----------------------------------------------------------------------------- the live rule (2 levels)
def test_a_live_rule_alert_draws_two_levels_read_from_the_live_limits_folder(world):
    live = pd.DataFrame([{
        "client": "cda", "limits_version": "L1", "model_group": "G1", "signal_id": "coolant_temp_c",
        "operating_state": "OPERATIONAL", "direction": "HIGH", "warn_limit": 96.0, "crit_limit": 104.0,
    }])
    sup.write_parquet(world.root / "v2" / "cda" / "live_limits" / "limits_version=L1" / "limits.parquet", live)
    sup.clear_caches()
    ctx = _context("cda", "al_sig_eng")
    ctx.pre_alert = pd.Series({**ctx.pre_alert.to_dict(), "rule_id": detail.LIVE_RULE, "limits_version": "L1", "score": 5.0, "threshold": 3.0})
    window = detail.signal_window(ctx)
    assert window.levels == telemetry.LIVE_LEVELS and window.limits_ok
    trigger = window.series[0]
    assert set(trigger.limits) == {("ABOVE", "warn"), ("ABOVE", "crit")}, "HIGH is read as ABOVE; 2 lines, not 3"
    assert trigger.limits[("ABOVE", "warn")]["limit"].unique().tolist() == [96.0]
    assert trigger.limits[("ABOVE", "crit")]["limit"].unique().tolist() == [104.0]


def test_a_telemetry_triggered_alert_is_never_not_applicable(world):
    # The pipeline publishes no status for T_18's transmission, but a telemetry alert on it proves telemetry applies.
    ctx = _context("cda", "al_sig_trans")
    assert not telemetry.covers_component("cda", "TRANSMISSION", "ALL")
    assert ctx.telemetry_applicable
    assert ctx.telemetry_badge.state == status.ALERT and ctx.telemetry_badge.basis == "severity"
    # An oil-triggered alert on the same component keeps the pipeline's answer: no telemetry for it at all.
    row = _row("cda", "al_oil_eng").copy()
    row["component"] = "TRANSMISSION"
    assert detail.load_context("cda", row).telemetry_badge.state == status.NOT_APPLICABLE

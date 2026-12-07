"""The evidence card as corrected by spec_telemetry_evidence_v3: a fixed operating state, two display levels, periods
without data, data received, 14/30/60/90-day windows, and a Distribución that fits its labels."""

from datetime import date

import numpy as np
import pandas as pd
import pytest
from dash import html

from dashboard.components import telemetry_health_charts as charts
from dashboard.components import telemetry_health_evidence as ev
from dashboard.components import telemetry_health_nodata as nodata
from dashboard.components import telemetry_health_ui as ui
from src.data import telemetry_health as th
from tests import telemetry_health_support as support

END = date(2026, 10, 18)


@pytest.fixture
def d6(tmp_path, monkeypatch):
    yield support.load(tmp_path, monkeypatch, zone_minutes=True, series=True)
    th.reset_cache()


def _all():
    return th.load_signal_daily("cda", "T_12", "EngCoolTemp", END, days=90, state="ALL")


def _fixed():
    return th.load_signal_daily("cda", "T_12", "EngCoolTemp", END, days=90, state="OPERATIONAL")


def _readings(state="OPERATIONAL"):
    return th.load_signal_series("cda", "T_12", "EngCoolTemp", END, 90, state)


def _counts(n_valid, n_marginal=0.0, n_condemning=0.0, n_critical=0.0, days=14):
    index = pd.date_range(END - pd.Timedelta(days=days - 1), END, freq="D")
    return pd.DataFrame({"date": index.date, "n_valid": n_valid, "n_marginal": n_marginal, "n_condemning": n_condemning,
                         "n_critical": n_critical})


# --- R4: the fixed operating state ---------------------------------------------------------------------------------

def test_the_fixed_state_is_operation_else_power_and_never_all():
    assert th.OPERATING_STATE_PRIORITY == ("OPERATIONAL", "POTENCIA")
    assert th.fixed_state({"ALL", "OPERATIONAL", "IDLE"}) == "OPERATIONAL"
    assert th.fixed_state({"ALL", "POTENCIA", "RALENTI", "TRANSICION"}) == "POTENCIA"           # Capstone: Potencia only
    assert th.fixed_state({"OPERATIONAL", "POTENCIA"}) == "OPERATIONAL"
    assert th.fixed_state({"ALL", "IDLE", "UNKNOWN"}) is None                                   # no fallback to ALL
    assert th.fixed_state(set()) is None and th.fixed_state([None, float("nan")]) is None


# --- R5: two display levels, total over total -----------------------------------------------------------------------

def test_two_levels_come_from_cumulative_counts_and_percentages_are_total_over_total():
    frame = _counts(1000, n_marginal=40.0, n_condemning=15.0, n_critical=5.0, days=2)
    frame.loc[1, "n_valid"] = 200
    frame.loc[1, ["n_marginal", "n_condemning", "n_critical"]] = [20.0, 20.0, 0.0]
    s = ev.shares(frame, END)
    first, last = pd.Timestamp(END - pd.Timedelta(days=1)), pd.Timestamp(END)
    assert dict(s.two.loc[first]) == {"alert": 25.0, "critical": 15.0}                           # Alerta excludes Crítico
    assert dict(s.two.loc[last]) == {"alert": 0.0, "critical": 20.0}
    alert, critical = ev.block_two(s, END - pd.Timedelta(days=1), END)
    assert alert == pytest.approx(25 / 1200 * 100) and critical == pytest.approx(35 / 1200 * 100)
    assert critical != pytest.approx((1.5 + 10.0) / 2)                                            # not the mean of daily %


def test_a_day_without_minutes_never_counts_as_zero_in_the_shares():
    frame = _counts(1000, n_marginal=10.0)
    frame.loc[3, ["n_valid", "n_marginal"]] = [np.nan, np.nan]
    s = ev.shares(frame, END)
    assert bool(s.nodata[pd.Timestamp(frame["date"].iloc[3])]) and s.two_pct.iloc[:, 0].isna().sum() >= 1
    share = ev.out_share(s, frame["date"].iloc[0], END)
    assert share == pytest.approx(10 * 13 / (1000 * 13) * 100)                                    # 13 valid days only


# --- R6: periods without data, data received -------------------------------------------------------------------------

def test_a_period_is_a_run_of_consecutive_days_without_minutes():
    days = pd.date_range("2026-10-01", periods=10, freq="D")
    flags = [0, 1, 1, 0, 0, 1, 0, 0, 1, 1]
    found = nodata.periods(days, flags)
    assert [(p.first.day, p.last.day, p.days) for p in found] == [(2, 3, 2), (6, 6, 1), (9, 10, 2)]
    assert nodata.periods(days, [0] * 10) == []


@pytest.mark.parametrize("width,expected", [(200, ("two lines", False)), (80, ("name and days", False)),
                                            (30, ("rotated", True)), (11, None)])
def test_the_band_label_depends_on_the_width_of_the_band(width, expected):
    period = nodata.Period(pd.Timestamp("2026-10-02"), pd.Timestamp("2026-10-05"), 4)
    label = nodata.band_label(period, width)
    if expected is None:
        assert label is None
        return
    text, rotated = label
    assert rotated is expected[1] and text.startswith("<b>Sin datos</b>") or text.startswith("Sin datos")
    if width >= 120:
        assert "02-10 → 05-10 · 4 días" in text
    elif width >= 56:
        assert "4 días" in text and "02-10" not in text


def test_the_received_badge_is_total_over_total_with_the_periods_and_the_longest():
    frame = _counts(1440)
    frame.loc[:6, ["n_valid", "n_marginal"]] = np.nan                    # the first 7 days: no minutes at all
    info = ev.received_summary(frame, END, 14)
    assert info["share"] == pytest.approx(50.0) and info["periods"] == 1 and info["longest"] == 7
    frame.loc[7:, "n_valid"] = 720                                        # the others: half the minutes
    assert ev.received_summary(frame, END, 14)["share"] == pytest.approx(25.0)
    assert ev.received_summary(frame.drop(columns=["n_valid"]), END, 14) is None      # no counts, no badge
    text = support_text(ui.received_badge(ev.received_summary(_counts(1440), END, 14)))
    assert "Datos recibidos" in text and "100 %" in text and "sin períodos sin datos" in text


def support_text(component):
    return support.text_of(html.Div(component))


def test_the_completeness_row_has_one_cell_per_day_and_a_grey_one_for_a_day_without_data():
    days = pd.date_range("2026-10-01", periods=3, freq="D")
    share = pd.Series([1.0, 0.5, np.nan], index=days)
    cells = nodata.completeness_cells(days, share)
    assert len(cells) == 3 and all(c["type"] == "rect" for c in cells)
    assert "rgba(37,99,235,1.000)" in cells[0]["fillcolor"] and "0.575" in cells[1]["fillcolor"]     # 0,15 + 0,85 × share
    assert cells[2]["fillcolor"] == nodata.NODATA_FILL and cells[2]["line"]["width"] > 0
    assert nodata.shares_received(pd.Series([2000.0, 720.0])).tolist() == [1.0, 0.5]                # a 25 h day clamps at 100


# --- R7: windows and ticks ---------------------------------------------------------------------------------------------

def test_the_windows_are_14_30_60_and_90_days_with_a_tick_every_2_days_for_14():
    assert ev.WINDOWS == (14, 30, 60, 90)
    days14 = pd.date_range(END - pd.Timedelta(days=13), END, freq="D")
    chosen = charts.day_tick_days(days14)
    assert chosen[-1] == pd.Timestamp(END) and all((b - a).days == 2 for a, b in zip(chosen, chosen[1:]))
    days30 = pd.date_range(END - pd.Timedelta(days=29), END, freq="D")
    chosen = charts.day_tick_days(days30)
    assert chosen[-1] == pd.Timestamp(END) and all((b - a).days == 7 for a, b in zip(chosen, chosen[1:]))


# --- R4.7: the pre-alert fired in a state that has no reading ----------------------------------------------------------

def test_the_trigger_caption_appears_only_when_the_fixed_state_has_no_reading_near_the_pre_alert(d6):
    moment = pd.Timestamp("2026-10-17T14:00Z")
    near = _readings()
    assert not ev.trigger_without_reading(moment, _all(), near, END, 30)
    local = ev.local_times(near["ts"], _all())
    away = near[~((local >= "2026-10-17 08:00") & (local <= "2026-10-17 14:00"))]
    assert ev.trigger_without_reading(moment, _all(), away, END, 30)
    assert ev.trigger_without_reading(moment, _all(), near.iloc[0:0], END, 30)
    assert not ev.trigger_without_reading(pd.Timestamp("2026-08-20T14:00Z"), _all(), away, END, 30)   # outside: other note
    assert not ev.trigger_without_reading(None, _all(), away, END, 30)


# --- R9: Distribución --------------------------------------------------------------------------------------------------

def _overlaps(labels):
    for row in {l["row"] for l in labels}:
        spans = sorted((l["a"], l["b"]) for l in labels if l["row"] == row)
        if any(b >= c for (_, b), (c, _) in zip(spans, spans[1:])):
            return True
    return False


@pytest.mark.parametrize("limits,side", [({"marginal": 81.5, "condemning": 83.535, "critical": 86.875}, "above"),
                                         ({"marginal": 41.0, "condemning": 39.0, "critical": 36.5}, "below"),
                                         ({"marginal": 60.0, "condemning": 80.0}, "above")])
def test_limit_labels_never_overlap_even_when_the_limits_are_close(limits, side):
    labels = ev.limit_label_layout({side: limits}, 30.0, 92.0, 584)
    assert len(labels) == len(limits) and not _overlaps(labels)
    assert all(l["row"] in (0, 1, 2) for l in labels)


def test_condemning_takes_the_upper_row_and_critical_runs_back_from_its_line():
    labels = {l["level"]: l for l in ev.limit_label_layout({"above": {"marginal": 50.0, "condemning": 60.0, "critical": 70.0}},
                                                           30.0, 92.0, 584)}
    assert labels["condemning"]["row"] == 1 and labels["critical"]["row"] == 0
    assert labels["critical"]["anchor"] == "right" and labels["marginal"]["anchor"] == "left"


def test_a_fourteen_day_distribution_has_a_row_per_day_with_empty_few_and_weak_rows(d6):
    series = _readings()
    local = ev.local_times(series["ts"], _all())
    day = local.dt.floor("D")
    keep = ~(day == pd.Timestamp("2026-10-17"))                                # one day keeps only a handful of readings
    few = pd.concat([series[keep], series[~keep].head(5)])
    figure = ev.build_distribution_figure(few, _all(), END, "°C", 14, "ABOVE", _fixed())
    texts = [a.text for a in figure.layout.annotations]
    assert "<b>Sin datos</b>" in texts                                         # 13-10: no row at all in the fixture
    assert "Pocos datos" in texts                                              # 17-10: fewer than 20 readings
    assert "<b>21 %</b>" in texts                                              # 15-10: 300 of 1440 minutes, under half, bold
    assert "<b>18-10</b>" in texts                                             # the newest row is always bold
    diamonds = [t for t in figure.data if t.mode == "markers" and t.marker.symbol == "diamond" and t.hoverinfo == "text"]
    assert len(diamonds) == 14 - 1 - 1                                         # without the empty row and the sparse one
    assert "<b>% de datos<br>recibidos</b>" in texts and "<b>Día</b>" in texts


def test_the_ridge_is_a_little_taller_and_the_rows_are_spaced_for_their_labels():
    assert ev.RIDGE_PEAK == 1.3 and ev.RIDGE_PITCH >= 32 and ev.FEW_READINGS == 20
    rows = ev.distribution_rows(END, 90)
    assert len(rows) == 12 and rows[-1][1] == END


def test_the_right_hand_columns_use_the_all_rows_and_say_dash_without_counts(d6):
    figure = ev.build_distribution_figure(_readings(), _all().drop(columns=["n_valid", "n_evaluated"]), END, "°C", 30,
                                          "ABOVE", _fixed())
    texts = [a.text for a in figure.layout.annotations]
    assert "—" in texts                                                        # the ETL publishes no counts: never "0 %"
    assert not any(text in ("0 %", "<b>0 %</b>") for text in texts)


# --- The callback with a client that has no Operación state ------------------------------------------------------------

def test_a_potencia_only_client_draws_its_zones_from_potencia(d6, monkeypatch):
    from dashboard.callbacks import telemetry_callbacks as cb

    def rename(frame):
        return frame.assign(operating_state=frame["operating_state"].replace({"OPERATIONAL": "POTENCIA"}))

    daily_of = cb._evidence_daily
    series_of = cb._evidence_series
    monkeypatch.setattr(cb, "_evidence_daily", lambda *a, state=None, **k: rename(daily_of(*a, state=state if state in (None, "ALL") else "OPERATIONAL", **k)))
    monkeypatch.setattr(cb, "_evidence_series", lambda *a, state=None, **k: rename(series_of(*a, state=state if state in (None, "ALL") else "OPERATIONAL", **k)))
    out = cb.update_evidence("EngCoolTemp", 30, False, "T_12", None, 6, True, "cda")
    assert "estado Potencia" in out[2]
    figure = support.find(out[3][0], lambda c: type(c).__name__ == "Graph")[0].figure
    assert any("Crítico ≥" in a.text for a in figure.layout.annotations)


def test_a_state_without_limits_draws_the_readings_and_says_so(d6, monkeypatch):
    from dashboard.callbacks import telemetry_callbacks as cb

    daily_of = cb._evidence_daily

    def without_limits(*args, state=None, **kwargs):
        frame = daily_of(*args, state=state, **kwargs)
        return frame if state in (None, "ALL") else frame.drop(columns=[c for c in frame if c.endswith(("_above", "_below"))])

    monkeypatch.setattr(cb, "_evidence_daily", without_limits)
    out = cb.update_evidence("EngCoolTemp", 30, False, "T_12", None, 6, True, "cda")
    figure = support.find(out[3][0], lambda c: type(c).__name__ == "Graph")[0].figure
    assert any(t.type == "scattergl" for t in figure.data)
    assert "Límites no disponibles" in [a.text for a in figure.layout.annotations]

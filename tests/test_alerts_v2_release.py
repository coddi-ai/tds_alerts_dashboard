"""Alerts V2, release (spec 4): the shipped configuration, the trigger limits taken from the pre-alert, and evidence that
resolves by its key whatever the version of the table behind it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pytest
import yaml

from dashboard.components import alerts_v2_evidence as view
from src.data.alerts_v2 import config, detail as v2_detail, evidence as ev, frame as v2_frame

from tests import alerts_v2_support as sup
from tests.test_alerts_v2_page import page_text

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = sup.build_world(tmp_path, monkeypatch)
    sup.clear_caches()
    return world


def ctx_of(client: str, alert_id: str):
    frame = v2_frame.alert_frame(client)
    return v2_detail.load_context(client, frame[frame["FusionID"] == alert_id].iloc[0])


# ----------------------------------------------------------------------------- B-1: the shipped configuration
def _shipped() -> dict:
    return yaml.safe_load((REPO / "config" / "alerts_v2.yaml").read_text(encoding="utf-8"))


def test_every_client_reads_the_published_package_and_the_final_telemetry_path():
    parsed = _shipped()
    assert set(parsed["clients"]) == {"cda", "capstone", "emin"}
    assert set(parsed["sources"]) == {"published_v2"}, "one alert set for every client, nothing else"
    assert parsed["sources"]["published_v2"] == {"alerts": "alerts/gold/{client}/alerts_v2", "pre_alerts": "alerts/silver/{client}/alerts_v2"}
    for client, entry in parsed["clients"].items():
        assert entry["alert_source"] == "published_v2", client
        assert (entry.get("telemetry") or parsed["telemetry"]["default"]) == "telemetry/{client}", client


def test_no_production_location_points_to_a_test_or_backtest_folder():
    text = (REPO / "config" / "alerts_v2.yaml").read_text(encoding="utf-8")
    locations = [line.split("#")[0] for line in text.splitlines()]     # the comments may name the folders they forbid
    offenders = [line for line in locations if re.search(r"_prueba_modelo_v2|(^|[/\s:])test/|backtest|replay", line)]
    assert offenders == []


def test_the_shipped_switch_stays_off_until_the_owner_approves():
    assert _shipped()["enabled"] is False


# ----------------------------------------------------------------------------- B-2: limits from the pre-alert
PRE_LIMITS = {"marginal_limit": 91.0, "condemning_limit": 96.0, "critical_limit": 101.0}


def rewrite_pre_alert(world, pre_alert_id: str, *, metrics: dict, limits_version="v1") -> None:
    path = world.root / "v2" / "cda" / "pre_a" / "source=TELEMETRY" / "month=2026-11" / "part-0.parquet"
    frame = pd.read_parquet(path)
    row = frame["pre_alert_id"].eq(pre_alert_id)
    frame.loc[row, "metrics"] = json.dumps(metrics)
    frame.loc[row, "limits_version"] = limits_version
    sup.write_parquet(path, frame)
    sup.clear_caches()


def set_minute_states(world, states: dict) -> None:
    """``states`` maps an "HH:MM" prefix of 2026-11-10 to the Estado written from that minute on (T_18's file)."""
    path = world.root / "v2" / "cda" / "wide" / "Week46Year2026.parquet"
    frame = pd.read_parquet(path)
    own = frame["Unit"].eq("T_18")
    for start, state in sorted(states.items()):
        late = own & (frame["Fecha"].dt.strftime("%H:%M") >= start)
        frame.loc[late, "Estado"] = state
    sup.write_parquet(path, frame)
    sup.clear_caches()


def the_trigger(moment):
    return next(series for series in moment.series if series.role == "TRIGGER")


def test_the_trigger_draws_the_limits_its_pre_alert_recorded(world):
    rewrite_pre_alert(world, "pre_sig_eng", metrics={
        "trigger": "CONDEMNING", "direction": "ABOVE", "window_kind": "ROLLING", "window_minutes": 60, "peak_value": 109.0,
        "peak_ts": "2026-11-10T13:50:00+00:00", "minutes_by_state": {"OPERATIONAL": 60}, **PRE_LIMITS,
    })
    moment = ev.moment(ctx_of("cda", "al_sig_eng"))
    trigger = the_trigger(moment)
    assert [(item.level, item.direction, item.value) for item in trigger.limits] == [
        ("marginal", "ABOVE", 91.0), ("condemning", "ABOVE", 96.0), ("critical", "ABOVE", 101.0)], "not the table's 95 / 100 / 105"
    assert trigger.fixed.state == "OPERATIONAL" and trigger.limits_reason is None and moment.limits_reason is None
    assert trigger.frame["in_fixed"].any()
    assert moment.fired is not None and moment.fired.level == "CONDEMNING"


def test_a_trigger_that_fired_outside_the_fixed_state_still_gets_its_limits(world):
    """The Capstone case: the limits table has the fixed state only, the signal fired in another one, and nothing was drawn."""
    set_minute_states(world, {"00:00": "Ralenti"})                 # every minute of the window is Ralentí (IDLE)
    before = ev.moment(ctx_of("cda", "al_sig_eng"))
    assert the_trigger(before).limits == [] and the_trigger(before).limits_reason == ev.LIMITS_NO_READINGS, "the table lookup finds nothing"
    rewrite_pre_alert(world, "pre_sig_eng", metrics={
        "trigger": "CONDEMNING", "direction": "ABOVE", "window_kind": "ROLLING", "window_minutes": 60, "peak_value": 109.0,
        "peak_ts": "2026-11-10T13:50:00+00:00", "minutes_by_state": {"IDLE": 60}, **PRE_LIMITS,
    })
    trigger = the_trigger(ev.moment(ctx_of("cda", "al_sig_eng")))
    assert trigger.fixed.state == "IDLE" and trigger.fixed.key == "idle"
    assert [item.value for item in trigger.limits] == [91.0, 96.0, 101.0] and trigger.limits_reason is None
    assert trigger.frame["in_fixed"].sum() == trigger.frame["value"].notna().sum(), "the whole line is in the state it fired in"


def test_the_state_is_the_one_of_the_peak_minute_not_the_most_frequent_one(world):
    set_minute_states(world, {"00:00": "Operacional", "13:40": "Ralenti"})      # 70 operational minutes, then idle
    rewrite_pre_alert(world, "pre_sig_eng", metrics={
        "trigger": "CRITICAL", "direction": "ABOVE", "window_kind": "ROLLING", "window_minutes": 60, "peak_value": 109.0,
        "peak_ts": "2026-11-10T13:55:00+00:00", "minutes_by_state": {"OPERATIONAL": 40, "IDLE": 20}, **PRE_LIMITS,
    })
    trigger = the_trigger(ev.moment(ctx_of("cda", "al_sig_eng")))
    assert trigger.fixed.state == "IDLE", "the peak (13:55) was idle although most of the hour was operational"
    in_fixed = trigger.frame.loc[trigger.frame["in_fixed"], "ts"]
    assert in_fixed.min() >= pd.Timestamp("2026-11-10 13:40")


def test_without_a_reading_at_the_peak_the_state_with_most_minutes_is_used(world):
    set_minute_states(world, {"00:00": "Ralenti"})
    path = world.root / "v2" / "cda" / "wide" / "Week46Year2026.parquet"
    frame = pd.read_parquet(path)
    sup.write_parquet(path, frame[~(frame["Unit"].eq("T_18") & frame["Fecha"].dt.strftime("%H:%M").eq("13:55"))])
    rewrite_pre_alert(world, "pre_sig_eng", metrics={
        "trigger": "CONDEMNING", "direction": "ABOVE", "peak_ts": "2026-11-10T13:55:00+00:00",
        "minutes_by_state": {"OPERACIONAL": 10, "IDLE": 50, "ND": 5}, **PRE_LIMITS,
    })
    trigger = the_trigger(ev.moment(ctx_of("cda", "al_sig_eng")))
    assert trigger.fixed.state == "IDLE" and [item.value for item in trigger.limits] == [91.0, 96.0, 101.0]


def test_a_pre_alert_without_limits_falls_back_to_its_limits_version(world):
    rewrite_pre_alert(world, "pre_sig_eng", metrics={"trigger": "CONDEMNING", "direction": "ABOVE", "window_kind": "ROLLING", "window_minutes": 60})
    moment = ev.moment(ctx_of("cda", "al_sig_eng"))
    trigger = the_trigger(moment)
    assert [item.value for item in trigger.limits] == [95.0, 100.0, 105.0] and moment.limits_version == "v1"


def test_without_limits_in_the_pre_alert_nor_a_version_that_resolves_the_page_says_so(world):
    rewrite_pre_alert(world, "pre_sig_eng", metrics={"trigger": "CONDEMNING", "direction": "ABOVE"}, limits_version="20990101")
    ctx = ctx_of("cda", "al_sig_eng")
    moment = ev.moment(ctx)
    assert the_trigger(moment).limits == [] and moment.limits_reason == ev.LIMITS_NO_VERSION
    text = page_text(view.moment_view(ctx))
    assert "Límites no disponibles" in text and "20990101" in text


def test_a_pre_alert_with_limits_but_no_table_for_its_version_still_draws_them(world):
    """The limits table is not asked for: a client without one (CDA until the pipeline publishes it) still gets its zones."""
    rewrite_pre_alert(world, "pre_sig_eng", limits_version="20990101", metrics={
        "trigger": "CRITICAL", "direction": "ABOVE", "window_kind": "ROLLING", "window_minutes": 60,
        "peak_ts": "2026-11-10T13:50:00+00:00", "minutes_by_state": {"OPERATIONAL": 60}, **PRE_LIMITS,
    })
    ctx = ctx_of("cda", "al_sig_eng")
    moment = ev.moment(ctx)
    assert [item.value for item in the_trigger(moment).limits] == [91.0, 96.0, 101.0] and moment.limits_reason is None
    text = page_text(view.moment_view(ctx))
    assert "Límites no disponibles" not in text and "Estado de los límites: Operación" in text and "Disparo" in text


def test_a_lower_limit_alert_keeps_its_side(world):
    rewrite_pre_alert(world, "pre_sig_eng", metrics={
        "trigger": "CONDEMNING", "direction": "BELOW", "peak_ts": "2026-11-10T13:50:00+00:00", "minutes_by_state": {"OPERATIONAL": 60},
        "marginal_limit": 50.0, "condemning_limit": 45.0, "critical_limit": 40.0,
    })
    trigger = the_trigger(ev.moment(ctx_of("cda", "al_sig_eng")))
    assert {item.direction for item in trigger.limits} == {"BELOW"} and [item.value for item in trigger.limits] == [50.0, 45.0, 40.0]


def test_a_limit_that_is_not_a_number_is_left_out_not_drawn_as_zero(world):
    rewrite_pre_alert(world, "pre_sig_eng", metrics={
        "trigger": "CONDEMNING", "direction": "ABOVE", "peak_ts": "2026-11-10T13:50:00+00:00", "minutes_by_state": {"OPERATIONAL": 60},
        "marginal_limit": 91.0, "condemning_limit": None, "critical_limit": "n/a",
    })
    trigger = the_trigger(ev.moment(ctx_of("cda", "al_sig_eng")))
    assert [(item.level, item.value) for item in trigger.limits] == [("marginal", 91.0)]


def test_the_supporting_signals_carry_no_limits_even_with_a_pre_alert_that_has_them(world):
    rewrite_pre_alert(world, "pre_sig_eng", metrics={
        "trigger": "CONDEMNING", "direction": "ABOVE", "peak_ts": "2026-11-10T13:50:00+00:00", "minutes_by_state": {"OPERATIONAL": 60}, **PRE_LIMITS})
    moment = ev.moment(ctx_of("cda", "al_sig_eng"))
    assert all(not series.limits for series in moment.series if series.role == "SUPPORT")


def test_the_state_of_a_trigger_is_named_in_the_pages_language_or_as_the_data_writes_it(world):
    assert view.state_name(ev.fixed_state_of("IDLE")) == "Ralentí"
    assert view.state_name(ev.fixed_state_of("TRANSICION")) == "Transición"
    assert view.state_name(ev.fixed_state_of("OPERATIONAL")) == "Operación" and view.state_name(ev.fixed_state_of("POTENCIA")) == "Potencia"
    assert view.state_name(ev.fixed_state_of("CARGA_PESADA")) == "Carga pesada", "an unlisted state is shown as it is, never guessed"
    assert view.state_name(None) == ""


# ----------------------------------------------------------------------------- B-3: a changed table version does not hide evidence
def change_versions(world, client: str) -> None:
    out = world.alerts_dir(client)
    for path in [out / "alert_evidence.parquet", *sorted((out / "alert_evidence").glob("month=*/part-0.parquet"))]:
        if not path.is_file():
            continue
        frame = pd.read_parquet(path)
        frame["dataset_version"] = "a-version-the-table-no-longer-has"
        frame["is_revised"] = True
        frame["snapshot"] = json.dumps({"content_sha256": "0" * 64})
        sup.write_parquet(path, frame)
    sup.clear_caches()


def test_an_event_reference_resolves_by_its_key_whatever_the_table_version(world):
    change_versions(world, "emin")
    ctx = ctx_of("emin", "al_emin_evt")
    window = v2_detail.event_window(ctx)
    assert ctx.trigger_event_ids == ["ev_trigger"]
    assert window.reason is None and window.events.loc[window.events["is_trigger"], "event_id"].tolist() == ["ev_trigger"]


def test_a_signal_reference_resolves_by_its_key_whatever_the_table_version(world):
    change_versions(world, "cda")
    ctx = ctx_of("cda", "al_sig_eng")
    assert ctx.trigger_signal == "coolant_temp_c" and ctx.support_signals == ["coolant_pressure_psi"]
    moment = ev.moment(ctx)
    assert moment.reason is None and the_trigger(moment).frame["value"].notna().any()
    assert v2_detail.signal_window(ctx).reason is None


# ----------------------------------------------------------------------------- "Tendencia" of a client without minute data (EMIN)
def graphs_of(node) -> list:
    found = []
    if isinstance(node, (list, tuple)):
        for item in node:
            found += graphs_of(item)
    elif type(node).__name__ == "Graph":
        found.append(node)
    elif hasattr(node, "children"):
        found += graphs_of(node.children)
    return found


def test_an_emin_alert_shows_its_event_timeline_with_the_trigger_event_marked(world):
    from dashboard.components import alerts_v2_detail as page

    ctx = ctx_of("emin", "al_emin_evt")
    section = page.telemetry_section(ctx)
    text = page_text(section)
    assert "no tiene datos de telemetría por minuto" in text and "se muestran los eventos de la unidad" in text
    timeline = graphs_of(page.event_window_view(ctx))
    assert len(timeline) == 1
    rows = " ".join(timeline[0].figure.layout.yaxis.ticktext)
    from src.i18n import t
    assert "ev_trigger" in rows and t("alerts_v2.event_trigger_tag") in rows, "the trigger event has its own row, tagged as the trigger"
    assert graphs_of(section), "the section draws a chart (the timeline), not only a note"

"""Seguimiento de alertas, UI v2 data side: the per-client configuration, where a unit's status comes from, and the freshness
strip of the data sources. Everything runs over a temp data root; no test reads the developer's real ``data/`` folder."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.data import alert_followup_config as config
from src.data import alert_followup_freshness as freshness
from src.data import alert_followup_runner as runner
from src.data import alert_followup_store as store
from src.data import alert_followup_unit_status as unit_status

UTC = timezone.utc
# Wednesday 16 December 2026; Santiago is UTC-3 in summer, so the 15:15 slot is 18:15 UTC.
SLOT = datetime(2026, 12, 16, 18, 15, tzinfo=UTC)
SCHEDULE_ZONE = ZoneInfo("America/Santiago")
SCHEDULE = SimpleNamespace(timezone="America/Santiago", days=(0, 1, 2, 3, 4), times=(time(10, 15), time(15, 15)))


@pytest.fixture(autouse=True)
def _world(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.delenv("ALERT_FOLLOWUP_SYNC_S3", raising=False)
    monkeypatch.setenv("DEPLOY_STATUS", "development")
    store.reset_memory()
    config.reset_cache()
    unit_status.reset_cache()
    yield tmp_path
    store.reset_memory()
    config.reset_cache()
    unit_status.reset_cache()


# --------------------------------------------------------------------------- configuration


def test_each_client_declares_its_status_source_its_sources_and_the_informed_tile():
    emin, capstone, cda = (config.client_config(name) for name in ("emin", "capstone", "cda"))
    assert emin.status_source == config.STATUS_SOURCE_FLEET_HISTORY and emin.sources == ("alerts", "fleet_history")
    assert capstone.status_source == config.STATUS_SOURCE_GENERAL and capstone.show_informed        # only Capstone hides units
    assert not emin.show_informed and not cda.show_informed
    assert config.client_config("nobody") is None and unit_status.source_of("nobody") == config.STATUS_SOURCE_GENERAL


def test_a_client_can_be_left_out_of_the_pipeline_and_aliases_ignore_case(tmp_path, monkeypatch):
    path = tmp_path / "alert_followup.yaml"
    path.write_text(
        "clients:\n"
        "  emin: {sources: [alerts], status_source: fleet_history, system_aliases: {'MOTOR DIESEL': Motor}}\n"
        "  quiet: {sources: [alerts], pipeline: false}\n", encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    config.reset_cache()
    assert config.enabled_clients() == ["emin"]                                    # "quiet" keeps its config but is not run
    assert config.client_config("quiet") is not None and not config.client_config("quiet").pipeline
    assert config.canonical_system("emin", "motor diesel") == "Motor" and config.canonical_system("emin", "Frenos") == "Frenos"
    assert config.canonical_system("nobody", " Frenos ") == "Frenos"


def test_an_unknown_status_source_is_refused():
    with pytest.raises(config.FollowupConfigError):
        config._parse({"clients": {"emin": {"sources": ["alerts"], "status_source": "somewhere"}}})
    with pytest.raises(config.FollowupConfigError):
        config._parse({"clients": {"emin": {"sources": ["alerts"], "kpis": ["informed"]}}})


# --------------------------------------------------------------------------- unit status


def _report(levels: dict, *, eligible=None) -> dict:
    rows = [{"unit": unit, **({"current": {"level": level}} if level else {})} for unit, level in levels.items()]
    return {"analysis_start": "2024-01-01", "cutoff": {"week": "2026-W51"}, "condition_model": {"rows": rows},
            "rows": [{"unit": unit} for unit in (eligible if eligible is not None else levels)]}


def _deliver(monkeypatch, report):
    from src.data import emin_historical

    monkeypatch.setattr(emin_historical, "select_emin_historical", lambda *a, **k: SimpleNamespace(bundle=SimpleNamespace(beta_report=report)))


def test_the_historico_de_flota_levels_map_to_the_unit_statuses(monkeypatch):
    _deliver(monkeypatch, _report({"CT-1": "critical", "CT-2": "alert", "CT-3": "monitor", "CT-4": "clear", "CT-5": None, "HIDDEN-1": "critical"},
                                  eligible=["CT-1", "CT-2", "CT-3", "CT-4", "CT-5"]))
    got = unit_status.load_unit_statuses("emin")
    assert got.available and got.source == "fleet_history" and got.week == "2026-W51" and got.week_number == "51"
    assert [got.status(u) for u in ("CT-1", "CT_2", "CT-3", "CT-4")] == ["anormal", "alerta", "normal", "normal"]
    assert got.status("CT-5") == "none"                         # the model has not evaluated it
    assert got.status("HIDDEN-1") == "none"                     # not an eligible unit of the tab: no status, never "Anormal"
    assert got.status("NEVER-SEEN") == "none"


def test_without_a_usable_delivery_every_unit_is_sin_estado_and_the_screen_still_opens(monkeypatch):
    from src.data import emin_historical

    def missing(*args, **kwargs):
        raise FileNotFoundError("no delivery")

    monkeypatch.setattr(emin_historical, "select_emin_historical", missing)
    got = unit_status.load_unit_statuses("emin")
    assert not got.available and got.error == "FileNotFoundError" and got.status("CT-1") == "none"
    unit_status.reset_cache()
    _deliver(monkeypatch, {**_report({"CT-1": "critical"}), "analysis_start": "2023-01-01"})   # a report of another scope
    assert not unit_status.load_unit_statuses("emin").available


def test_clients_without_a_historico_use_the_general_status(monkeypatch):
    from src.data import fleet_status

    frame = pd.DataFrame({"unit_id": ["CAP-1", "CAP-2", "CAP-3", "CAP-4"], "estado": ["Anormal", "Alerta", "Normal", "Sin datos"]})
    monkeypatch.setattr(fleet_status, "load_fleet_status", lambda client: frame)
    got = unit_status.load_unit_statuses("capstone")
    assert got.source == "general" and got.week is None and got.week_number == ""
    assert [got.status(u) for u in ("CAP-1", "CAP-2", "CAP-3", "CAP-4")] == ["anormal", "alerta", "normal", "none"]

    def broken(client):
        raise OSError("golden file missing")

    unit_status.reset_cache()
    monkeypatch.setattr(fleet_status, "load_fleet_status", broken)
    assert not unit_status.load_unit_statuses("capstone").available


def test_the_signature_changes_with_any_status_so_a_cached_review_is_never_stale():
    a = unit_status.UnitStatuses("fleet_history", {"CT-1": "anormal", "CT-2": "alerta"}, "2026-W51", True)
    same = unit_status.UnitStatuses("fleet_history", {"CT-2": "alerta", "CT-1": "anormal"}, "2026-W51", True)
    moved = unit_status.UnitStatuses("fleet_history", {"CT-1": "alerta", "CT-2": "alerta"}, "2026-W51", True)
    assert a.signature == same.signature and a.signature != moved.signature
    assert a.signature != unit_status.UnitStatuses("fleet_history", dict(a.by_unit), "2026-W52", True).signature
    assert [unit_status.rank(s) for s in ("anormal", "alerta", "normal", "none", "anything")] == [0, 1, 2, 3, 3]


def test_the_statuses_are_kept_for_a_few_seconds_only(monkeypatch):
    calls = []

    def read(client):
        calls.append(client)
        return unit_status.UnitStatuses("general", {"CAP-1": "alerta"}, None, True)

    monkeypatch.setattr(unit_status, "_general", read)
    unit_status.load_unit_statuses("capstone")
    unit_status.load_unit_statuses("capstone")
    assert calls == ["capstone"]
    unit_status.reset_cache()
    unit_status.load_unit_statuses("capstone")
    assert calls == ["capstone", "capstone"]


# --------------------------------------------------------------------------- freshness


def _ok(**extra):
    return {"status": "ok", "data_as_of": "2026-12-16T12:00:00Z", **extra}


def _result(status="ok", error=None, **sources):
    return {"status": status, "error": error, "sources": sources or {"alerts": _ok(), "fleet_history": _ok()}}


def _record(when, result=None, client="emin", mode="incremental"):
    freshness.record_run(client, result if result is not None else _result(), finished_at=when, mode=mode)


def _strip(now, **kwargs):
    return freshness.strip("emin", now=now, settings=SCHEDULE, **kwargs)


def _states(strip):
    return {chip.source: chip.state for chip in strip.chips}


def test_the_latest_slot_is_the_most_recent_scheduled_run_even_across_a_weekend():
    assert freshness.latest_slot(SLOT + timedelta(minutes=20), SCHEDULE) == datetime(2026, 12, 16, 15, 15, tzinfo=SCHEDULE_ZONE)
    assert freshness.latest_slot(datetime(2026, 12, 16, 14, 0, tzinfo=UTC), SCHEDULE) == datetime(2026, 12, 16, 10, 15, tzinfo=SCHEDULE_ZONE)
    saturday = datetime(2026, 12, 19, 20, 0, tzinfo=UTC)
    assert freshness.latest_slot(saturday, SCHEDULE) == datetime(2026, 12, 18, 15, 15, tzinfo=SCHEDULE_ZONE)     # Friday's last slot
    assert freshness.latest_slot(saturday, SimpleNamespace(timezone="Not/AZone", days=(0,), times=(time(1, 0),))) is None


def test_a_machine_that_never_ran_the_pipeline_shows_unknown_chips_not_a_failure():
    strip = _strip(SLOT + timedelta(hours=1))
    assert [chip.source for chip in strip.chips] == ["alerts", "fleet_history"] and set(_states(strip).values()) == {"unknown"}
    assert strip.as_of is None and freshness.load_status("emin") == {}


def test_a_run_after_the_latest_slot_is_ok_and_one_before_it_turns_late_after_the_grace(_world):
    _record(SLOT + timedelta(minutes=2))
    path = freshness.status_path("emin")
    assert path.parent.name == "run_status" and str(path).startswith(str(_world))        # next to the follow-up data, not synced
    assert json.loads(path.read_text(encoding="utf-8"))["mode"] == "incremental"
    fresh = _strip(SLOT + timedelta(hours=1))
    assert set(_states(fresh).values()) == {"ok"} and fresh.as_of == SLOT + timedelta(minutes=2)
    assert fresh.chips[1].week == "" and _strip(SLOT + timedelta(hours=1), fleet_week="51").chips[1].week == "51"
    assert _states(_strip(SLOT + timedelta(days=1, hours=-6))) == {"alerts": "ok", "fleet_history": "ok"}       # 09:15 next day: before the 10:15 slot

    stale_world = SLOT + timedelta(hours=1)
    freshness.status_path("emin").unlink()
    _record(SLOT - timedelta(hours=4))                                                   # the 11:15 run; the 15:15 one never happened
    assert set(_states(_strip(SLOT + timedelta(minutes=20))).values()) == {"ok"}        # inside the 30 minute grace
    assert set(_states(_strip(stale_world)).values()) == {"late"}


def test_a_failing_source_is_red_and_keeps_the_time_of_its_last_success():
    _record(SLOT - timedelta(hours=2))
    _record(SLOT + timedelta(minutes=2), _result("failed", alerts={"status": "failed", "error": "ParserError: bad row  in\nthe file"}, fleet_history=_ok()))
    strip = _strip(SLOT + timedelta(minutes=10))
    alerts, fleet = strip.chips
    assert (alerts.state, fleet.state) == ("failed", "ok")
    assert alerts.when == SLOT - timedelta(hours=2) and fleet.when == SLOT + timedelta(minutes=2)
    assert strip.as_of == alerts.when                                    # the OLDEST last success dates the whole strip
    assert alerts.detail == ""                                           # the error text is for people who may see it
    assert _strip(SLOT + timedelta(minutes=10), show_errors=True).chips[0].detail == "ParserError: bad row in the file"
    _record(SLOT + timedelta(minutes=40))                                # the next good run clears it
    assert set(_states(_strip(SLOT + timedelta(minutes=50))).values()) == {"ok"}


def test_a_run_that_failed_before_any_source_was_read_fails_every_source():
    _record(SLOT - timedelta(hours=2))
    _record(SLOT + timedelta(minutes=2), _result("failed", error="S3 endpoint unreachable", alerts=_ok(), fleet_history=_ok()))
    strip = _strip(SLOT + timedelta(minutes=10), show_errors=True)
    assert set(_states(strip).values()) == {"failed"} and strip.chips[0].detail == "S3 endpoint unreachable"
    assert all(chip.when == SLOT - timedelta(hours=2) for chip in strip.chips)      # nothing new was published


def test_a_guarded_run_counts_as_read_and_a_locked_one_leaves_the_status_alone():
    _record(SLOT + timedelta(minutes=2), _result("guarded", alerts=_ok(), fleet_history={"status": "guarded"}))
    assert set(_states(_strip(SLOT + timedelta(minutes=10))).values()) == {"ok"}
    before = freshness.status_path("emin").read_text(encoding="utf-8")
    _record(SLOT + timedelta(minutes=5), {"status": "locked", "sources": {}})
    assert freshness.status_path("emin").read_text(encoding="utf-8") == before


def test_recording_a_status_never_raises(monkeypatch):
    monkeypatch.setattr(freshness, "status_path", lambda client: (_ for _ in ()).throw(OSError("read-only disk")))
    freshness.record_run("emin", _result(), finished_at=SLOT)                             # logged, not raised


def test_a_corrupt_status_file_reads_as_never_ran():
    path = freshness.status_path("emin")
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert freshness.load_status("emin") == {} and set(_states(_strip(SLOT)).values()) == {"unknown"}


# --------------------------------------------------------------------------- the runner leaves the status


def _fake_run_client(monkeypatch):
    def run_client(name, opts, data=None):
        return {"status": "ok", "events": {}, "sources": {"alerts": _ok(), "fleet_history": _ok()}, "open_items": 0, "s3_failed": 0, "seconds": 0.1}

    monkeypatch.setattr(runner, "run_client", run_client)


def test_a_real_run_records_the_status_and_a_dry_run_or_a_preflight_do_not(monkeypatch):
    _fake_run_client(monkeypatch)
    runner.run(runner.RunOptions(clients=["emin"], mode="incremental", dry_run=True, now=SLOT))
    runner.run(runner.RunOptions(clients=["emin"], mode="preflight", now=SLOT))
    assert not freshness.status_path("emin").exists()
    report = runner.run(runner.RunOptions(clients=["emin"], mode="incremental", now=SLOT))
    assert report.exit_code == 0
    status = freshness.load_status("emin")
    assert status["status"] == "ok" and status["mode"] == "incremental" and set(status["sources"]) == {"alerts", "fleet_history"}
    assert all(info["status"] == "ok" and info["ok_at"] for info in status["sources"].values())

"""TR-8: page views not appearing in Actividad de Usuarios.

Root cause found in the deployment: capture was never switched on (AUTH_EVENTS_PAGE_VIEWS is off by
default and nothing set it), so no `pv_*.jsonl` object was ever written. These tests pin the whole
chain end to end and the diagnostics that make that failure visible.
"""

import json
import logging
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from src.auth_events import data_access, pageviews, settings
from src.auth_events.compaction import compact
from src.auth_events.events import batch_key, build_event, build_page_view_event, encode_batch, raw_key
from src.auth_events.pageviews import PageViewRecorder
from src.auth_events.registry import reset_registry_cache
from src.auth_events.storage import LocalStorage

SEED = Path(__file__).resolve().parent.parent / "config" / "auth_registry"
UTC = timezone.utc


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_EVENTS_LOCAL_DIR", str(tmp_path))
    monkeypatch.setenv("DEPLOY_STATUS", "POC")
    monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEWS", "1")
    monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEW_FLUSH_WINDOW", "always")
    storage = LocalStorage(tmp_path)
    storage.put(settings.REGISTRY_CLIENTS_KEY, (SEED / "clients.json").read_bytes())
    storage.put(settings.REGISTRY_USERS_KEY, (SEED / "users.json").read_bytes())
    storage.put(settings.REGISTRY_PAGES_KEY, (SEED / "pages.json").read_bytes())
    reset_registry_cache()
    data_access.clear_cache()
    yield storage
    reset_registry_cache()
    data_access.clear_cache()


def _login(when, event_id):
    return build_event("cda_user", "client", "cda", "production",
                       moment=datetime.fromisoformat(when.replace("Z", "+00:00")), event_id=event_id)


def _view(when, event_id, path="/monitoring/alerts", tab="general", page_id="monitoreo.alertas.general"):
    return build_page_view_event("cda_user", "client", "cda", "production", page_id, path, tab,
                                 moment=datetime.fromisoformat(when.replace("Z", "+00:00")), event_id=event_id)


# --- the switch ----------------------------------------------------------------------------------

def test_capture_is_on_unless_explicitly_turned_off(monkeypatch):
    monkeypatch.delenv("AUTH_EVENTS_PAGE_VIEWS", raising=False)
    assert settings.page_views_enabled() is True
    for value in ("", "1", "true", "on", "yes", "anything"):
        monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEWS", value)
        assert settings.page_views_enabled() is True, value
    for value in ("0", "false", "OFF", " no "):
        monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEWS", value)
        assert settings.page_views_enabled() is False, value


# --- diagnostics (item 3) -------------------------------------------------------------------------

def test_startup_log_says_capture_is_enabled_with_the_flush_values(store, monkeypatch, caplog):
    monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEW_FLUSH_SECONDS", "30")
    monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEW_FLUSH_SIZE", "50")
    monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEW_BUFFER_CAP", "700")
    with caplog.at_level(logging.INFO):
        assert pageviews.log_startup_config() is True
    line = next(r.getMessage() for r in caplog.records if "Page-view capture" in r.getMessage())
    assert "ENABLED" in line and "flush_interval=30s" in line and "flush_size=50" in line and "buffer_cap=700" in line


def test_startup_log_warns_loudly_when_capture_is_off(store, monkeypatch, caplog):
    monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEWS", "off")
    with caplog.at_level(logging.INFO):
        assert pageviews.log_startup_config() is False
    (record,) = [r for r in caplog.records if "Page-view capture" in r.getMessage()]
    assert record.levelno == logging.WARNING and "DISABLED" in record.getMessage()
    assert "AUTH_EVENTS_PAGE_VIEWS" in record.getMessage()


def test_registering_the_hook_logs_the_startup_state(monkeypatch, caplog):
    from flask import Flask

    from dashboard import page_view_capture as hook

    monkeypatch.setenv("AUTH_EVENTS_PAGE_VIEWS", "0")

    class _App:
        server = Flask(__name__)

    with caplog.at_level(logging.INFO):
        hook.register_page_view_capture(_App)
    assert any("Page-view capture DISABLED" in r.getMessage() for r in caplog.records)


def test_every_flush_logs_the_event_count_and_the_key_written(store, caplog):
    rec = PageViewRecorder(storage_factory=lambda: store, sleep=lambda s: None)
    rec.record("cda_user", "/monitoring/alerts", "general")
    rec.record("cda_user", "/monitoring/oil", "fleet-overview")
    with caplog.at_level(logging.INFO):
        (key,) = rec.flush()
    messages = [r.getMessage() for r in caplog.records if "Page-view flush" in r.getMessage()]
    assert messages == [f"Page-view flush: 2 event(s) written to {key}"]


def test_a_failed_flush_logs_an_error_with_the_payload(store, caplog):
    class _Down:
        def put(self, *a, **k):
            raise OSError("denied")

    rec = PageViewRecorder(storage_factory=lambda: _Down(), sleep=lambda s: None)
    rec.record("cda_user", "/monitoring/alerts", "general")
    with caplog.at_level(logging.INFO):
        assert rec.flush() == []
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert errors and "NOT stored" in errors[0].getMessage() and "/monitoring/alerts" in errors[0].getMessage()


def test_compaction_reports_read_written_and_rejected_per_event_type(store, caplog):
    login = _login("2026-11-05T15:00:00.000Z", "l1")
    store.put(raw_key(login), json.dumps(login).encode())
    bad_login = dict(_login("2026-11-05T15:05:00.000Z", "l2"), environment="mars")
    store.put(raw_key(bad_login), json.dumps(bad_login).encode())
    bad_view = dict(_view("2026-11-05T15:03:00.000Z", "p3"), path=None)
    body = encode_batch([_view("2026-11-05T15:01:00.000Z", "p1"), _view("2026-11-05T15:02:00.000Z", "p2")])
    store.put(batch_key("2026-11-05", datetime(2026, 11, 5, 16, tzinfo=UTC), "b1"),
              body + json.dumps(bad_view).encode() + b"\n")
    with caplog.at_level(logging.INFO):
        report = compact(store, today=date(2026, 11, 6), retention_days=30)
    (day,) = report.days
    assert (day.read["login"], day.written["login"], day.rejected["login"]) == (1, 1, 1)
    assert (day.read["page_view"], day.written["page_view"], day.rejected["page_view"]) == (2, 2, 1)
    assert "page_view: read=2 written=2 rejected=1" in day.counts_text()
    assert any("login: read=1 written=1 rejected=1" in r.getMessage() for r in caplog.records)
    assert dict(report.totals()["written"]) == {"login": 1, "page_view": 2}
    # a rerun reads the same events again but writes none (no double counting)
    again = compact(store, today=date(2026, 11, 6), retention_days=30).days[0]
    assert again.written["page_view"] == 0 and again.read["page_view"] == 2


# --- the chain, end to end ------------------------------------------------------------------------

def test_page_view_travels_from_capture_to_the_reader_before_and_after_compaction(store):
    """Capture -> `pv_*.jsonl` under raw/dt=<UTC day> -> reader (no compaction yet) -> compaction -> reader again."""
    rec = PageViewRecorder(storage_factory=lambda: store, sleep=lambda s: None)
    assert rec.record("cda_user", "/monitoring/alerts", "general")
    assert rec.record("cda_user", "/not/in/pages/json", None)            # unregistered page: must be kept
    (key,) = rec.flush()
    name = key.rsplit("/", 1)[-1]
    assert key.startswith(f"{settings.RAW_PREFIX}dt=") and name.startswith("pv_") and name.endswith(".jsonl")

    def views():
        data_access.clear_cache()
        frame = data_access.get_events(event_types="page_view")
        return sorted(zip(frame["display_name"], frame["page_id"], frame["path"], frame["username"]))

    before = views()                                                     # only the .jsonl exists: no daily file
    assert before == [("/not/in/pages/json", "unregistered", "/not/in/pages/json", "cda_user"),
                      ("Alertas › Vista General", "monitoreo.alertas.general", "/monitoring/alerts", "cda_user")]

    # compaction (run long after, so the day is closed) must not lose or duplicate them
    report = compact(store, today=date(2099, 1, 1), retention_days=100000)
    assert report.ok and report.days[0].written["page_view"] == 2
    assert views() == before


def test_reader_lists_and_parses_a_jsonl_batch_next_to_login_json_objects(store):
    login = _login("2026-11-05T15:00:00.000Z", "l1")
    store.put(raw_key(login), json.dumps(login).encode())
    good = _view("2026-11-05T15:01:00.000Z", "p1")
    bad = dict(_view("2026-11-05T15:02:00.000Z", "p2"), path="")
    store.put(batch_key("2026-11-05", datetime(2026, 11, 5, 16, tzinfo=UTC), "b1"),
              encode_batch([good]) + json.dumps(bad).encode() + b"\n")
    events = data_access.get_events(date(2026, 11, 5), date(2026, 11, 5))
    assert sorted(events["event_id"]) == ["l1", "p1"]                    # one bad line does not hide the batch


# --- identity: the hook against the real session check (not monkeypatched) ----------------------

def test_hook_identifies_the_user_from_the_flask_session_with_the_real_auth_check(store):
    from flask import Flask

    from config.users import USERS
    from dashboard import page_view_capture as hook

    username = next(iter(USERS))
    app = Flask(__name__)
    app.secret_key = "test"
    app.before_request(hook.capture_page_view)

    @app.route("/_dash-update-component", methods=["POST"])
    def update():
        return "ok"

    rec = pageviews.set_recorder_for_tests(PageViewRecorder(storage_factory=lambda: store, sleep=lambda s: None))
    try:
        client = app.test_client()
        payload = {"output": "..%s.._pages_store.data.." % hook.PAGES_OUTPUT,
                   "inputs": [{"id": "_pages_location", "property": "pathname", "value": "/monitoring/alerts"},
                              {"id": "_pages_location", "property": "search", "value": ""}],
                   "changedPropIds": ["_pages_location.pathname"]}
        client.post("/_dash-update-component", json=payload)             # no session yet: dropped
        assert rec.pending() == 0
        with client.session_transaction() as sess:
            sess["dashboard_user"] = username
        client.post("/_dash-update-component", json=payload)
        assert rec.pending() == 1
    finally:
        rec.shutdown()
        pageviews.set_recorder_for_tests(None)

"""Mailing Spec 3: import boundaries, the management frontend (access, CSRF, edits + audit, environments),
the ``/admin/mailing`` redirect, the dry-run transport and the scheduler host/role switch."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from src.mailing import config, config_store, delivery, store_backend
from tests.mailing_store_support import store_env  # noqa: F401 - fixture

ROOT = Path(__file__).resolve().parents[1]
SECRET = "test-secret-key"


def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module
            for alias in node.names:
                yield f"{node.module}.{alias.name}"


# --------------------------------------------------------------------------- import boundaries (change 1)


def test_the_partitioner_and_the_data_layer_do_not_import_the_mail_package():
    files = list((ROOT / "src" / "data").rglob("*.py")) + [ROOT / "scripts" / "partition_alerts.py"]
    offenders = {str(f.relative_to(ROOT)): name for f in files for name in _imports(f)
                 if name == "src.mailing" or name.startswith("src.mailing.")}
    assert offenders == {}


@pytest.mark.parametrize("forbidden", ["dashboard.components", "dashboard.auth", "config.users"])
def test_the_mail_code_does_not_import_dashboard_modules(forbidden):
    files = list((ROOT / "src" / "mailing").rglob("*.py"))
    offenders = {str(f.relative_to(ROOT)): name for f in files for name in _imports(f)
                 if name == forbidden or name.startswith(forbidden + ".")}
    assert offenders == {}


def test_the_display_package_loads_without_dash():
    import subprocess
    import sys

    code = ("import sys; import src.alerts_display.rows, src.alerts_display.systems, src.alerts_display.ia_message; "
            "bad = [m for m in ('dash', 'plotly') if m in sys.modules]; print(bad); sys.exit(1 if bad else 0)")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


# --------------------------------------------------------------------------- the frontend (change 4)


@pytest.fixture
def frontend(store_env, monkeypatch):  # noqa: F811
    monkeypatch.delenv("DEPLOY_STATUS", raising=False)
    from src.mailing_frontend.app import create_app

    app = create_app(secret_key=SECRET)
    app.config.update(TESTING=True)
    return app


def _login(client, username: str) -> str:
    with client.session_transaction() as session:
        session["dashboard_user"] = username
        session["mailing_frontend_csrf"] = "token-1"
    return "token-1"


def _seed(actor: str = "admin") -> dict:
    config_store.initialize(actor)
    return config_store.read_current()[0]


def test_health_answers_without_a_session(frontend):
    response = frontend.test_client().get("/health")
    assert response.status_code == 200
    assert response.get_json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/", "/recipients", "/settings", "/changes", "/send"])
def test_an_unauthenticated_request_gets_no_data(frontend, path):
    _seed()
    response = frontend.test_client().get(path)
    assert response.status_code == 403
    assert b"@" not in response.data


@pytest.mark.parametrize("path", ["/", "/recipients", "/settings", "/changes"])
def test_a_non_admin_session_gets_no_data(frontend, path):
    _seed()
    client = frontend.test_client()
    _login(client, "cda_user")
    response = client.get(path)
    assert response.status_code == 403
    assert b"@" not in response.data


def test_a_forged_unknown_user_is_refused(frontend):
    client = frontend.test_client()
    _login(client, "someone-not-in-the-registry")
    assert client.get("/").status_code == 403


def test_an_admin_sees_the_screens(frontend):
    doc = _seed()
    client = frontend.test_client()
    _login(client, "admin")
    assert client.get("/").status_code == 200
    page = client.get("/recipients?list=weekly_summary/emin")
    assert page.status_code == 200
    first = doc["recipients"]["weekly_summary/emin"][0]["email"]
    assert first.encode() in page.data
    assert client.get("/settings").status_code == 200
    assert client.get("/changes").status_code == 200


def test_a_post_without_the_csrf_token_is_refused(frontend):
    doc = _seed()
    client = frontend.test_client()
    _login(client, "admin")
    response = client.post("/recipients", data={"list": "weekly_summary/emin", "action": "add", "name": "X",
                                                "email": "x@coddi.ai", "group": config.GROUP_TECHNICAL,
                                                "version": str(doc["version"])})
    assert response.status_code == 400
    assert config_store.read_current()[0]["version"] == doc["version"]


def test_an_admin_edit_is_saved_with_an_audit_entry_naming_the_admin(frontend):
    doc = _seed("seed-actor")
    client = frontend.test_client()
    token = _login(client, "admin")
    response = client.post("/recipients", data={"csrf_token": token, "list": "weekly_summary/emin", "action": "add",
                                                "name": "Nuevo", "email": "nuevo@coddi.ai",
                                                "group": config.GROUP_TECHNICAL, "version": str(doc["version"])})
    assert response.status_code == 302
    saved = config_store.read_current()[0]
    assert saved["version"] == doc["version"] + 1
    assert "nuevo@coddi.ai" in [c["email"] for c in saved["recipients"]["weekly_summary/emin"]]
    latest = config_store.audit_entries()[0]
    assert latest["actor"] == "admin"
    assert latest["version"] == saved["version"]
    assert any(change["path"].startswith("recipients.weekly_summary/emin") for change in latest["changes"])


def test_a_stale_edit_is_refused_and_nothing_changes(frontend):
    doc = _seed()
    client = frontend.test_client()
    token = _login(client, "admin")
    client.post("/recipients", data={"csrf_token": token, "list": "weekly_summary/emin", "action": "add",
                                     "name": "A", "email": "a@coddi.ai", "group": config.GROUP_TECHNICAL,
                                     "version": str(doc["version"])})
    client.post("/recipients", data={"csrf_token": token, "list": "weekly_summary/emin", "action": "add",
                                     "name": "B", "email": "b@coddi.ai", "group": config.GROUP_TECHNICAL,
                                     "version": str(doc["version"])})  # edited from the old version
    saved = config_store.read_current()[0]
    emails = [c["email"] for c in saved["recipients"]["weekly_summary/emin"]]
    assert "a@coddi.ai" in emails and "b@coddi.ai" not in emails


def test_a_settings_edit_takes_effect_for_the_mails(frontend, monkeypatch):
    doc = _seed()
    monkeypatch.setenv("MAILING_CONFIG_SOURCE", "store")
    config_store.reset_cache()
    client = frontend.test_client()
    token = _login(client, "admin")
    form = {"csrf_token": token, "version": str(doc["version"])}
    for name, entry in doc["services"]["weekly_summary"]["clients"].items():
        form.update({f"weekly.{name}.weekday": entry["weekday"], f"weekly.{name}.time": entry["time"]})
        if entry["enabled"]:
            form[f"weekly.{name}.enabled"] = "on"
    form["weekly.emin.time"] = "13:15"
    assert client.post("/settings", data=form).status_code == 302
    config_store.reset_cache()
    assert config_store.weekly_schedule("emin")["time"] == "13:15"
    assert config_store.audit_entries()[0]["actor"] == "admin"


def test_a_non_production_machine_cannot_change_production_keys(frontend, store_env):  # noqa: F811
    doc = _seed()
    assert store_backend.environment() == "development"
    client = frontend.test_client()
    token = _login(client, "admin")
    client.post("/recipients", data={"csrf_token": token, "list": "weekly_summary/emin", "action": "add",
                                     "name": "N", "email": "n@coddi.ai", "group": config.GROUP_TECHNICAL,
                                     "version": str(doc["version"])})
    written = [p.relative_to(store_env).as_posix() for p in Path(store_env).rglob("*.json")]
    assert written and all(path.startswith("mailing/development/") for path in written)
    assert config_store.current_key().startswith("mailing/development/")


def test_outside_production_a_manual_send_offers_coddi_contacts_only(frontend):
    from src.mailing_frontend import views

    contacts = views.allowed_manual_recipients("capstone")
    assert all(contact["group"] != config.GROUP_CLIENT for contact in contacts)


def test_the_overview_highlights_an_unknown_outcome(frontend, monkeypatch):
    from src.mailing_frontend import views

    _seed()
    row = views.OverviewRow(service="weekly_summary", service_label="Resumen semanal", client="emin", enabled=True,
                            schedule="miércoles 12:30", next_send=None, last_outcome="unknown")
    monkeypatch.setattr(views, "overview_rows", lambda *a, **k: [row])
    client = frontend.test_client()
    _login(client, "admin")
    page = client.get("/").get_data(as_text=True)
    assert "outcome-unknown" in page and "Resultado desconocido" in page


# --------------------------------------------------------------------------- redirect (change 4.6)


def test_admin_mailing_redirects_to_the_frontend_when_configured(monkeypatch):
    from dash import dcc

    import dashboard.app  # noqa: F401 - the Dash app must exist before a page module registers itself
    from dashboard.pages import admin_mailing

    monkeypatch.setattr(admin_mailing, "resolve_authenticated_username", lambda: "admin")
    monkeypatch.setenv("MAILING_FRONTEND_URL", "https://example.invalid/mailing/")
    page = admin_mailing.layout()
    assert isinstance(page.children[0], dcc.Location)
    assert page.children[0].href == "https://example.invalid/mailing/"

    monkeypatch.delenv("MAILING_FRONTEND_URL")
    assert not isinstance(getattr(admin_mailing.layout(), "children", [None])[0], dcc.Location)


# --------------------------------------------------------------------------- dry run + scheduler host (change 3)


class _FakeLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        return {"StatusCode": 204}


def test_the_dry_run_transport_never_sends(monkeypatch):
    fake = _FakeLambda()
    monkeypatch.setenv("LAMBDA_FUNCTION_NAME", "arn:aws:lambda:us-east-1:000000000000:function:mail")
    monkeypatch.setenv("MAILING_TRANSPORT", "dry-run")
    monkeypatch.setattr(delivery, "_client", lambda region: fake)
    result = delivery.send_email("Asunto", "<p>x</p>", ["tds@coddi.ai"])
    assert [call["InvocationType"] for call in fake.calls] == ["DryRun"]
    assert not result.ok and result.outcome == delivery.OUTCOME_REJECTED
    assert result.reason == delivery.DRY_RUN_REASON


@pytest.mark.parametrize("host, role, runs", [
    ("dashboard", "dashboard", True),   # today
    ("dashboard", "mailing", False),
    ("mailing", "mailing", True),       # after the cut-over
    ("mailing", "dashboard", False),
])
def test_exactly_one_process_schedules_mails(monkeypatch, host, role, runs):
    monkeypatch.setenv("DEPLOY_STATUS", "production")
    monkeypatch.delenv("MAILING_SCHEDULER_ENABLED", raising=False)
    monkeypatch.setenv("MAILING_SCHEDULER_HOST", host)
    monkeypatch.setenv("MAILING_PROCESS_ROLE", role)
    assert (config.scheduler_disabled_reason() is None) is runs


def test_the_defaults_keep_the_dashboard_as_the_mail_host(monkeypatch):
    monkeypatch.setenv("DEPLOY_STATUS", "production")
    for name in ("MAILING_SCHEDULER_ENABLED", "MAILING_SCHEDULER_HOST", "MAILING_PROCESS_ROLE", "MAILING_TRANSPORT"):
        monkeypatch.delenv(name, raising=False)
    assert config.process_role() == "dashboard" and config.scheduler_host() == "dashboard"
    assert config.scheduler_disabled_reason() is None
    assert not config.dry_run_transport()

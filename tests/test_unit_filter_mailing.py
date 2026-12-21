"""The alert e-mail under the temporary unit filter: only approved units, for every recipient, nothing else changed."""

from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
from flask import Flask, session as flask_session

from config.users import USERS
from src.data import unit_filter
from src.mailing import MailingError, alert_summary, config, delivery, recipients, report, service, state
from tests.alert_partition_support import install_alerts
from tests.conftest import CAPSTONE_CONFIG

SANTIAGO = ZoneInfo("America/Santiago")
ADMIN = next(n for n, u in USERS.items() if u.get("role") == "admin")

HIDDEN = ("CA-31", "CA-93", "CA-89")
APPROVED = ("CA-90", "CA-82", "CA-45")
# (unit, how many alerts) inside the week of Wed 15/07/2026's scheduled e-mail: Mon 06/07 - Sun 12/07 (Chile)
ALERTS = {"CA-90": 3, "CA-82": 1, "CA-45": 2, "CA-31": 5, "CA-93": 2, "CA-89": 1}


@pytest.fixture(autouse=True)
def hermetic(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_DOTENV_LOADED", True)
    monkeypatch.setenv("LAMBDA_FUNCTION_NAME", "arn:aws:lambda:us-east-1:111122223333:function:secret")
    monkeypatch.setenv("DEPLOY_STATUS", "test")
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("MAILING_RETRY_DELAYS", "1")
    monkeypatch.setenv("MAILING_MANUAL_COOLDOWN_SECONDS", "0")
    monkeypatch.setenv("SYNC_DATA", "false")
    monkeypatch.setattr(config, "SCHEDULED_TECHNICAL_ONLY_CLIENTS", frozenset())
    monkeypatch.setattr(config, "MAILING_PARTITION_DEPENDENCY", {})
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset())
    monkeypatch.setattr(config, "DASHBOARD_URL", "https://dash.example/app/")
    __import__("src.mailing.data_sync", fromlist=["x"])._DONE.clear()
    service._manual_locks.clear()
    service._manual_last_success.clear()


def make_alerts(counts=ALERTS):
    rows = []
    for unit, n in counts.items():
        for i in range(n):
            rows.append({
                "UnitId": unit, "sistema": "motor" if i % 2 else "frenos",
                "Timestamp": f"2026-07-{7 + (i % 4):02d} 16:00:00", "Trigger_type": "Telemetria",
            })
    frame = pd.DataFrame(rows)
    frame["Timestamp"] = pd.to_datetime(frame["Timestamp"])
    frame["Trigger_Var"] = "imp_lb_psi"
    frame["componente"] = "engine"
    frame["subsistema"] = "admission"
    frame["FusionID"] = [f"F-{i}" for i in range(len(frame))]
    frame["mensaje_ia"] = "Diagnóstico: Presión anómala en admisión."
    frame["mensaje_ia_eng"] = "Diagnosis: Abnormal intake pressure."
    frame["has_telemetry"] = True
    frame["has_tribology"] = False
    return frame


@pytest.fixture
def alerts(monkeypatch, tmp_path):
    install_alerts(monkeypatch, tmp_path, make_alerts())


@pytest.fixture
def sent(monkeypatch):
    box = {"calls": []}

    def fake_send(subject, html, emails):
        box["calls"].append({"subject": subject, "html": html, "emails": list(emails)})
        return delivery.DeliveryResult(True)

    monkeypatch.setattr(delivery, "send_email", fake_send)
    return box


def request_for_week():
    return report.ReportRequest("capstone", "weekly", date(2026, 7, 6), date(2026, 7, 12), date(2026, 7, 15))


def mentions(html: str, unit: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(unit)}(?![0-9])", html) is not None


# --------------------------------------------------------------------------- the e-mail content


def test_without_the_filter_the_email_covers_every_unit(alerts):
    content = alert_summary.build_alert_summary(request_for_week())
    assert content.meta["total_alerts"] == 14 and content.meta["affected_units"] == 6
    assert all(mentions(content.html, unit) for unit in (*APPROVED, *HIDDEN))


def test_the_email_has_only_the_approved_units_and_their_totals(alerts, unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    content = alert_summary.build_alert_summary(request_for_week())
    assert content.meta["total_alerts"] == 6 and content.meta["affected_units"] == 3
    assert "6 alertas en 3 unidades" in content.html
    assert all(mentions(content.html, unit) for unit in APPROVED)
    assert not any(mentions(content.html, unit) for unit in HIDDEN)
    # nothing derived from the hidden units survives either: the sentence names approved units only
    assert not any(unit in content.html for unit in ("CA-31", "CA-93", "CA-89"))


def test_a_week_with_only_hidden_alerts_gives_the_empty_email_not_a_leak(monkeypatch, tmp_path, unit_filter_config):
    install_alerts(monkeypatch, tmp_path, make_alerts({"CA-31": 4, "CA-93": 1}))
    unit_filter_config(CAPSTONE_CONFIG)
    content = alert_summary.build_alert_summary(request_for_week())
    assert content.meta["total_alerts"] == 0
    assert not any(unit in content.html for unit in ("CA-31", "CA-93"))


def test_the_email_filter_follows_the_config_not_the_code(alerts, unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    assert alert_summary.build_alert_summary(request_for_week()).meta["total_alerts"] == 6
    unit_filter_config(CAPSTONE_CONFIG.replace("CA90,", "CA90, CA31,"))  # one more approved unit
    assert alert_summary.build_alert_summary(request_for_week()).meta["total_alerts"] == 11
    unit_filter_config("enabled: false\n")
    assert alert_summary.build_alert_summary(request_for_week()).meta["total_alerts"] == 14
    unit_filter_config(CAPSTONE_CONFIG)
    unit_filter_config(None)  # the file is deleted
    assert alert_summary.build_alert_summary(request_for_week()).meta["total_alerts"] == 14


def test_a_broken_config_blocks_the_email_instead_of_sending_it_unfiltered(alerts, unit_filter_config):
    unit_filter_config("clients: [broken")
    with pytest.raises(MailingError) as info:  # "data unavailable": nothing is built, nothing is sent
        alert_summary.build_alert_summary(request_for_week())
    assert info.value.code == "data_unavailable"


def test_alerts_are_still_generated_and_stored_for_every_unit(alerts, unit_filter_config):
    """Only the delivery is filtered: the partitions (and the page of an admin) still hold every alert."""
    unit_filter_config(CAPSTONE_CONFIG)
    from src.data.loaders import load_alerts_for_scope

    stored = load_alerts_for_scope("capstone")  # no viewer: the partitions as they are
    assert len(stored) == 14 and set(stored["UnitId"]) == {*APPROVED, *HIDDEN}
    # the records the e-mail starts from are the whole client's; the filter is applied after them
    assert len(alert_summary.load_period_records("capstone", date(2026, 7, 6), date(2026, 7, 12))) == 14


def test_other_clients_emails_are_unchanged(monkeypatch, tmp_path, unit_filter_config):
    install_alerts(monkeypatch, tmp_path, make_alerts({"T_9": 2, "T_15": 1}), client="emin")
    unit_filter_config(CAPSTONE_CONFIG)
    request = report.ReportRequest("emin", "weekly", date(2026, 7, 6), date(2026, 7, 12), date(2026, 7, 15))
    assert alert_summary.build_alert_summary(request).meta["total_alerts"] == 3


# --------------------------------------------------------------------------- every recipient gets the same e-mail


def test_a_manual_send_gives_client_and_internal_recipients_the_identical_filtered_email(
    alerts, sent, unit_filter_config, monkeypatch
):
    unit_filter_config(CAPSTONE_CONFIG)
    flask_app = Flask(__name__)
    flask_app.secret_key = "test-secret-key-with-enough-entropy"
    client_contacts = [r["email"] for r in config.MAILING_RECIPIENTS["capstone"][:2]]
    internal = [config.CODDI_RECIPIENTS["management"][0]["email"]]
    with flask_app.test_request_context():
        flask_session["dashboard_user"] = ADMIN
        user = {"username": ADMIN, "role": "admin", "clients": []}
        result = service.send_manual(
            "capstone", [*client_contacts, *internal], user, now=datetime(2026, 7, 15, 12, tzinfo=SANTIAGO)
        )
    assert result["ok"]
    assert len(sent["calls"]) == 1                         # ONE e-mail, to everybody: nobody gets a different body
    call = sent["calls"][0]
    assert set(client_contacts + internal) <= set(call["emails"])
    assert any(email in call["emails"] for email in recipients.technical_emails("capstone"))
    assert "6 alertas en 3 unidades" in call["html"]
    assert not any(mentions(call["html"], unit) for unit in HIDDEN)


def test_the_admin_preview_is_the_same_filtered_email_the_recipients_get(alerts, unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    flask_app = Flask(__name__)
    flask_app.secret_key = "test-secret-key-with-enough-entropy"
    with flask_app.test_request_context():
        flask_session["dashboard_user"] = ADMIN  # an admin sees the whole fleet on the DASHBOARD...
        user = {"username": ADMIN, "role": "admin", "clients": []}
        preview = service.build_preview("capstone", user, now=datetime(2026, 7, 15, 12, tzinfo=SANTIAGO))
    # ...but the preview of the e-mail is the e-mail: no hidden unit in it either
    assert "6 alertas en 3 unidades" in preview["html"]
    assert not any(mentions(preview["html"], unit) for unit in HIDDEN)


def test_the_scheduled_send_reaches_client_and_internal_recipients_with_the_same_filtered_email(
    alerts, sent, unit_filter_config
):
    unit_filter_config(CAPSTONE_CONFIG)
    assert service.run_scheduled("capstone", date(2026, 7, 15), sleep=lambda _: None) == "sent"
    assert len(sent["calls"]) == 1
    call = sent["calls"][0]
    client_emails = {r["email"] for r in config.MAILING_RECIPIENTS["capstone"] if r["send_email"]}
    internal_emails = set(recipients.technical_emails("capstone")) | {
        r["email"] for r in config.CODDI_RECIPIENTS["management"] if r["send_email"]
    }
    assert client_emails <= set(call["emails"]) and internal_emails <= set(call["emails"])
    assert "6 alertas en 3 unidades" in call["html"]
    assert not any(mentions(call["html"], unit) for unit in HIDDEN)


def test_removing_the_filter_restores_the_full_email_for_everyone(alerts, sent, unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    unit_filter_config(None)
    assert service.run_scheduled("capstone", date(2026, 7, 15), sleep=lambda _: None) == "sent"
    assert "14 alertas en 6 unidades" in sent["calls"][0]["html"]
    assert all(mentions(sent["calls"][0]["html"], unit) for unit in HIDDEN)


def test_the_erratum_send_is_filtered_too(alerts, sent, unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    preview = service.build_erratum_preview("capstone", date(2026, 7, 15))
    assert not any(mentions(preview["html"], unit) for unit in HIDDEN)


# --------------------------------------------------------------------------- the "alerts were created" check


def test_the_alert_creation_check_counts_every_unit_so_a_hidden_only_week_still_sends(
    monkeypatch, tmp_path, sent, unit_filter_config
):
    """MAILING_REQUIRE_ALERTS asks whether the 07:00 creation ran, which the filter must not change."""
    install_alerts(monkeypatch, tmp_path, make_alerts({"CA-31": 4, "CA-93": 1}))
    monkeypatch.setattr(config, "MAILING_REQUIRE_ALERTS", frozenset({"capstone"}))
    unit_filter_config(CAPSTONE_CONFIG)
    assert service.alerts_generated_problem("capstone", date(2026, 7, 15)) is None
    assert service.run_scheduled("capstone", date(2026, 7, 15), sleep=lambda _: None) == "sent"
    html = sent["calls"][0]["html"]
    assert not any(unit in html for unit in ("CA-31", "CA-93"))
    assert state  # the marker module is what makes the send exactly-once; untouched by the filter

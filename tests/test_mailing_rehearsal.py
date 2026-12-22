"""Mail rehearsal (src/mailing/rehearsal.py): configuration, the transport guard, one claimed run that writes nothing the
real mails read, and the scheduler hook."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src.mailing import delivery, periods, rehearsal
from src.mailing.scheduler import MailingScheduler
from tests.mailing_store_support import store_env  # noqa: F401 - fixture

ALLOWED = "patricio@coddi.ai,francisco@coddi.ai"
TZ = periods.chile_tz()


class _FakeLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        return {"StatusCode": 200}

    def recipients(self):
        out = []
        for call in self.calls:
            body = json.loads(call["Payload"])["body"]
            body = json.loads(body) if isinstance(body, str) else body
            out.append(body)
        return out


@pytest.fixture
def world(monkeypatch, tmp_path, store_env):  # noqa: F811
    fake = _FakeLambda()
    monkeypatch.setenv("MAILING_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEPLOY_STATUS", "production")
    monkeypatch.setenv("LAMBDA_FUNCTION_NAME", "arn:aws:lambda:us-east-1:000000000000:function:mail")
    monkeypatch.setenv(rehearsal.ENV_RECIPIENTS, ALLOWED)
    monkeypatch.delenv("MAILING_TRANSPORT", raising=False)
    monkeypatch.setattr(delivery, "_client", lambda region: fake)
    monkeypatch.setattr("src.mailing.data_sync.sync_before_send", lambda *a, **k: False)
    return fake, tmp_path / "state"


def _payload_text(call) -> str:
    return call["Payload"].decode("utf-8") if isinstance(call["Payload"], bytes) else str(call["Payload"])


# --------------------------------------------------------------------------- configuration


def test_recipients_must_be_coddi_addresses(monkeypatch):
    monkeypatch.setenv(rehearsal.ENV_RECIPIENTS, "patricio@coddi.ai, someone@client.cl")
    with pytest.raises(rehearsal.RehearsalConfigError):
        rehearsal.recipients()


@pytest.mark.parametrize("raw", ["", "  ", "not-an-address", ",".join(f"u{i}@coddi.ai" for i in range(6))])
def test_empty_malformed_or_long_lists_are_refused(monkeypatch, raw):
    monkeypatch.setenv(rehearsal.ENV_RECIPIENTS, raw)
    with pytest.raises(rehearsal.RehearsalConfigError):
        rehearsal.recipients()


def test_recipients_are_deduplicated(monkeypatch):
    monkeypatch.setenv(rehearsal.ENV_RECIPIENTS, "patricio@coddi.ai; PATRICIO@coddi.ai francisco@coddi.ai")
    assert rehearsal.recipients() == ["patricio@coddi.ai", "francisco@coddi.ai"]


def test_the_rehearsal_is_due_only_inside_its_window(monkeypatch, store_env):  # noqa: F811
    monkeypatch.setenv(rehearsal.ENV_AT, "2026-12-29T11:00")
    at = datetime(2026, 12, 29, 11, 0, tzinfo=TZ)
    assert rehearsal.due(at - timedelta(minutes=1)) is None
    assert rehearsal.due(at) == at
    assert rehearsal.due(at + timedelta(minutes=10)) == at
    assert rehearsal.due(at + timedelta(hours=2)) is None
    monkeypatch.delenv(rehearsal.ENV_AT)
    assert rehearsal.due(at) is None


def test_a_malformed_moment_never_runs(monkeypatch, store_env):  # noqa: F811
    monkeypatch.setenv(rehearsal.ENV_AT, "tuesday at eleven")
    assert rehearsal.due(datetime(2026, 12, 29, 11, 0, tzinfo=TZ)) is None


def test_outside_production_it_needs_the_dry_run_transport(monkeypatch):
    monkeypatch.delenv("DEPLOY_STATUS", raising=False)
    monkeypatch.delenv("MAILING_TRANSPORT", raising=False)
    assert rehearsal.allowed_here()
    monkeypatch.setenv("MAILING_TRANSPORT", "dry-run")
    assert rehearsal.allowed_here() is None


# --------------------------------------------------------------------------- the transport guard


def test_the_guard_refuses_any_recipient_outside_the_list(world):
    fake, _ = world
    with delivery.restricted_to(["patricio@coddi.ai"]):
        refused = delivery.send_email("s", "<p>x</p>", ["patricio@coddi.ai", "client@client.cl"])
        allowed = delivery.send_email("s", "<p>x</p>", ["PATRICIO@coddi.ai"])
    assert not refused.ok and refused.outcome == delivery.OUTCOME_REJECTED
    assert refused.reason == delivery.RESTRICTED_REASON
    assert allowed.ok
    assert len(fake.calls) == 1
    assert "client@client.cl" not in _payload_text(fake.calls[0])


def test_the_guard_is_off_outside_the_block(world):
    fake, _ = world
    with delivery.restricted_to(["patricio@coddi.ai"]):
        pass
    assert delivery.send_email("s", "<p>x</p>", ["client@client.cl"]).ok
    assert len(fake.calls) == 1


# --------------------------------------------------------------------------- one run


def _stub_mails(monkeypatch, sneaky_recipient=None):
    """Three stand-in mails; one of them tries to add a client address, as a bug upstream would."""
    monkeypatch.setattr(rehearsal, "plan", lambda: [("weekly_summary", "capstone"), ("weekly_summary", "emin"),
                                                    ("fleet_critical", "emin")])

    def builder(mail, client, now, emails):
        def build():
            item = rehearsal.Item(mail, client, rehearsal.STATUS_SKIPPED)
            if mail == "fleet_critical":
                item.status, item.detail = rehearsal.STATUS_STOPPED, "no package for the cut"
                return item
            targets = emails + ([sneaky_recipient] if sneaky_recipient and client == "emin" else [])
            return rehearsal._send(item, f"{client} resumen", "<p>contenido</p>", targets)
        return build

    monkeypatch.setattr(rehearsal, "_builder", builder)


def test_a_run_sends_only_to_the_list_marks_subjects_and_reports(world, monkeypatch):
    fake, state = world
    _stub_mails(monkeypatch, sneaky_recipient="client@client.cl")
    at = datetime(2026, 12, 29, 11, 0, tzinfo=TZ)
    result = rehearsal.run(at, now=at)

    by_client = {item.client + item.mail: item for item in result.items}
    assert by_client["capstoneweekly_summary"].status == rehearsal.STATUS_SENT
    assert by_client["capstoneweekly_summary"].subject.startswith("[PRUEBA] ")
    assert by_client["eminweekly_summary"].status == rehearsal.STATUS_FAILED      # the guard refused it
    assert by_client["eminfleet_critical"].status == rehearsal.STATUS_STOPPED
    assert result.report_status == rehearsal.STATUS_SENT
    assert len(fake.calls) == 2                                                    # capstone + the report
    assert all("client@client.cl" not in _payload_text(call) for call in fake.calls)
    assert "Ensayo de correos" in _payload_text(fake.calls[-1])


def test_a_run_is_claimed_once_and_writes_only_its_own_record(world, monkeypatch, store_env):  # noqa: F811
    fake, state = world
    _stub_mails(monkeypatch)
    at = datetime(2026, 12, 29, 11, 0, tzinfo=TZ)
    assert rehearsal.run(at, now=at) is not None
    assert rehearsal.run(at, now=at) is None
    written = sorted(p.relative_to(state).as_posix() for p in state.rglob("*") if p.is_file())
    assert written == ["rehearsal/2026-12-29T1100.json"]
    record = json.loads((state / "rehearsal" / "2026-12-29T1100.json").read_text(encoding="utf-8"))
    assert record["status"] == "done" and record["counts"][rehearsal.STATUS_SENT] == 2
    assert "@" not in json.dumps(record)                                            # no address in the record
    assert not Path(store_env).exists() or not list(Path(store_env).rglob("*.json"))  # default switches: no store


def test_with_the_store_on_the_claim_lives_under_the_rehearsal_service(world, monkeypatch, store_env):  # noqa: F811
    _stub_mails(monkeypatch)
    monkeypatch.setenv("MAILING_STATE_DUAL_WRITE", "true")
    at = datetime(2026, 12, 29, 11, 0, tzinfo=TZ)
    rehearsal.run(at, now=at)
    keys = [p.relative_to(store_env).as_posix() for p in Path(store_env).rglob("*.json")]
    assert keys and all("/claims/rehearsal/" in key for key in keys)


def test_a_bad_list_sends_nothing(world, monkeypatch):
    fake, _ = world
    _stub_mails(monkeypatch)
    monkeypatch.setenv(rehearsal.ENV_RECIPIENTS, "someone@client.cl")
    at = datetime(2026, 12, 29, 11, 0, tzinfo=TZ)
    assert rehearsal.run(at, now=at) is None
    assert fake.calls == []


def test_a_mail_that_crashes_does_not_stop_the_others(world, monkeypatch):
    fake, _ = world
    monkeypatch.setattr(rehearsal, "plan", lambda: [("weekly_summary", "capstone"), ("weekly_summary", "emin")])

    def builder(mail, client, now, emails):
        if client == "capstone":
            def boom():
                raise RuntimeError("partition unreadable")
            return boom
        return lambda: rehearsal._send(rehearsal.Item(mail, client, ""), "ok", "<p>x</p>", emails)

    monkeypatch.setattr(rehearsal, "_builder", builder)
    at = datetime(2026, 12, 29, 11, 0, tzinfo=TZ)
    result = rehearsal.run(at, now=at)
    assert [item.status for item in result.items] == [rehearsal.STATUS_FAILED, rehearsal.STATUS_SENT]


def test_the_weekly_rehearsal_stops_on_the_partitioner_gate(world, monkeypatch):
    fake, _ = world
    monkeypatch.setattr(rehearsal, "_gate", lambda client, now: "run 08:00 failed for emin")
    monkeypatch.setattr("src.mailing.config.MAILING_PARTITION_DEPENDENCY", frozenset({"emin"}), raising=False)
    item = rehearsal.rehearse_weekly("emin", datetime(2026, 12, 29, 11, 0, tzinfo=TZ), ["patricio@coddi.ai"])
    assert item.status == rehearsal.STATUS_GATED and "08:00" in item.detail
    assert fake.calls == []


def test_the_weekly_rehearsal_never_claims_the_real_week(world, monkeypatch):
    from src.mailing import service, state

    fake, state_dir = world
    monkeypatch.setattr(rehearsal, "_gate", lambda client, now: None)
    monkeypatch.setattr(service, "_build_report",
                        lambda *a, **k: type("C", (), {"subject": "Resumen", "html": "<p>x</p>"})())
    monkeypatch.setattr(service, "alerts_generated_problem", lambda *a, **k: None)
    item = rehearsal.rehearse_weekly("emin", datetime(2026, 12, 29, 11, 0, tzinfo=TZ), ["patricio@coddi.ai"])
    assert item.status == rehearsal.STATUS_SENT
    assert not state_dir.exists() or not list(state_dir.rglob("*.json"))
    assert state.claim("emin", datetime(2026, 12, 30).date(), week="2026-W53") is True   # the real slot is still free


# --------------------------------------------------------------------------- scheduler


def test_the_scheduler_starts_the_rehearsal_once(monkeypatch, store_env):  # noqa: F811
    monkeypatch.setenv(rehearsal.ENV_AT, "2026-12-29T11:00")
    runs = []
    scheduler = MailingScheduler(rehearsal_runner=lambda moment: runs.append(moment))
    at = datetime(2026, 12, 29, 11, 0, tzinfo=TZ)
    assert scheduler.tick_rehearsal(at + timedelta(minutes=1)) == "2026-12-29T1100"
    assert scheduler.tick_rehearsal(at + timedelta(minutes=2)) is None
    for worker in scheduler._workers:
        worker.join(timeout=5)
    assert runs == [at]


def test_without_a_moment_the_scheduler_does_nothing(monkeypatch, store_env):  # noqa: F811
    monkeypatch.delenv(rehearsal.ENV_AT, raising=False)
    scheduler = MailingScheduler(rehearsal_runner=lambda moment: pytest.fail("must not run"))
    assert scheduler.tick_rehearsal(datetime(2026, 12, 29, 11, 0, tzinfo=TZ)) is None

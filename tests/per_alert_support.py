"""Test support for the per-alert mail engine (Spec 4): an in-memory alert world and a worker that runs a check in its own
process (two-process "at most once" test). Kept importable at module level so ``multiprocessing`` (spawn) can load it."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, time as day_time, timezone
from pathlib import Path

import pandas as pd


def index_frame(alerts: list[dict]) -> pd.DataFrame:
    """The light index columns the engine reads: FusionID, UnitId, week, first_seen_at (aware UTC or None)."""
    return pd.DataFrame({
        "FusionID": [a["id"] for a in alerts],
        "UnitId": [a.get("unit", "CAEX-01") for a in alerts],
        "week": [a.get("week", "2026-12-14") for a in alerts],
        "first_seen_at": pd.Series([a.get("first_seen") for a in alerts], dtype="object"),
    })


def rows_frame(alerts: list[dict], with_severity: bool = True) -> pd.DataFrame:
    data = {
        "FusionID": [a["id"] for a in alerts],
        "UnitId": [a.get("unit", "CAEX-01") for a in alerts],
        "Timestamp": [a.get("observed", "2026-12-14 10:00:00") for a in alerts],
        "sistema": [a.get("system", "Motor") for a in alerts],
        "mensaje_ia": [a.get("message", "DIAGNÓSTICO: x") for a in alerts],
    }
    if with_severity:
        data["severity"] = [a.get("severity", "medium") for a in alerts]
    return pd.DataFrame(data)


def _worker(args: tuple) -> None:
    """Run one check in this process against the shared ledger folder; record what was 'sent' in ``out``."""
    state_dir, world_file, out_file, now_iso = args
    os.environ["MAILING_STATE_DIR"] = state_dir
    os.environ["DEPLOY_STATUS"] = "production"
    from src.mailing import config, per_alert_engine as engine
    from src.mailing.per_alert_config import ClientSettings

    config._DOTENV_LOADED = True
    alerts = json.loads(Path(world_file).read_text(encoding="utf-8"))
    for alert in alerts:
        alert["first_seen"] = datetime.fromisoformat(alert["first_seen"]) if alert.get("first_seen") else None
    sent: list[str] = []

    def transport(context, recipients):
        sent.append(context["alert_id"])
        return engine.Outcome(engine.OUTCOME_ACCEPTED, "test")

    deps = engine.Dependencies(
        index_reader=lambda client: index_frame(alerts),
        rows_reader=lambda client, ids, weeks: rows_frame([a for a in alerts if a["id"] in set(ids)]),
        gate=lambda client, day, start: None,
        transport=transport,
        unit_visible=lambda client, unit: True,
        legacy_entries=lambda client: {},
        enrich=lambda client, frame: frame,
        recipients=lambda settings: ["tecnico@example.com"],
    )
    engine.run_check("emin", date(2026, 12, 21), day_time(12, 0), now=datetime.fromisoformat(now_iso), deps=deps,
                     settings=ClientSettings("emin", enabled=True), claim=False)
    Path(out_file).write_text(json.dumps(sent), encoding="utf-8")


def utc(year, month, day, hour=0, minute=0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)

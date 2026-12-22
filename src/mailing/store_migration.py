"""Legacy import and dual-write comparison for the mailing state store (mailing Spec 2, change 1.4).

* :func:`import_legacy` copies what ``logs/mailing`` holds into the store, idempotently (create-if-absent: a record the
  store already has is left alone, so running it twice changes nothing):
    - weekly summary markers ``scheduled_{client}_{date}.json`` -> ``claims/weekly_summary/{client}/{ISO week of period}``
    - erratum markers ``erratum_{client}_{date}.json``           -> ``claims/weekly_summary_erratum/{client}/{date}``
    - high-severity slot markers ``high_severity_HHMM_{client}_{date}.json`` -> ``claims/high_severity_check/...``
    - the handled list ``high_severity/{client}.json`` -> one ledger object per alert (``baseline`` / ``sending`` /
      ``sent`` as they are) and the activation claim; nothing becomes pending, so no existing alert is re-mailed
    - fleet records ``fleet_history/{kind}_{client}_{date}.json`` -> ``claims/{kind}/{client}/{date}``, the Monday
      ``snapshot`` included
  ``dry_run=True`` writes nothing and reports what would be created.
* :func:`compare` lists the differences between the files and the store (the acceptance check after dual-write).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import config, periods, state_store, store_backend
from .state import SERVICE_ERRATUM, SERVICE_HIGH_SEVERITY_CHECK, SERVICE_WEEKLY, period_week

_SCHEDULED = re.compile(r"^scheduled_(?P<client>[a-z0-9_\-]+)_(?P<date>\d{4}-\d{2}-\d{2})\.json$")
_ERRATUM = re.compile(r"^erratum_(?P<client>[a-z0-9_\-]+)_(?P<date>\d{4}-\d{2}-\d{2})\.json$")
_HIGH_SEVERITY = re.compile(r"^high_severity_(?P<slot>\d{4})_(?P<client>[a-z0-9_\-]+)_(?P<date>\d{4}-\d{2}-\d{2})\.json$")
_FLEET = re.compile(r"^(?P<kind>fleet_[a-z]+)_(?P<client>[a-z0-9_\-]+)_(?P<date>\d{4}-\d{2}-\d{2})\.json$")


@dataclass
class ImportReport:
    dry_run: bool
    created: List[str] = field(default_factory=list)
    already_present: List[str] = field(default_factory=list)
    unreadable: List[str] = field(default_factory=list)

    def summary(self) -> str:
        verb = "would create" if self.dry_run else "created"
        return (f"{verb} {len(self.created)}, already in the store {len(self.already_present)}, "
                f"unreadable {len(self.unreadable)}")


def _read(path: Path) -> Optional[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def legacy_records(state_dir: Optional[Path] = None) -> List[Tuple[str, dict, str]]:
    """``(store key, record, source file)`` for every legacy record. Records that cannot be read are returned with
    ``None`` as the record."""
    state_dir = Path(state_dir or config.get_state_dir())
    out: List[Tuple[str, dict, str]] = []
    for path in sorted(state_dir.glob("*.json")):
        name = path.name
        data = _read(path)
        match = _SCHEDULED.match(name)
        if match:
            day = date.fromisoformat(match["date"])
            week = (data or {}).get("week") or period_week(periods.compute_period("weekly", day).start)
            key = state_store.claim_key(SERVICE_WEEKLY, match["client"], week)
            out.append((key, _as_claim(SERVICE_WEEKLY, match["client"], week, data, scheduled_date=match["date"]), name))
            continue
        match = _ERRATUM.match(name)
        if match:
            key = state_store.claim_key(SERVICE_ERRATUM, match["client"], match["date"])
            out.append((key, _as_claim(SERVICE_ERRATUM, match["client"], match["date"], data), name))
            continue
        match = _HIGH_SEVERITY.match(name)
        if match:
            slot_key = f"{match['date']}_{match['slot']}"
            key = state_store.claim_key(SERVICE_HIGH_SEVERITY_CHECK, match["client"], slot_key)
            out.append((key, _as_claim(SERVICE_HIGH_SEVERITY_CHECK, match["client"], slot_key, data), name))
    for path in sorted((state_dir / "fleet_history").glob("*.json")):
        match = _FLEET.match(path.name)
        if not match:
            continue
        data = _read(path)
        key = state_store.claim_key(match["kind"], match["client"], match["date"])
        out.append((key, _as_claim(match["kind"], match["client"], match["date"], data), f"fleet_history/{path.name}"))
    for path in sorted((state_dir / "high_severity").glob("*.json")):
        client = path.stem
        data = _read(path)
        if data is None or not isinstance(data.get("handled"), dict):
            out.append((f"(handled list {client})", None, f"high_severity/{path.name}"))
            continue
        activation = state_store.claim_key("high_severity_activation", client, "activated")
        out.append((activation, {"service": "high_severity_activation", "client": client, "slot_key": "activated",
                                 "status": "activated", "claimed_at": data.get("activated_at"), "source": "v1",
                                 "imported_from": f"high_severity/{path.name}"}, f"high_severity/{path.name}"))
        for fusion_id, entry in sorted(data["handled"].items()):
            key = state_store.ledger_key("high_severity", client, str(fusion_id))
            record = {"service": "high_severity", "client": client, "alert_id": str(fusion_id), "source": "v1",
                      "status": entry.get("status"), "at": entry.get("at"),
                      "history": [{"status": entry.get("status"), "at": entry.get("at")}],
                      "imported_from": f"high_severity/{path.name}"}
            out.append((key, record, f"high_severity/{path.name}"))
    return out


def _as_claim(service: str, client: str, slot_key: str, data: Optional[dict], **extra) -> Optional[dict]:
    if data is None:
        return None
    record = {"service": service, "client": client, "slot_key": slot_key, "source": "v1", **extra}
    record.update(data)
    record["imported_from"] = "logs/mailing"
    return record


def import_legacy(dry_run: bool = True, state_dir: Optional[Path] = None, backend=None) -> ImportReport:
    backend = backend or store_backend.get_backend()
    report = ImportReport(dry_run=dry_run)
    for key, record, source in legacy_records(state_dir):
        if record is None:
            report.unreadable.append(source)
            continue
        if backend.get(key) is not None:
            report.already_present.append(key)
            continue
        if dry_run:
            report.created.append(key)
            continue
        if backend.create(key, record):
            report.created.append(key)
        else:
            report.already_present.append(key)
    return report


_COMPARED = ("status", "snapshot", "reference_day", "baseline_day", "run")


def compare(state_dir: Optional[Path] = None, backend=None) -> List[str]:
    """Differences between the file records and the store (status and, for fleet records, the data behind the mail)."""
    backend = backend or store_backend.get_backend()
    problems: List[str] = []
    for key, record, source in legacy_records(state_dir):
        if record is None:
            problems.append(f"{source}: unreadable")
            continue
        found = backend.get(key)
        if found is None:
            problems.append(f"{source}: missing in the store ({key})")
            continue
        stored = found[0]
        file_status, store_status = record.get("status"), stored.get("status")
        # The store names the claim ``claimed`` where a file says ``sending`` / ``running``.
        if not (file_status == store_status or {file_status, store_status} <= {"sending", "running", "claimed"}):
            problems.append(f"{source}: status {file_status!r} in the file, {store_status!r} in the store")
        for name in _COMPARED[1:]:
            if name in record and record.get(name) != stored.get(name):
                problems.append(f"{source}: {name} differs")
    return problems

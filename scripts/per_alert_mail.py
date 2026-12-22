"""Per-alert mail engine (mailing Spec 4): admin operation and shadow-mode comparison report. Sends no mail.

    python scripts/per_alert_mail.py release --client emin
        "Release held alerts for {client}": alerts held by the re-issue guard become candidates again for the next check,
        only while they are within 24 hours of their creation time. Run it where the engine's ledger lives (the
        production mailing state folder, ``MAILING_STATE_DIR`` / ``logs/mailing``). A frontend button comes with Spec 3.

    python scripts/per_alert_mail.py report --client emin --from 2027-01-04 --to 2027-01-17 [--output report.md]
        The shadow-mode comparison over those days (America/Santiago calendar days, both included): alerts eligible
        ("would send"), alerts the legacy high-severity mail sent, the overlap, expired alerts (with reasons), re-issue
        guard activations, gate failures and exclusions by criterion. Reads the engine's ledger and check log and the
        legacy handled list; writes nothing but the report.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from src.mailing import high_severity_store, periods  # noqa: E402
from src.mailing import per_alert_engine as engine  # noqa: E402
from src.mailing import per_alert_ledger as ledger_module  # noqa: E402


def _local_day(stamp: str | None) -> date | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp).astimezone(periods.chile_tz()).date()
    except ValueError:
        return None


def _local(stamp: str | None) -> str:
    if not stamp:
        return "-"
    return datetime.fromisoformat(stamp).astimezone(periods.chile_tz()).strftime("%Y-%m-%d %H:%M")


def build_report(client: str, start: date, end: date, *, ledger_root: Path | None = None,
                 legacy_entries: dict | None = None) -> str:
    ledger = ledger_module.Ledger(client, mode="shadow", root=ledger_root)
    in_range = lambda stamp: (lambda d: d is not None and start <= d <= end)(_local_day(stamp))  # noqa: E731

    entries = ledger.entries()
    would = [e for e in entries if e.get("state") == ledger_module.SENT and in_range(e.get("updated_at"))]
    expired = [e for e in entries if e.get("state") == ledger_module.EXPIRED and in_range(e.get("updated_at"))]
    excluded = [e for e in entries if e.get("state") == ledger_module.EXCLUDED and in_range(e.get("updated_at"))]
    unknown = [e for e in entries if e.get("state") == ledger_module.UNKNOWN and in_range(e.get("updated_at"))]
    failed = [e for e in entries if e.get("state") == ledger_module.FAILED and in_range(e.get("updated_at"))]
    held = [e for e in entries if e.get("state") == ledger_module.BASELINE and e.get("reason") == ledger_module.REASON_GUARD
            and in_range(e.get("created_at"))]

    legacy = legacy_entries if legacy_entries is not None else high_severity_store.entries(client)
    legacy_sent = {fid: item for fid, item in legacy.items()
                   if item.get("status") == high_severity_store.STATUS_SENT and in_range(item.get("at"))}

    log = [r for r in ledger.read_log() if r.get("check_start_utc") and in_range(r.get("check_start_utc"))]
    gate = [r for r in log if r.get("status") == engine.STATUS_GATE]
    guard = [r for r in log if r.get("status") == engine.STATUS_GUARD]
    checks = Counter(r.get("status") for r in log)

    would_ids = {e["alert_id"] for e in would}
    both = sorted(would_ids & set(legacy_sent))
    lines = [
        f"# Per-alert mail engine: shadow-mode comparison, {client}",
        "",
        f"Days: {start.isoformat()} to {end.isoformat()} (America/Santiago, both included). "
        "Shadow mode: the engine sent nothing; \"eligible\" means it would have sent.",
        "",
        "| Measure | Count |",
        "|---|---|",
        f"| Checks run (by outcome) | {dict(sorted(checks.items())) or 0} |",
        f"| Alerts eligible (would send) | {len(would)} |",
        f"| Alerts the legacy high-severity mail sent | {len(legacy_sent)} |",
        f"| Eligible and sent by the legacy mail | {len(both)} |",
        f"| Eligible, not sent by the legacy mail | {len(would_ids - set(legacy_sent))} |",
        f"| Sent by the legacy mail, not eligible | {len(set(legacy_sent) - would_ids)} |",
        f"| Expired (never mailed) | {len(expired)} |",
        f"| Excluded by a criterion | {len(excluded)} |",
        f"| Outcome unknown / rejected | {len(unknown)} / {len(failed)} |",
        f"| Re-issue guard activations (ids held) | {len(guard)} ({len(held)}) |",
        f"| Gate failures (checks not run) | {len(gate)} |",
        "",
    ]
    if excluded:
        by = Counter(e.get("criterion") for e in excluded)
        lines += ["## Exclusions by criterion", "", "| Criterion | Alerts |", "|---|---|"]
        lines += [f"| {name} | {count} |" for name, count in sorted(by.items())] + [""]
    if would:
        lines += ["## Eligible alerts", "", "| Alert | Unit | Creation (local) | Basis | Age at check (h) | Legacy sent |",
                  "|---|---|---|---|---|---|"]
        for e in sorted(would, key=lambda item: item.get("creation_time") or ""):
            context = e.get("context") or {}
            lines.append(f"| {e['alert_id']} | {context.get('unit') or '-'} | {_local(e.get('creation_time'))} | "
                         f"{e.get('creation_basis', '-')} | {context.get('age_hours', '-')} | "
                         f"{'yes' if e['alert_id'] in legacy_sent else 'no'} |")
        lines.append("")
    if legacy_sent:
        lines += ["## Legacy sends not eligible", "", "| Alert | Legacy sent at (local) | Engine state |", "|---|---|---|"]
        for fid in sorted(set(legacy_sent) - would_ids):
            entry = ledger.get(fid)
            engine_state = (entry or {}).get("state") or ("baseline" if fid in ledger.baseline_ids() else "not seen")
            lines.append(f"| {fid} | {_local(legacy_sent[fid].get('at'))} | {engine_state} |")
        lines.append("")
    if expired:
        lines += ["## Expired alerts", "", "| Alert | Creation (local) | Reason |", "|---|---|---|"]
        lines += [f"| {e['alert_id']} | {_local(e.get('creation_time'))} | {e.get('reason', '-')} |"
                  for e in sorted(expired, key=lambda item: item.get("creation_time") or "")] + [""]
    if guard or gate:
        lines += ["## Guard activations and gate failures", "", "| Check | Outcome | Detail |", "|---|---|---|"]
        lines += [f"| {r['date']} {r['slot']} | {r['status']} | {r.get('detail') or '-'} |"
                  for r in sorted(guard + gate, key=lambda item: (item["date"], item["slot"]))] + [""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    release = sub.add_parser("release", help="release the alerts held by the re-issue guard (within 24 hours only)")
    release.add_argument("--client", required=True)
    release.add_argument("--actor", default="admin (script)")
    report = sub.add_parser("report", help="shadow-mode comparison with the legacy high-severity mail")
    report.add_argument("--client", required=True)
    report.add_argument("--from", dest="start", required=True, type=date.fromisoformat)
    report.add_argument("--to", dest="end", type=date.fromisoformat, default=None)
    report.add_argument("--output", default=None)
    args = parser.parse_args(argv)

    if args.command == "release":
        outcome = engine.release_held(args.client, actor=args.actor)
        print(f"released {len(outcome.released)} alert(s); {len(outcome.too_old)} past 24 hours stay held")
        for fid in outcome.released:
            print(f"  released: {fid}")
        return 0

    end = args.end or (periods.today_local() - timedelta(days=1))
    text = build_report(args.client.lower(), args.start, end)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"report written to {args.output}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Create and refresh the items of "Seguimiento de alertas" (the system events of the follow-up log).

    data/alerts, data/fleet_history, data/predictive                     (read, through the dashboard's own loaders)
 -> data/alert_followup/bronze/{client}/events/dt=YYYY-MM-DD/*.json       (written: immutable, one JSON file per event)
 -> s3://{bucket}/MultiTechnique Alerts/alert_followup/bronze/...         (written FIRST, only with --sync-s3)

What it does is in ``src/data/alert_followup_pipeline.py`` (the pure core) and ``alert_followup_runner.py`` (pull from S3,
replay, write S3 first, verify). The user's responses (``response_saved``) are written by the screen and are never touched.

    python scripts/build_alert_followup.py --preflight                       # what each source holds; writes nothing
    python scripts/build_alert_followup.py --backfill --days 14 --sync-s3 --verify-s3 \\
        --result-file logs/alert_followup/backfill_YYYYMMDD.json              # the historical run, once, for the 3 clients
    python scripts/build_alert_followup.py --incremental --sync-s3            # what the hourly job runs (default mode)
    python scripts/build_alert_followup.py --backfill --dry-run               # the events that WOULD be written

Without ``--sync-s3`` nothing is written to S3: the run is local only and says so (a development machine cannot overwrite
the shared bucket by accident). The app runs it every working hour at :15, 08:15 - 17:15 America/Santiago
(``src/data/alert_followup_job.py`` through ``src/data/partition_scheduler.py``).

Exit status: 0 ok; 1 a source failed, the resolve guard held something back, the preflight stopped a backfill, or a client was
locked in a backfill; 2 an S3 problem (a put that failed, an object that could not be pulled, a file missing in S3).

Environment: ``DASHBOARD_DATA_ROOT`` (data root); ``ALERT_FOLLOWUP_S3_BUCKET`` / ``BUCKET_NAME``, ``ALERT_FOLLOWUP_S3_PREFIX``.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Optional, Sequence

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

logger = logging.getLogger("build_alert_followup")


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(REPOSITORY_ROOT / ".env")
    except ImportError:
        pass


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--client", dest="clients", action="append", metavar="CLIENT",
                        help="run only this client (repeatable); default: every client of config/alert_followup.yaml")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--backfill", action="store_true", help="the historical run: replay the last --days local days")
    mode.add_argument("--incremental", action="store_true", help="the hourly run: the state as of now (default)")
    mode.add_argument("--preflight", action="store_true", help="only check the sources and print their report; writes nothing")
    parser.add_argument("--days", type=int, default=14, help="days a backfill replays (default 14)")
    parser.add_argument("--end-date", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="last day a backfill replays (default today, America/Santiago)")
    parser.add_argument("--sync-s3", action="store_true", help="publish to S3 (without it the run is local only)")
    parser.add_argument("--verify-s3", action="store_true", help="after the run, reconcile the local files against S3 (implied by --sync-s3)")
    parser.add_argument("--dry-run", action="store_true", help="compute and print the events that would be written; writes nothing")
    parser.add_argument("--force-resolve", action="store_true", help="disable the resolve guard (after a verified, legitimate data change)")
    parser.add_argument("--allow-stale", action="store_true", help="let a backfill run on sources older than the preflight limit")
    parser.add_argument("--result-file", type=Path, metavar="PATH", help="write the JSON result of the run here")
    return parser.parse_args(argv)


def _print_preflight(result: dict) -> None:
    print("\nPREFLIGHT (as of the last replayed instant)")
    for client, info in result["clients"].items():
        print(f"  {client}: {info['status']}")
        for source, facts in (info.get("preflight") or {}).items():
            print(f"    {source:<14} {facts['status']:<14} rows={facts.get('rows', '-'):<6} units={facts.get('units', '-'):<4} "
                  f"data_as_of={facts.get('data_as_of') or '-'}  age={facts.get('age_days', '-')} d (limit {facts.get('limit_days')})"
                  + (f"  <- {facts['problem']}" if facts.get("problem") else ""))
        if info.get("error") and not info.get("preflight"):
            print(f"    {info['error']}")


def _print_run(result: dict) -> None:
    print(f"\n{result['mode'].upper()} as of {result['as_of']}  (S3: {result['s3']})")
    if result["s3"] == "off":
        print("  LOCAL ONLY: nothing was written to S3")
    for client, info in result["clients"].items():
        events = {kind.replace("item_", ""): count for kind, count in info["events"].items() if count}
        print(f"  {client}: {info['status']}  events={events or 'none'}  open_items={info['open_items']}  "
              f"s3_failed={info['s3_failed']}  {info['seconds']}s" + (f"  duplicates={info['duplicates']}" if info.get("duplicates") else ""))
        for source, entry in info["sources"].items():
            print(f"    {source:<14} {entry['status']:<14} candidates={entry['candidates']:<4} data_as_of={entry.get('data_as_of') or '-'}"
                  + (f"  held_back={entry['held_back']}" if entry.get("held_back") else "")
                  + (f"  ({entry['error']})" if entry.get("error") else ""))
        if info.get("verify"):
            verify = info["verify"]
            print(f"    verify         local={verify['local_files']} s3={verify['s3_files']} "
                  f"missing_in_s3={verify['missing_in_s3']} missing_local={verify['missing_local']}")
        if info["status"] not in ("ok",) and info.get("error"):
            print(f"    {info['error']}")


def run(clients: Optional[Sequence[str]] = None, *, mode: str = "incremental", days: int = 14, end_date: Optional[date] = None,
        sync_s3: bool = False, verify_s3: bool = False, dry_run: bool = False, force_resolve: bool = False,
        allow_stale: bool = False, result_file: Optional[Path] = None, now: Optional[datetime] = None, s3_client=None,
        quiet: bool = False) -> int:
    """Run the pipeline; returns the exit status. Importable, so tests and the scheduler can call it."""
    from src.data import alert_followup_runner as runner

    opts = runner.RunOptions(clients=clients, mode=mode, days=days, end_date=end_date, sync_s3=sync_s3, verify_s3=verify_s3,
                             dry_run=dry_run, force_resolve=force_resolve, allow_stale=allow_stale, now=now, s3_client=s3_client)
    report = runner.run(opts)
    if result_file:
        result_file = Path(result_file)
        result_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = result_file.with_name(result_file.name + ".tmp")
        tmp.write_text(json.dumps(report.result, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, result_file)
    if not quiet:
        (_print_preflight if mode == "preflight" else _print_run)(report.result)
    return report.exit_code


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=os.getenv("ALERT_FOLLOWUP_LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _load_env()
    args = parse_args(argv)
    mode = "backfill" if args.backfill else "preflight" if args.preflight else "incremental"
    return run(args.clients, mode=mode, days=args.days, end_date=args.end_date, sync_s3=args.sync_s3, verify_s3=args.verify_s3,
               dry_run=args.dry_run, force_resolve=args.force_resolve, allow_stale=args.allow_stale, result_file=args.result_file)


if __name__ == "__main__":
    raise SystemExit(main())

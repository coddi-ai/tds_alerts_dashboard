"""Partition ``consolidated_alerts.csv`` and the alert telemetry into Parquet files by week.

    data/alerts/golden/{client}/consolidated_alerts.csv      (source, never modified)
 -> data/alerts/golden/{client}/{week}/file.parquet          ({week} = ISO date of the Monday)
    data/alerts/golden/{client}/_alert_index.parquet

    data/telemetry/golden/{client}/<wide telemetry CSV>      (source, never modified)
 -> data/alerts/golden/{client}/{week}/telemetry.parquet     ({week} = the week of the row's ALERT)
    data/alerts/golden/{client}/_telemetry_index.parquet

The dashboard reads only those partitions (see ``src/data/alert_partitions.py`` and
``src/data/telemetry_partitions.py``); this script is the only code that opens the source files.
The two datasets share the run, but are built, validated, swapped
and synced independently: each has its own S3 keys and its own backfill marker. A client with no
telemetry source (EMIN publishes none) simply has no telemetry partitions.

Telemetry rows with no matching alert are kept (``unmatched/``), never dropped, and their count is
logged on every run.

Modes
-----
Scheduled run (default; the app starts it four times a day)
    For every client under ``data/alerts/golden/`` that has a ``consolidated_alerts.csv``:

    1. ``--refresh-source`` (the app passes it): the local CSV is made the one S3 holds, so the run never
       builds from a copy older than the published one.
    2. Reconciliation: the alerts of the CSV are compared, by content, with the partitions and the index
       (same FusionIDs, same row count). A match writes and uploads nothing. Otherwise the affected partitions
       and the index are rebuilt and checked again. One log line per client: COMPLETE, REPAIRED (how many
       alerts) or INCOMPLETE (the counts; nothing of that client is pushed to S3).
    3. The changed files are uploaded, then S3 is verified against the local output (keys, sizes, hashes).
       A failed upload or a mismatch is exit status 2; local files stay valid and the next run retries.

    The run exits 0 only if every client is complete locally and in S3. Refuses to sync a client whose
    history was never backfilled to S3 - except one S3 holds nothing of yet, whose first run publishes it
    (alerts and telemetry are checked separately: the alerts marker does not unlock telemetry).
    ``--result-file`` writes the per-client outcome the scheduler records for the e-mail that depends on it.

    The index keeps, per alert id, ``first_seen_at``: the start of the first run that listed it (UTC). It is carried
    forward by every later run, repair and ``--backfill`` and never recomputed (``alert_partition_builder``); the
    per-alert mail measures an alert's age from it.

``--backfill``
    The first execution: partitions for *all* historical data. Local only unless ``--sync-s3``
    is passed explicitly. Validate the local output first (``--validate`` runs by default),
    then re-run with ``--sync-s3`` to push the full history and unlock the weekly sync.
    ``--dataset telemetry`` runs only the telemetry half (the alerts one is unchanged).

``--verify-s3``
    Compare S3 with the local partitions (keys, sizes, hashes, row counts). Writes nothing.

``--check-s3-access``
    Check that the credentials of THIS machine can write, overwrite, list and delete under the S3 prefix (one probe
    object, deleted at the end). Every machine that can start a run (main, dev, a manual run) needs all four.

Exit status: 0 ok, 1 build/validation error, 2 S3 sync error.

This script has no schedule of its own. The app starts it, in the background, every day at 08:00, 12:00, 16:00
and 20:00 (America/Santiago) for every client, from ``src/data/partition_scheduler.py`` (``ALERT_PARTITIONS_TIMES``
sets the four times); it runs this script and records the exit status and the per-client result, which the
alert-summary e-mail waits for. There is no container or EventBridge rule for it any more.

Examples
--------
    python scripts/partition_alerts.py --backfill                       # local only
    python scripts/partition_alerts.py --backfill --client capstone     # one client
    python scripts/partition_alerts.py --backfill --dataset telemetry   # only the telemetry
    python scripts/partition_alerts.py --backfill --sync-s3             # after validating
    python scripts/partition_alerts.py --verify-s3
    python scripts/partition_alerts.py                                  # one scheduled-style run now
    python scripts/partition_alerts.py --refresh-source                 # ... first updating the local CSV from S3

Environment: ``DASHBOARD_DATA_ROOT`` (data root), ``ALERT_PARTITIONS_S3_BUCKET`` (falls back to
``BUCKET_NAME``), ``ALERT_PARTITIONS_S3_PREFIX`` (default ``MultiTechnique Alerts/alerts/golden``),
``ACCESS_KEY``/``SECRET_KEY`` (optional; the task role is used otherwise).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from src.data import alert_partition_builder as builder  # noqa: E402
from src.data import alert_partition_s3 as s3_sync  # noqa: E402
from src.data import telemetry_partition_builder as telemetry_builder  # noqa: E402
from src.data import telemetry_partitions as telemetry_layout  # noqa: E402

logger = logging.getLogger("partition_alerts")

DATASETS = ("alerts", "telemetry")
# The per-alert telemetry published for each client. This script is the only code that names (and
# opens) it; the dashboard reads the partitions built from it.
TELEMETRY_SOURCE_FILE = "alerts_detail_wide_with_gps.csv"
EXIT_OK, EXIT_BUILD_ERROR, EXIT_S3_ERROR = 0, 1, 2


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

def _process(
    label: str,
    name: str,
    result,
    *,
    validate_fn,
    dataset,
    backfill: bool,
    sync_s3: bool,
    validate: bool,
    verify_s3: bool,
    config,
    client,
    record: dict | None = None,
    first_publication_ok: bool = True,
) -> int:
    """Validate, sync and verify one client's freshly reconciled partitions of one dataset.

    A scheduled run ends every client by verifying S3 against the local output: whatever the upload said, a key
    that is missing, a size or a hash that differs is an S3 error. ``record["s3"]`` is ``ok`` / ``failed`` /
    ``skipped`` (S3 was not touched in this mode).
    """
    record = record if record is not None else {}
    record.setdefault("s3", "skipped")
    status = EXIT_OK
    if validate:
        report = validate_fn(name)
        if report.ok:
            logger.info("%s: %s validation OK (%d rows in %d partitions == source)",
                        name, label, report.partition_rows, report.partitions)
        else:
            for problem in report.problems:
                logger.error("%s: %s validation: %s", name, label, problem)
            record["s3"] = "skipped"
            return EXIT_BUILD_ERROR  # never push a partition set that does not match its source

    if verify_s3:
        problems = s3_sync.verify_client(client, config, result, dataset=dataset)
        for problem in problems:
            logger.error("%s: %s S3 verification: %s", name, label, problem)
        if problems:
            status = max(status, EXIT_S3_ERROR)
            record["s3"] = "failed"
        else:
            logger.info("%s: S3 matches the local %s partitions (%d files)", name, label, len(result.files))
            record["s3"] = "ok"

    if sync_s3:
        try:
            sync = s3_sync.sync_client(
                client, config, result,
                require_backfill_marker=not backfill,
                write_backfill_marker=backfill,
                dataset=dataset,
                first_publication_ok=first_publication_ok and not backfill,
            )
            record["uploaded"] = len(sync.uploaded)
            # The weeks this run rewrote (run record, mailing Spec 2 change 3): what a mail pulls on a fingerprint mismatch.
            record["weeks_written"] = sorted({rel.split("/", 1)[0] for rel in sync.uploaded if "/" in rel})
        except Exception as exc:  # noqa: BLE001
            logger.error("%s: %s S3 sync failed: %s", name, label, exc)
            record["s3"] = "failed"
            return max(status, EXIT_S3_ERROR)
        problems = s3_sync.verify_client(client, config, result, dataset=dataset)
        for problem in problems:
            logger.error("%s: %s S3 verification after the sync: %s", name, label, problem)
        if problems:
            record["s3"] = "failed"
            status = max(status, EXIT_S3_ERROR)
        else:
            record["s3"] = "ok"
    return status


def _refresh_source(name: str, root: str | None, config, client) -> bool:
    """Bring the client's local CSV up to date with S3. False (and an error logged) when it could not be checked."""
    try:
        outcome = s3_sync.refresh_source(client, config, name, builder.layout.client_dir(name, root) / builder.layout.SOURCE_FILE)
    except Exception as exc:  # noqa: BLE001
        logger.error("%s: could not refresh the source CSV from S3: %s", name, exc)
        return False
    logger.info("%s: source CSV %s", name, {"current": "already up to date", "downloaded": "refreshed from S3",
                                              "absent": "not in S3: the local copy is used"}[outcome])
    return True


def _run_alerts(name: str, root: str | None, common: dict, refresh: bool, record: dict,
                seen_at: datetime | None = None) -> int:
    """One client's alerts: refresh the source, reconcile, then validate / sync / verify (see ``_process``).

    ``seen_at`` is the run's start (UTC): the ``first_seen_at`` the index gives the alert ids it lists for the first time."""
    if refresh and common["client"] is not None and not _refresh_source(name, root, common["config"], common["client"]):
        record.update(status="error", s3="failed", problems=["the source CSV could not be refreshed from S3"])
        return EXIT_S3_ERROR
    try:
        result, report = builder.reconcile_client(name, root, seen_at=seen_at)
    except Exception as exc:  # noqa: BLE001 - one broken client must not stop the others
        logger.exception("%s: partitioning failed", name)
        record.update(status="error", problems=[f"{type(exc).__name__}: {exc}"])
        return EXIT_BUILD_ERROR
    record.update(report.as_dict())
    if report.status == builder.STATUS_INCOMPLETE:
        logger.error("%s: alerts reconciliation INCOMPLETE - %s; nothing of this client is pushed to S3", name, report.describe())
        record["problems"] = report.problems
        return EXIT_BUILD_ERROR
    logger.info("%s: alerts reconciliation %s - %s", name, report.status.upper(), report.describe())
    status = _process(
        "alerts", name, result, validate_fn=lambda n: builder.validate_client(n, root),
        dataset=s3_sync.ALERTS_DATASET, record=record, **common,
    )
    if status != EXIT_OK:
        record["status"] = "error"  # complete locally, but the validation or S3 said otherwise: not complete
    _describe_output(name, root, record)
    return status


def _describe_output(name: str, root: str | None, record: dict) -> None:
    """Fingerprint of the index as written (and verified in S3 when ``s3 == ok``) and the source it came from: the mail
    compares its local index with it before building (run record, mailing Spec 2 change 3). Never raises."""
    from src.data.partition_run_record import file_fingerprint

    try:
        directory = builder.layout.client_dir(name, root)
        record["index_fingerprint"] = file_fingerprint(builder.layout.index_path(directory))
        source_path = directory / builder.layout.SOURCE_FILE
        record["source"] = {"sha256": (file_fingerprint(source_path) or "").removeprefix("sha256:") or None,
                            "rows": record.get("source_rows")}
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s: could not describe the partitions for the run record: %s", name, exc)


def run(
    *,
    root: str | None,
    clients: list[str] | None,
    backfill: bool,
    sync_s3: bool,
    validate: bool,
    verify_s3: bool = False,
    s3_options: dict | None = None,
    s3_client=None,
    datasets: tuple[str, ...] = DATASETS,
    refresh_source: bool = False,
    results: dict | None = None,
) -> int:
    """Reconcile (and validate / sync / verify) every requested client. Returns the exit status.

    Per client the alerts partitions are handled first and the telemetry partitions second; a
    failure of one never prevents the other (each has its own exit status contribution, validation
    gate, backfill marker and S3 keys). ``results`` (filled in place) is the per-client outcome:
    ``results[client]["alerts"]["status"]`` is ``complete``, ``repaired``, ``incomplete`` or ``error``.
    """
    results = results if results is not None else {}
    seen_at = datetime.now(timezone.utc)  # one instant per run: the first_seen_at of every id this run is the first to list
    names = clients or builder.discover_clients(root)
    if not names:
        logger.error("No client with a consolidated_alerts.csv under data/alerts/golden/")
        return EXIT_BUILD_ERROR

    status = EXIT_OK
    config = client = None
    if sync_s3 or verify_s3:
        try:
            config = s3_sync.S3Config.from_env(**(s3_options or {}))
            client = s3_client or s3_sync.make_s3_client(config)
        except Exception as exc:  # noqa: BLE001
            logger.error("S3 is not usable: %s", exc)
            status = EXIT_S3_ERROR
            sync_s3 = verify_s3 = False

    common = dict(backfill=backfill, sync_s3=sync_s3, validate=validate, verify_s3=verify_s3,
                  config=config, client=client)
    for name in names:
        entry = results.setdefault(name, {})
        if "alerts" in datasets:
            entry["alerts"] = {}
            status = max(status, _run_alerts(name, root, common, refresh_source, entry["alerts"], seen_at))
        if "telemetry" in datasets:
            entry["telemetry"] = {}
            status = max(status, _run_telemetry(name, root, common, entry["telemetry"]))
    return status


def _run_telemetry(name: str, root: str | None, common: dict, record: dict | None = None) -> int:
    """Telemetry partitions of one client. A client with no telemetry source (EMIN publishes
    none) has nothing to partition; one whose source vanished while partitions exist is an error
    (a missing mount must not look like "no telemetry")."""
    if not telemetry_builder.has_source(name, TELEMETRY_SOURCE_FILE, root):
        existing = telemetry_layout.list_weeks(telemetry_layout.client_dir(name, root))
        if existing:
            logger.error("%s: telemetry source missing but %d telemetry partitions exist; left untouched",
                         name, len(existing))
            return EXIT_BUILD_ERROR
        logger.info("%s: no telemetry source file; no telemetry partitions to build", name)
        return EXIT_OK
    try:
        result = telemetry_builder.build_client(name, TELEMETRY_SOURCE_FILE, root)
    except Exception:  # noqa: BLE001
        logger.exception("%s: telemetry partitioning failed", name)
        return EXIT_BUILD_ERROR
    record = record if record is not None else {}
    status = _process(
        "telemetry", name, result, validate_fn=lambda n: telemetry_builder.validate_client(n, TELEMETRY_SOURCE_FILE, root),
        dataset=s3_sync.TELEMETRY_DATASET, record=record, first_publication_ok=False, **common,
    )
    record["status"] = "ok" if status == EXIT_OK else "error"
    return status


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Partition consolidated_alerts.csv and the alert telemetry into weekly Parquet files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("Modes")[0],
    )
    parser.add_argument("--data-root", default=os.getenv("DASHBOARD_DATA_ROOT") or None,
                        help="Data root (default: $DASHBOARD_DATA_ROOT or ./data).")
    parser.add_argument("--client", action="append", dest="clients",
                        help="Only this client (repeatable). Default: every client found.")
    parser.add_argument("--dataset", choices=("all", *DATASETS), default="all",
                        help="Which partitions to build: the alerts, the telemetry, or both (default).")
    parser.add_argument("--backfill", action="store_true",
                        help="First execution over the whole history; S3 sync off unless --sync-s3.")
    parser.add_argument("--sync-s3", action="store_true",
                        help="With --backfill: also push the partitions to S3 and mark the history complete.")
    parser.add_argument("--validate", action=argparse.BooleanOptionalAction, default=None,
                        help="Compare partitions with the CSV (default: on for --backfill).")
    parser.add_argument("--verify-s3", action="store_true",
                        help="Compare S3 with the local partitions; writes nothing.")
    parser.add_argument("--refresh-source", action=argparse.BooleanOptionalAction, default=None,
                        help="First make the local consolidated_alerts.csv the one S3 holds (default: off for a "
                             "manual run, which keeps the local file; the app's scheduled run passes it).")
    parser.add_argument("--result-file", default=None,
                        help="Write the exit status and the per-client outcome here as JSON (the scheduler reads it).")
    parser.add_argument("--check-s3-access", action="store_true",
                        help="Only check that these credentials can write, overwrite, list and delete under the prefix.")
    parser.add_argument("--bucket", default=None, help="S3 bucket (default: $ALERT_PARTITIONS_S3_BUCKET or $BUCKET_NAME).")
    parser.add_argument("--s3-prefix", default=None,
                        help=f"S3 prefix (default: $ALERT_PARTITIONS_S3_PREFIX or {s3_sync.DEFAULT_S3_PREFIX!r}).")
    parser.add_argument("--region", default=None)
    args = parser.parse_args(argv)
    if args.sync_s3 and not args.backfill:
        parser.error("--sync-s3 only applies to --backfill (the weekly run always syncs)")
    return args


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(REPOSITORY_ROOT / ".env")
    except ImportError:
        pass


def _run_from_args(args: argparse.Namespace, results: dict | None = None) -> int:
    weekly = not args.backfill and not args.verify_s3
    return run(
        root=args.data_root,
        clients=[c.lower() for c in args.clients] if args.clients else None,
        backfill=args.backfill,
        sync_s3=weekly or args.sync_s3,
        validate=args.validate if args.validate is not None else args.backfill,
        verify_s3=args.verify_s3,
        s3_options={"bucket": args.bucket, "prefix": args.s3_prefix, "region": args.region},
        datasets=DATASETS if args.dataset == "all" else (args.dataset,),
        refresh_source=bool(args.refresh_source),
        results=results,
    )


def write_result_file(path: str | os.PathLike, status: int, results: dict) -> None:
    """The run's outcome for the scheduler: the exit status and, per client, how its alerts ended. Written whole, then
    swapped in, so a reader sees a complete file or none."""
    body = {"exit_code": status, "clients": {name: entry.get("alerts", {}) for name, entry in sorted(results.items())}}
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.tmp-{os.getpid()}")
    tmp.write_text(json.dumps(body), encoding="utf-8")
    os.replace(tmp, target)


def check_s3_access(args: argparse.Namespace, s3_client=None) -> int:
    try:
        config = s3_sync.S3Config.from_env(bucket=args.bucket, prefix=args.s3_prefix, region=args.region)
        client = s3_client or s3_sync.make_s3_client(config)
    except Exception as exc:  # noqa: BLE001
        logger.error("S3 is not usable: %s", exc)
        return EXIT_S3_ERROR
    problems = s3_sync.check_write_access(client, config)
    for problem in problems:
        logger.error("%s", problem)
    if not problems:
        logger.info("S3 access OK: these credentials can write, overwrite, list and delete under s3://%s/%s/",
                    config.bucket, config.prefix)
    return EXIT_S3_ERROR if problems else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=os.getenv("ALERT_PARTITIONS_LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _load_env()
    args = parse_args(argv)
    if args.check_s3_access:
        return check_s3_access(args)
    results: dict = {}
    status = _run_from_args(args, results)
    if args.result_file:
        try:
            write_result_file(args.result_file, status, results)
        except OSError as exc:
            logger.error("could not write the result file %s: %s", args.result_file, exc)
    return status


if __name__ == "__main__":
    raise SystemExit(main())

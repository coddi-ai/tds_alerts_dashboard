"""Hour-meter pipeline ("script A"): the manufacturers' hour-meter files -> the tables of the Panel de Frecuencia.

    data/auxiliar/hourmeters/{client}/*.parquet  +  data/oil/golden/{client}/classified.parquet
 -> data/auxiliar/golden/{client}/hourmeter_daily.parquet
                                  sampling_frequency.parquet
                                  hourmeter_run.json

What a run does, its rules and its safety (change detection, file lock, atomic writes, failure handling) are
documented in ``src/data/hourmeter_pipeline.py``; every threshold, column name and manufacturer comes from
``config/hourmeter.yaml``. The app runs this on a schedule (``src/data/hourmeter_scheduler.py``: at start, every
``scheduleMinutes`` and once after midnight with ``--force``); by hand:

    python scripts/run_hourmeter_pipeline.py --client emin
    python scripts/run_hourmeter_pipeline.py                  # every configured client
    python scripts/run_hourmeter_pipeline.py --client emin --force   # rebuild even if nothing changed
    python scripts/run_hourmeter_pipeline.py --client emin --sync-s3 # then publish the raw files and the outputs to S3

With ``--sync-s3`` (opt-in: the scheduled run does not publish) each client that has outputs is then uploaded to S3,
the raw manufacturer files under ``MultiTechnique Alerts/auxiliar/hourmeters/{client}/`` and the outputs under
``MultiTechnique Alerts/auxiliar/golden/{client}/`` (``src/data/hourmeter_s3.py``): the app's start-up mirror deletes
every local file S3 does not have, so a raw file that was never uploaded is lost at the next start.

Exit status: 0 every client ran (or was skipped: unchanged, locked, no folder), 1 at least one client failed to run,
2 every run was fine but an S3 upload failed; the previous outputs of a failed client stay as they were.
Environment: ``DASHBOARD_DATA_ROOT`` (data root).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

logger = logging.getLogger("run_hourmeter_pipeline")


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(REPOSITORY_ROOT / ".env")
    except ImportError:
        pass


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--client", dest="clients", action="append", metavar="CLIENT",
                        help="run only this client (repeatable); default: every client in config/hourmeter.yaml")
    parser.add_argument("--force", action="store_true",
                        help="rebuild even if the inputs and the date are the same as in the last run (the midnight run does)")
    parser.add_argument("--sync-s3", action="store_true",
                        help="after running, upload each client's raw files and outputs to S3 (opt-in; put-only, never deletes)")
    parser.add_argument("--data-root", metavar="DIR", help="data root (default: DASHBOARD_DATA_ROOT or ./data)")
    parser.add_argument("--config", metavar="FILE", help="configuration file (default: config/hourmeter.yaml)")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    logging.basicConfig(level=os.getenv("HOURMETER_LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _load_env()
    args = parse_args(argv)

    from src.data import hourmeter_pipeline

    outcomes = hourmeter_pipeline.run_clients(
        args.clients, root=args.data_root, force=args.force,
        config_path=Path(args.config) if args.config else None)
    failed = False
    upload_failed = False
    for outcome in outcomes:
        if outcome.status == hourmeter_pipeline.STATUS_ERROR:
            failed = True
            logger.error("ERROR %s: %s", outcome.client, outcome.reason)
        elif outcome.status == hourmeter_pipeline.STATUS_SKIPPED:
            logger.info("%s: skipped (%s)", outcome.client, outcome.reason)
        elif outcome.status == hourmeter_pipeline.STATUS_PARTIAL:
            logger.warning("%s: partial run, files skipped: %s", outcome.client, "; ".join(outcome.errors))
        else:
            logger.info("%s: ok", outcome.client)

    if args.sync_s3 and not failed:
        from src.data import hourmeter_s3

        for outcome in outcomes:
            if outcome.status in (hourmeter_pipeline.STATUS_SKIPPED,) and outcome.reason in ("no folder", "not configured"):
                continue
            try:
                uploads = hourmeter_s3.upload_client(outcome.client, root=args.data_root)
            except Exception:  # noqa: BLE001 - the local files are valid whatever S3 says; the next run retries
                logger.exception("ERROR %s: could not upload to S3", outcome.client)
                upload_failed = True
                continue
            counts = {kind: sum(1 for _, k in uploads if k == kind) for kind in ("uploaded", "unchanged")}
            logger.info("%s: S3 sync done: %d uploaded, %d unchanged", outcome.client, counts["uploaded"], counts["unchanged"])
    if failed:
        return 1
    return 2 if upload_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

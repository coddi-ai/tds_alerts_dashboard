"""Create a round of "Evaluación IA" (AI evaluation of oil reports) and make it the active one.

    data/oil/golden/{emin,enex}/classified.parquet     (read, through the dashboard's loader, as an admin viewer)
 -> data/ai_evaluations/oil/rounds/{round_id}/...       (written: examples.parquet, master.json, round.json)
 -> data/ai_evaluations/oil/active_round.json           (written LAST: the pointer moves only after every round file is saved)
 -> s3://{bucket}/MultiTechnique Alerts/ai_evaluations/...   (every file written FIRST, only with --sync-s3)

    python scripts/create_ai_evaluation_round.py --dry-run                 # how many reports the round would hold; writes nothing
    python scripts/create_ai_evaluation_round.py                           # local only (a development machine)
    python scripts/create_ai_evaluation_round.py --sync-s3                 # upload to the shared bucket, then activate

A round never changes or deletes an earlier one. All its reports start pending, including reports graded in an earlier round.
Eligible: EMIN / ENEX, status Alerta or Anormal, a non-empty AI comment, and a (client, machine type, component) pair with more than
``--min-samples`` samples (default 20, so 21 or more; Normal samples count).

Without ``--sync-s3`` nothing is written to S3 and the run says so: a development machine cannot write to the shared bucket by accident.

Exit status: 0 ok; 1 nothing eligible or a data problem; 2 an S3 or disk write failed (the active round is unchanged).

Environment: ``DASHBOARD_DATA_ROOT`` (data root); ``AI_EVALUATION_S3_BUCKET`` / ``BUCKET_NAME``, ``AI_EVALUATION_S3_PREFIX``.
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import sys
from pathlib import Path
from typing import Optional, Sequence

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

logger = logging.getLogger("create_ai_evaluation_round")


def _load_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv(REPOSITORY_ROOT / ".env")
    except ImportError:
        pass


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--client", dest="clients", action="append", metavar="CLIENT", help="only this client (repeatable); default EMIN and ENEX")
    parser.add_argument("--min-samples", type=int, default=None, help="X: a pair needs MORE than this many samples (default 20)")
    parser.add_argument("--sync-s3", action="store_true", help="write every file to S3 first (default: this machine's disk only)")
    parser.add_argument("--dry-run", action="store_true", help="build the round in memory and print its summary; writes nothing")
    parser.add_argument("--created-by", default="", help="who runs it (default: the operating-system user)")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    _load_env()
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    from src.data import ai_evaluation_rounds as rounds
    from src.data import ai_evaluation_store as store

    mode = "s3" if args.sync_s3 else "local"
    if mode == "local":
        print("Local run: nothing is written to S3 (use --sync-s3 for the shared bucket).")
    try:
        document = rounds.create_round(
            clients=tuple(args.clients) if args.clients else rounds.CLIENTS,
            min_samples=args.min_samples if args.min_samples is not None else rounds.DEFAULT_MIN_SAMPLES,
            mode=mode, created_by=args.created_by or getpass.getuser(), dry_run=args.dry_run,
        )
    except store.RoundError as exc:
        print(f"Not created: {exc}")
        return 1
    except store.StoreError as exc:
        print(f"A write failed ({exc.code}); the active round is unchanged.")
        return 2

    summary = {key: document[key] for key in ("round_id", "number", "clients", "min_samples", "examples", "examples_by_client")}
    print(("Dry run (nothing written): " if args.dry_run else "Round created and active: ") + json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

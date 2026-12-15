"""Create a round of "Evaluación IA" (AI evaluation of oil reports) and make it the active one.

    data/oil/golden/{emin,enex}/classified.parquet     (read, through the dashboard's loader, as an admin viewer)
    config/ai_evaluation.yaml                          (X and the components of the round)
 -> data/ai_evaluations/oil/rounds/{round_id}/...       (written: examples.parquet, master.json, round.json; evaluations/ starts empty)
 -> data/ai_evaluations/oil/active_round.json           (written LAST: the pointer moves only after every round file is saved)
 -> s3://{bucket}/MultiTechnique Alerts/ai_evaluations/...   (every file written FIRST, only with --sync-s3, and checked to exist)

    python scripts/create_ai_evaluation_round.py --dry-run                 # the summary of round v1; writes nothing, does not touch S3
    python scripts/create_ai_evaluation_round.py                           # round v1, this machine's disk only (a development machine)
    python scripts/create_ai_evaluation_round.py --sync-s3                 # round v1 for production: S3 first, check, then disk, then active

A round never changes or deletes an earlier one, and it is never overwritten: if the round id already exists the command stops and
changes nothing. The one exception is ``--rebuild``, for a round whose stored data was wrong: it replaces that round's files (S3 first) and
only while no evaluation is saved in it; if there is one, create a new round instead. Its contents are frozen; a different component list or X is a new round (``--round-id v2``).
Eligible: EMIN / ENEX, status Alerta or Anormal, a non-empty AI comment, a component of ``config/ai_evaluation.yaml`` and a
(client, machine type, component) pair with more than X samples (default 20, so 21 or more; Normal samples count).

Without ``--sync-s3`` nothing is written to S3 and the run says so: a development machine cannot write to the shared bucket by accident.

Exit status: 0 ok; 1 nothing eligible, the round already exists or a data / config problem; 2 an S3 or disk write failed (the active
round is unchanged).

Environment: ``DASHBOARD_DATA_ROOT`` (data root); ``AI_EVALUATION_S3_BUCKET`` / ``BUCKET_NAME``, ``AI_EVALUATION_S3_PREFIX``.
"""

from __future__ import annotations

import argparse
import getpass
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
    parser.add_argument("--round-id", default=None, help="the round to create (default v1); it must not exist yet")
    parser.add_argument("--config", default=None, help="the component list and X (default config/ai_evaluation.yaml)")
    parser.add_argument("--client", dest="clients", action="append", metavar="CLIENT", help="only this client (repeatable); default EMIN and ENEX")
    parser.add_argument("--min-samples", type=int, default=None, help="X: a pair needs MORE than this many samples (default: the config's, 20)")
    parser.add_argument("--sync-s3", action="store_true", help="write every file to S3 first (default: this machine's disk only)")
    parser.add_argument("--dry-run", action="store_true", help="build the round in memory and print its summary; writes nothing, does not touch S3")
    parser.add_argument("--rebuild", action="store_true",
                        help="build an EXISTING round again (its stored data was wrong); refused when any evaluation is saved in it")
    parser.add_argument("--created-by", default="", help="who runs it (default: the operating-system user)")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")        # component names carry accents; a Windows console is not UTF-8
        except (AttributeError, ValueError):
            pass
    _load_env()
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    import dataclasses

    from src.data import ai_evaluation_rounds as rounds
    from src.data import ai_evaluation_store as store

    mode = "s3" if args.sync_s3 else "local"
    if mode == "local":
        print("Local run: nothing is written to S3 (use --sync-s3 for the shared bucket).")
    try:
        selection = rounds.load_selection(Path(args.config) if args.config else None)
        if args.min_samples is not None:
            selection = dataclasses.replace(selection, min_samples=args.min_samples)
        document = rounds.create_round(
            clients=tuple(args.clients) if args.clients else rounds.CLIENTS, selection=selection,
            round_id=args.round_id or rounds.DEFAULT_ROUND_ID,
            mode=mode, created_by=args.created_by or getpass.getuser(), dry_run=args.dry_run, rebuild=args.rebuild,
        )
    except store.RoundError as exc:
        print(f"Not created: {exc}")
        return 1
    except store.StoreError as exc:
        print(f"A write failed ({exc.code}); the active round is unchanged.")
        return 2

    print(rounds.format_summary(document, dry_run=args.dry_run, mode=mode))
    return 0


if __name__ == "__main__":
    sys.exit(main())

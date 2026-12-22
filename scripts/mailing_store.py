"""Operate the mailing state and config stores (mailing Spec 2).

    python scripts/mailing_store.py seed-config [--dry-run] [--actor NAME]
    python scripts/mailing_store.py import-legacy [--dry-run]
    python scripts/mailing_store.py compare
    python scripts/mailing_store.py stuck
    python scripts/mailing_store.py show-config

The backend and the environment come from the process (``MAILING_STORE_BACKEND``, ``MAILING_STORE_BUCKET``,
``DEPLOY_STATUS``): a non-production machine only ever reads and writes ``.../development/...`` keys. ``seed-config``
and ``import-legacy`` are idempotent (create-if-absent). No command prints e-mail addresses.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("seed-config", help="write the first configuration version from today's constants")
    seed.add_argument("--dry-run", action="store_true")
    seed.add_argument("--actor", default="seed (scripts/mailing_store.py)")
    imp = sub.add_parser("import-legacy", help="copy logs/mailing records into the state store")
    imp.add_argument("--dry-run", action="store_true")
    sub.add_parser("compare", help="differences between the file records and the state store")
    sub.add_parser("stuck", help="claims left 'claimed' for over an hour")
    sub.add_parser("show-config", help="the configuration in force (addresses masked)")
    args = parser.parse_args(argv)

    from src.mailing import config, config_store, state_store, store_backend, store_migration

    backend = store_backend.get_backend()
    print(f"environment={store_backend.environment()} backend={backend.describe()}")
    if args.command == "seed-config":
        doc = config_store.build_seed()
        problems = config_store.validate(doc)
        if problems:
            print("the seed does not validate:", *problems, sep="\n  ")
            return 1
        lists = {name: len(contacts) for name, contacts in config_store.iter_lists(doc)}
        print(f"seed: weekly={sorted(doc['services']['weekly_summary']['clients'])} lists={lists}")
        if args.dry_run:
            print("dry run: nothing written")
            return 0
        created = config_store.initialize(args.actor, doc)
        print("seeded (version 1)" if created else "the store already holds a configuration: nothing written")
        return 0
    if args.command == "import-legacy":
        report = store_migration.import_legacy(dry_run=args.dry_run)
        print(report.summary())
        for key in report.created:
            print(("  would create " if args.dry_run else "  created ") + key)
        for source in report.unreadable:
            print("  UNREADABLE " + source)
        return 1 if report.unreadable else 0
    if args.command == "compare":
        problems = store_migration.compare()
        print("files and store hold identical records" if not problems else f"{len(problems)} difference(s):")
        for problem in problems:
            print("  " + problem)
        return 1 if problems else 0
    if args.command == "stuck":
        stuck = state_store.stuck_claims()
        print(f"{len(stuck)} stuck claim(s)")
        for item in stuck:
            print("  " + json.dumps(item, ensure_ascii=False))
        return 1 if stuck else 0
    if args.command == "show-config":
        found = config_store.read_current()
        if not found:
            print("the store holds no configuration (source in force: %s)" % config_store.source())
            return 1
        doc = json.loads(json.dumps(found[0]))
        for contacts in doc.get("recipients", {}).values():
            for contact in contacts:
                local, _, domain = str(contact.get("email", "")).partition("@")
                contact["email"] = f"{local[:1]}***@{domain}"
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

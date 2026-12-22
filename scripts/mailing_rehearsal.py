"""Mail rehearsal by hand (see src/mailing/rehearsal.py).

    python scripts/mailing_rehearsal.py --show     what a rehearsal would cover, and its configuration (addresses masked)
    python scripts/mailing_rehearsal.py --now      run one now: production, or anywhere with MAILING_TRANSPORT=dry-run

Recipients come only from MAILING_REHEARSAL_RECIPIENTS (Coddi addresses only); the transport refuses anyone else.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.mailing import config, periods, rehearsal  # noqa: E402


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return f"{name[:2]}***@{domain}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--show", action="store_true")
    group.add_argument("--now", action="store_true")
    args = parser.parse_args(argv)

    if args.show:
        try:
            emails = [_mask(e) for e in rehearsal.recipients()]
        except rehearsal.RehearsalConfigError as exc:
            emails = [f"(invalid: {exc})"]
        try:
            at = rehearsal.scheduled_at()
        except rehearsal.RehearsalConfigError as exc:
            at = f"(invalid: {exc})"
        print(f"environment: {config.environment_name()}  transport: {'dry-run' if config.dry_run_transport() else 'lambda'}")
        print(f"scheduled at: {at or '(not set)'}")
        print(f"recipients:   {', '.join(emails)}")
        print(f"may send here: {rehearsal.allowed_here() or 'yes'}")
        for mail, client in rehearsal.plan():
            print(f"  - {mail} / {client}")
        return 0

    now = periods.now_local()
    result = rehearsal.run(now, now=now, slot="manual-" + now.strftime("%Y-%m-%dT%H%M%S"))
    if result is None:
        print("not run: see the log for the reason")
        return 1
    for item in result.items:
        print(f"{item.mail:16} {item.client:10} {item.status:8} {item.detail}")
    print(f"report: {result.report_status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

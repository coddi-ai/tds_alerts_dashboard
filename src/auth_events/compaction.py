"""Daily compaction of raw events (TR-1 item 5, extended by TR-6 item 5).

    python -m src.auth_events.compaction            # compact and prune
    python -m src.auth_events.compaction --dry-run  # report only

For each UTC day that has raw objects (every day before today, plus the last 3 days):
existing daily rows  U  raw rows  ->  dedupe by event_id  ->  validate  ->  sort by timestamp
-> one PUT of `auth_events/daily/dt=<day>/events.parquet`. Raw objects are deleted only once
the daily file has been read back and its row count equals the unique event count, and only
after the raw retention window. Running it twice for the same day yields the same file.

Raw objects are single-event `.json` files (logins) and batched `.jsonl` files (page views, one
event per line). A line that is not a valid event is reported and leaves its object in place.
The daily file always has the current (v2) columns: a day written under v1 is rewritten with the
page columns as null the next time it is compacted.
"""

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from src.auth_events import settings
from src.auth_events.events import (
    EVENT_TYPES, UNKNOWN_EVENT_TYPE, InvalidEvent, day_from_key, decode_batch_typed, event_id_from_raw_key,
    event_type_of_raw, is_batch_key, utc_date, validate_event,
)
from src.auth_events.parquet_io import events_to_parquet_bytes, parquet_bytes_to_events, parquet_is_current
from src.auth_events.storage import ObjectNotFound, Storage, get_storage
from src.utils.logger import get_logger

logger = get_logger(__name__)

RECOMPACT_LAST_DAYS = 3


@dataclass
class DayReport:
    day: str
    rows: int = 0
    new_events: int = 0
    wrote: bool = False
    raw_deleted: int = 0
    invalid_raw: list[str] = field(default_factory=list)
    error: str | None = None
    # Per event type (TR-8 item 3): valid events read from the raw objects, events newly added to the
    # daily file, and lines/objects rejected (invalid, or dated outside this day).
    read: Counter = field(default_factory=Counter)
    written: Counter = field(default_factory=Counter)
    rejected: Counter = field(default_factory=Counter)

    def counts_text(self) -> str:
        types = [t for t in (*EVENT_TYPES, UNKNOWN_EVENT_TYPE)
                 if self.read[t] or self.written[t] or self.rejected[t] or t in EVENT_TYPES]
        return "; ".join(f"{t}: read={self.read[t]} written={self.written[t]} rejected={self.rejected[t]}"
                         for t in types)


@dataclass
class CompactionReport:
    days: list[DayReport] = field(default_factory=list)

    def totals(self) -> dict[str, Counter]:
        total = {"read": Counter(), "written": Counter(), "rejected": Counter()}
        for day in self.days:
            for name in total:
                total[name].update(getattr(day, name))
        return total

    @property
    def ok(self) -> bool:
        return all(d.error is None for d in self.days)


def daily_key(day: str) -> str:
    return f"{settings.DAILY_PREFIX}dt={day}/events.parquet"


def _days_to_compact(raw_by_day: dict[str, list[str]], today: date) -> list[str]:
    recent_from = today - timedelta(days=RECOMPACT_LAST_DAYS - 1)
    days = []
    for day in sorted(raw_by_day):
        try:
            parsed = date.fromisoformat(day)
        except ValueError:
            logger.warning("Ignoring raw partition with an invalid date: %s", day)
            continue
        if parsed < today or parsed >= recent_from:
            days.append(day)
    return days


def group_raw_by_day(storage: Storage) -> dict[str, list[str]]:
    by_day: dict[str, list[str]] = {}
    for key in storage.list(settings.RAW_PREFIX):
        day = day_from_key(key)
        if day and (key.endswith(".json") or is_batch_key(key)):
            by_day.setdefault(day, []).append(key)
    return by_day


def _should_read_batch(day: str, today: date, retention_days: int, daily_exists: bool) -> bool:
    """A `.jsonl` object has no event id in its name, so it can only be skipped by age.

    Read it while the day is still being recompacted (the last 3 days), when the day has no daily
    file yet, and once it is old enough to be pruned (to verify before deleting). In between, the
    daily file already holds its events and rereading every batch each night would be wasted GETs.
    """
    parsed = date.fromisoformat(day)
    if not daily_exists or parsed >= today - timedelta(days=RECOMPACT_LAST_DAYS - 1):
        return True
    return parsed < today - timedelta(days=retention_days)


def compact_day(storage: Storage, day: str, raw_keys: list[str], today: date,
                retention_days: int, dry_run: bool = False) -> DayReport:
    report = DayReport(day=day)
    target = daily_key(day)

    existing: dict[str, dict] = {}
    existing_is_current = True
    daily_exists = False
    try:
        data = storage.get(target)
        daily_exists = True
        existing_is_current = parquet_is_current(data)
        for event in parquet_bytes_to_events(data):
            existing[event["event_id"]] = event
    except ObjectNotFound:
        pass

    merged = dict(existing)
    raw_event_ids: dict[str, set[str]] = {}  # raw key -> event ids, for the objects that validated whole

    def take(event: dict) -> bool:
        if utc_date(event) != day:
            return False
        raw_ids.add(event["event_id"])
        report.read[event["event_type"]] += 1
        if event["event_id"] not in merged:
            merged[event["event_id"]] = event
            report.new_events += 1
            report.written[event["event_type"]] += 1
        return True

    for key in raw_keys:
        raw_ids: set[str] = set()
        if is_batch_key(key):
            if not _should_read_batch(day, today, retention_days, daily_exists):
                continue
            try:
                events, rejected, rejected_types = decode_batch_typed(storage.get(key))
            except ObjectNotFound:
                continue
            for message in rejected:
                logger.warning("Raw batch %s has an invalid event (%s); the object was left in place", key, message)
            report.rejected.update(rejected_types)
            misplaced = [e["event_id"] for e in events if not take(e)]
            for event_id in misplaced:
                logger.warning("Raw batch %s holds event %s dated outside dt=%s; the object was left in place",
                               key, event_id, day)
            misplaced_ids = set(misplaced)
            for event in events:
                if event["event_id"] in misplaced_ids:
                    report.rejected[event["event_type"]] += 1
            if rejected or misplaced:
                report.invalid_raw.append(key)
                continue
            raw_event_ids[key] = raw_ids
            continue

        key_event_id = event_id_from_raw_key(key)
        if key_event_id in existing:
            raw_event_ids[key] = {key_event_id}  # already compacted: no need to read it again
            continue
        body = storage.get(key)
        try:
            event = validate_event(json.loads(body.decode("utf-8")))
        except (InvalidEvent, ValueError, UnicodeDecodeError) as exc:
            logger.warning("Raw event %s is invalid and was left in place: %s", key, exc)
            report.invalid_raw.append(key)
            report.rejected[event_type_of_raw(body)] += 1
            continue
        if not take(event):
            logger.warning("Raw event %s is dated outside dt=%s and was left in place", key, day)
            report.invalid_raw.append(key)
            report.rejected[event["event_type"]] += 1
            continue
        raw_event_ids[key] = raw_ids

    report.rows = len(merged)
    if dry_run:
        return report

    if report.new_events or (merged and not existing) or (existing and not existing_is_current):
        storage.put(target, events_to_parquet_bytes(list(merged.values())), "application/octet-stream")
        report.wrote = True

    # Verify before anything is deleted: read the file back, compare with the unique events of
    # BOTH event types (logins and page views share one id space).
    verified = {e["event_id"] for e in parquet_bytes_to_events(storage.get(target))} if merged else set()
    if not merged or len(verified) != len(merged) or verified != set(merged):
        if merged:
            report.error = f"verification failed for dt={day}: {len(verified)} rows vs {len(merged)} unique events"
            logger.error(report.error)
        return report

    if date.fromisoformat(day) < today - timedelta(days=retention_days):
        for key, event_ids in raw_event_ids.items():
            if event_ids <= verified:
                storage.delete(key)
                report.raw_deleted += 1
    return report


def compact(storage: Storage, today: date | None = None, retention_days: int | None = None,
            dry_run: bool = False) -> CompactionReport:
    today = today or datetime.now(timezone.utc).date()
    retention_days = settings.raw_retention_days() if retention_days is None else retention_days
    raw_by_day = group_raw_by_day(storage)

    report = CompactionReport()
    for day in _days_to_compact(raw_by_day, today):
        try:
            day_report = compact_day(storage, day, raw_by_day[day], today, retention_days, dry_run)
        except Exception as exc:  # noqa: BLE001 - one bad day must not stop the others
            logger.error("Compaction of dt=%s failed: %s: %s", day, type(exc).__name__, exc)
            day_report = DayReport(day=day, error=f"{type(exc).__name__}: {exc}")
        report.days.append(day_report)
        logger.info("Compaction dt=%s: %d rows, %s, %s", day, day_report.rows, day_report.counts_text(),
                    "written" if day_report.wrote else "unchanged")
    totals = report.totals()
    logger.info("Compaction finished: %d day(s); read %s; written %s; rejected %s", len(report.days),
                dict(totals["read"]), dict(totals["written"]), dict(totals["rejected"]))
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compact raw events (logins and page views) into daily parquet files.")
    parser.add_argument("--dry-run", action="store_true", help="report what would change without writing or deleting")
    args = parser.parse_args(argv)

    storage = get_storage()
    if storage is None:
        print("No storage configured (set BUCKET_NAME or AUTH_EVENTS_LOCAL_DIR).", file=sys.stderr)
        return 2
    report = compact(storage, dry_run=args.dry_run)
    for d in report.days:
        status = d.error or ("written" if d.wrote else "unchanged")
        print(f"dt={d.day}: {d.rows} rows, {d.new_events} new, {status}, {d.raw_deleted} raw deleted"
              + (f", {len(d.invalid_raw)} invalid raw kept" if d.invalid_raw else "")
              + f" | {d.counts_text()}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())

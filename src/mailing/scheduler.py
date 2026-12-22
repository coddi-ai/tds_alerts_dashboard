"""
In-process scheduler for the automatic summaries.

One daemon thread wakes every `poll_seconds`, asks which clients are due *right now in
Chilean local time* and runs them. Nothing here decides who sends: the persisted marker in
`state.claim` does, so several workers (or a restart around the scheduled time) cannot double-send.

It also starts the two weekly fleet-history e-mails (`fleet_history_job.due_checks`: Problemas críticos on Mondays 16:30,
Evolución on Thursdays 18:00, for every client that has them on); their record is `fleet_history_store`, one file per mail,
client and date.

It also starts the high-severity alert checks (`high_severity_alert.due_checks`: one per partitioner slot, 30 minutes
after it, for every client that has the feature on). They are a separate kind of work with their own marker per
`(client, date, slot)`; `tick` (the summaries) is unchanged and `tick_high_severity` is the same idea for them.

It also starts the per-alert engine checks (`per_alert_engine.due_checks`, mailing Spec 4): after each partitioner run and
at the latest 30 minutes after its slot, for every client switched on in `config/per_alert_mail.yaml` (none by default).
The engine runs in shadow mode: it fills its ledger and logs "would send"; it never sends a mail.

Runs only in production (`DEPLOY_STATUS`); `MAILING_SCHEDULER_ENABLED=false` also turns it off there.
"""

from __future__ import annotations

import threading
from datetime import date, datetime, time as day_time
from typing import Callable, Optional, Set, Tuple

from src.utils.logger import get_logger

from . import config, config_store, fleet_history_job, high_severity_alert, per_alert_engine, periods, rehearsal, service, state_store

logger = get_logger(__name__)


class MailingScheduler:
    def __init__(
        self,
        poll_seconds: float = config.DEFAULT_SCHEDULER_POLL_SECONDS,
        runner: Callable[[str, date], str] = None,
        clock: Callable[[], datetime] = periods.now_local,
        severity_runner: Optional[Callable[[str, date, day_time], object]] = None,
        fleet_runner: Optional[Callable[[str, str, date], object]] = None,
        per_alert_runner: Optional[Callable[[str, date, day_time], object]] = None,
        rehearsal_runner: Optional[Callable[[datetime], object]] = None,
    ):
        self.poll_seconds = poll_seconds
        self._runner = runner or (lambda client, day: service.run_scheduled(client, day))
        self._clock = clock
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._severity_runner = severity_runner or (
            lambda client, day, slot: high_severity_alert.run_check(client, day, slot)
        )
        self._fleet_runner = fleet_runner or (lambda client, kind, day: fleet_history_job.run_check(client, kind, day))
        self._handled: Set[Tuple[str, date]] = set()
        self._fleet_handled: Set[Tuple[str, str, date]] = set()
        self._severity_handled: Set[Tuple[str, date, day_time]] = set()
        self._per_alert_runner = per_alert_runner or (
            lambda client, day, slot: per_alert_engine.run_check(client, day, slot)
        )
        self._per_alert_handled: Set[Tuple[str, date, day_time]] = set()
        self._rehearsal_runner = rehearsal_runner or (lambda moment: rehearsal.run(moment))
        self._rehearsal_handled: Set[str] = set()
        self._workers: list = []

    # -- one evaluation ----------------------------------------------------
    def tick(self, now: Optional[datetime] = None) -> list:
        """Start a run for every client due at `now`. Returns the `(client, date)` started.

        The schedules are read at every tick (``config_store.weekly_schedules``: the constants, or the config store when
        ``MAILING_CONFIG_SOURCE=store``), so a saved change applies from the next tick to every slot not yet claimed."""
        now = now or self._clock()
        started = []
        for client, schedule in config_store.weekly_schedules().items():
            day = periods.due_scheduled_date(schedule, now)
            if day is None or (client, day) in self._handled:
                continue
            self._handled.add((client, day))
            # A thread per client: one client's retry waits must not delay another's send.
            worker = threading.Thread(
                target=self._run_one, args=(client, day), name=f"mailing-{client}", daemon=True
            )
            self._workers.append(worker)
            worker.start()
            started.append((client, day))
        self._workers = [w for w in self._workers if w.is_alive()]
        # Forget old dates so the set does not grow forever.
        self._handled = {(c, d) for (c, d) in self._handled if (now.date() - d).days <= 2}
        return started

    def tick_high_severity(self, now: Optional[datetime] = None) -> list:
        """Start the high-severity alert check of every `(client, date, slot)` due at `now`. Returns what it started.

        Which worker runs a slot is decided by the persisted marker (`state.claim`), not here: this set only keeps
        this process from starting the same check on every poll inside the grace window.
        """
        now = now or self._clock()
        started = []
        for client, day, slot in high_severity_alert.due_checks(now):
            if (client, day, slot) in self._severity_handled:
                continue
            self._severity_handled.add((client, day, slot))
            worker = threading.Thread(
                target=self._run_severity, args=(client, day, slot),
                name=f"high-severity-{client}-{slot.strftime('%H%M')}", daemon=True,
            )
            self._workers.append(worker)
            worker.start()
            started.append((client, day, slot))
        self._workers = [w for w in self._workers if w.is_alive()]
        self._severity_handled = {k for k in self._severity_handled if (now.date() - k[1]).days <= 2}
        return started

    def tick_fleet_history(self, now: Optional[datetime] = None) -> list:
        """Start the fleet-history mail of every `(client, kind, date)` due at `now`. Returns what it started.

        Which worker sends a slot is decided by the persisted record (`fleet_history_store.claim`); this set only keeps this
        process from starting the same slot on every poll inside the grace window.
        """
        now = now or self._clock()
        started = []
        for client, kind, day in fleet_history_job.due_checks(now):
            if (client, kind, day) in self._fleet_handled:
                continue
            self._fleet_handled.add((client, kind, day))
            worker = threading.Thread(
                target=self._run_fleet, args=(client, kind, day), name=f"fleet-history-{client}-{kind}", daemon=True
            )
            self._workers.append(worker)
            worker.start()
            started.append((client, kind, day))
        self._workers = [w for w in self._workers if w.is_alive()]
        self._fleet_handled = {k for k in self._fleet_handled if (now.date() - k[2]).days <= 2}
        return started

    def tick_per_alert(self, now: Optional[datetime] = None) -> list:
        """Start the per-alert engine check (Spec 4, shadow mode: it never sends) of every `(client, date, slot)` due at
        `now`. The persisted slot marker decides which worker runs it; this set only avoids restarting it every poll."""
        now = now or self._clock()
        started = []
        for client, day, slot in per_alert_engine.due_checks(now):
            if (client, day, slot) in self._per_alert_handled:
                continue
            self._per_alert_handled.add((client, day, slot))
            worker = threading.Thread(
                target=self._run_per_alert, args=(client, day, slot),
                name=f"per-alert-{client}-{slot.strftime('%H%M')}", daemon=True,
            )
            self._workers.append(worker)
            worker.start()
            started.append((client, day, slot))
        self._workers = [w for w in self._workers if w.is_alive()]
        self._per_alert_handled = {k for k in self._per_alert_handled if (now.date() - k[1]).days <= 2}
        return started

    def tick_rehearsal(self, now: Optional[datetime] = None) -> Optional[str]:
        """Start the mail rehearsal (``rehearsal``) when its configured moment is due. Its claim decides which process
        runs it; this set only avoids restarting it every poll. Off unless ``MAILING_REHEARSAL_AT`` is set."""
        moment = rehearsal.due(now or self._clock())
        if moment is None:
            return None
        slot = rehearsal.slot_key(moment)
        if slot in self._rehearsal_handled:
            return None
        self._rehearsal_handled.add(slot)
        worker = threading.Thread(target=self._run_rehearsal, args=(moment,), name=f"mail-rehearsal-{slot}", daemon=True)
        self._workers.append(worker)
        worker.start()
        return slot

    def _run_rehearsal(self, moment: datetime) -> None:
        try:
            self._rehearsal_runner(moment)
        except Exception:  # noqa: BLE001
            logger.exception("mailing: mail rehearsal crashed (moment=%s)", moment)

    def _run_per_alert(self, client: str, day: date, slot: day_time) -> None:
        try:
            self._per_alert_runner(client, day, slot)
        except Exception:  # noqa: BLE001
            logger.exception("mailing: per-alert check crashed (client=%s date=%s slot=%s)", client, day, slot)

    def _run_fleet(self, client: str, kind: str, day: date) -> None:
        try:
            self._fleet_runner(client, kind, day)
        except Exception:  # noqa: BLE001
            logger.exception("mailing: fleet-history mail crashed (client=%s mail=%s date=%s)", client, kind, day)

    def _run_severity(self, client: str, day: date, slot: day_time) -> None:
        try:
            self._severity_runner(client, day, slot)
        except Exception:  # noqa: BLE001
            logger.exception("mailing: high-severity check crashed (client=%s date=%s slot=%s)", client, day, slot)

    def _run_one(self, client: str, day: date) -> None:
        try:
            self._runner(client, day)
        except Exception:  # noqa: BLE001
            logger.exception("mailing: scheduled run crashed (client=%s date=%s)", client, day)

    # -- lifecycle ---------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the loop must keep going
                logger.exception("mailing: scheduler tick failed")
            try:
                self.tick_high_severity()
            except Exception:  # noqa: BLE001 - one kind of work failing must not stop the other
                logger.exception("mailing: high-severity scheduler tick failed")
            try:
                self.tick_fleet_history()
            except Exception:  # noqa: BLE001
                logger.exception("mailing: fleet-history scheduler tick failed")
            try:
                self.tick_per_alert()
            except Exception:  # noqa: BLE001 - the shadow engine must never stop the mails that are live
                logger.exception("mailing: per-alert scheduler tick failed")
            try:
                self.tick_rehearsal()
            except Exception:  # noqa: BLE001 - a rehearsal must never stop the real mails
                logger.exception("mailing: rehearsal scheduler tick failed")
            self._stop.wait(self.poll_seconds)

    def start(self) -> "MailingScheduler":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="mailing-scheduler", daemon=True)
        self._thread.start()
        if state_store.store_written():
            state_store.report_stuck()
        logger.info(
            "mailing scheduler started (tz=%s, clients=%s, high-severity alert e-mails for %s, fleet-history e-mails for %s, "
            "config=%s, state reads=%s, dual-write=%s)",
            config.MAILING_TIMEZONE, sorted(config_store.weekly_schedules()), config_store.per_alert_clients() or "nobody",
            config_store.fleet_clients() or "nobody", config_store.source(), state_store.read_source(),
            state_store.dual_write(),
        )
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)


_SCHEDULER: Optional[MailingScheduler] = None
_LOCK = threading.Lock()


def start_mailing_scheduler() -> Optional[MailingScheduler]:
    """Start the scheduler in this process if enabled. Idempotent; None when disabled."""
    global _SCHEDULER
    with _LOCK:
        if _SCHEDULER is not None:
            return _SCHEDULER
        reason = config.scheduler_disabled_reason()
        if reason is not None:
            logger.info("mailing scheduler not started: %s", reason)
            return None
        _SCHEDULER = MailingScheduler().start()
        return _SCHEDULER


def stop_mailing_scheduler() -> None:
    global _SCHEDULER
    with _LOCK:
        if _SCHEDULER is not None:
            _SCHEDULER.stop()
        _SCHEDULER = None

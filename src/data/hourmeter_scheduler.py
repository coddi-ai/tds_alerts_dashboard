"""In-app schedule of the hour-meter pipeline (script A, ``scripts/run_hourmeter_pipeline.py``).

One daemon thread asks every ``POLL_SECONDS`` which clients are due and runs the script for them:

* **at app start** (the first tick): the app's S3 mirror deletes every local file S3 does not have, the
  golden outputs of this job included, so the job runs once the mirror is done (``dashboard/app.py`` starts
  the schedule right after it);
* **every ``scheduleMinutes``** (60), per client, from ``config/hourmeter.yaml``;
* **once shortly after midnight** (``midnightTime``, in the client's time zone) with ``--force``, because
  ``daysSince`` and the staleness of the meter depend on the date and that run must always rebuild.

The run is a subprocess: the pipeline reads about a million rows, and in its own process it neither holds
the GIL of, nor adds to the memory of, the process that serves the dashboard - requests are never blocked.
Several workers (or a restart) may all start it; the pipeline's own file lock lets one of them run and the
others skip, and its fingerprint skips a run when nothing changed.

Runs in every environment (a development run that mirrors S3 loses the outputs exactly as a deployment
does); ``HOURMETER_SCHEDULER_ENABLED=false`` turns it off. A failed run is logged as an error and the next
scheduled one tries again - the previous outputs stay, and ``hourmeter_run.json`` says the run failed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from src.data import hourmeter_config as cfg
from src.utils import environment as env_config
from src.utils.logger import get_logger

logger = get_logger(__name__)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPOSITORY_ROOT / "scripts" / "run_hourmeter_pipeline.py"

POLL_SECONDS = 30.0
DEFAULT_TIMEOUT_SECONDS = 1800.0

Runner = Callable[[Sequence[str], float], int]


def disabled_reason() -> Optional[str]:
    if not env_config.env_flag("HOURMETER_SCHEDULER_ENABLED", True):
        return "HOURMETER_SCHEDULER_ENABLED=false"
    return None


def build_command(clients: Sequence[str], force: bool) -> List[str]:
    command = [sys.executable, str(SCRIPT_PATH)]
    for client in clients:
        command += ["--client", client]
    if force:
        command.append("--force")
    return command


def _run_subprocess(command: Sequence[str], timeout_seconds: float) -> int:
    """Run the script, stream its log lines into the app log, return its exit status."""
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    process = subprocess.Popen(
        list(command), cwd=str(REPOSITORY_ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    timer = threading.Timer(timeout_seconds, process.kill) if timeout_seconds > 0 else None
    if timer:
        timer.start()
    try:
        for line in process.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            if line:
                (logger.error if " ERROR " in line or "Traceback" in line else logger.info)("hourmeter | %s", line)
        return process.wait()
    finally:
        if timer:
            timer.cancel()
        if process.poll() is None:
            process.kill()


@dataclass
class _ClientState:
    next_run: datetime
    midnight_date: date     # the local date whose midnight run has been taken care of


class HourmeterScheduler:
    def __init__(self, poll_seconds: float = POLL_SECONDS, runner: Optional[Runner] = None,
                 clock: Optional[Callable[[], datetime]] = None, config_path: Optional[Path] = None,
                 timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS):
        self.poll_seconds = poll_seconds
        self._runner = runner or _run_subprocess
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._config_path = config_path
        self._timeout = timeout_seconds
        self._state: Dict[str, _ClientState] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- what is due ------------------------------------------------------------------------

    def due(self, now: datetime) -> Tuple[List[str], List[str]]:
        """``(regular, midnight)``: the clients due for a normal run and those due for the forced one after midnight.

        A client seen for the first time is due at once (the app has just started); its midnight is the
        current local date, so the forced run only comes when the date turns over."""
        regular: List[str] = []
        midnight: List[str] = []
        for client, settings in sorted(cfg.load_config(self._config_path).items()):
            local = now.astimezone(ZoneInfo(settings.timezone))
            state = self._state.setdefault(client, _ClientState(next_run=now, midnight_date=local.date()))
            if local.date() > state.midnight_date and local.time() >= settings.midnight_time:
                midnight.append(client)
            elif now >= state.next_run:
                regular.append(client)
        return regular, midnight

    def tick(self, now: Optional[datetime] = None) -> List[Tuple[List[str], bool]]:
        """Run what is due at ``now``. Returns the ``(clients, force)`` runs made, in order."""
        now = now or self._clock()
        regular, midnight = self.due(now)
        made: List[Tuple[List[str], bool]] = []
        for clients, force in ((regular, False), (midnight, True)):
            if not clients:
                continue
            self._run(clients, force)
            made.append((clients, force))
            settings = cfg.load_config(self._config_path)
            for client in clients:
                state = self._state[client]
                state.next_run = now + timedelta(minutes=settings[client].schedule_minutes)
                if force:
                    state.midnight_date = now.astimezone(ZoneInfo(settings[client].timezone)).date()
        return made

    def _run(self, clients: List[str], force: bool) -> None:
        command = build_command(clients, force)
        logger.info("hourmeter: run started (clients=%s%s)", clients, ", forced: new day" if force else "")
        started = datetime.now()
        try:
            code = self._runner(command, self._timeout)
        except Exception:  # noqa: BLE001 - a scheduler thread must survive anything
            logger.exception("hourmeter: the run crashed (clients=%s)", clients)
            return
        seconds = (datetime.now() - started).total_seconds()
        if code == 0:
            logger.info("hourmeter: run finished OK in %.0fs", seconds)
        else:
            logger.error("hourmeter: run FAILED with exit status %s after %.0fs: the previous outputs stay and the Panel de "
                         "Frecuencia keeps showing them (hourmeter_run.json says the run failed)", code, seconds)

    # -- thread -----------------------------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the loop must keep going
                logger.exception("hourmeter: scheduler tick failed")
            self._stop.wait(self.poll_seconds)

    def start(self) -> "HourmeterScheduler":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="hourmeter-scheduler", daemon=True)
        self._thread.start()
        try:
            clients = cfg.configured_clients(self._config_path)
        except cfg.HourmeterConfigError:
            clients = []
        logger.info("hourmeter scheduler started (clients=%s)", clients)
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)


_SCHEDULER: Optional[HourmeterScheduler] = None
_LOCK = threading.Lock()


def start_hourmeter_scheduler() -> Optional[HourmeterScheduler]:
    """Start the schedule in this process if enabled. Idempotent; None when disabled.

    Call it once the data folder has been mirrored from S3 (``dashboard/app.py`` does, right after the sync)."""
    global _SCHEDULER
    with _LOCK:
        if _SCHEDULER is not None:
            return _SCHEDULER
        reason = disabled_reason()
        if reason is not None:
            logger.info("hourmeter scheduler not started: %s", reason)
            return None
        _SCHEDULER = HourmeterScheduler().start()
        return _SCHEDULER


def stop_hourmeter_scheduler() -> None:
    global _SCHEDULER
    with _LOCK:
        if _SCHEDULER is not None:
            _SCHEDULER.stop()
        _SCHEDULER = None

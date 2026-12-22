"""WSGI entry point of the mailing container (mailing Spec 3): ``gunicorn src.mailing_frontend.wsgi:app``.

Builds the management frontend and, when this process is the mail host (``MAILING_PROCESS_ROLE=mailing`` and
``MAILING_SCHEDULER_HOST=mailing``, production only), starts the mail schedulers. Run gunicorn with ONE worker: the
exactly-once claims would hold with more, but one worker keeps one scheduler thread and one log stream.
The dashboard container keeps ``MAILING_SCHEDULER_HOST`` at the same value, so exactly one process schedules mails;
setting it back to ``dashboard`` in both services is the rollback.
"""

from __future__ import annotations

import sys

from src.mailing import config
from src.utils.logger import get_logger

from .app import create_app

logger = get_logger(__name__)

app = create_app()

if "pytest" not in sys.modules:
    logger.info("mailing container: role=%s scheduler_host=%s environment=%s transport=%s",
                config.process_role(), config.scheduler_host(), config.environment_name(),
                "dry-run" if config.dry_run_transport() else "lambda")
    from src.mailing import start_mailing_scheduler

    start_mailing_scheduler()

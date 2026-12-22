"""Targeted pre-send pull (mailing Spec 2, change 4; plan §8.4): fetch only the objects a mail needs, never delete.

Replaces the full S3 mirror (``src/data/s3_downloader.py``, which deletes every local file S3 lacks) in the three mail
paths, when ``MAILING_PRESEND_PULL=targeted``. The default, ``mirror``, keeps today's behaviour (``data_sync``).

* Alert partitions of client K: ``_alert_index.parquet`` and the weeks the run wrote (``weeks_written`` of the run
  record), then the local index is compared again with the run's ``index_fingerprint``.
* The EMIN fleet week package: ``fleet_history/golden/emin/{week}/latest.json`` and the files it names.

Downloads are additive: written to a temporary file next to the target and swapped in. Nothing local is ever removed.
The dashboard's own start-up mirror is not touched by this module.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, Iterable, List, Optional

from src.utils.logger import get_logger

from . import config

logger = get_logger(__name__)

PULL_MIRROR, PULL_TARGETED = "mirror", "targeted"
def mode() -> str:
    value = (config.get_env("MAILING_PRESEND_PULL", PULL_MIRROR) or PULL_MIRROR).lower()
    return PULL_TARGETED if value == PULL_TARGETED else PULL_MIRROR


def targeted() -> bool:
    return mode() == PULL_TARGETED


from src.data.partition_pull import (  # noqa: E402,F401 - shared with the partitioner's gate reader
    DATA_PREFIX, ensure_partitions_match, local_index_fingerprint, pull_client_partitions, pull_objects,
)
from src.data.partition_pull import _data_root  # noqa: E402


# --------------------------------------------------------------------------- fleet package


def pull_fleet_week(week: str, client: str = "emin") -> List[str]:
    """``fleet_history/golden/{client}/{week}/latest.json`` and the files it names (additive). Never raises: the fleet
    mail's own data rule decides what a missing package means."""
    folder = _data_root() / "fleet_history" / "golden" / client / week
    prefix = f"{DATA_PREFIX}/fleet_history/golden/{client}/{week}"
    try:
        fetched = pull_objects([(f"{prefix}/latest.json", folder / "latest.json")])
        if not fetched:
            return []
        pointer = json.loads((folder / "latest.json").read_text(encoding="utf-8"))
        names = [name for name in (pointer.get("files") or {}).values() if isinstance(name, str) and "/" not in name]
        fetched += pull_objects([(f"{prefix}/{name}", folder / name) for name in names])
        logger.info("fleet mail: pulled the %s package of %s (%d object(s))", week, client, len(fetched))
        return fetched
    except Exception as exc:  # noqa: BLE001
        logger.warning("fleet mail: targeted pull of the %s package failed (%s); using the files on disk",
                       week, type(exc).__name__)
        return []

"""Additive pull of a client's alert partitions from S3, and the fingerprint check against a partitioner run
(mailing Spec 2, changes 3 and 4; plan §8.3-§8.4). Data layer: the partitioner's gate reader uses it.

Downloads go to a temporary file next to the target and are swapped in. Nothing local is ever removed.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Iterable, List, Optional

from src.utils.logger import get_logger

logger = get_logger(__name__)

DATA_PREFIX = "MultiTechnique Alerts"   # S3 prefix the app mirrors into the data root

_s3_factory: Optional[Callable[[], tuple]] = None  # tests: () -> (client, bucket)


def _data_root() -> Path:
    from src.data import alert_partitions

    return alert_partitions.data_root()


def _s3() -> tuple:
    if _s3_factory is not None:
        return _s3_factory()
    from src.data import alert_partition_s3

    s3_config = alert_partition_s3.S3Config.from_env()
    return alert_partition_s3.make_s3_client(s3_config), s3_config.bucket


def _partitions_prefix() -> str:
    return (os.getenv("ALERT_PARTITIONS_S3_PREFIX") or f"{DATA_PREFIX}/alerts/golden").strip("/")


def _download(s3, bucket: str, key: str, target: Path) -> bool:
    """One object to ``target`` (temporary file, then swapped in). False when S3 does not have it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.pull-{os.getpid()}.tmp")
    try:
        answer = s3.get_object(Bucket=bucket, Key=key)
        tmp.write_bytes(answer["Body"].read())
        os.replace(tmp, target)
        return True
    except Exception as exc:  # noqa: BLE001
        code = str(((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code") or "")
        if code in ("NoSuchKey", "404", "NotFound"):
            return False
        raise
    finally:
        tmp.unlink(missing_ok=True)


def pull_objects(keys_and_targets: Iterable[tuple]) -> List[str]:
    """Download each ``(key, target)``. Returns the keys fetched. Raises on an S3 error other than "not found"."""
    s3, bucket = _s3()
    fetched = []
    for key, target in keys_and_targets:
        if _download(s3, bucket, key, Path(target)):
            fetched.append(key)
    return fetched


# --------------------------------------------------------------------------- alert partitions


def local_index_fingerprint(client: str) -> Optional[str]:
    from src.data import alert_partitions, partition_run_record

    return partition_run_record.file_fingerprint(alert_partitions.index_path(alert_partitions.client_dir(client, _data_root())))


def pull_client_partitions(client: str, weeks: Iterable[str]) -> List[str]:
    """The client's index and the given weeks' partitions, from S3 (additive)."""
    from src.data import alert_partitions

    directory = alert_partitions.client_dir(client, _data_root())
    prefix = f"{_partitions_prefix()}/{client.lower()}"
    wanted = [(f"{prefix}/{alert_partitions.INDEX_FILE}", alert_partitions.index_path(directory))]
    for week in sorted(set(weeks or [])):
        relative = alert_partitions.partition_relpath(week)
        wanted.append((f"{prefix}/{relative}", directory / relative))
    return pull_objects(wanted)


def ensure_partitions_match(client: str, record: dict, expected: str) -> bool:
    """Do the local partitions of ``client`` match the run (``index_fingerprint``)? On a mismatch, pull what the run
    wrote and compare again. Never raises: a failed pull is a mismatch (the gate then stops the mail)."""
    if local_index_fingerprint(client) == expected:
        return True
    weeks = ((record.get("clients") or {}).get(client) or {}).get("weeks_written") or []
    try:
        fetched = pull_client_partitions(client, weeks)
        logger.info("mail gate: local partitions of %s did not match run %s; pulled %d object(s) from S3",
                    client, record.get("run_id"), len(fetched))
    except Exception as exc:  # noqa: BLE001
        logger.error("mail gate: pulling the partitions of %s for run %s failed: %s", client, record.get("run_id"),
                     type(exc).__name__)
        return False
    return local_index_fingerprint(client) == expected

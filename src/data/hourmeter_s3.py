"""S3 side of the hour-meter pipeline: the raw manufacturer files and the tables built from them.

    data/auxiliar/hourmeters/{client}/*.parquet, unit_aliases.csv
 -> s3://{bucket}/MultiTechnique Alerts/auxiliar/hourmeters/{client}/...          (the raw inputs)
    data/auxiliar/golden/{client}/{hourmeter_daily,sampling_frequency}.parquet, hourmeter_run.json
 -> s3://{bucket}/MultiTechnique Alerts/auxiliar/golden/{client}/...             (the pipeline's outputs)

The keys mirror the local layout under the prefix the app's start-up download mirrors (``MultiTechnique Alerts/`` ->
``data/``). That matters twice: the mirror deletes every local file S3 does not have, so a raw file that was never
uploaded is lost at the next start with ``SYNC_DATA=True``, and an output that was never uploaded is missing (until the
first run) on every fresh instance.

Rules (the ones of ``src/data/fleet_status_s3.py``): every file is uploaded whole with one ``PutObject`` under its final
key, so a re-run overwrites and never duplicates; a file S3 already holds byte for byte is not uploaded again; nothing is
ever deleted. The raw folder keeps its own spelling (``EMIN``), the outputs folder is lowercase like every golden folder.
Only ``scripts/run_hourmeter_pipeline.py --sync-s3`` calls this: the scheduled run does not, so a development machine
cannot overwrite the shared bucket by accident.

Bucket: ``HOURMETER_S3_BUCKET`` (falls back to ``BUCKET_NAME``); prefix: ``HOURMETER_S3_PREFIX`` (default
``MultiTechnique Alerts/auxiliar``). Credentials are the ones of the other S3 scripts.
"""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from src.data import hourmeter_config as cfg
from src.data.alert_partition_s3 import S3SyncError, _is_not_found, make_s3_client
from src.data.alert_partition_s3 import S3Config as _PartitionS3Config

logger = logging.getLogger(__name__)

DEFAULT_S3_PREFIX = "MultiTechnique Alerts/auxiliar"
OUTPUT_FILES = (cfg.DAILY_FILE, cfg.FREQUENCY_FILE, cfg.RUN_FILE)

_CONTENT_TYPES = {".parquet": "application/vnd.apache.parquet", ".json": "application/json", ".csv": "text/csv"}


@dataclass(frozen=True)
class HourmeterS3Config:
    bucket: str
    prefix: str = DEFAULT_S3_PREFIX
    region: str = "us-east-1"

    @classmethod
    def from_env(cls) -> "HourmeterS3Config":
        bucket = os.getenv("HOURMETER_S3_BUCKET") or os.getenv("BUCKET_NAME")
        if not bucket:
            raise S3SyncError("No S3 bucket configured: set HOURMETER_S3_BUCKET (or BUCKET_NAME)")
        return cls(
            bucket=bucket,
            prefix=(os.getenv("HOURMETER_S3_PREFIX") or DEFAULT_S3_PREFIX).strip("/"),
            region=os.getenv("AWS_DEFAULT_REGION") or "us-east-1",
        )

    def raw_key(self, folder: str, name: str) -> str:
        return f"{self.prefix}/{cfg.HOURMETERS_FOLDER}/{folder}/{name}"

    def output_key(self, client: str, name: str) -> str:
        return f"{self.prefix}/golden/{client.lower()}/{name}"


def files_to_upload(client: str, root=None, config: Optional[HourmeterS3Config] = None) -> Dict[str, Path]:
    """``{S3 key: local file}`` for the client: its raw files (the manufacturers' parquet and the alias CSV) and the
    outputs of the last run that exist. Temporary files and the lock are never part of it."""
    config = config or HourmeterS3Config(bucket="-")
    files: Dict[str, Path] = {}
    folder = cfg.input_dir(client, root)
    if folder is not None:
        for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
            if path.is_file() and not path.name.startswith(".") and path.suffix.lower() in (".parquet", ".csv"):
                files[config.raw_key(folder.name, path.name)] = path
    for name in OUTPUT_FILES:
        path = cfg.output_dir(client, root) / name
        if path.is_file():
            files[config.output_key(client, name)] = path
    return files


def _md5_of(path: Path) -> str:
    digest = hashlib.md5()  # noqa: S324 - compared with S3's ETag, not a security use
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def upload_file(path: Path, key: str, config: HourmeterS3Config, s3) -> str:
    """Put one file in S3. ``"uploaded"`` or ``"unchanged"`` (S3 already holds it byte for byte)."""
    size = path.stat().st_size
    md5 = _md5_of(path)
    try:
        head = s3.head_object(Bucket=config.bucket, Key=key)
        if str(head.get("ETag", "")).strip('"') == md5 and head.get("ContentLength", size) == size:
            return "unchanged"
    except Exception as exc:  # noqa: BLE001 - botocore ClientError, or a stub's
        if not _is_not_found(exc):
            raise
    content_type = _CONTENT_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    with path.open("rb") as handle:
        s3.put_object(Bucket=config.bucket, Key=key, Body=handle, ContentType=content_type,
                      Metadata={"md5": md5})
    return "uploaded"


def upload_client(client: str, root=None, config: Optional[HourmeterS3Config] = None, s3=None) -> List[tuple]:
    """Put the client's raw files and outputs in S3. Returns ``[(key, "uploaded" | "unchanged"), ...]``; raises when
    there is nothing to upload, no bucket, or S3 refuses (the local files are never touched either way)."""
    config = config or HourmeterS3Config.from_env()
    files = files_to_upload(client, root, config)
    if not any(path.name in OUTPUT_FILES for path in files.values()):
        raise S3SyncError(f"{client}: the pipeline has not produced its outputs ({cfg.output_dir(client, root)})")
    s3 = s3 or make_s3_client(_PartitionS3Config(bucket=config.bucket, region=config.region))
    outcomes = []
    for key, path in files.items():
        outcome = upload_file(path, key, config, s3)
        logger.info("%s: s3://%s/%s %s (%d bytes)", client, config.bucket, key, outcome, path.stat().st_size)
        outcomes.append((key, outcome))
    return outcomes

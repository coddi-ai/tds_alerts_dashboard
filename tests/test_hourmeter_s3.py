"""S3 publication of the hour-meter pipeline (src/data/hourmeter_s3.py), against a stub client: no network."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from src.data import hourmeter_config as cfg
from src.data import hourmeter_pipeline as pipeline
from src.data import hourmeter_s3 as h3
from src.data.alert_partition_s3 import S3SyncError

NOW = datetime(2026, 10, 10, 15, 0, tzinfo=timezone.utc)
CONFIG = h3.HourmeterS3Config(bucket="bucket")


class NotFound(Exception):
    response = {"Error": {"Code": "404"}}


class StubS3:
    """The two calls the uploader makes; objects live in a dict like a bucket would hold them."""

    def __init__(self):
        self.objects = {}
        self.puts = []

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise NotFound()
        body = self.objects[Key]["Body"]
        return {"ETag": f'"{hashlib.md5(body).hexdigest()}"', "ContentLength": len(body)}

    def put_object(self, Bucket, Key, Body, ContentType, Metadata):
        data = Body.read() if hasattr(Body, "read") else Body
        self.objects[Key] = {"Body": data, "ContentType": ContentType, "Metadata": Metadata}
        self.puts.append(Key)


@pytest.fixture()
def root(tmp_path):
    raw = tmp_path / "auxiliar" / "hourmeters" / "EMIN"
    raw.mkdir(parents=True)
    pd.DataFrame([{"CodigoInterno": "U-1", "Vin": "V1", "Fecha": date(2026, 10, 1), "Medicion": "Horometro", "Valor": 10.0},
                  {"CodigoInterno": "U-1", "Vin": "V1", "Fecha": date(2026, 10, 10), "Medicion": "Horometro", "Valor": 60.0}]
                 ).to_parquet(raw / "CAT.parquet", index=False)
    (raw / "unit_aliases.csv").write_text("from,to\n", encoding="utf-8")
    (raw / "notes.txt").write_text("not an input", encoding="utf-8")
    oil = tmp_path / "oil" / "golden" / "emin"
    oil.mkdir(parents=True)
    pd.DataFrame([{"unitId": "U_1", "machineName": "camion", "componentName": "motor", "componentNameNormalized": "motor",
                   "sampleDate": pd.Timestamp("2026-10-01"), "machineHours": 10.0, "daysSincePrevious": pd.array([None], dtype="Int64")[0]}]
                 ).to_parquet(oil / "classified.parquet", index=False)
    assert pipeline.run_client("emin", root=tmp_path, now=NOW).status == "ok"
    return tmp_path


def test_the_keys_mirror_the_local_layout_under_the_mirrored_prefix(root):
    files = h3.files_to_upload("emin", root, CONFIG)
    assert sorted(files) == [
        "MultiTechnique Alerts/auxiliar/golden/emin/hourmeter_daily.parquet",
        "MultiTechnique Alerts/auxiliar/golden/emin/hourmeter_run.json",
        "MultiTechnique Alerts/auxiliar/golden/emin/sampling_frequency.parquet",
        "MultiTechnique Alerts/auxiliar/hourmeters/EMIN/CAT.parquet",          # the raw folder keeps its own spelling
        "MultiTechnique Alerts/auxiliar/hourmeters/EMIN/unit_aliases.csv",
    ]
    assert not any(path.name in (cfg.LOCK_FILE, "notes.txt") or path.name.endswith(".tmp") for path in files.values())


def test_every_file_is_uploaded_once_and_a_second_sync_uploads_nothing(root):
    s3 = StubS3()
    first = h3.upload_client("emin", root, CONFIG, s3)
    assert {outcome for _, outcome in first} == {"uploaded"} and len(first) == 5
    for key, path in h3.files_to_upload("emin", root, CONFIG).items():
        assert s3.objects[key]["Body"] == path.read_bytes()
    assert s3.objects["MultiTechnique Alerts/auxiliar/golden/emin/hourmeter_run.json"]["ContentType"] == "application/json"
    assert s3.objects["MultiTechnique Alerts/auxiliar/hourmeters/EMIN/CAT.parquet"]["ContentType"] == "application/vnd.apache.parquet"

    s3.puts.clear()
    second = h3.upload_client("emin", root, CONFIG, s3)
    assert {outcome for _, outcome in second} == {"unchanged"} and s3.puts == []


def test_a_changed_file_is_uploaded_again_and_only_that_one(root):
    s3 = StubS3()
    h3.upload_client("emin", root, CONFIG, s3)
    s3.puts.clear()
    assert pipeline.run_client("emin", root=root, now=NOW + timedelta(days=1)).status == "ok"   # the next day: new outputs
    h3.upload_client("emin", root, CONFIG, s3)
    assert "MultiTechnique Alerts/auxiliar/hourmeters/EMIN/CAT.parquet" not in s3.puts       # the raw file did not change
    assert "MultiTechnique Alerts/auxiliar/hourmeters/EMIN/unit_aliases.csv" not in s3.puts
    assert "MultiTechnique Alerts/auxiliar/golden/emin/hourmeter_run.json" in s3.puts
    assert "MultiTechnique Alerts/auxiliar/golden/emin/sampling_frequency.parquet" in s3.puts


def test_nothing_is_ever_deleted_from_the_bucket(root):
    s3 = StubS3()
    s3.objects["MultiTechnique Alerts/auxiliar/hourmeters/EMIN/OLD.parquet"] = {"Body": b"x"}
    h3.upload_client("emin", root, CONFIG, s3)
    assert "MultiTechnique Alerts/auxiliar/hourmeters/EMIN/OLD.parquet" in s3.objects


def test_without_outputs_there_is_nothing_to_publish(tmp_path):
    (tmp_path / "auxiliar" / "hourmeters" / "EMIN").mkdir(parents=True)
    with pytest.raises(S3SyncError, match="has not produced its outputs"):
        h3.upload_client("emin", tmp_path, CONFIG, StubS3())


def test_a_bucket_is_required(monkeypatch):
    monkeypatch.delenv("HOURMETER_S3_BUCKET", raising=False)
    monkeypatch.delenv("BUCKET_NAME", raising=False)
    with pytest.raises(S3SyncError):
        h3.HourmeterS3Config.from_env()
    monkeypatch.setenv("BUCKET_NAME", "b")
    assert h3.HourmeterS3Config.from_env() == h3.HourmeterS3Config(bucket="b", prefix="MultiTechnique Alerts/auxiliar")

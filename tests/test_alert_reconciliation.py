"""The four daily checks of the alert partitioner: every run compares the CSV with the partitions and the index.

Covers what `scripts/partition_alerts.py` now does per client (refresh the source, reconcile, sync, verify S3) and the
`reconcile_client` it is built on. The schedule and the e-mail dependency are in tests/test_partition_scheduler.py.
"""

from __future__ import annotations

import importlib.util
import io
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.data import alert_partition_builder as builder
from src.data import alert_partition_s3 as s3_sync
from src.data import alert_partitions as store
from tests.alert_partition_support import FakeS3
from tests.test_alert_partitions import CONFIG, _client_dir, _dataset, _row, _write_csv

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "partition_alerts.py"
_spec = importlib.util.spec_from_file_location("partition_alerts_script_reconcile", SCRIPT)
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("DASHBOARD_FRAME_ENGINE", "pandas")
    monkeypatch.setenv("ALERT_PARTITIONS_S3_BUCKET", "bucket")
    return tmp_path


def run(root, s3, *, refresh=False, results=None, **kwargs):
    """One scheduled run: what the app starts (no backfill, sync on)."""
    return cli.run(root=str(root), clients=None, backfill=False, sync_s3=True, validate=False,
                   s3_options={"bucket": "bucket"}, s3_client=s3, refresh_source=refresh, results=results, **kwargs)


def first_run(root, s3, client="capstone", frame=None):
    """CSV on disk, first publication (S3 empty): the way a deployment starts."""
    _write_csv(root, client, _dataset() if frame is None else frame)
    results = {}
    assert run(root, s3, results=results) == 0
    return results


def mtimes(root, client="capstone"):
    return {str(p): p.stat().st_mtime_ns for p in _client_dir(root, client).rglob("*.parquet")}


def sources_of(root, client="capstone"):
    return pd.read_csv(_client_dir(root, client) / "consolidated_alerts.csv")


# ---------------------------------------------------------------------------
# Everything in sync: nothing is written or uploaded
# ---------------------------------------------------------------------------

def test_with_everything_in_sync_a_run_writes_and_uploads_nothing(data_root, caplog):
    s3 = FakeS3()
    first_run(data_root, s3)
    before_local, before_s3 = mtimes(data_root), {k: v["Body"] for k, v in s3.objects.items()}
    s3.puts.clear()
    results = {}
    with caplog.at_level("INFO"):
        assert run(data_root, s3, results=results) == 0
    assert mtimes(data_root) == before_local          # not a byte rewritten locally ...
    assert s3.puts == [] and s3.deleted == []         # ... nor uploaded
    assert {k: v["Body"] for k, v in s3.objects.items()} == before_s3
    record = results["capstone"]["alerts"]
    assert record["status"] == "complete" and record["s3"] == "ok" and record["repaired"] == 0
    assert "alerts reconciliation COMPLETE" in caplog.text


def test_a_partition_written_by_another_pyarrow_is_the_same_content_and_is_not_rewritten(data_root):
    """The bytes of a Parquet file depend on the library; the alerts in it are what the check compares."""
    _write_csv(data_root, "capstone", _dataset())
    builder.build_client("capstone", data_root)
    path = _client_dir(data_root) / "2026-07-06" / "file.parquet"
    table = pq.read_table(path)
    pq.write_table(table, path, compression="snappy")  # same alerts, other bytes
    other_bytes = path.read_bytes()
    result, report = builder.reconcile_client("capstone", data_root)
    assert report.status == "complete" and report.rewritten == [] and result.written == []
    assert path.read_bytes() == other_bytes


# ---------------------------------------------------------------------------
# Repair
# ---------------------------------------------------------------------------

def _drop_alert_from_partitions(root, fusion_id="F-006", client="capstone"):
    """Simulate the failure: the alert is in the CSV but missing from its partition and from the index."""
    directory = _client_dir(root, client)
    for path in directory.rglob("file.parquet"):
        table = pq.read_table(path)
        keep = [i for i, v in enumerate(table.column("FusionID").to_pylist()) if v != fusion_id]
        if len(keep) != table.num_rows:
            pq.write_table(table.take(pa.array(keep, pa.int64())).replace_schema_metadata(table.schema.metadata), path)
    index = store.index_path(directory)
    table = pq.read_table(index)
    keep = [i for i, v in enumerate(table.column("FusionID").to_pylist()) if v != fusion_id]
    pq.write_table(table.take(pa.array(keep, pa.int64())), index)


def _mirror_local_into(s3, root, client="capstone"):
    """S3 holds what the disk holds (the EFS is refreshed from S3): copy the damaged files up."""
    import hashlib

    directory = _client_dir(root, client)
    for path in directory.rglob("*.parquet"):
        rel = path.relative_to(directory).as_posix()
        body = path.read_bytes()
        rows = pq.read_metadata(path).num_rows
        s3.objects[f"{CONFIG.prefix}/{client}/{rel}"] = {
            "Body": body, "Metadata": {"sha256": hashlib.sha256(body).hexdigest(), "rows": str(rows)}}


def test_an_alert_missing_from_the_partitions_is_repaired_logged_and_s3_matches(data_root, caplog):
    s3 = FakeS3()
    first_run(data_root, s3)
    _drop_alert_from_partitions(data_root, "F-006")
    _mirror_local_into(s3, data_root)
    damaged_index = pq.read_table(io.BytesIO(s3.objects[f"{CONFIG.prefix}/capstone/_alert_index.parquet"]["Body"]))
    assert "F-006" not in damaged_index.column("FusionID").to_pylist()  # S3 holds the damaged state too
    s3.puts.clear()
    results = {}
    with caplog.at_level("INFO"):
        assert run(data_root, s3, results=results) == 0
    record = results["capstone"]["alerts"]
    assert record["status"] == "repaired" and record["missing"] == 1 and record["repaired"] == 1 and record["s3"] == "ok"
    assert "alerts reconciliation REPAIRED - repaired 1 alert(s)" in caplog.text
    # only the affected partition and the index were rewritten and uploaded
    assert sorted(s3.puts) == sorted([f"{CONFIG.prefix}/capstone/2026-07-13/file.parquet", f"{CONFIG.prefix}/capstone/_alert_index.parquet"])
    assert builder.validate_client("capstone", data_root).ok
    assert s3_sync.verify_client(s3, CONFIG, builder.reconcile_client("capstone", data_root)[0]) == []
    # the views read the repaired partition
    assert "F-006" in set(store.read_paths(store.partition_paths(_client_dir(data_root), ["2026-07-13"]))["FusionID"])


def test_a_whole_missing_week_is_rebuilt(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    import shutil

    shutil.rmtree(_client_dir(data_root) / "2026-07-20")
    results = {}
    assert run(data_root, s3, results=results) == 0
    assert results["capstone"]["alerts"]["status"] == "repaired" and results["capstone"]["alerts"]["missing"] == 2  # F-007, F-008
    assert (_client_dir(data_root) / "2026-07-20" / "file.parquet").is_file()
    assert f"{CONFIG.prefix}/capstone/2026-07-20/file.parquet" in s3.objects


def test_a_new_alert_in_the_csv_is_picked_up_and_counted(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    csv = _client_dir(data_root) / "consolidated_alerts.csv"
    frame = pd.concat([sources_of(data_root), pd.DataFrame([_row(11, "CA-4", "2026-08-05T10:00:00+00:00"),
                                                            _row(12, "CA-1", "2026-07-08T10:00:00+00:00")])], ignore_index=True)
    frame.to_csv(csv, index=False)
    results = {}
    assert run(data_root, s3, results=results) == 0
    record = results["capstone"]["alerts"]
    assert (record["status"], record["missing"], record["repaired"], record["source_rows"]) == ("repaired", 2, 2, 12)
    assert builder.validate_client("capstone", data_root).ok


def test_an_extra_alert_and_a_changed_alert_are_repaired(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    csv = _client_dir(data_root) / "consolidated_alerts.csv"
    frame = sources_of(data_root)
    frame = frame[frame.FusionID != "F-009"]                               # the alert left the CSV
    frame.loc[frame.FusionID == "F-004", "mensaje_ia"] = "texto corregido"  # and another one changed
    frame.to_csv(csv, index=False)
    results = {}
    assert run(data_root, s3, results=results) == 0
    record = results["capstone"]["alerts"]
    assert record["status"] == "repaired" and record["extra"] == 1 and record["different"] == 1
    assert "F-009" not in set(store.read_paths(store.partition_paths(_client_dir(data_root), store.list_weeks(_client_dir(data_root))))["FusionID"])


def test_an_unreadable_partition_is_rebuilt(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    (_client_dir(data_root) / "2026-07-06" / "file.parquet").write_bytes(b"not a parquet file")
    assert run(data_root, s3) == 0
    assert builder.validate_client("capstone", data_root).ok


def test_a_client_that_cannot_be_repaired_is_incomplete_not_complete(data_root, caplog, monkeypatch):
    s3 = FakeS3()
    first_run(data_root, s3)
    _drop_alert_from_partitions(data_root, "F-006")
    monkeypatch.setattr(builder, "_write_atomic", lambda table, final: (False, "x", "x", 0))  # the repair does not stick
    s3.puts.clear()
    results = {}
    with caplog.at_level("ERROR"):
        assert run(data_root, s3, results=results) == cli.EXIT_BUILD_ERROR
    record = results["capstone"]["alerts"]
    assert record["status"] == "incomplete" and record["problems"]
    assert "alerts reconciliation INCOMPLETE" in caplog.text and "not in the partitions" in caplog.text
    assert s3.puts == []  # an incomplete set is never pushed


def test_one_incomplete_client_fails_the_run_but_not_the_others(data_root, monkeypatch):
    s3 = FakeS3()
    _write_csv(data_root, "capstone", _dataset())
    _write_csv(data_root, "cda", _dataset())
    assert run(data_root, s3) == 0
    _drop_alert_from_partitions(data_root, "F-006", "cda")
    real = builder._write_atomic
    monkeypatch.setattr(builder, "_write_atomic", lambda table, final: (False, "x", "x", 0) if "cda" in str(final) else real(table, final))
    results = {}
    assert run(data_root, s3, results=results) == 1
    assert results["capstone"]["alerts"]["status"] == "complete" and results["cda"]["alerts"]["status"] == "incomplete"


# ---------------------------------------------------------------------------
# S3: uploads, verification, failures
# ---------------------------------------------------------------------------

def test_a_failed_upload_ends_the_run_failed_and_the_client_is_not_complete(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    csv = _client_dir(data_root) / "consolidated_alerts.csv"
    frame = sources_of(data_root)
    frame.loc[0, "mensaje_ia"] = "cambio"
    frame.to_csv(csv, index=False)
    s3.fail_put = {k for k in s3.objects if k.endswith("2026-06-29/file.parquet")}
    results = {}
    assert run(data_root, s3, results=results) == cli.EXIT_S3_ERROR
    record = results["capstone"]["alerts"]
    assert record["s3"] == "failed" and record["status"] == "error"
    s3.fail_put.clear()
    assert run(data_root, s3, results=results) == 0 and results["capstone"]["alerts"]["s3"] == "ok"  # the next run retries


def test_the_run_ends_by_verifying_s3_so_a_lying_upload_is_a_failure(data_root, caplog):
    s3 = FakeS3()
    first_run(data_root, s3)
    csv = _client_dir(data_root) / "consolidated_alerts.csv"
    frame = sources_of(data_root)
    frame.loc[0, "mensaje_ia"] = "cambio"
    frame.to_csv(csv, index=False)
    s3.drop_put = {f"{CONFIG.prefix}/capstone/2026-06-29/file.parquet"}  # PutObject answers "ok" and stores nothing
    results = {}
    with caplog.at_level("ERROR"):
        assert run(data_root, s3, results=results) == cli.EXIT_S3_ERROR
    assert "S3 verification after the sync" in caplog.text and results["capstone"]["alerts"]["s3"] == "failed"


def test_local_partitions_that_s3_does_not_hold_are_uploaded_even_when_the_content_matches_the_csv(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    del s3.objects[f"{CONFIG.prefix}/capstone/2026-07-06/file.parquet"]
    s3.puts.clear()
    results = {}
    assert run(data_root, s3, results=results) == 0
    assert s3.puts == [f"{CONFIG.prefix}/capstone/2026-07-06/file.parquet"]
    assert results["capstone"]["alerts"]["status"] == "complete" and results["capstone"]["alerts"]["s3"] == "ok"


def test_overlapping_runs_leave_valid_partitions_locally_and_in_s3(data_root):
    """Two runs at once (main and dev, or a manual one): the loser is refused by the lock, nothing is half written."""
    s3 = FakeS3()
    _write_csv(data_root, "capstone", _dataset())
    outcomes, errors = [], []
    start = threading.Barrier(2)

    def go():
        try:
            start.wait(5)
            outcomes.append(run(data_root, s3))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert not errors
    assert run(data_root, s3) == 0  # the next run: whatever the overlap left, it ends complete
    assert builder.validate_client("capstone", data_root).ok
    result, report = builder.reconcile_client("capstone", data_root)
    assert report.status == "complete" and s3_sync.verify_client(s3, CONFIG, result) == []
    assert not list(_client_dir(data_root).rglob("*.tmp-*"))


def test_two_machines_with_different_csv_versions_never_leave_a_half_written_object(data_root, tmp_path_factory):
    """An object is replaced whole: whatever order two machines write in, every key holds a complete, readable file."""
    other = tmp_path_factory.mktemp("other_machine")
    s3 = FakeS3()
    first_run(data_root, s3)
    newer = pd.concat([sources_of(data_root), pd.DataFrame([_row(11, "CA-4", "2026-08-05T10:00:00+00:00")])], ignore_index=True)
    _write_csv(other, "capstone", newer)
    assert run(other, s3) == 0          # the other machine publishes the newer CSV
    assert run(data_root, s3) == 0      # the first one, with the older CSV, runs afterwards
    for key, item in s3.objects.items():
        if key.endswith(".parquet"):
            pq.read_table(io.BytesIO(item["Body"]))  # every object is a whole, readable file
    assert run(other, s3) == 0 and builder.validate_client("capstone", other).ok  # and the newer run repairs S3 again


# ---------------------------------------------------------------------------
# New clients, the source CSV, the result file
# ---------------------------------------------------------------------------

def test_a_new_client_folder_is_included_with_no_code_change_and_publishes_itself(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    _write_csv(data_root, "nuevo", _dataset())  # a folder with a consolidated_alerts.csv, nothing else
    results = {}
    assert run(data_root, s3, results=results) == 0
    assert results["nuevo"]["alerts"]["status"] == "repaired" and results["nuevo"]["alerts"]["s3"] == "ok"
    assert f"{CONFIG.prefix}/nuevo/_backfill_complete.json" in s3.objects and f"{CONFIG.prefix}/nuevo/_alert_index.parquet" in s3.objects
    assert run(data_root, s3, results=results) == 0 and results["nuevo"]["alerts"]["status"] == "complete"


def test_a_client_s3_already_holds_without_its_marker_is_still_refused(data_root, caplog):
    s3 = FakeS3()
    first_run(data_root, s3)
    del s3.objects[f"{CONFIG.prefix}/capstone/_backfill_complete.json"]
    with caplog.at_level("ERROR"):
        assert run(data_root, s3) == cli.EXIT_S3_ERROR
    assert "no complete history" in caplog.text


def test_the_source_csv_is_refreshed_from_s3_before_the_build(data_root):
    """9 Dec 2026: the CSV landed at 07:32 and the 08:00 run built from a copy without 42 of its alerts."""
    s3 = FakeS3()
    first_run(data_root, s3)
    newer = pd.concat([sources_of(data_root), pd.DataFrame([_row(11, "CA-4", "2026-08-05T10:00:00+00:00")])], ignore_index=True)
    csv_body = newer.to_csv(index=False).encode()
    s3.objects[f"{CONFIG.prefix}/capstone/consolidated_alerts.csv"] = {
        "Body": csv_body, "Metadata": {}, "LastModified": datetime(2030, 1, 1, tzinfo=timezone.utc)}
    results = {}
    assert run(data_root, s3, refresh=True, results=results) == 0
    assert s3.downloads == [f"{CONFIG.prefix}/capstone/consolidated_alerts.csv"]
    assert len(sources_of(data_root)) == 11 and results["capstone"]["alerts"]["missing"] == 1
    s3.downloads.clear()
    assert run(data_root, s3, refresh=True) == 0 and s3.downloads == []  # up to date: nothing downloaded again


def test_without_the_refresh_the_local_csv_is_used_as_it_is(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    s3.objects[f"{CONFIG.prefix}/capstone/consolidated_alerts.csv"] = {"Body": b"x", "Metadata": {}}
    assert run(data_root, s3, refresh=False) == 0 and s3.downloads == []


def test_a_client_with_no_csv_in_s3_keeps_its_local_one(data_root):
    s3 = FakeS3()
    _write_csv(data_root, "capstone", _dataset())
    assert run(data_root, s3, refresh=True) == 0 and len(sources_of(data_root)) == 10


def test_a_source_that_cannot_be_checked_fails_the_run_instead_of_building_from_an_old_copy(data_root, monkeypatch, caplog):
    s3 = FakeS3()
    first_run(data_root, s3)
    monkeypatch.setattr(s3, "head_object", lambda **kw: (_ for _ in ()).throw(RuntimeError("S3 is down")), raising=False)
    results = {}
    with caplog.at_level("ERROR"):
        assert run(data_root, s3, refresh=True, results=results) == cli.EXIT_S3_ERROR
    assert "could not refresh the source CSV" in caplog.text and results["capstone"]["alerts"]["status"] == "error"


def test_the_source_csv_is_never_modified_by_a_reconciliation(data_root):
    s3 = FakeS3()
    first_run(data_root, s3)
    csv = _client_dir(data_root) / "consolidated_alerts.csv"
    before = csv.read_bytes()
    _drop_alert_from_partitions(data_root)
    run(data_root, s3)
    assert csv.read_bytes() == before


def test_the_result_file_carries_the_per_client_outcome_for_the_scheduler(data_root, tmp_path):
    _write_csv(data_root, "capstone", _dataset())
    target = tmp_path / "state" / "result.json"
    s3 = FakeS3()
    results = {}
    status = cli.run(root=str(data_root), clients=None, backfill=False, sync_s3=True, validate=False,
                     s3_options={"bucket": "bucket"}, s3_client=s3, results=results)
    cli.write_result_file(target, status, results)
    body = json.loads(target.read_text(encoding="utf-8"))
    assert body["exit_code"] == 0 and body["clients"]["capstone"]["status"] == "repaired" and body["clients"]["capstone"]["s3"] == "ok"
    assert not list(target.parent.glob("*.tmp-*"))
    assert cli.parse_args(["--result-file", str(target), "--refresh-source"]).refresh_source is True
    assert cli.parse_args([]).refresh_source is None  # a manual run keeps the local CSV unless asked


def test_the_run_is_failed_when_any_client_is_not_complete_and_ok_only_when_all_are(data_root):
    s3 = FakeS3()
    _write_csv(data_root, "capstone", _dataset())
    _write_csv(data_root, "cda", _dataset().drop(columns=["UnitId"]))  # a CSV the build cannot use
    results = {}
    assert run(data_root, s3, results=results) == cli.EXIT_BUILD_ERROR
    assert results["cda"]["alerts"]["status"] == "error" and results["capstone"]["alerts"]["status"] in ("repaired", "complete")


# ---------------------------------------------------------------------------
# The credentials of every machine that can start a run
# ---------------------------------------------------------------------------

def test_the_access_check_passes_when_the_credentials_can_write_overwrite_list_and_delete(data_root):
    s3 = FakeS3()
    assert s3_sync.check_write_access(s3, CONFIG) == []
    assert s3.puts and len(s3.puts) == 2 and s3.deleted  # written, overwritten, deleted
    assert not [k for k in s3.objects if "_access_probe" in k]  # nothing left behind


@pytest.mark.parametrize("refused", ["put_object", "delete_objects"])
def test_the_access_check_names_what_the_credentials_cannot_do(refused):
    s3 = FakeS3()

    def deny(*a, **k):
        raise PermissionError("AccessDenied")

    setattr(s3, refused, deny)
    problems = s3_sync.check_write_access(s3, CONFIG)
    assert problems and ("cannot write" in problems[0] if refused == "put_object" else any("cannot delete" in p for p in problems))


def test_a_policy_that_allows_the_first_write_but_not_the_overwrite_is_caught():
    s3 = FakeS3()
    real = s3.put_object
    seen = []

    def once(**kw):
        if kw["Key"] in seen:
            raise PermissionError("AccessDenied: overwrite")
        seen.append(kw["Key"])
        return real(**kw)

    s3.put_object = once
    assert any("cannot overwrite" in p for p in s3_sync.check_write_access(s3, CONFIG))


def test_the_access_check_is_a_script_mode_that_exits_nonzero_on_a_refusal(monkeypatch):
    args = cli.parse_args(["--check-s3-access", "--bucket", "bucket"])
    assert args.check_s3_access is True
    assert cli.check_s3_access(args, s3_client=FakeS3()) == 0
    broken = FakeS3()
    broken.put_object = lambda **kw: (_ for _ in ()).throw(PermissionError("AccessDenied"))
    assert cli.check_s3_access(args, s3_client=broken) == cli.EXIT_S3_ERROR

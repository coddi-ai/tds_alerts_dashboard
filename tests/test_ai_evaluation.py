"""Evaluación IA · Reportes de aceite: eligibility, rounds, the S3-first file store, concurrency, the master, the summary, access and the
callbacks, all over a temp data root and a fake S3 (no network, no real data)."""

from __future__ import annotations

import io
import json
import threading
from pathlib import Path

import dash
import flask
import pandas as pd
import pytest
from dash._callback_context import context_value
from dash._utils import AttributeDict
from dash.exceptions import PreventUpdate

from dashboard import layout
from dashboard.callbacks import access_control_callbacks as access_control
from dashboard.callbacks import ai_evaluation_callbacks as cb
from dashboard.services_registry import NAV_PATHS, nav_id_for_pathname
from dashboard.tabs import tab_ai_evaluation as tab
from src.data import ai_evaluation_access as access
from src.data import ai_evaluation_rounds as rounds
from src.data import ai_evaluation_store as store
from src.data import ai_evaluation_view as view

GROUPS = {"Hierro": "Desgaste", "Silicio": "Contaminante", "Calcio": "Aditivo", "Viscocidad": "Fisico Quimico"}
ADMIN = {"username": "admin", "role": "admin", "clients": ["EMIN", "ENEX"]}


# --------------------------------------------------------------------------- a small world


def _frame(client="EMIN", *, normal=18, alerts=4, other_pair=20):
    """One unit of one (machine, component) pair with ``normal + alerts`` samples (monthly), plus a pair of ``other_pair`` samples."""
    rows = []

    def add(number, day, status, unit, machine, component, hierro, rec="Diagnóstico: hierro alto.\nAcción: revisar."):
        rows.append({
            "client": client, "sampleNumber": str(number), "sampleDate": pd.Timestamp(day), "unitId": unit, "machineName": machine,
            "componentName": component, "componentNameNormalized": component, "oilMeter": 300.0 + number % 100, "componentHours": None,
            "oilHourRange": "ALL", "report_status": status, "anomalyType": "Desgaste de Componentes" if status != "Normal" else "Normal",
            "trackingState": "Seguimiento" if status != "Normal" else "Normal", "ai_recommendation": rec if status != "Normal" else None,
            "Hierro": hierro, "Silicio": 10.0 + number % 7, "Calcio": 3000.0, "Viscocidad": 14.0,
        })

    months = pd.date_range("2025-01-15", periods=normal + alerts, freq="MS")
    for index, day in enumerate(months):
        status = "Normal" if index < normal else ("Alerta" if index % 2 else "Anormal")
        add(1000 + index, day, status, "U1", "camion", "motor", 20.0 + index * 6)
    for index, day in enumerate(pd.date_range("2025-01-20", periods=other_pair, freq="MS")):
        add(2000 + index, day, "Alerta", "U2", "bulldozer", "hidraulico", 15.0 + index)
    return pd.DataFrame(rows)


def _limits(client="EMIN"):
    band = {"ALL": {"LIC": None, "LIM": None, "LSM": 60.0, "LSC": 100.0}}
    visc = {"ALL": {"LIC": 10.0, "LIM": 12.0, "LSM": 16.0, "LSC": 18.0}}
    # Keys spelled differently from the frame's columns: case, accent, spaces.
    return {client: {"Camion": {"MOTOR": {" hierro ": band, "viscócidad": {}, "Viscocidad": visc}}}}


def _create(mode="local", s3=None, frames=None, **kwargs):
    frames = frames if frames is not None else {"EMIN": _frame()}
    return rounds.create_round(
        clients=tuple(frames), mode=mode, s3_client=s3, frame_loader=lambda client: frames[client],
        limits_loader=lambda client: _limits(client), groups_loader=lambda: dict(GROUPS), created_by="tester", **kwargs)


class FakeS3:
    """A dict-backed bucket. ``order`` records what happened; a put checks that the disk copy does not exist yet (S3 first)."""

    def __init__(self, fail_keys=(), fail_all=False, local_root: Path | None = None):
        self.objects: dict[str, bytes] = {}
        self.order: list[str] = []
        self.fail_keys, self.fail_all, self.local_root = tuple(fail_keys), fail_all, local_root
        self.disk_existed_at_put: list[bool] = []
        self.hidden: set[str] = set()      # objects that were accepted but cannot be found afterwards

    def put_object(self, Bucket, Key, Body, **extra):
        if self.fail_all or any(fragment in Key for fragment in self.fail_keys):
            raise RuntimeError("endpoint unreachable s3://secret-bucket/" + Key)
        if self.local_root is not None:
            relative = Key.split("ai_evaluations/", 1)[1]
            self.disk_existed_at_put.append((self.local_root / relative).exists())
        self.objects[Key] = Body
        self.order.append(Key)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            error = RuntimeError("missing")
            error.response = {"Error": {"Code": "NoSuchKey"}}
            raise error
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, Bucket, Key):
        if Key not in self.objects or Key in self.hidden:
            error = RuntimeError("missing")
            error.response = {"Error": {"Code": "404"}}
            raise error
        return {"ContentLength": len(self.objects[Key])}

    def list_objects_v2(self, Bucket, Prefix, Delimiter=None, **kwargs):
        prefixes = sorted({Prefix + key[len(Prefix):].split("/")[0] + "/" for key in self.objects if key.startswith(Prefix) and "/" in key[len(Prefix):]})
        contents = [{"Key": key} for key in sorted(self.objects) if key.startswith(Prefix)]
        return {"CommonPrefixes": [{"Prefix": value} for value in prefixes], "Contents": contents, "IsTruncated": False}


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("DEPLOY_STATUS", "development")
    monkeypatch.delenv("AI_EVALUATION_SYNC_S3", raising=False)
    monkeypatch.setenv("AI_EVALUATION_S3_BUCKET", "test-bucket")
    store.reset_memory()
    yield tmp_path
    store.reset_memory()


@pytest.fixture
def app():
    flask_app = dash.Dash(__name__).server
    flask_app.secret_key = "test"
    return flask_app


def _login(app, user):
    context = app.test_request_context("/")
    context.push()
    flask.session["dashboard_user"] = user
    return context


@pytest.fixture
def admin(app):
    context = _login(app, "admin")
    yield {"username": "admin"}
    context.pop()


def _evaluate(round_id, key, user="admin", *, grade=5, text="Buen diagnóstico", condition="good", anomaly="good", tracking="bad", base=0, **kwargs):
    return store.save_evaluation(round_id, key, user=user, grade=grade, justification=text, sample_condition=condition, anomaly_type=anomaly,
                                 tracking_state=tracking, base_revision=base, mode=kwargs.pop("mode", "local"), **kwargs)


def _keys(round_id):
    return list(store.read_examples_meta(round_id).sort_values("sample_date", ascending=False)["report_key"])


# --------------------------------------------------------------------------- eligibility (spec §2)


def test_eligibility_status_comment_and_pair_size():
    frame = _frame(normal=17, alerts=4, other_pair=20)           # the main pair has 21 samples: more than 20
    eligible = rounds.eligible_reports(frame, 20)
    assert set(eligible["report_status"]) == {"Alerta", "Anormal"}      # Normal samples are never graded
    assert set(eligible["machineName"]) == {"camion"}                    # the 20-sample pair is out: it needs MORE than X
    assert len(eligible) == 4
    assert rounds.eligible_reports(_frame(normal=16, alerts=4), 20).empty          # 20 samples exactly: not enough
    assert len(rounds.eligible_reports(_frame(normal=16, alerts=4, other_pair=21), 20)) == 21   # Normal samples count toward the pair
    assert len(rounds.eligible_reports(_frame(normal=16, alerts=4), 10)) == 4 + 20   # X is configurable


def test_eligibility_skips_reports_without_an_ai_comment():
    frame = _frame()
    frame.loc[frame["report_status"] == "Anormal", "ai_recommendation"] = "  "
    assert set(rounds.eligible_reports(frame, 20)["report_status"]) == {"Alerta"}


def test_report_key_is_client_plus_sample_number_and_safe_as_a_file_name():
    assert store.report_key("EMIN", "2310011417") == "emin__2310011417"
    assert store.report_key("enex", "A/B 1") != store.report_key("enex", "A_B_1")           # escaping never collides
    store.check_report_key(store.report_key("enex", "ñandú/../x"))
    with pytest.raises(store.RoundError):
        store.check_report_key("../../etc/passwd")


# --------------------------------------------------------------------------- rounds and files (spec §3)


def test_round_files_and_every_report_starts_pending(world):
    document = _create()
    root = world / "ai_evaluations" / "oil"
    assert document["round_id"] == "r001" and document["number"] == 1 and document["min_samples"] == 20
    for name in ("round.json", "examples.parquet", "master.json"):
        assert (root / "rounds" / "r001" / name).is_file()
    assert json.loads((root / "active_round.json").read_text())["round_id"] == "r001"
    master = store.read_master("r001")
    assert master["total"] == 4 and master["resolved"] == 0 and {row["status"] for row in master["reports"]} == {"pending"}
    assert set(master["reports"][0]) >= {"report_key", "client", "unit", "machine", "component", "sample_date", "status", "updated_by", "updated_at"}
    assert not list((root / "rounds" / "r001" / "evaluations").glob("*")) if (root / "rounds" / "r001" / "evaluations").exists() else True


def test_examples_are_frozen_with_limits_previous_sample_and_no_later_data():
    _create()
    meta = store.read_examples_meta("r001").sort_values("sample_date")
    first = store.read_example("r001", meta.iloc[0]["report_key"])
    assert first["ai_recommendation"].startswith("Diagnóstico") and first["report_status"] in ("Alerta", "Anormal")
    sample_day = pd.Timestamp(first["sample_date"]).strftime("%Y-%m-%d")
    dates = [item["date"] for item in first["history"]["samples"]]
    assert dates and max(dates) <= sample_day                       # nothing dated after the evaluated sample
    assert dates[-1] == sample_day
    assert any(item["report_status"] == "Normal" for item in first["history"]["samples"])   # Normal samples stay in the history
    assert first["previous"]["date"] < sample_day and first["previous"]["values"]["Hierro"] is not None
    # Limits are the ones of the sample, found although the file spells the keys differently (case, accents, spaces).
    assert first["limits"]["found"] and first["limits"]["essays"]["Hierro"]["LSM"] == 60.0
    assert first["limits"]["essays"]["Viscocidad"]["LIC"] == 10.0
    assert set(first["limits"]["missing"]) == {"Silicio", "Calcio"}
    last = store.read_example("r001", meta.iloc[-1]["report_key"])
    assert max(item["date"] for item in last["history"]["samples"]) == pd.Timestamp(last["sample_date"]).strftime("%Y-%m-%d")


def test_a_sample_without_component_limits_still_has_its_values():
    frames = {"EMIN": _frame()}
    document = rounds.create_round(clients=("EMIN",), frame_loader=lambda c: frames[c], limits_loader=lambda c: {}, groups_loader=lambda: dict(GROUPS))
    example = store.read_example(document["round_id"], _keys("r001")[0])
    assert example["limits"]["found"] is False and example["limits"]["failed"] == "client" and example["values"]["Hierro"] > 0
    groups = view.table_groups(example, GROUPS)
    assert all(row.estado is None and not row.has_limits for table in groups for row in table.rows)
    assert view.limits_problem(example) == "client"


def test_a_second_round_leaves_the_first_one_unchanged(world):
    _create()
    root = world / "ai_evaluations" / "oil"
    key = _keys("r001")[0]
    assert _evaluate("r001", key).ok
    before = {path: path.read_bytes() for path in (root / "rounds" / "r001").rglob("*") if path.is_file() and ".locks" not in path.parts}
    second = _create()
    assert second["round_id"] == "r002"
    assert {path: path.read_bytes() for path in before} == before
    assert json.loads((root / "active_round.json").read_text())["round_id"] == "r002"
    master = store.read_master("r002")
    assert master["resolved"] == 0                      # all reports start pending, including ones graded in round 1
    assert store.active_round()["round_id"] == "r002"


def test_round_files_go_to_s3_before_the_active_pointer_and_before_the_disk(world, monkeypatch):
    s3 = FakeS3(local_root=world / "ai_evaluations")
    _create(mode="s3", s3=s3)
    keys = [key.split("ai_evaluations/")[1] for key in s3.order]
    assert keys[-1] == "oil/active_round.json" and set(keys[:-1]) == {f"oil/rounds/r001/{n}" for n in ("examples.parquet", "master.json", "round.json")}
    assert not any(s3.disk_existed_at_put)               # every file reached S3 before the disk
    assert all(key.startswith("MultiTechnique Alerts/ai_evaluations/oil/") for key in s3.order)


def test_a_failed_upload_leaves_the_previous_round_active(world):
    _create()
    pointer = (world / "ai_evaluations" / "oil" / "active_round.json").read_bytes()
    s3 = FakeS3(fail_keys=("round.json",))
    with pytest.raises(store.StoreError):
        _create(mode="s3", s3=s3)
    assert (world / "ai_evaluations" / "oil" / "active_round.json").read_bytes() == pointer
    assert not any(key.endswith("active_round.json") for key in s3.objects)


def test_a_round_with_nothing_eligible_is_refused():
    with pytest.raises(store.RoundError):
        _create(frames={"EMIN": _frame(normal=5, alerts=2, other_pair=3)})


# --------------------------------------------------------------------------- saving (spec §3, §4, rules)


def test_a_save_creates_one_file_and_updates_the_master(world):
    _create()
    key = _keys("r001")[0]
    outcome = _evaluate("r001", key, user="admin")
    assert outcome.ok and outcome.evaluation["revision"] == 1
    path = world / "ai_evaluations" / "oil" / "rounds" / "r001" / "evaluations" / f"{key}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert set(document) == set(store.EVALUATION_FIELDS)
    assert document["ai_comment_grade"] == 5 and document["created_by"] == document["updated_by"] == "admin" and document["schema_version"] == 1
    assert document["graded_values"]["report_status"] in ("Alerta", "Anormal") and document["graded_values"]["ai_recommendation"].startswith("Diagnóstico")
    assert document["client"] == "EMIN" and document["round_id"] == "r001" and document["sample_number"] == key.split("__")[1]
    master = store.read_master("r001")
    row = next(row for row in master["reports"] if row["report_key"] == key)
    assert row["status"] == "resolved" and row["updated_by"] == "admin" and master["resolved"] == 1 and master["pending"] == 3


def test_the_file_is_in_s3_before_the_disk_and_a_failure_stores_nothing(world):
    _create()
    keys = _keys("r001")
    s3 = FakeS3(local_root=world / "ai_evaluations")
    assert _evaluate("r001", keys[0], mode="s3", s3_client=s3).synced
    evaluation_key = f"MultiTechnique Alerts/ai_evaluations/oil/rounds/r001/evaluations/{keys[0]}.json"
    assert evaluation_key in s3.objects and s3.disk_existed_at_put[0] is False

    down = FakeS3(fail_all=True)
    outcome = _evaluate("r001", keys[1], mode="s3", s3_client=down)
    assert outcome.status == "error" and outcome.error == "s3" and not outcome.ok
    assert store.read_evaluation("r001", keys[1]) is None                       # nothing local, nothing resolved
    assert not (world / "ai_evaluations" / "oil" / "rounds" / "r001" / "evaluations" / f"{keys[1]}.json").exists()
    assert {row["report_key"] for row in store.load_master("r001")["reports"] if row["status"] == "resolved"} == {keys[0]}


def test_incomplete_input_is_never_stored():
    _create()
    key = _keys("r001")[0]
    cases = [dict(grade=None), dict(grade=0), dict(grade=8), dict(grade=True), dict(text="   "), dict(condition=None), dict(anomaly=None), dict(tracking="maybe")]
    for case in cases:
        outcome = _evaluate("r001", key, **case)
        assert outcome.status == "invalid", case
    assert store.read_evaluation("r001", key) is None and store.load_master("r001")["resolved"] == 0
    assert _evaluate("r001", "emin__does-not-exist").status == "invalid"


def test_missing_anomaly_type_and_tracking_state_are_not_asked_and_stored_as_null(world):
    frame = _frame()
    frame.loc[frame["report_status"] != "Normal", "anomalyType"] = None
    frame.loc[frame["report_status"] != "Normal", "trackingState"] = ""
    _create(frames={"EMIN": frame})
    key = _keys("r001")[0]
    outcome = _evaluate("r001", key, anomaly=None, tracking=None)
    assert outcome.ok and outcome.evaluation["anomaly_type"] is None and outcome.evaluation["tracking_state"] is None
    forced = _evaluate("r001", _keys("r001")[1], anomaly="bad", tracking="good")          # a browser sending a value anyway
    assert forced.ok and forced.evaluation["anomaly_type"] is None and forced.evaluation["tracking_state"] is None
    summary = view.summarize(store.load_evaluations("r001"), store.read_examples_meta("r001"))
    assert summary["anomaly"]["applicable"] == 0 and summary["anomaly"]["pct"] is None and summary["condition"]["applicable"] == 2


def test_one_report_one_grade_the_second_save_is_rejected_and_their_grade_is_returned():
    _create()
    key = _keys("r001")[0]
    opened_by_both = 0
    first = _evaluate("r001", key, user="ana", grade=6, base=opened_by_both)
    second = _evaluate("r001", key, user="luis", grade=2, base=opened_by_both)
    assert first.ok and second.status == "conflict"
    assert second.evaluation["ai_comment_grade"] == 6 and second.evaluation["updated_by"] == "ana"
    assert store.read_evaluation("r001", key)["ai_comment_grade"] == 6
    # Having seen their grade, anyone may edit it; the last editor is recorded and the first is kept as the creator.
    third = _evaluate("r001", key, user="luis", grade=3, base=1)
    assert third.ok and third.evaluation["revision"] == 2 and third.evaluation["created_by"] == "ana" and third.evaluation["updated_by"] == "luis"


def test_a_double_click_by_the_same_user_is_not_a_conflict():
    _create()
    key = _keys("r001")[0]
    assert _evaluate("r001", key, user="ana").ok
    again = _evaluate("r001", key, user="ana")
    assert again.ok and again.duplicate and store.read_evaluation("r001", key)["revision"] == 1


def test_two_admins_saving_different_reports_at_once_lose_nothing(world):
    _create(frames={"EMIN": _frame(normal=14, alerts=8)})
    keys = _keys("r001")
    assert len(keys) == 8
    barrier, outcomes = threading.Barrier(len(keys)), {}

    def work(index, key):
        barrier.wait()
        outcomes[key] = _evaluate("r001", key, user=f"admin{index % 2}", grade=1 + index % 7)

    threads = [threading.Thread(target=work, args=(index, key)) for index, key in enumerate(keys)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert all(outcome.ok for outcome in outcomes.values())
    master = store.read_master("r001")
    assert master["resolved"] == len(keys) and {row["status"] for row in master["reports"]} == {"resolved"}     # none left "pending"
    assert len(list((world / "ai_evaluations" / "oil" / "rounds" / "r001" / "evaluations").glob("*.json"))) == len(keys)


def test_simultaneous_saves_of_the_same_report_let_exactly_one_win():
    _create()
    key = _keys("r001")[0]
    barrier, outcomes = threading.Barrier(4), []

    def work(index):
        barrier.wait()
        outcomes.append(_evaluate("r001", key, user=f"u{index}", grade=1 + index, base=0))

    threads = [threading.Thread(target=work, args=(index,)) for index in range(4)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    assert sorted(outcome.status for outcome in outcomes) == ["conflict"] * 3 + ["saved"]
    assert store.read_evaluation("r001", key)["revision"] == 1


# --------------------------------------------------------------------------- the master is derived


def test_deleting_the_master_and_rebuilding_gives_the_same_pending_and_resolved(world):
    _create()
    keys = _keys("r001")
    assert _evaluate("r001", keys[0]).ok and _evaluate("r001", keys[2], user="ana").ok

    def statuses(master):
        return {row["report_key"]: (row["status"], row["updated_by"]) for row in master["reports"]}

    before = statuses(store.read_master("r001"))
    (world / "ai_evaluations" / "oil" / "rounds" / "r001" / "master.json").unlink()
    store.reset_memory()
    rebuilt = store.rebuild_master("r001", mode="local")
    assert statuses(rebuilt) == before == statuses(store.read_master("r001"))
    assert rebuilt["resolved"] == 2 and rebuilt["total"] == 4


def test_a_master_that_fell_behind_is_rebuilt_from_the_evaluation_files(world, monkeypatch):
    _create()
    keys = _keys("r001")
    s3 = FakeS3(fail_keys=("master.json",))        # the evaluation is accepted, the master update is not
    assert _evaluate("r001", keys[0], mode="s3", s3_client=s3).synced
    assert store.read_master("r001")["resolved"] == 0                    # the stored master is stale...
    monkeypatch.setattr(store, "storage_mode", lambda: "local")
    healed = store.load_master("r001", mode="local")
    assert healed["resolved"] == 1 and {row["report_key"] for row in healed["reports"] if row["status"] == "resolved"} == {keys[0]}


# --------------------------------------------------------------------------- the screens' numbers


def test_values_table_shows_limits_estado_and_the_lower_limits_where_they_exist():
    _create()
    example = store.read_example("r001", _keys("r001")[0])
    tables = {table.group: table for table in view.table_groups(example, GROUPS)}
    hierro = tables["Desgaste"].rows[0]
    assert hierro.has_limits and hierro.marginal == (None, 60.0) and hierro.condenatorio == (None, 100.0)
    assert hierro.estado == view.estado_of(hierro.value, {"LSM": 60.0, "LSC": 100.0, "LIC": None, "LIM": None})
    viscocidad = tables["Fisico Quimico"].rows[0]
    assert viscocidad.marginal == (12.0, 16.0) and viscocidad.condenatorio == (10.0, 18.0) and viscocidad.estado == view.ESTADO_NORMAL
    assert tables["Contaminante"].without_limits == ["Silicio"]                  # shown without limits, and said so
    assert view.estado_of(130.0, {"LSM": 60.0, "LSC": 100.0}) == view.ESTADO_CONDENATORIO
    assert view.estado_of(70.0, {"LSM": 60.0, "LSC": 100.0}) == view.ESTADO_MARGINAL
    assert view.estado_of(11.0, {"LIC": 10.0, "LIM": 12.0, "LSM": 16.0, "LSC": 18.0}) == view.ESTADO_MARGINAL_LOW


def test_the_trend_chart_stops_at_the_sample_date_and_carries_the_limits():
    _create()
    example = store.read_example("r001", _keys("r001")[-1])                       # the oldest evaluated report
    series = view.chart_series(example, "Hierro")
    assert series["dates"][-1] == pd.Timestamp(example["sample_date"]).strftime("%Y-%m-%d")
    assert max(series["dates"]) <= series["window"]["end"] and series["band"]["LSC"] == 100.0
    figure = tab.trend_figure(example, "Hierro")
    plotted = [x for trace in figure.data for x in trace.x]
    assert max(pd.Timestamp(value) for value in plotted) <= pd.Timestamp(example["sample_date"])


def test_list_order_filters_and_next_pending():
    _create(frames={"EMIN": _frame(normal=14, alerts=8)})
    reports = store.read_master("r001")["reports"]
    pending = view.filter_master(reports, status="pending")
    assert [row["sample_date"] for row in pending] == sorted((row["sample_date"] for row in pending), reverse=True)     # newest first
    assert view.filter_master(reports, status="pending", machine="bulldozer") == []
    assert len(view.filter_master(reports, status="pending", client="EMIN", machine="camion", component="motor")) == 8
    keys = [row["report_key"] for row in pending]
    assert view.next_pending_key(keys, keys[1]) == keys[2] and view.next_pending_key(keys, keys[-1]) == keys[0]
    assert view.next_pending_key([keys[0]], keys[0]) is None and view.next_pending_key([], None) is None


def test_summary_matches_the_evaluation_files_under_any_filter():
    _create(frames={"EMIN": _frame(normal=14, alerts=8)})
    keys = _keys("r001")
    grades = [7, 5, 5, 3, 1]
    for index, grade in enumerate(grades):
        assert _evaluate("r001", keys[index], user="ana" if index % 2 else "luis", grade=grade,
                         condition="good" if index < 4 else "bad", anomaly="bad" if index == 0 else "good", tracking="good").ok
    evaluations, meta = store.load_evaluations("r001"), store.read_examples_meta("r001")
    everyone = view.summarize(evaluations, meta)
    assert everyone["total"] == 8 and everyone["evaluated"] == 5 and everyone["mean_grade"] == pytest.approx(sum(grades) / 5)
    assert everyone["distribution"] == {1: 1, 2: 0, 3: 1, 4: 0, 5: 2, 6: 0, 7: 1}
    assert everyone["condition"] == {"good": 4, "applicable": 5, "pct": 80.0} and everyone["anomaly"]["good"] == 4 and everyone["tracking"]["pct"] == 100.0
    assert everyone["groups"][0]["group"] == "camion" and everyone["groups"][0]["n"] == 5
    only_ana = view.summarize(evaluations, meta, view.Filters(evaluator="ana"), group_by="evaluator")
    assert only_ana["evaluated"] == 2 and only_ana["total"] == 8 and [g["group"] for g in only_ana["groups"]] == ["ana"]
    by_date = view.summarize(evaluations, meta, view.Filters(date_to="2025-01-01"))
    assert by_date["evaluated"] == 0 and by_date["mean_grade"] is None and by_date["groups"] == []
    for group_by in view.GROUP_BY:
        assert sum(item["n"] for item in view.summarize(evaluations, meta, group_by=group_by)["groups"]) == 5


# --------------------------------------------------------------------------- access (spec §1)


def test_the_role_decision_is_one_function_and_the_nav_section_is_last():
    assert access.role_allows("admin") and not access.role_allows("client") and not access.role_allows(None)
    admin_nav = layout.build_navigation_items("EMIN", ADMIN)
    assert [section["section"] for section in admin_nav][-2:] == ["admin", "evaluation"]
    section = admin_nav[-1]
    assert [item["id"] for item in section["subsections"]] == ["evaluation-oil"] and NAV_PATHS["evaluation-oil"] == "/evaluation/oil"
    client_nav = layout.build_navigation_items("EMIN", {"username": "emin_user", "role": "client", "clients": ["EMIN"]})
    assert "evaluation" not in [section["section"] for section in client_nav]
    assert nav_id_for_pathname("/evaluation/oil") == "evaluation-oil"


class _Recorder:
    def __init__(self):
        self.function = None

    def callback(self, *args, **kwargs):
        def decorate(function):
            self.function = function
            return function
        return decorate


def _guard(app, user, path="/evaluation/oil"):
    recorder = _Recorder()
    access_control.register_access_control_callbacks(recorder)
    context = _login(app, user)
    try:
        return recorder.function(path, {"username": user, "role": "admin", "clients": ["EMIN"]}, "EMIN")   # the browser CLAIMS admin
    finally:
        context.pop()


def test_the_route_guard_lets_an_admin_in_and_sends_anyone_else_away(app):
    with pytest.raises(PreventUpdate):
        _guard(app, "admin")
    assert "evaluation" not in str(_guard(app, "emin_user"))                  # a non-admin is redirected even if the browser says admin
    assert "evaluation" not in str(_guard(app, "emin_user", "/evaluation/oil/"))
    assert "evaluation" not in str(_guard(app, "cda_user", "/evaluation"))


def test_every_callback_refuses_a_non_admin_on_the_server(app):
    _create()
    context = _login(app, "emin_user")
    try:
        client_claiming_admin = {"username": "emin_user", "role": "admin"}
        key = _keys("r001")[0]
        calls = [
            lambda: cb.compute_list("pending", "__all__", "__all__", "__all__", 0, client_claiming_admin),
            lambda: cb.render_list({"keys": [key], "view": "pending"}, key, client_claiming_admin),
            lambda: cb.render_detail(key, None, client_claiming_admin),
            lambda: cb.render_charts(key, "Desgaste", client_claiming_admin),
            lambda: cb.filter_options("__all__", "__all__", 0, client_claiming_admin),
            lambda: cb.render_summary("__all__", "__all__", "__all__", "__all__", None, None, "machine", "summary", 0, client_claiming_admin),
        ]
        for call in calls:
            with pytest.raises(PreventUpdate):
                call()
        with pytest.raises(PreventUpdate):
            cb.save(1, {"round_id": "r001", "key": key, "revision": 0, "anomaly": True, "tracking": True}, 5, "x", "good", "good", "good",
                    {"keys": [key], "view": "pending"}, 0, client_claiming_admin)
        assert store.read_evaluation("r001", key) is None
    finally:
        context.pop()
    assert access.can_evaluate({"username": "admin", "role": "admin"}) is False          # no session: the claim alone is nothing


# --------------------------------------------------------------------------- the callbacks, as Dash calls them


def _fire(function, prop_id, value, *args):
    context_value.set(AttributeDict(triggered_inputs=[{"prop_id": prop_id, "value": value}]))
    try:
        return function(*args)
    finally:
        context_value.set({})


def _flatten(node):
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _flatten(child)
    elif children is not None and not isinstance(children, (str, int, float)):
        yield from _flatten(children)


def _text(node) -> str:
    if isinstance(node, (list, tuple)):
        return " ".join(_text(item) for item in node)
    return " ".join(str(getattr(item, "children", item)) for item in _flatten(node) if isinstance(getattr(item, "children", item), (str, int, float)))


def test_the_panel_lists_pending_and_resolved_that_add_up_to_the_round(admin):
    _create(frames={"EMIN": _frame(normal=14, alerts=8)})
    keys = _keys("r001")
    assert _evaluate("r001", keys[0]).ok and _evaluate("r001", keys[3]).ok
    pending, options, progress = cb.compute_list("pending", "__all__", "__all__", "__all__", 1, admin)
    resolved, _, _ = cb.compute_list("resolved", "__all__", "__all__", "__all__", 1, admin)
    assert len(pending["keys"]) + len(resolved["keys"]) == 8 and set(resolved["keys"]) == {keys[0], keys[3]}
    assert "6" in options[0]["label"] and "2" in options[1]["label"] and "2 de 8 resueltos" in _text(progress)
    cards, caption = cb.render_list(resolved, keys[0], admin)
    assert "Nota 5" in _text(cards) and len(cards) == 2


def test_open_a_report_shows_its_data_and_prefills_a_resolved_one(admin):
    _create()
    key = _keys("r001")[0]
    head, center, grade, text, condition, anomaly, tracking, sys_c, sys_a, sys_t, anomaly_class, tracking_class, meta, label, notice = \
        _fire(cb.render_detail, f"{tab.IDS['selected']}.data", key, key, None, admin)
    assert "U1" in _text(head) and "informe" in _text(head) and "Diagnóstico: hierro alto" in _text(center) and "Valores de la muestra" in _text(center)
    assert (grade, text, condition, anomaly, tracking) == (None, "", None, None, None) and meta["revision"] == 0 and label == "Guardar y siguiente"
    assert sys_c in ("Alerta", "Anormal") and sys_a == "Desgaste de Componentes" and anomaly_class == "aie-form-block"
    assert _evaluate("r001", key, grade=4, text="Falta el plan de acción", condition="bad").ok
    again = _fire(cb.render_detail, f"{tab.IDS['selected']}.data", key, key, None, admin)
    assert again[2:7] == (4, "Falta el plan de acción", "bad", "good", "bad") and again[12]["revision"] == 1 and again[13] == "Actualizar evaluación"


def test_save_and_next_opens_the_next_pending_report_of_the_list(admin):
    _create(frames={"EMIN": _frame(normal=14, alerts=8)})
    listing = {"keys": view.filter_master(store.read_master("r001")["reports"], status="pending") and
               [row["report_key"] for row in view.filter_master(store.read_master("r001")["reports"], status="pending")], "view": "pending"}
    first, second = listing["keys"][0], listing["keys"][1]
    meta = {"round_id": "r001", "key": first, "revision": 0, "anomaly": True, "tracking": True}
    goto, refresh, reload, toast_open, toast, notice = cb.save(1, meta, 6, "Claro y útil", "good", "good", "good", listing, 3, admin)
    assert goto["key"] == second and refresh == 4 and toast_open and "guardada" in toast and notice is None
    assert store.read_evaluation("r001", first)["updated_by"] == "admin" and store.load_master("r001")["resolved"] == 1
    # Updating a resolved report stays on it and reloads the form (the new revision).
    again = cb.save(1, {**meta, "revision": 1}, 7, "Mejor aún", "good", "good", "good", {"keys": [first], "view": "resolved"}, 4, admin)
    assert again[0] is dash.no_update and again[2]["notice"]["kind"] == "updated" and store.read_evaluation("r001", first)["revision"] == 2


def test_a_failed_save_says_so_keeps_the_form_and_marks_nothing_resolved(admin, monkeypatch):
    _create()
    key = _keys("r001")[0]
    monkeypatch.setenv("AI_EVALUATION_SYNC_S3", "true")
    monkeypatch.setattr(store, "_default_s3_client", lambda region: FakeS3(fail_all=True))
    meta = {"round_id": "r001", "key": key, "revision": 0, "anomaly": True, "tracking": True}
    goto, refresh, reload, toast_open, toast, notice = cb.save(1, meta, 6, "Claro", "good", "good", "good", {"keys": [key], "view": "pending"}, 0, admin)
    assert "No se pudo guardar. Reintente." in _text(notice)
    assert goto is dash.no_update and refresh is dash.no_update and reload is dash.no_update       # the form is not reloaded: the input stays
    assert store.read_evaluation("r001", key) is None and store.read_master("r001")["resolved"] == 0
    assert "secret" not in _text(notice)


def test_a_conflicting_save_reloads_the_form_with_their_grade(admin):
    _create()
    key = _keys("r001")[0]
    assert _evaluate("r001", key, user="ana", grade=2, text="Genérico").ok
    meta = {"round_id": "r001", "key": key, "revision": 0, "anomaly": True, "tracking": True}
    goto, refresh, reload, toast_open, toast, notice = cb.save(1, meta, 7, "Excelente", "good", "good", "good", {"keys": [key], "view": "pending"}, 0, admin)
    assert reload["notice"]["kind"] == "conflict" and toast_open is False
    shown = _fire(cb.render_detail, f"{tab.IDS['reload']}.data", reload, key, reload, admin)
    assert shown[2] == 2 and "ana" in _text(shown[14]) and shown[12]["revision"] == 1
    assert store.read_evaluation("r001", key)["ai_comment_grade"] == 2


def test_navigation_between_reports_without_saving(admin):
    _create(frames={"EMIN": _frame(normal=14, alerts=8)})
    keys = [row["report_key"] for row in view.filter_master(store.read_master("r001")["reports"], status="pending")]
    listing = {"keys": keys, "view": "pending"}
    assert _fire(cb.navigate, f"{tab.IDS['nav_next']}.n_clicks", 1, [], 1, 0, None, listing, keys[0], admin) == keys[1]
    assert _fire(cb.navigate, f"{tab.IDS['nav_prev']}.n_clicks", 1, [], 0, 1, None, listing, keys[1], admin) == keys[0]
    assert _fire(cb.navigate, f"{tab.IDS['list']}.data", listing, [], 0, 0, None, listing, "gone", admin) == keys[0]
    assert _fire(cb.navigate, f"{tab.IDS['list']}.data", {"keys": [], "view": "pending"}, [], 0, 0, None, {"keys": [], "view": "pending"}, keys[0], admin) is None
    count, prev_disabled, next_disabled = cb.nav_state(keys[0], listing)
    assert "1 de 8" in count and prev_disabled and not next_disabled


def test_the_summary_callback_reads_the_evaluation_files(admin):
    _create(frames={"EMIN": _frame(normal=14, alerts=8)})
    keys = _keys("r001")
    for index, grade in enumerate([7, 5, 3]):
        assert _evaluate("r001", keys[index], grade=grade).ok
    kpis, figure, means_title, means, table_title, table = cb.render_summary("__all__", "__all__", "__all__", "__all__", None, None, "machine_component", "summary", 0, admin)
    assert "3" in _text(kpis[0]) and "de 8" in _text(kpis[0]) and "5,0" in _text(kpis[1])
    assert list(figure.data[0].y) == [0, 0, 1, 0, 1, 0, 1] and "máquina y componente" in means_title and "camion · motor" in _text(table)
    with pytest.raises(PreventUpdate):
        cb.render_summary("__all__", "__all__", "__all__", "__all__", None, None, "machine", "panel", 0, admin)


def test_the_page_layout_names_the_round_and_the_local_mode():
    _create()
    page = tab.create_layout(store.active_round(), "local")
    text = _text(page)
    assert "modo local" in text.lower() and "Panel de evaluación" in text and "Resumen" in text
    assert "Todavía no hay una ronda" in _text(tab.create_layout(None, "local"))
    assert "no es solo" not in _text(tab.not_allowed_layout()) and "administradores" in _text(tab.not_allowed_layout())


def test_number_text_keeps_the_zeros_of_whole_numbers():
    from src.data.ai_evaluation_view import number_text
    assert number_text(100.0, 0) == "100" and number_text(3120.0, 0) == "3120" and number_text(0.0, 0) == "0"
    assert number_text(12.5, 2) == "12,5" and number_text(3120.0, 2) == "3120" and number_text(5.0, 1, fixed=True) == "5,0"


# --------------------------------------------------------------------------- round v1: five components (addendum)


SELECTION = rounds.parse_selection({"min_samples": 20, "components": {
    "motor": {"EMIN": ["motor"], "ENEX": ["Motor  Diesel"]},
    "transmision": {"EMIN": ["transmision"], "ENEX": ["transmision"]},
}})


def _component_frames():
    """ENEX: an accented 'Transmisión' (21 samples, 3 alerts), a swing transmission whose normalized name is 'transmision' (22, alerts),
    a diesel engine (22, alerts), a hydraulic system (22, alerts) and a transmission split over two spellings (12 + 10)."""
    rows = []

    def add(component, normalized, count, alerts, machine="shovel", unit="U1", start=0):
        for index in range(count):
            number = 10_000 + len(rows)
            status = "Alerta" if index >= count - alerts else "Normal"
            rows.append({
                "client": "ENEX", "sampleNumber": str(number), "sampleDate": pd.Timestamp("2025-01-10") + pd.DateOffset(months=index),
                "unitId": unit, "machineName": machine, "componentName": component, "componentNameNormalized": normalized,
                "oilMeter": 300.0, "componentHours": None, "oilHourRange": "ALL", "report_status": status,
                "anomalyType": "Desgaste" if alerts else "Normal", "trackingState": "Seguimiento" if status != "Normal" else "Normal",
                "ai_recommendation": "Diagnóstico: revisar." if status != "Normal" else None,
                "Hierro": 20.0 + index, "Silicio": 10.0, "Calcio": 3000.0, "Viscocidad": 14.0,
            })

    add("Transmisión ", "transmision", 21, 3, unit="U1")
    add("transmision swing derecha", "transmision", 22, 4, unit="U2")
    add("motor diesel", "motor diesel", 22, 4, unit="U3")
    add("sistema hidraulico", "hidraulico", 22, 4, unit="U4")
    add("TRANSMISIÓN", "transmision", 12, 2, machine="truck", unit="U5")
    add("transmision", "transmision", 10, 2, machine="truck", unit="U6")
    return {"ENEX": pd.DataFrame(rows)}


def test_names_match_ignoring_case_accents_and_spaces_and_only_the_listed_components_are_graded():
    assert SELECTION.component_of("ENEX", "  MOTOR   diésel ") == "motor"
    assert SELECTION.component_of("ENEX", "Transmisión") == "transmision"
    assert SELECTION.component_of("ENEX", "transmision swing derecha") is None        # not clearly the transmission: left out, not guessed
    assert SELECTION.component_of("EMIN", "motor diesel") is None                      # the lists are per client
    eligible = rounds.eligible_reports(_component_frames()["ENEX"], selection=SELECTION, client="ENEX")
    assert set(eligible["componentName"].map(rounds.fold)) == {"transmision", "motor diesel"}
    assert len(eligible) == 3 + 4 + 2 + 2


def test_the_sample_count_and_the_component_filter_read_the_same_column_componentName():
    frame = _component_frames()["ENEX"]
    # 'TRANSMISIÓN' (12) and 'transmision' (10) of one machine are one pair of 22 samples: both are graded, neither would be alone.
    truck = rounds.eligible_reports(frame, selection=SELECTION, client="ENEX")
    assert set(truck[truck["machineName"] == "truck"]["unitId"]) == {"U5", "U6"}
    # componentNameNormalized says 'transmision' for the swing transmission, but it is not used: that pair stays out.
    assert "U2" not in set(truck["unitId"])


def test_a_report_says_why_it_is_left_out():
    frame = _component_frames()["ENEX"]
    frame.loc[frame.index[19], "ai_recommendation"] = " "          # an alert of the first pair without a comment
    reasons = rounds.selection_reasons(frame, 20, selection=SELECTION, client="ENEX")
    assert reasons.iloc[0] == rounds.REASON_STATUS                    # a Normal sample
    assert reasons.iloc[19] == rounds.REASON_COMMENT
    assert set(reasons[frame["unitId"] == "U2"]) == {rounds.REASON_STATUS, rounds.REASON_COMPONENT}
    short = frame.assign(componentName="motor diesel", machineName="small").iloc[6:21]       # 15 samples, the last 3 of them alerts
    assert rounds.REASON_SAMPLES in set(rounds.selection_reasons(short, 20, selection=SELECTION, client="ENEX"))


def test_round_v1_has_the_name_the_list_and_x_and_a_master_with_one_pending_row_per_report(world):
    document = _create(frames=_component_frames(), round_id="v1", selection=SELECTION)
    root = world / "ai_evaluations" / "oil"
    assert document["round_id"] == "v1" and document["number"] == 1
    for name in ("round.json", "examples.parquet", "master.json"):
        assert (root / "rounds" / "v1" / name).is_file()
    assert json.loads((root / "active_round.json").read_text())["round_id"] == "v1"
    recorded = json.loads((root / "rounds" / "v1" / "round.json").read_text())
    assert recorded["min_samples"] == 20 and recorded["component_selection"]["components"]["motor"]["ENEX"] == ["motor diesel"]
    master = store.read_master("v1")
    assert master["total"] == len(master["reports"]) == document["examples"] == recorded["selection_summary"]["eligible_total"]["ENEX"] == 11
    assert {row["status"] for row in master["reports"]} == {"pending"}
    assert not list((root / "rounds" / "v1" / "evaluations").glob("*")) if (root / "rounds" / "v1" / "evaluations").exists() else True
    assert store.active_round()["round_id"] == "v1" and store.list_rounds()[0]["round_id"] == "v1"
    text = rounds.format_summary(document, mode="local")
    assert "ENEX: 11" in text and "Total: 11" in text and "transmision swing derecha: 4" in text and "sistema hidraulico: 4" in text


def test_the_component_filter_lists_only_components_of_the_round(world):
    _create(frames=_component_frames(), round_id="v1", selection=SELECTION)
    reports = store.read_master("v1")["reports"]
    options = view.filter_options(reports)
    assert [rounds.fold(name) for name in options["components"]] == ["motor diesel", "transmision"]       # one entry per component
    assert not {"sistema hidraulico", "transmision swing derecha"} & {rounds.fold(name) for name in options["components"]}
    # choosing it keeps every spelling of it: "Transmisión " and "TRANSMISIÓN" and "transmision" are one component
    chosen = view.filter_master(reports, status="pending", component=options["components"][1])
    assert len(chosen) == 3 + 2 + 2 and len(view.filter_master(reports, status="pending", component="motor diesel")) == 4


def test_running_it_again_changes_nothing_and_never_overwrites_a_saved_grade(world):
    _create(frames=_component_frames(), round_id="v1", selection=SELECTION)
    key = _keys("v1")[0]
    assert _evaluate("v1", key).ok
    root = world / "ai_evaluations" / "oil"
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file() and ".locks" not in path.parts}
    with pytest.raises(store.RoundError, match="already exists"):
        _create(frames=_component_frames(), round_id="v1", selection=SELECTION)
    after = {path: path.read_bytes() for path in root.rglob("*") if path.is_file() and ".locks" not in path.parts}
    assert before == after
    s3 = FakeS3()
    with pytest.raises(store.RoundError):
        _create(mode="s3", s3=s3, frames=_component_frames(), round_id="v1", selection=SELECTION)
    assert not s3.objects                                                  # the bucket was not written


def test_a_round_in_s3_is_never_overwritten_either(world):
    s3 = FakeS3()
    _create(mode="s3", s3=s3, frames=_component_frames(), round_id="v1", selection=SELECTION)
    objects = dict(s3.objects)
    for path in (world / "ai_evaluations").rglob("*"):                      # a machine that has no local copy yet
        if path.is_file():
            path.unlink()
    with pytest.raises(store.RoundError, match="already exists"):
        _create(mode="s3", s3=s3, frames=_component_frames(), round_id="v1", selection=SELECTION)
    assert s3.objects == objects and not any((world / "ai_evaluations").rglob("*.json"))


def test_every_file_is_in_s3_before_the_disk_and_is_checked(world):
    s3 = FakeS3(local_root=world / "ai_evaluations")
    _create(mode="s3", s3=s3, frames=_component_frames(), round_id="v1", selection=SELECTION)
    names = [key.split("ai_evaluations/")[1] for key in s3.order]
    assert names[:3] == ["oil/rounds/v1/examples.parquet", "oil/rounds/v1/master.json", "oil/rounds/v1/round.json"]
    assert names[3] == "oil/active_round.json" and len(names) == 4 and not any(s3.disk_existed_at_put)
    assert all(key.startswith("MultiTechnique Alerts/ai_evaluations/oil/") for key in s3.order)


def test_an_object_that_is_not_in_s3_after_the_upload_stops_the_run_before_the_disk_and_the_pointer(world):
    class Vanishing(FakeS3):
        def put_object(self, Bucket, Key, Body, **extra):
            super().put_object(Bucket, Key, Body, **extra)
            if Key.endswith("master.json"):
                self.hidden.add(Key)

    s3 = Vanishing()
    with pytest.raises(store.StoreError):
        _create(mode="s3", s3=s3, frames=_component_frames(), round_id="v1", selection=SELECTION)
    assert not any(key.endswith("active_round.json") for key in s3.objects)
    assert not list((world / "ai_evaluations").rglob("*.json")) and not list((world / "ai_evaluations").rglob("*.parquet"))


def test_without_the_s3_setting_nothing_is_written_to_the_bucket(world):
    class Forbidden:
        def __getattr__(self, name):
            raise AssertionError(f"S3 was used: {name}")

    _create(mode="local", s3=Forbidden(), frames=_component_frames(), round_id="v1", selection=SELECTION)
    assert store.read_master("v1")["total"] == 11
    before = list((world / "ai_evaluations").rglob("*"))
    rounds.create_round(clients=("ENEX",), mode="s3", s3_client=Forbidden(), dry_run=True, round_id="v9", selection=SELECTION,
                        frame_loader=lambda c: _component_frames()[c], limits_loader=lambda c: {}, groups_loader=lambda: dict(GROUPS))
    assert list((world / "ai_evaluations").rglob("*")) == before            # a dry run writes nothing and does not look at S3


def test_the_shipped_config_lists_five_components_and_x(world):
    selection = rounds.load_selection()
    assert selection.min_samples == 20 and set(selection.components) == {"motor", "transmision", "convertidor", "diferencial", "mandos_finales"}
    assert selection.component_of("EMIN", "mando final derecho") == "mandos_finales"
    assert selection.component_of("ENEX", "Transmisión") == "transmision"
    assert selection.component_of("ENEX", "transmision swing derecha") is None
    assert selection.component_of("ENEX", "motor diesel delantero") is None and selection.component_of("EMIN", "caja cambio") is None


def test_a_name_under_two_components_in_the_config_is_refused():
    with pytest.raises(store.RoundError, match="both"):
        rounds.parse_selection({"components": {"a": {"EMIN": ["Motor"]}, "b": {"EMIN": ["motor"]}}})
    with pytest.raises(store.RoundError):
        rounds.parse_selection({"min_samples": 20, "components": {}})


def test_round_ids_v1_and_r001_are_valid_and_others_are_not():
    assert store.check_round_id("v1") == "v1" and store.round_number("v2") == 2 and store.round_number("r003") == 3
    for bad in ("v", "x1", "../v1", "v1/../r001", ""):
        with pytest.raises(store.RoundError):
            store.check_round_id(bad)


# --------------------------------------------------------------------------- same data as the oil report (addendum)


def _example_with_groups():
    return {
        "values": {"Hierro": 0.0, "Plata": 0.0, "Boro": 185.0, "Viscocidad": 14.06, "Oxidación": 0.09},
        "previous": {"date": "2026-03-22", "values": {"Hierro": 7.0, "Boro": 147.0, "Viscocidad": 14.83}},
        "limits": {"found": True, "failed": None, "missing": ["Plata"], "essays": {
            "Hierro": {"LIC": None, "LIM": None, "LSM": 13.0, "LSC": 15.0},
            "Boro": {"LIC": None, "LIM": None, "LSM": 179.0, "LSC": 192.0},
            "Viscocidad": {"LIC": 12.0, "LIM": 13.0, "LSM": 16.0, "LSC": 17.0},
            "Oxidación": {"LIC": None, "LIM": None, "LSM": 4.0, "LSC": 5.0}}},
        "history": {"window": {"start": "2025-12-03", "end": "2026-10-14"}, "samples": [
            {"date": "2025-12-03", "values": {"Hierro": 5.0, "Viscocidad": 15.15}},
            {"date": "2026-10-14", "values": {"Hierro": 0.0, "Boro": 185.0, "Viscocidad": 14.06, "Oxidación": 0.09}}]},
    }


REPORT_GROUPS = {"Hierro": "Desgaste", "Plata": "Desgaste", "Boro": "Aditivo", "Silicio": "Contaminante", "Viscocidad": "Fisico Quimico",
                 "Oxidación": "Conteo"}


def test_the_values_table_has_a_block_per_group_with_the_rows_of_the_oil_report():
    tables = view.table_groups(_example_with_groups(), REPORT_GROUPS)
    assert [table.group for table in tables] == ["Desgaste", "Aditivo", "Fisico Quimico", "Conteo"]      # the order of OIL_GROUP_ORDER
    wear = tables[0]
    assert [row.essay for row in wear.rows] == ["Hierro"] and wear.rows[0].value == 0.0 and wear.rows[0].previous == 7.0   # a 0 is a value
    assert wear.without_limits == ["Plata"]                                      # a value without a limit is not a row (the report omits it)
    additive = tables[1].rows[0]
    assert (additive.essay, additive.value, additive.estado, additive.lsm, additive.lsc) == ("Boro", 185.0, "marginal", 179.0, 192.0)
    assert tables[2].rows[0].marginal == (13.0, 16.0) and tables[3].rows[0].essay == "Oxidación"
    assert tab.num(wear.rows[0].value) == "0"


def test_a_group_with_values_only_for_essays_without_limits_is_a_note_not_an_empty_table():
    example = _example_with_groups()
    example["values"]["Silicio"] = 5.0
    tables = {table.group: table for table in view.table_groups(example, {**REPORT_GROUPS, "Cobre": "Desgaste", "Zinc": "Aditivo"})}
    assert "Contaminante" in tables and tables["Contaminante"].rows == [] and tables["Contaminante"].without_limits == ["Silicio"]
    html_text = str(tab.values_table(example, REPORT_GROUPS))
    assert "Silicio" in html_text and html_text.count("aie-table") == 4            # four tables (Contaminante is only a note)


def test_a_sample_whose_component_has_no_limits_still_lists_its_values():
    example = _example_with_groups()
    example["limits"] = {"found": False, "failed": "component", "essays": {}, "missing": list(example["values"])}
    rows = [row for table in view.table_groups(example, REPORT_GROUPS) for row in table.rows]
    assert {row.essay for row in rows} == {"Hierro", "Plata", "Boro", "Viscocidad", "Oxidación"} and all(row.estado is None for row in rows)


def test_the_trend_selector_lists_every_group_of_the_report_and_charts_its_history():
    example = _example_with_groups()
    assert view.chart_groups(example, REPORT_GROUPS) == ["Desgaste", "Aditivo", "Fisico Quimico", "Conteo"]
    assert [option["value"] for option in tab.trend_group_options(example, REPORT_GROUPS)] == ["Desgaste", "Aditivo", "Fisico Quimico", "Conteo"]
    assert view.chart_essays(example, REPORT_GROUPS, "Fisico Quimico") == ["Viscocidad"]
    assert [len(view.chart_series(example, essay)["dates"]) for essay in ("Hierro", "Viscocidad", "Boro")] == [2, 2, 1]
    assert not any("Sin datos" in str(card) for card in tab.trend_charts(example, REPORT_GROUPS, "Fisico Quimico"))
    nothing = {**example, "values": {}, "history": {"samples": []}}
    assert tab.trend_group_options(nothing, REPORT_GROUPS) == [] and "Sin datos de tendencia" in str(tab.trend_charts(nothing, REPORT_GROUPS, "Desgaste"))


def test_the_groups_of_a_round_come_from_the_workbook_and_the_command_fails_when_it_cannot_read_it(monkeypatch):
    import src.data.loaders as loaders

    def broken(path):
        raise ImportError("openpyxl is too old")

    monkeypatch.setattr(loaders, "load_essays_mapping", broken)
    with pytest.raises(store.RoundError, match="essay groups"):
        rounds.load_groups()
    only_wear = pd.DataFrame({"ElementNameSpanish": ["Hierro"], "GroupElement": ["Desgaste"]})
    monkeypatch.setattr(loaders, "load_essays_mapping", lambda path: only_wear)
    with pytest.raises(store.RoundError, match="Aditivo"):
        rounds.load_groups()
    both = pd.DataFrame({"ElementNameSpanish": ["Hierro", "Boro", "Silicio", "Viscocidad"],
                         "GroupElement": ["Desgaste", "Aditivo", "Contaminante", "Fisico Quimico"]})
    monkeypatch.setattr(loaders, "load_essays_mapping", lambda path: both)
    assert rounds.load_groups()["Boro"] == "Aditivo"


def test_a_round_without_grades_can_be_rebuilt_and_one_with_grades_cannot(world):
    first = _create(frames=_component_frames(), round_id="v1", selection=SELECTION)
    root = world / "ai_evaluations" / "oil"
    groups = dict(GROUPS, Plata="Desgaste")
    second = rounds.create_round(clients=("ENEX",), mode="local", round_id="v1", selection=SELECTION, rebuild=True, frame_loader=lambda c: _component_frames()[c],
                                 limits_loader=lambda c: {}, groups_loader=lambda: groups)
    assert second["rebuilt_at"] and second["essay_groups"]["Plata"] == "Desgaste" and "Plata" not in first["essay_groups"]
    assert json.loads((root / "rounds" / "v1" / "round.json").read_text())["essay_groups"]["Plata"] == "Desgaste"
    assert store.read_master("v1")["total"] == 11
    assert _evaluate("v1", _keys("v1")[0]).ok
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file() and ".locks" not in path.parts}
    with pytest.raises(store.RoundError, match="saved evaluations"):
        _create(frames=_component_frames(), round_id="v1", selection=SELECTION, rebuild=True)
    assert before == {path: path.read_bytes() for path in root.rglob("*") if path.is_file() and ".locks" not in path.parts}
    with pytest.raises(store.RoundError, match="already exists"):
        _create(frames=_component_frames(), round_id="v1", selection=SELECTION)               # without --rebuild nothing changes


def test_a_rebuild_goes_to_s3_first_and_stops_when_s3_already_has_a_grade(world):
    s3 = FakeS3(local_root=None)
    _create(mode="s3", s3=s3, frames=_component_frames(), round_id="v1", selection=SELECTION)
    s3.order.clear()
    _create(mode="s3", s3=s3, frames=_component_frames(), round_id="v1", selection=SELECTION, rebuild=True)
    names = [key.split("ai_evaluations/")[1] for key in s3.order]
    assert names == ["oil/rounds/v1/examples.parquet", "oil/rounds/v1/master.json", "oil/rounds/v1/round.json", "oil/active_round.json"]
    s3.objects["MultiTechnique Alerts/ai_evaluations/oil/rounds/v1/evaluations/enex__1.json"] = b"{}"      # a grade saved by another machine
    s3.order.clear()
    with pytest.raises(store.RoundError, match="saved evaluations"):
        _create(mode="s3", s3=s3, frames=_component_frames(), round_id="v1", selection=SELECTION, rebuild=True)
    assert not s3.order

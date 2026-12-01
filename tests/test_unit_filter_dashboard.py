"""The dashboard under the temporary unit filter: a client user sees only the approved units, everywhere.

Each test drives a real loader or view over data on disk (a temporary data root) as three viewers: a Capstone
user (filtered), an admin (the whole fleet) and a user of another client (untouched).
"""

from __future__ import annotations

import pandas as pd
import pytest
from flask import Flask, session as flask_session

from config.users import USERS
from src.data import loaders, unit_filter
from src.data.maintenance_fleet import rebuild_fleet_daily
from tests.alert_partition_support import install_alerts
from tests.conftest import CAPSTONE_APPROVED, CAPSTONE_CONFIG

ADMIN = next(n for n, u in USERS.items() if u.get("role") == "admin")
CLIENT_USER = "capstone_user"
OTHER_USER = "cda_user"

APPROVED = ["CA-90", "CA-82", "CA-88", "CA-50", "CA-53", "CA-81", "CA-83", "CA-86", "CA-45", "CA-32"]
HIDDEN = ["CA-31", "CA-93", "CA-89", "CA-30", "CA-65", "CA-84"]
EVERY_UNIT = APPROVED + HIDDEN


@pytest.fixture
def flask_app():
    app = Flask(__name__)
    app.secret_key = "test-secret-key-with-enough-entropy"
    return app


@pytest.fixture
def as_user(flask_app):
    """`with as_user("capstone_user"):` runs the block as a request of that signed-in user."""
    from contextlib import contextmanager

    @contextmanager
    def run(username):
        with flask_app.test_request_context():
            flask_session["dashboard_user"] = username
            yield

    return run


@pytest.fixture
def filtered(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    return unit_filter_config


def keys(units):
    return {unit_filter.unit_scope_key(u) for u in units}


def assert_only_approved(units):
    shown = keys(units)
    assert shown <= set(CAPSTONE_APPROVED), f"hidden units leaked: {sorted(shown - set(CAPSTONE_APPROVED))}"


# --------------------------------------------------------------------------- the data root


@pytest.fixture
def data_root(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    return tmp_path


def write_parquet(path, frame):
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path, index=False)
    return path


# --------------------------------------------------------------------------- alerts


def alert_frame():
    rows = []
    for index, unit in enumerate(EVERY_UNIT * 2):
        rows.append({
            "UnitId": unit, "sistema": "motor", "Timestamp": f"2026-07-{1 + index % 12:02d} 16:00:00",
            "Trigger_type": "Telemetria", "Trigger_Var": "imp_lb_psi", "componente": "engine",
            "subsistema": "admission", "FusionID": f"F-{index}", "mensaje_ia": "Diagnóstico: x",
            "mensaje_ia_eng": "Diagnosis: x", "has_telemetry": True, "has_tribology": False,
        })
    frame = pd.DataFrame(rows)
    frame["Timestamp"] = pd.to_datetime(frame["Timestamp"])
    return frame


@pytest.fixture
def alerts(monkeypatch, tmp_path):
    install_alerts(monkeypatch, tmp_path, alert_frame())


def test_alert_loaders_hide_hidden_units_from_a_client_user_only(alerts, filtered, as_user):
    with as_user(CLIENT_USER):
        assert_only_approved(loaders.load_alerts_for_scope("capstone")["UnitId"])
        assert_only_approved(loaders.load_alerts_since("capstone", "2026-01-01")["UnitId"])
        assert_only_approved(loaders.load_alert_index("capstone")["UnitId"])
        assert keys(loaders.load_alert_units("capstone")) == set(CAPSTONE_APPROVED)
        # the units requested explicitly: a hidden one gives nothing
        assert loaders.load_alerts_for_scope("capstone", units=["CA-31"]).empty
        assert not loaders.load_alerts_for_scope("capstone", units=["CA-31", "CA-90"]).empty
    with as_user(ADMIN):
        assert keys(loaders.load_alert_units("capstone")) == keys(EVERY_UNIT)
        assert keys(loaders.load_alerts_for_scope("capstone")["UnitId"]) == keys(EVERY_UNIT)
    with as_user(OTHER_USER):
        # Capstone's list narrows Capstone's DATA for every non-admin, so a user of another client who
        # tampers the client selector never gets the whole Capstone fleet either...
        assert len(loaders.load_alert_units("capstone")) == len(APPROVED)
        # ...and nothing in the config concerns the data of any other client.
        assert unit_filter.visible_keys("cda") is None


def test_an_alert_of_a_hidden_unit_cannot_be_opened_by_its_id(alerts, filtered, as_user):
    frame = loaders.load_alerts_for_scope("capstone")  # no viewer: the partitions as they are
    hidden_id = frame.loc[frame["UnitId"] == "CA-31", "FusionID"].iloc[0]
    visible_id = frame.loc[frame["UnitId"] == "CA-90", "FusionID"].iloc[0]
    with as_user(CLIENT_USER):
        assert loaders.load_alert_by_id("capstone", hidden_id).empty
        assert len(loaders.load_alert_by_id("capstone", visible_id)) == 1
    with as_user(ADMIN):
        assert len(loaders.load_alert_by_id("capstone", hidden_id)) == 1


def test_the_newest_alert_date_ignores_hidden_units_for_a_client_user(monkeypatch, tmp_path, filtered, as_user):
    frame = alert_frame()
    frame.loc[frame["UnitId"] == "CA-31", "Timestamp"] = pd.Timestamp("2026-07-30 10:00")
    install_alerts(monkeypatch, tmp_path, frame)
    with as_user(ADMIN):
        assert loaders.latest_alert_timestamp("capstone") == pd.Timestamp("2026-07-30 10:00")
    with as_user(CLIENT_USER):
        assert loaders.latest_alert_timestamp("capstone") < pd.Timestamp("2026-07-30")


def test_the_alert_filter_catalog_is_never_shared_between_scopes(alerts, filtered, as_user):
    """`_cached_alert_catalog` is cached per client: the admin's whole-fleet catalog must not reach a client user."""
    from dashboard.callbacks import alerts_callbacks

    alerts_callbacks._cached_alert_catalog.cache_clear()
    for who, expected in (
        (ADMIN, keys(EVERY_UNIT)), (CLIENT_USER, set(CAPSTONE_APPROVED)),
        (ADMIN, keys(EVERY_UNIT)), (CLIENT_USER, set(CAPSTONE_APPROVED)),
    ):
        with as_user(who):
            assert keys(alerts_callbacks._alert_catalog("capstone")["units"]) == expected, who


def test_the_alertas_page_counts_only_the_visible_units(alerts, filtered, as_user):
    from dashboard.callbacks import alerts_callbacks

    alerts_callbacks._cached_alert_catalog.cache_clear()
    caption = lambda: alerts_callbacks.update_general_tab("capstone", "2026-07-01", "2026-07-31", {})[5]  # noqa: E731
    with as_user(ADMIN):
        assert f"Mostrando {len(EVERY_UNIT) * 2} alertas de {len(EVERY_UNIT)} unidades" in caption()
    with as_user(CLIENT_USER):
        assert f"Mostrando {len(APPROVED) * 2} alertas de {len(APPROVED)} unidades" in caption()


# --------------------------------------------------------------------------- oil and the files read per client


def oil_frame():
    return pd.DataFrame({
        "unitId": EVERY_UNIT, "componentName": "Motor", "sampleDate": pd.Timestamp("2026-07-01"),
        "report_status": "Normal", "machineName": "camion",
    })


def test_oil_loaders_follow_the_filter(data_root, filtered, as_user):
    write_parquet(data_root / "oil" / "golden" / "capstone" / "classified.parquet", oil_frame())
    write_parquet(
        data_root / "oil" / "golden" / "capstone" / "machine_status.parquet",
        pd.DataFrame({"unit_id": EVERY_UNIT, "overall_status": "Normal"}),
    )
    write_parquet(
        data_root / "oil" / "golden" / "capstone" / "cleaned_component_hours.parquet",
        pd.DataFrame({"unitId": EVERY_UNIT, "componentName": "motor", "sampleDate": pd.Timestamp("2026-07-01"),
                      "componentHours": 100.0, "componentHours_cleaned": 100.0}),
    )
    hours_file = data_root / "oil" / "golden" / "capstone" / "cleaned_component_hours.parquet"
    with as_user(CLIENT_USER):
        assert_only_approved(loaders.load_oil_classified("capstone")["unitId"])
        assert_only_approved(loaders.load_machine_status_for_client("capstone")["unit_id"])
        # the loaders handed a path, not a client, learn the client from the golden folder
        assert_only_approved(loaders.load_component_hours(hours_file)["unitId"])
        assert_only_approved(loaders.get_latest_component_hours(hours_file)["unitId"])
    with as_user(ADMIN):
        assert len(loaders.load_oil_classified("capstone")) == len(EVERY_UNIT)
        assert len(loaders.load_machine_status_for_client("capstone")) == len(EVERY_UNIT)
        assert len(loaders.get_latest_component_hours(hours_file)) == len(EVERY_UNIT)
    with as_user(CLIENT_USER):  # the loader's own cache holds the whole file: an admin's read never poisoned it
        assert len(loaders.load_oil_classified("capstone")) == len(APPROVED)


def test_the_oil_cache_never_hands_the_whole_file_to_a_client_user(data_root, filtered, as_user):
    write_parquet(data_root / "oil" / "golden" / "capstone" / "classified.parquet", oil_frame())
    for who, expected in ((ADMIN, len(EVERY_UNIT)), (CLIENT_USER, len(APPROVED)), (ADMIN, len(EVERY_UNIT))):
        with as_user(who):
            assert len(loaders.load_oil_classified("capstone")) == expected


def test_data_freshness_per_unit_follows_the_filter(data_root, filtered, as_user):
    from dashboard.callbacks import data_freshness_callbacks as freshness

    path = data_root / "auxiliar" / "golden" / "capstone"
    path.mkdir(parents=True)
    pd.DataFrame({
        "Cliente": "capstone", "Unit_Id": EVERY_UNIT, "Data": "oil",
        "Ultima Fecha de Actualizacion": "2026-07-01 10:00:00",
    }).to_csv(path / "Data_Date_Last_Update.csv", index=False)
    with as_user(CLIENT_USER):
        assert_only_approved(freshness.load_data_freshness("capstone")["Unit_Id"])
    with as_user(ADMIN):
        assert len(freshness.load_data_freshness("capstone")) == len(EVERY_UNIT)


# --------------------------------------------------------------------------- maintenance (Mantenciones)


MAINT = "mantentions/golden/capstone/Maintance_Labeler_Views"


def write_maintenance(root):
    days = pd.date_range("2026-06-01", periods=5)
    daily = pd.DataFrame([
        {"source_system": "Capstone", "machine_id": f"id-{unit}", "machine_code": unit, "day": day,
         "year_month": "2026-06", "intervention_hours": 2.0, "intervention_hours_raw": 2.0, "dedup_hours_saved": 0.0,
         "calendar_hours_day": 24.0, "pct_day_intervened": 8.3, "n_intervals_touching_day": 1,
         "n_records_touching_day": 1, "n_records_started_on_day": 1, "n_records_without_duration": 0,
         "is_saturated_day": False, "touched_by_long_record": False}
        for unit in EVERY_UNIT for day in days
    ])
    write_parquet(root / MAINT / "query_7_intervention_hours_daily.parquet", daily)
    n = len(EVERY_UNIT)
    fleet = pd.DataFrame({
        "source_system": "Capstone", "day": days, "year_month": "2026-06",
        "n_machines_intervened": n, "n_machines_fleet": n, "n_machines_with_history": n,
        "intervention_hours": 2.0 * n, "intervention_hours_raw": 2.0 * n, "dedup_hours_saved": 0.0,
        "calendar_hours_fleet": 24.0 * n, "pct_fleet_unavailable_calendar": 2.0 * n / (24.0 * n) * 100,
        "avg_hours_per_intervened_machine": 2.0, "n_intervals_active": n, "n_records_started": n,
        "n_records_without_duration": 0, "n_saturated_machines": 0,
    })
    write_parquet(root / MAINT / "query_9_fleet_intervention_daily.parquet", fleet)
    status = pd.DataFrame({
        "source_system": "Capstone", "machine_id": [f"id-{u}" for u in EVERY_UNIT], "machine_code": EVERY_UNIT,
        "asset_type": "camion", "equipment_status": "OPERATIVO", "reference_date": pd.Timestamp("2026-06-05"),
    })
    write_parquet(root / MAINT / "query_10_equipment_status.parquet", status)
    actions = pd.DataFrame({
        "action_id": range(len(EVERY_UNIT)), "machine_code": EVERY_UNIT, "record_id": range(len(EVERY_UNIT)),
        "event_ts": pd.Timestamp("2026-06-02", tz="UTC"), "change_date": pd.Timestamp("2026-06-02", tz="UTC"),
    })
    write_parquet(root / MAINT / "query_3_actions_all_equipment.parquet", actions)


def test_maintenance_views_follow_the_filter(data_root, filtered, as_user):
    write_maintenance(data_root)
    with as_user(CLIENT_USER):
        assert_only_approved(loaders.load_maintenance_intervention_hours_daily("capstone")["machine_code"])
        assert_only_approved(loaders.load_maintenance_equipment_status("capstone")["machine_code"])
        assert_only_approved(loaders.load_maintenance_actions_all_equipment("capstone")["machine_code"])
    with as_user(ADMIN):
        assert len(loaders.load_maintenance_equipment_status("capstone")) == len(EVERY_UNIT)


def test_the_fleet_wide_maintenance_aggregate_is_rebuilt_from_the_visible_units(data_root, filtered, as_user):
    """Query 9 is summed over the whole fleet and has no unit column: it cannot be filtered, so it is rebuilt."""
    write_maintenance(data_root)
    n, shown = len(EVERY_UNIT), len(APPROVED)
    with as_user(ADMIN):
        fleet = loaders.load_maintenance_fleet_intervention_daily("capstone")
        assert fleet["intervention_hours"].tolist() == [2.0 * n] * 5
    with as_user(CLIENT_USER):
        fleet = loaders.load_maintenance_fleet_intervention_daily("capstone")
        assert len(fleet) == 5
        assert fleet["intervention_hours"].tolist() == [2.0 * shown] * 5          # hours: only visible units
        assert fleet["n_machines_intervened"].tolist() == [shown] * 5             # counts: only visible units
        assert fleet["n_machines_fleet"].unique().tolist() == [shown]
        assert fleet["calendar_hours_fleet"].unique().tolist() == [24.0 * shown]  # the denominator too
        assert fleet["pct_fleet_unavailable_calendar"].round(6).unique().tolist() == [round(2.0 / 24.0 * 100, 6)]


def test_the_rebuilt_aggregate_equals_the_source_one_when_nothing_is_hidden(data_root):
    """The rebuild is only trustworthy if, over the whole fleet, it reproduces query 9 exactly."""
    write_maintenance(data_root)
    source = loaders.load_maintenance_fleet_intervention_daily("capstone")
    hours = loaders.load_maintenance_intervention_hours_daily("capstone")
    rebuilt = rebuild_fleet_daily(source, hours, len(EVERY_UNIT))
    for column in source.columns:
        if column in ("source_system", "year_month"):
            continue
        assert pd.to_numeric(source[column]).tolist() == pytest.approx(pd.to_numeric(rebuilt[column]).tolist()), column


def test_the_maintenance_repository_is_never_shared_between_scopes(data_root, filtered, as_user):
    from src.data.maintenance_repository import get_repository

    write_maintenance(data_root)
    seen = {}
    for who in (ADMIN, CLIENT_USER, ADMIN, CLIENT_USER):
        with as_user(who):
            repo = get_repository(mode="parquet", client="capstone")
            roster = set(repo._get_parquet_data()["equipment_status"]["machine_code"])
            seen.setdefault(who, []).append(repo)
            assert roster == (set(EVERY_UNIT) if who == ADMIN else set(APPROVED)), who
    assert seen[ADMIN][0] is seen[ADMIN][1] and seen[CLIENT_USER][0] is seen[CLIENT_USER][1]
    assert seen[ADMIN][0] is not seen[CLIENT_USER][0]


# --------------------------------------------------------------------------- the General tab (golden fleet status)


@pytest.fixture
def fleet_overview_sources(monkeypatch):
    import src.data.fleet_status as fs
    from tests.test_fleet_overview import _patch_all_sources

    from tests.test_fleet_overview import _publish

    status = {unit: ("Anormal" if index % 3 == 0 else "Normal") for index, unit in enumerate(EVERY_UNIT)}
    _patch_all_sources(monkeypatch, enabled={"monitoring-oil": True}, oil=status, publish=False)
    _publish(["capstone"])
    fs._read_scoped.cache_clear()
    return status


def test_the_general_tab_lists_and_counts_only_the_visible_units(fleet_overview_sources, filtered, as_user):
    import dashboard.components.fleet_overview as fo
    from tests.test_fleet_overview import _all_rows, _band_titles

    with as_user(ADMIN):
        assert keys(_all_rows(fo.build_fleet_overview("capstone"))) == keys(EVERY_UNIT)
    with as_user(CLIENT_USER):
        result = fo.build_fleet_overview("capstone")
        assert_only_approved(_all_rows(result))
        assert keys(_all_rows(result)) == set(CAPSTONE_APPROVED)
        titles = " ".join(_band_titles(result))
        counted = sum(int(part.strip("()")) for part in titles.split() if part.startswith("("))
        assert counted == len(APPROVED)                                  # the band counters sum visible units only
        assert [u["unit"] for u in fo.get_ordered_units("capstone")] and keys(
            u["unit"] for u in fo.get_ordered_units("capstone")
        ) == set(CAPSTONE_APPROVED)
    with as_user(ADMIN):  # and the client user's read did not narrow the admin's
        assert keys(_all_rows(fo.build_fleet_overview("capstone"))) == keys(EVERY_UNIT)


def test_the_unit_detail_of_a_hidden_unit_is_not_found(fleet_overview_sources, filtered, as_user):
    from dashboard.components.unit_summary import build_unit_summary
    from src.data.fleet_status import source_units
    from tests.test_fleet_overview import _text

    with as_user(CLIENT_USER):
        hidden = _text(build_unit_summary("capstone", "CA-31"))
        shown = _text(build_unit_summary("capstone", "CA-90"))
        assert "CA-31" in hidden                                    # only the not-found notice that echoes the typed name
        assert "Oil" not in hidden and "Aceite" not in hidden       # none of the unit's sections are drawn
        assert "CA-90" in shown and shown != hidden
        assert source_units("capstone", "CA-31") == {}
        assert source_units("capstone", "CA-90") != {}
    with as_user(ADMIN):
        assert source_units("capstone", "CA-31") != {}              # an admin can still open any unit


# --------------------------------------------------------------------------- predictive


PREDICTIVE = "predictive/golden/capstone/motor"


def write_predictive(root):
    scores = pd.DataFrame([
        {"Unit": unit, "Fecha": pd.Timestamp("2026-07-01") + pd.Timedelta(days=day), "failure_mode": mode,
         "risk_value": float(day), "risk_level": "Normal"}
        for unit in EVERY_UNIT for day in range(3) for mode in ("ranking", "blowby_risk")
    ])
    write_parquet(root / PREDICTIVE / "risk_scores" / "year=2026" / "week=27" / "part-0.parquet", scores)
    summary = pd.DataFrame({"Unit": EVERY_UNIT, "Fecha": pd.Timestamp("2026-07-03"), "estado": "Normal",
                            "media_30d": 10.0})
    write_parquet(root / PREDICTIVE / "unit_status_summary" / "year=2026" / "week=27" / "part-0.parquet", summary)


def test_predictive_loaders_follow_the_filter_and_their_caches_are_scoped(data_root, filtered, as_user):
    from src.data import predictive_v2

    write_predictive(data_root)
    predictive_v2._risk_levels_cached.cache_clear()
    for who, expected in ((ADMIN, keys(EVERY_UNIT)), (CLIENT_USER, set(CAPSTONE_APPROVED)), (ADMIN, keys(EVERY_UNIT))):
        with as_user(who):
            assert keys(predictive_v2.load_risk_scores("capstone", "motor")["Unit"]) == expected
            assert keys(predictive_v2.load_unit_status_summary("capstone", "motor")["Unit"]) == expected
            assert keys(predictive_v2.load_risk_levels("capstone", "motor")["Unit"]) == expected


def test_the_predictive_overview_cache_is_scoped(data_root, filtered, as_user):
    from dashboard.tabs import tab_predictive_overview as overview
    from src.data import predictive_v2

    write_predictive(data_root)
    overview._load_component_data_cached.cache_clear()
    base = predictive_v2.risk_scores_base_path("capstone", "motor")
    for who, expected in ((ADMIN, keys(EVERY_UNIT)), (CLIENT_USER, set(CAPSTONE_APPROVED)), (ADMIN, keys(EVERY_UNIT))):
        with as_user(who):
            _df, latest, _prev = overview._load_component_data(base, "motor", "capstone")
            assert keys(latest["Unit"]) == expected, who


# --------------------------------------------------------------------------- the ERP avisos


def make_warning(warning_id, asset_id, status="pending"):
    from src.data.erp_schemas import Warning

    return Warning(
        warning_id=warning_id, client_id="capstone", asset_id=asset_id, source="alertas", system="motor",
        condition_label="alerta", severity="medium", title="t", description="d", recommended_action="a",
        status=status, erp_type="sap",
    )


@pytest.fixture
def warnings_store(data_root, monkeypatch):
    from config import settings as settings_module
    from src.data import erp_warning_store as store

    class _Settings:
        data_root = data_root  # noqa: F821 - bound below

        @staticmethod
        def get_erp_warning_path(client, state):
            return data_root / "warnings" / client / f"{state}.parquet"

    _Settings.data_root = data_root
    monkeypatch.setattr(store, "get_settings", lambda: _Settings)
    for warning_id, asset in (("W-HIDDEN", "CA-31"), ("W-SHOWN", "CA-90"), ("W-SHOWN-2", "CA-45")):
        store.write("capstone", "pending", make_warning(warning_id, asset))
    return store


def test_erp_warnings_of_hidden_units_are_not_listed_counted_or_found(warnings_store, filtered, as_user):
    store = warnings_store
    with as_user(CLIENT_USER):
        assert {w.warning_id for w in store.read_warnings("capstone", "pending")} == {"W-SHOWN", "W-SHOWN-2"}
        assert len(store.read_visible("capstone", "pending")) == 2                      # the sidebar badge
        assert store.find_by_id("capstone", "W-HIDDEN") is None
        assert store.find_by_id_any_client("W-HIDDEN") is None                          # what the buttons resolve
        assert store.find_by_id_any_client("W-SHOWN") is not None
        assert set(store.load_all_warnings("capstone")["asset_id"]) == {"CA-90", "CA-45"}
    with as_user(ADMIN):
        assert len(store.read_warnings("capstone", "pending")) == 3
        assert store.find_by_id("capstone", "W-HIDDEN") is not None


def test_a_client_users_approval_never_deletes_the_hidden_warnings_from_disk(warnings_store, filtered, as_user):
    """Writes read-modify-write the whole state file: they must start from the whole file, not the narrowed view."""
    store = warnings_store
    with as_user(CLIENT_USER):
        store.transition("capstone", "W-SHOWN", "pending", "rejected", operator_notes="no")
    with as_user(ADMIN):
        assert {w.warning_id for w in store.read_warnings("capstone", "pending")} == {"W-HIDDEN", "W-SHOWN-2"}
        assert {w.warning_id for w in store.read_warnings("capstone", "rejected")} == {"W-SHOWN"}


# --------------------------------------------------------------------------- reports of S3 and the Informe de falla


class FakeObject(dict):
    pass


class FakeS3:
    def __init__(self, keys_):
        self.keys = keys_

    def get_paginator(self, name):
        outer = self

        class Paginator:
            def paginate(self, Bucket, Prefix):
                yield {"Contents": [{"Key": Prefix + key, "Size": 10} for key in outer.keys]}

        return Paginator()


def test_the_report_listing_hides_the_reports_of_hidden_units(filtered, as_user):
    from src.data.report_store import ReportStore

    store = ReportStore("bucket", FakeS3([
        "2026-07-01/informe_predictivo_ca-31_20260701.pdf",
        "2026-07-01/informe_predictivo_ca-90_20260701.pdf",
        "2026-07-01/informe_predictivo_ca-45_transmision_20260701.pdf",
    ]), root="r")
    with as_user(CLIENT_USER):
        assert {e.unit for e in store.list_reports("capstone")} == {"CA-90", "CA-45"}
    with as_user(ADMIN):
        assert {e.unit for e in store.list_reports("capstone")} == {"CA-31", "CA-90", "CA-45"}


def test_a_hidden_unit_report_file_cannot_be_opened_by_typing_its_address(filtered, flask_app, monkeypatch):
    from dashboard import report_files

    opened = []

    class Store:
        def open_report(self, client, key):
            opened.append(key)
            return iter([b"%PDF"]), 4

    monkeypatch.setattr(report_files, "get_report_store", lambda: Store())
    monkeypatch.setattr(report_files, "reporting_available", lambda client: True)
    monkeypatch.setattr(report_files, "visible_systems", lambda client, technique: ["motor", "transmision"])
    for key, expected_status in (
        ("2026-07-01/informe_predictivo_ca-31_20260701.pdf", 404),
        ("2026-07-01/informe_predictivo_ca-90_20260701.pdf", 200),
    ):
        with flask_app.test_request_context(f"/reports/file?client=CAPSTONE&key={key}"):
            flask_session["dashboard_user"] = CLIENT_USER
            response = report_files.report_file_response("/")
            assert response.status_code == expected_status, key
    assert opened == ["2026-07-01/informe_predictivo_ca-90_20260701.pdf"]


def test_the_informe_de_falla_history_and_pdfs_of_hidden_units_are_not_served(
    data_root, filtered, as_user, monkeypatch
):
    import json

    from src.informe_falla import service

    monkeypatch.setattr(service, "output_dir", lambda: data_root / "informes")
    folder = data_root / "informes" / "capstone"
    folder.mkdir(parents=True)
    for report_id, unit in (("r-hidden", "CA-31"), ("r-shown", "CA-90"), ("r-unknown", None)):
        (folder / f"{report_id}.json").write_text(json.dumps({"resumen": {"unit": unit}}), encoding="utf-8")
        (folder / f"{report_id}.pdf").write_bytes(b"%PDF")
    with as_user(CLIENT_USER):
        assert [r["report_id"] for r in service.listar_informes("capstone")] == ["r-shown"]
        assert service.ruta_pdf("capstone", "r-hidden") is None
        assert service.ruta_pdf("capstone", "r-unknown") is None      # cannot tell whose it is: not served
        assert service.ruta_pdf("capstone", "r-shown") is not None
        assert service.validar_disponibilidad("capstone", "CA-31", "2026-07-01")["motivo"] == service.ERROR_UNIT
        with pytest.raises(service.InformeError):
            service.iniciar({"client": "capstone", "unit": "CA-31", "event_date": "2026-07-01"})
    with as_user(ADMIN):
        assert {r["report_id"] for r in service.listar_informes("capstone")} == {"r-hidden", "r-shown", "r-unknown"}
        assert service.ruta_pdf("capstone", "r-hidden") is not None


# --------------------------------------------------------------------------- hour meter, telemetry, direct links


def test_the_hour_meter_panel_data_follows_the_filter(data_root, filtered, as_user, monkeypatch):
    from src.data import hourmeter_reader

    frame = pd.DataFrame({
        "unitId": EVERY_UNIT, "componentName": "motor", "lastSampleDate": pd.Timestamp("2026-07-01"),
        "hoursSince": 10.0, "meterAsOfDate": pd.Timestamp("2026-07-02"),
    })
    path = write_parquet(data_root / "frequency.parquet", frame)
    monkeypatch.setattr(hourmeter_reader.cfg, "frequency_path", lambda client, root=None: path)
    monkeypatch.setattr(hourmeter_reader, "read_run_status", lambda client, root=None: {})
    hourmeter_reader._read_cached.cache_clear()
    with as_user(CLIENT_USER):
        assert_only_approved(hourmeter_reader.load_hours("capstone").frame["unitId"])
    with as_user(ADMIN):
        assert len(hourmeter_reader.load_hours("capstone").frame) == len(EVERY_UNIT)


def test_telemetry_snapshots_are_keyed_by_scope(monkeypatch, filtered, as_user):
    from dashboard.components import telemetry_report

    captured = []
    monkeypatch.setattr(telemetry_report, "load_telemetry_manifest", lambda client: {"evaluation_week": 1})
    monkeypatch.setattr(
        telemetry_report, "_load_snapshot_cached",
        lambda client, cache_key, include_detail=False: captured.append(cache_key) or cache_key,
    )
    with as_user(ADMIN):
        telemetry_report.load_telemetry_snapshot("capstone")
    with as_user(CLIENT_USER):
        telemetry_report.load_telemetry_snapshot("capstone")
    assert captured[0] != captured[1] and "unit-filter" in captured[1] and "unit-filter" not in captured[0]


# --------------------------------------------------------------------------- the notice


def test_the_notice_is_shown_to_the_client_user_in_spanish_and_to_nobody_else(filtered, as_user):
    from dashboard.callbacks.unit_filter_callbacks import notice_content
    from tests.test_fleet_overview import _text

    text = "Está visualizando un subconjunto de su flota. Contáctenos para más información."
    client_user = {"username": CLIENT_USER, "clients": ["CAPSTONE"], "role": "client"}
    with as_user(CLIENT_USER):
        banner = notice_content("CAPSTONE", client_user)
        assert banner is not None and text in _text(banner) and banner.role == "status"
        # the selector value comes from the browser: a client the user is not granted shows nothing
        assert notice_content("CDA", client_user) is not None  # falls back to the user's own client
        assert notice_content("CAPSTONE", None) is None
    with as_user(ADMIN):
        assert notice_content("CAPSTONE", {"username": ADMIN, "clients": ["CAPSTONE", "CDA"], "role": "admin"}) is None
    with as_user(OTHER_USER):
        assert notice_content("CDA", {"username": OTHER_USER, "clients": ["CDA"], "role": "client"}) is None


def test_the_notice_is_in_the_shell_and_the_filter_is_wired_into_the_app():
    from pathlib import Path

    from dashboard import layout

    shell = Path(layout.__file__).read_text(encoding="utf-8")
    assert "UNIT_FILTER_NOTICE_ID" in shell
    app_source = (Path(layout.__file__).parent / "app.py").read_text(encoding="utf-8")
    assert "register_unit_filter_callbacks(app)" in app_source
    assert "unit_filter.validate_startup_config()" in app_source
    assert (Path(layout.__file__).parent / "assets" / "unit_filter.css").is_file()


def test_removing_the_config_restores_everything_and_removes_the_notice(alerts, filtered, as_user):
    from dashboard.callbacks.unit_filter_callbacks import notice_content

    client_user = {"username": CLIENT_USER, "clients": ["CAPSTONE"], "role": "client"}
    with as_user(CLIENT_USER):
        assert len(loaders.load_alert_units("capstone")) == len(APPROVED)
        assert notice_content("CAPSTONE", client_user) is not None
        filtered(None)  # the file is deleted
        assert len(loaders.load_alert_units("capstone")) == len(EVERY_UNIT)
        assert notice_content("CAPSTONE", client_user) is None


# --------------------------------------------------------------------------- through the real app and a real session


def _notice_through_the_app(username, selected_client, clients, role):
    """POST the notice callback to the real Dash app as `username` (a real Flask session cookie)."""
    import dashboard.app as dashboard_app
    from dashboard.callbacks.unit_filter_callbacks import UNIT_FILTER_NOTICE_ID

    server = dashboard_app.app.server
    server.testing = True
    with server.test_client() as http:
        with http.session_transaction() as session:
            if username:
                session["dashboard_user"] = username
        http.get("/")  # builds the callback map
        body = {
            "output": f"{UNIT_FILTER_NOTICE_ID}.children",
            "outputs": {"id": UNIT_FILTER_NOTICE_ID, "property": "children"},
            "inputs": [
                {"id": "client-selector", "property": "value", "value": selected_client},
                {"id": "user-info-store", "property": "data",
                 # what the browser claims: it is never believed (the role below is the lie of a tampered store)
                 "value": {"username": username, "clients": clients, "role": role}},
            ],
            "changedPropIds": ["client-selector.value"],
        }
        response = http.post("/_dash-update-component", json=body)
        assert response.status_code == 200, response.get_data(as_text=True)[:300]
        return response.get_json()["response"][UNIT_FILTER_NOTICE_ID]["children"]


def test_the_real_app_shows_the_notice_to_a_capstone_session_only(filtered):
    text = "Está visualizando un subconjunto de su flota. Contáctenos para más información."
    shown = _notice_through_the_app(CLIENT_USER, "CAPSTONE", ["CAPSTONE"], "client")
    assert shown["props"]["className"] == "unit-filter-notice"
    assert text in str(shown)
    # a tampered store claiming to be an admin changes nothing: the session decides
    assert text in str(_notice_through_the_app(CLIENT_USER, "CAPSTONE", ["CAPSTONE"], "admin"))
    assert _notice_through_the_app(ADMIN, "CAPSTONE", ["CAPSTONE", "CDA"], "admin") is None
    assert _notice_through_the_app(OTHER_USER, "CDA", ["CDA"], "client") is None


def test_the_real_app_shows_no_notice_once_the_config_is_removed(filtered):
    filtered(None)
    assert _notice_through_the_app(CLIENT_USER, "CAPSTONE", ["CAPSTONE"], "client") is None

"""Read path of the telemetry health views (src/data/telemetry_health.py).

The publication is built by tests/telemetry_health_support.py (CDA, snapshot of 2026-10-18).
"""

from datetime import date
import pytest

from src.data import telemetry_health as th
from src.data import unit_filter
from tests import telemetry_health_support as support


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    support.publish(tmp_path / "_prueba_modelo_v2")
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv(th.ROOT_ENV, raising=False)
    th.reset_cache()
    yield tmp_path
    th.reset_cache()


def test_snapshot_reads_the_published_day(data_root):
    snap = th.load_health_snapshot("CDA")
    assert snap.available and snap.snapshot_date == date(2026, 10, 18)
    assert len(snap.units) == 4 and set(snap.units.date.astype(str)) == {"2026-10-18"}
    assert not snap.components.empty and not snap.groups.empty and not snap.signals.empty
    assert len(snap.freshness) == 1 and snap.run_id
    assert snap.cache_key == th.load_health_snapshot("cda").cache_key


def test_fleet_order_puts_what_needs_review_first(data_root):
    units = th.sort_fleet(th.load_health_snapshot("cda").units)
    assert units.iloc[0].unit_id == "T_12" and units.iloc[0].review_priority == "IMMEDIATE"
    assert list(units.review_priority.map(th.PRIORITY_ORDER)) == sorted(units.review_priority.map(th.PRIORITY_ORDER))


def test_texts_are_found_by_subject(data_root):
    snap = th.load_health_snapshot("cda")
    unit = snap.analysis("UNIT", "T_12")
    assert unit and unit["health_status"] == "ABNORMAL" and unit["text"].startswith("Abnormal en T_12.")
    assert snap.analysis("UNIT", "NOPE") is None


def test_production_root_is_the_data_root(data_root, monkeypatch):
    monkeypatch.setenv(th.ROOT_ENV, "")
    assert th.health_root() == data_root
    assert not th.load_health_snapshot("cda").available      # nothing published there: empty, no error
    monkeypatch.setenv(th.ROOT_ENV, "_prueba_modelo_v2/")
    assert th.health_root() == data_root / "_prueba_modelo_v2"


def test_missing_client_is_empty(data_root):
    snap = th.load_health_snapshot("capstone")
    assert not snap.available and snap.snapshot_date is None


def test_unit_filter_narrows_every_frame(data_root, unit_filter_config):
    unit_filter_config("enabled: true\nclients:\n  cda:\n    units: [T_12, T_15]\n")
    with unit_filter.viewing_as(admin=False):
        snap = th.load_health_snapshot("cda")
        for frame in (snap.units, snap.components, snap.groups, snap.signals, snap.analyses):
            assert set(frame.unit_id) <= {"T_12", "T_15"}
        assert th.load_signal_daily("cda", "T_10", "EngCoolTemp", date(2026, 10, 18)).empty
    with unit_filter.viewing_as(admin=True):
        admin = th.load_health_snapshot("cda")
    assert len(admin.units) == 4 and admin.cache_key != snap.cache_key     # never shared between scopes


def test_signal_daily_window(data_root):
    rows = th.load_signal_daily("cda", "T_12", "EngCoolTemp", date(2026, 10, 18), days=90)
    assert len(rows) == 59 and set(rows.operating_state) == {"ALL"}       # 60 days, one without data
    assert rows.date.max() <= date(2026, 10, 18) and rows.date.is_monotonic_increasing
    short = th.load_signal_daily("cda", "T_12", "EngCoolTemp", date(2026, 10, 18), days=3)
    assert len(short) <= 3 and short.date.min() >= date(2026, 10, 16)
    by_state = th.load_signal_daily("cda", "T_12", "EngCoolTemp", date(2026, 10, 18), state="OPERATIONAL")
    assert set(by_state.operating_state) <= {"OPERATIONAL"}


def test_resumen_reads_each_unit_status_in_its_own_words(data_root):
    from src.data.fleet_status import _telemetry_status_map

    statuses, scores = _telemetry_status_map("cda")
    assert statuses == {"T_10": "Sin Datos", "T_11": "Normal", "T_12": "Anormal", "T_15": "Alerta"}
    assert scores == {}


def test_equipment_models_come_from_the_registry(data_root):
    folder = data_root / "telemetry" / "config" / "cda"
    folder.mkdir(parents=True)
    (folder / "equipment_registry.yaml").write_text(
        "equipments:\n  - name: T_12\n    model: 789C\n  - model: 789D\n", encoding="utf-8")
    assert th.equipment_models("cda") == {"T_12": "789C"}
    assert th.equipment_models("capstone") == {}

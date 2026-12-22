import pandas as pd
import pytest

from src.data.alert_scope import scope_alerts
from src.data import alert_partitions as alert_store
from src.data.loaders import load_alerts_for_scope
from src.campbell_ai.data import DashboardDataRepository
from tests.alert_partition_support import build_partitions, write_consolidated_csv


@pytest.mark.parametrize("client, expected", [("emin", ["1"]), ("cda", ["1", "2", "3", "4"])])
def test_alert_loaders_scope_before_aggregation(tmp_path, monkeypatch, client, expected):
    frame = pd.DataFrame({
        "FusionID": ["1", "2", "3", "4"],
        "UnitId": ["U"] * 4,
        "tipo_alerta": ["Mecánica", "Operacional", None, ""],
        "Timestamp": ["2026-01-01"] * 4,
        "sistema": ["Motor"] * 4,
        "subsistema": ["Motor"] * 4,
        "componente": ["Motor"] * 4,
        "Trigger_type": ["Telemetria"] * 4,
    })
    write_consolidated_csv(tmp_path, client, frame)
    build_partitions(tmp_path, client)
    directory = alert_store.client_dir(client, tmp_path)
    assert alert_store.read_alert_index(directory)['tipo_alerta'].iloc[0] == 'Mecánica'
    assert 'tipo_alerta' in alert_store.read_scope(directory, alert_store.list_weeks(directory)).columns
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("ALERTS_V2_ENABLED", "0")
    dashboard = load_alerts_for_scope(client)
    assert dashboard["FusionID"].astype(str).tolist() == expected
    assert scope_alerts(frame, client)["FusionID"].tolist() == expected


def test_emin_without_type_excludes_all():
    frame = pd.DataFrame({"id": [1, 2]})
    assert scope_alerts(frame, " EMIN ").empty
    assert len(scope_alerts(frame, "ENEX")) == 2

def test_ai_alerts_scope_and_empty_query(tmp_path):
    import json

    path = tmp_path / "alerts" / "golden" / "emin" / "consolidated_alerts.csv"
    path.parent.mkdir(parents=True)
    frame = pd.DataFrame({"FusionID": ["1", "2"], "UnitId": ["U", "U"], "Timestamp": ["2026-01-01", "2026-01-02"], "tipo_alerta": ["Mecánica", "Operacional"]})
    write_consolidated_csv(tmp_path, "emin", frame)
    build_partitions(tmp_path, "emin")
    repository = DashboardDataRepository(tmp_path)
    assert len(repository.load("alerts", "EMIN")) == 1
    other = tmp_path / "other"
    write_consolidated_csv(other, "emin", frame.iloc[1:])
    build_partitions(other, "emin")
    assert json.loads(DashboardDataRepository(other).query_alerts("EMIN"))["total"] == 0

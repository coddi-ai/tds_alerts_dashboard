import pandas as pd
import pytest

from src.data.alert_scope import scope_alerts
from src.data.loaders import load_alerts_data
from src.campbell_ai.data import DashboardDataRepository


@pytest.mark.parametrize("client, expected", [("emin", ["1"]), ("cda", ["1", "2", "3", "4"])])
def test_alert_loaders_scope_before_aggregation(tmp_path, monkeypatch, client, expected):
    path = tmp_path / "alerts" / "golden" / client / "consolidated_alerts.csv"
    path.parent.mkdir(parents=True)
    pd.DataFrame({
        "FusionID": ["1", "2", "3", "4"],
        "tipo_alerta": ["Mecánica", "Operacional", None, ""],
        "Timestamp": ["2026-01-01"] * 4,
        "sistema": ["Motor"] * 4,
        "subsistema": ["Motor"] * 4,
        "componente": ["Motor"] * 4,
        "Trigger_type": ["Telemetria"] * 4,
    }).to_csv(path, index=False)
    monkeypatch.setenv("DASHBOARD_DATA_ROOT", str(tmp_path))
    dashboard = load_alerts_data(client)
    ai = DashboardDataRepository(tmp_path).load("alerts", client)
    assert dashboard["FusionID"].astype(str).tolist() == expected
    assert ai["FusionID"].astype(str).tolist() == expected


def test_emin_without_type_excludes_all():
    frame = pd.DataFrame({"id": [1, 2]})
    assert scope_alerts(frame, " EMIN ").empty
    assert len(scope_alerts(frame, "ENEX")) == 2

def test_emin_query_with_no_mechanical_alerts(tmp_path):
    import json

    path = tmp_path / "alerts" / "golden" / "emin" / "consolidated_alerts.csv"
    path.parent.mkdir(parents=True)
    pd.DataFrame({"Timestamp": ["2026-01-01"], "tipo_alerta": ["Operacional"]}).to_csv(path, index=False)
    result = json.loads(DashboardDataRepository(tmp_path).query_alerts("EMIN"))
    assert result["total"] == 0
    assert result["records"] == []

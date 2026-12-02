"""Excluded units (`excluded_units` in `config/unit_filter.yaml`): a unit a client asked to remove from the platform.

Today: ENEX / BHD007. The rule lives in the loading layer (`src/data/unit_filter.py`), so these tests check the
rule itself and the entry points a tab or a report goes through, not each tab.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import pytest
import yaml
from flask import Flask, session as flask_session

from config.users import USERS
from src.data import loaders, unit_filter
from tests.conftest import CAPSTONE_CONFIG

ADMIN = next(name for name, user in USERS.items() if user.get("role") == "admin")
OTHER_USER = "cda_user"

REPO_ROOT = Path(unit_filter.__file__).resolve().parents[2]
REPO_CONFIG = REPO_ROOT / "config" / "unit_filter.yaml"
ENEX_CLASSIFIED = REPO_ROOT / "data" / "oil" / "golden" / "enex" / "classified.parquet"

ENEX_CONFIG = "excluded_units:\n  enex:\n    - BHD007\n"


@pytest.fixture
def app():
    flask_app = Flask(__name__)
    flask_app.secret_key = "test-secret-key-with-enough-entropy"
    return flask_app


@pytest.fixture
def pushed(app):
    contexts = []

    def push(username):
        context = app.test_request_context()
        context.push()
        flask_session["dashboard_user"] = username
        contexts.append(context)

    yield push
    while contexts:
        contexts.pop().pop()


def fleet(*units, column="unitId"):
    return pd.DataFrame({column: list(units), "value": range(len(units))})


@pytest.fixture
def enex_excluded(unit_filter_config):
    unit_filter_config(ENEX_CONFIG)
    return unit_filter_config


# --------------------------------------------------------------------------- the shipped config


def test_the_shipped_config_excludes_bhd007_of_enex_and_nothing_else():
    parsed = unit_filter._parse(yaml.safe_load(REPO_CONFIG.read_text(encoding="utf-8")), "shipped")
    enex = parsed["enex"]
    assert enex.excluded == ("BHD007",)
    assert enex.units == ()  # an exclusion is not an allow-list
    assert not enex.allows("BHD-007") and enex.allows("BHD008")
    assert parsed["capstone"].excluded == ()


# --------------------------------------------------------------------------- who it applies to


@pytest.mark.parametrize("username", [ADMIN, OTHER_USER])
def test_every_viewer_of_the_client_loses_the_unit_admin_included(enex_excluded, pushed, username):
    pushed(username)
    frame = fleet("BHD005", "BHD007", "BHD008", "BHD007")
    assert list(unit_filter.restrict_frame(frame, "enex", "unitId")["unitId"]) == ["BHD005", "BHD008"]
    assert not unit_filter.is_unit_visible("enex", "BHD007")
    assert unit_filter.filter_units(["BHD005", "BHD007"], "enex") == ["BHD005"]
    assert unit_filter.is_restricted("enex")


def test_a_pipeline_is_not_a_viewer_and_keeps_the_unit(enex_excluded):
    frame = fleet("BHD005", "BHD007")
    assert unit_filter.restrict_frame(frame, "enex", "unitId") is frame  # untouched, same object
    assert unit_filter.is_unit_visible("enex", "BHD007")
    assert not unit_filter.is_restricted("enex")
    assert unit_filter.scope_token("enex") == ""


def test_viewing_as_declares_a_viewer_without_a_flask_session(enex_excluded):
    with unit_filter.viewing_as(admin=True):
        assert not unit_filter.is_unit_visible("enex", "BHD007")
    with unit_filter.viewing_as(admin=False):
        assert not unit_filter.is_unit_visible("enex", "BHD007")
    assert unit_filter.is_unit_visible("enex", "BHD007")  # and back to "not a viewer"


def test_a_dashboard_job_excludes_the_unit(enex_excluded):
    """A report generated in a worker thread (no request) must not count the unit in its fleet figures."""
    with unit_filter.as_dashboard_job():
        assert not unit_filter.is_unit_visible("enex", "BHD007")
        assert list(unit_filter.restrict_frame(fleet("BHD007", "BHD008"), "enex", "unitId")["unitId"]) == ["BHD008"]


def test_the_rule_is_per_client(enex_excluded, pushed):
    pushed(ADMIN)
    frame = fleet("BHD007", "BHD008")
    assert unit_filter.restrict_frame(frame, "cda", "unitId") is frame
    assert unit_filter.restrict_frame(frame, "capstone", "unitId") is frame
    assert unit_filter.is_unit_visible("cda", "BHD007")
    assert unit_filter.scope_token("cda") == ""


def test_the_alert_e_mail_is_outside_the_rule(enex_excluded):
    assert unit_filter.is_unit_visible("enex", "BHD007", for_mail=True)
    assert not unit_filter.is_restricted("enex", for_mail=True)


# --------------------------------------------------------------------------- matching


@pytest.mark.parametrize("spelling", ["BHD007", "bhd007", " BHD-007 ", "BHD_007", "BHD 007"])
def test_the_unit_is_matched_whatever_the_source_spells(enex_excluded, spelling):
    with unit_filter.viewing_as(admin=True):
        assert not unit_filter.is_unit_visible("enex", spelling)


@pytest.mark.parametrize("other", ["BHD008", "BHD017", "BHD0070", "BHD070", "BHD107", "XBHD007", "BHD007X"])
def test_no_other_unit_is_caught(enex_excluded, other):
    with unit_filter.viewing_as(admin=True):
        assert unit_filter.is_unit_visible("enex", other)


def test_every_component_sample_and_date_of_the_unit_goes(enex_excluded):
    frame = pd.DataFrame(
        {
            "unitId": ["BHD007", "BHD007", "BHD008", None],
            "componentName": ["motor", "hidráulico", "motor", "motor"],
            "sampleDate": pd.to_datetime(["2024-01-01", "2026-11-01", "2026-11-01", "2026-11-01"]),
        }
    )
    with unit_filter.viewing_as(admin=True):
        kept = unit_filter.restrict_frame(frame, "enex", "unitId")
    assert list(kept["unitId"].dropna()) == ["BHD008"]
    assert len(frame) == 4  # the caller's (cached) frame is never modified


# --------------------------------------------------------------------------- the configuration


def test_a_second_unit_is_excluded_by_the_config_alone(unit_filter_config):
    unit_filter_config(ENEX_CONFIG)
    with unit_filter.viewing_as(admin=True):
        assert unit_filter.is_unit_visible("enex", "BHD008")
        unit_filter_config("excluded_units:\n  enex:\n    - BHD007\n    - BHD008\n")
        assert not unit_filter.is_unit_visible("enex", "BHD008")  # no restart, no code
        assert not unit_filter.is_unit_visible("enex", "BHD007")
        unit_filter_config("excluded_units:\n  enex: []\n")
        assert unit_filter.is_unit_visible("enex", "BHD007")  # removing it brings the unit back


def test_the_capstone_switch_does_not_switch_the_exclusion_off(unit_filter_config):
    unit_filter_config("enabled: false\n" + CAPSTONE_CONFIG.split("\n", 1)[1] + ENEX_CONFIG)
    with unit_filter.viewing_as(admin=True):
        assert not unit_filter.is_unit_visible("enex", "BHD007")
        assert unit_filter.is_unit_visible("capstone", "CA-31")  # the allow-list IS off


def test_both_rules_in_one_client_combine(unit_filter_config):
    unit_filter_config(
        "clients:\n  enex:\n    units: [BHD005, BHD007, BHD008]\nexcluded_units:\n  enex: [BHD007]\n"
    )
    frame = fleet("BHD005", "BHD007", "BHD008", "BHD009")
    with unit_filter.viewing_as(admin=False):
        assert list(unit_filter.restrict_frame(frame, "enex", "unitId")["unitId"]) == ["BHD005", "BHD008"]
    with unit_filter.viewing_as(admin=True):
        assert list(unit_filter.restrict_frame(frame, "enex", "unitId")["unitId"]) == ["BHD005", "BHD008", "BHD009"]
    with unit_filter.as_dashboard_job():  # the allow-list is the request's business, not the job's
        assert list(unit_filter.restrict_frame(frame, "enex", "unitId")["unitId"]) == ["BHD005", "BHD008", "BHD009"]


@pytest.mark.parametrize(
    "text",
    ["excluded_units: [BHD007]\n", "excluded_units:\n  enex: BHD007\n", "excluded_units:\n  enex: ['']\n"],
)
def test_a_malformed_exclusion_is_refused_not_ignored(unit_filter_config, text):
    unit_filter_config(text)
    with pytest.raises(unit_filter.UnitFilterConfigError):
        unit_filter.get_filters()


def test_the_cache_key_changes_with_the_exclusion(unit_filter_config):
    unit_filter_config(ENEX_CONFIG)
    with unit_filter.viewing_as(admin=True):
        first = unit_filter.scope_token("enex")
        unit_filter_config("excluded_units:\n  enex: [BHD007, BHD008]\n")
        second = unit_filter.scope_token("enex")
    assert first and second and first != second


# --------------------------------------------------------------------------- the loaders and what hangs from them


def test_component_hours_loader_excludes_the_unit(enex_excluded, tmp_path, monkeypatch):
    """A loader that is handed a path: the client is the golden folder's name (`golden/enex/`)."""
    path = tmp_path / "enex" / "cleaned_component_hours.parquet"
    path.parent.mkdir()
    path.write_bytes(b"")
    frame = pd.DataFrame(
        {
            "unitId": ["BHD005", "BHD007", "BHD007", "BHD008"],
            "componentName": ["motor"] * 4,
            "sampleDate": pd.to_datetime(["2026-11-01"] * 4),
            "componentHours": 1.0,
        }
    )
    monkeypatch.setattr(loaders, "safe_read_parquet", lambda *a, **k: frame.copy())
    with unit_filter.viewing_as(admin=True):
        assert set(loaders.load_component_hours(path)["unitId"]) == {"BHD005", "BHD008"}
    assert set(loaders.load_component_hours(path)["unitId"]) == {"BHD005", "BHD007", "BHD008"}  # a pipeline


@pytest.mark.skipif(not ENEX_CLASSIFIED.exists(), reason="ENEX golden data is not on this machine")
def test_the_real_enex_gold_keeps_the_unit_and_the_dashboard_does_not_show_it(pushed):
    """The shipped config against the real file: BHD007 is spelled `BHD007` in `unitId`, and only the read path drops it."""
    unit_filter.CONFIG_PATH = REPO_CONFIG
    unit_filter.reset_cache()
    before = hashlib.sha1(ENEX_CLASSIFIED.read_bytes()).hexdigest()
    raw = pd.read_parquet(ENEX_CLASSIFIED)
    assert (raw["unitId"] == "BHD007").sum() > 0

    pushed(ADMIN)
    shown = loaders.load_oil_classified("enex")
    assert "BHD007" not in set(shown["unitId"])
    assert len(shown) == len(raw) - (raw["unitId"] == "BHD007").sum()
    assert shown["unitId"].nunique() == raw["unitId"].nunique() - 1
    assert hashlib.sha1(ENEX_CLASSIFIED.read_bytes()).hexdigest() == before


# --------------------------------------------------------------------------- reports


def test_a_failure_report_of_the_unit_is_refused_and_its_fleet_figures_exclude_it(enex_excluded, pushed, monkeypatch):
    from src.informe_falla import service

    pushed(OTHER_USER)
    assert not service._unidad_visible("enex", "BHD007")  # a saved link / manual selection: "no data"
    assert service._unidad_visible("enex", "BHD008")
    assert service._unidad_visible("cda", "BHD007")

    seen = {}

    def fake_generar(request, sistema_label=None, avance=None):
        seen["hidden"] = unit_filter.hidden_keys("enex")  # what the worker thread's loaders will apply
        return {"status": service.STATUS_ERROR}

    monkeypatch.setattr(service, "generar_informe", fake_generar)
    service._JOBS["job"] = {"started": 0}
    service._correr("job", {"client": "enex", "unit": "BHD008"}, None)
    assert seen["hidden"] == frozenset({unit_filter.unit_scope_key("BHD007")})

"""The temporary unit filter (`src/data/unit_filter.py`, `config/unit_filter.yaml`): the rules every view relies on."""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import pytest
import yaml
from flask import Flask, session as flask_session

from config.users import USERS
from src.data import unit_filter
from tests.conftest import CAPSTONE_APPROVED, CAPSTONE_CONFIG, CAPSTONE_NOTICE

ADMIN = next(name for name, user in USERS.items() if user.get("role") == "admin")
CAPSTONE_USER = "capstone_user"
CDA_USER = "cda_user"

REPO_CONFIG = Path(unit_filter.__file__).resolve().parents[2] / "config" / "unit_filter.yaml"


@pytest.fixture
def app():
    flask_app = Flask(__name__)
    flask_app.secret_key = "test-secret-key-with-enough-entropy"
    return flask_app


def logged_in(app, username):
    """A request context whose Flask session belongs to `username` (as after a login)."""
    context = app.test_request_context()
    context.push()
    flask_session["dashboard_user"] = username
    return context


@pytest.fixture
def pushed(app):
    contexts = []

    def push(username):
        contexts.append(logged_in(app, username))

    yield push
    while contexts:
        contexts.pop().pop()


def fleet(*units, column="unit_id"):
    return pd.DataFrame({column: list(units), "value": range(len(units))})


# --------------------------------------------------------------------------- unit identity


@pytest.mark.parametrize("spelling", ["CA90", "CA-90", "ca_90", " CA 90 ", "CA-090", "CA090"])
def test_one_unit_has_one_key_whatever_the_source_spells(spelling):
    assert unit_filter.unit_scope_key(spelling) == "CA90"


def test_different_units_never_share_a_key():
    keys = {unit_filter.unit_scope_key(u) for u in ("CA-9", "CA-90", "CA-900", "CB-90", "CA-19")}
    assert len(keys) == 5


# --------------------------------------------------------------------------- the shipped config


def test_the_shipped_config_is_the_approved_list_and_the_approved_notice():
    parsed = unit_filter._parse(yaml.safe_load(REPO_CONFIG.read_text(encoding="utf-8")), "shipped")
    assert set(parsed) == {"capstone", "enex"}  # enex: exclusion only, see tests/test_unit_exclusion.py
    capstone = parsed["capstone"]
    assert list(capstone.units) == CAPSTONE_APPROVED  # CA90, CA82, CA88, CA50, CA53, CA81, CA83, CA86, CA45, CA32
    assert capstone.notice == CAPSTONE_NOTICE == "Está visualizando un subconjunto de su flota. Contáctenos para más información."


def test_the_shipped_approved_units_match_the_spellings_of_the_capstone_data():
    capstone = unit_filter._parse(yaml.safe_load(REPO_CONFIG.read_text(encoding="utf-8")), "shipped")["capstone"]
    for data_spelling in ("CA-90", "CA-82", "CA-88", "CA-50", "CA-53", "CA-81", "CA-83", "CA-86", "CA-45", "CA-32"):
        assert capstone.allows(data_spelling)
    for hidden in ("CA-30", "CA-31", "CA-93", "CA-89"):
        assert not capstone.allows(hidden)


# --------------------------------------------------------------------------- reading the config


def test_no_file_means_no_filter(unit_filter_config):
    unit_filter_config(None)
    assert unit_filter.get_filters() == {}
    assert unit_filter.get_filter("capstone") is None


def test_an_empty_file_or_enabled_false_means_no_filter(unit_filter_config):
    unit_filter_config("")
    assert unit_filter.get_filters() == {}
    unit_filter_config("enabled: false\n" + CAPSTONE_CONFIG.split("\n", 1)[1])
    assert unit_filter.get_filters() == {}


def test_a_client_can_be_switched_off_on_its_own(unit_filter_config):
    unit_filter_config(
        "clients:\n  capstone:\n    enabled: false\n    units: [CA90]\n  emin:\n    units: [T-1]\n"
    )
    assert set(unit_filter.get_filters()) == {"emin"}


def test_the_config_is_reread_when_it_changes_and_clients_are_case_insensitive(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    assert unit_filter.get_filter("CAPSTONE").allows("CA-90")
    assert not unit_filter.get_filter(" Capstone ").allows("CA-31")
    unit_filter_config(CAPSTONE_CONFIG.replace("CA90,", "CA90, CA31,"))
    assert unit_filter.get_filter("capstone").allows("CA-31")  # no restart
    unit_filter_config(None)
    assert unit_filter.get_filter("capstone") is None  # deleting the file removes the filter


@pytest.mark.parametrize(
    "text",
    [
        "- not\n- a mapping\n",
        "enabled: maybe\n",
        "clients: [capstone]\n",
        "clients:\n  capstone: nope\n",
        "clients:\n  capstone:\n    units: []\n",      # an empty list would hide the whole fleet
        "clients:\n  capstone:\n    notice: hola\n",    # no units at all
        "clients:\n  capstone:\n    units: [CA90, '']\n",
        "clients:\n  capstone:\n    units: [CA90]\n    notice: 5\n",
        "clients: {capstone: {units: [CA90]}\n",        # YAML syntax error
    ],
)
def test_an_invalid_config_is_refused_not_silently_ignored(unit_filter_config, text):
    unit_filter_config(text)
    with pytest.raises(unit_filter.UnitFilterConfigError):
        unit_filter.get_filters()
    with pytest.raises(unit_filter.UnitFilterConfigError):
        unit_filter.validate_startup_config()


def test_a_config_broken_while_running_keeps_the_last_good_one(unit_filter_config, caplog):
    unit_filter_config(CAPSTONE_CONFIG)
    assert unit_filter.get_filter("capstone") is not None
    unit_filter_config("clients: [broken")
    with caplog.at_level(logging.ERROR, logger=unit_filter.logger.name):
        assert unit_filter.get_filter("capstone").allows("CA-90")  # never "everything visible"
        assert unit_filter.get_filter("capstone").allows("CA-90")
    assert sum("not valid" in record.message for record in caplog.records) == 1  # logged once, not per call


def test_the_notice_is_optional(unit_filter_config):
    unit_filter_config("clients:\n  capstone:\n    units: [CA90]\n")
    assert unit_filter.get_filter("capstone").notice == ""


# --------------------------------------------------------------------------- who is looking


def test_nobody_is_filtered_without_a_filter(unit_filter_config, pushed):
    unit_filter_config(None)
    pushed(CAPSTONE_USER)
    assert unit_filter.visible_keys("capstone") is None
    assert unit_filter.scope_token("capstone") == ""


def test_a_client_user_sees_the_approved_units_only(unit_filter_config, pushed):
    unit_filter_config(CAPSTONE_CONFIG)
    pushed(CAPSTONE_USER)
    assert unit_filter.visible_keys("capstone") == frozenset(CAPSTONE_APPROVED)
    assert unit_filter.is_unit_visible("capstone", "CA-90")
    assert not unit_filter.is_unit_visible("capstone", "CA-31")
    assert unit_filter.filter_units(["CA-31", "CA-90", "CA-45", "CA-93"], "capstone") == ["CA-90", "CA-45"]


def test_an_admin_keeps_the_whole_fleet(unit_filter_config, pushed):
    unit_filter_config(CAPSTONE_CONFIG)
    pushed(ADMIN)
    assert unit_filter.visible_keys("capstone") is None
    assert unit_filter.is_unit_visible("capstone", "CA-31")
    assert unit_filter.scope_token("capstone") == ""
    assert unit_filter.restrict_frame(fleet("CA-31", "CA-90"), "capstone", "unit_id").shape[0] == 2


def test_other_clients_are_untouched(unit_filter_config, pushed):
    unit_filter_config(CAPSTONE_CONFIG)
    pushed(CDA_USER)
    frame = fleet("T-1", "T-2", "CA-31")
    assert unit_filter.restrict_frame(frame, "cda", "unit_id") is frame
    assert unit_filter.notice_for("cda") is None


def test_a_request_whose_user_cannot_be_resolved_gets_the_filtered_view(unit_filter_config, app):
    unit_filter_config(CAPSTONE_CONFIG)
    with app.test_request_context():  # no session at all
        assert unit_filter.visible_keys("capstone") == frozenset(CAPSTONE_APPROVED)
    with app.test_request_context():
        flask_session["dashboard_user"] = "someone-who-does-not-exist"
        assert unit_filter.visible_keys("capstone") == frozenset(CAPSTONE_APPROVED)


def test_a_role_claimed_by_the_browser_changes_nothing(unit_filter_config, pushed):
    """The viewer is the Flask session's user; nothing in a request body can make a client user an admin."""
    unit_filter_config(CAPSTONE_CONFIG)
    pushed(CAPSTONE_USER)
    assert unit_filter.visible_keys("capstone") is not None  # `role: admin` in user-info-store is never consulted


def test_code_with_no_request_is_not_a_viewer(unit_filter_config):
    """The pipelines, schedulers and scripts run outside any request: they are never filtered."""
    unit_filter_config(CAPSTONE_CONFIG)
    frame = fleet("CA-31", "CA-90")
    assert unit_filter.restrict_frame(frame, "capstone", "unit_id") is frame
    assert unit_filter.visible_keys("capstone") is None


def test_viewing_as_declares_the_viewer_for_code_with_no_session(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    with unit_filter.viewing_as(admin=False):
        assert unit_filter.visible_keys("capstone") == frozenset(CAPSTONE_APPROVED)
        with unit_filter.viewing_as(admin=True):
            assert unit_filter.visible_keys("capstone") is None
        assert unit_filter.visible_keys("capstone") is not None
    assert unit_filter.visible_keys("capstone") is None


def test_the_mail_scope_ignores_who_is_looking(unit_filter_config, pushed):
    unit_filter_config(CAPSTONE_CONFIG)
    for who in (None, ADMIN, CAPSTONE_USER):
        if who:
            pushed(who)
        assert unit_filter.visible_keys("capstone", for_mail=True) == frozenset(CAPSTONE_APPROVED)
        assert not unit_filter.is_unit_visible("capstone", "CA-31", for_mail=True)
    assert unit_filter.visible_keys("cda", for_mail=True) is None


# --------------------------------------------------------------------------- frames


def test_restrict_frame_keeps_approved_units_whatever_they_are_spelled(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    frame = fleet("CA-31", "CA-90", "CA_82", "ca-045", "CA-93", None)
    with unit_filter.viewing_as(admin=False):
        out = unit_filter.restrict_frame(frame, "capstone", "unit_id")
    assert list(out["unit_id"]) == ["CA-90", "CA_82", "ca-045"]
    assert list(out.index) == [0, 1, 2]                      # positional code keeps working
    assert len(frame) == 6                                    # the caller's (cached) frame is not touched


def test_restrict_frame_never_returns_a_row_of_a_hidden_unit(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    everything = fleet(*[f"CA-{n}" for n in range(30, 94)])
    with unit_filter.viewing_as(admin=False):
        out = unit_filter.restrict_frame(everything, "capstone", "unit_id")
    assert {unit_filter.unit_scope_key(u) for u in out["unit_id"]} == set(CAPSTONE_APPROVED)


def test_restrict_frame_uses_the_first_candidate_column_present(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    with unit_filter.viewing_as(admin=False):
        out = unit_filter.restrict_frame(fleet("CA-31", "CA-90", column="Unit"), "capstone", ("unitId", "Unit"))
    assert list(out["Unit"]) == ["CA-90"]


def test_a_frame_without_a_unit_column_is_hidden_not_shown(unit_filter_config, caplog):
    unit_filter_config(CAPSTONE_CONFIG)
    frame = pd.DataFrame({"machine": ["CA-31", "CA-90"], "v": [1, 2]})
    with unit_filter.viewing_as(admin=False), caplog.at_level(logging.WARNING, logger=unit_filter.logger.name):
        out = unit_filter.restrict_frame(frame, "capstone", "unit_id")
    assert out.empty and list(out.columns) == ["machine", "v"]
    assert any("none of the unit columns" in record.message for record in caplog.records)


def test_empty_and_non_frame_inputs_pass_through(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    with unit_filter.viewing_as(admin=False):
        empty = pd.DataFrame()
        assert unit_filter.restrict_frame(empty, "capstone", "unit_id") is empty
        assert unit_filter.restrict_frame(None, "capstone", "unit_id") is None


def test_frame_attrs_survive_the_filter(unit_filter_config):
    """The predictive curve carries its zone boundaries in `attrs`."""
    unit_filter_config(CAPSTONE_CONFIG)
    frame = fleet("CA-31", "CA-90")
    frame.attrs["config"] = {"k": 1}
    with unit_filter.viewing_as(admin=False):
        out = unit_filter.restrict_frame(frame, "capstone", "unit_id")
    assert out.attrs == {"config": {"k": 1}}


def test_the_scoped_decorator_narrows_the_return_value_by_client_argument(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    calls = []

    @unit_filter.scoped("unit_id")
    def load(client, flag=None):
        calls.append(client)
        return fleet("CA-31", "CA-90")

    @unit_filter.scoped("unit_id")
    def load_default(client="capstone"):
        return fleet("CA-31", "CA-90")

    with unit_filter.viewing_as(admin=False):
        assert list(load("capstone")["unit_id"]) == ["CA-90"]
        assert list(load(client="CAPSTONE")["unit_id"]) == ["CA-90"]
        assert list(load_default()["unit_id"]) == ["CA-90"]          # the default client applies
        assert load("cda").shape[0] == 2
    assert load("capstone").shape[0] == 2
    with pytest.raises(TypeError):
        unit_filter.scoped("unit_id")(lambda unit: None)


def test_scope_token_changes_with_the_list_and_with_the_viewer(unit_filter_config):
    unit_filter_config(CAPSTONE_CONFIG)
    with unit_filter.viewing_as(admin=True):
        assert unit_filter.scope_token("capstone") == ""
    with unit_filter.viewing_as(admin=False):
        before = unit_filter.scope_token("capstone")
        assert before.startswith("unit-filter:")
        assert unit_filter.scope_token("cda") == ""
        unit_filter_config(CAPSTONE_CONFIG.replace("CA90,", "CA90, CA31,"))
        assert unit_filter.scope_token("capstone") not in ("", before)


# --------------------------------------------------------------------------- notice


def test_the_notice_is_for_restricted_viewers_of_that_client_only(unit_filter_config, pushed):
    unit_filter_config(CAPSTONE_CONFIG)
    pushed(CAPSTONE_USER)
    assert unit_filter.notice_for("capstone") == CAPSTONE_NOTICE
    assert unit_filter.notice_for("cda") is None
    pushed(ADMIN)
    assert unit_filter.notice_for("capstone") is None
    pushed(CDA_USER)
    assert unit_filter.notice_for("cda") is None


def test_the_notice_text_comes_from_the_config_and_can_be_removed_alone(unit_filter_config, pushed):
    unit_filter_config(CAPSTONE_CONFIG.replace(CAPSTONE_NOTICE, "Otro texto."))
    pushed(CAPSTONE_USER)
    assert unit_filter.notice_for("capstone") == "Otro texto."
    unit_filter_config("\n".join(line for line in CAPSTONE_CONFIG.splitlines() if "notice" not in line) + "\n")
    assert unit_filter.notice_for("capstone") is None
    assert unit_filter.visible_keys("capstone") is not None  # still filtered, just no banner

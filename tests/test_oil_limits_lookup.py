"""The one lookup of oil limits (addendum 2, change 4): case, accents and spaces never decide, and a miss names the step."""

from __future__ import annotations

import pytest

from dashboard.callbacks.alerts_callbacks import oil_limits_message
from src.data.oil_limits_lookup import FAILED_CLIENT, FAILED_COMPONENT, FAILED_MACHINE, find_component_limits, fold

LIMITS = {
    "CDA": {"camion": {"transmision": {"Fe": {"LSC": 40}}, "motor": {"Fe": {"LSC": 30}}}},
    "CAPSTONE": {"camion": {"motor diesel": {"Fe": {"LSC": 25}}}},
}


def test_fold_ignores_case_accents_and_spaces():
    assert fold("  Transmisión ") == "transmision" and fold("MOTOR   DIESEL") == "motor diesel" and fold(None) == "" and fold(float("nan")) == ""


@pytest.mark.parametrize("client,machine,component", [
    ("CDA", "camion", "transmision"),                 # exact, as the file stores them
    ("cda", "camion", "transmision"),                 # the client selector holds lower case: the first suspect of the addendum
    ("cda", "Camión", "Transmisión"),                 # accents and capitals
    (" Cda ", "camion", "  transmision "),
])
def test_the_limits_are_found_whatever_the_spelling(client, machine, component):
    match = find_component_limits(LIMITS, client, machine, component)
    assert match.found and match.limits == {"Fe": {"LSC": 40}}
    assert (match.client, match.machine, match.component) == ("CDA", "camion", "transmision"), "the keys come back as the file stores them"


def test_capstone_has_limits_only_for_its_diesel_engine():
    assert find_component_limits(LIMITS, "capstone", "camion", "MOTOR DIESEL").found
    miss = find_component_limits(LIMITS, "capstone", "camion", "transmision")
    assert not miss.found and miss.failed == FAILED_COMPONENT and miss.limits == {}


def test_a_miss_names_the_step_that_failed():
    assert find_component_limits(LIMITS, "emin", "camion", "motor").failed == FAILED_CLIENT
    assert find_component_limits(LIMITS, "cda", "pala", "motor").failed == FAILED_MACHINE
    assert find_component_limits(LIMITS, "cda", "camion", "freno").failed == FAILED_COMPONENT
    assert find_component_limits({}, "cda", "camion", "motor").failed == FAILED_CLIENT and find_component_limits(None, "cda", "camion", "motor").failed == FAILED_CLIENT


def test_a_list_of_spellings_is_tried_in_order():
    assert find_component_limits(LIMITS, "cda", "camion", ["motor", "transmision"]).limits == {"Fe": {"LSC": 30}}
    assert find_component_limits(LIMITS, "cda", "camion", ["nada", "transmision"]).limits == {"Fe": {"LSC": 40}}
    assert find_component_limits(LIMITS, "cda", "camion", [None, "transmision"]).found


def test_a_nearby_key_is_never_picked():
    assert not find_component_limits(LIMITS, "cda", "camion", "transmisiones").found
    assert not find_component_limits(LIMITS, "cda", "camion", "").found


def test_the_message_names_the_key_that_failed():
    miss = find_component_limits(LIMITS, "cda", "camion", "freno")
    assert oil_limits_message(miss, "camion", "freno", "cda") == (
        "Límites no disponibles para camion/freno: no hay límites para el componente «freno» de la máquina «camion» (CDA).")
    machine = find_component_limits(LIMITS, "cda", "pala", "motor")
    assert "la máquina «pala» (CDA)" in oil_limits_message(machine, "pala", "motor", "cda")
    client = find_component_limits(LIMITS, "emin", "camion", "motor")
    assert "el cliente «EMIN»" in oil_limits_message(client, "camion", "motor", "emin")

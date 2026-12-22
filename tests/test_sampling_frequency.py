"""Panel de Frecuencia rules (src/data/sampling_frequency.py): intervals, status, "Sin muestra",
ordering and the configuration file."""

from datetime import date

import pandas as pd
import pytest

from src.data import sampling_frequency as sf

TODAY = date(2026, 11, 23)


def _config(**overrides):
    raw = {
        "groups": {"A": {"days": 15}, "B": {"days": 30}, "C": {"days": 60}},
        "thresholds": {"proxima_pct": 80, "vencida_pct": 100},
        "mapping": {
            "camion": {"motor": "A", "transmision": "B", "mando final": "C"},
        },
    }
    raw.update(overrides)
    return sf.parse_config(raw)


def _sample(unit, component, sample_date, *, days_prev=None, machine="camion", normalized=None, site="Mina",
            report_date=None):
    return {
        "unitId": unit, "machineName": machine, "componentName": component,
        "componentNameNormalized": normalized or component, "site": site,
        "sampleDate": pd.Timestamp(sample_date), "daysSincePrevious": days_prev,
        "reportDate": pd.Timestamp(report_date or sample_date),
    }


def _days_ago(n):
    return pd.Timestamp(TODAY) - pd.Timedelta(days=n)


def _rows(samples, config=None, today=TODAY):
    frame = pd.DataFrame(samples)
    frame["daysSincePrevious"] = frame["daysSincePrevious"].astype("Int64")
    return sf.build_frequency_rows(frame, config or _config(), today)


def _one(rows, unit, component):
    found = rows[(rows["unit_id"] == unit) & (rows["component"] == component)]
    assert len(found) == 1, found
    return found.iloc[0]


# ---- the acceptance examples ---------------------------------------------------------------

def test_36_days_in_a_15_day_group_is_240_percent_and_overdue():
    rows = _rows([_sample("T1", "motor", _days_ago(36))])
    row = _one(rows, "T1", "motor")
    assert row["days_since"] == 36
    assert row["interval_pct"] == 240
    assert row["status"] == sf.SOLICITAR
    assert row["days_to_due"] == -21


def test_51_days_in_a_60_day_group_is_85_percent_and_due_soon():
    rows = _rows([_sample("T1", "mando final", _days_ago(51))])
    row = _one(rows, "T1", "mando final")
    assert row["interval_pct"] == 85
    assert row["status"] == sf.PROXIMA
    assert row["days_to_due"] == 9
    assert row["due_date"] == pd.Timestamp(TODAY) + pd.Timedelta(days=9)


@pytest.mark.parametrize("days, status", [
    (11, sf.AL_DIA),        # 73.3 %
    (12, sf.PROXIMA),       # 80 % exactly is already "Próxima a vencer"
    (14, sf.PROXIMA),       # 93.3 %
    (15, sf.SOLICITAR),     # 100 % exactly is "Solicitar muestra" ...
    (16, sf.SOLICITAR),
])
def test_thresholds_are_80_and_100_percent(days, status):
    rows = _rows([_sample("T1", "motor", _days_ago(days))])
    assert _one(rows, "T1", "motor")["status"] == status


def test_the_limit_day_reads_vence_hoy_but_is_already_due():
    from dashboard.components.oil_frequency import vencimiento_text

    row = _one(_rows([_sample("T1", "motor", _days_ago(15))]), "T1", "motor")
    assert row["days_to_due"] == 0
    assert vencimiento_text(0) == "Vence hoy"
    assert vencimiento_text(9) == "Vence en 9 d"
    assert vencimiento_text(-21) == "Vencida hace 21 d"


def test_classification_uses_the_unrounded_percentage():
    # 79.9 % must not be rounded up into the 80 % bucket
    config = _config(groups={"A": {"days": 1000}, "B": {"days": 30}, "C": {"days": 60}})
    assert sf.classify_interval(799 * 100 / 1000, config) == sf.AL_DIA
    assert sf.classify_interval(800 * 100 / 1000, config) == sf.PROXIMA


# ---- row data --------------------------------------------------------------------------------

def test_a_row_per_unit_and_component_name_with_last_sample_and_historical_average():
    rows = _rows([
        _sample("T1", "motor", _days_ago(40), days_prev=None),
        _sample("T1", "motor", _days_ago(20), days_prev=20),
        _sample("T1", "motor", _days_ago(5), days_prev=15),
        # left and right share the normalized name "mando final": two rows, one mapping
        _sample("T1", "mando final izquierdo", _days_ago(30), normalized="mando final"),
        _sample("T1", "mando final derecho", _days_ago(10), normalized="mando final"),
    ])
    motor = _one(rows, "T1", "motor")
    assert motor["last_sample"] == _days_ago(5)
    assert motor["avg_hist"] == 17.5          # nulls ignored
    assert set(rows[rows["component_normalized"] == "mando final"]["component"]) == {
        "mando final izquierdo", "mando final derecho"}
    assert len(rows) == 3


def test_days_are_calendar_days_whatever_the_time_of_day():
    stamp = pd.Timestamp(_days_ago(3)) + pd.Timedelta(hours=23, minutes=59)
    row = _one(_rows([_sample("T1", "motor", stamp)]), "T1", "motor")
    assert row["days_since"] == 3


def test_components_without_a_mapping_are_not_shown():
    rows = _rows([_sample("T1", "motor", _days_ago(1)), _sample("T1", "cubo", _days_ago(1))])
    assert list(rows["component"]) == ["motor"]


def test_a_sample_dated_in_the_future_counts_as_taken_today():
    row = _one(_rows([_sample("T1", "motor", pd.Timestamp(TODAY) + pd.Timedelta(days=2))]), "T1", "motor")
    assert row["days_since"] == 0 and row["status"] == sf.AL_DIA


# ---- Sin muestra ------------------------------------------------------------------------------

def test_a_mapped_component_a_unit_was_never_sampled_for_is_sin_muestra():
    rows = _rows([
        _sample("T1", "motor", _days_ago(3)), _sample("T1", "transmision", _days_ago(3)),
        _sample("T2", "motor", _days_ago(3)),                       # T2 has no transmision samples
    ])
    missing = _one(rows, "T2", "transmision")
    assert missing["status"] == sf.SIN_MUESTRA
    assert pd.isna(missing["last_sample"]) and pd.isna(missing["days_since"])
    assert pd.isna(missing["interval_pct"]) and pd.isna(missing["due_date"]) and pd.isna(missing["avg_hist"])
    assert missing["group"] == "B"


def test_sin_muestra_does_not_flag_a_component_the_clients_fleet_never_samples():
    # camion/motor is mapped, but this client spells it "motor diesel": no unit has "motor", so no
    # unit is reported as missing it.
    rows = _rows([_sample("T1", "motor diesel", _days_ago(3)), _sample("T2", "motor diesel", _days_ago(3))])
    assert rows.empty


def test_sin_muestra_only_for_units_of_a_machine_type_that_maps_the_component():
    rows = _rows([
        _sample("T1", "motor", _days_ago(3)),
        _sample("P1", "cubo", _days_ago(3), machine="pala"),        # pala has no mapping
    ])
    assert set(rows["unit_id"]) == {"T1"}


def test_machine_and_component_names_match_ignoring_case_and_accents():
    config = _config(mapping={"Camión": {"Transmisión": "B"}})
    rows = _rows([_sample("T1", "transmision", _days_ago(3))], config)
    assert len(rows) == 1


# ---- order, filters, summaries -----------------------------------------------------------------

def _mixed():
    return _rows([
        _sample("T1", "motor", _days_ago(36)),           # 240 % solicitar
        _sample("T2", "motor", _days_ago(20)),           # 133 % solicitar
        _sample("T3", "motor", _days_ago(13)),           # 86 % proxima
        _sample("T4", "motor", _days_ago(2)),            # 13 % al dia
        _sample("T1", "transmision", _days_ago(40)),     # 133 % solicitar (T1 / transmision)
        _sample("T5", "transmision", _days_ago(1)),      # T5 has transmision ...
    ] + [_sample("T6", "transmision", _days_ago(1))])    # ... and so does T6; T6 lacks motor


def test_default_order_is_urgency_then_most_consumed():
    ordered = sf.sort_rows(_mixed())
    statuses = list(ordered["status"])
    assert statuses == sorted(statuses, key=sf.urgency_rank)
    overdue = ordered[ordered["status"] == sf.SOLICITAR]["interval_pct"].tolist()
    assert overdue == sorted(overdue, reverse=True)
    # Sin muestra comes right after the overdue rows and before "Próxima a vencer"
    order = list(dict.fromkeys(statuses))
    assert order == [sf.SOLICITAR, sf.SIN_MUESTRA, sf.PROXIMA, sf.AL_DIA]


def test_filters_and_counts():
    rows = _mixed()
    assert set(sf.filter_rows(rows, status=sf.SOLICITAR)["status"]) == {sf.SOLICITAR}
    assert set(sf.filter_rows(rows, group="B")["group"]) == {"B"}
    assert set(sf.filter_rows(rows, component="motor")["component"]) == {"motor"}
    assert sf.filter_rows(rows, site="Otra").empty
    assert sf.filter_rows(rows, fleet="pala").empty
    assert sf.status_counts(rows) == {sf.SOLICITAR: 3, sf.SIN_MUESTRA: 5, sf.PROXIMA: 1, sf.AL_DIA: 3}


def test_group_summary_is_over_the_rows_it_is_given():
    rows = _mixed()
    summaries = {s.group.key: s for s in sf.group_summaries(rows, _config())}
    assert summaries["A"].total == len(rows[rows["group"] == "A"])
    assert summaries["A"].overdue == 2
    assert summaries["A"].components == ["motor"]
    only_overdue = sf.group_summaries(sf.filter_rows(rows, status=sf.SOLICITAR), _config())
    assert [s.total for s in only_overdue] == [2, 1, 0]
    assert only_overdue[2].avg_between_samples is None
    averages = sf.group_summaries(_rows([
        _sample("T1", "motor", _days_ago(5), days_prev=10), _sample("T2", "motor", _days_ago(5), days_prev=20)]),
        _config())
    assert averages[0].avg_between_samples == 15


# ---- units: the primary row of the panel -------------------------------------------------------------

def _units(rows):
    return {unit["unit_id"]: unit for unit in sf.summarize_units(rows)}


def test_a_unit_with_four_mapped_components_three_overdue_reads_3_de_4():
    config = _config(mapping={"camion": {"motor": "A", "transmision": "B", "mando final": "C", "cubo": "A"}})
    rows = _rows([
        _sample("T1", "motor", _days_ago(36)),               # 240 %  solicitar
        _sample("T1", "transmision", _days_ago(40)),         # 133 %  solicitar
        _sample("T1", "mando final", _days_ago(100)),        # 167 %  solicitar
        _sample("T1", "cubo", _days_ago(3)),                 # 20 %   al día
    ], config)
    unit = _units(rows)["T1"]
    assert (unit["solicitar"], unit["total"]) == (3, 4)
    assert (unit["proxima"], unit["al_dia"], unit["sin_muestra"]) == (0, 1, 0)
    assert unit["status"] == sf.SOLICITAR


def test_unit_status_is_the_worst_component_status_in_the_documented_order():
    units = _units(_mixed())
    assert units["T1"]["status"] == sf.SOLICITAR          # beats everything
    assert units["T2"]["status"] == sf.SOLICITAR          # one overdue, one "Sin muestra"
    assert units["T3"]["status"] == sf.SIN_MUESTRA        # "Sin muestra" beats "Próxima a vencer"
    assert units["T4"]["status"] == sf.SIN_MUESTRA
    only_ok = _units(_rows([_sample("T9", "motor", _days_ago(2))]))
    assert only_ok["T9"]["status"] == sf.AL_DIA and only_ok["T9"]["total"] == 1


def test_mas_atrasado_is_the_overdue_component_with_the_highest_interval_consumed():
    unit = _units(_mixed())["T1"]
    assert unit["late_component"] == "motor"              # 240 % beats transmision's 133 %
    assert unit["late_days_to_due"] == -21 and unit["late_pct"] == 240


def test_mas_atrasado_without_overdue_is_the_component_nearest_to_expire_and_none_without_samples():
    rows = _rows([
        _sample("T1", "motor", _days_ago(13)),             # 2 days left (86 %)
        _sample("T1", "transmision", _days_ago(20)),       # 10 days left (67 %)
        _sample("T2", "motor", _days_ago(1)),
        _sample("T3", "cubo", _days_ago(1)),               # unmapped: T3 only has "Sin muestra" rows
    ])
    units = _units(rows)
    assert (units["T1"]["late_component"], units["T1"]["late_days_to_due"]) == ("motor", 2)
    assert units["T3"]["status"] == sf.SIN_MUESTRA and units["T3"]["total"] == 2   # motor and transmision, both missing
    assert units["T3"]["late_component"] is None and units["T3"]["late_days_to_due"] is None
    assert units["T3"]["latest_sample"] is None and units["T3"]["max_pct"] is None


def test_the_limit_day_is_the_most_overdue_component_and_reads_zero_days_to_due():
    unit = _units(_rows([_sample("T1", "motor", _days_ago(15))]))["T1"]
    assert unit["status"] == sf.SOLICITAR and unit["late_days_to_due"] == 0


def test_the_most_recent_sample_of_a_unit_and_its_age():
    unit = _units(_mixed())["T1"]
    assert unit["latest_sample"] == _days_ago(36).strftime("%Y-%m-%d") and unit["latest_days"] == 36
    left_right = _units(_rows([
        _sample("T1", "mando final izquierdo", _days_ago(30), normalized="mando final"),
        _sample("T1", "mando final derecho", _days_ago(10), normalized="mando final"),
    ]))["T1"]
    assert left_right["latest_days"] == 10 and left_right["total"] == 2


def test_default_unit_order_is_most_components_to_request_then_highest_interval_consumed():
    ordered = [unit["unit_id"] for unit in sf.summarize_units(_mixed())]
    assert ordered == ["T1", "T2", "T3", "T4", "T5", "T6"]   # 2, 1, then 86 %, 13 %, 3 % (T5 before T6)
    tie = sf.summarize_units(_rows([
        _sample("A", "motor", _days_ago(20)), _sample("B", "motor", _days_ago(40)), _sample("C", "motor", _days_ago(40))]))
    assert [u["unit_id"] for u in tie] == ["B", "C", "A"]     # all one overdue: 267 % = 267 % > 133 %; B before C


def test_unit_figures_follow_the_rows_they_are_given():
    rows = _mixed()
    overdue_only = _units(sf.filter_rows(rows, status=sf.SOLICITAR))
    assert set(overdue_only) == {"T1", "T2"}                  # a unit is listed when a component matches
    assert (overdue_only["T2"]["total"], overdue_only["T2"]["solicitar"]) == (1, 1)    # its Sin muestra row is out
    motor_only = _units(sf.filter_rows(rows, component="motor"))
    assert motor_only["T1"]["total"] == 1                       # its transmision rows are out ...
    assert motor_only["T5"]["status"] == sf.SIN_MUESTRA         # ... and T5's missing motor sample is a match
    assert sf.summarize_units(rows.iloc[0:0]) == []


def test_unit_column_sorts_keep_default_order_among_ties_and_units_without_a_value_last():
    rows = _rows([
        _sample("T1", "motor", _days_ago(36)), _sample("T2", "motor", _days_ago(13)),
        _sample("T3", "motor", _days_ago(2)), _sample("T4", "cubo", _days_ago(1)),    # T4: only "Sin muestra"
    ])
    units = sf.summarize_units(rows)
    ids = lambda column, ascending: [u["unit_id"] for u in sf.sort_units(units, column, ascending)]
    assert ids("unit_id", True) == ["T1", "T2", "T3", "T4"] and ids("unit_id", False) == ["T4", "T3", "T2", "T1"]
    assert ids("late", True) == ["T1", "T2", "T3", "T4"]      # most overdue first; the unit with none last ...
    assert ids("late", False) == ["T3", "T2", "T1", "T4"]     # ... in either direction
    assert ids("latest", False)[-1] == "T4" and ids("latest", True)[-1] == "T4"
    assert ids("latest", False)[:3] == ["T3", "T2", "T1"]     # most recent first
    assert ids("pending", False)[0] == "T1" and ids("pending", True)[-1] == "T1"
    assert ids("status", True)[0] == "T1"                      # urgency: Solicitar first
    assert ids("nonsense", False) == ids(None, True)           # an unknown column is the default order


def test_every_unit_column_can_be_sorted():
    units = sf.summarize_units(_mixed())
    for column in sf.UNIT_SORT_KEYS:
        for ascending in (True, False):
            assert len(sf.sort_units(units, column, ascending)) == len(units)


def test_data_as_of_is_the_latest_report_date():
    frame = pd.DataFrame([_sample("T1", "motor", "2026-01-01", report_date="2026-01-05"),
                          _sample("T2", "motor", "2026-03-01", report_date="2026-03-08 14:30")])
    assert sf.data_as_of(frame) == pd.Timestamp("2026-03-08")
    assert sf.data_as_of(frame.iloc[0:0]) is None


# ---- configuration -------------------------------------------------------------------------------

def test_changing_the_file_changes_the_result_without_a_restart(tmp_path):
    path = tmp_path / "freq.yaml"
    path.write_text("groups:\n  A: {days: 15}\nmapping:\n  camion:\n    motor: A\n", encoding="utf-8")
    first = sf.load_config(path)
    assert first.groups["A"].days == 15
    sample = [_sample("T1", "motor", _days_ago(20))]
    assert _one(_rows(sample, first), "T1", "motor")["status"] == sf.SOLICITAR

    path.write_text("groups:\n  A: {days: 45}\nmapping:\n  camion:\n    motor: A\n", encoding="utf-8")
    import os
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))   # coarse mtime clocks
    second = sf.load_config(path)
    assert second.groups["A"].days == 45
    assert _one(_rows(sample, second), "T1", "motor")["status"] == sf.AL_DIA


@pytest.mark.parametrize("raw", [
    None,
    {"groups": {}, "mapping": {}},
    {"groups": {"A": {"days": 0}}, "mapping": {}},
    {"groups": {"A": {"days": "x"}}, "mapping": {}},
    {"groups": {"A": {"days": 15}}, "thresholds": {"proxima_pct": 120, "vencida_pct": 100}, "mapping": {}},
    {"groups": {"A": {"days": 15}}, "mapping": {"camion": {"motor": "Z"}}},
])
def test_a_malformed_configuration_is_reported(raw):
    with pytest.raises(sf.FrequencyConfigError):
        sf.parse_config(raw)


def test_the_shipped_configuration_is_valid():
    config = sf.load_config()
    assert [g.days for g in config.ordered_groups()] == [15, 30, 60]
    assert (config.proxima_pct, config.vencida_pct) == (80, 100)
    assert config.mapping


# ---- a client's own rules: default group, component mapping, unit overrides ---------------------

def _client_config(overrides=None, **clients):
    return _config(
        mapping={"camion": {"motor": "A", "transmision": "B", "mando final": "C"}, "pala": {"motor": "A"}},
        clients=clients or {"acme": {"default_group": "B", "components": {"motor": "A", "transmision": "A"}}},
        overrides=overrides or [])


def _group(config, client, component, *, machine="camion", unit="U1", normalized=None):
    return config.group_for(client, sf.normalize_name(machine), sf.normalize_name(normalized or component),
                            unit, sf.normalize_name(component))


def test_a_client_default_group_covers_every_component_without_a_rule():
    config = _client_config()
    assert _group(config, "acme", "reductor") == "B"                      # not mapped anywhere: the default
    assert _group(config, "acme", "mando final", machine="pala") == "B"   # the default beats the global mapping...
    assert _group(config, "other", "mando final") == "C"                  # ...for that client only
    assert _group(config, "other", "reductor") is None                    # another client: not listed, not shown


def test_a_client_mapping_is_independent_of_the_machine_type_and_beats_the_global_mapping():
    config = _client_config()
    for machine in ("camion", "pala", "dozer", "anything"):
        assert _group(config, "acme", "motor", machine=machine) == "A"
    assert _group(config, "acme", "transmision") == "A"                  # global mapping says B
    assert _group(config, "other", "transmision") == "B"
    assert _group(config, "ACME", "motor") == "A"                         # the client is matched ignoring case


def test_a_client_mapping_matches_the_exact_component_name_only():
    config = _client_config()
    assert _group(config, "acme", "Transmisión ") == "A"                  # case, accents and spaces never separate names
    for longer in ("transmision swing trasera", "transmision propel derecha", "transmision crowd", "motor de giro"):
        assert _group(config, "acme", longer) == "B", longer             # no prefix or pattern matching


def test_a_client_mapping_reads_the_components_own_name_not_the_coarser_normalized_one():
    # ENEX's Gold folds every "transmision ..." into "transmision": only the component's own name tells them apart.
    config = _client_config()
    swing = config.group_for("acme", "camion", "transmision", "U1", "transmision swing trasera")
    plain = config.group_for("acme", "camion", "transmision", "U1", "transmision")
    assert (swing, plain) == ("B", "A")


def test_the_precedence_from_the_unit_down_to_the_global_mapping():
    config = _client_config(overrides=[
        {"componentNormalized": "reductor", "group": "C"},
        {"machineName": "camion", "componentNormalized": "reductor", "group": "A"},
        {"client": "acme", "machineName": "camion", "componentNormalized": "reductor", "group": "B"},
        {"client": "acme", "unitId": "U9", "componentNormalized": "reductor", "group": "C"},
    ])
    assert _group(config, "acme", "reductor", unit="U9") == "C"                          # client + unit + component
    assert _group(config, "acme", "reductor", unit="U1") == "B"                          # client + machine + component
    assert _group(config, "other", "reductor", unit="U1") == "A"                         # machine + component
    assert _group(config, "other", "reductor", machine="pala") == "C"                    # component alone
    assert _group(config, "other", "pesado", machine="pala") is None                     # nothing: not shown
    # the client mapping sits between machine + component and component alone; the unit wins over it
    config = _client_config(overrides=[
        {"componentNormalized": "motor", "group": "C"},
        {"machineName": "camion", "componentNormalized": "transmision", "group": "C"},
        {"client": "acme", "unitId": "U9", "componentNormalized": "motor", "group": "B"},
    ])
    assert _group(config, "acme", "motor") == "A"                    # client mapping beats component alone (C)
    assert _group(config, "acme", "transmision") == "C"              # machine + component beats the client mapping (A)
    assert _group(config, "acme", "motor", unit="U9") == "B"         # the unit beats the client mapping
    assert _group(config, "other", "motor", machine="pala") == "C"   # and the component override beats the global A


def test_unit_ids_are_matched_in_their_normalized_form():
    config = _client_config(overrides=[{"client": "acme", "unitId": "hlt-055", "componentNormalized": "motor", "group": "C"}])
    for spelling in ("HLT_055", "hlt-055", " HLT 055 "):
        assert config.group_for("acme", "camion", "motor", sf.normalize_unit_code(spelling) or "", "motor") == "C"
    assert config.group_for("acme", "camion", "motor", "HLT_056", "motor") == "A"


def test_a_group_override_can_carry_an_interval_too_and_a_unit_override_can_replace_one():
    config = _client_config(overrides=[
        {"client": "acme", "unitId": "U9", "componentNormalized": "motor", "group": "C", "hours": 700},
        {"client": "acme", "unitId": "U8", "componentNormalized": "motor", "days": 10},
    ])
    assert config.interval_for("C", "acme", "camion", "motor", "U9") == (60, 700)
    assert config.interval_for("A", "acme", "camion", "motor", "U8") == (10, None)
    assert config.interval_for("A", "acme", "camion", "motor", "U1") == (15, None)


@pytest.mark.parametrize("raw", [
    {"clients": "acme"},
    {"clients": {"acme": "B"}},
    {"clients": {"acme": {"default_group": "Z"}}},
    {"clients": {"acme": {"components": {"motor": "Z"}}}},
    {"clients": {"acme": {"components": ["motor"]}}},
    {"clients": {"acme": {"default": "B"}}},
    {"overrides": [{"unitId": "U1", "componentNormalized": "motor", "group": "Z"}]},
    {"overrides": [{"unitId": "U1", "group": "A"}]},                       # a group needs a component
    {"overrides": [{"unitId": "U1", "componentNormalized": "motor"}]},     # and something to change
])
def test_a_malformed_client_rule_or_group_override_is_reported(raw):
    with pytest.raises(sf.FrequencyConfigError):
        _config(**raw)


def _frame(*samples):
    frame = pd.DataFrame(list(samples))
    frame["daysSincePrevious"] = frame["daysSincePrevious"].astype("Int64")
    return frame


def test_a_client_default_lists_components_the_global_mapping_does_not_and_other_clients_do_not_get_them():
    config = _client_config()
    frame = _frame(_sample("U1", "reductor", _days_ago(10), machine="bomba"))
    assert _rows([_sample("U1", "reductor", _days_ago(10), machine="bomba")], config).empty    # no client given: not shown
    shown = sf.build_frequency_rows(frame, config, TODAY, client="acme")
    assert list(shown["group"]) == ["B"] and list(shown["group_days"]) == [30]
    assert sf.build_frequency_rows(frame, config, TODAY, client="other").empty


def test_a_client_with_only_a_default_group_still_builds_rows_without_a_global_mapping():
    config = _config(mapping={}, clients={"acme": {"default_group": "B"}})
    rows = sf.build_frequency_rows(_frame(_sample("U1", "x", _days_ago(40), machine="bomba")), config, TODAY, client="acme")
    assert list(rows["status"]) == [sf.SOLICITAR] and list(rows["group_days"]) == [30]


def test_a_missing_component_a_client_maps_gets_the_clients_group_in_sin_muestra():
    config = _client_config()
    rows = sf.build_frequency_rows(
        _frame(_sample("U1", "motor", _days_ago(5)), _sample("U1", "transmision", _days_ago(5)),
               _sample("U2", "motor", _days_ago(5))), config, TODAY, client="acme")
    missing = rows[rows["status"] == sf.SIN_MUESTRA].iloc[0]
    assert (missing["unit_id"], missing["component"], missing["group"], missing["group_days"]) == ("U2", "transmision", "A", 15)


# ---- ENEX, as shipped ------------------------------------------------------------------------------

def _enex(rows):
    """ENEX-like oil rows: (unit, machine, componentName, Gold's componentNameNormalized)."""
    frame = _frame(*[_sample(unit, name, _days_ago(10), machine=machine, normalized=normalized)
                     for unit, machine, name, normalized in rows])
    return sf.build_frequency_rows(frame, sf.load_config(), TODAY, client="enex")


def test_enex_components_resolve_to_the_groups_of_its_schedule():
    rows = _enex([
        ("D1", "dozer", "motor diesel", "motor diesel"), ("T1", "dump truck", "motor diesel", "motor diesel"),
        ("D1", "dozer", "motor diesel delantero", "motor diesel delantero"),
        ("D1", "dozer", "motor diesel trasero", "motor diesel trasero"),
        ("D1", "dozer", "TRANSMISIÓN", "transmision"), ("D1", "dozer", "CONVERTIDOR", "convertidor"),
        ("D1", "dozer", "SISTEMA HIDRÁULICO", "hidraulico"),
        ("D1", "dozer", "MANDO FINAL DERECHO", "mando final"), ("D1", "dozer", "MANDO FINAL IZQUIERDO", "mando final"),
        ("D1", "dozer", "DIFERENCIAL", "diferencial"),
        ("D1", "dozer", "TRANSMISIÓN SWING TRASERA", "transmision"),       # Gold folds it into "transmision"
        ("D1", "dozer", "TRANSMISION PROPEL DERECHA", "transmision"), ("D1", "dozer", "TRANSMISION CROWD", "transmision"),
        ("24_CON_001", "conveyor - other", "REDUCTOR", "reductor"),          # a plant component
        ("P1", "pump - other", "BOMBA NUEVA", "bomba nueva"),                # not in any list: the client default
    ])
    got = {(r["unit_id"], r["component"]): (r["group"], r["group_days"], r["group_hours"]) for _, r in rows.iterrows()}
    for key in [("D1", "motor diesel"), ("T1", "motor diesel"), ("D1", "motor diesel delantero"),
                ("D1", "motor diesel trasero"), ("D1", "TRANSMISIÓN"), ("D1", "CONVERTIDOR"), ("D1", "SISTEMA HIDRÁULICO")]:
        assert got[key] == ("A", 15, 250), key
    for key in [("D1", "MANDO FINAL DERECHO"), ("D1", "MANDO FINAL IZQUIERDO"), ("D1", "DIFERENCIAL"),
                ("D1", "TRANSMISIÓN SWING TRASERA"), ("D1", "TRANSMISION PROPEL DERECHA"), ("D1", "TRANSMISION CROWD"),
                ("24_CON_001", "REDUCTOR"), ("P1", "BOMBA NUEVA")]:
        assert got[key] == ("B", 30, 500), key
    assert set(rows["group"]) == {"A", "B"}                                   # the 60-day group is not used


def test_the_hydraulic_system_of_hlt055_and_wdz007_is_30_days_and_the_others_250_hours():
    rows = _enex([("HLT055", "dump truck", "SISTEMA HIDRÁULICO", "hidraulico"),
                  ("WDZ007", "dozer", "SISTEMA HIDRÁULICO", "hidraulico"),
                  ("HLT056", "dump truck", "SISTEMA HIDRÁULICO", "hidraulico"),
                  ("WDZ008", "dozer", "SISTEMA HIDRÁULICO", "hidraulico"),
                  ("HLT055", "dump truck", "MOTOR DIESEL", "motor diesel")])
    by = {(r["unit_id"], r["component"]): r["group"] for _, r in rows.iterrows()}
    assert by[("HLT055", "SISTEMA HIDRÁULICO")] == by[("WDZ007", "SISTEMA HIDRÁULICO")] == "B"
    assert by[("HLT056", "SISTEMA HIDRÁULICO")] == by[("WDZ008", "SISTEMA HIDRÁULICO")] == "A"
    assert by[("HLT055", "MOTOR DIESEL")] == "A"                              # only the hydraulic system is the exception
    hlt = rows[(rows["unit_id"] == "HLT055") & (rows["component"] == "SISTEMA HIDRÁULICO")].iloc[0]
    assert (hlt["group_days"], hlt["group_hours"]) == (30, 500)


def test_emin_keeps_its_intervals():
    rows = sf.build_frequency_rows(_frame(
        _sample("E1", "motor", _days_ago(10), machine="camion"),
        _sample("E1", "transmision", _days_ago(10), machine="camion"),
        _sample("E1", "mando final", _days_ago(10), machine="camion"),
        _sample("E1", "reductor", _days_ago(10), machine="camion")), sf.load_config(), TODAY, client="emin")
    assert {r["component"]: (r["group"], r["group_days"]) for _, r in rows.iterrows()} == {
        "motor": ("A", 15), "transmision": ("B", 30), "mando final": ("C", 60)}      # reductor: still not listed


def test_editing_the_client_rules_in_the_file_changes_the_result_without_code(tmp_path):
    import os

    path = tmp_path / "freq.yaml"
    path.write_text("groups:\n  A: {days: 15}\n  B: {days: 30}\nmapping: {}\n"
                    "clients:\n  acme:\n    default_group: B\n", encoding="utf-8")
    frame = _frame(_sample("U1", "reductor", _days_ago(20), machine="bomba"))
    first = sf.build_frequency_rows(frame, sf.load_config(path), TODAY, client="acme")
    assert list(first["status"]) == [sf.AL_DIA]                                # 20 of 30 days

    path.write_text("groups:\n  A: {days: 15}\n  B: {days: 30}\nmapping: {}\n"
                    "clients:\n  acme:\n    default_group: B\n    components:\n      reductor: A\n", encoding="utf-8")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    second = sf.build_frequency_rows(frame, sf.load_config(path), TODAY, client="acme")
    assert list(second["status"]) == [sf.SOLICITAR] and list(second["group_days"]) == [15]


def test_the_shipped_enex_rules_are_the_ones_of_the_schedule():
    config = sf.load_config()
    rules = config.rules_for("ENEX")
    assert rules.default_group == "B"
    assert rules.components == {name: "A" for name in (
        "motor diesel", "motor diesel delantero", "motor diesel trasero", "transmision", "convertidor",
        "sistema hidraulico")}
    assert sorted((o.unit, o.component, o.group) for o in config.overrides) == [
        ("HLT055", "hidraulico", "B"), ("WDZ007", "hidraulico", "B")]
    assert config.rules_for("emin") == sf.ClientRules()

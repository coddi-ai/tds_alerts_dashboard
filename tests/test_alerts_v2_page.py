"""Alerts V2 (spec 2): the Alertas page end to end on a synthetic V2 world, and the consumers that read it.

Vista General: totals reconcile across the KPIs, the treemap, the weekly bars and the unit bars; the filters work.
Vista Detallada: header, technique badges, analysis boxes, both evidence sections, sub-tabs, "No disponible".
Consumers: Resumen > Unidad, Hot Sheet, Menace Control, fleet status and Campbell AI read V2 for the released
clients; the alert e-mail keeps reading V1 (mailing Spec 1, change 4). With the switch off nothing changes.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pandas as pd
import pytest

from dashboard.callbacks import alerts_callbacks as callbacks
from src.data import loaders
from src.data.alerts_v2 import detail as v2_detail, frame as v2_frame

from tests import alerts_v2_support as sup

REPO = Path(__file__).resolve().parents[1]
RANGE = ("2026-11-01", "2026-11-30")


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = sup.build_world(tmp_path, monkeypatch)
    sup.clear_caches()
    callbacks._cached_alert_catalog.cache_clear()
    return world


def texts(node, out=None):
    """Every string in a Dash component tree, in order."""
    out = [] if out is None else out
    if isinstance(node, (list, tuple)):
        for item in node:
            texts(item, out)
    elif hasattr(node, "children"):
        texts(node.children, out)
    elif isinstance(node, str):
        out.append(node)
    return out


def page_text(node) -> str:
    return " | ".join(part.strip() for part in texts(node) if part.strip())


def kpis(stats) -> list:
    """The three numbers of the KPI cards (Total, Unidades, Multitécnicas)."""
    values = []

    def walk(node):
        if isinstance(node, (list, tuple)):
            for item in node:
                walk(item)
        elif type(node).__name__ == "H2":
            values.append(int(str(node.children).replace(",", "")))
        elif hasattr(node, "children"):
            walk(node.children)

    walk(stats)
    return values


def treemap_total(figure) -> int:
    tree = figure.data[0]
    return sum(value for value, parent in zip(tree.values, tree.parents) if parent == "")


def treemap_leaves(figure) -> dict:
    tree = figure.data[0]
    parents = set(tree.parents)
    return {tree.ids[i]: (tree.labels[i], tree.values[i]) for i in range(len(tree.ids)) if tree.ids[i] not in parents}


def bar_total(figure) -> int:
    return int(sum(sum(trace.y) for trace in figure.data if trace.type == "bar"))


def general(filters=None):
    return callbacks.update_general_tab("cda", RANGE[0], RANGE[1], filters or {})


# ----------------------------------------------------------------------------- Vista General
def test_every_number_of_the_general_view_adds_up_to_the_same_total(world):
    unit_chart, week_chart, treemap, stats, table, caption = general()
    assert kpis(stats) == [6, 2, 1], "6 alerts, 2 units, 1 multi-technique"
    assert treemap_total(treemap) == 6
    assert sum(value for _, value in treemap_leaves(treemap).values()) == 6, "every alert is in exactly one leaf"
    assert bar_total(week_chart) == 6
    assert bar_total(unit_chart) == 6
    assert caption.startswith("Mostrando 6 alertas de 2 unidades")


def test_the_unit_bars_still_add_up_with_the_others_bar(world, monkeypatch):
    monkeypatch.setattr(callbacks.settings, "alert_unit_chart_max_bars", 1)
    monkeypatch.setattr(callbacks.settings, "alert_unit_chart_target_pct", 0.1)
    unit_chart = general()[0]
    labels = [x for trace in unit_chart.data if trace.type == "bar" for x in trace.x]
    assert any("Otra" in str(label) for label in labels)
    assert bar_total(unit_chart) == 6


def test_the_treemap_has_four_levels_gatillo_sistema_subsistema_signal(world):
    tree = general()[2].data[0]
    by_id = {tree.ids[i]: (tree.labels[i], tree.parents[i], tree.values[i]) for i in range(len(tree.ids))}
    roots = {label: value for label, parent, value in by_id.values() if parent == ""}
    assert roots == {"Telemetría (4)": 4, "Aceite (2)": 2}, "a cell with children carries its count in its header"
    depth = lambda node_id: node_id.count("/") + 1
    name = lambda node_id: re.sub(r" \(\d+\)$", "", by_id[node_id][0])
    assert max(depth(node_id) for node_id in by_id) == 4
    assert {name(i) for i in by_id if depth(i) == 3} >= {"Refrigeración", "Transmisión", "Motor", "Sin subsistema"}
    systems_under_telemetry = {name(i) for i in by_id if depth(i) == 2 and by_id[i][1] == "0"}
    assert systems_under_telemetry == {"Motor", "Tren de fuerza"}


def test_a_multitechnique_alert_counts_once_in_the_treemap(world):
    tree = general()[2].data[0]
    assert sum(1 for label in tree.labels if label == "Contaminación") == 1
    assert dict(zip(tree.labels, tree.values))["Contaminación"] == 1
    assert treemap_total(general()[2]) == len(frame_ids())


def frame_ids():
    return loaders.load_alerts_for_scope("cda")["FusionID"].tolist()


@pytest.mark.parametrize("filters,expected", [
    ({"gatillo": "OIL"}, 2),
    ({"gatillo": "TELEMETRY"}, 4),
    ({"system": "Tren de fuerza"}, 1),
    ({"unit": ["T_20"]}, 3),
    ({"gatillo": "TELEMETRY", "unit": ["T_20"]}, 2),
])
def test_filters_narrow_the_kpis_the_table_and_the_caption_together(world, filters, expected):
    _, week_chart, treemap, stats, table, caption = general(filters)
    assert kpis(stats)[0] == expected
    assert bar_total(week_chart) == expected
    assert f"Mostrando {expected} alertas" in caption
    assert len(table.data) == expected, "the table lists exactly the alerts the KPIs count"


def test_each_trigger_is_a_frame_in_its_own_colour_and_no_other_cell_uses_it(world):
    from dashboard.components.alerts_v2_general import GATILLO_COLORS

    tree = general()[2].data[0]
    roots = {tree.labels[i]: (tree.marker.colors[i], tree.textfont.color[i]) for i in range(len(tree.ids)) if tree.parents[i] == ""}
    assert roots == {"Telemetría (4)": ("#1d4ed8", "#ffffff"), "Aceite (2)": ("#facc15", "#1a252f")}, "blue with white text, yellow with dark text"
    others = {tree.marker.colors[i] for i in range(len(tree.ids)) if tree.parents[i] != ""}
    assert not others & set(GATILLO_COLORS.values()), "the trigger colours are used on the frame and header band only"
    assert tree.texttemplate == "%{text}" and "Telemetría (4)" in tree.text and "Aceite (2)" in tree.text


def test_a_system_keeps_its_fixed_colour_under_both_triggers(world):
    tree = general()[2].data[0]
    colours = {}
    for i in range(len(tree.ids)):
        if tree.ids[i].count("/") == 1:      # system level: "0/1" ...
            colours.setdefault(re.sub(r" \(\d+\)$", "", tree.labels[i]), set()).add(tree.marker.colors[i])
    assert all(len(found) == 1 for found in colours.values()), colours


def test_the_treemap_keeps_every_cell_while_a_selection_fades_the_rest(world):
    whole = treemap_total(general()[2])
    selected = general({"gatillo": "OIL"})[2]
    assert treemap_total(selected) == whole == 6, "a selection never removes cells"


def test_the_table_has_the_eight_columns_and_the_report_date_on_oil_rows(world):
    from dashboard.components.alerts_v2_general import TABLE_COLUMNS, v2_table_rows

    assert TABLE_COLUMNS == ("Fecha", "Unidad", "Fuente", "Gatillo", "Sistema", "Subsistema", "Señal / Anomalía", "Diagnóstico")
    rows = {row["id"]: row for row in v2_table_rows(loaders.load_alerts_for_scope("cda"))}
    assert rows["al_oil_eng"]["Fecha"] == "09/11/2026\nInforme 09/11/2026", "oil: the date and the report date"
    assert rows["al_sig_eng"]["Fecha"] == "10/11/2026 11:00", "telemetry: local date and time"
    assert rows["al_sig_late"]["Fecha"].startswith("11/11/2026"), "the Chile day, not the UTC one"
    assert rows["al_sig_trans"]["Sistema"] == "Tren de fuerza" and rows["al_sig_trans"]["Subsistema"] == "Transmisión"
    assert rows["al_sig_eng"]["Subsistema"] == "Refrigeración"
    assert rows["al_sig_late"]["Subsistema"] == "Sin subsistema"
    assert rows["al_oil_eng"]["Gatillo"] == "Aceite" and rows["al_sig_eng"]["Gatillo"] == "Telemetría"
    assert rows["al_sig_late"]["Señal / Anomalía"] and rows["al_oil_eng"]["Señal / Anomalía"] == "Desgaste de metales"
    assert rows["al_oil_eng"]["Diagnóstico"] == "summary al_oil_eng", "no analysis: the alert's summary"
    assert rows["al_sig_eng"]["Diagnóstico"].startswith("La temperatura del refrigerante superó")
    assert "Comprobaciones" not in rows["al_sig_eng"]["Diagnóstico"] and "Limitaciones" not in rows["al_sig_eng"]["Diagnóstico"]


def test_a_failed_analysis_is_never_shown(world):
    from dashboard.components.alerts_v2_general import v2_table_rows

    rows = {row["id"]: row for row in v2_table_rows(loaders.load_alerts_for_scope("cda"))}
    assert rows["al_failed_ai"]["Diagnóstico"] == "summary al_failed_ai"
    for row in rows.values():
        assert "FAILED" not in str(row["Diagnóstico"]) and "boom" not in str(row["Diagnóstico"])


def test_the_selected_row_summary_follows_the_same_rule_as_the_table(world):
    from dashboard.components.alerts_v2_general import v2_table_rows

    rows = {row["id"]: row for row in v2_table_rows(loaders.load_alerts_for_scope("cda"))}
    shown = page_text(callbacks.render_selected_alert_summary({"row_id": "al_sig_eng"}, [rows["al_sig_eng"]]))
    assert "La temperatura del refrigerante superó" in shown and "Revisar el nivel de refrigerante" in shown
    assert "Limitaciones" not in shown and "Acción" not in shown


# ----------------------------------------------------------------------------- Vista Detallada: the list
def test_gatillo_and_multitecnica_filters_narrow_the_alert_list(world):
    base = dict(units=None, sistemas=None, start_date="2026-01-01", has_tribology="all", client="cda", current_value=None)
    everything = callbacks.filter_alert_dropdown_by_criteria(**base)
    assert len(everything) == 6
    oil = callbacks.filter_alert_dropdown_by_criteria(**base, gatillo="OIL")
    telemetry = callbacks.filter_alert_dropdown_by_criteria(**base, gatillo="TELEMETRY")
    assert {o["value"] for o in oil} == {"al_oil_eng", "al_multi"} and len(telemetry) == 4
    only_multi = callbacks.filter_alert_dropdown_by_criteria(**base, multi="yes")
    not_multi = callbacks.filter_alert_dropdown_by_criteria(**base, multi="no")
    assert [o["value"] for o in only_multi] == ["al_multi"] and len(not_multi) == 5
    both = callbacks.filter_alert_dropdown_by_criteria(**base, gatillo="OIL", multi="yes")
    assert [o["value"] for o in both] == ["al_multi"]


def test_the_dropdown_option_of_an_oil_alert_has_a_date_not_a_time(world):
    options = {o["value"]: o["label"] for o in callbacks._alert_dropdown_options(loaders.load_alerts_for_scope("cda"))}
    assert options["al_oil_eng"].startswith("al_oil_eng | 2026-11-09 | T_20")
    assert options["al_sig_eng"].startswith("al_sig_eng | 2026-11-10 11:00 | T_18")


def test_the_tribology_filter_is_gone_from_the_v2_layout(world):
    from dashboard.tabs import tab_alerts_detail

    ids = []

    def walk(node):
        if isinstance(node, (list, tuple)):
            for item in node:
                walk(item)
            return
        if getattr(node, "id", None):
            ids.append(node.id)
        if hasattr(node, "children"):
            walk(node.children)

    walk(tab_alerts_detail.create_layout())
    assert "detail-filter-gatillo" in ids and "detail-filter-multi" in ids
    assert "detail-filter-source" not in ids


# ----------------------------------------------------------------------------- Vista Detallada: one alert
def detail(client: str, alert_id: str) -> str:
    return page_text(callbacks.update_detail_view(alert_id, client, None))


def test_header_of_a_telemetry_alert(world):
    shown = detail("cda", "al_sig_eng")
    assert "Alerta al_sig_eng | Unidad | T_18 | Sistema | Motor | Subsistema | Refrigeración | Fecha | 10/11/2026 11:00 | Gatillo | Telemetría" in shown
    assert "Telemetría (gatillo): Anormal | Aceite: Sin muestra" in shown, "the trigger's badge carries the (gatillo) mark"
    assert "Señal gatillo | Temperatura de refrigerante" in shown


def test_header_of_an_oil_alert_has_the_report_date_and_the_anomaly_callout(world):
    shown = detail("cda", "al_oil_eng")
    assert "Fecha | 09/11/2026 · informe 09/11/2026 | Gatillo | Aceite" in shown
    assert "Aceite (gatillo): Alerta | Telemetría: Sin datos" in shown
    assert "Anomalía gatillo | Desgaste de metales" in shown


def test_the_trigger_evidence_section_comes_first(world):
    telemetry_alert = detail("cda", "al_sig_eng")
    assert telemetry_alert.index("Evidencia de Telemetría") < telemetry_alert.index("Análisis de Aceite")
    oil_alert = detail("cda", "al_oil_eng")
    assert oil_alert.index("Análisis de Aceite") < oil_alert.index("Evidencia de Telemetría")
    multi = detail("cda", "al_multi")
    assert multi.index("Análisis de Aceite") < multi.index("Evidencia de Telemetría"), "an oil-triggered multi-technique alert"
    for text in (telemetry_alert, oil_alert, multi):
        assert "Evidencia de Telemetría" in text and "Análisis de Aceite" in text, "both sections are always shown"


def test_technique_badges_never_say_normal_for_the_trigger_and_say_sin_datos_when_nothing_is_known(world):
    assert "Telemetría (gatillo): Anormal" in detail("cda", "al_sig_eng")
    shown = detail("cda", "al_failed_ai")
    assert "Telemetría (gatillo): Alerta" in shown, "no status row on its day, severity LOW: Alerta, never Normal / Sin datos"
    assert "Telemetría (gatillo): Normal" not in shown and "Telemetría (gatillo): Sin datos" not in shown
    oil_only = detail("cda", "al_oil_eng")
    assert "Telemetría: Sin datos" in oil_only and "Evidencia de Telemetría | Telemetría: Sin datos" in oil_only


def test_a_telemetry_alert_with_a_normal_oil_sample_says_ultima_muestra_normal(world):
    # T_18's transmission: the last sample reported by the alert day (S-090, 2026-11-01) is Normal.
    shown = detail("cda", "al_sig_trans")
    assert "Telemetría (gatillo): Alerta | Aceite, última muestra: Normal" in shown
    assert "Análisis de Aceite | Última muestra: Normal | ID Muestra: S-090" in shown
    assert "muestra gatillo" not in shown, "the sample was not the alert's trigger"


def test_analysis_boxes(world):
    shown = detail("cda", "al_sig_eng")
    assert "Análisis Inteligente | Diagnóstico | La temperatura del refrigerante superó el límite condenatorio." in shown
    assert "Comprobaciones recomendadas | Revisar el nivel de refrigerante | Inspeccionar el radiador" in shown
    for gone in ("Causa probable", "Acción", "Limitaciones", "Hechos observados"):
        assert gone not in shown
    no_headers = detail("emin", "al_emin_evt")
    assert "Diagnóstico | Texto libre sin secciones" in no_headers and "Comprobaciones recomendadas | No disponible" in no_headers
    fallback = detail("cda", "al_oil_eng")
    assert "Diagnóstico | summary al_oil_eng | Comprobaciones recomendadas | No disponible" in fallback


def test_the_english_interface_shows_the_spanish_analysis(world):
    from src.i18n import forced_language

    with forced_language("en"):
        shown = detail("cda", "al_sig_eng")
    assert "La temperatura del refrigerante superó el límite condenatorio." in shown
    assert "English text" not in shown


def test_maintenance_evidence_by_client(world):
    cda = detail("cda", "al_sig_eng")
    assert "Evidencia de Mantenimiento | No disponible" in cda, "CDA alerts carry no maintenance week"
    emin = detail("emin", "al_emin_evt")
    assert "Evidencia de Mantenimiento" in emin and "No disponible: las alertas de este cliente no traen" not in emin
    assert "Aceite: No aplica" in emin and "No aplica: este cliente no tiene datos de aceite." in emin, "EMIN has no oil file here"


def test_telemetry_signal_alert_has_both_sub_tabs_and_the_limit_levels(world):
    page = callbacks.update_detail_view("al_sig_eng", "cda", None)
    shown = page_text(page)
    # Evidence spec: "Tendencia" opens on "Momento de la alerta" and offers "Largo plazo"; criticality has its own tab.
    assert "Momento de la alerta · 90 min antes y 10 min después" in shown and "Largo plazo · últimos 30 días hasta la fecha de la alerta" in shown
    assert "Estado de los límites: Operación" in shown
    assert "Disparo: 63 % de la última hora sobre el límite condenatorio (umbral 30 %). Peak: 109." in shown
    assert "Zona Alerta" in shown and "Zona Crítico" in shown
    labels = {getattr(node, "label", None) for node in _walk(page)}
    assert {"Tendencia", "Análisis de criticidad"} <= labels and "Ventana de la alerta" not in labels
    buttons = [node for node in _walk(page) if getattr(node, "id", None) in ("alert-v2-ev-btn-moment", "alert-v2-ev-btn-long")]
    assert len(buttons) == 2, "the segmented control: Momento de la alerta | Largo plazo"


def _walk(node):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
    elif hasattr(node, "children") or hasattr(node, "id"):
        yield node
        yield from _walk(getattr(node, "children", None))


def test_missing_limits_say_so_instead_of_drawing_another_version(world):
    path = world.telemetry_dir() / "gold" / "limits" / "limits_version=v1" / "limits.parquet"
    path.rename(path.with_name("moved.parquet"))
    sup.clear_caches()
    shown = detail("cda", "al_sig_eng")
    assert "Límites no disponibles" in shown and "versión de límites v1" in shown
    assert "Estado de los límites" not in shown, "no limit state is announced when there are no limits"
    assert "Zona Alerta" not in shown and "Zona Crítico" not in shown, "no limit zone is drawn or explained"
    assert "Lectura en estado Operación" in shown, "the line is still drawn, in the fixed state"


def test_the_criticality_chart_has_two_colours_lighter_before_the_last_seven_days(world):
    from dashboard.components import alerts_v2_evidence_figures as figs
    from src.data.alerts_v2 import evidence as evid

    data = evid.criticality(v2_detail.load_context("cda", _alert_row("al_sig_eng")), 30)
    figure = figs.criticality_figure(data, 30, data.days[-1])
    bars = [trace for trace in figure.data if trace.type == "bar"]
    assert len(bars) == 2
    yellow, red = (list(trace.marker.color) for trace in bars)
    assert yellow[-1] == figs.LINE_ALERT and red[-1] == figs.LINE_CRITICAL, "the last 7 days in the full colours"
    assert yellow[0] != figs.LINE_ALERT and red[0] != figs.LINE_CRITICAL and yellow[0] != red[0], "the days before in lighter shades"
    assert len(set(yellow)) == 2 and len(set(red)) == 2
    assert len(yellow) == len([flag for flag in data.no_data if not flag]), "a no-data day has no bar"


def _alert_row(alert_id, client="cda"):
    frame = v2_frame.alert_frame(client)
    return frame[frame["FusionID"] == alert_id].iloc[0]


def test_oil_trigger_window_says_so_when_the_component_has_no_signals_in_the_window(world):
    shown = detail("cda", "al_oil_eng")
    assert "Sin pre-alertas de telemetría en la ventana." in shown
    assert "Sin datos de minuto para este período." in shown


def test_oil_triggered_alert_with_corroboration_puts_the_corroborating_signal_first(world):
    shown = detail("cda", "al_multi")
    assert "Corroborado por telemetría" in shown and "Temperatura del refrigerante" in shown


def test_a_client_without_minute_data_has_an_empty_trend_and_event_counts(world):
    shown = detail("emin", "al_emin_evt")
    assert "Este cliente no tiene datos de telemetría por minuto: en lugar de la tendencia se muestran los eventos de la unidad." in shown
    # Spec 4 (B-4): without minute data the "Tendencia" is the unit's event timeline, not an empty box.
    assert "Línea de tiempo de eventos" in shown and "Momento de la alerta | Largo plazo" not in shown
    assert "Análisis de criticidad · por día" in shown and "Eventos del equipo por día y severidad, últimos 30 días" in shown
    from dashboard.components import alerts_v2_evidence as evw

    body = page_text(evw.criticality_body(v2_detail.load_context("emin", _alert_row("al_emin_evt", "emin")), 30))
    assert "Últimos 7 días | 100,0 % | de los eventos, severidad media o alta" in body
    assert "28 días previos" in body and "Eventos por día" in body


def test_later_information_is_a_note(world):
    shown = detail("cda", "al_sig_eng")
    assert "Información posterior a la alerta · 20/11/2026: telemetría Alerta. No cambia el estado de arriba." in shown
    assert "Telemetría (gatillo): Anormal" in shown, "the badge does not move"


def test_a_section_that_fails_does_not_take_the_page_down(world, monkeypatch):
    from dashboard.components import alerts_v2_detail as ui

    def boom(*args, **kwargs):
        raise RuntimeError("nope")

    from dashboard.components import alerts_v2_evidence as evw

    monkeypatch.setattr(evw, "moment_view", boom)
    shown = detail("cda", "al_sig_eng")
    assert "No se pudo mostrar la sección" in shown and "Análisis Inteligente" in shown


# ----------------------------------------------------------------------------- consumers of the V2 alerts
def test_resumen_unidad_reads_the_v2_alerts(world):
    from dashboard.components import unit_summary_content as summary

    unit_df, first_week, last_week, reference, is_fallback = summary._alerts_window("cda", "T_18")
    assert sorted(unit_df["FusionID"]) == ["al_multi", "al_sig_eng", "al_sig_trans"]
    assert summary._alerts_data_date("cda") == pd.Timestamp("2026-11-13 13:00")


def test_hot_sheet_and_menace_control_read_the_v2_alerts(world):
    from dashboard.callbacks import hot_sheet_callbacks, menace_control_callbacks

    alerts = loaders.load_alerts_since("cda", pd.Timestamp("2026-11-01"))
    oil = loaders.load_oil_classified("cda")
    hot = hot_sheet_callbacks.get_hot_sheet_data(alerts, oil, alert_units=loaders.load_alert_units("cda"))
    assert not hot.empty
    equipment = menace_control_callbacks.get_equipment_status_data(alerts, oil, days=400)
    assert set(equipment.iloc[:, 0]) >= {"T_18", "T_20"}
    assert not menace_control_callbacks.get_critical_systems_data(alerts, oil, days=400).empty


def test_fleet_status_reads_the_v2_alerts(world):
    from src.data import fleet_status

    assert len(fleet_status._recent_alerts("cda")) in (0, 6)   # the window is trailing: the fixture is dated 2026-11
    counts = fleet_status._alerts_window_counts("cda")
    assert isinstance(counts, dict)
    assert set(fleet_status._alerts_source_units("cda").values()) == {"T_18", "T_20"}


def test_the_alert_e_mail_keeps_reading_v1_while_v2_is_on(world, caplog):
    """Mailing Spec 1, change 4: the mails read V1 until decision D-14. This world has V2 alerts only, so the mail
    finds no V1 partitions and stops as "data unavailable" instead of mailing the V2 alerts."""
    from src.mailing import alert_summary
    from src.mailing.alerts_v1 import V2_WARNING
    from src.mailing.errors import MailingError

    with caplog.at_level(logging.WARNING), pytest.raises(MailingError):
        alert_summary.load_period_records("cda", pd.Timestamp("2026-11-01").date(), pd.Timestamp("2026-11-30").date())
    assert any(V2_WARNING in record.getMessage() for record in caplog.records)


def test_campbell_ai_reads_the_v2_alerts(world):
    from src.campbell_ai.data import DashboardDataRepository

    repo = DashboardDataRepository(world.root)
    path = repo.dataset_path("alerts", "cda")
    assert path == world.alerts_dir()
    frame = repo.load("alerts", "cda")
    assert len(frame) == 6 and {"alert_type", "trigger_source", "subsistema"} <= set(frame.columns)
    answer = json.loads(repo.query_alerts("cda", days=3650, limit=3))
    assert answer["total"] == 6


def test_the_freshness_of_the_alerts_follows_the_v2_files(world):
    from src.data import catalog

    availability = catalog._build_client_availability_uncached("cda")
    probe = availability["alerts_consolidated"]
    assert probe.status == "available" and Path(probe.path) == world.alerts_dir() / "alerts.parquet"


def test_production_is_unchanged_while_the_switch_is_off(tmp_path, monkeypatch):
    sup.build_world(tmp_path, monkeypatch, enabled=False)
    sup.clear_caches()
    from dashboard.tabs import tab_alerts_general
    from src.data import catalog
    from src.data.alerts_v2 import config

    assert not config.active("cda") and not tab_alerts_general._v2_page()
    assert not callbacks._v2_page("cda")
    assert loaders.client_has_alert_partitions("cda") is False, "no weekly partitions in the fixture: legacy reads nothing"
    assert loaders.load_alerts_for_scope("cda").empty
    probe = catalog._build_client_availability_uncached("cda")["alerts_consolidated"]
    assert "alerts_a" not in str(probe.path), "the freshness probe does not look at V2 files"


# ----------------------------------------------------------------------------- texts
def _catalog(language: str) -> dict:
    return json.loads((REPO / "src" / "i18n" / "locales" / f"{language}.json").read_text(encoding="utf-8"))


def test_every_alerts_v2_key_the_code_uses_exists_in_both_catalogs():
    es, en = _catalog("es"), _catalog("en")
    used = set()
    pattern = re.compile(r"""\bt(?:_or)?\(\s*f?["'](alerts_v2\.[a-z_{}A-Z.]+)["']""")
    for path in list((REPO / "dashboard").rglob("*.py")) + list((REPO / "src").rglob("*.py")):
        used.update(pattern.findall(path.read_text(encoding="utf-8", errors="ignore")))
    dynamic = {
        "alerts_v2.level_{level}": [f"alerts_v2.level_{x}" for x in ("marginal", "condemning", "critical", "warn", "crit", "unknown")],
        "alerts_v2.severity_{severity}": [f"alerts_v2.severity_{x}" for x in ("low", "medium", "high")],
        "alerts_v2.subsystem_{raw.lower()}": [f"alerts_v2.subsystem_{x}" for x in (
            "cooling", "ecu", "lubrication", "intake", "cylinders", "exhaust", "turbo")],
    }
    expanded = set()
    for key in used:
        if "{" in key:
            expanded.update(dynamic.get(key, []))
        else:
            expanded.add(key)
    assert expanded, "the scan found no key: the pattern is stale"
    missing = sorted(key for key in expanded if key not in es or key not in en)
    assert missing == []
    assert {key for key in es if key.startswith("alerts_v2.")} == {key for key in en if key.startswith("alerts_v2.")}


def test_no_alerts_v2_text_is_empty_and_english_differs_from_spanish_where_it_should():
    es, en = _catalog("es"), _catalog("en")
    for key, value in es.items():
        if key.startswith("alerts_v2."):
            assert isinstance(value, str) and value.strip(), key
            assert isinstance(en[key], str) and en[key].strip(), key
    assert en["alerts_v2.tab_window"] != es["alerts_v2.tab_window"]

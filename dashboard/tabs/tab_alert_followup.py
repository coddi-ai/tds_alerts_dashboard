"""Seguimiento de alertas: page layout and the renderers of its screens.

Static layout (``create_layout``): header, freshness strip, Operador field, the Revisión / Resumen tabs, the filter bar, the
response form and the Resumen filters all exist from the start; callbacks (``dashboard/callbacks/alert_followup_callbacks.py``)
only fill the regions marked "dynamic" and prefill the form. The renderers here are pure functions of a ``Review``
(``src/data/alert_followup_model.py``) and of the review ``Reference``, so they are testable without a browser.

Screens (UI v2 spec §2.B): 1 the meeting list (scope, KPI tiles, filters, unit cards) · 2 a unit (left list of units, ONE table
of its alertas with quick answers) · 3 an alerta (left list of the unit's alertas, evidence, compact form, sticky save bar) ·
Resumen (as-of KPIs, charts, table, Excel; unchanged but for the unit status).
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import quote

import dash
import dash_bootstrap_components as dbc
from dash import dcc, html

from dashboard.components.followup_widgets import (
    answer_icon,
    answer_label,
    class_label,
    class_pill,
    delta_badge,
    empty_state,
    fmt_date,
    fmt_day,
    hbar,
    informed_tag,
    kpi_tile,
    legend,
    local_text,
    nav_button,
    new_badge,
    new_tag,
    progress_bar,
    role_label,
    source_chip,
    stacked_bar,
    status_chip,
    status_label,
)
from src.data import alert_followup_config as config
from src.data import alert_followup_freshness as freshness
from src.data import alert_followup_model as model
from src.data import alert_followup_store as store
from src.data import alert_followup_unit_status as unit_status
from src.data import alert_followup_view as view
from src.data.alert_followup_config import (
    ALERTA,
    ANORMAL,
    MAX_TEXT_CHARS,
    QUALITY_CLARITY,
    QUALITY_REAL,
    STATUS_CON_ACCION,
    STATUS_EN_EVALUACION,
    STATUS_NO,
    STATUS_ORDER,
    STATUS_SIN_RESPUESTA,
)
from src.i18n import t
from src.mailing import config as env_config
from src.utils.dash_ids import id_text

# --------------------------------------------------------------------------- ids shared with the callbacks

IDS = {
    "tab_review": "fu-tab-review", "tab_summary": "fu-tab-summary", "tab_badge": "fu-tab-badge",
    "tab_store": "fu-tab-store", "nav_store": "fu-nav-store", "filters_store": "fu-filters-store",
    "refresh_store": "fu-refresh-store", "operator_store": "fu-operator-store", "operator_input": "fu-operator-input",
    "event_store": "fu-event-store", "download": "fu-download", "toast": "fu-toast", "strip": "fu-source-status",
    "review_panel": "fu-review-panel", "summary_panel": "fu-summary-panel",
    "screen1": "fu-screen1", "screen23": "fu-screen23",
    "s1_kpis": "fu-s1-kpis", "s1_head": "fu-s1-head", "s1_note": "fu-s1-note", "s1_cards": "fu-s1-cards", "s1_empty": "fu-s1-empty",
    "search": "fu-search", "search_side": "fu-search-side", "search_wrap": "fu-search-wrap",
    "cls": "fu-cls", "source": "fu-source", "source_field": "fu-source-field", "system": "fu-system",
    "left_caption": "fu-left-caption", "left_list": "fu-left-list", "left_foot": "fu-left-foot",
    "unit_head": "fu-unit-head", "detail_top": "fu-detail-top", "form_wrap": "fu-form-wrap", "detail_bottom": "fu-detail-bottom",
    "answer": "fu-form-answer", "action": "fu-form-action", "result": "fu-form-result", "responsible": "fu-form-responsible",
    "followup": "fu-form-followup", "real": "fu-form-real", "clarity": "fu-form-clarity", "improve": "fu-form-improve",
    "save": "fu-form-save", "save_next": "fu-form-save-next", "cancel": "fu-form-cancel", "form_error": "fu-form-error",
    "form_footer": "fu-form-footer", "form_version": "fu-form-version", "apply_wrap": "fu-form-apply-wrap",
    "apply_others": "fu-form-apply-others", "form_title": "fu-form-title",
    "sum_date": "fu-sum-date", "sum_compare": "fu-sum-compare", "sum_cls": "fu-sum-cls", "sum_source": "fu-sum-source",
    "sum_kpis": "fu-sum-kpis", "sum_charts": "fu-sum-charts", "sum_table": "fu-sum-table", "sum_search": "fu-sum-search",
    "sum_download": "fu-sum-download", "sum_helper": "fu-sum-helper",
}

QUICK_TYPE = "fu-quick"          # pattern-matching type of the Sí / En evaluación / No buttons of a row

DEFAULT_NAV = {"unit": None, "item": None, "bulk": False, "all_ev": False}
DEFAULT_FILTERS = {"q": "", "cls": view.ALL, "source": view.ALL, "system": view.ALL, "scope": view.DEFAULT_SCOPE, "kpi": None}
FOLLOWUP_NONE = "none"          # dbc.Select cannot show an option whose value is "", so "no status" is spelled "none" in the page


# --------------------------------------------------------------------------- small helpers


def alerts_link(alert_id: str) -> str:
    path = "/monitoring/alerts"
    try:
        path = dash.get_relative_path(path)
    except Exception:  # noqa: BLE001 - outside a running app (tests)
        pass
    return f"{path}?alert={quote(str(alert_id))}"


def source_name(source: str) -> str:
    return t(view.source_tag_key(source))


def _plural(n: int, one: str, many: str) -> str:
    return t(one) if n == 1 else t(many, count=n)


def units_phrase(n: int) -> str:
    return _plural(n, "alert_followup.n_units_one", "alert_followup.n_units_many")


def alerts_phrase(n: int) -> str:
    return _plural(n, "alert_followup.n_alerts_one", "alert_followup.n_alerts_many")


def answered_phrase(n: int) -> str:
    return _plural(n, "alert_followup.n_answered_one", "alert_followup.n_answered_many")


def pending_phrase(n: int) -> str:
    return _plural(n, "alert_followup.pending_one", "alert_followup.pending_many")


def row_counts_text(row: model.UnitRow) -> str:
    """"5 alertas · 2 respondidas": the same words on cards, in the unit header and in the table caption."""
    return f"{alerts_phrase(row.total)} · {answered_phrase(row.answered)}"


def status_source_of(client: str) -> str:
    cfg = config.client_config(client)
    return cfg.status_source if cfg else config.STATUS_SOURCE_GENERAL


def status_source_name(client: str) -> str:
    return t(f"alert_followup.status_source.{status_source_of(client)}")


def select_options(values: Sequence[tuple]) -> List[dict]:
    return [{"label": label, "value": value} for value, label in values]


def is_local_banner_needed() -> bool:
    """The "Modo local, no sincronizado" banner: only off production AND only when saves stay on this machine (§2.B.9)."""
    return (not env_config.is_production()) and store.storage_mode() == "local"


# --------------------------------------------------------------------------- static layout


def _operator_field() -> html.Div:
    return html.Div(
        [
            html.Label([t("alert_followup.operator"), html.Span(f" {t('alert_followup.optional')}", className="fu-optional")],
                       htmlFor=IDS["operator_input"], className="fu-field-label"),
            dcc.Input(id=IDS["operator_input"], type="text", maxLength=120, debounce=False, autoComplete="name",
                      placeholder=t("alert_followup.operator_placeholder"), className="fu-input"),
        ],
        className="fu-operator",
    )


def _text_field(field_id: str, label: str, placeholder: str, *, optional: bool = False, rows: int = 3) -> html.Div:
    return html.Div(
        [
            html.Div([html.Label([label, html.Span(f" {t('alert_followup.optional_paren')}", className="fu-optional") if optional else None],
                                 htmlFor=field_id, className="fu-field-label"),
                      html.Span("", className="fu-counter", **{"data-for": field_id})],
                     className="fu-field-head"),
            dcc.Textarea(id=field_id, maxLength=MAX_TEXT_CHARS, placeholder=placeholder, className="fu-textarea fu-textarea--counted",
                         rows=rows, value=""),
        ],
        className="fu-field",
    )


def _radio_field(field_id: str, label: str, options: Sequence[tuple], *, class_name: str = "") -> html.Div:
    return html.Div(
        [
            html.Div(label, className="fu-field-label", id=f"{field_id}-label"),
            dcc.RadioItems(id=field_id, options=[{"label": text, "value": value} for value, text in options], value=None,
                           className=f"fu-seg {class_name}".strip(), inputClassName="fu-seg__input", labelClassName="fu-seg__label"),
        ],
        className="fu-field", role="group", **{"aria-labelledby": f"{field_id}-label"},
    )


def followup_options() -> List[dict]:
    return [
        {"label": t("alert_followup.followup.none"), "value": FOLLOWUP_NONE},
        {"label": t("alert_followup.followup.en_seguimiento"), "value": "en_seguimiento"},
        {"label": t("alert_followup.followup.cerrado"), "value": "cerrado"},
    ]


def _form() -> html.Div:
    """The compact response form (spec §2.B.8): question + action + result on the left, who / follow-up status on the right,
    "Calidad de la alerta" folded, and the save bar fixed to the bottom of the window."""
    answers = [("si", t("alert_followup.answer.si")), ("en_evaluacion", t("alert_followup.answer.en_evaluacion")), ("no", t("alert_followup.answer.no"))]
    real = [(v, t(f"alert_followup.quality_real.{v}")) for v in QUALITY_REAL]
    clarity = [(v, t(f"alert_followup.quality_clarity.{v}")) for v in QUALITY_CLARITY]
    return html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.H3("", id=IDS["form_title"], className="fu-h3", hidden=True),
                            _radio_field(IDS["answer"], t("alert_followup.form.question_action"), answers, class_name="fu-seg--answer"),
                            _text_field(IDS["action"], t("alert_followup.form.action_taken"), t("alert_followup.form.action_taken_ph")),
                            _text_field(IDS["result"], t("alert_followup.form.result_feedback"), t("alert_followup.form.result_feedback_ph")),
                        ],
                        className="fu-form__col",
                    ),
                    html.Div(
                        [
                            html.Div(
                                [
                                    html.Label(t("alert_followup.form.responsible"), htmlFor=IDS["responsible"], className="fu-field-label"),
                                    dcc.Input(id=IDS["responsible"], type="text", maxLength=200, debounce=False, value="",
                                              placeholder=t("alert_followup.form.responsible_ph"), className="fu-input"),
                                ],
                                className="fu-field",
                            ),
                            html.Div(
                                [
                                    html.Label(t("alert_followup.form.followup_status"), htmlFor=IDS["followup"], className="fu-field-label"),
                                    dbc.Select(id=IDS["followup"], options=followup_options(), value=FOLLOWUP_NONE, className="fu-select"),
                                ],
                                className="fu-field",
                            ),
                            html.Details(
                                [
                                    html.Summary([html.Strong(t("alert_followup.form.quality_title")),
                                                  html.Span(f" {t('alert_followup.form.quality_hint')}", className="fu-optional")],
                                                 className="fu-details__summary"),
                                    html.Div(
                                        [
                                            _radio_field(IDS["real"], t("alert_followup.form.q_real"), real),
                                            _radio_field(IDS["clarity"], t("alert_followup.form.q_clarity"), clarity),
                                            _text_field(IDS["improve"], t("alert_followup.form.q_improve"), t("alert_followup.form.q_improve_ph"),
                                                        optional=True, rows=3),
                                        ],
                                        className="fu-quality",
                                    ),
                                ],
                                className="fu-details fu-details--quality",
                            ),
                        ],
                        className="fu-form__col",
                    ),
                ],
                className="fu-form__grid",
            ),
            html.Div(id=IDS["form_error"], className="fu-form__error", role="alert"),
            # The save bar: sticky to the bottom of the window (assets/alert_followup.css) so it is never below the fold.
            html.Div(
                [
                    html.Div(id=IDS["form_footer"], className="fu-form__saveas"),
                    html.Div(
                        dcc.Checklist(id=IDS["apply_others"], options=[], value=[], className="fu-apply",
                                      inputClassName="fu-apply__input", labelClassName="fu-apply__label"),
                        id=IDS["apply_wrap"], style={"display": "none"},
                    ),
                    html.Div(
                        [
                            html.Button(t("alert_followup.cancel"), id=IDS["cancel"], n_clicks=0, type="button",
                                        className="fu-btn", **{"data-fu-guard": "1"}),
                            html.Button(t("alert_followup.save"), id=IDS["save"], n_clicks=0, type="button", className="fu-btn"),
                            html.Button([html.I(className="fas fa-arrow-right", **{"aria-hidden": "true"}), " ", t("alert_followup.save_next")],
                                        id=IDS["save_next"], n_clicks=0, type="button", className="fu-btn fu-btn--primary"),
                        ],
                        className="fu-form__buttons",
                    ),
                ],
                className="fu-form__footer",
            ),
            # Changes whenever the server (re)fills the form: assets/alert_followup.js resets its "edited" flag on it.
            html.Div("0", id=IDS["form_version"], hidden=True),
        ],
        id=IDS["form_wrap"], className="fu-form", style={"display": "none"},
    )


def _search_box(component_id: str) -> html.Div:
    return html.Div(
        [html.Label(t("alert_followup.search_unit"), htmlFor=component_id, className="fu-field-label"),
         dcc.Input(id=component_id, type="search", debounce=0.3, value="", placeholder=t("alert_followup.search_placeholder"),
                   className="fu-input", autoComplete="off")],
        className="fu-search",
    )


def _filter_bar() -> html.Div:
    states = [(view.ALL, t("alert_followup.all_m")), (ANORMAL, class_label(ANORMAL)), (ALERTA, class_label(ALERTA)),
              (unit_status.NORMAL, class_label(unit_status.NORMAL))]
    return html.Div(
        [
            _search_box(IDS["search"]),
            html.Div(
                [html.Div(t("alert_followup.state"), className="fu-field-label", id="fu-cls-label"),
                 dcc.RadioItems(id=IDS["cls"], options=[{"label": text, "value": value} for value, text in states], value=view.ALL,
                                className="fu-seg fu-seg--toggle", inputClassName="fu-seg__input", labelClassName="fu-seg__label")],
                className="fu-field", role="group", **{"aria-labelledby": "fu-cls-label"},
            ),
            html.Div(
                [html.Label(t("alert_followup.source"), htmlFor=IDS["source"], className="fu-field-label"),
                 dbc.Select(id=IDS["source"], options=[{"label": t("alert_followup.all_f"), "value": view.ALL}], value=view.ALL,
                            className="fu-select")],
                className="fu-field", id=IDS["source_field"],
            ),
            html.Div(
                [html.Label(t("alert_followup.system"), htmlFor=IDS["system"], className="fu-field-label"),
                 dbc.Select(id=IDS["system"], options=[{"label": t("alert_followup.all_m"), "value": view.ALL}], value=view.ALL,
                            className="fu-select")],
                className="fu-field",
            ),
        ],
        className="fu-filterbar",
    )


def _screen1() -> html.Div:
    return html.Div(
        [
            html.Div(id=IDS["s1_kpis"], className="fu-kpis"),
            _filter_bar(),
            html.Div(id=IDS["s1_head"], className="fu-s1-head"),
            html.Div(id=IDS["s1_note"], className="fu-infonote"),
            html.Div(id=IDS["s1_cards"], className="fu-cards"),
            html.Div(id=IDS["s1_empty"], className="fu-blocks"),
        ],
        id=IDS["screen1"], className="fu-screen",
    )


def _screen23() -> html.Div:
    return html.Div(
        [
            html.Aside(
                [
                    html.Div(_search_box(IDS["search_side"]), id=IDS["search_wrap"]),
                    html.Div(id=IDS["left_caption"], className="fu-left__caption"),
                    html.Div(id=IDS["left_list"], className="fu-left__list"),
                    html.Div(id=IDS["left_foot"], className="fu-left__foot"),
                ],
                className="fu-left",
            ),
            html.Section(
                [
                    html.Div(id=IDS["unit_head"], className="fu-unit-head"),
                    html.Div(id=IDS["detail_top"], className="fu-detail"),
                    _form(),
                    html.Div(id=IDS["detail_bottom"], className="fu-detail fu-detail--bottom"),
                ],
                className="fu-right",
            ),
        ],
        id=IDS["screen23"], className="fu-split", style={"display": "none"},
    )


def _select(component_id: str, label: str, options: Sequence[dict], value: Any) -> html.Div:
    return html.Div(
        [html.Label(label, htmlFor=component_id, className="fu-field-label"),
         dbc.Select(id=component_id, options=list(options), value=value, className="fu-select")],
        className="fu-field",
    )


def _summary_panel() -> html.Div:
    classes = [{"label": t("alert_followup.all_f"), "value": view.ALL}, {"label": class_label(ANORMAL), "value": ANORMAL},
               {"label": class_label(ALERTA), "value": ALERTA}, {"label": class_label(unit_status.NORMAL), "value": unit_status.NORMAL}]
    return html.Div(
        [
            html.Div(
                [
                    _select(IDS["sum_date"], t("alert_followup.review_at"), [], None),
                    _select(IDS["sum_compare"], t("alert_followup.compare_with"), [], None),
                    _select(IDS["sum_cls"], t("alert_followup.state"), classes, view.ALL),
                    _select(IDS["sum_source"], t("alert_followup.source"), [{"label": t("alert_followup.all_f"), "value": view.ALL}], view.ALL),
                    html.Div(
                        [html.P(t("alert_followup.excel_helper"), className="fu-hint"),
                         html.Button([html.I(className="fas fa-file-excel", **{"aria-hidden": "true"}), " ", t("alert_followup.download_excel")],
                                     id=IDS["sum_download"], n_clicks=0, type="button", className="fu-btn fu-btn--primary")],
                        className="fu-sum-download",
                    ),
                ],
                className="fu-filterbar fu-filterbar--summary",
            ),
            dcc.Loading(
                [
                    html.Div(id=IDS["sum_kpis"], className="fu-kpis fu-kpis--summary"),
                    html.Div(id=IDS["sum_charts"], className="fu-charts"),
                    html.Section(
                        [html.Div([html.H2(t("alert_followup.detail_by_unit"), className="fu-h2"),
                                   _search_box(IDS["sum_search"])], className="fu-table-head"),
                         html.Div(id=IDS["sum_table"])],
                        className="fu-card",
                    ),
                ],
                type="circle",
            ),
        ],
        id=IDS["summary_panel"], className="fu-summary", style={"display": "none"},
    )


def _discard_modal() -> html.Div:
    """Shown by assets/alert_followup.js (a click on a ``data-fu-guard`` element while the form has unsaved input)."""
    return html.Div(
        html.Div(
            [
                html.H2(t("alert_followup.discard_title"), id="fu-discard-title", className="fu-modal__title"),
                html.Div(
                    [html.Button(t("alert_followup.keep_editing"), type="button", className="fu-btn", id="fu-discard-keep"),
                     html.Button(t("alert_followup.discard"), type="button", className="fu-btn fu-btn--danger", id="fu-discard-yes")],
                    className="fu-modal__buttons",
                ),
            ],
            className="fu-modal__box", role="alertdialog", **{"aria-modal": "true", "aria-labelledby": "fu-discard-title"},
        ),
        id="fu-discard-modal", className="fu-modal", hidden=True,
    )


def create_layout() -> html.Div:
    local_notice = None
    if is_local_banner_needed():
        local_notice = html.Div([html.I(className="fas fa-triangle-exclamation", **{"aria-hidden": "true"}), " ", t("alert_followup.local_mode")],
                                className="fu-notice", role="status")
    return html.Div(
        [
            html.Header(
                [
                    html.Div([html.H1(t("alert_followup.title"), className="fu-title"), html.P(t("alert_followup.subtitle"), className="fu-subtitle"),
                              html.Div(id=IDS["strip"], className="fu-strip")]),
                    html.Div([_operator_field()], className="fu-header__right"),
                ],
                className="fu-header",
            ),
            html.Div(
                [
                    html.Button([t("alert_followup.tab_review"), html.Span(id=IDS["tab_badge"], className="fu-badge", hidden=True)],
                                id=IDS["tab_review"], n_clicks=0, type="button", className="fu-tab fu-tab--active", **{"data-fu-guard": "1"}),
                    html.Button(t("alert_followup.tab_summary"), id=IDS["tab_summary"], n_clicks=0, type="button", className="fu-tab",
                                **{"data-fu-guard": "1"}),
                ],
                className="fu-tabs", role="tablist",
            ),
            local_notice,
            html.Div([_screen1(), _screen23()], id=IDS["review_panel"]),
            _summary_panel(),
            _discard_modal(),
            dbc.Toast(id=IDS["toast"], is_open=False, duration=4000, className="fu-toast", header=None, dismissable=False),
            dcc.Download(id=IDS["download"]),
            dcc.Store(id=IDS["tab_store"], data="review"),
            dcc.Store(id=IDS["nav_store"], data=dict(DEFAULT_NAV)),
            dcc.Store(id=IDS["filters_store"], data=dict(DEFAULT_FILTERS)),
            dcc.Store(id=IDS["refresh_store"], data=0),
            dcc.Store(id=IDS["operator_store"], storage_type="session", data=None),
            dcc.Store(id=IDS["event_store"], data=None),
        ],
        className="fu-page",
    )


# --------------------------------------------------------------------------- freshness strip


def render_strip(strip: freshness.Strip, client: str) -> List[Any]:
    """"Datos al 21/12/2026 08:15" and one chip per source: what it refreshed (or the data week) and whether it is on time."""
    when = local_text(store.iso(strip.as_of), "%d/%m/%Y %H:%M") if strip.as_of else ""
    title = t("alert_followup.strip.title", when=when) if when else t("alert_followup.strip.title_unknown")
    chips = []
    for chip in strip.chips:
        name = source_name(chip.source)
        stamp = local_text(store.iso(chip.when), "%d/%m %H:%M") if chip.when else ""
        if chip.week:
            text = t("alert_followup.strip.week", week=chip.week)
        elif stamp:
            text = stamp
        else:
            text = t("alert_followup.strip.no_run")
        state_text = {freshness.STATE_LATE: t("alert_followup.strip.late"), freshness.STATE_FAILED: t("alert_followup.strip.failed")}.get(chip.state, "")
        tooltip = {freshness.STATE_OK: t("alert_followup.strip.tip_ok", source=name, when=stamp) if stamp else "",
                   freshness.STATE_LATE: t("alert_followup.strip.tip_late", source=name, when=stamp),
                   freshness.STATE_FAILED: t("alert_followup.strip.tip_failed", source=name) + (f": {chip.detail}" if chip.detail else ""),
                   freshness.STATE_UNKNOWN: t("alert_followup.strip.tip_unknown", source=name)}[chip.state]
        chips.append(html.Span(
            [html.Span(className="fu-strip__dot", **{"aria-hidden": "true"}), html.Strong(name), html.Span(text, className="fu-strip__when"),
             html.Span(state_text, className="fu-strip__state") if state_text else None],
            className=f"fu-strip__chip fu-strip__chip--{chip.state}", title=tooltip or None,
            **{"data-source": chip.source}))
    return [html.Div(title, className="fu-strip__title"), html.Div(chips, className="fu-strip__chips")]


# --------------------------------------------------------------------------- Revisión: screen 1


def scope_control(counts: Dict[str, int], scope: str) -> html.Div:
    """"Con novedades 11 · Pendientes 53 · Todas 53": the meeting list scope (spec §2.B.1)."""
    buttons = []
    for key in view.SCOPES:
        on = scope == key
        buttons.append(nav_button("scope", key, [t(f"alert_followup.scope.{key}"), html.Span(str(counts.get(key, 0)), className="fu-scope__n")],
                                  class_name="fu-scope__btn" + (" fu-scope__btn--on" if on else ""), guard=False, selected=on))
    return html.Div(buttons, className="fu-scope", role="group", **{"aria-label": t("alert_followup.scope.label")})


def units_caption(summary: dict) -> str:
    """The subtitle of the "Unidades" tile: "Anormal 12 · Alerta 41 · Normal 3", "Sin estado n" only when there are."""
    parts = [f"{class_label(ANORMAL)} {summary['anormal']}", f"{class_label(ALERTA)} {summary['alerta']}",
             f"{class_label(unit_status.NORMAL)} {summary['normal']}"]
    if summary["no_status"]:
        parts.append(f"{class_label(unit_status.NO_STATUS)} {summary['no_status']}")
    return " · ".join(parts)


def _kpi_tiles_review(summary: dict, selected: Optional[str], reference: model.Reference, news_alertas: int, news_units: int,
                      scope: str, show_informed: bool) -> List[Any]:
    status = summary["status"]
    items, answered = summary["items"], summary["items_answered"]
    since = fmt_day(reference.since)
    tiles = [
        kpi_tile(t("alert_followup.kpi.progress"), t("alert_followup.kpi.progress_value", done=answered, total=items),
                 t("alert_followup.kpi.progress_caption", pct=summary["progress_pct"]), tone="progress",
                 extra=progress_bar(answered, items)),
        kpi_tile(t("alert_followup.kpi.news"), news_alertas,
                 t("alert_followup.kpi.news_caption", since=since) + " · " + units_phrase(news_units),
                 key=view.SCOPE_NEWS, selected=scope == view.SCOPE_NEWS, tone="news", action="scope-tile"),   # not "scope": that id belongs to the scope control
        kpi_tile(t("alert_followup.kpi.units"), summary["units"], units_caption(summary)),
    ]
    if show_informed:
        tiles.append(kpi_tile(t("alert_followup.kpi.informed"), summary["informed"],
                              t("alert_followup.kpi.informed_caption", count=summary["emailed"]),
                              key=view.KPI_INFORMED, selected=selected == view.KPI_INFORMED))
    tiles += [
        kpi_tile(status_label(STATUS_CON_ACCION), status[STATUS_CON_ACCION],
                 t("alert_followup.kpi.con_accion_caption_units", pct=summary["con_accion_pct_of_units"]),
                 key=STATUS_CON_ACCION, selected=selected == STATUS_CON_ACCION, tone="con_accion"),
        kpi_tile(status_label(STATUS_EN_EVALUACION), status[STATUS_EN_EVALUACION], t("alert_followup.kpi.en_evaluacion_caption"),
                 key=STATUS_EN_EVALUACION, selected=selected == STATUS_EN_EVALUACION, tone="en_evaluacion"),
        kpi_tile(status_label(STATUS_NO), status[STATUS_NO], t("alert_followup.kpi.no_caption"),
                 key=STATUS_NO, selected=selected == STATUS_NO, tone="no"),
        kpi_tile(status_label(STATUS_SIN_RESPUESTA), status[STATUS_SIN_RESPUESTA], t("alert_followup.kpi.sin_respuesta_hint"),
                 key=STATUS_SIN_RESPUESTA, selected=selected == STATUS_SIN_RESPUESTA, tone="sin_respuesta"),
    ]
    return tiles


def _card_pending(row: model.UnitRow) -> html.Div:
    """"Detecciones sin respuesta · 9": the unit's newest detections one by one, not grouped by system."""
    detections = view.unit_detections(row, pending_only=True)
    if not detections:
        return html.Div(t("alert_followup.card_all_answered"), className="fu-card__last")
    lines = [html.Div(
        [html.Span(local_text(d.when, "%d/%m"), className="fu-card__when"), html.Span(d.label, className="fu-card__what")],
        className="fu-card__pending-row", title=f"{local_text(d.when)} · {d.item.system_label} · {d.trigger}")
        for d in detections[:view.CARD_DETECTIONS_SHOWN]]
    hidden = len(detections) - view.CARD_DETECTIONS_SHOWN
    if hidden > 0:
        lines.append(html.Div(t("alert_followup.card_more", count=hidden), className="fu-card__last"))
    return html.Div([html.Div(t("alert_followup.card_pending_title", count=len(detections)), className="fu-card__last"), *lines],
                    className="fu-card__pending")


def unit_card(row: model.UnitRow, reference: model.Reference, show_informed: bool = False) -> html.Button:
    """A card without noise (spec §2.B.2): unit, status, "N alertas · M respondidas", progress, the latest detections without
    a response, "N nuevas"; the follow-up chip only once the unit has a response."""
    news = new_badge(model.row_news(row, reference))
    extra = []
    if row.answered:
        extra.append(status_chip(row.status, small=True))
    if show_informed and not row.informed:
        extra.append(informed_tag(row))
    return nav_button(
        "card", row.unit,
        [
            html.Div([html.Span(row.unit, className="fu-card__unit"), class_pill(row.classification)], className="fu-card__head"),
            html.Div(row_counts_text(row), className="fu-card__counts"),
            progress_bar(row.answered, row.total),
            _card_pending(row),
            html.Div(news, className="fu-card__foot") if news is not None else None,
            html.Div(extra, className="fu-card__extra") if extra else None,
        ],
        class_name=f"fu-unitcard fu-unitcard--{row.classification}",
    )


def _collapsed_block(title: str, count: int, body: Any, class_name: str = "") -> html.Details:
    return html.Details(
        [html.Summary([html.Span(title, className="fu-details__title"), html.Span(units_phrase(count), className="fu-muted"),
                       html.Span(t("alert_followup.show"), className="fu-details__toggle")], className="fu-details__summary"),
         body],
        className=f"fu-details fu-details--block {class_name}".strip(),
    )


def render_screen1(review: model.Review, filters: dict, no_alert_units: Sequence[str], reference: model.Reference,
                   show_informed: bool = False) -> Dict[str, Any]:
    """The dynamic regions of screen 1. The tiles are over the fleet narrowed by source / system / status (NOT by scope), so
    the four follow-up tiles add up to "Unidades" and a tile's number equals the cards it shows."""
    scope = filters.get("scope") if filters.get("scope") in view.SCOPES else view.DEFAULT_SCOPE
    base = view.filter_rows(review.rows, classification=filters.get("cls", view.ALL))
    summary = model.summarize(base)
    counts = view.scope_counts(base, reference)
    news_alertas = sum(model.row_news(row, reference) for row in base)
    shown = view.filter_rows(base, query=filters.get("q", ""), kpi=filters.get("kpi"), scope=scope, reference=reference)
    since = fmt_day(reference.since)
    if not review.rows:
        cards: Any = empty_state(t("alert_followup.empty"))
    elif not shown and scope == view.SCOPE_NEWS and not filters.get("q") and not filters.get("kpi"):
        cards = empty_state(t("alert_followup.no_news", since=since))
    elif not shown:
        cards = empty_state(t("alert_followup.no_match"), "fas fa-magnifying-glass")
    else:
        cards = [unit_card(row, reference, show_informed) for row in shown]
    head = [
        html.Div(
            [html.H2(t("alert_followup.units_title"), className="fu-h2"),
             html.Span(units_phrase(len(shown)), className="fu-muted"),
             html.Span(t("alert_followup.order_hint"), className="fu-s1-head__hint")],
            className="fu-s1-head__title"),
        scope_control(counts, scope),
    ]
    blocks: List[Any] = []
    plain = not filters.get("kpi") and filters.get("cls", view.ALL) == view.ALL
    if scope == view.SCOPE_NEWS and not filters.get("kpi"):
        quiet = [row for row in base if row.pending and not model.row_news(row, reference) and view.matches_query(row.unit, filters.get("q", ""))]
        if quiet:
            blocks.append(_collapsed_block(
                t("alert_followup.quiet_title", since=since), len(quiet),
                html.Div([nav_button("card", row.unit, [html.Span(row.unit, className="fu-chipunit__id"), class_pill(row.classification),
                                                        html.Span(pending_phrase(row.pending), className="fu-muted")],
                                     class_name="fu-chipunit") for row in quiet], className="fu-plainunits"),
                "fu-details--quiet"))
    if no_alert_units and plain and filters.get("source", view.ALL) == view.ALL and filters.get("system", view.ALL) == view.ALL:
        blocks.append(_collapsed_block(
            t("alert_followup.no_alerts_title"), len(no_alert_units),
            html.Div([html.Span(unit, className="fu-plainunit") for unit in no_alert_units], className="fu-plainunits")))
    return {
        "kpis": _kpi_tiles_review(summary, filters.get("kpi"), reference, news_alertas, counts[view.SCOPE_NEWS], scope, show_informed),
        "head": head,
        "note": [html.I(className="fas fa-circle-info", **{"aria-hidden": "true"}), " ",
                 html.Strong(t("alert_followup.state_note_label")), " ",
                 t(f"alert_followup.state_note.{status_source_of(review.client)}")],
        "cards": cards,
        "empty": blocks,
    }


# --------------------------------------------------------------------------- Revisión: screens 2 and 3


def list_row(row: model.UnitRow, selected: bool, reference: model.Reference) -> html.Button:
    return nav_button(
        "unit", row.unit,
        [html.Div([html.Span(row.unit, className="fu-row__unit"), class_pill(row.classification)], className="fu-row__head"),
         progress_bar(row.answered, row.total),
         html.Div([html.Span(t("alert_followup.answered_ratio", done=row.answered, total=row.total), className="fu-row__counts"),
                   new_badge(model.row_news(row, reference))], className="fu-row__foot")],
        class_name="fu-row" + (" fu-row--selected" if selected else ""), selected=selected,
        **{"data-unit": row.unit},
    )


def render_left_units(rows: Sequence[model.UnitRow], selected: Optional[str], reference: model.Reference, scope: str,
                      cutoff_day: Optional[date] = None) -> Dict[str, Any]:
    """Screen 2's left column: the units of the list in scope, in review order (the order of Anterior / Siguiente)."""
    day = cutoff_day or model.local_date(store.iso(store.utc_now()))
    scope_text = t(f"alert_followup.left_scope.{scope}", units=units_phrase(len(rows)))
    return {
        "caption": t("alert_followup.left_caption", date=fmt_date(day), scope=scope_text),
        "list": [list_row(row, row.unit == selected, reference) for row in rows] or empty_state(t("alert_followup.no_match"), "fas fa-magnifying-glass"),
        "foot": None,
    }


def _item_row_button(item: model.Item, selected: bool, reference: model.Reference) -> html.Button:
    day = view.newest_evidence_day(item)
    return nav_button(
        "item", item.item_id,
        [answer_icon(item.answer),
         html.Div([html.Strong(item.system_label, className="fu-itemchip__system"),
                   html.Span(f"{source_name(item.source)} · {fmt_day(day)}", className="fu-itemchip__meta"),
                   new_tag() if model.item_news(item, reference) else None], className="fu-itemchip__text")],
        class_name="fu-itemchip" + (" fu-itemchip--selected" if selected else ""), selected=selected,
    )


def render_left_items(row: model.UnitRow, selected_item: Optional[str], reference: model.Reference) -> Dict[str, Any]:
    """Screen 3's left column: "Alertas de CT-187 · 2 de 5 respondidas" and the unit's alertas, one click each."""
    return {
        "caption": [html.Strong(t("alert_followup.left_items_title", unit=row.unit), className="fu-left__title"),
                    html.Div(t("alert_followup.answered_of", done=row.answered, total=row.total), className="fu-muted")],
        "list": [_item_row_button(item, item.item_id == selected_item, reference) for item in view.ordered_items(row, reference)],
        "foot": nav_button("overview", "", [html.I(className="fas fa-arrow-left", **{"aria-hidden": "true"}), " ", t("alert_followup.back_unit")],
                           class_name="fu-link fu-link--button"),
    }


def render_unit_head(row: model.UnitRow, nb: dict, reference: model.Reference, client: str, show_informed: bool = False) -> html.Div:
    """Unit id and status, the one-line count and where the status comes from, and Anterior / Siguiente / Cerrar."""
    news = model.row_news(row, reference)
    parts: List[Any] = [alerts_phrase(row.total), answered_phrase(row.answered)]
    if news:
        parts.append(t("alert_followup.news_since", count=news, since=fmt_day(reference.since)))
    line: List[Any] = []
    for part in parts:
        line += [part, " · "]
    line += [t("alert_followup.status_per"), " ", html.Strong(status_source_name(client))]
    position = t("alert_followup.position", n=nb["position"], total=nb["total"]) if nb["position"] else ""
    return html.Div(
        [
            html.Div(
                [html.H2(row.unit, className="fu-unit-head__id"), class_pill(row.classification),
                 informed_tag(row, long=True) if show_informed else None],
                className="fu-unit-head__top"),
            html.P(line, className="fu-unit-head__line"),
            html.Div(
                [html.Span(position, className="fu-unit-head__pos"),
                 nav_button("unit-prev", nb["prev"] or "-", [html.I(className="fas fa-arrow-left", **{"aria-hidden": "true"}), " ", t("alert_followup.previous")],
                            class_name="fu-btn", disabled=not nb["prev"]),
                 nav_button("unit-next", nb["next"] or "-", [html.I(className="fas fa-arrow-right", **{"aria-hidden": "true"}), " ", t("alert_followup.next")],
                            class_name="fu-btn", disabled=not nb["next"]),
                 nav_button("close", "", t("alert_followup.close"), class_name="fu-btn")],
                className="fu-unit-head__buttons"),
        ]
    )


def _history_list(pairs: Sequence[tuple], with_item: bool) -> html.Ul:
    rows = []
    for item, response in pairs:
        who = role_label(response.get("actor_role"))
        if response.get("operator_name"):
            who = f"{who} · {response['operator_name']}" if who else str(response["operator_name"])
        text = str(response.get("action_taken") or response.get("result_feedback") or "").strip()
        rows.append(html.Li(
            [html.Span(local_text(response.get("occurred_at"), "%d/%m/%Y"), className="fu-hist__date"),
             html.Span(who, className="fu-hist__who"),
             html.Span(f"{item.system_label} · " if with_item else "", className="fu-hist__item"),
             answer_icon(response.get("answer")), html.Span(answer_label(response.get("answer")), className="fu-hist__answer"),
             html.Span(f" — {text[:160]}{'…' if len(text) > 160 else ''}" if text else "", className="fu-hist__text")],
            className="fu-hist__row"))
    return html.Ul(rows, className="fu-hist")


def quick_buttons(item: model.Item) -> html.Div:
    """Sí / En evaluación / No on the row: one click saves one response with the answer only (spec §2.B.6)."""
    labels = (("si", t("alert_followup.answer.si")), ("en_evaluacion", t("alert_followup.answer.en_evaluacion")), ("no", t("alert_followup.answer.no")))
    return html.Div(
        [html.Button(text, id={"type": QUICK_TYPE, "answer": answer, "item": id_text(item.item_id)}, n_clicks=0, type="button",
                     className=f"fu-quick__btn fu-quick__btn--{answer}", title=t("alert_followup.quick_title", answer=text))
         for answer, text in labels],
        className="fu-quick", role="group", **{"aria-label": t("alert_followup.quick_label")})


def _response_cell(item: model.Item) -> Any:
    latest = item.latest_response
    if not latest:
        return quick_buttons(item)
    who = role_label(latest.get("actor_role"))
    stamp = local_text(latest.get("occurred_at"), "%d/%m")
    return html.Div([status_chip(model.item_status(item), small=True),
                     html.Div(f"{stamp} · {who}" if who else stamp, className="fu-muted fu-cell__sub")])


def _unit_table(row: model.UnitRow, reference: model.Reference) -> html.Div:
    body = []
    for item in view.ordered_items(row, reference):
        latest = item.latest_response
        action = str((latest or {}).get("action_taken") or "").strip()
        new = model.item_news(item, reference)
        body.append(html.Tr([
            html.Td([html.Strong(item.system_label, className="fu-cell__main"), html.Div(source_chip(item.source), className="fu-cell__sub")]),
            html.Td([html.Div(view.evidence_line(item, local_text)), new_tag() if new else None]),
            html.Td(_response_cell(item)),
            html.Td([html.Div(action or "—", className="fu-cell__action" + ("" if action else " fu-muted")),
                     nav_button("open", item.item_id, [t("alert_followup.open"), " ", html.I(className="fas fa-angle-right", **{"aria-hidden": "true"})],
                                class_name="fu-link fu-link--button")], className="fu-cell--last"),
        ]))
    head = html.Tr([html.Th(t("alert_followup.col.alert"), scope="col"), html.Th(t("alert_followup.col.evidence"), scope="col"),
                    html.Th(t("alert_followup.col.response"), scope="col"), html.Th(t("alert_followup.col.last_action"), scope="col")])
    return html.Div(html.Table([html.Thead(head), html.Tbody(body)], className="fu-table fu-table--alerts"), className="fu-table-wrap",
                    tabIndex=0, role="region", **{"aria-label": t("alert_followup.unit_alerts_title")})


def _unit_detections(row: model.UnitRow, reference: model.Reference) -> html.Section:
    """"Todas las detecciones del equipo": one chronological list of the unit, answered or not, not grouped by system."""
    detections = view.unit_detections(row, reference)
    body = []
    for d in detections:
        trigger: Any = dcc.Link(d.trigger, href=alerts_link(d.alert_id), className="fu-link", target="_blank") if d.alert_id else d.trigger
        body.append(html.Tr([
            html.Td([html.Div(local_text(d.when, "%d/%m/%Y %H:%M")), new_tag() if d.is_new else None]),
            html.Td([trigger, html.Div(d.item.system_label, className="fu-muted fu-cell__sub")]),
            html.Td(d.detail or "—", className="fu-cell--detail"),
            html.Td(status_chip(model.item_status(d.item), small=True))]))
    head = html.Tr([html.Th(t(f"alert_followup.col.{key}"), scope="col") for key in ("when", "trigger", "detail", "response")])
    title = t("alert_followup.unit_detections_title")
    count = _plural(len(detections), "alert_followup.detections_one", "alert_followup.detections_many")
    return html.Section(
        [html.Div([html.H3(title, className="fu-h3"), html.Span(count, className="fu-muted")], className="fu-unit-alerts__title"),
         html.Div(html.Table([html.Thead(head), html.Tbody(body)], className="fu-table fu-table--detections"),
                  className="fu-table-wrap fu-table-wrap--detections", tabIndex=0, role="region", **{"aria-label": title})],
        className="fu-unit-detections")


def render_unit_summary(row: model.UnitRow) -> Optional[html.Section]:
    """"Resumen de la unidad" (spec §2.B.7): compact, only once the unit has a response, no empty rows."""
    if not row.answered:
        return None
    texts = model.unit_texts(row)
    days = model.unit_review_dates(row)
    history = model.unit_history(row)
    last = row.latest_response or {}
    facts = []
    if texts["followup"]:
        facts.append((t("alert_followup.followup_label"), t(f"alert_followup.followup.{texts['followup']}")))
    if texts["responsible"]:
        facts.append((t("alert_followup.form.responsible"), texts["responsible"]))
    if last:
        stamp = fmt_date(model.local_date(last.get("occurred_at")))
        facts.append((t("alert_followup.last_response_label"), stamp + (f" · {role_label(last.get('actor_role'))}" if last.get("actor_role") else "")))
    if days:
        revisions = " · ".join(fmt_day(d) for d in sorted(days))      # oldest first: "14/12 · 17/12"
        facts.append((t("alert_followup.reviews"), html.Details(
            [html.Summary([html.Span(revisions), html.Span(t("alert_followup.view_history"), className="fu-link")],
                          className="fu-details__summary fu-details__summary--inline"),
             _history_list(history, with_item=True)], className="fu-details fu-details--inline")))
    return html.Section(
        [html.Div([html.H3(t("alert_followup.summary_title"), className="fu-h3"), status_chip(row.status)], className="fu-usummary__head"),
         html.Dl([x for label, value in facts for x in (html.Dt(label), html.Dd(value))], className="fu-dl fu-dl--compact")],
        className="fu-usummary")


def render_unit_body(row: model.UnitRow, reference: model.Reference) -> html.Div:
    """Screen 2 body: every detection of the unit by date, the table where its alertas are answered and the unit summary."""
    pending = row.pending
    head = [html.H3(t("alert_followup.unit_alerts_title"), className="fu-h3"),
            html.Span(f"{alerts_phrase(row.total)} · {pending_phrase(pending) if pending else t('alert_followup.all_answered')}", className="fu-muted")]
    bulk = None
    if pending >= 2:
        bulk = nav_button("bulk", row.unit, [html.I(className="fas fa-check-double", **{"aria-hidden": "true"}), " ",
                                             t("alert_followup.bulk_button", count=pending)], class_name="fu-btn fu-btn--bulk")
    return html.Div([
        _unit_detections(row, reference),
        html.Div([html.Div(head, className="fu-unit-alerts__title"), bulk], className="fu-unit-alerts__head"),
        _unit_table(row, reference),
        render_unit_summary(row),
    ])


def render_bulk_head(row: model.UnitRow, reference: model.Reference) -> html.Div:
    """Screen 3 top in "answer all" mode: which alertas the single form will be written to."""
    pending = view.pending_items(row, reference)
    return html.Div([
        nav_button("overview", "", [html.I(className="fas fa-arrow-left", **{"aria-hidden": "true"}), " ", t("alert_followup.back_unit")],
                   class_name="fu-link fu-link--button fu-breadcrumb"),
        html.H3(t("alert_followup.bulk_title", count=len(pending), unit=row.unit), className="fu-h3"),
        html.P(t("alert_followup.bulk_help", count=len(pending)), className="fu-muted"),
        html.Ul([html.Li([html.Strong(item.system_label), " ", source_chip(item.source)]) for item in pending], className="fu-bulk__list"),
    ], className="fu-bulk")


def _evidence_table(item: model.Item, rows: Sequence[view.EvidenceRow], show_all: bool) -> html.Div:
    shown = list(rows) if show_all else list(rows[:view.EVIDENCE_SHOWN])
    body = []
    for ev in shown:
        trigger: Any = ev.trigger
        if ev.alert_id:
            trigger = dcc.Link(ev.trigger, href=alerts_link(ev.alert_id), className="fu-link", target="_blank")
        body.append(html.Tr([
            html.Td([html.Div(local_text(ev.when, "%d/%m/%Y %H:%M")), new_tag() if ev.is_new else None]),
            html.Td(trigger), html.Td(ev.detail or "—", className="fu-cell--detail")]))
    head = html.Tr([html.Th(t("alert_followup.col.when"), scope="col"), html.Th(t("alert_followup.col.trigger"), scope="col"),
                    html.Th(t("alert_followup.col.detail"), scope="col")])
    adapter = view.adapter(item.source)
    title = t("alert_followup.evidence_title", shown=len(shown), total=len(rows), noun=t(f"{adapter.count_key}_noun"))
    more = None
    if len(rows) > view.EVIDENCE_SHOWN:
        more = nav_button("evidence-all", "", t("alert_followup.evidence_less") if show_all else t("alert_followup.evidence_all", count=len(rows)),
                          class_name="fu-link fu-link--button", guard=False)
    return html.Div([html.Div([html.H3(title, className="fu-h3"), more], className="fu-evidence__head"),
                     html.Div(html.Table([html.Thead(head), html.Tbody(body)], className="fu-table fu-table--evidence"), className="fu-table-wrap",
                              tabIndex=0, role="region", **{"aria-label": title})])


def render_item_detail(review: model.Review, row: model.UnitRow, item: model.Item, reference: model.Reference, show_all: bool = False) -> html.Div:
    """Screen 3 top: the alerta's title row and its evidence (the form is below, spec §2.B.8)."""
    nb = view.item_neighbours(row, item.item_id, reference)
    evidence = view.evidence_rows(item, review.index, review.ctx.platform_visible(item), reference)
    adapter = view.adapter(item.source)
    last = view.newest_evidence_day(item)
    count_text = _plural(len(evidence), f"{adapter.count_key}_one", f"{adapter.count_key}_many")
    response = status_chip(model.item_status(item), small=True) if item.answer else html.Span(
        [html.I(className="far fa-circle fu-chip__icon", **{"aria-hidden": "true"}), t("alert_followup.status.sin_respuesta")], className="fu-chip fu-chip--sin_respuesta fu-chip--small")
    return html.Div(
        [
            html.Div(
                [source_chip(item.source), html.H3(item.system_label, className="fu-item__system"), response,
                 html.Span(f"{count_text} · {t('alert_followup.last_detection', when=fmt_day(last))}", className="fu-muted")],
                className="fu-item__head"),
            html.Div(
                [html.Span(t("alert_followup.item_position", n=nb["position"], total=nb["total"]), className="fu-muted fu-item__pos"),
                 nav_button("item-prev", nb["prev"] or "-", [html.I(className="fas fa-arrow-left", **{"aria-hidden": "true"}), " ", t("alert_followup.previous")],
                            class_name="fu-btn", disabled=not nb["prev"]),
                 nav_button("item-next", nb["next"] or "-", [html.I(className="fas fa-arrow-right", **{"aria-hidden": "true"}), " ", t("alert_followup.next")],
                            class_name="fu-btn", disabled=not nb["next"])],
                className="fu-item__buttons"),
            _evidence_table(item, evidence, show_all),
        ]
    )


def render_item_history(item: model.Item) -> Any:
    """Below the form: "Historial de esta alerta" (spec v1 §4.9.6), folded, newest first."""
    pairs = [(item, response) for response in reversed(item.responses)]
    if not pairs:
        return None
    return html.Details([html.Summary(t("alert_followup.item_history"), className="fu-details__summary"), _history_list(pairs, with_item=False)],
                        className="fu-details fu-details--history")


def form_footer(role: Optional[str], operator: Optional[str]) -> List[Any]:
    name = (operator or "").strip()
    return [html.I(className="far fa-user", **{"aria-hidden": "true"}), " ", t("alert_followup.will_save_as"), " ",
            html.Strong(role_label(role) or "-"), " · ", t("alert_followup.operator_named", name=name) if name else t("alert_followup.no_operator")]


# --------------------------------------------------------------------------- Resumen


def _summary_tiles(summary: dict, delta: Dict[str, int], compare_label: str) -> List[Any]:
    status = summary["status"]
    def tile(key: str, caption: str, tone: str) -> Any:
        return kpi_tile(status_label(key), status[key], caption, tone=tone,
                        extra=delta_badge(key, delta.get(key, 0), compare_label) if delta.get(key) else None)
    return [
        kpi_tile(t("alert_followup.kpi.units"), summary["units"], units_caption(summary)),
        kpi_tile(t("alert_followup.kpi.informed_client"), summary["informed"], t("alert_followup.kpi.informed_caption", count=summary["emailed"])),
        tile(STATUS_CON_ACCION, t("alert_followup.kpi.con_accion_caption", pct=summary["con_accion_pct_of_informed"]), "con_accion"),
        tile(STATUS_EN_EVALUACION, t("alert_followup.kpi.en_evaluacion_caption"), "en_evaluacion"),
        tile(STATUS_NO, t("alert_followup.kpi.no_caption"), "no"),
        kpi_tile(status_label(STATUS_SIN_RESPUESTA), status[STATUS_SIN_RESPUESTA],
                 t("alert_followup.kpi.sin_respuesta_split", informed=summary["sin_respuesta_informed"], other=summary["sin_respuesta_not_informed"]),
                 tone="sin_respuesta"),
    ]


def _class_chart(summary: dict) -> html.Section:
    groups = []
    for classification in unit_status.UNIT_STATUSES:
        data = summary["by_classification"][classification]
        if classification in (unit_status.NORMAL, unit_status.NO_STATUS) and not data["units"]:
            continue                       # Anormal and Alerta always; the quiet statuses only when a unit has them
        parts = [(key, status_label(key), data["status"][key]) for key in STATUS_ORDER]
        groups.append(html.Div(
            [html.Div([class_pill(classification), html.Span(units_phrase(data["units"]), className="fu-muted"),
                       html.Span(t("alert_followup.informed_of", informed=data["informed"], total=data["units"]), className="fu-muted fu-chart__right")],
                      className="fu-chart__label"),
             stacked_bar(parts, data["units"])],
            className="fu-chart__group"))
    return html.Section([html.H2(t("alert_followup.chart.by_class"), className="fu-h2"), *groups, legend(STATUS_ORDER)], className="fu-card")


def _quality_chart(quality: dict) -> html.Section:
    real, clarity = quality["real"], quality["clarity"]
    colors_real = {"si": "#15803d", "parcial": "#d97706", "no": "#b91c1c"}
    colors_clarity = {"claro": "#15803d", "confuso": "#d97706", "incompleto": "#b91c1c"}
    total_real, total_clarity = sum(real.values()), sum(clarity.values())
    body = [
        html.H4(t("alert_followup.form.q_real"), className="fu-h4"),
        *[hbar(t(f"alert_followup.quality_real.{k}"), real[k], total_real, colors_real[k]) for k in QUALITY_REAL],
        html.H4(t("alert_followup.form.q_clarity"), className="fu-h4"),
        *[hbar(t(f"alert_followup.quality_clarity.{k}"), clarity[k], total_clarity, colors_clarity[k]) for k in QUALITY_CLARITY],
        html.P(t("alert_followup.chart.quality_caption", count=quality["evaluated"]), className="fu-muted"),
    ]
    return html.Section([html.H2(t("alert_followup.chart.quality"), className="fu-h2"), *body], className="fu-card")


def _clamped(text: str) -> Any:
    if not text:
        return "-"
    return html.Div(text, className="fu-clamp", title=text)


def _summary_row(row: model.UnitRow) -> html.Tr:
    texts = model.unit_texts(row)
    last = row.latest_response
    updated = "-"
    if last:
        updated = fmt_date(model.local_date(last.get("occurred_at")))
        if last.get("actor_role"):
            updated += f" · {role_label(last.get('actor_role'))}"
    informed = t("alert_followup.yes") if row.informed else t("alert_followup.no")
    if row.informed and row.emailed:
        informed = [html.I(className="fas fa-envelope", **{"aria-hidden": "true"}), " ", informed]
    followup = texts["followup"]
    return html.Tr([
        html.Td([html.Strong(row.unit), " ", class_pill(row.classification)]),
        html.Td(informed),
        html.Td(status_chip(row.status, small=True)),
        html.Td(_clamped(texts["action"])),
        html.Td(_clamped(texts["feedback"])),
        html.Td(t(f"alert_followup.followup.{followup}") if followup else "-"),
        html.Td(texts["responsible"] or "-"),
        html.Td(updated),
    ])


def render_summary_table(rows: Sequence[model.UnitRow], total: int) -> html.Div:
    heads = ["col.unit", "col.informed", "col.action_taken", "col.action", "col.feedback", "col.followup", "col.responsible", "col.updated"]
    table = html.Table(
        [html.Thead(html.Tr([html.Th(t(f"alert_followup.{key}"), scope="col") for key in heads])),
         html.Tbody([_summary_row(row) for row in rows])],
        className="fu-table fu-table--summary")
    return html.Div(
        [html.Div(t("alert_followup.showing", shown=len(rows), total=total), className="fu-muted", role="status"),
         html.Div(table, className="fu-table-wrap", tabIndex=0, role="region", **{"aria-label": t("alert_followup.detail_by_unit")})
         if rows else empty_state(t("alert_followup.empty")),
        ])


def render_summary(current: model.Review, compare: Optional[model.Review], compare_label: str, query: str = "") -> Dict[str, Any]:
    summary = current.summary
    delta = model.deltas(summary, compare.summary if compare else None)
    rows = view.filter_rows(current.rows, query=query)
    return {
        "kpis": _summary_tiles(summary, delta, compare_label),
        "charts": [_class_chart(summary), _quality_chart(model.quality_counts(current.rows))],
        "table": render_summary_table(rows, len(current.rows)),
    }

"""Seguimiento de alertas: page layout and the renderers of its screens.

Static layout (``create_layout``): header, Operador field, the Revisión / Resumen tabs, the filter bar, the response
form and the Resumen filters all exist from the start; callbacks (``dashboard/callbacks/alert_followup_callbacks.py``)
only fill the regions marked "dynamic" and prefill the form. The renderers here are pure functions of a
``Review`` (``src/data/alert_followup_model.py``), so they are testable without a browser.

Screens (spec §4.7-4.10): 1 fleet (KPI tiles, filters, unit cards) · 2 unit selected (left list, header, chips, overview)
· 3 alert selected (evidence table, form, history) · Resumen (as-of KPIs, charts, table, Excel).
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
    progress_bar,
    role_label,
    sent_by_text,
    stacked_bar,
    status_chip,
    status_label,
)
from src.data import alert_followup_model as model
from src.data import alert_followup_store as store
from src.data import alert_followup_view as view
from src.data.alert_followup_config import (
    ALERTA,
    ANORMAL,
    MAX_TEXT_CHARS,
    QUALITY_CLARITY,
    QUALITY_REAL,
    SOURCE_ALERTS,
    STATUS_CON_ACCION,
    STATUS_EN_EVALUACION,
    STATUS_NO,
    STATUS_ORDER,
    STATUS_SIN_RESPUESTA,
)
from src.i18n import t

# --------------------------------------------------------------------------- ids shared with the callbacks

IDS = {
    "tab_review": "fu-tab-review", "tab_summary": "fu-tab-summary", "tab_badge": "fu-tab-badge",
    "tab_store": "fu-tab-store", "nav_store": "fu-nav-store", "filters_store": "fu-filters-store",
    "refresh_store": "fu-refresh-store", "operator_store": "fu-operator-store", "operator_input": "fu-operator-input",
    "event_store": "fu-event-store", "download": "fu-download", "toast": "fu-toast", "source_slot": "fu-source-status",
    "review_panel": "fu-review-panel", "summary_panel": "fu-summary-panel",
    "screen1": "fu-screen1", "screen23": "fu-screen23",
    "s1_kpis": "fu-s1-kpis", "s1_title": "fu-s1-title", "s1_cards": "fu-s1-cards", "s1_empty": "fu-s1-empty",
    "search": "fu-search", "search_side": "fu-search-side", "cls": "fu-cls", "source": "fu-source",
    "left_caption": "fu-left-caption", "left_list": "fu-left-list",
    "unit_head": "fu-unit-head", "detail_top": "fu-detail-top", "form_wrap": "fu-form-wrap", "detail_bottom": "fu-detail-bottom",
    "answer": "fu-form-answer", "action": "fu-form-action", "result": "fu-form-result", "responsible": "fu-form-responsible",
    "followup": "fu-form-followup", "real": "fu-form-real", "clarity": "fu-form-clarity", "improve": "fu-form-improve",
    "save": "fu-form-save", "cancel": "fu-form-cancel", "form_error": "fu-form-error", "form_footer": "fu-form-footer",
    "form_version": "fu-form-version",
    "sum_date": "fu-sum-date", "sum_compare": "fu-sum-compare", "sum_cls": "fu-sum-cls", "sum_source": "fu-sum-source",
    "sum_kpis": "fu-sum-kpis", "sum_charts": "fu-sum-charts", "sum_table": "fu-sum-table", "sum_search": "fu-sum-search",
    "sum_download": "fu-sum-download", "sum_helper": "fu-sum-helper",
}

DEFAULT_NAV = {"unit": None, "item": None, "system": view.ALL}
DEFAULT_FILTERS = {"q": "", "cls": view.ALL, "source": view.ALL, "kpi": None}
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


def row_counts_text(row: model.UnitRow) -> str:
    pending = row.pending
    tail = _plural(pending, "alert_followup.pending_one", "alert_followup.pending_many") if pending else t("alert_followup.all_answered")
    return f"{alerts_phrase(row.total)} · {tail}"


def select_options(values: Sequence[tuple]) -> List[dict]:
    return [{"label": label, "value": value} for value, label in values]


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


def _text_field(field_id: str, label: str, placeholder: str, *, optional: bool = False, rows: int = 4) -> html.Div:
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
    answers = [("si", t("alert_followup.answer.si")), ("en_evaluacion", t("alert_followup.answer.en_evaluacion")), ("no", t("alert_followup.answer.no"))]
    real = [(v, t(f"alert_followup.quality_real.{v}")) for v in QUALITY_REAL]
    clarity = [(v, t(f"alert_followup.quality_clarity.{v}")) for v in QUALITY_CLARITY]
    return html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.H3(t("alert_followup.form.response"), className="fu-h3"),
                            _radio_field(IDS["answer"], t("alert_followup.form.question_action"), answers, class_name="fu-seg--answer"),
                            _text_field(IDS["action"], t("alert_followup.form.action_taken"), t("alert_followup.form.action_taken_ph")),
                            _text_field(IDS["result"], t("alert_followup.form.result_feedback"), t("alert_followup.form.result_feedback_ph")),
                        ],
                        className="fu-form__col",
                    ),
                    html.Div(
                        [
                            html.H3(t("alert_followup.form.quality_title"), className="fu-h3"),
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
                        className="fu-form__col",
                    ),
                ],
                className="fu-form__grid",
            ),
            html.Div(id=IDS["form_error"], className="fu-form__error", role="alert"),
            html.Div(
                [
                    html.Div(id=IDS["form_footer"], className="fu-form__saveas"),
                    html.Div(
                        [
                            html.Button(t("alert_followup.cancel"), id=IDS["cancel"], n_clicks=0, type="button",
                                        className="fu-btn", **{"data-fu-guard": "1"}),
                            html.Button(t("alert_followup.save"), id=IDS["save"], n_clicks=0, type="button", className="fu-btn fu-btn--primary"),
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
    classes = [(view.ALL, t("alert_followup.all_m")), (ANORMAL, class_label(ANORMAL)), (ALERTA, class_label(ALERTA))]
    return html.Div(
        [
            _search_box(IDS["search"]),
            html.Div(
                [html.Div(t("alert_followup.classification"), className="fu-field-label", id="fu-cls-label"),
                 dcc.RadioItems(id=IDS["cls"], options=[{"label": text, "value": value} for value, text in classes], value=view.ALL,
                                className="fu-seg fu-seg--toggle", inputClassName="fu-seg__input", labelClassName="fu-seg__label")],
                className="fu-field", role="group", **{"aria-labelledby": "fu-cls-label"},
            ),
            html.Div(
                [html.Label(t("alert_followup.source"), htmlFor=IDS["source"], className="fu-field-label"),
                 dbc.Select(id=IDS["source"], options=[{"label": t("alert_followup.all_f"), "value": view.ALL}], value=view.ALL,
                            className="fu-select")],
                className="fu-field",
            ),
            html.P(t("alert_followup.filter_hint"), className="fu-hint"),
        ],
        className="fu-filterbar",
    )


def _screen1() -> html.Div:
    return html.Div(
        [
            html.Div(id=IDS["s1_kpis"], className="fu-kpis"),
            _filter_bar(),
            html.H2(id=IDS["s1_title"], className="fu-h2"),
            html.Div(id=IDS["s1_cards"], className="fu-cards"),
            html.Div(id=IDS["s1_empty"]),
            html.P(t("alert_followup.footnote"), className="fu-footnote"),
        ],
        id=IDS["screen1"], className="fu-screen",
    )


def _screen23() -> html.Div:
    return html.Div(
        [
            html.Aside(
                [
                    _search_box(IDS["search_side"]),
                    html.Div(id=IDS["left_caption"], className="fu-left__caption"),
                    html.Div(id=IDS["left_list"], className="fu-left__list"),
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
               {"label": class_label(ALERTA), "value": ALERTA}]
    return html.Div(
        [
            html.Div(
                [
                    _select(IDS["sum_date"], t("alert_followup.review_at"), [], None),
                    _select(IDS["sum_compare"], t("alert_followup.compare_with"), [], None),
                    _select(IDS["sum_cls"], t("alert_followup.classification"), classes, view.ALL),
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
    if store.storage_mode() == "local":
        local_notice = html.Div([html.I(className="fas fa-triangle-exclamation", **{"aria-hidden": "true"}), " ", t("alert_followup.local_mode")],
                                className="fu-notice", role="status")
    return html.Div(
        [
            html.Header(
                [
                    html.Div([html.H1(t("alert_followup.title"), className="fu-title"), html.P(t("alert_followup.subtitle"), className="fu-subtitle")]),
                    html.Div([html.Div(id=IDS["source_slot"], className="ds-header-slot"), _operator_field()], className="fu-header__right"),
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


# --------------------------------------------------------------------------- Revisión: screen 1


def _kpi_tiles_review(summary: dict, selected: Optional[str]) -> List[Any]:
    status = summary["status"]
    items, answered, units = summary["items"], summary["items_answered"], summary["units"]
    tiles = [
        kpi_tile(t("alert_followup.kpi.progress"), t("alert_followup.kpi.progress_value", done=answered, total=items),
                 t("alert_followup.kpi.progress_caption", pct=summary["progress_pct"]), tone="progress",
                 extra=progress_bar(answered, items)),
        kpi_tile(t("alert_followup.kpi.units"), units,
                 t("alert_followup.kpi.units_caption", anormal=summary["anormal"], alerta=summary["alerta"])),
        kpi_tile(t("alert_followup.kpi.informed"), summary["informed"], t("alert_followup.kpi.informed_caption", count=summary["emailed"]),
                 key=view.KPI_INFORMED, selected=selected == view.KPI_INFORMED),
        kpi_tile(status_label(STATUS_CON_ACCION), status[STATUS_CON_ACCION],
                 t("alert_followup.kpi.con_accion_caption", pct=summary["con_accion_pct_of_informed"]),
                 key=STATUS_CON_ACCION, selected=selected == STATUS_CON_ACCION, tone="con_accion"),
        kpi_tile(status_label(STATUS_EN_EVALUACION), status[STATUS_EN_EVALUACION], t("alert_followup.kpi.en_evaluacion_caption"),
                 key=STATUS_EN_EVALUACION, selected=selected == STATUS_EN_EVALUACION, tone="en_evaluacion"),
        kpi_tile(status_label(STATUS_NO), status[STATUS_NO], t("alert_followup.kpi.no_caption"),
                 key=STATUS_NO, selected=selected == STATUS_NO, tone="no"),
        kpi_tile(status_label(STATUS_SIN_RESPUESTA), status[STATUS_SIN_RESPUESTA],
                 t("alert_followup.kpi.sin_respuesta_caption", count=summary["sin_respuesta_informed"]),
                 key=STATUS_SIN_RESPUESTA, selected=selected == STATUS_SIN_RESPUESTA, tone="sin_respuesta"),
    ]
    return tiles


def unit_card(row: model.UnitRow) -> html.Button:
    return nav_button(
        "card", row.unit,
        [
            html.Div([html.Span(row.unit, className="fu-card__unit"), class_pill(row.classification)], className="fu-card__head"),
            html.Div(row_counts_text(row), className="fu-card__counts"),
            html.Div([status_chip(row.status, small=True), informed_tag(row)], className="fu-card__foot"),
        ],
        class_name=f"fu-unitcard fu-unitcard--{row.classification}",
    )


def render_screen1(review: model.Review, filters: dict, no_alert_units: Sequence[str]) -> Dict[str, Any]:
    """The dynamic regions of screen 1. KPIs are over the source/classification-filtered fleet, so the four status tiles
    add up to Unidades and a tile's number equals the cards it shows."""
    base = view.filter_rows(review.rows, classification=filters.get("cls", view.ALL))
    summary = model.summarize(base)
    shown = view.filter_rows(base, query=filters.get("q", ""), kpi=filters.get("kpi"))
    if not review.rows:
        cards: Any = empty_state(t("alert_followup.empty"))
    elif not shown:
        cards = empty_state(t("alert_followup.no_match"), "fas fa-magnifying-glass")
    else:
        cards = [unit_card(row) for row in shown]
    empty_block = None
    if no_alert_units and not filters.get("kpi") and filters.get("cls", view.ALL) == view.ALL:
        empty_block = html.Details(
            [html.Summary([t("alert_followup.no_alerts_title", units=units_phrase(len(no_alert_units))),
                           html.Span(t("alert_followup.show"), className="fu-details__toggle")], className="fu-details__summary"),
             html.Div([html.Span(unit, className="fu-plainunit") for unit in no_alert_units], className="fu-plainunits")],
            className="fu-details",
        )
    return {
        "kpis": _kpi_tiles_review(summary, filters.get("kpi")),
        "title": t("alert_followup.units_title", units=units_phrase(len(shown))),
        "cards": cards,
        "empty": empty_block,
    }


# --------------------------------------------------------------------------- Revisión: screens 2 and 3


def list_row(row: model.UnitRow, selected: bool) -> html.Button:
    return nav_button(
        "unit", row.unit,
        [html.Div([html.Span(row.unit, className="fu-row__unit"), class_pill(row.classification)], className="fu-row__head"),
         html.Div(row_counts_text(row), className="fu-row__counts"),
         html.Div(status_chip(row.status, small=True), className="fu-row__foot")],
        class_name="fu-row" + (" fu-row--selected" if selected else ""), selected=selected,
        **{"data-unit": row.unit},
    )


def render_left(review: model.Review, rows: Sequence[model.UnitRow], selected: Optional[str], cutoff_day: Optional[date]) -> Dict[str, Any]:
    day = cutoff_day or model.local_date(store.iso(store.utc_now()))
    return {
        "caption": t("alert_followup.left_caption", date=fmt_date(day), units=units_phrase(len(rows))),
        "list": [list_row(row, row.unit == selected) for row in rows] or empty_state(t("alert_followup.no_match"), "fas fa-magnifying-glass"),
    }


def render_unit_head(row: model.UnitRow, nb: dict) -> html.Div:
    last = row.latest_response
    parts = [alerts_phrase(row.total), _plural(row.answered, "alert_followup.n_answered_one", "alert_followup.n_answered_many")]
    if last:
        parts.append(t("alert_followup.last_response", date=fmt_date(model.local_date(last.get("occurred_at"))))
                     + (f" · {role_label(last.get('actor_role'))}" if last.get("actor_role") else ""))
    else:
        parts.append(t("alert_followup.no_responses_yet"))
    position = t("alert_followup.position", n=nb["position"], total=nb["total"]) if nb["position"] else ""
    return html.Div(
        [
            html.Div(
                [html.H2(row.unit, className="fu-unit-head__id"), class_pill(row.classification), informed_tag(row, long=True),
                 html.Span(position, className="fu-unit-head__pos"),
                 html.Div(
                     [nav_button("unit-prev", nb["prev"] or "-", [html.I(className="fas fa-arrow-left", **{"aria-hidden": "true"}), " ", t("alert_followup.previous")],
                                 class_name="fu-btn", disabled=not nb["prev"]),
                      nav_button("unit-next", nb["next"] or "-", [html.I(className="fas fa-arrow-right", **{"aria-hidden": "true"}), " ", t("alert_followup.next")],
                                 class_name="fu-btn", disabled=not nb["next"]),
                      nav_button("close", "", t("alert_followup.close"), class_name="fu-btn")],
                     className="fu-unit-head__buttons")],
                className="fu-unit-head__top",
            ),
            html.P(" · ".join(parts), className="fu-unit-head__line"),
        ]
    )


def _system_chips(row: model.UnitRow, system: str) -> html.Div:
    chips = [nav_button("system", view.ALL, [t("alert_followup.all_m"), html.Span(str(row.total), className="fu-sysnum")],
                        class_name="fu-syschip" + (" fu-syschip--on" if system == view.ALL else ""), selected=system == view.ALL)]
    for label, count in view.system_counts(row):
        on = system == label
        chips.append(nav_button("system", label, [label, html.Span(str(count), className="fu-sysnum")],
                                class_name="fu-syschip" + (" fu-syschip--on" if on else ""), selected=on))
    return html.Div([html.Span(t("alert_followup.system"), className="fu-rowlabel"), html.Div(chips, className="fu-chiprow")], className="fu-line")


def _item_chip(item: model.Item, selected: bool) -> html.Button:
    day = view.newest_evidence_day(item)
    new = item.new_evidence
    return nav_button(
        "item", item.item_id,
        [answer_icon(item.answer), html.Strong(item.system_label, className="fu-itemchip__system"),
         html.Span(f"{source_name(item.source)} · {fmt_day(day)}", className="fu-itemchip__meta"),
         html.Span(_plural(new, "alert_followup.new_one", "alert_followup.new_many"), className="fu-newbadge") if new else None],
        class_name="fu-itemchip" + (" fu-itemchip--selected" if selected else ""), selected=selected,
    )


def _item_chips(row: model.UnitRow, system: str, selected_item: Optional[str]) -> html.Div:
    shown = [item for item in row.items if system == view.ALL or item.system_label == system]
    return html.Div([html.Span(t("alert_followup.unit_alerts"), className="fu-rowlabel"),
                     html.Div([_item_chip(item, item.item_id == selected_item) for item in shown], className="fu-chiprow")],
                    className="fu-line")


def _count_tile(status: str, count: int) -> html.Div:
    return html.Div([html.Span(str(count), className="fu-count__n"), html.Span(status_label(status), className="fu-count__label")],
                    className=f"fu-count fu-count--{status}")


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


def render_overview(row: model.UnitRow) -> html.Div:
    """Screen 2 body: the banner and "Vista general de la unidad" (spec §4.8.5-6)."""
    counts = {status: 0 for status in STATUS_ORDER}
    for item in row.items:
        counts[model.item_status(item)] += 1
    texts = model.unit_texts(row)
    days = model.unit_review_dates(row)
    history = model.unit_history(row)
    followup = texts["followup"]
    last = row.latest_response
    last_text = ""
    if last:
        last_text = fmt_date(model.local_date(last.get("occurred_at")))
        if last.get("actor_role"):
            last_text += f" · {role_label(last.get('actor_role'))}"
    revisions: Any = " · ".join(fmt_day(d) for d in sorted(days)) if days else "-"      # oldest first: "17/11 · 10/12"
    left = html.Div(
        [
            html.Div([status_chip(row.status),
                      html.Span(_plural(row.pending, "alert_followup.n_unanswered_one", "alert_followup.n_unanswered_many")
                                if row.pending else t("alert_followup.all_answered"), className="fu-overview__pending")],
                     className="fu-overview__status"),
            html.Div([_count_tile(status, counts[status]) for status in STATUS_ORDER], className="fu-counts"),
            html.Dl(
                [html.Dt(t("alert_followup.followup_label")), html.Dd(t(f"alert_followup.followup.{followup or 'none'}")),
                 html.Dt(t("alert_followup.form.responsible")), html.Dd(texts["responsible"] or "-"),
                 html.Dt(t("alert_followup.last_response_label")), html.Dd(last_text or "-"),
                 html.Dt(t("alert_followup.reviews")),
                 html.Dd(html.Details(
                     [html.Summary([html.Span(revisions), html.Span(t("alert_followup.view_history"), className="fu-link")], className="fu-details__summary fu-details__summary--inline"),
                      _history_list(history, with_item=True) if history else html.P(t("alert_followup.no_history"), className="fu-muted")],
                     className="fu-details fu-details--inline"))],
                className="fu-dl",
            ),
        ],
        className="fu-overview__left",
    )
    actions = []
    for item in row.items:
        latest = item.latest_response
        text = str((latest or {}).get("action_taken") or "").strip() or (t("alert_followup.no_response_yet") if not latest else "")
        actions.append(html.Div(
            [status_chip(model.item_status(item), small=True),
             html.Div([html.Strong(item.system_label), f" · {source_name(item.source)} — {text}" if text else "", " ",
                       nav_button("open", item.item_id, t("alert_followup.open"), class_name="fu-link fu-link--button")],
                      className="fu-action__text")],
            className="fu-action"))
    right = html.Div([html.H4(t("alert_followup.latest_actions"), className="fu-h4"), html.Div(actions, className="fu-actions")],
                     className="fu-overview__right")
    return html.Div(
        [
            html.Div([html.I(className="fas fa-circle-info", **{"aria-hidden": "true"}), " ", t("alert_followup.select_alert_banner")],
                     className="fu-banner"),
            html.Section(
                [html.Div([html.H3(t("alert_followup.overview_title"), className="fu-h3"),
                           html.Span(t("alert_followup.overview_caption", alerts=alerts_phrase(row.total)), className="fu-muted")], className="fu-overview__head"),
                 html.Div([left, right], className="fu-overview__grid")],
                className="fu-overview"),
        ]
    )


def _evidence_table(item: model.Item, rows: Sequence[view.EvidenceRow]) -> html.Div:
    body = []
    for ev in rows:
        when = local_text(ev.when, "%d/%m/%Y %H:%M" if item.source == SOURCE_ALERTS else "%d/%m/%Y")
        label: Any = ev.label
        if ev.alert_id:
            label = dcc.Link(ev.label, href=alerts_link(ev.alert_id), className="fu-link", target="_blank")
        body.append(html.Tr([html.Td(when), html.Td(label), html.Td(class_pill(ev.classification)),
                             html.Td(sent_by_text(ev.sent, ev.platform))]))
    head = html.Tr([html.Th(t("alert_followup.col.when"), scope="col"), html.Th(t("alert_followup.col.alert"), scope="col"),
                    html.Th(t("alert_followup.col.severity"), scope="col"), html.Th(t("alert_followup.col.sent_by"), scope="col")])
    return html.Div([html.H3(t("alert_followup.included_alerts"), className="fu-h3"),
                     html.Div(html.Table([html.Thead(head), html.Tbody(body)], className="fu-table"), className="fu-table-wrap",
                              tabIndex=0, role="region", **{"aria-label": t("alert_followup.included_alerts")})])


def render_item_detail(review: model.Review, row: model.UnitRow, item: model.Item) -> html.Div:
    """Screen 3 top: breadcrumb, item header and the evidence table (spec §4.9.1-3)."""
    nb = view.item_neighbours(row, item.item_id)
    evidence = view.evidence_rows(item, review.index, review.ctx.platform_visible(item))
    n = len(item.evidence)
    unit_word = _plural(n, "alert_followup.n_alerts_one", "alert_followup.n_alerts_many") if item.source == SOURCE_ALERTS \
        else _plural(n, "alert_followup.n_records_one", "alert_followup.n_records_many")
    return html.Div(
        [
            nav_button("overview", "", [html.I(className="fas fa-arrow-left", **{"aria-hidden": "true"}), " ", t("alert_followup.back_overview")],
                       class_name="fu-link fu-link--button fu-breadcrumb"),
            html.Div(
                [html.Span([html.I(className="far fa-bell", **{"aria-hidden": "true"}), " ", source_name(item.source)], className="fu-sourcetag"),
                 html.Strong(item.system_label, className="fu-item__system"),
                 html.Span(f"{unit_word} · {fmt_day(view.newest_evidence_day(item))}", className="fu-muted"),
                 status_chip(model.item_status(item), small=True),
                 html.Span(t("alert_followup.item_position", n=nb["position"], total=nb["total"]), className="fu-muted fu-item__pos"),
                 html.Div([nav_button("item-prev", nb["prev"] or "-", [html.I(className="fas fa-arrow-left", **{"aria-hidden": "true"}), " ", t("alert_followup.previous")],
                                      class_name="fu-btn", disabled=not nb["prev"]),
                           nav_button("item-next", nb["next"] or "-", [html.I(className="fas fa-arrow-right", **{"aria-hidden": "true"}), " ", t("alert_followup.next")],
                                      class_name="fu-btn", disabled=not nb["next"])], className="fu-item__buttons")],
                className="fu-item__head"),
            _evidence_table(item, evidence),
        ]
    )


def render_item_history(item: model.Item) -> html.Div:
    """Below the form: "Historial de esta alerta" (spec §4.9.6), newest first."""
    pairs = [(item, response) for response in reversed(item.responses)]
    if not pairs:
        return html.Div(html.P(f"{t('alert_followup.item_history')}: {t('alert_followup.no_previous')}", className="fu-muted"))
    return html.Div([html.H3(t("alert_followup.item_history"), className="fu-h3"), _history_list(pairs, with_item=False)])


def form_footer(role: Optional[str], operator: Optional[str]) -> List[Any]:
    name = (operator or "").strip()
    return [html.I(className="far fa-user", **{"aria-hidden": "true"}), " ", t("alert_followup.will_save_as"), " ",
            html.Strong(role_label(role) or "-"), " · ", name or t("alert_followup.no_operator")]


# --------------------------------------------------------------------------- Resumen


def _summary_tiles(summary: dict, delta: Dict[str, int], compare_label: str) -> List[Any]:
    status = summary["status"]
    def tile(key: str, caption: str, tone: str) -> Any:
        return kpi_tile(status_label(key), status[key], caption, tone=tone,
                        extra=delta_badge(key, delta.get(key, 0), compare_label) if delta.get(key) else None)
    return [
        kpi_tile(t("alert_followup.kpi.units"), summary["units"], t("alert_followup.kpi.units_caption", anormal=summary["anormal"], alerta=summary["alerta"])),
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
    for classification in (ANORMAL, ALERTA):
        data = summary["by_classification"][classification]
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

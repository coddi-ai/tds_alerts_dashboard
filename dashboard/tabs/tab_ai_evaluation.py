"""Evaluación IA · Reportes de aceite: the page layout and the renderers of its screens (route /evaluation/oil).

Static layout (``create_layout``): header with the round and its progress, the Panel de evaluación / Resumen tabs, the report list, the
report area and the evaluation form, and the Resumen filters all exist from the start; callbacks
(``dashboard/callbacks/ai_evaluation_callbacks.py``) fill the regions marked "dynamic" and prefill the form. The renderers here are pure
functions of the frozen example (``src/data/ai_evaluation_store.read_example``) and of the summary
(``src/data/ai_evaluation_view``), so they are testable without a browser.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import dash_bootstrap_components as dbc
import pandas as pd
import plotly.graph_objects as go
from dash import dcc, html

from dashboard.components.labels import essay_label
from dashboard.components.status_chip import status_chip
from src.data import ai_evaluation_store as store
from src.data import ai_evaluation_view as view
from src.i18n import current_language, t

# --------------------------------------------------------------------------- ids shared with the callbacks

IDS = {
    "tab_store": "aie-tab-store", "selected": "aie-selected", "list": "aie-list", "reload": "aie-reload", "goto": "aie-goto",
    "refresh": "aie-refresh", "form_meta": "aie-form-meta", "toast": "aie-toast",
    "progress": "aie-progress", "tab_panel": "aie-tab-panel", "tab_summary": "aie-tab-summary",
    "panel_view": "aie-panel-view", "summary_view": "aie-summary-view", "page": "aie-page",
    "view": "aie-view", "f_client": "aie-f-client", "f_machine": "aie-f-machine", "f_component": "aie-f-component",
    "list_caption": "aie-list-caption", "list_items": "aie-list-items",
    "head": "aie-report-head", "nav_prev": "aie-nav-prev", "nav_next": "aie-nav-next", "nav_count": "aie-nav-count",
    "center": "aie-center", "chart_group": "aie-chart-group", "charts": "aie-charts", "charts_note": "aie-charts-note",
    "form_card": "aie-form-card", "grade": "aie-grade", "justification": "aie-justification",
    "condition": "aie-condition", "anomaly": "aie-anomaly", "tracking": "aie-tracking",
    "sys_condition": "aie-sys-condition", "sys_anomaly": "aie-sys-anomaly", "sys_tracking": "aie-sys-tracking",
    "anomaly_block": "aie-anomaly-block", "tracking_block": "aie-tracking-block",
    "save": "aie-save", "missing": "aie-missing", "notice": "aie-form-notice",
    "s_client": "aie-s-client", "s_machine": "aie-s-machine", "s_component": "aie-s-component", "s_evaluator": "aie-s-evaluator",
    "s_dates": "aie-s-dates", "s_group": "aie-s-group", "s_kpis": "aie-s-kpis", "s_dist": "aie-s-dist", "s_means": "aie-s-means",
    "s_table": "aie-s-table", "s_means_title": "aie-s-means-title", "s_table_title": "aie-s-table-title",
}
ITEM_TYPE = "aie-item"
VIEW_PENDING, VIEW_RESOLVED = store.PENDING, store.RESOLVED
LIST_WINDOW = 200
GRADES = list(range(store.GRADE_MIN, store.GRADE_MAX + 1))
TAB_PANEL, TAB_SUMMARY = "panel", "summary"
ALL = "__all__"       # "todos" in a dropdown: an empty value is not a reliable option value

CHART_HEIGHT = 190
LINE_COLOR = "#0b5ed7"
MARGINAL_COLOR = "#e8730c"
CONDENATORIO_COLOR = "#c92a2a"
LOWER_COLOR = "#6f42c1"


# --------------------------------------------------------------------------- small helpers


def num(value: Any, decimals: int = 2, *, fixed: bool = False) -> str:
    return view.number_text(value, decimals, decimal_comma=current_language() == "es", fixed=fixed)


def day_text(day: Optional[str]) -> str:
    """``2026-12-11`` -> ``11-12-2026`` (the date format of the mockups)."""
    if not day:
        return "—"
    parts = str(day)[:10].split("-")
    return "-".join(reversed(parts)) if len(parts) == 3 else str(day)


def group_label(group: str) -> str:
    key = f"ai_eval.group.{group}"
    label = t(key)
    return group if label == key else label


def machine_text(value: Any) -> str:
    return str(value or "").strip()


def select_options(values: Sequence[str], all_key: str) -> List[dict]:
    return [{"label": t(all_key), "value": ALL}] + [{"label": str(value), "value": str(value)} for value in values]


def _dropdown(component_id: str, options: List[dict], value: Any = ALL, label_key: Optional[str] = None) -> html.Div:
    return html.Div(
        [
            html.Label(t(label_key), htmlFor=component_id, className="aie-field-label") if label_key else None,
            dcc.Dropdown(id=component_id, options=options, value=value, clearable=False, searchable=True, className="aie-select"),
        ],
        className="aie-field",
    )


def estado_chip(estado: Optional[str]) -> html.Span:
    if estado is None:
        return html.Span(t("ai_eval.estado.sin_limite"), className="aie-estado aie-estado--none")
    return html.Span(t(f"ai_eval.estado.{estado}"), className=f"aie-estado aie-estado--{estado}")


# --------------------------------------------------------------------------- static layout


def _choice_buttons(component_id: str, options: List[dict], class_name: str) -> dcc.RadioItems:
    return dcc.RadioItems(id=component_id, options=options, value=None, className=f"aie-choices {class_name}",
                          labelClassName="aie-choice", inputClassName="aie-choice__input")


def _bien_mal(component_id: str) -> dcc.RadioItems:
    return _choice_buttons(component_id, [{"label": t("ai_eval.bien"), "value": store.GOOD}, {"label": t("ai_eval.mal"), "value": store.BAD}],
                           "aie-choices--pair")


def _label_block(number: int, title_key: str, block_id: str, system_id: str, choices_id: str) -> html.Div:
    return html.Div(
        [
            html.H3(f"{number}. {t(title_key)}", className="aie-form-h"),
            html.P([t("ai_eval.system"), " ", html.Strong(id=system_id)], className="aie-system"),
            html.Div(_bien_mal(choices_id), className="aie-choices-wrap"),
            html.P(t("ai_eval.no_data_not_asked"), className="aie-nodata-note"),
        ],
        id=block_id, className="aie-form-block",
    )


def _form() -> html.Aside:
    return html.Aside(
        [
            html.H2(t("ai_eval.form.title"), className="aie-form-title"),
            html.Div(
                [
                    html.H3(f"1. {t('ai_eval.form.ai_comment')}", className="aie-form-h"),
                    _choice_buttons(IDS["grade"], [{"label": str(n), "value": n} for n in GRADES], "aie-choices--grade"),
                    html.Div([html.Span(t("ai_eval.form.grade_low")), html.Span(t("ai_eval.form.grade_high"))], className="aie-grade-scale"),
                    html.Label(t("ai_eval.form.justification"), htmlFor=IDS["justification"], className="aie-field-label"),
                    dcc.Textarea(id=IDS["justification"], value="", maxLength=store.MAX_JUSTIFICATION_CHARS, className="aie-textarea",
                                 placeholder=t("ai_eval.form.justification_placeholder"), rows=4),
                ],
                className="aie-form-block",
            ),
            html.Div(
                [
                    html.H3(f"2. {t('ai_eval.form.condition')}", className="aie-form-h"),
                    html.P([t("ai_eval.system"), " ", html.Strong(id=IDS["sys_condition"])], className="aie-system"),
                    html.Div(_bien_mal(IDS["condition"]), className="aie-choices-wrap"),
                ],
                className="aie-form-block",
            ),
            _label_block(3, "ai_eval.form.anomaly", IDS["anomaly_block"], IDS["sys_anomaly"], IDS["anomaly"]),
            _label_block(4, "ai_eval.form.tracking", IDS["tracking_block"], IDS["sys_tracking"], IDS["tracking"]),
            html.Button(t("ai_eval.form.save_next"), id=IDS["save"], n_clicks=0, type="button", disabled=True, className="aie-save"),
            html.P("", id=IDS["missing"], className="aie-missing", role="status"),
            html.Div(id=IDS["notice"], role="status", **{"aria-live": "polite"}),
        ],
        id=IDS["form_card"], className="aie-form", **{"aria-label": t("ai_eval.form.title")},
    )


def _panel(groups: Sequence[str]) -> html.Div:
    left = html.Aside(
        [
            dcc.RadioItems(id=IDS["view"], value=VIEW_PENDING, className="aie-toggle", labelClassName="aie-toggle__item",
                           inputClassName="aie-toggle__input",
                           options=[{"label": t("ai_eval.pending"), "value": VIEW_PENDING}, {"label": t("ai_eval.resolved"), "value": VIEW_RESOLVED}]),
            _dropdown(IDS["f_client"], select_options([], "ai_eval.client_all")),
            _dropdown(IDS["f_machine"], select_options([], "ai_eval.machine_all")),
            _dropdown(IDS["f_component"], select_options([], "ai_eval.component_all")),
            html.P(t("ai_eval.sort_caption"), className="aie-caption"),
            html.Div(id=IDS["list_items"], className="aie-list", role="list"),
            html.P("", id=IDS["list_caption"], className="aie-caption"),
        ],
        className="aie-left", **{"aria-label": t("ai_eval.list_label")},
    )
    center = html.Section(
        [
            html.Div(
                [
                    html.Div(id=IDS["head"]),
                    html.Div(
                        [
                            html.Button("‹", id=IDS["nav_prev"], n_clicks=0, type="button", className="aie-nav-btn", title=t("ai_eval.prev"),
                                        **{"aria-label": t("ai_eval.prev")}),
                            html.Span("", id=IDS["nav_count"], className="aie-nav-count"),
                            html.Button("›", id=IDS["nav_next"], n_clicks=0, type="button", className="aie-nav-btn", title=t("ai_eval.next"),
                                        **{"aria-label": t("ai_eval.next")}),
                        ],
                        className="aie-nav",
                    ),
                ],
                className="aie-card",
            ),
            html.Div(id=IDS["center"]),
            html.Div(
                [
                    html.H2(t("ai_eval.trend.title"), className="aie-card-title"),
                    dcc.RadioItems(id=IDS["chart_group"], value=None, className="aie-pills",
                                   options=[], labelClassName="aie-pill",     # filled per report by chart_group_options
                                   inputClassName="aie-pill__input"),
                    html.Div(id=IDS["charts"], className="aie-charts"),
                    html.P("", id=IDS["charts_note"], className="aie-caption"),
                ],
                className="aie-card aie-trend",
            ),
        ],
        className="aie-center",
    )
    return html.Div([left, center, _form()], id=IDS["panel_view"], className="aie-grid")


def _summary_panel() -> html.Div:
    def drop(component_id: str, all_key: str) -> html.Div:
        return html.Div(dcc.Dropdown(id=component_id, options=[{"label": t(all_key), "value": ALL}], value=ALL, clearable=False, searchable=True,
                                     className="aie-select", style={"minWidth": "170px"}), className="aie-field")

    return html.Div(
        [
            html.Div(
                [
                    drop(IDS["s_client"], "ai_eval.client_all"),
                    drop(IDS["s_machine"], "ai_eval.machine_all"),
                    drop(IDS["s_component"], "ai_eval.component_all"),
                    drop(IDS["s_evaluator"], "ai_eval.evaluator_all"),
                    html.Div(dcc.DatePickerRange(id=IDS["s_dates"], display_format="DD-MM-YYYY", start_date_placeholder_text=t("ai_eval.date_from"),
                                                 end_date_placeholder_text=t("ai_eval.date_to"), clearable=True, className="aie-dates"),
                             className="aie-field"),
                ],
                className="aie-filters",
            ),
            html.Div(id=IDS["s_kpis"], className="aie-kpis"),
            html.Div(
                [
                    html.Div([html.H2(t("ai_eval.summary.distribution"), className="aie-card-title"), dcc.Graph(id=IDS["s_dist"], config={"displayModeBar": False})],
                             className="aie-card"),
                    html.Div(
                        [
                            html.Div(
                                [
                                    html.H2(id=IDS["s_means_title"], className="aie-card-title"),
                                    html.Div(
                                        [
                                            html.Label(t("ai_eval.summary.group_by"), htmlFor=IDS["s_group"], className="aie-field-label"),
                                            dcc.Dropdown(id=IDS["s_group"], value="machine", clearable=False, searchable=False, className="aie-select",
                                                         style={"minWidth": "210px"},
                                                         options=[{"label": t(f"ai_eval.group_by.{name}"), "value": name} for name in view.GROUP_BY]),
                                        ],
                                        className="aie-groupby",
                                    ),
                                ],
                                className="aie-card-head",
                            ),
                            html.Div(id=IDS["s_means"]),
                        ],
                        className="aie-card",
                    ),
                ],
                className="aie-two",
            ),
            html.Div([html.H2(id=IDS["s_table_title"], className="aie-card-title"), html.Div(id=IDS["s_table"])], className="aie-card"),
        ],
        id=IDS["summary_view"], className="aie-summary", style={"display": "none"},
    )


def not_allowed_layout() -> html.Div:
    return html.Div(html.P(t("ai_eval.not_allowed")), className="aie-page")


def create_layout(round_doc: Optional[dict] = None, mode: str = "local") -> html.Div:
    groups = view.ordered_groups((round_doc or {}).get("essay_groups") or {})
    local_notice = html.Div([html.I(className="fas fa-triangle-exclamation", **{"aria-hidden": "true"}), " ", t("ai_eval.local_mode")],
                            className="aie-notice", role="status") if mode == "local" else None
    if round_doc is None:
        return html.Div([_header(None), html.Div(t("ai_eval.no_round"), className="aie-empty", role="status")], className="aie-page")
    return html.Div(
        [
            _header(round_doc),
            html.Div(
                [
                    html.Button(t("ai_eval.tab_panel"), id=IDS["tab_panel"], n_clicks=0, type="button", className="aie-tab aie-tab--active"),
                    html.Button(t("ai_eval.tab_summary"), id=IDS["tab_summary"], n_clicks=0, type="button", className="aie-tab"),
                ],
                className="aie-tabs", role="tablist",
            ),
            local_notice,
            _panel(groups),
            _summary_panel(),
            dcc.Store(id=IDS["tab_store"], data=TAB_PANEL),
            dcc.Store(id=IDS["selected"], data=None),
            dcc.Store(id=IDS["list"], data={"keys": [], "view": VIEW_PENDING}),
            dcc.Store(id=IDS["reload"], data=None),
            dcc.Store(id=IDS["goto"], data=None),
            dcc.Store(id=IDS["refresh"], data=0),
            dcc.Store(id=IDS["form_meta"], data=None),
            dbc.Toast(id=IDS["toast"], is_open=False, duration=3500, header=None, dismissable=False, className="aie-toast"),
        ],
        id=IDS["page"], className="aie-page",
    )


def _header(round_doc: Optional[dict]) -> html.Header:
    return html.Header(
        [
            html.Div([html.H1(t("ai_eval.title"), className="aie-title"), html.P(t("ai_eval.subtitle", x=(round_doc or {}).get("min_samples", 20)),
                                                                                  className="aie-subtitle")]),
            html.Div(id=IDS["progress"], className="aie-progress"),
        ],
        className="aie-header",
    )


# --------------------------------------------------------------------------- progress, toggle, list


def progress_block(round_doc: dict, master: dict) -> html.Div:
    total, done = int(master.get("total", 0)), int(master.get("resolved", 0))
    pct = 0 if total == 0 else round(100.0 * done / total)
    return html.Div(
        [
            html.Div([html.Span(t("ai_eval.progress_round", n=round_doc.get("number", ""))),
                      html.Strong(t("ai_eval.progress_done", done=f"{done:,}".replace(",", "." if current_language() == "es" else ","),
                                    total=f"{total:,}".replace(",", "." if current_language() == "es" else ",")))], className="aie-progress__text"),
            html.Div(html.Div(style={"width": f"{pct}%"}, className="aie-progress__fill"), className="aie-progress__bar", role="progressbar",
                     **{"aria-valuenow": str(done), "aria-valuemin": "0", "aria-valuemax": str(total)}),
        ]
    )


def toggle_options(pending: int, resolved: int) -> List[dict]:
    return [
        {"label": f"{t('ai_eval.pending')} {pending:,}".replace(",", "."), "value": VIEW_PENDING},
        {"label": f"{t('ai_eval.resolved')} {resolved:,}".replace(",", "."), "value": VIEW_RESOLVED},
    ]


def list_items(rows: Sequence[dict], selected: Optional[str], evaluations: Dict[str, dict], *, total: int, window_start: int) -> List[Any]:
    """The cards of a window of the filtered list. Each is a button (keyboard and screen-reader friendly) with an ASCII pattern id."""
    items: List[Any] = []
    for row in rows:
        key = row["report_key"]
        grade = (evaluations.get(key) or {}).get("ai_comment_grade") if row["status"] == store.RESOLVED else None
        classes = "aie-item" + (" aie-item--selected" if key == selected else "")
        items.append(html.Button(
            [
                html.Span([html.Strong(row["unit"], className="aie-item__unit"), status_chip(row["report_status"])], className="aie-item__top"),
                html.Span(machine_text(row["component"]), className="aie-item__component"),
                html.Span(f"{day_text(row['sample_date'])} · {row['client']}", className="aie-item__meta"),
                html.Span(t("ai_eval.grade_badge", grade=grade), className="aie-item__grade") if grade is not None else None,
            ],
            id={"type": ITEM_TYPE, "key": key}, n_clicks=0, type="button", className=classes,
            **{"aria-current": "true" if key == selected else "false", "role": "listitem"},
        ))
    return items


def list_caption(total: int, shown: int) -> str:
    if total == 0:
        return t("ai_eval.list_empty")
    return t("ai_eval.list_window", shown=shown, total=total) if shown < total else ""


# --------------------------------------------------------------------------- report: header, comment, table


def report_head(example: dict) -> html.Div:
    hours = example.get("oil_hours")
    meta = [
        example["client"], machine_text(example["machine_name"]), t("ai_eval.sample_on", date=day_text(view_day(example["sample_date"]))),
        t("ai_eval.oil_hours", hours=num(hours, 1)) if hours is not None else None, t("ai_eval.report_id", id=example["sample_number"]),
    ]
    return html.Div(
        [
            html.H2(f"{example['unit_id']} · {machine_text(example['component_name'])}", className="aie-report-title"),
            html.P(" · ".join(item for item in meta if item), className="aie-report-meta"),
        ]
    )


def view_day(value: Any) -> str:
    return "" if value is None else str(value)[:10]


def ai_comment(example: dict) -> html.Div:
    return html.Div(
        [html.H3(t("ai_eval.ai_comment_title"), className="aie-comment__title"), html.P(example.get("ai_recommendation") or "", className="aie-comment__text")],
        className="aie-comment",
    )


def _limit_text(low: Optional[float], high: Optional[float]) -> str:
    if high is None:
        return "—"
    return f"{num(low)}–{num(high)}" if low is not None else num(high)


def values_table(example: dict, essay_groups: Dict[str, str]) -> html.Div:
    tables = view.table_groups(example, essay_groups)
    problem = view.limits_problem(example)
    blocks: List[Any] = [html.H2(t("ai_eval.values.title"), className="aie-card-title")]
    if problem:
        blocks.append(html.P([html.I(className="fas fa-circle-info", **{"aria-hidden": "true"}), " ",
                              t(f"ai_eval.limits_missing.{problem}", machine=machine_text(example["machine_name"]),
                                component=machine_text(example["component_name"]))], className="aie-limits-note", role="note"))
    if not tables:
        blocks.append(html.P(t("ai_eval.values.empty"), className="aie-caption"))
    for table in tables:
        if not table.rows:                    # only essays without a limit: the note below names them
            if not problem:
                blocks.append(html.P([html.Strong(group_label(table.group)), ": ", t("ai_eval.limits_missing.essays", essays=", ".join(str(essay_label(e)) for e in table.without_limits))],
                                     className="aie-limits-note aie-limits-note--small", role="note"))
            continue
        header = html.Tr([html.Th(group_label(table.group), scope="col", className="aie-th-name")] +
                         [html.Th(t(f"ai_eval.values.{name}"), scope="col", className="aie-th-num") for name in ("actual", "previous", "marginal", "condenatorio")] +
                         [html.Th(t("ai_eval.values.estado"), scope="col", className="aie-th-estado")])
        body = []
        for row in table.rows:
            body.append(html.Tr([
                html.Th(essay_label(row.essay), scope="row", className="aie-td-name"),
                html.Td(num(row.value), className="aie-td-num aie-td-actual"),
                html.Td(num(row.previous), className="aie-td-num"),
                html.Td(_limit_text(*row.marginal), className="aie-td-num"),
                html.Td(_limit_text(*row.condenatorio), className="aie-td-num"),
                html.Td(estado_chip(row.estado), className="aie-td-estado"),
            ]))
        blocks.append(html.Table([html.Thead(header), html.Tbody(body)], className="aie-table"))
        if table.without_limits and not problem:
            blocks.append(html.P(t("ai_eval.limits_missing.essays", essays=", ".join(str(essay_label(e)) for e in table.without_limits)),
                                 className="aie-limits-note aie-limits-note--small", role="note"))
    return html.Div(blocks, className="aie-card")


# --------------------------------------------------------------------------- trend charts


def trend_figure(example: dict, essay: str) -> go.Figure:
    """One essay up to the sample date: the series, the sample highlighted, and the limits of the sample as dashed lines."""
    series = view.chart_series(example, essay)
    dates, values, band = series["dates"], series["values"], series["band"]
    figure = go.Figure()
    if dates:
        span = [dates[0], dates[-1]]
        if span[0] == span[1]:
            start = (pd.Timestamp(span[0]) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            end = (pd.Timestamp(span[1]) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            span = [start, end]
        for key, name, color, dash_style in (("LSM", t("ai_eval.trend.marginal"), MARGINAL_COLOR, "dash"), ("LSC", t("ai_eval.trend.condenatorio"), CONDENATORIO_COLOR, "dot"),
                                             ("LIM", t("ai_eval.trend.marginal_low"), LOWER_COLOR, "dash"), ("LIC", t("ai_eval.trend.condenatorio_low"), LOWER_COLOR, "dot")):
            limit = (band or {}).get(key)
            if limit is None or (key in ("LIM", "LIC") and not ((band or {}).get("LIC") is not None and (band or {}).get("LIM") is not None)):
                continue
            figure.add_trace(go.Scatter(x=span, y=[limit, limit], mode="lines", name=f"{name} ({num(limit)})", line=dict(color=color, width=1.4, dash=dash_style),
                                        hovertemplate=f"{name}: {num(limit)}<extra></extra>"))
        figure.add_trace(go.Scatter(x=dates, y=values, mode="lines+markers", name=str(essay_label(essay)), line=dict(color=LINE_COLOR, width=2),
                                    marker=dict(size=[6] * (len(values) - 1) + [10], color=LINE_COLOR), hovertemplate="%{x|%d-%m-%Y}: %{y}<extra></extra>"))
    figure.update_layout(
        height=CHART_HEIGHT, margin=dict(l=36, r=10, t=8, b=28), showlegend=False, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(showgrid=False, tickformat="%d-%m-%y", nticks=4), yaxis=dict(gridcolor="#e2e8f0", zeroline=False), hovermode="x unified",
    )
    return figure


def trend_group_options(example: dict, essay_groups: Dict[str, str]) -> List[dict]:
    """The selector of the trend charts: every group of this sample that has data to plot."""
    return [{"label": group_label(group), "value": group} for group in view.chart_groups(example, essay_groups)]


def trend_charts(example: dict, essay_groups: Dict[str, str], group: Optional[str]) -> List[Any]:
    essays = view.chart_essays(example, essay_groups, group) if group else []
    if not essays:
        return [html.P(t("ai_eval.trend.empty"), className="aie-caption")]
    cards = []
    for essay in essays:
        series = view.chart_series(example, essay)
        cards.append(html.Div(
            [
                html.Div([html.Span(essay_label(essay), className="aie-chart__name"),
                          html.Span(num(series["sample_value"]), className="aie-chart__value")], className="aie-chart__head"),
                dcc.Graph(figure=trend_figure(example, essay), config={"displayModeBar": False, "staticPlot": False}, className="aie-chart__graph"),
            ],
            className="aie-chart",
        ))
    return cards


def trend_note(example: dict) -> str:
    window = (example.get("history") or {}).get("window") or {}
    return t("ai_eval.trend.note", start=day_text(window.get("start")), end=day_text(window.get("end") or view_day(example.get("sample_date"))))


def empty_center() -> html.Div:
    return html.Div(t("ai_eval.empty_selection"), className="aie-empty", role="status")


# --------------------------------------------------------------------------- Resumen


def _pct(block: dict) -> str:
    return "—" if block["pct"] is None else f"{num(block['pct'], 0)} %"


def _sub(block: dict) -> str:
    return t("ai_eval.summary.of", good=block["good"], applicable=block["applicable"])


def _kpi(title: str, value: str, sub: str) -> html.Div:
    return html.Div([html.Span(title, className="aie-kpi__title"), html.Strong(value, className="aie-kpi__value"), html.Span(sub, className="aie-kpi__sub")], className="aie-kpi")


def summary_kpis(summary: dict) -> List[html.Div]:
    evaluated_sub = t("ai_eval.summary.evaluated_of", total=f"{summary['total']:,}".replace(",", "."),
                      pct=num(summary["evaluated_pct"], 0) if summary["evaluated_pct"] is not None else "0")
    return [
        _kpi(t("ai_eval.summary.kpi_evaluated"), f"{summary['evaluated']:,}".replace(",", "."), evaluated_sub),
        _kpi(t("ai_eval.summary.kpi_mean"), num(summary["mean_grade"], 1, fixed=True), t("ai_eval.summary.scale")),
        _kpi(t("ai_eval.summary.kpi_condition"), _pct(summary["condition"]), _sub(summary["condition"])),
        _kpi(t("ai_eval.summary.kpi_anomaly"), _pct(summary["anomaly"]), _sub(summary["anomaly"])),
        _kpi(t("ai_eval.summary.kpi_tracking"), _pct(summary["tracking"]), _sub(summary["tracking"])),
    ]


def distribution_figure(summary: dict) -> go.Figure:
    grades = list(summary["distribution"])
    counts = [summary["distribution"][grade] for grade in grades]
    figure = go.Figure(go.Bar(x=[str(g) for g in grades], y=counts, text=counts, textposition="outside", marker_color=LINE_COLOR, cliponaxis=False,
                              hovertemplate=t("ai_eval.summary.dist_hover") + "<extra></extra>"))
    figure.update_layout(height=300, margin=dict(l=20, r=10, t=24, b=30), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", showlegend=False,
                         xaxis=dict(title=None, type="category"), yaxis=dict(visible=False, range=[0, max(counts + [1]) * 1.18]), bargap=0.25)
    return figure


def means_bars(summary: dict) -> Any:
    if not summary["groups"]:
        return html.P(t("ai_eval.summary.empty"), className="aie-caption")
    rows = []
    for group in summary["groups"]:
        width = max(0.0, min(100.0, 100.0 * group["mean"] / store.GRADE_MAX))
        rows.append(html.Div(
            [
                html.Span(group["group"], className="aie-bar__label"),
                html.Div(html.Div(style={"width": f"{width:.1f}%"}, className="aie-bar__fill"), className="aie-bar__track", role="img",
                         **{"aria-label": t("ai_eval.summary.bar_aria", group=group["group"], mean=num(group["mean"], 1, fixed=True))}),
                html.Strong(num(group["mean"], 1, fixed=True), className="aie-bar__value"),
                html.Span(f"n = {group['n']}", className="aie-bar__n"),
            ],
            className="aie-bar",
        ))
    return html.Div(rows, className="aie-bars")


def detail_table(summary: dict) -> Any:
    if not summary["groups"]:
        return html.P(t("ai_eval.summary.empty"), className="aie-caption")
    header = html.Tr([html.Th(t("ai_eval.summary.col_group"), scope="col")] +
                     [html.Th(t(f"ai_eval.summary.col_{name}"), scope="col", className="aie-th-num") for name in ("n", "mean", "condition", "anomaly", "tracking")])
    body = [html.Tr([html.Th(group["group"], scope="row", className="aie-td-name"), html.Td(group["n"], className="aie-td-num"),
                     html.Td(num(group["mean"], 1, fixed=True), className="aie-td-num"), html.Td(_pct(group["condition"]), className="aie-td-num"),
                     html.Td(_pct(group["anomaly"]), className="aie-td-num"), html.Td(_pct(group["tracking"]), className="aie-td-num")])
            for group in summary["groups"]]
    return html.Table([html.Thead(header), html.Tbody(body)], className="aie-table aie-table--summary")

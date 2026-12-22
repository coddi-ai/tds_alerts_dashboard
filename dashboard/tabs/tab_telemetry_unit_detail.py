"""Telemetry unit detail: why the unit is in its status and what supports it (spec R6–R10).

Context bar, status banner, "Por qué" card with the checklist, then a master–detail explorer: the component
and group tree on the left, and on the right the verdict of the chosen signal, its evidence chart and three
context tiles. The right pane is rendered by the callbacks of ``telemetry_callbacks``.
"""

from src.i18n import t
from dash import html, dcc
import dash_bootstrap_components as dbc


def create_telemetry_unit_detail_layout() -> html.Div:
    return html.Div([
        # Selection chain (unchanged semantics): component -> group -> signal.
        dcc.Store(id="telemetry-detail-component"),
        dcc.Store(id="telemetry-detail-group"),
        dcc.Store(id="telemetry-detail-signal"),
        dcc.Store(id="telemetry-detail-groups-expanded"),
        dcc.Store(id="telemetry-detail-components-expanded"),
        dcc.Store(id="telemetry-signals-expanded"),                       # the group list's "other signals" are open
        dcc.Store(id="telemetry-evidence-view", storage_type="session"),  # the evidence tab outlives signal / unit changes

        html.Div([
            html.Label(t("tab_alerts_detail.unidad"), htmlFor="telemetry-detail-unit-selector", className="tg-field__label"),
            html.Div(dcc.Dropdown(id="telemetry-detail-unit-selector",
                                  placeholder=t("tab_telemetry_unit_detail.seleccione_una_unidad"),
                                  clearable=False, searchable=True), className="tg-context__select"),
            html.Div([
                html.Button(html.I(className="fas fa-chevron-left", **{"aria-hidden": "true"}), id="telemetry-detail-prev",
                            n_clicks=0, type="button", className="tg-icon-button",
                            **{"aria-label": t("telemetry_health.unit_previous")}),
                html.Button(html.I(className="fas fa-chevron-right", **{"aria-hidden": "true"}), id="telemetry-detail-next",
                            n_clicks=0, type="button", className="tg-icon-button",
                            **{"aria-label": t("telemetry_health.unit_next")}),
                html.Span(id="telemetry-detail-position", className="tg-context__caption"),
            ], id="telemetry-detail-nav", className="tg-context__nav"),
        ], className="tg-card tg-context"),

        html.Div(id="telemetry-detail-unit-header"),
        dcc.Loading(html.Div(id="telemetry-detail-unit-why"), type="circle"),

        html.Div([
            html.Div(dcc.Loading(html.Div(id="telemetry-detail-tree"), type="circle"), className="tg-explorer__left"),
            html.Div([
                html.Div(id="telemetry-group-card"),
                html.Div(id="telemetry-evidence-group"),
                html.Div([
                    html.H3(id="telemetry-evidence-title", className="tg-card__title"),
                    html.Div(id="telemetry-evidence-switcher"),
                    html.Div(id="telemetry-evidence-subtitle", className="tg-card__sub"),
                    html.Div([
                        html.Div([
                            html.Label(t("telemetry_health.window_label"), htmlFor="telemetry-evidence-window", className="tg-field__label"),
                            dbc.RadioItems(id="telemetry-evidence-window",
                                           options=[{"label": t(f"telemetry_health.window_{n}"), "value": n}
                                                    for n in (14, 30, 60, 90)],
                                           value=30, className="btn-group tg-segmented", inputClassName="btn-check",
                                           labelClassName="btn btn-outline-primary btn-sm", labelCheckedClassName="active"),
                        ], className="tg-field", id="telemetry-evidence-window-field"),
                        html.Div([
                            html.Label(t("telemetry_health.smoothing_label"), htmlFor="telemetry-evidence-smooth", className="tg-field__label"),
                            dbc.RadioItems(id="telemetry-evidence-smooth",
                                           options=[{"label": t("telemetry_health.smoothing_6"), "value": 6},
                                                    {"label": t("telemetry_health.smoothing_12"), "value": 12}],
                                           value=6, className="btn-group tg-segmented", inputClassName="btn-check",
                                           labelClassName="btn btn-outline-primary btn-sm", labelCheckedClassName="active"),
                        ], className="tg-field", id="telemetry-evidence-smooth-field", style={"display": "none"}),
                        html.Div(dbc.Checkbox(id="telemetry-evidence-readings", label=t("telemetry_health.show_readings"), value=True,
                                              className="tg-controls__check"),
                                 id="telemetry-evidence-readings-field", style={"display": "none"}),
                        html.Div(dbc.Checkbox(id="telemetry-evidence-minmax", label=t("telemetry_health.show_minmax"), value=False,
                                              className="tg-controls__check"),
                                 id="telemetry-evidence-minmax-field", style={"display": "none"}),
                        html.Div(id="telemetry-evidence-badge", className="tg-badge-slot"),
                    ], className="tg-controls"),
                    dcc.Loading(html.Div(id="telemetry-evidence-chart"), type="circle"),
                ], className="tg-card tg-evidence"),
                html.Div(id="telemetry-evidence-tiles", className="tg-ctx-row"),
            ], className="tg-explorer__right"),
        ], className="tg-explorer"),
    ], className="tg-page")

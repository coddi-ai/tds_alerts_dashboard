"""Layout of Análisis Histórico de Flota (EMIN): header, tabs, data notice, Flota and Historial por equipo."""

from dash import dcc, html
import dash_bootstrap_components as dbc

from dashboard.components.emin_beta import CATEGORIES
from dashboard.components.emin_daily import daily_card
from dashboard.components.emin_ui import card
from src.i18n import t


def _week_select(prefix: str):
    return html.Div([
        html.Label(t("emin_view.week_filter"), htmlFor=f"{prefix}-week-select", className="eh-label"),
        dbc.Select(id=f"{prefix}-week-select", value="__all__", size="sm", disabled=True,
                   class_name="eh-select"),
    ], className="eh-support__week")


def _support_panel(kind: str, *, controls=None):
    """"Registros de apoyo": a collapsible panel (open by default) with the week select and the paged table."""
    prefix = f"emin-beta-{kind}"
    return html.Details([
        html.Summary([html.Span(t("emin_view.support_title"), className="eh-support__title"),
                      html.Span(id=f"{prefix}-summary")]),
        html.Div([
            dcc.Store(id=f"{prefix}-page", data=0),
            dcc.Store(id=f"{prefix}-week"),
            html.Div(id=f"{prefix}-week-label", className="eh-note", role="status"),
            html.Div([_week_select(prefix), controls], className="eh-support__controls"),
            dcc.Loading(html.Div(id=f"{prefix}-rows"), type="circle"),
            html.Div([
                dbc.Button(t("emin_history.chronology_previous"), id=f"{prefix}-previous",
                           outline=True, color="secondary", size="sm", disabled=True),
                dbc.Button(t("emin_history.chronology_next"), id=f"{prefix}-next",
                           outline=True, color="secondary", size="sm", disabled=True),
            ], className="d-flex gap-2 mt-2"),
        ], className="eh-support__body"),
    ], open=True, className="eh-support")


def _all_records_browser():
    """The free-text record browser; unchanged by the redesign."""
    return html.Details([
        html.Summary(t("emin_beta.browse_all_records")),
        html.Div([
            html.P(t("emin_beta.records_note"), className="small text-muted mb-2"),
            dbc.Row([
                dbc.Col([
                    html.Label(t("emin_beta.evidence_type"), htmlFor="emin-beta-record-category", className="fleet-search__label"),
                    dcc.Dropdown(id="emin-beta-record-category", clearable=False, value="__all__", options=[
                        {"label": t("emin_beta.all_records"), "value": "__all__"},
                        {"label": t("emin_beta.see_abnormal_oil"), "value": "abnormal_oil"},
                        *[{"label": t(f"emin_beta.category_{category}"), "value": category} for category in CATEGORIES],
                    ]),
                ], xs=12, md=4),
                dbc.Col([
                    html.Label(t("emin_beta.search_records"), htmlFor="emin-beta-record-search", className="fleet-search__label"),
                    dcc.Input(id="emin-beta-record-search", type="search", debounce=.4, value="",
                              className="form-control", placeholder=t("emin_beta.search_placeholder")),
                ], xs=12, md=8),
            ], class_name="g-2 mb-3"),
            dcc.Store(id="emin-beta-record-page", data=0),
            dcc.Loading(html.Div(id="emin-beta-records"), type="circle"),
            html.Div([
                dbc.Button(t("emin_history.chronology_previous"), id="emin-beta-record-previous",
                           outline=True, color="secondary", size="sm", disabled=True),
                dbc.Button(t("emin_history.chronology_next"), id="emin-beta-record-next",
                           outline=True, color="secondary", size="sm", disabled=True),
            ], className="d-flex gap-2 mt-3"),
        ], className="mt-3"),
    ], className="emin-beta-disclosure")


def _ranking_card():
    group_filter = html.Div([
        html.Label(t("emin_history.filter_group"), htmlFor="emin-beta-group", className="eh-label"),
        dbc.Select(id="emin-beta-group", value="__all__", class_name="eh-select"),
    ], className="eh-ranking__filter")
    return card([
        dcc.Loading(html.Div(id="emin-beta-ranking"), type="circle"),
        html.P(t("emin_view.ranking_caption"), className="eh-note"),
    ], title=t("emin_view.ranking_title"), icon="fas fa-list-ul", subtitle=t("emin_view.ranking_subtitle"),
        aside=group_filter, card_id="emin-history-ranking")


def _unit_panel():
    only_alert = dbc.Checkbox(id="emin-beta-oil-red", value=False, label=t("emin_view.only_alert_samples"),
                              class_name="eh-support__check")
    return [
        html.Div([
            html.Label(t("emin_beta.team"), htmlFor="emin-history-unit", className="eh-label"),
            dbc.Select(id="emin-history-unit", class_name="eh-select"),
        ], className="eh-unit-select"),
        dcc.Loading(html.Div(id="emin-history-unit-header"), type="circle"),
        html.Div(id="emin-history-unit-summary", className="eh-pair-host"),
        html.Div(id="emin-history-unit-weekly"),
        card([html.Div(id="emin-beta-milestones-top"), _support_panel("milestones")],
             title=t("emin_view.evidence_title"), icon="fas fa-wrench", subtitle=t("emin_view.evidence_subtitle"),
             card_id="evidencia"),
        card([html.Div(id="emin-beta-oil-top"), _support_panel("oil", controls=only_alert)],
             title=t("emin_view.oil_title"), icon="fas fa-oil-can", subtitle=t("emin_view.oil_subtitle"),
             card_id="aceite"),
        _all_records_browser(),
    ]


def create_layout():
    tab_style = {"className": "custom-tab pred-tab",
                 "selected_className": "custom-tab--selected pred-tab--selected"}
    return html.Div([
        html.Div([
            html.Div([
                html.H2([html.I(className="fas fa-history me-2", **{"aria-hidden": "true"}),
                         t("emin_history.title"),
                         dbc.Badge("Beta", color="secondary", class_name="ms-2 align-middle")],
                        className="text-primary mb-1 emin-beta-title"),
                html.P(id="emin-beta-cutoff", className="eh-header__subtitle", role="status"),
            ]),
            html.Div(id="emin-history-sources", className="eh-header__sources"),
        ], className="eh-header"),
        dcc.Store(id="emin-beta-package"),
        dcc.Tabs(id="emin-history-view-tabs", value="fleet", children=[
            dcc.Tab(label=t("emin_beta.fleet_tab"), value="fleet", **tab_style),
            dcc.Tab(label=t("emin_beta.unit_tab"), value="unit", **tab_style),
        ], className="mb-3"),
        html.Div(id="emin-history-fallback"),
        html.Div(id="emin-history-notice"),
        html.Div([
            dcc.Loading(html.Div(id="emin-beta-fleet"), type="circle"),
            _ranking_card(),
            daily_card(),
        ], id="emin-history-overview-panel"),
        html.Div(_unit_panel(), id="emin-history-detail-panel", style={"display": "none"}),
    ], className="container-fluid p-4 emin-history-page emin-beta-page eh-page")

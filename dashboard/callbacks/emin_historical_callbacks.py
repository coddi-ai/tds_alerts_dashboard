"""Authorized EMIN callbacks. Metrics and evidence classifications come from the package."""

from dash import ClientsideFunction, Input, Output, State, callback, ctx
import dash_bootstrap_components as dbc

from dashboard.auth import allowed_clients
from dashboard.components.emin_beta import evidence_page
from dashboard.components.emin_fleet import fleet_position, fleet_ranking, fleet_summary
from dashboard.components.emin_ui import data_notice, day_label, limitations_of, sources_pill
from dashboard.components.emin_unit import (
    evidence_support, evidence_top, oil_support, oil_top, unit_banner, unit_model_row, unit_summary, unit_week_options,
    unit_weekly,
)
from src.data.emin_historical import InvalidHistoricalBundle, load_emin_historical_bundle
from src.i18n import t


def _authorized_emin(client: str | None, user_data: dict | None) -> bool:
    if str(client or "").strip().upper() != "EMIN":
        return False
    return any(str(allowed).strip().upper() == "EMIN" for allowed in allowed_clients(user_data))


def _trend_figure_from_view(view: dict):
    """Normalize legacy figures for callers of the pre-Beta read model."""
    trend = view["trend"]
    return getattr(trend, "figure", trend)


def _get_report(client, user_data, package):
    if not _authorized_emin(client, user_data) or not isinstance(package, dict) or not package.get("run"):
        return None
    try:
        return _scoped_report(load_emin_historical_bundle(run_name=package["run"]))
    except (FileNotFoundError, InvalidHistoricalBundle, OSError):
        return None


def _scoped_report(bundle):
    report = bundle.dashboard.get("beta_report")
    return report if report and report.get("analysis_start") == "2024-01-01" and report.get("quadrants") else None


def _message(label):
    return dbc.Alert(label, color="light", class_name="mb-3")


def cutoff_caption(report):
    cutoff = report["cutoff"]
    return t("emin_view.cutoff", day=day_label(cutoff["cutoff"]), start=day_label(report["start"]),
             week=cutoff["week"])


def register_emin_historical_callbacks(app):
    app.clientside_callback(
        ClientsideFunction(namespace="eminHistory", function_name="switchView"),
        Output("emin-history-overview-panel", "style"),
        Output("emin-history-detail-panel", "style"),
        Input("emin-history-view-tabs", "value"),
    )

    @callback(
        Output("emin-beta-cutoff", "children"),
        Output("emin-beta-package", "data"),
        Output("emin-beta-fleet", "children"),
        Output("emin-beta-group", "options"),
        Output("emin-beta-group", "value"),
        Output("emin-history-unit", "options"),
        Output("emin-history-unit", "value"),
        Input("client-selector", "value"),
        Input("user-info-store", "data"),
    )
    def load_report(client, user_data):
        empty_controls = ([], "__all__", [], None)
        if not _authorized_emin(client, user_data):
            return None, None, _message(t("emin_history.emin_only")), *empty_controls
        try:
            bundle = load_emin_historical_bundle()
        except FileNotFoundError:
            return None, None, _message(t("emin_history.package_missing")), *empty_controls
        except (InvalidHistoricalBundle, OSError):
            return None, None, _message(t("emin_history.package_invalid")), *empty_controls
        report = _scoped_report(bundle)
        if not report:
            return None, None, _message(t("emin_beta.pending")), *empty_controls
        groups = [{"label": t("emin_beta.all_groups"), "value": "__all__"},
                  *[{"label": group, "value": group} for group in report["groups"]]]
        units = [{"label": unit, "value": unit} for unit in sorted(report["units"], key=str.casefold)]
        return (cutoff_caption(report), {"run": bundle.run}, [fleet_summary(report), fleet_position(report)],
                groups, "__all__", units, report["rows"][0]["unit"] if report["rows"] else None)

    @callback(
        Output("emin-history-sources", "children"),
        Output("emin-history-notice", "children"),
        Input("emin-beta-package", "data"),
        Input("emin-history-view-tabs", "value"),
        Input("emin-history-unit", "value"),
        State("client-selector", "value"),
        State("user-info-store", "data"),
    )
    def update_chrome(package, tab, unit, client, user_data):
        """The Fuentes de Datos pill and the data notice follow the open tab (and, on Historial, the unit)."""
        report = _get_report(client, user_data, package)
        model = report.get("condition_model") if report else None
        if not model:
            return None, None
        row = unit_model_row(report, unit) if tab == "unit" else None
        dates = row["source_dates"] if row else model.get("source_dates")
        limits = limitations_of(report)
        return (sources_pill(dates, limits, report["cutoff"]["cutoff"]),
                data_notice("unit" if tab == "unit" else "fleet", limits))

    @callback(
        Output("emin-beta-ranking", "children"),
        Input("emin-beta-group", "value"),
        Input("emin-beta-package", "data"),
        State("client-selector", "value"),
        State("user-info-store", "data"),
    )
    def update_ranking(group, package, client, user_data):
        report = _get_report(client, user_data, package)
        return fleet_ranking(report, group) if report else _message(t("emin_beta.pending"))

    @callback(
        Output("emin-history-unit-header", "children"),
        Output("emin-history-unit-summary", "children"),
        Output("emin-history-unit-weekly", "children"),
        Output("emin-beta-milestones-top", "children"),
        Output("emin-beta-oil-top", "children"),
        Input("emin-history-unit", "value"),
        Input("emin-history-view-tabs", "value"),
        Input("emin-beta-package", "data"),
        State("client-selector", "value"),
        State("user-info-store", "data"),
    )
    def update_unit(unit, tab, package, client, user_data):
        if tab != "unit":
            return (None,) * 5
        report = _get_report(client, user_data, package)
        if not report:
            return _message(t("emin_beta.pending")), None, None, None, None
        return (unit_banner(report, unit), unit_summary(report, unit), unit_weekly(report, unit),
                evidence_top(report, unit), oil_top(report, unit))

    for table in ("milestones", "oil"):
        _register_support_table(table)

    @callback(
        Output("emin-beta-records", "children"),
        Output("emin-beta-record-page", "data"),
        Output("emin-beta-record-previous", "disabled"),
        Output("emin-beta-record-next", "disabled"),
        Input("emin-history-unit", "value"),
        Input("emin-history-view-tabs", "value"),
        Input("emin-beta-record-category", "value"),
        Input("emin-beta-record-search", "value"),
        Input("emin-beta-record-previous", "n_clicks"),
        Input("emin-beta-record-next", "n_clicks"),
        Input("emin-beta-package", "data"),
        State("emin-beta-record-page", "data"),
        State("client-selector", "value"),
        State("user-info-store", "data"),
    )
    def update_records(unit, tab, category, query, previous, following, package, page, client, user_data):
        if tab != "unit":
            return None, 0, True, True
        report = _get_report(client, user_data, package)
        if not report:
            return _message(t("emin_beta.pending")), 0, True, True
        direction = {"emin-beta-record-previous": -1, "emin-beta-record-next": 1}.get(ctx.triggered_id)
        requested = (page or 0) + direction if direction else 0
        return evidence_page(report, unit, category, query, requested)


def _register_support_table(table):
    """One "Registros de apoyo" table (fallas/cambios/detenciones or aceite) with its week select and pager."""
    prefix = f"emin-beta-{table}"
    filters = [Input("emin-beta-oil-red", "value")] if table == "oil" else []

    @callback(
        Output(f"{prefix}-rows", "children"),
        Output(f"{prefix}-page", "data"),
        Output(f"{prefix}-previous", "disabled"),
        Output(f"{prefix}-next", "disabled"),
        Output(f"{prefix}-week", "data"),
        Output(f"{prefix}-week-label", "children"),
        Output(f"{prefix}-week-select", "options"),
        Output(f"{prefix}-week-select", "value"),
        Output(f"{prefix}-week-select", "disabled"),
        Output(f"{prefix}-summary", "children"),
        Input("emin-history-unit", "value"),
        Input("emin-history-view-tabs", "value"),
        Input("emin-beta-package", "data"),
        Input(f"{prefix}-previous", "n_clicks"),
        Input(f"{prefix}-next", "n_clicks"),
        Input(f"{prefix}-week-select", "value"),
        *filters,
        State(f"{prefix}-week", "data"),
        State(f"{prefix}-page", "data"),
        State("client-selector", "value"),
        State("user-info-store", "data"),
    )
    def update_table(unit, tab, package, previous, following, selected_week, *values):
        idle = (None, 0, True, True, None, None, [], "__all__", True, None)
        if tab != "unit":
            return idle
        selection, page, client, user_data = values[-4:]
        report = _get_report(client, user_data, package)
        if not report:
            return idle
        direction = {f"{prefix}-previous": -1, f"{prefix}-next": 1}.get(ctx.triggered_id)
        requested = (page or 0) + direction if direction else 0
        week = selection.get("week") if isinstance(selection, dict) and selection.get("unit") == unit else None
        if ctx.triggered_id in {"emin-history-unit", "emin-beta-package"}:
            week = None
        elif ctx.triggered_id == f"{prefix}-week-select":
            week = None if selected_week in (None, "__all__") else selected_week
        weeks = unit_week_options(report, unit)
        if week not in {entry[0] for entry in weeks}:
            week = None
        options = [{"label": t("emin_beta.clear_chart_week"), "value": "__all__"}]
        options.extend({"label": t("emin_beta.table_week_option", week=iso, monday=monday), "value": iso}
                       for iso, monday in weeks)
        if table == "oil":
            result = oil_support(report, unit, bool(values[0]), week, requested)
        else:
            result = evidence_support(report, unit, week, requested)
        rows, page_number, at_start, at_end, summary = result
        return (rows, page_number, at_start, at_end, {"unit": unit, "week": week} if week else None,
                t("emin_beta.selected_chart_week", week=week) if week else t("emin_view.choose_week") if weeks else None,
                options, week or "__all__", not weeks, summary and f" · {summary}")

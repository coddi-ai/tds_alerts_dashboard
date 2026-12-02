"""Flota tab of Análisis Histórico de Flota: Resumen de Condición, Posición en la Flota, Ranking.

Presentation only. Levels, points, historical averages, quadrants and ranks are the producer's
(`beta_report.condition_model`); this module formats and groups them and never recomputes a score.
"""

from __future__ import annotations

from ast import literal_eval
from collections import Counter
from datetime import date
from math import ceil

import dash_bootstrap_components as dbc
import plotly.graph_objects as go
from dash import dcc, html

from dashboard.components.emin_ui import (
    band_text, card, disclosure, empty_note, expander, kpi_tile, level_bands, level_chip, level_label, long_day,
    meta_note, number, plural, proportion_bar, unit_link,
)
from dashboard.components.predictive_state import STATE_ZONE_FILL
from shared.severity import CONDITION_LEVELS, classify_condition_level, condition_level_tone
from src.charts.theme import apply_dashboard_theme
from src.i18n import t

# Rows shown before "Ver los {k} … restantes"; the lower two levels start collapsed.
RANKING_VISIBLE_ROWS = {"critical": 7, "alert": 3, "monitor": 0, "clear": 0, None: 0}
RANKING_SCALE_MAX = 60  # the mini bar of Puntos runs 0-60, with a tick at the critical threshold
TOP_RANKS = 5  # units with Puesto 1-5 carry the "Top 5" badge and keep their label in the scatter
SCATTER_HEIGHT = 470
X_STEP = 2.5

QUADRANTS = ("healthy", "recent_improvement", "critical", "recent_worsening")
# quadrant -> (zone tint, label colour, label anchor)
QUADRANT_STYLE = {
    "healthy": ("Normal", "#11654d", "left"),
    "recent_improvement": ("Alerta", "#785700", "left"),
    "critical": ("Anormal", "#a32d2d", "right"),
    "recent_worsening": ("Alerta", "#785700", "right"),
}
MOVEMENT_DOT = {"stable": "#64748b", "improved": "#16a34a", "worsened": "#dc2626", "insufficient": "#94a3b8"}


# ── Model access ─────────────────────────────────────────────────────────────────────────────────
def model_unavailable() -> html.Div:
    return html.Div(t("emin_view.model_unavailable"), className="eh-empty eh-empty--block", role="status")


def row_level(row: dict, model: dict):
    """The unit's level from the package; classified with the model's bands only when the package has none."""
    current = row.get("current")
    if not current:
        return None
    return current.get("level") or classify_condition_level(current.get("points"), model["alert_threshold"],
                                                            model["threshold"])


def movement_text(state: str) -> str:
    return t("emin_beta.insufficient") if state == "insufficient" else t(f"emin_history.movement_{state}")


def condition_label(entry: dict) -> str:
    label = entry["label"]
    if label.startswith("[") and label.endswith("]"):
        try:
            parsed = literal_eval(label)
            if isinstance(parsed, list) and all(isinstance(value, str) for value in parsed):
                return " · ".join(parsed)
        except (SyntaxError, ValueError):
            pass
    return label


def _percentages(counts: list[int]) -> list[int]:
    """Whole percentages that add to 100 (largest remainder), so the four tiles never read 99 or 101 %."""
    total = sum(counts)
    if not total:
        return [0] * len(counts)
    raw = [count * 100 / total for count in counts]
    shares = [int(value) for value in raw]
    for index in sorted(range(len(raw)), key=lambda i: raw[i] - shares[i], reverse=True)[:100 - sum(shares)]:
        shares[index] += 1
    return shares


def _evidence_item(entry: dict) -> html.Li:
    source = t(f"emin_view.evidence_source_{entry['source']}") if entry["source"] in {"alert", "oil", "maintenance"} \
        else entry["source"]
    delta = entry.get("point_delta")
    references = entry.get("references") or [entry["reference"]]
    reference = ", ".join(references[:3]) + (t("emin_view.evidence_more", count=len(references) - 3)
                                              if len(references) > 3 else "")
    if entry.get("change") == "reconciled":
        impact = (t("emin_view.evidence_reconciled_delta", delta=f"{delta:+d}") if delta is not None
                  else t("emin_view.evidence_reconciled"))
    elif delta is None:
        impact = None
    else:
        impact = t("emin_view.evidence_delta", delta=f"{delta:+d}") if delta else t("emin_view.evidence_no_change")
    day = date.fromisoformat(entry["day"]).strftime("%d-%m-%Y")
    return html.Li([html.Strong(condition_label(entry)), f" · {day} · {source} · {reference}",
                    html.Strong(f" · {impact}") if impact else None])


def is_new_or_worse(entry: dict) -> bool:
    return entry["change"] in {"new", "worsened"}


# ── Resumen de Condición ─────────────────────────────────────────────────────────────────────────
def _weekly_status(model: dict, rows: list[dict], by_unit: dict) -> html.Div:
    urgent = [row for row in rows if row.get("urgent_week")]
    critical = [row for row in rows if row_level(row, model) == "critical"]
    adverse = sum(any(is_new_or_worse(change) and change.get("point_delta", 0) > 0
                      for change in row["current"].get("changes", [])) for row in critical)
    others = [by_unit[unit] for unit in model.get("review_order", [])
              if unit in by_unit and not by_unit[unit].get("urgent_week") and by_unit[unit]["current"]
              and by_unit[unit]["current"].get("changes")]
    quiet = not urgent
    other_panel = html.Div([
        html.Ul([html.Li([unit_link(row["unit"]), html.Ul([_evidence_item(change)
                                                           for change in row["current"]["changes"]])])
                 for row in others], className="eh-change-list") if others
        else empty_note(t("emin_view.no_other_changes")),
    ], className="eh-change-panel", id="emin-fleet-changes", hidden=True, **{"data-eh-expandable": "fleet-changes"})
    affected = html.Ul([
        html.Li([unit_link(row["unit"]), " ", level_chip(row_level(row, model)), " ",
                 "; ".join(condition_label(change) for change in row["current"]["changes"]
                           if is_new_or_worse(change) and change.get("point_delta", 0) > 0)])
        for row in urgent
    ], className="eh-change-list") if urgent else None
    return html.Div([
        html.Div([
            html.Div(html.I(className=f"fas {'fa-check' if quiet else 'fa-exclamation'}", **{"aria-hidden": "true"}),
                     className=f"eh-status__icon eh-status__icon--{'ok' if quiet else 'warn'}"),
            html.Div([
                html.Div(plural(len(urgent), "emin_view.status_urgent_one", "emin_view.status_urgent_many"),
                         className="eh-status__lead"),
                html.Div(plural(len(critical), "emin_view.status_critical_one", "emin_view.status_critical_many",
                                adverse=adverse), className="eh-status__detail"),
                affected,
            ], className="eh-status__text"),
            html.Button(t("emin_view.see_other_changes"), type="button", className="eh-button",
                        id="emin-fleet-changes-toggle", **{"data-eh-expand": "fleet-changes", "aria-expanded": "false",
                                                           "aria-controls": "emin-fleet-changes",
                                                           "data-label-closed": t("emin_view.see_other_changes"),
                                                           "data-label-open": t("emin_view.hide_other_changes")}),
        ], className=f"eh-status eh-status--{'ok' if quiet else 'warn'}"),
        other_panel,
    ])


def _level_tiles(model: dict, rows: list[dict]) -> html.Div:
    bands = level_bands(model)
    counts = Counter(row_level(row, model) for row in rows)
    total = len(rows)
    # A fifth, neutral tile only when some unit has no admissible evidence ("Sin evaluación"), never as a 0.
    shown = [*CONDITION_LEVELS, *([None] if counts.get(None) else [])]
    shares = dict(zip(shown, _percentages([counts.get(level, 0) for level in shown])))
    tiles = []
    for level in shown:
        count = counts.get(level, 0)
        chip = level_chip(level, band_text(level, bands) if level else None)
        caption = (t("emin_view.tile_caption_zero", pct=shares[level]) if level == "clear"
                   else t("emin_view.tile_caption", pct=shares[level], count=total))
        tiles.append(kpi_tile(level_label(level), count, chip=chip, gauge=proportion_bar(count, total, level),
                              caption=caption, class_name="eh-level-tile"))
    return html.Div(tiles, className="eh-tiles")


def _band_legend(model: dict) -> html.Div:
    bands = level_bands(model)
    labels = {
        "clear": t("emin_view.legend_clear"),
        "monitor": t("emin_view.legend_range", low=bands["monitor"][0], high=bands["monitor"][1],
                     level=level_label("monitor")),
        "alert": t("emin_view.legend_range", low=bands["alert"][0], high=bands["alert"][1],
                   level=level_label("alert")),
        "critical": t("emin_view.legend_open", low=bands["critical"][0], level=level_label("critical")),
    }
    segments = [html.Div(labels[level], className="eh-legend__segment", style={
        "background": condition_level_tone(level)["bg"], "color": condition_level_tone(level)["text"],
        "flexGrow": weight}) for level, weight in (("clear", 1), ("monitor", 2), ("alert", 4), ("critical", 3))]
    return html.Div([
        html.Div(t("emin_view.legend_title"), className="eh-legend__title"),
        html.Div(segments, className="eh-legend__bar"),
        html.P(t("emin_view.legend_note"), className="eh-legend__note"),
    ], className="eh-legend")


def _how_it_works(model: dict) -> html.Details:
    classified = model.get("classification", {})
    return disclosure(t("emin_view.how_title"), html.Div([
        html.Div([
            html.H4(t("emin_view.how_points_title")),
            html.P(t("emin_view.how_points_1")), html.P(t("emin_view.how_points_2")),
            html.P(t("emin_view.how_points_3")),
            html.P(t("emin_view.how_counts", scored=classified.get("alerts_scored", "—"),
                     unscored=classified.get("alerts_not_scored", "—"),
                     other=classified.get("other_source_signals", "—")), className="eh-note"),
        ]),
        html.Div([
            html.H4(t("emin_view.how_average_title")),
            html.P(t("emin_view.how_average_1")), html.P(t("emin_view.how_average_2")),
        ]),
    ], className="eh-two-columns"), class_name="eh-how")


def fleet_summary(report: dict):
    model = report.get("condition_model")
    cutoff = report["cutoff"]
    if not model:
        return card(model_unavailable(), title=t("emin_view.summary_title"), icon="fas fa-tachometer-alt",
                    card_id="emin-fleet-summary")
    rows = model["rows"]
    by_unit = {row["unit"]: row for row in rows}
    return card([
        _weekly_status(model, rows, by_unit),
        _level_tiles(model, rows),
        _band_legend(model),
        _how_it_works(model),
    ], title=t("emin_view.summary_title"), icon="fas fa-tachometer-alt",
        subtitle=t("emin_view.summary_subtitle", count=len(rows), week=cutoff["week"]),
        aside=meta_note(t("emin_view.last_record"), long_day(cutoff["cutoff"])), card_id="emin-fleet-summary")


# ── Posición en la Flota ─────────────────────────────────────────────────────────────────────────
def _scatter_rows(model: dict) -> list[dict]:
    return [row for row in model["rows"]
            if row.get("quadrant") in QUADRANTS and row.get("previous_average") is not None
            and (row.get("current") or {}).get("points") is not None]


def _zone_counts(model: dict, rows: list[dict]) -> dict:
    counted = Counter(row["quadrant"] for row in rows)
    return {key: counted.get(key, 0) for key in QUADRANTS}


def _round_up(value: float, step: float) -> float:
    return ceil(value / step) * step


def position_figure(model: dict, rows: list[dict], counts: dict) -> go.Figure:
    threshold = model["threshold"]
    y_limit = max(threshold, max(row["previous_average"] for row in rows)) + 5
    x_limit = _round_up(max(threshold, max(row["current"]["points"] for row in rows)) * 1.05, X_STEP)
    figure = go.Figure()
    bounds = {"healthy": (0, threshold, 0, threshold), "recent_improvement": (0, threshold, threshold, y_limit),
              "critical": (threshold, x_limit, threshold, y_limit), "recent_worsening": (threshold, x_limit, 0, threshold)}
    zones = []
    for key in QUADRANTS:
        x0, x1, y0, y1 = bounds[key]
        tint, color, anchor = QUADRANT_STYLE[key]
        figure.add_shape(type="rect", x0=x0, x1=x1, y0=y0, y1=y1, layer="below", line={"width": 0},
                         fillcolor=STATE_ZONE_FILL[tint])
        zones.append({"key": key, "label": t(f"emin_view.quadrant_{key}"),
                      "count": plural(counts[key], "emin_view.units_one", "emin_view.units_many"),
                      "color": color, "anchor": anchor, "x0": x0, "x1": x1, "y0": y0, "y1": y1})
    line = {"color": "#334155", "dash": "dash", "width": 1.3}
    figure.add_shape(type="line", x0=threshold, x1=threshold, y0=0, y1=y_limit, line=line, layer="below")
    figure.add_shape(type="line", x0=0, x1=x_limit, y0=threshold, y1=threshold, line=line, layer="below")
    figure.add_annotation(x=threshold, y=0, xanchor="left", yanchor="bottom", xshift=6, yshift=6, showarrow=False,
                          text=t("emin_view.threshold_label", threshold=threshold),
                          font={"size": 12, "color": "#1f2937"})
    labels = []
    for level in CONDITION_LEVELS:  # one trace per level, always in this order: the filter buttons index them
        selected = [row for row in rows if row_level(row, model) == level]
        tone = condition_level_tone(level)
        figure.add_trace(go.Scatter(
            x=[row["current"]["points"] for row in selected], y=[row["previous_average"] for row in selected],
            mode="markers", name=level_label(level), showlegend=False,
            marker={"color": tone["fill"], "size": 12, "line": {"color": "white", "width": 1.5}},
            customdata=[[row["unit"], level_label(level)] for row in selected],
            hovertemplate=("<b>%{customdata[0]}</b> · %{customdata[1]}<br>"
                           + t("emin_view.hover_points") + ": %{x:.1f}<br>"
                           + t("emin_view.hover_average") + ": %{y:.1f}<extra></extra>")))
        labels += [{"unit": row["unit"], "x": row["current"]["points"], "y": row["previous_average"],
                    "level": level, "color": "#0f172a",
                    "top": isinstance(row.get("rank"), int) and row["rank"] <= TOP_RANKS} for row in selected]
    apply_dashboard_theme(figure, title="", height=SCATTER_HEIGHT)
    figure.update_layout(margin={"l": 62, "r": 14, "t": 10, "b": 58}, dragmode=False,
                         meta={"fleetLabels": labels, "xLimit": x_limit, "yLimit": y_limit, "zones": zones,
                               "labelTitle": t("emin_beta.scatter_label_title"), "levels": list(CONDITION_LEVELS)},
                         hoverlabel={"bgcolor": "white", "font": {"color": "#1f2937"}})
    figure.update_xaxes(range=[0, x_limit], title={"text": t("emin_view.axis_x"), "font": {"size": 12}},
                        nticks=7, automargin=True, fixedrange=True, gridcolor="rgba(255,255,255,.85)")
    figure.update_yaxes(range=[0, y_limit], title={"text": t("emin_view.axis_y"), "font": {"size": 12}},
                        nticks=5, automargin=True, fixedrange=True, gridcolor="rgba(255,255,255,.85)")
    return figure


def fleet_position(report: dict):
    model = report.get("condition_model")
    title, icon = t("emin_view.position_title"), "fas fa-braille"
    if not model:
        return card(model_unavailable(), title=title, icon=icon, subtitle=t("emin_view.position_subtitle"),
                    card_id="emin-fleet-position")
    rows = _scatter_rows(model)
    if not rows:
        return card(empty_note(t("emin_beta.no_comparable")), title=title, icon=icon,
                    subtitle=t("emin_view.position_subtitle"), card_id="emin-fleet-position")
    counts = _zone_counts(model, rows)
    level_counts = Counter(row_level(row, model) for row in rows)
    figure = position_figure(model, rows, counts)
    summary = t("emin_view.chart_summary", **{key: counts[key] for key in QUADRANTS},
                healthy_name=t("emin_view.quadrant_healthy"), improved_name=t("emin_view.quadrant_recent_improvement"),
                critical_name=t("emin_view.quadrant_critical"), worsening_name=t("emin_view.quadrant_recent_worsening"))
    filters = html.Div([
        html.Button([html.Span(className="eh-filter__dot",
                               style={"background": condition_level_tone(level)["fill"]}),
                     level_label(level), html.Strong(level_counts.get(level, 0))],
                    type="button", className="eh-filter", **{"aria-pressed": "true", "data-eh-level-filter": level})
        for level in CONDITION_LEVELS
    ], className="eh-filters", role="group", **{"aria-label": t("emin_view.filter_group_label")})
    return card([
        html.Div([
            filters,
            html.Div(dbc.Checkbox(id="emin-beta-jackknife-show-names", label=t("emin_view.show_all_names"),
                                  value=False), className="emin-beta-label-toggle"),
        ], className="eh-position__controls"),
        html.Div(dcc.Graph(figure=figure, config={"displayModeBar": False}, responsive=True,
                           style={"height": f"{SCATTER_HEIGHT}px", "width": "100%"}),
                 className="emin-beta-fleet-plot", role="img", **{"aria-label": summary}),
        html.P(className="emin-beta-plot-status eh-note", role="status",
               **{"data-missing-text": t("emin_beta.plot_unit_filtered")}),
        html.P(t("emin_view.position_caption"), className="eh-note"),
    ], title=title, icon=icon, subtitle=t("emin_view.position_subtitle"), card_id="emin-fleet-position",
        class_name="eh-position")


# ── Ranking Histórico de la Flota ────────────────────────────────────────────────────────────────
def _group_scope(row: dict, selected_group) -> str:
    """The text of today's "Grupo en el período" column; now a tooltip on the Equipo cell."""
    scopes = row.get("group_scopes", {})
    if selected_group:
        scope = scopes.get(selected_group)
        if scope == "esta semana":
            return t("emin_view.scope_group_week", group=selected_group)
        if scope == "histórico":
            return t("emin_view.scope_group_history", group=selected_group)
        if selected_group in row.get("groups", []):
            return t("emin_view.scope_group_no_week", group=selected_group)
        return t("emin_view.scope_group_none")
    this_week = sum(scope == "esta semana" for scope in scopes.values())
    history = sum(scope == "histórico" for scope in scopes.values())
    no_week = sum(group not in scopes for group in row.get("groups", []))
    parts = [t(key, count=count) for key, count in (("emin_view.scope_week_count", this_week),
                                                    ("emin_view.scope_history_count", history),
                                                    ("emin_view.scope_no_week_count", no_week)) if count]
    return " · ".join(parts) if parts else t("emin_view.scope_none")


def _points_cell(current: dict, level, threshold: float) -> html.Td:
    points = current.get("points")
    if points is None:
        return html.Td("—")
    tone = condition_level_tone(level)
    return html.Td(html.Div([
        html.Strong(number(points), className="eh-points__value"),
        html.Div([
            html.Div(className="eh-mini__fill", style={
                "width": f"{min(points, RANKING_SCALE_MAX) / RANKING_SCALE_MAX * 100:.1f}%", "background": tone["fill"]}),
            html.Span(className="eh-mini__tick", style={"left": f"{threshold / RANKING_SCALE_MAX * 100:.1f}%"}),
        ], className="eh-mini", **{"aria-hidden": "true"}),
    ], className="eh-points"))


def _ranking_row(row: dict, model: dict, level, group, extra_key=None) -> html.Tr:
    current = row["current"] or {}
    rank = row.get("rank")
    active = current.get("active")
    main = (condition_label(max(max(active, key=lambda item: item["points"])["evidence"],
                                key=lambda entry: entry["points"])) if active else None)
    movement = current.get("movement", "insufficient")
    rate = current.get("rate")
    props = {"data-emin-fleet-unit": row["unit"]}
    if extra_key:
        props.update({"hidden": True, "data-eh-expandable": extra_key})
    return html.Tr([
        html.Td(f"#{rank}" if rank is not None else "—"),
        html.Th([unit_link(row["unit"]),
                 html.Span(t("emin_view.top_badge"), className="eh-badge") if isinstance(rank, int) and rank <= TOP_RANKS
                 else None], scope="row", title=_group_scope(row, group)),
        html.Td(level_chip(level)),
        _points_cell(current, level, model["threshold"]),
        html.Td(html.Span([html.Span(className="eh-dot", style={"background": MOVEMENT_DOT.get(movement, "#94a3b8")}),
                           movement_text(movement)], className="eh-movement")),
        html.Td(html.Span(main, className="eh-tag") if main else "—"),
        html.Td(number(row.get("historical_points"))),
        html.Td(number(rate) if rate is not None else html.Em(t("emin_view.rate_unavailable"), className="eh-muted")),
    ], **props)


def _expand_labels(level, count: int) -> tuple[str, str]:
    """"Ver los {k} equipos críticos restantes" while some rows already show, "Mostrar los {n} equipos en
    seguimiento" for a group that starts collapsed."""
    phrase = t(f"emin_view.phrase_{'one' if count == 1 else 'many'}_{level or 'none'}")
    prefix = "rest" if RANKING_VISIBLE_ROWS[level] else "show"
    return plural(count, f"emin_view.{prefix}_one", f"emin_view.{prefix}_many", phrase=phrase), t("emin_view.collapse_rows")


def _ranking_head() -> html.Thead:
    return html.Thead(html.Tr([html.Th(t(f"emin_view.col_{name}"), scope="col") for name in (
        "rank", "unit", "level", "points", "change", "main", "average", "rate")]))


def _legacy_ranking(report: dict, eligible: set[str]):
    """Without the condition model only what the base package ranks is shown: Puesto and Promedio histórico."""
    rows = sorted((row for row in report["rows"] if row["unit"] in eligible),
                  key=lambda row: (row.get("rank") is None, row.get("rank") or 0))
    if not rows:
        return dbc.Alert(t("emin_beta.empty_filter"), color="light", class_name="mb-0")
    return html.Div([
        model_unavailable(),
        html.Div(html.Table([
            html.Thead(html.Tr([html.Th(t(f"emin_view.col_{name}"), scope="col") for name in ("rank", "unit", "average")])),
            html.Tbody([html.Tr([html.Td(f"#{row['rank']}" if row.get("rank") is not None else "—"),
                                 html.Th(unit_link(row["unit"]), scope="row"),
                                 html.Td(number(row.get("points")))], **{"data-emin-fleet-unit": row["unit"]})
                        for row in rows]),
        ], className="eh-table"), className="eh-table-wrap", role="region", tabIndex=0,
            **{"aria-label": t("emin_beta.fleet_table")}),
    ])


def _all_groups(group) -> bool:
    return not group or group == "__all__"


def fleet_ranking(report: dict, group):
    group = None if _all_groups(group) else group  # the select's blank option means every group
    eligible = {row["unit"] for row in report["rows"] if group is None or group in row["groups"]}
    model = report.get("condition_model")
    if not model:
        return _legacy_ranking(report, eligible)
    rows = [row for row in model["rows"] if row["unit"] in eligible]
    if not rows:
        return dbc.Alert(t("emin_beta.empty_filter"), color="light", class_name="mb-0")
    buckets = {}
    for row in rows:
        buckets.setdefault(row_level(row, model), []).append(row)
    sections = []
    for level in (*CONDITION_LEVELS, None):
        members = buckets.get(level)
        if not members:
            continue
        members.sort(key=lambda row: (-((row["current"] or {}).get("points") or 0), -(row.get("historical_points") or 0)))
        tone = condition_level_tone(level)
        visible = RANKING_VISIBLE_ROWS[level]
        key = f"rank-{level or 'none'}"
        body = [html.Tr(html.Th(plural(len(members), "emin_view.group_header_one", "emin_view.group_header_many",
                                       level=level_label(level)), scope="colgroup", colSpan=8),
                        className="eh-rank__group", style={"background": tone["bg"], "color": tone["text"]})]
        body += [_ranking_row(row, model, level, group, key if index >= visible else None)
                 for index, row in enumerate(members)]
        if len(members) > visible:
            closed, opened = _expand_labels(level, len(members) - visible)
            body.append(html.Tr(html.Td(expander(closed, opened, key), colSpan=8), className="eh-rank__expander"))
        sections.append(html.Tbody(body, **{"data-level": level or "none"}))
    return html.Div(html.Table([_ranking_head(), *sections], className="eh-table eh-rank"),
                    className="eh-table-wrap", role="region", tabIndex=0, **{"aria-label": t("emin_beta.fleet_table")})

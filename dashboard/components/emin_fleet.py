"""Flota tab of Análisis Histórico de Flota: Resumen de Condición, Posición en la Flota, Ranking.

Presentation only. Levels, points, historical averages and ranks are the producer's
(`beta_report.condition_model` and `beta_report.rows`); this module formats and groups them and never
recomputes a score. The scatter background is three zones taken from the shared thresholds
(`shared/risk_thresholds.py`); `beta_report.quadrants` is not read anywhere.
"""

from __future__ import annotations

from ast import literal_eval
from collections import Counter
from datetime import date
from math import ceil

import dash_bootstrap_components as dbc
import plotly.graph_objects as go
from dash import dcc, html

from dashboard.components.emin_refs import resolve_record
from dashboard.components.emin_ui import (
    band_text, card, day_label, disclosure, empty_note, expander, kpi_tile, level_bands, level_chip, level_label, long_day,
    meta_note, number, plural, proportion_bar, unit_link, vigencia_block,
)
from shared.risk_thresholds import GREEN, RED, YELLOW, count_zones, from_condition_model
from shared.severity import CONDITION_LEVELS, classify_condition_level, condition_level_tone
from src.charts.theme import apply_dashboard_theme
from src.i18n import t

# Rows shown before "Ver los {k} … restantes"; the lower two levels start collapsed.
RANKING_VISIBLE_ROWS = {"critical": 7, "alert": 3, "monitor": 0, "clear": 0, None: 0}
RANKING_SCALE_MAX = 60  # the mini bar of Puntos runs 0-60, with a tick at the critical threshold
TOP_RANKS = 5  # units with Puesto 1-5 carry the "Top 5" badge and keep their label in the scatter
SCATTER_HEIGHT = 470
X_STEP = 2.5
# When the package has no `condition_model` the scatter is still drawn, from the published weekly averages of
# the daily score (`comparison.current_average` / `previous_average`, both on the 0-65 daily scale) and the
# shared 10 / 29 bands. Set to False to show "Modelo de condiciones no disponible" instead. The note for the
# pipeline team that explains why this exists is documentation/historical_analysis/pipeline_note_*.md.
DERIVE_SCATTER_WITHOUT_MODEL = True

# zone -> (level whose background tints it, name key, range key). The three zones take the background
# colours of the level mapping (G5): Seguimiento, Alerta, Crítico.
ZONE_LEVEL = {GREEN: "monitor", YELLOW: "alert", RED: "critical"}
MOVEMENT_DOT = {"stable": "#64748b", "improved": "#16a34a", "worsened": "#dc2626", "insufficient": "#94a3b8"}


# ── Model access ─────────────────────────────────────────────────────────────────────────────────
def model_unavailable() -> html.Div:
    return html.Div(t("emin_view.model_unavailable"), className="eh-empty eh-empty--block", role="status")


def row_level(row: dict, model: dict):
    """The unit's level from the package; classified with the model's bands only when the package has none."""
    current = row.get("current")
    if not current:
        return None
    limits = from_condition_model(model)
    return current.get("level") or classify_condition_level(current.get("points"), limits.alert_min, limits.red_min)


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
    provenance = model.get("provenance") or {}
    return disclosure(t("emin_view.how_title"), html.Div([
        html.Div([
            html.H4(t("emin_view.how_points_title")),
            html.P(t("emin_view.how_points_1")), html.P(t("emin_view.how_points_2")),
            html.P(t("emin_view.how_points_3")),
            html.P(t("emin_view.how_stale_alerts")),
            (html.P(t("emin_view.how_retrospective"))
             if provenance.get("history_basis") == "retrospective_occurrence_date" else None),
            html.P(t("emin_view.how_counts", scored=classified.get("alerts_scored", "—"),
                     unscored=classified.get("alerts_not_scored", "—"),
                     other=classified.get("other_source_signals", "—")), className="eh-note"),
        ]),
        html.Div([
            html.H4(t("emin_view.how_average_title")),
            html.P(t("emin_view.how_average_1")), html.P(t("emin_view.how_average_2")),
            html.P(t("emin_view.how_average_daily"), className="eh-note"),
        ]),
    ], className="eh-two-columns"), class_name="eh-how")


def _coverage_line(report: dict):
    """`scoring_coverage` as one caption line, when the package publishes it."""
    coverage = report.get("scoring_coverage")
    if not isinstance(coverage, dict):
        return None
    return html.P(t("emin_view.coverage_line", verified=coverage.get("verified", 0),
                    preliminary=coverage.get("preliminary", 0), insufficient=coverage.get("insufficient", 0)),
                  className="eh-note eh-coverage", id="emin-fleet-coverage")


def _movement_tiles(report: dict):
    """Units per weekly change (`beta_report.counts`): published values, so they are available without the
    condition model."""
    counts, total = report.get("counts"), len(report["rows"])
    if not isinstance(counts, dict):
        return None
    order = ("worsened", "stable", "improved", "insufficient")
    shares = dict(zip(order, _percentages([counts.get(state, 0) for state in order])))
    return html.Div([
        kpi_tile(movement_text(state), counts.get(state, 0), gauge=proportion_bar(counts.get(state, 0), total, None),
                 caption=t("emin_view.tile_caption", pct=shares[state], count=total), class_name="eh-level-tile")
        for state in order
    ], className="eh-tiles")


def _finding_text(report: dict, unit: str, review: dict) -> str:
    record = resolve_record(report, unit, review.get("finding_id"), "finding_id")
    if record is None:
        return t("emin_view.review_no_finding")
    return " · ".join(filter(None, [record.get("component"), record.get("description"), day_label(record.get("day"))]))


def weekly_review(report: dict):
    """"Revisión de la semana": the published review order, kept apart from the historical ranking. The
    review score is heuristic and says so."""
    order = report.get("weekly_review_order")
    if order is None:
        return None
    by_unit = {row["unit"]: row for row in report["rows"]}
    items = []
    for position, unit in enumerate(order, start=1):
        review = (by_unit.get(unit) or {}).get("scoring_review")
        if not review:
            continue
        state = review["coverage"]["state"]
        items.append(html.Li([
            unit_link(unit), " ",
            html.Span(t(f"emin_view.review_level_{review['level'] or 'none'}"), className="eh-chip",
                      style={"background": "#fee2e2" if review["level"] == "high" else "#f1f5f9",
                             "color": "#b91c1c" if review["level"] == "high" else "#334155"}),
            " ", html.Span(_finding_text(report, unit, review)),
            html.Span(t(f"emin_view.review_coverage_{state}"), className="eh-tag", style={"marginLeft": ".4rem"}),
        ]))
    body = [html.P(t("emin_view.review_note"), className="eh-note"),
            html.Ol(items, className="eh-review") if items else empty_note(t("emin_view.review_empty"))]
    return html.Div([html.H4(t("emin_view.review_title"), className="eh-subtitle"), *body], id="emin-weekly-review")


def methodology_block(report: dict):
    """The methodology text as the producer publishes it (`beta_report.methodology`) and whether the cut
    week is complete. It is shown as published; where it differs from the approved copy the difference is
    reported, not edited here."""
    if not isinstance(report.get("methodology"), str):
        return None
    complete = report["cutoff"].get("complete")
    return disclosure(t("emin_view.methodology_title"), [
        html.P(t("emin_view.methodology_complete" if complete else "emin_view.methodology_partial"), className="eh-note"),
        dcc.Markdown(report["methodology"], className="eh-methodology"),
    ], class_name="eh-how")


def fleet_summary(report: dict):
    model = report.get("condition_model")
    cutoff = report["cutoff"]
    common = dict(title=t("emin_view.summary_title"), icon="fas fa-tachometer-alt",
                  subtitle=t("emin_view.summary_subtitle" if model else "emin_view.summary_subtitle_published",
                                 count=len(report["rows"]), week=cutoff["week"]),
                  aside=meta_note(t("emin_view.last_record"), long_day(cutoff["cutoff"])), card_id="emin-fleet-summary")
    if not model:
        # Levels, the weekly findings and the level legend come from the model; what the package publishes
        # without it (weekly change, review order, scoring coverage, methodology) is still shown.
        return card([model_unavailable(), vigencia_block(report), _movement_tiles(report), _coverage_line(report),
                     weekly_review(report),
                     methodology_block(report)], **common)
    rows = model["rows"]
    by_unit = {row["unit"]: row for row in rows}
    return card([
        vigencia_block(report),
        _weekly_status(model, rows, by_unit),
        _level_tiles(model, rows),
        _band_legend(model),
        _coverage_line(report),
        weekly_review(report),
        _how_it_works(model),
        methodology_block(report),
    ], **common)


# ── Posición en la Flota ─────────────────────────────────────────────────────────────────────────
def last_observed_weeks(daily, cut_week: str) -> dict:
    """Per unit: (ISO week, mean daily score, observed days) of the latest week up to the cut with an observed day.

    Same rule the package uses for `comparison.current_average`: the mean of the days that are observed and not
    estimated (checked on the reference run: it reproduces the published average of every unit that has one).
    Only the published daily rows are read, so the reach is the daily window (84 days in the reference run).
    """
    weeks: dict = {}
    for row in daily or ():
        if not row.get("has_observation") or row.get("estimated") or row.get("points") is None:
            continue
        iso = date.fromisoformat(row["day"]).isocalendar()
        week = f"{iso[0]}-W{iso[1]:02d}"
        if week <= cut_week:
            weeks.setdefault(row["unit"], {}).setdefault(week, []).append(row["points"])
    return {unit: (week, sum(values) / len(values), len(values))
            for unit, by_week in weeks.items() for week, values in [max(by_week.items())]}


def derived_scatter_model(report: dict, daily=None) -> dict:
    """A model-shaped dict for the scatter built only from published averages, used when the package has no
    `condition_model`. x = average of the daily score in the cut week (`comparison.current_average`), y = average
    of the earlier weeks (`comparison.previous_average`); the level is the shared 10 / 29 classification of x.
    A unit with no observed day in the cut week is placed with its latest observed week, read from the
    producer's `comparison.latest_*` fields and, for a package that lacks them, computed from the daily rows
    (`x_week` says which); a unit with neither is left out and counted as not plotted."""
    limits = from_condition_model(None)
    latest = last_observed_weeks(daily, report["cutoff"]["week"]) if daily else {}
    rows = []
    for row in report.get("rows", []):
        comparison = row.get("comparison") or {}
        current, previous = comparison.get("current_average"), comparison.get("previous_average")
        x_week = x_days = None
        if current is None and previous is not None:
            if comparison.get("latest_average") is not None and comparison.get("latest_bucket"):
                # The producer publishes the latest observed week itself (latest_average / _bucket / _days).
                x_week, current, x_days = (comparison["latest_bucket"], comparison["latest_average"],
                                           comparison.get("latest_days"))
            elif row["unit"] in latest:
                x_week, current, x_days = latest[row["unit"]]
        level = (classify_condition_level(current, limits.alert_min, limits.red_min) if current is not None else None)
        rows.append({"unit": row["unit"], "rank": row.get("rank"), "previous_average": previous,
                     "x_week": x_week, "x_days": x_days,
                     "current": {"points": current, "level": level} if current is not None else None})
    return {"rows": rows, "derived": True}


def _scatter_rows(model: dict) -> list[dict]:
    """Units that can be placed: they need the cut score and the previous historical average."""
    return [row for row in model["rows"]
            if row.get("previous_average") is not None and (row.get("current") or {}).get("points") is not None]


def _zone_counts(model: dict, rows: list[dict]) -> dict:
    """Units per zone, compared on the raw values; the three counts add up to the units drawn."""
    limits = from_condition_model(model)
    return count_zones(((row["current"]["points"], row["previous_average"]) for row in rows), limits)


def zone_names(limits) -> dict:
    """The label of each zone, with the limits in force (10 and 29 in the pilot)."""
    return {
        GREEN: t("emin_view.zone_green", high=_whole(limits.green_max)),
        YELLOW: t("emin_view.zone_yellow", low=_whole(limits.alert_min), high=_whole(limits.red_min - 1)),
        RED: t("emin_view.zone_red", low=_whole(limits.red_min)),
    }


def _whole(value) -> str:
    return f"{value:g}"


def _round_up(value: float, step: float) -> float:
    return ceil(value / step) * step


def _hover_level(row: dict, level) -> str:
    """The level in the tooltip; a point placed with an earlier week says which one."""
    if row.get("x_week"):
        return f"{level_label(level)} · " + t("emin_view.hover_earlier_week", week=row["x_week"], days=row["x_days"])
    return level_label(level)


def position_figure(model: dict, rows: list[dict], counts: dict) -> go.Figure:
    limits = from_condition_model(model)
    derived = bool(model.get("derived"))
    y_limit = max(limits.red_min, max(row["previous_average"] for row in rows)) + 5
    x_limit = _round_up(max(limits.red_min, max(row["current"]["points"] for row in rows)) * 1.05, X_STEP)
    figure = go.Figure()
    names = zone_names(limits)
    # Painted from the origin: red everywhere, the yellow square on it and the green square on that.
    # Outside the yellow square (x >= red_min or y >= red_min) the red shows through.
    squares = {RED: (0, x_limit, 0, y_limit), YELLOW: (0, limits.red_min, 0, limits.red_min),
               GREEN: (0, limits.green_max, 0, limits.green_max)}
    for zone in (RED, YELLOW, GREEN):
        x0, x1, y0, y1 = squares[zone]
        figure.add_shape(type="rect", x0=x0, x1=x1, y0=y0, y1=y1, layer="below", line={"width": 0},
                         fillcolor=condition_level_tone(ZONE_LEVEL[zone])["bg"], name=f"zone-{zone}")
    zones = []
    for zone, anchor, corner in ((GREEN, "left", (0, limits.green_max, limits.green_max)),
                                 (YELLOW, "left", (0, limits.red_min, limits.red_min)),
                                 (RED, "right", (x_limit, x_limit, y_limit))):
        edge_x0, edge_x1, top = corner
        zones.append({"key": zone, "label": names[zone],
                      "count": plural(counts[zone], "emin_view.units_one", "emin_view.units_many"),
                      "color": condition_level_tone(ZONE_LEVEL[zone])["text"], "anchor": anchor,
                      "x0": edge_x0, "x1": edge_x1, "y0": 0, "y1": top})
    line = {"color": "#334155", "dash": "dash", "width": 1.3}
    for limit in (limits.green_max, limits.red_min):
        figure.add_shape(type="line", x0=limit, x1=limit, y0=0, y1=y_limit, line=line, layer="below")
        figure.add_shape(type="line", x0=0, x1=x_limit, y0=limit, y1=limit, line=line, layer="below")
        figure.add_annotation(x=limit, y=0, xanchor="left", yanchor="bottom", xshift=5, yshift=4, showarrow=False,
                              text=_whole(limit), font={"size": 12, "color": "#1f2937"})
        figure.add_annotation(x=0, y=limit, xanchor="left", yanchor="bottom", xshift=5, yshift=2, showarrow=False,
                              text=_whole(limit), font={"size": 12, "color": "#1f2937"})
    labels = []
    for level in CONDITION_LEVELS:  # one trace per level, always in this order: the filter buttons index them
        selected = [row for row in rows if row_level(row, model) == level]
        tone = condition_level_tone(level)
        figure.add_trace(go.Scatter(
            x=[row["current"]["points"] for row in selected], y=[row["previous_average"] for row in selected],
            mode="markers", name=level_label(level), showlegend=False,
            marker={"color": tone["fill"], "size": 12, "line": {"color": "white", "width": 1.5}},
            customdata=[[row["unit"], _hover_level(row, level)] for row in selected],
            marker_symbol=["diamond" if row.get("x_week") else "circle" for row in selected],
            hovertemplate=("<b>%{customdata[0]}</b> · %{customdata[1]}<br>"
                           + t("emin_view.hover_points_derived" if derived else "emin_view.hover_points") + ": %{x:.1f}<br>"
                           + t("emin_view.hover_average_derived" if derived else "emin_view.hover_average")
                           + ": %{y:.1f}<extra></extra>")))
        labels += [{"unit": row["unit"], "x": row["current"]["points"], "y": row["previous_average"],
                    "level": level, "color": "#0f172a",
                    "top": isinstance(row.get("rank"), int) and row["rank"] <= TOP_RANKS} for row in selected]
    apply_dashboard_theme(figure, title="", height=SCATTER_HEIGHT)
    figure.update_layout(margin={"l": 62, "r": 14, "t": 10, "b": 58}, dragmode=False,
                         meta={"fleetLabels": labels, "xLimit": x_limit, "yLimit": y_limit, "zones": zones,
                               "thresholds": [limits.green_max, limits.red_min],
                               "labelTitle": t("emin_beta.scatter_label_title"), "levels": list(CONDITION_LEVELS)},
                         hoverlabel={"bgcolor": "white", "font": {"color": "#1f2937"}})
    figure.update_xaxes(range=[0, x_limit], title={"text": t("emin_view.axis_x_derived" if derived else "emin_view.axis_x"), "font": {"size": 12}},
                        nticks=7, automargin=True, fixedrange=True, gridcolor="rgba(255,255,255,.85)")
    figure.update_yaxes(range=[0, y_limit],
                        title={"text": t("emin_view.axis_y_derived" if derived else "emin_view.axis_y"), "font": {"size": 12}},
                        nticks=5, automargin=True, fixedrange=True, gridcolor="rgba(255,255,255,.85)")
    return figure


def fleet_position(report: dict, daily=None):
    model = report.get("condition_model")
    title, icon = t("emin_view.position_title"), "fas fa-braille"
    derived = False
    if not model and DERIVE_SCATTER_WITHOUT_MODEL:
        model, derived = derived_scatter_model(report, daily), True
    if not model:
        return card(model_unavailable(), title=title, icon=icon, subtitle=t("emin_view.position_subtitle"),
                    card_id="emin-fleet-position")
    rows = _scatter_rows(model)
    if derived and not rows:
        return card(model_unavailable(), title=title, icon=icon, subtitle=t("emin_view.position_subtitle"),
                    card_id="emin-fleet-position")
    if not rows:
        return card(empty_note(t("emin_beta.no_comparable")), title=title, icon=icon,
                    subtitle=t("emin_view.position_subtitle"), card_id="emin-fleet-position")
    counts = _zone_counts(model, rows)
    level_counts = Counter(row_level(row, model) for row in rows)
    figure = position_figure(model, rows, counts)
    names = zone_names(from_condition_model(model))
    summary = t("emin_view.chart_summary", **{zone: counts[zone] for zone in (GREEN, YELLOW, RED)},
                green_name=names[GREEN], yellow_name=names[YELLOW], red_name=names[RED])
    unplotted = len(model["rows"]) - len(rows)
    earlier = sum(1 for row in rows if row.get("x_week"))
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
        html.P(t("emin_view.position_derived_note" if derived else "emin_view.position_caption"), className="eh-note"),
        html.P(t("emin_view.position_earlier_week", count=earlier), className="eh-note") if earlier else None,
        html.P(t("emin_view.position_unplotted_derived" if derived else "emin_view.position_unplotted", count=unplotted), className="eh-note") if unplotted else None,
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
        _points_cell(current, level, from_condition_model(model).red_min),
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


# Columns whose header carries the scale of the number below it (a tooltip says how it is built).
_COLUMN_HINTS = {"rank": "emin_view.col_rank_hint", "average": "emin_view.col_average_hint"}


def _ranking_head() -> html.Thead:
    return html.Thead(html.Tr([
        html.Th(t(f"emin_view.col_{name}"), scope="col",
                title=t(_COLUMN_HINTS[name]) if name in _COLUMN_HINTS else None)
        for name in ("rank", "unit", "level", "points", "change", "main", "average", "rate")]))


def _groups_tooltip(row: dict) -> str:
    """The unit's event groups as published (`rows[].groups`), shown as a tooltip on the Equipo cell."""
    groups = row.get("groups") or []
    return (t("emin_view.groups_tooltip", count=len(groups)) + ": " + "; ".join(groups[:6])
            + (" …" if len(groups) > 6 else "")) if groups else t("emin_view.scope_none")


def _domain_text(domains: dict) -> str:
    """The three domains that contribute most to the historical average, as published."""
    top = sorted(((name, value) for name, value in domains.items() if value is not None),
                 key=lambda item: (-item[1], item[0]))[:3]
    return " · ".join(f"{name} {value:.1f}" for name, value in top) if top else t("emin_view.no_domains")


def _comparison_cell(comparison: dict) -> html.Td:
    status = "insufficient" if comparison.get("missing") or not comparison.get("status") else comparison["status"]
    delta = comparison.get("delta")
    detail = (f" {delta:+.1f}" if delta is not None and status != "insufficient" else "")
    return html.Td(html.Span([html.Span(className="eh-dot", style={"background": MOVEMENT_DOT.get(status, "#94a3b8")}),
                              movement_text(status), detail], className="eh-movement"))


def _priority_cell(priority) -> html.Td:
    if priority not in {"high", "low"}:
        return html.Td(t("emin_view.priority_none"), className="eh-muted")
    high = priority == "high"
    return html.Td(html.Span(t(f"emin_view.priority_{priority}"), className="eh-chip",
                             style={"background": "#fee2e2" if high else "#f1f5f9",
                                    "color": "#b91c1c" if high else "#334155"}))


def _published_ranking(report: dict, eligible: set[str]):
    """The ranking from `beta_report.rows` alone (no condition model): published order and published
    Puesto, never renumbered when a group filter hides rows."""
    rows = sorted((row for row in report["rows"] if row["unit"] in eligible),
                  key=lambda row: (row.get("rank") is None, row.get("rank") or 0))
    if not rows:
        return dbc.Alert(t("emin_beta.empty_filter"), color="light", class_name="mb-0")
    columns = ("rank", "unit", "average_daily", "priority", "obs_weeks", "obs_days", "domains", "change")
    body = [html.Tr([
        html.Td(f"#{row['rank']}" if row.get("rank") is not None else t("emin_view.not_available")),
        html.Th([unit_link(row["unit"]),
                 html.Span(t("emin_view.top_badge"), className="eh-badge")
                 if isinstance(row.get("rank"), int) and row["rank"] <= TOP_RANKS else None], scope="row",
                title=_groups_tooltip(row)),
        html.Td(number(row.get("points"))),
        _priority_cell(row.get("priority")),
        html.Td(row["observed_weeks"] if row.get("observed_weeks") is not None else t("emin_view.not_available")),
        html.Td(row["observed_days"] if row.get("observed_days") is not None else t("emin_view.not_available")),
        html.Td(_domain_text(row.get("domains") or {})),
        _comparison_cell(row.get("comparison") or {}),
    ], **{"data-emin-fleet-unit": row["unit"]}) for row in rows]
    return html.Div([
        model_unavailable(),
        html.Div(html.Table([
            html.Thead(html.Tr([html.Th(t(f"emin_view.col_{name}"), scope="col",
                                        title=t("emin_view.col_average_daily_hint") if name == "average_daily" else None)
                                for name in columns])),
            html.Tbody(body),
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
        return _published_ranking(report, eligible)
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

"""Operación y rendimiento > Explicación del desempeño: figures and tables (data in
src/data/operation_performance_explanation.py, rules in documentation/operation_performance/causas_operacionales.md).

- the week's conclusions: units in Revisar and why (engine, operation, no identified cause), and how many
  repeat over the weeks;
- which probable causes affect the most units: one bar per cause, the units where it explains the loss
  (solid) and the ones where it is only present (light);
- the causes of each unit: one row per unit, its decision, persistence, conclusion and one cell per cause
  family (a click on the unit opens its evidence);
- whether each operational criterion tells a slow truck apart (base rate), and the road portfolio.
"""

from __future__ import annotations

from typing import Optional

import dash_bootstrap_components as dbc
import pandas as pd
import plotly.graph_objects as go
from dash import html

from dashboard.components.oil_ui import NEUTRAL, kpi_tile
from dashboard.components.operation_performance_charts import _style, empty_figure
from dashboard.components.operation_performance_views import decision_chip, verdict_chip
from shared.severity import SEVERITY_TIERS
from src.data import operation_performance as op
from src.data import operation_performance_explanation as ex
from src.i18n import t

UNIT_BUTTON = "opp-exp-unit"      # pattern id type of a unit of the per-unit table (opens its evidence)

FAMILY_COLOR = {ex.MOTOR: "#b91c1c", ex.OPERACION: "#1f5f8b", ex.CAMINO: "#a16207", ex.PRODUCTIVIDAD: "#64748b"}
LIGHT = {ex.MOTOR: "#fca5a5", ex.OPERACION: "#a9c4d6", ex.CAMINO: "#fde68a", ex.PRODUCTIVIDAD: "#cbd5e1"}
PARTIAL_TONE = {"bg": "#fef9c3", "text": "#854d0e", "border": "#fde68a"}
CONCLUSION_TONE = {
    ex.C_MOTOR: SEVERITY_TIERS["alto"], ex.C_OPERACION: SEVERITY_TIERS["atencion"],
    ex.C_SIN_CAUSA: NEUTRAL, ex.C_SIN_VERIFICAR: NEUTRAL,
}


def criterion_label(criterion: str) -> str:
    return t(f"opp.exp.criterion.{criterion}")


def family_label(family: str) -> str:
    return t(f"opp.exp.family.{family}")


def cause_label(row) -> str:
    """"Motor · Turbo degradado", "Operación · Carga": the engine causes keep OP-PE's name."""
    name = row["causa"] if row["familia"] == ex.MOTOR else criterion_label(row["causa"])
    return f"{family_label(row['familia'])} · {name}"


# ------------------------------------------------------------------------------------------------
# The week's conclusions
# ------------------------------------------------------------------------------------------------

def conclusion_row(counts: dict) -> dbc.Row:
    if not counts:
        return dbc.Row()
    total = counts.get("revisar", 0)
    tiles = [
        ("revisar", total, "fa-triangle-exclamation", "alto" if total else None),
        (ex.C_MOTOR, counts.get(ex.C_MOTOR, 0), "fa-gears", "alto" if counts.get(ex.C_MOTOR) else None),
        (ex.C_OPERACION, counts.get(ex.C_OPERACION, 0), "fa-road", "atencion" if counts.get(ex.C_OPERACION) else None),
        (ex.C_SIN_CAUSA, counts.get(ex.C_SIN_CAUSA, 0), "fa-circle-question", None),
        ("persistentes", counts.get("persistentes", 0), "fa-clock-rotate-left", "atencion" if counts.get("persistentes") else None),
    ]
    cols = [dbc.Col(kpi_tile(t(f"opp.exp.kpi.{key}"), value, icon=icon, tier=tier,
                             caption=t(f"opp.exp.kpi.{key}.caption", total=total)), xs=12, sm=6, lg=True)
            for key, value, icon, tier in tiles]
    return dbc.Row(cols, className="g-3 mb-4")


def gps_notice(gps: Optional[ex.GpsData]) -> Optional[html.Div]:
    """Why the GPS columns are empty, when they are."""
    if gps is None:
        key = "opp.exp.no_gps"
    elif not gps.analizada:
        key = "opp.exp.week_not_analysed"
    else:
        return None
    return html.Div([html.I(className="fas fa-circle-info me-2", **{"aria-hidden": "true"}), t(key)],
                    className="alert alert-light border mb-4 opp-exp__notice")


# ------------------------------------------------------------------------------------------------
# Which causes affect the most units
# ------------------------------------------------------------------------------------------------

def ranking_figure(ranking: pd.DataFrame) -> go.Figure:
    """Horizontal stacked bars, the cause affecting the most units on top: solid = it explains the loss,
    light = present but it does not explain it."""
    if ranking is None or ranking.empty:
        return empty_figure(t("opp.exp.ranking.empty"))
    frame = ranking.iloc[::-1].reset_index(drop=True)      # plotly draws the first category at the bottom
    labels = [cause_label(r) for _, r in frame.iterrows()]
    fig = go.Figure()
    for part, color_map, name in (("explica", FAMILY_COLOR, t("opp.exp.legend.explica")),
                                  ("presente", LIGHT, t("opp.exp.legend.presente"))):
        units = frame[f"unidades_{part}"].apply(lambda v: ", ".join(v) if v else "—")
        fig.add_trace(go.Bar(
            y=labels, x=frame[part], orientation="h", name=name, showlegend=False,
            marker={"color": [color_map[f] for f in frame["familia"]], "line": {"color": "#ffffff", "width": 1}},
            customdata=units, text=[str(v) if v else "" for v in frame[part]], textposition="inside",
            hovertemplate="<b>%{y}</b><br>" + name + ": %{x}<br>%{customdata}<extra></extra>",
        ))
    # The bars take their family's color, so the legend shows the two parts in neutral tones instead.
    for name, color in ((t("opp.exp.legend.explica"), "#475569"), (t("opp.exp.legend.presente"), "#cbd5e1")):
        fig.add_trace(go.Bar(y=[None], x=[None], orientation="h", name=name, marker={"color": color}, hoverinfo="skip"))
    height = max(260, 34 * len(frame) + 90)
    _style(fig, height=height, x=t("opp.exp.axis.units"),
           xaxis={"dtick": 1, "rangemode": "tozero"}, yaxis={"automargin": True})
    fig.update_layout(barmode="stack", bargap=0.35, margin={"l": 16, "r": 24, "t": 36, "b": 48})
    return fig


def ranking_caption(table: pd.DataFrame, which: str) -> str:
    return t(f"opp.exp.population.caption.{which}", n=len(table))


# ------------------------------------------------------------------------------------------------
# The causes of each unit
# ------------------------------------------------------------------------------------------------

def _chip(text: str, tone: dict, title: Optional[str] = None) -> html.Span:
    return html.Span(text, className="kpi-chip opp-exp__chip", title=title,
                     style={"background": tone["bg"], "color": tone["text"], "borderColor": tone.get("border")})


def state_cell(state, family: str, explains: bool) -> html.Td:
    """A GPS criterion of the unit: "Sí" in its family's tone only when it explains the loss."""
    if state is None or (not isinstance(state, str) and pd.isna(state)):
        return html.Td(html.Span("—", className="oil-cell-empty"), className="oil-col-center")
    if state == ex.SI:
        tone = SEVERITY_TIERS["atencion"] if explains else PARTIAL_TONE
        label = t("opp.exp.state.si_explica") if explains else t("opp.exp.state.si")
        return html.Td(_chip(label, tone, t(f"opp.exp.state.si.help.{family}")), className="oil-col-center")
    if state == ex.PARCIAL:
        return html.Td(_chip(t("opp.exp.state.parcial"), {"bg": "#fefce8", "text": "#a16207", "border": "#fef08a"},
                             t("opp.exp.state.parcial.help")), className="oil-col-center")
    if state == ex.NO:
        return html.Td(html.Span(t("opp.exp.state.no"), className="opp-exp__no"), className="oil-col-center")
    key = "no_descartable" if state == ex.NO_DESCARTABLE else "sin_datos"
    return html.Td(html.Span(t(f"opp.exp.state.{key}"), className="oil-cell-empty", title=t(f"opp.exp.state.{key}.help")),
                   className="oil-col-center")


def _motor_cell(row) -> html.Td:
    if row["motor_explica"]:
        return html.Td(html.Div([verdict_chip(row.get("motor_veredicto") or op.APOYADA),
                                 html.Div(", ".join(row["motor_explica"]), className="opp-exp__cause")]),
                       className="oil-col-left")
    if row["motor_presente"]:
        return html.Td(html.Div([html.Span(t("opp.exp.motor.presente"), className="opp-exp__no"),
                                 html.Div(", ".join(row["motor_presente"]), className="opp-exp__cause")]),
                       className="oil-col-left")
    text = t("opp.exp.motor.descartado") if row["motor_verificado"] else t("opp.exp.motor.sin_verificar")
    return html.Td(html.Span(text, className="opp-exp__no"), className="oil-col-left")


def _persistence(value) -> html.Span:
    if value == "confirmado":
        return _chip(t("opp.exp.persistence.confirmado"), SEVERITY_TIERS["alto"], t("opp.exp.persistence.confirmado.help"))
    if value == "a confirmar":
        return _chip(t("opp.exp.persistence.a_confirmar"), SEVERITY_TIERS["atencion"], t("opp.exp.persistence.a_confirmar.help"))
    return html.Span("—", className="oil-cell-empty")


def _conclusion(row) -> html.Span:
    key = row["causa"]
    if key == ex.C_NO_APLICA:
        return html.Span("—", className="oil-cell-empty")
    text = t(f"opp.exp.conclusion.{key}")
    if key == ex.C_MOTOR and row["motor_explica"]:
        text = f"{text}: {row['motor_explica'][0]}"
    elif key == ex.C_OPERACION and row["operacion_explica"]:
        text = f"{text}: {', '.join(criterion_label(c) for c in row['operacion_explica'])}"
    return _chip(text, CONCLUSION_TONE.get(key, NEUTRAL), t(f"opp.exp.conclusion.{key}.help"))


def units_table(table: pd.DataFrame, gps: Optional[ex.GpsData]) -> html.Div:
    if table.empty:
        return html.P(t("opp.exp.units.empty"), className="text-muted mb-0")
    criteria = [c for c, _ in ex.CRITERIA]
    groups = [(ex.OPERACION, [c for c, f in ex.CRITERIA if f == ex.OPERACION]),
              (ex.CAMINO, [c for c, f in ex.CRITERIA if f == ex.CAMINO]),
              (ex.PRODUCTIVIDAD, [c for c, f in ex.CRITERIA if f == ex.PRODUCTIVIDAD])]
    top = html.Tr([
        html.Th("", colSpan=5),
        html.Th(family_label(ex.MOTOR), className="oil-col-left opp-exp__group"),
        *[html.Th(family_label(f), colSpan=len(cs), className="oil-col-center opp-exp__group") for f, cs in groups],
    ])
    header = html.Tr([
        html.Th(t("opp.exp.col.unit"), className="oil-col-left"),
        html.Th(t("opp.exp.col.decision"), className="oil-col-center"),
        html.Th(t("opp.exp.col.iv_rel"), className="oil-col-right"),
        html.Th(t("opp.exp.col.persistence"), className="oil-col-center"),
        html.Th(t("opp.exp.col.conclusion"), className="oil-col-left"),
        html.Th(t("opp.exp.col.motor"), className="oil-col-left"),
        *[html.Th(criterion_label(c), className="oil-col-center", title=t(f"opp.exp.criterion.{c}.help")) for c in criteria],
    ])
    body = []
    for _, row in table.iterrows():
        unit = row["unidad"]
        iv = row.get("iv_rel_p50")
        body.append(html.Tr([
            html.Th(html.Button([html.Span(unit), html.I(className="fas fa-arrow-up-right-from-square ms-2",
                                                         **{"aria-hidden": "true"})],
                                id={"type": UNIT_BUTTON, "unit": unit}, n_clicks=0, type="button",
                                className="opp-causes__open", title=t("opp.exp.open_unit", unit=unit)),
                    scope="row", className="oil-col-left"),
            html.Td(decision_chip(row.get("decision")), className="oil-col-center"),
            html.Td("—" if iv is None or pd.isna(iv) else f"{iv:.3f}".replace(".", ","), className="oil-col-right"),
            html.Td(_persistence(row.get("persistencia")), className="oil-col-center"),
            html.Td(_conclusion(row), className="oil-col-left"),
            _motor_cell(row),
            *[state_cell(row.get(c), ex.FAMILY[c], c in (row.get("operacion_explica") or [])) for c in criteria],
        ]))
    return html.Div(html.Table([html.Thead([top, header]), html.Tbody(body)], className="oil-table opp-exp__table",
                               **{"aria-label": t("opp.panel.exp_units.title")}),
                    className="opp-ftable__scroll opp-exp__scroll")


# ------------------------------------------------------------------------------------------------
# Does each criterion tell the truck apart (base rate), and the road portfolio
# ------------------------------------------------------------------------------------------------

def _pct(value) -> str:
    return "—" if value is None or pd.isna(value) else f"{100 * value:.0f} %"


def readings_table(gps: Optional[ex.GpsData]) -> html.Div:
    if gps is None or gps.tasa_base is None or gps.tasa_base.empty:
        return html.P(t("opp.exp.readings.empty"), className="text-muted mb-0")
    order = {c: i for i, (c, _) in enumerate(ex.CRITERIA)}
    frame = gps.tasa_base.assign(_o=gps.tasa_base["criterio"].map(order)).sort_values("_o")
    rows = []
    for _, r in frame.iterrows():
        lift = r.get("lift_ruta_semana")
        reading = str(r.get("lectura") or "")
        tone = SEVERITY_TIERS["atencion"] if reading == ex.DISTINGUE else NEUTRAL
        rows.append(html.Tr([
            html.Th(criterion_label(r["criterio"]), scope="row", className="oil-col-left"),
            html.Td(_pct(r.get("tasa_iv_bajo")), className="oil-col-right"),
            html.Td(_pct(r.get("tasa_sin_iv_bajo")), className="oil-col-right"),
            html.Td("—" if lift is None or pd.isna(lift) else f"{lift:.2f}".replace(".", ","), className="oil-col-right"),
            html.Td(_chip(t(f"opp.exp.reading.{reading.replace(' ', '_').replace('ó', 'o')}"), tone), className="oil-col-center"),
        ]))
    header = html.Tr([html.Th(t("opp.exp.readings.col.criterion"), className="oil-col-left"),
                      html.Th(t("opp.exp.readings.col.low"), className="oil-col-right"),
                      html.Th(t("opp.exp.readings.col.normal"), className="oil-col-right"),
                      html.Th(t("opp.exp.readings.col.lift"), className="oil-col-right"),
                      html.Th(t("opp.exp.readings.col.reading"), className="oil-col-center")])
    return html.Div(html.Table([html.Thead(header), html.Tbody(rows)], className="oil-table opp-exp__table"),
                    className="opp-ftable__scroll")


def sectors_table(sectors: pd.DataFrame) -> html.Div:
    if sectors is None or sectors.empty:
        return html.P(t("opp.exp.sectors.empty"), className="text-muted mb-0")
    rows = []
    for _, r in sectors.iterrows():
        hours = r.get("horas_perdidas_semana")
        rows.append(html.Tr([
            html.Td(str(int(r["rango"])) if pd.notna(r.get("rango")) else "—", className="oil-col-right"),
            html.Td(_chip(t(f"opp.exp.priority.{str(r.get('prioridad')).replace(' ', '_')}"),
                          SEVERITY_TIERS["alto"] if r.get("persistente") else PARTIAL_TONE), className="oil-col-center"),
            html.Td(str(int(r["semanas_candidato"])) if pd.notna(r.get("semanas_candidato")) else "—", className="oil-col-right"),
            html.Td("—" if hours is None or pd.isna(hours) else (f"{hours:.1f} h" if hours >= 0.1 else f"{60 * hours:.0f} min").replace(".", ","),
                    className="oil-col-right"),
            html.Td(str(r.get("rutas") or "—")[:60], className="oil-col-left"),
            html.Td(str(r.get("confirmacion_terreno") or "—"), className="oil-col-center"),
        ]))
    header = html.Tr([html.Th("#", className="oil-col-right"),
                      html.Th(t("opp.exp.sectors.col.priority"), className="oil-col-center"),
                      html.Th(t("opp.exp.sectors.col.weeks"), className="oil-col-right"),
                      html.Th(t("opp.exp.sectors.col.hours"), className="oil-col-right"),
                      html.Th(t("opp.exp.sectors.col.routes"), className="oil-col-left"),
                      html.Th(t("opp.exp.sectors.col.field"), className="oil-col-center")])
    return html.Div(html.Table([html.Thead(header), html.Tbody(rows)], className="oil-table opp-exp__table"),
                    className="opp-ftable__scroll")

"""Monitoreo > Alertas > Vista General for V2 alerts: the four-level treemap, the table and the
selected-row summary.

Everything here reads the V2 alert frame (``src/data/alerts_v2/frame.py``); the type, severity and
trigger of an alert are stored values and are never recalculated. The bar charts, KPIs and filters of
the page are the ones of spec 1.

Treemap: Gatillo -> Sistema -> Subsistema -> Señal (telemetry) / Tipo de anomalía (oil). An alert
counts once, under the technique that raised it (``trigger_source``), so a multi-technique alert sits
only under its trigger and the treemap total equals the KPI total. Each trigger is drawn as a frame with a
header band in ITS OWN colour (Telemetría blue, Aceite yellow); a system keeps its fixed colour under both
triggers. The trigger colours are used only on that frame and band, never on a system, subsystem or last-level
cell (Motor is also blue and Hidráulico also yellow: the frame is what keeps the triggers apart).
"""

from __future__ import annotations

import textwrap
from typing import Any, Dict, List, Optional

import dash_bootstrap_components as dbc
import pandas as pd
import plotly.graph_objects as go
from dash import dash_table, html

from dashboard.components.alerts_charts import (
    ALERTS_CHART_HEIGHT,
    FEATURE_NAMES_ES,
    NO_SIGNAL_KEY,
    PARETO_SELECTED_OUTLINE,
    UNMAPPED_SYSTEM_COLOR,
    _stored_systems,
    _text_color_on,
    first_signal_key,
    system_display_colors,
    translate_system_label,
)
from dashboard.components.alerts_tables import alerts_report_table_styles
from dashboard.components.labels import light_tint, source_style
from src.data.alerts_v2.systems import SUBSYSTEM_CODES
from src.data.emin_alert_evidence import evidence_label
from src.i18n import t
from src.utils.date_utils import format_local
from src.utils.logger import get_logger

logger = get_logger(__name__)

GATILLO_TELEMETRY = "TELEMETRY"
GATILLO_OIL = "OIL"
FILTER_GATILLO = "gatillo"
FILTER_SYSTEM = "system"
FILTER_TRIGGER = "trigger"

# One colour per trigger, on its frame and header band only (addendum 2). The pale plate of the mockup is the
# colour the plate would show between the frame and the system cells; Plotly draws the frame and the band as the same
# fill, and the system cells cover the plate completely, so the plate colours are kept here for the record.
GATILLO_COLORS = {GATILLO_TELEMETRY: "#1d4ed8", GATILLO_OIL: "#facc15"}
GATILLO_PLATE_COLORS = {GATILLO_TELEMETRY: "#eff4ff", GATILLO_OIL: "#fffbe6"}
GATILLO_TEXT_COLORS = {GATILLO_TELEMETRY: "#ffffff", GATILLO_OIL: "#1a252f"}   # white on blue, dark on yellow
GATILLO_FALLBACK_COLOR = "#5b6470"      # a trigger the data names that is neither of the two
GATILLO_GAP = 5                         # white line between the two trigger frames
_GATILLO_ORDER = (GATILLO_TELEMETRY, GATILLO_OIL)


# ----------------------------------------------------------------------------- labels
def gatillo_label(source: Any) -> str:
    """"Telemetría" / "Aceite" for the stored ``trigger_source``; unknown values keep their text."""
    raw = str(source or "").strip().upper()
    if raw == GATILLO_TELEMETRY:
        return t("alerts_v2.gatillo_telemetry")
    if raw == GATILLO_OIL:
        return t("alerts_v2.gatillo_oil")
    return str(source) if str(source or "").strip() else t("alerts_v2.gatillo_unknown")


def subsystem_label(value: Any) -> str:
    """The Subsistema as shown: a telemetry code in Spanish (``COOLING`` -> Refrigeración), a component
    name or an oil compartment as stored; "Sin subsistema" when there is none."""
    if value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)) or not str(value).strip():
        return t("alerts_charts.sin_subsistema")
    raw = str(value).strip()
    if raw.upper() in SUBSYSTEM_CODES:
        return t(f"alerts_v2.subsystem_{raw.lower()}")
    return raw


def signal_or_anomaly_label(key: Optional[str], gatillo: Any) -> str:
    """The Señal / Anomalía of an alert: the catalogue label of a signal code, the anomaly type of an
    oil trigger as stored, or the fallback of its trigger."""
    if key is None or key == NO_SIGNAL_KEY:
        if str(gatillo or "").strip().upper() == GATILLO_OIL:
            return t("alerts_v2.sin_anomalia_registrada")
        return t("alerts_report.sin_senal_registrada")
    return FEATURE_NAMES_ES.get(key, key)


def _signal_key(value: Any) -> str:
    return first_signal_key(value) or NO_SIGNAL_KEY


# ----------------------------------------------------------------------------- treemap
def _wrap(label: str, width: int = 16) -> str:
    return "<br>".join(textwrap.wrap(label, width=width, break_long_words=False)) or label


def create_v2_treemap(
    alerts_df: pd.DataFrame,
    selected_gatillo: Optional[str] = None,
    selected_system: Optional[str] = None,
    selected_trigger: Optional[str] = None,
) -> go.Figure:
    """The four-level treemap of the V2 page (see the module docstring).

    Click-to-filter: each node's ``customdata`` is ``[filter key, filter value]`` as in spec 1;
    Gatillo cells filter by ``gatillo`` (the stored trigger source), system cells by ``system`` (the
    displayed label), last-level cells by ``trigger`` (the raw key), and Subsistema cells filter
    nothing. A selection never removes cells: the tree stays whole and the rest fades.
    """
    if alerts_df.empty:
        return go.Figure().add_annotation(
            text=t("alerts_callbacks.no_data_available"), xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
        )
    try:
        frame = alerts_df.copy()
        frame["_gatillo"] = frame["trigger_source"].astype(str).str.upper()
        frame["_system"] = frame["sistema"].map(translate_system_label)
        frame["_subsystem"] = frame["subsistema"].map(subsystem_label) if "subsistema" in frame.columns else subsystem_label(None)
        frame["_key"] = frame["Trigger_Var"].map(_signal_key) if "Trigger_Var" in frame.columns else NO_SIGNAL_KEY
        total = len(frame)
        leaves = frame.groupby(["_gatillo", "_system", "_subsystem", "_key"], sort=False).size().reset_index(name="Count")
        colors_by_system = system_display_colors(_stored_systems(frame))

        dim_gatillo, dim_system = t("alerts_v2.filter_gatillo"), t("alerts_general.filter_system")
        dim_subsystem, dim_trigger = t("alerts_general.filter_subsystem"), t("alerts_v2.filter_trigger")
        has_selection = bool(selected_gatillo or selected_system or selected_trigger)

        ids, labels, parents, values, colors, hover, texts, targets, outlines = [], [], [], [], [], [], [], [], []
        line_colors: List[str] = []
        text_colors: List[str] = []

        def in_selection(gatillo: str, system: str, key: str) -> bool:
            return (
                (not selected_gatillo or gatillo == selected_gatillo)
                and (not selected_system or system == selected_system)
                and (not selected_trigger or key == selected_trigger)
            )

        # Plotly writes the LABEL (never the ``text``) in the header of a cell that has children, so the header text
        # "Telemetría (78)" / "Motor (32)" of the mockup is the label of those cells; a last-level cell keeps its own
        # label and a text of "label, count".
        def add(node_id, label, parent, count, color, path, text, target, active=True, selected=False, frame=False):
            if has_selection and not active:
                color = light_tint(color, 0.7)
            outlines.append(3 if selected else GATILLO_GAP if frame else 1)
            line_colors.append(PARETO_SELECTED_OUTLINE if selected else "white")
            text_colors.append(_text_color_on(color))
            share = t("alerts_charts.treemap_hover_tail", count=count, pct=count / total * 100 if total else 0.0)
            ids.append(node_id), labels.append(label), parents.append(parent), values.append(count), colors.append(color)
            hover.append("<br>".join([*path, share])), texts.append(text), targets.append(target)

        order = [g for g in _GATILLO_ORDER if g in set(leaves["_gatillo"])] + sorted(set(leaves["_gatillo"]) - set(_GATILLO_ORDER))
        for g_index, gatillo in enumerate(order):
            g_leaves = leaves[leaves["_gatillo"] == gatillo]
            g_id, g_label, g_count = str(g_index), gatillo_label(gatillo), int(g_leaves["Count"].sum())
            g_line = f"<b>{dim_gatillo}:</b> {g_label}"
            add(
                g_id, f"{g_label} ({g_count})", "", g_count, GATILLO_COLORS.get(gatillo, GATILLO_FALLBACK_COLOR), [g_line], f"{g_label} ({g_count})", [FILTER_GATILLO, gatillo],
                active=any(in_selection(gatillo, s, k) for s, k in zip(g_leaves["_system"], g_leaves["_key"])),
                selected=bool(selected_gatillo) and gatillo == selected_gatillo and not selected_system and not selected_trigger,
                frame=True,
            )
            system_totals = g_leaves.groupby("_system", sort=False)["Count"].sum().sort_values(ascending=False)
            for s_index, (system, s_count) in enumerate(system_totals.items()):
                s_id = f"{g_id}/{s_index}"
                base = colors_by_system.get(system, UNMAPPED_SYSTEM_COLOR)
                s_line = f"<b>{dim_system}:</b> {system}"
                s_leaves = g_leaves[g_leaves["_system"] == system]
                add(
                    s_id, f"{system} ({int(s_count)})", g_id, int(s_count), base, [g_line, s_line], f"{system} ({int(s_count)})", [FILTER_SYSTEM, system],
                    active=any(in_selection(gatillo, system, k) for k in s_leaves["_key"]),
                    selected=bool(selected_system) and system == selected_system and not selected_trigger,
                )
                sub_totals = s_leaves.groupby("_subsystem", sort=False)["Count"].sum().sort_values(ascending=False)
                for u_index, (subsystem, u_count) in enumerate(sub_totals.items()):
                    u_id = f"{s_id}/{u_index}"
                    u_line = f"<b>{dim_subsystem}:</b> {subsystem}"
                    rows = s_leaves[s_leaves["_subsystem"] == subsystem].sort_values("Count", ascending=False)
                    add(
                        u_id, f"{subsystem} ({int(u_count)})", s_id, int(u_count), light_tint(base, 0.3), [g_line, s_line, u_line],
                        f"{subsystem} ({int(u_count)})", ["", ""],
                        active=any(in_selection(gatillo, system, k) for k in rows["_key"]),
                    )
                    for l_index, leaf in enumerate(rows.to_dict("records")):
                        key, count = leaf["_key"], int(leaf["Count"])
                        label = signal_or_anomaly_label(key, gatillo)
                        add(
                            f"{u_id}/{l_index}", label, u_id, count, light_tint(base, 0.62),
                            [g_line, s_line, u_line, f"<b>{dim_trigger}:</b> {label}"], f"{_wrap(label)}<br>{count}",
                            [FILTER_TRIGGER, key], active=in_selection(gatillo, system, key),
                            selected=bool(selected_trigger) and in_selection(gatillo, system, key),
                        )

        fig = go.Figure(go.Treemap(
            ids=ids, labels=labels, parents=parents, values=values, branchvalues="total",
            marker=dict(
                colors=colors,
                line=dict(width=outlines, color=line_colors),
                pad=dict(t=22, l=3, r=3, b=3),
            ),
            customdata=targets, text=texts, texttemplate="%{text}", hovertext=hover, hoverinfo="text",
            textfont=dict(size=12, color=text_colors),
            maxdepth=-1, pathbar=dict(visible=True, thickness=18),
        ))
        fig.update_layout(
            template="plotly_white", height=ALERTS_CHART_HEIGHT, margin=dict(l=5, r=5, t=5, b=5),
            uniformtext=dict(minsize=10, mode="hide"),
        )
        return fig
    except Exception as exc:  # the page shows the error instead of an empty card
        logger.error("alerts v2: cannot build the treemap: %s", exc, exc_info=True)
        return go.Figure().add_annotation(
            text=t("component_hours_callbacks.error", str_e=str(exc)), xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
        )


# ----------------------------------------------------------------------------- table
TABLE_COLUMNS = ("Fecha", "Unidad", "Fuente", "Gatillo", "Sistema", "Subsistema", "Señal / Anomalía", "Diagnóstico")
_COLUMN_LABELS = {
    "Fecha": "alerts_v2.col_fecha", "Unidad": "alerts_v2.col_unidad", "Fuente": "alerts_v2.col_fuente",
    "Gatillo": "alerts_v2.col_gatillo", "Sistema": "alerts_v2.col_sistema", "Subsistema": "alerts_v2.col_subsistema",
    "Señal / Anomalía": "alerts_v2.col_signal_anomaly", "Diagnóstico": "alerts_v2.col_diagnostico",
}


def date_cell(row: pd.Series) -> str:
    """Telemetry alerts: local date and time. Oil alerts: the date only, and under it the report date
    of the trigger sample."""
    if str(row.get("trigger_source") or "").upper() == GATILLO_OIL:
        day = pd.Timestamp(row["alert_date"]).strftime("%d/%m/%Y") if pd.notna(row.get("alert_date")) else "-"
        report = row.get("report_date")
        if report is not None and pd.notna(report):
            return f"{day}\n" + t("alerts_v2.report_date_short", date=pd.Timestamp(report).strftime("%d/%m/%Y"))
        return day
    return format_local(row["Timestamp"])


def v2_table_rows(alerts_df: pd.DataFrame) -> List[Dict[str, Any]]:
    """One dictionary per alert, newest first; ``id`` is the alert id (what a row click reads back)."""
    rows = []
    for _, row in alerts_df.sort_values("Timestamp", ascending=False).iterrows():
        source, source_color = source_style(row.get("Trigger_type", ""))
        key = _signal_key(row.get("Trigger_Var"))
        diagnosis = row.get("ai_diagnosis")
        diagnosis = diagnosis if isinstance(diagnosis, str) and diagnosis.strip() else t("alerts_report.sin_diagnostico_ia_disponible")
        checks = [str(item) for item in (row.get("ai_checks") if isinstance(row.get("ai_checks"), (list, tuple)) else [])]
        rows.append({
            "id": row.get("FusionID", "-"), "ID": row.get("FusionID", "-"),
            "Fecha": date_cell(row),
            "Unidad": row.get("UnitId", "-"),
            "Fuente": source, "fuente_color": source_color,
            "Gatillo": gatillo_label(row.get("trigger_source")),
            "Sistema": translate_system_label(row.get("sistema")),
            "Subsistema": subsystem_label(row.get("subsistema")),
            "Señal / Anomalía": signal_or_anomaly_label(key, row.get("trigger_source")),
            "Diagnóstico": diagnosis, "diagnostico_completo": diagnosis,
            "comprobaciones": "\n".join(checks),
            "Evidencia": evidence_label(row),
            "has_maintenance": bool(row.get("has_maintenance", False)),
            "maintenance_week": row.get("maintenance_evidence_weeks", ""),
            "maintenance_window_start": row.get("maintenance_window_start", ""),
            "maintenance_window_end": row.get("maintenance_window_end", ""),
            "maintenance_summary": row.get("maintenance_evidence_summary", ""),
            "maintenance_tasks": row.get("maintenance_evidence_tasks", ""),
            "v2": True,
        })
    return rows


def create_v2_alerts_table(alerts_df: pd.DataFrame) -> Any:
    """The executive table of the V2 page (same id, selection and highlight as spec 1's)."""
    if alerts_df is None or alerts_df.empty:
        return dbc.Alert(t("alerts_callbacks.no_hay_alertas_para_los_filtros"), color="info")
    rows = v2_table_rows(alerts_df)
    return dash_table.DataTable(
        id="alerts-datatable",
        columns=[{"name": t(_COLUMN_LABELS[name]), "id": name} for name in TABLE_COLUMNS],
        data=rows, active_cell=None, cell_selectable=True,
        filter_action="native", sort_action="native", sort_mode="multi", page_action="native", page_size=15,
        tooltip_data=[{"Diagnóstico": {"value": row["Diagnóstico"], "type": "text"}} for row in rows],
        tooltip_duration=None,
        style_table={"overflowX": "auto", "overflowY": "auto", "maxHeight": "560px"},
        style_cell={
            "textAlign": "left", "padding": "9px", "fontSize": "12px",
            "fontFamily": "var(--bs-body-font-family, system-ui, sans-serif)", "whiteSpace": "normal", "height": "auto", "minWidth": "90px",
        },
        style_header={"backgroundColor": "#23384d", "color": "white", "fontWeight": "bold", "textAlign": "center", "whiteSpace": "normal"},
        style_cell_conditional=[
            {"if": {"column_id": "Fecha"}, "whiteSpace": "pre-line", "minWidth": "104px"},
            {"if": {"column_id": "Diagnóstico"}, "minWidth": "260px", "maxWidth": "420px"},
            {"if": {"column_id": "Señal / Anomalía"}, "minWidth": "150px"},
            {"if": {"column_id": "Fuente"}, "minWidth": "110px", "width": "110px", "maxWidth": "130px"},
            {"if": {"column_id": "Gatillo"}, "minWidth": "90px", "width": "90px"},
        ],
        style_data_conditional=alerts_report_table_styles(),
    )


# ----------------------------------------------------------------------------- selected-row summary
def v2_selected_summary(row: Dict[str, Any], maintenance_block: Any = None) -> dbc.Card:
    """The card under the table for a selected row: the diagnosis and the recommended checks, with no
    probable cause and no "Acción" line (V2 has neither)."""
    checks = [line for line in str(row.get("comprobaciones") or "").split("\n") if line.strip()]
    return dbc.Card([
        dbc.CardHeader([html.I(className="fas fa-bullseye me-2"), t("alerts_callbacks.resumen_de", row_get_id=row.get("ID", "-"))]),
        dbc.CardBody([
            dbc.Row([
                dbc.Col([html.Small(t("alerts_general.filter_unit"), className="text-muted d-block"), html.Strong(row.get("Unidad", "-"))], md=2),
                dbc.Col([html.Small(t("alerts_general.filter_system"), className="text-muted d-block"), html.Strong(row.get("Sistema", "-"))], md=2),
                dbc.Col([
                    html.Small(t("alerts_v2.col_fuente"), className="text-muted d-block"),
                    html.Strong(row.get("Fuente", "-"), style={"color": row["fuente_color"]} if row.get("fuente_color") else None),
                ], md=2),
                dbc.Col([html.Small(t("alerts_v2.col_gatillo"), className="text-muted d-block"), html.Strong(row.get("Gatillo", "-"))], md=2),
                dbc.Col([html.Small(t("alerts_callbacks.evidencia"), className="text-muted d-block"), html.Strong(row.get("Evidencia", "-"))], md=4),
            ], className="mb-3"),
            html.Strong(t("alerts_v2.diagnosis"), className="d-block"),
            html.P(row.get("diagnostico_completo") or t("alerts_report.sin_diagnostico_ia_disponible"), className="mb-2", style={"whiteSpace": "pre-wrap"}),
            html.Strong(t("alerts_v2.checks"), className="d-block"),
            html.Ul([html.Li(line) for line in checks], className="mb-2") if checks else html.P(t("alerts_v2.not_available"), className="text-muted mb-2"),
            maintenance_block,
            dbc.Button(
                [html.I(className="fas fa-arrow-right me-1"), t("alerts_callbacks.ver_detalle_de_la_alerta")],
                id="general-nav-to-detail-button", color="primary", size="sm", className="mt-3",
            ),
        ]),
    ], className="shadow-sm", style={"borderLeft": "4px solid #3498db"})

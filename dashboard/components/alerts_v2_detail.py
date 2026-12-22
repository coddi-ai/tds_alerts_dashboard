"""Monitoreo > Alertas > Vista Detallada for V2 alerts.

``build_v2_detail(client, alert_row)`` is what ``update_detail_view`` returns when the V2 page is
released. All data comes from :mod:`src.data.alerts_v2.detail` (the V2 tables of one alert); this module
only decides how to draw it. Nothing here recalculates an alert's type, severity or counts, and a view
without data keeps its place and says why ("Sin datos" / "No disponible" / "No aplica").

Layout, top to bottom: case header (Unidad, Sistema, Subsistema, Fecha, Gatillo; one status badge per
technique, the trigger one marked "(gatillo)"; the trigger callout) -> Análisis inteligente (two boxes)
-> the two evidence sections, the trigger's first -> maintenance (EMIN as today, CDA "No disponible").
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import dash_bootstrap_components as dbc
import pandas as pd
import plotly.graph_objects as go
from dash import dcc, html

from dashboard.components.alerts_charts import (
    NO_SIGNAL_KEY,
    create_context_kpis_cards_golden,
    create_gps_route_map_golden,
    first_signal_key,
    system_color,
    translate_system_label,
)
from dashboard.components.alerts_v2_general import (
    GATILLO_OIL,
    gatillo_label,
    signal_or_anomaly_label,
    subsystem_label,
)
from dashboard.components.alerts_v2_evidence_figures import severity_chip
from src.data import alert_oil_sample
from src.data.alerts_v2 import detail as v2, evidence as evidence_data, oil as oil_v2, status, telemetry
from src.data.emin_alert_evidence import evidence_flag
from src.i18n import t
from src.utils.date_utils import format_local, to_local_naive
from src.utils.logger import get_logger

logger = get_logger(__name__)

# Sub-tab ids (the toggle callback lives in dashboard/callbacks/alerts_v2_callbacks.py).
TEL_SELECTOR_ID = "alert-v2-tel-selector"
TEL_WINDOW_ID = "alert-v2-tel-window"
TEL_TREND_ID = "alert-v2-tel-trend"
TAB_WINDOW, TAB_TREND = "window", "trend"

# Limit levels, from the mildest to the strictest of each rule.
LEVEL_COLORS = {
    "marginal": "#c9a227", "condemning": "#e8710a", "critical": "#c0392b",   # replay rules (3 levels)
    "warn": "#e8710a", "crit": "#c0392b",                                      # live rule (2 levels)
}
SEVERITIES = ("LOW", "MEDIUM", "HIGH")          # colours: one definition with the criticality chart (alerts_v2_evidence_figures.severity_*)
_CONTEXT_SIGNALS = ("engine_load_pct", "engine_speed_rpm", "EngLoad", "EngSpd", "Payload")


# ----------------------------------------------------------------------------- small helpers
def _missing(value: Any) -> bool:
    return value is None or (not isinstance(value, (list, tuple, dict)) and pd.isna(value)) or (isinstance(value, str) and not value.strip())


def _day_text(value: Any) -> str:
    return "-" if _missing(value) else pd.Timestamp(value).strftime("%d/%m/%Y")


def _rich(template: str, **parts: Any) -> list:
    """``template`` with each ``{name}`` replaced by a component (bold numbers inside a sentence)."""
    out: list = []
    for token in re.split(r"(\{\w+\})", template):
        match = re.fullmatch(r"\{(\w+)\}", token)
        out.append(parts[match.group(1)] if match and match.group(1) in parts else token)
    return out


def _note(message: Any, color: str = "secondary", icon: Optional[str] = None, className: str = "mb-0") -> dbc.Alert:
    children = [html.I(className=f"fas {icon} me-2"), message] if icon else message
    return dbc.Alert(children, color=color, className=className)


def _guard(builder: Callable[[], Any], section_key: str) -> Any:
    """A section that fails shows its own error; it never takes the page down."""
    try:
        return builder()
    except Exception as exc:  # noqa: BLE001 - the page must keep rendering
        logger.exception("alerts v2: section %s failed", section_key)
        return dbc.Alert(t("alerts_v2.section_error", section=t(section_key), error=str(exc)), color="danger")


# ----------------------------------------------------------------------------- status pills
_PILL_CLASS = {
    status.NORMAL: "normal", status.ALERT: "alert", status.ABNORMAL: "abnormal",
    status.NO_DATA: "no-data", status.NOT_APPLICABLE: "not-applicable",
}


def state_text(state: str, technique: str, only_events: bool = False) -> str:
    """The word of a state: Normal / Alerta / Anormal / Sin datos (Sin muestra for oil) / No aplica."""
    if state == status.NO_DATA:
        return t("alerts_v2.state_no_sample" if technique == status.OIL else "alerts_v2.state_no_data")
    if state == status.NOT_APPLICABLE:
        return t("alerts_v2.state_not_applicable")
    if state == status.NORMAL and only_events:
        return t("alerts_v2.state_normal_events_only")
    return t({
        status.NORMAL: "alerts_v2.state_normal", status.ALERT: "alerts_v2.state_alert", status.ABNORMAL: "alerts_v2.state_abnormal",
    }.get(state, "alerts_v2.state_no_data"))


def _pill(text: str, state: str) -> html.Span:
    return html.Span(text, className=f"alert-v2-pill alert-v2-pill--{_PILL_CLASS.get(state, 'no-data')}")


def header_badge_text(badge: status.Badge) -> str:
    """The badge under the case header: ``Telemetría (gatillo): Anormal``, ``Aceite, última muestra: Normal``."""
    word = state_text(badge.state, badge.technique, badge.only_events)
    if badge.technique == status.TELEMETRY:
        return t("alerts_v2.badge_telemetry_trigger" if badge.is_trigger else "alerts_v2.badge_telemetry", state=word)
    if badge.is_trigger:
        return t("alerts_v2.badge_oil_trigger", state=word)
    if badge.state in (status.NO_DATA, status.NOT_APPLICABLE):
        return t("alerts_v2.badge_oil", state=word)
    return t("alerts_v2.badge_oil_last", state=word)


def section_badge_text(badge: status.Badge) -> str:
    """The badge on the right of a section heading."""
    word = state_text(badge.state, badge.technique, badge.only_events)
    if badge.technique == status.TELEMETRY:
        return t("alerts_v2.section_telemetry", state=word)
    if badge.state == status.NOT_APPLICABLE:
        return t("alerts_v2.badge_oil", state=word)
    return t("alerts_v2.section_oil_last", state=word)


def later_note(badge: status.Badge) -> Optional[html.Div]:
    """"Información posterior": data newer than the alert, apart from the badge, which it never changes."""
    later = badge.later
    if later is None:
        return None
    word = state_text(later.state, badge.technique)
    when = _day_text(later.when)
    if badge.technique == status.OIL and later.sample:
        text = t("alerts_v2.later_oil_sample", date=when, sample=later.sample, state=word)
    elif badge.technique == status.OIL:
        text = t("alerts_v2.later_oil", date=when, state=word)
    else:
        text = t("alerts_v2.later_telemetry", date=when, state=word)
    return html.Div([html.I(className="fas fa-clock-rotate-left me-2"), text], className="alert-v2-later small text-muted mb-3")


def _section_heading(icon: str, title: str, color_class: str, badge: status.Badge) -> dbc.Row:
    return dbc.Row([
        dbc.Col(html.H4([html.I(className=f"fas {icon} me-2"), title], className=f"{color_class} mb-2"), xs=12, md=True),
        dbc.Col(_pill(section_badge_text(badge), badge.state), xs="auto", className="mb-2"),
    ], className="align-items-center g-2 mt-4")


# ----------------------------------------------------------------------------- header
def _field(label: str, value: Any) -> dbc.Col:
    return dbc.Col([html.Small(label, className="text-muted d-block text-nowrap"), value], xs=6, lg=True)


def _date_field(ctx: v2.AlertContext) -> str:
    row = ctx.row
    if str(row.get("trigger_source") or "").upper() == GATILLO_OIL:
        day = _day_text(row.get("alert_date"))
        return f"{day} · " + t("alerts_v2.report_date_inline", date=_day_text(ctx.report_date)) if ctx.report_date is not None else day
    return format_local(row["Timestamp"])


def trigger_callout(ctx: v2.AlertContext) -> html.Div:
    """"Señal gatillo" (telemetry) / "Anomalía gatillo" (oil) and what triggered the alert."""
    source = str(ctx.row.get("trigger_source") or "").upper()
    key = first_signal_key(ctx.row.get("Trigger_Var")) or NO_SIGNAL_KEY
    label_key = "alerts_v2.callout_oil" if source == GATILLO_OIL else "alerts_callbacks.senal_gatillo"
    return html.Div([
        html.Div([html.I(className="fas fa-bolt me-2"), t(label_key)], className="alert-trigger-callout__label"),
        html.Div(signal_or_anomaly_label(key, source), className="alert-trigger-callout__value"),
    ], className="alert-trigger-callout")


def analysis_boxes(row: pd.Series) -> dbc.Row:
    """Análisis inteligente: Diagnóstico and Comprobaciones recomendadas (no probable cause, no "Verificar")."""
    diagnosis = row.get("ai_diagnosis")
    diagnosis = diagnosis if isinstance(diagnosis, str) and diagnosis.strip() else None
    checks_raw = row.get("ai_checks")
    checks = [str(item).strip() for item in list(checks_raw) if str(item).strip()] if checks_raw is not None and not isinstance(checks_raw, str) else []

    def box(title: str, icon: str, body: Any) -> dbc.Col:
        return dbc.Col(html.Div([
            html.H6([html.I(className=f"fas {icon} me-2"), title], className="mb-2"),
            body,
        ], className="p-3 bg-light rounded h-100"), md=6)

    return dbc.Row([
        box(t("alerts_v2.diagnosis"), "fa-search",
            html.P(diagnosis or t("alerts_report.sin_diagnostico_ia_disponible"), className="mb-0", style={"whiteSpace": "pre-wrap", "lineHeight": "1.5"})),
        box(t("alerts_v2.checks"), "fa-clipboard-check",
            html.Ul([html.Li(item) for item in checks], className="mb-0 ps-3") if checks else html.P(t("alerts_v2.not_available"), className="text-muted mb-0")),
    ], className="g-3")


def header_card(ctx: v2.AlertContext) -> dbc.Card:
    row = ctx.row
    badges = sorted([ctx.telemetry_badge, ctx.oil_badge], key=lambda badge: not badge.is_trigger)   # the trigger's first
    chips = [_pill(header_badge_text(badge), badge.state) for badge in badges]
    if evidence_flag(row.get("has_maintenance")):
        chips.append(html.Span([html.I(className="fas fa-tools me-1"), t("alert_evidence.maintenance")], className="alert-evidence-chip"))
    sistema = row.get("sistema")
    return dbc.Card([
        dbc.CardHeader([html.I(className="fas fa-fingerprint me-2"), html.Strong(t("alerts_callbacks.alerta", prepared_get_fusio=row.get("FusionID", "-")))], className="bg-light"),
        dbc.CardBody([
            dbc.Row([
                _field(t("alerts_general.filter_unit"), html.Strong(row.get("UnitId", "-"))),
                _field(t("alerts_general.filter_system"), html.Strong([
                    html.Span(className="alert-v2-system-dot", style={"backgroundColor": system_color(sistema)}),
                    translate_system_label(sistema),
                ])),
                _field(t("alerts_v2.col_subsistema"), html.Strong(subsystem_label(row.get("subsistema")))),
                _field(t("tab_mantenciones_general.fecha"), html.Strong(_date_field(ctx))),
                _field(t("alerts_v2.col_gatillo"), html.Strong(gatillo_label(row.get("trigger_source")))),
            ], className="g-3"),
            html.Div([
                html.Small(t("alerts_callbacks.fuentes_de_evidencia"), className="text-muted d-block text-nowrap mb-1"),
                html.Div(chips, className="d-flex flex-wrap gap-2"),
            ], className="mt-3"),
            trigger_callout(ctx),
            html.H5([html.I(className="fas fa-brain me-2"), t("alerts_callbacks.analisis_inteligente")], className="text-primary mt-4 mb-3 pb-2 border-bottom"),
            analysis_boxes(row),
        ]),
    ], className="shadow-sm", style={"borderTop": "3px solid #3498db"})


# ----------------------------------------------------------------------------- what fired
def fired_text(fired: Optional[v2.FiredLine]) -> str:
    """The line "Disparo: ..." from the trigger pre-alert's ``score`` and ``threshold``."""
    if fired is None or fired.score is None:
        return t("alerts_v2.fired_unavailable")
    side_key = "alerts_v2.fired_side_below" if str(fired.direction or "").upper() in ("BELOW", "LOW") else "alerts_v2.fired_side_above"
    peak = t("alerts_v2.fired_peak", peak=_fmt_number(fired.peak_value)) if fired.peak_value is not None else ""
    if fired.kind == "FRACTION":
        minutes = fired.window_minutes
        if str(fired.window_kind or "").upper() == "LOCAL_DAY":
            scope = t("alerts_v2.fired_scope_day")
        elif minutes in (60, None):
            scope = t("alerts_v2.fired_scope_hour")
        else:
            scope = t("alerts_v2.fired_scope_minutes", minutes=int(minutes))
        level = str(fired.level or "").lower()
        level_text = t(f"alerts_v2.level_{level}").lower() if level in LEVEL_COLORS else t("alerts_v2.level_unknown")
        threshold = "-" if fired.threshold is None else f"{fired.threshold * 100:.0f}"
        return t("alerts_v2.fired_fraction", share=f"{fired.score * 100:.0f}", scope=scope, side=t(side_key), level=level_text, threshold=threshold) + peak
    return t("alerts_v2.fired_score", score=_fmt_number(fired.score), threshold=_fmt_number(fired.threshold), side=t(side_key)) + peak


def _fmt_number(value: Optional[float]) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"
    return f"{value:.0f}" if abs(value) >= 1000 else f"{round(float(value), 2):g}"


# ----------------------------------------------------------------------------- telemetry: window
def _card(children: list, className: str = "mb-3") -> dbc.Card:
    return dbc.Card(dbc.CardBody(children), className=f"shadow-sm {className}")


def _no_data_text(reason: Optional[str], ctx: v2.AlertContext) -> str:
    return t({
        v2.NO_MINUTE_DATA: "alerts_v2.reason_no_minute_data",
        v2.NO_SIGNAL_DATA: "alerts_v2.reason_no_signal_data",
        v2.NO_SIGNALS: "alerts_v2.reason_no_signals",
        v2.NO_EVENTS: "alerts_v2.reason_no_events",
    }.get(reason or "", "alerts_v2.reason_no_minute_data"))


def _visible_supporting() -> int:
    from config.settings import get_settings

    return int(get_settings().alert_supporting_signals_visible)


def _context_frame(ctx: v2.AlertContext) -> pd.DataFrame:
    """The minutes around the alert in the shape the context indicators and the GPS map read."""
    available = set(telemetry.minute_columns(ctx.client))
    wanted = [name for name in _CONTEXT_SIGNALS if name in available]
    minutes = telemetry.minute_signals(ctx.client, ctx.unit, ctx.alert_time - v2.WINDOW_BEFORE, ctx.alert_time + v2.WINDOW_AFTER, wanted)
    if minutes.empty:
        return minutes
    frame = pd.DataFrame({"TimeStart": minutes["ts"]})
    frame["GPSLat"] = minutes["gps_lat"] if "gps_lat" in minutes.columns else None
    frame["GPSLon"] = minutes["gps_lon"] if "gps_lon" in minutes.columns else None
    frame["GPSElevation"] = minutes["gps_elevation_m"] if "gps_elevation_m" in minutes.columns else None
    for name in wanted:
        frame[f"{name}_Value"] = minutes[name]
    return frame


def _context_row(ctx: v2.AlertContext) -> dbc.Row:
    from config.settings import Settings

    frame = _context_frame(ctx)
    kpis = create_context_kpis_cards_golden(alert_data=frame, alert_time=ctx.alert_time, trigger="")
    gps = create_gps_route_map_golden(alert_data=frame, unit_id=ctx.unit, alert_time=ctx.alert_time, mapbox_token=Settings().mapbox_token)
    return dbc.Row([
        dbc.Col(dbc.Card([
            dbc.CardHeader(html.H5([html.I(className="fas fa-tachometer-alt me-2"), t("tab_alerts_detail.indicadores_de_contexto")], className="mb-0"), className="bg-light"),
            dbc.CardBody(kpis, className="p-3"),
        ], className="shadow-sm mb-4 h-100"), md=4),
        dbc.Col(dbc.Card([
            dbc.CardHeader(html.H5([html.I(className="fas fa-map-marked-alt me-2"), t("tab_alerts_detail.ubicacion_y_ruta_gps")], className="mb-0"), className="bg-light"),
            dbc.CardBody(dcc.Graph(figure=gps, config={"displayModeBar": True}, style={"height": "500px"}), className="p-2"),
        ], className="shadow-sm mb-4 h-100"), md=8),
    ], className="gx-3")


# ----------------------------------------------------------------------------- telemetry: event timeline
def _severity_name(severity: Any) -> str:
    raw = str(severity or "").upper()
    return t(f"alerts_v2.severity_{raw.lower()}") if raw in SEVERITIES else (raw.title() or t("alerts_v2.state_no_data"))


def _wrap_label(text: str, width: int = 34) -> str:
    words, lines, line = text.split(), [], ""
    for word in words:
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    lines.append(line)
    return "<br>".join(lines)


PILL_WIDTH = 0.088       # share of the window a text pill covers (about 100 px on a full-width plot)
PILL_MARGIN = 0.004
_SEVERITY_RANK = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}


def _pill_anchor(position: float) -> str:
    """A pill at either end of the window hangs inward, so it is never cut by the edge of the plot."""
    return "left" if position < 0.12 else "right" if position > 0.88 else "center"


def _pill_extent(position: float) -> Tuple[float, float]:
    anchor = _pill_anchor(position)
    left = position if anchor == "left" else position - PILL_WIDTH if anchor == "right" else position - PILL_WIDTH / 2
    return left, left + PILL_WIDTH


def _pill_flags(row_events: pd.DataFrame, start: pd.Timestamp, span: float) -> Dict[Any, bool]:
    """Which events of one row get a text pill: the most severe first, then the earliest, each only if its pill does
    not touch one already placed. The others stay on the row as small markers (hover names them). Nothing is dropped."""
    order = sorted(
        row_events.index,
        key=lambda i: (-_SEVERITY_RANK.get(str(row_events.at[i, "severity"] or "").upper(), 0), row_events.at[i, "start"]),
    )
    placed: List[Tuple[float, float]] = []
    flags: Dict[Any, bool] = {}
    for index in order:
        low, high = _pill_extent((row_events.at[index, "start"] - start).total_seconds() / span)
        fits = all(high + PILL_MARGIN <= other_low or low >= other_high + PILL_MARGIN for other_low, other_high in placed)
        flags[index] = fits
        if fits:
            placed.append((low, high))
    return flags


def event_timeline_figure(window: v2.EventWindow) -> go.Figure:
    """Rows = event types (the trigger ones first), a pill per event at its start (``Alta · 22:10``).

    Where events pile up on one row the pills of the less severe ones give way to small markers
    (``figure.layout.meta["unlabelled"]`` says how many), so no text is ever drawn over another."""
    events = window.events.copy()
    events["start"] = to_local_naive(events["ts_start"])
    events["end"] = to_local_naive(events["ts_end"])
    alert_local = to_local_naive(window.alert_time)
    events["label"] = events["event_label"].fillna(events["event_type_id"]).astype(str)
    groups = list(dict.fromkeys(zip(~events["is_trigger"], events["label"])))   # False sorts first -> trigger rows first
    groups.sort(key=lambda group: group[0])
    tags = {True: t("alerts_v2.event_other_tag"), False: t("alerts_v2.event_trigger_tag")}
    start, end = to_local_naive(window.start), to_local_naive(window.end)
    span = max((max(end, alert_local) - start).total_seconds(), 1.0)
    fig = go.Figure()
    unlabelled = 0
    for row_index, (is_other, label) in enumerate(groups):
        part = events[(events["label"] == label) & (events["is_trigger"] != is_other)]
        flags = _pill_flags(part, start, span)
        for index, event in part.iterrows():
            severity = str(event.get("severity") or "").upper()
            chip = severity_chip(severity)
            color = chip["fill"]
            if pd.notna(event["end"]) and event["end"] > event["start"]:
                fig.add_trace(go.Scatter(x=[event["start"], event["end"]], y=[row_index, row_index], mode="lines", showlegend=False, hoverinfo="skip", line=dict(color=color, width=8)))
            text = f"{_severity_name(severity)} · {event['start'].strftime('%H:%M')}"
            labelled = flags[index]
            unlabelled += 0 if labelled else 1
            fig.add_trace(go.Scatter(
                x=[event["start"]], y=[row_index], mode="markers", showlegend=False,
                marker=dict(size=1 if labelled else 9, color=color, symbol="diamond", line=dict(width=1, color=chip["border"])),
                hovertemplate=f"<b>{label}</b><br>{_severity_name(severity)}<br>{format_local(event['ts_start'])}<extra></extra>",
            ))
            if not labelled:
                continue
            anchor = _pill_anchor((event["start"] - start).total_seconds() / span)
            fig.add_annotation(x=event["start"], y=row_index, text=text, showarrow=False, xanchor=anchor, bgcolor=color, bordercolor=chip["border"], borderwidth=1, borderpad=3,
                               font=dict(size=11, color=chip["text"]))
    hours_back = int(math.ceil((alert_local - start) / pd.Timedelta(hours=6)))
    ticks = [alert_local - pd.Timedelta(hours=6 * step) for step in range(hours_back, -1, -1)]
    fig.add_shape(type="line", x0=alert_local, x1=alert_local, y0=0, y1=1, yref="y domain", line=dict(color="rgba(128,128,128,0.7)", width=2, dash="dot"))
    fig.update_layout(
        template="plotly_white", showlegend=False, height=70 + 64 * max(len(groups), 1), margin=dict(l=10, r=20, t=10, b=34),
        paper_bgcolor="white", plot_bgcolor="rgba(248,249,250,0.6)", hovermode="closest", meta={"unlabelled": unlabelled},
    )
    fig.update_xaxes(range=[start, max(end, alert_local)], tickmode="array", tickvals=ticks,
                     ticktext=[(f"-{6 * step} h" if step else t("alerts_v2.alert_tick")) for step in range(hours_back, -1, -1)],
                     tickfont=dict(size=10), showgrid=False, showline=True, linecolor="#e0e0e0")
    fig.update_yaxes(tickmode="array", tickvals=list(range(len(groups))), ticktext=[_wrap_label(f"{label} ({tags[is_other]})") for is_other, label in groups],
                     range=[len(groups) - 0.5, -0.5], showgrid=True, gridcolor="rgba(220,220,220,0.5)", automargin=True, tickfont=dict(size=12))
    return fig


def event_window_view(ctx: v2.AlertContext) -> html.Div:
    """Variant B: the 24 hours of events before the alert, the trigger ones marked, INFO hidden."""
    window = v2.event_window(ctx)
    scope = t("alerts_v2.events_scope_unit") if ctx.client == "emin" else t("alerts_v2.events_scope_component")
    head = [
        html.Div(t("alerts_v2.events_caption"), className="fw-bold mb-1"),
        html.Div(t("alerts_v2.events_subtitle", scope=scope), className="text-muted mb-2"),
    ]
    if window.reason:
        body = [*head, _note(_no_data_text(window.reason, ctx), "info", "fa-circle-info", "mb-0")]
    else:
        figure = event_timeline_figure(window)
        body = [*head, dcc.Graph(figure=figure, config={"displayModeBar": False})]
        crowded = int((figure.layout.meta or {}).get("unlabelled", 0))
        if crowded:
            body.append(html.Div(t("alerts_v2.events_unlabelled", count=crowded), className="small text-muted mt-1"))
    if window.hidden_info:
        body.append(html.Div(t("alerts_v2.events_info_hidden", count=window.hidden_info), className="small text-muted mt-1"))
    return html.Div([_card(body)])


# ----------------------------------------------------------------------------- telemetry section
def _sub_tab(label_key: str, value: str) -> dcc.Tab:
    return dcc.Tab(label=t(label_key), value=value, className="custom-tab pred-tab", selected_className="custom-tab--selected pred-tab--selected")


def _has_signal_view(ctx: v2.AlertContext) -> bool:
    """Does "Tendencia" have the Momento / Largo plazo views: an alert whose trigger is a signal, or an oil alert of a client with signals."""
    if not evidence_data.has_minute_data(ctx.client):
        return False
    return ctx.trigger_kind == v2.SIGNAL or (ctx.trigger_kind == v2.OIL and telemetry.has_signals(ctx.client))


def telemetry_section(ctx: v2.AlertContext) -> html.Div:
    """Evidencia de telemetría: the sub-tabs "Tendencia" (Momento de la alerta | Largo plazo for a signal alert, the event
    timeline for an event alert) and "Análisis de criticidad" (daily; drawn by a callback when the tab is shown)."""
    from dashboard.components import alerts_v2_evidence as evid

    badge = ctx.telemetry_badge
    parts: list = [_section_heading("fa-signal", t("tab_alerts_detail.evidencia_de_telemetria"), "text-primary", badge), later_note(badge)]
    if badge.state == status.NOT_APPLICABLE:
        parts.append(_note(t("alerts_v2.telemetry_not_applicable"), "secondary", "fa-ban"))
        return html.Div(parts, className="mb-4")
    settings = evid.config.evidence_settings()
    if not evidence_data.has_minute_data(ctx.client):
        # no minute files (EMIN): "Tendencia" is the unit's event timeline, with a line that says why there is no minute trend
        trend_panel = html.Div([evid.no_minute_note(), _guard(lambda: event_window_view(ctx), "alerts_v2.tab_window")])
    elif _has_signal_view(ctx):
        trend_panel = html.Div([
            evid.view_control(),
            html.Div(_guard(lambda: evid.moment_view(ctx), "alerts_v2.ev_view_moment"), id=evid.EV_MOMENT),
            _guard(lambda: evid.long_view(ctx), "alerts_v2.ev_view_long"),
        ])
    else:
        trend_panel = _guard(lambda: event_window_view(ctx), "alerts_v2.tab_window")
    parts.extend([
        dcc.Store(id=evid.EV_KEY, data=evid.evidence_key(ctx)), dcc.Store(id=evid.EV_VIEW, data=evid.VIEW_MOMENT),
        dcc.Store(id=evid.EV_WINDOW, data=settings["default_window"]),
        dcc.Tabs(id=TEL_SELECTOR_ID, value=TAB_WINDOW, className="mb-3",
                 children=[_sub_tab("alerts_v2.tab_window", TAB_WINDOW), _sub_tab("alerts_v2.tab_trend", TAB_TREND)]),
        html.Div(trend_panel, id=TEL_WINDOW_ID),
        html.Div(evid.criticality_view(ctx), id=TEL_TREND_ID, style={"display": "none"}),
    ])
    return html.Div(parts, className="mb-4")


# ----------------------------------------------------------------------------- oil section
def _chip(text: str) -> dbc.Badge:
    return dbc.Badge(text, color="light", text_color="dark", className="me-2 border", style={"fontSize": "1rem"})


def _oil_no_sample(ctx: v2.AlertContext) -> Any:
    reason = ctx.oil.reason
    if reason == oil_v2.TRIGGER_NOT_FOUND:
        return _note(t("alerts_v2.oil_trigger_not_found"), "warning", "fa-triangle-exclamation")
    if reason == oil_v2.NOT_REPORTED:
        return _note(t("alerts_callbacks.oil_no_sample_not_reported"), "secondary", "fa-flask")
    return _note(t("alerts_callbacks.no_hay_datos_de_tribologia_disponibles"), "secondary", "fa-flask")


def oil_section(ctx: v2.AlertContext) -> html.Div:
    from dashboard.callbacks.alerts_callbacks import _OIL_BADGE_STYLE, _oil_charts, _oil_days_before_alert_text, _oil_hours_badges
    from src.data.loaders import load_oil_classified

    badge = ctx.oil_badge
    parts: list = [_section_heading("fa-flask", t("alerts_callbacks.analisis_de_aceite"), "text-warning", badge), later_note(badge)]
    if badge.state == status.NOT_APPLICABLE:
        key = "alerts_v2.oil_not_applicable_client" if ctx.oil.reason == oil_v2.NO_OIL_DATA else "alerts_v2.oil_not_applicable"
        parts.append(_note(t(key), "secondary", "fa-ban"))
        return html.Div(parts, className="mb-5")
    sample = ctx.oil.sample
    if sample is None:
        parts.append(_oil_no_sample(ctx))
        return html.Div(parts, className="mb-5")

    sampled = sample.get("sampleDate")
    days = alert_oil_sample.days_before_alert(sampled, ctx.alert_day)
    when = _oil_days_before_alert_text(days)
    sample_text = t("alerts_callbacks.oil_sample_date_chip", date=_day_text(sampled))
    if ctx.oil.is_trigger:
        sample_text += " · " + t("alerts_v2.oil_trigger_sample")
    elif when:
        sample_text += f" · {when}"
    parts.append(html.Div([
        dbc.Badge(t("alerts_callbacks.id_muestra", tribology_id=sample.get("sampleNumber")), color="info", className="me-2", style=_OIL_BADGE_STYLE),
        _chip(sample_text),
        _chip(t("alerts_callbacks.oil_report_date_chip", date=_day_text(sample.get("reportDate")))),
        *_oil_hours_badges(sample),
    ], className="mb-3"))
    parts.append(_oil_charts(load_oil_classified(ctx.client), sample, ctx.client, extend_to=sampled))
    return html.Div(parts, className="mb-5")


# ----------------------------------------------------------------------------- maintenance
def maintenance_section(ctx: v2.AlertContext) -> Optional[html.Div]:
    if ctx.client == "emin":
        from dashboard.callbacks.alerts_callbacks import _create_emin_maintenance_evidence_section

        return _create_emin_maintenance_evidence_section(ctx.row)
    if ctx.client == "capstone":
        return None
    return html.Div([
        html.H4([html.I(className="fas fa-tools me-2"), t("alerts_callbacks.evidencia_de_mantenimiento")], className="text-secondary mb-3"),
        _note(t("alerts_v2.maintenance_not_available"), "secondary", "fa-circle-info"),
    ], className="mb-4")


# ----------------------------------------------------------------------------- the page
def build_v2_detail(client: str, alert_row: pd.Series) -> html.Div:
    """The whole Vista Detallada of one V2 alert."""
    ctx = v2.load_context(client, alert_row)
    telemetry_block = _guard(lambda: telemetry_section(ctx), "tab_alerts_detail.evidencia_de_telemetria")
    oil_block = _guard(lambda: oil_section(ctx), "alerts_callbacks.analisis_de_aceite")
    blocks = [oil_block, telemetry_block] if str(alert_row.get("trigger_source") or "").upper() == GATILLO_OIL else [telemetry_block, oil_block]
    sections = [_guard(lambda: header_card(ctx), "alerts_callbacks.analisis_inteligente"), *blocks]
    maintenance = _guard(lambda: maintenance_section(ctx), "alerts_callbacks.evidencia_de_mantenimiento")
    if maintenance is not None:
        sections.append(maintenance)
    return html.Div(sections)

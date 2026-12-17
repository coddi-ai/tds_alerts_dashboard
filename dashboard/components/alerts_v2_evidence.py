"""The layout of "Evidencia de telemetría" (spec ``spec_alerts_telemetry_evidence``).

``telemetry_section`` (in :mod:`dashboard.components.alerts_v2_detail`) builds the section from the parts here:

* **Tendencia** has two views for signal alerts, a segmented control "Momento de la alerta" | "Largo plazo". "Momento"
  is drawn with the alert; "Largo plazo" and "Análisis de criticidad" are drawn by callbacks
  (:mod:`dashboard.callbacks.alerts_v2_callbacks`) when they are shown, from the controls below, so the 90 days of minutes
  are read only when somebody asks for them and a change of "Ventana" or "Suavizado" never reads a file again.
* An alert without a signal (events) keeps its event timeline and has no control.

The controls are static components of the section (ids below), so a new alert starts again from the defaults.
"""

from __future__ import annotations

import logging
import time
from functools import lru_cache
from typing import Any, List, Optional

import dash_bootstrap_components as dbc
import pandas as pd
from dash import dcc, html

from dashboard.components import alerts_v2_detail as page
from dashboard.components import alerts_v2_evidence_figures as figs
from dashboard.components.alerts_charts import FEATURE_NAMES_ES, select_plottable_signals
from src.data.alerts_v2 import config, evidence as ev, telemetry
from src.data.alerts_v2 import detail as v2
from src.i18n import t
from src.utils.date_utils import format_local

logger = logging.getLogger(__name__)

# ids
EV_KEY = "alert-v2-ev-key"                       # dcc.Store: {"client", "alert_id"} of the alert on screen
EV_VIEW = "alert-v2-ev-view"                     # dcc.Store: "moment" | "long"
EV_WINDOW = "alert-v2-ev-window"                 # dcc.Store: days of the shared "Ventana"
EV_BTN_MOMENT, EV_BTN_LONG = "alert-v2-ev-btn-moment", "alert-v2-ev-btn-long"
EV_MOMENT, EV_LONG = "alert-v2-ev-moment", "alert-v2-ev-long"
EV_LONG_BODY, EV_CRIT_BODY = "alert-v2-ev-long-body", "alert-v2-ev-crit-body"
EV_WIN_LONG, EV_WIN_CRIT = "alert-v2-ev-window-long", "alert-v2-ev-window-crit"
EV_SMOOTH, EV_DOTS = "alert-v2-ev-smooth", "alert-v2-ev-dots"
EV_MORE_BTN, EV_MORE_BODY = "alert-v2-ev-more-btn", "alert-v2-ev-more-body"
EV_LONG_MORE_BTN = "alert-v2-ev-long-more-btn"
VIEW_MOMENT, VIEW_LONG = "moment", "long"

# The one segmented control (view switch, "Ventana", "Suavizado"). Each option also carries Bootstrap's own button classes, so a
# page that is missing this module's stylesheet still shows a joined group of buttons with a visible selected option, never
# the browser's default buttons.
SEG_ON = "btn btn-primary ev-view__btn ev-view__btn--on"
SEG_OFF = "btn btn-outline-secondary ev-view__btn"


# ----------------------------------------------------------------------------- context of one alert
@lru_cache(maxsize=16)
def _context_cached(client: str, alert_id: str, minute: int, _row_key: Any) -> v2.AlertContext:
    from src.data import loaders

    row = loaders.load_alert_by_id(client, alert_id)
    if row.empty:
        raise LookupError(alert_id)
    return v2.load_context(client, row.iloc[0])


def context_for(client: str, alert_id: str) -> v2.AlertContext:
    """The detail context of an alert for a callback. The alert row is read through the viewer-scoped loader every time (so a
    viewer never gets an alert outside their units); the context built from it is kept for a minute."""
    from src.data import loaders

    row = loaders.load_alert_by_id(client, alert_id)
    if row.empty:
        raise LookupError(alert_id)
    return _context_cached(client, alert_id, int(time.time() // 60), str(row.iloc[0].get("Timestamp")))


def evidence_key(ctx: v2.AlertContext) -> dict:
    return {"client": ctx.client, "alert_id": ctx.alert_id}


# ----------------------------------------------------------------------------- small pieces
def state_name(fixed: Optional[ev.FixedState]) -> str:
    """The state's name in the page's language; a state the configuration does not name is shown as the data writes it."""
    if fixed is None:
        return ""
    if fixed.key in set(config.evidence_settings()["state_names"].values()):
        return t(f"alerts_v2.ev_state_{fixed.key}")
    return str(fixed.state).replace("_", " ").capitalize()


def graph(figure, label: str, *, height: Optional[int] = None) -> html.Div:
    """A chart with its text alternative (``role="img"``)."""
    return html.Div(dcc.Graph(figure=figure, config={"displayModeBar": False}, style=({"height": f"{height}px"} if height else None)), role="img", **{"aria-label": label})


def window_control(control_id: str, value: int) -> html.Div:
    """"Ventana": 14 / 30 / 60 / 90 Días, a segmented control shared by "Largo plazo" and "Análisis de criticidad"."""
    options = [{"label": t("alerts_v2.ev_days", n=days), "value": days} for days in config.evidence_settings()["windows"]]
    return _radio_segments(control_id, t("alerts_v2.ev_window"), options, value)


def smoothing_control(value: int) -> html.Div:
    options = [{"label": t("alerts_v2.ev_hours", n=hours), "value": hours} for hours in config.evidence_settings()["smoothing_hours"]]
    return _radio_segments(EV_SMOOTH, t("alerts_v2.ev_smoothing"), options, value)


def _radio_segments(control_id: str, label: str, options: list, value: Any) -> html.Div:
    """A radio group drawn as a segmented control: real radio inputs (hidden, so the arrow keys and the group semantics are the
    browser's) behind button-looking labels."""
    return html.Div([
        html.Small(label, className="text-muted d-block mb-1"),
        dbc.RadioItems(id=control_id, options=options, value=value, inline=True, className="ev-seg", inputClassName="btn-check",
                       labelClassName="btn btn-outline-secondary ev-seg__label", labelCheckedClassName="active ev-seg__label--on"),
    ], className="me-4", role="radiogroup", **{"aria-label": label})


def view_control() -> html.Div:
    """"Momento de la alerta" | "Largo plazo": a tablist (``role="tab"`` + ``aria-selected``; the arrow keys are handled in
    ``assets/alerts_v2_evidence.js``)."""
    return html.Div([
        html.Button(t("alerts_v2.ev_view_moment"), id=EV_BTN_MOMENT, n_clicks=0, role="tab", type="button", className=SEG_ON,
                    tabIndex=0, **{"aria-selected": "true", "data-ev-view": VIEW_MOMENT}),
        html.Button(t("alerts_v2.ev_view_long"), id=EV_BTN_LONG, n_clicks=0, role="tab", type="button", className=SEG_OFF,
                    tabIndex=-1, **{"aria-selected": "false", "data-ev-view": VIEW_LONG}),
    ], role="tablist", className="ev-view btn-group mb-3", **{"aria-label": t("alerts_v2.ev_view_label")})


def received_badge(share: Optional[float], periods: List[ev.Period]) -> html.Div:
    """"Datos recibidos": the share of the window's minutes that arrived and how many periods are missing (no severity colour)."""
    if share is None:
        return html.Div()
    if periods:
        longest = max(period.days for period in periods)
        caption = t("alerts_v2.ev_received_periods", n=len(periods), m=longest)
    else:
        caption = t("alerts_v2.ev_received_none")
    return html.Div([
        html.Div(t("alerts_v2.ev_received"), className="ev-badge__label"),
        html.Div(f"{share:.0f} %", className="ev-badge__value"),
        html.Div(caption, className="ev-badge__caption"),
    ], className="ev-badge text-end")


def _swatch(kind: str, text: str, color: str = "#1e3a8a") -> html.Span:
    shapes = {
        "line": {"display": "inline-block", "width": "18px", "height": "0", "borderTop": f"2px solid {color}", "verticalAlign": "middle"},
        "fade": {"display": "inline-block", "width": "18px", "height": "0", "borderTop": f"1.5px solid {color}", "verticalAlign": "middle"},
        "dot": {"display": "inline-block", "width": "9px", "height": "9px", "borderRadius": "50%", "background": color, "verticalAlign": "middle"},
        "box": {"display": "inline-block", "width": "12px", "height": "12px", "background": color, "border": "1px solid #e2e8f0", "verticalAlign": "middle"},
        "dash": {"display": "inline-block", "width": "18px", "height": "0", "borderTop": f"2px dashed {color}", "verticalAlign": "middle"},
    }
    return html.Span([html.Span(style=shapes[kind], className="me-1"), text], className="me-3 text-nowrap")


def legend(items: List[html.Span], note: Optional[str] = None, caption: Optional[Any] = None) -> html.Div:
    parts: list = [html.Div(items, className="small mt-2")]
    if note:
        parts.append(html.Div(note, className="small text-muted"))
    if caption:
        parts.append(html.P([html.Strong(t("alerts_v2.ev_how_to_read") + " "), caption], className="small mt-2 mb-0"))
    return html.Div(parts)


def _limits_unavailable(series: List[ev.MomentSeries], limits_version: Optional[str], reason: Optional[str], minute_states: List[str]) -> Optional[html.Div]:
    """"Límites no disponibles", naming what failed: the version that is not in the limits folder, the states that do not match."""
    if not series or not any(item.has_limits for item in series):
        return None
    failing = [item for item in series if item.has_limits and item.limits_reason]
    if not failing and not reason:
        return None
    why = failing[0].limits_reason if failing else reason
    if why == ev.LIMITS_NO_VERSION:
        detail = t("alerts_v2.limits_version", version=limits_version) if limits_version else t("alerts_v2.ev_limits_no_version")
    elif why == ev.LIMITS_NO_STATE:
        detail = t("alerts_v2.limits_states", states=", ".join(minute_states) or "-")
    else:
        detail = t("alerts_v2.ev_limits_no_readings")
    return html.Div([html.I(className="fas fa-triangle-exclamation me-2"), html.Strong(t("alerts_v2.limits_unavailable")), f" {detail}".rstrip()], className="small text-warning mb-2")


# ----------------------------------------------------------------------------- Momento de la alerta
def _moment_window_text(ctx: v2.AlertContext, moment: ev.Moment) -> str:
    if str(ctx.metrics.get("window_kind") or "").upper() == "LOCAL_DAY":
        return t("alerts_v2.ev_moment_day", date=page._day_text(v2.local_day(moment.alert_time)))
    if moment.start == moment.alert_time - v2.WINDOW_BEFORE and moment.end == moment.alert_time + v2.WINDOW_AFTER:
        return t("alerts_v2.ev_moment_default")
    return t("alerts_v2.ev_moment_period", start=format_local(moment.start), end=format_local(moment.end))


def moment_legend(has_zones: bool, only_critical: bool, with_marker: bool, with_gaps: bool, state: str) -> List[html.Span]:
    items = [_swatch("line", t("alerts_v2.ev_leg_fixed", state=state), figs.LINE_FIXED), _swatch("fade", t("alerts_v2.ev_leg_other"), figs.LINE_OTHER)]
    if has_zones:
        if not only_critical:
            items.append(_swatch("dot", t("alerts_v2.ev_leg_marginal"), figs.LINE_ALERT))
        items.append(_swatch("dot", t("alerts_v2.ev_leg_red"), figs.LINE_CRITICAL))
        if not only_critical:
            items.append(_swatch("box", t("alerts_v2.ev_leg_zone_alert"), figs.ZONE_ALERT))
        items.append(_swatch("box", t("alerts_v2.ev_leg_zone_crit_only") if only_critical else t("alerts_v2.ev_leg_zone_crit"), figs.ZONE_CRITICAL))
    if with_marker:
        items.append(_swatch("dash", t("alerts_v2.ev_leg_marker"), figs.MARKER))
    if with_gaps:
        items.append(_swatch("box", t("alerts_v2.ev_leg_gap"), "#e2e8f0"))
    return items


def _series_alt(series: ev.MomentSeries) -> str:
    values = series.frame["value"].dropna()
    name = FEATURE_NAMES_ES.get(series.signal_id, series.signal_id)
    if values.empty:
        return name
    return t("alerts_v2.ev_alt_moment", name=name, low=f"{values.min():.2f}", high=f"{values.max():.2f}", gaps=len(series.gaps))


def _signal_title(series: ev.MomentSeries, corroborates: bool = False) -> html.Div:
    name = FEATURE_NAMES_ES.get(series.signal_id, series.signal_id)
    return html.Div([html.Strong(name), html.Span(" · " + t("alerts_v2.ev_corroborates"), className="text-muted") if corroborates else None], className="mt-3 mb-1")


def _extra_toggle(button_id: str, body_id: str, hint: str, content: List[Any]) -> html.Div:
    """"Mostrar señales adicionales": the charts are drawn with the page and the button only shows or hides them."""
    return html.Div([
        html.Div([
            html.Button([html.Span(t("alerts_v2.ev_extra_show"), className="ev-extra__show"), html.Span(t("alerts_v2.ev_extra_hide"), className="ev-extra__hide")],
                        id=button_id, n_clicks=0, type="button", className="btn btn-outline-primary btn-sm me-3", **{"aria-expanded": "false", "aria-controls": body_id}),
            html.Span(hint, className="small text-muted"),
        ], className="my-3"),
        html.Div(content, id=body_id, style={"display": "none"}, className="ev-extra__body"),
    ])


def moment_view(ctx: v2.AlertContext) -> html.Div:
    """"Momento de la alerta": the trigger signal (or the component's signals on the sampling day) against the flat limits of the
    fixed state, plus supporting signals, context indicators and the GPS map for a signal alert."""
    oil = ctx.trigger_kind == v2.OIL
    moment = ev.moment(ctx)
    if oil:
        day = moment.day if moment.day is not None else ctx.alert_day
        title = t("alerts_v2.ev_moment_title_oil_corroborated" if moment.from_corroboration else "alerts_v2.ev_moment_title_oil", date=page._day_text(day))
    else:
        title = t("alerts_v2.ev_moment_title", window=_moment_window_text(ctx, moment))
    head: list = [html.Div(title, className="fw-bold")]
    if moment.reason:
        if oil:
            head.append(html.Div(t("alerts_v2.oil_day_corroborated", date=page._day_text(moment.day)) if moment.from_corroboration else t("alerts_v2.oil_day_no_prealerts")))
        head.append(page._note(page._no_data_text(moment.reason, ctx), "info", "fa-circle-info", "mb-0 mt-2"))
        return html.Div([page._card(head)])
    drawn = [series for series in moment.series if series.has_limits]
    lead = drawn[0] if drawn else moment.series[0]
    state = state_name(lead.fixed)
    head.append(html.Div(t("alerts_v2.ev_moment_subtitle_oil" if oil else "alerts_v2.ev_moment_subtitle", state=state or t("alerts_v2.ev_state_unknown")), className="text-muted small mb-2"))
    chips: list = []
    if lead.fixed is not None and lead.limits:
        chips.append(html.Span(t("alerts_v2.ev_limits_state_chip", state=state), className="ev-chip me-3"))
    if oil:
        chips.append(html.Span(t("alerts_v2.oil_day_corroborated", date=page._day_text(moment.day)) if moment.from_corroboration else t("alerts_v2.oil_day_no_prealerts")))
    else:
        chips.append(html.Span(page.fired_text(moment.fired)))
    head.append(html.Div(chips, className="mb-2"))
    note = _limits_unavailable(moment.series, moment.limits_version, moment.limits_reason, moment.minute_states)
    if note is not None:
        head.append(note)
    if moment.missing_signals:
        names = ", ".join(FEATURE_NAMES_ES.get(signal, signal) for signal in moment.missing_signals)
        head.append(html.Div([html.I(className="fas fa-triangle-exclamation me-2"), t("alerts_v2.signal_not_in_minutes", signals=names)], className="small text-warning mb-2"))

    has_zones = any(series.limits for series in moment.series)
    only_critical = has_zones and all(figs.level_class(limit.level) == "critical" for series in moment.series for limit in series.limits)
    legend_state = state or ""
    caption = t("alerts_v2.ev_howto_moment_oil" if oil else "alerts_v2.ev_howto_moment", state=legend_state)
    gaps = any(series.gaps for series in moment.series)
    body: list = [*head]
    extras: list = []
    if oil:
        corroborating = [s for s in moment.series if s.role == "CORROBORATING"]
        visible_count = len(corroborating) or page._visible_supporting()
        ordered = [*corroborating, *[s for s in moment.series if s.role != "CORROBORATING"]]
        for index, series in enumerate(ordered):
            block = html.Div([
                _signal_title(series, series.role == "CORROBORATING"),
                graph(figs.moment_figure(series, moment, state_name=state_name(series.fixed) or state), _series_alt(series)),
            ])
            (body if index < visible_count else extras).append(block)
        body.append(legend(moment_legend(has_zones, only_critical, False, gaps, legend_state), caption=caption))
        card = page._card(body)
        extra_block = _extra_toggle(EV_MORE_BTN, EV_MORE_BODY, t("alerts_v2.ev_extra_hint"), extras) if extras else None
        return html.Div([card, extra_block])
    trigger = next((s for s in moment.series if s.role == "TRIGGER"), None)
    if trigger is not None:
        body.append(graph(figs.moment_figure(trigger, moment, state_name=state_name(trigger.fixed)), _series_alt(trigger)))
    supports = [s for s in moment.series if s.role == "SUPPORT"]
    plottable, left_out = select_plottable_signals([s.signal_id for s in supports])
    supports = [s for s in supports if s.signal_id in plottable]
    body.append(legend(moment_legend(has_zones, only_critical, True, gaps, legend_state), caption=caption))
    cards = [page._card(body)]
    if supports:
        small = [html.Div([html.Div(html.Strong(FEATURE_NAMES_ES.get(s.signal_id, s.signal_id)), className="mb-1"),
                           graph(figs.moment_figure(s, moment, plot_height=120, full_width=False, with_pill=False, with_strip=False, state_name=state_name(s.fixed)), _series_alt(s))],
                          className="ev-small") for s in supports]
        grid = html.Div(small, className="ev-small-grid")
        notes = [html.Div([html.I(className="fas fa-triangle-exclamation me-1"), t("alerts_callbacks.senal_es_adicional_es_no_catalogada", len_uncatalogued=len(left_out))], className="small text-warning mb-2")] if left_out else []
        cards.append(_extra_toggle(EV_MORE_BTN, EV_MORE_BODY, t("alerts_v2.ev_extra_hint"), [*notes, grid]))
    cards.append(page._context_row(ctx))
    return html.Div(cards)


# ----------------------------------------------------------------------------- Largo plazo
def _long_signals(ctx: v2.AlertContext) -> List[str]:
    if ctx.trigger_kind != v2.OIL:
        return [ctx.trigger_signal] if ctx.trigger_signal else []
    component = telemetry.component_signals(ctx.client, ctx.unit, ctx.component, ctx.position)
    return list(dict.fromkeys([*ctx.corroboration_signals, *component]))


def _long_block(ctx: v2.AlertContext, signal: str, window: int, smoothing: int, dots: bool, *, oil: bool, titled: bool) -> html.Div:
    series = ev.long_series(ctx, signal)
    first = ctx.alert_day - pd.Timedelta(days=ev.LOADED_DAYS - 1)
    daily = ev.daily_table(ctx, [signal], first, ctx.alert_day)
    days = ev.window_days_from(ctx.alert_day, window)
    share, periods = daily.received_share(days), daily.periods(days)
    name = FEATURE_NAMES_ES.get(signal, signal)
    heading = html.Div([
        html.Div(html.Strong(name), className="flex-grow-1") if titled else html.Div(className="flex-grow-1"),
        received_badge(share, periods),
    ], className="d-flex align-items-end mt-3")
    if series.reason or series.readings.empty:
        why = t("alerts_v2.reason_no_minute_data") if series.reason in (v2.NO_MINUTE_DATA, None) else t("alerts_v2.reason_no_signal_data")
        return html.Div([heading, page._note(why, "info", "fa-circle-info", "mb-0 mt-2")])
    notes: list = []
    if series.limits_reason:
        reason = {ev.LIMITS_NO_VERSION: t("alerts_v2.ev_limits_no_version"), ev.LIMITS_NO_STATE: t("alerts_v2.limits_states", states=state_name(series.fixed) or "-")}.get(series.limits_reason, "")
        notes.append(html.Div([html.I(className="fas fa-triangle-exclamation me-2"), html.Strong(t("alerts_v2.limits_unavailable")), f" {reason}".rstrip()], className="small text-warning mb-2"))
    figure = figs.long_figure(series, daily, window, smoothing, dots, ctx.alert_day, oil=oil)
    visible = ev.slice_window(series.readings, window, ctx.alert_day)
    alt = t("alerts_v2.ev_alt_long", name=name, n=window, readings=len(visible), periods=len(periods))
    return html.Div([heading, *notes, graph(figure, alt)])


def long_has_extra(ctx: v2.AlertContext) -> bool:
    """Does "Largo plazo" keep signals behind "Mostrar señales adicionales" (an oil alert with more signals than the visible ones)?"""
    if ctx.trigger_kind != v2.OIL:
        return False
    signals = _long_signals(ctx)
    return len(signals) > (len([s for s in signals if s in ctx.corroboration_signals]) or page._visible_supporting())


def long_body(ctx: v2.AlertContext, window: int, smoothing: int, dots: bool, more_clicks: int = 0) -> html.Div:
    """The content of "Largo plazo": one chart for a signal alert, one per signal of the component for an oil alert (each read
    when it is shown: the corroborating ones now, the others once "Mostrar señales adicionales" is pressed)."""
    oil = ctx.trigger_kind == v2.OIL
    signals = _long_signals(ctx)
    if not signals:
        return page._note(t("alerts_v2.reason_no_signals"), "info", "fa-circle-info", "mb-0")
    shown = signals
    extra: List[str] = []
    if oil:
        corroborating = [s for s in signals if s in ctx.corroboration_signals]
        count = len(corroborating) or page._visible_supporting()
        shown, extra = signals[:count], signals[count:]
    blocks = [_long_block(ctx, signal, window, smoothing, dots, oil=oil, titled=oil) for signal in shown]
    if extra and more_clicks % 2:
        blocks.extend(_long_block(ctx, signal, window, smoothing, dots, oil=oil, titled=True) for signal in extra)
    items = [_swatch("dot", t("alerts_v2.ev_leg_ten"), figs.DOT_FIXED), _swatch("line", t("alerts_v2.ev_leg_median", n=smoothing), figs.LINE_FIXED),
             _swatch("box", t("alerts_v2.ev_leg_zone_marginal"), figs.ZONE_ALERT), _swatch("dash", t("alerts_v2.ev_leg_marker"), figs.MARKER), _swatch("box", t("alerts_v2.ev_leg_gap"), "#e2e8f0")]
    caption = t("alerts_v2.ev_howto_long", state="", n=smoothing).replace("  ", " ")
    return html.Div([*blocks, legend(items, caption=caption)])


def long_view(ctx: v2.AlertContext) -> html.Div:
    """The shell of "Largo plazo": title, the controls and an empty body that the callback fills when the view is shown."""
    settings = config.evidence_settings()
    oil = ctx.trigger_kind == v2.OIL
    title_key = "alerts_v2.ev_long_title_oil" if oil else "alerts_v2.ev_long_title"
    return html.Div([page._card([
        html.Div(html.Span(id="alert-v2-ev-long-title", children=t(title_key, n=settings["default_window"])), className="fw-bold"),
        html.Div(t("alerts_v2.ev_long_subtitle"), className="text-muted small mb-2"),
        html.Div([
            window_control(EV_WIN_LONG, settings["default_window"]), smoothing_control(settings["default_smoothing_hours"]),
            html.Div(dbc.Checklist(id=EV_DOTS, options=[{"label": t("alerts_v2.ev_show_individual"), "value": "on"}], value=["on"], switch=False, className="mt-3"), className="me-4"),
        ], className="d-flex flex-wrap align-items-end"),
        dcc.Loading(html.Div(id=EV_LONG_BODY, className="mt-2"), type="circle"),
        html.Button([html.Span(t("alerts_v2.ev_extra_show"), className="ev-extra__show"), html.Span(t("alerts_v2.ev_extra_hide"), className="ev-extra__hide")],
                    id=EV_LONG_MORE_BTN, n_clicks=0, type="button", className="btn btn-outline-primary btn-sm my-3", style={"display": "none"}, **{"aria-expanded": "false"}),
    ])], id=EV_LONG, style={"display": "none"})


# ----------------------------------------------------------------------------- Análisis de criticidad
def _chip(chip: Optional[str]) -> Optional[html.Span]:
    if chip is None:
        return None
    return html.Span(t({ev.UP: "alerts_v2.ev_chip_up", ev.DOWN: "alerts_v2.ev_chip_down", ev.SAME: "alerts_v2.ev_chip_same"}[chip]), className="ev-chip align-self-center")


def _figure_value(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:.1f}".replace(".", ",") + " %"


def headline(recent: Optional[float], previous: Optional[float], chip: Optional[str], caption_key: str) -> html.Div:
    def block(label: str, value: Optional[float], muted: bool = False) -> html.Div:
        return html.Div([html.Div(label, className="small text-muted"), html.Div(_figure_value(value), className="ev-headline__value" + (" ev-headline__value--muted" if muted else "")),
                         html.Div(t(caption_key), className="small")], className="me-5")

    parts = [block(t("alerts_v2.ev_last7"), recent)]
    if previous is not None or recent is None:
        parts.append(block(t("alerts_v2.ev_prev28"), previous, True))
    parts.append(_chip(chip))
    return html.Div(parts, className="d-flex flex-wrap mt-2 mb-2")


def criticality_body(ctx: v2.AlertContext, window: int) -> html.Div:
    """"Análisis de criticidad" for ``window`` days: daily bars of a signal alert, of an oil alert's component, or the events per
    day of an alert without a signal."""
    if ev.events_mode(ctx):
        return _event_criticality(ctx, window)
    data = ev.criticality(ctx, window)
    oil = ctx.trigger_kind == v2.OIL
    if data.reason == v2.NO_SIGNALS:
        return page._note(t("alerts_v2.trend_no_signals"), "info", "fa-circle-info", "mb-0")
    chart_title = html.Div(t("alerts_v2.ev_crit_chart_title"), className="fw-bold small mt-3")
    badge = received_badge(data.received_total, data.periods) if not oil else html.Div()
    top = html.Div([headline(data.recent, data.previous, data.chip, "alerts_v2.ev_of_time"), badge], className="d-flex justify-content-between align-items-start flex-wrap")
    if data.reason:
        return page._note(t("alerts_v2.ev_crit_no_data", n=window), "info", "fa-circle-info", "mb-0 mt-2")
    figure = figs.criticality_figure(data, window, ctx.alert_day, oil=oil)
    alt = t("alerts_v2.ev_alt_crit", n=window, periods=len(data.periods), alert=sum(1 for v in data.yellow if v), critical=sum(1 for v in data.red if v))
    items = [_swatch("box", t("alerts_v2.ev_leg_zone_alert_box"), figs.LINE_ALERT), _swatch("box", t("alerts_v2.ev_leg_zone_crit_box"), figs.LINE_CRITICAL),
             _swatch("box", t("alerts_v2.ev_leg_gap"), "#e2e8f0"), _swatch("dash", t("alerts_v2.ev_leg_marker"), figs.MARKER)]
    pre_title = html.Div(t("alerts_v2.ev_prealerts_title"), className="fw-bold small mt-4")
    pre_note = html.Div(t("alerts_v2.ev_no_prealerts"), className="small text-muted") if not any(data.prealerts) else None
    return html.Div([
        top, chart_title, graph(figure, alt),
        legend(items, t("alerts_v2.ev_light_note"), t("alerts_v2.ev_howto_crit")),
        html.Div([pre_title, pre_note, graph(figs.prealert_figure(data, ctx.alert_day, window), t("alerts_v2.ev_alt_prealerts", n=sum(data.prealerts)))], className="mt-2"),
    ])


def _event_criticality(ctx: v2.AlertContext, window: int) -> html.Div:
    data = ev.event_criticality(ctx, window)
    if data.reason:
        return page._note(t("alerts_v2.ev_crit_no_events", n=window), "info", "fa-circle-info", "mb-0 mt-2")
    figure = figs.event_figure(data, window, ctx.alert_day)
    totals = figs.event_totals(data)
    alt = t("alerts_v2.ev_alt_events", n=window, high=totals["high"], medium=totals["medium"], low=totals["low"], total=totals["total"])
    return html.Div([
        headline(data.recent, data.previous, data.chip, "alerts_v2.ev_of_events"),
        html.Div(t("alerts_v2.ev_events_title"), className="fw-bold small mt-3"),
        graph(figure, alt),
        legend([_swatch("dash", t("alerts_v2.ev_leg_marker_day"), figs.MARKER)], caption=t("alerts_v2.ev_howto_events")),
    ])


def safe_criticality_body(ctx: v2.AlertContext, window: int) -> html.Div:
    """The body under the controls of "Análisis de criticidad", which is never blank: the content, an empty message or, when the
    build fails, "No se pudo cargar el análisis de criticidad." (the error goes to the log, the controls stay)."""
    try:
        return criticality_body(ctx, window)
    except Exception:  # noqa: BLE001 - the controls above stay usable
        logger.exception("alerts v2: Análisis de criticidad failed (%s, %s)", ctx.client, ctx.alert_id)
        return page._note(t("alerts_v2.ev_crit_error"), "danger", "fa-triangle-exclamation", "mb-0 mt-2")


def no_minute_note() -> html.Div:
    """Why "Tendencia" of a client without minute data is the event timeline and not a trend."""
    return html.Div([html.I(className="fas fa-circle-info me-2"), t("alerts_v2.ev_no_minute_data")], className="small text-muted mb-2")


def criticality_view(ctx: v2.AlertContext) -> html.Div:
    """"Análisis de criticidad": title, "Ventana" and the body, which is drawn with the section (the daily table is small) so the
    tab never opens empty; changing "Ventana" redraws it."""
    settings = config.evidence_settings()
    events = ev.events_mode(ctx)
    oil = ctx.trigger_kind == v2.OIL
    if events:
        subtitle = t("alerts_v2.ev_crit_subtitle_events", n=settings["default_window"])
    else:
        subtitle = t("alerts_v2.ev_crit_subtitle_oil" if oil else "alerts_v2.ev_crit_subtitle", n=settings["default_window"])
    return html.Div([page._card([
        html.Div(t("alerts_v2.ev_crit_title"), className="fw-bold"),
        html.Div(subtitle, className="text-muted small mb-2", id="alert-v2-ev-crit-subtitle"),
        window_control(EV_WIN_CRIT, settings["default_window"]),
        dcc.Loading(html.Div(safe_criticality_body(ctx, settings["default_window"]), id=EV_CRIT_BODY, className="mt-2"), type="circle"),
    ])])


def subtitles(ctx: v2.AlertContext, window: int) -> tuple:
    """``(long title, criticality subtitle)`` for the chosen window."""
    oil = ctx.trigger_kind == v2.OIL
    events = ev.events_mode(ctx)
    long_title = t("alerts_v2.ev_long_title_oil" if oil else "alerts_v2.ev_long_title", n=window)
    if events:
        crit = t("alerts_v2.ev_crit_subtitle_events", n=window)
    else:
        crit = t("alerts_v2.ev_crit_subtitle_oil" if oil else "alerts_v2.ev_crit_subtitle", n=window)
    return long_title, crit

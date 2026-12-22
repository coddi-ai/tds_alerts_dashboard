"""Small pieces of "Seguimiento de alertas": classification pills, response chips, KPI tiles, bars, nav buttons.

Colours come from the platform tokens (``status_chip.css``: ``--st-anormal-*`` / ``--st-alerta-*``); this module and
``assets/alert_followup.css`` are the only places the follow-up screens decide how a state looks. Colour is never the
only signal: every chip carries its text and an icon.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable, List, Optional, Sequence

import pandas as pd
from dash import html

from src.data import alert_followup_model as model
from src.data import alert_followup_unit_status as unit_status
from src.data import alert_followup_view as view
from src.data.alert_followup_config import (
    STATUS_CON_ACCION,
    STATUS_EN_EVALUACION,
    STATUS_NO,
    STATUS_SIN_RESPUESTA,
)
from src.i18n import t
from src.utils.date_utils import format_local
from src.utils.dash_ids import id_text

NAV_TYPE = "fu-nav"

STATUS_ICONS = {
    STATUS_CON_ACCION: "fas fa-check-circle",
    STATUS_EN_EVALUACION: "fas fa-clock",
    STATUS_NO: "fas fa-minus-circle",
    STATUS_SIN_RESPUESTA: "far fa-circle",
}

# Segment colours of the stacked bars (the same four states as the chips).
STATUS_COLORS = {
    STATUS_CON_ACCION: "#15803d",
    STATUS_EN_EVALUACION: "#2563eb",
    STATUS_NO: "#64748b",
    STATUS_SIN_RESPUESTA: "#cbd5e1",
}

ROLE_KEYS = {"coddi": "alert_followup.role.coddi", "client": "alert_followup.role.client"}


# --------------------------------------------------------------------------- text helpers


def role_label(role: Any) -> str:
    key = ROLE_KEYS.get(str(role or "").lower())
    return t(key) if key else ""


def fmt_date(day: Optional[date]) -> str:
    return day.strftime("%d/%m/%Y") if day else "-"


def fmt_day(day: Optional[date]) -> str:
    return day.strftime("%d/%m") if day else "-"


def local_text(value: Any, fmt: str = "%d/%m/%Y %H:%M") -> str:
    """An ISO instant (UTC) through the platform's display conversion (``format_local``); ``-`` when unreadable."""
    when = model.moment(value)
    if when is None:
        return "-"
    return format_local(pd.Timestamp(when.replace(tzinfo=None)), fmt)


def status_label(status: str) -> str:
    return t(f"alert_followup.status.{status}")


def class_label(classification: str) -> str:
    return t(f"alert_followup.class.{classification}")


def answer_label(answer: Optional[str]) -> str:
    return t(f"alert_followup.answer.{answer}") if answer else t("alert_followup.status.sin_respuesta")


# --------------------------------------------------------------------------- chips


def class_pill(classification: str) -> html.Span:
    """The unit status pill: Anormal / Alerta / Normal / Sin estado (UI v2 §2.A)."""
    classification = classification if classification in unit_status.UNIT_STATUSES else unit_status.NO_STATUS
    return html.Span(
        [html.Span(className="fu-pill__dot", **{"aria-hidden": "true"}), class_label(classification)],
        className=f"fu-pill fu-pill--{classification}",
    )


def source_chip(source: str) -> html.Span:
    """The chip that names where an alerta comes from (Alertas / Histórico de flota / Modelo predictivo)."""
    adapter = view.adapter(source)
    return html.Span([html.I(className=f"{adapter.icon} fu-sourcechip__icon", **{"aria-hidden": "true"}), t(adapter.name_key)],
                     className=f"fu-sourcechip fu-sourcechip--{adapter.key}")


def new_badge(count: int) -> Optional[html.Span]:
    """"3 nuevas" on a card / list row; nothing without novedades."""
    if count <= 0:
        return None
    return html.Span(t("alert_followup.new_one") if count == 1 else t("alert_followup.new_many", count=count), className="fu-newbadge")


def new_tag() -> html.Span:
    """The "Nueva" tag of one alerta / one detection."""
    return html.Span(t("alert_followup.new_tag"), className="fu-newtag")


def status_chip(status: str, *, small: bool = False) -> html.Span:
    return html.Span(
        [html.I(className=f"{STATUS_ICONS.get(status, STATUS_ICONS[STATUS_SIN_RESPUESTA])} fu-chip__icon", **{"aria-hidden": "true"}),
         status_label(status)],
        className=f"fu-chip fu-chip--{status}" + (" fu-chip--small" if small else ""),
    )


def answer_icon(answer: Optional[str]) -> html.I:
    status = {"si": STATUS_CON_ACCION, "en_evaluacion": STATUS_EN_EVALUACION, "no": STATUS_NO}.get(answer or "", STATUS_SIN_RESPUESTA)
    return html.I(className=f"{STATUS_ICONS[status]} fu-answer-icon fu-answer-icon--{status}", **{"aria-hidden": "true"})


def informed_tag(row: model.UnitRow, *, long: bool = False) -> html.Span:
    """"Informada" with an envelope when it was also e-mailed, else "No informada" (the long form carries the channels)."""
    if not row.informed:
        return html.Span([html.I(className="far fa-eye-slash fu-informed__icon", **{"aria-hidden": "true"}), t("alert_followup.not_informed")],
                         className="fu-informed fu-informed--no")
    channels: List[str] = []
    if row.emailed:
        channels.append(t("alert_followup.channel.email_on", date=fmt_day(row.last_email_date)))
    if row.platform:
        channels.append(t("alert_followup.channel.platform"))
    text = t("alert_followup.informed")
    if long and channels:
        text = f"{text} · " + " · ".join(channels)
    icon = "fas fa-envelope" if row.emailed else "fas fa-check"
    return html.Span([html.I(className=f"{icon} fu-informed__icon", **{"aria-hidden": "true"}), text], className="fu-informed fu-informed--yes")


def sent_by_text(emails: Sequence[str], platform: bool) -> str:
    """The "Enviada por" cell: "Correo 10/12 · Plataforma", "Plataforma", "Correo 10/12" or a dash."""
    parts: List[str] = []
    if emails:
        parts.append(t("alert_followup.channel.email_on", date=fmt_day(model.local_date(emails[-1]))))
    if platform:
        parts.append(t("alert_followup.channel.platform"))
    return " · ".join(parts) if parts else "-"


# --------------------------------------------------------------------------- navigation buttons


def nav_id(action: str, target: str = "") -> dict:
    """Pattern-matching id of every click target of the Revisión screens (ASCII, see ``src/utils/dash_ids``)."""
    return {"type": NAV_TYPE, "action": action, "target": id_text(target)}


def nav_button(action: str, target: str, children, *, class_name: str = "", disabled: bool = False,
               guard: bool = True, title: Optional[str] = None, selected: Optional[bool] = None, **extra) -> html.Button:
    attrs = dict(extra)
    if guard:
        attrs["data-fu-guard"] = "1"
    if selected is not None:
        attrs["aria-pressed"] = "true" if selected else "false"
    return html.Button(children, id=nav_id(action, target), n_clicks=0, type="button", className=class_name,
                       disabled=disabled, title=title, **attrs)


# --------------------------------------------------------------------------- KPI tiles


def kpi_tile(label: str, value: Any, caption: str = "", *, key: Optional[str] = None, selected: bool = False,
             extra: Any = None, tone: str = "", action: str = "kpi") -> Any:
    """A tile; with ``key`` it is a button (``action``: "kpi" filters the cards, a second click clears it; "scope-tile" picks
    the meeting list)."""
    body = [
        html.Span(label, className="fu-kpi__label"),
        html.Span(value, className="fu-kpi__value"),
        html.Span(caption, className="fu-kpi__caption") if caption else None,
        extra,
    ]
    body = [b for b in body if b is not None]
    classes = f"fu-kpi {('fu-kpi--' + tone) if tone else ''}".strip()
    if key is None:
        return html.Div(body, className=classes)
    classes += " fu-kpi--button" + (" fu-kpi--selected" if selected else "")
    return nav_button(action, key, body, class_name=classes, guard=False, selected=selected)


def progress_bar(done: int, total: int) -> html.Div:
    pct = round(100 * done / total) if total else 0
    return html.Div(
        html.Div(style={"width": f"{pct}%"}, className="fu-progress__fill"),
        className="fu-progress", role="progressbar",
        **{"aria-valuenow": str(pct), "aria-valuemin": "0", "aria-valuemax": "100"},
    )


def delta_badge(status: str, change: int, compare_label: str) -> html.Span:
    """"+2 vs 17/11": green when favourable (more Con acción, fewer No), blue for En evaluación, neutral otherwise."""
    if not change:
        return html.Span()
    tone = "neutral"
    if status == STATUS_CON_ACCION:
        tone = "good" if change > 0 else "bad"
    elif status == STATUS_EN_EVALUACION:
        tone = "info"
    arrow = "fa-arrow-up" if change > 0 else "fa-arrow-down"
    return html.Span([html.I(className=f"fas {arrow}", **{"aria-hidden": "true"}),
                      f" {change:+d} {t('alert_followup.delta_vs', date=compare_label)}"],
                     className=f"fu-delta fu-delta--{tone}")


# --------------------------------------------------------------------------- bars


def stacked_bar(parts: Sequence[tuple], total: Optional[int] = None) -> html.Div:
    """One horizontal bar split in segments: ``parts`` = ``(key, label, count)`` in order; empty segments are skipped."""
    total = total if total is not None else sum(count for _, _, count in parts)
    segments = []
    for key, label, count in parts:
        if count <= 0 or total <= 0:
            continue
        segments.append(html.Div(str(count), className=f"fu-stack__seg fu-stack__seg--{key}",
                                 style={"flex": f"{count} 1 0", "background": STATUS_COLORS.get(key, "#94a3b8")},
                                 title=f"{label}: {count}"))
    if not segments:
        segments = [html.Div("0", className="fu-stack__seg fu-stack__seg--empty", style={"flex": "1 1 0"})]
    return html.Div(segments, className="fu-stack", role="img",
                    **{"aria-label": ", ".join(f"{label}: {count}" for _, label, count in parts)})


def legend(keys: Iterable[str]) -> html.Div:
    return html.Div(
        [html.Span([html.Span(className="fu-legend__dot", style={"background": STATUS_COLORS[key]}), status_label(key)],
                   className="fu-legend__item") for key in keys],
        className="fu-legend",
    )


def hbar(label: str, count: int, total: int, color: str) -> html.Div:
    pct = round(100 * count / total) if total else 0
    return html.Div(
        [html.Span(label, className="fu-hbar__label"),
         html.Div(html.Div(style={"width": f"{pct}%", "background": color}, className="fu-hbar__fill"), className="fu-hbar__track"),
         html.Span(str(count), className="fu-hbar__count")],
        className="fu-hbar",
    )


def empty_state(text: str, icon: str = "far fa-folder-open") -> html.Div:
    return html.Div([html.I(className=icon, **{"aria-hidden": "true"}), html.P(text)], className="fu-empty")

"""Building blocks of the Análisis Histórico de Flota page (EMIN), following ui_notes_improved.md.

Presentation only. Every colour that depends on a unit's level comes from `shared/severity.py`
(one mapping wherever a level appears), every coloured element carries its word, and every
clickable thing is a real button or link. Nothing here computes a score: values arrive from the
published package and are only formatted.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional, Sequence
from zoneinfo import ZoneInfo

from dash import html

from dashboard.components.data_sources import AVAILABLE, UNAVAILABLE, DataSource, render_data_sources
from shared.severity import (
    CONDITION_LEVEL_STATUS_TIER,
    NEUTRAL_TIER,
    SEVERITY_TIERS,
    STATUS_TIERS,
    condition_level_tone,
)
from shared.risk_thresholds import from_condition_model
from src.i18n import t

# Source order and the label of each one in "Fuentes de Datos".
SOURCES = ("alerts", "events", "oil", "maintenance", "hourmeter")
# A source whose classification is missing from the loaded cut cannot add points, even when it has records.
SOURCE_LIMITATION = {"maintenance": "maintenance_classification"}
SCOPE = "emin-historical"
UNIT_BANNER_ID = "emin-history-unit-banner"


# ── Dates and ISO weeks ──────────────────────────────────────────────────────────────────────────
def day_label(value: Optional[str]) -> str:
    """dd-mm-yyyy for a day; mm/yyyy for the monthly records that carry only a month."""
    if not value:
        return "—"
    if len(value) == 7:
        year, month = value.split("-")
        return f"{month}/{year}"
    return date.fromisoformat(value).strftime("%d-%m-%Y")


def long_day(value: Optional[str]) -> str:
    """'25 Nov 2026'."""
    if not value:
        return "—"
    day = date.fromisoformat(value)
    months = t("emin_view.month_abbreviations").split(",")
    return f"{day.day} {months[day.month - 1]} {day.year}"


def iso_week(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def week_monday(week: str) -> date:
    year, number = week.split("-W")
    return date.fromisocalendar(int(year), int(number), 1)


def previous_week(week: str) -> str:
    return iso_week(week_monday(week) - timedelta(days=7))


def week_range(first: date, last: date) -> list[str]:
    """Every ISO week from the one holding `first` to the one holding `last`."""
    monday = first - timedelta(days=first.weekday())
    weeks = []
    while monday <= last:
        weeks.append(iso_week(monday))
        monday += timedelta(days=7)
    return weeks


def number(value, digits: int = 1) -> str:
    """One decimal; a missing value (null in the package) reads "No disponible", never 0."""
    return f"{value:.{digits}f}" if value is not None else t("emin_view.not_available")


def instant_label(value: Optional[str]) -> str:
    """A package instant (UTC or with an offset) as Santiago local time, 'dd-mm-yyyy HH:MM'."""
    if not value:
        return t("emin_view.not_available")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return t("emin_view.not_available")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(ZoneInfo("America/Santiago")).strftime("%d-%m-%Y %H:%M")


# ── Levels ───────────────────────────────────────────────────────────────────────────────────────
def level_label(level: Optional[str]) -> str:
    return t(f"emin_view.level_{level or 'none'}")


def level_chip(level: Optional[str], text: Optional[str] = None, *, class_name: str = "") -> html.Span:
    """The level as a chip: its tone and its word, so colour is never the only signal."""
    tone = condition_level_tone(level)
    return html.Span(
        text or level_label(level),
        className=f"eh-chip {class_name}".strip(),
        style={"background": tone["bg"], "color": tone["text"], "borderColor": tone["border"]},
        **{"data-level": level or "none"},
    )


def level_bands(model: dict) -> dict:
    """Puntos de Riesgo range of each level, from the published thresholds (never fixed in a view)."""
    limits = from_condition_model(model)
    alert_min, critical_min = limits.alert_min, limits.red_min
    return {"clear": (0, 0), "monitor": (1, alert_min - 1), "alert": (alert_min, critical_min - 1),
            "critical": (critical_min, None)}


def band_text(level: str, bands: dict) -> str:
    low, high = bands[level]
    if level == "clear":
        return t("emin_view.band_zero")
    if high is None:
        return t("emin_view.band_open", low=low)
    return t("emin_view.band_range", low=low, high=high)


def plural(count: int, one_key: str, many_key: str, **values) -> str:
    return t(one_key if count == 1 else many_key, count=count, **values)


def unit_link(unit: str) -> html.A:
    """A unit name that opens Historial por equipo with that unit selected (emin_history.js)."""
    return html.A(unit, href=f"#{UNIT_BANNER_ID}", className="fleet-unit-link", **{"data-emin-open-unit": unit})


# ── Cards ────────────────────────────────────────────────────────────────────────────────────────
def card(children, *, title: str, icon: str, subtitle: Optional[str] = None, aside=None,
         card_id: Optional[str] = None, class_name: str = "") -> html.Section:
    """A page card: icon + blue title, an optional subtitle, and an optional note on the right."""
    title_id = f"{card_id}-title" if card_id else None
    head = html.Div([
        html.Div([
            html.H3([html.I(className=f"{icon} me-2", **{"aria-hidden": "true"}), title],
                    className="eh-card__title", id=title_id),
            html.P(subtitle, className="eh-card__subtitle") if subtitle else None,
        ]),
        aside,
    ], className="eh-card__head")
    props = {"aria-labelledby": title_id} if title_id else {}
    return html.Section([head, *(children if isinstance(children, (list, tuple)) else [children])],
                        className=f"eh-card {class_name}".strip(), id=card_id, **props)


def meta_note(label: str, value: str, icon: str = "far fa-clock") -> html.Div:
    """Metadata shown beside a card title, not as a tile (ui_notes_improved.md §5)."""
    return html.Div([html.I(className=f"{icon} me-1", **{"aria-hidden": "true"}), f"{label} ",
                     html.Strong(value)], className="eh-meta")


def empty_note(text: Optional[str] = None) -> html.P:
    return html.P(text or t("emin_view.no_records"), className="eh-empty")


def disclosure(summary: str, children, *, open_: bool = False, class_name: str = "") -> html.Details:
    return html.Details([html.Summary(summary), html.Div(children, className="eh-disclosure__body")],
                        open=open_, className=f"eh-disclosure {class_name}".strip())


def expander(label_closed: str, label_open: str, key: str, *, expanded: bool = False,
             class_name: str = "") -> html.Button:
    """A real button that shows/hides every element marked `data-eh-expandable="<key>"` (emin_history.js)."""
    return html.Button(
        label_open if expanded else label_closed, type="button", className=f"eh-link-button {class_name}".strip(),
        **{"data-eh-expand": key, "data-label-closed": label_closed, "data-label-open": label_open,
           "aria-expanded": "true" if expanded else "false"},
    )


# ── KPI tiles and gauges ─────────────────────────────────────────────────────────────────────────
def kpi_tile(label: str, value, *, chip=None, gauge=None, caption=None, class_name: str = "") -> html.Div:
    """Equal-height tile: label (+ chip), value, optional gauge and caption (ui_notes_improved.md §3)."""
    return html.Div([
        html.Div([html.Div(label, className="eh-kpi__label"), chip], className="eh-kpi__head"),
        html.Div(value, className="eh-kpi__value"),
        gauge,
        html.Div(caption, className="eh-kpi__caption") if caption else None,
    ], className=f"eh-kpi h-100 {class_name}".strip())


def proportion_bar(count: int, total: int, level: Optional[str]) -> html.Div:
    tone = condition_level_tone(level)
    width = (count / total * 100) if total else 0
    return html.Div(html.Div(className="eh-bar__fill", style={"width": f"{width:.1f}%", "background": tone["fill"]}),
                    className="eh-bar", **{"aria-hidden": "true"})


def banded_gauge(value: Optional[float], scale_max: float, boundaries: Sequence[float],
                 tick_labels: Sequence[str], *, description: str) -> html.Div:
    """Gauge split in three severity bands. `boundaries` are the two inner edges (e.g. 10 and 28 on a
    0-40 scale); the marker sits at min(value, scale_max) / scale_max."""
    edges = [0, *boundaries, scale_max]
    tiers = ("bajo", "atencion", "alto")
    segments = [
        html.Div(className="eh-gauge__segment", style={
            "width": f"{(edges[index + 1] - edges[index]) / scale_max * 100:.2f}%",
            "background": SEVERITY_TIERS[tier]["border"]})
        for index, tier in enumerate(tiers)
    ]
    marker = (html.Div(className="eh-gauge__marker",
                       style={"left": f"{min(value, scale_max) / scale_max * 100:.2f}%"})
              if value is not None else None)
    ticks = html.Div([
        html.Span(label, style={"left": f"{position / scale_max * 100:.2f}%"})
        for label, position in zip(tick_labels, edges)
    ], className="eh-gauge__ticks", **{"aria-hidden": "true"})
    return html.Div([html.Div([*segments, marker], className="eh-gauge__track"), ticks],
                    className="eh-gauge", role="img", **{"aria-label": description})


def neutral_scale_gauge(value: Optional[float], scale_max: float, boundaries: Sequence[float],
                        tick_labels: Sequence[str], *, description: str) -> html.Div:
    """The same 0-``scale_max`` scale and tick labels as :func:`banded_gauge`, in one neutral colour: for a value on
    the same scale that is not itself a level (the weekly cumulative average). The marker sits at
    min(value, scale_max) / scale_max."""
    edges = [0, *boundaries, scale_max]
    marker = (html.Div(className="eh-gauge__marker",
                       style={"left": f"{min(max(value, 0), scale_max) / scale_max * 100:.2f}%"})
              if value is not None else None)
    ticks = html.Div([html.Span(label, style={"left": f"{position / scale_max * 100:.2f}%"})
                      for label, position in zip(tick_labels, edges)],
                     className="eh-gauge__ticks", **{"aria-hidden": "true"})
    return html.Div([html.Div([marker], className="eh-gauge__track eh-gauge__track--plain"), ticks],
                    className="eh-gauge", role="img", **{"aria-label": description})


def plain_gauge(value: Optional[float], scale_max: float, *, description: str) -> html.Div:
    """A single neutral-blue bar for a number that is not a severity (tiered=False)."""
    width = min(max(value or 0, 0), scale_max) / scale_max * 100
    return html.Div(html.Div(html.Div(className="eh-gauge__fill", style={"width": f"{width:.2f}%"}),
                             className="eh-gauge__track eh-gauge__track--plain"),
                    className="eh-gauge", role="img", **{"aria-label": description})


# ── Unit banner ──────────────────────────────────────────────────────────────────────────────────
def status_banner(unit: str, level: Optional[str], first_record: Optional[str], last_record: Optional[str],
                  banner_id: str, level_text: Optional[str] = None) -> html.Div:
    """One level value drives background, text and badge together (ui_notes_improved.md §4)."""
    tier = STATUS_TIERS[CONDITION_LEVEL_STATUS_TIER.get(level, "normal")]
    if level in (None, "clear"):
        badge = {"background": NEUTRAL_TIER["bg"], "color": NEUTRAL_TIER["text"]}
    else:
        badge = {"background": tier["badge_bg"], "color": tier["badge_text"]}
    coverage = (t("emin_view.unit_range", start=day_label(first_record), end=day_label(last_record))
                if first_record else t("emin_view.unit_no_range"))
    return html.Div([
        html.Div([
            html.Div(html.I(className="fas fa-truck", **{"aria-hidden": "true"}), className="eh-banner__icon"),
            html.Div([
                html.Div(t("emin_view.banner_eyebrow"), className="eh-banner__eyebrow"),
                html.H3(unit, className="eh-banner__unit"),
                html.Div(coverage, className="eh-banner__range"),
            ]),
        ], className="eh-banner__main"),
        html.Div([
            html.Div(t("emin_view.banner_level"), className="eh-banner__eyebrow"),
            html.Span(level_text or level_label(level), className="eh-banner__badge", style=badge,
                      **{"data-level": level or "none"}),
        ], className="eh-banner__level"),
    ], className="eh-banner", id=banner_id, tabIndex=-1,
        style={"background": tier["bg"], "color": tier["text"], "borderColor": tier["border"]},
        **{"data-status-tier": CONDITION_LEVEL_STATUS_TIER.get(level, "normal")})


# ── Fuentes de Datos pill and data notice ────────────────────────────────────────────────────────
def freshness_of(report: Optional[dict]) -> Optional[dict]:
    """``condition_model.source_freshness.sources`` as published (``{source: {last_record, age_days, old}}``), or
    None when the delivery does not carry it. Nothing here computes an age or an "old" flag."""
    model = (report or {}).get("condition_model") or {}
    sources = (model.get("source_freshness") or {}).get("sources")
    return sources if isinstance(sources, dict) else None


def data_source_rows(freshness: Optional[dict], limitations: Sequence[str],
                     source_dates: Optional[dict] = None) -> list[DataSource]:
    """One row per source from the published freshness: last record, age in days and, when the producer says the
    source is old, the "Antigua" chip. The flag is informative: it does not change the status or any score.

    Available when the source has a last record; a source with no record (all three values null) reads "Sin
    registro", and a source whose classification is missing is unavailable even with records. A delivery without
    ``source_freshness`` falls back to the plain per-source dates (``source_dates``), with no age and no flag; one
    with neither says the package does not publish it."""
    if freshness is None and source_dates is None:
        return [DataSource(source, t(f"emin_view.source_{source}"), UNAVAILABLE, reason=t("emin_view.source_not_published"),
                           last_record=t("emin_view.not_available")) for source in SOURCES]
    rows = []
    for source in SOURCES:
        entry = (freshness or {}).get(source) or {}
        raw = entry.get("last_record") if freshness is not None else (source_dates or {}).get(source)
        age, old = entry.get("age_days"), bool(entry.get("old"))
        limited = SOURCE_LIMITATION.get(source) in limitations
        if limited:
            status, reason = UNAVAILABLE, t("emin_view.source_limited")
        elif not raw:
            status, reason = UNAVAILABLE, t("emin_view.source_no_record")
        else:
            status, reason = AVAILABLE, (t("emin_view.source_old", days=age) if old and age is not None else None)
        rows.append(DataSource(source, t(f"emin_view.source_{source}"), status, reason=reason,
                               days_since_update=age,
                               last_record=day_label(raw) if raw else t("emin_view.source_no_record"),
                               flag=t("emin_view.source_old_flag") if old else None))
    return rows


# Source names of the "Vigencia y cobertura" line and the coverage items of ``online.unconfigured``.
VIGENCIA_ORDER = ("alerts", "maintenance", "events", "hourmeter", "oil")
UNCONFIGURED_NAMES = {"alert_coverage": "cobertura de alertas", "corrective": "correctivas", "downtime": "detenciones"}


def coverage_items(report: Optional[dict]) -> list[str]:
    """The Spanish names of ``online.unconfigured`` (an unknown key is shown as published)."""
    return [UNCONFIGURED_NAMES.get(key, str(key)) for key in ((report or {}).get("_online") or {}).get("unconfigured", [])]


def vigencia_block(report: dict) -> Optional[html.Div]:
    """"Vigencia y cobertura": each source with its last record, "· antigua" when the producer flags it, and the
    coverage limits (``online.unconfigured``). Shown next to the level and the "Semana parcial" chip. The data
    comes from the package; the dates are not recomputed."""
    freshness = freshness_of(report)
    items = coverage_items(report)
    complete = (report.get("cutoff") or {}).get("complete")
    parts = []
    if freshness is not None:
        entries = []
        for source in VIGENCIA_ORDER:
            entry = freshness.get(source) or {}
            text = (t("emin_view.vigencia_item", source=t(f"emin_view.vigencia_{source}"), day=day_label(entry["last_record"]))
                    if entry.get("last_record") else t("emin_view.vigencia_item_none", source=t(f"emin_view.vigencia_{source}")))
            entries.append(html.Span([text, t("emin_view.vigencia_old") if entry.get("old") else None],
                                     className="eh-vigencia__item" + (" eh-vigencia__item--old" if entry.get("old") else ""),
                                     **{"data-source": source}))
        parts.append(html.Div([html.Strong(t("emin_view.vigencia_label")), *entries], className="eh-vigencia__sources"))
    if items:
        parts.append(html.P(t("emin_view.coverage_limited", items=", ".join(items)), className="eh-vigencia__coverage"))
    if complete is False:
        parts.insert(0, partial_week_chip())
    if not parts:
        return None
    return html.Div(parts, className="eh-vigencia", role="note",
                    **{"aria-label": t("emin_view.vigencia_title")})


def package_details(bundle, report: Optional[dict]) -> html.Dl:
    """Run, contract, cut date, publication time, provenance version and history basis of the delivery actually
    opened ("Fuentes de Datos")."""
    cutoff = (report or {}).get("cutoff") or {}
    cut = day_label(cutoff.get("cutoff")) if cutoff.get("cutoff") else t("emin_view.not_available")
    evidence = (bundle.manifest.get("online") or {}).get("evidence_as_of")
    model = (report or {}).get("condition_model") or {}
    provenance = model.get("provenance") or {}
    version = model.get("provenance_version", provenance.get("provenance_version"))
    basis = provenance.get("history_basis")
    basis_text = (t("emin_view.history_basis_retrospective_occurrence_date")
                  if basis == "retrospective_occurrence_date" else (basis or t("emin_view.not_available")))
    rows = [
        ("package_run", bundle.run), ("package_contract", bundle.contract or t("emin_view.not_available")),
        ("package_cutoff", cut), ("package_published", instant_label(bundle.published_at)),
        ("package_evidence", instant_label(evidence)),
        ("package_provenance", str(version) if version is not None else t("emin_view.not_available")),
        ("package_history_basis", basis_text),
    ]
    return html.Dl([html.Div([html.Dt(t(f"emin_view.{key}")), html.Dd(value)], className="eh-package__row")
                    for key, value in rows], className="eh-package")


def sources_pill(report: Optional[dict], source_dates: Optional[dict], limitations: Sequence[str], package=None):
    """The "Fuentes de Datos" pill: the published source freshness of the delivery (``source_dates`` only when
    the delivery carries no freshness)."""
    return render_data_sources(data_source_rows(freshness_of(report), limitations, source_dates),
                               scope=SCOPE, footer=package)


def data_notice(tab: str, limitations: Sequence[str]):
    """Slim amber banner under the tabs; only when the loaded cut lacks the maintenance classification."""
    if "maintenance_classification" not in limitations:
        return None
    return html.Div([
        html.I(className="fas fa-exclamation-triangle", **{"aria-hidden": "true"}),
        html.Span([html.Strong(t("emin_view.notice_lead")), " ", t(f"emin_view.notice_{tab}")]),
    ], className="eh-notice", role="status")


def fallback_banner(cutoff_iso: Optional[str]):
    """Status banner under the tabs when the newest delivery could not be opened and the last compatible
    one is shown instead."""
    return html.Div([
        html.I(className="fas fa-info-circle", **{"aria-hidden": "true"}),
        html.Span(t("emin_view.fallback_banner", cutoff=day_label(cutoff_iso))),
    ], className="eh-notice eh-notice--fallback", role="status")


def partial_week_chip() -> html.Span:
    """"Semana parcial" next to the cut when the cut week is not complete."""
    return html.Span(t("emin_view.partial_week"), className="eh-chip eh-chip--partial", title=t("emin_view.partial_week_hint"))


def limitations_of(report: dict) -> Sequence[str]:
    """Coverage limitations of the cut. They come from the condition model's provenance; without a model the
    package does not say, so none are reported (a limitation is never inferred)."""
    model = report.get("condition_model") or {}
    return model.get("provenance", {}).get("coverage_limitations", [])

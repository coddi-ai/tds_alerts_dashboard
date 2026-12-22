"""
The two fleet-history e-mails of EMIN, built from :mod:`fleet_history` (data) and :mod:`fleet_scatter_html` (the chart).

    :func:`build_critical`    Monday "Problemas críticos": the critical units of the reference day
    :func:`build_evolution`   Thursday "Evolución": how the abnormal units moved between two days

Pure: a day (or a comparison) in, subject + HTML out, no I/O besides rendering. The numbers are the cumulative-scale ones of
the condition model (points, level and previous average per unit); nothing is reclassified here. Spanish whatever the machine's
language (EMIN's), through the translation catalogs (``fleet_mail.*``). Every value from the data is escaped by the
template's autoescape; the chart is HTML, not an image (see fleet_scatter_html).
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

import jinja2
from markupsafe import Markup, escape

from shared.risk_thresholds import RiskThresholds
from shared.severity import condition_level_tone
from src.i18n import forced_language, t
from src.mailing import config, fleet_history as fh
from src.mailing import fleet_scatter_html as chart
from src.mailing.report import ReportContent

TEMPLATE_DIR = Path(__file__).parent / "templates"
TEMPLATE = "fleet_history.html"
LEVELS = ("critical", "alert", "monitor", "clear")
MAX_LABELS = chart.MAX_LABELS
_SUPPORT_TOKEN = "SUPPORTADDRESSTOKEN"
ZONE_SWATCH = {"green": "monitor", "yellow": "alert", "red": "critical"}  # which level tints each zone

_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=jinja2.select_autoescape(["html"]),
    undefined=jinja2.StrictUndefined,
)


# ---------------------------------------------------------------------------------------------------
# Small pieces
# ---------------------------------------------------------------------------------------------------

def _units(count: int) -> str:
    return t("fleet_mail.units_one" if count == 1 else "fleet_mail.units_many", count=count)


def _plural_key(count: int, base: str) -> str:
    return f"{base}_one" if count == 1 else base


def _whole(value: float) -> str:
    return f"{value:g}"


def _level_name(level: str) -> str:
    return t(f"emin_view.level_{level}")


def _tone(level: Optional[str]) -> dict:
    return condition_level_tone(level)


def _chip(level: Optional[str], text: Optional[str] = None) -> dict:
    tone = _tone(level)
    return {"text": text or _level_name(level), "chip": {"bg": tone["bg"], "text": tone["text"], "border": tone["border"]}}


def _plain(text: str, bold: bool = False, nowrap: bool = False) -> dict:
    return {"text": text, "bold": bold, "nowrap": nowrap, "chip": None}


# The tone of each change label in the Evolución table: the level it is about, from the shared mapping.
CHANGE_TONE = {"new_critical": "critical", "still_critical": "critical", "left_critical": None,
               "went_up": "alert", "went_down": "monitor"}


def _points_pts(value: Optional[float], signed: bool = False) -> str:
    """Points with the "pts" unit, as in the Evolución table; "No disponible" stays as it is."""
    text = fh.format_points(value, signed=signed)
    return f"{text} pts" if text else t("fleet_mail.unavailable")


def _points(value: Optional[float], signed: bool = False) -> str:
    return fh.format_points(value, signed=signed) or t("fleet_mail.unavailable")


def _tiles(items: Sequence[tuple[str, int, Optional[str]]]) -> List[dict]:
    """``(label, value, level or None)`` as the four count tiles: white tiles, the number in large type and the label as text.
    A level tile carries a square in the level's colour from the shared mapping (Spec 3, change 3.5); the colour never carries
    the meaning alone, the level name is written beside it."""
    tiles = []
    for label, value, level in items:
        tiles.append({"label": label, "value": value, "swatch": _tone(level)["fill"] if level else None})
    return tiles


def _zone_legend(limits: RiskThresholds) -> List[dict]:
    names = {"green": t("fleet_mail.zone_green", high=_whole(limits.green_max)),
             "yellow": t("fleet_mail.zone_yellow", high=_whole(limits.red_min)),
             "red": t("fleet_mail.zone_red", low=_whole(limits.red_min))}
    items = []
    for zone in ("green", "yellow", "red"):
        tone = _tone(ZONE_SWATCH[zone])
        items.append({"mark": "", "text": names[zone],
                      "style": f"background-color:{tone['bg']};border:1px solid {tone['border']};"})
    return items


def _dot(color: str, text: str, hollow: bool = False) -> dict:
    style = (f"background-color:#ffffff;border:2px solid {chart.GRID_LINE};border-radius:8px;" if hollow
             else f"background-color:{color};border-radius:8px;")
    return {"mark": "", "text": text, "style": style}


def schedule_hour(kind: str, client: str = "emin") -> str:
    """The hour an e-mail leaves, from the same setting the scheduler uses (``critical`` / ``evolution``): the config
    store when ``MAILING_CONFIG_SOURCE=store``, else the constant."""
    from . import config_store

    found = config_store.fleet_schedule(client, kind)
    return (found or config.FLEET_HISTORY_SCHEDULES[kind])["time"]


def _footer(key: str, client_label: str, kind: str) -> Markup:
    text = str(escape(t(key, client=client_label, support=_SUPPORT_TOKEN, hour=schedule_hour(kind))))
    address = config.FLEET_HISTORY_SUPPORT_EMAIL
    link = f'<a href="mailto:{escape(address)}" style="color:#1d4ed8;text-decoration:underline;">{escape(address)}</a>'
    return Markup(text.replace(_SUPPORT_TOKEN, link))


def _evidence_text(day: fh.FleetDay) -> Optional[str]:
    return fh.format_instant(day.evidence_as_of)


def freshness_line(day: fh.FleetDay) -> Optional[str]:
    """"{Fuente} al {dd-mm-aaaa}" for each source the run publishes, "· antigua" when the producer flags it old. The ages
    and flags are the package's; nothing is computed. None when the run publishes no freshness."""
    parts = []
    for entry in fh.freshness_entries(day):
        name = entry["source"]
        label = t(f"emin_view.vigencia_{name}") if name in fh.FRESHNESS_ORDER else name.capitalize()
        text = (t("emin_view.vigencia_item", source=label, day=fh.format_day(entry["last_record"])) if entry["last_record"]
                else t("emin_view.vigencia_item_none", source=label))
        parts.append(text + (t("emin_view.vigencia_old") if entry["old"] else ""))
    return " · ".join(parts) or None


def _partial_label(day: fh.FleetDay) -> Optional[str]:
    """"Semana parcial" next to the Jornada date when the cut week is not complete (``cutoff.complete`` is false)."""
    return t("emin_view.partial_week") if day.complete is False else None


def _names(units: Sequence[str]) -> str:
    return ", ".join(units)


def _render(subject: str, context: dict) -> str:
    return _env.get_template(TEMPLATE).render(subject=subject, **context)


# ---------------------------------------------------------------------------------------------------
# Scatter of each mail
# ---------------------------------------------------------------------------------------------------

def critical_scatter(day: fh.FleetDay, alt: str = ""):
    """Critical units are red dots with their names (at most 15, the highest first); every other unit is grey."""
    red = _tone("critical")["fill"]
    grey = [chart.Marker(p.x, p.y) for p in day.plottable if not p.is_critical]
    filled = [chart.Marker(p.x, p.y, red, p.unit if index < MAX_LABELS else None)
              for index, p in enumerate(q for q in day.critical if q.plottable)]
    return chart.render_scatter(day.thresholds, x_title=t("fleet_mail.axis_x"), y_title=t("fleet_mail.axis_y"), alt=alt,
                                grey=grey, filled=filled)


def evolution_scatter(comparison: fh.Comparison, alt: str = ""):
    """Each abnormal unit is an arrow from its baseline position (hollow) to its reference position (filled, in its
    level colour); one that did not move is a dot only; every other unit is grey at its reference position."""
    reference = comparison.reference
    abnormal = comparison.abnormal_units
    grey = [chart.Marker(p.x, p.y) for p in reference.plottable if p.unit not in abnormal]
    arrows, hollow, filled = [], [], []
    ordered = sorted(comparison.changes, key=lambda c: (-abs(c.delta), c.unit))
    labelled = {c.unit for c in ordered[:MAX_LABELS]}
    for change in comparison.changes:
        after, before = change.after, change.before
        if not after.plottable:
            continue
        if change.moved and before.plottable:
            arrows.append(chart.Arrow(before.x, before.y, after.x, after.y))
            hollow.append(chart.Marker(before.x, before.y))
        filled.append(chart.Marker(after.x, after.y, _tone(after.level)["fill"], change.unit if change.unit in labelled else None))
    return chart.render_scatter(reference.thresholds, x_title=t("fleet_mail.axis_x"), y_title=t("fleet_mail.axis_y"), alt=alt,
                                grey=grey, arrows=arrows, hollow=hollow, filled=filled)


# ---------------------------------------------------------------------------------------------------
# Problemas críticos (Monday)
# ---------------------------------------------------------------------------------------------------

def build_critical(client: str, day: fh.FleetDay, button_url: Optional[str] = None) -> ReportContent:
    """Subject and HTML of the Monday mail for the reference ``day``."""
    with forced_language("es"):
        label = config.client_display_name(client)
        limits = day.thresholds
        critical = day.critical
        count = len(critical)
        day_text = fh.format_day(day.day)
        evidence = _evidence_text(day)
        zones = day.zone_counts()

        if count == 0:
            subject_key, headline_key = "critical.subject_none", "critical.headline_none"
        else:
            subject_key = "critical.subject_one" if count == 1 else "critical.subject"
            headline_key = "critical.headline_one" if count == 1 else "critical.headline"
        subject = t(f"fleet_mail.{subject_key}", client=label, count=count)
        counts = fh.level_counts(day)
        notes = []
        missing = len(day.without_evidence)
        if missing:
            notes.append(t(f"fleet_mail.{_plural_key(missing, 'critical.no_evidence')}", count=missing))
        no_history = len([p for p in day.scored if p.y is None])
        if no_history:
            notes.append(t(f"fleet_mail.{_plural_key(no_history, 'no_history')}", count=no_history))

        names = _names([p.unit for p in critical])
        alt = (t("fleet_mail.critical.alt", green=zones["green"], yellow=zones["yellow"], red=zones["red"], names=names)
               if count else t("fleet_mail.critical.alt_none", green=zones["green"], yellow=zones["yellow"], red=zones["red"]))
        legend = _zone_legend(limits) + [_dot(_tone("critical")["fill"], t("fleet_mail.critical.legend_critical")),
                                         _dot(chart.GREY, t("fleet_mail.critical.legend_others"))]
        rows = [[[_plain(p.unit, bold=True, nowrap=True)], [_chip(p.level)], [_plain(_points(p.x))], [_plain(_points(p.y))]]
                for p in critical]
        context = {
            "preview": t("fleet_mail.critical.preview", day=day_text),
            "header_label": t("fleet_mail.critical.header_label", client=label).upper(),
            "headline": t(f"fleet_mail.{headline_key}", count=count),
            "subtitle": (t("fleet_mail.critical.subtitle", day=day_text, evidence=evidence) if evidence
                         else t("fleet_mail.critical.subtitle_no_evidence", day=day_text)),
            "intro": (t("fleet_mail.critical.intro", threshold=_whole(limits.red_min)) if count
                      else t("fleet_mail.critical.intro_none", threshold=_whole(limits.red_min), day=day_text)),
            "counts_title": t("fleet_mail.section_fleet"),
            "counts": _tiles([(_level_name(level), counts[level], level) for level in LEVELS]),
            "notes": notes,
            "chart_notes": [],
            "position_title": t("fleet_mail.section_position"),
            "chart": critical_scatter(day, alt),
            "legend": legend,
            "caption": t("fleet_mail.critical.caption", green=_whole(limits.green_max), red=_whole(limits.red_min)),
            "table_title": t("fleet_mail.section_critical"),
            "columns": [t(f"fleet_mail.critical.col_{c}") for c in ("unit", "level", "points", "average")],
            "rows": rows,
            "empty_table": t("fleet_mail.critical.empty_table"),
            "button_url": button_url,
            "button_label": t("fleet_mail.button"),
            "footer": _footer("fleet_mail.critical.footer", label, "critical"),
            "partial": _partial_label(day),
            "freshness": freshness_line(day),
            "freshness_label": t("emin_view.vigencia_label").rstrip(":"),
        }
    html = _render(subject, context)
    meta = {"report": "fleet_critical", "client": config.normalize_client(client), "day": day.day, "run": day.run,
            "evidence_as_of": day.evidence_as_of, "published_at": day.published_at, "critical": count,
            "without_evidence": missing}
    return ReportContent(subject=subject, html=html, meta=meta)


# ---------------------------------------------------------------------------------------------------
# Evolución (Thursday)
# ---------------------------------------------------------------------------------------------------

def build_evolution(client: str, comparison: fh.Comparison, button_url: Optional[str] = None) -> ReportContent:
    """Subject and HTML of the Thursday mail: ``comparison.baseline`` against ``comparison.reference``."""
    base, ref = comparison.baseline, comparison.reference
    with forced_language("es"):
        label = config.client_display_name(client)
        limits = ref.thresholds
        before, after = len(base.critical), len(ref.critical)
        baseline_text, reference_text = fh.format_day(base.day), fh.format_day(ref.day)
        evidence = _evidence_text(ref)
        zones = ref.zone_counts()
        changes = comparison.changes
        subject = t("fleet_mail.evolution.subject", client=label, before=before, after=after)

        missing = len(comparison.without_evidence)
        notes = []
        if missing:
            notes.append(t(f"fleet_mail.{_plural_key(missing, 'evolution.no_evidence')}", count=missing))
        names = _names([c.unit for c in changes])
        alt = (t("fleet_mail.evolution.alt", green=zones["green"], yellow=zones["yellow"], red=zones["red"], names=names)
               if changes else t("fleet_mail.evolution.alt_none", green=zones["green"], yellow=zones["yellow"], red=zones["red"]))
        previous = comparison.previous_position_available
        chart_notes = [] if previous else [t("fleet_mail.evolution.no_previous_position")]
        movement = ([_dot("#ffffff", t("fleet_mail.evolution.legend_before"), hollow=True),
                     {"mark": "→", "text": t("fleet_mail.evolution.legend_arrow"), "style": f"color:{chart.GRID_LINE};font-weight:bold;"}]
                    if previous else [])
        legend = _zone_legend(limits) + movement + [
            {"mark": "", "text": t("fleet_mail.evolution.legend_after"), "style": "border:0;"},
            *[_dot(_tone(level)["fill"], _level_name(level)) for level in ("critical", "alert", "monitor")],
            _dot(chart.GREY, t("fleet_mail.evolution.legend_unchanged")),
        ]
        short = lambda text: text[:5]  # dd-mm
        rows = []
        for change in changes:
            rows.append([
                [_plain(change.unit, bold=True, nowrap=True)],
                [_chip(change.before.level), _plain(_points_pts(change.before.x))],
                [_chip(change.after.level), _plain(_points_pts(change.after.x))],
                [_chip(CHANGE_TONE.get(change.label), t(f"fleet_mail.change.{change.label}")),
                 _plain(_points_pts(change.delta, signed=True))],
            ])
        context = {
            "preview": t("fleet_mail.evolution.preview", baseline=baseline_text, reference=reference_text),
            "header_label": t("fleet_mail.evolution.header_label", client=label).upper(),
            "headline": (t("fleet_mail.evolution.headline", before=before, after=after) if changes
                         else t("fleet_mail.evolution.headline_none")),
            "subtitle": (t("fleet_mail.evolution.subtitle", baseline=baseline_text, reference=reference_text, evidence=evidence)
                         if evidence else t("fleet_mail.evolution.subtitle_no_evidence", baseline=baseline_text, reference=reference_text)),
            "intro": t("fleet_mail.evolution.intro"),
            "counts_title": "",
            "counts": _tiles([(t("fleet_mail.evolution.count_still"), comparison.still_critical, None),
                              (t("fleet_mail.evolution.count_new"), comparison.new_critical, None),
                              (t("fleet_mail.evolution.count_left"), comparison.left_critical, None),
                              (t("fleet_mail.evolution.count_other"), comparison.other_changes, None)]),
            "notes": notes,
            "chart_notes": chart_notes,
            "position_title": t("fleet_mail.section_movement"),
            "chart": evolution_scatter(comparison, alt),
            "legend": legend,
            "caption": (t("fleet_mail.evolution.caption", baseline=baseline_text, reference=reference_text) if previous
                        else t("fleet_mail.evolution.caption_no_previous", reference=reference_text)),
            "table_title": t("fleet_mail.section_changes"),
            "columns": [t("fleet_mail.evolution.col_unit"), short(baseline_text), short(reference_text),
                        t("fleet_mail.evolution.col_change")],
            "rows": rows,
            "empty_table": t("fleet_mail.evolution.empty_table"),
            "button_url": button_url,
            "button_label": t("fleet_mail.button"),
            "footer": _footer("fleet_mail.evolution.footer", label, "evolution"),
            "partial": _partial_label(ref),
            "freshness": freshness_line(ref),
            "freshness_label": t("emin_view.vigencia_label").rstrip(":"),
        }
    html = _render(subject, context)
    meta = {"report": "fleet_evolution", "client": config.normalize_client(client), "day": ref.day, "baseline_day": base.day,
            "run": ref.run, "baseline_run": base.run, "evidence_as_of": ref.evidence_as_of, "published_at": ref.published_at, "critical": after,
            "without_evidence": missing, "changes": len(changes)}
    return ReportContent(subject=subject, html=html, meta=meta)

"""Monitor de Aceite > Panel de Frecuencia: building the data and drawing it.

The rules (what is due, what is "Sin muestra", the order of units and components) live in
`src/data/sampling_frequency.py`; this module turns the filters into a plain, JSON-safe structure (kept
client-side in a store) and that structure into the KPI tiles, the "Criterios de Criticidad" card and
the unit list.

The unit is the primary row; its components are the detail, one click away. Every unit is its own
`<tbody>` holding the unit row and a hidden detail row. Opening and closing a detail is done in the
browser (assets/oil_expandable_rows.js, on real `<button aria-expanded>`s), so the button keeps the
keyboard focus and no server round trip is spent on it.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd
from dash import html
import dash_bootstrap_components as dbc

from config.settings import get_settings
from dashboard.components.labels import display_component_name
from dashboard.components.oil_table import (
    PAGE_SIZE,
    DESC,
    new_revision,
    page_slice,
    pager,
    sortable_th,
)
from dashboard.components.oil_ui import NEUTRAL, kpi_tile, severity_chip
from shared.severity import SEVERITY_TIERS
from src.data import sampling_frequency as sf
from src.data.hourmeter_reader import HoursData, load_hours
from src.data.loaders import load_oil_classified
from src.i18n import t
from src.utils.dash_ids import id_text
from src.utils.logger import get_logger

logger = get_logger(__name__)

TABLE = "freq"
UNITS_ID = "freq-table-container"      # the element holding the unit list (the expand/collapse-all button targets it)
_DISPLAY_TIMEZONE = "America/Santiago"

# Natural direction of the first click on each header. "late" ascending = most overdue first.
FIRST_DIRS = {"unit_id": "asc", "status": "asc", "pending": DESC, "late": "asc", "latest": DESC}

# The word each state shows (chip and filter).
_STATUS_LABEL = {
    sf.SOLICITAR: "frequency.estado_solicitar_muestra",
    sf.PROXIMA: "frequency.estado_proxima_a_vencer",
    sf.AL_DIA: "frequency.estado_al_dia",
    sf.SIN_MUESTRA: "frequency.estado_sin_muestra",
    sf.SIN_HOROMETRO: "frequency.estado_sin_horometro",
}
_TIER_BY_STATUS = sf.SEVERITY_BY_STATUS      # Sin muestra / Sin horómetro have none: they are the neutral tone
MISSING = "—"
APPROX = "≈"


def status_text(status: str) -> str:
    return t(_STATUS_LABEL[status])


def group_label(days: int) -> str:
    return t("frequency.cada_n_dias", days=days)


def group_short_label(days: int) -> str:
    return t("frequency.n_dias", days=days)


def group_hours_label(hours) -> str:
    """"Cada 250 h" / "Cada 1000 h": the group's interval in hours. An interval is a configured round number,
    written as the spec writes it (no thousands separator); the hours measured do carry one (`1.234 h`)."""
    return t("frequency.cada_n_horas", hours=int(hours))


def hours_short_label(hours) -> str:
    """"250 h": the criticality column of a row in Horas mode (its resolved interval)."""
    return t("frequency.n_horas", hours=int(hours))


def component_label(name) -> str:
    return display_component_name(name)


def next_mode(pressed: Optional[str], current: Optional[str], available: bool) -> str:
    """The mode after the toggle or the client changed. `pressed` is the id of the button that was pressed (None:
    the client changed or the page opened). "Horas" is only ever chosen when the client has hours; a client
    change keeps Horas if the new client can show it, and otherwise goes back to Días."""
    if pressed == "freq-mode-days":
        return sf.DAYS
    if pressed == "freq-mode-hours":
        return sf.HOURS if available else sf.DAYS
    return sf.HOURS if current == sf.HOURS and available else sf.DAYS


def is_hours(data: Optional[dict]) -> bool:
    """Whether a payload (or the unit / row of one) was measured in hours."""
    return bool(data) and data.get("mode") == sf.HOURS


# ---------------------------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------------------------

def _iso(value) -> Optional[str]:
    return None if pd.isna(value) else pd.Timestamp(value).strftime("%Y-%m-%d")


def _number(value) -> Optional[float]:
    return None if value is None or pd.isna(value) else float(value)


def _label(value) -> Optional[str]:
    return None if value is None or pd.isna(value) else str(value)


def serialize_rows(rows: pd.DataFrame) -> List[dict]:
    """Component rows as JSON-safe records (dates as ISO text, missing values as None).

    A record carries both families of figures (Días and Horas, see `sampling_frequency`); `status` and
    `interval_pct` are the ones of the basis the rows were built for."""
    records = []
    for r in rows.itertuples(index=False):
        records.append({
            "unit_id": r.unit_id, "machine": r.machine, "site": None if pd.isna(r.site) else r.site,
            "component": r.component, "component_normalized": r.component_normalized,
            "group": r.group, "group_days": int(r.group_days),
            "last_sample": _iso(r.last_sample),
            "days_since": None if pd.isna(r.days_since) else int(r.days_since),
            "interval_pct": None if pd.isna(r.interval_pct) else float(r.interval_pct),
            "due_date": _iso(r.due_date),
            "days_to_due": None if pd.isna(r.days_to_due) else int(r.days_to_due),
            "avg_hist": None if pd.isna(r.avg_hist) else float(r.avg_hist),
            "status": r.status,
            "group_hours": _number(r.group_hours), "hours_since": _number(r.hours_since),
            "hours_to_due": _number(r.hours_to_due), "hourmeter_limit": _number(r.hourmeter_limit),
            "avg_hours": _number(r.avg_hours), "hourmeter_now": _number(r.hourmeter_now),
            "hours_quality": _label(r.hours_quality), "hours_source": _label(r.hours_source),
            "meter_as_of": _iso(r.meter_as_of) if not pd.isna(r.meter_as_of) else None,
        })
    return records


def _message(key: str, as_of: Optional[str] = None, **extra) -> dict:
    return {"rev": new_revision(), "message": key, "as_of": as_of, "rows": [], "units": [], **extra}


def _local_text(moment: Optional[datetime]) -> Optional[str]:
    """`2026-11-30 18:58`: a UTC moment as the plant's local date and time."""
    if moment is None:
        return None
    return pd.Timestamp(moment).tz_convert(_DISPLAY_TIMEZONE).strftime("%Y-%m-%d %H:%M")


def hours_overview(client, config: Optional[sf.FrequencyConfig] = None, hours: Optional[HoursData] = None) -> dict:
    """What the page says about the client's hours (JSON-safe): whether the Horas mode can be offered, and
    the facts the freshness line, the stale notice, the estimate note and the "Horómetro" chip print.

    `available`: the pipeline's file exists, at least one component has `hoursSince`, and every group has
    its interval in hours. Without the file nothing else is filled and the panel stays in Días."""
    hours = load_hours(client) if hours is None else hours
    try:
        config = config or sf.load_config()
    except sf.FrequencyConfigError:
        config = None
    overview = {
        "available": False, "client": (client or "").lower(), "meter_as_of": None, "processed_at": None,
        "manufacturers": [], "stale": False, "stale_hours": sf.DEFAULT_STALE_HOURS, "meter_stale_days": None,
    }
    if hours is None or config is None:
        return overview
    return {
        **overview,
        "available": bool(hours.has_hours and config.has_hours),
        "stale_hours": config.stale_hours,
        "meter_as_of": hours.meter_as_of.isoformat() if hours.meter_as_of else None,
        "processed_at": _local_text(hours.processed_at),
        "manufacturers": list(hours.manufacturers),
        "stale": hours.is_stale(config.stale_hours),
        "meter_stale_days": hours.meter_stale_days,
    }


def build_frequency_data(client, site=None, fleet=None, component=None, group=None, status=None, today=None,
                         mode: str = sf.DAYS, keep_view: bool = False) -> dict:
    """What the panel shows for these filters.

    `rows` are the matching components (in the order a unit's detail lists them) and `units` one summary
    per unit of those components, in the default order; every unit figure is computed over the matching
    components only. With no Flota selected nothing is displayed (as in Visión de Flota). `message` is
    the i18n key of an empty-state text; `as_of` is the client's latest reportDate.

    `mode` is the basis the figures are measured in (`days` or `hours`); a client whose hours are not
    available is shown in days whatever is asked, and the payload says which one it is (`mode`). `hours`
    is `hours_overview`. `keep_view` tells the view controller that only the mode changed, so the page the
    user is on is kept.
    """
    if not client:
        return _message("fleet_overview.select_client")
    if not get_settings().get_classified_reports_path(client.lower()).exists():
        return _message("lab_compliance_callbacks.sin_datos_disponibles")
    try:
        classified = load_oil_classified(client)
        as_of = _iso(sf.data_as_of(classified))
        config = sf.load_config()
        hours = load_hours(client)
        overview = hours_overview(client, config, hours)
        basis = mode if mode == sf.HOURS and overview["available"] else sf.DAYS
        if not fleet:
            return _message("frequency.seleccione_una_flota", as_of, mode=basis, hours=overview)
        today = today or sf.local_today()
        all_rows = sf.build_frequency_rows(
            classified, config, today, client=client, hours=hours.frame if hours is not None else None, basis=basis)
        rows = sf.sort_rows(sf.filter_rows(all_rows, site, fleet, component, group, status))
        units = sf.summarize_units(rows, basis)
        # A criticality group none of the client's components belongs to is not shown (ENEX has no 60-day group).
        # "Assigned" is judged over all the client's components, not the filtered ones, so a filter never hides a group.
        assigned = set(all_rows["group"].dropna())
        summaries = [s for s in sf.group_summaries(rows, config, basis) if s.group.key in assigned or not assigned]
        return {
            "rev": new_revision(), "message": None if len(rows) else "frequency.sin_filas", "as_of": as_of,
            "mode": basis, "hours": overview, "keep_view": bool(keep_view), "today": today.isoformat(),
            "rows": serialize_rows(rows), "units": units, "counts": sf.status_counts(rows, basis),
            "total": int(len(rows)),
            "n_units": len(units), "pending_units": sum(1 for unit in units if unit["solicitar"]),
            "groups": [
                {"key": s.group.key, "days": s.group.days, "hours": s.group.hours, "total": s.total,
                 "overdue": s.overdue, "components": s.components, "avg": s.avg_between_samples}
                for s in summaries
            ],
        }
    except sf.FrequencyConfigError as exc:
        logger.error("Sampling frequency configuration: %s", exc)
        return {**_message("frequency.error_de_configuracion"), "detail": str(exc)}
    except Exception:
        logger.exception("Frequency panel error")
        return _message("frequency.error_al_cargar")


def filter_options(client, site=None, fleet=None) -> Dict[str, list]:
    """Dropdown options (sites, fleets, components) for the cascade of filters."""
    empty = {"sites": [], "fleets": [], "components": []}
    if not client or not get_settings().get_classified_reports_path(client.lower()).exists():
        return empty
    try:
        df = load_oil_classified(client)
        sites = sorted(df["site"].dropna().unique().tolist()) if "site" in df.columns else []
        scoped = df[df["site"] == site] if site and "site" in df.columns else df
        fleets = sorted(scoped["machineName"].dropna().unique().tolist())
        components: List[str] = []
        if fleet:
            hours = load_hours(client)
            rows = sf.build_frequency_rows(df, sf.load_config(), client=client,
                                           hours=hours.frame if hours is not None else None)
            rows = sf.filter_rows(rows, site, fleet)
            components = sorted({str(c) for c in rows["component"]}, key=str.casefold) if not rows.empty else []
        return {"sites": sites, "fleets": fleets, "components": components}
    except Exception:
        logger.exception("Frequency filter options error")
        return empty


# ---------------------------------------------------------------------------------------------
# KPI tiles and the criticality card
# ---------------------------------------------------------------------------------------------

def _share(count: int, total: int) -> float:
    return count * 100.0 / total if total else 0.0


def render_kpis(data: dict) -> dbc.Row:
    """Four tiles: units with pending samples (counts units), then three component counts.

    The components' denominator is the components that can be evaluated (with a sample and, in Horas,
    with hours), so the three tiles add up to it. "Sin muestra" / "Sin horómetro" components stay in the
    unit's detail but no tile counts them."""
    counts = data.get("counts", {})
    components = sum(counts.get(status, 0) for status in (sf.SOLICITAR, sf.PROXIMA, sf.AL_DIA))
    units = data.get("n_units", 0)
    caption_units = t("frequency.de_n_unidades", total=units)
    caption_components = t("frequency.de_n_componentes", total=components)
    # (label, count, total, caption, chip, severity tier, icon)
    tiles = [
        ("frequency.kpi_unidades_con_pendientes", data.get("pending_units", 0), units, caption_units,
         "frequency.chip_solicitar_muestra", "alto", "fa-truck"),
        ("frequency.kpi_componentes_vencidos", counts.get(sf.SOLICITAR, 0), components, caption_components,
         "frequency.chip_solicitar_muestra", "alto", "fa-bell"),
        ("frequency.kpi_proximos_a_vencer", counts.get(sf.PROXIMA, 0), components, caption_components,
         "frequency.chip_atencion", "atencion", "fa-hourglass-half"),
        ("frequency.kpi_al_dia", counts.get(sf.AL_DIA, 0), components, caption_components,
         "frequency.chip_sin_accion", "bajo", "fa-check-circle"),
    ]
    cols = [
        dbc.Col(
            kpi_tile(t(label), str(int(count)), icon=icon, tier=tier, chip=t(chip),
                     gauge_pct=_share(int(count), total), caption=caption),
            xs=12, sm=6, lg=True, className="mb-3",
        )
        for label, count, total, caption, chip, tier, icon in tiles
    ]
    return dbc.Row(cols, className="g-3 oil-kpis--aligned")      # a two-line label must not push its number down


def render_criteria_card(data: dict) -> dbc.Card:
    """"Criterios de Criticidad": one block per group, over the filtered rows. It is the reference for
    reading every status, so it stays above the list."""
    blocks = []
    groups = data.get("groups", [])
    hours = is_hours(data)
    width = max(1, 12 // max(1, len(groups)))
    for g in groups:
        title = group_hours_label(g["hours"]) if hours else group_label(g["days"])
        average = sf.format_hours(g["avg"]) if hours else sf.format_days(g["avg"])
        blocks.append(dbc.Col(
            html.Div([
                html.Div(title, className="oil-group-card__title"),
                html.Div(", ".join(component_label(c) for c in g["components"]) or MISSING,
                         className="oil-group-card__components"),
                html.Div([
                    html.Span(t("frequency.x_de_n_vencidas", vencidas=g["overdue"], total=g["total"]),
                              className="oil-group-card__figure"),
                    html.Span(t("frequency.promedio_historico_n", dias=average),
                              className="oil-group-card__figure"),
                ], className="oil-group-card__stats"),
            ], className="oil-group-card"),
            md=width, className="mb-2",
        ))
    return dbc.Card(dbc.CardBody([
        html.H5(t("frequency.criterios_de_criticidad"), className="fw-bold mb-2"),
        dbc.Row(blocks, className="g-2"),
        html.P(t("frequency.criterios_nota"), className="oil-footnote mb-0"),
    ]), className="shadow-sm mb-4")


# ---------------------------------------------------------------------------------------------
# Unit list
# ---------------------------------------------------------------------------------------------

def _percent_text(pct: float) -> str:
    return "999+ %" if pct > 999 else f"{int(pct)} %"    # whole percent, rounded down: 79.9 % is still "79 %"


def vencimiento_text(days_to_due: Optional[int]) -> str:
    if days_to_due is None:
        return MISSING
    if days_to_due > 0:
        return t("frequency.vence_en", dias=days_to_due)
    if days_to_due == 0:
        return t("frequency.vence_hoy")
    return t("frequency.vencida_hace", dias=-days_to_due)


def vencimiento_hours_text(hours_to_due: Optional[float]) -> str:
    """"Vence en N h" / "Vencida hace N h" (whole hours); "Vence ahora" once it is at its limit."""
    if hours_to_due is None:
        return MISSING
    whole = sf.hours_to_whole(hours_to_due)
    if whole > 0:
        return t("frequency.vence_en_horas", horas=sf.format_number(whole))
    if whole == 0:
        return t("frequency.vence_ahora")
    return t("frequency.vencida_hace_horas", horas=sf.format_number(-whole))


def _dash() -> html.Span:
    return html.Span(MISSING, className="text-muted", role="img", **{"aria-label": t("frequency.sin_dato")})


def _approx(text, estimate: bool) -> str:
    """"≈ 353 h": a figure that is an estimate says so."""
    return f"{APPROX} {text}" if estimate else text


def _bar(pct: float, status: str, estimate: bool = False) -> html.Div:
    tier = SEVERITY_TIERS[_TIER_BY_STATUS[status]]
    return html.Div([
        html.Div(html.Div(className="oil-bar__fill", style={"width": f"{min(100.0, pct):.1f}%", "background": tier["fill"]}),
                 className="oil-bar", role="progressbar",
                 **{"aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": f"{min(100.0, pct):.0f}",
                    "aria-label": t("frequency.col_intervalo_consumido")}),
        html.Span(_approx(_percent_text(pct), estimate), className="oil-bar__pct"),
    ], className="oil-bar-cell")


def _status_chip(status: str) -> html.Span:
    return severity_chip(_TIER_BY_STATUS.get(status), status_text(status))


# The stacked bar of a unit: vencidos, próximos, al día, sin muestra (the key of each count in a unit summary);
# in Horas also the components with no hour meter.
_STACK = ((sf.SOLICITAR, "solicitar"), (sf.PROXIMA, "proxima"), (sf.AL_DIA, "al_dia"), (sf.SIN_MUESTRA, "sin_muestra"),
          (sf.SIN_HOROMETRO, "sin_horometro"))


def _stack(unit: dict) -> html.Div:
    """Components of the unit split by status. The same split is spelled out for assistive technology
    and as a tooltip: the colors are never the only signal."""
    total = unit["total"]
    segments = []
    for status, key in _STACK:
        count = unit.get(key, 0)
        if not count:
            continue
        tier = _TIER_BY_STATUS.get(status)
        fill = SEVERITY_TIERS[tier]["fill"] if tier else NEUTRAL["fill"]
        segments.append(html.Span(className="oil-stack__segment",
                                  style={"width": f"{count * 100.0 / total:.2f}%", "background": fill}))
    if "sin_horometro" in unit:
        label = t("frequency.barra_de_estados_horas", vencidos=unit["solicitar"], proximos=unit["proxima"],
                  al_dia=unit["al_dia"], sin_muestra=unit["sin_muestra"], sin_horometro=unit["sin_horometro"])
    else:
        label = t("frequency.barra_de_estados", vencidos=unit["solicitar"], proximos=unit["proxima"],
                  al_dia=unit["al_dia"], sin_muestra=unit["sin_muestra"])
    return html.Div(segments, className="oil-stack", role="img", title=label, **{"aria-label": label})


def late_text(unit: dict) -> Optional[str]:
    """"Más Atrasado": "<Componente> · vencida hace N d" / "· vence en N d" / "· vence hoy"; in Horas the same
    in hours ("· vencida hace N h"), with a "≈" when the component's hours are an estimate."""
    if unit["late_component"] is None:
        return None
    name = component_label(unit["late_component"])
    if "late_hours_to_due" in unit:
        hours = unit["late_hours_to_due"]
        estimate = bool(unit.get("late_estimate"))
        if hours < 0:
            return t("frequency.mas_atrasado_vencida_horas", componente=name,
                     horas=_approx(sf.format_number(-hours), estimate))
        if hours == 0:
            return t("frequency.mas_atrasado_vence_ahora", componente=name)
        return t("frequency.mas_atrasado_vence_en_horas", componente=name,
                 horas=_approx(sf.format_number(hours), estimate))
    days = unit["late_days_to_due"]
    if days < 0:
        return t("frequency.mas_atrasado_vencida", componente=name, dias=-days)
    if days == 0:
        return t("frequency.mas_atrasado_vence_hoy", componente=name)
    return t("frequency.mas_atrasado_vence_en", componente=name, dias=days)


def _detail_id(unit_id: str) -> str:
    return "freq-detail-" + hashlib.md5(str(unit_id).encode("utf-8")).hexdigest()[:12]


def _last_sample_cell(row: dict) -> html.Td:
    """The date opens that component's last report; the unit and component come from the button's own id,
    never from the position of the row."""
    if row["status"] == sf.SIN_MUESTRA:
        return html.Td(_dash(), className="oil-col-center")
    return html.Td(html.Button(
        row["last_sample"],
        id={"type": f"{TABLE}-open", "unit": id_text(row["unit_id"]), "component": id_text(row["component"])},
        className="oil-link-btn", type="button", n_clicks=0,
        title=t("frequency.abrir_reporte", unidad=row["unit_id"], componente=component_label(row["component"]))),
        className="oil-col-center")


def _component_cells(row: dict) -> list:
    """The cells of one component of a unit's detail (Días)."""
    missing = row["status"] == sf.SIN_MUESTRA
    return [
        html.Th(component_label(row["component"]), scope="row", className="oil-col-left"),
        html.Td(group_short_label(row["group_days"]), className="oil-col-center"),
        _last_sample_cell(row),
        html.Td(_dash() if missing else str(row["days_since"]), className="oil-col-center"),
        html.Td(_dash() if missing else _bar(row["interval_pct"], row["status"]), className="oil-col-center"),
        html.Td(_dash() if missing else row["due_date"], className="oil-col-center"),
        html.Td(_dash() if missing else vencimiento_text(row["days_to_due"]), className="oil-col-center"),
        html.Td(_dash() if row["avg_hist"] is None else sf.format_days(row["avg_hist"]), className="oil-col-center"),
        html.Td(_status_chip(row["status"]), className="oil-col-center"),
    ]


def _hours_cell(row: dict) -> html.Div:
    """"Horas": the hours operated since the last sample, with the calendar days below ("31 d"; " · informe" when
    the figure comes from the oil report)."""
    informe = row["hours_source"] == sf.SOURCE_OIL_REPORT
    days = sf.format_days(row["days_since"]) + (t("frequency.sufijo_informe") if informe else "")
    estimate = sf.is_estimate(row["hours_quality"], row["hours_source"])
    return html.Div([html.Div(_approx(sf.format_hours(row["hours_since"]), estimate)),
                     html.Div(days, className="oil-subline")])


def _component_cells_hours(row: dict) -> list:
    """The cells of one component of a unit's detail (Horas). A component with a sample but no hours says
    "Sin horómetro" and shows a dash in the hour columns; it does not fall back to days."""
    no_sample = row["status"] == sf.SIN_MUESTRA
    no_hours = no_sample or row["status"] == sf.SIN_HOROMETRO
    estimate = sf.is_estimate(row["hours_quality"], row["hours_source"])
    return [
        html.Th(component_label(row["component"]), scope="row", className="oil-col-left"),
        html.Td(hours_short_label(row["group_hours"]), className="oil-col-center"),
        _last_sample_cell(row),
        html.Td(_dash() if no_hours else _hours_cell(row), className="oil-col-center"),
        html.Td(_dash() if no_hours else _bar(row["interval_pct"], row["status"], estimate), className="oil-col-center"),
        html.Td(_dash() if no_hours or row["hourmeter_limit"] is None
                else _approx(sf.format_hours(row["hourmeter_limit"]), estimate), className="oil-col-center"),
        html.Td(_dash() if no_hours else _approx(vencimiento_hours_text(row["hours_to_due"]), estimate),
                className="oil-col-center"),
        html.Td(_dash() if row["avg_hours"] is None else sf.format_hours(row["avg_hours"]), className="oil-col-center"),
        html.Td(_status_chip(row["status"]), className="oil-col-center"),
    ]


def _detail_table(unit_id: str, components: List[dict], hours: bool = False) -> html.Table:
    headers = [
        ("frequency.col_componente", "left"), ("frequency.col_criticidad", "center"),
        ("frequency.col_ultima_muestra", "center"),
        ("frequency.col_horas" if hours else "frequency.col_dias", "center"),
        ("frequency.col_intervalo_consumido", "center"),
        ("frequency.col_horometro_limite" if hours else "frequency.col_fecha_limite", "center"),
        ("frequency.col_vencimiento", "center"), ("frequency.col_promedio", "center"),
        ("frequency.col_estado", "center"),
    ]
    head = html.Tr([html.Th(t(key), scope="col", className=f"oil-col-{align}") for key, align in headers])
    cells = _component_cells_hours if hours else _component_cells
    return html.Table(
        [html.Thead(head), html.Tbody([html.Tr(cells(row)) for row in components])],
        className="oil-table oil-table--detail", **{"aria-label": t("frequency.componentes_de", unidad=unit_id)},
    )


def _meter_is_stale(unit: dict, data: dict) -> bool:
    """The unit's hour meter has not reported for longer than the pipeline's `meterStaleDays`."""
    as_of, today = unit.get("meter_as_of"), data.get("today")
    limit = (data.get("hours") or {}).get("meter_stale_days")
    if not as_of or not today or limit is None:
        return False
    return (date.fromisoformat(today) - date.fromisoformat(as_of)).days > int(limit)


def _latest_cell(unit: dict, data: dict) -> html.Td:
    """"Muestra Más Reciente": "<date> · hace N d"; in Horas, below it the hours that component has operated
    since ("N h operadas"), or "Horómetro al <date>" when the unit's hour meter is stale."""
    if unit["latest_sample"] is None:
        return html.Td(_dash(), className="oil-col-center")
    line = t("frequency.fecha_hace", fecha=unit["latest_sample"], dias=unit["latest_days"])
    if not is_hours(data):
        return html.Td(line, className="oil-col-center")
    if _meter_is_stale(unit, data):
        sub = t("frequency.horometro_al", fecha=unit["meter_as_of"])
    elif unit.get("latest_hours") is None:
        sub = t("frequency.estado_sin_horometro")
    else:
        sub = _approx(t("frequency.n_horas_operadas", horas=sf.format_number(unit["latest_hours"])),
                      unit.get("latest_estimate", False))
    return html.Td(html.Div([html.Div(line), html.Div(sub, className="oil-subline")]), className="oil-col-center")


def _unit_body(unit: dict, components: List[dict], data: Optional[dict] = None) -> html.Tbody:
    """One unit: its row and, hidden under it, the table of its components."""
    data = data or {}
    unit_id = unit["unit_id"]
    detail_id = _detail_id(unit_id)
    toggle = html.Button(
        html.I(className="fas fa-chevron-right oil-expand__icon", **{"aria-hidden": "true"}),
        className="oil-expand", type="button",
        **{"aria-expanded": "false", "aria-controls": detail_id, "data-oil-expand": "1",
           "aria-label": t("frequency.detalle_de", unidad=unit_id)},
    )
    late = late_text(unit)
    row = html.Tr([
        html.Td(toggle, className="oil-col-center"),
        html.Th(unit_id, scope="row", className="oil-col-left"),
        html.Td(_status_chip(unit["status"]), className="oil-col-center"),
        html.Td(html.Div([
            html.Span(t("frequency.n_de_m", n=unit["solicitar"], m=unit["total"]), className="oil-pending__count"),
            _stack(unit),
        ], className="oil-pending"), className="oil-col-center"),
        html.Td(_dash() if late is None else late, className="oil-col-left"),
        _latest_cell(unit, data),
    ], className="oil-unit__row")
    detail = html.Tr(
        html.Td(html.Div(_detail_table(unit_id, components, is_hours(data)), className="oil-detail"), colSpan=6),
        id=detail_id, className="oil-unit__detail", hidden=True,
    )
    return html.Tbody([row, detail], className="oil-unit")


def _columns() -> list:
    """The sortable columns of the unit list (the Detalle column is a button, not a value)."""
    return [
        ("unit_id", t("frequency.col_unidad"), "left"),
        ("status", t("frequency.col_estado"), "center"),
        ("pending", t("frequency.col_componentes_por_solicitar"), "center"),
        ("late", t("frequency.col_mas_atrasado"), "left"),
        ("latest", t("frequency.col_muestra_mas_reciente"), "center"),
    ]


def render_frequency_table(data: Optional[dict], view: Optional[dict]):
    """`(unit list block, sort note, units chip)`: the list for the stored units and the view."""
    if not data:
        return html.Div(), "", ""
    if data.get("message") or not data.get("units"):
        key = data.get("message") or "frequency.sin_filas"
        text = t(key) + (f" {data['detail']}" if data.get("detail") else "")
        return html.P(text, className="text-muted text-center py-4"), "", ""
    sort = (view or {}).get("sort") or {}
    units = sf.sort_units(data["units"], sort.get("col"), sort.get("dir") != DESC, data.get("mode", sf.DAYS))
    page_units, page, _ = page_slice(units, view)

    by_unit: Dict[str, List[dict]] = {}
    for row in data["rows"]:                       # already in the order a unit's detail lists them
        by_unit.setdefault(row["unit_id"], []).append(row)

    columns = _columns()
    header = html.Tr(
        [html.Th(t("frequency.col_detalle"), scope="col", className="oil-col-center")]
        + [sortable_th(TABLE, col_id, label, view, align=align) for col_id, label, align in columns]
    )
    # `data-oil-mode` names the basis the list was drawn in: the browser script uses it to put back the units
    # that were open when the user switched between Días and Horas (assets/oil_expandable_rows.js).
    table = html.Div(
        html.Table(
            [html.Thead(header)] + [_unit_body(unit, by_unit.get(unit["unit_id"], []), data) for unit in page_units],
            className="oil-table oil-table--units", **{"aria-label": t("frequency.estado_de_muestreo")},
        ),
        className="oil-table-wrap", **{"data-oil-mode": data.get("mode", sf.DAYS)},
    )
    labels = {col_id: label for col_id, label, _ in columns}
    note = (t("frequency.ordenado_por_columna", columna=labels.get(sort["col"], sort["col"]))
            if sort.get("col") else t("frequency.ordenado_por_urgencia"))
    chip = html.Span(t("frequency.n_unidades_m_componentes", n=len(units), m=len(data["rows"])),
                     className="kpi-chip oil-neutral-chip")
    return html.Div([table, pager(TABLE, page=page, total_rows=len(units), page_size=PAGE_SIZE)]), note, chip


# ---------------------------------------------------------------------------------------------
# Freshness line and notes (Horas)
# ---------------------------------------------------------------------------------------------

def freshness_text(data: Optional[dict]) -> str:
    """"Datos al <fecha> (último reporte validado)."; in Horas, followed by "Horas según el horómetro del equipo,
    al <fecha>."."""
    if not data:
        return ""
    text = t("frequency.datos_al", fecha=data["as_of"]) if data.get("as_of") else ""
    meter = (data.get("hours") or {}).get("meter_as_of")
    if is_hours(data) and meter:
        text = (text + ". " if text else "") + t("frequency.horas_segun_horometro", fecha=meter) + "."
    return text


def hours_notes(data: Optional[dict]) -> list:
    """Under the freshness line, in Horas: the stale-data notice (when the file is older than the configured
    hours or the last run failed) and, always, that the hours are an estimate from the last processed data."""
    if not is_hours(data):
        return []
    overview = data.get("hours") or {}
    notes = []
    if overview.get("stale"):
        notes.append(html.P(t("frequency.datos_horas_antiguos", horas=overview.get("stale_hours", 48)),
                            className="oil-notice oil-notice--warning", role="status"))
    notes.append(html.P(t("frequency.horas_son_estimacion", fecha=overview.get("processed_at") or MISSING),
                        className="oil-caption mb-1"))
    return notes


def meter_chip(client: Optional[str], overview: dict) -> Optional[html.Span]:
    """"Horómetro EMIN · CAT · JOHNDEERE · VOLVO al 2026-11-30", next to the toggle in Horas."""
    if not overview.get("meter_as_of"):
        return None
    sources = " · ".join([(client or "").upper(), *overview.get("manufacturers", [])])
    return html.Span(t("frequency.chip_horometro", fuentes=sources, fecha=overview["meter_as_of"]),
                     className="kpi-chip oil-neutral-chip")

"""Panel de Frecuencia > "Descargar PDF".

`build_frequency_pdf` turns the tab's five filters into the PDF model by asking the platform for the SAME
data the screen is drawn from: `build_frequency_data` (rows, unit summaries in the urgency order, status
counts and criticality groups, all computed over the filtered components) and the screen's own text helpers
(`late_text`, `vencimiento_text`, `component_label`, `status_text`). The only figures computed here are the
ones the summary page adds and the screen does not show: the days-overdue ranking, the bar fractions and the
percentages derived from platform counts. `generate_frequency_pdf` renders it; the callbacks at the bottom
wire the button (enabled only while the tab lists at least one unit, loading state, error message).

The PDF is measured in days. The tab's "Horas" mode lists other figures, so the button is off there instead of
printing days under an hours screen.
"""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Optional, Tuple

import dash_bootstrap_components as dbc
from dash import Input, Output, State, dcc
from dash.exceptions import PreventUpdate

from dashboard.callbacks.oil_report_pdf_callbacks import _today_iso
from dashboard.components.frequency_pdf import (
    LIMIT,
    TOP_LIMIT,
    CardPdf,
    CriteriaPdf,
    DetailRowPdf,
    FrequencyPdf,
    RankRowPdf,
    TopUnitPdf,
    UnitPdf,
    render_frequency_pdf,
)
from dashboard.components.labels import display_component_name
from dashboard.components.oil_frequency import (
    TABLE,
    build_frequency_data,
    component_label,
    late_text,
    status_text,
    vencimiento_text,
)
from dashboard.components.oil_ui import is_preview_tab
from dashboard.components.pdf_common import PdfLogos, resolve_logos
from dashboard.tabs.tab_frequency import MODE_STORE, TAB_VALUE, group_options
from src.data import sampling_frequency as sf
from src.i18n import t
from src.utils.logger import get_logger

logger = get_logger(__name__)

# The tab's own ids (tab_frequency.py): the PDF control is `freq-pdf-*`.
BUTTON = "freq-pdf-button"
LOADING = "freq-pdf-loading"
FEEDBACK = "freq-pdf-feedback"
DOWNLOAD = "freq-pdf-download"
DATA_ID = f"{TABLE}-data"

MISSING = "—"


class NothingToExport(Exception):
    """The tab shows no data (no client or Flota, a load error, or the Horas mode): there is nothing to print."""


def _as_filter(value):
    """The dropdowns' "all" option means no restriction (the same rule as the tab's data callback)."""
    return None if value in (None, "", "all") else value


def can_export(data: Optional[dict]) -> bool:
    """The download exists only while the tab lists at least one unit, measured in days."""
    return bool(data) and not data.get("message") and bool(data.get("units")) and data.get("mode", sf.DAYS) == sf.DAYS


def pdf_filename(fleet_title: str, day: str) -> str:
    """`Panel-frecuencia_{Flota}_{YYYY-MM-DD}.pdf`, the Flota's spaces as "-"."""
    folded = unicodedata.normalize("NFKD", str(fleet_title)).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^\w\-]+", "-", folded.strip()).strip("-") or "x"
    return f"Panel-frecuencia_{slug}_{day}.pdf"


def _int_text(value) -> str:
    return f"{int(value):,}".replace(",", ".")


def percent_text(pct: float) -> str:
    """"1.033 %": the interval consumed, rounded down, dot as thousands separator, a space before the sign."""
    return f"{_int_text(math.floor(pct))} %"


def _share(count: int, total: int) -> float:
    return count * 100.0 / total if total else 0.0


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


def _group_text(group) -> str:
    if not group:
        return t("frequency.todas")
    return next((str(option["label"]) for option in group_options() if option["value"] == group), str(group))


def _subtitle(client, site, fleet, component, group, status, data_date: str) -> Tuple[Tuple[str, str], ...]:
    return (
        (t("frequency_pdf.label_client"), str(client or "").upper()),
        (t("frequency_pdf.label_fleet"), str(fleet).title() if fleet else t("frequency_pdf.all_fleets")),
        (t("frequency_pdf.label_site"), site or t("frequency.todos")),
        (t("frequency_pdf.label_component"), display_component_name(component) if component else t("frequency.todos_los_componentes")),
        (t("frequency_pdf.label_criticality"), _group_text(group)),
        (t("frequency_pdf.label_state"), status_text(status) if status else t("frequency.todos_los_estados")),
        (t("frequency_pdf.label_data_date"), data_date),
    )


def _cards(data: dict) -> Tuple[CardPdf, ...]:
    """The four tiles of the screen: same counts, same denominators (components that have a status)."""
    counts = data.get("counts", {})
    units = data.get("n_units", 0)
    components = sum(counts.get(status, 0) for status in (sf.SOLICITAR, sf.PROXIMA, sf.AL_DIA))
    of_units = t("frequency.de_n_unidades", total=_int_text(units))
    of_components = t("frequency.de_n_componentes", total=_int_text(components))
    return (
        CardPdf(t("frequency.kpi_unidades_con_pendientes"), data.get("pending_units", 0), units, sf.SOLICITAR, of_units),
        CardPdf(t("frequency.kpi_componentes_vencidos"), counts.get(sf.SOLICITAR, 0), components, sf.SOLICITAR, of_components),
        CardPdf(t("frequency.kpi_proximos_a_vencer"), counts.get(sf.PROXIMA, 0), components, sf.PROXIMA, of_components),
        CardPdf(t("frequency.kpi_al_dia"), counts.get(sf.AL_DIA, 0), components, sf.AL_DIA, of_components),
    )


def ranking(rows: list) -> Tuple[RankRowPdf, ...]:
    """The most overdue components, at most `LIMIT`: only "Solicitar muestra" ones, by days of delay (days since
    the last sample minus the criticality = the "Vencida hace N d" of the detail), then interval consumed
    (higher first), then unit and component name."""
    overdue = [row for row in rows if row["status"] == sf.SOLICITAR and row["days_to_due"] is not None]
    overdue.sort(key=lambda row: (row["days_to_due"],                       # days to due is -days of delay
                                  -row["interval_pct"],
                                  str(row["unit_id"]).casefold(), str(row["unit_id"]),
                                  component_label(row["component"]).casefold(), str(row["component"])))
    out = []
    for position, row in enumerate(overdue[:LIMIT], start=1):
        days_over = max(0, -int(row["days_to_due"]))
        out.append(RankRowPdf(
            position=position, unit=str(row["unit_id"]), component=component_label(row["component"]),
            criticality=t("frequency.n_dias", days=row["group_days"]), days_over=days_over,
            days_text=t("component_pdf.days", n=_int_text(days_over)), interval_text=percent_text(row["interval_pct"]),
        ))
    return tuple(out)


def _criteria(data: dict) -> Tuple[CriteriaPdf, ...]:
    """One block per criticality level the screen shows, with its counts and historical average."""
    out = []
    for level in data.get("groups", []):
        components = ", ".join(component_label(name) for name in level["components"]) or MISSING
        pct = sf.round_half_up(_share(level["overdue"], level["total"]))
        out.append(CriteriaPdf(
            title=f"{t('frequency.cada_n_dias', days=level['days'])} · {components}",
            count_text=t("frequency_pdf.criteria_count", n=_int_text(level["overdue"]), m=_int_text(level["total"]), p=pct),
            pct=float(pct),
            average_text=t("frequency_pdf.criteria_average", x=sf.format_days(level["avg"]), n=level["days"]),
        ))
    return tuple(out)


def _counts(unit: dict) -> Tuple[Tuple[str, int], ...]:
    return ((sf.SOLICITAR, unit["solicitar"]), (sf.PROXIMA, unit["proxima"]),
            (sf.AL_DIA, unit["al_dia"]), (sf.SIN_MUESTRA, unit["sin_muestra"]))


def _detail_row(row: dict) -> DetailRowPdf:
    missing = row["status"] == sf.SIN_MUESTRA
    return DetailRowPdf(
        component=component_label(row["component"]),
        criticality=t("frequency.n_dias", days=row["group_days"]),
        last_sample=MISSING if missing or not row["last_sample"] else row["last_sample"],
        days=MISSING if missing else str(row["days_since"]),
        pct=None if missing else float(row["interval_pct"]),
        pct_text="" if missing else percent_text(row["interval_pct"]),
        due_date=MISSING if missing or not row["due_date"] else row["due_date"],
        due_text=MISSING if missing else vencimiento_text(row["days_to_due"]),
        average=sf.format_days(row["avg_hist"]),
        state=row["status"],
    )


def _units(data: dict) -> Tuple[UnitPdf, ...]:
    by_unit: dict = {}
    for row in data["rows"]:                       # already in the order a unit's detail lists them
        by_unit.setdefault(row["unit_id"], []).append(row)
    out = []
    for unit in data["units"]:                     # already in the urgency order
        late = late_text(unit)
        latest = (t("frequency.fecha_hace", fecha=unit["latest_sample"], dias=unit["latest_days"])
                  if unit["latest_sample"] is not None else MISSING)
        out.append(UnitPdf(
            unit=str(unit["unit_id"]), state=unit["status"],
            count_text=t("frequency.n_de_m", n=unit["solicitar"], m=unit["total"]),
            counts=_counts(unit), total=unit["total"], late_text=late or MISSING, latest_text=latest,
            rows=tuple(_detail_row(row) for row in by_unit.get(unit["unit_id"], [])),
        ))
    return tuple(out)


def _top_units(units: list) -> Tuple[TopUnitPdf, ...]:
    return tuple(TopUnitPdf(unit=str(u["unit_id"]), count_text=t("frequency.n_de_m", n=u["solicitar"], m=u["total"]),
                            counts=_counts(u), total=u["total"]) for u in units[:TOP_LIMIT])


def _units_note(data: dict) -> str:
    total, pending = data.get("n_units", 0), data.get("pending_units", 0)
    if total and pending == total:
        return t("frequency_pdf.units_note_one" if total == 1 else "frequency_pdf.units_note_all", u=_int_text(total))
    return t("frequency_pdf.units_note_some", k=_int_text(pending), u=_int_text(total))


def build_frequency_pdf(client, site=None, fleet=None, component=None, group=None, status=None, *,
                        mode: Optional[str] = None, data: Optional[dict] = None, logos: Optional[PdfLogos] = None,
                        generated_on: Optional[str] = None) -> FrequencyPdf:
    """The PDF model for these filters. Raises `NothingToExport` when the tab has nothing to show for them.

    `data` is a test hook: the payload `build_frequency_data` returns."""
    if (mode or sf.DAYS) != sf.DAYS:
        raise NothingToExport("the PDF is measured in days")
    group, status = _as_filter(group), _as_filter(status)
    if data is None:
        data = build_frequency_data(client, site or None, fleet or None, component or None, group, status, mode=sf.DAYS)
    empty_result = data.get("message") == "frequency.sin_filas" and not data.get("units")
    if not data or (data.get("message") and not empty_result) or data.get("mode", sf.DAYS) != sf.DAYS:
        raise NothingToExport(data.get("message") if data else "no data")

    data_date = data.get("today") or _today_iso()
    fleet_title = str(fleet).title() if fleet else t("frequency_pdf.all_fleets")
    units = _units(data) if not empty_result else ()
    return FrequencyPdf(
        client=str(client or "").upper(),
        fleet_title=fleet_title,
        subtitle=_subtitle(client, site, fleet, component, group, status, data_date),
        data_date=data_date,
        generated_on=generated_on or _today_iso(),
        preview=is_preview_tab(TAB_VALUE),
        cards=_cards(data),
        ranking=ranking(data["rows"]),
        criteria=_criteria(data),
        top_units=_top_units(data["units"]),
        units_note=_units_note(data),
        units=units,
        n_components=len(data["rows"]),
        logos=logos if logos is not None else resolve_logos(client),
    )


def generate_frequency_pdf(client, site, fleet, component, group, status, mode=None) -> Tuple[bytes, str]:
    """(PDF bytes, suggested file name) for the current filters."""
    model = build_frequency_pdf(client, site, fleet, component, group, status, mode=mode)
    return render_frequency_pdf(model), pdf_filename(model.fleet_title, model.data_date)


# ---------------------------------------------------------------------------
# Dash wiring
# ---------------------------------------------------------------------------


def button_state(data: Optional[dict]) -> Tuple[bool, str]:
    """`(disabled, title)` of the button for the tab's data: off unless a unit is listed in days; in Horas the
    title says why. The tab's data callback sets it in the same response that writes the data, so the button can
    never lag behind what the tab lists."""
    hours = bool(data) and data.get("mode") == sf.HOURS and bool(data.get("units"))
    return not can_export(data), t("frequency_pdf.only_days") if hours else ""


def register_frequency_pdf_callbacks(app):
    @app.callback(
        [Output(DOWNLOAD, "data"), Output(FEEDBACK, "children")],
        Input(BUTTON, "n_clicks"),
        [State("client-selector", "value", allow_optional=True),
         State("freq-site-filter", "value", allow_optional=True),
         State("freq-fleet-filter", "value", allow_optional=True),
         State("freq-component-filter", "value", allow_optional=True),
         State("freq-group-filter", "value", allow_optional=True),
         State("freq-status-filter", "value", allow_optional=True),
         State(MODE_STORE, "data", allow_optional=True)],
        running=[
            (Output(BUTTON, "disabled"), True, False),
            (Output(LOADING, "style"), {"display": "inline-flex", "alignItems": "center"}, {"display": "none"}),
        ],
        prevent_initial_call=True,
    )
    def download_pdf(n_clicks, client, site, fleet, component, group, status, mode):
        return download_response(n_clicks, client, site, fleet, component, group, status, mode)


def download_response(n_clicks, client, site, fleet, component, group, status, mode=None):
    """`(download, feedback)` of a click: the PDF of what the tab shows; on failure the file is not sent and an error
    message takes its place."""
    if not n_clicks:
        raise PreventUpdate
    try:
        pdf, filename = generate_frequency_pdf(client, site, fleet, component, group, status, mode)
    except NothingToExport:
        return None, _error(t("frequency_pdf.error"))
    except Exception:
        logger.exception("Could not generate the frequency panel PDF: client=%s fleet=%s", client, fleet)
        return None, _error(t("frequency_pdf.error"))
    return dcc.send_bytes(pdf, filename, type="application/pdf"), None


def _error(message: str):
    # dbc.Alert renders role="alert" itself, so a screen reader announces the failure.
    return dbc.Alert(message, color="danger", className="py-2 mb-2 small")

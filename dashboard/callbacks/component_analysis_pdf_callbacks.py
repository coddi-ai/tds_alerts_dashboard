"""Análisis por Componente > "Descargar PDF".

`build_component_analysis` turns the tab's state (client, Flota, the component tab, "Mostrar", the essay
checkbox and the table's sort) into the PDF model by calling the SAME functions the tab renders from:
`build_source` (the latest sample of every unit + component of the fleet), `ca.estado_counts`,
`ca.stale_count`, `ca.age_buckets`, `ca.anomaly_counts`, `ca.essay_counts`, `ca.shown_rows`, `ca.matrix_rows`
and `ca.sort_matrix`, and the tab's own text helpers (`words`, `pct_text`, `age_label`, `anomaly_figures`,
`essay_figures`, `group_label`, `criticality_text`). Nothing about a count, a ranking or a state is
recomputed here. `generate_component_analysis_pdf` renders it; the callbacks at the bottom wire the button
(enabled only while a Flota is selected and the tab has data, loading state, error message).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional, Tuple

import dash_bootstrap_components as dbc
from dash import Input, Output, State, dcc
from dash.exceptions import PreventUpdate

from dashboard.callbacks.oil_report_pdf_callbacks import _today_iso
from dashboard.components import component_palette as palette
from dashboard.components.component_analysis_pdf import (
    AgeSegmentPdf,
    CardPdf,
    ComponentAnalysisPdf,
    RankRowPdf,
    RankingPdf,
    TableRowPdf,
    render_component_analysis_pdf,
)
from dashboard.components.labels import display_component_name, essay_label, status_label
from dashboard.components.oil_component_analysis import (
    COMPONENT_ID,
    SOURCE_ID,
    TAB_VALUE,
    TABLE,
    _TREND_TEXT,
    age_label,
    anomaly_figures,
    build_source,
    criticality_text,
    essay_figures,
    group_label,
    pct_text,
    share,
    words,
)
from dashboard.components.oil_table import DESC
from dashboard.components.oil_ui import is_preview_tab
from dashboard.components.pdf_common import PdfLogos, resolve_logos
from dashboard.tabs.tab_component_analysis import FLEET_ID, INCLUDE_ID, SHOW_ID
from src.data import component_analysis as ca
from src.data.sampling_frequency import local_today
from src.i18n import t, vocab
from src.utils.logger import get_logger

logger = get_logger(__name__)

# The tab's own ids (tab_component_analysis.py): the PDF control is `ca-pdf-*`.
BUTTON = "ca-pdf-button"
LOADING = "ca-pdf-loading"
FEEDBACK = "ca-pdf-feedback"
DOWNLOAD = "ca-pdf-download"
VIEW_ID = f"{TABLE}-view"

SLATE_INK = "#4B5563"

_SHOW_KEYS = {ca.SHOW_ALERTA_ANORMAL: "component_analysis.mostrar_alerta_anormal",
              ca.SHOW_ANORMAL: "component_analysis.mostrar_anormal",
              ca.SHOW_TODOS: "component_analysis.mostrar_todos"}


class NothingToExport(Exception):
    """No Flota is selected, or it has no component of this tab: there is nothing to print."""


def can_export(source: Optional[dict]) -> bool:
    """The download exists only while the tab shows data: a Flota is selected and it has components."""
    return bool(source) and not source.get("message") and bool(source.get("rows"))


def pdf_filename(component_title: str, machine_name: str, day: str) -> str:
    """`Analisis-{componente}_{machine_name}_{YYYY-MM-DD}.pdf`: Analisis-Motor_Dozer_2026-11-28.pdf."""
    def clean(text: str) -> str:
        folded = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
        return re.sub(r"[^\w\-]+", "-", folded.strip()).strip("-") or "x"

    return f"Analisis-{clean(component_title)}_{clean(machine_name)}_{day}.pdf"


def _count(value) -> str:
    from dashboard.components.oil_report_pdf import format_number
    return format_number(value, 0)


def _cards(source: dict, config: ca.AnalysisConfig, today) -> Tuple[CardPdf, ...]:
    rows = source["rows"]
    w = words(source["component"])
    total = len(rows)
    counts = ca.estado_counts(rows)
    stale = ca.stale_count(rows, config, today)
    of_total = lambda n: t("component_analysis.kpi_porcentaje", pct=pct_text(n, total), articulo_plural=w.the_plural)
    return (
        CardPdf(w.plural_cap, "square", total, 100.0 if total else 0.0, t("component_analysis.kpi_en_la_flota"),
                SLATE_INK, SLATE_INK),
        CardPdf(status_label(ca.ANORMAL), "diamond", counts[ca.ANORMAL], share(counts[ca.ANORMAL], total),
                of_total(counts[ca.ANORMAL]), palette.ANORMAL, palette.ANORMAL),
        CardPdf(status_label(ca.ALERTA), "triangle", counts[ca.ALERTA], share(counts[ca.ALERTA], total),
                of_total(counts[ca.ALERTA]), palette.ALERTA_INK, palette.ALERTA),
        CardPdf(status_label(ca.NORMAL), "circle", counts[ca.NORMAL], share(counts[ca.NORMAL], total),
                of_total(counts[ca.NORMAL]), palette.NORMAL, palette.NORMAL),
        CardPdf(t("component_analysis.kpi_desactualizado"), "clock", stale, share(stale, total),
                t("component_analysis.kpi_desactualizado_caption", dias=config.stale_days),
                palette.STALE_INK, palette.STALE, hatched=True),
    )


def _age(source: dict, config: ca.AnalysisConfig, today) -> Tuple[AgeSegmentPdf, ...]:
    rows = source["rows"]
    total = len(rows)
    buckets = ca.age_buckets(rows, config, today)
    segments = []
    for bucket, fill in zip(buckets, palette.age_fills(len(buckets))):
        pct = pct_text(bucket["count"], total)
        legend = t("component_analysis.edad_leyenda", etiqueta=age_label(bucket, config), n=_count(bucket["count"]), pct=pct)
        segments.append(AgeSegmentPdf(legend, bucket["count"], f"{_count(bucket['count'])} · {pct} %", fill,
                                      stale=bucket["hi"] is None))
    return tuple(segments)


def _anomalies(source: dict, plural_cap: str, plural: str) -> RankingPdf:
    entries = ca.anomaly_counts(source["rows"], unclassified=t("component_analysis.sin_clasificar"))
    rows = tuple(RankRowPdf(vocab(e["type"]), anomaly_figures(e),
                            ((e["anormal"], palette.ANORMAL), (e["alerta"], palette.ALERTA)), e["total"])
                 for e in entries)
    return RankingPdf(
        t("component_pdf.anomalies_title"), t("component_analysis.alcance_alerta_anormal", plural=plural_cap), rows,
        ((status_label(ca.ANORMAL), palette.ANORMAL), (status_label(ca.ALERTA), palette.ALERTA)),
        empty=t("component_analysis.anomalias_vacio", plural=plural))


def _essays(source: dict, include_all: bool, plural_cap: str) -> Tuple[RankingPdf, list]:
    entries = ca.essay_counts(source["rows"], include_all)
    rows = tuple(RankRowPdf(essay_label(e["essay"]), essay_figures(e),
                            ((e["cond"], palette.ANORMAL), (e["marg"], palette.ALERTA)), e["n"],
                            chip=group_label(e["group"]) or None)
                 for e in entries)
    card = RankingPdf(
        t("component_pdf.essays_title"), t("component_analysis.alcance_alerta_anormal", plural=plural_cap), rows,
        ((t("component_analysis.nivel_condenatorio"), palette.ANORMAL), (t("component_analysis.nivel_marginal"), palette.ALERTA)),
        note=t("component_pdf.condenatorio_note"), empty=t("component_analysis.ensayos_vacio"))
    return card, entries


def _table_rows(ordered: list) -> Tuple[TableRowPdf, ...]:
    out = []
    for row in ordered:
        if row["anomaly"]:
            anomaly = vocab(row["anomaly"])
        elif row["estado"] == ca.NORMAL:
            anomaly = None
        else:
            anomaly = t("component_analysis.sin_clasificar")
        trend = row["trend"]
        if trend is None:
            note = ""
        elif trend == ca.UNCHANGED:
            note = t("component_analysis.estado_actual", estado=status_label(row["estado"]))
        else:
            note = t("component_analysis.antes", estado=status_label(row["prev_estado"]))
        hours = lambda v: None if v is None else t("component_analysis.horas", horas=_count(v))
        n_key = "component_analysis.n_ensayo_uno" if row["n_essays"] == 1 else "component_analysis.n_ensayos"
        out.append(TableRowPdf(
            unit=row["unit_id"], component=display_component_name(row["component"]), estado=row["estado"], anomaly=anomaly,
            essays_text=t(n_key, n=_count(row["n_essays"])),
            levels_text=t("component_analysis.ensayos_niveles", cond=_count(row["n_cond"]), marg=_count(row["n_marg"])),
            sample_date=row["sample_date"], days_text=t("component_pdf.days", n=_count(row["days"])), stale=bool(row["stale"]),
            trend=trend, trend_text=t(_TREND_TEXT[trend]) if trend else "", trend_note=note,
            component_hours=hours(row["component_hours"]), oil_hours=hours(row["oil_hours"]),
            levels=dict(row["levels"]),
        ))
    return tuple(out)


def build_component_analysis(client, fleet, component_key, show=None, include_all=False, view: Optional[dict] = None, *,
                             today=None, logos: Optional[PdfLogos] = None, generated_on: Optional[str] = None,
                             source: Optional[dict] = None) -> ComponentAnalysisPdf:
    """The PDF model for this client, Flota, component tab and table settings. Raises `NothingToExport` when
    no Flota is selected or it has no component of this tab. `source` is a test hook: the tab's own data."""
    source = source if source is not None else build_source(client, fleet, component_key)
    if not can_export(source):
        raise NothingToExport(source.get("message") if source else "no data")
    config = ca.load_config()
    today = today or local_today()
    rows = source["rows"]
    w = words(source["component"])
    show = show if show in ca.SHOW_OPTIONS else ca.SHOW_ALERTA_ANORMAL
    include_all = bool(include_all)

    essays_card, essay_entries = _essays(source, include_all, w.plural_cap)
    shown = ca.shown_rows(rows, show)
    ordered = ca.matrix_rows(shown, config, include_all=include_all, today=today)
    sort = (view or {}).get("sort") or {}
    ordered = ca.sort_matrix(ordered, sort.get("col"), sort.get("dir") == DESC)

    fleet_title = str(fleet).title() if fleet else t("component_pdf.all_fleets")
    return ComponentAnalysisPdf(
        client=str(client or "").upper(),
        fleet_title=fleet_title,
        component_title=w.title,
        singular=w.singular,
        plural=w.plural,
        criticality=criticality_text(config, source["component"]),
        preview=is_preview_tab(TAB_VALUE),
        data_date=source.get("as_of") or "",
        stale_days=config.stale_days,
        cards=_cards(source, config, today),
        age_title=t("component_pdf.age_title"),
        age_subtitle=t("component_analysis.edad_subtitulo", singular=w.singular),
        age=_age(source, config, today),
        age_note=t("component_analysis.edad_nota", dias=config.stale_days, del_singular=w.of_singular),
        anomalies=_anomalies(source, w.plural_cap, w.plural),
        essays=essays_card,
        table_title=t("component_pdf.matrix_title", singular=w.singular),
        table_chip=t("component_analysis.matriz_chip", n=_count(len(shown)), m=_count(len(rows)), plural=w.plural),
        show_text=t(_SHOW_KEYS[show]),
        include_text=t("component_pdf.included" if include_all else "component_pdf.not_included"),
        tests=tuple((e["essay"], essay_label(e["essay"])) for e in essay_entries),
        rows=_table_rows(ordered),
        empty_message=None if shown else t("component_analysis.sin_filas_mostrar", plural=w.plural),
        generated_on=generated_on or _today_iso(),
        logos=logos if logos is not None else resolve_logos(client),
    )


def generate_component_analysis_pdf(client, fleet, component_key, show=None, include_all=False,
                                    view: Optional[dict] = None) -> Tuple[bytes, str]:
    """(PDF bytes, suggested file name) for the current tab state."""
    model = build_component_analysis(client, fleet, component_key, show, include_all, view)
    return render_component_analysis_pdf(model), pdf_filename(model.component_title, model.fleet_title, model.data_date)


# ---------------------------------------------------------------------------
# Dash wiring
# ---------------------------------------------------------------------------


def register_component_analysis_pdf_callbacks(app):
    @app.callback(
        Output(BUTTON, "disabled"),
        Input(SOURCE_ID, "data", allow_optional=True),
    )
    def toggle_button(source):
        """The download exists only while a Flota is selected and the tab has data."""
        return not can_export(source)

    @app.callback(
        [Output(DOWNLOAD, "data"), Output(FEEDBACK, "children")],
        Input(BUTTON, "n_clicks"),
        [State("client-selector", "value", allow_optional=True),
         State(FLEET_ID, "value", allow_optional=True),
         State(COMPONENT_ID, "data", allow_optional=True),
         State(SHOW_ID, "value", allow_optional=True),
         State(INCLUDE_ID, "value", allow_optional=True),
         State(VIEW_ID, "data", allow_optional=True)],
        running=[
            (Output(BUTTON, "disabled"), True, False),
            (Output(LOADING, "style"), {"display": "inline-flex", "alignItems": "center"}, {"display": "none"}),
        ],
        prevent_initial_call=True,
    )
    def download_pdf(n_clicks, client, fleet, component, show, include_all, view):
        return download_response(n_clicks, client, fleet, component, show, include_all, view)


def download_response(n_clicks, client, fleet, component, show, include_all, view):
    """`(download, feedback)` of a click: the PDF of what the tab shows; on failure the file is not sent and an error
    message takes its place."""
    if not n_clicks:
        raise PreventUpdate
    try:
        pdf, filename = generate_component_analysis_pdf(client, fleet, component, show, include_all, view)
    except NothingToExport:
        return None, _error(t("component_analysis.error_pdf"))
    except Exception:
        logger.exception("Could not generate the component analysis PDF: client=%s fleet=%s component=%s",
                         client, fleet, component)
        return None, _error(t("component_analysis.error_pdf"))
    return dcc.send_bytes(pdf, filename, type="application/pdf"), None


def _error(message: str):
    # dbc.Alert renders role="alert" itself, so a screen reader announces the failure.
    return dbc.Alert(message, color="danger", className="py-2 mb-2 small")

"""
Panel de Frecuencia (Monitor de Aceite): for each unit, how many of its components need a new oil
sample, with the detail of each component one click away.

The interval of each criticality group (15 / 30 / 60 days) and the machine/component mapping are
read from config/sampling_frequency.yaml; the rules live in src/data/sampling_frequency.py. The panel
is read-only: it does not create or send sample requests.
"""

from dash import dcc, html
import dash_bootstrap_components as dbc

from dashboard.components.oil_frequency import TABLE, UNITS_ID, group_hours_label, group_label, status_text
from dashboard.components.oil_table import stores
from dashboard.components.oil_ui import filter_field, is_preview_tab, page_header, pdf_download_control, preview_pill
from src.data import sampling_frequency as sf
from src.i18n import t

TAB_VALUE = "frequency"      # the value of this tab in the Monitor de Aceite tab bar (tab_oil.py)


def _dropdown(control_id: str, placeholder: str, **kwargs):
    return dcc.Dropdown(id=control_id, placeholder=placeholder, className="mb-2", **kwargs)


def group_options(mode: str = sf.DAYS) -> list:
    """"Todas" plus one option per configured group (its label follows the interval in the file, in days or,
    in Horas, in hours)."""
    options = [{"label": t("frequency.todas"), "value": "all"}]
    try:
        config = sf.load_config()
        hours = mode == sf.HOURS and config.has_hours
        options += [{"label": group_hours_label(g.hours) if hours else group_label(g.days), "value": g.key}
                    for g in config.ordered_groups(sf.HOURS if hours else sf.DAYS)]
    except sf.FrequencyConfigError:
        pass   # the panel itself reports the configuration problem
    return options


def status_options(mode: str = sf.DAYS) -> list:
    """The "Estado de Frecuencia" options; "Sin horómetro" only exists in Horas."""
    statuses = (sf.SOLICITAR, sf.PROXIMA, sf.AL_DIA, sf.SIN_MUESTRA) + ((sf.SIN_HOROMETRO,) if mode == sf.HOURS else ())
    return [{"label": t("frequency.todos_los_estados"), "value": "all"}] + [
        {"label": status_text(status), "value": status} for status in statuses
    ]


MODE_STORE = "freq-mode"
MODE_BUTTONS = {sf.DAYS: "freq-mode-days", sf.HOURS: "freq-mode-hours"}


def _mode_toggle() -> html.Div:
    """"Medir en: [Días | Horas]", above the title: a segmented control of two real buttons (`aria-pressed`).
    The callback keeps the pressed state, disables "Horas" (`aria-disabled`) for a client with no hours and
    fills the note and the "Horómetro ..." chip beside it. It opens on Días and goes back to Días on a reload
    (the choice lives in a memory store, not in the browser's storage). Pressing a button that is not yet the
    chosen one makes the browser script remember which units are open (`data-oil-keep-expanded`), so the
    switch keeps them open."""
    def button(mode: str, label_key: str, pressed: bool) -> html.Button:
        return html.Button(
            t(label_key), id=MODE_BUTTONS[mode], type="button", n_clicks=0,
            className="oil-mode__btn", **{"aria-pressed": "true" if pressed else "false",
                                          "data-oil-keep-expanded": UNITS_ID, "data-oil-mode-target": mode},
        )

    return html.Div([
        html.Span(t("frequency.medir_en"), id="freq-mode-label", className="oil-mode__label"),
        html.Div([button(sf.DAYS, "frequency.modo_dias", True), button(sf.HOURS, "frequency.modo_horas", False)],
                 className="oil-mode", role="group", **{"aria-labelledby": "freq-mode-label"}),
        html.Span(id="freq-mode-note", className="oil-caption"),
        html.Span(id="freq-meter-chip"),
    ], className="oil-mode-bar")


def _expand_all_button() -> html.Button:
    """"Expandir todas" / "Contraer todas": opens or closes the detail of every unit on the current page.

    The browser script (assets/oil_expandable_rows.js) does the work and keeps the label, and the
    disabled state when the list is empty, in step with the rows. Both words are handed over as data
    attributes so no text lives in the script."""
    return html.Button(
        [html.I(className="fas fa-angle-double-down", **{"aria-hidden": "true"}),
         html.Span(t("frequency.expandir_todas"), className="oil-expand-all__label")],
        id="freq-expand-all", className="oil-expand-all", type="button", disabled=True,
        **{"data-oil-expand-all": UNITS_ID, "aria-controls": UNITS_ID,
           "data-label-expand": t("frequency.expandir_todas"),
           "data-label-collapse": t("frequency.contraer_todas")},
    )


def create_frequency_tab() -> dbc.Container:
    """Create Tab: Panel de Frecuencia."""
    return dbc.Container([
        _mode_toggle(),
        page_header(
            t("frequency.panel_de_frecuencia"),
            subtitle=t("frequency.subtitulo"),
            # "Datos al <fecha> (último reporte validado)", filled from the client's latest reportDate
            # (in Horas followed by "Horas según el horómetro del equipo, al <fecha>.").
            caption=html.Span(id="freq-data-as-of", children=""),
            badge=preview_pill() if is_preview_tab(TAB_VALUE) else None,
        ),
        # Horas only: the stale-data notice and the note that the hours are an estimate.
        html.Div(id="freq-hours-notes"),
        html.Hr(),

        # Filters, and at the right end of the same row the PDF of what the tab lists (frequency_pdf_callbacks):
        # enabled only while at least one unit matches the filters.
        dbc.Row([
            filter_field(t("frequency.filtro_sitio_area"),
                         _dropdown("freq-site-filter", t("frequency.todos")), "freq-site-filter", md=6, lg=2),
            filter_field(t("frequency.filtro_flota"),
                         _dropdown("freq-fleet-filter", t("frequency.seleccionar")), "freq-fleet-filter", md=6, lg=2),
            filter_field(t("frequency.filtro_componente"),
                         _dropdown("freq-component-filter", t("frequency.todos_los_componentes")),
                         "freq-component-filter", md=6, lg=2),
            filter_field(t("frequency.filtro_criticidad"),
                         _dropdown("freq-group-filter", "", value="all", clearable=False, options=group_options()),
                         "freq-group-filter", md=6, lg=2),
            filter_field(t("frequency.filtro_estado_de_frecuencia"),
                         _dropdown("freq-status-filter", "", value="all", clearable=False, options=status_options()),
                         "freq-status-filter", md=6, lg=2),
            dbc.Col(pdf_download_control("freq-pdf", t("frequency_pdf.descargar_pdf"), t("frequency_pdf.generando")),
                    xs=12, md=6, lg=2, className="mb-2 ms-auto"),
        ], className="mb-3 p-3 bg-light rounded align-items-end"),

        # 1) the KPI tiles and the criteria card (they are redrawn from the data once it is there)
        dcc.Loading(
            [html.Div(id="freq-kpis", className="mb-2"),           # KPI tiles (follow the filters)
             html.Div(id="freq-groups")],                          # Criterios de Criticidad
            type="circle", delay_show=250, parent_style={"minHeight": "160px"},
            target_components={"freq-kpis": "children", "freq-groups": "children"},
        ),

        # 2) Estado de Muestreo por Unidad: the wheel sits inside this card, over the list. The slow step is the
        # data callback (freq-data), which finishes before the list is drawn, so the spinner must watch that store.
        # Dash only follows components INSIDE a Loading: the stores sit in it (they draw nothing), which is what
        # makes the wheel appear while the data is computed; with the store outside it never showed.
        dbc.Card([
            dbc.CardHeader(dbc.Row([
                dbc.Col([
                    html.H5(t("frequency.estado_de_muestreo"), className="fw-bold d-inline mb-0"),
                    html.Span(id="freq-count-chip", className="ms-2"),
                ], md=5),
                dbc.Col(html.Span(id="freq-sort-note", className="oil-caption"), md=4),
                dbc.Col(_expand_all_button(), md=3, className="text-md-end"),
            ], align="center")),
            dbc.CardBody([
                dcc.Loading(
                    [html.Div(id=UNITS_ID), *stores("freq")],
                    type="circle", delay_show=250, parent_style={"minHeight": "260px"},
                    target_components={f"{TABLE}-data": "data", UNITS_ID: "children"},
                ),
                html.P(t("frequency.nota_al_pie"), id="freq-footnote", className="oil-footnote mb-0"),
            ]),
        ], className="shadow-sm mb-4"),

        dcc.Store(id=MODE_STORE, data=sf.DAYS),
    ], fluid=True)

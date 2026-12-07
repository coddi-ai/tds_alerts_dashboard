"""Dash components of *Monitor de Telemetría* (spec R1–R10).

Builders only: the numbers, words and orderings come from ``telemetry_health_view`` (pure) and the chart from
``telemetry_health_charts``. Every clickable element is a real ``<button>``, every input has a ``<label>``,
and a state is always told by shape and text as well as by colour (``tg-glyph`` shapes live in
``assets/telemetry_health.css``).
"""

from __future__ import annotations

from typing import Optional

from dash import dcc, html

from dashboard.components import telemetry_health_evidence as evidence
from dashboard.components import telemetry_health_view as view
from src.i18n import t
from src.utils.dash_ids import id_text

# Pattern-matching ids of the page (also listed in tests/test_w34_callback_registration.py).
TILE_ID = "telemetry-fleet-tile"
SECTION_ID = "telemetry-fleet-section"
OPEN_ID = "telemetry-fleet-open"
COMPONENT_ID = "telemetry-component-row"
GROUP_ID = "telemetry-group-row"
SIGNAL_ID = "telemetry-signal-option"
TAB_ID = "telemetry-evidence-tab"

FA_ICON = {"ABNORMAL": "fas fa-exclamation-circle", "WARNING": "fas fa-exclamation-triangle",
           "NORMAL": "fas fa-check-circle", "INSUFFICIENT_DATA": "fas fa-minus-circle"}


def _cls(*names) -> str:
    return " ".join(n for n in names if n)


# --- Atoms ---------------------------------------------------------------------------------------------------

def glyph(status: Optional[str], size: int = 16, named: bool = True) -> html.Span:
    """The state's shape (circle "!", triangle "!", check, dashed circle). Alone it has the state label as
    its accessible name; inside a chip it is decorative."""
    status = status if status in view.STATE_SLUG else "INSUFFICIENT_DATA"
    props = {"role": "img", "aria-label": view.status_text(status)} if named else {"aria-hidden": "true"}
    return html.Span(className=f"tg-glyph tg-glyph--{view.STATE_SLUG[status]} tg-glyph--{size}", **props)


def status_chip(status: Optional[str]) -> html.Span:
    background, color = view.STATE_CHIP.get(status or "", view.STATE_CHIP["INSUFFICIENT_DATA"])
    return html.Span([glyph(status, 14, named=False), view.status_text(status)], className="tg-chip",
                     style={"background": background, "color": color})


def priority_mark(priority: Optional[str]) -> html.Span:
    style = view.PRIORITY_STYLE.get(priority or "", view.PRIORITY_STYLE["ROUTINE"])
    return html.Span([html.Span(className="tg-dot", style={"background": style["dot"]}, **{"aria-hidden": "true"}),
                      html.Span(view.priority_text(priority), style={"fontWeight": style["fontWeight"]})],
                     className="tg-priority")


def glyph_legend() -> html.Div:
    return html.Div([html.Span([glyph(status, 16, named=False), view.status_text(status)], className="tg-legend-item")
                     for status in ("ABNORMAL", "WARNING", "NORMAL", "INSUFFICIENT_DATA")], className="tg-legend")


def feed_banner(client: str, day) -> html.Div:
    """R1: shown on Vista de Flota only when the client's feed is paused."""
    return html.Div([
        html.Span(html.I(className="fas fa-pause"), className="tg-icon-badge tg-icon-badge--amber", **{"aria-hidden": "true"}),
        html.Span(t("telemetry_health.feed_banner", client=str(client).upper(),
                    date=f"{day:%d-%m-%Y}" if day else "—")),
    ], className="tg-feed-banner", role="status")


# --- Fleet (R3-R5) -------------------------------------------------------------------------------------------

def fleet_tiles(model: dict, active: Optional[str]) -> html.Div:
    """Five filter tiles of equal height: each a button with ``aria-pressed``. Counts describe the whole fleet."""
    tiles = []
    for key in view.TILE_KEYS:
        background, border, number, label, dashed = view.TILE_STYLE[key]
        count = model["counts"][key]
        tiles.append(html.Button([
            html.Span(view.tile_text(key), className="tg-tile__label", style={"color": label}),
            html.Span([html.Span(str(count), className="tg-tile__number", style={"color": number}),
                       html.Span(t("telemetry_health.unit_one" if count == 1 else "telemetry_health.unit_many"),
                                 className="tg-tile__unit", style={"color": label})], className="tg-tile__value"),
        ], id={"type": TILE_ID, "key": key}, n_clicks=0, type="button", className=_cls("tg-tile", key == active and "is-active"),
            style={"background": background, "borderColor": border, "borderStyle": "dashed" if dashed else "solid"},
            **{"aria-pressed": "true" if key == active else "false"}))
    return html.Div(tiles, className="tg-tiles")


def _open_button(unit: str, content, component: Optional[str] = None, slot: str = "row", focusable: bool = False,
                 class_name: str = "tg-open", title: Optional[str] = None, label: Optional[str] = None) -> html.Button:
    props = {"aria-label": label} if label else {}
    return html.Button(content, id={"type": OPEN_ID, "unit": id_text(unit), "component": id_text(component or ""),
                                    "slot": slot}, n_clicks=0, type="button", className=class_name, title=title,
                       tabIndex=0 if focusable else -1, **props)


def _why_cell(row: dict) -> html.Td:
    lines = [html.Div(row["why"], className="tg-why__title")]
    if row["since"]:
        lines.append(html.Div(row["since"], className="tg-why__since"))
    if row["also"]:
        lines.append(html.Div(row["also"], className="tg-why__also"))
    return html.Td(_open_button(row["unit"], lines, slot="why", class_name="tg-open tg-open--left"))


def _component_cells(row: dict, mode: str) -> list:
    if mode == "columns":
        return [html.Td(_open_button(row["unit"], glyph(cell["status"], 20, named=False), cell["component"],
                                     slot=f"c-{cell['component']}", focusable=True,
                                     title=f"{cell['name']}: {view.status_text(cell['status'])}",
                                     label=f"{cell['name']}: {view.status_text(cell['status'])}"),
                        className=_cls("tg-cell-glyph", cell["status"] == "NORMAL" and "is-quiet"))
                for cell in row["cells"]]
    if mode == "chips":
        shown, hidden = row["chips"][:view.CHIPS_VISIBLE], row["chips"][view.CHIPS_VISIBLE:]
        chips = [_open_button(row["unit"], [glyph(c["status"], 14, named=False), c["name"]], c["component"],
                              slot=f"c-{c['component']}", focusable=True, class_name="tg-mini-chip",
                              title=f"{c['name']}: {view.status_text(c['status'])}") for c in shown]
        if hidden:
            chips.append(html.Span(f"+{len(hidden)}", className="tg-mini-more",
                                   title=", ".join(f"{c['name']}: {view.status_text(c['status'])}" for c in hidden)))
        if not chips:
            chips = [html.Span("—", className="tg-muted")]
        return [html.Td(html.Div(chips, className="tg-mini-chips"))]
    return []


def attention_table(model: dict) -> html.Div:
    mode = model["mode"]
    head = [html.Th(t("alerts_general.filter_unit"), scope="col")]
    if mode == "columns":
        head += [html.Th(view.component_text(code), scope="col", className="tg-th-glyph") for code in model["components"]]
    elif mode == "chips":
        head.append(html.Th(t("telemetry_health.col_components"), scope="col"))
    head += [html.Th(t("fleet_overview.col_status"), scope="col"), html.Th(t("telemetry_health.col_priority"), scope="col"),
             html.Th(t("telemetry_health.col_explains"), scope="col")]
    body = []
    for row in next(s for s in model["sections"] if s["key"] == "ATTENTION")["rows"]:
        body.append(html.Tr([
            html.Td(_open_button(row["unit"], row["unit"], slot="unit", focusable=True, class_name="tg-link")),
            *_component_cells(row, mode),
            html.Td(_open_button(row["unit"], status_chip(row["_status"]), slot="status")),
            html.Td(_open_button(row["unit"], priority_mark(row["_priority"]), slot="priority", class_name="tg-open tg-open--left")),
            _why_cell(row),
        ], className="tg-row", style={"background": view.ROW_TINT.get(row["_status"], "#ffffff")}))
    return html.Div(html.Table([html.Thead(html.Tr(head)), html.Tbody(body)], className="tg-table tg-table--fleet"),
                    className="tg-scroll")


def no_data_table(rows: list[dict]) -> html.Div:
    head = [html.Th(t("alerts_general.filter_unit"), scope="col"), html.Th(t("telemetry_health.col_last_data"), scope="col"),
            html.Th(t("telemetry_health.col_detail"), scope="col")]
    body = [html.Tr([html.Td(_open_button(r["unit"], r["unit"], slot="unit", focusable=True, class_name="tg-link")),
                     html.Td(r["last_seen"]), html.Td(r["detail"])]) for r in rows]
    return html.Div(html.Table([html.Thead(html.Tr(head)), html.Tbody(body)], className="tg-table tg-table--compact"),
                    className="tg-scroll")


def no_findings_table(rows: list[dict]) -> html.Div:
    head = [html.Th(t("alerts_general.filter_unit"), scope="col"), html.Th(t("fleet_overview.col_status"), scope="col"),
            html.Th(t("telemetry_health.col_explains"), scope="col")]
    body = [html.Tr([html.Td(_open_button(r["unit"], r["unit"], slot="unit", focusable=True, class_name="tg-link")),
                     html.Td(status_chip(r["_status"])), html.Td(r["why"])]) for r in rows]
    return html.Div(html.Table([html.Thead(html.Tr(head)), html.Tbody(body)], className="tg-table tg-table--compact"),
                    className="tg-scroll")


def _count_badge(count: int) -> html.Span:
    return html.Span(str(count), className="tg-count")


def fleet_sections(model: dict, overrides: Optional[dict], tile: Optional[str], search: Optional[str]) -> html.Div:
    """R4: Requieren Atención (always open), Sin Datos and Sin Hallazgos (collapsible). With a tile active only
    its section is shown, open."""
    if not model["available"]:
        return html.Div(t("telemetry_health.no_snapshot"), className="tg-empty")
    if model["no_match"]:
        return html.Div(t("telemetry_health.no_match", text=(search or "").strip()), className="tg-empty", role="status")
    sections = {s["key"]: s for s in model["sections"]}
    out = []
    if "ATTENTION" in sections:
        count = sections["ATTENTION"]["count"]
        out.append(html.Section([
            html.Div([
                html.Div([html.H3(t("telemetry_health.section_attention"), className="tg-section__title"), _count_badge(count),
                          html.Span(t("telemetry_health.section_attention_sub"), className="tg-section__sub")],
                         className="tg-section__head-main"),
                glyph_legend(),
            ], className="tg-section__head"),
            attention_table(model),
        ], className="tg-section"))
    elif not tile and not (search or "").strip():
        out.append(html.Div([glyph("NORMAL", 20), html.Span(t("telemetry_health.none_need_attention"))],
                            className="tg-empty tg-empty--ok", role="status"))
    for key, title in (("NO_DATA", t("telemetry_health.tile_no_data")), ("NO_FINDINGS", t("telemetry_health.tile_no_findings"))):
        if key not in sections:
            continue
        section = sections[key]
        is_open = view.section_open(key, section["count"], overrides, forced=tile == key)
        if key == "NO_DATA":
            subtitle = view.no_data_line(section["count"], model["snapshot_date"])
            table = no_data_table(section["rows"])
        else:
            subtitle = view.no_findings_line(section["rows"]) if not is_open else t("telemetry_health.no_findings_open")
            table = no_findings_table(section["rows"])
        body_id = f"telemetry-fleet-body-{key.lower()}"
        out.append(html.Section([
            html.Button([html.I(className=f"fas fa-chevron-{'down' if is_open else 'right'} tg-chevron", **{"aria-hidden": "true"}),
                         html.Span(title, className="tg-section__title"), _count_badge(section["count"]),
                         html.Span(subtitle, className="tg-section__sub")],
                        id={"type": SECTION_ID, "section": key}, n_clicks=0, type="button", className="tg-toggle",
                        **{"aria-expanded": "true" if is_open else "false", "aria-controls": body_id}),
            html.Div(table, id=body_id, hidden=not is_open),
        ], className="tg-section tg-section--collapsible"))
    return html.Div(out)


# --- Unit detail: banner, why, checklist (R6) -------------------------------------------------------------------

def render_status_banner(unit_id: str, status: Optional[str], subtitle: str, priority: Optional[str]) -> html.Div:
    """One ETL health status drives the background, the text colour and the badge (STATUS_TIERS), so the three
    cannot drift apart (ui_notes_improved.md §4)."""
    tier = view.tier_of(status)
    solid = status in ("ABNORMAL", "WARNING")
    return html.Div([
        html.Div([
            html.Span(html.I(className=FA_ICON.get(status, FA_ICON["INSUFFICIENT_DATA"])), className="tg-banner__icon",
                      style={"background": "rgba(255,255,255,.16)" if solid else tier["badge_bg"],
                             "color": tier["text"] if solid else tier["badge_text"]}, **{"aria-hidden": "true"}),
            html.Div([
                html.Div([html.H2(unit_id, className="tg-banner__unit"),
                          html.Span(view.status_text(status), className="tg-banner__badge",
                                    style={"background": tier["badge_bg"], "color": tier["badge_text"]})],
                         className="tg-banner__top"),
                html.Div(subtitle, className="tg-banner__subtitle"),
            ]),
        ], className="tg-banner__main"),
        html.Div([html.Div(t("telemetry_health.col_priority"), className="tg-banner__label"),
                  html.Div(view.priority_text(priority), className="tg-banner__priority")], className="tg-banner__side"),
    ], className="tg-banner", style={"background": tier["bg"], "color": tier["text"], "border": f"1px solid {tier['border']}"})


def ai_note(by_ai: bool) -> list:
    notes = []
    if by_ai:
        notes.append(html.Div([html.I(className="fas fa-info-circle", **{"aria-hidden": "true"}),
                               html.Span(t("telemetry_health.ai_disclaimer"))], className="tg-note"))
    from src.i18n import current_language

    if current_language() != "es":
        notes.append(html.Div(t("telemetry_health.ai_spanish_only"), className="tg-note"))
    return notes


def checklist(unit: str, checks: list[dict]) -> html.Div:
    """"Qué Revisar": a real checkbox with its label per check. Ticking is a visual aid only (not stored)."""
    items = []
    for index, item in enumerate(checks):
        # One single-option checklist per check: a real checkbox inside its label. Ticking is not stored
        # (no callback, no persistence), and the page's re-render on a unit change unticks every box.
        items.append(dcc.Checklist(
            id=f"telemetry-check-{id_text(unit)}-{index}", value=[], className="tg-check",
            options=[{"label": html.Span([html.Strong(f"{item['where']}. "), item["check"]], className="tg-check__label"),
                      "value": "done"}]))
    return html.Div([
        html.Div([html.Span(html.I(className="fas fa-wrench"), className="tg-icon-badge tg-icon-badge--blue", **{"aria-hidden": "true"}),
                  html.Span(t("telemetry_health.checks_title"), className="tg-checks__title"),
                  html.Span(t("telemetry_health.checks_caption_one") if len(checks) == 1 else t("telemetry_health.checks_caption", count=len(checks)),
                            className="tg-checks__caption")],
                 className="tg-checks__head"),
        *items,
    ], className="tg-checks")


def why_card(summary: dict, checks: list[dict], unit: str) -> html.Div:
    body = [html.P(p, className="tg-why-text") for p in summary["text"].split("\n") if p.strip()]
    if not body:
        body = [html.P(t("telemetry_health.why_no_text"), className="tg-muted")]
    left = html.Div([html.H3(t("telemetry_health.why_title", status=view.status_text(summary["status"])), className="tg-card__title"),
                     *body, *ai_note(summary["by_ai"])], className="tg-why__left")
    columns = [left] + ([html.Div(checklist(unit, checks), className="tg-why__right")] if checks else [])
    return html.Div(columns, className=_cls("tg-card", "tg-why", checks and "tg-why--two"))


# --- Tree (R7) --------------------------------------------------------------------------------------------------

def strip_view(strip: list[tuple], label: str) -> html.Div:
    return html.Div([html.Span(className="tg-strip__cell",
                               style={"background": view.STRIP_COLOR.get(status, view.STRIP_EMPTY)},
                               title=f"{day:%d-%m}: {view.status_text(status) if status else '—'}")
                     for day, status in strip], className="tg-strip", role="img", **{"aria-label": label})


def _group_button(row: dict, chosen: bool) -> html.Button:
    caption = row["out"] if row["_status"] in view.NON_NORMAL else view.status_text(row["_status"])
    return html.Button([glyph(row["_status"], 16, named=False),
                        html.Span([html.Span(row["name"], className="tg-group__name"),
                                   html.Span(caption, className="tg-group__caption")], className="tg-group__text")],
                       id={"type": GROUP_ID, "group": id_text(row["group"])}, n_clicks=0, type="button",
                       className=_cls("tg-group", chosen and "is-selected"), **({"aria-current": "true"} if chosen else {}))


def _groups_block(groups: list[dict], chosen: Optional[str], expanded: bool) -> html.Div:
    shown = view.visible_groups(groups, expanded, chosen)
    hidden = len(groups) - len(view.visible_groups(groups, False, chosen))
    items = [_group_button(r, r["group"] == chosen) for r in shown]
    if not groups:
        items = [html.Div(t("telemetry_health.no_groups"), className="tg-muted tg-group__empty")]
    if hidden > 0:
        label = t("telemetry_health.groups_hide_others") if expanded else (
            t("telemetry_health.groups_show_other_one") if hidden == 1 else t("telemetry_health.groups_show_others", count=hidden))
        items.append(html.Button([html.I(className=f"fas fa-chevron-{'up' if expanded else 'down'}", **{"aria-hidden": "true"}), label],
                                 id="telemetry-detail-groups-toggle", n_clicks=0, type="button", className="tg-more",
                                 **{"aria-expanded": "true" if expanded else "false"}))
    return html.Div(items, className="tg-groups")


def component_tree(rows: list[dict], chosen: Optional[str], groups: list[dict], chosen_group: Optional[str],
                   groups_open: bool, components_open: bool, days: list) -> html.Div:
    """Level 1: the client's components with a 30-day strip; level 2: the groups of the chosen component."""
    subtitle = t("telemetry_health.components_subtitle", start=f"{days[0]:%d-%m}", end=f"{days[-1]:%d-%m}") if days else ""
    if len(rows) == 1:           # one component: no component list, the title is its name
        row = rows[0]
        return html.Div([
            html.H3(row["name"], className="tg-card__title"), html.Div(subtitle, className="tg-card__sub"),
            strip_view(row["strip"], row["strip_label"]), glyph_legend(),
            _groups_block(groups, chosen_group, groups_open),
        ], className="tg-card tg-tree")
    shown = view.visible_components(rows, components_open, chosen)
    hidden = len(rows) - len(view.visible_components(rows, False, chosen))
    items = []
    for row in shown:
        is_chosen = row["component"] == chosen
        label = status_chip(row["status"]) if row["status"] in view.NON_NORMAL else \
            html.Span(view.status_text(row["status"]), className="tg-muted")
        items.append(html.Div([
            html.Button([html.Span([glyph(row["status"], 18, named=False), html.Span(row["name"], className="tg-comp__name"), label],
                                   className="tg-comp__head"), strip_view(row["strip"], row["strip_label"])],
                        id={"type": COMPONENT_ID, "component": id_text(row["component"])}, n_clicks=0, type="button",
                        className=_cls("tg-comp", is_chosen and "is-selected"), **({"aria-current": "true"} if is_chosen else {})),
            _groups_block(groups, chosen_group, groups_open) if is_chosen else None,
        ], className=_cls("tg-comp-wrap", is_chosen and "is-selected")))
    if hidden > 0:
        label = t("telemetry_health.components_hide_others") if components_open else \
            t("telemetry_health.components_show_others", count=hidden)
        items.append(html.Button([html.I(className=f"fas fa-chevron-{'up' if components_open else 'down'}", **{"aria-hidden": "true"}), label],
                                 id="telemetry-detail-components-toggle", n_clicks=0, type="button", className="tg-more",
                                 **{"aria-expanded": "true" if components_open else "false"}))
    return html.Div([html.H3(t("telemetry_health.components_title"), className="tg-card__title"),
                     html.Div(subtitle, className="tg-card__sub"), glyph_legend(), *items], className="tg-card tg-tree")


# --- Verdict (R8) -----------------------------------------------------------------------------------------------

def rule_meter(meter: dict) -> html.Div:
    """The rule evidence as a gauge (ui_notes_improved.md §3): fraction of the window against the threshold."""
    width = max(0, min(100, meter["value"]))
    tick = max(0, min(100, meter["threshold"]))
    return html.Div([
        html.Div(meter["label"], className="tg-meter__label"),
        html.Div([html.Span(f"{meter['value']} %", className="tg-meter__value"),
                  html.Span(meter["unit"], className="tg-meter__unit")], className="tg-meter__reading"),
        html.Div([html.Div(className="tg-meter__fill", style={"width": f"{width}%", "background": meter["fill"]}),
                  html.Div(className="tg-meter__tick", style={"left": f"{tick}%"})], className="tg-meter__track",
                 role="meter", **{"aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": width,
                                  "aria-label": meter["label"]}),
        html.Div(html.Span(meter["threshold_text"], style={"left": f"{tick}%"},
                           className=_cls("tg-meter__tick-label", tick > 60 and "is-right")),
                 className="tg-meter__ticks"),
        html.Div([html.Span(meter["chip"], className="tg-meter__chip") if meter["chip"] else None,
                  html.Span(meter["when"], className="tg-meter__when")], className="tg-meter__foot"),
    ], className="tg-meter")


def _verdict_icon(status: Optional[str]) -> html.Span:
    background, color = view.STATE_CHIP.get(status or "", view.STATE_CHIP["INSUFFICIENT_DATA"])
    return html.Span(html.I(className=FA_ICON.get(status, FA_ICON["INSUFFICIENT_DATA"])), className="tg-verdict__icon",
                     style={"background": background, "color": color}, **{"aria-hidden": "true"})


def group_header_block(header: dict) -> html.Div:
    """R1.1: "Grupo funcional del Motor", the group name with its chip, and the counts."""
    return html.Div([
        html.Div(header["parent"], className="tg-verdict__parent"),
        html.Div([html.H3(header["name"], className="tg-verdict__group"), status_chip(header["status"])],
                 className="tg-verdict__title"),
        html.Div(header["line"], className="tg-verdict__line"),
    ])


def matrix_cells(cells: list[dict], label: str) -> html.Span:
    """The 14-day "worst zone of the day" matrix: one cell per day; a text alternative with the counts."""
    items = [html.Span(className=f"tg-cell tg-cell--{cell['kind']}",
                       title=f"{cell['day']:%d-%m}: {evidence.matrix_kind_text(cell['kind'])}") for cell in cells]
    return html.Span(items, className="tg-matrix", role="img", **{"aria-label": label})


def _signal_row(row: dict, chosen: Optional[str], cells: Optional[list], compact: bool = False) -> html.Button:
    selected = row["signal"] == chosen
    cells = cells if cells is not None else []
    name = html.Span([html.Span(row["name"], className="tg-sig__name"),
                      html.Span(row["since"], className="tg-sig__since") if row["since"] and not compact else None],
                     className="tg-sig__text")
    if compact:
        status = html.Span(row["limit"], className="tg-sig__quiet")
    else:
        status = html.Span([status_chip(row["_status"]), html.Span(row["limit"], className="tg-sig__limit")],
                           className="tg-sig__status")
    return html.Button([
        html.Span(className="tg-radio", **{"aria-hidden": "true"}), glyph(row["_status"], 16, named=False), name,
        matrix_cells(cells, evidence.matrix_label(cells)) if cells else html.Span(className="tg-matrix"), status,
    ], id={"type": SIGNAL_ID, "signal": id_text(row["signal"])}, n_clicks=0, type="button", role="radio",
        title=row["why"] or None, className=_cls("tg-sig", compact and "tg-sig--compact", selected and "is-selected"),
        **{"aria-checked": "true" if selected else "false"})


def signal_list_card(model: dict, chosen: Optional[str], header: dict, group_name: str, cells_of: dict,
                     days: list) -> Optional[html.Div]:
    """The group card (R1): the group header, then "Señales del Grupo (N)" with the urgent signals as rows,
    the others behind one line, and the legend of the matrix. ``None`` for a group of one signal (the header
    then sits at the top of the verdict card)."""
    if model["mode"] == "single" or not model["total"]:
        return None

    def row(r, compact=False):
        return _signal_row(r, chosen, cells_of.get(r["signal"]), compact)

    first, last = (f"{days[0]:%d-%m}", f"{days[-1]:%d-%m}") if days else ("", "")
    heading = html.Div([
        html.Span(t("telemetry_health.signals_legend", count=model["total"]), className="tg-sigs__title", id="telemetry-signals-legend"),
        html.Span(str(model["out"]), className="tg-count"),
        html.Span(t("telemetry_health.list_heading_sub", count=model["out"]), className="tg-sigs__sub")], className="tg-sigs__head")
    columns = html.Div([html.Span(), html.Span(), html.Span(t("telemetry_health.col_signal")),
                        html.Span([html.Span(first), html.Span(t("telemetry_health.col_last14")), html.Span(last)],
                                  className="tg-sigs__cols-matrix"),
                        html.Span(t("telemetry_health.col_status"))], className="tg-sigs__cols")
    body = [row(r) for r in model["urgent"]]
    if model["mode"] == "flat":
        body += [row(r) for r in model["others"]]
    elif model["mode"] == "open":
        body.append(html.Div([row(r, True) for r in model["others"]], className="tg-sigs__scroll"))
    else:
        if model["pinned"] is not None:
            body.append(row(model["pinned"]))
        hidden = model["hidden"]
        expanded = model["expanded"]
        if hidden:
            count = len(hidden)
            label = t("telemetry_health.collapse_hide" if expanded else "telemetry_health.collapse_show", count=count)
            body.append(html.Button([
                html.I(className=f"fas fa-chevron-{'down' if expanded else 'right'} tg-chevron", **{"aria-hidden": "true"}),
                html.Span([html.Span(label, className="tg-collapse__label"),
                           None if expanded else html.Span(model["summary"], className="tg-collapse__names")],
                          className="tg-collapse__text")],
                id="telemetry-signals-toggle", n_clicks=0, type="button", className=_cls("tg-collapse", expanded and "is-open"),
                **{"aria-expanded": "true" if expanded else "false"}))
            if expanded:
                body.append(html.Div([row(r, True) for r in hidden], className="tg-sigs__scroll"))
    legend = html.Div([html.Strong(t("telemetry_health.matrix_legend")),
                       *[html.Span([html.Span(className=f"tg-cell tg-cell--{kind}"), text], className="tg-legend-item")
                         for kind, text in (("ok", t("telemetry_health.matrix_ok")),
                                            ("alert", evidence.matrix_kind_text("alert")),
                                            ("critical", evidence.matrix_kind_text("critical")),
                                            ("nodata", t("telemetry_health.matrix_nodata")))]],
                      className="tg-legend tg-sigs__legend")
    return html.Div([group_header_block(header), heading, columns,
                     html.Div(body, role="radiogroup", className="tg-sigs", **{"aria-label": t("telemetry_health.siglist_label", group=group_name)}),
                     legend], className="tg-card tg-group-card")


def verdict_card(signal_name: str, verdict_: Optional[dict], header: Optional[dict] = None, empty: bool = False) -> html.Div:
    """The selected signal and what it did (R2). ``header`` (the group header) is only given for a group of
    one signal, which has no list card."""
    blocks = []
    if header:
        blocks.append(group_header_block(header))
    if empty:
        blocks.append(html.Div(t("telemetry_health.no_signals"), className="tg-muted"))
        return html.Div(blocks, className="tg-card tg-verdict-card")
    blocks.append(html.Div([html.Div(t("telemetry_health.selected_signal"), className="tg-verdict__label"),
                            html.H4(signal_name, className="tg-verdict__signal")]))
    if verdict_:
        tone = view.STATE_CHIP.get(verdict_["status"], view.STATE_CHIP["INSUFFICIENT_DATA"])[1]
        text = html.Div([_verdict_icon(verdict_["status"]), html.Div([
            html.Div(verdict_["headline"], className="tg-verdict__headline", style={"color": tone}),
            html.P(verdict_["paragraph"], className="tg-verdict__paragraph") if verdict_["paragraph"] else None])],
            className="tg-verdict__text")
        blocks.append(html.Div([text, rule_meter(verdict_["meter"]) if verdict_["meter"] else None],
                               className=_cls("tg-verdict", verdict_["meter"] and "tg-verdict--meter")))
    return html.Div(blocks, className="tg-card tg-verdict-card")


# --- Evidence chart extras (R9) ---------------------------------------------------------------------------------

def chart_legend(show_minmax: bool, with_minutes: bool, with_received: bool = False) -> html.Div:
    """The legend of the interim daily chart (until the readings exist): no hollow "few hours" marker any more (R6.8)."""
    items = [
        html.Span([html.Span(className="tg-lg tg-lg--line"), t("telemetry_health.legend_trend")], className="tg-legend-item"),
        html.Span([html.Span(className="tg-lg tg-lg--dot"), t("telemetry_health.legend_median")], className="tg-legend-item"),
        html.Span([html.Span(className="tg-lg tg-lg--band"), t("telemetry_health.legend_range")], className="tg-legend-item"),
        _legend_item("nodata", t("telemetry_health.legend_nodata_period")),
    ]
    if with_minutes:
        items += [_legend_item("alert", t("telemetry_health.legend_alert")), _legend_item("critical", t("telemetry_health.legend_critical"))]
    if with_received:
        items.append(_legend_item("received", t("telemetry_health.legend_received")))
    if show_minmax:
        items.append(html.Span([html.Span(className="tg-lg tg-lg--whisker"), t("telemetry_health.legend_minmax")],
                               className="tg-legend-item"))
    caption = t("telemetry_health.chart_how_zones_minutes" if with_minutes else "telemetry_health.chart_how_zones")
    return html.Div([html.Div(items, className="tg-legend tg-legend--chart"),
                     html.P([html.Strong(t("telemetry_health.chart_how_label") + " "), caption], className="tg-chart-caption")])


TAB_ICON = {evidence.TAB_TREND: "fas fa-chart-line", evidence.TAB_PERCENT: "fas fa-chart-bar",
            evidence.TAB_DISTRIBUTION: "fas fa-chart-area"}


def tab_text(tab: str) -> str:
    return t(f"telemetry_health.tab_{tab}")


def evidence_switcher(tabs: list[str], active: Optional[str]) -> html.Div:
    """R3.2: the segmented control with the tabs whose data exists, and the question the active one answers."""
    buttons = [html.Button([html.I(className=TAB_ICON[tab], **{"aria-hidden": "true"}), tab_text(tab)],
                           id={"type": TAB_ID, "tab": tab}, n_clicks=0, type="button", role="tab",
                           className=_cls("tg-tab-btn", tab == active and "is-active"),
                           tabIndex=0 if tab == active else -1, **{"aria-selected": "true" if tab == active else "false"})
               for tab in tabs]
    return html.Div([html.Div(buttons, role="tablist", className="tg-tablist",
                              **{"aria-label": t("telemetry_health.tabs_label")}),
                     html.Span(t(f"telemetry_health.question_{active}"), className="tg-tabs__question") if active else None],
                    className="tg-tabs__bar")


def percent_headline(head: dict) -> html.Div:
    """R5.1: the last 7 days against the 28 before, and a neutral chip (the ETL defines no threshold)."""
    chip = {"up": t("telemetry_health.chip_up"), "down": t("telemetry_health.chip_down"),
            "same": t("telemetry_health.chip_same")}.get(head["chip"])
    items = [html.Div([html.Span(t("telemetry_health.headline_last7"), className="tg-headline__label"),
                       html.Span([html.Span(evidence.pct_text(head["last7"]), className="tg-headline__value"),
                                  html.Span(t("telemetry_health.headline_out"), className="tg-headline__sub")],
                                 className="tg-headline__reading")])]
    if head["last7"] is not None and head["prev28"] is not None:
        items.append(html.Div([html.Span(t("telemetry_health.headline_prev28"), className="tg-headline__label"),
                               html.Span(evidence.pct_text(head["prev28"]), className="tg-headline__value tg-headline__value--prev")]))
    if chip:
        items.append(html.Span(chip, className="tg-ctx__chip tg-headline__chip"))
    return html.Div(items, className="tg-headline")


def _legend_item(marker: str, text: str) -> html.Span:
    return html.Span([html.Span(className=f"tg-lg tg-lg--{marker}"), text], className="tg-legend-item")


def evidence_legend(tab: str, resolution: int = 10, smoothing: int = 6, with_strip: bool = True,
                    with_received: bool = True, direction: Optional[str] = None, weekly: bool = True) -> html.Div:
    """The legend row under the chart of each tab (R7.4, R8.2, R9.9)."""
    received = [_legend_item("received", t("telemetry_health.legend_received"))] if with_received else []
    if tab == evidence.TAB_TREND:
        items = [_legend_item("dot", t("telemetry_health.legend_reading", n=resolution)),
                 _legend_item("line", t("telemetry_health.legend_rolling", hours=smoothing)),
                 _legend_item("nodata", t("telemetry_health.legend_nodata_period"))]
        if with_strip:
            items += [_legend_item("alert", t("telemetry_health.zone_alert")),
                      _legend_item("critical", t("telemetry_health.zone_critical"))]
        items += received
    elif tab == evidence.TAB_PERCENT:
        items = [_legend_item("alert", t("telemetry_health.legend_alert")),
                 _legend_item("critical", t("telemetry_health.legend_critical")),
                 _legend_item("nodata", t("telemetry_health.legend_nodata_period"))] + received
    else:
        unit = "week" if weekly else "day"
        kind = "p05" if direction == "BELOW" else "both" if direction == "BOTH" else "p95"
        tick = t(f"telemetry_health.legend_tick_{kind}_{unit}")
        items = [_legend_item("diamond", t(f"telemetry_health.legend_median_{unit}")), _legend_item("tick", tick),
                 _legend_item("ref", t(f"telemetry_health.legend_reference_{unit}")),
                 _legend_item("ridge", t(f"telemetry_health.legend_shape_{unit}")),
                 _legend_item("alert", t("telemetry_health.legend_part_alert")),
                 _legend_item("critical", t("telemetry_health.legend_part_critical")),
                 _legend_item("weak", t(f"telemetry_health.legend_weak_{unit}")),
                 _legend_item("nodata", t(f"telemetry_health.legend_empty_{unit}"))]
    return html.Div(items, className="tg-legend tg-legend--chart")


def received_badge(info: Optional[dict]) -> Optional[html.Div]:
    """R6.3: "Datos recibidos {x} %" with the periods without data; neutral, never a severity colour."""
    if not info or info.get("share") is None:
        return None
    count, longest = info["periods"], info["longest"]
    caption = (t("telemetry_health.badge_periods", count=count, longest=longest) if count
               else t("telemetry_health.badge_none"))
    return html.Div([html.Span(t("telemetry_health.received_title"), className="tg-badge__label"),
                     html.Span(evidence.pct_text(info["share"], 0), className="tg-badge__value"),
                     html.Span(caption, className="tg-badge__caption")], className="tg-badge")


def how_to_read(text: str) -> html.P:
    return html.P([html.Strong(t("telemetry_health.chart_how_label") + " "), text], className="tg-chart-caption")


def context_tile(tile: dict) -> html.Div:
    """R10 tile: label, optional neutral chip, 28 px value, sub-label, caption (``h-100``)."""
    parts = [
        html.Div([html.Span(tile["label"], className="tg-ctx__label"),
                  html.Span(tile["chip"], className="tg-ctx__chip") if tile["chip"] else None], className="tg-ctx__head"),
        html.Div([html.Span(tile["value"], className="tg-ctx__value"), html.Span(tile["sub"], className="tg-ctx__sub")],
                 className="tg-ctx__reading"),
    ]
    if tile["gauge"] is not None:          # not a severity: the neutral blue
        parts.append(html.Div(html.Div(className="tg-ctx__fill", style={"width": f"{max(0, min(100, tile['gauge']))}%"}),
                              className="tg-ctx__track"))
    parts.append(html.Div(tile["caption"], className="tg-ctx__caption"))
    return html.Div(parts, className="tg-ctx h-100")

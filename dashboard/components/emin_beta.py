"""The "Ver todos los registros" browser of Historial por equipo (EMIN), and the helpers it shares.

The page itself (Flota, Historial por equipo) is built by `emin_fleet.py` and `emin_unit.py`; this
module keeps only the free-text/category record browser, which the redesign leaves unchanged.
"""

from datetime import date

import dash_bootstrap_components as dbc
from dash import html

from src.i18n import t


CATEGORIES = ("event", "intervention", "downtime", "oil", "monthly")
PAGE_SIZE = 30


def _label_day(value):
    if len(value) == 7:
        year, month = value.split("-")
        return f"{month}/{year}"
    return date.fromisoformat(value).strftime("%d-%m-%Y")


def _points(value):
    return f"{value:.1f}" if value is not None else "—"


def _state(record):
    if record["severity"] and record["state"] == "recorded":
        return record["severity"]
    return t(f"emin_beta.state_{record['state']}")


def _description(record):
    parts = [record["description"]]
    if record["hours"] is not None:
        parts.append(t("emin_beta.hours", value=_points(record["hours"])))
    if record["failures"] is not None:
        parts.append(t("emin_beta.failures", count=int(record["failures"])))
    return " · ".join(filter(None, parts)) or "—"


def _record_reference(record):
    source = t("emin_beta.source_" + record["kind"])
    return f"{source} · {record['reference']}" if record["reference"] else source


def evidence_page(report, unit, category, query, requested_page):
    selected = report["units"].get(unit, {}).get("records", [])
    needle = (query or "").strip().casefold()
    matches = [item for item in selected
               if (category in (None, "__all__") or category == item["category"]
                   or (category == "abnormal_oil" and item["category"] == "oil" and item["state"] == "abnormal"))
               and (not needle or needle in " ".join(str(item.get(key) or "") for key in
                                                     ("day", "week", "component", "description", "reference", "severity")).casefold())]
    columns = ("date", "evidence_type", "component", "condition", "description", "reference")
    return _evidence_rows(matches, columns, "records", requested_page)


def _evidence_rows(matches, columns, title, requested_page, *, empty="no_records"):
    if not matches:
        return dbc.Alert(t(f"emin_beta.{empty}"), color="light"), 0, True, True
    last = (len(matches) - 1) // PAGE_SIZE
    page = max(0, min(requested_page or 0, last))
    offset = page * PAGE_SIZE
    headers = [t(f"emin_beta.{key}") for key in columns]
    rows = []
    for item in matches[offset:offset + PAGE_SIZE]:
        condition = _state(item)
        if item["state"] == "abnormal":
            condition = html.Span(condition, className="emin-beta-worsened fw-semibold")
        if item.get("corrected_from"):
            condition = html.Div([condition, html.Small(t("emin_beta.date_corrected"), className="d-block text-muted")])
        values = {
            "date": _label_day(item["day"]), "evidence_type": t(f"emin_beta.category_{item['category']}"),
            "component": item["component"] or "—", "compartment": item["component"] or t("emin_beta.unknown_component"),
            "condition": condition, "description": _description(item), "anomaly": item["description"] or "—",
            "reference": _record_reference(item),
        }
        rows.append(html.Tr([html.Td(values[key]) for key in columns], className=
                            "emin-beta-record-abnormal" if item["state"] in {"critical", "abnormal"} else ""))
    content = [
        html.P(t("emin_beta.records_showing", start=offset + 1, end=min(offset + PAGE_SIZE, len(matches)), total=len(matches)),
               className="small text-muted mb-2", role="status"),
        html.Div(dbc.Table([
            html.Thead(html.Tr([html.Th(label, scope="col") for label in headers])),
            html.Tbody(rows),
        ], striped=True, size="sm", class_name="emin-beta-table emin-beta-evidence-table mb-0"),
            className="emin-beta-table-scroll", role="region", tabIndex=0, **{"aria-label": t(f"emin_beta.{title}")}),
    ]
    return content, page, page == 0, page == last

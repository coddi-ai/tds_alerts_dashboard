"""Excel of "Seguimiento de alertas" (Resumen > Descargar Excel, spec §4.11).

Built from the same read model as the screen (``alert_followup_view.load_review``), for the *viewing* user, so the file
and the Resumen tab always agree and units hidden by ``unit_filter`` never appear. One sheet per unit status
(Anormal and Alerta always; Normal and Sin estado only when a unit has them; just one sheet when a status filter is given) with a title, a KPI block written as formulas over the table below (``COUNTA`` / ``COUNTIF``, like the
meeting's spreadsheet) and the twelve columns of the sheet, plus a "Guía sesión" sheet whose static content comes from
``config/alert_followup_session_guide.yaml`` (the product owner's text; a short placeholder until that file exists).
"""

from __future__ import annotations

import io
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src.data import alert_followup_model as model
from src.data import alert_followup_unit_status as unit_status
from src.data import alert_followup_view as view
from src.data.alert_followup_config import (
    ALERTA,
    ANORMAL,
    STATUS_CON_ACCION,
    STATUS_EN_EVALUACION,
    STATUS_NO,
    STATUS_SIN_RESPUESTA,
)
from src.i18n import t

logger = logging.getLogger(__name__)

GUIDE_PATH = Path(__file__).resolve().parents[2] / "config" / "alert_followup_session_guide.yaml"

HEADER_FILL = PatternFill("solid", fgColor="1E293B")
KPI_FILL = PatternFill("solid", fgColor="F1F5F9")
CLASS_FILLS = {ANORMAL: PatternFill("solid", fgColor="FEE2E2"), ALERTA: PatternFill("solid", fgColor="FFEDD5"),
               unit_status.NORMAL: PatternFill("solid", fgColor="DCFCE7"), unit_status.NO_STATUS: PatternFill("solid", fgColor="E2E8F0")}
THIN = Side(style="thin", color="CBD5E1")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP_TOP = Alignment(wrap_text=True, vertical="top")

# Column widths of the table, in the order of the sheet.
WIDTHS = (12, 12, 16, 38, 38, 16, 44, 44, 18, 44, 18, 22)
FIRST_TABLE_COLUMN = 1


def _answer_text(status: str) -> str:
    """The "¿Acción tomada?" cell: Sí / En evaluación / No / Sin respuesta (the roll-up of the unit)."""
    return {
        STATUS_CON_ACCION: t("alert_followup.answer.si"),
        STATUS_EN_EVALUACION: t("alert_followup.answer.en_evaluacion"),
        STATUS_NO: t("alert_followup.answer.no"),
        STATUS_SIN_RESPUESTA: t("alert_followup.status.sin_respuesta"),
    }[status]


def _quality_suffix(response: Optional[dict]) -> str:
    """"Precisión: Parcial; Claridad: Claro" from the quality answers of a response, empty when it has none."""
    if not response:
        return ""
    parts = []
    if response.get("quality_real_condition"):
        parts.append(f"{t('alert_followup.xlsx.precision')}: {t('alert_followup.quality_real.' + response['quality_real_condition'])}")
    if response.get("quality_clarity"):
        parts.append(f"{t('alert_followup.xlsx.clarity')}: {t('alert_followup.quality_clarity.' + response['quality_clarity'])}")
    return "; ".join(parts)


def improvement_text(row: model.UnitRow) -> str:
    """"¿Qué debemos mejorar?": each item's improvement text with its quality answers appended (spec §4.11)."""
    lines: List[str] = []
    single = model.one_system(row)
    for item in row.items:
        latest = item.latest_response
        text = str((latest or {}).get("improvement") or "").strip()
        quality = _quality_suffix(latest)
        body = "\n".join(part for part in (text, quality) if part)
        if not body:
            continue
        lines.append(body if single else f"{item.system_label}: {body}")
    return "\n".join(dict.fromkeys(lines))


def _day_text(day: Optional[date]) -> str:
    return day.strftime("%d/%m/%Y") if day else ""


def _short_day(day: Optional[date]) -> str:
    return day.strftime("%d/%m") if day else ""


def table_rows(current: model.Review, previous: Optional[model.Review]) -> List[List[Any]]:
    """The data rows of a classification sheet, one per unit in the order of the Revisión tab."""
    before = {row.unit: row for row in previous.rows} if previous else {}
    out: List[List[Any]] = []
    for row in current.rows:
        texts = model.unit_texts(row)
        old = before.get(row.unit)
        followup = texts["followup"]
        out.append([
            row.unit,
            t(f"alert_followup.class.{row.classification}"),
            t("alert_followup.yes") if row.informed else t("alert_followup.no"),
            texts["this_week"],
            model.unit_texts(old)["this_week"] if old else "",
            _answer_text(row.status),
            texts["action"],
            texts["feedback"],
            "",                                   # Beneficios: kept for compatibility, no input field exists (spec §9.7)
            improvement_text(row),
            t(f"alert_followup.followup.{followup}") if followup else "",
            texts["responsible"],
        ])
    return out


def _headers(as_of: Optional[date], compare: Optional[date]) -> List[str]:
    return [
        t("alert_followup.col.unit"),
        t("alert_followup.xlsx.col_state"),
        t("alert_followup.xlsx.informed_to_client"),
        t("alert_followup.xlsx.this_week", date=_short_day(as_of)),
        t("alert_followup.xlsx.previous_meeting", date=_short_day(compare)) if compare else t("alert_followup.xlsx.previous_meeting_plain"),
        t("alert_followup.col.action_taken"),
        t("alert_followup.col.action"),
        t("alert_followup.col.feedback"),
        t("alert_followup.xlsx.benefits"),
        t("alert_followup.form.q_improve"),
        t("alert_followup.xlsx.followup_status"),
        t("alert_followup.col.responsible"),
    ]


def _write_sheet(sheet, client: str, classification: str, rows: Sequence[Sequence[Any]], as_of: Optional[date],
                 compare: Optional[date]) -> None:
    sheet["A1"] = t("alert_followup.xlsx.title", client=client.upper(), classification=t(f"alert_followup.class.{classification}"))
    sheet["A1"].font = Font(size=14, bold=True)
    subtitle = t("alert_followup.xlsx.subtitle", date=_day_text(as_of))
    if compare:
        subtitle += " " + t("alert_followup.xlsx.compared_with", date=_day_text(compare))
    sheet["A2"] = subtitle
    sheet["A2"].font = Font(italic=True, color="475569")

    header_row = 9
    first, last = header_row + 1, header_row + max(len(rows), 1)   # an empty table still gives the formulas a range
    unit_range = f"$A${first}:$A${last}"
    informed_range = f"$C${first}:$C${last}"
    action_range = f"$F${first}:$F${last}"
    yes, evaluating = t("alert_followup.answer.si"), t("alert_followup.answer.en_evaluacion")
    no, none = t("alert_followup.answer.no"), t("alert_followup.status.sin_respuesta")
    kpis = [
        (t("alert_followup.kpi.units"), f"=COUNTA({unit_range})"),
        (t("alert_followup.kpi.informed"), f'=COUNTIF({informed_range},"{t("alert_followup.yes")}")'),
        (t("alert_followup.status.con_accion"), f'=COUNTIF({action_range},"{yes}")'),
        (t("alert_followup.status.en_evaluacion"), f'=COUNTIF({action_range},"{evaluating}")'),
        (t("alert_followup.xlsx.no_or_none"), f'=COUNTIF({action_range},"{no}")+COUNTIF({action_range},"{none}")'),
    ]
    for offset, (label, formula) in enumerate(kpis):
        label_cell, value_cell = sheet.cell(row=4, column=1 + offset * 2), sheet.cell(row=5, column=1 + offset * 2)
        label_cell.value, value_cell.value = label, formula
        label_cell.font = Font(bold=True, color="334155")
        value_cell.font = Font(size=16, bold=True)
        for cell in (label_cell, value_cell):
            cell.fill = KPI_FILL
            cell.border = BORDER
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sheet.merge_cells(start_row=4, start_column=1 + offset * 2, end_row=4, end_column=2 + offset * 2)
        sheet.merge_cells(start_row=5, start_column=1 + offset * 2, end_row=5, end_column=2 + offset * 2)
    sheet.row_dimensions[4].height = 28
    sheet.row_dimensions[5].height = 30

    for column, text in enumerate(_headers(as_of, compare), start=FIRST_TABLE_COLUMN):
        cell = sheet.cell(row=header_row, column=column, value=text)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        cell.border = BORDER
    sheet.row_dimensions[header_row].height = 34
    for r, values in enumerate(rows, start=first):
        for column, value in enumerate(values, start=FIRST_TABLE_COLUMN):
            cell = sheet.cell(row=r, column=column, value=value)
            cell.alignment = WRAP_TOP
            cell.border = BORDER
        sheet.cell(row=r, column=2).fill = CLASS_FILLS[classification]
        sheet.cell(row=r, column=1).font = Font(bold=True)
    for column, width in enumerate(WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = sheet.cell(row=first, column=2)
    if rows:
        sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(WIDTHS))}{last}"


def _guide_content() -> Tuple[str, List[List[str]]]:
    """``(title, rows)`` of the "Guía sesión" sheet: the owner's content when the file exists, else a placeholder."""
    try:
        data = yaml.safe_load(GUIDE_PATH.read_text(encoding="utf-8")) if GUIDE_PATH.exists() else None
    except (OSError, yaml.YAMLError):
        logger.exception("alert follow-up: %s could not be read", GUIDE_PATH.name)
        data = None
    if isinstance(data, dict) and data.get("rows"):
        rows = [[str(cell) for cell in (row if isinstance(row, (list, tuple)) else [row])] for row in data["rows"]]
        return str(data.get("title") or t("alert_followup.xlsx.guide_sheet")), rows
    return t("alert_followup.xlsx.guide_sheet"), [[t("alert_followup.xlsx.guide_placeholder")]]


def _write_guide(sheet) -> None:
    title, rows = _guide_content()
    sheet["A1"] = title
    sheet["A1"].font = Font(size=14, bold=True)
    width = 1
    for r, values in enumerate(rows, start=3):
        width = max(width, len(values))
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row=r, column=column, value=value)
            cell.alignment = WRAP_TOP
    for column in range(1, width + 1):
        sheet.column_dimensions[get_column_letter(column)].width = 90 if width == 1 else 40


def _as_of_day(day_value: Any) -> date:
    return view.parse_day(day_value) or datetime.now(model.LOCAL_TZ).date()


def build_workbook(client: str, day_value: Any = "today", compare_value: Any = None, classification: str = view.ALL,
                   source: str = view.ALL) -> Tuple[bytes, str]:
    """``(xlsx bytes, file name)`` for the current viewer; the filters are the ones of the Resumen tab."""
    client = str(client).strip().lower()
    as_of = _as_of_day(day_value)
    compare_day = view.parse_day(compare_value) if compare_value not in (None, "", "none") else None
    previous = view.load_review(client, compare_day.isoformat(), source, view.ALL) if compare_day else None

    workbook = Workbook()
    workbook.remove(workbook.active)
    # One sheet per unit status (the status of Histórico de flota / General, UI v2 §2.A): Anormal and Alerta always, Normal and
    # Sin estado only when the client has units in them.
    if classification in unit_status.UNIT_STATUSES:
        classes = [classification]
    else:
        everything = view.load_review(client, day_value, source, view.ALL)
        classes = [cls for cls in unit_status.UNIT_STATUSES
                   if cls in (ANORMAL, ALERTA) or any(row.classification == cls for row in everything.rows)]
    for cls in classes:
        current = view.load_review(client, day_value, source, cls)
        sheet = workbook.create_sheet(t(f"alert_followup.class.{cls}"))
        _write_sheet(sheet, client, cls, table_rows(current, previous), as_of, compare_day)
    _write_guide(workbook.create_sheet(t("alert_followup.xlsx.guide_sheet")))

    buffer = io.BytesIO()
    workbook.save(buffer)
    filename = f"resumen_alertas_retroalimentacion_{client}_{as_of.strftime('%Y%m%d')}.xlsx"
    return buffer.getvalue(), filename

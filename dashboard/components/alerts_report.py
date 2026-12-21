"""Presentation view models for the Alerts report.

The alert pipeline already materializes the alert, trigger, AI and evidence
fields. This module only normalizes those fields for a consistent report UI;
it does not create a new severity score or diagnosis.
"""

from src.i18n import t
import ast
import re
from typing import Any, Iterable, Optional

import pandas as pd

from dashboard.components.alerts_charts import FEATURE_NAMES_ES, NO_SIGNAL_KEY, first_signal_key, translate_system_label
from dashboard.components.labels import translate_component_label, source_style
from dashboard.components.alerts_tables import parse_ia_message_sections
from src.i18n.data_text import localized_series
from src.utils.date_utils import format_local, to_utc_naive
from src.data.emin_alert_evidence import evidence_label
from src.utils.logger import get_logger

logger = get_logger(__name__)


def translate_alert_system(value: Any) -> str:
    return translate_system_label(value)


def translate_alert_source(value: Any) -> str:
    return source_style(value)[0]


def translate_alert_component(value: Any) -> str:
    return translate_component_label(value)


def _bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "si", "sí"}
    return bool(value) if pd.notna(value) else False


def _signal_labels(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return t("alerts_report.sin_senal_registrada")
    values = value
    if isinstance(value, str):
        try:
            values = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            values = [value]
    if not isinstance(values, (list, tuple, set)):
        values = [values]
    labels = [FEATURE_NAMES_ES.get(str(item), str(item)) for item in values if str(item).strip()]
    return ", ".join(dict.fromkeys(labels)) or t("alerts_report.sin_senal_registrada")


def _message_sections(value: Any) -> dict:
    return parse_ia_message_sections("" if value is None or pd.isna(value) else str(value))


def _evidence_label(row: pd.Series) -> str:
    return evidence_label(row)


def prepare_alert_rows(alerts_df: pd.DataFrame) -> pd.DataFrame:
    """Return a display-ready frame while preserving original identifiers."""
    if alerts_df is None or alerts_df.empty:
        return pd.DataFrame()
    frame = alerts_df.copy()
    if "Timestamp" in frame.columns:
        # W34-06: normalize through the same single entry point the loaders
        # use, instead of a bare pd.to_datetime(errors="coerce"). That used to
        # leave a raw offset-aware string (e.g. Capstone's "-04:00" ISO
        # timestamps, when this function runs on data that hasn't gone
        # through load_alerts_data's own normalization yet) as a
        # timezone-AWARE Timestamp rather than the UTC-naive form every
        # comparison downstream expects. Idempotent on data that is already
        # UTC-naive — calling it twice does not shift the values again.
        frame["Timestamp"] = to_utc_naive(frame["Timestamp"])
    frame["system_display"] = frame.get("sistema", "").map(translate_alert_system)
    frame["source_display"] = frame.get("Trigger_type", "").map(translate_alert_source)
    frame["component_display"] = frame.get("componente", "").map(translate_alert_component)
    frame["signal_display"] = frame.get("Trigger_Var", "").map(_signal_labels)
    # The treemap's trigger cells are the *first* signal of each alert (one alert, one
    # cell), so the trigger filter matches that same key rather than any listed signal.
    frame["signal_key"] = frame.get("Trigger_Var", pd.Series(None, index=frame.index, dtype=object)).map(first_signal_key).fillna(NO_SIGNAL_KEY)
    messages = localized_series(frame, "mensaje_ia") if "mensaje_ia" in frame.columns else pd.Series("", index=frame.index)
    sections = messages.map(_message_sections)
    frame["diagnosis_display"] = sections.map(lambda item: item.get("diagnostico") or t("alerts_report.sin_diagnostico_ia_disponible"))
    frame["cause_display"] = sections.map(lambda item: item.get("causa_probable") or t("alerts_report.sin_causa_probable_registrada"))
    frame["action_display"] = sections.map(lambda item: item.get("acciones") or t("alerts_report.sin_accion_recomendada_registrada"))
    frame["evidence_display"] = frame.apply(_evidence_label, axis=1)
    # W34-06: local wall-clock time, not the internal UTC-naive value — this
    # is the instant every surface (table, header, chart, dropdown) must agree on.
    frame["date_display"] = format_local(frame["Timestamp"]) if "Timestamp" in frame.columns else "-"
    return frame


def prepare_scope_rows(alerts_df: pd.DataFrame) -> pd.DataFrame:
    """`prepare_alert_rows` for a frame that holds only UnitId, Timestamp, sistema and
    Trigger_Var (every unit's rows, read for the fleet-wide charts).

    Derives exactly the columns the row filters and the Distribución por unidad chart read
    (``system_display``, ``signal_key``, the normalized ``Timestamp``) with the same
    expressions `prepare_alert_rows` uses, and skips the per-row text work (IA message,
    evidence labels, local date) those charts never show.
    """
    if alerts_df is None or alerts_df.empty:
        return pd.DataFrame()
    frame = alerts_df.copy()
    frame["Timestamp"] = to_utc_naive(frame["Timestamp"])
    frame["system_display"] = frame.get("sistema", "").map(translate_alert_system)
    frame["signal_key"] = frame.get("Trigger_Var", pd.Series(None, index=frame.index, dtype=object)).map(first_signal_key).fillna(NO_SIGNAL_KEY)
    return frame


def filter_alert_rows(
    alerts_df: pd.DataFrame,
    unit: Optional[Iterable[str]] = None,
    system: Optional[Iterable[str]] = None,
    source: Optional[Iterable[str]] = None,
    evidence: Optional[Iterable[str]] = None,
    start_date: Optional[Any] = None,
    end_date: Optional[Any] = None,
    trigger: Optional[Iterable[str]] = None,
    gatillo: Optional[Iterable[str]] = None,
) -> pd.DataFrame:
    """Apply report filters to existing alert records.

    ``trigger`` takes raw first-signal codes (``NO_SIGNAL_KEY`` for alerts without one),
    the same values the General tab's treemap trigger cells carry. Every given filter
    must hold (AND).
    """
    return filter_prepared_rows(
        prepare_alert_rows(alerts_df), unit=unit, system=system, source=source,
        evidence=evidence, start_date=start_date, end_date=end_date, trigger=trigger, gatillo=gatillo,
    )


def filter_prepared_rows(
    frame: pd.DataFrame,
    unit: Optional[Iterable[str]] = None,
    system: Optional[Iterable[str]] = None,
    source: Optional[Iterable[str]] = None,
    evidence: Optional[Iterable[str]] = None,
    start_date: Optional[Any] = None,
    end_date: Optional[Any] = None,
    trigger: Optional[Iterable[str]] = None,
    gatillo: Optional[Iterable[str]] = None,
) -> pd.DataFrame:
    """`filter_alert_rows` over a frame that `prepare_alert_rows` already processed, so a
    caller that filters the same alerts several ways prepares them once.

    ``gatillo`` (V2 alerts only) takes the stored trigger sources (``TELEMETRY`` / ``OIL``)."""
    if frame.empty:
        return frame
    if gatillo and "trigger_source" in frame.columns:
        frame = frame[frame["trigger_source"].isin(list(gatillo))]
    if unit:
        frame = frame[frame["UnitId"].isin(list(unit))]
    if system:
        frame = frame[frame["system_display"].isin(list(system))]
    if trigger:
        frame = frame[frame["signal_key"].isin(list(trigger))]
    if source:
        frame = frame[frame["source_display"].isin(list(source))]
    if evidence:
        frame = frame[frame["evidence_display"].isin(list(evidence))]
    if start_date and "Timestamp" in frame.columns:
        # W34-06 (quality-review follow-up): start_date/end_date are Chile
        # calendar days from the date-range picker; Timestamp is already
        # UTC-naive (prepare_alert_rows), so the boundary must go through the
        # same to_utc_naive conversion the rest of this tab uses, not a bare
        # pd.to_datetime — otherwise this filter reads the wrong real-world
        # day by the UTC/Chile offset, the exact defect W34-06 fixed elsewhere.
        # Chile's own DST transition lands on local midnight, so a boundary
        # date can itself be nonexistent/ambiguous — to_utc_naive returns NaT
        # for that instead of raising; treat it the same as "no lower bound"
        # rather than let a NaT comparison silently empty the whole result.
        start_utc = to_utc_naive(pd.Timestamp(start_date), source_tz="America/Santiago")
        if pd.isna(start_utc):
            logger.warning(f"Fecha desde cae en una transición de horario de verano, ignorando filtro: {start_date!r}")
        else:
            frame = frame[frame["Timestamp"] >= start_utc]
    if end_date and "Timestamp" in frame.columns:
        end_utc = to_utc_naive(pd.Timestamp(end_date), source_tz="America/Santiago")
        if pd.isna(end_utc):
            logger.warning(f"Fecha hasta cae en una transición de horario de verano, ignorando filtro: {end_date!r}")
        else:
            frame = frame[frame["Timestamp"] < end_utc + pd.Timedelta(days=1)]
    return frame.sort_values("Timestamp", ascending=False, na_position="last")


def alert_summary(alerts_df: pd.DataFrame, prepared: bool = False) -> dict:
    """KPIs of a set of alerts. ``prepared=True`` says the frame already went through
    `prepare_alert_rows` (the General view's filtered rows do), so it is not prepared again."""
    frame = alerts_df if prepared and alerts_df is not None else prepare_alert_rows(alerts_df)
    if frame.empty:
        return {"total": 0, "units": 0, "telemetry": 0, "tribology": 0, "mixed": 0, "latest": None}
    return {
        "total": int(len(frame)),
        "units": int(frame["UnitId"].nunique()),
        "telemetry": int(frame["has_telemetry"].map(_bool).sum()),
        "tribology": int(frame["has_tribology"].map(_bool).sum()),
        # W34-04: compare the raw Trigger_type value, not the translated
        # source_display label — a future label change (the "Mixto" text is
        # provisional) must not silently change what this KPI counts.
        "mixed": int((frame.get("Trigger_type", "") == "Mixto").sum()),
        "latest": frame["Timestamp"].max(),
    }


def _natural_key(value: Any) -> list:
    """Sort key putting ``CA-2`` before ``CA-10``."""
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", str(value))]


def alert_filter_catalog(alerts_df: pd.DataFrame) -> dict:
    """What the General tab's filter controls can offer, from every alert of the client.

    Read from the whole alert history, not from the rows currently charted or inside the
    date range: the Pareto folds its smaller units into "Otras", and none of that may limit
    what can be selected.

    Returns ``units`` (every unit id, natural order), ``systems`` (every system label,
    sorted) and ``trigger_systems`` (trigger code -> ``{system label: alert count}``, with
    the same code and system labels the filters and the treemap use).
    """
    catalog = {"units": [], "systems": [], "trigger_systems": {}}
    if alerts_df is None or alerts_df.empty:
        return catalog
    if "UnitId" in alerts_df.columns:
        catalog["units"] = sorted(alerts_df["UnitId"].dropna().unique().tolist(), key=_natural_key)
    if "sistema" not in alerts_df.columns:
        return catalog
    system_labels = alerts_df["sistema"].map(translate_alert_system)
    catalog["systems"] = sorted(system_labels.dropna().unique().tolist())
    trigger_var = alerts_df["Trigger_Var"] if "Trigger_Var" in alerts_df.columns else pd.Series(None, index=alerts_df.index, dtype=object)
    trigger_systems: dict = {}
    for system, signal in zip(system_labels, trigger_var):
        key = first_signal_key(signal) or NO_SIGNAL_KEY
        counts = trigger_systems.setdefault(key, {})
        counts[system] = counts.get(system, 0) + 1
    catalog["trigger_systems"] = trigger_systems
    return catalog

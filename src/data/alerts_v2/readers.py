"""The alert loaders of V2: what ``src.data.loaders`` serves when the V2 page is released.

Each function answers the same question as its legacy namesake in ``loaders.py`` (the alerts of a
range, since a moment, one alert by id, the light index ...) from the V2 alert frame, and returns
frames with the same columns the consumers already read. The unit filter is applied by the callers
in ``loaders.py`` (``@unit_filter.scoped``), exactly as for the legacy readers, so this module never
looks at who is viewing and its cache stays valid for everybody.

Dates: V2 filters and counts by ``alert_date``. That day is by definition the America/Santiago day of
``first_observed_at`` (``Timestamp`` here), which is what the range filters of the page already
compare against, so the page's date logic needs no change; a test pins the equivalence.
"""

from __future__ import annotations

from typing import Any, Optional, Tuple

import pandas as pd

from src.data.alerts_v2 import config, frame as frame_v2, store
from src.utils.date_utils import to_utc_naive

INDEX_COLUMNS = ["FusionID", "UnitId", "sistema", "Trigger_Var", "week", "alert_type", "trigger_source", "subsistema"]


def _bounds(start_date, end_date) -> Tuple[Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """``(lower, upper_exclusive)`` UTC-naive bounds of a Desde/Hasta pair of Chile calendar days."""
    def bound(value):
        if not value:
            return None
        try:
            converted = to_utc_naive(pd.Timestamp(value), source_tz="America/Santiago")
        except (ValueError, TypeError):
            return None
        return None if pd.isna(converted) else converted

    lower, upper = bound(start_date), bound(end_date)
    return lower, (upper + pd.Timedelta(days=1) if upper is not None else None)


def _finish(client: str, rows: pd.DataFrame) -> pd.DataFrame:
    """The columns consumers read, filled where a missing value would break them."""
    rows = rows.copy()
    if rows.empty:
        return rows
    rows["sistema"] = rows["sistema"].fillna("Desconocido")
    rows["componente"] = rows["componente"].fillna("Desconocido")
    if str(client).casefold() == "emin":
        rows = _enrich_emin(rows)
    return rows.reset_index(drop=True)


def _enrich_emin(rows: pd.DataFrame) -> pd.DataFrame:
    """EMIN's weekly maintenance evidence (looked up by unit, Sistema and date, as before) for V2 rows.

    ``alert_type`` already says which techniques the alert has, so the published-source flags are not
    derived again; only the maintenance context is attached.
    """
    from src.data import loaders
    from src.data.emin_alert_evidence import enrich_emin_alert_evidence, maintenance_files_for_alert

    weeks = {week for stamp in rows["Timestamp"].dropna().unique() for week in maintenance_files_for_alert(pd.Timestamp(stamp))}
    weekly = {week: loaders.load_maintenance_week("emin", week) for week in sorted(weeks)}
    enriched = enrich_emin_alert_evidence(rows, weekly)
    enriched["source_references_checked"] = True
    return enriched


def all_alerts(client: str) -> pd.DataFrame:
    return frame_v2.alert_frame(client)


def alerts_for_scope(client: str, *, units=None, start_date=None, end_date=None) -> pd.DataFrame:
    """Alerts inside Desde/Hasta (Chile days, inclusive) and, when given, of ``units``."""
    rows = all_alerts(client)
    if rows.empty:
        return pd.DataFrame()
    lower, upper = _bounds(start_date, end_date)
    if lower is not None:
        rows = rows[rows["Timestamp"] >= lower]
    if upper is not None:
        rows = rows[rows["Timestamp"] < upper]
    if units:
        rows = rows[rows["UnitId"].isin(list(units))]
    if rows.empty:
        return pd.DataFrame()
    return _finish(client, rows)


def alerts_since(client: str, since_utc) -> pd.DataFrame:
    """Alerts with ``Timestamp >= since_utc``. A client with alerts but none in the window returns an
    empty frame with the alert columns (not a bare ``DataFrame()``), as the legacy reader does."""
    rows = all_alerts(client)
    if rows.empty:
        return pd.DataFrame()
    window = rows[rows["Timestamp"] >= pd.Timestamp(since_utc)]
    return _finish(client, window) if not window.empty else rows.iloc[0:0].copy()


def latest_timestamp(client: str, restricted_to: Optional[Any] = None):
    """Newest alert ``Timestamp`` (UTC-naive); ``None`` without alerts."""
    rows = all_alerts(client)
    if rows.empty:
        return None
    if restricted_to is not None:
        rows = rows[rows["UnitId"].isin(list(restricted_to))]
        if rows.empty:
            return pd.NaT
    return rows["Timestamp"].max()


def alert_units(client: str) -> list:
    rows = all_alerts(client)
    return [] if rows.empty else sorted(rows["UnitId"].dropna().unique())


def alert_by_id(client: str, alert_id: Any) -> pd.DataFrame:
    rows = all_alerts(client)
    if rows.empty or alert_id is None:
        return pd.DataFrame()
    match = rows[rows["FusionID"] == str(alert_id)].head(1)
    return _finish(client, match) if not match.empty else pd.DataFrame()


def alert_index(client: str) -> pd.DataFrame:
    """One light row per alert, the source of the filter options."""
    rows = all_alerts(client)
    if rows.empty:
        return pd.DataFrame()
    index = rows[["FusionID", "UnitId", "sistema", "Trigger_Var", "alert_type", "trigger_source", "subsistema"]].copy()
    index["sistema"] = index["sistema"].fillna("Desconocido")
    index["week"] = rows["Timestamp"].dt.to_period("W-SUN").astype(str)
    return index[INDEX_COLUMNS].reset_index(drop=True)


def index_signature(client: str):
    """Changes whenever a file of the alert set changes; ``None`` when there is none."""
    signature = store.alerts_signature(client)
    return (hash((config.source_name(client), signature)) & 0x7FFFFFFFFFFFFFFF, len(signature)) if signature else None


def has_alerts(client: str) -> bool:
    return bool(store.alert_files(client, store.ALERTS))

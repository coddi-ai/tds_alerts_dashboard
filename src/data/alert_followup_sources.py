"""Reads the sources of the follow-up data pipeline ONCE per run and hands them to ``alert_followup_pipeline`` as plain
holders (the pure core then slices them by the instant it replays).

Every reader goes through the loaders the dashboard itself uses (``loaders.load_alerts_since``, ``emin_historical``,
``predictive_v2``), outside any viewer context, so the unit filter never narrows what the pipeline sees (spec §2.2.2).
A reader never raises: what it could not read is recorded in the holder (``error``), which the core turns into a
``failed`` source that resolves nothing.

``describe`` is the preflight view of a holder: rows or units read, the newest data timestamp and its age.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Sequence

import pandas as pd

from config.estado_rules import ALERTS_WINDOW_DAYS
from src.data import alert_followup_model as model
from src.data import alert_followup_pipeline as pipeline
from src.data.alert_followup_config import SOURCE_ALERTS, SOURCE_FLEET_HISTORY, SOURCE_PREDICTIVE
from src.data.unit_ids import normalize_unit_id, unit_key

logger = logging.getLogger(__name__)

ALERT_COLUMNS = ("unit", "ukey", "system", "alert_id", "ts", "trigger", "variable", "subsistema", "componente", "mensaje")


# --------------------------------------------------------------------------- alerts


def _column(frame: pd.DataFrame, *names: str) -> Optional[str]:
    return next((name for name in names if name in frame.columns), None)


def _text_column(frame: pd.DataFrame, name: Optional[str]) -> pd.Series:
    if name is None:
        return pd.Series("", index=frame.index, dtype=object)
    return frame[name].map(pipeline.text_of)


def read_alerts(client: str, earliest: datetime, latest: datetime) -> pipeline.AlertsData:
    """Alerts from ``earliest - 30 days`` on, normalized once (every replayed day slices this frame)."""
    from src.data import loaders

    since = (earliest.astimezone(timezone.utc) - timedelta(days=ALERTS_WINDOW_DAYS)).replace(tzinfo=None)
    try:
        frame = loaders.load_alerts_since(client, pd.Timestamp(since))
    except Exception as exc:  # noqa: BLE001
        logger.exception("alert follow-up: the alerts of %s could not be read", client)
        return pipeline.AlertsData(error=f"{type(exc).__name__}: {exc}"[:300])
    # A bare empty frame is "the client has no alert partitions" (data MISSING); an empty frame WITH columns is "no
    # alerts in the window", which is a good answer (loaders.load_alerts_since documents the difference).
    if frame is None or len(frame.columns) == 0:
        return pipeline.AlertsData(error="the client has no alert partitions to read")
    unit_col = _column(frame, "UnitId", "unit_id")
    id_col = _column(frame, "FusionID", "alert_id")
    if unit_col is None or id_col is None or "Timestamp" not in frame.columns:
        return pipeline.AlertsData(error="the alerts have no unit / timestamp / id columns")
    stamps = pd.to_datetime(frame["Timestamp"], errors="coerce")
    if getattr(stamps.dt, "tz", None) is not None:
        stamps = stamps.dt.tz_convert("UTC").dt.tz_localize(None)
    unit = frame[unit_col].map(lambda value: normalize_unit_id(pipeline.text_of(value)))
    prepared = pd.DataFrame({
        "unit": unit,
        "ukey": unit.map(unit_key),
        "system": _text_column(frame, _column(frame, "sistema", "system")).replace("", "Desconocido"),
        "alert_id": _text_column(frame, id_col),
        "ts": stamps,
        "trigger": _text_column(frame, _column(frame, "Trigger_type", "alert_type")),
        "variable": _text_column(frame, _column(frame, "Trigger_Var")),
        "subsistema": _text_column(frame, "subsistema" if "subsistema" in frame.columns else None),
        # The score groups by the raw component exactly as the General tab does (a missing one is not counted).
        "componente": frame["componente"] if "componente" in frame.columns else pd.Series(pd.NA, index=frame.index, dtype=object),
        "mensaje": _text_column(frame, _column(frame, "mensaje_ia", "message")),
    })
    prepared = prepared[(prepared["unit"] != "") & (prepared["alert_id"] != "") & prepared["ts"].notna()].reset_index(drop=True)
    try:
        newest = loaders.latest_alert_timestamp(client)
    except Exception:  # noqa: BLE001 - only the freshness report needs it
        newest = None
    return pipeline.AlertsData(prepared, newest=None if newest is None or pd.isna(newest) else pd.Timestamp(newest))


# --------------------------------------------------------------------------- fleet history (EMIN)


def read_fleet_history(client: str, earliest: datetime, latest: datetime) -> pipeline.FleetHistoryData:
    """The weekly EMIN deliveries a replay of ``[earliest, latest]`` can need: the newest one published before
    ``earliest`` (what was current on the first day) and every one published up to ``latest``."""
    from src.data import emin_historical

    try:
        published = emin_historical.list_published_runs()
    except FileNotFoundError:
        return pipeline.FleetHistoryData(error="no EMIN historical delivery is synced")
    except Exception as exc:  # noqa: BLE001
        logger.exception("alert follow-up: the EMIN deliveries could not be listed")
        return pipeline.FleetHistoryData(error=f"{type(exc).__name__}: {exc}"[:300])
    upto = [run for run in published if run.published_at <= latest]
    before = [run for run in upto if run.published_at <= earliest]
    needed = ([before[-1]] if before else []) + [run for run in upto if run.published_at > earliest]
    runs = []
    for run in needed:
        try:
            bundle = emin_historical.select_emin_historical(None, run.run).bundle
            report, error = bundle.beta_report, bundle.beta_error or ""
        except Exception as exc:  # noqa: BLE001 - InvalidHistoricalBundle, a half-synced file...
            report, error = None, f"{type(exc).__name__}: {exc}"[:300]
        runs.append(pipeline.FleetRun(run.published_at, run.week, report, error if report is None else ""))
    return pipeline.FleetHistoryData(runs)


# --------------------------------------------------------------------------- predictive (Capstone, CDA)


def read_predictive(client: str, earliest: datetime, latest: datetime) -> pipeline.PredictiveData:
    """Per enabled component, the weekly snapshots from the newest one at or before ``earliest`` up to the newest."""
    from src.data import predictive_v2
    from src.data.fleet_status import enabled_predictive_components

    components = tuple(enabled_predictive_components(client))
    data = pipeline.PredictiveData(components=components)
    for component in components:
        collected = []
        try:
            for year, week, frame in predictive_v2.iter_unit_status_snapshots(client, component):
                if frame is None or frame.empty or "Fecha" not in frame.columns:
                    continue
                newest = pd.to_datetime(frame["Fecha"], errors="coerce").max()
                if pd.isna(newest):
                    continue
                cutoff = model.end_of_local_day(newest.date())
                collected.append(pipeline.Snapshot(f"{year}-W{week:02d}", cutoff, frame))
                if cutoff <= earliest:
                    break      # the snapshot that was current on the first replayed day: nothing older is needed
        except Exception as exc:  # noqa: BLE001 - one component must not stop the others
            logger.exception("alert follow-up: predictive %s/%s could not be read", client, component)
            data.errors[component] = f"{type(exc).__name__}: {exc}"[:300]
            continue
        data.snapshots[component] = list(reversed(collected))
    return data


READERS = {
    SOURCE_ALERTS: read_alerts,
    SOURCE_FLEET_HISTORY: read_fleet_history,
    SOURCE_PREDICTIVE: read_predictive,
}


def read_sources(client: str, sources: Sequence[str], earliest: datetime, latest: datetime) -> Dict[str, Any]:
    """Every configured source of the client, read once for the whole run."""
    return {source: READERS[source](client, earliest, latest) for source in sources}


# --------------------------------------------------------------------------- preflight


def describe(source: str, data: Any, as_of: datetime) -> dict:
    """What a holder contains, for the preflight report: ``status`` (ok / failed / not_available), ``rows`` (alert rows
    or units), ``data_as_of`` (ISO UTC, the newest data) and ``age_days`` against ``as_of``."""
    result = pipeline.ADAPTERS[source](data, as_of)
    out: dict = {"status": result.status, "error": result.error, "data_as_of": result.data_as_of}
    if source == SOURCE_ALERTS and not data.error:
        frame = data.frame
        window = frame[frame["ts"] >= pipeline.naive_utc(as_of) - pd.Timedelta(days=ALERTS_WINDOW_DAYS)] if not frame.empty else frame
        out["rows"] = int(len(window))
        out["units"] = int(window["ukey"].nunique()) if not window.empty else 0
        # The newest alert of the whole history, not of the window: how fresh the feed is.
        newest = data.newest if data.newest is not None else (frame["ts"].max() if not frame.empty else pd.NaT)
        out["data_as_of"] = pipeline.to_iso(newest) if not pd.isna(newest) else result.data_as_of
    elif source == SOURCE_FLEET_HISTORY and not data.error:
        published = [run for run in data.runs if run.published_at <= as_of and run.report]
        rows = ((published[-1].report.get("condition_model") or {}).get("rows") or []) if published else []
        out["rows"] = out["units"] = len(rows)
        out["flagged"] = len(result.candidates)
    elif source == SOURCE_PREDICTIVE:
        chosen = [snaps[-1].frame for comp, snaps in data.snapshots.items()
                  if comp not in data.errors for snaps in [[s for s in snaps if s.cutoff <= as_of]] if snaps]
        out["rows"] = out["units"] = int(sum(len(frame) for frame in chosen))
        out["flagged"] = len(result.candidates)
    else:
        out["rows"] = out["units"] = 0
    stamp = model.moment(out["data_as_of"]) if out.get("data_as_of") else None
    out["age_days"] = round((as_of - stamp).total_seconds() / 86400, 1) if stamp else None
    return out

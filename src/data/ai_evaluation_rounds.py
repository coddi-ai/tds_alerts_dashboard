"""Rounds of "Evaluación IA": which oil reports are graded, and the frozen copy a round is made of.

A **round** is created by a backend command (``scripts/create_ai_evaluation_round.py``), never from the page. It reads
``oil/golden/{client}/classified.parquet`` through ``load_oil_classified`` and keeps a copy of every eligible report in
``examples.parquet``, so later pipeline runs do not change a round that is being graded. It never changes or deletes an earlier
round: it writes a new folder and then points ``active_round.json`` at it.

Eligible report (spec §2): client EMIN or ENEX, ``report_status`` Alerta or Anormal, a non-empty ``ai_recommendation``, and its pair
(client, ``machineName``, ``componentName``) has MORE than ``min_samples`` (X = 20, so 21 or more) samples, counting every sample of the
pair, Normal ones included. ``machineName`` is the machine type, not the unit. A report is identified by client + ``sampleNumber``.

What an example keeps (everything the grading page shows, so the page never has to look at the live data):

* identification and the four graded values (``ai_recommendation``, ``report_status``, ``anomaly_type``, ``tracking_state``);
* ``values_json``  the essay values of the sample;
* ``previous_json`` the previous sample of the unit and component (date and essay values) for the "Anterior" column;
* ``limits_json``  the four limits of every essay, as the oil report applies them to that sample (component and oil-hour range),
  or why there are none;
* ``history_json`` the samples of the unit and component in the oil report's default trend window, ending at the sample date.
  Normal samples are in it; nothing dated after the evaluated sample is.

Files are written S3 first (``ai_evaluation_store.write_file``): examples, master, ``round.json`` and, last, ``active_round.json``, so a
failure part-way leaves the previous round active.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import pandas as pd

from src.campbell_ai.oil_limits import four_limit_reference, oil_element_groups
from src.data import ai_evaluation_store as store
from src.data.oil_limits_lookup import find_component_limits, fold

logger = logging.getLogger(__name__)

CLIENTS = ("EMIN", "ENEX")
STATUSES = ("Alerta", "Anormal")
DEFAULT_MIN_SAMPLES = 20          # X: a pair needs MORE than this many samples
EXAMPLES_ROW_GROUP = 200


# --------------------------------------------------------------------------- eligibility


def eligible_reports(frame: pd.DataFrame, min_samples: int = DEFAULT_MIN_SAMPLES) -> pd.DataFrame:
    """The rows of one client's classified frame that are graded in a round (spec §2)."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    needed = {"sampleNumber", "machineName", "componentName", "report_status", "ai_recommendation"}
    missing = needed - set(frame.columns)
    if missing:
        raise store.RoundError(f"the classified oil frame lacks columns: {', '.join(sorted(missing))}")
    pair_size = frame.groupby(["machineName", "componentName"])["sampleNumber"].transform("size")
    recommendation = frame["ai_recommendation"].map(lambda value: not store.is_blank(value))
    mask = frame["report_status"].isin(STATUSES) & recommendation & (pair_size > int(min_samples))
    return frame[mask].copy()


# --------------------------------------------------------------------------- essays


def essay_columns(frame: pd.DataFrame, groups: Dict[str, str]) -> List[str]:
    """The essays (columns of the frame that belong to an element group), in the order of the groups mapping."""
    return [essay for essay in groups if essay in frame.columns]


def _numbers(row: Any, essays: Sequence[str]) -> Dict[str, float]:
    values: Dict[str, float] = {}
    for essay in essays:
        value = row.get(essay)
        if value is None or (isinstance(value, float) and value != value):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number == number:
            values[essay] = round(number, 4)
    return values


def _day(value: Any) -> Optional[str]:
    stamp = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(stamp) else stamp.strftime("%Y-%m-%d")


def _text(value: Any) -> Optional[str]:
    return None if store.is_blank(value) else str(value)


def _clean_number(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number != number else number


# --------------------------------------------------------------------------- limits


def limits_for_sample(limits: Optional[dict], row: Any, essays: Sequence[str]) -> dict:
    """The limits the oil report applies to ``row``: the component's, then each essay's by oil-hour range.

    ``{"found": bool, "failed": client|machine|component|None, "essays": {essay: {LIC, LIM, LSM, LSC, basis}}, "missing": [essay]}``.
    Essay keys are matched ignoring case, accents and spaces. An essay is "missing" when the component has no limit for it, or its band
    has no upper marginal limit (nothing can be classified without one).
    """
    match = find_component_limits(limits, row.get("client"), row.get("machineName"),
                                  [row.get("componentNameNormalized"), row.get("componentName")])
    result: dict = {"found": match.found, "failed": match.failed, "essays": {}, "missing": []}
    if not match.found:
        result["missing"] = list(essays)
        return result
    folded = {fold(name): name for name in match.limits}
    oil_range = row.get("oilHourRange")
    oil_range = "UNKNOWN" if store.is_blank(oil_range) else str(oil_range)
    for essay in essays:
        actual = folded.get(fold(essay))
        band, basis = (None, None)
        if actual is not None:
            band, basis, _provenance = four_limit_reference(match.limits, actual, oil_range)
        if not band or _clean_number(band.get("LSM")) is None:
            result["missing"].append(essay)
            continue
        result["essays"][essay] = {
            "LIC": _clean_number(band.get("LIC")), "LIM": _clean_number(band.get("LIM")),
            "LSM": _clean_number(band.get("LSM")), "LSC": _clean_number(band.get("LSC")), "basis": basis,
        }
    return result


# --------------------------------------------------------------------------- the examples


def _window_tools() -> tuple:
    """The oil report's trend window, from the one place that defines it. Imported here (not at module level) because the
    dashboard package is not importable from every ``src`` consumer."""
    from dashboard.components.oil_charts import clip_history_to_window, default_time_series_window

    return default_time_series_window, clip_history_to_window


def build_examples(frames: Dict[str, pd.DataFrame], limits_by_client: Dict[str, dict], groups: Dict[str, str], *,
                   min_samples: int = DEFAULT_MIN_SAMPLES) -> pd.DataFrame:
    """One row per eligible report of every client in ``frames`` (the classified frames, all samples)."""
    default_window, clip = _window_tools()
    rows: List[dict] = []
    seen: Dict[str, str] = {}
    for client, frame in frames.items():
        eligible = eligible_reports(frame, min_samples)
        if eligible.empty:
            continue
        essays = essay_columns(frame, groups)
        duplicated = eligible["sampleNumber"].astype(str).duplicated(keep=False)
        if duplicated.any():
            raise store.RoundError(
                f"{client}: sampleNumber is not unique among the eligible reports "
                f"({eligible.loc[duplicated, 'sampleNumber'].astype(str).iloc[0]} ...); add unit and component to the report key")
        history_by_pair: Dict[tuple, pd.DataFrame] = {}
        for pair, part in frame.groupby(["unitId", "componentName"], sort=False):
            part = part.copy()
            part["sampleDate"] = pd.to_datetime(part["sampleDate"])
            history_by_pair[pair] = part.sort_values("sampleDate", kind="stable")
        limits = limits_by_client.get(client) or {}
        for _, row in eligible.iterrows():
            key = store.report_key(client, row["sampleNumber"])
            if key in seen:
                raise store.RoundError(f"two reports share the key {key}")
            seen[key] = client
            history = history_by_pair[(row["unitId"], row["componentName"])]
            numbers = history["sampleNumber"].astype(str).tolist()
            position = numbers.index(str(row["sampleNumber"]))
            previous = history.iloc[position - 1] if position > 0 else None
            start, end = default_window(row["sampleDate"], history["sampleDate"])
            window = clip(history, start, end)
            window_rows = [
                {"sample_number": str(item["sampleNumber"]), "date": _day(item["sampleDate"]), "report_status": _text(item.get("report_status")),
                 "values": _numbers(item, essays)}
                for _, item in window.iterrows()
            ]
            sample_values = _numbers(row, essays)
            limit_essays = sorted({*sample_values, *(essay for item in window_rows for essay in item["values"])},
                                  key=lambda name: list(groups).index(name))
            rows.append({
                "report_key": key,
                "client": str(client).upper(),
                "sample_number": str(row["sampleNumber"]),
                "sample_date": pd.to_datetime(row["sampleDate"]),
                "unit_id": str(row["unitId"]),
                "machine_name": str(row["machineName"]),
                "component_name": str(row["componentName"]),
                "component_name_normalized": _text(row.get("componentNameNormalized")),
                "oil_hours": _clean_number(row.get("oilMeter")),
                "component_hours": _clean_number(row.get("componentHours")),
                "oil_hour_range": _text(row.get("oilHourRange")),
                "report_status": str(row["report_status"]),
                "anomaly_type": _text(row.get("anomalyType")),
                "tracking_state": _text(row.get("trackingState")),
                "ai_recommendation": str(row["ai_recommendation"]),
                "values_json": json.dumps(sample_values, ensure_ascii=False),
                "previous_json": json.dumps(None if previous is None else {
                    "sample_number": str(previous["sampleNumber"]), "date": _day(previous["sampleDate"]),
                    "values": _numbers(previous, essays)}, ensure_ascii=False),
                "limits_json": json.dumps(limits_for_sample(limits, row, limit_essays), ensure_ascii=False),
                "history_json": json.dumps({
                    "window": {"start": None if start is None else pd.Timestamp(start).strftime("%Y-%m-%d"),
                               "end": None if end is None else pd.Timestamp(end).strftime("%Y-%m-%d")},
                    "samples": window_rows}, ensure_ascii=False),
            })
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values("report_key").reset_index(drop=True)


def examples_bytes(examples: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    examples.to_parquet(buffer, index=False, engine="pyarrow", compression="zstd", row_group_size=EXAMPLES_ROW_GROUP)
    return buffer.getvalue()


# --------------------------------------------------------------------------- sources


def _file_version(path: Path, root: Path) -> dict:
    if not path.exists():
        return {"path": str(path.relative_to(root)) if root in path.parents else str(path), "exists": False}
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    stat = path.stat()
    return {
        "path": path.relative_to(root).as_posix() if root in path.parents else str(path), "exists": True, "size": stat.st_size,
        "modified_at": store.iso(datetime.fromtimestamp(stat.st_mtime).astimezone()), "sha256": digest.hexdigest(),
    }


def data_root() -> Path:
    return Path(os.getenv("DASHBOARD_DATA_ROOT", "data")).expanduser()


# --------------------------------------------------------------------------- default loaders (the dashboard's own)


def load_frame(client: str) -> pd.DataFrame:
    """The classified oil reports as ``load_oil_classified`` serves them, read as an admin viewer: the units a client asked to remove
    from the platform stay out of the round, and no allow-list narrows it."""
    from src.data import unit_filter
    from src.data.loaders import load_oil_classified

    with unit_filter.viewing_as(admin=True):
        return load_oil_classified(client)


def load_limits(client: str) -> dict:
    from src.data.loaders import _data_path, load_stewart_limits_four

    path = _data_path("oil", "golden", client.lower(), "stewart_limits_four.parquet")
    return load_stewart_limits_four(path) if path.exists() else {}


def load_groups() -> Dict[str, str]:
    return oil_element_groups(str(data_root() / "oil" / "essays_elements.xlsx"))


# --------------------------------------------------------------------------- creating a round


def next_round_number(*, mode: str, s3_client: Any = None) -> int:
    """One more than the highest complete round, on this disk and (in S3 mode) in S3."""
    numbers = [int(item.get("number") or 0) for item in store.list_rounds()]
    if mode == "s3":
        try:
            target = store.s3_target()
            client = s3_client or store._default_s3_client(target.region)
            prefix = target.key(f"{store.TECHNIQUE}/rounds/")
            token = None
            while True:
                kwargs = {"Bucket": target.bucket, "Prefix": prefix, "Delimiter": "/"}
                if token:
                    kwargs["ContinuationToken"] = token
                page = client.list_objects_v2(**kwargs)
                for entry in page.get("CommonPrefixes") or []:
                    match = re.search(r"/r(\d{3,6})/$", str(entry.get("Prefix") or ""))
                    if match and store.read_s3_json(f"{store.TECHNIQUE}/rounds/r{match.group(1)}/round.json", s3_client=client):
                        numbers.append(int(match.group(1)))
                token = page.get("NextContinuationToken") if page.get("IsTruncated") else None
                if not token:
                    break
        except store.StoreError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error("ai evaluation: could not list the rounds in S3 (%s)", type(exc).__name__)
            raise store.StoreError("s3") from exc
    return max(numbers, default=0) + 1


def create_round(*, clients: Sequence[str] = CLIENTS, min_samples: int = DEFAULT_MIN_SAMPLES, mode: str = "local",
                 created_by: str = "", s3_client: Any = None, now: Optional[datetime] = None,
                 frame_loader: Callable[[str], pd.DataFrame] = load_frame,
                 limits_loader: Callable[[str], dict] = load_limits,
                 groups_loader: Callable[[], Dict[str, str]] = load_groups,
                 dry_run: bool = False) -> dict:
    """Create the next round and make it active. Returns the ``round.json`` document.

    Everything is uploaded (examples, master, ``round.json``) before ``active_round.json`` changes, so a failure leaves the previous round
    active; an earlier round is never modified. Raises ``store.RoundError`` when nothing is eligible and ``store.StoreError`` on a write
    that failed. With ``dry_run`` nothing is written.
    """
    clients = tuple(str(client).upper() for client in clients)
    moment = now or store.utc_now()
    groups = groups_loader()
    frames = {client: frame_loader(client) for client in clients}
    limits = {client: limits_loader(client) for client in clients}
    examples = build_examples(frames, limits, groups, min_samples=min_samples)
    if examples.empty:
        raise store.RoundError("no eligible reports: nothing to grade")
    number = next_round_number(mode=mode, s3_client=s3_client)
    round_id = f"r{number:03d}"
    root = data_root()
    counts = {client: int((examples["client"] == client).sum()) for client in clients}
    round_doc = {
        "schema_version": store.SCHEMA_VERSION,
        "round_id": round_id,
        "number": number,
        "created_at": store.iso(moment),
        "created_by": created_by or None,
        "clients": list(clients),
        "min_samples": int(min_samples),
        "statuses": list(STATUSES),
        "examples": len(examples),
        "examples_by_client": counts,
        "essay_groups": groups,
        "sources": {
            client: {
                "classified": _file_version(root / "oil" / "golden" / client.lower() / "classified.parquet", root),
                "stewart_limits_four": _file_version(root / "oil" / "golden" / client.lower() / "stewart_limits_four.parquet", root),
                "rows": int(len(frames[client])),
            }
            for client in clients
        },
        "essays_elements": _file_version(root / "oil" / "essays_elements.xlsx", root),
    }
    if dry_run:
        return round_doc

    existing = store.read_round(round_id)
    if existing is not None:
        raise store.RoundError(f"round {round_id} already exists")
    # Files of this round, then the pointer. The master starts with every report pending.
    store.write_file(store.round_relative(round_id, "examples.parquet"), examples_bytes(examples), mode=mode, s3_client=s3_client,
                     content_type="application/octet-stream")
    store.reset_memory()
    master = store.build_master(round_id, examples[list(store.META_COLUMNS)])
    store.write_json(store.master_relative(round_id), master, indent=None, mode=mode, s3_client=s3_client)
    store.write_json(store.round_relative(round_id, "round.json"), round_doc, mode=mode, s3_client=s3_client)
    store.write_json(store.active_round_relative(), {"round_id": round_id, "activated_at": store.iso(moment)}, mode=mode, s3_client=s3_client)
    return round_doc

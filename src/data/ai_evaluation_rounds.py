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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import pandas as pd

from src.campbell_ai.oil_limits import four_limit_reference
from src.data import ai_evaluation_store as store
from src.data.oil_limits_lookup import find_component_limits, fold

logger = logging.getLogger(__name__)

CLIENTS = ("EMIN", "ENEX")
STATUSES = ("Alerta", "Anormal")
DEFAULT_MIN_SAMPLES = 20          # X: a pair needs MORE than this many samples
DEFAULT_ROUND_ID = "v1"           # the round the command creates unless told otherwise
EXAMPLES_ROW_GROUP = 200
LEFT_OUT_SHOWN = 15               # names printed per client in the summary (all of them are in round.json)
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "ai_evaluation.yaml"

# Why a report is left out of a round, in the order they are checked (the first that applies is the one reported).
REASON_STATUS = "status_not_alerta_ni_anormal"
REASON_COMPONENT = "componente_fuera_de_la_lista"
REASON_COMMENT = "sin_comentario_de_la_ia"
REASON_SAMPLES = "par_con_20_muestras_o_menos"
REASONS = (REASON_STATUS, REASON_COMPONENT, REASON_COMMENT, REASON_SAMPLES)
REASON_TEXT = {
    REASON_STATUS: "status is not Alerta or Anormal (Normal samples are never graded)",
    REASON_COMPONENT: "component is not one of the round's components",
    REASON_COMMENT: "the AI comment is empty",
    REASON_SAMPLES: "the machine/component pair has X samples or fewer",
}


# --------------------------------------------------------------------------- the selection (config/ai_evaluation.yaml)


@dataclass(frozen=True)
class Selection:
    """Which reports a round grades: ``min_samples`` (X) and the components, per client, as folded ``componentName`` values."""

    min_samples: int
    components: Dict[str, Dict[str, tuple]]           # component -> client -> folded names

    def component_of(self, client: str, name: Any) -> Optional[str]:
        folded = fold(name)
        for component, per_client in self.components.items():
            if folded in per_client.get(str(client).upper(), ()):
                return component
        return None

    def names_of(self, client: str) -> Dict[str, str]:
        """``{folded name: component}`` of one client."""
        return {name: component for component, per_client in self.components.items() for name in per_client.get(str(client).upper(), ())}

    def as_dict(self) -> dict:
        """What ``round.json`` records: X and the list, so a round says what it was built from."""
        return {"min_samples": self.min_samples,
                "components": {component: {client: list(names) for client, names in per_client.items()}
                               for component, per_client in self.components.items()}}


def parse_selection(document: Any) -> Selection:
    """A :class:`Selection` from the parsed YAML. Raises ``store.RoundError`` when the file cannot be understood."""
    if not isinstance(document, dict) or not isinstance(document.get("components"), dict) or not document["components"]:
        raise store.RoundError("config/ai_evaluation.yaml: 'components' must list at least one component")
    try:
        min_samples = int(document.get("min_samples", DEFAULT_MIN_SAMPLES))
    except (TypeError, ValueError):
        raise store.RoundError("config/ai_evaluation.yaml: 'min_samples' must be a whole number") from None
    if min_samples < 0:
        raise store.RoundError("config/ai_evaluation.yaml: 'min_samples' cannot be negative")
    components: Dict[str, Dict[str, tuple]] = {}
    owner: Dict[tuple, str] = {}
    for component, per_client in document["components"].items():
        if not isinstance(per_client, dict):
            raise store.RoundError(f"config/ai_evaluation.yaml: component '{component}' must list its names per client")
        components[str(component)] = {}
        for client, names in per_client.items():
            if names is None:
                names = []
            if not isinstance(names, (list, tuple)):
                raise store.RoundError(f"config/ai_evaluation.yaml: {component}/{client} must be a list of names")
            folded = tuple(dict.fromkeys(fold(name) for name in names if fold(name)))
            for name in folded:
                other = owner.setdefault((str(client).upper(), name), str(component))
                if other != str(component):
                    raise store.RoundError(f"config/ai_evaluation.yaml: '{name}' ({client}) is under both '{other}' and '{component}'")
            components[str(component)][str(client).upper()] = folded
    return Selection(min_samples=min_samples, components=components)


def load_selection(path: Optional[Path] = None) -> Selection:
    """Read ``config/ai_evaluation.yaml`` (or ``path``). Edited by the team; no code change needed."""
    import yaml

    target = Path(path) if path else CONFIG_PATH
    try:
        document = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise store.RoundError(f"cannot read {target.name}: {type(exc).__name__}") from exc
    return parse_selection(document)


# --------------------------------------------------------------------------- eligibility


def _check_columns(frame: pd.DataFrame) -> None:
    needed = {"sampleNumber", "machineName", "componentName", "report_status", "ai_recommendation"}
    missing = needed - set(frame.columns)
    if missing:
        raise store.RoundError(f"the classified oil frame lacks columns: {', '.join(sorted(missing))}")


def selection_reasons(frame: pd.DataFrame, min_samples: int = DEFAULT_MIN_SAMPLES, *, selection: Optional[Selection] = None,
                      client: str = "") -> pd.Series:
    """Per row of ``frame``: ``""`` when the report is graded, else the first reason in :data:`REASONS` that applies.

    The sample count of a pair and the component filter read the SAME column: ``componentName``, compared ignoring case, accents and
    repeated spaces, so "Transmisión" and "transmision" are one component. ``componentNameNormalized`` is not used: for ENEX it folds
    every swing / propel / crowd / hoist transmission into plain "transmision".
    """
    _check_columns(frame)
    folded = frame["componentName"].map(fold)
    pair_size = frame.assign(_component=folded).groupby(["machineName", "_component"])["sampleNumber"].transform("size")
    reason = pd.Series("", index=frame.index, dtype=object)
    checks = [
        (REASON_STATUS, ~frame["report_status"].isin(STATUSES)),
        (REASON_COMPONENT, pd.Series(False, index=frame.index) if selection is None
         else ~folded.isin(set(selection.names_of(client)))),
        (REASON_COMMENT, ~frame["ai_recommendation"].map(lambda value: not store.is_blank(value))),
        (REASON_SAMPLES, ~(pair_size > int(min_samples))),
    ]
    for name, failed in checks:
        reason = reason.mask((reason == "") & failed, name)
    return reason


def eligible_reports(frame: pd.DataFrame, min_samples: int = DEFAULT_MIN_SAMPLES, *, selection: Optional[Selection] = None,
                     client: str = "") -> pd.DataFrame:
    """The rows of one client's classified frame that are graded in a round (spec §2 and the component limit)."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    if selection is not None:
        min_samples = selection.min_samples
    reason = selection_reasons(frame, min_samples, selection=selection, client=client or str(frame["client"].iloc[0] if "client" in frame else ""))
    return frame[reason == ""].copy()


def summarize_selection(frames: Dict[str, pd.DataFrame], selection: Selection) -> dict:
    """What the round keeps and what it leaves out, for the summary the command prints and ``round.json`` records.

    ``eligible``: per client and component; ``excluded``: per client and reason (every row of the golden layer is counted once);
    ``left_out_components``: the ``componentName`` values of Alerta / Anormal reports that are not in the list, with their report count,
    so the team can see what a name decision costs.
    """
    eligible: Dict[str, Dict[str, int]] = {}
    excluded: Dict[str, Dict[str, int]] = {}
    left_out: Dict[str, Dict[str, int]] = {}
    for client, frame in frames.items():
        eligible[client], excluded[client], left_out[client] = {}, {}, {}
        if frame is None or frame.empty:
            continue
        reason = selection_reasons(frame, selection.min_samples, selection=selection, client=client)
        names = selection.names_of(client)
        kept = frame[reason == ""]
        for name, count in kept["componentName"].map(fold).value_counts().items():
            component = names[name]
            eligible[client][component] = eligible[client].get(component, 0) + int(count)
        for name in REASONS:
            count = int((reason == name).sum())
            if count:
                excluded[client][name] = count
        outside = frame[reason == REASON_COMPONENT]
        outside = outside[outside["report_status"].isin(STATUSES)]
        shown = outside["componentName"].map(lambda value: " ".join(str(value).split()))
        for name, count in shown.value_counts().items():
            left_out[client][str(name)] = int(count)
    return {"eligible": eligible,
            "eligible_total": {client: int(sum(parts.values())) for client, parts in eligible.items()},
            "excluded": excluded, "left_out_components": left_out}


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
                   min_samples: int = DEFAULT_MIN_SAMPLES, selection: Optional[Selection] = None) -> pd.DataFrame:
    """One row per eligible report of every client in ``frames`` (the classified frames, all samples)."""
    default_window, clip = _window_tools()
    rows: List[dict] = []
    seen: Dict[str, str] = {}
    for client, frame in frames.items():
        eligible = eligible_reports(frame, min_samples, selection=selection, client=client)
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


REQUIRED_GROUPS = ("Desgaste", "Contaminante", "Aditivo", "Fisico Quimico")


def load_groups() -> Dict[str, str]:
    """``{essay: group}`` exactly as Monitoreo > Aceite groups them (``essays_elements.xlsx``: ``ElementNameSpanish`` -> ``GroupElement``,
    read by ``load_essays_mapping``). It FAILS when the file cannot be read or lacks a main group: ``oil_element_groups`` quietly falls back
    to five hard-coded essays when ``openpyxl`` is missing or too old, and a round built from that fallback loses every wear, additive and
    contaminant essay (round v1 was first built that way)."""
    from src.data.loaders import load_essays_mapping

    path = data_root() / "oil" / "essays_elements.xlsx"
    try:
        frame = load_essays_mapping(path)
        groups = {str(row["ElementNameSpanish"]): str(row["GroupElement"]) for _, row in frame.iterrows()}
    except Exception as exc:  # noqa: BLE001 - a missing file, a bad workbook, an old openpyxl
        raise store.RoundError(f"cannot read the essay groups from {path.name} ({type(exc).__name__}: {exc}); "
                               "run the command with the project's virtual environment (.venv)") from exc
    missing = [group for group in REQUIRED_GROUPS if group not in set(groups.values())]
    if missing:
        raise store.RoundError(f"{path.name} has no essays of the group(s): {', '.join(missing)}")
    return groups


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


def has_evaluations(round_id: str, *, mode: str, s3_client: Any = None) -> bool:
    """Whether any grade is saved in the round, on this disk or (S3 mode) in S3."""
    folder = store.evaluations_dir(round_id)
    if folder.is_dir() and any(folder.glob("*.json")):
        return True
    if mode != "s3":
        return False
    try:
        target = store.s3_target()
        client = s3_client or store._default_s3_client(target.region)
        page = client.list_objects_v2(Bucket=target.bucket, Prefix=target.key(store.round_relative(round_id, "evaluations") + "/"), MaxKeys=1)
        return bool(page.get("Contents"))
    except store.StoreError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("ai evaluation: could not look for the evaluations of %s in S3 (%s)", round_id, type(exc).__name__)
        raise store.StoreError("s3") from exc


def round_exists(round_id: str, *, mode: str, s3_client: Any = None) -> bool:
    """Whether a round with this id is already there: its ``round.json`` or any saved grade, on this disk or (S3 mode) in S3.

    A folder holding only the files of an interrupted run (no ``round.json``, no grade) does not count: nothing was ever graded in it.
    """
    if store.read_round(round_id) is not None:
        return True
    if mode == "s3" and store.read_s3_json(store.round_relative(round_id, "round.json"), s3_client=s3_client) is not None:
        return True
    return has_evaluations(round_id, mode=mode, s3_client=s3_client)


def create_round(*, clients: Sequence[str] = CLIENTS, min_samples: int = DEFAULT_MIN_SAMPLES, mode: str = "local",
                 created_by: str = "", s3_client: Any = None, now: Optional[datetime] = None,
                 frame_loader: Callable[[str], pd.DataFrame] = load_frame,
                 limits_loader: Callable[[str], dict] = load_limits,
                 groups_loader: Callable[[], Dict[str, str]] = load_groups,
                 dry_run: bool = False, round_id: Optional[str] = None, selection: Optional[Selection] = None,
                 rebuild: bool = False) -> dict:
    """Create a round and make it active. Returns the ``round.json`` document.

    ``round_id`` names the round (``"v1"``); without it the next ``rNNN`` number is used. ``selection`` (``config/ai_evaluation.yaml``)
    sets X and the components; without it only ``min_samples`` applies. A round that already exists is never touched
    (``store.RoundError``). Raises ``store.RoundError`` when nothing is eligible and ``store.StoreError`` on a write that failed.
    With ``dry_run`` nothing is written and S3 is not looked at.
    With ``rebuild`` an existing round is built again (its stored data was wrong) and its files are replaced, S3 first; allowed ONLY while no grade
    is saved in it (disk or S3), otherwise ``store.RoundError`` says to create a new round and the round is not touched.

    Order (S3 mode): examples, master and ``round.json`` go to S3; each object is then checked to exist with the size sent
    (an error otherwise); the disk copy is written; and last ``active_round.json`` goes to S3 (checked) and then to the disk. A failure
    anywhere leaves the previous round active and writes no disk copy of what S3 does not have. Local mode never touches S3.
    """
    clients = tuple(str(client).upper() for client in clients)
    moment = now or store.utc_now()
    if selection is not None:
        min_samples = selection.min_samples
    if round_id is None:
        round_id = f"r{next_round_number(mode='local' if dry_run else mode, s3_client=s3_client):03d}"
    store.check_round_id(round_id)
    if not dry_run and rebuild:
        if has_evaluations(round_id, mode=mode, s3_client=s3_client):
            raise store.RoundError(f"round {round_id} already has saved evaluations: it cannot be rebuilt; create a new round (--round-id) "
                                   "and leave this one untouched")
    elif not dry_run and round_exists(round_id, mode=mode, s3_client=s3_client):
        raise store.RoundError(f"round {round_id} already exists; nothing was changed")
    groups = groups_loader()
    frames = {client: frame_loader(client) for client in clients}
    limits = {client: limits_loader(client) for client in clients}
    examples = build_examples(frames, limits, groups, min_samples=min_samples, selection=selection)
    if examples.empty:
        raise store.RoundError("no eligible reports: nothing to grade")
    root = data_root()
    counts = {client: int((examples["client"] == client).sum()) for client in clients}
    round_doc = {
        "schema_version": store.SCHEMA_VERSION,
        "round_id": round_id,
        "number": store.round_number(round_id),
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
    if rebuild:
        round_doc["rebuilt_at"] = store.iso(moment)
    if selection is not None:
        round_doc["component_selection"] = selection.as_dict()
        round_doc["selection_summary"] = summarize_selection(frames, selection)
    if dry_run:
        return round_doc

    if rebuild and has_evaluations(round_id, mode=mode, s3_client=s3_client):      # a grade arrived while the data was being built
        raise store.RoundError(f"round {round_id} received an evaluation while it was being rebuilt; nothing was changed")
    store.reset_memory()
    # The master starts with every report pending; the evaluations/ folder starts empty.
    master = store.build_master(round_id, examples[list(store.META_COLUMNS)])
    files = [
        (store.round_relative(round_id, "examples.parquet"), examples_bytes(examples), "application/octet-stream"),
        (store.master_relative(round_id), store.json_bytes(master, indent=None), store.CONTENT_TYPE),
        (store.round_relative(round_id, "round.json"), store.json_bytes(round_doc), store.CONTENT_TYPE),
    ]
    pointer = (store.active_round_relative(), store.json_bytes({"round_id": round_id, "activated_at": store.iso(moment)}), store.CONTENT_TYPE)
    if mode == "s3":
        for relative, body, content_type in files:
            store.put_s3(relative, body, s3_client=s3_client, content_type=content_type)
        _check_in_s3(files, s3_client)
    for relative, body, content_type in files:
        store.write_file(relative, body, mode="local", content_type=content_type)
    if mode == "s3":
        store.put_s3(pointer[0], pointer[1], s3_client=s3_client, content_type=pointer[2])
        _check_in_s3([pointer], s3_client)
    store.write_file(pointer[0], pointer[1], mode="local", content_type=pointer[2])
    return round_doc


def _check_in_s3(files: Sequence[tuple], s3_client: Any) -> None:
    """Every uploaded object must exist in S3 with the size that was sent; otherwise stop with an error."""
    for relative, body, _content_type in files:
        size = store.s3_object_size(relative, s3_client=s3_client)
        if size != len(body):
            logger.error("ai evaluation: %s is %s in S3 after the upload (expected %d bytes)", relative,
                         "missing" if size is None else f"{size} bytes", len(body))
            raise store.StoreError("s3", f"{relative} is not in S3 as uploaded")


def format_summary(document: dict, *, dry_run: bool = False, mode: str = "local") -> str:
    """The text the command prints: eligible reports per client and component, and what was left out and why."""
    summary = document.get("selection_summary") or {}
    lines = [("Dry run, nothing was written" if dry_run else ("Round rebuilt and active" if document.get("rebuilt_at") else "Round created and active")) + f": {document['round_id']}"
             + ("" if dry_run else f" ({'S3 and this disk' if mode == 's3' else 'this disk only'})"),
             f"X = {document['min_samples']}: a machine/component pair needs more than {document['min_samples']} samples", "",
             "Eligible reports (one pending row each in master.json):"]
    for client in document["clients"]:
        parts = (summary.get("eligible") or {}).get(client) or {}
        detail = ", ".join(f"{component} {count}" for component, count in sorted(parts.items(), key=lambda item: -item[1]))
        lines.append(f"  {client}: {document['examples_by_client'].get(client, 0)}" + (f"  ({detail})" if detail else ""))
    lines.append(f"  Total: {document['examples']}")
    if summary:
        lines += ["", "Excluded reports, by the first reason that applies (every row of the golden layer is counted once):"]
        for client in document["clients"]:
            excluded = (summary.get("excluded") or {}).get(client) or {}
            lines.append(f"  {client}: " + ("; ".join(f"{REASON_TEXT[reason]}: {excluded[reason]}" for reason in REASONS if reason in excluded) or "none"))
        lines += ["", "Alerta / Anormal reports left out because their component is not in the list (name: reports):"]
        for client in document["clients"]:
            names = (summary.get("left_out_components") or {}).get(client) or {}
            ranked = sorted(names.items(), key=lambda item: (-item[1], item[0]))
            more = f", ... and {len(ranked) - LEFT_OUT_SHOWN} more names (all of them are in round.json)" if len(ranked) > LEFT_OUT_SHOWN else ""
            lines.append(f"  {client}: " + (", ".join(f"{name}: {count}" for name, count in ranked[:LEFT_OUT_SHOWN]) + more or "none"))
    return "\n".join(lines)

"""Read the immutable EMIN historical-analysis bundle synced with dashboard data.

Selection follows the handoff ("Sincronización y selección del paquete"):

* every ISO-week folder holds a ``latest.json`` pointer; candidates are ordered by ``published_at`` as an
  instant, newest first;
* the four files of a candidate are resolved from the pointer's folder, must all declare the same run, and
  are validated before the run becomes active (a half-synced publication is never shown);
* the pointer, ``manifest.dashboard_contract`` and ``dashboard.contract`` must all be
  ``coddi.emin.historical-dashboard.v5``; the Beta view also needs ``beta_report.version = 1`` and the same
  units in ``beta_report.rows``, ``beta_report.units`` and ``manifest.units``;
* when the newest candidate fails, the next complete and compatible one is used (so the last compatible
  delivery stays active) and every skipped candidate is logged with its run, the contract read and the
  missing or invalid file;
* the cache is indexed by run, so data, references and cache of one publication stay together.
"""

from __future__ import annotations

import json
import gzip
import logging
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from src.data.catalog import dashboard_data_root

logger = logging.getLogger(__name__)

SUPPORTED_CONTRACT = "coddi.emin.historical-dashboard.v5"
_RUN_PATTERN = re.compile(r"^[0-9]{8}T[0-9]{4}[+-][0-9]{4}-[0-9a-f]{64}$")
_WEEK_PATTERN = re.compile(r"^[0-9]{4}-W[0-9]{2}$")
_REQUIRED_FILES = ("manifest.json", "daily.json", "observed.json", "dashboard.json.gz")
_REQUIRED_DAILY_FIELDS = {"cutoff", "day", "unit", "rank", "points", "has_observation"}
_BETA_STATUSES = {"worsened", "stable", "improved", "insufficient"}
_CACHED_RUNS = 2  # a run holds the whole package in memory; two cover "selected" plus "previous"


class InvalidHistoricalBundle(ValueError):
    """The EMIN package is missing, synthetic, or does not match its contract.

    ``file`` names the missing or invalid file and ``contract`` the contract that was read, so the
    sync log can say what failed.
    """

    def __init__(self, message: str, *, file: Optional[str] = None, contract: Optional[str] = None):
        super().__init__(message)
        self.file = file
        self.contract = contract


@dataclass(frozen=True)
class EminHistoricalBundle:
    """Validated, immutable package data for the EMIN historical page."""

    run: str
    manifest: dict[str, Any]
    daily: tuple[dict[str, Any], ...]
    observed: tuple[dict[str, Any], ...]
    dashboard: dict[str, Any]
    pointer: dict[str, Any] = field(default_factory=dict)
    beta_error: Optional[str] = None

    @property
    def contract(self) -> Optional[str]:
        return self.manifest.get("dashboard_contract")

    @property
    def published_at(self) -> Optional[str]:
        return self.pointer.get("published_at")

    @property
    def beta_report(self) -> Optional[dict]:
        """The Beta block, or ``None`` when it is absent or did not pass validation for this run."""
        return None if self.beta_error else self.dashboard.get("beta_report")


@dataclass(frozen=True)
class SkippedCandidate:
    """A candidate newer than the selected delivery that could not be used."""

    run: Optional[str]
    week: str
    published_at: Optional[str]
    contract: Optional[str]
    file: Optional[str]
    reason: str


@dataclass(frozen=True)
class EminSelection:
    """The delivery actually opened plus the newer candidates that were skipped (fallback)."""

    bundle: EminHistoricalBundle
    skipped: tuple[SkippedCandidate, ...] = ()

    @property
    def fallback(self) -> bool:
        return bool(self.skipped)


@dataclass(frozen=True)
class _Candidate:
    folder: Path
    week: str
    pointer: Optional[dict]
    published: Optional[datetime]
    error: Optional[InvalidHistoricalBundle] = None


def parse_instant(value: Any) -> datetime:
    """``published_at`` as an instant (a value without an offset is read as UTC)."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("published_at is missing")
    text = value.strip()
    parsed = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _read_candidates(published: Path) -> list[_Candidate]:
    candidates = []
    for folder in published.iterdir():
        if not folder.is_dir() or not _WEEK_PATTERN.fullmatch(folder.name):
            continue
        try:
            pointer = json.loads((folder / "latest.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, json.JSONDecodeError):
            candidates.append(_Candidate(folder, folder.name, None, None, InvalidHistoricalBundle(
                "El puntero del paquete EMIN no se puede leer", file="latest.json")))
            continue
        if not isinstance(pointer, dict) or pointer.get("week_year_iso") != folder.name:
            candidates.append(_Candidate(folder, folder.name, None, None, InvalidHistoricalBundle(
                "El puntero del paquete EMIN no corresponde a su semana", file="latest.json")))
            continue
        try:
            instant = parse_instant(pointer.get("published_at"))
        except ValueError:
            instant = None  # reported by the selection, after the run and the files are checked
        error = None
        candidates.append(_Candidate(folder, folder.name, pointer, instant, error))
    # Newest instant first; candidates without a readable date go last, in a stable order.
    floor = datetime.min.replace(tzinfo=timezone.utc)
    candidates.sort(key=lambda item: (item.published or floor, item.week), reverse=True)
    return candidates


def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _check_pointer(candidate: _Candidate) -> tuple[str, tuple[str, ...]]:
    """Run name and file names of a candidate, or the reason it cannot be used (nothing is read yet)."""
    pointer = candidate.pointer or {}
    contract = _text(pointer.get("contract"))
    run = pointer.get("run")
    if not isinstance(run, str) or not _RUN_PATTERN.fullmatch(run):
        raise InvalidHistoricalBundle("El identificador del paquete EMIN no es válido", file="latest.json",
                                      contract=contract)
    files = pointer.get("files")
    if not isinstance(files, dict) or any(
        not isinstance(files.get(name), str) or files[name] != f"{run}--{name}" for name in _REQUIRED_FILES
    ):
        raise InvalidHistoricalBundle("El puntero no declara los archivos del paquete EMIN", file="latest.json",
                                      contract=contract)
    if contract != SUPPORTED_CONTRACT:
        raise InvalidHistoricalBundle("El puntero del paquete EMIN no declara el contrato compatible",
                                      file="latest.json", contract=contract)
    if candidate.published is None:
        raise InvalidHistoricalBundle("El puntero del paquete EMIN no declara una fecha de publicación válida",
                                      file="latest.json", contract=contract)
    return run, tuple(files[name] for name in _REQUIRED_FILES)


def select_emin_historical(
    data_root: str | Path | None = None,
    run_name: str | None = None,
) -> EminSelection:
    """Open the newest complete, compatible delivery below ``data/fleet_history/golden/emin``.

    With ``run_name`` only that run is considered (a screen keeps the run it opened). Without it, candidates
    are tried newest first and each failure is logged and skipped. If no candidate has a valid Beta block,
    the newest one that is otherwise compatible is returned with ``bundle.beta_error`` set, so the page can
    say the Beta report is not in this delivery.
    """
    root = dashboard_data_root(data_root)
    published = (root / "fleet_history" / "golden" / "emin").resolve()
    try:
        candidates = _read_candidates(published)
    except FileNotFoundError:
        raise FileNotFoundError("No se encontró un paquete histórico EMIN sincronizado") from None
    except OSError as exc:
        raise InvalidHistoricalBundle("No se pueden revisar los paquetes EMIN sincronizados") from exc

    if run_name is not None:
        if not isinstance(run_name, str) or not _RUN_PATTERN.fullmatch(run_name):
            raise InvalidHistoricalBundle("El identificador del paquete EMIN no es válido")
        candidates = [item for item in candidates if (item.pointer or {}).get("run") == run_name]
    if not candidates:
        raise FileNotFoundError("No se encontró el paquete histórico EMIN seleccionado")

    skipped: list[SkippedCandidate] = []
    failures: list[InvalidHistoricalBundle] = []
    beta_fallback: Optional[tuple[EminHistoricalBundle, int]] = None
    for candidate in candidates:
        pointer = candidate.pointer or {}
        try:
            if candidate.error:
                raise candidate.error
            run, files = _check_pointer(candidate)
            signatures = tuple(
                (candidate.folder / name).stat().st_mtime_ns if (candidate.folder / name).is_file() else -1
                for name in files
            )
            for name, signature in zip(files, signatures):
                if signature < 0:
                    raise InvalidHistoricalBundle(
                        "El paquete EMIN no tiene todos sus archivos", file=name, contract=_text(pointer.get("contract")))
            bundle = replace(_load_run_cached(str(candidate.folder), run, files, signatures), pointer=pointer)
        except InvalidHistoricalBundle as exc:
            failures.append(exc)
            skipped.append(SkippedCandidate(_text(pointer.get("run")), candidate.week, _text(pointer.get("published_at")),
                                            exc.contract or _text(pointer.get("contract")), exc.file, str(exc)))
            logger.warning("EMIN historical delivery skipped: run=%s contract=%s file=%s reason=%s",
                           pointer.get("run"), exc.contract or pointer.get("contract"), exc.file, exc)
            continue
        if bundle.beta_error:
            skipped.append(SkippedCandidate(run, candidate.week, _text(pointer.get("published_at")), bundle.contract,
                                            "dashboard.json.gz", bundle.beta_error))
            logger.warning("EMIN historical delivery has no valid Beta block: run=%s contract=%s file=%s reason=%s",
                           run, bundle.contract, "dashboard.json.gz", bundle.beta_error)
            if beta_fallback is None:
                beta_fallback = (bundle, len(skipped) - 1)
            continue
        return EminSelection(bundle, tuple(skipped))
    if beta_fallback is not None:
        bundle, index = beta_fallback
        return EminSelection(bundle, tuple(skipped[:index]))
    raise failures[0]


def read_week_pointer(week: str, data_root: str | Path | None = None) -> Optional[dict]:
    """The ``latest.json`` of one ISO week as published, read from disk right now; ``None`` when the week has none or it
    cannot be read. Nothing is validated here (``load_week_package`` does)."""
    if not isinstance(week, str) or not _WEEK_PATTERN.fullmatch(week):
        return None
    path = dashboard_data_root(data_root) / "fleet_history" / "golden" / "emin" / week / "latest.json"
    try:
        pointer = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return pointer if isinstance(pointer, dict) else None


def load_week_package(week: str, data_root: str | Path | None = None) -> EminHistoricalBundle:
    """The delivery that ``<ISO week>/latest.json`` points to, read straight from disk and NOT cached: the e-mails use
    it at send time, when a file can have been synced a minute ago. The pointer, its run and contract, the four files
    of the run and the Beta block are checked as in :func:`select_emin_historical`.

    Raises ``FileNotFoundError`` when the week has no pointer and :class:`InvalidHistoricalBundle` when the delivery is
    not usable. ``bundle.beta_error`` is set (not raised) when only the Beta block is unusable."""
    if not isinstance(week, str) or not _WEEK_PATTERN.fullmatch(week):
        raise InvalidHistoricalBundle("La semana del paquete EMIN no es válida")
    folder = dashboard_data_root(data_root) / "fleet_history" / "golden" / "emin" / week
    pointer = read_week_pointer(week, data_root)
    if pointer is None:
        if not (folder / "latest.json").is_file():
            raise FileNotFoundError(f"No hay un paquete histórico EMIN publicado para {week}")
        raise InvalidHistoricalBundle("El puntero del paquete EMIN no se puede leer", file="latest.json")
    if pointer.get("week_year_iso") != week:
        raise InvalidHistoricalBundle("El puntero del paquete EMIN no corresponde a su semana", file="latest.json")
    try:
        instant = parse_instant(pointer.get("published_at"))
    except ValueError:
        instant = None
    candidate = _Candidate(folder, week, pointer, instant, None)
    run, files = _check_pointer(candidate)
    signatures = []
    for name in files:
        path = folder / name
        if not path.is_file():
            raise InvalidHistoricalBundle("El paquete EMIN no tiene todos sus archivos", file=name,
                                          contract=_text(pointer.get("contract")))
        signatures.append(path.stat().st_mtime_ns)
    return replace(_load_run.__wrapped__(str(folder), run, files, tuple(signatures)), pointer=pointer)


@dataclass(frozen=True)
class PublishedRun:
    """One weekly delivery as its ``latest.json`` pointer declares it (nothing of the package has been read)."""

    week: str
    run: str
    published_at: datetime


def list_published_runs(data_root: str | Path | None = None) -> list[PublishedRun]:
    """The weekly deliveries below ``data/fleet_history/golden/emin`` whose pointer names a run and a publication
    instant, OLDEST published first. Used to replay the past: "the newest delivery published at or before ``T``" is
    the last entry with ``published_at <= T``; open it with ``select_emin_historical(data_root, run)``. A folder whose
    pointer cannot be read is left out here (``select_emin_historical`` is what reports and skips broken ones)."""
    root = dashboard_data_root(data_root)
    published = (root / "fleet_history" / "golden" / "emin").resolve()
    try:
        candidates = _read_candidates(published)
    except FileNotFoundError:
        raise FileNotFoundError("No se encontró un paquete histórico EMIN sincronizado") from None
    runs = [PublishedRun(item.week, str((item.pointer or {}).get("run")), item.published) for item in candidates
            if item.pointer and item.published is not None and isinstance((item.pointer or {}).get("run"), str)]
    return sorted(runs, key=lambda run: (run.published_at, run.week))


def load_emin_historical_bundle(
    data_root: str | Path | None = None,
    run_name: str | None = None,
) -> EminHistoricalBundle:
    """The bundle of the delivery `select_emin_historical` opens."""
    return select_emin_historical(data_root, run_name).bundle


_FAILED: dict[tuple, InvalidHistoricalBundle] = {}


def _load_run_cached(run_path: str, run_name: str, files: tuple[str, ...], signatures: tuple[int, ...]) -> EminHistoricalBundle:
    """Load one run once per (run, file signatures). A run that failed is remembered under the same key, so
    a broken newest delivery is not parsed again on every callback; a re-synced file changes the key."""
    key = (run_path, run_name, files, signatures)
    if key in _FAILED:
        raise _FAILED[key]
    try:
        return _load_run(run_path, run_name, files, signatures)
    except InvalidHistoricalBundle as exc:
        _FAILED.clear() if len(_FAILED) > 32 else None
        _FAILED[key] = exc
        raise


@lru_cache(maxsize=_CACHED_RUNS)
def _load_run(run_path: str, run_name: str, files: tuple[str, ...], signatures: tuple[int, ...]) -> EminHistoricalBundle:
    folder = Path(run_path)
    manifest_path, daily_path, observed_path, dashboard_path = (folder / name for name in files)
    names = dict(zip(_REQUIRED_FILES, files))

    def read(label, reader):
        try:
            return reader()
        except (OSError, json.JSONDecodeError, UnicodeDecodeError, EOFError) as exc:
            raise InvalidHistoricalBundle("Un archivo del paquete EMIN no se puede leer", file=names[label]) from exc

    manifest = read("manifest.json", lambda: json.loads(manifest_path.read_text(encoding="utf-8")))
    contract = _text(manifest.get("dashboard_contract")) if isinstance(manifest, dict) else None
    try:
        daily = read("daily.json", lambda: json.loads(daily_path.read_text(encoding="utf-8")))
        observed = read("observed.json", lambda: json.loads(observed_path.read_text(encoding="utf-8")))

        def read_dashboard():
            with gzip.open(dashboard_path, "rt", encoding="utf-8") as stream:
                return json.load(stream)

        dashboard = read("dashboard.json.gz", read_dashboard)
    except InvalidHistoricalBundle as exc:
        exc.contract = contract
        raise

    def invalid(message, file):
        return InvalidHistoricalBundle(message, file=names[file], contract=contract)

    if not isinstance(manifest, dict) or manifest.get("synthetic") is not False:
        raise invalid("El dashboard solo muestra paquetes EMIN observados", "manifest.json")
    if contract != SUPPORTED_CONTRACT:
        raise invalid("Las vistas precalculadas del dashboard no coinciden con el contrato EMIN", "manifest.json")
    if not isinstance(dashboard, dict) or dashboard.get("contract") != contract:
        raise invalid("Las vistas precalculadas del dashboard no coinciden con el contrato EMIN", "dashboard.json.gz")
    if not isinstance(daily, list):
        raise invalid("El paquete EMIN tiene una estructura inválida", "daily.json")
    if not isinstance(observed, list):
        raise invalid("El paquete EMIN tiene una estructura inválida", "observed.json")
    for row in daily:
        if not isinstance(row, dict) or not _REQUIRED_DAILY_FIELDS <= row.keys():
            raise invalid("El ranking diario no coincide con el contrato EMIN", "daily.json")
        if not isinstance(row["day"], str) or not isinstance(row["unit"], str):
            raise invalid("El ranking diario contiene fechas o equipos inválidos", "daily.json")
        if not isinstance(row.get("event_groups", []), list):
            raise invalid("Los grupos de eventos del paquete EMIN son inválidos", "daily.json")
    if any(not isinstance(row, dict) for row in observed):
        raise invalid("La evidencia observada del paquete EMIN es inválida", "observed.json")

    beta_error = _check_beta(dashboard, manifest, run_name)

    # Resolve package row references only. Scoring, classification and aggregation are
    # already materialized by the producer and are never recomputed in the dashboard. An id that
    # points outside its list is left out and logged with the run, the unit and the id.
    def resolve(rows, ids, unit, kind):
        resolved = []
        for index in ids:
            if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(rows):
                resolved.append(rows[index])
            else:
                logger.warning("EMIN id not resolved, omitted from the screen: run=%s unit=%s kind=%s id=%s",
                               run_name, unit, kind, index)
        return resolved

    for cutoff, fleet_view in dashboard.get("fleet", {}).items():
        row_ids = fleet_view.get("row_ids")
        if isinstance(row_ids, list):
            fleet_view["rows"] = resolve(daily, row_ids, f"fleet@{cutoff}", "row_ids")
        group_ids = fleet_view.get("group_row_ids")
        if isinstance(group_ids, dict):
            fleet_view["groups"] = {group: resolve(daily, indexes, f"fleet@{cutoff}", f"group_row_ids/{group}")
                                    for group, indexes in group_ids.items() if isinstance(indexes, list)}
    for unit, unit_view in dashboard.get("units", {}).items():
        daily_ids, evidence_ids = unit_view.get("daily_ids"), unit_view.get("evidence_ids")
        if isinstance(daily_ids, list):
            unit_view["daily"] = resolve(daily, daily_ids, unit, "daily_ids")
        if isinstance(evidence_ids, list):
            unit_view["evidence"] = resolve(observed, evidence_ids, unit, "evidence_ids")
        for selected in unit_view.get("by_cutoff", {}).values():
            trend_ids = selected.get("trend_ids") if isinstance(selected, dict) else None
            if isinstance(trend_ids, list):
                selected["trend"] = resolve(daily, trend_ids, unit, "trend_ids")
    if beta_error is None:
        dashboard["beta_report"]["_run"] = run_name
        # What the manifest says about the online inputs, for the "Vigencia y cobertura" element (read as published).
        online = manifest.get("online") if isinstance(manifest.get("online"), dict) else {}
        dashboard["beta_report"]["_online"] = {"unconfigured": list(online.get("unconfigured") or []),
                                               "evidence_as_of": online.get("evidence_as_of")}

    return EminHistoricalBundle(
        run=run_name,
        manifest=manifest,
        daily=tuple(daily),
        observed=tuple(observed),
        dashboard=dashboard,
        beta_error=beta_error,
    )


def _check_beta(dashboard: dict, manifest: dict, run_name: str) -> Optional[str]:
    """``None`` when the Beta block is usable; otherwise why it is not (the rest of the package still is).

    An invalid ``condition_model`` does not invalidate the Beta report: the model is dropped (logged) and
    the sections that need it say "Modelo de condiciones no disponible en este corte."
    """
    report = dashboard.get("beta_report")
    if report is None:
        return "El paquete no incluye el informe Beta"
    try:
        _validate_beta_report(report, dashboard.get("metadata", {}))
        _validate_beta_units(report, manifest)
    except InvalidHistoricalBundle as exc:
        return str(exc)
    condition_model = report.get("condition_model")
    try:
        if condition_model is not None:
            _validate_condition_model(condition_model, manifest.get("condition_model"), report)
            _check_provenance_version(condition_model, run_name)
        elif manifest.get("condition_model") is not None:
            raise InvalidHistoricalBundle("El manifiesto declara un modelo de condición que no está en las vistas")
    except InvalidHistoricalBundle as exc:
        logger.warning("EMIN condition model dropped: run=%s contract=%s file=%s reason=%s",
                       run_name, dashboard.get("contract"), "dashboard.json.gz", exc)
        report["condition_model"] = None
    return None


def _validate_beta_units(report: dict, manifest: dict) -> None:
    """The same units in ``beta_report.rows``, ``beta_report.units`` and ``manifest.units``."""
    error = "Los equipos del informe Beta no coinciden con los del manifiesto"
    rows = [row.get("unit") for row in report["rows"] if isinstance(row, dict)]
    row_units = set(rows)
    declared = manifest.get("units")
    if len(rows) != len(row_units) or row_units != set(report["units"]):
        raise InvalidHistoricalBundle(error)
    if isinstance(declared, list):
        if set(declared) != row_units:
            raise InvalidHistoricalBundle(error)
    elif type(declared) is not int or declared != len(row_units):
        raise InvalidHistoricalBundle(error)


def clear_emin_historical_cache() -> None:
    """Clear the package cache; exposed for deterministic unit tests."""
    _load_run.cache_clear()
    _FAILED.clear()


def _validate_beta_report(report, metadata):
    error = "El informe Beta de EMIN no coincide con su contrato"
    if not isinstance(report, dict) or report.get("version") != 1:
        raise InvalidHistoricalBundle(error)
    cutoff, counts = report.get("cutoff"), report.get("counts")
    if (
        not isinstance(cutoff, dict) or not _WEEK_PATTERN.fullmatch(str(cutoff.get("week")))
        or not isinstance(cutoff.get("complete"), bool)
        or not isinstance(counts, dict) or set(counts) != _BETA_STATUSES
        or any(not isinstance(count, int) or count < 0 for count in counts.values())
        or not isinstance(report.get("methodology"), str)
        or not isinstance(report.get("rows"), list) or not isinstance(report.get("units"), dict)
        or not isinstance(metadata, dict) or not isinstance(metadata.get("variation_stability_tolerance"), (int, float))
    ):
        raise InvalidHistoricalBundle(error)
    if any(not isinstance(report.get(key), list) or not all(isinstance(item, str) for item in report[key])
           for key in ("domains", "groups")):
        raise InvalidHistoricalBundle(error)
    try:
        start = date.fromisoformat(report["start"])
        end = date.fromisoformat(cutoff["cutoff"])
        if start > end or sum(counts.values()) != len(report["rows"]):
            raise ValueError
        scoped = "analysis_start" in report
        if scoped and (date.fromisoformat(report["analysis_start"]) != start or start != date(2024, 1, 1)):
            raise ValueError
        scoring_counts = report.get("scoring_coverage")
        if scoring_counts is not None and (
            report.get("scoring_review_version") != 1 or not isinstance(scoring_counts, dict)
            or set(scoring_counts) != {"verified", "preliminary", "insufficient"}
            or any(type(value) is not int or value < 0 for value in scoring_counts.values())
            or sum(scoring_counts.values()) != len(report["rows"])
        ):
            raise ValueError
        weekly_order = report.get("weekly_review_order")
        if weekly_order is not None:
            candidates = {row["unit"] for row in report["rows"] if row["scoring_review"]["finding_id"] is not None}
            if (report.get("scoring_review_version") != 1 or not isinstance(weekly_order, list)
                    or len(weekly_order) != len(candidates) or set(weekly_order) != candidates):
                raise ValueError
        for row in report["rows"]:
            unit = report["units"][row["unit"]]
            comparison = row["comparison"]
            if (comparison["status"] not in _BETA_STATUSES
                    or not isinstance(comparison["missing"], list)
                    or not isinstance(row["domains"], dict) or not isinstance(row["groups"], list)
                    or not all(isinstance(unit[key], list) for key in ("records", "headline", "oil", "timeline"))):
                raise ValueError
            if report.get("scoring_review_version") == 1:
                review = row["scoring_review"]
                coverage = review["coverage"]
                finding = review["finding_id"]
                if (coverage["state"] not in {"verified", "preliminary", "insufficient"}
                        or review["level"] not in {"high", "low", None}
                        or any(type(coverage[key]) is not int or coverage[key] < 0
                               for key in ("verified_current_days", "verified_prior_weeks"))
                        or (finding is not None and (type(finding) is not int or not any(
                            record["id"] == finding and record["week"] == cutoff["week"]
                            for record in unit["records"])))):
                    raise ValueError
                history = review.get("finding_history")
                if history is not None:
                    weeks, oil, safety, both = (history[key] for key in ("weeks", "oil_weeks", "safety_weeks", "both_weeks"))
                    latest = history["latest_week"]
                    if (any(type(value) is not int or value < 0 for value in (weeks, oil, safety, both))
                            or both > min(oil, safety) or weeks != oil + safety - both
                            or (weeks == 0 and latest is not None)
                            or (weeks > 0 and (not _WEEK_PATTERN.fullmatch(str(latest)) or latest > cutoff["week"]))):
                        raise ValueError
            if scoped and not isinstance(unit["milestone_ids"], list):
                raise ValueError
    except (KeyError, ValueError, TypeError):
        raise InvalidHistoricalBundle(error) from None


_OPTIONAL_PROVENANCE_DIGESTS = frozenset({"source_columns_sha256", "base_package_manifest_sha256"})


PROVENANCE_VERSION = 2


def _check_provenance_version(model: dict, run_name: str) -> None:
    """``provenance_version`` is 2 in the current delivery. Absent (an older run) is accepted; any other value loads
    the model as it is and logs a warning."""
    version = model.get("provenance_version", (model.get("provenance") or {}).get("provenance_version"))
    if version is not None and version != PROVENANCE_VERSION:
        logger.warning("EMIN condition model provenance_version=%r, expected %d: loaded as is; run=%s",
                       version, PROVENANCE_VERSION, run_name)


class _ProvenanceMismatch(InvalidHistoricalBundle):
    """A required provenance field disagrees with the manifest or the package cut; the message says which one."""

    def __init__(self, field: str, expected, found):
        super().__init__(f"El modelo de condición EMIN no coincide con su contrato: provenance.{field} "
                         f"esperado {expected!r}, encontrado {found!r}")
        self.field = field


def _validate_condition_model(model, manifest_model, report):
    error = "El modelo de condición EMIN no coincide con su contrato"
    try:
        if (not isinstance(model, dict) or model.get("version") != 2
                or type(model.get("threshold")) is not int or model["threshold"] < 2
                or type(model.get("alert_threshold")) is not int
                or not 1 <= model["alert_threshold"] < model["threshold"]
                or not isinstance(model.get("rows"), list)
                or not isinstance(model.get("provenance"), dict)
                or not isinstance(manifest_model, dict)):
            raise ValueError
        provenance = model["provenance"]
        # Required: run_id / sha256 / manifest_sha256 must agree with the alert-input entry of the manifest and the
        # cutoff with the package cut. The log names the field, the expected value and the one found. Optional (checked
        # only when present, never a reason to drop the model): the base_package_* fields (a materialised base package
        # that the direct capture does not produce), preview, source_columns_sha256, provenance_version,
        # detail_version, history_basis, manifest_version.
        for field in ("run_id", "sha256", "manifest_sha256", "cutoff"):
            if provenance.get(field) != manifest_model.get(field):
                raise _ProvenanceMismatch(field, manifest_model.get(field), provenance.get(field))
        if provenance.get("cutoff") != report["cutoff"]["cutoff"]:
            raise _ProvenanceMismatch("cutoff", report["cutoff"]["cutoff"], provenance.get("cutoff"))
        if "base_package_run" in provenance and provenance["base_package_run"] != manifest_model.get("base_package_run"):
            raise _ProvenanceMismatch("base_package_run", manifest_model.get("base_package_run"),
                                      provenance["base_package_run"])
        for field in ("sha256", "manifest_sha256", "source_columns_sha256", "base_package_manifest_sha256"):
            digest = provenance.get(field)
            if digest is None and field in _OPTIONAL_PROVENANCE_DIGESTS:
                continue
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError
        if (type(provenance.get("alerts_rows")) is not int or provenance["alerts_rows"] < 0
                or not isinstance(provenance.get("coverage_limitations"), list)
                or (provenance.get("preview") is not None and not isinstance(provenance["preview"], bool))
                or provenance.get("cutoff") != report["cutoff"]["cutoff"]):
            raise ValueError
        base_hashes = provenance.get("base_package_files_sha256")
        if base_hashes is not None and (
                not isinstance(base_hashes, dict)
                or set(base_hashes) != {"daily.json", "observed.json", "dashboard.json.gz"}
                or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                       for value in base_hashes.values())):
            raise ValueError
        expected_units = {row["unit"] for row in report["rows"]}
        rows = model["rows"]
        units = [row.get("unit") for row in rows if isinstance(row, dict)]
        if len(rows) != len(units) or len(set(units)) != len(units) or set(units) != expected_units:
            raise ValueError
        cutoff = date.fromisoformat(report["cutoff"]["cutoff"])
        for row in rows:
            current = row.get("current")
            if current is not None:
                if (not isinstance(current, dict)
                        or current.get("level") not in {"clear", "monitor", "alert", "critical"}
                        or current.get("movement") not in _BETA_STATUSES
                        or (current.get("points") is not None and
                            (not isinstance(current["points"], (int, float)) or current["points"] < 0))
                        or not isinstance(current.get("changes"), list)
                        or not isinstance(current.get("active"), list)):
                    raise ValueError
            if (row.get("historical_points") is not None
                    and (not isinstance(row["historical_points"], (int, float)) or row["historical_points"] < 0)):
                raise ValueError
            if not isinstance(row.get("weeks"), list) or not isinstance(row.get("source_dates"), dict):
                raise ValueError
            for day in row["source_dates"].values():
                if day is not None and date.fromisoformat(day) > cutoff:
                    raise ValueError
            for week in row["weeks"]:
                if (not isinstance(week, dict) or not _WEEK_PATTERN.fullmatch(str(week.get("week")))
                        or week["week"] > report["cutoff"]["week"]
                        or (week.get("points") is not None and
                            (not isinstance(week["points"], (int, float)) or week["points"] < 0))):
                    raise ValueError
        classification = model.get("classification")
        if classification is not None:
            if (not isinstance(classification, dict)
                    or any(type(classification.get(key)) is not int or classification[key] < 0
                           for key in ("alerts_scored", "alerts_not_scored", "other_source_signals"))
                    or not isinstance(classification.get("alerts_by_domain_group"), dict)
                    or any(type(value) is not int or value < 0
                           for value in classification["alerts_by_domain_group"].values())):
                raise ValueError
    except _ProvenanceMismatch:
        raise  # names the field, the expected value and the one found
    except (KeyError, ValueError, TypeError, OverflowError):
        raise InvalidHistoricalBundle(error) from None

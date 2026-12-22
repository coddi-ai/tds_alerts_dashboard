"""
Readers for the Predictive Data Contract v2.0 (long-format Parquet, local
mirror at data/{tecnica}/golden/{cliente}/{componente}/{tabla}/year=/week=/).

See documentation/predictive/predictive_data_contracts.md for the full
contract. This module only reads the local mirror - no live S3/AWS client
is created here, matching the contract's "no runtime S3 dependency" rule.

Partitions are read file by file (newest year=/week= folder first) rather than
through pyarrow.dataset, as the former telemetry loaders of src/data/loaders.py did.
"""

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

import pandas as pd
import pyarrow.parquet as pq

from src.utils.logger import get_logger
from src.utils.file_utils import safe_read_parquet
from src.data import unit_filter
from src.data.catalog import dashboard_data_root

logger = get_logger(__name__)

_DEFAULT_WEEKS = 13  # ~91 days of available weekly partitions


@dataclass(frozen=True)
class ComponentAvailability:
    """Per-table existence for one client/component under the new layout."""
    risk_scores: bool = False
    unit_status_summary: bool = False
    cumulative_risk_curve: bool = False
    signal_daily_status: bool = False
    mode_failure_analisis: bool = False
    unit_failure_analisis: bool = False


# ── Path resolution ────────────────────────────────────────────────────────

def _predictive_root(client: str) -> Path:
    return dashboard_data_root() / "predictive" / "golden" / (client or "").lower()


def _telemetry_root(client: str) -> Path:
    return dashboard_data_root() / "telemetry" / "golden" / (client or "").lower()


def risk_scores_base_path(client: str, component: str) -> Path:
    return _predictive_root(client) / component / "risk_scores"


def unit_status_summary_base_path(client: str, component: str) -> Path:
    return _predictive_root(client) / component / "unit_status_summary"


def cumulative_risk_curve_base_path(client: str, component: str) -> Path:
    return _predictive_root(client) / component / "cumulative_risk_curve"


def mode_failure_analisis_base_path(client: str, component: str) -> Path:
    return _predictive_root(client) / component / "mode_failure_analisis"


def unit_failure_analisis_base_path(client: str, component: str) -> Path:
    return _predictive_root(client) / component / "unit_failure_analisis"


def signal_daily_status_base_path(client: str, component: str) -> Path:
    return _telemetry_root(client) / component / "signal_daily_status"


# ── Discovery (Change 1: single shared discovery function) ────────────────

def _has_partitions(base: Path) -> bool:
    if not base.is_dir():
        return False
    return any(base.glob("year=*/week=*"))


@lru_cache(maxsize=16)
def _discover_predictive_layout_cached(client: str, root_mtime_ns: int) -> dict:
    root = _predictive_root(client)
    layout = {}
    if not root.is_dir():
        return layout
    for entry in sorted(root.iterdir()):
        if entry.is_dir():
            component = entry.name
            layout[component] = ComponentAvailability(
                risk_scores=_has_partitions(entry / "risk_scores"),
                unit_status_summary=_has_partitions(entry / "unit_status_summary"),
                cumulative_risk_curve=_has_partitions(entry / "cumulative_risk_curve"),
                signal_daily_status=_has_partitions(
                    _telemetry_root(client) / component / "signal_daily_status"
                ),
                mode_failure_analisis=_has_partitions(entry / "mode_failure_analisis"),
                unit_failure_analisis=_has_partitions(entry / "unit_failure_analisis"),
            )
    return layout


def discover_predictive_layout(client: str) -> dict:
    """Per-component table availability for `client`.

    This is the single shared discovery function (Change 1) - callers don't
    scan `data/predictive/golden/{client}/` themselves. Cached
    until the client's predictive root directory changes (new component
    materialized/removed).
    """
    root = _predictive_root(client)
    if not root.exists():
        return {}
    try:
        root_mtime_ns = root.stat().st_mtime_ns
    except OSError:
        return {}
    return _discover_predictive_layout_cached((client or "").lower(), root_mtime_ns)


# ── Partition listing / reading (risk_scores, unit_status_summary, signal_daily_status) ──

def _list_week_partitions(base: Path) -> list:
    """All (year, week, path) partitions under `base`, sorted ascending."""
    if not base.is_dir():
        return []
    partitions = []
    for year_dir in base.glob("year=*"):
        if not year_dir.is_dir():
            continue
        try:
            year = int(year_dir.name.split("=", 1)[1])
        except (IndexError, ValueError):
            continue
        for week_dir in year_dir.glob("week=*"):
            if not week_dir.is_dir():
                continue
            try:
                week = int(week_dir.name.split("=", 1)[1])
            except (IndexError, ValueError):
                continue
            partitions.append((year, week, week_dir))
    partitions.sort(key=lambda item: (item[0], item[1]))
    return partitions


def _partition_generation(path: Path) -> tuple:
    """Lightweight (mtime_ns, size) cache key for one partition directory."""
    files = tuple(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else ()
    if not files:
        return 0, 0
    stats = tuple(p.stat() for p in files)
    return max(s.st_mtime_ns for s in stats), sum(s.st_size for s in stats)


@lru_cache(maxsize=64)
def _read_partition_cached(path: str, mtime_ns: int, size: int) -> pd.DataFrame:
    df = safe_read_parquet(Path(path))
    if "Fecha" in df.columns:
        df["Fecha"] = pd.to_datetime(df["Fecha"])
    return df


def _read_partition(path: Path) -> pd.DataFrame:
    mtime_ns, size = _partition_generation(path)
    return _read_partition_cached(str(path), mtime_ns, size).copy(deep=True)


def read_latest_partition(base: Path) -> pd.DataFrame:
    """Read only the most recent (year, week) partition under `base`.

    Used for `unit_status_summary` (one row per unit per run - only the
    latest run matters). A stalled/skipped upstream run does not mean "no
    data", it means "use the last partition that IS present".
    """
    partitions = _list_week_partitions(base)
    if not partitions:
        return pd.DataFrame()
    _, _, path = partitions[-1]
    return _read_partition(path)


def read_last_n_weeks(base: Path, n: int = _DEFAULT_WEEKS) -> pd.DataFrame:
    """Read and concatenate the last `n` available week partitions under `base`.

    Used for `risk_scores`/`signal_daily_status`, which need history. Reads
    only the listed partitions (never a full-dataset scan), each cached
    independently so a sliding window mostly hits cache.
    """
    partitions = _list_week_partitions(base)[-n:]
    if not partitions:
        return pd.DataFrame()
    frames = [_read_partition(path) for _, _, path in partitions]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def _generation_for_last_n_weeks(base: Path, n: int = _DEFAULT_WEEKS) -> tuple:
    partitions = _list_week_partitions(base)[-n:]
    if not partitions:
        return 0, 0
    gens = [_partition_generation(p) for _, _, p in partitions]
    return max(g[0] for g in gens), sum(g[1] for g in gens)


# ── High-level table readers ────────────────────────────────────────────────

@unit_filter.scoped("Unit")
def load_risk_scores(client: str, component: str) -> pd.DataFrame:
    return read_last_n_weeks(risk_scores_base_path(client, component))


def iter_unit_status_snapshots(client: str, component: str):
    """The weekly ``unit_status_summary`` snapshots of a component, NEWEST first, as ``(year, week, frame)``.

    For replaying the past (the follow-up data pipeline asks "which snapshot was the newest one at that day?"), so it
    reads one partition at a time and the caller stops when it has what it needs. Not narrowed by the unit filter: it is
    for pipelines, which are never viewers (``load_unit_status_summary`` is the viewer's reader)."""
    for year, week, path in reversed(_list_week_partitions(unit_status_summary_base_path(client, component))):
        yield year, week, _read_partition(path)


@unit_filter.scoped("Unit")
def load_unit_status_summary(client: str, component: str) -> pd.DataFrame:
    return read_latest_partition(unit_status_summary_base_path(client, component))


def latest_risk_scores_run(client: str, component: str) -> Optional[tuple]:
    """(year, week) of the newest `risk_scores` partition: the run the Predictivo pages
    are drawn from. None when the component has no `risk_scores`."""
    partitions = _list_week_partitions(risk_scores_base_path(client, component))
    if not partitions:
        return None
    year, week, _ = partitions[-1]
    return year, week


@unit_filter.scoped("Unit")
def load_unit_failure_analisis(client: str, component: str, run: Optional[tuple] = None) -> pd.DataFrame:
    """`unit_failure_analisis` (Data Contract v2.3): one AI-written diagnosis per unit
    for its worst mode, wide format, published every run. Source of the Análisis
    Inteligente panel (`diagnostico`, `causa_probable`, `acciones`).

    With `run=(year, week)` it reads exactly that partition and nothing else - an
    empty DataFrame when it is not there - so the narrative can never come from a
    different run than the scores beside it. Without `run` it reads the latest
    partition. Empty DataFrame when the table doesn't exist for this client/component.
    """
    base = unit_failure_analisis_base_path(client, component)
    if run is None:
        return read_latest_partition(base)
    year, week = run
    for p_year, p_week, path in _list_week_partitions(base):
        if (p_year, p_week) == (year, week):
            return _read_partition(path)
    return pd.DataFrame()


@unit_filter.scoped("Unit")
def load_unit_state_history(client: str, component: str) -> pd.DataFrame:
    """`Unit`, `Fecha`, `estado`, `year`, `week` from every `unit_failure_analisis`
    partition - the predictive state of each unit run by run, not only the latest.
    Reportabilidad uses it to show the state a unit had when its report was made.
    Empty DataFrame if the table doesn't exist for this client/component."""
    frames = []
    for year, week, path in _list_week_partitions(unit_failure_analisis_base_path(client, component)):
        df = _read_partition(path)
        if df.empty or not {"Unit", "Fecha", "estado"}.issubset(df.columns):
            continue
        part = df[["Unit", "Fecha", "estado"]].copy()
        part["year"], part["week"] = year, week
        frames.append(part)
    if not frames:
        return pd.DataFrame(columns=["Unit", "Fecha", "estado", "year", "week"])
    return pd.concat(frames, ignore_index=True)


def load_curve_state_history(client: str, component: str) -> pd.DataFrame:
    """`Unit`, `Fecha`, `estado` of every row of `cumulative_risk_curve` - the curve's
    state of each unit day by day, across all its cycles, `estado` as delivered.

    The latest partition already carries each unit's full history (see
    `read_cumulative_risk_curve`), so one read answers "what was the curve state up
    to date D". Reportabilidad combines it with `load_unit_state_history`. Ordered by
    date, then cycle, so the newest cycle wins a date two cycles share. Empty
    DataFrame if the client/component has no curve."""
    columns = ["Unit", "Fecha", "estado"]
    curve = read_cumulative_risk_curve(client, component)
    if curve is None or curve.empty or not set(columns).issubset(curve.columns):
        return pd.DataFrame(columns=columns)
    order = ["Fecha", "ciclo"] if "ciclo" in curve.columns else ["Fecha"]
    return curve.sort_values(order, kind="stable")[columns].reset_index(drop=True)


def read_all_partitions(base: Path) -> pd.DataFrame:
    """Every week partition under `base`, concatenated, with its `year`/`week`.

    For callers that need the whole history rather than the latest run or the
    last ~3 months - the preliminary failure report (src/informe_falla) looks months back from an
    arbitrary past date. Each partition goes through the same cache as the
    other readers."""
    frames = []
    for year, week, path in _list_week_partitions(base):
        df = _read_partition(path)
        if df.empty:
            continue
        df["year"], df["week"] = year, week
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


@unit_filter.scoped("Unit")
def load_unit_status_history(client: str, component: str) -> pd.DataFrame:
    """`unit_status_summary` from every run (one partition per week), not only the latest."""
    return read_all_partitions(unit_status_summary_base_path(client, component))


@unit_filter.scoped("Unit")
def load_risk_scores_history(client: str, component: str) -> pd.DataFrame:
    """Long-format `risk_scores` from every available week."""
    return read_all_partitions(risk_scores_base_path(client, component))


@unit_filter.scoped("Unit")
def load_signal_daily_status(client: str, component: str) -> pd.DataFrame:
    return read_last_n_weeks(signal_daily_status_base_path(client, component))


def risk_scores_generation(client: str, component: str) -> tuple:
    """(mtime_ns, size) cache key covering the exact partitions load_risk_scores
    would read for this client/component - for callers that want their own
    cache keyed on "has this component's data changed"."""
    return _generation_for_last_n_weeks(risk_scores_base_path(client, component))


def risk_scores_to_wide(df_long: pd.DataFrame) -> pd.DataFrame:
    """Pivot long-format `risk_scores` (Unit, Fecha, failure_mode, value) into one
    column per mode plus `ranking`, indexed by (Unit, Fecha) - the
    same wide shape the legacy CSV loader's rolling-window computation
    expects, so that computation can be reused unchanged (Change 2).

    A missing unit/day/mode combination is simply absent from the input and
    becomes NaN here (pivot_table never manufactures 0 for an unobserved
    cell), matching the contract's "absence is not a zero" rule.
    """
    if df_long is None or df_long.empty:
        return pd.DataFrame(columns=["Unit", "Fecha", "ranking"])
    # The number of a mode is `risk_level_value` (upstream 1.2): the value that produced
    # its `risk_level` (7-day mean for modes, the day's value for `ranking`), so a mode's
    # number and its level always agree. Partitions written before 1.2 lack it: there,
    # and only there, the day's `risk_value` stays.
    if "risk_level_value" in df_long.columns:
        df_long = df_long.assign(_valor=df_long["risk_level_value"].where(
            df_long["risk_level_value"].notna(), df_long["risk_value"]))
    else:
        df_long = df_long.assign(_valor=df_long["risk_value"])
    wide = df_long.pivot_table(
        index=["Unit", "Fecha"], columns="failure_mode", values="_valor", aggfunc="last",
    )
    wide.columns = [str(c) for c in wide.columns]
    wide = wide.reset_index()
    wide["Fecha"] = pd.to_datetime(wide["Fecha"])
    return wide


def risk_levels_to_wide(df_long: pd.DataFrame) -> pd.DataFrame:
    """Pivot long-format `risk_scores` into one `risk_level` column per mode (plus
    `ranking`), indexed by (Unit, Fecha) - the delivered level strings, untouched.

    This is the status of a failure mode on a day. It is read, never derived: no
    consumer computes a level from `risk_value`, a ranking or a threshold. A unit/day/
    mode with no row is NaN (no data), never a level. Empty frame (Unit, Fecha only)
    when `risk_level` is not in the data.
    """
    if df_long is None or df_long.empty or "risk_level" not in df_long.columns:
        return pd.DataFrame(columns=["Unit", "Fecha"])
    rows = df_long.drop_duplicates(subset=["Unit", "Fecha", "failure_mode"], keep="last")
    wide = rows.pivot(index=["Unit", "Fecha"], columns="failure_mode", values="risk_level")
    wide.columns = [str(c) for c in wide.columns]
    wide = wide.reset_index()
    wide["Fecha"] = pd.to_datetime(wide["Fecha"])
    return wide


@lru_cache(maxsize=16)
def _risk_levels_cached(client: str, component: str, mtime_ns: int, size: int, scope: str = "") -> pd.DataFrame:
    # `scope` keys the cache because `load_risk_scores` narrows to the viewer's units (unit filter).
    return risk_levels_to_wide(load_risk_scores(client, component))


def load_risk_levels(client: str, component: str) -> pd.DataFrame:
    """Wide `risk_level` frame of the same `risk_scores` window the Predictivo pages
    read (see `risk_scores_to_wide`), cached on the partitions' generation (and on the
    unit-filter scope, so the whole-fleet frame is never served to a restricted viewer)."""
    mtime_ns, size = risk_scores_generation(client, component)
    return _risk_levels_cached(
        (client or "").lower(), component, mtime_ns, size, unit_filter.scope_token(client)
    ).copy()


def units_without_data(client: str, component: str) -> set:
    """Units whose published state is `sin_datos` (upstream 1.1+): their last data is not
    from this week, so no Predictivo surface shows mode levels for them (decision D3).
    Reads `unit_status_summary.estado` (the final state since 1.3) and, when present,
    `estado_actual`. Empty set when the table or the value is absent."""
    df = load_unit_status_summary(client, component)
    if df.empty or "Unit" not in df.columns:
        return set()
    sin = pd.Series(False, index=df.index)
    for col in ("estado", "estado_actual"):
        if col in df.columns:
            sin |= df[col].astype(str).str.strip().str.lower().eq("sin_datos")
    return set(df.loc[sin, "Unit"])


def latest_risk_levels(levels_wide: pd.DataFrame) -> pd.DataFrame:
    """Per unit, each mode's `risk_level` on the latest day that unit has a row for
    that mode. Indexed by Unit, one column per mode; a mode a unit never has is NaN."""
    if levels_wide is None or levels_wide.empty or "Unit" not in levels_wide.columns:
        return pd.DataFrame()
    ordered = levels_wide.sort_values(["Unit", "Fecha"], kind="stable")
    return ordered.drop(columns=["Fecha"]).groupby("Unit").last()


def get_failure_mode_keys(client: str, component: str) -> list:
    """Distinct failure modes actually present in this client/component's
    data (Change 3: mode lists must come from the data, not a hardcoded
    count). Starts from `unit_status_summary.modos_ordenados` (already ordered
    highest->lowest) and appends any mode `risk_scores` scores that the
    status snapshot doesn't list - a mode added upstream (e.g.
    `accumulated_wear_risk`) must show up as soon as it is scored, even while
    an older `unit_status_summary` partition is still the latest one. Falls
    back to the distinct `risk_scores.failure_mode` values alone. Returns []
    when neither new-layout table exists, so callers can fall back to their
    config-driven list unchanged.
    """
    ordered = []
    df_status = load_unit_status_summary(client, component)
    if not df_status.empty and "modos_ordenados" in df_status.columns:
        raw = df_status["modos_ordenados"].dropna()
        if not raw.empty:
            try:
                ordered = list(json.loads(raw.iloc[0]).keys())
            except (TypeError, ValueError, json.JSONDecodeError, AttributeError):
                logger.warning(
                    "No se pudo parsear modos_ordenados para %s/%s", client, component
                )
    scored = []
    df_scores = load_risk_scores(client, component)
    if not df_scores.empty and "failure_mode" in df_scores.columns:
        scored = sorted(m for m in df_scores["failure_mode"].unique() if m != "ranking")
    seen = set(ordered)
    return ordered + [m for m in scored if m not in seen]


# ── Oil meter history (oil technique golden layer, capstone/motor only) ───

WEAR_METAL_SUFFIX = "_acum_total"


def oil_meter_history_base_path(client: str, component: str) -> Path:
    return dashboard_data_root() / "oil" / "golden" / (client or "").lower() / component / "oil_meter_history"


@lru_cache(maxsize=4)
def _load_oil_meter_history_cached(base: str, mtime_ns: int, size: int) -> pd.DataFrame:
    # Straight reads, not _read_partition: ~130 partitions would evict the
    # 64-slot per-partition cache risk_scores/signal_daily_status rely on.
    frames = [safe_read_parquet(path) for _, _, path in _list_week_partitions(Path(base))]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df["Fecha"] = pd.to_datetime(df["Fecha"])
    return df.drop_duplicates(subset=["Unit", "Fecha"], keep="last").sort_values(["Unit", "Fecha"])


@unit_filter.scoped("Unit")
def load_oil_meter_history(client: str, component: str, unit: str) -> pd.DataFrame:
    """`oil_meter_history` rows for one unit, full history (Unit, Fecha,
    ciclo_motor, `{Metal}_acum_total`...). The running totals reset with every
    component life (`ciclo_motor`), so a cycle can only be read against its own
    rows - hence all partitions, not just the last 13 weeks `risk_scores` uses.
    Empty DataFrame if the table doesn't exist for this client/component (only
    capstone/motor publishes it)."""
    base = oil_meter_history_base_path(client, component)
    partitions = _list_week_partitions(base)
    if not partitions:
        return pd.DataFrame()
    gens = [_partition_generation(p) for _, _, p in partitions]
    df = _load_oil_meter_history_cached(
        str(base), max(g[0] for g in gens), sum(g[1] for g in gens)
    )
    if df.empty or "Unit" not in df.columns:
        return pd.DataFrame()
    return df[df["Unit"] == unit].copy()


def load_latest_cycle_oil_meter_history(client: str, component: str, unit: str) -> pd.DataFrame:
    """`oil_meter_history` rows for `unit` restricted to its latest
    `ciclo_motor` (the highest value present - its current, ongoing component
    life). Earlier lives are dropped here, before anything is plotted, since
    the running totals restart at every reset and must not be mixed. Empty
    DataFrame when there is no history or no usable `ciclo_motor`; it never
    falls back to a previous cycle."""
    df = load_oil_meter_history(client, component, unit)
    if df.empty or "ciclo_motor" not in df.columns:
        return pd.DataFrame()
    latest = df["ciclo_motor"].max()
    if pd.isna(latest):
        return pd.DataFrame()
    return df[df["ciclo_motor"] == latest].copy()


# ── Cumulative risk curve (Change 6: dedicated reader, own metadata) ──────

_CURVE_METADATA_KEYS = ("config", "banda", "tendencia")

CUMULATIVE_CURVE_COLUMNS = [
    "Unit", "Fecha", "ciclo", "curva", "componentHours_filled",
    "ranking_acumulado_ajustado", "banda_media", "banda_umbral",
    "estado", "zona_final", "es_vigente",
]


@lru_cache(maxsize=16)
def _read_cumulative_curve_cached(path: str, mtime_ns: int, size: int):
    file_path = Path(path)
    table = pq.read_table(file_path)
    df = table.to_pandas()
    metadata = table.schema.metadata or {}
    attrs = {}
    for key in _CURVE_METADATA_KEYS:
        raw = metadata.get(key.encode())
        if raw is None:
            continue
        try:
            attrs[key] = json.loads(raw.decode())
        except (ValueError, json.JSONDecodeError):
            logger.warning("No se pudo parsear metadata '%s' de %s", key, file_path)
    if "Fecha" in df.columns:
        df["Fecha"] = pd.to_datetime(df["Fecha"])
    return df, attrs


@unit_filter.scoped("Unit")
def read_cumulative_risk_curve(client: str, component: str) -> Optional[pd.DataFrame]:
    """Dedicated reader for `cumulative_risk_curve` (Change 6).

    Does NOT use read_latest_partition/safe_read_parquet: each partition
    already carries the unit's full history (not just that week), and the
    parquet's config/banda/tendencia schema-level metadata - needed for
    correct zone boundaries - is silently dropped by a plain pandas read.
    This reads via pyarrow.parquet directly and reattaches the 3 metadata
    keys as df.attrs.

    Returns None if the table doesn't exist for this client/component,
    checked independently of risk_scores/unit_status_summary (a component
    can have those without having a cumulative_risk_curve yet).
    """
    base = cumulative_risk_curve_base_path(client, component)
    partitions = _list_week_partitions(base)
    if not partitions:
        return None
    _, _, path = partitions[-1]
    files = sorted(path.glob("*.parquet"))
    if not files:
        return None
    target = files[0]
    try:
        stat = target.stat()
        df, attrs = _read_cumulative_curve_cached(str(target), stat.st_mtime_ns, stat.st_size)
    except Exception as exc:  # noqa: BLE001 - never break the overview on a bad curve file
        logger.warning("No se pudo leer cumulative_risk_curve en %s: %s", target, exc)
        return None
    df = df.copy(deep=True)
    df.attrs.update(attrs)
    return df


# ── Long view: active cycle of the cumulative risk curve ──────────────────

_ACTIVE_CURVE_REQUIRED = (
    "Unit", "Fecha", "componentHours_filled", "ranking_acumulado_ajustado",
    "estado", "es_vigente",
)


def load_active_cycle_curve(client: str, component: str) -> Optional[pd.DataFrame]:
    """`cumulative_risk_curve` rows of each unit's active cycle (`es_vigente`),
    from the latest partition only - never mixed with another partition, whose
    `config` may differ and whose curves are then not comparable.

    Always read through `read_cumulative_risk_curve` (the contract's
    `leer_curva`), so `df.attrs["config"]`/`["banda"]` travel with the frame.
    `estado` is left exactly as delivered: units that are not yet `evaluable`
    already arrive as `Normal`.

    None when the client/component has no usable curve data (table missing, no
    active-cycle rows, or the contract columns absent), which is what the Long
    View's "working on it" placeholder keys off.
    """
    curve = read_cumulative_risk_curve(client, component)
    if curve is None or curve.empty:
        return None
    missing = [c for c in _ACTIVE_CURVE_REQUIRED if c not in curve.columns]
    if missing:
        logger.warning("cumulative_risk_curve de %s/%s sin columnas %s", client, component, missing)
        return None
    for key in ("config", "banda"):
        if key not in curve.attrs:
            logger.warning(
                "cumulative_risk_curve de %s/%s sin metadata '%s': las fronteras de zona "
                "pueden no coincidir con la clasificacion", client, component, key,
            )
    active = curve[curve["es_vigente"].fillna(False).astype(bool)].copy()
    if active.empty:
        return None
    active.attrs.update(curve.attrs)
    return active


def latest_active_points(active: pd.DataFrame) -> pd.DataFrame:
    """One row per unit: the last point (latest `Fecha`) of its active cycle."""
    if active is None or active.empty:
        return pd.DataFrame(columns=list(_ACTIVE_CURVE_REQUIRED))
    ordered = active.sort_values(["Unit", "Fecha", "componentHours_filled"])
    return ordered.groupby("Unit", sort=False).tail(1)


def active_cycle_estado(active: Optional[pd.DataFrame]) -> dict:
    """{Unit: `estado`} of the last point of each unit's active cycle, as delivered."""
    last = latest_active_points(active)
    return dict(zip(last["Unit"], last["estado"]))


def active_cycle_component_hours(active: Optional[pd.DataFrame]) -> dict:
    """{Unit: `componentHours_filled`} at the last point of each unit's active
    cycle - the Predictivo section's single component-hours source. A unit
    with no non-null reading is absent."""
    if active is None or active.empty:
        return {}
    last = latest_active_points(active.dropna(subset=["componentHours_filled"]))
    return {u: float(h) for u, h in zip(last["Unit"], last["componentHours_filled"])}
# Technical Requirement — Seguimiento de alertas: data pipeline (historical run + hourly refresh)

| | |
|---|---|
| **Area** | Data pipeline that creates and updates the follow-up items shown in "Seguimiento de alertas" (MONITOREO). New script, new in-app schedule, S3 sync contract |
| **Repository** | `coddi-ai/tds_alerts_dashboard`. Code references checked against branch `dev` at commit `691e9b1` (2026-12-10) |
| **Date / version** | 2026-12-11 · v1.0 |
| **Type** | New requirement. **Completes** `spec_seguimiento_alertas.md` (the view, already built): it fills §4.4 (item-creation job) and §3 (storage) with an executable pipeline. Where the two disagree on the points listed in §1.2, **this document wins** |
| **Clients** | `emin`, `capstone`, `cda` |
| **Sources** | `alerts` (all), `fleet_history` (EMIN), `predictive` (Capstone, CDA) |
| **Depends on** | `src/data/partition_scheduler.py`, `src/data/loaders.py`, `src/data/emin_historical.py`, `src/data/predictive_v2.py`, `src/data/unit_filter.py`, S3 helpers (`alert_partition_s3.py`, `fleet_status_s3.py` pattern) |

---

## 1. Context

### 1.1 What this document is for

The "Seguimiento de alertas" view exists and reads **events** from `data/alert_followup/bronze/{client}/events/…` (see `spec_seguimiento_alertas.md` §3). Nothing yet **writes the system events** that create the items (`item_detected`, `item_evidence_added`, `item_reclassified`, `item_resolved`, `item_reopened`). This document specifies that pipeline:

1. **A historical run** that builds the items of the **last 14 days** for **the 3 clients**, once, so the view has data on day one.
2. **A script that runs inside the dashboard** and refreshes the items **every working hour**, at **08:15, 09:15 … 17:15** (America/Santiago).
3. **Synchronization**: every file the pipeline writes must reach S3 and be verified, whichever machine ran it (the dashboard host or a developer/ops machine).

The user responses (`response_saved`) are written by the screen and are **out of scope**; the pipeline never writes, edits or deletes them.

### 1.2 What changes with respect to `spec_seguimiento_alertas.md`

| v1.0 said | This document |
|---|---|
| §4.4.1: job runs 20 min after each partitioner slot, gated on the partitioner run being `ok` | **Replaced.** Runs every working hour at `:15` from 08:15 to 17:15. No gate on a partitioner run; only the busy rule of §4.6.6 |
| §4.4.4: `alerts` classification "from the alert severity" | **Corrected.** Raw alerts have **no severity field** (the repo states it in `calculate_alert_criticality_score`). The classification is the **unit's alerts status** from the existing criticality score (§4.3.1) |
| §4.4.4: alerts window "N days, default 14" | **Replaced** by the dashboard's own `ALERTS_WINDOW_DAYS` (30), so the view and the General tab agree |
| §3.2: four system event types | Adds `item_reclassified` and an optional `summary` field (§4.4). The reader must ignore event types it does not know |
| Delivery log, `response_saved` | Unchanged and not part of this pipeline |

### 1.3 Facts about the platform this design relies on (verified in the repo)

* The dashboard process starts **one in-app scheduler** (`start_partition_scheduler`, from `dashboard/app.py`): a daemon thread polls every 30 s, `due_job_dates` says which job is due in the configured zone, `claim(job, day)` takes an atomic marker (`O_CREAT|O_EXCL`) so several workers or a restart never run a job twice, and each job is a **subprocess** (`scripts/*.py`) whose exit status and `--result-file` decide `ok`/`failed`. Jobs run only in production (`DEPLOY_STATUS`). Nothing retries; the next slot is the retry.
* Scripts publish to S3 only with `--sync-s3`, so a development machine cannot overwrite the shared bucket by accident (`build_fleet_status.py`, `fleet_status_s3.py`). Exit codes: `0` ok, `1` build/validation, `2` S3 error.
* Local `data/…` maps to `s3://{bucket}/MultiTechnique Alerts/…` (the prefix the start-up mirror downloads into `data/`). **The mirror deletes every local file S3 does not have**, so a file that exists only on disk can vanish at the next start.
* `ALERTS_WINDOW_DAYS = 30`, `ALERTS_COMPONENT_WEIGHT = 0.5`, `ALERTS_ALERTA_MAX_SCORE = 15` (`config/estado_rules.py`).
* `unit_filter.as_dashboard_job()` marks a non-viewer context: pipelines are never narrowed by the unit filter.

---

## 2. Required Changes

### 2.1 Script and modules

1. New CLI **`scripts/build_alert_followup.py`**, same conventions as `build_fleet_status.py` / `partition_alerts.py` (loads `.env`, logs through `src/utils/logger`, exit status `0`/`1`/`2`, `--result-file`).

   | Option | Meaning |
   |---|---|
   | `--client CLIENT` (repeatable) | Default: the client list in config (`emin`, `capstone`, `cda`). Independent of the `monitoring-alert-followup` display flag, so data exists before a client is enabled |
   | `--backfill --days N [--end-date YYYY-MM-DD]` | Historical run: replays the last N days (default 14) ending at `--end-date` (default today, America/Santiago). See §2.5 |
   | `--incremental` | Hourly run: computes the state **as of now** (default mode when neither option is given) |
   | `--sync-s3` | Publish to S3 (§2.7). **Without it nothing is written to S3 and the run is local only**, with a visible warning |
   | `--verify-s3` | After the run, reconcile local against S3 (§2.7.6). Implied by `--sync-s3` in `--backfill` |
   | `--preflight` | Only check the sources and print the report of §2.5.2; writes nothing |
   | `--dry-run` | Compute and print the events that would be written; writes nothing |
   | `--result-file PATH` | JSON result (§2.9) |
   | `--force-resolve` | Disables the resolve guard (§2.4.5) |
   | `--allow-stale` | Lets a backfill run on sources older than the preflight limit |

2. Code layout (names are a proposal; **align with the modules already written for the view**, see Engineering checks):
   * `src/data/alert_followup_pipeline.py`: `run_as_of(client, as_of, sources_data, state) -> list[Event]` (pure: no clock, no I/O) and the per-source adapters.
   * `src/data/alert_followup_s3.py`: S3 config, put/list/get, lock, verify. **The same module is used by the screen's response writes**, so there is one bucket/prefix/credentials definition.
   * `src/data/alert_followup_store.py`: the event reader/writer the view already uses (state rebuild from event files).
3. `scripts/build_alert_followup.py` is also importable (`run(...)`), so tests and the scheduler can call it.

### 2.2 Core algorithm: one function for backfill and incremental

For one client and one **as-of instant** `T`:

1. **Rebuild the current state** from the existing events (S3-synchronized, §2.7.2): the open/resolved items, their last classification, the evidence refs already recorded.
2. **Read the sources once** (not once per day), through the existing loaders, with no unit narrowing (`as_dashboard_job()`).
3. **Compute candidates as of `T`** with each adapter (§2.3). Adapters take `T` explicitly and **never call the wall clock** (the current criticality function does, §2.3.1).
4. **Diff** candidates against state and emit events (§2.4).
5. **Write** the events S3-first (§2.7.3).

* **Incremental:** `T` = now.
* **Backfill:** loop `T` over the end of each local day, oldest → newest, from `end_date − (N−1)` to `end_date`; for the last day `T` = now. Step 1 is rebuilt after each day (in memory) so day *k* sees what day *k−1* wrote. Sources are read once, then sliced by `T`.
* Because both modes use the same function, **after a backfill an immediate incremental run must emit 0 events** (acceptance criterion).

### 2.3 Source adapters

Each adapter returns candidates `(unit, source, system, classification, title, summary, evidence[], evidence_at)`. Unit ids go through `normalize_unit_id` before keys are built; `item_id` is the hash of `client|unit|source|system` (v1.0 §3.4).

#### 2.3.1 `alerts` (all clients)

| Item field | Value |
|---|---|
| Read | `load_alerts_since(client, T − ALERTS_WINDOW_DAYS days)` (so V1 and V2 behave the same), then keep rows with `Timestamp ≤ T` (UTC-naive) |
| Candidate | one per (`UnitId`, `sistema`) with ≥ 1 alert in `[T − 30 days, T]` |
| `system` | `sistema` (`Desconocido` when empty, as the loaders normalize it) |
| `classification` | the **unit's** alerts status at `T`: score = `alerts × (1 + 0.5 × components with alerts)` over the unit's alerts in the window; `≤ 15` → `alerta`, `> 15` → `anormal`. Every item of the same unit shares it |
| `evidence[]` | one ref per alert: `{alert_id (FusionID / alert_id), ts, trigger (Trigger_type), variable (Trigger_Var), sistema, subsistema, componente}` |
| `evidence_at` | newest alert `Timestamp` (UTC) |
| `title` | the `sistema` |
| `summary` ("Esta semana" in the Excel) | `"{n} alertas en {sistema} (últimos 30 días); última {DD/MM}"` + a second line with the newest `mensaje_ia`, cut at 280 characters |

* Reuse the limits from `config.estado_rules` (do not copy the numbers). `calculate_alert_criticality_score` compares with `datetime.now()`: add an optional `now` argument (default = current behavior) or extract the pure scoring, so the pipeline and the General tab keep **one** formula. The General tab must not change.
* The "Severidad" column of screen 3 for `alerts` evidence rows shows the **unit classification** (Alerta / Anormal) in V1. When Alerts V2 provides event severity (Baja / Media / Alta), show that instead (separate change).

#### 2.3.2 `fleet_history` (EMIN)

| Item field | Value |
|---|---|
| Read | the EMIN beta bundle of the newest ISO week whose cutoff ≤ `T` (`select_emin_historical` / `load_emin_historical_bundle`; each week has its own `latest.json` pointer). In backfill there are 2–3 weekly bundles; for each day use the newest one published at or before `T` |
| Candidate | one per unit whose **condition model** row has `current.level ∈ {critical, alert}`. `monitor` (Seguimiento) and `clear` (Sin hallazgos) create **no** item |
| `system` | fixed label `Histórico de flota` (one item per unit). *To confirm, Engineering check 6: if `current.active` lists distinct conditions, they can become separate items* |
| `classification` | `critical` → `anormal`; `alert` → `alerta` (decided) |
| `evidence[]` | `{week, finding_id (scoring_review.finding_id), level, points (current.points), cutoff}` |
| `evidence_at` | the bundle's cutoff date (end of day) |
| `title` | `Histórico de flota · semana {ISO week}` |
| `summary` | the unit's first `headline` entry from the beta report plus `"Nivel {Crítico\|Alerta}"` |

* An invalid or missing bundle (`InvalidHistoricalBundle`) = source failed (§2.4.4).

#### 2.3.3 `predictive` (Capstone, CDA)

| Item field | Value |
|---|---|
| Read | for each enabled component (`enabled_predictive_components(client)`, today `motor`): `load_unit_status_summary(client, component)` for the newest weekly snapshot whose cutoff ≤ `T` (snapshots are backfilled per ISO week) |
| Candidate | one per unit with `estado ∈ {anormal, alerta}` |
| `system` | the component (`Motor`, `Transmisión`) |
| `classification` | `estado` (already on the one scale) |
| `evidence[]` | `{component, fecha (Fecha), estado, estado_previo, ranking, delta_ranking, peor_modo, snapshot_week}` |
| `evidence_at` | `Fecha` of the unit's reading (end of day) |
| `title` | `peor_modo` |
| `summary` | `"{peor_modo} en {Anormal\|Alerta}. Ranking {ranking:.0f} ({delta_ranking:+.1f} vs semana anterior)"` — same shape as the Excel's "Esta semana" column |

* Components not migrated (CDA `transmision` today) simply produce no candidates and are reported `not_available` in the result file, not as errors.

### 2.4 Event emission rules

Events follow `spec_seguimiento_alertas.md` §3.2 (immutable, one JSON file each, `schema_version: 1`) plus the additions below.

1. **Diff table** (per item key, candidates at `T` vs state):

   | State | Candidate at `T` | Event |
   |---|---|---|
   | no item | exists | `item_detected` |
   | open | exists, new evidence refs | `item_evidence_added` (only the new refs; carries `classification`, `summary`, `evidence_at`) |
   | open | exists, no new refs, classification differs | `item_reclassified` `{from, to, summary}` |
   | open | exists, nothing new | nothing |
   | open | none, **source read ok** | `item_resolved` (`reason`: `source_cleared` for `alerts`; `source_normal` for `fleet_history` / `predictive`) |
   | open | none, **source failed** | nothing (§2.4.4) |
   | resolved | exists | `item_reopened` |
   | resolved | none | nothing |

2. **`occurred_at`** = `T` for every event of that step (end of the local day in backfill; now in incremental), UTC ISO-8601.
3. **Deterministic `event_id`**: `sha1(client | item_id | event_type | T-key | sorted evidence refs)` where `T-key` is the local day (backfill) or the run's slot `YYYY-MM-DDTHH:MM` (incremental). The object key is `{utc_ts}_{event_id}.json` under `dt=` of `occurred_at`. A re-run after a crash therefore **overwrites the same object**, never creates a duplicate.
4. **Failed source = no information.** An adapter that raises, returns an invalid bundle, or reads an empty frame because the data is **missing** (as opposed to the client having no alerts) marks that source `failed` for this client; no event of that source is emitted for this run, in particular **no `item_resolved`**. The other sources still run.
5. **Resolve guard.** If one run would resolve ≥ 50 % of a source's open items and at least 5 items, do not write those resolutions: log an error `resolve_guard`, mark the source `guarded` in the result, exit status `1`. `--force-resolve` overrides it (used after a verified, legitimate data change). *(Proposed safeguard against an upstream outage that looks like "everything cleared".)*
6. The pipeline **never** emits `response_saved`, never edits or deletes an event, and never touches the delivery log.
7. **Readers tolerate duplicates and unknown types.** If two writers ever emit the same logical event with different ids (§2.7.5), the read model treats a second `item_detected` for an open item, or an evidence ref already recorded, as a no-op. Unknown `event_type` values are ignored.

### 2.5 Historical run (2 weeks, 3 clients)

#### 2.5.1 Command

```
python scripts/build_alert_followup.py --backfill --days 14 \
    --client emin --client capstone --client cda --sync-s3 --verify-s3 \
    --result-file logs/alert_followup/backfill_YYYYMMDD.json
```

* Window: the 14 local days ending today (inclusive), America/Santiago. Each day is replayed as of its end, exactly as the incremental job would have computed it (so the alerts window still looks back 30 days from each day; it does **not** limit evidence to the 14 days).
* Clients are processed one after another, **independently**: a failure in one never skips the others; the exit status is the worst of them (`2` if any S3 problem, else `1` if any build/guard problem, else `0`).
* Safe to re-run: the pipeline first pulls what S3 already has (§2.7.2), so a second run, even from another machine, emits only what is missing.

#### 2.5.2 Preflight (always run first, `--preflight`, also run implicitly by `--backfill`)

Per client and source, print and put in the result file: rows or units read, **newest data timestamp** (`data_as_of`), and the age of that data. A backfill **aborts** (exit `1`) when, for a client, a configured source is missing or its newest data is older than 3 days, unless `--allow-stale`. The machine running it must have up-to-date local copies of the source data (`data/alerts`, `data/fleet_history`, `data/predictive`, from the S3 mirror); if not, sync first.

#### 2.5.3 Where to run it

* **On the dashboard host** (shell in the production container/task): writes to EFS and S3, the view sees the data immediately.
* **From another machine** (developer/ops): `--sync-s3` is mandatory; the dashboard host receives the files through its S3 mirror (next start/refresh). Confirm with the verify report that every file is in S3 (§2.7.6).

#### 2.5.4 What the backfill does **not** do

* It creates no delivery-log records (mails sent before the log existed are not reconstructible). "Informada" does not depend on them (platform visibility counts).
* It creates no responses.

### 2.6 Hourly refresh inside the dashboard

1. **Schedule.** Add job family `alert_followup_HHMM` to the existing scheduler (`src/data/partition_scheduler.py`; one daemon thread, one clock, one marker per slot per day). Defaults:

   | Setting (env) | Default |
   |---|---|
   | `ALERT_FOLLOWUP_SCHEDULER_ENABLED` | `true` |
   | `ALERT_FOLLOWUP_TIMES` | `08:15,09:15,10:15,11:15,12:15,13:15,14:15,15:15,16:15,17:15` (10 runs) |
   | `ALERT_FOLLOWUP_DAYS` | `mon-fri` *(Open decision 1)* |
   | `ALERT_FOLLOWUP_TIMEZONE` | `America/Santiago` (same as the partitioner) |
   | `ALERT_FOLLOWUP_CLIENTS` | `emin,capstone,cda` |
   | `ALERT_FOLLOWUP_TIMEOUT_SECONDS` | `3600` |
   | `ALERT_FOLLOWUP_GRACE_MINUTES` | `15` (a restart within the grace still runs the slot; a longer outage is a missed run, not a catch-up) |
   | `ALERT_FOLLOWUP_S3_BUCKET` / `_PREFIX` | falls back to `BUCKET_NAME`; prefix `MultiTechnique Alerts/alert_followup` |

   Runs only where the other jobs run (`disabled_reason()`: production only, honoring the kill switch above). A development machine never runs it by itself.
2. **Job.** `python scripts/build_alert_followup.py --incremental --sync-s3 --result-file <path>` as a subprocess (own process, never blocks a request), with its marker `claim → running → ok | failed` and the per-client result read from the result file, like `run_job`. The run is `ok` only if the script exits `0` **and** no client is `failed`/`guarded`.
3. **Exactly once.** One marker per (slot, day): two workers or a restart cannot run the same slot twice. The cross-machine lock of §2.7.5 covers a manual run at the same time.
4. **Stateless catch-up.** Each run computes the state as of now from the **data**, not from "what arrived since the last run". A missed slot, the lunch hour, or the weekend simply shows up in the next run (Monday 08:15 picks up the weekend).
5. **Mail ordering.** The `:15` runs finish before the mails that leave 30 minutes after the 08:00, 12:00 and 16:00 partitioner slots (08:30, 12:30, 16:30); the 20:30 mail goes after the last run (17:15), so evening items appear next morning. This is acceptable: the view matches mails to items at read time.
6. **Busy rule.** Share the scheduler's in-process run lock (`_RUN_LOCK`) so the run never overlaps a partitioner or fleet-status run of the same process. If the latest partitioner slot marker of today is still `running` (another process), the job records `deferred` and exits `0`; the next hour covers it. A deferred slot is not a failure.
7. **Cost control.** A run with no new data must be cheap: it reads the sources, the state (cached by the newest event file name) and writes nothing. Every run logs one line per client: events written by type, sources ok/failed/guarded, seconds.
8. **No start-up catch-up is required.** Events live in S3 and come back with the start-up mirror; the next `:15` slot refreshes.

### 2.7 Synchronization with S3 (applies to the historical run, the hourly job and the screen)

1. **Key mapping.** Local `data/alert_followup/{layer}/{client}/…` ↔ `s3://{bucket}/MultiTechnique Alerts/alert_followup/{layer}/{client}/…`. Same prefix the start-up mirror already downloads, so the dashboard hosts receive the files with no change to the mirror.
2. **Pull before compute (additive).** Before step 1 of §2.2, list the client's `events/` prefix in S3 and download every object not present locally (events are immutable, so name equality is enough). **Never delete a local file in this step** and never use a mirror that deletes. This is what makes a run on any machine see the events written by the screen, by the dashboard job, or by an earlier backfill.
3. **Write path: S3 first.** Each event is put as **one object** (`PutObject`, whole body, final key, `ContentType: application/json`) and only then written to the local mirror at the same relative path. An event counts as written only after the S3 put succeeded. Retry a failed put 3 times with backoff (1 s, 3 s, 9 s); then count it `s3_failed`.
4. **Outbox sweep.** At the start of every `--sync-s3` run, after the pull, upload every local event file that S3 does not have (left by a failed put, an interrupted run, or an earlier run without `--sync-s3`). This runs before computing so a failed upload is repaired by the next run.
5. **Cross-machine run lock.** Before a client's run, take `s3://{bucket}/locks/alert_followup/{client}.json` with a conditional put (`If-None-Match: *`); content: host, pid, mode, start time. If it exists and is younger than 2 hours, skip that client with status `locked` (exit `0` in incremental, `1` in backfill). A stale lock (older than 2 hours) is replaced. Always delete it in a `finally`. The lock lives **outside** the mirrored prefix. *(If the bucket/boto3 version does not support conditional writes, see Engineering check 3: the fallback is the tolerant reader of §2.4.7 plus an operating rule "no manual run between 08:00 and 18:00".)*
6. **Verify (`--verify-s3`, always on in backfill and in `--sync-s3` runs).** After writing, list S3 and the local folder for each client and compare: every local event file exists in S3 with the same size (and ETag equal to the body's MD5 for single-part objects, as `fleet_status_s3.py` does). The result file records `local_files`, `s3_files`, `missing_in_s3`, `missing_local`. **The run is `ok` only if `missing_in_s3 = 0`.** Differences exit `2`.
7. **Never delete.** The pipeline never deletes anything, locally or in S3.
8. **No sync = no claim.** A run without `--sync-s3` prints "LOCAL ONLY: nothing was written to S3" in the log, in the result file (`s3: "off"`) and exits `0`; it is for development and `--dry-run` style checks. The scheduler always passes `--sync-s3`.
9. **Credentials.** Same as the other S3 scripts (`ACCESS_KEY`/`SECRET_KEY`, else the task role), bucket `BUCKET_NAME`. No new secret.

### 2.8 Read side (dashboard view)

1. After a run, the view must show the new items **without a restart**: the read model is cached keyed on the newest event file name (or directory mtime) and rebuilt when it changes; the sidebar badge and the Revisión tab badge recompute on their normal refresh and on page load.
2. The view reads local files only. Events written by another machine appear after the S3 pull of the next scheduled run on the dashboard host, or after the mirror. (Optional consideration: a light "Actualizar" button.)
3. Unit filter: the screen keeps narrowing by viewer; the pipeline never does (v1.0 §4.6.5).

### 2.9 Result file and observability

* Result JSON (one per run), also read by the scheduler:

```json
{"mode": "incremental", "as_of": "2026-12-11T11:15:03-03:00", "s3": "on",
 "clients": {"emin": {"status": "ok|failed|guarded|locked|deferred",
   "sources": {"alerts": {"status": "ok|failed|guarded|not_available", "data_as_of": "...", "candidates": 12},
               "fleet_history": {"status": "ok", "data_as_of": "...", "candidates": 7}},
   "events": {"item_detected": 3, "item_evidence_added": 5, "item_reclassified": 0, "item_resolved": 1, "item_reopened": 0},
   "open_items": 41, "s3_failed": 0, "verify": {"local_files": 812, "s3_files": 812, "missing_in_s3": 0, "missing_local": 0},
   "seconds": 7.4}}}
```
* Scheduler marker per slot like the partitioner's (`running → ok|failed`), plus a log line per client. A failed run is logged as an **error** (`alert_followup: … run FAILED …`) with the exit code; nothing retries it, the next hour does.
* The run never raises into the scheduler thread.

### 2.10 Tests

Unit/integration tests with a stub S3 client (as the existing S3 tests do) and fixed `T`:
* each adapter: candidates, classification, evidence refs, summary text for a fixture of each source; the criticality score with an explicit `now` equals the General tab's value;
* diff table (every row of §2.4.1) and deterministic event ids; re-running the same step creates no new object;
* source failure never resolves items; resolve guard trips and `--force-resolve` overrides it;
* **backfill then incremental emits 0 events**; two partial backfills equal one full backfill;
* S3 failure on put keeps the local file, run exits `2`, the next run's outbox sweep uploads it;
* additive pull never deletes; verify reports a missing object;
* lock: second run is skipped; stale lock is replaced;
* scheduler: slots 08:15…17:15 are due only in the grace window on the allowed weekdays, once per slot per day, not on a non-production environment.

---

## 3. Functional Rules

* One pipeline function for backfill and incremental; the state of "now" never depends on which mode produced the past.
* The hourly job runs at 08:15, 09:15, …, 17:15 America/Santiago, on the configured weekdays, in production only, once per slot per day.
* The pipeline writes **system events only**, as immutable one-object files; it never edits, deletes or touches responses and deliveries.
* A file is "written" only after it is in S3; every run first pulls what S3 has (additively), repairs local-only files, and ends with a reconcile; `ok` requires zero files missing in S3.
* A source that could not be read never closes items; a mass resolution is held back by the resolve guard.
* The unit filter never narrows the pipeline; it only narrows what a viewer sees.
* `alerts` classification uses the unit's criticality score with the dashboard's own constants, so the view and the General tab agree.
* Existing jobs, the General tab, the partitioner, mails and the screens' behavior remain unchanged.

---

## 4. Acceptance Criteria

**Historical run**
- [ ] `--preflight` for the 3 clients prints rows and `data_as_of` per source, and `--backfill` aborts on a source older than 3 days unless `--allow-stale`.
- [ ] After `--backfill --days 14` for `emin`, `capstone`, `cda`: events exist for each client under `data/alert_followup/bronze/{client}/events/dt=…` for the 14 days, and the view lists items for all three clients when enabled.
- [ ] Every local event file of the three clients exists in S3 with the same size; `verify` reports `missing_in_s3 = 0`; exit status `0`.
- [ ] Re-running the same backfill (same or another machine) writes 0 new objects.
- [ ] Immediately after the backfill, `--incremental` emits 0 events.
- [ ] A failure in one client leaves the other two complete and the exit status non-zero.
- [ ] EMIN has items from `alerts` and `fleet_history` only; Capstone and CDA from `alerts` and `predictive` only; no item has a `critical`/`alert` mapping other than the decided one (Crítico → Anormal, Alerta → Alerta; Seguimiento and Sin hallazgos create none).
- [ ] No `response_saved` event is written by any run.

**Hourly refresh**
- [ ] The scheduler starts one job per slot at 08:15 … 17:15 (10 runs) on the configured weekdays; none at other hours; none outside production.
- [ ] Two workers (or a restart inside the grace window) run each slot once.
- [ ] A new alert/unit state arriving between two slots appears as `item_detected` / `item_evidence_added` / `item_reclassified` at the next slot and is visible in the view without a restart (badge updated).
- [ ] A condition that disappears produces `item_resolved` only when its source was read successfully; a missing or invalid source produces none.
- [ ] A run that would resolve ≥ 50 % of a source's open items (≥ 5) writes nothing for that source, logs `resolve_guard` and exits `1`.
- [ ] A slot that finds the partitioner running records `deferred`, exits `0`, and the next hour completes the work.
- [ ] A run with no new data writes nothing and finishes in seconds.

**S3 and machines**
- [ ] With `--sync-s3`, an S3 failure keeps the file locally, the run exits `2`, and the next run uploads it (outbox sweep).
- [ ] Without `--sync-s3` nothing is sent to S3 and the log/result say "LOCAL ONLY".
- [ ] A run on a machine with an empty local folder first downloads the client's existing events and emits only the missing ones; no local file is deleted.
- [ ] Deleting the local `data/alert_followup` folder and restarting the dashboard restores every event from S3 (nothing lost).
- [ ] A second run started while another holds the client lock is skipped with status `locked`; a lock older than 2 hours is replaced.
- [ ] The result file contains `verify` counters and the scheduler marks the run `failed` when `missing_in_s3 > 0`.

**Consistency**
- [ ] For every `alerts` item, the classification equals the unit status the General tab shows for Alertas (same score, same limits).
- [ ] No other job, page or mail changes; `tests/test_w34_callback_registration.py` and the existing scheduler tests still pass; new tests of §2.10 pass.

---

## 5. Engineering checks

1. **Align with the view's code.** The view was built from `spec_seguimiento_alertas.md`; its event reader/writer and path helper were not found on the remote branches `main` or `dev` when this spec was written. Reuse its module names, `get_technique_path` use and event schema; if something differs from §3.2 of that spec, the implemented schema wins and this pipeline writes to it.
2. **S3 mirror coverage.** Confirm the start-up download and the periodic EFS refresh include the new `MultiTechnique Alerts/alert_followup/` prefix and that nothing excludes it.
3. **Conditional writes.** Confirm the bucket and the installed `boto3` support `If-None-Match` on `PutObject` (lock of §2.7.5). If not, adopt the documented fallback.
4. **Local source freshness on the dashboard host.** The hourly job reads the mirrored `data/alerts`, `data/fleet_history` and `data/predictive`. Confirm how often the host's mirror refreshes them; if hourly freshness is not guaranteed, say so in the Fuentes de Datos chip (Optional consideration).
5. **Criticality function.** Confirm adding an optional `now` argument to `calculate_alert_criticality_score` (or extracting the pure scoring) leaves the General tab output identical (test).
6. **Fleet-history items.** Confirm with the owner of the EMIN beta bundle the field names used in §2.3.2 (`condition_model.rows[].current.level`, `current.active`, `scoring_review.finding_id`, `units[unit].headline`) and whether one item per unit or one per active condition is wanted.
7. **Predictive history.** Confirm the weekly `unit_status_summary` snapshots needed for 14 replay days exist for `capstone` and `cda` (`motor`), and how to select a snapshot "as of" a date with `leer_ultimas_semanas`.
8. **Run duration.** Measure one incremental run per client on the production host (loaders read up to 30 days of alert partitions) and one full backfill; adjust timeout if needed.
9. **Shared bucket.** Confirm whether main and dev share the bucket and who is allowed to run `--sync-s3` from outside production.

---

## 6. Open decisions (defaults proposed)

| # | Decision | Proposed default |
|---|---|---|
| 1 | **Working days** for the hourly job. "Working hour" was given without days | Monday–Friday; Monday 08:15 picks up the weekend (the job is stateless) |
| 2 | **Last run of the day.** "Between 8 and 18" | 17:15 (10 runs). Add 18:15 only if wanted |
| 3 | **Historical depth semantics.** 14 days replayed, each day computed with the usual 30-day alerts window | As §2.5. The alternative (strictly limiting evidence to the last 14 days) would make today's state differ from what an incremental run produces |
| 4 | **Resolve guard** thresholds (≥ 50 % and ≥ 5 items) | As §2.4.5 |
| 5 | **Preflight age limit** (3 days) | As §2.5.2 |
| 6 | **Lock TTL** (2 hours) | As §2.7.5 |
| 7 | **Fleet-history items** one per unit vs one per active condition | One per unit |

---

## 7. Optional considerations (not in scope)

* Show "Actualizado a las HH:MM" (time of the last successful run) next to the Fuentes de Datos chip.
* A source fingerprint per client (newest timestamp / file signatures) to skip the diff when nothing changed.
* A start-up catch-up run when the last successful run is older than two hours in a working hour.
* A failure notification (email/Slack) when two consecutive slots fail.
* An "Actualizar" button in the view that re-reads local files.
* Reconstructing the delivery log of past mails from mail logs, if they exist.

---

## Appendix A. A working day (America/Santiago)

| Time | What runs |
|---|---|
| 07:00–11:10 | Upstream alert creation (Capstone ~07:30, EMIN ~11:10) |
| 08:00 | Partitioner slot |
| **08:15** | **Follow-up run 1 of 10** |
| 08:30 | Alert-summary mail |
| 09:15, 10:15, 11:15 | Follow-up runs 2–4 |
| 12:00 / **12:15** / 12:30 | Partitioner / **follow-up** / mail |
| 13:15, 14:15, 15:15 | Follow-up runs |
| 16:00 / **16:15** / 16:30 | Partitioner / **follow-up** / mail |
| **17:15** | **Last follow-up run** |
| 20:00 / 20:30 | Partitioner / mail (no follow-up run; evening data appears next morning) |

## Appendix B. First-time rollout checklist

1. Deploy code and settings (scheduler enabled, `ALERT_FOLLOWUP_*` defaults).
2. Run `--preflight` for the 3 clients on the machine that will run the backfill.
3. Run the **historical run** (§2.5.1). Check exit status `0` and `verify` = 0 missing.
4. Open the view for one internal user per client and compare the counts with the General tab / Alertas.
5. Let the 08:15 (or next) slot run; confirm `ok` marker, 0 or few events, no errors.
6. Enable `monitoring-alert-followup` for the client(s) in `config/client_services.json`.

# Alerts V2 — data inventory (data study)

| | |
|---|---|
| **Check date** | 2026-12-04 (study run between about 19:50 and 20:45 local time, UTC-3; the data state described is the state of the local disk at that time) |
| **Scope** | CDA, Capstone and EMIN. Data study only; no dashboard changes. |
| **Method** | Read-only. Every dataset was opened and profiled with Python 3.12 / pandas 3.0 / pyarrow 25 (the repository `.venv`). Nothing in `data/` was modified, moved or deleted, and no pipeline command was run. The only file written by this study is this report. |
| **Data root** | `data/` of the dashboard repository (the value of `DASHBOARD_DATA_ROOT`, default `data/`). Every path in this report is relative to it unless it starts with `Proyectos/`. |
| **Requirement** | `spec_alerts_v2_data_study.md` (same folder). |

**How to read this report.** Section 1 lists the datasets, Section 2 their schemas, Section 3 answers Q1–Q14, Section 4 rates N1–N7 per client, Section 5 lists open questions and risks, and Appendix A has the scripts. "NOT VERIFIED" always comes with the reason. Spanish names, status values and texts are quoted exactly as they appear in the data. No credentials appear in this report.

**Contents.** [Key findings](#key-findings-read-these-first) · [1. Datasets found](#1-datasets-found) · [2. Schemas](#2-schemas-keys-partitioning-and-samples) · [3. Answers Q1–Q14](#3-answers-to-q1q14) · [4. Needs N1–N7](#4-what-the-dashboard-will-need-coverage-by-client) · [5. Open questions and risks](#5-open-questions-and-risks) · [Appendix A: scripts](#appendix-a--scripts-and-commands-used)

**Vocabulary.** *Test subset* = `alerts/{client}/gold/subsets/test/` (temporary, replay-based). *Production-incremental* = `alerts/{client}/gold/{alerts,alert_evidence,ai_analyses,pre_alert_decisions}/` written by the scheduled pipeline. *Replay telemetry* = `_prueba_modelo_v2/` (temporary). *Legacy* = the files the dashboard reads today (`alerts/golden/{client}/{week}/`, `oil/golden/…`).

## Key findings (read these first)

1. **The handoff counts are correct, but the test subsets contain telemetry alerts only.** CDA 645, Capstone 539 and EMIN 3 alerts were verified (Section 1.7). None of them is an oil or multi-technique alert. Oil and multi-technique alerts exist only in Capstone production-incremental data (24 alerts: 20 `OIL`, 3 `TELEMETRY`, 1 `MULTI_TECHNIQUE`), in a 3-alert Capstone subset (`subsets/v2_246d824e3d15cfb9`), and in two backtest folders. CDA production-incremental has an empty `alerts` table.
2. **The contracts available on disk are version 0.2.0, not 0.3.1.** The handoff, the pipeline repository (`coddi-ai/ETL_Telemetria_Alertas_V2`), `reference_contracts.md` 0.3.1 and any `reference/` folder are not on this machine. Every comparison with "the contracts" in Q13 uses the 0.2.0 copy; every claim that exists only in the handoff is `NOT VERIFIED`.
3. **Limits have 3 levels in the replay/test data and 2 levels in the production rule.** The test data uses `marginal_limit` / `condemning_limit` / `critical_limit` per direction (`ABOVE`/`BELOW`) and per operating state. The production-incremental alerts use rule `T_LIMIT_SCORE` v1.1.0 with `warn_limit` / `crit_limit` (the `telemetry/golden/{client}/limits` shape). Both are stamped `contract_version` 0.3.1 (Q3, Q4).
4. **`alert_group` is `ALL` in every row of every client.** It cannot give a subsystem. The subsystem has to be joined from the trigger pre-alert (`trigger_pre_alert_id`): complete for Capstone (100%), present for 25.9% of CDA alerts (only engine signals have one) and absent for EMIN (Q1).
5. **The AI text cannot be split into Diagnóstico / Causa probable / Acción recomendada.** Real texts have nine fixed headers (`Alerta`, `Fuente`, `Severidad`, `Análisis`, `Hechos observados y evidencia`, `Contexto de decisión`, `Comprobaciones recomendadas`, `Limitaciones`, `Acción`). The `Acción` line is the same constant sentence in every text. CDA texts are all one generic template. Production has `FAILED` rows and up to 7 analyses per alert (Q9).
6. **Minute data exists for CDA and Capstone, not for EMIN, and is fast to read** (one unit + a ~100-minute window: 16 ms CDA, 42 ms Capstone). The Capstone replay data has a gap: no minute rows from 2026-05-09 to 2026-08-16 (ISO weeks 20–33) and no daily summaries from 2026-05-04 to 2026-08-30. The legacy minute data does cover those months (Q5, Q6).
7. **Oil alerts link to samples by `keys.sample_number` → `classified.sampleNumber` (21 of 21 matched).** `labDate` is filled in 100% of rows for the three clients. The oil compartment is not in `alerts`; the oil compartment map is not on disk (Q2, Q8).
8. **The legacy compatibility view (`alerts_contracts.md` §8) does not exist** in the data (Q13).
9. **Q14 is a data defect in the legacy wide telemetry table, not a drawing error.** `egt_lb_c_Upper_Limit` holds only two values (41.797 and 36.853) while `egt_lb_c_Value` reaches 542.8; neither value is a limit of `egt_lb_c` in any limits table. V2 does not have the defect (Q14). The code that builds the wide table is not on disk, so the exact mechanism is `NOT VERIFIED`.
10. **Only Capstone is refreshed on a schedule.** The run ledger shows a daily Capstone run (about 05:00–06:15 UTC); CDA and EMIN have no run after 2026-11-19; EMIN telemetry ends on 2026-11-18 and CDA legacy alerts end in July 2026 (Section 1.5).
11. **Two items need an owner's decision before the dashboard is adapted:** which `alert_date` semantics to display for oil alerts (it is the sample date; in Capstone the report is released a median of 1 day later, up to 53 days), and which alert set is "final" (Section 5).

## 1. Datasets found

### 1.1 Where the data lives (confirmed paths)

All paths are under the data root `data/`. The S3 prefix column is the key prefix recorded in the pipeline's own `_state/current.json` and manifests; the local folder is the synced copy that this study read.

| Family | Local folder | S3 key prefix | Status |
|---|---|---|---|
| V2 test subsets (`alerts`, `alert_evidence`, `ai_analyses`, `_manifest.json`) | `alerts/{cda,capstone,emin}/gold/subsets/test/` | `MultiTechnique Alerts/alerts/{client}/gold/subsets/test/` | **Temporary** (name says `test`) |
| V2 production-incremental gold | `alerts/{client}/gold/{alerts,alert_evidence,ai_analyses,pre_alert_decisions}/` with `_manifest.json` per partition and `alerts/{client}/_state/{current,lock}.json` | `MultiTechnique Alerts/alerts/{client}/gold/…` | Written by the scheduled pipeline; whether this path is the final one is not stated anywhere on disk |
| V2 pre-alerts (production) | `alerts/silver/{client}/pre_alerts/source=TELEMETRY/month=YYYY-MM/` | `MultiTechnique Alerts/alerts/silver/…` | Same remark |
| V2 pre-alerts (replay, TELEMETRY) | `_prueba_modelo_v2/alerts/silver/{cda,capstone}/pre_alerts/source=TELEMETRY/month=YYYY-MM/` | `MultiTechnique Alerts/_prueba_modelo_v2/…` | **Temporary** |
| V2 replay telemetry (minute signals, daily summaries, limits, events, component status, health snapshot) | `_prueba_modelo_v2/telemetry/{cda,capstone}/{silver,gold}/…` | `MultiTechnique Alerts/_prueba_modelo_v2/…` | **Temporary** |
| EMIN telemetry (events, component status) | `telemetry/emin/gold/{events,component_status}/` | not recorded | Written by the pipeline (manifests present); path final or not: unknown |
| Backtest (oil pre-alerts and V2-shaped OIL alerts for CDA and Capstone) | `alerts/golden/{cda,capstone}/backtest/…` (with `summary.json`, `_COMMIT.json`) | `…/alerts/golden/{client}/backtest/…` | **Temporary** |
| Pipeline commit staging | `_staging/{run_id}/…` | none | **Transient** (per-run copies; 52 run folders, 117 parquet files, 2.1 MB) |
| Legacy alerts (what the dashboard reads today) | `alerts/golden/{client}/{YYYY-MM-DD week}/{file,telemetry}.parquet`, `_alert_index.parquet`, `_telemetry_index.parquet` | — | Legacy |
| Legacy telemetry | `telemetry/silver/{capstone,cda}/Telemetry_Wide_With_States/Week{WW}Year{YYYY}.parquet`; `telemetry/golden/{capstone,cda}/{limits,score_thresholds,alerts_detail_wide_with_gps.csv,…}` | — | Legacy |
| Oil | `oil/golden/{capstone,cda,emin,enex}/classified.parquet`, `stewart_limits_four.parquet`; `oil/silver/{CLIENT}.parquet`; `oil/essays_elements.xlsx` | — | Current oil pipeline |
| Operations | `ops/runs/pipeline={AI,ALERTS}/month=YYYY-MM/*.parquet` | `…/ops/runs/…` | Run ledger |

"Status" in the tables below uses the same labels. "Found = No" rows are datasets that the spec or the contracts name and that do not exist at the stated location.

### 1.2 Inventory (one row per client and dataset)

`Path` is relative to the data root `data/` (= `DASHBOARD_DATA_ROOT`, default `data/`, i.e. `<repo>/data` on the machine where this was run). `Files` is the number of files read. `Date range` shows the column the range was read from. `Last written` is the filesystem modification time (the folders are synced from/to S3, so this can be the sync time, not the pipeline write time). Rows are `n/a` for non-tabular or unreadable files.

| Client | Dataset | Found | Path (under `data/`) | Status | Files | Rows | Date range (column) | Last written (mtime) |
|---|---|---|---|---|---:|---:|---|---|
| CDA | V2 alerts (test subset) | Yes | `alerts/cda/gold/subsets/test/alerts.parquet` | TEMPORARY (test subset) | 1 | 645 | 2025-12-31 .. 2026-06-29 (alert_date) | 2026-12-01 .. 2026-12-01 |
| CDA | V2 alert_evidence (test subset) | Yes | `alerts/cda/gold/subsets/test/alert_evidence.parquet` | TEMPORARY (test subset) | 1 | 166,230 | 2025-12-31 .. 2026-06-29 (time_start) | 2026-12-01 .. 2026-12-01 |
| CDA | V2 ai_analyses (test subset) | Yes | `alerts/cda/gold/subsets/test/ai_analyses.parquet` | TEMPORARY (test subset) | 1 | 645 | 2026-12-01 .. 2026-12-01 (generated_at) | 2026-12-01 .. 2026-12-01 |
| CDA | V2 alerts (production) | Yes | `alerts/cda/gold/alerts/alerts.parquet` | Production-incremental (final path not confirmed) | 1 | 0 | empty file (0 rows) | 2026-11-19 .. 2026-11-19 |
| CDA | V2 alert_evidence (production) | No | `alerts/cda/gold/alert_evidence/…` | Production-incremental (final path not confirmed) | 0 | - | - | - |
| CDA | V2 ai_analyses (production) | No | `alerts/cda/gold/ai_analyses/…` | Production-incremental (final path not confirmed) | 0 | - | - | - |
| CDA | V2 pre_alert_decisions (production) | Yes | `alerts/cda/gold/pre_alert_decisions/…` | Production-incremental (final path not confirmed) | 1 | 15 | 2026-07-07 .. 2026-08-10 (decided_at) | 2026-11-19 .. 2026-11-19 |
| CDA | pre_alerts silver (production) | Yes | `alerts/silver/cda/pre_alerts/…` | Production-incremental (final path not confirmed) | 1 | 10 | 2026-07-06 .. 2026-07-12 (observed_end) | 2026-11-18 .. 2026-11-18 |
| Capstone | V2 alerts (test subset) | Yes | `alerts/capstone/gold/subsets/test/alerts.parquet` | TEMPORARY (test subset) | 1 | 539 | 2025-12-29 .. 2026-05-03 (alert_date) | 2026-12-01 .. 2026-12-01 |
| Capstone | V2 alert_evidence (test subset) | Yes | `alerts/capstone/gold/subsets/test/alert_evidence.parquet` | TEMPORARY (test subset) | 1 | 377,231 | 2025-12-29 .. 2026-05-04 (time_start) | 2026-12-01 .. 2026-12-01 |
| Capstone | V2 ai_analyses (test subset) | Yes | `alerts/capstone/gold/subsets/test/ai_analyses.parquet` | TEMPORARY (test subset) | 1 | 539 | 2026-12-01 .. 2026-12-01 (generated_at) | 2026-12-01 .. 2026-12-01 |
| Capstone | V2 alerts (production) | Yes | `alerts/capstone/gold/alerts/alerts.parquet` | Production-incremental (final path not confirmed) | 1 | 24 | 2026-10-13 .. 2026-11-30 (alert_date) | 2026-12-02 .. 2026-12-02 |
| Capstone | V2 alert_evidence (production) | Yes | `alerts/capstone/gold/alert_evidence/…` | Production-incremental (final path not confirmed) | 3 | 25 | 2026-10-13 .. 2026-11-30 (time_start) | 2026-11-19 .. 2026-12-02 |
| Capstone | V2 ai_analyses (production) | Yes | `alerts/capstone/gold/ai_analyses/…` | Production-incremental (final path not confirmed) | 2 | 44 | 2026-11-18 .. 2026-12-02 (generated_at) | 2026-11-30 .. 2026-12-02 |
| Capstone | V2 pre_alert_decisions (production) | Yes | `alerts/capstone/gold/pre_alert_decisions/…` | Production-incremental (final path not confirmed) | 2 | 24 | 2026-10-14 .. 2026-12-02 (decided_at) | 2026-11-19 .. 2026-12-02 |
| Capstone | pre_alerts silver (production) | Yes | `alerts/silver/capstone/pre_alerts/…` | Production-incremental (final path not confirmed) | 1 | 3 | 2026-11-04 .. 2026-11-12 (observed_end) | 2026-11-18 .. 2026-11-18 |
| EMIN | V2 alerts (test subset) | Yes | `alerts/emin/gold/subsets/test/alerts.parquet` | TEMPORARY (test subset) | 1 | 3 | 2026-11-14 .. 2026-11-17 (alert_date) | 2026-12-01 .. 2026-12-01 |
| EMIN | V2 alert_evidence (test subset) | Yes | `alerts/emin/gold/subsets/test/alert_evidence.parquet` | TEMPORARY (test subset) | 1 | 12 | 2026-11-13 .. 2026-11-17 (time_start) | 2026-12-01 .. 2026-12-01 |
| EMIN | V2 ai_analyses (test subset) | Yes | `alerts/emin/gold/subsets/test/ai_analyses.parquet` | TEMPORARY (test subset) | 1 | 3 | 2026-11-19 .. 2026-11-19 (generated_at) | 2026-12-01 .. 2026-12-01 |
| EMIN | V2 alerts (production) | Yes | `alerts/emin/gold/alerts/alerts.parquet` | Production-incremental (final path not confirmed) | 1 | 3 | 2026-11-14 .. 2026-11-17 (alert_date) | 2026-11-18 .. 2026-11-18 |
| EMIN | V2 alert_evidence (production) | Yes | `alerts/emin/gold/alert_evidence/…` | Production-incremental (final path not confirmed) | 1 | 12 | 2026-11-13 .. 2026-11-17 (time_start) | 2026-11-18 .. 2026-11-18 |
| EMIN | V2 ai_analyses (production) | Yes | `alerts/emin/gold/ai_analyses/…` | Production-incremental (final path not confirmed) | 1 | 21 | 2026-11-18 .. 2026-11-19 (generated_at) | 2026-11-19 .. 2026-11-19 |
| EMIN | V2 pre_alert_decisions (production) | Yes | `alerts/emin/gold/pre_alert_decisions/…` | Production-incremental (final path not confirmed) | 1 | 5 | 2026-11-15 .. 2026-11-18 (decided_at) | 2026-11-18 .. 2026-11-18 |
| EMIN | pre_alerts silver (production) | Yes | `alerts/silver/emin/pre_alerts/…` | Production-incremental (final path not confirmed) | 1 | 5 | 2026-11-14 .. 2026-11-17 (observed_end) | 2026-11-18 .. 2026-11-18 |
| CDA | pre_alerts silver (replay, TELEMETRY) | Yes | `_prueba_modelo_v2/alerts/silver/cda/pre_alerts/…` | TEMPORARY (_prueba_modelo_v2) | 8 | 8,192 | 2026-01-01 .. 2026-07-16 (observed_end) | 2026-12-01 .. 2026-12-04 |
| CDA | pre_alerts silver (backtest, OIL) | Yes | `alerts/golden/cda/backtest/silver/pre_alerts/…` | TEMPORARY (backtest) | 1 | 5 | 2026-07-16 .. 2026-07-26 (observed_end) | 2026-11-18 .. 2026-11-18 |
| CDA | backtest gold/alerts (OIL) | Yes | `alerts/golden/cda/backtest/gold/alerts/alerts.parquet` | TEMPORARY (backtest) | 1 | 3 | 2026-07-16 .. 2026-07-26 (alert_date) | 2026-11-18 .. 2026-11-18 |
| CDA | backtest gold/alert_evidence (OIL) | Yes | `alerts/golden/cda/backtest/gold/alert_evidence/…` | TEMPORARY (backtest) | 1 | 3 | 2026-07-16 .. 2026-07-26 (time_start) | 2026-11-18 .. 2026-11-18 |
| CDA | backtest gold/ai_analyses (OIL) | Yes | `alerts/golden/cda/backtest/gold/ai_analyses/…` | TEMPORARY (backtest) | 1 | 3 | 2026-11-13 .. 2026-11-13 (generated_at) | 2026-11-18 .. 2026-11-18 |
| CDA | backtest gold/pre_alert_decisions (OIL) | Yes | `alerts/golden/cda/backtest/gold/pre_alert_decisions/…` | TEMPORARY (backtest) | 1 | 5 | 2026-08-10 .. 2026-08-10 (decided_at) | 2026-11-18 .. 2026-11-18 |
| Capstone | pre_alerts silver (replay, TELEMETRY) | Yes | `_prueba_modelo_v2/alerts/silver/capstone/pre_alerts/…` | TEMPORARY (_prueba_modelo_v2) | 10 | 24,968 | 2025-12-29 .. 2026-11-23 (observed_end) | 2026-11-30 .. 2026-12-03 |
| Capstone | pre_alerts silver (backtest, OIL) | Yes | `alerts/golden/capstone/backtest/silver/pre_alerts/…` | TEMPORARY (backtest) | 1 | 1 | 2026-10-13 .. 2026-10-13 (observed_end) | 2026-11-18 .. 2026-11-18 |
| Capstone | backtest gold/alerts (OIL) | Yes | `alerts/golden/capstone/backtest/gold/alerts/alerts.parquet` | TEMPORARY (backtest) | 1 | 1 | 2026-10-13 .. 2026-10-13 (alert_date) | 2026-11-18 .. 2026-11-18 |
| Capstone | backtest gold/alert_evidence (OIL) | Yes | `alerts/golden/capstone/backtest/gold/alert_evidence/…` | TEMPORARY (backtest) | 1 | 1 | 2026-10-13 .. 2026-10-13 (time_start) | 2026-11-18 .. 2026-11-18 |
| Capstone | backtest gold/ai_analyses (OIL) | Yes | `alerts/golden/capstone/backtest/gold/ai_analyses/…` | TEMPORARY (backtest) | 1 | 1 | 2026-11-13 .. 2026-11-13 (generated_at) | 2026-11-18 .. 2026-11-18 |
| Capstone | backtest gold/pre_alert_decisions (OIL) | Yes | `alerts/golden/capstone/backtest/gold/pre_alert_decisions/…` | TEMPORARY (backtest) | 1 | 1 | 2026-10-14 .. 2026-10-14 (decided_at) | 2026-11-18 .. 2026-11-18 |
| Capstone | V2 alerts (subset v2_246d824e3d15cfb9, OIL) | Yes | `alerts/capstone/gold/subsets/v2_246d824e3d15cfb9/alerts.parquet` | TEMPORARY (test subset) | 1 | 3 | 2026-11-27 .. 2026-11-30 (alert_date) | 2026-12-01 .. 2026-12-01 |
| Capstone | V2 alert_evidence (subset v2_246…) | Yes | `alerts/capstone/gold/subsets/v2_246d824e3d15cfb9/alert_evidence.parquet` | TEMPORARY (test subset) | 1 | 3 | 2026-11-27 .. 2026-11-30 (time_start) | 2026-12-01 .. 2026-12-01 |
| Capstone | V2 ai_analyses (subset v2_246…) | Yes | `alerts/capstone/gold/subsets/v2_246d824e3d15cfb9/ai_analyses.parquet` | TEMPORARY (test subset) | 1 | 3 | 2026-11-30 .. 2026-12-01 (generated_at) | 2026-12-01 .. 2026-12-01 |
| CDA | telemetry silver/signals_minute | Yes | `_prueba_modelo_v2/telemetry/cda/silver/signals_minute/…` | TEMPORARY (_prueba_modelo_v2) | 30 | 2,277,054 | 2025-12-22 .. 2026-07-18 (ts) | 2026-12-01 .. 2026-12-04 |
| CDA | telemetry gold/signal_daily | Yes | `_prueba_modelo_v2/telemetry/cda/gold/signal_daily/…` | TEMPORARY (_prueba_modelo_v2) | 7 | 119,456 | 2026-01-06 .. 2026-07-19 (window_end) | 2026-12-01 .. 2026-12-04 |
| CDA | telemetry gold/component_status | Yes | `_prueba_modelo_v2/telemetry/cda/gold/component_status/…` | TEMPORARY (_prueba_modelo_v2) | 7 | 19,404 | 2026-01-05 .. 2026-07-19 (date) | 2026-12-01 .. 2026-12-04 |
| CDA | telemetry gold/events | Yes | `_prueba_modelo_v2/telemetry/cda/gold/events/…` | TEMPORARY (_prueba_modelo_v2) | 8 | 60,732 | 2026-01-01 .. 2026-07-18 (ts_start) | 2026-12-01 .. 2026-12-04 |
| CDA | telemetry gold/limits | Yes | `_prueba_modelo_v2/telemetry/cda/gold/limits/…` | TEMPORARY (_prueba_modelo_v2) | 7 | 238 | 2026-01-14 .. 2026-07-15 (computed_at) | 2026-12-01 .. 2026-12-04 |
| CDA | telemetry gold/signal_availability | Yes | `_prueba_modelo_v2/telemetry/cda/gold/signal_availability/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 176 | - | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/group_health_daily | Yes | `_prueba_modelo_v2/telemetry/cda/gold/group_health_daily/…` | TEMPORARY (_prueba_modelo_v2) | 4 | 10,010 | 2026-04-20 .. 2026-07-19 (date) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/signal_health_daily | Yes | `_prueba_modelo_v2/telemetry/cda/gold/signal_health_daily/…` | TEMPORARY (_prueba_modelo_v2) | 4 | 16,016 | 2026-04-20 .. 2026-07-19 (date) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/unit_status_daily | Yes | `_prueba_modelo_v2/telemetry/cda/gold/unit_status_daily/…` | TEMPORARY (_prueba_modelo_v2) | 4 | 1,001 | 2026-04-20 .. 2026-07-19 (date) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/telemetry_analyses | Yes | `_prueba_modelo_v2/telemetry/cda/gold/telemetry_analyses/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 286 | 2026-12-03 .. 2026-12-03 (generated_at) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/data_freshness | Yes | `_prueba_modelo_v2/telemetry/cda/gold/data_freshness/…` | TEMPORARY (_prueba_modelo_v2) | 4 | 13 | 2026-04-29 .. 2026-07-22 (date) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/health_snapshot/analyses | Yes | `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/analyses/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 286 | 2026-12-03 .. 2026-12-03 (generated_at) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/health_snapshot/components | Yes | `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/components/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 792 | 2026-07-06 .. 2026-07-17 (date) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/health_snapshot/freshness | Yes | `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/freshness/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 1 | 2026-07-22 .. 2026-07-22 (date) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/health_snapshot/groups | Yes | `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/groups/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 110 | 2026-07-17 .. 2026-07-17 (date) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/health_snapshot/signals | Yes | `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/signals/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 176 | 2026-07-17 .. 2026-07-17 (date) | 2026-12-04 .. 2026-12-04 |
| CDA | telemetry gold/health_snapshot/units | Yes | `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/units/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 11 | 2026-07-17 .. 2026-07-17 (date) | 2026-12-04 .. 2026-12-04 |
| Capstone | telemetry silver/signals_minute | Yes | `_prueba_modelo_v2/telemetry/capstone/silver/signals_minute/…` | TEMPORARY (_prueba_modelo_v2) | 34 | 8,481,270 | 2025-12-22 .. 2026-11-22 (ts) | 2026-11-30 .. 2026-12-03 |
| Capstone | telemetry gold/signal_daily | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/signal_daily/…` | TEMPORARY (_prueba_modelo_v2) | 9 | 971,705 | 2026-01-06 .. 2026-11-23 (window_end) | 2026-11-30 .. 2026-12-03 |
| Capstone | telemetry gold/component_status | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/component_status/…` | TEMPORARY (_prueba_modelo_v2) | 9 | 10,150 | 2026-01-05 .. 2026-11-22 (date) | 2026-11-30 .. 2026-12-03 |
| Capstone | telemetry gold/events | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/events/…` | TEMPORARY (_prueba_modelo_v2) | 10 | 386,385 | 2025-12-29 .. 2026-11-22 (ts_start) | 2026-11-30 .. 2026-12-03 |
| Capstone | telemetry gold/limits | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/limits/…` | TEMPORARY (_prueba_modelo_v2) | 8 | 1,776 | 2026-01-16 .. 2026-11-13 (computed_at) | 2026-11-30 .. 2026-12-03 |
| Capstone | telemetry gold/signal_availability | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/signal_availability/…` | TEMPORARY (_prueba_modelo_v2) | 4 | 7,000 | - | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/group_health_daily | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/group_health_daily/…` | TEMPORARY (_prueba_modelo_v2) | 4 | 46,200 | 2026-08-31 .. 2026-11-22 (date) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/signal_health_daily | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/signal_health_daily/…` | TEMPORARY (_prueba_modelo_v2) | 4 | 147,000 | 2026-08-31 .. 2026-11-22 (date) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/unit_status_daily | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/unit_status_daily/…` | TEMPORARY (_prueba_modelo_v2) | 4 | 4,200 | 2026-08-31 .. 2026-11-22 (date) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/telemetry_analyses | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/telemetry_analyses/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 1,850 | 2026-12-03 .. 2026-12-03 (generated_at) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/data_freshness | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/data_freshness/…` | TEMPORARY (_prueba_modelo_v2) | 3 | 12 | 2026-09-11 .. 2026-11-27 (date) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/health_snapshot/analyses | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/analyses/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 1,850 | 2026-12-03 .. 2026-12-03 (generated_at) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/health_snapshot/components | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/components/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 650 | 2026-11-09 .. 2026-11-21 (date) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/health_snapshot/freshness | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/freshness/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 1 | 2026-11-27 .. 2026-11-27 (date) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/health_snapshot/groups | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/groups/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 550 | 2026-11-21 .. 2026-11-21 (date) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/health_snapshot/signals | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/signals/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 1,750 | 2026-11-21 .. 2026-11-21 (date) | 2026-12-03 .. 2026-12-03 |
| Capstone | telemetry gold/health_snapshot/units | Yes | `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/units/…` | TEMPORARY (_prueba_modelo_v2) | 1 | 50 | 2026-11-21 .. 2026-11-21 (date) | 2026-12-03 .. 2026-12-03 |
| EMIN | telemetry events | Yes | `telemetry/emin/gold/events/…` | Production-style (final path not confirmed) | 7 | 376,001 | 2026-05-17 .. 2026-11-18 (ts_start) | 2026-11-18 .. 2026-11-18 |
| EMIN | telemetry component_status | Yes | `telemetry/emin/gold/component_status/…` | Production-style (final path not confirmed) | 1 | 2,114 | 2026-11-12 .. 2026-11-18 (date) | 2026-11-18 .. 2026-11-18 |
| EMIN | telemetry events_consolidated (silver, legacy csv) | Yes | `telemetry/silver/emin/events_consolidated_s3.csv` | Legacy (read by the dashboard today) | 1 | 46 | - | 2026-09-21 .. 2026-09-21 |
| CDA | native pre_alerts (telemetry/{c}/gold/pre_alerts) | No | `telemetry/cda/gold/pre_alerts/…` | Location named by the contracts | 0 | - | - | - |
| Capstone | native pre_alerts (telemetry/{c}/gold/pre_alerts) | No | `telemetry/capstone/gold/pre_alerts/…` | Location named by the contracts | 0 | - | - | - |
| EMIN | native pre_alerts (telemetry/{c}/gold/pre_alerts) | No | `telemetry/emin/gold/pre_alerts/…` | Location named by the contracts | 0 | - | - | - |
| Capstone | legacy golden limits (2 levels) | Yes | `telemetry/golden/capstone/limits/…` | Legacy (read by the dashboard today) | 1 | 37 | 2026-11-12 .. 2026-11-12 (computed_at) | 2026-11-17 .. 2026-11-17 |
| CDA | legacy golden limits (2 levels) | Yes | `telemetry/golden/cda/limits/…` | Legacy (read by the dashboard today) | 1 | 34 | 2026-11-12 .. 2026-11-12 (computed_at) | 2026-11-17 .. 2026-11-17 |
| Capstone | legacy alerts file.parquet (weekly) | Yes | `alerts/golden/capstone/{week}/file.parquet` | Legacy (read by the dashboard today) | 72 | 6,366 | 2025-07-12 .. 2026-11-30 (Timestamp) | 2026-12-04 .. 2026-12-04 |
| Capstone | legacy alerts telemetry.parquet (weekly) | Yes | `alerts/golden/capstone/{week}/telemetry.parquet` | Legacy (read by the dashboard today) | 27 | 382,119 | - | 2026-12-04 .. 2026-12-04 |
| Capstone | legacy _alert_index | Yes | `alerts/golden/capstone/_alert_index.parquet` | Legacy (read by the dashboard today) | 1 | 6,366 | - | 2026-12-04 .. 2026-12-04 |
| CDA | legacy alerts file.parquet (weekly) | Yes | `alerts/golden/cda/{week}/file.parquet` | Legacy (read by the dashboard today) | 54 | 152 | 2025-01-02 .. 2026-07-09 (Timestamp) | 2026-12-04 .. 2026-12-04 |
| CDA | legacy alerts telemetry.parquet (weekly) | Yes | `alerts/golden/cda/{week}/telemetry.parquet` | Legacy (read by the dashboard today) | 54 | 53,057 | - | 2026-12-04 .. 2026-12-04 |
| CDA | legacy _alert_index | Yes | `alerts/golden/cda/_alert_index.parquet` | Legacy (read by the dashboard today) | 1 | 152 | - | 2026-12-04 .. 2026-12-04 |
| EMIN | legacy alerts file.parquet (weekly) | Yes | `alerts/golden/emin/{week}/file.parquet` | Legacy (read by the dashboard today) | 99 | 782 | 2025-01-01 .. 2026-12-04 (Timestamp) | 2026-12-04 .. 2026-12-04 |
| EMIN | legacy _alert_index | Yes | `alerts/golden/emin/_alert_index.parquet` | Legacy (read by the dashboard today) | 1 | 782 | - | 2026-12-04 .. 2026-12-04 |
| Capstone | oil classified (golden) | Yes | `oil/golden/capstone/classified.parquet` | Current oil pipeline | 1 | 3,906 | 2023-12-31 .. 2026-12-01 (sampleDate) | 2026-12-04 .. 2026-12-04 |
| Capstone | oil stewart_limits_four (LIC/LIM/LSM/LSC) | Yes | `oil/golden/capstone/stewart_limits_four.parquet` | Current oil pipeline | 1 | 20 | - | 2026-12-04 .. 2026-12-04 |
| Capstone | oil silver | Yes | `oil/silver/CAPSTONE.parquet` | Current oil pipeline | 1 | 3,906 | 2023-12-31 .. 2026-12-01 (sampleDate) | 2026-12-04 .. 2026-12-04 |
| CDA | oil classified (golden) | Yes | `oil/golden/cda/classified.parquet` | Current oil pipeline | 1 | 5,528 | 2021-01-05 .. 2026-07-26 (sampleDate) | 2026-10-29 .. 2026-10-29 |
| CDA | oil stewart_limits_four (LIC/LIM/LSM/LSC) | Yes | `oil/golden/cda/stewart_limits_four.parquet` | Current oil pipeline | 1 | 310 | - | 2026-10-27 .. 2026-10-27 |
| CDA | oil silver | Yes | `oil/silver/CDA.parquet` | Current oil pipeline | 1 | 5,528 | 2021-01-05 .. 2026-07-26 (sampleDate) | 2026-10-27 .. 2026-10-27 |
| EMIN | oil classified (golden) | Yes | `oil/golden/emin/classified.parquet` | Current oil pipeline | 1 | 1,604 | 2023-05-15 .. 2026-11-22 (sampleDate) | 2026-12-04 .. 2026-12-04 |
| EMIN | oil stewart_limits_four (LIC/LIM/LSM/LSC) | Yes | `oil/golden/emin/stewart_limits_four.parquet` | Current oil pipeline | 1 | 716 | - | 2026-12-04 .. 2026-12-04 |
| EMIN | oil silver | Yes | `oil/silver/EMIN.parquet` | Current oil pipeline | 1 | 1,604 | 2023-05-15 .. 2026-11-22 (sampleDate) | 2026-12-04 .. 2026-12-04 |
| all | oil essays_elements.xlsx | Yes | `oil/essays_elements.xlsx` | reference | 1 | n/a | - | 2026-11-23 .. 2026-11-23 |
| EMIN | hourmeter_daily | Yes | `auxiliar/golden/emin/hourmeter_daily.parquet` | Current auxiliary pipeline | 1 | 48,515 | 2025-09-30 .. 2026-11-30 (date) | 2026-12-04 .. 2026-12-04 |
| all | ops runs ledger | Yes | `ops/runs/…` | Production run ledger | 51 | 51 | 2026-11-18 .. 2026-12-04 (started_at) | 2026-11-18 .. 2026-12-04 |
| all | reference/ folder (reference) | No | `reference/…` | Location named by the contracts | 0 | - | - | - |
| all | reference/ folder (alerts/reference) | No | `alerts/reference/…` | Location named by the contracts | 0 | - | - | - |
| all | reference/ folder (telemetry/reference) | No | `telemetry/reference/…` | Location named by the contracts | 0 | - | - | - |
| Capstone | legacy minute silver Telemetry_Wide_With_States | Yes | `telemetry/silver/capstone/Telemetry_Wide_With_States/*.parquet` | Legacy (read by the dashboard today) | 170 | 39,342,609 | 2023-09-04 .. 2026-11-30 (Fecha) | 2026-11-11 .. 2026-12-03 |
| CDA | legacy minute silver Telemetry_Wide_With_States | Yes | `telemetry/silver/cda/Telemetry_Wide_With_States/*.parquet` | Legacy (read by the dashboard today) | 316 | 22,728,419 | 2020-06-22 .. 2026-07-18 (Fecha) | 2026-09-21 .. 2026-09-21 |
| Capstone | legacy golden score_thresholds (production T_LIMIT_SCORE) | Yes | `telemetry/golden/capstone/score_thresholds/…` | Legacy (read by the dashboard today) | 1 | 35 | - | 2026-11-17 .. 2026-11-17 |
| CDA | legacy golden score_thresholds (production T_LIMIT_SCORE) | Yes | `telemetry/golden/cda/score_thresholds/…` | Legacy (read by the dashboard today) | 1 | 16 | - | 2026-11-17 .. 2026-11-17 |
| Capstone | legacy alerts_detail_wide_with_gps.csv (source of weekly telemetry.parquet) | Yes | `telemetry/golden/capstone/alerts_detail_wide_with_gps.csv` | Legacy (read by the dashboard today) | 1 | 382,119 | - | 2026-12-03 .. 2026-12-03 |
| CDA | legacy alerts_detail_wide_with_gps.csv | Yes | `telemetry/golden/cda/alerts_detail_wide_with_gps.csv` | Legacy (read by the dashboard today) | 1 | 53,057 | - | 2026-09-21 .. 2026-09-21 |
| all | _staging (pipeline commit staging, per-run copies) | Yes | `_staging/…` | Transient (pipeline commit staging) | 117 | 828 | not computed (mixed schemas) | 2026-11-18 .. 2026-12-04 |

### 1.3 File versions (SHA-256)

Single-file datasets: the SHA-256 of the file bytes. Multi-file datasets: a **dataset digest** = SHA-256 of the text lines `<path relative to data/> <file SHA-256>` for every file, sorted by path (reproduce with the script in Appendix A.2). Where the pipeline wrote a `_manifest.json`, its hash is compared in section 1.4.

| Client | Dataset | Files | Size (MB) | SHA-256 (file) or dataset digest (multi-file) |
|---|---|---:|---:|---|
| CDA | V2 alerts (test subset) | 1 | 0.1 | `e85250a0fc1093678f5c1310aed7e01bb60d60b1a1dd3688dcd0a3c11044be18` |
| CDA | V2 alert_evidence (test subset) | 1 | 28.2 | `3aa407e7986af61994f647826f5ff76310190f41560ab6beec7535dfe35f837f` |
| CDA | V2 ai_analyses (test subset) | 1 | 3.6 | `73e2817e87b74646d165cdd01f755a4f9b3cb326dd0d84a264c6b5156db86a5f` |
| CDA | V2 alerts (production) | 1 | 0.0 | `7a764bdcb56ab99acf2e3747855fa33305492869a3d29283e4bcef991ca46ac1` |
| CDA | V2 pre_alert_decisions (production) | 1 | 0.0 | `199427104e3ea369149f0606ae0defe8e2fe95e10094e3276b635d762b866937` |
| CDA | pre_alerts silver (production) | 1 | 0.0 | `309ef052149007ccdd2f09faaaec5fa7dc3fac90da7102c81312b752694f826d` |
| Capstone | V2 alerts (test subset) | 1 | 0.1 | `052bb2b22a5d263b9e85c93486fa849b8d90c87ba7094eec5f2470ff13ec7a48` |
| Capstone | V2 alert_evidence (test subset) | 1 | 60.0 | `e2b2b20b245878047e417cbf5cc1139bbd899b54673e57b062c17aaf97a3e9e9` |
| Capstone | V2 ai_analyses (test subset) | 1 | 2.5 | `c29b44a227754f54bcda3e9e28bd7459ac7920ec9665a3e4b5f2b511507969c0` |
| Capstone | V2 alerts (production) | 1 | 0.0 | `2797ce82333702e1ba321fc9dbb63a9c24670f80a93ae13e5157f67e347cf1aa` |
| Capstone | V2 alert_evidence (production) | 3 | 0.0 | `e9c862411442b90716596a18a0755801af3457ca1b436ac571493ca842c68c24` |
| Capstone | V2 ai_analyses (production) | 2 | 0.0 | `d523047c8132281818abbc8b4d1d3d77bffad0034b9e8efa928bbb88c0d6ec82` |
| Capstone | V2 pre_alert_decisions (production) | 2 | 0.0 | `acd51534dcc51401989c9e14c9ef21c37068ad7e53b81664c69c5f242140b8ff` |
| Capstone | pre_alerts silver (production) | 1 | 0.0 | `545df57f7c78a1193a0139885877769a39d907161e50ea877fa265d98d4ed401` |
| EMIN | V2 alerts (test subset) | 1 | 0.0 | `7b2eb1757f54ff5e0ed774191fd20d864f539261959a79f6fabc68f774e42654` |
| EMIN | V2 alert_evidence (test subset) | 1 | 0.0 | `f5d29bb22113ee3832d2d0a39c31c36e3f347fef6379b5085a23978ea1f8d714` |
| EMIN | V2 ai_analyses (test subset) | 1 | 0.0 | `4c9bcc1ca98f9d6d5c00efd0c502e572b84827a6b1a83ebf5f16b4e7adea86e6` |
| EMIN | V2 alerts (production) | 1 | 0.0 | `512770f92526992a1cc04823428e12df7bb4b2297139969d401bb8774d0804cd` |
| EMIN | V2 alert_evidence (production) | 1 | 0.0 | `6ccf5ff990d6ea8408542e21f4072cbd696ec2bdd0f32227d691e0cd9345af40` |
| EMIN | V2 ai_analyses (production) | 1 | 0.0 | `f9ef2c40f1c2c863f7563d751b238b49717339e6b004c148011e42db0e8e55af` |
| EMIN | V2 pre_alert_decisions (production) | 1 | 0.0 | `b34d1f7adbc17b93e6441256cedb32e1489e9525fceccdf7f0f2b74b29d12b44` |
| EMIN | pre_alerts silver (production) | 1 | 0.0 | `395ccd4992cca80a7004b8047d9b5ae9df90ee8a4906918ef2e43c86180ff2ba` |
| CDA | pre_alerts silver (replay, TELEMETRY) | 8 | 2.0 | `b6f3169704946731b32530dbd2eebe5c2f20e0dbfa48927b5b0ff996aaafcf64` |
| CDA | pre_alerts silver (backtest, OIL) | 1 | 0.0 | `a34702a60eed3e7baec9553f3ecb0a270a75520cb3bf732034d191907f0366bf` |
| CDA | backtest gold/alerts (OIL) | 1 | 0.0 | `9f31932ea4b5b9ed97d9a5909a700c7a011c426dc7879beb73135c75c9797ae4` |
| CDA | backtest gold/alert_evidence (OIL) | 1 | 0.0 | `939c182015ef5856e2f21df552b372bbddf50e2c51070e8d76ea0609016e978c` |
| CDA | backtest gold/ai_analyses (OIL) | 1 | 0.0 | `bb36ded144e5be7b2184c49b8ec498c2a6c149d4b44615d648ff011e33b8b88f` |
| CDA | backtest gold/pre_alert_decisions (OIL) | 1 | 0.0 | `74e147096fff1d8f01fc461d4293c4a6b3fc71de8b3a211586c2c8ecc5893b7f` |
| Capstone | pre_alerts silver (replay, TELEMETRY) | 10 | 5.8 | `51df4b2a40bdd7b3748fee23ea223cc0d0a4dcb501e22a6271eed0bf52bb51b4` |
| Capstone | pre_alerts silver (backtest, OIL) | 1 | 0.0 | `40dc3a46e06c7481a446e87ebabb143c7ff84a583ec0b868ff08cb4701420ea9` |
| Capstone | backtest gold/alerts (OIL) | 1 | 0.0 | `9359fa3839d85d3307cdf4b4b5f8410778ff00a2925bfbead9bc3f80c3c6dbeb` |
| Capstone | backtest gold/alert_evidence (OIL) | 1 | 0.0 | `0a1b7830c10b90518bc6304259952b452756a9f3d73255ec25f7aad2d974f550` |
| Capstone | backtest gold/ai_analyses (OIL) | 1 | 0.0 | `6654299a9dbc3d562a79c70ebea238d813c6ff368e34e9cd354f8987f2d3c532` |
| Capstone | backtest gold/pre_alert_decisions (OIL) | 1 | 0.0 | `e4a3655123343f5f7dfd7c7661f43845014da45fa6157667d1f1050c318a4b98` |
| Capstone | V2 alerts (subset v2_246d824e3d15cfb9, OIL) | 1 | 0.0 | `465d1ed80f230215d3a956d76d387968a0436f3a6aedf2a7edea67c0e6ab1cd0` |
| Capstone | V2 alert_evidence (subset v2_246…) | 1 | 0.0 | `30e85199ab2694b7c1258fc25838ca2181eb8b72c732a912ab763287fcb105c6` |
| Capstone | V2 ai_analyses (subset v2_246…) | 1 | 0.0 | `e717acd64c61f0193c498aa33bb4ce1c1136ea141428f19917e2e179d677dda8` |
| CDA | telemetry silver/signals_minute | 30 | 333.2 | `8c42cae2c54390db70d84101db0bccf2abb646d42b4b5a49a19668ad2efdbcb6` |
| CDA | telemetry gold/signal_daily | 7 | 7.5 | `9fd3b6bb353eaf2f66bc1fd3a825907e0da73c6dfd65bff062cbfff756283179` |
| CDA | telemetry gold/component_status | 7 | 0.5 | `3cc4fd4caaffc2f51b3f5c2c4086815e4eebaa8d9e3eade6d77a71d45aab372b` |
| CDA | telemetry gold/events | 8 | 3.6 | `162e465c53fc30f00fc0d88e019edcc597aeeb1d5c31e6e1cddcd5d9162c63fe` |
| CDA | telemetry gold/limits | 7 | 0.1 | `96d65848f424470113b129d6856a0d947b48eece43436869b06aa7246553c15e` |
| CDA | telemetry gold/signal_availability | 1 | 0.0 | `50e436b8e79047be0908c9084107f3047da8077014513c9dd62c8108a78faf81` |
| CDA | telemetry gold/group_health_daily | 4 | 0.2 | `b2fb9893f9caff98210667a9a63d7e6b7ae71f464a7e1b454694a0d0cedb284f` |
| CDA | telemetry gold/signal_health_daily | 4 | 0.8 | `24ce1c93bac1a15889dfdd6ca0bd95e9dc5caabca015e232f79b97ace6e6239f` |
| CDA | telemetry gold/unit_status_daily | 4 | 0.0 | `5f16b2cb1c2179984b168b22598a1f03917e2086321910c80867539265d57b2b` |
| CDA | telemetry gold/telemetry_analyses | 1 | 0.0 | `cf23590af9616c19ef910c2c457d26d93e2f23df2ac0fc15b6325ea97f67a08b` |
| CDA | telemetry gold/data_freshness | 4 | 0.0 | `27ee1b58fe859a945bbefa9a7bf558219379ead8136d38f36dfc3db4dee8109c` |
| CDA | telemetry gold/health_snapshot/analyses | 1 | 0.0 | `cf23590af9616c19ef910c2c457d26d93e2f23df2ac0fc15b6325ea97f67a08b` |
| CDA | telemetry gold/health_snapshot/components | 1 | 0.0 | `f5e69b1603dbb8b81dab8ce076d75460124345d8237706794a5edb3a30ee46ab` |
| CDA | telemetry gold/health_snapshot/freshness | 1 | 0.0 | `b7017719f6278be2113aed5d6ed588374c07c59c3bddb7b727cc224be8fc3b9c` |
| CDA | telemetry gold/health_snapshot/groups | 1 | 0.0 | `dc8f9d97309f6cca3735eede4485152e87866587c3605ad3790657ce27bd46e6` |
| CDA | telemetry gold/health_snapshot/signals | 1 | 0.0 | `d8fdae81cba1f1a27ea6d74128a42e1f535cd6b8a2853c08dbb5f18edfec48e9` |
| CDA | telemetry gold/health_snapshot/units | 1 | 0.0 | `6a69ca8d58bc9e4958cb655c2ae407c908db8eed902418a5223e6806b2452afd` |
| Capstone | telemetry silver/signals_minute | 34 | 1054.7 | `3b55158df18c7a2b338fa596da23cb130b0f7e6c0436eb189fec5a0334548c72` |
| Capstone | telemetry gold/signal_daily | 9 | 51.5 | `256e59f45a77831b14a8df1f3dbe9549f2663f8569ae74ec5f17b098fd66d5ba` |
| Capstone | telemetry gold/component_status | 9 | 1.2 | `915525298988b21f08d75594a670ef71dc87d8c9aafc8a8a5cfb96c72922d7ac` |
| Capstone | telemetry gold/events | 10 | 17.4 | `b2630f08c777afca9662abe5f25746782e1e718b0a68bf0577b0c781fb7185b4` |
| Capstone | telemetry gold/limits | 8 | 0.1 | `acced6823dfc687a352a7d14495ad598f2ce993b321ebaa54d9bd52c10e0a398` |
| Capstone | telemetry gold/signal_availability | 4 | 0.0 | `4908d7e402910066ba432d1f871136e49b6cb3944628e9948d80cb6ef0513a35` |
| Capstone | telemetry gold/group_health_daily | 4 | 0.8 | `eb41138e59494332e25eba5a11c0e9d57bf50698b18ac8d75fa00bfb354afc59` |
| Capstone | telemetry gold/signal_health_daily | 4 | 5.4 | `5286978d26a1978092dd7f109e68038389600af72a8d4a6c775c3751da776735` |
| Capstone | telemetry gold/unit_status_daily | 4 | 0.1 | `0ab9a399fac11c4e8681adb56eaeef996586afa48c52a074832a081d40da3f46` |
| Capstone | telemetry gold/telemetry_analyses | 1 | 0.1 | `bff71cb95f0fe823e2cd763bfcfc34de8a9fe88960063fa557a5bb83d94ac420` |
| Capstone | telemetry gold/data_freshness | 3 | 0.0 | `fa0b198948a24a163c78f1350c7042acdcad4dad8642dce44f9541aab498174a` |
| Capstone | telemetry gold/health_snapshot/analyses | 1 | 0.1 | `bff71cb95f0fe823e2cd763bfcfc34de8a9fe88960063fa557a5bb83d94ac420` |
| Capstone | telemetry gold/health_snapshot/components | 1 | 0.0 | `a7dae98c814ad61079e0bb1977dcb0af46d59532bf82d569318d5ea47227731d` |
| Capstone | telemetry gold/health_snapshot/freshness | 1 | 0.0 | `1ac973e8aecc0f899651b658a8897b47053371fe6f8ba2f0bfb8204d13446fe8` |
| Capstone | telemetry gold/health_snapshot/groups | 1 | 0.0 | `bd64b0c3e3d1e1ddfe5174225166b6bd21798f31b6aff057cad63fab7a42c07e` |
| Capstone | telemetry gold/health_snapshot/signals | 1 | 0.1 | `582e8cc0e61831c1f58147222d90223086f2d6d0ceff39c6a6e6350aa9f93c2f` |
| Capstone | telemetry gold/health_snapshot/units | 1 | 0.0 | `20b6f0fc9a3c936a57675e474031ae23852443035e3942251b0346a4e3279681` |
| EMIN | telemetry events | 7 | 27.2 | `4a6b5d1ba390d895d74bb079eaeca969c1533ac7a0a54d1403a80a9163efd223` |
| EMIN | telemetry component_status | 1 | 0.0 | `9d12db4d309e7e72a2db10725c653203cff3c7f26f3aa4c6c5301c14ddfab2a9` |
| EMIN | telemetry events_consolidated (silver, legacy csv) | 1 | 0.0 | `04a06109f24eae1ddab250bdaa6fd28adae3ca006b92dce342dd5067825e764a` |
| Capstone | legacy golden limits (2 levels) | 1 | 0.0 | `3aa76639cdf9e590d5f753615a6aa8e174bb516bf43ae6ca1df897f006e49fbb` |
| CDA | legacy golden limits (2 levels) | 1 | 0.0 | `c5eab42405f80566b1a2598d6e65ec59442f13eb4c8071bd9245ec91de65826c` |
| Capstone | legacy alerts file.parquet (weekly) | 72 | 1.9 | `3375d287491384f183394427f0db78b983fa557036cddce6bde47e06e5292cfa` |
| Capstone | legacy alerts telemetry.parquet (weekly) | 27 | 57.0 | `562819e4bfc7a6509f29648c2596e7128f159a7668de1b24a4cc3de4c5425ae4` |
| Capstone | legacy _alert_index | 1 | 0.1 | `a70581a4c02a88b00fde70f7cf1c57a507e80a9a2ee266446e9b788505b15c32` |
| CDA | legacy alerts file.parquet (weekly) | 54 | 1.0 | `9db1d2bb698d1da743d79a57669ef7610d73556535faf6427fdd9fe4438e5de5` |
| CDA | legacy alerts telemetry.parquet (weekly) | 54 | 6.2 | `3af795285374f3d1c3167becc854a6f6d292ca8b18dd6842f06ece6e4061a6d5` |
| CDA | legacy _alert_index | 1 | 0.0 | `f0fc7f843c4a169cfb701ae4331639395dfd5f86df7c6c12fa85687ee7e5d199` |
| EMIN | legacy alerts file.parquet (weekly) | 99 | 1.7 | `2a6b7b3bcc5a32dba828729a25a0a2f230daef1e82b42b4fc3e592556a462132` |
| EMIN | legacy _alert_index | 1 | 0.0 | `d5d1c4ffd380b3c9f09b13ab9c2f0edd3c48e71e53177a09db143cd17ce1b73b` |
| Capstone | oil classified (golden) | 1 | 1.1 | `7f19f48b3e0d61d050d1951f8a697e94b2bd2c2782b9982a0b100dd7f95a55ee` |
| Capstone | oil stewart_limits_four (LIC/LIM/LSM/LSC) | 1 | 0.0 | `d030211c7a622c730e08aca4dd5a2c81e8e242c1fcad9e7226facd9469160578` |
| Capstone | oil silver | 1 | 0.9 | `5ba894080aeeb361163b527cd002787a6f774f60499dac5bcc04084488c662e3` |
| CDA | oil classified (golden) | 1 | 1.4 | `8b5b921631a423dd5973ccf0d406d3aba398dd3074f20433b11e2d6c57c926c1` |
| CDA | oil stewart_limits_four (LIC/LIM/LSM/LSC) | 1 | 0.0 | `b8cb4b793a15937ec92ea5018592af1fa3519ddce73ba368757ead3f7a84781e` |
| CDA | oil silver | 1 | 0.9 | `f6b711820351e590dd385cbcadfbcf027307da858950ea91c8bb8180f19a9a82` |
| EMIN | oil classified (golden) | 1 | 0.5 | `8173abeaa49225119ef5e122ffc4768260a9fdfe07bb04b116c3233a0abdb161` |
| EMIN | oil stewart_limits_four (LIC/LIM/LSM/LSC) | 1 | 0.0 | `11b177beec17781a74f83bf9b6be621f52511f042a63f896065a457be426a1d1` |
| EMIN | oil silver | 1 | 0.3 | `23f5b1bb712ff88f20bee17b02becdfa76300a4edf926ba36dde50a9a6925854` |
| all | oil essays_elements.xlsx | 1 | 0.0 | `7e8d841c075e5c7c9796345efd6db7e7a113111f9630dce5dca44571914b0bf1` |
| EMIN | hourmeter_daily | 1 | 0.8 | `63e484117e098463487b7e5b3dd6d3cdf4bbd4acac66ab10f71253103aee9202` |
| all | ops runs ledger | 51 | 0.4 | `0cf93c2a025d4ab27e08bad22c1858d8d9fb7ce59cc9bf2d428c006f689002c6` |
| Capstone | legacy minute silver Telemetry_Wide_With_States | 170 | 4723.7 | `454a8a9f3e865bbec268c5769f252d2dc0d05cd73724de0054d7ad5ea1faa635` |
| CDA | legacy minute silver Telemetry_Wide_With_States | 316 | 3768.1 | `1637523cfa50d53864cb429d940d0403267b00bc5253c41c9448a1483568b520` |
| Capstone | legacy golden score_thresholds (production T_LIMIT_SCORE) | 1 | 0.0 | `97cbfec19eb6fe05879b4b124d8983226e912ad75bb4a00c62eef8979b0fe9c1` |
| CDA | legacy golden score_thresholds (production T_LIMIT_SCORE) | 1 | 0.0 | `c0e1d142d84a4cbe64897c9fecd626cdef44b5bcd8bce5deb9981fd0cf387b43` |
| Capstone | legacy alerts_detail_wide_with_gps.csv (source of weekly telemetry.parquet) | 1 | 322.7 | `80d52cb3d6f593d1d801a04894d49ed4a4ddbf86996d4fa7976ddd6124397617` |
| CDA | legacy alerts_detail_wide_with_gps.csv | 1 | 17.6 | `c679b30f9eaf9005dc4752cdedf8743d19de64c9d47c59b1dedd9152eb69ac69` |
| all | _staging (pipeline commit staging, per-run copies) | 117 | 1.1 | `d80f8ef690593dff2dae344ba77a8c581bfb698ec7899dd0f1884dd19fdf9339` |


### 1.4 Manifests and version identifiers

| Check | Result |
|---|---|
| Test subsets (`subsets/test/_manifest.json`, 3 clients × 3 files) | The manifest lists, per file, `rows` and `sha256`. All 9 SHA-256 values equal the SHA-256 of the file bytes read today (the values in 1.3), and the row counts equal the parquet row counts. CDA manifest extras: `source` = `replay_c0cac5b4e4954c834c7b72ea`, `message_type` = `GENERIC_TEMPLATE_NO_AI`, `source_evidence_coverage` = `{HASH_MATCH: 166220, REVISED: 10}`. Capstone `source` = `replay_e1a80780cf0115a50c3a8206`. EMIN manifest carries `subset_id` = `v2_246d824e3d15cfb9` and `source` = `alerts_f8b12086d5be1952793b2352`. |
| Subset `capstone/gold/subsets/v2_246d824e3d15cfb9` | Same manifest layout; its three file hashes equal the file bytes. |
| Production-incremental and replay telemetry partitions (`_manifest.json` next to each `part-0.parquet`) | Keys: `client, code_version, content_sha256, contract_version, dataset, inputs, max_event_time, min_event_time, partition, quality, reference_version, row_count, run_id, written_at`. **`content_sha256` differs from the SHA-256 of the file bytes in 228 of 228 manifests checked** (table below). `row_count` equals the parquet row count in 226 of 228; the two exceptions are the `ops/runs` manifests, which describe only the first run file of folders that hold 22 and 23 run files. It is therefore a content hash computed by the pipeline, not a file hash. Use the file SHA-256 of section 1.3 to identify a file version; use `content_sha256` only to compare with the pipeline's own records. |
| `contract_version` stamped in manifests | `0.3.1` in every V2 manifest except the two backtest folders (`0.3.0`). |
| `code_version` stamped in manifests | Replay data: `b34b70f4cde492…` and `53c3df58881246…` (and `c70b10c7a3a2fa…` for one Capstone limits version). Production-incremental gold: `87a2494+CLEAN` (current), `8727806b4f02e8…` and `WORKTREE:…` (earlier). EMIN telemetry: `95a24dc209e891…`. Legacy limits / score thresholds: `0a98d5a56047ab…`. A `WORKTREE:` prefix means the run used uncommitted code. The repository itself is not on this machine, so no commit could be resolved (`NOT VERIFIED`). |
| `reference_version` | Capstone replay `seed-394af7580f11bdf3`, Capstone production `seed-fbdb2591c84bf6d9`; CDA replay `seed-c21b1b04dbb68c5c`, CDA production `seed-cccaf5b7aea8d26c`; EMIN `seed-5636a161403b1fbf`. The reference data these seeds identify is not on disk (section 1.6). |

**Manifests per dataset** (every `_manifest.json` outside `subsets/`, `backtest/` and `_staging/`; 228 manifests in 57 dataset folders). The `content_sha256` of a single-manifest dataset is shown; for partitioned datasets each partition has its own manifest. File SHA-256 values are in section 1.3.

| Dataset (manifest folder, `data/` relative) | Manifests | Σ manifest `row_count` | Σ parquet rows | Manifests with `row_count` = parquet rows | Distinct `run_id` | Manifests with `content_sha256` = file SHA-256 | `content_sha256` (single manifest) |
|---|---:|---:|---:|---:|---:|---:|---|
| `_prueba_modelo_v2/alerts/silver/capstone/pre_alerts/source=TELEMETRY/month=YYYY-MM` | 10 | 24,968 | 24,968 | 10/10 | 9 | 0/10 | (many) |
| `_prueba_modelo_v2/alerts/silver/cda/pre_alerts/source=TELEMETRY/month=YYYY-MM` | 8 | 8,192 | 8,192 | 8/8 | 8 | 0/8 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/component_status/month=YYYY-MM` | 9 | 10,150 | 10,150 | 9/9 | 8 | 0/9 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/data_freshness/month=YYYY-MM` | 3 | 12 | 12 | 3/3 | 3 | 0/3 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/events/month=YYYY-MM` | 10 | 386,385 | 386,385 | 10/10 | 9 | 0/10 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/group_health_daily/month=YYYY-MM` | 4 | 46,200 | 46,200 | 4/4 | 4 | 0/4 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/analyses` | 1 | 1,850 | 1,850 | 1/1 | 1 | 0/1 | `415ef83eabee9068070c501383b19b6db3fe64563bfbd003051805c77f8ed1fe` |
| `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/components` | 1 | 650 | 650 | 1/1 | 1 | 0/1 | `d9c3fa2d4c85dd81bcb221ef734103a3f3370db529e564d15315a637867d6e51` |
| `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/freshness` | 1 | 1 | 1 | 1/1 | 1 | 0/1 | `294f296cfd025ea5d057399e3763e465e16403bbf6d676ed514cb78244a6fb40` |
| `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/groups` | 1 | 550 | 550 | 1/1 | 1 | 0/1 | `1405976bab0b2467cfc4f0cc13968f25aa71f735e76aba206671cf5f68b09923` |
| `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/signals` | 1 | 1,750 | 1,750 | 1/1 | 1 | 0/1 | `4fe075f57be8a3c143beac3d36cf90b535453e051f57b0e67f043cdb4a5c413c` |
| `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/units` | 1 | 50 | 50 | 1/1 | 1 | 0/1 | `ea3cff30eddf430f5e023617d13468e2bf6e459ae5ba636c9a5b12fa8a558c52` |
| `_prueba_modelo_v2/telemetry/capstone/gold/limits/limits_version=YYYYMMDD` | 8 | 1,776 | 1,776 | 8/8 | 8 | 0/8 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/signal_availability/limits_version=YYYYMMDD` | 4 | 7,000 | 7,000 | 4/4 | 4 | 0/4 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/signal_daily/month=YYYY-MM` | 9 | 971,705 | 971,705 | 9/9 | 8 | 0/9 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/signal_health_daily/month=YYYY-MM` | 4 | 147,000 | 147,000 | 4/4 | 4 | 0/4 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/gold/telemetry_analyses/month=YYYY-MM` | 1 | 1,850 | 1,850 | 1/1 | 1 | 0/1 | `415ef83eabee9068070c501383b19b6db3fe64563bfbd003051805c77f8ed1fe` |
| `_prueba_modelo_v2/telemetry/capstone/gold/unit_status_daily/month=YYYY-MM` | 4 | 4,200 | 4,200 | 4/4 | 4 | 0/4 | (many) |
| `_prueba_modelo_v2/telemetry/capstone/silver/signals_minute/iso_year=YYYY/iso_week=WW` | 34 | 8,481,270 | 8,481,270 | 34/34 | 29 | 0/34 | (many) |
| `_prueba_modelo_v2/telemetry/cda/gold/component_status/month=YYYY-MM` | 7 | 19,404 | 19,404 | 7/7 | 7 | 0/7 | (many) |
| `_prueba_modelo_v2/telemetry/cda/gold/data_freshness/month=YYYY-MM` | 4 | 13 | 13 | 4/4 | 4 | 0/4 | (many) |
| `_prueba_modelo_v2/telemetry/cda/gold/events/month=YYYY-MM` | 8 | 60,732 | 60,732 | 8/8 | 8 | 0/8 | (many) |
| `_prueba_modelo_v2/telemetry/cda/gold/group_health_daily/month=YYYY-MM` | 4 | 10,010 | 10,010 | 4/4 | 4 | 0/4 | (many) |
| `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/analyses` | 1 | 286 | 286 | 1/1 | 1 | 0/1 | `74487aa4301e0199471a49a95d02c7922cc23f2dd00ce9def45989f9c398254e` |
| `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/components` | 1 | 792 | 792 | 1/1 | 1 | 0/1 | `03d4e5289dff0f7bcd5281ba63394970b28809681623bb1da9b2cb75e4466653` |
| `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/freshness` | 1 | 1 | 1 | 1/1 | 1 | 0/1 | `a55b4918e8795325763e3eb28817de19306ad2328895e3edf62dde150b76d191` |
| `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/groups` | 1 | 110 | 110 | 1/1 | 1 | 0/1 | `7208537cc225d93189ecc0a2eb777a8b4dca3b06abbdae6a5d0b01ab2d974660` |
| `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/signals` | 1 | 176 | 176 | 1/1 | 1 | 0/1 | `792d3733d335079922f1f5b602b774c1c4fa61cca3dc79c7e86699d1e66a33f3` |
| `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/units` | 1 | 11 | 11 | 1/1 | 1 | 0/1 | `a99dde33604fe42b28647539e5774cd5a0513745e77fde6fba47573e684e68bd` |
| `_prueba_modelo_v2/telemetry/cda/gold/limits/limits_version=YYYYMMDD` | 7 | 238 | 238 | 7/7 | 7 | 0/7 | (many) |
| `_prueba_modelo_v2/telemetry/cda/gold/signal_availability/limits_version=YYYYMMDD` | 1 | 176 | 176 | 1/1 | 1 | 0/1 | `f6a15a0c27d612405c79259abff5408920f627d3b6d09a61d577b4d553276b96` |
| `_prueba_modelo_v2/telemetry/cda/gold/signal_daily/month=YYYY-MM` | 7 | 119,456 | 119,456 | 7/7 | 7 | 0/7 | (many) |
| `_prueba_modelo_v2/telemetry/cda/gold/signal_health_daily/month=YYYY-MM` | 4 | 16,016 | 16,016 | 4/4 | 4 | 0/4 | (many) |
| `_prueba_modelo_v2/telemetry/cda/gold/telemetry_analyses/month=YYYY-MM` | 1 | 286 | 286 | 1/1 | 1 | 0/1 | `74487aa4301e0199471a49a95d02c7922cc23f2dd00ce9def45989f9c398254e` |
| `_prueba_modelo_v2/telemetry/cda/gold/unit_status_daily/month=YYYY-MM` | 4 | 1,001 | 1,001 | 4/4 | 4 | 0/4 | (many) |
| `_prueba_modelo_v2/telemetry/cda/silver/signals_minute/iso_year=YYYY/iso_week=WW` | 30 | 2,277,054 | 2,277,054 | 30/30 | 28 | 0/30 | (many) |
| `alerts/capstone/gold/ai_analyses/month=YYYY-MM` | 2 | 44 | 44 | 2/2 | 2 | 0/2 | (many) |
| `alerts/capstone/gold/alert_evidence/month=YYYY-MM` | 3 | 25 | 25 | 3/3 | 3 | 0/3 | (many) |
| `alerts/capstone/gold/alerts` | 1 | 24 | 24 | 1/1 | 1 | 0/1 | `ad636d6b575b08f806dd9853fdf1f3c6afa010396c9874f2d2e5dd98b40dec4a` |
| `alerts/capstone/gold/pre_alert_decisions/month=YYYY-MM` | 2 | 24 | 24 | 2/2 | 2 | 0/2 | (many) |
| `alerts/cda/gold/alerts` | 1 | 0 | 0 | 1/1 | 1 | 0/1 | `49755d459abc3940ee3aab5e1dd9a60a481f26d84ec42eabcd473861b322acc6` |
| `alerts/cda/gold/pre_alert_decisions/month=YYYY-MM` | 1 | 15 | 15 | 1/1 | 1 | 0/1 | `ebf0186645a3132a1318cd56a28676059e3c4356de2af5f72be549eba29711e6` |
| `alerts/emin/gold/ai_analyses/month=YYYY-MM` | 1 | 21 | 21 | 1/1 | 1 | 0/1 | `70d04c6f529e24a3e6b11be44d5218228f294c7f7e9945c88155a9a64d7ed146` |
| `alerts/emin/gold/alert_evidence/month=YYYY-MM` | 1 | 12 | 12 | 1/1 | 1 | 0/1 | `177e4f478ab2cfabec3380e94d4dde0c31259b9a12463588984f19395ae776c3` |
| `alerts/emin/gold/alerts` | 1 | 3 | 3 | 1/1 | 1 | 0/1 | `c498ec7ae96b7506e8c4e86d82b7470d934441dcbf115710997992dafef68e76` |
| `alerts/emin/gold/pre_alert_decisions/month=YYYY-MM` | 1 | 5 | 5 | 1/1 | 1 | 0/1 | `7dfdaea3d3ef33c3cb51f66aa49714cdfbb1430a624a1b9745c0531701a5d7b6` |
| `alerts/silver/capstone/pre_alerts/source=TELEMETRY/month=YYYY-MM` | 1 | 3 | 3 | 1/1 | 1 | 0/1 | `5423d342d3c83ec7249b682b2437b498520bbcbeeb0c7809b3a40e6672db72ac` |
| `alerts/silver/cda/pre_alerts/source=TELEMETRY/month=YYYY-MM` | 1 | 10 | 10 | 1/1 | 1 | 0/1 | `eb634c37e3a6b1b292ff33bfc1baa876078f917c753c5efb60f71ae760f89ab6` |
| `alerts/silver/emin/pre_alerts/source=TELEMETRY/month=YYYY-MM` | 1 | 5 | 5 | 1/1 | 1 | 0/1 | `31f974f7374f6baca69035ca746ca5b4f48367e9e21a3011da665a2ec1bfaff5` |
| `ops/runs/pipeline=AI/month=YYYY-MM` | 1 | 1 | 22 | 0/1 | 1 | 0/1 | `c377d60bbc9a651a94d5f59c8ac0ea0e775f8204ac6d6f6d2b52449bf14bef34` |
| `ops/runs/pipeline=ALERTS/month=YYYY-MM` | 1 | 1 | 23 | 0/1 | 1 | 0/1 | `a73682f2247e0f3835bb3f45ea9fec2d6804d05024995c75f4dde844c0240cc6` |
| `telemetry/emin/gold/component_status/month=YYYY-MM` | 1 | 2,114 | 2,114 | 1/1 | 1 | 0/1 | `d7a843bf93fc4ddb0cc3b2ee9f20815244f5eaeac6eeb22edd8700c508b4c548` |
| `telemetry/emin/gold/events/month=YYYY-MM` | 7 | 376,001 | 376,001 | 7/7 | 1 | 0/7 | (many) |
| `telemetry/golden/capstone/limits/limits_version=YYYYMMDD` | 1 | 37 | 37 | 1/1 | 1 | 0/1 | `855fdbd0b0a20bdf1f5c82cfa122a1a0f86de2638f8fa85cfc4c3a6f308b3029` |
| `telemetry/golden/capstone/score_thresholds/limits_version=YYYYMMDD` | 1 | 35 | 35 | 1/1 | 1 | 0/1 | `f195447cef6689a5bdf2bfc0ddb75488642b24e9c75c905ff243dc0c777bc7e9` |
| `telemetry/golden/cda/limits/limits_version=YYYYMMDD` | 1 | 34 | 34 | 1/1 | 1 | 0/1 | `a8b4ab4d1bf8a807cbcb37629b7d2ebbbc5dfc5331b635f2d965f7da15bdad94` |
| `telemetry/golden/cda/score_thresholds/limits_version=YYYYMMDD` | 1 | 16 | 16 | 1/1 | 1 | 0/1 | `5e8a57ff1eb503150e726d4f283ca27403826ef6e21992d560dcf4f0f9ef9da2` |

### 1.5 Refresh frequency and writer process

"Evidence" is what was read on disk; the pipeline code and its documentation (`documentation/alerts/production_incremental.md`) are not on this machine, so the schedule itself is `NOT VERIFIED`; only observed behaviour is reported.

| Dataset family | Observed refresh | Writer process (as recorded in the data) |
|---|---|---|
| V2 test subsets | One-off export. All files modified 2026-12-01; no later change. No schedule. | A replay export (manifest `source` = replay run id). Code `NOT VERIFIED`. |
| Production-incremental gold, **Capstone** | `ops/runs` ledger: 17 `ALERTS` runs between 2026-11-18 20:05 and 2026-12-04 06:12 UTC; since 2026-11-24 one run per working day between 05:02 and 06:12 UTC (none on Saturday 2026-11-28 or Sunday 2026-11-29: gap 80.5 h), plus one extra run on 2026-11-30 at 13:37 UTC. The longest gap (115.5 h, 2026-11-19 → 2026-11-23) is before the daily cadence started. 17 separate `AI` runs (2026-11-18 → 2026-12-02 07:12 UTC; none on 12-03 and 12-04; the reason is not recorded). Every run: `status` SUCCESS, `mode` INCREMENTAL. | `pipeline=ALERTS` and `pipeline=AI` runs of the V2 alerts pipeline (`run_id` prefixes `alerts_` / `ai_`; `code_version` `87a2494+CLEAN`). |
| Production-incremental gold, **CDA** | 4 `ALERTS` runs, all between 2026-11-18 20:26 and 2026-11-19 00:29 UTC. **No run since 2026-11-19.** `alerts` is empty; 15 `pre_alert_decisions` (STALE 13, COMPONENT_OUT_OF_SCOPE 2). Watermark `pre_alerts` = 2026-07-12T19:59Z. | Same pipeline. |
| Production-incremental gold, **EMIN** | 6 `ALERTS` runs and 7 `AI` runs, all between 2026-11-18 21:15 and 2026-11-19 00:29 UTC. **No run since 2026-11-19.** Watermarks: `events` 2026-11-18T07:25:37Z, `component_status` 2026-11-18T07:28:31Z. | Same pipeline. |
| Production pre-alerts (silver, TELEMETRY) | One partition per client, written 2026-11-18. Capstone has 3 rows (last `observed_end` 2026-11-12), CDA 10 (2026-07-12), EMIN 5 (2026-11-17). Not refreshed since, although Capstone alerts keep being written (they are oil-driven). | Alerts pipeline (`code_version` `38664c7c3035c4…`, EMIN `WORKTREE:c3afb…`). |
| Replay telemetry and replay pre-alerts | Written in batches: Capstone 2026-11-27 → 2026-12-03, CDA 2026-12-01 → 2026-12-04 (manifest `written_at`). `health_snapshot` and the `*_health_daily`, `unit_status_daily`, `signal_availability`, `telemetry_analyses`, `data_freshness` tables were written 2026-12-03/04 only. No telemetry runs appear in the `ops/runs` ledger. Looks like manual replay batches, not a schedule. Several files had a modification time of 2026-12-04 when read, so **these folders are still changing**. | Telemetry pipeline, replay mode (`code_version` `b34b70f4cde492…`, `53c3df58881246…`). |
| EMIN telemetry (`telemetry/emin/gold`) | One write on 2026-11-18; last event 2026-11-18, `component_status` 2026-11-12 → 2026-11-18. 16 days old at the check date. | Telemetry pipeline (`code_version` `95a24dc209e891…`). |
| Legacy alerts `alerts/golden/{client}/…` | All week folders have modification time 2026-12-04 (sync). Content ends: Capstone 2026-11-30, EMIN 2026-12-04 (`Timestamp`), **CDA 2026-07-09**. | Legacy pipeline. `NOT VERIFIED` (code not on disk). |
| Legacy minute silver `Telemetry_Wide_With_States` | Capstone to 2026-11-30 (files modified 2026-11-11 → 2026-12-03); CDA to 2026-07-18 (modified 2026-09-21). | Legacy pipeline. `NOT VERIFIED`. |
| Oil `classified` / `stewart_limits_four` | Capstone and EMIN modified 2026-12-04 (last `sampleDate` 2026-12-01 and 2026-11-22); CDA modified 2026-10-29 (last `sampleDate` 2026-07-26). | Existing oil pipeline. `NOT VERIFIED`. |
| `ops/runs` ledger | One parquet per run, appended. 51 runs between 2026-11-18 and 2026-12-04. | The pipelines themselves. |
| EMIN `hourmeter_daily`, `sampling_frequency` | `hourmeter_run.json` records a run started 2026-12-04T22:31:24Z. | Hour-meter script. |

### 1.6 Reference data and other datasets not found

| Spec item | Found? | What exists instead |
|---|---|---|
| Unit aliases | **No** | Nothing local. Unit ids differ in style between datasets (Q12). |
| Oil compartment map | **No** | The Capstone manifests cite a container path (`/app/reference/capstone/oil_compartment_map.csv`) that is not on this machine. |
| Component taxonomy | **No** (as a file) | The mapped values are columns of the V2 tables: `component`, `component_display_es`, `component_criticality`, `position`. |
| Signal catalog | **No** (as a file) | `signal_id`, `signal_class`, `component`, `subsystem`, `model_group` appear in `signal_daily` and `signal_availability`. Legacy proxies exist and were opened: `telemetry/component_signals_mapping.json`, `telemetry/config/cda/{signal_registry,equipment_registry,diagnostic_rules}.yaml`, `auxiliar/dataset_columns.json`. |
| Event catalog | **No** (as a file) | `event_type_id`, `event_label`, `domain`, `component`, `is_health_relevant`, `fault_type` in `events`. |
| Operating states | **No separate dataset** | Columns: `operating_state`, `state_group`, `is_evaluable` in the minute table; `operating_state` in `signal_daily` and `limits`. Legacy minute data has `Estado`, `EstadoMaquina`, `EstadoCarga`. EMIN: none. |
| `pre_alerts` in the contract location `telemetry/{client}/gold/pre_alerts` | **No** (all 3 clients) | Pre-alerts live under `alerts/silver/…` (production) and `_prueba_modelo_v2/alerts/silver/…` (replay). |
| OIL pre-alerts in production | **No** | Only in the backtest folders (Capstone 1 row, CDA 5 rows). 20 of the 21 `trigger_pre_alert_id` values of the Capstone oil alerts are not in any local pre-alert table. |
| `alert_evidence` / `ai_analyses` production for CDA | **No** | Only the test subset. |
| Legacy compatibility view (`alerts_contracts.md` §8) | **No** | See Q13. |
| `handoff_alertas_v2.md`, contracts 0.3.1, `reference_contracts.md` 0.3.1, pipeline repository | **No** | Only the 0.2.0 contracts in `Proyectos/telemetry_pipeline/documentation/contracts/` (repository `portizv26/telemetry_pipeline`, commit `8ccc4c3`, 2026-11-10). |

### 1.7 Check of the handoff counts

| Claim (spec / handoff) | Found | Verdict |
|---|---|---|
| Each test folder holds `alerts`, `alert_evidence`, `ai_analyses`, `_manifest.json` | All three folders hold exactly these four files | Confirmed |
| CDA: 645 alerts | 645 alerts, 166,230 evidence rows, 645 AI rows; `alert_date` 2025-12-31 → **2026-06-29** (`raised_at` ≤ 2026-06-30) | Count confirmed; the range ends in June, not July |
| CDA: generic template messages | 645 of 645 are `DETERMINISTIC_TEMPLATE`, one distinct text of 146 characters | Confirmed |
| Capstone: 539 alerts, Dec 2025 → May 2026 | 539 alerts, `alert_date` 2025-12-29 → 2026-05-03; 377,231 evidence rows; 539 AI rows | Confirmed |
| EMIN: 3 alerts | 3 alerts (`alert_date` 2026-11-14 → 2026-11-17), 12 evidence rows, 3 AI rows; identical to the production-incremental EMIN alerts | Confirmed |
| (implicit) the subsets are representative of all alert types | All 1,187 test alerts are `alert_type` `TELEMETRY` with `trigger_source` `TELEMETRY` | **Not true**: no oil or multi-technique alert in any test subset |

## 2. Schemas, keys, partitioning and samples

Types are the Arrow types in the first file of each source. `% null` is computed over all rows of the source. A `—` means the column does not exist in that source. Wide sample rows list only non-null fields and truncate values to 60 characters.

### 2.1 V2 alert datasets (gold)

#### alerts

Sources (rows): **CDA test** `alerts/cda/gold/subsets/test/alerts.parquet` (645 rows, 1 file(s)); **Capstone test** `alerts/capstone/gold/subsets/test/alerts.parquet` (539 rows, 1 file(s)); **EMIN test** `alerts/emin/gold/subsets/test/alerts.parquet` (3 rows, 1 file(s)); **Capstone prod** `alerts/capstone/gold/alerts/alerts.parquet` (24 rows, 1 file(s))

| # | column | type | % null CDA test | % null Capstone test | % null EMIN test | % null Capstone prod |
|---|---|---|---:|---:|---:|---:|
| 1 | `alert_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 2 | `client` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 3 | `unit_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 4 | `asset_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 5 | `equipment_type` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 6 | `component` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 7 | `position` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 8 | `alert_group` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 9 | `component_display_es` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 10 | `component_criticality` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 11 | `alert_type` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 12 | `trigger_source` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 13 | `trigger_pre_alert_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 14 | `trigger_detection_type` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 15 | `corroboration_status` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 16 | `severity` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 17 | `priority` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 18 | `raise_reason` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 19 | `repeat_count` | int32 / int64 / int32 | 0.0 | 0.0 | 0.0 | 0.0 |
| 20 | `previous_alert_id` | string / null / string | 18.0 | 34.0 | 100.0 | 70.8 |
| 21 | `first_observed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 |
| 22 | `last_observed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 |
| 23 | `alert_date` | date32[day] | 0.0 | 0.0 | 0.0 | 0.0 |
| 24 | `raised_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 |
| 25 | `n_pre_alerts` | int32 / int64 / int32 | 0.0 | 0.0 | 0.0 | 0.0 |
| 26 | `n_pre_alerts_telemetry` | int32 / int64 / int32 | 0.0 | 0.0 | 0.0 | 0.0 |
| 27 | `n_pre_alerts_oil` | int32 / int64 / int32 | 0.0 | 0.0 | 0.0 | 0.0 |
| 28 | `detection_types` | list<element: string> | 0.0 | 0.0 | 0.0 | 0.0 |
| 29 | `subjects` | list<element: string> | 0.0 | 0.0 | 0.0 | 0.0 |
| 30 | `subject_labels` | list<element: string> | 0.0 | 0.0 | 0.0 | 0.0 |
| 31 | `title` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 32 | `summary` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 33 | `policy_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 34 | `policy_version` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 35 | `reference_version` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 36 | `run_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |

**Key checked:** `alert_id` — CDA test: 0 duplicate(s) of 645; Capstone test: 0 duplicate(s) of 539; EMIN test: 0 duplicate(s) of 3; Capstone prod: 0 duplicate(s) of 24.

**Partitioning (observed):** CDA test: (none); Capstone test: (none); EMIN test: (none); Capstone prod: (none)

**Sample rows** (non-null fields only, values truncated):

- *CDA test, row 0:* `alert_id`=al_2f4c152ab0b3039e46bb, `client`=cda, `unit_id`=T_15, `asset_id`=T_15, `equipment_type`=HAUL_TRUCK, `component`=STEERING, `position`=ALL, `alert_group`=ALL, `component_display_es`=Dirección, `component_criticality`=MEDIUM, `alert_type`=TELEMETRY, `trigger_source`=TELEMETRY, `trigger_pre_alert_id`=pa_6ff230dba975e14b46f0, `trigger_detection_type`=SIGNAL_LIMIT_SCORE, `corroboration_status`=NOT_APPLICABLE, `severity`=MEDIUM, `priority`=P3, `raise_reason`=NEW, `repeat_count`=1, `first_observed_at`=2026-01-01 00:29:00+00:00, `last_observed_at`=2026-01-01 00:29:00+00:00, `alert_date`=2025-12-31, `raised_at`=2026-01-01 02:59:59.999999+00:00, `n_pre_alerts`=1, `n_pre_alerts_telemetry`=1, `n_pre_alerts_oil`=0, `detection_types`=['SIGNAL_LIMIT_SCORE'], `subjects`=['StrgOilTemp'], `subject_labels`=['Temperatura del aceite de dirección'], `title`=T_15 · Dirección · Temperatura del aceite de dirección, `summary`=Temperatura del aceite de dirección sobre su límite condenat…, `policy_id`=default, `policy_version`=1.1.0, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=replay_c0cac5b4e4954c834c7b72ea
- *CDA test, row 322:* `alert_id`=al_a784860c73eb7b7ba2c2, `client`=cda, `unit_id`=T_16, `asset_id`=T_16, `equipment_type`=HAUL_TRUCK, `component`=ENGINE, `position`=ALL, `alert_group`=ALL, `component_display_es`=Motor, `component_criticality`=HIGH, `alert_type`=TELEMETRY, `trigger_source`=TELEMETRY, `trigger_pre_alert_id`=pa_caa04a432bd43faa57ed, `trigger_detection_type`=SIGNAL_LIMIT_SCORE, `corroboration_status`=NOT_APPLICABLE, `severity`=MEDIUM, `priority`=P3, `raise_reason`=REPEAT, `repeat_count`=2, `previous_alert_id`=al_76c854908440994ead8a, `first_observed_at`=2026-02-20 05:30:00+00:00, `last_observed_at`=2026-02-20 05:30:00+00:00, `alert_date`=2026-02-20, `raised_at`=2026-02-21 02:59:59.999999+00:00, `n_pre_alerts`=1, `n_pre_alerts_telemetry`=1, `n_pre_alerts_oil`=0, `detection_types`=['SIGNAL_LIMIT_SCORE'], `subjects`=['RtLtExhTemp'], `subject_labels`=['Diferencia de temperatura de escape derecha-izquierda'], `title`=T_16 · Motor · Diferencia de temperatura de escape derecha-i…, `summary`=Diferencia de temperatura de escape derecha-izquierda sobre …, `policy_id`=default, `policy_version`=1.1.0, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=replay_c0cac5b4e4954c834c7b72ea
- *Capstone test, row 0:* `alert_id`=al_84aa9c984ef9c21839c7, `client`=capstone, `unit_id`=CA-58, `asset_id`=CA-58, `equipment_type`=HAUL_TRUCK, `component`=ENGINE, `position`=ALL, `alert_group`=ALL, `component_display_es`=Motor, `component_criticality`=HIGH, `alert_type`=TELEMETRY, `trigger_source`=TELEMETRY, `trigger_pre_alert_id`=pa_1d69c7634bc8a1edc724, `trigger_detection_type`=SIGNAL_LIMIT_SCORE, `corroboration_status`=NOT_APPLICABLE, `severity`=MEDIUM, `priority`=P3, `raise_reason`=NEW, `repeat_count`=1, `first_observed_at`=2025-12-29 04:57:00+00:00, `last_observed_at`=2025-12-29 04:57:00+00:00, `alert_date`=2025-12-29, `raised_at`=2025-12-30 02:59:59.999999+00:00, `n_pre_alerts`=1, `n_pre_alerts_telemetry`=1, `n_pre_alerts_oil`=0, `detection_types`=['SIGNAL_LIMIT_SCORE'], `subjects`=['ecu_temp_c'], `subject_labels`=['Temperatura de la ECU'], `title`=CA-58 · Motor · Temperatura de la ECU, `summary`=Temperatura de la ECU sobre su límite condenatorio 34 de 47 …, `policy_id`=default, `policy_version`=1.1.0, `reference_version`=seed-394af7580f11bdf3, `run_id`=replay_e1a80780cf0115a50c3a8206

#### alert_evidence

Sources (rows): **CDA test** `alerts/cda/gold/subsets/test/alert_evidence.parquet` (166,230 rows, 1 file(s)); **Capstone test** `alerts/capstone/gold/subsets/test/alert_evidence.parquet` (377,231 rows, 1 file(s)); **EMIN test** `alerts/emin/gold/subsets/test/alert_evidence.parquet` (12 rows, 1 file(s)); **Capstone prod** `alerts/capstone/gold/alert_evidence/**/*.parquet` (25 rows, 3 file(s))

| # | column | type | % null CDA test | % null Capstone test | % null EMIN test | % null Capstone prod |
|---|---|---|---:|---:|---:|---:|
| 1 | `alert_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 2 | `evidence_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 3 | `client` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 4 | `role` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 5 | `source` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 6 | `pre_alert_id` | string | 99.5 | 99.6 | 25.0 | 0.0 |
| 7 | `ref_type` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 8 | `dataset` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 9 | `partitions` | list<element: string> | 0.0 | 0.0 | 0.0 | 0.0 |
| 10 | `dataset_version` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 11 | `keys` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 12 | `time_start` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 |
| 13 | `time_end` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 |
| 14 | `snapshot` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 15 | `label` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 16 | `added_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 |
| 17 | `is_revised` | bool | 0.0 | 0.0 | 0.0 | 0.0 |

**Key checked:** `evidence_id` — CDA test: 0 duplicate(s) of 166,230; Capstone test: 0 duplicate(s) of 377,231; EMIN test: 0 duplicate(s) of 12; Capstone prod: 0 duplicate(s) of 25.

**Partitioning (observed):** CDA test: (none); Capstone test: (none); EMIN test: (none); Capstone prod: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM

**Sample rows** (non-null fields only, values truncated):

- *CDA test, row 0:* `alert_id`=al_2f4c152ab0b3039e46bb, `evidence_id`=evd_85d43c96620580fd26b5, `client`=cda, `role`=TRIGGER, `source`=TELEMETRY, `pre_alert_id`=pa_6ff230dba975e14b46f0, `ref_type`=TELEMETRY_SIGNAL_WINDOW, `dataset`=telemetry/silver/signals_minute, `partitions`=['iso_year=2026/iso_week=01'], `dataset_version`=e588116004f66969cf801fb0230ea0724065159a16487f79f3b4280607eb…, `keys`={"signal_ids": ["StrgOilTemp"], "unit_id": "T_15"}, `time_start`=2025-12-31 23:30:00+00:00, `time_end`=2026-01-01 00:29:00+00:00, `snapshot`={"n_critical": 2, "peak_value": 82.58333333333333}, `label`=Temperatura del aceite de dirección sobre su límite condenat…, `added_at`=2026-01-01 02:59:59.999999+00:00, `is_revised`=False
- *CDA test, row 83115:* `alert_id`=al_7b22091c4ced5f6dd949, `evidence_id`=evd_4036f62a8145ee3628bc, `client`=cda, `role`=CONTEXT, `source`=TELEMETRY, `ref_type`=TELEMETRY_SIGNAL_DAILY, `dataset`=telemetry/gold/signal_daily, `partitions`=['month=2026-02'], `dataset_version`=a8f432863ff369154980878155753381a31a2001a39d0eef0a44787a1727…, `keys`={"date": "2026-02-27", "operating_state": "IDLE", "signal_id…, `time_start`=2026-02-27 03:00:00+00:00, `time_end`=2026-02-28 03:00:00+00:00, `snapshot`={"condemning_above": 72.38873224026617, "condemning_below": …, `label`=Resumen diario de RtLtExhTemp el 2026-02-27 (IDLE), `added_at`=2026-04-22 03:59:59.999999+00:00, `is_revised`=False
- *Capstone test, row 0:* `alert_id`=al_263fe4dd0184cc93c7b0, `evidence_id`=evd_0025804eaec2cfab6905, `client`=capstone, `role`=CONTEXT, `source`=TELEMETRY, `ref_type`=TELEMETRY_EVENT, `dataset`=telemetry/gold/events, `partitions`=['month=2025-12'], `dataset_version`=da35a240e2d2576f2c61e6ea2c2d088ee2548639e8bedb37cdc209819191…, `keys`={"event_id": "ev_b615c38e217a53780270"}, `time_start`=2025-12-30 02:44:00+00:00, `time_end`=2025-12-30 02:48:00+00:00, `snapshot`={"event_type_id": "SIG:egt_06_c:ABOVE", "severity": "MEDIUM"…, `label`=egt_06_c, `added_at`=2025-12-31 02:59:59.999999+00:00, `is_revised`=False

#### ai_analyses

Sources (rows): **CDA test** `alerts/cda/gold/subsets/test/ai_analyses.parquet` (645 rows, 1 file(s)); **Capstone test** `alerts/capstone/gold/subsets/test/ai_analyses.parquet` (539 rows, 1 file(s)); **EMIN test** `alerts/emin/gold/subsets/test/ai_analyses.parquet` (3 rows, 1 file(s)); **Capstone prod** `alerts/capstone/gold/ai_analyses/**/*.parquet` (44 rows, 2 file(s))

| # | column | type | % null CDA test | % null Capstone test | % null EMIN test | % null Capstone prod |
|---|---|---|---:|---:|---:|---:|
| 1 | `analysis_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 2 | `client` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 3 | `alert_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 4 | `language` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 5 | `status` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 6 | `text` | string | 0.0 | 0.0 | 0.0 | 22.7 |
| 7 | `model` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 8 | `prompt_id` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 9 | `prompt_version` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 10 | `input_hash` | string | 0.0 | 0.0 | 0.0 | 0.0 |
| 11 | `input_evidence_ids` | list<element: string> | 0.0 | 0.0 | 0.0 | 0.0 |
| 12 | `generated_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 |
| 13 | `error` | string / null / string | 100.0 | 100.0 | 100.0 | 77.3 |
| 14 | `tokens_in` | int32 / int64 / int32 | 100.0 | 0.0 | 0.0 | 11.4 |
| 15 | `tokens_out` | int32 / int64 / int32 | 100.0 | 0.0 | 0.0 | 11.4 |

**Key checked:** `analysis_id` — CDA test: 0 duplicate(s) of 645; Capstone test: 0 duplicate(s) of 539; EMIN test: 0 duplicate(s) of 3; Capstone prod: 0 duplicate(s) of 44.

**Partitioning (observed):** CDA test: (none); Capstone test: (none); EMIN test: (none); Capstone prod: month=YYYY-MM, month=YYYY-MM

**Sample rows** (non-null fields only, values truncated):

- *CDA test, row 0:* `analysis_id`=ai_bc3f9757b6e18889a266, `client`=cda, `alert_id`=al_2f4c152ab0b3039e46bb, `language`=es, `status`=OK, `text`=Se registró una alerta de telemetría. Revisa la evidencia y …, `model`=DETERMINISTIC_TEMPLATE, `prompt_id`=alerts_message_es, `prompt_version`=1.0.0-cda-generic.1, `input_hash`=0a21796824745b48b711d2e839e641a2f773e8f217b931bdd832c94ca51f…, `input_evidence_ids`=['evd_998b5537a343c793f4cf', 'evd_85d43c96620580fd26b5'], `generated_at`=2026-12-01 19:05:56+00:00
- *CDA test, row 322:* `analysis_id`=ai_f95a20d3b554302fec65, `client`=cda, `alert_id`=al_a784860c73eb7b7ba2c2, `language`=es, `status`=OK, `text`=Se registró una alerta de telemetría. Revisa la evidencia y …, `model`=DETERMINISTIC_TEMPLATE, `prompt_id`=alerts_message_es, `prompt_version`=1.0.0-cda-generic.1, `input_hash`=da38e5a5c80bf08ff4b9cf2c94e12bac9fb3dca8d9f13bbde1ad28292bde…, `input_evidence_ids`=['evd_05d66cf2b46e7c3343cb', 'evd_06a583815da4c0407cad', 'ev…, `generated_at`=2026-12-01 19:05:56+00:00
- *Capstone test, row 0:* `analysis_id`=ai_54a9a59b6e3c0165500b, `client`=capstone, `alert_id`=al_84aa9c984ef9c21839c7, `language`=es, `status`=OK, `text`=Alerta: CA-58 · Motor · Temperatura de la ECU Fuente: Teleme…, `model`=gpt-6-luna, `prompt_id`=alerts_message_es, `prompt_version`=1.4.4, `input_hash`=60dedf8f94f21ca0dde7ca69a33668e06b81c9db86bb22ee1c5d4f2a8f5a…, `input_evidence_ids`=['evd_172f880357d12b739835', 'evd_1abd053e2bc5d8ff539b', 'ev…, `generated_at`=2026-12-01 19:06:39.402372+00:00, `tokens_in`=1896, `tokens_out`=975

#### pre_alert_decisions (production only; no test subset)

Sources (rows): **Capstone prod** `alerts/capstone/gold/pre_alert_decisions/**/*.parquet` (24 rows, 2 file(s)); **CDA prod** `alerts/cda/gold/pre_alert_decisions/**/*.parquet` (15 rows, 1 file(s)); **EMIN prod** `alerts/emin/gold/pre_alert_decisions/**/*.parquet` (5 rows, 1 file(s))

| # | column | type | % null Capstone prod | % null CDA prod | % null EMIN prod |
|---|---|---|---:|---:|---:|
| 1 | `pre_alert_id` | string | 0.0 | 0.0 | 0.0 |
| 2 | `policy_id` | string | 0.0 | 0.0 | 0.0 |
| 3 | `policy_version` | string | 0.0 | 0.0 | 0.0 |
| 4 | `client` | string | 0.0 | 0.0 | 0.0 |
| 5 | `unit_id` | string | 0.0 | 0.0 | 0.0 |
| 6 | `component` | string | 0.0 | 0.0 | 0.0 |
| 7 | `position` | string | 0.0 | 0.0 | 0.0 |
| 8 | `source` | string | 0.0 | 0.0 | 0.0 |
| 9 | `detection_type` | string | 0.0 | 0.0 | 0.0 |
| 10 | `rule_id` | string | 0.0 | 0.0 | 0.0 |
| 11 | `severity` | string | 0.0 | 0.0 | 0.0 |
| 12 | `observed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 |
| 13 | `decision` | string | 0.0 | 0.0 | 0.0 |
| 14 | `alert_id` | string | 0.0 | 100.0 | 0.0 |
| 15 | `decided_content_hash` | string | 0.0 | 0.0 | 0.0 |
| 16 | `superseded` | bool | 0.0 | 0.0 | 0.0 |
| 17 | `decided_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 |
| 18 | `as_of` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 |
| 19 | `run_id` | string | 0.0 | 0.0 | 0.0 |

**Key checked:** `pre_alert_id, decided_at` — Capstone prod: 0 duplicate(s) of 24; CDA prod: 0 duplicate(s) of 15; EMIN prod: 0 duplicate(s) of 5.

**Partitioning (observed):** Capstone prod: month=YYYY-MM, month=YYYY-MM; CDA prod: month=YYYY-MM; EMIN prod: month=YYYY-MM

**Sample rows** (non-null fields only, values truncated):

- *Capstone prod, row 0:* `pre_alert_id`=pa_e98f7427c1bd8d0b7c19, `policy_id`=default, `policy_version`=1.1.0, `client`=capstone, `unit_id`=CA-92, `component`=ENGINE, `position`=ALL, `source`=OIL, `detection_type`=OIL_ABNORMAL_SAMPLE, `rule_id`=O_ABNORMAL_SAMPLE, `severity`=MEDIUM, `observed_at`=2026-10-13 03:00:00+00:00, `decision`=RAISED_ALERT, `alert_id`=al_fc6f64e09c323cf4f661, `decided_content_hash`=bdbb58cd102426e93a0f, `superseded`=False, `decided_at`=2026-10-14 02:59:59.999999+00:00, `as_of`=2026-10-14 02:59:59.999999+00:00, `run_id`=alerts_2c870ec7cee64de5b9f42ecb
- *Capstone prod, row 12:* `pre_alert_id`=pa_c91198b6ec20781f5985, `policy_id`=default, `policy_version`=1.1.0, `client`=capstone, `unit_id`=CA-80, `component`=ENGINE, `position`=ALL, `source`=OIL, `detection_type`=OIL_ABNORMAL_SAMPLE, `rule_id`=O_ABNORMAL_SAMPLE, `severity`=MEDIUM, `observed_at`=2026-11-25 03:00:00+00:00, `decision`=RAISED_ALERT, `alert_id`=al_bf72bd10a8cec2d81adb, `decided_content_hash`=03b994028b31ec7f93f3, `superseded`=False, `decided_at`=2026-11-27 02:59:59.999999+00:00, `as_of`=2026-11-27 02:59:59.999999+00:00, `run_id`=alerts_94bb1c18053bd6fbe2073c8e
- *CDA prod, row 0:* `pre_alert_id`=pa_b6c0cce8347f7c9aea4b, `policy_id`=default, `policy_version`=1.1.0, `client`=cda, `unit_id`=T_11, `component`=ENGINE, `position`=ALL, `source`=TELEMETRY, `detection_type`=SIGNAL_LIMIT_SCORE, `rule_id`=T_LIMIT_SCORE, `severity`=MEDIUM, `observed_at`=2026-07-06 21:59:00+00:00, `decision`=STALE, `decided_content_hash`=966bf8ab585eec279b88, `superseded`=False, `decided_at`=2026-07-07 03:59:59.999999+00:00, `as_of`=2026-07-07 03:59:59.999999+00:00, `run_id`=alerts_fcdb9e7e8bcdb6862e90324e

### 2.2 pre_alerts (silver)

#### pre_alerts — TELEMETRY (replay + production)

Sources (rows): **CDA replay** `_prueba_modelo_v2/alerts/silver/cda/pre_alerts/**/*.parquet` (8,192 rows, 8 file(s)); **Capstone replay** `_prueba_modelo_v2/alerts/silver/capstone/pre_alerts/**/*.parquet` (24,968 rows, 10 file(s)); **Capstone prod** `alerts/silver/capstone/pre_alerts/**/*.parquet` (3 rows, 1 file(s)); **CDA prod** `alerts/silver/cda/pre_alerts/**/*.parquet` (10 rows, 1 file(s)); **EMIN prod** `alerts/silver/emin/pre_alerts/**/*.parquet` (5 rows, 1 file(s))

| # | column | type | % null CDA replay | % null Capstone replay | % null Capstone prod | % null CDA prod | % null EMIN prod |
|---|---|---|---:|---:|---:|---:|---:|
| 1 | `pre_alert_id` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 2 | `content_hash` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 3 | `client` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 4 | `unit_id` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 5 | `component` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 6 | `position` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 7 | `subsystem` | string | 63.6 | 0.0 | 0.0 | 40.0 | 0.0 |
| 8 | `source` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 9 | `detection_type` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 10 | `rule_id` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 11 | `rule_version` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 12 | `severity` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 13 | `severity_rank` | int32 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 14 | `subject_type` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 15 | `subject_ids` | list<element: string> | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 16 | `subject_labels` | list<element: string> | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 17 | `finding` | string | 0.3 | 0.9 | 0.0 | 0.0 | 100.0 |
| 18 | `observed_start` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 19 | `observed_end` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 20 | `observed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 21 | `time_precision` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 22 | `available_at` | timestamp[us, tz=UTC] | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 |
| 23 | `first_detected_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 24 | `last_computed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 25 | `score` | double | 0.3 | 0.9 | 0.0 | 0.0 | 100.0 |
| 26 | `threshold` | double | 0.3 | 0.9 | 0.0 | 0.0 | 100.0 |
| 27 | `metrics` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 28 | `summary` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 29 | `evidence_refs` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 30 | `limits_version` | string | 0.0 | 0.0 | 0.0 | 0.0 | 100.0 |
| 31 | `run_id` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 32 | `reference_version` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 33 | `contract_version` | string | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

**Key checked:** `pre_alert_id` — CDA replay: 0 duplicate(s) of 8,192; Capstone replay: 0 duplicate(s) of 24,968; Capstone prod: 0 duplicate(s) of 3; CDA prod: 0 duplicate(s) of 10; EMIN prod: 0 duplicate(s) of 5.

**Partitioning (observed):** CDA replay: source=TELEMETRY/month=YYYY-MM, source=TELEMETRY/month=YYYY-MM, source=TELEMETRY/month=YYYY-MM …; Capstone replay: source=TELEMETRY/month=YYYY-MM, source=TELEMETRY/month=YYYY-MM, source=TELEMETRY/month=YYYY-MM …; Capstone prod: source=TELEMETRY/month=YYYY-MM; CDA prod: source=TELEMETRY/month=YYYY-MM; EMIN prod: source=TELEMETRY/month=YYYY-MM

**Sample rows** (non-null fields only, values truncated):

- *CDA replay, row 0:* `pre_alert_id`=pa_0d71a98bc3a7245d4ff3, `content_hash`=3242701d8ecc80a030eb, `client`=cda, `unit_id`=T_15, `component`=BRAKES, `position`=RR, `source`=TELEMETRY, `detection_type`=SIGNAL_LIMIT_SCORE, `rule_id`=T_LIMIT_FRACTION_HOUR, `rule_version`=2.0.0, `severity`=LOW, `severity_rank`=1, `subject_type`=SIGNAL, `subject_ids`=['RtRBrkTemp'], `subject_labels`=['Temperatura del freno trasero derecho'], `finding`=ABOVE, `observed_start`=2025-12-31 23:30:00+00:00, `observed_end`=2026-01-01 00:29:00+00:00, `observed_at`=2026-01-01 00:29:00+00:00, `time_precision`=MINUTE, `available_at`=NaT, `first_detected_at`=2026-01-14 03:00:00+00:00, `last_computed_at`=2026-01-14 03:00:00+00:00, `score`=0.6, `threshold`=0.5, `metrics`={"condemning_fraction": 0.5667, "condemning_limit": 97.98534…, `summary`=Temperatura del freno trasero derecho sobre su límite margin…, `evidence_refs`=[{"dataset": "telemetry/silver/signals_minute", "dataset_ver…, `limits_version`=20260101, `run_id`=run_86788c60648ea6b964ca, `reference_version`=seed-c21b1b04dbb68c5c, `contract_version`=0.3.1
- *CDA replay, row 4096:* `pre_alert_id`=pa_529d452b3fb6f1009438, `content_hash`=345d9a2d82d947e46096, `client`=cda, `unit_id`=T_15, `component`=DIFFERENTIAL, `position`=ALL, `source`=TELEMETRY, `detection_type`=SIGNAL_LIMIT_SCORE, `rule_id`=T_LIMIT_FRACTION_HOUR, `rule_version`=2.0.0, `severity`=LOW, `severity_rank`=1, `subject_type`=SIGNAL, `subject_ids`=['DiffTemp'], `subject_labels`=['Temperatura del aceite del diferencial'], `finding`=ABOVE, `observed_start`=2026-03-01 08:00:00+00:00, `observed_end`=2026-03-01 08:59:00+00:00, `observed_at`=2026-03-01 08:59:00+00:00, `time_precision`=MINUTE, `available_at`=NaT, `first_detected_at`=2026-03-04 03:00:00+00:00, `last_computed_at`=2026-03-11 03:00:00+00:00, `score`=0.8333, `threshold`=0.5, `metrics`={"condemning_fraction": 0.5, "condemning_limit": 90.66791883…, `summary`=Temperatura del aceite del diferencial sobre su límite margi…, `evidence_refs`=[{"dataset": "telemetry/silver/signals_minute", "dataset_ver…, `limits_version`=20260301, `run_id`=run_61402e2d547a32626ba6, `reference_version`=seed-c21b1b04dbb68c5c, `contract_version`=0.3.1
- *Capstone replay, row 0:* `pre_alert_id`=pa_82e7436964fbede491c0, `content_hash`=401140055321cd56387a, `client`=capstone, `unit_id`=CA-53, `component`=ENGINE, `position`=ALL, `subsystem`=CYLINDERS, `source`=TELEMETRY, `detection_type`=SIGNAL_LIMIT_SCORE, `rule_id`=T_LIMIT_FRACTION_HOUR, `rule_version`=2.0.0, `severity`=LOW, `severity_rank`=1, `subject_type`=SIGNAL, `subject_ids`=['egt_02_c'], `subject_labels`=['Temperatura de escape del cilindro 2'], `finding`=ABOVE, `observed_start`=2025-12-29 03:05:00+00:00, `observed_end`=2025-12-29 04:04:00+00:00, `observed_at`=2025-12-29 04:04:00+00:00, `time_precision`=MINUTE, `available_at`=NaT, `first_detected_at`=2026-01-16 03:00:00+00:00, `last_computed_at`=2026-01-16 03:00:00+00:00, `score`=0.5, `threshold`=0.5, `metrics`={"condemning_fraction": 0.2083, "condemning_limit": 495.0572…, `summary`=Temperatura de escape del cilindro 2 sobre su límite margina…, `evidence_refs`=[{"dataset": "telemetry/silver/signals_minute", "dataset_ver…, `limits_version`=20260101, `run_id`=run_c9313b8736bbc2bde6bc, `reference_version`=seed-394af7580f11bdf3, `contract_version`=0.3.1

#### pre_alerts — OIL (backtest only)

Sources (rows): **CDA backtest** `alerts/golden/cda/backtest/silver/pre_alerts/**/*.parquet` (5 rows, 1 file(s)); **Capstone backtest** `alerts/golden/capstone/backtest/silver/pre_alerts/**/*.parquet` (1 rows, 1 file(s))

| # | column | type | % null CDA backtest | % null Capstone backtest |
|---|---|---|---:|---:|
| 1 | `pre_alert_id` | string | 0.0 | 0.0 |
| 2 | `content_hash` | string | 0.0 | 0.0 |
| 3 | `client` | string | 0.0 | 0.0 |
| 4 | `unit_id` | string | 0.0 | 0.0 |
| 5 | `component` | string | 0.0 | 0.0 |
| 6 | `position` | string | 0.0 | 0.0 |
| 7 | `subsystem` | string | 100.0 | 100.0 |
| 8 | `source` | string | 0.0 | 0.0 |
| 9 | `detection_type` | string | 0.0 | 0.0 |
| 10 | `rule_id` | string | 0.0 | 0.0 |
| 11 | `rule_version` | string | 0.0 | 0.0 |
| 12 | `severity` | string | 0.0 | 0.0 |
| 13 | `severity_rank` | int32 | 0.0 | 0.0 |
| 14 | `subject_type` | string | 0.0 | 0.0 |
| 15 | `subject_ids` | list<element: string> | 0.0 | 0.0 |
| 16 | `subject_labels` | list<element: string> | 0.0 | 0.0 |
| 17 | `finding` | string | 0.0 | 0.0 |
| 18 | `observed_start` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 19 | `observed_end` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 20 | `observed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 21 | `time_precision` | string | 0.0 | 0.0 |
| 22 | `available_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 23 | `first_detected_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 24 | `last_computed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 25 | `score` | double | 0.0 | 0.0 |
| 26 | `threshold` | double | 100.0 | 100.0 |
| 27 | `metrics` | string | 0.0 | 0.0 |
| 28 | `summary` | string | 0.0 | 0.0 |
| 29 | `evidence_refs` | string | 0.0 | 0.0 |
| 30 | `limits_version` | string | 100.0 | 100.0 |
| 31 | `run_id` | string | 0.0 | 0.0 |
| 32 | `reference_version` | string | 0.0 | 0.0 |
| 33 | `contract_version` | string | 0.0 | 0.0 |

**Key checked:** `pre_alert_id` — CDA backtest: 0 duplicate(s) of 5; Capstone backtest: 0 duplicate(s) of 1.

**Partitioning (observed):** CDA backtest: source=OIL/month=YYYY-MM; Capstone backtest: source=OIL/month=YYYY-MM

**Sample rows** (non-null fields only, values truncated):

- *CDA backtest, row 0:* `pre_alert_id`=pa_386066b56553631ad4d9, `content_hash`=2ae02183a442c9c4808d, `client`=cda, `unit_id`=T_10, `component`=ENGINE, `position`=ALL, `source`=OIL, `detection_type`=OIL_ABNORMAL_SAMPLE, `rule_id`=O_ABNORMAL_SAMPLE, `rule_version`=0.3.0, `severity`=MEDIUM, `severity_rank`=2, `subject_type`=OIL_SAMPLE, `subject_ids`=['R120-56221-0521'], `subject_labels`=['Desgaste de Componentes'], `finding`=Desgaste de Componentes, `observed_start`=2026-07-23 04:00:00+00:00, `observed_end`=2026-07-23 04:00:00+00:00, `observed_at`=2026-07-23 04:00:00+00:00, `time_precision`=DAY, `available_at`=2026-08-09 04:00:00+00:00, `first_detected_at`=2026-11-13 23:19:44+00:00, `last_computed_at`=2026-11-13 23:19:44+00:00, `score`=6.0, `metrics`={"anomaly_type":"Desgaste de Componentes","breached_essays":…, `summary`=Muestra de aceite R120-56221-0521: Desgaste de Componentes, `evidence_refs`=[{"ref_type":"OIL_SAMPLE","dataset":"oil/gold/classified","p…, `run_id`=run_9aa00c04bf369ea55d70, `reference_version`=seed-dbf10cf7b5b5708b, `contract_version`=0.3.0
- *CDA backtest, row 2:* `pre_alert_id`=pa_4d1cf07b61af597076b4, `content_hash`=b866f324d4127209a9f2, `client`=cda, `unit_id`=T_13, `component`=HYDRAULIC, `position`=ALL, `source`=OIL, `detection_type`=OIL_ABNORMAL_SAMPLE, `rule_id`=O_ABNORMAL_SAMPLE, `rule_version`=0.3.0, `severity`=MEDIUM, `severity_rank`=2, `subject_type`=OIL_SAMPLE, `subject_ids`=['R120-56221-0520'], `subject_labels`=['Desgaste de Componentes'], `finding`=Desgaste de Componentes, `observed_start`=2026-07-16 04:00:00+00:00, `observed_end`=2026-07-16 04:00:00+00:00, `observed_at`=2026-07-16 04:00:00+00:00, `time_precision`=DAY, `available_at`=2026-08-09 04:00:00+00:00, `first_detected_at`=2026-11-13 23:19:44+00:00, `last_computed_at`=2026-11-13 23:19:44+00:00, `score`=6.0, `metrics`={"anomaly_type":"Desgaste de Componentes","breached_essays":…, `summary`=Muestra de aceite R120-56221-0520: Desgaste de Componentes, `evidence_refs`=[{"ref_type":"OIL_SAMPLE","dataset":"oil/gold/classified","p…, `run_id`=run_9aa00c04bf369ea55d70, `reference_version`=seed-dbf10cf7b5b5708b, `contract_version`=0.3.0
- *Capstone backtest, row 0:* `pre_alert_id`=pa_e98f7427c1bd8d0b7c19, `content_hash`=bdbb58cd102426e93a0f, `client`=capstone, `unit_id`=CA-92, `component`=ENGINE, `position`=ALL, `source`=OIL, `detection_type`=OIL_ABNORMAL_SAMPLE, `rule_id`=O_ABNORMAL_SAMPLE, `rule_version`=0.3.0, `severity`=MEDIUM, `severity_rank`=2, `subject_type`=OIL_SAMPLE, `subject_ids`=['111555'], `subject_labels`=['Contaminación Lubricante'], `finding`=Contaminación Lubricante, `observed_start`=2026-10-13 03:00:00+00:00, `observed_end`=2026-10-13 03:00:00+00:00, `observed_at`=2026-10-13 03:00:00+00:00, `time_precision`=DAY, `available_at`=2026-10-13 03:00:00+00:00, `first_detected_at`=2026-11-13 23:19:44+00:00, `last_computed_at`=2026-11-13 23:19:44+00:00, `score`=3.0, `metrics`={"anomaly_type":"Contaminación Lubricante","breached_essays"…, `summary`=Muestra de aceite 111555: Contaminación Lubricante, `evidence_refs`=[{"ref_type":"OIL_SAMPLE","dataset":"oil/gold/classified","p…, `run_id`=run_69d648d2522cd16cc09d, `reference_version`=seed-a79426efc34abd4b, `contract_version`=0.3.0

### 2.3 V2 telemetry datasets (CDA and Capstone: `data/_prueba_modelo_v2/telemetry/{client}/…`; EMIN: `data/telemetry/emin/gold/…`)

#### component_status

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/component_status/**/*.parquet` (19,404 rows, 7 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/component_status/**/*.parquet` (10,150 rows, 9 file(s)); **EMIN** `telemetry/emin/gold/component_status/**/*.parquet` (2,114 rows, 1 file(s))

| # | column | type | % null CDA | % null Capstone | % null EMIN |
|---|---|---|---:|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 | 0.0 |
| 3 | `asset_id` | string | 0.0 | 0.0 | 0.0 |
| 4 | `component` | string | 0.0 | 0.0 | 0.0 |
| 5 | `position` | string | 0.0 | 0.0 | 0.0 |
| 6 | `date` | date32[day] | 0.0 | 0.0 | 0.0 |
| 7 | `is_partial_day` | bool | 0.0 | 0.0 | 0.0 |
| 8 | `status` | string | 0.0 | 0.0 | 0.0 |
| 9 | `status_reason` | string | 0.0 | 0.0 | 0.0 |
| 10 | `evidence_basis` | string | 0.0 | 0.0 | 0.0 |
| 11 | `lookback_days` | int32 | 0.0 | 0.0 | 0.0 |
| 12 | `n_pre_alerts_high` | int32 | 0.0 | 0.0 | 0.0 |
| 13 | `n_pre_alerts_medium` | int32 | 0.0 | 0.0 | 0.0 |
| 14 | `n_pre_alerts_low` | int32 | 0.0 | 0.0 | 0.0 |
| 15 | `active_pre_alert_ids` | list<element: string> | 0.0 | 0.0 | 0.0 |
| 16 | `top_drivers` | string | 0.0 | 0.0 | 0.0 |
| 17 | `n_signals_mapped` | int32 | 0.0 | 0.0 | 100.0 |
| 18 | `n_signals_evaluated` | int32 | 0.0 | 0.0 | 100.0 |
| 19 | `coverage_ratio` | double | 0.0 | 0.0 | 100.0 |
| 20 | `n_events_1d` | int32 | 0.0 | 0.0 | 0.0 |
| 21 | `n_events_7d` | int32 | 0.0 | 0.0 | 0.0 |
| 22 | `n_events_28d` | int32 | 0.0 | 0.0 | 0.0 |
| 23 | `n_events_7d_medium_plus` | int32 | 0.0 | 0.0 | 0.0 |
| 24 | `n_events_unreviewed_7d` | int32 | 0.0 | 0.0 | 0.0 |
| 25 | `event_rate_ratio` | double | 0.0 | 0.0 | 0.0 |
| 26 | `data_last_seen_at` | timestamp[us, tz=UTC] | 0.0 | 5.0 | 1.3 |
| 27 | `limits_version` | string | 0.0 | 0.0 | 100.0 |
| 28 | `rule_version` | string | 0.0 | 0.0 | 0.0 |
| 29 | `reference_version` | string | 0.0 | 0.0 | 0.0 |
| 30 | `run_id` | string | 0.0 | 0.0 | 0.0 |

**Key checked:** `unit_id, component, position, date` — CDA: 0 duplicate(s) of 19,404; Capstone: 0 duplicate(s) of 10,150; EMIN: 0 duplicate(s) of 2,114.

**Partitioning (observed):** CDA: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; Capstone: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; EMIN: month=YYYY-MM

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `asset_id`=T_10, `component`=BRAKES, `position`=FL, `date`=2026-01-05, `is_partial_day`=False, `status`=INSUFFICIENT_DATA, `status_reason`=LOW_COVERAGE, `evidence_basis`=SIGNALS, `lookback_days`=7, `n_pre_alerts_high`=0, `n_pre_alerts_medium`=0, `n_pre_alerts_low`=0, `active_pre_alert_ids`=[], `top_drivers`=[], `n_signals_mapped`=1, `n_signals_evaluated`=0, `coverage_ratio`=0.0, `n_events_1d`=0, `n_events_7d`=0, `n_events_28d`=0, `n_events_7d_medium_plus`=0, `n_events_unreviewed_7d`=0, `event_rate_ratio`=0.0, `data_last_seen_at`=2026-01-06 02:59:00+00:00, `limits_version`=20260101, `rule_version`=2.0.0, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_86788c60648ea6b964ca
- *CDA, row 9702:* `client`=cda, `unit_id`=T_10, `asset_id`=T_10, `component`=BRAKES, `position`=FL, `date`=2026-04-13, `is_partial_day`=False, `status`=INSUFFICIENT_DATA, `status_reason`=LOW_COVERAGE, `evidence_basis`=SIGNALS, `lookback_days`=7, `n_pre_alerts_high`=0, `n_pre_alerts_medium`=0, `n_pre_alerts_low`=0, `active_pre_alert_ids`=[], `top_drivers`=[], `n_signals_mapped`=1, `n_signals_evaluated`=0, `coverage_ratio`=0.0, `n_events_1d`=0, `n_events_7d`=0, `n_events_28d`=0, `n_events_7d_medium_plus`=0, `n_events_unreviewed_7d`=0, `event_rate_ratio`=0.0, `data_last_seen_at`=2026-04-14 03:47:00+00:00, `limits_version`=20260401, `rule_version`=2.0.0, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_fa841a5aadb458b39959
- *Capstone, row 0:* `client`=capstone, `unit_id`=CA-30, `asset_id`=CA-30, `component`=ENGINE, `position`=ALL, `date`=2026-01-05, `is_partial_day`=False, `status`=ABNORMAL, `status_reason`=HIGH_PRE_ALERT, `evidence_basis`=SIGNALS, `lookback_days`=7, `n_pre_alerts_high`=1, `n_pre_alerts_medium`=0, `n_pre_alerts_low`=1, `active_pre_alert_ids`=['pa_bd377e4307b3f3925e95', 'pa_c1e82405f213c5cf276a'], `top_drivers`=[{"id": "coolant_pressure_psi", "label": "Presión del refrig…, `n_signals_mapped`=35, `n_signals_evaluated`=0, `coverage_ratio`=0.0, `n_events_1d`=0, `n_events_7d`=0, `n_events_28d`=0, `n_events_7d_medium_plus`=0, `n_events_unreviewed_7d`=0, `event_rate_ratio`=0.0, `data_last_seen_at`=2026-01-04 17:24:00+00:00, `limits_version`=20260101, `rule_version`=2.0.0, `reference_version`=seed-394af7580f11bdf3, `run_id`=run_c9313b8736bbc2bde6bc

#### events

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/events/**/*.parquet` (60,732 rows, 8 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/events/**/*.parquet` (386,385 rows, 10 file(s)); **EMIN** `telemetry/emin/gold/events/**/*.parquet` (376,001 rows, 7 file(s))

| # | column | type | % null CDA | % null Capstone | % null EMIN |
|---|---|---|---:|---:|---:|
| 1 | `event_id` | string | 0.0 | 0.0 | 0.0 |
| 2 | `client` | string | 0.0 | 0.0 | 0.0 |
| 3 | `unit_id` | string | 0.0 | 0.0 | 0.0 |
| 4 | `origin` | string | 0.0 | 0.0 | 0.0 |
| 5 | `event_type_id` | string | 0.0 | 0.0 | 0.0 |
| 6 | `event_label` | string | 0.0 | 0.0 | 0.0 |
| 7 | `domain` | string | 0.0 | 0.0 | 0.0 |
| 8 | `is_health_relevant` | bool | 0.0 | 0.0 | 0.0 |
| 9 | `review_status` | string | 100.0 | 100.0 | 97.4 |
| 10 | `component` | string | 0.0 | 0.0 | 0.0 |
| 11 | `position` | string | 0.0 | 0.0 | 0.0 |
| 12 | `subsystem` | string | 44.5 | 0.0 | 97.4 |
| 13 | `severity` | string | 0.0 | 0.0 | 0.0 |
| 14 | `severity_source` | string | 100.0 | 100.0 | 0.6 |
| 15 | `fault_type` | string | 100.0 | 100.0 | 97.7 |
| 16 | `ts_start` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 |
| 17 | `ts_end` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 0.0 |
| 18 | `duration_minutes` | double | 0.0 | 0.0 | 0.0 |
| 19 | `n_raw_events` | int32 | 0.0 | 0.0 | 0.0 |
| 20 | `raw_event_ids` | list<element: string> | 100.0 | 100.0 | 0.0 |
| 21 | `signal_id` | string | 0.0 | 0.0 | 100.0 |
| 22 | `operating_state_at_peak` | string | 0.0 | 0.0 | 100.0 |
| 23 | `peak_value` | double | 0.0 | 0.0 | 100.0 |
| 24 | `peak_ts` | timestamp[us, tz=UTC] | 0.0 | 0.0 | 100.0 |
| 25 | `peak_level` | string | 0.0 | 0.0 | 100.0 |
| 26 | `marginal_limit` | double | 0.0 | 0.0 | — |
| 27 | `condemning_limit` | double | 0.0 | 0.0 | — |
| 28 | `critical_limit` | double | 0.0 | 0.0 | — |
| 29 | `n_condemning_minutes` | int32 | 0.0 | 0.0 | — |
| 30 | `n_critical_minutes` | int32 | 0.0 | 0.0 | — |
| 31 | `limits_version` | string | 0.0 | 0.0 | 100.0 |
| 32 | `run_id` | string | 0.0 | 0.0 | 0.0 |
| 33 | `reference_version` | string | 0.0 | 0.0 | 0.0 |
| 34 | `warn_limit` | double | — | — | 100.0 |
| 35 | `crit_limit` | double | — | — | 100.0 |
| 36 | `n_warn_minutes` | int32 | — | — | 100.0 |
| 37 | `n_crit_minutes` | int32 | — | — | 100.0 |
| 38 | `points` | int32 | — | — | 100.0 |
| 39 | `max_window_score` | double | — | — | 100.0 |

**Key checked:** `event_id` — CDA: 0 duplicate(s) of 60,732; Capstone: 0 duplicate(s) of 386,385; EMIN: 0 duplicate(s) of 376,001.

**Partitioning (observed):** CDA: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; Capstone: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; EMIN: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `event_id`=ev_0d29bce8a81b1d1b59dc, `client`=cda, `unit_id`=T_15, `origin`=DETECTED, `event_type_id`=SIG:LtFBrkTemp:ABOVE, `event_label`=LtFBrkTemp, `domain`=EQUIPMENT_HEALTH, `is_health_relevant`=True, `component`=BRAKES, `position`=FL, `severity`=MEDIUM, `ts_start`=2026-01-01 00:00:00+00:00, `ts_end`=2026-01-01 00:13:00+00:00, `duration_minutes`=11.0, `n_raw_events`=1, `raw_event_ids`=None, `signal_id`=LtFBrkTemp, `operating_state_at_peak`=OPERATIONAL, `peak_value`=104.61329431438128, `peak_ts`=2026-01-01 00:02:00+00:00, `peak_level`=CRITICAL, `marginal_limit`=94.95833333333333, `condemning_limit`=96.65, `critical_limit`=100.1790265029088, `n_condemning_minutes`=11, `n_critical_minutes`=5, `limits_version`=20260101, `run_id`=run_86788c60648ea6b964ca, `reference_version`=seed-c21b1b04dbb68c5c
- *CDA, row 30366:* `event_id`=ev_3931d822d458a6c1f1e3, `client`=cda, `unit_id`=T_14, `origin`=DETECTED, `event_type_id`=SIG:RtExhTemp:ABOVE, `event_label`=RtExhTemp, `domain`=EQUIPMENT_HEALTH, `is_health_relevant`=True, `component`=ENGINE, `position`=ALL, `subsystem`=EXHAUST, `severity`=MEDIUM, `ts_start`=2026-03-02 07:04:00+00:00, `ts_end`=2026-03-02 07:09:00+00:00, `duration_minutes`=5.0, `n_raw_events`=1, `raw_event_ids`=None, `signal_id`=RtExhTemp, `operating_state_at_peak`=OPERATIONAL, `peak_value`=699.791379089553, `peak_ts`=2026-03-02 07:06:00+00:00, `peak_level`=CRITICAL, `marginal_limit`=615.0876465073809, `condemning_limit`=631.797850059247, `critical_limit`=664.2775434543291, `n_condemning_minutes`=5, `n_critical_minutes`=3, `limits_version`=20260301, `run_id`=run_2d927aacf440b0f3dfdc, `reference_version`=seed-c21b1b04dbb68c5c
- *Capstone, row 0:* `event_id`=ev_084888e555359c91ff07, `client`=capstone, `unit_id`=CA-42, `origin`=DETECTED, `event_type_id`=SIG:egt_04_c:ABOVE, `event_label`=egt_04_c, `domain`=EQUIPMENT_HEALTH, `is_health_relevant`=True, `component`=ENGINE, `position`=ALL, `subsystem`=CYLINDERS, `severity`=LOW, `ts_start`=2025-12-29 03:00:00+00:00, `ts_end`=2025-12-29 03:05:00+00:00, `duration_minutes`=5.0, `n_raw_events`=1, `raw_event_ids`=None, `signal_id`=egt_04_c, `operating_state_at_peak`=POTENCIA, `peak_value`=540.9166666666666, `peak_ts`=2025-12-29 03:04:00+00:00, `peak_level`=CONDEMNING, `marginal_limit`=523.625, `condemning_limit`=531.0367708333335, `critical_limit`=557.5349270833334, `n_condemning_minutes`=5, `n_critical_minutes`=0, `limits_version`=20260101, `run_id`=run_c9313b8736bbc2bde6bc, `reference_version`=seed-394af7580f11bdf3

#### signal_daily

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/signal_daily/**/*.parquet` (119,456 rows, 7 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/signal_daily/**/*.parquet` (971,705 rows, 9 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 |
| 3 | `model_group` | string | 0.0 | 0.0 |
| 4 | `signal_id` | string | 0.0 | 0.0 |
| 5 | `signal_class` | string | 0.0 | 0.0 |
| 6 | `component` | string | 0.0 | 0.0 |
| 7 | `position` | string | 0.0 | 0.0 |
| 8 | `subsystem` | string | 50.0 | 0.0 |
| 9 | `operating_state` | string | 0.0 | 0.0 |
| 10 | `date` | date32[day] | 0.0 | 0.0 |
| 11 | `window_start` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 12 | `window_end` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 13 | `n_minutes` | int32 | 0.0 | 0.0 |
| 14 | `n_valid` | int32 | 0.0 | 0.0 |
| 15 | `n_evaluated` | int32 | 0.0 | 0.0 |
| 16 | `valid_ratio` | double | 0.0 | 0.0 |
| 17 | `mean` | double | 11.1 | 1.0 |
| 18 | `std` | double | 11.1 | 1.0 |
| 19 | `min` | double | 11.1 | 1.0 |
| 20 | `p05` | double | 11.1 | 1.0 |
| 21 | `p50` | double | 11.1 | 1.0 |
| 22 | `p95` | double | 11.1 | 1.0 |
| 23 | `max` | double | 11.1 | 1.0 |
| 24 | `n_marginal` | int32 | 0.0 | 0.0 |
| 25 | `n_condemning` | int32 | 0.0 | 0.0 |
| 26 | `n_critical` | int32 | 0.0 | 0.0 |
| 27 | `marginal_rate` | double | 31.5 | 5.8 |
| 28 | `exceedance_ratio` | double | 31.5 | 5.8 |
| 29 | `marginal_above` | double | 57.4 | 40.7 |
| 30 | `condemning_above` | double | 57.4 | 40.7 |
| 31 | `critical_above` | double | 57.4 | 40.7 |
| 32 | `marginal_below` | double | 94.9 | 88.9 |
| 33 | `condemning_below` | double | 94.9 | 88.9 |
| 34 | `critical_below` | double | 94.9 | 88.9 |
| 35 | `limits_version` | string | 0.0 | 0.0 |
| 36 | `is_flatlined` | bool | 0.0 | 0.0 |
| 37 | `run_id` | string | 0.0 | 0.0 |

**Key checked:** `unit_id, signal_id, operating_state, date` — CDA: 0 duplicate(s) of 119,456; Capstone: 0 duplicate(s) of 971,705.

**Partitioning (observed):** CDA: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; Capstone: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `model_group`=CDA_FLEET, `signal_id`=AirFltr, `signal_class`=AIR_FILTER_RESTRICTION, `component`=ENGINE, `position`=ALL, `subsystem`=INTAKE, `operating_state`=ALL, `date`=2026-01-05, `window_start`=2026-01-05 03:00:00+00:00, `window_end`=2026-01-06 03:00:00+00:00, `n_minutes`=0, `n_valid`=0, `n_evaluated`=0, `valid_ratio`=0.0, `n_marginal`=0, `n_condemning`=0, `n_critical`=0, `limits_version`=20260101, `is_flatlined`=False, `run_id`=run_86788c60648ea6b964ca
- *CDA, row 59728:* `client`=cda, `unit_id`=T_13, `model_group`=CDA_FLEET, `signal_id`=RtExhTemp, `signal_class`=EXHAUST_TEMP, `component`=ENGINE, `position`=ALL, `subsystem`=EXHAUST, `operating_state`=UNKNOWN, `date`=2026-04-02, `window_start`=2026-04-02 03:00:00+00:00, `window_end`=2026-04-03 03:00:00+00:00, `n_minutes`=3, `n_valid`=3, `n_evaluated`=0, `valid_ratio`=1.0, `mean`=406.93993593948994, `std`=140.47618125345565, `min`=233.8298319327731, `p05`=251.35537296479967, `p50`=409.08524225303887, `p95`=561.0227844946961, `max`=577.904733632658, `n_marginal`=0, `n_condemning`=0, `n_critical`=0, `limits_version`=20260301, `is_flatlined`=False, `run_id`=run_1c324b6d18ffa1ec6470
- *Capstone, row 0:* `client`=capstone, `unit_id`=CA-30, `model_group`=CAPSTONE_CA, `signal_id`=coolant_pressure_psi, `signal_class`=COOLANT_PRESSURE, `component`=ENGINE, `position`=ALL, `subsystem`=COOLING, `operating_state`=ALL, `date`=2026-01-06, `window_start`=2026-01-06 03:00:00+00:00, `window_end`=2026-01-07 03:00:00+00:00, `n_minutes`=20, `n_valid`=20, `n_evaluated`=20, `valid_ratio`=1.0, `mean`=24.846412666666666, `std`=15.432498141502654, `min`=2.3206, `p05`=9.209897083333333, `p50`=19.1570625, `p95`=56.20212, `max`=58.957816666666666, `n_marginal`=4, `n_condemning`=2, `n_critical`=1, `marginal_rate`=0.2, `exceedance_ratio`=10.0, `limits_version`=20260101, `is_flatlined`=False, `run_id`=run_c9313b8736bbc2bde6bc

#### limits

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/limits/**/*.parquet` (238 rows, 7 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/limits/**/*.parquet` (1,776 rows, 8 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `limits_version` | string | 0.0 | 0.0 |
| 3 | `model_group` | string | 0.0 | 0.0 |
| 4 | `signal_id` | string | 0.0 | 0.0 |
| 5 | `operating_state` | string | 0.0 | 0.0 |
| 6 | `direction` | string | 0.0 | 0.0 |
| 7 | `marginal_limit` | double | 0.0 | 0.0 |
| 8 | `condemning_limit` | double | 0.0 | 0.0 |
| 9 | `critical_limit` | double | 0.0 | 0.0 |
| 10 | `limit_source` | string | 0.0 | 0.0 |
| 11 | `method` | string | 0.0 | 0.0 |
| 12 | `n_minutes` | int64 | 0.0 | 0.0 |
| 13 | `n_units` | int64 | 0.0 | 0.0 |
| 14 | `n_distinct_values` | int64 | 0.0 | 0.0 |
| 15 | `training_start` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 16 | `training_end` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 17 | `computed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 18 | `run_id` | string | 0.0 | 0.0 |
| 19 | `reference_version` | string | 0.0 | 0.0 |

**Key checked:** `model_group, signal_id, operating_state, direction, limits_version` — CDA: 0 duplicate(s) of 238; Capstone: 0 duplicate(s) of 1,776.

**Partitioning (observed):** CDA: limits_version=YYYYMMDD; Capstone: limits_version=YYYYMMDD

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `limits_version`=20260101, `model_group`=CDA_FLEET, `signal_id`=EngCoolTemp, `operating_state`=IDLE, `direction`=ABOVE, `marginal_limit`=90.08333333333333, `condemning_limit`=91.5529696969697, `critical_limit`=94.75, `limit_source`=STATISTICAL, `method`=P98/P99/P99.8, `n_minutes`=254025, `n_units`=10, `n_distinct_values`=18048, `training_start`=2025-07-05 03:00:00+00:00, `training_end`=2026-01-01 03:00:00+00:00, `computed_at`=2026-01-14 03:00:00+00:00, `run_id`=run_7caa7d78749528992677, `reference_version`=seed-c21b1b04dbb68c5c
- *CDA, row 119:* `client`=cda, `limits_version`=20260401, `model_group`=CDA_FLEET, `signal_id`=EngCoolTemp, `operating_state`=OPERATIONAL, `direction`=ABOVE, `marginal_limit`=93.125, `condemning_limit`=94.75, `critical_limit`=98.10957402597384, `limit_source`=STATISTICAL, `method`=P98/P99/P99.8, `n_minutes`=1478585, `n_units`=10, `n_distinct_values`=59717, `training_start`=2025-10-03 03:00:00+00:00, `training_end`=2026-04-01 03:00:00+00:00, `computed_at`=2026-04-15 04:00:00+00:00, `run_id`=run_09195b49e355e1038e80, `reference_version`=seed-c21b1b04dbb68c5c
- *Capstone, row 0:* `client`=capstone, `limits_version`=20260101, `model_group`=CAPSTONE_CA, `signal_id`=coolant_temp_c, `operating_state`=POTENCIA, `direction`=ABOVE, `marginal_limit`=88.91666666666667, `condemning_limit`=89.0, `critical_limit`=90.8060000000017, `limit_source`=STATISTICAL, `method`=P98/P99/P99.8, `n_minutes`=751165, `n_units`=30, `n_distinct_values`=799, `training_start`=2025-07-05 03:00:00+00:00, `training_end`=2026-01-01 03:00:00+00:00, `computed_at`=2026-01-16 03:00:00+00:00, `run_id`=run_22885f1af30984149aae, `reference_version`=seed-394af7580f11bdf3

#### signal_availability

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/signal_availability/**/*.parquet` (176 rows, 1 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/signal_availability/**/*.parquet` (7,000 rows, 4 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `limits_version` | string | 0.0 | 0.0 |
| 2 | `client` | string | 0.0 | 0.0 |
| 3 | `unit_id` | string | 0.0 | 0.0 |
| 4 | `signal_id` | string | 0.0 | 0.0 |
| 5 | `n_valid_minutes` | int32 | 0.0 | 0.0 |
| 6 | `n_unit_days` | int32 | 0.0 | 0.0 |
| 7 | `first_valid_ts` | timestamp[us, tz=UTC] | 2.3 | 0.5 |
| 8 | `last_valid_ts` | timestamp[us, tz=UTC] | 2.3 | 0.5 |
| 9 | `available` | bool | 0.0 | 0.0 |
| 10 | `source` | string | 0.0 | 0.0 |
| 11 | `reason` | string | 97.7 | 99.5 |
| 12 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: limits_version=YYYYMMDD; Capstone: limits_version=YYYYMMDD

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `limits_version`=20260701, `client`=cda, `unit_id`=T_10, `signal_id`=AirFltr, `n_valid_minutes`=147606, `n_unit_days`=179, `first_valid_ts`=2026-01-02 04:00:00+00:00, `last_valid_ts`=2026-07-01 03:59:00+00:00, `available`=True, `source`=RULE, `run_id`=run_609f6a877dd7a83163f3
- *CDA, row 88:* `limits_version`=20260701, `client`=cda, `unit_id`=T_15, `signal_id`=RAftrclrTemp, `n_valid_minutes`=191179, `n_unit_days`=178, `first_valid_ts`=2026-01-02 04:00:00+00:00, `last_valid_ts`=2026-07-01 03:59:00+00:00, `available`=True, `source`=RULE, `run_id`=run_609f6a877dd7a83163f3
- *Capstone, row 0:* `limits_version`=20260801, `client`=capstone, `unit_id`=CA-30, `signal_id`=coolant_pressure_psi, `n_valid_minutes`=177787, `n_unit_days`=165, `first_valid_ts`=2026-02-02 12:45:00+00:00, `last_valid_ts`=2026-08-01 03:58:00+00:00, `available`=True, `source`=RULE, `run_id`=run_f0d692b4a861f884dbab

#### group_health_daily

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/group_health_daily/**/*.parquet` (10,010 rows, 4 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/group_health_daily/**/*.parquet` (46,200 rows, 4 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 |
| 3 | `model` | string | 100.0 | 100.0 |
| 4 | `component` | string | 0.0 | 0.0 |
| 5 | `functional_group` | string | 0.0 | 0.0 |
| 6 | `display_name_es` | string | 0.0 | 0.0 |
| 7 | `sort_order` | int32 | 0.0 | 0.0 |
| 8 | `date` | date32[day] | 0.0 | 0.0 |
| 9 | `is_partial_day` | bool | 0.0 | 0.0 |
| 10 | `health_status` | string | 0.0 | 0.0 |
| 11 | `status_reason` | string | 0.0 | 0.0 |
| 12 | `status_today` | string | 0.0 | 0.0 |
| 13 | `status_since` | date32[day] | 0.0 | 0.0 |
| 14 | `days_in_status` | int32 | 0.0 | 0.0 |
| 15 | `days_non_normal_30d` | int32 | 0.0 | 0.0 |
| 16 | `n_signals_mapped` | int32 | 0.0 | 0.0 |
| 17 | `n_signals_available` | int32 | 0.0 | 0.0 |
| 18 | `n_signals_evaluated` | int32 | 0.0 | 0.0 |
| 19 | `coverage_ratio` | double | 0.0 | 0.0 |
| 20 | `n_signals_normal` | int32 | 0.0 | 0.0 |
| 21 | `n_signals_warning` | int32 | 0.0 | 0.0 |
| 22 | `n_signals_abnormal` | int32 | 0.0 | 0.0 |
| 23 | `n_signals_insufficient` | int32 | 0.0 | 0.0 |
| 24 | `n_signals_with_condemning` | int32 | 0.0 | 0.0 |
| 25 | `dominant_signal_id` | string | 22.3 | 8.0 |
| 26 | `dominant_signal_name_es` | string | 22.3 | 8.0 |
| 27 | `max_exceedance_ratio` | double | 22.5 | 8.2 |
| 28 | `member_spread` | double | 92.1 | 82.9 |
| 29 | `spread_signal_id` | string | 92.1 | 82.9 |
| 30 | `criticality` | string | 0.0 | 0.0 |
| 31 | `review_priority` | string | 0.0 | 0.0 |
| 32 | `priority_reason` | string | 95.5 | 94.2 |
| 33 | `check_es` | string | 95.5 | 94.2 |
| 34 | `check_review_status` | string | 95.5 | 94.2 |
| 35 | `active_pre_alert_ids` | list<element: string> | 0.0 | 0.0 |
| 36 | `reference_version` | string | 0.0 | 0.0 |
| 37 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; Capstone: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `component`=BRAKES, `functional_group`=BRAKE_TEMP, `display_name_es`=Temperatura de frenos, `sort_order`=1, `date`=2026-04-20, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_reason`=LOW_COVERAGE, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-04-20, `days_in_status`=1, `days_non_normal_30d`=0, `n_signals_mapped`=4, `n_signals_available`=4, `n_signals_evaluated`=0, `coverage_ratio`=0.0, `n_signals_normal`=0, `n_signals_warning`=0, `n_signals_abnormal`=0, `n_signals_insufficient`=4, `n_signals_with_condemning`=0, `criticality`=MEDIUM, `review_priority`=ROUTINE, `active_pre_alert_ids`=[], `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_9c4c3f4a7fbb82426652
- *CDA, row 5005:* `client`=cda, `unit_id`=T_11, `component`=ENGINE, `functional_group`=COOLING, `display_name_es`=Refrigeración, `sort_order`=3, `date`=2026-06-26, `is_partial_day`=False, `health_status`=NORMAL, `status_reason`=NO_ACTIVE_PRE_ALERTS, `status_today`=NORMAL, `status_since`=2026-06-15, `days_in_status`=12, `days_non_normal_30d`=0, `n_signals_mapped`=1, `n_signals_available`=1, `n_signals_evaluated`=1, `coverage_ratio`=1.0, `n_signals_normal`=1, `n_signals_warning`=0, `n_signals_abnormal`=0, `n_signals_insufficient`=0, `n_signals_with_condemning`=0, `dominant_signal_id`=EngCoolTemp, `dominant_signal_name_es`=Temperatura del refrigerante, `max_exceedance_ratio`=0.0, `criticality`=HIGH, `review_priority`=ROUTINE, `active_pre_alert_ids`=[], `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_85f3459ae505f8ad8341
- *Capstone, row 0:* `client`=capstone, `unit_id`=CA-30, `component`=ENGINE, `functional_group`=COOLING, `display_name_es`=Refrigeración, `sort_order`=4, `date`=2026-08-31, `is_partial_day`=False, `health_status`=NORMAL, `status_reason`=NO_ACTIVE_PRE_ALERTS, `status_today`=NORMAL, `status_since`=2026-08-31, `days_in_status`=1, `days_non_normal_30d`=0, `n_signals_mapped`=2, `n_signals_available`=2, `n_signals_evaluated`=2, `coverage_ratio`=1.0, `n_signals_normal`=2, `n_signals_warning`=0, `n_signals_abnormal`=0, `n_signals_insufficient`=0, `n_signals_with_condemning`=1, `dominant_signal_id`=coolant_pressure_psi, `dominant_signal_name_es`=Presión del refrigerante, `max_exceedance_ratio`=0.5300353356890459, `criticality`=HIGH, `review_priority`=ROUTINE, `active_pre_alert_ids`=[], `reference_version`=seed-394af7580f11bdf3, `run_id`=run_f6ce857ed43500af302c

#### signal_health_daily

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/signal_health_daily/**/*.parquet` (16,016 rows, 4 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/signal_health_daily/**/*.parquet` (147,000 rows, 4 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 |
| 3 | `model` | string | 100.0 | 100.0 |
| 4 | `model_group` | string | 0.0 | 0.0 |
| 5 | `component` | string | 0.0 | 0.0 |
| 6 | `position` | string | 0.0 | 0.0 |
| 7 | `functional_group` | string | 0.0 | 0.0 |
| 8 | `signal_id` | string | 0.0 | 0.0 |
| 9 | `display_name_es` | string | 0.0 | 0.0 |
| 10 | `uom` | string | 0.0 | 0.0 |
| 11 | `direction` | string | 0.0 | 0.0 |
| 12 | `date` | date32[day] | 0.0 | 0.0 |
| 13 | `is_partial_day` | bool | 0.0 | 0.0 |
| 14 | `health_status` | string | 0.0 | 0.0 |
| 15 | `status_reason` | string | 0.0 | 0.0 |
| 16 | `status_today` | string | 0.0 | 0.0 |
| 17 | `status_since` | date32[day] | 0.0 | 0.0 |
| 18 | `days_in_status` | int32 | 0.0 | 0.0 |
| 19 | `days_non_normal_30d` | int32 | 0.0 | 0.0 |
| 20 | `active_pre_alert_ids` | list<element: string> | 0.0 | 0.0 |
| 21 | `n_pre_alerts_7d_low` | int32 | 0.0 | 0.0 |
| 22 | `n_pre_alerts_7d_medium` | int32 | 0.0 | 0.0 |
| 23 | `n_pre_alerts_7d_high` | int32 | 0.0 | 0.0 |
| 24 | `trigger_pre_alert_id` | string | 91.8 | 93.9 |
| 25 | `trigger_rule_id` | string | 91.8 | 93.9 |
| 26 | `trigger_level` | string | 91.8 | 93.9 |
| 27 | `trigger_window_kind` | string | 91.8 | 93.9 |
| 28 | `trigger_window_start` | timestamp[us, tz=UTC] | 91.8 | 93.9 |
| 29 | `trigger_observed_start` | timestamp[us, tz=UTC] | 91.8 | 93.9 |
| 30 | `trigger_observed_end` | timestamp[us, tz=UTC] | 91.8 | 93.9 |
| 31 | `trigger_fraction` | double | 91.8 | 93.9 |
| 32 | `trigger_threshold` | double | 91.8 | 93.9 |
| 33 | `trigger_minutes_by_state` | string | 91.8 | 93.9 |
| 34 | `trigger_summary` | string | 91.8 | 93.9 |
| 35 | `n_minutes` | int32 | 11.4 | 6.0 |
| 36 | `n_valid` | int32 | 11.4 | 6.0 |
| 37 | `n_evaluated` | int32 | 11.4 | 6.0 |
| 38 | `valid_ratio` | double | 11.4 | 6.0 |
| 39 | `is_flatlined` | bool | 11.4 | 6.0 |
| 40 | `n_marginal` | int32 | 11.4 | 6.0 |
| 41 | `n_condemning` | int32 | 11.4 | 6.0 |
| 42 | `n_critical` | int32 | 11.4 | 6.0 |
| 43 | `exceedance_ratio` | double | 24.8 | 6.9 |
| 44 | `p50` | double | 22.7 | 6.5 |
| 45 | `p95` | double | 22.7 | 6.5 |
| 46 | `fleet_p50` | double | 1.2 | 0.7 |
| 47 | `fleet_p95` | double | 1.2 | 0.7 |
| 48 | `fleet_n_units` | int32 | 0.0 | 0.0 |
| 49 | `own_baseline_p50` | double | 29.2 | 15.4 |
| 50 | `delta_vs_baseline` | double | 33.3 | 18.9 |
| 51 | `n_detected_events` | int32 | 0.0 | 0.0 |
| 52 | `max_event_minutes` | int32 | 81.8 | 71.6 |
| 53 | `availability` | string | 0.0 | 0.0 |
| 54 | `limits_version` | string | 0.0 | 0.0 |
| 55 | `reference_version` | string | 0.0 | 0.0 |
| 56 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; Capstone: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `model_group`=CDA_FLEET, `component`=ENGINE, `position`=ALL, `functional_group`=INTAKE, `signal_id`=AirFltr, `display_name_es`=Restricción del filtro de aire, `uom`=kPa, `direction`=ABOVE, `date`=2026-04-20, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_reason`=NOT_EVALUATED, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-04-20, `days_in_status`=1, `days_non_normal_30d`=0, `active_pre_alert_ids`=[], `n_pre_alerts_7d_low`=0, `n_pre_alerts_7d_medium`=0, `n_pre_alerts_7d_high`=0, `trigger_window_start`=NaT, `trigger_observed_start`=NaT, `trigger_observed_end`=NaT, `n_minutes`=0.0, `n_valid`=0.0, `n_evaluated`=0.0, `valid_ratio`=0.0, `is_flatlined`=False, `n_marginal`=0.0, `n_condemning`=0.0, `n_critical`=0.0, `fleet_p50`=1.4736291486291486, `fleet_p95`=2.0022595375927175, `fleet_n_units`=8, `n_detected_events`=0, `availability`=MISSING, `limits_version`=20260401, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_9c4c3f4a7fbb82426652
- *CDA, row 8008:* `client`=cda, `unit_id`=T_11, `model_group`=CDA_FLEET, `component`=ENGINE, `position`=ALL, `functional_group`=OIL_PRESSURE, `signal_id`=EngOilPres, `display_name_es`=Presión de aceite del motor, `uom`=kPa, `direction`=BELOW, `date`=2026-06-17, `is_partial_day`=False, `health_status`=NORMAL, `status_reason`=NO_ACTIVE_PRE_ALERTS, `status_today`=NORMAL, `status_since`=2026-06-08, `days_in_status`=10, `days_non_normal_30d`=0, `active_pre_alert_ids`=[], `n_pre_alerts_7d_low`=0, `n_pre_alerts_7d_medium`=0, `n_pre_alerts_7d_high`=0, `trigger_window_start`=NaT, `trigger_observed_start`=NaT, `trigger_observed_end`=NaT, `n_minutes`=1121.0, `n_valid`=1098.0, `n_evaluated`=1098.0, `valid_ratio`=0.9794826048171276, `is_flatlined`=False, `n_marginal`=4.0, `n_condemning`=4.0, `n_critical`=3.0, `exceedance_ratio`=0.18214936247723132, `p50`=472.4495149561685, `p95`=516.0568335455093, `fleet_p50`=442.5184076075688, `fleet_p95`=468.5374555999724, `fleet_n_units`=9, `own_baseline_p50`=475.8524360775716, `delta_vs_baseline`=-3.4029211214030965, `n_detected_events`=2, `max_event_minutes`=2.0, `availability`=OK, `limits_version`=20260601, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_f367bc18a9a9d6b4a777
- *Capstone, row 0:* `client`=capstone, `unit_id`=CA-30, `model_group`=CAPSTONE_CA, `component`=ENGINE, `position`=ALL, `functional_group`=COOLING, `signal_id`=coolant_pressure_psi, `display_name_es`=Presión del refrigerante, `uom`=psi, `direction`=BELOW, `date`=2026-08-31, `is_partial_day`=False, `health_status`=NORMAL, `status_reason`=NO_ACTIVE_PRE_ALERTS, `status_today`=NORMAL, `status_since`=2026-08-31, `days_in_status`=1, `days_non_normal_30d`=0, `active_pre_alert_ids`=[], `n_pre_alerts_7d_low`=0, `n_pre_alerts_7d_medium`=0, `n_pre_alerts_7d_high`=0, `trigger_window_start`=NaT, `trigger_observed_start`=NaT, `trigger_observed_end`=NaT, `n_minutes`=566.0, `n_valid`=566.0, `n_evaluated`=566.0, `valid_ratio`=1.0, `is_flatlined`=False, `n_marginal`=6.0, `n_condemning`=3.0, `n_critical`=0.0, `exceedance_ratio`=0.5300353356890459, `p50`=30.760091666666668, `p95`=57.289899999999996, `fleet_p50`=31.013883333333336, `fleet_p95`=35.40854374999999, `fleet_n_units`=35, `n_detected_events`=0, `availability`=OK, `limits_version`=20260801, `reference_version`=seed-394af7580f11bdf3, `run_id`=run_f6ce857ed43500af302c

#### unit_status_daily

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/unit_status_daily/**/*.parquet` (1,001 rows, 4 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/unit_status_daily/**/*.parquet` (4,200 rows, 4 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 |
| 3 | `model` | string | 100.0 | 100.0 |
| 4 | `model_group` | string | 0.0 | 0.0 |
| 5 | `date` | date32[day] | 0.0 | 0.0 |
| 6 | `is_partial_day` | bool | 0.0 | 0.0 |
| 7 | `health_status` | string | 0.0 | 0.0 |
| 8 | `status_today` | string | 0.0 | 0.0 |
| 9 | `status_since` | date32[day] | 0.0 | 0.0 |
| 10 | `days_in_status` | int32 | 0.0 | 0.0 |
| 11 | `days_non_normal_30d` | int32 | 0.0 | 0.0 |
| 12 | `evidence_basis` | string | 0.0 | 0.0 |
| 13 | `n_components_normal` | int32 | 0.0 | 0.0 |
| 14 | `n_components_warning` | int32 | 0.0 | 0.0 |
| 15 | `n_components_abnormal` | int32 | 0.0 | 0.0 |
| 16 | `n_components_insufficient` | int32 | 0.0 | 0.0 |
| 17 | `components_without_data` | list<element: string> | 0.0 | 0.0 |
| 18 | `dominant_component` | string | 73.0 | 65.7 |
| 19 | `dominant_functional_group` | string | 73.0 | 65.9 |
| 20 | `dominant_signal_id` | string | 73.0 | 65.9 |
| 21 | `review_priority` | string | 0.0 | 0.0 |
| 22 | `priority_reason` | string | 73.0 | 65.7 |
| 23 | `data_last_seen_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 24 | `data_age_days` | double | 0.0 | 0.0 |
| 25 | `feed_status` | string | 0.0 | 0.0 |
| 26 | `reference_version` | string | 0.0 | 0.0 |
| 27 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; Capstone: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `model_group`=CDA_FLEET, `date`=2026-04-20, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-04-20, `days_in_status`=1, `days_non_normal_30d`=0, `evidence_basis`=SIGNALS, `n_components_normal`=0, `n_components_warning`=0, `n_components_abnormal`=0, `n_components_insufficient`=6, `components_without_data`=['BRAKES', 'DIFFERENTIAL', 'ENGINE'], `review_priority`=ROUTINE, `data_last_seen_at`=2026-04-21 03:59:00+00:00, `data_age_days`=8.000694444444445, `feed_status`=PAUSED, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_9c4c3f4a7fbb82426652
- *CDA, row 500:* `client`=cda, `unit_id`=T_11, `model_group`=CDA_FLEET, `date`=2026-06-09, `is_partial_day`=False, `health_status`=NORMAL, `status_today`=NORMAL, `status_since`=2026-06-01, `days_in_status`=9, `days_non_normal_30d`=0, `evidence_basis`=SIGNALS, `n_components_normal`=6, `n_components_warning`=0, `n_components_abnormal`=0, `n_components_insufficient`=0, `components_without_data`=[], `review_priority`=ROUTINE, `data_last_seen_at`=2026-06-09 21:46:00+00:00, `data_age_days`=7.259722222222222, `feed_status`=PAUSED, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_6803cfe2b5efe7c7954c
- *Capstone, row 0:* `client`=capstone, `unit_id`=CA-30, `model_group`=CAPSTONE_CA, `date`=2026-08-31, `is_partial_day`=False, `health_status`=NORMAL, `status_today`=NORMAL, `status_since`=2026-08-31, `days_in_status`=1, `days_non_normal_30d`=0, `evidence_basis`=SIGNALS, `n_components_normal`=1, `n_components_warning`=0, `n_components_abnormal`=0, `n_components_insufficient`=0, `components_without_data`=[], `review_priority`=ROUTINE, `data_last_seen_at`=2026-09-01 00:16:00+00:00, `data_age_days`=10.113888888888889, `feed_status`=ACTIVE, `reference_version`=seed-394af7580f11bdf3, `run_id`=run_f6ce857ed43500af302c

#### telemetry_analyses (identical bytes to health_snapshot/analyses)

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/telemetry_analyses/**/*.parquet` (286 rows, 1 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/telemetry_analyses/**/*.parquet` (1,850 rows, 1 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `analysis_id` | string | 0.0 | 0.0 |
| 2 | `client` | string | 0.0 | 0.0 |
| 3 | `level` | string | 0.0 | 0.0 |
| 4 | `unit_id` | string | 0.0 | 0.0 |
| 5 | `component` | string | 3.8 | 2.7 |
| 6 | `position` | string | 3.8 | 2.7 |
| 7 | `signal_id` | string | 38.5 | 5.4 |
| 8 | `date` | date32[day] | 0.0 | 0.0 |
| 9 | `is_partial_day` | bool | 0.0 | 0.0 |
| 10 | `health_status` | string | 0.0 | 0.0 |
| 11 | `language` | string | 0.0 | 0.0 |
| 12 | `generated_by` | string | 0.0 | 0.0 |
| 13 | `ai_status` | string | 0.0 | 0.0 |
| 14 | `text` | string | 0.0 | 0.1 |
| 15 | `model` | string | 97.2 | 98.5 |
| 16 | `prompt_id` | string | 0.0 | 0.0 |
| 17 | `prompt_version` | string | 0.0 | 0.0 |
| 18 | `input_hash` | string | 0.0 | 0.0 |
| 19 | `input_analysis_ids` | list<element: string> | 98.3 | 99.3 |
| 20 | `evidence_refs` | string | 0.0 | 0.0 |
| 21 | `generated_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 22 | `error` | string | 100.0 | 99.9 |
| 23 | `tokens_in` | int32 | 97.2 | 98.6 |
| 24 | `tokens_out` | int32 | 97.2 | 98.6 |
| 25 | `reference_version` | string | 0.0 | 0.0 |
| 26 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: month=YYYY-MM; Capstone: month=YYYY-MM

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `analysis_id`=ta_002a054f06df1f81f995, `client`=cda, `level`=COMPONENT, `unit_id`=T_18, `component`=STEERING, `position`=ALL, `date`=2026-07-17, `is_partial_day`=False, `health_status`=ABNORMAL, `language`=es, `generated_by`=LLM, `ai_status`=OK, `text`=Anormal en el componente Dirección. El grupo Temperatura de …, `model`=gpt-6-luna, `prompt_id`=telemetry_v1, `prompt_version`=1.0.0, `input_hash`=c73d625761f8aeeb5f9d7499648796def18ebdad5773ef45042098bf58df…, `input_analysis_ids`=['ta_47700967470f8106c3f3'], `evidence_refs`=[{"ref_type": "TELEMETRY_HEALTH", "dataset": "telemetry/gold…, `generated_at`=2026-12-03 09:08:37.820521+00:00, `tokens_in`=493.0, `tokens_out`=260.0, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_40a1f5ab3c9798dfb5b9
- *CDA, row 143:* `analysis_id`=ta_759df6be7de6400e093e, `client`=cda, `level`=COMPONENT, `unit_id`=T_13, `component`=BRAKES, `position`=FL, `date`=2026-07-17, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `language`=es, `generated_by`=TEMPLATE, `ai_status`=OK, `text`=Datos insuficientes: cobertura de señales de 0 %., `prompt_id`=telemetry_template, `prompt_version`=1.0.0, `input_hash`=1de758e345de05c40561f33e20cab15ea0b2ca363e990747af0a3e98b7ef…, `input_analysis_ids`=None, `evidence_refs`=[{"ref_type": "TELEMETRY_HEALTH", "dataset": "telemetry/gold…, `generated_at`=2026-12-03 09:08:37.820521+00:00, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_40a1f5ab3c9798dfb5b9
- *Capstone, row 0:* `analysis_id`=ta_0007423cccf9702a7bfe, `client`=capstone, `level`=SIGNAL, `unit_id`=CA-82, `component`=ENGINE, `position`=ALL, `signal_id`=egt_15_c, `date`=2026-11-21, `is_partial_day`=False, `health_status`=NORMAL, `language`=es, `generated_by`=TEMPLATE, `ai_status`=OK, `text`=Normal: sin pre-alertas activas en los últimos 7 días., `prompt_id`=telemetry_template, `prompt_version`=1.0.0, `input_hash`=1b1b678e54876aa728b99725ad66ff56c048845f4831905f15cae944d88f…, `input_analysis_ids`=None, `evidence_refs`=[{"ref_type": "TELEMETRY_HEALTH", "dataset": "telemetry/gold…, `generated_at`=2026-12-03 11:39:30.581694+00:00, `reference_version`=seed-394af7580f11bdf3, `run_id`=run_037cfea401cfcc420847

#### data_freshness

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/data_freshness/**/*.parquet` (13 rows, 4 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/data_freshness/**/*.parquet` (12 rows, 3 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `source` | string | 0.0 | 0.0 |
| 3 | `date` | date32[day] | 0.0 | 0.0 |
| 4 | `last_ts` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 5 | `as_of` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 6 | `expected_lag_hours` | int32 | 0.0 | 0.0 |
| 7 | `lag_hours` | double | 0.0 | 0.0 |
| 8 | `feed_status` | string | 0.0 | 0.0 |
| 9 | `n_units_catalog` | int32 | 0.0 | 0.0 |
| 10 | `n_units_with_data_7d` | int32 | 0.0 | 0.0 |
| 11 | `units_without_data_7d` | list<element: string> | 0.0 | 0.0 |
| 12 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM …; Capstone: month=YYYY-MM, month=YYYY-MM, month=YYYY-MM

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `source`=signals_minute, `date`=2026-04-29, `last_ts`=2026-04-29 03:59:00+00:00, `as_of`=2026-04-29 04:00:00+00:00, `expected_lag_hours`=48, `lag_hours`=0.016666666666666666, `feed_status`=PAUSED, `n_units_catalog`=11, `n_units_with_data_7d`=11, `units_without_data_7d`=[], `run_id`=run_9c4c3f4a7fbb82426652
- *CDA, row 6:* `client`=cda, `source`=signals_minute, `date`=2026-06-10, `last_ts`=2026-06-10 03:59:00+00:00, `as_of`=2026-06-10 04:00:00+00:00, `expected_lag_hours`=48, `lag_hours`=0.016666666666666666, `feed_status`=PAUSED, `n_units_catalog`=11, `n_units_with_data_7d`=10, `units_without_data_7d`=['T_12'], `run_id`=run_5dfdf00a748fd7742c66
- *Capstone, row 0:* `client`=capstone, `source`=signals_minute, `date`=2026-09-11, `last_ts`=2026-09-11 02:58:00+00:00, `as_of`=2026-09-11 03:00:00+00:00, `expected_lag_hours`=96, `lag_hours`=0.03333333333333333, `feed_status`=ACTIVE, `n_units_catalog`=50, `n_units_with_data_7d`=49, `units_without_data_7d`=['CA-89'], `run_id`=run_f6ce857ed43500af302c

#### health_snapshot/components

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/components/**/*.parquet` (792 rows, 1 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/components/**/*.parquet` (650 rows, 1 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 |
| 3 | `component` | string | 0.0 | 0.0 |
| 4 | `date` | date32[day] | 0.0 | 0.0 |
| 5 | `status` | string | 0.0 | 0.0 |
| 6 | `criticality` | string | 0.0 | 0.0 |
| 7 | `dominant_functional_group` | string | 0.0 | 0.0 |
| 8 | `dominant_functional_group_name_es` | string | 0.0 | 0.0 |
| 9 | `review_priority` | string | 0.0 | 0.0 |
| 10 | `snapshot_date` | date32[day] | 0.0 | 0.0 |
| 11 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: (none); Capstone: (none)

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `component`=BRAKES, `date`=2026-07-06, `status`=INSUFFICIENT_DATA, `criticality`=MEDIUM, `dominant_functional_group`=BRAKE_TEMP, `dominant_functional_group_name_es`=Temperatura de frenos, `review_priority`=ROUTINE, `snapshot_date`=2026-07-17, `run_id`=run_40a1f5ab3c9798dfb5b9
- *CDA, row 396:* `client`=cda, `unit_id`=T_15, `component`=STEERING, `date`=2026-07-06, `status`=WARNING, `criticality`=MEDIUM, `dominant_functional_group`=STEERING_OIL_TEMP, `dominant_functional_group_name_es`=Temperatura de aceite de dirección, `review_priority`=WATCH, `snapshot_date`=2026-07-17, `run_id`=run_40a1f5ab3c9798dfb5b9

#### health_snapshot/groups

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/groups/**/*.parquet` (110 rows, 1 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/groups/**/*.parquet` (550 rows, 1 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 |
| 3 | `model` | string | 100.0 | 100.0 |
| 4 | `component` | string | 0.0 | 0.0 |
| 5 | `functional_group` | string | 0.0 | 0.0 |
| 6 | `display_name_es` | string | 0.0 | 0.0 |
| 7 | `sort_order` | int32 | 0.0 | 0.0 |
| 8 | `date` | date32[day] | 0.0 | 0.0 |
| 9 | `is_partial_day` | bool | 0.0 | 0.0 |
| 10 | `health_status` | string | 0.0 | 0.0 |
| 11 | `status_reason` | string | 0.0 | 0.0 |
| 12 | `status_today` | string | 0.0 | 0.0 |
| 13 | `status_since` | date32[day] | 0.0 | 0.0 |
| 14 | `days_in_status` | int32 | 0.0 | 0.0 |
| 15 | `days_non_normal_30d` | int32 | 0.0 | 0.0 |
| 16 | `n_signals_mapped` | int32 | 0.0 | 0.0 |
| 17 | `n_signals_available` | int32 | 0.0 | 0.0 |
| 18 | `n_signals_evaluated` | int32 | 0.0 | 0.0 |
| 19 | `coverage_ratio` | double | 0.0 | 0.0 |
| 20 | `n_signals_normal` | int32 | 0.0 | 0.0 |
| 21 | `n_signals_warning` | int32 | 0.0 | 0.0 |
| 22 | `n_signals_abnormal` | int32 | 0.0 | 0.0 |
| 23 | `n_signals_insufficient` | int32 | 0.0 | 0.0 |
| 24 | `n_signals_with_condemning` | int32 | 0.0 | 0.0 |
| 25 | `dominant_signal_id` | string | 70.9 | 4.5 |
| 26 | `dominant_signal_name_es` | string | 70.9 | 4.5 |
| 27 | `max_exceedance_ratio` | double | 72.7 | 4.5 |
| 28 | `member_spread` | double | 97.3 | 82.2 |
| 29 | `spread_signal_id` | string | 97.3 | 82.2 |
| 30 | `criticality` | string | 0.0 | 0.0 |
| 31 | `review_priority` | string | 0.0 | 0.0 |
| 32 | `priority_reason` | string | 97.3 | 98.0 |
| 33 | `check_es` | string | 97.3 | 98.0 |
| 34 | `check_review_status` | string | 97.3 | 98.0 |
| 35 | `active_pre_alert_ids` | list<element: string> | 0.0 | 0.0 |
| 36 | `reference_version` | string | 0.0 | 0.0 |
| 37 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: (none); Capstone: (none)

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `component`=BRAKES, `functional_group`=BRAKE_TEMP, `display_name_es`=Temperatura de frenos, `sort_order`=1, `date`=2026-07-17, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_reason`=LOW_COVERAGE, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-07-06, `days_in_status`=12, `days_non_normal_30d`=0, `n_signals_mapped`=4, `n_signals_available`=4, `n_signals_evaluated`=0, `coverage_ratio`=0.0, `n_signals_normal`=0, `n_signals_warning`=0, `n_signals_abnormal`=0, `n_signals_insufficient`=4, `n_signals_with_condemning`=0, `criticality`=MEDIUM, `review_priority`=ROUTINE, `active_pre_alert_ids`=[], `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_40a1f5ab3c9798dfb5b9
- *CDA, row 55:* `client`=cda, `unit_id`=T_15, `component`=ENGINE, `functional_group`=INTAKE, `display_name_es`=Admisión, `sort_order`=2, `date`=2026-07-17, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_reason`=LOW_COVERAGE, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-07-17, `days_in_status`=1, `days_non_normal_30d`=7, `n_signals_mapped`=2, `n_signals_available`=2, `n_signals_evaluated`=0, `coverage_ratio`=0.0, `n_signals_normal`=0, `n_signals_warning`=0, `n_signals_abnormal`=0, `n_signals_insufficient`=2, `n_signals_with_condemning`=0, `criticality`=HIGH, `review_priority`=ROUTINE, `active_pre_alert_ids`=[], `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_40a1f5ab3c9798dfb5b9

#### health_snapshot/signals

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/signals/**/*.parquet` (176 rows, 1 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/signals/**/*.parquet` (1,750 rows, 1 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 |
| 3 | `model` | string | 100.0 | 100.0 |
| 4 | `model_group` | string | 0.0 | 0.0 |
| 5 | `component` | string | 0.0 | 0.0 |
| 6 | `position` | string | 0.0 | 0.0 |
| 7 | `functional_group` | string | 0.0 | 0.0 |
| 8 | `signal_id` | string | 0.0 | 0.0 |
| 9 | `display_name_es` | string | 0.0 | 0.0 |
| 10 | `uom` | string | 0.0 | 0.0 |
| 11 | `direction` | string | 0.0 | 0.0 |
| 12 | `date` | date32[day] | 0.0 | 0.0 |
| 13 | `is_partial_day` | bool | 0.0 | 0.0 |
| 14 | `health_status` | string | 0.0 | 0.0 |
| 15 | `status_reason` | string | 0.0 | 0.0 |
| 16 | `status_today` | string | 0.0 | 0.0 |
| 17 | `status_since` | date32[day] | 0.0 | 0.0 |
| 18 | `days_in_status` | int32 | 0.0 | 0.0 |
| 19 | `days_non_normal_30d` | int32 | 0.0 | 0.0 |
| 20 | `active_pre_alert_ids` | list<element: string> | 0.0 | 0.0 |
| 21 | `n_pre_alerts_7d_low` | int32 | 0.0 | 0.0 |
| 22 | `n_pre_alerts_7d_medium` | int32 | 0.0 | 0.0 |
| 23 | `n_pre_alerts_7d_high` | int32 | 0.0 | 0.0 |
| 24 | `trigger_pre_alert_id` | string | 94.9 | 97.0 |
| 25 | `trigger_rule_id` | string | 94.9 | 97.0 |
| 26 | `trigger_level` | string | 94.9 | 97.0 |
| 27 | `trigger_window_kind` | string | 94.9 | 97.0 |
| 28 | `trigger_window_start` | timestamp[us, tz=UTC] | 94.9 | 97.0 |
| 29 | `trigger_observed_start` | timestamp[us, tz=UTC] | 94.9 | 97.0 |
| 30 | `trigger_observed_end` | timestamp[us, tz=UTC] | 94.9 | 97.0 |
| 31 | `trigger_fraction` | double | 94.9 | 97.0 |
| 32 | `trigger_threshold` | double | 94.9 | 97.0 |
| 33 | `trigger_minutes_by_state` | string | 94.9 | 97.0 |
| 34 | `trigger_summary` | string | 94.9 | 97.0 |
| 35 | `n_minutes` | int32 | 63.6 | 2.0 |
| 36 | `n_valid` | int32 | 63.6 | 2.0 |
| 37 | `n_evaluated` | int32 | 63.6 | 2.0 |
| 38 | `valid_ratio` | double | 63.6 | 2.0 |
| 39 | `is_flatlined` | bool | 63.6 | 2.0 |
| 40 | `n_marginal` | int32 | 63.6 | 2.0 |
| 41 | `n_condemning` | int32 | 63.6 | 2.0 |
| 42 | `n_critical` | int32 | 63.6 | 2.0 |
| 43 | `exceedance_ratio` | double | 74.4 | 3.1 |
| 44 | `p50` | double | 72.7 | 2.6 |
| 45 | `p95` | double | 72.7 | 2.6 |
| 46 | `fleet_p50` | double | 0.0 | 0.0 |
| 47 | `fleet_p95` | double | 0.0 | 0.0 |
| 48 | `fleet_n_units` | int32 | 0.0 | 0.0 |
| 49 | `own_baseline_p50` | double | 22.7 | 2.6 |
| 50 | `delta_vs_baseline` | double | 74.4 | 2.7 |
| 51 | `n_detected_events` | int32 | 0.0 | 0.0 |
| 52 | `max_event_minutes` | int32 | 99.4 | 85.7 |
| 53 | `availability` | string | 0.0 | 0.0 |
| 54 | `limits_version` | string | 0.0 | 0.0 |
| 55 | `reference_version` | string | 0.0 | 0.0 |
| 56 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: (none); Capstone: (none)

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `model_group`=CDA_FLEET, `component`=ENGINE, `position`=ALL, `functional_group`=INTAKE, `signal_id`=AirFltr, `display_name_es`=Restricción del filtro de aire, `uom`=kPa, `direction`=ABOVE, `date`=2026-07-17, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_reason`=NOT_EVALUATED, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-07-06, `days_in_status`=12, `days_non_normal_30d`=0, `active_pre_alert_ids`=[], `n_pre_alerts_7d_low`=0, `n_pre_alerts_7d_medium`=0, `n_pre_alerts_7d_high`=0, `trigger_window_start`=NaT, `trigger_observed_start`=NaT, `trigger_observed_end`=NaT, `n_minutes`=0.0, `n_valid`=0.0, `n_evaluated`=0.0, `valid_ratio`=0.0, `is_flatlined`=False, `n_marginal`=0.0, `n_condemning`=0.0, `n_critical`=0.0, `fleet_p50`=0.5625, `fleet_p95`=0.5625, `fleet_n_units`=1, `n_detected_events`=0, `availability`=MISSING, `limits_version`=20260701, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_40a1f5ab3c9798dfb5b9
- *CDA, row 88:* `client`=cda, `unit_id`=T_15, `model_group`=CDA_FLEET, `component`=ENGINE, `position`=ALL, `functional_group`=INTAKE, `signal_id`=RAftrclrTemp, `display_name_es`=Temperatura del aire después del posenfriador, `uom`=°C, `direction`=ABOVE, `date`=2026-07-17, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_reason`=NOT_EVALUATED, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-07-17, `days_in_status`=1, `days_non_normal_30d`=0, `active_pre_alert_ids`=[], `n_pre_alerts_7d_low`=0, `n_pre_alerts_7d_medium`=0, `n_pre_alerts_7d_high`=0, `trigger_window_start`=NaT, `trigger_observed_start`=NaT, `trigger_observed_end`=NaT, `is_flatlined`=None, `fleet_p50`=18.15, `fleet_p95`=37.815, `fleet_n_units`=3, `own_baseline_p50`=50.05555555555556, `n_detected_events`=0, `availability`=MISSING, `limits_version`=20260701, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_40a1f5ab3c9798dfb5b9

#### health_snapshot/units

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/units/**/*.parquet` (11 rows, 1 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/units/**/*.parquet` (50 rows, 1 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `unit_id` | string | 0.0 | 0.0 |
| 3 | `model` | string | 100.0 | 100.0 |
| 4 | `model_group` | string | 0.0 | 0.0 |
| 5 | `date` | date32[day] | 0.0 | 0.0 |
| 6 | `is_partial_day` | bool | 0.0 | 0.0 |
| 7 | `health_status` | string | 0.0 | 0.0 |
| 8 | `status_today` | string | 0.0 | 0.0 |
| 9 | `status_since` | date32[day] | 0.0 | 0.0 |
| 10 | `days_in_status` | int32 | 0.0 | 0.0 |
| 11 | `days_non_normal_30d` | int32 | 0.0 | 0.0 |
| 12 | `evidence_basis` | string | 0.0 | 0.0 |
| 13 | `n_components_normal` | int32 | 0.0 | 0.0 |
| 14 | `n_components_warning` | int32 | 0.0 | 0.0 |
| 15 | `n_components_abnormal` | int32 | 0.0 | 0.0 |
| 16 | `n_components_insufficient` | int32 | 0.0 | 0.0 |
| 17 | `components_without_data` | list<element: string> | 0.0 | 0.0 |
| 18 | `dominant_component` | string | 81.8 | 86.0 |
| 19 | `dominant_functional_group` | string | 81.8 | 86.0 |
| 20 | `dominant_signal_id` | string | 81.8 | 86.0 |
| 21 | `review_priority` | string | 0.0 | 0.0 |
| 22 | `priority_reason` | string | 81.8 | 86.0 |
| 23 | `data_last_seen_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 24 | `data_age_days` | double | 0.0 | 0.0 |
| 25 | `feed_status` | string | 0.0 | 0.0 |
| 26 | `reference_version` | string | 0.0 | 0.0 |
| 27 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: (none); Capstone: (none)

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `unit_id`=T_10, `model_group`=CDA_FLEET, `date`=2026-07-17, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-07-06, `days_in_status`=12, `days_non_normal_30d`=0, `evidence_basis`=SIGNALS, `n_components_normal`=0, `n_components_warning`=0, `n_components_abnormal`=0, `n_components_insufficient`=6, `components_without_data`=['BRAKES', 'DIFFERENTIAL', 'ENGINE'], `review_priority`=ROUTINE, `data_last_seen_at`=2026-07-17 15:35:00+00:00, `data_age_days`=4.517361111111111, `feed_status`=PAUSED, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_40a1f5ab3c9798dfb5b9
- *CDA, row 5:* `client`=cda, `unit_id`=T_15, `model_group`=CDA_FLEET, `date`=2026-07-17, `is_partial_day`=False, `health_status`=INSUFFICIENT_DATA, `status_today`=INSUFFICIENT_DATA, `status_since`=2026-07-17, `days_in_status`=1, `days_non_normal_30d`=11, `evidence_basis`=SIGNALS, `n_components_normal`=0, `n_components_warning`=0, `n_components_abnormal`=0, `n_components_insufficient`=6, `components_without_data`=['BRAKES', 'DIFFERENTIAL', 'ENGINE'], `review_priority`=ROUTINE, `data_last_seen_at`=2026-07-16 20:40:00+00:00, `data_age_days`=5.305555555555555, `feed_status`=PAUSED, `reference_version`=seed-c21b1b04dbb68c5c, `run_id`=run_40a1f5ab3c9798dfb5b9

#### health_snapshot/freshness

Sources (rows): **CDA** `_prueba_modelo_v2/telemetry/cda/gold/health_snapshot/freshness/**/*.parquet` (1 rows, 1 file(s)); **Capstone** `_prueba_modelo_v2/telemetry/capstone/gold/health_snapshot/freshness/**/*.parquet` (1 rows, 1 file(s))

| # | column | type | % null CDA | % null Capstone |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `source` | string | 0.0 | 0.0 |
| 3 | `date` | date32[day] | 0.0 | 0.0 |
| 4 | `last_ts` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 5 | `as_of` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 6 | `expected_lag_hours` | int32 | 0.0 | 0.0 |
| 7 | `lag_hours` | double | 0.0 | 0.0 |
| 8 | `feed_status` | string | 0.0 | 0.0 |
| 9 | `n_units_catalog` | int32 | 0.0 | 0.0 |
| 10 | `n_units_with_data_7d` | int32 | 0.0 | 0.0 |
| 11 | `units_without_data_7d` | list<element: string> | 0.0 | 0.0 |
| 12 | `run_id` | string | 0.0 | 0.0 |

**Partitioning (observed):** CDA: (none); Capstone: (none)

**Sample rows** (non-null fields only, values truncated):

- *CDA, row 0:* `client`=cda, `source`=signals_minute, `date`=2026-07-22, `last_ts`=2026-07-18 14:57:00+00:00, `as_of`=2026-07-22 04:00:00+00:00, `expected_lag_hours`=48, `lag_hours`=85.05, `feed_status`=PAUSED, `n_units_catalog`=11, `n_units_with_data_7d`=11, `units_without_data_7d`=[], `run_id`=run_40a1f5ab3c9798dfb5b9
- *Capstone, row 0:* `client`=capstone, `source`=signals_minute, `date`=2026-11-27, `last_ts`=2026-11-22 12:31:00+00:00, `as_of`=2026-11-27 03:00:00+00:00, `expected_lag_hours`=96, `lag_hours`=110.48333333333333, `feed_status`=ACTIVE, `n_units_catalog`=50, `n_units_with_data_7d`=49, `units_without_data_7d`=['CA-46'], `run_id`=run_037cfea401cfcc420847

#### silver/signals_minute (wide, one column per signal)

**CDA** — `_prueba_modelo_v2/telemetry/cda/silver/signals_minute/**/*.parquet`: 2,277,054 rows, 30 files (one row group per file), 36 columns; partitioning `iso_year=YYYY/iso_week=WW/part-0.parquet`; key `unit_id, ts` → 0 duplicates; `ts` 2025-12-22 00:00:00+00:00 .. 2026-07-18 14:57:00+00:00.

| column | type | % null |
|---|---|---:|
| `client` | string | 0.0 |
| `unit_id` | string | 0.0 |
| `ts` | timestamp[us, tz=UTC] | 0.0 |
| `operating_state` | string | 0.0 |
| `state_group` | string | 0.0 |
| `is_evaluable` | bool | 0.0 |
| `samples_in_minute` | int32 | 100.0 |
| `gps_lat` | double | 1.7 |
| `gps_lon` | double | 1.7 |
| `gps_elevation_m` | double | 1.4 |

26 signal columns (type, % null): `EngCoolTemp` (double, 2%) · `EngOilPres` (double, 2%) · `RAftrclrTemp` (double, 20%) · `CnkcasePres` (double, 2%) · `LtExhTemp` (double, 2%) · `RtExhTemp` (double, 2%) · `RtLtExhTemp` (double, 36%) · `AirFltr` (double, 39%) · `EngOilFltr` (double, 100%) · `CompInPres1` (double, 100%) · `CompInPres2` (double, 100%) · `TrnLubeTemp` (double, 3%) · `TCOutTemp` (double, 2%) · `DiffTemp` (double, 2%) · `DiffLubePres` (double, 24%) · `LtFBrkTemp` (double, 2%) · `RtFBrkTemp` (double, 2%) · `LtRBrkTemp` (double, 3%) · `RtRBrkTemp` (double, 2%) · `StrgOilTemp` (double, 2%) · `EngSpd` (double, 0%) · `Payload` (double, 0%) · `GroundSpd` (double, 0%) · `ThrottlPos` (double, 0%) · `AmbAirTemp` (double, 49%) · `TrnGear` (double, 0%)

- *CDA, row 1138527:* `client`=cda, `unit_id`=T_24, `ts`=2026-04-04 01:29:00+00:00, `operating_state`=OPERATIONAL, `state_group`=WORKING, `is_evaluable`=True, `gps_lat`=-30.247634679620916, `gps_lon`=-71.09755110307174, `gps_elevation_m`=908.7583323160808, `EngCoolTemp`=79.475, `EngOilPres`=458.79216639433554, `CnkcasePres`=-0.0494152054147065, `LtExhTemp`=176.15864239926742, `RtExhTemp`=173.07061391773692

**Capstone** — `_prueba_modelo_v2/telemetry/capstone/silver/signals_minute/**/*.parquet`: 8,481,270 rows, 34 files (one row group per file), 53 columns; partitioning `iso_year=YYYY/iso_week=WW/part-0.parquet`; key `unit_id, ts` → 0 duplicates; `ts` 2025-12-22 00:00:00+00:00 .. 2026-11-22 12:31:00+00:00.

| column | type | % null |
|---|---|---:|
| `client` | string | 0.0 |
| `unit_id` | string | 0.0 |
| `ts` | timestamp[us, tz=UTC] | 0.0 |
| `operating_state` | string | 0.0 |
| `state_group` | string | 0.0 |
| `is_evaluable` | bool | 0.0 |
| `samples_in_minute` | int32 | 0.0 |
| `gps_lat` | double | 5.8 |
| `gps_lon` | double | 5.8 |
| `gps_elevation_m` | double | 5.8 |

43 signal columns (type, % null): `coolant_temp_c` (double, 0%) · `coolant_pressure_psi` (double, 1%) · `egt_01_c` (double, 1%) · `egt_02_c` (double, 1%) · `egt_03_c` (double, 0%) · `egt_04_c` (double, 1%) · `egt_05_c` (double, 0%) · `egt_06_c` (double, 1%) · `egt_07_c` (double, 1%) · `egt_08_c` (double, 2%) · `egt_09_c` (double, 0%) · `egt_10_c` (double, 2%) · `egt_11_c` (double, 0%) · `egt_12_c` (double, 2%) · `egt_13_c` (double, 0%) · `egt_14_c` (double, 1%) · `egt_15_c` (double, 0%) · `egt_16_c` (double, 1%) · `egt_lb_c` (double, 1%) · `egt_rb_c` (double, 1%) · `egt_avg_c` (double, 0%) · `post_engine_pressure_psi` (double, 26%) · `imt_lbf_c` (double, 0%) · `imt_lbr_c` (double, 1%) · `imt_rbf_c` (double, 1%) · `imt_rbr_c` (double, 1%) · `imp_lb_psi` (double, 0%) · `imp_rb_psi` (double, 0%) · `rifle_oil_pressure_psi` (double, 0%) · `pre_filter_oil_pressure_psi` (double, 0%) · `oil_temp_c` (double, 0%) · `oil_filter_dp_psi` (double, 2%) · `oil_diff_pressure_psi` (double, 0%) · `crankcase_pressure_inh2o` (double, 0%) · `turbo_speed_rpm` (double, 1%) · `fuel_pump_intake_pressure_psi` (double, 19%) · `ecu_temp_c` (double, 3%) · `engine_speed_rpm` (double, 0%) · `engine_load_pct` (double, 0%) · `power_hp` (double, 0%) · `fan_speed_rpm` (double, 26%) · `GroundSpeed` (double, 0%) · `src_gate_off_evaluable` (bool, 0%)

- *Capstone, row 4240635:* `client`=capstone, `unit_id`=CA-89, `ts`=2026-04-27 06:54:00+00:00, `operating_state`=TRANSICION, `state_group`=OTHER, `is_evaluable`=True, `samples_in_minute`=12, `gps_lat`=-26.56669, `gps_lon`=-70.30593, `gps_elevation_m`=970.0, `coolant_temp_c`=68.0, `coolant_pressure_psi`=18.105574999999998, `egt_01_c`=140.11979166666666, `egt_02_c`=123.69270833333333, `egt_03_c`=130.46354166666666, `egt_04_c`=152.94791666666666

### 2.4 Legacy golden alerts (what the dashboard reads today)

#### alerts file.parquet (one per week folder)

Sources (rows): **Capstone** `alerts/golden/capstone/20*/file.parquet` (6,366 rows, 72 file(s)); **CDA** `alerts/golden/cda/20*/file.parquet` (152 rows, 54 file(s)); **EMIN** `alerts/golden/emin/20*/file.parquet` (782 rows, 99 file(s))

| # | column | type | % null Capstone | % null CDA | % null EMIN |
|---|---|---|---:|---:|---:|
| 1 | `FusionID` | large_string | 0.0 | 0.0 | 0.0 |
| 2 | `TelemetryID` | large_string / int64 / large_string | 0.0 | 0.0 | 0.0 |
| 3 | `TribologyID` | double / large_string / double | 94.1 | 78.3 | 98.8 |
| 4 | `Timestamp` | large_string | 0.0 | 0.0 | 0.0 |
| 5 | `UnitId` | large_string | 0.0 | 0.0 | 0.0 |
| 6 | `Trigger_type` | large_string | 0.0 | 0.0 | 0.0 |
| 7 | `Trigger_Var` | large_string | 0.0 | 0.0 | 0.0 |
| 8 | `mensaje_ia` | large_string | 0.0 | 0.0 | 0.0 |
| 9 | `sistema` | large_string | 0.0 | 0.0 | 0.0 |
| 10 | `subsistema` | large_string | 0.0 | 0.0 | 0.0 |
| 11 | `componente` | large_string | 0.0 | 0.0 | 0.0 |
| 12 | `SourceType` | large_string | 0.0 | 0.0 | 0.0 |
| 13 | `mensaje_ia_eng` | large_string | 30.1 | 34.2 | — |
| 14 | `Semana_Resumen_Mantencion` | large_string | — | 0.0 | 1.0 |
| 15 | `Marca` | large_string | — | — | 0.0 |
| 16 | `mapping_source` | large_string | — | — | 0.0 |
| 17 | `mensaje_ia_generado` | bool | — | — | 0.0 |
| 18 | `dominio` | large_string | — | — | 0.0 |
| 19 | `grupo_evento` | large_string | — | — | 0.0 |

**Key checked:** `FusionID` — Capstone: 0 duplicate(s) of 6,366; CDA: 0 duplicate(s) of 152; EMIN: 0 duplicate(s) of 782.

**Partitioning (observed):** `alerts/golden/{client}/{YYYY-MM-DD week start}/file.parquet`

**Sample rows** (non-null fields only, values truncated):

- *Capstone, row 0:* `FusionID`=CAP-6880b334864ffc12f8d1, `TelemetryID`=CAP-6a9f99e9765d3f8ca5c0, `Timestamp`=2025-07-13T04:38:00+00:00, `UnitId`=CA-39, `Trigger_type`=Telemetria, `Trigger_Var`=crankcase_pressure_inh2o, `mensaje_ia`=DIAGNÓSTICO: En la última hora se registró un comportamiento…, `sistema`=motor, `subsistema`=crankcase, `componente`=engine, `SourceType`=Telemetry
- *Capstone, row 3183:* `FusionID`=CAP-33049319901f6ecb4f4a, `TelemetryID`=CAP-8c7079b422ff8ab72832, `Timestamp`=2026-03-10T23:44:00+00:00, `UnitId`=CA-91, `Trigger_type`=Telemetria, `Trigger_Var`=imt_lbf_c, `mensaje_ia`=DIAGNÓSTICO: En la última hora se registró un comportamiento…, `sistema`=motor, `subsistema`=admission, `componente`=admission_lbf, `SourceType`=Telemetry, `mensaje_ia_eng`=DIAGNÓSTICO: In the last hour, an abnormal simultaneous beha…
- *CDA, row 0:* `mensaje_ia`=DIAGNÓSTICO DIRECTO: Variación significativa en EngCoolTemp …, `SourceType`=Telemetry, `subsistema`=Refrigeracion, `UnitId`=T_15, `Trigger_type`=Telemetria, `FusionID`=F-0-1735831320, `Timestamp`=2025-01-02 15:22:00, `Trigger_Var`=['EngCoolTemp'], `sistema`=Motor, `Semana_Resumen_Mantencion`=52-2024, `componente`=MOTOR, `TelemetryID`=0

#### legacy telemetry.parquet (Capstone and CDA; wide, one block of rows per alert)

**Capstone** — `alerts/golden/capstone/20*/telemetry.parquet`: 27 weekly files, union of 122 column names. Column groups by suffix: `(base)` ×11; `_Value` ×39; `_Lower_Limit` ×36; `_Upper_Limit` ×36. Base (unsuffixed) columns: `AlertID`, `Alert_Index`, `Alert_TimeStart`, `TimeStart`, `Unit`, `Trigger`, `State`, `SubState`, `GPSLat`, `GPSLon`, `GPSElevation`.

Example limit columns: `compressor_intake_temp_c_Upper_Limit`, `coolant_pressure_psi_Upper_Limit`, `coolant_temp_c_Upper_Limit`, `crankcase_pressure_inh2o_Upper_Limit`, `ecu_temp_c_Upper_Limit`, `egt_01_c_Upper_Limit`. The weekly files do not all carry the same columns (e.g. `egt_rb_c_Upper_Limit` is absent from some weeks).

**CDA** — `alerts/golden/cda/20*/telemetry.parquet`: 54 weekly files, union of 54 column names. Column groups by suffix: `(base)` ×12; `_Value` ×22; `_Upper_Limit` ×17; `_Lower_Limit` ×3. Base (unsuffixed) columns: `AlertID`, `Alert_Index`, `Alert_TimeStart`, `Trigger`, `TimeStart`, `Unit`, `State`, `SubState`, `PayloadState`, `GPSLat`, `GPSLon`, `GPSElevation`.

Example limit columns: `AirFltr_Upper_Limit`, `CnkcasePres_Upper_Limit`, `DiffTemp_Upper_Limit`, `EngCoolTemp_Upper_Limit`, `EngOilFltr_Upper_Limit`, `EngSpd_Upper_Limit`. The weekly files do not all carry the same columns.

#### legacy _alert_index

Sources (rows): **Capstone** `alerts/golden/capstone/_alert_index.parquet` (6,366 rows, 1 file(s)); **CDA** `alerts/golden/cda/_alert_index.parquet` (152 rows, 1 file(s)); **EMIN** `alerts/golden/emin/_alert_index.parquet` (782 rows, 1 file(s))

| # | column | type | % null Capstone | % null CDA | % null EMIN |
|---|---|---|---:|---:|---:|
| 1 | `FusionID` | large_string | 0.0 | 0.0 | 0.0 |
| 2 | `UnitId` | large_string | 0.0 | 0.0 | 0.0 |
| 3 | `sistema` | large_string | 0.0 | 0.0 | 0.0 |
| 4 | `Trigger_Var` | large_string | 0.0 | 0.0 | 0.0 |
| 5 | `week` | large_string | 0.0 | 0.0 | 0.0 |
| 6 | `row_id` | int64 | 0.0 | 0.0 | 0.0 |

**Key checked:** `FusionID` — Capstone: 0 duplicate(s) of 6,366; CDA: 0 duplicate(s) of 152; EMIN: 0 duplicate(s) of 782.

**Partitioning (observed):** Capstone: (none); CDA: (none); EMIN: (none)

**Sample rows** (non-null fields only, values truncated):

- *Capstone, row 0:* `FusionID`=CAP-e6aab78aa6a0cc28946f, `UnitId`=CA-30, `sistema`=motor, `Trigger_Var`=imp_lb_psi, `week`=2026-02-16, `row_id`=0
- *Capstone, row 3183:* `FusionID`=CAP-34025bbee6fecd93ffc6, `UnitId`=CA-89, `sistema`=motor, `Trigger_Var`=crankcase_pressure_inh2o, `week`=2026-08-03, `row_id`=3183

#### legacy golden limits (2 levels: warn/crit)

Sources (rows): **Capstone** `telemetry/golden/capstone/limits/**/*.parquet` (37 rows, 1 file(s)); **CDA** `telemetry/golden/cda/limits/**/*.parquet` (34 rows, 1 file(s))

| # | column | type | % null Capstone | % null CDA |
|---|---|---|---:|---:|
| 1 | `client` | string | 0.0 | 0.0 |
| 2 | `limits_version` | string | 0.0 | 0.0 |
| 3 | `model_group` | string | 0.0 | 0.0 |
| 4 | `signal_id` | string | 0.0 | 0.0 |
| 5 | `operating_state` | string | 0.0 | 0.0 |
| 6 | `direction` | string | 0.0 | 0.0 |
| 7 | `warn_limit` | double | 0.0 | 0.0 |
| 8 | `crit_limit` | double | 0.0 | 0.0 |
| 9 | `limit_source` | string | 0.0 | 0.0 |
| 10 | `method` | string | 0.0 | 0.0 |
| 11 | `n_minutes` | int64 | 0.0 | 0.0 |
| 12 | `n_units` | int64 | 0.0 | 0.0 |
| 13 | `n_distinct_values` | int64 | 0.0 | 0.0 |
| 14 | `training_start` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 15 | `training_end` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 16 | `computed_at` | timestamp[us, tz=UTC] | 0.0 | 0.0 |
| 17 | `run_id` | string | 0.0 | 0.0 |
| 18 | `reference_version` | string | 0.0 | 0.0 |

**Key checked:** `signal_id, operating_state, direction` — Capstone: 0 duplicate(s) of 37; CDA: 0 duplicate(s) of 34.

**Partitioning (observed):** Capstone: limits_version=YYYYMMDD; CDA: limits_version=YYYYMMDD

**Sample rows** (non-null fields only, values truncated):

- *Capstone, row 0:* `client`=capstone, `limits_version`=20261101, `model_group`=CAPSTONE_CA, `signal_id`=coolant_temp_c, `operating_state`=POTENCIA, `direction`=HIGH, `warn_limit`=88.91666666666667, `crit_limit`=89.0, `limit_source`=STATISTICAL, `method`=P99/P99.8, `n_minutes`=1234937, `n_units`=50, `n_distinct_values`=1006, `training_start`=2026-05-05 03:00:00+00:00, `training_end`=2026-11-01 03:00:00+00:00, `computed_at`=2026-11-12 00:00:00+00:00, `run_id`=run_81f5ba754cf4779363b4, `reference_version`=seed-fbdb2591c84bf6d9
- *Capstone, row 18:* `client`=capstone, `limits_version`=20261101, `model_group`=CAPSTONE_CA, `signal_id`=egt_lb_c, `operating_state`=POTENCIA, `direction`=HIGH, `warn_limit`=572.8802083333334, `crit_limit`=582.3177083333334, `limit_source`=STATISTICAL, `method`=P99/P99.8, `n_minutes`=1230536, `n_units`=50, `n_distinct_values`=35132, `training_start`=2026-05-05 03:00:00+00:00, `training_end`=2026-11-01 03:00:00+00:00, `computed_at`=2026-11-12 00:00:00+00:00, `run_id`=run_81f5ba754cf4779363b4, `reference_version`=seed-fbdb2591c84bf6d9

### 2.5 Oil

#### oil classified (golden)

Sources (rows): **Capstone** `oil/golden/capstone/classified.parquet` (3,906 rows, 1 file(s)); **CDA** `oil/golden/cda/classified.parquet` (5,528 rows, 1 file(s)); **EMIN** `oil/golden/emin/classified.parquet` (1,604 rows, 1 file(s))

| # | column | type | % null Capstone | % null CDA | % null EMIN |
|---|---|---|---:|---:|---:|
| 1 | `client` | large_string | 0.0 | 0.0 | 0.0 |
| 2 | `sampleNumber` | large_string | 0.0 | 0.0 | 0.0 |
| 3 | `sampleDate` | timestamp[us] | 0.0 | 0.0 | 0.0 |
| 4 | `labDate` | timestamp[us] | 0.0 | 0.0 | 0.0 |
| 5 | `reportDate` | timestamp[us] | 0.0 | 0.0 | 0.0 |
| 6 | `site` | large_string | 0.0 | 0.0 | 0.0 |
| 7 | `unitId` | large_string | 0.0 | 0.0 | 0.0 |
| 8 | `machineName` | large_string | 0.0 | 0.0 | 0.0 |
| 9 | `machineModel` | large_string | 0.0 | 0.0 | 0.0 |
| 10 | `machineBrand` | large_string | 0.0 | 0.0 | 0.0 |
| 11 | `machineHours` | double | 2.5 | 0.4 | 0.0 |
| 12 | `machineSerialNumber` | null / large_string / large_string | 100.0 | 0.0 | 0.0 |
| 13 | `componentName` | large_string | 0.0 | 0.0 | 0.0 |
| 14 | `componentHours` | double / null | 53.0 | 4.7 | 100.0 |
| 15 | `componentSerialNumber` | large_string / null | 0.0 | 96.8 | 100.0 |
| 16 | `oilMeter` | double | 23.0 | 0.7 | 36.7 |
| 17 | `oilBrand` | large_string | 0.0 | 1.5 | 0.0 |
| 18 | `oilType` | large_string | 0.0 | 37.7 | 0.0 |
| 19 | `oilWeight` | null / large_string / null | 100.0 | 0.2 | 100.0 |
| 20 | `previousSampleNumber` | large_string | 1.3 | 2.0 | 18.3 |
| 21 | `previousSampleDate` | timestamp[us] | 1.3 | 2.0 | 18.3 |
| 22 | `daysSincePrevious` | int64 | 1.3 | 2.0 | 18.3 |
| 23 | `Hierro` | double | 0.0 | 0.7 | 0.0 |
| 24 | `Cromo` | double | 0.0 | 0.7 | 0.0 |
| 25 | `Aluminio` | double | 0.0 | 0.7 | 0.0 |
| 26 | `Cobre` | double | 0.0 | 0.7 | 0.0 |
| 27 | `Plomo` | double | 0.0 | 0.7 | 0.0 |
| 28 | `Níquel` | double | 0.0 | 0.7 | 19.1 |
| 29 | `Plata` | double | 0.0 | 0.7 | 0.2 |
| 30 | `Estaño` | double | 0.0 | 0.7 | 19.3 |
| 31 | `Titanio` | double | 0.0 | 0.7 | 19.3 |
| 32 | `Vanadio` | double | 0.0 | 0.7 | 19.3 |
| 33 | `Manganeso` | double | 0.4 | 1.0 | 19.7 |
| 34 | `Silicio` | double | 0.0 | 0.7 | 0.0 |
| 35 | `Potasio` | double | 1.0 | 0.7 | 0.0 |
| 36 | `Sodio` | double | 0.0 | 0.7 | 0.2 |
| 37 | `Zinc` | double | 0.0 | 0.7 | 19.1 |
| 38 | `Bario` | double | 0.0 | 1.0 | 19.3 |
| 39 | `Boro` | double | 0.0 | 0.7 | 0.0 |
| 40 | `Calcio` | double | 0.0 | 0.7 | 0.0 |
| 41 | `Molibdeno` | double | 0.0 | 0.7 | 0.0 |
| 42 | `Magnesio` | double | 0.0 | 0.7 | 0.4 |
| 43 | `Fósforo` | double | 0.0 | 0.7 | 0.0 |
| 44 | `Viscocidad` | double | 0.1 | 0.8 | 31.7 |
| 45 | `Índice PQ` | double | 0.0 | 0.0 | 19.7 |
| 46 | `Numero Total Basico` | double | 66.5 | 93.1 | 73.7 |
| 47 | `Conteo de partículas` | double | 0.0 | 100.0 | — |
| 48 | `Oxidación` | double | 66.5 | 80.4 | 20.0 |
| 49 | `Agua` | double | 41.2 | 100.0 | 20.4 |
| 50 | `Refrigerante` | double | 0.0 | 50.8 | — |
| 51 | `Combustible` | double | 41.2 | 80.4 | — |
| 52 | `Hollín` | double | 66.6 | 80.4 | 73.7 |
| 53 | `componentNameNormalized` | large_string | 0.0 | 0.0 | 0.0 |
| 54 | `oilHourRange` | large_string | 0.0 | 0.0 | 0.0 |
| 55 | `evolution_ratio_Hierro` | double | 23.1 | 1.5 | 36.7 |
| 56 | `evolution_ratio_Cromo` | double | 23.0 | 1.5 | 36.7 |
| 57 | `evolution_ratio_Aluminio` | double | 23.0 | 1.5 | 36.7 |
| 58 | `evolution_ratio_Cobre` | double | 23.0 | 1.5 | 36.7 |
| 59 | `evolution_ratio_Plomo` | double | 23.0 | 1.5 | 36.7 |
| 60 | `evolution_ratio_Níquel` | double | 23.0 | 1.5 | 47.0 |
| 61 | `evolution_ratio_Plata` | double | 23.0 | 1.5 | 36.8 |
| 62 | `evolution_ratio_Estaño` | double | 23.0 | 1.5 | 47.1 |
| 63 | `evolution_ratio_Titanio` | double | 23.0 | 1.5 | 47.1 |
| 64 | `evolution_ratio_Vanadio` | double | 23.0 | 1.5 | 47.1 |
| 65 | `evolution_ratio_Manganeso` | double | 23.4 | 1.8 | 47.4 |
| 66 | `evolution_ratio_Silicio` | double | 23.0 | 1.5 | 36.7 |
| 67 | `evolution_ratio_Potasio` | double | 23.8 | 1.5 | 36.7 |
| 68 | `evolution_ratio_Sodio` | double | 23.0 | 1.5 | 36.8 |
| 69 | `evolution_ratio_Zinc` | double | 23.1 | 1.5 | 47.0 |
| 70 | `evolution_ratio_Bario` | double | 23.0 | 1.8 | 47.1 |
| 71 | `evolution_ratio_Boro` | double | 23.0 | 1.5 | 36.7 |
| 72 | `evolution_ratio_Calcio` | double | 23.0 | 1.5 | 36.7 |
| 73 | `evolution_ratio_Molibdeno` | double | 23.0 | 1.5 | 36.7 |
| 74 | `evolution_ratio_Magnesio` | double | 23.0 | 1.5 | 37.0 |
| 75 | `evolution_ratio_Fósforo` | double | 23.0 | 1.5 | 36.7 |
| 76 | `evolution_ratio_Viscocidad` | double | 23.1 | 1.6 | 56.4 |
| 77 | `evolution_ratio_Índice PQ` | double | 23.0 | 0.8 | 47.4 |
| 78 | `evolution_ratio_Numero Total Basico` | double | 68.2 | 93.1 | 80.7 |
| 79 | `evolution_ratio_Conteo de partículas` | double | 23.0 | — | — |
| 80 | `evolution_ratio_Oxidación` | double | 68.2 | 80.6 | 47.5 |
| 81 | `evolution_ratio_Agua` | double | 61.3 | — | 47.9 |
| 82 | `evolution_ratio_Refrigerante` | double | 23.0 | 51.2 | — |
| 83 | `evolution_ratio_Combustible` | double | 61.3 | 80.6 | — |
| 84 | `evolution_ratio_Hollín` | double | 68.2 | 80.6 | 80.7 |
| 85 | `componentHours_raw` | double | 11.9 | — | — |
| 86 | `oilMeter_raw` | double | 20.6 | — | 25.6 |
| 87 | `componentHours_flag` | large_string | 0.0 | — | — |
| 88 | `es_reset` | bool | 0.0 | — | — |
| 89 | `componentHours_filled` | double | 44.2 | — | — |
| 90 | `ciclo_motor` | int64 | 0.0 | — | — |
| 91 | `oilMeter_flag` | large_string | 0.0 | — | 0.0 |
| 92 | `es_cambio_aceite` | bool | 0.0 | — | 0.0 |
| 93 | `oilMeter_filled` | double | 15.8 | — | 36.7 |
| 94 | `ciclo_aceite` | int64 | 0.0 | — | 0.0 |
| 95 | `essays_broken` | int64 | 0.0 | 0.0 | 0.0 |
| 96 | `desgaste_essays_broken` | int64 | 0.0 | 0.0 | 0.0 |
| 97 | `severity_score` | int64 | 0.0 | 0.0 | 0.0 |
| 98 | `classification_score` | int64 | 0.0 | 0.0 | 0.0 |
| 99 | `report_status` | large_string | 0.0 | 0.0 | 0.0 |
| 100 | `breached_essays` | large_string | 0.0 | 0.0 | 0.0 |
| 101 | `limit_source` | large_string | 0.0 | 0.0 | 0.0 |
| 102 | `limit_source_inferior` | large_string | 0.0 | 0.0 | 0.0 |
| 103 | `ratio_limit_source` | large_string | 0.0 | 0.0 | 0.0 |
| 104 | `anomalyType` | large_string | 0.0 | 0.0 | 0.0 |
| 105 | `trackingState` | large_string | 0.0 | — | 0.0 |
| 106 | `ai_recommendation` | large_string | 0.2 | 0.0 | 1.6 |
| 107 | `ai_generated_at` | timestamp[us] | 0.2 | 0.0 | 1.6 |

**Key checked:** `sampleNumber` — Capstone: 0 duplicate(s) of 3,906; CDA: 0 duplicate(s) of 5,528; EMIN: 0 duplicate(s) of 1,604.

**Partitioning (observed):** Capstone: (none); CDA: (none); EMIN: (none)

`sampleNumber` is the join key used by the V2 oil evidence (`keys.sample_number`).

**Sample rows** (non-null fields only, values truncated):

- *Capstone, row 0:* `client`=CAPSTONE, `sampleNumber`=3452, `sampleDate`=2024-01-03 00:00:00, `labDate`=2024-01-03 00:00:00, `reportDate`=2024-01-03 00:00:00, `site`=MINA, `unitId`=CA-30, `machineName`=camion, `machineModel`=930-E, `machineBrand`=komatsu, `machineHours`=18122.0, `machineSerialNumber`=None, `componentName`=MOTOR DIESEL, `componentSerialNumber`=190, `oilMeter`=218.0, `oilBrand`=MOBIL DELVAC 1 5W-40, `oilType`=MOBIL DELVAC 1 5W-40, `oilWeight`=None, `previousSampleDate`=NaT, `daysSincePrevious`=<NA>, `Hierro`=8.71, `Cromo`=0.01, `Aluminio`=1.4, `Cobre`=0.39, `Plomo`=0.13, `Níquel`=0.0, `Plata`=0.0, `Estaño`=0.0, `Titanio`=0.0, `Vanadio`=0.78, `Manganeso`=0.06, `Silicio`=3.01, `Potasio`=0.94, `Sodio`=2.51, `Zinc`=1468.0, `Bario`=0.0, `Boro`=52.17, `Calcio`=2265.0, `Molibdeno`=1.3, `Magnesio`=435.41, `Fósforo`=1369.0, `Viscocidad`=15.58, `Índice PQ`=0.0, `Numero Total Basico`=10.0, `Conteo de partículas`=0.0, `Oxidación`=17.9, `Refrigerante`=0.0, `Hollín`=0.08, `componentNameNormalized`=motor diesel, `oilHourRange`=LT_1000, `evolution_ratio_Hierro`=0.03995412844036698, `evolution_ratio_Cromo`=4.587155963302752e-05, `evolution_ratio_Aluminio`=0.006422018348623853, `evolution_ratio_Cobre`=0.0017889908256880735, `evolution_ratio_Plomo`=0.0005963302752293578, `evolution_ratio_Níquel`=0.0, `evolution_ratio_Plata`=0.0, `evolution_ratio_Estaño`=0.0, `evolution_ratio_Titanio`=0.0, `evolution_ratio_Vanadio`=0.003577981651376147, `evolution_ratio_Manganeso`=0.0002752293577981651, `evolution_ratio_Silicio`=0.013807339449541283, `evolution_ratio_Potasio`=0.004311926605504587, `evolution_ratio_Sodio`=0.011513761467889906, `evolution_ratio_Zinc`=6.73394495412844, `evolution_ratio_Bario`=0.0, `evolution_ratio_Boro`=0.2393119266055046, `evolution_ratio_Calcio`=10.389908256880734, `evolution_ratio_Molibdeno`=0.005963302752293578, `evolution_ratio_Magnesio`=1.9972935779816514, `evolution_ratio_Fósforo`=6.279816513761468, `evolution_ratio_Viscocidad`=0.07146788990825688, `evolution_ratio_Índice PQ`=0.0, `evolution_ratio_Numero Total Basico`=0.045871559633027525, `evolution_ratio_Conteo de partículas`=0.0, `evolution_ratio_Oxidación`=0.08211009174311926, `evolution_ratio_Refrigerante`=0.0, `evolution_ratio_Hollín`=0.0003669724770642202, `componentHours_raw`=0.0, `oilMeter_raw`=218.0, `componentHours_flag`=cero_relleno, `es_reset`=False, `ciclo_motor`=1, `oilMeter_flag`=ok, `es_cambio_aceite`=False, `oilMeter_filled`=218.0, `ciclo_aceite`=1, `essays_broken`=0, `desgaste_essays_broken`=0, `severity_score`=0, `classification_score`=0, `report_status`=Normal, `breached_essays`=[], `limit_source`=fallback_global, `limit_source_inferior`=missing, `ratio_limit_source`=not_implemented, `anomalyType`=Normal, `trackingState`=Normal, `ai_recommendation`=Niveles de desgaste junto a contaminación externa dentro de …, `ai_generated_at`=2026-12-04 05:00:26.315004
- *Capstone, row 1953:* `client`=CAPSTONE, `sampleNumber`=5597, `sampleDate`=2024-07-12 00:00:00, `labDate`=2024-07-12 00:00:00, `reportDate`=2024-07-12 00:00:00, `site`=MINA, `unitId`=CA-51, `machineName`=camion, `machineModel`=930-E, `machineBrand`=komatsu, `machineHours`=6591.0, `machineSerialNumber`=None, `componentName`=MOTOR DIESEL, `componentSerialNumber`=211, `oilMeter`=483.0, `oilBrand`=MOBIL DELVAC 1 5W-40, `oilType`=MOBIL DELVAC 1 5W-40, `oilWeight`=None, `previousSampleNumber`=5594, `previousSampleDate`=2024-07-01 00:00:00, `daysSincePrevious`=11, `Hierro`=5.58, `Cromo`=0.0, `Aluminio`=1.04, `Cobre`=0.68, `Plomo`=1.66, `Níquel`=0.92, `Plata`=0.0, `Estaño`=0.0, `Titanio`=0.0, `Vanadio`=0.24, `Manganeso`=0.0, `Silicio`=4.21, `Potasio`=0.0, `Sodio`=2.31, `Zinc`=1825.0, `Bario`=0.0, `Boro`=52.11, `Calcio`=2697.0, `Molibdeno`=2.55, `Magnesio`=424.06, `Fósforo`=1318.0, `Viscocidad`=14.77, `Índice PQ`=0.0, `Numero Total Basico`=10.5, `Conteo de partículas`=0.0, `Oxidación`=16.4, `Refrigerante`=0.0, `Hollín`=0.18, `componentNameNormalized`=motor diesel, `oilHourRange`=LT_1000, `evolution_ratio_Hierro`=0.0115527950310559, `evolution_ratio_Cromo`=0.0, `evolution_ratio_Aluminio`=0.002153209109730849, `evolution_ratio_Cobre`=0.0014078674948240168, `evolution_ratio_Plomo`=0.003436853002070393, `evolution_ratio_Níquel`=0.0019047619047619048, `evolution_ratio_Plata`=0.0, `evolution_ratio_Estaño`=0.0, `evolution_ratio_Titanio`=0.0, `evolution_ratio_Vanadio`=0.0004968944099378882, `evolution_ratio_Manganeso`=0.0, `evolution_ratio_Silicio`=0.008716356107660455, `evolution_ratio_Potasio`=0.0, `evolution_ratio_Sodio`=0.004782608695652174, `evolution_ratio_Zinc`=3.7784679089026914, `evolution_ratio_Bario`=0.0, `evolution_ratio_Boro`=0.10788819875776397, `evolution_ratio_Calcio`=5.583850931677019, `evolution_ratio_Molibdeno`=0.0052795031055900615, `evolution_ratio_Magnesio`=0.8779710144927536, `evolution_ratio_Fósforo`=2.728778467908903, `evolution_ratio_Viscocidad`=0.030579710144927535, `evolution_ratio_Índice PQ`=0.0, `evolution_ratio_Numero Total Basico`=0.021739130434782608, `evolution_ratio_Conteo de partículas`=0.0, `evolution_ratio_Oxidación`=0.03395445134575569, `evolution_ratio_Refrigerante`=0.0, `evolution_ratio_Hollín`=0.0003726708074534161, `componentHours_raw`=0.0, `oilMeter_raw`=483.0, `componentHours_flag`=cero_relleno, `es_reset`=False, `ciclo_motor`=1, `oilMeter_flag`=ok, `es_cambio_aceite`=False, `oilMeter_filled`=483.0, `ciclo_aceite`=7, `essays_broken`=0, `desgaste_essays_broken`=0, `severity_score`=0, `classification_score`=0, `report_status`=Normal, `breached_essays`=[], `limit_source`=fallback_global, `limit_source_inferior`=missing, `ratio_limit_source`=not_implemented, `anomalyType`=Normal, `trackingState`=Normal, `ai_recommendation`=Niveles de desgaste junto a contaminación externa dentro de …, `ai_generated_at`=2026-12-04 05:01:35.184988

#### oil stewart_limits_four (LIC/LIM/LSM/LSC)

Sources (rows): **Capstone** `oil/golden/capstone/stewart_limits_four.parquet` (20 rows, 1 file(s)); **CDA** `oil/golden/cda/stewart_limits_four.parquet` (310 rows, 1 file(s)); **EMIN** `oil/golden/emin/stewart_limits_four.parquet` (716 rows, 1 file(s))

| # | column | type | % null Capstone | % null CDA | % null EMIN |
|---|---|---|---:|---:|---:|
| 1 | `client` | large_string | 0.0 | 0.0 | 0.0 |
| 2 | `machine` | large_string | 0.0 | 0.0 | 0.0 |
| 3 | `component` | large_string | 0.0 | 0.0 | 0.0 |
| 4 | `essay` | large_string | 0.0 | 0.0 | 0.0 |
| 5 | `oilHourRange` | large_string | 0.0 | 0.0 | 0.0 |
| 6 | `GroupElement` | large_string | 0.0 | 0.0 | 0.0 |
| 7 | `min_value` | double | 0.0 | 0.0 | 0.0 |
| 8 | `LIC` | double | 90.0 | 77.4 | 76.7 |
| 9 | `LIM` | double | 90.0 | 77.4 | 76.7 |
| 10 | `LSM` | double | 0.0 | 0.0 | 0.0 |
| 11 | `LSC` | double | 0.0 | 0.0 | 0.0 |
| 12 | `sample_count` | int64 | 0.0 | 0.0 | 0.0 |
| 13 | `calculation_date` | large_string | 0.0 | 0.0 | 0.0 |

**Partitioning (observed):** Capstone: (none); CDA: (none); EMIN: (none)

**Sample rows** (non-null fields only, values truncated):

- *Capstone, row 0:* `client`=CAPSTONE, `machine`=camion, `component`=motor diesel, `essay`=Agua, `oilHourRange`=UNKNOWN, `GroupElement`=Conteo, `min_value`=0.0, `LSM`=0.1, `LSC`=0.3, `sample_count`=2275, `calculation_date`=2026-11-23T23:15:39.116332+00:00
- *Capstone, row 10:* `client`=CAPSTONE, `machine`=camion, `component`=motor diesel, `essay`=Níquel, `oilHourRange`=UNKNOWN, `GroupElement`=Desgaste, `min_value`=0.0, `LSM`=3.0, `LSC`=5.0, `sample_count`=3892, `calculation_date`=2026-11-23T23:15:39.116332+00:00
- *CDA, row 0:* `client`=CDA, `machine`=camion, `component`=convertidor, `essay`=Hierro, `oilHourRange`=LT_1000, `GroupElement`=Desgaste, `min_value`=3.0, `LSM`=15.0, `LSC`=24.0, `sample_count`=201, `calculation_date`=2026-10-27T18:04:58.265960

### 2.6 Operations and auxiliary

#### ops/runs ledger

Sources (rows): **all** `ops/runs/**/*.parquet` (51 rows, 51 file(s))

| # | column | type | % null all |
|---|---|---|---:|
| 1 | `run_id` | string | 0.0 |
| 2 | `pipeline` | string | 0.0 |
| 3 | `client` | string | 0.0 |
| 4 | `mode` | string | 0.0 |
| 5 | `as_of` | timestamp[us, tz=UTC] | 0.0 |
| 6 | `started_at` | timestamp[us, tz=UTC] | 0.0 |
| 7 | `finished_at` | timestamp[us, tz=UTC] | 0.0 |
| 8 | `status` | string | 0.0 |
| 9 | `code_version` | string | 0.0 |
| 10 | `reference_version` | string | 0.0 |
| 11 | `limits_version` | string | 0.0 |
| 12 | `rule_version` | string | 0.0 |
| 13 | `policy_version` | string | 0.0 |
| 14 | `watermarks` | string | 0.0 |
| 15 | `counts` | string | 0.0 |
| 16 | `quality` | string | 0.0 |
| 17 | `error` | string | 100.0 |

**Key checked:** `run_id` — all: 0 duplicate(s) of 51.

**Partitioning (observed):** all: pipeline=AI/month=YYYY-MM, pipeline=AI/month=YYYY-MM, pipeline=ALERTS/month=YYYY-MM …

**Sample rows** (non-null fields only, values truncated):

- *all, row 0:* `run_id`=ai_1596dbe07225bc33292ba94f, `pipeline`=AI, `client`=capstone, `mode`=INCREMENTAL, `as_of`=2026-11-18 20:27:15.892323+00:00, `started_at`=2026-11-18 20:27:15.892323+00:00, `finished_at`=2026-11-18 20:27:55.368529+00:00, `status`=SUCCESS, `code_version`=WORKTREE:5cbab38e5128ecefbfa84734, `reference_version`=seed-fbdb2591c84bf6d9, `limits_version`=NOT_APPLICABLE, `rule_version`=NOT_APPLICABLE, `policy_version`=1.1.0, `watermarks`={}, `counts`={"ai_analyses": 8}, `quality`={"generated_this_run": 4, "notifications_enabled": false}

#### EMIN hourmeter_daily

Sources (rows): **EMIN** `auxiliar/golden/emin/hourmeter_daily.parquet` (48,515 rows, 1 file(s))

| # | column | type | % null EMIN |
|---|---|---|---:|
| 1 | `client` | large_string | 0.0 |
| 2 | `unitId` | large_string | 0.0 |
| 3 | `assetKey` | large_string | 0.0 |
| 4 | `unitCode` | large_string | 0.1 |
| 5 | `manufacturer` | large_string | 0.0 |
| 6 | `date` | date32[day] | 0.0 |
| 7 | `hourmeter` | double | 0.0 |
| 8 | `hourmeterRaw` | double | 0.0 |
| 9 | `readings` | int64 | 0.0 |
| 10 | `gapDays` | int64 | 0.4 |
| 11 | `epoch` | int64 | 0.0 |
| 12 | `flag` | large_string | 0.0 |
| 13 | `sourceFile` | large_string | 0.0 |
| 14 | `processedAt` | timestamp[us, tz=UTC] | 0.0 |

**Partitioning (observed):** EMIN: (none)

**Sample rows** (non-null fields only, values truncated):

- *EMIN, row 0:* `client`=emin, `unitId`=BULL_022, `assetKey`=MB800354, `unitCode`=BULL-022, `manufacturer`=CAT, `date`=2025-10-01, `hourmeter`=9789.7111, `hourmeterRaw`=9789.7111, `readings`=1, `gapDays`=<NA>, `epoch`=0, `flag`=ok, `sourceFile`=CAT.parquet, `processedAt`=2026-12-04 22:31:24.180972+00:00

### 2.7 Other datasets found

#### legacy golden score_thresholds — capstone (thresholds of rule `T_LIMIT_SCORE`)

`telemetry/golden/capstone/score_thresholds/**/*.parquet` — 35 rows, 1 file(s), 16 columns.

| column | type | % null |
|---|---|---:|
| `client` | string | 0.0 |
| `limits_version` | string | 0.0 |
| `model_group` | string | 0.0 |
| `signal_id` | string | 0.0 |
| `rule_id` | string | 0.0 |
| `rule_version` | string | 0.0 |
| `window_minutes` | int32 | 0.0 |
| `alpha_medium` | double | 0.0 |
| `alpha_high` | double | 0.0 |
| `threshold_medium` | double | 0.0 |
| `threshold_high` | double | 0.0 |
| `threshold_mode` | string | 0.0 |
| `support` | string | 0.0 |
| `n_training_windows` | int64 | 0.0 |
| `training_score_p50` | double | 0.0 |
| `training_score_p99` | double | 0.0 |

**Key checked:** `model_group, signal_id` — 0 duplicate(s) of 35.

**Sample row** (non-null fields): `client`=capstone, `limits_version`=20261101, `model_group`=CAPSTONE_CA, `signal_id`=egt_14_c, `rule_id`=T_LIMIT_SCORE, `rule_version`=1.1.0, `window_minutes`=240, `alpha_medium`=0.00017006802721088434, `alpha_high`=1.7006802721088435e-05, `threshold_medium`=151.80663265306066, `threshold_high`=214.0, `threshold_mode`=CALIBRATED, `support`=LOW, `n_training_windows`=37620, `training_score_p50`=0.0, `training_score_p99`=11.0

#### legacy golden score_thresholds — cda (thresholds of rule `T_LIMIT_SCORE`)

`telemetry/golden/cda/score_thresholds/**/*.parquet` — 16 rows, 1 file(s), 16 columns.

| column | type | % null |
|---|---|---:|
| `client` | string | 0.0 |
| `limits_version` | string | 0.0 |
| `model_group` | string | 0.0 |
| `signal_id` | string | 0.0 |
| `rule_id` | string | 0.0 |
| `rule_version` | string | 0.0 |
| `window_minutes` | int32 | 0.0 |
| `alpha_medium` | double | 0.0 |
| `alpha_high` | double | 0.0 |
| `threshold_medium` | double | 0.0 |
| `threshold_high` | double | 0.0 |
| `threshold_mode` | string | 0.0 |
| `support` | string | 0.0 |
| `n_training_windows` | int64 | 0.0 |
| `training_score_p50` | double | 0.0 |
| `training_score_p99` | double | 0.0 |

**Key checked:** `model_group, signal_id` — 0 duplicate(s) of 16.

**Sample row** (non-null fields): `client`=cda, `limits_version`=20260719, `model_group`=CDA_FLEET, `signal_id`=RAftrclrTemp, `rule_id`=T_LIMIT_SCORE, `rule_version`=1.1.0, `window_minutes`=60, `alpha_medium`=9.300595238095238e-05, `alpha_high`=9.300595238095237e-06, `threshold_medium`=55.0, `threshold_high`=73.0, `threshold_mode`=CALIBRATED, `support`=LOW, `n_training_windows`=25541, `training_score_p50`=0.0, `training_score_p99`=20.0

#### legacy minute silver `Telemetry_Wide_With_States` — capstone

`telemetry/silver/capstone/Telemetry_Wide_With_States/Week{WW}Year{YYYY}.parquet` — 39,342,609 rows in 170 weekly files, 68 columns; % null measured on `Week40Year2026.parquet` (405,196 rows). Key `Unit`, `Fecha` — 0 duplicates in the 2026 files (checked).

| column | type | % null (one week) |
|---|---|---:|
| `Fecha` | timestamp[us, tz=UTC] | 0.0 |
| `Unit` | large_string | 0.0 |
| `Estado` | large_string | 0.0 |
| `EstadoMaquina` | large_string | 0.0 |
| `EstadoCarga` | large_string | 0.0 |
| `GPSLat` | double | 6.6 |
| `GPSLon` | double | 6.6 |
| `GPSElevation` | double | 6.6 |
| `GroundSpeed` | double | 0.0 |
| `AlertGatePassed` | bool | 0.0 |
| `OperationSessionId` | large_string | 2.1 |
| `PreparationElapsedMin` | double | 2.1 |
| `TriggeredRuleCount` | int64 | 0.0 |
| `iso_year` | int64 | 0.0 |
| `iso_week` | int64 | 0.0 |
| `coolant_pressure_psi` | double | 1.0 |
| `coolant_temp_c` | double | 0.0 |
| `fan_speed_rpm` | double | 32.5 |
| `engine_speed_rpm` | double | 0.0 |
| `engine_load_pct` | double | 0.0 |
| `crankcase_pressure_inh2o` | double | 0.1 |
| `ecu_temp_c` | double | 2.0 |
| `power_hp` | double | 0.0 |
| `egt_01_c` | double | 8.3 |
| `egt_02_c` | double | 8.2 |
| `egt_03_c` | double | 8.5 |
| `egt_04_c` | double | 8.2 |
| `egt_05_c` | double | 8.2 |
| `egt_06_c` | double | 8.2 |
| `egt_07_c` | double | 8.2 |
| `egt_08_c` | double | 8.2 |
| `egt_09_c` | double | 8.2 |
| `egt_10_c` | double | 8.5 |
| `egt_11_c` | double | 8.2 |
| `egt_12_c` | double | 8.2 |
| `egt_13_c` | double | 8.2 |
| `egt_14_c` | double | 8.2 |
| `egt_15_c` | double | 8.2 |
| `egt_16_c` | double | 8.2 |
| `egt_avg_c` | double | 0.0 |
| `egt_lb_c` | double | 4.1 |
| `egt_rb_c` | double | 4.1 |
| `compressor_intake_temp_c` | double | 32.5 |
| `imp_lb_psi` | double | 0.0 |
| `imp_rb_psi` | double | 4.1 |
| `imt_lbf_c` | double | 0.0 |
| `imt_lbr_c` | double | 0.0 |
| `imt_rbf_c` | double | 0.1 |
| `imt_rbr_c` | double | 0.0 |
| `turbo_speed_rpm` | double | 0.1 |
| `oil_filter_dp_psi` | double | 8.2 |
| `oil_filter_dp_mcrs_psi` | double | 0.0 |
| `oil_priming_state` | large_string | 0.0 |
| `oil_temp_c` | double | 0.0 |
| `fuel_pump_intake_pressure_psi` | double | 15.4 |
| `oil_diff_pressure_psi` | double | 0.0 |
| `oil_level_pct` | double | 63.4 |
| `pre_filter_oil_pressure_psi` | double | 4.1 |
| `rifle_oil_pressure_psi` | double | 0.1 |
| `post_engine_pressure_psi` | double | 24.3 |
| `sample_count` | int64 | 0.0 |
| `coverage_ratio` | double | 0.0 |
| `null_ratio` | double | 0.0 |
| `pressure_zero_suspect` | bool | 0.0 |
| `source_key` | large_string | 0.0 |
| `source_etag` | large_string | 0.0 |
| `source_version` | large_string | 0.0 |
| `payload_sha256` | large_string | 0.0 |

**Sample row**: `Fecha`=2026-10-01 18:30:00+00:00, `Unit`=CA-65, `Estado`=HABILITADO, `EstadoMaquina`=Transicion, `EstadoCarga`=ND, `GPSLat`=-26.52494, `GPSLon`=-70.30634, `GPSElevation`=885.0, `GroundSpeed`=0.0, `AlertGatePassed`=True, `OperationSessionId`=OP-486e19bebbc344bc, `PreparationElapsedMin`=152.0, `TriggeredRuleCount`=0, `iso_year`=2026, `iso_week`=40, `coolant_pressure_psi`=18.153883333333333, `coolant_temp_c`=81.0, `fan_speed_rpm`=96.5, `engine_speed_rpm`=808.8541666666666, `engine_load_pct`=16.666666666666668, `crankcase_pressure_inh2o`=0.82075, `ecu_temp_c`=75.46356481481482, `power_hp`=89.68666666666667, `egt_01_c`=136.96875, `egt_02_c`=133.61979166666666, `egt_03_c`=154.66145833333334, `egt_04_c`=127.03645833333333, `egt_05_c`=132.89583333333334, `egt_06_c`=152.22916666666666, `egt_07_c`=158.58854166666666, `egt_08_c`=157.55208333333334, `egt_09_c`=154.3125, `egt_10_c`=150.53645833333334, `egt_11_c`=148.875, `egt_12_c`=153.72916666666666, `egt_13_c`=138.71354166666666, `egt_14_c`=136.36458333333334, `egt_15_c`=148.125, `egt_16_c`=144.96354166666666, `egt_avg_c`=0.0, `egt_lb_c`=148.16145833333334, `egt_rb_c`=146.96875, `compressor_intake_temp_c`=43.90886666666666, `imp_lb_psi`=0.4351416666666667, `imp_rb_psi`=0.5242583333333334, `imt_lbf_c`=49.0, `imt_lbr_c`=48.25, `imt_rbf_c`=48.583333333333336, `imt_rbr_c`=49.0, `turbo_speed_rpm`=12017.666666666666, `oil_filter_dp_psi`=0.8460666666666666, `oil_filter_dp_mcrs_psi`=0.8460534699166667, `oil_priming_state`=3.0, `oil_temp_c`=89.

#### legacy minute silver `Telemetry_Wide_With_States` — cda

`telemetry/silver/cda/Telemetry_Wide_With_States/Week{WW}Year{YYYY}.parquet` — 22,728,419 rows in 316 weekly files, 41 columns; % null measured on `Week20Year2026.parquet` (79,206 rows). Key `Unit`, `Fecha` — 0 duplicates in the 2026 files (checked).

| column | type | % null (one week) |
|---|---|---:|
| `Fecha` | timestamp[ns] | 0.0 |
| `Unit` | string | 0.0 |
| `Estado` | string | 0.0 |
| `EstadoMaquina` | string | 0.0 |
| `EstadoCarga` | string | 0.5 |
| `GPSLat` | double | 0.7 |
| `GPSLon` | double | 0.7 |
| `GPSElevation` | double | 0.2 |
| `AmbAirTemp` | double | 49.6 |
| `AtmosPres` | double | 0.4 |
| `BoostPres` | double | 0.0 |
| `CompInPres1` | double | 100.0 |
| `CompInPres2` | double | 100.0 |
| `LckupSlip` | double | 0.3 |
| `ThrottlPos` | double | 0.2 |
| `TrboInPres` | double | 21.5 |
| `TrboOutPres` | double | 21.4 |
| `TrnSlip` | double | 0.3 |
| `TrnGear` | double | 0.3 |
| `GearSelect` | double | 0.3 |
| `AirFltr` | double | 39.5 |
| `CnkcasePres` | double | 2.3 |
| `DiffLubePres` | double | 22.8 |
| `DiffTemp` | double | 1.9 |
| `EngCoolTemp` | double | 2.0 |
| `EngOilFltr` | double | 100.0 |
| `EngOilPres` | double | 2.1 |
| `EngSpd` | double | 0.0 |
| `GroundSpd` | double | 0.1 |
| `LtExhTemp` | double | 1.9 |
| `LtFBrkTemp` | double | 2.0 |
| `LtRBrkTemp` | double | 2.1 |
| `Payload` | double | 0.5 |
| `RAftrclrTemp` | double | 23.0 |
| `RtExhTemp` | double | 1.9 |
| `RtFBrkTemp` | double | 2.0 |
| `RtLtExhTemp` | double | 39.8 |
| `RtRBrkTemp` | double | 1.9 |
| `StrgOilTemp` | double | 1.9 |
| `TCOutTemp` | double | 2.1 |
| `TrnLubeTemp` | double | 3.1 |

**Sample row**: `Fecha`=2026-05-16 00:30:00, `Unit`=T_15, `Estado`=Ralenti, `EstadoMaquina`=Ralenti Alto, `EstadoCarga`=Cargado, `GPSLat`=-30.25373728521939, `GPSLon`=-71.0976712457065, `GPSElevation`=1032.0563698508522, `AtmosPres`=90.0, `BoostPres`=14.285714285714286, `LckupSlip`=1.475000023841858, `ThrottlPos`=58.400001525878906, `TrboInPres`=89.35, `TrboOutPres`=104.28571428571429, `TrnSlip`=0.7250000238418579, `TrnGear`=148.0, `GearSelect`=132.0, `AirFltr`=1.6416666666666668, `CnkcasePres`=0.05307881946267165, `DiffLubePres`=49.05836109645072, `DiffTemp`=90.64285714285714, `EngCoolTemp`=92.25, `EngOilPres`=426.147112376047, `EngSpd`=1747.2666666666667, `GroundSpd`=20.416666666666668, `LtExhTemp`=366.86918070965106, `LtFBrkTemp`=92.94583333333333, `LtRBrkTemp`=95.90793650793651, `Payload`=152.1999969482422, `RAftrclrTemp`=69.56212121212121, `RtExhTemp`=386.141417061702, `RtFBrkTemp`=92.79924242424242, `RtLtExhTemp`=20.187896825396827, `RtRBrkTemp`=96.59722222222223, `StrgOilTemp`=77.625, `TCOutTemp`=93.83990384615385, `TrnLubeTemp`=97.24805068226121

#### legacy `alerts_detail_wide_with_gps.csv` — capstone

`telemetry/golden/capstone/alerts_detail_wide_with_gps.csv` — about 382,119 data lines, 122 columns (same layout as the weekly `telemetry.parquet`): base columns `AlertID`, `Alert_Index`, `Alert_TimeStart`, `TimeStart`, `Unit`, `Trigger`, `State`, `SubState`, `GPSLat`, `GPSLon`, `GPSElevation`; per signal `{signal}_Value`, `{signal}_Upper_Limit`, `{signal}_Lower_Limit`. First data row: `AlertID`=CAP-2cf928f81945dc5c7429, `Alert_TimeStart`=2026-04-22T01:16:00+00:00, `TimeStart`=2026-04-21T22:35:00+00:00, `Unit`=CA-44, `Trigger`=imp_lb_psi, `State`=Transicion, `GPSLat`=-26.57488, `GPSLon`=-70.31404, `GPSElevation`=919.0

#### legacy `alerts_detail_wide_with_gps.csv` — cda

`telemetry/golden/cda/alerts_detail_wide_with_gps.csv` — about 53,057 data lines, 54 columns (same layout as the weekly `telemetry.parquet`): base columns `AlertID`, `Alert_Index`, `Alert_TimeStart`, `Trigger`, `TimeStart`, `Unit`, `State`, `SubState`, `PayloadState`, `GPSLat`, `GPSLon`, `GPSElevation`; per signal `{signal}_Value`, `{signal}_Upper_Limit`, `{signal}_Lower_Limit`. First data row: `AlertID`=1, `Alert_Index`=50, `Alert_TimeStart`=2025-09-08 20:25:00, `Trigger`=EngOilPres, `TimeStart`=2025-09-08 15:12:00, `Unit`=T_11, `State`=Operacional, `SubState`=Operacional Bajo, `PayloadState`=Sin Carga, `GPSLat`=-30.24446819139564, `GPSLon`=-71.09420013427734, `GPSElevation`=879.2843742370605

#### oil silver — Capstone

`oil/silver/CAPSTONE.parquet` — 3,906 rows, 1 file(s), 94 columns.

| column | type | % null |
|---|---|---:|
| `client` | large_string | 0.0 |
| `sampleNumber` | large_string | 0.0 |
| `sampleDate` | timestamp[us] | 0.0 |
| `labDate` | timestamp[us] | 0.0 |
| `reportDate` | timestamp[us] | 0.0 |
| `site` | large_string | 0.0 |
| `unitId` | large_string | 0.0 |
| `machineName` | large_string | 0.0 |
| `machineModel` | large_string | 0.0 |
| `machineBrand` | large_string | 0.0 |
| `machineHours` | double | 2.5 |
| `machineSerialNumber` | null | 100.0 |
| `componentName` | large_string | 0.0 |
| `componentHours` | double | 53.0 |
| `componentSerialNumber` | large_string | 0.0 |
| `oilMeter` | double | 23.0 |
| `oilBrand` | large_string | 0.0 |
| `oilType` | large_string | 0.0 |
| `oilWeight` | null | 100.0 |
| `previousSampleNumber` | large_string | 1.3 |
| `previousSampleDate` | timestamp[us] | 1.3 |
| `daysSincePrevious` | int64 | 1.3 |
| `Hierro` | double | 0.0 |
| `Cromo` | double | 0.0 |
| `Aluminio` | double | 0.0 |
| `Cobre` | double | 0.0 |
| `Plomo` | double | 0.0 |
| `Níquel` | double | 0.0 |
| `Plata` | double | 0.0 |
| `Estaño` | double | 0.0 |
| `Titanio` | double | 0.0 |
| `Vanadio` | double | 0.0 |
| `Manganeso` | double | 0.4 |
| `Silicio` | double | 0.0 |
| `Potasio` | double | 1.0 |
| `Sodio` | double | 0.0 |
| `Zinc` | double | 0.0 |
| `Bario` | double | 0.0 |
| `Boro` | double | 0.0 |
| `Calcio` | double | 0.0 |
| `Molibdeno` | double | 0.0 |
| `Magnesio` | double | 0.0 |
| `Fósforo` | double | 0.0 |
| `Viscocidad` | double | 0.1 |
| `Índice PQ` | double | 0.0 |
| `Numero Total Basico` | double | 66.5 |
| `Conteo de partículas` | double | 0.0 |
| `Oxidación` | double | 66.5 |
| `Agua` | double | 41.2 |
| `Refrigerante` | double | 0.0 |
| `Combustible` | double | 41.2 |
| `Hollín` | double | 66.6 |
| `componentNameNormalized` | large_string | 0.0 |
| `oilHourRange` | large_string | 0.0 |
| `evolution_ratio_Hierro` | double | 23.1 |
| `evolution_ratio_Cromo` | double | 23.1 |
| `evolution_ratio_Aluminio` | double | 23.1 |
| `evolution_ratio_Cobre` | double | 23.1 |
| `evolution_ratio_Plomo` | double | 23.1 |
| `evolution_ratio_Níquel` | double | 23.1 |
| `evolution_ratio_Plata` | double | 23.1 |
| `evolution_ratio_Estaño` | double | 23.1 |
| `evolution_ratio_Titanio` | double | 23.1 |
| `evolution_ratio_Vanadio` | double | 23.1 |
| `evolution_ratio_Manganeso` | double | 23.4 |
| `evolution_ratio_Silicio` | double | 23.1 |
| `evolution_ratio_Potasio` | double | 23.9 |
| `evolution_ratio_Sodio` | double | 23.1 |
| `evolution_ratio_Zinc` | double | 23.1 |
| `evolution_ratio_Bario` | double | 23.1 |
| `evolution_ratio_Boro` | double | 23.1 |
| `evolution_ratio_Calcio` | double | 23.1 |
| `evolution_ratio_Molibdeno` | double | 23.1 |
| `evolution_ratio_Magnesio` | double | 23.1 |
| `evolution_ratio_Fósforo` | double | 23.1 |
| `evolution_ratio_Viscocidad` | double | 23.1 |
| `evolution_ratio_Índice PQ` | double | 23.1 |
| `evolution_ratio_Numero Total Basico` | double | 68.2 |
| `evolution_ratio_Conteo de partículas` | double | 23.1 |
| `evolution_ratio_Oxidación` | double | 68.2 |
| `evolution_ratio_Agua` | double | 61.3 |
| `evolution_ratio_Refrigerante` | double | 23.1 |
| `evolution_ratio_Combustible` | double | 61.4 |
| `evolution_ratio_Hollín` | double | 68.2 |
| `componentHours_raw` | double | 11.9 |
| `oilMeter_raw` | double | 20.6 |
| `componentHours_flag` | large_string | 0.0 |
| `es_reset` | bool | 0.0 |
| `componentHours_filled` | double | 44.2 |
| `ciclo_motor` | int64 | 0.0 |
| `oilMeter_flag` | large_string | 0.0 |
| `es_cambio_aceite` | bool | 0.0 |
| `oilMeter_filled` | double | 15.9 |
| `ciclo_aceite` | int64 | 0.0 |

**Key checked:** `sampleNumber` — 0 duplicate(s) of 3,906.

**Sample row** (non-null fields): `client`=CAPSTONE, `sampleNumber`=111425, `sampleDate`=2026-10-10 00:00:00, `labDate`=2026-10-11 00:00:00, `reportDate`=2026-10-11 00:00:00, `site`=MINA, `unitId`=CA-50, `machineName`=camion, `machineModel`=930-E, `machineBrand`=komatsu, `machineHours`=24279.0, `machineSerialNumber`=None, `componentName`=MOTOR DIESEL, `componentHours`=24279.0, `componentSerialNumber`=210, `oilMeter`=224.0, `oilBrand`=MOBIL DELVAC 1 5W-40, `oilType`=MOBIL DELVAC 1 5W-40, `oilWeight`=None, `previousSampleNumber`=110625, `previousSampleDate`=2026-09-27 00:00:00, `daysSincePrevious`=13, `Hierro`=4.7, `Cromo`=0.3, `Aluminio`=0.1, `Cobre`=0.3, `Plomo`=0.5, `Níquel`=0.1, `Plata`=0.1, `Estaño`=0.1, `Titanio`=0.1, `Vanadio`=0.1, `Manganeso`=0.4, `Silicio`=6.2, `Potasio`=1.6, `Sodio`=2.0, `Zinc`=1631.0, `Bario`=0.1, `Boro`=54.7, `Calcio`=2543.0, `Molibdeno`=0.1, `Magnesio`=372.1, `Fósforo`=1157.4, `Viscocidad`=14.02, `Índice PQ`=0.0, `Conteo de partículas`=0.0, `Agua`=0.0, `Refrigerante`=0.0, `Combustible`=0.0, `componentNameNormalized`=motor diesel, `oilHourRange`=LT_1000, `evolution_ratio_Hierro`=0.02098214285714286, `evolution_ratio_Cromo`=0.0013392857142857143, `evolution_ratio_Aluminio`=0.00044642857142857147, `evolution_ratio_Cobre`=0.0013392857142857143, `evolution_ratio_Plomo`=0.002232142857142857, `evolution_ratio_Níquel`=0.00044642857142857147, `evolution_ratio_Plata`=0.00044642857142857147, `evolution_ratio_Estaño`=0.00044642857142857147, `evolution_ratio_Titanio`=0.00044642857142857147, `evolution_ratio_Vanadio`=0.00044642857142857147, `evolution_ratio_Manganeso`=0.0017857142857142859, `evolution_ratio_Silicio`=0.02767857142857143, `evolution_ratio_Potasio`=0.0071428571428571435, `evolution_ratio_Sodio`=0.008928571428571428, `evolution_ratio_Zinc`=7.28125, `evolution_ratio_Bario`=0.00

#### oil `essays_elements.xlsx` (one sheet `Sheet`)

49 rows, 6 columns: `Element` (str), `ElementNameSpanish` (str), `ElementNameEnglish` (str), `ElementNameCoddi` (str), `GroupElement` (str), `UseForClassification` (int64); `Element` unique: True; `UseForClassification` values [0, 1]; `GroupElement` values {'Conteo': 25, 'Desgaste': 11, 'Aditivo': 7, 'Contaminante': 3, 'Fisico Quimico': 3}.

#### EMIN `sampling_frequency`

`auxiliar/golden/emin/sampling_frequency.parquet` — 293 rows, 1 file(s), 18 columns.

| column | type | % null |
|---|---|---:|
| `client` | large_string | 0.0 |
| `unitId` | large_string | 0.0 |
| `machineName` | large_string | 0.0 |
| `componentName` | large_string | 0.0 |
| `componentNameNormalized` | large_string | 0.0 |
| `lastSampleDate` | date32[day] | 0.0 |
| `nSamples` | int64 | 0.0 |
| `asOfDate` | date32[day] | 0.0 |
| `daysSince` | int64 | 0.0 |
| `hoursSince` | double | 0.0 |
| `hoursSource` | large_string | 0.0 |
| `hoursQuality` | large_string | 0.0 |
| `hourmeterAtSample` | double | 5.8 |
| `hourmeterNow` | double | 0.0 |
| `meterAsOfDate` | date32[day] | 0.0 |
| `avgDaysBetweenSamples` | double | 31.7 |
| `avgHoursBetweenSamples` | double | 35.8 |
| `processedAt` | timestamp[us, tz=UTC] | 0.0 |

**Sample row** (non-null fields): `client`=emin, `unitId`=CT_194, `machineName`=camion, `componentName`=cubo reductor trasero izquierdo, `componentNameNormalized`=cubo, `lastSampleDate`=2026-04-03, `nSamples`=1, `asOfDate`=2026-12-04, `daysSince`=245, `hoursSince`=1095.3399999999997, `hoursSource`=meter, `hoursQuality`=ok, `hourmeterAtSample`=2477.231111111111, `hourmeterNow`=3572.571111111111, `meterAsOfDate`=2026-11-27, `avgDaysBetweenSamples`=<NA>, `avgHoursBetweenSamples`=<NA>, `processedAt`=2026-12-04 22:31:24.180972+00:00

#### EMIN legacy `events_consolidated_s3.csv`

`telemetry/silver/emin/events_consolidated_s3.csv` — 46 rows, columns: `Serial Number` (str, 0% null), `Date/Time` (str, 0% null), `Offset Time(+/-)` (str, 0% null), `SMH` (float64, 0% null), `Event Name` (str, 0% null), `Event Type` (str, 0% null), `Event Severity` (int64, 0% null), `Event Failure Mode` (float64, 70% null), `Event Status` (str, 0% null), `Worst Value Unit` (float64, 100% null), `EventTypeID` (int64, 0% null), `SourceID` (int64, 0% null), `EID` (float64, 30% null), `Actual Worst Value` (int64, 0% null), `CID` (float64, 70% null), `FMI` (float64, 70% null), `MID` (int64, 0% null), `Occurence Count` (int64, 0% null), `VIMS Operator` (float64, 0% null), `Longitude` (str, 0% null), `Height` (str, 0% null), `Latitude` (str, 0% null), `FMI Description` (str, 70% null), `Duration` (float64, 0% null), `Event ID` (int64, 0% null), `Source` (str, 0% null), `Trigger Value` (str, 70% null), `Worst Value` (str, 70% null), `GPS Position` (str, 0% null), `First ACK Timestamp` (float64, 100% null), `ACK Count` (int64, 0% null).

#### `_staging/{run_id}/…`

Per-run copies of the files the pipeline is about to commit (`alerts/{client}/gold/{alerts,alert_evidence,ai_analyses,pre_alert_decisions}`, `ops/runs/pipeline={AI,ALERTS}`) with the same schemas as the gold datasets above, each with its `_manifest.json`. 52 run folders, 117 parquet files, 2.1 MB (2026-11-18 → 2026-12-04). They appear to duplicate rows that exist in gold, no consumer of them was identified, and they were not profiled further.


## 3. Answers to Q1–Q14

Rating key: **Yes / No / Partial** answer the question as asked; `NOT VERIFIED` means it could not be checked on this machine, with the reason. "Test" = test subset, "Prod" = production-incremental gold. All counts were computed from the files listed in Section 1.

### Q1 — Systems

**Distinct values and alert counts** (`alerts` table; `alert_group` and `position` as stored):

| Set | `component` | `component_display_es` | `position` | `alert_group` | Alerts |
|---|---|---|---|---|---:|
| CDA test (645 alerts, 10 units) | `BRAKES` | Frenos | `FL` 11 · `FR` 8 · `RL` 5 · `RR` 6 | `ALL` | 30 |
| | `DIFFERENTIAL` | Diferencial | `ALL` | `ALL` | 183 |
| | `ENGINE` | Motor | `ALL` | `ALL` | 167 |
| | `STEERING` | Dirección | `ALL` | `ALL` | 202 |
| | `TORQUE_CONVERTER` | Convertidor de torque | `ALL` | `ALL` | 19 |
| | `TRANSMISSION` | Transmisión | `ALL` | `ALL` | 44 |
| Capstone test (539 alerts, 45 units) | `ENGINE` | Motor | `ALL` | `ALL` | 539 |
| Capstone prod (24 alerts, 14 units) | `ENGINE` | Motor | `ALL` | `ALL` | 24 |
| EMIN test = EMIN prod (3 alerts, 3 units) | `ENGINE` | Motor | `ALL` | `ALL` | 1 |
| | `TRANSMISSION` | Transmisión | `ALL` | `ALL` | 2 |

- `alert_group` is `ALL` in 100% of the rows of all four sets, so it gives **no subsystem** (answer to the second question: **No**). `position` is `ALL` except for CDA brakes (`FL`, `FR`, `RL`, `RR`). Capstone has a single component in the whole V2 data (`ENGINE`).
- **Where the subsystem comes from.** The trigger pre-alert carries a `subsystem` column. `alerts.trigger_pre_alert_id` joins to `pre_alerts.pre_alert_id` for 100% of the telemetry alerts of the CDA and Capstone test subsets. Result:
  - Capstone test: `subsystem` non-null for 539 of 539 (`COOLING` 137, `ECU` 123, `LUBRICATION` 123, `INTAKE` 79, `CYLINDERS` 68, `EXHAUST` 6, `TURBO` 3).
  - CDA test: non-null for 167 of 645 = 25.9% (`LUBRICATION` 86, `EXHAUST` 43, `COOLING` 25, `INTAKE` 13); the 478 alerts of other components have no subsystem. The same holds for the catalog: `signal_daily.subsystem` is non-null only for CDA `ENGINE` signals (50% null overall).
  - EMIN: no subsystem in V2 alerts. `events.subsystem` is 97.4% null and, when set, is raw free text (154 distinct values, e.g. `Transmisión`, `frenos`, `Sistema combustible`).
  - The subsystem of an alert can equally be read from `signal_daily.subsystem` using the trigger signal (`alerts.subjects[0]`).
- **Names the dashboard uses today** (legacy `file.parquet`, loaded by `src/data/loaders.py::_normalize_alerts_frame`): `sistema`, `subsistema`, `componente`. Real values:

| Client | `sistema` (alerts) | `subsistema` | `componente` |
|---|---|---|---|
| Capstone (6,366 alerts) | `motor` 6,366 (lowercase) | 11 values: `admission` 2,959 · `egt` 1,395 · `oil` 514 · `coolant` 448 · `oil_filter` 357 · `crankcase` 344 · `control` 234 · `rifle` 52 · … | 19 values, e.g. `engine_banks` 1,276 · `admission_lbf` 1,204 · `lubrication` 973 · `turbo_banks` 640 · `cooling` 448 |
| CDA (152) | `Motor` 108 · `Frenos` 22 · `Tren de Fuerza` 19 · `Direccion` 3 (no accent) | 12 values, e.g. `Refrigeracion` 70 · `Aire` 31 · `Transmision` 13 · `Freno Delantero Izquierdo` 10 | 6 values: `MOTOR` 108 · `TRANSMISION` 16 · `MANDO FINAL TRASERO IZQUIERDO` 12 · `MANDO FINAL TRASERO DERECHO` 10 · `DIFERENCIAL TRASERO` 4 · `CONVERTIDOR` 2 |
| EMIN (782) | 8 values: `Sistema de Motor` 381 · `Tren de Fuerza` 151 · `Sistema de Frenado` 105 · `Equipo` 48 · `Sistema Electrónico y Comunicaciones` 47 · `Implemento / Herramienta de Trabajo` 25 · `Sistema Hidráulico` 20 · `Estación del Operador - Cabina` 5 | 25 values, e.g. `Postratamiento` 150 · `Control de Frenos` 102 · `Sistema de entrada y salida de Aire` 68 | 117 values, e.g. `Nivel Aceite Motor` 59 · `Freno` 53 · `Neumáticos` 41 |

- **Do V2 fields reproduce them? Partial.** `component_display_es` is close to `sistema` for CDA and Capstone (`Motor`, `Frenos`, `Dirección`) but the vocabulary is not the same: legacy groups transmission, differential and converter under `Tren de Fuerza` while V2 keeps them separate (`Transmisión`, `Diferencial`, `Convertidor de torque`); `Dirección` vs `Direccion`; `Motor` vs `motor`. V2 `subsystem` is an English code (`COOLING`, `ECU`, …) while legacy `subsistema` is Spanish or lowercase English free text (`egt`, `Refrigeracion`). V2 has no field with the granularity of the legacy `componente`. For EMIN, the eight legacy system names cannot be derived from V2: the three V2 alerts yield only `Motor` and `Transmisión`, and in `events` `component` is `OTHER` for 99.7% of rows and `domain` is `UNMAPPED` for 99.2%.

### Q2 — Trigger

- **Telemetry alerts (CDA, Capstone): Yes.** The trigger signal is `alerts.subjects[0]` (id) and `alerts.subject_labels[0]` (Spanish label), e.g. `StrgOilTemp` / `Temperatura del aceite de dirección`. It equals `pre_alerts.subject_ids[0]` of the trigger pre-alert in 100% of the 1,123 signal-triggered alerts (644 CDA + 479 Capstone) and equals `keys.signal_ids[0]` of the `TELEMETRY_SIGNAL_WINDOW` evidence row with `role` = `TRIGGER` in 100% of them. `alerts.title` repeats it (`CA-58 · Motor · Temperatura del múltiple de admisión delantera izquierda`).
  - Alerts with more than one subject: CDA 3, Capstone 100, EMIN 3.
  - Event-cluster alerts (`trigger_detection_type` = `EVENT_CLUSTER`: CDA 1, Capstone 60) have no `TELEMETRY_SIGNAL_WINDOW` trigger row; their trigger evidence is `TELEMETRY_EVENT` rows (`keys.event_id`).
- **EMIN: Yes, as events.** `alerts.subjects` holds event ids and `alerts.subject_labels` the Spanish event labels (e.g. `Arranque Excessivo do Motor`, `Válvula de control de combustible: Corriente bajo lo normal`); the alert is a cluster (`detection_types` = `EVENT_CLUSTER`, summary "3 eventos externos en 72 h en motor: …"). The `TELEMETRY_EVENT` / `TRIGGER` evidence rows carry `keys.event_id` and a snapshot `{event_type_id, severity}`; `alerts.title` carries the first event label (`EXC-043 · Motor · Arranque Excessivo do Motor`). All 3 alerts have 3 trigger events (severity `MEDIUM`).
- **Oil alerts (Capstone production only):**
  - *Anomaly type*: **Yes.** For an oil alert `alerts.subjects[0]` is the sample number (e.g. `111555`) and `alerts.subject_labels[0]` = the trigger pre-alert's `finding` = the evidence snapshot `anomaly_type` = `classified.anomalyType`, equal in 21 of 21 oil-triggered alerts. Values seen: `Contaminación Lubricante`, `Desgaste de Componentes`, `Contaminación - Desgaste`.
  - *Oil compartment*: **Partial.** It is not a column of `alerts`. `alerts.component` is the mapped result (`ENGINE` for all Capstone alerts); Capstone has a single compartment in the whole oil dataset (`componentName` = `MOTOR DIESEL`). The raw compartment (`componentName`, `componentNameNormalized`) is reachable only through `alert_evidence.keys.sample_number` → `classified.sampleNumber`. The compartment map that produced `ENGINE` is not on disk. For CDA (10 compartment names) and EMIN (23) there are no oil alerts in the test data, so the mapping is `NOT VERIFIED` (no data).

### Q3 — Limits

**How many per signal: three in the replay/test data, two in the production rule.**

| Source | Levels (columns) | Direction | State-dependent | Where stored |
|---|---|---|---|---|
| Replay/test V2 limits | 3: `marginal_limit`, `condemning_limit`, `critical_limit` (ordered marginal < condemning < critical for ABOVE, descending for BELOW, true in 100% of rows) | `direction` = `ABOVE` or `BELOW`; a signal–state has up to two rows, one per direction (CDA: 210 ABOVE rows, 28 BELOW; Capstone: 1,488 ABOVE, 288 BELOW) | **Yes**: key = `model_group` × `signal_id` × `operating_state` × `direction` × `limits_version` (0 duplicates). CDA states `IDLE`, `OPERATIONAL`; Capstone states `POTENCIA`, `RALENTI`, `TRANSICION` | `_prueba_modelo_v2/telemetry/{client}/gold/limits/limits_version=YYYYMMDD/limits.parquet` + `_ACTIVE` pointer (CDA `20260701`, Capstone `20261101`) + `_manifest.json` |
| Production rule limits (rule `T_LIMIT_SCORE` 1.1.0) | 2: `warn_limit`, `crit_limit` | `direction` = `HIGH` or `LOW` | Yes (`operating_state` column) | `telemetry/golden/{capstone,cda}/limits/limits_version=…/limits.parquet` (Capstone 37 rows `20261101`, CDA 34 rows); thresholds for the score in `telemetry/golden/{client}/score_thresholds/` |
| EMIN | none | — | — | no limits table; events only |

- Versions: CDA 7 (`20260101` … `20260701`), Capstone 8 (`20260101` … `20260401`, `20260801` … `20261101`; none for May–July). Capstone has two `model_group`s (`CAPSTONE_CA`, 36 units; `CAPSTONE_CA_80_93`, 14 units), 35 signals; CDA one (`CDA_FLEET`), 16 signals.
- The limits are statistical: `limit_source` = `STATISTICAL` in 100% of rows; `method` = `P98/P99/P99.8` for ABOVE rows and `P2/P1/P0.2` for BELOW rows (marginal = 98th/2nd percentile, condemning = 99th/1st, critical = 99.8th/0.2nd, in the order the string lists them).
- The limit applied is repeated where the dashboard would need it: every `signal_daily` row carries `marginal/condemning/critical_{above,below}` (100% equal to the limits table of its `limits_version`), and each replay pre-alert's `metrics` JSON carries the three limits. **The evidence `snapshot` of a trigger window does not carry limits** (only `{n_critical, peak_value}` in test data; `{n_crit, peak_value}` in production).
- Minute states without limits: Capstone `ALTA_EN_VACIO` and `RETARDO`; CDA `UNKNOWN`.
- Limits change between versions (e.g. Capstone `imp_lb_psi`, `POTENCIA`, `marginal_limit` 37.4 in `20260101`, 41.6–42.1 later), so the dashboard must use the `limits_version` of the alert's day, not `_ACTIVE`.

### Q4 — Rules (`score` and `threshold`)

The meaning depends on the rule family (`pre_alerts.rule_id`). `alerts` has no `rule_id` column; the rule of an alert is the `rule_id` of its trigger pre-alert.

| Rule | Where | `score` | `threshold` | Window |
|---|---|---|---|---|
| `T_LIMIT_FRACTION_HOUR` (rule version 2.0.0; CDA 7,844 rows, Capstone 23,348) | Replay pre-alerts | Fraction of the evaluated minutes that were at the trigger level: `score` = `metrics.{trigger}_fraction` = `n_{trigger}/n_evaluated` (100% of 8,170 CDA and 24,732 Capstone rows) | The per-level minimum fraction: `metrics.thresholds[trigger]`. Hour rule: marginal 0.5, condemning 0.7, critical 0.5. `score` ≥ `threshold` in 100% of rows (a pre-alert exists only when it is reached). | `metrics.window_kind` = `ROLLING`, `window_minutes` = 60 |
| `T_LIMIT_FRACTION_DAY` (CDA 326, Capstone 1,384) | Replay pre-alerts | Same definition over the local day | 0.3 for each level | `window_kind` = `LOCAL_DAY` |
| `T_EVENT_CLUSTER` (CDA 22, Capstone 236) | Replay pre-alerts | Cluster-based (not analysed in detail) | — | — |
| `T_LIMIT_SCORE` (rule version 1.1.0; 13 production rows, `score` ≥ `threshold` in all) | Production pre-alerts (`alerts/silver/…`) | Points: 3 × `n_crit` + `n_warn` in the window (e.g. 12 critical and 12 warning minutes → 48) | `threshold_medium` or `threshold_high` (from `score_thresholds`; e.g. a `HIGH` pre-alert with score 68 against threshold 60) | `window_minutes`: 240 for Capstone, 60 for CDA |
| `O_ABNORMAL_SAMPLE` (version 0.3.0) | Backtest oil pre-alerts | `classification_score` of the sample | null | not time-windowed |

- Severity of replay pre-alerts follows the trigger level: `LOW` = `MARGINAL`, `MEDIUM` = `CONDEMNING`, `HIGH` = `CRITICAL` (100%). **Alerts only carry `MEDIUM` and `HIGH`** (`LOW` pre-alerts are not promoted); Capstone production has only `MEDIUM` (24 of 24).
- `n_marginal`, `n_condemning`, `n_critical` are cumulative (`n_marginal` ≥ `n_condemning` ≥ `n_critical` in 100% of `signal_daily` rows).
- **Rolling hour or local day?** Four consistent indicators, none of them in `alerts` itself:
  1. `rule_id` of the trigger pre-alert (`…_HOUR` vs `…_DAY`);
  2. `metrics.window_kind` (`ROLLING` vs `LOCAL_DAY`) and `metrics.window_minutes`;
  3. the evidence window: `alert_evidence.time_end − time_start` of the `TELEMETRY_SIGNAL_WINDOW` trigger row is 59 min for an hour rule and 1,439 min for a day rule (60-minute windows: 630 CDA + 453 Capstone; day windows 1,440 minutes: 14 CDA + 25 Capstone; one 1,500-minute window, a 25-hour local day);
  4. the wording of `pre_alerts.summary` ("en 60 min seguidos" vs "el día YYYY-MM-DD").
- The same `contract_version` (0.3.1) is stamped on rows from both rule families, so the stamp cannot tell them apart.

### Q5 — Alert window (minute data)

- **Minute signals: Yes for CDA and Capstone, No for EMIN.** Path `_prueba_modelo_v2/telemetry/{cda,capstone}/silver/signals_minute/iso_year=YYYY/iso_week=WW/part-0.parquet` (one row group per file). All 644 CDA and 479 Capstone signal trigger windows have their ISO-week file (100%), and every window has at least one non-null minute of the trigger signal. Rows found per expected minute: 0.95 (CDA) and 0.78 (Capstone), so some minutes are missing.
- **Other signals, GPS, elevation, load, RPM, state: Yes.** The table is wide, one row per `unit_id` × `ts` (UTC minute), with all signals of the unit at that minute: CDA `EngSpd`, `Payload`, `GroundSpd`, `ThrottlPos`, `EngCoolTemp`, …; Capstone `engine_speed_rpm`, `engine_load_pct`, `power_hp`, `GroundSpeed`, `egt_*`, …; plus `gps_lat`, `gps_lon`, `gps_elevation_m`, `operating_state`, `state_group`, `is_evaluable`, `samples_in_minute`. State vocabularies: CDA `OPERATIONAL` / `IDLE` / `UNKNOWN` (88.2% evaluable); Capstone `TRANSICION` / `POTENCIA` / `RALENTI` / `ALTA_EN_VACIO` (81.9% evaluable).
- **How to read one unit and window.** The evidence row says where to look: `dataset` = `telemetry/silver/signals_minute`, `partitions` = `["iso_year=2026/iso_week=46"]`, `keys` = `{"unit_id": "CA-89", "signal_ids": ["ecu_temp_c"]}`, `time_start`/`time_end`. Then filter the week file:

  ```python
  import pyarrow.dataset as ds, pyarrow.compute as pc, pandas as pd
  f = ".../signals_minute/iso_year=2026/iso_week=46/part-0.parquet"
  flt = (pc.field("unit_id") == "CA-89") & (pc.field("ts") >= t0 - pd.Timedelta(minutes=90)) & (pc.field("ts") <= t1 + pd.Timedelta(minutes=10))
  tbl = ds.dataset(f).to_table(columns=["unit_id", "ts", "ecu_temp_c", "operating_state", "gps_lat", "gps_lon"], filter=flt)
  ```
- **Size and speed** (measured, local disk): one unit plus a 100-minute window takes 16 ms for CDA (6.7 MB week file) and 42 ms for Capstone (a 21.7 MB week file with 151,098 rows), 6 ms when only 6 columns are projected. One unit-day is about 1,034 rows and 0.44 MB in memory. Week files are 5.6–12.5 MB for CDA (median 11.5) and 1.0–45.4 MB for Capstone (median 38.1); the whole replay minute tree is 333 MB (CDA) and 1,055 MB (Capstone).
- The alert tables do not contain minute data; they only point to it (`TELEMETRY_SIGNAL_WINDOW` evidence). The legacy alerts instead embed a wide per-alert extract (`alerts/golden/{client}/{week}/telemetry.parquet`, one row per minute of the alert window with `State`, `SubState`, GPS and `{signal}_Value/_Upper_Limit/_Lower_Limit`).
- **Legacy minute silver** (`telemetry/silver/{capstone,cda}/Telemetry_Wide_With_States/`) also has `Estado`, `EstadoMaquina`, `EstadoCarga` and GPS: Capstone 39.3 M rows to 2026-11-30 (54 units in 2026), CDA 22.7 M rows to 2026-07-18. It covers Capstone May–August 2026, which the replay minute tree does not.

### Q6 — History

| Series | CDA | Capstone | EMIN |
|---|---|---|---|
| Minute signals (replay) | 2025-W52 → 2026-W29 (30 weeks), ts 2025-12-22 → 2026-07-18 | 2025-W52 → 2026-W47 (34 weeks), ts 2025-12-22 → 2026-11-22; **no weeks 2026-W20 → W33** (2026-05-09 → 2026-08-16) | none |
| `signal_daily` (daily % out of limit: `n_marginal`/`n_evaluated`, `marginal_rate`) | 2026-01-05 → 2026-07-18, 195 days, no gap | 2026-01-05 → 2026-11-22 with **a gap 2026-05-04 → 2026-08-30** | none |
| `component_status` | 2026-01-05 → 2026-07-19 | 2026-01-05 → 2026-11-22, same gap | 2026-11-12 → 2026-11-18 only (7 days; `evidence_basis` = `EVENTS`) |
| `events` | 2025-12-31 → 2026-07-18 | 2025-12-29 → 2026-11-22; gap 2026-05-04 → 2026-08-23 and 2026-10-27 | 2026-05-17 → 2026-11-18 (28 weeks, 376,001 events, 179 units) |
| Pre-alerts | 2025-12-31 → 2026-07-16 (8,192; 6 small gaps) | 2025-12-29 → 2026-11-23 (24,968; January gaps, May–Aug gap, 10-27/28) | 5 rows, 2026-11-14 → 2026-11-17 |
| `signal_health_daily`, `group_health_daily`, `unit_status_daily` | 2026-04-20 → 2026-07-19 | 2026-08-31 → 2026-11-22 | none |

- **12-week support for the alerts of the test subsets** (share of alerts whose 12 weeks before the alert have the series):

| Client | Alerts | `signal_daily` of the trigger signal in all 12 weeks | ≥ 8 of 12 weeks | 0 weeks | `component_status` all 12 weeks | ≥ 8 weeks |
|---|---:|---:|---:|---:|---:|---:|
| CDA | 645 | 32.7% | 47.6% | 2.9% | 32.9% | 47.8% |
| Capstone | 539 | 18.9% | 45.5% | 15.4% | 44.3% | 78.8% |

  433 CDA and 300 Capstone alerts lack a full 12-week history. Most of this is a replay artifact (history starts 2026-01-05 and the alerts begin 2025-12-29/31) plus the Capstone gap. **EMIN: Partial** (events yes; no daily % out of limit; `component_status` only 7 days).
- **Answer: Partial.** Daily % out of limit, pre-alerts, `component_status` and events exist and are queryable by unit and date for CDA and Capstone, but not over a continuous 12-week range for most alerts.

### Q7 — EMIN

| Item | Available? | Evidence |
|---|---|---|
| Trigger event(s) | **Yes** | 3 `TELEMETRY_EVENT` / `TRIGGER` rows per alert (9 rows), snapshot `{event_type_id, severity}`; all 9 trigger event ids found in `telemetry/emin/gold/events` (e.g. `EXC-043`: `Arranque Excessivo do Motor`, `Válvula de control de combustible: Corriente bajo lo normal`; `BULL-035`: `Temperatura alta del aceite de convertidor de par`; `BULL-042`: `Uso incorrecto del freno de servicio mientras la máquina está atascada`). |
| Severity | **Yes, 4 levels** | `events.severity` is `INFO` 111,747 · `LOW` 71,997 · `MEDIUM` 191,772 · `HIGH` 485 (376,001 events). The V2 alerts only have `MEDIUM`. The mockups' three levels do not match the data. |
| Related events | **Yes** | By `unit_id` and time in `events`: 4, 2 and 5 events in the 24 hours before the three alerts. Caveat: `domain` is `UNMAPPED` for 99.2% of events, `component` is `OTHER` for 99.7%, `is_health_relevant` is true for 2,865 events only, and `review_status`/`subsystem`/`fault_type` are 97% null. |
| Operating-state periods | **No** | No state dataset; `events.operating_state_at_peak` and `signal_id`/`peak_value`/limits columns are 100% null. The only counters are `auxiliar/golden/emin/hourmeter_daily.parquet` (48,515 rows, to 2026-11-30) and `sampling_frequency.parquet`. |
| Component status | Yes (3 of 3) | `component_status` row for each alert, `status` = `WARNING`, event-based, 7 days only. |

26 EMIN events (5 units) use VIN-like unit ids instead of `EXC-xxx`/`BULL-xxx`.


### Q8 — Oil

- **How an alert links to its samples: Yes.** Oil alerts have `alert_evidence` rows with `ref_type` = `OIL_SAMPLE`, `role` = `TRIGGER` and `keys` = `{"sample_number": "111555"}`. `sample_number` joins to `oil/golden/{client}/classified.parquet.sampleNumber` (unique in all three clients). All 21 oil-triggered alerts matched; `alerts.unit_id` = `classified.unitId`, `alerts.subject_labels[0]` = `classified.anomalyType` and the snapshot `report_status` = `classified.report_status` in 21 of 21. The evidence `dataset` string is `oil/gold/classified`, which is **not** the real folder name (`oil/golden/{client}/classified.parquet`): the pointer cannot be resolved literally.
- **The component link is Partial.** `alerts.component` is `ENGINE` (mapped); the raw compartment is `classified.componentName` (`MOTOR DIESEL` for the whole Capstone dataset; CDA has 10 compartment names, EMIN 23). The map from compartment to `component` is not on disk (Section 1.6).
- **`labDate` filled: Yes.** 0% null in all three clients (Capstone 3,906 rows, CDA 5,528, EMIN 1,604); `reportDate` is also 0% null. Lag after `sampleDate`, in days: **Capstone** `labDate` median 0 (equal to `sampleDate` in 71.1% of rows), `reportDate` median 1 (90th percentile 3, maximum 53); **CDA** `labDate` and `reportDate` are equal in 100% of rows, median 9 (90th percentile 14); **EMIN** `labDate` median 15 (90th percentile 25), `reportDate` median 19 (90th percentile 29). For Capstone, `labDate` therefore says little about when a result became available; `reportDate` is the better indicator.
- **`report_status` values** (`classified`): `Normal`, `Alerta`, `Anormal` only.

| Client | Rows | Units | `Normal` | `Alerta` | `Anormal` | Compartments (`componentName`) | Unit-id style |
|---|---:|---:|---:|---:|---:|---:|---|
| Capstone | 3,906 | 50 | 2,903 | 779 | 224 | 1 (`MOTOR DIESEL`) | `CA-nn` |
| CDA | 5,528 | 11 | 3,553 | 1,531 | 444 | 10 | `T_nn` |
| EMIN | 1,604 | 50 | 1,089 | 217 | 298 | 23 | `BULL_027` (underscore) |

  All 21 oil-triggered Capstone alerts are `Alerta` (none `Anormal`). Of the 36 Capstone samples with `labDate` ≥ 2026-10-13 and status not `Normal` (all `Alerta`), 21 triggered an alert; why the other 15 did not is `NOT VERIFIED` (the rules and cooldown policy are not on disk).
- **Timing of oil alerts** (21 alerts, Capstone production): `alert_date` and the local date of `first_observed_at` equal `classified.sampleDate` in 100%, and the trigger evidence `time_start` is the sample date. `raised_at` falls on the local day of `reportDate` in 21 of 21 (0 days after `labDate` in 14, 1 day after in 7). In other words **`alert_date` is the sampling date, while the alert is raised when the report is released**; for oil alerts `raised_at`'s local date differs from `alert_date` (only 41.7% of the 24 Capstone production alerts have `raised_at` local date = `alert_date`).
- **Essays and limits.** `classified` has 107 columns for Capstone, 94 for CDA and 96 for EMIN: sample/lab metadata (`sampleNumber`, `sampleDate`, `labDate`, `reportDate`, `unitId`, `componentName`, `componentNameNormalized`, `oilMeter`, `oilHourRange`, …), one numeric column per essay named in Spanish (`Hierro`, `Cromo`, `Aluminio`, `Cobre`, `Plomo`, `Níquel`, `Silicio`, `Potasio`, `Sodio`, `Zinc`, `Agua`, `Combustible`, `Hollín`, …), `evolution_ratio_{essay}`, and the classification columns `essays_broken`, `desgaste_essays_broken`, `severity_score`, `classification_score`, `report_status`, `breached_essays`, `limit_source`, `anomalyType`, `ai_recommendation`, `ai_generated_at`. `oil/essays_elements.xlsx` (49 rows, one sheet) lists `Element`, `ElementNameSpanish`, `ElementNameEnglish`, `ElementNameCoddi`, `GroupElement`, `UseForClassification`. The limits are in `oil/golden/{client}/stewart_limits_four.parquet`: `client, machine, component, essay, oilHourRange, GroupElement, min_value, LIC, LIM, LSM, LSC, sample_count, calculation_date` — four limits per essay, per machine type × component × oil-hour range. The expansion of the four names is not documented on disk; by position they are lower-critical, lower-marginal, upper-marginal and upper-critical (`LIC`/`LIM` are null for 90% of Capstone rows and 77% of CDA/EMIN rows, `LSM`/`LSC` null for 0%).

| Client | Limit rows | Machine types | Components | Essays | Groups (`GroupElement`) | `oilHourRange` | `calculation_date` |
|---|---:|---|---:|---:|---|---|---|
| Capstone | 20 | `camion` | 1 (`motor diesel`) | 20 | `Desgaste` 11, `Conteo` 4, `Contaminante` 3, `Fisico Quimico` 2 | `UNKNOWN` | 2026-11-23 |
| CDA | 310 | `camion` | 8 | 25 | `Aditivo` 110, `Desgaste` 90, `Contaminante` 56, `Fisico Quimico` 48, `Conteo` 6 | `LT_1000`, `GE_1000`, `UNKNOWN` | 2026-10-27 |
| EMIN | 716 | `bulldozer`, `pala`, `excavadora`, `camion` | 13 | 24 | `Aditivo` 291, `Desgaste` 187, `Contaminante` 134, `Fisico Quimico` 64, `Conteo` 40 | `LT_1000`, `GE_1000`, `UNKNOWN` | 2026-11-23 |

  The oil evidence already stores the limit that was applied: `snapshot.top_essays[]` = `{essay, value, limit, threshold, points, group, direction, use_for_classification}` (`threshold` = `Marginal` in the examples; the contract names this field `level`). Capstone essays with limits: `Agua`, `Aluminio`, `Cobre`, `Combustible`, `Cromo`, `Estaño`, `Hierro`, `Hollín`, `Manganeso`, `Numero Total Basico`, `Níquel`, `Oxidación`, `Plata`, `Plomo`, `Potasio`, `Silicio`, `Sodio`, `Titanio`, `Vanadio`, `Viscocidad`.
- **Last known sample at `raised_at`** is not stored in the alert. It can be computed from `classified` (latest row of the unit with `labDate` ≤ `raised_at`); for the 24 Capstone production alerts a sample exists in all 24 (last status `Alerta` 21, `Normal` 3).
- Oil pre-alerts (`rule_id` `O_ABNORMAL_SAMPLE`) have `available_at` filled (lag after `observed_at`: 0 days for Capstone, 14–24 days for CDA); for telemetry pre-alerts `available_at` is 100% null.

### Q9 — AI text

**Status counts** (`ai_analyses.status`):

| Set | Rows | `OK` | `FAILED` | `model` | `prompt_version` | Language |
|---|---:|---:|---:|---|---|---|
| CDA test | 645 | 645 | 0 | `DETERMINISTIC_TEMPLATE` | `1.0.0-cda-generic.1` | `es` |
| Capstone test | 539 | 539 | 0 | `gpt-6-luna` | `1.4.4-replay-concise.2` 260 · `…concise.1` 208 · `1.4.4` 51 · `…punctuation.1` 20 | `es` |
| EMIN test (= EMIN prod alerts) | 3 | 3 | 0 | `gpt-6-luna` | `1.4.3` | `es` |
| Capstone prod | 44 (24 alerts) | 34 | 10 | `gpt-6-luna` | `1.3.0` … `1.4.3` (6 versions) | `es` |
| EMIN prod | 21 (3 alerts) | 15 | 6 | `gpt-6-luna` | `1.2.0` … `1.4.3` (7 versions) | `es` |

- `FAILED` rows have `text` null and an `error` such as `attempts=3; HTTP_400,HTTP_400,HTTP_400` (7 `HTTP_400` rows across Capstone/EMIN), `…INVALID_RECOMMENDED_CHECKS…`, `…INVALID_MODEL_OUTPUT…`, `…INVALID_OBSERVATION…`, `…INVALID_LIMITATIONS…`.
- **Oil samples already have their own text.** `classified.ai_recommendation` (written by the existing oil pipeline, not by V2) is filled for 99.1% of non-`Normal` Capstone samples, 100% of CDA and 95.1% of EMIN, with two labelled parts, e.g. (Capstone, sample 114538, unit `CA-84`, `Alerta`, `Desgaste de Componentes`): `Diagnóstico: Desgaste leve en componentes (Fe 21,6 ppm) que indica posible desgaste en cojinetes o engranajes.` / `Acción: Monitorear la tendencia de hierro en próximas muestras. Realizar un seguimiento cada 125 horas y considerar un análisis más exhaustivo si los niveles aumentan.` The file is regenerated by the oil pipeline (`ai_generated_at` 2026-12-04 05:00 UTC for Capstone, 14:00 UTC for EMIN, 2026-10-27 for CDA).
- **More than one analysis per alert in production**: Capstone prod 4 alerts have 6 analyses each (the other 20 have one), EMIN prod 3 alerts have 7 each. There is no "current" flag: the latest `generated_at` is the only way to choose. The latest analysis per alert is `OK` for 23 of 24 Capstone alerts (1 alert has only `FAILED` analyses) and 3 of 3 EMIN alerts.
- **How template texts are identified: Yes.** `model` = `DETERMINISTIC_TEMPLATE`, `prompt_version` containing `generic` (`1.0.0-cda-generic.1`), `tokens_in` and `tokens_out` null (they are filled for LLM rows: median 4,175 in / 926 out for Capstone test), and all 645 texts identical (one distinct text of 146 characters). The CDA manifest also says `message_type` = `GENERIC_TEMPLATE_NO_AI`.

**One full real `text` per client** (exact content of `ai_analyses.text`; the selected row is the latest analysis of the alert):

**CDA test** — `alert_id` `al_2f4c152ab0b3039e46bb`, unit `T_15`, `alert_type` `TELEMETRY`, `severity` `MEDIUM`; analysis `status` `OK`, `model` `DETERMINISTIC_TEMPLATE`, `prompt_version` `1.0.0-cda-generic.1`, `generated_at` 2026-12-01 19:05:56+00:00

```text
Se registró una alerta de telemetría. Revisa la evidencia y el contexto del equipo para validar la condición y determinar si requiere seguimiento.
```

**Capstone test** — `alert_id` `al_fee9d397001dbc0d07fe`, unit `CA-58`, `alert_type` `TELEMETRY`, `severity` `MEDIUM`; analysis `status` `OK`, `model` `gpt-6-luna`, `prompt_version` `1.4.4-replay-punctuation.1`, `generated_at` 2026-12-01 19:09:30.789453+00:00

```text
Alerta: CA-58 · Motor · Temperatura del múltiple de admisión delantera izquierda
Fuente: Telemetría | Activo: CA-58 | Componente: Motor
Severidad: Media | Prioridad: P3
Análisis: La alerta registra una superación sostenida del límite condenatorio para la temperatura del múltiple de admisión delantera izquierda, y el patrón indicado es repetido. La evidencia permite describir la condición y su contexto registrado, pero no establecer su causa; se mantiene la severidad media y la prioridad P3 consignadas.
Hechos observados y evidencia:
- El registro disparador informa que el valor estuvo sobre el límite condenatorio durante los 52 de 52 minutos evaluados de un intervalo de 60 minutos seguidos, con un valor máximo registrado de 56.00000000000001. (evidencia: Temperatura del múltiple de admisión delantera izquierda sobre su límite condenatorio 52 de 52 min evaluados (100 %) en 60 min seguidos.)
- Los resúmenes diarios generales consignan 13 minutos condenatorios el 5 de enero y 2 el 6 de enero; estos datos describen antecedentes en esas fechas, pero no detallan por sí solos la secuencia de alertas. (evidencia: Resumen diario de imt_lbf_c el 2026-01-05 (ALL); Resumen diario de imt_lbf_c el 2026-01-06 (ALL))
- El resumen del componente Motor del 16 de enero lo clasifica como anormal y enumera la señal de temperatura del múltiple de admisión delantera izquierda entre varios factores asociados al estado registrado. (evidencia: Estado del componente Motor el 2026-01-16: ABNORMAL)
Contexto de decisión: Comportamiento repetido: 2 días con alertas en los últimos 7. Corroboración entre técnicas no aplica a esta alerta.
Comprobaciones recomendadas:
- Verificar el registro de detalle por minuto correspondiente al intervalo disparador, incluidos sus tiempos, continuidad y datos evaluados, para contrastar el resumen de 52 minutos con la secuencia registrada.
- Revisar la configuración de límites y los criterios aplicados a la señal durante el intervalo, junto con el estado operativo asociado, para confirmar el contexto de comparación del límite condenatorio.
- Contrastar el historial de alertas de los días indicados con la cronología de los eventos y del estado del componente, para precisar la recurrencia y la posible coincidencia temporal sin asumir una relación causal.
Limitaciones:
- La evidencia del disparador ofrece un resumen agregado, pero no incluye los valores minuto a minuto ni las marcas de tiempo detalladas del intervalo evaluado.
- Los resúmenes diarios corresponden a distintos estados operativos y no proporcionan por sí solos una reconstrucción completa de las condiciones durante cada periodo señalado como,.
El análisis usa únicamente la evidencia citada; no confirma causa raíz ni sustituye la revisión técnica.
Acción: Revisar la condición y validar la evidencia disponible.
```

**EMIN test** — `alert_id` `al_6933e596d3c00728adfd`, unit `EXC-043`, `alert_type` `TELEMETRY`, `severity` `MEDIUM`; analysis `status` `OK`, `model` `gpt-6-luna`, `prompt_version` `1.4.3`, `generated_at` 2026-11-19 00:24:16.571691+00:00

```text
Alerta: EXC-043 · Motor · Arranque Excessivo do Motor
Fuente: Eventos y estados externos EMIN | Activo: EXC-043 | Componente: Motor
Severidad: Media | Prioridad: P3
Análisis: La alerta registra eventos externos asociados al motor y un estado del componente en advertencia; esto señala condiciones reportadas que requieren contextualización, pero no confirma por sí solo una falla. Se conserva la severidad media y la prioridad P3 indicadas en la alerta.
Hechos observados y evidencia:
- Se registran tres eventos externos del motor en un período de 72 horas, incluidos eventos descritos como arranque excesivo del motor y corriente de la válvula de control de combustible por debajo de lo normal. (evidencia: 3 eventos externos en 72 h en motor: Arranque Excessivo do Motor, Válvula de control de combustible: Corriente bajo lo normal.)
- El estado registrado para el componente motor es de advertencia. (evidencia: Estado del componente Motor: WARNING)
Contexto de decisión: Corroboración entre técnicas no aplica a esta alerta.
Comprobaciones recomendadas:
- Verificar los registros originales de los eventos externos para confirmar sus marcas de tiempo, descripciones individuales y correspondencia con el motor, ya que la alerta resume varios eventos dentro del mismo período.
- Consultar el registro que sustenta el estado de advertencia y su contexto asociado para entender cómo se relaciona con los eventos externos señalados.
- Revisar la documentación de los eventos y de sus criterios de registro para interpretar los términos arranque excesivo y corriente por debajo de lo normal sin asumir mediciones o umbrales que no aparecen en la alerta.
Limitaciones:
- La información disponible describe eventos y estados externos, pero no incluye sus registros detallados, marcas de tiempo individuales ni criterios de generación.
- La corroboración entre técnicas no aplica a esta alerta, y los datos proporcionados no permiten confirmar una causa raíz.
El análisis usa únicamente la evidencia citada; no confirma causa raíz ni sustituye la revisión técnica.
Acción: Revisar la condición y validar la evidencia disponible.
```

**Capstone prod** — `alert_id` `al_893cabcab2fb1947eaa9`, unit `CA-85`, `alert_type` `OIL`, `severity` `MEDIUM`; analysis `status` `OK`, `model` `gpt-6-luna`, `prompt_version` `1.4.3`, `generated_at` 2026-11-30 13:52:45.258581+00:00

```text
Alerta: CA-85 · Motor · Desgaste de Componentes
Fuente: Análisis de aceite | Activo: CA-85 | Componente: Motor
Severidad: Media | Prioridad: P2
Análisis: La alerta registra un análisis de una muestra de aceite clasificado como desgaste de componentes, con varios resultados por encima de los límites consignados en el informe. Esto describe la condición reportada en esa muestra, pero no permite determinar por sí solo su origen ni confirmar una causa raíz.
Hechos observados y evidencia:
- El informe de la muestra de aceite 114455 está marcado como alerta y clasifica la anomalía como desgaste de componentes. (evidencia: Muestra de aceite 114455: Desgaste de Componentes)
- En el informe, los valores de aluminio, cobre y plomo superan los límites consignados para esos elementos. (evidencia: Muestra de aceite 114455: Desgaste de Componentes)
- El valor de potasio también supera el límite consignado, y el informe lo clasifica como marginal dentro del grupo de contaminantes. (evidencia: Muestra de aceite 114455: Desgaste de Componentes)
Contexto de decisión: Comportamiento repetido: 3 días con alertas en los últimos 7. Corroboración: no hubo datos de Telemetría en la ventana.
Comprobaciones recomendadas:
- Verificar el informe completo y los registros asociados a la muestra para confirmar su identificación, fecha y contexto de toma, ya que esos datos no aparecen en la evidencia disponible.
- Consultar los registros de telemetría correspondientes a la ventana de corroboración para establecer si existe información adicional, dado que el contexto de la alerta indica que no hubo datos en esa ventana.
- Revisar el historial de alertas del activo durante los siete días indicados para confirmar el patrón repetido registrado y los días a los que corresponde.
Limitaciones:
- La evidencia disponible se limita a los resultados resumidos de una muestra y no incluye el informe completo ni el contexto de toma.
- El contexto indica que no hubo datos de telemetría en la ventana de corroboración, por lo que no es posible contrastar el análisis de aceite con esos registros para ese periodo.
El análisis usa únicamente la evidencia citada; no confirma causa raíz ni sustituye la revisión técnica.
Acción: Revisar la condición y validar la evidencia disponible.
```


**Can the text be split into Diagnóstico, Causa probable and Acción recomendada? No.**

- Every `OK` text of the LLM prompts has exactly these headers, in this order: `Alerta:` · `Fuente:` · `Severidad:` (same line as `Prioridad:`) · `Análisis:` · `Hechos observados y evidencia:` · `Contexto de decisión:` · `Comprobaciones recomendadas:` · `Limitaciones:` · `Acción:`. Present in 539 of 539 Capstone test texts, 3 of 3 EMIN texts, and in 30 of 34 `OK` Capstone production texts (all 34 have `Fuente:` and `Acción:`).
- The legacy labels are absent: `DIAGNÓSTICO` appears (as a word) in 3 Capstone test texts and `CAUSA PROBABLE` / `ACCIÓN RECOMENDADA` in none.
- The closest mapping is `Análisis` ≈ diagnosis and `Comprobaciones recomendadas` (bullet list of checks) ≈ recommended actions. There is **no probable-cause field**: the texts explicitly say the evidence "no permite determinar por sí solo su origen ni confirmar una causa raíz" (oil text) and "no confirma causa raíz" (closing line of the three LLM texts above). The `Acción:` line is the constant sentence `Revisar la condición y validar la evidencia disponible.` in every text.
- **Verification question: No.** `?` appears in 0 of the 1,187 test texts (1 of the production texts). The verification content is the imperative bullets under `Comprobaciones recomendadas` (they start with "Verificar …", "Consultar …", "Revisar …").
- The CDA text is a generic template without any section.
- Quality observations in the real texts above: a float printed without rounding (`56.00000000000001`) and a truncated fragment (`…señalado como,.`) in the Capstone text; a trailing disclaimer line (`El análisis usa únicamente la evidencia citada; no confirma causa raíz ni sustituye la revisión técnica.`) closes each of the three LLM texts reproduced above (not checked across all texts).

### Q10 — Evidence

**Rows by `ref_type` × `role`:**

| `ref_type` | `role` | CDA test | Capstone test | EMIN test | Capstone prod |
|---|---|---:|---:|---:|---:|
| `COMPONENT_STATUS` | `CONTEXT` | 627 | 514 | 3 | 0 |
| `TELEMETRY_EVENT` | `CONTEXT` | 12,000 | 62,575 | 0 | 0 |
| `TELEMETRY_EVENT` | `SUPPORT` | 5 | 43 | 0 | 0 |
| `TELEMETRY_EVENT` | `TRIGGER` | 5 | 697 | 9 | 0 |
| `TELEMETRY_SIGNAL_DAILY` | `CONTEXT` | 152,707 | 312,792 | 0 | 0 |
| `TELEMETRY_SIGNAL_WINDOW` | `SUPPORT` | 242 | 131 | 0 | 0 |
| `TELEMETRY_SIGNAL_WINDOW` | `TRIGGER` | 644 | 479 | 0 | 3 |
| `TELEMETRY_SIGNAL_WINDOW` | `CORROBORATION` | 0 | 0 | 0 | 1 |
| `OIL_SAMPLE` | `TRIGGER` | 0 | 0 | 0 | 21 |
| **Total** | | **166,230** | **377,231** | **12** | **25** |

Evidence rows per alert: CDA min 2 / median 202 / max 3,014; Capstone test min 4 / median 253 / max 12,817. `is_revised` is `False` in every row, yet the CDA manifest reports `source_evidence_coverage` `REVISED: 10` (meaning `NOT VERIFIED`, definition not on disk).

**Share of alerts with each kind of evidence:**

| Evidence | CDA test (645) | Capstone test (539) | EMIN test (3) | Capstone prod (24) |
|---|---:|---:|---:|---:|
| Trigger evidence (`role` = `TRIGGER`) | 100% | 100% | 100% | 100% |
| Oil evidence (`OIL_SAMPLE`) | 0% | 0% | 0% | 87.5% (21 of 24) |
| `COMPONENT_STATUS` evidence | 97.2% | 95.4% | 100% | 0% |

The three Capstone production alerts without `OIL_SAMPLE` are the 3 `TELEMETRY` alerts; their trigger evidence is a signal window. The one `MULTI_TECHNIQUE` alert (`al_c052255a08bfd0095c8a`, CA-89) is oil-triggered with `corroboration_status` = `CORROBORATED` and one `CORROBORATION` telemetry window.

**One real `snapshot` per `ref_type`** (`keys` and `snapshot` are JSON strings in the table; the example evidence rows are copied as stored):

```text
OIL_SAMPLE role=TRIGGER [Capstone prod] evidence_id=evd_912b1450042db735101e dataset=oil/gold/classified partitions=[] time_start=2026-10-13 03:00:00+00:00 time_end=2026-10-13 03:00:00+00:00 ref_type=OIL_SAMPLE
    keys={"sample_number": "111555"}
    snapshot={"anomaly_type": "Contaminación Lubricante", "report_status": "Alerta", "top_essays": [{"direction": "upper", "essay": "Aluminio", "group": "Desgaste", "limit": 2.5, "points": 1, "threshold": "Marginal", "use_for_classification": 1, "value": 2.7}, {"direction": "upper", "essay": "Silicio", "group": "Contaminante", "limit": 11.0, "points": 2, "threshold": "Marginal", "use_for_classification": 1, "value": 11.1}]}
```

```text
TELEMETRY_SIGNAL_WINDOW role=CORROBORATION [Capstone prod] evidence_id=evd_e198d61ad094d5844d5f dataset=telemetry/silver/signals_minute partitions=['iso_year=2026/iso_week=46'] time_start=2026-11-12 04:00:00+00:00 time_end=2026-11-12 07:59:00+00:00 ref_type=TELEMETRY_SIGNAL_WINDOW
    keys={"signal_ids": ["ecu_temp_c"], "unit_id": "CA-89"}
    snapshot={"n_crit": 28, "peak_value": 80.84897222222223}
```

```text
COMPONENT_STATUS role=CONTEXT [CDA test] evidence_id=evd_8a71548db57d48e2df1f dataset=telemetry/gold/component_status partitions=['month=2026-01'] time_start=2026-01-11 03:00:00+00:00 time_end=2026-01-12 03:00:00+00:00 ref_type=COMPONENT_STATUS
    keys={"component": "STEERING", "date": "2026-01-11", "position": "ALL", "unit_id": "T_15"}
    snapshot={"coverage_ratio": 1.0, "data_last_seen_at": "2026-01-12T02:59:00+00:00", "evidence_basis": "SIGNALS", "n_events_7d": 0, "n_events_7d_medium_plus": 0, "n_signals_evaluated": 1, "n_signals_mapped": 1, "status": "ABNORMAL", "status_reason": "HIGH_PRE_ALERT", "top_drivers": [{"id": "StrgOilTemp", "label": "Temperatura del aceite de dirección", "metric": "SIGNAL_LIMIT_SCORE", "severity": "HIGH", "type": "SIGNAL", "value": 1.0}, {"id": "StrgOilTemp", "label": "Temperatura del aceite de dirección", "metric": "SIGNAL_LIMIT_SCORE", "severity": "HIGH", "type": "SIGNAL", "value": 0.9333}, {"id": "StrgOilTemp", "label": "Temperatura del aceite de dirección", "metric": "SIGNAL_LIMIT_SCORE", "severity": "HIGH", "type": "SIGNAL", "value": 0.5}, {"id": "StrgOilTemp", "label": "Temperatura del aceite de dirección", "metric": "SIGNAL_LIMIT_SCORE", "severity": "HIGH", "type": "SIGNAL", "value": 0.5}, {"id": "StrgOilTemp", "label": "Temperatura del aceite de dirección", "metric": "SIGNAL_LIMIT_SCORE", "severity": "MEDIUM", "type": "SIGNAL", "value": 1.0}]}
```

```text
TELEMETRY_EVENT role=CONTEXT [CDA test] evidence_id=evd_998b5537a343c793f4cf dataset=telemetry/gold/events partitions=['month=2025-12'] time_start=2026-01-01 00:00:00+00:00 time_end=2026-01-01 02:33:00+00:00 ref_type=TELEMETRY_EVENT
    keys={"event_id": "ev_7e33b62dc5056bd6e681"}
    snapshot={"event_type_id": "SIG:StrgOilTemp:ABOVE", "severity": "MEDIUM"}
```

```text
TELEMETRY_SIGNAL_DAILY role=CONTEXT [CDA test] evidence_id=evd_00e2fe46982729859052 dataset=telemetry/gold/signal_daily partitions=['month=2026-01'] time_start=2026-01-07 03:00:00+00:00 time_end=2026-01-08 03:00:00+00:00 ref_type=TELEMETRY_SIGNAL_DAILY
    keys={"date": "2026-01-07", "operating_state": "UNKNOWN", "signal_ids": ["StrgOilTemp"], "unit_id": "T_15"}
    snapshot={"condemning_above": null, "condemning_below": null, "critical_above": null, "critical_below": null, "is_flatlined": false, "limits_version": "20260101", "marginal_above": null, "marginal_below": null, "marginal_rate": null, "max": 59.5, "mean": 58.08333333333333, "min": 56.666666666666664, "n_condemning": 0, "n_critical": 0, "n_evaluated": 0, "n_marginal": 0, "n_minutes": 6, "n_valid": 2, "operating_state": "UNKNOWN", "p50": 58.08333333333333, "p95": 59.358333333333334, "valid_ratio": 0.3333333333333333}
```

```text
TELEMETRY_SIGNAL_WINDOW role=TRIGGER [CDA test] evidence_id=evd_85d43c96620580fd26b5 dataset=telemetry/silver/signals_minute partitions=['iso_year=2026/iso_week=01'] time_start=2025-12-31 23:30:00+00:00 time_end=2026-01-01 00:29:00+00:00
    keys={"signal_ids": ["StrgOilTemp"], "unit_id": "T_15"}
    snapshot={"n_critical": 2, "peak_value": 82.58333333333333}
```

```text
TELEMETRY_SIGNAL_WINDOW role=SUPPORT [Capstone test] evidence_id=evd_ca1dd7a0098844d08993 dataset=telemetry/silver/signals_minute partitions=['iso_year=2026/iso_week=01'] time_start=2025-12-29 03:11:00+00:00 time_end=2025-12-29 04:10:00+00:00
    keys={"signal_ids": ["egt_05_c"], "unit_id": "CA-53"}
    snapshot={"n_critical": 11, "peak_value": 555.5625}
```

```text
TELEMETRY_EVENT role=TRIGGER [EMIN test] evidence_id=evd_bc7e90cd95180daf7750 dataset=telemetry/gold/events partitions=['month=2026-11'] time_start=2026-11-15 04:22:53+00:00 time_end=2026-11-15 04:22:53+00:00
    keys={"event_id": "ev_a1e8b0c080d72dfd6115"}
    snapshot={"event_type_id": "CAT:299-E60103", "severity": "MEDIUM"}
```

```text
COMPONENT_STATUS role=CONTEXT [EMIN test] evidence_id=evd_ad3dddbd64000c029586 dataset=telemetry/gold/component_status partitions=['month=2026-11'] time_start=2026-11-15 03:00:00+00:00 time_end=2026-11-16 03:00:00+00:00
    keys={"component": "TRANSMISSION", "date": "2026-11-15", "position": "ALL", "unit_id": "BULL-042"}
    snapshot={"coverage_ratio": null, "status": "WARNING", "status_reason": "MEDIUM_PRE_ALERT"}
```


### Q11 — Integrity

- **Alerts with an AI analysis: 100%** in every set (CDA 645 of 645, Capstone test 539 of 539, EMIN 3 of 3, Capstone prod 24 of 24). Counting only alerts whose *latest* analysis is `OK`: Capstone prod 23 of 24 = 95.8%; EMIN prod 3 of 3; the test subsets 100%.
- **Duplicate `alert_id`: none.** 0 duplicates inside each `alerts` table (645, 539, 3, 24 rows; ids are `al_` + 20 hex characters, 23 characters long). Across sets the same alerts repeat by design: EMIN test = EMIN production (3 identical ids), Capstone production contains the 3 alerts of `subsets/v2_246d824e3d15cfb9` and 1 alert of the Capstone backtest; no id appears in both a CDA and a Capstone set. `evidence_id` and `analysis_id` have 0 duplicates; `(alert_id, prompt_version)` has 0 duplicates in `ai_analyses`, but `alert_id` repeats (up to 7 times, Q9). No duplicates on (unit, component and position, `trigger_source`, `alert_date`, `severity`) either: the 118 CDA and 54 Capstone same-day pairs are escalations (`raise_reason` = `ESCALATION`).
- **`raise_reason`:** CDA test `REPEAT` 411 / `ESCALATION` 118 / `NEW` 116; Capstone test `REPEAT` 302 / `NEW` 183 / `ESCALATION` 54; EMIN `NEW` 3; Capstone prod `NEW` 17 / `REPEAT` 7. `NEW_SOURCE` does not appear in any set.
- **Time zones of every timestamp:**

| Dataset | Column(s) | Real type and zone |
|---|---|---|
| V2 `alerts` | `first_observed_at`, `last_observed_at`, `raised_at` | `timestamp[us, tz=UTC]` |
| V2 `alerts` | `alert_date` | `date32`; it is the **America/Santiago local day** of `first_observed_at` in 100% of rows of every set |
| V2 `alerts` | `raised_at` semantics | Telemetry: end of the local day (23:59:59.999999 local = 02:59:59 or 03:59:59 UTC the next day). Oil: the day the report was released (local date of `reportDate`). In Capstone production only 41.7% of rows have `raised_at` local date = `alert_date` |
| V2 `alert_evidence` | `time_start`, `time_end` | `timestamp[us, tz=UTC]` |
| V2 `ai_analyses` | `generated_at` | `timestamp[us, tz=UTC]` |
| V2 `pre_alerts` | `observed_start`, `observed_end`, `available_at` | `timestamp[us, tz=UTC]` |
| Replay telemetry | minute `ts`; `signal_daily.window_start/window_end`; `events.ts_start/ts_end/peak_ts`; `component_status.data_last_seen_at` | `timestamp[us, tz=UTC]`. `signal_daily.date` and `component_status.date` are `date32` local days; the daily window starts at 03:00 UTC (local midnight) in January |
| EMIN `events`, `component_status` | same columns | UTC |
| Legacy `file.parquet` | `Timestamp` | **String.** Capstone `2025-07-13T04:38:00+00:00` (UTC offset in the text); CDA `2025-01-02 15:22:00` and EMIN `2025-01-01 09:55:35` carry no zone: **NOT VERIFIED** (pipeline code not on disk) |
| Legacy `telemetry.parquet` | `TimeStart`, `Alert_TimeStart` | `large_string`, zone as in `Timestamp` |
| Legacy minute silver | `Fecha` | Capstone `timestamp[us, tz=UTC]`; CDA `timestamp[ns]` without zone |
| Oil `classified` | `sampleDate`, `labDate`, `reportDate`, `ai_generated_at` | `datetime64[us]` without zone |
| Ops ledger | `started_at`, `finished_at`, `as_of` | UTC |

### Q12 — Names

| Dataset | Capstone | CDA | EMIN |
|---|---|---|---|
| Legacy alerts `UnitId` | `CA-nn` (49 units) | `T_nn` (10 units) | `BULL-027`, `EXC-043`, … (hyphen; 49 units) |
| V2 `alerts.unit_id` | `CA-nn`, matches | `T_nn`, matches | `BULL-035`, `BULL-042`, `EXC-043`; `EXC-043` is **not** in the legacy alerts |
| Minute, `signal_daily`, `component_status` | match | match | not applicable (no minute data) |
| `events` | match | match | hyphen style; 130 `unit_id` values are not in the legacy alerts, among them VIN-like ids such as `93KXT60G0VE636151` (26 events, 5 units) |
| Oil `classified.unitId` | `CA-nn`, matches. `CA-40` exists in V2 and oil but has no legacy alert; 4 legacy units have no V2 test alert | `T_nn`, matches. `T_10` exists in oil and minute data but has no legacy alert | **`BULL_027` (underscore): 0 of 50 equal the legacy `UnitId`**; they match after replacing `_` by `-` |

- **Answer: No, not in all datasets.** Capstone and CDA match everywhere. EMIN does not: oil uses underscores, events carry VINs and non-legacy codes, and no alias table is on disk.
- **System names: No** (Q1). `component_display_es` is not the vocabulary of `sistema`; EMIN's eight system names have no V2 source.

### Q13 — Differences between the real data, the contracts and the handoff

Basis: the only contracts on disk are version **0.2.0** (`Proyectos/telemetry_pipeline/documentation/contracts/{alerts_contracts,telemetry_contracts,reference_contracts}.md`, commit `8ccc4c3`); the data is stamped 0.3.1 and its manifests cite a contracts commit that is not on disk. The handoff (`handoff_alertas_v2.md`, 2026-12-02) is not on disk, so its content is `NOT VERIFIED`, except for the three points the spec itself states (645/539/3 alerts, generic CDA template, three limits), which were checked and are in Section 1.7 and Q3.

Column level: `alerts` (36 columns), `alert_evidence` (17), `ai_analyses` (15), `pre_alert_decisions` (19), `pre_alerts` (33) and `component_status` (30) have the columns the 0.2.0 contract lists. The differences are:

| # | Item | Contract 0.2.0 (local copy) | Real data | Handoff |
|---|---|---|---|---|
| 1 | Contract version | 0.2.0 | Stamped 0.3.1 in all V2 manifests and rows (backtests 0.3.0), including production rule 1.1.0 and replay rule 2.0.0 | NOT VERIFIED |
| 2 | Limits | 2 per signal: `warn_limit`, `crit_limit`, `direction` `HIGH`/`LOW` | Replay: 3 (`marginal/condemning/critical_limit`, `direction` `ABOVE`/`BELOW`, `limit_source`, `method`, `n_units`, `training_start/end`); production rule and legacy golden limits: 2 | "3" (as stated by the spec) — confirmed for replay data |
| 3 | Rule | `SIGNAL_LIMIT_SCORE`, points from `warn`/`crit` | Replay: fraction rules `T_LIMIT_FRACTION_HOUR/_DAY` (+ `T_EVENT_CLUSTER`); production: `T_LIMIT_SCORE` points rule; `alerts.trigger_detection_type` still `SIGNAL_LIMIT_SCORE` | NOT VERIFIED |
| 4 | `events` columns | `warn_limit`, `crit_limit`, `n_warn_minutes`, `n_crit_minutes`, `points`, `max_window_score` | CDA/Capstone replay: `marginal_limit`, `condemning_limit`, `critical_limit`, `n_condemning_minutes`, `n_critical_minutes`, `fault_type`, without the 0.2.0 columns. EMIN events: the 0.2.0 columns (100% null) plus `fault_type` | NOT VERIFIED |
| 5 | `signal_daily` columns | `n_warn`, `n_crit`, `warn_rate`, `points`, … | `n_marginal`, `n_condemning`, `n_critical`, `marginal_rate`, `exceedance_ratio`, `{marginal,condemning,critical}_{above,below}` | NOT VERIFIED |
| 6 | `alert_group` | For Capstone, the subsystem of the trigger | `ALL` in 100% of rows, all clients | NOT VERIFIED |
| 7 | Trigger-window evidence `snapshot` | `{peak_value, peak_ts, warn_limit, crit_limit, n_crit, operating_state}` | Test: `{n_critical, peak_value}`; production: `{n_crit, peak_value}`. No `peak_ts`, no limits, no state | NOT VERIFIED |
| 8 | Oil `breached_essays` / `top_essays` | field `level` | field `threshold` (value `Marginal`) | NOT VERIFIED |
| 9 | AI analyses | One per alert and language; sections diagnosis / evidence / action | Up to 7 per alert in production, `FAILED` rows, nine different headers (Q9); CDA test is a template | NOT VERIFIED |
| 10 | Pre-alert location | `telemetry/{client}/gold/pre_alerts` | Not there. `alerts/silver/{client}/pre_alerts/source=…/month=…` (production) and `_prueba_modelo_v2/alerts/silver/…` (replay) | NOT VERIFIED |
| 11 | Evidence `dataset` pointer | Dataset name without root or client | `telemetry/silver/signals_minute`, `telemetry/gold/events`, `oil/gold/classified`: the real folders are `_prueba_modelo_v2/telemetry/{client}/…` and `oil/golden/{client}/classified.parquet`, so a pointer cannot be opened without a client-specific mapping | NOT VERIFIED |
| 12 | Manifest hash | not stated | `content_sha256` ≠ file SHA-256 (228 of 228); test subset manifests list file SHA-256 | NOT VERIFIED |
| 13 | Alert types | `TELEMETRY`, `OIL`, `MULTI_TECHNIQUE` | Test subsets: telemetry only. Capstone prod has all three | The spec describes all three |
| 14 | `raise_reason` | includes `NEW_SOURCE` (alert for a source that had none that day) | `NEW`, `REPEAT`, `ESCALATION` only | NOT VERIFIED |
| 15 | `severity` | pre-alert `LOW/MEDIUM/HIGH` | alerts only `MEDIUM`/`HIGH`; Capstone prod only `MEDIUM` | NOT VERIFIED |
| 16 | Reference data | `reference_contracts.md` 0.3.1 (not available per the spec) | No `reference/` folder; the 0.2.0 file exists | Spec: not available |

- **Does the legacy compatibility view (`alerts_contracts.md` §8) exist? No.** There is no file or folder with it in `data/`, and the legacy `file.parquet` still has `Trigger_type` values `Telemetria` and `Mixto` only (Capstone 5,992 / 374; CDA 119 / 33; EMIN 752 / 30), never `Aceite`, with `SourceType` = `Telemetry` in 100% of rows; its `FusionID` starts with `CAP-` (Capstone) or `F-` (CDA/EMIN), never `al_`.

### Q14 — Known issue: alert `CAP-6de3b7d2bf4bff3bce95` (CA-92, 2026-11-30)

**The alert as stored (legacy `alerts/golden/capstone/2026-11-30/file.parquet`):** `FusionID` `CAP-6de3b7d2bf4bff3bce95`, `TelemetryID` `CAP-70bb8674522bf9002ea4`, `Timestamp` `2026-11-30T12:10:00+00:00`, `UnitId` `CA-92`, `Trigger_type` `Mixto`, `Trigger_Var` `egt_lb_c`, `sistema` `motor`, `subsistema` `egt`, `componente` `engine_banks`, `TribologyID` `114456`.

**Finding 1 — the limit comes from the stored wide table, not from the chart.** The dashboard chart (`dashboard/components/alerts_charts.py`, lines about 1500–1610) draws `{feature}_Upper_Limit` straight from the alert's rows in `alerts/golden/capstone/2026-11-30/telemetry.parquet` (rows keyed `AlertID` = `FusionID`; 202 rows for this alert, 09:03–12:24 UTC, states `Transicion`, `Potencia`, `Ralentí`). In those rows `egt_lb_c_Upper_Limit` = **41.79738028 in every row**, while `egt_lb_c_Value` runs from 58.8 to 542.8 (median about 316). The peak of the alert window [−90, +10] minutes around `Alert_TimeStart` (12:10 UTC) is **536.1** (at 11:00 UTC), which is the 536 of the report; the whole 202-row window peaks at 542.8.

**Finding 2 — it is a data defect that spans the whole legacy table.** `telemetry.parquet` (382,119 rows over 27 weekly files) has the same row count as `telemetry/golden/capstone/alerts_detail_wide_with_gps.csv`, which is therefore its source. In that CSV `egt_lb_c_Upper_Limit` is non-null in 100,729 rows (462 of 1,651 alerts; 51 of them CA-92) and has **only two distinct values: 41.79738 (99,643 rows) and 36.85257 (1,086 rows)**; `egt_lb_c_Lower_Limit` is 100% null. 98.5% of the rows with a limit have `egt_lb_c_Value` above it. All other `egt_*_Upper_Limit` columns hold 620–728 °C.

**Finding 3 — neither value is a limit of `egt_lb_c`.** No limit of `egt_lb_c` equals 41.797 or 36.853 in the legacy golden limits (`warn_limit` 572.9 / `crit_limit` 582.3 for `egt_lb_c`) or in any of the eight V2 limit versions (`egt_lb_c` POTENCIA 551.7–590.4, TRANSICION 502–549). Both values are the size of **pressure** limits in psi, not exhaust temperatures in °C: limits within ±0.6 of 41.797 or 36.853 exist only for `imp_lb_psi`, `imp_rb_psi`, `coolant_pressure_psi`, `fuel_pump_intake_pressure_psi` and `pre_filter_oil_pressure_psi` (for example `imp_lb_psi`, POTENCIA, V2 `marginal_limit` 37.37 in `20260101` and 41.6–42.1 in later versions; legacy `warn_limit` 41.55). A pressure-sized limit stored under an exhaust-temperature column suggests that the limit of another signal is attached to `egt_lb_c` when the wide table is built. This is an inference from values only: which signal's limit was copied, and how, cannot be determined because the builder code is not on disk (`NOT VERIFIED`). No code in the sibling `Multi-Technical-Alerts` repository assigns `Upper_Limit` (searched).

**Finding 4 — the AI text.** The alert's `mensaje_ia` says "los valores peak y promedio no están disponibles en los datos entregados". That phrase (or "no disponible") appears in 132 of 6,366 legacy Capstone texts (103 of 5,992 `Telemetria`, 29 of 374 `Mixto`), so it is a recurring pattern, not a one-off. Telemetry rows are keyed by `FusionID`, not by `TelemetryID` (for `Mixto` alerts 0% of `TelemetryID` values and 74.6% of `FusionID` values are in `_telemetry_index.parquet`). Why the generator reported the peak as unavailable is `NOT VERIFIED` (the generator's input is not on disk).

**Does V2 have the same problem? No, on the evidence available.**
- V2 limits for `egt_lb_c` are plausible and state-specific (above), and `signal_daily` stores the limit applied (100% equal to the limits table).
- 163 V2 pre-alerts on `egt_lb_c` have a median peak of 538.8 and a median critical limit of 529; no ABOVE critical limit of `egt_lb_c` lies below the signal's median.
- The V2 trigger window evidence stores `peak_value`, so the "peak not available" situation does not occur for V2 evidence (for example the Capstone test text above states "un valor máximo registrado de 56.00000000000001").
- The V2 test data has no pre-alert for CA-92 `egt_lb_c` from 2026-11-29 (the replay ends 2026-11-23), so this specific alert cannot be reproduced in V2 (`NOT VERIFIED` for that alert).
- Caveat: 1,548 of the 24,732 Capstone replay pre-alerts have an ABOVE marginal limit below 50% of the peak value; they are concentrated in `oil_filter_dp_psi` (670), `oil_diff_pressure_psi` (500) and `crankcase_pressure_inh2o` (218), and only 3 are `egt_lb_c`. These look like state-conditioned limits applied to pressure-type signals and deserve a separate review (not analysed further).


## 4. What the dashboard will need: coverage by client

Ratings: **Available** = the need can be met today from data on disk without new pipeline work; **Partial** = it can be met only with a join, a computation, a workaround or for part of the alerts; **Missing** = the data does not exist. Ratings refer to the data as it is on 2026-12-04, including the temporary replay data, and say so when only replay data supports them.

### Summary

| Need | CDA | Capstone | EMIN |
|---|---|---|---|
| N1 One row per alert: unit, date, trigger, type, system, subsystem | Partial | Partial | Partial |
| N2 Trigger signal / event / anomaly type | Available | Available | Available |
| N3 Diagnosis, probable cause, recommended action | Missing | Partial | Partial |
| N4 Last oil sample at `raised_at`, availability date, oil history and limits | Partial | Partial | Partial |
| N5 Telemetry status of the component per alert | Available | Partial | Partial |
| N6 Signals vs limits, context, GPS (EMIN: events before the alert) | Available | Partial | Partial |
| N7 12-week view | Partial | Partial | Available (events per week) · Missing (pre-alerts per week) |

### N1 — One row per alert with unit, date, trigger, type, system and subsystem

| Client | Rating | Datasets and columns | What the pipeline would have to add |
|---|---|---|---|
| CDA | **Partial** | `alerts`: `unit_id`, `alert_date`, `trigger_source`, `alert_type`, `subjects`, `subject_labels`, `component`, `component_display_es`, `position`. Subsystem only through `trigger_pre_alert_id` → `pre_alerts.subsystem` (25.9% of alerts, engine only). | A `subsystem` column on `alerts` (and a decision for the non-engine components that have none); a naming map to the dashboard's `sistema`/`subsistema` vocabulary (Q1). |
| Capstone | **Partial** | Same columns. Telemetry alerts: subsystem 100% via the pre-alert join. Oil alerts: `component` = `ENGINE`; no subsystem; the trigger pre-alert is not available locally for 20 of 21 oil alerts. | `subsystem` (and the oil compartment) on `alerts`; OIL pre-alerts in the production silver path. |
| EMIN | **Partial** | `alerts`: unit, date, `component` (`ENGINE`/`TRANSMISSION`), `subjects` = event ids. No subsystem. | The eight legacy system names and the subsystem need an event-to-system mapping (99.7% of events are `component` = `OTHER`); unit-id alias table. |

### N2 — Trigger signal or event (telemetry) or anomaly type (oil)

| Client | Rating | Datasets and columns | What the pipeline would have to add |
|---|---|---|---|
| CDA | **Available** | `alerts.subjects[0]`, `subject_labels[0]`, `title`; `alert_evidence` (`TELEMETRY_SIGNAL_WINDOW`, `TRIGGER`, `keys.signal_ids`). 1 event-cluster alert has event evidence instead. | Nothing for telemetry alerts. |
| Capstone | **Available** | Same for telemetry. Oil: `subject_labels[0]` = anomaly type, `subjects[0]` = sample number, evidence `OIL_SAMPLE` with `keys.sample_number` and `snapshot.top_essays`. 60 test alerts are event clusters (evidence `TELEMETRY_EVENT`). | The oil compartment as a column; evidence `dataset` strings that resolve to real paths (Q13 #11). |
| EMIN | **Available** | `subjects` (event ids), `subject_labels` (event labels), evidence `TELEMETRY_EVENT` `TRIGGER` with `event_type_id`, `severity`. | Nothing for the 3 alerts; event labels are in Spanish and Portuguese-derived (`Arranque Excessivo do Motor`). |

### N3 — Diagnosis, probable cause and recommended action

| Client | Rating | Datasets and columns | What the pipeline would have to add |
|---|---|---|---|
| CDA | **Missing** | `ai_analyses.text` is one generic 146-character template in 645 of 645 rows. | Real analyses for CDA; separate fields for diagnosis, probable cause and action. |
| Capstone | **Partial** | `ai_analyses.text`: `Análisis` (≈ diagnosis) and `Comprobaciones recomendadas` (≈ actions); no cause; constant `Acción:` line. Production has `FAILED` rows and up to 6 analyses per alert (latest is `OK` for 23 of 24). For oil alerts, `oil/golden/capstone/classified.ai_recommendation` has `Diagnóstico:` and `Acción:` (99.1% filled for non-`Normal` samples). | Structured fields (diagnosis, probable cause, action, verification question) or an agreed mapping; a "current analysis" flag; retry or fallback for `FAILED`. |
| EMIN | **Partial** | Same structure (3 of 3 `OK` texts, 7 analyses per alert in production). Oil: `classified.ai_recommendation` 95.1% filled for non-`Normal` samples. | Same as Capstone. |

### N4 — Last oil sample known when each alert was raised, with the date it became available, plus oil history and limits

| Client | Rating | Datasets and columns | What the pipeline would have to add |
|---|---|---|---|
| CDA | **Partial** | No oil alerts in V2. `oil/golden/cda/classified.parquet` (5,528 rows, 11 units, `labDate` 100% filled, `reportDate`, `report_status`, essays) and `stewart_limits_four.parquet` (310 rows) hold history and limits; the last sample at `raised_at` is computable by unit and `labDate` ≤ `raised_at`. Last sample 2026-07-26. | Store the last known sample (number, `report_status`, available date) per alert, e.g. as `OIL_SAMPLE` `CONTEXT` evidence on telemetry alerts; oil alerts for CDA. |
| Capstone | **Partial** | Oil alerts exist (production): the trigger sample, `alert_date` = `sampleDate`, `raised_at` on the report day, snapshot with essays, values and limits. The "last sample" of the 24 production alerts is computable (all 24 have one: `Alerta` 21, `Normal` 3). `labDate` ≈ `sampleDate` for Capstone (median 0 days), so the release date is best taken from `reportDate`. | The same per-alert field; an explicit `available_at` on the alert (it exists only on OIL pre-alerts, which are not in production silver). |
| EMIN | **Partial** | `oil/golden/emin/classified.parquet` (1,604 rows, 50 units, `labDate` filled, median 15.7 days after sampling) and 716 limit rows. No oil alerts. Unit ids differ (`BULL_027` vs `BULL-027`). | Same, plus the unit alias table. |

### N5 — Telemetry status (normal or not) of the component for every alert

| Client | Rating | Datasets and columns | What the pipeline would have to add |
|---|---|---|---|
| CDA | **Available** (replay) | `component_status` (`status`, `status_reason`, `n_pre_alerts_*`, `top_drivers`); 97.2% of test alerts have a `COMPONENT_STATUS` evidence row. Values are `NORMAL`, `WARNING`, `ABNORMAL`, `INSUFFICIENT_DATA`; evidence rows exist for abnormal/warning days only, so a missing row must be shown as "Sin datos". | Move `component_status` out of `_prueba_modelo_v2`; production watermark for `component_status` is null. |
| Capstone | **Partial** | 95.4% of test alerts; none of the 24 production alerts has `COMPONENT_STATUS` evidence, and only 8 of 24 have a row in the replay table (replay ends 2026-11-22; gap May–Aug). Two of the three production telemetry alerts show `NORMAL` on their day because the production pre-alerts (rule 1.1.0) and `component_status` (rule 2.0.0) use different rules. | Same table in production path with the same rule version as the alerts; fill the May–August gap. |
| EMIN | **Partial** | `telemetry/emin/gold/component_status`: 2,114 rows, 193 units, 2026-11-12 → 2026-11-18, `evidence_basis` = `EVENTS`, `status` `WARNING` for the 3 alerts. | More history and refresh (the pipeline last ran 2026-11-19). |

### N6 — Signals around the alert against their limits, context indicators and GPS (EMIN: events before the alert)

| Client | Rating | Datasets and columns | What the pipeline would have to add |
|---|---|---|---|
| CDA | **Available** (replay) | `signals_minute` (signals, `gps_lat/lon`, `gps_elevation_m`, `EngSpd`, `GroundSpd`, `Payload`, `operating_state`), `limits` per signal and state, evidence `TELEMETRY_SIGNAL_WINDOW` (partition, unit, signal, time range). 16 ms per window. Minute coverage inside windows: 0.95. | Production location for the minute table and limits; the limit applied stored on the alert evidence (today only in `pre_alerts.metrics`). |
| Capstone | **Partial** | Same data (42 ms per window; `engine_load_pct`, `engine_speed_rpm`, `power_hp`, `GroundSpeed`); coverage inside windows 0.78; no minute data for 2026-05-09 → 2026-08-16 or after 2026-11-22 (alerts continue to 2026-11-30). Legacy minute silver covers those periods with `Estado`/`EstadoMaquina`. | Fill the gap and keep the minute table current for production alerts. |
| EMIN | **Partial** | No signals. Events before the alert are available (`events` by unit and time; 4, 2 and 5 events in the 24 h before the 3 alerts) with the caveats of Q7; no operating-state periods. | A classification of events (`domain`, `component`) so the "before the alert" list is meaningful; operating-state periods if wanted. |

### N7 — 12-week view: time out of limit and pre-alerts per week (EMIN: events per week by severity)

| Client | Rating | Datasets and columns | What the pipeline would have to add |
|---|---|---|---|
| CDA | **Partial** | `signal_daily` (`n_marginal`, `n_evaluated`, `marginal_rate`) and `pre_alerts` by week; history 2026-01-05 → 2026-07-18; 12 full weeks for 32.7% of the alerts (≥ 8 weeks 47.6%). | A longer history (the replay starts 2026-01-05); production refresh. |
| Capstone | **Partial** | Same tables; 12 full weeks for 18.9% of the alerts (≥ 8 weeks 45.5%); gap 2026-05-04 → 2026-08-30. | Fill the gap; extend the history before January. |
| EMIN | **Available** (events) / **Missing** (pre-alerts, % out of limit) | `events` by week and `severity`: 28 weeks, 4 levels (`INFO`, `LOW`, `MEDIUM`, `HIGH`), 376,001 events. There is no signal data, so no % out of limit; 5 pre-alerts only. | Decide how to show `INFO` (111,747 events) and whether the mockup's three levels are enough. |


## 5. Open questions and risks

"Blocks" = the need cannot be built reliably until this is resolved; "Limits" = the need can be built with a stated restriction.

### 5.1 Open questions for the requirement owner and the pipeline team

| # | Question | Evidence | Affects | Effect |
|---|---|---|---|---|
| 1 | **Which location and schema are final?** Alerts exist at three levels of permanence: `subsets/test/` (temporary), `alerts/{client}/gold/…` (production-incremental) and the backtests; telemetry only in `_prueba_modelo_v2/`; EMIN telemetry in `telemetry/emin/gold/`. | Section 1.1; evidence `dataset` pointers do not match real folders (Q13 #11) | All | Blocks any loader that must survive the move out of `test/` |
| 2 | **Provide the 0.3.1 contracts, the handoff (2026-12-02), `reference_contracts.md` 0.3.1 and the pipeline repository.** Only contracts 0.2.0 are on this machine. | Section 1.6; Q13 | Q13, all N | Every handoff claim except the three the spec states is `NOT VERIFIED` |
| 3 | **Which rule family and which limit shape will be final?** Replay: fraction rules with 3 limits; production: `T_LIMIT_SCORE` points with 2 limits. Both carry `contract_version` 0.3.1 and the dashboard cannot tell them apart without the trigger pre-alert's `rule_id`. | Q3, Q4 | N6, N7, tooltips for `score`/`threshold` | Limits the explanation of why an alert fired |
| 4 | **Which alert source feeds CDA and EMIN from now on?** CDA production has an empty `alerts` table and no run since 2026-11-19; EMIN no run since 2026-11-19; CDA legacy alerts end 2026-07-09; CDA minute data ends 2026-07-18; EMIN telemetry ends 2026-11-18. The EMIN legacy alerts are still being written (to 2026-12-04). | Section 1.5 | All N for CDA and EMIN | Blocks a V2-only dashboard for those clients |
| 5 | **Oil date semantics.** `alert_date` is the sample date, `raised_at` the report-release day, and `labDate` ≈ `sampleDate` in Capstone. Which date does the dashboard show as "date available"? | Q8 | N4 | Limits |
| 6 | **Who owns the system/subsystem naming map?** `alert_group` is always `ALL`; the subsystem needs a join and is empty for 74% of CDA alerts and all EMIN alerts; V2 names differ from the legacy `sistema` values; the eight EMIN legacy systems have no V2 source. | Q1 | N1 | Limits (naming) / Blocks (EMIN subsystem) |
| 7 | **AI text contract.** Is the nine-header text the final format? Where do diagnosis, probable cause, action and verification question come from? Which analysis is "current" when an alert has several? What happens to `FAILED` rows and to the generic CDA template? | Q9 | N3 | Blocks the three-part layout for CDA; limits for Capstone and EMIN |
| 8 | **Where are the reference data?** Unit aliases, oil compartment map, component taxonomy, signal and event catalogs are not on disk; Capstone manifests cite container paths. | Section 1.6 | N1, N4, N6 | Limits (EMIN identity, oil compartment) |
| 9 | **Why did 15 of the 36 non-`Normal` Capstone samples since 2026-10-13 not raise an oil alert?** | Q8 | N4 | Limits (the dashboard may show an oil result with no alert) |
| 10 | **Is `alerts_detail_wide_with_gps.csv` / legacy `telemetry.parquet` going to be retired?** It carries the wrong `egt_lb_c` limit (Q14) and its builder is not on disk. | Q14 | N6 | If kept, the same defect may exist in other columns (not checked) |

### 5.2 Risks found in the data

| # | Risk | Evidence |
|---|---|---|
| R1 | **Test subsets are telemetry-only.** The oil and multi-technique screens cannot be built or tested against them; Capstone production has 21 oil and 1 multi-technique alerts; CDA and EMIN have none. 20 of 21 oil `trigger_pre_alert_id` values are not in any local pre-alert table. | Section 1.7, Q8 |
| R2 | **Capstone replay gaps.** No minute data 2026-05-09 → 2026-08-16 or after 2026-11-22; no daily tables 2026-05-04 → 2026-08-30; no limits versions for May–July; pre-alert gaps in January and on 2026-10-27/28. Alerts exist up to 2026-11-30, so the newest alerts have no minute window in V2. | Q5, Q6 |
| R3 | **Short history.** Replay history starts 2026-01-05; only 32.7% (CDA) and 18.9% (Capstone) of the alerts have 12 full weeks of the trigger signal. | Q6 |
| R4 | **`component_status` and alerts use different rule versions** (2.0.0 vs 1.1.0): 2 of the 3 production telemetry alerts show `NORMAL` on the alert day. | Q10, N5 |
| R5 | **Evidence snapshots do not carry limits, peak time or state.** The limit applied at alert time has to be re-derived from `limits_version` or the pre-alert's `metrics`; the evidence `dataset` pointer cannot be opened without a mapping. | Q3, Q13 |
| R6 | **Evidence volume.** Median 202 (CDA) / 253 (Capstone) rows per alert, up to 12,817, 99% of them `CONTEXT`. Loading all evidence for a detail view is heavy; filter by `role` and `ref_type`. | Q10 |
| R7 | **Several analyses per alert in production** (up to 7), mixed prompt versions and `FAILED` rows, without a current flag; texts have formatting defects (an unrounded float, a truncated fragment). | Q9 |
| R8 | **Event-only alerts in telemetry clients** (CDA 1, Capstone 60, EMIN 3) have no signal window; a detail view built for signal windows must handle event evidence. | Q2 |
| R9 | **EMIN event quality.** `domain` `UNMAPPED` 99.2%, `component` `OTHER` 99.7%, `is_health_relevant` true for 0.8%, 4 severity levels, VIN-like unit ids, no operating-state periods, 3 alerts only, data ends 2026-11-18. | Q7, Q12 |
| R10 | **Unit-id mismatches** in EMIN oil (underscore), EMIN events (VINs, 130 ids not in legacy alerts), `EXC-043` absent from legacy alerts, `CA-40` / `T_10` absent from legacy alerts. | Q12 |
| R11 | **Legacy limit defect** (Q14): 100,729 wide rows / 462 alerts in the Capstone `egt_lb_c` column show a pressure-sized limit; other limit columns were not validated against their own limit tables (their values differ from the limits of version `20261101`, which may only reflect older versions). | Q14 |
| R12 | **The legacy compatibility view does not exist**; the dashboard cannot rely on it for `Trigger_type` = `Aceite`. | Q13 |
| R13 | **Replay limit quality.** 1,548 of 24,732 Capstone pre-alerts (6.3%) have an ABOVE marginal limit under 50% of the observed peak, mostly on pressure signals (`oil_filter_dp_psi`, `oil_diff_pressure_psi`, `crankcase_pressure_inh2o`). | Q14 |
| R14 | **Versioning and drift.** The manifest `content_sha256` is not a file hash (228 of 228 differ); the replay folders were still being rewritten on 2026-12-04; the CDA manifest counts 10 `REVISED` evidence rows while `is_revised` is `False` everywhere; some manifests show `WORKTREE:` code versions (uncommitted code). Pin versions by file SHA-256 and `run_id`. | Section 1.3–1.4 |
| R15 | **Production pre-alerts are stale.** Capstone production pre-alerts end 2026-11-12 (3 rows) while alerts continue (oil-driven); CDA 2026-07-12; EMIN 2026-11-17. | Section 1.5 |

### 5.3 What was not verified

| Item | Reason |
|---|---|
| Handoff content (other than the three claims stated in the spec) | `handoff_alertas_v2.md` not on disk |
| Contracts 0.3.1 | Not on disk; 0.2.0 used |
| Pipeline code, schedules, `documentation/alerts/production_incremental.md` | Repository `coddi-ai/ETL_Telemetria_Alertas_V2` not on disk; schedules inferred only from the run ledger |
| Whether the S3 copy equals the local copy | S3 was not accessed (read-only local study) |
| Legacy pipeline behaviour (limit assignment in the wide table, time zone of CDA/EMIN legacy timestamps, text-generator inputs) | Legacy code not on disk |
| Oil compartment mapping for CDA and EMIN | No oil alerts for those clients; map file not on disk |
| Reproduction of alert `CAP-6de3b7d2bf4bff3bce95` in V2 | The replay ends before 2026-11-29 |
| Meaning of `REVISED` evidence coverage; why 15 samples did not alert | Definitions and policy not on disk |
| Time-zone name of the daily windows beyond January | Only 2026-01 windows (03:00 UTC) were inspected for the boundary |


## Appendix A — Scripts and commands used

Everything was run read-only from the repository root with the repository's virtual environment (`.venv`, Python 3.12, pandas 3.0, pyarrow 25), `PYTHONIOENCODING=utf-8`. The scripts open files with `pd.read_parquet`, `pyarrow.parquet`, `pyarrow.dataset`, `json.load` and `open(..., 'rb')` only; none writes into `data/`. They were kept in a scratch folder outside the repository; the ones needed to reproduce the numbers are reproduced below with the machine-specific paths replaced by `<repo>` and `<scratch>`. `<repo>/data` is the data root.

### A.1 Commands

```text
# profile one dataset (schema, % null, key, sample rows, SHA-256)
.venv/Scripts/python prof.py data/alerts/cda/gold/subsets/test/alerts.parquet --key alert_id --sample 2
.venv/Scripts/python prof.py data/_prueba_modelo_v2/telemetry/capstone/gold/signal_daily --key unit_id,signal_id,operating_state,date --nosha

# metadata-only inventory of a tree
.venv/Scripts/python a2_inventory.py data/_prueba_modelo_v2 6

# regenerate sections 1 and 2
.venv/Scripts/python a37_sec1.py && python a45_render1.py
.venv/Scripts/python a38_sec2.py

# file listings used to find manifests, partitions and folders
find data -name _manifest.json -o -name _COMMIT.json -o -name summary.json -o -name _ACTIVE
find data/_staging -type f | sed -E 's#_staging/[^/]+/#_staging/RUN/#' | sort | uniq -c
ls data/telemetry data/telemetry/golden data/telemetry/silver data/alerts data/ops/runs
du -sh data/_staging data/telemetry/silver/*
```

### A.2 All scripts and what each produced

| Script | Purpose |
|---|---|
| `prof.py` | Generic read-only profiler: Arrow schema, pandas dtype, % null, distinct values, key uniqueness, 2 sample rows, SHA-256 of every file. |
| `a2_inventory.py` | Metadata-only inventory of a folder tree: files, rows, bytes, partitions, modification times, column count. |
| `a37_sec1.py` | Section 1 generator: for every dataset, found/not found, rows, date range, mtime, SHA-256 (file) or dataset digest. |
| `a38_sec2.py` | Section 2 generator: columns, types, % null, key duplicates, partitioning, sample rows (the `YYYY-MM` / `YYYYMMDD` partition labels were normalised afterwards with `sed`). |
| `a1_alert_cats.py` | Alert categorical distributions (component, position, alert_group, types, severity). |
| `a3_prealerts.py` | Pre-alert profile: rules, detection types, severities, metrics keys, subsystem. |
| `a4_limits.py` | Limits versions, `_ACTIVE`, states, directions, ordering sanity. |
| `a5_legacy.py` | Profile of the legacy weekly alert files. |
| `a6_q14.py … a14_q14i.py` | Q14 investigation of the legacy alert, its wide telemetry rows, limit columns, TelemetryID/FusionID, V2 limits for `egt_lb_c`. |
| `a15_evidence.py` | Evidence `role` × `ref_type`, snapshots, coverage per alert. |
| `a16_prod_prealerts.py` | Production pre-alert rows. |
| `a17_score.py` | `score` / `threshold` / severity / window verification for replay, production and oil pre-alerts. |
| `a18_ai.py, a19_ai2.py` | AI analyses: status, model, prompt versions, text structure, section headers. |
| `a20_minute.py, a21_window.py` | Minute-table schema and states; window coverage of every trigger window; read timing. |
| `a22_oil.py, a23_oil2.py` | Oil sample link, timing (`sampleDate`/`labDate`/`reportDate`/`raised_at`), last known sample. |
| `a24_q1_q12.py` | Q1 system tables, pre-alert join, subsystem coverage, unit-id and name comparison. |
| `a25_emin.py` | EMIN events, severities, related events, component status. |
| `a26_history.py` | Date coverage and gaps of every series; 12-week support per alert. |
| `a27_tz_n5.py` | Time-zone checks (`alert_date`, `raised_at`) and component-status coverage. |
| `a28_prod_cs.py, a29_conflict.py` | Capstone production alerts versus replay `component_status` and production/replay pre-alerts. |
| `a30_contract_diff.py` | Column-level comparison of the real tables with the 0.2.0 contract definitions. |
| `a31_manifest_sha.py` | Manifest `content_sha256` and per-file SHA-256 versus the file bytes. |
| `a32_cda_backtest.py, a33_states_limits.py` | CDA/Capstone backtest alerts; minute and limit operating states. |
| `a34_ops.py, a36_cadence.py` | Run ledger: counts, status, watermarks, run cadence. |
| `a35_final_checks.py` | Q14 peak/limit checks, Q2 subject checks, subsystem by signal, legacy ids. |
| `a39_limkey.py` | Real unique key of the limits tables. |
| `a40_facts.py` | Q1 tables, Q9 status counts and full texts, Q10 tables and snapshots, Q3 limits metadata. |
| `a41_manifests.py` | Manifest metadata per dataset family (code, contract and reference versions). |
| `a42_q14_csv.py, a43_q14_match.py` | Q14: the legacy wide CSV, distinct `egt_lb_c_Upper_Limit` values, nearest limits in every table. |
| `a44_legacy_minute.py` | Legacy minute silver: columns, states, coverage. |
| `a51_sec2b.py` | Section 2.7 generator: schemas of the remaining datasets (score thresholds, legacy minute silver, wide CSV, oil silver, essays, staging). |
| `a52_manifest_table.py` | Section 1.4 manifest table: manifests per dataset, `row_count` versus parquet rows, `content_sha256` versus file SHA-256. |
| `a45_render1.py` | Renders the Section 1 tables from the JSON written by `a37_sec1.py`. |
| `a46_misc.py, a47_legacy_names.py, a48_oil_limits.py, a49_checks.py, a50_overlap.py` | Alert/AI columns and errors, legacy system names, oil limits, score ≥ threshold, EMIN event match, id overlap across sets. |

### A.3 Scripts reproduced in full

#### `prof.py`

```python
"""Read-only profiler for parquet datasets. Usage: python prof.py <path-or-dir> [--key col1,col2] [--sample N] [--maxcols N]"""
import sys, io, json, hashlib, glob, os, argparse
import pandas as pd
import pyarrow.parquet as pq
import pyarrow.dataset as ds

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 200)
pd.set_option("display.max_colwidth", 80)


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load(path):
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "**", "*.parquet"), recursive=True))
        dfs = []
        for f in files:
            d = pd.read_parquet(f)
            d["__file"] = os.path.relpath(f, path).replace("\\", "/")
            dfs.append(d)
        return pd.concat(dfs, ignore_index=True), files
    return pd.read_parquet(path), [path]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--key", default="")
    ap.add_argument("--sample", type=int, default=2)
    ap.add_argument("--maxcols", type=int, default=0)
    ap.add_argument("--nosha", action="store_true")
    a = ap.parse_args()
    df, files = load(a.path)
    print(f"PATH: {a.path}")
    for f in files:
        sz = os.path.getsize(f)
        print(f"  file {f}  size={sz}  sha256={'-' if a.nosha else sha256(f)}")
    print(f"ROWS: {len(df)}  COLS: {df.shape[1]}")
    pf = pq.ParquetFile(files[0])
    print("ARROW SCHEMA (first file):")
    for fld in pf.schema_arrow:
        print(f"   {fld.name}: {fld.type}")
    print("PROFILE (pandas dtype | %null | n_unique):")
    for c in df.columns:
        s = df[c]
        try:
            nu = s.nunique(dropna=True)
        except Exception:
            nu = "n/a"
        print(f"   {c:40s} {str(s.dtype):22s} null={s.isna().mean()*100:6.2f}%  nuniq={nu}")
    if a.key:
        k = [x for x in a.key.split(",") if x]
        dup = df.duplicated(subset=k, keep=False).sum()
        print(f"KEY {k}: duplicated rows={dup}  unique={df.drop_duplicates(subset=k).shape[0]} of {len(df)}")
    if a.sample:
        cols = df.columns[: a.maxcols] if a.maxcols else df.columns
        for i in range(min(a.sample, len(df))):
            print(f"--- sample row {i}")
            for c in cols:
                v = df[c].iloc[i]
                t = repr(v) if not isinstance(v, str) else v
                print(f"   {c} = {t[:160]}")


if __name__ == "__main__":
    main()
```

#### `a37_sec1.py`

```python
"""Section 1 generator: read-only inventory (rows, date range, mtime, SHA-256) of every dataset the study opened."""
import sys, io, os, glob, hashlib, json, datetime, warnings
warnings.filterwarnings("ignore")
import pandas as pd, pyarrow.parquet as pq
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D = "<repo>/data"
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""): h.update(b)
    return h.hexdigest()
DATECANDS = ["alert_date","first_observed_at","time_start","generated_at","decided_at","observed_end","observed_start","ts_start","window_end","date","ts","computed_at","calculated_at","sampleDate","labDate","Timestamp","started_at"]
def row(client, name, status, pattern, datecol=None):
    files = sorted(glob.glob(f"{D}/{pattern}", recursive=True))
    files = [f for f in files if os.path.isfile(f) and not os.path.basename(f).startswith("_")] if "*" in pattern else files
    if not files: return dict(client=client, name=name, found="No", path=pattern, status=status, rows="-", dr="-", mt="-", digest="-", nfiles=0, mb=0)
    rows = 0; mb = 0; mts = []; hs = []
    ispq = files[0].endswith(".parquet")
    for f in files:
        mb += os.path.getsize(f)/1e6; mts.append(os.path.getmtime(f)); hs.append((os.path.relpath(f, f"{D}").replace("\\","/"), sha(f)))
        if ispq: rows += pq.ParquetFile(f).metadata.num_rows
    dr = "-"; dc = datecol
    try:
        if ispq:
            cols = set(pq.ParquetFile(files[0]).schema_arrow.names)
            dc = datecol if datecol in cols else next((c for c in DATECANDS if c in cols), None)
            if dc:
                s = pd.concat([pd.read_parquet(f, columns=[dc])[dc] for f in files])
                s = pd.to_datetime(s, errors="coerce", utc=True) if s.dtype == object else s
                dr = f"{pd.Timestamp(s.min()):%Y-%m-%d} .. {pd.Timestamp(s.max()):%Y-%m-%d} ({dc})"
        else:
            if files[0].endswith(".csv"):
                df = pd.concat([pd.read_csv(f) for f in files]); rows = len(df)
                dc = next((c for c in DATECANDS if c in df.columns), None)
                if dc: s = pd.to_datetime(df[dc], errors="coerce", utc=True); dr = f"{s.min():%Y-%m-%d} .. {s.max():%Y-%m-%d} ({dc})"
    except Exception as e:
        dr = f"ERR {type(e).__name__}"
    digest = hs[0][1] if len(hs) == 1 else hashlib.sha256("\n".join(f"{a} {b}" for a, b in hs).encode()).hexdigest()
    m = lambda t: datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d")
    return dict(client=client, name=name, found="Yes", path=pattern, status=status, rows=f"{rows:,}" if (rows or ispq) else "n/a", dr=dr, mt=f"{m(min(mts))} .. {m(max(mts))}", digest=digest, nfiles=len(files), mb=round(mb, 1))
R = []
T = "TEMPORARY (test subset)"; P = "FINAL? production-incremental"; X = "TEMPORARY (_prueba_modelo_v2)"; L = "LEGACY (current dashboard)"
for c in ["cda", "capstone", "emin"]:
    for n in ["alerts", "alert_evidence", "ai_analyses"]:
        R.append(row(c, f"V2 {n} (test subset)", T, f"alerts/{c}/gold/subsets/test/{n}.parquet"))
    R.append(row(c, "V2 alerts (production)", P, f"alerts/{c}/gold/alerts/alerts.parquet"))
    for n in ["alert_evidence", "ai_analyses", "pre_alert_decisions"]:
        R.append(row(c, f"V2 {n} (production)", P, f"alerts/{c}/gold/{n}/**/*.parquet"))
    R.append(row(c, "pre_alerts silver (production)", P, f"alerts/silver/{c}/pre_alerts/**/*.parquet"))
for c in ["cda", "capstone"]:
    R.append(row(c, "pre_alerts silver (replay, TELEMETRY)", X, f"_prueba_modelo_v2/alerts/silver/{c}/pre_alerts/**/*.parquet"))
    R.append(row(c, "pre_alerts silver (backtest, OIL)", "TEMPORARY (backtest)", f"alerts/golden/{c}/backtest/silver/pre_alerts/**/*.parquet"))
    for n in ["alerts/alerts.parquet", "alert_evidence/**/*.parquet", "ai_analyses/**/*.parquet", "pre_alert_decisions/**/*.parquet"]:
        R.append(row(c, f"backtest gold/{n.split('/')[0]} (OIL)", "TEMPORARY (backtest)", f"alerts/golden/{c}/backtest/gold/{n}"))
R.append(row("capstone", "V2 alerts (subset v2_246d824e3d15cfb9, OIL)", T, "alerts/capstone/gold/subsets/v2_246d824e3d15cfb9/alerts.parquet"))
R.append(row("capstone", "V2 alert_evidence (subset v2_246…)", T, "alerts/capstone/gold/subsets/v2_246d824e3d15cfb9/alert_evidence.parquet"))
R.append(row("capstone", "V2 ai_analyses (subset v2_246…)", T, "alerts/capstone/gold/subsets/v2_246d824e3d15cfb9/ai_analyses.parquet"))
TEL = ["silver/signals_minute", "gold/signal_daily", "gold/component_status", "gold/events", "gold/limits", "gold/signal_availability", "gold/group_health_daily", "gold/signal_health_daily", "gold/unit_status_daily", "gold/telemetry_analyses", "gold/data_freshness"] + [f"gold/health_snapshot/{x}" for x in ["analyses","components","freshness","groups","signals","units"]]
for c in ["cda", "capstone"]:
    for t in TEL: R.append(row(c, f"telemetry {t}", X, f"_prueba_modelo_v2/telemetry/{c}/{t}/**/*.parquet"))
R.append(row("emin", "telemetry events", "FINAL? (telemetry/emin/gold)", "telemetry/emin/gold/events/**/*.parquet"))
R.append(row("emin", "telemetry component_status", "FINAL? (telemetry/emin/gold)", "telemetry/emin/gold/component_status/**/*.parquet"))
R.append(row("emin", "telemetry events_consolidated (silver, legacy csv)", L, "telemetry/silver/emin/events_consolidated_s3.csv"))
for c in ["cda", "capstone", "emin"]:
    R.append(row(c, "native pre_alerts (telemetry/{c}/gold/pre_alerts)", "contract location", f"telemetry/{c}/gold/pre_alerts/**/*.parquet"))
R.append(row("capstone", "legacy golden limits (2 levels)", L, "telemetry/golden/capstone/limits/**/*.parquet"))
R.append(row("cda", "legacy golden limits (2 levels)", L, "telemetry/golden/cda/limits/**/*.parquet"))
for c in ["capstone", "cda", "emin"]:
    R.append(row(c, "legacy alerts file.parquet (weekly)", L, f"alerts/golden/{c}/20*/file.parquet", "Timestamp"))
    if c != "emin": R.append(row(c, "legacy alerts telemetry.parquet (weekly)", L, f"alerts/golden/{c}/20*/telemetry.parquet", "Timestamp"))
    R.append(row(c, "legacy _alert_index", L, f"alerts/golden/{c}/_alert_index.parquet"))
for c in ["capstone", "cda", "emin"]:
    R.append(row(c, "oil classified (golden)", "FINAL? (oil/golden)", f"oil/golden/{c}/classified.parquet"))
    R.append(row(c, "oil stewart_limits_four (LIC/LIM/LSM/LSC)", "FINAL? (oil/golden)", f"oil/golden/{c}/stewart_limits_four.parquet"))
    R.append(row(c, "oil silver", "FINAL? (oil/silver)", f"oil/silver/{c.upper()}.parquet"))
R.append(row("all", "oil essays_elements.xlsx", "reference", "oil/essays_elements.xlsx"))
R.append(row("emin", "hourmeter_daily", "FINAL? (auxiliar)", "auxiliar/golden/emin/hourmeter_daily.parquet", "date"))
R.append(row("all", "ops runs ledger", "FINAL? (ops)", "ops/runs/**/*.parquet", "started_at"))
for p in ["reference", "alerts/reference", "telemetry/reference"]: R.append(row("all", f"reference/ folder ({p})", "contract location", p + "/**/*.*"))
R.append(row("capstone", "legacy minute silver Telemetry_Wide_With_States", L, "telemetry/silver/capstone/Telemetry_Wide_With_States/*.parquet", "Fecha"))
R.append(row("cda", "legacy minute silver Telemetry_Wide_With_States", L, "telemetry/silver/cda/Telemetry_Wide_With_States/*.parquet", "Fecha"))
R.append(row("capstone", "legacy golden score_thresholds (production T_LIMIT_SCORE)", L, "telemetry/golden/capstone/score_thresholds/**/*.parquet"))
R.append(row("cda", "legacy golden score_thresholds (production T_LIMIT_SCORE)", L, "telemetry/golden/cda/score_thresholds/**/*.parquet"))
R.append(row("capstone", "legacy alerts_detail_wide_with_gps.csv (source of weekly telemetry.parquet)", L, "telemetry/golden/capstone/alerts_detail_wide_with_gps.csv", "Alert_TimeStart"))
R.append(row("cda", "legacy alerts_detail_wide_with_gps.csv", L, "telemetry/golden/cda/alerts_detail_wide_with_gps.csv", "Alert_TimeStart"))
R.append(row("all", "_staging (pipeline commit staging, per-run copies)", "TRANSIENT (staging)", "_staging/**/*.parquet"))
pd.DataFrame(R).to_json("<scratch>/sec1.json", orient="records", force_ascii=False)
for r in R: print(f"{r['client']:9s}{r['name'][:52]:53s}{r['found']:4s}{r['rows']:>12s} {r['dr'][:48]:49s}{r['mt']:25s}{r['nfiles']:4d} {r['mb']:>8}MB {r['digest'][:12]}")
```

#### `a38_sec2.py`

```python
"""Section 2 generator: columns / types / % null / key uniqueness / partitioning / sample rows, per dataset family (read-only)."""
import sys, io, os, glob, re, json, warnings
warnings.filterwarnings("ignore")
import pandas as pd, numpy as np, pyarrow.parquet as pq
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D = "<repo>/data"
OUT = []
def w(s=""): OUT.append(s)
def files_of(g): return sorted(f for f in glob.glob(f"{D}/{g}", recursive=True) if os.path.isfile(f) and (("*" not in g) or not os.path.basename(f).startswith("_")))
def load(g, cols=None):
    fs = files_of(g)
    if not fs: return None, [], None
    dfs = [pd.read_parquet(f, columns=cols) for f in fs]
    return pd.concat(dfs, ignore_index=True), fs, pq.ParquetFile(fs[0]).schema_arrow
def part_of(fs, g):
    base = g.split("*")[0].rstrip("/")
    ps = {re.sub(r"\d{4}-\d{2}-\d{2}|\d{4}-\d{2}|=\d+", lambda m: m.group(0)[:m.group(0).find("=")+1] + "N" if "=" in m.group(0) and m.group(0)[0]=="=" else "YYYY-MM-DD" if len(m.group(0))==10 else "YYYY-MM", os.path.relpath(os.path.dirname(f), f"{D}/{base}" if os.path.isdir(f"{D}/{base}") else os.path.dirname(f"{D}/{base}")).replace("\\", "/")) for f in fs}
    ps = {p if p != "." else "(none)" for p in ps}
    return ", ".join(sorted(ps)[:3]) + (" …" if len(ps) > 3 else "")
def short(v, n=60):
    if isinstance(v, (np.ndarray, list)): v = list(v)[:3]
    s = str(v).replace("\n", " ")
    return s if len(s) <= n else s[:n] + "…"
def family(title, sources, key=None, note=None, nsample=2, maxcols=None, partition=None):
    w(f"#### {title}"); w()
    data = {}
    for lab, g in sources.items():
        df, fs, sch = load(g)
        if df is not None: data[lab] = (df, fs, sch, g)
    if not data: w("_Not found._"); w(); return
    labs = list(data)
    w("Sources (rows): " + "; ".join(f"**{l}** `{data[l][3]}` ({len(data[l][0]):,} rows, {len(data[l][1])} file(s))" for l in labs)); w()
    cols = []; types = {}
    for l in labs:
        for f in data[l][2]:
            if f.name not in cols: cols.append(f.name); types[f.name] = str(f.type)
            elif types[f.name] != str(f.type): types[f.name] += f" / {f.type}"
    w("| # | column | type | " + " | ".join(f"% null {l}" for l in labs) + " |"); w("|---|---|---|" + "|".join("---:" for _ in labs) + "|")
    for i, c in enumerate(cols):
        cells = []
        for l in labs:
            d = data[l][0]; cells.append(f"{d[c].isna().mean()*100:.1f}" if c in d.columns else "—")
        w(f"| {i+1} | `{c}` | {types[c]} | " + " | ".join(cells) + " |")
    w()
    if key:
        res = []
        for l in labs:
            d = data[l][0]; k = [c for c in key if c in d.columns]
            if len(k) == len(key):
                dup = int(d.duplicated(k).sum()); res.append(f"{l}: {dup} duplicate(s) of {len(d):,}")
            else: res.append(f"{l}: key column(s) absent ({[c for c in key if c not in d.columns]})")
        w(f"**Key checked:** `{', '.join(key)}` — " + "; ".join(res) + "."); w()
    pt = partition or "; ".join(f"{l}: {part_of(data[l][1], data[l][3])}" for l in labs)
    w(f"**Partitioning (observed):** {pt}"); w()
    if note: w(note); w()
    w("**Sample rows** (non-null fields only, values truncated):"); w()
    k = 0
    for l in labs:
        d = data[l][0]
        for ridx in ([0, len(d)//2] if len(d) > 1 else [0]):
            if k >= nsample + (1 if len(labs) > 1 else 0): break
            r = d.iloc[ridx]
            w(f"- *{l}, row {ridx}:* " + ", ".join(f"`{c}`={short(r[c])}" for c in d.columns if c != "__file" and not (np.isscalar(r[c]) and pd.isna(r[c])) and not (isinstance(r[c], float) and np.isnan(r[c])))); k += 1
    w()

w("## 2. Schemas, keys, partitioning and samples"); w()
w("Types are the Arrow types in the first file of each source. `% null` is computed over all rows of the source. A `—` means the column does not exist in that source. Wide sample rows list only non-null fields and truncate values to 60 characters.")
w()
w("### 2.1 V2 alert datasets (gold)"); w()
for n, key in [("alerts", ["alert_id"]), ("alert_evidence", ["evidence_id"]), ("ai_analyses", ["analysis_id"])]:
    src = {"CDA test": f"alerts/cda/gold/subsets/test/{n}.parquet", "Capstone test": f"alerts/capstone/gold/subsets/test/{n}.parquet", "EMIN test": f"alerts/emin/gold/subsets/test/{n}.parquet"}
    src["Capstone prod"] = "alerts/capstone/gold/alerts/alerts.parquet" if n == "alerts" else f"alerts/capstone/gold/{n}/**/*.parquet"
    family(f"{n}", src, key=key)
family("pre_alert_decisions (production only; no test subset)", {"Capstone prod": "alerts/capstone/gold/pre_alert_decisions/**/*.parquet", "CDA prod": "alerts/cda/gold/pre_alert_decisions/**/*.parquet", "EMIN prod": "alerts/emin/gold/pre_alert_decisions/**/*.parquet"}, key=["pre_alert_id", "decided_at"])
w("### 2.2 pre_alerts (silver)"); w()
family("pre_alerts — TELEMETRY (replay + production)", {"CDA replay": "_prueba_modelo_v2/alerts/silver/cda/pre_alerts/**/*.parquet", "Capstone replay": "_prueba_modelo_v2/alerts/silver/capstone/pre_alerts/**/*.parquet", "Capstone prod": "alerts/silver/capstone/pre_alerts/**/*.parquet", "CDA prod": "alerts/silver/cda/pre_alerts/**/*.parquet", "EMIN prod": "alerts/silver/emin/pre_alerts/**/*.parquet"}, key=["pre_alert_id"])
family("pre_alerts — OIL (backtest only)", {"CDA backtest": "alerts/golden/cda/backtest/silver/pre_alerts/**/*.parquet", "Capstone backtest": "alerts/golden/capstone/backtest/silver/pre_alerts/**/*.parquet"}, key=["pre_alert_id"])
w("### 2.3 V2 telemetry datasets (CDA and Capstone: `data/_prueba_modelo_v2/telemetry/{client}/…`; EMIN: `data/telemetry/emin/gold/…`)"); w()
T = lambda t: {"CDA": f"_prueba_modelo_v2/telemetry/cda/{t}/**/*.parquet", "Capstone": f"_prueba_modelo_v2/telemetry/capstone/{t}/**/*.parquet"}
family("component_status", {**T("gold/component_status"), "EMIN": "telemetry/emin/gold/component_status/**/*.parquet"}, key=["unit_id", "component", "position", "date"])
family("events", {**T("gold/events"), "EMIN": "telemetry/emin/gold/events/**/*.parquet"}, key=["event_id"])
family("signal_daily", T("gold/signal_daily"), key=["unit_id", "signal_id", "operating_state", "date"])
family("limits", T("gold/limits"), key=["model_group", "signal_id", "operating_state", "direction", "limits_version"])
family("signal_availability", T("gold/signal_availability"), key=None)
family("group_health_daily", T("gold/group_health_daily"), key=None)
family("signal_health_daily", T("gold/signal_health_daily"), key=None)
family("unit_status_daily", T("gold/unit_status_daily"), key=None)
family("telemetry_analyses (identical bytes to health_snapshot/analyses)", T("gold/telemetry_analyses"), key=None)
family("data_freshness", T("gold/data_freshness"), key=None)
for n in ["components", "groups", "signals", "units", "freshness"]:
    family(f"health_snapshot/{n}", T(f"gold/health_snapshot/{n}"), key=None, nsample=1)
# minute: fixed columns + signal summary
w("#### silver/signals_minute (wide, one column per signal)"); w()
FIX = ["client", "unit_id", "ts", "operating_state", "state_group", "is_evaluable", "samples_in_minute", "gps_lat", "gps_lon", "gps_elevation_m"]
for lab, g in [("CDA", "_prueba_modelo_v2/telemetry/cda/silver/signals_minute/**/*.parquet"), ("Capstone", "_prueba_modelo_v2/telemetry/capstone/silver/signals_minute/**/*.parquet")]:
    fs = files_of(g); sch = pq.ParquetFile(fs[0]).schema_arrow
    rows = sum(pq.ParquetFile(f).metadata.num_rows for f in fs)
    d = pd.concat([pd.read_parquet(f) for f in fs], ignore_index=True)
    w(f"**{lab}** — `{g}`: {rows:,} rows, {len(fs)} files (one row group per file), {len(sch.names)} columns; partitioning `iso_year=YYYY/iso_week=WW/part-0.parquet`; key `unit_id, ts` → {int(d.duplicated(['unit_id','ts']).sum())} duplicates; `ts` {d.ts.min()} .. {d.ts.max()}."); w()
    w("| column | type | % null |"); w("|---|---|---:|")
    for c in FIX:
        if c in d.columns: w(f"| `{c}` | {dict((f.name,str(f.type)) for f in sch)[c]} | {d[c].isna().mean()*100:.1f} |")
    sig = [c for c in d.columns if c not in FIX]
    w(); w(f"{len(sig)} signal columns (type, % null): " + " · ".join(f"`{c}` ({dict((f.name,str(f.type)) for f in sch)[c]}, {d[c].isna().mean()*100:.0f}%)" for c in sig)); w()
    r = d.iloc[len(d)//2]; w(f"- *{lab}, row {len(d)//2}:* " + ", ".join(f"`{c}`={short(r[c])}" for c in FIX + sig[:6] if not pd.isna(r[c]))); w()
    del d
w("### 2.4 Legacy golden alerts (what the dashboard reads today)"); w()
family("alerts file.parquet (one per week folder)", {"Capstone": "alerts/golden/capstone/20*/file.parquet", "CDA": "alerts/golden/cda/20*/file.parquet", "EMIN": "alerts/golden/emin/20*/file.parquet"}, key=["FusionID"], partition="`alerts/golden/{client}/{YYYY-MM-DD week start}/file.parquet`")
w("#### legacy telemetry.parquet (Capstone and CDA; wide, one block of rows per alert)"); w()
for lab, g in [("Capstone", "alerts/golden/capstone/20*/telemetry.parquet"), ("CDA", "alerts/golden/cda/20*/telemetry.parquet")]:
    fs = files_of(g)
    names = []; 
    for f in fs:
        for n in pq.ParquetFile(f).schema_arrow.names:
            if n not in names: names.append(n)
    suf = {}
    for n in names:
        m = re.match(r"^(.*?)(_Value|_Upper_Limit|_Lower_Limit|_Op_State)?$", n)
        suf.setdefault(m.group(2) or "(base)", []).append(n)
    w(f"**{lab}** — `{g}`: {len(fs)} weekly files, union of {len(names)} column names. Column groups by suffix: " + "; ".join(f"`{k}` ×{len(v)}" for k, v in suf.items()) + f". Base (unsuffixed) columns: " + ", ".join(f"`{c}`" for c in suf.get('(base)', [])[:30]) + "."); w()
    ex = [c for c in names if c.endswith("_Upper_Limit")][:6]; w("Example limit columns: " + ", ".join(f"`{c}`" for c in ex) + ". The weekly files do not all carry the same columns" + (" (e.g. `egt_rb_c_Upper_Limit` is absent from some weeks)." if lab == "Capstone" else ".")); w()
family("legacy _alert_index", {"Capstone": "alerts/golden/capstone/_alert_index.parquet", "CDA": "alerts/golden/cda/_alert_index.parquet", "EMIN": "alerts/golden/emin/_alert_index.parquet"}, key=["FusionID"], nsample=1)
family("legacy golden limits (2 levels: warn/crit)", {"Capstone": "telemetry/golden/capstone/limits/**/*.parquet", "CDA": "telemetry/golden/cda/limits/**/*.parquet"}, key=["signal_id", "operating_state", "direction"], nsample=1)
w("### 2.5 Oil"); w()
family("oil classified (golden)", {"Capstone": "oil/golden/capstone/classified.parquet", "CDA": "oil/golden/cda/classified.parquet", "EMIN": "oil/golden/emin/classified.parquet"}, key=["sampleNumber"], nsample=1, note="`sampleNumber` is the join key used by the V2 oil evidence (`keys.sample_number`).")
family("oil stewart_limits_four (LIC/LIM/LSM/LSC)", {"Capstone": "oil/golden/capstone/stewart_limits_four.parquet", "CDA": "oil/golden/cda/stewart_limits_four.parquet", "EMIN": "oil/golden/emin/stewart_limits_four.parquet"}, key=None)
w("### 2.6 Operations and auxiliary"); w()
family("ops/runs ledger", {"all": "ops/runs/**/*.parquet"}, key=["run_id"], nsample=1)
family("EMIN hourmeter_daily", {"EMIN": "auxiliar/golden/emin/hourmeter_daily.parquet"}, key=None, nsample=1)
txt = chr(10).join(OUT)
txt = re.sub(r"month=N-[0-9]{2}", "month=YYYY-MM", txt).replace("limits_version=N", "limits_version=YYYYMMDD")
open("<scratch>/sec2.md", "w", encoding="utf-8").write(txt)
print("lines", len(OUT))
```

#### `a31_manifest_sha.py`

```python
import sys, io, glob, os, json, hashlib
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D="<repo>/data"
def sha(p):
    h=hashlib.sha256()
    with open(p,"rb") as f:
        for b in iter(lambda:f.read(1<<20), b""): h.update(b)
    return h.hexdigest()
tot=0; ok=0; bad=[]; nomf=0
roots=[f"{D}/alerts/capstone/gold",f"{D}/alerts/cda/gold",f"{D}/alerts/emin/gold",f"{D}/_prueba_modelo_v2"]
for r in roots:
    for mf in glob.glob(f"{r}/**/_manifest.json", recursive=True):
        if "/subsets/" in mf.replace(chr(92),"/"): continue
        m=json.load(open(mf,encoding="utf-8")); d=os.path.dirname(mf); fs=sorted(glob.glob(f"{d}/*.parquet"))
        if len(fs)!=1: continue
        tot+=1; s=sha(fs[0]); 
        if s==m.get("content_sha256"): ok+=1
        else: bad.append((os.path.relpath(mf,D).replace(chr(92),"/"), m.get("content_sha256","")[:12], s[:12], m.get("rows")))
print("manifests with exactly one parquet next to them:", tot, "| manifest content_sha256 == sha256(file):", ok, "| differ:", len(bad)); 
for b in bad[:12]: print("  DIFF", b)
# keys of a manifest
m=json.load(open(f"{D}/alerts/capstone/gold/alerts/_manifest.json",encoding="utf-8")); print("manifest keys:", sorted(m.keys())); print({k:m[k] for k in ["rows","max_event_time","min_event_time","partition","run_id","schema_version","written_at","as_of"] if k in m})
# test subset manifests: verify per-file sha
for c in ["cda","capstone","emin"]:
    p=f"{D}/alerts/{c}/gold/subsets/test"; m=json.load(open(f"{p}/_manifest.json")); 
    print(c, {k:("OK" if sha(f"{p}/{k}")==v["sha256"] else "MISMATCH") for k,v in m["files"].items()}, {k:v["rows"] for k,v in m["files"].items()})
```

#### `a17_score.py`

```python
import sys, io, glob, os, json, collections
import pandas as pd, numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
pd.set_option("display.width",250); pd.set_option("display.max_colwidth",600)
D="<repo>/data"
def rd(p): return pd.concat([pd.read_parquet(f) for f in sorted(glob.glob(p, recursive=True))], ignore_index=True)
for c in ["cda","capstone"]:
    d=rd(f"{D}/_prueba_modelo_v2/alerts/silver/{c}/pre_alerts/**/*.parquet"); d=d[d.rule_id.str.startswith("T_LIMIT")]
    m=d.metrics.apply(json.loads)
    d["trig"]=m.apply(lambda x:x["trigger"]); d["frac_trig"]=[mm[f"{mm['trigger'].lower()}_fraction"] for mm in m]; d["thr_trig"]=[mm["thresholds"][mm["trigger"].lower()] for mm in m]
    d["n_eval"]=m.apply(lambda x:x["n_evaluated"]); d["n_trig"]=[mm[f"n_{mm['trigger'].lower()}"] for mm in m]
    print(c, "rows", len(d))
    print("  score == fraction of trigger level (abs diff <1e-3):", (abs(d.score-d.frac_trig)<1e-3).mean().round(4), "| threshold == thresholds[trigger]:", (abs(d.threshold-d.thr_trig)<1e-9).mean().round(4))
    print("  score == n_trigger/n_evaluated (diff<1e-3):", (abs(d.score-d.n_trig/d.n_eval)<1e-3).mean().round(4))
    print("  severity x trigger level:", pd.crosstab(d.severity, d.trig).to_dict())
    print("  window_kind x rule:", pd.crosstab(d.rule_id, m.apply(lambda x:x["window_kind"])).to_dict())
    print("  score >= threshold always:", (d.score>=d.threshold-1e-9).mean())
    print("  per-level thresholds by rule:", {r: g.apply(lambda s: tuple(sorted(json.loads(s)["thresholds"].items())) , axis=None) if False else sorted({tuple(sorted(json.loads(s)['thresholds'].items())) for s in g.metrics})[:4] for r,g in d.groupby("rule_id")})
# prod rule T_LIMIT_SCORE
p=rd(f"{D}/alerts/silver/*/pre_alerts/**/*.parquet"); p=p[p.rule_id=="T_LIMIT_SCORE"]
m=p.metrics.apply(json.loads)
print("\nPROD T_LIMIT_SCORE rows", len(p)); print(pd.DataFrame({"score":p.score,"threshold":p.threshold,"m_score":m.apply(lambda x:x.get("score")),"thr_med":m.apply(lambda x:x.get("threshold_medium")),"thr_high":m.apply(lambda x:x.get("threshold_high")),"win":m.apply(lambda x:x.get("window_minutes")),"n_crit":m.apply(lambda x:x.get("n_crit")),"n_warn":m.apply(lambda x:x.get("n_warn")),"n_eval":m.apply(lambda x:x.get("n_evaluated")),"sev":p.severity,"finding":p.finding,"summary":p.summary.str[:90]}).to_string())
# oil metrics keys
for lab,pat in [("capstone backtest OIL", f"{D}/alerts/golden/capstone/backtest/silver/pre_alerts/**/*.parquet"),("cda backtest OIL", f"{D}/alerts/golden/cda/backtest/silver/pre_alerts/**/*.parquet")]:
    o=rd(pat); ks=collections.Counter()
    for s in o.metrics: ks.update(json.loads(s).keys())
    print("\n",lab, len(o), "metrics keys:", dict(ks)); r=json.loads(o.metrics.iloc[0]); r["breached_essays"]=str(r["breached_essays"])[:200]; print("  example metrics:", json.dumps(r, ensure_ascii=False)[:900])
    print("  available_at vs observed_at (days):", ((o.available_at-o.observed_at).dt.total_seconds()/86400).describe().round(2).to_dict())
```

#### `a21_window.py`

```python
import sys, io, glob, os, time, json, warnings
warnings.filterwarnings("ignore")
import pyarrow.parquet as pq, pyarrow.dataset as ds, pyarrow.compute as pc, pandas as pd, numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D="<repo>/data"
A=f"{D}/alerts"; T=f"{D}/_prueba_modelo_v2/telemetry"
res={}
for c,sig_alias in [("cda",None),("capstone",None)]:
    ev=pd.read_parquet(f"{A}/{c}/gold/subsets/test/alert_evidence.parquet", columns=["alert_id","role","ref_type","keys","time_start","time_end","partitions"])
    w=ev[(ev.ref_type=="TELEMETRY_SIGNAL_WINDOW")&(ev.role=="TRIGGER")].copy()
    k=w["keys"].apply(json.loads); w["unit"]=k.apply(lambda x:x["unit_id"]); w["sig"]=k.apply(lambda x:x["signal_ids"][0])
    w["part"]=w.partitions.apply(lambda p:p[0])
    # weeks present
    weeks=sorted(os.path.relpath(f,f"{T}/{c}/silver/signals_minute").replace("\\","/").rsplit("/",1)[0] for f in glob.glob(f"{T}/{c}/silver/signals_minute/**/*.parquet", recursive=True))
    w["week_present"]=w.part.isin(weeks)
    print("="*90); print(c, "trigger windows:", len(w), "| distinct weeks needed:", w.part.nunique(), "| minute weeks present:", len(weeks), "| windows whose week file exists locally: %.1f%%"%(100*w.week_present.mean()))
    miss=w[~w.week_present]; print("   missing weeks:", sorted(miss.part.unique())[:12], "| windows:", len(miss))
    # coverage check on present weeks
    cov=[]; t0=time.time()
    for part,g in w[w.week_present].groupby("part"):
        f=f"{T}/{c}/silver/signals_minute/{part}/part-0.parquet"
        sigs=sorted(set(g.sig))
        cols=["unit_id","ts"]+[s for s in sigs]
        try: m=pq.read_table(f,columns=cols).to_pandas()
        except Exception as e: print("   read error",part,e); continue
        for _,r in g.iterrows():
            x=m[(m.unit_id==r.unit)&(m.ts>=r.time_start)&(m.ts<=r.time_end)]
            cov.append((r.alert_id, len(x), int(x[r.sig].notna().sum()) if r.sig in x else -1, int((r.time_end-r.time_start).total_seconds()/60)+1))
    cv=pd.DataFrame(cov,columns=["alert_id","rows","nonnull","expected"])
    print("   read+check time: %.1fs for %d windows"%(time.time()-t0,len(cv)))
    print("   windows with >=1 non-null trigger-signal minute: %.1f%% | rows/expected mean ratio %.2f | windows with 0 rows: %d"%(100*(cv.nonnull>0).mean(), (cv.rows/cv.expected).mean(), (cv.rows==0).sum()))
    print("   window length minutes (expected) value counts top:", cv.expected.value_counts().head(5).to_dict())
    # timing: one unit + 100-minute window
    r=w[w.week_present].iloc[0]; f=f"{T}/{c}/silver/signals_minute/{r.part}/part-0.parquet"
    t0=time.time(); dset=ds.dataset(f); flt=(pc.field("unit_id")==r.unit)&(pc.field("ts")>=pd.Timestamp(r.time_start)-pd.Timedelta(minutes=90))&(pc.field("ts")<=pd.Timestamp(r.time_end)+pd.Timedelta(minutes=10))
    tb=dset.to_table(filter=flt); dt=time.time()-t0
    print(f"   READ one unit+100min window with ALL columns via dataset filter: {dt*1000:.0f} ms, rows={tb.num_rows}, cols={tb.num_columns}, in-memory={tb.nbytes/1024:.0f} KiB; file size {os.path.getsize(f)/1e6:.1f} MB, file rows {pq.ParquetFile(f).metadata.num_rows}")
    t0=time.time(); tb=dset.to_table(columns=["unit_id","ts",r.sig,"operating_state","gps_lat","gps_lon"], filter=flt); print(f"   same window, 6 projected columns: {(time.time()-t0)*1000:.0f} ms")
    flt2=(pc.field("unit_id")==r.unit)&(pc.field("ts")>=pd.Timestamp(r.time_start).normalize())&(pc.field("ts")<pd.Timestamp(r.time_start).normalize()+pd.Timedelta(days=1))
    t0=time.time(); tb=dset.to_table(filter=flt2); print(f"   one unit-DAY (all columns): {(time.time()-t0)*1000:.0f} ms rows={tb.num_rows} size={tb.nbytes/1e6:.2f} MB")
```

#### `a23_oil2.py`

```python
import sys, io, glob, os, json, warnings
warnings.filterwarnings("ignore")
import pandas as pd, numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
pd.set_option("display.width",250); pd.set_option("display.max_colwidth",100); pd.set_option("display.max_rows",100)
D="<repo>/data"; A=f"{D}/alerts"
o=pd.read_parquet(f"{D}/oil/golden/capstone/classified.parquet")
a=pd.read_parquet(f"{A}/capstone/gold/alerts/alerts.parquet"); a2=pd.read_parquet(f"{A}/capstone/gold/subsets/v2_246d824e3d15cfb9/alerts.parquet")
ev=pd.concat([pd.read_parquet(f) for f in glob.glob(f"{A}/capstone/gold/alert_evidence/**/*.parquet", recursive=True)]); ev=ev[ev.ref_type=="OIL_SAMPLE"].copy(); ev["sample_number"]=ev["keys"].apply(lambda s: json.loads(s)["sample_number"])
j=ev.merge(a,on="alert_id").merge(o[["sampleNumber","sampleDate","labDate","reportDate","oilMeter"]],left_on="sample_number",right_on="sampleNumber")
tz="America/Santiago"
j["raised_local"]=j.raised_at.dt.tz_convert(tz).dt.normalize().dt.tz_localize(None); j["first_local"]=j.first_observed_at.dt.tz_convert(tz).dt.normalize().dt.tz_localize(None)
j["d_lab"]=(j.raised_local-j.labDate.dt.normalize()).dt.days; j["d_rep"]=(j.raised_local-j.reportDate.dt.normalize()).dt.days; j["d_samp"]=(j.raised_local-j.sampleDate.dt.normalize()).dt.days
print("21 oil alerts: raised local day minus labDate (days):", j.d_lab.value_counts().sort_index().to_dict(), "| minus reportDate:", j.d_rep.value_counts().sort_index().to_dict(), "| minus sampleDate:", j.d_samp.value_counts().sort_index().to_dict())
print("first_observed_at local date == sampleDate:", (j.first_local==j.sampleDate.dt.normalize()).mean(), "| alert_date == sampleDate:", (pd.to_datetime(j.alert_date)==j.sampleDate.dt.normalize()).mean())
print(j[["alert_id","unit_id","sample_number","sampleDate","labDate","reportDate","alert_date","raised_local","d_lab","d_rep"]].head(8).to_string())
# are the oil pre_alerts that triggered these alerts available locally?
pre=pd.concat([pd.read_parquet(f) for f in glob.glob(f"{A}/**/pre_alerts/**/*.parquet", recursive=True)])
print("\npre_alert tables found anywhere under data/alerts:", sorted({os.path.relpath(f,A).replace(chr(92),'/').split('/month')[0] for f in glob.glob(f"{A}/**/pre_alerts/**/*.parquet", recursive=True)}))
allA=pd.concat([a,a2]).drop_duplicates("alert_id")
print("oil-triggered alerts:", (allA.trigger_source=="OIL").sum(), "| trigger_pre_alert_id found in a local pre_alerts table:", allA[allA.trigger_source=="OIL"].trigger_pre_alert_id.isin(pre.pre_alert_id).sum())
print("telemetry-triggered alerts (capstone prod):", (allA.trigger_source=="TELEMETRY").sum(), "| trigger_pre_alert_id found locally:", allA[allA.trigger_source=="TELEMETRY"].trigger_pre_alert_id.isin(pre.pre_alert_id).sum())
# last-known sample before alert: for each capstone prod alert, latest sample of same unit with labDate<=raised_at (local) 
res=[]
for _,r in a.iterrows():
    s=o[(o.unitId==r.unit_id)&(o.labDate<=r.raised_at.tz_convert(tz).tz_localize(None))].sort_values("labDate")
    res.append((r.alert_id, r.alert_type, len(s), s.report_status.iloc[-1] if len(s) else None, (r.raised_at.tz_convert(tz).tz_localize(None)-s.labDate.iloc[-1]).days if len(s) else None))
res=pd.DataFrame(res,columns=["alert_id","type","n_samples_before","last_status","days_since_lab"]); print("\nlast known oil sample at raised_at (computed from classified.parquet by unit, labDate<=raised_at):"); print(res.groupby("type").agg(n=("alert_id","size"),with_sample=("last_status",lambda s:s.notna().sum())).to_string()); print("last_status:", res.last_status.value_counts(dropna=False).to_dict(), "| days_since_lab median/max:", res.days_since_lab.median(), res.days_since_lab.max())
# capstone: unit coverage of oil samples per unit (50 units) vs alert units
print("capstone classified units:", o.unitId.nunique(), "| last labDate per unit p50/min:", o.groupby("unitId").labDate.max().median(), o.groupby("unitId").labDate.max().min())
```

#### `a35_final_checks.py`

```python
import sys, io, glob, os, json, re, warnings
warnings.filterwarnings("ignore")
import pandas as pd, numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
pd.set_option("display.width",250); pd.set_option("display.max_colwidth",120)
D="<repo>/data"; A=f"{D}/alerts"; V=f"{D}/_prueba_modelo_v2"
def rd(p, cols=None): return pd.concat([pd.read_parquet(f, columns=cols) for f in sorted(glob.glob(p, recursive=True))], ignore_index=True)
# --- Q14 extras
R=f"{A}/golden/capstone"
t=pd.read_parquet(f"{R}/2026-11-30/telemetry.parquet", columns=["AlertID","TimeStart","Alert_TimeStart","egt_lb_c_Value","egt_lb_c_Upper_Limit"])
x=t[t.AlertID=="CAP-6de3b7d2bf4bff3bce95"].copy(); x["ts"]=pd.to_datetime(x.TimeStart); at=pd.to_datetime(x.Alert_TimeStart.iloc[0])
w=x[(x.ts>=at-pd.Timedelta(minutes=90))&(x.ts<=at+pd.Timedelta(minutes=10))]
print("Q14: window rows total", len(x), "| in [-90,+10] min of Alert_TimeStart", len(w), "| egt_lb_c max in that window", round(w.egt_lb_c_Value.max(),1), "at", w.loc[w.egt_lb_c_Value.idxmax(),"ts"], "| max whole window", round(x.egt_lb_c_Value.max(),1), "| value nearest alert time:", round(x.iloc[(x.ts-at).abs().argmin()].egt_lb_c_Value,1), "| upper limit", w.egt_lb_c_Upper_Limit.dropna().unique())
lim=rd(f"{V}/telemetry/capstone/gold/limits/**/*.parquet"); legacy=pd.read_parquet(f"{D}/telemetry/golden/capstone/limits/limits_version=20261101/limits.parquet")
L=pd.concat([lim[["signal_id","marginal_limit","condemning_limit","critical_limit"]].melt("signal_id"), legacy[["signal_id","warn_limit","crit_limit"]].melt("signal_id")])
hit=L[np.isclose(L.value,41.79738028,atol=1e-3)]; print("Q14: any V2/legacy limit value == 41.79738028 (±1e-3)?", len(hit), hit.head().to_dict("records"))
near=L[(L.value>41.0)&(L.value<42.6)&(L.signal_id.str.contains("imp|imt|crank|oil"))]; print("   limit values in [41,42.6] for pressure/temp-like signals:", near.groupby(["signal_id","variable"]).value.agg(["min","max"]).round(2).head(8).to_dict("index"))
fa=pd.concat([pd.read_parquet(f).assign(w=os.path.basename(os.path.dirname(f))) for f in sorted(glob.glob(f"{R}/20*/file.parquet"))])
fa["has_na"]=fa.mensaje_ia.str.contains("no est[áa]n disponibles|no disponible", case=False, regex=True)
print("Q14: legacy capstone AI texts saying values 'not available', by Trigger_type:", fa.groupby("Trigger_type").has_na.agg(["sum","size"]).to_dict("index"))
print("   FusionID==TelemetryID by Trigger_type:", fa.assign(eq=fa.FusionID==fa.TelemetryID).groupby("Trigger_type").eq.mean().round(3).to_dict())
ti=pd.read_parquet(f"{R}/_telemetry_index.parquet"); print("   Mixto alerts whose TelemetryID is in telemetry index:", fa[fa.Trigger_type=="Mixto"].TelemetryID.isin(ti.AlertID).mean().round(3), "| whose FusionID is in telemetry index:", fa[fa.Trigger_type=="Mixto"].FusionID.isin(ti.AlertID).mean().round(3), "| Telemetria alerts FusionID in index:", fa[fa.Trigger_type=="Telemetria"].FusionID.isin(ti.AlertID).mean().round(3))
# --- Q2: subjects[0] vs trigger pre_alert subject
for c,pp in [("cda",f"{V}/alerts/silver/cda/pre_alerts/**/*.parquet"),("capstone",f"{V}/alerts/silver/capstone/pre_alerts/**/*.parquet")]:
    a=pd.read_parquet(f"{A}/{c}/gold/subsets/test/alerts.parquet"); pre=rd(pp,["pre_alert_id","subject_ids","detection_type"]).rename(columns={"subject_ids":"pre_subj"})
    m=a.merge(pre,left_on="trigger_pre_alert_id",right_on="pre_alert_id")
    eq=[ (s[0] in set(p)) for s,p in zip(m.subjects,m.pre_subj)]; eq0=[s[0]==p[0] for s,p in zip(m.subjects,m.pre_subj)]
    print(f"Q2 {c}: alerts.subjects[0] is in trigger pre_alert.subject_ids: {np.mean(eq)*100:.1f}% | equals subject_ids[0]: {np.mean(eq0)*100:.1f}%")
    ev=pd.read_parquet(f"{A}/{c}/gold/subsets/test/alert_evidence.parquet",columns=["alert_id","role","ref_type","keys"]); tr=ev[(ev.role=="TRIGGER")&(ev.ref_type=="TELEMETRY_SIGNAL_WINDOW")].copy(); tr["sig"]=tr["keys"].apply(lambda s:json.loads(s)["signal_ids"][0])
    mm=a.merge(tr[["alert_id","sig"]],on="alert_id"); print(f"   TRIGGER signal-window evidence key signal == alerts.subjects[0]: {(mm.sig==mm.subjects.apply(lambda s:s[0])).mean()*100:.1f}% of {len(mm)} | alerts w/o a TRIGGER signal-window row (event-cluster): {len(a)-mm.alert_id.nunique()}")
# --- subsystem coverage per client in signal_daily/events/pre_alerts
for c in ["cda","capstone"]:
    sd=rd(f"{V}/telemetry/{c}/gold/signal_daily/**/*.parquet",["signal_id","component","subsystem"]).drop_duplicates(["signal_id","component","subsystem"])
    print(f"subsystem by signal ({c}) null%: {sd.subsystem.isna().mean()*100:.0f}% | signals->(component,subsystem):", sd.groupby("component").subsystem.apply(lambda s: sorted(s.dropna().unique())).to_dict())
# --- legacy ids
leg=pd.concat([pd.read_parquet(f,columns=["FusionID","Trigger_type"]) for f in glob.glob(f"{A}/golden/*/20*/file.parquet")])
print("legacy FusionID prefixes:", leg.FusionID.str.extract(r"^([A-Za-z]+)")[0].value_counts().to_dict(), "| any 'al_' V2 ids:", int(leg.FusionID.str.startswith("al_").sum()), "| Trigger_type values:", leg.Trigger_type.value_counts().to_dict())
```

#### `a42_q14_csv.py`

```python
import sys, io, glob, os, warnings
warnings.filterwarnings("ignore")
import pandas as pd, numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
pd.set_option("display.width",250)
D="<repo>/data/telemetry/golden/capstone"
p=f"{D}/alerts_detail_wide_with_gps.csv"
hdr=pd.read_csv(p,nrows=0).columns.tolist(); print("CSV cols", len(hdr)); print([c for c in hdr if "egt_lb" in c or c in ("AlertID","Unit","Trigger","Alert_TimeStart","TimeStart")][:20])
use=[c for c in ["AlertID","Unit","Alert_TimeStart","egt_lb_c_Value","egt_lb_c_Upper_Limit","egt_lb_c_Lower_Limit","imp_lb_psi_Upper_Limit","egt_rb_c_Upper_Limit"] if c in hdr]
x=pd.read_csv(p,usecols=use)
print("rows", len(x), "alerts", x.AlertID.nunique() if "AlertID" in x else None)
for c in use:
    if c.endswith("Limit"): print(c, "nuniq", x[c].nunique(), "top", x[c].round(5).value_counts().head(4).to_dict(), "null%", round(x[c].isna().mean()*100,1))
print("rows where egt_lb_c_Upper_Limit ~41.797:", int(np.isclose(x.egt_lb_c_Upper_Limit,41.79738028,atol=1e-5).sum()), "of", len(x))
print("CA-92 alert rows:", int((x.AlertID=="CAP-6de3b7d2bf4bff3bce95").sum()))
if "imp_lb_psi_Upper_Limit" in x: print("imp_lb_psi_Upper_Limit == egt_lb_c_Upper_Limit share:", float(np.isclose(x.imp_lb_psi_Upper_Limit,x.egt_lb_c_Upper_Limit,atol=1e-5).mean()))
# search score_thresholds + limits + motor dir for 41.797
import pyarrow.parquet as pq
for f in glob.glob(f"{D}/**/*.parquet", recursive=True):
    d=pd.read_parquet(f); num=d.select_dtypes("number")
    hit=[(c,int(np.isclose(num[c],41.79738028,atol=1e-3).sum())) for c in num if np.isclose(num[c],41.79738028,atol=1e-3).any()]
    print(os.path.relpath(f,D), d.shape, "hits 41.797:", hit)
print(os.listdir(f"{D}/motor")[:10])
```

#### `a43_q14_match.py`

```python
import sys, io, glob, warnings
warnings.filterwarnings("ignore")
import pandas as pd, numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
pd.set_option("display.width",250); pd.set_option("display.max_rows",100)
D="<repo>/data"
V=pd.concat([pd.read_parquet(f) for f in glob.glob(f"{D}/_prueba_modelo_v2/telemetry/capstone/gold/limits/**/*.parquet",recursive=True)])
L=V.melt(id_vars=["signal_id","operating_state","direction","limits_version","model_group"],value_vars=["marginal_limit","condemning_limit","critical_limit"],var_name="level",value_name="value")
G=pd.read_parquet(f"{D}/telemetry/golden/capstone/limits/limits_version=20261101/limits.parquet").melt(id_vars=["signal_id","operating_state","direction"],value_vars=["warn_limit","crit_limit"],var_name="level",value_name="value"); G["limits_version"]="legacy20261101"; G["model_group"]="legacy"
A=pd.concat([L,G])
for t in (41.79738028, 36.85257):
    h=A[(A.value-t).abs()<0.6].sort_values("value"); print(f"\nlimits within ±0.6 of {t}:"); print(h.groupby(["signal_id","operating_state","direction","level"]).value.agg(["min","max","count"]).round(3).to_string())
x=pd.read_csv(f"{D}/telemetry/golden/capstone/alerts_detail_wide_with_gps.csv", usecols=["AlertID","Unit","Alert_TimeStart","State","egt_lb_c_Upper_Limit","egt_lb_c_Value"])
u=x[x.egt_lb_c_Upper_Limit.notna()]
print("\nrows with egt_lb_c limit:", len(u), "| by value x State:"); print(u.assign(v=u.egt_lb_c_Upper_Limit.round(3)).groupby(["v","State"]).size().to_string())
print("egt_lb_c_Value median where limit set:", round(u.egt_lb_c_Value.median(),1), "| share Value>limit:", round((u.egt_lb_c_Value>u.egt_lb_c_Upper_Limit).mean(),3))
print("alerts with a limit:", u.AlertID.nunique(), "| of which Unit CA-92:", u[u.Unit=="CA-92"].AlertID.nunique())
# Do other Upper_Limit columns equal their own signal's legacy crit/warn limits?
cols=[c for c in pd.read_csv(f"{D}/telemetry/golden/capstone/alerts_detail_wide_with_gps.csv",nrows=0).columns if c.endswith("_Upper_Limit")]
y=pd.read_csv(f"{D}/telemetry/golden/capstone/alerts_detail_wide_with_gps.csv", usecols=cols)
G2=pd.read_parquet(f"{D}/telemetry/golden/capstone/limits/limits_version=20261101/limits.parquet")
res=[]
for c in cols:
    s=c[:-len("_Upper_Limit")]; vals=y[c].dropna().round(2).unique(); lim=G2[(G2.signal_id==s)]
    cand=set(np.round(np.r_[lim.warn_limit.values, lim.crit_limit.values],2)) if len(lim) else set()
    res.append((s, len(vals), sorted(vals)[:3], any(abs(v-k)<0.05 for v in vals for k in cand) if cand else None))
r=pd.DataFrame(res,columns=["signal","n_distinct_limits_in_wide","examples","matches_a_legacy_limit_of_same_signal"]); print("\n",r.to_string())
```

#### `a36_cadence.py`

```python
import sys, io, glob, warnings
warnings.filterwarnings("ignore")
import pandas as pd, numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
pd.set_option("display.width",250); pd.set_option("display.max_columns",50)
D="data"
r=pd.concat([pd.read_parquet(f) for f in glob.glob(f"{D}/ops/runs/**/*.parquet", recursive=True)], ignore_index=True)
print(list(r.columns)); print(r.head(2).T.to_string()[:2500])
print("=====")
r["started_at"]=pd.to_datetime(r.started_at, utc=True)
for (p,c),g in r.sort_values("started_at").groupby(["pipeline","client"]):
    gaps=g.started_at.diff().dropna().dt.total_seconds()/3600
    print(f"{p:7s}{c:9s} runs={len(g):3d} first={g.started_at.min():%Y-%m-%d %H:%M} last={g.started_at.max():%Y-%m-%d %H:%M} gap_h median={gaps.median():.1f} p10={gaps.quantile(.1):.1f} p90={gaps.quantile(.9):.1f} max={gaps.max():.1f} | hours-of-day(UTC) {sorted(g.started_at.dt.hour.value_counts().head(4).index.tolist())} | code_version {g.code_version.unique().tolist()[:4]} | rule {g.rule_version.unique().tolist()} limits {g.limits_version.unique().tolist()[:3]} | dur_s median {((pd.to_datetime(g.finished_at,utc=True)-g.started_at).dt.total_seconds()).median():.0f}")
a=r[(r.pipeline=="ALERTS")&(r.client=="capstone")].sort_values("started_at")
print(a[["started_at","as_of","counts"]].tail(8).to_string())
for c in ["cda","emin"]:
    print(c); print(r[(r.pipeline=="ALERTS")&(r.client==c)].sort_values("started_at")[["started_at","as_of","counts","watermarks"]].to_string()[:1800])
```

#### `a49_checks.py`

```python
import sys, io, glob, json, warnings
warnings.filterwarnings("ignore")
import pandas as pd, numpy as np, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
D="<repo>/data"; V=f"{D}/_prueba_modelo_v2"
rd=lambda p,cols=None: pd.concat([pd.read_parquet(f,columns=cols) for f in sorted(glob.glob(p,recursive=True))],ignore_index=True)
for c in ["cda","capstone"]:
    d=rd(f"{V}/alerts/silver/{c}/pre_alerts/**/*.parquet",["rule_id","score","threshold","severity"]); f=d[d.rule_id.str.startswith("T_LIMIT_FRACTION")]
    print(c,"fraction rules:",len(f),"score>=threshold:",float((f.score>=f.threshold-1e-9).mean()), "| rules", d.rule_id.value_counts().to_dict())
p=rd(f"{D}/alerts/silver/*/pre_alerts/**/*.parquet",["rule_id","score","threshold","severity"]); p=p[p.rule_id=="T_LIMIT_SCORE"]; print("prod T_LIMIT_SCORE", len(p), "score>=threshold:", float((p.score>=p.threshold-1e-9).mean()))
ev=pd.read_parquet(f"{D}/alerts/emin/gold/subsets/test/alert_evidence.parquet"); e=ev[ev.ref_type=="TELEMETRY_EVENT"].copy(); e["eid"]=e["keys"].apply(lambda s: json.loads(s)["event_id"])
evs=rd(f"{D}/telemetry/emin/gold/events/**/*.parquet",["event_id","severity","event_label","unit_id","ts_start"])
print("EMIN trigger event ids:",len(e),"unique",e.eid.nunique(),"found in events:",int(e.eid.isin(evs.event_id).sum()))
print(evs[evs.event_id.isin(e.eid)][["unit_id","event_label","severity","ts_start"]].to_string())
for c in ["cda","capstone"]:
    fs=sorted(glob.glob(f"{V}/telemetry/{c}/silver/signals_minute/**/*.parquet",recursive=True)); sz=[os.path.getsize(x)/1e6 for x in fs]; print(c,"minute week file MB min/median/max", round(min(sz),1), round(float(np.median(sz)),1), round(max(sz),1))
```

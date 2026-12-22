## Technical Requirement — Alerts V2 data study

**Date:** 2026-12-04 · **Deliverable:** `data_inventory.md` · **Scope:** data study only. Dashboard changes are specified separately.

### Context

The alerts pipeline has changed (Alerts V2):

- An alert can be triggered by telemetry or by oil (`trigger_source`). Its type (`alert_type`) is Telemetry, Oil or Multi-technique.
- Data is split into `alerts`, `alert_evidence` and `ai_analyses`, joined by `alert_id`.
- EMIN has events only, with no raw signals.

The pipeline currently writes to temporary `test/` folders and already differs from the written contracts. The final schema and location may change. Before the Alerts dashboard is adapted, we need to know **what real data exists**.

### Required Changes

Study the data and write `data_inventory.md` with five sections: datasets found, schemas, answers, coverage, and open questions and risks.

#### 1. Locate the data

The data is stored **locally**. S3 is a synced copy, so study the local data.

Starting points (confirm the real paths):

| Data | Where |
|---|---|
| V2 test outputs | The local folder behind `MultiTechnique Alerts/alerts/{cliente}/gold/subsets/test/` |
| Current dashboard data | `data/alerts/golden/{client}/{week}/` and `data/oil/golden/{client}/classified.parquet` (the root is `DASHBOARD_DATA_ROOT`, default `data/`) |
| Pipeline code and schemas | `coddi-ai/ETL_Telemetria_Alertas_V2`: `packages/data_contracts/` and `documentation/alerts/production_incremental.md` |

According to the handoff, each test folder holds `alerts`, `alert_evidence`, `ai_analyses` and `_manifest.json`: CDA has 645 alerts (Dec 2025 to Jul 2026, generic template messages), Capstone 539 (Dec 2025 to May 2026) and EMIN 3. Verify this.

#### 2. Document the datasets (report sections 1 and 2)

**Datasets found:** one row per client and dataset, with found (yes/no), local path, temporary or final, rows, date range, refresh frequency and the process that writes it.

Look for:

| Group | Datasets |
|---|---|
| Alerts | `alerts`, `alert_evidence`, `ai_analyses`, `_manifest.json`, `pre_alerts`, `pre_alert_decisions` |
| Telemetry | Minute signals (or a per-alert window extract), `limits`, `signal_daily`, `component_status`, `events`, operating states |
| Oil | `classified`, oil limits |
| Reference | Unit aliases, oil compartment map, component taxonomy, signal and event catalogs |

**Schemas:** for each dataset found, give columns, types, % null, key and whether it is unique, partitioning, and 2 or 3 sample rows.

#### 3. Answer these questions (report section 3)

Answer each as Yes / No / Partial where it applies, with evidence.

| # | Question |
|---|---|
| Q1 | **Systems:** distinct `component`, `component_display_es`, `position` and `alert_group` values per client, with alert counts. Which fields give the Sistema and Subsistema names the dashboard uses today? If `alert_group` gives no subsystem, where else can it come from? |
| Q2 | **Trigger:** which field gives the trigger signal or event? For oil alerts, where are the anomaly type and the oil compartment? |
| Q3 | **Limits:** how many per signal (contracts say 2, handoff says 3), their names, direction, whether they depend on operating state, and where they are stored. |
| Q4 | **Rules:** what do `score` and `threshold` mean? How can you tell whether a rule evaluated a rolling hour or a local day? |
| Q5 | **Alert window:** is minute data available for the trigger and other signals? Also GPS, elevation, load, engine load, RPM and operating state? How is one unit and time window read, and how large is it? |
| Q6 | **History:** are daily % out of limit, pre-alerts, `component_status` and events available over time? How far back does each go? |
| Q7 | **EMIN:** are the trigger event, severity, related events and operating-state periods available? |
| Q8 | **Oil:** how is an alert's unit and component linked to its samples? Is `labDate` filled? Which `report_status` values exist? Which essays and limits exist? |
| Q9 | **AI text:** paste one full real `text` per client. Can it be split into Diagnóstico, Causa probable and Acción recomendada? Is there a verification question? How are template texts identified? Count each `status`. |
| Q10 | **Evidence:** count rows by `role` × `ref_type`, show one real `snapshot` per `ref_type`, and give the % of alerts with trigger, oil and `component_status` evidence. |
| Q11 | **Integrity:** % of alerts with an AI analysis, duplicate `alert_id`s, and the time zone of every timestamp. |
| Q12 | **Names:** do unit IDs and system names match the current dashboard data in all datasets, including oil? |
| Q13 | **Differences:** list every difference between the real data, the contracts and the handoff. Does the legacy compatibility view (`alerts_contracts.md` §8) exist? |
| Q14 | **Known issue:** alert `CAP-6de3b7d2bf4bff3bce95` (CA-92, 30/11/2026) draws an upper limit of 41.8 for exhaust temperature while the peak is 536, and its AI text says the peak is not available. Find the cause and check whether V2 data has the same problem. |

#### 4. Rate what the dashboard will need (report section 4)

For each need and client, state **Available / Partial / Missing**, the datasets and columns that serve it, and what the pipeline would have to add.

| # | The dashboard will need |
|---|---|
| N1 | One row per alert with unit, date, trigger, type, system and subsystem |
| N2 | The trigger signal or event (telemetry) or anomaly type (oil) of every alert |
| N3 | A diagnosis, probable cause and recommended action for every alert |
| N4 | The last oil sample known when each alert was raised, Normal or not, with the date each result became available, plus oil history and limits |
| N5 | A telemetry status (normal or not) of the component for every alert |
| N6 | Signals around the alert against their limits, context indicators and GPS. For EMIN, the events before the alert |
| N7 | A 12-week view: time out of limit and pre-alerts per week. For EMIN, events per week by severity |

#### 5. List open questions and risks (report section 5)

Include anything that blocks or limits the needs above.

### Functional Rules

- Report only what you opened and read. Do not copy from the contracts.
- Mark anything unchecked as `NOT VERIFIED`, with the reason.
- Use real column names, types and sample values.
- Cover CDA, Capstone and EMIN separately.
- State the check date and, for each dataset, the exact local path and file version (SHA-256 from `_manifest.json` where it exists). Say which paths are temporary.
- Include the script or commands used.
- Make the report self-contained: it must be understandable without access to the data or repositories.
- Never include credentials or access keys.
- **Read only.** Do not modify, move or delete local data (it is synced to S3), and do not run pipeline commands that change state, such as `telemetry-alerts generate-ai`.
- Only write the report. Do not send it to the requirement owner.
- No dashboard code changes are part of this requirement.

### Acceptance Criteria

- [ ] `data_inventory.md` is written with all five sections.
- [ ] CDA, Capstone and EMIN are each covered.
- [ ] Every listed dataset is marked found or not found. Found ones have local path, schema and sample rows.
- [ ] Q1 to Q14 are each answered or marked `NOT VERIFIED` with a reason.
- [ ] N1 to N7 are each rated Available, Partial or Missing per client.
- [ ] The report is self-contained and contains no credentials.

### References

- `alerts_contracts.md` and `telemetry_contracts.md` (version 0.3.1, proposed)
- `handoff_alertas_v2.md` (2026-12-02)
- `reference_contracts.md`: cited by the contracts but not available when this requirement was written

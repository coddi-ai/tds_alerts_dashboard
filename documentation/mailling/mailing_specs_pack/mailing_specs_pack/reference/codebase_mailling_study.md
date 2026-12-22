# Mailing system — codebase study

| | |
|---|---|
| **Requirement** | "Mailing system: codebase study and improvement plan" (2026-12-21, v1.0), deliverable 1 |
| **Repository state read** | branch `reviewByPancho` at `6731fc1` plus the uncommitted working tree of 2026-12-21 |
| **Type** | Findings only, read-only. No code, data, configuration or schedule was changed, and no e-mail was sent |
| **Companion** | `codebase_mailling_improvement_plan.md` (the recommendations) |

Every finding has an ID (`F-nn`), listed in section 6. The plan cites these IDs. File references are `path:line` at the state above.

---

## 0. Inputs and what could not be read

**"Read first" specs.** Three of the seven files named by the requirement are not in the repository or on this machine. Each spec-versus-code table in section 2 says which source was used instead.

| Named spec | Found | Used instead |
|---|---|---|
| `spec_alerts_v1_partition_schedule.md` | No | Reconstructed from `src/data/partition_scheduler.py` docstring, `docker-compose.yml` note, `src/mailing/config.py` comments and `change_summary.md` ("New schedule"). **NOT VERIFIED** against the original text (F-33) |
| `spec_alerts_v1_high_severity_mail.md` | No | `documentation/mailling/05_high_severity_alert_email.md`, the feature note that restates requirement v1.1 of 2026-12-09. **NOT VERIFIED** against the original text (F-33) |
| `spec_mailing_problemas_criticos_evolucion.md` | Yes | `documentation/mailing_spec_problemas_criticos_evolucion/` |
| `spec_historial_flota_condition_model_answers.md` | Yes | `documentation/historical_analysis/` |
| `spec_seguimiento_alertas.md` (delivery log) | Yes | `documentation/Seguimiento de alertas - spec/Seguimiento de alertas - spec/` |
| `spec_4_alerts_v2_release.md` | Yes | `documentation/alerts_v2_dashboard_spec/` |
| `spec_alerts_v2_dashboard.md` | No | `spec_2_alerts_v2_rewiring.md` and `data_study_final.md` in the same folder. **NOT VERIFIED** (F-33) |

**Production.** This machine is a development machine (`DEPLOY_STATUS` is not production). No production log, marker, handled list, EFS mount or ECS task definition could be read. Everything about production runtime is therefore inferred from code and repository files, and is marked **NOT VERIFIED** where it matters (F-18, F-35).

---

## 1. Inventory and map of the mailing code

### 1.1 Modules (`src/mailing/`)

| Module | Role | Used by |
|---|---|---|
| `__init__.py` | Public API (`build_preview`, `send_manual`, `send_manual_fleet`, `run_scheduled`, `send_erratum`, `start_mailing_scheduler` …) | `dashboard/app.py`, `dashboard/callbacks/mailing_callbacks.py` |
| `config.py` | Recipients, schedules, per-client switches, sender URL, environment helpers (`get_env`, `env_flag`, `is_production`, `get_state_dir`) | Every mailing module, **and** `src/data/partition_scheduler.py`, `alert_followup_job.py`, `alert_followup_s3.py`, `alert_followup_store.py`, `hourmeter_scheduler.py`, `ai_evaluation_store.py` (F-22) |
| `scheduler.py` | One daemon thread, polls every 30 s; three kinds of work: weekly summary (`tick`), per-alert check (`tick_high_severity`), fleet-history mails (`tick_fleet_history`) | `dashboard/app.py:309-311` |
| `service.py` | Admin operations (context, preview, manual send, fleet preview/send), scheduled run of the weekly summary, partitioner gate wrapper, erratum send, send log line | scheduler, admin callbacks |
| `periods.py` | Period, subject and schedule arithmetic (pure) | service, alert_summary, scheduler |
| `recipients.py` | Recipient resolution from the hard-coded registry; manual-selection validation | service, high_severity_alert, fleet_history_job |
| `report.py` | Builder registry (`ReportRequest` → `ReportContent`); only `alert_summary` is registered | service |
| `alert_summary.py` | Weekly summary builder: loads the period's alerts, applies the unit filter, renders `templates/alert_summary.html` | report registry |
| `alert_stats.py` | Pure statistics for the summary (ranking, systems, featured alerts) | alert_summary |
| `high_severity_alert.py` | Per-alert mail: due checks, gate, read, baseline, selection, render, send | scheduler |
| `high_severity_store.py` | Persistent "handled" list per client (`baseline` / `sending` / `sent`) with file lock | high_severity_alert |
| `fleet_history.py` | Fleet-history data model, snapshot, comparison | fleet_history_job, fleet_mail |
| `fleet_history_job.py` | Fleet-history due checks, gate, baseline, probe, send, record | scheduler, service |
| `fleet_history_store.py` | One record file per fleet mail, client and date | fleet_history_job |
| `fleet_mail.py`, `fleet_scatter_html.py` | Fleet-history rendering; scatter as an e-mail-safe HTML table grid | fleet_history_job |
| `delivery.py` | Transport: synchronous `lambda:Invoke` of `LAMBDA_FUNCTION_NAME` with the `CDA-alert` payload | every sender |
| `data_sync.py` | Pre-send refresh: runs the app's full S3 mirror (`src.data.s3_downloader.main`) | service, high_severity_alert, fleet_history_job |
| `state.py` | Exactly-once markers `scheduled_<client>_<date>.json`, `erratum_…`, `high_severity_HHMM_…` | service, high_severity_alert |
| `errors.py` | `MailingError` and subclasses (UI-safe messages) | all |
| `templates/` | `alert_summary.html`, `high_severity_alert.html`, `fleet_history.html` (Jinja2, autoescape) | builders |

### 1.2 Code outside `src/mailing/` that takes part in sending

| File | Role |
|---|---|
| `dashboard/app.py:309-311`, `:321-326` | Starts the mailing scheduler and the partitioner scheduler at **module import** (not under `__main__`) unless `pytest` is loaded |
| `dashboard/app.py:368-387` | Startup S3 mirror, only under `__main__` (F-21) |
| `dashboard/pages/admin_mailing.py`, `dashboard/tabs/tab_mailing.py`, `dashboard/callbacks/mailing_callbacks.py` | Admin screen `/admin/mailing`: per client, read-only recipient list with checkboxes, preview, manual send of the weekly summary and of the two fleet mails. No per-alert mail, no setting is editable |
| `dashboard/services_registry.py:96`, `:121` | Route and icon of `admin-mailing` |
| `src/data/partition_scheduler.py` | Partitioner scheduler and the run markers the gate reads (`partition_run_problem`) |
| `scripts/partition_alerts.py` | The partitioner itself (run as a subprocess) |
| `src/data/loaders.py:560-627` | `load_alerts_for_scope`, `client_has_alert_partitions`, `latest_alert_timestamp`; switch to Alerts V2 |
| `dashboard/components/alerts_report.py` | `prepare_alert_rows`, `filter_prepared_rows` (used by both alert mails) |
| `dashboard/components/alerts_charts.py` | `system_color`, `NO_SIGNAL_KEY` |
| `dashboard/auth.py`, `config/users.py` | Admin check for manual operations (`service.require_admin`, `service.py:52-65`) |
| `src/data/unit_filter.py`, `config/unit_filter.yaml` | Temporary Capstone unit filter applied to mail content |
| `src/data/alert_followup_store.py` | Delivery log of "Seguimiento de alertas" (`record_delivery`) |
| `src/data/emin_historical.py` | Week package loader for the fleet mails |
| `src/data/s3_downloader.py` | The S3 mirror the pre-send refresh calls |
| `src/i18n/locales/{es,en}.json` | `high_severity_mail.*`, `fleet_mail.*`, `mailing.*` keys |
| `shared/risk_thresholds.py`, `shared/severity.py` | Zones and level tones of the fleet mails |

### 1.3 Scheduler jobs (America/Santiago, production only)

| Job | When | Defined in | Marker / record |
|---|---|---|---|
| Weekly summary, Capstone | Wed 08:30 | `config.py:83` | `logs/mailing/scheduled_capstone_<date>.json` |
| Weekly summary, EMIN | Wed 12:30 | `config.py:79` | `logs/mailing/scheduled_emin_<date>.json` |
| Weekly summary, CDA | **none** | — | — (F-03) |
| Per-alert check, EMIN | Daily 08:30, 12:30, 16:30, 20:30 (partitioner slots + 30 min) | `config.py:116-120`, slots from `ALERT_PARTITIONS_TIMES` (`high_severity_alert.py:299`) | `logs/mailing/high_severity_HHMM_emin_<date>.json` + `logs/mailing/high_severity/emin.json` |
| Fleet probe, EMIN | Mon 08:00 | `config.py:150` | `logs/mailing/fleet_history/fleet_probe_emin_<date>.json` |
| Problemas críticos, EMIN | Mon 16:30 | `config.py:151` | `…/fleet_critical_emin_<date>.json` (holds the snapshot) |
| Evolución, EMIN | Thu 18:00 | `config.py:152` | `…/fleet_evolution_emin_<date>.json` |
| Partitioner (not a mail) | Daily 08:00, 12:00, 16:00, 20:00 | `partition_scheduler.py:78` | `logs/partitions/partitions_partition_HHMM_<date>.json` |
| Fleet status build (not a mail) | Daily 10:30 | `partition_scheduler.py:80` | `logs/partitions/partitions_fleet_status_<date>.json` |
| Alert follow-up refresh (not a mail) | Hourly 08:15-17:15, Mon-Fri | `alert_followup_job.py` via `PartitionScheduler(followup=True)` (uncommitted) | `logs/partitions/…alert_followup…` |

Every slot has a 15-minute grace window (`config.py:194`, `periods.py:183-200`). A slot missed by more than that is not caught up (F-20).

### 1.4 Configuration keys (in code)

`config.py`: `MAILING_RECIPIENTS` (23-41), `CODDI_RECIPIENTS` (43-54), `MAILING_TIMEZONE` (66), `MAILING_SCHEDULES` (71-84), `MAILING_PARTITION_DEPENDENCY` (91), `MAILING_REQUIRE_ALERTS` (100), `SCHEDULED_TECHNICAL_ONLY_CLIENTS` (106), `HIGH_SEVERITY_ALERT_CLIENTS`, `HIGH_SEVERITY_CHECK_OFFSET_MINUTES`, `HIGH_SEVERITY_COLUMN`, `HIGH_SEVERITY_VALUE`, `HIGH_SEVERITY_SUPPORT_EMAIL` (116-128), `FLEET_HISTORY_CLIENTS`, `FLEET_HISTORY_SCHEDULES`, `FLEET_HISTORY_SUPPORT_EMAIL` (143-156), `SYNC_DATA_BEFORE_SCHEDULED_SEND` (172), `DASHBOARD_URL` (183), `PRODUCTION_DEPLOY_STATUSES` (189), defaults for retries, cooldown, poll, grace, Lambda timeout (191-195), `CLIENT_DISPLAY_NAMES` (318). The comment at `config.py:68-70` states the schedules are in code on purpose and cannot be overridden from `.env` or the UI.

Other configuration files read by the mails: `config/unit_filter.yaml`, `config/alerts_v2.yaml` (through the loaders), `config/alert_followup.yaml` (follow-up, uncommitted).

### 1.5 Environment variables

| Variable | Read in | Effect |
|---|---|---|
| `DEPLOY_STATUS` | `config.py:241-242` | `poc`/`production` = production. Gates the schedulers and the per-alert and fleet sends |
| `MAILING_SCHEDULER_ENABLED` | `config.py:259` | Switch the mail scheduler off in production |
| `MAILING_STATE_DIR` | `config.py:282` | Markers, handled list, fleet records (default `logs/mailing`) |
| `MAILING_RETRY_DELAYS`, `MAILING_MANUAL_COOLDOWN_SECONDS`, `MAILING_SCHEDULER_GRACE_MINUTES` | `config.py:297-315` | Retry waits (weekly summary only), manual cooldown, grace window |
| `LAMBDA_FUNCTION_NAME` | `config.py:236-238` | The mail Lambda ARN (never logged) |
| `SYNC_DATA` | `data_sync.py:35`, `app.py:368` | App-wide switch for the S3 mirror |
| `BUCKET_NAME`, `ACCESS_KEY`, `SECRET_KEY`, `AWS_DEFAULT_REGION` | `s3_downloader.py`, `alert_partition_s3.py`, `alert_followup_s3.py` | S3 access |
| `ALERT_PARTITIONS_TIMES`, `_TIMEZONE`, `_GRACE_MINUTES`, `_TIMEOUT_SECONDS`, `_REFRESH_SOURCE`, `_STATE_DIR`, `_SCHEDULER_ENABLED` | `partition_scheduler.py:120-157` | Partitioner schedule and markers. `ALERT_PARTITIONS_TIMES` also sets the per-alert check times |
| `ALERTS_V2_ENABLED` | `src/data/alerts_v2/config.py` | Overrides `config/alerts_v2.yaml` `enabled` per process |
| `DASHBOARD_DATA_ROOT` | `loaders.py:575`, `scripts/partition_alerts.py:302` | Data root |
| `ALERT_FOLLOWUP_*` | `alert_followup_job.py:93-106` | Follow-up job (uncommitted) |

### 1.6 Where things live

| Item | Location |
|---|---|
| Schedules | Code: `config.py:71-84`, `:149-153`; slots of the per-alert check from env `ALERT_PARTITIONS_TIMES` |
| Recipients | Code: `config.py:23-54`. Scheduled audience: `recipients.scheduled_emails` (`recipients.py:105-117`); the per-alert and fleet mails reuse it (`config.py:115`, `:141`) |
| Sender | Not in this repository: the Lambda decides it (`delivery.py:1-22`). **NOT VERIFIED** which address |
| Send records | `logs/mailing/*.json` (markers), `logs/mailing/high_severity/<client>.json` (handled list), `logs/mailing/fleet_history/*.json` (fleet records) |
| Partitioner run records | `logs/partitions/partitions_<job>_<date>.json` |
| Delivery log (follow-up) | `data/alert_followup/bronze/{client}/deliveries/…` and S3 (`alert_followup_store.record_delivery`, uncommitted) |
| Logs | App logger (`logs/dashboard.log`); one line per attempt `mailing send | …` (`service.py:588-616`), `high-severity alerts check …` (`high_severity_alert.py:521-526`), `fleet mail …` (`fleet_history_job.py:231-242`) |

### 1.7 Tests

`tests/test_mailing.py` (121 tests; schedule guard at `:315-318`, double trigger at `:435`, erratum at `:1200-1240`), `test_mailing_page.py` (80), `test_alert_summary_email.py` (56), `test_alert_summary_prefilter.py` (9), `test_high_severity_alert.py` (53; two workers at `:260`, dead process at `:318`), `test_fleet_history_mail.py` (61; schedule guard at `:115`, no-retry/no-twice at `:195`), `test_partition_scheduler.py` (60), `test_alert_reconciliation.py` (27), `test_unit_filter_mailing.py` (13), `test_alert_partition_consumers.py` (20). `tests/conftest.py` has an autouse guard against real boto3 clients and redirects the follow-up store. The suite was not run for this study.

### 1.8 Containers

See section 4. No container is dedicated to mail: it runs inside the dashboard process.

### 1.9 Duplicated or dead code

| Item | Evidence | Finding |
|---|---|---|
| Three claim/record implementations plus the partitioner's, all the same `O_CREAT | O_EXCL` + atomic-replace pattern | `state.py:32-73`, `high_severity_store.py:82-219`, `fleet_history_store.py:35-77`, `partition_scheduler.py:172-207` | F-17 |
| One-off erratum path with the text of the 25/11 incident | `service.py:528-580`, `alert_summary.py:247-254`; called only by tests | F-16 |
| Daily frequency branch: no client is daily since ticket 05 | `periods.py:18`, `:74-76`, `:167-168`, `alert_summary.py:241` | F-15 |
| Stale docstring "Emin and Capstone fire at the same minute" | `data_sync.py:8-9` (they are 08:30 and 12:30) | F-15 |
| Three near-identical scheduler loops (`tick`, `tick_high_severity`, `tick_fleet_history`) and a fourth in the partitioner | `scheduler.py:56-120`, `partition_scheduler.py:428-445` | F-17 |

---

## 2. Status of each service

### 2.1 Summary

| # | Service | Required behaviour (fixed input) | Status in code | Main gaps |
|---|---|---|---|---|
| 1 | Weekly summary of alerts | One mail per client per week for CDA, EMIN, Capstone; send day and hour configurable per client | **Partial.** Works for Capstone and EMIN; CDA missing; day and hour fixed in code | F-01, F-03, F-04, F-05, F-06 |
| 2 | Per-alert mail (EMIN) | One mail per alert, eligible if age ≤ 24 h; explanation, causes, main visualization | **Missing as specified.** A different per-alert mail exists and is in `origin/main`: one mail per `severity = high` alert, no age limit, no visualization | F-08 to F-13 |
| 3 | Análisis histórico de flota mails (EMIN) | Monday most critical units; Thursday change on those units | **Works in code** on the cumulative scale (2026-12-17 spec); production state **NOT VERIFIED** | F-26, F-28 |
| — | Delivery log (follow-up) | Record after each successful send | **Partial, uncommitted.** Weekly summary, manual, erratum and per-alert mails write it; fleet mails do not | F-26, F-32 |

### 2.2 Service 1 — Weekly summary of alerts

| Aspect | Today |
|---|---|
| Status | Works for Capstone (Wed 08:30) and EMIN (Wed 12:30). No CDA schedule, recipients or display name (`config.py:23-41`, `:71-84`, `:318`) |
| Schedule | `MAILING_SCHEDULES`, fixed in code and guarded by `tests/test_mailing.py:315-318`. Period = the previous complete Mon-Sun week (`periods.py:66-80`) |
| Gate | 1) Claim marker (`service.py:459`). 2) Partitioner gate for clients in `MAILING_PARTITION_DEPENDENCY` (`service.py:465-472` → `partition_scheduler.partition_run_problem`). 3) Pre-send S3 mirror (`service.py:475`). 4) Capstone only: the period must hold at least one alert (`service.py:478-484`, `config.py:100`). A gate failure records `failed`, logs an error, no retry |
| Data source | Weekly Parquet partitions through `load_alerts_for_scope` → `prepare_alert_rows` → `filter_prepared_rows` (`alert_summary.py:112-173`); the unit filter for mail (`alert_summary.py:187-209`). Follows the Alerts V2 switch (F-13) |
| Recipients | `recipients.scheduled_emails`: all Coddi Técnico, plus client and Gerencia contacts flagged `send_email`, except EMIN which gets Técnico only (`config.py:106`, F-04) |
| Send record | Marker `scheduled_<client>_<date>.json` (`sending` → `sent`/`failed` + detail) and the log line with a data summary (`service.py:588-627`) |
| Never twice | Marker claimed with `O_EXCL` before anything (`state.py:32-53`); in-process set avoids re-starting inside the grace window (`scheduler.py:62-64`). Covered by `test_scheduled_run_triggered_twice_sends_once` |
| Failure handling | Build or delivery failure retried 3 times (30 s, 120 s, 300 s) (`service.py:487-513`). A delivery timeout is retried too, although the transport warns a timed-out invoke may have sent (`delivery.py:16-17`): possible duplicate (F-06) |
| Manual send | Admin screen, any environment, any registry contact of the client, Técnico locked in, custom subject and period (`service.py:240-303`); not tied to the marker (F-25) |
| Known defects | F-03, F-05, F-06, F-13, F-14, F-15, F-16 |

### 2.3 Service 2 — Per-alert mail

| Aspect | Today (`high_severity_alert.py`) |
|---|---|
| Status | The required mail (age ≤ 24 h, explanation + causes + visualization) is **not implemented**. What exists, in `origin/main` since 2026-12-09, is "one mail per high-severity alert": eligibility is `severity == high` (`config.py:124-125`) and the alert's date "plays no part" (`high_severity_alert.py:23-25`). Whether it runs in production is **NOT VERIFIED** (F-37) |
| Schedule | Four checks a day, 30 min after each partitioner slot (`due_checks`, `:289-303`) |
| Gate | Production only (`:506-509`); claim per `(client, date, slot)` (`:510-513`); partitioner gate with the same rule as the summary (`:306-311`, `:426-433`); pre-send S3 mirror keyed per slot (`:435`) |
| Data read | Whole alert history of the client (`load_alerts`, `:324-339`), then `prepare_alert_rows` for the pending ones (`:367-373`) |
| Eligibility | `severity` folded equals `high`, `FusionID` not blank, not in the handled list, unit allowed by the mail unit filter (`:97-123`, `:342-352`). Single criterion, not a list (F-09). No age limit (F-08) |
| Content | Unit, severity chip "Alta", system with colour dot, event (signals), observed time (`Timestamp` in Santiago), `mensaje_ia` as published, button to `/monitoring/alerts?alert=<FusionID>` (`:154-258`). No chart; the transport carries HTML only (F-12) |
| Recipients | `recipients.scheduled_emails("emin")` = Coddi Técnico only today (F-04) |
| Send record | Slot marker + per-client handled list (`baseline`/`sending`/`sent`, `high_severity_store.py`) |
| Never twice | `begin_send` under a file lock before sending (`high_severity_store.py:185-196`); first activation baselines the existing high alerts without mailing (`:455-463`); a `sending` entry left by a dead process is never re-mailed and is reported (`high_severity_store.py:222-239`) |
| Failure handling | A gated or failed check leaves alerts pending for the next check. A transport failure, including a timeout, **releases** the claim and the alert is re-sent at the next check (`:400-407`): possible duplicate (F-07) |
| Known defects | F-07, F-08, F-09, F-12, F-13 (V2 switch: ids change, 347 high alerts would look new), F-24, F-27 |

### 2.4 Service 3 — Análisis histórico de flota mails

| Aspect | Today (`fleet_history_job.py`) |
|---|---|
| Status | Implemented on the cumulative condition-model scale (commit `ecd11a1`, 2026-12-17). Production state **NOT VERIFIED** |
| Schedule | Probe Mon 08:00 (sends nothing), Problemas críticos Mon 16:30, Evolución Thu 18:00 (`config.py:149-153`), guarded by `tests/test_fleet_history_mail.py:115` |
| Gate | Production only (`:291-294`); claim per `(kind, client, date)` (`:295-297`); pre-send mirror (`:311`); the week package of reference day E (send date − 1) must exist, be valid and have cut = E (`resolve_reference`, `:154-171`). No partitioner gate: these mails read no alerts |
| Data read | `emin_historical.load_week_package(<ISO week of E>)`, uncached; per unit `current.points`, `current.level`, `previous_average` |
| Eligibility | Monday: units whose `current.level` is critical. Thursday: abnormal units vs the Monday snapshot (`resolve_baseline`, `:179-209`; fallback `recent_cutoffs`) |
| Recipients | `recipients.scheduled_emails("emin")` = Coddi Técnico only (spec decision 3) |
| Send record | `fleet_history_store` record: status `running`/`ok`/`failed`/`gated`, reference and baseline day, run, `published_at`, `source_freshness`, `evidence_as_of`, counts, Monday snapshot, `sent_at` (`:332-347`) |
| Never twice | `O_EXCL` claim before sending; no retry (`fleet_history_store.py:42-53`) |
| Failure handling | `gated` or `failed`, error logged, no retry. Thursday falls back to `recent_cutoffs` when no Monday mail was sent |
| Known defects / risks | No follow-up delivery record (F-26). Thursday 18:00 can be gated when the Wednesday-cut run is published after 18:00 (F-28) |

### 2.5 Delivery log of "Seguimiento de alertas"

Exists in the working tree only (uncommitted): `service._record_followup` (`service.py:199-216`) after a successful scheduled, manual or erratum summary, and `high_severity_alert._record_followup` (`:355-364`). Stores unit and alert ids, never addresses. Fleet mails write nothing (F-26).

### 2.6 Spec-versus-code tables

Legend: **Impl.** implemented · **Partly** partly implemented · **Not** not implemented · **Differs** implemented differently · **Superseded** replaced by a later spec.

#### 2.6.1 `spec_alerts_v1_partition_schedule.md` (reconstructed, see section 0)

| Point | Status | Evidence |
|---|---|---|
| Partitioner runs inside the app, no separate container | Impl. | `app.py:321-326`; `docker-compose.yml` note |
| Four slots a day, 08:00/12:00/16:00/20:00 America/Santiago, env-configurable | Impl. | `partition_scheduler.py:78`, `:120-141` |
| Every client with a `consolidated_alerts.csv`, discovered by the script | Impl. | `partition_scheduler.py:12-15`, `:274-287` |
| Source CSV refreshed from S3 before each run | Impl. | `--refresh-source`, `partition_scheduler.py:283-284` |
| Content reconciliation CSV vs partitions, repair, S3 verify | Impl. | `scripts/partition_alerts.py`, result file merged at `partition_scheduler.py:316-329` |
| One run per slot across workers and restarts (marker) | Impl. | `partition_scheduler.py:172-187` |
| Production only; switch to turn off | Impl. | `partition_scheduler.py:144-150` |
| Run status `running` → `ok`/`failed` with per-client result | Impl. | `partition_scheduler.py:190-207`, `:332-379` |
| Mail gate: newest slot at or before send time must be `ok` and the client complete (local + S3) | Partly | `partition_run_problem`, `:232-257`. The run is `failed` when **any** client is incomplete (`:356-367`), so one client blocks every client's mail (F-05) |
| No retry; failure waits for next slot | Impl. | `partition_scheduler.py:36-40` |
| EMIN mail 12:30, Capstone 08:30 | Impl. | `config.py:79`, `:83` |
| Telemetry partitions guarded like alerts | **NOT VERIFIED** | Not read for this study (mail does not read telemetry) |

#### 2.6.2 `spec_alerts_v1_high_severity_mail.md` (via `05_high_severity_alert_email.md`)

| Point | Status | Evidence |
|---|---|---|
| One mail per alert with `severity = high`, never grouped, no cap | Impl. | `high_severity_alert.py:117-123`, `:367-418` |
| After every partitioner slot (+30 min) | Impl. | `:282-303` |
| Same partitioner gate as the summary | Impl. (inherits F-05) | `:306-311` |
| Whole history read; eligibility independent of date | Impl. | `:23-25`, `:324-339`. Conflicts with the new 24 h rule (F-08) |
| Baseline on first activation, only after a successful read with the column | Impl. | `:454-463` |
| Never twice: claim before send, `sent` only on transport acceptance | Partly | `high_severity_store.py:185-219`. A timeout releases the claim (F-07) |
| Dead-process `sending` never re-mailed, reported | Impl. | `high_severity_store.py:222-239`, `:464-469` |
| Recipients = weekly summary's | Impl. | `:371` |
| Production only (scheduler and `run_check`) | Impl. | `:506-509` |
| Per-client switch, off by default, EMIN on | Impl. | `config.py:116` |
| Missing column → error every check, nothing sent | Impl. | `:444-452` |
| Unit filter respected (and baselined) | Impl. | `:342-352` |
| Handled list survives the S3 → EFS refresh and is visible to all machines | Partly | Outside `data/` (`high_severity_store.py:70-71`); sharing and persistence across deploys **NOT VERIFIED** (F-18) |
| "Alerts V2 carries no `severity`" (engineering check 4) | Differs | V2 frame now maps `severity` (`src/data/alerts_v2/frame.py:112`); V2 values **NOT VERIFIED** (F-34) |

#### 2.6.3 `spec_mailing_problemas_criticos_evolucion.md` (v1.1, 2026-12-09)

| Point | Status | Evidence |
|---|---|---|
| 1.1 Monday 08:00, Thursday 18:00, guard test | Differs / Superseded | Monday 16:30 by `spec_historial_flota_condition_model_answers.md` 6.7 and decision 2; Thursday 18:00 kept (`config.py:149-153`) |
| 1.2-1.5 Reference day = latest daily object; gate on daily object; baseline re-read | Superseded | By condition-model spec 6.1, 6.2, 6.6 (see 2.6.4) |
| 1.6 Record per check, one worker per slot | Impl. | `fleet_history_store.py` |
| 1.7 Manual send, same rules, reason shown | Impl. | `service.py:311-380` |
| 2.1 Critical = 29+ daily points | Superseded | By 6.3 (`current.level`) |
| 2.2 Scatter as embedded PNG, 1200 px, `alt` text | Differs | HTML table grid, no image (`fleet_scatter_html.py`); user decision 2026-12-09 because the transport has no attachments (F-12). `alt` parameter exists (`fleet_mail.py:152-162`) |
| 2.3 Dates `dd-mm-aaaa` + `evidence_as_of` | Impl. | `fleet_history.py:343-361` |
| 2.4 Button to the dashboard root, URL from configuration | Partly | `config.fleet_history_button_url()` from `DASHBOARD_URL`, a code constant (`config.py:183`) |
| 2.5 Footer with `tds@coddi.ai` mailto | Impl. | `fleet_mail.py:111-116` |
| 2.6 E-mail-safe layout, escaping, i18n | Impl. (rendering in real clients **NOT VERIFIED**) | `fleet_mail.py`, templates |
| 3 and 4 Content of both mails | Impl., with 6.4-6.5 changes | `fleet_mail.py:187-332` |
| 5.1 Recipients = EMIN weekly summary's (Técnico) | Impl. | `fleet_history_job.py:315` |
| 5.2 Send record fields, survives refresh, visible to all machines | Partly | Fields present; persistence **NOT VERIFIED** (F-18) |
| 5.3 Sent only after transport acceptance; never twice; no retry | Impl. | `fleet_history_job.py:316-324` |
| 6 Per-client switch, default off, EMIN on | Impl. | `config.py:143` |
| 7 Logging of each check | Impl. | `fleet_history_job.py:231-242` |

#### 2.6.4 `spec_historial_flota_condition_model_answers.md`, change 6

| Point | Status | Evidence |
|---|---|---|
| 6.1 Reference day E; uncached package read; x, level, y from `condition_model.rows[]` | Impl. | `fleet_history_job.py:154-171`; `emin_historical.load_week_package` "NOT cached" |
| 6.2 Gate cut == E and valid model; error with expected day, cut, run | Impl. | `:140-171` |
| 6.3 Critical = `current.level`; bands from `condition_model.bands` | Impl. | `fleet_history.py:148-176` |
| 6.4 Evidence flags removed; null points = sin evidencia | Impl. | `fleet_history.py`, `fleet_mail.py` |
| 6.5 Table columns, "Vigencia de las fuentes", "Semana parcial" | Impl. | `fleet_mail.py:122-138` |
| 6.6 Monday snapshot; Thursday baseline = snapshot; `baseline_drift` log; fallback via `recent_cutoffs` | Impl. | `fleet_history_job.py:179-209`, `:345` |
| 6.7 Monday 16:30, footer hour from constant, Monday 08:00 probe | Impl. | `config.py:149-153`, `fleet_mail.py:106-116`, `fleet_history_job.py:245-268` |
| 6.8 Record adds `published_at`, `source_freshness` | Impl. | `fleet_history_job.py:337-338` |

#### 2.6.5 `spec_seguimiento_alertas.md` §3.3 delivery log (and related checks)

| Point | Status | Evidence |
|---|---|---|
| Record after each successful send | Partly | Summary (scheduled, manual, erratum) and per-alert: yes. Fleet mails: no (F-26) |
| Hook at the shared delivery call site | Differs | Hooks are per sender (`service.py:199-216`, `high_severity_alert.py:355-364`), not in `delivery.py` |
| Write failure logged, never fails or retries the mail | Impl. | `alert_followup_store.py:387-400` |
| Unit and alert ids only, no addresses | Impl. | `alert_summary.followup_items` (`:396-403`) |
| Item job at slot + 20 min, gated on the partitioner | Differs | Hourly 08:15-17:15 Mon-Fri (`alert_followup_job.py`), ridden on the partitioner scheduler (`partition_scheduler.py:413-466`) |
| Alert id stability V1 vs V2 (check 5) | Gap | Ids change `F-…`/`CAP-…` → `al_…` when V2 is on (`data_study_final.md` §9) (F-13) |
| Records reach production storage | **NOT VERIFIED** | S3-first write under the mirrored data root; uncommitted (F-32) |

#### 2.6.6 Scope B specs — `spec_4_alerts_v2_release.md` and `spec_alerts_v2_dashboard.md` (via spec 2 and `data_study_final.md`), mail-relevant points only

| Point | Status | Evidence |
|---|---|---|
| Keep `enabled: false` until A-1, A-2, B-1 to B-4 are done (spec 4) | Differs in working copy | Committed `false`; working copy `true` (`config/alerts_v2.yaml:13`, uncommitted) (F-13) |
| One global switch, no per-client switch | Impl. | `config/alerts_v2.yaml:9-12` |
| Shared consumers follow the switch (weekly summary, per-alert mail) | Impl. | `loaders.py:560-611`; `data_study_final.md` §5 |
| B-5 gate: per-alert handled list needs a V2 baseline before the switch | Not | No code; flagged in `data_study_final.md` §9 |
| Links in sent mails (`?alert=<old id>`) keep working after the switch | Not | `data_study_final.md` §9 |
| Partitioner certifies the data the mails read | Not for V2 | V2 packages are published by the alerts pipeline and arrive through the S3 mirror; the partitioner gate still certifies V1 partitions (F-13) |

---

## 3. Coupling with the alert partitioner

### 3.1 How the alert mails read the partitioner today

1. The mail computes its check time: send time for the summary, slot + 30 min for the per-alert check.
2. `partition_scheduler.latest_slot_before(check_time)` picks the newest slot at or before it **from the current `ALERT_PARTITIONS_TIMES`** (`:225-229`).
3. It reads `logs/partitions/partitions_partition_HHMM_<date>.json` (`:244`).
4. Not found → "did not run"; `failed` → "failed (exit status)"; not `ok` → "not finished"; client record missing or not `complete`/`repaired` with `s3 == ok` → "not complete" (`:232-257`).
5. Any problem → the mail records `failed` with the reason; no retry.

The run's per-client result comes from the script's `--result-file`, merged into the marker and then deleted (`:316-329`). The run is `ok` only if the exit code is 0 **and every client** is complete (`:356-367`).

### 3.2 What is shared

| Shared thing | Detail |
|---|---|
| Process | Both schedulers are threads of the dashboard process, started at import (`app.py:309-326`). The partitioner work itself is a subprocess |
| Scheduler pattern | Same poll/grace/marker design, separate threads |
| Configuration module | The partitioner imports `src.mailing.config` for `get_env`, `env_flag`, `is_production` (`partition_scheduler.py:59`) (F-22) |
| Production rule | Same `DEPLOY_STATUS` rule |
| Schedule | The per-alert check times are derived from `ALERT_PARTITIONS_TIMES` (`high_severity_alert.py:299`) (F-24) |
| Markers | Mail reads partitioner markers in `logs/partitions`; mail markers in `logs/mailing`. Different env vars (`ALERT_PARTITIONS_STATE_DIR`, `MAILING_STATE_DIR`), same parent `logs/` |
| Lock files | Partitioner: in-process `_RUN_LOCK` only. Mail: handled-list `.lock` file. No cross-process lock between partitioner and mail |
| Data folder | Partitioner writes `data/alerts/golden/{client}/{week}/file.parquet`; mails read them. The mail's pre-send refresh runs the full S3 mirror, which deletes local files S3 lacks (`data_sync.py:38-42` → `s3_downloader.py:236-245`) (F-14) |
| S3 | Partitioner uploads partitions and verifies S3 (`s3 == ok` in the result); mails rely on that by reading the mirror |
| EFS | `Dockerfile.app:16` says data is mounted at runtime (EFS/S3 sync). Whether `logs/` is on EFS, and shared, is **NOT VERIFIED** (F-18) |
| Main and dev machines | Both use the same bucket and prefix defaults. Only production schedules run; dev runs nothing on schedule. Whether main and dev share a `logs/` volume is **NOT VERIFIED** |
| Follow-up job | Rides the partitioner scheduler (uncommitted) |

### 3.3 What breaks if they run in separate containers

| Separation | Breaks | Why |
|---|---|---|
| Mailing in its own container, partitioner stays in the dashboard | Gate unless both mount the same `logs/partitions` | Markers are local files; the S3 mirror does not carry `logs/` |
| | Per-alert check schedule | Needs the same `ALERT_PARTITIONS_TIMES` in both containers |
| | Alert reading | The mail would need the partitions on its own disk: either the same EFS `data/` or its own mirror. Its own mirror would then delete the dashboard's local-only files only if it shares the volume (F-14) |
| | Imports | Mail code imports dashboard UI modules and `config.users` (F-23); the image must contain them |
| | Manual send | The admin screen calls `src.mailing` in-process; it would need an API to the mail container |
| Partitioner in its own container, mailing stays | Gate, same as above | Markers must be visible to the dashboard |
| | Startup ordering | The partitioner's `--refresh-source` and the dashboard's mirror may run at the same time on a shared volume; the mirror deletes partitions not yet uploaded (F-14) |
| | Configuration import | The partitioner imports `src.mailing.config` (F-22) |
| Both separate | All of the above | Plus two schedulers that must agree on the time zone and slot list |

---

## 4. Containers and runtime

### 4.1 Current setup

| Item | Detail |
|---|---|
| `Dockerfile.app` | "ECS Fargate service: dashboard". Python 3.11-slim, `COPY . ./`, `RUN mkdir -p logs`, `CMD python dashboard/app.py`. Runs the `__main__` branch: S3 mirror, fleet-status catch-up, hour-meter scheduler, then `app.run` (Flask server, one process). Mail and partitioner schedulers start at import |
| `Dockerfile.api` | Campbell AI FastAPI service (the "chatbot" container). No mail code |
| `Dockerfile` (root) | `gunicorn dashboard.app:server`, 1 worker, 8 threads. With gunicorn the `__main__` branch never runs, so there is no startup mirror. Which image production uses is **NOT VERIFIED**; the comments point to `Dockerfile.app` (F-21) |
| `docker-compose.yml` | Local development only. Mounts `./data` read-only, `./logs`, `./config`, `./src`, `./dashboard`. States that the partitioner and mails run only with `DEPLOY_STATUS=POC/production`, never in compose |
| `.dockerignore` | Excludes `data/` and `logs/`: the image ships an empty `logs/` |
| Shared storage | Data: S3 → local mirror at startup (and before scheduled mails), EFS per the Dockerfile comment. `logs/`: local mount in compose; production mount **NOT VERIFIED** (F-18) |
| Startup order | Module import starts the mail and partitioner schedulers **before** the `__main__` startup mirror (`app.py:309-326` vs `:368-387`). A slot due during the first minutes after a deploy could read pre-mirror data (F-21) |

### 4.2 Imports from the mailing code into the rest of the codebase

| Mailing module | Imports | Kind |
|---|---|---|
| `alert_summary.py` | `dashboard.components.alerts_report.{filter_prepared_rows, prepare_alert_rows}`, `dashboard.components.alerts_charts.system_color`, `src.data.loaders.{client_has_alert_partitions, load_alerts_for_scope, latest_alert_timestamp}`, `src.data.unit_filter`, `src.i18n.forced_language`, `src.utils.date_utils.to_utc_naive` | Dashboard UI components, loaders, filter, i18n |
| `high_severity_alert.py` | `dashboard.components.alerts_report.prepare_alert_rows`, `dashboard.components.alerts_charts.{NO_SIGNAL_KEY, system_color}`, `src.data.partition_scheduler`, `src.data.loaders`, `src.data.unit_filter`, `src.data.alert_followup_store`, `src.i18n.{forced_language, t}`, `src.utils.date_utils.to_local_naive` | Same, plus partitioner and follow-up |
| `service.py` | `config.users.is_admin`, `dashboard.auth.resolve_authenticated_username`, `src.data.partition_scheduler`, `src.data.alert_followup_store` | Auth, partitioner, follow-up |
| `fleet_history_job.py` | `src.data.emin_historical` | Loader |
| `fleet_history.py`, `fleet_mail.py`, `fleet_scatter_html.py` | `shared.risk_thresholds`, `shared.severity`, `src.i18n` | Shared thresholds, i18n |
| `data_sync.py` | `src.data.s3_downloader.main` | Mirror |
| all | `src.utils.logger` | Logging |

Reverse direction: `src/data/partition_scheduler.py`, `alert_followup_job.py`, `alert_followup_s3.py`, `alert_followup_store.py`, `hourmeter_scheduler.py`, `ai_evaluation_store.py` import `src.mailing.config` for environment helpers (F-22).

`prepare_alert_rows` pulls in the dashboard component layer and the translation catalogs; `load_alerts_for_scope` pulls in `config/alerts_v2.yaml`, the V2 readers and EMIN maintenance enrichment.

### 4.3 What would have to be extracted to run standalone

**Mailing standalone:**
1. Environment helpers out of `src/mailing/config.py` into a neutral module (F-22).
2. The alert row preparation used by mail (`prepare_alert_rows`, `filter_prepared_rows`, `system_color`, `NO_SIGNAL_KEY`) out of `dashboard/components/` into a data or shared module, or the mail image carries the dashboard package (F-23).
3. Loaders (`src/data/loaders.py` and dependencies), unit filter, follow-up store, EMIN historical loader, `shared/`, `src/i18n` and catalogs.
4. Admin check (`config.users`, `dashboard.auth`) replaced by the mail service's own access check.
5. Access to: partitioner markers, partitions (`data/`), `logs/mailing` state, the Lambda (IAM `lambda:InvokeFunction` cross-account), S3 read.

**Partitioner standalone:** `src/data/partition_scheduler.py` (minus the fleet-status and follow-up jobs it also schedules), `scripts/partition_alerts.py`, `src/data/alert_partition_*.py`, environment helpers (F-22), S3 Put/Delete on the partitions prefix, and a marker location readable by the mail.

---

## 5. Data scopes

### 5.1 Scope A — Alerts V1 (`consolidated_alerts.csv`)

**Path.** The CSV is never read by the mails. The partitioner turns it into `data/alerts/golden/{client}/{week}/file.parquet` plus `_alert_index.parquet`; the mails read those through `load_alerts_for_scope` (`loaders.py:601-627`), which normalises `Timestamp` with `to_utc_naive` (`loaders.py:514`).

**Columns per client (local CSV headers, 2026-12-21):**

| Client | Columns |
|---|---|
| Capstone | `FusionID, TelemetryID, TribologyID, Timestamp, UnitId, Trigger_type, Trigger_Var, mensaje_ia, sistema, subsistema, componente, SourceType, mensaje_ia_eng` |
| CDA | `mensaje_ia, TribologyID, SourceType, subsistema, UnitId, Trigger_type, FusionID, Timestamp, Trigger_Var, sistema, Semana_Resumen_Mantencion, componente, TelemetryID, mensaje_ia_eng` |
| EMIN | `FusionID, TelemetryID, TribologyID, Semana_Resumen_Mantencion, Timestamp, UnitId, Trigger_type, Trigger_Var, mensaje_ia, sistema, subsistema, componente, SourceType, Marca, mapping_source, mensaje_ia_generado, dominio, grupo_evento, severity` |

**Fields the mails read:**

| Field | Weekly summary | Per-alert mail |
|---|---|---|
| `FusionID` | id in the follow-up log | identity, handled list, deep link |
| `Timestamp` | period filter (Chile days), date column | order, "Observada" row |
| `UnitId` | ranking, unit filter | subject, unit filter |
| `sistema` / `system_display` | system split and colour | system row and colour |
| `componente` / `component_display` | featured alerts | — |
| `source_display`, `Trigger_type` | source chip, "Mixto" flag | — |
| `diagnosis_display` | featured alerts | — |
| `signal_key` / `signal_display` (derived from `Trigger_Var`) | — | event row |
| `mensaje_ia` | — | diagnosis block |
| `severity` (EMIN only) | — | eligibility |

**The field that defines when an alert was created.** There is **no creation-time field** in Alerts V1 (F-10).

- The only time field is **`Timestamp`**. Every consumer treats it as the alert's instant: the summary's period filter, the per-alert mail's "Observada" row (`high_severity_alert.py:161-164`), and V2 maps `first_observed_at` onto it (`alerts_v2/frame.py:13`, `:103`). It is the time of the triggering observation, not the time the alert row was produced.
- **Timezone.** Capstone: ISO with an explicit offset (`2026-02-17T19:03:00+00:00`). EMIN: naive (`2025-01-01 16:52:31`). CDA: naive (header only checked). The loader treats a naive value as **UTC** (`date_utils.py:28-58`, default `source_tz="UTC"`); display converts to America/Santiago. That EMIN's and CDA's naive values really are UTC at the source is **NOT VERIFIED**.
- `documentation/alerts/alerts_data_contracts.md:77` names a column `Fecha` "Alert generation timestamp". No CSV has `Fecha`: the contract does not match the data (F-10).

**How old an EMIN alert is when it reaches the platform (F-11).** Measured on the 42 EMIN CSV versions kept locally as `consolidated_alerts_previo_<UTC stamp>.csv` (2026-11-02 to 2026-12-21). For the 138 alerts whose `Timestamp` is after 2026-11-02 (new alerts, not the late-November re-issue), the age at first appearance, `stamp − Timestamp`:

| Bound | Min | 10th pct | Median | Alerts ≤ 24 h |
|---|---|---|---|---|
| Upper (stamp of the first version holding it) | 30.9 h | 47.4 h | 223.6 h | 0 of 138 |
| Lower (stamp of the version before) | 6.9 h | 25.1 h | 201.6 h | 12 of 138 |

The two bounds exist because whether the file-name stamp marks when that version arrived or when it was replaced is **NOT VERIFIED**. Either way, a 24-hour limit measured from `Timestamp` would make at most about 9% of new EMIN alerts eligible, and probably none. The earlier ticket-05 measurement (median about 53 h, minimum 34 h) agrees. Of the 4 new `high` alerts, none was within 24 h.

### 5.2 Scope B — Alerts V2

**How the dashboard reads V2 today.** `config/alerts_v2.yaml` (`enabled`, global; `ALERTS_V2_ENABLED` overrides per process). When on, every loader in `src/data/loaders.py` delegates to `src/data/alerts_v2/readers.py` (`loaders.py:560-611`), which builds one frame per `alert_id` from the published package `alerts/gold/{client}/alerts_v2` and pre-alerts `alerts/silver/{client}/alerts_v2`, delivered by the S3 mirror. The frame keeps the V1 column names: `FusionID` = `alert_id` (`al_…`), `Timestamp` = `first_observed_at` (UTC naive), plus `last_observed_at`, `alert_date`, `alert_type`, `trigger_source`, `severity`, `priority`, `summary`, AI analysis (`alerts_v2/frame.py:43-112`).

**What differs for a mail.**

| Topic | V1 today | V2 |
|---|---|---|
| Who certifies the data | The partitioner run marker | Nothing in the dashboard; the alerts pipeline publishes a package with a manifest. The partitioner gate does not cover it (F-13) |
| Alert id | `F-…`, `CAP-…` | `al_…`; changes on the switch; handled lists and follow-up keys break (F-13) |
| Creation time | none (`Timestamp` = observation) | `first_observed_at` (observation). A creation or publication time in the package is **NOT VERIFIED** (local V2 folders are empty) |
| Severity | EMIN only (`medium`/`high`) | `severity` for all clients; values **NOT VERIFIED** |
| Content for explanation and causes | `mensaje_ia` | AI analysis (diagnosis, checks), pre-alert rule and limits, evidence tables; EMIN silver pre-alerts mostly missing (`data_study_final.md` §8) |
| Visualization | none in mails | Evidence charts exist on the page only |
| Switch scope | — | Global: turning it on moves both alert mails at once (F-13) |

---

## 6. Findings register

Severity: **Critical** (sends wrong mail to clients or loses send protection now), **High** (blocks a required behaviour or risks duplicate/missing mail), **Medium**, **Low**. Type: defect, risk, duplication, gap, design limitation.

| ID | Description | Evidence | Type | Service | Severity |
|---|---|---|---|---|---|
| F-01 | Schedules are fixed in code; changing a day or hour needs a code change, a deploy and a guard-test edit | `config.py:68-84`, `:145-153`; `tests/test_mailing.py:315-318`; `tests/test_fleet_history_mail.py:115` | Design limitation | 1, 3 | High |
| F-02 | Recipients are hard-coded; Coddi groups are global to all clients and services; the per-alert and fleet mails reuse the summary's audience, so no service can have its own list | `config.py:23-54`, `:115`, `:141`; `recipients.py:105-117` | Design limitation | 1, 2, 3 | High |
| F-03 | CDA has no weekly summary: no schedule, no recipients, no display name. CDA's alerts are stale (local V1 CSV: 152 alerts, newest 2026-07-09; V2 ends 2026-07-16 per `data_study_final.md` §7), so a CDA summary would be empty every week today | `config.py:23-41`, `:71-84`, `:318` | Gap | 1 | High |
| F-04 | EMIN's scheduled mails (all three services) go to Coddi Técnico only; no EMIN contact receives them | `config.py:102-106`; `recipients.py:112-116` | Gap (decision pending) | 1, 2, 3 | Medium |
| F-05 | A partitioner run is `failed` when any client is incomplete, and the gate reads run status before the client: one client's incompleteness blocks every client's alert mails | `partition_scheduler.py:356-367`, `:247-251` | Defect | 1, 2 | High |
| F-06 | The weekly summary retries a delivery that timed out, although a timed-out invoke may have sent: possible duplicate mail | `service.py:492-513`; `delivery.py:16-17`, `:136-141` | Defect | 1 | High |
| F-07 | The per-alert mail releases the claim on any transport failure, including a timeout, so the next check re-sends: possible duplicate | `high_severity_alert.py:400-407`; `high_severity_store.py:210-219` | Defect | 2 | Medium |
| F-08 | The per-alert mail has no age limit; eligibility ignores the date by design | `high_severity_alert.py:23-25`, `:117-123` | Gap | 2 | High |
| F-09 | Per-alert eligibility is one hard-coded criterion (`severity == high`), not an extensible list | `high_severity_alert.py:88-123`; `config.py:124-125` | Design limitation | 2 | Medium |
| F-10 | V1 has no alert creation-time field. `Timestamp` is the observation time; naive for EMIN/CDA (read as UTC), offset for Capstone. The data contract names a `Fecha` column that does not exist | CSV headers (5.1); `date_utils.py:28-58`; `loaders.py:514`; `alerts_data_contracts.md:77` | Gap | 2 | High |
| F-11 | EMIN alerts reach the platform 6.9-30.9 h old at best (median about 200 h); 0-12 of 138 new alerts were within 24 h. A 24 h limit on `Timestamp` would mail almost nothing | Measurement in 5.1 on `data/alerts/golden/emin/consolidated_alerts_previo_*.csv`; arrival semantics of the file stamp **NOT VERIFIED** | Risk | 2 | High |
| F-12 | Per-alert mail has no visualization and no separate causes section; the transport sends HTML only (no attachment, no inline image) | `delivery.py:57-68`; `high_severity_alert.py:206-258`; fleet scatter moved to HTML for the same reason | Gap | 2, 3 | Medium |
| F-13 | Both alert mails read through loaders that follow the global Alerts V2 switch, while the gate certifies V1 partitions. With V2 on: ids change to `al_…`, the per-alert handled list holds V1 ids and up to 347 high EMIN alerts would be mailed at once; old links break. The working copy already has `enabled: true` (committed `false`) | `loaders.py:560-611`; `config/alerts_v2.yaml:13` (uncommitted); `data_study_final.md` §9 | Risk | 1, 2 | Critical if deployed with `enabled: true`; High otherwise |
| F-14 | The pre-send refresh runs the full S3 mirror (delete local files S3 lacks) inside the dashboard container, up to 6 times on some days, and twice in a row at Wed 08:30 (date key vs date+slot key). It mutates the dashboard's data folder; outputs not yet in S3 can be deleted. Effect on the hour-meter outputs **NOT VERIFIED** | `data_sync.py:38-77`; `s3_downloader.py:236-245`; `high_severity_alert.py:435`; `service.py:475` | Risk | 1, 2, 3 | Medium |
| F-15 | Dead daily-frequency branch and a stale docstring | `periods.py:18`, `:74-76`, `:167-168`; `data_sync.py:8-9` | Duplication | 1 | Low |
| F-16 | One-off erratum path with incident-specific text, called only by tests | `service.py:528-580`; `alert_summary.py:247-254` | Duplication (dead code) | 1 | Low |
| F-17 | Four copies of the claim/record pattern and four scheduler loops; temp-file naming differs (`state.py:68` shares one `.tmp` name across processes) | `state.py`, `high_severity_store.py`, `fleet_history_store.py`, `partition_scheduler.py`; `scheduler.py:56-120` | Duplication | all | Low |
| F-18 | All send protection (markers, handled list, fleet records) and the gate's input live under `logs/`, which the image ships empty. Persistence across deploys and sharing between workers/machines depend on a production mount that could not be checked. If `logs/` is not persistent: a deploy inside a grace window can re-send a summary, the per-alert list re-baselines (silently skipping alerts), the Thursday mail loses its Monday snapshot | `config.py:277-284`; `partition_scheduler.py:153-157`; `.dockerignore`; `Dockerfile.app` (`mkdir -p logs`) | Risk, **NOT VERIFIED** | all | High |
| F-19 | At-most-once claims: a crash mid-send leaves `sending`/`running`; recovery is a manual file edit | `state.py:1-9`; `high_severity_store.py:222-239`; `service.py:546-553` | Design limitation | all | Low |
| F-20 | A slot missed by more than 15 minutes is never caught up (a deploy at the wrong time skips that week's summary) | `config.py:194`; `periods.py:183-200`; `fleet_history_job.py:108-122` | Design limitation | all | Medium |
| F-21 | Schedulers start at import, before the startup S3 mirror; the root `Dockerfile` (gunicorn) never runs the startup mirror. Production image **NOT VERIFIED** | `app.py:309-326`, `:368-387`; `Dockerfile` CMD | Risk | all | Low |
| F-22 | `src/mailing/config.py` is also the app-wide environment module; the partitioner and four other data modules import it | `partition_scheduler.py:59`; `alert_followup_job.py:35`; `hourmeter_scheduler.py:35`; others in 4.2 | Design limitation | infra | Medium |
| F-23 | Mail code imports dashboard UI components and auth; it cannot run without the dashboard package | 4.2 | Design limitation | 1, 2, infra | Medium |
| F-24 | Per-alert check times are derived from the partitioner's `ALERT_PARTITIONS_TIMES`; the gate picks the slot from the current setting, not the one in force when the run happened | `high_severity_alert.py:299`; `partition_scheduler.py:225-229` | Design limitation | 2 | Low |
| F-25 | Manual sends (preview and send) work in every environment to any registry contact; only scheduled sends are production-only | `config.py:102-106` comment; `recipients.py:4-6`; `service.py:240-303` (no production check) | Gap vs "production only" (decision) | 1, 3 | Medium |
| F-26 | Fleet mails write no follow-up delivery record (spec acceptance "every mail sent writes a delivery record") | `fleet_history_job.py:271-349`; `service.py:343-380` | Gap | 3 | Low |
| F-27 | The per-alert check reads the whole EMIN history four times a day (about 4 s each, from the feature note) | `high_severity_alert.py:324-339`; `05_high_severity_alert_email.md` | Risk (cost) | 2 | Low |
| F-28 | The Thursday 18:00 mail is gated when the Wednesday-cut run is published after 18:00; there is no Thursday probe to measure it | `fleet_history_job.py:154-171`; `engineering_findings.md`; production timing **NOT VERIFIED** | Risk | 3 | Medium |
| F-29 | One subject for every client and week shape (`[CODDI] Monitoreo de Alertas DD/MM/YYYY`) | `periods.py:56-63` | Design limitation | 1 | Low |
| F-30 | The sender address is decided by the Lambda, outside this repository; it cannot be configured or shown | `delivery.py:1-22` | Gap, **NOT VERIFIED** | all | Low |
| F-31 | No cross-process lock between the partitioner run and the mail's pre-send mirror on the same data folder; overlap only avoided by the 30-minute offset (run timeout is 3600 s) | `partition_scheduler.py:82`, `:264`; `data_sync.py:57` | Risk | 1, 2 | Low |
| F-32 | Follow-up delivery records live under the mirrored data root; they survive the mirror only if written to S3 first. Uncommitted; production path **NOT VERIFIED** | `alert_followup_store.py:387-400`; `s3_downloader.py:236-245` | Risk, **NOT VERIFIED** | delivery log | Low |
| F-33 | Three "Read first" specs are not in the repository; their tables are reconstructed | Section 0 | Gap, **NOT VERIFIED** | — | Low |
| F-34 | The per-alert feature note says V2 carries no `severity`; the V2 frame now maps it. V2 severity values unknown | `05_high_severity_alert_email.md` check 4; `alerts_v2/frame.py:112` | Gap (stale doc), **NOT VERIFIED** | 2 | Low |
| F-35 | Production state could not be read: deployed commit, whether the per-alert and fleet mails run, contents of `logs/mailing` and `logs/partitions`, last sends | No production access from this machine | **NOT VERIFIED** | all | Medium |
| F-36 | The admin screen covers preview and manual send only; recipients and settings are read-only and the per-alert mail has no screen | `dashboard/tabs/tab_mailing.py`, `dashboard/callbacks/mailing_callbacks.py` | Gap | all | Medium |
| F-37 | The per-alert mail in `origin/main` ("severity high, any age") differs from the required one ("age ≤ 24 h"); if deployed it already mails Coddi Técnico for every new `high` alert, whatever its age | `git log`: `high_severity_alert.py` added in `380b59f` (2026-12-09), ancestor of `origin/main`; deployment **NOT VERIFIED** | Risk | 2 | Medium |

### 6.1 Items marked NOT VERIFIED, with the reason

| Item | Reason |
|---|---|
| Original text of three "Read first" specs (F-33) | Files absent |
| `logs/` persistence and sharing in production (F-18) | No access to the ECS task definition or EFS |
| Production image, deployed commit, live mails (F-21, F-35, F-37) | No production access |
| Arrival semantics of `consolidated_alerts_previo_<stamp>` (F-11) | The producer's naming rule is not documented |
| EMIN/CDA naive `Timestamp` is UTC at source (F-10) | Not documented by the producer |
| V2 creation/publication time and severity values (5.2, F-34) | Local V2 folders are empty |
| Sender address (F-30) | Set inside the Lambda |
| Hour-meter outputs deleted by the pre-send mirror (F-14) | Not reproduced |
| Fleet Thursday publication timing (F-28) | No Thursday probe records |
| Follow-up S3 path in production (F-32) | Uncommitted code, never deployed |

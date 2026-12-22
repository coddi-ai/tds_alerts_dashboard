# Mailing system — improvement plan

| | |
|---|---|
| **Requirement** | "Mailing system: codebase study and improvement plan" (2026-12-21, v1.0), deliverable 2 |
| **Based on** | `codebase_mailling_study.md` (findings `F-nn`) |
| **Type** | Design only. No code, data, configuration or schedule change; no e-mail sent |
| **Next step** | The requirement owner reviews this plan and answers section 12.5; the implementation specs are written from section 12.6 |

**How to read it.** Every decision cites a finding (`F-nn`) or a part of the requirement (`Req 7` … `Req 12`, `Rule n`, `Context`). Anything beyond the requirement is labelled **Proposal**. Where the plan would change a fixed input of the requirement, it is raised as a decision in 12.5 and not applied. Anything the study marks **NOT VERIFIED** is named where the plan depends on it.

**Terms.**
- *Slot*: one scheduled occurrence of a job (for example "weekly summary, EMIN, week 2026-W52").
- *Claim*: the record created before a send that makes one worker the only sender of a slot or alert.
- *Ledger*: the per-alert record of the per-alert mail (what happened to each alert id).
- *State store*: where claims, ledgers and send records live. *Config store*: where recipients and settings live.

---

## 7. Target architecture

### 7.1 Boundaries of the mailing service

The mailing service owns:

| Owns | Today | Finding |
|---|---|---|
| Scheduling of every mail (weekly summary, per-alert, fleet) | `src/mailing/scheduler.py`, inside the dashboard process | F-01, F-20 |
| Gates (partitioner contract, fleet package gate) | `service.py`, `high_severity_alert.py`, `fleet_history_job.py` | F-05, F-24 |
| Builders and templates of the mails | `src/mailing/` | — |
| Recipients and settings (config store) and the management frontend | Hard-coded in `config.py`; read-only admin screen in the dashboard | F-01, F-02, F-36 |
| Claims, ledgers, send records (state store) | Files under `logs/mailing` | F-17, F-18 |
| Transport client (Lambda) | `delivery.py` | F-06, F-12, F-30 |
| Delivery log writes for "Seguimiento de alertas" | per-sender hooks | F-26 |

The mailing service does **not** own: alert generation, the partitions' layout, the alert pages, the fleet-history producer, or the follow-up item job.

### 7.2 Container

**Proposal.** A new container and ECS service, `mailing`, built from the same repository and requirements as the dashboard image, with its own entry point (a worker process plus the small frontend of section 10). It runs only where `DEPLOY_STATUS` is production (`Rule 8`). It does not serve the dashboard pages.

What it needs: read access to the shared data volume (partitions, fleet-history packages), read/write on the state and config prefixes (section 11), `lambda:InvokeFunction` on the mail Lambda (cross-account, as today), and S3 Put/Delete on the partitions prefix if it hosts the partitioner (7.3).

### 7.3 Where the alert partitioner runs

| | A. Stays in the dashboard | B. Its own container | C. Inside the mailing container |
|---|---|---|---|
| Gate input | Crosses containers (dashboard writes, mailing reads) | Crosses containers | Same container; still written to the contract of section 8 |
| Partitioner tied to | Web process restarts and deploys (a deploy kills a running subprocess) | Its own deploys | Mailing deploys |
| Dashboard web process | Still spawns heavy subprocesses (CSV rebuild, S3 sync) | Freed | Freed |
| Number of schedulers that must agree on slots and time zone | 2 | 2 | 1 (F-24) |
| New infrastructure | None | A third service | The `mailing` service only |
| Who else reads the partitions | Dashboard pages (same container) | Dashboard via shared volume | Dashboard via shared volume |
| Extraction work | Mail code only | Partitioner + mail code | Partitioner + mail code (F-22) |

**Recommendation (Proposal): C, the partitioner runs inside the mailing container.**

Reasons:
1. The alert mails are the partitioner's only hard consumer with a timing contract (`Rule 6`). One scheduler for both removes the slot-list coupling (F-24) and lets the mail start right after its run instead of waiting a fixed 30 minutes.
2. It takes the heavy subprocess out of the web process, which today runs it from a thread started at import (F-21).
3. It adds one service, not two.

Trade-offs:
- A mailing deploy interrupts a partitioner run. Mitigation: runs are idempotent reconciliations and take about 40 s; deploys avoid the slot minutes (12.2).
- The dashboard's partition freshness now depends on the shared data volume. Today the dashboard sees new partitions because the partitioner writes into its own container. This is a **precondition**: both containers must mount the same data volume, or the dashboard must refresh partitions on its own. Whether `data/` is a shared EFS volume in production is **NOT VERIFIED** (F-18, F-35); it is checked in phase 0 (12.2).
- The contract of section 8 is still written as if the two were separate, so moving the partitioner to its own container later (option B) needs no redesign.

Only the alert partition slots move. The other jobs that ride on the same scheduler today stay in the dashboard with their own scheduler instance: the fleet-status build (10:30), the hour-meter scheduler, and the follow-up refresh (F-22).

### 7.4 What remains in the dashboard

- All pages, including Alertas, Seguimiento de alertas (reading the delivery log) and Análisis Histórico de Flota.
- The startup S3 mirror, the fleet-status job, the hour-meter scheduler, the follow-up job.
- `/admin/mailing` becomes a link to the mailing frontend (section 10), or is removed once the frontend has preview and manual send (F-36).
- No mail is scheduled or sent from the dashboard process after cutover.

### 7.5 Code moves the architecture needs

| Move | Why | Finding |
|---|---|---|
| Environment helpers (`get_env`, `env_flag`, `is_production`) out of `src/mailing/config.py` into a neutral module | Five data modules and the partitioner import the mailing config today | F-22 |
| Alert row preparation used by mail (`prepare_alert_rows`, `filter_prepared_rows`, `system_color`, `NO_SIGNAL_KEY`) out of `dashboard/components/` into a shared module both import | Mail must not depend on UI code | F-23 |
| Admin check of manual operations replaced by the frontend's own access rule (section 10.4) | `config.users` / `dashboard.auth` are dashboard internals | F-23 |
| One claim/record module used by every mail and by the partitioner run record | Four copies of the same pattern | F-17 |
| An explicit Scope A data adapter for the alert mails, independent of the Alerts V2 switch | Mails silently follow the global switch | F-13 |

---

## 8. Partitioner synchronization contract

### 8.1 Rule (baseline kept)

For an alert mail of client *K* checked at instant *T* (America/Santiago):

1. Take the **newest partitioner run scheduled at or before T on T's date**, using the slot list **recorded in that day's run records**, not the current environment (F-24).
2. That run must have **finished** (`finished_at` ≤ T).
3. Client *K*'s entry in that run must be **complete**: status `complete` or `repaired`, and S3 verified.
4. Otherwise nothing is sent for *K*, and the reason is logged and recorded in the slot's send record. No retry of the slot (`Req 8`, `Rule 6`).

**Change from today (Proposal, fixes F-05):** a run's overall status no longer decides for every client. A run that finished with *K* complete and another client incomplete lets *K*'s mail go. A run that crashed or did not finish blocks every client, as today.

### 8.2 The run record

Written by the partitioner when a run ends (and when it starts, as `running`). One object per run.

| Field | Meaning |
|---|---|
| `contract` | `partitioner-run.v2` |
| `run_id` | Unique id (slot + date + random) |
| `environment` | `production` (others never write the production prefix) |
| `date`, `slot`, `scheduled_slots` | The run's date and slot, and the full slot list in force that day (F-24) |
| `started_at`, `finished_at` (UTC) | — |
| `status` | `running`, `finished`, `crashed` |
| `exit_code`, `code_version`, `host` | Traceability |
| `clients.{K}.status` | `complete`, `repaired`, `incomplete`, `missing_source` |
| `clients.{K}.s3` | `ok` / `failed` |
| `clients.{K}.source` | Source CSV object version or hash, row count |
| `clients.{K}.index_fingerprint` | Hash of `_alert_index.parquet` as written and verified in S3 |
| `clients.{K}.weeks_written` | Weeks rewritten by the run |

**Where (Proposal):** in the state store of section 11 (S3, a prefix outside the mirrored `MultiTechnique Alerts/` prefix), key `partitioner/production/runs/{date}/{slot}.json`, plus `partitioner/production/clients/{K}/latest.json` pointing to the newest run that ended with *K* complete. During migration the partitioner also keeps writing today's file marker (12.2).

### 8.3 Why it holds across the three hard cases

| Case | How the contract holds |
|---|---|
| **Separate containers** | The record is an S3 object, not a local file. Any container with read access sees the same record. Co-location (7.3, option C) is an optimisation, not a requirement |
| **S3 → EFS refresh** | The record is outside the mirrored prefix, so the refresh never deletes it (the cause of F-14-type losses). Before building, the mail compares the local `_alert_index.parquet` with `index_fingerprint`. If they differ, it pulls the client's partitions written by that run from S3 (additive, no deletes) and compares again; still different means gated, reason "local partitions do not match run {run_id}" |
| **Main and dev machines** | Keys carry the environment. Only the production partitioner writes `partitioner/production/…`; only production mails read it to send (`Rule 8`). **Proposal:** dev IAM gets read-only on the production prefix so a dev process can never forge a record. Dev runs, if any, write `partitioner/development/…` and can only gate dev dry-runs |

### 8.4 Pre-send refresh (replaces the full mirror)

**Proposal (fixes F-14, F-31):** the mail no longer runs the full S3 mirror. It reads the shared data volume, verifies against the run record (8.3), and pulls only the exact objects it needs when they do not match, without deleting anything. The fleet mails do the same for `golden/emin/<week>/latest.json` and its package. The dashboard's own mirror is unchanged.

### 8.5 What is logged on a gate

`mail gate | service=… client=… check_at=… slot_used=… run_id=… run_status=… client_status=… s3=… fingerprint=match|mismatch|n/a | result=pass|gated reason=…`. The same fields are stored in the slot's send record.

---

## 9. Design of the three services

### 9.0 Common model

Every service has the same parts. Each part reads its parameters from the config store (section 11), except those listed as fixed in 10.3.

| Part | Common rule |
|---|---|
| Schedule | Evaluated every 30 s in America/Santiago, as today. A slot is due from its time until the grace window ends (15 min). Catching up a missed slot is optional (`Optional considerations`; F-20) |
| Gate | Service-specific (below). A gated slot records `gated` with the reason |
| Claim | Created in the state store **before** sending, with a conditional create (exactly one creator across processes, containers and machines; F-18) |
| Transport outcome | `accepted` (Lambda confirmed) → `sent`. `rejected` (Lambda answered "no", or no recipients) → `failed`, may retry. `unknown` (timeout or connection lost after the request left) → `unknown`, **never retried automatically**; logged as an error for a person to check (fixes F-06, F-07) |
| Send record | One per slot (or per alert), with gate result, run used, recipients count (no addresses in logs beyond today's practice), outcome, times |
| Delivery log | After every `sent`, a "Seguimiento de alertas" record, for **all** services (fixes F-26) |
| Production only | Scheduler and sender refuse to run outside production (`Rule 8`) |

### 9.1 Weekly summary (CDA, EMIN, Capstone)

| Part | Design |
|---|---|
| Schedule model | Per client: `enabled`, `weekday`, `time` (HH:MM). Period fixed: the last complete Monday-Sunday week before the send date, as today (`periods.compute_period`) |
| Seed values (unchanged behaviour) | Capstone Wednesday 08:30 enabled; EMIN Wednesday 12:30 enabled; **CDA Wednesday 08:30 present but disabled** until decision D-4 (F-03: CDA data ends 2026-07-09) |
| Gate | Section 8 rule at the send time. Then, for clients with `require_alerts` (seed: Capstone only), at least one alert in the period, as today (`service.alerts_generated_problem`) |
| Data read | Scope A adapter (7.5): V1 partitions for the period, same preparation as the Alertas page, unit filter for mail. Never follows the Alerts V2 switch (F-13) |
| Eligibility | All alerts of the period after the mail unit filter (unchanged) |
| Recipients | From the config store, list `weekly_summary / {client}` (section 10). Seed = today's resolution, including EMIN technical-only (F-04, decision D-5) |
| Never twice | Claim key `weekly_summary / {client} / {ISO week of the period}` instead of the send date. **Proposal:** with a configurable day, a key by date would let a mail go twice in one week if the day is moved after a send (Wednesday sent, then moved to Friday). With the week key it cannot |
| Send record | Claim object: status, period, run used, gate result, counts (`alerts_loaded`, `alerts_after_filters`, units), attempt history, outcome |
| Failure handling | Build failure: retried with the current waits (30 s, 120 s, 300 s). Transport `rejected`: retried with the same waits. Transport `unknown`: not retried (F-06). Gate failure: no retry, as today |
| Manual send | Moves to the frontend; same validation as today. Production-only question is decision D-6 (F-25) |

**How the schedule guard tests change.** Today `tests/test_mailing.py:315-318` asserts the code constants (F-01). After the change:
1. A test asserts that the **seed file** of the config store holds exactly today's values (Capstone Wed 08:30, EMIN Wed 12:30, CDA disabled), so a test schedule cannot be committed by accident.
2. Schema tests: weekday in the seven names, time `HH:MM`, one schedule per client, unknown clients refused.
3. Scheduling tests run on a config object, not constants: due/not due at the edges of the grace window, across the September and April DST changes, after moving the day mid-week (week key prevents a second send).
4. A test that the production config cannot be loaded from a local file on a production machine (only from the config store).

### 9.2 Per-alert mail (EMIN)

#### 9.2.1 Schedule, gate, data read

| Part | Design |
|---|---|
| Schedule | One check right after each partitioner run finishes for the client, and in any case at slot + 30 min (today's offset) if the run-finished trigger was missed. With option C (7.3) the trigger is in-process; the slot + 30 fallback keeps it working with option B |
| Gate | Section 8 rule. Gated → no alert is read or sent in that check |
| Data read | Scope A adapter: only the alerts written or changed since the previous **passed** check, plus those still `pending` in the ledger, not the whole history (F-27) |

#### 9.2.2 Eligibility (extensible list)

Eligibility is an ordered list of criteria, all of which must pass (logical AND). Each criterion has a name, parameters and a result with a reason, recorded in the ledger.

| Order | Criterion | Parameters (seed) | Editable |
|---|---|---|---|
| 1 | `max_age` | 24 hours, measured from the creation time (9.2.3) | **No.** Always first, cannot be removed, raised, or disabled (`Rule 7`) |
| 2 | `not_already_mailed` | — | No (the ledger) |
| 3 | `unit_visible_for_mail` | the temporary unit filter | No (follows `config/unit_filter.yaml`) |
| 4+ | Added criteria | for example `severity_in: [high]`, `system_in`, `trigger_type_in` | Yes, per client (frontend). Each new criterion type is code + a schema entry; adding an instance of an existing type is configuration |

"Additional criteria only narrow or extend the list" (`Rule 7`) is read here as: they are added to or removed from the list after the fixed ones. The fixed criteria cannot be bypassed by any configuration.

#### 9.2.3 Creation time

The study found that Alerts V1 has **no creation-time field** (F-10). `Timestamp` is the observation time, and EMIN alerts reach the platform already 6.9 to 30.9 hours old at best (F-11): measured from `Timestamp`, a 24-hour limit would mail between none and about 9% of new EMIN alerts. This is decision **D-1**:

| Option | Age measured from | Effect |
|---|---|---|
| a | `Timestamp` (observation) | Literal, available now. Few or no mails (F-11) |
| b | `first_seen_at`: when the alert id first appeared in a complete partitioner run, recorded by the partitioner in its index | Measures age on the platform. Available after one change to the partitioner (out of scope of this requirement, so it is planned work, WB-16). Needs a re-issue guard (below) |
| c | A `created_at` column published by the alerts pipeline | Cleanest; depends on the producer |

**Recommended default: c, with b as the interim definition until the producer publishes it.** The 24-hour limit stays in every option (`Rule 7`).

**Re-issue guard (Proposal, needed for b).** A pipeline re-issue gives old alerts new ids (seen in late November, F-11). If one run brings more than *N* new ids for a client (seed *N* = 20; EMIN's normal is a few per day), the check records them as `baseline` (never mailed), logs an error and sends nothing for that client in that check. A person can release them from the frontend only within their 24 hours (decision D-12).

#### 9.2.4 Content data: explanation, causes, main visualization

The plan lists the data, not the template (`Rule 4`).

| Element | Data | Source in Scope A | Available for EMIN today |
|---|---|---|---|
| Header | Client, unit, system, component, trigger type, creation time and age, observation time | `UnitId`, `sistema`, `componente`, `Trigger_type`, creation time per D-1, `Timestamp` | Yes (creation time per D-1) |
| Explanation | The AI diagnosis | `mensaje_ia` (EMIN: `**DIAGNÓSTICO DIRECTO:**` …), parsed by the same parser as the Alertas page (`diagnosis_display`) | Yes |
| Causes | Probable causes and checks | Sections of `mensaje_ia`; EMIN also `dominio`, `grupo_evento`, `Trigger_Var` (fault codes) and the maintenance evidence added by `_enrich_emin_alerts` | Partly. Whether `mensaje_ia` always has a separate causes section is **NOT VERIFIED** |
| Main visualization | Telemetry alert: the triggering signal around the alert. Oil alert: the sample's values against limits. EMIN event alert: the event timeline | Telemetry partitions per alert (Capstone, CDA); `oil/golden/{client}/classified.parquet`; EMIN events | EMIN has **no minute telemetry** (study 5.2); its visualization is the event timeline or the oil sample. Source of EMIN events in Scope A **NOT VERIFIED** |
| Link | Deep link to the alert | `/monitoring/alerts?alert=<id>` | Yes |

**Rendering the visualization.** The transport sends HTML only (F-12). Two ways, decision **D-9**: (a) extend the Lambda contract with inline images (CID attachments) and render a PNG on the server; (b) keep the HTML-table chart technique of the fleet mails. Recommended default: (a), because an alert chart needs a real time axis; (b) as fallback if the Lambda owner declines.

#### 9.2.5 Recipients, never twice, send record

| Part | Design |
|---|---|
| Recipients | Config store list `per_alert / emin` (section 10). Seed = today's audience (Coddi Técnico, F-04) |
| Never twice | Ledger entry per `(source, client, alert_id)`, created conditionally before sending (F-18). `source` is `v1` or `v2` so a V2 switch cannot make V1 alerts look new (F-13) |
| Ledger states | `baseline` (existing at activation, or re-issue) · `excluded` (a criterion failed, with which) · `claimed` · `sent` · `failed` (rejected; may retry while age ≤ 24 h) · `unknown` (timeout; never retried) · `expired` (passed 24 h without being sent) |
| Send record | The ledger entry: criteria results, run used, attempts, outcome, times |
| Activation | First activation for a client baselines every alert already present, as today (`high_severity_store.activate`); migration imports today's handled list (12.2) |

#### 9.2.6 Alerts held back by a gated or failed run

1. While the gate fails, no alert is read; alerts that would be eligible stay unknown to the ledger.
2. At the next passing check, every candidate is evaluated with `max_age` **at that check's time**. Those already older than 24 hours are recorded `expired` with reason `held back: gate failed at {slot list}` and are never mailed (`Rule 7`).
3. An alert that failed to send (`failed`) is retried at later checks only while its age ≤ 24 hours; then it becomes `expired`.
4. Each check logs how many alerts expired and why. **Proposal:** a daily line to Coddi Técnico listing expired alerts (`Optional considerations`: failure notification).

#### 9.2.7 What happens to `spec_alerts_v1_high_severity_mail.md`

| Part of the high-severity spec (via `05_high_severity_alert_email.md`) | Plan |
|---|---|
| One mail per alert, never grouped, no cap | **Kept** |
| `severity = high` as the trigger | **Becomes a criterion** (`severity_in: [high]`), seeded for EMIN; the owner decides whether to keep it (D-10) |
| "The alert's date plays no part" | **Superseded** by `max_age` 24 h |
| Whole history read at every check | **Superseded** by the incremental read (F-27) |
| Check 30 min after each slot, same gate | **Kept**, gate per section 8 (per client, F-05) |
| Baseline at first activation | **Kept**; plus the re-issue guard |
| Handled list `baseline`/`sending`/`sent` in `logs/mailing` | **Superseded** by the ledger in the state store; existing list imported |
| Release on transport failure | **Superseded**: `rejected` may retry within 24 h, `unknown` never (F-07) |
| Recipients = weekly summary's | **Superseded** by its own list (F-02) |
| Content (unit, Alta chip, system, event, observed, diagnosis, button) | **Superseded** by the explanation/causes/visualization content, to be specified later (`Rule 4`) |
| Production only, per-client switch, missing column = error | **Kept** |

### 9.3 Análisis histórico de flota mails (EMIN)

| | Specified | Implemented | Remains |
|---|---|---|---|
| Schedule | Probe Mon 08:00, critical Mon 16:30, evolution Thu 18:00 (condition-model spec 6.7) | Yes, fixed in code | Read from the config store; seed = today. Moving Monday back to 08:00 stays the owner's call after the probe data (existing decision) |
| Gate | Cut of the week package = E (send date − 1), valid model | Yes | Pull the package with the targeted refresh (8.4) instead of the full mirror |
| Content | Cumulative scale, snapshot, drift, fallback | Yes | — |
| Recipients | EMIN weekly summary's (Técnico) | Yes, shared with the summary | Its own lists `fleet_critical / emin`, `fleet_evolution / emin` (F-02); seed = today |
| Send record | Spec 5.2 + 6.8 fields | Yes, in `logs/mailing/fleet_history` | Move to the state store; import existing records, including the Monday snapshot (F-18) |
| Never twice | One mail per slot | Yes | Conditional create in the state store |
| Delivery log | Spec §3.3 "every mail sent" | **No** | Write it after each send (F-26) |
| Thursday timing | Thursday 18:00 assumed fine | — | **Proposal:** a Thursday probe like Monday's, to measure F-28 |
| Failure handling | `gated`/`failed`, no retry | Yes | Transport `unknown` state (9.0) |

---

## 10. Management frontend

### 10.1 Screens

| Screen | Content |
|---|---|
| Overview | One row per service × client: enabled, schedule, next send, last outcome and its reason (gated, sent, failed, unknown) |
| Recipients | Per service and per client: contacts grouped Cliente / Coddi Técnico / Coddi Gerencia; add, edit name, disable, remove; e-mail format check; duplicate check (case-insensitive) |
| Settings | Per service and per client: the editable technical settings of 10.2 |
| Changes | Audit list: who changed what, old and new value, when, effective from which slot |
| Preview and manual send | Moved from `/admin/mailing` (F-36). Same rules as today; production question is D-6 |

**Proposal (optional, not in scope):** send-history view, test-send button (to the logged-in admin only), failure notification.

### 10.2 Editable and fixed settings

| Setting | Editable | Notes |
|---|---|---|
| Recipients of every mailing, per service and client | Yes | `Req 10` |
| Weekly summary: enabled, weekday, time per client | Yes | `Req 9`, `Req 10` |
| Per-alert: enabled per client; added criteria and their parameters | Yes | Fixed criteria shown, locked |
| Fleet mails: enabled; weekday and time of probe, critical, evolution | Yes | The footer hour follows the setting (spec 6.7) |
| `require_alerts` per client (weekly summary) | Yes | Seed: Capstone only |
| Grace window, retry waits | Yes (admin) | Bounded ranges |
| Time zone (America/Santiago) | **Fixed** | Spec rule "Santiago time" |
| Weekly period definition (last complete Mon-Sun) | **Fixed** | Changing it changes the mail's meaning |
| `max_age` 24 h and its position first | **Fixed** | `Rule 7` |
| Partitioner gate rule | **Fixed** | `Rule 6` |
| Production-only sending | **Fixed** | `Rule 8` |
| Templates and copy | **Fixed** (code) | `Rule 4`; EMIN content in Spanish (`Rule 9`) |
| Transport (Lambda), dashboard URL | **Fixed** (deployment configuration) | F-30 |

### 10.3 When a change takes effect

- Saved settings are versioned. The scheduler reads the current version at every tick (30 s).
- A change applies to slots that are **not yet claimed**. A slot already claimed or sent is never affected.
- Moving a weekly day or hour inside a week where the mail was already sent does not send again (week key, 9.1).
- Moving a time to a moment already past today does not send today; the next due slot follows the new value. The screen shows "next send" after the change so the admin sees the effect.
- Recipients changes apply to the next send that has not started building.
- Every change writes an audit entry (10.1).

### 10.4 Who can access it

**Proposal:** Coddi admins only, the same people who have the admin role today (`config/users.py`). Two levels: *editor* (recipients and settings) and *viewer* (overview and history). Client users never reach it. Authentication reuses the dashboard's signed session so admins do not log in twice; how the mailing container verifies it is decision **D-8**.

### 10.5 Where it is stored

In the config store (section 11). The frontend writes with an optimistic check (it sends the version it read; a concurrent change is refused and reloaded). On a non-production machine the frontend reads and writes the development configuration only, so production recipients cannot be edited from a dev machine.

---

## 11. Configuration and persistence

### 11.1 What must be stored

| Data | Today | Requirement |
|---|---|---|
| Configuration (recipients, settings, criteria) | Code (`config.py`) | Editable without code change (`Context`, `Req 11`) |
| Claims and send records (weekly, fleet) | `logs/mailing/*.json` | Survive restarts, deploys, the S3 → EFS refresh; visible to every machine that can send |
| Per-alert ledger | `logs/mailing/high_severity/<client>.json` | Same |
| Partitioner run records | `logs/partitions/*.json` | Same, plus readable by the mail (section 8) |
| Audit of configuration changes | — | Proposal |

### 11.2 Options

| Option | Survives deploys and refresh | Visible to all machines | Exactly-once claim across machines | New infrastructure |
|---|---|---|---|---|
| Files on a shared EFS `logs/` (today) | Only if mounted persistently: **NOT VERIFIED** (F-18) | Only machines that mount it | `O_EXCL` on NFS: yes on one file system | None |
| S3 objects under a dedicated prefix | Yes | Yes (main and dev share the bucket) | Conditional create (`If-None-Match: *`), already used by the follow-up store's lock | None |
| DynamoDB table | Yes | Yes | Conditional put | New table, IAM |

**Recommendation (Proposal): S3**, a prefix **outside** `MultiTechnique Alerts/` so the mirror never touches it, for example:

```
mailing/{environment}/config/current.json            (versioned; previous versions kept)
mailing/{environment}/config/audit/{utc_ts}.json
mailing/{environment}/claims/{service}/{client}/{slot_key}.json
mailing/{environment}/ledger/{service}/{client}/{source}/{alert_id}.json
partitioner/{environment}/runs/{date}/{slot}.json
partitioner/{environment}/clients/{client}/latest.json
```

Reasons: it needs no new service, it is independent of the EFS question that could not be verified, conditional create gives the same guarantee as `O_EXCL` across machines, and the pattern already exists in `alert_followup_s3.py`. One object per alert keeps writes small and avoids the read-modify-write lock of today's handled list. DynamoDB is the alternative if listing large ledgers becomes slow (decision D-3).

**Environment rule.** Only production processes write `…/production/…`. **Proposal:** development IAM has read-only access to production prefixes (8.3).

**Fallback when the store is unreachable.** A mail that cannot create its claim does not send (fail closed), and logs the reason. A mail that cannot read its configuration uses the last good version held in memory for at most 24 h, then stops (logged).

### 11.3 Seed

The first configuration version is generated from today's code constants, so the first deploy on the store sends the same mails at the same times to the same people. A test compares the seed with the constants until the constants are deleted (9.1).

---

## 12. Scopes, migration and delivery plan

### 12.1 Scope A (planned) and Scope B (extension points only)

Scope A is everything in sections 7 to 11. Scope B is designed here at the extension-point level only, not scheduled, and nothing in Scope A waits for it (`Rule 5`).

#### Scope B — extension points

| Extension point | Scope A implementation | What V2 requires |
|---|---|---|
| **Data adapter** (alerts of a window; one alert by id; creation time; fields for explanation, causes, visualization) | V1 partitions adapter (7.5), pinned regardless of `config/alerts_v2.yaml` (F-13) | A V2 adapter on the V2 frame (`src/data/alerts_v2`). Needs: a documented creation or publication time per alert (only `first_observed_at` is known, study 5.2); documented `severity` values (F-34); EMIN silver pre-alerts republished (study 5.2) |
| **Gate** (is the data for client *K* ready at *T*?) | Partitioner contract (section 8) | A V2 gate on the published package: per client, run id, `published_at`, completeness against its manifest, read from a publication record outside the mirrored prefix. The partitioner gate does not apply to V2 |
| **Eligibility** (criteria list) | Criteria over the V1 alert view | Same criteria over the V2 view; `max_age` uses the V2 creation time |
| **Identity** | Ledger key `(v1, client, alert_id)` | Ledger key `(v2, client, alert_id)`. Switching a client from V1 to V2 needs either an id map from the producer, or a V2 baseline at the switch (the B-5 gate in `data_study_final.md` §9) |
| **Switch** | — | Per mail and per client, in the config store, separate from the dashboard's global page switch |

### 12.2 Phased migration

Times are America/Santiago. "Quiet window" = no mail or partitioner slot is due: any day 20:46-07:59 (the last slot of the day is the 20:30 per-alert check, grace until 20:45; the first is the 08:00 partitioner run and the Monday fleet probe).

| Phase | What | Depends on | How production mails keep going | Rollback |
|---|---|---|---|---|
| 0. Verify | Read production: deployed commit, `DEPLOY_STATUS`, whether the per-alert and fleet mails run, `logs/` and `data/` mounts (shared? persistent?), the Alerts V2 switch value, the contents of `logs/mailing` and `logs/partitions`. Back up both folders to S3. Answer F-18, F-35, F-37 | — | Unchanged | n/a |
| 1. Safety fixes in place | Per-client gate (F-05); no automatic retry after a transport timeout (F-06, F-07); alert mails pinned to the V1 adapter (F-13); remove dead code after the owner's OK (F-15, F-16) | 0 | Same process, same schedules; deployed in a quiet window | Revert the deploy |
| 2. State and config store | Store module; S3 backend. **Dual-write**: every claim and record written to files and to S3; reads still from files. Import existing markers, the handled list (as `baseline`/`sent` ledger entries) and fleet records (with the Monday snapshot). Config store seeded from code (11.3), read-only | 1 | Unchanged behaviour (files decide) | Stop dual-writing (env switch) |
| 3. Switch reads | Claims and ledgers read from S3 (S3 decides); files still written for one week. Scheduler reads the config store | 2 | Same mails; first send of each service watched in the log | Env switch back to files (files are up to date thanks to dual-write) |
| 4. Partitioner contract | Partitioner writes the run record (section 8) as well as today's marker; mails read the record; targeted pre-send pull replaces the full mirror (F-14) | 3 | Same gate result in normal days (per-client change already in phase 1) | Env switch to the file marker |
| 5. Mailing container | Deploy `mailing` with schedulers off; verify it reads the store, the data volume and can reach the Lambda (dry-run transport). In a quiet window: turn schedulers on in `mailing`, off in the dashboard. Because claims are in S3, a short overlap cannot double-send | 4; shared data volume confirmed in phase 0 | No interruption expected; the cut happens between slots | Turn the dashboard schedulers back on, the container's off |
| 6. Frontend | Recipients and settings editable; `/admin/mailing` redirects. Code constants deleted after one week without edits needed | 5 | Seeded config = same mails | Config versions can be restored; frontend can be disabled |
| 7. Per-alert mail (24 h) | Needs D-1, D-9, D-10 and the content spec. **Shadow mode** for two weeks: the new check runs, fills the ledger, logs what it would send, sends nothing; the existing high-severity mail (if live, F-37) keeps sending. Then switch: new mail on, old one off, same slot | 6, D-1, content spec | The old mail runs until the switch | Turn the new mail off and the old one on |
| 8. CDA summary and EMIN audience | Enable CDA when D-4 is answered; widen EMIN recipients if D-5 says so. Configuration only | 6 | — | Disable in the frontend |

**Interruption window.** None planned. The only cut-over with two senders is phase 5, done between slots with claims already shared. If phase 0 shows `logs/` is not persistent today (F-18), phases 2-3 are what makes the cut-over safe; until then, deploys avoid the slot windows as today.

### 12.3 Test strategy

| Level | What | Covers |
|---|---|---|
| Unit | Criteria list (fixed criteria cannot be removed; 24 h edge at 23:59 and 24:01; DST days); schedule computation from config; period; transport outcome mapping (`accepted`/`rejected`/`unknown`) | 9.1, 9.2, F-06, F-07 |
| Contract | Run record schema; the gate on: no run, running, crashed, client incomplete, other client incomplete (must pass, F-05), fingerprint mismatch then match after pull, slot list changed after the run (F-24) | Section 8 |
| Store | A fake S3 with real conditional-create semantics: two creators of the same claim → exactly one wins; read-after-write; unreachable store → fail closed | 11 |
| **Duplicate-send protection** | (1) Two scheduler instances in **separate processes** with separate local folders, sharing only the store, run the same slots: each mail is sent once. (2) Claim, kill the process before the transport answers, restart: not sent again, reported. (3) Transport timeout: state `unknown`, no send in the next checks. (4) Weekly day moved after a send in the same week: no second send. (5) Imported legacy handled list: no legacy alert re-mailed. (6) Alerts V2 switch turned on: alert mails keep reading V1, no alert looks new. (7) Re-issue of more than *N* ids: baselined, nothing sent | 9.0, 9.1, 9.2, F-13, F-18 |
| Migration | Dual-write leaves files and S3 identical; seed equals constants | 12.2 phases 2-3 |
| Production checks | Dry-run transport in the new container (phase 5); shadow mode (phase 7) compared with the legacy sends for the same days; log review of the first real send of each service | 12.2 |
| Regression | Existing mailing, partitioner and fleet tests kept until their code is replaced; pre-existing unrelated failures recorded before starting | — |

### 12.4 Risks

| Risk | Effect | Mitigation | Finding |
|---|---|---|---|
| `logs/` is not persistent or shared in production today | Possible double send at a deploy; silent re-baseline of the per-alert list | Phase 0 confirms; phases 2-3 remove the dependency | F-18 |
| Alerts V2 switch turned on before phase 1 | Up to 347 high EMIN alerts mailed at once; old links break | Phase 1 pins the mails to V1; until then keep `enabled: false` in production | F-13 |
| 24 h limit measured from `Timestamp` | The per-alert mail sends almost nothing | Decision D-1 before phase 7; shadow mode measures it | F-10, F-11 |
| Dashboard stops seeing fresh partitions after the partitioner moves | Stale Alertas pages | Shared data volume as a precondition of phase 5 | 7.3 |
| Lambda owner declines inline images | No real chart in the per-alert mail | D-9 fallback to HTML charts | F-12 |
| Config edited wrongly in the frontend | Mail to the wrong people or at the wrong time | Validation, audit, versions with restore, "next send" preview | 10 |
| Producer re-issues ids | Flood of "new" alerts | Re-issue guard | F-11 |
| Thursday fleet run published after 18:00 | Evolución gated | Thursday probe (Proposal) | F-28 |

### 12.5 Decisions for the requirement owner

| # | Decision | Options | Recommended default |
|---|---|---|---|
| D-1 | Creation time for the 24 h limit (F-10, F-11) | a `Timestamp` · b `first_seen_at` recorded by the partitioner · c `created_at` from the producer | c, with b until the producer delivers it |
| D-2 | Where the partitioner runs (7.3) | A dashboard · B own container · C mailing container | C |
| D-3 | State and config store (11.2) | EFS files · S3 · DynamoDB | S3 |
| D-4 | CDA weekly summary (F-03) | Enable now (empty mails) · enable when CDA alerts resume · enable with a "no new alerts" notice | Enable when CDA alerts resume; recipients to be provided |
| D-5 | EMIN audience (F-04): `SCHEDULED_TECHNICAL_ONLY_CLIENTS` | Keep Técnico only · add EMIN contacts per service | Keep until the owner names the date; then per service in the frontend |
| D-6 | Manual sends from non-production (F-25, `Rule 8`) | Allowed as today · production only · non-production only to Coddi contacts | Non-production only to Coddi contacts |
| D-7 | Transport timeout policy (F-06, F-07) | Retry (risk of duplicate) · never retry, person checks | Never retry; logged as error, shown in the overview |
| D-8 | Frontend hosting and login (10.4) | Page in the dashboard calling a mailing API · page served by the mailing container with the dashboard session | Served by the mailing container, dashboard session verified |
| D-9 | Visualization in the per-alert mail (F-12) | Inline PNG (Lambda change) · HTML-table chart | Inline PNG; HTML chart as fallback |
| D-10 | Fate of `severity = high` (9.2.7) | Keep as a seeded criterion · drop it (all alerts within 24 h) | Keep as a seeded criterion for EMIN |
| D-11 | Weekly never-twice key (9.1) | Per send date (today) · per ISO week of the period | Per ISO week |
| D-12 | Re-issue guard threshold and manual release (9.2.3) | *N* = 20, release within 24 h · other *N* · no guard | *N* = 20 with release |
| D-13 | Catch-up of a missed slot (F-20, optional) | None (today) · within the same day · within the same week | None for now; revisit after phase 5 |

### 12.6 Work breakdown

Sizes: **S** up to 2 days, **M** 3 to 5 days, **L** more than 5 days. Order is the build order; each item names what it traces to.

| # | Item | Size | Traces to | Depends on |
|---|---|---|---|---|
| WB-01 | Production verification and backup of `logs/mailing`, `logs/partitions` (phase 0) | S | Infrastructure; F-18, F-35, F-37 | — |
| WB-02 | Per-client gate result (a run with one incomplete client does not block others) | S | Weekly summary, per-alert; F-05 | WB-01 |
| WB-03 | Transport outcome `unknown`: no automatic retry after a timeout | S | Weekly summary, per-alert; F-06, F-07, D-7 | WB-01 |
| WB-04 | Scope A adapter: alert mails pinned to V1 regardless of the V2 switch | S | Weekly summary, per-alert; F-13 | WB-01 |
| WB-05 | Remove dead code (daily branch, erratum) and stale docstrings | S | Weekly summary; F-15, F-16 | owner OK |
| WB-06 | Neutral environment module; partitioner and data modules stop importing mailing config | S | Infrastructure; F-22 | — |
| WB-07 | Shared alert-preparation module used by mails and pages | M | Infrastructure; F-23 | — |
| WB-08 | State store module with S3 backend, conditional create, dual-write, import of legacy files | M | Infrastructure, all services; F-17, F-18, D-3 | WB-01 |
| WB-09 | Config store: schema, seed from constants, versioning, audit, last-good cache | M | Infrastructure, frontend; F-01, F-02 | WB-08 |
| WB-10 | Partitioner run record v2 and gate reader (section 8), fingerprint check | M | Infrastructure, weekly summary, per-alert; F-05, F-24 | WB-08 |
| WB-11 | Targeted additive pre-send pull replacing the full mirror | S | Infrastructure, all services; F-14, F-31 | WB-10 |
| WB-12 | Weekly summary on the config store: per-client day and hour, ISO-week key, CDA entry disabled, new guard tests | M | Weekly summary; Req 9, F-01, F-03, D-11 | WB-09 |
| WB-13 | Fleet mails on the config store and state store; delivery log record; Thursday probe (Proposal) | S | Fleet mails; F-26, F-28 | WB-09 |
| WB-14 | `mailing` container, ECS service, IAM, runbook for the cut-over (phase 5) | L | Infrastructure; D-2 | WB-06, WB-07, WB-10, WB-11 |
| WB-15 | Management frontend: overview, recipients, settings, changes, preview and manual send; access per D-8 | L | Frontend; Req 10, F-36, D-6, D-8 | WB-09, WB-14 |
| WB-16 | Creation time per D-1 (partitioner `first_seen_at` and/or producer field) | M | Per-alert; F-10, F-11, D-1 | WB-10 |
| WB-17 | Per-alert criteria engine, ledger with `expired`, re-issue guard, incremental read, shadow mode | M | Per-alert; Req 9, Rule 7, F-08, F-09, F-27, D-12 | WB-08, WB-16 |
| WB-18 | Per-alert content: explanation, causes, visualization (after its content spec; Lambda change per D-9) | L | Per-alert; F-12, D-9 | WB-17, content spec |
| WB-19 | Switch from the legacy high-severity mail to the new per-alert mail | S | Per-alert; D-10, F-37 | WB-17, WB-18 |
| WB-20 | CDA summary and EMIN audience changes (configuration) | S | Weekly summary, all; D-4, D-5 | WB-15 |
| — | Scope B: V2 adapter, V2 gate, id map or baseline (12.1) | not sized, not scheduled | Scope B | V2 readiness |

**Critical path:** WB-01 → WB-08 → WB-10 → WB-11 → WB-14 → WB-15. The safety items WB-02 to WB-04 are independent and can ship first, inside today's dashboard.

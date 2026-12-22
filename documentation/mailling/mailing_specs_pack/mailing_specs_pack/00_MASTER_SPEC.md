# MASTER SPEC — Mailing system restructure (read this first)

| | |
|---|---|
| **Purpose** | Entry point of the pack. It gives the order in which the specs are tackled, what must be true to start and to finish each one, and the decisions they rely on |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.1. Replaces the roadmap spec `spec_mailing_0_roadmap_and_decisions.md` (v1.0) |
| **Scopes** | **A (current):** Alerts V1, `consolidated_alerts.csv`. **B (future):** Alerts V2, extension points only |
| **Source documents** | `reference/codebase_mailling_study.md` (findings `F-nn`) and `reference/codebase_mailling_improvement_plan.md` (`Plan §n`, work items `WB-nn`, decisions `D-n`). Plan sections are normative detail. **Where a spec differs from the plan, the spec applies** |

---

## Context

**Goal.** Turn today's mail code, which is bolted onto the dashboard, into a separate mailing service with its own management frontend. Recipients and send times become editable without a deploy. The service sends three mails:

| # | Mail | Clients | Behaviour |
|---|---|---|---|
| 1 | Weekly summary of alerts | CDA, EMIN, Capstone | One mail per client per week, last week of alerts. Send day and hour set per client |
| 2 | Per-alert mail | EMIN | One mail per alert, eligible while its age is at most 24 hours. More criteria later |
| 3 | Mails from *Análisis histórico de flota* | EMIN | Monday: most critical units. Thursday: change on those units during the work week |

Alert-based mails stay synchronized with the alert partitioner: nothing is sent from a failed or incomplete run.

**The team's study and plan are accepted.** The approach is suitable: separate `mailing` service, one run-record contract with the partitioner, shared state and config stores, a management frontend, and a migration in small reversible phases. The adjustments are in change 2.

---

## Required Changes

### 1. Order of work

| Step | Spec | File in this pack | Start when | Done when | Runs with |
|---|---|---|---|---|---|
| 1 | **Spec 1** — Production verification and safety fixes | `01_spec_safety_fixes.md` | Now. Someone with production access is assigned | `production_verification.md` delivered; `logs/mailing` and `logs/partitions` backed up to S3; per-client gate, outcome `unknown` and V1 pinning deployed in a quiet window | — |
| 2 | **Spec 2** — State store, config store and partitioner contract | `02_spec_stores_and_partitioner_contract.md` | Spec 1's note is delivered and its fixes are deployed | Reads come from S3 in production for one week; the gate uses the run record; rollback switches tested | — |
| 3a | **Spec 3** — `mailing` container and management frontend | `03_spec_container_and_frontend.md` | Spec 2 is done | Mail is scheduled from the container; frontend live; `/admin/mailing` redirects; constants removed after one week | Spec 4 |
| 3b | **Spec 4** — Per-alert mail engine (24-hour limit) | `04_spec_per_alert_engine.md` | Spec 2 is done, and D-1, D-10, D-12 and D-14 are answered | Two production weeks in shadow mode; comparison report approved by the owner | Spec 3 |
| 4 | **Spec 5** — Per-alert mail content and switch from the legacy mail | **Not written yet** | Spec 4's report is approved, the owner provides a mockup, and D-9 is decided | — | — |

**Critical path:** Spec 1 → Spec 2 → Spec 3. Spec 4 runs in parallel with Spec 3: it needs the stores, not the container or the frontend.

**Order inside each spec** (numbers are the "Required Changes" of that spec):
- **Spec 1:** change 5 (test baseline) first. Change 1 (verification, read-only) in parallel. Changes 2, 3 and 4 are independent and can ship separately.
- **Spec 2:** changes 1 → 2 → 5 and 6 → 3 → 4. Change 7 (switches and rollback) applies at every step. This follows Plan phases 2–4.
- **Spec 3:** changes 1 → 2 → 3 → 4 → 5 → 6.
- **Spec 4:** change 1, then 2 and 3 together, then 4 → 5 → 6. Change 7 (shadow mode) comes last and lasts at least two weeks.

### 2. Adjustments to the plan

1. **Partitioner location (D-2).** The plan recommends running the partitioner inside the `mailing` container. This pack keeps **the partitioner in the dashboard container** for now.
   - The mail learns that a run finished from the run record in S3 (Spec 2, change 3), so no fixed 30-minute wait is needed.
   - The mailing container reads alert data by targeted S3 pulls into its own cache, so it needs no shared data volume. That volume is **NOT VERIFIED** (F-18, F-35) and is the plan's own precondition for moving the partitioner.
   - Moving the partitioner is re-decided after Spec 1's verification note and after D-14 is answered. The Spec 2 contract needs no redesign for that move.
2. **No severity criterion seeded (D-10).** The plan seeds `severity_in: [high]` for EMIN. The owner's rule is one mail per alert created within 24 hours, so the seed list holds only the fixed criteria. A `severity_in` criterion can be added later from configuration.
3. **Per-client gate (D-15).** One client's incomplete data no longer blocks the others (F-05). This **replaces** the rule "the run must be `ok`" in `spec_alerts_v1_partition_schedule.md` (change 6.1) and `spec_alerts_v1_high_severity_mail.md` (change 1.2). Applied in Spec 1.
4. **Alerts V2 versus V1-pinned mails (D-14, new).** Pinning the alert mails to V1 is correct while the dashboard also shows V1. `spec_4_alerts_v2_release.md` releases V2 for all three clients together. After that release the mails would count V1 alerts while the Alertas page shows V2 alerts, and the mail links (`?alert=<V1 id>`) would not open the alert. The owner decides before V2 goes live. Spec 4's creation-time work is V1-only, so the answer also decides whether to build it now.
5. **A per-alert mail may already be live (F-37).** The high-severity mail is in `origin/main` since 2026-12-09. If deployed, it is sending to Coddi Técnico today. Spec 1 verifies this first.
6. **Delivery log (F-26).** The "Seguimiento de alertas" delivery-log code is uncommitted. Writing a delivery record from the fleet mails and the new engine is required **only once that code is merged**. It blocks nothing.
7. **Data inventory.** A standalone `mailing` container must obtain every data path the mail builders read, not only the partitions (Spec 3, change 2).
8. **Kept as optional.** Dead-code removal (WB-05), a viewer role in the frontend, the daily digest of expired alerts, the Thursday probe, and a frontend send-history view are not mandatory scope.

### 3. Decisions applied

| # | Decision | Applied | Source | Owner action |
|---|---|---|---|---|
| D-1 | Creation time for the 24-hour limit | `first_seen_at`, recorded by the partitioner; replaced by the producer's `created_at` when it is published | Plan default | Confirm |
| D-2 | Partitioner location | Stays in the dashboard container now (change 2.1) | **Changed** | Confirm |
| D-3 | State and config store | S3, prefix outside the mirrored one | Plan | — |
| D-4 | CDA weekly summary | Seeded disabled; enabled from the frontend | Plan | **Provide** recipients, day and time, and whether an empty week is sent |
| D-5 | EMIN audience | Coddi Técnico only, as today | Plan | — |
| D-6 | Manual sends outside production | Only to Coddi contacts | Plan | — |
| D-7 | Transport timeout | Never retried automatically | Plan | — |
| D-8 | Frontend hosting and login | Served by the `mailing` container, dashboard session verified, Coddi admins only | Plan (no viewer role) | — |
| D-9 | Visualization in the per-alert mail | Open; decided in Spec 5 | Not applied | **Decide** |
| D-10 | Severity criterion | Not seeded (change 2.2) | **Changed** | Confirm |
| D-11 | Weekly never-twice key | ISO week of the period | Plan | — |
| D-12 | Re-issue guard | *N* = 20 new ids per client per check, configurable | Plan | Confirm *N* |
| D-13 | Catch-up of a missed slot | None | Plan | — |
| D-14 | V2 release versus V1-pinned mails | Open | **New** | **Decide before V2 goes live** |
| D-15 | Per-client gate | Applied (change 2.3) | **New** | Confirm |

### 4. What is needed from the requirement owner, and when

| Input | Needed before | Why |
|---|---|---|
| A person with production access | Spec 1 starts | The verification note cannot be written without it |
| Confirm D-15 | Spec 1 is deployed | It replaces an existing gate rule |
| Confirm D-2 | Spec 3 starts | Decides what moves into the container |
| Confirm D-1, D-10, D-12; answer D-14 | Spec 4 starts | Define the 24-hour rule, the seed criteria and the guard |
| CDA recipients, day and time, empty-week rule (D-4) | Spec 3, change 5 | CDA is enabled from the frontend |
| Per-alert mail mockup and D-9 | Spec 5 | Content and visualization |
| D-14 | Any V2 switch in production | Mail counts and links would diverge from the dashboard |

---

## Functional Rules

1. Each spec ships on its own, with the rollback its plan phases describe. No spec changes what a client receives, except Spec 5, which is not part of this pack.
2. Mail content, send times and recipients stay as they are today until the owner changes them in the frontend (Spec 3).
3. Scope A only. Scope B is limited to the extension points of Plan §12.1: every key and record carries a `source` (`v1` or `v2`), and no V1-specific logic is hidden in shared code.
4. Production-only sending is kept. Non-production machines never write to production prefixes.
5. A step starts only when its "Start when" column is true and ends only when its "Done when" column is true. The evidence is recorded in the ticket.
6. Anything outside the mailing and the partitioner contract stays unchanged: Alertas page, Resumen > Unidad, Hot Sheet, Menace Control, reports, fleet status and Campbell AI.

## Acceptance Criteria

- [ ] Specs are delivered in the order of change 1, and Spec 4 does not wait for Spec 3.
- [ ] Spec 1's production verification note is delivered before Spec 2 starts.
- [ ] Spec 3 does not start its cut-over before Spec 2's stores are live in production with reads from S3.
- [ ] Every owner input of change 4 is answered before the step that needs it starts.
- [ ] D-14 is answered before any V2 switch in production.

### Optional considerations (not in scope)

- Moving the partitioner out of the dashboard process, after the checks in change 2.1.
- Catching up a missed slot (D-13), and notifying the technical contacts of failed or unknown sends.

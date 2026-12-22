# Technical Requirement — Mailing: per-alert mail engine with a 24-hour maximum age (Spec 4)

| | |
|---|---|
| **Area** | `src/mailing/` (new eligibility engine and ledger next to `high_severity_alert.py`), `scripts/partition_alerts.py` (creation time) |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.0 |
| **Type** | New engine, shadow mode only. **No new mail reaches a client from this spec** |
| **Client** | EMIN. The engine works for any client, **off by default** |
| **Depends on** | Spec 2 (state store, config store, run record). Not on Spec 3 |
| **Normative reference** | Plan §9.2.1–§9.2.3, §9.2.5–§9.2.7, §12.2 phase 7. Study F-08, F-09, F-10, F-11, F-27 |
| **Master spec** | `00_MASTER_SPEC.md` |
| **Data** | Alerts V1 (Scope A) |
| **Not in this spec** | The mail content and visualization, and the switch from the legacy mail (Spec 5) |

---

## Context

**Current.** The only per-alert mail in code is the high-severity mail: one mail per alert with `severity = high`, no age limit, whole history read at every check (F-08, F-09, F-27). Alerts V1 has no creation-time field. `Timestamp` is the observation time, and EMIN alerts reach the platform 6.9 to 30.9 hours old at best (median about 200 hours), so a 24-hour limit measured from `Timestamp` would mail almost nothing (F-10, F-11).

**Requirement.** One mail per alert; an alert is eligible if its age is at most 24 hours; more criteria may be added later; the mail explains the alert, its causes and the main visualization (content in Spec 5).

---

## Required Changes

### 1. Creation time (WB-16)

**Where:** `scripts/partition_alerts.py` and `_alert_index.parquet`.

1. The partitioner records `first_seen_at` (UTC) for each alert id the first time the id appears in a run where the client is complete. It is **never changed** by later runs, repairs, rebuilds or rewritten weeks. The team chooses where it is kept so that it survives index rebuilds, and states it in the ticket.
2. Alerts already present when this ships have `first_seen_at` empty. They are treated as existing at activation and are never mailed.
3. If the CSV later carries a producer `created_at`, the age uses it in place of `first_seen_at`. The alert context records which one was used.
4. Age = check time − creation time, evaluated at the **check's start time** in UTC. An alert is eligible if its age is **at most 24 hours**.

### 2. Eligibility engine (WB-17)

An ordered list of criteria; all must pass. Each result and its reason is recorded in the ledger.

| Order | Criterion | Editable |
|---|---|---|
| 1 | `max_age`: 24 hours, from change 1 | **No.** Always first; cannot be removed, raised or disabled |
| 2 | `not_already_mailed` (the ledger) | No |
| 3 | `unit_visible_for_mail` (follows `config/unit_filter.yaml`) | No |
| 4+ | Added criteria, per client, from the config store | Yes |

1. **Seed:** no added criteria. Every alert within 24 hours is eligible (differs from the plan's `severity_in: [high]`).
2. At launch the engine implements one added-criterion type, `severity_in`, reading the published `severity` column and matching ignoring case, accents and surrounding spaces. It proves the list can grow. Adding an instance of an existing type is configuration. A new type is code plus a schema entry.
3. The fixed criteria cannot be bypassed by any configuration.

### 3. Ledger (WB-17)

1. One entry per `(source, client, alert_id)` in the state store, created with a conditional create before sending. `source` is `v1`.
2. States: `baseline`, `excluded` (with the failed criterion), `claimed`, `sent`, `failed` (rejected; may retry while age ≤ 24 hours), `unknown` (never retried), `expired` (passed 24 hours without being sent).
3. **Activation:** the first activation for a client records every alert already present as `baseline`, without sending. The legacy handled list is imported so no legacy-mailed alert is treated as new.
4. **Incremental read:** each check reads only the alerts new or changed since the previous passed check, plus those still pending in the ledger. It does not read the whole history.
5. Alerts held back: while the gate fails, nothing is read. At the next passing check every candidate is evaluated with `max_age` at **that** check's time. Those already older than 24 hours become `expired` with the reason "held back: gate failed at {slots}" and are never mailed.

### 4. Re-issue guard

If one run brings more than *N* new ids for a client (seed *N* = 20, configurable), the check records them as `baseline`, logs an error, and sends nothing for that client in that check. An admin operation "release held alerts for {client}" turns them back into candidates, only while their age is within 24 hours. The operation exists as an admin action; its frontend button is added when Spec 3 is live.

### 5. Checks, gate and claims

1. A check runs after each partitioner run finishes for the client (seen in the run record of Spec 2), and in any case at slot + 30 minutes. One claim per `(client, date, slot)`.
2. Gate: Spec 1 change 2 and Spec 2 change 3.
3. Outcomes `accepted`, `rejected`, `unknown` as in Spec 1. Recipients from `per_alert/emin` (seed: today's audience).
4. Per-client switch, **off by default**; production only.
5. If the feature is on for a client whose data lacks a column a criterion needs, nothing is sent and an error is logged at each check.
6. The engine runs in whichever process hosts the mail scheduler: the dashboard until Spec 3's cut-over, the `mailing` container after.

### 6. Alert context for the content spec

For each eligible alert the engine produces a data object, so Spec 5 designs only the template (Plan §9.2.4): client, unit, system, component, trigger type, creation time and age, observation time; the diagnosis parsed as the Alertas page does; the causes data (`mensaje_ia` sections, `dominio`, `grupo_evento`, `Trigger_Var`, maintenance evidence); the deep link `/monitoring/alerts?alert=<id>`. A missing value is stated as missing, never invented. The visualization data is **not** part of this spec.

### 7. Shadow mode

For at least two production weeks the engine runs, fills the ledger and logs "would send" for each alert, **sending nothing**. The legacy high-severity mail, if live, keeps sending. At the end, deliver a comparison with the legacy sends over the same days: alerts eligible, alerts the legacy mailed, expired alerts, guard activations, gate failures.

---

## Functional Rules

1. An alert older than 24 hours is never mailed, even if it was never sent.
2. Additional criteria can only be added after the fixed ones.
3. An alert is mailed at most once: across restarts, deploys, two machines and the Alerts V2 switch (the ledger key carries `source`).
4. `unknown` is never retried. `failed` is retried only while age ≤ 24 hours.
5. The engine reads V1 only. V2 needs a V2 adapter, gate and baseline (Plan §12.1), outside this spec.
6. The legacy high-severity mail is not changed or removed by this spec.
7. Time is UTC in storage, America/Santiago in logs shown to people.
8. Existing functionality outside the mailing and the index field stays unchanged.

## Acceptance Criteria

- [ ] `first_seen_at` is set once, survives a repair, an index rebuild and a rewritten week, and is empty for pre-existing alerts.
- [ ] An alert at 23:59 of age is eligible and one at 24:01 is `expired`. Tests cover the September and April DST days.
- [ ] With the seed configuration, a new alert of any severity is eligible.
- [ ] Removing or disabling `max_age` through configuration is refused.
- [ ] Alerts held back by a failed run for more than 24 hours become `expired` with the reason and are not mailed.
- [ ] First activation baselines the existing alerts and the imported legacy list marks legacy-mailed ones.
- [ ] A re-issue of more than *N* ids sends nothing for that client, logs an error, and the release operation works only within 24 hours.
- [ ] Two engine instances in separate processes sharing only the store produce one ledger entry per alert.
- [ ] A simulated timeout leaves the alert `unknown` and it is not retried.
- [ ] Turning on the Alerts V2 switch changes nothing in the ledger or in what is read.
- [ ] The alert context object contains the fields of change 6 for a sample EMIN alert, with missing values marked.
- [ ] The shadow-mode comparison report is delivered after two weeks.
- [ ] No mail is sent by the engine in this spec.

### Optional considerations (not in scope)

- A daily line to Coddi Técnico listing expired alerts.
- Whether `severity_in: [high]` should be added back from the frontend (D-10).

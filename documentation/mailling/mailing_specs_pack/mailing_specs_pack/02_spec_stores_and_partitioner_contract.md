# Technical Requirement — Mailing: state store, config store and partitioner contract (Spec 2)

| | |
|---|---|
| **Area** | `src/mailing/` (state, config, scheduler, services), `src/data/partition_scheduler.py` (run record), `scripts/partition_alerts.py` |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.0 |
| **Type** | Refactor and new modules. Mail behaviour for clients does not change |
| **Depends on** | Spec 1 (verification note, per-client gate, outcome `unknown`) |
| **Normative reference** | Plan §8 (contract), §9.0, §9.1, §9.3, §11, §12.2 phases 2–4, §12.3. Study F-01, F-02, F-14, F-17, F-18, F-24, F-31 |
| **Master spec** | `00_MASTER_SPEC.md` |
| **Data** | Alerts V1 (Scope A). Every key and record carries `source` (`v1`/`v2`) |

---

## Context

**Current.** Schedules and recipients are code constants (F-01, F-02). Claims, send records and the per-alert handled list are files under `logs/`, with four copies of the same claim pattern (F-17), and their persistence in production is unverified (F-18). The gate reads a local run marker. The pre-send step runs the full S3 mirror, which deletes local files that S3 lacks (F-14, F-31). Per-alert check times come from the partitioner's current slot list (F-24).

**Why the change.** Recipients and times must be editable without a deploy, a claim must hold across processes and machines, and the mail must be synchronized with the partitioner through a record that does not depend on a local disk.

---

## Required Changes

### 1. State store (WB-08)

**Where:** one module replacing the four claim/record implementations.

1. **Backend:** S3 objects under a prefix outside the one the app mirrors (Plan §11.2 key layout). A file backend remains for development and tests.
2. **Claim:** a conditional create (`If-None-Match: *`). Exactly one creator wins across processes, containers and machines. If the store cannot be reached, nothing is sent (fail closed) and the reason is logged.
3. **Records:** one object per slot or per alert. A claim moves through `claimed → sent | failed | unknown`, with the fields the current markers hold (gate result, run used, counts, attempts, times).
4. **Migration (Plan phases 2–3):**
   - Dual-write: every claim and record is written to the files and to S3; reads still come from the files.
   - Idempotent import of existing markers, the handled list (as `baseline`/`sent` entries) and fleet records, **including the Monday snapshot**, with a dry-run report.
   - A switch moves reads to S3. Files keep being written for one more week. A second switch returns reads to the files.

### 2. Config store (WB-09)

1. **Content:** per service and client, the editable settings of Plan §10.2: recipients, `enabled`, weekday and time, `require_alerts`, grace window and retry waits, per-alert criteria. Fixed items (time zone, weekly period, 24-hour limit, gate rule, production-only, templates, transport) stay in code or deployment configuration.
2. **Recipient lists:** `weekly_summary/{client}`, `per_alert/emin`, `fleet_critical/emin`, `fleet_evolution/emin`. Each contact has name, e-mail, group (Cliente, Coddi Técnico, Coddi Gerencia) and `enabled`.
3. **Versioning:** `current.json` plus previous versions kept; each change writes an audit entry (who, when, old value, new value, effective from which slot). Writes carry the version read (`If-Match`); a concurrent change is refused.
4. **Seed:** generated from today's constants: Capstone weekly Wednesday 08:30, EMIN weekly Wednesday 12:30, **CDA Wednesday 08:30 disabled**, per-alert EMIN enabled with no added criteria, fleet probe Monday 08:00, critical Monday 16:30, evolution Thursday 18:00, today's recipients (EMIN technical-only).
5. **Validation:** weekday in the seven names, time `HH:MM`, one schedule per client, unknown clients refused, e-mail format and duplicates (case-insensitive) checked, an enabled mail with no recipients refused.
6. **Reading:** the scheduler reads the current version at every tick. If the store is unreachable it uses the last good version for at most 24 hours, then stops that service and logs it.
7. **Environment:** keys carry the environment. Only production processes write `production`. Development processes read and write `development` only.
8. **Privacy:** the config object holds e-mail addresses. It is not publicly readable, not under the mirrored prefix, and addresses are not written to logs beyond today's practice.

### 3. Partitioner run record and gate reader (WB-10)

**Where:** `src/data/partition_scheduler.py`, `scripts/partition_alerts.py`, and the gate reader of Spec 1.

1. The partitioner writes one run record per run, as `running` at the start and finished at the end, with the fields of Plan §8.2, including `scheduled_slots` in force that day and per-client `status`, `s3`, `source`, `index_fingerprint`, `weeks_written`. The partitioner keeps writing today's file marker as well, until Spec 3 completes.
2. Location: the state store, `partitioner/{environment}/runs/{date}/{slot}.json` and `partitioner/{environment}/clients/{client}/latest.json` (Plan §11.2).
3. The gate (Spec 1, change 2) reads the record, and picks the slot from the run records of that day, not from the current `ALERT_PARTITIONS_TIMES`.
4. **Fingerprint check:** before building, the mail compares the local `_alert_index.parquet` of *K* with `index_fingerprint`. On a mismatch it pulls *K*'s partitions written by that run from S3 (additive, no deletes) and compares again. A second mismatch gates the mail with the reason "local partitions do not match run {run_id}".
5. Each gate decision is logged in the format of Plan §8.5 and stored in the slot's record.
6. Only the production partitioner writes under `production`.

### 4. Targeted pre-send pull (WB-11)

Replace the full S3 mirror in the three mail paths (weekly summary, per-alert, fleet) with a pull of only the objects the mail needs (partitions of *K*, the fleet week package and its latest pointer), verified as in change 3. Nothing is deleted locally. The dashboard's own mirror is unchanged.

### 5. Weekly summary on the stores (WB-12)

1. Per client: `enabled`, `weekday`, `time`, `require_alerts`. Period unchanged (previous complete Monday–Sunday week).
2. Claim key `weekly_summary/{client}/{ISO week of the period}` instead of the send date, so moving the day after a send in the same week cannot send twice.
3. Recipients from `weekly_summary/{client}`.
4. Failure handling as in Spec 1: build failure and `rejected` retried with today's waits, `unknown` never.
5. **Guard tests** (replace the constant assertions of `tests/test_mailing.py:315-318`):
   - the seed file equals today's values;
   - schema tests (weekday, `HH:MM`, one schedule per client, unknown clients);
   - scheduling tests on a config object: edges of the grace window, September and April DST changes, day moved mid-week;
   - a production process cannot load configuration from a local file.

### 6. Fleet mails on the stores (WB-13)

1. Schedules (probe, critical, evolution) from the config store; the Monday footer hour follows the configured time.
2. Own recipient lists `fleet_critical/emin` and `fleet_evolution/emin`, seeded with today's audience.
3. Records and the Monday snapshot move to the state store; existing records are imported (change 1.4).
4. Delivery-log record after each send: **required only once the "Seguimiento de alertas" delivery-log code is merged** (F-26).

### 7. Switches and rollback

Every migration step has an environment switch: dual-write on/off, read source files/S3, run record on/off, config source code/store. The previous behaviour is restorable without a deploy.

---

## Functional Rules

1. After each step the same mails go out at the same times to the same people as before. A test compares the seed with the constants until the constants are removed (Spec 3).
2. Claims are created before sending and never deleted by a mail path.
3. Fail closed on the state store. Fail soft (24 hours) on the config store.
4. No mail path deletes a local file it does not own.
5. The new prefixes are outside the mirrored prefix. Development credentials can read but not write production prefixes (recommended; infrastructure change).
6. Existing functionality outside the mailing and the run record stays unchanged.

## Acceptance Criteria

- [ ] A test with a real S3 conditional write on a scratch prefix: two processes creating the same claim, exactly one wins.
- [ ] Two scheduler instances in separate processes with separate local folders, sharing only the store, run the same slots; each mail is sent once.
- [ ] Killing a process after the claim and before the transport answer: after restart nothing is re-sent and it is reported.
- [ ] After dual-write, the files and S3 hold identical records. The legacy import re-mails no existing alert and keeps the Monday snapshot.
- [ ] The seed equals today's constants. Changing a recipient or a time in the config store takes effect at the next tick, with an audit entry.
- [ ] Moving the weekly day after a send in the same ISO week does not send again.
- [ ] Gate tests: no run, running, crashed, client incomplete, **other** client incomplete (passes), fingerprint mismatch then match after the pull, slot list changed after the run.
- [ ] An unreachable state store sends nothing. An unreachable config store keeps the last good version for 24 hours.
- [ ] The mail paths no longer call the full S3 mirror.
- [ ] Rollback switches return each step to the previous behaviour in a test.
- [ ] Existing mailing, partitioner and fleet tests pass until their code is replaced.

### Optional considerations (not in scope)

- A Thursday probe like Monday's, to measure F-28.
- Catching up a missed slot (D-13).
- DynamoDB instead of S3 if listing large ledgers becomes slow (D-3).

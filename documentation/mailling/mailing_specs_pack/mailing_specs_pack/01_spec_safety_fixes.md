# Technical Requirement — Mailing: production verification and safety fixes (Spec 1)

| | |
|---|---|
| **Area** | `src/mailing/` (`service.py`, `high_severity_alert.py`, `delivery.py`), gate reader in `src/data/partition_scheduler.py`, alert loaders used by mail |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.0 |
| **Type** | Fixes in the current dashboard process, plus a read-only verification note. No new infrastructure |
| **Depends on** | Nothing |
| **Normative reference** | Plan §8.1, §9.0 (transport outcome), §12.2 phases 0–1. Study F-05, F-06, F-07, F-13, F-18, F-35, F-37 |
| **Master spec** | `00_MASTER_SPEC.md` |
| **Data** | Alerts V1 (Scope A) |

---

## Context

**Current.** The study found four problems that can send a wrong or duplicate mail, or no mail:
- A partitioner run is `failed` when any client is incomplete, so one client blocks every client's alert mails (F-05).
- After a transport timeout the weekly summary retries and the per-alert mail releases its claim, although a timed-out invoke may already have sent the mail (F-06, F-07).
- Both alert mails read through loaders that follow the global Alerts V2 switch while the gate certifies V1 partitions (F-13).
- Production could not be read: deployed commit, whether the per-alert and fleet mails run, and whether `logs/` persists (F-18, F-35, F-37).

**Why the change.** These must be fixed or known before the stores and the container are built.

---

## Required Changes

### 1. Production verification note (read-only)

**Where:** a file `production_verification.md` delivered with the ticket. Done by someone with production access. No code, data or configuration change, except the backup and the scratch test below.

For each item, state Confirmed or NOT VERIFIED, with evidence:
1. Deployed commit and branch, `DEPLOY_STATUS`, and which image runs (`Dockerfile.app` or the root `Dockerfile`).
2. Whether the high-severity per-alert mail is running in production and what it has sent (F-37): contents of `logs/mailing/high_severity/emin.json`, last send times.
3. Whether the fleet mails and the Monday probe have run (`logs/mailing/fleet_history/`).
4. Whether `logs/` and `data/` are persistent across deploys, and whether main and dev share them.
5. The value of the Alerts V2 switch in production (`config/alerts_v2.yaml`, `ALERTS_V2_ENABLED`).
6. Which S3 prefixes the app's mirror downloads and deletes locally. The prefix chosen for the new stores (Spec 2) must not be among them.
7. Whether S3 conditional writes (`If-None-Match: *` and `If-Match`) work on the bucket with the deployed boto3 version, tested on a scratch prefix.
8. The IAM permissions of the app role and of the dev machines on the bucket.

Before any change, back up `logs/mailing` and `logs/partitions` to S3.

### 2. Per-client partitioner gate

**Where:** the gate used by the weekly summary and the per-alert check (`partition_run_problem` and its callers).

**Current.** The newest run at or before the check time must be `ok`; the run is `failed` if any client is incomplete.

**Expected.** For client *K* checked at time *T*, take the newest run scheduled at or before *T* that day. The mail may proceed only if:
1. the run record exists and is not `running`;
2. *K*'s entry in the run is `complete` or `repaired`, with S3 verified.

A run that failed with **no** per-client result (crash, timeout, no result file) blocks every client. A run that failed only because **other** clients were incomplete does not block *K*.

Otherwise nothing is sent for *K*, the reason is logged as an error and recorded in the slot's marker, and there is no retry (as today). The reason names the run, the slot and the client.

This **replaces** the rule "the run must be `ok`". The partitioner's own run status and the Alertas page are unchanged.

### 3. Transport outcome: no retry after an unknown result

**Where:** `delivery.py` and its callers.

Map every delivery attempt to one of three outcomes:
- **accepted:** the Lambda confirmed. The mail is `sent`.
- **rejected:** the Lambda answered with an error, or there were no recipients. The attempt is `failed` and may be retried by the existing rules.
- **unknown:** a timeout or lost connection after the request left. The slot or alert is marked `unknown`, logged as an error with its own message, and **never retried automatically**.

Applied to:
1. **Weekly summary:** the retry loop retries only build failures and `rejected`. An `unknown` marker stays and nothing is re-sent.
2. **Per-alert mail:** the claim is **not** released on `unknown`. The alert is never re-mailed and is reported in the check log. `rejected` still releases the claim as today.
3. **Fleet mails:** already no retry; they record `unknown` instead of `failed` when the outcome is unknown.
4. **Manual send:** shows "outcome unknown: check the recipients' inbox before sending again". A second send needs an explicit admin action.

### 4. Alert mails read Alerts V1 only

**Where:** the weekly summary builder and the per-alert check.

- Both read V1 partitions through a V1 adapter, whatever `config/alerts_v2.yaml` or `ALERTS_V2_ENABLED` say. The Alertas page and every other consumer keep following the switch.
- When the V2 switch is on in the process, each mail check logs one warning: "alert mails read V1 while V2 is enabled".
- The per-alert handled list is not touched.

### 5. Test baseline

Record the result of the current test suite before the change, including pre-existing failures. Add the tests listed in the acceptance criteria.

---

## Functional Rules

1. Mail content, schedules and recipients do not change.
2. A gated check never reads or sends alerts. No retry of a gated slot.
3. `unknown` is never retried by any automatic path.
4. Deploy in the quiet window of Plan §12.2 (20:46–07:59, America/Santiago).
5. The Alerts V2 page and loaders are unchanged outside the mail path.
6. Existing functionality outside the mailing and the gate reader stays unchanged.

## Acceptance Criteria

- [ ] `production_verification.md` answers items 1 to 8, with each unverified item marked **NOT VERIFIED** and a reason.
- [ ] `logs/mailing` and `logs/partitions` are backed up to S3 before the first deploy.
- [ ] With client A complete and client B incomplete in the same run, A's alert mails are sent and B's are gated with a reason naming B.
- [ ] A run with no per-client result, and a run still `running`, gate every client.
- [ ] After a simulated delivery timeout, the weekly summary is not re-sent and its marker shows `unknown`.
- [ ] After a simulated timeout, the per-alert mail is not re-sent at the next checks and the alert is reported.
- [ ] A `rejected` attempt is retried as before.
- [ ] With the V2 switch on, the weekly summary and the per-alert check still read V1 and log the warning.
- [ ] The test-suite result before and after is recorded; no new failures.

### Optional considerations (not in scope)

- Removing the dead daily-frequency branch and the erratum path (F-15, F-16), after the owner's OK.

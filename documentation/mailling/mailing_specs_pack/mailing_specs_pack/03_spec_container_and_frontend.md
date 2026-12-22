# Technical Requirement — Mailing: `mailing` container and management frontend (Spec 3)

| | |
|---|---|
| **Area** | New `mailing` container and ECS service, management frontend, extractions out of `src/mailing/config.py` and `dashboard/components/`, `/admin/mailing` |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.0 |
| **Type** | New service and new screens. Mails for clients do not change |
| **Depends on** | Spec 2 live in production, with reads from S3 |
| **Normative reference** | Plan §7.1, §7.2, §7.4, §7.5, §10, §12.2 phases 5, 6 and 8. Study F-22, F-23, F-36, F-03, F-04 |
| **Master spec** | `00_MASTER_SPEC.md` |
| **Differs from the plan** | The partitioner stays in the dashboard container (master spec, change 2.1). No viewer role |

---

## Context

**Current.** Mail runs inside the dashboard process and imports dashboard UI code and auth (F-23). The partitioner and four data modules import the mailing configuration for environment helpers (F-22). The `/admin/mailing` screen previews and sends manually, but recipients and settings are read-only and the per-alert mail has no screen (F-36).

**Why the change.** The mailing must run as its own service, and the owner must be able to manage the recipients of every mailing and edit technical settings such as the send time from a frontend.

---

## Required Changes

### 1. Extractions

1. Move the environment helpers (`get_env`, `env_flag`, `is_production`) out of `src/mailing/config.py` into a neutral module. The partitioner and the data modules import the neutral one (WB-06, F-22).
2. Move the alert row preparation used by mail (`prepare_alert_rows`, `filter_prepared_rows`, `system_color`, `NO_SIGNAL_KEY`) from `dashboard/components/` into a shared module imported by both mail and pages (WB-07, F-23). Page behaviour is unchanged.
3. Replace the mail code's use of `config.users` and `dashboard.auth` with the frontend's own access check (change 4.4).

### 2. Data inventory and local cache

**Differs from the plan.** The `mailing` container does not need the dashboard's data volume.

1. List every data path the mail builders read: alert partitions, EMIN maintenance enrichment, fleet week packages and their latest pointer, `config/unit_filter.yaml`, and anything else the loaders touch. Deliver the list with the ticket.
2. The container obtains each item by targeted S3 pull (Spec 2, change 4) into its **own** local cache, and never deletes outside it.
3. If an item cannot be obtained this way, report it before building the container, with the alternative.

### 3. The `mailing` container (WB-14)

1. A new image and ECS service built from the same repository, with its own entry point: scheduler worker plus the frontend. Desired count 1. The design must stay safe with two copies, because claims are in S3.
2. Production only (`DEPLOY_STATUS`). Needs: S3 read on data prefixes, read/write on the state and config prefixes, `lambda:InvokeFunction` on the mail Lambda, health check, logs in the same logging system.
3. **Cut-over runbook**, done between slots in the quiet window:
   - deploy with schedulers off and a dry-run transport; verify it reads the store, the cache and reaches the Lambda;
   - turn the mail schedulers on in `mailing` and off in the dashboard;
   - the partitioner and its scheduler stay in the dashboard.
4. **Rollback:** turn the dashboard's mail schedulers back on and the container's off.
5. After cut-over, no mail is scheduled or sent from the dashboard process.

### 4. Management frontend (WB-15)

Served by the `mailing` container. Design as in Plan §10.1–§10.5, with these decisions.

**4.1 Screens**
- **Overview:** one row per service × client: enabled, schedule, next send, last outcome and its reason (`sent`, `gated`, `failed`, `unknown`). `unknown` is visually prominent.
- **Recipients:** per service and client; contacts grouped Cliente / Coddi Técnico / Coddi Gerencia; add, edit name, disable, remove.
- **Settings:** per service and client, the editable settings of Plan §10.2. Fixed settings are shown locked.
- **Changes:** the audit list of Spec 2, change 2.3.
- **Preview and manual send:** moved from `/admin/mailing`, same rules as today. Outside production, manual sends go only to Coddi contacts (D-6).

**4.2 Editable settings.** Recipients of every mailing; weekly summary `enabled`, weekday, time and `require_alerts` per client; per-alert `enabled` per client and added criteria; fleet `enabled` and the weekday and time of probe, critical and evolution; grace window and retry waits within bounded ranges. Time zone, weekly period definition, the 24-hour limit, the gate rule, production-only sending, templates and transport are fixed.

**4.3 When a change takes effect**
- The scheduler reads the current version at each tick (30 s).
- A change applies to slots not yet claimed. A claimed or sent slot is never affected.
- Moving a time to a moment already past today does not send today. The screen shows "next send" after the change.
- Recipient changes apply to the next send that has not started building.

**4.4 Access.** Coddi admins only, the same people who have the admin role today (`config/users.py`). Client users never reach it. The frontend verifies the dashboard's signed session so admins do not log in twice. Without a valid admin session it returns no data.

**4.5 Storage.** The config store of Spec 2. Concurrent edits are refused and reloaded. On a non-production machine the frontend reads and writes the development configuration only.

**4.6 `/admin/mailing`** redirects to the frontend once it is live.

### 5. Configuration changes after cut-over (WB-20)

Done from the frontend, not in code:
1. **CDA weekly summary:** enabled when the owner provides recipients, day and time, and whether an empty week is sent (D-4). CDA's last alert is 2026-07-09 (F-03).
2. **EMIN audience:** unchanged unless the owner names contacts per service (D-5).

### 6. Remove the constants

One week after cut-over with no edits needed, delete the schedule and recipient constants from `config.py`, and the seed-versus-constants test.

---

## Functional Rules

1. At cut-over the same mails go at the same times to the same people.
2. Only Coddi admins read or edit mailing configuration. Recipient e-mails are never shown to client users and not written to logs.
3. An enabled mail with no recipients cannot be saved.
4. Every change writes an audit entry.
5. The partitioner and its scheduler are not moved by this spec.
6. Existing functionality outside the mailing stays unchanged.

## Acceptance Criteria

- [ ] The partitioner and the data modules no longer import `src.mailing.config`.
- [ ] The mail code imports nothing from `dashboard/components/`, `dashboard.auth` or `config.users`.
- [ ] The data inventory is delivered. The container runs with no dashboard data volume mounted.
- [ ] After the cut-over no mail is scheduled from the dashboard process, and a short overlap of both schedulers sends nothing twice.
- [ ] An admin changes a recipient and a weekly time; the next send uses them, with an audit entry naming the admin.
- [ ] A change made after a slot was claimed does not affect that slot.
- [ ] A non-admin and an unauthenticated request get no data.
- [ ] A non-production frontend cannot change production recipients.
- [ ] The Overview shows the last outcome and reason of every service × client, with `unknown` highlighted.
- [ ] `/admin/mailing` redirects to the frontend.
- [ ] CDA can be enabled from the frontend with no code change.
- [ ] Rollback restores the dashboard schedulers in a test.

### Optional considerations (not in scope)

- A viewer role, a send-history view, a test-send button to the logged-in admin, failure notifications.
- Moving the partitioner out of the dashboard process.

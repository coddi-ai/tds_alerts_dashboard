# Debugging the mailing in production

| | |
|---|---|
| **Purpose** | Find out why a mail did not arrive: what should be sent, how the sending works, and the checks to run in order |
| **Code it describes** | `origin/main` 447be40 (version 2.11.0, deployed the week of 2026-12-22), every mailing switch at its default |
| **Who runs the checks** | Someone with access to the production container: its logs, its `logs/` folder and its environment variables |
| **Privacy** | Recipient addresses and the Lambda ARN are never pasted into tickets or chats. Mask them (`pa***@coddi.ai`) |

---

## 1. What mails we should be sending

All times are Chile local time (America/Santiago). Mails go out **only from production** (`DEPLOY_STATUS` = `poc` or
`production`). A local or development machine never sends a scheduled mail.

| # | Mail | Client | When | Who receives it | Conditions to send |
|---|---|---|---|---|---|
| 1 | Weekly alert summary | **Capstone** | Wednesday **08:30** | Capstone client contacts + Coddi Técnico (locked) + Coddi Gerencia | 08:00 partitioner run OK and Capstone complete. The week must have alerts (`MAILING_REQUIRE_ALERTS`): an empty week is **not** sent |
| 2 | Weekly alert summary | **EMIN** | Wednesday **12:30** | **Coddi Técnico only** (EMIN is technical-only while in test) | 12:00 partitioner run OK and EMIN complete. An empty week is sent (the "sin alertas" version) |
| 3 | Weekly alert summary | CDA | — | — | **Not sent.** CDA is configured but disabled until the owner gives recipients, day and time (D-4) |
| 4 | High-severity alert mail, one per new "Alta" alert | **EMIN** | Up to 4 times a day, **30 min after each partitioner slot** (08:30, 12:30, 16:30, 20:30) | Coddi Técnico | That slot's partitioner run is OK. Only alerts that became high-severity **after** the first check: see the note below |
| 5 | Fleet mail "Problemas críticos" | **EMIN** | Monday **16:30** | Coddi Técnico | The EMIN fleet package for the cut of the day before (Sunday) is published |
| 6 | Fleet mail "Evolución" | **EMIN** | Thursday **18:00** | Coddi Técnico | The fleet package for Wednesday's cut is published. Compares against what Monday's mail showed |
| 7 | Fleet availability probe | EMIN | Monday 08:00 | — | **Sends nothing.** It only records whether the package for mail 5 is there |
| 8 | Per-alert mail, 24 h rule (Spec 4 engine) | EMIN | After each partitioner slot | — | **Sends nothing.** Disabled in `config/per_alert_mail.yaml` (`enabled: false`), and it only runs in shadow mode |

What we expected **last week** (deployed Tuesday 2026-12-22):

| Date | Expected |
|---|---|
| Wed 2026-12-23 08:30 | Capstone weekly summary, period 14–20 Dec, **only if that week had Capstone alerts** |
| Wed 2026-12-23 12:30 | EMIN weekly summary, period 14–20 Dec, to Coddi Técnico |
| Thu 2026-12-24 18:00 | EMIN "Evolución", **only if** the package for the 23 Dec cut was published |
| Mon 2026-12-28 16:30 | EMIN "Problemas críticos", **only if** the package for the 27 Dec cut was published |
| Every day after 08/12/16/20 h | EMIN high-severity mails, **only if** a new "Alta" alert appeared |

**First-check rule of the high-severity mail.** The first check that ever runs records every existing high-severity
alert as "baseline" and mails none of them. The log says `activated for emin: N existing high-severity alert(s)
recorded as baseline, none mailed`. After that, only new ones are mailed. A week with no new "Alta" alert sends
nothing, and that is correct.

**"Coddi Técnico"** is the fixed technical list in `src/mailing/config.py` (`CODDI_RECIPIENTS["technical"]`). If nobody
on it received the EMIN mails, the problem is not the client list.

---

## 2. How the solution is implemented

### 2.1 Where it runs

```
dashboard container (Dockerfile, gunicorn: 1 worker, 8 threads)
└── dashboard/app.py, on import (never under pytest):
    ├── start_mailing_scheduler()    src/mailing/scheduler.py      a thread that wakes every 30 s
    │     tick()               weekly summaries          → service.run_scheduled(client, date)
    │     tick_high_severity() high-severity checks      → high_severity_alert.run_check(client, date, slot)
    │     tick_fleet_history() fleet mails + probe       → fleet_history_job.run_check / run_probe
    │     tick_per_alert()     Spec 4 engine (shadow)    → per_alert_engine.run_check   (sends nothing)
    │     tick_rehearsal()     rehearsal, off by default → rehearsal.run
    ├── start_partition_scheduler()  src/data/partition_scheduler.py
    │     08:00 / 12:00 / 16:00 / 20:00   scripts/partition_alerts.py (consolidated CSV → weekly Parquet + S3)
    │     10:30                           fleet status build
    └── start_hourmeter_scheduler(), ...
```

There is no separate mailing container in production yet. `Dockerfile.mailing` and the management frontend exist but
are not deployed (Spec 3 cut-over not done), so the dashboard container sends everything.

### 2.2 The life of one scheduled mail

1. **The slot is due.** At every tick the scheduler asks whether `now` is inside `[send time, send time + 15 min)`
   (`MAILING_SCHEDULER_GRACE_MINUTES`, default 15). There is **no catch-up**: if the process is down or restarting
   during those 15 minutes (a deploy at 08:30 on a Wednesday, for example), that mail is not sent that week.
2. **Claim.** An exactly-once marker file is created with `O_CREAT|O_EXCL` in `logs/mailing/` (`MAILING_STATE_DIR`).
   The weekly summary is claimed for the **ISO week of its period**, so it is never sent twice in a week, even if
   the send day changes. If the marker already exists, the run is `skipped`.
3. **Partitioner gate.** The newest partitioner slot scheduled at or before the send time that day must exist, have
   `status=ok`, and list the client as `complete` or `repaired` (per-client rule, Spec 1). If not, nothing is built
   and the marker says `failed: partitioner dependency: …`. A gated mail is **not** retried later.
4. **Data sync.** The S3 mirror of `MultiTechnique Alerts/` runs into the data root (`SYNC_DATA`, default on). A failed
   sync only logs.
5. **Data rules.**
   - Capstone needs at least one alert in the period.
   - Every mail stops if the data cannot be read: "data unavailable" is never sent as an empty mail.
   - Alert mails always read the **V1** alerts, even with Alerts V2 switched on (Spec 1).
   - The fleet mails check that the package cut is the expected day.
6. **Build.** The HTML is built from templates in `src/mailing/templates/`.
7. **Recipients.** These come from `recipients.scheduled_emails` (constants in `src/mailing/config.py`). If the store
   switches are on, they come from the config store instead.
8. **Transport.** boto3 calls `lambda.invoke` on `LAMBDA_FUNCTION_NAME` (the ARN, whose region is taken from the ARN)
   with `InvocationType=RequestResponse`, one attempt, and a 60 s read timeout. The Lambda sends the mail.
   - **Accepted:** HTTP 200, no `FunctionError`, and a body status of 200.
   - **Rejected:** any error. It is retried with growing waits (`MAILING_RETRY_DELAYS`).
   - **Unknown:** a read timeout or a closed connection. The mail may have gone out, so it is **never** retried.
9. **Record.** The marker is updated to `sent`, `failed` or `unknown`, with the attempts, the number of recipients and
   the gate decision.

### 2.3 Switches (environment variables) and their defaults

| Variable | Default | Effect when changed |
|---|---|---|
| `DEPLOY_STATUS` | — | Must be `poc` or `production`, or **no scheduler starts at all** |
| `MAILING_SCHEDULER_ENABLED` | `true` | `false` stops every mail on that machine |
| `MAILING_SCHEDULER_HOST` / `MAILING_PROCESS_ROLE` | `dashboard` / `dashboard` | The mail schedulers run only where they are equal. `MAILING_SCHEDULER_HOST=mailing` on the dashboard **stops all mail** (no mailing container is deployed) |
| `LAMBDA_FUNCTION_NAME` | — | The mail Lambda ARN. Missing = nothing can be sent |
| `MAILING_TRANSPORT` | `lambda` | `dry-run` = the Lambda is invoked in `DryRun` mode and **nothing is ever sent** |
| `ALERT_PARTITIONS_SCHEDULER_ENABLED` | `true` | `false` = no partitioner runs, so the weekly and high-severity mails are all gated |
| `ALERT_PARTITIONS_TIMES` | `08:00,12:00,16:00,20:00` | Moving a slot after a send time gates that mail |
| `SYNC_DATA` | `true` | Pre-send S3 mirror |
| `MAILING_STATE_DIR` / `ALERT_PARTITIONS_STATE_DIR` | `logs/mailing` / `logs/partitions` | Where the markers live (`./logs` is a mounted volume in docker-compose) |
| `MAILING_CONFIG_SOURCE` | `code` | `store` + an unseeded store = **no schedules at all** |
| `MAILING_STATE_READ` | `files` | `store` + an unreachable store = **nothing is sent** (it fails closed) |
| `MAILING_STATE_DUAL_WRITE`, `MAILING_GATE_SOURCE`, `MAILING_PRESEND_PULL`, `PARTITIONER_RUN_RECORD`, `MAILING_STORE_*` | off / legacy | Spec 2 stores. Leave them at their defaults unless the rollout says otherwise |
| `MAILING_REHEARSAL_AT`, `MAILING_REHEARSAL_RECIPIENTS` | unset | One rehearsal run, see section 5 |

### 2.4 Files

| What | Where |
|---|---|
| Schedules, recipients, client lists | `src/mailing/config.py` (`MAILING_SCHEDULES`, `MAILING_RECIPIENTS`, `CODDI_RECIPIENTS`, `HIGH_SEVERITY_ALERT_CLIENTS`, `FLEET_HISTORY_*`) |
| Scheduler | `src/mailing/scheduler.py` |
| Weekly summary | `src/mailing/service.py` (`run_scheduled`), `alert_summary.py`, `templates/alert_summary.html` |
| High-severity mail | `src/mailing/high_severity_alert.py`, `high_severity_store.py` |
| Fleet mails | `src/mailing/fleet_history_job.py`, `fleet_mail.py`, `fleet_history_store.py` |
| Transport | `src/mailing/delivery.py` |
| Partitioner gate | `src/data/partition_scheduler.py` (`gate_decision`, `partition_run_problem`) |
| Markers (mail) | `logs/mailing/week_{client}_{YYYY-Www}.json`, `logs/mailing/scheduled_{client}_{date}.json`, `logs/mailing/high_severity/…`, `logs/mailing/fleet_history/…` |
| Markers (partitioner) | `logs/partitions/partitions_partition_{HHMM}_{date}.json` |

---

## 3. EMIN alert mails: check these first

EMIN has two alert mails: the **weekly summary** (Wednesday 12:30) and the **high-severity mail** (one per new "Alta"
alert, checked at 08:30, 12:30, 16:30 and 20:30). Check them in this order.

**A. Who should receive them.** Both go to **Coddi Técnico only**. EMIN is in `SCHEDULED_TECHNICAL_ONLY_CLIENTS`
(`src/mailing/config.py`), so the EMIN client contacts in `MAILING_RECIPIENTS["emin"]` receive **nothing**, by design.

If you expect EMIN people to receive the mail, that is a configuration decision (remove `"emin"` from that set), not
a fault. If Coddi Técnico did not receive them either, continue.

**B. Did anything run for EMIN at all?**

```bash
ls -la logs/mailing/ | grep emin                    # week_emin_2026-W51.json, week_emin_2026-W52.json, high_severity_HHMM_emin_*.json
cat logs/mailing/high_severity/emin.json | head -c 400   # activated_at + handled list (alert ids only, no addresses)
```

| Finding | Meaning |
|---|---|
| No `high_severity_*_emin_<date>.json` markers at all | The checks never ran: the scheduler did not start (step 1 of section 4), or `HIGH_SEVERITY_ALERT_CLIENTS` does not include `emin` (the start line says `high-severity alert e-mails for nobody`) |
| Markers with `failed`, `partitioner dependency: …` | Every check was gated: EMIN was not `complete` in the slot's partitioner run (step 3 of section 4). Common when the EMIN source CSV is stale |
| Markers with `failed`, `the alerts have no 'severity' column` | The production V1 partitions of EMIN lack `severity`. The mail reads V1 only (Spec 1). Locally, on 2026-12-22, the V1 partitions had the column, with 434 `high` rows in the last weeks |
| Markers `ok` with `sent=0` every time | The checks run but find no **new** Alta alert. Go to C |

**C. The baseline trap (most likely when the checks run but send nothing).** On its first check, the high-severity
mail records every existing Alta alert as "handled" and mails none of them. That is `activated_at` in
`logs/mailing/high_severity/emin.json`.

**If `logs/mailing` is not on a persistent volume in production, every deploy or container restart starts from an
empty folder.** The next check then re-activates and swallows every Alta alert present at that moment. The log says
`high-severity alerts: activated for emin: N existing high-severity alert(s) recorded as baseline, none mailed`
after each restart.

How to tell:
- Several `activated for emin` lines in the log, one per deploy or restart.
- `activated_at` equal to the last deploy time.
- The weekly `week_emin_…` markers disappearing between deploys.

The fix is a persistent volume for `logs/` (docker-compose mounts `./logs`; check the same holds in the production
task definition), or the S3 state store of Spec 2 (`MAILING_STORE_BACKEND=s3` + dual-write, then store reads).

**D. EMIN alerts arrive late.** EMIN's alerts reach the consolidated CSV about two days after their timestamp (the
53 h lag found in ticket 05). This does not drop high-severity mails, because eligibility does not depend on the
alert date. It does mean a mail can come two days after the event. The weekly summary covers the previous Monday to
Sunday, so the last days of a week may be missing on Wednesday.

**E. Prove the chain end to end.** Run the rehearsal (section 5). It builds EMIN's weekly summary and its newest
high-severity mail from production data and sends them to Coddi addresses only, writing nothing the real mails read.
- If they arrive: transport and templates work, and the cause is in B or C.
- If they come back `gated`: the cause is the partitioner (step 3 of section 4).

---

## 4. What to check, in order (every mail)

The steps go from causes that stop **every** mail to causes that stop one. When nothing at all has arrived for a
week, the cause is almost always in steps 1–3 or 5.

### Step 0. Is 2.11.0 actually running?

- The login page shows the version as a footnote. It must say **2.11.0** or later.
- Check the deploy pipeline finished, and that the container restarted after it.

### Step 1. Did the mail scheduler start?

Search the container log from the last start:

| Log line | Meaning |
|---|---|
| `mailing scheduler started (tz=America/Santiago, clients=['capstone', 'emin'], high-severity alert e-mails for ['emin'], fleet-history e-mails for ['emin'], config=code, state reads=files, dual-write=False)` | Good. Check that the clients and sources are as shown here |
| `mailing scheduler not started: the environment is not production` | `DEPLOY_STATUS` is missing or not `poc`/`production` |
| `mailing scheduler not started: MAILING_SCHEDULER_ENABLED=false` | Switched off |
| `mailing scheduler not started: the mail schedulers run in the mailing process (MAILING_SCHEDULER_HOST)` | `MAILING_SCHEDULER_HOST=mailing` on the dashboard. Set it back to `dashboard` (or unset it) |
| neither line | The app did not import `dashboard/app.py` normally. Check the gunicorn command (`dashboard.app:server`) and do not use `--preload`: the scheduler thread would be started in the gunicorn master and lost in the worker |
| `clients=[]` | `MAILING_CONFIG_SOURCE=store` with an empty or unreadable store. Unset it |

Also check that **the process was up during the send windows**: Wednesday 08:30–08:45 and 12:30–12:45, Thursday
18:00–18:15, Monday 16:30–16:45. A restart or a deploy inside a window loses that slot.

### Step 2. Did the slot fire, and what did it record?

List the markers (contents hold no addresses, only counts):

```bash
ls -la logs/mailing/ logs/mailing/high_severity logs/mailing/fleet_history
cat logs/mailing/week_emin_2026-W51.json logs/mailing/scheduled_emin_2026-12-23.json
cat logs/mailing/week_capstone_2026-W51.json logs/mailing/scheduled_capstone_2026-12-23.json
```

| Marker | Meaning | Go to |
|---|---|---|
| **No marker** for that date or week | The slot never fired: the scheduler was not running (step 1), the process was down in the window, or the container clock or timezone is wrong (`date` inside the container; the code converts to America/Santiago itself) | Step 1 |
| `status: claimed` / `sending` and nothing else | The process died mid-send. Nothing re-sends it that week | Logs around that time |
| `failed`, `partitioner dependency: …` | Gated by the partitioner | Step 3 |
| `failed`, `no alerts: …` | Capstone: the week had no alerts, so by rule no mail | Step 4 |
| `failed`, any other reason after N attempts | Build or transport failure | Steps 4 and 5 |
| `unknown` | The Lambda did not answer in 60 s. The mail **may** have been sent | Step 6 |
| `sent` | The Lambda accepted it. The problem is after the Lambda | Step 6 |

Log lines to search on the same days:
- `mailing: scheduled send NOT SENT, partitioner dependency not met (client=… date=…): …`
- `mailing: scheduled send NOT SENT, no alerts generated (client=… date=…): …`
- `mailing: scheduled send FAILED after N attempts …`
- `mailing: scheduled send outcome UNKNOWN …`
- `mailing: scheduled run already claimed …`: a marker already existed, so it was skipped

### Step 3. Did the partitioner run, and did it find the client complete?

```bash
cat logs/partitions/partitions_partition_0800_2026-12-23.json   # Capstone 08:30 depends on it
cat logs/partitions/partitions_partition_1200_2026-12-23.json   # EMIN 12:30 depends on it
```

- The file must exist, with `"status": "ok"`, and list the client as `complete` or `repaired`.
- Every gate decision is logged on one line:
  `mail gate | service=… client=… check_at=… slot_used=08:00 run_id=… run_status=… client_status=… … | result=gated reason=…`
- **No file:** the partitioner did not run. Check its own start log and `ALERT_PARTITIONS_SCHEDULER_ENABLED`, and look
  for `partition scheduler not started`.
- **`failed`, or the client `incomplete`:** read the run log. This has happened before when the source CSV was stale
  (see the 2026-12-04 and 2026-12-09 partitioner incidents). Over the holidays (24–25 Dec), stale sources are likely.
- **The run finished after the send time:** the 08:00 run must have finished by 08:30 for Capstone, and the 12:00
  run by 12:30 for EMIN. A long run gates the mail.

### Step 4. Data and build

- `alert data UNAVAILABLE, nothing is built (client=… period=…)`: the partitions could not be read, or the client has
  none. Check that `data/alerts/golden/<client>/` exists on the container (the S3 mirror ran) and is readable.
- `mailing: report builder failed` / `could not be built`: a code or template error. The traceback is in the log.
- Capstone `no alerts`: count Capstone alerts for the period on the Alertas page (same rule, the temporary unit
  filter does not change the count).
- Fleet mails: `fleet mail gate: expected_day=… cut_found=… run=… reason=…` means the package of the expected cut
  was not published (`data/fleet_history/golden/emin/<ISO week>/latest.json`). Monday's probe record
  (`logs/mailing/fleet_history/fleet_probe_emin_<date>.json`) says whether it was there at 08:00.

### Step 5. The transport (the mail Lambda)

| Log line | Cause | Fix |
|---|---|---|
| `mailing: LAMBDA_FUNCTION_NAME is not configured` | Variable missing in production | Set it to the mail Lambda **ARN** (the region comes from the ARN). A `LAMBDA_URL` is not what the app uses |
| `mailing: Lambda invoke failed (AccessDeniedException)` | The task role cannot `lambda:InvokeFunction` | IAM policy of the container role |
| `mailing: Lambda invoke failed (ResourceNotFoundException)` | Wrong ARN or region | Check the ARN |
| `mailing: Lambda invoke failed (EndpointConnectionError / NoCredentialsError)` | Network or credentials | Container network, role |
| `mailing: DRY RUN, nothing sent` | `MAILING_TRANSPORT=dry-run` was left set | Unset it |
| `mailing: send REFUSED by the rehearsal guard` | Only inside a rehearsal (a recipient outside the list). Never on real sends | — |

### Step 6. The Lambda accepted it but nobody received it

- Open the mail Lambda's CloudWatch logs at the time of the send. Check the invocation exists, its status, and the
  SES (or provider) response.
- SES:
  - Is the account out of the sandbox, or are the recipients verified?
  - Is the sender identity verified?
  - Is any recipient on the suppression list (an earlier bounce)?
  - Check the bounce and complaint notifications.
- Spam and quarantine folders of the recipients, and the organisation's mail filters (Google Workspace / Microsoft 365
  admin message trace).
- For an `unknown` marker, the same checks say whether the mail went out. **Do not resend until you know.**

### Step 7. Mail-specific causes

- **High-severity:** no mail for a whole week is normal if no **new** "Alta" alert appeared after the first check.
  Look for `activated for emin …` (first check) and `high-severity alerts: check NOT RUN, partitioner dependency not
  met …`. Alerts stuck as `sending` are logged as `… stuck as 'sending' …` and are never re-sent automatically.
- **Per-alert (Spec 4):** sends nothing by design (`enabled: false`, shadow).
- **CDA:** sends nothing by design (disabled).
- **Fleet mails:** EMIN only. They depend on the producer publishing the weekly package on time (`expected_day`).

---

## 5. Test the whole chain now: the mail rehearsal

To check delivery without waiting for Wednesday, run a rehearsal. It sends every mail once, from real production
data, to a fixed list of Coddi addresses (only `@coddi.ai`, enforced in the transport). Subjects start with
`[PRUEBA]`. It writes nothing the real mails read, so it does not block or change any real send.

Two ways:

1. **Scheduled:** set `MAILING_REHEARSAL_AT=2026-12-29T11:30` (a few minutes after the container is up, Chile time)
   and `MAILING_REHEARSAL_RECIPIENTS=patricio@coddi.ai,<other>@coddi.ai`. It runs once inside
   `[AT, AT + 15 min)`. Remove the variables afterwards.
2. **By hand, in the production container:**
   ```bash
   MAILING_REHEARSAL_RECIPIENTS=patricio@coddi.ai,<other>@coddi.ai python scripts/mailing_rehearsal.py --show
   MAILING_REHEARSAL_RECIPIENTS=patricio@coddi.ai,<other>@coddi.ai python scripts/mailing_rehearsal.py --now
   ```
   `--show` prints the environment, the transport and whether it may send. `--now` prints one line per mail
   (`sent`, `gated`, `stopped` or `failed`, with the reason).

How to read the result:

| You receive | It means |
|---|---|
| The report mail and the mails | Scheduler, data, templates and transport all work. Look again at the slot timing (step 1 windows) and the markers (step 2) |
| Only the report mail, with mails `gated` | The transport works. The partitioner gate is what stops the real mails (step 3) |
| Nothing, and `--now` printed `failed` with a transport reason | Transport problem (step 5) |
| Nothing, but `--now` says `sent` | The Lambda accepted it. Delivery problem (step 6) |
| `--now` says `not run` | Read the log line: not production, a bad recipient list, or the slot already claimed |

The rehearsal's own record is `logs/mailing/rehearsal/<slot>.json`. It holds counts and reasons, no addresses.

---

## 6. What to report back

For each missing mail, record:
- the marker content (status and detail);
- the `mail gate |` line;
- the partitioner marker of the slot;
- any transport line;
- for a `sent` marker, the Lambda invocation status.

Add the rehearsal result. With that, the cause is in one of the steps above.

Do not:
- delete or edit markers to force a resend, unless the person responsible approves it (a resend goes to clients);
- run `--sync-s3`, or any S3 write, from a development machine;
- paste recipient addresses or the Lambda ARN into the ticket.

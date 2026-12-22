# Mailing container: cut-over and rollback (Spec 3, change 3)

Status: written 2026-12-21. Built in the working copy, not deployed, not committed.

## What exists

- **Image:** `Dockerfile.mailing`, which uses the same code and `requirements.txt` as the dashboard.
  - Entry point: `gunicorn src.mailing_frontend.wsgi:app`, one worker, port 8060.
  - Health check: `GET /health` (no session needed). It answers `status`, `role` and `environment` and returns no data.
- **Process role:** the image sets `MAILING_PROCESS_ROLE=mailing`. The dashboard keeps the default `dashboard`.
- **Scheduler host:** `MAILING_SCHEDULER_HOST` decides which process runs the mail schedulers. Set the same value in
  both services. A process runs them only when its role equals the host, in production, with
  `MAILING_SCHEDULER_ENABLED` not `false`. The default `dashboard` is today's behaviour.
- **Management frontend:** Resumen, Destinatarios, Configuración, Cambios, Vista previa y envío manual.
  - Access: Coddi admins only, verified from the dashboard's signed session cookie. Everything else gets 403 and no
    data. POST requests need the CSRF token kept in the session.
  - The frontend must therefore:
    - use the **same `SECRET_KEY`** as the dashboard;
    - be served on the **same host**, under a path the dashboard's `session` cookie reaches. For example, put the
      dashboard at `/alerts-dashboard` and the frontend at `/alerts-dashboard/mailing/` behind the load balancer.
      Otherwise make the cookie path `/`.
- **Redirect:** once `MAILING_FRONTEND_URL` is set on the dashboard, `/admin/mailing` sends admins to the frontend.
- **Dry-run transport:** `MAILING_TRANSPORT=dry-run` invokes the mail Lambda with `InvocationType=DryRun`. That checks
  permissions and parameters and sends nothing. Every send is recorded as rejected, never as sent.

## Prerequisites, in order

Each step is a separate, approved change.

1. Spec 1 is deployed and its verification note (`production_verification.md`) is filled in.
2. **Store dual-write.** On the dashboard, set `MAILING_STORE_BACKEND=s3` and `MAILING_STATE_DUAL_WRITE=true`,
   then `PARTITIONER_RUN_RECORD=true`. Run `scripts/mailing_store.py import-legacy`, then `compare` until there are no
   differences.
3. **Store reads.** On the dashboard, set `MAILING_STATE_READ=store` and `MAILING_GATE_SOURCE=record`. Seed the config
   (`seed-config`), then set `MAILING_CONFIG_SOURCE=store`. Watch one full week.
4. Fix the data gap in `mailing_container_data_inventory.md`, or keep `MAILING_PRESEND_PULL=mirror` on the mailing
   container.

## Cut-over

1. Deploy the mailing service with:
   - the same store variables as the dashboard;
   - `MAILING_SCHEDULER_HOST=dashboard`;
   - `MAILING_TRANSPORT=dry-run`.
   The frontend is live. It sends nothing, because it does not host the schedulers yet.
2. Check the frontend as an admin and as a non-admin (403). Check that `/health` answers.
3. Set `MAILING_FRONTEND_URL` on the dashboard.
4. **Rehearsal (optional, outside a send window):**
   - Set `MAILING_SCHEDULER_HOST=mailing` on both services. The mailing container claims slots and dry-runs them.
   - Check the logs (`DRY RUN, nothing sent`) and check that the claims are recorded as rejected.
   - A claim blocks its slot whatever its outcome, and the weekly-summary claim covers the client's **whole ISO
     week**. A dry-run that claims a real slot therefore cancels that week's summary, unless the claim is removed
     with the user's approval. Rehearse in a week where that is acceptable, or only with a manual preview.
5. **Switch:** remove `MAILING_TRANSPORT` from the mailing service and set `MAILING_SCHEDULER_HOST=mailing` on both
   services. Watch the next scheduled send of each service.

## Rollback

1. Set `MAILING_SCHEDULER_HOST=dashboard` on both services. The dashboard schedules mails again; the store keeps the
   claims, so nothing is sent twice.
2. Unset `MAILING_FRONTEND_URL` on the dashboard to bring the old `/admin/mailing` page back.
3. The store switches roll back on their own, in reverse order (`MAILING_CONFIG_SOURCE=code`,
   `MAILING_STATE_READ=files`, ...).

## Left for after the cut-over (Spec 3 §5-§6)

- Enabling CDA's weekly summary. It is seeded disabled and is a frontend edit once live.
- Removing the code constants (`config.py` schedules and lists) once the store has been the source for a full cycle.

## Mail rehearsal: test each phase in production

`src/mailing/rehearsal.py` sends every mail once, from real production data, to a fixed list of Coddi addresses.
It writes nothing the real mails read.

**Settings**
- `MAILING_REHEARSAL_AT=2026-12-29T11:00`: Chile local time. The scheduler runs it once, inside the grace window
  (15 minutes by default), with no catch-up.
- `MAILING_REHEARSAL_RECIPIENTS=patricio@coddi.ai,francisco@coddi.ai`: `@coddi.ai` only, at most 5.
- By hand: `python scripts/mailing_rehearsal.py --show` lists what it covers; `--now` runs it now. Both work in
  production, or anywhere with `MAILING_TRANSPORT=dry-run`.

**What it sends**
- the weekly summary of every client, CDA included (marked as disabled);
- the two fleet mails, built as on the last Monday and the last Thursday;
- the newest high-severity alert;
- the newest per-alert mail;
- a final report to the same list.

Every subject starts with `[PRUEBA]`. A mail the partitioner gate or its data rule would stop is not built, and the
report says why.

**Guarantees**
- The transport refuses any recipient outside the list (`delivery.restricted_to`), whatever built the list.
- No weekly claim, no high-severity or per-alert record, no fleet record, and no Seguimiento entry is written. The
  only record is `logs/mailing/rehearsal/<slot>.json` (and `claims/rehearsal/` in the store when the store is on).
  That record holds no addresses.
- The rehearsal runs in the process that hosts the schedulers, so set `MAILING_REHEARSAL_AT` there. Unset it
  afterwards.

**When to pick the moment**
- Choose a time after a partitioner slot has finished (e.g. 11:00, after the 08:00 run) and away from the real
  sends: Monday 16:30, Wednesday 08:30 and 12:30, Thursday 18:00, and 30 minutes after each partitioner slot.
- A rehearsal can be repeated after each phase (Spec 1 deploy, store switches, container cut-over). Each run is
  that phase's evidence.

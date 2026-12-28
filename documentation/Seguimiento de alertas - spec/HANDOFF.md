# Handoff: Seguimiento de alertas

Status on 2026-12-28, checked against `origin/dev` `d111177` (version 2.11.0).

Seguimiento de alertas is the page where CODDI and the client review open alerts each week and record what was done about them. It is built and merged to `dev` and `main`. It is switched on for EMIN and off for Capstone and CDA. **Before anyone relies on it in production, go through [What is left](#what-is-left):** we have no evidence of a run against the real S3 bucket.

## Where to start

1. Look at the mockups in `Seguimiento de alertas - spec UI v2/mockups/` (01 to 03 are the review screens, 04 the summary, 05 another client).
2. Read this file.
3. Open the specs when you need the detail of a rule. Code comments cite them by section (`spec §4.5`).

| Document | Covers | Still valid? |
|---|---|---|
| `Seguimiento de alertas - spec/spec_seguimiento_alertas.md` | v1.0: events, saving, roles, Resumen, Excel | Yes, except the parts UI v2 replaces (listed in UI v2 §1.3) |
| `Seguimiento de alertas - spec/spec_seguimiento_alertas_data_pipeline.md` | Backfill, hourly job, S3 | Yes |
| `Seguimiento de alertas - spec UI v2/spec_seguimiento_alertas_ui_v2.md` | Current Revisión screens, unit status, client configuration | Yes, the latest |

The v1 mockups of screens 1 to 3 are kept as history. The code differs from the specs in a few places, listed in [Differences from the specs](#differences-from-the-specs).

## What we built

The page is at `/monitoring/alert-followup` (service id `monitoring-alert-followup`) and has two tabs:

- **Revisión**: the fleet list, then one unit, then one alerta. People answer Sí / En evaluación / No, one by one or for all pending alertas of a unit, and can add action, result, responsible and quality feedback.
- **Resumen**: the state on a chosen date compared with an earlier one, with charts and an Excel download.

An hourly job creates and closes the alertas from the client's data. The sidebar badge counts units with something new.

### Terms

| Term | Meaning |
|---|---|
| **Alerta** (UI) | One detección. It is answered on its own (`split_detections`). |
| **Stored item** (events, pipeline) | One system of one unit from one source. It can group many raw alerts. |
| **Detección** | One raw alert or evidence row inside a stored item. |
| **Novedad** | An alerta with evidence dated after the reference day: the last day before today on which any response was saved for that client. With no earlier responses, everything is new. |
| **Unit status** | Anormal / Alerta / Normal / Sin estado. Says how the machine is. |
| **Follow-up status** | Con acción / En evaluación / Sin acción / Sin respuesta. Says what was answered. |

## How it works

```
alerts · fleet history · predictive
        │  hourly job or manual script
        ▼
system events ─┐
               ├─► immutable JSON files ─► read model ─► Revisión, Resumen, Excel, badge
user responses ┘   (S3 first, then disk)      ▲
                                              └── unit status, read when the page is drawn
```

**Nothing is ever edited.** Each detection, resolution or answer is a new JSON file. The current state is recomputed from those files, so two people saving at once cannot overwrite each other and any past date can be rebuilt.

```
data/alert_followup/bronze/{client}/events/dt=YYYY-MM-DD/{utc}_{event_id}.json
data/alert_followup/bronze/{client}/deliveries/dt=YYYY-MM-DD/{utc}_{delivery_id}.json
data/alert_followup/run_status/{client}.json      (this machine only, not in S3)
```

In S3 the events and deliveries sit under `MultiTechnique Alerts/alert_followup/`.

| Event | Written by | When |
|---|---|---|
| `item_detected` | Job | A unit and system is flagged for the first time |
| `item_evidence_added` | Job | An open item has new evidence |
| `item_reclassified` | Job | The classification changed with no new evidence |
| `item_resolved` | Job | The source was read correctly and no longer flags it |
| `item_reopened` | Job | A resolved item is flagged again |
| `response_saved` | Screen | Someone answers. One event per stored item, naming the answered detecciones in `detection_ids` |

### Rules to keep

- **A response counts as saved only when S3 accepted it.** On failure the screen says so and keeps the text. Machines that are not production save to local disk and show "modo local".
- **Repeating is safe.** Job event ids are derived from the content, and bulk answers derive theirs from the `batch_id`. A second click or a second run writes nothing.
- **A source that fails to load never resolves anything.** Also, if one run would resolve at least 5 items and at least half of a source's open ones, those resolutions are held back and the run is marked `guarded`. After checking that the change is real, use `--force-resolve`.
- **The job sees every unit; each viewer sees only theirs.** `unit_filter` is applied when reading. Never store a filtered result.
- **The role comes from the server session**, never from the browser.
- **Unit status is never stored in events.** EMIN uses the same function and delivery as Histórico de flota, so both pages agree. Capstone and CDA use the General tab.

## Where the code is

| To change... | Go to |
|---|---|
| Sources, status source or KPI tiles per client | `config/alert_followup.yaml` |
| Whether a client sees the page | `config/client_services.json` |
| How a source becomes alertas | `src/data/alert_followup_pipeline.py` (pure logic), `alert_followup_sources.py` (reading) |
| How a run is executed | `scripts/build_alert_followup.py`, `src/data/alert_followup_runner.py` |
| When the hourly job runs | `src/data/alert_followup_job.py`, called by `partition_scheduler.py` |
| Saving and S3 | `src/data/alert_followup_store.py`, `alert_followup_s3.py` |
| Any number on screen | `src/data/alert_followup_model.py` |
| Filters, ordering, evidence rows, next pending | `src/data/alert_followup_view.py` |
| Unit status, freshness strip | `src/data/alert_followup_unit_status.py`, `alert_followup_freshness.py` |
| Roles and client access | `src/data/alert_followup_access.py` |
| Layout and look | `dashboard/tabs/tab_alert_followup.py`, `dashboard/components/followup_widgets.py`, `dashboard/assets/alert_followup.{css,js}` |
| Clicks and saving from the page | `dashboard/callbacks/alert_followup_callbacks.py` |
| Excel | `src/data/alert_followup_export.py` |
| Texts | `src/i18n/locales/{es,en}.json`, keys `alert_followup.*` |
| Sidebar badge | `_followup_pending_count` in `dashboard/layout.py` |
| Record of which alerts were e-mailed | `_record_followup` in `src/mailing/service.py` and `high_severity_alert.py` |

`src/data/ai_evaluation_store.py` also uses helpers from `alert_followup_s3.py`, so check it when you change that file.

## Running it locally

```bash
# What each source holds. Writes nothing.
python scripts/build_alert_followup.py --preflight

# Create 14 days of local data. --allow-stale is needed if your local sources are old.
python scripts/build_alert_followup.py --backfill --days 14 --allow-stale

# What the hourly job does, without S3. Add --dry-run to only print the events.
python scripts/build_alert_followup.py --incremental --client emin
```

**Do not add `--sync-s3` on a development machine.** It writes to the shared bucket. Without it, the script stays local.

Tests (161, about 20 seconds, all passing on `d111177`):

```bash
ALERTS_V2_ENABLED=0 python -m pytest tests/test_alert_followup_data.py tests/test_alert_followup_pipeline.py tests/test_alert_followup_ui.py tests/test_alert_followup_v2.py
```

In PowerShell, set `$env:ALERTS_V2_ENABLED = "0"` first. With Alerts V2 on, unrelated tests in the wider suite fail.

The screens were also checked in a browser on 2026-12-21, with real EMIN data and with Capstone forced on. That used throwaway scripts that are not in the repo.

### The hourly job

It runs only in production, Monday to Friday from 08:15 to 17:15 (America/Santiago). The `ALERT_FOLLOWUP_*` variables that control it are documented at the top of `alert_followup_job.py`. The outcome of the last run is in `run_status/{client}.json` and in the freshness strip of the page.

## What is left

### To go live

We have not confirmed any of these in production.

1. **Register the page** `monitoreo.seguimiento_alertas` in the production auth registry (`pages.json`). That file is not in git; the entry exists only in a local copy:
   ```json
   {"page_id": "monitoreo.seguimiento_alertas", "display_name": "Seguimiento de alertas", "path": "/monitoring/alert-followup", "tab": null}
   ```
2. **Run the first backfill on the production machine**, following Appendix B of the pipeline spec. S3 writes, the run lock and permissions have only been tested with stand-ins, never on the real bucket.
3. **Check the first hourly runs.** The freshness strip shows "desconocido" until the job has run on the machine that serves the page.

### Decisions for the product owner

| Question | What the code does today |
|---|---|
| Which status should Capstone and CDA units show? | General tab |
| Is the "Seguimiento" level of Histórico de flota Normal? | Yes, shown as Normal |
| Should Resumen and Excel show the unit status of the chosen date? | No, they show the current status |
| Is the last day with a response the right start for "novedades"? | Yes, and evidence from that same day is not new |
| When do Capstone and CDA get the page? | Off (`display: false`) |
| What goes in the Excel sheet "Guía sesión"? | A placeholder, until `config/alert_followup_session_guide.yaml` exists (`title` and `rows`) |
| What goes in the "Beneficios" column? | Exported empty |

### Known gaps

- **Alerts V2 will change the alert set.** The job reads alerts through the shared loader, so it follows the V2 switch (off on `dev`). V2 has fewer alerts with different ids, so turning it on could resolve many items or trigger the guard. Agree on a plan first.
- **"Informada" can miss e-mails.** The fleet-history mails and the new per-alert mail (off by default) do not record what they sent. The follow-up run also downloads only events from S3, not deliveries, so if the separate mailing container sends the mail, the page may not know until its next start-up download.
- **Alerts already handled are not silenced.** This was goal 2 of the v1 spec and is out of scope. Responses already store the fields it would need.
- **Speed over time is not measured.** The page reads many small files. Spec v1 §8 suggests adding a cache or summary table if it takes more than about 1 second.

### Differences from the specs

- Client settings are in `config/alert_followup.yaml`, not the JSON file UI v2 suggests.
- The backfill accepts weekly sources (fleet history, predictive) up to 10 days old instead of 3. With 3 it would stop for normal weekly data.
- The pipeline does not use `unit_filter.as_dashboard_job()`, because that function's own documentation forbids it for pipelines. The result is what the spec wants: the job sees all units.

## Adding a client or a source

**Client:** add it to `config/alert_followup.yaml` **and** to the hourly job, which has its own list: the `ALERT_FOLLOWUP_CLIENTS` variable, or `DEFAULT_CLIENTS` in `alert_followup_job.py` when it is not set. Then run the backfill, check `unit_filter` and the freshness strip, then turn on the display flag. The full checklist is in UI v2 §C.4.

**Source:** add a reader in `alert_followup_sources.py`, an adapter in `ADAPTERS` of `alert_followup_pipeline.py` and another in `ADAPTERS` of `alert_followup_view.py`, plus its texts. The screens do not change.

## Traps we hit

- **The start-up S3 download deletes local files that S3 does not have.** Local-only data can disappear, so never link your real `data/` folder into another copy of the repo.
- **Button ids must be unique across all three screens.** Hidden screens still count. This is why the "Con novedades" tile uses `scope-tile` and the selector uses `scope`.
- **Use ASCII in button ids**, through `src/utils/dash_ids.py`. Dash fails with accents in pattern ids.
- **Restart the server after replacing `data/alert_followup`.** It keeps events in memory.
- **A page file alone gives a 404.** Pages must also be imported in `dashboard/app.py`.

# Mailing container: what the mail builders read (Spec 3, change 2)

Status: written 2026-12-21 from the code in the working copy (uncommitted). Nothing here was checked against production
disks or S3.

The mailing container has its own disk. Each mail reads the files below, under the data root
(`DASHBOARD_DATA_ROOT`, default `data/`). The table says whether the targeted pull (`MAILING_PRESEND_PULL=targeted`,
`src/data/partition_pull.py`, `src/mailing/targeted_pull.py`) brings each file in before the send.

| Mail | Reads | Code | Brought by the targeted pull? |
|---|---|---|---|
| Weekly summary (all clients) | V1 alert partitions of the client, **every ISO week the period touches** (`alerts/golden/<client>/…`) plus the index | `alert_summary.load_period_data` → `alerts_v1.load_alerts_for_scope` | **Partly.** The record gate pulls the index and the `weeks_written` of the run only when the local index fingerprint differs. A week the period needs that the last run did not rewrite is not pulled. |
| Weekly summary (EMIN) | EMIN maintenance enrichment `mantentions/golden/emin/<WW-YYYY>.csv` (loader enrichment) | `src/data/loaders.py` (maintenance) | **No.** |
| Weekly summary, high-severity, per-alert | Unit filter `config/unit_filter.yaml` | `src/data/unit_filter.py` | Not needed: it is in the image (code). A change needs a new image. |
| High-severity alert mail (EMIN) | V1 alert partitions, **whole history** of the client | `high_severity_alert.load_alerts` | **No.** By design it reads every week, so a late alert with an old date is found. The pull only brings `weeks_written`. |
| High-severity alert mail | Partitioner run record of the slot | `partition_scheduler.read` / run record store | Yes, when `PARTITIONER_RUN_RECORD=true` and `MAILING_STORE_BACKEND=s3`: the record is in the store, not on disk. With the file backend it is a local file the mailing container does not have. |
| Per-alert mail (Spec 4 engine, off) | V1 partitions + index `first_seen_at`, EMIN maintenance evidence | `per_alert_engine`, `per_alert_context` | Partitions: same as the weekly row. Maintenance: **No.** |
| Per-alert mail (Spec 4 engine, shadow) | Oil classified samples of the client and `oil/essays_elements.xlsx` | `per_alert_mail.oil_evidence` → `loaders.load_oil_classified`, `_data_path` | **No.** |
| Fleet mails (EMIN, Mon 16:30 / Thu 18:00) | `fleet_history/golden/emin/<ISO week>/latest.json` and the files it names | `emin_historical.load_week_package` | **Yes**: `targeted_pull.pull_fleet_week(week_of(send_date − 1))`. |
| Fleet mails | Monday record of the cumulative baseline (Thursday mail) | `fleet_history_store` | Only through the state store (`MAILING_STATE_READ=store`). With file reads it is a local file of the process that sent Monday's mail. |
| All mails | Claims, ledger, config | `state_store`, `config_store` | In the store when the store switches are on. File mode keeps them on the local disk of the sending process. |

## What this means for the cut-over

1. **Targeted mode alone is not enough for the mailing container.** The weekly summary and the high-severity mail
   need older partition weeks, and EMIN needs the maintenance CSVs. Neither is fetched by the targeted pull.
   Until that is fixed, the mailing container must keep `MAILING_PRESEND_PULL=mirror` (the full S3 mirror before
   each send, today's behaviour). The mirror brings everything under `MultiTechnique Alerts/`.
2. **Proposed fix (not built).** Two options:
   - Extend `pull_client_partitions` to take the weeks of the period: for the weekly summary,
     `iso_weeks(period.start, period.end)`. Add a pull of `mantentions/golden/emin/<WW-YYYY>.csv` for the same weeks.
   - For the high-severity mail, keep the mirror, or pull every week listed in the index.
   - For the per-alert mail, pull the client's oil classified samples (the file `loaders.load_oil_classified` reads)
     and `oil/essays_elements.xlsx`, or keep them in the mirror.
3. **The store switches must be on before the mailing container sends.** That is `MAILING_STORE_BACKEND=s3`,
   `MAILING_STATE_DUAL_WRITE=true` then `MAILING_STATE_READ=store`, and `PARTITIONER_RUN_RECORD=true` with
   `MAILING_GATE_SOURCE=record`. Without them, the mailing container cannot see:
   - the dashboard's claims,
   - the partitioner's run records,
   - the Monday fleet baseline.
4. **The mirror deletes local files that S3 lacks.** The store prefix (`mailing/`, `partitioner/`) is outside
   `MultiTechnique Alerts/` and `S3Backend` refuses that prefix, so the mirror cannot delete the store.

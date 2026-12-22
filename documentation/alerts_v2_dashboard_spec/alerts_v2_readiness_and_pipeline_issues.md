# Alerts V2: release readiness and issues for the alerts pipeline team

**Date:** 2026-12-10 · **Data checked:** `alerts/gold/{client}/alerts_v2/` (handoff of 2026-12-10, manifests `as_of` 2026-12-09 17:39 to 2026-12-10 04:17 UTC) and `alerts/silver/{client}/alerts_v2/` · **Checked with:** the dashboard's own readers on the real files (every alert of every client opened through the detail context, 1,472 alerts, 0 errors), plus integrity queries on the tables.

**Related:** `missing_items_pipeline.md` (M and Q ids used below), `handoff_alertas_v2_updated.md`, `data_inventory.md`.

## 1. Readiness of the dashboard

The Alerts V2 page now reads **one** location for every client: `alerts/gold/{client}/alerts_v2/` (tables) and `alerts/silver/{client}/alerts_v2/` (pre-alerts). The release switch (`enabled` in `config/alerts_v2.yaml`) is still **off**.

**What works.** The V2 test files pass (194). On the real data, no alert fails to load: alert ids are unique, every alert has one `OK` analysis and trigger evidence, every evidence row points to an existing alert, `alert_date` is always the Chile day of `first_observed_at`, and every oil alert finds its sample (by `sample_number`) and its report date. The shared consumers (Resumen > Unidad, Hot Sheet, fleet status, e-mail selection) read the data for the three clients. The detail page rendered with no section error for a 58-alert sample across every trigger type and component.

**Verdict if production dates are agreed today:**

| Client | Verdict | Why |
|---|---|---|
| Capstone | **Ready with conditions** | Complete package, recent (last alert 3 Dec), real AI text. Conditions: pre-alerts and telemetry must be published to the final paths (issues A1, A2), the oil promotion rule must be confirmed (A5), and the dashboard must draw limits from the pre-alert (our fix, section 3). |
| EMIN | **Partly ready** | The 63 oil alerts are complete. The 22 event alerts are not: 19 of them (the ones after 18 Nov) have no pre-alert and no events or component status to show (A1, A2). |
| CDA | **Not ready** | The 670 telemetry alerts have no pre-alert (no limit lines, no "Disparo" line), the data stops on 16 Jul (147 days), and every AI text is a template (A1 to A4). |

The page has **one switch for all clients** by design (no per-client switch). So CDA blocks the whole release unless the requirement owner agrees to either (a) a per-client switch, with CDA staying on today's page, or (b) releasing CDA as it is, with the gaps visible. This is a decision for the owner, not for the pipeline team.

## 2. Issues for the alerts pipeline team

Criteria used. **Important:** users would lose something they have today, or see wrong or empty information. **Urgent:** it must be solved before the agreed production date for the release to hold. Each issue says what we saw, what we need, and how we will check it.

### Critical (Important and Urgent)

#### A1. Publish the pre-alerts with the package, and make every reference resolve
*Ids: M01, M11, M15.*

**What we saw.** The alert and evidence rows point to pre-alerts that the dashboard cannot find:
- **CDA:** no pre-alert table in the new location. In the old replay folder only the telemetry ones exist (100% of the 670 telemetry triggers resolve there), and **none of the 272 oil pre-alerts** exist anywhere. Without them the page cannot draw the limit lines or the "Disparo" line for any of the 670 CDA telemetry alerts (894 of 943 detail views show "limits not available").
- **EMIN:** 19 of the 22 event alerts point to `EVENT_SEVERITY` pre-alerts that are not in `pre_alerts_telemetry.parquet` (it holds only the 5 `EVENT_CLUSTER` rows). Overall 79.1% of EMIN trigger and corroboration evidence resolves.
- **Capstone:** all references resolve (100%).
- **Publication:** the handoff lists 15 published objects (5 per client, in `alerts/gold/`). The pre-alert files of Capstone and EMIN sit in `alerts/silver/{client}/alerts_v2/` on our machine, but they are not in that list. The production data sync mirrors S3 and deletes local files that are not in S3, so we cannot rely on them until you confirm they are published.

**What we need.**
1. Publish `pre_alerts_telemetry.parquet` and `pre_alerts_oil.parquet` for **all three clients** in `alerts/silver/{client}/alerts_v2/`, with the same refresh as the gold package.
2. Guarantee that every `alerts.trigger_pre_alert_id` and every non-null `alert_evidence.pre_alert_id` exists in them, and add the check to the manifest.
3. Keep the columns we read: `rule_id`, `limits_version`, `score`, `threshold`, `metrics` (it already carries the limit values, `peak_ts` and `minutes_by_state`, which closes M15 for us), `subsystem`.

**Done when.** 100% of trigger and corroboration references resolve for the three clients, and the manifest reports the check.

#### A2. Final, current telemetry tables behind the evidence
*Ids: M01.*

**What we saw.** The evidence cites `telemetry/gold/{signal_daily, events, component_status}` and `telemetry/silver/signals_minute`. The dashboard has to read them from the **temporary** prefix `_prueba_modelo_v2/telemetry/{client}/gold/` (EMIN: `telemetry/emin/gold/`). Their coverage is shorter than the alerts':
- **EMIN:** events and component status end on **18 Nov**, and component status starts on 12 Nov; alerts go to 7 Dec. Result: the event timeline is empty for 19 of 22 event alerts and for 25 of 63 oil alerts, and the telemetry badge reads "Sin datos" on 57 of 63 oil alerts.
- **Capstone:** ends 22 Nov (alerts to 3 Dec).
- **CDA:** ends 19 Jul.

**What we need.** The telemetry gold tables in a final, non-test path, refreshed on the same schedule as the alerts, covering at least the last alert date, with the coverage dates in the manifest. If a table is not meant for the dashboard, say so; we also need the decision on the minute-signal source (the data mirror does not copy `signals_minute`; today the page uses the weekly wide files).

**Done when.** For each client, the telemetry tables reach the date of the latest alert (or the day before it).

#### A3. CDA is 147 days old
*Ids: Addendum 1 "recent data".*

**What we saw.** The last CDA alert is dated 2026-07-16 and the telemetry tables stop on 19 Jul. Fleet status already flags it ("Preocupante, 147 días"). In addition, 231 of the 943 alerts are from 2021 to 2025: oil only, with no telemetry.

**What we need.** Either a refresh of the CDA flow up to today, on a schedule, or a written decision that CDA is outside the first release. Confirm also whether the 2021 to 2025 oil history is meant to be shown as alerts (the handoff mentions this as a risk, point 4).

**Done when.** The CDA manifest `as_of` and the last alert date are within the agreed freshness, or the scope decision is written.

#### A4. CDA parity with today's page: real analyses and maintenance reference
*Ids: M06, M07.*

**What we saw.** All 943 CDA analyses are `DETERMINISTIC_TEMPLATE` (873 distinct texts built from the same sentences; no LLM call). Today's CDA alerts have their own text, so users lose it. CDA alerts also carry no maintenance record (0 rows; the contract marks that pipeline as not deployed), while today's page shows `Semana_Resumen_Mantencion`.

**What we need.** Run the message stage for CDA (the model and prompt used for Capstone and EMIN), and deliver a maintenance reference per alert (evidence of type `MAINTENANCE_RECORD`, or the week to use). If the date does not allow it, confirm that CDA launches with templates, and keep `model = DETERMINISTIC_TEMPLATE` so the page can say so.

**Done when.** CDA alerts have `gpt-*` analyses (or the template decision is written), and the maintenance question is answered.

#### A5. Oil alerts: only `Anormal` samples are promoted
*Ids: Q01.*

**What we saw.** Every oil alert in the package comes from a sample with status `Anormal` (CDA 272, EMIN 63, Capstone 2). Capstone has 87 non-normal samples since 1 Aug (85 `Alerta`, 2 `Anormal`) and only **2 oil alerts**. Before, the live Capstone set had 21 oil alerts from 36 non-normal samples. Users of the oil screens would see far fewer alerts than today.

**What we need.** Confirm whether `Alerta` samples are meant to stay out of the alerts, and write the rule in the policy documentation. If not meant, fix the promotion rule and republish.

**Done when.** The promotion rule for oil samples is documented, and the Capstone count matches it.

#### A6. A scheduled publication, with one cut-off
*Ids: M01.*

**What we saw.** The three packages are one-off exports built locally (no commit of the replay and export tools; EMIN reference `seed-4978bfbbd215887a` is a candidate, `approved_for_production=false`; the incremental flow needs the reference migration and permissions before it can run). The cut-offs differ: CDA 10 Dec 03:55, Capstone 9 Dec 17:39, EMIN 10 Dec 04:17 UTC.

**What we need.** The date from which the packages are published by the scheduled flow, the refresh frequency per client, the approval of the EMIN reference, and a common `as_of` per publication. The dashboard needs this to schedule its sync and to show data freshness.

**Done when.** A schedule and an owner are written for each client, and one scheduled run has been published to the final paths.

### Somewhat critical (Important or Urgent)

#### B1. `subsystem`: coverage and one vocabulary
*Ids: M08, M05.*
- Oil alerts never carry it, and CDA telemetry alerts only partly (null in the file: CDA 82% of 943, EMIN 47% of 85, Capstone 2 of 444, its oil alerts).
- EMIN mixes codes and Spanish names for the same subsystem: `COOLING` (23) next to `Sistema de Enfriamiento` (3), plus a lowercase `frenos` and `Rotación (Giro)`; Capstone and CDA use codes (`COOLING`, `LUBRICATION`).
- For 19 EMIN event alerts `alert_group` holds an event id (`ev_…`), not `ALL`.

Need: one vocabulary (codes, with the Spanish names left to the dashboard), filled for oil alerts when the compartment implies it, and a definition of `alert_group`. Meanwhile the dashboard derives the subsystem itself.

#### B2. Oil compartment name must match the oil table
*Ids: M09.* The new `oil_compartment` in the oil trigger evidence is coarse: it says `diferencial` where `classified.componentName` says `diferencial trasero` (CDA 52 alerts, 19%; EMIN 5 more with `… primer puente`). It is also missing on Capstone's 2 oil alerts. Need: the same name as the oil table's `componentName` (or both, with the position), filled on every oil alert.

#### B3. Manifest says `INCOMPLETE`, rows say `is_revised = False`
CDA lists 16 and Capstone 138 `REVISED` evidence references in the manifest, but `is_revised` is `False` on all 227,616 and 395,927 evidence rows. Need: set the flag on the revised rows (so the page can mark them), or explain what the counters mean, and the plan to clear the `INCOMPLETE` state.

#### B4. Capstone signals written as raw codes
*Ids: M26.* 36 labels in 16 Capstone alerts are codes (`egt_03_c`, `ecu_temp_c`, `imt_rbr_c`, `oil_temp_c`, `coolant_temp_c`), visible in the table and the treemap. Need: Spanish `subject_labels` for every signal. (CDA and EMIN have none.)

#### B5. Declare which components have telemetry and which have oil
*Ids: M30.* The page infers "No aplica" from what appears in the data. Today this gives "no oil compartment" for CDA brakes (30 alerts) and EMIN hydraulic, brakes and other (5). Need a written list per client (a small reference table).

#### B6. English analyses
*Ids: M20.* All analyses are Spanish only; today most CDA and Capstone alerts also have English text, so English users lose it. Need an English analysis per alert, or a decision that English shows Spanish.

#### B7. Telemetry component status and limits for CDA
*Ids: M13, M14.* We could not verify these for CDA until A1 is solved (no CDA pre-alerts to read the rule and `limits_version` from). For Capstone we see a single rule (`T_LIMIT_FRACTION_HOUR` / `_DAY`, 3 limits, versions 20260801 to 20261101), consistent with the replay. Need: confirmation that CDA uses the same rule, and that the status in `component_status` follows the same rule version as the alerts.

### Nice to have (not important and not urgent)

| Id | Issue | Detail |
|---|---|---|
| N1 | Latest oil sample as context on telemetry alerts (M12) | Only 3 EMIN alerts carry an `OIL_SAMPLE` context row (none for CDA or Capstone). The dashboard looks the sample up itself. |
| N2 | Unit alias table for EMIN oil (M21) | Oil writes `BULL_027`, alerts write `BULL-027`. The dashboard replaces `_` with `-`. |
| N3 | Evidence `dataset` names (M22) | `oil/gold/classified` and `telemetry/silver/signals_minute` are not real folders in the mirror (`oil/golden/{client}/`). Resolved by configuration. |
| N4 | Portuguese event name (M23) | 1 EMIN alert: `Arranque Excessivo do Motor`. |
| N5 | Operating state and limits in the trigger evidence (M15) | Already inside the pre-alert `metrics` (`*_limit`, `peak_ts`, `minutes_by_state`). Only needed in the evidence row if A1 is not solved. |
| N6 | Review of marginal limits (M17) | Not checked on the new package. |

## 3. What the dashboard team does (not for the pipeline team)

1. **Draw limits from the pre-alert.** 175 of 429 Capstone signal alerts (41%) draw no limit zone: the page only uses limits in the "fixed" state (Potencia) and the trigger often fired in another state. The pre-alert `metrics` carry `*_limit` and `minutes_by_state`, so we will draw the trigger's limits from them.
2. Answer Q03 (alert vs component status) with the requirement owner; the page keeps the alert's severity meanwhile.
3. Keep `enabled: false` until A1, A2 and the CDA decision are closed; then run the release checklist (spec 3).

## 4. Not verified

M13 (rule version of component status), M17 (limit review), the 0.3.1 contracts (not on this machine), and whether the S3 prefix `alerts/silver/{client}/alerts_v2/` exists today. The text checks for M19 (unrounded numbers, cut sentences) were a quick pattern search and found nothing.

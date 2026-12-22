# Alerts V2: final data study (spec 4, B-4)

**Date:** 2026-12-17 · **Data checked:** `alerts/gold/{client}/alerts_v2/`, `alerts/silver/{client}/alerts_v2/` and `telemetry/{client}/` as they are in S3 on 2026-12-17 (local mirror refreshed additively; nothing was deleted or written in S3) · **Checked with:** the dashboard's own readers on every alert of the three clients (4,448 alerts), the page in a browser, and the V2 test files.

**Release switch:** `enabled: false` in `config/alerts_v2.yaml`. It stays off until the requirement owner approves (spec 4, B-5). Every on-screen check below was run with `ALERTS_V2_ENABLED=1`.

## 1. Verdict per client

| Client | Dashboard | Data | Line for the owner |
|---|---|---|---|
| **Capstone** | Ready | Package complete and current (444 alerts, last 3 Dec). A-2 is **not** republished: 89 `Alerta` oil samples since 3 Aug have no alert. | **Ready if A-2 is accepted as a later republish.** Every pre-alert resolves, every limit line and "Disparo" line is drawn. |
| **EMIN** | Ready | Package republished on 17 Dec with A-2 (3,061 alerts). Silver pre-alerts and the events table were **not** refreshed with it: 2.8% of the trigger pre-alerts resolve, events end on 9 Dec. | **Not ready until the pre-alerts are republished.** The page works, but 91% of the alerts show no subsystem and 116 event alerts cannot highlight their trigger event. |
| **CDA** | Ready | Package unchanged since 10 Dec (943 alerts, last 16 Jul). A-1 telemetry is published **except `limits`**. A-2 is **not** republished: 1,531 `Alerta` samples have no alert. | **Ready with conditions.** Telemetry alerts are complete (limits and "Disparo"). Oil-day and multi-technique charts say "Límites no disponibles" until `telemetry/cda/gold/limits` exists. |

The spec's rule "all three clients are released together" means the weakest line decides: **EMIN's silver republish blocks the release**. The CDA and Capstone A-2 republish does not break anything on screen, but acceptance criterion 3 (`Alerta` samples raise alerts) is only met for EMIN.

## 2. What changed

**Dashboard (spec 4, Part B).**
- **B-1.** One source for all clients: `published_v2` (`alerts/gold/{client}/alerts_v2`, `alerts/silver/{client}/alerts_v2`). Telemetry is `telemetry/{client}` for the three clients. No `test/`, `_prueba_modelo_v2/` or backtest location remains in the config (a test fails if one comes back). EMIN's own telemetry line was removed because it equals the default.
- **B-2.** The trigger limits come from the pre-alert: its `metrics` (`marginal_limit`, `condemning_limit`, `critical_limit`, `direction`, `peak_ts`, `minutes_by_state`) for the operating state it fired in. That state is the one of the minute at `peak_ts`; the dominant state in `minutes_by_state` is the fallback (it matched only about 80% of the time, the peak minute matched 100% of the 430 Capstone cases that could be compared). If the pre-alert carries no limits, it falls back to its `limits_version`; if that fails too, the chart says "Límites no disponibles" with the version. Oil alerts and supporting signals keep using the limits table.
- **B-3.** Evidence is resolved by key (`event_id`, `signal_ids`, `sample_number`), never by table version or hash; tests lock it (a changed `dataset_version`, `is_revised` or `snapshot` still shows the reference).
- **Fix found while checking B-4.** For a client without minute data (EMIN), "Tendencia" showed only a note and never the event timeline. Spec 2 (8.1 B) and the evidence spec say it shows the timeline. It now shows the note plus the timeline of the 24 hours before the alert, with the trigger event marked. Two older tests encoded the old behaviour and were updated.
- New texts: state names "Ralentí" and "Transición" (es/en), and the new "no minute data" note.

**Data (what the pipeline team delivered).**
- A-1: CDA `component_status`, `events` and `signal_daily` are published. **`limits` is not.**
- A-2: only EMIN is republished (`as_of` 2026-12-16 21:55, 85 previous alerts kept, 2,976 added).
- `alerts/silver/*/alerts_v2` was last published on 15 Dec (`as_of` 9-10 Dec) for all three clients.

## 3. Integrity checks

| Check | CDA | Capstone | EMIN |
|---|---|---|---|
| Alerts (= manifest = General view total) | 943 | 444 | 3,061 |
| Unique ids, one `OK` analysis per alert, none `FAILED` shown | yes | yes | yes |
| Trigger pre-alerts that resolve | **943/943** | **444/444** | **85/3,061 (2.8%)** |
| Evidence references that resolve | 1,395/1,395 | 664/664 | trigger events 27,323 of 28,182; pre-alert ids 91 of 78,541 |
| Previous `alert_id` values unchanged | n/a | n/a | yes (85/85) |
| Oil alerts / sample and report date found | 272 / all | 2 / all | 311 / all |
| `Alerta` oil samples raise alerts (A-2) | **no** (1,531 without) | **no** (89 without) | yes (108 `Alerta` alerts: 107 MEDIUM, 1 HIGH) |
| Every in-scope oil sample has an alert or a recorded decision | n/a | n/a | yes (537 samples: 311 raised, 200 out of scope, 26 cooldown) |
| Analysis text | all `DETERMINISTIC_TEMPLATE` (accepted) | real AI text | 2,995 templates, 66 AI text |
| Multi-technique alerts | 30 | 0 (`corroboration_status` is `NO_DATA` on all) | 0 |
| Per-alert load without error (context, moment, timeline) | 943/943 | 444/444 | 3,061/3,061 |
| Alert dates | 2021-01-05 to 2026-07-16 | 2026-08-03 to 2026-12-03 | 2023-05-15 to 2026-12-15 |

**On-screen counts match the manifests.** General view with no date filter: KPI, treemap root, treemap leaves, week bars and unit bars all give 943, 444 and 3,061. With the Gatillo filter, TELEMETRY + OIL adds up to the total (671+272, 442+2, 2,750+311), and so does Multitécnica Sí + No. Filtered views (unit, system, trigger, combined) agree between caption, KPI and week bars; each chart skips only its own dimension, as designed.

**Telemetry coverage (A-1).**

| Client | `signal_daily` | `component_status` | `events` | `limits` | Latest alert |
|---|---|---|---|---|---|
| CDA | to 2026-07-18 | to 07-19 | to 07-18 | **not published** | 2026-07-16 |
| Capstone | to 2026-12-03 | to 12-03 | to 12-03 | 4 versions (to 2026-11-01) | 2026-12-03 |
| EMIN | not published | 2026-08-02 to 12-07 | to **2026-12-09 07:28** | not published | **2026-12-15** |

## 4. On-screen cases (B-4)

| Case | Result |
|---|---|
| Capstone `al_d1b644fcb214852f2cd9` | **Pass.** State "Potencia", limits 77.967 / 79.235 / 81.271, "Disparo: 73 % de la última hora sobre el límite condenatorio (umbral 70 %). Peak: 79.25." |
| Capstone `al_96107f4fe1950f855a5b` | **Pass.** State "Transición", limits below (7.034 / 3.771 / 2.611), Disparo 96%. |
| Capstone oil `al_11b4de46252e2848a82a` | **Pass.** Oil sample 114701 and its trend are drawn; "Telemetría: Sin datos" matches the data (CA-46 engine status is `INSUFFICIENT_DATA` on 3 Dec). |
| EMIN `al_185670d1d5b752c426cc`, `al_37927fff22acc70db381` | **Pass.** Timeline shows, the trigger event has its own row tagged "(gatillo)" and its mark. |
| EMIN, the 19 event alerts after 18 Nov | **Pass.** 19/19 show events and mark the trigger event (they all have a pre-alert). |
| CDA telemetry `al_497f048564ea1b8f57d2` | **Pass.** Limits 81.5 / 83.535 / 86.875 in "Operación", "Disparo" line, generic text, maintenance "No disponible". |
| CDA oil `al_d014f72b6695c9e23ed9` | **Pass.** Sample and generic text; maintenance "No disponible". Its oil-day chart says "Límites no disponibles" (no CDA `limits`). |

**Wider results on every alert.**
- **Capstone:** 429/429 telemetry alerts draw three limits and the "Disparo" line (before this work: 255 of 429).
- **CDA:** 670/670 telemetry alerts draw three limits and the "Disparo" line (before: none). 266 of 272 oil alerts show "Límites no disponibles" in the oil-day chart.
- **EMIN:** all 3,061 alerts load; 311/311 oil alerts find the sample and report date.

**Things the numbers do not hide.**
- The pre-alert `peak_value` is the maximum inside its clock hour; the chart's "Peak" label is the maximum of the displayed range, so the two can differ (80.92 vs 79.25 in the first Capstone case). Not changed.
- The chart range (90 min before, 10 after) can cut the first minutes of the pre-alert's evaluated hour.

## 5. Spec 2 criteria and shared consumers

**On the real data of the three clients:** KPI, treemap and bars agree with the manifest total and under the Gatillo, unit, system and combined filters; Gatillo and Multitécnica filters partition the alerts without loss; every alert has an `OK` analysis (no `FAILED` exists, 943 + 444 + 3,061 rows); EMIN shows the timeline without `INFO` events. **In the V2 test files (synthetic world, 224 tests, all pass on the project `.venv`):** both sub-tabs keep the selected alert, EMIN's event trend, and a week without data is not drawn as zero; these were not repeated by hand on the real data.

Shared consumers, called through the same loaders with V2 on, for the three clients, **without error**: General and Detalle loaders, fleet status (alerts status and window counts), weekly summary e-mail (`load_period_data`), high-severity e-mail (`load_alerts`), Resumen > Unidad (alert window), the alert reads of Hot Sheet and of the threat-control window, and the alert follow-up reader. `src/campbell_ai/data.py` reads the alert partitions directly and does not follow the switch.

## 6. Loading times

Dev machine, single runs, warm Parquet cache.

| Step | CDA | Capstone | EMIN |
|---|---|---|---|
| V2 alert frame (built once per file change, then cached) | about 1 s | about 1 s | about 1-3 s |
| General view, 4 weeks ending at the latest alert (rows) | 0.0 s (55) | 0.4 s (31) | 1.4 s (456) |
| General view, 12 weeks (rows) | 0.0 s (164) | 0.0 s (328) | 5.3 s (1,490) |
| General view, whole history | 1.9 s | 0.9 s | 10-14 s (3,061) |
| Detail context per alert (mean / max) | 0.28 / 1.24 s | 0.49 / 1.11 s | 0.10 / 0.44 s |
| Moment of the alert per alert (mean / max) | 0.05 / 0.49 s | 0.05 / 0.40 s | n/a |
| Event timeline per alert (mean / max) | n/a | n/a | 0.17 / 0.71 s |
| Detail page in the browser (rough, includes Dash round trips) | about 5 s | about 12 s (17 charts) | about 2 s |

The EMIN General view grows with the number of alerts: the cost is the existing weekly maintenance-evidence step (about 19 ms per alert), not the V2 frame. The default 4-week view is acceptable; a wide range or the whole history is slow. It was **not** changed (outside spec 4).

## 7. Decisions and open points

**CDA opens empty under the default date range (spec 4 open point).** Confirmed: the default is the last four weeks (19 Nov to 17 Dec) and CDA's last alert is 16 Jul, so Vista General says "No hay datos con los filtros aplicados" and Vista Detallada lists no alert, with no hint that older alerts exist. **Proposal, not implemented:** keep the four-week default (it is shared by every client and by "Restablecer últimas 4 semanas") and add one line to the empty state, "La última alerta de este cliente es del 16/07/2026", in both tabs. Awaiting the owner's decision.

**Analyses of new alerts.** The open-point default says new Capstone and EMIN oil alerts carry real AI text. Capstone does. **EMIN's new oil alerts are `DETERMINISTIC_TEMPLATE`** (66 AI texts for 3,061 alerts). To confirm with the alerts team whether that is intended for the backfill.

## 8. Open items for the alerts team

**Critical (they block or limit the release).**
1. **EMIN silver pre-alerts** (`pre_alerts_telemetry.parquet`, `pre_alerts_oil.parquet`) must be republished with the 17 Dec gold: 2,976 of 3,061 alerts point to pre-alerts that do not exist. On screen this means 2,705 alerts with no subsystem and no rule text. Acceptance criterion 2 fails for EMIN until then.
2. **A-2 for Capstone and CDA:** republish gold and silver with the `Alerta` oil samples (89 and 1,531 samples without an alert), keeping every `alert_id`.
3. **EMIN events up to the last alert.** The table ends on 9 Dec 07:28 and alerts go to 15 Dec: 69 event alerts (10-15 Dec) have no trigger event to mark. Another **47 older event alerts** (May to Nov) reference a trigger `event_id` that is not in the events table at all.

**Somewhat critical.**
4. **CDA `telemetry/cda/gold/limits`** (A-1 listed it): without it, the oil-day and multi-technique charts of CDA cannot draw limits.
5. EMIN `signal_daily` and `limits` do not exist (EMIN has no minute telemetry; the timeline and the daily event counts are what the page shows).
6. CDA manifest lists 16 `REVISED` rows, but `is_revised` is false on every evidence row.

## 9. Gate for B-5: what flipping the switch also changes

`enabled` is global and the loaders are shared, so the switch changes every consumer at once, not only the Alertas page. Alert ids change from `F-…` / `CAP-…` to `al_…`. Before turning it on:

- **High-severity e-mail (EMIN).** It decides "new" with the alert id against a persisted handled list. If that list was baselined with today's ids, all **347 high-severity EMIN alerts** would look new at the first check after the switch and be mailed one by one (the baseline only runs on first activation). The handled list needs a V2 baseline first. I could not see the production state; this must be confirmed by whoever runs the mailing.
- **Links in e-mails already sent** carry `?alert=<old id>`; they will not find the alert after the switch.
- **Alert follow-up (Seguimiento de alertas)** also keys alerts by id: check its event log for the same effect.
- The weekly summary e-mail has no per-alert state and works unchanged.

## 10. How to repeat the check

```
set ALERTS_V2_ENABLED=1
.venv\Scripts\python.exe -m pytest tests/test_alerts_v2_release.py tests/test_alerts_v2_data.py tests/test_alerts_v2_detail.py tests/test_alerts_v2_page.py tests/test_alerts_v2_evidence.py tests/test_alerts_v2_minutes.py
```

Use the project `.venv`: the global Python 3.12 has openpyxl 3.1.2 and breaks the oil section. When the pipeline team republishes (A-2, EMIN silver, CDA `limits`), repeat sections 3 and 4 on the new packages before asking for the owner's approval.

# Verification — Histórico de Flota with the v5 reference run

Date: 2026-12-09 · Spec: `spec_historial_flota_daily_scores_zones.md` (change 1) · Written for: the spec owner and the producer team (`coddi-ai/Analisis_Historico_Flota`).

## How this was checked

- **Run verified:** `20261209T0000-0300-d05a8af19038b6df7db3fbe7acc088b4a014321d4acdd08d8ca204aac2064382`, pointer `2026-W50/latest.json`, `published_at` 2026-12-09T23:57:27Z, contract `coddi.emin.historical-dashboard.v5`, cut 8 Dec 2026 (`cutoff.complete = false`), 50 units, 84 days of daily scores.
- **Read-only against S3.** The four files, the pointer and the partitions of 1, 7 and 8 Dec were downloaded to a scratch folder. The repository `data/` folder was not touched.
- **The local `data/` tree is behind S3.** It still holds the earlier W50 run `…004ca7b9…` (published 18:08Z, pointer contract `…historical-dashboard.v1`, no `beta_report`) and W48. The reference run appeared on S3 at 23:57Z. The dashboard syncs only when the app starts (`dashboard/app.py`, `SYNC_DATA`), so a restart is needed to see it.
- **Dashboard behaviour** was run in a browser harness (the real page and callbacks, login stubbed) once on the reference run and once on the repository data, where the loader skips the v1 W50 pointer and opens W48 (see 1.2).
- **Size warning for the producer.** `observed.json` of the reference run is 226 MB and 319,937 rows (the earlier run: 68 MB). The first load takes about 5 s on a fast disk; memory use grows with it.

## 1.1 Data availability (N1–N13)

Paths are in the reference run. `br` = `dashboard.json.gz → beta_report`.

| ID | Status | Field path found (file) | Example (CT-226 unless noted) |
| --- | --- | --- | --- |
| N1 | **Available** | `br.cutoff.{cutoff,week,complete}`, `br.counts` (`dashboard.json.gz`) | cut `2026-12-08`, week `2026-W50`, `complete: false`; counts worsened 17 · stable 8 · improved 14 · insufficient 11 |
| N2 | **Partial** | `br.rows[].{points,rank,priority,observed_weeks,observed_days}` (`dashboard.json.gz`) | `points 7.771`, `rank 1`, `priority "high"`, 46 weeks, 251 days. **Level (Crítico/Alerta/Seguimiento/Sin hallazgos) is Missing**: `condition_model` is no longer in the run. **Puntos de Riesgo at the cut is Missing** (see Q1). `points` is the Promedio histórico. |
| N3 | **Partial** | `br.rows[].comparison.{status,delta,current_average,previous_average}`, `br.rows[].domains` | `status "worsened"`, `delta 8.923`, `current_average 16.5` (2 days), `previous_average 7.577` (249 days); `domains {"Seguridad": 4.362, "Rodado": 3.071, …}`. "Puntos nuevos / 100 h" **not named and not found**. |
| N4 | **Partial** | `br.weekly_review_order` (8 units), `br.rows[].scoring_review.{level,finding_id,coverage,finding_history}` | order starts `CT-186, CT-214, CT-215…`; CT-226 `finding_id 79112`, `level "high"`, `finding_history.weeks 15`. "Units with a new or worsened serious finding" is not published as such (this is a heuristic review, not the condition changes). "Critical units with adverse increase" is **Missing** (needs levels and per-condition changes from `condition_model`). |
| N5 | **Partial** | `br.units[u].score_drivers[]` | `{"domain": "Seguridad", "points": 4.362, "example_id": 79135}`. Points are per **domain** (they add up to `rows[].points` = 7.771), not per recurring group (dominio / componente), so "+n pts" next to each group in Qué destaca cannot be filled. |
| N6 | **Available** (field not named in the spec) | `br.units[u].group_weeks` (`{group: [ISO weeks]}`) | "Rodado / Neumáticos": 34 weeks, last `2026-W50` |
| N7 | **Available** | `br.units[u].recurring_interventions` (`{group: record id}`) → `records[]` with `category "intervention"` | `"Rodado / Neumáticos": 297898`; interventions carry `day` and `reference` (maintenance record id, e.g. `40857886`) |
| N8 | **Missing** | none | Weekly average daily points by source is not published. `daily.json` and the partitions carry `alert_points`, `event_points`, `oil_points` per day, but only for the last 84 days, while records start in 2024. |
| N9 | **Partial** | `br.units[u].group_weeks` (weeks only), `br.units[u].timeline[]` (`{category, week, count, example_ids}`) | Weeks with signals per group exist; **counts of alerts and events per group per week do not**. `timeline` counts are per category, not per group. |
| N10 | **Available** | `br.units[u].records[]` with `category "downtime"`: `hours`, `description`, `reference`, `day` | `hours 2.0`, "Reparación del soporte del foco trasero.", `reference "40857886"` |
| N11 | **Available** | `br.units[u].records[]` with `category "oil"`: `day`, `component`, `state`, `description` (anomaly), `reference` (report id); weekly summary in `br.units[u].oil[]` | motor · `alert` · "Desgaste de Componentes" · `2610083526` |
| N12 | **Partial** | `manifest.json → online.evidence_as_of`; `br.scoring_coverage` | `evidence_as_of 2026-12-09T23:49:08Z`; coverage verified 0 · preliminary 22 · insufficient 28. **There is no last record per source** (alertas, eventos, aceite, mantenciones, horómetro). `manifest.online.unconfigured` is `["alert_coverage", "corrective", "downtime"]`. |
| N13 | **Missing** | none | The flag lived in `condition_model.provenance.coverage_limitations`, which is gone. The G3 notice cannot be driven; the dashboard shows no notice rather than guess. |

**Producer asks (Missing or Partial):** (1) `beta_report.condition_model` back in the run, or equivalent per-unit fields: level, Puntos de Riesgo at the cut, previous historical average, changes, `urgent_week`, `source_dates`, `coverage_limitations`; (2) points per recurring group; (3) weekly average daily points by source for every ISO week since the first record; (4) alerts and events per group per week; (5) last record per source; (6) the rate "Puntos nuevos / 100 h"; (7) the band limits as fields (Q4).

## 1.2 Dashboard behaviour

**Handoff criteria**

| Criterion | Result |
| --- | --- |
| Opens with the selected v5 run, shows the cut, loads 50 units, "sin informe Beta" notice gone | **Pass** on the reference run (header "Datos hasta el 08-12-2026 … Semana 2026-W50 · Semana parcial", 50 rows, no notice). Needs the app restart/sync described above. |
| Group filter reduces the table and keeps ranks; Historial por equipo keeps the run and shows checkable evidence | **Pass.** Filter on one group showed ranks #27, #39, #44, #47. CT-226 opens on the same run with 261 evidence records, interventions and oil samples. |
| Daily view opens on the day before the cut, 50 rows for 8 Dec, tells observed / estimated / sin evidencia apart | **Pass.** 8 Dec: 33 observadas · 12 estimadas · 5 sin evidencia, 50 rows; same 50 rows as the partition. |
| Failed download or incompatible package keeps the last compatible delivery, with log | **Pass.** With the repository data the v1 W50 pointer is skipped and W48 opens with the fallback banner; the log has run, contract and file. |

**Redesign criteria (`technical_requirement_analisis_historico_flota.md`)**

- **Pass on the reference run:** header (title, Beta, subtitle with cut, start, ISO week); the "Fuentes de Datos" pill on both tabs; "Volver al panorama" gone; no left-border accent card (test); Historial: unit selection from the ranking, banner, weekly axis from the first record week, lane marks, evidence table grouping and week filter, oil matrix.
- **Fail — cause data** (the run has no `condition_model`; the dashboard shows "Modelo de condiciones no disponible en este corte." in these sections only, as the spec's missing-model rule requires): Resumen level tiles, band legend and weekly status row; the scatter (dots coloured by level, filters, zone counts); ranking grouped by level, "Puntos" bar, level chip; banner level (shows "No disponible"); Historial Resumen tiles for Puntos de Riesgo and the level, "Suma de condiciones abiertas". These **pass on the earlier W48 package, which has the model** (97 automated tests plus the browser harness).
- **Fail — cause data:** "+n pts" chips in Qué destaca (N5), the weekly stacked bars (N8) and the heatmap (N9). They stay as the grey "En desarrollo" previews.
- **Fail — cause data:** "Fuentes de Datos" shows 0/5: the run has no last record per source (N12), so every source reads "No disponible".
- **Fail — cause data:** G3 maintenance-classification notice (N13), "Puntos nuevos / 100 h" ("Tasa no disponible" when a model exists).
- **Replaced (not tested):** every criterion about quadrants or `condition_model.quadrants`, and decision 7.

## 1.3 Questions answered from the data

- **Q1. Meaning of `points`.** In `daily.json` and in every partition, `points` is the **daily score (0–65)**: `alert_points + event_points + oil_points`, alerts plus events capped at 45. In `beta_report.rows[].points` it is the **Promedio histórico**, the mean of the weekly means of the daily score (CT-226: 7.77). The rows are ranked by it. It is **not** the cumulative Puntos de Riesgo (open-condition points, bands 10 and 29) of the old `condition_model`.
- **Q2. Both axes per day?** **No.** A daily row has the day's score only (no Promedio histórico, no cumulative points). The scatter cannot be drawn for a past day. In the reference run the only two published averages are `comparison.current_average` (the cut week) and `comparison.previous_average`, both on the 0–65 daily scale, not on the Puntos de Riesgo scale the bands 10 and 29 were defined for. Update 2026-12-09: when `condition_model` is absent the scatter is now drawn from these two averages with the shared 10 / 29 limits, clearly labelled as the daily scale (all 50 units: 39 with the cut-week average and 11 with their latest observed week from `daily.json`; green 42 · yellow 8 · red 0). Whether those limits make sense on that scale is open: see `pipeline_note_condition_model_and_evidence_charts.md`.
- **Q3. Timing.** The producer published the run and the 8 Dec partition within the same minute (23:57Z). The partition can be rewritten later with D+1 alerts. The existing sync runs **only when the app starts**; there is no periodic sync. The daily reader does not cache, so a refreshed partition shows after the next sync.
- **Q4. Band limits.** **Not as fields in the reference run.** They appear only inside `beta_report.methodology` text ("1–10 seguimiento, 11–28 alerta, 29+ crítico"). Older runs published them as `condition_model.alert_threshold` (11) and `condition_model.threshold` (29). The dashboard reads those when present and falls back to the constants in `shared/risk_thresholds.py`.
- **Q5. `quadrants` elsewhere?** Before this change: in the loader's validation (`_validate_beta_report`) and in `_scoped_report`, which hid the whole Beta view when `quadrants` was missing. Both are removed. Nothing reads `quadrants` or `comparison.quadrant` now.
- **Q6. Both flags `true`?** **Never.** In 4,200 rows of `daily.json` (3,643 observed only, 430 estimated only, 127 neither) and in the three partitions checked, no row has both. The reader and the view still treat both-true as Observada.

## Methodology text (change 5)

`beta_report.methodology` (about 16,500 characters, shown unedited under "Metodología publicada") differs from the approved copy "Cómo se calculan los Puntos de Riesgo y el promedio histórico" in four ways. Not resolved in code:

1. It defines "Puntos de Riesgo" as the **daily score 0–65** averaged per week; the approved copy defines them as **open conditions, 1/2/3 points each**. The published text covers the second model only as a "vista previa" and as the "especificación reproducible del modelo Beta".
2. Its scatter section describes the **old four-quadrant chart** with a relative 75th-percentile threshold; the new scatter uses the fixed 10 and 29 limits.
3. It describes the weekly bar as the average of observed days (consistent with the copy), but the estimate rule behind "Estimada" (daily rows with `estimated: true`) is not in the text.
4. It still says "Alerta" 11–28 and "crítico" 29+ for the preview, which agrees with the approved bands.

## Mapping used where the redesign read `condition_model`

| Redesign element | Used when the model is absent |
| --- | --- |
| Resumen tiles (levels) | `beta_report.counts` (weekly change) tiles + `scoring_coverage` caption + `weekly_review_order`; level tiles show the model-missing message |
| Ranking | `rows[]` in published order: Puesto hist. (`rank`), Promedio histórico (`points`), Prioridad (`priority`), semanas y días observados, domains (`domains`), Cambio semanal (`comparison`) |
| Historial tiles | Promedio histórico (`rows[].points`), Cambio semanal (`comparison`), semanas con hallazgos graves (`scoring_review.finding_history`), principal aporte (top `score_drivers`) |
| Qué destaca | recurring groups (`group_weeks`) + domain points (`score_drivers`) + highlighted records (`headline`) |
| Scatter, level chip, banner level, G3 notice | no equivalent: "Modelo de condiciones no disponible" / "No disponible" |

Open point: `rows[].priority` (high for 5 units, low for 5, empty for 40) is not described in the handoff and differs from `scoring_review.level`. It is shown as "Prioridad" exactly as published; its meaning needs confirming.

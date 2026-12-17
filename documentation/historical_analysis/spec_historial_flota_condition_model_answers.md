# Technical Requirement — Histórico de Flota (EMIN): adopt the producer's answers to M1–M6

Date: 2026-12-17 · Area: Dashboard (`coddi-ai/tds_alerts_dashboard`) and `src/mailing/` · Producer: `coddi-ai/Analisis_Historico_Flota`

## Related documents

| Document | Role |
| --- | --- |
| `missing_items.md` (10 Dec) | The M1–M6 questions raised while implementing the condition model. |
| `HANDOFF_CLAUDE_EMIN.md` | The producer's answers. Normative for field names and meanings. If this spec and the handoff differ on a field name, the handoff wins and the difference is reported. |
| `spec_historial_flota_redesign.md` | Partly replaced here: E2 (tile and "Qué destaca"), E3 (dashed 29 line), E4 (heatmap rule), decision 11. |
| `spec_historial_flota_daily_scores_zones.md` | Open decision 1 is answered. Change 4 (three-zone scatter) and change 2 (package loader) stay as written. |
| `spec_mailing_problemas_criticos_evolucion.md` | Partly replaced by change 6 (table in change 6.9). |

## Context

The producer answered all six items. Nothing needs to wait for the producer, but five answers change how the consumer behaves:

- **Two averages with two scales.** `beta_report.rows[].points` and `comparison.*` are daily-score means (`daily_score_mean`, no bands). `condition_model.rows[].historical_points` and `.previous_average` are cumulative (`risk_points_cumulative`, bands 10 / 29). The screens mix their names.
- **E-mails use the wrong scale.** Both e-mails classify one day's daily score with the cumulative bands 10 / 29. The producer confirms those bands do not exist for the daily score. In the checked data a unit reached 29 on 0.9% of unit-days, while the dashboard shows 11 critical units. A mail can say "no critical units" while the dashboard shows 11.
- **Daily objects are not a stable base.** The producer rewrites every daily object on each publication and gives no completion time. It only tries at 06:00 and 07:00 Santiago to deliver day D before 08:00 on D+1.
- **Source freshness is now published.** The dashboard computes its own "old" flag and should read the published one.
- **Provenance changed.** Some fields were removed and `provenance_version = 2` was added.

**Scope.** Data consumption, labels and the two e-mails. No score, band, level or ranking is recalculated.

**Replacement rule.** Everything this spec names as replaced is removed, not kept beside the new behavior. Anything not listed stays unchanged.

## Required Changes

### 1. Verify the run first (read-only)

The run checked on 10 Dec (`…353ef2c9…`) predates these changes. The producer verified `2026-W50/latest.json` → `20261210T0000-0300-4f70141aed00f87f64050adcd48378661167c03cf968ad6856061a0d4c37c85e` (cut 9 Dec 2026, 50 units).

1. Re-sync. The cache is keyed by `run`, so the newer delivery is picked up.
2. Deliver `historico_flota_verification_m1_m6.md`. For each field below, mark Available or Missing, and give the path and one example value for one unit. Anything Missing is reported to the producer and is not derived in the dashboard. The work that depends on it stops.

| Field | Expected content |
| --- | --- |
| `source_freshness.sources` (next to `condition_model.source_dates`; confirm path) | Per source: `last_record`, `age_days` against the cut, `old` (from 14 days). All three are null without a record. |
| `condition_model.rows[].recent_cutoffs` | 14 calendar days up to the cut, oldest first. Each entry has `day`, `points` and `level`, with points and level null before any evidence. |
| `condition_model.provenance` | `provenance_version = 2`, `run_id`, `sha256`, `manifest_sha256`, `cutoff`, `preview`, `source_columns_sha256`, `history_basis`, `detail_version`, `manifest_version`. |
| `scale` | `risk_points_cumulative` on `condition_model.rows[]`; `daily_score_mean` on `beta_report.rows[]`. |
| `condition_model.rows[].historical_points`, `.previous_average` | Cumulative averages. `historical_points` includes the cut week and `previous_average` excludes it. |
| `condition_model.bands.green_max`, `.red_min` | 10 and 29. |
| `legacy_fields.quadrants` | Marks `beta_report.quadrants` as obsolete. |
| `online.unconfigured` | Lists `alert_coverage`, `corrective`, `downtime`. |
| Evidence date of the run | Expected `manifest.online.evidence_as_of`. Confirm. |

3. In the same document, answer two questions with data. The decision itself is the team's (change 4):
    - Which field feeds each "Promedio histórico" shown today: the ranking column, "Puesto hist.", the unit tile, the scatter, the tooltips.
    - The highest `historical_points` among the 50 units (it decides whether the 0–40+ scale in change 4.2 holds).

### 2. Provenance check (M5)

- **Applies to:** the loader of `beta_report.condition_model`.
- **Required:** `run_id`, `sha256`, `manifest_sha256` and `cutoff`. The first three must match the alert-input entry of the package manifest, and `cutoff` must match the package cut. This is the check already built; this spec confirms it as the contract.
- **Optional (read when present, never a reason to drop the model):** `base_package_run`, `base_package_manifest_sha256`, `base_package_files_sha256`, `preview`, `source_columns_sha256`, `provenance_version`, `detail_version`, `history_basis`, `manifest_version`.
- **`provenance_version`:** 2 is expected. Absent (an older run) is accepted. Any other value loads the model and logs a warning.
- A failure on a required field drops only the condition model and shows the existing "Modelo de condiciones no disponible en este corte." The log names the field and gives the run, the expected value and the found value.

### 3. Source freshness and coverage (M2)

1. **Replaces** the dashboard's own 14-day "old" calculation with the published `source_freshness.sources[]` (`last_record`, `age_days`, `old`). A null triple shows "Sin registro". The flag is informative: it does not certify coverage and does not change any score.
2. **"Fuentes de Datos" panel.** Per source: name, last record (`dd-mm-aaaa`), age in days, and a chip "Antigua" when `old` is true. The panel keeps run, contract, cut and `published_at` (zones spec, change 2) and adds `provenance_version` and `history_basis`. The pill count `{x}/{y}` keeps its current definition.
3. **Next to the level.** A shared "Vigencia y cobertura" element goes in Flota > Resumen de Condición, and the same element goes in Historial por equipo > Resumen de Condición. It sits next to the level and the "Semana parcial" chip.
    - A line with each source and its date. Source names in Spanish: Alertas, Mantención, Eventos, Horómetro, Aceite.
    - When `online.unconfigured` is not empty: "Cobertura limitada: {cobertura de alertas, correctivas, detenciones} sin integración independiente. No restan puntos ni reemplazan los registros existentes." Key mapping: `alert_coverage` → cobertura de alertas, `corrective` → correctivas, `downtime` → detenciones.
4. **Methodology collapsible** ("Cómo se calculan los Puntos de Riesgo y el promedio histórico") adds two sentences:
    - "Si faltan alertas recientes, pueden permanecer hallazgos abiertos acumulados; revise la vigencia de las fuentes."
    - "El historial se reconstruye por fecha de ocurrencia con los datos disponibles hoy; no refleja lo que se conocía en cada corte pasado." This is shown when `history_basis = retrospective_occurrence_date`.

### 4. Names and scales of the averages (M3)

| Quantity | Field | Scale | Label | Used in |
| --- | --- | --- | --- | --- |
| Mean of observed daily scores | `beta_report.rows[].points`, `comparison.*` | `daily_score_mean` (0–65, no bands) | **Promedio histórico diario** | Weekly bars, "+n pts" in Qué destaca |
| Mean of the weekly cumulative points, **including** the cut week | `condition_model.rows[].historical_points` | `risk_points_cumulative` | **Promedio acumulado semanal** | Unit tile |
| Same, **excluding** the cut week | `condition_model.rows[].previous_average` | `risk_points_cumulative` | **Promedio histórico anterior** | Scatter vertical axis, tooltip, e-mails |

1. **Scatter.** y = `previous_average`, x = `current.points`. The axis is correct and does not change.
2. **Unit tile (E2) "Promedio histórico".** Replaces the field, label, caption and scale.
    - Value: `historical_points`. Label: "Promedio acumulado semanal".
    - Caption: "Promedio de los puntos acumulados semanales, con la semana del corte · escala 0–40+".
    - Gauge: neutral colour, the same 0–40+ scale and tick labels as the Puntos de Riesgo gauge, marker at min(value, 40) / 40.
    - It replaces the previous caption "Promedio de puntos diarios · escala 0–65", which is wrong for this value.
    - If the data check (change 1.3) shows values above 40, the team records the scale it chooses in the verification document. This is the team's decision.
3. **Ranking "Promedio histórico" column and "Puesto hist.".** The team decides, from the data check, which field feeds them, and records the decision. Whatever the choice:
    - The column header and a tooltip state the scale, using the labels above.
    - The tie-break inside each group (Puntos descending, then the average) uses the same field the column shows.
    - "Puesto hist." keeps ranking by the field its tooltip names.
4. **Rule.** Every displayed average carries its scale label. A screen never compares, sums or plots a daily-scale value against a cumulative-scale one. The label follows the field's declared `scale`. If the declared `scale` and the field disagree, the label follows the field and the mismatch is logged.

### 5. Corrections to the redesign that follow from the answers

1. **Weekly bars (E3).** Remove the dashed "Umbral crítico · 29" line and its legend entry (decision 11 of the redesign spec no longer applies). The threshold 29 belongs to the cumulative scale. The y-axis minimum of 35 existed to fit that line and is removed. The axis ends at the highest weekly total rounded up to the next 5.
2. **Qué destaca (E2).**
    - "+n pts" is `group_points[group]`, a contribution to the Promedio histórico diario. It is shown only when the field exists for the group.
    - Add a row "Sin grupo" for each domain with a value in `ungrouped_domain_points[domain]`, with the domain as secondary text.
    - **Replaces** the total line "Suma de condiciones abiertas · {x} Puntos de Riesgo · nivel {nivel}" with "Suma de aportes · {x} puntos del promedio histórico diario", where x = `rows[].points` of the unit. No level chip on that line. The two links stay.
3. **Heatmap (E4).**
    - Cell value = alert + event + oil from `group_week_counts[group][week]`; a missing key is 0. The colour steps are unchanged (1, 2–4, 5–9, 10+). The tooltip stays "{YYYY-Www} · {grupo} · {n} registros".
    - Intervention markers come from `group_intervention_weeks[group]`.
    - Weeks with a count in a row equal `group_weeks[group]`. The same number feeds "{n} semanas con señales" in Qué destaca and in the row label.
    - **Removes** the old equality between the weekly "Eventos y fallas" lane and the sum of the heatmap cells. The timeline applies milestone filters and is not the control total of the map.
4. **Daily scale has no bands.** No level chip, colour or threshold derived from 10 / 29 is applied to a daily-scale value anywhere. That covers the weekly bars, Qué destaca and "Ranking por Jornada".

### 6. E-mails on the cumulative scale (M1, M6)

Applies to "Problemas críticos" and "Evolución". **Replaces** the use of `daily_scores/day=…/scores.json` by both mails. "Ranking por Jornada" keeps reading daily objects.

1. **Reference day E** is the operating day before the send date: Sunday for the Monday mail, Wednesday for the Thursday mail. At send time, read directly (no cached copy) `…/golden/emin/<ISO week of E>/latest.json` and its package. Validate as in change 2 of the zones spec (same `run` across files, contracts) and the provenance of change 2 above. Per unit, from `condition_model.rows[]`: x = `current.points`, level = `current.level`, y = `previous_average`.
2. **Gate.** The mail is sent only if the run's cut equals E and the condition model is valid. Otherwise nothing is sent, an error is logged with the expected day, the cut found and the run, and there is no retry. This replaces the "daily object of the day before exists" gate. When the cut is later than E, the mail is also not sent (see Optional considerations).
3. **Critical unit** = `current.level` is critical (equivalent to 29 or more points). The mail reads the level and does not reclassify. Zone background and boundary lines use the shared thresholds, read from `condition_model.bands.green_max` / `.red_min` when present. The zone rule and the axis maxima of the zones spec (change 4) stay.
4. **Evidence flags are removed.**
    - Remove the "Evidencia" column, the chips "Observada" / "Estimada" and the "Estimada" mention in the image `alt`.
    - A unit with null `current.points` or `current.level` is "Sin evidencia": not plotted, not classified, and counted in the existing "sin evidencia" line.
    - A unit with a level but a null y is listed in the table with "No disponible" in that column and is not plotted.
5. **Content changes (Spanish).**
    - Table columns: Equipo · Nivel · Puntos de Riesgo · Promedio histórico anterior. In "Evolución", the two day columns are unchanged.
    - New line "Vigencia de las fuentes": "{Fuente} al {dd-mm-aaaa}" for each source, with "· antigua" when `old` is true.
    - A chip "Semana parcial" next to the Jornada date when `cutoff.complete` is false.
    - The subtitle keeps "Evidencia al {evidence_as_of}", now taken from the package.
6. **Thursday baseline.**
    - The Monday send record stores a snapshot per unit (`points`, `level`, `previous_average`), plus `run`, `cut`, `published_at`, `evidence_as_of` and `source_freshness`.
    - The Thursday baseline **is that snapshot**. It is never rebuilt, because past cutoffs are reconstructed with today's data and can change.
    - Log `baseline_drift` on Thursday: the number of units whose points or level in the snapshot differ from the Thursday run's `recent_cutoffs` entry for the baseline day. It is informative and does not stop the send.
    - **Fallback with no Monday record.** The baseline day is the day before that Monday. Points and level come from the Thursday run's `recent_cutoffs`. There is no baseline y, so the scatter shows reference dots only, with no arrows or hollow circles, plus the line "Posición anterior no disponible". The table is complete. If that entry is missing or null, the mail is not sent and the reason is logged.
    - The reference day must still be later than the baseline day.
7. **Schedule.**
    - The Monday mail stays at **16:30** (America/Santiago) and the Thursday mail at 18:00. Update the guard test to 16:30.
    - The Monday footer hour comes from the same constant as the schedule: "Se envía los lunes a las {hora} (hora de Santiago)."
    - **Availability probe.** Every Monday at 08:00, in production only and read-only, check whether the run with cut = Sunday is published. Send nothing. Record `{date, expected cut, run, cut found, published_at, available}`. Use `published_at` of the pointer, not object timestamps, which are overwritten. One worker performs the probe, as for the other slots.
    - Moving the send back to 08:00 is the owner's decision after reviewing the probe records. The implementation is changing the constant, the guard test and the footer.
8. **Send record** adds `published_at` and `source_freshness`. The rest of change 5 of the mailing spec stays.
9. **What this replaces in the mailing spec:**

| Mailing spec | Now |
| --- | --- |
| 1.2 Reference day = latest published daily object | Exactly E (6.1) |
| 1.3 Gate on the daily object | Cut equals E (6.2) |
| 1.4–1.5 Baseline and re-read of the baseline day | Snapshot plus drift log (6.6) |
| 2.1 Critical by daily points | Level from `current.level` (6.3) |
| 2.2 Estimated rows and `null` axes | Evidence flags removed (6.4) |
| Tables of changes 3 and 4, "Evidencia" column | Change 6.5 |
| Appendix A: Monday footer hour, "Estimada" chip, "Promedio histórico" column | Changes 6.5 and 6.7 |
| Dependency on the daily-scores reader | Dependency on the package loader (zones spec, change 2) |
| Decisions 2 and 5 | Replaced by 6.6 and 6.7 |

## Functional Rules

1. **No recalculation.** Levels, averages, freshness flags and contributions come from the package.
2. **Level source.** Levels and counts come only from `condition_model.rows[].current.level`.
3. **Quadrants.**
    - `beta_report.quadrants` is obsolete (`legacy_fields.quadrants`) and is not read.
    - `condition_model.quadrants` classifies movement across 29: both high = critical, only current high = recent_worsening, only previous high = recent_improvement, both low = healthy. Units missing a coordinate are not counted.
    - It is not a level, and it is not used for counts, filters or the scatter. Its "critical" count can differ from the level count.
4. **Past cutoffs are retrospective.** `recent_cutoffs` and the history are rebuilt by occurrence date with today's data (`history_basis`).
5. **Daily objects can be rewritten.** Their modification date is not a change signal and nothing depends on it. The only publication time used is `published_at`.
6. **Missing is not zero.** `null` shows "No disponible", or "Sin evidencia" for a unit without points.
7. **Santiago time.** Send times and operating days are America/Santiago.
8. **Unchanged.** Scores, bands, ranking logic, the three-zone rule and thresholds, the existing alert mails, and everything outside Histórico de flota and the two mails.

## Acceptance Criteria

**Verification and provenance**
- [ ] `historico_flota_verification_m1_m6.md` is delivered. Every Missing field names its path, and the ranking-field and scale decisions are recorded with the data.
- [ ] The reference run (or a later one) loads with its model. A run without `base_package_*` loads. `provenance_version` other than 2 loads with a warning. A missing `cutoff` drops only the model and the log names it.

**Freshness and coverage**
- [ ] No 14-day calculation remains in the code. "Antigua" follows the published `old`, and a null triple shows "Sin registro".
- [ ] "Fuentes de Datos" shows date, age and flag per source, plus `provenance_version` and `history_basis`.
- [ ] "Vigencia y cobertura" appears in both Resumen de Condición cards and lists every entry of `online.unconfigured`.

**Averages**
- [ ] The unit tile equals `historical_points` for all 50 units and is labelled "Promedio acumulado semanal".
- [ ] The scatter's y equals `previous_average` for all 50 units.
- [ ] Every "Promedio histórico" on screen shows its scale. No screen compares or sums values of different scales.

**Redesign corrections**
- [ ] The weekly bars have no 29 line and the axis ends at the highest total rounded up to 5.
- [ ] In Qué destaca, group chips plus "Sin grupo" rows equal `rows[].points` for all 50 units (tolerance 1e-6), and the total line carries the daily-mean label.
- [ ] Heatmap weeks per row equal `group_weeks[group]`. Cell colour follows alert + event + oil. Intervention markers follow `group_intervention_weeks`.
- [ ] No level chip or colour derived from 10 / 29 appears on a daily-scale value.

**E-mails**
- [ ] Neither mail reads `daily_scores/`.
- [ ] A mail is sent only when the run's cut equals E, and a gated slot logs the expected day, the cut found and the run.
- [ ] The critical list equals the units with `current.level` critical. The headline count equals the dashboard's critical level count for the same run.
- [ ] There is no "Evidencia" column or "Estimada" chip. Units with null points are counted as "sin evidencia".
- [ ] "Vigencia de las fuentes" and "Semana parcial" (when `cutoff.complete` is false) appear.
- [ ] The Monday footer shows 16:30, and changes if the constant changes.
- [ ] The Thursday mail uses the Monday snapshot even if `recent_cutoffs` now differs, and logs `baseline_drift`.
- [ ] With no Monday record, the mail compares through `recent_cutoffs`, with no arrows and the line "Posición anterior no disponible". With no usable entry, it is not sent.
- [ ] The Monday 08:00 probe logs `published_at` and availability, sends nothing, and runs once per slot.
- [ ] Tests cover: gate (cut equal, earlier, later), baseline snapshot and fallback, drift, null level, zone boundary points (10, 10), (10.1, 5), (28.9, 28.9), (29, 0), (0, 29), schedule constants, footer hour, and the probe.

## Decisions (closed 2026-12-17)

| # | Item | Decision |
| --- | --- | --- |
| 1 | E-mail scale | Move now to the cumulative scale. Do not wait for client feedback. |
| 2 | Monday send time | Keep 16:30. Return to 08:00 only after the probe records support it. |
| 3 | Which average the tile and ranking use | The team investigates the data and decides (changes 1.3 and 4). Defaults: tile on `historical_points` with the 0–40+ scale. |

## Open dependencies (not blocking)

- **Source lag.** There is no confirmed lag or SLA per source (alerts, maintenance, oil). The producer needs the source owners to confirm. Until then freshness is shown, not enforced.
- **Completion time.** The producer gives no guarantee; the probe provides the evidence.
- **Daily-scale bands.** Still waiting on client feedback. The e-mails no longer depend on it.

## Optional considerations (not mandatory scope)

- Highlight, in the mail, when the alert source's last record is earlier than the reference day.
- Use `recent_cutoffs` for the reference day when a run's cut is later than E, instead of not sending (the y axis would still be missing).
- Add the coverage-limit note to the e-mails.
- Add a "Sin grupo" row to the heatmap from `ungrouped_week_counts`.
- Add a 14-day strip of cumulative points per unit from `recent_cutoffs` on Historial por equipo.
- Notify the technical contacts when the Monday probe finds no run.

# Missing items after the 2026-12-10 delivery

Date: 2026-12-10 · Written for: the producer team (`coddi-ai/Analisis_Historico_Flota`) and the spec owner. Follows `pipeline_answers_requested.md`, which answered the questions of `pipeline_note_condition_model_and_evidence_charts.md`.

Run checked: `20261210T0000-0300-353ef2c9d3de2a97b2ac79c28de14c2122e97eaf12b729353446d6d69ebaaa3e` (contract `coddi.emin.historical-dashboard.v5`, cut 9 Dec 2026, `cutoff.complete = false`, 50 units), read from S3 `2026-W50/latest.json`.

## What the delivery settled

Everything asked in Part A and Part B of the previous note is answered, and the data matches the answers. Checked on all 50 units:

| Item | Result |
| --- | --- |
| `condition_model` back, `bands` / `alert_threshold` / `threshold` / `scale` published | Yes (10 / 29, 11, 29, `risk_points_cumulative`); every unit has x and y; `level = critical` exactly when points ≥ 29 |
| `comparison.latest_*` for units with no `current_average` (11 of 50) | Yes |
| `weekly_scores` | Mean of weeks equals `rows[].points`; cut week equals `current_average`; sources add up to `points`; days ≤ 7 |
| `group_week_counts` / `group_intervention_weeks` / `ungrouped_week_counts` | Weeks with a count equal `group_weeks`; names match |
| `group_points` / `ungrouped_domain_points` | Groups plus residual equal `score_drivers` per domain (1e-6) |

The dashboard now reads all of it. The items below are what is still missing or unclear. Each one says what we saw, what we need, and what we do meanwhile.

---

## M1 — Publication time of the daily objects

**Seen.** `daily_scores/day=2026-12-09/scores.json` and `day=2026-12-08/scores.json` were both written on 10 Dec at 18:09 UTC (15:09 Santiago), with the run that carries cut 9 Dec. In the previous check all 84 objects had one write instant (9 Dec 23:57 UTC, 20:57 Santiago). So the object of day D reaches S3 on the afternoon or evening of D+1.

**Why it matters.** The Monday 08:00 e-mail ("Problemas críticos") reads the object of Sunday. With this rhythm that object does not exist at 08:00 and the e-mail is stopped by its data gate every week. The Thursday 18:00 e-mail depends on Wednesday's object in the same way.

**Need.**
- **Q-M1a.** Can day D be published **before 08:00 on D+1** (any hour before that is fine for us)? If not, what is the real schedule per weekday?
- **Q-M1b.** Are all objects rewritten on every run (same timestamp for the whole prefix), or only the days that changed? We cannot tell which days changed, and a silent rewrite of an old day would change a baseline we already used.

**Meanwhile.** The e-mails do not work around it: no earlier day is used, a gated slot is recorded and nothing is sent. The Monday slot moved to 16:30. The Monday record keeps a snapshot of what it showed, so a rewrite of an old day cannot change Thursday's baseline; the Thursday record logs how many units differ from the object now (`baseline_drift`).

## M2 — Source freshness against the cut

**Seen.** `condition_model.source_dates`: alerts 2026-12-06 and maintenance 2026-12-06, events and hour meter 2026-12-09, **oil 2026-11-22 (17 days)**, for a cut of 2026-12-09. `online.unconfigured` still lists `alert_coverage`, `corrective` and `downtime`. The provenance names the alert run `20261209T170215966133Z-1`.

**Why it matters.** The cumulative level depends on open alerts. A unit can be "Crítico" or "Sin hallazgos" with three days of alerts missing, and the daily mail would present it as the state of the previous day.

**Need.**
- **Q-M2a.** What is the expected lag per source (alerts, maintenance, oil)? Is "alerts up to the cut day" a goal, and from when?
- **Q-M2b.** What do `alert_coverage`, `corrective` and `downtime` being unconfigured mean for the level? Do they lower it, hide records, or only limit the evidence screens?

**Meanwhile.** The dashboard shows each source with its last-record date and an "old" flag from 14 days (`Fuentes de Datos`), and says the cut week is partial.

## M3 — Two different "historical averages" with the same name

**Seen.** Both are called Promedio histórico, on different scales:

| Unit | `rows[].points` (daily scale) | `condition_model.rows[].historical_points` | `comparison.previous_average` | `condition_model.rows[].previous_average` | `current.points` (cumulative) | `current_average` (daily) |
| --- | --- | --- | --- | --- | --- | --- |
| CT-226 | 7.65 | 5.83 | 7.58 | 5.66 | 11 | 11.0 |
| BULL-033 | 1.63 | 19.50 | 1.64 | 19.22 | 58 | 0.0 |
| CF-029 | 2.78 | 21.22 | 2.78 | 21.13 | 34 | none |
| EXC-055 | 0.68 | 16.37 | 0.69 | 16.24 | 28 | 0.0 |

The daily-scale pair (`rows[].points`, `comparison.*`) feeds the weekly bars and the points per domain and group. The cumulative pair (`historical_points`, model `previous_average`) feeds the scatter. A unit such as BULL-033 reads 1.6 on one and 19.5 on the other.

**Need.**
- **Q-M3a.** Confirm the definition of `condition_model.rows[].historical_points` and `.previous_average` (we read them as the average of the weekly cumulative points before the cut). If that is wrong, the scatter's vertical axis is mislabelled.
- **Q-M3b.** Please give the two quantities different field names or a `scale` next to each (`daily_score_mean` / `risk_points_cumulative`), so a consumer cannot mix them. Today only the model block carries `scale`.

**Meanwhile.** On the unit page the "Promedio histórico" tile still shows the cumulative one, while the contribution lists and the weekly bars say "promedio histórico diario" (daily scale). We worded the notes that way and did not merge the two numbers.

## M4 — Legacy `beta_report.quadrants`

**Seen.** `beta_report.quadrants` = `{counts: {critical: 10, healthy: 20, recent_improvement: 0, recent_worsening: 9}, threshold: 5.1}` (the old daily-scale scheme). `condition_model.quadrants` = `{critical: 0, healthy: 39, recent_improvement: 0, recent_worsening: 11}`, while the same model has **11 units at level critical**. Three different "critical" counts coexist (10, 0 and 11).

**Need.** **Q-M4.** Remove the legacy block, or document it as deprecated; and say what `quadrant` means in the model (it is a movement classification, not the level).

**Meanwhile.** Agreed: the dashboard does not read the legacy block, and takes levels only from `condition_model.rows[].current.level`.

## M5 — Provenance fields that disappeared from the model

**Seen.** Earlier runs published, in `condition_model.provenance`: `base_package_run`, `base_package_manifest_sha256`, `base_package_files_sha256`, `source_columns_sha256` and `preview`. The current run has none of them, and adds `detail_version`, `history_basis` and `manifest_version`. The consumer validated those fields as required, so it **dropped the whole model** for this run (the log said "condition model dropped"), which would have shown "Modelo de condiciones no disponible" for a package that is correct.

**Need.** **Q-M5.** Please confirm that removing those fields is intended and that the new set is the contract. The delivery note says fields are additive; this change removed fields, so the version of the provenance block should change or the removal should be announced.

**Meanwhile.** We relaxed the check: `run_id`, `sha256`, `manifest_sha256` and `cutoff` must still match the manifest; the old fields are verified only when present. If you want a stricter consumer check, tell us which fields to require.

## M6 — Level of a single day, for the daily e-mails

**Seen.** `daily_score_scale.bands` is `null`, as answered: 10 / 29 are not defined for the daily score. The two weekly e-mails ("Problemas críticos" on Mondays, "Evolución" on Thursdays) classify each unit on the daily score of one day, using 10 / 29. On the 84 published days a unit reached 29 or more on 25 days (0.9% of unit-days), so "critical" almost never appears.

**Decision on our side.** Keep the current scale until the client gives feedback.

**Need.** **Q-M6.** When the client's feedback arrives, we may need the cumulative position **per day**, not only at the run's cut. Today `condition_model.rows[].weeks[]` has weekly points and `parallel_cutoffs` keeps only the five highest units per week. Could the package publish, for the last 14 days, each unit's cumulative points and level at each cutoff (for example `condition_model.rows[].recent_cutoffs[{day, points, level}]`)? That would allow Monday-versus-Thursday movement on the scale that has bands.

---

## Closed on our side

- **High-severity e-mail to `tds@coddi.ai`.** The pipeline answer has no delivery confirmation and says the historical producer sends no e-mail. Nothing is expected from the producer; the project owner guarantees that `tds@coddi.ai` is among the recipients.
- **Cache by run.** The consumer keys its cache by `run`, so a new delivery in the same ISO week is picked up.

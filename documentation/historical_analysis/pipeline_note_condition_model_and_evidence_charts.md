# Note for the pipeline team — scatter scale and evidence charts of Histórico de Flota

Date: 2026-12-09 · Written for: the producer team (`coddi-ai/Analisis_Historico_Flota`) and the spec owner. Please confirm the scope, apply the changes, or propose another solution (every open question is marked **Q**).

Run checked: `20261209T0000-0300-d05a8af19038b6df7db3fbe7acc088b4a014321d4acdd08d8ca204aac2064382` (contract `coddi.emin.historical-dashboard.v5`, cut 8 Dec 2026, `cutoff.complete = false`, 50 units, 84 days of daily scores). Field paths: `br` = `dashboard.json.gz → beta_report`. Companion document: `historico_flota_verification.md` (full N1–N13 table).

---

## Part A — The scatter has no `condition_model` to read

### A.1 What happens today

The "Posición en la Flota" scatter was built on `beta_report.condition_model`: per unit, the **Puntos de Riesgo at the cut** (x) and the **previous historical average** (y), with a level per unit and band limits. The reference run has **no `condition_model`** (the W48 run has it). Without it the dashboard cannot know the level of a unit, the Puntos de Riesgo, the band limits or the weekly findings, so those blocks show "Modelo de condiciones no disponible en este corte." / "No disponible".

### A.2 What the dashboard does now (this change)

So the chart is not empty, when `condition_model` is absent the scatter is drawn from fields the package **does** publish:

| Axis / colour | Source | Scale |
| --- | --- | --- |
| x — average of the cut week | `br.rows[].comparison.current_average` | daily score, 0–65 |
| y — average of the earlier weeks | `br.rows[].comparison.previous_average` | daily score, 0–65 |
| zones and dot level | shared limits 10 / 29 applied to x and y (green ≤ 10 on both, red ≥ 29 on either, yellow in between) | — |

Behaviour and limits of this fallback:

- It is visibly labelled: the x axis reads "Promedio de la semana del corte (puntaje diario)" and a note under the chart says the model is not published and the 10 / 29 limits are applied to the daily scale.
- It is **not** the old chart. The old x was cumulative open-condition points; the new x is a weekly mean of a daily score. The two are different quantities and units move differently between them.
- A published `condition_model` always wins; the fallback is only used when it is missing. One switch (`DERIVE_SCATTER_WITHOUT_MODEL` in `dashboard/components/emin_fleet.py`) turns the fallback off and shows the "not available" note again.
- Result on the reference run: **all 50 units are placed**. 39 use `comparison.current_average`. The other 11 have a null `current_average` (no observed day in the cut week, whose only days are 7 and 8 Dec); they are drawn as **diamonds** with the mean of their latest observed week, computed by the dashboard from `daily.json` (observed, non-estimated days; the same rule reproduces `current_average` for the 39 units that have one). The tooltip names that week (W46 to W49). Zones: **green 42 · yellow 8 · red 0**. Largest x is 21.0 and largest y is 7.58, so no unit reaches 29.
- The fallback for those 11 only reaches the 84 days of `daily.json`; a unit with no observed day there would stay out of the chart (none does today).
- The cut week is partial (`complete = false`, 2 observed days for CT-226): x is preliminary. The note says so.

### A.3 The issue to settle

The bands 10 and 29 were set on the **cumulative Puntos de Riesgo** scale (from the W48 percentiles 10.25 and 28.2; old `quadrants.threshold` was 5.1). The averages of the daily score live on a much lower scale (fleet maximum 21 for the cut week, 7.6 for history), so with these limits the chart can never show a red unit and shows 7 yellow. Both of these are true at the same time:

1. The spec asks for one pair of limits, 10 and 29, shared by daily and cumulative conditions (`shared/risk_thresholds.py`).
2. The values the package publishes today (`comparison.*_average`, `rows[].points`, daily `points`) are on the daily scale, where 29 is far away from every unit.

**Q-A1.** Are 10 and 29 meant to apply to the daily score (0–65) as well as to cumulative Puntos de Riesgo? If yes, the derived chart is the intended one and zero red units is a correct reading. If no, which limits apply to the daily scale?

### A.4 Options for the producer

| Option | What the producer publishes | Effect in the dashboard |
| --- | --- | --- |
| **1. Put `beta_report.condition_model` back** (preferred if the cumulative metric stays the product metric) | The same block W48 has: `rows[]` with `current.{points, level, movement, active, urgent_week …}`, `previous_average`, `alert_threshold` (11), `threshold` (29), `source_dates`, `coverage_limitations`. | The original chart, ranking levels, weekly findings and "Qué destaca" levels return. The fallback is no longer used. |
| **2. Keep the weekly averages as the metric** | Say so in the contract and publish, per unit: level, and the band limits as fields (`bands.green_max`, `bands.red_min`) **calibrated for the daily scale**. | The fallback becomes the real chart; the dashboard reads the limits from the package instead of the constants. |
| **3. Publish both** | `condition_model` and the averages, each with its own scale name (`scale: "risk_points_cumulative"` / `"daily_score_mean"`). | The dashboard can show either; a switch is needed on our side (not built). |

**Q-A2.** Which option? If 1, why did the v5 run drop the block (intentional, or the builder ran without the condition step)? The reference run's manifest lists `online.unconfigured = ["alert_coverage", "corrective", "downtime"]`; is that related?

**Q-A3.** Whatever the option, please publish the limits as **fields**, not only inside the `methodology` text. Today they are read only when `condition_model.alert_threshold / threshold` exist.

**Q-A4.** Units without `comparison.current_average` (11 of 50 in the reference run): is "no observed day in the cut week" the intended reason? We place them with their latest observed week (diamond); would you rather publish that value (e.g. `comparison.latest_average` + `latest_bucket`) so we do not compute it from the daily window?

### A.5 What the dashboard keeps doing without the model

Published-fields summary (weekly change, review order, scoring coverage, methodology), ranking by Promedio histórico with original ranks under the group filter, the daily ranking, and the unit page (tiles, domains, records). Levels are shown as "No disponible" where only the model can give them. Nothing is recomputed from the model's rules.

---

## Part B — What is missing for the full evidence charts

The unit page (`Historial por equipo`) has three pieces marked **"En desarrollo"**. They are placeholders on purpose: none of them can be built from the package, and the dashboard does not derive them. Below, for each one: what it shows, what exists, what is missing, a proposed field, and how we will check it.

### B.1 Weekly bars — average daily points per week, split by source

**Shows:** one stacked bar per ISO week (alerts, events, oil) with the critical threshold, for the unit's whole history.

**Exists:** `daily.json` and the partitions have `alert_points`, `event_points`, `oil_points`, `points`, and the observed / estimated flags, per unit and day — but only for the **last 84 days** in the reference run (the W48 `daily.json` has 364 days, the earlier runs differ again). `br.rows[].points` is already the mean of the weekly means, so the weekly means exist inside the pipeline.

**Missing:** the weekly mean **by source**, for every ISO week since the first record (records start in 2024; units have up to 46 observed weeks).

**Proposed field** (in `dashboard.json.gz`, per unit, not in `observed.json`, which is already 226 MB):

```json
"units": { "CT-226": { "weekly_scores": [
  { "week": "2026-W49", "observed_days": 7, "estimated_days": 0, "no_evidence_days": 0,
    "alert_points": 4.1, "event_points": 3.0, "oil_points": 0.0, "points": 7.1,
    "partial": false }
]}}
```

**Q-B1.** Is the weekly mean taken over observed days only, or does it include estimated days? (We need it spelled out to caption the bars.)

**Acceptance checks:** the mean of `points` over a unit's weeks equals `rows[].points` (CT-226: 7.771); the last week equals `comparison.current_average` (16.5, 2 days); a week's `observed_days + estimated_days + no_evidence_days` ≤ 7; weeks of the cut are flagged `partial`.

### B.2 Heat map — records per group and week

**Shows:** rows = the unit's recurring groups (`Dominio / Componente`), columns = ISO weeks, cell = number of records, with a mark on the weeks that had an intervention.

**Exists:** `br.units[u].group_weeks` (`{group: [weeks]}`; 362 unit–group pairs in the reference run), `recurring_interventions` (`{group: record id}`), `timeline[]` (`{category, week, count, example_ids}`).

**Missing:**

- **Counts per group and week.** `group_weeks` lists the weeks but not how many records each had; `timeline` counts per category, not per group.
- **A group on each record.** `records[]` has `component`, `category`, `kind`, `week` but no group, so we cannot count them ourselves.
- **The daily window does not help:** only 160 of the 362 (unit, group) pairs appear in the 84 days of `daily.json`, and its rows list `event_groups` without per-group counts.

**Proposed field** (either is enough; the first is smaller):

```json
"group_week_counts": { "Rodado / Neumáticos": { "2026-W49": { "alert": 2, "event": 5, "oil": 0, "intervention": 1 } } }
```

or add `"group": "Rodado / Neumáticos"` to every item of `records[]`.

**Q-B2.** Which categories count as a "record" in a cell (alerts, events, oil, interventions)? We assume alerts + events + oil as the count and interventions as the mark.

**Acceptance checks:** for each group, the weeks with a non-zero count equal `group_weeks[group]`; the sum of a week's counts over all groups plus the records with no group equals `timeline` for that week; the group names are the same strings as in `group_weeks` and `recurring_interventions`.

### B.3 "+n pts" next to each group in "Qué destaca"

**Shows:** how many points each recurring group contributes to the unit's score.

**Exists:** `br.units[u].score_drivers[]` = `{domain, points, example_id}`. The points are **per domain** and add up to `rows[].points` (CT-226: 4.362 Seguridad + 3.071 Rodado + 0.242 sin dominio + 0.067 Tribología + 0.028 Instrumentación = 7.771).

**Missing:** the same points **per group** (a group is a component inside a domain, e.g. "Seguridad / Frenos"). Nothing in the package lets us split a domain among its groups, and the daily rows do not carry per-group points.

**Proposed field:**

```json
"group_points": { "Seguridad / Frenos": 2.9, "Seguridad / Dirección y estabilidad": 1.46 }
```

**Q-B3.** What do the points mean: contribution to the Promedio histórico (same scale as `score_drivers`), or to the cut week? We propose the former, so the groups of a domain add up to that domain's `score_drivers` points.

**Q-B4.** Alerts "sin dominio asignado" (0.242 for CT-226): do they have a group? If not, `group_points` will not sum to the total and we will show the remainder as "Sin grupo".

**Acceptance checks:** for every domain, the sum of its groups' points equals the domain's `score_drivers[].points` (tolerance 1e-6); the groups named exist in `group_weeks`.

### B.4 Dependencies and ordering

- B.1 is the cheapest: the series already exists in the pipeline's weekly step.
- B.2 and B.3 need the **group** carried through from the records to the scoring step; if that is a large change, B.2 (counts by group and week) can ship first, since it does not depend on the scoring.
- None of the three needs a new file. All fit in `dashboard.json.gz`; please keep `observed.json` as it is.
- The dashboard needs a **contract bump** only if the fields are required. We suggest adding them as optional under v5 and letting the view switch on when they are present (the placeholders disappear by themselves).

---

## Summary of the questions

| ID | Question |
| --- | --- |
| Q-A1 | Do 10 / 29 apply to the daily-score scale as well as to cumulative Puntos de Riesgo? |
| Q-A2 | Which option (1 restore the model, 2 averages as the metric, 3 both)? Was the missing `condition_model` intentional? |
| Q-A3 | Publish the band limits as fields. |
| Q-A4 | Units with no `current_average` (11/50): intended? Publish the latest-observed-week average? |
| Q-B1 | Weekly mean over observed days only, or with estimated days? |
| Q-B2 | What counts as a record in a heat-map cell? |
| Q-B3 | Group points: contribution to the Promedio histórico or to the cut week? |
| Q-B4 | Do alerts without domain have a group? |

# Technical Requirement — Pipeline fields for Análisis Histórico de Flota (EMIN)

As of 2026-12-01

## Context

The Análisis Histórico de Flota page (Flota and Historial por equipo, EMIN only) was redesigned and released on `dev` as dashboard 2.7.0 (commit `f56f8c8`). The dashboard only presents what the pipeline publishes. It never recomputes Puntos de Riesgo, Promedio histórico or aggregates (see `technical_requirement_analisis_historico_flota.md`, "Functional Rules").

Three pieces of Historial por equipo are shown as grey previews labelled **En desarrollo**, because the current package does not contain what they need:

| Piece on the page | What it will show | Blocked by |
| --- | --- | --- |
| Barras semanales de puntos por fuente (card "Evolución Semanal y Evidencia") | Average daily points per ISO week, stacked by Alertas / Eventos / Aceite | P1 |
| "+n pts" chip per group (card "Qué destaca en el historial") | Points each recurring group adds, summing to the unit's Puntos de Riesgo | P4 |
| Mapa de señales por componente y semana (card "Fallas, Cambios y Detenciones") | Records per recurring group per week, colour by count, intervention marker | P2, P3 |

Two more items are not blocked but make the page more reliable once fixed (P5, P6).

**What this document asks for.** New fields in the published package under a new contract version (P7). Nothing here changes how any score is calculated. The dashboard reader (`src/data/emin_historical.py`) will be extended by the dashboard team once the fields exist; the page keeps working without them.

**Package inspected.** Run `20261126T0000-0300-8a76e736…ed`, contract `coddi.emin.historical-dashboard.v5`, cut 2026-11-25 (2026-W48), 50 units. All figures below come from that run.

**Reference unit.** CT-226 is used for examples. Illustrative values are marked.

## Required Changes

### P1 · Weekly points by source, per unit

- **Needed by:** the weekly bars (and, later, selecting a bar to filter the supporting tables).
- **Today:** `daily.json` has one row per unit and day with `alert_points`, `event_points`, `oil_points`, `points`, `has_observation` and `estimated`. There is no weekly roll-up.
- **Why the dashboard cannot build it from `daily.json`:**
    - `daily.json` holds **364 days per unit** (2025-11-27 to 2026-11-25) for all 50 units. **34 of 50 units have records from before 2025-11-27** (for example BULL-027 from 2024-01-02, BULL-033 from 2024-02-05), so a weekly series built from it would miss up to two years.
    - Unobserved days must not count. In this run 4,628 of 18,200 daily rows are unobserved (2,366 not observed, 2,262 estimated), and 1,026 of them still carry `points` greater than 0 while all three source columns are 0. Only the pipeline knows how those values were produced.
    - The rule "average over observed days only" is an aggregate; it belongs in the pipeline.
- **Expected:** a `weekly` list per unit in `beta_report.units[unit]`, one entry per ISO week from the week of the unit's first dated record to the cut week, with no gaps:

```json
"weekly": [
  {
    "week": "2026-W46",
    "week_start": "2026-11-09",
    "days": 7,
    "observed_days": 5,
    "points": {"alerts": 0.0, "events": 11.2, "oil": 2.9, "total": 14.1},
    "counts": {"events": 12, "interventions": 0, "detentions": 2, "oil_samples": 2},
    "detention_hours": 5.0,
    "oil_in_alert": true
  }
]
```
*(values illustrative)*

- `points.*` is the mean over days with `has_observation = true` and `estimated = false` of `alert_points`, `event_points`, `oil_points` and `points`. A week with no observed day has `null` in all four, never `0`.
- `days` is the number of days of that week up to the cut (fewer than 7 for the first and the current week).
- `counts` and `detention_hours` carry the weekly magnitudes of the four lanes under the bars (P3).
- Weeks without any record of any kind may be omitted from `counts`/`detention_hours` but must still appear with their `points`.

### P2 · Records per recurring group, per week

- **Needed by:** the heatmap cells (colour steps 1, 2–4, 5–9, 10+; tooltip "{semana} · {grupo} · {n} registros").
- **Today:** `units[unit].group_weeks` is `{group: [week, …]}`. It says **which** weeks have a signal for each group, not **how many** records. Across the run there are 358 unit-group pairs and 2,928 group-week pairs.
- **Expected:** `units[unit].group_weekly`, same groups, same taxonomy (dominio / componente) as `group_weeks`:

```json
"group_weekly": {
  "Rodado / Neumáticos": [
    {"week": "2026-W46", "records": 12, "alerts": 0, "events": 12, "intervention_ids": [218735]}
  ]
}
```
*(values illustrative; the weeks of CT-226 "Rodado / Neumáticos" are the 32 already in `group_weeks`)*

- `records` = number of alerts plus events assigned to that group in that ISO week, with the same filter that produces `group_weeks` today.
- `intervention_ids` lists the maintenance records linked to that group in that week ("entre señales del mismo componente"), so the heatmap can draw the marker where it happened. Today `recurring_interventions` links **one** record to a group and exists for only 14 of the 358 unit-group pairs.
- Records that belong to no group are not lost: publish their count per week as `weekly[].counts.events_without_group` (see P3).
- The weeks listed for a group must equal `group_weeks[group]` exactly.
- Size: about 3,000 entries in this run; negligible.

### P3 · Weekly magnitudes for the four lanes, and what counts as an event

- **Needed by:** the lanes under the bars (Eventos y fallas, Intervenciones, Detenciones, Muestras de aceite) and the check that the weekly event count equals the heatmap total of the same week.
- **Today:** `units[unit].timeline` gives counts per category and week, but its "event" entries are only the **high-severity milestone events**: for CT-226, 131 of 9,534 event records, in 13 weeks. Detention hours are not published per week; the dashboard currently adds up the `hours` of the unit's detention records.
- **Expected:** the `weekly[].counts` and `weekly[].detention_hours` fields shown in P1, with an explicit definition of each count:

| Field | Definition to confirm (see Open Decision 3) |
| --- | --- |
| `counts.events` | Event records of the week that count as "Eventos y fallas" in the page. Must equal the sum over groups of `group_weekly[g][week].events` plus `events_without_group`. |
| `counts.interventions` | Recorded maintenance interventions of the week (today: `category = intervention`, `state = recorded`). |
| `counts.detentions`, `detention_hours` | Detention records of the week and the sum of their `hours`. |
| `counts.oil_samples`, `oil_in_alert` | Oil samples of the week, and whether any has state `alert` or `abnormal`. |
| `counts.events_without_group` | Event/alert records of the week that no recurring group received. |

### P4 · Points per recurring group that add up to Puntos de Riesgo

- **Needed by:** the "+n pts" chip per group, and the line "Suma de condiciones abiertas · {x} Puntos de Riesgo".
- **Today:** the Puntos de Riesgo of the condition model (`condition_model.rows[].current.points`) is built from `current.active[]`, whose evidence carries a **condition group** from the alert taxonomy. For CT-226 (9 points) the four open conditions are:

| Points | Source | Condition group | Component |
| --- | --- | --- | --- |
| 2 | alert | Nivel/calidad de AdBlue-DEF | DEF |
| 3 | alert | Sistema de frenos | EBS |
| 2 | alert | Sistema de frenos | Freno |
| 2 | oil | (none) | motor |

  The recurring groups the page shows are in another taxonomy: Rodado / Neumáticos, Seguridad / Frenos, Seguridad / Dirección y estabilidad, Instrumentación / Tablero e indicadores. Across the run there are **20 named condition groups and 130 recurring groups, with no name in common**; the 129 oil conditions have no group at all. The only per-group points in the package are `units[unit].score_drivers`, by domain, and they add up to a different number (see P6).
- **Expected:** `condition_model.rows[].group_points`:

```json
"group_points": [
  {"group": "Seguridad / Frenos", "points": 5},
  {"group": "Consumibles / AdBlue-DEF", "points": 2},
  {"group": "Aceite / Motor", "points": 2}
]
```
*(values and group names illustrative)*

- The sum of `points` must equal `current.points` for every unit with a non-null `current`.
- Each active condition must map to exactly one entry. Either map conditions to the recurring-group taxonomy of P2, or publish the condition taxonomy and tell us which one the page should use (Open Decision 2). The page needs one taxonomy for the "Qué destaca" rows, the heatmap rows and the chips.
- Oil conditions have no group today; they need a group name (for example "Aceite / {compartimento}") or an explicit bucket.

### P5 · Component for detentions, and the maintenance classification

- **Needed by:** detention markers on the heatmap rows (not drawn in this iteration) and the "Fuentes de Datos" count.
- **Today:**
    - All **7,285 detention records have an empty `component`** (7,180 have `hours`). Maintenance interventions do carry one (934 of 934).
    - `condition_model.provenance.coverage_limitations` is `["maintenance_classification"]`. The page shows the amber notice "Clasificación de mantenciones y detenciones no disponible en este corte" and "Fuentes de Datos 4/5". Detentions are evidence only and add no points.
- **Expected:** (a) a `component` or recurring-group link for each detention record where the source allows it; (b) the date from which the maintenance classification will be published, so the notice can be removed when `coverage_limitations` is empty. No dashboard change is needed for (b).

### P6 · One definition of each score, and consistency between the two models

- **Needed by:** wording in the page's explainer ("Cómo se calculan los Puntos de Riesgo y el promedio histórico") and trust in the numbers shown side by side.
- **Today, for CT-226:**

| Field | Value | Used by the page for |
| --- | --- | --- |
| `condition_model.rows[].current.points` | 9 | Puntos de Riesgo (tiles, ranking, level) |
| `condition_model.rows[].historical_points` | 5.39 | Promedio histórico (tile, ranking) |
| `condition_model.rows[].previous_average` | 5.26 | Scatter, vertical axis ("Promedio histórico anterior") |
| `beta_report.rows[].points` and sum of `score_drivers` | 7.49 | not used by the new page |

  The last row is the earlier heuristic. It is on a different scale (CF-029: 36 vs 2.56; BULL-033: 58 vs 1.27) and is still published next to the condition model.
- **Expected:** a short written definition, in the contract notes, of: Puntos de Riesgo (`current.points`), `historical_points`, `previous_average` (window and weighting of each, and which days are included), the 0–65 daily scale, and which of the two models is current. If `beta_report.rows[].points` and `score_drivers` are legacy, say so, so the dashboard can stop reading them.
- The pilot bands (Seguimiento 1–10, Alerta 11–28, Crítico 29+) are already parameters (`threshold` = 29, `alert_threshold` = 11). Keep them as parameters.

### P7 · Contract version and compatibility

- Publish the new fields under `coddi.emin.historical-dashboard.v6` (or `condition_model.version = 3` for P4), and update `manifest.json` accordingly, including the file hashes the reader already verifies.
- Changes must be **additive**: every v5 field stays as is. The dashboard detects the new fields by presence and keeps showing "En desarrollo" for a run that lacks them.
- The dashboard team will extend `_validate_beta_report` / `_validate_condition_model` in `src/data/emin_historical.py` against the schemas agreed here. Please send the final field names before publishing the first v6 run.

## Acceptance Criteria

**P1 · weekly points**
- [ ] Every unit has a `weekly` entry for every ISO week from its first dated record week to the cut week, with no gaps. This includes the 34 units whose records start before 2025-11-27.
- [ ] A week with no observed day has `null` points, not 0.
- [ ] For CT-226 and two units chosen by the pipeline team, `points.*` of three sample weeks recomputed from `daily.json` (observed days only) match within 1e-6.
- [ ] `points.alerts + points.events + points.oil` equals `points.total` on every week, or the contract states why not (Open Decision 1).

**P2 · group records**
- [ ] For every unit and group, the weeks in `group_weekly` equal `group_weeks[group]`.
- [ ] Every entry has `records >= 1`; `records = alerts + events`.
- [ ] For every unit and week, the sum over groups of `events` plus `counts.events_without_group` equals `counts.events`.

**P3 · lane magnitudes**
- [ ] `counts.events` follows a written definition of "Eventos y fallas" and is not limited to high-severity milestones unless that is the definition.
- [ ] `detention_hours` equals the sum of `hours` of the week's detention records.

**P4 · group points**
- [ ] For all 50 units, the sum of `group_points[].points` equals `current.points`.
- [ ] Every group name in `group_points` also appears as a group of P2 (or in the documented taxonomy).

**P5–P7**
- [ ] A detention record has a component or a group link, or the contract lists which sources cannot provide one.
- [ ] The contract notes define Puntos de Riesgo, `historical_points` and `previous_average`, and name the current model.
- [ ] A v6 run loads in the dashboard after the reader update; a v5 run still loads and shows "En desarrollo".

## Open Decisions and Questions

| # | Item | Needed from | Default if unanswered |
| --- | --- | --- | --- |
| 1 | Daily total is `min(alerts + events, 45) + oil`. When the cap binds, the three source means exceed the total. In this run no day exceeds the cap (maximum daily total 47), but it may later. How should the stacked bar be drawn then? | Pipeline / owner of the score math | Publish capped contributions so the three always add up to `total` |
| 2 | Which taxonomy do the chips and rows use: recurring groups (dominio / componente, 130 names) or condition groups (20 names, plus oil with none)? | Pipeline / product | Recurring groups; map each condition to one |
| 3 | Which event records count as "Eventos y fallas" in the weekly lane and the heatmap? For CT-226 the 9,534 event records are 6,216 informational, 3,187 recorded and 131 high. | Product / pipeline | High severity only, as `timeline` and the milestone table use today |
| 4 | Where do alerts and events that match no recurring group go? | Pipeline | Count them in `events_without_group`; no heatmap row |
| 5 | Oil conditions have no group. Name them "Aceite / {compartimento}" or leave them out of `group_points`? | Pipeline / maintenance | "Aceite / {compartimento}" |
| 6 | Is `beta_report.rows[].points` (7.49 for CT-226) still published on purpose? | Pipeline | Treated as legacy; the dashboard stops reading it |
| 7 | `current.movement` takes only `stable` (49) and `worsened` (1) in this cut. Are `improved` and `insufficient` expected, and is there a "Sin evaluación" unit state? (This cut has no unevaluated unit.) | Pipeline | Shown as published; unknown values get a neutral chip |
| 8 | When will `maintenance_classification` be published? | Pipeline / maintenance | Notice stays |

## Optional Considerations

- **Fleet average per group.** A per-group fleet average would allow a "Perfil por grupo" bar chart comparing the unit with the fleet (as in Predictivo). It is not part of this requirement.
- **Weekly series for the fleet.** A fleet-level weekly series would let Flota show a trend without reading every unit.
- **Dates of the sources.** `source_dates` already feeds "Fuentes de Datos". Publishing the number of records of the last week per source would let the pill say whether a source is recent but empty.

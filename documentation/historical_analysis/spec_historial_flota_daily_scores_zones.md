# Technical Requirement — Análisis Histórico de Flota: new publication, daily scores and three-zone scatter

Date: 2026-12-09 · Area: Dashboard (Asset Health, `coddi-ai/tds_alerts_dashboard`) · Producer: `coddi-ai/Analisis_Historico_Flota`

Written without access to the dashboard code. Where the spec says "if the dashboard already does X", the team confirms it in change 1.

## Related documents

| Document | Role |
| --- | --- |
| `Handoff_Asset_Health_EMIN.md` | Normative for file names, field names, selection rules and the producer's acceptance criteria. If this spec and the handoff differ on a field name, the handoff wins and the difference is reported. |
| `spec_historial_flota_redesign.md` (Technical Requirement — Análisis Histórico de Flota redesign) | Screen-level redesign of both tabs. This spec replaces its scatter (F2) and adds a data check on top of it. |
| `ui_notes_improved.md` v1.0 | Severity tokens, KPI tile, accessibility rules. Unchanged. |
| Mailing spec (next document) | The two scheduled e-mails reuse change 6 and the three-zone rule of change 4. |

## Context

- The producer now publishes `coddi.emin.historical-dashboard.v5` with `beta_report.version = 1`, in four files per run (`manifest.json`, `dashboard.json.gz`, `daily.json`, `observed.json`) behind a `latest.json` pointer per ISO week. The reference run is `20261209T0000-0300-d05a8af19038b6df7db3fbe7acc088b4a014321d4acdd08d8ca204aac2064382`: cut 8 Dec 2026, 50 units, 84 days of daily scores. The dashboard has not synced or validated it yet.
- The producer also stores one daily-scores object per operating day at `MultiTechnique Alerts/fleet_history/golden/emin/daily_scores/day=YYYY-MM-DD/scores.json` (contract `coddi.emin.daily-scores.v1`). The dashboard code must be adjusted to use it.
- The redesign of both tabs was specified while some data was missing from the package. The producer reports the missing data has since been added. This has not been verified.
- The scatter in "Posición en la Flota" shows four quadrants. It must show three zones defined by the score thresholds.
- Two scheduled e-mails will reuse the same data and the same scatter logic, so the daily reader and the zone rule must work outside the UI.

**Scope.** Presentation and data consumption only. No score, band or ranking is recalculated in the dashboard.

**Replacement rule.** The four-quadrant scatter is replaced, not kept beside the new one. Anything not listed stays unchanged.

## Order of work

1. Change 1 (verification) starts first. It is read-only and its findings decide the scope of changes 3 and 5.
2. Change 4 (scatter) can run in parallel. It depends only on fields the Flota tab already shows.
3. Changes 2, 3, 5 and 6 follow. Send the answers to Q1–Q6 of change 1 to the spec owner as soon as they exist: Q1 and Q2 can change the mailing spec.

## Required Changes

1. **Change 1 · Verify the data and the dashboard (read-only)**
    - Deliver `historico_flota_verification.md` with three parts. Do not fix anything in this change; each gap becomes a task.
    - **1.1 Data availability.** Sync the reference run (or the current one) and mark each need N1–N13 as Available, Partial or Missing. For every item give the real field path found in the package, the file it comes from, and one example value for one unit. Where the handoff does not name a field, say "not named" and what was found instead.

      | ID | Need | Expected source (to confirm, not assumed) |
      | --- | --- | --- |
      | N1 | Cut date, level counts, whether the week is complete | `beta_report.cutoff`, `counts`, `cutoff.complete` |
      | N2 | Per unit: Puntos de Riesgo, level, rank, Promedio histórico | `rows[].points`, `priority`, `rank`; historical average field not named |
      | N3 | Per unit: weekly change, principal contributor, "Puntos nuevos / 100 h" | `rows[].comparison`, `rows[].domains`; rate not named |
      | N4 | Weekly status row: units with new or worsened serious finding; critical units with adverse increase | `weekly_review_order`, `rows[].scoring_review`; not named |
      | N5 | Points per condition group per unit ("+n pts" in Qué destaca) | `units[unit].score_drivers` |
      | N6 | Weeks with signals per group and last week with signals | `units[unit].records`, `timeline`; not named |
      | N7 | Interventions: date, linked group, maintenance record id | `units[unit].records`, `timeline` |
      | N8 | Weekly average daily points by source (alertas, eventos, aceite) per ISO week | not named; candidates `daily.json`, `timeline` |
      | N9 | Alerts and events per group per week (heatmap) | `units[unit].records`, `observed.json` |
      | N10 | Detention hours and description as structured fields | not named |
      | N11 | Oil samples per compartment: date, condition, anomaly, report id | `units[unit].oil` |
      | N12 | Last record per source and source availability ("Fuentes de Datos") | `manifest.online.evidence_as_of`, `scoring_coverage` |
      | N13 | Whether the maintenance classification is present (drives the G3 notice) | `scoring_coverage`; not named |

    - **1.2 Dashboard behaviour.** Run every acceptance criterion of the redesign spec against the dashboard with the new run and mark it Pass, Fail or Not built. Criteria about quadrants or `beta_report.condition_model` are marked "Replaced" and are not tested. For each Fail say whether the cause is data (a need above is Partial or Missing) or code. Also confirm each criterion of the handoff (see Acceptance Criteria below).
    - **1.3 Questions to answer from the data.**
        - Q1. What does `points` mean in a row of `daily.json` and of a partition: the daily score (0–65) or the cumulative Puntos de Riesgo? And in `beta_report.rows[].points`?
        - Q2. Does a daily row, or a partition, carry both the Promedio histórico and the Puntos de Riesgo at that day? If not, the scatter cannot be drawn for a past day. Report what is available.
        - Q3. When is day D published, how often is its object updated (D+1 alerts), and how often does the existing sync run?
        - Q4. Does the package publish the band limits (10 and 29)? If yes, give the field.
        - Q5. Is `beta_report.quadrants` used anywhere besides the scatter?
        - Q6. Can `has_observation` and `estimated` both be `true` in one row?
    - Items found Missing or Partial are reported to the producer. They are not derived in the dashboard.

2. **Change 2 · Adopt the new publication**
    - Applies to the sync and loading of the Histórico de flota package.
    - Expected: select, validate, activate and cache as in the handoff section "Sincronización y selección del paquete":
        - Order candidate `latest.json` pointers by `published_at` as an instant, newest first.
        - Resolve the four `files` from the pointer's directory. All four must declare the same `run`. Load them to a temporary location and activate the run only after every file is validated.
        - Check `coddi.emin.historical-dashboard.v5` in the pointer, `manifest.dashboard_contract` and `dashboard.contract`. For the Beta view also require `beta_report.version = 1` and the same units in `beta_report.rows`, `beta_report.units` and `manifest.units`.
        - If the newest candidate fails, try the next complete and compatible one. If a download fails, keep the last compatible delivery active.
        - Index the cache by `run`; data, references and cache of one publication stay together.
    - UI:
        - The page header shows the cut and the validity of the delivery actually opened.
        - On fallback, a status banner under the tabs: "Mostrando la última entrega compatible (corte {fecha}). La entrega más reciente no se pudo cargar."
        - A chip "Semana parcial" next to the cut when `beta_report.cutoff.complete` is false.
        - The "Fuentes de Datos" panel (today "Últimos registros por fuente") adds run, contract, cut date and `published_at`.
        - The notice about a package without Beta report appears only when the Beta block is invalid for the selected run.
    - Log, on every failed or skipped candidate: the run, the contract read, and the missing or invalid file.

3. **Change 3 · Ranking por Jornada (daily view)**
    - Applies to the Flota tab, below "Ranking Histórico de la Flota". If the dashboard already has a daily view, adapt it to this behaviour instead of adding a second one. Placement is a default (open decision 2).
    - Expected: a card "Ranking por Jornada" with:
        - A select "Jornada" listing the days in `daily.json` of the selected run. Default: the operating day before the cut (8 Dec has 50 rows in the reference run).
        - A line "{a} observadas · {b} estimadas · {c} sin evidencia".
        - Chips per row: **Observada** when `has_observation` is true; **Estimada** when `estimated` is true, with a tooltip "Estimación basada en los días observados de la semana anterior"; **Sin evidencia** when both are false, even if `points` is 0.
        - If both flags are true (Q6), the row shows **Observada**.
        - One row per unit, sorted as published. "Equipo" links to Historial por equipo on the same run. Columns follow the fields found in change 1; do not invent columns.
        - "Sin datos para esta jornada." when the selected day has no rows.
    - The view reads the `daily.json` of the selected run. It does not mix a partition from another run into this view.

4. **Change 4 · Scatter with three zones (replaces F2 quadrants)**
    - Applies to "Posición en la Flota" (today "Jackknife de criticidad" if the redesign is not built yet). x = Puntaje del corte (Puntos de Riesgo); y = Promedio histórico anterior.
    - Replaces: the four quadrants (Estables, Mejoraron, Empeoraron, Críticos sostenidos), their tints, names and counts, the quadrant caption, and any use of `beta_report.quadrants` in this chart.
    - Expected background, painted from the origin:
        - **Green** where x ≤ 10 and y ≤ 10.
        - **Yellow** where the point is not green, x < 29 and y < 29.
        - **Red** everywhere else (x ≥ 29 or y ≥ 29).
    - Zone tints reuse the background colours of the level mapping (G5): Seguimiento, Alerta, Crítico. Dashed threshold lines at 10 and 29 on both axes.
    - Zone labels inside the chart, each with its unit count: "Seguimiento · hasta 10", "Alerta · 11 a 28", "Crítico · desde 29". The three counts add up to N.
    - Dot colour stays the unit's "Nivel actual" (G5), with the white ring. The zone is only the background. A unit with a low score and a high historical average sits in the red zone with its own level colour and is not listed as critical.
    - Caption: "El fondo marca tres zonas según el puntaje del corte (horizontal) y el promedio histórico anterior (vertical): verde hasta 10 en ambos ejes, amarilla hasta 29 y roja desde 29 en cualquiera de los dos. El color del punto es el nivel actual del equipo."
    - Keep: the four level filter buttons with counts and `aria-pressed`, the "Mostrar todos los nombres" checkbox, top-5 labels, the tooltip, and the axis maxima of F2.
    - Update `aria-label` to state the unit count per zone.
    - The thresholds 10 and 29 live in one shared place, read from the package if it publishes them (Q4) and constants otherwise. The same place feeds the level classifier and the mailing.
    - Decision 7 of the redesign spec (rename "Empeoraron") no longer applies.

5. **Change 5 · Wire the views to the published fields**
    - Applies to every view of Histórico de flota. Use the handoff table "Cómo alimentar las vistas" for the fields of each view.
    - Expected:
        - Do not use `quadrants` for any view.
        - Show `scoring_coverage` as a caption line in Resumen when present.
        - The group filter uses `rows[].groups` and never renumbers `rank`.
        - `weekly_review_order` stays separate from the historical ranking, and the review score is labelled as heuristic.
        - Resolve `milestone_ids`, `headline`, example ids, `daily_ids`, `trend_ids`, `evidence_ids` and `event_ids` as in the handoff. An id that cannot be resolved is omitted from the screen and logged with run, unit and id.
        - A `null` in the Beta report renders "No disponible", never 0.
        - Where the published methodology text differs from the approved copy in the redesign spec ("Cómo se calculan…"), report the difference; do not resolve it in code.
    - Where the redesign spec reads `beta_report.condition_model`, use the equivalent fields found in change 1 and report the mapping. If a field has no equivalent, the "Modelo de condiciones no disponible en este corte." rule applies to that section only.

6. **Change 6 · Reusable daily-scores reader**
    - Applies to the data layer (for example under `src/data/`). It must not depend on the UI framework.
    - Expected: a function that returns the rows of one operating day from `daily_scores/day=YYYY-MM-DD/scores.json`, plus `day`, `cutoff`, `run` and `evidence_as_of`. It also lists the available days.
    - It validates `coddi.emin.daily-scores.v1` and the unit set. It exposes the `run` so a caller can require a match with another package.
    - It treats `null` as missing and keeps the `has_observation` and `estimated` flags on every row.
    - Change 3 and the scheduled e-mails use it. Unit tests cover: day present, day missing, invalid contract, run mismatch, null values, both flags false.

## Functional Rules

- **No recalculation.** Points, averages, ranks, levels and aggregates come from the package. A missing field is a producer task.
- **One run per screen.** All elements of a screen come from the same run. A partition is combined with a weekly package only if the runs match; otherwise use the package's `daily.json`.
- **Daily objects can change.** A partition can be updated after publication (D+1 alerts). Do not cache one past the next sync, and show `evidence_as_of` where a daily value is shown.
- **Time.** Days are Santiago operating days. The folder and the week shown are the ISO week of the cut; the operating day may fall in the previous week.
- **Zone rule.** Compare with strict `> 10` for leaving green and `>= 29` for red, on the raw values. 10 and 29 come from the shared thresholds. A unit at (10, 10) is green, (10.1, 5) yellow, (28.9, 28.9) yellow, (29, 0) red, (0, 29) red.
- **Missing is not zero.** `null` shows "No disponible"; a row with both flags false shows "Sin evidencia".
- **Fallback never empties the page.** If the newest delivery fails, the last compatible one stays visible with its cut date.
- **Consistent counts.** Level counts in the Resumen tiles, level filter buttons and ranking group headers match. Zone counts add up to N and are not expected to match level counts.
- **Unchanged.** Score definitions, level bands, the "Grupo de eventos" filter logic, the existing alert mailing and every screen outside Histórico de flota.

## Acceptance Criteria

**Verification**

- [ ] `historico_flota_verification.md` is delivered with N1–N13, the redesign criteria and Q1–Q6.
- [ ] Every Missing or Partial item names the field expected from the producer.

**Handoff criteria (Asset Health)**

- [ ] After sync, "Histórico de flota · Beta" opens with the selected v5 run, shows the cut and loads 50 units when filters are cleared; the "sin informe Beta" notice is gone.
- [ ] The group filter reduces the table and keeps original ranks. Historial por equipo keeps the same run and shows at least one milestone, intervention or sample that can be checked against the unit's evidence.
- [ ] The daily view opens on the operating day before the cut, shows 50 rows for 8 Dec in the reference run, and tells observed, estimated and sin evidencia apart.
- [ ] If a download fails or the package is not compatible, the last compatible delivery stays active with its cut date, and the log has the run, the contract read and the missing or invalid file.

**Publication and UI**

- [ ] The newest complete, compatible delivery by `published_at` is selected, and a newer incompatible one is skipped with a log line.
- [ ] "Semana parcial" appears when `cutoff.complete` is false and not otherwise.
- [ ] The "Fuentes de Datos" panel shows run, contract, cut date and `published_at`.
- [ ] A partition updated after the first load is reflected after the next sync.
- [ ] A `null` field shows "No disponible" and never 0.

**Scatter**

- [ ] Four quadrants, their tints, names, counts and caption are gone; `quadrants` is not read by the chart.
- [ ] Points (10, 10), (10.1, 5), (28.9, 28.9), (29, 0) and (0, 29) fall in green, yellow, yellow, red and red.
- [ ] Zone counts add up to 50 for the reference run.
- [ ] A unit with low score and historical average of 29 or more is drawn in the red zone, in its own level colour, and is not counted as critical.
- [ ] Threshold lines at 10 and 29 show on both axes; filters, labels, checkbox and `aria-label` behave as specified.
- [ ] Changing the shared thresholds changes the zones, the level classifier and the lines together.

**Daily reader**

- [ ] The reader runs without the dashboard framework and its tests pass.
- [ ] The daily view and the reader return the same 50 rows for 8 Dec of the reference run.

## Open Decisions and Data Dependencies

| # | Item | Needed from | Default if unanswered |
| --- | --- | --- | --- |
| 1 | Meaning of `points` in daily rows, and whether a day carries both scatter axes (Q1, Q2) | Producer | Treat `points` as the daily score (0–65). Do not draw a scatter for a past day |
| 2 | Placement and columns of "Ranking por Jornada" | Spec owner | Below the ranking in Flota; columns from the fields found in change 1 |
| 3 | Sync cadence versus partition updates (Q3) | Producer / team | Daily reads see the partition as of the last sync |
| 4 | Where the band limits live if the package does not publish them (Q4) | Team | One shared constants module |

## Optional Considerations

Not in the mandatory scope.

- **Scatter for any day.** Needs both axes per day (decision 1).
- **Daily history strip.** A small strip per unit with the daily score over the last days.
- **Link from a daily row to that day's evidence** in Historial por equipo.

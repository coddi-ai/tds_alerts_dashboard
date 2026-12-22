# Histórico de Flota — verification of M1–M6 (read-only)

Date: 2026-12-17. Verified against the delivery that is published for ISO week 2026-W51 (the only one that carries
the new fields); the dashboard reads nothing but what is listed here.

| | |
|---|---|
| Run | `20261217T0000-0300-528586054fb103ebfcf3524750fd4aff3ac9be3607419fcbb1220ff68703782b` |
| Contract | `coddi.emin.historical-dashboard.v5` |
| Cut (`beta_report.cutoff.cutoff`) | 2026-12-16 (`complete: false`, week 2026-W51) |
| `published_at` (pointer) | 2026-12-17T21:19:57Z (18:19 Santiago) |
| `online.evidence_as_of` (manifest) | 2026-12-17T21:08:01Z |
| Units | 50 |

## 1. Field table

Paths are relative to `dashboard.json.gz → beta_report` unless stated.

| Field | State | Path | Example value |
|---|---|---|---|
| `source_freshness` | Available | `condition_model.source_freshness` (model level, not under `beta_report`) | `{basis: "last_record_not_coverage", old_after_days: 14, sources: {oil: {age_days: 16, last_record: "2026-11-30", old: true}, …}}` |
| `source_freshness.sources` | Available (an object keyed by source, not a list) | `condition_model.source_freshness.sources.<name>` | `alerts` 3 days · 2026-12-13; `events` 0 · 2026-12-16; `hourmeter` 0 · 2026-12-16; `maintenance` 1 · 2026-12-15; `oil` 16 · 2026-11-30 · `old: true` |
| `recent_cutoffs` | Available | `condition_model.rows[].recent_cutoffs` | 14 entries per unit, oldest first, `{day: "2026-12-16", points: 34, level: "critical"}`; days 2026-12-03 … 2026-12-16 for all 50 units; no null entry; the last entry equals `current` for every unit |
| `provenance_version` | Available | `condition_model.provenance_version` (model level, not inside `provenance`) | `2` |
| `provenance.run_id` | Available | `condition_model.provenance.run_id` | `20261217T140748974196Z-2` |
| `provenance.sha256` / `manifest_sha256` | Available | `condition_model.provenance.*` | `a4b8252a…34b0f7f` / `734de745…a8cdbe7` (both match the manifest) |
| `provenance.cutoff` | Available | `condition_model.provenance.cutoff` | `2026-12-16` (equals the report cut) |
| `provenance.preview` | Available | same | `false` |
| `provenance.source_columns_sha256` | Available | same | `a623a83d…4c223ae` |
| `provenance.history_basis` | Available | same | `retrospective_occurrence_date` |
| `provenance.detail_version`, `manifest_version`, `alerts_rows`, `coverage_limitations` | Available | same | `alerts_rows: 767`, `coverage_limitations: ["maintenance_classification"]` |
| `provenance.base_package_*` | Missing (optional by the spec) | — | not published in this run |
| `condition_model.scale` | Available | `condition_model.scale` | `risk_points_cumulative` |
| `condition_model.rows[].scale` | Available | `condition_model.rows[].scale` | `risk_points_cumulative` |
| `beta_report.rows[].scale` | Available | `rows[].scale` | `daily_score_mean` |
| `daily_score_scale` | Available | `daily_score_scale` | `{id: "daily_score_mean", bands: null, basis: "observed_days_only"}` |
| `bands` | Available | `condition_model.bands` | `{green_max: 10, red_min: 29}` (`alert_threshold` 11, `threshold` 29) |
| `legacy_fields` | Available | `legacy_fields` (`beta_report` level) | `{quadrants: {deprecated: true, replacement: "condition_model.quadrants", scale: "daily_score_mean"}}` |
| `historical_points_definition`, `previous_average_definition`, `quadrants_definition` | Available | `condition_model.*` | text definitions |
| `online.unconfigured` | Available | `manifest.json → online.unconfigured` | `["alert_coverage", "corrective", "downtime"]` |

### Missing — to report to the producer

1. **Run `4f70141…` (the one the spec names) does not carry the new fields.** It is published in S3 but lacks
   `source_freshness`, `recent_cutoffs`, `provenance_version`, the row `scale` and `legacy_fields`. The run that has all of
   them is the W51 one above. Please confirm that `528586…` is the run the spec meant, or republish `4f70141…`.
2. **`source_freshness.sources` is an object keyed by source name, not a list** (`sources[]` in the spec). The dashboard reads
   the object; tell us if it will become a list.
3. **`provenance_version` is at model level, not inside `provenance`.** The dashboard reads it there.
4. `provenance.base_package_*` is not published. Optional, so nothing breaks.
5. No guaranteed completion time for the daily objects: the pointer for W51 was written at 18:19 Santiago and the manifest
   says `evidence_as_of` 18:08. See section 4.

## 2. Data answers

**Which field feeds each "Promedio histórico" today?**

| Screen | Label | Field | Scale |
|---|---|---|---|
| Ranking column and "Puesto hist." | Promedio acumulado semanal / Puesto hist. | `condition_model.rows[].historical_points` and `condition_model.rows[].rank` | cumulative weekly (0–40+) |
| Unit tile (Historial por equipo) | Promedio acumulado semanal | `condition_model.rows[].historical_points` | cumulative weekly (0–40+) |
| Scatter y axis | Promedio histórico anterior | `condition_model.rows[].previous_average` | cumulative weekly |
| Weekly bars, "+n pts", "Suma de aportes", domain contributions | Promedio histórico diario | `beta_report.rows[].points`, `comparison.*` | daily (0–65) |
| Published-only ranking (no condition model) | Promedio histórico diario | `beta_report.rows[].points` | daily |

`cm.rank` equals the order by `historical_points` (verified); `beta_report.rows[].rank` equals the order by `rows[].points`. The two
orders differ, which is why the ranking header and tooltip state the scale and the tie-break uses `historical_points`.

**Highest `historical_points`:** 14.98 in W51 (21.22 in W50). Highest `previous_average` 14.89; highest `current.points` 34 (58 in
W50). None of the W51 values exceeds 40, so the 0–40+ gauge scale holds. (In W50 one `current.points` reached 58; the gauge is
for the average, which stayed below 22.)

Levels in W51: critical 8, alert 26, monitor 15, clear 1. Quadrants (`condition_model.quadrants`): healthy 42,
recent_worsening 8, critical 0.

## 3. Decisions taken where the spec left the choice to us

- Ranking column and the "Puesto hist." field: `historical_points` / `condition_model.rank`, labelled "Promedio acumulado semanal".
- Unit tile: `historical_points` on a neutral gauge, ticks 0 / 10 / 28 / 40+, caption "Promedio de los puntos acumulados semanales, con la semana del corte · escala 0–40+".
- "Fuentes de Datos" and the "Vigencia y cobertura" element use the fleet-level `source_freshness` on both tabs.
- No level chip, colour or threshold is derived from 10/29 on a daily-scale value. Ranking por Jornada already shows only the
  Observada / Estimada / Sin evidencia status chips.

## 4. Timing finding for the Thursday e-mail

The W51 run was published on Thursday 2026-12-17 at 18:19 Santiago. The Evolución mail is scheduled for Thursday 18:00 and is
gated on "the run whose cut equals the day before the send date" (Wednesday). At 18:00 that run did not exist yet, so the
Thursday mail would have logged the gate error and not been sent. W50 was published around 13:02 and 15:09 on its day, so the
publication time moves by several hours. Either the Thursday slot moves later, or the producer commits to a publication
deadline before 18:00. The Monday 08:00 availability probe (see the mail work) records this every week.

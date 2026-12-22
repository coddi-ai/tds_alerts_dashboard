# Spec 3 — Análisis histórico de flota mails (EMIN): "Problemas críticos" and "Evolución"

| | |
|---|---|
| **Mails** | Two mails for EMIN: **Problemas críticos** (Monday, 16:30) and **Evolución** (Thursday, 18:00). A read-only availability probe runs on Monday at 08:00 and sends nothing |
| **Code** | `src/mailing/fleet_history_job.py`, `fleet_history.py`, `fleet_mail.py`, `fleet_scatter_html.py`, `fleet_history_store.py`, `src/data/emin_historical.py` |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.0 |
| **Type** | **Contract and remaining work for mails that are already built.** The code implements them on the cumulative condition-model scale (commit `ecd11a1`, 2026-12-17). Whether they run in production is **NOT VERIFIED** (study 2.4); PL-1 checks it |
| **Depends on** | PL-2 change 6 (fleet mails on the stores) · PL-3 (recipients and settings in the frontend). Nothing from PL-4 |
| **Mockups** | `images/fleet_critical_desktop.png`, `images/fleet_critical_phone.png`, `images/fleet_evolution_desktop.png`, `images/fleet_evolution_phone.png` |
| **Replaces** | For these two mails, the mail parts of `spec_mailing_problemas_criticos_evolucion.md` (v1.1) and `spec_historial_flota_condition_model_answers.md` (change 6). Read together, they are merged here. Where they differ from this spec, this spec applies. Every difference is listed in change 9 |
| **Source of facts** | `codebase_mailling_study.md` section 2.4 and 2.6.3 to 2.6.4; plan section 9.3 |

---

## Context

The mails are produced from the weekly package of *Análisis histórico de flota* (`golden/emin/<ISO week>/latest.json`). They read published scores and **never recompute** Puntos de Riesgo, averages, levels or rankings.

Both documents above were written at different times, and the second replaced parts of the first (cumulative scale, no evidence column, Monday at 16:30). This spec is the **single contract**, so the team and the tests read one document.

Remaining work, because the mails exist:

1. Make the schedule and the recipients come from the config store and show in the frontend (changes 1 and 6).
2. Write the delivery record for the "Seguimiento de alertas" log, which the fleet mails do not write today (change 7, F-26).
3. Compare what is built with the images and fix the differences (change 9).
4. Optionally, probe Thursday's timing like Monday's (change 8, F-28).

---

## Required Changes

### 1. Schedule and gate

| Job | When (America/Santiago) | What it does |
|---|---|---|
| Availability probe | Monday 08:00 | Reads only. Checks whether the run with cut = Sunday is published. Records `{date, expected cut, run, cut found, published_at, available}`. Sends nothing |
| **Problemas críticos** | Monday **16:30** | Mail 1 |
| **Evolución** | Thursday 18:00 | Mail 2 |

1. The three times and the enabled flags are read from the config store, keys `fleet_probe / emin`, `fleet_critical / emin`, `fleet_evolution / emin` (PL-2, PL-3). Seed = today's values. Production only.
2. **The footer hour comes from the same setting as the schedule** (Appendix A). It is never a second constant.
3. Moving Monday back to 08:00 is the owner's decision after the probe records. It is a settings change, not a code change.
4. **Gate.** The mail is sent only if the run's cut equals the reference day E and the condition model is valid (change 2). Otherwise nothing is sent, an error is logged with the expected day, the cut found and the run, and there is no retry. A cut later than E also stops the mail.
5. One slot never sends twice: a claim per `(kind, client, date)` is created before sending (PL-2). The transport outcome follows PL-1: `unknown` is never retried.

### 2. Data rules (both mails)

1. **Reference day E** = the operating day before the send date: Sunday for the Monday mail, Wednesday for the Thursday mail.
2. **Source.** At send time, read directly (no cache) the package of the ISO week of E, and validate it: same `run` in every file, contracts, and provenance (`run_id`, `sha256`, `manifest_sha256` match the package manifest; `cutoff` matches the package cut). An invalid or missing package is a gated slot.
3. **Per unit**, from `condition_model.rows[]`: x = `current.points`, level = `current.level`, y = `previous_average`.
4. **Critical** = `current.level` is critical, which is 29 or more Puntos de Riesgo on the cumulative scale. The mail reads the level and does not reclassify. The thresholds (10 and 29) are read from `condition_model.bands` (`green_max`, `red_min`); the mail never hard-codes them, and the "29" in the texts comes from `red_min`.
5. **Without evidence.** A unit with `current.points` or `current.level` null is "Sin evidencia": not plotted, not classified, counted in the "sin evidencia" line. A unit with a level but a null y is listed in the table with "No disponible" in that column and is not plotted.
6. **Scale labels.** The y axis and the table column say "Promedio histórico anterior" (cumulative scale, previous weeks, without the cut week). Daily-scale values are never shown in these mails.
7. **Santiago time.** Send times and operating days are America/Santiago. Dates `dd-mm-aaaa`; points with a decimal comma and one decimal.

### 3. Content that both mails share

1. **Header band** `#0f172a`: label, headline and subtitle (changes 4 and 5). When the package says `cutoff.complete` is false, the chip **"Semana parcial"** sits under the subtitle. The subtitle's "Evidencia al {evidence_as_of}" comes from the package.
2. **Scatter** (title "Posición en la Flota" / "Movimiento en la flota") with three zones: green up to `green_max` (a square, both axes), yellow below `red_min`, red from `red_min` on **either** axis. Dashed boundary lines: the edges of the green square and full-length lines at `red_min`. Axis maxima follow the dashboard's rule (`spec_historial_flota_daily_scores_zones.md`, change 4). Check points: (10, 10) green · (10.1, 5) yellow · (28.9, 28.9) yellow · (29, 0) red · (0, 29) red.
3. **Text legend** under the scatter names the zones ("Zona verde (hasta 10)", "Zona amarilla (hasta 29)", "Zona roja (desde 29)") with their colour swatches, and the dots.
4. **A unit can sit in the red zone only because of its Promedio histórico anterior.** It is drawn there and is **not** listed as critical. The caption says so.
5. **Level colours and names** come from the shared level mapping (`shared/severity.py`, `shared/risk_thresholds.py`); the images show Crítico `#d62839`, Alerta `#e0a400`, Seguimiento `#2f6fb5`, Sin hallazgos `#2e7d4f`. Levels are also written as text in every chip.
6. **"Vigencia de las fuentes"**: a box with "{Fuente} al {dd-mm-aaaa}" for each source (Alertas, Mantención, Eventos, Horómetro, Aceite), taken from `source_freshness.sources[]`, with "· antigua" when `old` is true. A source with no record: "Sin registro".
7. **Button** "Ver el detalle en el dashboard" opens the dashboard root from configuration (production `https://poc.tds.coddi.ai/alerts-dashboard/`), no deep link. At least 48 px high, `#1d4ed8`.
8. **Footer** with the reason, the day and hour, and `tds@coddi.ai` as a `mailto:` link (Appendix A).
9. **Scatter rendering.** The scatter is an **HTML table grid** (`fleet_scatter_html.py`): no image, because the transport carries HTML only (F-12). It stays that way. The images draw it more smoothly; see change 9. Everything the scatter shows is also in the table, so the mail never depends on it.

Common mail rules of `Master_spec.md`, section C, also apply.

### 4. Mail 1 — Problemas críticos (Monday)

From top to bottom, as in `images/fleet_critical_*.png`:

1. **Header.** Label `PROBLEMAS CRÍTICOS · {CLIENTE}`. Headline `{n} equipos en estado crítico` (`1 equipo en estado crítico`). Subtitle `Jornada del {dd-mm-aaaa} · Evidencia al {evidence_as_of}`, where the jornada is E.
2. **Intro.** "Estos equipos tienen 29 o más Puntos de Riesgo. Le pedimos revisarlos."
3. **Estado de la flota.** Four counts with the level name and colour: Crítico · Alerta · Seguimiento · Sin hallazgos. Below, when it applies: "{n} equipos sin evidencia en esa jornada".
4. **Scatter** "Posición en la Flota" (change 3). Critical units are **red dots with their name**, at most 15 labels, the highest Puntos de Riesgo first. Every other unit is a neutral grey dot. Legend: "Crítico en la jornada" · "Otros equipos". Caption in Appendix A.
5. **Table "Equipos críticos".** All critical units, sorted by Puntos de Riesgo descending, then Promedio histórico anterior descending. Columns: Equipo · Nivel (chip) · Puntos de Riesgo · Promedio histórico anterior. No row cap.
6. **Vigencia de las fuentes**, button and footer (change 3).

**No critical unit:** the mail is still sent. Headline "Sin unidades críticas", intro "Ningún equipo alcanzó 29 Puntos de Riesgo en la jornada del {dd-mm-aaaa}.", the scatter with every dot grey, and the table replaced by "Sin unidades críticas."

### 5. Mail 2 — Evolución (Thursday)

From top to bottom, as in `images/fleet_evolution_*.png`:

1. **Header.** Label `EVOLUCIÓN · {CLIENTE}`. Headline `De {m} a {j} equipos críticos` (m critical on the baseline day, j on the reference day). Subtitle `Comparación entre las jornadas del {baseline} y del {referencia} · Evidencia al {evidence_as_of}`, then the chip "Semana parcial" when it applies.
2. **Intro.** "Así cambiaron los equipos críticos desde el correo del lunes."
3. **Resumen.** Four counts: Siguen críticos · Nuevos críticos · Dejaron de ser críticos · Otros cambios de nivel. Below: "{n} equipos sin evidencia en alguna de las dos jornadas" when it applies.
4. **Abnormal units.** A unit is abnormal if it was critical on the baseline day, is critical on the reference day, or its level changed. Each unit with evidence on both days has one change label, by this precedence:
   1. **Nuevo crítico**: not critical on the baseline day, critical on the reference day.
   2. **Dejó de ser crítico**: critical on the baseline day, not on the reference day.
   3. **Sigue crítico**: critical on both.
   4. **Subió de nivel** / **Bajó de nivel**: neither day critical, level differs (order Sin hallazgos < Seguimiento < Alerta).
5. **Scatter** "Movimiento en la flota" (change 3). Each abnormal unit is an **arrow** from its baseline position (hollow circle) to its reference position (filled dot, coloured by its level on the reference day), with its name, at most 15 labels, largest movement first. A unit that did not move is a dot only. Every other unit is a neutral grey dot. Legend: hollow circle "Jornada anterior"; filled dot "Jornada actual, con el color de su nivel" with Crítico, Alerta, Seguimiento; "Equipos sin cambio". Caption in Appendix A.
6. **Table "Equipos con cambios".** All abnormal units. Columns: Equipo · {baseline dd-mm} · {referencia dd-mm} · Cambio. The two day columns show the level chip and the Puntos de Riesgo; "Cambio" shows the label and the difference in points with a sign (a real minus "−", `0,0` with none). Order: Nuevo crítico, Sigue crítico, Dejó de ser crítico, Subió de nivel, Bajó de nivel; inside each group by Puntos de Riesgo on the reference day, descending.
7. **Vigencia de las fuentes**, button and footer.

**Baseline.**

- The Monday send record stores, per unit, `points`, `level` and `previous_average`, plus `run`, `cut`, `published_at`, `evidence_as_of` and `source_freshness`. **The Thursday baseline is that snapshot.** It is never rebuilt, because past cutoffs are reconstructed with today's data and can change.
- Thursday logs `baseline_drift`: how many units differ between the snapshot and the Thursday run's `recent_cutoffs` entry for the baseline day. It is informative and does not stop the send.
- **No Monday record:** the baseline day is the day before that Monday; points and level come from `recent_cutoffs`. With no baseline y the scatter shows reference dots only, without arrows or hollow circles, plus the line "Posición anterior no disponible". The table is complete. If the entry is missing or null, the mail is not sent and the reason is logged.
- The reference day must be later than the baseline day.

**No abnormal unit:** the mail is still sent. Headline "Sin cambios en los equipos críticos", grey dots only, and the table replaced by "Ningún equipo cambió de nivel ni está en estado crítico."

### 6. Recipients, send record and switch

1. **Recipients.** Own lists `fleet_critical / emin` and `fleet_evolution / emin` in the config store (PL-3), no longer shared with the weekly summary (F-02). **Seed = today's audience: Coddi Técnico only.** Client contacts are not added by this spec.
2. **Send record** per mail and client: date, status (`running`, `ok`, `failed`, `gated`), reference day, baseline day, run, `published_at`, `source_freshness`, `evidence_as_of`, units critical, units without evidence, Monday snapshot, `sent_at`. It moves to the state store (PL-2 change 6); the existing records, including the Monday snapshot, are imported.
3. A mail is recorded `sent` only after the transport accepted it. A failed send is logged and not retried.
4. **Per-client switch**, default off; production configuration turns both mails on for EMIN only. A client with no packages sends nothing and logs an error at each check.

### 7. Delivery record

After each successful send, write the "Seguimiento de alertas" delivery record (unit ids only, never addresses). The code of that log is not merged yet (F-26, uncommitted), so this change is **required only once it is merged**. A failure to write it is logged and never fails or repeats the mail.

### 8. Thursday timing (optional)

The Thursday 18:00 send can be gated when the Wednesday-cut run is published after 18:00 (F-28). Add a Thursday probe like Monday's so the records show how often it happens. It sends nothing. Optional (plan 9.3).

### 9. Known differences between the images and the build

Compare one mail built from production data with the images. Any other difference is a defect.

| Difference | Reason |
|---|---|
| The scatter in the images is drawn smoothly; the build draws an HTML table grid | The transport carries HTML only. The grid is the accepted technique (decision of 2026-12-09) |
| Text inside the scatter is small at 390 px | The grid shrinks to the card width; all data is in the table |
| Units, points, dates and source dates are invented | Illustrative data |
| The images show the hours 16:30 and 18:00 | They come from the settings |

---

## Functional Rules

1. No recalculation. Points, averages, levels, bands and freshness come from the package.
2. Levels and counts come only from `condition_model.rows[].current.level`. `condition_model.quadrants` is not a level and is not used for counts, filters or the scatter. `beta_report.quadrants` is obsolete and not read. Neither mail reads `daily_scores/`.
3. One definition of zone and level: the dashboard, both scatters and the level counts use the same function and thresholds.
4. Missing is not zero: `null` shows "No disponible", or "Sin evidencia" for a unit without points.
5. Past cutoffs are retrospective; the Thursday mail compares with what the Monday mail used.
6. `published_at` of the pointer is the only publication time used. Daily objects can be rewritten; their modification time is not a signal.
7. Production only. Non-production machines read the package and send nothing.
8. Everything outside the two mails stays unchanged: scores, bands, ranking, the three-zone rule, the Histórico de flota page and the other mails.

## Acceptance Criteria

**Schedule and gate**
- [ ] Probe Monday 08:00, Problemas críticos Monday 16:30, Evolución Thursday 18:00, from the config store. A test asserts the seed file.
- [ ] The footer hour changes when the setting changes.
- [ ] A mail is sent only when the run's cut equals E and the model is valid; otherwise nothing is sent and the log names the expected day, the cut found and the run. A cut later than E also stops it.
- [ ] A slot never sends twice (two workers, restart); a failed send is not retried; `unknown` is not retried.
- [ ] The probe logs `published_at` and availability, sends nothing, and runs once per slot.

**Content, both mails**
- [ ] The critical list equals the units with `current.level` critical, and the headline count equals the dashboard's critical count for the same run.
- [ ] The scatter has three zones, the boundary lines and a text legend; the five check points fall in the right zones.
- [ ] A unit in the red zone only through its Promedio histórico anterior is plotted there and not listed as critical.
- [ ] Units without evidence or with null axes are not plotted and are counted in the "sin evidencia" line; a unit with a level and a null y is listed with "No disponible".
- [ ] There is no "Evidencia" column and no "Estimada" chip. "Vigencia de las fuentes" and, when `cutoff.complete` is false, "Semana parcial" appear.
- [ ] Levels are written as text in every chip; every value with HTML characters is shown as text.
- [ ] The mail fits 390 px with no horizontal scroll; the button is at least 48 px high and opens the configured dashboard URL; the footer links `mailto:tds@coddi.ai`.

**Problemas críticos**
- [ ] The table lists every critical unit, sorted by Puntos de Riesgo then Promedio histórico anterior, and the headline count equals the number of rows.
- [ ] Critical units are red dots with names (at most 15); every other unit is grey.
- [ ] With no critical unit the mail is sent with "Sin unidades críticas", a grey scatter and no table.

**Evolución**
- [ ] Each abnormal unit has exactly one change label by the stated precedence; arrows go from the baseline to the reference position; a unit that did not move is a dot only.
- [ ] "De {m} a {j}" equals the critical counts of the two days, and the four summary counts agree with the table.
- [ ] The table order and the sign of the differences are as in change 5.6.
- [ ] Thursday uses the Monday snapshot even if `recent_cutoffs` now differs, and logs `baseline_drift`.
- [ ] With no Monday record the mail compares through `recent_cutoffs`, with no arrows and the line "Posición anterior no disponible"; with no usable entry it is not sent.
- [ ] With no abnormal unit the mail is sent with the "sin cambios" headline and a grey scatter.

**Recipients and records**
- [ ] Both mails go only to their own lists, seeded with Coddi Técnico. No address appears in a log or a send record.
- [ ] Existing send records, including the Monday snapshot, are readable after the move to the state store.
- [ ] Once the delivery log is merged, each `sent` writes a delivery record; a write failure does not fail the mail.
- [ ] Tests cover: gate (cut equal, earlier, later), baseline snapshot and fallback, drift, null level, the five zone check points, schedule seed, footer hour, the probe, change-label precedence, no-critical and no-abnormal cases, HTML escaping, and no duplicate send.

---

## Open items

| ID | Item | Needed from | Needed before | Default used here |
|---|---|---|---|---|
| O-1 | Return the Monday send to 08:00 | Requirement owner | — | Stays at 16:30 until the probe records are reviewed |
| O-2 | Whether client contacts ever receive these mails | Requirement owner | — | Coddi Técnico only |
| O-3 | Confirm what is live in production | Engineering (PL-1 note) | Change 9 | — |

## Optional considerations (not in scope)

- A cap on the table with "y {n} más en el dashboard" if many units are critical.
- A link from each unit name to *Historial por equipo*.
- A line in the mail when the alert source's last record is earlier than the reference day.
- Notify Coddi Técnico when the Monday probe finds no run, or when a mail is gated.
- A manual re-send of the last mail.

---

## Mockups

Data is illustrative: unit names, points, dates and the source dates are invented, and the hours 16:30 and 18:00 follow the settings. The 640 px images show a computer, the 390 px images a phone.

| File | Shows |
|---|---|
| `images/fleet_critical_desktop.png` | Problemas críticos, 640 px |
| `images/fleet_critical_phone.png` | The same mail at 390 px |
| `images/fleet_evolution_desktop.png` | Evolución, 640 px, with the "Semana parcial" chip |
| `images/fleet_evolution_phone.png` | The same mail at 390 px |

![Problemas críticos, 640 px](images/fleet_critical_desktop.png)

![Problemas críticos, 390 px](images/fleet_critical_phone.png)

![Evolución, 640 px](images/fleet_evolution_desktop.png)

![Evolución, 390 px](images/fleet_evolution_phone.png)

---

## Appendix A. Copy (Spanish)

| Where | Text |
|---|---|
| Subject, Problemas críticos | `{cliente} · Problemas críticos · {n} equipos en estado crítico` (1: `1 equipo en estado crítico`; none: `Sin unidades críticas`) |
| Preview, Problemas críticos | `Jornada del {dd-mm-aaaa}. Le pedimos revisar los equipos críticos.` |
| Header, Problemas críticos | Label `PROBLEMAS CRÍTICOS · {CLIENTE}` · headline `{n} equipos en estado crítico` · subtitle `Jornada del {dd-mm-aaaa} · Evidencia al {evidence_as_of}` |
| Intro, Problemas críticos | `Estos equipos tienen 29 o más Puntos de Riesgo. Le pedimos revisarlos.` · none: `Ningún equipo alcanzó 29 Puntos de Riesgo en la jornada del {dd-mm-aaaa}.` |
| Section titles | `Estado de la flota` · `Posición en la Flota` · `Equipos críticos` · Evolución: `Movimiento en la flota` · `Equipos con cambios` |
| Level counts | `Crítico` · `Alerta` · `Seguimiento` · `Sin hallazgos` |
| No-evidence line | Problemas críticos: `{n} equipos sin evidencia en esa jornada`. Evolución: `{n} equipos sin evidencia en alguna de las dos jornadas` |
| Zone legend | `Zona verde (hasta 10)` · `Zona amarilla (hasta 29)` · `Zona roja (desde 29)` |
| Dot legend | Problemas críticos: `Crítico en la jornada` · `Otros equipos`. Evolución: `Jornada anterior` · `Jornada actual, con el color de su nivel:` · `Crítico` · `Alerta` · `Seguimiento` · `Equipos sin cambio` |
| Scatter caption, Problemas críticos | `Cada punto es un equipo. El fondo marca tres zonas: verde hasta 10, amarilla hasta 29 y roja desde 29 en cualquiera de los dos ejes. Los equipos críticos están en rojo; un equipo puede estar en la zona roja por su promedio histórico sin estar crítico hoy.` |
| Scatter caption, Evolución | `Las flechas van de la posición del {baseline} a la del {referencia}. El color del punto es el nivel en la jornada actual. Un equipo puede estar en la zona roja por su promedio histórico sin estar crítico.` |
| Fallback line | `Posición anterior no disponible` |
| Axis titles | `Puntos de Riesgo (puntaje del corte)` · `Promedio histórico anterior` |
| Table columns | Problemas críticos: `Equipo` · `Nivel` · `Puntos de Riesgo` · `Promedio histórico anterior`. Evolución: `Equipo` · `{baseline dd-mm}` · `{referencia dd-mm}` · `Cambio` |
| Empty tables | `Sin unidades críticas.` · `Ningún equipo cambió de nivel ni está en estado crítico.` |
| Change labels | `Nuevo crítico` · `Sigue crítico` · `Dejó de ser crítico` · `Subió de nivel` · `Bajó de nivel` |
| Summary counts, Evolución | `Siguen críticos` · `Nuevos críticos` · `Dejaron de ser críticos` · `Otros cambios de nivel` |
| Chips and boxes | `Semana parcial` · `Vigencia de las fuentes` · `{Fuente} al {dd-mm-aaaa}` · `antigua` · `Sin registro` |
| Fallbacks | `No disponible` · `Sin evidencia` |
| Subject, Evolución | `{cliente} · Evolución de equipos críticos · de {m} a {j}` |
| Preview, Evolución | `Comparación entre las jornadas del {baseline} y del {referencia}.` |
| Header, Evolución | Label `EVOLUCIÓN · {CLIENTE}` · headline `De {m} a {j} equipos críticos` (none: `Sin cambios en los equipos críticos`) · subtitle `Comparación entre las jornadas del {baseline} y del {referencia} · Evidencia al {evidence_as_of}` |
| Intro, Evolución | `Así cambiaron los equipos críticos desde el correo del lunes.` |
| Button | `Ver el detalle en el dashboard` |
| Footer, Problemas críticos | `Recibe este correo porque el informe de problemas críticos está activado para {cliente}. Se envía los lunes a las {hh:mm} (hora de Santiago). Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai.` |
| Footer, Evolución | `Recibe este correo porque el informe de evolución está activado para {cliente}. Se envía los jueves a las {hh:mm} (hora de Santiago) y compara con la jornada del correo del lunes. Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai.` |

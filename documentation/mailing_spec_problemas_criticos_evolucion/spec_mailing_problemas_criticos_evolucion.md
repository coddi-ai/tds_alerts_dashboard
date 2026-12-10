# Technical Requirement — EMIN: weekly e-mails "Problemas críticos" (Monday) and "Evolución" (Thursday)

| | |
|---|---|
| **Area** | Fleet-history mailing (`src/mailing/`), new scheduled jobs |
| **Repository** | `coddi-ai/tds_alerts_dashboard` (branch `main`) |
| **Date / version** | 2026-12-09 · v1.1 (open decisions closed) |
| **Data** | Daily scores `coddi.emin.daily-scores.v1` (`daily_scores/day=YYYY-MM-DD/scores.json`). No alert data is read |
| **Type** | **New requirement.** Two new mails. The weekly alert summary and the high-severity mail do not change |
| **Depends on** | `spec_historial_flota_daily_scores_zones.md`: change 4 (three-zone rule and shared thresholds) and change 6 (daily-scores reader). The axes and the level of each unit follow the same logic as the dashboard (decision 1 below) |
| **Mockup** | `mockup_correo_problemas_criticos.png` and `mockup_correo_evolucion.png` (desktop and phone). The data in them is illustrative. This document is the contract; where they disagree, this document wins |

---

## Context

**Current.** The only mails sent from `src/mailing/` are the alert summary (weekly) and, once specified, the high-severity alert mail. The schedule is fixed in code and runs in production only (`src/data/partition_scheduler.py`). Each scheduled mail is sent only if its prerequisite is met, the reason is logged when it is not, and there is no retry. Recipients, sender, pre-send S3 refresh and manual send are configured for the EMIN alert summary (technical-only audience today).

**Why the change.** EMIN wants two recurring reports from the fleet-history analysis, built on the same score data as "Análisis Histórico de Flota":

1. **Problemas críticos** — Monday 08:00. Which units are in critical state, with the fleet scatter showing them in red.
2. **Evolución** — Thursday 18:00. How those units changed since the Monday mail, with the same scatter showing the movement of the abnormal units.

The pipeline now stores one daily-scores object per operating day, which makes both mails possible.

**Scope.** Presentation and scheduling only. The mails read published scores; they never recompute Puntos de Riesgo, Promedio histórico, levels or rankings.

---

## Required Changes

### 1. Schedule and gate

**Where:** mailing scheduler. Production only, like the other scheduled mails.

1. **Problemas críticos:** every **Monday at 08:00** (America/Santiago). **Evolución:** every **Thursday at 18:00** (America/Santiago). The times are fixed in code, as for the weekly summary; the test that guards the exact values is added.
2. **Reference day.** Each mail uses the **latest operating day that has a published daily-scores object** at send time, read through the daily-scores reader (spec 0, change 6).
3. **Gate.** Before building, the mail checks that the object for the operating day **before the send date** exists (Sunday for the Monday mail, Wednesday for the Thursday mail) and is readable and valid. If it does not, the mail is **not sent**, the reason is logged as an error (expected day, latest day found), and there is no retry. This is the "needed scores are published" rule; it replaces the alert-partitioner gate, which does not apply because these mails read no alerts.
4. **Thursday baseline.** The baseline day is **the reference day that the Monday mail of the same week used** (the Monday send record, change 5). If there is no Monday record (the Monday mail was not sent), the baseline is the operating day before that Monday, if published. If neither exists, the Thursday mail is not sent and the reason is logged. The Thursday mail also requires its reference day to be later than the baseline day.
5. At send time the reader must see the current S3 object (pre-send refresh as the weekly summary does, or a direct read). A partition can be updated after publication (D+1 alerts), so the baseline day is read again at Thursday send time; the mail shows the evidence date of both days (change 3).
6. Each check is recorded (job, date, `running` / `ok` / `failed`, reference day, baseline day when it applies, partition `run`). Only one worker or machine performs a given slot, across restarts and deploys, as for the other scheduled mails.
7. **Manual send** keeps the same entry point and permissions as the weekly summary's. It applies the same data rules; if they stop the send, the reason is reported to the user who triggered it.

### 2. Content that every mail uses

1. **Critical unit.** A unit is critical when its Puntos de Riesgo on the reference day are **29 or more**. The two axes (Puntos de Riesgo, Promedio histórico) and the level of every unit are obtained with the same logic the dashboard uses for its scatter, and the mail does not define its own (decision 1). The level comes from the shared classifier and thresholds (spec 0, change 4); the mail never hard-codes 10 or 29. A unit that sits in the red zone only because its Promedio histórico is 29 or more is drawn there but is **not** critical and is not listed as such.
2. **Scatter (PNG).** The same chart as "Posición en la Flota" with the **three zones** of spec 0, change 4, rendered on the server as a PNG, using the same zone function, thresholds, axis maxima rule (y: max(29, highest Promedio histórico) + 5; x: with a margin of at least 5 %) and tints, and the same dashed boundary lines (the edges of the green square at 10; full-length lines at 29 on both axes). x = Puntaje del corte (Puntos de Riesgo); y = Promedio histórico anterior. The library is the team's choice.
    - The image is embedded in the e-mail (not hosted), 1200 px wide, shown at 600 px so it stays sharp on high-density screens. Text inside it is at least 13 px at the 600 px design width, because the image shrinks on a phone.
    - The image has no zone labels. A text legend under it names the zones: "Zona verde (hasta 10)", "Zona amarilla (hasta 29)", "Zona roja (desde 29)" with their colour swatches.
    - Its `alt` text states the number of units per zone and names the critical units. Everything the image shows is also in the table.
    - Units without evidence on the reference day, or with a missing axis value (`null`), are **not plotted**. They are counted in a line "{n} equipos sin evidencia en esa jornada".
    - Rows with `estimated: true` are plotted and listed with the chip "Estimada". Rows with both flags false are "Sin evidencia".
3. **Dates.** The mail shows the reference day and the `evidence_as_of` of the daily-scores object, formatted as the dashboard formats dates (`dd-mm-aaaa`, Santiago time).
4. **Button** "Ver el detalle en el dashboard" opens `https://poc.tds.coddi.ai/alerts-dashboard/`. There is no deep link to a tab. The URL comes from configuration (reuse the weekly summary's setting if it has one) and the production value is the one above. The recipients have dashboard access (confirmed 2026-12-09).
5. **Footer:** why they receive the mail, when it is sent, and the support contact **`tds@coddi.ai`** as a `mailto:` link (Appendix A).
6. **Layout rules.** E-mail-safe HTML (table layout, inline styles, Arial/Helvetica), a centred card of at most 640 px that becomes one full-width column on a phone (390 px) with no horizontal scroll. The button is at least 48 px high, `#1d4ed8` with white text. All text has at least 4.5:1 contrast. Colour is never the only carrier: levels and changes are also written as text. Every value from the data is HTML-escaped. All text goes through the existing translation catalogs; EMIN receives Spanish.

### 3. Mail 1 — Problemas críticos (Monday 08:00)

From top to bottom:

1. **Header band** (`#0f172a`): label "Problemas críticos · {cliente}", headline "{n} equipos en estado crítico" (singular for 1), subtitle "Jornada del {dd-mm-aaaa} · Evidencia al {evidence_as_of}".
2. **Intro line:** "Estos equipos tienen 29 o más Puntos de Riesgo. Le pedimos revisarlos."
3. **Estado de la flota:** four counts in the level colours and names (Crítico, Alerta, Seguimiento, Sin hallazgos), from the shared level mapping. Below, the "sin evidencia" line when it applies.
4. **Scatter** "Posición en la Flota" with its caption. Critical units are **red dots** with the unit name (at most 15 labels, the highest Puntos de Riesgo first; the table lists all). Every other unit is a neutral grey dot.
5. **Table "Equipos críticos":** all critical units, sorted by Puntos de Riesgo descending, then Promedio histórico descending. Columns: Equipo · Nivel (chip) · Puntos de Riesgo · Promedio histórico · Evidencia (Observada / Estimada). No row cap.
6. **Button** and **footer** (change 2).

**No critical unit.** The mail is still sent. The headline is "Sin unidades críticas", the intro says "Ningún equipo alcanzó 29 Puntos de Riesgo en la jornada del {dd-mm-aaaa}.", the scatter is drawn with all dots grey, and the table is replaced by the line "Sin unidades críticas."

### 4. Mail 2 — Evolución (Thursday 18:00)

1. **Header band:** label "Evolución · {cliente}", headline "De {m} a {j} equipos críticos" (where m = critical on the baseline day, j = critical on the reference day), subtitle "Comparación entre las jornadas del {baseline} y del {referencia} · Evidencia al {evidence_as_of}".
2. **Intro line:** "Así cambiaron los equipos críticos desde el correo del lunes."
3. **Resumen:** four counts: Siguen críticos · Nuevos críticos · Dejaron de ser críticos · Otros cambios de nivel.
4. **Abnormal units.** A unit is abnormal if it was critical on the baseline day, or is critical on the reference day, or its level changed between the two days. Each unit with evidence on both days has exactly one change label, by this precedence:
    1. **Nuevo crítico** (not critical on the baseline day, critical on the reference day).
    2. **Dejó de ser crítico** (critical on the baseline day, not on the reference day).
    3. **Sigue crítico** (critical on both days).
    4. **Subió de nivel** / **Bajó de nivel** (neither day critical, level differs; ordered Sin hallazgos < Seguimiento < Alerta).
5. **Scatter** with the same three zones. Each abnormal unit is drawn as an **arrow** from its baseline position (hollow circle) to its reference position (filled dot, coloured by its level on the reference day: critical red, other levels by the level mapping), with its name (at most 15 labels, the largest movement first). A unit whose position did not change is drawn as a dot only. Every unit that is not abnormal is a neutral grey dot at its reference position. A legend explains the hollow circle (jornada anterior), the arrow and the filled dot (jornada actual).
6. **Table "Equipos con cambios":** all abnormal units. Points use a decimal comma and one decimal, and the difference has a sign (real minus "−"). Columns: Equipo · {baseline date} (level chip and Puntos de Riesgo) · {reference date} (level chip and Puntos de Riesgo) · Cambio (the label above and the difference in Puntos de Riesgo, for example "+7,5"). Sorted: Nuevo crítico, Sigue crítico, Dejó de ser crítico, Subió de nivel, Bajó de nivel; inside each group by Puntos de Riesgo on the reference day, descending.
7. A unit without evidence on either day is not in the arrows or the table and is counted in the "sin evidencia" line.
8. **Button** and **footer** (change 2).

**No abnormal unit.** The mail is still sent. The headline is "Sin cambios en los equipos críticos", the scatter shows grey dots only, and the table is replaced by "Ningún equipo cambió de nivel ni está en estado crítico."

### 5. Send record, sender and recipients

1. **Recipients and sender:** for now the mails go only to the Coddi technical team, through the same sender and the same recipient configuration as the EMIN weekly summary (technical-only audience today). There is no separate list. Client contacts are not added in this requirement.
2. **Send record** per mail and client: date, status, reference day, baseline day (Evolución), partition `run`, `evidence_as_of`, number of critical units, number of units without evidence, time sent. It must survive restarts, deploys and the S3 → EFS refresh, and be visible to every machine that can run the job (same constraint as the handled list of the high-severity mail spec).
3. A mail is recorded as sent only after the mail transport accepted it. A slot never produces two mails, even with two workers or a restart. A failed send is logged and not retried.

### 6. Per-client switch

Enabled per client through configuration. **Default: off.** Production configuration turns both mails on for EMIN only. If a mail is enabled for a client with no daily-scores objects, nothing is sent and an error is logged at each check.

### 7. Failures and logging

1. A check ends `ok` if the mail was sent and `failed` if the send failed. A check stopped by the gate sends nothing and logs the reason as an error.
2. Each check logs: client, mail, slot, reference day, baseline day, partition `run`(s), `evidence_as_of`, units critical, units without evidence, and the outcome.
3. No notification is required for a failure (as in the partition-schedule spec).

---

## Functional Rules

1. **Existing mails do not change** (schedule, content, recipients, gate).
2. **No recalculation.** Points, averages, levels and flags come from the published data, read with the same logic as the dashboard. A value the mails need and the data lack is added by the producer.
3. **One definition of zone and level.** The dashboard scatter, both mail scatters and the level counts use the same function and thresholds (spec 0, change 4).
4. **Missing is not zero.** `null` is shown as "No disponible"; a row with both flags false is "Sin evidencia" and is never plotted or classified.
5. **Santiago time.** Send times and operating days are America/Santiago.
6. **The Thursday mail compares with what the Monday mail used.** It never picks a baseline of its own while a Monday record exists.
7. **Production only.** Non-production machines send nothing. The source objects are only read.
8. Everything outside the mailing stays unchanged.

## Engineering checks (before building; write the findings in the ticket)

1. A daily-scores object exists for every calendar day, Sundays included. Publication timing is taken as fine for Monday 08:00 and Thursday 18:00 for now (decision 2); the gate logs it when the day before the send date is not there.
2. How the dashboard obtains the two scatter axes and the level of a unit, and that the same logic can be applied to the daily rows (decision 1). If it cannot, report it to the requirement owner; do not invent a different calculation.
3. The scheduler entry, recipient configuration, pre-send refresh and manual-send entry point of the weekly summary, to reuse them.
4. Where the send record can live so that it meets change 5.2.
5. That the existing mail transport supports an inline image (embedded) and how.

## Acceptance Criteria

**Schedule and gate**
- [ ] Problemas críticos is scheduled Monday 08:00 and Evolución Thursday 18:00, America/Santiago, in production only; the guard test checks the exact values.
- [ ] With the object of the operating day before the send date published, the mail is sent with that day as reference.
- [ ] With that object missing or invalid, nothing is sent, the reason is logged with the expected day and the latest day found, and there is no retry.
- [ ] Evolución uses as baseline the reference day of the Monday record; with no Monday record it uses the operating day before that Monday; with neither it is not sent.
- [ ] Evolución is not sent when its reference day is not later than the baseline day.
- [ ] A slot is recorded and never sends twice (two workers, restart); a failed send is not retried.
- [ ] Manual send works from the same entry point as the weekly summary and applies the same rules.
- [ ] A client without the switch on receives nothing; enabling another client needs configuration only.

**Content — shared**
- [ ] Critical means 29 or more Puntos de Riesgo, read from the shared thresholds; changing them changes the mails and the dashboard together.
- [ ] The scatter has three zones, the dashed boundary lines (green square at 10, full-length at 29), a text legend naming the zones, and the axis maxima of the dashboard. Points (10, 10), (10.1, 5), (28.9, 28.9), (29, 0) and (0, 29) fall in green, yellow, yellow, red and red.
- [ ] A unit in the red zone only by its Promedio histórico is plotted there and is not listed as critical.
- [ ] Units without evidence or with `null` axes are not plotted, and the "sin evidencia" line gives their count.
- [ ] Rows with `estimated: true` show the chip "Estimada".
- [ ] The image is embedded; its `alt` text states the units per zone and names the critical units; all its information is in the table.
- [ ] The mail fits 390 px without horizontal scroll; the button is at least 48 px high and opens `https://poc.tds.coddi.ai/alerts-dashboard/`, taken from configuration.
- [ ] The scatter axes and the level of each unit match what the dashboard shows for the same unit and the same data.
- [ ] Both mails go only to the recipients of the EMIN weekly summary (Coddi technical team).
- [ ] The footer shows `tds@coddi.ai` as a `mailto:` link. Values with HTML characters are shown as text. Subject, preview, header, counts, table, button and footer match Appendix A and the mockups.

**Problemas críticos**
- [ ] The table lists every critical unit, sorted by Puntos de Riesgo then Promedio histórico, and the headline count equals the number of rows.
- [ ] Critical units are red dots with names (at most 15), every other unit is grey.
- [ ] With no critical unit the mail is sent with "Sin unidades críticas", a grey scatter and no table.

**Evolución**
- [ ] The abnormal set is: critical on either day, or level changed. Each has exactly one change label by the stated precedence.
- [ ] Arrows go from the baseline to the reference position; the end dot has the reference-day level colour; a unit that did not move is a dot only.
- [ ] "De {m} a {j}" equals the critical counts of the two days, and the four summary counts agree with the table.
- [ ] The table shows both days' level and points and the points difference.
- [ ] With no abnormal unit the mail is sent with the "sin cambios" headline and a grey scatter.

**Tests**
- [ ] Tests cover: schedule values, the gate (published, missing, invalid), the baseline rules, the critical rule at 28.9 / 29, the zone boundary points, the change-label precedence, no critical unit, no abnormal unit, units without evidence, both flags, HTML escaping, the per-client switch and no duplicate send.

## Decisions (closed 2026-12-09)

No open items.

| # | Item | Decision |
|---|---|---|
| 1 | Where the scatter axes (Puntos de Riesgo, Promedio histórico) and the level of each unit come from | Use the same logic as the dashboard. The team applies the dashboard's logic to the daily data; the mails define nothing of their own |
| 2 | Publication timing of the operating day before the send date | Timestamps are assumed to be fine for now. The gate in change 1 stays as written and logs the reason if the day is missing |
| 3 | Recipients | For now, only the Coddi technical team, through the EMIN weekly summary's recipient configuration. Widening it later is configuration |
| 4 | Link of the button | `https://poc.tds.coddi.ai/alerts-dashboard/`, no deep link to a tab |
| 5 | Comparability of daily objects from different runs | Assume they are comparable; both runs are logged (change 7) |

## Optional considerations (not mandatory scope)

- A cap on the table with "y {n} más en el dashboard" if many units are critical.
- A column "Principal aporte" per unit (needs a field not in the daily objects).
- A link on each unit name to Historial por equipo.
- Notifying the technical contacts when a mail is not sent.
- A manual re-send of the last mail.

---

## Appendix A. Copy (Spanish)

| Where | Text |
|---|---|
| Subject, Problemas críticos | `{cliente} · Problemas críticos · {n} equipos en estado crítico` (1: `1 equipo en estado crítico`; none: `Sin unidades críticas`) |
| Preview, Problemas críticos | `Jornada del {dd-mm-aaaa}. Le pedimos revisar los equipos críticos.` |
| Header, Problemas críticos | Label `Problemas críticos · {cliente}` · headline `{n} equipos en estado crítico` · subtitle `Jornada del {dd-mm-aaaa} · Evidencia al {evidence_as_of}` |
| Intro | `Estos equipos tienen 29 o más Puntos de Riesgo. Le pedimos revisarlos.` · none: `Ningún equipo alcanzó 29 Puntos de Riesgo en la jornada del {dd-mm-aaaa}.` |
| Section titles | `Estado de la flota` · `Posición en la Flota` · `Equipos críticos` |
| Level counts | Crítico · Alerta · Seguimiento · Sin hallazgos (the count and the level name) |
| No evidence line | Problemas críticos: `{n} equipos sin evidencia en esa jornada`. Evolución: `{n} equipos sin evidencia en alguna de las dos jornadas` |
| Zone legend | `Zona verde (hasta 10)` · `Zona amarilla (hasta 29)` · `Zona roja (desde 29)` |
| Dot legend | Problemas críticos: `Crítico en la jornada` · `Otros equipos`. Evolución: `Jornada anterior` · `Jornada actual, con el color de su nivel:` · Crítico · Alerta · Seguimiento · `Equipos sin cambio` |
| Scatter caption, Evolución | `Las flechas van de la posición del {baseline} a la del {referencia}. El color del punto es el nivel en la jornada actual. Un equipo puede estar en la zona roja por su promedio histórico sin estar crítico.` |
| Scatter caption | `Cada punto es un equipo. El fondo marca tres zonas: verde hasta 10, amarilla hasta 29 y roja desde 29 en cualquiera de los dos ejes. Los equipos críticos están en rojo; un equipo puede estar en la zona roja por su promedio histórico sin estar crítico hoy.` |
| Table columns | Equipo · Nivel · Puntos de Riesgo · Promedio histórico · Evidencia |
| Evidence chips | Observada · Estimada |
| Empty table | `Sin unidades críticas.` |
| Subject, Evolución | `{cliente} · Evolución de equipos críticos · de {m} a {j}` |
| Preview, Evolución | `Comparación entre las jornadas del {baseline} y del {referencia}.` |
| Header, Evolución | Label `Evolución · {cliente}` · headline `De {m} a {j} equipos críticos` (none: `Sin cambios en los equipos críticos`) · subtitle `Comparación entre las jornadas del {baseline} y del {referencia} · Evidencia al {evidence_as_of}` |
| Intro, Evolución | `Así cambiaron los equipos críticos desde el correo del lunes.` |
| Summary counts | Siguen críticos · Nuevos críticos · Dejaron de ser críticos · Otros cambios de nivel |
| Section titles, Evolución | `Movimiento en la flota` · `Equipos con cambios` |
| Change labels | Nuevo crítico · Sigue crítico · Dejó de ser crítico · Subió de nivel · Bajó de nivel |
| Table columns, Evolución | Equipo · {baseline dd-mm} · {referencia dd-mm} · Cambio |
| Empty table, Evolución | `Ningún equipo cambió de nivel ni está en estado crítico.` |
| Fallback | `No disponible` |
| Button | `Ver el detalle en el dashboard` |
| Footer, Problemas críticos | `Recibe este correo porque el informe de problemas críticos está activado para {cliente}. Se envía los lunes a las 08:00 (hora de Santiago). Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai.` |
| Footer, Evolución | `Recibe este correo porque el informe de evolución está activado para {cliente}. Se envía los jueves a las 18:00 (hora de Santiago) y compara con la jornada del correo del lunes. Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai.` |

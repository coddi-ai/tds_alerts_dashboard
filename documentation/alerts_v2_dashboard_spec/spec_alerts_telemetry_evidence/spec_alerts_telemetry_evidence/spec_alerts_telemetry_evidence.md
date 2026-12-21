# Technical Requirement — Alerts: Telemetry Evidence (Short-term, Long-term and Daily Criticality)

| | |
|---|---|
| **Page** | Monitoreo > Alertas > *Vista Detallada*, section "Evidencia de telemetría" (`create_telemetry_evidence_section`) |
| **Version / date** | v1.0 · 2026-12-07 |
| **Type** | **New requirement.** It describes the whole section as it must work. It is not an update of an earlier text: implement this document, not the sections it replaces. |
| **Replaces** | `spec_2_alerts_v2_rewiring.md`, change **8.1** (content of the first sub-tab) and change **8.2** (the second sub-tab), and `dashboard_changes_addemdum.md` (Addendum 2) **§2** (minute-data source and rename) and **§3** (weekly two-colour chart) |
| **Still valid** | Everything else in spec 2, Addendum 1, `missing_items_pipeline.md`, and Addendum 2 **§1** (treemap frames) and **§4** (oil limits lookup and message). Sub-tab names stay "Tendencia" and "Análisis de criticidad" (Addendum 2). |
| **Related** | `spec_telemetry_evidence_v3.md` (Monitoreo > Telemetría). Same data source and the same chart conventions (changes 2, 3.6 and 6.8 here). |
| **Mockup** | `images/a3_*.png` (index at the end). This document is the contract; where they disagree, this document wins. |

**Timing:** like Addendum 2, this work uses the data available now while the pipeline team prepares the updated data. The page is not released to users until spec 3.

---

## Context

### What exists today

"Evidencia de telemetría" has two sub-tabs. "Tendencia" shows a window of minutes around the alert: the trigger signal with up to three limit lines that **change from minute to minute with the operating state**, plus supporting signals. "Análisis de criticidad" shows 12 weekly bars of % time out of limit and weekly pre-alerts. Nothing draws for any alert in the team's build, because the minute series was pointed at a folder the dashboard does not mirror (Addendum 2 §2).

### What is wrong

| # | Problem |
|---|---|
| P1 | The short-term chart is unreadable. Limits step up and down with the state of each minute, so several limit levels fight for the same space, readings from every state are mixed in one line, and gaps in the data are not visible. |
| P2 | There is no long-term view. The reader cannot see how the signal drifted over the weeks before the alert, which is what tells a real degradation from a one-off spike. |
| P3 | "Análisis de criticidad" is weekly. A week hides which days were bad and when the problem began. |

### What this requirement does

1. The **"Tendencia"** sub-tab gets two views for signal-based alerts: **"Momento de la alerta"** (short term, redesigned for readability) and **"Largo plazo"** (new: 30 days by default, rolling median, one limit).
2. **"Análisis de criticidad"** moves from weeks to **days**.
3. Every minute-level reading comes from **`Telemetry_Wide_With_States`**, always, on both views and on both clients. (Final decision of 2026-12-07; the Telemetría page uses the same source.)

---

## Required Changes

### 1. Structure and navigation

**Where:** "Evidencia de telemetría". Mockups `a3_01` to `a3_08`.

1. Sub-tabs stay **"Tendencia"** (default) and **"Análisis de criticidad"**, built like the oil section's. A view without data keeps its tab and says why. Selecting another alert returns to the defaults below.
2. **Inside "Tendencia", for signal-based alerts (cases A and C)**, a segmented control directly under the sub-tab bar with two options: **"Momento de la alerta"** (default) and **"Largo plazo"**. Selected: fill `#1d4ed8`, white text, weight 600. Unselected: white, text `#334155`, 1 px `#cbd5e1` border. `role="tablist"`, each option `role="tab"` with `aria-selected`, Left/Right arrow keys move between them, minimum height 36 px.
3. **Event-based alerts (case B)** have no signal, so they have no control and no long-term view. "Tendencia" shows the event timeline (change 5).
4. **"Ventana"** is one control shared by "Largo plazo" and "Análisis de criticidad": a segmented control **"14 Días" / "30 Días" / "60 Días" / "90 Días"**, default **30 Días**. Changing it in one view changes it in the other, and it never reloads data that the loaded range already covers. It does not apply to "Momento de la alerta".
5. **The window always ends on the alert's date** (the sampling day for oil alerts) and shows nothing after it. Dates are in America/Santiago, as in spec 2.

### 2. Data source of the minute readings (applies to changes 3, 4 and 6)

**Replaces** the V2 `signals_minute` path (spec 2) and the "reviewed in spec 3" note (Addendum 2 §2.3). The minute readings come from these files **at all times**:

`telemetry/silver/{client}/Telemetry_Wide_With_States/Week{WW}Year{YYYY}.parquet`

1. **Keys and content.** `Unit` (the alert's `unit_id`) and `Fecha`. One row per unit per minute, all signals as columns, state columns `Estado` and `EstadoMaquina`, and `GPSLat`, `GPSLon`, `GPSElevation`.
2. **Files.** The weeks the view needs; a range that crosses a week boundary reads both files and is drawn without a break. Week numbering looks ISO (**confirm** with the minimum and maximum `Fecha` of a file).
3. **Time.** `Fecha` is UTC in Capstone (time zone stored) and stored without a time zone in CDA (**confirm** it is UTC). Compute windows in UTC and show America/Santiago.
4. **Columns and signals.** The trigger and supporting signals are matched to columns by name (CDA `EngSpd`, `RtExhTemp`…; Capstone `ecu_temp_c`, `egt_01_c`…, the same ids as V2). A signal that is not a column: "Señal no disponible en los datos de minuto".
5. **Read only what is needed:** the unit, the range, and the columns `Fecha`, state columns and the signals drawn. Weekly Capstone files are about 405,000 rows by 68 columns, so a whole week is never loaded to draw one signal.
6. **The dashboard must mirror these files.** The mirror skips V2 `signals_minute` (`EXCLUDED_KEYS` in `src/data/s3_downloader.py`); confirm the `Telemetry_Wide_With_States` path is not excluded and that the files of the 90-day range are available on the machine where the dashboard runs.
7. **10-minute series (for "Largo plazo").** Derived in the dashboard from the minute rows: one value per 10-minute UTC bucket, the **median of the valid readings of the fixed state** (change 3.3) in that bucket. A bucket without such readings is empty. No ETL output is needed. A median hides a spike shorter than a bucket; the exact time out of limit is carried by "Análisis de criticidad".
8. **Aggregates do not come from these files.** Percentages, counts, "Datos recibidos", no-data days and pre-alerts come from `signal_daily` rows with `operating_state = ALL`, and the limits from the trigger pre-alert's `limits_version` (spec 2). The dashboard never recomputes them from the weekly files.
9. **Coverage today.** CDA files end on 2026-07-18, Capstone files on 2026-11-30, and EMIN has none. For a view with no minute data at all: "Sin datos de minuto para este período". A range partly outside coverage draws the covered part; the rest is a no-data band (3.4 and 6.8). EMIN keeps its event timeline. This is old data, not a missing item (Addendum 1).

### 3. "Momento de la alerta" — signal trigger (case A: `TELEMETRY_SIGNAL_WINDOW`)

**Replaces** spec 2, change 8.1 A. Mockup `a3_01`. The rule "limits follow the operating state of each minute" is **removed**: limits are flat.

**3.1 Window and resolution.** Minute readings of the trigger signal from 90 minutes before to 10 minutes after `first_observed_at`, or the whole evidence period if longer (day rules: the whole day). X labels at round times (every 20 minutes for the default window, every 3 hours for a whole day) in America/Santiago.

**3.2 Header of the card.** Title "Momento de la alerta · 90 min antes y 10 min después", subtitle "Lecturas por minuto de la señal gatillo en estado {estado}, frente a los límites de la flota para ese estado", a read-only neutral chip "Estado de los límites: {estado}", and the one-line explanation of what fired (from the pre-alert's `score` and `threshold`, as in spec 2), for example "Disparo: 54% de la última hora sobre el límite condenatorio (umbral 40%). Peak: 622 °C."

**3.3 Fixed state.** The state that supplies the limits and the dark line is the first of **Operación**, **Potencia** that has readings and limits (same ordered configuration `OPERATING_STATE_PRIORITY` as `spec_telemetry_evidence_v3.md` R4; the published state values that map to each name are **OPEN** O2). There is no state selector.

**3.4 Plot, back to front**
1. **Limit zones**, flat across the whole window, for the levels published for the fixed state in the `limits_version` of the trigger pre-alert, on the failing side from `direction` (above for ABOVE, below for BELOW, both for BOTH). Two tints only: the Marginal band `#f9edcc`; the Condenatorio and Crítico bands `#f8d8db`. Limit lines 1.25 px: Marginal `#e0a400`, Condenatorio and Crítico `#d62839`. Labels in the right margin keep the three published names and values ("Marginal ≥ 560", "Condenatorio ≥ 590", "Crítico ≥ 625"), nudged at least 16 px apart.
2. **Periods without data:** every run of minutes without a valid reading is one solid grey band (`#e2e8f0` at 90 %, 1 px `#cbd5e1` side lines) across the plot **and** the state strip. Label by band width: 56 px or more, "Sin datos" and "{n} min"; 12 to 55 px, rotated "Sin datos · {n} min" ("Sin datos" if the plot is under 120 px high); under 12 px, no label (the tooltip names it). Never hatch. The line is not drawn across a gap.
3. **Readings of the fixed state:** one line, 1.7 px `#1e3a8a`.
4. **Readings of other states:** the same series in a faded line, 1.2 px `#94a3b8`. They carry no limits and are never coloured by zone.
5. **Readings beyond a limit (fixed state only):** dot of radius 2.6 px. Beyond the lowest level and below the upper ones: `#e0a400` with a 0.8 px `#b88600` outline. Beyond Condenatorio or Crítico: `#d62839` with a 0.7 px white outline.
6. **Peak label** "Peak {valor} {unidad}" at the highest reading of the fixed state.
7. **Alert marker:** dashed line (`#0f172a`, 1.4 px, 4/3) at `first_observed_at`, crossing the plot and the strip, and a pill "Alerta · HH:MM" above the plot (right-aligned to the line when it is near the right edge).

**3.5 State strip** (14 px, under the plot, label "Estado" in the left margin): fixed state `#bfdbfe` with `#1e3a8a` text; other states white with a 0.8 px `#94a3b8` outline and the text "Otros estados". A segment shows its text only when it is at least 58 px wide. Gaps stay grey (3.4.2).

**3.6 Axes.** Y axis with the unit (`uom`) above it and 4 to 6 round ticks. The range follows the rule of `spec_telemetry_evidence_v3.md` R7.2 (0.5th to 99.5th percentile of the visible fixed-state readings, extended to include the Marginal and Condenatorio limits, about 8 % padding, a far Crítico limit clipped and labelled "↑"). Readings outside the range are clipped at the edge.

**3.7 Legend and "Cómo leer".** Legend: "Lectura en estado {estado}", "Lectura en otro estado (sin límites)", "Lectura sobre el límite marginal", "Lectura sobre el límite condenatorio o crítico", "Zona Alerta", "Zona Crítico", "Momento de la alerta", "Período sin datos". Caption (Spanish text in Appendix A).

**3.8 Unresolved limits or state.** If the fixed state or its limits cannot be resolved, draw the readings without zones, without the strip, and say "Límites no disponibles" naming what failed (for example the state names that did not match). Do not guess a state (Addendum 2 §2.3). If the signal has no readings in the window: "Sin datos de minuto para este período".

**3.9 Supporting signals, context indicators and GPS.** Supporting signals (`SUPPORT` evidence and other subjects) stay under "Mostrar señales adicionales" as in spec 2, **inside this view**. Each is a small chart (three per row, at least 400 px wide) with the same x range, the same faded other-state readings, the same no-data bands and the alert marker (no pill). They have no limit zones and no strip. Context indicators (N/A when absent) and the GPS map stay as in spec 2, from the same weekly files.

### 4. "Momento de la alerta" — oil trigger (case C)

**Replaces** spec 2, change 8.1 C. Mockup `a3_04`.

1. **The day.** The sampling day. If telemetry corroborated, the day of the latest `CORROBORATION` evidence, and the card says so. Otherwise: "Sin pre-alertas de telemetría en la ventana". The whole day is drawn; there is no alert time, so there is **no alert marker and no pill**.
2. **Charts.** One chart per signal of the component, stacked at full width, each built as in change 3 (flat limit zones of the fixed state, faded other states, state strip, no-data bands, round-hour labels), title above each chart. Signals that corroborate come first, marked "· corrobora la anomalía"; the others are behind "Mostrar señales adicionales".
3. **Limits.** Only the levels that exist for that signal and state. A single published Condenatorio level draws one red zone labelled "Condenatorio ≥ {valor}".
4. Client without signals: the event timeline (change 5).

### 5. "Tendencia" — event trigger (case B: `TELEMETRY_EVENT`)

Unchanged from spec 2, change 8.1 B. Mockup `a3_07`. Timeline of the 24 hours before the alert with the trigger events marked (CDA and Capstone: events of the unit and component; EMIN: all events of the unit), `INFO` hidden, severities Baja, Media and Alta, no operating-state row. No segmented control and no "Largo plazo".

### 6. "Largo plazo" (cases A and C)

**New.** Mockups `a3_02` (telemetry trigger) and `a3_05` (oil trigger). Answers: *how did the signal behave in the weeks before the alert?*

**6.1 Card.** Title "Largo plazo · últimos {n} días hasta la fecha de la alerta" ("hasta el día de la muestra" for oil), subtitle "Lecturas cada 10 minutos de la señal gatillo en estado {estado} y su mediana móvil, frente al límite marginal de la flota".

**6.2 Controls (one row).** "Ventana" (change 1.4), **"Suavizado"** ("6 h" default, "12 h"), checkbox **"Mostrar lecturas individuales"** (on by default), and on the right the **"Datos recibidos"** badge (6.8). There is **no operating-state control**.

**6.3 Plot, back to front**
1. **One limit zone:** the **lowest published level** of the fixed state (normally Marginal; with only two levels on live data, the lower one): band `#f9edcc`, line 1.25 px `#e0a400`, label "Marginal ≥ {valor}" in the right margin. Condenatorio and Crítico are **not** drawn in this view (they are in "Momento de la alerta").
2. **No-data bands** for periods without data (6.8).
3. **Individual readings:** the 10-minute values of the fixed state, one dot each, `#2563eb` at 32 % opacity, drawn as one trace (WebGL scatter) rather than one shape per point. Clipped at the plot edge when outside the y range.
4. **Rolling median** of the 10-minute values: window 6 h or 12 h, evaluated at every full hour that has data (median of the values in (hour − window, hour]; skipped when that interval has less than one hour of data), joined while consecutive points are at most 12 h apart, cut where the gap is larger. 2.4 px `#1e3a8a` over a 4.6 px white halo at 85 %. Computed in the dashboard from the 10-minute series (change 2.7); it is a visual smoothing, not the rule's evidence.
5. **Alert marker:** dashed line at the alert time (the end of the window for a sampling day) and the pill "Alerta · {dd-mm}" ("Muestra · {dd-mm}" for oil).

**6.4 Axes.** Y as in change 3.6, with the single limit. X continuous over the window; label (dd-mm) every 7 days (every 2 days with 14 días), and the last day in bold.

**6.5 Oil trigger (`a3_05`).** One chart per component signal, stacked at full width and built as above, each with its own "Datos recibidos {x} %" at the right of its title. The same signals and the same "Mostrar señales adicionales" as "Momento de la alerta" (corroborating first). **Each signal's series is loaded when it is shown**, never all at once.

**6.6 Legend and caption.** "Lectura cada 10 minutos", "Mediana móvil de {6|12} horas", "Zona Alerta (límite marginal)", "Momento de la alerta", "Período sin datos". Caption in Appendix A.

**6.7 Empty and degraded states.** Without limits: draw readings and median without the zone and say "Límites no disponibles". Without readings in the whole window: "Sin datos de minuto para este período", controls visible.

**6.8 Periods without data and "Datos recibidos" (shared by "Largo plazo", "Análisis de criticidad" and the daily pre-alert chart).**
- **Definitions.** A *no-data day* has no valid minute in `signal_daily` `ALL` (`n_valid` = 0 or no row), or no row at all in the minute files. A *period* is a run of consecutive no-data days inside the window.
- **Band.** Each period is one solid grey band (`#e2e8f0` at 90 %, 1 px `#cbd5e1` side lines) over the full height of the plot. Never hatched, never an empty or zero-height bar.
- **Label** by band width at the chart's width: 120 px or more, "Sin datos" and "{dd-mm} → {dd-mm} · {n} días"; 56 to 119 px, "Sin datos" and "{n} días"; 12 to 55 px, rotated "Sin datos · {n} días" ("Sin datos" for one day); under 12 px, no label (the tooltip names the period).
- **Badge "Datos recibidos"** (label 12 px, weight 600, uppercase, muted; value 24 px, weight 700; caption 12 px `#334155`; no severity colour): "{x} %" and "{n} período(s) sin datos · el más largo {m} día(s)", or "sin períodos sin datos". `x` = Σ valid minutes ÷ (1440 × days in the window), all states, total over total, from `ALL`. It follows "Ventana".
- **Tooltip** of any day: "Datos recibidos {z} %"; for a no-data day, "Sin datos".

### 7. "Análisis de criticidad" — clients with signals

**Replaces** spec 2, change 8.2 (weekly) and Addendum 2 §3.2. Mockups `a3_03` (telemetry trigger) and `a3_06` (oil trigger). Answers: *how long, and how often, was the signal out of limit, day by day?*

**7.1 Scope.** As before: the trigger signal; or all evaluated signals of the component when there is no single trigger signal (oil trigger).

**7.2 Card.** Title "Análisis de criticidad · por día", subtitle "Porcentaje del tiempo con datos fuera del límite, por día, en todos los estados, últimos {n} días hasta la fecha de la alerta · señal gatillo" ("… hasta el día de la muestra · señales del componente" for oil). Controls: "Ventana" and the "Datos recibidos" badge (telemetry trigger).

**7.3 Headline** (above the chart, left aligned): **"Últimos 7 días"** and **"28 días previos"**, each "{x,y} %" (28 px, weight 700) with "del tiempo fuera del límite" below, and a neutral grey chip "Sube ↑", "Baja ↓" or "Sin cambio" (comparison at one decimal; the ETL defines no threshold). Replaces the "4 weeks vs 8 weeks" headline. It uses `signal_daily` rows with `operating_state = ALL`, **total over total** (minutes out of limit ÷ valid minutes), over the 7 days ending on the alert's date and the 28 days before them, **independent of the window**. No valid minutes in the last 7 days: "—" and no chip. None in the previous 28: only the last-7-days figure, no chip.

**7.4 Chart.** One stacked bar per day over the window.
- Two colours only: **Alerta** (yellow `#e0a400`, with a 0.8 px `#b88600` outline) at the bottom, **Crítico** (red `#d62839`) on top, 0.8 px white separator. Alerta is the time beyond the Marginal limit and not beyond Condenatorio; Crítico is the time beyond Condenatorio (Condenatorio and Crítico merged). A minute is never counted in both. **Check first** whether `n_marginal` is cumulative (Addendum 2 §3.3) and subtract if it is; write the finding in the ticket.
- The last 7 days use the full colours; earlier days use a lighter shade (55 % towards white) of the same two colours. Legend note "Colores claros: días anteriores a los últimos 7".
- Bar width about 64 % of the day slot; a segment above 0 is at least 2 px high; a zero segment is not drawn.
- Y axis titled "% del tiempo evaluado", from 0, top = the smallest of 10, 15, 20, 25, 30, 40, 50, 60, 80, 100 that is at least 1.08 × the largest daily total (**never below 10 %**, replacing "at least 8 %"), 4 to 6 round ticks "{n} %".
- Periods without data: grey bands over the full height, labelled as in 6.8. A day with no valid minute in `ALL` is never a zero bar.
- Alert marker at the alert's day column and the pill "Alerta · {dd-mm}".
- Right-margin legend, worst first: "Crítico ≥ {limit}" with "Condenatorio o Crítico" below; "Alerta ≥ {limit}" with "Marginal"; and "Barra = Alerta + Crítico". With a scope of several signals (oil trigger) the limit values are omitted ("Crítico", "Alerta").
- X labels every 7 days (every 2 with 14 días), last day in bold.
- Tooltip per bar: date, "Alerta (Marginal) {x} %", "Crítico (Condenatorio o Crítico) {y} %", total, "Datos recibidos {z} %" (or "Sin datos").

**7.5 "Pre-alertas por día · componente".** Under the chart, daily bars of the telemetry pre-alerts of the component, aligned with the day columns of the chart above. The last 7 days `#34495e`, earlier days `#8796a8`; same no-data bands and alert marker; scale 0 to at least 4. For an oil trigger without telemetry pre-alerts: "Sin pre-alertas de telemetría en la ventana".

### 8. "Análisis de criticidad" — event-based alerts (EMIN, and CDA/Capstone event triggers)

**Replaces** the weekly chart of spec 2, change 8.2. Mockup `a3_08`.
- **Chart:** events per day, stacked by severity (Baja `#c3ccd6` at the bottom, Media `#8796a8`, Alta `#34495e` on top; `INFO` is not counted). Y axis "Eventos por día", from 0 to the smallest round value at or above 1.08 × the largest daily total. Right-margin legend "Severidad alta", "Severidad media", "Severidad baja" and "Barra = Baja + Media + Alta". Alert marker and pill as in 7.4.
- **Headline:** "Últimos 7 días" and "28 días previos", each the **share of events with severity Media or Alta** ("de los eventos, severidad media o alta"), total over total, neutral chip as in 7.3. Replaces "4 weeks vs 8 weeks".
- Controls: "Ventana" only. No "Datos recibidos" badge, no pre-alert chart, no grey bands (events have no per-day completeness measure; a day without events shows no bar, **OPEN** O6).

### 9. Removed or replaced elements

| # | Removed or replaced | Replaced by |
|---|---|---|
| 1 | Limits that follow the state of each minute (spec 2, 8.1 A) | Flat limits for the fixed state (change 3.4) |
| 2 | Readings of all states drawn as one coloured series | Fixed-state line, faded other states, state strip (3.4, 3.5) |
| 3 | The V2 `signals_minute` path and any reference to it | `Telemetry_Wide_With_States` (change 2) |
| 4 | One flat "Ventana de la alerta" chart as the whole of "Tendencia" | The segmented control with "Momento de la alerta" and "Largo plazo" (change 1) |
| 5 | The 12-week weekly bars and the weekly pre-alert chart | Daily bars with "Ventana" 14/30/60/90 and daily pre-alerts (change 7) |
| 6 | Headline "últimas 4 semanas vs 8 anteriores" | "Últimos 7 días vs 28 días previos" (7.3, 8) |
| 7 | % axis "from 0 to at least 8 %" | From 0 to at least 10 % (7.4) |

---

## Functional Rules

1. **One source for readings:** `Telemetry_Wide_With_States` for every minute-level or 10-minute reading, on both clients and both views. `signal_daily` `ALL` for every percentage, count, no-data day, "Datos recibidos" and pre-alert. Never mix: percentages are not recomputed from readings.
2. **Limits are flat** and belong to the fixed state; they are never drawn from `ALL`, and never stepped along the chart. Limits come from the `limits_version` of the trigger pre-alert, never the active one.
3. **Two-level colours everywhere in this section:** Alerta (Marginal) yellow and Crítico (Condenatorio or Crítico) red. The three limit names and values stay in labels. Yellow never carries text.
4. **Missing is never zero and never normal.** A period without data is a grey band with a label; a percentage without data is "—"; a day without valid minutes is not a bar of height 0.
5. **Percentages are total over total** (sum of minutes ÷ sum of valid minutes), never an average of daily percentages.
6. **No state selector** anywhere in this section. The fixed state is read-only text.
7. **Window:** one "Ventana" shared by "Largo plazo" and "Análisis de criticidad", default 30 días, ending on the alert's date. "Momento de la alerta" is unaffected.
8. **Lazy loading:** minute data is read only for the signal(s) on screen, for the files and rows of the range. Switching "Ventana" or "Suavizado" does not re-read files that cover the range.
9. **Colour is never the only signal:** zones are labelled with name and value; no-data bands carry text; the state strip carries text.
10. Every chart has a text alternative (`role="img"` with a generated label) and the controls are real buttons with a visible focus outline.
11. Spanish labels as written here; strings through the dashboard's i18n mechanism where it exists.
12. Everything outside the telemetry evidence section stays unchanged: header, filters, "Análisis inteligente", the oil section (and its "Tendencia" / "Último ensayo" sub-tabs), context of Addendum 1, treemap of Addendum 2 §1 and oil limits of Addendum 2 §4.

---

## Acceptance Criteria

**Structure**
- [ ] "Tendencia" and "Análisis de criticidad" are the two sub-tabs on every alert type; "Tendencia" is the default.
- [ ] Signal-based alerts show the control "Momento de la alerta" | "Largo plazo" inside "Tendencia", defaulting to "Momento de la alerta"; event-based alerts show no control.
- [ ] "Ventana" offers 14 / 30 / 60 / 90 Días, default 30, is shared by "Largo plazo" and "Análisis de criticidad", and switching it does not re-read files already loaded.
- [ ] Selecting another alert resets the sub-tab, the view, "Ventana" and "Suavizado" to their defaults.

**Data source**
- [ ] For a CDA and a Capstone alert inside file coverage, both views draw from `Telemetry_Wide_With_States`; no code path reads V2 `signals_minute`.
- [ ] A range that crosses a week boundary is drawn without a gap; times are shown in America/Santiago.
- [ ] A 90-day range for Capstone reads only the needed columns and rows of the unit (no whole-week loads).
- [ ] An alert outside coverage, and EMIN alerts, show "Sin datos de minuto para este período" (EMIN shows its event timeline).
- [ ] The ticket states the week-numbering and time-zone checks (change 2).

**Momento de la alerta**
- [ ] The limits are flat horizontal lines of the fixed state; their labels show the published names and values; the Marginal band uses `#f9edcc` and the Condenatorio and Crítico bands `#f8d8db`.
- [ ] Readings of the fixed state are one dark line; readings of other states are faded and have no limits; readings beyond a limit are marked in yellow or red.
- [ ] The state strip shows "Operación" (or "Potencia") and "Otros estados" with the text rules of 3.5.
- [ ] Every run of missing minutes is a grey band across the plot and the strip, labelled by width, and the line is broken there.
- [ ] The alert marker sits at `first_observed_at` with the pill "Alerta · HH:MM"; the peak is labelled; the firing sentence is shown.
- [ ] Supporting signals, context indicators and GPS are inside this view; supporting charts have the same x range, gaps and marker.
- [ ] Oil trigger: one stacked chart per component signal for the sampling day, corroborating signals first, no alert marker, "Sin pre-alertas de telemetría en la ventana" when applicable.
- [ ] Unresolved state or limits show the readings and "Límites no disponibles" naming what failed; no zone is drawn from `ALL`.

**Largo plazo**
- [ ] 10-minute values (median of the valid fixed-state readings per bucket), the 6 h rolling median (12 h selectable), and one limit zone (the lowest level) are drawn; Condenatorio and Crítico are not.
- [ ] The rolling median joins points at most 12 h apart and is cut at larger gaps; hours with less than one hour of data are skipped.
- [ ] "Mostrar lecturas individuales" toggles the dots; "Suavizado" redraws the line; there is no state selector.
- [ ] Periods without data are grey bands with the labels of 6.8; "Datos recibidos" equals Σ valid minutes ÷ (1440 × days) of the window from `ALL`.
- [ ] X labels every 7 days (every 2 with 14 días) and the last day in bold; the marker pill reads "Alerta · {dd-mm}".
- [ ] Oil trigger: one chart per component signal, each loaded when shown.

**Análisis de criticidad**
- [ ] Daily bars over the window, two colours, Alerta below and Crítico above, lighter shades before the last 7 days, scale from 0 and never below 10 %.
- [ ] The headline shows the last 7 days and the previous 28 days from `ALL`, total over total, with a neutral chip, and does not change with "Ventana".
- [ ] A day's bar equals that day's minutes out of limit ÷ valid minutes (spot-check one day by hand); no minute is counted in both colours.
- [ ] Days without data are grey bands, never zero bars; the pre-alert chart is daily and aligned with the bars.
- [ ] Oil trigger: scope is the component's signals and the legend omits limit values.
- [ ] Event-based alerts show events per day by severity, a 7-vs-28-day headline of the Media + Alta share, and no pre-alert chart.
- [ ] No weekly bar chart and no "4 weeks vs 8 weeks" text remain.

**Cross-cutting**
- [ ] Everything outside the section is unchanged (functional rule 12).
- [ ] Tests cover: fixed-state choice, flat-limit selection, gap-band widths, 10-minute downsampling, rolling-median gap rule, headline arithmetic (including "—"), cumulative/exclusive count handling, week-boundary reads, coverage messages.

---

## Open questions

| ID | Question | Default used here |
|---|---|---|
| O1 | Which state supplies the limits in "Momento de la alerta": the fixed state (Operación, else Potencia, as on the Telemetría page) or the operating state of the trigger pre-alert? | Fixed state, so both pages agree |
| O2 | Exact `operating_state` / `Estado` / `EstadoMaquina` values that mean "Operación" and "Potencia", per client (`spec_telemetry_evidence_v3.md` O11) | Priority list matched on the published values; no guessing |
| O3 | Statistic for the 10-minute series | Median of valid fixed-state readings |
| O4 | Week numbering (ISO?) and CDA `Fecha` time zone (UTC?) | Verify on file contents; ticket |
| O5 | Are `n_marginal` / `n_condemning` / `n_critical` cumulative or exclusive (`spec_telemetry_evidence_v3.md` O4)? | Subtract if cumulative |
| O6 | Do events have a per-day completeness measure (for grey bands on the event chart)? | No bands; days without events show no bar |
| O7 | Capstone limits do not resolve today (`spec_telemetry_evidence_v3.md` R11). Until fixed, Capstone alerts show readings without zones. | "Límites no disponibles" |

---

## Optional considerations (not mandatory scope)

- A switch in "Largo plazo" to draw the Condenatorio and Crítico limits as well as the Marginal one.
- In "Momento de la alerta", shade the hour that the rule evaluated (the 60 minutes before the alert) when the rule is a share-of-the-last-hour rule.
- A button "Ver el día completo" in "Momento de la alerta" to extend the window to the whole day.
- Use the trigger-state strip colours also on the Telemetría page's evidence card.

---

## Implementation pointers (non-binding)

| Layer | Likely touch points | What changes |
|---|---|---|
| Data | a loader for `Telemetry_Wide_With_States` (column and row filters, per-week reads, UTC windows, 10-minute median), `src/data/s3_downloader.py` (mirror) | Shared with the Telemetría page (`spec_telemetry_evidence_v3.md`): one loader, one cache. The cache key must change when a weekly file changes. |
| Chart builders | `dashboard/components/` (new module shared by Alertas and Telemetría) | Rolling median, y-range, no-data bands and colours defined once. |
| Callbacks / layout | `dashboard/callbacks/alerts_callbacks.py` (`create_telemetry_evidence_section`) | Two-level switch (sub-tab, then view), shared "Ventana" store, reset on alert change. |

---

## Mockups

PNG at 1.5× scale in `images/`. Data is illustrative (EQ-02 with a signal drifting up, EQ-05 with normal telemetry); the heights and widths are those of a 1440 px page.

| File | Shows |
|---|---|
| `a3_01_telemetria_momento_alerta.png` | Telemetry trigger, "Tendencia" › "Momento de la alerta" (flat limits, state strip, gap bands, supporting signals) |
| `a3_02_telemetria_largo_plazo.png` | Telemetry trigger, "Tendencia" › "Largo plazo" (30 días, 6 h, one limit) |
| `a3_03_telemetria_analisis_criticidad.png` | Telemetry trigger, "Análisis de criticidad" (daily bars, 7 vs 28 headline, daily pre-alerts) |
| `a3_04_aceite_momento_alerta.png` | Oil trigger, "Momento de la alerta" (sampling day, stacked signals) |
| `a3_05_aceite_largo_plazo.png` | Oil trigger, "Largo plazo" (one chart per component signal) |
| `a3_06_aceite_analisis_criticidad.png` | Oil trigger, "Análisis de criticidad" (component scope) |
| `a3_07_eventos_tendencia.png` | Event-based alert, "Tendencia" (event timeline, no control) |
| `a3_08_eventos_analisis_criticidad.png` | Event-based alert, "Análisis de criticidad" (events per day by severity) |

**Where the mockup is only illustrative:** the data is synthetic; in `a3_02` the last day's readings stop at the alert time, while a real alert shows the readings of that day that exist; the oil screens keep the Addendum 2 §4 limits message variant and do not redraw the oil analysis block; the font is Inter as a stand-in for the dashboard's font; the "Datos recibidos" figures are made up.

---

## Appendix A. Copy

| Spanish | Where |
|---|---|
| Momento de la alerta / Largo plazo | View control |
| Ventana: 14 Días / 30 Días / 60 Días / 90 Días | Shared control |
| Suavizado: 6 h / 12 h · Mostrar lecturas individuales | "Largo plazo" |
| Estado de los límites: {estado} | Chip, "Momento de la alerta" |
| Sin datos · {n} min / Sin datos · {n} días / Sin datos | Band labels |
| Otros estados · Estado | State strip |
| Datos recibidos {x} % · {n} período(s) sin datos · el más largo {m} día(s) / sin períodos sin datos | Badge |
| Últimos 7 días · 28 días previos · del tiempo fuera del límite · Sube ↑ / Baja ↓ / Sin cambio | Headline |
| Crítico ≥ {x} (Condenatorio o Crítico) · Alerta ≥ {x} (Marginal) · Barra = Alerta + Crítico | Legend, criticality |
| Colores claros: días anteriores a los últimos 7 | Legend note |
| Pre-alertas por día · componente | Daily pre-alert chart |
| Eventos por día · Severidad alta / media / baja · de los eventos, severidad media o alta | Events chart |
| Límites no disponibles · Sin datos de minuto para este período · Señal no disponible en los datos de minuto | Empty and degraded states |
| **Cómo leer** (Momento de la alerta): la línea azul oscura es la señal gatillo en estado {estado}, minuto a minuto; los tramos grises claros son lecturas de otros estados, que no tienen estos límites. Las zonas de color son los límites de la flota para ese estado (amarillo = Alerta, rojo = Crítico). Las franjas grises son minutos sin datos. La barra de abajo indica el estado de la máquina. | Caption |
| **Cómo leer** (Largo plazo): cada punto claro es una lectura en estado {estado}; la línea azul es su mediana móvil de {n} horas. Mientras la línea esté en la zona blanca, la señal es normal; la zona amarilla marca el límite marginal de la flota. Las franjas grises son períodos sin datos. | Caption |
| **Cómo leer** (Análisis de criticidad): cada barra es un día. Su altura es el porcentaje del tiempo con datos que la señal pasó fuera de su límite: amarillo es Alerta (límite marginal) y rojo es Crítico (límite condenatorio o crítico). Las franjas grises son períodos sin datos: no son cero. El eje parte en 0 % y nunca baja de 10 %. | Caption |

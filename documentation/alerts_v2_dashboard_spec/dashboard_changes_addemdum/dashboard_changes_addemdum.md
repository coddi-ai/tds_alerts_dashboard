# Technical Requirement — Addendum 2: changes after reviewing the Alerts V2 dashboard

**Addendum 2** · 2026-12-07 · Monitoreo > Alertas · `coddi-ai/tds_alerts_dashboard` (code references checked at `origin/main` commit `9b2d934`)

**Applies to:** `spec_2_alerts_v2_rewiring.md` (changes 4, 7 and 8) and its mockups. Where they differ from this addendum, the addendum applies. Everything else stays the same, including Addendum 1 and `missing_items_pipeline.md`. Spec 1 is not affected.

**Timing:** this work is done while the pipeline team prepares the updated data (Addendum 1). It uses the data available now. The page is still not released to users.

### Context

The team's first build of the new page was reviewed. Four things must change:

- The oil and telemetry blocks of the treemap look alike. Spec 2 made both trigger cells neutral grey.
- The sub-tab "Ventana de la alerta" shows no data for any alert.
- The 12-week sub-tab "Tendencia" is drawn in one flat colour.
- The oil section shows "Límites no disponibles para camion/transmision" and cannot compare against limits.

**Names from now on:** "Tendencia" is the minute-level view around the alert (before: "Ventana de la alerta"). "Análisis de criticidad" is the 12-week view (before: "Tendencia"). The oil section keeps its own "Tendencia" and "Último ensayo" sub-tabs. They are not affected.

### Required Changes

#### 1. Treemap: one colour per trigger

**Replaces** spec 2, change 4: "Trigger cells are neutral grey." Mockup: `a2_01_general.png`.

- **Where:** Vista General, treemap (Gatillo → Sistema → Subsistema → Señal / Tipo de anomalía).
- **Keep one treemap.** Clicking a cell still filters the whole page, as in spec 2 (trigger, system and last-level cells filter; subsystem cells do not).
- **Draw each trigger as a frame with a header band:**
  - Telemetría: blue (`#1d4ed8`), white header text.
  - Aceite: yellow (`#facc15`), dark header text.
  - Header text: "Telemetría (n)" and "Aceite (n)".
  - Inside the frame, a pale plate (`#eff4ff` for Telemetría, `#fffbe6` for Aceite) holds the system cells. A small gap separates the two triggers. The values are those of the mockup.
- **Colours per component stay as they are:** the system colours of spec 1 (Motor, Frenos, Tren de fuerza, Hidráulico, …) keep their fixed colours under both triggers, so the three charts stay consistent.
- The trigger colours are used **only** on the frame and header band. They are never used on a system, subsystem or last-level cell. Motor is also blue and Hidráulico is also yellow, so this is what keeps them apart.

#### 2. "Ventana de la alerta" becomes "Tendencia", and its data must load

**Where:** "Evidencia de telemetría", first sub-tab (`create_telemetry_evidence_section`). Mockups: `a2_02`, `a2_04`, `a2_06`.

**2.1 Rename.** "Ventana de la alerta" becomes **"Tendencia"**. It stays the first and default sub-tab. Its content and cases A, B and C stay as in spec 2, change 8.1.

**2.2 Find the cause first.** Nothing loads for any alert today. Before changing code, check on a few alerts per client and write the cause found in the ticket:

- Which path the code reads for the minute series today, and whether those files exist on the machine where the dashboard runs. On `origin/main`, the data mirror skips the V2 `signals_minute` folders and removes any local copy (`EXCLUDED_KEYS` in `src/data/s3_downloader.py`). Spec 2 pointed this view to that folder. Check whether the team's branch behaves the same.
- Whether the weekly file of the alert exists.
- Whether `Unit`, `Fecha`, the signal names and the state names match what the alert carries (see 2.3).

**2.3 New source of the minute series.** **Replaces** the V2 `signals_minute` path named in spec 2 for this sub-tab (cases A and C). Read:

`telemetry/silver/{client}/Telemetry_Wide_With_States/Week{WW}Year{YYYY}.parquet`

- **Keys:** `Unit` (the alert's `unit_id`) and `Fecha`. One row per unit per minute, with all signals of the unit as columns.
- **File of the window:** from the week of the window. Week numbering looks ISO (the inventory's sample rows, 2026-05-16 and 2026-10-01, fit `Week20Year2026` and `Week40Year2026` under ISO numbering). Confirm it against the minimum and maximum `Fecha` of a file. A window that crosses a week boundary reads both files.
- **Time:** `Fecha` is UTC in Capstone (time zone stored) and is stored without a time zone in CDA (confirm it is UTC). Compute the window in UTC from `first_observed_at`. Show times in America/Santiago, as in spec 2.
- **Signals:** match the trigger signal and the supporting signals to file columns by name. CDA (`EngSpd`, `RtExhTemp`, …) and Capstone (`ecu_temp_c`, `egt_01_c`, …) files already use the same signal names as V2. A signal that is not a column of the file: "Señal no disponible en los datos de minuto".
- **GPS, elevation, load and engine speed:** from the same files (`GPSLat`, `GPSLon`, `GPSElevation`, …). Context indicators and GPS stay as in spec 2.
- **Read only what is needed:** the unit, the window and the signals shown. Weekly files are large (Capstone about 400,000 rows and 68 columns each). Do not load whole weeks.
- **Coverage:** CDA files end on 2026-07-18, Capstone files on 2026-11-30, and EMIN has none. For an alert outside that coverage, show "Sin datos de minuto para este período". EMIN keeps its event timeline (case B).
- **Limits:** as in spec 2, change 8.1 A (limits of the trigger pre-alert's `limits_version`). The state of each minute comes from the state columns of the weekly file (`Estado`, `EstadoMaquina`). If a state cannot be matched to the state names used by the limits, do not guess. Show "Límites no disponibles".
- The final source of the minute series is reviewed in spec 3, when the updated data arrives.

#### 3. "Tendencia" becomes "Análisis de criticidad", in two colours

**Replaces** spec 2, change 8.2 for the chart colours, and its name. Mockups: `a2_03`, `a2_05`, `a2_07`.

**3.1 Rename.** The 12-week sub-tab becomes **"Análisis de criticidad"**. It stays the second sub-tab.

**3.2 Weekly chart** ("% del tiempo evaluado fuera de límite, por semana"): stacked bars in **two colours only**.

- **Yellow** (`#e0a400`): time out of limit at Marginal level.
- **Red** (`#d62839`): time out of limit at Condenatorio or Crítico level.
- Yellow at the bottom, red on top. Legend above the chart: "Marginal" and "Condenatorio o Crítico".
- The total above each bar is the weekly % out of limit already defined in spec 2, change 8.2. The headline ("últimas 4 semanas vs 8 anteriores") uses the same total.
- The last 4 weeks use the full colours. The previous 8 weeks use a lighter shade of the same two colours.
- Hovering a segment shows its week and %.

**3.3 Data.** `signal_daily` rows with `operating_state = ALL` have `n_marginal`, `n_condemning`, `n_critical` and `n_evaluated` (none is null in the inventory).

- Red % = minutes in Condenatorio or Crítico ÷ evaluated minutes. Yellow % = the other out-of-limit minutes ÷ evaluated minutes.
- **Check first** whether `n_marginal` also counts the minutes of `n_condemning` and `n_critical` (cumulative). Spec 2 computed the total as sum of `n_marginal` ÷ sum of `n_evaluated`, which is only correct if it does. If it does not, the total is (`n_marginal` + `n_condemning` + `n_critical`) ÷ `n_evaluated`, and the headline uses that total. A minute is never counted in both colours.

**3.4 Unchanged:** the scope of the series (trigger signal, or all evaluated signals of the component), the 12-week range, the "Pre-alertas por semana" chart (stays grey), "sin datos" for weeks without data (never 0), the % axis from 0 to at least 8 %, and the EMIN chart of events by severity (only the tab name changes).

#### 4. Oil limits do not load

**Where:** "Análisis de aceite" in Vista Detallada (`create_oil_evidence_section` in `dashboard/callbacks/alerts_callbacks.py`). Mockup: `a2_04_aceite_tendencia.png` (message variant at the bottom of the oil section).

**Current:** the page looks the limits up in `oil/golden/{client}/stewart_limits_four.parquet` by exact text match on client, then machine, then component (then essay and `oilHourRange`). When any step fails, it shows "Límites no disponibles para {machine}/{component}" and cannot compare. The text does not say which step failed.

**Expected:** limits load whenever the file has them for the sample's client, machine, component and range.

- **Check first, and write the cause found in the ticket:**
  - **Client:** the file stores `CAPSTONE` and `CDA` in capitals (check EMIN). The page looks up `limits[client]` with the client selector's value, so a lowercase value never matches. The predictive module already applies `.upper()` for this reason. This is the first suspect.
  - **Machine and component:** the file's `machine` and `component` against the sample's `machineName` and `componentNameNormalized` (`classified.parquet`): same case, accents and spacing? (for example `camion`, `transmision`).
  - **`oilHourRange`:** the sample's value (`LT_1000`, `GE_1000`, `UNKNOWN`) against the ranges in the file.
- **Fix:** match all keys ignoring case, accents and surrounding spaces. Use one shared lookup for every screen that reads these limits. Keep the rule the oil section already uses to choose the `oilHourRange` row, and change it only if the check shows it is the cause.
- **When a limit really does not exist**, the message names the key that failed, for example: "Límites no disponibles para camion/transmision: no hay límites para el componente «transmision» de la máquina «camion» (CDA)".
- **This can be genuine.** Capstone has limits only for `motor diesel` (20 rows). CDA has 8 components and EMIN has 13. For any other Capstone component the message is correct.

### Functional Rules

- Everything not listed here stays as in spec 2 and Addendum 1.
- System colours are fixed (spec 1). Trigger colours appear only on the treemap frame and header band.
- Missing data is never shown as Normal or as zero. A week without data reads "sin datos".
- A section without data stays visible and says why. For minute data: "Sin datos de minuto para este período".
- A gap in the information (not old or short data) goes into `missing_items_pipeline.md`, as defined in Addendum 1.
- The page is not released to users. Spec 3 releases it.

### Acceptance Criteria

- [ ] The treemap is one chart. Telemetría has a blue frame and header, Aceite a yellow frame and header.
- [ ] System cells keep their spec 1 colours under both triggers, and no cell uses a trigger colour.
- [ ] Clicking a treemap cell filters the page as before.
- [ ] The first sub-tab is named "Tendencia" and the second "Análisis de criticidad", on every alert type.
- [ ] The ticket states the cause of "Tendencia" showing no data.
- [ ] For a CDA and a Capstone alert inside file coverage, "Tendencia" draws the trigger signal from the `Telemetry_Wide_With_States` weekly files, with the alert-time marker.
- [ ] A window that crosses a week boundary is drawn without a gap.
- [ ] An alert outside coverage, and any EMIN alert, shows a message instead of an empty chart. EMIN shows its event timeline.
- [ ] "Análisis de criticidad" shows yellow and red bars with a legend, and the bar total equals the headline's weekly %.
- [ ] No minute is counted in both colours.
- [ ] Weeks without data read "sin datos".
- [ ] For a sample whose client, machine and component exist in `stewart_limits_four.parquet`, the oil section compares against the limits.
- [ ] The oil limits message names the key that failed. The ticket states the cause of the failed match.

### Optional considerations (not in scope)

- Use the trigger colours also on the "Gatillo" column of the table and in the detail header.
- In the EMIN chart of events by severity, draw Baja and Media in yellow and Alta in red.
- When no limit exists, still draw the sample values without limit lines.

### Mockups

Same folder, PNG at 1.5× scale. They replace the `s2_*` images of spec 2 where they differ.

| File | Shows |
|---|---|
| `a2_01_general.png` | Vista General with trigger frames in the treemap |
| `a2_02_telemetria_tendencia.png` | Telemetry trigger, sub-tab "Tendencia" |
| `a2_03_telemetria_analisis_criticidad.png` | Telemetry trigger, sub-tab "Análisis de criticidad" |
| `a2_04_aceite_tendencia.png` | Oil trigger, "Tendencia", with the oil limits message variant |
| `a2_05_aceite_analisis_criticidad.png` | Oil trigger, "Análisis de criticidad" |
| `a2_06_eventos_tendencia.png` | Event-only evidence, "Tendencia" |
| `a2_07_eventos_analisis_criticidad.png` | Event-only evidence, "Análisis de criticidad" (EMIN events chart, unchanged) |

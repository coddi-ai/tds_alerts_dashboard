# Technical Requirement — Telemetry Evidence v3: Group Signal List and Three-View Evidence Card (Monitoreo: Telemetría › Detalle de Unidad)

| | |
|---|---|
| **Page** | Monitoreo: Telemetría (`/monitoring/telemetry`), tab *Detalle de Unidad*, right pane: group signal list, selected-signal verdict and evidence card |
| **Version / date** | v1.1 · 2026-12-07 (v1.0 was issued earlier the same day) |
| **Status** | Ready for implementation in two phases (§4.0). Items marked **OPEN** (§9) need a team decision; items marked **DATA** (§7) depend on data. |
| **Supersedes** | `spec_telemetry_evidence_v2.md`. This is a complete requirement for the section, not an addition to that one: implement this document, not both. |
| **Base spec** | `spec_telemetry_health_redesign.md` v1.0. Its tree, verdict headline, paragraph and rule meter, context tiles, stores and selection semantics are unchanged. This document replaces that spec's signal list inside the verdict card and its evidence chart. |
| **Related** | ◆ `spec_alerts_telemetry_evidence.md` (Monitoreo > Alertas). It reads the minute data from the same source (K7), and its "Largo plazo" chart uses the same rolling-median, y-range, no-data-band and colour conventions as *Tendencia* here. Implement the loader and the chart builders once and use them from both pages. |
| **Mockup** | The PNGs in `images/` (index below). They are the visual reference; this document is the contract. Where they disagree, this document wins (see Appendix C). |

**How to read this document.** It describes the whole section as it must work. A mark **▲** on a requirement means it is new or different from the section as built from the previous requirement; text without the mark describes behaviour that already exists and is repeated so this document stands alone. A mark **◆** means it changed in v1.1 (below).

**Changes in v1.1 (2026-12-07).** One decision: **the dashboard reads the minute readings from `Telemetry_Wide_With_States` at all times (K7).** D6 is therefore no longer a new ETL output: the 10-minute series is derived in the dashboard from the weekly files. Consequences: D6, phase B, R3.3, R4.1, R7.1, §5 rule 13, O2, O11, a new O15, the implementation pointers, the acceptance criteria and the tests. No visual requirement changed.

## Package contents

| File | What it shows |
|---|---|
| `images/before_01_distribution_collapsed_current_build.png` | Current build, *Distribución* at 90 días: the axis is stretched by non-operating readings (30–105 °C) and the weekly shapes look alike |
| `images/before_02_no_data_current_build.png` | Current build, *Tendencia* at 90 días: the 14-day gap at the start is a faint hatch with no label, and the limits are "no disponibles" |
| `images/01_evidence_trend.png` | *Tendencia* (T_18, CDA): fixed state, 14/30/60/90 window, grey no-data bands, "Datos recibidos" badge and row, two-colour strip |
| `images/02_evidence_percent_out_of_limit.png` | *% Fuera del Límite* (same signal): two colours, no state selector |
| `images/03_evidence_distribution.png` | *Distribución* (same signal, 90 días): fitted axis, fixed reference, drift trail, p95 ticks, "% de datos recibidos" column, weak and empty weeks |
| `images/04_group_signal_list.png` | Group card: urgent signals with the two-colour 14-day matrix, collapsed (A) and expanded (B) |
| `images/05_unit_detail_capstone.png` | Full *Detalle de Unidad* page for CA-81 (Capstone, state *Potencia*) |
| `images/06_capstone_evidence_card_closeup.png` | Close-up of the evidence card on the full page (shows the optional group band, §10) |
| `images/07_capstone_group_card_closeup.png` | Close-up of the group card and list on the full page |

All data in the mockup images is illustrative. Images 01–03 show **one** synthetic series so the three views can be compared; outages were injected to show the no-data treatment. The limits drawn for CA-81 are invented (see O8 and R11).

---

## 1. Context

### 1.1 What exists today

The right pane of *Detalle de Unidad* has a group card with a compact signal list (urgent signals first, a 14-day worst-zone matrix per signal, the rest collapsed), the verdict card of the selected signal, and an evidence card with three views: *Tendencia*, *% Fuera del Límite* and *Distribución*. The card has an "Estado Operativo" selector (including "Todos los estados"), a "Ventana" control with two options (30 / 90 días), three zone colours (Marginal, Condenatorio, Crítico) and diagonal hatching for days without data.

### 1.2 Problems this requirement fixes

| # | Problem | Evidence |
|---|---|---|
| F1 | **"Todos los estados" has no limits.** Limits are defined per operating state, so with all states there is no single limit to draw. The chart says "Límites no disponibles" and the selector invites that choice. | Capstone offers only "Todos los estados" (`before_02`). |
| F2 | **Three colours make the percentage views hard to read.** Marginal and Condenatorio look alike, and the Alertas page already reduces the same data to two colours (yellow, red). | `dashboard_changes_addemdum.md` §3 ("Análisis de criticidad"). |
| F3 | **The *Distribución* axis is stretched by non-operating readings** (cold start, idle: 30–80 °C), so the operating band uses about a quarter of the width. Rows are tall and overlap, share one fill, and the signal is stable, so the weeks look the same. What does differ (median, risk) sits in small text. | `before_01`. |
| F4 | **Periods without data are not clear.** A faint diagonal hatch with no label reads as an empty chart, and nothing says how much data arrived. | `before_02`. |
| F5 | **Capstone limits do not resolve** ("Límites no disponibles") while the % strip draws zone counts for the same signal. The counts exist (rows for `ALL`) but the limit values cannot be resolved. | `before_02`; see R11. |
| F6 | **Window options are too few** (only 30 / 90) to read short and medium trends. | Team request. |

### 1.3 What does NOT change (hard constraints)

- The ETL is the single source of truth: the dashboard never recalculates `health_status`, `review_priority`, `status_reason`, trigger fields, checks or AI texts. Allowed display derivations are listed in §6.
- Component tree, verdict headline, paragraph and rule meter, context tiles, selection semantics and stores (`telemetry-detail-component`, `-group`, `-signal`, `-groups-expanded`), `unit_filter.restrict_frame`, cache keys keyed by manifest `content_sha256`, `TELEMETRY_HEALTH_ROOT`, i18n mechanism.
- Chart rules that carry over: limit zones on the failing side from `direction`, stepped edges when `limits_version` changes inside the window, a far-away critical limit clipped with "↑", `LOADED_DAYS` 90, `VISIBLE_DAYS` 30 (the default window), `PARTIAL_SHARE` 0,5, missing is never zero.

### 1.4 Goal

For any signal, the reader answers three questions in seconds without knowing what a percentile is: *What did the signal do and how close did it get?* (Tendencia), *How long was it out of limit, and how often?* (% Fuera del Límite), *Is its usual range moving toward a limit?* (Distribución). The reader always sees how much data each chart rests on and where data is missing, and never has to choose an operating state to see limits.

### 1.5 Decisions already taken (2026-12-07)

| # | Decision |
|---|---|
| K1 | Every "% of time" figure uses the `ALL` rows (all operating states). Charts that draw limit values or readings (*Tendencia* plot, *Distribución*) use one fixed operating state per client. |
| K2 | The strip under *Tendencia* and the 14-day matrix use the same two colours as *% Fuera del Límite*. |
| K3 | Labels are "Alerta" and "Crítico"; colours are those of the Alertas page. |
| K4 | "Datos recibidos" = minutes with a valid reading ÷ 1440 per day, over all states (the same quantity as `valid_ratio`). |
| K5 | *Distribución* with a 14-day window uses daily rows (14); with 30 / 60 / 90 days it uses weekly rows (4 / 8 / 12). |
| K6 | *Distribución*: fit the axis to the operating band, draw a fixed reference, draw a drift trail, reduce overlap. The "Formas / Rangos" toggle is not in scope (§10). |
| ◆ K7 | **The minute readings come from `Telemetry_Wide_With_States` at all times**, here and on the Alertas page (`spec_alerts_telemetry_evidence.md`). The 10-minute series (D6) is derived in the dashboard from those weekly files; no new ETL output is requested. Percentages, counts, "Datos recibidos" and no-data days keep coming from `signal_daily` (`ALL`). |

---

## 2. Summary of the change

| Area | Today (as built) | Required |
|---|---|---|
| Operating state | Selector (default Operación, "Todos los estados" available) | ▲ No selector. Fixed state per client: Operación, else Potencia. Percentages use `ALL`. |
| Window | 30 / 90 días | ▲ **14 / 30 / 60 / 90 días**, shared by the three views |
| Colours of zones, bars, strip, matrix | Marginal / Condenatorio / Crítico | ▲ **Alerta** (Marginal) and **Crítico** (Condenatorio or Crítico) |
| Days without data | Faint hatch | ▲ Solid grey band with a label, "Datos recibidos" badge, one-cell-per-day completeness row |
| *Distribución* | One fill, tall overlapping rows, axis over all readings | ▲ Fitted axis, fixed reference, drift trail, p95 ticks, "% de datos recibidos" column, flagged weak weeks |
| Group list, verdict card, view switcher | As described in §1.1 | Same behaviour, with the two-colour matrix ▲ (R1.6) |
| ◆ Source of the readings | (none: only daily rows) | ◆ `Telemetry_Wide_With_States` weekly files, read lazily, 10-minute series derived in the dashboard (D6, K7) |

---

## 3. Visual and copy foundations

The state palette of the base spec (state chips, glyphs, verdict colours) is unchanged. The three zone boundary colours of the base spec are **not** used in this section any more (R5).

| Element | Spec |
|---|---|
| ▲ Alerta (= Marginal) | `#e0a400`; where it sits on white it carries a 0,8 px `#b88600` outline. Limit-band tint `#f9edcc`. Limit line (1,25 px) `#e0a400` |
| ▲ Crítico (= Condenatorio or Crítico) | `#d62839`. Limit-band tint `#f8d8db` (both the Condenatorio and the Crítico bands). Limit lines (1,25 px) `#d62839` |
| Individual reading | Dot ≈ 1 px radius, `#2563eb` at 32 % opacity |
| Rolling median | 2,4 px `#1e3a8a`, with a white halo of 4,6 px at 85 % opacity under it |
| ▲ Strip / bar segments | Alerta at the bottom, Crítico on top, 0,8 px white separator |
| ▲ No-data band | Fill `#e2e8f0` at 90 %, 1 px `#cbd5e1` side lines, label `#475569` (6:1 on the band) |
| ▲ Matrix cell | 11 × 18 px, radius 2,5 px, 3 px gap. No findings `#bbf7d0`; Alerta `#e0a400`; Crítico `#d62839`; no data `#e2e8f0` with 0,8 px `#cbd5e1` outline and a 6 px `#64748b` dash inside (shape, not only colour) |
| ▲ Completeness cell | 9 px high, radius 1,5 px, `#2563eb` at opacity 0,15 + 0,85 × share received that day; no data = `#e2e8f0` with outline |
| ▲ "Datos recibidos" badge | Label 12 px/600 uppercase muted; value 24 px/700 tabular; caption 12 px `#334155`. Neutral: no severity colour |
| Distribution ridge | Fill `#cddbf5`, stroke `#5b7bc0` 1,1 px. Newest row: fill `#8fb0ee`, stroke `#1e3a8a` 1,7 px. Baseline `#94a3b8` at 50 % |
| ▲ Ridge part beyond a limit | Alerta or Crítico colour at 92 % opacity |
| ▲ Row pitch / ridge height | Pitch at least 32 px; the tallest ridge is 1,3 × the pitch |
| ▲ Weak row (data share < `PARTIAL_SHARE`) | Fill `#e8effb`, dashed outline (3/2) |
| ▲ Reference | Dashed outline (1 px `#475569`, 3/2) over each row; vertical dashed line (1,2 px `#475569`, 5/3, 75 %) at its median |
| ▲ Drift trail | Polyline of medians 1,4 px `#0f172a` at 60 %; p95 ticks 2 × 12 px `#1e3a8a` with 0,6 px white outline, joined by a polyline 1,1 px `#1e3a8a`, dash 2/2, at 60 % |
| Weekly median marker | Diamond 8,4 × 10 px, `#0f172a`, 1 px white outline, on the row baseline |
| ▲ Empty row | Band `#e2e8f0` 24 px tall across the plot, "Sin datos" 11,5 px/700 centred |
| Neutral chip | Background `#f1f5f9`, text `#334155` |

**Yellow never carries text.** `#e0a400` on white is about 2,1:1, below the 3:1 of non-text graphics, so it always has the outline above or a direct label.

**Limit labels** show the limit as published, with the fewest decimals that represent it exactly (up to 3): "90,5", "91,442", "93,85". They do not follow the one-more-decimal rule of values.

**"Fuera del límite"** means beyond the lowest limit level that exists for that signal and state (normally Marginal; with only two levels on live data, the lower of them).

**Colour is never the only signal.** Zones are labelled with name and value; each matrix row carries a glyph, a state chip and text; each matrix and chart has a text alternative; no-data cells carry a dash.

---

## 4. Required Changes

### 4.0 Delivery phases

| Phase | Contains | Needs |
|---|---|---|
| **A** | R1, R2, R3 (the *Tendencia* tab shows the interim daily chart, R3.3), R4, R5, R6, R8, R10 (items 1–5), R11, R12 | D1 (counts for `ALL`), D3, D4 |
| **B** | R7 (*Tendencia* from readings, replaces the interim chart), R9 (*Distribución*), R10 (items 6–7) | ◆ D6 (the loader of the weekly minute files and the 10-minute series; **no ETL change**) |

Each phase can ship on its own. In phase A the card has two tabs, *Tendencia* (interim chart) and *% Fuera del Límite*; the default is *Tendencia* (R3.3, **OPEN** O1). ◆ Phase B no longer waits for the pipeline team: it needs the loader (shared with the Alertas page) and the checks of D6.

### R1. Group card and signal list

Own card in the right pane, above the verdict card. Right-pane order: group card (R1) → verdict card (R2) → evidence card (R3–R9) → context tiles (base spec).

**R1.1 Group header:** muted line "Grupo funcional del {Componente}"; group name (22 px/600) with its status chip; then "{N} señal(es), {m} fuera de lo normal · {prioridad en minúscula}" (existing wording), where `m = n_signals_abnormal + n_signals_warning`.

**R1.2 List heading:** "Señales del Grupo ({N})", a count chip with `m`, and "{m} fuera de lo normal, más urgentes primero".

**R1.3 Column header row** (11,5 px/600, muted): *Señal* · *{first date}* … *Últimos 14 días* … *{last date}* (dd-mm) · *Estado*.

**R1.4 Row** (a labelled radio option; selected = border `#1d4ed8` 1,5 px on `#eff6ff`, others border `#e2e8f0`). Grid columns: radio · state glyph · name block · matrix · status block.
- Name block: `display_name_es` (14 px; 600 when selected) and below it, muted 12 px, "{Estado} desde hace {n} días" computed from `trigger_observed_start` to the client's latest data date ("desde hoy" when n = 0). Omit the line when `trigger_observed_start` is null.
- Matrix: R1.6.
- Status block: the state chip, and below it "Límite {nivel} · {fracción} %" using `trigger_level` and `trigger_fraction` (integer percent). If either is missing, show the signal's existing reason text instead. The element's `title` carries the existing signal reason text.

**R1.5 Order.** Only signals with `health_status` ABNORMAL or WARNING are listed in the urgent part, ordered by state (Anormal before Advertencia), then `trigger_observed_start` ascending (longest running first), then `display_name_es`. The dashboard does not rank beyond this (**OPEN** O7).

**R1.6 ▲ Matrix: "Peor zona del día", last 14 days.** One cell per calendar day, ending on the client's latest data date, from the signal's `signal_daily` rows with `operating_state = ALL` (R4). For each day, in this order:
- no row or `n_valid` = 0: *sin datos* (grey cell with a dash);
- limits or zone counts unavailable for that signal: the same grey cell with the tooltip "Límites no disponibles" (missing is never shown as normal);
- any minute beyond the Condenatorio or Crítico limit: **Crítico**;
- else any minute beyond the Marginal limit: **Alerta**;
- else (valid day, nothing beyond any limit): *sin hallazgos* (green).

The `<svg>` has `role="img"` and a label such as "Últimos 14 días, peor zona de cada día: 4 crítico, 6 alerta, 3 sin hallazgos, 1 sin datos". A one-line legend sits under the list: "Peor zona del día:" + "Sin hallazgos · Alerta · Crítico · Sin datos".

**R1.7 Normal signals collapse.** All signals that are not ABNORMAL or WARNING (normal, no data, not on unit, not evaluated) are hidden behind one dashed button under the urgent rows: "Ver las otras {n} señales (normales o sin datos)", with a muted second line listing their `display_name_es` separated by " · " and cut with an ellipsis after two lines (name compression such as "Cilindros 1–6" is optional, §10). It has `aria-expanded`.
- **Expanded:** the text becomes "Ocultar las otras {n} señales (normales o sin datos)". The hidden signals appear as compact single-line rows (same columns; right text "Sin pre-alertas activas" for NORMAL, the existing reason text otherwise; glyph per state) in a box that scrolls inside the card (about six rows tall). The urgent rows stay above, outside the scroll area.
- Collapsed is the default.

**R1.8 Small and empty cases.**
- `m = 0`: the list renders already expanded.
- `N ≤ 3`: no collapse; all rows render at normal size.
- `N = 1`: the list card is not rendered; the group header (R1.1) renders at the top of the verdict card.
- If the selected signal is in the collapsed set, it stays visible under the urgent rows while collapsed.

**R1.9 Selection.** The list is a radio group (`role="radiogroup"`, accessible name "Señales del grupo {nombre}"); arrow keys move the selection natively. Selecting a row writes `telemetry-detail-signal` and updates the verdict card, the evidence card and the context tiles. Default selection on entry is unchanged (`dominant_signal_id`).

### R2. Verdict card

The top of the card is a 12 px uppercase label "Señal seleccionada" and the signal's `display_name_es` (16 px/600). Headline, paragraph and rule meter are unchanged from the base spec. For an `N = 1` group, see R1.8.

### R3. Evidence card shell and view switcher

**R3.1** Card title: "Evidencia · {display_name_es}".

**R3.2 View switcher.** Directly under the title: a segmented control with three tabs (icon 16 px + label), `role="tablist"`, each button `role="tab"` with `aria-selected`: **Tendencia** (trend icon), **% Fuera del Límite** (bars icon), **Distribución** (ridge icon). Selected: fill `#1d4ed8`, white text, weight 600. Unselected: white, border `#cbd5e1`. Minimum height 40 px. To its right, one muted line (13 px `#334155`) that states the question the tab answers (Appendix A). Below it, a subtitle line (12 px muted) per tab. Left/Right arrow keys move between tabs; the panel has `role="tabpanel"` labelled by its tab.

**R3.3 Which tabs exist and which is the default.**
- A tab is rendered only when its data exists for the signal (never rendered disabled or with an error): *Tendencia* needs D6 (until D6 ships, the interim chart stands in and needs only daily data); *% Fuera del Límite* needs D1; *Distribución* needs D6 and D1. ◆ D6 "exists" for a signal when the weekly files of the unit cover at least part of the window (see D6 for the coverage today).
- The default is the first available tab in the order Tendencia, % Fuera del Límite, Distribución. If none is available, show the empty state of R3.6.
- **Interim chart (phase A).** Until D6 is available, the *Tendencia* tab keeps the existing daily chart (one point per day from `signal_daily`: median dot, p05–p95 ribbon, 7-day trend of daily medians, limit zones, trigger marker, checkbox "Mostrar mínimo y máximo", minutes strip) with only these changes ▲: its points and zones use the fixed state (R4); its zones follow R5; its strip shows **minutes per day beyond the limit** in Alerta and Crítico, from `ALL`, titled "Minutos por día fuera del límite · todos los estados"; it gets the no-data bands, badge and completeness row of R6; the window has four options (R3.4). The interim chart is removed when D6 ships (R10).

**R3.4 ▲ Controls row** (one row, under the subtitle):
- "Ventana": segmented "14 Días" / "30 Días" / "60 Días" / "90 Días", default **30 Días**, shared by all three tabs. `LOADED_DAYS` stays 90: changing the window never reloads data.
- Tab-specific controls (R7 and R9).
- The "Datos recibidos" badge (R6.3), to the right of the controls; it wraps to its own row when the card is narrow.
- **There is no "Estado Operativo" control** (R4).

**R3.5 ▲ Persistence.** The selected tab and the window persist while the user changes signal, group or unit in the session (store `telemetry-evidence-view` holds the tab). **OPEN** O1.

**R3.6 Elements shared by the three tabs**
- Limit zones: drawn on the failing side from `direction`, only existing levels, stepped edges, labels with name and value (nudged ≥ 16 px apart where labels sit in a margin), coloured per R5.
- Trigger marker and pill "Pre-alerta activada · {dd-mm}" (dashed line `#0f172a` 1,4 px 4/3; column shaded `rgba(15,23,42,.06)`); out-of-window caption "La pre-alerta se activó el {dd-mm-aaaa}, fuera de la ventana visible." *Distribución* has no trigger marker.
- ▲ Periods without data: R6, never hatched, never empty.
- Legend row under the chart and a "**Cómo leer:**" caption per tab (Appendix A).
- Generated text alternative for the chart (R7–R9 give the templates).
- ▲ Empty and degraded states keep the controls visible: "Sin datos utilizables en los últimos {n} días" (no valid minute in the window); "Sin datos utilizables desde el {fecha}" (from `data_last_seen_at`); "No hay lecturas en estado Operación ni Potencia." and "Límites no disponibles" (R4.5). ◆ When the weekly minute files do not cover the window at all: "Sin datos de minuto para este período" (D6), controls visible.

### R4. ▲ Fixed operating state

Limits belong to an operating state, so the evidence card never asks the reader to choose one.

1. **Fixed state.** For each unit and signal, the fixed state is the first of **Operación**, **Potencia** that has rows (readings in D6 for the plot; `signal_daily` rows for limits). The list is ordered configuration (`OPERATING_STATE_PRIORITY`), not client-specific code. The published `operating_state` values that map to each name are **OPEN** O11. ◆ The state of each reading is the state column of the weekly file (`Estado`, `EstadoMaquina`); if a value cannot be matched to the state names used by the limits, do not guess (R4.5).
2. **Uses the fixed state:** the readings, rolling median and limit zones of *Tendencia*; the daily points and zones of the interim chart; the shapes, medians, p95 and zone tails of *Distribución*; the limits drawn in all of them.
3. **Uses `ALL` (K1):** the headline, bars and legend of *% Fuera del Límite*; the strip under *Tendencia* (and the interim minutes strip); the 14-day matrix; the "% del tiempo fuera del límite" column of *Distribución*; "Datos recibidos" and the completeness row (R6).
4. **Limits are never drawn from `ALL`.** There is no fallback to `ALL` for limit values.
5. **Missing state or limits.** If neither Operación nor Potencia has rows, *Tendencia* and *Distribución* show "No hay lecturas en estado Operación ni Potencia." and no chart; the other tab and the tiles are unaffected. If the state exists but its limits do not resolve, draw the readings without zones and add "Límites no disponibles"; for *% Fuera del Límite* the bars still draw from the `ALL` counts when those exist, with the legend entries for the limits omitted.
6. **The state is read-only text.** Subtitles name it: "…en estado {Operación|Potencia}…" for *Tendencia* and *Distribución*, "…en todos los estados…" for the percentage views (Appendix A).
7. **Trigger in another state.** If D6 has no reading in the fixed state within ±1 h of `trigger_observed_start`, keep the marker and add under the chart: "No hay lecturas en estado {estado} a la hora de la pre-alerta; puede haberse activado en otro estado."
8. The context tiles keep reading the same published fields; they do not react to a selector (there is none).

### R5. ▲ Two-level colours: Alerta and Crítico

| Level | Contains | Used for |
|---|---|---|
| **Alerta** | Minutes beyond the Marginal limit and not beyond the Condenatorio limit | Bar and strip segments, matrix cells, the Marginal band, the part of a ridge beyond Marginal |
| **Crítico** | Minutes beyond the Condenatorio limit (Condenatorio and Crítico merged) | The same elements, for the Condenatorio and Crítico bands and the part of a ridge beyond Condenatorio |

- Segments are exclusive and stacked, Alerta at the bottom. If D1 counts are cumulative, Alerta = beyond Marginal − beyond Condenatorio and Crítico = beyond Condenatorio. With only two published levels the lower is Alerta and the upper Crítico.
- **Limit lines and margin labels keep the three published names and values** ("Marginal ≥ 90,5", "Condenatorio ≥ 91,442", "Crítico ≥ 93,85"); the verdict keeps saying "límite condenatorio" or "crítico". Only the colour is two-level.
- The band behind the plot uses the same two tints as the segments, so one colour never means two different levels (**OPEN** O13).
- Legends say what each colour contains: "Alerta (límite marginal)", "Crítico (límite condenatorio o crítico)".

### R6. ▲ Periods without data and data received

**Definitions.** A *no-data day* has no valid reading in `ALL` (`n_valid` = 0 or no row). A *period* is a run of consecutive no-data days inside the window.

1. **Band.** Each period is one solid grey band (§3) across the plot and, where the view has one, the strip. Never hatch. Strip and bar columns of no-data days are the same grey, neither empty nor zero.
2. **Label inside the band**, by band width at the chart's width:

| Band width | Label |
|---|---|
| ≥ 120 px | "Sin datos" (12 px/700) and "{dd-mm} → {dd-mm} · {n} días" |
| 56–119 px | "Sin datos" and "{n} días" |
| 12–55 px | rotated, "Sin datos · {n} días" ("Sin datos" for one day) |
| < 12 px | no label; the tooltip names the period |

3. **Badge "Datos recibidos"** in the three tabs: "{x} %" and the caption "{n} período(s) sin datos · el más largo {m} día(s)", or "sin períodos sin datos". `x` = Σ valid minutes ÷ (1440 × days in the window), over all states, total over total (**OPEN** O14). It follows the window.
4. **Completeness row** under the plot (*% Fuera del Límite*) or under the strip (*Tendencia*): one cell per day aligned with the day columns, label "Datos recibidos" in the right margin, legend "Datos recibidos del día (más oscuro = más datos)". Cell share = valid minutes of the day ÷ 1440.
5. **Matrix:** a no-data day is the grey dash cell; it is never *sin hallazgos* (R1.6).
6. **Tooltip** of any day: "Datos recibidos {z} %"; for a no-data day, "Sin datos".
7. If the whole window is without data: "Sin datos utilizables en los últimos {n} días" (R3.6), controls visible.
8. "Día con pocas horas" is no longer a separate marker; `PARTIAL_SHARE` (0,5) is still used for the weak weeks of R9. The tooltip keeps the information.

### R7. View *Tendencia* (**DATA** D6; phase B)

Answers: *what did the signal do and how close did it get?*

**R7.1 Plot, back to front**
1. Limit zones (R3.6, R5).
2. ▲ Periods without data: grey bands over the full plot height and the strip (R6).
3. Trigger-day column shading.
4. **Individual readings** in the fixed state (R4): one dot per D6 row in the visible window, §3 style, clipped at the plot edge when outside the y-range. ◆ A D6 row is the 10-minute value derived in the dashboard from the weekly minute files (D6). Checkbox "Mostrar lecturas individuales", on by default. Draw them as one trace (a WebGL scatter), not one shape per point.
5. **Rolling median:** window 6 h by default, selectable 6 h / 12 h with a segmented control "Suavizado". Evaluated at every full hour that has data: median of the readings in (hour − window, hour]; the hour is skipped when the interval holds less than one hour's worth of readings. Consecutive points are joined while they are ≤ 12 h apart; a larger gap cuts the line. Computed in the dashboard from D6; a display smoothing, not a decision.
6. Trigger marker: dashed line at the exact `trigger_observed_start` time, crossing the plot and the strip, plus the pill.

**R7.2 Axes**
- Y: unit (`uom`) above the axis, 4–6 round ticks. The range is the 0,5th–99,5th percentile of the visible readings (fixed state), extended to include the Marginal and Condenatorio limits, with about 8 % padding. The Crítico limit is included only when it lies within one data span (p99,5 − p0,5) of the Condenatorio limit; otherwise its band is clipped at the plot edge with the label "Crítico ≥ {valor} ↑". Readings outside the range are clipped at the edge. For BELOW signals the rule is mirrored.
- X: continuous time over the window, the day columns aligned with the strip. ▲ A label (dd-mm) every 7 days (every 2 days with the 14-day window) and on the last day (bold).

**R7.3 ▲ Strip under the plot: "% del tiempo fuera del límite, por día · todos los estados"** (**DATA** D1). One column per day aligned with the plot. Stacked bar per day with the **exclusive** share of the day's valid minutes in Alerta (bottom) and Crítico (top), from `ALL`. Column background `#f1f5f9`; empty column = valid day with nothing beyond a limit; grey = no data (R6). Scale 0 to the smallest of 10, 15, 20, 25, 30, 40, 50, 60, 80, 100 that is ≥ 1,08 × the largest daily total; labels "{top} %" and "0" at the right. Under the strip, the completeness row (R6.4). Reference proportions at an 808 px chart width: plot 230 px, strip 54 px. If D1 is missing, the strip and its legend item are not rendered.

**R7.4 ▲ Legend:** dot "Lectura cada {n} minutos" (n = D6 resolution), line "Mediana móvil de {6|12} horas", swatch "Período sin datos", swatches "Alerta" and "Crítico", "Datos recibidos del día (más oscuro = más datos)". The three published limits are named in the right margin of the plot ("Crítico ≥ …", "Condenatorio ≥ …", "Marginal ≥ …").

**R7.5 ▲ Tooltip.** On the plot: timestamp, reading, rolling median at that hour. On the strip: date, "Alerta {x} %", "Crítico {y} %", total, "Datos recibidos {z} %" (or "Sin datos").

**R7.6 Text alternative:** "{señal} en estado {estado}, últimos {n} días. Mediana móvil entre {a} y {b} {uom}. {Frase de disparo, si existe}. Entre {x} % y {y} % del tiempo de cada día fuera del límite. {k} períodos sin datos."

### R8. View *% Fuera del Límite* (**DATA** D1; phase A)

Answers: *how long was the signal out of limit, and how often?*

**R8.1 Headline** (above the chart, left aligned): two figures and a chip.
- "Últimos 7 días": `x` % "del tiempo fuera del límite" (28 px/700).
- "28 días previos": `y` % (28 px/700, `#334155`).
- Chip: "Sube ↑", "Baja ↓" or "Sin cambio" by comparing `x` and `y` at the displayed precision (one decimal). The chip is **neutral grey** (the ETL defines no threshold).
- `x` = total minutes beyond the lowest limit ÷ total valid minutes over the 7 days ending on the latest data day (total over total). `y` is the same over the 28 days before. ▲ Both use `ALL` and do not depend on the window.
- If the last 7 days have no valid minutes: "—" and no chip. If the previous 28 have none: show `x` only, no `y`, no chip.

**R8.2 ▲ Chart: one stacked bar per day** over the window.
- Bar width about 64 % of the day slot. Two segments (R5), Alerta below, Crítico above, separated by a white line. A segment greater than 0 is at least 2 px tall; a zero segment is not drawn.
- Y axis: "% del tiempo evaluado" (title above the axis), 0 at the base, scale as in R7.3 (never below 10 %), 4–6 round ticks labelled "{n} %".
- No-data periods: grey bands with labels over the full height (R6). The completeness row sits under the axis.
- Trigger marker at the exact trigger time inside its day column, plus the pill.
- **Right-margin legend**, worst first: "Crítico ≥ {Condenatorio limit}" with the muted second line "Condenatorio o Crítico"; "Alerta ≥ {Marginal limit}" with "Marginal" (≤ for BELOW; both sides for BOTH, each labelled). Under them: "Barra = Alerta + Crítico".
- X labels as in R7.2.

**R8.3 ▲ Tooltip per day:** date, "Alerta (Marginal) {x} %", "Crítico (Condenatorio o Crítico) {y} %", total, "Datos recibidos {z} %" (or "Sin datos").

**R8.4 ▲ Text alternative:** "Porcentaje del tiempo con datos que {señal} pasó fuera del límite, por día, en todos los estados, últimos {n} días. Casi todos los días entre {a} y {b} %; el {fecha} llega a {c} %, en {Alerta|Crítico}. {k} períodos sin datos."

### R9. ▲ View *Distribución* (**DATA** D6 and D1; phase B)

Answers: *is the signal's usual range moving toward a limit?* A ridgeline of the fixed state's readings.

**R9.1 Rows.** Window 14 → 14 **daily** rows (column header "Día", label dd-mm). Windows 30 / 60 / 90 → ⌊days ÷ 7⌋ weekly rows (4 / 8 / 12), each a block of 7 days ending on the latest data day (not calendar weeks; **OPEN** O6), column header "Semana desde". Oldest row on top, newest at the bottom. A row with no readings in the fixed state is the empty row of §3 with "—" and "0 %" in the right-hand columns; a row with 1–19 readings shows "Pocos datos" and no ridge.

**R9.2 X axis fitted to the operating band.** The range is the 0,5th–99,5th percentile of the window's readings in the fixed state, extended to include the Marginal and Condenatorio limits (and Crítico when it lies within one data span of Condenatorio), plus about 8 % padding; 4–6 round ticks with `uom` at the end of the axis. Readings outside are clipped, and a muted line under the axis states the share ("{x} % de las lecturas queda fuera del rango mostrado"). Non-operating readings no longer stretch the axis.

**R9.3 Row shape.** For each row, a Gaussian density of that row's readings in the fixed state, with **one** bandwidth for all rows (Silverman's rule on all readings in the window), evaluated on a grid of at least 80 points across the x-range. Each row is normalised to unit area and all rows are scaled by the single largest density, so the tallest ridge is **1,3 × the row pitch** with the pitch at least 32 px. A ridge may overlap the row above; newer rows are drawn on top with an opaque fill. The newest row is emphasised (§3).

**R9.4 Zones.** Vertical bands on the failing side (ABOVE right, BELOW left, BOTH both sides), coloured per R5, with boundary lines. Labels "{Nombre} ≥ {valor}" sit above the plot on two staggered rows (Condenatorio on the upper row); the **Crítico label is right-aligned to its line** so it never overlaps the right-hand column headers. No label may overlap another label or a header. The part of each ridge beyond Marginal is Alerta, beyond Condenatorio is Crítico.

**R9.5 Reference.** The first row with data in the window is the reference: its shape is drawn as a dashed outline over every other row, and its median as one vertical dashed line across all rows. The reference row has no outline of its own. Baseline choice: **OPEN** O12.

**R9.6 Drift trail.** Join the medians of the rows with data with a line (diamonds on the baselines, drawn above all ridges) and mark each row's **p95** (p05 for BELOW signals, both for BOTH) with a tick joined by a dotted line.

**R9.7 Right-hand columns.** "% del tiempo fuera del límite": per row, total over total from D1 counts of `ALL` (never from the 10-minute series), one decimal, "—" when the row has no valid minutes. "% de datos recibidos": Σ valid minutes ÷ (1440 × days of the row). The newest row and the rows under `PARTIAL_SHARE` are bold.

**R9.8 Weak rows.** A row whose share of data received is under `PARTIAL_SHARE` gets the lighter fill and dashed outline of §3; legend "Menos de la mitad de los datos de la semana" (del día for daily rows).

**R9.9 Legend:** diamond "Mediana de la semana", tick "Percentil 95 de la semana", dashed outline "Referencia: primera semana con datos (forma y mediana)" ("primer día con datos" with daily rows), swatch "Distribución de las lecturas de la semana", "Parte en Alerta", "Parte en Crítico", "Menos de la mitad de los datos de la semana", "Semana sin datos".

**R9.10 Tooltip per row:** dates, median, p95, central 90 % range (p05–p95 of the readings), "% Alerta / % Crítico", "% de datos recibidos". No trigger marker in this view.

**R9.11 Text alternative:** "Distribución semanal de {señal} en estado {estado}, últimas {n} semanas. La mediana semanal va de {a} a {b} {uom}, respecto de una referencia en {r} {uom}. % del tiempo fuera del límite por semana: {lista}. {k} semanas con menos de la mitad de los datos."

### R10. ▲ Elements removed or replaced

| # | Removed or replaced | Replaced by |
|---|---|---|
| 1 | The "Estado Operativo" control, its options callback, its persistence and the empty state "Sin datos en este estado operativo." | R4 |
| 2 | The two-option window (30 / 90) | R3.4 |
| 3 | The diagonal hatch for days without data in every view (plot, strip, bars, matrix, legend) | R6 |
| 4 | The hollow-circle "Día con pocas horas" marker and its legend | R6.4 completeness row |
| 5 | The three zone colours in bars, strip, matrix, bands and ridge tails | R5 |
| 6 | *Once D6 ships:* the interim daily chart (ribbon, daily dots, 7-day trend, whiskers, "Mostrar mínimo y máximo") and its minutes strip | R7 |
| 7 | *Distribución* as built: tall overlapping rows with one fill, axis over all readings, the right-hand column as the only annotation | R9 |
| 8 | A "Día / Semana" control in *% Fuera del Límite*, if it was built (not part of this requirement) | Daily bars only |

### R11. Investigation: Capstone limits do not resolve (ticket; **not** a UI change)

**Current:** for Capstone, *Tendencia* shows "Límites no disponibles" and no zones; the selector offered only "Todos los estados"; the strip draws zone counts for the same signal (F5). Because the plot needs the limits of the fixed state (*Potencia*), this blocks zones in *Tendencia* and *Distribución* for Capstone.

**Check first and write the cause found in the ticket:**
1. Which distinct `operating_state` values exist per signal in Capstone's `signal_daily` and with how many rows each. Are there rows other than `ALL`?
2. The state names of the minute files (`Estado`, `EstadoMaquina`) against the state names the limits are keyed by (case, accents, spacing). The alerts work says not to guess when a state cannot be matched (`dashboard_changes_addemdum.md` §2).
3. Whether the limits table has rows for the signal **and** for state *Potencia*, and which `limits_version` the signal uses.
4. Known Capstone limit-quality problems: Q14 of `spec_alerts_v2_data_study.md` (CA-92, upper limit 41,8 against a peak of 536) and M17 of `missing_items_pipeline.md` (marginal limit under half the peak in 6,3 % of replay pre-alerts, mostly pressure signals). Check whether this signal is affected.
5. Whether CDA resolves only because its default state is *Operación*.

**Deliverable:** the cause written in the ticket, plus a fix (dashboard lookup or ETL request). **Done when** the zones of *Tendencia* for a Capstone signal appear in state *Potencia*, or the cause is documented as missing ETL data.

### R12. Accessibility, responsive behaviour and i18n

- Every interactive element is a real `<button>`, radio or labelled `<input>`; visible focus outline; text contrast ≥ 4,5:1; state is never conveyed by colour alone; yellow never carries text (§3).
- Switcher: tablist semantics and arrow-key navigation (R3.2). List: radio group (R1.9).
- Target viewport ≥ 1280 px. Below about 1000 px the explorer panes stack. In the group list, below about 720 px of card width the matrix drops under the name block; the status block stays on the right; no horizontal scroll. In the evidence card the badge wraps to its own row when the card is narrow (not drawn at every width in the mockup).
- All new strings through i18n in `es.json` and `en.json` (keys under `telemetry_health.`), Appendix A.

---

## 5. Functional Rules

1. The dashboard never recalculates `health_status`, `review_priority`, `status_reason`, trigger fields, checks or AI texts. Texts from the ETL are displayed as published.
2. The side of a limit (zone position, ≥ / ≤, "sobre / bajo / fuera del") always comes from `direction`.
3. ▲ Missing data is never shown as normal and never as zero: a no-data day is a grey band or cell, a percentage without data is "—", and a no-data day never counts as received data.
4. Percentages are always **total over total** (sum of minutes ÷ sum of valid minutes), never an average of daily or weekly percentages. This holds for zone shares, "Datos recibidos" and the weekly columns.
5. ▲ Zone percentages and counts come from D1 for `ALL`, and "Datos recibidos" from `n_valid`; neither comes from the 10-minute series D6. D6 is used only for readings, the rolling median and the distribution shape.
6. ▲ Percentage figures use `ALL`; charts that draw readings or limits use the fixed state (R4). Limits are never drawn from `ALL`.
7. ▲ "Alerta" and "Crítico" are display groupings of published levels; the dashboard never renames the limits themselves.
8. All three tabs share the same signal and window. Changing the signal keeps the tab (R3.5).
9. The rolling median is computed in the dashboard from D6 and is only a visual smoothing. It must not be presented as the rule's evidence.
10. The list shows urgent signals first and never hides an ABNORMAL or WARNING signal behind a collapse.
11. Tab availability, controls and axis ranges are driven by the data published for the signal and client (operating states, levels, resolution), not by client-specific code.
12. Existing functionality outside the group card, the verdict card's top block and the evidence card must remain unchanged: fleet view, tree, banner, "Por qué", checklist, context tiles, Resumen > General, Oil tables.
13. ◆ D6 is read lazily from the weekly files of `Telemetry_Wide_With_States`, for the selected signal only, filtered by unit, signal columns and the weeks of `LOADED_DAYS`; a whole week is never loaded to draw one signal. The result is cached with a key that changes when a weekly file changes (the manifest `content_sha256` where the files are in a manifest, otherwise file size and modification time). The list, its matrix and the percentage views need only daily rows (D1, D4).

---

## 6. Allowed derivations (reference)

| Derivation | Inputs |
|---|---|
| List membership, order, collapse, "desde hace {n} días" | `signals.health_status`, `trigger_observed_start`, `display_name_es`, client's latest data date |
| ▲ Fixed state | `OPERATING_STATE_PRIORITY` and the published `operating_state` values of the signal |
| ▲ Alerta / Crítico shares, matrix cell (worst zone of the day) | D1 counts of `ALL` (subtract if cumulative; merge Condenatorio and Crítico), `n_valid` |
| ▲ No-data days and periods, "Datos recibidos" (badge, row, weekly column) | `n_valid` of `ALL` ÷ 1440 |
| Headline 7 vs 28 days, weekly % | D1 counts of `ALL`, valid minutes |
| ◆ 10-minute series (D6) | Minute readings of the weekly files in the fixed state: median of the valid readings per 10-minute UTC bucket |
| Rolling median (6 h / 12 h) | D6 readings in the fixed state |
| ▲ Weekly density, medians, p95, reference, clipped share | D6 readings in the fixed state |
| Axis ranges and scales | readings or D1 counts and the limits |

---

## 7. Data dependencies

| ID | Need | Status | If missing |
|---|---|---|---|
| **D1** | Per day, for `operating_state = ALL`, per signal: minutes beyond Marginal, Condenatorio and Crítico (`n_marginal`, `n_condemning`, `n_critical`) plus `n_evaluated`. Present in the alerts inventory. **Still to confirm:** whether the counts are cumulative or exclusive. Needed by the matrix, the strip, *% Fuera del Límite* and the right column of *Distribución*. | Columns present; cumulative / exclusive **to confirm** (O4, O10) | The Alerta / Crítico split is hidden and one colour ("fuera del límite") is drawn until confirmed; no % tab, no strip if the counts are missing; matrix cells grey with "Límites no disponibles" |
| **D2** | Value catalog and scale of `trigger_level`, `trigger_window_kind`, `trigger_fraction`, `trigger_threshold`. | **To confirm** | Generic fallbacks; the list's status line shows the reason text |
| **D3** | Limits per level, direction and **operating state** in `signal_daily` (`marginal_*`, `condemning_*`, `critical_*`, `_above` / `_below`). | Exists. Capstone does not resolve today (R11) | "Límites no disponibles" (R4.5) |
| **D4** | ▲ `n_valid` per day for `ALL` as **valid minutes** (basis of "Datos recibidos", the no-data rule, the weekly column). | Exists; meaning of the denominator **to confirm** (O14) | Badge and completeness row not rendered; no-data bands still use "no row / `n_valid` = 0" |
| **D6** | ◆ **Readings.** The minute rows of `telemetry/silver/{client}/Telemetry_Wide_With_States/Week{WW}Year{YYYY}.parquet`: keys `Unit` and `Fecha`, one column per signal (same names as the V2 signal ids), state columns `Estado` and `EstadoMaquina`. The dashboard reads the weeks of `LOADED_DAYS` (90) for the selected unit and signal only, applies the fixed-state filter and derives the **10-minute series**: one value per 10-minute UTC bucket, the median of the valid readings of the fixed state in it (about 13 000 values per signal for 90 days; up to 129 600 minute rows are read per signal). **No new ETL output.** | Files exist: CDA to 2026-07-18 (316 files), Capstone to 2026-11-30 (170 files), EMIN none. **To confirm:** ISO week numbering, CDA `Fecha` is UTC (Capstone stores the time zone), state names (O11, O15). The 10-minute statistic is O2. | *Tendencia* shows the interim chart (R3.3); *Distribución* hidden; a unit or period without files: "Sin datos de minuto para este período" |

**Known limitation to keep visible.** The trigger rule is evaluated on minute data over a rolling hour. Neither the 10-minute series nor the rolling median can reproduce that hour exactly; the trigger marker, the rule meter and the zone percentages (D1) carry the rule's evidence.

---

## 8. Acceptance Criteria

Tags: **[A]** phase A, **[B]** phase B.

**Group card and list**
- [ ] [A] The group card shows the group header and "Señales del Grupo ({N})" with `m` urgent signals; the signal radio cards are not in the verdict card.
- [ ] [A] For the Capstone group "Temperatura de escape" (18 signals, 4 urgent), the card shows 4 rows and one collapsed line, and the evidence card starts within the first viewport height at 1080 px.
- [ ] [A] Urgent rows are ordered by state, then `trigger_observed_start` ascending, then name; no ABNORMAL or WARNING signal is ever collapsed.
- [ ] [A] Each row has a radio, a glyph, a state chip, "{Estado} desde hace {n} días" (omitted without a start date) and "Límite {nivel} · {fracción} %" (reason text when fields are missing).
- [ ] [A] The matrix has 14 cells ending on the latest data date from the `ALL` rows: Crítico, else Alerta, else green for a valid day with no findings; a no-data day is the grey dash cell and is never green. Its `aria-label` counts "crítico", "alerta", "sin hallazgos" and "sin datos".
- [ ] [A] Expanding the collapsed line shows compact rows in a scrolling box and changes the button text; `aria-expanded` is correct.
- [ ] [A] `m = 0` renders the list expanded; `N ≤ 3` has no collapse; `N = 1` has no list card and the group header sits at the top of the verdict card.
- [ ] [A] Selecting a row updates `telemetry-detail-signal`, the verdict, the evidence and the tiles; default selection on entry is unchanged; the arrow keys change the selection.

**Verdict card and shell**
- [ ] [A] The top of the verdict card reads "Señal seleccionada" and the signal name; headline, paragraph and rule meter are unchanged.
- [ ] [A] The evidence card shows a tablist with the tabs whose data exists, in the order Tendencia, % Fuera del Límite, Distribución; a tab without data is not rendered; the question line and subtitle change with the tab; arrow keys move between tabs.
- [ ] [A] Until D6 exists, *Tendencia* shows the interim chart with the changes of R3.3.
- [ ] [A] Changing signal, group or unit keeps the selected tab and the window.

**Operating state and window**
- [ ] [A] No "Estado Operativo" control exists in any view or client; its callback, persistence and the message "Sin datos en este estado operativo." are gone.
- [ ] [A] *Tendencia* and *Distribución* subtitles name the state in use ("Operación", or "Potencia" for Capstone); the percentage views say "todos los estados".
- [ ] [A] With neither Operación nor Potencia the two limit-drawing views show "No hay lecturas en estado Operación ni Potencia." and no chart; with the state but unresolved limits they draw readings and "Límites no disponibles"; in neither case is a zone drawn from `ALL`.
- [ ] [A] "Ventana" offers 14 / 30 / 60 / 90 Días, default 30, shared by the tabs and persisted; switching never reloads data; with 14 días the x axis is labelled every 2 days.
- [ ] [B] When no reading in the fixed state exists within ±1 h of `trigger_observed_start`, the caption of R4.7 appears and the marker stays.

**Source of the readings** ◆
- [ ] [B] ◆ The readings of *Tendencia* and *Distribución* come from the weekly files of `Telemetry_Wide_With_States` for CDA and Capstone; no ETL output and no V2 `signals_minute` path is used.
- [ ] [B] ◆ A unit or window without weekly files shows "Sin datos de minuto para este período" with the controls visible; a window partly outside coverage draws the covered part and a grey band for the rest.
- [ ] [B] ◆ Selecting a signal reads only the weeks of the window, the rows of the unit and the columns of the signal, time and state; no whole-week load; repeating the same selection hits the cache.
- [ ] [B] ◆ The ticket states the checks of D6 (week numbering, CDA time zone, state-name mapping).

**% Fuera del Límite**
- [ ] [A] The headline shows the last 7 days and the previous 28 days from `ALL`, total over total, with the chip "Sube ↑", "Baja ↓" or "Sin cambio" in neutral grey; "—" and no chip when there are no valid minutes.
- [ ] [A] One stacked bar per day with two segments, Alerta below and Crítico above, in the §3 colours with a white separator; no third colour appears; the axis starts at 0 and never tops out below 10 %.
- [ ] [A] Alerta equals the minutes beyond Marginal and below Condenatorio; Crítico equals the minutes beyond Condenatorio; with two published levels the lower is Alerta and the upper Crítico.
- [ ] [A] The margin legend lists "Crítico ≥ {limit}" / "Condenatorio o Crítico", "Alerta ≥ {limit}" / "Marginal" and "Barra = Alerta + Crítico"; limit labels show up to 3 decimals without trailing zeros.
- [ ] [A] The trigger marker sits at the exact trigger time inside its day; a trigger outside the window shows the caption instead.
- [ ] [A] No hollow-circle partial-day marker and no "Día / Semana" control exist.

**Two colours elsewhere**
- [ ] [A] The strip of the interim chart (minutes) and, in phase B, the strip under *Tendencia* (percent) show Alerta and Crítico only, from `ALL`.
- [ ] [A] The Marginal band is the Alerta tint; the Condenatorio and Crítico bands share the Crítico tint; the three lines keep their published names and values.
- [ ] [B] The parts of a ridge beyond Marginal and beyond Condenatorio are Alerta and Crítico.

**No data and data received**
- [ ] [A] Each period without data is one solid grey band across the plot and the strip (or the plot), with the label of R6.2 by width; there is no hatch anywhere, including strip, bars, matrix and legend.
- [ ] [A] "Datos recibidos" equals Σ valid minutes ÷ (1440 × days) of the window (spot-check one window by hand); it follows the window, appears in the three tabs, and its caption counts the periods and the longest one.
- [ ] [A] The completeness row has one cell per day aligned with the day columns, with opacity proportional to the share received; no-data days are grey with outline.
- [ ] [A] A no-data day is never *sin hallazgos* and never a zero-height bar.

**Tendencia (readings)**
- [ ] [B] The plot shows the individual readings (toggleable) and the rolling median; "Suavizado" switches 6 h / 12 h and redraws the line; the line joins points ≤ 12 h apart and is cut where the gap is larger.
- [ ] [B] The y-range follows R7.2 (about 80,6–94,8 °C for the T_18 sample) and every limit band is at least 4 px high; a far critical limit is clipped and labelled "↑".
- [ ] [B] The strip under the plot shows the daily % per level aligned to the plot, with grey no-data days and the completeness row under it.
- [ ] [B] The interim chart's ribbon, daily dots, whiskers, "Mostrar mínimo y máximo" and minutes strip no longer appear.
- [ ] [B] The trigger marker is at the exact `trigger_observed_start` time and crosses plot and strip; the pill reads "Pre-alerta activada · dd-mm".

**Distribución**
- [ ] [B] 14 días → 14 daily rows; 30 / 60 / 90 → 4 / 8 / 12 weekly rows ending on the latest data day; oldest on top.
- [ ] [B] The x range follows R9.2: for the T_18 sample the operating band uses more than 60 % of the plot width; the share of clipped readings is stated when above 0.
- [ ] [B] The tallest ridge is 1,3 × the pitch and the pitch is at least 32 px; one bandwidth is shared by all rows.
- [ ] [B] The first row with data has no reference outline of its own; every other row shows the dashed reference outline, and one vertical dashed line marks the reference median.
- [ ] [B] The medians are joined by a line and the p95 ticks by a dotted line; for a BELOW signal the ticks are p05.
- [ ] [B] The right-hand columns show "% del tiempo fuera del límite" (`ALL`, total over total, "—" without valid minutes) and "% de datos recibidos"; rows under `PARTIAL_SHARE` have a dashed lighter ridge and bold figures.
- [ ] [B] A row without readings shows the grey "Sin datos" band, "—" and "0 %"; a row with fewer than 20 readings shows "Pocos datos" and no ridge.
- [ ] [B] No limit label overlaps another label or a column header; zones are vertical bands on the failing side.

**Investigation**
- [ ] [A] The ticket for R11 states the cause for Capstone and links the fix or the ETL request; if the fix is made, a Capstone signal shows its zones in *Potencia*.

**Cross-cutting**
- [ ] No percentage is computed as an average of daily or weekly percentages (spot-check one weekly value against the sum of its days' minutes).
- [ ] Every new string exists in `es.json` and `en.json`; `tests/test_i18n.py` passes.
- [ ] All interactive elements are real buttons, radios or labelled inputs with a visible focus style; text contrast ≥ 4,5:1; yellow never carries text; no state is communicated by colour alone.
- [ ] Existing functionality outside the group card, the top of the verdict card and the evidence card is unchanged.
- [ ] The tests of Appendix B are updated or added; the telemetry test files pass and the full suite shows no new failures against the baseline.

---

## 9. Open questions / decisions needed

| ID | Question | Default used in this spec |
|---|---|---|
| O1 | Default tab and persistence. Should *Tendencia* be the default and should the tab persist across signals and units? | Default = first available tab in the order Tendencia, % Fuera del Límite, Distribución; tab and window persist for the session |
| O2 | ◆ **D6:** statistic of the 10-minute series, derived from the minute rows of the weekly files (the source itself is decided, K7). A median hides a spike shorter than the bucket; the strip still shows it from D1. | 10-minute median of the valid readings of the fixed state, 90 days |
| O3 | Rolling window: default 6 h with 12 h selectable, or a fixed value? | 6 h default, 12 h selectable |
| O4 | **D1:** are the zone counts cumulative or exclusive? Do `n_condemning` and `n_critical` exist for every signal's `ALL` rows? | Subtract if cumulative; hide what is missing |
| O5 | "Fuera del límite" with only two limit levels on live data: confirm it means beyond the lower one (now Alerta). | As stated in §3 |
| O6 | *Distribución* blocks: 7 days ending on the latest data day, or calendar weeks (Monday–Sunday)? | Blocks of 7 days ending on the latest data day |
| O7 | Can the ETL publish a rank for signals inside a group? | Order by state, `trigger_observed_start`, name (R1.5) |
| O8 | Capstone limits and operating states (R11). | Investigation ticket |
| O9 | The three context tiles of T_18 showed "—" in the build. Missing data or a bug? | Outside this scope; check separately |
| O10 | The percentage views and the matrix use `operating_state = ALL`. Confirm that the ETL computes the `ALL` counts with the limits that apply to each state. | Use `ALL` |
| O11 | **Fixed state.** Exact `operating_state` values that mean "Operación" and "Potencia" per client, ◆ and the values of the minute files' state columns (`Estado`, `EstadoMaquina`) that match them; confirm the priority (Operación first). | `OPERATING_STATE_PRIORITY = [Operación, Potencia]` matched on the published values; no guessing |
| O12 | **Reference of *Distribución*.** The first row with data of the window (mockup), or the 28 days preceding the window (stable when the window changes; needs those days loaded, so not available for a 90-day window). | First row with data of the window |
| O13 | **Band colours.** Confirm that the limit bands (not only bars, strip and matrix) follow the two-level scheme, so the red of the strip matches the band it comes from. | Yes (R5) |
| O14 | **"Datos recibidos".** Is `n_valid` for `ALL` the count of valid minutes? Is the denominator 1440, and what happens on the days the clocks change? How does it relate to `valid_ratio` of the "Calidad del Dato" tile (same quantity, which period)? | ÷ 1440; tile unchanged |
| ◆ O15 | **Weekly files.** Is the week numbering ISO? Is the CDA `Fecha` (stored without a time zone) UTC? Do the weekly files of the unit exist for the whole `LOADED_DAYS` (CDA files end on 2026-07-18, Capstone on 2026-11-30, EMIN has none)? | Verify on the file contents (minimum and maximum `Fecha`); ticket |

---

## 10. Optional considerations (not mandatory scope)

- **"Formas / Rangos" toggle in *Distribución*:** "Rangos" shows one bar per week (p05–p95, thick p25–p75, median dot). It shows drift most plainly but loses the shape of the distribution. Not selected (K6).
- **Group band ("Comparar con el grupo"), shown in images 05–06.** A checkbox in *Tendencia*, only for groups of three or more signals, that draws a grey band between the minimum and maximum of the *other* signals' rolling medians. It makes a cylinder that pulls away from its siblings obvious. It needs D6 for all signals of the group loaded together. Default off; the mockup shows it on for illustration.
- **Name compression** in the collapsed summary line ("Cilindros 1–6, 8, 10, 12, 14, 15 y 16", as in the mockup). Otherwise a plain list cut with an ellipsis.
- **Zoom to the trigger hour:** a button "Ver la hora del disparo" opening a ±3 h window at native resolution. ◆ With K7 the native-resolution minute rows are available in the weekly files, and the Alertas page already draws that view ("Momento de la alerta", `spec_alerts_telemetry_evidence.md`); the button could open it.
- **Hidden data table** as an alternative to each chart, for assistive technology.
- When limits cannot be resolved, name what is missing in the message (for example "no hay límites para el estado Potencia de la señal {nombre}"), as the oil-limit message does (`dashboard_changes_addemdum.md` §4).
- A threshold and chip for data received (for example "pocos datos") once the ETL defines one.
- A weekly Día / Semana toggle in *% Fuera del Límite* (not designed).

---

## 11. Implementation pointers (non-binding)

| Layer | Likely touch points | What changes |
|---|---|---|
| Data | `src/data/telemetry_health.py` | `OPERATING_STATE_PRIORITY` and a `fixed_state(unit, signal)` helper; ◆ a loader of the `Telemetry_Wide_With_States` weekly files (column and row filters by unit and signal, week selection, UTC window, fixed-state filter, 10-minute median, cache key as in §5 rule 13), **shared with the Alertas page** so the two pages read the same data the same way; loader for the group's daily counts (D1, `ALL`) for all its signals; `nodata_periods(days)` and `data_received(days)` from `n_valid` of `ALL`. Check that the dashboard's data mirror includes the weekly-file path (the V2 `signals_minute` folders are excluded in `src/data/s3_downloader.py`, the wide files are not). |
| Presentation logic (pure) | `dashboard/components/telemetry_health_view.py` | List ordering and collapse, matrix cell codes (two levels, no data), "desde hace {n} días", headline 7 vs 28 days and chip, tab availability, window options, Alerta / Crítico merge, badge text, weak-row rule, Distribución rows (daily for 14, weekly otherwise). Unit-testable without the app. |
| Charts | `dashboard/components/telemetry_health_charts.py` | `build_trend_figure` (Plotly: `Scattergl` for readings, shapes for the two band tints, `make_subplots` with a thin strip row and a completeness row, rolling median with `connectgaps=False`, no-data bands as shapes with one annotation per period, rotated text below 56 px); `build_zone_share_figure` (stacked `Bar`, two traces); `build_distribution_figure` (one filled `Scatter` per row with a vertical offset, zone-coloured tails as extra filled traces clipped at each limit, the reference as a dashed `Scatter` per row, two trail lines, p95 ticks as markers, two right-hand annotation columns, limit labels as annotations). The interim `build_evidence_figure` stays until D6 ships, with the changes of R3.3. No `marker.pattern` hatch anywhere. The rolling-median, y-range and no-data-band helpers are shared with the Alertas page. |
| Layout and callbacks | `dashboard/callbacks/telemetry_callbacks.py`, `dashboard/tabs/tab_telemetry_unit_detail.py` | Group card and verdict card split; `update_evidence` dispatches by tab; store `telemetry-evidence-view`; remove the state control and its options callback; window options 14/30/60/90; badge in the card. The list and matrix can be plain HTML with inline SVG. |
| i18n | `src/i18n/locales/{es,en}.json` | Appendix A strings (`telemetry_health.*`, sorted keys, `indent=1`, `ensure_ascii=False`). |

New ids inside dynamic content (tabs, signal radios, collapse button) go in the dynamic-ids list of `tests/test_w34_callback_registration.py`; the ids of the removed state control come out of it. Callbacks that use `ctx.triggered_id` keep the `_triggered_id()` wrapper.

---

## Appendix A. Copy table

Strings of the base spec and of the existing build (zone names, "Pre-alerta activada · {dd-mm}", the out-of-window caption, "Ventana", "30 Días", "90 Días", "Señales del Grupo ({n})", "Sin pre-alertas activas") are reused unchanged. Strings listed here are new or changed (▲ = changed).

| ES | EN | Note |
|---|---|---|
| Tendencia / % Fuera del Límite / Distribución | Trend / % Out of Limit / Distribution | Tab labels |
| ¿Qué hizo la señal y qué tan cerca estuvo del límite? | What did the signal do and how close did it get to the limit? | Question, Tendencia |
| ¿Cuánto tiempo estuvo fuera del límite y con qué frecuencia? | How long was it out of limit and how often? | Question, % Fuera del Límite |
| ¿El rango habitual de la señal se está corriendo hacia un límite? | Is the signal's usual range moving toward a limit? | Question, Distribución |
| ▲ Lecturas cada {n} minutos en estado {estado} y su mediana móvil frente a los límites de la flota, últimos {d} días | Readings every {n} minutes in state {state} and their rolling median against the fleet limits, last {d} days | Subtitle, Tendencia |
| ▲ Porcentaje del tiempo con datos fuera del límite, por día, en todos los estados, últimos {d} días | Percentage of time with data out of limit, per day, in all states, last {d} days | Subtitle, % Fuera del Límite |
| ▲ Distribución semanal de las lecturas en estado {estado} frente a los límites de la flota, últimas {s} semanas | Weekly distribution of readings in state {state} against the fleet limits, last {s} weeks | Subtitle, Distribución |
| ▲ Distribución diaria de las lecturas en estado {estado} frente a los límites de la flota, últimos 14 días | Daily distribution of readings in state {state} against the fleet limits, last 14 days | Subtitle, Distribución, 14 días |
| ▲ 14 Días / 60 Días | 14 Days / 60 Days | Window control (30 / 90 exist) |
| Suavizado / 6 h / 12 h | Smoothing / 6 h / 12 h | Control |
| Mostrar lecturas individuales | Show individual readings | Checkbox |
| ▲ Alerta / Crítico | Alert / Critical | Two-level labels |
| ▲ Alerta (límite marginal) / Crítico (límite condenatorio o crítico) | Alert (marginal limit) / Critical (condemning or critical limit) | Legend, % view |
| ▲ Condenatorio o Crítico / Marginal | Condemning or Critical / Marginal | Margin sub-labels |
| ▲ Barra = Alerta + Crítico | Bar = Alert + Critical | Margin note |
| Lectura cada {n} minutos | Reading every {n} minutes | Legend |
| Mediana móvil de {n} horas | {n}-hour rolling median | Legend |
| ▲ Datos recibidos | Data received | Badge, row label |
| ▲ {n} período(s) sin datos · el más largo {m} día(s) / sin períodos sin datos | {n} period(s) without data · longest {m} day(s) / no periods without data | Badge caption |
| ▲ Sin datos / {dd-mm} → {dd-mm} · {n} días / Sin datos · {n} días | No data / {dd-mm} → {dd-mm} · {n} days / No data · {n} days | Band labels |
| ▲ Período sin datos | Period without data | Legend |
| ▲ Datos recibidos del día (más oscuro = más datos) | Data received that day (darker = more data) | Legend |
| ▲ % del tiempo fuera del límite, por día · todos los estados | % of time out of limit, per day · all states | Strip title (phase B) |
| ▲ Minutos por día fuera del límite · todos los estados | Minutes per day out of limit · all states | Interim strip title (phase A) |
| % del tiempo evaluado | % of evaluated time | Axis title |
| Últimos 7 días / 28 días previos | Last 7 days / Previous 28 days | Headline |
| del tiempo fuera del límite | of the time out of limit | Headline |
| Sube ↑ / Baja ↓ / Sin cambio | Up ↑ / Down ↓ / No change | Neutral chips |
| ▲ Semana desde / Día | Week from / Day | Distribución column header |
| % del tiempo fuera del límite | % of time out of limit | Column header |
| ▲ % de datos recibidos | % of data received | Column header |
| Mediana de la semana | Weekly median | Legend |
| ▲ Percentil 95 de la semana | Weekly 95th percentile | Legend |
| ▲ Referencia: primera semana con datos (forma y mediana) / primer día con datos | Reference: first week with data (shape and median) / first day with data | Legend |
| Distribución de las lecturas de la semana | Distribution of the week's readings | Legend |
| ▲ Parte en Alerta / Parte en Crítico | Part in Alert / Part in Critical | Legend |
| ▲ Menos de la mitad de los datos de la semana | Less than half of the week's data | Legend |
| ▲ Semana sin datos / Pocos datos | Week without data / Few data | Legend, row text |
| ▲ {x} % de las lecturas queda fuera del rango mostrado | {x} % of readings fall outside the range shown | Axis note |
| ▲ No hay lecturas en estado Operación ni Potencia. | There are no readings in state Operation or Power. | Empty state |
| ▲ No hay lecturas en estado {estado} a la hora de la pre-alerta; puede haberse activado en otro estado. | There are no readings in state {state} at the pre-alert time; it may have triggered in another state. | Caption |
| ▲ Sin datos utilizables en los últimos {n} días | No usable data in the last {n} days | Empty state |
| ◆ Sin datos de minuto para este período | No minute data for this period | Empty state, weekly files do not cover the window |
| Señal seleccionada | Selected signal | Verdict card label |
| {m} fuera de lo normal, más urgentes primero | {m} out of normal, most urgent first | List heading |
| Señal / Estado / Últimos 14 días | Signal / Status / Last 14 days | Column header |
| {Estado} desde hace {n} días / desde hoy | {State} for {n} days / since today | Row line |
| Límite {nivel} · {fracción} % | {Level} limit · {fraction} % | Row status line |
| Peor zona del día: | Worst zone of the day: | Matrix legend |
| ▲ Sin hallazgos / Alerta / Crítico / Sin datos | No findings / Alert / Critical / No data | Matrix legend |
| Ver las otras {n} señales (normales o sin datos) | See the other {n} signals (normal or no data) | Collapse button |
| Ocultar las otras {n} señales (normales o sin datos) | Hide the other {n} signals (normal or no data) | Collapse button |
| Señales del grupo {nombre} | Signals of group {name} | Radio group label |
| ▲ **Cómo leer** (Tendencia): cada punto claro es una lectura en estado {estado}; la línea azul es su mediana móvil de {n} horas. Mientras la línea esté en la zona blanca, la señal es normal. Las zonas de color son los límites de la flota. Las barras de abajo dicen qué parte de cada día, en todos los estados, estuvo fuera del límite (amarillo = Alerta, rojo = Crítico) y captan las excursiones cortas que la mediana móvil suaviza. Las franjas grises son períodos sin datos. | **How to read** (Trend): each light dot is a reading in state {state}; the blue line is its {n}-hour rolling median. While the line stays in the white area, the signal is normal. The coloured zones are the fleet limits. The bars below show how much of each day, in all states, was out of limit (yellow = Alert, red = Critical) and catch the short excursions that the rolling median smooths out. Grey bands are periods without data. | Caption |
| ▲ **Cómo leer** (% Fuera del Límite): cada barra es un día. Su altura es el porcentaje del tiempo con datos que la señal pasó fuera de su límite: amarillo es Alerta (límite marginal) y rojo es Crítico (límite condenatorio o crítico). Las franjas grises son períodos sin datos: no son cero. El eje parte en 0 % y nunca baja de 10 %, para que el ruido normal no parezca un alza. | **How to read** (% Out of Limit): each bar is a day. Its height is the percentage of the time with data that the signal spent out of its limit: yellow is Alert (marginal limit) and red is Critical (condemning or critical limit). Grey bands are periods without data: they are not zero. The axis starts at 0 % and never tops out below 10 %, so normal noise does not look like a rise. | Caption |
| ▲ **Cómo leer** (Distribución): cada fila es una semana y la más baja es la última. La forma muestra en qué valores trabajó la señal en estado {estado}: es más alta donde pasó más tiempo. La línea punteada es la referencia, la primera semana con datos: si la forma se corre a su derecha, la señal se acerca a un límite. El rombo es la mediana de la semana y la marca azul, su percentil 95. La parte coloreada es el tiempo dentro de una zona. Las filas con contorno punteado tienen menos de la mitad de los datos. | **How to read** (Distribution): each row is a week and the lowest is the latest. The shape shows the values the signal worked at in state {state}: it is taller where it spent more time. The dashed line is the reference, the first week with data: if the shape moves to its right, the signal is getting closer to a limit. The diamond is the weekly median and the blue mark its 95th percentile. The coloured part is the time inside a zone. Rows with a dotted outline have less than half of their data. | Caption (ABOVE signal; adapt right/left and p95/p05 for BELOW) |

The strings of the removed controls ("Estado Operativo", its options, "Todos los estados" as an option, "Sin datos en este estado operativo.", "Día con pocas horas" as a legend entry, "Día sin datos") are deleted.

## Appendix B. Tests to update or add

- `tests/test_telemetry_health_unit.py`: list order (state, `trigger_observed_start`, name), collapse rules for `m = 0`, `N ≤ 3`, `N = 1`, selected signal inside the collapsed set; "desde hace {n} días" and "desde hoy"; ▲ matrix cell mapping (Crítico, Alerta, sin hallazgos, sin datos, limits unavailable) from `ALL` rows; text alternative counts.
- `tests/test_telemetry_health_evidence.py`:
  - Tabs and state: tab availability by data (D1 only, D1 + D6, none) and default tab; ▲ fixed-state selection (Operación first, Potencia fallback, neither, state without limits); no fallback to `ALL` for limits; trigger caption when no reading in the fixed state; removal of the state control.
  - Window and scales: ▲ window options and x-label step (14 vs others); bar scale (never below 10 %, step table); limit-label precision ("90,5", "91,442", "93,85").
  - Trend: rolling median (6 h and 12 h, the "less than one hour of readings" skip, gap cut above 12 h, join at ≤ 12 h); y-range rule with a far critical limit and with BELOW and BOTH signals; trigger marker position and out-of-window caption.
  - Percentages: ▲ Alerta / Crítico from cumulative and from exclusive counts, and with two published levels; headline 7 vs 28 days (total over total, "—", chip logic at display precision).
  - No data: ▲ no-data periods (single day, multi-day, window edge, whole window); label thresholds by band width; "Datos recibidos" (total over total, window change, empty window); completeness shares; removal of the hollow marker.
- ◆ Loader of the weekly files (shared with the Alertas page): week-file selection for a window inside one week and across two weeks; row and column filtering (a whole week is never materialised); UTC handling for a tz-aware and a naive `Fecha`; 10-minute median per bucket, empty buckets, fixed-state filter; state-name matching and the no-guess case; a unit or window without files ("Sin datos de minuto para este período"); cache hit and invalidation when a file changes.
- Distribución: ▲ rows by window (14 daily; 30 / 60 / 90 weekly), block boundaries on the latest data day, x-range rule and clipped share, one shared bandwidth, unit area per row before scaling, ridge height 1,3 × pitch, reference choice and its absence on its own row, trails and p95 (p05 for BELOW), weak rows (`PARTIAL_SHARE`), empty row and "Pocos datos", weekly % equals the sum of the row's minutes, "% de datos recibidos", label overlap.
- `tests/telemetry_health_support.py` (shared fixtures): a group of 18 signals with 4 urgent, a group of 1, a group with none urgent, a signal with one operating state; a 10-minute series with an overnight gap; daily zone-count columns for `ALL`; ▲ a 14-day outage at the start, a 3-day and a 1-day outage, a week under half the data, a client with only Potencia, one with neither state; ◆ small weekly-file fixtures (one week, two weeks, a naive and a tz-aware `Fecha`).
- `tests/test_i18n.py` and `tests/test_w34_callback_registration.py`: new keys; dynamic ids added and the state dropdown's ids removed.
- Run: `.venv/bin/python -m pytest -q tests/test_telemetry_health*.py tests/test_unit_detail.py tests/test_w34_callback_registration.py tests/test_i18n.py`, and compare the full suite with the baseline.

## Appendix C. Where the mockup is only illustrative or differs from this document

- **Data:** T_18 (CDA) and CA-81 (Capstone) are synthetic. Outages were injected into the series (T_18: a gap of about two weeks at the start of the 90-day window, a 3-day and a 2-day period and several single days; CA-81: a 2-day period and single days) and the received share per day is made up. The CA-81 limits (420 / 450 / 480 °C) are invented. ◆ The synthetic series stand for the 10-minute values derived from the weekly files (K7).
- **Window in the images:** *Tendencia* and *% Fuera del Límite* are on 30 Días; *Distribución* is on 90 Días (12 weekly rows, the first one empty). The 14-day layout with daily rows is not drawn.
- **Bandwidth** of the ridges in image 03 is Silverman's value for the synthetic series, as specified.
- **Clipped-readings note** under the *Distribución* axis (R9.2) is not drawn: the synthetic series has no readings outside the range.
- **Badge position:** in *Tendencia* at 840 px the badge wraps to its own row; in the other tabs it sits beside the controls.
- **Chip "Buena" on the Calidad del Dato tile** (image 05) implies a threshold the ETL does not define, and the tile's relation with "Datos recibidos" is O14. Implement the context tiles as in the base spec (neutral chips).
- **Group band** ("Comparar con el grupo", images 05–06): optional (§10), shown on in the mockup.
- **Name compression** in the collapsed summary line (images 04–05): optional (§10).
- **Image 04, state B** draws the scrolling box with a stand-in scrollbar.
- **Pixel proportions** (plot 230 px, strip 54 px, row pitch 32 px) are references at an 808–840 px chart width; the Plotly implementation will differ slightly.
- **Mockup fonts** are Inter as a stand-in; use the dashboard's font.
- **Verdict paragraph and checklist text** in image 05 are hand-written; the real texts are the ETL's.

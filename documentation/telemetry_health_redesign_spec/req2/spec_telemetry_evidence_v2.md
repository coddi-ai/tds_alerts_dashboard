# Technical Requirement — Evidence Section v2: Group Signal List and Three-View Evidence Card (Monitoreo: Telemetría › Detalle de Unidad)

| | |
|---|---|
| **Page** | Monitoreo: Telemetría (`/monitoring/telemetry`), tab *Detalle de Unidad*, right pane: signals of the group and evidence |
| **Version / date** | v1.0 · 2026-12-07 |
| **Status** | Ready for implementation in two phases (§4.0). Items marked **OPEN** (§9) need a team decision; items marked **DATA** (§7) depend on the ETL. |
| **Amends** | `spec_telemetry_health_redesign.md` v1.0: **replaces** item 5 of R8 (signal radio cards) and **all of R9** (evidence chart); adds entries to R11. R7 (tree), R10 (context tiles) and everything else stay as specified there. |
| **Companion docs** | `ui_notes_improved.md` v1.0 · *Monitoreo: Telemetría en el dashboard — guía para continuar* (4 Dec 2026) |
| **Mockup** | The PNGs in `images/` (index below). They are the visual reference; this document is the contract. Where they disagree, this document wins (see Appendix C). |

## Package contents

| File | What it shows |
|---|---|
| `images/before_01_signal_list_capstone_current_build.png` | Current build, Capstone: 18 signals as full-width radio rows push the evidence below the fold |
| `images/before_02_evidence_chart_t18_current_build.png` | Current build, T_18 (CDA), 90 days: limit zones are thin slivers at the top of the chart |
| `images/01_evidence_trend.png` | Evidence card, view **Tendencia** (T_18, CDA) |
| `images/02_evidence_percent_out_of_limit.png` | Evidence card, view **% Fuera del Límite** (same signal) |
| `images/03_evidence_distribution.png` | Evidence card, view **Distribución** (same signal, 13 weeks) |
| `images/04_group_signal_list.png` | Group signal list: default (urgent signals only) and expanded (18 signals) |
| `images/05_unit_detail_capstone.png` | Full *Detalle de Unidad* page for CA-81 (Capstone, 1 component) with the new pieces in place |
| `images/06_capstone_evidence_card_closeup.png` | Close-up of the evidence card on the full page (shows the optional group band, §10) |
| `images/07_capstone_group_card_closeup.png` | Close-up of the group card and signal list on the full page |

All data in the mockup images is illustrative. The three views of images 01–03 show **one** synthetic series so they can be compared. The limits drawn for CA-81 are invented (see O8).

---

## 1. Context

### 1.1 What exists today

The team implemented `spec_telemetry_health_redesign.md` v1.0. In *Detalle de Unidad*, the right pane shows a verdict card whose bottom part lists every signal of the selected group as a full-width radio card, and below it the evidence chart (R9): one point per day from `signal_daily` (median dot, p05–p95 ribbon, 7-day trend line, coloured limit zones, trigger marker) with a minutes-per-zone strip underneath.

### 1.2 Problems this change fixes

| # | Problem | Evidence |
|---|---|---|
| E1 | **The signal list does not scale.** A group with 18 signals takes about half the page, 14 of its rows only say "Sin pre-alertas activas", and the evidence is pushed below the fold. | Capstone, *Motor › Temperatura de escape*, 18 rows (`before_01`). |
| E2 | **Only one signal is visible at a time.** The reader cannot tell whether one cylinder fails or the whole bank does without opening each row. | Same: cylinders 7, 9, 11, 13 abnormal and 14 normal look the same until each is read. |
| E3 | **The chart's y-axis is set by the p05–p95 ribbon**, which includes cold starts and idle values, so the limit zones become slivers and the eye goes to the spread instead of the distance to the limit. | T_18 differential oil temperature: ribbon down to 40 °C while the limits are at 90,5 / 91,4 / 93,9 °C (`before_02`). |
| E4 | **The verdict speaks in a rolling hour, the chart in days.** The reader cannot find the trigger hour in the evidence, and short excursions are invisible in a daily median. | Verdict "95 % de una hora móvil, la regla exige 70 %" with no visible crossing. |
| E5 | **One chart answers one question.** The team needs three: what are the values (and how close to the limit), how long was the signal out of limit, and is its usual range drifting toward a limit. | Team request, 2026-12-07. |
| E6 | *Observed in the build, not a design issue:* the Capstone chart shows "Límites no disponibles" and no zones while the verdict says the critical limit was exceeded; its only operating state is "Todos los estados". Also, the three context tiles of T_18 show "—". | See O8 and O9. |

### 1.3 What does NOT change (hard constraints)

All constraints of §1.3 of v1.0 hold. In particular:

- The ETL is the single source of truth: the dashboard never recalculates `health_status`, `status_reason`, trigger fields, checks or AI texts. Allowed display derivations are listed in §6.
- Tree (R7), verdict headline, paragraph and rule meter (R8 items 3–4), context tiles (R10), selection semantics and stores (`telemetry-detail-component`, `-group`, `-signal`, `-groups-expanded`), `unit_filter.restrict_frame`, cache keys keyed by manifest `content_sha256`, `TELEMETRY_HEALTH_ROOT`, i18n mechanism.
- Chart rules that carry over: limit zones on the failing side from `direction`, stepped edges when `limits_version` changes inside the window, far-away critical limit clipped with "↑", `LOADED_DAYS` 90 / `VISIBLE_DAYS` 30, `PARTIAL_SHARE` 0,5, missing is never zero.

### 1.4 Goal

For any signal, the reader answers three questions in seconds without knowing what a percentile is: *What did the signal do and how close did it get?* (Tendencia), *How long was it out of limit, and how often?* (% Fuera del Límite), *Is its usual range moving toward a limit?* (Distribución). For a group with many signals, the reader sees at once which signals fail and whether it is one or many, and the evidence stays on screen.

---

## 2. Summary of the change

| Area | Today (v1.0 as built) | New |
|---|---|---|
| Group signals | Full-width radio card per signal inside the verdict card | Own card: group header + compact list of the urgent signals with a 14-day zone matrix; normal signals collapsed in one line |
| Verdict card | Group header + verdict + meter + signal list | "Señal seleccionada" + verdict + meter (group header and list move to the group card) |
| Evidence card | One daily chart | Three views behind a switcher: **Tendencia**, **% Fuera del Límite**, **Distribución** |
| Trend | Daily median dots + p05–p95 ribbon + 7-day trend | Individual readings (≤ 10 min) in the background + 6 h / 12 h rolling median; axis fitted to the readings |
| Below the trend | Minutes per day inside each zone | % of the day's time inside each zone |
| Whiskers / ribbon / "Mostrar mínimo y máximo" | Present | Removed (the readings replace them) |

---

## 3. Visual and copy foundations (additions to §3 of v1.0)

All of §3 of v1.0 applies (state palette, zone colours §3.3, tokens §3.4, copy §3.5, precision §3.6). Additions:

| Element | Spec |
|---|---|
| Individual reading | Dot ≈ 1 px radius, `#2563eb` at 32 % opacity |
| Rolling median | 2.4 px `#1e3a8a`, with a white halo of 4.6 px at 85 % opacity under it |
| Day without data | Diagonal hatch (45°, 2,5 px `#cbd5e1` lines, 6 px period). On the plot at about 55 % opacity; in strip and bar columns at full strength |
| Strip / bar segments | Zone boundary colours of §3.3 (Marginal `#d97706`, Condenatorio `#ea580c`, Crítico `#dc2626`), stacked bottom to top in that order, 0,7–0,8 px white separator between segments |
| Distribution ridge | Fill `#cddbf5`, stroke `#5b7bc0` 1,1 px. Newest row: fill `#8fb0ee`, stroke `#1e3a8a` 1,7 px. Baseline `#94a3b8` at 50 % |
| Ridge part inside a zone | Zone boundary colour at 92 % opacity |
| Weekly median marker | Diamond about 7 × 8 px, `#0f172a`, 1 px white outline, sitting on the row baseline |
| Matrix cell | 11 × 18 px, radius 2,5 px, 3 px gap. No findings `#bbf7d0`; Marginal `#d97706`; Condenatorio `#ea580c`; Crítico `#dc2626`; no data = hatch |
| Neutral chip | Background `#f1f5f9`, text `#334155` |

**Limit labels** show the limit as published, with the fewest decimals that represent it exactly (up to 3): "90,5", "91,442", "93,85". They do not follow the one-more-decimal rule of §3.6, which is for values.

**"Fuera del límite"** means beyond the lowest limit level that exists for that signal and state (normally Marginal; with only two levels on live data, the lower of them).

**Colour is never the only signal.** Zones are labelled with name and value; each matrix row carries a glyph, a state chip and text; each matrix cell group has a text alternative.

---

## 4. Required Changes

### 4.0 Delivery phases

| Phase | Contains | Needs |
|---|---|---|
| **A** | R1, R2, R3 (card shell; the *Tendencia* tab temporarily shows the v1.0 chart unchanged, see R3.3), R5, R7 (items 1–2), R8 | D1 only (already needed by v1.0) |
| **B** | R4 (*Tendencia* v2, replaces the interim chart), R6 (*Distribución*), R7 (items 3–4) | D6 (new ETL output) |

Each phase can ship on its own. In phase A the card has two tabs, *Tendencia* (interim v1.0 chart) and *% Fuera del Límite*; the default is *Tendencia* (R3.3, **OPEN** O1).

### R1. Group card and signal list (replaces item 5 of R8 and the group header of R8)

New card in the right pane, above the verdict card. Right-pane order becomes: group card (R1) → verdict card (R2) → evidence card (R3–R6) → context tiles (v1.0 R10).

**R1.1 Group header** (moved from R8): muted line "Grupo funcional del {Componente}"; group name (22 px/600) with its status chip; then "{N} señal(es), {m} fuera de lo normal · {prioridad en minúscula}" (existing wording), where `m = n_signals_abnormal + n_signals_warning`.

**R1.2 List heading:** "Señales del Grupo ({N})", a count chip with `m`, and "{m} fuera de lo normal, más urgentes primero".

**R1.3 Column header row** (11,5 px/600, muted): *Señal* · *{first date}* … *Últimos 14 días* … *{last date}* (dd-mm) · *Estado*.

**R1.4 Row** (a labelled radio option; selected = border `#1d4ed8` 1,5 px on `#eff6ff`, others border `#e2e8f0`). Grid columns: radio · state glyph · name block · matrix · status block. Content:
- Name block: `display_name_es` (14 px; 600 when selected) and below it, muted 12 px, "{Estado} desde hace {n} días" computed from `trigger_observed_start` to the client's latest data date ("desde hoy" when n = 0). Omit the line when `trigger_observed_start` is null.
- Matrix: R1.6.
- Status block: the state chip, and below it "Límite {nivel} · {fracción} %" using `trigger_level` and `trigger_fraction` (integer percent). If either is missing, show the signal's existing reason text instead. The element's `title` carries the existing signal reason text (e.g. "Sobre el límite crítico el 53 % de una hora móvil; la regla exige 53 %").

**R1.5 Order.** Only signals with `health_status` ABNORMAL or WARNING are listed in the urgent part, ordered by state (Anormal before Advertencia), then `trigger_observed_start` ascending (longest running first), then `display_name_es`. The dashboard does not rank beyond this (**OPEN** O7 asks whether the ETL can publish a rank).

**R1.6 Matrix: "Peor zona del día", last 14 days.** One cell per calendar day, ending on the client's latest data date, from the signal's `signal_daily` rows with `operating_state = ALL` (it does not follow the evidence card's *Estado Operativo*). For each day:
- worst zone with minutes > 0: Crítico, else Condenatorio, else Marginal (counts from D1);
- valid day (`n_valid` > 0) with no minutes in any zone: *sin hallazgos* (green);
- no rows or `n_valid` = 0: *sin datos* (hatch);
- limits or zone counts unavailable for that signal: hatch with the tooltip "Límites no disponibles" (missing is never shown as normal).
The `<svg>` has `role="img"` and a label such as "Últimos 14 días, peor zona de cada día: 4 crítico, 3 condenatorio, 6 marginal, 1 sin hallazgos". A one-line legend sits under the list: "Peor zona del día:" + the five cell styles.

**R1.7 Normal signals collapse.** All signals that are not ABNORMAL or WARNING (normal, no data, not on unit, not evaluated) are hidden behind one dashed button under the urgent rows: "Ver las otras {n} señales (normales o sin datos)", with a muted second line listing their `display_name_es` separated by " · " and cut with an ellipsis after two lines (name compression such as "Cilindros 1–6" is optional, §10). It has `aria-expanded`.
- **Expanded:** the button text becomes "Ocultar las otras {n} señales (normales o sin datos)". The hidden signals appear as compact single-line rows (same columns; right text "Sin pre-alertas activas" for NORMAL, the existing reason text otherwise; glyph per state) in a box that scrolls inside the card (about six rows tall). The urgent rows stay above, outside the scroll area.
- Collapsed state is the default.

**R1.8 Small and empty cases.**
- `m = 0` (no urgent signal): the list renders already expanded.
- `N ≤ 3`: no collapse; all rows render at normal size.
- `N = 1`: the list card is not rendered; the group header (R1.1) renders at the top of the verdict card instead.
- If the selected signal is in the collapsed set, it stays visible under the urgent rows while collapsed.

**R1.9 Selection.** The list is a radio group (`role="radiogroup"` with an accessible name "Señales del grupo {nombre}"); arrow keys move the selection natively. Selecting a row writes `telemetry-detail-signal` and updates the verdict card, the evidence card and the context tiles. Default selection on entry is unchanged (`dominant_signal_id`).

### R2. Verdict card (amends R8)

Remove from the verdict card: the "Grupo funcional del…" line, the group name with its chip and counts, and the "Señales del Grupo" radio group (all now in R1). The top of the card becomes a 12 px uppercase label "Señal seleccionada" and the signal's `display_name_es` (16 px/600). Headline table, paragraph and rule meter are **unchanged** from R8. For an `N = 1` group, see R1.8.

### R3. Evidence card shell and view switcher (replaces the header and controls of R9)

**R3.1** Card title unchanged: "Evidencia · {display_name_es}".

**R3.2 View switcher.** Directly under the title: a segmented control with three tabs (icon 16 px + label), `role="tablist"`, each button `role="tab"` with `aria-selected`: **Tendencia** (trend icon), **% Fuera del Límite** (bars icon), **Distribución** (ridge icon). Selected: fill `#1d4ed8`, white text, weight 600. Unselected: white, border `#cbd5e1`. Minimum height 40 px. To its right, one muted line (13 px `#334155`) that states the question the tab answers (Appendix A). Below it, a subtitle line (12 px muted) per tab. Left/Right arrow keys move between tabs; the panel has `role="tabpanel"` labelled by its tab.

**R3.3 Which tabs exist and which is the default.**
- A tab is rendered only when its data exists for the signal (never rendered disabled or with an error): *Tendencia* needs D6 (until D6 ships, the interim chart below stands in and needs only the v1.0 daily data); *% Fuera del Límite* needs D1; *Distribución* needs D6 and D1.
- The default is the first available tab in the order Tendencia, % Fuera del Límite, Distribución. If none is available, show the v1.0 empty state.
- **Interim (phase A):** until D6 is available, the *Tendencia* tab renders the v1.0 chart (R9 of v1.0) unchanged, including its legend, caption and "Mostrar mínimo y máximo" checkbox, and the tab is labelled "Tendencia". This fallback is removed when D6 ships (R7). In phase A the default tab is therefore *Tendencia* (interim chart) unless the team decides otherwise (**OPEN** O1).

**R3.4 Controls row** (one row, under the subtitle):
- "Estado Operativo": as in v1.0 R9 (segmented when ≤ 4 options, otherwise a select; default "Operación"); **hidden when the signal has a single operating state** (as in Capstone, "Todos los estados").
- "Ventana": segmented "30 Días" / "90 Días", shared by all three tabs.
- Tab-specific controls (R4 and R5).

**R3.5 Persistence.** The selected tab, window and operating state persist while the user changes signal, group or unit in the session (new store `telemetry-evidence-view` for the tab; the operating state resets only when the new signal does not offer it). **OPEN** O1.

**R3.6 Elements shared by the three tabs**
- Limit zones, drawn per v1.0 R9 item 1 (side from `direction`; only existing levels; stepped edges; zone labels with name and value, nudged ≥ 16 px apart where labels sit in a margin).
- Trigger marker and pill "Pre-alerta activada · {dd-mm}" (dashed line `#0f172a` 1,4 px 4/3; column shaded `rgba(15,23,42,.06)`); out-of-window caption "La pre-alerta se activó el {dd-mm-aaaa}, fuera de la ventana visible." *Distribución* has no trigger marker.
- Days without data are hatched, never empty.
- Legend row under the chart and a "**Cómo leer:**" caption per tab (Appendix A).
- Generated text alternative for the chart (R4–R6 give the template).
- Empty and degraded states keep the controls visible: "Sin datos en este estado operativo."; "Sin datos utilizables desde el {fecha}" (from `data_last_seen_at`); "Límites no disponibles" (draw the readings or bars without zones; for *% Fuera del Límite* and *Distribución* the zone percentages cannot be shown, so show "Límites no disponibles" in place of the chart).

### R4. View *Tendencia* (**DATA** D6; phase B)

Answers: *what did the signal do and how close did it get?*

**R4.1 Plot, back to front**
1. Limit zones (R3.6).
2. Days without data: hatched column over the full plot height.
3. Trigger-day column shading.
4. **Individual readings:** one dot per D6 row in the visible window, §3 style, clipped at the plot edge when outside the y-range. Checkbox "Mostrar lecturas individuales", on by default. Draw them as one trace (a WebGL scatter), not one shape per point.
5. **Rolling median:** window 6 h by default, selectable 6 h / 12 h with a segmented control "Suavizado". It is evaluated at every full hour that has data: median of the readings in (hour − window, hour]; the hour is skipped when the interval holds less than one hour's worth of readings. Consecutive points are joined while they are ≤ 12 h apart (an overnight stop does not break the line); a larger gap cuts the line. The median is computed in the dashboard from D6; it is a display smoothing, not a decision.
6. Trigger marker: dashed line at the exact `trigger_observed_start` time, crossing the plot and the strip, plus the pill.

**R4.2 Axes**
- Y: unit (`uom`) above the axis, 4–6 round ticks. The range is the 0,5th–99,5th percentile of the visible readings, extended to include the Marginal and Condenatorio limits, with about 8 % padding. The Crítico limit is included only when it lies within one data span (p99,5 − p0,5) of the Condenatorio limit; otherwise its band is clipped at the plot edge with the label "Crítico ≥ {valor} ↑". Readings outside the range are clipped at the edge. For BELOW signals the rule is mirrored.
- X: continuous time over the visible window, the day columns aligned with the strip; a label (dd-mm) every 7 days and on the last day (bold).

**R4.3 Strip under the plot: "% del tiempo dentro de cada zona, por día"** (replaces "Minutos por día dentro de cada zona"; **DATA** D1). One column per day aligned with the plot. Stacked bar per day with the **exclusive** share of the day's valid minutes in Marginal (bottom), Condenatorio, Crítico (top). Column background `#f1f5f9`; empty column = valid day with nothing found; hatched = no data. Scale 0 to the smallest of 10, 15, 20, 25, 30, 40, 50, 60, 80, 100 that is ≥ 1,08 × the largest daily total; labels "{top} %" and "0" at the right. Reference proportions at an 808 px chart width: plot 230 px, strip 54 px. The strip follows the selected *Estado Operativo*. If D1 is missing the strip and its legend item are not rendered.

**R4.4 Legend:** dot "Lectura cada {n} minutos" (n = D6 resolution), line "Mediana móvil de {6|12} horas", hatch "Día sin datos", swatch "Barras: % del tiempo del día dentro de cada zona".

**R4.5 Tooltip.** On the plot: timestamp, reading, rolling median at that hour. On the strip: date, % in each zone and total, "Día con pocas horas ({n_valid} de {habitual})" when partial. Numbers follow §3.6.

**R4.6 Text alternative:** "{señal}, últimos {n} días. Mediana móvil entre {a} y {b} {uom}. {Frase de disparo, si existe}. Entre {x} % y {y} % del tiempo de cada día dentro de las zonas."

### R5. View *% Fuera del Límite* (**DATA** D1; phase A)

Answers: *how long was the signal out of limit, and how often?*

**R5.1 Headline** (above the chart, left aligned): two figures and a chip.
- "Últimos 7 días": `x` % "del tiempo fuera del límite" (28 px/700).
- "28 días previos": `y` % (28 px/700, `#334155`).
- Chip: "Sube ↑", "Baja ↓" or "Sin cambio" by comparing `x` and `y` at the displayed precision (one decimal). The chip is **neutral grey** (no severity colour; the ETL defines no threshold, O3 of v1.0).
- `x` = total minutes beyond the lowest limit ÷ total valid minutes over the 7 days ending on the latest data day (total over total, not an average of daily percentages). `y` is the same over the 28 days before. Both respect *Estado Operativo*.
- If the last 7 days have no valid minutes: "—" and no chip. If the previous 28 have none: show `x` only, no `y`, no chip.

**R5.2 Chart: one stacked bar per day** over the visible window.
- Bar width about 64 % of the day slot. Segments exclusive per zone (§3), bottom to top Marginal, Condenatorio, Crítico, separated by a white line. A segment greater than 0 is at least 2 px tall; a zero segment is not drawn.
- Y axis: "% del tiempo evaluado" (title above the axis), 0 at the base, scale as in R4.3 (never below 10 %), 4–6 round ticks labelled "{n} %".
- No-data days: hatched column over the full height. **Partial days** (`n_valid` below `PARTIAL_SHARE` × the usual): the bar is drawn and a hollow circle (7 px, white fill, `#2563eb` 1,6 px stroke) sits under the axis; legend "Día con pocas horas".
- Trigger marker at the exact trigger time inside its day column, plus the pill.
- Right margin legend, worst to mildest: "Crítico ≥ {valor}", "Condenatorio ≥ {valor}", "Marginal ≥ {valor}" (≤ for BELOW; both sides for BOTH, each labelled).
- X labels as in R4.2.

**R5.3 Tooltip per day:** date, % Marginal / Condenatorio / Crítico, total, valid minutes, partial note.

**R5.4 Text alternative:** "Porcentaje del tiempo con datos que {señal} pasó dentro de cada zona, por día, últimos {n} días. Casi todos los días entre {a} y {b} %; el {fecha} llega a {c} %, en la zona {nivel}. {k} días sin datos."

### R6. View *Distribución* (**DATA** D6 and D1; phase B)

Answers: *is the signal's usual range moving toward a limit?* A weekly ridgeline.

**R6.1 Rows.** One row per block of 7 days ending on the latest data day (not calendar weeks): rows = ⌊window days ÷ 7⌋ (30 Días → 4 rows, 90 Días → 12). Oldest row on top, newest at the bottom. A row without any reading shows its label, the text "Sin datos" in the plot area and a hatched baseline.

**R6.2 Row shape.** For each row, a Gaussian density of that block's readings (selected *Estado Operativo*), with **one** bandwidth for all rows (Silverman's rule on all readings in the window) so shapes are comparable, evaluated on a grid of at least 80 points across the x-range. Each row is normalised to unit area and all rows are scaled by the single largest density, so the tallest ridge is 2,1 × the row pitch (reference pitch 27 px). A ridge may overlap the row above; newer rows are drawn on top with an opaque fill. Newest row emphasised (§3).

**R6.3 X axis and zones.** Values on x with `uom` at the end of the axis, 4–6 round ticks. Range rule as R4.2 applied to all readings of the window. Zones are **vertical** bands on the failing side (ABOVE right, BELOW left, BOTH both sides) with boundary lines; labels "{Nombre} ≥ {valor}" sit above the plot on **two staggered rows** (Condenatorio on the upper row) so they never collide. The part of each ridge that lies beyond a limit is filled with that zone's boundary colour (§3).

**R6.4 Row annotations.** Left: week start date (dd-mm; newest row bold); column header "Semana desde". A diamond on each baseline at the block's median. Right column "% del tiempo fuera del límite": per block, total over total, from D1 counts (not from the 10-minute series), one decimal, "—" when the block has no valid minutes; newest row bold.

**R6.5 Tooltip per row:** block dates, median, central 90 % range (p05–p95 of the readings), % per zone. No trigger marker in this view.

**R6.6 Text alternative:** "Distribución semanal de {señal}, últimas {n} semanas. La mediana semanal va de {a} a {b} {uom}. % del tiempo fuera del límite por semana: {lista}."

**R6.7 Legend:** diamond "Mediana de la semana", swatch "Distribución de las lecturas de la semana", zone swatch "Parte dentro de una zona".

### R7. Elements removed or replaced (adds to R11 of v1.0)

1. The "Señales del Grupo" radio cards inside the verdict card → R1.
2. The group header block inside the verdict card → R1.1.
3. *Once D6 ships:* the v1.0 daily chart (p05–p95 ribbon, daily median dots, 7-day trend of daily medians, min–max whiskers and the checkbox "Mostrar mínimo y máximo") → R4.
4. *Once D6 ships (together with item 3):* the "Minutos por día dentro de cada zona" strip → the "% del tiempo dentro de cada zona, por día" strip (R4.3). Percent replaces minutes so days with different operating hours are comparable. Until then the interim v1.0 chart keeps its minutes strip.

### R8. Accessibility, responsive behaviour and i18n

- Every interactive element is a real `<button>`, radio or labelled `<input>`; visible focus outline; text contrast ≥ 4.5:1; state is never conveyed by colour alone.
- Switcher: tablist semantics and arrow-key navigation (R3.2). List: radio group (R1.9).
- Target viewport ≥ 1280 px (as v1.0). Below about 1000 px the explorer panes stack (v1.0 R7). In the group list, below about 720 px of card width the matrix drops under the name block; the status block stays on the right; no horizontal scroll. (Not drawn in the mockup.)
- All new strings through i18n in `es.json` and `en.json` (keys under `telemetry_health.`), Appendix A.

---

## 5. Functional Rules

1. The dashboard never recalculates `health_status`, `review_priority`, `status_reason`, trigger fields, checks or AI texts. Texts from the ETL are displayed as published.
2. The side of a limit (zone position, ≥ / ≤, "sobre / bajo / fuera del") always comes from `direction`.
3. Missing data is never shown as normal and never as zero: no-data days are hatched in every view; a zone percentage without data is "—".
4. Percentages are always **total over total** (sum of minutes in the zone ÷ sum of valid minutes), never an average of daily or weekly percentages.
5. Zone percentages and counts come from D1 (minute-level counts published by the ETL), never from the 10-minute series D6. D6 is used only for readings, the rolling median and the distribution shape.
6. All three tabs share the same signal, window and operating state. Changing the signal keeps the tab (R3.5).
7. The rolling median is computed in the dashboard from D6 and is only a visual smoothing. It must not be presented as the rule's evidence.
8. The list shows urgent signals first and never hides an ABNORMAL or WARNING signal behind a collapse.
9. Tab availability, controls and axis ranges are driven by the data published for the signal and client (operating states, levels, resolution), not by client-specific code.
10. Existing functionality outside the group card, the verdict card's top block and the evidence card must remain unchanged: fleet view, tree, banner, "Por qué", checklist, context tiles, Resumen > General, Oil tables.
11. D6 is loaded lazily, for the selected signal only, and cached with the existing manifest `content_sha256` key. The list and its matrix need only D1 (daily rows) for all signals of the selected group.

---

## 6. Allowed derivations (reference)

| Derivation | Inputs |
|---|---|
| List membership, order, collapse, "desde hace {n} días" | `signals.health_status`, `trigger_observed_start`, `display_name_es`, client's latest data date |
| Matrix cell (worst zone of the day) | D1 daily counts per signal, `n_valid` |
| Rolling median (6 h / 12 h) | D6 readings |
| Weekly density, medians, p05–p95 | D6 readings |
| Exclusive zone share per day, headline 7 vs 28 days, weekly % | D1 counts (subtract if cumulative), valid minutes |
| Axis ranges and scales | readings or D1 counts and the limits |

---

## 7. Data dependencies (ETL / contracts)

| ID | Need | Status | If missing |
|---|---|---|---|
| **D1** | Per day, per operating state (including `ALL`), per signal: minutes beyond Marginal, Condenatorio and Crítico, plus valid minutes. `signal_daily` already has `n_marginal` and `n_evaluated` (used by the Alerts V2 *Tendencia*); condemning and critical counts and rows per operating state are **not confirmed**. If counts are cumulative, the dashboard subtracts. Needed by the matrix, the strip, *% Fuera del Límite* and the right column of *Distribución*. | **To confirm** with the ETL team (`telemetry_contracts.md` §4.9–4.13). Same item as D1 of v1.0, now with a wider use. | No % tab, no strip, matrix cells hatched ("Límites no disponibles"), *Distribución* hidden. |
| **D6** (new) | A series per unit and signal at 10-minute resolution or finer for `LOADED_DAYS` (90): `unit`, `signal_id`, `ts` (UTC, bucket start), `value`, `operating_state`. Same partitioning, manifest and cache key as `signal_daily`. About 13 000 rows per signal for 90 days. | **New ETL output** (downsample of the minute data). Bucket statistic and native resolution: **OPEN** O2. | *Tendencia* shows the v1.0 chart (R3.3); *Distribución* hidden. |
| **D2** | Value catalog and scale of `trigger_level`, `trigger_window_kind`, `trigger_fraction`, `trigger_threshold`. | **To confirm** (same as v1.0). | Generic fallbacks as in v1.0 R8; the list's status line shows the reason text. |
| **D3** | Limits per level and direction in `signal_daily` (`marginal_*`, `condemning_*`, `critical_*`, `_above` / `_below`). | Exists. For Capstone the limits do not resolve today (O8). | "Límites no disponibles" (R3.6). |
| **D4** | `n_valid` per day (partial-day rule). | Exists. | — |

**Known limitation to keep visible.** The trigger rule is evaluated on minute data over a rolling hour. Neither the 10-minute series nor the rolling median can reproduce that hour exactly; the trigger marker, the rule meter and the zone percentages (D1) carry the rule's evidence.

---

## 8. Acceptance Criteria

Tags: **[A]** phase A, **[B]** phase B.

**Group card and list**
- [ ] [A] The group card shows the group header and "Señales del Grupo ({N})" with `m` urgent signals; the signal radio cards are gone from the verdict card.
- [ ] [A] For the Capstone group "Temperatura de escape" (18 signals, 4 urgent), the card shows 4 rows and one collapsed line, and the evidence card starts within the first viewport height at 1080 px.
- [ ] [A] Urgent rows are ordered by state, then `trigger_observed_start` ascending, then name; no ABNORMAL or WARNING signal is ever collapsed.
- [ ] [A] Each row has a radio, a glyph, a state chip, "{Estado} desde hace {n} días" (omitted without a start date) and "Límite {nivel} · {fracción} %" (reason text when fields are missing).
- [ ] [A] The matrix has 14 cells ending on the latest data date, with the worst zone per day (Crítico > Condenatorio > Marginal), green for valid days with no findings, hatch for no data, and a text alternative with the counts.
- [ ] [A] Expanding the collapsed line shows compact rows in a scrolling box and changes the button text; `aria-expanded` is correct.
- [ ] [A] `m = 0` renders the list expanded; `N ≤ 3` has no collapse; `N = 1` has no list card and the group header sits at the top of the verdict card.
- [ ] [A] Selecting a row updates `telemetry-detail-signal`, the verdict, the evidence and the tiles; default selection on entry is unchanged; the arrow keys change the selection.

**Verdict card**
- [ ] [A] The top of the card reads "Señal seleccionada" and the signal name; headline, paragraph and rule meter are unchanged.

**Evidence card shell**
- [ ] [A] The card shows a tablist with the tabs whose data exists, in the order Tendencia, % Fuera del Límite, Distribución; a tab without data is not rendered.
- [ ] [A] The question line and subtitle change with the tab; arrow keys move between tabs.
- [ ] [A] "Estado Operativo" is hidden when the signal has one operating state; "Ventana" (30 / 90 Días) is shared by all tabs.
- [ ] [A] Changing signal, group or unit keeps the selected tab, window and (when available) operating state.
- [ ] [A] Until D6 exists, the *Tendencia* tab shows the v1.0 chart unchanged.
- [ ] [A] Empty and degraded states appear for no rows in a state, no usable data and unresolved limits, with the controls visible.

**% Fuera del Límite**
- [ ] [A] The headline shows the last 7 days and the previous 28 days as total over total, with the chip "Sube ↑", "Baja ↓" or "Sin cambio" in neutral grey; "—" and no chip when there are no valid minutes.
- [ ] [A] One stacked bar per day, segments exclusive and ordered Marginal, Condenatorio, Crítico, with a white separator; axis starts at 0 and never tops out below 10 %.
- [ ] [A] No-data days are hatched; partial days keep their bar and show the hollow marker; the legend lists both.
- [ ] [A] The trigger marker sits at the exact trigger time inside its day; a trigger outside the window shows the caption instead.
- [ ] [A] The legend lists the zones with limits (≥ for ABOVE, ≤ for BELOW); limit labels show up to 3 decimals without trailing zeros.

**Tendencia v2**
- [ ] [B] The plot shows the individual readings (toggleable) and the rolling median; "Suavizado" switches 6 h / 12 h and redraws the line.
- [ ] [B] The line joins points ≤ 12 h apart and is cut where the gap is larger.
- [ ] [B] The y-range follows R4.2: with the T_18 data the Marginal, Condenatorio and Crítico zones each occupy at least 8 % of the plot height; a far critical limit is clipped and labelled "↑".
- [ ] [B] The strip under the plot shows the daily % per zone aligned to the plot, with hatched no-data days.
- [ ] [B] The v1.0 ribbon, daily dots, whiskers and "Mostrar mínimo y máximo" no longer appear.
- [ ] [B] The trigger marker is at the exact `trigger_observed_start` time and crosses plot and strip; the pill reads "Pre-alerta activada · dd-mm".

**Distribución**
- [ ] [B] The view shows ⌊window ÷ 7⌋ weekly rows ending on the latest data day, oldest on top, with one shared bandwidth; the tallest ridge is 2,1 × the row pitch.
- [ ] [B] Zones are vertical bands on the failing side; the part of a ridge beyond a limit takes the zone colour; limit labels do not overlap.
- [ ] [B] Each row has its median diamond and a right-hand "% del tiempo fuera del límite" taken from D1 counts; "—" when there are no valid minutes.
- [ ] [B] A week without readings shows "Sin datos" and no ridge.

**Cross-cutting**
- [ ] No percentage is computed as an average of daily or weekly percentages (spot-check one weekly value against the sum of its days' minutes).
- [ ] Every new string exists in `es.json` and `en.json`; `tests/test_i18n.py` passes.
- [ ] All interactive elements are real buttons, radios or labelled inputs with a visible focus style; text contrast ≥ 4.5:1; no state is communicated by colour alone.
- [ ] Existing functionality outside the group card, the top of the verdict card and the evidence card is unchanged.
- [ ] The tests of Appendix B are updated or added; the telemetry test files pass and the full suite shows no new failures against the baseline.

---

## 9. Open questions / decisions needed

| ID | Question | Default used in this spec |
|---|---|---|
| O1 | Default tab and persistence. Should *Tendencia* be the default and should the tab persist across signals and units? | Default = first available tab in the order Tendencia, % Fuera del Límite, Distribución; tab persists for the session |
| O2 | **D6:** resolution and statistic of the series. Native sampling of the minute data? 10-minute median or another statistic (a median hides a spike shorter than the bucket; the strip still shows it from D1)? Is 90 days available? | 10-minute median, 90 days |
| O3 | Rolling window: default 6 h with 12 h selectable, or a fixed value? | 6 h default, 12 h selectable |
| O4 | **D1:** do condemning and critical counts exist per day and operating state (including `ALL`)? Cumulative or exclusive? | Subtract if cumulative; hide what is missing |
| O5 | "Fuera del límite" with only two limit levels on live data: confirm it means beyond the lower one. | As stated in §3 |
| O6 | *Distribución* rows: blocks of 7 days ending on the latest data day, or calendar weeks (Monday–Sunday)? | Blocks of 7 days ending on the latest data day |
| O7 | Can the ETL publish a rank for signals inside a group? | Order by state, `trigger_observed_start`, name (R1.5) |
| O8 | Why do the limits of the Capstone signal not resolve ("Límites no disponibles") when the verdict says the critical limit was exceeded, and why does it offer only "Todos los estados"? This blocks zones in every view for that client. | Draw readings or bars without zones where limits are missing |
| O9 | The three context tiles of T_18 show "—" in the current build. Missing data or a bug? | Outside this scope; check separately |
| O10 | The matrix uses `operating_state = ALL` and ignores *Estado Operativo*. Confirm that the ETL computes the `ALL` counts with the limits that apply to each state. | Use `ALL` |

---

## 10. Optional considerations (not mandatory scope)

- **Group band ("Comparar con el grupo"), shown in image 05/06.** A checkbox in *Tendencia*, only for groups of three or more signals, that draws a grey band between the minimum and maximum of the *other* signals' rolling medians. It makes a cylinder that pulls away from its siblings obvious. It needs D6 for all signals of the group loaded together. Default off. The mockup shows it on for illustration.
- **Día / Semana toggle** in *% Fuera del Límite* (the mockup shows the control with "Día" selected). Ship daily only; weekly bars are not designed.
- **Name compression** in the collapsed summary line ("Cilindros 1–6, 8, 10, 12, 14, 15 y 16", as in the mockup). Otherwise a plain list cut with an ellipsis.
- **Zoom to the trigger hour:** a button "Ver la hora del disparo" opening a ±3 h window at native resolution, reusing the Alerts "Ventana de la alerta" pattern.
- **Hidden data table** as an alternative to each chart, for assistive technology.

---

## 11. Implementation pointers (non-binding)

| Layer | Likely touch points | What changes |
|---|---|---|
| Data | `src/data/telemetry_health.py` | Lazy loader for D6 (selected signal, cached by manifest `content_sha256`); loader for the group's daily counts (D1) for all its signals. |
| Presentation logic (pure) | `dashboard/components/telemetry_health_view.py` | List ordering and collapse, matrix cells, "desde hace {n} días", headline 7 vs 28 days and chip, tab availability. Unit-testable without the app. |
| Charts | `dashboard/components/telemetry_health_charts.py` | `build_trend_figure` (Plotly: `Scattergl` for readings, shapes for zones, `make_subplots` with a thin strip row, rolling median with `connectgaps=False`), `build_zone_share_figure` (stacked `Bar`, `marker.pattern` for no-data days), `build_distribution_figure` (one filled `Scatter` per row with a vertical offset; the zone-coloured tails as extra filled traces clipped at each limit; limit labels as annotations). `build_evidence_figure` stays as the interim *Tendencia* until D6 ships. |
| Layout and callbacks | `dashboard/callbacks/telemetry_callbacks.py`, `dashboard/tabs/tab_telemetry_unit_detail.py` | Split `render_group_evidence` into group card + verdict; `update_evidence` dispatches by tab; new store `telemetry-evidence-view`. Keep the existing store chain. The list and matrix can be plain HTML with inline SVG. |
| i18n | `src/i18n/locales/{es,en}.json` | Appendix A strings (`telemetry_health.*`, sorted keys, `indent=1`, `ensure_ascii=False`). |

New ids inside dynamic content (tabs, signal radios, collapse button) go in the dynamic-ids list of `tests/test_w34_callback_registration.py`. Callbacks that use `ctx.triggered_id` keep the `_triggered_id()` wrapper.

---

## Appendix A. Copy table (new or changed strings)

| ES | EN | Note |
|---|---|---|
| Tendencia / % Fuera del Límite / Distribución | Trend / % Out of Limit / Distribution | Tab labels |
| ¿Qué hizo la señal y qué tan cerca estuvo del límite? | What did the signal do and how close did it get to the limit? | Question, Tendencia |
| ¿Cuánto tiempo estuvo fuera del límite y con qué frecuencia? | How long was it out of limit and how often? | Question, % Fuera del Límite |
| ¿El rango habitual de la señal se está corriendo hacia un límite? | Is the signal's usual range moving toward a limit? | Question, Distribución |
| Lecturas cada {n} minutos y su mediana móvil frente a los límites de la flota, últimos {d} días | Readings every {n} minutes and their rolling median against the fleet limits, last {d} days | Subtitle, Tendencia |
| Porcentaje del tiempo con datos dentro de cada zona de límite, por día, últimos {d} días | Percentage of time with data inside each limit zone, per day, last {d} days | Subtitle, % Fuera del Límite |
| Distribución semanal de las lecturas frente a los límites de la flota, últimas {s} semanas | Weekly distribution of readings against the fleet limits, last {s} weeks | Subtitle, Distribución |
| Suavizado / 6 h / 12 h | Smoothing / 6 h / 12 h | Control |
| Mostrar lecturas individuales | Show individual readings | Checkbox |
| Lectura cada {n} minutos | Reading every {n} minutes | Legend |
| Mediana móvil de {n} horas | {n}-hour rolling median | Legend |
| Día sin datos | Day with no data | Legend |
| Día con pocas horas | Day with few hours | Legend (exists) |
| Barras: % del tiempo del día dentro de cada zona | Bars: % of the day's time inside each zone | Legend |
| % del tiempo dentro de cada zona, por día | % of time inside each zone, per day | Strip title |
| % del tiempo evaluado | % of evaluated time | Axis title |
| Últimos 7 días / 28 días previos | Last 7 days / Previous 28 days | Headline |
| del tiempo fuera del límite | of the time out of limit | Headline |
| Sube ↑ / Baja ↓ / Sin cambio | Up ↑ / Down ↓ / No change | Neutral chips |
| Semana desde | Week from | Column header |
| % del tiempo fuera del límite | % of time out of limit | Column header |
| Mediana de la semana | Weekly median | Legend |
| Distribución de las lecturas de la semana | Distribution of the week's readings | Legend |
| Parte dentro de una zona | Part inside a zone | Legend |
| Sin datos (in a row) | No data | Distribución, empty week |
| Señal seleccionada | Selected signal | Verdict card label |
| {m} fuera de lo normal, más urgentes primero | {m} out of normal, most urgent first | List heading |
| Señal / Estado / Últimos 14 días | Signal / Status / Last 14 days | Column header |
| {Estado} desde hace {n} días / desde hoy | {State} for {n} days / since today | Row line |
| Límite {nivel} · {fracción} % | {Level} limit · {fraction} % | Row status line |
| Peor zona del día: | Worst zone of the day: | Matrix legend |
| Sin hallazgos | No findings | Matrix legend |
| Ver las otras {n} señales (normales o sin datos) | See the other {n} signals (normal or no data) | Collapse button |
| Ocultar las otras {n} señales (normales o sin datos) | Hide the other {n} signals (normal or no data) | Collapse button |
| Señales del grupo {nombre} | Signals of group {name} | Radio group label |
| **Cómo leer** (Tendencia): cada punto claro es una lectura; la línea azul es su mediana móvil de {n} horas. Mientras la línea esté en la zona blanca, la señal es normal. Las zonas de color son los límites de la flota. Las barras de abajo dicen qué parte de cada día pasó dentro de ellas y captan las excursiones cortas que la mediana móvil suaviza. | **How to read** (Trend): each light dot is a reading; the blue line is its {n}-hour rolling median. While the line stays in the white area, the signal is normal. The coloured zones are the fleet limits. The bars below show how much of each day was spent inside them and catch the short excursions that the rolling median smooths out. | Caption |
| **Cómo leer** (% Fuera del Límite): cada barra es un día. Su altura es el porcentaje del tiempo con datos que la señal pasó fuera de su límite y el color dice cuán lejos llegó. Los días rayados no tienen datos: no son cero. El eje parte en 0 % y nunca baja de 10 %, para que el ruido normal no parezca un alza. | **How to read** (% Out of Limit): each bar is a day. Its height is the percentage of the time with data that the signal spent out of its limit, and the colour shows how far it went. Hatched days have no data: they are not zero. The axis starts at 0 % and never tops out below 10 %, so normal noise does not look like a rise. | Caption |
| **Cómo leer** (Distribución): cada fila es una semana y la más baja es la última. La forma muestra en qué valores trabajó la señal: es más alta donde pasó más tiempo. Si la forma se corre hacia la derecha, la señal se acerca a un límite. La parte coloreada es el tiempo que estuvo dentro de una zona. | **How to read** (Distribution): each row is a week and the lowest is the latest. The shape shows the values the signal worked at: it is taller where it spent more time. If the shape moves to the right, the signal is getting closer to a limit. The coloured part is the time it spent inside a zone. | Caption (ABOVE signal; adapt "derecha/right" to "izquierda/left" for BELOW) |

Strings already in v1.0 (zone names, "Pre-alerta activada · {dd-mm}", out-of-window caption, empty states, "Estado Operativo", "Ventana", "30 Días", "90 Días", "Señales del Grupo ({n})", "Sin pre-alertas activas") are reused unchanged.

## Appendix B. Tests to update or add

- `tests/test_telemetry_health_unit.py`: list order (state, `trigger_observed_start`, name), collapse rules for `m = 0`, `N ≤ 3`, `N = 1`, selected signal inside the collapsed set; "desde hace {n} días" and "desde hoy"; matrix cell mapping (Crítico > Condenatorio > Marginal, valid with no findings, no data, limits unavailable); text alternative counts.
- `tests/test_telemetry_health_evidence.py`: tab availability by data (D1 only, D1 + D6, none) and default tab; rolling median (window 6 h and 12 h, the "less than one hour of readings" skip, gap cut above 12 h, join at ≤ 12 h); y-range rule with a far critical limit and with BELOW and BOTH signals; exclusive zone share from cumulative and from exclusive counts; headline 7 vs 28 days (total over total, "—", chip logic at display precision); bar scale (never below 10 %, step table); partial and no-data days; trigger marker position and out-of-window caption; limit-label precision ("90,5", "91,442", "93,85").
- Distribution: row count for 30 and 90 days, block boundaries on the latest data day, unit area per row before scaling, shared bandwidth, weekly % equals the sum of the block's minutes, empty week.
- `tests/telemetry_health_support.py` (shared fixtures): a group of 18 signals with 4 urgent, a group of 1, a group with none urgent, a signal with one operating state, a 10-minute series with an overnight gap and a missing day, and daily zone-minute columns.
- `tests/test_i18n.py` and `tests/test_w34_callback_registration.py`: new keys and dynamic ids.
- Run: `.venv/bin/python -m pytest -q tests/test_telemetry_health*.py tests/test_unit_detail.py tests/test_w34_callback_registration.py tests/test_i18n.py`, and compare the full suite with the baseline.

## Appendix C. Where the mockup is only illustrative or differs from this document

- **Data:** T_18 (CDA) and CA-81 (Capstone) are synthetic. The series for images 01–03 is one 91-day series so the three views can be compared. The Capstone limits (420 / 450 / 480 °C) are invented.
- **Distribución rows:** image 03 shows 13 weeks (91 days of synthetic data); the specification gives ⌊90 ÷ 7⌋ = 12 rows for "90 Días".
- **Window control in image 03** is on "90 Días" while images 01–02 are on "30 Días" to show each view in its natural use; the window is shared in the implementation (R3.4).
- **Group band** (images 05–06): optional (§10), shown on in the mockup.
- **Día / Semana control** in image 02: optional (§10); ship daily only.
- **Name compression** in the collapsed summary line (images 04–05): optional (§10).
- **Bandwidth** of the ridge density in image 03 is a fixed 0,85 °C; the specification asks for one shared bandwidth by Silverman's rule (R6.2).
- **Pixel proportions** (plot 230 px, strip 54 px, row pitch 27 px) are references at an 808 px chart width; the Plotly implementation will differ slightly.
- **Mockup fonts** are Inter as a stand-in; use the dashboard's font.
- **Collapse button copy** (images 04–05) reads "Ver las otras 14 señales (dentro de lo normal)"; use the text of R1.7 / Appendix A, because the hidden set also includes signals with no data, not on unit or not evaluated.
- **Image 04, state B** draws the scrolling box with a stand-in scrollbar.
- **Chip "Buena" on the Calidad del Dato tile** (image 05) implies a threshold that does not exist (O3 of v1.0); implement the neutral tile of v1.0 R10 instead. The same applies to the neutral chip colours in the context tiles.
- **Verdict paragraph and checklist text** in image 05 are hand-written; the real texts are the ETL's.
- **Operating-state control:** images 01–03 show it with three options for illustration; image 05 hides it because Capstone has one state (R3.4).

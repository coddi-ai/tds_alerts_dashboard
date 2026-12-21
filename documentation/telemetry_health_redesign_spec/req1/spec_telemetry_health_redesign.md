# Technical Requirement — Telemetry Health View Redesign (Monitoreo: Telemetría)

| | |
|---|---|
| **Page** | Monitoreo: Telemetría (`/monitoring/telemetry`), tabs *Vista de Flota* and *Detalle de Unidad* |
| **Version / date** | v1.0 · 2026-12-06 |
| **Status** | Ready for implementation. Items marked **OPEN** (§9) need a team decision; items marked **DATA** (§7) depend on the ETL. |
| **Companion docs** | *Monitoreo: Telemetría en el dashboard — guía para continuar* (4 Dec 2026) · `ui_notes_improved.md` v1.0 · `ui_notes.md` v2.1.1 |
| **Mockup** | The PNGs in `images/` (index below). They are the visual reference; this document is the contract. Where they disagree, this document wins (see Appendix C for the known differences). |

## Package contents

| File | What it shows |
|---|---|
| `images/01_fleet_cda.png` | *Vista de Flota*, CDA: 6 components, feed paused, 11 units |
| `images/02_fleet_capstone.png` | *Vista de Flota*, Capstone: 1 component, 50 units |
| `images/03_unit_detail_t11.png` | *Detalle de Unidad*, unit T_11 (CDA): banner, checklist, component tree, verdict, chart, context tiles |
| `images/04_evidence_chart_four_cases.png` | The evidence chart in four situations: no findings, single crossing, sustained drift, fails-downward signal |
| `images/05_evidence_chart_closeup.png` | Close-up of the evidence chart card (R9) |
| `images/06_component_tree_closeup.png` | Close-up of the component/group tree (R7) |

All data in the images is illustrative. Names, states and counts on the fleet views and for T_11 come from screenshots of the current dashboard; the chart series are synthetic.

---

## 1. Context

### 1.1 What exists today

*Monitoreo: Telemetría* presents the health views that the telemetry ETL publishes (decision D-112). The dashboard does not calculate anything; it reads `health_snapshot/*` and `signal_daily/*` and shows them. The page answers three questions in order: which unit to review first (*Vista de Flota*), why it is in its state (*Detalle de Unidad*), and what supports that (the evidence chart at the end of the detail).

- **Vista de Flota:** four count cards (Revisar ahora, Programar revisión, Vigilar, Sin hallazgos), a raw-code "Estado" dropdown, and one table with one coloured cell per component (columns change per client), then Estado, Prioridad, Lo explica.
- **Detalle de Unidad:** six stacked sections. Four of them are tables that drive the next one through a radio button (Componentes → Grupos funcionales → Señales), and the evidence chart sits at the bottom, usually below the fold.
- **Evidence chart:** one point per day from `signal_daily`: p05–p95 bar, min–max whisker, median dot, 7-day trend line, three dashed limit lines, a pink band on the trigger day and a range-slider minimap, plus four figure cards.

### 1.2 Problems this change fixes

| # | Problem | Evidence |
|---|---|---|
| P1 | The chart does not say whether the signal found something. The rule is evaluated on a *rolling hour* of minute data (e.g. "70 % of an hour above the condemning limit"), but the chart shows daily aggregates, so on the trigger day nothing visibly crosses a limit. | T_11, 16-07: bars end below the limit lines while the status is *Advertencia*. |
| P2 | The three limits are three dashed lines of similar style. They are hard to tell apart, and the critical limit stretches the axis so the data is squashed. | Evidence chart, T_11. |
| P3 | Too many overlapping encodings (bar, whisker, dot, trend, minimap). | Same. |
| P4 | Numbers lose meaning through fixed rounding: "−0,0 kPa vs −0,0 kPa" when the limits are 0,3 / 0,4. | "Frente a la flota" / "Frente a su historia" cards. |
| P5 | "Sin hallazgos" counts units with no data as if they were healthy. In CDA, 7 of the 9 "Sin hallazgos" units are *Sin datos*. | Fleet cards, CDA. |
| P6 | The fleet table wastes width: 6 mostly "Sin datos" coloured cells for CDA; for a one-component client (Capstone) the *Motor* column and *Estado* column are the same thing. | Fleet views, CDA and Capstone. |
| P7 | The unit detail is a long scroll with four stacked drill-down tables and hidden selection state (radio buttons); the chart is far from the choice that drives it. | Detail, T_11. |
| P8 | Visual patterns not allowed by the UI guide: left-border accent card ("Qué revisar" box), dark monospace table cells, status colours with no headroom between "bad" and "worst". | `ui_notes_improved.md` §1.2, §2, §6. |

### 1.3 What does NOT change (hard constraints)

- The ETL is the single source of truth. The dashboard does not recalculate states, priorities, reasons or checks (D-112). Allowed display derivations are listed in §6.
- Two tabs, with their current names: *Vista de Flota* and *Detalle de Unidad*. The evidence stays inside the detail (no third tab).
- Tables read, cache keys, `TELEMETRY_HEALTH_ROOT`, unit filter, AI texts (Spanish only, single AI note), i18n mechanism, Resumen > General integration, *Fuentes de Datos* button.
- Navigation chain and stores: `telemetry-navigation-state` (`unit`, `component`), `telemetry-detail-component`, `telemetry-detail-group`, `telemetry-detail-signal`, `telemetry-detail-groups-expanded`. Selection semantics (clicking a component resets group and signal to the dominant ones, etc.) stay as they are.
- Ordering of units (`sort_fleet`: priority, state, days in state, unit), of components (`COMPONENT_ORDER`), and of groups (`_rank`).
- Existing chart rules: 7-day trend (`TREND_DAYS`), partial day = fewer than `PARTIAL_SHARE` (0,5) of the usual `n_valid`, hollow and out of the trend, trend cut at missing days, 90 days loaded / 30 visible.

### 1.4 Goal

A user opening the page can tell in seconds (a) which units need attention and which merely have no data, (b) for a chosen unit, *what the signal did*, in plain words, with the evidence next to the selection, and (c) for any chart, whether the signal entered a risk zone, without knowing what p05, p95 or "marginal" mean.

---

## 2. Summary of the change

| Area | Today | New |
|---|---|---|
| Fleet summary | 4 passive cards + raw-code dropdown | 5 filter tiles (Sin Datos split from Sin Hallazgos) + unit search |
| Fleet table | One table, all units, a coloured cell per component | "Requieren Atención" table; "Sin Datos" and "Sin Hallazgos" as collapsible lists; glyph cells; columns adapt to the number of components |
| Unit header | Text header | Status banner driven by one status value, 3-tier colour headroom |
| Actions | Plain "Qué revisar" box with left border | Real checklist card |
| Drill-down | 3 stacked tables + radio buttons | Master–detail: component/group tree (left) + evidence workspace (right) |
| Signal explanation | Table + AI text | Verdict headline + rule meter + signal selector |
| Evidence chart | Bars, whiskers, dashed lines, minimap | Coloured limit zones, range ribbon, trend, trigger marker, minutes-per-zone strip, 30/90 toggle |
| Figures | 4 cards | 3 context tiles (the rule card moves into the verdict meter) |

---

## 3. Visual and copy foundations (apply to every item below)

All rules from `ui_notes_improved.md` v1.0 apply: §1.3 colour is never the only signal, §2 no left-border accent cards, §3 gauge-tile pattern (`h-100`, chip + gauge, `tiered=False` for non-severity numbers), §4 one status value drives a banner, §6 real buttons/inputs/labels, §7 copy, §8 tab underline.

### 3.1 State palette and glyphs

Telemetry has four ETL states. They map onto the guide's `STATUS_TIERS` as follows. Note that the ETL word *Anormal* (ABNORMAL) maps to the guide's `critico` colour tier; the guide's `anormal` tier is the orange used for *Advertencia* (WARNING). Add a fourth, neutral tier `sin_datos` to `STATUS_TIERS`.

| ETL `health_status` | Label (ES) | Guide tier | Banner (solid) | Chip bg / text | Glyph (shape differs, not only colour) | Strip colour |
|---|---|---|---|---|---|---|
| `ABNORMAL` | Anormal | `critico` | `#b91c1c`, white text | `#fee2e2` / `#991b1b` | filled red circle with "!" | `#dc2626` |
| `WARNING` | Advertencia | `anormal` | `#c2410c`, white text | `#ffedd5` / `#9a3412` | orange triangle with "!" | `#ea580c` |
| `NORMAL` | Normal | `normal` | white, `#0f172a` text, border `#d1d5db` | `#dcfce7` / `#166534` | green check on light-green circle | `#bbf7d0` |
| `INSUFFICIENT_DATA` | Sin datos | `sin_datos` (new) | `#f1f5f9`, `#0f172a` text, border `#cbd5e1` | `#f1f5f9` / `#475569` | dashed grey circle with dash | `#e2e8f0` |

Glyph spec (24 × 24 viewBox, sizes 14 / 16 / 18 / 20 px) is in the mockup SVG; reproduce the shapes. A glyph used alone has an accessible name (the state label). A glyph inside a chip is decorative.

### 3.2 Priority

Dot (10 px) plus text, never colour alone: Revisar ahora `#dc2626` (bold), Programar `#ea580c`, Vigilar `#2563eb`, Rutina `#94a3b8`. Fleet tiles use matching light tints (see R3).

### 3.3 Chart zone colours (limits, not states)

| Level | Zone fill | Boundary line / strip colour |
|---|---|---|
| Marginal | `#fef3c7` | `#d97706` |
| Condenatorio | `#fed7aa` | `#ea580c` |
| Crítico | `#fecaca` | `#dc2626` |

Zones are always labelled directly (name and value); colour is never the only way to tell them apart.

### 3.4 Layout tokens

Page background `#f4f6fa`; cards white, radius 12 px, shadow `0 1px 2px rgba(15,23,42,.06), 0 2px 6px rgba(15,23,42,.06)`; body text `#0f172a`, secondary `#334155`, muted `#475569` (all ≥ 4.5:1 on white and on the tinted cards); selection / links `#1d4ed8` on `#eff6ff` with border `#bfdbfe`; neutral gauge `#2563eb`. 8 px spacing grid. Numbers use tabular figures. Use the dashboard's font (the mockup uses Inter only as a stand-in).

Fleet table headers keep the current dark header (`#1f2937`, white 12 px/600) so the table stays visually in sync with the Oil `fleet-heatmap-table` (see §9, O5). Cells use the dashboard font, not monospace.

### 3.5 Copy conventions

- UI labels, headers and tile names: Title Case with correct accents ("Qué Revisar", "Evidencia"). Spell out words ("30 Días", not "30d").
- Values that come from the ETL (group and signal names, `display_name_es`, AI texts, component names from i18n) are shown as published, not re-cased.
- Numbers: decimal comma in Spanish, point in English; percentages with a space ("70 %"); real minus sign "−".
- All new strings go through i18n (Appendix A) in both `es.json` and `en.json`.

### 3.6 Number precision rule

Values with units (medians, deltas) are shown with **one more decimal than the finest limit of that signal needs**, capped at 3. Example: limits 0,3 / 0,4 / 0,8 kPa → values with 2 decimals ("−0,01 kPa"); limits 540 / 570 / 620 °C → 1 decimal. Limit labels use the fewest decimals that represent the limit exactly. A value that rounds to zero is shown without a sign ("0,00", never "−0,0").

---

## 4. Required Changes

### R1. Header and feed status — *Vista de Flota*, header
- **Current:** "Datos hasta" and a "Feed pausado" chip; nothing explains the effect on the fleet.
- **Expected:** keep "Datos hasta {fecha}", the chip and *Fuentes de Datos* as they are. When `freshness.feed_status = PAUSED`, show a banner above the tabs on *Vista de Flota* (not on the detail): "El feed de {cliente} está pausado. Los datos llegan hasta el {fecha}; las unidades que dejaron de enviar antes de esa fecha figuran como «Sin datos»." Amber tint (`#fffbeb`, border `#fde68a`, text `#78350f`), pause icon in a rounded-square badge. No banner when the feed is ACTIVE.
- When the client has exactly one component, add "· Componente monitoreado: {componente}" to the page subtitle (see R5).

### R2. Tabs
- Same two tabs and names. The active indicator is a bottom border on the tab label itself (3 px `#1d4ed8`), not a line across the whole bar (`ui_notes_improved.md` §8). Inactive tabs have the same height with a transparent border.

### R3. Fleet summary tiles replace the cards and the "Estado" dropdown
- **Replaces:** the four passive count cards and the raw-code "Estado" dropdown (`update_fleet_overview` filter input).
- **Expected:** five tiles in one row of equal height (`h-100`). Each is a real `<button>` with `aria-pressed`.

| Tile (ES) | Counts units where | Tint (bg / border / number / label) |
|---|---|---|
| Revisar Ahora | `review_priority = IMMEDIATE` | `#fef2f2` / `#fecaca` / `#b91c1c` / `#7f1d1d` |
| Programar Revisión | `review_priority = SCHEDULE` | `#fff7ed` / `#fed7aa` / `#c2410c` / `#7c2d12` |
| Vigilar | `review_priority = WATCH` | `#eff6ff` / `#bfdbfe` / `#1d4ed8` / `#1e3a8a` |
| Sin Hallazgos | `health_status = NORMAL` | `#f0fdf4` / `#bbf7d0` / `#15803d` / `#14532d` |
| Sin Datos | `health_status = INSUFFICIENT_DATA` | `#f8fafc` / `#94a3b8` dashed / `#475569` / `#334155` |

- Content: label, large count (30 px/700), "unidad"/"unidades".
- Behaviour: clicking a tile filters the page to that group; clicking it again clears the filter. One filter at a time. Counts always describe the whole fleet, regardless of the search box.
- Every unit is counted in exactly one tile (precedence: the three priority tiles first, then Sin Hallazgos / Sin Datos). The five counts add up to the total shown in the subtitle.
- **Search:** a labelled input "Buscar Unidad" at the right of the section header. Case-insensitive substring match on `unit_id`, tolerant of `_` vs `-` (reuse the existing T-12 / T_12 matching). With no match: "Ninguna unidad coincide con «{texto}»".

### R4. Fleet sections replace the single table
- **Replaces:** one table with every unit.
- **Expected:** three sections inside the "¿Qué Unidades Revisar Primero?" card (title and subtitle unchanged: "N unidades ordenadas por prioridad de revisión. Una unidad toma el peor estado de sus componentes.").

| Section | Units | Presentation |
|---|---|---|
| **Requieren Atención** (n) | `review_priority` ∈ {IMMEDIATE, SCHEDULE, WATCH} | Always open; table as in R5; order = `sort_fleet`. Subtitle "ordenadas por prioridad, estado y días en el estado". A glyph legend (Anormal / Advertencia / Normal / Sin datos) sits at the right of the section title. |
| **Sin Datos** (n) | `INSUFFICIENT_DATA` | Collapsible (button, `aria-expanded`). Compact table: Unidad · Último Dato (`data_last_seen_at`, dd-mm-aaaa) · Detalle ("Sin datos utilizables"). Subtitle: "Dejaron de enviar datos antes del {Datos hasta}" (singular: "Dejó de enviar datos"). Open by default when n ≤ 10, closed otherwise (design default). |
| **Sin Hallazgos** (n) | `NORMAL` | Collapsible, closed by default. Closed subtitle: "Normal en todos sus componentes: {ids}" when n ≤ 5, otherwise "Normal en todos sus componentes · ver las {n} unidades". Open: compact table Unidad · Estado (Normal chip) · Lo explica ("Sin hallazgos"). |

- A section with 0 units is not rendered. If "Requieren Atención" is empty, show "Ninguna unidad requiere atención." with the Normal glyph.
- With a tile active (R3), only the matching section is shown, open.
- Footnote kept: "Estado según las pre-alertas activas de los últimos 7 días. Haga clic en una fila o en un componente para abrir su detalle."
- Clicking the unit id (a real link/button) or anywhere in the row opens *Detalle de Unidad* with the dominant component; clicking a component glyph opens it with that component (existing `navigate_from_fleet` behaviour).

### R5. "Requieren Atención" table: columns adapt to the client's components
Columns, in order: **Unidad · [component columns] · Estado · Prioridad · Lo explica.** `N` = number of components the client publishes in `health_snapshot/components`, ordered by `COMPONENT_ORDER`.

| N | Component columns |
|---|---|
| 1 | None. The component name appears in the page subtitle (R1) and is dropped from "Lo explica". |
| 2–8 | One narrow column per component (88 px, centred). Header = full component name, wrapped to two lines if needed (no abbreviations). Cell = state glyph (R3.1 shapes) with the tooltip "{Componente}: {Estado}". Normal cells are visually quiet. |
| > 8 | One "Componentes" column that lists only the components that are not Normal as small chips (glyph + name), with "+n" on overflow. |

- **Unidad:** bold link `#1d4ed8`.
- **Estado:** chip (glyph + label). **Prioridad:** dot + text.
- **Lo explica** (replaces today's text): line 1 bold "{Componente} › {Grupo funcional}" (N = 1: only "{Grupo funcional}"); line 2 in link blue "{anormal|advertencia} desde hace N días" (existing wording; "desde hoy" for 0 days); optional line 3, muted: when another component is also out of normal, "{Componente} también en {estado}" (the next most severe), or "+{n} componentes más fuera de lo normal" for two or more others. Source: `components` + `units`.
- Rows have a very light tint by state (ABNORMAL `#fff7f7`, WARNING `#fffaf5`). Wide tables scroll horizontally inside their own box at narrow widths.
- Unit state stays "worst state of its components" (unchanged, comes from the ETL).

### R6. Detalle de Unidad: context bar, status banner, "Por qué" and checklist

**R6.1 Context bar.** A labelled select "Unidad" (existing selector, same options and default) followed by two icon buttons "Unidad anterior a revisar" / "Siguiente unidad a revisar" (aria-labels) and the caption "Unidad {i} de {n} que requieren atención, en orden de revisión". The buttons move through the "Requieren Atención" list in `sort_fleet` order and are disabled at the ends. For a unit outside that list, hide the buttons and the caption. Changing the unit behaves as today.

**R6.2 Status banner.** Replaces the text header. One function (`render_status_banner`, `ui_notes_improved.md` §4) takes a single `health_status` and derives background, text colour and badge from the tier table in §3.1; the three can never drift apart. Content: rounded-square icon badge (white 16 % on solid tiers), unit id (30 px/700), status badge, and the existing subtitle ("{Estado} desde el {fecha} ({n} días) · {priority_reason}"). At the right: "Prioridad" (12 px uppercase label) and the priority name (22 px/700).

**R6.3 "Por Qué Está en {Estado}" card.** Two columns.
- Left: the `analyses` UNIT text (cut at "\nQué revisar", as today) and the single AI note ("Texto redactado por IA a partir de los datos de esta vista. El estado, la prioridad y qué revisar no los decide la IA.") with an info icon.
- Right: **Qué Revisar** card on `#eff6ff` with border `#bfdbfe` (no left-border accent), a rounded-square wrench badge, caption "{n} chequeos, del más urgente al menos". Each check is a real checkbox with a `<label for>`: bold "{Componente} · {Grupo}." followed by the check text (`check_es`). Same selection logic as today (one check per group out of normal, most urgent first, no repeats). Ticking is a client-side visual aid only: not stored, reset on unit change (**OPEN** O4).
- If there are no checks (Normal or Sin datos unit) the right card is not rendered and the text takes the full width. The heading keeps today's wording logic.

### R7. Component and group tree (left pane) replaces the Componentes table and the Grupos funcionales table
- **Layout:** two-column explorer below R6.3. Left pane 340 px, right pane fluid (min 600 px). Below ~1000 px viewport the panes stack, tree first.
- **Level 1, components** (all components of the client, `COMPONENT_ORDER`): row = glyph, name, chip for ABNORMAL/WARNING or a plain muted word ("Normal", "Sin datos") otherwise, and a **30-day strip** from `health_snapshot/components` (30 cells, colours in §3.1, `aria-label` such as "Últimos 30 días: 14 sin datos, 14 normal, 2 advertencia"). The selected component has the info-blue tint and is expanded. Card title "Componentes", subtitle "Estado actual y últimos 30 días ({desde} → {hasta})", and a glyph legend.
- **Level 2, groups** (only under the selected component): groups out of normal first, in the existing order, each row = glyph, `display_name_es`, caption "{n_signals_abnormal + n_signals_warning} de {n_signals_available} señal(es) fuera de lo normal". The remaining groups (normal or no data) sit behind the existing toggle "Ver los otros N grupos (normales o sin datos)" (`telemetry-detail-groups-expanded`); when open they show glyph + name + "Normal" / "Sin datos". The selected group has a white row with a 1.5 px `#1d4ed8` border. A thin vertical guide line indented under the component is allowed (it is a tree guide, not a card accent).
- **Signals** are not tree nodes; they appear in the verdict card (R8).
- **N = 1:** no component list. The card title is the component name, its strip sits under the title, and the groups are listed directly.
- **N > 6 (design default):** components out of normal always visible; the rest collapse behind "Ver los otros {n} componentes (normales o sin datos)" using the same toggle pattern (new store `telemetry-detail-components-expanded`).
- **Selection semantics are unchanged** (see §1.3). Defaults on entry: component from the navigation state or the dominant one, group = `dominant_functional_group`, signal = `dominant_signal_id`.
- Every row is a `<button>`; the selected row has `aria-current="true"`; Tab order follows reading order.

### R8. Verdict card (right pane, top) replaces the group header and the signals table
Elements, top to bottom:
1. Muted line "Grupo funcional del {Componente}".
2. Group name (22 px/600) with its status chip, then "{n} señal(es), {m} fuera de lo normal · {prioridad en minúscula}" (existing wording).
3. **Verdict block** (icon badge + headline + paragraph).
4. **Rule meter** at the right (only when the signal has a trigger).
5. **Señales del Grupo (N):** a radio group; each option is a labelled card: radio, glyph, `display_name_es`, and the signal's "Por qué" reason text (existing `signal_rows` reason). Selected card = info-blue border and tint. This replaces the signals table (Señal · Estado · Por qué · Mediana vs flota); the median comparison moves to the tiles in R10.

**Verdict headline** is composed from the selected signal's published fields (no AI, no recalculation):

| Signal condition | Headline (ES) |
|---|---|
| status WARNING/ABNORMAL, `trigger_level` present, `direction` ABOVE | "La señal superó el límite {nivel}" |
| same, `direction` BELOW | "La señal cayó bajo el límite {nivel}" |
| same, `direction` BOTH | "La señal salió del límite {nivel}" |
| `trigger_level` has a value the dashboard does not know | "La señal activó una pre-alerta" (no level word) |
| NORMAL with `NO_ACTIVE_PRE_ALERTS` | "La señal se mantiene dentro de lo normal" (Normal glyph, no meter) |
| `NOT_ON_UNIT`, `NOT_EVALUATED`, `FLATLINED`, `LOW_VALIDITY` | the existing `reason_*` text for that code (no meter) |

`{nivel}` maps `trigger_level` to "marginal", "condenatorio" or "crítico". Headline colour = the state's chip text colour.

**Paragraph:** the `analyses` SIGNAL text (cut at "\nQué revisar"), unchanged. If there is none, fall back to: "El {dd-mm} a las {hh:mm}, durante {una hora móvil|el día}, la señal estuvo {sobre|bajo|fuera del} límite {nivel} el {fracción} % del tiempo; la regla exige {umbral} %." using `trigger_observed_start`, `trigger_window_kind`, `trigger_fraction`, `trigger_threshold`, with the side taken from `direction`.

**Rule meter** (needs `trigger_fraction` and `trigger_threshold`; follows the gauge pattern of `ui_notes_improved.md` §3):
- Label "Hora Más Crítica" when the window kind is a rolling hour, otherwise "Regla que lo Activó".
- Value = `trigger_fraction` as a percentage (30 px/700) with "del tiempo sobre el límite" (side from `direction`: sobre / bajo / fuera del).
- Track 8 px, fill = the signal's state colour from 0 to the value; a 3 px dark tick at `trigger_threshold`, labelled "Umbral de la regla {umbral} %" under it. Do not print a "100 %" label (it collides with the tick label).
- Chip: "Igual al umbral" if the two percentages are equal after rounding to an integer, otherwise "Sobre el umbral". Caption: "{dd-mm-aaaa} {hh:mm}" from `trigger_observed_start`.

### R9. Evidence chart redesign (right pane, below the verdict)
**Replaces** `build_evidence_figure` output: the p05–p95 bars, the min–max whiskers shown by default, the three dashed limit lines, the pink trigger band and its annotation, and the range-slider minimap. See `images/05_evidence_chart_closeup.png` and `images/04_evidence_chart_four_cases.png`.

**Card header.** "Evidencia · {display_name_es}", subtitle "Mediana diaria frente a los límites de la flota, últimos {30|90} días". Controls on one row:
- "Estado Operativo": segmented buttons when there are 4 options or fewer, otherwise a select. Default "Operación" (existing `update_state_options`). Changing it redraws zones, ribbon, trend, strip and tiles.
- "Ventana": segmented "30 Días" / "90 Días" (`VISIBLE_DAYS` 30, `LOADED_DAYS` 90). This is the only range control.
- Checkbox "Mostrar mínimo y máximo", off by default.

**Top panel, back to front:**
1. **Limit zones.** The risk zone sits on the side where the signal fails (`direction`):
   - ABOVE: Marginal = from the marginal limit up to the condemning limit; Condenatorio = up to the critical limit; Crítico = from the critical limit to the top of the axis.
   - BELOW: the same bands mirrored downward.
   - BOTH: bands on both sides, using the `_above` and `_below` limits.
   - Colours in §3.3, with a 1.25 px boundary line per limit. Draw only the levels that exist for that signal and state (3, or 2 on live data).
   - If the limits change inside the visible window (monthly `limits_version`), draw the bands with stepped edges per day; the right-margin label uses the latest visible day, and the tooltip shows each day's value.
   - **Zone labels** in the right margin: swatch + "{Nombre} {≥|≤} {valor}", vertically centred on the band, nudged apart so they are at least 16 px from each other. If the band is thinner than the label, the label still sits at its centre.
2. **Range ribbon:** one continuous filled area from p05 to p95 (`#9db8e8` at 55 % opacity) per run of consecutive valid days. A single isolated day is a narrow bar. Partial and missing days break the ribbon.
3. **Trend line:** 7-day rolling median of the daily median, 2.4 px `#1e3a8a`, cut where a day is missing or partial (existing rule).
4. **Daily median dots:** r = 2.6 px `#2563eb` with a white outline. Partial days (existing `PARTIAL_SHARE` rule) are hollow (r = 3.4 px, white fill, blue stroke) and are excluded from ribbon and trend.
5. **Min–max whiskers** (only when the checkbox is on): 1 px `#64748b` vertical line from `min` to `max` on valid days.
6. **Trigger marker** at the day of `trigger_observed_start`: dashed vertical line (`#0f172a`, 1.4 px, 4/3 dash) crossing both panels, the day column shaded `rgba(15,23,42,.06)`, and a dark pill above the plot "Pre-alerta activada · {dd-mm}" kept inside the plot width. If that day is outside the visible window, draw no marker and add under the chart: "La pre-alerta se activó el {dd-mm-aaaa}, fuera de la ventana visible."

**Axes.**
- Y: unit (`uom`) above the axis, 4–6 round ticks. The range always contains the ribbon, daily medians (and min/max when shown) plus the Marginal and Condenatorio limits, with about 8 % padding. The Crítico limit is included only when it lies within one data span of the condemning limit; otherwise the Crítico band is clipped at the plot edge and its label reads "Crítico ≥ {valor} ↑". This prevents a far-away critical limit from flattening the data.
- X: one slot per day shared by both panels; a label (dd-mm) every 7 days and on the last day (bold).

**Bottom panel: "Minutos por día dentro de cada zona"** (DATA D1)
- One cell per day, aligned with the top panel. Cell background `#f1f5f9`; an empty cell means "valid day, nothing found".
- Stacked bar per day: exclusive minutes in Marginal (bottom), Condenatorio, Crítico (top), in the strip colours of §3.3.
- Scale from 0 to a round maximum (never below 60), with "{max} min" and "0" labels at the right. Reference proportions: top panel 230 px and strip 54 px high at an 808 px chart width.
- Days with no data are hatched, never empty. Missing is not zero.
- Respects the selected operating state.
- If the data of D1 is not available, do not render this panel or its title, and drop the sentence about it from the caption.

**Legend and caption** under the chart: line "Tendencia (mediana móvil de 7 días)", dot "Mediana del día", ribbon "Rango del día (90 % central)", hollow dot "Día con pocas horas", plus "Mínimo y máximo" when shown. Then: "**Cómo leer:** mientras la línea azul esté en la zona blanca, la señal es normal. Las zonas de color son los límites de la flota; la franja inferior suma los minutos de cada día que la señal pasó dentro de ellas."

**Tooltip per day:** date, Mediana, Rango (p05–p95), Mínimo / Máximo, minutes in Marginal / Condenatorio / Crítico (if D1), "Día con pocas horas ({n_valid} de {habitual})" when partial, and the limits of that day. Numbers follow §3.6.

**Empty and degraded states** (keep the controls visible):
- No `signal_daily` rows for the chosen state: "Sin datos en este estado operativo."
- Signal in INSUFFICIENT_DATA: "Sin datos utilizables desde el {fecha}" using `data_last_seen_at`.
- Limits not resolvable: draw without zones and add "Límites no disponibles".

**Accessibility.** The chart has a generated text alternative: "{señal}, últimos {n} días. Mediana entre {a} y {b} {uom}. {Frase de disparo, si existe}. {Resumen de minutos en zona, si hay}."

### R10. Context tiles replace the four figure cards
Three tiles of equal height (`h-100`) below the chart, using the tile layout of `ui_notes_improved.md` §3 (uppercase 12 px label, optional chip, 28 px value, caption).

| Tile | Value | Sub-label | Caption | Chip |
|---|---|---|---|---|
| **Frente a la Flota** | `p50 − fleet_p50` with sign, §3.6 precision, `uom` | "diferencia de mediana" | "Unidad {p50} {uom} · flota {fleet_p50} {uom} · {fleet_n_units} unidades" | Neutral grey: "Sobre la flota" / "Bajo la flota" / "Igual a la flota" (equal at display precision) |
| **Frente a su Historia** | `delta_vs_baseline` with sign and precision | "sobre sus 28 días previos" | "Mediana previa {own_baseline_p50} {uom}" | Same pattern: "Sobre su historia" / "Bajo su historia" / "Igual a su historia" |
| **Calidad del Dato** | `valid_ratio` as % | "minutos válidos" | "Sin señal plana · límites {limits_version}" ("Señal plana · …" when `is_flatlined`) | None until thresholds exist (**OPEN** O3) |

- The "Regla que lo activó" card is removed; its content now lives in the rule meter (R8).
- Calidad del Dato uses the neutral blue gauge (`tiered = False`): it is not a severity score. The two comparison tiles have no gauge and no severity colour.
- A value must never display as "−0,0".

### R11. Elements removed or replaced (explicit)
The previous behaviour is replaced, not kept in parallel:
1. Four passive priority cards and the raw-code "Estado" dropdown → R3.
2. Single all-units table with coloured cells per component → R4–R5.
3. "Sin hallazgos" lumping Normal and Sin datos → separate tiles and sections.
4. Header text block of the detail → status banner (R6.2).
5. "Qué revisar" box with a left-border accent → checklist card (R6.3).
6. Componentes table with radio selection and Grupos funcionales table → tree (R7).
7. Group header and signals table → verdict card and signal selector (R8).
8. Chart bars, whiskers by default, dashed limit lines, pink band, annotation "día que activó la pre-alerta", range-slider minimap → R9.
9. Four figure cards → three context tiles (R10).

### R12. Accessibility, responsive behaviour and i18n
- Every clickable element is a real `<button>` or `<a href>`; every input has a `<label for>` (`ui_notes_improved.md` §6). Visible focus outline on all of them.
- Text contrast ≥ 4.5:1. State is always conveyed by shape and text as well as colour.
- Target viewport ≥ 1280 px. At narrower widths: tiles wrap (3 + 2), explorer panes stack, wide tables scroll in their own box.
- All strings through i18n in `es.json` and `en.json` (keys under `telemetry_health.`); AI texts and ETL names stay Spanish with the existing English note. Dynamic component keys (`component_{code}`) stay covered by `test_every_label_key_exists_in_both_languages`.

---

## 5. Functional Rules

1. The dashboard never recalculates `health_status`, `review_priority`, `priority_reason`, `status_reason`, checks or analyses. Permitted display derivations: grouping units into tiles/sections by published fields; the 7-day rolling median (existing); exclusive minutes per zone from published counts (D1); signed differences and percentages formatted for display.
2. Missing data is never shown as Normal and never as zero (empty strip cell ≠ hatched strip cell).
3. "Sin Datos" units are never counted or listed under "Sin Hallazgos".
4. The side of a limit (sobre / bajo / fuera del; ≥ / ≤; zone position) always comes from `direction`.
5. A single status value drives the banner background, text and badge.
6. Tile counts always add up to the total number of units; counts do not change with the search text.
7. Component columns, tree level 1 and chart controls are driven by the data published for the client (components, operating states, levels), not by client-specific code.
8. Unit selection, unit filter (`unit_filter.restrict_frame`), cache keys, S3 root handling and `TELEMETRY_HEALTH_ROOT` are untouched.
9. Existing functionality outside *Monitoreo: Telemetría* (Resumen > General telemetry column, Resumen unit card, *Fuentes de Datos*) must remain unchanged.
10. Texts that come from the ETL (AI texts, `check_es`, names) are displayed as published.

---

## 6. Allowed derivations (reference)

| Derivation | Inputs |
|---|---|
| Tile and section membership | `units.review_priority`, `units.health_status` |
| "also in {estado}" / "+n más" lines | `components.status` for the unit |
| Strip cell colours | `components.status` per day |
| Rolling median, partial day | `signal_daily.p50`, `n_valid` (existing logic) |
| Exclusive zone minutes | D1 counts (subtract if cumulative) |
| Signed difference, percentages | `signals.p50`, `fleet_p50`, `own_baseline_p50`/`delta_vs_baseline`, `valid_ratio`, `trigger_fraction`, `trigger_threshold` |

---

## 7. Data dependencies (ETL / contracts)

| ID | Need | Status | If missing |
|---|---|---|---|
| **D1** | Per-day, per-operating-state minutes in each zone in `signal_daily`: minutes beyond Marginal, Condenatorio and Crítico (and minutes evaluated). The alerts spec already uses `n_marginal` and `n_evaluated` from `signal_daily`; the condemning and critical counts, and rows per operating state, are **not confirmed**. If the counts are cumulative ("minutes beyond level"), the dashboard subtracts to get exclusive zone minutes. | **To confirm with the ETL team** (`telemetry_contracts.md` §4.9–4.13) | Do not render the bottom panel (R9). Everything else ships unchanged. |
| **D2** | Value catalog and scale of `trigger_level`, `trigger_window_kind`, and whether `trigger_fraction` / `trigger_threshold` are 0–1 or 0–100. | **To confirm** in the contracts | Unknown `trigger_level` → neutral headline (R8). Rule meter and meter label fall back as described. |
| **D3** | Limits per level and direction in `signal_daily` (`marginal_*`, `condemning_*`, `critical_*`, `_above` / `_below`). | Exists today (used by `LIMITS`) | — |
| **D4** | `n_valid` for the partial-day rule. | Exists | — |
| **D5** | Components per client in `health_snapshot/components`. | Exists (CDA 6, Capstone 1) | — |

**Known limitation to keep visible to the team.** The trigger rule is evaluated on minute data in a rolling window, while `signal_daily` holds daily aggregates. The minutes-per-zone strip is the closest daily proxy, and the rule meter (from `trigger_*`) shows the exact rule evidence. Showing the minute-level window around the trigger would need a published extract, as the alerts "Ventana de la alerta" does; that is outside this requirement (§10).

---

## 8. Acceptance Criteria

**Header and tabs**
- [ ] With `feed_status = PAUSED` the banner of R1 appears on *Vista de Flota* only, with the data date; with ACTIVE no banner.
- [ ] A client with one component shows "Componente monitoreado: {componente}" in the subtitle.
- [ ] The active tab underline spans only the tab label.

**Fleet: tiles, search, sections**
- [ ] Five tiles render at equal height; each is a `<button>` with `aria-pressed`.
- [ ] For the CDA snapshot shown in the mockup (11 units) the tiles read 0 / 1 / 1 / 2 / 7; for the Capstone snapshot (50 units) 2 / 4 / 1 / 42 / 1; in every case the sum equals the unit total.
- [ ] No unit with `INSUFFICIENT_DATA` is counted under Sin Hallazgos or listed in its section.
- [ ] Clicking a tile filters to its section; clicking it again restores all sections; the raw-code "Estado" dropdown no longer exists.
- [ ] The search finds `T-12` when typing `T_12` and vice versa; tile counts do not change while searching; no-match message appears.
- [ ] "Requieren Atención" follows `sort_fleet` order; "Sin Datos" shows the last-data date; "Sin Hallazgos" is closed by default and lists ids as specified.
- [ ] Empty sections are not rendered; an empty attention list shows "Ninguna unidad requiere atención."

**Fleet: table**
- [ ] N = 6 (CDA) shows 6 component columns with full-name headers and glyph cells; N = 1 (Capstone) shows none and "Lo explica" omits the component prefix.
- [ ] With more than 8 components, one "Componentes" column lists only non-normal components.
- [ ] Each state has a distinct glyph shape and a text label in Estado; priority has a dot and text.
- [ ] A unit with a second non-normal component shows the "también en…" or "+n componentes más…" line.
- [ ] Clicking the unit or a component glyph opens the detail with the right component preselected.

**Detail: header area**
- [ ] The banner colour, text and badge come from a single status value; WARNING renders `#c2410c`, ABNORMAL `#b91c1c`, NORMAL quiet white, INSUFFICIENT_DATA neutral grey.
- [ ] Previous / next buttons follow the attention list order and are disabled at the ends; they are hidden for units outside the list.
- [ ] The "Qué Revisar" card is a list of labelled checkboxes with no left-border accent; the AI note appears once on the page.

**Detail: tree and verdict**
- [ ] The Componentes and Grupos tables and radio selection are gone; the tree lists all components, each with a 30-day strip that has a text alternative.
- [ ] Groups out of normal are listed first; the others appear after "Ver los otros N grupos (normales o sin datos)".
- [ ] A client with one component shows no component list.
- [ ] Choosing a component resets group and signal to the dominant ones; choosing a group resets the signal; defaults on entry match §R7.
- [ ] The verdict headline follows the table in R8 for ABOVE, BELOW and BOTH signals and for Normal and no-data signals; the paragraph is the ETL signal text.
- [ ] The rule meter shows the fraction, a tick at the threshold, the label "Umbral de la regla N %", and the chip "Igual al umbral" or "Sobre el umbral"; it is absent when there is no trigger.
- [ ] The signal selector is a radio group; the signals table is gone.

**Evidence chart**
- [ ] Limits are drawn as coloured zones on the failing side of the signal (ABOVE up, BELOW down, BOTH both), each labelled with name and value; only existing levels are drawn.
- [ ] Ribbon, trend and dots follow the existing partial-day and missing-day rules; the trend and ribbon break at gaps.
- [ ] The trigger day shows a dashed marker and the pill "Pre-alerta activada · dd-mm"; no pink band remains; a trigger outside the window shows the caption instead of a marker.
- [ ] A far critical limit does not flatten the data: the band is clipped and labelled with "↑".
- [ ] The range-slider minimap is gone; "30 Días" / "90 Días" switch the window; "Mostrar mínimo y máximo" adds whiskers and is off by default.
- [ ] With D1 available, the minutes strip shows exclusive minutes per zone, aligned to the top panel, with hatched no-data days and a scale of at least 60 min; without D1 the strip and its caption sentence do not appear.
- [ ] Changing "Estado Operativo" redraws zones, series, strip and tiles.
- [ ] Empty states appear for no rows in a state, no usable data, and unresolved limits.
- [ ] The tooltip and the generated text alternative contain the fields listed in R9.

**Context tiles**
- [ ] Three tiles of equal height; no "Regla que lo activó" tile.
- [ ] No value ever renders as "−0,0"; precision follows §3.6 (limits 0,3 / 0,4 → 2 decimals).
- [ ] Calidad del Dato uses the neutral gauge; comparison tiles use neutral chips and no severity colour.

**Cross-cutting**
- [ ] Every new string exists in `es.json` and `en.json`; `tests/test_i18n.py` passes.
- [ ] All interactive elements are real buttons, links or labelled inputs and have a visible focus style.
- [ ] Text contrast ≥ 4.5:1; no state is communicated by colour alone.
- [ ] The Oil `fleet-heatmap-table` is unchanged by this work (see O5), and Resumen > General telemetry column, Resumen unit card and *Fuentes de Datos* behave as before.
- [ ] The tests listed in Appendix B are updated or added; the telemetry test files pass, and the full suite shows no new failures compared with the baseline (the repo already has unrelated failures).

---

## 9. Open questions / decisions needed

| ID | Question | Default used in this spec |
|---|---|---|
| O1 | **D1:** does `signal_daily` have (or can the ETL add) per-day minutes beyond each limit, per operating state? Cumulative or exclusive? | Strip hidden until confirmed |
| O2 | **D2:** exact values of `trigger_level` and `trigger_window_kind`; scale of `trigger_fraction` / `trigger_threshold`. | Generic fallbacks in R8 |
| O3 | Thresholds for "relevant" differences and for "Buena" data quality. The ETL defines none, so the dashboard cannot invent them. | Neutral direction chips; no quality chip |
| O4 | Should checklist ticks persist (per user and unit)? | Not persisted; reset on unit change |
| O5 | The Oil `fleet-heatmap-table` shares header colour, padding, palette and tooltips with this table (`ui_notes_improved.md` §9). Update both together later, or only this one now? | Only this one; dark header kept so they stay in sync |
| O6 | Can a unit have `review_priority = ROUTINE` while `health_status` is WARNING/ABNORMAL? If so, which tile and section? | Not expected; ask the ETL team. If it occurs, list it in "Requieren Atención" and count it under Vigilar |
| O7 | Defaults chosen by design, to be confirmed: "Sin Datos" open when n ≤ 10; component list collapses above 6 components; component column mode switches above 8. | As stated |
| O8 | The 40/70-style severity thresholds of `ui_notes_improved.md` §1.1 do not apply here (states come from the ETL); confirm no tile or chip should use `classify_severity`. | Not used |

---

## 10. Optional considerations (not mandatory scope)

- Deep-linkable state (`unit`, `component`, `group`, `signal` in the URL) so a technician can share a specific evidence view.
- A minute-level window around the trigger (90 min before, 10 after) published by the ETL, reusing the alerts "Ventana de la alerta" pattern, to show the exact rolling-hour evidence.
- A visually hidden data table as an alternative to the chart, for assistive technology.
- Persisting the "Qué Revisar" checklist (O4).
- A 30-day state strip per unit in the fleet table (data already exists in `components`).
- Restyle the Oil `fleet-heatmap-table` in the same pass (O5).
- A fleet-level cross-unit comparison view: not recommended now; the "Frente a la Flota" tile covers the per-signal need.

---

## 11. Implementation pointers (non-binding)

The existing three-layer structure fits the change.

| Layer | File | What changes |
|---|---|---|
| Presentation logic (pure) | `dashboard/components/telemetry_health_view.py` | `fleet_rows` (sections, adaptive columns, "Lo explica" lines), `STATUS_CELL` / `STATUS_SOLID` / `PRIORITY_STYLE` / `STRIP_COLOR` → state palette of §3.1 (shared module, e.g. an extension of `STATUS_TIERS` with `sin_datos`), `component_rows` / `group_rows` for the tree, new verdict and tile helpers (headline, meter, signed values, §3.6 precision). Unit-testable without the app. |
| Chart | `dashboard/components/telemetry_health_charts.py` | `build_evidence_figure`, `y_range`, `partial_days`. With Plotly: a two-row figure with shared x (`make_subplots`, row heights about 80 / 20); zones as shapes per run of identical limits; ribbon as `Scatter(fill="toself")` per run; trend with `connectgaps=False`; trigger line as a shape across both rows; strip as stacked `Bar` with a `marker.pattern` for no-data days; no range slider. |
| Layout and callbacks | `dashboard/callbacks/telemetry_callbacks.py`, `dashboard/tabs/tab_telemetry_fleet.py`, `dashboard/tabs/tab_telemetry_unit_detail.py` | `update_fleet_overview` (tiles, search, sections), `render_components` + `render_groups` → one tree renderer, `render_group_evidence` → verdict card, `update_evidence` → chart and tiles. Keep the store chain intact. |
| Styles | `assets/` (e.g. a `telemetry_health.css`) | Tile, chip, glyph, tree, meter and segmented-control classes. |
| i18n | `src/i18n/locales/{es,en}.json` | Appendix A strings (`telemetry_health.*`, sorted keys, `indent=1`, `ensure_ascii=False`). |

New ids that appear inside dynamic content (tiles, section toggles, tree rows, signal radios, component expander) must be added to the dynamic-ids list in `tests/test_w34_callback_registration.py`. Callbacks that use `ctx.triggered_id` keep the `_triggered_id()` wrapper.

---

## Appendix A. Copy table (new or changed strings)

| ES | EN | Note |
|---|---|---|
| Revisar Ahora / Programar Revisión / Vigilar | Review Now / Schedule Review / Watch | Tile labels |
| Sin Hallazgos / Sin Datos | No Findings / No Data | Tile labels and section titles |
| unidad / unidades | unit / units | Tile count suffix |
| Buscar Unidad | Search Unit | Label |
| Ninguna unidad coincide con «{texto}» | No unit matches “{texto}” | |
| Ninguna unidad requiere atención. | No unit needs attention. | |
| Requieren Atención | Needs Attention | |
| ordenadas por prioridad, estado y días en el estado | sorted by priority, state and days in state | |
| Dejaron de enviar datos antes del {fecha} / Dejó de enviar datos | Stopped sending data before {fecha} / Stopped sending data | |
| Último Dato / Detalle | Last Data / Detail | Column headers |
| Normal en todos sus componentes: {ids} / · ver las {n} unidades | Normal in all components: {ids} / · see the {n} units | |
| Componente monitoreado: {componente} | Monitored component: {componente} | Subtitle, N = 1 |
| El feed de {cliente} está pausado. Los datos llegan hasta el {fecha}; las unidades que dejaron de enviar antes de esa fecha figuran como «Sin datos». | The {cliente} feed is paused. Data runs until {fecha}; units that stopped sending before that date appear as “No data”. | Banner |
| {componente} también en {estado} | {componente} also in {estado} | `estado`: advertencia/anormal ↔ warning/abnormal |
| +{n} componentes más fuera de lo normal | +{n} more components out of normal | |
| Unidad anterior a revisar / Siguiente unidad a revisar | Previous unit to review / Next unit to review | aria-labels |
| Unidad {i} de {n} que requieren atención, en orden de revisión | Unit {i} of {n} needing attention, in review order | |
| {n} chequeos, del más urgente al menos | {n} checks, most urgent first | |
| Estado actual y últimos 30 días ({desde} → {hasta}) | Current state and last 30 days ({desde} → {hasta}) | |
| Ver los otros {n} componentes (normales o sin datos) | See the other {n} components (normal or no data) | New; groups wording already exists |
| {a} de {b} señal(es) fuera de lo normal | {a} of {b} signal(s) out of normal | |
| Grupo funcional del {componente} | Functional group of {componente} | |
| La señal superó el límite {nivel} | The signal exceeded the {nivel} limit | |
| La señal cayó bajo el límite {nivel} | The signal fell below the {nivel} limit | |
| La señal salió del límite {nivel} | The signal went outside the {nivel} limit | |
| La señal activó una pre-alerta | The signal triggered a pre-alert | Fallback |
| La señal se mantiene dentro de lo normal | The signal stays within normal | |
| marginal / condenatorio / crítico | marginal / condemning / critical | `{nivel}` |
| Hora Más Crítica / Regla que lo Activó | Most Critical Hour / Rule That Triggered It | Meter label |
| del tiempo sobre / bajo / fuera del límite | of the time above / below / outside the limit | |
| Umbral de la regla {n} % | Rule threshold {n} % | |
| Igual al umbral / Sobre el umbral | At the threshold / Above the threshold | |
| Señales del Grupo ({n}) | Group Signals ({n}) | Radio-group legend |
| Evidencia · {señal} | Evidence · {señal} | |
| Mediana diaria frente a los límites de la flota, últimos {n} días | Daily median against fleet limits, last {n} days | |
| Estado Operativo / Ventana / 30 Días / 90 Días | Operating State / Window / 30 Days / 90 Days | |
| Mostrar mínimo y máximo | Show minimum and maximum | |
| Marginal / Condenatorio / Crítico | Marginal / Condemning / Critical | Zone names |
| Pre-alerta activada · {dd-mm} | Pre-alert triggered · {dd-mm} | Pill |
| La pre-alerta se activó el {fecha}, fuera de la ventana visible. | The pre-alert triggered on {fecha}, outside the visible window. | |
| Minutos por día dentro de cada zona | Minutes per day inside each zone | |
| Tendencia (mediana móvil de 7 días) / Mediana del día / Rango del día (90 % central) / Día con pocas horas / Mínimo y máximo | Trend (7-day moving median) / Daily median / Daily range (central 90 %) / Day with few hours / Minimum and maximum | Legend |
| Cómo leer: mientras la línea azul esté en la zona blanca, la señal es normal. Las zonas de color son los límites de la flota; la franja inferior suma los minutos de cada día que la señal pasó dentro de ellas. | How to read: while the blue line stays in the white zone, the signal is normal. The coloured zones are the fleet limits; the strip below adds up the minutes each day the signal spent inside them. | Caption |
| Sin datos en este estado operativo. / Sin datos utilizables desde el {fecha} / Límites no disponibles | No data in this operating state. / No usable data since {fecha} / Limits not available | Empty states |
| Frente a la Flota / Frente a su Historia / Calidad del Dato | Against the Fleet / Against Its History / Data Quality | Tile labels |
| diferencia de mediana / sobre sus 28 días previos / minutos válidos | median difference / over its previous 28 days / valid minutes | |
| Sobre / Bajo / Igual a la flota · su historia | Above / Below / Same as the fleet · its history | Chips |

## Appendix B. Tests to update or add

- `tests/telemetry_health_support.py`: add fixtures for a client with 1 component and one with 6; units in each state including INSUFFICIENT_DATA; signals with direction ABOVE, BELOW and BOTH; a partial day and a missing day; a trigger outside the 30-day window; (when D1 is agreed) daily zone-minute columns.
- `tests/test_telemetry_health_fleet.py`: tile counts and the sum invariant, section membership and order, adaptive columns (N = 1, 6, 9), "Lo explica" lines, search, tile filter, navigation to the detail, English strings.
- `tests/test_telemetry_health_unit.py`: banner tier per state, previous/next order, checklist content, tree levels and toggles, N = 1 tree.
- `tests/test_telemetry_health_evidence.py`: verdict headline per direction and reason, meter chip, zones per direction and level count, stepped limits, trigger marker and out-of-window caption, y-range with a far critical limit, strip data and hatching, precision rule and no "−0,0", empty states.
- `tests/test_i18n.py` and `tests/test_w34_callback_registration.py`: new keys and dynamic ids.
- Run: `.venv/bin/python -m pytest -q tests/test_telemetry_health*.py tests/test_unit_detail.py tests/test_w34_callback_registration.py tests/test_i18n.py`, and compare the full suite against the baseline.

## Appendix C. Where the mockup is only illustrative

- Chart series, limits per day and the minutes strip are synthetic; the strip assumes D1.
- The verdict paragraph in `03_unit_detail_t11.png` is hand-written; the real one is the ETL SIGNAL text (R8).
- The chips "Sin diferencia", "Sin cambio" and "Buena" imply thresholds that do not exist (O3); implement the neutral chips of R10 instead.
- The feed banner copy in `01_fleet_cda.png` says "por eso varias unidades figuran como «Sin datos»"; use the text in R1.
- The banner subtitle in `03_unit_detail_t11.png` shows only "criticidad alta"; the real text is the published `priority_reason` (R6.2).
- Operating-state options "Ralentí" and "Todos" are examples; the options come from the data.
- The font is a stand-in; use the dashboard's font. Colours, shapes, spacing and copy are the reference.
- Fleet and unit names, counts and dates for CDA (T_18, T_11, 11 units) and Capstone (CA-xx, 50 units) come from screenshots of the current dashboard.

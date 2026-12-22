# Technical Requirement — Análisis Histórico de Flota redesign

As of 2026-12-01

## Context

Redesign both tabs of Análisis Histórico de Flota (Beta) so they read like the Predictivo section. Keep the scatter plot and leave every score calculation untouched.

**Current behavior**

- **Flota:** a dense text block with the weekly headline, two collapsed explainers, a collapsed "Últimos registros por fuente", a row of four quadrant counts, the "Jackknife de criticidad" scatter, the maintenance-classification notice at the bottom, and a 9-column ranking table where "Nivel actual" is plain text. The scatter's y-axis reaches about 40 while the data stops near 21.
- **Historial por equipo:** a bullet list of recurring groups, three collapsed panels, a 251-row evidence table that repeats identical records (more than 20 consecutive rows of "Control Estabilidad · Anti-Vuelco"), a dot timeline whose x-axis starts at 01-01-2024 although the unit's records start 23-01-2026, and a separate oil table and chart.

**Why change.** Levels have no colour, key explanations are hidden, tables carry the main message and charts waste space.

**Scope.** Presentation only. Puntos de Riesgo, Promedio histórico, the level bands, the `coddi.emin.historical-dashboard.v5` contract and the reader in `src/data/emin_historical.py` stay as they are. Calculations remain in the producer.

**Replacement rule.** Each element listed as replaced below is removed, not kept in parallel. Anything not listed stays unchanged.

**References**

- Visual reference: the [mockup] with two artboards, Flota and Historial por equipo (named `mockup_flota.png` and `mockup_historial_por_equipo.png`). Its Spanish labels are the expected UI copy. Named units, fleet counts and CT-226 records come from the W48 screenshots; other values are illustrative.
- Severity tokens, KPI tile and status banner: `ui_notes_improved.md` v1.0 (§1–§8), which extends `ui_notes.md` v2.1.1.
- Data flow and package contents: `handoff-operativo-datos-historico-emin.md` (cut W48 2026, data to 25-11-2026).

## Required Changes — Global

These changes apply to both tabs.

1. **G1 · Page header**
    - Applies to: the top of the Análisis Histórico de Flota page.
    - Expected: title "Análisis Histórico de Flota" with a "Beta" badge. Subtitle: "Datos hasta el {fecha del corte} · Historial desde el {fecha de inicio} · Semana {YYYY-Www}".
    - The ISO week of the cut replaces today's "Semana en curso" (open decision 8).
2. **G2 · Fuentes de Datos pill**
    - Currently: each tab has a collapsed "Últimos registros por fuente".
    - Expected: one pill "Fuentes de Datos {disponibles}/{total}" at the right of the header, on both tabs. Selecting it shows the content of today's "Últimos registros por fuente" (last record per source).
    - The pill is neutral when every source is available and amber otherwise. Both collapsed panels are removed.
3. **G3 · Data notice**
    - Currently: a yellow notice "Clasificación de mantenciones y detenciones no disponible en este corte." at the bottom of Flota.
    - Expected: the same message as a slim amber banner (`role="status"`) directly under the tabs, on both tabs. It appears only when the loaded cut lacks that classification.
    - Flota appends: "Esas fuentes no suman puntos hasta que exista una clasificación admisible." Historial por equipo appends: "Las detenciones se muestran como evidencia, pero no suman puntos."
4. **G4 · Tabs and navigation**
    - Expected: tabs "Flota" and "Historial por equipo". The active-tab underline spans only the tab label (`ui_notes_improved.md` §8).
    - The "Volver al panorama" button is removed; the "Flota" tab is the way back.
    - Opening a unit from Flota still lands on Historial por equipo with that unit selected.
5. **G5 · Level colours**
    - Expected: one mapping wherever a level appears (tiles, chips, dots, group headers, banner). Colours come from `SEVERITY_TIERS` and `STATUS_TIERS` in `shared/severity.py`; bands are parameters of the classifier, not hard-coded in views.
    - Every colour carries its text label (`ui_notes_improved.md` §1.3).
6. **G6 · Shared components**
    - KPI tiles follow `ui_notes_improved.md` §3 (`render_kpi_gauge_tile`, equal height, classes from `assets/kpi.css`).
    - Left-border accent cards are not used (§2).
    - Every clickable control is a real `<button>` or `<a href>`; every input has a `<label for>` (§6).
    - Spanish accents are correct and headings use Title Case (§7).

**Level mapping (G5)**

| Level | Puntos de Riesgo | Severity tier | Chip (background / text) | Fill | Unit banner tier |
| --- | --- | --- | --- | --- | --- |
| Sin hallazgos | 0 | neutral | #f1f5f9 / #334155 | #94a3b8 | normal |
| Seguimiento | 1–10 | bajo | #dcfce7 / #15803d | #16a34a | normal |
| Alerta | 11–28 | atencion | #fef3c7 / #92400e | #f59e0b | anormal (#c2410c, white text) |
| Crítico | 29 or more | alto | #fee2e2 / #b91c1c | #dc2626 | critico (#b91c1c, white text) |

Mapping four levels onto the three tiers of the guide needs team sign-off (open decision 1).

## Required Changes — Flota Tab

Card order: header, tabs, data notice, Resumen de Condición, Posición en la Flota, Ranking Histórico de la Flota.

1. **F1 · Resumen de Condición card**
    - Replaces: the text block under "Condición desde fuentes · Vista previa", the collapsed "Cómo leer el puntaje y qué fuentes aportaron", "Últimos registros por fuente", "Hallazgos graves nuevos o agravados esta semana", the "Nivel acumulado de la flota" line and the collapsed "Ver otros cambios de condición de la semana".
    - Header: icon, "Resumen de Condición", subtitle "Condición acumulada de los {N} equipos al corte de la semana {YYYY-Www}", and at the right "Último registro: {d MMM yyyy}".
    - Weekly status row: bold line "{n} equipos con un hallazgo grave nuevo o agravado esta semana", then "{k} equipos mantienen nivel crítico · {m} de ellos tuvieron un aumento adverso en este corte." A button "Ver otros cambios de condición" shows today's content of the collapsed panel.
    - Four KPI tiles in this order: Crítico, Alerta, Seguimiento, Sin hallazgos. Each shows the label, a band chip ("29+ puntos", "11–28 puntos", "1–10 puntos", "0 puntos"), the unit count, a proportion bar and the caption "{pct} % de la flota · {N} equipos". Colours follow G5.
    - Band legend, always visible: four segments (0 · Sin hallazgos, 1–10 · Seguimiento, 11–28 · Alerta, 29+ · Crítico) and the existing sentence "Cada condición adversa abierta suma 1, 2 o 3 puntos… no una probabilidad de falla."
    - One collapsible "Cómo se calculan los Puntos de Riesgo y el promedio histórico" with two columns, Puntos de Riesgo and Promedio histórico. It merges today's two explainers; copy as in the mockup, wording to be confirmed with the owner of the score math.
2. **F2 · Posición en la Flota (scatter)**
    - Keep: the scatter, its four quadrants and names (Estables, Mejoraron, Empeoraron, Críticos sostenidos), the 29-point threshold lines, quadrant tints, and the "Mostrar todos los nombres" checkbox.
    - Rename the section from "Jackknife de criticidad" to "Posición en la Flota", with subtitle "Puntaje del corte (horizontal) frente al promedio histórico anterior (vertical). Cada punto es un equipo."
    - Remove the row of four quadrant count tiles. Show each count inside its quadrant label, for example "Empeoraron · 10 equipos".
    - Axes: x = "Puntaje del corte (Puntos de Riesgo)", y = "Promedio histórico anterior". Y maximum = max(29, highest historical average) + 5; x maximum = max(29, highest points) rounded up to leave a margin of at least 5 %. Both quadrant bands stay visible.
    - Dot colour = "Nivel actual" (G5), with a white ring. The tooltip gives unit, level in text, points and historical average.
    - Default labels: only the top 5 units by "Puesto". The checkbox labels all units, as today.
    - Above the chart, four filter buttons (Crítico, Alerta, Seguimiento, Sin hallazgos) with counts and `aria-pressed`. All are on by default; each toggles its dots.
    - Caption under the chart: "Estables y Críticos sostenidos quedan del mismo lado del umbral; Mejoraron y Empeoraron lo cruzan. Un equipo con puntaje actual crítico pero promedio histórico bajo el umbral aparece en Empeoraron."
    - Add `role="img"` and an `aria-label` that states the counts per quadrant.
3. **F3 · Ranking Histórico de la Flota**
    - Replaces: the flat 9-column table in a fixed-height scroll box.
    - Keep: the "Grupo de eventos" select (now with a `<label for>`) and its filtering behaviour.
    - Group rows by "Nivel actual" in this order: Crítico, Alerta, Seguimiento, Sin hallazgos. Group header: "{NIVEL} · {n} equipos", tinted per G5. Within a group sort by Puntos descending, then by Promedio histórico descending.
    - Columns: Puesto hist. | Equipo | Nivel actual | Puntos | Cambio semanal | Principal aporte | Promedio histórico | Puntos nuevos / 100 h.
    - "Puesto hist." keeps today's definition of "Puesto" (rank by Promedio histórico).
    - "Equipo" is a link to Historial por equipo. Units with Puesto 1–5 get a "Top 5" badge, replacing the "Entre los 5 primeros" subline.
    - "Nivel actual" is a chip (G5). "Puntos" shows one decimal plus a mini bar scaled 0–60 with a tick at 29.
    - "Cambio semanal" shows a dot and today's text (for example "Se mantuvo"). "Principal aporte" is a tag. "Puntos nuevos / 100 h" shows "Tasa no disponible" in italics when there is no rate.
    - Removed: the column "Grupo en el período" and the sublines "Sin señal nueva o agravada". The removed "Grupo en el período" text appears as a tooltip on the Equipo cell so no information is lost.
    - Row limits: Crítico and Alerta start expanded, showing 7 and 3 rows by default (configurable constants), then a button "Ver los {k} equipos … restantes" that expands in place. Seguimiento and Sin hallazgos start collapsed behind "Mostrar los {n} equipos …".
    - Caption: "«Puesto hist.» ordena a los equipos por su promedio histórico. Para decidir qué revisar esta semana, usa los hallazgos del Resumen de Condición." It replaces "Los puestos resumen el historial del equipo…".
    - Real `<table>` with `<th scope="col">`; it scrolls horizontally inside its own container on narrow screens.

## Required Changes — Historial por Equipo Tab

Card order: header, tabs, data notice, unit selector, unit banner, Resumen de Condición beside Qué destaca, Evolución Semanal y Evidencia, Fallas Cambios y Detenciones, Análisis de Aceite.

1. **E1 · Unit selector and banner**
    - Replaces: the title "Historial por equipo", the "Volver al panorama" button and the text line under the selector.
    - Selector "Equipo" is preselected from the unit opened on Flota.
    - Banner: truck icon, eyebrow "UNIDAD EN ANÁLISIS", unit name, "Registros disponibles entre {primer registro} y {último registro}", and "Nivel actual" as a badge.
    - Banner colours follow the unit banner tier in G5. One level value drives background, text and badge; they are never set independently (`render_status_banner`).
2. **E2 · Resumen de Condición and Qué destaca, side by side**
    - Two equal-height cards in one row. Each is at least 560 px wide; below that the cards stack vertically.
    - Replaces: the bullet list "Grupos con señales recurrentes", the links under it, and the collapsed "Condición actual", "Qué aporta al puntaje histórico" and "Últimos registros por fuente".
    - **Resumen de Condición** (left): subtitle "Indicadores principales de {unidad}", meta "Última evidencia: {d MMM yyyy}", and four KPI tiles in a 2×2 grid.
        - Puntos de Riesgo: value with one decimal, level chip (G5) and a banded gauge on a 0–40 scale (segments 0–10, 10–28, 28–40+; marker at min(points, 40) / 40; tick labels 0, 10, 28, 40+). Caption "Condiciones abiertas · umbral crítico: 29 puntos".
        - Promedio histórico: value and a neutral-blue gauge on a 0–65 scale (not a severity colour, `tiered=False`). Caption "Promedio de puntos diarios · escala 0–65".
        - Cambio semanal: today's text (for example "Se mantuvo") plus a chip, with caption "{semana anterior} → {semana del corte} · sin señal nueva o agravada".
        - Principal aporte: today's group name, with caption "{n} semanas con señales · última {YYYY-Www}".
    - **Qué destaca en el historial** (right): one row per group in today's "Grupos con señales recurrentes", in the same order. Each row has:
        - The group name, as today (dominio / componente).
        - A bar = weeks with signals divided by weeks in the unit's record range, with caption "{n} semanas con señales · última {YYYY-Www}".
        - Today's intervention note with a wrench icon: "Intervención entre señales del mismo componente el {fecha} · Registro de mantención {id}".
        - A chip "+{n} pts" with the points that group contributes to Puntos de Riesgo.
    - Below the rows: "Suma de condiciones abiertas · {x} Puntos de Riesgo · nivel {nivel}", and two links, "Ver fallas, cambios y detenciones" and "Ver análisis de aceite", that scroll to E4 and E5.
3. **E3 · Evolución Semanal y Evidencia**
    - Replaces: the dot timeline (Eventos y fallas, Intervenciones, Detenciones) and the separate oil dot chart.
    - Header: icon, title, and a legend Alertas / Eventos / Aceite.
    - **Weekly bars**: stacked bars, one per ISO week, showing average daily points by source (Alertas #0f4c81, Eventos #7a4fb5, Aceite #1f7a70, 1 px white separators). Average over observed days only; unobserved days and estimates do not count.
        - Y axis 0 to max(35, highest weekly total rounded up to the next 5), label "Puntos / día". Dashed line "Umbral crítico · 29" (open decision 11).
        - X axis: from the first ISO week with records for the unit to the week of the cut, not from 01-01-2024. Month labels under the last lane.
        - Tooltip per bar: "{YYYY-Www} · alertas {a} · eventos {e} · aceite {o} puntos/día".
    - **Four lanes** under the bars on the same x axis, each a row with its label and unit:
        - "Eventos y fallas" (n.º por semana), circles #7a4fb5.
        - "Intervenciones" (n.º por semana), rounded squares #4b6584.
        - "Detenciones" (horas por semana), circles #334155.
        - "Muestras de aceite" (n.º por semana), circles #1f7a70 with an amber ring (#f59e0b) when any sample of that week is in alert.
    - Each week with at least one record shows a mark with the weekly magnitude as a number inside it. The mark's diameter grows with the magnitude, from 16 to 24 px, so it fits one week column. Reference scaling from the mockup: events 16 + 7 × min(n / 18, 1); interventions 16 + 4 × (n − 1); detentions 16 + 1.2 × min(h, 6); oil 18 + n. Weeks with zero show nothing.
    - Number text on every mark has at least 4.5:1 contrast. Tooltip on each mark: "{YYYY-Www} · {n} {tipo}" (hours for detenciones).
    - Legend under the lanes, plus the caption "El número dentro de cada círculo es la magnitud de la semana…" as in the mockup.
    - Selecting a bar or a mark selects that week and filters the supporting tables in E4 and E5 to it. The week selects in those tables stay and reset to "Ver todas las semanas".
    - Collapsible "Cómo se calcula el puntaje diario": alerts 9 points each; events count only the highest per group (9 alto, 6 medio, 3 otra señal admisible), alerts plus events capped at 45; oil worst sample 0, 10 or 20; daily total 0–65; the weekly bar is the average of observed days.
4. **E4 · Fallas, Cambios y Detenciones**
    - Anchor `#evidencia`. Replaces: the full-width "Tabla de hitos históricos" as the main element; it becomes supporting detail (below).
    - Three stat tiles:
        - "Registros de evidencia": total records in the unit's range, with caption by type ("{a} eventos y fallas · {b} intervenciones · {c} detenciones").
        - "Detenciones en {mes del corte}": total hours and caption "{n} detenciones · {fechas}".
        - "Última intervención": date, with caption "{grupo} · Registro de mantención {id}".
    - **Heatmap "Señales por componente y semana"**: one row per recurring group (same list and order as E2, at most 8 rows by default, the rest behind "Ver {k} grupos más"). Rows share the x axis and left label width of E3. Row label: group name plus "{n} semanas".
        - Cell = one week with at least one alert or event of that group. Colour by count: 1 #d9cdef, 2–4 #b79ddb, 5–9 #8f68c5, 10 or more #5f3a9e. Weeks without records stay empty. Tooltip: "{YYYY-Www} · {grupo} · {n} registros".
        - Intervention marker: a dark vertical bar on the row of the group the intervention is linked to (the "entre señales del mismo componente" relation).
        - Detention markers are not drawn in this iteration, because detentions have no component today (open decision 6).
        - The number of weeks with cells in a row equals the "{n} semanas con señales" shown in E2.
        - Legend: four colour steps, intervention marker.
    - **"Detenciones recientes"**: cards for the latest 4 detentions, newest first. Each card shows date, hours as the headline number, the description text clamped to two lines (full text in tooltip), and "Bitácora de detenciones {id}".
    - **Supporting table** in a panel "Registros de apoyo · {r} filas agrupadas de {total} registros", open by default and collapsible. Contains the "Semana de los registros" select and the table with today's columns: Fecha o periodo | Tipo de evidencia | Componente | Condición o severidad | Descripción | Fuente y referencia.
        - Consecutive records with the same tipo, componente, condición o severidad, descripción and full "Fuente y referencia" collapse into one row with the date range ("01-11 → 14-11-2026") and a badge "×N". A button "Ver los N registros" expands them.
        - Records with different reference ids (for example each "Bitácora de detenciones · {id}") never merge.
        - Paging stays at 30 records per page ("Anterior" / "Siguiente"). Header line: "{total} registros en total · se muestran los 30 más recientes, agrupados en {r} filas."
        - "Tipo de evidencia" shows a dot in the lane colour of E3. "Severidad alta" renders as a chip (G5, alto); "Cerrada" as a neutral chip.
5. **E5 · Análisis de Aceite**
    - Anchor `#aceite`. Replaces: the "Tabla de muestras de aceite" as main element and the oil dot chart.
    - **Status matrix**: rows = compartments that have at least one sample; columns = sampling dates (dd-mm-yyyy), oldest on the left; the 6 most recent dates are shown, older ones through "Ver fechas anteriores".
        - Cell = condition of that compartment on that date: Normal (#dcfce7), Alerta (#fde68a), Anormal (#fecaca), with the anomaly name below Alerta and Anormal. No sample = dashed grey cell "Sin muestra". Tooltip: "Informe de aceite · {id}".
        - Last column "Cambio" compares the last two samples of the compartment: a chip "{anterior} → {actual}" plus a line. "Alerta → Normal" or "Anormal → Normal": "Normalizó entre ambas muestras". "Normal → Alerta" or "Normal → Anormal": "Alerta nueva en el último muestreo". Compartment missing from the latest sampling date: chip "Sin dato reciente" and "Última muestra el {fecha}".
        - Legend: Normal, Alerta, Anormal, Sin muestra.
    - **Supporting table** in a panel "Registros de apoyo · {n} muestras", same behaviour as E4. Columns: Fecha | Compartimento | Condición (chip) | Anomalía informada | Fuente y referencia. Keeps the week select and the checkbox "Ver solo muestras en alerta" (shows samples whose condition is not Normal; open decision 9).

## Functional Rules

The dashboard only presents what the producer computed; these rules define how.

- **No recalculation.** The dashboard never recomputes Puntos de Riesgo, Promedio histórico or aggregates. It uses the values in the published package. Any field the views need that the package lacks is added by the producer, not derived in the dashboard.
- **Level source.** Use the unit's level from the package when it exists. Otherwise classify Puntos de Riesgo with the pilot bands 0 / 1–10 / 11–28 / 29 or more, passed as parameters to the shared classifier (never hard-coded in a view).
- **Missing condition model.** If `beta_report.condition_model` is absent from the loaded run, Resumen de Condición and the scatter show "Modelo de condiciones no disponible en este corte." instead of empty or broken charts. Columns based on Promedio histórico still render. (The base scheduler can publish a run without the Beta model.)
- **Unavailable is not zero.** When a source is unavailable (G3), anything that depends on it shows the notice or a marker, never a zero.
- **Sin hallazgos vs. sin evaluación.** "Sin hallazgos" is a known zero. A unit with no admissible initial evidence is shown as "Sin evaluación" in a neutral chip, never as 0 (open decision 13).
- **Consistent counts.** Level counts in the F1 tiles, in the F2 filter buttons and in the F3 group headers match. The four quadrant counts add up to N.
- **Time.** Cut dates and weeks follow the producer: Santiago time, ISO weeks (`YYYY-Www`). All week axes use the same labels.
- **Week selection.** Selecting a week in E3 filters only the supporting tables in E4 and E5. Tiles, heatmap and lanes do not change. The selection is visible and can be reset.
- **Empty sections.** A section with no records for the unit shows one line, "Sin registros para este equipo hasta el corte.", not an empty chart frame.
- **Responsive.** Desktop is the primary layout (container up to 1296 px). Cards stack on narrow screens; wide tables scroll inside their own container; the page itself never scrolls sideways.
- **Accessibility.** Text contrast is at least 4.5:1, including numbers inside circles. Charts have a text alternative (`aria-label` summary) and their data is also available in the supporting tables. Every control works by keyboard.
- **Unchanged.** Package sync and strict validation, the reader in `src/data/emin_historical.py`, the "Grupo de eventos" filter logic, the week selects and the definition of every score. Existing functionality outside the sections above does not change.

## Acceptance Criteria

**Global**

- [ ] Header shows the title, the "Beta" badge and the subtitle with cut date, history start and ISO week.
- [ ] One "Fuentes de Datos {x}/{y}" pill on each tab replaces both "Últimos registros por fuente" panels, and shows the last record per source.
- [ ] The maintenance-classification notice appears under the tabs on both tabs only when the cut lacks it, and no longer appears at the bottom of Flota.
- [ ] "Volver al panorama" is gone; the active-tab underline covers only the tab label.
- [ ] A level has the same colour and text label in every tile, chip, dot, group header and banner (G5 table).
- [ ] No card uses a left-border accent; all controls are real buttons, links or labelled inputs.

**Flota**

- [ ] Resumen de Condición shows the weekly status row, four level tiles with counts and percentages that add to 100 %, the band legend and one merged "Cómo se calculan…" collapsible.
- [ ] The scatter keeps its four quadrants, 29-point lines and tints. Quadrant counts appear inside the labels and the separate count-tile row is gone.
- [ ] The scatter's y-axis maximum is max(29, highest historical average) + 5, and both upper quadrants are visible.
- [ ] Dots are coloured by level; only the top 5 units are labelled until "Mostrar todos los nombres" is checked.
- [ ] Each level filter button toggles its dots and updates `aria-pressed`.
- [ ] The ranking is grouped Crítico, Alerta, Seguimiento, Sin hallazgos with tinted headers and counts; rows inside a group are sorted by Puntos descending.
- [ ] Seguimiento and Sin hallazgos start collapsed; "Ver los {k} … restantes" expands a group in place.
- [ ] "Puesto hist." values equal today's "Puesto" for every unit.
- [ ] "Grupo en el período" is not a column; its text is available as a tooltip on the Equipo cell.
- [ ] With `beta_report.condition_model` removed from a test run, Flota shows the "Modelo de condiciones no disponible" message and does not break.

**Historial por equipo**

- [ ] Opening a unit from the ranking selects it in "Equipo" and shows the unit banner.
- [ ] Banner background, text and badge change together for each of the four levels (white / white / #c2410c / #b91c1c).
- [ ] Resumen de Condición and Qué destaca sit side by side at container widths of 1180 px or more and stack below that.
- [ ] Puntos de Riesgo, level chip and gauge marker agree for values 0, 7, 19 and 36 (marker at 0 %, 17.5 %, 47.5 % and 90 %).
- [ ] In Qué destaca, the sum of the "+n pts" chips equals the unit's Puntos de Riesgo.
- [ ] The weekly chart's x-axis starts at the unit's first record week, not at 01-01-2024.
- [ ] Each weekly lane mark shows its number, and a larger value never gives a smaller mark.
- [ ] For a test unit, the weekly count of "Eventos y fallas" equals the sum of the heatmap cells of that week.
- [ ] Heatmap rows show the same number of weeks as the "{n} semanas con señales" in Qué destaca.
- [ ] The supporting evidence table groups identical consecutive records ("×N") and never merges records with different reference ids.
- [ ] Selecting a week in E3 filters both supporting tables and can be reset to "Ver todas las semanas".
- [ ] The oil matrix shows "Sin muestra" for a compartment missing at a sampling date, and "Normalizó entre ambas muestras" when a compartment goes from Alerta or Anormal to Normal.
- [ ] Chart colour never differs from the legend, and every colour-coded value has a text label.
- [ ] Contrast of text, including numbers inside circles, is at least 4.5:1.

## Open Decisions and Data Dependencies

Decision 5 blocks the work if any listed field is missing; the rest have a default that engineering can build against.

| # | Item | Needed from | Default if unanswered |
| --- | --- | --- | --- |
| 1 | Map the four levels onto the three severity tiers of the guide (Seguimiento = bajo, Alerta = atencion, Crítico = alto, Sin hallazgos = neutral) | Design / team sign-off | G5 table as written |
| 2 | Which sources count in "Fuentes de Datos {x}/{y}", and what "available" means (the mockup shows 4/5 because maintenance classification is missing) | Data producer | Count the sources listed in the handoff; "available" = has a usable record in the cut |
| 3 | Banner state when new or worsened serious findings is above 0 | Design | Use the `anormal` tier and list the affected units with level and change |
| 4 | Full set of "Cambio semanal" values and their chips (only "Se mantuvo" → "Estable" is known) | Data producer | Reuse the producer text; neutral chip for unknown values |
| 5 | Fields the new views need from the package: points per condition group per unit (`beta_report.condition_model`), weekly average daily points by source per ISO week, alerts and events per group per week (`daily.json`, `observed.json`), detention hours and description as structured fields (`views/detalle_acciones.parquet`), oil samples per compartment (`classified.parquet`) | Data producer | None. Missing fields are added by the producer under a new contract version first |
| 6 | Detention markers on the heatmap rows need a component for each detention, which the maintenance classification does not give in this cut | Data producer / maintenance | Not drawn in this iteration; weekly lane still shows detentions |
| 7 | The "Empeoraron" quadrant lists 10 units while the weekly row reports 0 new findings; they measure different things (current points vs. history, and week over week) | Product | Names unchanged; rename is optional |
| 8 | Replace "Semana en curso" in the subtitle with the ISO week of the cut | Product | Show the ISO week of the cut (2026-W48) |
| 9 | Meaning of "Ver muestras de aceite en rojo" today; the mockup renames it "Ver solo muestras en alerta" | Data producer | Shows samples whose condition is not Normal |
| 10 | Content of today's collapsed "Condición actual · Seguimiento" is not visible in the screenshots | Engineering to review | Confirm that E2 keeps everything useful in it |
| 11 | Dashed 29-point line on the weekly bars (average of daily points, scale 0–65) while the 29 threshold belongs to Puntos de Riesgo; the scatter already compares the historical average with 29 | Client / owner of the score math | Keep the line, as in the scatter; remove it if the client disagrees |
| 12 | Pilot bands 0 / 1–10 / 11–28 / 29+ still need validation with maintenance; the gauge scale 0–40 and the proportion bars depend on them | Maintenance | Keep as parameters so they change without code |
| 13 | How "Sin evaluación" units appear in the level tiles and counts (this cut has none: 10 + 27 + 12 + 1 = 50) | Product | Show a fifth neutral tile only when at least one unit is "Sin evaluación" |

## Optional Considerations

None of these is in the mandatory scope. Some appear in the mockup for context.

- **Open a unit from the scatter.** Selecting a dot opens Historial por equipo for that unit.
- **Downloads.** "Descargar evidencia .xlsx" in the unit banner and "Exportar registros" in the supporting tables, as in Predictivo ("Descargar este modo .xlsx"). The mockup shows both.
- **Group profile.** A "Perfil por grupo" bar chart comparing the unit with the fleet average per group, like Predictivo's "Perfil de riesgo". It needs a fleet average per group in the package.
- **Heat matrix on Flota.** The Predictivo fleet report groups units by state and colours cells per failure mode. A matrix by component family would need a fixed list of families.
- **Detention markers.** Draw them on the heatmap rows once detentions carry a component (decision 6).
- **Narrative block.** A diagnosis and actions block like "Análisis Inteligente" is not proposed, because no cause or action is computed here.
- **Rename "Empeoraron".** A clearer name for the quadrant (decision 7).

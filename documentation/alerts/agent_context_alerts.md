# Agent Context: Monitoring > Alerts

**Purpose of this document**: ground-truth reference for an agent working on the Alerts tab (`Monitoring > Alerts`, route `/monitoring/alerts`). It is derived from reading the actual code (`dashboard/pages/monitoring_alerts.py`, `dashboard/tabs/tab_alerts*.py`, `dashboard/callbacks/alerts_callbacks.py`, `dashboard/components/alerts_*.py`, `src/data/loaders.py`) as of 2026-08-12, not from the design docs. Where the two existing docs (`dashboard_overview.md`, `alerts_data_contracts.md`) disagree with the code, **the code wins** and the discrepancy is called out explicitly in §8 so nobody "fixes" working code to match a stale doc.

Those two docs are still useful for original intent/rationale, but treat every concrete detail (column names, constants, component list) in them as unverified until cross-checked here or in the code itself.

---

## 1. Architecture Overview

- Route: `dashboard/pages/monitoring_alerts.py` registers `/monitoring/alerts` and calls `tab_alerts.create_layout()`.
- The "General" and "Detail" views are **not separate routes** — they are two `dcc.Tab`s inside a single `dcc.Tabs(id='alerts-internal-tabs', value='general')`, with content rendered dynamically by `render_tab_content()` in `alerts_callbacks.py`.
- Layout builders (pure functions, no callbacks): `dashboard/tabs/tab_alerts.py`, `tab_alerts_general.py`, `tab_alerts_detail.py`.
- All alerts callbacks live in one file: `dashboard/callbacks/alerts_callbacks.py` (~1660 lines), imported for side effects in `dashboard/app.py` (`import dashboard.callbacks.alerts_callbacks`).
- Figure builders: `dashboard/components/alerts_charts.py`. Table/text builders: `dashboard/components/alerts_tables.py`. Pure view-model helpers (filtering, row prep, summaries): `dashboard/components/alerts_report.py`.
- Data loading: `src/data/loaders.py`, with `functools.lru_cache(maxsize=8)` (keyed by lowercased client) for the three main golden-layer reads; maintenance and oil-limits files are re-read from disk on every render.
- Client scoping: `client-selector` (global dropdown in `dashboard/layout.py`) drives almost every alerts callback via `Input('client-selector','value')`. Access to `/monitoring/alerts` itself is gated once per navigation by `access_control_callbacks.py::guard_route`, which redirects away if the alerts service isn't enabled for the selected client.

---

## 2. Data Sources (verified against code, not docs)

| Data | Path | Load fn | Cache | Key columns actually read |
|---|---|---|---|---|
| Consolidated alerts | `data/alerts/golden/{client_lower}/{week}/file.parquet` (+ `_alert_index.parquet`), built from `consolidated_alerts.csv` by `scripts/partition_alerts.py` | `load_alerts_for_scope` / `load_alerts_since` / `load_alert_by_id` | none (every call reads its weeks) | `FusionID`, `Timestamp`, `UnitId`, `Trigger_type`, `TelemetryID`, `TribologyID`, `Semana_Resumen_Mantencion`, `mensaje_ia`, `sistema`/`subsistema`/`componente`, `Trigger_Var` |
| Telemetry evidence (weekly Parquet partitions of the wide telemetry; the alert's week, found through `_telemetry_index.parquet`) | `data/alerts/golden/{client_lower}/{week}/telemetry.parquet` | `load_telemetry_alert_detail_for_alert(client, alert_ids, unit_id)` | `lru_cache(128)` per alert | `AlertID`, `Unit`, `TimeStart`, `Trigger`, `GPSLat`/`GPSLon`/`GPSElevation`, `State`, `{feature}_Value`, `{feature}_Upper_Limit`/`_Lower_Limit`, `Payload_Value` |
| Oil classified reports | `data/oil/golden/{client_lower}/classified.parquet` | `load_oil_classified(client)` | `lru_cache(8)` | `sampleNumber`, `machineName`, `componentName`/`componentNameNormalized`, `oilHourRange`, `report_status`, `unitId`, `sampleDate`, `oilMeter`, essay-value columns |
| Oil four-limit thresholds (Stewart v2.8) | `settings.get_stewart_limits_four_path(client)` → `stewart_limits_four.parquet` | `load_stewart_limits_four(limits_file)` | not cached | `client`, `machine`, `component`, `essay`, `oilHourRange`, `LIC`/`LIM`/`LSM`/`LSC` |
| Essay → element group mapping | `data/oil/essays_elements.xlsx` (hardcoded path) | plain `pd.read_excel` | not cached | `ElementNameSpanish`, `GroupElement` |
| Weekly maintenance | `data/mantentions/golden/{client_lower}/{week}.csv` | `load_maintenance_week(client, week)` | not cached | `UnitId`, `Semana`, `Summary`, `Tasks_List` (JSON string) |

**Important correction vs. `alerts_data_contracts.md`**: that doc's v1.1 changelog claims the schema was renamed `Timestamp → Fecha` and `TribologyID → OilReportNumber`, and declares itself "aligned with implementation, ground truth." **This is false for the current code** — `alerts_callbacks.py`, `alerts_report.py`, `alerts_charts.py` and the loader all use `Timestamp` and `TribologyID` throughout. Either the rename was reverted or never shipped. Trust the code's actual column names: `Timestamp`, `TribologyID`.

Everything else in that doc's schema table (`FusionID`, `TelemetryID`, `Semana_Resumen_Mantencion`, `UnitId`, `Trigger_type` values `Telemetria`/`Tribologia`/`Mixto`, lowercase `sistema`/`subsistema`/`componente`, `has_telemetry`/`has_tribology` derivation) does match the code.

Legacy/dead loaders still imported but not exercised by the live alerts flow (kept for deprecated, unused chart builders): `load_telemetry_values` (silver wide parquet), `load_telemetry_states`, `load_telemetry_limits` (this one uppercases the client path segment — the sole exception to lowercasing), `load_telemetry_alerts_metadata`, `load_component_mapping`, `load_feature_names`.

---

## 3. General Tab (`tab_alerts_general.py` layout + callbacks in `alerts_callbacks.py`)

### Layout / IDs
- `alerts-selected-alert-id` (store) — `FusionID` of the row clicked in the table.
- `alerts-general-active-filters` (store, `{}`) — the real cross-filter state: keys `unit`/`week`/`system`/`trigger`, single value each (not lists). **Note**: `alerts-filter-store`, declared in `tab_alerts.py`, is dead/unused — don't confuse the two.
- `alerts-summary-stats` — KPI cards container.
- `alerts-date-start` / `alerts-date-end` (two `dcc.DatePickerSingle`, labelled "Desde" / "Hasta", independently editable; a cleared field leaves that side open) — default window **today − 4 weeks → today** (`default_alert_dates()`); `alerts-date-range-clear` ("Restablecer últimas 4 semanas") puts both back.
- `alerts-general-filter-summary` — caption "Mostrando N alertas de M unidades · última alerta: …", computed from the rows left after the date range **and** the chart filters together.
- `alerts-general-active-filters-bar` — the shared "Filtros activos" bar, filled by `render_active_filters_bar` from `alerts-general-active-filters`. Nothing is rendered while no filter is active. One chip per filter, each with its own × (`{"type":"alerts-general-filter-chip","key":...}` pattern id), plus one "Limpiar todo" (`{"type":"alerts-general-filter-clear-all","index":0}`). Both are pattern ids, so they exist only while the bar does; `update_active_filters` ignores a trigger whose value is 0/None (a freshly mounted chip).
- Three chart cards: `alerts-unit-distribution-chart`, `alerts-month-distribution-chart`, `alerts-system-distribution-chart`. The treemap (`alerts-system-distribution-chart`) has a **full-width row on top** (`lg=12`); the unit and week charts sit side by side below it (`lg=6`/`lg=6`). Each card has a fixed pixel height (`ALERTS_CHART_CARD_HEIGHT`/`ALERTS_CHART_CARD_BODY_HEIGHT` in `tab_alerts_general.py`) so the row height never grows with fleet size.
  - **Naming gotcha**: `alerts-month-distribution-chart` actually renders a **weekly** bar chart (`create_alerts_per_week_chart`), not a month chart. The id is a holdover from an earlier design; don't rename it casually since callbacks target it by id.
  - `alerts-unit-distribution-chart` renders responsively (no fixed pixel width, no horizontal scroll) — the whole Pareto, including the secondary axis, must fit inside the card on first render. Tick/value font size and value-label orientation scale down as unit count grows (see thresholds in `create_alerts_per_unit_chart`) so labels keep fitting instead of overlapping; per-unit hover remains the fallback for full detail at high fleet counts. Units are drawn as bars, busiest first, until their running total reaches `Settings.alert_unit_chart_target_pct` (80%) of all alerts, at most `Settings.alert_unit_chart_max_bars` (15); the rest are summed into one hatched, neutral "Otras (n)" bar, and a sentence above the plot reports how many units hold that share (the share actually reached when the cap stopped the bars). The rule is `src/utils/pareto.py`, shared with Informe de Confiabilidad (see Charts).
- `alerts-table-container` — hosts `alerts-datatable` (built by `create_alerts_report_table`, the live table; `create_alerts_datatable` in the same module is an unused legacy variant with different columns/page size — don't confuse them). Visible columns: `Fecha`, `Unidad`, `Sistema`, `Componente`, `Señal / variable`, `Diagnóstico`, `Acción` (the last one is present in `columns` but hidden via a `style_cell_conditional` `display:none` rule, a different mechanism than the other hidden fields below). `ID`, `Fuente`, and `Evidencia` were dropped from the visible `columns` list but **stay in each row's `data` dict** (same pattern as the pre-existing hidden `diagnostico_completo`/`causa_completa`/`accion_completa` fields) — `store_selected_alert` and `render_selected_alert_summary` in `alerts_callbacks.py` still read `row.get('ID')`/`row.get('Fuente')`/`row.get('Evidencia')` from `derived_virtual_data`, and the Mixto row-highlight (`style_data_conditional`, `filter_query: '{Fuente} = "Mixto"'`) still works because Dash's filter/selection machinery reads from `data`, not from `columns`.
- `alerts-general-selected-alert` — "decision summary" card shown below the table after a row click.

### KPI cards
`create_summary_stats_display` renders **3** cards: Total de alertas, Unidades afectadas, Alertas multitécnicas. The multitécnicas card uses `labels.MULTITECHNICAL_KPI_COLOR`, deliberately **not** `SOURCE_STYLE["Mixto"]`: it is a count, and the Multitécnica Fuente purple made it read as another Fuente chip. It accepts `telemetry_pct`/`oil_pct` params but never renders them — the design doc's 4-card layout (with %Telemetría/%Tribología) does not exist in the running UI.

### Charts
- Unit distribution: **Pareto chart**, `create_alerts_per_unit_chart` — units on the X-axis (title "Identificador de Unidad") sorted descending by alert count (bars, primary Y-axis "Número de Alertas") plus a cumulative-percentage line (secondary Y-axis "Porcentaje Acumulado", fixed 0–100%, always ending at exactly 100%). Each bar is stacked by system in the fixed system colours (see **System colours** below), in the colour table's order, and the chart has **no legend** (the treemap is the colour reference; hover names the system and its count; the cumulative line is told by its axis title). **The two Y-axes scale independently**: the primary axis fits `1.15 × max(unit count)` (not the total alert count), so bars for fleets with many total alerts don't compress toward the bottom; the secondary axis is always the fixed `[0, 100]` with ticks at 0/20/40/60/80/100%. Both recompute from scratch on every filtered render. Density-adaptive rendering as unit count grows (thresholds in `create_alerts_per_unit_chart`): tick/value font shrinks and on-bar value text rotates vertical past 45 units; on-bar count labels are dropped entirely past 25 units (hover still always has the exact count); X-axis tick labels thin out via `tickmode='linear'`/`dtick` past 40 units; the cumulative-% line shows at most ~12 evenly-spaced percentage labels (always including the last, 100%, point) with the rest hover-only. **Progressive disclosure**: `split_pareto` (`src/utils/pareto.py`, shared with Informe de Confiabilidad) keeps units, busiest first (ties broken by `UnitId`), until their running total reaches `target_pct` of all alerts, never more than `max_bars`, and folds the rest into one "Otras (n)" bar (gray `PARETO_OTHERS_COLOR`, hatched and outlined); selected units always keep their own bar. The cumulative line spans every bar including "Otras" and ends at 100%. When every unit is needed to reach the share nothing is aggregated. A sentence above the plot (plot annotation) states the finding, with the share actually reached when the cap stopped the bars. Each bar and line point carries `customdata=[unit]` (`[None]` on "Otras"); clicking one sets the `unit` cross-filter, and an "Otras" click filters nothing.
- Week distribution: `create_alerts_per_week_chart`, rendered into the `alerts-month-distribution-chart` id. Unchanged analytically; its figure height shares the `ALERTS_CHART_HEIGHT` constant with the other two charts, axis titles are "Semana"/"Alertas", and each stacked bar segment shows its own count (blank label for zero-filled week/system combos so empty segments don't show a dangling "0"). The same function draws the weekly chart of Resumen > Unidad. The "Sistema" legend there is conditional: hidden when the data has exactly one system, shown for 2+. On Vista General `update_general_tab` passes `show_legend=False`, so it never shows (the treemap above is the colour reference); Resumen > Unidad keeps its legend because nothing explains the colours there.
- System distribution: **treemap**, `create_system_signal_treemap(alerts_df)` — three levels, **Sistema → Subsistema → Señal gatillo**, area sized by alert count, built from `sistema`, `subsistema` (a missing column/value reads "Sin subsistema"; Capstone's lowercase ids are translated through `alerts_charts.subsystem_<id>` catalog keys) and the first signal of `Trigger_Var`. Nothing is listed in code: the hierarchy is whatever the filtered data contains. Node ids are positional (`0`, `0/1`, `0/1/2`) so repeated names across branches never collide.
  - **Click-to-filter**: each node's `customdata` is `[filter key, filter value]`. System cells → `["system", <displayed system>]`; trigger cells → `["trigger", <raw first-signal code>]` (`NO_SIGNAL_KEY` when the alert has none); subsystem cells → `["", ""]`, i.e. grouping only, they filter nothing. `_chart_click_filter` in `alerts_callbacks.py` reads every chart (unit, week, system, trigger) and hands the pair to the single toggle in `update_active_filters`, so all dimensions toggle, show up in the filters bar and AND-combine identically. `filter_alert_rows(..., trigger=[...])` matches the `signal_key` column that `prepare_alert_rows` derives with the same `first_signal_key` the treemap uses. (Root cause of the old trigger bug: every node carried only its owning system, and the callback hard-coded `key='system'`, so a trigger click toggled the *system* filter.)
  - **Labels / hover**: every cell has a `hovertext` with its full path (Sistema / Subsistema / Señal / Trigger) and count + percentage. Inline labels use `layout.uniformtext(minsize=10, mode='hide')`, so a label is drawn only where it fits at a readable size; leaf labels are wrapped with `<br>` (`_wrap_cell_label`) to fit narrower cells. Text color is chosen per node (`_text_color_on`).
  - **Colors**: system cells use the fixed system colour (see **System colours** below); subsystem and trigger cells are tints of their system's color.
  - **`Señal/Variable` and the "first value only" rule**: `Trigger_Var` is populated but not uniform — Capstone stores a bare scalar code, CDA/Emin a string-serialized Python list (mixed alerts can bundle several signals). `first_signal_key()` keeps only the *first* value, so one alert sizes exactly one trigger cell and the treemap's total area equals the filtered alert count. This is a deliberate, user-specified product decision. Missing/unparseable `Trigger_Var` becomes the "Sin señal registrada" cell. (The earlier Familia grouping driven by `config/features/{client}.yaml` was removed with the move to Sistema → Subsistema → Señal.)
  - Plotly's native treemap click-to-zoom (with the `pathbar`) still works alongside the cross-filter. Whether subsystems need their own filter affordance is an open product question.
- The previous ~20%-width horizontal-bar replacement for the donut, `create_system_distribution_bar_chart`, was fully removed (superseded by the treemap, not left as dead code). Separately, `create_trigger_distribution_treemap` (an unrelated, always-dead `Trigger_type` treemap from the original design doc) still exists in `alerts_charts.py` but remains unimported in `alerts_callbacks.py` — don't confuse it with the live `create_system_signal_treemap`.

### System colours
One table, `SYSTEM_COLOR_TABLE` in `alerts_charts.py` (stored `sistema` values -> colour; `SISTEMA_COLORS` is the same table flattened by stored value). Every chart that colours by system reads it: the three Vista General charts, the weekly chart in Resumen > Unidad and the alert summary mail (`src/mailing/alert_summary.system_colors`, fed by `AlertRecord.system_key`).
- Match is on the **stored** value, ignoring case and accents (`system_color(stored)`), never on the translated label, so a colour is the same in every language. Charts name series by the translated label and take the colour from `system_display_colors(stored_column)`.
- No filter, selection or sort order changes a colour. The bar charts stack in the table's order (`system_display_order`), not by count or name.
- A system the table does not list is light grey (`UNMAPPED_SYSTEM_COLOR`) and logged once per process. There is no automatic palette any more: a new system needs a row in the table.
- The neutral hatched "Otras (n)" bar and the lighter treemap tints for subsystem and signal cells are unchanged.

### Filtering pipeline (`update_general_tab`)
Inputs: `client-selector.value`, `alerts-date-start.date`, `alerts-date-end.date`, `alerts-general-active-filters.data`. Combines (AND):
1. Date range via `filter_alert_rows()` (from `alerts_report.py`) — inclusive start, inclusive end-of-day.
2. `unit`/`system`/`trigger` cross-filters also handled inside `filter_alert_rows` (matched against `UnitId` / derived `system_display` / derived `signal_key`, not raw `sistema`/`Trigger_Var`).
3. `week` cross-filter handled separately in the callback: `[week_start, week_start+7days)` on `Timestamp`.

`filter_alert_rows` also accepts `source`/`evidence` params, but nothing in the General tab UI currently sets them (reserved/reused elsewhere).

### Click-to-filter (`update_active_filters`)
Clicking a bar/point/treemap cell sets `active_filters[key] = value` (`key` = `unit`/`week`/`system`/`trigger`); clicking the same value again removes it (toggle, not additive — only one value per key at a time). A chip's × and "Limpiar todo" also feed this same store. **Filters silently reset to `{}` whenever `client-selector` changes** (`reset_active_filters_on_client_change`) — the date range is preserved across a client switch, but chart cross-filters are not.

### Row click → navigation
A row click does **not** jump straight to Detail. It: (a) stores the `FusionID` in `alerts-selected-alert-id`, (b) highlights the whole row (`highlight_selected_alert_row`, a `filter_query` on the row's `{id}`), and (c) renders a summary card (`alerts-general-selected-alert`) with full diagnóstico/causa/acción text and a single button, `general-nav-to-detail-button` ("Ver detalle de la alerta"). The card's Fuente is painted with the same `SOURCE_STYLE` color as its chip in the table and legend (rows carry `fuente_color`). Only clicking that button triggers navigation. **The clicked row is matched by its `id` (`active_cell['row_id']`), never by `active_cell['row']`**: that index is relative to the visible page, so on a sorted or later page it points at a different alert. Rows therefore carry an `id` field equal to the `FusionID`. There is no separate "Navigation Card" with its own dropdown (`general-alert-selector` doesn't exist in code) — the design doc's "Method 2" section describes a control that isn't implemented; the summary-card button is the only navigation entry point.

Navigation chain: `navigate_to_detail_from_general` writes `alerts-navigation-state` (global store in `dashboard/layout.py`, not alerts-tab-local) → `switch_to_detail_tab` flips `alerts-internal-tabs.value` → `set_alert_from_navigation` sets `alert-selector-dropdown.value` once the Detail tab is active and dropdown options are populated.

---

## 4. Detail Tab (`tab_alerts_detail.py` layout + callbacks in `alerts_callbacks.py`)

### Layout / IDs
- Filters: `detail-filter-unit` (multi), `detail-filter-sistema` (multi), `detail-filter-date-from` (inclusive "Fecha desde"), `detail-filter-tribology` (segmented control, values `all`/`yes`/`no`, default `yes`; EMIN labels it "Con Multitécnica"). The alert dropdown is built from the current filter state, so it starts filtered by the default.
- `alert-selector-dropdown` — searchable/clearable, options built from all alerts for the client (not date-scoped), label `"{FusionID} | {Timestamp:%Y-%m-%d %H:%M} | {UnitId} | {componente translated}"`, sorted by `Timestamp` descending.
- `alert-detail-content` — the actual rendered evidence, built dynamically by `update_detail_view`.
- `create_alert_detail_content()` in `tab_alerts_detail.py` is a **static skeleton generator that is never called** — the real content is assembled directly inside `alerts_callbacks.py`'s section builders. Similarly `create_oil_status_display()` in the same file is unused; the live oil section builds its own status badges. Don't assume these static helpers reflect the live UI — read the callback-side builders instead.

### Detail filter dropdowns
`populate_detail_filter_options` (unit/sistema options, all-time) and `filter_alert_dropdown_by_criteria` (AND-filters the dropdown's options by unit/sistema/has_telemetry/has_tribology) only narrow the dropdown's **options list** — they don't force-clear an already-selected alert if it falls outside the new filter.

### Evidence section gating (`update_detail_view`)
```python
trigger_lower = str(alert_row['Trigger_type']).lower()
show_telemetry = 'telemetria' in trigger_lower or 'mixto' in trigger_lower
show_maintenance = pd.notna(alert_row.get('Semana_Resumen_Mantencion'))
```
Note the case-insensitive substring match (not exact enum comparison), and that maintenance visibility is independent of `Trigger_type` (gated only by having a non-null maintenance week) — matches the docs' intent here.

The **oil section is not gated**: it is rendered for every alert (what it shows is decided inside `create_oil_evidence_section`, see section 6). Showing it does not change the alert's sources: "Fuente", "Fuentes de evidencia", "Con Tribología", the counts and the AI text still read the alert's own data.

Render order is always: alert header card → Telemetry (if shown) → Oil (always) → Maintenance (if shown).

A clientside callback scrolls the page to top whenever `alert-detail-content` changes (avoids the browser preserving mid-page scroll position when a large new detail render swaps in).

### Alert header card (`_alert_case_header`)
Uses `prepare_alert_rows`/`parse_ia_message_sections` (see §6) to show Unidad/Sistema/Componente/Fecha/Fuente, then a 3-column "Análisis inteligente" block: Diagnóstico / Causa probable / Acción recomendada.

---

## 5. Telemetry Evidence

- Row selection (`_select_telemetry_alert_data`): matches `AlertID ∈ {TelemetryID, FusionID}` **AND** `Unit == UnitId` (AlertID is only unique per-unit, not globally — this AND is required for correctness).
- Alert time used for windowing is `alert_row['Timestamp']`, **not** the telemetry row's `TimeStart` (comment in code: `TimeStart` is just the window start, not the actual alert moment).
- **Time window is 90 minutes before / 10 minutes after the alert** (`M1=90, M2=10`, hardcoded locally inside `create_sensor_trends_chart_golden`/`create_gps_route_map_golden` in `alerts_charts.py`). The module-level `M1=60`/`M2=10` constants at the top of `alerts_callbacks.py` are dead/unused — **the design doc's "M1=60min" is wrong; the real window is 90 minutes before.**
- Chart-panel exclusion list: `Payload`, `EngSpd`, `GroundSpd`, `EngLoad` are excluded from sensor-trend subplot panels (still used for KPI cards).
- One subplot per remaining feature, shared x-axis, line colored gray with markers colored by operational `State`; lines are gap-segmented (`_split_gap_segments`, breaks at >3× median sample interval) so real data gaps don't render as straight interpolated lines. Upper/lower limit lines drawn dashed. A red highlight box (±30s, ±1 value) marks the specific feature that triggered the alert (`Trigger` column, case-insensitive match). A vertical dotted line marks `alert_time` on every panel.
- Client-aware fallback: for Capstone clients, `engine_speed_rpm`/`engine_load_pct` canonical columns fall back to legacy CDA aliases (`EngSpd_Value`/`EngLoad_Value`) if the canonical one has no numeric data.
- GPS map: window is `[alert_time-90min, alert_time]` **only** (does not extend +10min after, unlike the sensor chart). Flat orange markers (`#ea6648`) for the route, a distinct white+red marker for the closest-to-alert point. Style `satellite-streets`, zoom 14. **No continuous Reds colorscale gradient** as the design doc describes — that's not implemented.
- Context KPIs: **4 cards** (not 3 as documented) — Elevación (gradient of before/after GPS elevation), Carga/Payload (`Payload_Value` numeric tonnage — not the categorical `EstadoCarga` "Cargado/Vacío" the doc describes; that logic only exists in unused legacy code), Carga de Motor (`EngLoad` family), Velocidad Motor (`EngSpd` family, RPM). Column fallback chains handle both Capstone-canonical and CDA-legacy column names.

---

## 6. Oil Evidence

Far more elaborate than either doc describes — read this section, not the docs, before touching oil evidence code.

- **Which sample** (`create_oil_evidence_section`):
  - An alert that references a sample (`TribologyID`; EMIN: `oil_report_reference`, which also reads `OilReportNumber`) shows that sample: `oil_classified[sampleNumber == reference]`, badge "Estado: <status>". A reference that is not found keeps its warning; no other sample replaces it.
  - Any other alert shows the unit's **last sample** (`src/data/alert_oil_sample.py::last_oil_sample`): same unit (`BULL-027` matches `BULL_027`, via `src/data/unit_ids.py`), the oil compartment of the alert's component, `reportDate` on or before the alert's local day (dates only), the latest `sampleDate` of those. Badge "Última muestra: <status>", plus the sample ID, sampling date with the days before the alert, report date, oil hours and oil-hour range. If there is none: grey "Sin muestra" and its reason (component without a compartment / nothing reported by the alert date / no oil data).
  - **Which compartment** is an explicit table, `config/alert_oil_compartments.yaml`: (`sistema`, `componente`) of the alert -> oil `componentName`, per client, read when the file changes. Never matched by text similarity; a pair that could belong to several compartments is left `null`. Capstone and CDA are complete (CDA's `Frenos` and `Direccion` pairs are unmapped on purpose); EMIN is partial and grows gradually. `documentation/alerts_v2_dashboard_spec/oil_compartment_mapping_review.md` lists every pair with its alert count.
  - Badge colours (`labels.oil_status_badge_color`): Normal green, Alerta amber, Anormal red, Sin muestra grey. Applies to referenced samples too.
  - A missing limits file or essay list only replaces the charts with a warning (`_oil_charts`); the sample's badges stay.
  - For a last sample, Tendencia starts at the sample's date when that is older than its default 12 months (`extend_to`); its history is still the whole unit/compartment history, samples reported after the alert included.
- `machine = oil_report['machineName']`; component key falls back `componentNameNormalized` → `componentName`; `oilHourRange` used to select the age-stratified limit tier.
- **Two tabbed sub-views**, both pre-rendered, toggled client-side via CSS (`toggle_oil_evidence_view` just flips `display:block/none`, doesn't re-render):
  - **Tendencia** (default): full equipment/component history for the same `unitId`+`componentName`, reusing the shared 9-chart grid `build_oil_time_series_grid()` from `dashboard/components/oil_charts.py` — the same component used in `Monitoring > Oil > Details`. Has its own isolated date-range picker (default: latest sample date minus 12 months) that only affects this chart, via `alert-oil-tendencia-context` store.
  - **Último Ensayo**: per essay-group (`GroupElement` from `essays_elements.xlsx`, e.g. Desgaste/Aditivos first, then alphabetical) radar chart + status table, using **four-limit Stewart classification (v2.8: LIC/LIM/LSM/LSC, 5-tier status)** — not the simple 2-tier normal/alert threshold model the design doc describes. Groups with no essays that have resolvable limits are skipped entirely. Radar values are normalized 0–100 via piecewise mapping around the four limits; rings drawn at r=20/40/60/80 for LIC/LIM/LSM/LSC (or just 60/80 if no lower limits). An oil-age badge ("Aceite Fresco <1000h" / "Aceite Envejecido ≥1000h" / unknown) is shown based on `oilHourRange`.

---

## 7. Maintenance Evidence

Matches the docs reasonably well:
- Gated only by `Semana_Resumen_Mantencion` being non-null (independent of `Trigger_type`).
- Loads `data/mantentions/golden/{client}/{week}.csv` fresh every render (no cache), filters to the alert's `UnitId`.
- `create_maintenance_display` (`alerts_tables.py`): shows `Summary` text if present, then parses `Tasks_List` JSON (`{date: {SYSTEM: [tasks]}}`), matching the alert's `sistema` **case-insensitively** against the task systems; if no date matches the alert's system, shows a specific "no activities for {system}" warning rather than a generic empty message.

---

## 8. Deviations from the Existing Docs (read before trusting either doc on a specific claim)

**`dashboard_overview.md` — stale in several concrete ways:**
- 4 KPI cards documented → actually 3 (no %Telemetría/%Tribología cards rendered).
- Trigger-type treemap documented as a live chart → exists in code (`create_trigger_distribution_treemap`) but is never called; not part of the live UI.
- "Month" chart documented → actually a **weekly** chart, rendered into an id still named `alerts-month-distribution-chart`.
- Navigation "Method 1" (row click alone navigates) is wrong — a row click only opens an inline summary card; a button inside that card does the navigating. "Method 2" (separate nav-card dropdown, `general-alert-selector`) doesn't exist at all.
- Telemetry window `M1=60min` documented → actually 90 minutes.
- GPS map "Reds colorscale gradient" documented → actually flat single-color markers with one highlighted alert point.
- Context KPIs: 3 documented (incl. categorical `EstadoCarga` payload) → actually 4, with `Payload_Value` as a numeric tonnage.
- Oil evidence section is described as a simple single radar + flat status table → actual implementation has a Tendencia/Último-Ensayo tab split, per-essay-group radars, and four-limit (v2.8) Stewart classification — none of this is in the doc.
- State color map documented with 3 states → code handles many more states plus multiple text-encoding variants of each.

**`alerts_data_contracts.md` — stale on exactly two fields despite claiming "aligned with implementation, ground truth" (v1.1 changelog):**
- Doc says the timestamp column was renamed `Timestamp → Fecha`. **Code still uses `Timestamp` everywhere.**
- Doc says the oil-reference column was renamed `TribologyID → OilReportNumber`. **Code still uses `TribologyID` everywhere.**
- Every other column name/value documented there (`sistema`/`subsistema`/`componente`, `Trigger_type` enum, `has_telemetry`/`has_tribology` derivation, `Semana_Resumen_Mantencion` format) does match the code.

**Implemented but undocumented in either doc:**
- Desde/Hasta date inputs on the General tab (default: last 4 weeks) — the docs only describe chart click-filtering, not a date filter.
- The "Filtros activos" bar (individually removable chips + "Limpiar todo"), and the auto-reset of cross-filters on client switch.
- The decision-summary card under the General table, which is the real navigation entry point.
- Scroll-to-top clientside callback on Detail-tab re-render.
- Oil Tendencia/Último-Ensayo split and the four-limit v2.8 Stewart classification system.
- Spanish label-translation layer (`translate_alert_system`/`translate_alert_component`/`_translate_signal_text`) applied to system/component names and to in-text signal references inside AI diagnosis text.
- Capstone-vs-CDA client branching throughout `alerts_charts.py` (different column aliases, different AI-message JSON vs. regex parsing in `parse_ia_message_sections`) — the docs don't acknowledge multiple client data contracts at all.
- Trigger-feature highlight box and gap-segmented line rendering in the sensor trends chart.

---

## 9. Practical Notes for an Agent Making Changes Here

- Don't trust component **names/ids** as descriptions of what they render — `alerts-month-distribution-chart` renders a weekly chart; verify against the callback output, not the id.
- Don't assume the static builder functions in `tab_alerts_detail.py` (`create_alert_detail_content`, `create_oil_status_display`) reflect current behavior — they're unused; the real Detail-tab content is built inline in `alerts_callbacks.py`.
- Two live tables exist for alerts (`create_alerts_report_table` = live, used; `create_alerts_datatable` = legacy, unused) — check which one a change actually needs to touch.
- `M1`/`M2` in `alerts_callbacks.py` are dead constants; the real telemetry window constants live inside `alerts_charts.py`'s chart-building functions.
- If a change touches column names (`Timestamp`, `TribologyID`, etc.), verify against `src/data/loaders.py` and the actual CSV/parquet, not against `alerts_data_contracts.md`.
- Both design docs need a refresh pass; if you fix something in code, consider flagging (not necessarily fixing) the corresponding stale doc section rather than silently letting drift continue.

---

## 10. Alerts V2 page (spec 2, 2026-12-06) — read this before touching anything above

Everything in §2–§7 describes **today's page**, which is what runs in production. The V2 page is built next to it and stays off until spec 3 flips one switch. Specs: `documentation/alerts_v2_dashboard_spec/` (`spec_1…`, `spec_2_alerts_v2_rewiring.md`); open data gaps: `missing_items_pipeline.md`.

**One switch, one config file.** `config/alerts_v2.yaml`: `enabled` (global, never per client; `ALERTS_V2_ENABLED=1/0` overrides it for one process), the named alert sets (`test`, `live`) and where each lives, each client's `alert_source`, the telemetry root, the live limits folder, the oil-compartment table. Nothing else names `test/` or `_prueba_modelo_v2/` (a test checks; `telemetry_health.py` is a different, older feature). `ALERTS_V2_SOURCES="capstone=live"` reads another set for one process: Capstone's oil and multi-technique alerts exist only in `live`. Ask `src.data.alerts_v2.config.active(client)` — never read the flag yourself.

**Data (`src/data/alerts_v2/`).** `config` → `store` (alerts / evidence / analyses / pre-alerts; single files **and** month partitions; evidence is read for one alert and filtered by role / `ref_type`) → `frame.alert_frame(client)` (one row per `alert_id`, a legacy-shaped superset: `FusionID`, `UnitId`, `Timestamp` (UTC-naive `first_observed_at`), `alert_date` (the Chile day), `Trigger_type`, `sistema`, `subsistema`, `mensaje_ia`, plus `alert_type`, `trigger_source`, `severity`, `ai_diagnosis`, `ai_checks` …) → `readers` (what the loaders call). `systems` = Sistema / Subsistema rules, `analysis_text` = the two analysis boxes, `oil` = compartment table + sample lookup, `telemetry` = minute signals, limits, daily summaries, events, component status, `status` = the badge rules (pure), `detail` = everything the Vista Detallada needs (context, windows, trends; no Dash). The dashboard never recalculates an alert's type, severity or counts.

**Consumers are switched at the loader level**, not per screen: `src/data/loaders.py` (`load_alerts_for_scope`, `load_alerts_since`, `latest_alert_timestamp`, `load_alert_units`, `load_alert_by_id`, `load_alert_index`, `client_has_alert_partitions`), so Resumen > Unidad, Hot Sheet, Menace Control, the e-mail, the reports and fleet status follow without changes. The unit filter (`@unit_filter.scoped`) stays on those loaders. Campbell AI (`src/campbell_ai/data.py`) resolves its `alerts` dataset to the V2 folder; its per-alert telemetry dataset (`alerts_detail`) stays unavailable under V2. Freshness (`src/data/catalog.py`, `source_freshness.py`) probes the V2 files.

**UI.** Vista General: `dashboard/components/alerts_v2_general.py` (4-level treemap Gatillo → Sistema → Subsistema → Señal / Anomalía, table, selected-row card), reached from the `_v2_page(client)` branches of `alerts_callbacks.py`. Vista Detallada: `dashboard/components/alerts_v2_detail.py::build_v2_detail` (header, two badges, analysis boxes, trigger-first evidence sections, sub-tabs "Ventana de la alerta" / "Tendencia"); `dashboard/callbacks/alerts_v2_callbacks.py` is one clientside callback for the sub-tab switch. The signal chart (`alert_signal_grid.py`) gained optional limit levels (`LimitLevel`) — legacy panels draw as before.

**Rules that are easy to break.** A telemetry-triggered alert never shows telemetry Normal / Sin datos (severity decides, `status.py`). Data after the alert only feeds the "Información posterior" note. Limits are read at the **pre-alert's** `limits_version` (an oil alert uses the corroborating telemetry pre-alert's); a missing version says "Límites no disponibles" and never falls back to another. A week without data is "sin datos", never 0; the weekly share pools minutes (last 4 vs previous 8), it does not average percentages; only `operating_state = ALL` rows of `signal_daily` count. A FAILED analysis is never shown; with no usable one the alert's `summary` is the diagnosis. English shows the Spanish analysis until one exists. CDA maintenance is "No disponible", Capstone has no maintenance section, EMIN keeps today's.

**Tests.** `tests/alerts_v2_support.py` builds a small V2 world under `tmp_path` (never the sample data); `tests/test_alerts_v2_data.py`, `test_alerts_v2_detail.py`, `test_alerts_v2_page.py`. Browser harness used while building: a small Dash app wrapping `tab_alerts.create_layout` with `unit_filter._viewer_kind` patched to admin (the Capstone 10-unit allow-list hides most units from a non-admin).

**Addendum 2 (2026-12-07) — what changed after the first review.**

- **Names.** Telemetry sub-tabs: "Tendencia" = the minute-level view around the alert (was "Ventana de la alerta"); "Análisis de criticidad" = the 12-week view (was "Tendencia"). Internal ids/values (`TAB_WINDOW`, `TAB_TREND`, `v2.signal_window`, `v2.trend`) did not change; only the i18n labels `alerts_v2.tab_window` / `alerts_v2.tab_trend`. The oil section keeps its own "Tendencia" / "Último ensayo".
- **Treemap.** Each trigger is a frame with a header band: Telemetría `#1d4ed8` (white text), Aceite `#facc15` (dark text), constants `GATILLO_COLORS` in `alerts_v2_general.py`; a system keeps its fixed spec-1 colour under both triggers and no cell below the trigger uses the trigger colours. Plotly writes the LABEL (never `text`) in the header of a cell with children, so those cells' labels carry the count (`Telemetría (78)`, `Motor (32)`). The mockup's pale "plate" is not drawn: the system cells cover it completely.
- **Why "Tendencia" showed no data (cause).** The reader looked for `{telemetry root}/silver/signals_minute/iso_year=*/iso_week=*/part-0.parquet`; the data mirror skips `telemetry/*/silver/signals_minute/` (`EXCLUDED_KEYS` in `src/data/s3_downloader.py`, same on this branch) and the folders under `_prueba_modelo_v2` were empty on the dashboard machine. The reader also asked for columns (`unit_id`, `ts`, `gps_lat` ...) the weekly files do not have.
- **New source.** `telemetry.minute_signals` reads `telemetry/silver/{client}/Telemetry_Wide_With_States/Week{WW}Year{YYYY}.parquet` (`minute_series` in `config/alerts_v2.yaml`): keys `Unit` / `Fecha`, GPS `GPSLat/GPSLon/GPSElevation`, signals by column name (case-insensitive). Verified on the sample data: ISO week numbering (a Capstone week follows the Chile day, so the files of the day before and after the window are also opened); `Fecha` is UTC in both clients (CDA stores no zone: its values match the peak time of the daily events to the minute); every CDA (644) and Capstone (479) signal alert of the test sets has its unit and signal in the file of its week. The state of a minute is `Estado` (CDA: `Operacional` → `OPERATIONAL`, `Ralenti` → `IDLE`, `ND` → `UNKNOWN`) or `EstadoMaquina` (Capstone: `POTENCIA`, `TRANSICION`, `RALENTI`, `ALTA_EN_VACIO`), written like the limits' `operating_state`. When none of the minutes' states is one the limits are written for, no limit is drawn and the page says why (`limits_reason = states`); a missing version keeps `limits_reason = version`. Files exist up to 2026-07-18 (CDA) and 2026-11-30 (Capstone): outside that the page says "Sin datos de minuto para este período."; EMIN keeps its event timeline.
- **Criticality bars.** `signal_daily` counts are cumulative: `n_critical <= n_condemning <= n_marginal <= n_evaluated` on every `ALL` row of both clients (adding the three would exceed `n_evaluated` on 0.2-0.4 % of rows). Bar total = `n_marginal / n_evaluated` (unchanged, the headline uses it); red = `n_condemning / n_evaluated`; yellow = the difference. Yellow `#e0a400` below, red `#d62839` above, previous 8 weeks lightened; legend is HTML above the chart.
- **Oil limits.** Cause: `load_stewart_limits_four` keys the dict by the file's text (`CDA`, `camion`, `transmision`); the V2 page passed the client selector's `cda`, so `client not in limits` failed for every sample. Fix: `src/data/oil_limits_lookup.py::find_component_limits` (case, accents and spaces never decide; a miss says which step failed), used by the alerts page (both callbacks) and by the two lookups of `reports_callbacks.py`. The `oilHourRange` row rule is untouched. Capstone has limits only for `motor diesel`, so any other Capstone component keeps a (correct) message that names the key.
- **Tests.** `tests/test_alerts_v2_minutes.py`, `tests/test_oil_limits_lookup.py`, plus additions in `test_alerts_v2_page.py`. The synthetic world writes a weekly wide file (`write_wide_week`) instead of `signals_minute`.


## Alerts V2 — evidence layer (spec_alerts_telemetry_evidence v1.0, 2026-12-07)

Replaces spec 2 change 8.1/8.2 and addendum 2 sections 2-3 for Alertas > Evidencia de Telemetría. Not live until spec 3 (`enabled` in `config/alerts_v2.yaml`).

- **Files.** Data: `src/data/alerts_v2/evidence.py` (fixed state, flat limits, gaps, 10-minute median, rolling median, daily table, headline, event criticality). Figures: `dashboard/components/alerts_v2_evidence_figures.py` (pure Plotly builders; `BufferedFigure` adds shapes and annotations in one flush because adding them one by one is O(n²)). View: `dashboard/components/alerts_v2_evidence.py`. Callbacks: `dashboard/callbacks/alerts_v2_callbacks.py` (view switch, "Ventana" sync and the extras toggle are clientside; Largo plazo and Criticidad are server callbacks that run only when their view or tab is shown). Keys: `alerts_v2.ev_*`. Config: `evidence:` in `config/alerts_v2.yaml` (`windows` 14/30/60/90, `default_window` 30, `smoothing_hours` 6/12, `fixed_states` operation then power).
- **Structure.** Signal alert: "Tendencia" = segmented control "Momento de la alerta" | "Largo plazo" (a tablist with arrow keys, `assets/alerts_v2_evidence.js`), and "Análisis de criticidad"; one "Ventana" shared by Largo plazo and Criticidad. An alert without a signal keeps its 24 h event timeline and has no control. Oil alerts: Momento = one chart per component signal for the sampling day (no alert marker), Largo plazo and Criticidad over the component's signals.
- **Fixed state.** First of `fixed_states` that has readings and limits (Operación, else Potencia); the limits are flat lines of that state; readings of other states are faded; a missing limit table still draws the line (state chosen on readings) and says "Límites no disponibles".
- **Largo plazo.** 10-minute median per UTC bucket of the fixed state, rolling median at full hours (6 h or 12 h, at least 6 ten-minute readings, line cut when points are more than 12 h apart), one lowest limit, "Datos recibidos" badge. One 90-day read per unit and signal (cache keyed by the files' mtime); the window only slices it.
- **Criticidad.** Daily bars from `signal_daily` (`operating_state = ALL`): yellow = `(n_marginal - n_condemning) / n_evaluated`, red = `n_condemning / n_evaluated` (the counts are cumulative, so the red part is not added on top of the marginal one). Headline = last 7 days against the 28 before, total over total, independent of the window; chip by comparing at one decimal; "—" without data. Days with no row or `n_valid = 0` are grey bands, never zero bars. Events: per-day count by severity and the share of Media + Alta.
- **Checks the ticket asks to state.** Week numbering is ISO (`Week{WW}Year{YYYY}`, a week-53 file of 2026 holds 2027-01-01; tested across two weeks and across the new year). Minute times and 10-minute buckets are UTC; days (windows, bars, headline) are Chile days. Cumulative counts: confirmed on both clients (`n_critical <= n_condemning <= n_marginal <= n_evaluated`).
- **Deviations / open points.** `n_evaluated` is the denominator of every percentage (not `n_valid`); the alert pill and the legends are HTML/annotation approximations; band labels assume nominal plot widths (1100 px full, 330 px small); no dataset carries a unit of measure, so axes and the peak label show none (data request, not sent); live Capstone alerts mostly lack `limits_version` locally.
- **Tests.** `tests/test_alerts_v2_evidence.py` (rules and the world), page tests in `test_alerts_v2_page.py`; the world's `signal_daily` now carries `n_valid` and has a no-data period.

### Evidence layer addendum (2026-12-08): controls, criticality states, clients without minute data

- **Controls.** One look for the view switch, "Ventana" and "Suavizado" (`SEG_ON`/`SEG_OFF`, `_radio_segments` in `alerts_v2_evidence.py`); every option also carries Bootstrap's `btn` classes, and the rules moved from `alerts_detail.css` to their own `assets/alerts_v2_evidence.css`. Verified in a browser on the real app's assets/callbacks (login-free layout over `dashboard.app`): click switches the panels, Left/Right moves the selection, "Ventana" is the same in both views, and with the stylesheet blocked the controls still render as a joined Bootstrap button group with a visible selected option.
- **Cause of the reported control problems: NOT reproduced.** Every `ev-*` rule was missing in the reported session (including the "Estado de los límites" chip), so that session did not apply the block appended to `alerts_detail.css` (a stale/not restarted app process or a cached stylesheet; the markup depended on those rules alone, hence default browser buttons and plain-text radios). If it persists after a restart and a hard refresh, send the browser console and the Dash callback log.
- **"Análisis de criticidad" never blank.** It used to be drawn only by a callback fired by the sub-tab change (`prevent_initial_call`), so a callback that did not fire left the card empty with no message. It is now built with the section (the daily table is small) and the callback depends only on "Ventana". States under the controls: content, loading (`dcc.Loading`), "Sin datos utilizables en los últimos {n} días." / "Sin eventos en los últimos {n} días.", or "No se pudo cargar el análisis de criticidad." (logged).
- **Clients without minute data.** `evidence.has_minute_data(client)` = weekly `Week*Year*.parquet` files exist (no client name in code). Without them "Tendencia" is the title plus one message and "Análisis de criticidad" is the daily event count by severity, for every alert type (open question O1, default taken). CDA/Capstone event alerts keep the 24 h timeline.
- **Tests.** Addendum block at the end of `tests/test_alerts_v2_evidence.py`; V2 ids added to `KNOWN_DYNAMIC_IDS` in `tests/test_w34_callback_registration.py`.

### Event severity colours, two levels (2026-12-08)

- One definition in `alerts_v2_evidence_figures.py`: `severity_color` / `severity_outline` / `severity_chip`. Baja = yellow `#e0a400` (outline / chip border `#b88600`, chip text `#0f172a`), Media and Alta = red `#d62839` (chip text white) — the same values as Alerta / Crítico in the signal charts. Media and Alta are told apart by text only (tooltip rows, chip text, `aria-label`). The three greys are gone from the section (the old `SEVERITY` dict and `SEVERITY_COLORS`/`SEVERITY_TEXT` of `alerts_v2_detail.py`).
- Events chart: two stacked segments (Baja below, Media + Alta above, zero segments not drawn, at least 2 px), legend "Severidad media o alta" / "Severidad baja" with pixel-sized swatches (the yellow one outlined) and the unchanged note, tooltip Alta / Media / Baja / Total with swatches on a white label (a separate invisible hover trace, because the two bar traces skip hover), new caption and a text alternative with the window totals. Headline unchanged (it is the red share of the total). Timeline chips use `severity_chip`.
- Deviation: the swatches inside the tooltip are text squares (a hover label cannot outline one), so the yellow one has no outline there.

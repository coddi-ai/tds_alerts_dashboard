# Technical Requirement — Build the Alerts V2 page for all clients

**Spec 2 of 3** · 2026-12-04 (revised) · Monitoreo > Alertas · `coddi-ai/tds_alerts_dashboard` (code checked at commit `e3b19c7`)

Build on top of spec 1. This **replaces** the previous version of spec 2 (which switched V2 on client by client) and the earlier `spec_alerts_v2_dashboard.md`. Data facts come from `data_inventory.md` (checked 2026-12-04).

| Related document | Use |
|---|---|
| `missing_items_pipeline.md` | What the data still lacks. Update it while building (change 9) |
| `spec_3_alerts_final_wiring.md` | Next step: study the final data, wire it and release |

### Context

- In Alerts V2 an alert can be **triggered by telemetry or by oil** (`trigger_source`). Its type (`alert_type`) is `TELEMETRY`, `OIL` or `MULTI_TECHNIQUE`.
- Data is split into `alerts`, `alert_evidence` and `ai_analyses`, joined by `alert_id`.
- V2 data is still **sample data**. The new page is built now for **CDA, Capstone and EMIN** with that data.
- The new page is **not released to users** in this spec. Until spec 3 is done, users keep the spec 1 page with today's data.

### Data to build against

Paths are under `DASHBOARD_DATA_ROOT`. All of them may still move.

| Data | Path | Notes |
|---|---|---|
| Test alerts | `alerts/{client}/gold/subsets/test/` | One file per dataset. Telemetry alerts only: CDA 645, Capstone 539, EMIN 3 |
| Capstone live alerts | `alerts/capstone/gold/{alerts,alert_evidence,ai_analyses}/` | 24 alerts. `alerts` is one file; evidence and analyses are split by month |
| Pre-alerts | `_prueba_modelo_v2/alerts/silver/{cda,capstone}/pre_alerts/` (replay), `alerts/silver/{client}/pre_alerts/` (live) | |
| Telemetry | `_prueba_modelo_v2/telemetry/{cda,capstone}/{silver,gold}/`, `telemetry/emin/gold/` | Minute signals, daily summaries, limits, events, component status |
| Live-rule limits | `telemetry/golden/{client}/limits/` | 2 levels |
| Oil | `oil/golden/{client}/classified.parquet` | Same as today |

**Alert source per client:** start with the test subset for all three. Use the Capstone live set to build and test oil and multi-technique screens. CDA's live `alerts` table is empty.

### Required Changes

#### 1. One page for every client

- Changes 2 to 9 apply to CDA, Capstone and EMIN.
- There is **no** per-client switch between today's data and V2.
- All V2 locations, and the alert source of each client, are configured in **one place**. No `test/` or `_prueba_modelo_v2/` path appears elsewhere in the code.
- This work is not deployed to production. Spec 3 releases it.

#### 2. Read V2 data

**Where:** `src/data/loaders.py`, `src/data/alert_partitions.py`, `scripts/partition_alerts.py`.

- Read both layouts: single files and month partitions.
- The alert list has one row per `alert_id`. Load evidence only for the selected alert, filtered by `role` and `ref_type` (one alert can have over 12,000 evidence rows).
- Links, the detail selector and the URL use `alert_id`.
- Resumen > Unidad, Hot Sheet, Menace Control, mailing, reports, fleet status and Campbell AI must work with V2 data for all three clients.

| Dashboard concept | V2 source |
|---|---|
| Alert ID | `alerts.alert_id` |
| Unit | `alerts.unit_id` (EMIN oil writes `BULL_027` for `BULL-027`) |
| Date used to filter and count | `alerts.alert_date` (for oil alerts, the sampling date) |
| Date and time shown | `alerts.first_observed_at` in America/Santiago time. Oil alerts: date only |
| Report date (oil alerts) | `classified.reportDate` of the trigger sample |
| Fuente: Telemetría / Tribología / Multitécnica | `alerts.alert_type` |
| Gatillo: Telemetría / Aceite | `alerts.trigger_source` |
| Signal or event | `alerts.subject_labels[0]` (telemetry trigger) |
| Anomaly type | `alerts.subject_labels[0]` (oil trigger) |
| Oil trigger sample | `OIL_SAMPLE` + `TRIGGER` evidence: `keys.sample_number` → `classified.sampleNumber` |

The evidence `dataset` text does not match the real folder names. Resolve folders from the configuration.

#### 3. Sistema and Subsistema

**Sistema:** `alerts.component_display_es`, except that **Transmisión, Diferencial and Convertidor de torque group under "Tren de fuerza"**. Colours follow spec 1.

**Subsistema:** the first rule that applies. Do not use `alert_group` (it is always `ALL`).

1. Component grouped under Tren de fuerza: the component name.
2. Oil trigger: the oil compartment of the trigger sample.
3. Telemetry trigger: `subsystem` of the trigger pre-alert; if empty, `signal_daily.subsystem` of the trigger signal.
4. Otherwise "Sin subsistema" (expected for several CDA components and for EMIN).

Show codes in Spanish: `COOLING` Refrigeración, `ECU` ECU, `LUBRICATION` Lubricación, `INTAKE` Admisión, `CYLINDERS` Cilindros, `EXHAUST` Escape, `TURBO` Turbo.

#### 4. Vista General

Mockup: `s2_01_vista_general.png`.

- **KPIs:** total alerts in the filtered set; distinct units; "Alertas multitécnicas" counts `alert_type = MULTI_TECHNIQUE`.
- **Filter:** rename "Señal / Trigger" to **"Señal / Anomalía"**. It lists signals, events and anomaly types, grouped by system.
- **Bar charts:** as after spec 1. Weeks use `alert_date`.
- **Treemap:** **Gatillo → Sistema → Subsistema → Señal (telemetry) or Tipo de anomalía (oil).**
  - Each alert counts once, by its trigger. A multi-technique alert sits only under the technique that raised it.
  - Trigger cells are neutral grey. A system keeps its colour under both triggers.
  - Fallbacks: "Sin subsistema", "Sin señal registrada", "Sin anomalía registrada".
  - Clicking a trigger cell filters by trigger (new). System and last-level cells filter as today. Subsystem cells do not filter.
- **Table:** Fecha, Unidad, Fuente, **Gatillo** (new), Sistema, **Subsistema** (replaces Componente), **Señal / Anomalía** (replaces Señal / variable), Diagnóstico. Oil rows also show the report date.

#### 5. Vista Detallada: filters and header

Mockups: `s2_02` to `s2_05`.

- **Remove** "Con Tribología" (and "Con Multitécnica" for EMIN).
- **Add** "Gatillo": Todos (default) / Telemetría / Aceite.
- **Add** "Multitécnica": Todas (default) / Sí / No.
- Header fields: Unidad, Sistema, **Subsistema** (replaces Componente), Fecha, **Gatillo** (new). Oil alerts also show the report date.
- Two status badges, one per technique (change 7), **replace** the Telemetría and Tribología chips under "Fuentes de evidencia". Mark the trigger one "(gatillo)". The maintenance chip stays.
- Callout: "Señal gatillo" for telemetry, **"Anomalía gatillo"** for oil.

#### 6. Análisis inteligente: two boxes

**Replaces** the three boxes and the "Verificar" callout. V2 has no probable cause and no verification question.

- Use the analysis with the latest `generated_at` among those with `status = OK` and `language = es`.
- **"Diagnóstico"** = the text under `Análisis:`.
- **"Comprobaciones recomendadas"** = the bullets under `Comprobaciones recomendadas:`.
- Text without those headers (the CDA template, some live texts): whole text in Diagnóstico; second box "No disponible".
- No valid analysis: Diagnóstico shows `alerts.summary`.
- The English interface shows the Spanish analysis until the pipeline delivers an English one.
- The table column "Diagnóstico" uses the same content.
- The summary card shown under the table for a selected row (`render_selected_alert_summary`) follows the same rule: diagnosis and checks, with no probable cause and no "Acción" line.

#### 7. Always show both evidence sections, with a status badge

**Where:** `update_detail_view`. Every alert shows "Evidencia de telemetría" and "Análisis de aceite". The trigger's section comes first.

**Oil: "Última muestra: Normal / Alerta / Anormal / Sin muestra"** (from `classified.report_status`)

- Oil trigger: the trigger sample, marked "muestra gatillo".
- Telemetry trigger: the `OIL_SAMPLE` evidence if present (none today). Otherwise the last sample as defined in spec 1, using `alert_date`.
- The compartment table now maps V2 `component` and `position` to `componentName`. It replaces the spec 1 table on the new page.
- Sample details, "Tendencia" and "Último ensayo" work as in spec 1.

**Telemetry: "Telemetría: Normal / Alerta / Anormal / Sin datos"**

Read the `component_status` table for the unit, component, position and `alert_date`: `NORMAL` → Normal, `WARNING` → Alerta, `ABNORMAL` → Anormal, `INSUFFICIENT_DATA` or no row → Sin datos. Then apply:

| Case | Rule |
|---|---|
| Telemetry trigger, status says Normal or Sin datos | Follow alert severity: `HIGH` → Anormal, `MEDIUM` → Alerta |
| Oil trigger, corroborated by telemetry | Worst status on the dates of the `CORROBORATION` evidence. If that gives Normal or Sin datos, show Alerta |
| Normal based only on events | Show "Normal · solo eventos" |

The status table can disagree with the alerts because they use different rule versions. The first two rules prevent a contradiction on screen.

**Both techniques**

- Badges describe each technique's data. Only `alert_type` says whether an alert is multi-technique.
- If a technique does not exist for the client or component: "No aplica".
- Data newer than the alert never changes a badge. Show it as a separate "Información posterior" note with date and status.

**Maintenance evidence**

- EMIN: as today (looked up by unit, Sistema and date).
- CDA: V2 alerts carry no maintenance week (`Semana_Resumen_Mantencion` today). The section shows **"No disponible"**. Do not take the week from today's alert files.
- Capstone: no maintenance section, as today.

#### 8. Telemetry evidence in two sub-tabs

**Where:** "Evidencia de telemetría" (`create_telemetry_evidence_section`).

- Sub-tabs **"Ventana de la alerta"** (default) and **"Tendencia"**, built like the oil section's (`alert-oil-view-selector`).
- Selecting another alert returns to the default. More sub-tabs can be added later.
- A view without data keeps its tab and explains why.

##### 8.1 Ventana de la alerta

The content depends on the alert's trigger evidence, not on the client.

**A. Signal trigger** (`TELEMETRY_SIGNAL_WINDOW`) · mockup `s2_02`

- Trigger signal with an alert-time marker and peak value.
- Draw the limit levels the rule used: 3 (Marginal, Condenatorio, Crítico) or 2 (warn, crit on live data), in each direction that exists.
- Limits depend on operating state and can change along the chart. Use the `limits_version` of the trigger pre-alert, never the active one. If they cannot be resolved: "Límites no disponibles".
- One line says what fired, from the pre-alert's `score` and `threshold`: share of minutes out of limit, or points, depending on the rule.
- Show the whole evidence period, and at least 90 minutes before and 10 after `first_observed_at`. Day rules show the whole day.
- Supporting signals (`SUPPORT` evidence and other subjects), "Mostrar señales adicionales", context indicators (N/A when absent) and GPS stay as today, inside this tab.

**B. Event trigger** (`TELEMETRY_EVENT`: all EMIN alerts and some CDA and Capstone) · mockup `s2_06`

- Timeline of the 24 hours before the alert, with the trigger events marked.
- CDA and Capstone: events of the unit and component. EMIN: all events of the unit.
- **Hide `INFO`.** Show Baja, Media and Alta. No operating-state row.
- This replaces today's empty EMIN telemetry panel.

**C. Oil trigger** · mockup `s2_04`

- Signals of the same component on the sampling day. Corroborating signals come first; the rest go under "Mostrar señales adicionales".
- If telemetry corroborated, use the day of the latest `CORROBORATION` evidence and say so. Otherwise: "Sin pre-alertas de telemetría en la ventana".
- Client without signals: the event timeline.

If there is no minute data for the period, say so instead of drawing an empty chart.

##### 8.2 Tendencia

12 weeks ending in the alert's week, with nothing after the alert date.

**Clients with signals** · mockups `s2_03`, `s2_05`

- Weekly % of evaluated time out of limit: the trigger signal, or all evaluated signals of the component when there is no single trigger signal (oil or event trigger).
- Source: `signal_daily` rows with `operating_state = ALL` only (the other rows would count the time twice). Weekly value = sum of `n_marginal` / sum of `n_evaluated`.
- Weekly telemetry pre-alerts of the component.
- Headline: last 4 weeks against the previous 8, computed from total minutes, not from an average of percentages.
- The % axis starts at 0 and goes to at least 8 %.

**EMIN** · mockup `s2_07`

- Events per week by severity (Baja, Media, Alta).
- Headline: share of Media + Alta, last 4 weeks against the previous 8.
- No pre-alert chart (there is no history for it).

A week without data reads "sin datos", **never 0**. Many alerts will not have all 12 weeks yet.

#### 9. Missing data and the missing-items list

**On screen**

- All clients get the same layout. A section or field without data **stays visible and says why**. No client gets an error or a blank panel.
- Use the specific texts defined above. Where none is defined: "Sin datos" (nothing recorded for this alert or period), "No disponible" (the pipeline does not deliver it) or "No aplica" (it does not exist for that client or component).
- Do not fill a gap with today's alert files (`alerts/golden/…`) or with invented values.

**In the list**

- While building, add to `missing_items_pipeline.md` every new gap found, in the same format: what is needed, clients, what was found, what the page shows meanwhile.
- Correct any entry that turns out to be wrong.
- The updated list is a deliverable of this spec.

### Functional Rules

- Anything not mentioned here stays as it is after spec 1, even if a mockup simplifies it.
- The dashboard never recalculates an alert's type, severity or counts.
- Missing data is never shown as Normal or as zero.
- New interface text goes through the existing translation catalogs.
- Production behaviour does not change with this spec.

### Testing notes

- The default filter (last 4 weeks) hides most test alerts. Widen the dates.
- Test oil and multi-technique screens with the Capstone live set.
- Data gaps listed in `missing_items_pipeline.md` are not dashboard defects.

### Acceptance Criteria

- [ ] The new page works for CDA, Capstone and EMIN with sample data, with no per-client switch to today's data.
- [ ] Changing a V2 location or a client's alert source needs only a configuration change.
- [ ] Production still shows the spec 1 page.
- [ ] A missing field or section is visible and says why.
- [ ] Total KPI, treemap total, sum of weekly bars and sum of unit bars (with "Otras") match for any filter.
- [ ] The treemap has the four levels and counts a multi-technique alert once.
- [ ] Transmisión, Diferencial and Convertidor de torque appear under Tren de fuerza.
- [ ] The table shows the columns in change 4, with the report date on oil rows.
- [ ] "Gatillo" and "Multitécnica" filters work; "Con Tribología" is gone.
- [ ] "Análisis inteligente" shows two boxes; a `FAILED` analysis is never shown.
- [ ] A telemetry alert with a normal oil sample shows "Última muestra: Normal".
- [ ] An oil alert shows oil first, then telemetry with its badge.
- [ ] A telemetry-triggered alert never shows telemetry as Normal or Sin datos.
- [ ] A CDA alert shows maintenance as "No disponible".
- [ ] Both sub-tabs work, and switching keeps the selected alert.
- [ ] A signal alert draws 2 or 3 limit levels according to its rule.
- [ ] An EMIN alert shows the event timeline without `INFO` events, and the event trend.
- [ ] A week without data is not shown as zero.
- [ ] Resumen > Unidad, Hot Sheet, Menace Control, mailing, reports, fleet status and Campbell AI work with V2 data for all three clients.
- [ ] `missing_items_pipeline.md` is updated.

### Optional considerations (not in scope)

- CDA brakes: show `position` (wheel) as the subsystem.
- More telemetry sub-tabs: fleet comparison, by operating state, map, alert history.
- Priority and repetition chips (dashed "Opcional" chips in the mockups).
- Default date range ending on the latest alert date.
- Marker for evidence revised after the alert.

### Mockups

Data is invented. Purple dashed boxes are notes for the team, not interface elements. "No aplica", "No disponible", "Información posterior" and empty states are not drawn.

![Vista General](s2_01_vista_general.png)

![Telemetry trigger: alert window](s2_02_telemetria_ventana.png)

![Telemetry trigger: trend](s2_03_telemetria_tendencia.png)

![Oil trigger: alert window](s2_04_aceite_ventana.png)

![Oil trigger: trend](s2_05_aceite_tendencia.png)

![Event trigger: alert window](s2_06_eventos_ventana.png)

![Event trigger, EMIN: trend](s2_07_eventos_tendencia.png)

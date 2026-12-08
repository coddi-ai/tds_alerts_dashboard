# Technical Requirement — Alerts page improvements on today's data

**Spec 1 of 2** · 2026-12-04 · Monitoreo > Alertas · `coddi-ai/tds_alerts_dashboard` (code checked at commit `e3b19c7`)

Ship this first. It uses only the data the dashboard reads today (`alerts/golden/…` and `oil/golden/…`) and does not depend on Alerts V2.

### Context

- **A system can have different colours on different charts.** The weekly chart uses one colour function and the unit chart and treemap another. Each only knows Motor, Frenos, Tren de fuerza and Dirección, so other systems get automatic colours that can change between charts or with a filter.
- **The two bar charts repeat legends** that the treemap can already explain.
- **Oil data is shown only when the alert references an oil sample** (`Mixto`). A technician never sees that the oil was Normal.

### Required Changes

#### 1. One fixed colour per system

**Where:** `dashboard/components/alerts_charts.py` (`SISTEMA_COLORS`, `_system_colors`, `_treemap_root_colors`). It must apply to:

- Vista General: "Distribución por unidad", "Evolución temporal", "Distribución por sistema".
- Resumen > Unidad: the weekly alerts chart.
- The alert summary mail (`src/mailing/alert_summary.py`).

**Expected:** all of them use this one mapping.

| System | Colour | Values in today's data |
|---|---|---|
| Motor | `#257de0` | `motor`, `Motor`, `Sistema de Motor` |
| Frenos | `#f47230` | `Frenos`, `Sistema de Frenado` |
| Tren de fuerza | `#00b894` | `Tren de Fuerza` |
| Hidráulico | `#f2a600` | `Sistema Hidráulico` |
| Electrónico y comunicaciones | `#ee7fac` | `Sistema Electrónico y Comunicaciones` |
| Implemento / Herramienta de trabajo | `#008a17` | `Implemento / Herramienta de Trabajo` |
| Dirección | `#6a4ce2` | `Direccion`, `Dirección` |
| Equipo | `#ec4647` | `Equipo` |
| Estación del Operador - Cabina | `#a0527a` | `Estación del Operador - Cabina` |

- Match on the stored value, ignoring case and accents, not on the translated label. Colours must be the same in every language.
- A filter, a selection or the sort order never changes a system's colour.
- A system that is not in the table is light grey and is logged. This **replaces** the automatic palette.
- Displayed system names do not change.
- Both bar charts stack systems in the order of the table.
- Treemap subsystem and signal cells keep today's lighter tints. The "Otras (n)" bar stays neutral and hatched.

#### 2. Remove the legends from the two bar charts

**Where:** Vista General, "Distribución por unidad" and "Evolución temporal".

- Remove the legend. The treemap is the colour reference.
- Hover still shows the system name and count. The cumulative line stays, identified by its axis title.
- The weekly chart in Resumen > Unidad **keeps** its legend, because there is no treemap next to it.

#### 3. Move the treemap to full width

**Where:** Vista General layout (`dashboard/tabs/tab_alerts_general.py`).

- **Current:** three charts share one row.
- **Expected:** "Distribución por sistema" uses a full row on top. "Distribución por unidad" and "Evolución temporal" sit side by side below it.
- Treemap levels (Sistema → Subsistema → Señal) and click-to-filter do not change.

#### 4. Show oil data on every alert

**Where:** Vista Detallada, `update_detail_view` and `create_oil_evidence_section` in `dashboard/callbacks/alerts_callbacks.py`.

- **Current:** "Análisis de aceite" appears only for alerts that include tribology.
- **Expected:** it appears on **every** alert, in the same position as today.

**Which sample to show**

| Alert | Sample | Status badge |
|---|---|---|
| References an oil sample | The referenced sample, as today | "Estado: …", as today |
| Does not reference one | The last sample available on the alert date | "Última muestra: Normal / Alerta / Anormal" or "Sin muestra" |

The **last sample** is the one that:

1. Belongs to the same unit. EMIN alerts write `BULL-027` and oil writes `BULL_027`; these must match.
2. Belongs to the oil compartment of the alert's component (see below).
3. Has `reportDate` on or before the alert date shown in the header (compare dates only).
4. Has the latest `sampleDate` among those.

For a last sample, show sample ID, sample date, report date, days between sampling and the alert, oil hours and oil-hour range. "Tendencia" and "Último ensayo" work as today for that unit and compartment, and "Último ensayo" shows this sample. If the sample is older than the default date range of "Tendencia", extend the range to include it.

**Component to oil compartment table**

Add an explicit table per client: alert (`sistema`, `componente`) → oil `componentName`. Never match by text similarity. If a component could belong to more than one compartment, leave it unmapped.

| Client | What to fill in |
|---|---|
| Capstone | All 19 component values are engine parts → `MOTOR DIESEL`, the only compartment |
| CDA | 6 component values against 10 compartments. None of the 6 is a brake or steering part, yet there are `Frenos` and `Direccion` alerts: check each `sistema` and `componente` pair before mapping |
| EMIN | 117 component values against 23 compartments. It can be completed gradually |

Send the filled table to the requirement owner for review before release.

**Badge and messages**

- Colours: Normal green, **Alerta amber**, Anormal red, Sin muestra grey. Today "Alerta" is drawn grey because `status_colors` has no entry for it; fix this for referenced samples too.
- Component not mapped: "Sin muestra: componente sin compartimento de aceite asociado".
- Mapped, but nothing reported by that date: "Sin muestra: no hay muestras informadas a la fecha de la alerta".
- If limits or the essay list are missing, still show the sample details and badge. Only the charts show the warning.

### Functional Rules

- Anything not mentioned here stays as it is today, even if a mockup simplifies it.
- Showing oil for context **does not** make an alert multi-technique. "Fuente", "Fuentes de evidencia", "Con Tribología" (and "Con Multitécnica" for EMIN), the table, the KPIs, counts and the AI text stay the same.
- A referenced sample that cannot be found keeps today's warning. Do not replace it with another sample.
- Telemetry and maintenance evidence are unchanged.
- New interface text goes through the existing translation catalogs.
- Update the tests that expect the old colour behaviour (for example `tests/test_alert_summary_email.py` and `tests/test_alerts_general_view.py`).

### Acceptance Criteria

- [ ] For each client, a system has the same colour in the three Vista General charts, the Resumen > Unidad chart and the mail.
- [ ] No filter or selection changes a system's colour.
- [ ] No system in today's data is drawn in the "unmapped" grey.
- [ ] The two Vista General bar charts have no legend, and hover shows system and count.
- [ ] The treemap is full width above both bar charts, and click-to-filter works as before.
- [ ] A telemetry alert whose last reported sample is Normal shows "Análisis de aceite" with "Última muestra: Normal".
- [ ] A sample reported after the alert date is never used as the last sample.
- [ ] An unmapped component shows "Sin muestra" with its reason.
- [ ] An EMIN `BULL-` unit finds its oil samples.
- [ ] A `Mixto` alert shows its referenced sample as before.
- [ ] "Alerta" status is amber.
- [ ] KPIs, table rows and filter results are the same before and after.

### Optional considerations (not in scope)

- Mark the alert date on the oil "Tendencia" charts.

### What spec 2 changes later

Changes 1 to 3 stay. For clients moved to Alerts V2, spec 2 changes how the oil badge is worded and how the sample is found.

### Mockups

Data is invented. Purple dashed boxes are notes for the team, not interface elements.

![Vista General: fixed colours, no legends, treemap full width](s1_01_vista_general.png)

![Vista Detallada: oil shown on a telemetry alert](s1_02_detalle_aceite.png)

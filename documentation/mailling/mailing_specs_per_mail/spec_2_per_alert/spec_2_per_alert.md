# Spec 2 — Per-alert mail (EMIN)

| | |
|---|---|
| **Mail** | One mail per alert, sent while the alert is at most 24 hours old |
| **Code** | `src/mailing/high_severity_alert.py` and `templates/high_severity_alert.html` (legacy, replaced); the new engine of PL-4; a new template |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.0 |
| **Scope** | **A (current):** Alerts V1, `consolidated_alerts.csv` through the partitions. Alerts V2 is outside this spec (decision D-14) |
| **Type** | **Replaces** the legacy high-severity mail (`spec_alerts_v1_high_severity_mail.md`). It is the "Spec 5" announced in the first pack |
| **Depends on** | PL-4 (engine, ledger, shadow mode, alert context) · PL-2 (stores) · PL-1 (per-client gate, outcome `unknown`) |
| **Mockups** | `images/per_alert_event_desktop.png`, `images/per_alert_event_phone.png`, `images/per_alert_oil_desktop.png` |
| **Source of facts** | `codebase_mailling_study.md` sections 2.3 and 5.1; plan sections 9.2.1 to 9.2.7 |

---

## Context

**Today** (study 2.3). A different per-alert mail is in `origin/main` since 2026-12-09: one mail per alert with `severity = high`, whatever its age, with the unit, a severity chip, system, event, observed time, the AI text as published and a button. It has no chart and no cause. Whether it runs in production is **NOT VERIFIED** (F-37); PL-1 checks it.

**Required** (owner): one mail per alert; an alert is eligible while its age is at most 24 hours; more criteria can be added later. The mail explains the alert, its causes and the main visualization.

**What the data allows.** EMIN has **no minute telemetry**. The weekly files of minute data do not exist for this client, and the dashboard already treats EMIN alerts as event-based (`addendum_alerts_telemetry_evidence_fixes.md`, change 3). So the main visualization is **not** a signal line. It is:

- **events per day by severity** for an event alert, the same chart as "Análisis de criticidad" in the dashboard;
- **the oil sample against its limit** for an oil alert.

Both are plain bars and text, so they can be drawn as an HTML table, like the fleet scatter. The mail transport carries HTML only (F-12) and **needs no change** (decision D-9, see change 7).

PL-4 decides *which alerts* are mailed and *when*, and hands the template an alert context (PL-4 change 6: unit, system, component, trigger type, creation time, observation time, diagnosis, causes data, link). The visualization data is **not** in that context: this spec's builder reads it (change 5). This spec decides *what the mail says*.

---

## Required Changes

### 1. What triggers a mail (rules live in PL-4)

| Rule | Value | Where defined |
|---|---|---|
| Eligibility | Age at most 24 hours, measured from `first_seen_at` (the time the partitioner first saw the alert; decision D-1). Always the first criterion; cannot be removed or raised | PL-4 changes 1, 2 |
| Other criteria | None seeded: an alert of any severity is eligible (decision D-10). More criteria can be added later from configuration | PL-4 change 2 |
| Once per alert | Ledger entry per `(source, client, alert id)`, created before sending | PL-4 change 3 |
| When it is checked | After each partitioner run finishes for the client, and in any case 30 minutes after each slot (08:30, 12:30, 16:30, 20:30) | PL-4 change 5 |
| Gate | Per client, from the partitioner run record | PL-1 change 2 |
| Recipients | List `per_alert / emin`. Seed: Coddi Técnico only, as today | PL-3 |
| Switch | Per client, **off by default**, production only | PL-4 change 5 |
| Volume | Expect more mails than the legacy one, which sent only `severity = high`. The shadow report counts them before go-live | PL-4 change 7 |

### 2. Subject, preview and header

| Element | Rule |
|---|---|
| Subject | `EMIN · Nueva alerta · {unidad} ({sistema})`. With no system: `EMIN · Nueva alerta · {unidad}` |
| Preview | `{evento} · {observada dd-mm-aaaa hh:mm}. Le pedimos revisar la unidad.` With no event: starts with the date |
| Header band `#0f172a` | Label `NUEVA ALERTA · {CLIENTE}`. Headline `{unidad} generó una alerta en el sistema {sistema}` (`{unidad} generó una alerta` with no system). Subtitle `Detectada el {dd-mm-aaaa} a las {hh:mm} (hora de Santiago)` |
| Intro line | "Le pedimos revisar la unidad. Este es el resumen de la alerta, sus posibles causas y la evidencia principal." |

This **replaces** the legacy label "Alerta de severidad alta · {cliente}" and headline "{unidad} generó una alerta de severidad alta".

### 3. Summary rows

In this order, as a two-column list:

| Row | Source and rule |
|---|---|
| Unidad | The alert's unit, as the Alertas page shows it (EMIN `BULL-027` is written the same in every block) |
| Severidad | Chip from `severity`: `high` → "Alta", `medium` → "Media", fill `#d62839`, white text. No `severity` → the row is not shown |
| Sistema | `sistema`, with a dot in the system's fixed colour (same mapping as Spec 1). Not mapped → light grey dot, logged. None → "Sin sistema" |
| Evento | The trigger as the Alertas page shows it: `Trigger_Var` for an event alert; the anomaly type for an oil alert. None → "Sin evento registrado" |
| Observada | `Timestamp` in America/Santiago, `dd-mm-aaaa hh:mm`. For an oil alert: "Muestra del {dd-mm-aaaa}" |
| Detectada | `first_seen_at` in America/Santiago, `dd-mm-aaaa hh:mm` |

**Why two times.** The 24-hour rule counts from "Detectada", the moment the platform saw the alert. "Observada" is the time of the data, which for EMIN is often many hours earlier. Showing both stops a reader from thinking the mail is late.

### 4. "Qué ocurrió" and "Posibles causas"

| Block | Source | Fallback |
|---|---|---|
| **Qué ocurrió** | The diagnosis section of `mensaje_ia` (EMIN: `**DIAGNÓSTICO DIRECTO:**`), cut by the same parser as the Alertas page (`diagnosis_display`), shown as published: not re-cased, not shortened | "No disponible" |
| **Posibles causas** | The probable-cause section of `mensaje_ia`, cut by the same parser | "No disponible" |
| **Facts under the causes** | Event alert: `dominio` (Dominio), `grupo_evento` (Grupo de evento), the last maintenance on the system (Último mantenimiento, from the maintenance evidence `_enrich_emin_alerts` adds). Oil alert: oil compartment (Compartimento), oil hours (Horas de aceite), sample status (Estado de la muestra) | A fact with no value is not shown. With no facts the list is not shown |
| **AI note** | One line under "Posibles causas": "Los textos de «Qué ocurrió» y «Posibles causas» fueron redactados por IA a partir de los datos de la alerta." | Omitted when both texts are "No disponible" |

**Engineering check 1 (before building; write the finding in the ticket).** Whether every EMIN `mensaje_ia` has a separate cause section is **NOT VERIFIED** (plan 9.2.4). Take 20 real EMIN alerts, mixed event, oil and mixed, and report how many have a diagnosis section and how many a cause section. If many lack the cause section, report it to the owner before building. Do not invent a cause from other fields.

### 5. "Evidencia principal"

The block depends on how the alert was raised. EMIN `Trigger_type` decides (Engineering check 1 lists the exact values found in the data):

| Alert | Evidence shown |
|---|---|
| **Event** (event trigger) | Events per day by severity, chart 5.1 |
| **Oil** (tribology trigger) | Oil sample against its limit, chart 5.2 |
| **Mixed** | Both blocks, events first (proposal, O-4) |

**5.1 Events per day by severity.**

1. **Data.** All events of the alert's unit, with severity Baja, Media or Alta. `INFO` is not counted. The counts come from **the same function the Alertas page uses for EMIN in "Análisis de criticidad"**. The mail defines no count of its own. The data source for EMIN events in Scope A is **NOT VERIFIED** (plan 9.2.4): **Engineering check 2** finds it and adds it to the data inventory of PL-3 change 2.
2. **Window.** The 14 days ending on the alert's day (America/Santiago day of `Timestamp`). The alert's day may be incomplete; the caption says so. Fourteen days is a proposal (O-4) so the bars stay readable at 390 px.
3. **Bars.** One bar per day, stacked: Baja at the bottom, Media above it, Alta on top. Colours from `spec_event_severity_colours.md`: Alta `#b3122a`, Media `#e5590a`, Baja `#e0a400` with a 0.8 px `#b88600` outline. A 0.8 px white line separates segments. A segment above 0 is at least 2 px high. The **total** of each non-zero day is written above its bar.
4. **Axis.** "Eventos por día", from 0 to the smallest round value at or above 1.08 times the largest daily total. X labels every 2 days, ending on the alert's day, which is in bold.
5. **Alert marker.** A dashed vertical line on the alert's day with the pill "Alerta · {dd-mm}".
6. **Headline above the chart**, as in the dashboard: "Últimos 7 días" and "28 días previos", each the share of events with severity Media or Alta (total over total), with the neutral chip "Sube ↑" / "Baja ↓" / "Sin cambio" on the first. It does not depend on the 14-day window. No events in the last 7 days: "—" and no chip. None in the previous 28: only the first figure.
7. **Legend under the chart** in text: Alta · Media · Baja · "Barra = Baja + Media + Alta". Caption: "Cada barra es un día; su altura es el número de eventos del equipo y su color la severidad: rojo es Alta, naranja es Media y amarillo es Baja. La línea punteada marca el día de la alerta, que aún no termina."
8. **No events in the window:** the chart is replaced by "Sin eventos en los últimos 14 días".

**5.2 Oil sample against its limit.**

1. **Samples.** The last 4 samples of the alert's unit and oil compartment, up to and including the trigger sample. The unit and compartment are matched as the Alertas page does (EMIN `BULL-027` against oil `BULL_027`; the component-to-compartment table of `spec_1_alerts_current_data.md`).
2. **Analyte.** The one named by the alert's trigger, for example hierro (Fe), in its unit (ppm). If it cannot be resolved the block shows "No disponible" and the facts stay.
3. **Bars.** One bar per sample, labelled with its value and unit; date `dd-mm` below. A bar above the limit is `#d62839`; the others `#257de0`.
4. **Limit.** A dashed `#d62839` line with the label "Límite {n} {unidad}". It is the limit that makes the trigger sample abnormal in the dashboard's oil section, read with the shared limit lookup (case, accents and spaces ignored). **No limit found:** bars only, and the line "Límite no disponible para este componente".
5. **Caption:** "Cada barra es una muestra de laboratorio. La línea roja es el límite de {n} {unidad}; la última muestra lo supera." (the second sentence only when it does).

### 6. Button, footer and link

1. Button "Ver la alerta en el dashboard", `#1d4ed8`, at least 48 px high. Target `/monitoring/alerts?alert=<FusionID>` under the dashboard base URL from configuration.
2. Alert ids change when Alerts V2 is switched on (F-13), so the link would stop opening the alert. The owner decides **D-14** before V2 goes live (O-2).
3. Footer: "Recibe este correo porque el aviso por cada alerta está activado para EMIN. Se envía un correo por alerta, dentro de las 24 horas desde que la plataforma la detecta. Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai." (`mailto:` link on the address).

### 7. How the charts are drawn (decision D-9)

1. **Both charts are drawn with HTML tables and inline styles**, as the fleet scatter is (`fleet_scatter_html.py`). No image, no attachment, **no change to the Lambda contract**. This **replaces** the plan's recommended default (a), the PNG with a CID attachment, because EMIN's charts are bars and text and need no real time axis. The plan's option (b) is chosen; the owner confirms (O-1).
2. The drawing in the images is the target. An HTML table draws bars in whole pixels and may look slightly coarser. Text keeps its real size on a phone: the bars narrow, the text does not shrink.
3. Minimum text 12 px; day labels and totals 13 px. Every number a bar stands for is also written as text.
4. If the owner prefers a real image later, it is a separate change to the transport.

### 8. Replacing the legacy mail

1. **During shadow mode** (PL-4 change 7) the new template is also **rendered for every alert the engine would send**, and the HTML is stored in the state store without recipient addresses. The owner reviews at least 10 of them, including every variant (event, oil, mixed, missing cause, missing system).
2. **Cut-over** is one deploy: the new mail on and the legacy mail off for EMIN, by configuration. Both on at once is refused by the configuration.
3. First activation records the alerts already present as `baseline` and sends nothing (PL-4 change 3); the legacy handled list is imported.
4. One week after the cut-over with no duplicate and no wrong mail, the legacy template, `high_severity_alert.py` and `high_severity_store.py` are removed.

### 9. Layout rules

Common mail rules of `Master_spec.md`, section C, apply: e-mail-safe HTML, a card of at most 640 px that is one column at 390 px, button at least 48 px high, contrast at least 4.5:1, every value HTML-escaped, colour never the only carrier (the system, the severity and each bar's meaning are also text).

---

## Functional Rules

1. An alert older than 24 hours is never mailed, even if it was never sent (PL-4).
2. One mail per alert, never grouped, never twice: across restarts, deploys, two machines and the Alerts V2 switch.
3. The mail is sent in every case where the alert is eligible. A missing block is stated ("No disponible"), never invented, and never stops the mail.
4. The event counts, the oil sample and its limit come from the same functions the Alertas page uses. The mail never recomputes them differently.
5. The legacy mail and the new mail are never both on for the same client.
6. Production only. A non-production machine sends nothing and writes nothing to production prefixes.
7. Times: UTC in storage, America/Santiago in the mail. Dates `dd-mm-aaaa`.
8. Everything outside the mailing, and the legacy mail until the cut-over, stays unchanged.

## Acceptance Criteria

**Content**
- [ ] An event alert mail has the six summary rows, "Qué ocurrió", "Posibles causas" with its facts, and the events-per-day chart, in that order.
- [ ] The chart has 14 bars ending on the alert's day, stacked Baja, Media, Alta, with the colours of change 5.1; the Baja segment has its outline; `INFO` is not counted.
- [ ] The total above each bar equals the day's events (spot-check one day by hand against the Alertas page).
- [ ] "Últimos 7 días" and "28 días previos" equal the dashboard's figures for the same alert, with the chip.
- [ ] An oil alert mail shows the last 4 samples, the limit line and the over-limit bar in red. With no limit it shows bars only and the line of change 5.2.4.
- [ ] A mixed alert shows both blocks, events first.
- [ ] With no diagnosis or no cause the block says "No disponible" and the mail is still sent. With no system: "Sin sistema" and no parentheses in the subject. With no event: "Sin evento registrado".
- [ ] "Observada" and "Detectada" both appear and differ when the data time is earlier; the 24-hour test uses "Detectada" (`first_seen_at`).
- [ ] The summary rows show severity "Alta" or "Media" in a chip; with no `severity` the row is not shown.
- [ ] Values with HTML characters are shown as text.

**Rendering**
- [ ] The mail contains no image and no attachment, and the charts are HTML tables. The transport contract is unchanged.
- [ ] At 390 px there is no horizontal scroll, the button is at least 48 px high, and day labels and totals are readable without zoom.
- [ ] The mail is checked in at least Gmail (web and phone) and Outlook (desktop). Findings go in the ticket.

**Flow**
- [ ] In shadow mode the rendered HTML of each would-send alert is stored, without addresses, and 10 samples were reviewed by the owner.
- [ ] After cut-over the same alert is never mailed by both the legacy and the new path. A test starts with both on and expects the configuration to be refused.
- [ ] The button opens the alert selected in Vista Detallada.
- [ ] Tests cover: subject and header with and without system; severity row present and absent; both evidence variants; no-events, no-limit and no-diagnosis cases; the 7-versus-28 headline arithmetic including "—"; the age edge (23:59 and 24:01); HTML escaping.

---

## Open items

| ID | Item | Needed from | Needed before | Default used here |
|---|---|---|---|---|
| O-1 | Confirm D-9: charts as HTML tables, no transport change | Requirement owner | Build of the template | HTML tables |
| O-2 | D-14: what the mails do when the dashboard moves to Alerts V2 (ids and links change) | Requirement owner | Any V2 switch in production | V1 only |
| O-3 | Confirm D-10 (no severity criterion), D-1 (`first_seen_at`) and D-12 (*N* = 20) | Requirement owner | Shadow mode starts | As in PL-4 |
| O-4 | Mixed alerts show both blocks; the window is 14 days; oil shows the last 4 samples | Requirement owner | Build of the template | As written |
| O-5 | Engineering checks 1 (cause section and the `Trigger_type` values), 2 (source of EMIN events) and 3 (which oil limit the dashboard marks the trigger sample against) | Engineering | Build of the template | — |

## Optional considerations (not in scope)

- A box "Acción recomendada" from the third section of `mensaje_ia`.
- A real image of the chart, if the transport is extended later.
- A daily line to Coddi Técnico listing alerts that expired unsent (PL-4 optional).
- Client contacts as recipients, once the owner wants it.

---

## Mockups

Data is illustrative. The unit names, counts and dates are invented. The 640 px images show the mail on a computer and the 390 px image shows it on a phone.

| File | Shows |
|---|---|
| `images/per_alert_event_desktop.png` | Event alert, 640 px |
| `images/per_alert_event_phone.png` | The same mail at 390 px |
| `images/per_alert_oil_desktop.png` | Oil alert. Same skeleton; the facts and the evidence block change. The button and footer are the same as the event mail |

![Event alert, 640 px](images/per_alert_event_desktop.png)

![Event alert, 390 px](images/per_alert_event_phone.png)

![Oil alert, 640 px](images/per_alert_oil_desktop.png)

---

## Appendix A. Copy (Spanish)

| Where | Text |
|---|---|
| Subject | `EMIN · Nueva alerta · {unidad} ({sistema})` |
| Preview | `{evento} · {dd-mm-aaaa hh:mm}. Le pedimos revisar la unidad.` |
| Header | Label `NUEVA ALERTA · {CLIENTE}` · headline `{unidad} generó una alerta en el sistema {sistema}` · subtitle `Detectada el {dd-mm-aaaa} a las {hh:mm} (hora de Santiago)` |
| Intro | `Le pedimos revisar la unidad. Este es el resumen de la alerta, sus posibles causas y la evidencia principal.` |
| Row labels | `Unidad` · `Severidad` · `Sistema` · `Evento` · `Observada` · `Detectada` |
| Section titles | `Qué ocurrió` · `Posibles causas` · `Evidencia principal` |
| Fact labels | Event: `Dominio` · `Grupo de evento` · `Último mantenimiento`. Oil: `Compartimento` · `Horas de aceite` · `Estado de la muestra` |
| AI note | `Los textos de «Qué ocurrió» y «Posibles causas» fueron redactados por IA a partir de los datos de la alerta.` |
| Events chart | Title `Eventos por día · últimos 14 días` · subtitle `Todos los eventos de {unidad}, sin los de severidad INFO.` · axis `Eventos por día` · pill `Alerta · {dd-mm}` |
| Headline cards | `Últimos 7 días` · `28 días previos` · `de los eventos, severidad media o alta` · chips `Sube ↑` · `Baja ↓` · `Sin cambio` |
| Legend | `Alta` · `Media` · `Baja` · `Barra = Baja + Media + Alta` |
| Events caption | `Cada barra es un día; su altura es el número de eventos del equipo y su color la severidad: rojo es Alta, naranja es Media y amarillo es Baja. La línea punteada marca el día de la alerta, que aún no termina.` |
| No events | `Sin eventos en los últimos 14 días` |
| Oil chart | Title `{analito} en aceite de {compartimento} · últimas 4 muestras` · limit label `Límite {n} {unidad}` |
| Oil caption | `Cada barra es una muestra de laboratorio. La línea roja es el límite de {n} {unidad}; la última muestra lo supera.` |
| No limit | `Límite no disponible para este componente` |
| Fallbacks | `No disponible` · `Sin sistema` · `Sin evento registrado` |
| Button | `Ver la alerta en el dashboard` |
| Footer | `Recibe este correo porque el aviso por cada alerta está activado para EMIN. Se envía un correo por alerta, dentro de las 24 horas desde que la plataforma la detecta. Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai.` |

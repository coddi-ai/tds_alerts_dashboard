# MASTER SPEC — Mailing: one spec per mail (read this first)

| | |
|---|---|
| **Purpose** | Entry point of this pack. It lists the three mail specs, the order in which the team works through them, what must be true to start and finish each one, and the rules every mail shares |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.0 |
| **Scopes** | **A (current):** Alerts V1, `consolidated_alerts.csv`. **B (future):** Alerts V2, extension points only |
| **Mockups** | Live canvas (can be commented on): `https://claude.ai/artifact/JGXoq3CZw63JiQonxNZN4D`. The `images/` folders of this pack are exports of its artboards |

---

## A. What is in this pack

```
Master_spec.md                          this file
spec_1_weekly_summary/
    spec_1_weekly_summary.md            Weekly summary of alerts: CDA, EMIN, Capstone
    images/                             weekly_summary_desktop.png, weekly_summary_phone.png
spec_2_per_alert/
    spec_2_per_alert.md                 Per-alert mail: EMIN, 24-hour rule
    images/                             per_alert_event_desktop.png, per_alert_event_phone.png, per_alert_oil_desktop.png
spec_3_fleet_history/
    spec_3_fleet_history.md             Análisis histórico de flota: Problemas críticos (Mon) and Evolución (Thu)
    images/                             fleet_critical_*.png, fleet_evolution_*.png (desktop and phone)
```

| Spec | Mail | Clients | Gist |
|---|---|---|---|
| **1** | Weekly summary of alerts | CDA, EMIN, Capstone | One mail per client per week, last complete Monday–Sunday week; day and hour per client; CDA added |
| **2** | Per-alert mail | EMIN | One mail per alert while it is at most 24 hours old; explains the alert, its causes and the main visualization; replaces the legacy high-severity mail |
| **3** | Fleet-history mails | EMIN | Monday 16:30: units in critical state. Thursday 18:00: how they changed. Already built; this spec is the contract and the remaining work |

**How this pack fits the first pack.** The first pack (`mailing_specs_pack.zip`) holds the **platform** specs: safety fixes, stores and partitioner contract, the `mailing` container and frontend, and the per-alert engine. Its numbering collides with this pack's, so here they are called **PL-1 to PL-4**:

| Here | First-pack file | Content |
|---|---|---|
| PL-1 | `01_spec_safety_fixes.md` | Production verification note, per-client gate, outcome `unknown`, V1 pin, test baseline |
| PL-2 | `02_spec_stores_and_partitioner_contract.md` | State store, config store, run record, mails moved onto the stores |
| PL-3 | `03_spec_container_and_frontend.md` | `mailing` container, management frontend, constants removed |
| PL-4 | `04_spec_per_alert_engine.md` | Creation time, eligibility engine, ledger, shadow mode |

The first pack's `00_MASTER_SPEC.md` stays valid for the platform order and for the decisions **D-1 to D-15**. The "Spec 5" it announced (per-alert content and the switch from the legacy mail) is written here as **Spec 2**.

**Division of work.** The platform specs decide *where mail runs, when, to whom, and how it is protected*. These three specs decide *what each mail contains*. Each spec says which platform change it relies on.

---

## B. Order of work

### 1. Step by step

| Step | Spec | Start when | Done when | Runs with |
|---|---|---|---|---|
| **1** | **PL-1, then PL-2** (first pack) | Now | As those specs say: verification note delivered; per-client gate and outcome `unknown` deployed; stores live with reads from S3 | — |
| **2** | **Spec 1** — Weekly summary | PL-2 change 5 (weekly summary on the stores) is done. Changes 1 to 3 and 6 of Spec 1 first; the visual changes wait for owner input O-1 | Spec 1's acceptance criteria hold; EMIN and Capstone have each sent one weekly mail from the stores; CDA is enabled, or its deferral is written in the ticket | PL-3 |
| **3** | **Spec 2** — Per-alert mail | **PL-4 starts as soon as PL-2 is done**, because its shadow mode lasts at least two weeks. Spec 2's template is built once PL-4 change 6 (alert context) is delivered and Spec 2's engineering checks 1 and 2 are written up. **Go-live** needs the approved shadow report and owner answers O-1 to O-3 of Spec 2 | Cut-over done: new mail on, legacy mail off; one week with no duplicate and no wrong mail; legacy code removed | PL-3, Spec 3 |
| **4** | **Spec 3** — Fleet-history mails | PL-2 change 6 (fleet mails on the stores) is done. It can start while Spec 2 waits in shadow mode | Spec 3's acceptance criteria hold; one Monday and one Thursday mail compared with the images; recipients from their own lists | PL-3, Spec 2 |

**PL-3** (container and frontend) runs in parallel from step 2. Until it is live, each mail's settings are the seed values written in its spec, and the recipients are today's. After its cut-over, schedule, recipients and switches come only from the config store.

### 2. Critical path

`PL-1` → `PL-2` → `PL-4` (shadow mode, at least two weeks) → **Spec 2 go-live**.

Spec 1 and Spec 3 finish during the shadow weeks, so the wait costs nothing. If PL-4 starts late, Spec 2 is the last thing to ship.

### 3. Order inside each spec

| Spec | Order |
|---|---|
| 1 | Changes 1, 2, 3 and 6 (behaviour, independent of the layout) → change 4 and 5 (layout and subject) once O-1 and O-2 are answered → change 7 check |
| 2 | Engineering checks 1 and 2 → changes 2, 3, 4 (header, rows, texts) → change 5 (evidence, events first, then oil) → change 7 (render in shadow mode) → change 8 (cut-over) |
| 3 | Change 9 first: compare a mail built from production data with the images → changes 1 and 6 (settings and recipients from the stores) → change 7 (delivery record, when its code is merged) → change 8 (optional) |

### 4. Rule for every step

A step starts only when its **Start when** is true and ends only when its **Done when** is true. The evidence (screenshots, logs, test results) is recorded in the ticket. A spec ships on its own with the rollback its platform spec describes. No spec changes what a client receives except Spec 2 at its cut-over, and Spec 1 once the layout is approved.

---

## C. Common mail rules (apply to all three specs)

| # | Rule |
|---|---|
| C-1 | **Language and format.** Spanish. Dates `dd-mm-aaaa`, times 24 hours, always America/Santiago. Decimal comma in numbers shown to people. All text goes through the existing translation catalogs |
| C-2 | **Layout.** E-mail-safe HTML: table layout, inline styles, Arial/Helvetica. A centred card of at most 640 px that becomes one full-width column at 390 px with no horizontal scroll. Header band `#0f172a` |
| C-3 | **Button.** `#1d4ed8` with white text, at least 48 px high, label as each spec says. The dashboard base URL comes from configuration (production `https://poc.tds.coddi.ai/alerts-dashboard/`) |
| C-4 | **Colour is never the only carrier.** Systems, severities, levels and bar meanings are also written as text. Text contrast is at least 4.5:1 |
| C-5 | **Colours come from one place each.** System colours: the fixed mapping (Motor `#257de0`, Frenos `#f47230`, Tren de fuerza `#00b894`, Hidráulico `#f2a600`, Electrónico y comunicaciones `#ee7fac`, Implemento `#008a17`, Dirección `#6a4ce2`, Equipo `#ec4647`, Cabina `#a0527a`). Alert severity chip: Alta and Media `#d62839`. Event severity in charts: Alta `#b3122a`, Media `#e5590a`, Baja `#e0a400` (`spec_event_severity_colours.md`). Fleet levels: the shared level mapping. A colour is never computed from a filter or a selection |
| C-6 | **Footer.** Why the person receives the mail, when it is sent, and the support contact `tds@coddi.ai` as a `mailto:` link, with "Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai." |
| C-7 | **Transport carries HTML only** (F-12). No image and no attachment. Charts are drawn with HTML tables and inline styles. A real image would be a separate change to the mail Lambda |
| C-8 | **Escaping.** Every value that comes from data is HTML-escaped |
| C-9 | **Missing is stated.** A missing value reads "No disponible" or its own message. It is never shown as zero and never invented. A missing block does not stop a mail unless its spec says so |
| C-10 | **Production only.** Other environments send nothing and never write to production prefixes. Manual sends outside production go only to Coddi contacts (D-6) |
| C-11 | **No e-mail address** in any log line or send record |
| C-12 | **Real clients.** Before go-live each new or changed template is checked in Gmail (web and phone) and in Outlook (desktop). Findings go in the ticket |

---

## D. Inputs and decisions

### 1. What is needed from the requirement owner

| Input | Spec | Needed before |
|---|---|---|
| A screenshot of the weekly mail sent today to EMIN and to Capstone, and approval of (or changes to) the layout in the mockup (O-1) | 1 | The visual changes of Spec 1 |
| Approve the new subject and preview of the weekly mail (O-2) | 1 | Spec 1 change 5 |
| CDA: recipients, send day and hour, and whether an empty week is sent (O-3) | 1 | Enabling CDA |
| Language of the Capstone and CDA mails (O-4) | 1 | Visual changes of Spec 1 |
| Confirm **D-9**: the per-alert charts are HTML tables, no transport change | 2 | Build of Spec 2's template |
| Answer **D-14**: what the alert mails do when the dashboard moves to Alerts V2 | 2 | Any V2 switch in production |
| Confirm D-1, D-10, D-12 and D-15 | 2 (and PL-1, PL-4) | Shadow mode starts |
| Mixed alerts show both evidence blocks; 14-day window; last 4 oil samples (O-4 of Spec 2) | 2 | Build of Spec 2's template |
| Return the Monday fleet mail to 08:00, after the probe records | 3 | Not blocking |
| Everything the first pack's master asks for: a person with production access, D-2, D-4 | PL-1, PL-3 | As that master says |

### 2. What changed against the first pack

| Item | Change | Why |
|---|---|---|
| Per-alert content ("Spec 5") | Written here as Spec 2 | The owner approved the mockups |
| **D-9** visualization | Was open, with the plan recommending a PNG attached to the mail. This pack **proposes HTML tables**, no transport change | EMIN has no minute telemetry. Its evidence is bars (events per day, oil samples), which HTML tables draw well |
| Per-alert "main visualization" | Events per day by severity (event alerts) or oil sample against limit (oil alerts), **not** a signal line | Same reason. The first mockup drew a temperature line; it could not be built for EMIN and was replaced |
| "Posibles causas" | Rests on `mensaje_ia` having a cause section. **NOT VERIFIED** | Spec 2 has the check and the fallback |
| Fleet mails | The two earlier specs are merged into one contract | They were written at different times and the second replaced parts of the first |
| Weekly layout | **Draft** until the owner compares it with the mail in production | The production layout was not in the project documents |

---

## Functional Rules

1. Work goes in the order of section B. A later step does not start before its **Start when** is true.
2. Every mail follows section C. A spec may add rules; it never relaxes one.
3. Scope A only. Scope B is limited to the extension points of the first pack (every key and record carries a `source`, `v1` or `v2`).
4. A statement in a spec marked **NOT VERIFIED** is checked by the engineering check the spec names, and the result goes in the ticket. It is never assumed.
5. Anything outside the mailing stays unchanged: Alertas page, Resumen > Unidad, Hot Sheet, Menace Control, reports, fleet status and Campbell AI.

## Acceptance Criteria

- [ ] Steps 1 to 4 are done in the order of section B, and Spec 3 did not wait for Spec 2's shadow mode to end.
- [ ] Every owner input of section D.1 is answered before the step that needs it starts.
- [ ] Every template of the three specs is checked against section C, including C-12.
- [ ] No mail contains an image or an attachment.
- [ ] D-14 is answered before any V2 switch in production.

## Optional considerations (not in scope)

- Moving the partitioner out of the dashboard process, after the checks in the first pack's master.
- A shared HTML-table bar component used by the per-alert charts and the fleet scatter.
- A preview screen in the frontend that renders each mail from test data.

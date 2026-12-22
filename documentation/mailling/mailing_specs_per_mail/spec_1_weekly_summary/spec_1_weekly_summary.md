# Spec 1 — Weekly summary of alerts (CDA, EMIN, Capstone)

| | |
|---|---|
| **Mail** | Weekly summary of alerts. One mail per client per week |
| **Code** | `src/mailing/` — `alert_summary.py`, `alert_stats.py`, `periods.py`, `templates/alert_summary.html`, `config.py` |
| **Repository** | `coddi-ai/tds_alerts_dashboard` |
| **Date / version** | 2026-12-21 · v1.0 |
| **Scope** | **A (current):** Alerts V1, `consolidated_alerts.csv` through the weekly partitions. The mail never follows the Alerts V2 switch (Platform spec PL-1, change 4) |
| **Type** | Change to an existing mail, plus one new client (CDA) |
| **Depends on** | PL-1 (per-client gate, outcome `unknown`, V1 pin) · PL-2 change 5 (weekly summary on the stores) · PL-3 (frontend, to edit day, hour and recipients). `PL-n` are the platform specs of the first pack; see `Master_spec.md` |
| **Mockups** | `images/weekly_summary_desktop.png`, `images/weekly_summary_phone.png`. **Draft layout**, see O-1 |
| **Source of facts** | `codebase_mailling_study.md` section 2.2 (findings `F-nn`) and `codebase_mailling_improvement_plan.md` section 9.1 |

---

## Context

**Today** (study 2.2):

- Capstone is sent on Wednesday at 08:30 and EMIN on Wednesday at 12:30. **CDA has no mail**: no schedule, recipients or display name (F-03).
- Day and hour are constants in code (F-01). The period is the last complete Monday–Sunday week before the send date.
- The subject is the same for every client: `[CODDI] Monitoreo de Alertas DD/MM/YYYY` (F-29).
- EMIN's audience is Coddi Técnico only; Capstone also reaches client contacts (F-04).
- Capstone is not sent when the week has no alerts (`MAILING_REQUIRE_ALERTS`); EMIN is.
- The builder (`alert_stats.py`) produces a ranking of units, a split by system and featured alerts.

**Required:** one weekly mail per client for CDA, EMIN and Capstone, with send day and hour set per client.

**The layout in the mockup is a draft.** The production mail was not in the project documents. The mockup is built from the blocks the builder produces. The team compares it with the mail sent today and the owner approves one layout (O-1). Changes 1 to 3 and 6 do not depend on the layout and can ship first.

---

## Required Changes

### 1. One weekly mail for each of the three clients

1. The same builder and template serve CDA, EMIN and Capstone. Only the client name, the week's data, the schedule and the recipients differ. No per-client template.
2. **CDA is added.** Display name `CDA`. It is seeded **present but disabled** (decision D-4). It can be enabled from the frontend once it has recipients. The frontend refuses to enable a client with no recipients (PL-3).
3. The display names `CDA`, `EMIN`, `Capstone` are used in the header band, the subject and the footer.

### 2. Schedule per client

| Setting | Values | Seed |
|---|---|---|
| `enabled` | yes / no | Capstone yes · EMIN yes · CDA **no** |
| `weekday` | Monday … Sunday | Wednesday for the three |
| `time` | `HH:MM`, America/Santiago | Capstone 08:30 · EMIN 12:30 · CDA 08:30 |

1. The values live in the config store, key `weekly_summary / {client}` (PL-2), and are edited in the frontend (PL-3). Until PL-3 is live the seed values in the table are the only schedule.
2. **Period** (unchanged): the last complete Monday–Sunday week before the send date, in America/Santiago days. A mail sent on a Monday covers the week that ended the day before.
3. **Never twice:** one mail per client and ISO week of the period (decision D-11). Moving the day after a send does not produce a second mail for the same period.
4. **The footer's day and hour come from the setting**, never from a constant (Appendix A).
5. Production only. Any other environment sends nothing.

### 3. When the mail is not sent, and the empty week

1. **Gate:** the per-client partitioner gate (PL-1 change 2, PL-2 change 3). A gated slot is recorded `gated` with the reason, nothing is sent and there is no retry.
2. **Empty week.** A per-client setting `require_alerts` decides:
   - **true:** a period with no alerts is not sent. It is recorded `gated`, reason "sin alertas en el período", and logged (today's Capstone rule).
   - **false:** the mail is sent in the **empty form**: headline "Sin alertas esta semana", the subtitle of change 4.1, the intro line "No hubo alertas en la semana del {dd-mm-aaaa} al {dd-mm-aaaa}.", no blocks 3 to 6, and the same button and footer. If the code already has a wording for the empty week, keep it and use this one only if there is none.
   - Seed: Capstone **true**, EMIN **false**, CDA decided by the owner (O-3). Today's behaviour is kept.
3. CDA's newest alert is dated 2026-07-09 (F-03). With `require_alerts` true a CDA mail would not go out until new data arrives; with false it would go out empty every week.

### 4. Content of the mail

Blocks from top to bottom. Source of the figures: the V1 alerts of the period, prepared like the Alertas page (`prepare_alert_rows`), after the unit filter for mail (`config/unit_filter.yaml`).

| # | Block | Content and rule |
|---|---|---|
| 1 | **Header band** `#0f172a` | Label `RESUMEN SEMANAL DE ALERTAS · {CLIENTE}` (uppercase). Headline `{n} alertas en {u} equipos` (`1 alerta en 1 equipo`). Subtitle `Semana del {dd-mm-aaaa} al {dd-mm-aaaa} (lunes a domingo)` |
| 2 | **Intro line** | "Este es el resumen de las alertas de la semana. Le pedimos revisar los equipos con más alertas." |
| 3 | **Three tiles** | Alertas de la semana (`n`) · Equipos con alertas (`u`, distinct units) · Sistema con más alertas (name with its colour dot, and its count). Ties are broken as `alert_stats` does today |
| 4 | **Alertas por sistema** | One row per system with at least one alert, most alerts first. Dot and bar in the system's **fixed colour**; bar length proportional to the largest count; the name and the count are written as text |
| 5 | **Equipos con más alertas** | Table Equipo · Alertas · Sistemas (a dot and name per system of that unit). Shows the units with most alerts, as many as `alert_stats` uses today (the mockup shows 5). When there are more units than rows: "Se muestran los {N} equipos con más alertas. La lista completa está en el dashboard." |
| 6 | **Alertas destacadas** | The featured alerts `alert_stats` selects today (the mockup shows 3). Each card: unit, severity chip, system dot and name, event, "Observada el {dd-mm-aaaa hh:mm}" (America/Santiago). The builder also supplies component and diagnosis text (`diagnosis_display`); whether the card shows them is part of O-1 |
| 7 | **Button** | "Ver las alertas en el dashboard", `#1d4ed8`, at least 48 px high. Target: today's, from `DASHBOARD_URL` |
| 8 | **Footer** | Why they receive it, day and hour from the setting, support contact `tds@coddi.ai` as a `mailto:` link (Appendix A) |

Rules for the blocks:

- **System colours** are the fixed mapping, the same as the Alertas page and Vista General: Motor `#257de0`, Frenos `#f47230`, Tren de fuerza `#00b894`, Hidráulico `#f2a600`, Electrónico y comunicaciones `#ee7fac`, Implemento `#008a17`, Dirección `#6a4ce2`, Equipo `#ec4647`, Cabina `#a0527a`. A system not in the mapping gets a light grey dot and is logged. An alert with no system is counted under "Sin sistema" with a grey dot.
- **Severity chip.** Only EMIN alerts carry a severity (`severity`, `high` → "Alta", `medium` → "Media"). For CDA and Capstone the chip is not shown. Colours as the Alertas page: Alta and Media `#d62839` with white text.
- A missing value is stated, never invented: no event → "Sin evento registrado".
- The whole mail is built from alerts of the period. Nothing from outside the period is shown.

### 5. Subject and preview

- **Today:** `[CODDI] Monitoreo de Alertas DD/MM/YYYY` for every client. Keep it until the owner approves the proposal (O-2).
- **Proposal:** subject `{cliente} · Resumen semanal de alertas · {dd-mm-aaaa} al {dd-mm-aaaa}`; preview `{n} alertas en {u} equipos durante la semana. Le pedimos revisar los equipos con más alertas.` Empty form: preview `Sin alertas en la semana del {dd-mm-aaaa} al {dd-mm-aaaa}.`

### 6. Recipients

1. List `weekly_summary / {client}` in the config store (PL-2, PL-3). Contacts grouped Cliente / Coddi Técnico / Coddi Gerencia.
2. **Seed = today's resolution**: all Coddi Técnico plus the client and Gerencia contacts flagged `send_email`; **EMIN: Coddi Técnico only** (decision D-5). CDA: empty until the owner provides it (O-3).
3. E-mail addresses are never written to logs or send records.

### 7. Layout rules (all three clients)

Common mail rules of `Master_spec.md`, section C, apply. In short: e-mail-safe HTML (table layout, inline styles, Arial/Helvetica), centred card of at most 640 px that becomes one full-width column at 390 px with no horizontal scroll, button at least 48 px high, text contrast at least 4.5:1, every value from the data HTML-escaped, and colour never the only carrier (systems and severities are also written as text).

### 8. What does not change

Gate order, retries (build and `rejected` retried after 30 s, 120 s and 300 s; `unknown` never retried), the send record, the delivery log after each `sent`, the manual send (moved to the frontend by PL-3) and the unit filter for mail stay as in PL-1 to PL-3.

---

## Functional Rules

1. One mail per client and ISO week of the period, whatever the day setting does.
2. The schedule, recipients and `require_alerts` come only from the config store in production. A constant in code is never read after PL-3's cut-over.
3. Everything in the mail comes from V1 alerts of the period. The Alerts V2 switch does not change the mail (until decision D-14).
4. A missing value is stated, never shown as zero or invented.
5. System colours are never computed from a filter or a selection. The same system has the same colour here, on the Alertas page and in the other mails.
6. Santiago time for the period, the schedule and every date shown. Dates are `dd-mm-aaaa`.
7. Existing functionality outside the weekly summary stays unchanged.

## Acceptance Criteria

**Clients and schedule**
- [ ] A weekly mail can be produced for CDA, EMIN and Capstone with the same template.
- [ ] The seed holds Capstone Wednesday 08:30 enabled, EMIN Wednesday 12:30 enabled, CDA Wednesday 08:30 disabled. A test asserts the seed file.
- [ ] Changing a client's weekday or time in the frontend moves its next send, and no other client's.
- [ ] After a send, moving the day to later the same week does not produce a second mail for that period. The next week sends on the new day.
- [ ] The footer shows the weekday and hour of the setting, and changes with it.
- [ ] The period is the last complete Monday–Sunday week, also across the September and April time changes.
- [ ] Enabling CDA with no recipients is refused.

**Gate and empty week**
- [ ] A client whose partitioner data is incomplete is not sent; the others are.
- [ ] With `require_alerts` true and no alerts the mail is not sent, and the reason is recorded. With false it is sent in the empty form.
- [ ] The seed holds `require_alerts` true for Capstone and false for EMIN.

**Content**
- [ ] The header counts, the three tiles, the system bars and the unit table all agree with each other for the same week (spot-check one client by hand).
- [ ] Each system uses its fixed colour; an unmapped system is grey and logged; the system name and count are also text.
- [ ] The severity chip appears for EMIN alerts and not for CDA or Capstone.
- [ ] An EMIN unit missing from the unit filter does not appear in any block.
- [ ] Values with HTML characters are shown as text.
- [ ] The mail fits 390 px with no horizontal scroll, the button is at least 48 px high, and the footer links `mailto:tds@coddi.ai`.
- [ ] Subject, preview, header, tiles, table, button and footer match Appendix A and the mockup, except for the items marked as open.

**Recipients and logs**
- [ ] EMIN receives only the Coddi Técnico list. Capstone receives what it receives today.
- [ ] No e-mail address appears in a log line or a send record.
- [ ] Tests cover: schedule seed, week key, moving the day, empty week with both settings, unmapped system, absent severity, HTML escaping and the footer text.

---

## Open items

| ID | Item | Needed from | Needed before | Default used here |
|---|---|---|---|---|
| O-1 | A screenshot of the weekly mail sent today to EMIN and to Capstone, and approval of the layout in the mockup (or changes) | Requirement owner | The layout work (changes 4 and 5 visual parts) | Keep today's layout until approved |
| O-2 | Approve the new subject and preview | Requirement owner | Change 5 | Keep today's subject |
| O-3 | CDA: recipients, send day and hour, and whether an empty week is sent | Requirement owner | Enabling CDA | Disabled, Wednesday 08:30, `require_alerts` true |
| O-4 | Language of Capstone and CDA mails (the data holds `mensaje_ia_eng`) | Requirement owner | Layout work | As today, per client |

## Optional considerations (not in scope)

- Show the change against the previous week (for example "+6 alertas") in the tiles.
- A link on each unit name to its alerts in the dashboard.
- Notify Coddi Técnico when a weekly mail is gated or ends `unknown`.

---

## Mockups

Data is illustrative. Units, counts and dates are invented. The 640 px version is the card as it looks on a computer; the 390 px version is the same mail on a phone.

| File | Shows |
|---|---|
| `images/weekly_summary_desktop.png` | EMIN weekly summary, 640 px. Draft layout (O-1) |
| `images/weekly_summary_phone.png` | The same mail at 390 px, one column |

![Weekly summary, 640 px](images/weekly_summary_desktop.png)

![Weekly summary, 390 px](images/weekly_summary_phone.png)

---

## Appendix A. Copy (Spanish)

| Where | Text |
|---|---|
| Subject (today) | `[CODDI] Monitoreo de Alertas DD/MM/YYYY` |
| Subject (proposal) | `{cliente} · Resumen semanal de alertas · {dd-mm-aaaa} al {dd-mm-aaaa}` |
| Preview (proposal) | `{n} alertas en {u} equipos durante la semana. Le pedimos revisar los equipos con más alertas.` |
| Header label | `RESUMEN SEMANAL DE ALERTAS · {CLIENTE}` |
| Headline | `{n} alertas en {u} equipos` · `1 alerta en 1 equipo` · empty: `Sin alertas esta semana` |
| Subtitle | `Semana del {dd-mm-aaaa} al {dd-mm-aaaa} (lunes a domingo)` |
| Intro | `Este es el resumen de las alertas de la semana. Le pedimos revisar los equipos con más alertas.` · empty: `No hubo alertas en la semana del {dd-mm-aaaa} al {dd-mm-aaaa}.` |
| Tiles | `Alertas de la semana` · `Equipos con alertas` · `Sistema con más alertas · {n}` |
| Section titles | `Alertas por sistema` · `Equipos con más alertas` · `Alertas destacadas` |
| Table columns | `Equipo` · `Alertas` · `Sistemas` |
| Table note | `Se muestran los {N} equipos con más alertas. La lista completa está en el dashboard.` |
| Featured alert | `Observada el {dd-mm-aaaa hh:mm}` |
| Fallbacks | `Sin sistema` · `Sin evento registrado` |
| Button | `Ver las alertas en el dashboard` |
| Footer | `Recibe este correo porque el resumen semanal de alertas está activado para {cliente}. Se envía {días} a las {hh:mm} (hora de Santiago). Para modificar los destinatarios o desactivar este aviso, escriba a tds@coddi.ai.` |
| `{días}` in the footer | `los lunes` · `los martes` · `los miércoles` · `los jueves` · `los viernes` · `los sábados` · `los domingos` |

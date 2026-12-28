# Technical Requirement — Seguimiento de alertas: Revisión redesign, unit status from Histórico de flota, and multi-client configuration

| | |
|---|---|
| **Area** | MONITOREO → "Seguimiento de alertas" (`monitoring-alert-followup`, `/monitoring/alert-followup`). Tab **Revisión** (3 screens). Tab **Resumen** is not changed |
| **Repository** | `coddi-ai/tds_alerts_dashboard`. Checked against `origin/main` `a165f53` and `origin/dev` `8d59c57` (2026-12-21). The only follow-up code in those branches is `src/data/alert_followup_s3.py`; **the screens reviewed here are a local build that is not pushed** (screenshots show the banner "Modo local, no sincronizado") |
| **Date / version** | 2026-12-21 · v2.0 |
| **Type** | **Change request on an existing build.** Modifies the view built from `spec_seguimiento_alertas.md` (v1.0). The data pipeline (`spec_seguimiento_alertas_data_pipeline.md`) is not changed except where §3 says so |
| **Clients** | `emin` (reference), `capstone`, `cda` (and any future client, §2.C) |
| **Mockups** | `mockups/01…05` (illustrative: see §8) |

---

> **Variant "por equipo", 2026-12-28.** In this version an **alerta is one detección**: each raw event is listed and answered on its own, not grouped by system. Where this document says "one alerta per system" or "N detecciones", the rules below win:
>
> * Lists, counts, KPIs, novedades, "siguiente pendiente" and Excel count detecciones. The unit's alertas are ordered by date, newest first.
> * **Saving.** A `response_saved` event still goes to the stored item (unit, system, source) and names the detecciones it answers in `detection_ids`. Bulk answers write one event per stored item, listing all its detecciones.
> * **Earlier responses** (without `detection_ids`) count for the detecciones the system had when they were saved. Later ones are pending.
> * A new detección in a system that was already answered is **pending**.
> * Detecciones closed by a resolution do not come back when the system is flagged again.
> * The data pipeline and its events do not change.
> * **Going back:** code without this change reads an event with `detection_ids` as an answer for the whole system.

## 1. Context

### 1.1 What was reviewed

The team built the Revisión tab from the v1.0 spec. Three screenshots of the build (EMIN: initial view, unit CT-187, alert form) show it works end to end but cannot be used in a weekly meeting as it stands:

* **101 alerts in 53 units, all pending, all shown.** There is no way to focus on what changed since the last review.
* **The same alerts appear three times** in the unit screen (system buttons, "Alertas de la unidad" buttons, "Últimas acciones por alerta").
* **Counting conflict:** the unit says "5 alertas" while one of its alerts says "4 alertas".
* **Noise on every card:** "Sin respuesta" and "Informada" repeated on all 53 cards.
* **Evidence rows repeat the unit's severity ("Anormal")** and say only "Sistema de Frenado · Telemetria": they do not say what triggered the alert.
* **"Fuentes de Datos 0/1"** does not say which source is missing (EMIN has two sources).
* **The form needs scrolling** and the save button is below the fold.
* **Unit status:** 12 Anormal and 41 Alerta out of 53 units. A count-based alerts score gives "Alerta" to any unit with one alert in 30 days, which fits these numbers. We could not confirm the build's rule because the code is not in the repo (§5, check 1).
* **Data looks stale:** newest item date 09/12 on a review of 21/12 (§5, check 2).
* **"Modo local, no sincronizado" banner** is visible. It must not appear in production.

### 1.2 Decisions already taken (owner confirmation, 2026-12-21)

1. The UI keeps the name **"alertas"** for each follow-up item (no "casos").
2. Default scope of the list = **"Con novedades"**.
3. The **unit status is the Histórico de flota status** of the unit.
4. **Bulk answer** ("Responder los N pendientes a la vez") is accepted.
5. **Units are always sorted by status.**
6. The section must be **expandable to other clients** (§2.C).

### 1.3 What this document supersedes in `spec_seguimiento_alertas.md` v1.0

| v1.0 | Now |
|---|---|
| §4.3 / §4.7: unit classification Anormal / Alerta (and the criticality-score basis noted in the pipeline spec §2.3.1) | **Replaced** by §2.A: unit status = Histórico de flota status |
| §4.7.2 "Orden: más alertas primero"; footnote §4.7.5 | **Replaced** by the status ordering of §2.A.2. The "Ordenar por" control, if built, is removed |
| §4.7.1 KPI row, §4.7.3 cards | **Modified** by §2.B.1–2.B.3 |
| §4.8 Screen 2, §4.9 Screen 3 | **Replaced** by §2.B.4–2.B.10 |
| Item stays an *item* in code and files; the UI calls it **alerta** | Unchanged |
| Everything else (events, write path, roles, Resumen, Excel, i18n) | **Unchanged** |

### 1.4 Terms

* **Alerta** (UI) = follow-up item (`item_id`): one system of one unit from one source. It can group several raw events.
* **Detección** (UI) = each raw event or evidence row inside an alerta. Used only to count what is inside an alerta ("4 detecciones"), so the UI never says "5 alertas" for a unit and "4 alertas" inside one of its alertas.
* **Novedad** = an alerta that received evidence after the review reference date (§2.B.1).

---

## 2. Required Changes

### A. Unit status and ordering (new items requested by the owner)

**A.1 Unit status comes from Histórico de flota.**

1. The status shown for a unit (pill on cards, side list and unit header, "Estado" filter, KPI "Unidades" subtitle, ordering) is the **unit status of the Histórico de flota analysis** (Normal, Alerta, Anormal; Crítico = Anormal). It is **not** the General-tab status and **not** the alerts criticality score.
2. **Reuse the function or data that the Histórico de flota tab uses to show a unit's status.** Do not re-implement the rule in the follow-up code, so both screens always agree.
3. It is read **when the page is rendered**, not stored in follow-up events, so it never goes stale. The header strip shows the Histórico de flota week it comes from (§2.B.4).
4. The unit header states the source: "Estado según **Histórico de flota**".
5. A unit that has open alertas but no Histórico de flota status gets **"Sin estado"** (neutral pill) and sorts last.
6. A unit can be Normal and still have open alertas (for example one alert in 30 days with no finding in Histórico de flota). It stays in the list and is not hidden.
7. The status of each alerta is **not** shown (removes the repeated severity). The alerta's source appears as a chip (Alertas / Histórico de flota / Modelo predictivo).
8. **First task for engineering:** find which status the current build uses (§5, check 1) and replace it. If the build already uses Histórico de flota, only the items in A.1.4–A.1.5 apply.
9. **Clients without Histórico de flota (Capstone, CDA):** the status source is a per-client setting (`status_source`, §2.C). Until the owner decides (§6, decision 1) use `general` (the General-tab status, `fleet_status.py`) for them. EMIN uses `fleet_history`.

**A.2 Units are sorted by status.** Applies to the card grid, the unit side list on screens 2 and 3, and the order of "Anterior / Siguiente" and "Guardar y siguiente pendiente".

1. Order: **Anormal → Alerta → Normal → Sin estado**.
2. Ties: more **pending alertas** first, then **unit ID** ascending (natural order, case-insensitive: `BULL-034` before `BULL-035`, `CT-9` before `CT-10`).
3. The order is fixed. No "Ordenar por" control. The grid shows the hint "Ordenadas por estado: Anormal, Alerta, Normal" next to the unit count, and the side list caption says "ordenadas por estado".
4. The filter bar's "Clasificación" toggle is renamed **"Estado"** with values **Todos / Anormal / Alerta / Normal**.
5. The order is the same for every scope (Con novedades, Pendientes, Todas) and for filtered lists.

### B. Revisión redesign (mockups 01, 02, 03)

**B.1 Scope of the meeting list (marker 1 in mockup 01).**

1. Above the card grid add a segmented control **"Con novedades N · Pendientes N · Todas N"**, default **Con novedades**. N = units in each scope.
   * **Con novedades:** units with at least one alerta with a novedad (§1.4).
   * **Pendientes:** units with at least one alerta without a response.
   * **Todas:** every unit with at least one alerta.
2. **Review reference date.** Default: the latest day before today (America/Santiago) on which the client has at least one `response_saved` event. If the client has none, the start of the data window. The date is printed in the UI ("desde el 14/12"). Using a day, not a timestamp, keeps the list stable while a meeting is in progress (§6, decision 2).
3. KPI row: add a tile **"Con novedades"** (N alertas nuevas desde dd/mm · M unidades), highlighted and clickable (selects the scope). The tile **"Avance de la revisión"** reads "N de M · alertas con respuesta · %" with a progress bar. "Informadas" follows §2.C.
4. The sidebar badge and the Revisión tab badge show the number of **units with novedades**.
5. Below the grid, two collapsed blocks (button "Mostrar"): "Sin novedades desde dd/mm (pendientes de reuniones anteriores) · N unidades" and "Sin alertas · N unidades".

**B.2 Cards without noise (marker 2).** Each card: unit ID, status pill, "N alertas · M respondidas", progress bar, "Alertas sin respuesta · N" and a badge "N nuevas" when there are novedades. A card shows the unit follow-up status chip (Con acción / En evaluación / Sin acción) **only when the unit has responses**. "Sin respuesta" is not repeated on cards. "Informada" is not shown on cards; "No informada" is shown only as an exception when the client has units that were not shown to it (§2.C.3).

*Changed on 2026-12-28 (replaces "Última alerta dd/mm"; mockups 01 and 05 still show the old line).* **"Alertas sin respuesta · N"** lists the unit's pending alertas one by one, newest first, **not grouped by system**: date and what raised it ("26/12  Temp. aceite freno trasero").

* Any answer (Sí, En evaluación or No) takes the alerta off the card.
* At most 5 are shown, then "+N más". The complete list is on screen 2 (B.5).
* When every alerta is answered the card says "Todas las alertas tienen respuesta".

*Changed on 2026-12-28.* The follow-up status for the answer "No" is shown as **"Sin acción"** (chips, KPI tiles, charts). The answer buttons, the form, the response history and the Excel keep "No".

**B.3 Fleet-level system filter (marker 10).** Add a **"Sistema"** select to the filter bar (options = canonical system names present in the client's alertas, plus "Todos"). Selecting a system limits cards to units that have an open alerta in it and limits the alertas listed inside the unit. Remove the per-unit system buttons.

**B.4 Data freshness strip (marker 4).** Replace "Fuentes de Datos 0/1" with one chip per source enabled for the client: name + date/time of the last successful run ("Alertas 21/12 08:15") or the data week for Histórico de flota ("semana 51"). The strip title reads "Datos al dd/mm/yyyy hh:mm" (the oldest of the sources). A chip is amber when the last successful run is older than the latest scheduled slot plus 30 minutes, and red when the last run failed (tooltip with the error summary). The text of the chip must say which source is affected.

**B.5 Screen 2, one list of alertas per unit (marker 5).**

1. Left column: searchable list of units, in the order of A.2, each with status pill, progress bar "r/n respondidas" and "N nuevas". Selected unit highlighted.
2. Header: unit ID, status pill, line "N alertas · M respondidas · K con novedades desde dd/mm · Estado según Histórico de flota", position "i / total" and Anterior / Siguiente / Cerrar.
3. **A single table "Alertas de la unidad · N alertas · M pendientes"**, columns **Alerta** (system name + source chip), **Evidencia** ("N detecciones · última dd/mm hh:mm" + "Nueva" tag when it has novedades), **Respuesta** (quick answer buttons, or the response chip with date and role), **Última acción** (text of the last action + "Abrir" link to screen 3). Order: alertas with novedades first, then by last detection date, newest first.
4. **Remove** the system buttons, the "Alertas de la unidad" buttons and "Últimas acciones por alerta" blocks.
5. The system "Operación (sin sistema físico)" is kept as an ordinary alerta.
6. *Changed on 2026-12-28.* The table has one row per detección, newest first. Columns **Fecha y hora**, **Qué disparó la alerta** (linked to Alertas, system and source below), **Detalle**, **Respuesta** (quick answers or status), **Última acción**.

**B.6 Quick answer and bulk answer (marker 6).**

1. **Quick answer** in the row: segmented buttons **Sí / En evaluación / No**. Clicking one saves a `response_saved` event for that alerta with `action_taken` set and the text fields empty. The row then shows the response chip; the user can add text later through "Abrir" (a new `response_saved`, same append-only rule).
2. **"Responder los N pendientes a la vez"** (button above the table, N = pending alertas of the unit, hidden when N is 0). It opens the form of B.8 once. On save, the system writes **one `response_saved` per pending alerta** (same values, same timestamp, same optional `batch_id`). Already answered alertas are not touched. The dialog states how many alertas will be written before saving.
3. Every saved event keeps the item-level semantics of v1.0 §4.5 (append-only, server-side `actor_role`).

**B.7 Compact unit summary (marker 9).** The "Resumen de la unidad" block (follow-up status chip, Seguimiento, Responsable, Última respuesta, Revisiones + "Ver historial") is shown **only when the unit has at least one response**. Fields with no value are omitted (no "Sin estado", no "-"). The follow-up status chip keeps the v1.0 rule (Con acción if any alerta is Sí; otherwise En evaluación; otherwise No; otherwise Sin respuesta).

**B.8 Screen 3, alerta selected (markers 7 and 8).** Master-detail layout.

1. **Left:** "Alertas de {unit}" with "r de n respondidas"; one row per alerta (response icon, system, source, last date, "Nueva" tag). The selected alerta is highlighted. "Volver a la unidad" link at the bottom.
2. **Header:** same unit header as screen 2.
3. **Title row:** source chip, system name, response chip, "N detecciones · última dd/mm", "Alerta i de n", Anterior / Siguiente.
4. **Evidence** (marker 7): title "Evidencia (3 de N detecciones)". Columns **Fecha y hora**, **Qué disparó la alerta** (variable or condition that triggered it, linked to Alertas), **Detalle**. Newest first, **3 most recent**, link "Ver todas". "Nueva" tag on evidence received after the reference date. The unit status is **not** repeated in the rows. The text comes from the source adapter (§2.C.2); for the `alerts` source it is the telemetry variable and the message of the alert.
5. **Form** (compact): "¿Se tomó alguna acción a partir de esta alerta?" (Sí / En evaluación / No), "Acción concreta realizada", "Resultado y retroalimentación del cliente", "Responsable", "Estado de seguimiento" (Sin estado / En seguimiento / Cerrado). **"Calidad de la alerta"** (3 optional questions) is a collapsed section.
6. **Footer bar fixed to the bottom of the viewport** (marker 8), so Guardar is always reachable: "Se guardará como **CODDI|Cliente** · operador {name|sin nombre}", checkbox **"Aplicar también a las otras N alertas pendientes de {unit}"** (visible only when N > 0; writes one `response_saved` per pending alerta, as in B.6.2), and buttons **Cancelar**, **Guardar**, **Guardar y siguiente pendiente**.
7. **"Guardar y siguiente pendiente"** saves and opens the next alerta without response in the same unit; if none, the first unit with pending alertas in the order of A.2 (within the current scope); if none, returns to screen 1 with "Revisión completa" feedback.
8. Dirty-form protection: leaving with unsaved changes asks for confirmation.

**B.9 Environment banner.** The text "Modo local, no sincronizado" must appear only when the app is not running as production (`DEPLOY_STATUS` is not the production value). It must never be visible in production.

**B.10 Resumen tab.** No visual change in this request (mockup 04 is the v1.0 board). It must use the same unit-status source (A.1) wherever it prints the unit's Anormal / Alerta classification.

### C. Expanding the section to other clients (mockup 05)

The screens do not change per client. A client differs only by **configuration** plus **source adapters**.

**C.1 Per-client configuration.** One config entry per client (file `config/alert_followup_clients.json`, or the equivalent next to `config/client_services.json`), read by the view and by the pipeline:

| Key | Meaning | EMIN | Capstone / CDA |
|---|---|---|---|
| `sources` | Ordered list of enabled sources | `["alerts","fleet_history"]` | `["alerts","predictive"]` |
| `status_source` | Where the unit status comes from (A.1) | `fleet_history` | `general` until decided (§6) |
| `kpis` | Visible KPI tiles (`informed`, `by_status`, …) | no `informed` | `informed` on (units narrowed by `unit_filter`) |
| `system_aliases` | Map of raw system names to canonical names (also feeds the "Sistema" filter) | per client | per client |
| `pipeline` | Included in the hourly job and the backfill (`ALERT_FOLLOWUP_CLIENTS`) | yes | yes |

The service flag `monitoring-alert-followup` in `config/client_services.json` stays the only switch that shows the section to a client. Config and flag are independent, so data can exist before a client is enabled (as in the pipeline spec).

**C.2 Source adapters.** Each source is an adapter registered by name (`alerts`, `fleet_history`, `predictive`) that provides: (a) the alertas it creates or updates per unit and system (v1.0 §4.4 and the pipeline spec), (b) the **evidence rows** (timestamp, "qué disparó", detalle) shown on screen 3, (c) the label and chip of the source, (d) its freshness (B.4). The view only talks to the registry. Adding a source = new adapter + registry entry + name in the client's `sources`; no change in the three screens.

**C.3 Rules derived from configuration.**

1. The **"Fuente"** filter lists only the client's sources and is hidden when the client has one.
2. The **"Informadas"** KPI and the "No informada" exception (B.2) are shown only when `kpis.informed` is on, i.e. when the client has units not shown to it (Capstone shows only approved units through `unit_filter`). Otherwise every visible unit counts as informed and the tile adds no information.
3. Unit lists, KPIs, badges and Excel always use the **viewer's** unit filter (v1.0 §4.6.5). Never persist a narrowed result.
4. The unit status follows `status_source`; a unit with no status gets "Sin estado" (A.1.5).
5. Source labels and evidence text go through the existing i18n layer.

**C.4 Onboarding a new client** (the checklist the spec asks for): (1) add the config entry (C.1); (2) make sure its sources have adapters; (3) add it to the pipeline client list and run the 14-day backfill; (4) check `unit_filter` for the client; (5) check the freshness strip and the status source; (6) turn on `monitoring-alert-followup`. No page code changes.

---

## 3. Functional Rules

* Unit status = Histórico de flota status (A.1); sorted Anormal → Alerta → Normal → Sin estado, then pending desc, then unit ID (A.2). General status and alerts score are not used.
* Default scope "Con novedades"; reference date = latest earlier day with a response (B.1.2).
* One list of alertas per unit; the UI never shows the same alerta in more than one block.
* The UI calls an item "alerta" and its raw events "detecciones".
* Quick and bulk answers write **one `response_saved` per alerta**, never one per unit. Responses are append-only; the pipeline never writes them.
* Bulk and "Aplicar también…" affect only alertas with no response at the moment of saving.
* Evidence: 3 most recent, newest first, no repeated unit status.
* Unit summary and unit-status chip on cards appear only when the unit has responses.
* Data pipeline, event schema, roles, Excel export and Resumen logic are unchanged. Existing responses remain valid.
* Existing functionality outside Seguimiento de alertas is unchanged.

---

## 4. Acceptance Criteria

**Unit status and ordering**
* [ ] The status pill of a unit in the follow-up section equals the status the Histórico de flota tab shows for the same unit, for every unit of EMIN.
* [ ] Changing a unit's Histórico de flota status changes its pill and position without a new pipeline run.
* [ ] Cards and side list are ordered Anormal, Alerta, Normal, Sin estado; ties by pending alertas desc, then unit ID.
* [ ] "Anterior / Siguiente" and "Guardar y siguiente pendiente" follow that same order.
* [ ] A unit without Histórico de flota status shows "Sin estado" and is last.
* [ ] The "Estado" filter offers Todos / Anormal / Alerta / Normal.

**Revisión**
* [ ] The page opens on "Con novedades"; "Pendientes" and "Todas" change the list; the counts match.
* [ ] The "Con novedades" tile and both badges show the number of units with novedades.
* [ ] Cards have no "Sin respuesta" or "Informada" text; they show progress and "N nuevas".
* [ ] The freshness strip names each source with its date; a failed or late source is amber or red and says which.
* [ ] Screen 2 lists each alerta once; the three duplicate blocks are gone.
* [ ] The unit says "N alertas" and each alerta says "N detecciones"; no conflicting numbers.
* [ ] The quick answer saves one response and updates the row without leaving the screen.
* [ ] "Responder los N pendientes a la vez" writes N events and leaves answered alertas unchanged.
* [ ] Evidence shows the trigger and detail, 3 newest first, "Nueva" tag, no repeated unit status.
* [ ] On screen 3 the list of the unit's alertas stays visible and Guardar is visible without scrolling.
* [ ] "Guardar y siguiente pendiente" opens the next pending alerta, then the next unit, then returns to screen 1.
* [ ] The unit summary appears only after a response and has no empty rows.
* [ ] "Modo local, no sincronizado" is not shown when running as production.

**Other clients**
* [ ] Capstone shows the same screens with sources Alertas and Modelo predictivo and the "Informadas" tile; EMIN does not show that tile.
* [ ] A client added with only the config entry, an adapter-backed source and the service flag shows the section without changes to the page code.
* [ ] A client with one source does not show the "Fuente" filter.
* [ ] A Capstone client user sees only approved units in lists, KPIs and badges.

---

## 5. Engineering checks (before building)

1. **Unit status in the current build.** Locate where the build sets the unit's Anormal / Alerta (not in the pushed branches). Report whether it is General, alerts score, or Histórico de flota, then apply A.1.
2. **Stale dates.** Newest item is 09/12 on a 21/12 review. Check the backfill and hourly runs for the 3 clients (pipeline spec) and the freshness values.
3. **"Fuentes de Datos 0/1".** EMIN should report 2 sources. Find why it reports 1 and 0.
4. Find the function the Histórico de flota tab uses for the unit status (A.1.2) and check it is importable without side effects.
5. Check the field names available in raw alerts for "qué disparó" (variable / component) before fixing the evidence format (B.8.4).
6. Confirm how the system names are normalised today ("Sistema de Frenado", "Estación del Operador - Cabina", "Operación (sin sistema físico)") to define `system_aliases`.

## 6. Open decisions (defaults proposed)

1. **Status source for Capstone and CDA** (no Histórico de flota). Default: `general`. Alternative: the status of Modelo predictivo. Mockup 05 shows "Modelo predictivo" as an illustration only.
2. **Review reference date** (B.1.2). Default: latest earlier day with a response for the client. Alternative: a "Desde" date picker.
3. **Wording "detecciones"** for the raw events inside an alerta. Default: as written (B.5.3).
4. **Quick answer without text** (B.6.1). Default: allowed; text can be added later.

## 7. Optional considerations (not in scope)

* Show the General-tab status in the unit header as context.
* Column in the Excel with the Histórico de flota status at the time of export.
* Filter by "Responsable".

## 8. Mockups

All boards are in the artifact "Seguimiento de alertas - mockup". The PNGs below show the **proposed** screens. Purple numbered markers match the legends on each board. The unit and system names come from the EMIN screenshots; **dates, evidence texts, progress and the 12 Anormal / 41 Alerta figures are sample values** and will change when the unit status is connected to Histórico de flota.

| File | Screen |
|---|---|
| `mockups/01_estado_inicial.png` | 1 · Estado inicial (EMIN) |
| `mockups/02_unidad_seleccionada.png` | 2 · Unidad seleccionada (CT-187) |
| `mockups/03_alerta_seleccionada.png` | 3 · Alerta seleccionada (Sistema de Frenado) |
| `mockups/04_resumen.png` | 4 · Resumen (unchanged from v1.0, Capstone sample data) |
| `mockups/05_otro_cliente.png` | 5 · Same screen for another client (Capstone) |

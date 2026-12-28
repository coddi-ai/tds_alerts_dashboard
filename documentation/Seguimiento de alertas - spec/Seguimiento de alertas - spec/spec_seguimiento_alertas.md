# Technical Requirement — Seguimiento de alertas (alert follow-up and client feedback)

| | |
|---|---|
| **Area** | TDS Alerts Dashboard — new section "Seguimiento de alertas" (sidebar group MONITOREO), plus a new data layer, an item-creation job and a mail-delivery log |
| **Repository** | `coddi-ai/tds_alerts_dashboard`. Code references below were checked against commit `9b2d934` (main, 2026-12-04) |
| **Date / version** | 2026-12-10 · v1.0 |
| **Requested by** | Client EMIN (first client). Designed to be extended to every client |
| **Type** | New feature (new page, new data files, new background job). Touches the mail pipeline in one place (delivery log) |
| **Data** | New technique `alert_followup` under the medallion layout. Reads alerts, Histórico de flota (EMIN) and Modelo Predictivo (Capstone, CDA) |
| **Depends on** | Existing alert loaders, `unit_filter`, `client_services`, partition scheduler (claim/finish markers), mailing pipeline, S3 sync |
| **Mockup** | `mockups/01_estado_inicial.png`, `02_unidad_seleccionada.png`, `03_alerta_seleccionada.png`, `04_resumen.png` (Spanish UI; sample data is illustrative, see §Mockups) |

---

## 1. What we are building (read this first)

### 1.1 Why

CODDI sends alerts to clients by email and shows them on the platform. Today CODDI has **no structured record** of what the client did with each alert. That knowledge only exists in a weekly meeting with the client and in an Excel the team fills by hand (`resumen_alertas_retroalimentacion_20261210_simple.xlsx`, sheets *Anormal*, *Alerta* and *Guía sesión*).

EMIN asked for a workflow where the user can tell the system whether an alert CODDI created was taken into consideration.

### 1.2 Goals

1. **Track record (this spec, in full).** For every alert CODDI sent (email and platform) keep a record of: was it informed to the client, was it taken into consideration, what concrete action the client took, the result and the client's feedback, who is responsible, the follow-up status, and a quality opinion of the alert (reflected a real condition? clear?). Produce a summary equivalent to the Excel, downloadable as Excel.
2. **Suppress alerts already handled (placeholder only).** Eventually the system should know that a condition is already being handled so it does not trigger new alerts. **That mechanism is not defined.** This spec only guarantees the data needed for it is stored (§3.1) and does **not** change alert generation in any way.

### 1.3 How it is used

* A **weekly review meeting** between CODDI and the client. Both **client users and CODDI team members** enter data, in the same screen.
* The reviewer walks the fleet from the most alerted unit down, opens each unit, opens each of its alerts, and records the response.
* The **Resumen** tab replaces the Excel: same columns, same KPIs, comparison against the previous meeting, Excel download.

### 1.4 Glossary (use these names in code, files and UI)

| Term | Meaning |
|---|---|
| **Item** ("alerta" in the UI) | The unit of follow-up. One item = one (client, unit, source, system) and **may group several alerts** of the same unit, system and source (Alerts V2 repeats an alert per issue per day; the user must not answer the same thing many times). It may also be a Histórico de flota finding or a Modelo Predictivo component finding. The UI says "alerta"; the code and files say `item`. |
| **Source** | Where an item comes from: `alerts`, `fleet_history` (EMIN, Histórico de flota Beta), `predictive` (Capstone and CDA, Modelo Predictivo). |
| **System** | The subsystem label shown as a chip: for `alerts`, the alert's `sistema`; for `predictive`, the component (Motor / Transmisión); for `fleet_history`, the finding's domain. |
| **Classification** | One value of the existing scale: **Anormal** or **Alerta** (`src/status_scale.py`, `get_status`; "Crítico" is an alias of Anormal). Normal / Sin Datos never create items. |
| **Response** (`answer`) | The client's answer to "¿Se tomó alguna acción a partir de esta alerta?": `si`, `en_evaluacion`, `no`. No saved response = **Sin respuesta**. |
| **Unit status** | The consolidated response of a unit (rule in §4.3). Values: Con acción, En evaluación, No, Sin respuesta. |
| **Informada** | The client had access to it: it is **visible to the client on the platform** or it was **sent in a CODDI email** (rule in §3.3). The channel(s) are shown: Plataforma and/or Correo + date. |
| **Role** | `CODDI` or `Client`, taken from the logged-in user, never chosen on screen (§4.6). |
| **Review date** | A date on which at least one response was saved (a "meeting"), used by Resumen for "Revisión al" and "Comparar con" (§4.10). |

> **Naming warning.** `spec_alerts_v1_high_severity_mail.md` has a "handled list" that means *already mailed*. Here "handled" means *the client acted*. Do not reuse that name; use `response` / `answer` for this feature.
> Also do not confuse this page with the ERP pages "Validación de Avisos" / "Seguimiento de Avisos" (SAP notices). They are unrelated. Use the existing ERP pages only as a UI/code reference.

---

## 2. Context — what exists today (verified in the repo)

* **Navigation and access.** Pages register with `dash.register_page`; the sidebar is built from `dashboard/services_registry.py` (`SERVICE_SECTIONS`, `SERVICE_LABELS`, `NAV_PATHS`). Per-client visibility is `config/client_services.json` (`{"display": true, "dummy": false}`) validated against `KNOWN_SERVICE_IDS` in `config/client_services.py`; `is_service_enabled(client, service_id)` is the single authorization check. Nav labels come from i18n keys `nav.service.<service-id>` (`src/i18n/locales/es.json` and `en.json`).
* **Reference implementation for the UI pattern.** The ERP pages (`dashboard/pages/integration_*.py`, `dashboard/tabs/tab_integration_*.py`, `dashboard/callbacks/integration_avisos_callbacks.py`) already have: a pending-count badge in the sidebar (`ERP_PENDING_BADGE_ID`, `ERP_NAV_REFRESH_STORE_ID` in `dashboard/layout.py`), an optional operator name kept in a browser store (`_save_operator`, `_restore_operator`), and per-state files in `src/data/erp_warning_store.py` (parquet read-modify-write). Reuse the patterns; do **not** reuse the storage approach (it is not `technique/layer/client`, and read-modify-write loses data under concurrency).
* **Data layout.** `Settings.get_technique_path(technique, layer, client)` (`config/settings.py`) returns `data/{technique}/{layer}/{client.lower()}`. Layers in use: `bronze`, `silver`, `golden` (spelled "golden").
* **Storage model.** The dashboard runs on EFS synced with S3. There is no SQL database. Files are `.parquet` / `.json`.
  * **Hazard 1 — the mirror deletes.** `src/data/s3_downloader.py::download_folder` deletes local files that have no S3 object, and runs at startup unless `SYNC_DATA=False`; the periodic EFS refresh is believed to behave the same way (stated in `spec_alerts_v1_partition_schedule.md`, **not verified**). A file written only to local disk can therefore disappear. **A response is saved only when it is in S3.**
  * **Hazard 2 — concurrency.** S3 has no append and a read-modify-write of a shared file loses writes. `src/campbell_ai/persistence.py` is the precedent: S3 is the durable copy, a local disk mirror sits next to it, **one object per event**, keys derived from the authenticated principal, failures contained and logged. Follow that design.
  * **Hazard 3 — dev machines.** `src/data/s3_uploader.py` exists; fleet-status uploads only with `--sync-s3` so a dev machine cannot overwrite the shared bucket. Feedback writes must follow the same rule (§4.5).
* **Unit visibility.** `src/data/unit_filter.py` + `config/unit_filter.yaml` limit what a client's users see (Capstone is limited to approved units; internal/admin users see everything). Pipelines and schedulers are **not** viewers and are never filtered. `erp_warning_store.read_visible` shows the rule: never write back a frame that was narrowed for display.
* **Unit ids.** `src/data/unit_ids.py` (`normalize_unit_id`, `unit_key`, `unit_matches`): "CT_184" and "CT-184" are the same unit. Always store the normalized id.
* **Status scale.** One scale: Normal / Alerta / Anormal (+ Sin Datos). `src/status_scale.py::get_status`, `worst`.
* **Alerts.** `src/data/loaders.py`: `load_alerts_for_scope`, `load_alerts_since`, `load_alert_units`, `load_alert_by_id`, all passing through `_normalize_alerts_frame`. V1 columns include `FusionID`, `Trigger_type`, `Trigger_Var`, `sistema`, `subsistema`, `componente`, `mensaje_ia`, `UnitId`, `Timestamp` (UTC-naive). **Alerts V2** (`alert_id`, `unit_id`, `alert_type`, …) is specified in the project but not deployed; the job must read only through the loaders so V1 and V2 both work. Alert detail deep link: `/monitoring/alerts?alert=<id>`.
* **Predictive.** `src/data/predictive_v2.py::load_unit_status_summary(client, component)` returns one row per unit with `Unit`, `Fecha`, `estado` (`anormal`/`alerta`/`normal`), `estado_previo`, `ranking`, `peor_modo`, …. `unit_failure_analisis` / `mode_failure_analisis` hold the diagnosis text. Components with data today: `motor` (Capstone, CDA); `transmision` is not migrated.
* **Histórico de flota (EMIN, Beta).** `src/data/emin_historical.py::load_emin_historical_bundle` reads `data/fleet_history/golden/emin/{ISO week}/latest.json`. The beta report carries `rows` per unit, `units[unit]` with `records`/`headline`/`oil`/`timeline`, and a per-row `scoring_review` (`level` `high`/`low`/`None`, `finding_id`), and a `weekly_review_order` (units that have a finding this week).
* **Scheduling.** `src/data/partition_scheduler.py`: partitioner runs at 08:00 / 12:00 / 16:00 / 20:00 America/Santiago; `claim(job, day)` (atomic `O_CREAT|O_EXCL` marker), `finish(...)`, `read(...)`, `partition_run_problem(job, send_date)`. Mails run 30 min after each slot and are gated on the partitioner run being `ok`.
* **Mailing.** `src/mailing/` (`alert_summary.py`, `service.py`, `delivery.py`). Scheduled and manual sends share one report builder and one delivery function (`service.py` docstring).
* **Roles.** `config/auth_registry/users.json` has `user_type` (`client` | `internal`) and `client_id`. `config/users.py` has `role` (`admin`/`client`).

---

## 3. Data model and storage

### 3.1 Principle: event log in bronze, everything else derived

All state is stored as **immutable events**, one JSON object per file. Current state, KPIs, "as of" views and comparisons are **computed from events** and can always be rebuilt. No file is ever updated in place.

```
data/alert_followup/bronze/{client}/events/dt=YYYY-MM-DD/{utc_ts}_{event_id}.json
data/alert_followup/bronze/{client}/deliveries/dt=YYYY-MM-DD/{utc_ts}_{delivery_id}.json
```

* `{client}` is lower-case (as `get_technique_path` returns it). `dt` is the UTC date of the event. `{utc_ts}` is `YYYYMMDDTHHMMSSffffffZ` so names sort chronologically. `{event_id}` is a UUID4.
* Technique name `alert_followup`, layer `bronze` are this spec's proposal (see Open decisions). Add the path through `Settings.get_technique_path`, not by string concatenation.
* **Materialization (optional, engineering's call).** Read models (current item state, unit roll-up, review snapshots) may be cached in memory keyed on the newest event name, or materialized under `silver/{client}/` / `golden/{client}/`. If materialized they are rebuildable output, never the source of truth, and must not be read-modify-written by user actions.

### 3.2 Event schema (`events/`)

Common fields on every event: `event_id`, `event_type`, `client`, `item_id`, `occurred_at` (UTC ISO-8601), `schema_version` (=1).

**System events** (written by the job in §4.4; actor `system`):

| `event_type` | Extra fields |
|---|---|
| `item_detected` | `unit` (normalized), `source`, `system`, `classification` (`anormal`\|`alerta`), `title` (short text shown in the alert chip), `evidence` (list of refs, see below), `evidence_at` (timestamp of the newest evidence) |
| `item_evidence_added` | `evidence` (only the new refs), `evidence_at`, `classification` (current) |
| `item_resolved` | `reason` (`source_cleared` \| `source_normal`) |
| `item_reopened` | `classification`, `evidence` |

`evidence` refs by source: `alerts` → `{"alert_id": <FusionID or alert_id>, "ts": ..., "severity": ..., "trigger": ...}`; `fleet_history` → `{"week": "2026-W50", "finding_id": <int>, "level": ...}`; `predictive` → `{"component": "motor", "fecha": ..., "estado": ..., "ranking": ..., "peor_modo": ...}`.

**Operator event** (written by the screen; actor `coddi` or `client`):

`response_saved`:

| Field | Type | Notes |
|---|---|---|
| `answer` | `si` \| `en_evaluacion` \| `no` | required |
| `action_taken` | text | "Acción concreta realizada" |
| `result_feedback` | text | "Resultado y retroalimentación del cliente" |
| `responsible` | text | person or company in charge |
| `followup_status` | text | "Estado de seguimiento" (see Open decisions for the value list) |
| `quality_real_condition` | `si` \| `parcial` \| `no` \| null | "¿Reflejaba una condición real del activo?" |
| `quality_clarity` | `claro` \| `confuso` \| `incompleto` \| null | "¿Fue clara y entendible?" |
| `improvement` | text | "¿Qué debemos mejorar?" (optional) |
| `actor_role` | `coddi` \| `client` | derived server-side from the user (§4.6) |
| `actor_user_id` | string | the authenticated user id; never taken from the browser |
| `operator_name` | text or null | optional free-text name typed in the page header |
| `unit` | string | denormalized for reading without joins |
| `evidence_seen_at` | timestamp | newest `evidence_at` the user saw when saving (drives the "nuevas" badge) |

A response edits nothing: a later `response_saved` for the same `item_id` supersedes the previous one **for display**, and the previous ones remain as history ("Historial de esta alerta").

### 3.3 Delivery log (`deliveries/`)

**Definition of "Informada" (decided).** An item is informed when **either**: (a) it is **visible to the client on the platform**, or (b) it appears in an email sent to the client. A unit is informed when any of its items is.

* *Platform visibility* is evaluated **as a client user of that client**, regardless of who is viewing: the service that shows the item's source is enabled for the client (`is_service_enabled`: `monitoring-alerts` for `alerts`, `overview-emin-historical` for `fleet_history`, and the predictive service for `predictive`) **and** the unit passes `unit_filter.is_unit_visible(unit, client)` for a client user. Its date is the item's first evidence date.
* Practical consequence: for a client without a unit filter (EMIN) every item is informed through the platform; "No informada" only appears for items the client cannot see (for example, units outside Capstone's approved list that internal users see).
* *Email* needs a record, because mails do not record what they contained today. It adds the channel "Correo" and its date (shown in the unit header and in "Enviada por"). It does not decide whether the item is informed.

Add a record **after each successful email send**:

```json
{"delivery_id": "...", "client": "emin", "channel": "email", "sent_at": "2026-12-10T15:02:11Z",
 "kind": "scheduled|manual", "period": {"start": "...", "end": "..."},
 "items": [{"unit": "CA-81", "alert_ids": ["..."]}]}
```

* Hook: the single delivery function shared by scheduled and manual sends in `src/mailing/` (`delivery.py` / `service.py`; engineering confirms the exact call site). Write only when the send succeeded. A failure to write the record must be logged and must **never** fail or retry the email.
* Store unit ids and alert ids only. **Do not store recipient addresses.**
* The screen maps delivery records to items by (unit, alert id) for `alerts` items, and by unit for `fleet_history` / `predictive` items. A match adds the channel "Correo" with the send date to the item; no match means platform only (or "No informada" if not visible to the client).
* Before the hook is deployed there are no records: items simply show Plataforma only. No "Sin registro" state exists.

### 3.4 Item identity

`item_id` = deterministic hash (sha1, hex, first 16) of `client|unit|source|system`. The job can therefore be re-run safely and two workers can never create two items for the same thing. An item that is resolved and later detected again **keeps its `item_id`** (event `item_reopened`); its previous responses stay visible as history and the "nuevas" badge signals new evidence.

---

## 4. Required Changes

### 4.1 New service, route and navigation

1. Add service id `monitoring-alert-followup` to `KNOWN_SERVICE_IDS` (`config/client_services.py`), immediately after `monitoring-alerts`, so nav order is: Alertas, **Seguimiento de alertas**, Aceite, …
2. `dashboard/services_registry.py`: add it to the MONITOREO section, `SERVICE_LABELS`, and `NAV_PATHS` with route `/monitoring/alert-followup`. Register the page with `dash.register_page` following `dashboard/pages/monitoring_alerts.py`.
3. `config/client_services.json`: add `{"display": true, "dummy": false}` for **emin**, and `display: false` for the other clients (Capstone, CDA enabled later by flipping the flag; no code change). Non-enabled clients must get the standard blocked-route behavior of `is_service_enabled`.
4. i18n: `nav.service.monitoring-alert-followup` ("Seguimiento de alertas" / "Alert follow-up") plus every string of §6, in `es.json` and `en.json` (`tests/test_i18n.py` must pass).
5. **Sidebar badge** on the nav entry: number of units with at least one pending (unanswered) item **for the viewing user** (mockup: "11"). Use the same refresh mechanism as the ERP badge (`ERP_PENDING_BADGE_ID` / `ERP_NAV_REFRESH_STORE_ID` pattern). The same number appears on the Revisión tab. Hidden when 0.

### 4.2 Page shell

Header "Seguimiento de alertas" + subtitle ("Registre qué hizo el cliente con cada alerta, el resultado y su opinión sobre la alerta. Se revisa cada semana con el cliente."), the standard **Fuentes de Datos** chip (shows which sources are available, e.g. `2/2`), and the optional **Operador** text field (placeholder "Ingrese su nombre…", persisted in the browser like the ERP pages). **No CODDI/Cliente toggle** (§4.6). Two sub-tabs: **Revisión** (with the pending badge) and **Resumen**.

### 4.3 Revisión — shared rules

* **Scope of the list.** Units that have at least one open (non-resolved) item. Units without items are listed in a collapsed block "Sin alertas · N unidades" (screen 1 only), collapsed by default.
* **Order.** Number of items desc → Anormal before Alerta → unit id asc. Same order in the left list of screens 2 and 3.
* **Unit classification** = worst classification among its open items (`status_scale.worst`).
* **Pending item** = open item with no `response_saved`.
* **Unit status roll-up** (shown as the response chip of a unit card and in the unit overview):
  1. Con acción — if any item has `answer = si`.
  2. else En evaluación — if any item has `answer = en_evaluacion`.
  3. else No — only if **every** item has `answer = no`.
  4. else Sin respuesta (no item answered, or a mix of `no` and unanswered).
  Chip styles: Con acción green with check; En evaluación blue with clock; No slate with minus; Sin respuesta white with dashed border and empty circle. Classification pills: Anormal red-tinted with dot, Alerta orange-tinted with dot (match the platform).
* **Per-viewer counts.** Every count, list and badge is computed from the data the logged-in user is allowed to see (`unit_filter`); see §4.6.
* **Unsaved changes.** If the form (screen 3) has unsaved input and the user changes alert, unit, tab or clicks Cerrar, ask "¿Descartar los cambios?" (Descartar / Seguir editando). No prompt when nothing was edited.

### 4.4 Item-creation job (reads sources, creates the follow-up items)

A background job that turns the sources into events. It must not be a viewer: **no `unit_filter` narrowing** (it sees all units of the client).

1. **When.** After each partitioner slot, gated like the mails: for slot `S`, run at `S + 20 min` (before the mail at `S + 30 min`, so a mail never references an item that does not exist yet), only if `partition_run_problem(...)` is `None` (partitioner run `ok`). Use `claim(job, day)`/`finish(...)` markers (`job = "alert_followup_items"`, one marker per slot) so several workers or a restart cannot run it twice. Implement in `src/data/` next to `partition_scheduler.py` and start it from the same scheduler. A manual entry point (`python -m ...` or a function) must exist to run it for one client on demand and for backfill.
2. **Per client, enabled sources.**

   | Client | Sources |
   |---|---|
   | EMIN | `alerts`, `fleet_history` |
   | Capstone, CDA | `alerts`, `predictive` |

   Driven by one small config (client → list of source adapters), not by `if client ==` branches, so adding a client or source is configuration.
3. **Adapter contract.** Each adapter returns a list of *candidate items*: `(unit, system, classification, title, evidence[], evidence_at)`. The job compares candidates with the current state rebuilt from events and emits:
   * `item_detected` for a candidate with no item;
   * `item_reopened` for a candidate whose item is resolved;
   * `item_evidence_added` when an open item has evidence not yet recorded (compare by evidence ref);
   * `item_resolved` for an open item whose source no longer produces a candidate, **only if** the source ran successfully this time (an empty/failed read must never resolve everything).
4. **Adapters.**
   * `alerts`: read through `load_alerts_since(client, since)` / `load_alerts_for_scope` (never the raw files, so V1 and V2 behave the same). Group by (unit, `sistema`). Window: alerts of the last **N days** (default 14, configurable per client). Classification from the alert severity through `get_status` ("Crítico" → Anormal). Title: the system name.
   * `fleet_history` (EMIN): from the beta report of the latest ISO week (`load_emin_historical_bundle`), take units in `weekly_review_order` (units with a finding). One item per (unit, domain of the finding). Classification mapping in Open decisions.
   * `predictive` (Capstone, CDA): for each enabled component (`enabled_predictive_components`, today `motor`), `load_unit_status_summary(client, component)`; a unit with `estado` in (`anormal`, `alerta`) is a candidate with system = component, title from `peor_modo`. Item key uses the component as the system.
5. **Idempotent and safe.** Same input twice produces no new events. The job only writes events; it never edits or deletes anything, and it never touches response events.
6. **Normalize** every unit id with `normalize_unit_id` before building keys.
7. **Failure handling.** An adapter error is logged with client+source, the other adapters still run, and the run is marked failed in its marker. No retry loop.

### 4.5 Write path (save semantics)

1. A response is written as **one new object** at the key in §3.1 (no read-modify-write).
2. Order: **S3 put first**, then the local mirror file (same relative path). The UI shows "Respuesta guardada" **only after the S3 put succeeded**. If S3 fails, show an error ("No se pudo guardar. Reintente.") and keep the form content so nothing is lost. Never report success for a local-only write.
3. Environments that must not write to the shared bucket (developer machines) use the same guard as `s3_uploader` / `--sync-s3`: without the explicit flag the write goes to local disk only and the UI shows a visible "modo local, no sincronizado" notice. Production writes S3 by default.
4. Clicking Guardar twice quickly must not create two events: disable the button while saving and send a client-generated `event_id` (the write is idempotent on that id).
5. Reads rebuild state from S3-synced files on EFS. After a save, the screen must reflect the new state immediately (read-your-write) without waiting for a sync: merge the just-written event into the in-memory state.
6. The job writes its events with the same S3-first helper. Put the helper in one module (e.g. `src/data/alert_followup_store.py`) used by the job, the screen and the mail hook.

### 4.6 Roles, permissions and unit visibility

1. **Role.** `actor_role` = `coddi` if the user's `user_type` is `internal`, `client` if `client`. Derived on the server; the page shows it read-only in the form footer ("Se guardará como **CODDI** · operador sin nombre"). The old CODDI/Cliente selector is **removed**.
2. **Operador** is optional free text, stored in `operator_name`. It is a label, not an identity: `actor_user_id` always comes from the session.
3. **Who can see the page:** anyone for whom `is_service_enabled(client, "monitoring-alert-followup")` is true. Both roles can read and write. There is no edit/delete of past events.
4. **Client scoping.** A user only reads and writes the client they are authenticated for (same rule as the rest of the dashboard); internal users follow the existing client selector.
5. **Unit filter.** The list of units, KPIs, badge, Resumen and the Excel are computed from items restricted with `unit_filter` for the **viewer** (a client user of Capstone sees only approved units; internal users see all). Never persist a narrowed result.

### 4.7 Screen 1 — Revisión, estado inicial (`01_estado_inicial.png`)

Default state of the Revisión tab. General view of the whole fleet.

1. **KPI row** (whole fleet). *Avance de la revisión* and *Unidades* are informative only; the other tiles are clickable:
   * **Avance de la revisión** — "N de M" = items with a response / open items, plus "% " and a progress bar (mockup: 6 de 18, 33 %).
   * **Unidades** — units with open items; subtitle "Anormal X · Alerta Y".
   * **Informadas** — units informed (§3.3); subtitle "N por correo" (units with at least one email delivery record).
   * **Con acción**, **En evaluación**, **No**, **Sin respuesta** — units per unit status (§4.3). Subtitles: Con acción "N % de informadas" (= informed units with status Con acción ÷ informed units); En evaluación "por decidir"; No "sin acción"; Sin respuesta "N informadas".
   * The four status tiles and Informadas act as **filters** on the card grid; a second click clears the filter. Unit tiles sum to the Unidades tile.
2. **Filter bar:** "Buscar unidad" (text, matches `unit_matches`), "Clasificación" toggle (Todos / Anormal / Alerta), "Fuente" select (Todas + the sources enabled for the client). Hint text: "Orden: más alertas primero · clic en un indicador para filtrar".
3. **"Unidades en seguimiento · N unidades"** grid of unit cards, background tinted by classification (red Anormal, orange Alerta). Each card: unit id, classification pill, "N alertas · M pendientes" (or "todas respondidas"), the unit-status chip, and "Informada" (envelope icon when it was also emailed) / "No informada". Click opens screen 2 on that unit.
4. **"Sin alertas · N unidades"** collapsed block with a "Mostrar" toggle listing units without open items.
5. Footnote: "Haga clic en una unidad para ver sus alertas y registrar la respuesta. El orden va de más a menos alertas; a igual cantidad, primero las Anormal."

### 4.8 Screen 2 — Unidad seleccionada (`02_unidad_seleccionada.png`)

Shown when a unit is selected. Replaces the old PDF/report view of the platform with the edit workflow.

1. **Left column:** "Buscar unidad" + the ordered unit list (compact cards: id, pill, counts, status chip); selected unit highlighted; caption "Revisión al DD/MM/YYYY · N unidades". The list keeps its scroll position when navigating.
2. **Unit header:** unit id, classification pill, informed tag ("Informada · Correo 10/12 · Plataforma", "Informada · Plataforma", or "No informada"), line "3 alertas · 2 respondidas · última respuesta 10/12/2026 · CODDI", position "1 / 13", buttons **Anterior**, **Siguiente** (previous/next unit in the current filtered order; disabled at the ends) and **Cerrar** (back to screen 1, keeping filters).
3. **Sistema filter:** chips "Todos n · <system> n …" filtering the alert chips below.
4. **"Alertas de la unidad":** one chip per item: response icon (check / clock / dashed circle / minus), **system**, source name and date of its newest evidence ("Alertas · 07/12"), and an orange badge "N nuevas" when the item has evidence newer than the last response's `evidence_seen_at`. Click opens screen 3.
5. **Default: no alert selected.** A blue banner reads "Seleccione una alerta de la unidad para registrar o editar su respuesta."
6. **"Vista general de la unidad"** (consolidated view): unit-status chip + "N alerta(s) sin respuesta"; four count tiles (Con acción, En evaluación, No, Sin respuesta, by item); **Seguimiento**, **Responsable** and **Última respuesta** (date · role) taken from the most recently saved response among the unit's items; **Revisiones** = the review dates on which this unit had responses (e.g. "17/11 · 10/12") with a **Ver historial** link that expands the list of response events (date, role/operator, item, answer). Right side, **"Últimas acciones por alerta"**: per item, the response chip, system · source, the saved `action_taken` text (or "Sin respuesta todavía.") and an **Abrir** link to screen 3.

### 4.9 Screen 3 — Alerta seleccionada (`03_alerta_seleccionada.png`)

Same shell as screen 2 with one item selected (its chip is highlighted).

1. Breadcrumb link "← Vista general de la unidad" (back to screen 2 with no selection).
2. **Item header:** source tag, system, "N alerta(s) · DD/MM", the item's response chip, "Alerta i de n" and **Anterior / Siguiente** between the unit's items (in the order of the chips).
3. **"Alertas incluidas"** table (read-only): *Fecha y hora* (local time via the existing display conversion, evidence stays UTC), *Alerta* (system · type text), *Severidad* (pill), *Enviada por* (e.g. "Correo 10/12 · Plataforma"; from the delivery log, "Plataforma" when only on the platform). For `alerts` items each row links to `/monitoring/alerts?alert=<id>`. For fleet_history / predictive items the rows are the finding records (week or snapshot date, level, short text).
4. **Form** (two columns):
   * *Respuesta*: **¿Se tomó alguna acción a partir de esta alerta?** radio **Sí / En evaluación / No** (required); **Acción concreta realizada** (textarea); **Resultado y retroalimentación del cliente** (textarea).
   * *Seguimiento y calidad de la alerta*: **Responsable** (text); **Estado de seguimiento** (select); **¿Reflejaba una condición real del activo?** Sí / Parcial / No; **¿Fue clara y entendible?** Claro / Confuso / Incompleto; **¿Qué debemos mejorar?** (optional textarea).
5. **Footer:** "Se guardará como **CODDI|Cliente** · <operator name or 'operador sin nombre'>", **Cancelar** (resets the form to the last saved state, with the discard prompt if edited) and **Guardar respuesta** (primary).
6. **Prefill.** If the item already has a response, the form is prefilled with the latest one; saving creates a new event. Below the form: "Historial de esta alerta" listing previous responses (date, role/operator, answer, short text) or "sin respuestas anteriores."
7. **Validation.** Only the answer is required. Text limits: 2,000 characters per field (counter shown near the limit). On save: S3-first write (§4.5), toast "Respuesta guardada", chip/KPIs/badge update immediately, and the form stays on the same item (the user advances with Siguiente).
8. **Consolidation.** Saving never changes other items; the unit overview is recomputed from the item responses.

### 4.10 Resumen tab (`04_resumen.png`)

Replaces the Excel. Unit-level, whole fleet (as visible to the viewer).

1. **Filters:** **Revisión al** (select of review dates, newest first; default = newest; also offers "Hoy"), **Comparar con** (default = the previous review date, labelled "(reunión anterior)", or "Sin comparación"), **Clasificación** (Todas / Anormal / Alerta), **Fuente**. Helper text under the filters: "El archivo incluye una hoja por clasificación, con las mismas columnas de la planilla de la reunión." and the **Descargar Excel** button.
2. **As-of semantics.** State "as of date D" = for each item, the latest `response_saved` with `occurred_at` ≤ end of D (local calendar day, America/Santiago), over the items that existed (detected and not resolved) at that moment. All numbers, charts and the table are computed this way, both for "Revisión al" and for "Comparar con". Nothing is stored per snapshot.
3. **KPI tiles** (unit level): Unidades (subtitle Anormal/Alerta split), Informadas al cliente, Con acción (subtitle "N % de las informadas"), En evaluación, No, Sin respuesta (subtitle "x informadas · y no informadas"). Deltas "+2 vs 17/11" (green when favorable, blue for En evaluación, neutral otherwise; arrow up/down) shown for Con acción, En evaluación, No, only when a comparison date is selected and the value changed.
4. **Chart "Respuesta por clasificación":** one stacked bar per classification (Anormal, Alerta) with the four statuses as segments (legend below), plus "N unidades" and "Informadas: x de n".
5. **Chart "Calidad percibida de las alertas":** two horizontal bar groups over items that have the quality answers: ¿Reflejaba una condición real del activo? (Sí / Parcial / No) and ¿Fue clara y entendible? (Claro / Confuso / Incompleto), with counts and a caption "N ítems con evaluación de calidad". Use the latest response per item. (Mockup numbers are examples.)
6. **Table "Detalle por unidad"**, one row per unit, consolidating its items: *Unidad* (+ pill), *Informada* (Sí, with envelope when also emailed / No), *¿Acción tomada?* (unit-status chip), *Acción concreta realizada*, *Retroalimentación del cliente*, *Seguimiento*, *Responsable*, *Actualizado* (date · role). For units with several items, the text cells join the items' texts as "<System>: <text>" separated by line breaks (long text is clamped with a tooltip/expand). Search box "Buscar unidad" and a "Mostrando n de N" counter; sorted like Revisión. Use a plain table (not a component that requires a client-side library).

### 4.11 Excel export

* Button **Descargar Excel**, file name `resumen_alertas_retroalimentacion_{client}_{YYYYMMDD}.xlsx` (date = "Revisión al").
* One sheet per classification (**Anormal**, **Alerta**) honoring the filters, **plus** a **Guía sesión** sheet identical to the existing one (copy its static content from the current Excel; engineering gets the file from the product owner).
* Each classification sheet reproduces the layout of the current Excel: title and subtitle rows ("Seguimiento al DD/MM/YYYY …"), a KPI block (*Unidades, Informadas, Con acción, En evaluación, No / sin respuesta*) **as formulas over the table below** like the original (`COUNTA`, `COUNTIF`), and a table with columns, in this order: **Unidad · Estado · Informada al cliente · Esta semana (informe DD/MM) · Reunión anterior (DD/MM) · ¿Acción tomada? · Acción concreta realizada · Retroalimentación del cliente · Beneficios · ¿Qué debemos mejorar? · Estado seguimiento · Responsable**.
* Column sources: *Esta semana* = the current evidence summary of the unit's items (system + title/ranking text); *Reunión anterior* = the unit's summary as of the "Comparar con" date; *Beneficios* is kept for compatibility and exported **empty** (no input field exists, see Open decisions); *¿Qué debemos mejorar?* = `improvement`, with the quality answers appended as "Precisión: …; Claridad: …" when present.
* Generated server-side from the same read model as the screen (so screen and file always agree), written with `openpyxl`. Units hidden from the viewer by `unit_filter` must not appear.

### 4.12 Placeholder for goal 2 (alerts already handled)

* **No behavior change.** Do not modify alert generation, thresholds, mail selection or any pipeline.
* Only guarantee that `response_saved` events carry what a future mechanism needs: `unit`, `item_id` (→ source + system), `answer`, `followup_status`, `responsible`, `occurred_at`. Document in code that these fields are the intended input of the future "condition already handled" rule.

### 4.13 Internationalization

Every UI string in §6 goes through the i18n catalogs (`es.json` as source, `en.json` translated). Dates: display `DD/MM/YYYY` in Spanish, converted from UTC to local with the existing display helpers (`format_local` / `to_local_naive`).

---

## 5. Functional Rules (summary)

* One item per (client, unit, source, system); an item may group many alerts.
* Feedback is **per item**; the **unit** view is a consolidation (roll-up in §4.3). Item answers are never overwritten, only superseded in display.
* A response is persisted **only after the S3 put succeeded**. Local files alone are not a save.
* Events are immutable; one file per event; no read-modify-write on shared files.
* The item job is idempotent, runs after the partitioner slot and before the mail, only when the partitioner run is `ok`, and resolves items only when its source was read successfully.
* The job sees all units; every screen, count, badge and export sees only the viewer's units.
* Role comes from the user; the screen has no role selector. Operador name is optional and only a label.
* "Informada" = visible to the client on the platform (evaluated as a client user) or sent by email (§3.3). The delivery log only adds the email channel and date.
* Sin respuesta is the absence of a response, not a stored value.
* All counts use the one status scale; "Crítico" displays as Anormal.
* Existing pages, mail content, alert generation and the ERP pages must remain unchanged.

---

## 6. Copy (Spanish UI strings)

Seguimiento de alertas · Revisión · Resumen · Operador (opcional) · Ingrese su nombre… · Avance de la revisión · alertas con respuesta · Unidades · Informadas · enviadas al cliente · Con acción · En evaluación · No · Sin respuesta · Buscar unidad · Clasificación · Todos · Anormal · Alerta · Fuente · Todas · Unidades en seguimiento · pendiente(s) · todas respondidas · Informada · No informada · Sin alertas · Mostrar · Anterior · Siguiente · Cerrar · Sistema · Alertas de la unidad · nuevas · Seleccione una alerta de la unidad para registrar o editar su respuesta. · Vista general de la unidad · Últimas acciones por alerta · Abrir · Ver historial · Vista general de la unidad (breadcrumb) · Alertas incluidas · Fecha y hora · Severidad · Enviada por · Respuesta · ¿Se tomó alguna acción a partir de esta alerta? · Sí / En evaluación / No · Acción concreta realizada · Resultado y retroalimentación del cliente · Seguimiento y calidad de la alerta · Responsable · Estado de seguimiento · ¿Reflejaba una condición real del activo? · Sí / Parcial / No · ¿Fue clara y entendible? · Claro / Confuso / Incompleto · ¿Qué debemos mejorar? (opcional) · Se guardará como · operador sin nombre · Cancelar · Guardar respuesta · Respuesta guardada · No se pudo guardar. Reintente. · ¿Descartar los cambios? · Historial de esta alerta · Revisión al · Comparar con · Descargar Excel · Respuesta por clasificación · Calidad percibida de las alertas · Detalle por unidad · Mostrando n de N.

---

## 7. Acceptance Criteria

**Navigation and access**
- [ ] "Seguimiento de alertas" appears in MONITOREO right after Alertas for EMIN, and not for clients with `display: false`; its route is blocked for them.
- [ ] The sidebar badge and the Revisión tab badge show the same number: units with ≥1 pending item for the viewer; hidden at 0.
- [ ] No CODDI/Cliente selector exists; the footer shows the role derived from the user; Operador is optional.

**Data and job**
- [ ] After a partitioner slot succeeds, the job creates `item_detected` events for new (unit, source, system) candidates; running it twice creates none.
- [ ] EMIN builds items from `alerts` + `fleet_history`; Capstone/CDA from `alerts` + `predictive`; no client has items from a source not configured for it.
- [ ] A source read that fails or returns nothing because of an error never produces `item_resolved` events.
- [ ] A condition that disappears produces `item_resolved`; if it returns, `item_reopened` with the same `item_id` and the old responses still visible as history.
- [ ] The job and the mail do not run twice when two workers are up (claim markers).
- [ ] Every mail sent writes a delivery record; a failure to write it does not fail the mail; no email addresses are stored.
- [ ] An item visible to the client on the platform shows as Informada (Plataforma) even with no email; with an email record it also shows Correo and its date; an item the client cannot see (unit filter or service disabled) and never emailed shows No informada, even when an internal user is viewing.

**Saving**
- [ ] Saving a response creates exactly one new JSON file under `data/alert_followup/bronze/{client}/events/dt=…/`, and the object exists in S3 before "Respuesta guardada" is shown.
- [ ] If S3 is unreachable the user sees the error and the form keeps its content; nothing is reported as saved.
- [ ] After an EFS refresh / restart that deletes unsynced local files, every response shown as saved is still there.
- [ ] Two users saving responses at the same time for different or the same item lose nothing (two events exist).
- [ ] A developer machine without the S3 flag does not write to the shared bucket and shows the local-mode notice.
- [ ] Double-clicking Guardar creates one event.

**Revisión**
- [ ] Screen 1 shows the KPI row, filters and cards ordered by item count desc → Anormal first → id; KPI tiles filter the cards; unit status tiles add up to Unidades.
- [ ] The unit roll-up follows §4.3 (any Sí → Con acción; else any En evaluación; else all No → No; else Sin respuesta).
- [ ] Selecting a unit shows screen 2 with no alert selected and the blue banner; Anterior/Siguiente move across units in the current filtered order; Cerrar returns to screen 1 with filters kept.
- [ ] Selecting an alert chip shows screen 3 with the evidence table and the form; Anterior/Siguiente move across the unit's items; the breadcrumb returns to the overview.
- [ ] "N nuevas" appears when evidence is newer than the last response and disappears after saving a response on that item.
- [ ] Editing a field and switching alert/unit asks "¿Descartar los cambios?"; with no edits there is no prompt.
- [ ] Saving updates chip, unit status, KPIs and badge immediately; the unit overview "Últimas acciones" reflects the new text.
- [ ] For `alerts` items, each evidence row opens `/monitoring/alerts?alert=<id>`.

**Resumen and Excel**
- [ ] "Revisión al" lists the dates on which responses were saved; changing it recalculates KPIs, charts and table as of that date.
- [ ] With "Comparar con" selected the deltas equal KPI(as-of A) − KPI(as-of B); no delta when unchanged or without comparison.
- [ ] Tile values, chart totals and table rows agree with each other and with the Revisión tab for the same date.
- [ ] The downloaded .xlsx has one sheet per classification with the column order of §4.11, KPI cells as formulas that match the table, and a Guía sesión sheet.
- [ ] Opening the same date as a client user of Capstone shows only approved units in screen, charts and Excel; an internal user sees all.

**Non-regression**
- [ ] Alerts, mailing content, ERP pages and all other pages behave as before; `tests/test_client_services.py`, `tests/test_i18n.py`, `tests/test_dash_ids.py` and `tests/test_w34_callback_registration.py` pass.
- [ ] New tests cover: item key/idempotency, roll-up rule, as-of computation, S3-first write failure path, unit-filter scoping of counts, Excel columns.

---

## 8. Engineering checks (before building)

1. **Writable path.** Confirm `data/alert_followup/` is writable on the production EFS and that S3 sync covers a new top-level technique folder (bucket prefix and IAM). The ERP store is the only other non-medallion writer; this feature must be medallion.
2. **Does the periodic EFS refresh delete unsynced local files?** `s3_downloader.download_folder` does at startup. If the periodic refresh does too, the local mirror write in §4.5 is only a cache, which the S3-first rule already covers; confirm so the read path does not rely on the mirror.
3. **Shared bucket between environments.** Confirm whether main and dev share the bucket and decide the write guard (§4.5.3) accordingly.
4. **Mail hook.** Find the single call site after a successful send in `src/mailing/` and confirm it has the alert ids and unit ids of the content (`mailable_records` in `alert_summary.py`). Also confirm the service ids that show each source on the platform (used for the platform-visibility rule, §3.3), especially the predictive one.
5. **Alert id stability.** V1 `FusionID` vs V2 `alert_id`: confirm ids are stable across partition reruns, otherwise delivery records cannot be matched to items. Also confirm which column carries severity for the `alerts` adapter.
6. **Histórico de flota beta report.** Confirm, with the owner of the beta report, which field defines a finding's domain and how `level` / `weekly_review_order` map to Anormal / Alerta (Open decision 1).
7. **Read cost.** The screen rebuilds state from many small files. Measure with ~6 months of weekly meetings and a 50-unit fleet; add the caching or silver materialization of §3.1 if the page takes more than ~1 s.
8. **Clock and day boundary.** Review dates use America/Santiago calendar days, events are stored UTC.

---

## 9. Open decisions (need an owner's answer; defaults proposed)

| # | Decision | Proposed default |
|---|---|---|
| 1 | **Fleet history → classification** (user labels Crítico / Alerta / Seguimiento / Sin hallazgos vs the report's `level` `high`/`low`) | **Decided:** Crítico → Anormal; Alerta → Alerta; Seguimiento and Sin hallazgos → no item. Engineering still maps these labels to the report fields (check 6) |
| 2 | **Unit status roll-up** (§4.3) was proposed in the mockup, not formally approved | As written in §4.3 |
| 3 | **"Informada"**: does platform visibility count? | **Decided: yes.** Informed = visible on the platform to the client or emailed (§3.3) |
| 4 | **Review date definition** | A date with at least one saved response; plus "Hoy" |
| 5 | **Technique and layer names** | **Decided:** `alert_followup` / `bronze` (silver/golden only if materialized) |
| 6 | **Estado de seguimiento values** | **Decided:** empty, "En seguimiento", "Cerrado" |
| 7 | **"Beneficios" column** exists in the Excel, empty in the sample and absent from the mockup form | Keep the column in the export, empty; no input field |
| 8 | **Evidence window** for the `alerts` adapter | 14 days, per-client configurable |
| 9 | **Resolution of items** when the source stops flagging a unit | Auto-resolve, history kept (§4.4.3) |

---

## 10. Optional considerations (not in scope)

* A manual "reabrir / cerrar ítem" action.
* Per-item comments from several users as a thread (today each save is a full response).
* Email reminder to CODDI before the weekly meeting listing pending items.
* Showing the last response inline on the Alertas page next to each alert.
* Using `quality_real_condition = no` as a false-positive signal in threshold tuning (belongs to goal 2).

---

## 11. Mockups

The four PNGs are static renders of an interactive mockup. Spanish UI as intended for production.

| File | Screen | Section |
|---|---|---|
| `mockups/01_estado_inicial.png` | Revisión — estado inicial (fleet) | §4.7 |
| `mockups/02_unidad_seleccionada.png` | Revisión — unidad seleccionada, no alert selected | §4.8 |
| `mockups/03_alerta_seleccionada.png` | Revisión — alerta seleccionada (form) | §4.9 |
| `mockups/04_resumen.png` | Resumen | §4.10 |

Notes on the mockup:

* **Sample data.** Units (CA-80 … CA-93), texts and counts come from the Capstone-style feedback sheet of 10/12/2026 and are **illustrative** for EMIN, whose units use other ids (CT-, MOT-, EXC-, BULL-, …). Alert counts per unit (18 items over 13 units) and the quality figures in Resumen are invented examples.
* **Informada.** The mockup shows "No informada" on many cards as a sample. Under the confirmed rule a unit is "No informada" only when the client cannot see it on the platform and it was not emailed; for EMIN most units will be informed (Plataforma, plus Correo when emailed). Treat the card/tile numbers for Informadas as sample values.
* Mockup figures that follow the rules: sidebar/tab badge 11 = units with ≥1 pending item; "6 de 18" = items with a response / open items; unit tiles 3 + 1 + 0 + 9 = 13.
* Not drawn in the mockup, defined in this spec: "Ver historial" list, the discard prompt, the saved/error toasts, the local-mode notice, the "Hoy" option in Revisión al, empty states ("No hay alertas para seguimiento").
* The mockup shell (sidebar, header chip Fuentes de Datos) is the existing platform layout; the "Seguimiento de alertas" nav entry and badge are new.

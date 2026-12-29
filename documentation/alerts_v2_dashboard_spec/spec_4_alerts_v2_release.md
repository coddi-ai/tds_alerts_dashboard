## Technical Requirement — Close and release Alerts V2 for CDA, Capstone and EMIN

**Spec 4** · 2026-12-17 · Monitoreo > Alertas · `coddi-ai/tds_alerts_dashboard` (`dev`, last reviewed by the pipeline team at `64f489c`)

Continues `spec_3_alerts_final_wiring.md`. Where they differ, this document applies.

### Context

The pipeline team published the pre-alerts for the three clients and the missing telemetry for Capstone and EMIN. This comes from their reports of 15–16 Dec; it has not yet been verified from the dashboard.

**Decisions by the requirement owner (17 Dec)**

1. All three clients are released together. No per-client switch.
2. Generic CDA analyses are acceptable for now.
3. Oil samples with status `Alerta` must raise alerts. Today only `Anormal` samples do.

Releasing CDA also means accepting its old data (last alert 16 Jul) and no maintenance reference.

### Required Changes

#### Part A — Pipeline team (release dependencies)

**A-1. Publish CDA telemetry to the final path**
- Today CDA telemetry is only under the temporary prefix `_prueba_modelo_v2/`.
- Publish events, component status, daily signal summary and limits under `telemetry/cda/`, and confirm the final source of minute signals.
- State the date coverage of each table. Local copies found so far cover only some days of July 2026.

**A-2. Raise alerts from `Alerta` oil samples**
- Replaces the `Anormal`-only filter, for the three clients. `Anormal` samples keep raising alerts.
- Apply the common promotion policy (`Alerta` → `MEDIUM`), including its cooldown and repetition rules, and document it.
- Republish Gold and Silver together, with analyses for every new alert.
- Existing `alert_id` values must not change.
- Every `Alerta` and `Anormal` sample in scope must end in an alert or in a recorded decision saying why not.
- Report alert counts per client before and after.

#### Part B — Dashboard

**B-1. Read the published packages** (`config/alerts_v2.yaml`)

Replace `alert_source: test` for the three clients:

```yaml
sources:
  published_v2:
    alerts: alerts/gold/{client}/alerts_v2
    pre_alerts: alerts/silver/{client}/alerts_v2
clients:
  cda:      { alert_source: published_v2, telemetry: "telemetry/{client}" }   # after A-1
  capstone: { alert_source: published_v2, telemetry: "telemetry/{client}" }
  emin:     { alert_source: published_v2, telemetry: "telemetry/{client}" }
```

- Merge into the existing file.
- Capstone minute signals stay on the weekly wide files (`telemetry/silver/capstone/Telemetry_Wide_With_States`).
- Remove every `test/`, `_prueba_modelo_v2/` and backtest source from the production configuration.
- Refresh the local mirror.

**B-2. Draw the trigger limits from the pre-alert**
- Applies to "Ventana de la alerta", signal triggers.
- Today limits come from the limits table and depend on the operating state, so many Capstone signal alerts draw no limit zone (175 of 429 in the 10 Dec check).
- Draw the trigger signal's limits from the pre-alert `metrics` (`*_limit`, `minutes_by_state`), for the state in which it fired. This replaces the table lookup for the trigger signal.
- If `metrics` has no limits, use the pre-alert's `limits_version`. If neither resolves, show "Límites no disponibles".

**B-3. Accept evidence whose table version changed**
- An evidence reference that resolves by its key (for example `event_id`) must be shown, even if the table's `dataset_version` or hash differs from the one stored in Gold.

**B-4. Verify with the published data**

Write `data_study_final.md` (spec 3, Part A), limited to what changed, the integrity checks and a readiness line per client. Then check on screen:

| Case | Expected |
|---|---|
| Capstone `al_d1b644fcb214852f2cd9`, `al_96107f4fe1950f855a5b` | "Disparo" line and limits matching the pre-alert |
| Capstone oil `al_11b4de46252e2848a82a` | Oil sample shown; telemetry badge matches the data |
| EMIN `al_185670d1d5b752c426cc`, `al_37927fff22acc70db381` | Timeline shows and highlights the trigger event |
| EMIN, the 19 event alerts after 18 Nov | Same as above |
| CDA, one telemetry and one oil alert | Limits and "Disparo" on the telemetry one; generic text; maintenance "No disponible" |

Also run the spec 2 acceptance criteria for the three clients, including the shared consumers, and report loading times.

**B-5. Release**
- Keep `enabled: false` until A-1, A-2 and B-1 to B-4 are done. Test with `ALERTS_V2_ENABLED=1`.
- Repeat B-4 on the republished packages from A-2.
- Turn the switch on for all clients with the requirement owner's approval.

### Functional Rules

- The dashboard does not create alerts from oil samples or recalculate type, severity or counts.
- Missing data is never shown as Normal or as zero.
- Keep the current fallbacks for open items: derived Subsistema (B1), own oil compartment table (B2), no revised marker (B3), signal codes as delivered (B4), inferred "No aplica" (B5), Spanish analysis in English (B6).
- CDA maintenance shows "No disponible".
- Some EMIN oil alerts will show telemetry "Sin datos": 42 of 63 had no status row for their component.
- Production must read only files that exist in S3.

### Acceptance Criteria

- [ ] No production source points to `test/`, `_prueba_modelo_v2/` or a backtest.
- [ ] 100% of trigger pre-alerts resolve for the three clients.
- [ ] `Alerta` samples raise alerts according to the documented rule, and previous `alert_id` values are unchanged.
- [ ] Alert counts on screen match the published manifests.
- [ ] Every case in B-4 gives the expected result.
- [ ] A reference with a changed table version is still shown.
- [ ] Spec 2 acceptance criteria pass for CDA, Capstone and EMIN.
- [ ] `data_study_final.md` has been reviewed before the switch is turned on.

### Open points (defaults apply unless the owner says otherwise)

| Point | Default |
|---|---|
| CDA oil history 2021–2025, which will likely grow with A-2 | Shown as delivered |
| Analyses for new Capstone and EMIN oil alerts | Real AI text, as for existing alerts; CDA stays generic |
| CDA opens empty under the default date range | Check in B-4 and decide then |

### Not in this release

Scheduled publication and a common `as_of` (A6), CDA maintenance, B1–B7 and N1–N6. Without A6 the released data is a fixed snapshot that will not update by itself; approval of the EMIN reference is also still pending.

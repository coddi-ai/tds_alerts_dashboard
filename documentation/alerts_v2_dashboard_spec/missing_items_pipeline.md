# Missing items for the Alerts dashboard — for the pipeline team

**Version 2** · 2026-12-06 · Source: `data_inventory.md` (data checked 2026-12-04), `alerts_contracts.md` 0.3.1 and the build of spec 2 (checked against the sample data on 2026-12-06)

**Changes since version 1:** following addendum 1, M02, M03, M04 and M16 are removed (they were about old or limited data) and M10 moved to the last section; the other items keep their numbers, and the blockers that remain are M01, M05, M06 and M07. M26, M27 and M30 are new, and so are Q02 and Q03. M05, M08, M09, M12, M13 and M14 were corrected or completed (the last column now says what the built page does).

The dashboard team has built the new Alerts page (Monitoreo > Alertas) on the current sample data, for CDA, Capstone and EMIN. It stays off until it is released (spec 3). This list is what information the data still lacks: a field, a link between datasets, a mapping or a rule. Old, short or incomplete data is not listed here (see the last section). The dashboard team adds to it while building. When changes are delivered, the final data is studied again, item by item, before connecting it.

**Priority (proposed)**

- **Blocker:** the new page should not replace today's page until this is solved, because users would lose something they have.
- **Gap:** the page works and says what is missing.

Please answer each item with: **will deliver (date)**, **will not deliver**, or **question**.

## Blockers

| ID | What is needed | Clients | What we found | Dashboard meanwhile |
|---|---|---|---|---|
| M01 | Final folders, file layout and columns for alerts, evidence, AI analyses, pre-alerts and telemetry tables, with contracts that match them | All | Alerts sit in test, live and backtest folders. CDA and Capstone telemetry is only in `_prueba_modelo_v2` (replay). Data is stamped 0.3.1; only 0.2.0 contracts are on the dashboard team's machine | Reads the sample folders set by configuration |
| M05 | Event → component (and subsystem) mapping | EMIN | Today's page shows 8 systems. V2 alerts show only Motor and Transmisión. In events, `component` is `OTHER` in 99.7% and `domain` is `UNMAPPED` in 99.2% | Shows the two components. Transmisión is grouped under "Tren de fuerza" with its own name as Subsistema; Motor shows "Sin subsistema" |
| M06 | Real AI analyses | CDA | All 645 texts are the same generic template. Today's CDA alerts have their own text | Template in "Diagnóstico"; checks "No disponible" |
| M07 | Maintenance reference per alert (evidence, or the week to use) | CDA | V2 alerts and evidence have none. Today's alerts carry `Semana_Resumen_Mantencion`. The 0.3.1 contract marks the maintenance pipeline as not deployed | "No disponible" |

## Gaps

| ID | What is needed | Clients | What we found | Dashboard meanwhile |
|---|---|---|---|---|
| M08 | A `subsystem` column on every alert | All | `alert_group` is always `ALL`. Via pre-alerts: Capstone telemetry alerts 100%, CDA 25.9% (engine only). EMIN and oil alerts: none | Derives it: powertrain components use their own name; telemetry alerts use the trigger pre-alert's `subsystem`, then the `signal_daily` subsystem of the signal; oil alerts use the oil compartment; otherwise "Sin subsistema" |
| M09 | Oil compartment on oil alerts, and the oil compartment map (component, position → `componentName`) | All | Neither is available. CDA has 10 compartment names, EMIN 23 | Uses its own table (`config/alert_oil_compartments_v2.yaml`, waiting for the requirement owner's review) and takes the compartment of an oil alert from its trigger sample |
| M11 | Oil pre-alerts in the live pre-alert folder | Capstone | 20 of 21 oil alerts point to a pre-alert that is not in any local table | Works from the oil sample |
| M12 | Context evidence on alerts, as the 0.3.1 contract describes | All | Capstone live alerts have no context rows. No set has the latest oil sample as context | Looks up the sample (by `sample_number`, else the last sample of the compartment reported by the alert date) and the status itself |
| M13 | Component status computed with the same rules as the alerts, for every alert day | CDA, Capstone | Status uses rule 2.0.0 and live alerts 1.1.0. 2 of 3 live telemetry alerts show `NORMAL` that day. Only 8 of 24 live alerts have a status row | Telemetry-triggered alert: the badge is never Normal or "Sin datos" (severity High reads Anormal, otherwise Alerta). Oil-triggered alert: the status of the alert day, or of the corroborating days, else "Sin datos"; data after the alert only appears as a note |
| M14 | One final limit rule | CDA, Capstone | Replay: 3 limits, share of minutes. Live: 2 limits, points. Both are stamped 0.3.1 | Supports both: 3 limit lines for the replay rule, 2 ("Advertencia" / "Crítico") for the live one, each read at the trigger pre-alert's `limits_version`. The "Disparo" line shows the fraction or the points as each rule defines them |
| M15 | Limits, peak time and operating state in the trigger evidence | CDA, Capstone | Only the peak value and a minute count | Looks them up by `limits_version` |
| M17 | Review of some limits | Capstone | In 6.3% (1,548) of replay pre-alerts, the marginal limit is under half the peak value, mostly pressure signals | Draws the limits as delivered |
| M18 | A "current analysis" flag, and a retry or fallback for failed ones | Capstone, EMIN | Up to 7 analyses per alert. Capstone live: 10 of 44 `FAILED`; one alert has none that worked | Latest `OK`, else the alert summary |
| M19 | Clean analysis text | Capstone | Seen: an unrounded number (`56.00000000000001`) and a cut sentence | Shows the text as delivered |
| M20 | AI analysis in English | All | V2 analyses are Spanish only. Today most CDA and Capstone alerts also have English text | English interface shows Spanish |
| M21 | Unit alias table | EMIN | Oil writes `BULL_027` for `BULL-027`. Some events use VIN-like ids | Replaces `_` with `-` for oil |
| M22 | Evidence `dataset` names that point to real folders | All | For example `oil/gold/classified`, while the folder is `oil/golden/{client}/` | Resolves them by configuration |
| M23 | Event names in Spanish | EMIN | Some are in Portuguese (`Arranque Excessivo do Motor`) | Shows them as delivered |
| M26 | Spanish `subject_labels` for every signal | Capstone | 65 of 539 test alerts (60 as the first label) carry the raw code (`ecu_temp_c`, `coolant_temp_c`, `egt_01_c`) where the others have a Spanish name. CDA and EMIN labels are names. The 24 live alerts are all names | Shows the Spanish name of the signal from the dashboard's signal catalogue when it knows the code, else the label as delivered |
| M27 | Report date of the oil trigger sample on the alert (or in its evidence) | All | An oil alert's `alert_date` is the sampling day. The report date is only in the oil table | Looks it up by `sample_number` in `oil/golden/{client}/classified.parquet`. If the sample is not there it says so and shows no date |
| M30 | A statement of which components have telemetry and which have oil, per client | All | The page infers "No aplica" for telemetry from the components that appear in `component_status`, and for oil from the compartment table. Neither is written down by the pipelines | Shows "No aplica" only for those cases. Anything else with no data reads "Sin datos" / "Sin muestra" |

## Question

| ID | Question |
|---|---|
| Q01 | Since 13 Oct, 36 Capstone oil samples were not Normal and 21 raised an alert. Is it expected that the other 15 did not? |
| Q02 | CDA: the oil of the steering is mapped to the `sistema de direccion` compartment because V2 names the component (`STEERING`). Is that right? CDA brake wheels (`FL` `FR` `RL` `RR`) are left without a compartment until it is known which of `rueda delantera …` and `mando final trasero …` holds their oil. See `oil_compartment_mapping_review.md` |
| Q03 | When a telemetry alert and the component status disagree (an alert of severity High on a day the status says `NORMAL`), which one should the page believe? The page keeps the alert's severity so that an alert that fired never reads Normal on its own page |

## Not requested

- Probable cause and verification question: the new page does not show them.
- The legacy compatibility view of the alerts contract: the new page reads V2 directly.
- Raw signals for EMIN: the page uses events.

## Please include in the updated data (not blockers)

- Recent data for EMIN, CDA and Capstone.
- At least 12 weeks of history before the alerts, to test "Tendencia".
- Some oil alerts for CDA and EMIN, to test the oil screens.

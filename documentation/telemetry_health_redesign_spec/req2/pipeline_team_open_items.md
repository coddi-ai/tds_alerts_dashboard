# Telemetry data: what is missing or wrong (for the pipeline team)

Written for: the pipeline / ETL team. Date: 2026-12-07.

The dashboard side is finished and needs nothing from you. This note lists only problems and gaps I found in the data while testing it.

**What I checked.** I read the local copies of the gold tables (`data/_prueba_modelo_v2/telemetry/{client}/gold/`: `signal_daily`, `limits`, `data_freshness`) and of the silver files (`data/telemetry/silver/{client}/Telemetry_Wide_With_States/`). The clients are Capstone and CDA. Production may be ahead of these copies, so check each item against production before acting on it.

## 1. Problems found

### P1. Capstone `signal_daily` has a hole of about four months (the most serious one)
- There are no gold daily rows from **2026-05-04 to 2026-08-30**. Only 3 days exist in May, none in June or July, and 1 day in August. 119 of the 322 calendar days between 2026-01-05 and 2026-11-22 are missing.
- The silver weekly files for those same weeks exist and are full, with 49 to 54 units each (for example Week24 and Week28).
- `limits` for Capstone also skips `20260501`, `20260601` and `20260701` (the versions go `20260401` then `20260801`).
- CDA has no such hole: it has every day from January to 2026-07-18.
- Effect on the dashboard: any 30 or 90 day window of Capstone that reaches back into those months shows blank days and a matrix full of "sin datos".

### P2. Capstone gold is behind silver, and the freshness flag does not say so
- `signal_daily` ends on **2026-11-22**. The silver files run to **2026-11-30**, with about 52 units per day for 2026-11-23 to 2026-11-30.
- `data_freshness` for the run of 2026-11-27 reports `last_ts` 2026-11-22 12:31 and `lag_hours` 110.5, with `expected_lag_hours` 96. The feed is still marked `ACTIVE`, although the lag is above the expected one.
- This may only be my local copy being stale. If production behaves the same, the late data is not flagged.

### P3. The `ALL` rows carry no limits
- In `signal_daily`, the six limit columns (`marginal_*`, `condemning_*`, `critical_*`, above and below) are **empty in 100% of the `ALL` rows**, for both clients.
- Limits exist only on the per-state rows (about 85 to 89% of them for the "above" side and 11 to 17% for the "below" side, which is just each signal's direction).
- These states never have limits: Capstone `ALTA_EN_VACIO` and `RETARDO`, and CDA `UNKNOWN`.
- A signal looked at over "all states" therefore has no limit lines. This is why the Capstone signal in the spec (O8) showed "Límites no disponibles".
- The dashboard no longer asks `ALL` for limits: it draws readings, limits and zones from one fixed state (Operación, else Potencia for Capstone) and uses `ALL` only for the percentages and the data received. Checked on the real Capstone data: with Potencia the zones and limit lines appear.
- Still worth confirming: is it intended that `ALL` has no limits? If the ETL ever publishes a limit on `ALL`, the dashboard does not need it, so there is nothing to change on the pipeline side for this.

### P4. `ALL` is not the sum of its states
- In 98.8% of Capstone rows and 94.4% of CDA rows, `n_minutes` of `ALL` is **less** than the sum of the state rows. Capstone's median gap is 192 minutes a day.
- Cause I found: `ALL` counts only the minutes where `AlertGatePassed` is true, and the state rows count every minute (CA-30, 2026-11-22: `ALL` 406 minutes; `TRANSICION` 352 plus `POTENCIA` 118 gives 470; the gate passed on 406 of 470).
- Is that intended? A user can read one percentage for "all states" and another for the sum of the states, with no visible reason.

### P5. Units without data
- **CA-46** (Capstone) has `signal_daily` history but no silver rows in the last 6 weeks. It is the unit `data_freshness` lists as `units_without_data_7d`.
- **T_12** (CDA) had no data in the last 7 days before the feed paused.
- Four units appear in the Capstone silver files but have **no** `signal_daily` rows: `PALA 5 M1`, `PALA 5 M2`, `PALA 6 M1` and `PALA 6 M2`. Silver has 53 units and the catalog says 50. Are these out of scope on purpose?

### P6. Feed paused (CDA)
- CDA's `feed_status` is `PAUSED` and its last data is **2026-07-18**. This is probably known. I mention it because the dashboard will keep showing July as the latest day.

## 2. Silver signals that are not evaluated, and null columns (information)

Silver columns that have no rows in `signal_daily`. Please confirm they are left out on purpose.
- **Capstone (10):** `engine_speed_rpm`, `engine_load_pct`, `power_hp`, `fan_speed_rpm`, `oil_level_pct`, `egt_avg_c`, `compressor_intake_temp_c`, `oil_filter_dp_mcrs_psi`, `post_engine_pressure_psi`, `oil_priming_state`.
- **CDA (17):** `AmbAirTemp`, `AtmosPres`, `BoostPres`, `CompInPres1`, `CompInPres2`, `DiffLubePres`, `EngOilFltr`, `EngSpd`, `GearSelect`, `GroundSpd`, `LckupSlip`, `Payload`, `ThrottlPos`, `TrboInPres`, `TrboOutPres`, `TrnGear`, `TrnSlip`.

Null shares in silver (last 6 weeks):
- **Capstone:** `oil_level_pct` 67%, `compressor_intake_temp_c` and `fan_speed_rpm` 33%, `post_engine_pressure_psi` 24.5%.
- **CDA:** `CompInPres1`, `CompInPres2` and `EngOilFltr` are 100% null. Two evaluated signals are mostly null: `RtLtExhTemp` 42% and `AirFltr` 41%.

## 3. What looks right

These were checked and need no action.
- **Units and time:** no duplicate (unit, minute) rows in silver, and `Fecha` is UTC. Minutes per unit, day and state match `signal_daily` exactly (for example Capstone `TRANSICION` 352 and `POTENCIA` 118).
- **Daily windows:** `signal_daily` windows follow local midnight, with 23 and 25 hour days at the daylight-saving changes (`window_start` is 03:00 or 04:00 UTC). The CDA rows with more than 1,440 minutes are those 25-hour days.
- **Counts:** `n_valid` is never above `n_minutes` and `n_evaluated` is never above `n_valid`. `n_marginal`, `n_condemning` and `n_critical` are non-decreasing in 100% of rows, as cumulative counts would be. Please confirm they are meant to be cumulative.
- **Limits:** every evaluated signal has limits in at least one state, and the `limits_version` values in `signal_daily` exist in the `limits` table.

## 4. Still open from the spec (no data seen)

- **Context tiles:** the three context tiles of signal T_18 show "—". Missing data or a dashboard bug (O9)?
- **Trigger fields:** the value catalog and scale of `trigger_level`, `trigger_window_kind`, `trigger_fraction` and `trigger_threshold`.
- **Signal rank:** can the ETL publish a rank for signals inside a group (O7)?
- **"Fuera del límite":** with two limit levels in live data, does it mean beyond the lower one (O5)?

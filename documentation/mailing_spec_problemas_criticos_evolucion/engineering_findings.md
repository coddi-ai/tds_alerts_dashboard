# Engineering findings — e-mails "Problemas críticos" and "Evolución"

Date: 2026-12-09 · Written for: the requirement owner and the producer team · Spec: `spec_mailing_problemas_criticos_evolucion.md` v1.1 (the five "Engineering checks" and what to confirm before the first Monday).

## What was built

| Piece | File |
| --- | --- |
| Data rules, positions, levels, comparison (pure) | `src/mailing/fleet_history.py` |
| Scatter as HTML (a table grid, no image) | `src/mailing/fleet_scatter_html.py` |
| Both e-mails (subject, HTML, alt text) and their template | `src/mailing/fleet_mail.py`, `templates/fleet_history.html` |
| Schedule, gate, baseline, send, record | `src/mailing/fleet_history_job.py`, `fleet_history_store.py` |
| Scheduler tick, manual send / preview, admin-page selector | `scheduler.py`, `service.py`, `dashboard/callbacks/mailing_callbacks.py`, `dashboard/tabs/tab_mailing.py` |
| Configuration (clients, schedule, support address) | `src/mailing/config.py` (`FLEET_HISTORY_*`) |
| Copy, es + en | `src/i18n/locales/*.json`, keys `fleet_mail.*` and `mailing.report_kind.*` |
| Tests | `tests/test_fleet_history_mail.py` (44) |

The weekly summary and the high-severity mail are untouched (their tests pass).

## Engineering checks

1. **A daily object for every calendar day, Sundays included — yes, with a timing risk to confirm.** The 84 objects under `daily_scores/` (16 Sep to 8 Dec 2026) have no gap and 12 of each weekday. **But all 84 were written at the same instant, 9 Dec 23:57 UTC (20:57 Santiago),** so this is a backfill and only tells us one thing about timing: the object of operating day D (here 8 Dec) was published the evening of D+1. If the daily job keeps that rhythm, the object of **Sunday is not there on Monday 08:00**, and the gate (change 1.3) stops the Monday mail every week ("expected 14-12, latest found 13-12" style message). The same applies to Wednesday and the Thursday 18:00 mail only if publication is after 18:00.

   **Update 2026-12-10:** the run of 10 Dec was published at 15:09 Santiago (day 9 Dec), so the Monday slot was moved from 08:00 to **16:30** (`FLEET_HISTORY_SCHEDULES`; the spec says 08:00). Thursday 18:00 keeps working with Wednesday's object. Still to confirm with the producer (`historical_analysis/missing_items.md`, M1). Decision 2 assumed timing is fine; please confirm the producer publishes day D **before 08:00 on D+1**. The mails do not work around it (no earlier day is used).
2. **Where the axes and the level come from.** The daily objects carry only the day's score (`points`, 0–65) and the flags; they have **no** Puntos de Riesgo (cumulative) and **no** Promedio histórico. "The dashboard's logic" was applied as follows (the same reading as the dashboard's scatter when the weekly package has no `condition_model`):
   - x, Puntaje del corte = the unit's `points` on the operating day.
   - y, Promedio histórico anterior = `beta_report.rows[].comparison.previous_average` of the newest valid weekly package, **the same value for both days of the Thursday mail** (the arrows are therefore horizontal). A unit without one is listed with "No disponible" and not plotted.
   - Level and zone = `classify_condition_level` and `zone_of` with the shared thresholds (10 / 29). Nothing is hard-coded in the mails.
   
   **Please confirm this reading.** If the intended x is something else (for example the cumulative Puntos de Riesgo of the old `condition_model`), the daily objects do not contain it and the producer has to add it; only `fleet_history.position_of` and `historical_averages` change.
3. **Scale consequence — "critical" is rare on the daily scale.** In the 84 days published, a unit reached 29 or more on **25 days** (37 unit-days, 0.9 % of 4,200; maximum 53). On 8 Dec **no unit** was critical, so the Monday mail of that week would have been "Sin unidades críticas" with a grey scatter. This is the same scale question as Q-A1 of `historical_analysis/pipeline_note_condition_model_and_evidence_charts.md`.
4. **Reuse of the weekly summary's plumbing.** Scheduler thread, recipients (`recipients.scheduled_emails`, technical-only while `SCHEDULED_TECHNICAL_ONLY_CLIENTS` has EMIN), pre-send S3 refresh (`data_sync.sync_before_send`, once per slot) and the admin page's preview and manual send are reused. The manual send is the admin page's own: a new "Informe" selector (shown only for a client with these mails on) chooses the summary or one of the two; it applies the same data rules and shows the reason when one stops it. A manual send never touches the scheduled record.
5. **Where the send record lives.** `logs/mailing/fleet_history/<mail>_<client>_<date>.json` (`MAILING_STATE_DIR`): the same mounted volume as the exactly-once markers, outside `data/`, so the S3 → EFS refresh cannot delete it. Created with `O_CREAT | O_EXCL` before sending (a slot never sends twice; a failed send is not retried), updated with status `ok` / `failed` / `gated`, reference day, baseline day, run, `evidence_as_of`, critical and without-evidence counts, and the sent time. `gated` (not in the spec's three values) marks "a data rule stopped it, nothing sent"; the Thursday mail only treats a Monday record with status `ok` as the Monday mail.
6. **The chart is HTML, not an image.** The mail transport (Lambda `CDA-alert`) accepts only `mailTo`, `mailSubject` and `mailText` (HTML): no attachments, no `cid:` images, and Gmail does not show `data:` images. So the scatter is drawn as an e-mail-safe table grid inside the message (`fleet_scatter_html.py`): cell background = zone tint, a rounded `div` in a cell = a unit, cell borders = the dashed limit lines, a ring = the baseline position, a line and `►` = the arrow. Runs of empty cells are merged (`colspan`), so the chart is about 15–25 KB and a mail 32–50 KB (Gmail clips messages over about 102 KB, which a table of more than about 50 changed units would reach). Consequences of the grid:
   - Resolution is one unit of Promedio histórico per row and two units of Puntaje del corte per column (the red limit and the green limit are cell edges, and a value on a limit sits on the side `zone_of` gives it: 10 is green, 29 is red). Two units in one cell show the most important one; the table has all of them.
   - Names (at most 15) go beside the dot, else above or below; in a crowded corner of the chart some names may overlap or be left out. They are always in the table.
   - The text legend, the `aria-label` with the zones and the critical units, and the table carry the same information as the chart.
   - Outlook desktop draws the dots as squares (no `border-radius`); every other client draws circles. Not checked in the real clients.

## Decisions taken where the spec was silent

- **Reference day** = the latest published, valid object up to the send date; the expected day (send date − 1) must itself be valid or the mail is not sent. A newer object that cannot be read falls back to the expected day, with a warning.
- **Thursday**: if the Monday mail was not sent (or only failed / was gated) its record is ignored and the baseline is the operating day before that Monday. **Update 2026-12-10:** the Monday record now keeps a snapshot of what that mail showed (status, score and axes per unit, the run and the limits), and Thursday's baseline is that snapshot, so "before" is exactly what the Monday mail showed even if the daily object is rewritten afterwards. If the object still exists and differs, a warning logs how many units changed and the Thursday record keeps `baseline_source` and `baseline_drift`. A Monday record without a usable snapshot (an older one, or taken with other limits) falls back to reading that day's object again.
- **Both levels of "sin evidencia"**: the count includes rows with no evidence and rows whose score is `null`. A unit that has a score but no Promedio histórico is plotted nowhere and counted in a separate line ("n equipos sin promedio histórico no se grafican"), because it still has a level and is still in the table.
- **Evolución** legend adds one line ("Movimiento entre las dos jornadas") for the arrow, which Appendix A does not list.
- **Dashed lines in the chart** follow the spec (green square edges at 10, full-length at 29). The dashboard's scatter draws both limits full-length; left as is.
- **The mail is not recorded anywhere outside `logs/mailing`** and nothing notifies a failure (spec 7.3).

## Not done / to check on the first real send

- No real e-mail was sent. Previews were rendered from a copy of the published run and viewed at 390 and 700 px (no horizontal scroll).
- The chart in Gmail and Outlook (point 6) and the Monday timing (point 1) can only be checked with the real transport and the real publication schedule.
- Production configuration: `FLEET_HISTORY_CLIENTS = {"emin"}` is in code, so deploying turns both mails on for EMIN at the next Monday 08:00 / Thursday 18:00. Remove the key to hold them back.

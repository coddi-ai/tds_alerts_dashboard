# Technical requirement: mailing minor adjustments after the mail redesign

| | |
|---|---|
| **Purpose** | Close the leftovers of the mail redesign (weekly summary, per-alert mail, fleet mails): the tests are not yet in line with the new code |
| **Repository** | `coddi-ai/tds_alerts_dashboard`, branch `reviewByPancho` (uncommitted working copy) |
| **Date / version** | 2026-12-22 · v1.0 |
| **Scope** | Tests, translation catalogs and one documentation file. **No change to what any mail looks like or to who receives it**, except change 5, which follows the owner's O-2 decision |
| **Related** | `mailing_specs_pack/00_MASTER_SPEC.md`, `mailing_container_data_inventory.md` (Spec 3, change 2) |

---

## Context

The mail redesign rewrote the weekly summary (`src/mailing/alert_summary.py`, `templates/alert_summary.html`). It
added the per-alert mail (`src/mailing/per_alert_mail.py`, `templates/per_alert.html`) and restyled the fleet mails.

The redesign keeps every rule of the mailing specs:
- alerts are read from V1 only;
- a failed load stops the mail as "data unavailable";
- the temporary unit filter still applies;
- the per-alert mail only renders while the engine is in shadow mode;
- the mail code does not import dashboard code.

Three items still fail. With `ALERTS_V2_ENABLED=false`, the mail suites give 692 passed, 1 skipped and 3 failed.

## Required Changes

### 1. Re-sort the translation catalogs

**Problem.** The new `per_alert_mail.*` keys were inserted out of alphabetical order in `src/i18n/locales/es.json`
and `src/i18n/locales/en.json`. The first one out of place is `per_alert_mail.preview`, at about line 1892.

**Failing test:** `tests/test_i18n.py::test_catalog_files_are_flat_sorted_json`.

**Change.** Rewrite both files with the keys sorted. The test checks only that the catalog is flat, sorted and
all strings.

Keep everything else as the files are now:
- `indent=1`, `ensure_ascii=False`;
- the **current line endings**: today both files use CRLF (`\r\n`). Changing them would make the diff a whole-file
  rewrite.

Do not change, add or remove any key or value.

```python
import json
for lang in ("es", "en"):
    path = f"src/i18n/locales/{lang}.json"
    raw = open(path, "rb").read()
    eol = "\r\n" if b"\r\n" in raw else "\n"
    data = json.loads(raw.decode("utf-8"))
    with open(path, "w", encoding="utf-8", newline=eol) as f:
        json.dump(dict(sorted(data.items())), f, ensure_ascii=False, indent=1)
        f.write("\n")
```

### 2. Register `per_alert_mail.py` as a data reader in the unit-filter check

**Problem.** `per_alert_mail.oil_evidence` reads two files directly:
- the oil samples, through `src.data.loaders.load_oil_classified`;
- the analyte catalog, `data/oil/essays_elements.xlsx`, through `_data_path`.

The check that every data reader has a unit-filter decision flags the module.

**Failing test:** `tests/test_unit_filter_coverage.py::test_no_module_reads_data_files_without_a_decision_about_the_unit_filter`.

**Change.** Add `src/mailing/per_alert_mail.py` to `DIRECT_READERS` in `tests/test_unit_filter_coverage.py`, with
this reason:

> The per-alert engine already checks the alert's unit with `unit_visible_for_mail` (criterion 3) before the mail is
> rendered. The oil evidence is read for that same unit and compartment only, and the analyte catalog holds no unit
> data.

**Do not** add a second unit filter inside `oil_evidence`. If the team finds a path where the evidence could belong to
another unit, filtering it is a separate change and must be reported.

### 3. Update the empty-week assertion to the new copy

**Problem.** The empty weekly summary now says "Sin alertas esta semana" and "No hubo alertas en la semana del
DD-MM-AAAA al DD-MM-AAAA." One older test still expects the previous text, "Sin alertas registradas en el período."

**Failing test:** `tests/test_alert_partition_consumers.py::test_email_for_a_period_without_partitions_is_the_empty_email`.

**Change.** Replace the old assertion with the new copy, the same text `tests/test_alert_summary_email.py::test_empty_week_is_the_empty_form`
checks. For the test's period (2019-01-07 to 2019-01-13), that is "Sin alertas esta semana" and "No hubo alertas en
la semana del 07-01-2019 al 13-01-2019."

Keep the rest of the test, especially that a period without partitions gives the empty mail and not an error.

### 4. Add the per-alert oil evidence to the mailing container data inventory

**Problem.** `documentation/mailling/mailing_container_data_inventory.md` was written before the per-alert mail read
oil data.

**Change.** Add one row to the table:

| Mail | Reads | Code | Brought by the targeted pull? |
|---|---|---|---|
| Per-alert mail (Spec 4 engine, shadow) | Oil classified samples of the client and `oil/essays_elements.xlsx` | `per_alert_mail.oil_evidence` → `loaders.load_oil_classified`, `_data_path` | **No.** |

Also add these files to point 2 of "What this means for the cut-over", as data the targeted pull must fetch or the
mirror must keep.

### 5. The weekly summary keeps the old subject: decide and align

**Problem.** The rehearsal (`src/mailing/rehearsal.py`) built the weekly summaries on 2026-12-22 with the subject
`[CODDI] Monitoreo de Alertas 22/12/2026`, not the redesigned
`{cliente} · Resumen semanal de alertas · {inicio} al {fin}`.

`alert_summary.build_subject` produces the new subject. `service._build_report` then replaces it, because it treats
`periods.build_subject(send_date)` as the subject contract (`expected = subject or periods.build_subject(...)`; it
logs "builder subject differs from contract"). Scheduled sends, manual sends, the preview and the admin screen
(`get_mailing_context`) all show the old subject. Only a direct call to the builder, as in the local test sends,
shows the new one.

**Change.** This is the subject format O-2, so the owner decides first:
- **O-2 approved:** make `periods.build_subject` take the client and the period and return the new format, so the
  contract and the builder agree. Keep the erratum prefix. Update the tests that pin the old subject
  (`test_mailing.py`, `test_mailing_page.py` and others).
- **O-2 not approved:** make `alert_summary.build_subject` return `periods.build_subject(send_date)`, so the
  builder stops producing a subject that is always replaced. Update `test_alert_summary_email.py`.

Either way, the service must stop logging "builder subject differs from contract" on every weekly send.

## Functional Rules

1. No mail text, layout, schedule or recipient changes. The only subject change is change 5, once O-2 is decided. The changes touch only tests, catalog order and one
   documentation file.
2. Do not rewrite other tests to make them pass. A failure outside the three listed here is reported, not hidden.
3. Run tests with `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` and `ALERTS_V2_ENABLED=false`. The
   working copy has V2 on, and some legacy suites assume V1.
4. Do not use `git stash`. The working copy holds uncommitted work from several streams.

## Acceptance Criteria

- [ ] `tests/test_i18n.py` passes, and `git diff --word-diff` on both catalogs shows only moved lines: no key or value
      changed.
- [ ] `tests/test_unit_filter_coverage.py` passes, and the new `DIRECT_READERS` entry carries the reason above.
- [ ] `tests/test_alert_partition_consumers.py` passes with the new empty-week text.
- [ ] `mailing_container_data_inventory.md` lists the oil evidence reads.
- [ ] The weekly subject a real send uses is the one the builder makes, and it follows the owner's O-2 decision.
- [ ] This command shows 0 failed:

      ALERTS_V2_ENABLED=false .venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_alert_summary_email.py tests/test_per_alert_mail.py tests/test_fleet_history_mail.py tests/test_high_severity_alert.py tests/test_mailing.py tests/test_mailing_page.py tests/test_unit_filter_mailing.py tests/test_unit_filter_coverage.py tests/test_alert_partition_consumers.py tests/test_mailing_stores.py tests/test_mailing_frontend.py tests/test_i18n.py tests/test_per_alert*.py

## Out of scope: owner approval before deploy

The new layout (O-1) and subject format (O-2) change what clients receive, so the owner must approve them before
deploy (master spec, Functional Rules 1–2). That approval is a separate step from this requirement.

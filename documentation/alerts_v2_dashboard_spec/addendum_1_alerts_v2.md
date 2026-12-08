# Technical Requirement — Addendum 1: old or limited data is not a missing item

**Addendum 1** · 2026-12-04 · Monitoreo > Alertas

**Applies to:** `spec_2_alerts_v2_rewiring.md`, `missing_items_pipeline.md` and `spec_3_alerts_final_wiring.md`. Where they differ from this addendum, the addendum applies. Everything else stays the same, including the mockups. Spec 1 is not affected.

### Context

- At this stage we are testing whether the current data is **enough to build the new dashboard**, and **what information is missing**.
- Old or limited data is expected at this stage.
- Once the requirement owner confirms what else is needed from the pipeline, **updated data** will arrive for EMIN, CDA and Capstone.

### Required Changes

#### 1. Spec 2, change 9: what goes in the missing-items list

**Replaces** "add every new gap found".

- Add only information that is **missing or unclear**, for example a field, a link between datasets, a mapping or a rule.
- Do **not** add an item because data is old, not refreshed, short or has holes.
- The format of an item does not change.
- The screen behaviour does not change: a section without data stays visible and says why.

#### 2. Update `missing_items_pipeline.md`

- **Remove** M02, M03, M04 and M16 (data that is old or limited).
- **Remove** M10. It moves to the new section below.
- Do not renumber the other items.
- The blockers that remain are M01, M05, M06 and M07.
- In the definition of "Blocker", **remove** "or see older data".
- **Add** this section at the end:

> **Please include in the updated data** (not blockers)
>
> - Recent data for EMIN, CDA and Capstone.
> - At least 12 weeks of history before the alerts, to test "Tendencia".
> - Some oil alerts for CDA and EMIN, to test the oil screens.

#### 3. Spec 3: start condition and extra checks

- **Starts when** the updated data for EMIN, CDA and Capstone has arrived.
- Study point 3: also report the status of the three points in "Please include in the updated data".
- Study point 8: for each client, state whether the data is recent and complete enough to release.

### Functional Rules

- Old or limited data is not a dashboard defect and does not block spec 2.
- Recent and complete data is checked in spec 3, before release.
- Missing data is still never shown as Normal or as zero.

### Acceptance Criteria

- [ ] `missing_items_pipeline.md` no longer lists M02, M03, M04, M10 or M16.
- [ ] It ends with "Please include in the updated data" and its three points.
- [ ] No item added during spec 2 is only about data being old, short or with holes.
- [ ] The spec 3 study starts after the updated data arrives.
- [ ] The study states, per client, whether the data is recent and complete enough to release.

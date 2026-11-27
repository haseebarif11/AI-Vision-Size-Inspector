# Final Garment Acceptance Report

Date: 2026-11-27

## Scope and result

The existing application and operational SQLite database were preserved. The backend now requires an eligible approved standard to start or change a session standard, and every saved garment inspection must belong to an active session using that session's pinned standard. Saved garment evidence retains its chart ID and version snapshot.

## Files changed

- `core/inspection_sessions.py` — reloads persisted charts and checks effective date, active product/SKUs, and approved size entries in both `start_session()` and `change_standard()`.
- `core/garment_inspection.py` — requires an active session on every save, checks that the chart ID matches the session's selected standard, checks the declared entry is still eligible, and preserves request-ID idempotency.
- `ui/garment.py` — adds the **Create Garment Standard** form for SHIRT and TROUSER, with catalog product/SKU/size selection and explicit manufacturer supplied POM targets, tolerances, required status, protocol and approval checks. History now includes category and size, target and approved range, saved image and overlay when present, individual PDF export, and an explicit distinction between saved records and unsaved processing attempts.
- `scripts/build_release_zip.py` — includes this acceptance report in generated release archives.
- `tests/test_garment_upgrade.py` — adds direct backend eligibility and session-save regression tests, and connects the existing standalone garment save fixture to a session.
- `FINAL_GARMENT_ACCEPTANCE_REPORT.md` — this report and repeatable physical validation procedure.

No schema change was needed; existing additive migrations and stored chart snapshots remain in use. CSV and JSON chart imports continue through their existing validation and approval path.

## Before and after

| Area | Before | After |
| --- | --- | --- |
| Session start / change | A chart ID was sufficient at the backend boundary. | Persisted chart must be effective and have eligible approved entries linked to active catalog records. |
| Inspection save | A caller could omit a session or pass a chart different from the session's selected standard. | Save is rejected without an active session or when the selected chart differs from the pinned chart. |
| Sequential garment | UI cleared image and manual calibration transients on Add Next Garment. | That behavior is retained; session standard stays pinned until explicit Change Standard. Duplicate request IDs continue returning the original saved inspection. |
| Standard creation | Production charts required preparing and importing CSV/JSON. | Operators can enter catalog-backed standards in a form; administrator credentials and manufacturer approval reference/confirmation are still required. |
| History | Session history showed saved measurements and session exports. | Adds garment category/size and target values, shows stored image/overlay when available, and offers individual PDFs. Unsaved attempts are explicitly excluded from saved record counts. |

## Automated verification

- Baseline, before edits: **141 passed, 1 skipped** (`pytest -q`).
- Final full-suite result: **143 passed, 1 skipped** (`pytest -q`). This includes the backend eligibility and session-save regressions, all-page Streamlit AppTest navigation, existing shirt/trouser geometry coverage, and existing persistence/report checks.
- Failures/skips: **0 failed, 1 skipped** in the final full-suite run. One intermediate new-test failure exposed incomplete test arguments; the fixture was corrected and the final suite passed.
- Browser workflow: a real-browser smoke run was attempted against an isolated source copy and temporary data directory. Streamlit could not launch because the available virtual environment's interpreter launcher could no longer start its configured base Python. No browser workflow evidence is claimed. All navigation pages were exercised by the existing Streamlit AppTest suite in the last successful run.
- Model inference: no `GARMENT_MODEL_MANIFEST` is configured in the current process, and the repository contains only a placeholder manifest example. Optional local model inference is therefore **not available/configured**; contour-based guidance and operator-reviewed/manual measurement remain the fallback.
- Physical accuracy: **not established**. Synthetic geometry tests verify software behavior only and do not demonstrate real-garment measurement accuracy.

## Repeatable physical validation procedure

1. Select a verified physical reference (steel rule or calibration target) and independently measure its dimensions with a traceable tape/caliper. Place it in the garment measurement plane. Verify the camera is fixed, overhead, and square to the plane; record camera, lens, distance, resolution, lighting, and calibration profile/version.
2. Select at least three shirt sizes and three trouser sizes across at least two garment styles per category. Include relevant fabric/fit variations. Use manufacturer-approved POM definitions and a standard with explicit approved target/tolerance values. Do not derive chart targets from the vision measurements.
3. For each physical garment, have an independent operator measure every selected POM with the appropriate calibrated tape/rule using the chart's exact laid-flat protocol. Record category, style, SKU, size, garment ID, POM, reference value, instrument ID, operator, date, and method. Keep these reference values hidden from the vision operator during capture/review.
4. Capture each garment at least five times. Between captures, fully remove and re-place the garment; preserve the camera/calibration setup. Include a separate repeated capture set without repositioning if within-placement repeatability is also needed. Save each accepted inspection in a session and retain the source images, overlays, calibration evidence, and chart version.
5. Match each vision result to its independent reference by garment, POM, and capture. For each dimension compute signed error `vision_cm - reference_cm`, absolute error `abs(signed_error)`, and MAE `sum(abs(error))/number_of_valid_pairs`. Report count, mean signed error, MAE, median absolute error, maximum absolute error, and unavailable/rejected count per dimension and category. Do not silently omit unavailable measurements.
6. Assess repeatability per garment/POM using the range (maximum minus minimum) and standard deviation across its repeated captures. Report within-placement and remove/re-place results separately. Review failures by image, calibration profile, style, size, operator, and lighting before deciding acceptance limits.
7. Publish raw paired measurements and a signed validation summary with the instrument/reference checks, exclusions and reasons, chart versions, and acceptance criteria. Do not claim accuracy until the observed results meet the predeclared criteria on the intended operating conditions.

## Remaining risks

- A real browser workflow remains unverified because Streamlit could not launch in the local runtime during this pass.
- Accuracy depends on valid calibration on the garment plane, visible seams/landmarks, flat placement, and operator review. Current model weights are not configured.
- The creation form takes targets per selected size/SKU and repeats the selected POM definitions across those entries; operators must enter approved chart values accurately and keep size-specific targets distinct where required.

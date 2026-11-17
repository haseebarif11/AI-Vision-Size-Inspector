# Pre-Day 3 Correctness Corrections

## Review scope

Reviewed the current source, product/specification/inspection/report flows, the operational SQLite schema and record counts, bundled sample reports, and existing tests. The requested original `Sizing app.pdf` was not present in the workspace or its parent directories. `data/reports/INSP-DEMO-0001.pdf` and `INSP-DEMO-0002.pdf` are generated sample reports, not the original reference PDF, so this review does not claim to have inspected that source document.

## Changes

- `core/decision_engine.py`
  - Overall disposition is now defined by required dimensions: any required measured failure yields `FAIL`; unavailable required dimensions yield `INCOMPLETE` unless a required failure already establishes `FAIL`; otherwise all required dimensions passing yields `PASS`.
  - Optional measured failures remain visible in per-dimension results and failure reasons, but do not overturn a passing required set. Optional unavailable results are noted and do not make an inspection incomplete.
  - Compliance scoring uses required dimensions only and divides passes by the full required set, so unavailable requirements do not inflate the score.
  - Removed substring matching. Matching uses exact canonical identifiers and explicit legacy aliases, including existing garment names such as Chest width, Body length, Sleeve length, Shoulder width, Neck and Waist.
  - Added explicit physical-unit handling; comparisons with area identifiers and length identifiers are not mixed.
- `database/repositories.py`, `database/models.py`, `database/engine.py`
  - Specification input validates length versus area units. Area stores as ASCII-safe `cm2`; `SpecificationDimension.target_unit` exposes the correct physical unit.
  - Inspection measurement rows now retain their unit. An additive `ALTER TABLE` migration gives existing rows the historical default `cm` without dropping or rewriting any data.
  - A caller-supplied calibration reference must refer to an existing validated calibration record.
- `core/inspection_service.py`
  - Calibrated inspections without a database calibration ID now save a validated calibration evidence row and associate the inspection with it. The calibration method, ID, scale and validation timestamp are also recorded in quality notes.
  - Planar area is carried under the explicit `area_cm2` measurement identifier.
- `core/inspection_overlay.py`, `core/reporting.py`, `ui/pages.py`, `ui/studio.py`
  - Overlays, specification/inspection views, and PDF measurement tables display the unit associated with each result. Area renders as cm²; length-like dimensions render as cm.
- `tests/test_day2.py`
  - Added regression checks for optional failure policy, exact/alias matching and rejected fuzzy matches, area unit compatibility, additive legacy database migration, and persisted calibration evidence.

## Verification results

- Full pytest suite: **34 passed**.
- `python -m compileall -q app.py config core database ui tests`: **passed**.
- Streamlit `AppTest`: **passed** for all 7 navigation pages (Product Catalog, Product Standards, Measurement Studio, Inspection History, Analytics, Settings, Overview). This is a headless app test, not live-browser verification.
- Isolated end-to-end inspection: **passed** using a temporary SQLite database and a synthetic image. Confirmed computed planar area stored as `cm2`, decision evaluation, saved validated calibration association, original and annotated image files, PDF generation, and record readability after reopening the database.
- Legacy migration regression test: **passed**; a pre-migration measurement remained readable and retained its value while receiving the default `cm` unit.
- Operational database read-only inspection before and after: unchanged counts — 2 inspections, 8 inspection measurements, 5 specifications, 27 specification dimensions, 2 products, 5 variants, 1 customer, 2 camera sources, and 0 calibration records. The production database was not modified.
- `git diff --check`: passed (only existing Git line-ending notices were emitted).

## Policy and compatibility notes

- Optional failures are advisory to the overall disposition; required failures determine `FAIL`. Optional failures remain queryable in per-dimension results and the failure list.
- Existing dimensional columns retain their historical names (`*_cm`) for compatibility. Their numeric area values are interpreted as cm² when the associated unit is `cm2`; no numeric conversion was made to historical records.
- Existing inspections may have a null calibration foreign key because the operational database currently has no persisted calibration records. Their historical quality notes and measurements remain readable; calibration evidence cannot be reconstructed where it was never saved. New calibrated inspections store the validated profile and relationship.
- The app uses classical 2D image measurements and synthetic test images here. This work does not establish physical camera accuracy, garment-measurement accuracy on real production samples, or live-browser behavior.
- The original project PDF was unavailable, which limits comparison against requirements that may only be in that file.

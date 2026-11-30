# Controlled AI-image Demo Acceptance — PASS and FAIL

## Scope
This exercise verifies **software behavior**, not physical garment size. Both images are programmatically rendered **synthetic shirt silhouettes** with deliberately controlled torso geometry. They are not photographs of real shirts, and their centimeter results are **simulated**.

## Fixed test inputs (same for both images)
- Category: SHIRT; size: M; operator-defined quick-test standard
- Body length: **70 cm**, lower tolerance 1 cm, upper tolerance 1 cm
- Chest width: **52 cm**, lower tolerance 1 cm, upper tolerance 1 cm
- Simulation scale: **15.8 pixels/cm** — a deliberate assumption; never physical calibration
- Both images: **1680 × 1660 pixels**, same framing and scale
- The PASS/FAIL images differ in **torso width**, not in the standard or simulation scale.

## Actual tested results

| Input | Body length px | Chest width px | Body length simulated cm | Chest width simulated cm | Saved status |
|---|---:|---:|---:|---:|---|
| 01_SHIRT_M_EXPECT_PASS.png | 1109 | 828 | 70.19 | 52.41 | SIMULATED PASS |
| 02_SHIRT_M_EXPECT_FAIL.png | 1109 | 908 | 70.19 | 57.47 | SIMULATED FAIL |

The demo engine is an approximate silhouette estimator, **not** a certified high-shoulder-point or factory chest POM estimator. The above results come from the actual OpenCV engine at 15.8 px/cm, not hard-coded detection outputs.

## Source fixes
1. `core/demo_garment_measurement.py`: `simulated_qc` honors separate lower and upper tolerances, supports the legacy common tolerance key, and handles known FAIL even if another dimension is unavailable.
2. `ui/garment.py`: passes distinct lower and upper tolerances and displays the asymmetric accepted range.
3. `core/reporting.py`: simulation PDF limitations explicitly state that the image is **not physically calibrated**, rather than describing a calibrated planar surface.
4. `tests/test_demo_garment_measurement.py`: regression tests for asymmetric tolerances and a common-scale PASS/FAIL pair.

## Reproducible test steps in the app
1. Run Streamlit using your project environment. Select **AI Image Demo / Simulation** in the simple garment inspection workflow.
2. Create a single **Shirt M** quick-test standard: body length 70 ±1 cm; chest width 52 ±1 cm. Set positive demonstration chest offset when required by the standard form (e.g., 2.5 cm).
3. Set **Simulated pixels per centimetre = 15.8**. Do not change it between the two images.
4. Upload `tests/fixtures/controlled_demo/01_SHIRT_M_EXPECT_PASS.png`, then click **Automatically Inspect**. Confirm 1109 and 828 pixels and SIMULATED PASS. Save Inspection.
5. Choose **Add Next Garment**. Retain the same standard and 15.8 px/cm scale. Upload `02_SHIRT_M_EXPECT_FAIL.png`. Confirm 1109 and 908 pixels and SIMULATED FAIL. Save Inspection.
6. Open Inspection History and inspect both records. Download individual PDFs and session CSV; confirm the two measurements and simulation provenance match.

## Independent backend acceptance already executed
Run:

```bash
python scripts/run_controlled_demo_acceptance.py
python -m pytest -q tests/test_demo_garment_measurement.py tests/test_measurement.py tests/test_simple_garment_standards.py tests/test_station_calibration.py
```

The acceptance script generated an isolated SQLite database, saved two backend inspection rows in one session, verified the PDF reports against saved simulated centimetre values, checked the simulation wording, and compared CSV pixel/centimetre evidence to SQLite. The acceptance script passed. The selected acceptance suite yielded **56 passed**. The full project suite in the project test environment yielded **191 passed, 1 skipped**. The asymmetric-range browser display was not repeated after these changes; its calculation, UI inputs, and PDF/CSV backend outputs were covered by the automated checks. None of these results validates factory physical measurement accuracy.

## Generated files
- `tests/fixtures/controlled_demo/`: two input images
- `data/controlled_demo_acceptance/`: isolated SQLite DB, two PDF reports, an inspection CSV, and JSON diagnostics from the programmatic end-to-end test
- `scripts/run_controlled_demo_acceptance.py`: rerunnable test, recreates its *own* isolated database; does not touch operational SQLite history

**Important:** Do not use these simulated PASS/FAIL outcomes for commercial factory quality release.

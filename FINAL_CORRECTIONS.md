# Final Targeted Correctness Corrections

## Scope

This was a focused correction pass on the existing application. No application architecture, schema, product, specification, calibration, or inspection workflow was rebuilt.

## Changed files and fixes

- `core/decision_engine.py`
  - Reworded `COMPLIANCE_SCORE_DEFINITION` to match the implemented formula: passing required dimensions divided by all required dimensions. Required dimensions with unavailable measurements remain in the denominator and score zero; optional dimensions are excluded; a specification with no required dimensions scores zero.
  - Removed rounding from measured values, limits, and deviations used by the decision calculation. Inclusive limits are compared against the full input precision, so display formatting cannot turn a slightly out-of-tolerance value into a pass.
  - Corrected a below-limit explanation to report `lower_limit - actual`, while `signed_deviation_cm` remains `actual - target`.
  - Corrected an above-limit explanation to report `actual - upper_limit`, while `signed_deviation_cm` remains `actual - target`.
- `tests/test_day2.py`
  - Added regressions for a missing required dimension and the published score definition; asymmetric exact limits and values just outside both limits; below/above explanation amounts and signed deviations; and two values that both display as `10.30` but lie on opposite sides of the true decision boundary.
- `FINAL_CORRECTIONS.md`
  - Added this change and verification record.

## Executed verification

- Focused new regressions: **7 passed**.
- Full automated suite (`.venv\\Scripts\\python.exe -m pytest -q`): **50 passed** in 15.94 seconds. This suite includes the all-page Streamlit AppTest.
- Standalone all-page Streamlit AppTest: **1 passed** in 8.53 seconds; all 11 navigation pages rendered without exceptions.
- `python -m compileall -q app.py config core database ui tests`: **passed**.
- `git diff --check`: **passed**; Git emitted only its existing LF-to-CRLF working-copy notices.

### Verification rerun

- Full automated suite: **50 passed** in 13.43 seconds.
- Standalone all-page Streamlit AppTest: **1 passed** in 6.35 seconds.
- Scoped `compileall` and `git diff --check`: **passed**.
- Database SHA-256 remained `be17f7dd2e191dcb41d2c7410dd628240e10f6a58940ee81091cbae9b116ef0b`.
- AppTest again regenerated `INSP-DEMO-0002.pdf`; it was restored from `HEAD` and its Git blob hash matches the committed report.

## Data preservation

- Operational database SHA-256 before and after verification: `be17f7dd2e191dcb41d2c7410dd628240e10f6a58940ee81091cbae9b116ef0b`.
- Read-only database integrity check: `ok`. Counts remain 2 inspections, 8 inspection measurements, 5 specifications, 27 specification dimensions, 2 products, 5 variants, and 0 calibration-profile rows.
- No schema or data migration was run, and no historical calibration evidence was created.
- AppTest rendered the history page, which regenerates a selected sample PDF. `INSP-DEMO-0002.pdf` was restored byte-for-byte from the committed copy; both bundled sample report hashes now match their committed versions. No inspection image files were edited.

## Limitations

No live camera, Frigate, physical garment, or physical measurement accuracy test was performed. The test and AppTest results are software verification only.

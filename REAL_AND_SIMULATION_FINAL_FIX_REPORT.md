# Real and Simulation Measurement Fix Report

Date: 2026-11-28
Scope: AI Vision Size Inspector — Garment Upgrade (7)

## Findings

Both measurement modes use the same garment review, pixel-path, calibration conversion, and standard-comparison engine. The original incomplete result was caused by a reviewed-landmark handoff: a visible contour line was only a proposal. Body length and chest width remained unavailable until an operator confirmed or corrected their endpoints. Body length had no clear action for confirming a proposed line; operators had to enter it again manually. Chest width also requires a reviewed protocol offset reference. The decision engine correctly refused PASS while required measurements were unavailable.

The reported trouser test failure was a bad test fixture. It chose `hip_width`, which requires a positive offset, but provided none. The fixture now chooses a valid POM that does not require an offset. Production validation was not weakened.

## Changes

- `ui/garment.py`: added a clear operator confirmation action for proposed non-seam, non-offset endpoints; added pixel distance, active calibration source and px/cm, and reason/next-step details to review; clarified that size suggestion is informational and does not gate QC against the declared-size standard.
- `ui/garment.py`: kept the selected measurement mode across sequential images while keeping each simulated scale entry image-specific.
- `core/inspection_sessions.py`: reset image-specific review widget values without carrying landmark coordinates or confirmations into the next garment.
- `tests/test_garment_upgrade.py`: added Streamlit `AppTest` workflows for simulated PASS/FAIL/INCOMPLETE, table values, save/resume, real-mode PASS/FAIL/INCOMPLETE, and sequential image capture with the pinned standard and mode retained.
- `tests/test_ui_calibration_safety.py`: added upload-to-upload calibration isolation coverage.
- `tests/test_runtime_dependencies.py`: verifies every direct distribution in `requirements.txt` is installed in the test environment.

## Test environment and results

An isolated Python 3.13.17 test environment was created under the ignored `.codex-test-venv` directory. All 11 direct `requirements.txt` distributions installed, including Streamlit 1.45.1, `streamlit-image-coordinates` 0.3.1, and ArUco-capable `opencv-contrib-python-headless` 4.12.0.88. `pip check` reported no broken requirements; the requirements smoke test passed.

Full suite command: `.codex-test-venv\\Scripts\\python.exe -m pytest -q -rs`

Result: **173 passed, 1 skipped, 0 failed**.

The one skip is the optional ONNX model integration test because `onnxruntime` is not in `requirements.txt` and is not installed. With OpenCV contrib installed, the synthetic ArUco marker UI tests ran rather than being skipped.

Additional checks: `python -m compileall -q core ui tests app.py` passed in the isolated environment; `git diff --check` passed.

## Workflow evidence

- **Simulation UI:** Shirt M standard, 20 px/cm, 1,400 px body length → 70 cm, and 1,040 px chest width → 52 cm. The Streamlit table shows pixel and centimetre values. The UI reports SIMULATED PASS. A 1,500 px body length reports 75 cm and SIMULATED FAIL. Missing body-length points report unavailable and SIMULATED INCOMPLETE.
- **Persistence:** the Streamlit Review and Save flow stored the simulated result. A fresh AppTest session resumed the inspection session; saved history showed SIMULATED PASS. Reloaded SQLite evidence retained mode, pixel distances, and converted values; CSV export retained the simulated label.
- **Real-mode software path:** a known-length reference fixture establishes 20 px/cm. Reviewed 1,400 px / 1,040 px paths convert to 70 cm / 52 cm and pass; the 1,500 px body path converts to 75 cm and fails. A zero-length reference is rejected and produces TEST INCOMPLETE with no fabricated centimetre values under the operator-defined test standard.
- **Calibration and geometry:** the UI test enters a known reference length, requires operator confirmation, and computes the scale. Synthetic ArUco detection and geometrically known perspective-rectification tests pass. A separate two-upload UI test verifies that calibration and manual points from the first image do not carry to the second.
- **Sequential state:** Streamlit AppTest exercises the reset path over additional captures; the selected standard and measurement mode persist while reviewed landmarks reset. Existing session tests also cover a one-garment session and 100 saved inspections.
- **Reports and records:** the existing suite and the new persistence check verify measurement provenance and simulation labels in SQLite and CSV; PDF generation and labeling are covered by existing garment-report tests.

The UI acceptance tests use deterministic synthetic masks and reference coordinates to verify software behavior. They do not establish model accuracy on arbitrary images. No independently measured physical garment or physical calibration target was supplied, so physical garment accuracy and production PASS/FAIL remain **unverified**. ArUco and perspective checks validate software geometry against synthetic fixtures, not real camera accuracy. No separate interactive browser session was run; Streamlit UI coverage used `AppTest`.

No operational SQLite database was deleted or reset. Tests used isolated temporary databases.

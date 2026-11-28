# AI Vision Size Inspector — Upgrade 8 Final Environment and Browser Verification

Date: 2026-11-28
Status: **PARTIALLY VERIFIED — live browser measurement workflows remain outstanding**

## Environment and tests

The complete suite was run in the already established isolated environment (reused because the additional clean-venv install stalled downloading the OpenCV wheel):

- Python executable: `.codex-test-venv\Scripts\python.exe`
- Python 3.13.17; `cv2` 4.12.0 with ArUco; Streamlit 1.45.1; SQLAlchemy 2.0.58; NumPy 2.2.6; pytest 8.4.2; Pillow 11.3.0; Plotly 5.24.1; ReportLab 4.5.1; Requests 2.34.2; python-dotenv 1.2.4; streamlit-image-coordinates 0.3.1.
- Imports for the above packages succeeded. `pip check` reported no broken requirements; all 11 direct packages in `requirements.txt` are installed.
- Full regression command: `.codex-test-venv\Scripts\python.exe -m pytest -q -rs`
- Result: **173 passed, 1 skipped, 0 failed**. The only skip is `test_real_onnx_runtime_executes_local_synthetic_graphs`: `onnxruntime` is not installed and is not a declared direct requirement.
- Focused command covering quick standards, simulation, real-mode review, sequential reset state and calibration isolation: **10 passed**. The quick-standard test's Shirt and TROUSER cases: **2 passed**.

## Root cause and code state

The Upgrade 8 checkout's `test_quick_test_standards_are_one_size_and_never_copy_targets` no longer constructs TROUSER `hip_width` without metadata: its TROUSER case selects `flat_waist_width`, whose protocol has no offset requirement. The helper for the second POM also explicitly filters out offset-required POMs. Both parametrized cases pass. Backend checks still require a positive explicit offset for offset POMs; the related protocol test continues to reject zero and accept a positive chest offset. **No measurement algorithm or backend validation was changed during this verification.**

## Streamlit startup and browser evidence

- Entry point: `app.py`.
- Server command used the working interpreter with `GARMENT_DATABASE_URL` pointed at `data/upgrade8_acceptance.sqlite3`, a test-only database; Streamlit bound `127.0.0.1:8768`.
- Startup log: “You can now view your Streamlit app in your browser. URL: http://127.0.0.1:8768”. No stderr startup exception was recorded. The Python server process stayed alive during verification.
- Health check: `GET http://127.0.0.1:8768/_stcore/health` returned **200 `ok`**.
- The browser opened `http://127.0.0.1:8768/` and displayed the Measurement Studio. Through the live page, a Shirt M quick-test standard was created: Body Length 70 cm, Chest Width 52 cm, tolerance ±1 cm, positive 2.5 cm chest offset. The application created chart **ID 1** (`QT-D4C62CA6864C`) and active session **ID 1** (`SES-CFFAF3C9B5654B5C88B47F7C78285C8E`) in the isolated database.
- The browser upload chooser did not complete loading a local fixture from the Windows workspace; the page remained on Capture without an image. Consequently the live session has **zero inspections**, zero measurement rows and zero garment evidence rows. No inspection IDs exist. The browser run did not reach a saved measurement, history result, PDF, CSV, PASS, FAIL or INCOMPLETE result. The server URL was accessible; local fixture selection was the workflow blocker.
- No screenshot artifact was saved. The visible browser and app controls were inspected, but that is not evidence of the measurement workflow.

## Deterministic fixtures and automated UI evidence

Local, synthetic fixtures are preserved at `tests/fixtures/upgrade8_shirt_pass.png` and `tests/fixtures/upgrade8_shirt_fail.png`; browser upload was not completed. Their design geometry is respectively 1,400 px and 1,500 px body path and 1,040 px chest path. At the fixed 20 px/cm simulation factor these correspond to 70/52 cm (within the entered targets) and 75/52 cm (body outside tolerance); the factor is not adjusted to force a result.

Passing Streamlit `AppTest` cases exercise the real Streamlit script, controls and persistence with deterministic synthetic masks/coordinates:

- Simulation: 20 px/cm; body 1,400 px → 70 cm and chest 1,040 px → 52 cm → SIMULATED PASS. Body 1,500 px → 75 cm → SIMULATED FAIL. Missing required body points → SIMULATED INCOMPLETE. Pixel and centimetre columns, proposed body endpoint confirmation, chest manual points with a positive offset reference, save/reopen and SQLite evidence are asserted.
- The quick-test chart contains only the explicitly selected Size M entry. Its AppTest still reaches PASS/FAIL based on that selected standard, demonstrating size suggestion is not a gate. The UI describes the suggestion as informational only.
- Real-mode software test: the test profile is constructed from a synthetic 200 px reference and declared 10 cm, yielding exactly 20 px/cm. Reviewed paths convert to 70/52 cm PASS; 75/52 cm FAIL; zero reference length yields INCOMPLETE with no invented centimetres. This is a synthetic scale check, not physical calibration.
- In Real Measurement mode against an operator-defined quick-test standard, current status wording is `TEST PASS` / `TEST FAIL` / `TEST INCOMPLETE`; simulation adds the `SIMULATED` prefix. This live wording was not observed in the browser. If the required product wording is specifically `REAL TEST PASS` / `REAL TEST FAIL`, that wording still needs a product decision/change and browser verification.
- Sequential state: Streamlit `AppTest` verifies Add Next's reset/render path preserves the selected standard/mode and clears reviewed landmarks. Separate upload-isolation AppTests assert that prior image calibration/manual points do not carry forward.
- Existing suite covers real UI manual known-length confirmation, synthetic ArUco detection, geometrically known perspective correction, SQLite persistence and PDF/CSV generation. These automated tests do not provide browser evidence for sequential report downloads.

## Reproducible remaining manual browser workflow

The following steps are needed to complete end-to-end verification in a browser that can select files from the Windows workspace:

1. Start `app.py` with `.codex-test-venv\Scripts\python.exe` and a fresh isolated `GARMENT_DATABASE_URL`; confirm `/_stcore/health` returns 200. Do not use or reset the operational database.
2. In the garment tab, create the Shirt M quick-test standard (body 70 cm, chest 52 cm, ±1 cm, chest offset 2.5 cm). Upload `tests/fixtures/upgrade8_shirt_pass.png`, choose SIMULATION and enter 20 px/cm. Confirm or manually mark the body endpoints. For chest, mark the lower-armhole reference and endpoints at the positive 2.5 cm offset (50 px at this scale). Verify displayed pixel and cm values and SIMULATED PASS; save.
3. Click Add Next Garment. Upload `tests/fixtures/upgrade8_shirt_fail.png`; confirm Size M persists and points and scale evidence reset. Re-enter 20 px/cm, review both endpoints and save the 75 cm body / 52 cm chest SIMULATED FAIL. On a separate capture mark one required POM unavailable and verify SIMULATED INCOMPLETE. Do not change scale to obtain a desired result.
4. Reopen session history. Record both inspection IDs, verify their SQLite measurement/evidence rows, download/open the PDFs and session CSV, and reconcile their values with history.
5. For the real-mode software path, calibrate to a deterministic 200 px / 10 cm reference (20 px/cm) and confirm both POMs. Verify the currently displayed `TEST PASS`, `TEST FAIL`, and `TEST INCOMPLETE` results, including the 1,500 px fixture and missing/invalid scale. Verify no simulated scale carries over. Label this a synthetic software test. Physical accuracy remains unverified until independently measured garments and a physical reference are used.

## Signoff

**PARTIALLY VERIFIED.** The environment, full regression suite, isolated test database, live server startup/health, live browser reachability, quick-standard creation and the automated Streamlit `AppTest` workflows passed. The end-to-end browser image selection, manual endpoint interactions, saved browser inspections, sequential two-shirt session, browser history, PDF/CSV download reconciliation, and physical calibration were not completed. The operator must complete steps above before calling the project fully end-to-end verified. No industrial or physical accuracy claim is made.

---

# Upgrade 7 historical report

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

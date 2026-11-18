# Final verified acceptance report

**Date:** 2026-11-18  
**Verdict: SOFTWARE ACCEPTED / PHYSICAL ACCURACY UNVERIFIED**

The requested calibration eligibility correction and regression audit are implemented. The full software suite, scoped compilation, Streamlit AppTest navigation sweep, isolated migration test, and PDF provenance regression all passed. This verdict covers software behavior only; no real camera pose or physical measurement accuracy was established.

## Runtime and execution evidence

- Interpreter: project `.venv`, CPython 3.12.14, based on `C:\\Program Files\\WindowsApps\\OpenAI.CodexPrimaryRuntime.v26-1116-1220-0_26.1116.1220.0_x64__3k8sg7r9htsxt\\dependencies\\python\\python.exe`.
- `python -m pip install -r requirements.txt` completed in the project `.venv`. Verified versions: NumPy 2.2.6, OpenCV headless 4.12.0.88, Pillow 11.3.0, Streamlit 1.45.1, streamlit-image-coordinates 0.3.1, pytest 8.4.2, SQLAlchemy 2.0.58, Plotly 5.24.1, ReportLab 4.5.1, requests 2.34.2.
- `.venv\\Scripts\\python.exe -m pytest -q` — **67 passed, 0 failed, 0 skipped**.
- `.venv\\Scripts\\python.exe -m compileall app.py config core database ui tests` — **passed**.
- `.venv\\Scripts\\python.exe -m pytest tests/test_day2.py::test_all_streamlit_navigation_pages_render_without_exceptions -q` — **1 passed**. AppTest rendered all 12 navigation pages without exceptions against a temporary SQLite database.
- `.venv\\Scripts\\python.exe -m pytest tests/test_station_calibration.py::test_legacy_profile_migration_preserves_inspection_and_defaults_unverified -q` — **1 passed** against a temporary legacy SQLite database.
- `.venv\\Scripts\\python.exe -m pytest tests/test_station_calibration.py::test_inspection_retains_station_and_calibration_version -q` — **1 passed**; PDF text was inspected and station/profile ID/version, source, and physical reference status matched the saved inspection/profile.
- `git diff --check` — **passed** (line-ending normalization notices only).

## Eligibility states and behavior

The implementation distinguishes these states:

| State | Meaning | Operational effect |
|---|---|---|
| `validation_status` | Software geometric validation of the saved transform | Must be `VALID`; it does not establish physical accuracy. |
| `physical_verification_status` | Independent known-reference result | Must be `PASS`; acknowledgment remains `NOT_PHYSICALLY_VERIFIED`. |
| `active` | Current administrative profile lifecycle/version flag | May be true during setup while the profile is still ineligible. A failed check deactivates it. |
| Inspection eligibility | Derived gate for fixed-station dimensional use | Requires valid geometry, active profile, physical status `PASS`, profile status `VERIFIED`, matching active station camera/source, and matching frame resolution/source type. |

`save_calibration(..., "VALID")` records software-valid geometry as `UNVERIFIED` and `NOT_PHYSICALLY_VERIFIED`. `active_calibration()` only returns physically passed, verified profiles and also checks station-camera and source identity. `InspectionRepository.create()` independently rejects an unverified, failed, inactive, or wrong-station profile. A successful measured-reference check computes the maximum absolute width/height error and applies the configured threshold before marking the profile `VERIFIED` and eligible. A failed check preserves its event, marks the profile invalid, and deactivates it. An operator acknowledgment cannot grant eligibility.

Station Setup and Measurement Studio now explain geometric validity, administrative activity, physical verification, eligibility, and the block reason. Setup can still save unverified geometry and synthetic software calibration tests remain possible without labeling physical accuracy as verified. Compatible use still requires the configured fixed source and full frame geometry; matching resolution alone cannot prove the camera/table pose stayed fixed.

## Regression and acceptance results

- Regression tests prove a `VALID` but physically unverified profile is not returned by `active_calibration()` and cannot be attached to an operational inspection.
- A reference-based PASS with error within threshold enables profile reuse and inspection association; a measured reference exceeding threshold is recorded as FAIL and deactivates the profile.
- Operator acknowledgment leaves the profile physically unverified and ineligible.
- Camera reassignment, source ID changes, frame resolution changes, incompatible source types, uploads, video frames, crops, and rotation do not inherit station calibration.
- Station switching, manual override, explicit clear, reload, versioning, persistence after session restart, and inspection/PDF linkage are covered by the passing regression suite.
- Existing isolated workflow tests exercise image-derived PASS, FAIL recording, and INCOMPLETE outcomes; tests use temporary databases/artifact paths. The station-specific repository test rejects unverified linkage and saves an eligible station-linked inspection.
- The PDF regression compares its rendered text with the related saved rows: station code, calibration profile database ID, version, source identifier, and physical reference status.
- A temporary legacy-schema migration test confirmed an existing inspection row and profile row remain unchanged/readable. Missing verification columns receive `NOT_PHYSICALLY_VERIFIED` and `UNVERIFIED`; such a legacy profile is not operationally eligible.

## Data preservation

Tests used temporary SQLite databases. The operational database was not migrated or reset. Its SHA-256 before and after testing is unchanged: `BE17F7DD2E191DCB41D2C7410DD628240E10F6A58940EE81091CBAE9B116EF0B`.

## Remaining limitations

- **Physical accuracy remains unverified.** No trusted physical reference, garment, plate, or production measurement was supplied. The software test references are synthetic test inputs and are not real-world accuracy evidence.
- Real camera movement, tilt, lens/focus/zoom changes, and table movement require on-site reference rechecks; resolution matching cannot detect them.
- No live webcam/camera hardware, browser camera, Frigate service, RTSP stream, or production environment was available for verification.
- AppTest is a headless UI test, not a browser screenshot or live-server/camera test.

The factory workflow can reuse a fixed profile after an administrator performs an independent physical-reference PASS; a ruler is not required for each routine inspection. Recheck after any change to the camera, lens, table, framing, crop, zoom, or pose. Do not interpret this software acceptance as a claim of real-world dimensional accuracy.

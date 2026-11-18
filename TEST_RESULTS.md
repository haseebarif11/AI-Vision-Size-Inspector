# Final regression test results — 2026-11-18

## Environment

- Project interpreter: `.venv\\Scripts\\python.exe`, CPython 3.12.14.
- Runtime base executable: `C:\\Program Files\\WindowsApps\\OpenAI.CodexPrimaryRuntime.v26-1116-1220-0_26.1116.1220.0_x64__3k8sg7r9htsxt\\dependencies\\python\\python.exe`.
- Installed test/runtime packages: NumPy 2.2.6; OpenCV headless 4.12.0.88; Pillow 11.3.0; Streamlit 1.45.1; streamlit-image-coordinates 0.3.1; pytest 8.4.2; SQLAlchemy 2.0.58; Plotly 5.24.1; ReportLab 4.5.1; requests 2.34.2.
- `pip install -r requirements.txt` completed in the project environment. The installed modules imported successfully and pytest/Streamlit were executed from that same interpreter.

## Commands and results

| Command | Result |
|---|---|
| `.venv\\Scripts\\python.exe -m pytest -q` | **67 passed, 0 failed, 0 skipped**. |
| `.venv\\Scripts\\python.exe -m compileall app.py config core database ui tests` | **Passed**, exit 0. |
| `.venv\\Scripts\\python.exe -m pytest tests/test_day2.py::test_all_streamlit_navigation_pages_render_without_exceptions -q` | **1 passed**; all 12 navigation pages rendered in Streamlit AppTest. |
| `.venv\\Scripts\\python.exe -m pytest tests/test_station_calibration.py::test_legacy_profile_migration_preserves_inspection_and_defaults_unverified -q` | **1 passed**; migration used an isolated temporary SQLite database. |
| `.venv\\Scripts\\python.exe -m pytest tests/test_station_calibration.py::test_inspection_retains_station_and_calibration_version -q` | **1 passed**; generated PDF text matched persisted station/profile ID, version, source, and physical-reference status. |
| `git diff --check` | **Passed**; line-ending notices only. |

## Final share ZIP validation — 2026-11-18

`AI Vision Size Inspector - Complete Project.zip` was generated with 65 files and checked to exclude databases, generated reports, runtime output, calibration data, secrets, virtual environments, and caches. A fresh extraction was validated using the project virtual environment:

| Command | Result |
|---|---|
| `.venv\\Scripts\\python.exe -m pytest -q` (run from extracted project) | **67 passed in 58.41s**. |
| `.venv\\Scripts\\python.exe -m compileall app.py config core database ui tests` (run from extracted project) | **Passed**, exit 0. |
| `.venv\\Scripts\\python.exe -m pip check` | **No broken requirements found.** |

## Calibration eligibility regression evidence

- A profile saved with `validation_status=VALID` starts physically `NOT_PHYSICALLY_VERIFIED`; it can remain the active setup version but `active_calibration()` returns `None`.
- `InspectionRepository.create()` rejects association to an unverified station profile.
- An operator PASS acknowledgment remains unverified and does not enable reuse.
- A known-reference PASS with maximum absolute error within threshold sets physical status `PASS`, profile status `VERIFIED`, and enables profile reuse.
- An out-of-threshold reference check records FAIL, marks the profile invalid/inactive, and disables reuse.
- Changing the station source identifier or assigned camera blocks an otherwise verified profile. Other coverage rejects mismatched frame sizes, uploads, video frames, rotated/cropped dimensions, and source types outside the fixed-camera allowlist.
- Profile switching, manual override, explicit clear, reload, version history, session restart, and saved inspection provenance passed in the full suite.
- Existing image-derived PASS, FAIL, and INCOMPLETE inspection cases ran as part of the passing suite with temporary databases and artifact directories.

## Data safety and limits

Test databases are created under pytest temporary directories; AppTest replaces the app engine with a temporary SQLite database. A historical test run recorded operational SQLite SHA-256 `BE17F7DD2E191DCB41D2C7410DD628240E10F6A58940EE81091CBAE9B116EF0B`. The operational database remains local and is excluded from Git and the share archive; this packaging cleanup does not replace or delete the local file. That historical hash is not asserted as the current hash.

No live camera, camera-movement trial, browser camera, Frigate service, RTSP source, or physical known-size object was available. Physical accuracy is **NOT VERIFIED**; synthetic tests do not establish real-world accuracy. Streamlit AppTest verifies headless page rendering and interactions only.

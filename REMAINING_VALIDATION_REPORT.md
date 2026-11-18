# Final real-hardware and browser validation report

**Project:** AI Vision Size Inspector
**Date:** 2026-11-18
**Verdict: PARTIALLY VERIFIED**

Software regression checks passed and the isolated Streamlit server returned a healthy HTTP response. Browser-driven workflow, real camera/phone input, Frigate service, and physical measurement accuracy could not be verified with the currently accessible tools and devices. No real-world accuracy claim is made.

## Share package verification (2026-11-18)

The generated `AI Vision Size Inspector - Complete Project.zip` contains 65 project files. Its manifest was checked for local databases, generated reports, runtime output, calibration profiles, secrets, virtual environments, and caches; none were included. The ZIP was extracted to a temporary directory and validated with the project virtual environment: `python -m pytest -q` → **67 passed in 58.41s**; `python -m compileall app.py config core database ui tests` completed; `python -m pip check` → **No broken requirements found.** The extraction was used only for validation and is not part of the share archive.

## Environment and commands

| Test / check | Evidence and command | Result | Hardware or permission needed |
|---|---|---|---|
| Python and dependencies | `.venv\\Scripts\\python.exe --version`; imports reported CPython 3.12.14, OpenCV 4.12.0, Streamlit 1.45.1, pytest 8.4.2, SQLAlchemy 2.0.58, NumPy 2.2.6. | **PASS** | None. |
| Full regression suite | `.venv\\Scripts\\python.exe -m pytest -q` → `67 passed in 15.17s`. Test fixtures use temporary SQLite databases; AppTest replaces its app engine with a temporary database. | **PASS** | None. |
| Python compilation | `.venv\\Scripts\\python.exe -m compileall app.py config core database ui tests` → completed. | **PASS** | None. |
| Dependency consistency | `.venv\\Scripts\\python.exe -m pip check` → `No broken requirements found.` | **PASS** | None. |
| Streamlit server startup / health | Started `.venv\\Scripts\\python.exe -m streamlit run <temporary-copy>\\app.py --server.address 127.0.0.1 --server.port 8765 --server.headless true`. `GET http://127.0.0.1:8765/_stcore/health` returned HTTP 200, body `ok`. Server output announced `http://127.0.0.1:8765`; `netstat -ano` showed `127.0.0.1:8765 LISTENING`. | **PASS** | None. Isolated temporary project copy; operational DB was not used. |
| AppTest page navigation | Included in the full pytest suite via `test_all_streamlit_navigation_pages_render_without_exceptions`; all 12 navigation pages rendered without exceptions on a temporary database. | **PASS** | None; headless test only. |
| Browser automation / screenshots | CUA inventory reported no browser automation provider (`browsers: []`). Attempting to target existing Edge stopped before UI actions because the tool could not determine the current browser URL safely. No app navigation, workflow form submission, download, or screenshot was performed. | **NOT VERIFIED** | A safely targetable browser session or an available browser automation provider. |
| Laptop webcam | OpenCV DirectShow probes for device indexes 0–4 all returned `isOpened() == False`; Windows camera device enumeration returned no usable camera entries. No frames were captured or decoded. | **NOT VERIFIED** | Connected/available webcam and OS camera permission for the execution environment. |
| Phone photo/video | Project image assets found were named `synthetic_*.png`. No JPEG/HEIC phone image or phone video stream was available in the project. No EXIF/orientation or phone upload test was claimed. | **NOT VERIFIED** | A real phone image/video sample or an accessible phone stream. |
| Docker / Frigate | `docker`, `ffmpeg`, and Frigate executables were not found. `.env` is absent, `FRIGATE_URL` is blank in `.env.example`, and only `frigate/config/config.yml.example` exists. No listeners were found on ports 5000, 8971, 8554, or 8555. No remote endpoint was configured, so no credentials or private feed were probed. | **NOT VERIFIED** | Running Frigate instance, configured endpoint, authorized credentials, and an available camera/restream source. |
| Physical garment accuracy | No independently measured garment/reference object or physical station trial was available. No actual-vs-predicted values, MAE, relative error, or repeated-capture variation can be reported. Synthetic values are not physical ground truth. | **NOT VERIFIED** | Trusted reference dimensions and repeated captures at a physically verified station. |

## Calibration eligibility checks

The complete pytest suite passed, including these isolated regression tests in `tests/test_station_calibration.py`:

- `test_station_calibration_persists_and_reloads_after_new_session`: a geometrically `VALID` but physically unverified profile is blocked; a reference-based PASS makes it eligible.
- `test_operator_acknowledgment_cannot_activate_unverified_profile` and `test_operator_acknowledgment_does_not_claim_physical_accuracy`: acknowledgment alone leaves physical status unverified and reuse blocked.
- `test_physical_reference_pass_activates_unverified_profile`: within-threshold reference check enables reuse.
- `test_failed_station_verification_deactivates_profile` and `test_physical_reference_verification_calculates_error_and_deactivates_on_failure`: out-of-threshold check records failure and disables reuse.
- `test_camera_or_source_change_blocks_previously_verified_profile`: source or assigned-camera mismatch blocks a previously verified profile.
- `test_resolution_mismatch_and_corrupted_homography_are_rejected` and `test_station_source_resolution_crop_rotation_and_upload_compatibility`: incompatible geometry/source cases are refused.
- `test_inspection_retains_station_and_calibration_version`: an unverified profile cannot be attached; after reference PASS, saved inspection provenance and generated PDF text agree on station, profile ID/version, source, and physical-reference status.

These are software/database tests with synthetic calibration inputs, not real camera or physical accuracy evidence.

## Workflow verification limits

The full suite and AppTest establish headless page rendering and software service behavior. `test_product_variant_and_approved_standard_can_be_created_in_ui` exercised product/variant creation and standard approval in AppTest. They do **not** establish the requested live browser sequence for image upload, segmentation, measurement, PASS/FAIL/INCOMPLETE saves, record reopening, and PDF/CSV download. No browser screenshots are available. Existing end-to-end software tests exercise synthetic image-derived measurements and temporary artifacts, but are not a substitute for hands-on browser interaction or physical input.

The server was launched from a temporary project copy with isolated `data/` folders. Since the browser could not connect, the app script did not initialize/use a temporary SQLite database for a live UI workflow. The automated tests used isolated temporary databases. The operational database remains on this workstation and is excluded from version control and the share archive; this packaging cleanup does not alter or replace its contents. A historical test run recorded SHA-256 `BE17F7DD2E191DCB41D2C7410DD628240E10F6A58940EE81091CBAE9B116EF0B`; this is not asserted as the current database hash.

## Exact remaining manual actions

1. The temporary server is no longer running. Start a fresh isolated copy with its own temporary `data/` folders and database, then open `http://127.0.0.1:8765` in a browser session that can be safely targeted. Capture screenshots and perform the requested product, standard, upload, measurement, inspection-history, PDF, and CSV workflow against that temporary copy/database.
2. Provide/enable an actual laptop webcam for this execution environment and grant the application camera permission; capture and decode frames, record resolution/timestamps, run segmentation/calibration checks, and verify resource release.
3. Provide a real phone image or stream to test EXIF orientation, resolution handling, and upload. Do not treat the project's synthetic sample PNGs as phone evidence.
4. If Frigate validation is required, configure an authorized `FRIGATE_URL` and credentials through the local environment, then test connection, camera discovery, snapshot, restream, and authentication/disconnected responses against the actual service.
5. Supply independently measured physical garment/reference dimensions and repeated captures at a physically verified fixed station. Record predicted and actual measurements, MAE, absolute and relative error, and repeat variation; repeat after camera/table geometry changes.

Until those environment-dependent actions are completed, the project is **PARTIALLY VERIFIED**. Physical accuracy remains **NOT VERIFIED**.

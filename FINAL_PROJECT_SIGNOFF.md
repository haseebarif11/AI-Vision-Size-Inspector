# Final Project Signoff — AI Vision Size Inspector (Garment Upgrade 8)

Date: 2026-11-28

## Current verification status: PARTIALLY VERIFIED

The application starts and serves its Streamlit interface in a browser, and the Shirt M operator-defined quick-test standard was created in an isolated test database. The full regression suite and the focused Streamlit `AppTest` workflows pass. The browser could not complete selecting a local image through its remote file chooser, so no image inspection was saved in the live session. Browser PASS/FAIL/INCOMPLETE, sequential two-shirt, live SQLite inspection history, and live PDF/CSV download workflows remain unverified. Do not treat this as full end-to-end signoff.

## Environment and regression results

- Interpreter: Python 3.13.17 at `.codex-test-venv\Scripts\python.exe`.
- Verified imports: `cv2` 4.12.0 (ArUco available), Streamlit 1.45.1, SQLAlchemy 2.0.58, NumPy 2.2.6, pytest 8.4.2, Pillow 11.3.0, Plotly 5.24.1, ReportLab 4.5.1, Requests 2.34.2, python-dotenv 1.2.4, and streamlit-image-coordinates 0.3.1.
- `pip check`: no broken requirements. All 11 direct distributions from `requirements.txt` are installed in this working environment.
- Full suite: **173 passed, 1 skipped, 0 failed**. The skip is the optional ONNX runtime test (`onnxruntime` is not installed and is not a declared requirement).
- Focused quick-standard, simulation AppTest, real-mode AppTest, sequential-state AppTest, and image calibration-isolation tests: **10 passed**.
- The current TROUSER parametrization selects `flat_waist_width`, an eligible POM without an offset. Shirt and trouser parameter cases pass (**2 passed**). No protocol validation was changed.

The separate clean environment attempt did not finish downloading OpenCV, so acceptance work reused the already isolated working environment above; it did not use the incomplete environment.

## Streamlit and browser evidence

- Entry point: `app.py`. Streamlit 1.45.1 started on `http://127.0.0.1:8768/` with `data/upgrade8_acceptance.sqlite3`, a separate test database.
- Startup log printed the URL and no startup exception. `GET /_stcore/health` returned **200 `ok`**. The server process remained alive during the checks.
- The browser loaded the live application at that URL. Through the page, a Shirt M quick-test standard was created with Body Length 70 cm, Chest Width 52 cm, common tolerance ±1 cm, and a positive 2.5 cm chest protocol offset.
- The test database contains chart **1** (`QT-D4C62CA6864C`) and active session **1** (`SES-CFFAF3C9B5654B5C88B47F7C78285C8E`). It contains **0 inspections** and **0 measurement rows** because the local image upload did not complete. There are no saved inspection IDs, live history rows, or live report files to claim.
- The browser file chooser did not complete loading the local deterministic fixture from the Windows workspace. The page remained on Capture with no uploaded file. The browser was reachable; the upload step was the blocker. No successful browser measurement, save, PDF, CSV, or two-shirt workflow is claimed. No screenshot artifact was saved.

## AppTest evidence and limits

The passing Streamlit `AppTest` cases exercise the application script and its widgets without a browser file upload. Synthetic geometry verifies SIMULATED PASS (1,400 px body and 1,040 px chest at 20 px/cm = 70 cm / 52 cm), SIMULATED FAIL (1,500 px = 75 cm), missing-body SIMULATED INCOMPLETE, table pixel/cm values, save/reopen provenance, and the real-mode software path with a known 200 px / 10 cm = 20 px/cm synthetic reference. Tests also cover sequential reset/pinned-standard behavior and upload-bound calibration reset. Existing regression tests cover synthetic ArUco, perspective correction, and report generation.

These automated checks are not browser evidence and do not establish physical accuracy. No independently measured physical garment or physical reference was available. Physical garment accuracy and production release remain **unverified**.

## Remaining manual browser steps

To complete the missing end-to-end verification, launch the app from the project folder with the working interpreter and a new isolated database, then use the same Windows browser session to upload the local fixtures:

1. In PowerShell set `GARMENT_DATABASE_URL` to a new SQLite file such as `sqlite:///C:/Users/dawoo/OneDrive/Desktop/HASEEB INTERN/Sizing app/data/upgrade8_manual_acceptance.sqlite3`, then run `.codex-test-venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --server.port 8768` and confirm `/_stcore/health` returns `200 ok`.
2. In **Simple Garment Inspection**, create a Shirt M quick-test standard: body length 70 cm, chest width 52 cm, ±1 cm, and chest offset 2.5 cm. Upload `tests/fixtures/upgrade8_shirt_pass.png` in Capture.
3. Select SIMULATION and enter 20 px/cm. Confirm or manually mark the body endpoints at the fixture's 1,400 px known path. For chest width, mark the lower-armhole reference and both side endpoints on the approved line 2.5 cm (50 px) below it. Verify the visible pixel and centimetre values and SIMULATED PASS, then Review and Save.
4. Click **Add Next Garment**. Upload `tests/fixtures/upgrade8_shirt_fail.png`, verify Size M remains selected and the old landmarks and scale evidence are cleared, enter 20 px/cm again, confirm both paths, and save the deterministic 75 cm / 52 cm SIMULATED FAIL. Mark a required path unavailable on a separate capture to verify SIMULATED INCOMPLETE. Do not adjust the scale to force a result.
5. Reopen session history. Verify both saved inspection IDs, result rows, measurement evidence in SQLite, and download/open the individual PDFs and session CSV. Record the downloaded files and values in this signoff.
6. For Real Measurement Mode, use a known synthetic reference span of 200 px with an explicitly declared 10 cm reference (20 px/cm) or an independently measured real target if conducting a physical trial. Manually review both paths, verify 70 cm / 52 cm PASS; switch to the 1,500 px fixture for FAIL; then remove/invalid the calibration for INCOMPLETE. Describe the result as synthetic software verification unless the target and garments were physically measured independently.

See [REAL_AND_SIMULATION_FINAL_FIX_REPORT.md](REAL_AND_SIMULATION_FINAL_FIX_REPORT.md) for exact evidence, reproducible steps, and limitations.

## Upgrade 7 historical signoff

The following Upgrade 7 signoff is retained as historical evidence.

---

# Final Project Signoff — AI Vision Size Inspector (Garment Upgrade 7)

## Upgrade 7 final review

The simulation and real-measurement software workflows are finalized for review. The selected declared-size standard drives QC directly; a size suggestion is informational and is not required. Review now shows measured pixel distance, active calibration source and px/cm factor, converted centimetres when scale and reviewed points are valid, and a reason with the next corrective action when a POM is unavailable. Proposed body-length landmarks have an explicit operator confirmation step.

Simulation mode is visibly labeled and its image-specific entered scale is not carried to another garment. Real-mode uploads invalidate image-bound calibration and manual points. Sequential Streamlit AppTests verify that the pinned standard and measurement mode persist while garment image, landmarks, calibration evidence, and result are reset for each new capture. Saved simulated results can be reopened and their SQLite/CSV values preserve simulation provenance.

The malformed TROUSER test fixture was corrected to use a POM that does not require an offset. Production measurement validation remains intact.

## Upgrade 7 verification

- Complete pytest suite in an isolated Python 3.13.17 environment with all direct `requirements.txt` distributions installed: **173 passed, 1 skipped, 0 failed**.
- The sole skip is the optional ONNX integration test because `onnxruntime` is not listed as a direct dependency and is not installed. `pip check` reported no broken requirements.
- Streamlit AppTests cover simulation PASS (70 cm body length, 52 cm chest), FAIL, missing-landmark INCOMPLETE, pixel/cm display, manual review, save/reopen, real-mode known-scale PASS/FAIL/INCOMPLETE, sequential captures, and calibration isolation.
- Existing and updated UI tests cover known-length calibration confirmation, synthetic ArUco detection, geometrically known perspective correction, saved reports, and SQLite persistence.
- `compileall` and `git diff --check` passed.

The UI tests use deterministic synthetic masks and geometry. No independently measured physical garments or physical calibration target were available, so physical measurement accuracy and production acceptance remain **unverified**. No separate interactive browser session was run for Upgrade 7; the UI workflow checks used Streamlit AppTest. Tests used temporary databases and no operational SQLite database was deleted or reset.

See [REAL_AND_SIMULATION_FINAL_FIX_REPORT.md](REAL_AND_SIMULATION_FINAL_FIX_REPORT.md) for findings, detailed workflow evidence, and limits.

## Previous signoff record

The following Upgrade 5 signoff is retained as historical evidence.

---

# Final Project Signoff — AI Vision Size Inspector (Garment Upgrade 5)

Date: 2026-11-27

## Changes completed

- Standard creation now selects one SKU/size per standard and explicitly tells operators that targets are not copied between sizes. Dimension widgets are scoped by product, SKU, standard code, version, POM, and field, preventing stale values from reappearing when switching sizes or versions.
- Deferred Add Next Garment, session finish, and resume resets now clear image-specific calibration values and point-picker landmarks before the next widgets are drawn. The previous image and manual calibration are not carried forward.
- Change Standard now uses a separate button key from its open/closed state. The earlier shared key caused a Streamlit exception; the UI regression test now covers switching the active standard while keeping the earlier chart version intact.
- `GARMENT_DATABASE_URL` permits a separate SQLite database for isolated live acceptance runs.
- Inspection history now derives a useful unavailable-measurement reason from the saved calibration/landmark evidence.

## Tests executed

- Focused target/state isolation tests: **3 passed**.
- Focused garment save/reset tests: **4 passed**.
- Explicit Change Standard Streamlit AppTest: **1 passed**.
- Final full pytest suite: **148 passed, 1 skipped, 0 failed**.
- The suite uses temporary SQLite databases and includes existing shirt/trouser geometry, persistence, report, and Streamlit navigation coverage. No operational database reset was performed.

## Isolated browser workflow evidence

Streamlit was launched on `http://localhost:8765` with `data/project5_acceptance.sqlite3` and a throwaway administrator token. Test catalog entries were created for shirt sizes S, M, and L. Through the browser, the Create Garment Standard form showed a single selected size and separate target fields; a QA-only S standard was submitted and approved through the existing administrator/manufacturer-review path. These QA values and approval references are test fixtures, not manufacturer specifications.

Verified in the live browser:

- A session started pinned to QA shirt standard `QA-SHIRT-S v01`.
- A first synthetic shirt image saved as INCOMPLETE; Add Next Garment cleared the image, then a second synthetic capture was processed and saved INCOMPLETE using the same standard.
- After restarting/reloading the app, the active session was available to resume with the same standard and both saved inspections.
- History displayed both inspection IDs and showed category SHIRT, size S, result, timestamp, target/range, and unavailable dimensions. The individual PDF action was present. Preparing session exports exposed session PDF and CSV actions; the CSV action was activated. The local browser bridge ended before it could provide a downloaded-file path, so file receipt/download completion is not claimed.
- No valid physical calibration was active for these synthetic images. The app displayed NO ELIGIBLE SCALE; both saved inspections were correctly INCOMPLETE with unavailable actual centimetre values.
- The live browser run did not complete an explicit standard change. The equivalent Streamlit AppTest did complete Change Standard, verified that the active chart changed to v02, and verified that v01 remained stored.

## SQLite and report agreement

The isolated database contained **2 inspections, 1 session, and 1 chart** at verification. Both inspections reference session 1, chart 1, category SHIRT, and declared size S. Both are INCOMPLETE. For the inspected POM rows, SQLite stored:

| POM | Actual | Target | Allowed range | Result |
| --- | ---: | ---: | ---: | --- |
| chest_width | unavailable | 45.00 cm | 44.00–46.00 cm | UNAVAILABLE |
| shoulder_width | unavailable | 40.00 cm | 39.00–41.00 cm | UNAVAILABLE |

Those values matched the live history display. The individual PDF generator produced a 21,338-byte PDF and its rendered report text contained the inspection ID and both target/range pairs. The session PDF generator produced a 2,440-byte PDF with total 2 and INCOMPLETE 2; the existing automated report tests also verify record and dimension values against persisted rows. An independent PDF text extractor was not installed, so no extracted-text claim is made for the session table. The session CSV control was generated and activated in the live app, but a browser download artifact could not be captured.

## Remaining limits

- Only INCOMPLETE was saved in the live browser; PASS and FAIL behavior is covered by automated software tests, not a calibrated live garment workflow.
- The second image was a bundled synthetic sample, not a physical upload. No prior valid calibration was present during the live Add Next sequence; the reset behavior for calibration values and point landmarks is covered by automated state/UI tests, but not a physical two-image calibration trial.
- `GARMENT_MODEL_MANIFEST` and licensed model weights were not configured. Live model inference showed DISABLED; contour guidance and reviewed/manual measurements remain the available software path.
- No independently measured physical garments were used. Physical accuracy is **unverified**. Synthetic geometry and software tests do not establish real-garment accuracy.
- Real camera, manufacturer approval, and physical calibration must be validated on-site before production acceptance.

## Files changed for this signoff

- `core/inspection_sessions.py`
- `database/engine.py`
- `tests/test_day2.py`
- `tests/test_garment_upgrade.py`
- `ui/garment.py`
- `ui/studio.py`
- `scripts/build_release_zip.py`
- `FINAL_PROJECT_SIGNOFF.md`

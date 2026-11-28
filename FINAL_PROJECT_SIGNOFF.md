# Final Project Signoff — AI Vision Size Inspector (Garment Upgrade 7)

Date: 2026-11-28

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

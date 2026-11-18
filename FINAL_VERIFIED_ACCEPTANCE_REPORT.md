# Final verified acceptance report

**Date:** 2026-11-18  
**Verdict: NOT ACCEPTED**

The calibration provenance and physical verification corrections described below were implemented and Python syntax compilation passed. Acceptance cannot be granted because the runtime dependencies could not be installed, so automated tests, Streamlit UI/AppTest, migration, and end-to-end inspection workflows were not executed. No physical accuracy evidence was available.

## 1. Commands and observed results

- `.venv\\Scripts\\python.exe --version` → `Python 3.12.14`.
- `.venv\\Scripts\\python.exe -m pip install -r requirements.txt` → failed; DNS lookup for PyPI failed and pip could not find/download `numpy`.
- `.venv\\Scripts\\python.exe -m pytest -q` → `No module named pytest`.
- `.venv\\Scripts\\python.exe -m compileall app.py config core database ui tests` → passed, exit 0.
- `.venv\\Scripts\\python.exe -m streamlit run app.py` → `No module named streamlit`.
- `git diff --check` → passed; only Git line-ending notices.

Interpreter used: project `.venv` based on CPython 3.12.14 at `C:\\Program Files\\WindowsApps\\OpenAI.CodexPrimaryRuntime.v26-1116-1220-0_26.1116.1220.0_x64__3k8sg7r9htsxt\\dependencies\\python\\python.exe`. No requirements are installed in that environment. Consequently, tests collected/passed/failed/skipped: **not applicable; pytest did not start**.

## 2. Implemented corrections and regression coverage

- Manual calibration override clears station/profile provenance. The calibration remains bound to the current frame; a new frame or station requires a fresh compatible station load or manual calibration.
- Explicit clear is frame-scoped and suppresses automatic profile reload on that same frame. Station profile reuse requires matching station/profile identity, capture source, and full frame resolution.
- Station reuse is restricted to compatible fixed capture source types and exact source ID and resolution. Uploaded photos, video frames, changed resolution/crops/rotations, and different cameras do not inherit fixed-station calibration. Identical dimensions alone do not establish the camera pose.
- Profile saves validate the payload frame dimensions and source identity against the station record.
- A geometrically valid but physically unverified profile does not load for inspection. An operator acknowledgment is stored as an acknowledgment and leaves physical verification `NOT_PHYSICALLY_VERIFIED`. A physical reference check compares both dimensions, calculates maximum absolute error, and applies the configured threshold. A physical PASS marks the profile verified and eligible; a FAIL marks it invalid and inactive.
- Inspection persistence validates that any station profile belongs to the selected station and is active and eligible. Studio saves station/profile linkage only when that exact profile supplied the current calibration.
- Regression tests were added for provenance switching/override/clear/reload, compatibility, profile persistence/versioning, physical-reference pass/fail, acknowledgment status, and inspection/PDF linkage. **They were not run.**

## 3. Acceptance evidence by requested area

| Area | Result |
|---|---|
| Python syntax compilation | **Verified** with scoped `compileall`. |
| Test suite and total test counts | **Not run**; pytest unavailable. No test totals are claimed. |
| Streamlit navigation/AppTest and UI acceptance | **Not run**; Streamlit unavailable. |
| Database migration and restart/profile reuse | **Not run**. The operational database was not opened for migration in this pass. |
| Station/profile provenance and PDF metadata | Code and unexecuted isolated tests updated; runtime/database/PDF comparison **not verified**. |
| Product/variant, standards approval, segmentation, calibrated measurement, PASS/FAIL/INCOMPLETE, history, CSV, analytics, error handling | **Not run**. |
| Webcam, browser capture, video, camera movement, Frigate and real hardware | **Not verified**. Source/resolution/crop/rotation rules have code-level regression cases only. |
| Physical accuracy | **NOT PHYSICALLY VERIFIED**. No reference object or ground truth was supplied. Synthetic geometry is not physical evidence. |

The reusable inspection workflow should require an independently verified station reference during setup/verification, not a ruler for each routine item. Reverify after camera, lens, table, crop, zoom, or pose changes. No accuracy claim is made until real reference trials have been recorded.

## 4. Database and historical data

Schema migration behavior has not been executed in this pass. The tracked operational SQLite database was left untouched. Earlier recorded hash: `BE17F7DD2E191DCB41D2C7410DD628240E10F6A58940EE81091CBAE9B116EF0B`; it must be rechecked in a runnable environment before deployment. New database defaults distinguish profile geometry status from physical verification status; historical records were not rewritten.

## 5. Reporting and remaining requirements

PDF and CSV fields were not compared against newly saved measurement/database rows because end-to-end execution was blocked. No browser/UI review was completed. No report claims tests or physical results that were not observed. The previously referenced `Sizing app.pdf` and supplemental calibration guide files were not present in the workspace for this pass, so their requirements could not be re-audited.

## 6. Required next verification

Run from a network-enabled project environment: install `requirements.txt`, execute `pytest -q`, run the Streamlit AppTest pages, launch the app and verify workflows against temporary databases/directories, inspect resulting PDF/CSV values against saved rows, and conduct physical reference measurements at the fixed station. Update this report only with observed outputs. Until then, the deliverable remains **NOT ACCEPTED**.

Detailed command output and current test limitations: [TEST_RESULTS.md](TEST_RESULTS.md).

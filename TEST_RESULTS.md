# Test results — 2026-11-18

## Current verification pass

| Command | Result |
|---|---|
| `.venv\\Scripts\\python.exe --version` | Python 3.12.14; interpreter is `C:\\Program Files\\WindowsApps\\OpenAI.CodexPrimaryRuntime.v26-1116-1220-0_26.1116.1220.0_x64__3k8sg7r9htsxt\\dependencies\\python\\python.exe` (project `.venv` was created from it). |
| `.venv\\Scripts\\python.exe -m pip install -r requirements.txt` | **BLOCKED**: DNS resolution for `pypi.org` failed; required packages were not installed. |
| `.venv\\Scripts\\python.exe -m pytest -q` | **NOT RUN**: `pytest` is absent from this interpreter (`No module named pytest`). |
| `.venv\\Scripts\\python.exe -m compileall app.py config core database ui tests` | **PASSED**, exit 0; Python source files compiled. |
| `.venv\\Scripts\\python.exe -m streamlit run app.py` | **NOT RUN**: `streamlit` is absent (`No module named streamlit`). |
| `git diff --check` | **PASSED**; Git emitted only line-ending normalization notices. |

Python 3.11 packages were found in a separate user site-packages directory, but their native extensions target CPython 3.11 and are incompatible with this CPython 3.12 environment. They were not copied or treated as usable. No package versions can be reported as installed in the project environment beyond Python 3.12.14 and pip.

## Regression coverage added, execution pending

`tests/test_station_calibration.py` now covers frame-bound station/manual provenance; station switching, explicit clearing, and reload; camera/source/resolution/crop/rotation/video/upload eligibility; profile persistence and versioning; physical verification threshold PASS/FAIL; acknowledgment without physical accuracy claims; activation only after physical verification; inspection station/profile association and PDF generation; synthetic chessboard calibration and invalid grid rejection. These tests were **not executed** because pytest and the application dependencies are unavailable.

## Not verified in this pass

- Streamlit AppTest for navigation pages, browser UI behavior, and HTTP startup.
- Database migration execution and end-to-end acceptance workflows.
- Product/standard workflows, calibrated PASS/FAIL/INCOMPLETE, saved-value/PDF/CSV agreement, analytics, and error handling.
- Real camera movement, webcam/video/browser upload behavior, Frigate service/hardware, or camera integrations.
- Real-world measurement accuracy; no physical reference was available or recorded.

Historical Day 3 test records are omitted here because they do not verify this final calibration pass. See `FINAL_VERIFIED_ACCEPTANCE_REPORT.md` for the scope and acceptance verdict.

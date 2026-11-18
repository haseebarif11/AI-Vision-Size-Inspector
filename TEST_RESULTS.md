# Current station/grid implementation verification — 2026-11-18

The Day 3 results below are historical evidence from the earlier project state and do not verify today's changes. Current Python commands are blocked because the configured Windows Store Python executable fails process creation with `EACCES`; `py` and a project `.venv` are absent.

- `python -m pip install -r requirements.txt` — **NOT RUN** (launcher unavailable).
- `python -m pytest -q` — **NOT RUN** (launcher unavailable).
- `python -m compileall app.py config core database ui tests` — **NOT RUN** (launcher unavailable).
- `python -m streamlit run app.py` — **NOT RUN** (launcher unavailable).
- Added `tests/test_station_calibration.py` for isolated profile persistence/reload, profile versioning, resolution mismatch, corrupted transform rejection, physical-accuracy profile/source/repeat-range persistence, failed verification deactivation, synthetic chessboard calibration/rectification, and blank-grid rejection. **Not executed.**
- Existing all-page AppTest was changed to use a temporary SQLite database and now includes Inspection Station Setup; it was **not executed**.
- `git diff --check` — passed after current edits (only Git LF/CRLF working-copy notices).
- Replacement ZIP — rebuilt after final implementation changes and enumerated; acceptance report included; superseded report excluded.
- Operational database restored to its recorded SHA-256 `be17f7dd2e191dcb41d2c7410dd628240e10f6a58940ee81091cbae9b116ef0b`; no migration verification was performed.

# Historical Day 3 test results

## Verification commands

- `.venv\\Scripts\\python.exe -m pip install -r requirements.txt` — **passed**, all requirements satisfied. Environment includes Streamlit 1.45.1, within the updated 1.37–1.45 supported range.
- `.venv\\Scripts\\python.exe -m pytest -q` — **43 passed** in 10.28 seconds.
- `.venv\\Scripts\\python.exe -m compileall .` — **exit 0**; traversed `.git` and `.venv` with verbose output. The scoped `compileall -q app.py config core database ui tests scripts` also passed.
- Streamlit AppTest within pytest — **all 11 navigation pages rendered**: Overview, Measurement Studio, Product Catalog, Product Standards, Inspection History, Analytics, Accuracy Validation, Frigate Cameras, Reference Shape, Cuboid Volume Calculator, Settings.
- A Streamlit process was launched using the app entry point. The sandbox denied localhost socket access during the HTTP health check, so live HTTP startup was **not confirmed**. This is not browser verification.
- `docker` was not present in PATH. Compose validation and container/live Frigate tests could not run.
- `scripts/build_release_zip.py` rebuilt `AI Vision Size Inspector - Days 1-3 Complete.zip` with a `Sizing app/` root folder; ZIP integrity and a full workspace-to-archive file comparison passed. The archived SQLite hash matches the operational DB. The source PDF file was unavailable at packaging, but `data/output/_spec_extract.txt` is included.

## Added and existing regression evidence

- Image → segmentation/calibration → measurement → standard decision → SQLite persistence/reopen → inspection artifacts → PDF report → analytics.
- Required/optional decision policy, missing measurement, unit compatibility including cm², explicit dimension matching, legacy additive migration, saved calibration evidence.
- Private camera URL allow-list, public/credential URL rejection, mocked frame capture and guaranteed release.
- Frigate optional configuration/fallback and unsafe camera identifier refusal.
- Category dimension presets and a package inspection regression proving garment landmarks cannot satisfy package specifications.
- Cuboid formula calculator accepts three positive independent values; invalid zero value rejected.
- Synthetic shape comparison is reproducible and handles a rotated, translated, scaled garment silhouette; dimensional ratio alerts are tested.
- Date-filtered analytics include daily status counts and most common failed dimensions.
- Accuracy repository computes error/MAE using an isolated temporary database; no physical samples were fabricated.
- Product/specification UI workflow, all-page AppTest, history/revision/persistence and PDF tests.

## Synthetic pipeline benchmark

Ran `scripts/benchmark_pipeline.py --iterations 20` on the included 400×300 synthetic rectangle, with 3 warm-up runs:

- Mean: 6.03 ms
- Median: 5.21 ms
- P95: 15.70 ms

This is CPU pipeline timing for that synthetic image only. It says nothing about camera latency, physical accuracy, or production capacity.

## Original PDF review

The earlier Day 3 report recorded a 13-page source-PDF review and a 14-section count. That PDF was not present for this implementation pass, so its detailed requirement mapping could not be rechecked. See the provisional coverage table in `FINAL_ACCEPTANCE_REPORT.md`.

## Operational SQLite preservation

Read through a SQLite `mode=ro` connection; `PRAGMA integrity_check` returned `ok`.

| Table | Rows |
|---|---:|
| inspections | 2 |
| inspection_measurements | 8 |
| measurement_specifications | 5 |
| specification_dimensions | 27 |
| products | 2 |
| product_variants | 5 |
| customers | 1 |
| camera_sources | 2 |
| calibration_profiles | 0 |
| accuracy_samples | 0 |
| shape_comparisons | 0 |
| shape_references | 0 |

Final SQLite SHA-256: `be17f7dd2e191dcb41d2c7410dd628240e10f6a58940ee81091cbae9b116ef0b`. Regression tests use temporary databases. Historical rows, inspection images, and reports were retained. The existing calibration table has no rows; no historical evidence was reconstructed. Day 3 introduced only additive schema metadata in its earlier migration.

## Not tested or claimed

- Physical camera/calibration accuracy or real garment samples; physical accuracy sample count is 0.
- Live Frigate API, go2rtc restream, Docker Compose startup, direct RTSP/HTTP camera hardware/codec behavior.
- Browser screenshot, responsive layout, cross-browser behavior, or Streamlit HTTP health (sandbox socket restriction).
- True 3D/depth measurement, model-based garment keypoints, universal shape-defect recognition, supplier attribution, or process-capability statistics.
# Station calibration implementation pass — 2026-11-18

## Commands attempted

| Command | Result |
|---|---|
| `python -m pip install -r requirements.txt` | NOT RUN: Windows Store `python.exe` launcher could not start. |
| `python -m pytest -q` | NOT RUN: no test result was produced; runtime is unavailable. |
| `python -m compileall app.py config core database ui tests` | NOT RUN: Python launcher could not start. |
| `python -m streamlit run app.py` | NOT RUN: Python launcher could not start. |

The project has no `.venv`; `py` is not installed. No AppTest, software end-to-end, migration, accuracy, performance, camera, or Frigate verification is claimed for this pass. The previous test records below describe prior work only and do not verify the newly added station workflow.

See `FINAL_ACCEPTANCE_REPORT.md` for scope, acceptance verdict, and limits.

# Day 3 test results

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

`Sizing app.pdf` is 164,599 bytes and has 13 physical pages; rendered page images were reviewed, with page 13 blank. The source has 14 numbered sections. See `DAY3_REQUIREMENT_COVERAGE.md` for status/evidence for each section.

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

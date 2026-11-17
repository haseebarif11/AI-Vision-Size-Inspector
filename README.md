# AI-Vision-Size-Inspector

Local planar measurement and size inspection for a Windows desktop. Day 1 provides capture, calibration, segmentation, measurement, and annotation. Day 2 adds a local SQLite/SQLAlchemy catalog, approved measurement standards, tolerance decisions, inspection history, PDF/CSV reporting, and Plotly dashboards. Day 3 adds optional Frigate frame intake, registered 2D reference-shape comparison, grouped production analytics, and operator-entered physical validation trials.

The concept document describes height, volume, and depth cameras. This build does not infer depth, thickness, or volume from one RGB photograph.

## Requirements

- Windows desktop
- Python 3.11 or newer
- CPU only, no paid API, no GPU, no cloud service

## Setup

Follow [INSTALLATION_WINDOWS.md](INSTALLATION_WINDOWS.md) for a clean Windows install and run steps.

## Run

```powershell
python -m streamlit run app.py
```

The desk opens at http://localhost:8501. A new operational database starts empty. Sample products and demonstration records are available only through the explicit seed script and are labeled as sample data.

Frigate is optional. Without `FRIGATE_URL` configured, its page reports **Not connected** and the main application remains usable.

## Tests

```powershell
python -m pytest -q
python -m compileall .
python scripts\generate_samples.py
```

Synthetic tests compare rectangles, circles, a warped plane, persistence, tolerance decisions, exchange, reporting, and Day 3 integrations. They do not establish real-world accuracy. Follow `DAY1_VALIDATION.md` with a ruler before trusting a centimetre. Current test and integration evidence is in `TEST_RESULTS.md` and `DAY3_REQUIREMENT_COVERAGE.md`.

Day 3 checks and evidence are in `TEST_RESULTS.md`, `DAY3_REQUIREMENT_COVERAGE.md`, and `FINAL_PROJECT_STATUS.md`. Physical accuracy sample records are empty until an operator enters real ruler/tape ground truth. Frigate and physical cameras were not live-tested in this environment.

`AI Vision Size Inspector - Complete Project.zip` is the complete portable archive for Days 1–3. Its contents are listed in `PROJECT_FILES_MANIFEST.md`; the whole project status and test evidence are in `COMPLETE_PROJECT_REPORT.md`.

## Demonstration steps

1. Start the app with `python -m streamlit run app.py`.
2. In Product Catalog, create a product and size variant; in Product Standards, add required dimensions and approve the specification.
3. In Measurement Studio, choose the object category, upload a supplied synthetic sample or capture an available camera frame, set/validate scale with a known reference, process the frame, and review the outline and measurements.
4. Choose the approved variant standard, enter operator/batch details, and save. Review the PASS/FAIL/INCOMPLETE decision, annotation, inspection history and generated PDF.
5. Open Analytics to filter stored records, or Accuracy Validation to enter actual tape/ruler ground truth. Keep synthetic captures separate from physical accuracy trials.
6. Optionally configure Frigate using `FRIGATE_SETUP.md`; without it, the rest of the app works normally.

For repeatable software timing on the supplied synthetic rectangle, run `python scripts\\benchmark_pipeline.py --iterations 20`. This reports local CPU pipeline timings only, not camera latency or physical accuracy.

## How a measurement is produced

1. Capture is separate from processing. Upload PNG/JPEG, take a browser snapshot, grab one webcam frame, pick a local-video frame, or capture/preview a private-network camera snapshot.
2. Calibrate with a two-point length, a known rectangle, a saved fixed-table profile, or an ArUco marker (`DICT_4X4_50`) when this OpenCV build includes the detector.
3. Process the stored frame. A valid homography rectifies the plane first. An invalid calibration is refused and centimetres stay hidden.
4. Review the contour, mask, rotated box, and labels, then download the annotated PNG.

Automatic garment landmarks are used only when the silhouette supports them. Chest width is never copied from the outer bounding box, and sleeve length is never copied from the overall object length. Otherwise the method is `UNAVAILABLE` and you place the endpoints yourself.

## Layout

| Path | Role |
| --- | --- |
| `app.py` | Streamlit entry point |
| `core/` | Vision engine. Keep this independent of Streamlit |
| `ui/` | Pages and widgets |
| `config/settings.py` | Limits, camera index, segmentation defaults |
| `tests/` | Synthetic ground truth and error paths |
| `data/samples/` | Generated scenes for the studio picker |
| `data/calibration/` | Saved fixed-table profile |
| `data/output/` | Annotated exports and the log |
| `data/inspections/` | Original and annotated evidence attached to saved inspections |
| `data/reports/` | Generated PDF inspection reports |
| `data/references/` | Product-variant reference silhouettes uploaded by an operator |
| `data/output/_spec_extract.txt` | Extracted text of the source sizing-app requirements |
| `FRIGATE_SETUP.md` | Optional Frigate and go2rtc setup |
| `DAY3_REPORT.md` | Day 3 work, verification, preservation and limitations |
| `DAY3_REQUIREMENT_COVERAGE.md` | Requirement-by-requirement Day 3 evidence and limits |

## Day 2 should keep

- `core/calibration.py`, `core/geometry.py`, `core/segmentation.py`, `core/garment_measurement.py`, `core/pipeline.py`
- `CalibrationProfile` and `Measurement` in `core/measurement_models.py`
- JSON and CSV export of one frame, as the shape a later SQLite record can store

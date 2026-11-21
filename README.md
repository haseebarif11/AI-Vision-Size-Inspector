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

The **Garment inspection** tab in Measurement Studio supports shirt and trouser POMs, including operator-reviewed landmark proposals, seam paths, approved charts and declared-size inspection. See [Garment workflow](GARMENT_WORKFLOW.md) and the [garment validation report](GARMENT_VALIDATION_REPORT.md).

Optional local instance, category and named landmark inference uses an administrator-provisioned ONNX bundle. See [local model setup](GARMENT_MODEL_SETUP.md) and the [non-production size chart examples](examples/size_charts).

## Tests

```powershell
python -m pytest -q
python -m compileall .
python scripts\generate_samples.py
```

Synthetic tests compare rectangles, circles, a warped plane, persistence, tolerance decisions, exchange, reporting, and integrations. They do not establish real-world accuracy. Follow the physical verification steps in the Accuracy Validation page before trusting centimetre results. Current test evidence and its limits are in `TEST_RESULTS.md`.

Physical accuracy records require real ruler/tape ground truth. Current software, browser, and hardware verification limits are in `REMAINING_VALIDATION_REPORT.md`.

Calibration input safety and UI contrast changes, measured contrast ratios, and regression results are documented in `UI_CALIBRATION_FIX_REPORT.md`.

Create the portable share archive with:

```powershell
python scripts\build_release_zip.py
```

The archive contains the app source, setup guides, tests, and synthetic sample images. It excludes the local operational database, uploaded images, inspection evidence, generated PDFs, secrets, and virtual environments. A fresh copy creates an empty local database on first run. The current validation evidence is in `REMAINING_VALIDATION_REPORT.md` and `TEST_RESULTS.md`.

## Demonstration steps

1. Start the app with `python -m streamlit run app.py`.
2. In Product Catalog, create a product and size variant; in Product Standards, add required dimensions and approve the specification.
3. For a fixed production station, register its camera under Settings, open Inspection Station Setup, load/capture a station image in Measurement Studio, define and validate the known inspection plane, and activate a calibration profile. Enter the exact capture source ID shown in Measurement Studio. The profile is reused only for that source and matching frame geometry.
4. In Measurement Studio, select the station and load its matching profile. Resolution matching does not prove that the camera/table has not moved; require periodic physical reference verification.
5. Choose the approved variant standard, enter operator/batch details, and save. Review the PASS/FAIL/INCOMPLETE decision, annotation, inspection history and generated PDF.
6. Open Analytics to filter stored records, or Accuracy Validation to enter actual tape/ruler ground truth. Keep synthetic captures separate from physical accuracy trials.
7. Optionally configure Frigate using `FRIGATE_SETUP.md`; without it, the rest of the app works normally.

Station calibration and current verification limitations are documented in `REMAINING_VALIDATION_REPORT.md` and `TEST_RESULTS.md`. Physical accuracy remains unverified until trusted physical trials are recorded.

### Fixed-station calibration notes

Register the camera under Settings, then register the station in Inspection Station Setup. Set the source identifier to exactly match the camera/source ID shown in Measurement Studio. Capture the production frame, select the four corners of a known flat rectangular inspection plane in clockwise order, enter its verified physical dimensions, and activate the profile. In Measurement Studio, the profile loads only for the matching source and frame resolution. A source or resolution mismatch clears calibrated measurements and leaves pixel-only processing available.

Resolution and source matching cannot detect a moved or tilted camera, changed zoom/focus/crop, or a moved table. Verify a visible fixed reference after any disturbance and periodically under site policy. A failed check deactivates the profile. The optional chessboard grid uses configured inner-intersection counts and independently known spacing; ambiguous detection or excessive fit residual is rejected. Existing manual two-point and rectangle paths remain available. ArUco PDF printing/verified marker registry, lens correction, and true 3D measurement are not implemented.

For physical validation, use a rigid flat object with independently verified dimensions. Validate a second reference at multiple positions and orientations, then record repeated captures in Accuracy Validation. The page records signed/absolute/percentage error and repeat range; synthetic tests do not establish physical accuracy.

For repeatable software timing on the supplied synthetic rectangle, run `python scripts\\benchmark_pipeline.py --iterations 20`. This reports local CPU pipeline timings only, not camera latency or physical accuracy.

## How a measurement is produced

1. Upload an image in **Capture** to measure it immediately. Expand **Other capture sources** for webcam, video, and private-network camera inputs.
2. For centimetres, download the PDF target from **Calibrate**, print at **Actual size (100%)**, and place the trimmed target flat beside the object. The app already knows the dimensions of its own target. The **Calibrate** tab also lists other markers, grids, manual references, and saved station controls.
3. Read the length and width beneath the upload. For four-sided objects, the app measures opposing outline edges and averages each pair. Without a scale, light paper-like outlines show a labelled A4 estimate alongside measured pixels. Use **Measure object** to rerun with different outline settings or a newly applied calibration.
4. Open **Review & export** to download the annotated PNG or measurements.

Automatic garment landmarks are used only when the silhouette supports them. Chest width is never copied from the outer bounding box, and sleeve length is never copied from the overall object length. Otherwise the method is `UNAVAILABLE` and you place the endpoints yourself.

## Layout

| Path | Role |
| --- | --- |
| `app.py` | Streamlit entry point |
| `core/` | Vision engine. Keep this independent of Streamlit |
| `ui/` | Pages and widgets |
| `config/settings.py` | Limits, camera index, segmentation defaults |
| `tests/` | Synthetic ground truth and error paths |
| `data/samples/` | Synthetic scenes for the studio picker |
| `data/inspection_desk.db` | Local-only operational SQLite data; created at first run and excluded from Git and the share archive |
| `data/calibration/`, `data/output/` | Local calibration profiles, annotated exports, and logs created at runtime |
| `data/inspections/`, `data/reports/`, `data/references/` | Local inspection evidence, generated PDFs, and uploaded reference images; excluded from Git and the share archive |
| `FRIGATE_SETUP.md` | Optional Frigate and go2rtc setup |
| `REMAINING_VALIDATION_REPORT.md` | Latest software, browser, hardware, and physical validation status |
| `TEST_RESULTS.md` | Automated test results and evidence |

## Day 2 should keep

- `core/calibration.py`, `core/geometry.py`, `core/segmentation.py`, `core/garment_measurement.py`, `core/pipeline.py`
- `CalibrationProfile` and `Measurement` in `core/measurement_models.py`
- JSON and CSV export of one frame, as the shape a later SQLite record can store

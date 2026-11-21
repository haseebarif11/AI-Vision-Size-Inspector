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

Synthetic tests cover image geometry, garment outlines, persistence, size decisions, reporting and integrations. Use the [garment validation procedure](GARMENT_VALIDATION_REPORT.md) to verify physical accuracy with independently measured garments and repeated captures.

Create the portable share archive with:

```powershell
python scripts\build_release_zip.py
```

The archive contains the app source, setup guides, tests, and synthetic sample images. It excludes the local operational database, uploaded images, inspection evidence, generated PDFs, secrets, and virtual environments. A fresh copy creates an empty local database on first run.

## Demonstration steps

1. Start the app with `python -m streamlit run app.py`.
2. In Product Catalog, create a product and size variant; in Product Standards, add required dimensions and approve the specification.
3. In Measurement Studio, capture one garment and calibrate the photo using a known physical reference.
4. In **Garment inspection**, select an approved chart, review the landmarks, and save the result with the operator and batch details.
5. Open **Inspection History** for records and PDFs, **Analytics** to filter stored records, or **Accuracy Validation** to enter tape or ruler ground truth.
6. Optionally configure Frigate using [the Frigate setup guide](FRIGATE_SETUP.md).

For physical validation, use a rigid flat object with independently verified dimensions. Validate a second reference at multiple positions and orientations, then record repeated captures in Accuracy Validation. The page records signed/absolute/percentage error and repeat range; synthetic tests do not establish physical accuracy.

For repeatable software timing on the supplied synthetic rectangle, run `python scripts\\benchmark_pipeline.py --iterations 20`. This reports local CPU pipeline timings only, not camera latency or physical accuracy.

## How a measurement is produced

1. Upload an image in **Capture** to measure it immediately. Expand **Other capture sources** for webcam, video, and private-network camera inputs.
2. In **Calibrate**, use a known length, known rectangle, measured ArUco marker, or calibration grid with independently measured spacing to get centimetres.
3. Read the length and width beneath the upload. For four-sided objects, the app measures opposing outline edges and averages each pair. Without a scale, light paper-like outlines show a labelled A4 estimate alongside measured pixels. Use **Measure object** to rerun with different outline settings or a newly applied calibration.
4. Open **Review & export** to download the annotated PNG or measurements.

For shirts, **Review & export** shows estimated sleeve lengths in pixels and adds centimetres after valid calibration. Under **Correct or add garment measurements**, mark the shoulder seam and outer cuff yourself when the endpoints are missing or misplaced.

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
| `GARMENT_VALIDATION_REPORT.md` | Garment accuracy evaluation procedure |

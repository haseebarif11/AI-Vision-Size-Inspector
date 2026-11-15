# AI-Vision-Size-Inspector

Local planar measurement and sportswear inspection for a Windows desktop. Day 1 is the computer-vision foundation: capture a frame, calibrate a flat plane, segment one object, and measure it in pixels or centimetres. Frigate, ERPNext, pass/fail against a product standard, history, and charts are later phases and are not implemented.

The concept document describes height, volume, and depth cameras. This build does not infer depth, thickness, or volume from one RGB photograph.

## Requirements

- Windows desktop
- Python 3.11 or newer
- CPU only, no paid API, no GPU, no cloud service

## Setup

```powershell
cd "C:\Users\dawoo\OneDrive\Desktop\HASEEB INTERN\Sizing app"
python -m pip install -r requirements.txt
copy .env.example .env
```

## Run

```powershell
python -m streamlit run app.py
```

The desk opens at http://localhost:8501.

## Tests

```powershell
python -m pytest -q
python -m compileall .
python scripts\generate_samples.py
```

Synthetic tests compare rectangles, circles, and a warped plane with known pixel sizes. They do not establish real-world accuracy. Follow `DAY1_VALIDATION.md` with a ruler before trusting a centimetre.

## How a measurement is produced

1. Capture is separate from processing. Upload PNG/JPEG, take a browser snapshot, grab one webcam frame, or pick a frame from a local video.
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

## Day 2 should keep

- `core/calibration.py`, `core/geometry.py`, `core/segmentation.py`, `core/garment_measurement.py`, `core/pipeline.py`
- `CalibrationProfile` and `Measurement` in `core/measurement_models.py`
- JSON and CSV export of one frame, as the shape a later SQLite record can store

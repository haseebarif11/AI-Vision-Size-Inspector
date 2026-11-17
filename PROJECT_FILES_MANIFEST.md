# Project archive contents — Days 1, 2 and 3

This archive is the complete current project tree for all three development days, not a Day 3 patch archive. It preserves the existing app and SQLite history.

## Day 1 — Vision measurement foundation

- `core/calibration.py`, `core/geometry.py`, `core/segmentation.py`, `core/image_processing.py`, `core/pipeline.py`, `core/garment_measurement.py`, `core/annotation.py`
- `ui/studio.py`, `ui/components.py`, `ui/styles.py`, `config/settings.py`, `app.py`
- `data/samples/` synthetic scenes, `DAY1_VALIDATION.md`

## Day 2 — Product, standards and inspection management

- `database/` SQLite engine, models, seed and repositories
- `core/decision_engine.py`, `core/inspection_service.py`, `core/inspection_overlay.py`, `core/reporting.py`, `core/persistence.py`
- `ui/pages.py` product catalog, standard library, history, reports and analytics
- Existing `data/inspection_desk.db`, historical `data/reports/*.pdf`, `PRE_DAY3_CORRECTIONS.md`
- Regression suites in `tests/`, including persistence, tolerance, migration, PDF, and end-to-end inspection checks

## Day 3 — Integration and final checks

- Optional Frigate adapter and deployment examples
- Private-network RTSP/HTTP frame capture and controlled snapshot preview
- Category-aware specification dimensions, reference-shape comparison, formula-only cuboid volume calculator, date-filtered analytics and accuracy validation
- Day 3 report, 14-section source coverage, limitations and test evidence

## Included project data and configuration

- Operational SQLite database, current extracted source requirements text at `data/output/_spec_extract.txt`, app log, existing PDF reports, sample images, Frigate config example, `.env.example`, Streamlit theme, Python requirements, and tests.

The original `Sizing app.pdf` was not present when this archive was assembled; its extracted text is included. `.git`, `.venv`, Python/test caches, local `.env` secrets, and ZIP files are excluded. Install dependencies with `python -m pip install -r requirements.txt`.

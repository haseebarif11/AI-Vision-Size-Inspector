# Complete Project ZIP Manifest

Release archive: **AI Vision Size Inspector - Complete Project.zip**

The archive contains the portable Days 1–3 application under a single `Sizing app/` root folder. It includes all application source, UI, database code, requirements, configuration examples, documentation, automated tests, sample input images, the existing SQLite database, and preserved sample PDF reports.

## Included at the project root

- `app.py`, `requirements.txt`, `pytest.ini`, `.env.example`, `.gitignore`, `.gitattributes`
- `README.md`, `INSTALLATION_WINDOWS.md`, `USER_GUIDE.md`
- `COMPLETE_PROJECT_REPORT.md`, `PROJECT_FILES_MANIFEST.md`
- Day 1/Day 3 validation, requirement coverage, limitation, correction and test reports
- Optional Frigate Compose and configuration examples

## Included folders

- `config/` application settings
- `core/` vision, calibration, measurement, decision, inspection, reference comparison and reporting logic
- `database/` SQLite models, initialization/migration and repositories
- `ui/` Streamlit pages, styling and measurement studio
- `tests/` automated regression and synthetic image helpers
- `scripts/` sample generation, benchmarking and release archive builder
- `data/inspection_desk.db` current database snapshot
- `data/reports/` existing sample PDF reports
- `data/samples/` supplied synthetic PNG test scenes
- `data/output/_spec_extract.txt` retained extracted sizing requirement text
- Empty calibration/output/sample placeholders where present

## Excluded machine-specific and generated files

- `.git/` repository internals (the archive is a portable project copy)
- `.venv/`, other virtual environments and installed packages
- Python bytecode, `__pycache__/`, pytest and other tool caches
- Local `.env`, Streamlit secrets and generated log files
- Existing ZIP archives, including the new archive itself

The archive builder follows these exclusions and writes all paths under `Sizing app/`. The original `Sizing app.pdf` was unavailable in the workspace; its extracted text is retained in `data/output/_spec_extract.txt`.

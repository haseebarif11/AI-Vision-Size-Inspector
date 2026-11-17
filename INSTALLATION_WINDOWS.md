# Windows Installation and Run Guide

## Requirements

- Windows 10 or 11
- Python 3.11 or newer
- Internet access for the initial package installation

The application runs locally on CPU. Frigate is an optional separate service; the inspection app does not require Docker or Frigate for its standard workflows.

## Install

Open PowerShell and change to the project directory (adjust this path if you extracted the ZIP elsewhere):

```powershell
cd "C:\Users\dawoo\OneDrive\Desktop\HASEEB INTERN\Sizing app"
```

For a fresh install, create a virtual environment and install the pinned/ranged project dependencies:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If `.venv` already exists, skip its creation and run the dependency installation command only when packages need to be installed or updated. `.env` is optional; `.env.example` documents the available environment settings. Do not overwrite an existing `.env` with secrets or local camera settings.

## Start the app

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open the local URL Streamlit prints, normally `http://localhost:8501`. Keep the PowerShell window open while using the app. Press **Ctrl+C** in that window to stop it.

## Database and saved evidence

- The included `data/inspection_desk.db` is the project's current SQLite database, including its sample/demo records.
- New inspections, calibration records, images, and PDF reports are stored under `data/` by the application.
- Keep a backup before replacing or moving the database. The database must remain writable by the Windows user running Streamlit.

## Optional Frigate setup

Frigate is not required for local image upload, sample images, or supported local camera workflows. See `FRIGATE_SETUP.md` and the example `docker-compose.frigate.yml` only if configuring a separate Frigate instance.

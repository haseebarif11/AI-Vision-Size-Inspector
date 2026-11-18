"""Build a portable source-and-data ZIP without local environments or secrets."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"
}
EXCLUDED_NAMES = {".env", "secrets.toml"}
EXCLUDED_RUNTIME_DIR_PREFIXES = (".validation_runtime_", ".share_zip_validation_")
EXCLUDED_PROJECT_DIRS = {
    "data/calibration", "data/inspections", "data/output", "data/references", "data/reports"
}
EXCLUDED_PROJECT_FILES = {
    "data/inspection_desk.db",
    "FINAL_VERIFIED_ACCEPTANCE_REPORT.md",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default="AI Vision Size Inspector - Complete Project.zip",
        help="ZIP path, relative to the project root unless absolute.",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = Path(args.output)
    if not output.is_absolute():
        output = root / output
    output = output.resolve()

    files = []
    for directory, subdirs, filenames in os.walk(root):
        folder = Path(directory)
        relative_folder = folder.relative_to(root).as_posix()
        if relative_folder in EXCLUDED_PROJECT_DIRS:
            subdirs[:] = []
            continue
        subdirs[:] = sorted(
            name for name in subdirs
            if name not in EXCLUDED_DIRS
            and not name.startswith(EXCLUDED_RUNTIME_DIR_PREFIXES)
        )
        for filename in filenames:
            path = folder / filename
            relative = path.relative_to(root).as_posix()
            if (
                path.resolve() == output
                or path.name in EXCLUDED_NAMES
                or path.name.endswith((".pyc", ".log"))
                or relative in EXCLUDED_PROJECT_FILES
                or relative.startswith("data/inspection_desk.db-")
                or (relative.startswith("data/calibration/") and path.suffix.lower() == ".json")
            ):
                continue
            # Don't carry the superseded archive inside the replacement release.
            if path.suffix.lower() == ".zip":
                continue
            files.append((path, relative))

    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for path, relative in sorted(files, key=lambda item: item[1].lower()):
            archive.write(path, f"{root.name}/{relative}")
    print(f"Created {output} with {len(files)} project files")


if __name__ == "__main__":
    main()

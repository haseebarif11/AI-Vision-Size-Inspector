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
        subdirs[:] = sorted(name for name in subdirs if name not in EXCLUDED_DIRS)
        folder = Path(directory)
        for filename in filenames:
            path = folder / filename
            if (
                path.resolve() == output
                or path.name in EXCLUDED_NAMES
                or path.name.endswith((".pyc", ".log"))
            ):
                continue
            # Don't carry the superseded archive inside the replacement release.
            if path.suffix.lower() == ".zip":
                continue
            files.append((path, path.relative_to(root).as_posix()))

    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for path, relative in sorted(files, key=lambda item: item[1].lower()):
            archive.write(path, f"{root.name}/{relative}")
    print(f"Created {output} with {len(files)} project files")


if __name__ == "__main__":
    main()

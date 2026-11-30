"""Build a portable release ZIP from an explicit source and example allowlist."""

from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile


DOCUMENTS = (
    "README.md", "USER_GUIDE.md", "INSTALLATION_WINDOWS.md", "FRIGATE_SETUP.md",
    "GARMENT_WORKFLOW.md", "GARMENT_VALIDATION_REPORT.md", "GARMENT_MODEL_SETUP.md",
    "GARMENT_MEASUREMENT_MODES.md", "REAL_GARMENT_MODEL_AUDIT.md", "REAL_MODEL_INTEGRATION_PLAN.md", "SLEEVE_MEASUREMENT_FIX_REPORT.md",
    "FINAL_GARMENT_ACCEPTANCE_REPORT.md", "FINAL_PROJECT_SIGNOFF.md",
    "DEMO_AUTO_MEASUREMENT_VERIFICATION.md", "CONTROLLED_DEMO_ACCEPTANCE.md",
    "REAL_MODE_AND_UI_UPDATE.md",
)
SOURCE_DIRS = ("config", "core", "database", "scripts", "tests", "ui")
STATIC = (
    "app.py", ".env.example", ".gitattributes", ".gitignore", ".streamlit/config.toml",
    "requirements.txt", "requirements-models.txt", "pytest.ini", "docker-compose.frigate.yml",
    "frigate/config/config.yml.example", "examples/garment-model-manifest.json.example",
    "data/samples/sleeve_validation/input.png", "data/samples/sleeve_validation/before.png",
    "data/samples/sleeve_validation/after.png",
    "MODEL_INTEGRATION_ARTIFACTS/navy_user_original.png",
    "MODEL_INTEGRATION_ARTIFACTS/white_flat_lay_sample.jpg",
)


def release_files(root: Path) -> list[Path]:
    candidates = [root / name for name in (*STATIC, *DOCUMENTS)]
    for folder in SOURCE_DIRS:
        candidates.extend((root / folder).glob("*.py"))
    candidates.extend((root / "data/samples").glob("synthetic_*.png"))
    candidates.extend((root / "MODEL_INTEGRATION_ARTIFACTS/demo_verification").glob("*"))
    candidates.extend((root / "tests/fixtures/controlled_demo").glob("*"))
    for category in ("shirt", "trouser"):
        for extension in ("csv", "json"):
            candidates.append(root / "examples" / "size_charts" / f"{category}-NON-PRODUCTION-EXAMPLE.{extension}")
    return sorted(path for path in candidates if path.is_file() and not path.is_symlink()
                  and path.resolve().is_relative_to(root))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="AI Vision Size Inspector - Garment Upgrade.zip")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = (root / args.output).resolve()
    if output.suffix.lower() != ".zip":
        parser.error("The output must be a ZIP file.")
    output.parent.mkdir(parents=True, exist_ok=True)
    files = release_files(root)
    if not (root / "app.py").is_file() or not files:
        raise OSError("The project source could not be located.")

    with NamedTemporaryFile(dir=output.parent, suffix=".zip", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for path in files:
                archive.write(path, f"AI Vision Size Inspector/{path.relative_to(root).as_posix()}")
        with ZipFile(temporary) as archive:
            if archive.testzip() is not None:
                raise OSError("The new ZIP failed its archive integrity check.")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Created {output} with {len(files)} project files")


if __name__ == "__main__":
    main()

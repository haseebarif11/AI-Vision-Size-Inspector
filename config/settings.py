"""Operator settings for limits, the webcam index, and segmentation defaults."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from dotenv import load_dotenv

from core.errors import VisionError

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USER_SETTINGS_PATH = PROJECT_ROOT / "config" / "user_settings.json"


@dataclass
class UserSettings:
    max_upload_mb: float = 25.0
    min_edge: int = 32
    max_edge: int = 8000
    camera_index: int = 0
    camera_name: str = "local-camera"
    blur_kernel: int = 5
    threshold_mode: str = "otsu"
    invert: bool = False
    morph_kernel: int = 3
    morph_open: int = 1
    morph_close: int = 1
    canny_low: int = 50
    canny_high: int = 150
    min_area_ratio: float = 0.002
    max_objects: int = 8
    log_level: str = "INFO"
    calibration_dir: str = "data/calibration"
    output_dir: str = "data/output"

    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 1024 * 1024)

    def to_dict(self) -> dict:
        return asdict(self)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise VisionError(f"{name} must be a number. Received {raw!r}.", "invalid_setting") from exc


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise VisionError(f"{name} must be an integer. Received {raw!r}.", "invalid_setting") from exc


def load_settings(path: Path | None = None) -> UserSettings:
    """Load defaults, then ``.env``, then the optional operator JSON file."""

    load_dotenv(PROJECT_ROOT / ".env", override=False)
    settings = UserSettings(
        max_upload_mb=_env_float("MAX_UPLOAD_MB", 25.0),
        min_edge=_env_int("MIN_IMAGE_EDGE", 32),
        max_edge=_env_int("MAX_IMAGE_EDGE", 8000),
        camera_index=_env_int("CAMERA_INDEX", 0),
        camera_name=os.environ.get("CAMERA_NAME", "local-camera"),
        log_level=os.environ.get("LOG_LEVEL", "INFO"),
        calibration_dir=os.environ.get("CALIBRATION_DIR", "data/calibration"),
        output_dir=os.environ.get("OUTPUT_DIR", "data/output"),
    )
    file_path = path or USER_SETTINGS_PATH
    if file_path.exists():
        try:
            payload = json.loads(file_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise VisionError(
                f"Settings file {file_path.name} is not valid JSON.",
                "invalid_settings",
            ) from exc
        if not isinstance(payload, dict):
            raise VisionError("Settings file must contain a JSON object.", "invalid_settings")
        known = set(asdict(settings))
        for key, value in payload.items():
            if key in known:
                setattr(settings, key, value)
    if settings.min_edge < 8 or settings.max_edge <= settings.min_edge:
        raise VisionError(
            "Image size limits are inconsistent. The maximum edge must be larger than the minimum edge.",
            "invalid_settings",
        )
    if settings.max_upload_mb <= 0:
        raise VisionError("Maximum upload size must be greater than zero.", "invalid_settings")
    return settings


def save_settings(settings: UserSettings, path: Path | None = None) -> Path:
    file_path = path or USER_SETTINGS_PATH
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")
    logger.info("Saved operator settings to %s", file_path)
    return file_path


def configure_logging(level: str, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if root.handlers:
        return
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(output_dir / "inspection.log", encoding="utf-8"),
        ],
    )

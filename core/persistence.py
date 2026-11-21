"""JSON persistence for validated calibration profiles.

Invalid profiles are not written. Loading rebuilds the profile from the stored
reference points so a hand-edited scale cannot bypass validation.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from core.calibration import calibrate_fixed_table, calibrate_rectangle, calibrate_two_point
from core.errors import VisionError
from core.measurement_models import CalibrationProfile

logger = logging.getLogger(__name__)


def save_profile(profile: CalibrationProfile, path: Path) -> Path:
    if not profile.valid:
        raise VisionError(
            "The calibration did not pass validation, so it was not saved.",
            "invalid_calibration",
        )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")
    logger.info("Saved calibration profile %s", path)
    return path


def load_profile(path: Path) -> CalibrationProfile:
    path = Path(path)
    if not path.exists():
        raise VisionError(f"No calibration file was found at {path}.", "missing_calibration")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise VisionError(
            f"{path.name} is not valid JSON. Save a new calibration profile.",
            "invalid_calibration",
        ) from exc
    if not isinstance(payload, dict):
        raise VisionError("A calibration file must contain a JSON object.", "invalid_calibration")
    method = payload.get("method")
    image_size = None
    if payload.get("image_width") and payload.get("image_height"):
        image_size = (int(payload["image_width"]), int(payload["image_height"]))
    timestamp = payload.get("timestamp")
    camera_id = payload.get("camera_id")
    source = str(payload.get("source") or "loaded-profile")
    try:
        if method == "two_point":
            points = payload.get("reference_points") or []
            profile = calibrate_two_point(
                points[0],
                points[1],
                float(payload.get("reference_length_cm")),
                camera_id=camera_id,
                source=source,
                image_size=image_size,
                timestamp=timestamp,
                exclude_reference_object=payload.get("exclude_reference_object") is True,
            )
        elif method in {"rectangle", "fixed_table", "aruco"}:
            profile = calibrate_rectangle(
                payload.get("reference_points") or [],
                float(payload.get("reference_width_cm")),
                float(payload.get("reference_height_cm")),
                method=method,
                camera_id=camera_id,
                source=source,
                image_size=image_size,
                timestamp=timestamp,
                enforce_image_order=method != "aruco",
            )
        else:
            raise VisionError(
                f"Calibration method {method!r} is not supported.",
                "invalid_calibration",
            )
    except (TypeError, ValueError, IndexError, KeyError) as exc:
        raise VisionError(
            "The calibration file is missing reference points or dimensions.",
            "invalid_calibration",
        ) from exc
    if not profile.valid:
        logger.warning("Loaded calibration failed revalidation: %s", profile.validation_messages)
    return profile

"""Image loading, colour conversion, orientation, and size checks.

OpenCV processing uses BGR. Streamlit display uses RGB. Phone photographs are
transposed with the EXIF orientation tag before either conversion.
"""

from __future__ import annotations

import logging
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from core.errors import VisionError

logger = logging.getLogger(__name__)

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}
ALLOWED_PIL_FORMATS = {"PNG", "JPEG"}
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".m4v", ".avi", ".mov", ".mkv"}


def load_image_bytes(
    payload: bytes,
    filename: str,
    *,
    max_bytes: int,
    min_edge: int = 32,
    max_edge: int = 8000,
) -> np.ndarray:
    """Decode PNG or JPEG bytes into a BGR image with EXIF orientation applied."""

    if payload is None or len(payload) == 0:
        raise VisionError("The image file is empty.", "empty_image")
    if len(payload) > max_bytes:
        raise VisionError(
            f"The file is {len(payload) / (1024 * 1024):.1f} MB, above the {max_bytes / (1024 * 1024):.0f} MB limit.",
            "file_too_large",
        )
    extension = Path(filename or "").suffix.lower()
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        raise VisionError(
            "Only PNG, JPG, and JPEG photographs can be inspected. Convert the file and upload it again.",
            "unsupported_format",
        )
    try:
        with Image.open(BytesIO(payload)) as raw:
            raw.load()
            if raw.format not in ALLOWED_PIL_FORMATS:
                raise VisionError(
                    f"The file contents are {raw.format or 'unknown'}, not a PNG or JPEG image.",
                    "unsupported_format",
                )
            transposed = ImageOps.exif_transpose(raw)
            rgb = transposed.convert("RGB")
    except VisionError:
        raise
    except UnidentifiedImageError as exc:
        raise VisionError(
            "The file could not be read as a PNG or JPEG image.",
            "invalid_image",
        ) from exc
    except OSError as exc:
        raise VisionError("The image file is damaged or incomplete.", "invalid_image") from exc
    array = np.asarray(rgb)
    if array.size == 0 or array.ndim != 3:
        raise VisionError("The image has no pixels.", "empty_image")
    bgr = cv2.cvtColor(array, cv2.COLOR_RGB2BGR)
    return validate_image(bgr, min_edge=min_edge, max_edge=max_edge)


def validate_image(image: np.ndarray, *, min_edge: int = 32, max_edge: int = 8000) -> np.ndarray:
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise VisionError("The image is empty.", "empty_image")
    if image.ndim != 3 or image.shape[2] != 3:
        raise VisionError("The inspection image must be a three-channel colour image.", "invalid_image")
    if image.dtype != np.uint8:
        raise VisionError("The image must be 8-bit colour.", "invalid_image")
    if not np.isfinite(image).all():
        raise VisionError("The image contains invalid pixel values.", "invalid_image")
    height, width = image.shape[:2]
    if min(height, width) < min_edge:
        raise VisionError(
            f"The image is {width}×{height}. Both sides must be at least {min_edge} pixels.",
            "image_too_small",
        )
    if max(height, width) > max_edge:
        raise VisionError(
            f"The image is {width}×{height}. Reduce it so the long side is at most {max_edge} pixels.",
            "image_too_large",
        )
    return image


def bgr_to_rgb(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def rgb_to_bgr(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_RGB2BGR)


def ensure_bgr(image: np.ndarray) -> np.ndarray:
    """Accept a BGR ndarray already checked by the capture path."""

    return validate_image(image)


def write_png(image: np.ndarray, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ok = cv2.imwrite(str(path), image)
    if not ok:
        raise VisionError(f"Could not write the image to {path.name}.", "write_failed")
    logger.info("Wrote %s", path)
    return path


def encode_png(image: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise VisionError("Could not encode the annotated image.", "write_failed")
    return encoded.tobytes()

"""Deterministic inspection images.

Pixel dimensions below are the inclusive spans of the filled shape before
contour tracing. OpenCV's contour is typically one pixel inside that span,
so image tests use the tolerances named in each test rather than exact equality.
"""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

from core.measurement_models import SegmentationParams


def crisp_params(**overrides) -> SegmentationParams:
    values = dict(blur_kernel=1, morph_kernel=1, morph_open=0, morph_close=0, min_area_ratio=0.001, max_objects=8)
    values.update(overrides)
    return SegmentationParams(**values)


def white(height: int, width: int, value: int = 245) -> np.ndarray:
    return np.full((height, width, 3), value, dtype=np.uint8)


def rectangle_scene() -> tuple[np.ndarray, dict[str, int]]:
    """Black 200×100 rectangle on a light field. Inclusive pixel span is exact."""

    image = white(300, 400)
    cv2.rectangle(image, (80, 60), (279, 159), (10, 10, 10), thickness=-1)
    truth = {"x": 80, "y": 60, "width": 200, "height": 100}
    return image, truth


def separate_reference_scene() -> np.ndarray:
    """A 320 px reference edge beside a smaller 240 by 120 px object."""
    image = white(420, 700, 35)
    cv2.rectangle(image, (30, 50), (350, 220), (225, 225, 225), cv2.FILLED)
    cv2.rectangle(image, (405, 120), (645, 240), (225, 225, 225), cv2.FILLED)
    return image


def circle_scene(radius: int = 60) -> tuple[np.ndarray, dict[str, float]]:
    image = white(300, 300)
    cv2.circle(image, (150, 150), radius, (10, 10, 10), thickness=-1)
    return image, {
        "radius": float(radius),
        "area": math.pi * radius * radius,
        "perimeter": 2.0 * math.pi * radius,
    }


def rotated_rectangle_scene(angle_deg: float = 25.0) -> tuple[np.ndarray, dict[str, float]]:
    """Filled rectangle whose long side lies at ``angle_deg`` in image coordinates."""

    image = white(400, 400)
    long_side, short_side = 160.0, 64.0
    center = (200.0, 200.0)
    corners = _rotated_corners(center, long_side, short_side, angle_deg)
    cv2.fillPoly(image, [np.int32(np.round(corners))], (10, 10, 10))
    return image, {
        "angle_deg": angle_deg,
        "length": long_side,
        "width": short_side,
    }


def flat_shirt() -> np.ndarray:
    """Dark flat-lay silhouette: sleeves, torso, and a narrower hem.

    The outer width is the sleeve span. Chest is the torso span and must not
    be replaced by that outer width.
    """

    image = white(360, 420)
    image[80:300, 150:270] = (12, 12, 12)
    image[80:130, 50:370] = (12, 12, 12)
    image[270:300, 150:170] = (245, 245, 245)
    image[270:300, 250:270] = (245, 245, 245)
    return image


def shirt_with_visible_joins(*, long_sleeves: bool = False, missing_right_cuff: bool = False,
                             smooth_shoulders: bool = False, asymmetric_sleeves: bool = False) -> np.ndarray:
    image = white(400, 450)
    left_sleeve = [(148, 149), (111, 168), (87, 135)]
    right_sleeve = [(363, 135), (339, 168), (302, 149)]
    if asymmetric_sleeves:
        right_sleeve = [(370, 156), (338, 179), (302, 149)]
    if long_sleeves:
        left_sleeve = [(148, 151), (96, 258), (66, 240)]
        right_sleeve = [(384, 239), (354, 257), (297, 153)]
    if missing_right_cuff:
        right_sleeve = [(384, 239), (297, 153)]
    outline = np.array([
        *([] if smooth_shoulders else [(150, 82)]),
        (195, 74), (210, 97), (240, 97), (255, 74),
        *([] if smooth_shoulders else [(300, 82)]),
        *right_sleeve, (297, 206), (286, 267), (297, 338),
        (153, 338), (163, 267), (153, 206), *left_sleeve,
    ], dtype=np.int32)
    cv2.fillPoly(image, [outline], (12, 12, 12))
    return image


def clipped_scene() -> np.ndarray:
    image = white(200, 240)
    cv2.rectangle(image, (0, 40), (80, 140), (10, 10, 10), thickness=-1)
    return image


def many_objects_scene(count: int = 10) -> np.ndarray:
    image = white(360, 480)
    for index in range(count):
        column = index % 5
        row = index // 5
        x = 30 + column * 90
        y = 40 + row * 140
        cv2.rectangle(image, (x, y), (x + 36, y + 36), (10, 10, 10), thickness=-1)
    return image


def low_contrast_scene() -> np.ndarray:
    return np.full((180, 220, 3), 140, dtype=np.uint8)


def perspective_scene() -> tuple[np.ndarray, np.ndarray, dict[str, float]]:
    """Warp a known plane, then ask calibration to rectify it back.

    The plane is 200×100 px standing for 20 cm × 10 cm. The object occupies
    x=40..139 and y=20..69. Physical size uses the corner span (199 and 99),
    which is the span ``getPerspectiveTransform`` actually maps.
    """

    plane_h, plane_w = 100, 200
    plane = np.full((plane_h, plane_w, 3), 240, dtype=np.uint8)
    cv2.rectangle(plane, (40, 20), (139, 69), (15, 15, 15), thickness=-1)
    src = np.array(
        [[0, 0], [plane_w - 1, 0], [plane_w - 1, plane_h - 1], [0, plane_h - 1]],
        dtype=np.float32,
    )
    dst = np.array([[90, 40], [360, 70], [330, 230], [60, 210]], dtype=np.float32)
    canvas = np.full((280, 420, 3), 240, dtype=np.uint8)
    homography = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(plane, homography, (420, 280), borderValue=(240, 240, 240))
    truth = {
        "width_cm": 20.0,
        "height_cm": 10.0,
        "object_length_cm": (139 - 40) / float(plane_w - 1) * 20.0,
        "object_width_cm": (69 - 20) / float(plane_h - 1) * 10.0,
    }
    return warped, dst, truth


def _rotated_corners(center, long_side, short_side, angle_deg):
    theta = math.radians(angle_deg)
    ux, uy = math.cos(theta), math.sin(theta)
    vx, vy = -math.sin(theta), math.cos(theta)
    hl, hs = long_side / 2.0, short_side / 2.0
    cx, cy = center
    return [
        (cx + sx * hl * ux + sy * hs * vx, cy + sx * hl * uy + sy * hs * vy)
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
    ]


def write_samples(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    rectangle, _truth = rectangle_scene()
    circle, _circle = circle_scene()
    rotated, _rotated = rotated_rectangle_scene()
    warped, _corners, _truth = perspective_scene()
    scenes = {
        "synthetic_rectangle.png": rectangle,
        "synthetic_circle.png": circle,
        "synthetic_rotated_rectangle.png": rotated,
        "synthetic_perspective.png": warped,
        "synthetic_flat_shirt.png": flat_shirt(),
        "synthetic_clipped.png": clipped_scene(),
        "synthetic_low_contrast.png": low_contrast_scene(),
        "synthetic_many_objects.png": many_objects_scene(),
    }
    written = []
    for name, image in scenes.items():
        path = folder / name
        if not cv2.imwrite(str(path), image):
            raise RuntimeError(f"Could not write {path}")
        written.append(path)
    return written

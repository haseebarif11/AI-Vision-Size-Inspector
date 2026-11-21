"""Planar geometry on contours and point pairs.

Angles use image coordinates: 0 degrees points to the right, and positive
angles run clockwise because the y axis points downward. Nothing in this
module infers thickness, volume, or depth.
"""

from __future__ import annotations

import math
from typing import Sequence

import cv2
import numpy as np

from core.errors import VisionError

Point = tuple[float, float]


def euclidean(p1: Sequence[float], p2: Sequence[float]) -> float:
    if len(p1) != 2 or len(p2) != 2:
        raise VisionError("A point must contain x and y.", "invalid_point")
    if not all(math.isfinite(float(v)) for v in (*p1, *p2)):
        raise VisionError("Point coordinates must be finite numbers.", "invalid_point")
    return float(math.hypot(float(p2[0]) - float(p1[0]), float(p2[1]) - float(p1[1])))


def polygon_area(points: np.ndarray) -> float:
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    if len(pts) < 3:
        return 0.0
    x = pts[:, 0]
    y = pts[:, 1]
    return float(abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) * 0.5)


def contour_of(points: Sequence[Sequence[float]]) -> np.ndarray:
    array = np.asarray(points, dtype=np.float32).reshape(-1, 1, 2)
    if len(array) < 3:
        raise VisionError("A contour needs at least three points.", "invalid_contour")
    if not np.isfinite(array).all():
        raise VisionError("Contour coordinates must be finite numbers.", "invalid_contour")
    return array


def axis_aligned_box(contour: np.ndarray) -> tuple[int, int, int, int]:
    """Inclusive pixel box from OpenCV. A vertex span of N becomes N+1.

    Rotated-box edge length is the geometric side and does not add that pixel.
    """

    x, y, w, h = cv2.boundingRect(np.asarray(contour, dtype=np.float32))
    return int(x), int(y), int(w), int(h)


def rotated_box(contour: np.ndarray) -> tuple[tuple[float, float], tuple[float, float], float, np.ndarray]:
    """Return center, (length, width), clockwise angle, and four corners.

    Length is the longer side. The angle is the direction of that side,
    folded into (-90, 90].
    """

    rect = cv2.minAreaRect(np.asarray(contour, dtype=np.float32))
    corners = cv2.boxPoints(rect)
    length, width, angle = _long_side(corners)
    center = (float(rect[0][0]), float(rect[0][1]))
    return center, (length, width), angle, corners


def four_sided_outline(contour: np.ndarray) -> np.ndarray | None:
    """Keep four fitted corners when they closely follow the detected silhouette."""
    outline = cv2.approxPolyDP(contour, 0.008 * perimeter(contour), True)
    if len(outline) != 4 or not cv2.isContourConvex(outline):
        return None
    outline_area = area(outline)
    if outline_area <= 0 or abs(area(contour) / outline_area - 1) > 0.03:
        return None
    return outline.reshape(4, 2)


def _long_side(corners: np.ndarray) -> tuple[float, float, float]:
    edges = []
    for index in range(4):
        start = corners[index]
        end = corners[(index + 1) % 4]
        length = float(math.hypot(end[0] - start[0], end[1] - start[1]))
        angle = math.degrees(math.atan2(float(end[1] - start[1]), float(end[0] - start[0])))
        edges.append((length, angle))
    edges.sort(key=lambda item: item[0], reverse=True)
    long_length, long_angle = edges[0]
    short_length = edges[2][0] if len(edges) > 2 else edges[-1][0]
    # Adjacent edges are the two unique side lengths. After sorting, index 0
    # and index 2 are the two long copies of the longer side's length... 
    # box points repeat two long and two short edges. Sorted: long, long, short, short.
    short_length = edges[2][0]
    return long_length, short_length, normalize_angle(long_angle)


def normalize_angle(angle: float) -> float:
    """Fold a direction into (-90, 90] so opposite edges share one orientation."""

    value = float(angle)
    while value <= -90.0:
        value += 180.0
    while value > 90.0:
        value -= 180.0
    if abs(value + 90.0) < 1e-6:
        return 90.0
    return value


def centroid(contour: np.ndarray) -> tuple[float, float]:
    moments = cv2.moments(np.asarray(contour, dtype=np.float32))
    if abs(moments["m00"]) < 1e-9:
        pts = np.asarray(contour, dtype=np.float64).reshape(-1, 2)
        return float(pts[:, 0].mean()), float(pts[:, 1].mean())
    return float(moments["m10"] / moments["m00"]), float(moments["m01"] / moments["m00"])


def perimeter(contour: np.ndarray) -> float:
    return float(cv2.arcLength(np.asarray(contour, dtype=np.float32), True))


def area(contour: np.ndarray) -> float:
    return float(cv2.contourArea(np.asarray(contour, dtype=np.float32)))


def shape_descriptors(contour: np.ndarray) -> dict[str, float | None]:
    contour_area = area(contour)
    contour_perimeter = perimeter(contour)
    _center, (length, width), _angle, _corners = rotated_box(contour)
    _x, _y, bw, bh = axis_aligned_box(contour)
    hull = cv2.convexHull(np.asarray(contour, dtype=np.float32))
    hull_area = float(cv2.contourArea(hull))
    circularity = None
    if contour_perimeter > 1e-6:
        circularity = float(4.0 * math.pi * contour_area / (contour_perimeter ** 2))
    solidity = float(contour_area / hull_area) if hull_area > 1e-6 else None
    extent = float(contour_area / (bw * bh)) if bw > 0 and bh > 0 else None
    rect_area = length * width
    rectangularity = float(contour_area / rect_area) if rect_area > 1e-6 else None
    aspect = float(length / width) if width > 1e-6 else None
    diameter = float(math.sqrt(4.0 * contour_area / math.pi)) if contour_area > 0 else None
    return {
        "circularity": circularity,
        "solidity": solidity,
        "extent": extent,
        "rectangularity": rectangularity,
        "aspect_ratio": aspect,
        "equivalent_diameter_px": diameter,
    }


def map_points(points: Sequence[Sequence[float]], homography: np.ndarray) -> np.ndarray:
    pts = np.asarray(points, dtype=np.float32).reshape(-1, 1, 2)
    if not np.isfinite(pts).all():
        raise VisionError("Cannot map non-finite points.", "invalid_point")
    mapped = cv2.perspectiveTransform(pts, np.asarray(homography, dtype=np.float64))
    if mapped is None or not np.isfinite(mapped).all():
        raise VisionError("The perspective transform produced invalid coordinates.", "invalid_calibration")
    return mapped.reshape(-1, 2)


def touches_image_border(mask: np.ndarray, margin: int = 1) -> bool:
    if mask is None or mask.size == 0:
        return False
    band = max(1, int(margin))
    foreground = mask > 0
    return bool(
        foreground[:band, :].any()
        or foreground[-band:, :].any()
        or foreground[:, :band].any()
        or foreground[:, -band:].any()
    )

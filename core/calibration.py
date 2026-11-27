"""Reference-scale calibration for a flat inspection plane.

Three operator methods are supported, plus ArUco when this OpenCV build
includes the contrib/aruco module that ships with current opencv-python:

* two-point scale, valid only when perspective is negligible
* a known rectangle, rectified with a homography
* a fixed-table profile, which is the rectangle method persisted for a
  camera that stays fixed relative to the table

Centimetre conversion is refused when ``valid`` is false.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Sequence

import cv2
import numpy as np

from core.errors import VisionError
from core.geometry import euclidean, polygon_area
from core.measurement_models import CalibrationProfile

logger = logging.getLogger(__name__)

MAX_RECTIFIED_EDGE = 2000
HOMOGRAPHY_ERROR_PX = 1.5
MAX_CONDITION = 1e7

Point = tuple[float, float]


def calibrate_two_point(
    p1: Sequence[float],
    p2: Sequence[float],
    distance_cm: float,
    *,
    camera_id: str | None = None,
    source: str = "manual-two-point",
    image_size: tuple[int, int] | None = None,
    timestamp: str | None = None,
    exclude_reference_object: bool = False,
) -> CalibrationProfile:
    """Scale from one known length. Perspective is not corrected."""

    messages: list[str] = []
    valid = True
    pixels_per_cm: float | None = None
    points = _two_points(p1, p2, messages)
    if points is None:
        valid = False
    elif image_size is not None and any(
        not (0 <= x < image_size[0] and 0 <= y < image_size[1]) for x, y in points
    ):
        valid = False
        messages.append("Both reference points must be inside the captured image.")
    length = _positive("Reference length", distance_cm, messages)
    if length is None:
        valid = False
    if valid and points is not None and length is not None:
        pixel_length = euclidean(points[0], points[1])
        if not math.isfinite(pixel_length) or pixel_length < 2.0:
            valid = False
            messages.append(
                "The two reference points are too close together. Click the ends of a longer known length."
            )
        else:
            scale = pixel_length / length
            if math.isfinite(scale) and scale > 0:
                pixels_per_cm = scale
                messages.append(
                    "Two-point scale is valid only where the reference and the object are on a fronto-parallel plane. Perspective was not corrected."
                )
            else:
                valid = False
                messages.append("The reference length is outside the supported range for this pixel span.")
    width = image_size[0] if image_size else None
    height = image_size[1] if image_size else None
    profile = _profile(
        method="two_point",
        valid=valid,
        pixels_per_cm=pixels_per_cm,
        homography=None,
        output_size=None,
        reference_width_cm=None,
        reference_height_cm=None,
        reference_length_cm=length,
        reference_points=points or [],
        camera_id=camera_id,
        source=source,
        messages=messages,
        image_width=width,
        image_height=height,
        perspective_corrected=False,
        timestamp=timestamp,
        notes="Manual two-point reference.",
    )
    profile.exclude_reference_object = exclude_reference_object
    logger.info("Two-point calibration valid=%s ppc=%s", profile.valid, profile.pixels_per_cm)
    return profile


def calibrate_rectangle(
    corners: Sequence[Sequence[float]],
    width_cm: float,
    height_cm: float,
    *,
    method: str = "rectangle",
    camera_id: str | None = None,
    source: str = "known-rectangle",
    image_size: tuple[int, int] | None = None,
    timestamp: str | None = None,
    enforce_image_order: bool = True,
) -> CalibrationProfile:
    """Build a homography from four coplanar corners onto a known rectangle.

    ``corners`` are top-left, top-right, bottom-right, bottom-left when
    ``enforce_image_order`` is true. ArUco passes detector order instead,
    because a rotated marker's own top-left is not the image top-left.
    """

    if method not in {"rectangle", "fixed_table", "aruco"}:
        raise VisionError(f"Unknown rectangle calibration method {method!r}.", "invalid_calibration")
    messages: list[str] = []
    parsed = _parse_corners(corners, messages)
    width = _positive("Reference width", width_cm, messages)
    height = _positive("Reference height", height_cm, messages)
    if parsed is None or width is None or height is None:
        return _invalid_rectangle(method, messages, corners, width, height, camera_id, source, image_size, timestamp)

    if not _is_convex(parsed):
        messages.append(
            "The four corners are degenerate, crossed, or not convex. Place the reference flat on the inspection plane and click a proper quadrilateral."
        )
        return _invalid_rectangle(method, messages, corners, width, height, camera_id, source, image_size, timestamp)

    if enforce_image_order and not _matches_canonical_order(parsed):
        messages.append(
            "Corner order is incorrect. Click top-left, top-right, bottom-right, then bottom-left. The points were not reordered automatically."
        )
        return _invalid_rectangle(method, messages, corners, width, height, camera_id, source, image_size, timestamp)

    if _nearly_collinear(parsed):
        messages.append(
            "The reference points are nearly collinear, so they do not define a stable inspection plane. This can happen when the reference is folded or out of plane."
        )
        return _invalid_rectangle(method, messages, corners, width, height, camera_id, source, image_size, timestamp)

    ppc = _suggest_pixels_per_cm(parsed, width, height)
    ppc = min(ppc, (MAX_RECTIFIED_EDGE - 1) / max(width, height))
    span_w, span_h = width * ppc, height * ppc
    out_w, out_h = math.ceil(span_w) + 1, math.ceil(span_h) + 1
    destination = np.array(
        [[0, 0], [span_w, 0], [span_w, span_h], [0, span_h]],
        dtype=np.float32,
    )
    homography = cv2.getPerspectiveTransform(parsed.astype(np.float32), destination)
    if not _homography_ok(homography, parsed, destination):
        messages.append(
            "The image-to-plane transform is invalid or poorly conditioned. Check that the reference is flat, fully visible, and not extremely skewed."
        )
        return _invalid_rectangle(method, messages, corners, width, height, camera_id, source, image_size, timestamp)

    messages.append(
        "Perspective was rectified onto the reference rectangle. Scale is pixels per centimetre on that rectified plane."
    )
    if method == "fixed_table":
        messages.append("Fixed-table profile applies only while the camera and table stay in this calibrated pose.")
    if method == "aruco":
        messages.append("ArUco corners define the marker plane. The printed marker size must be the black outer square, in centimetres.")

    profile = _profile(
        method=method,
        valid=True,
        pixels_per_cm=float(ppc),
        homography=homography.astype(float).tolist(),
        output_size=(out_w, out_h),
        reference_width_cm=width,
        reference_height_cm=height,
        reference_length_cm=None,
        reference_points=[(float(p[0]), float(p[1])) for p in parsed],
        camera_id=camera_id,
        source=source,
        messages=messages,
        image_width=image_size[0] if image_size else None,
        image_height=image_size[1] if image_size else None,
        perspective_corrected=True,
        timestamp=timestamp,
        notes=f"{method} reference {width:.4g} cm by {height:.4g} cm.",
    )
    if method == "aruco" and image_size is not None:
        # Cover the quiet zone on the printable marker as well as its black square.
        margin = 0.16 * min(span_w, span_h)
        printed = np.array([[-margin, -margin], [span_w + margin, -margin],
                            [span_w + margin, span_h + margin], [-margin, span_h + margin]], dtype=np.float64)
        exclusion = cv2.perspectiveTransform(printed.reshape(-1, 1, 2), np.linalg.inv(homography)).reshape(-1, 2)
        if not _extend_to_frame(profile, exclusion):
            messages.append("The marker pose cannot rectify the full frame. Move the camera closer to overhead.")
            return _invalid_rectangle(method, messages, corners, width, height, camera_id, source, image_size, timestamp)
    return profile


def calibrate_fixed_table(
    corners: Sequence[Sequence[float]],
    width_cm: float,
    height_cm: float,
    *,
    camera_id: str | None = None,
    source: str = "fixed-table",
    image_size: tuple[int, int] | None = None,
    timestamp: str | None = None,
) -> CalibrationProfile:
    return calibrate_rectangle(
        corners,
        width_cm,
        height_cm,
        method="fixed_table",
        camera_id=camera_id,
        source=source,
        image_size=image_size,
        timestamp=timestamp,
        enforce_image_order=True,
    )


def calibrate_grid(
    image: np.ndarray,
    grid_columns: int,
    grid_rows: int,
    spacing_cm: float,
    *,
    camera_id: str | None = None,
    source: str = "calibration-grid",
    max_residual_px: float = 2.0,
) -> CalibrationProfile:
    """Calibrate a flat plane from a detected inner-corner chessboard grid.

    The configured rows and columns are inner intersections, not printed
    squares. All detected correspondences contribute to the homography and
    their residual is checked before centimetres are enabled.
    """
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise VisionError("There is no image to search for a calibration grid.", "empty_image")
    size = (int(image.shape[1]), int(image.shape[0]))
    method = "grid"
    invalid = lambda message: _profile(
        method=method, valid=False, pixels_per_cm=None, homography=None,
        output_size=None, reference_width_cm=None, reference_height_cm=None,
        reference_length_cm=None, reference_points=[], camera_id=camera_id,
        source=source, messages=[message], image_width=size[0], image_height=size[1],
        perspective_corrected=False, timestamp=None, notes="Grid calibration rejected.",
    )
    if isinstance(grid_columns, bool) or isinstance(grid_rows, bool) or grid_columns < 2 or grid_rows < 2:
        return invalid("A usable grid needs at least 2 inner intersections in each direction.")
    spacing = _positive("Grid spacing", spacing_cm, [])
    if spacing is None or not math.isfinite(float(max_residual_px)) or max_residual_px <= 0:
        return invalid("Grid spacing and residual threshold must be positive finite values.")
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    pattern = (int(grid_columns), int(grid_rows))
    flags = cv2.CALIB_CB_ADAPTIVE_THRESH | cv2.CALIB_CB_NORMALIZE_IMAGE
    found, corners = cv2.findChessboardCorners(gray, pattern, flags)
    if not found or corners is None or len(corners) != grid_columns * grid_rows:
        return invalid(f"Could not unambiguously detect all {grid_columns * grid_rows} configured grid intersections.")
    refined = cv2.cornerSubPix(
        gray, corners.astype(np.float32), (5, 5), (-1, -1),
        (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 40, 0.001),
    ).reshape(-1, 2)
    rows, cols = np.mgrid[0:grid_rows, 0:grid_columns]
    horizontal = np.linalg.norm(np.diff(refined.reshape(grid_rows, grid_columns, 2), axis=1), axis=2)
    vertical = np.linalg.norm(np.diff(refined.reshape(grid_rows, grid_columns, 2), axis=0), axis=2)
    observed_spacing = float(np.median(np.concatenate([horizontal.ravel(), vertical.ravel()])))
    if not math.isfinite(observed_spacing) or observed_spacing < 2:
        return invalid("Detected grid spacing is too small or degenerate for a stable calibration.")
    ppc = observed_spacing / float(spacing)
    out_w = int(round((grid_columns - 1) * float(spacing) * ppc)) + 1
    out_h = int(round((grid_rows - 1) * float(spacing) * ppc)) + 1
    scale = min(1.0, MAX_RECTIFIED_EDGE / float(max(out_w, out_h)))
    ppc *= scale
    out_w = int(round((grid_columns - 1) * float(spacing) * ppc)) + 1
    out_h = int(round((grid_rows - 1) * float(spacing) * ppc)) + 1
    dst = np.column_stack((cols.ravel() * float(spacing) * ppc,
                           rows.ravel() * float(spacing) * ppc)).astype(np.float32)
    homography, inliers = cv2.findHomography(refined.astype(np.float32), dst, method=0)
    src = refined.astype(np.float32)
    if homography is None or inliers is None or not _homography_ok(homography, src, dst):
        return invalid("Grid correspondences do not define a stable planar transform.")
    mapped = cv2.perspectiveTransform(src.reshape(-1, 1, 2), homography).reshape(-1, 2)
    errors = np.linalg.norm(mapped - dst, axis=1)
    residual = float(np.sqrt(np.mean(errors ** 2)))
    if not math.isfinite(residual) or residual > float(max_residual_px):
        return invalid(f"Grid transform residual {residual:.3f} px exceeds the configured {max_residual_px:.3f} px limit.")
    border = np.array([refined[0], refined[grid_columns - 1], refined[-1], refined[-grid_columns]], dtype=np.float32)
    width_cm = (grid_columns - 1) * float(spacing)
    height_cm = (grid_rows - 1) * float(spacing)
    profile = _profile(
        method=method, valid=True, pixels_per_cm=float(ppc),
        homography=homography.astype(float).tolist(), output_size=(out_w, out_h),
        reference_width_cm=width_cm, reference_height_cm=height_cm,
        reference_length_cm=None, reference_points=[(float(p[0]), float(p[1])) for p in border],
        camera_id=camera_id, source=source,
        messages=[f"Detected {len(refined)} grid intersections; RMS correspondence residual {residual:.3f} px."],
        image_width=size[0], image_height=size[1], perspective_corrected=True,
        timestamp=None, notes=f"Chessboard grid {grid_columns}×{grid_rows} inner intersections at {spacing:g} cm spacing; RMS residual {residual:.3f} px.",
    )
    step = float(spacing) * ppc
    # The printed pattern extends one square beyond the outer inner intersections.
    printed = np.array([[-step, -step], [grid_columns * step, -step],
                        [grid_columns * step, grid_rows * step], [-step, grid_rows * step]], dtype=np.float64)
    exclusion = cv2.perspectiveTransform(printed.reshape(-1, 1, 2), np.linalg.inv(homography)).reshape(-1, 2)
    if not _extend_to_frame(profile, exclusion):
        return invalid("The grid pose cannot rectify the full frame. Move the camera closer to overhead.")
    return profile


def _extend_to_frame(profile: CalibrationProfile, exclusion: np.ndarray) -> bool:
    """Translate and size the rectified canvas to include the reference and the object beside it."""
    width, height = profile.image_width, profile.image_height
    corners = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float64)
    matrix = np.asarray(profile.homography, dtype=np.float64)
    depths = corners @ matrix[2, :2] + matrix[2, 2]
    # A vanishing line through (or very near) the image gives an unbounded projection.
    if np.any(depths * depths[0] <= 0) or np.min(np.abs(depths)) < 0.05 * np.max(np.abs(depths)):
        return False
    mapped = cv2.perspectiveTransform(corners.reshape(-1, 1, 2), matrix).reshape(-1, 2)
    low, high = mapped.min(axis=0), mapped.max(axis=0)
    span = high - low
    if not np.isfinite(span).all() or np.min(span) < 2:
        return False
    scale = min(1.0, (MAX_RECTIFIED_EDGE - 1) / float(span.max()))
    translate = np.array([[scale, 0, -low[0] * scale], [0, scale, -low[1] * scale], [0, 0, 1]])
    profile.homography = (translate @ matrix).tolist()
    profile.output_size = tuple(int(math.ceil(edge)) + 1 for edge in span * scale)
    profile.pixels_per_cm *= scale
    profile.reference_exclusion_points = [(float(x), float(y)) for x, y in exclusion]
    return True


def aruco_available() -> bool:
    return hasattr(cv2, "aruco")


def calibrate_aruco(
    image: np.ndarray,
    marker_size_cm: float,
    *,
    marker_id: int | None = None,
    dictionary_name: str = "DICT_4X4_50",
    camera_id: str | None = None,
    source: str = "aruco",
) -> CalibrationProfile:
    """Detect one ArUco marker and calibrate from its known printed size."""

    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise VisionError("There is no image to search for an ArUco marker.", "empty_image")
    if not aruco_available():
        raise VisionError(
            "This OpenCV build does not include ArUco detection. Use two-point, rectangle, or fixed-table calibration.",
            "aruco_unavailable",
        )
    length = marker_size_cm
    if not isinstance(length, (int, float)) or isinstance(length, bool) or not math.isfinite(float(length)) or float(length) <= 0:
        return _invalid_rectangle(
            "aruco",
            ["Printed marker size must be a finite length greater than zero, in centimetres."],
            [],
            None,
            None,
            camera_id,
            source,
            (int(image.shape[1]), int(image.shape[0])),
            None,
        )
    dictionary = _dictionary(dictionary_name)
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    corners, ids = _detect_markers(gray, dictionary)
    if corners is None or ids is None or len(ids) == 0:
        return _invalid_rectangle(
            "aruco",
            [
                f"No {dictionary_name} marker was detected. Print that dictionary, keep a white quiet zone, and enter the real printed size."
            ],
            [],
            float(length),
            float(length),
            camera_id,
            source,
            (int(image.shape[1]), int(image.shape[0])),
            None,
        )
    flat_ids = [int(item) for item in np.asarray(ids).reshape(-1)]
    chosen = 0
    if marker_id is not None:
        if int(marker_id) not in flat_ids:
            return _invalid_rectangle(
                "aruco",
                [f"Marker id {int(marker_id)} was not in the detected ids {flat_ids}."],
                [],
                float(length),
                float(length),
                camera_id,
                source,
                (int(image.shape[1]), int(image.shape[0])),
                None,
            )
        chosen = flat_ids.index(int(marker_id))
    marker_corners = np.asarray(corners[chosen], dtype=np.float32).reshape(4, 2)
    edges = np.linalg.norm(np.roll(marker_corners, -1, axis=0) - marker_corners, axis=1)
    if not np.isfinite(edges).all() or float(edges.min()) < 20.0:
        return _invalid_rectangle("aruco", ["The detected marker is too small for stable calibration (each edge must span at least 20 image pixels). Move closer or use a larger printed marker."],
                                  marker_corners, float(length), float(length), camera_id, source,
                                  (int(image.shape[1]), int(image.shape[0])), None)
    if float(edges.max() / edges.min()) > 8.0:
        return _invalid_rectangle("aruco", ["The marker is too skewed or distorted for a trustworthy plane transform. Reposition the overhead camera and capture again."],
                                  marker_corners, float(length), float(length), camera_id, source,
                                  (int(image.shape[1]), int(image.shape[0])), None)
    profile = calibrate_rectangle(
        marker_corners,
        float(length),
        float(length),
        method="aruco",
        camera_id=camera_id,
        source=source,
        image_size=(int(image.shape[1]), int(image.shape[0])),
        enforce_image_order=False,
    )
    profile.notes = (f"ArUco {dictionary_name} id {flat_ids[chosen]}, printed size {float(length):.4g} cm. "
                     "Rectification assumes the marker and garment lie on the same flat plane; fabric folds and depth are not corrected.")
    if profile.valid:
        profile.validation_messages.append(profile.notes)
    return profile


def rectify(image: np.ndarray, profile: CalibrationProfile) -> np.ndarray:
    """Warp ``image`` onto the calibrated plane. Two-point profiles return a copy."""

    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise VisionError("There is no image to rectify.", "empty_image")
    if not profile.valid:
        raise VisionError(
            "Calibration is invalid, so the image was not rectified and centimetres will not be reported.",
            "invalid_calibration",
        )
    if profile.homography is None or profile.output_size is None:
        return image.copy()
    if profile.image_width and profile.image_height:
        height, width = image.shape[:2]
        if width != profile.image_width or height != profile.image_height:
            raise VisionError(
                f"This calibration was built for a {profile.image_width}×{profile.image_height} frame. "
                f"The current frame is {width}×{height}. Recalibrate at this resolution.",
                "calibration_resolution_mismatch",
            )
    matrix = np.asarray(profile.homography, dtype=np.float64)
    out_w, out_h = profile.output_size
    warped = cv2.warpPerspective(image, matrix, (int(out_w), int(out_h)), borderMode=cv2.BORDER_REPLICATE)
    return warped


def _profile(
    *,
    method: str,
    valid: bool,
    pixels_per_cm: float | None,
    homography,
    output_size,
    reference_width_cm,
    reference_height_cm,
    reference_length_cm,
    reference_points,
    camera_id,
    source,
    messages,
    image_width,
    image_height,
    perspective_corrected,
    timestamp,
    notes,
) -> CalibrationProfile:
    if not valid:
        pixels_per_cm = None
        homography = None
        output_size = None
    return CalibrationProfile(
        method=method,
        valid=valid,
        pixels_per_cm=pixels_per_cm,
        homography=homography,
        output_size=output_size,
        reference_width_cm=reference_width_cm,
        reference_height_cm=reference_height_cm,
        reference_length_cm=reference_length_cm,
        reference_points=list(reference_points),
        timestamp=timestamp or _now(),
        camera_id=camera_id,
        source=source,
        validation_messages=list(messages),
        image_width=image_width,
        image_height=image_height,
        perspective_corrected=bool(valid and perspective_corrected),
        notes=notes,
    )


def _invalid_rectangle(method, messages, corners, width, height, camera_id, source, image_size, timestamp):
    points: list[Point] = []
    try:
        for corner in corners:
            points.append((float(corner[0]), float(corner[1])))
    except (TypeError, ValueError, IndexError):
        points = []
    return _profile(
        method=method,
        valid=False,
        pixels_per_cm=None,
        homography=None,
        output_size=None,
        reference_width_cm=width,
        reference_height_cm=height,
        reference_length_cm=None,
        reference_points=points,
        camera_id=camera_id,
        source=source,
        messages=messages,
        image_width=image_size[0] if image_size else None,
        image_height=image_size[1] if image_size else None,
        perspective_corrected=False,
        timestamp=timestamp,
        notes="Calibration rejected.",
    )


def _positive(name: str, value: float, messages: list[str]) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        messages.append(f"{name} must be a finite number greater than zero.")
        return None
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        messages.append(f"{name} must be greater than zero. Zero and negative lengths are rejected.")
        return None
    return number


def _two_points(p1, p2, messages: list[str]) -> list[Point] | None:
    try:
        points = [(float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1]))]
    except (TypeError, ValueError, IndexError):
        messages.append("Each reference point needs a numeric x and y.")
        return None
    if not all(math.isfinite(v) for point in points for v in point):
        messages.append("Reference coordinates must be finite numbers.")
        return None
    return points


def _parse_corners(corners, messages: list[str]) -> np.ndarray | None:
    try:
        array = np.asarray(list(corners), dtype=np.float64).reshape(-1, 2)
    except (TypeError, ValueError):
        messages.append("The four corners must be numeric x and y pairs.")
        return None
    if array.shape != (4, 2) or not np.isfinite(array).all():
        messages.append("Exactly four finite corners are required.")
        return None
    if polygon_area(array) < 1.0:
        messages.append("The reference quadrilateral has no usable area.")
        return None
    return array


def _is_convex(pts: np.ndarray) -> bool:
    signs = []
    for index in range(4):
        a = pts[index]
        b = pts[(index + 1) % 4]
        c = pts[(index + 2) % 4]
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if abs(cross) < 1e-6:
            return False
        signs.append(cross)
    return all(value > 0 for value in signs) or all(value < 0 for value in signs)


def _canonical_order(pts: np.ndarray) -> np.ndarray | None:
    sums = pts.sum(axis=1)
    diffs = pts[:, 0] - pts[:, 1]
    ordered = np.stack([pts[np.argmin(sums)], pts[np.argmax(diffs)], pts[np.argmax(sums)], pts[np.argmin(diffs)]])
    rounded = {tuple(np.round(point, 4)) for point in ordered}
    if len(rounded) < 4:
        return None
    return ordered


def _matches_canonical_order(pts: np.ndarray, tolerance: float = 1.5) -> bool:
    canonical = _canonical_order(pts)
    if canonical is None:
        return False
    return bool(np.all(np.linalg.norm(pts - canonical, axis=1) <= tolerance))


def _nearly_collinear(pts: np.ndarray) -> bool:
    """Reject a quad when any corner is almost on the opposite triangle's edge."""

    total = polygon_area(pts)
    if total < 1.0:
        return True
    for index in range(4):
        triangle = np.delete(pts, index, axis=0)
        if polygon_area(triangle) / total < 0.04:
            return True
    return False


def _suggest_pixels_per_cm(pts: np.ndarray, width_cm: float, height_cm: float) -> float:
    top = euclidean(pts[0], pts[1])
    bottom = euclidean(pts[3], pts[2])
    left = euclidean(pts[0], pts[3])
    right = euclidean(pts[1], pts[2])
    ppc_w = ((top + bottom) / 2.0) / width_cm
    ppc_h = ((left + right) / 2.0) / height_cm
    ppc = math.sqrt(max(ppc_w, 1e-6) * max(ppc_h, 1e-6))
    if not math.isfinite(ppc) or ppc <= 0:
        return 1.0
    return float(ppc)


def _homography_ok(homography: np.ndarray, src: np.ndarray, dst: np.ndarray) -> bool:
    if homography is None or homography.shape != (3, 3) or not np.isfinite(homography).all():
        return False
    if abs(float(homography[2, 2])) < 1e-9:
        return False
    condition = float(np.linalg.cond(homography))
    if not math.isfinite(condition) or condition > MAX_CONDITION:
        return False
    mapped = cv2.perspectiveTransform(src.astype(np.float32).reshape(-1, 1, 2), homography).reshape(-1, 2)
    if not np.isfinite(mapped).all():
        return False
    error = float(np.linalg.norm(mapped - dst, axis=1).max())
    return error <= HOMOGRAPHY_ERROR_PX


def _dictionary(name: str):
    if not hasattr(cv2.aruco, name):
        raise VisionError(
            f"Unknown ArUco dictionary {name}. Use DICT_4X4_50 unless you have a matching printed marker.",
            "invalid_marker",
        )
    dictionary_id = getattr(cv2.aruco, name)
    return cv2.aruco.getPredefinedDictionary(dictionary_id)


def _detect_markers(gray: np.ndarray, dictionary):
    if hasattr(cv2.aruco, "ArucoDetector"):
        detector = cv2.aruco.ArucoDetector(dictionary, cv2.aruco.DetectorParameters())
        corners, ids, _rejected = detector.detectMarkers(gray)
        return corners, ids
    corners, ids, _rejected = cv2.aruco.detectMarkers(gray, dictionary)
    return corners, ids


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

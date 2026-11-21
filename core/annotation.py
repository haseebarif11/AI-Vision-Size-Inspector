"""Draw inspection overlays without hiding the garment under a legend."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from core.measurement_models import CalibrationProfile, Measurement


@dataclass
class AnnotationOptions:
    contour: bool = True
    mask: bool = True
    calibration: bool = True
    measurements: bool = True
    rotated_box: bool = True
    orientation: bool = True
    labels: bool = True


def annotate(
    image: np.ndarray,
    *,
    contour: np.ndarray | None = None,
    mask: np.ndarray | None = None,
    calibration: CalibrationProfile | None = None,
    measurements: list[Measurement] | None = None,
    rotated_box: np.ndarray | list | None = None,
    centroid: tuple[float, float] | None = None,
    orientation_deg: float | None = None,
    options: AnnotationOptions | None = None,
) -> np.ndarray:
    """Return a BGR copy with the selected overlay layers."""

    canvas = image.copy()
    opts = options or AnnotationOptions()
    if opts.mask and mask is not None:
        overlay = canvas.copy()
        colour_mask = np.zeros_like(canvas)
        colour_mask[mask > 0] = (70, 150, 70)
        cv2.addWeighted(colour_mask, 0.35, overlay, 1.0, 0, overlay)
        canvas = np.where(mask[:, :, None] > 0, overlay, canvas)
    if opts.contour and contour is not None:
        cv2.drawContours(canvas, [np.asarray(contour, dtype=np.int32)], -1, (40, 170, 70), 2)
    if opts.rotated_box and rotated_box is not None:
        box = np.asarray(rotated_box, dtype=np.int32).reshape(-1, 1, 2)
        cv2.polylines(canvas, [box], True, (30, 140, 220), 2)
    if opts.calibration and calibration is not None:
        _draw_calibration(canvas, calibration)
    if opts.orientation and centroid is not None and orientation_deg is not None:
        _draw_orientation(canvas, centroid, orientation_deg)
    if centroid is not None:
        center = (int(round(centroid[0])), int(round(centroid[1])))
        cv2.circle(canvas, center, 4, (20, 20, 20), -1)
        cv2.circle(canvas, center, 2, (240, 240, 240), -1)
    if opts.measurements and measurements:
        _draw_measurements(canvas, measurements, opts.labels)
    return canvas


def _draw_calibration(canvas: np.ndarray, calibration: CalibrationProfile) -> None:
    height, width = canvas.shape[:2]
    if calibration.perspective_corrected and calibration.output_size:
        out_w, out_h = calibration.output_size
        if width != out_w or height != out_h:
            return
        if not calibration.reference_points or calibration.homography is None:
            return
        reference = np.asarray(calibration.reference_points, dtype=np.float64).reshape(-1, 1, 2)
        points = cv2.perspectiveTransform(reference, np.asarray(calibration.homography)).reshape(-1, 2)
    else:
        points = calibration.reference_points
    colour = (180, 40, 180)
    for index, point in enumerate(points):
        center = (int(round(point[0])), int(round(point[1])))
        cv2.circle(canvas, center, 6, colour, -1)
        cv2.circle(canvas, center, 6, (255, 255, 255), 1)
        cv2.putText(
            canvas,
            str(index + 1),
            (center[0] + 8, center[1] - 8),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            colour,
            1,
            cv2.LINE_AA,
        )
    if len(points) >= 2 and calibration.method == "two_point":
        p1 = (int(round(points[0][0])), int(round(points[0][1])))
        p2 = (int(round(points[1][0])), int(round(points[1][1])))
        cv2.line(canvas, p1, p2, colour, 2)
    elif len(points) == 4:
        poly = np.array([[int(round(p[0])), int(round(p[1]))] for p in points], dtype=np.int32)
        cv2.polylines(canvas, [poly], True, colour, 2)


def _draw_orientation(canvas: np.ndarray, centroid: tuple[float, float], angle_deg: float) -> None:
    import math

    length = max(40, int(min(canvas.shape[:2]) * 0.12))
    theta = math.radians(angle_deg)
    end = (
        int(round(centroid[0] + length * math.cos(theta))),
        int(round(centroid[1] + length * math.sin(theta))),
    )
    start = (int(round(centroid[0])), int(round(centroid[1])))
    cv2.arrowedLine(canvas, start, end, (20, 180, 220), 2, tipLength=0.2)


def _draw_measurements(canvas: np.ndarray, measurements: list[Measurement], labels: bool) -> None:
    occupied: list[tuple[int, int, int, int]] = []
    font_scale = max(0.45, min(0.75, canvas.shape[1] / 1400))
    for item in measurements:
        if not item.points or len(item.points) < 2 or item.value_px is None:
            continue
        p1 = (int(round(item.points[0][0])), int(round(item.points[0][1])))
        p2 = (int(round(item.points[1][0])), int(round(item.points[1][1])))
        cv2.circle(canvas, p1, 4, (200, 90, 20), -1)
        cv2.circle(canvas, p2, 4, (200, 90, 20), -1)
        # Dark outline plus bright core remains visible on pale and dark fabric,
        # mask fills, and calibration overlays. Color distinguishes dimensions.
        line_colour = (30, 220, 250) if "width" in item.label.lower() else (255, 180, 30)
        cv2.line(canvas, p1, p2, (10, 10, 10), 5, cv2.LINE_AA)
        cv2.line(canvas, p1, p2, line_colour, 2, cv2.LINE_AA)
        if not labels:
            continue
        text = _label_text(item)
        origin = ((p1[0] + p2[0]) // 2, (p1[1] + p2[1]) // 2)
        _put_label(canvas, text, origin, occupied, font_scale)


def _label_text(item: Measurement) -> str:
    prefix = "~" if item.approximate else ""
    if item.physical_valid and item.value_cm is not None:
        return f"{prefix}{item.label} {item.value_cm:.2f} cm"
    if item.value_px is not None:
        return f"{prefix}{item.label} {item.value_px:.0f} px"
    return item.label


def _put_label(
    canvas: np.ndarray,
    text: str,
    origin: tuple[int, int],
    occupied: list[tuple[int, int, int, int]],
    font_scale: float,
) -> None:
    font = cv2.FONT_HERSHEY_SIMPLEX
    (width, height), baseline = cv2.getTextSize(text, font, font_scale, 1)
    x = int(np.clip(origin[0] + 6, 4, max(4, canvas.shape[1] - width - 6)))
    y = int(np.clip(origin[1] - 8, height + 4, max(height + 4, canvas.shape[0] - 6)))
    for _attempt in range(10):
        box = (x, y - height, x + width, y + baseline)
        if not any(_overlaps(box, other) for other in occupied):
            break
        y = min(canvas.shape[0] - 4, y + height + 6)
    cv2.rectangle(canvas, (x - 2, y - height - 2), (x + width + 2, y + baseline + 2), (255, 255, 255), -1)
    cv2.putText(canvas, text, (x, y), font, font_scale, (20, 40, 50), 1, cv2.LINE_AA)
    occupied.append((x - 2, y - height - 2, x + width + 2, y + baseline + 2))


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])

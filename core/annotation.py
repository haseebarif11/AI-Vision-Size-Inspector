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
    show_both_units: bool = False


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
        _draw_measurements(canvas, measurements, opts.labels, opts.show_both_units)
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


def _draw_measurements(canvas: np.ndarray, measurements: list[Measurement], labels: bool, both_units: bool) -> None:
    occupied: list[tuple[int, int, int, int]] = []
    measurement_lines: list[tuple[int, int, int, int]] = []
    pending_labels = []
    font_scale = max(0.45, min(0.75, canvas.shape[1] / 1400))
    for item in measurements:
        if not item.points or len(item.points) < 2 or item.value_px is None:
            continue
        points = [(round(x), round(y)) for x, y in item.points]
        vertices = np.asarray(points, dtype=np.int32)
        # Dark outline plus bright core remains visible on pale and dark fabric.
        line_colour = (30, 220, 250) if "width" in item.label.lower() else (255, 180, 30)
        cv2.polylines(canvas, [vertices], False, (10, 10, 10), 5, cv2.LINE_AA)
        if item.method == "REVIEW_REQUIRED":
            line_colour = (220, 125, 245)
        cv2.polylines(canvas, [vertices], False, line_colour, 2, cv2.LINE_AA)
        for point in (points[0], points[-1]):
            cv2.circle(canvas, point, 5, (15, 15, 15), -1, cv2.LINE_AA)
            cv2.circle(canvas, point, 3, line_colour, -1, cv2.LINE_AA)
        for x, y in item.landmarks.values():
            cv2.circle(canvas, (round(x), round(y)), 5, (200, 90, 255), 2, cv2.LINE_AA)
        if not labels:
            continue
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            steps = max(1, int(np.ceil(np.hypot(x2 - x1, y2 - y1) / 12)))
            line = np.rint(np.linspace((x1, y1), (x2, y2), steps + 1)).astype(int)
            for start, end in zip(line, line[1:]):
                left, top = np.minimum(start, end) - 2
                right, bottom = np.maximum(start, end) + 2
                measurement_lines.append((left, top, right, bottom))
        text = _label_text(item, both_units=both_units)
        middle = len(points) // 2
        p1, p2 = points[middle - 1], points[middle]
        origin = ((p1[0] + p2[0]) // 2, (p1[1] + p2[1]) // 2)
        pending_labels.append((text, origin))
    for text, origin in pending_labels:
        _put_label(canvas, text, origin, occupied, font_scale, measurement_lines)


def _label_text(item: Measurement, *, both_units: bool = False) -> str:
    if item.method == "REVIEW_REQUIRED" and item.value_px is not None:
        return f"{item.label} ~{item.value_px:.0f} px [Review]"
    prefix = "~" if item.approximate else ""
    if item.physical_valid and item.value_cm is not None:
        pixels = f" ({item.value_px:.1f} px)" if both_units and item.value_px is not None else ""
        return f"{prefix}{item.label} {item.value_cm:.2f} cm{pixels}"
    if item.value_px is not None:
        return f"{prefix}{item.label} {item.value_px:.0f} px"
    return item.label


def _put_label(
    canvas: np.ndarray,
    text: str,
    origin: tuple[int, int],
    occupied: list[tuple[int, int, int, int]],
    font_scale: float,
    measurement_lines: list[tuple[int, int, int, int]],
) -> None:
    font = cv2.FONT_HERSHEY_SIMPLEX
    (width, height), baseline = cv2.getTextSize(text, font, font_scale, 1)
    if width > canvas.shape[1] - 12:
        font_scale *= max(1, canvas.shape[1] - 12) / width
        (width, height), baseline = cv2.getTextSize(text, font, font_scale, 1)
    right = origin[0] + 6
    left = origin[0] - width - 6
    starts = [int(np.clip(x, 4, max(4, canvas.shape[1] - width - 6))) for x in (right, left)]
    x = starts[0]
    low, high = height + 4, max(height + 4, canvas.shape[0] - baseline - 3)
    step = height + baseline + 6
    candidates = [origin[1] - 10, origin[1] + height + 10]
    for offset in range(1, 5):
        candidates.extend((candidates[0] - offset * step, candidates[1] + offset * step))
    y = int(np.clip(candidates[0], low, high))
    positions = ((x_pos, int(np.clip(y_pos, low, high))) for y_pos in candidates for x_pos in starts)
    x, y = next(((x_pos, y_pos) for x_pos, y_pos in positions
                 if not any(_overlaps((x_pos - 2, y_pos - height - 2, x_pos + width + 2, y_pos + baseline + 2), box)
                            for box in (*occupied, *measurement_lines))), (x, y))
    cv2.rectangle(canvas, (x - 2, y - height - 2), (x + width + 2, y + baseline + 2), (255, 255, 255), -1)
    cv2.putText(canvas, text, (x, y), font, font_scale, (20, 40, 50), 1, cv2.LINE_AA)
    occupied.append((x - 2, y - height - 2, x + width + 2, y + baseline + 2))


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])

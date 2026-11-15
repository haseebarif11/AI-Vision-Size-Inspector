"""Sportswear measurements from a flat garment outline, plus manual endpoints.

Automatic landmarks are emitted only when the silhouette itself supports them.
A bounding-box width is never reported as chest width, and the overall object
length is never reported as a sleeve length. If a landmark is ambiguous the
method is UNAVAILABLE.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from core.errors import VisionError
from core.geometry import euclidean
from core.measurement_models import UNCALIBRATED_BANNER, CalibrationProfile, Measurement, MeasurementMethod

GARMENT_FIELDS: tuple[tuple[str, str], ...] = (
    ("body_length", "Body length"),
    ("chest_width", "Chest width"),
    ("shoulder_width", "Shoulder width"),
    ("sleeve_length_left", "Sleeve length (left)"),
    ("sleeve_length_right", "Sleeve length (right)"),
    ("neck", "Neck"),
    ("waist", "Waist"),
)


def empty_garment(reason: str) -> list[Measurement]:
    return [
        _unavailable(key, label, reason)
        for key, label in GARMENT_FIELDS
    ]


def measure_manual(
    name: str,
    p1: tuple[float, float],
    p2: tuple[float, float],
    calibration: CalibrationProfile | None,
    *,
    label: str | None = None,
) -> Measurement:
    """Distance between two operator-selected points on the working image."""

    display = label or dict(GARMENT_FIELDS).get(name, name)
    try:
        distance_px = euclidean(p1, p2)
        points = [(float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1]))]
    except VisionError as exc:
        return Measurement(
            name=name,
            label=display,
            value_px=None,
            value_cm=None,
            method=MeasurementMethod.MANUAL.value,
            valid=False,
            physical_valid=False,
            approximate=False,
            quality_note=exc.message,
            points=None,
        )
    if distance_px < 1.0:
        return Measurement(
            name=name,
            label=display,
            value_px=distance_px,
            value_cm=None,
            method=MeasurementMethod.MANUAL.value,
            valid=False,
            physical_valid=False,
            approximate=False,
            quality_note="The two points are the same, so this distance is not usable.",
            points=points,
        )
    return _from_points(
        name,
        display,
        points[0],
        points[1],
        MeasurementMethod.MANUAL.value,
        approximate=False,
        note="Operator-selected endpoints.",
        calibration=calibration,
        valid=True,
    )


def estimate_garment(
    mask: np.ndarray,
    contour: np.ndarray,
    calibration: CalibrationProfile | None,
    *,
    segmentation_reliable: bool,
) -> list[Measurement]:
    """Estimate landmarks from the mask. Unreliable masks produce UNAVAILABLE."""

    if not segmentation_reliable:
        return empty_garment(
            "Automatic garment landmarks were not placed because the segmentation was not accepted as reliable."
        )
    if mask is None or contour is None or mask.size == 0:
        return empty_garment("There is no garment outline to measure.")
    if _touches_border(mask):
        return empty_garment("The garment touches the frame, so automatic landmarks would be incomplete.")

    area = float(cv2.contourArea(contour))
    _center, (side_a, side_b), _angle = cv2.minAreaRect(contour)
    rectangularity = area / (side_a * side_b) if side_a > 1 and side_b > 1 else 1.0
    if rectangularity >= 0.90:
        return empty_garment(
            "The outline is too close to a rectangle to separate chest, sleeve, and body landmarks. Use manual endpoints. Bounding-box width was not reported as chest width."
        )

    rows = _row_profile(mask)
    if len(rows) < 20:
        return empty_garment("The outline is too small to place garment landmarks reliably.")

    y0 = rows[0][0]
    y1 = rows[-1][0]
    height = y1 - y0 + 1
    lower = [row for row in rows if row[0] >= y0 + 0.45 * height]
    if len(lower) < 8:
        return empty_garment("The lower body of the garment is not a stable region.")
    torso_width = float(np.median([row[3] for row in lower]))
    torso_left = float(np.median([row[1] for row in lower]))
    torso_right = float(np.median([row[2] for row in lower]))
    if torso_width < 10 or torso_right - torso_left < 10:
        return empty_garment("The torso edges could not be separated from the background.")

    full_width = max(row[3] for row in rows)
    sleeve_rows = [
        row
        for row in rows
        if row[0] <= y0 + 0.42 * height
        and row[3] > torso_width * 1.22
        and row[1] < torso_left - 0.12 * torso_width
        and row[2] > torso_right + 0.12 * torso_width
    ]
    chest_rows = [
        row
        for row in rows
        if y0 + 0.48 * height <= row[0] <= y0 + 0.82 * height
    ]
    measurements = {key: _unavailable(key, label, "This landmark could not be determined from the outline.") for key, label in GARMENT_FIELDS}

    if len(chest_rows) >= 8:
        widths = np.array([row[3] for row in chest_rows], dtype=np.float64)
        stable = float(widths.std() / max(widths.mean(), 1.0)) < 0.08
        chest = float(np.median(widths))
        if stable and chest <= 0.90 * full_width:
            mid = chest_rows[len(chest_rows) // 2]
            measurements["chest_width"] = _from_points(
                "chest_width",
                "Chest width",
                (float(mid[1]), float(mid[0])),
                (float(mid[2]), float(mid[0])),
                MeasurementMethod.AUTO.value,
                approximate=True,
                note="Width of the stable torso band below the sleeves. This is not the outer bounding-box width.",
                calibration=calibration,
                valid=True,
            )
        else:
            measurements["chest_width"] = _unavailable(
                "chest_width",
                "Chest width",
                "No stable torso band was narrower than the outer silhouette, so chest width was left unmeasured.",
            )

    center = (torso_left + torso_right) / 2.0
    span = max(4.0, 0.18 * torso_width)
    top = _extreme_y(mask, center, span, top=True)
    bottom = _extreme_y(mask, center, span, top=False)
    if top is not None and bottom is not None and bottom - top > 0.45 * torso_width:
        measurements["body_length"] = _from_points(
            "body_length",
            "Body length",
            (center, float(top)),
            (center, float(bottom)),
            MeasurementMethod.AUTO.value,
            approximate=True,
            note="Vertical extent along the torso centre. Approximate, because a flat photo has no side-seam landmark.",
            calibration=calibration,
            valid=True,
        )

    if len(sleeve_rows) >= 4:
        band_top = min(row[0] for row in sleeve_rows)
        band_bottom = max(row[0] for row in sleeve_rows)
        mid_y = int(round((band_top + band_bottom) / 2))
        left_tip, right_tip = _sleeve_tips(mask, band_top, band_bottom, torso_left, torso_right)
        vertical = band_bottom - band_top + 1
        if left_tip is not None:
            horizontal = torso_left - left_tip[0]
            if horizontal > 0.15 * torso_width and horizontal / max(vertical, 1) >= 1.15:
                measurements["sleeve_length_left"] = _from_points(
                    "sleeve_length_left",
                    "Sleeve length (left)",
                    (torso_left, float(mid_y)),
                    left_tip,
                    MeasurementMethod.AUTO.value,
                    approximate=True,
                    note="Straight line from the torso edge at the sleeve band to the left outer tip. Not the overall object length.",
                    calibration=calibration,
                    valid=True,
                )
        if right_tip is not None:
            horizontal = right_tip[0] - torso_right
            if horizontal > 0.15 * torso_width and horizontal / max(vertical, 1) >= 1.15:
                measurements["sleeve_length_right"] = _from_points(
                    "sleeve_length_right",
                    "Sleeve length (right)",
                    (torso_right, float(mid_y)),
                    right_tip,
                    MeasurementMethod.AUTO.value,
                    approximate=True,
                    note="Straight line from the torso edge at the sleeve band to the right outer tip. Not the overall object length.",
                    calibration=calibration,
                    valid=True,
                )
        measurements["shoulder_width"] = _from_points(
            "shoulder_width",
            "Shoulder width",
            (torso_left, float(band_top)),
            (torso_right, float(band_top)),
            MeasurementMethod.AUTO.value,
            approximate=True,
            note="Torso width at the sleeve attachment. Sleeve tips were not used as the shoulder.",
            calibration=calibration,
            valid=True,
        )
    else:
        measurements["sleeve_length_left"] = _unavailable(
            "sleeve_length_left",
            "Sleeve length (left)",
            "No left sleeve protrusion could be separated from the torso.",
        )
        measurements["sleeve_length_right"] = _unavailable(
            "sleeve_length_right",
            "Sleeve length (right)",
            "No right sleeve protrusion could be separated from the torso.",
        )
        measurements["shoulder_width"] = _unavailable(
            "shoulder_width",
            "Shoulder width",
            "Shoulder width needs a visible sleeve attachment. It was not replaced with the bounding-box width.",
        )

    neck = _neck_width(mask, rows, center, torso_width)
    if neck is not None:
        measurements["neck"] = neck_measurement(neck, calibration)
    waist = _waist(rows, y0, height, measurements["chest_width"], calibration)
    if waist is not None:
        measurements["waist"] = waist

    return [measurements[key] for key, _label in GARMENT_FIELDS]


def neck_measurement(payload: tuple[tuple[float, float], tuple[float, float], str], calibration) -> Measurement:
    p1, p2, note = payload
    return _from_points(
        "neck",
        "Neck",
        p1,
        p2,
        MeasurementMethod.AUTO.value,
        approximate=True,
        note=note,
        calibration=calibration,
        valid=True,
    )


def _waist(
    rows,
    y0: int,
    height: int,
    chest: Measurement,
    calibration: CalibrationProfile | None,
) -> Measurement | None:
    if not chest.valid or chest.value_px is None:
        return None
    band = [row for row in rows if row[0] >= y0 + 0.78 * height]
    if len(band) < 4:
        return None
    width = float(np.median([row[3] for row in band]))
    if width >= 0.92 * chest.value_px:
        return None
    mid = band[len(band) // 2]
    return _from_points(
        "waist",
        "Waist",
        (float(mid[1]), float(mid[0])),
        (float(mid[2]), float(mid[0])),
        MeasurementMethod.AUTO.value,
        approximate=True,
        note="Lower torso is narrower than the chest band. Approximate on a flat lay.",
        calibration=calibration,
        valid=True,
    )


def _neck_width(mask, rows, center: float, torso_width: float):
    y0 = rows[0][0]
    limit = y0 + max(6, int(0.16 * (rows[-1][0] - y0)))
    best = None
    for y in range(y0, limit):
        cols = np.where(mask[y] > 0)[0]
        if len(cols) < 4:
            continue
        left_of_center = cols[cols < center - 2]
        right_of_center = cols[cols > center + 2]
        if len(left_of_center) == 0 or len(right_of_center) == 0:
            continue
        gap_start = int(left_of_center.max())
        gap_end = int(right_of_center.min())
        gap = gap_end - gap_start - 1
        if gap < 0.08 * torso_width or gap > 0.55 * torso_width:
            continue
        # A notch is background between two foreground shoulders on this row.
        if np.any(mask[y, gap_start + 1 : gap_end] > 0):
            continue
        best = (
            (float(gap_start), float(y)),
            (float(gap_end), float(y)),
            "Width of a top-centre notch. This is an outline estimate, not a rib-collar measurement.",
        )
        break
    return best


def _sleeve_tips(mask, top: int, bottom: int, torso_left: float, torso_right: float):
    band = mask[top : bottom + 1]
    ys, xs = np.where(band > 0)
    if len(xs) == 0:
        return None, None
    left_indexes = xs < torso_left
    right_indexes = xs > torso_right
    left = None
    right = None
    if np.any(left_indexes):
        choice = np.argmin(xs[left_indexes])
        left = (float(xs[left_indexes][choice]), float(ys[left_indexes][choice] + top))
    if np.any(right_indexes):
        choice = np.argmax(xs[right_indexes])
        right = (float(xs[right_indexes][choice]), float(ys[right_indexes][choice] + top))
    return left, right


def _extreme_y(mask: np.ndarray, center: float, span: float, *, top: bool) -> int | None:
    x0 = max(0, int(math.floor(center - span)))
    x1 = min(mask.shape[1], int(math.ceil(center + span)))
    column = mask[:, x0:x1]
    rows = np.where(np.any(column > 0, axis=1))[0]
    if len(rows) == 0:
        return None
    return int(rows.min() if top else rows.max())


def _row_profile(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    rows = []
    foreground = mask > 0
    occupied = np.where(np.any(foreground, axis=1))[0]
    for y in occupied:
        cols = np.where(foreground[y])[0]
        if len(cols) == 0:
            continue
        left = int(cols.min())
        right = int(cols.max())
        rows.append((int(y), left, right, right - left + 1))
    return rows


def _touches_border(mask: np.ndarray) -> bool:
    foreground = mask > 0
    return bool(foreground[0].any() or foreground[-1].any() or foreground[:, 0].any() or foreground[:, -1].any())


def _unavailable(name: str, label: str, reason: str) -> Measurement:
    return Measurement(
        name=name,
        label=label,
        value_px=None,
        value_cm=None,
        method=MeasurementMethod.UNAVAILABLE.value,
        valid=False,
        physical_valid=False,
        approximate=False,
        quality_note=reason,
        points=None,
    )


def _from_points(
    name: str,
    label: str,
    p1: tuple[float, float],
    p2: tuple[float, float],
    method: str,
    *,
    approximate: bool,
    note: str,
    calibration: CalibrationProfile | None,
    valid: bool,
) -> Measurement:
    distance_px = euclidean(p1, p2)
    physical = None
    physical_valid = False
    if valid and calibration is not None and calibration.valid:
        physical = calibration.scale_length(distance_px)
        physical_valid = physical is not None
        if not calibration.perspective_corrected:
            note = note + " Two-point scale assumes negligible perspective."
    elif valid:
        note = note + f" {UNCALIBRATED_BANNER}: centimetres were not calculated."
    return Measurement(
        name=name,
        label=label,
        value_px=distance_px,
        value_cm=physical,
        method=method,
        valid=valid,
        physical_valid=physical_valid,
        approximate=approximate,
        quality_note=note.strip(),
        points=[(float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1]))],
    )

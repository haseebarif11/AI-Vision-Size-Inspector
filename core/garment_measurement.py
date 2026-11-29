"""Sportswear measurements from a flat garment outline, plus manual endpoints.

Automatic landmarks are emitted only when the silhouette itself supports them.
A bounding-box width is never reported as chest width, and the overall object
length is never reported as a sleeve length. If a landmark is ambiguous the
method is UNAVAILABLE.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np

from core.errors import VisionError
from core.garment_outline import (mask_rows, row_span, shirt_armhole_row, shirt_body_length_span,
                                  shirt_chest_span, trouser_paths)
from core.geometry import euclidean
from core.measurement_models import UNCALIBRATED_BANNER, CalibrationProfile, Measurement, MeasurementMethod

GARMENT_FIELDS: tuple[tuple[str, str], ...] = (
    ("body_length", "Body length"),
    ("chest_width", "Chest width"),
    ("shoulder_width", "Shoulder width"),
    ("sleeve_length_left", "Sleeve length (left)"),
    ("sleeve_length_right", "Sleeve length (right)"),
    ("sleeve_opening_width_left", "Sleeve opening width (left)"),
    ("sleeve_opening_width_right", "Sleeve opening width (right)"),
    ("neck", "Neck"),
    ("waist", "Waist"),
)


TROUSER_FIELDS: tuple[tuple[str, str], ...] = (
    ("overall_length", "Overall length"),
    ("flat_waist_width", "Waistband width"),
    ("hip_width", "Hip guide width"),
    ("upper_thigh_width", "Thigh guide width"),
    ("knee_width", "Knee guide width"),
    ("leg_opening_width", "Leg opening width"),
    ("front_rise", "Front rise"),
    ("back_rise", "Back rise"),
    ("inseam_length", "Inseam length"),
    ("outseam_length", "Outseam length"),
)


def estimate_trousers(rows, split: int, calibration: CalibrationProfile | None) -> list[Measurement]:
    """Measure straight outline spans for frame review before a chart is selected."""
    outline = trouser_paths(rows, split, {}, None)
    spans = {name: outline[name] for name in ("overall_length", "flat_waist_width", "leg_opening_width")
             if name in outline}
    notes = {
        "overall_length": "Vertical span from the waistband to the lowest hem.",
        "flat_waist_width": "Flat width across the top of the waistband.",
        "leg_opening_width": "Flat width across the image-left leg opening.",
    }
    if spans:
        waist_y = spans["flat_waist_width"][0][1]
        cuff_y = spans["leg_opening_width"][0][1]
        guide_rows = (
            ("hip_width", round(waist_y + (split - waist_y) * 0.55), False,
             "Outline guide 55% of the way from the waistband to the leg split."),
            ("upper_thigh_width", round(split + (cuff_y - split) * 0.14), True,
             "Outline guide 14% of the way from the leg split to the image-left cuff."),
            ("knee_width", round(split + (cuff_y - split) * 0.50), True,
             "Outline guide halfway from the leg split to the image-left cuff."),
        )
        for name, y, leg, note in guide_rows:
            span = row_span(rows, y, leg=leg)
            if span:
                spans[name] = span
                notes[name] = f"{note} Use the approved chart for its specified offset."

    return [
        _from_points(name, label, *spans[name], MeasurementMethod.AUTO.value, approximate=True,
                     note=notes[name], calibration=calibration, valid=True)
        if name in spans else _unavailable(
            name, label, "Trace the visible sewn seam manually." if name.endswith("rise")
            or name in {"inseam_length", "outseam_length"} else "This span could not be determined from the outline."
        )
        for name, label in TROUSER_FIELDS
    ]


def measure_manual_seam(name, label, points, calibration) -> Measurement:
    """Measure a trace confirmed by the operator along the visible sewn seam."""
    return _from_path(name, label, points, MeasurementMethod.MANUAL.value, approximate=False,
                      note="Operator-confirmed trace along the visible sewn seam.", calibration=calibration, valid=True)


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
    chest_offset_cm: float | None = None,
) -> list[Measurement]:
    """Estimate protocol landmarks from a shirt mask; unsupported POMs abstain."""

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
    profile_rows = mask_rows(mask)
    if len(rows) < 20:
        return empty_garment("The outline is too small to place garment landmarks reliably.")

    y0 = rows[0][0]
    y1 = rows[-1][0]
    height = y1 - y0 + 1
    torso = _torso_profile(mask, rows)
    if torso is None:
        return empty_garment("The lower torso could not be separated from the sleeves.")
    torso_left, torso_right, torso_width = torso
    center = round((torso_left + torso_right) / 2)

    sleeve_rows = [
        row
        for row in rows
        if row[0] <= y0 + 0.42 * height
        and row[3] > torso_width * 1.22
        and row[1] < torso_left - 0.12 * torso_width
        and row[2] > torso_right + 0.12 * torso_width
    ]
    measurements = {key: _unavailable(key, label, "This landmark could not be determined from the outline.")
                    for key, label in GARMENT_FIELDS}

    guide_chest_row = _chest_row(mask, rows, sleeve_rows, torso_left, torso_right, height)
    armhole = shirt_armhole_row(profile_rows)
    pixels_per_cm = (calibration.pixels_per_cm if calibration and calibration.valid
                     and calibration.pixels_per_cm and math.isfinite(calibration.pixels_per_cm)
                     and calibration.pixels_per_cm > 0 else None)
    chest_span = (shirt_chest_span(profile_rows, armhole, float(chest_offset_cm) * pixels_per_cm)
                  if chest_offset_cm is not None and math.isfinite(float(chest_offset_cm))
                  and chest_offset_cm > 0 and pixels_per_cm else None)
    if chest_span is not None:
        measurements["chest_width"] = _from_points(
            "chest_width", "Chest width", *chest_span, MeasurementMethod.AUTO.value,
            approximate=True,
            note=f"Torso-only row exactly {float(chest_offset_cm):g} cm below the identified armhole.",
            calibration=calibration, valid=True,
        )
    else:
        measurements["chest_width"] = _unavailable(
            "chest_width", "Chest width",
            "The approved chest offset or clear torso boundaries at that offset are unavailable. No generic chest row was substituted.",
        )

    bottom = max(profile_rows) if profile_rows else None
    hem_reference = row_span(profile_rows, max(profile_rows)) if profile_rows else None
    hem = None
    if bottom is not None and hem_reference is not None:
        hem_width = hem_reference[1][0] - hem_reference[0][0]
        stop = max(armhole if armhole is not None else bottom, bottom - 7)
        for y in range(bottom, stop - 1, -1):
            candidate = row_span(profile_rows, y)
            if candidate and candidate[1][0] - candidate[0][0] >= 0.9 * hem_width:
                hem = candidate
                break
    body_span = shirt_body_length_span(profile_rows, armhole, hem)
    if body_span is not None and math.dist(*body_span) > 0.45 * torso_width:
        measurements["body_length"] = _from_points(
            "body_length",
            "Body length",
            *body_span,
            MeasurementMethod.AUTO.value,
            approximate=True,
            note="Vertical protocol span from the visible high shoulder point beside the neckline to the hem at the same image x-coordinate.",
            calibration=calibration,
            valid=True,
        )
    else:
        measurements["body_length"] = _unavailable(
            "body_length", "Body length",
            "The high shoulder beside the neckline and its corresponding hem point could not both be identified.",
        )

    polygon = cv2.approxPolyDP(contour, max(1.5, height * 0.008), True).reshape(-1, 2)
    shoulders = _shoulder_outline_points(mask, polygon, y0, guide_chest_row, torso_left, torso_right, height)
    if all(shoulders) and abs(shoulders[0][1] - shoulders[1][1]) <= 0.10 * height:
        measurements["shoulder_width"] = _from_points(
            "shoulder_width", "Shoulder width", *shoulders, MeasurementMethod.AUTO.value,
            approximate=True, note="Approximate width between the two bends on the upper shoulder outline. Verify the seam joins.",
            calibration=calibration, valid=True,
        )
    else:
        measurements["shoulder_width"] = _unavailable(
            "shoulder_width", "Shoulder width",
            "Both shoulder-to-sleeve joins must be visible. Mark them manually if the top outline does not show them.",
        )

    sleeves = _sleeve_landmarks(mask, polygon, shoulders, torso, y0, height)
    aligned = _align_sleeves(mask, polygon)
    if aligned:
        sleeves.update(aligned)
    for side, landmarks in sleeves.items():
        length_name = f"sleeve_length_{side}"
        opening_name = f"sleeve_opening_width_{side}"
        if landmarks.shoulder is not None:
            measurements[length_name] = _from_points(
                length_name, dict(GARMENT_FIELDS)[length_name], landmarks.shoulder, landmarks.outer_cuff,
                "REVIEW_REQUIRED", approximate=True,
                note="Outline guide. Verify the actual shoulder seam join and outer cuff before accepting the length.",
                calibration=None, valid=False,
            )
        measurements[opening_name] = _from_points(
            opening_name, dict(GARMENT_FIELDS)[opening_name], landmarks.outer_cuff, landmarks.inner_cuff,
            MeasurementMethod.AUTO.value, approximate=True,
            note="Flat distance between the two visible corners of the cuff opening.",
            calibration=calibration, valid=True,
        )
        if landmarks.underarm is not None:
            item = measurements[length_name] if landmarks.shoulder is not None else measurements[opening_name]
            item.landmarks[f"{side}_underarm_junction"] = landmarks.underarm
            item.landmark_methods[f"{side}_underarm_junction"] = "AUTO_PROPOSAL"

    neck = _neck_width(mask, rows, center, torso_width)
    if neck is not None:
        measurements["neck"] = neck_measurement(neck, calibration)
    waist = _waist(mask, rows, guide_chest_row, calibration)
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


def _torso_span(mask, y, center):
    """Use the foreground run through the torso centre, excluding separate sleeve tips."""
    if not mask[y, center]:
        return None
    row = mask[y]
    left_gap = np.flatnonzero(row[:center] == 0)
    right_gap = np.flatnonzero(row[center + 1:] == 0)
    left = int(left_gap[-1]) + 1 if len(left_gap) else 0
    right = center + int(right_gap[0]) if len(right_gap) else len(row) - 1
    return y, left, right, right - left + 1


def _chest_row(mask, rows, sleeve_rows, torso_left, torso_right, height):
    if len(sleeve_rows) < 4:
        return None
    width = torso_right - torso_left
    center = round((torso_left + torso_right) / 2)
    joined_sleeves = [y for y, *_ in sleeve_rows if (span := _torso_span(mask, y, center)) is not None
                      and span[1] < torso_left - 0.12 * width and span[2] > torso_right + 0.12 * width]
    if len(joined_sleeves) < 4:
        return None
    last_sleeve = joined_sleeves[-1]
    stable_rows = [
        row for y, *_ in rows
        if last_sleeve < y <= min(last_sleeve + 0.18 * height, rows[0][0] + 0.60 * height)
        and (row := _torso_span(mask, y, center)) is not None
        and abs(row[1] - torso_left) <= 0.16 * width
        and abs(row[2] - torso_right) <= 0.16 * width
    ]
    if len(stable_rows) < 4:
        return None
    offset = max(2, round(0.025 * height))
    for start in range(len(stable_rows) - offset):
        y = stable_rows[start][0]
        if stable_rows[start + offset][0] == y + offset and y <= last_sleeve + 0.15 * height:
            return stable_rows[start + offset]
    return None


def _torso_profile(mask, rows):
    top, bottom = rows[0][0], rows[-1][0]
    lower = [row for row in rows if row[0] >= top + 0.45 * (bottom - top + 1)]
    center = round(float(np.median([(left + right) / 2 for _, left, right, _ in lower])))
    spans = [span for y, *_ in lower if (span := _torso_span(mask, y, center)) is not None]
    if len(spans) < 8:
        return None
    left, right, width = map(float, np.median(np.asarray(spans)[:, 1:], axis=0))
    if width < 10 or right - left < 10:
        return None
    return left, right, width


@dataclass(frozen=True)
class SleeveLandmarks:
    shoulder: tuple[float, float] | None
    outer_cuff: tuple[float, float]
    inner_cuff: tuple[float, float]
    underarm: tuple[float, float] | None


def _sleeve_landmarks(mask, polygon, shoulders, torso, top, height):
    left, right, width = torso
    sleeves = {}
    for name, side, shoulder, edge in zip(("left", "right"), (-1, 1), shoulders, (left, right)):
        guide_polygon, guide = _project_sleeve_shoulder(mask, polygon, edge, top + 0.26 * height)
        for outline, start in ((polygon, shoulder), (guide_polygon, guide)):
            if start is not None and (landmarks := _cuff_landmarks(mask, outline, start, side, edge, width)):
                sleeves[name] = landmarks
                break
        else:
            landmarks = _cuff_from_outline(mask, polygon, shoulder or guide, side, edge, width)
            if landmarks:
                sleeves[name] = landmarks
    return sleeves


def _align_sleeves(mask, polygon):
    """Use a long lower hem edge to estimate a mild in-plane rotation."""
    bounds = np.ptp(polygon, axis=0)
    bottom = polygon[:, 1].max()
    edges = [(a, b) for a, b in zip(polygon, np.roll(polygon, -1, axis=0))
             if min(a[1], b[1]) >= bottom - 0.23 * bounds[1] and abs(a[0] - b[0]) >= 0.30 * bounds[0]]
    if not edges:
        return {}
    left, right = sorted(max(edges, key=lambda edge: abs(edge[1][0] - edge[0][0])), key=lambda p: p[0])
    angle = math.degrees(math.atan2(right[1] - left[1], right[0] - left[0]))
    if not 4 <= abs(angle) <= 32:
        return {}
    matrix = cv2.getRotationMatrix2D((0, 0), angle, 1)
    aligned = cv2.transform(polygon.astype(np.float32)[None], matrix)[0]
    matrix[:, 2] -= aligned.min(axis=0) - 4
    size = tuple(np.ceil(np.ptp(aligned, axis=0) + 9).astype(int))
    warped = cv2.warpAffine(mask, matrix, size, flags=cv2.INTER_NEAREST)
    contours, _ = cv2.findContours(warped, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return {}
    rows = _row_profile(warped)
    torso = _torso_profile(warped, rows)
    if torso is None:
        return {}
    top, height = rows[0][0], rows[-1][0] - rows[0][0] + 1
    outline = cv2.approxPolyDP(max(contours, key=cv2.contourArea), max(1.5, height * 0.007), True).reshape(-1, 2)
    shoulders = _shoulder_outline_points(warped, outline, top, None, torso[0], torso[1], height)
    sleeves = _sleeve_landmarks(warped, outline, shoulders, torso, top, height)
    unrotate = cv2.invertAffineTransform(matrix)

    def original(point):
        if point is None:
            return None
        return tuple(map(float, unrotate @ (*point, 1)))

    return {name: SleeveLandmarks(original(points.shoulder), original(points.outer_cuff),
                                  original(points.inner_cuff), original(points.underarm))
            for name, points in sleeves.items()}


def _shoulder_outline_points(mask, polygon, top, chest_row, torso_left, torso_right, height):
    width = torso_right - torso_left
    candidates = []
    limit = top + 0.18 * height
    if chest_row is not None:
        limit = min(limit, chest_row[0] - 0.08 * height)
    for index, (x, y) in enumerate(polygon):
        if y > limit:
            continue
        upper = np.flatnonzero(mask[:, x])
        if not len(upper) or y > upper[0] + 2:
            continue
        before, after = sorted((polygon[index - 1], polygon[(index + 1) % len(polygon)]), key=lambda point: point[0])
        if x - before[0] < 0.05 * width or after[0] - x < 0.05 * width:
            continue
        left_angle = math.atan2(y - before[1], x - before[0])
        right_angle = math.atan2(after[1] - y, after[0] - x)
        if abs(left_angle - right_angle) >= math.radians(10):
            candidates.append((float(x), float(y)))
    return tuple(min((point for point in candidates if abs(point[0] - edge) <= 0.16 * width),
                     key=lambda point: abs(point[0] - edge), default=None) for edge in (torso_left, torso_right))


def _project_sleeve_shoulder(mask, polygon, torso_edge, max_y):
    """Place an outline guide where the torso edge meets a smooth upper sleeve."""
    x = round(torso_edge)
    column = np.flatnonzero(mask[:, x])
    if not len(column) or column[0] > max_y:
        return polygon, None
    for index, (x1, y1) in enumerate(polygon):
        x2, y2 = polygon[(index + 1) % len(polygon)]
        if x1 == x2 or not min(x1, x2) <= x <= max(x1, x2):
            continue
        y = round(y1 + (x - x1) * (y2 - y1) / (x2 - x1))
        if abs(y - column[0]) > 3:
            continue
        shoulder = (float(x), float(y))
        if x not in (x1, x2):
            polygon = np.insert(polygon, index + 1, (x, y), axis=0)
        return polygon, shoulder
    return polygon, None


def _cuff_landmarks(mask, polygon, shoulder, side, torso_edge, torso_width):
    """Follow the upper edge to a transverse cuff and a returning inner edge."""
    index = next(i for i, vertex in enumerate(polygon) if tuple(vertex) == shoulder)
    step = 1 if side * (polygon[(index + 1) % len(polygon), 0] - shoulder[0]) > 0 else -1
    vertices = _ordered_vertices(polygon, index, step)
    nearby = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    for i in range(1, len(vertices) // 2):
        outer = vertices[i]
        if side * (outer[0] - shoulder[0]) < 0.07 * torso_width:
            break
        along = outer - shoulder
        if np.linalg.norm(along) < max(8, 0.14 * torso_width) or not _within_mask(nearby, shoulder, outer):
            continue
        candidate = _cuff_edge(nearby, vertices, i, along, side, torso_edge, torso_width, shoulder)
        if candidate:
            return candidate
    return None


def _cuff_from_outline(mask, polygon, shoulder, side, torso_edge, width):
    """Find a cuff independently when the contour cannot be walked from the shoulder."""
    nearby = cv2.dilate(mask, np.ones((5, 5), np.uint8))
    for index in np.argsort(-side * polygon[:, 0]):
        outer = polygon[index]
        if side * (outer[0] - torso_edge) < 0.15 * width:
            break
        for step in (1, -1):
            vertices = _ordered_vertices(polygon, index - step, step)
            along = vertices[1] - vertices[0]
            if side * along[0] < 0.05 * width or np.linalg.norm(along) < 0.14 * width:
                continue
            verified_guide = shoulder if shoulder and _within_mask(nearby, shoulder, outer) else None
            candidate = _cuff_edge(nearby, vertices, 1, along, side, torso_edge, width, verified_guide)
            if candidate and candidate.underarm is not None:
                return candidate
    return None


def _ordered_vertices(polygon, index, step):
    return polygon[(index + np.arange(len(polygon)) * step) % len(polygon)].astype(float)


def _cuff_edge(mask, vertices, offset, along, side, torso_edge, width, shoulder):
    outer = vertices[offset]
    length = np.linalg.norm(along)
    for j in range(offset + 1, min(offset + 3, len(vertices) - 1)):
        inner = vertices[j]
        cuff, returned = inner - outer, vertices[j + 1] - inner
        opening, return_length = np.linalg.norm(cuff), np.linalg.norm(returned)
        if not (0.07 * width <= opening <= 0.56 * width and return_length >= 0.07 * width):
            continue
        if abs(np.dot(along, cuff)) > 0.67 * length * opening:
            continue
        if np.dot(along, returned) > -0.43 * length * return_length:
            continue
        if not _within_mask(mask, outer, inner):
            continue
        underarm = _underarm_corner(vertices, j, side, torso_edge, width)
        return SleeveLandmarks(shoulder, tuple(map(float, outer)), tuple(map(float, inner)), underarm)
    return None


def _within_mask(mask, start, end):
    samples = max(4, math.ceil(math.dist(start, end) / 3))
    x, y = np.rint(np.linspace(start, end, samples)).astype(int).T
    return np.all(mask[y, x])


def _underarm_corner(vertices, cuff_index, side, torso_edge, width):
    sign = np.sign(cv2.contourArea(vertices.astype(np.float32), oriented=True))
    for index in range(cuff_index + 1, min(cuff_index + 5, len(vertices) - 1)):
        before, point, after = vertices[index - 1:index + 2]
        if abs(point[0] - torso_edge) > 0.24 * width or side * (point[0] - before[0]) >= 0:
            continue
        a, b = point - before, after - point
        if sign * (a[0] * b[1] - a[1] * b[0]) < -0.3 * np.linalg.norm(a) * np.linalg.norm(b):
            return tuple(map(float, point))
    return None


def _width_at(name, row, calibration, note):
    y, left, right, _width = row
    return _from_points(name, dict(GARMENT_FIELDS)[name], (left, y), (right, y),
                        MeasurementMethod.AUTO.value, approximate=True, note=note,
                        calibration=calibration, valid=True)


def _waist(mask, rows, chest_row, calibration) -> Measurement | None:
    if chest_row is None:
        return None
    chest_y = chest_row[0]
    remaining = rows[-1][0] - chest_y
    target = chest_y + round(0.60 * remaining)
    center = round((chest_row[1] + chest_row[2]) / 2)
    tolerance = max(2, round(0.05 * remaining))
    band = [row for y, *_ in rows if abs(y - target) <= tolerance
            and (row := _torso_span(mask, y, center)) is not None and 0.5 <= row[3] / chest_row[3] <= 1.3]
    if not band:
        return None
    return _width_at("waist", min(band, key=lambda row: abs(row[0] - target)), calibration,
                     "Approximate width at the lower-torso waist level. Use manual points for a specified waist position.")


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
    return _from_path(name, label, (p1, p2), method, approximate=approximate, note=note,
                      calibration=calibration, valid=valid)


def _from_path(name, label, points, method, *, approximate, note, calibration, valid) -> Measurement:
    distance_px = sum(euclidean(a, b) for a, b in zip(points, points[1:]))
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
        points=[(float(x), float(y)) for x, y in points],
    )

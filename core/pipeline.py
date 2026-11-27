"""Connect capture, calibration, segmentation, and measurement.

The UI calls this module. Streamlit does not own the measurement maths.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from core.calibration import rectify
from core.errors import VisionError
from core.garment_measurement import estimate_garment, estimate_trousers
from core.garment_outline import mask_rows, trouser_split
from core.geometry import area, axis_aligned_box, centroid, four_sided_outline, perimeter, rotated_box, shape_descriptors
from core.measurement_models import (
    UNCALIBRATED_BANNER,
    CalibrationProfile,
    GeometryReport,
    InspectionBundle,
    Measurement,
    MeasurementMethod,
    SegmentationParams,
    SegmentationResult,
    ShapeDescriptors,
)
from core.segmentation import segment


def _measurement_mask(working: np.ndarray, calibration: CalibrationProfile | None) -> np.ndarray | None:
    """Exclude rectification padding and the printed reference from object detection."""
    if calibration is None or not calibration.reference_exclusion_points:
        return None
    matrix = np.asarray(calibration.homography, dtype=np.float64)
    width, height = calibration.image_width, calibration.image_height
    frame = [(0, 0), (width - 1, 0), (width - 1, height - 1), (0, height - 1)]

    def project(points):
        mapped = cv2.perspectiveTransform(np.asarray(points, dtype=np.float64).reshape(-1, 1, 2), matrix)
        return np.rint(mapped).astype(np.int32)

    allowed = np.zeros(working.shape[:2], dtype=np.uint8)
    cv2.fillConvexPoly(allowed, project(frame), 255)
    reference = project(calibration.reference_exclusion_points)
    cv2.fillConvexPoly(allowed, reference, 0)
    cv2.polylines(allowed, [reference], True, 0, 5)
    return allowed


def prepare_working_image(image: np.ndarray, calibration: CalibrationProfile | None) -> np.ndarray:
    """Return the image measurements are taken on.

    A valid homography rectifies the plane. A two-point profile keeps the
    original pixels and only supplies a scale. An invalid profile is refused.
    """

    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise VisionError("There is no captured frame to prepare.", "empty_image")
    if calibration is None:
        return image.copy()
    if not calibration.valid:
        raise VisionError(
            "The active calibration is invalid. Clear it, or capture measurements in pixels until a reference is accepted.",
            "invalid_calibration",
        )
    _require_same_resolution(image, calibration)
    if calibration.homography is not None:
        return rectify(image, calibration)
    return image.copy()


def inspect_frame(
    image: np.ndarray,
    params: SegmentationParams,
    calibration: CalibrationProfile | None,
    *,
    source_name: str,
    camera_id: str | None,
) -> tuple[np.ndarray, InspectionBundle]:
    """Segment and measure one already captured frame."""

    if calibration is not None and not calibration.valid:
        raise VisionError(
            "Centimetres were not calculated because the calibration is invalid. Remove it or calibrate again.",
            "invalid_calibration",
        )
    working = prepare_working_image(image, calibration)
    reference_line = None
    if calibration is not None and calibration.method == "two_point" and calibration.exclude_reference_object:
        if len(calibration.reference_points) == 2:
            reference_line = tuple(calibration.reference_points)
    result = segment(working, params, allowed_mask=_measurement_mask(working, calibration),
                     reference_line=reference_line)
    geometry = None
    garment: list[Measurement] = []
    garment_category = None
    warnings: list[str] = []
    if calibration is None:
        warnings.append(f"{UNCALIBRATED_BANNER}: results are in pixels. Add a reference on the same plane before using centimetres.")
    elif calibration.method == "two_point":
        warnings.append(
            "Two-point calibration does not correct perspective. Use it only when the camera looks straight down onto the same plane as the reference."
        )
    elif calibration.method == "simulation":
        warnings.append("SIMULATION SCALE is assumed and does not correct perspective or establish physical size.")
    if not result.measurement_allowed:
        warnings.append(result.message)
    else:
        geometry = measure_geometry(result, calibration)
        rows = mask_rows(result.mask) if result.accuracy_claim else {}
        split = trouser_split(rows) if rows else None
        if split is not None:
            garment_category = "TROUSER"
            garment = estimate_trousers(rows, split, calibration)
        else:
            garment = estimate_garment(result.mask, result.contour, calibration,
                                       segmentation_reliable=result.accuracy_claim)
        if not result.accuracy_claim:
            warnings.append(result.message)
    bundle = InspectionBundle(
        source_name=source_name,
        camera_id=camera_id,
        original_shape=(int(image.shape[0]), int(image.shape[1])),
        working_shape=(int(working.shape[0]), int(working.shape[1])),
        segmentation=result,
        geometry=geometry,
        garment=garment,
        calibration_method=None if calibration is None else calibration.method,
        calibrated=calibration is not None and calibration.valid,
        perspective_corrected=bool(calibration and calibration.perspective_corrected),
        warnings=warnings,
        garment_category=garment_category,
    )
    return working, bundle


def measure_geometry(result: SegmentationResult, calibration: CalibrationProfile | None) -> GeometryReport:
    if result.contour is None or not result.measurement_allowed:
        raise VisionError(
            "Geometry was not calculated because the segmentation was not accepted.",
            "segmentation_failed",
        )
    contour = result.contour
    box = axis_aligned_box(contour)
    _center, (length, width), angle, corners = rotated_box(contour)
    center = centroid(contour)
    contour_area = area(contour)
    contour_perimeter = perimeter(contour)
    descriptors_raw = shape_descriptors(contour)
    calibrated = calibration is not None and calibration.valid
    accepted = result.accuracy_claim
    # Centimetres stay off the report when the outline was not accepted, even
    # if a scale exists. A questionable silhouette must not look like a size.
    report_cm = bool(accepted and calibrated)
    perspective = bool(report_cm and calibration and calibration.perspective_corrected)
    notes: list[str] = []
    if not calibrated:
        notes.append(f"{UNCALIBRATED_BANNER}: pixel geometry is shown and centimetres are omitted.")
    elif not accepted:
        notes.append("A scale is loaded, but centimetres were withheld because this outline was not accepted.")
    elif not calibration.perspective_corrected:
        notes.append("Scale assumes a fronto-parallel plane. Area and perimeter remain approximate.")
    if not accepted:
        notes.append("The outline is provisional, so these figures are not an accepted inspection measurement.")

    def length_cm(pixels: float) -> float | None:
        if not report_cm or calibration is None:
            return None
        return calibration.scale_length(pixels)

    def area_cm(pixels: float) -> float | None:
        if not report_cm or calibration is None:
            return None
        return calibration.scale_area(pixels)

    # A rectified homography defines the origin at the reference top-left.
    # Two-point scale has no origin, so the centroid stays in pixels only.
    centroid_cm = None
    if report_cm and perspective and calibration is not None:
        origin_x, origin_y = (0.0, 0.0)
        if calibration.reference_exclusion_points:
            reference = np.array([[calibration.reference_points[0]]], dtype=np.float64)
            origin_x, origin_y = cv2.perspectiveTransform(reference, np.asarray(calibration.homography))[0, 0]
        cx = (center[0] - origin_x) / calibration.pixels_per_cm
        cy = (center[1] - origin_y) / calibration.pixels_per_cm
        if cx is not None and cy is not None:
            centroid_cm = (cx, cy)

    diameter_cm = None
    if descriptors_raw["equivalent_diameter_px"] is not None:
        diameter_cm = length_cm(float(descriptors_raw["equivalent_diameter_px"]))
    descriptors = ShapeDescriptors(
        circularity=descriptors_raw["circularity"],
        solidity=descriptors_raw["solidity"],
        extent=descriptors_raw["extent"],
        rectangularity=descriptors_raw["rectangularity"],
        aspect_ratio=descriptors_raw["aspect_ratio"],
        equivalent_diameter_px=descriptors_raw["equivalent_diameter_px"],
        equivalent_diameter_cm=diameter_cm,
    )
    measurements = [
        _dim("axis_width", "Axis-aligned width", float(box[2]), length_cm(float(box[2])), accepted, False, calibrated, "Horizontal span of the upright bounding box."),
        _dim("axis_height", "Axis-aligned height", float(box[3]), length_cm(float(box[3])), accepted, False, calibrated, "Vertical span of the upright bounding box."),
        _dim("rotated_length", "Rotated length", length, length_cm(length), accepted, False, calibrated, "Longer side of the minimum-area rectangle."),
        _dim("rotated_width", "Rotated width", width, length_cm(width), accepted, False, calibrated, "Shorter side of the minimum-area rectangle."),
        _dim("perimeter", "Perimeter", contour_perimeter, length_cm(contour_perimeter), accepted, True, calibrated, "Contour perimeter. Approximate because the outline is a pixel boundary."),
        _dim("area", "Planar area", contour_area, area_cm(contour_area), accepted, True, calibrated, "Planar contour area. Approximate. This is not a surface area in 3D."),
        _dim(
            "equivalent_diameter",
            "Equivalent diameter",
            float(descriptors_raw["equivalent_diameter_px"] or 0.0),
            diameter_cm,
            accepted and descriptors_raw["equivalent_diameter_px"] is not None,
            True,
            calibrated,
            "Diameter of a circle with the same contour area. Approximate. Not a measured caliper diameter, and not a height.",
        ),
        _aspect(descriptors.aspect_ratio, accepted),
        _angle(angle, accepted),
        _count(result.object_count),
    ]
    outline = four_sided_outline(contour) if accepted else None
    if outline is not None:
        edges = np.linalg.norm(np.roll(outline, -1, axis=0) - outline, axis=1)
        side_a, side_b = (edges[:2] + edges[2:]) / 2
        for name, label, pixels in (
            ("outline_length", "Outline length", float(max(side_a, side_b))),
            ("outline_width", "Outline width", float(min(side_a, side_b))),
        ):
            measurements.append(_dim(
                name, label, pixels, length_cm(pixels), accepted, True, calibrated,
                "Average of two opposing edges of the detected four-sided outline.",
            ))
    return GeometryReport(
        object_count=result.object_count,
        centroid_px=center,
        centroid_cm=centroid_cm,
        axis_width_px=float(box[2]),
        axis_height_px=float(box[3]),
        axis_width_cm=length_cm(float(box[2])),
        axis_height_cm=length_cm(float(box[3])),
        rotated_length_px=length,
        rotated_width_px=width,
        rotated_length_cm=length_cm(length),
        rotated_width_cm=length_cm(width),
        perimeter_px=contour_perimeter,
        perimeter_cm=length_cm(contour_perimeter),
        area_px=contour_area,
        area_cm2=area_cm(contour_area),
        orientation_deg=angle,
        bbox=box,
        rotated_box=[(float(point[0]), float(point[1])) for point in corners],
        descriptors=descriptors,
        measurements=measurements,
        accuracy_claim=accepted,
        perspective_corrected=bool(calibrated and calibration and calibration.perspective_corrected),
        calibrated=calibrated,
        notes=notes,
        outline_corners=None if outline is None else [(float(x), float(y)) for x, y in outline],
    )


def distance_measurement(
    p1: tuple[float, float],
    p2: tuple[float, float],
    calibration: CalibrationProfile | None,
) -> Measurement:
    from core.garment_measurement import measure_manual

    return measure_manual("point_distance", p1, p2, calibration, label="Point distance")


def _require_same_resolution(image: np.ndarray, calibration: CalibrationProfile) -> None:
    if not calibration.image_width or not calibration.image_height:
        return
    height, width = image.shape[:2]
    if width != calibration.image_width or height != calibration.image_height:
        raise VisionError(
            f"The calibration belongs to a {calibration.image_width}×{calibration.image_height} frame, "
            f"but this frame is {width}×{height}. Calibrate again at the current resolution.",
            "calibration_resolution_mismatch",
        )


def _dim(name, label, pixels, centimetres, accepted, approximate, scale_loaded, note) -> Measurement:
    if not scale_loaded:
        note = f"{note} {UNCALIBRATED_BANNER}: centimetres were not calculated."
    if not accepted:
        withheld = " Centimetres were withheld because this outline was not accepted." if scale_loaded else ""
        note = note + " Not accepted as an accurate inspection value." + withheld
    return Measurement(
        name=name,
        label=label,
        value_px=float(pixels),
        value_cm=centimetres if accepted and scale_loaded else None,
        method=MeasurementMethod.GEOMETRY.value,
        valid=bool(accepted),
        physical_valid=bool(accepted and scale_loaded and centimetres is not None),
        approximate=approximate,
        quality_note=note.strip(),
        unit_note="cm2" if name == "area" else "cm",
    )


def _aspect(ratio: float | None, accepted: bool) -> Measurement:
    return Measurement(
        name="aspect_ratio",
        label="Aspect ratio",
        value_px=None if ratio is None else float(ratio),
        value_cm=None,
        method=MeasurementMethod.GEOMETRY.value,
        valid=bool(accepted and ratio is not None),
        physical_valid=False,
        approximate=False,
        quality_note="Longer rotated side divided by the shorter side. This is a relative shape value, not a centimetre measurement.",
        unit_note="ratio",
    )


def _angle(angle: float, accepted: bool) -> Measurement:
    return Measurement(
        name="orientation",
        label="Orientation",
        value_px=float(angle),
        value_cm=None,
        method=MeasurementMethod.GEOMETRY.value,
        valid=bool(accepted and math.isfinite(angle)),
        physical_valid=False,
        approximate=False,
        quality_note="Degrees clockwise from the image +x axis, folded into (-90, 90]. This is image-plane orientation, not a 3D pose.",
        unit_note="deg",
    )


def _count(count: int) -> Measurement:
    return Measurement(
        name="object_count",
        label="Object count",
        value_px=float(count),
        value_cm=None,
        method=MeasurementMethod.GEOMETRY.value,
        valid=True,
        physical_valid=False,
        approximate=False,
        quality_note="Connected outlines that passed the area filter. Overlapping same-colour items can merge into one outline.",
        unit_note="count",
    )

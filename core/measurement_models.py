"""Datatypes shared by the vision engine and the inspection UI.

Day 2 can persist these structures. This module does not talk to a database
and does not invent inspection records.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


UNCALIBRATED_BANNER = "UNCALIBRATED"
SCHEMA_VERSION = 1


class SegmentationStatus(str, Enum):
    OK = "ok"
    MULTIPLE = "multiple"
    LOW_CONTRAST = "low_contrast"
    NO_OBJECT = "no_object"
    CLIPPED = "clipped"
    TOO_MANY = "too_many"
    INCOMPLETE = "incomplete"
    MERGED = "merged"


FAILED_STATUSES = {
    SegmentationStatus.LOW_CONTRAST,
    SegmentationStatus.NO_OBJECT,
    SegmentationStatus.CLIPPED,
    SegmentationStatus.TOO_MANY,
    SegmentationStatus.INCOMPLETE,
}


class MeasurementMethod(str, Enum):
    AUTO = "AUTO"
    MANUAL = "MANUAL"
    GEOMETRY = "GEOMETRY"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass
class SegmentationParams:
    """Operator-adjustable classical segmentation parameters."""

    blur_kernel: int = 5
    threshold_mode: str = "otsu"
    adaptive_block: int = 31
    adaptive_c: int = 5
    invert: bool = False
    morph_kernel: int = 3
    morph_open: int = 1
    morph_close: int = 1
    canny_low: int = 50
    canny_high: int = 150
    min_area_ratio: float = 0.002
    max_objects: int = 8
    selected_index: int = 0

    def normalized(self) -> SegmentationParams:
        blur = _odd_at_least(self.blur_kernel, 1)
        block = _odd_at_least(self.adaptive_block, 3)
        morph = _odd_at_least(self.morph_kernel, 1)
        mode = self.threshold_mode if self.threshold_mode in {
            "otsu",
            "adaptive",
            "border_contrast",
            "canny",
        } else "otsu"
        canny_low = int(self.canny_low)
        canny_high = int(self.canny_high)
        if canny_low > canny_high:
            canny_low, canny_high = canny_high, canny_low
        return SegmentationParams(
            blur_kernel=blur,
            threshold_mode=mode,
            adaptive_block=block,
            adaptive_c=int(self.adaptive_c),
            invert=bool(self.invert),
            morph_kernel=morph,
            morph_open=max(0, int(self.morph_open)),
            morph_close=max(0, int(self.morph_close)),
            canny_low=canny_low,
            canny_high=canny_high,
            min_area_ratio=float(min(max(self.min_area_ratio, 0.0), 0.5)),
            max_objects=max(1, int(self.max_objects)),
            selected_index=max(0, int(self.selected_index)),
        )


def _odd_at_least(value: int, minimum: int) -> int:
    number = max(minimum, int(value))
    if number % 2 == 0:
        number += 1
    return number


@dataclass
class ContourCandidate:
    index: int
    area_px: float
    bbox: tuple[int, int, int, int]
    center: tuple[float, float]


@dataclass
class SegmentationResult:
    status: SegmentationStatus
    message: str
    mask: Any | None
    contour: Any | None
    candidates: list[ContourCandidate] = field(default_factory=list)
    selected_index: int = 0
    object_count: int = 0
    raw_component_count: int = 0
    measurement_allowed: bool = False
    accuracy_claim: bool = False
    touches_border: bool = False
    overlapping_boxes: bool = False
    possible_merged_objects: bool = False
    contrast: float = 0.0
    image_shape: tuple[int, int] = (0, 0)

    @property
    def failed(self) -> bool:
        return self.status in FAILED_STATUSES or not self.measurement_allowed


@dataclass
class CalibrationProfile:
    """Scale, and optionally a plane-to-image homography.

    ``pixels_per_cm`` is the scale of the image on which measurements are
    taken. For rectangle, fixed-table, and ArUco calibrations that image is
    the rectified plane. For two-point calibration it is the original image,
    and perspective is not corrected.
    """

    method: str
    valid: bool
    pixels_per_cm: float | None
    homography: list[list[float]] | None
    output_size: tuple[int, int] | None
    reference_width_cm: float | None
    reference_height_cm: float | None
    reference_length_cm: float | None
    reference_points: list[tuple[float, float]]
    timestamp: str
    camera_id: str | None
    source: str
    validation_messages: list[str]
    image_width: int | None
    image_height: int | None
    perspective_corrected: bool
    notes: str = ""
    schema_version: int = SCHEMA_VERSION
    reference_exclusion_points: list[tuple[float, float]] | None = None
    exclude_reference_object: bool = False

    def scale_length(self, pixels: float) -> float | None:
        if not self.valid or not self.pixels_per_cm or pixels < 0:
            return None
        return float(pixels) / float(self.pixels_per_cm)

    def scale_area(self, area_px: float) -> float | None:
        if not self.valid or not self.pixels_per_cm or area_px < 0:
            return None
        return float(area_px) / float(self.pixels_per_cm) ** 2

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Measurement:
    name: str
    label: str
    value_px: float | None
    value_cm: float | None
    method: str
    valid: bool
    physical_valid: bool
    approximate: bool
    quality_note: str
    points: list[tuple[float, float]] | None = None
    unit_note: str = ""
    landmarks: dict[str, tuple[float, float]] = field(default_factory=dict)
    landmark_methods: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ShapeDescriptors:
    circularity: float | None
    solidity: float | None
    extent: float | None
    rectangularity: float | None
    aspect_ratio: float | None
    equivalent_diameter_px: float | None
    equivalent_diameter_cm: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GeometryReport:
    """Planar measurements for one selected outline.

    Area, perimeter, and equivalent diameter are raster approximations.
    Length and width come from bounding boxes and, when fitted, four outline edges.
    No thickness, volume, or depth is reported.
    """

    object_count: int
    centroid_px: tuple[float, float] | None
    centroid_cm: tuple[float, float] | None
    axis_width_px: float | None
    axis_height_px: float | None
    axis_width_cm: float | None
    axis_height_cm: float | None
    rotated_length_px: float | None
    rotated_width_px: float | None
    rotated_length_cm: float | None
    rotated_width_cm: float | None
    perimeter_px: float | None
    perimeter_cm: float | None
    area_px: float | None
    area_cm2: float | None
    orientation_deg: float | None
    bbox: tuple[int, int, int, int] | None
    rotated_box: list[tuple[float, float]] | None
    descriptors: ShapeDescriptors
    measurements: list[Measurement]
    accuracy_claim: bool
    perspective_corrected: bool
    calibrated: bool
    notes: list[str] = field(default_factory=list)
    outline_corners: list[tuple[float, float]] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        return payload


@dataclass
class InspectionBundle:
    """Everything the review screen needs for the current frame."""

    source_name: str
    camera_id: str | None
    original_shape: tuple[int, int]
    working_shape: tuple[int, int]
    segmentation: SegmentationResult
    geometry: GeometryReport | None
    garment: list[Measurement]
    calibration_method: str | None
    calibrated: bool
    perspective_corrected: bool
    warnings: list[str] = field(default_factory=list)
    garment_category: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_name": self.source_name,
            "camera_id": self.camera_id,
            "original_shape": self.original_shape,
            "working_shape": self.working_shape,
            "segmentation_status": self.segmentation.status.value,
            "segmentation_message": self.segmentation.message,
            "object_count": self.segmentation.object_count,
            "measurement_allowed": self.segmentation.measurement_allowed,
            "accuracy_claim": self.segmentation.accuracy_claim,
            "geometry": None if self.geometry is None else self.geometry.to_dict(),
            "garment_category": self.garment_category,
            "garment": [item.to_dict() for item in self.garment],
            "calibration_method": self.calibration_method,
            "calibrated": self.calibrated,
            "perspective_corrected": self.perspective_corrected,
            "warnings": list(self.warnings),
        }

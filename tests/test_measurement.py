"""Geometry, scale, and segmentation checks against synthetic ground truth.

Tolerances are for raster contours, not a claim about a phone photograph.
A filled shape's contour usually sits about one pixel inside the painted span.
"""

from __future__ import annotations

import math

import cv2
import numpy as np
import pytest

from core.calibration import calibrate_rectangle, calibrate_two_point, rectify
from core.errors import VisionError
from core.garment_measurement import estimate_garment, measure_manual
from core.geometry import area, axis_aligned_box, euclidean, perimeter, rotated_box
from core.measurement_models import UNCALIBRATED_BANNER, SegmentationParams
from core.pipeline import distance_measurement, inspect_frame, measure_geometry
from core.segmentation import segment
from tests.synthetic_images import (
    circle_scene,
    clipped_scene,
    crisp_params,
    flat_shirt,
    low_contrast_scene,
    many_objects_scene,
    perspective_scene,
    rectangle_scene,
    rotated_rectangle_scene,
    shirt_with_visible_joins,
)


def _named(report, name):
    return next(item for item in report.measurements if item.name == name)


def test_two_point_scale_converts_pixels_to_centimetres():
    profile = calibrate_two_point((20, 40), (220, 40), 10.0, image_size=(400, 300), camera_id="test-cam")
    assert profile.valid
    assert profile.perspective_corrected is False
    assert profile.pixels_per_cm == pytest.approx(20.0)
    assert profile.scale_length(100) == pytest.approx(5.0)
    assert profile.scale_area(400) == pytest.approx(1.0)
    assert profile.camera_id == "test-cam"
    assert profile.method == "two_point"


def test_reference_outline_is_excluded_only_when_requested():
    image, _ = rectangle_scene()
    points = ((80, 60), (279, 60))
    profile = calibrate_two_point(*points, 20, image_size=(400, 300), exclude_reference_object=True)
    _, result = inspect_frame(image, crisp_params(), profile, source_name="reference-only", camera_id=None)
    assert result.segmentation.status.value == "no_object"
    assert result.geometry is None
    assert "Only the calibration reference" in result.segmentation.message
    profile = calibrate_two_point(*points, 20, image_size=(400, 300))
    _, result = inspect_frame(image, crisp_params(), profile, source_name="known-feature", camera_id=None)
    assert result.geometry.rotated_length_cm == pytest.approx(20.0, abs=0.2)
    assert result.geometry.rotated_width_cm == pytest.approx(20 * 99 / 199, abs=0.2)


def test_axis_aligned_rectangle_matches_known_pixel_size():
    image, truth = rectangle_scene()
    result = segment(image, crisp_params())
    assert result.status.value == "ok"
    assert result.accuracy_claim is True
    assert result.object_count == 1
    _x, _y, width, height = axis_aligned_box(result.contour)
    assert abs(width - truth["width"]) <= 2
    assert abs(height - truth["height"]) <= 2
    profile = calibrate_two_point((0, 0), (100, 0), 10.0, image_size=(400, 300))
    _working, bundle = inspect_frame(image, crisp_params(), profile, source_name="rectangle", camera_id="synthetic")
    geometry = bundle.geometry
    assert geometry is not None
    assert geometry.axis_width_cm == pytest.approx(width / 10.0)
    assert geometry.axis_height_cm == pytest.approx(height / 10.0)
    assert abs(geometry.axis_width_cm - 20.0) <= 0.2
    assert abs(geometry.axis_height_cm - 10.0) <= 0.2
    assert geometry.area_px == pytest.approx(200 * 100, rel=0.03)
    assert geometry.perimeter_px == pytest.approx(2 * (200 + 100), rel=0.03)
    assert geometry.orientation_deg == pytest.approx(0.0, abs=1.0)
    assert _named(geometry, "area").approximate is True
    assert _named(geometry, "aspect_ratio").value_px == pytest.approx(2.0, abs=0.05)


def test_rotated_rectangle_length_width_and_orientation():
    image, truth = rotated_rectangle_scene(25.0)
    result = segment(image, crisp_params())
    assert result.accuracy_claim is True
    _center, (length, width), angle, _corners = rotated_box(result.contour)
    assert length == pytest.approx(truth["length"], abs=6.0)
    assert width == pytest.approx(truth["width"], abs=6.0)
    assert angle == pytest.approx(truth["angle_deg"], abs=4.0)
    geometry = measure_geometry(result, None)
    assert geometry.rotated_length_cm is None
    assert UNCALIBRATED_BANNER in geometry.notes[0]


def test_small_object_above_area_filter_keeps_its_contrast():
    image = np.full((480, 640, 3), 240, dtype=np.uint8)
    cv2.rectangle(image, (220, 150), (255, 180), (20, 20, 20), cv2.FILLED)
    _, bundle = inspect_frame(image, SegmentationParams(), None, source_name="small-object", camera_id=None)
    assert bundle.segmentation.accuracy_claim, bundle.segmentation.message
    assert bundle.geometry.rotated_length_px == pytest.approx(35, abs=1)
    assert bundle.geometry.rotated_width_px == pytest.approx(30, abs=1)


def test_circle_area_perimeter_and_equivalent_diameter():
    image, truth = circle_scene(60)
    result = segment(image, crisp_params())
    assert result.accuracy_claim is True
    # Raster contours overstate a circle's perimeter and slightly miss its area.
    assert area(result.contour) == pytest.approx(truth["area"], rel=0.05)
    assert perimeter(result.contour) == pytest.approx(truth["perimeter"], rel=0.12)
    geometry = measure_geometry(result, None)
    expected_diameter = 2.0 * math.sqrt(area(result.contour) / math.pi)
    assert geometry.descriptors.equivalent_diameter_px == pytest.approx(expected_diameter, rel=0.01)
    assert geometry.descriptors.circularity > 0.85
    assert _named(geometry, "equivalent_diameter").approximate is True
    assert _named(geometry, "equivalent_diameter").value_cm is None


def test_perspective_rectification_preserves_object_scale():
    image, corners, truth = perspective_scene()
    profile = calibrate_rectangle(
        corners,
        truth["width_cm"],
        truth["height_cm"],
        image_size=(image.shape[1], image.shape[0]),
        camera_id="overhead",
    )
    assert profile.valid
    assert profile.perspective_corrected is True
    assert profile.homography is not None
    rectified = rectify(image, profile)
    assert rectified.shape[1] == profile.output_size[0]
    assert rectified.shape[0] == profile.output_size[1]
    _working, bundle = inspect_frame(
        image,
        crisp_params(),
        profile,
        source_name="warped-plane",
        camera_id="overhead",
    )
    geometry = bundle.geometry
    assert geometry is not None and geometry.accuracy_claim
    assert geometry.perspective_corrected is True
    length_cm = geometry.rotated_length_cm
    width_cm = geometry.rotated_width_cm
    assert length_cm == pytest.approx(truth["object_length_cm"], abs=0.45)
    assert width_cm == pytest.approx(truth["object_width_cm"], abs=0.45)


def test_two_point_distance_and_manual_garment_endpoints():
    profile = calibrate_two_point((0, 0), (50, 0), 5.0)
    distance = distance_measurement((10, 20), (10, 120), profile)
    assert distance.method == "MANUAL"
    assert distance.value_px == pytest.approx(100.0)
    assert distance.value_cm == pytest.approx(10.0)
    assert distance.valid and distance.physical_valid
    chest = measure_manual("chest_width", (5, 5), (85, 5), profile, label="Chest width")
    assert chest.method == "MANUAL"
    assert chest.value_cm == pytest.approx(8.0)
    assert chest.points == [(5.0, 5.0), (85.0, 5.0)]
    unscaled = measure_manual("sleeve_length_left", (0, 0), (30, 40), None, label="Sleeve length (left)")
    assert unscaled.value_cm is None
    assert unscaled.physical_valid is False
    assert UNCALIBRATED_BANNER in unscaled.quality_note
    collapsed = measure_manual("neck", (4, 4), (4, 4), profile, label="Neck")
    assert collapsed.valid is False
    assert collapsed.value_cm is None


def test_shirt_landmarks_are_not_the_outer_bounding_box():
    image = flat_shirt()
    result = segment(image, crisp_params())
    assert result.accuracy_claim is True, result.message
    profile = calibrate_two_point((0, 0), (100, 0), 10.0, image_size=(image.shape[1], image.shape[0]))
    garment = estimate_garment(result.mask, result.contour, profile, segmentation_reliable=True,
                               chest_offset_cm=2.5)
    by_name = {item.name: item for item in garment}
    chest = by_name["chest_width"]
    assert chest.method == "AUTO"
    assert chest.approximate is True
    assert chest.value_px is not None
    _x, _y, outer_w, _h = axis_aligned_box(result.contour)
    assert chest.value_px < outer_w * 0.7
    assert "bounding-box" in chest.quality_note.lower() or "torso" in chest.quality_note.lower()
    assert by_name["body_length"].method == "UNAVAILABLE"
    assert by_name["shoulder_width"].method == "UNAVAILABLE"
    assert by_name["sleeve_length_left"].method == "REVIEW_REQUIRED"
    assert by_name["sleeve_length_right"].method == "REVIEW_REQUIRED"
    assert by_name["sleeve_length_left"].value_px < outer_w
    assert by_name["neck"].method == "UNAVAILABLE"
    for item in garment:
        if item.method == "AUTO":
            assert item.value_cm is not None
            assert item.physical_valid


def test_shirt_width_lines_use_neck_shoulders_upper_chest_and_lower_waist():
    image = shirt_with_visible_joins()
    segmented = segment(image, crisp_params())
    assert segmented.accuracy_claim
    scale = calibrate_two_point((10, 10), (110, 10), 10, image_size=(450, 400))
    measurements = {item.name: item for item in estimate_garment(
        segmented.mask, segmented.contour, scale, segmentation_reliable=True, chest_offset_cm=2.5)}
    shoulder = measurements["shoulder_width"]
    chest = measurements["chest_width"]
    waist = measurements["waist"]
    neck = measurements["neck"]
    for item in (neck, shoulder, chest, waist):
        assert item.method == "AUTO"
        assert item.value_cm == pytest.approx(item.value_px / 10)
    assert all(72 <= point[1] <= 77 for point in neck.points)
    for measured, expected in zip(shoulder.points, [(150, 82), (300, 82)]):
        assert measured == pytest.approx(expected, abs=4)
    from core.garment_outline import mask_rows, shirt_armhole_row
    armhole = shirt_armhole_row(mask_rows(segmented.mask))
    assert all(point[1] == armhole + 25 for point in chest.points)
    assert all(243 <= point[1] < 285 for point in waist.points)
    assert chest.value_px > waist.value_px


@pytest.mark.parametrize(("long_sleeves", "cuffs"), [
    (False, ((87, 135), (363, 135))),
    (True, ((66, 240), (384, 239))),
])
def test_angled_sleeves_measure_from_shoulder_to_outer_cuff(long_sleeves, cuffs):
    image = shirt_with_visible_joins(long_sleeves=long_sleeves)
    result = segment(image, crisp_params())
    scale = calibrate_two_point((10, 10), (110, 10), 10, image_size=(450, 400))
    measurements = {item.name: item for item in estimate_garment(
        result.mask, result.contour, scale, segmentation_reliable=result.accuracy_claim)}
    for side, shoulder, cuff in zip(("left", "right"), ((150, 82), (300, 82)), cuffs):
        sleeve = measurements[f"sleeve_length_{side}"]
        assert not sleeve.valid and sleeve.approximate and sleeve.method == "REVIEW_REQUIRED"
        assert sleeve.points[0] == pytest.approx(shoulder, abs=4)
        assert sleeve.points[1] == pytest.approx(cuff, abs=4)
        assert sleeve.value_px == pytest.approx(math.dist(shoulder, cuff), abs=5)
        assert sleeve.value_cm is None
        opening = measurements[f"sleeve_opening_width_{side}"]
        expected_opening = math.hypot(30, 18) if long_sleeves else math.hypot(24, 33)
        assert opening.valid and opening.method == "AUTO"
        assert opening.points[0] == sleeve.points[-1]
        assert opening.value_px == pytest.approx(expected_opening, abs=3)
        assert opening.value_cm == pytest.approx(opening.value_px / 10)
        assert f"{side}_underarm_junction" in sleeve.landmarks


@pytest.mark.parametrize("long_sleeves", [False, True])
def test_sleeve_cuffs_detected_without_distinct_shoulder_bends(long_sleeves):
    image = shirt_with_visible_joins(long_sleeves=long_sleeves, smooth_shoulders=True)
    result = segment(image, crisp_params())
    measurements = {item.name: item for item in estimate_garment(
        result.mask, result.contour, None, segmentation_reliable=result.accuracy_claim)}
    cuffs = ((66, 240), (384, 239)) if long_sleeves else ((87, 135), (363, 135))
    for side, cuff in zip(("left", "right"), cuffs):
        sleeve = measurements[f"sleeve_length_{side}"]
        assert not sleeve.valid and sleeve.approximate and sleeve.method == "REVIEW_REQUIRED"
        assert sleeve.points[1] == pytest.approx(cuff, abs=4)
        assert "Verify the actual shoulder seam" in sleeve.quality_note
    assert not measurements["shoulder_width"].valid


@pytest.mark.parametrize("smooth_shoulders", [False, True])
def test_unresolved_right_cuff_does_not_hide_visible_left_sleeve(smooth_shoulders):
    image = shirt_with_visible_joins(long_sleeves=True, missing_right_cuff=True,
                                    smooth_shoulders=smooth_shoulders)
    result = segment(image, crisp_params())
    measurements = {item.name: item for item in estimate_garment(
        result.mask, result.contour, None, segmentation_reliable=result.accuracy_claim)}
    assert measurements["sleeve_length_left"].method == "REVIEW_REQUIRED"
    assert measurements["sleeve_length_left"].value_cm is None
    assert measurements["sleeve_length_right"].points is None
    assert measurements["sleeve_opening_width_left"].valid
    assert measurements["sleeve_opening_width_right"].points is None


@pytest.mark.parametrize("angle", [-18, 13, 19])
def test_rotated_sleeve_openings_stay_on_their_image_sides(angle):
    image = shirt_with_visible_joins(smooth_shoulders=True, asymmetric_sleeves=True)
    rotation = cv2.getRotationMatrix2D((225, 200), angle, 1)
    image = cv2.warpAffine(image, rotation, (450, 400), borderValue=(245, 245, 245))
    result = segment(image, crisp_params())
    measurements = {item.name: item for item in estimate_garment(
        result.mask, result.contour, None, segmentation_reliable=result.accuracy_claim)}
    for side, outer, inner in (
        ("left", (87, 135), (111, 168)),
        ("right", (370, 156), (338, 179)),
    ):
        opening = measurements[f"sleeve_opening_width_{side}"]
        assert opening.valid
        assert opening.points[0] == pytest.approx(rotation @ (*outer, 1), abs=5)
        assert opening.points[1] == pytest.approx(rotation @ (*inner, 1), abs=5)
        assert opening.value_px == pytest.approx(math.dist(outer, inner), abs=5)
        assert opening.value_cm is None
        sleeve = measurements[f"sleeve_length_{side}"]
        assert sleeve.value_cm is None and not sleeve.valid
        if sleeve.points:
            assert sleeve.points[-1] == opening.points[0]


def test_plain_rectangle_is_not_reported_as_a_shirt():
    image, truth = rectangle_scene()
    result = segment(image, crisp_params())
    garment = estimate_garment(result.mask, result.contour, None, segmentation_reliable=True)
    assert all(item.method == "UNAVAILABLE" for item in garment)
    assert all(item.value_px is None for item in garment)
    chest = next(item for item in garment if item.name == "chest_width")
    assert "bounding-box" in chest.quality_note.lower()
    assert truth["width"] != chest.value_px


def test_uncalibrated_inspection_hides_centimetres():
    image, _truth = rectangle_scene()
    _working, bundle = inspect_frame(image, crisp_params(), None, source_name="bare", camera_id=None)
    assert bundle.calibrated is False
    assert bundle.geometry is not None
    assert bundle.geometry.axis_width_cm is None
    assert bundle.geometry.area_cm2 is None
    assert any(UNCALIBRATED_BANNER in note for note in bundle.warnings)
    width = _named(bundle.geometry, "rotated_length")
    assert width.value_cm is None
    assert width.physical_valid is False
    assert UNCALIBRATED_BANNER in width.quality_note


def test_direct_contour_geometry_is_exact():
    contour = np.array([[[10, 20]], [[210, 20]], [[210, 80]], [[10, 80]]], dtype=np.float32)
    # OpenCV boundingRect covers inclusive pixel indices, so vertices at
    # x=10 and x=210 produce a 201-pixel box. Edge length stays 200.
    assert axis_aligned_box(contour) == (10, 20, 201, 61)
    assert area(contour) == pytest.approx(12000.0)
    assert perimeter(contour) == pytest.approx(520.0)
    _center, (length, width), angle, _corners = rotated_box(contour)
    assert length == pytest.approx(200.0, abs=0.2)
    assert width == pytest.approx(60.0, abs=0.2)
    assert angle == pytest.approx(0.0, abs=0.2)
    assert euclidean((0, 0), (3, 4)) == pytest.approx(5.0)

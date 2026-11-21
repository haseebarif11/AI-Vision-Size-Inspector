"""Annotated output is a real image, not a placeholder overlay."""

from __future__ import annotations

import numpy as np

from core.annotation import AnnotationOptions, _label_text, annotate
from core.calibration import calibrate_two_point
from core.image_processing import encode_png
from core.pipeline import inspect_frame
from tests.synthetic_images import crisp_params, rectangle_scene, shirt_with_visible_joins


def test_annotation_draws_on_a_copy_and_encodes():
    image, _truth = rectangle_scene()
    profile = calibrate_two_point((0, 0), (100, 0), 10.0, image_size=(400, 300))
    working, bundle = inspect_frame(image, crisp_params(), profile, source_name="rect", camera_id="synthetic")
    annotated = annotate(
        working,
        contour=bundle.segmentation.contour,
        mask=bundle.segmentation.mask,
        calibration=profile,
        measurements=bundle.geometry.measurements,
        rotated_box=bundle.geometry.rotated_box,
        centroid=bundle.geometry.centroid_px,
        orientation_deg=bundle.geometry.orientation_deg,
    )
    assert annotated.shape == working.shape
    assert not np.array_equal(annotated, working)
    payload = encode_png(annotated)
    assert payload.startswith(b"\x89PNG")


def test_overlay_labels_show_both_units_only_when_physical_scale_is_valid():
    from core.garment_measurement import measure_manual

    profile = calibrate_two_point((10, 10), (110, 10), 10.0, image_size=(400, 300))
    points = (20, 50), (120, 50)
    calibrated = measure_manual("shoulder_width", *points, profile)
    assert _label_text(calibrated, both_units=True) == "Shoulder width 10.00 cm (100.0 px)"
    uncalibrated = measure_manual("shoulder_width", *points, None)
    assert _label_text(uncalibrated, both_units=True) == "Shoulder width 100 px"


def test_combined_unit_shoulder_label_leaves_neck_line_visible():
    profile = calibrate_two_point((12, 30), (112, 30), 10, image_size=(450, 400))
    working, bundle = inspect_frame(shirt_with_visible_joins(), crisp_params(), profile,
                                    source_name="shirt", camera_id=None)
    annotated = annotate(working, measurements=bundle.garment, options=AnnotationOptions(show_both_units=True))
    neck = next(item for item in bundle.garment if item.name == "neck")
    y = round(neck.points[0][1])
    center_x = round(sum(point[0] for point in neck.points) / 2)
    assert tuple(annotated[y, center_x]) == (255, 180, 30)

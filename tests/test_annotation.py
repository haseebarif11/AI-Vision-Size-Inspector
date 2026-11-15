"""Annotated output is a real image, not a placeholder overlay."""

from __future__ import annotations

import numpy as np

from core.annotation import annotate
from core.calibration import calibrate_two_point
from core.image_processing import encode_png
from core.pipeline import inspect_frame
from tests.synthetic_images import crisp_params, rectangle_scene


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

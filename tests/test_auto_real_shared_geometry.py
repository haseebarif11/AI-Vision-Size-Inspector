"""Real automatic shirt pipeline uses the demo's exact pixel geometry and verified marker scale."""
import cv2
import numpy as np
import pytest
from pathlib import Path

from core.calibration import rectify
from core.calibration_target import TARGET_ID, TARGET_DICTIONARY, detect_printed_target
from core.demo_garment_measurement import inspect_tshirt, simulated_qc
from core.garment_inspection import check_scale

FIXTURE = Path(__file__).resolve().parents[1] / 'MODEL_INTEGRATION_ARTIFACTS' / 'demo_verification' / 'navy_user_original_original.png'


def test_real_mode_and_simulation_share_pixel_geometry():
    image = cv2.imread(str(FIXTURE))
    assert image is not None
    measured = inspect_tshirt(image)
    assert measured.body_length_px is not None and measured.chest_width_px is not None
    # The same pixel geometry supports an independent conversion; the target
    # does not determine the scale.
    qc = simulated_qc(measured, 16.0, {'body_length': 70, 'chest_width': 52,
                                       'body_length_lower_tolerance': 1,
                                       'body_length_upper_tolerance': 1,
                                       'chest_width_lower_tolerance': 1,
                                       'chest_width_upper_tolerance': 1})
    assert qc['measurements']['body_length']['pixels'] == measured.body_length_px


def test_printed_reference_calibration_requires_confirmation_and_correct_plane():
    if not hasattr(cv2, 'aruco'):
        pytest.skip('OpenCV ArUco unavailable')
    from unittest.mock import MagicMock
    image = np.full((1000, 1100, 3), 255, np.uint8)
    marker = cv2.aruco.generateImageMarker(
        cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, TARGET_DICTIONARY)), TARGET_ID, 100)
    image[20:120, 20:120] = cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)
    profile = detect_printed_target(image, camera_id='upload:test')
    assert profile.valid
    assert profile.pixels_per_cm > 0
    not_confirmed = check_scale(MagicMock(), profile, frame_size=(1100, 1000),
                                camera_id='upload:test', source_type='image_upload', same_frame=True,
                                reference_confirmed=False)
    assert not_confirmed.pixels_per_cm is None
    confirmed = check_scale(MagicMock(), profile, frame_size=(1100, 1000),
                            camera_id='upload:test', source_type='image_upload', same_frame=True,
                            reference_confirmed=True)
    assert confirmed.pixels_per_cm is not None
    rectified = rectify(image, profile)
    assert rectified.ndim == 3

"""Error paths. A rejected input must not come back as a centimetre measurement."""

from __future__ import annotations

import json
from io import BytesIO

import cv2
import numpy as np
import pytest
from PIL import Image

from core.calibration import calibrate_aruco, calibrate_fixed_table, calibrate_rectangle, calibrate_two_point, rectify
from core.camera import capture_from_device, read_video_frame, video_properties
from core.errors import VisionError
from core.image_processing import encode_png, load_image_bytes
from core.persistence import load_profile, save_profile
from core.pipeline import inspect_frame
from core.segmentation import segment
from tests.synthetic_images import clipped_scene, crisp_params, low_contrast_scene, many_objects_scene, rectangle_scene


class _Device:
    def __init__(self, opened: bool = True, frame: np.ndarray | None = None) -> None:
        self._opened = opened
        self._frame = frame

    def isOpened(self) -> bool:
        return self._opened

    def read(self):
        if self._frame is None:
            return False, None
        return True, self._frame


def test_zero_negative_and_short_references_are_rejected():
    zero = calibrate_two_point((0, 0), (100, 0), 0)
    negative = calibrate_two_point((0, 0), (100, 0), -5)
    close = calibrate_two_point((10, 10), (11, 10), 10)
    missing = calibrate_two_point((0,), (1, 1), 10)
    for profile in (zero, negative, close, missing):
        assert profile.valid is False
        assert profile.pixels_per_cm is None
        assert profile.scale_length(100) is None
    with pytest.raises(VisionError):
        euclidean_bad()


def euclidean_bad():
    from core.geometry import euclidean

    euclidean((1,), (2, 3))


def test_degenerate_and_misordered_corners_are_rejected():
    image_size = (400, 300)
    crossed = [(0, 0), (0, 100), (100, 0), (100, 100)]
    collinear = [(10, 10), (110, 10), (210, 10), (310, 12)]
    wrong_order = [(10, 10), (10, 80), (160, 80), (160, 10)]
    too_few = [(0, 0), (10, 0), (10, 10)]
    for corners in (crossed, collinear, wrong_order, too_few):
        profile = calibrate_rectangle(corners, 20, 10, image_size=image_size)
        assert profile.valid is False
        assert profile.homography is None
        assert profile.pixels_per_cm is None
    bad_size = calibrate_fixed_table([(0, 0), (100, 0), (100, 50), (0, 50)], 30, 0)
    assert bad_size.valid is False
    assert bad_size.method == "fixed_table"


def test_invalid_profile_is_not_saved_and_tampered_scale_is_ignored(tmp_path):
    rejected = calibrate_two_point((0, 0), (100, 0), -1)
    destination = tmp_path / "bad.json"
    with pytest.raises(VisionError) as exc:
        save_profile(rejected, destination)
    assert exc.value.code == "invalid_calibration"
    assert not destination.exists()

    valid = calibrate_fixed_table(
        [(20, 30), (220, 30), (220, 130), (20, 130)],
        20,
        10,
        camera_id="table-cam",
        image_size=(640, 480),
        timestamp="2026-01-01T00:00:00+00:00",
    )
    assert valid.valid
    path = save_profile(valid, tmp_path / "fixed_table.json")
    loaded = load_profile(path)
    assert loaded.valid
    assert loaded.method == "fixed_table"
    assert loaded.pixels_per_cm == pytest.approx(valid.pixels_per_cm, rel=1e-6)
    assert loaded.camera_id == "table-cam"
    assert loaded.timestamp == valid.timestamp

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["pixels_per_cm"] = 9999
    path.write_text(json.dumps(payload), encoding="utf-8")
    rebuilt = load_profile(path)
    assert rebuilt.pixels_per_cm == pytest.approx(valid.pixels_per_cm, rel=1e-6)
    assert rebuilt.pixels_per_cm != pytest.approx(9999)

    path.write_text("{", encoding="utf-8")
    with pytest.raises(VisionError):
        load_profile(path)
    with pytest.raises(VisionError):
        load_profile(tmp_path / "missing.json")


def test_low_contrast_clipped_and_crowded_scenes_are_not_measurements():
    low = segment(low_contrast_scene(), crisp_params())
    assert low.status.value == "low_contrast"
    assert low.measurement_allowed is False
    assert low.accuracy_claim is False
    _working, bundle = inspect_frame(low_contrast_scene(), crisp_params(), None, source_name="flat", camera_id=None)
    assert bundle.geometry is None
    assert bundle.garment == []

    clipped = segment(clipped_scene(), crisp_params())
    assert clipped.status.value == "clipped"
    assert clipped.touches_border is True
    assert clipped.measurement_allowed is False
    with pytest.raises(VisionError):
        from core.pipeline import measure_geometry

        measure_geometry(clipped, None)

    crowded = segment(many_objects_scene(), crisp_params(max_objects=3))
    assert crowded.status.value == "too_many"
    assert crowded.object_count > 3
    assert crowded.measurement_allowed is False
    assert crowded.contour is None


def test_multiple_objects_do_not_receive_automatic_garment_sizes():
    image = rectangle_scene()[0]
    cv2.rectangle(image, (300, 40), (360, 100), (10, 10, 10), thickness=-1)
    _working, bundle = inspect_frame(image, crisp_params(), None, source_name="two", camera_id=None)
    assert bundle.segmentation.status.value == "multiple"
    assert bundle.segmentation.accuracy_claim is False
    assert bundle.geometry is not None
    assert bundle.geometry.axis_width_cm is None
    assert bundle.geometry.accuracy_claim is False
    assert bundle.garment == [] or all(item.method == "UNAVAILABLE" for item in bundle.garment)


def test_empty_invalid_and_unsupported_images_are_rejected():
    with pytest.raises(VisionError) as empty:
        load_image_bytes(b"", "empty.png", max_bytes=1000)
    assert empty.value.code == "empty_image"
    with pytest.raises(VisionError) as kind:
        load_image_bytes(b"not-an-image", "photo.gif", max_bytes=1000)
    assert kind.value.code == "unsupported_format"
    png = encode_png(np.full((8, 8, 3), 255, dtype=np.uint8))
    with pytest.raises(VisionError) as small:
        load_image_bytes(png, "tiny.png", max_bytes=1000, min_edge=32)
    assert small.value.code == "image_too_small"
    with pytest.raises(VisionError) as huge:
        load_image_bytes(b"x" * 50, "big.jpg", max_bytes=10)
    assert huge.value.code == "file_too_large"
    with pytest.raises(VisionError):
        segment(np.zeros((0, 0, 3), dtype=np.uint8), crisp_params())
    with pytest.raises(VisionError) as bad_cal:
        inspect_frame(rectangle_scene()[0], crisp_params(), calibrate_two_point((0, 0), (10, 0), 0), source_name="x", camera_id=None)
    assert bad_cal.value.code == "invalid_calibration"


def test_resolution_mismatch_and_bad_video_and_missing_camera(tmp_path):
    image, _truth = rectangle_scene()
    profile = calibrate_rectangle(
        [(10, 10), (210, 12), (200, 120), (12, 110)],
        20,
        10,
        image_size=(image.shape[1], image.shape[0]),
    )
    assert profile.valid
    other = np.full((120, 160, 3), 255, dtype=np.uint8)
    with pytest.raises(VisionError) as mismatch:
        rectify(other, profile)
    assert mismatch.value.code == "calibration_resolution_mismatch"

    with pytest.raises(VisionError) as missing:
        video_properties(tmp_path / "missing.mp4")
    assert missing.value.code == "video_decode"
    with pytest.raises(VisionError) as suffix:
        video_properties(tmp_path / "clip.txt")
    assert suffix.value.code == "unsupported_format"
    with pytest.raises(VisionError) as camera:
        capture_from_device(_Device(opened=False), camera_label="Camera 0")
    assert camera.value.code == "camera_unavailable"
    assert "Upload" in camera.value.message
    with pytest.raises(VisionError) as empty_frame:
        capture_from_device(_Device(frame=None), camera_label="Camera 1")
    assert empty_frame.value.code == "camera_unavailable"


def test_perspective_rectification_restores_known_plane_dimensions():
    from tests.synthetic_images import perspective_scene

    image, corners, truth = perspective_scene()
    profile = calibrate_rectangle(corners, truth["width_cm"], truth["height_cm"],
                                  image_size=(image.shape[1], image.shape[0]))
    assert profile.valid and profile.perspective_corrected
    plane = rectify(image, profile)
    foreground = np.where(plane[:, :, 0] < 100)
    width_cm = (foreground[1].max() - foreground[1].min()) / profile.pixels_per_cm
    height_cm = (foreground[0].max() - foreground[0].min()) / profile.pixels_per_cm
    assert width_cm == pytest.approx(truth["object_length_cm"], abs=0.25)
    assert height_cm == pytest.approx(truth["object_width_cm"], abs=0.25)


def test_video_frame_can_be_selected_without_measuring_it(tmp_path):
    path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (64, 48))
    if not writer.isOpened():
        pytest.skip("This OpenCV build cannot write an MJPG test video")
    frame = np.full((48, 64, 3), 230, dtype=np.uint8)
    cv2.rectangle(frame, (8, 8), (40, 30), (0, 0, 0), thickness=-1)
    for _ in range(4):
        writer.write(frame)
    writer.release()
    info = video_properties(path)
    assert int(info["frame_count"]) >= 1
    read = read_video_frame(path, 0)
    assert read.shape == (48, 64, 3)
    with pytest.raises(VisionError):
        read_video_frame(path, 50)


def test_exif_orientation_is_applied_before_measurement():
    image = Image.new("RGB", (80, 30), (255, 255, 255))
    image.putpixel((0, 15), (0, 0, 0))
    exif = Image.Exif()
    exif[274] = 6
    buffer = BytesIO()
    image.save(buffer, format="JPEG", exif=exif.tobytes())
    loaded = load_image_bytes(buffer.getvalue(), "phone.jpg", max_bytes=2_000_000, min_edge=8)
    assert loaded.shape[1] == 30
    assert loaded.shape[0] == 80
    assert loaded.dtype == np.uint8


def test_aruco_marker_sets_a_square_scale_when_the_module_exists():
    from core.calibration import aruco_available

    if not aruco_available():
        pytest.skip("This OpenCV build has no ArUco detector")
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    if hasattr(cv2.aruco, "generateImageMarker"):
        marker = cv2.aruco.generateImageMarker(dictionary, 3, 160)
    else:
        marker = cv2.aruco.drawMarker(dictionary, 3, 160)
    canvas = np.full((360, 360), 255, dtype=np.uint8)
    canvas[100:260, 100:260] = marker
    color = cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR)
    profile = calibrate_aruco(color, 4.0, marker_id=3, camera_id="marker-cam")
    assert profile.valid, profile.validation_messages
    assert profile.method == "aruco"
    assert profile.perspective_corrected is True
    assert profile.pixels_per_cm == pytest.approx(160 / 4.0, rel=0.08)
    missing = calibrate_aruco(color, 4.0, marker_id=40)
    assert missing.valid is False
    assert missing.pixels_per_cm is None
    bad_size = calibrate_aruco(color, 0)
    assert bad_size.valid is False


def test_aruco_rejects_small_detected_marker(monkeypatch):
    from core import calibration

    if not calibration.aruco_available():
        pytest.skip("This OpenCV build has no ArUco detector")
    corners = np.array([[[30, 30], [40, 30], [40, 40], [30, 40]]], dtype=np.float32)
    monkeypatch.setattr(calibration, "_detect_markers", lambda *_: (corners, np.array([[1]], dtype=np.int32)))
    profile = calibrate_aruco(np.zeros((100, 100, 3), dtype=np.uint8), 4.0, marker_id=1)
    assert not profile.valid and profile.pixels_per_cm is None
    assert any("too small" in message for message in profile.validation_messages)

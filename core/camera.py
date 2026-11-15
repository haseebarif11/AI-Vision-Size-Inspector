"""Local webcam and video-file capture.

Grabbing a frame does not measure it. The inspection pipeline runs only when
the operator asks to process the captured frame. If the webcam cannot be
opened, the caller still has image upload.
"""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np

from core.errors import VisionError
from core.image_processing import ALLOWED_VIDEO_EXTENSIONS


def open_webcam(index: int):
    api = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
    return cv2.VideoCapture(int(index), api)


def capture_from_device(device, *, camera_label: str) -> np.ndarray:
    """Read one BGR frame from an already constructed capture device."""

    if device is None or not device.isOpened():
        raise VisionError(
            f"{camera_label} is not available. Upload a PNG or JPEG, or choose another camera index. Measurement was not started.",
            "camera_unavailable",
        )
    ok, frame = device.read()
    if not ok or frame is None or frame.size == 0:
        raise VisionError(
            f"{camera_label} opened but did not return a frame. Upload a photograph instead.",
            "camera_unavailable",
        )
    return frame


def capture_webcam_frame(index: int = 0) -> np.ndarray:
    device = open_webcam(index)
    try:
        return capture_from_device(device, camera_label=f"Camera {index}")
    finally:
        device.release()


def video_properties(path: Path) -> dict[str, float | int]:
    path = Path(path)
    if path.suffix.lower() not in ALLOWED_VIDEO_EXTENSIONS:
        raise VisionError(
            "The video input must be a local MP4 or another file OpenCV can read (MP4, MOV, AVI, MKV).",
            "unsupported_format",
        )
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise VisionError(
                "The video could not be decoded. Export an MP4 (H.264 or MJPEG) and try again.",
                "video_decode",
            )
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0)
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if frame_count <= 0 or width <= 0 or height <= 0:
            raise VisionError(
                "The video opened but its frame count or size could not be read.",
                "video_decode",
            )
        return {"frame_count": frame_count, "fps": fps, "width": width, "height": height}
    finally:
        capture.release()


def read_video_frame(path: Path, frame_index: int) -> np.ndarray:
    path = Path(path)
    info = video_properties(path)
    count = int(info["frame_count"])
    if frame_index < 0 or frame_index >= count:
        raise VisionError(
            f"Frame {frame_index} is outside this video (0 to {count - 1}).",
            "video_decode",
        )
    capture = cv2.VideoCapture(str(path))
    try:
        capture.set(cv2.CAP_PROP_POS_FRAMES, int(frame_index))
        ok, frame = capture.read()
        if not ok or frame is None:
            raise VisionError(
                f"Frame {frame_index} could not be decoded from {path.name}.",
                "video_decode",
            )
        return frame
    finally:
        capture.release()

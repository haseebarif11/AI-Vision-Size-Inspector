"""Local webcam and video-file capture.

Grabbing a frame does not measure it. The inspection pipeline runs only when
the operator asks to process the captured frame. If the webcam cannot be
opened, the caller still has image upload.
"""

from __future__ import annotations

import os
import ipaddress
from urllib.parse import urlparse
from pathlib import Path

import cv2
import numpy as np

from core.errors import VisionError
from core.image_processing import ALLOWED_VIDEO_EXTENSIONS


def validate_remote_stream_url(url: str) -> tuple[str, str]:
    """Accept camera URLs on loopback/private/link-local networks only.

    DNS names are intentionally limited to localhost and `.local` mDNS names;
    public hosts are refused. Credentials, queries, and fragments are rejected
    so secrets are not persisted in UI state or inspection history.
    """
    raw = str(url or "").strip()
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port or {"rtsp": 554, "rtsps": 322, "http": 80, "https": 443}.get(parsed.scheme)
        if parsed.scheme not in {"rtsp", "rtsps", "http", "https"}:
            raise ValueError
        if not host or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError
        if port is None or not 1 <= port <= 65535:
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
            permitted_host = (address.is_private or address.is_loopback or address.is_link_local) and not (
                address.is_unspecified or address.is_multicast or address.is_reserved
            )
        except ValueError:
            permitted_host = host == "localhost" or host.endswith(".local")
        if not permitted_host or any(part == ".." for part in parsed.path.split("/")):
            raise ValueError
        camera_id = f"{host}:{port}"
        return raw, camera_id
    except (ValueError, TypeError) as exc:
        raise VisionError(
            "Camera stream URL must use RTSP(S)/HTTP(S) on a private, loopback, link-local, or .local host; credentials, query strings, and public hosts are refused.",
            "invalid_camera_url",
        ) from exc


def capture_remote_stream_frame(url: str, *, timeout_ms: int = 3000) -> tuple[np.ndarray, str]:
    """Read one frame from a validated private-network camera URL and release it."""
    safe_url, camera_id = validate_remote_stream_url(url)
    timeout_ms = int(min(max(timeout_ms, 500), 10000))
    params = [
        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms,
        cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms,
    ]
    capture = None
    try:
        capture = cv2.VideoCapture(safe_url, cv2.CAP_FFMPEG, params)
        if not capture.isOpened():
            raise VisionError("The validated camera stream is unavailable or could not be opened.", "camera_unavailable")
        ok, frame = capture.read()
        if not ok or frame is None or frame.size == 0:
            raise VisionError("The camera stream returned no readable frame.", "camera_unavailable")
        return frame, camera_id
    except VisionError:
        raise
    except Exception as exc:
        raise VisionError("The camera stream could not be read with the available OpenCV backend.", "camera_unavailable") from exc
    finally:
        if capture is not None:
            capture.release()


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

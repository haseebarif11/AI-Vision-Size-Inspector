"""Optional Frigate adapter. Object metadata is never treated as physical size."""

from __future__ import annotations

import logging
import os
import re
import time
from urllib.parse import quote
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import cv2
import numpy as np
import requests

logger = logging.getLogger(__name__)


class FrigateError(RuntimeError):
    pass


@dataclass(frozen=True)
class FrigateSettings:
    base_url: str
    username: str | None = None
    password: str | None = None
    bearer_token: str | None = None
    timeout_seconds: float = 3.0
    retries: int = 1

    @classmethod
    def from_env(cls) -> "FrigateSettings | None":
        url = os.getenv("FRIGATE_URL", "").strip()
        if not url:
            return None
        try:
            timeout = min(max(float(os.getenv("FRIGATE_TIMEOUT_SECONDS", "3")), 0.25), 30)
            retries = min(max(int(os.getenv("FRIGATE_RETRIES", "1")), 0), 3)
        except ValueError as exc:
            raise FrigateError("Frigate timeout/retry configuration is invalid.") from exc
        return cls(url, os.getenv("FRIGATE_USERNAME"), os.getenv("FRIGATE_PASSWORD"),
                   os.getenv("FRIGATE_BEARER_TOKEN"), timeout, retries)


@dataclass
class CameraFrame:
    image_bgr: np.ndarray
    camera_id: str
    source_type: str
    captured_at: float
    object_metadata: list[dict[str, Any]]


class FrigateClient:
    """API uses documented Frigate routes; RTSP restream uses documented go2rtc port/path."""

    def __init__(self, settings: FrigateSettings, session: requests.Session | None = None):
        parsed = urlparse(settings.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise FrigateError("Frigate base URL must be an http(s) URL without embedded credentials.")
        self.settings = settings
        self.base = settings.base_url.rstrip("/")
        self.session = session or requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        if settings.bearer_token:
            self.session.headers["Authorization"] = f"Bearer {settings.bearer_token}"
        elif settings.username and settings.password:
            self.session.auth = (settings.username, settings.password)

    def _get(self, path: str, *, stream: bool = False) -> requests.Response:
        last_error = None
        for attempt in range(self.settings.retries + 1):
            try:
                response = self.session.get(self.base + path, timeout=self.settings.timeout_seconds, stream=stream)
                response.raise_for_status()
                return response
            except requests.RequestException as exc:
                last_error = exc
                if attempt < self.settings.retries:
                    time.sleep(min(0.15 * (attempt + 1), 0.5))
        logger.info("Frigate request failed (%s)", type(last_error).__name__ if last_error else "unknown")
        raise FrigateError("Frigate is unavailable or the requested camera endpoint failed.") from last_error

    def test_connection(self) -> bool:
        response = self._get("/api/version")
        try:
            version = response.json()
        except requests.RequestException as exc:
            raise FrigateError("Frigate returned an unreadable API version response.") from exc
        if not isinstance(version, (dict, str)):
            raise FrigateError("Frigate returned an unexpected API version response.")
        return response.ok

    def list_cameras(self) -> list[str]:
        payload = _json_payload(self._get("/api/config"))
        cameras = payload.get("cameras", {}) if isinstance(payload, dict) else {}
        if not isinstance(cameras, dict):
            raise FrigateError("Frigate camera configuration response is not in the expected format.")
        return sorted(name for name in cameras if _valid_camera_id(name))

    def get_detection_metadata(self, camera_id: str, limit: int = 25) -> list[dict[str, Any]]:
        """Return recent event metadata, explicitly separate from physical measurements."""
        camera = _camera_id(camera_id)
        payload = _json_payload(self._get(f"/api/events?camera={quote(camera, safe='')}&limit={min(max(int(limit), 1), 100)}"))
        return payload if isinstance(payload, list) else []

    def still_frame(self, camera_id: str) -> CameraFrame:
        camera = _camera_id(camera_id)
        response = self._get(f"/api/{quote(camera, safe='')}/latest.jpg", stream=True)
        content_length = response.headers.get("Content-Length")
        if content_length:
            try:
                if int(content_length) > 20 * 1024 * 1024:
                    response.close()
                    raise FrigateError("Frigate snapshot exceeds the 20 MB image limit.")
            except ValueError as exc:
                response.close()
                raise FrigateError("Frigate snapshot has an invalid content length.") from exc
        chunks: list[bytes] = []
        total = 0
        try:
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > 20 * 1024 * 1024:
                    raise FrigateError("Frigate snapshot exceeds the 20 MB image limit.")
                chunks.append(chunk)
        except requests.RequestException as exc:
            raise FrigateError("Frigate snapshot could not be downloaded within the configured timeout.") from exc
        finally:
            response.close()
        raw = b"".join(chunks)
        image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            raise FrigateError("Frigate returned an unreadable still image.")
        return CameraFrame(image, camera, "frigate_snapshot", time.time(), [])

    def restream_url(self, camera_id: str) -> str:
        camera = _camera_id(camera_id)
        host = urlparse(self.base).hostname
        return f"rtsp://{host}:8554/{camera}"

    def read_restream_frame(self, camera_id: str) -> CameraFrame:
        # go2rtc stream names are verified through Frigate's documented listing API.
        streams = _json_payload(self._get("/api/go2rtc/streams"))
        if not isinstance(streams, dict) or camera_id not in streams:
            raise FrigateError("No matching go2rtc restream is configured for this camera.")
        timeout_ms = int(min(max(self.settings.timeout_seconds * 1000, 500), 10000))
        capture = cv2.VideoCapture(
            self.restream_url(camera_id),
            cv2.CAP_FFMPEG,
            [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms,
             cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms],
        )
        try:
            if not capture.isOpened():
                raise FrigateError("Frigate RTSP restream could not be opened.")
            ok, image = capture.read()
            if not ok or image is None or image.size == 0:
                raise FrigateError("Frigate RTSP restream returned no frame.")
            return CameraFrame(image, camera_id, "frigate_restream", time.time(), [])
        finally:
            capture.release()


def _valid_camera_id(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(value)))


def _camera_id(value: str) -> str:
    if not _valid_camera_id(value):
        raise FrigateError("Camera identifier contains unsupported characters.")
    return value


def _json_payload(response: requests.Response) -> Any:
    try:
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        raise FrigateError("Frigate returned an unreadable API response.") from exc

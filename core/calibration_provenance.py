"""Pure helpers that keep frame-bound manual and station calibration evidence distinct."""

from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any


def frame_identity(source_name: str | None, camera_id: str | None, captured_at: Any,
                   width: int, height: int) -> tuple[str | None, str | None, str, int, int]:
    """Return a stable-for-session identity for the exact captured frame."""
    return (source_name, camera_id, str(captured_at), int(width), int(height))


def station_profile_action(state: MutableMapping[str, Any], identity: tuple,
                           station_id: int, profile_id: int) -> str:
    """Choose whether UI should reuse, load, or preserve a per-frame override."""
    if state.get("station_profile_cleared_frame") == identity:
        return "cleared"
    calibration = state.get("calibration")
    if (state.get("manual_calibration_frame") == identity
            and calibration is not None and calibration.valid
            and state.get("station_calibration_profile_id") is None):
        return "manual_override"
    if (state.get("station_profile_frame") == identity
            and state.get("station_id") == station_id
            and state.get("station_calibration_profile_id") == profile_id
            and state.get("station_profile_source_id") == identity[1]
            and state.get("station_profile_resolution") == (identity[-2], identity[-1])
            and calibration is not None and calibration.valid):
        return "reuse"
    return "load"


def station_frame_compatible(source_identifier: str | None, frame_source_id: str | None,
                             expected_size: tuple[int, int], actual_size: tuple[int, int],
                             *, source_type: str | None = None) -> bool:
    """Permit a fixed profile only for its exact configured source and full frame geometry.

    Uploaded images are never station-compatible, even if their dimensions and
    operator-entered source string happen to match a camera identifier.
    """
    return bool(
        source_identifier
        and frame_source_id == source_identifier
        and tuple(expected_size) == tuple(actual_size)
        and source_type in {"local_webcam", "remote_camera", "frigate_snapshot", "frigate_restream"}
    )


def manual_calibration_compatible(calibration: Any, frame_size: tuple[int, int],
                                 source_type: str | None) -> bool:
    """A two-point, marker, or rectangle calibration is bound to its source frame geometry."""
    if calibration is None or not calibration.valid:
        return False
    if (calibration.image_width, calibration.image_height) != tuple(frame_size):
        return False
    if source_type in {"image_upload", "browser_camera", "video_frame", "synthetic", "unknown"}:
        return calibration.method in {"two_point", "rectangle", "aruco", "grid", "fixed_table"}
    return calibration.method in {"two_point", "rectangle", "aruco", "grid", "fixed_table"}


def mark_manual_override(state: MutableMapping[str, Any], identity: tuple) -> None:
    """Attribute current calibration to this frame alone, never a station profile."""
    state["station_id"] = None
    state["station_calibration_profile_id"] = None
    state["manual_calibration_frame"] = identity
    state["station_profile_cleared_frame"] = None


def mark_calibration_cleared(state: MutableMapping[str, Any], identity: tuple) -> None:
    """Suppress automatic station reload for an explicit clear on this frame."""
    state["calibration"] = None
    state["station_id"] = None
    state["station_calibration_profile_id"] = None
    state["manual_calibration_frame"] = None
    state["station_profile_cleared_frame"] = identity


def mark_station_profile_loaded(state: MutableMapping[str, Any], identity: tuple,
                                station_id: int, profile_id: int, calibration: Any,
                                source_identifier: str) -> None:
    state["calibration"] = calibration
    state["station_id"] = station_id
    state["station_calibration_profile_id"] = profile_id
    state["station_profile_frame"] = identity
    state["station_profile_source_id"] = source_identifier
    state["station_profile_resolution"] = (identity[-2], identity[-1])
    state["manual_calibration_frame"] = None
    state["station_profile_cleared_frame"] = None


def clear_station_provenance(state: MutableMapping[str, Any], *, preserve_manual: bool = False) -> None:
    """Remove station linkage when the active calibration is not that profile."""
    manual_frame = state.get("manual_calibration_frame") if preserve_manual else None
    state["station_id"] = None
    state["station_calibration_profile_id"] = None
    state["station_profile_frame"] = None
    state["station_profile_source_id"] = None
    state["station_profile_resolution"] = None
    state["manual_calibration_frame"] = manual_frame

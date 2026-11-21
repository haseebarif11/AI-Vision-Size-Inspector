"""Measurement studio. Capture stays separate from processing."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import replace
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

import pandas as pd
import cv2
import streamlit as st

from config.settings import PROJECT_ROOT
from core.annotation import AnnotationOptions, annotate
from core.calibration import aruco_available, calibrate_aruco, calibrate_grid, calibrate_rectangle, calibrate_two_point
from core.calibration_target import TARGET_SOURCE, detect_printed_target, printable_target_pdf
from core.calibration_provenance import (
    clear_station_provenance,
    frame_identity,
    mark_calibration_cleared,
    mark_manual_override,
    mark_station_profile_loaded,
    manual_calibration_compatible,
    station_frame_compatible,
    station_profile_action,
)
from core.camera import capture_remote_stream_frame, capture_webcam_frame, read_video_frame, validate_remote_stream_url, video_properties
from core.decision_engine import COMPLIANCE_SCORE_DEFINITION, evaluate_inspection, match_dimension_key
from core.errors import VisionError
from core.garment_measurement import GARMENT_FIELDS, measure_manual
from core.image_processing import ALLOWED_VIDEO_EXTENSIONS, encode_png, load_image_bytes, validate_image, write_png
from core.inspection_overlay import render_inspection_overlay
from core.inspection_service import execute_and_record_inspection
from core.measurement_models import SegmentationParams
from core.pipeline import distance_measurement, inspect_frame, prepare_working_image
from database.engine import get_db_session, init_db
from database.repositories import (
    InspectionRepository,
    ProductRepository,
    ProductVariantRepository,
    SpecificationRepository,
    StationRepository,
)
from ui.components import collect_points, format_measurement, guard, measurement_table, reset_points, show_bgr
from ui.garment import render_garment_inspection
from ui.styles import banner

A4_DIMENSIONS_CM = (29.7, 21.0)


def render_studio() -> None:
    st.title("Measurement studio")
    st.caption("Add a photo to measure an object or the distance between two points.")
    capture, calibrate, measure_tab, review, qc_tab, garment_tab = st.tabs(
        ["Capture", "Calibrate", "Measure", "Review & export", "Quality inspection", "Garment inspection"]
    )
    with capture:
        capture_result = _capture_tab()
    with calibrate:
        _calibrate_tab()
    with measure_tab:
        image = st.session_state.get("captured_bgr")
        if image is None:
            st.info("Add a photo in Capture to start measuring.")
        else:
            mode = st.radio("Measurement", ["Object outline", "Two-point distance"],
                            key="measurement_mode", horizontal=True)
            if mode == "Two-point distance":
                _measure_point_distance(image)
            else:
                _measurement_controls()
                _measurement_results()
    with capture_result.container():
        _capture_preview()
    with review:
        _review_tab()
    with qc_tab:
        _quality_inspection_tab()
    with garment_tab:
        image = st.session_state.get("captured_bgr")
        identity = _current_frame_identity(image) if image is not None else None
        render_garment_inspection(image, identity, _outline_params(st.session_state.settings, min_area_ratio=0.002))


def _capture_tab():
    settings = st.session_state.settings
    upload = st.file_uploader(
        "Upload a photo to measure it", type=["png", "jpg", "jpeg"], key="measurement_photo",
        on_change=lambda: st.session_state.update(photo_upload_changed=True),
    )
    if st.session_state.pop("photo_upload_changed", False):
        if upload is None:
            if st.session_state.get("capture_source_type") == "image_upload":
                store_captured_frame(None, None, None, None)
        else:
            image = guard(lambda: load_image_bytes(
                upload.getvalue(), upload.name,
                max_bytes=settings.max_upload_bytes(),
                min_edge=settings.min_edge,
                max_edge=settings.max_edge,
            ))
            if image is not None:
                store_captured_frame(image, upload.name, f"upload:{upload.name}", "image_upload")
                _measure_current_frame(_outline_params(settings))
            elif st.session_state.get("capture_source_type") == "image_upload":
                store_captured_frame(None, None, None, None)
    preview = st.empty()
    st.subheader("Browser camera")
    snapshot = st.camera_input("Take a snapshot in the browser")
    if snapshot is not None and st.button("Use browser snapshot"):
        image = guard(
            lambda: load_image_bytes(
                snapshot.getvalue(),
                "snapshot.jpg",
                max_bytes=settings.max_upload_bytes(),
                min_edge=settings.min_edge,
                max_edge=settings.max_edge,
            )
        )
        if image is not None:
            store_captured_frame(image, "browser-snapshot.jpg", settings.camera_name, "browser_camera")
            st.success("Photo ready. Open Calibrate or Measure.")
    with st.expander("Other capture sources"):
        _other_capture_sources()
    return preview


def _capture_preview() -> None:
    image = st.session_state.get("captured_bgr")
    if image is None:
        return
    inspection = st.session_state.get("inspection")
    if inspection is not None and st.session_state.get("capture_source_type") == "image_upload":
        _show_outline_result(inspection, st.session_state.working_bgr)
        if inspection.geometry is not None:
            return
    show_bgr(image, f"{st.session_state.get('source_name', '')} · {image.shape[1]}×{image.shape[0]} · Source ID {st.session_state.get('camera_id')}")


def _other_capture_sources() -> None:
    settings = st.session_state.settings
    st.subheader("Local webcam")
    st.caption("If this camera cannot be opened, upload remains available. One frame is grabbed and the camera is released.")
    if st.button("Grab one webcam frame"):
        image = guard(lambda: capture_webcam_frame(int(settings.camera_index)))
        if image is not None:
            checked = guard(
                lambda: validate_image(image, min_edge=settings.min_edge, max_edge=settings.max_edge)
            )
            if checked is not None:
                store_captured_frame(checked, f"webcam-{settings.camera_index}", f"{settings.camera_name}:{settings.camera_index}", "local_webcam")
                st.success("Webcam frame stored. It has not been measured yet.")
    st.subheader("Private-network RTSP/HTTP camera")
    st.caption("Only private, loopback, link-local or .local camera hosts are allowed. Public hosts and embedded credentials are refused. One-shot and 2-second periodic snapshots use a bounded read timeout.")
    stream_url = st.text_input("Camera stream URL", key="remote_stream_url", placeholder="rtsp://192.168.1.20:554/stream")
    stream_col, preview_col = st.columns(2)
    if stream_col.button("Grab one remote camera frame"):
        try:
            raw_frame, camera_id = capture_remote_stream_frame(stream_url)
            checked = validate_image(raw_frame, min_edge=settings.min_edge, max_edge=settings.max_edge)
            store_captured_frame(checked, f"remote-stream:{camera_id}", camera_id, "remote_camera")
            st.success("One frame captured. Review and process it when ready; the stream was released.")
        except VisionError as exc:
            st.warning(exc.message)
    if preview_col.button("Start 2-second snapshot preview"):
        try:
            validate_remote_stream_url(stream_url)
            st.session_state.remote_preview_active = True
            st.session_state.remote_preview_url = stream_url.strip()
            st.success("Periodic snapshots started. No inspection records are created until you capture and save explicitly.")
        except VisionError as exc:
            st.warning(exc.message)
    _remote_snapshot_preview()
    st.subheader("Video file")
    video = st.file_uploader("MP4 or other local video", type=["mp4", "m4v", "mov", "avi", "mkv"])
    if video is not None:
        if Path(video.name).suffix.lower() not in ALLOWED_VIDEO_EXTENSIONS:
            st.error("Unsupported video type.")
        elif video.size > settings.max_upload_bytes():
            st.error(f"The video is above the {settings.max_upload_mb:.0f} MB limit.")
        else:
            folder = PROJECT_ROOT / settings.output_dir / "uploads"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / Path(video.name).name
            path.write_bytes(video.getvalue())
            info = guard(lambda: video_properties(path))
            if info is not None:
                st.write(
                    f"{info['width']}×{info['height']} · {info['frame_count']} frames · {info['fps']:.2f} fps"
                )
                index = st.slider("Frame", 0, int(info["frame_count"]) - 1, 0)
                if st.button("Use selected frame"):
                    frame = guard(lambda: read_video_frame(path, int(index)))
                    if frame is not None:
                        checked = guard(
                            lambda: validate_image(frame, min_edge=settings.min_edge, max_edge=settings.max_edge)
                        )
                        if checked is not None:
                            store_captured_frame(checked, f"{video.name}#frame{index}", f"video:{video.name}", "video_frame")
                            st.success(f"Stored frame {index}. Process it when you are ready.")
    if (st.session_state.get("capture_source_type") or "").startswith("frigate"):
        st.caption(f"Frigate source · camera {st.session_state.get('camera_id')} · captured {st.session_state.get('capture_timestamp')}")
    reference_path = st.session_state.get("shape_reference_path")
    if reference_path and Path(reference_path).is_file():
        st.caption("A saved reference image is selected for the current product variant.")
    samples = sorted((PROJECT_ROOT / "data" / "samples").glob("*.png"))
    if samples:
        st.subheader("Synthetic samples")
        choice = st.selectbox("Sample", samples, format_func=lambda item: item.name)
        if st.button("Load sample"):
            image = guard(
                lambda: load_image_bytes(
                    choice.read_bytes(),
                    choice.name,
                    max_bytes=settings.max_upload_bytes(),
                    min_edge=16,
                    max_edge=settings.max_edge,
                )
            )
            if image is not None:
                store_captured_frame(image, choice.name, "sample", "synthetic")
                st.success("Sample loaded. These images are synthetic, not a real garment inspection.")


def _calibrate_tab() -> None:
    image = st.session_state.get("captured_bgr")
    target_available = aruco_available()
    if image is None:
        if target_available:
            _printed_target_download()
        st.info("Add a photo in Capture to calibrate.")
        return
    manual_methods = ["ArUco marker"] if target_available else []
    manual_methods += ["Calibration grid", "Manual scale from known length", "Known rectangle"]
    methods = (["Printed target (automatic)", *manual_methods, "Saved station"] if target_available
               else ["Saved station", *manual_methods])
    method = st.radio("Calibration method", methods, key="calibration_method", horizontal=True)
    _load_station_profile(image, show_controls=method == "Saved station")
    _auto_calibrate_printed_target(image)
    if method == "Printed target (automatic)":
        _printed_target_download()
    elif method in manual_methods:
        _manual_calibration(image, method)
    if st.session_state.get("calibration") is not None and st.button("Clear active calibration"):
        mark_calibration_cleared(st.session_state, _current_frame_identity(image))
        _clear_measurements()
    cached = st.session_state.get("printed_target_detection")
    identity = _current_frame_identity(image)
    if (st.session_state.get("station_profile_cleared_frame") == identity
            and cached is not None and cached[0] == identity and cached[1] is not None):
        if st.button("Restore printed-target calibration"):
            _apply_profile(cached[1])
    _show_active_calibration(image)


def _manual_calibration(image, method: str) -> None:
    settings = st.session_state.settings
    camera_id = st.session_state.get("camera_id") or settings.camera_name
    identity = _current_frame_identity(image)
    if st.session_state.get("manual_reference_input_frame") != identity:
        for key in ("manual_two_point_length_cm", "manual_rectangle_width_cm", "manual_rectangle_height_cm",
                    "manual_grid_spacing_cm", "manual_aruco_size_cm"):
            st.session_state[key] = 0.0
        st.session_state.manual_two_point_length_confirmed = False
        st.session_state.manual_two_point_exclude_reference = True
        st.session_state.manual_reference_input_frame = identity
    size = (int(image.shape[1]), int(image.shape[0]))
    if method == "Manual scale from known length":
        points = collect_points(
            image,
            "two_point",
            2,
            "Select both ends of a known span on the same plane as the object.",
        )
        if len(points) == 2:
            st.caption(f"Selected reference span · {math.dist(*points):.1f} px")
        st.caption("Enter the real physical distance between the two calibration points.")
        distance = st.number_input("Known length (cm)", min_value=0.0, step=0.1, key="manual_two_point_length_cm")
        st.session_state.setdefault("manual_two_point_exclude_reference", True)
        exclude_reference = st.checkbox(
            "Reference is a separate object", key="manual_two_point_exclude_reference",
            help="When both points belong to one outline, exclude that reference object from measurement. Clear this option to use a known feature on the object you want to measure.",
        )
        confirmed = st.checkbox("I measured this reference distance independently and confirm its value.", key="manual_two_point_length_confirmed")
        valid_distance = _valid_reference_length(distance)
        if st.button("Validate two-point calibration", type="primary", disabled=len(points) != 2 or not (valid_distance and confirmed)):
            profile = calibrate_two_point(
                points[0], points[1], float(distance), camera_id=camera_id, image_size=size,
                exclude_reference_object=exclude_reference,
            )
            previous = st.session_state.get("calibration")
            params = (
                st.session_state.get("seg_params")
                if st.session_state.get("processed_frame_identity") == identity else None
            ) or _outline_params(settings)
            if exclude_reference and not getattr(previous, "exclude_reference_object", False):
                params = replace(params, selected_index=0)
            _apply_profile(profile)
            if profile.valid:
                _process(profile, params)
    elif method == "Known rectangle":
        points = collect_points(
            image,
            "rectangle",
            4,
            "Click top-left, top-right, bottom-right, then bottom-left. The order is checked and is not corrected for you.",
        )
        st.caption("Enter dimensions measured from the physical reference rectangle. Do not use the unknown object's dimensions.")
        width = st.number_input("Reference width (cm)", min_value=0.0, step=0.1, key="manual_rectangle_width_cm")
        height = st.number_input("Reference height (cm)", min_value=0.0, step=0.1, key="manual_rectangle_height_cm")
        dimensions_valid = _valid_reference_length(width) and _valid_reference_length(height)
        if st.button("Validate rectangle and rectify", type="primary", disabled=len(points) != 4 or not dimensions_valid):
            profile = calibrate_rectangle(points, float(width), float(height), camera_id=camera_id, image_size=size)
            _apply_profile(profile)
    elif method == "Calibration grid":
        st.caption("Place a printed chessboard grid flat beside the object on a light surface. The app detects its intersections automatically.")
        grid_columns = st.number_input("Inner grid columns", min_value=2, max_value=40, value=8, step=1)
        grid_rows = st.number_input("Inner grid rows", min_value=2, max_value=40, value=6, step=1)
        spacing = st.number_input("Grid intersection spacing (cm)", min_value=0.0, step=0.1, key="manual_grid_spacing_cm")
        st.caption("Enter the independently measured distance between adjacent printed grid intersections.")
        if st.button("Detect and validate grid", type="primary", disabled=not _valid_reference_length(spacing)):
            profile = guard(lambda: calibrate_grid(image, int(grid_columns), int(grid_rows), float(spacing), camera_id=camera_id))
            if profile is not None:
                _apply_profile(profile)
    elif method == "ArUco marker" and aruco_available():
        st.caption("Trim the printed marker to its white margin and lay it flat beside the object with a clear gap. Enter the measured width of its black square. The app detects the corners automatically.")
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        marker = cv2.aruco.generateImageMarker(dictionary, 0, 400)
        printable = cv2.copyMakeBorder(marker, 50, 50, 50, 50, cv2.BORDER_CONSTANT, value=255)
        st.download_button("Download printable marker", cv2.imencode(".png", printable)[1].tobytes(),
                           file_name="aruco-dict-4x4-50-id-0.png", mime="image/png")
        marker_cm = st.number_input("Printed marker size (cm)", min_value=0.0, step=0.1, key="manual_aruco_size_cm")
        with st.expander("Marker selection"):
            marker_id = st.number_input("Marker ID (optional, -1 uses the first)", min_value=-1, value=-1, step=1)
        if st.button("Detect marker and calibrate", type="primary", disabled=not _valid_reference_length(marker_cm)):
            chosen = None if int(marker_id) < 0 else int(marker_id)
            profile = guard(lambda: calibrate_aruco(image, float(marker_cm), marker_id=chosen, camera_id=camera_id))
            if profile is not None:
                _apply_profile(profile)


def _printed_target_download() -> None:
    st.caption("Optional for verified centimetres. Print at 100% and place the trimmed target beside the object.")
    st.download_button(
        "Download actual-size calibration target", printable_target_pdf(),
        file_name="size-inspector-calibration-target.pdf", mime="application/pdf",
    )


def _load_station_profile(image, *, show_controls: bool) -> None:
    """Offer a persisted fixed-station calibration and validate it against the loaded frame."""
    from core.measurement_models import CalibrationProfile
    width, height = int(image.shape[1]), int(image.shape[0])
    identity = _current_frame_identity(image)
    with get_db_session() as session:
        repo = StationRepository(session)
        stations = repo.list(active_only=True)
        if not stations:
            action = station_profile_action(st.session_state, identity, -1, -1)
            if action not in {"manual_override", "cleared"} and (
                    st.session_state.get("station_calibration_profile_id") is not None
                    or st.session_state.get("calibration") is not None):
                st.session_state.calibration = None
                clear_station_provenance(st.session_state, preserve_manual=True)
                _clear_measurements()
            if show_controls:
                st.info("Create a profile in Inspection Station Setup.")
            return
        options = {f"{s.station_code} — {s.name}": s for s in stations}
        labels = list(options)
        selected_label = st.session_state.get("studio_selected_station", st.session_state.get("studio_station"))
        if selected_label not in options:
            selected_label = labels[0]
        if show_controls:
            if st.session_state.get("studio_station") not in options:
                st.session_state.studio_station = selected_label
            selected_label = st.selectbox("Inspection station", labels, key="studio_station")
            st.session_state.studio_selected_station = selected_label
        station = options[selected_label]
        frame_source_id = st.session_state.get("camera_id")
        frame_source_type = st.session_state.get("calibration_source_type") or st.session_state.get("capture_source_type")
        current_calibration = st.session_state.get("calibration")
        if (st.session_state.get("manual_calibration_frame") == identity
                and not manual_calibration_compatible(current_calibration, (width, height), frame_source_type)):
            st.session_state.calibration = None
            st.session_state.manual_calibration_frame = None
            clear_station_provenance(st.session_state)
            _clear_measurements()
            st.error("CALIBRATION REQUIRED — the manual calibration is incompatible with this frame geometry/source. Recalibrate this image.")
            return
        candidate_profile = repo.active_calibration(station.id)
        expected_size = ((candidate_profile.frame_width, candidate_profile.frame_height)
                         if candidate_profile is not None else (width, height))
        if not station_frame_compatible(station.source_identifier, frame_source_id,
                                        expected_size, (width, height),
                                        source_type=frame_source_type):
            action = station_profile_action(st.session_state, identity, station.id, -1)
            if action == "load" and st.session_state.get("calibration") is not None:
                st.session_state.calibration = None
                clear_station_provenance(st.session_state, preserve_manual=True)
                _clear_measurements()
            if show_controls:
                st.warning(f"This station expects source {station.source_identifier or '(not configured)'!r} with matching frame dimensions.")
            return
        profile = repo.active_calibration(station.id, (width, height))
        if profile is None:
            latest = repo.latest_calibration(station.id)
            action = station_profile_action(st.session_state, identity, station.id, -1)
            if action not in {"manual_override", "cleared"}:
                if st.session_state.get("calibration") is not None:
                    st.session_state.calibration = None
                    clear_station_provenance(st.session_state)
                    _clear_measurements()
                if show_controls and latest is not None and latest.frame_width == width and latest.frame_height == height:
                    reason = repo.eligibility_reason(latest)
                    st.error(f"CALIBRATION BLOCKED — profile v{latest.version} is not eligible for dimensional inspection. {reason} Geometry-only VALID status and operator acknowledgment do not establish physical accuracy. Pixel-only inspection remains available.")
                elif show_controls:
                    st.error("CALIBRATION REQUIRED — no profile matches this station and frame resolution. Pixel-only inspection remains available.")
            return
        action = station_profile_action(st.session_state, identity, station.id, profile.id)
        if action in {"manual_override", "cleared"}:
            if show_controls:
                st.caption("The current photo uses a per-image calibration setting.")
            return
        if action == "reuse":
            if show_controls:
                st.caption(f"Active fixed profile v{profile.version} · station {station.station_code} · frame {width}×{height}.")
            return
        try:
            payload = json.loads(profile.calibration_data_json)
            matrix = payload.get("homography")
            if not isinstance(matrix, list) or len(matrix) != 3 or any(not isinstance(row, list) or len(row) != 3 for row in matrix):
                raise ValueError("missing or malformed homography")
            import numpy as np
            array = np.asarray(matrix, dtype=float)
            if not np.isfinite(array).all() or abs(float(np.linalg.det(array))) < 1e-12:
                raise ValueError("non-finite or singular homography")
            output_size = payload["output_size"]
            if (not isinstance(output_size, (list, tuple)) or len(output_size) != 2
                    or any(isinstance(v, bool) or not isinstance(v, int) or v < 2 for v in output_size)):
                raise ValueError("invalid rectified image dimensions")
            calibration = CalibrationProfile(
                method="fixed_table", valid=True, pixels_per_cm=float(payload["pixels_per_cm"]),
                homography=array.tolist(), output_size=tuple(output_size),
                reference_width_cm=float(profile.plane_width_cm), reference_height_cm=float(profile.plane_height_cm),
                reference_length_cm=None, reference_points=[tuple(p) for p in payload["reference_points"]],
                camera_id=str(profile.camera_id or station.station_code), source=profile.source_identifier or station.station_code,
                validation_messages=["Persisted station profile reused. Resolution matches; camera pose still requires station verification."],
                image_width=width, image_height=height, perspective_corrected=True,
                timestamp=payload.get("timestamp") or profile.created_at.isoformat(),
                notes=f"Station {station.station_code}, profile v{profile.version}.",
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            st.session_state.calibration = None
            clear_station_provenance(st.session_state, preserve_manual=True)
            _clear_measurements()
            st.error(f"CALIBRATION REQUIRED — saved profile failed integrity validation ({exc}). Pixel-only inspection remains available.")
            return
        if show_controls:
            st.caption(f"{repo.eligibility_reason(profile)} Profile v{profile.version} · camera {profile.camera_id or 'unassigned'} · matching frame {width}×{height}.")
        _clear_measurements()
        mark_station_profile_loaded(st.session_state, identity, station.id, profile.id,
                                    calibration, profile.source_identifier or "")


def _current_frame_identity(image):
    return frame_identity(
        st.session_state.get("source_name"), st.session_state.get("camera_id"),
        st.session_state.get("capture_timestamp"), int(image.shape[1]), int(image.shape[0]),
    )


def _valid_reference_length(value: object) -> bool:
    """Physical calibration inputs must be finite and strictly positive."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


def _outline_params(settings, **overrides) -> SegmentationParams:
    values = dict(
        blur_kernel=int(settings.blur_kernel),
        threshold_mode=settings.threshold_mode,
        invert=bool(settings.invert),
        morph_kernel=int(settings.morph_kernel),
        morph_open=int(settings.morph_open),
        morph_close=int(settings.morph_close),
        canny_low=int(settings.canny_low),
        canny_high=int(settings.canny_high),
        min_area_ratio=float(settings.min_area_ratio),
        max_objects=int(settings.max_objects),
    )
    values.update(overrides)
    return SegmentationParams(**values)


def _measurement_controls() -> None:
    settings = st.session_state.settings
    calibration = st.session_state.get("calibration")
    calibrated = calibration is not None and calibration.valid
    if calibrated:
        st.caption("Measuring in centimetres with the active calibration.")
    else:
        st.caption("Measure uses centimetres when it detects the app's printed target. Photos without a scale use pixels.")

    with st.expander("Outline settings"):
        modes = ["otsu", "border_contrast", "adaptive", "canny"]
        mode = st.selectbox(
            "Threshold", modes, index=modes.index(settings.threshold_mode) if settings.threshold_mode in modes else 0,
        )
        invert = st.checkbox("Invert foreground and background", value=bool(settings.invert))
        min_area = st.slider("Minimum object area as a fraction of the image", 0.0, 0.1, float(settings.min_area_ratio), step=0.001)
        previous = st.session_state.get("inspection")
        candidates = previous.segmentation.candidates if previous is not None else []
        selected = 0
        if 1 < len(candidates) <= settings.max_objects:
            selected = st.selectbox(
                "Object outline", list(range(len(candidates))),
                format_func=lambda index: f"Object {index + 1} · {candidates[index].area_px:.0f} px²",
            )
    if st.button("Measure object", type="primary"):
        params = _outline_params(settings, threshold_mode=mode, invert=invert, min_area_ratio=min_area, selected_index=selected)
        _measure_current_frame(params)


def _measure_current_frame(params: SegmentationParams) -> None:
    image = st.session_state.captured_bgr
    _auto_calibrate_printed_target(image)
    calibration = st.session_state.get("calibration")
    _process(calibration if calibration is not None and calibration.valid else None, params)


def _auto_calibrate_printed_target(image) -> None:
    calibration = st.session_state.get("calibration")
    if not aruco_available() or (calibration is not None and calibration.valid):
        return
    identity = _current_frame_identity(image)
    if st.session_state.get("station_profile_cleared_frame") == identity:
        return
    cached = st.session_state.get("printed_target_detection")
    if cached is None or cached[0] != identity:
        detected = detect_printed_target(image, camera_id=st.session_state.get("camera_id"))
        cached = (identity, detected if detected.valid else None)
        st.session_state.printed_target_detection = cached
    if cached[1] is not None:
        _clear_measurements()
        mark_manual_override(st.session_state, identity)
        st.session_state.calibration = cached[1]


def _measurement_results() -> None:
    inspection = st.session_state.get("inspection")
    working = st.session_state.get("working_bgr")
    if inspection is None or working is None:
        return
    _show_outline_result(inspection, working)
    if inspection.geometry is not None:
        with st.expander("All measurements"):
            measurement_table(inspection.geometry.measurements)
    calibration = st.session_state.get("calibration") if inspection.calibrated else None
    if calibration is not None and not calibration.perspective_corrected:
        st.caption("For two-point calibration, keep the camera overhead and the reference level with the object.")
    if st.checkbox("Show garment measurements"):
        _garment_tab()


def _show_outline_result(inspection, working) -> None:
    geometry = inspection.geometry
    if not inspection.segmentation.accuracy_claim:
        st.warning(inspection.segmentation.message)
    if geometry is not None:
        metrics = {item.name: item for item in geometry.measurements}
        outline = getattr(geometry, "outline_corners", None)
        if outline is not None:
            length, width = metrics["outline_length"], metrics["outline_width"]
        else:
            length, width = metrics["rotated_length"], metrics["rotated_width"]
        paper_estimate = (
            not inspection.calibrated and outline is not None
            and _looks_like_paper(working, inspection.segmentation.mask, length.value_px, width.value_px)
        )
        if paper_estimate:
            st.caption("Assumes A4 paper. A physical scale is required to verify the size.")
            columns = st.columns(2)
            for column, axis, cm in zip(columns, ("length", "width"), A4_DIMENSIONS_CM):
                column.metric(f"Estimated {axis}", f"{cm:g} cm")
            st.caption(f"Detected outline in the photo: {length.value_px:.1f} × {width.value_px:.1f} px.")
        else:
            if outline is not None:
                st.caption("Four-sided outline detected. Length and width average opposing edges.")
            columns = st.columns(2)
            for column, label, item in zip(columns, ("Length", "Width"), (length, width)):
                value = f"{item.value_cm:.2f} cm" if item.physical_valid else f"{item.value_px:.1f} px"
                column.metric(label, value)
            if not inspection.calibrated:
                st.caption("Image dimensions in pixels. Physical size requires a scale in the photo or an active camera calibration.")
            elif not geometry.accuracy_claim:
                st.caption("Isolate a single object for automatic centimetre measurements.")
        show_bgr(
            annotate(working, contour=inspection.segmentation.contour,
                     rotated_box=outline or geometry.rotated_box),
            "Measured outline",
        )


def _looks_like_paper(image, mask, length_px: float, width_px: float) -> bool:
    """Restrict the A4 estimate to light, nearly neutral, sheet-shaped outlines."""
    if mask is None or width_px <= 0 or not 1.2 <= length_px / width_px <= 1.65:
        return False
    channels = cv2.mean(image, mask=mask)[:3]
    return min(channels) >= 140 and max(channels) - min(channels) <= 35


def _measure_point_distance(image) -> None:
    calibration = st.session_state.get("calibration")
    if calibration is not None and not calibration.valid:
        calibration = None
    working = st.session_state.get("working_bgr")
    if working is None:
        working = guard(lambda: prepare_working_image(image, calibration))
        if working is None:
            return
    unit = "centimetres" if calibration is not None else "pixels"
    points = collect_points(
        working, "distance", 2,
        f"Select two points on the photo. Their distance appears automatically in {unit}.",
    )
    result = distance_measurement(points[0], points[1], calibration) if len(points) == 2 else None
    st.session_state.distance_measurement = result
    if result is not None:
        if not result.valid:
            st.warning(result.quality_note)
        else:
            value = f"{result.value_cm:.2f} cm" if result.physical_valid else f"{result.value_px:.1f} px"
            st.metric("Distance", value)


def _garment_tab() -> None:
    inspection = st.session_state.get("inspection")
    working = st.session_state.get("working_bgr")
    if inspection is None or working is None:
        st.info("Process a frame before garment inspection.")
        return
    st.caption("AUTO is used only when the outline supports that landmark. MANUAL is an endpoint pair you select. UNAVAILABLE is left blank on purpose.")
    merged = _merged_garment(inspection)
    measurement_table(merged)
    labels = {key: label for key, label in GARMENT_FIELDS}
    name = st.selectbox("Manual measurement", list(labels), format_func=lambda key: labels[key])
    points = collect_points(
        working,
        f"garment_{name}",
        2,
        f"Click the two endpoints for {labels[name]}. The distance uses the active calibration when it is valid.",
    )
    if st.button("Save manual measurement"):
        if len(points) < 2:
            st.error("Select both endpoints.")
        else:
            calibration = st.session_state.get("calibration")
            if calibration is not None and not calibration.valid:
                calibration = None
            item = measure_manual(name, points[0], points[1], calibration, label=labels[name])
            st.session_state.manual_measurements[name] = item
            if item.valid:
                st.success(f"Stored a MANUAL {labels[name]}.")
            else:
                st.error(item.quality_note)
            st.rerun()
    if st.session_state.manual_measurements and st.button("Clear manual garment points"):
        st.session_state.manual_measurements = {}
        st.rerun()


def _review_tab() -> None:
    inspection = st.session_state.get("inspection")
    working = st.session_state.get("working_bgr")
    if inspection is None or working is None:
        st.info("Nothing to review yet. Process a captured frame first.")
        return
    with st.expander("Overlay settings"):
        options = AnnotationOptions(
            contour=st.checkbox("Contour", value=True),
            mask=st.checkbox("Mask tint", value=True),
            calibration=st.checkbox("Calibration reference", value=True),
            measurements=st.checkbox("Measurement lines", value=True),
            rotated_box=st.checkbox("Measurement outline", value=True),
            orientation=st.checkbox("Orientation arrow", value=True),
            labels=st.checkbox("Labels", value=True),
        )
    geometry = inspection.geometry
    annotated = annotate(
        working,
        contour=inspection.segmentation.contour,
        mask=inspection.segmentation.mask,
        calibration=st.session_state.get("calibration"),
        measurements=_annotated_measurements(inspection),
        rotated_box=None if geometry is None else getattr(geometry, "outline_corners", None) or geometry.rotated_box,
        centroid=None if geometry is None else geometry.centroid_px,
        orientation_deg=None if geometry is None else geometry.orientation_deg,
        options=options,
    )
    show_bgr(annotated, "Annotated working image")
    st.caption("Green detected contour, orange measurement outline, magenta calibration, and teal orientation.")
    png = guard(lambda: encode_png(annotated))
    if png is not None:
        st.download_button("Download annotated PNG", data=png, file_name="inspection_annotation.png", mime="image/png")
        if st.button("Save annotated PNG to data/output"):
            path = PROJECT_ROOT / st.session_state.settings.output_dir / "inspection_annotation.png"
            guard(lambda: write_png(annotated, path))
            st.success(f"Saved {path.as_posix()}. This is a file export, not an inspection-history record.")
    payload = _export_payload(inspection)
    st.download_button(
        "Download this frame as JSON",
        data=json.dumps(payload, indent=2),
        file_name="frame_measurements.json",
        mime="application/json",
    )
    st.download_button(
        "Download this frame as CSV",
        data=_csv(payload),
        file_name="frame_measurements.csv",
        mime="text/csv",
    )
    st.caption("The JSON and CSV files describe only the frame open in this session.")


def _quality_inspection_tab() -> None:
    """Run the real vision pipeline against an approved standard and persist its output."""
    image = st.session_state.get("captured_bgr")
    if image is None:
        st.info("Capture or upload an image before starting a quality inspection.")
        return
    init_db()
    with get_db_session() as session:
        products = ProductRepository(session).list(active_only=True)
        if not products:
            st.info("Create a product and size variant, then add and approve its measurement standard.")
            return
        labels = {f"{p.product_name} ({p.item_code}) · {p.category}": p.id for p in products}
        selected_label = st.selectbox("Product", list(labels), key="qc_product")
        product_id = labels[selected_label]
        variants = ProductVariantRepository(session).list(product_id=product_id, active_only=True)
        if not variants:
            st.info("This product has no active size variants.")
            return
        variant_labels = {f"{v.size} · {v.SKU}" : v.id for v in variants}
        variant_label = st.selectbox("Size / SKU", list(variant_labels), key="qc_variant")
        variant_id = variant_labels[variant_label]
        specs = SpecificationRepository(session).list(product_variant_id=variant_id, status="APPROVED",
                                                      include_garment_charts=False)
        if not specs:
            st.warning("No approved standard exists for this variant. Draft standards cannot be used for production decisions.")
            return
        spec_labels = {f"{s.standard_name} · Rev {s.revision} · {s.customer.name if s.customer else 'Internal'}": s.id for s in specs}
        spec_label = st.selectbox("Approved standard", list(spec_labels), key="qc_spec")
        spec = SpecificationRepository(session).get(spec_labels[spec_label])
        saved_category = spec.product_variant.product.category.strip().lower()
        if saved_category != st.session_state.get("inspection_object_category", "sportswear"):
            st.warning(f"The selected product category is {saved_category!r}. It controls saved measurement eligibility and overrides the capture-step category selection.")
        reference_image = None
        if spec.product_variant.reference_image_path:
            ref_path = PROJECT_ROOT / spec.product_variant.reference_image_path
            if ref_path.is_file():
                reference_image = cv2.imread(str(ref_path))
                st.caption("A saved reference shape will be compared and attached as visual evidence when this inspection runs.")
            else:
                st.warning("This variant has a reference image path, but the file is missing.")
        st.dataframe(pd.DataFrame([
            {"Dimension": d.dimension_name, "Target": f"{d.target_cm:g} {d.unit}",
             "Allowed": f"−{d.lower_tolerance_cm:g} / +{d.upper_tolerance_cm:g} {d.unit}",
             "Required": "Yes" if d.required else "No", "Method": d.measurement_method}
            for d in spec.dimensions
        ]), use_container_width=True, hide_index=True)
        st.caption("Measurements come from the existing segmentation, geometry, and garment landmark engine. No values are fabricated. Review manually selected garment landmarks before saving.")
        operator = st.text_input("Operator", value="")
        batch = st.text_input("Batch number (optional)")
        line = st.text_input("Production line (optional)")
        production_order = st.text_input("Production order (optional)")
        work_order = st.text_input("Work order (optional)")
        comments = st.text_area("Inspection comments (optional)")
        calibration = st.session_state.get("calibration")
        bundle = st.session_state.get("inspection")
        calibrated = bool(calibration and calibration.valid)
        if not calibrated:
            st.warning("No valid calibration is active. Saving will record required dimensions as INCOMPLETE; it cannot issue dimensional PASS.")
        if bundle is None:
            st.info("Measure the object on the Measure tab, then return here.")
            return
        active_frame = _current_frame_identity(image)
        processed_frame = st.session_state.get("processed_frame_identity")
        if processed_frame != active_frame:
            st.session_state.inspection = None
            st.session_state.working_bgr = None
            st.error("The processed measurements belong to a different image or calibration frame. Reprocess the current image before saving.")
            return
        if not bundle.segmentation.measurement_allowed:
            st.error(f"Segmentation was not accepted: {bundle.segmentation.message}. Correct the image/segmentation before recording a production inspection.")
            return
        st.success(f"Accepted outline · {bundle.segmentation.object_count} object(s) · {bundle.segmentation.message}")
        if st.button("Evaluate and save inspection", type="primary"):
            if not operator.strip():
                st.error("Enter an operator name before saving.")
                return
            try:
                record, decision, result_bundle, annotated, pdf_path = execute_and_record_inspection(
                    session=session,
                    captured_image=image,
                    specification=spec,
                    calibration=calibration,
                    segmentation_params=st.session_state.get("seg_params") or SegmentationParams(),
                    operator_name=operator,
                    source_name=st.session_state.get("source_name") or "frame",
                    camera_id=st.session_state.get("camera_id"),
                    station_id=(st.session_state.get("station_id") if st.session_state.get("calibration") is calibration else None),
                    station_calibration_profile_id=(st.session_state.get("station_calibration_profile_id") if st.session_state.get("calibration") is calibration else None),
                    batch_number=batch or None,
                    production_order=production_order or None,
                    work_order=work_order or None,
                    production_line=line or None,
                    comments=comments or None,
                    manual_measurements=st.session_state.get("manual_measurements") or {},
                    source_type=st.session_state.get("capture_source_type") or _infer_source_type(st.session_state.get("source_name")),
                    captured_at=datetime.fromtimestamp(st.session_state["capture_timestamp"], tz=timezone.utc) if st.session_state.get("capture_timestamp") else None,
                    reference_image=reference_image,
                )
                st.session_state.last_saved_inspection = record.inspection_number
                st.success(f"Saved {record.inspection_number}: {record.overall_status}. PDF report generated.")
                st.image(annotated, caption="Saved inspection annotation", channels="BGR", use_container_width=True)
                st.download_button("Download inspection PDF", pdf_path.read_bytes(),
                                   file_name=f"{record.inspection_number}.pdf", mime="application/pdf")
                st.dataframe(pd.DataFrame([
                    {"Dimension": d.dimension_name, f"Target ({d.unit})": d.target_cm,
                     f"Actual ({d.unit})": d.actual_cm, f"Deviation ({d.unit})": d.signed_deviation_cm,
                     "Result": d.status, "Source": d.measurement_source}
                    for d in decision.dimensions
                ]), use_container_width=True, hide_index=True)
            except Exception as exc:
                session.rollback()
                st.error(f"Inspection could not be saved: {exc}")


def _process(calibration, params: SegmentationParams) -> None:
    image = st.session_state.get("captured_bgr")
    _clear_measurements(reset_distance=False)

    def _run():
        return inspect_frame(
            image,
            params,
            calibration,
            source_name=st.session_state.get("source_name") or "frame",
            camera_id=st.session_state.get("camera_id"),
        )

    processed = guard(_run)
    if processed is None:
        return
    working, bundle = processed
    st.session_state.working_bgr = working
    st.session_state.inspection = bundle
    st.session_state.seg_params = params
    st.session_state.processed_frame_identity = _current_frame_identity(image)


def _apply_profile(profile) -> None:
    _clear_measurements()
    for message in profile.validation_messages:
        if profile.valid:
            st.write(message)
        else:
            st.error(message)
    if not profile.valid:
        st.session_state.calibration = None
        clear_station_provenance(st.session_state)
        image = st.session_state.get("captured_bgr")
        if image is not None:
            mark_calibration_cleared(st.session_state, _current_frame_identity(image))
        banner("bad", "Calibration rejected. Centimetre measurement stays disabled.")
        return
    st.session_state.calibration = profile
    image = st.session_state.get("captured_bgr")
    if image is not None:
        mark_manual_override(st.session_state, _current_frame_identity(image))
    st.success("Calibration ready. Open Measure to get dimensions in centimetres.")


def _show_active_calibration(image) -> None:
    profile = st.session_state.get("calibration")
    if profile is None:
        cached = st.session_state.get("printed_target_detection")
        identity = _current_frame_identity(image)
        if (cached is not None and cached[0] == identity and cached[1] is None
                and st.session_state.get("station_profile_cleared_frame") != identity):
            st.caption("No usable printed target detected. Photo-only measurements are still available.")
        else:
            st.caption("No calibration active.")
        return
    method = "Printed target" if profile.source == TARGET_SOURCE else profile.method.replace("_", " ").capitalize()
    st.write(
        f"Active calibration · {method} · {profile.pixels_per_cm:.2f} px/cm"
    )


def _clear_measurements(*, reset_distance: bool = True) -> None:
    st.session_state.working_bgr = None
    st.session_state.inspection = None
    st.session_state.processed_frame_identity = None
    st.session_state.manual_measurements = {}
    if reset_distance:
        st.session_state.distance_measurement = None
        reset_points("distance")
    for name, _label in GARMENT_FIELDS:
        reset_points(f"garment_{name}")


def store_captured_frame(image, source_name: str | None, camera_id: str | None, source_type: str | None, *, captured_at=None) -> None:
    calibration = st.session_state.get("calibration")
    profile_id = st.session_state.get("station_calibration_profile_id")
    station_profile_compatible = (
        image is not None and profile_id is not None
        and station_frame_compatible(
            st.session_state.get("station_profile_source_id"), camera_id,
            st.session_state.get("station_profile_resolution") or (), (int(image.shape[1]), int(image.shape[0])),
            source_type=source_type,
        )
    )
    if not station_profile_compatible:
        if calibration is not None and image is not None:
            st.caption("The previous calibration belonged to the previous photo.")
        st.session_state.calibration = None
        clear_station_provenance(st.session_state)
        st.session_state.station_profile_cleared_frame = None
        st.session_state.manual_calibration_frame = None
    else:
        st.session_state.station_profile_frame = None
    st.session_state.captured_bgr = image
    st.session_state.source_name = source_name
    st.session_state.camera_id = camera_id
    for picker in ("two_point", "rectangle", "station_calibration_corners"):
        reset_points(picker)
    # A new frame requires fresh, intentional physical-reference inputs.
    for key in ("manual_two_point_length_cm", "manual_rectangle_width_cm", "manual_rectangle_height_cm",
                "manual_grid_spacing_cm", "manual_aruco_size_cm"):
        st.session_state[key] = 0.0
    st.session_state.manual_two_point_length_confirmed = False
    st.session_state.capture_timestamp = captured_at if captured_at is not None else datetime.now(timezone.utc).timestamp()
    st.session_state.capture_source_type = source_type
    st.session_state.calibration_source_type = source_type
    _clear_measurements()


@st.fragment(run_every=2.0)
def _remote_snapshot_preview() -> None:
    """Rate-limited snapshots; this fragment never creates inspection records."""
    if not st.session_state.get("remote_preview_active"):
        return
    try:
        frame, camera_id = capture_remote_stream_frame(
            st.session_state.remote_preview_url, timeout_ms=1500
        )
        st.session_state.remote_preview_frame = frame
        st.session_state.remote_preview_camera_id = camera_id
        st.session_state.remote_preview_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
        st.image(frame, channels="BGR", caption=f"Periodic snapshot · {camera_id} · {st.session_state.remote_preview_updated}")
        if st.button("Use latest snapshot for inspection", key="use_remote_preview"):
            checked = validate_image(
                frame,
                min_edge=st.session_state.settings.min_edge,
                max_edge=st.session_state.settings.max_edge,
            )
            store_captured_frame(checked, f"remote-stream:{camera_id}", camera_id, "remote_camera")
            st.success("Snapshot captured into the shared inspection pipeline. It will not be saved until you choose to save an inspection.")
    except VisionError as exc:
        st.warning(f"Periodic camera snapshot unavailable: {exc.message}")
    if st.button("Stop snapshot preview", key="stop_remote_preview"):
        st.session_state.remote_preview_active = False
        st.session_state.pop("remote_preview_frame", None)
        st.info("Snapshot preview stopped; each camera capture is released after use.")


def _infer_source_type(source_name: str | None) -> str:
    value = (source_name or "").lower()
    if value.startswith("frigate:"):
        return "frigate_snapshot"
    if value.startswith("remote-stream:"):
        return "remote_camera"
    if value.startswith("video:"):
        return "video_frame"
    if value.startswith("webcam") or "local-camera" in value:
        return "local_webcam"
    if value.startswith("sample") or "synthetic" in value:
        return "synthetic"
    return "image_upload" if value else "unknown"


def _merged_garment(inspection):
    merged = []
    manual = st.session_state.manual_measurements
    for item in inspection.garment:
        merged.append(manual.get(item.name, item))
    return merged


def _annotated_measurements(inspection):
    items = []
    if st.session_state.get("distance_measurement") is not None:
        items.append(st.session_state.distance_measurement)
    items.extend(_merged_garment(inspection))
    return [item for item in items if item.points and item.value_px is not None and item.valid]


def _export_payload(inspection) -> dict:
    payload = inspection.to_dict()
    payload["garment"] = [item.to_dict() for item in _merged_garment(inspection)]
    distance = st.session_state.get("distance_measurement")
    payload["point_distance"] = None if distance is None else distance.to_dict()
    payload["note"] = "Export of the current frame only. Not an inspection-history record."
    return payload


def _csv(payload: dict) -> str:
    buffer = StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=["Measurement", "Method", "Pixels", "Centimetres", "Approximate", "Accepted", "Note"],
    )
    writer.writeheader()
    rows = []
    geometry = payload.get("geometry") or {}
    for item in geometry.get("measurements") or []:
        rows.append(format_measurement(_measurement_from_dict(item)))
    for item in payload.get("garment") or []:
        rows.append(format_measurement(_measurement_from_dict(item)))
    if payload.get("point_distance"):
        rows.append(format_measurement(_measurement_from_dict(payload["point_distance"])))
    writer.writerows(rows)
    return buffer.getvalue()


def _measurement_from_dict(payload: dict):
    from core.measurement_models import Measurement

    return Measurement(
        name=payload["name"],
        label=payload["label"],
        value_px=payload["value_px"],
        value_cm=payload["value_cm"],
        method=payload["method"],
        valid=payload["valid"],
        physical_valid=payload["physical_valid"],
        approximate=payload["approximate"],
        quality_note=payload["quality_note"],
        points=payload.get("points"),
        unit_note=payload.get("unit_note") or "",
    )

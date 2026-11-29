"""Measurement studio. Capture stays separate from processing."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import replace
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

import cv2
import streamlit as st

from config.settings import PROJECT_ROOT
from core.annotation import AnnotationOptions, annotate
from core.calibration import aruco_available, calibrate_aruco, calibrate_grid, calibrate_rectangle, calibrate_two_point
from core.calibration_target import TARGET_SOURCE
from core.calibration_provenance import (
    clear_station_provenance,
    frame_identity,
    mark_calibration_cleared,
    mark_manual_override,
    manual_calibration_compatible,
)
from core.camera import capture_remote_stream_frame, capture_webcam_frame, read_video_frame, validate_remote_stream_url, video_properties
from core.errors import VisionError
from core.garment_measurement import GARMENT_FIELDS, TROUSER_FIELDS, measure_manual, measure_manual_seam
from core.garment_protocol import PROTOCOLS
from core.garment_vision import path_issue
from core.image_processing import ALLOWED_VIDEO_EXTENSIONS, encode_png, load_image_bytes, validate_image, write_png
from core.measurement_models import SegmentationParams
from core.pipeline import distance_measurement, inspect_frame, prepare_working_image
from ui.components import collect_points, format_measurement, guard, measurement_table, reset_points, show_bgr
from ui.garment import render_garment_inspection
from ui.styles import banner

A4_DIMENSIONS_CM = (29.7, 21.0)


def render_studio() -> None:
    if st.session_state.pop("garment_reset_pending", False):
        from core.inspection_sessions import reset_garment_transients
        reset_garment_transients(st.session_state)
    st.title("Measurement studio")
    st.caption("Add a photo to measure an object or the distance between two points.")
    capture, calibrate, measure_tab, review, garment_tab = st.tabs(
        ["Capture", "Calibrate", "Measure", "Review & export", "Automatic Garment Inspection"]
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
    with garment_tab:
        image = st.session_state.get("captured_bgr")
        identity = _current_frame_identity(image) if image is not None else None
        render_garment_inspection(image, identity, _outline_params(st.session_state.settings, min_area_ratio=0.002))


def _capture_tab():
    settings = st.session_state.settings
    if st.session_state.pop("garment_clear_upload", False):
        st.session_state.pop("measurement_photo", None)
        st.session_state.pop("photo_upload_changed", None)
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
    snapshot = st.camera_input("Take a snapshot in the browser",
                               key=f"browser_camera_{st.session_state.get('capture_generation', 0)}")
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
    state = st.session_state
    image = state.get("captured_bgr")
    if image is None:
        st.info("Add a photo in Capture to calibrate.")
        return
    identity = _current_frame_identity(image)
    profile = state.get("calibration")
    if profile is not None and (
        profile.source == TARGET_SOURCE
        or state.get("station_calibration_profile_id") is not None
        or state.get("manual_calibration_frame") != identity
        or not manual_calibration_compatible(profile, (identity[-2], identity[-1]), state.get("capture_source_type"))
    ):
        mark_calibration_cleared(state, identity)
        clear_station_provenance(state)
        _clear_measurements()

    methods = ["ArUco marker"] if aruco_available() else []
    methods += ["Calibration grid", "Manual scale from known length", "Known rectangle"]
    if state.get("calibration_method") not in methods:
        state.calibration_method = "Manual scale from known length"
    method = st.radio("Calibration method", methods, key="calibration_method", horizontal=True)
    _manual_calibration(image, method)
    profile = state.get("calibration")
    if profile is not None and st.button("Clear active calibration"):
        mark_calibration_cleared(state, identity)
        _clear_measurements()
        profile = None
    if profile is None:
        st.caption("No calibration active.")
    else:
        label = profile.method.replace("_", " ").capitalize()
        st.write(f"Active calibration · {label} · {profile.pixels_per_cm:.2f} px/cm")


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
    calibration = st.session_state.get("calibration")
    _process(calibration if calibration is not None and calibration.valid else None, params)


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


def _correct_garment_measurements(working, garment, inspection) -> None:
    trousers = inspection.garment_category == "TROUSER"
    labels = dict(TROUSER_FIELDS if trousers else GARMENT_FIELDS)
    default = "overall_length" if trousers else next(
        (item.name for item in garment if item.name.startswith("sleeve_length_") and not item.valid),
        "sleeve_length_left",
    )
    if not trousers:
        st.caption("Left and right refer to the image. Verify the visible shoulder seam and both cuff corners.")
    name = st.selectbox("Manual measurement", list(labels), index=list(labels).index(default),
                        format_func=labels.__getitem__, key="review_garment_manual_name")
    sleeve = name.startswith(("sleeve_length_", "sleeve_opening_width_"))
    pom = PROTOCOLS["TROUSER"][name] if trousers else PROTOCOLS["SHIRT"].get(name) if sleeve else None
    current = next((item for item in garment if item.name == name), None)
    if sleeve and current and current.points and current.method != "MANUAL":
        verified = st.checkbox("I checked that both proposed endpoints match the visible garment.",
                               key=f"review_verify_{name}")
        if st.button("Use verified sleeve endpoints", key=f"review_use_{name}", disabled=not verified):
            _save_garment_points(name, labels[name], current.points, pom, inspection, garment, trace=False)
    trace = pom is not None and pom.path
    if trace:
        count = st.number_input("Points along seam", min_value=3, max_value=30, value=5,
                                key=f"review_points_count_{name}")
        instruction = pom.instruction
        confirmed = st.checkbox("I traced the visible sewn seam.", key=f"review_confirmed_{name}")
    else:
        count, confirmed = 2, True
        instruction = f"Click the two endpoints for {labels[name]}."
        if pom and not pom.offset:
            instruction = pom.instruction
    points = collect_points(working, f"garment_{name}", count, instruction)
    if st.button("Save manual measurement", disabled=len(points) != count or not confirmed):
        _save_garment_points(name, labels[name], points, pom, inspection, garment, trace=trace)
    if name.startswith("sleeve_length_") and current and st.checkbox("Correct underarm guide"):
        side = name.rsplit("_", 1)[-1]
        landmark = f"{side}_underarm_junction"
        selected = collect_points(working, f"garment_underarm_{side}", 1,
                                  "Mark the underarm where the lower sleeve edge meets the body.")
        if st.button("Save underarm point", disabled=len(selected) != 1):
            st.session_state.manual_measurements[name] = replace(
                current, landmarks={**current.landmarks, landmark: selected[0]},
                landmark_methods={**current.landmark_methods, landmark: "MANUAL"},
            )
            st.rerun()
    if st.session_state.manual_measurements and st.button("Clear manual garment points"):
        st.session_state.manual_measurements = {}
        st.rerun()


def _save_garment_points(name, label, points, pom, inspection, garment, *, trace):
    if pom:
        mask = inspection.segmentation.mask
        if mask is None:
            st.error("A garment outline is required to check these endpoints.")
            return
        issue = path_issue(tuple(points), pom, mask)
        if issue:
            st.error(issue)
            return
    calibration = st.session_state.get("calibration") if inspection.calibrated else None
    item = (measure_manual_seam(name, label, points, calibration) if trace
            else measure_manual(name, points[0], points[1], calibration, label=label))
    if not item.valid:
        st.error(item.quality_note)
        return
    manual = st.session_state.manual_measurements
    current = next((entry for entry in garment if entry.name == name), None)
    if current:
        item = replace(item, landmarks=current.landmarks, landmark_methods=current.landmark_methods)
    manual[name] = item
    if name.startswith(("sleeve_length_", "sleeve_opening_width_")):
        _update_shared_cuff(item, garment)
    st.rerun()


def _update_shared_cuff(item, garment):
    side = item.name.rsplit("_", 1)[-1]
    length_name = f"sleeve_length_{side}"
    opening_name = f"sleeve_opening_width_{side}"
    length_updated = item.name == length_name
    paired_name = opening_name if length_updated else length_name
    paired = next((entry for entry in garment if entry.name == paired_name and entry.points), None)
    if paired is None:
        return
    cuff = item.points[-1] if length_updated else item.points[0]
    previous_cuff = paired.points[0] if length_updated else paired.points[-1]
    if math.dist(cuff, previous_cuff) < 0.5:
        return
    points = [cuff, paired.points[-1]] if length_updated else [paired.points[0], cuff]
    st.session_state.pop(f"review_verify_{paired_name}", None)
    st.session_state.manual_measurements[paired_name] = replace(
        paired, points=points, value_px=math.dist(*points), value_cm=None, physical_valid=False,
        valid=False, approximate=True, method="REVIEW_REQUIRED",
        quality_note="The shared outer cuff was updated. Verify both endpoints to accept this measurement.",
    )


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
            show_both_units=True,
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
    if not inspection.calibrated:
        st.info("This photo has no valid scale. For centimetres, use Calibrate with a known physical reference, then measure the frame again.")
    garment = _merged_garment(inspection)
    distance = st.session_state.get("distance_measurement")
    has_garment = any(item.valid or item.method == "REVIEW_REQUIRED" for item in garment)
    if has_garment:
        if inspection.garment_category == "TROUSER":
            st.subheader("Trouser measurements")
            st.caption("Hip, thigh, and knee lines are outline guides. Trace visible seams to add rise, inseam, and outseam.")
        else:
            st.subheader("Garment measurements")
            st.caption("Sleeve lengths marked Review require a visible shoulder seam. Gold lines mark widths, and magenta rings mark underarm guides.")
        measurement_table(garment)
    if st.checkbox("Correct or add garment measurements"):
        _correct_garment_measurements(working, garment, inspection)
    if distance is not None:
        st.subheader("Two-point distance")
        measurement_table([distance])
    elif geometry is not None and not has_garment:
        st.subheader("Object measurements")
        measurement_table(geometry.measurements)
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


def _clear_measurements(*, reset_distance: bool = True) -> None:
    st.session_state.working_bgr = None
    st.session_state.inspection = None
    st.session_state.processed_frame_identity = None
    st.session_state.manual_measurements = {}
    if reset_distance:
        st.session_state.distance_measurement = None
        reset_points("distance")
    for name, _label in (*GARMENT_FIELDS, *TROUSER_FIELDS):
        reset_points(f"garment_{name}")
        st.session_state.pop(f"review_verify_{name}", None)
    for side in ("left", "right"):
        reset_points(f"garment_underarm_{side}")


def store_captured_frame(image, source_name: str | None, camera_id: str | None, source_type: str | None, *, captured_at=None) -> None:
    if st.session_state.get("calibration") is not None and image is not None:
        st.caption("The previous calibration belonged to the previous photo.")
    st.session_state.calibration = None
    clear_station_provenance(st.session_state)
    st.session_state.station_profile_cleared_frame = None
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
    return [item for item in items if item.points and item.value_px is not None
            and (item.valid or item.method == "REVIEW_REQUIRED")]


def _export_payload(inspection) -> dict:
    payload = inspection.to_dict()
    payload["garment"] = [item.to_dict() for item in _merged_garment(inspection)]
    corrected = st.session_state.manual_measurements
    payload["original_garment_proposals"] = [item.to_dict() for item in inspection.garment
                                              if item.name in corrected and item.points]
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

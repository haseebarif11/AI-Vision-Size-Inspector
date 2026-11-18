"""Measurement studio. Capture stays separate from processing."""

from __future__ import annotations

import csv
import json
import math
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

import pandas as pd
import cv2
import streamlit as st

from config.settings import PROJECT_ROOT
from core.annotation import AnnotationOptions, annotate
from core.calibration import aruco_available, calibrate_aruco, calibrate_fixed_table, calibrate_grid, calibrate_rectangle, calibrate_two_point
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
from core.measurement_models import UNCALIBRATED_BANNER, SegmentationParams
from core.persistence import save_profile
from core.pipeline import distance_measurement, inspect_frame
from database.engine import get_db_session, init_db
from database.repositories import (
    InspectionRepository,
    ProductRepository,
    ProductVariantRepository,
    SpecificationRepository,
    StationRepository,
)
from database.models import StationCalibrationProfile
from ui.components import collect_points, format_measurement, guard, measurement_table, show_bgr
from ui.styles import banner


def render_studio() -> None:
    st.title("Measurement studio")
    st.caption("Load a frame, calibrate the plane, then process. A capture is not measured until you ask.")
    status = st.empty()
    capture, calibrate, segment_tab, measure_tab, garment_tab, review, qc_tab = st.tabs(
        ["1. Capture", "2. Calibrate", "3. Segment", "4. Measure", "5. Garment", "6. Review", "7. Quality Inspection"]
    )
    with capture:
        _capture_tab()
    with calibrate:
        _calibrate_tab()
    with segment_tab:
        _segment_tab()
    with measure_tab:
        _measure_tab()
    with garment_tab:
        _garment_tab()
    with review:
        _review_tab()
    with qc_tab:
        _quality_inspection_tab()
    with status.container():
        _status_row()


def _status_row() -> None:
    image = st.session_state.get("captured_bgr")
    calibration = st.session_state.get("calibration")
    inspection = st.session_state.get("inspection")
    cols = st.columns(4)
    cols[0].metric("Frame", "Loaded" if image is not None else "None")
    if image is not None:
        captured = st.session_state.get("capture_timestamp")
        captured_text = datetime.fromtimestamp(captured, tz=timezone.utc).isoformat(timespec="seconds") if captured else "timestamp unavailable"
        cols[0].caption(
            f"{image.shape[1]}×{image.shape[0]} · {st.session_state.get('capture_source_type', 'unknown')} · "
            f"camera {st.session_state.get('camera_id') or 'n/a'} · {captured_text}"
        )
    if calibration is not None and calibration.valid:
        cols[1].metric("Calibration", calibration.method)
        cols[1].caption(f"{calibration.pixels_per_cm:.2f} px/cm")
    else:
        cols[1].metric("Calibration", UNCALIBRATED_BANNER)
    if inspection is None:
        cols[2].metric("Segmentation", "Not run")
    else:
        cols[2].metric("Segmentation", inspection.segmentation.status.value)
        cols[2].caption("Accepted" if inspection.segmentation.accuracy_claim else "Not accepted as accurate")
    cols[3].metric("Centimetres", "Available" if calibration is not None and calibration.valid else "Hidden")


def _capture_tab() -> None:
    settings = st.session_state.settings
    st.selectbox(
        "Inspection object category",
        ["sportswear", "garment", "packaging", "manufacturing", "agriculture", "custom"],
        key="inspection_object_category",
        help="Controls garment-only landmark tools. The selected product's stored category is authoritative when saving a QC inspection.",
    )
    st.subheader("Photograph")
    upload = st.file_uploader("PNG, JPG, or JPEG", type=["png", "jpg", "jpeg"])
    if upload is not None and st.button("Use uploaded photograph", type="primary"):
        payload = upload.getvalue()

        def _load():
            return load_image_bytes(
                payload,
                upload.name,
                max_bytes=settings.max_upload_bytes(),
                min_edge=settings.min_edge,
                max_edge=settings.max_edge,
            )

        image = guard(_load)
        if image is not None:
            _store_frame(image, upload.name, f"upload:{upload.name}")
            st.success("Photograph stored. It has not been measured yet.")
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
            _store_frame(image, "browser-snapshot.jpg", settings.camera_name)
            st.success("Snapshot stored. Process it from the Segment tab.")
    st.subheader("Local webcam")
    st.caption("If this camera cannot be opened, upload remains available. One frame is grabbed and the camera is released.")
    if st.button("Grab one webcam frame"):
        image = guard(lambda: capture_webcam_frame(int(settings.camera_index)))
        if image is not None:
            checked = guard(
                lambda: validate_image(image, min_edge=settings.min_edge, max_edge=settings.max_edge)
            )
            if checked is not None:
                _store_frame(checked, f"webcam-{settings.camera_index}", f"{settings.camera_name}:{settings.camera_index}")
                st.success("Webcam frame stored. It has not been measured yet.")
    st.subheader("Private-network RTSP/HTTP camera")
    st.caption("Only private, loopback, link-local or .local camera hosts are allowed. Public hosts and embedded credentials are refused. One-shot and 2-second periodic snapshots use a bounded read timeout.")
    stream_url = st.text_input("Camera stream URL", key="remote_stream_url", placeholder="rtsp://192.168.1.20:554/stream")
    stream_col, preview_col = st.columns(2)
    if stream_col.button("Grab one remote camera frame"):
        try:
            raw_frame, camera_id = capture_remote_stream_frame(stream_url)
            checked = validate_image(raw_frame, min_edge=settings.min_edge, max_edge=settings.max_edge)
            _store_frame(checked, f"remote-stream:{camera_id}", camera_id)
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
                            _store_frame(checked, f"{video.name}#frame{index}", f"video:{video.name}")
                            st.success(f"Stored frame {index}. Process it when you are ready.")
    if st.session_state.get("capture_source_type", "").startswith("frigate"):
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
                _store_frame(image, choice.name, "sample")
                st.success("Sample loaded. These images are synthetic, not a real garment inspection.")
    image = st.session_state.get("captured_bgr")
    if image is not None:
        show_bgr(image, f"Captured frame · {st.session_state.get('source_name', '')}")


def _calibrate_tab() -> None:
    image = st.session_state.get("captured_bgr")
    if image is None:
        st.info("Capture a frame first. Calibration points are placed on that photograph.")
        return
    _load_station_profile(image)
    settings = st.session_state.settings
    camera_id = st.session_state.get("camera_id") or settings.camera_name
    frame_identity = _current_frame_identity(image)
    if st.session_state.get("manual_reference_input_frame") != frame_identity:
        for key in ("manual_two_point_length_cm", "manual_rectangle_width_cm", "manual_rectangle_height_cm",
                    "manual_grid_spacing_cm", "manual_aruco_size_cm"):
            st.session_state[key] = 0.0
        st.session_state.manual_two_point_length_confirmed = False
        st.session_state.manual_reference_input_frame = frame_identity
    method = st.radio(
        "Method",
        ["Two-point reference", "Known rectangle", "Fixed table", "Calibration grid", "ArUco marker"],
        horizontal=True,
    )
    size = (int(image.shape[1]), int(image.shape[0]))
    if method == "Two-point reference":
        points = collect_points(
            image,
            "two_point",
            2,
            "Click the two ends of a known straight length that lies on the same plane as the object.",
        )
        st.caption("Enter the real physical distance between the two calibration points. This is NOT the length of the unknown object you want to measure.")
        distance = st.number_input("Known length (cm)", min_value=0.0, value=0.0, step=0.1, key="manual_two_point_length_cm")
        confirmed = st.checkbox("I measured this reference distance independently and confirm its value.", key="manual_two_point_length_confirmed")
        valid_distance = _valid_reference_length(distance)
        if st.button("Validate two-point calibration", type="primary", disabled=not (valid_distance and confirmed)):
            if len(points) < 2:
                st.error("Select two endpoints before validating.")
            elif not valid_distance:
                st.error("Enter a finite, positive measured reference length.")
            elif not confirmed:
                st.error("Confirm that this is an independently measured physical reference distance.")
            else:
                profile = calibrate_two_point(
                    points[0], points[1], float(distance), camera_id=camera_id, image_size=size
                )
                _apply_profile(profile, save_fixed=False)
                if profile.valid:
                    st.warning("Manual calibration is based on operator-entered reference dimensions; it is not an independently verified fixed-station profile.")
    elif method in {"Known rectangle", "Fixed table"}:
        points = collect_points(
            image,
            "rectangle",
            4,
            "Click top-left, top-right, bottom-right, then bottom-left. The order is checked and is not corrected for you.",
        )
        st.caption("Enter dimensions measured from the physical reference rectangle. Do not use the unknown object's dimensions.")
        width = st.number_input("Reference width (cm)", min_value=0.0, value=0.0, step=0.1, key="manual_rectangle_width_cm")
        height = st.number_input("Reference height (cm)", min_value=0.0, value=0.0, step=0.1, key="manual_rectangle_height_cm")
        label = "Validate rectangle and rectify" if method == "Known rectangle" else "Validate and save fixed table"
        dimensions_valid = _valid_reference_length(width) and _valid_reference_length(height)
        if st.button(label, type="primary", disabled=not dimensions_valid):
            if len(points) < 4:
                st.error("Select all four corners in the stated order.")
            else:
                builder = calibrate_fixed_table if method == "Fixed table" else calibrate_rectangle
                profile = builder(points, float(width), float(height), camera_id=camera_id, image_size=size)
                _apply_profile(profile, save_fixed=method == "Fixed table")
    elif method == "Calibration grid":
        st.caption("Use a printed chessboard grid lying flat on the inspection plane. Rows and columns are inner intersections; grid spacing must be independently known.")
        grid_columns = st.number_input("Inner grid columns", min_value=2, max_value=40, value=8, step=1)
        grid_rows = st.number_input("Inner grid rows", min_value=2, max_value=40, value=6, step=1)
        spacing = st.number_input("Grid intersection spacing (cm)", min_value=0.0, value=0.0, step=0.1, key="manual_grid_spacing_cm")
        st.caption("Enter the independently measured distance between adjacent printed grid intersections.")
        if st.button("Detect and validate grid", type="primary", disabled=not _valid_reference_length(spacing)):
            profile = guard(lambda: calibrate_grid(image, int(grid_columns), int(grid_rows), float(spacing), camera_id=camera_id))
            if profile is not None:
                _apply_profile(profile, save_fixed=False)
    else:
        if not aruco_available():
            st.warning("This OpenCV build has no ArUco detector. Use another calibration method.")
        else:
            st.caption("Dictionary DICT_4X4_50. The size is the printed black outer square, in centimetres.")
            st.caption("Enter the measured outer black-square size of this specific printed marker; no standard print size is assumed.")
            marker_cm = st.number_input("Printed marker size (cm)", min_value=0.0, value=0.0, step=0.1, key="manual_aruco_size_cm")
            marker_id = st.number_input("Marker id (optional, -1 uses the first)", min_value=-1, value=-1, step=1)
            if st.button("Detect marker and calibrate", type="primary", disabled=not _valid_reference_length(marker_cm)):
                chosen = None if int(marker_id) < 0 else int(marker_id)
                profile = guard(
                    lambda: calibrate_aruco(
                        image,
                        float(marker_cm),
                        marker_id=chosen,
                        camera_id=camera_id,
                    )
                )
                if profile is not None:
                    _apply_profile(profile, save_fixed=False)
    if st.button("Clear active calibration"):
        mark_calibration_cleared(st.session_state, _current_frame_identity(image))
        st.session_state.inspection = None
        st.session_state.working_bgr = None
        st.session_state.processed_frame_identity = None
        st.success("Calibration cleared. The next process will stay in pixels.")
    _show_active_calibration()


def _load_station_profile(image) -> None:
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
                st.session_state.inspection = None
                st.session_state.working_bgr = None
                st.session_state.processed_frame_identity = None
            st.info("No registered station profile is available. Use Inspection Station Setup to create one; manual calibration remains available below.")
            return
        options = {f"{s.station_code} — {s.name}": s for s in stations}
        selected_label = st.selectbox("Inspection station", list(options), key="studio_station")
        station = options[selected_label]
        frame_source_id = st.session_state.get("camera_id")
        frame_source_type = st.session_state.get("calibration_source_type") or st.session_state.get("capture_source_type")
        current_calibration = st.session_state.get("calibration")
        if (st.session_state.get("manual_calibration_frame") == identity
                and not manual_calibration_compatible(current_calibration, (width, height), frame_source_type)):
            st.session_state.calibration = None
            st.session_state.manual_calibration_frame = None
            clear_station_provenance(st.session_state)
            st.session_state.inspection = None
            st.session_state.working_bgr = None
            st.session_state.processed_frame_identity = None
            st.error("CALIBRATION REQUIRED — the manual calibration is incompatible with this frame geometry/source. Recalibrate this image.")
            return
        candidate_profile = repo.active_calibration(station.id)
        expected_size = ((candidate_profile.frame_width, candidate_profile.frame_height)
                         if candidate_profile is not None else (width, height))
        if not station_frame_compatible(station.source_identifier, frame_source_id,
                                        expected_size, (width, height),
                                        source_type=frame_source_type):
            action = station_profile_action(st.session_state, identity, station.id, -1)
            if action not in {"manual_override", "cleared"}:
                st.session_state.calibration = None
                clear_station_provenance(st.session_state, preserve_manual=True)
                st.session_state.inspection = None
                st.session_state.working_bgr = None
                st.session_state.processed_frame_identity = None
            st.error(
                "CALIBRATION REQUIRED — captured source type, source ID, or frame geometry is not compatible with this station profile. "
                f"Expected {station.source_identifier or '(not configured)'!r}; received {frame_source_id or '(unknown)'!r}. "
                "Use the assigned camera/source or continue with pixel-only inspection."
            )
            return
        profile = repo.active_calibration(station.id, (width, height))
        if profile is None:
            latest = repo.latest_calibration(station.id)
            action = station_profile_action(st.session_state, identity, station.id, -1)
            if action not in {"manual_override", "cleared"}:
                st.session_state.calibration = None
                clear_station_provenance(st.session_state)
                st.session_state.inspection = None
                st.session_state.working_bgr = None
                st.session_state.processed_frame_identity = None
                if latest is not None and latest.frame_width == width and latest.frame_height == height:
                    reason = repo.eligibility_reason(latest)
                    st.error(f"CALIBRATION BLOCKED — profile v{latest.version} is not eligible for dimensional inspection. {reason} Geometry-only VALID status and operator acknowledgment do not establish physical accuracy. Pixel-only inspection remains available.")
                else:
                    st.error("CALIBRATION REQUIRED — no profile matches this station and frame resolution. Pixel-only inspection remains available.")
            return
        action = station_profile_action(st.session_state, identity, station.id, profile.id)
        if action in {"manual_override", "cleared"}:
            st.caption("Station profile is not applied to this frame: an explicit per-image calibration override or clear is active.")
            return
        if action == "reuse":
            st.caption(f"Active fixed profile v{profile.version} reused · station {station.station_code} · frame {width}×{height}.")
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
            st.session_state.inspection = None
            st.session_state.working_bgr = None
            st.session_state.processed_frame_identity = None
            st.error(f"CALIBRATION REQUIRED — saved profile failed integrity validation ({exc}). Pixel-only inspection remains available.")
            return
        st.caption(f"{repo.eligibility_reason(profile)} Profile v{profile.version} · camera {profile.camera_id or 'unassigned'} · matching frame {width}×{height}. Movement is not detectable from resolution alone.")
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


def _segment_tab() -> None:
    image = st.session_state.get("captured_bgr")
    if image is None:
        st.info("Capture a frame before segmentation.")
        return
    settings = st.session_state.settings
    st.subheader("Parameters")
    mode = st.selectbox(
        "Threshold",
        ["otsu", "adaptive", "border_contrast", "canny"],
        index=["otsu", "adaptive", "border_contrast", "canny"].index(settings.threshold_mode)
        if settings.threshold_mode in {"otsu", "adaptive", "border_contrast", "canny"}
        else 0,
    )
    blur = st.slider("Gaussian blur", 1, 21, int(settings.blur_kernel), step=2)
    invert = st.checkbox("Invert foreground and background", value=bool(settings.invert))
    morph = st.slider("Morphology kernel", 1, 15, int(settings.morph_kernel), step=2)
    opened = st.slider("Open iterations", 0, 4, int(settings.morph_open))
    closed = st.slider("Close iterations", 0, 4, int(settings.morph_close))
    canny_low = st.slider("Canny low", 0, 255, int(settings.canny_low))
    canny_high = st.slider("Canny high", 1, 400, int(settings.canny_high))
    adaptive_block = st.slider("Adaptive block size", 3, 99, 31, step=2)
    adaptive_c = st.slider("Adaptive threshold constant", -20, 20, 5)
    st.caption(
        "Otsu and border contrast use the whole frame. Adaptive block and constant apply only in adaptive mode. "
        "Border contrast treats the frame edge as the table. Invert swaps the mask after that border check."
    )
    min_area = st.slider("Minimum area ratio", 0.0, 0.1, float(settings.min_area_ratio), step=0.001)
    max_objects = st.slider("Maximum objects", 1, 20, int(settings.max_objects))
    candidates = []
    previous = st.session_state.get("inspection")
    if previous is not None:
        candidates = previous.segmentation.candidates
    selected = 0
    if candidates:
        selected = st.selectbox(
            "Selected outline",
            list(range(len(candidates))),
            format_func=lambda index: f"Object {index + 1} · {candidates[index].area_px:.0f} px²",
        )
    params = SegmentationParams(
        blur_kernel=int(blur),
        threshold_mode=mode,
        invert=bool(invert),
        morph_kernel=int(morph),
        morph_open=int(opened),
        morph_close=int(closed),
        canny_low=int(canny_low),
        canny_high=int(canny_high),
        adaptive_block=int(adaptive_block),
        adaptive_c=int(adaptive_c),
        min_area_ratio=float(min_area),
        max_objects=int(max_objects),
        selected_index=int(selected),
    )
    st.session_state.seg_params = params
    col1, col2 = st.columns(2)
    if col1.button("Process in pixels", type="primary"):
        _process(None)
    if col2.button("Process with calibration"):
        calibration = st.session_state.get("calibration")
        if calibration is None or not calibration.valid:
            st.error("There is no valid calibration. Centimetres were not calculated.")
        else:
            _process(calibration)
    inspection = st.session_state.get("inspection")
    working = st.session_state.get("working_bgr")
    if inspection is not None and working is not None:
        if inspection.segmentation.accuracy_claim:
            banner("ok", inspection.segmentation.message)
        elif inspection.segmentation.measurement_allowed:
            banner("warn", inspection.segmentation.message)
        else:
            banner("bad", inspection.segmentation.message)
        st.write(
            f"Contrast span (1st–99th percentile): {inspection.segmentation.contrast:.1f}. "
            f"Filtered objects: {inspection.segmentation.object_count}. "
            f"Raw components: {inspection.segmentation.raw_component_count}."
        )
        left, right = st.columns(2)
        with left:
            show_bgr(working, "Working image (rectified when a homography is active)")
        with right:
            mask = inspection.segmentation.mask
            if mask is not None:
                st.image(mask, caption="Foreground mask", use_container_width=True)
            else:
                st.info("No mask was produced.")


def _measure_tab() -> None:
    inspection = st.session_state.get("inspection")
    working = st.session_state.get("working_bgr")
    if inspection is None or working is None:
        st.info("Process a frame on the Segment tab. This tab does not invent measurements.")
        return
    for note in inspection.warnings:
        banner("warn" if UNCALIBRATED_BANNER in note or "perspective" in note.lower() else "bad", note)
    geometry = inspection.geometry
    if geometry is None:
        st.warning("Pixel and centimetre geometry were withheld because the outline was not accepted.")
        return
    if not geometry.calibrated:
        banner("bad", f"{UNCALIBRATED_BANNER} — centimetre columns are intentionally empty.")
    measurement_table(geometry.measurements)
    if geometry.centroid_px is not None:
        st.write(
            f"Centroid (pixels): ({geometry.centroid_px[0]:.1f}, {geometry.centroid_px[1]:.1f}). "
            + (
                f"Centroid on the rectified plane: ({geometry.centroid_cm[0]:.2f}, {geometry.centroid_cm[1]:.2f}) cm from the reference origin."
                if geometry.centroid_cm is not None
                else "No physical origin is available for the centroid."
            )
        )
    descriptors = geometry.descriptors
    st.write(
        "Shape descriptors — "
        f"circularity { _fmt(descriptors.circularity) }, "
        f"solidity { _fmt(descriptors.solidity) }, "
        f"extent { _fmt(descriptors.extent) }, "
        f"rectangularity { _fmt(descriptors.rectangularity) }, "
        f"aspect { _fmt(descriptors.aspect_ratio) }, "
        f"equivalent diameter { _fmt(descriptors.equivalent_diameter_px) } px"
        + (
            f" / {descriptors.equivalent_diameter_cm:.2f} cm"
            if descriptors.equivalent_diameter_cm is not None
            else ""
        )
        + ". Equivalent diameter is an area approximation, not a measured caliper diameter."
    )
    st.subheader("Distance between two points")
    points = collect_points(working, "distance", 2, "Click the two points on the working image.")
    if st.button("Calculate point distance"):
        if len(points) < 2:
            st.error("Select two points.")
        else:
            st.session_state.distance_measurement = distance_measurement(
                points[0], points[1], st.session_state.get("calibration") if geometry.calibrated else None
            )
    if st.session_state.get("distance_measurement") is not None:
        measurement_table([st.session_state.distance_measurement])


def _garment_tab() -> None:
    category = st.session_state.get("inspection_object_category", "sportswear")
    if category not in {"sportswear", "garment"}:
        st.info(f"Garment-specific landmarks are disabled for the {category} category. Use calibrated planar geometry and that product's category-specific specification instead.")
        return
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
    options = AnnotationOptions(
        contour=st.checkbox("Contour", value=True),
        mask=st.checkbox("Mask tint", value=True),
        calibration=st.checkbox("Calibration reference", value=True),
        measurements=st.checkbox("Measurement lines", value=True),
        rotated_box=st.checkbox("Rotated box", value=True),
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
        rotated_box=None if geometry is None else geometry.rotated_box,
        centroid=None if geometry is None else geometry.centroid_px,
        orientation_deg=None if geometry is None else geometry.orientation_deg,
        options=options,
    )
    show_bgr(annotated, "Annotated working image")
    st.caption("Green outline, orange rotated box, magenta calibration, teal orientation. Labels are in centimetres only when calibration is valid.")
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
        specs = SpecificationRepository(session).list(product_variant_id=variant_id, status="APPROVED")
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
            st.info("Process the captured frame on the Segment tab, then return here.")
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


def _process(calibration) -> None:
    image = st.session_state.get("captured_bgr")
    params = st.session_state.get("seg_params") or SegmentationParams()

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
    st.session_state.processed_frame_identity = _current_frame_identity(image)
    st.session_state.manual_measurements = {}
    st.session_state.distance_measurement = None
    st.success("Frame processed. Review the outline before reading any size.")


def _apply_profile(profile, *, save_fixed: bool) -> None:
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
    st.session_state.inspection = None
    st.session_state.working_bgr = None
    st.session_state.processed_frame_identity = None
    banner("ok", f"Calibration accepted · {profile.method} · {profile.pixels_per_cm:.3f} px/cm · {profile.timestamp}")
    if save_fixed:
        path = PROJECT_ROOT / st.session_state.settings.calibration_dir / "fixed_table.json"
        saved = guard(lambda: save_profile(profile, path))
        if saved is not None:
            st.success(f"Saved fixed-table profile to {saved.as_posix()}.")


def _show_active_calibration() -> None:
    profile = st.session_state.get("calibration")
    if profile is None:
        banner("bad", f"{UNCALIBRATED_BANNER}. Pixel measurements can still be run. Centimetres stay hidden.")
        return
    st.write(
        f"Method {profile.method} · source {profile.source} · camera {profile.camera_id or 'unspecified'} · "
        f"perspective corrected: {'yes' if profile.perspective_corrected else 'no'}."
    )
    if st.session_state.get("station_calibration_profile_id") is not None:
        st.success("Calibration provenance: independently reference-verified fixed-station profile.")
    else:
        st.warning("Calibration provenance: operator-entered per-image reference. This is not an independently verified fixed-station profile.")


def _store_frame(image, source_name: str, camera_id: str) -> None:
    calibration = st.session_state.get("calibration")
    profile_id = st.session_state.get("station_calibration_profile_id")
    station_profile_compatible = (
        profile_id is not None
        and st.session_state.get("station_profile_source_id") == camera_id
        and st.session_state.get("station_profile_resolution") == (int(image.shape[1]), int(image.shape[0]))
    )
    if not station_profile_compatible:
        if calibration is not None:
            st.warning("The previous per-image calibration was cleared. Calibrate this frame or load a compatible station profile.")
        st.session_state.calibration = None
        clear_station_provenance(st.session_state)
        st.session_state.station_profile_cleared_frame = None
        st.session_state.manual_calibration_frame = None
    else:
        st.session_state.station_profile_frame = None
    st.session_state.captured_bgr = image
    st.session_state.source_name = source_name
    st.session_state.camera_id = camera_id
    for point_key in ("two_point_points", "rectangle_points", "station_calibration_corners_points"):
        st.session_state[point_key] = []
    for click_key in ("two_point_last_click", "rectangle_last_click", "station_calibration_corners_last_click"):
        st.session_state[click_key] = None
    # A new frame requires fresh, intentional physical-reference inputs.
    for key in ("manual_two_point_length_cm", "manual_rectangle_width_cm", "manual_rectangle_height_cm",
                "manual_grid_spacing_cm", "manual_aruco_size_cm"):
        st.session_state[key] = 0.0
    st.session_state.manual_two_point_length_confirmed = False
    st.session_state.capture_timestamp = datetime.now(timezone.utc).timestamp()
    st.session_state.calibration_source_type = None
    if source_name.startswith("sample") or "synthetic" in source_name:
        st.session_state.capture_source_type = "synthetic"
    elif source_name.startswith("webcam") or "local-camera" in source_name:
        st.session_state.capture_source_type = "local_webcam"
    elif source_name.startswith("video:"):
        st.session_state.capture_source_type = "video_frame"
    elif source_name.startswith("remote-stream:"):
        st.session_state.capture_source_type = "remote_camera"
    elif source_name.startswith("upload:"):
        st.session_state.capture_source_type = "image_upload"
    elif source_name == st.session_state.settings.camera_name:
        st.session_state.capture_source_type = "browser_camera"
    else:
        st.session_state.capture_source_type = "unknown"
    st.session_state.calibration_source_type = st.session_state.capture_source_type
    st.session_state.inspection = None
    st.session_state.working_bgr = None
    st.session_state.processed_frame_identity = None
    st.session_state.manual_measurements = {}
    st.session_state.distance_measurement = None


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
            _store_frame(checked, f"remote-stream:{camera_id}", camera_id)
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


def _fmt(value) -> str:
    if value is None:
        return "—"
    return f"{value:.3f}"

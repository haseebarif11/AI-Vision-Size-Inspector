"""Measurement studio. Capture stays separate from processing."""

from __future__ import annotations

import csv
import json
from io import StringIO
from pathlib import Path

import streamlit as st

from config.settings import PROJECT_ROOT
from core.annotation import AnnotationOptions, annotate
from core.calibration import aruco_available, calibrate_aruco, calibrate_fixed_table, calibrate_rectangle, calibrate_two_point
from core.camera import capture_webcam_frame, read_video_frame, video_properties
from core.errors import VisionError
from core.garment_measurement import GARMENT_FIELDS, measure_manual
from core.image_processing import ALLOWED_VIDEO_EXTENSIONS, encode_png, load_image_bytes, validate_image, write_png
from core.measurement_models import UNCALIBRATED_BANNER, SegmentationParams
from core.persistence import save_profile
from core.pipeline import distance_measurement, inspect_frame
from ui.components import collect_points, format_measurement, guard, measurement_table, show_bgr
from ui.styles import banner


def render_studio() -> None:
    st.title("Measurement studio")
    st.caption("Load a frame, calibrate the plane, then process. A capture is not measured until you ask.")
    status = st.empty()
    capture, calibrate, segment_tab, measure_tab, garment_tab, review = st.tabs(
        ["1. Capture", "2. Calibrate", "3. Segment", "4. Measure", "5. Garment", "6. Review"]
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
    with status.container():
        _status_row()


def _status_row() -> None:
    image = st.session_state.get("captured_bgr")
    calibration = st.session_state.get("calibration")
    inspection = st.session_state.get("inspection")
    cols = st.columns(4)
    cols[0].metric("Frame", "Loaded" if image is not None else "None")
    if image is not None:
        cols[0].caption(f"{image.shape[1]}×{image.shape[0]} · {st.session_state.get('source_name', '')}")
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
    settings = st.session_state.settings
    camera_id = st.session_state.get("camera_id") or settings.camera_name
    method = st.radio(
        "Method",
        ["Two-point reference", "Known rectangle", "Fixed table", "ArUco marker"],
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
        distance = st.number_input("Known length (cm)", min_value=0.0, value=10.0, step=0.1)
        if st.button("Validate two-point calibration", type="primary"):
            if len(points) < 2:
                st.error("Select two endpoints before validating.")
            else:
                profile = calibrate_two_point(
                    points[0], points[1], float(distance), camera_id=camera_id, image_size=size
                )
                _apply_profile(profile, save_fixed=False)
    elif method in {"Known rectangle", "Fixed table"}:
        points = collect_points(
            image,
            "rectangle",
            4,
            "Click top-left, top-right, bottom-right, then bottom-left. The order is checked and is not corrected for you.",
        )
        width = st.number_input("Reference width (cm)", min_value=0.0, value=30.0, step=0.1)
        height = st.number_input("Reference height (cm)", min_value=0.0, value=20.0, step=0.1)
        label = "Validate rectangle and rectify" if method == "Known rectangle" else "Validate and save fixed table"
        if st.button(label, type="primary"):
            if len(points) < 4:
                st.error("Select all four corners in the stated order.")
            else:
                builder = calibrate_fixed_table if method == "Fixed table" else calibrate_rectangle
                profile = builder(points, float(width), float(height), camera_id=camera_id, image_size=size)
                _apply_profile(profile, save_fixed=method == "Fixed table")
    else:
        if not aruco_available():
            st.warning("This OpenCV build has no ArUco detector. Use another calibration method.")
        else:
            st.caption("Dictionary DICT_4X4_50. The size is the printed black outer square, in centimetres.")
            marker_cm = st.number_input("Printed marker size (cm)", min_value=0.0, value=5.0, step=0.1)
            marker_id = st.number_input("Marker id (optional, -1 uses the first)", min_value=-1, value=-1, step=1)
            if st.button("Detect marker and calibrate", type="primary"):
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
        st.session_state.calibration = None
        st.session_state.inspection = None
        st.session_state.working_bgr = None
        st.success("Calibration cleared. The next process will stay in pixels.")
    _show_active_calibration()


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
        banner("bad", "Calibration rejected. Centimetre measurement stays disabled.")
        return
    st.session_state.calibration = profile
    st.session_state.inspection = None
    st.session_state.working_bgr = None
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


def _store_frame(image, source_name: str, camera_id: str) -> None:
    calibration = st.session_state.get("calibration")
    if calibration is not None and calibration.image_width and calibration.image_height:
        if image.shape[1] != calibration.image_width or image.shape[0] != calibration.image_height:
            st.session_state.calibration = None
            st.warning("The previous calibration was cleared because this frame has a different resolution.")
    st.session_state.captured_bgr = image
    st.session_state.source_name = source_name
    st.session_state.camera_id = camera_id
    st.session_state.inspection = None
    st.session_state.working_bgr = None
    st.session_state.manual_measurements = {}
    st.session_state.distance_measurement = None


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

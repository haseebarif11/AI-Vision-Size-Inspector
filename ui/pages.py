"""Pages other than the measurement studio."""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from config.settings import PROJECT_ROOT, save_settings
from core.errors import VisionError
from core.measurement_models import SegmentationParams
from core.persistence import load_profile
from ui.components import guard
from ui.styles import banner, card


def render_overview() -> None:
    st.title("Inspection desk")
    st.caption("Day 1 computer-vision foundation for flat sportswear and other planar objects.")
    banner(
        "warn",
        "Real-world accuracy is not validated yet. Synthetic tests check the geometry engine only. Use DAY1_VALIDATION.md before trusting a centimetre value.",
    )
    left, right = st.columns(2)
    with left:
        card(
            "What this station does",
            "Capture a top-down frame, calibrate on the same plane, segment the outline, and measure length, width, area, perimeter, orientation, and selected distances. Sportswear landmarks are automatic only when the silhouette supports them, otherwise you place the endpoints.",
            "Day 1",
        )
        card(
            "Calibration",
            "Two-point scale (no perspective correction), a known rectangle with homography, a saved fixed-table profile, and an ArUco marker when this OpenCV build can detect one. Invalid calibration never produces centimetres.",
            "Scale",
        )
    with right:
        card(
            "Not in this build",
            "Frigate streams, ERPNext, pass/fail against a product standard, inspection history, analytics charts, depth, thickness, and volume. Those pages are marked as later phases and do not store dummy records.",
            "Out of scope",
        )
        card(
            "How to start",
            "Open Measurement Studio, capture or upload a frame, then press Process. Capture and measurement are separate steps. A ruler or marker must lie on the same flat surface as the object.",
            "Operator",
        )
    image = st.session_state.get("captured_bgr")
    if image is None:
        st.info("No frame is loaded in this session.")
    else:
        st.write(f"Current frame: {st.session_state.get('source_name', 'frame')} · {image.shape[1]}×{image.shape[0]} pixels.")


def render_standards() -> None:
    st.title("Product standards")
    banner("warn", "Planned for Day 2. No product standard is loaded and no pass/fail decision is made.")
    st.markdown(
        """
        Day 2 will compare measurements with a local JSON or CSV standard (chest, body length,
        sleeve, shoulder, tolerances). ERPNext is not part of this application.

        The intended row is: `measurement`, `nominal_cm`, `tolerance_cm`. Until that comparison
        exists, this page does not accept a file and does not invent a compliance score.
        """
    )


def render_history() -> None:
    st.title("Inspection history")
    banner("warn", "Planned for Day 2. SQLite storage is not connected, and this page has no saved inspections.")
    st.markdown(
        "A later phase will store the frame, calibration identity, measurements, method (AUTO, MANUAL, or UNAVAILABLE), and operator notes. Nothing is written to a database from this screen."
    )


def render_analytics() -> None:
    st.title("Analytics")
    banner("warn", "Planned for a later phase. There are no inspection records, so no chart is shown.")
    st.markdown(
        "Plotly charts for deviation and reject rate will be added when real inspection records exist. This page does not display placeholder percentages."
    )


def render_settings() -> None:
    st.title("Settings")
    settings = st.session_state.settings
    st.caption("These limits and defaults are stored in config/user_settings.json on this PC.")
    with st.form("settings_form"):
        max_upload = st.number_input("Maximum upload (MB)", min_value=1.0, max_value=200.0, value=float(settings.max_upload_mb))
        min_edge = st.number_input("Minimum image edge (px)", min_value=8, max_value=2000, value=int(settings.min_edge))
        max_edge = st.number_input("Maximum image edge (px)", min_value=64, max_value=12000, value=int(settings.max_edge))
        camera_index = st.number_input("Webcam index", min_value=0, max_value=8, value=int(settings.camera_index))
        camera_name = st.text_input("Camera name", value=settings.camera_name)
        blur = st.slider("Default blur kernel", 1, 21, int(settings.blur_kernel), step=2)
        mode = st.selectbox(
            "Default threshold",
            ["otsu", "adaptive", "border_contrast", "canny"],
            index=["otsu", "adaptive", "border_contrast", "canny"].index(settings.threshold_mode)
            if settings.threshold_mode in {"otsu", "adaptive", "border_contrast", "canny"}
            else 0,
        )
        invert = st.checkbox("Invert foreground by default", value=bool(settings.invert))
        min_area = st.number_input("Minimum area ratio", min_value=0.0, max_value=0.2, value=float(settings.min_area_ratio), format="%.4f")
        max_objects = st.number_input("Maximum objects", min_value=1, max_value=50, value=int(settings.max_objects))
        submitted = st.form_submit_button("Save settings")
    if submitted:
        settings.max_upload_mb = float(max_upload)
        settings.min_edge = int(min_edge)
        settings.max_edge = int(max_edge)
        settings.camera_index = int(camera_index)
        settings.camera_name = camera_name.strip() or "local-camera"
        settings.blur_kernel = int(blur)
        settings.threshold_mode = mode
        settings.invert = bool(invert)
        settings.min_area_ratio = float(min_area)
        settings.max_objects = int(max_objects)
        try:
            if settings.max_edge <= settings.min_edge:
                raise VisionError("The maximum image edge must be larger than the minimum edge.", "invalid_settings")
            path = save_settings(settings)
        except VisionError as exc:
            st.error(exc.message)
        else:
            st.success(f"Saved settings to {path.name}.")
    profile_path = PROJECT_ROOT / settings.calibration_dir / "fixed_table.json"
    st.subheader("Fixed-table profile")
    if profile_path.exists():
        profile = guard(lambda: load_profile(profile_path))
        if profile is not None:
            if profile.valid:
                banner("ok", f"Saved profile is valid · {profile.pixels_per_cm:.3f} px/cm · {profile.timestamp}")
            else:
                banner("bad", "The saved profile failed revalidation and will not be used for centimetres.")
            st.write(" ".join(profile.validation_messages))
            if st.button("Load fixed-table profile into this session"):
                if profile.valid:
                    st.session_state.calibration = profile
                    st.session_state.inspection = None
                    st.success("Loaded the fixed-table profile. Process the current frame again.")
                else:
                    st.error("The profile is invalid, so it was not loaded.")
            if st.button("Delete saved fixed-table profile"):
                profile_path.unlink(missing_ok=True)
                st.success("Deleted the saved profile.")
                st.rerun()
    else:
        st.info("No fixed-table profile has been saved. Create one in Measurement Studio.")
    st.subheader("Segmentation defaults now")
    params = SegmentationParams(
        blur_kernel=settings.blur_kernel,
        threshold_mode=settings.threshold_mode,
        invert=settings.invert,
        min_area_ratio=settings.min_area_ratio,
        max_objects=settings.max_objects,
    )
    st.code(json.dumps(params.normalized().__dict__, indent=2), language="json")
    log_path = Path(settings.output_dir)
    if not log_path.is_absolute():
        log_path = PROJECT_ROOT / log_path
    st.caption(f"Log file: {(log_path / 'inspection.log').as_posix()}")

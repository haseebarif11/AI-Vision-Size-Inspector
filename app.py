"""Inspection desk entry point."""

from __future__ import annotations

import streamlit as st

from config.settings import PROJECT_ROOT, configure_logging, load_settings
from ui.pages import render_analytics, render_history, render_overview, render_settings, render_standards
from ui.studio import render_studio
from ui.styles import inject_css

PAGES = [
    "Overview",
    "Measurement Studio",
    "Product Standards",
    "Inspection History",
    "Analytics",
    "Settings",
]


def main() -> None:
    st.set_page_config(
        page_title="Inspection desk",
        page_icon="▣",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_css()
    if "settings" not in st.session_state:
        settings = load_settings()
        output = PROJECT_ROOT / settings.output_dir
        configure_logging(settings.log_level, output)
        st.session_state.settings = settings
        st.session_state.calibration = None
        st.session_state.captured_bgr = None
        st.session_state.working_bgr = None
        st.session_state.inspection = None
        st.session_state.manual_measurements = {}
        st.session_state.distance_measurement = None
        st.session_state.source_name = None
        st.session_state.camera_id = None
    _sidebar()
    page = st.session_state.page
    if page == "Overview":
        render_overview()
    elif page == "Measurement Studio":
        render_studio()
    elif page == "Product Standards":
        render_standards()
    elif page == "Inspection History":
        render_history()
    elif page == "Analytics":
        render_analytics()
    else:
        render_settings()


def _sidebar() -> None:
    st.sidebar.markdown("### Inspection desk")
    st.sidebar.caption("Planar measurement · local · Day 1")
    st.sidebar.radio("Navigate", PAGES, key="page", label_visibility="collapsed")
    st.sidebar.divider()
    calibration = st.session_state.get("calibration")
    if calibration is not None and calibration.valid:
        st.sidebar.markdown(f"**Calibrated**  \n{calibration.method}")
    else:
        st.sidebar.markdown("**UNCALIBRATED**  \nCentimetres are hidden")
    frame = st.session_state.get("captured_bgr")
    if frame is None:
        st.sidebar.caption("No frame loaded")
    else:
        st.sidebar.caption(f"Frame {frame.shape[1]}×{frame.shape[0]}")
    st.sidebar.caption("Depth, volume, and thickness are not measured from one RGB frame.")


if __name__ == "__main__":
    main()

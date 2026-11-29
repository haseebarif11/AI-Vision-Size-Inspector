"""Inspection desk entry point."""

from __future__ import annotations

import streamlit as st

from config.settings import PROJECT_ROOT, configure_logging, load_settings
from database.engine import init_db
from ui.pages import (
    render_analytics,
    render_accuracy_validation,
    render_frigate_setup,
    render_reference_shape,
    render_history,
    render_products,
    render_settings,
    render_standards,
    render_station_setup,
)
from ui.studio import render_studio
from ui.garment import render_automatic_garment_page
from ui.styles import inject_css

PAGES = [
    "Automatic Garment Inspection",
    "Measurement Studio",
    "Inspection Station Setup",
    "Inspection History",
    "More tools",
]
TOOLS = [
    "Product Catalog",
    "Product Standards",
    "Analytics",
    "Accuracy Validation",
    "Frigate Cameras",
    "Reference Shape",
    "Settings",
]


def main() -> None:
    st.set_page_config(
        page_title="AI Vision Size Inspector",
        page_icon="▣",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_css()

    # Safe database initialization. The operational database starts empty;
    # demonstration records must be deliberately imported by the operator.
    if "db_initialized" not in st.session_state:
        init_db()
        st.session_state.db_initialized = True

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

    page = _sidebar()
    if page != "Measurement Studio" and st.session_state.get("remote_preview_active"):
        st.session_state.remote_preview_active = False
    if page == "Measurement Studio":
        render_studio()
    elif page == "Automatic Garment Inspection":
        render_automatic_garment_page()
    elif page == "Inspection Station Setup":
        render_station_setup()
    elif page == "Product Catalog":
        render_products()
    elif page == "Product Standards":
        render_standards()
    elif page == "Inspection History":
        render_history()
    elif page == "Analytics":
        render_analytics()
    elif page == "Accuracy Validation":
        render_accuracy_validation()
    elif page == "Frigate Cameras":
        render_frigate_setup()
    elif page == "Reference Shape":
        render_reference_shape()
    else:
        render_settings()


def _sidebar() -> str:
    st.sidebar.markdown("### Size Inspector")
    if st.session_state.get("page") not in (None, *PAGES):
        st.session_state.page = PAGES[0]
    page = st.sidebar.radio("Navigate", PAGES, key="page", label_visibility="collapsed")
    if page == "More tools":
        return st.sidebar.selectbox("Tool", TOOLS, key="additional_tool")
    return page


if __name__ == "__main__":
    main()

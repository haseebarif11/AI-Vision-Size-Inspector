"""Streamlit pages for Dashboard, Product Catalog, Standards Library, Inspection History, Analytics, and Settings."""

from __future__ import annotations

import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import cv2
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from config.settings import PROJECT_ROOT, save_settings
from core.category_measurements import dimensions_for_category
from core.decision_engine import COMPLIANCE_SCORE_DEFINITION, unit_for_dimension
from core.frigate import FrigateClient, FrigateError, FrigateSettings
from core.image_processing import load_image_bytes, validate_image, write_png
from core.reporting import (
    export_inspections_to_csv,
    export_specification_to_csv,
    generate_inspection_pdf,
    import_specification_from_csv,
)
from core.volume import cuboid_volume_cm3
from database.engine import get_database_url, get_db_session, init_db
from database.models import (
    Customer,
    Inspection,
    MeasurementSpecification,
    Product,
    ProductVariant,
    SpecificationDimension,
    CameraSource,
    StationCalibrationProfile,
)
from database.repositories import (
    AccuracyRepository,
    CustomerRepository,
    InspectionRepository,
    ProductRepository,
    ProductVariantRepository,
    RepositoryError,
    SpecificationRepository,
    CameraRepository,
    StationRepository,
)
from database.seed import seed_database, seed_sample_inspections_if_empty
from ui.components import guard
from ui.styles import banner, card
from core.calibration import calibrate_fixed_table
from ui.components import collect_points


def _positive_finite(value: object) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


# =====================================================================
# 1. OVERVIEW / DASHBOARD
# =====================================================================

def render_station_setup() -> None:
    """Register a fixed station and save validated planar calibration versions."""
    st.title("Inspection Station Setup")
    st.caption("Set up a fixed camera and inspection plane once. Reuse requires the same camera pose and table geometry.")
    st.warning("Resolution checks cannot detect camera movement, tilt, rotation, crop, or zoom. Verify the station with a visible fixed reference after any disturbance and periodically per site policy.")
    st.info("State meanings: software geometry VALID means the homography passed geometric checks; Active means this is the current administratively enabled version; inspection eligible requires an independent physical reference check with status PASS and an exact match to the configured station camera and source. An operator acknowledgment alone never makes a profile eligible.")
    init_db()
    with get_db_session() as session:
        station_repo = StationRepository(session)
        camera_repo = CameraRepository(session)
        cameras = camera_repo.list(enabled_only=True)
        with st.form("station_register"):
            code = st.text_input("Station ID", key="station_code")
            name = st.text_input("Station name", key="station_name")
            camera_labels = {"No registered camera": None}
            camera_labels.update({f"{c.name} ({c.source_type})": c.id for c in cameras})
            camera_label = st.selectbox("Assign camera", list(camera_labels), key="station_camera")
            source = st.text_input("Source identifier", help="Must exactly match the selected capture source ID in Measurement Studio (for example, OverheadCam:0 or 192.168.1.20:554). Do not enter private credentials.")
            notes = st.text_area("Administrator notes")
            if st.form_submit_button("Register / update station"):
                try:
                    station_repo.create_or_update(code, name, camera_labels[camera_label], source, notes)
                    session.commit()
                    st.success("Station saved.")
                except RepositoryError as exc:
                    st.error(exc.message)

        stations = station_repo.list(active_only=True)
        if not stations:
            st.info("Register a station before calibrating its inspection area.")
            return
        station_map = {f"{s.station_code} — {s.name}": s for s in stations}
        selected = st.selectbox("Station to calibrate", list(station_map), key="station_calibration_select")
        station = station_map[selected]
        frame = st.session_state.get("captured_bgr")
        st.caption("Load/capture a frame in Measurement Studio, then return here to select its four inspection-plane corners in top-left, top-right, bottom-right, bottom-left order.")
        if frame is None:
            st.error("CALIBRATION REQUIRED — load a calibration image in Measurement Studio first.")
            return
        frame_signature = (st.session_state.get("source_name"), st.session_state.get("capture_timestamp"),
                           int(frame.shape[1]), int(frame.shape[0]))
        if st.session_state.get("station_calibration_frame_signature") != frame_signature:
            st.session_state.station_calibration_corners_points = []
            st.session_state.station_calibration_corners_last_click = None
            st.session_state.station_plane_width_cm = 0.0
            st.session_state.station_plane_height_cm = 0.0
            st.session_state.station_calibration_frame_signature = frame_signature
        st.image(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), caption=f"Calibration frame · {frame.shape[1]} × {frame.shape[0]}", use_container_width=True)
        points = collect_points(frame, "station_calibration_corners", 4, "Select the known rectangular inspection area corners in clockwise order, starting at top-left.")
        c1, c2 = st.columns(2)
        with c1:
            width_cm = st.number_input("Inspection plane width (cm)", min_value=0.0, value=0.0, key="station_plane_width_cm")
        with c2:
            height_cm = st.number_input("Inspection plane height (cm)", min_value=0.0, value=0.0, key="station_plane_height_cm")
        operator_notes = st.text_input("Calibration / reference details", placeholder="Known plate or grid ID; setup notes")
        if not station.source_identifier:
            st.warning("Add the exact capture source identifier to the station registration before activating a reusable profile.")
        if st.button("Validate calibration profile", type="primary", disabled=len(points) != 4 or not station.source_identifier or not _positive_finite(width_cm) or not _positive_finite(height_cm)):
            profile = calibrate_fixed_table(points, width_cm, height_cm,
                camera_id=str(station.camera_id or station.station_code),
                source=station.source_identifier or station.station_code,
                image_size=(frame.shape[1], frame.shape[0]))
            if not profile.valid:
                st.error("Calibration rejected: " + " ".join(profile.validation_messages))
            else:
                payload = {
                    "method": profile.method, "homography": profile.homography,
                    "reference_points": profile.reference_points,
                    "output_size": profile.output_size, "pixels_per_cm": profile.pixels_per_cm,
                    "timestamp": profile.timestamp, "notes": profile.notes,
                    "image_width": profile.image_width, "image_height": profile.image_height,
                    "camera_id": profile.camera_id, "source": profile.source,
                    "camera_geometry_warning": "Movement, crop, zoom and focus change are not inferred from resolution alone.",
                }
                saved = station_repo.save_calibration(station.id, station.camera_id,
                    station.source_identifier or station.station_code, frame.shape[1], frame.shape[0],
                    width_cm, height_cm, payload, "UNVERIFIED", "Four-point homography passed software geometric validation; independent physical accuracy verification is pending.", operator_notes)
                session.commit()
                st.warning(f"Profile v{saved.version} passed software geometry validation and is NOT PHYSICALLY VERIFIED. Record an independent measured-reference PASS below to enable automatic reuse. It applies only to this fixed camera pose and plane.")
        profiles = (session.query(StationCalibrationProfile).filter_by(station_id=station.id)
                    .order_by(StationCalibrationProfile.version.desc()).all())
        if profiles:
            st.subheader("Calibration history")
            st.dataframe([{"Version": p.version, "Geometry": p.validation_status, "Active (lifecycle)": p.active,
                           "Operational eligibility": station_repo.eligibility_reason(p),
                           "Camera ID": p.camera_id, "Frame": f"{p.frame_width}×{p.frame_height}",
                           "Plane (cm)": f"{p.plane_width_cm:g}×{p.plane_height_cm:g}",
                           "Profile state": p.profile_status,
                           "Physical verification": p.physical_verification_status,
                           "Created": p.created_at}
                          for p in profiles], use_container_width=True, hide_index=True)
            latest = profiles[0]
            st.markdown(f"**Verify current profile v{latest.version}**")
            st.caption("A PASS acknowledgment records only an operator check and does not establish physical accuracy. Enter independently verified reference dimensions below to perform a quantitative check. A failed check disables this profile.")
            with st.form(f"station_verify_{latest.id}"):
                verified_by = st.text_input("Verified by *", key=f"verify_by_{latest.id}")
                verify_mode = st.selectbox("Verification evidence", ["Operator acknowledgment only", "Measured physical reference"], key=f"verify_mode_{latest.id}")
                verify_result = "PASS" if verify_mode == "Operator acknowledgment only" else "FAIL"
                verify_details = st.text_area("Reference ID and verification notes *", key=f"verify_details_{latest.id}")
                ref_width = ref_height = measured_width = measured_height = threshold = None
                if verify_mode == "Measured physical reference":
                    ref_width = st.number_input("Verified reference width (cm)", min_value=0.0, value=0.0, key=f"ref_width_{latest.id}")
                    ref_height = st.number_input("Verified reference height (cm)", min_value=0.0, value=0.0, key=f"ref_height_{latest.id}")
                    measured_width = st.number_input("Image-measured reference width (cm)", min_value=0.0, value=0.0, key=f"measured_width_{latest.id}")
                    measured_height = st.number_input("Image-measured reference height (cm)", min_value=0.0, value=0.0, key=f"measured_height_{latest.id}")
                    threshold = st.number_input("Maximum accepted absolute error (cm)", min_value=0.001, value=0.2, key=f"verify_threshold_{latest.id}")
                dimensions_supplied = (verify_mode == "Operator acknowledgment only" or all(_positive_finite(value) for value in (ref_width, ref_height, measured_width, measured_height)))
                if st.form_submit_button("Record verification", disabled=latest.profile_status not in {"VALID", "UNVERIFIED", "VERIFIED"} or not dimensions_supplied):
                    try:
                        event = station_repo.record_verification(
                            latest.id, verify_result, verify_details, verified_by,
                            reference_width_cm=ref_width, reference_height_cm=ref_height,
                            measured_width_cm=measured_width, measured_height_cm=measured_height,
                            threshold_cm=threshold)
                        session.commit()
                        if event.result == "FAIL":
                            st.error("Verification failed. The profile was deactivated; use pixel-only inspection until recalibrated.")
                        elif event.verification_type == "OPERATOR_ACKNOWLEDGMENT":
                            st.warning("Operator acknowledgment recorded. Physical status remains NOT PHYSICALLY VERIFIED.")
                        else:
                            st.success(f"Physical reference check {event.result}; maximum absolute error {event.max_error_cm:.3f} cm (limit {event.threshold_cm:.3f} cm).")
                    except RepositoryError as exc:
                        st.error(exc.message)

def render_overview() -> None:
    st.title("Size Inspection Dashboard")
    st.caption("Local AI Vision Quality Management & Production Intelligence Platform")

    init_db()

    with get_db_session() as session:
        insp_repo = InspectionRepository(session)
        prod_repo = ProductRepository(session)
        var_repo = ProductVariantRepository(session)
        cust_repo = CustomerRepository(session)

        products = prod_repo.list(active_only=True)
        prod_options = {"All Products": None}
        for p in products:
            prod_options[f"{p.product_name} ({p.item_code})"] = p.id

        col_f1, col_f2 = st.columns([2, 1])
        with col_f1:
            selected_prod_label = st.selectbox("Filter Product", list(prod_options.keys()))
            selected_prod_id = prod_options[selected_prod_label]
        with col_f2:
            size_filter = st.selectbox("Filter Size", ["ALL", "S", "M", "L", "XL", "XXL", "Standard"])

        analytics = insp_repo.get_analytics(product_id=selected_prod_id, size=size_filter)

        # Demo data notice if applicable
        has_demo = False
        recent, total_count = insp_repo.list(product_id=selected_prod_id, limit=5)
        for r in recent:
            if "DEMO" in (r.inspection_number or "") or "Sample" in (r.operator_name or ""):
                has_demo = True
                break

        if has_demo:
            st.info(
                "ℹ️ **Notice: Sample Demo Data Present** — Some inspection records displayed are benchmark demonstration "
                "data from the concept specification. New inspections performed in the Measurement Studio will appear here."
            )

        # Metric Cards
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Total Inspections", analytics["total_inspections"])
        c2.metric("Passed (PASS)", analytics["pass_count"])
        c3.metric("Failed (FAIL)", analytics["fail_count"])
        c4.metric("Incomplete", analytics["incomplete_count"])
        c5.metric("Rejection Rate", f"{analytics['rejection_rate']:.1f}%")

        if analytics["total_inspections"] == 0:
            st.warning("No inspection records found for the selected filters. Perform an inspection in Measurement Studio.")
            return

        st.divider()

        # Visual Analytics Charts
        ch1, ch2 = st.columns(2)
        with ch1:
            st.subheader("Inspection Decisions Distribution")
            labels = ["PASS", "FAIL", "INCOMPLETE"]
            values = [analytics["pass_count"], analytics["fail_count"], analytics["incomplete_count"]]
            colors = ["#166534", "#b91c1c", "#92400e"]

            if sum(values) > 0:
                fig_pie = go.Figure(
                    data=[
                        go.Pie(
                            labels=labels,
                            values=values,
                            hole=0.45,
                            marker=dict(colors=colors),
                            textinfo="label+value+percent",
                        )
                    ]
                )
                fig_pie.update_layout(margin=dict(t=20, b=20, l=20, r=20), height=280)
                st.plotly_chart(fig_pie, use_container_width=True)

        with ch2:
            st.subheader("Top Dimension Failures")
            failed_dims = analytics["failed_dimensions"]
            if failed_dims:
                df_fail = pd.DataFrame(failed_dims)
                fig_bar = px.bar(
                    df_fail,
                    x="count",
                    y="dimension",
                    orientation="h",
                    color="count",
                    color_continuous_scale="Reds",
                    labels={"count": "Failure Count", "dimension": "Dimension"},
                )
                fig_bar.update_layout(margin=dict(t=20, b=20, l=20, r=20), height=280, showlegend=False)
                st.plotly_chart(fig_bar, use_container_width=True)
            else:
                st.success("No dimensional failures recorded for current selection.")

        # Timeline Trend
        date_groups = analytics["inspections_by_date"]
        if date_groups:
            st.subheader("Inspections Over Time")
            df_dates = pd.DataFrame(date_groups)
            fig_trend = px.bar(
                df_dates,
                x="date",
                y="count",
                color="status",
                color_discrete_map={"PASS": "#166534", "FAIL": "#b91c1c", "INCOMPLETE": "#92400e"},
                barmode="group",
                labels={"date": "Inspection Date", "count": "Inspections Count", "status": "Result"},
            )
            fig_trend.update_layout(margin=dict(t=20, b=20, l=20, r=20), height=260)
            st.plotly_chart(fig_trend, use_container_width=True)

        # Recent Inspections Table
        st.subheader("Latest Inspections")
        table_rows = []
        for insp in recent:
            table_rows.append(
                {
                    "Inspection #": insp.inspection_number,
                    "Date": insp.inspection_datetime.strftime("%Y-%m-%d %H:%M"),
                    "Product": insp.product_variant.product.product_name,
                    "Size": insp.product_variant.size,
                    "Result": insp.overall_status,
                    "Score (%)": f"{insp.compliance_score:.1f}%" if insp.compliance_score is not None else "N/A",
                    "Operator": insp.operator_name,
                    "Batch": insp.batch_number or "N/A",
                }
            )
        if table_rows:
            st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)


# =====================================================================
# 2. PRODUCT MANAGEMENT
# =====================================================================

def render_products() -> None:
    st.title("Product Management")
    st.caption("Maintain item catalog, sizes, variants, and product categories.")

    init_db()

    tab_list, tab_add_prod, tab_variants, tab_archive = st.tabs(
        ["📦 Product Catalog", "➕ New Product", "🏷️ Product Variants", "🗄️ Archiving & Integrity"]
    )

    with get_db_session() as session:
        prod_repo = ProductRepository(session)
        var_repo = ProductVariantRepository(session)

        # ---------------- TAB 1: Product List ----------------
        with tab_list:
            col_search, col_cat, col_act = st.columns([2, 1, 1])
            with col_search:
                search_term = st.text_input("Search Code or Name", key="prod_search")
            with col_cat:
                cat_filter = st.selectbox(
                    "Category",
                    ["all", "sportswear", "garment", "shirt", "trouser", "packaging", "manufacturing", "agriculture", "custom"],
                )
            with col_act:
                active_only = st.checkbox("Active items only", value=True)

            products = prod_repo.list(active_only=active_only, category=cat_filter, search=search_term)

            if not products:
                st.info("No matching products found.")
            else:
                for p in products:
                    with st.expander(f"{p.product_name} [{p.item_code}] — {p.category.upper()}", expanded=False):
                        st.markdown(f"**Item Code:** `{p.item_code}` | **Category:** `{p.category}` | **Status:** `{'ACTIVE' if p.active else 'ARCHIVED'}`")
                        if p.description:
                            st.write(p.description)
                        st.markdown(f"**Variants ({len(p.variants)}):**")
                        if p.variants:
                            var_data = [
                                {
                                    "Size": v.size,
                                    "SKU": v.SKU,
                                    "Color": v.color or "N/A",
                                    "Status": "ACTIVE" if v.active else "ARCHIVED",
                                }
                                for v in p.variants
                            ]
                            st.dataframe(pd.DataFrame(var_data), use_container_width=True, hide_index=True)
                        else:
                            st.caption("No size variants created yet.")

                        with st.container(border=True):
                            st.markdown(f"**Edit Product Details · {p.item_code}**")
                            with st.form(f"edit_prod_form_{p.id}"):
                                edit_name = st.text_input("Product Name", value=p.product_name)
                                cat_choices = ["sportswear", "garment", "shirt", "trouser", "packaging", "manufacturing", "agriculture", "custom"]
                                cat_idx = cat_choices.index(p.category) if p.category in cat_choices else 0
                                edit_cat = st.selectbox("Category", cat_choices, index=cat_idx)
                                edit_desc = st.text_area("Description", value=p.description or "")
                                edit_submit = st.form_submit_button("Save Changes", type="primary")

                                if edit_submit:
                                    if not edit_name.strip():
                                        st.error("Product name cannot be empty.")
                                    else:
                                        try:
                                            prod_repo.update(
                                                product_id=p.id,
                                                product_name=edit_name,
                                                category=edit_cat,
                                                description=edit_desc,
                                            )
                                            session.commit()
                                            st.success(f"Product '{p.item_code}' updated successfully!")
                                            st.rerun()
                                        except RepositoryError as exc:
                                            st.error(exc.message)

        # ---------------- TAB 2: Add Product ----------------
        with tab_add_prod:
            st.subheader("Register New Product")
            with st.form("new_product_form"):
                item_code = st.text_input("Item Code * (e.g., SS-002, PKG-100)", help="Unique SKU identifier")
                product_name = st.text_input("Product Name * (e.g., Performance Sportswear Jersey)")
                category = st.selectbox(
                    "Category *",
                    ["sportswear", "garment", "shirt", "trouser", "packaging", "manufacturing", "agriculture", "custom"],
                )
                description = st.text_area("Product Description")
                submitted = st.form_submit_button("Create Product", type="primary")

                if submitted:
                    if not item_code.strip() or not product_name.strip():
                        st.error("Item Code and Product Name are required.")
                    else:
                        try:
                            prod_repo.create(
                                item_code=item_code,
                                product_name=product_name,
                                category=category,
                                description=description,
                                active=True,
                            )
                            session.commit()
                            st.success(f"Product '{product_name}' [{item_code}] created successfully!")
                            st.rerun()
                        except RepositoryError as exc:
                            st.error(f"Error: {exc.message}")

        # ---------------- TAB 3: Product Variants ----------------
        with tab_variants:
            st.subheader("Manage Product Variants & Sizes")
            all_prods = prod_repo.list(active_only=True)
            if not all_prods:
                st.warning("Create a product first before adding size variants.")
            else:
                p_select_map = {f"{p.product_name} ({p.item_code})": p.id for p in all_prods}
                chosen_p_name = st.selectbox("Select Parent Product", list(p_select_map.keys()), key="var_p_select")
                chosen_p_id = p_select_map[chosen_p_name]

                # Show existing variants
                existing_vars = var_repo.list(product_id=chosen_p_id)
                if existing_vars:
                    st.markdown("**Existing Variants:**")
                    ev_data = [
                        {"Size": v.size, "SKU": v.SKU, "Color": v.color or "N/A", "Active": v.active}
                        for v in existing_vars
                    ]
                    st.dataframe(pd.DataFrame(ev_data), use_container_width=True, hide_index=True)

                st.divider()
                st.markdown("**Add New Variant:**")
                with st.form("add_variant_form"):
                    v_size_type = st.radio("Size Selection", ["Standard Preset", "Custom"], horizontal=True)
                    if v_size_type == "Standard Preset":
                        v_size = st.selectbox("Size *", ["S", "M", "L", "XL", "XXL", "Standard"])
                    else:
                        v_size = st.text_input("Custom Size * (e.g. 32W/34L, 500ml)")

                    v_color = st.text_input("Color (optional)")
                    v_sku = st.text_input("SKU * (e.g., SS-002-M, PKG-100-STD)", help="Must be unique across all variants")
                    v_submit = st.form_submit_button("Add Variant", type="primary")

                    if v_submit:
                        if not v_sku.strip() or not v_size.strip():
                            st.error("SKU and Size are required.")
                        else:
                            try:
                                var_repo.create(
                                    product_id=chosen_p_id,
                                    size=v_size,
                                    SKU=v_sku,
                                    color=v_color,
                                    active=True,
                                )
                                session.commit()
                                st.success(f"Variant '{v_sku}' ({v_size}) added successfully!")
                                st.rerun()
                            except RepositoryError as exc:
                                st.error(f"Error: {exc.message}")

        # ---------------- TAB 4: Archiving & Integrity ----------------
        with tab_archive:
            st.subheader("Catalog Lifecycle & Historical Integrity")
            st.markdown(
                "Archiving deactivates a product from new inspections while guaranteeing historical inspections "
                "and certification reports remain intact."
            )
            all_for_archive = prod_repo.list(active_only=False)
            if all_for_archive:
                arch_map = {f"{p.product_name} [{p.item_code}] ({'Active' if p.active else 'Archived'})": p for p in all_for_archive}
                chosen_arch_label = st.selectbox("Select Product", list(arch_map.keys()), key="arch_select")
                target_prod = arch_map[chosen_arch_label]

                if target_prod.active:
                    st.warning(f"Product '{target_prod.product_name}' is currently ACTIVE.")
                    confirm_archive = st.checkbox("I confirm I want to archive this product.", key="conf_arch")
                    if st.button("Archive Product", type="secondary", disabled=not confirm_archive):
                        prod_repo.archive(target_prod.id)
                        session.commit()
                        st.success(f"Product '{target_prod.product_name}' archived.")
                        st.rerun()
                else:
                    st.info(f"Product '{target_prod.product_name}' is currently ARCHIVED.")
                    if st.button("Reactivate Product", type="primary"):
                        prod_repo.update(target_prod.id, active=True)
                        session.commit()
                        st.success(f"Product '{target_prod.product_name}' reactivated.")
                        st.rerun()


# =====================================================================
# 3. STANDARDS LIBRARY
# =====================================================================

def render_standards() -> None:
    st.title("Standard Measurement Library")
    st.caption("Approved dimensional specifications, revisions, and tolerance limits.")

    init_db()

    tab_specs, tab_create, tab_io = st.tabs(
        ["📋 Approved Specifications", "➕ Create Specification", "📥 / 📤 JSON & CSV Exchange"]
    )

    with get_db_session() as session:
        spec_repo = SpecificationRepository(session)
        var_repo = ProductVariantRepository(session)
        cust_repo = CustomerRepository(session)

        # ---------------- TAB 1: Specifications Viewer ----------------
        with tab_specs:
            status_filter = st.selectbox("Status", ["all", "APPROVED", "DRAFT", "ARCHIVED"], key="spec_stat_filter")
            specs = spec_repo.list(status=status_filter, include_garment_charts=False)

            if not specs:
                st.info("No specifications found for the selected status.")
            else:
                for spec in specs:
                    header_label = (
                        f"{spec.standard_name} (Rev {spec.revision}) — "
                        f"{spec.product_variant.product.product_name} [{spec.product_variant.size}] "
                        f"— [{spec.status}]"
                    )
                    with st.expander(header_label, expanded=(spec.status == "APPROVED")):
                        st.markdown(
                            f"**Status:** `{spec.status}` | **Revision:** `{spec.revision}` | "
                            f"**Variant SKU:** `{spec.product_variant.SKU}` | "
                            f"**Customer:** `{spec.customer.name if spec.customer else 'Internal Standard'}`"
                        )
                        if spec.approved_by:
                            appr_date = spec.approval_date.strftime("%Y-%m-%d %H:%M") if spec.approval_date else "N/A"
                            st.markdown(f"**Approved By:** `{spec.approved_by}` on `{appr_date}`")
                        if spec.notes:
                            st.caption(f"Notes: {spec.notes}")

                        # Dimensions table
                        if spec.dimensions:
                            dim_rows = [
                                {
                                    "Dimension": d.dimension_name,
                                    f"Target ({d.target_unit})": f"{d.target_cm:.2f}",
                                    f"Lower Tol (-{d.target_unit})": f"{d.lower_tolerance_cm:.2f}",
                                    f"Upper Tol (+{d.target_unit})": f"{d.upper_tolerance_cm:.2f}",
                                    f"Min Allowed ({d.target_unit})": f"{d.lower_limit_cm:.2f}",
                                    f"Max Allowed ({d.target_unit})": f"{d.upper_limit_cm:.2f}",
                                    "Required": "YES" if d.required else "OPTIONAL",
                                    "Method": d.measurement_method,
                                }
                                for d in spec.dimensions
                            ]
                            st.dataframe(pd.DataFrame(dim_rows), use_container_width=True, hide_index=True)
                        else:
                            st.warning("No dimensions defined for this specification.")

                        # Action Buttons
                        c_act1, c_act2, c_act3 = st.columns(3)
                        if spec.status == "DRAFT":
                            with c_act1:
                                with st.form(f"approve_form_{spec.id}"):
                                    approver = st.text_input("Approver Name / Title *", value="Quality Lead")
                                    appr_btn = st.form_submit_button("Approve Specification", type="primary")
                                    if appr_btn:
                                        try:
                                            spec_repo.approve(spec.id, approved_by=approver)
                                            session.commit()
                                            st.success("Specification approved and locked against silent modification!")
                                            st.rerun()
                                        except RepositoryError as exc:
                                            st.error(exc.message)

                            with c_act2:
                                # Add dimension to draft
                                with st.container(border=True):
                                    st.markdown("**Add Dimension to Draft**")
                                    with st.form(f"add_dim_form_{spec.id}"):
                                        category = spec.product_variant.product.category
                                        d_name = st.selectbox("Dimension Name", dimensions_for_category(category))
                                        d_unit = unit_for_dimension(d_name)
                                        unit_label = "cm²" if d_unit == "cm2" else "cm"
                                        d_target = st.number_input(f"Target ({unit_label})", min_value=0.1, value=50.0, step=0.5)
                                        col_t1, col_t2 = st.columns(2)
                                        with col_t1:
                                            d_ltol = st.number_input(f"Lower Tol (-{unit_label})", min_value=0.0, value=1.0, step=0.1)
                                        with col_t2:
                                            d_utol = st.number_input(f"Upper Tol (+{unit_label})", min_value=0.0, value=1.0, step=0.1)
                                        d_req = st.checkbox("Required dimension", value=True)
                                        d_method = st.selectbox("Method", ["AUTO", "MANUAL", "GEOMETRY"])
                                        d_submit = st.form_submit_button("Save Dimension")
                                        if d_submit:
                                            try:
                                                spec_repo.add_dimension(
                                                    spec_id=spec.id,
                                                    dimension_name=d_name,
                                                    target_cm=d_target,
                                                    lower_tolerance_cm=d_ltol,
                                                    upper_tolerance_cm=d_utol,
                                                    required=d_req,
                                                    measurement_method=d_method,
                                                    unit=d_unit,
                                                )
                                                session.commit()
                                                st.success(f"Dimension '{d_name}' added to draft.")
                                                st.rerun()
                                            except RepositoryError as exc:
                                                st.error(exc.message)

                        elif spec.status == "APPROVED":
                            with c_act1:
                                st.info("🔒 Specification is APPROVED and immutable.")
                            with c_act2:
                                if st.button(f"Create New Revision from Rev {spec.revision}", key=f"rev_btn_{spec.id}"):
                                    try:
                                        new_spec = spec_repo.create_new_revision(spec.id)
                                        session.commit()
                                        st.success(f"Created new DRAFT revision '{new_spec.revision}'!")
                                        st.rerun()
                                    except RepositoryError as exc:
                                        st.error(exc.message)

                        with c_act3:
                            # Quick export
                            csv_data = export_specification_to_csv(spec)
                            st.download_button(
                                "Download Spec CSV",
                                data=csv_data,
                                file_name=f"spec_{spec.standard_name}_rev{spec.revision}.csv",
                                mime="text/csv",
                                key=f"dl_csv_{spec.id}",
                            )

        # ---------------- TAB 2: Create Specification ----------------
        with tab_create:
            st.subheader("Define New Measurement Specification")
            variants = var_repo.list(active_only=True)
            if not variants:
                st.warning("Create product variants first before creating specifications.")
            else:
                var_map = {
                    f"{v.product.product_name} — Size {v.size} (SKU: {v.SKU})": v.id
                    for v in variants
                }
                chosen_var_label = st.selectbox("Select Product Variant *", list(var_map.keys()))
                chosen_var_id = var_map[chosen_var_label]
                chosen_variant = next(v for v in variants if v.id == chosen_var_id)
                dim_choices = dimensions_for_category(chosen_variant.product.category)
                customers = cust_repo.list()
                cust_map = {"Internal / No Customer": None}
                for c in customers:
                    cust_map[c.name] = c.id

                with st.form("new_spec_form"):
                    chosen_cust_label = st.selectbox("Customer (optional)", list(cust_map.keys()))
                    chosen_cust_id = cust_map[chosen_cust_label]

                    s_name = st.text_input("Standard Name * (e.g., Sportswear Standard v2)")
                    s_rev = st.text_input("Initial Revision *", value="01")
                    s_notes = st.text_area("Engineering / Quality Notes")

                    st.markdown("##### Initial Dimensions")
                    d1_col, d2_col = st.columns(2)
                    with d1_col:
                        d1_name = st.selectbox("Dimension 1", dim_choices, index=0)
                        d1_unit = unit_for_dimension(d1_name)
                        d1_unit_label = "cm²" if d1_unit == "cm2" else "cm"
                        d1_target = st.number_input(f"Target 1 ({d1_unit_label})", min_value=0.1, value=52.0)
                        d1_tol = st.number_input(f"Tolerance 1 (±{d1_unit_label})", min_value=0.0, value=1.0)
                    with d2_col:
                        d2_name = st.selectbox("Dimension 2", dim_choices, index=min(1, len(dim_choices)-1))
                        d2_unit = unit_for_dimension(d2_name)
                        d2_unit_label = "cm²" if d2_unit == "cm2" else "cm"
                        d2_target = st.number_input(f"Target 2 ({d2_unit_label})", min_value=0.1, value=70.0)
                        d2_tol = st.number_input(f"Tolerance 2 (±{d2_unit_label})", min_value=0.0, value=1.0)

                    spec_submit = st.form_submit_button("Create Specification (Draft)", type="primary")

                    if spec_submit:
                        if not s_name.strip() or not s_rev.strip():
                            st.error("Standard Name and Revision are required.")
                        else:
                            try:
                                new_s = spec_repo.create(
                                    product_variant_id=chosen_var_id,
                                    standard_name=s_name,
                                    revision=s_rev,
                                    customer_id=chosen_cust_id,
                                    notes=s_notes,
                                    status="DRAFT",
                                )
                                spec_repo.add_dimension(new_s.id, d1_name, d1_target, d1_tol, d1_tol, required=True, unit=d1_unit)
                                spec_repo.add_dimension(new_s.id, d2_name, d2_target, d2_tol, d2_tol, required=True, unit=d2_unit)
                                session.commit()
                                st.success(f"Specification '{s_name}' (Rev {s_rev}) created as DRAFT.")
                                st.rerun()
                            except RepositoryError as exc:
                                st.error(exc.message)

        # ---------------- TAB 3: JSON & CSV Exchange ----------------
        with tab_io:
            st.subheader("Import / Export Specifications")
            col_exp, col_imp = st.columns(2)

            with col_exp:
                st.markdown("#### Export Specification")
                all_specs = spec_repo.list(include_garment_charts=False)
                if all_specs:
                    exp_spec_map = {f"{s.standard_name} Rev {s.revision} ({s.product_variant.SKU})": s.id for s in all_specs}
                    to_exp_label = st.selectbox("Choose Specification", list(exp_spec_map.keys()), key="io_exp_select")
                    to_exp_id = exp_spec_map[to_exp_label]

                    spec_dict = spec_repo.export_dict(to_exp_id)
                    json_str = json.dumps(spec_dict, indent=2)

                    st.download_button(
                        "Download as CSV",
                        data=export_specification_to_csv(spec_repo.get(to_exp_id)),
                        file_name=f"spec_{spec_dict['sku']}_rev{spec_dict['revision']}.csv",
                        mime="text/csv",
                    )
                    st.download_button(
                        "Download as JSON",
                        data=json_str,
                        file_name=f"spec_{spec_dict['sku']}_rev{spec_dict['revision']}.json",
                        mime="application/json",
                    )
                else:
                    st.info("No specifications available to export.")

            with col_imp:
                st.markdown("#### Import Specification (JSON / CSV)")
                imp_format = st.radio("File Format", ["JSON", "CSV"], horizontal=True, key="imp_fmt_radio")
                if imp_format == "JSON":
                    uploaded_json = st.file_uploader("Upload Specification JSON", type=["json"], key="spec_json_upload")
                    if uploaded_json is not None and st.button("Validate & Import JSON", type="primary"):
                        try:
                            payload = json.loads(uploaded_json.getvalue().decode("utf-8"))
                            imported_spec = spec_repo.import_dict(payload)
                            session.commit()
                            st.success(
                                f"Successfully imported '{imported_spec.standard_name}' "
                                f"(Rev {imported_spec.revision}) for SKU '{imported_spec.product_variant.SKU}'!"
                            )
                            st.rerun()
                        except (json.JSONDecodeError, RepositoryError, ValueError) as exc:
                            st.error(f"Import Failed: {exc}")
                else:
                    uploaded_csv = st.file_uploader("Upload Specification CSV", type=["csv"], key="spec_csv_upload")
                    if uploaded_csv is not None and st.button("Validate & Import CSV", type="primary"):
                        try:
                            csv_text = uploaded_csv.getvalue().decode("utf-8")
                            imported_spec = import_specification_from_csv(session, csv_text)
                            session.commit()
                            st.success(
                                f"Successfully imported '{imported_spec.standard_name}' "
                                f"(Rev {imported_spec.revision}) for SKU '{imported_spec.product_variant.SKU}'!"
                            )
                            st.rerun()
                        except (RepositoryError, ValueError) as exc:
                            st.error(f"Import Failed: {exc}")


# =====================================================================
# 4. INSPECTION HISTORY
# =====================================================================

def render_history() -> None:
    st.title("Inspection History & Records")
    st.caption("Searchable inspection archive with standard vs. actual comparisons, image evidence, and PDF reports.")

    init_db()

    with get_db_session() as session:
        insp_repo = InspectionRepository(session)
        prod_repo = ProductRepository(session)
        var_repo = ProductVariantRepository(session)
        cust_repo = CustomerRepository(session)

        # Filters
        with st.expander("🔍 Filter & Search Inspections", expanded=True):
            f_col1, f_col2, f_col3 = st.columns(3)
            with f_col1:
                status_filter = st.selectbox("Overall Status", ["ALL", "PASS", "FAIL", "INCOMPLETE"])
            with f_col2:
                search_q = st.text_input("Search (Insp #, Batch, SKU, Order)")
            with f_col3:
                op_filter = st.text_input("Operator Name")
            f_col4, f_col5, f_col6 = st.columns(3)
            with f_col4:
                batch_filter = st.text_input("Batch Number")
            with f_col5:
                product_options = {"All products": None}
                product_options.update({f"{p.product_name} ({p.item_code})": p.id for p in prod_repo.list()})
                product_label = st.selectbox("Product", list(product_options), key="history_product")
                product_filter = product_options[product_label]
            with f_col6:
                variants = var_repo.list(product_id=product_filter) if product_filter else var_repo.list()
                size_options = {"All sizes": None}
                size_options.update({f"{v.size} · {v.SKU}": v.id for v in variants})
                size_label = st.selectbox("Size / SKU", list(size_options), key="history_variant")
                variant_filter = size_options[size_label]
            date_col1, date_col2, customer_col = st.columns(3)
            with date_col1:
                use_start_day = st.checkbox("Filter from date", key="history_use_start")
                start_day = st.date_input("From date", key="history_start_date") if use_start_day else None
            with date_col2:
                use_end_day = st.checkbox("Filter to date", key="history_use_end")
                end_day = st.date_input("To date", key="history_end_date") if use_end_day else None
            with customer_col:
                customer_options = {"All customers": None}
                customer_options.update({c.name: c.id for c in cust_repo.list()})
                customer_label = st.selectbox("Customer", list(customer_options), key="history_customer")
                customer_filter = customer_options[customer_label]

        # Query records
        limit = 20
        page_num = st.session_state.get("history_page", 1)
        offset = (page_num - 1) * limit

        inspections, total_count = insp_repo.list(
            product_id=product_filter,
            variant_id=variant_filter,
            customer_id=customer_filter,
            status=status_filter,
            operator=op_filter,
            batch=batch_filter,
            start_date=datetime.combine(start_day, datetime.min.time(), tzinfo=timezone.utc) if start_day else None,
            end_date=datetime.combine(end_day, datetime.max.time(), tzinfo=timezone.utc) if end_day else None,
            search=search_q,
            limit=limit,
            offset=offset,
        )

        if total_count == 0:
            st.info("No inspection records found matching the filter criteria.")
            return

        # Export All Filtered to CSV Button
        all_filtered, _ = insp_repo.list(
            product_id=product_filter,
            variant_id=variant_filter,
            customer_id=customer_filter,
            status=status_filter,
            operator=op_filter,
            batch=batch_filter,
            start_date=datetime.combine(start_day, datetime.min.time(), tzinfo=timezone.utc) if start_day else None,
            end_date=datetime.combine(end_day, datetime.max.time(), tzinfo=timezone.utc) if end_day else None,
            search=search_q,
            limit=1000,
            offset=0,
        )
        csv_export_data = export_inspections_to_csv(all_filtered)

        top_col1, top_col2 = st.columns([3, 1])
        top_col1.markdown(f"**Showing {len(inspections)} of {total_count} records** (Page {page_num})")
        top_col2.download_button(
            "📥 Export Records to CSV",
            data=csv_export_data,
            file_name=f"inspections_export_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
            mime="text/csv",
        )
        page_col1, page_col2, page_col3 = st.columns([1, 2, 1])
        if page_col1.button("← Previous", disabled=page_num <= 1):
            st.session_state.history_page = page_num - 1
            st.rerun()
        page_col2.caption(f"Page {page_num} of {max(1, (total_count + limit - 1) // limit)}")
        if page_col3.button("Next →", disabled=offset + len(inspections) >= total_count):
            st.session_state.history_page = page_num + 1
            st.rerun()

        # Table Listing
        table_rows = []
        for insp in inspections:
            garment = insp.garment_evidence
            table_rows.append(
                {
                    "ID": insp.id,
                    "Inspection #": insp.inspection_number,
                    "Date / Time (UTC)": insp.inspection_datetime.strftime("%Y-%m-%d %H:%M"),
                    "Product": insp.product_variant.product.product_name,
                    "Size": garment.declared_size if garment else insp.product_variant.size,
                    "Garment": garment.category if garment else "",
                    "Suggested size": garment.suggested_size if garment else "",
                    "SKU": insp.product_variant.SKU,
                    "Result": insp.overall_status,
                    "Score (%)": f"{insp.compliance_score:.1f}%" if insp.compliance_score is not None else "N/A",
                    "Operator": insp.operator_name,
                    "Batch": insp.batch_number or "N/A",
                }
            )

        st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)

        # Inspection Details Viewer
        st.divider()
        st.subheader("Inspection Detail Inspector")
        insp_options = {f"{r['Inspection #']} — {r['Product']} ({r['Size']}) [{r['Result']}]": r["ID"] for r in table_rows}
        selected_insp_label = st.selectbox("Select Inspection to View", list(insp_options.keys()))
        selected_insp_id = insp_options[selected_insp_label]

        insp_record = insp_repo.get(selected_insp_id)
        if insp_record:
            # Metadata Summary Card
            stat = insp_record.overall_status
            stat_color = "#166534" if stat == "PASS" else ("#b91c1c" if stat == "FAIL" else "#92400e")
            st.markdown(
                f"### Inspection `{insp_record.inspection_number}` — "
                f"<span style='color:{stat_color}; font-weight:bold;'>{stat}</span>",
                unsafe_allow_html=True,
            )

            m_c1, m_c2, m_c3, m_c4 = st.columns(4)
            m_c1.metric("Compliance Score", f"{insp_record.compliance_score:.1f}%" if insp_record.compliance_score is not None else "N/A")
            m_c2.metric("Date", insp_record.inspection_datetime.strftime("%Y-%m-%d %H:%M"))
            m_c3.metric("Operator", insp_record.operator_name)
            m_c4.metric("Batch", insp_record.batch_number or "N/A")
            garment = insp_record.garment_evidence
            if garment:
                snapshot = garment.snapshot
                chart = snapshot["chart"]
                st.write(f"{garment.category} · Declared {garment.declared_size} · "
                         f"Suggested {garment.suggested_size or '—'} · {garment.match_status}")
                st.caption(f"Chart #{garment.chart_id} · {chart['code']} v{chart['version']} · "
                           f"{chart['protocol_version']} · {snapshot['calibration_verification']}")
                for reason in snapshot["decision_reasons"]:
                    st.write(reason)
                with st.expander("Garment protocol, landmarks and corrections"):
                    st.json(snapshot, expanded=1)

            # Standard vs Actual Measurement Table
            st.markdown("#### Standard vs. Actual Dimensions")
            meas_rows = []
            for m in insp_record.measurements:
                meas_rows.append(
                    {
                        "Dimension": m.dimension_name,
                        f"Target ({m.unit})": f"{m.expected_cm:.2f}",
                        "Allowed Range": f"{m.lower_limit_cm:.2f} to {m.upper_limit_cm:.2f} {m.unit}",
                        f"Actual ({m.unit})": f"{m.actual_cm:.2f}" if m.actual_cm is not None else "N/A",
                        f"Signed Deviation ({m.unit})": f"{m.signed_deviation_cm:+.2f}" if m.signed_deviation_cm is not None else "N/A",
                        "Status": m.status,
                        "Source": m.measurement_source,
                    }
                )
            st.dataframe(pd.DataFrame(meas_rows), use_container_width=True, hide_index=True)

            # Images: Original and Annotated
            st.markdown("#### Inspection Image Evidence")
            img_c1, img_c2 = st.columns(2)

            with img_c1:
                st.caption("Annotated Inspection Overlay")
                if insp_record.annotated_image_path:
                    ann_p = PROJECT_ROOT / insp_record.annotated_image_path
                    if ann_p.exists():
                        st.image(str(ann_p), use_container_width=True)
                    else:
                        st.warning("Annotated image file not found on disk.")
                else:
                    st.info("No annotated image was captured.")

            with img_c2:
                st.caption("Original Captured Frame")
                if insp_record.original_image_path:
                    orig_p = PROJECT_ROOT / insp_record.original_image_path
                    if orig_p.exists():
                        st.image(str(orig_p), use_container_width=True)
                    else:
                        st.warning("Original image file not found on disk.")
                else:
                    st.info("No original image was stored.")

            # PDF Download
            st.markdown("#### Inspection Certificate")
            try:
                pdf_path = generate_inspection_pdf(insp_record)
                if pdf_path.exists():
                    st.download_button(
                        f"📄 Download Formal PDF Report ({insp_record.inspection_number}.pdf)",
                        data=pdf_path.read_bytes(),
                        file_name=f"{insp_record.inspection_number}.pdf",
                        mime="application/pdf",
                        type="primary",
                    )
            except Exception as exc:
                st.error(f"Error generating PDF: {exc}")


# =====================================================================
# 5. ANALYTICS
# =====================================================================

def render_analytics() -> None:
    st.title("Production Quality Analytics")
    st.caption("Descriptive QC metrics from stored inspection records; these statistics do not establish cause or process capability.")

    init_db()

    with get_db_session() as session:
        insp_repo = InspectionRepository(session)
        start_day = st.date_input("Trend start date", value=datetime.now(timezone.utc).date().replace(day=1), key="analytics_start")
        end_day = st.date_input("Trend end date", value=datetime.now(timezone.utc).date(), key="analytics_end")
        start_dt = datetime.combine(start_day, datetime.min.time(), tzinfo=timezone.utc)
        end_dt = datetime.combine(end_day, datetime.max.time(), tzinfo=timezone.utc)
        detailed = insp_repo.get_production_analytics(start_dt, end_dt)

        if detailed["total"] == 0:
            st.info("No inspection records fall within this date range.")
            return

        # Top level metrics
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Evaluated Inspections", detailed["total"])
        m2.metric("PASS Rate", f"{(detailed['pass'] / detailed['total'] * 100) if detailed['total'] else 0:.1f}%")
        m3.metric("Rejection Rate", f"{detailed['rejection_rate']:.1f}%")
        m4.metric("Incomplete Rate", f"{(detailed['incomplete'] / detailed['total'] * 100) if detailed['total'] else 0:.1f}%")
        st.metric("Average absolute dimensional deviation", f"{detailed['average_absolute_deviation']:.2f} cm" if detailed["average_absolute_deviation"] is not None else "No measured deviations")

        failed_dimensions = detailed["failed_dimensions"]
        if failed_dimensions:
            most_common = failed_dimensions[0]
            st.metric("Most common failed dimension", f"{most_common['dimension']} ({most_common['count']})")
            st.plotly_chart(px.bar(pd.DataFrame(failed_dimensions), x="dimension", y="count", title="Failed dimensions in selected date range"), use_container_width=True)
        daily_rows = [{"Date": day, **counts} for day, counts in detailed["by_day"].items()]
        if daily_rows:
            daily_df = pd.DataFrame(daily_rows).melt(id_vars="Date", var_name="Status", value_name="Inspections")
            st.plotly_chart(px.line(daily_df, x="Date", y="Inspections", color="Status", markers=True, title="Inspection trend by day"), use_container_width=True)

        st.subheader("Production breakdowns")
        for title, key in [("By size", "by_size"), ("By product", "by_product"), ("By customer standard", "by_customer"),
                           ("By batch", "by_batch"), ("By production line", "by_production_line"),
                           ("By operator", "by_operator"), ("By specification revision", "by_spec_revision")]:
            st.markdown(f"**{title}**")
            values = detailed[key]
            if values:
                st.dataframe(pd.DataFrame([{"Group": group, **stats} for group, stats in values.items()]), use_container_width=True, hide_index=True)
            else:
                st.caption("No records for this selection.")
        st.caption("Supplier metrics are unavailable because supplier metadata is not modeled. Groupings describe observed records and do not establish cause or responsibility.")
        filtered_records, _ = insp_repo.list(start_date=start_dt, end_date=end_dt, limit=100000)
        if filtered_records:
            csv_data = export_inspections_to_csv(filtered_records)
            st.download_button("Export selected-date inspections CSV", csv_data, "inspections.csv", "text/csv", key="analytics_csv")

        from ui.garment import render_garment_analytics
        render_garment_analytics(session, start_dt, end_dt)

        st.divider()

        st.info(f"Measurement compliance metric definition: {COMPLIANCE_SCORE_DEFINITION}")


def render_accuracy_validation() -> None:
    st.title("Physical Accuracy Validation")
    st.caption("Record operator-supplied ruler/tape ground truth beside an inspection prediction. Synthetic samples are never treated as physical validation.")
    with get_db_session() as session:
        with st.form("accuracy_sample_form"):
            c1, c2, c3 = st.columns(3)
            category = c1.selectbox("Object category", ["sportswear", "fabric", "package", "flat component", "agricultural sample", "circular object", "other"])
            dimension = c2.text_input("Dimension name", value="overall_width")
            actual = c3.number_input("Ruler / tape measurement (cm)", min_value=0.001, value=10.0, step=0.1)
            predicted = c1.number_input("Inspector predicted measurement (cm)", min_value=0.0, value=10.0, step=0.1)
            lighting = c2.text_input("Lighting condition")
            camera = c3.text_input("Camera source / ID")
            calibration = c1.text_input("Calibration method")
            profiles = (session.query(StationCalibrationProfile)
                        .filter_by(active=True, validation_status="VALID")
                        .order_by(StationCalibrationProfile.id.desc()).all())
            profile_options = {"No saved station profile": None}
            profile_options.update({f"{p.station.station_code} · v{p.version}": p.id for p in profiles})
            profile_label = c2.selectbox("Station calibration profile", list(profile_options))
            measurement_source = c3.selectbox("Measurement source", ["AUTO", "MANUAL"])
            trial_group = c1.text_input("Repeated-capture group ID", help="Use one ID for repeated captures of the same object and dimension.")
            distance = c2.number_input("Camera distance (cm, optional)", min_value=0.0, value=0.0)
            angle = c3.number_input("Camera angle (degrees, optional)", value=0.0)
            resolution = c1.text_input("Resolution (e.g. 1920x1080)")
            method = c2.selectbox("Landmark method", ["AUTO", "MANUAL", "GEOMETRY", "OTHER"])
            submitted = st.form_submit_button("Save physical trial")
        if submitted:
            AccuracyRepository(session).create_sample(object_category=category, dimension_name=dimension.strip(),
                actual_cm=actual, predicted_cm=predicted, lighting_condition=lighting or None,
                camera_source=camera or None, calibration_method=calibration or None,
                camera_distance_cm=distance or None, camera_angle_deg=angle,
                resolution=resolution or None, landmark_method=method,
                measurement_source=measurement_source,
                station_calibration_profile_id=profile_options[profile_label],
                trial_group=trial_group.strip() or None)
            session.commit()
            st.success("Physical trial saved.")
        samples = AccuracyRepository(session).list()
        summary = AccuracyRepository(session).summary()
        st.metric("Actual physical samples", summary["sample_count"])
        st.caption("Collect at least 5 real objects at 3 repeated captures each. Do not use synthetic images as physical ground truth.")
        if samples:
            df = pd.DataFrame([{"Date": row.created_at, "Category": row.object_category, "Dimension": row.dimension_name,
                "Actual cm": row.actual_cm, "Predicted cm": row.predicted_cm, "Signed error cm": row.signed_error_cm,
                "Absolute error cm": row.absolute_error_cm,
                "Percentage error": row.percentage_error, "Lighting": row.lighting_condition,
                "Camera": row.camera_source, "Calibration": row.calibration_method,
                "Distance cm": row.camera_distance_cm, "Angle deg": row.camera_angle_deg,
                "Resolution": row.resolution, "Landmark method": row.landmark_method,
                "Measurement source": row.measurement_source, "Station profile ID": row.station_calibration_profile_id,
                "Repeated-capture group": row.trial_group} for row in samples])
            st.dataframe(df, use_container_width=True, hide_index=True)
            st.metric("MAE (cm)", f"{summary['mae_cm']:.3f}")
            st.metric("Mean percentage error", f"{summary['mean_percentage_error']:.2f}%")
            st.metric("Mean repeated-capture range", f"{summary['mean_repeat_range_cm']:.3f} cm" if summary["mean_repeat_range_cm"] is not None else "No repeated groups")
            st.download_button("Download accuracy trials CSV", df.to_csv(index=False), "accuracy_trials.csv", "text/csv")
            st.plotly_chart(px.scatter(df, x="Actual cm", y="Absolute error cm", color="Category", hover_data=["Dimension", "Camera", "Calibration"]), use_container_width=True)
        else:
            st.info("No physical ruler/tape trials have been recorded yet.")


def render_volume_estimator() -> None:
    st.title("Cuboid volume calculator")
    st.caption("Formula-only result from three independently entered dimensions. Height is never inferred from an RGB image, and this tool does not create a vision inspection record.")
    st.warning("NOT A VISION MEASUREMENT · Confirm each dimension with a calibrated camera measurement or an external instrument.")
    with st.form("cuboid_volume_form"):
        columns = st.columns(3)
        names = ("Length", "Width", "Height")
        values = [columns[i].number_input(f"{name} (cm)", min_value=0.0, value=0.0, step=0.1, key=f"volume_{name.lower()}") for i, name in enumerate(names)]
        sources = [columns[i].selectbox(f"{name} source", ["Manual / external instrument", "Calibrated 2D vision", "Other independently measured source"], key=f"volume_source_{name.lower()}") for i, name in enumerate(names)]
        submitted = st.form_submit_button("Calculate formula volume")
    if submitted:
        try:
            volume = cuboid_volume_cm3(*values)
            st.metric("Cuboid volume (formula result)", f"{volume:,.2f} cm³")
            st.dataframe(pd.DataFrame([{"Dimension": name, "Value (cm)": value, "Source": source} for name, value, source in zip(names, values, sources)]), hide_index=True, use_container_width=True)
            st.caption("Assumes a rectangular cuboid. The result is only as reliable as the three input dimensions; it is not stored as an inspection or reported as camera-derived 3D data.")
        except ValueError as exc:
            st.error(str(exc))


def render_reference_shape() -> None:
    st.title("Reference shape comparison")
    st.caption("Store a variant's standard image. Comparison requires valid accepted segmentation of both images; shape metrics are visual indicators, not a physical size decision.")
    with get_db_session() as session:
        variants = ProductVariantRepository(session).list(active_only=True)
        if not variants:
            st.info("Add a product variant first.")
            return
        choices = {f"{v.product.product_name} · {v.size} · {v.SKU}": v for v in variants}
        label = st.selectbox("Product variant", list(choices), key="shape_variant")
        variant = choices[label]
        upload = st.file_uploader("Reference PNG/JPEG", type=["png", "jpg", "jpeg"], key="shape_reference_upload")
        if upload is not None and st.button("Save reference image", key="save_shape_reference"):
            try:
                image = load_image_bytes(upload.getvalue(), upload.name, max_bytes=25 * 1024 * 1024, min_edge=32, max_edge=8000)
                folder = PROJECT_ROOT / "data" / "references"
                folder.mkdir(parents=True, exist_ok=True)
                filename = f"variant_{variant.id}_reference.png"
                write_png(image, folder / filename)
                variant.reference_image_path = f"data/references/{filename}"
                session.commit()
                st.success("Reference image saved for this variant.")
            except Exception as exc:
                session.rollback()
                st.error(f"Reference image could not be saved: {exc}")
        actual_upload = st.file_uploader("Actual garment PNG/JPEG", type=["png", "jpg", "jpeg"], key="shape_actual_upload")
        if variant.reference_image_path:
            ref_path = PROJECT_ROOT / variant.reference_image_path
            if ref_path.is_file():
                reference = cv2.imread(str(ref_path))
                st.image(reference, channels="BGR", caption="Stored reference shape")
                if actual_upload is not None and st.button("Compare registered silhouettes", key="compare_shapes"):
                    try:
                        actual = load_image_bytes(actual_upload.getvalue(), actual_upload.name, max_bytes=25 * 1024 * 1024)
                        from core.reference_comparison import compare_reference_shapes
                        result = compare_reference_shapes(reference, actual)
                        st.image(result.overlay_bgr, channels="BGR", caption="Overlay: green reference, red actual, yellow overlap")
                        st.image(result.difference_bgr, channels="BGR", caption="Difference: orange reference-only, red actual-only")
                        st.write({"IoU": round(result.iou, 4), "Mean contour distance (px)": round(result.mean_contour_distance_px, 2),
                                  "Length ratio": round(result.length_ratio, 3), "Width ratio": round(result.width_ratio, 3),
                                  "Length alert": result.length_warning, "Width alert": result.width_warning,
                                  "Alignment alert": result.alignment_warning})
                        st.caption(result.note)
                    except Exception as exc:
                        st.warning(f"Shape comparison is unavailable for these images: {exc}")
            else:
                st.warning("Stored reference image file is missing.")
        else:
            st.info("No reference image is stored for this variant yet.")


def render_frigate_setup() -> None:
    from ui.studio import store_captured_frame

    st.title("Frigate Camera Integration")
    settings = FrigateSettings.from_env()
    if settings is None:
        st.info("Not connected. Set FRIGATE_URL and optional credentials in .env, restart the app, then test the connection. Existing upload and direct-camera paths remain available.")
        return
    try:
        client = FrigateClient(settings)
    except FrigateError as exc:
        st.warning(f"Not connected: {exc}")
        return
    if st.button("Test Frigate connection", key="frigate_test"):
        try:
            st.session_state.frigate_connected = client.test_connection()
            st.success("Frigate API responded.")
        except FrigateError as exc:
            st.session_state.frigate_connected = False
            st.warning(f"Not connected: {exc}")
    if st.session_state.get("frigate_connected"):
        try:
            camera_ids = client.list_cameras()
            if not camera_ids:
                st.info("Connected; Frigate reports no configured cameras.")
                return
            camera_id = st.selectbox("Frigate camera", camera_ids, key="frigate_camera")
            c1, c2 = st.columns(2)
            if c1.button("Fetch still frame", key="frigate_snapshot"):
                frame = client.still_frame(camera_id)
                settings = st.session_state.settings
                image = validate_image(frame.image_bgr, min_edge=settings.min_edge, max_edge=settings.max_edge)
                store_captured_frame(image, f"frigate:{camera_id}", camera_id, frame.source_type, captured_at=frame.captured_at)
                st.success("Still frame loaded into the shared measurement pipeline. Frigate detection metadata is not used as physical size.")
                st.image(frame.image_bgr, channels="BGR", caption=f"Frigate snapshot · {camera_id}")
            if c2.button("Read go2rtc restream frame", key="frigate_restream"):
                frame = client.read_restream_frame(camera_id)
                settings = st.session_state.settings
                image = validate_image(frame.image_bgr, min_edge=settings.min_edge, max_edge=settings.max_edge)
                store_captured_frame(image, f"frigate:{camera_id}", camera_id, frame.source_type, captured_at=frame.captured_at)
                st.success("Restream frame loaded into the shared measurement pipeline.")
                st.image(frame.image_bgr, channels="BGR", caption=f"go2rtc restream · {camera_id}")
        except FrigateError as exc:
            st.warning(f"Frigate camera unavailable: {exc}")


# =====================================================================
# 6. SETTINGS
# =====================================================================

def render_settings() -> None:
    st.title("System Settings & Database Management")
    settings = st.session_state.settings

    st.subheader("Computer Vision & Camera Defaults")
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
        saved = st.form_submit_button("Save Vision Settings", type="primary")
        if saved:
            settings.max_upload_mb = max_upload
            settings.min_edge = int(min_edge)
            settings.max_edge = int(max_edge)
            settings.camera_index = int(camera_index)
            settings.camera_name = camera_name
            settings.blur_kernel = int(blur)
            settings.threshold_mode = mode
            save_settings(settings)
            st.success("Vision settings saved to config/user_settings.json.")

    st.divider()
    st.subheader("Database Operations & Demo Seeding")
    db_url = get_database_url()
    st.markdown(f"**Database Engine:** `SQLite (PRAGMA foreign_keys = ON)`  \n**URL:** `{db_url}`")

    c_seed1, c_seed2 = st.columns(2)
    with c_seed1:
        if st.button("🌱 Seed / Reset Sample Catalog & Standards", help="Seeds Sportswear Shirt and PDF concept standards"):
            init_db()
            with get_db_session() as session:
                stats = seed_database(session, include_demo_inspections=True)
                session.commit()
            st.success(f"Sample data loaded: {stats}")
            st.rerun()

    with c_seed2:
        confirm_reset = st.checkbox("I confirm clearing all local records", key="conf_db_reset")
        if st.button("⚠️ Reset Database (Delete & Re-initialize)", disabled=not confirm_reset):
            db_file = PROJECT_ROOT / "data" / "inspection_desk.db"
            if db_file.exists():
                db_file.unlink()
            init_db()
            with get_db_session() as session:
                seed_database(session)
                seed_sample_inspections_if_empty(session)
            st.success("Database cleanly re-initialized.")
            st.rerun()

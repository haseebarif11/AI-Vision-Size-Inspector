"""Garment inspection and chart approval inside the existing measurement studio."""

from __future__ import annotations

from dataclasses import asdict
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import os
import csv
from io import StringIO
from uuid import uuid4

import streamlit as st
import cv2
from reportlab.platypus.doctemplate import LayoutError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from core.errors import VisionError
from config.settings import PROJECT_ROOT
from core.calibration import aruco_available
from core.calibration_provenance import frame_identity
from core.calibration_target import TARGET_SOURCE, detect_printed_target, printable_target_pdf
from core.image_processing import load_image_bytes
from core.garment_charts import (EXAMPLE_LABEL, approve_chart, catalog_variants, create_operator_standard,
                                 eligible_entries, load_chart, validate_chart)
from core.garment_inspection import (ModelReviewEvidence, Review, check_scale, evaluate_garment, garment_overlay,
                                     proposal_review_issue, save_demo_garment, save_garment,
                                     simulated_garment_scale)
from core.demo_garment_measurement import inspect_tshirt, inspect_trouser, simulated_qc, demo_fields
from core.calibration import rectify
from core.garment_models import configured_models
from core.garment_protocol import PROTOCOLS
from core.garment_vision import (Outline, Proposal, assemble_model_proposals, automatic_measurement_eligibility,
                                 detect_outline, propose_landmarks)
from core.reporting import generate_inspection_pdf, generate_session_pdf
from core.measurement_models import SegmentationParams
from database.engine import get_db_session
from database.models import GarmentChart, GarmentInspectionEvidence, Inspection, InspectionMeasurement, InspectionSession
from database.repositories import RepositoryError
from ui.components import collect_points, show_bgr

OFFSET_REFERENCES = {
    "chest_width": "the lower of the two armholes",
    "body_waist_width": "the bottom body hem",
    "hip_width": "the top edge of the waistband",
    "upper_thigh_width": "the visible crotch junction",
    "knee_width": "the visible crotch junction",
}


def _automatic_upload_changed():
    st.session_state.automatic_upload_nonce = uuid4().hex
    st.session_state.pop("garment_auto_result", None)


def _real_upload_changed():
    """Prevent calibration/inspection evidence leaking to a different uploaded image."""
    st.session_state.pop("real_auto_result", None)
    st.session_state.pop("real_saved_id", None)
    st.session_state.pop("real_reference_verified", None)


def render_automatic_garment_page():
    """Standalone primary workflow: standard, one upload, automatic result."""
    if st.session_state.pop("garment_reset_pending", False):
        from core.inspection_sessions import reset_garment_transients
        reset_garment_transients(st.session_state)
    st.title("Automatic Garment Inspection")
    st.caption("Choose a standard, upload one flat garment image, then inspect it automatically.")
    state = st.session_state
    state.garment_measurement_mode_value = st.radio(
        "Inspection mode", ["REAL MEASUREMENT", "AI Image Demo — Automatic Measurement"],
        horizontal=True, key="automatic_garment_mode")
    if state.pop("garment_clear_upload", False):
        state.pop("automatic_garment_upload", None)
        state.pop("automatic_upload_nonce", None)

    active_id = state.get("garment_session_id")
    active = get_session_record(active_id)
    if active is None or active.status != "ACTIVE":
        state.pop("garment_session_id", None)
        with get_db_session() as session:
            active_sessions = list(session.scalars(select(InspectionSession).where(
                InspectionSession.status == "ACTIVE").order_by(InspectionSession.updated_at.desc())))
            if active_sessions:
                choices = {item.id: item for item in active_sessions}
                resume_id = st.selectbox("Resume inspection session", list(choices),
                    format_func=lambda key: f"{choices[key].session_key} · {choices[key].name or 'Unnamed'}",
                    key="automatic_resume_session")
                if st.button("Resume Session", key="automatic_resume_session_button"):
                    state.garment_session_id = resume_id
                    state.garment_active_chart_id = choices[resume_id].active_chart_id
                    state.demo_clear_upload = True
                    state.real_clear_upload = True
                    state.pop("real_auto_result", None)
                    state.pop("real_saved_id", None)
                    st.rerun()
            charts = list(session.scalars(select(GarmentChart).order_by(
                GarmentChart.effective_date.desc(), GarmentChart.id.desc())))
            charts = [chart for chart in charts if eligible_entries(chart)]
            if charts:
                mapping = {chart.id: chart for chart in charts}
                chosen = st.selectbox("Active standard", list(mapping),
                                      format_func=lambda key: _chart_label(mapping[key]),
                                      key="automatic_standard_choice")
                if st.button("Use Standard", type="primary", key="automatic_use_standard"):
                    from core.inspection_sessions import start_session
                    record = start_session(session, mapping[chosen], name="Automatic inspection")
                    state.garment_session_id = record.id
                    state.garment_active_chart_id = record.active_chart_id
                    st.rerun()
            else:
                st.info("Create a test standard or approve a production standard to begin.")
        with st.expander("Create or manage standards", expanded=not bool(charts)):
            _render_quick_test_standard()
            render_garment_charts()
        if not charts:
            return
        return

    with get_db_session() as session:
        chart = session.get(GarmentChart, active.active_chart_id)
        st.markdown(f"**Active Standard:** {_chart_label(chart)}")
        entry_rows = eligible_entries(chart)
        if entry_rows:
            entry = entry_rows[0]
            st.caption(" · ".join(
                f"{dimension.dimension_name.replace('_', ' ').title()}: {dimension.target_cm:g} "
                f"±{max(dimension.lower_tolerance_cm, dimension.upper_tolerance_cm):g} cm"
                for dimension in entry.specification.dimensions))
        st.caption(f"Inspection session {active.session_key}; the standard stays active for the next garment.")
    with st.expander("Set / change garment size, body length, chest width and allowed difference", expanded=True):
        st.caption("Create a new Shirt S/M/L/XL standard with your own cm targets and tolerance, or select an existing standard. Previously saved inspections keep their original standard.")
        _render_quick_test_standard()
        with get_db_session() as db:
            eligible_charts = [item for item in db.scalars(select(GarmentChart).order_by(GarmentChart.id.desc())) if eligible_entries(item)]
            if eligible_charts:
                mapping = {item.id: item for item in eligible_charts}
                choice = st.selectbox("Existing standard", list(mapping),
                                      format_func=lambda key: _chart_label(mapping[key]),
                                      index=list(mapping).index(chart.id) if chart.id in mapping else 0,
                                      key="automatic_change_chart")
                if st.button("Change to selected standard", key="automatic_change_standard"):
                    from core.inspection_sessions import change_standard
                    record = db.get(InspectionSession, active.id)
                    change_standard(db, record, mapping[choice])
                    state.garment_active_chart_id = choice
                    state.demo_clear_upload = True
                    state.pop("real_auto_result", None)
                    st.rerun()

    with st.expander("Session history, exports and controls"):
        _render_session_controls(allow_standard_change=False)

    if state.garment_measurement_mode_value == "AI Image Demo — Automatic Measurement":
        _render_demo_auto_measurement(chart, active)
        return

    _render_real_auto_measurement(chart, active)


def _render_real_auto_measurement(chart, active):
    """Same pixel-first T-shirt detector as demo, with independent physical calibration.

    The printed marker is automatically detected. User confirms its *printed physical size*,
    never points on the shirt. Measurements are computed on the rectified camera plane.
    """
    state = st.session_state
    if state.pop("real_reference_reset_pending", False):
        state.pop("real_reference_verified", None)
    if state.pop("real_clear_upload", False):
        state.pop("real_auto_result", None)
        state.pop("real_saved_id", None)
        state.real_upload_generation = int(state.get("real_upload_generation", 0)) + 1
    if chart.category != "SHIRT":
        st.warning("Automatic Real Measurement currently supports simple, flat-lay T-shirts only. Other garments require a separately validated detector.")
        return
    entries = eligible_entries(chart)
    if not entries:
        st.error("The active standard has no eligible size entries.")
        return
    selected_id = st.selectbox("Shirt size", [e.id for e in entries],
                               format_func=lambda key: next(e.size for e in entries if e.id == key),
                               key=f"real_auto_size_{active.id}")
    declared = next(e for e in entries if e.id == selected_id)
    dims = {d.dimension_name: d for d in declared.specification.dimensions}
    if not {"body_length", "chest_width"} <= set(dims):
        st.error("This standard needs body length and chest width. Use Change size / standard above.")
        return
    st.caption("This mode uses the same automatic silhouette detector as AI Image Demo. Centimetres require an independent physical reference. Current estimates are NOT validated manufacturer POM measurements.")
    try:
        marker_pdf = printable_target_pdf() if aruco_available() else None
    except (VisionError, ValueError, AttributeError):
        marker_pdf = None
    if marker_pdf:
        st.download_button("Download 5 cm calibration marker (print at Actual size)", marker_pdf,
                           file_name="size_inspector_5cm_marker.pdf", mime="application/pdf",
                           key="real_marker_download")
    st.caption("Place the printed 5 cm marker beside the shirt, on the same flat surface, and photograph both from directly overhead. No garment points need to be selected.")
    physical_confirmed = st.checkbox("I checked that the printed marker's black square measures 5.0 cm and is on the garment's plane.",
                                     key="real_reference_verified")
    upload = st.file_uploader("Upload shirt photo with 5 cm marker", type=["png", "jpg", "jpeg"],
                              key=f"real_upload_{state.get('real_upload_generation', 0)}",
                              on_change=_real_upload_changed)
    if upload is None:
        st.info("Upload a shirt photo to see pixel measurements. Include the verified marker for physical cm values.")
        return
    data = upload.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    settings = state.settings
    image = load_image_bytes(data, upload.name, max_bytes=settings.max_upload_bytes(),
                             min_edge=settings.min_edge, max_edge=settings.max_edge)
    camera_id = f"upload:{digest[:16]}"
    profile = None
    reason = "No valid Size Inspector marker was detected. Pixel estimates are still available."
    if aruco_available():
        try:
            marker = detect_printed_target(image, camera_id=camera_id)
            if marker.valid:
                profile = marker
            else:
                reason = marker.notes or ("; ".join(marker.validation_messages)) or reason
        except (VisionError, ValueError, cv2.error) as exc:
            reason = str(exc)
    else:
        reason = "OpenCV ArUco is unavailable. Install the supported OpenCV package to use automatic reference detection."
    with get_db_session() as db:
        scale = check_scale(db, profile, frame_size=(image.shape[1], image.shape[0]),
                            camera_id=camera_id, source_type="image_upload", same_frame=True,
                            reference_confirmed=physical_confirmed)
    rectified = image
    if scale.pixels_per_cm is not None and profile is not None and profile.homography is not None:
        try:
            rectified = rectify(image, profile)
        except (ValueError, VisionError, cv2.error) as exc:
            st.error(f"Cannot rectify the calibration reference: {exc}")
            return
    if scale.pixels_per_cm is None:
        st.warning(f"REAL MEASUREMENT: physical calibration unavailable. {reason if profile is None else scale.reason} The shirt can still be measured in pixels, but cannot receive physical PASS/FAIL.")
    else:
        st.success(f"Physical reference detected: {scale.pixels_per_cm:.3f} pixels/cm in the rectified image. Results require independent real-garment accuracy validation.")
    fingerprint = (digest, selected_id, scale.pixels_per_cm, physical_confirmed)
    if st.button("Automatically Inspect", type="primary", key="real_auto_inspect"):
        state.real_auto_result = (fingerprint, inspect_tshirt(rectified))
        state.real_saved_id = None
    stored = state.get("real_auto_result")
    if not stored or stored[0] != fingerprint:
        return
    result = stored[1]
    st.subheader("Automatic measurements")
    st.image(cv2.cvtColor(result.preview, cv2.COLOR_BGR2RGB), caption="Automatically detected body and chest paths", use_container_width=True)
    standard = {}
    for key in ("body_length", "chest_width"):
        dim = dims[key]
        standard[key] = dim.target_cm
        standard[f"{key}_lower_tolerance"] = dim.lower_tolerance_cm
        standard[f"{key}_upper_tolerance"] = dim.upper_tolerance_cm
    computed = simulated_qc(result, scale.pixels_per_cm or 0.0, standard)
    st.dataframe([{
        "Measurement": label,
        "Detected px": f"{computed['measurements'][key]['pixels']:.1f}" if computed['measurements'][key]['pixels'] is not None else "Detection unavailable",
        "Actual cm": f"{computed['measurements'][key]['cm']:.2f}" if computed['measurements'][key]['cm'] is not None else "Calibration required",
        "Expected cm": f"{dim.target_cm:.2f} (-{dim.lower_tolerance_cm:.2f}/+{dim.upper_tolerance_cm:.2f})",
        "Status": computed['measurements'][key]['status'],
    } for key, label, dim in (("body_length", "Body Length", dims["body_length"]),
                              ("chest_width", "Chest Width", dims["chest_width"]))],
        hide_index=True, use_container_width=True)
    status = computed["overall_status"].replace("SIMULATED ", "") if scale.pixels_per_cm is not None else "INCOMPLETE"
    st.markdown(f"**Overall: {'TEST ' if scale.pixels_per_cm is not None else ''}{status}**")
    st.caption("Automatically estimated T-shirt geometry. Even calibrated physical cm values are not certified manufacturer POMs until independently validated.")
    if st.button("Save Inspection", key="save_real_auto_garment", disabled=bool(state.get("real_saved_id"))):
        try:
            from core.garment_inspection import ModelReviewEvidence, save_garment
            proposals = {}
            for key, ends in (("body_length", result.body_length_endpoints),
                              ("chest_width", result.chest_width_endpoints)):
                if ends:
                    proposals[key] = Proposal(tuple(tuple(float(n) for n in point) for point in ends),
                                              provider=result.method, evidence="AUTOMATIC_GEOMETRY")
            outline = Outline(image=rectified, mask=result.mask, category="SHIRT", reason="",
                              warnings=["Real physical scale; garment POM geometry is an unvalidated automatic silhouette estimate."],
                              version=result.method)
            with get_db_session() as db:
                persisted_chart = db.get(GarmentChart, active.active_chart_id)
                persisted_entry = next(e for e in eligible_entries(persisted_chart) if e.id == declared.id)
                saved = save_garment(db, chart=persisted_chart, declared=persisted_entry,
                                    original=image, outline=outline, view="Front", scale=scale,
                                    proposals=proposals, reviews={}, flat_confirmed=False,
                                    operator=active.operator_name or "Operator", batch=active.batch_number or "",
                                    source=f"upload:{digest[:16]}", camera_id=camera_id,
                                    source_type="image_upload", captured_at=None, request_id=uuid4(),
                                    category_method="AUTO_TSHIRT_SILHOUETTE_ESTIMATE",
                                    warnings=["Automatically detected contour landmarks are not validated for factory POM tolerances."],
                                    model_review=ModelReviewEvidence(category="SHIRT", model_configuration=result.method),
                                    inspection_session_id=active.id,
                                    automatic_reasons={key: "Automatic silhouette geometry unavailable." for key in
                                                       ("body_length", "chest_width") if key not in proposals},
                                    automatic_mode=True, estimated_proposals=proposals)
            state.real_saved_id = saved.id
            st.success("Physical-test inspection saved with its calibration source and measurement evidence.")
        except (ValueError, VisionError, RepositoryError, IntegrityError, OSError) as exc:
            st.error(str(exc))
    if state.get("real_saved_id"):
        st.success("Inspection saved in SQLite.")
    if st.button("Add Next Garment", key="real_next_garment"):
        state.real_clear_upload = True
        state.real_reference_reset_pending = True
        st.rerun()


def _render_demo_auto_measurement(chart, active):
    """Separate pixel-first demo workflow; the production pipeline is untouched."""
    state = st.session_state
    if state.pop("demo_clear_upload", False):
        state.pop("demo_auto_result", None)
        state.pop("demo_saved_id", None)
        state.demo_upload_generation = int(state.get("demo_upload_generation", 0)) + 1
    if chart.category not in {"SHIRT", "TROUSER"}:
        st.error("AI Image Demo supports flat-lay shirts and trousers only.")
        return
    entries = eligible_entries(chart)
    entry_ids = {entry.id: entry for entry in entries}
    if not entries:
        st.error("This size standard has no eligible size entries.")
        return
    selected_id = st.selectbox("Size", list(entry_ids), format_func=lambda key: entry_ids[key].size,
                               key=f"demo_size_{active.id}")
    declared = entry_ids[selected_id]
    dimensions = {item.dimension_name: item for item in declared.specification.dimensions}
    required_fields = ("body_length", "chest_width") if chart.category == "SHIRT" else ("overall_length", "flat_waist_width")
    if not set(required_fields) <= set(dimensions):
        st.error("Select a standard with " + " and ".join(required_fields).replace("_", " ") + ".")
        return
    if any(chart.protocol[name].get("basis") != "direct" for name in required_fields):
        st.error("AI Image Demo currently uses direct, flat pixel widths only. Select a quick-test standard with Direct measurement basis (not doubled circumference).")
        return
    unsupported = [name for name in dimensions if name not in required_fields and name in chart.protocol]
    if unsupported:
        st.warning("This simple demo measures only " + ", ".join(required_fields).replace("_", " ") +
                   ". Other selected dimensions are not automatically supported here; use a two-dimension quick-test standard.")
        return
    st.caption("Demo estimates use the selected standard for comparison. Results are never physical or production measurements.")
    upload_key = f"demo_garment_upload_{state.get('demo_upload_generation', 0)}"
    upload = st.file_uploader("Upload flat-lay garment image", type=["png", "jpg", "jpeg"], key=upload_key)
    if upload is None:
        st.info("Upload one upright flat-lay shirt or trouser image to begin.")
        return
    data = upload.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    settings = state.settings
    image = load_image_bytes(data, upload.name, max_bytes=settings.max_upload_bytes(),
                             min_edge=settings.min_edge, max_edge=settings.max_edge)
    stored_ppc = float(active.demo_pixels_per_cm or 0.0)
    widget_key = f"demo_scale_input_{active.id}"
    if widget_key not in state:
        state[widget_key] = stored_ppc
    ppc = st.number_input("Simulated pixels per centimetre", min_value=0.0,
                          step=0.1, key=widget_key,
                          on_change=_persist_demo_scale, args=(active.id, widget_key),
                          help="One operator-entered simulated scale is retained for this inspection session.")
    st.caption("Keep the same scale for images captured at the same crop and resolution. Different image sizes or crops can use different px/cm scales.")
    if st.button("Automatically Inspect", type="primary", key="demo_auto_inspect"):
        state.demo_auto_result = (digest, inspect_tshirt(image) if chart.category == "SHIRT" else inspect_trouser(image))
        state.demo_saved_id = None
    stored = state.get("demo_auto_result")
    if not stored or stored[0] != digest:
        return
    result = stored[1]
    st.warning("DEMO ESTIMATE — NOT PHYSICALLY VERIFIED.")
    st.subheader("Pixel estimates")
    measured_fields = demo_fields(result)
    for name in required_fields:
        value = measured_fields[name][0]
        label = name.replace("_", " ").title()
        st.write(f"{label}: **{value:.1f} pixels**" if value is not None else f"{label}: **Unavailable**")
    cols = st.columns(2)
    cols[0].image(result.mask, caption="Garment segmentation mask", clamp=True)
    cols[1].image(cv2.cvtColor(result.preview, cv2.COLOR_BGR2RGB), caption="Automatic measurement endpoints", use_container_width=True)
    if result.diagnostics.get("reasons"):
        for reason in result.diagnostics["reasons"]:
            st.warning(reason)
    standard = {}
    for key in required_fields:
        dim = dimensions[key]
        standard[key] = dim.target_cm
        standard[f"{key}_lower_tolerance"] = dim.lower_tolerance_cm
        standard[f"{key}_upper_tolerance"] = dim.upper_tolerance_cm
    qc = simulated_qc(result, ppc, standard)
    rows = [{"Measurement": label, "Estimated pixels": (f"{qc['measurements'][key]['pixels']:.1f} px"
             if qc["measurements"][key]["pixels"] is not None else "Unavailable"),
             "Simulated cm": (f"{qc['measurements'][key]['cm']:.2f} cm"
             if qc["measurements"][key]["cm"] is not None else "Unavailable"),
             "Expected cm": f"{dim.target_cm:.2f} (-{dim.lower_tolerance_cm:.2f} / +{dim.upper_tolerance_cm:.2f})",
             "Difference cm": (f"{qc['measurements'][key]['difference_cm']:+.2f}"
             if qc["measurements"][key]["difference_cm"] is not None else "Unavailable"),
             "Status": qc["measurements"][key]["status"]}
            for key, label, dim in ((key, key.replace("_", " ").title(), dimensions[key]) for key in required_fields)]
    st.dataframe(rows, hide_index=True, use_container_width=True)
    st.write(f"Overall: **{qc['overall_status']}**")
    st.caption("Simulated QC · DEMO ESTIMATE — NOT PHYSICALLY VERIFIED.")
    if st.button("Save Inspection", key="save_demo_garment") and not state.get("demo_saved_id"):
        scale = simulated_garment_scale(ppc, (image.shape[1], image.shape[0]))
        try:
            with get_db_session() as session:
                current_chart = session.get(GarmentChart, active.active_chart_id)
                current_entry = next((e for e in eligible_entries(current_chart) if e.id == declared.id), None)
                if current_entry is None:
                    raise ValueError("The selected size is no longer eligible in this standard.")
                saved = save_demo_garment(session, chart=current_chart, declared=current_entry,
                    image=image, result=result, scale=scale, operator=active.operator_name or "Operator",
                    inspection_session_id=active.id, request_id=uuid4(),
                    source=f"upload:{digest[:16]}", camera_id=f"upload:{digest[:16]}")
            state.demo_saved_id = saved.id
            st.success("Demo inspection saved in the session history.")
        except (ValueError, RepositoryError, IntegrityError, OSError) as exc:
            st.error(str(exc))
    if state.get("demo_saved_id"):
        st.success("Inspection saved in SQLite.")
    if st.button("Add Next Garment", key="demo_add_next_garment"):
        state.demo_clear_upload = True
        st.rerun()


def _persist_demo_scale(session_id, widget_key):
    """Save operator-selected simulated scale on the durable inspection session."""
    value = float(st.session_state[widget_key])
    with get_db_session() as db:
        record = db.get(InspectionSession, session_id)
        if record is None or record.status != "ACTIVE":
            raise ValueError("The active inspection session is no longer available.")
        record.demo_pixels_per_cm = value


def _build_single_size_entry(variant, dimension_values, poms):
    """Build one chart entry from one SKU so size targets cannot be copied implicitly."""
    dimensions = []
    for name, (target, lower, upper, required, basis, offset) in dimension_values.items():
        row = {"dimension": name, "target_cm": target, "lower_tolerance_cm": lower,
               "upper_tolerance_cm": upper, "unit": "cm", "required": required, "basis": basis}
        if poms[name].offset:
            row["offset_cm"] = offset
        dimensions.append(row)
    return {"size": variant.size, "sku": variant.SKU, "dimensions": dimensions}


def _standard_dimension_key(product_id, variant_id, code, version, dimension, field):
    scope = hashlib.sha256(repr((product_id, variant_id, code.strip(), version.strip())).encode()).hexdigest()[:12]
    return f"create_{scope}_{dimension}_{field}"


def render_garment_charts():
    _render_create_standard_form()
    st.divider()
    st.subheader("Approve a garment size chart")
    st.caption("Create the product and every size SKU in Product Catalog first. Review the imported chart before approving a new version.")
    upload = st.file_uploader("Size chart CSV or JSON", type=["csv", "json"], key="garment_chart_upload")
    if upload is None:
        return
    content = upload.getvalue()
    try:
        payload = load_chart(content, upload.name.rsplit(".", 1)[-1])
        if payload.get("usage") == EXAMPLE_LABEL:
            st.warning("NON-PRODUCTION EXAMPLE · Preview only. Create a new manufacturer-reviewed production chart.")
            st.json(payload, expanded=2)
            return
        with get_db_session() as session:
            variants = catalog_variants(session, payload)
            product = next(iter(variants.values())).product
            st.write(f"{product.product_name} · {product.item_code}")
    except (ValueError, RepositoryError) as exc:
        st.error(str(exc))
        return
    signature = hashlib.sha256(content).hexdigest()
    st.json(payload, expanded=2)
    if not os.environ.get("GARMENT_CHART_ADMIN_TOKEN"):
        st.info("Set GARMENT_CHART_ADMIN_TOKEN on the server to enable chart approval.")
        return
    with st.form(f"garment_approval_{signature}", clear_on_submit=True):
        approver = st.text_input("Administrator name")
        credential = st.text_input("Administrator credential", type="password")
        manufacturer_review = st.text_input("Manufacturer review reference", help="Enter the approved specification or sign-off identifier.")
        confirm = st.checkbox("I verified manufacturer sign-off, SKU mapping, POMs, targets and tolerances for this chart version.")
        approve = st.form_submit_button("Approve chart")
    if approve:
        if not confirm:
            st.error("Confirm your review before approval.")
            return
        try:
            with get_db_session() as session:
                chart = approve_chart(session, payload, approver=approver, credential=credential,
                                      manufacturer_review=manufacturer_review)
                chart_id = chart.id
        except IntegrityError:
            st.error("The chart version or a linked specification already exists. Use a new version.")
        except (ValueError, RepositoryError) as exc:
            st.error(str(exc))
        else:
            st.success(f"Approved chart #{chart_id} · {payload['code']} v{payload['version']}.")


def _render_create_standard_form():
    """Build a normal production chart payload and pass it through the same approval service."""
    from datetime import date
    from database.models import ProductVariant

    st.subheader("Create Garment Standard")
    st.caption("Each standard created here covers exactly one catalog SKU and size. Enter manufacturer supplied targets and tolerances for that size only; create a separate versioned standard for every other size. No values are copied between sizes.")
    with get_db_session() as session:
        category = st.selectbox("Garment type", list(PROTOCOLS), key="create_standard_category")
        variants = list(session.scalars(select(ProductVariant).join(ProductVariant.product).where(
            ProductVariant.active.is_(True), ProductVariant.product.has(active=True))))
        variants = [variant for variant in variants
                    if variant.product.category.strip().upper() in {category, "GARMENT", "SPORTSWEAR"}]
        if not variants:
            st.info("Create an active catalog product and SKU of this garment type first.")
            return
        options = {variant.id: variant for variant in variants}
        product_ids = sorted({variant.product_id for variant in variants})
        product_id = st.selectbox("Product", product_ids,
                                  format_func=lambda key: f"{options[next(v.id for v in variants if v.product_id == key)].product.product_name} · {options[next(v.id for v in variants if v.product_id == key)].product.item_code}")
        product_variants = {variant.id: variant for variant in variants if variant.product_id == product_id}
        selected_id = st.selectbox("SKU and size for this standard", list(product_variants),
                                   format_func=lambda key: f"{product_variants[key].size} · {product_variants[key].SKU}")
        poms = PROTOCOLS[category]
        names = st.multiselect("Points of measurement", list(poms),
                               format_func=lambda name: name.replace("_", " ").title())
        c1, c2 = st.columns(2)
        code = c1.text_input("Standard code", key="create_standard_code")
        version = c2.text_input("Version", key="create_standard_version")
        with st.form("create_garment_standard_form"):
            c1, c2, c3 = st.columns(3)
            brand = c1.text_input("Brand")
            manufacturer = c2.text_input("Manufacturer")
            customer = c3.text_input("Customer")
            style = c1.text_input("Style")
            fit_system = c2.text_input("Fit system")
            fit_type = c3.text_input("Fit")
            effective = st.date_input("Effective date", value=date.today())
            dimension_values = {}
            for name in names:
                pom = poms[name]
                st.markdown(f"**{name.replace('_', ' ').title()}** — {pom.instruction}")
                columns = st.columns(5)
                target = columns[0].number_input(f"{name} target (cm)", min_value=0.0, value=0.0, step=0.1,
                    key=_standard_dimension_key(product_id, selected_id, code, version, name, "target"))
                lower = columns[1].number_input(f"{name} lower tolerance (cm)", min_value=0.0, value=0.0, step=0.1,
                    key=_standard_dimension_key(product_id, selected_id, code, version, name, "lower"))
                upper = columns[2].number_input(f"{name} upper tolerance (cm)", min_value=0.0, value=0.0, step=0.1,
                    key=_standard_dimension_key(product_id, selected_id, code, version, name, "upper"))
                required = columns[3].checkbox(f"{name} required", value=True,
                    key=_standard_dimension_key(product_id, selected_id, code, version, name, "required"))
                basis_choices = ["direct", "double_flat"] if pom.double_flat else ["direct"]
                basis = columns[4].selectbox(f"{name} protocol", basis_choices,
                    key=_standard_dimension_key(product_id, selected_id, code, version, name, "basis"))
                offset = st.number_input(f"{name} approved offset (cm)", min_value=0.0, value=0.0, step=0.1,
                    key=_standard_dimension_key(product_id, selected_id, code, version, name, "offset")) if pom.offset else None
                dimension_values[name] = (target, lower, upper, required, basis, offset)
            approver = st.text_input("Administrator name")
            credential = st.text_input("Administrator credential", type="password")
            manufacturer_review = st.text_input("Manufacturer approval reference")
            confirm = st.checkbox("I verified the manufacturer approved this size, POMs, targets and tolerances.")
            submitted = st.form_submit_button("Validate and Approve Standard")
        if not submitted:
            return
        variant = product_variants[selected_id]
        entries = [_build_single_size_entry(variant, dimension_values, poms)]
        payload = {"code": code, "version": version, "category": category, "brand": brand,
                   "manufacturer": manufacturer, "customer": customer, "style": style,
                   "fit_system": fit_system, "fit_type": fit_type, "effective_date": effective.isoformat(),
                   "protocol_version": "flat-garment-v1", "entries": entries}
        if not confirm:
            st.error("Confirm the manufacturer review before approval.")
            return
        try:
            payload = validate_chart(payload)
            chart = approve_chart(session, payload, approver=approver, credential=credential,
                                  manufacturer_review=manufacturer_review)
            st.success(f"Approved chart #{chart.id} · {payload['code']} v{payload['version']}.")
        except IntegrityError:
            session.rollback()
            st.error("This chart version or linked specification already exists. Use a new version.")
        except (ValueError, RepositoryError) as exc:
            session.rollback()
            st.error(str(exc))


def render_garment_inspection(image, identity, params, *, mask_detector=None, landmark_detector=None,
                              simple_page=False):
    if not simple_page:
        st.title("Automatic Garment Inspection")
        st.caption("Enter real garment targets or choose an existing chart. Size labels never create assumed dimensions.")
        with st.expander("Advanced Settings · Import and approve production standards"):
            render_garment_charts()
    if not simple_page and not st.session_state.get("garment_session_id"):
        _render_quick_test_standard()
    if simple_page:
        if st.button("Change Standard", key="simple_change_standard"):
            st.session_state.simple_change_standard_open = not st.session_state.get("simple_change_standard_open", False)
        if st.session_state.get("simple_change_standard_open"):
            with get_db_session() as standard_session:
                charts = list(standard_session.scalars(select(GarmentChart).order_by(
                    GarmentChart.effective_date.desc(), GarmentChart.id.desc())))
                charts = [chart for chart in charts if eligible_entries(chart)]
                options = {chart.id: chart for chart in charts}
                choice = st.selectbox("Standard for subsequent garments", list(options),
                                      format_func=lambda key: _chart_label(options[key]),
                                      key="simple_next_standard")
                if st.button("Apply Standard", key="simple_apply_standard"):
                    from core.inspection_sessions import change_standard
                    current = standard_session.get(InspectionSession, st.session_state.garment_session_id)
                    change_standard(standard_session, current, options[choice])
                    st.session_state.garment_active_chart_id = options[choice].id
                    st.session_state.garment_auto_result = None
                    st.session_state.simple_change_standard_open = False
                    st.rerun()
        if st.button("Inspection History", key="simple_inspection_history"):
            st.session_state.page = "Inspection History"
            st.rerun()
    else:
        _render_session_controls()
    if image is None:
        st.info("Choose or resume a session, upload one garment image in Capture, then inspect it automatically.")
        return
    state = st.session_state
    active_session_id = state.get("garment_session_id")
    active_session = get_session_record(active_session_id)
    if active_session is None or active_session.status != "ACTIVE":
        st.info("Start or resume an inspection session before measuring this garment.")
        return
    state.garment_active_chart_id = active_session.active_chart_id
    source, camera_id = identity[:2]
    source_type = state.get("capture_source_type") or "unknown"
    physical_profile = state.get("calibration")
    image_key = hashlib.sha256(repr(identity).encode()).hexdigest()
    saved_mode = state.get("garment_measurement_mode_value", "REAL MEASUREMENT")
    mode = st.radio("Measurement mode", ["REAL MEASUREMENT", "SIMULATION"],
                    index=1 if saved_mode == "SIMULATION" else 0, horizontal=True,
                    key="garment_measurement_mode")
    state.garment_measurement_mode_value = mode
    simulated_ppc = None
    if mode == "SIMULATION":
        st.warning("SIMULATION MODE · Entered pixel scale is assumed. Results cannot be physically verified or used for production release.")
        simulated_ppc = st.number_input("Simulated pixels per centimetre", min_value=0.0, value=0.0,
                                        step=0.1,
                                        help="Enter an explicit scale for a simulated demonstration only. Use a real reference measurement in Calibrate for physical centimetre results.",
                                        key=f"garment_simulated_ppc_{image_key}")
        scale = simulated_garment_scale(simulated_ppc, (identity[-2], identity[-1]), timestamp=str(identity[2]))
        profile = scale.profile
    else:
        profile = physical_profile
        scale = None
    frame_key = hashlib.sha256(repr((identity, mode, profile)).encode()).hexdigest()
    station_id = state.get("station_id")
    station_profile_id = state.get("station_calibration_profile_id")
    if st.button("Automatically Inspect", key="garment_analyze", type="primary"):
        state.garment_analyzed_frame = frame_key
        state.garment_outline_cache = None
    if state.get("garment_analyzed_frame") != frame_key:
        return
    models = configured_models()
    st.caption(f"Local garment models · {models.status}")
    for detail in models.details:
        st.caption(detail)
    reference_confirmed = bool(profile and profile.source == TARGET_SOURCE and profile.valid)
    if mode == "REAL MEASUREMENT" and profile and not station_profile_id and profile.source in {
            "manual-two-point", "known-rectangle", "calibration-grid", "aruco"}:
        label = ("I independently measured the reference on the garment plane and confirmed that the camera is directly overhead."
                 if not profile.perspective_corrected else
                 "I independently measured the physical reference and placed it on the garment plane.")
        reference_confirmed = st.checkbox(label, key=f"garment_reference_{frame_key}")
    with get_db_session() as session:
        try:
            if mode == "REAL MEASUREMENT":
                scale = check_scale(
                    session, profile, frame_size=identity[-2:], camera_id=camera_id,
                    source_type=source_type, reference_confirmed=reference_confirmed,
                    same_frame=(identity == state.get("station_profile_frame") if station_profile_id is not None
                                else identity == state.get("manual_calibration_frame")),
                    station_id=station_id, station_profile_id=station_profile_id)
            if scale.pixels_per_cm is None:
                if scale.simulated:
                    st.warning("Enter a positive simulated pixels/cm value to calculate simulated centimeters. Pixel estimates remain available.")
                else:
                    st.warning(f"Physical calibration required · {state.get('automatic_calibration_reason', scale.reason)} "
                               "Pixel estimates remain available.")
                if mode == "REAL MEASUREMENT":
                    st.info("Physical results need a valid reference measured on this image or a verified fixed-camera calibration. Without one, this inspection will be INCOMPLETE.")
            else:
                unit = "simulated px/cm" if scale.simulated else "px/cm"
                source_label = scale.profile.source if scale.profile else "unknown source"
                st.caption(f"{scale.status} · Source {source_label} · {scale.pixels_per_cm:.4g} {unit} · {scale.reason}")
            inspection_key = (frame_key, scale.status, repr(params), models.revision, *(getattr(provider, "version", None) for provider in (
                mask_detector, landmark_detector, models.instances, models.classifier, models.landmarks)))
            cached = state.get("garment_outline_cache")
            if cached is None or cached[0] != inspection_key:
                geometry_profile = (physical_profile if mode == "SIMULATION" and physical_profile
                                    else scale.profile)
                outlined = detect_outline(image, params, geometry_profile, source=source or "frame", camera_id=camera_id,
                                          detector=mask_detector, instances=models.instances, classifier=models.classifier)
                state.garment_outline_cache = (inspection_key, outlined)
            else:
                outlined = cached[1]
        except (VisionError, ValueError) as exc:
            st.error(str(exc))
            return
        if outlined.mask is None:
            st.error(f"Detection unavailable: {outlined.reason}")
            return
        for warning in outlined.warnings:
            st.caption(warning)
        detected = outlined.category
        inference_key = hashlib.sha256(repr(inspection_key).encode()).hexdigest()
        prediction = outlined.prediction
        if prediction:
            score = f" · model score {prediction.score:.2f}" if prediction.score is not None else ""
            st.caption(f"Model label: {prediction.subtype or 'unavailable'}{score} · {prediction.reason or 'Confirm the category below.'}")
        elif detected is None:
            st.caption("No garment category model is installed. Select the correct type below.")
        else:
            st.caption(f"OpenCV shape heuristic: {detected}. No trained garment model is installed unless shown above.")
        selected = st.selectbox("Garment type", list(PROTOCOLS),
                                index=list(PROTOCOLS).index(detected) if detected in PROTOCOLS else 0,
                                key=f"garment_category_{inference_key}")
        category_method = "OPERATOR_SELECTED"
        correction_reason = "Operator selected garment category." if detected and selected != detected else ""
        view = "Front"
        charts = list(session.scalars(select(GarmentChart).where(
            GarmentChart.category == selected).order_by(GarmentChart.effective_date.desc(), GarmentChart.id.desc())))
        eligible = {chart.id: entries for chart in charts if (entries := eligible_entries(chart))}
        if not eligible:
            show_bgr(garment_overlay(outlined, "", None, {}, scale), "Review the garment outline")
            st.info("Approve an effective chart for an active product and SKUs in this category.")
            return
        products = {chart.product_id: chart.product for chart in charts if chart.id in eligible}
        session_record = session.get(InspectionSession, active_session_id)
        chart = session.get(GarmentChart, session_record.active_chart_id)
        if chart.category != selected or chart.id not in eligible:
            st.info("The active standard is for another garment type. Use Change Standard explicitly before continuing.")
            return
        options = {chart.id: chart}
        chart_id = chart.id
        st.caption(f"ACTIVE STANDARD: {_chart_label(chart)}")
        available = {entry.id: entry for entry in eligible[chart_id]}
        declared_id = st.selectbox("Declared size / SKU", list(available), key="garment_declared",
                                   format_func=lambda item: f"{available[item].size} · {available[item].sku}")
        declared = available[declared_id]
        state_signature = hashlib.sha256(repr((inspection_key, selected, chart_id, declared_id, view)).encode()).hexdigest()
        work = state.get("garment_auto_result")
        if work is None or work["signature"] != state_signature:
            proposed, warnings = propose_landmarks(outlined, selected, view, chart.protocol,
                                                   scale.pixels_per_cm, detector=landmark_detector)
            model_proposed, named, crop, warning = assemble_model_proposals(
                outlined, selected, chart.protocol, scale.pixels_per_cm, models.landmarks, view=view)
            proposed.update(model_proposed)
            estimated_proposals = dict(proposed)
            if warning:
                warnings.append(warning)
            proposals, reasons = automatic_measurement_eligibility(
                outlined, selected, chart.protocol, proposed, scale.pixels_per_cm, image)
            work = {"signature": state_signature, "proposals": proposals,
                    "estimated_proposals": estimated_proposals, "reviews": {},
                    "reasons": reasons, "warnings": warnings, "named": named, "crop": crop,
                    "request_id": uuid4(), "saved_id": None}
            state.garment_auto_result = work
        model_review = ModelReviewEvidence(selected, correction_reason, work["named"], work["crop"],
                                           getattr(models.landmarks, "version", None), models.revision)
        decision, match, evidence = evaluate_garment(
            chart, declared, outlined, view, scale, work["proposals"], work["reviews"], flat_confirmed=False,
            entries=list(available.values()), model_review=model_review, automatic_reasons=work["reasons"],
            automatic_mode=True, estimated_proposals=work["estimated_proposals"])
        st.subheader("Automatic results")
        st.dataframe([{"Measurement": d.dimension_name.replace("_", " ").title(),
                       "Estimated pixels": (f"{evidence[d.dimension_name]['proposed_px']:.1f} px · "
                           + ("eligible geometry" if evidence[d.dimension_name]["actual_px"] is not None
                              else "not verified")
                           if evidence[d.dimension_name]["proposed_px"] is not None else "Detection unavailable"),
                       "Actual cm": (f"SIMULATED {d.actual_cm:.2f} cm" if scale.simulated else f"{d.actual_cm:.2f} cm")
                                    if d.actual_cm is not None else "Unavailable",
                       "Target cm": f"{d.target_cm:g} ±{max(d.lower_tolerance_cm, d.upper_tolerance_cm):g}",
                       "Difference": f"{d.signed_deviation_cm:+.2f} cm" if d.signed_deviation_cm is not None else "Unavailable",
                       "Status": d.status if d.actual_cm is not None else "INCOMPLETE",
                       "Reason": ("Physical calibration required to convert pixels to centimetres."
                                  if not scale.simulated and evidence[d.dimension_name]["actual_px"] is not None
                                  and scale.pixels_per_cm is None else
                                  work["reasons"].get(d.dimension_name, evidence[d.dimension_name]["reason"] or ""))}
                      for d in decision.dimensions], hide_index=True, use_container_width=True)
        st.caption("Eligible geometry passed automatic checks. Pixel estimates do not represent verified centimetres; physical results require independent calibration.")
        result_label = f"SIMULATED {decision.overall_status}" if scale.simulated else decision.overall_status
        st.write(f"Overall: **{result_label}**")
        show_bgr(garment_overlay(outlined, selected, decision, evidence, scale), "Automatically measured garment")
        if not work["saved_id"] and st.button("Save Inspection", type="primary", key="save_automatic_garment"):
            captured = state.get("capture_timestamp")
            try:
                record = save_garment(session, chart=chart, declared=declared, original=image,
                    outline=outlined, view=view, scale=scale, proposals=work["proposals"], reviews=work["reviews"],
                    flat_confirmed=False, automatic_mode=True,
                    operator=(session_record.operator_name or "Operator"),
                    batch=session_record.batch_number or "", source=source or "upload", camera_id=camera_id,
                    source_type=source_type, captured_at=datetime.fromtimestamp(captured, timezone.utc) if captured else None,
                    request_id=work["request_id"], category_method=category_method,
                    warnings=work["warnings"], model_review=model_review, inspection_session_id=session_record.id,
                    automatic_reasons=work["reasons"], estimated_proposals=work["estimated_proposals"])
            except (ValueError, RepositoryError, OSError, IntegrityError, VisionError) as exc:
                st.error(str(exc))
            else:
                work["saved_id"] = record.id
                st.rerun()
        if work["saved_id"]:
            st.success("Inspection saved.")
        if st.button("Add Next Garment", key="add_next_automatic_garment"):
            state.garment_clear_upload = True
            state.capture_generation = state.get("capture_generation", 0) + 1
            state.garment_reset_pending = True
            st.rerun()


def _render_quick_test_standard():
    st.subheader("Create Garment Standard")
    st.info("QUICK TEST STANDARD · Operator-defined targets for demos/testing. Not manufacturer approved and not for production release.")
    with st.form("quick_test_standard_form"):
        category = st.selectbox("Garment type", list(PROTOCOLS), key="quick_standard_category")
        size_options = ["S", "M", "L", "XL"] if category == "SHIRT" else ["28", "30", "32", "34", "36", "38", "40", "42"]
        size = st.selectbox("Size", size_options, key="quick_standard_size")
        defaults = ( ["body_length", "chest_width"] if category == "SHIRT" else
                     ["flat_waist_width", "overall_length"] )
        names = st.multiselect("Measurements to include", list(PROTOCOLS[category]),
                               format_func=lambda name: name.replace("_", " ").title(),
                               default=defaults, key=f"quick_dimensions_{category}")
        common = st.number_input("Common tolerance ± (cm)", min_value=0.0, value=1.0, step=0.1,
                                 key="quick_common_tolerance")
        advanced = st.checkbox("Advanced Settings · per-measurement tolerance and protocol", key="quick_advanced")
        values = {}
        for name in names:
            pom = PROTOCOLS[category][name]
            st.markdown(f"**{name.replace('_', ' ').title()}**")
            cols = st.columns(3 if advanced else 1)
            values[name] = {"dimension": name,
                "target_cm": cols[0].number_input(f"{name} expected (cm)", min_value=0.0, value=(70.0 if name == "body_length" else 52.0 if name == "chest_width" else 0.0),
                    step=0.1, key=f"quick_{category}_{name}_target"), "required": True,
                "basis": "direct"}
            values[name]["required"] = st.checkbox(f"{name} is required", value=True,
                                                    key=f"quick_{category}_{name}_required")
            if advanced:
                values[name]["lower_tolerance_cm"] = cols[1].number_input(f"{name} lower tolerance (cm)",
                    min_value=0.0, value=float(common), step=0.1, key=f"quick_{category}_{name}_lower")
                values[name]["upper_tolerance_cm"] = cols[2].number_input(f"{name} upper tolerance (cm)",
                    min_value=0.0, value=float(common), step=0.1, key=f"quick_{category}_{name}_upper")
                basis_options = ["direct", "double_flat"] if pom.double_flat else ["direct"]
                values[name]["basis"] = st.selectbox(f"{name} protocol", basis_options,
                    key=f"quick_{category}_{name}_basis")
            if pom.offset:
                demo_chest = category == "SHIRT" and name == "chest_width"
                values[name]["offset_cm"] = st.number_input(
                    f"{name} protocol offset (cm)" + (" · demonstration default" if demo_chest else " · enter the approved distance"),
                    min_value=0.0, value=2.5 if demo_chest else 0.0, step=0.1,
                    help=("The quick-test shirt uses an illustrative line 2.5 cm below the estimated lower armhole. "
                          "This is a demonstration protocol, not a manufacturer-approved POM." if demo_chest else None),
                    key=f"quick_{category}_{name}_offset")
        operator = st.text_input("Operator (optional)", key="quick_standard_operator")
        use = st.form_submit_button("Use This Standard", type="primary")
    if not use:
        return
    try:
        with get_db_session() as db:
            chart = create_operator_standard(db, category=category, size=size,
                dimensions=list(values.values()), common_tolerance=common, operator=operator)
            from core.inspection_sessions import start_session, change_standard
            existing_id = st.session_state.get("garment_session_id")
            existing = db.get(InspectionSession, existing_id) if existing_id else None
            if existing is not None and existing.status == "ACTIVE":
                change_standard(db, existing, chart)
                record = existing
                st.session_state.demo_clear_upload = True
                st.session_state.real_clear_upload = True
                st.session_state.pop("real_auto_result", None)
            else:
                record = start_session(db, chart, name="Quick test session", operator_name=operator)
            st.session_state.garment_session_id = record.id
            st.session_state.garment_active_chart_id = record.active_chart_id
            st.session_state.garment_review = None
        st.success("Quick test standard is ready for this session. Provenance: OPERATOR_DEFINED / NOT_MANUFACTURER_APPROVED.")
        st.rerun()
    except (ValueError, RepositoryError, IntegrityError) as exc:
        st.error(str(exc))


def _chart_label(chart):
    meta = chart.metadata_snapshot
    sizes = ", ".join(entry.size for entry in chart.entries)
    if meta.get("standard_mode") == "OPERATOR_DEFINED":
        return f"QUICK TEST · NOT MANUFACTURER APPROVED · {chart.category} · {chart.code} · Size {sizes}"
    return (f"{chart.product.product_name} · {chart.category} · {chart.code} v{chart.version} · Sizes {sizes} · "
            f"{meta['brand']} · {meta['style']} · "
            f"{meta['fit_system']} / {meta['fit_type']} · {meta['customer']}")


def get_session_record(session_id):
    if session_id is None:
        return None
    with get_db_session() as db:
        return db.get(InspectionSession, session_id)


def _render_session_controls(*, allow_standard_change=True):
    state = st.session_state
    with get_db_session() as db:
        current_id = state.get("garment_session_id")
        current = db.get(InspectionSession, current_id) if current_id else None
        if current:
            chart = db.get(GarmentChart, current.active_chart_id)
            st.markdown(f"**ACTIVE STANDARD:** {_chart_label(chart)}")
            st.caption(f"Session {current.session_key} · {current.name or 'Unnamed'} · {current.batch_number or 'No batch'} · {current.status}")
            saved_rows = list(db.scalars(select(Inspection).options(selectinload(Inspection.garment_evidence))
                                         .where(Inspection.inspection_session_id == current.id)))
            total = len(saved_rows)
            status_counts = Counter()
            for row in saved_rows:
                evidence = row.garment_evidence
                snapshot = evidence.snapshot if evidence else {}
                if snapshot.get("measurement_mode") == "SIMULATION":
                    prefix = "SIMULATED"
                elif snapshot.get("chart", {}).get("standard_mode") == "OPERATOR_DEFINED":
                    prefix = "TEST"
                else:
                    prefix = "REAL"
                status_counts[f"{prefix} {row.overall_status}"] += 1
            st.caption(f"{total} garments saved · " + " · ".join(
                f"{label} {status_counts[label]}" for label in (
                    "REAL PASS", "REAL FAIL", "REAL INCOMPLETE", "TEST PASS", "TEST FAIL", "TEST INCOMPLETE",
                    "SIMULATED PASS", "SIMULATED FAIL", "SIMULATED INCOMPLETE") if status_counts[label]))
            export_signature = (current.id, current.updated_at.isoformat(), total)
            if st.button("Prepare Session PDF and CSV", disabled=not total):
                all_records = list(db.scalars(select(Inspection).options(
                    selectinload(Inspection.garment_evidence), selectinload(Inspection.measurements)
                ).where(Inspection.inspection_session_id == current.id)
                    .order_by(Inspection.inspection_datetime)))
                history_buffer = StringIO()
                writer = csv.writer(history_buffer)
                writer.writerow(["Inspection ID", "Timestamp", "Status", "Mode", "Standard", "Version", "Standard provenance", "Dimension",
                                 "Measured (cm)", "Allowed minimum (cm)", "Allowed maximum (cm)", "Reason", "Image"])
                for row in all_records:
                    snapshot = row.garment_evidence.snapshot["chart"] if row.garment_evidence else {}
                    quick = snapshot.get("standard_mode") == "OPERATOR_DEFINED"
                    simulated = row.garment_evidence.snapshot.get("measurement_mode") == "SIMULATION" if row.garment_evidence else False
                    common = [row.inspection_number, row.inspection_datetime.isoformat(),
                              f"SIMULATED {row.overall_status}" if simulated else f"TEST {row.overall_status}" if quick else row.overall_status,
                              "SIMULATION" if simulated else "REAL",
                              snapshot.get("code", ""), snapshot.get("version", ""),
                              "OPERATOR_DEFINED / NOT_MANUFACTURER_APPROVED" if quick else "APPROVED_PRODUCTION_STANDARD"]
                    if row.measurements:
                        for item in row.measurements:
                            writer.writerow([*common, item.dimension_name, item.actual_cm, item.lower_limit_cm,
                                             item.upper_limit_cm, item.quality_notes or "", row.original_image_path or ""])
                    else:
                        writer.writerow([*common, "", "", "", "", "", row.original_image_path or ""])
                state.garment_session_exports = (export_signature, history_buffer.getvalue(),
                                                 generate_session_pdf(current, all_records))
            exports = state.get("garment_session_exports")
            if exports and exports[0] == export_signature:
                st.download_button("Download Session CSV", exports[1], f"{current.session_key}.csv", "text/csv")
                st.download_button("Download Session PDF", exports[2], f"{current.session_key}.pdf", "application/pdf")
            if allow_standard_change and current.status == "ACTIVE" and st.button("Change Standard", key="garment_toggle_change_standard"):
                state.garment_change_standard = not state.get("garment_change_standard", False)
            if allow_standard_change and state.get("garment_change_standard"):
                charts = list(db.scalars(select(GarmentChart).order_by(GarmentChart.effective_date.desc(), GarmentChart.id.desc())))
                charts = [item for item in charts if eligible_entries(item)]
                mapping = {item.id: item for item in charts}
                selected = st.selectbox("Standard for subsequent garments", list(mapping),
                                        format_func=lambda key: _chart_label(mapping[key]), key="garment_new_standard")
                if st.button("Apply Standard"):
                    from core.inspection_sessions import change_standard
                    change_standard(db, current, mapping[selected])
                    state.garment_active_chart_id = mapping[selected].id
                    state.garment_change_standard = False
                    state.garment_review = None
                    st.rerun()
            if st.button("View Inspection History", key="garment_session_history"):
                state.garment_show_history = not state.get("garment_show_history", False)
            if state.get("garment_show_history"):
                page_size = 50
                page_count = max(1, (total + page_size - 1) // page_size)
                page = min(state.get("garment_history_page", 0), page_count - 1)
                state.garment_history_page = page
                pager = st.columns(3)
                pager[0].button("Previous", key="garment_history_previous", disabled=page == 0,
                                on_click=lambda: setattr(state, "garment_history_page", max(0, state.get("garment_history_page", 0) - 1)))
                pager[1].caption(f"Page {page + 1} of {page_count}")
                pager[2].button("Next", key="garment_history_next", disabled=page + 1 >= page_count,
                                on_click=lambda: setattr(state, "garment_history_page", state.get("garment_history_page", 0) + 1))
                records = list(db.scalars(select(Inspection).options(
                    selectinload(Inspection.garment_evidence), selectinload(Inspection.measurements)
                ).where(Inspection.inspection_session_id == current.id)
                    .order_by(Inspection.inspection_datetime).offset(page * page_size).limit(page_size)))
                st.dataframe([{"Inspection ID": row.inspection_number,
                               "Category": row.garment_evidence.category if row.garment_evidence else "—",
                               "Size": row.garment_evidence.declared_size if row.garment_evidence else "—",
                               "Standard": (f"{row.garment_evidence.snapshot['chart']['code']} · SIMULATED RESULT"
                                           if row.garment_evidence and row.garment_evidence.snapshot.get("measurement_mode") == "SIMULATION"
                                           else f"{row.garment_evidence.snapshot['chart']['code']} · QUICK TEST · NOT MANUFACTURER APPROVED"
                                           if row.garment_evidence.snapshot["chart"].get("standard_mode") == "OPERATOR_DEFINED"
                                           else f"{row.garment_evidence.snapshot['chart']['code']} v{row.garment_evidence.snapshot['chart']['version']}"),
                               "Status": (f"SIMULATED {row.overall_status}"
                                          if row.garment_evidence and row.garment_evidence.snapshot.get("measurement_mode") == "SIMULATION"
                                          else f"TEST {row.overall_status}"
                                          if row.garment_evidence and row.garment_evidence.snapshot["chart"].get("standard_mode") == "OPERATOR_DEFINED"
                                          else row.overall_status),
                               "Mode": "SIMULATION" if row.garment_evidence and row.garment_evidence.snapshot.get("measurement_mode") == "SIMULATION" else "REAL",
                               "Timestamp": row.inspection_datetime} for row in records], hide_index=True, use_container_width=True)
                st.caption("History lists saved inspection records. Processing attempts that were never saved do not receive an inspection ID and are not counted here.")
                standard_ids = db.scalars(select(GarmentInspectionEvidence.chart_id).join(
                    Inspection, Inspection.id == GarmentInspectionEvidence.inspection_id).where(
                        Inspection.inspection_session_id == current.id).distinct())
                versions = sorted({_chart_label(db.get(GarmentChart, chart_id)) for chart_id in standard_ids})
                st.caption("Standards used: " + (", ".join(versions) if versions else "None"))
                if records:
                    record_map = {row.id: row for row in records}
                    selected_id = st.selectbox("Inspect saved measurement history", list(record_map),
                                               format_func=lambda key: record_map[key].inspection_number,
                                               key="garment_history_inspection")
                    selected_record = record_map[selected_id]
                    evidence_snapshot = selected_record.garment_evidence.snapshot
                    calibration_state = str(evidence_snapshot.get("calibration_verification", ""))
                    pom_evidence = evidence_snapshot.get("measurements", {})
                    def history_reason(item):
                        if item.actual_cm is not None:
                            return item.quality_notes or ""
                        if any(token in calibration_state.upper() for token in ("UNCALIBRATED", "NO ELIGIBLE SCALE")):
                            return "No eligible physical calibration for this image; centimetres are unavailable."
                        saved_reason = pom_evidence.get(item.dimension_name, {}).get("reason")
                        if saved_reason and saved_reason != "Review the proposed points or enter them manually.":
                            return saved_reason
                        return item.quality_notes or "Required measurement points were unavailable or not reviewed."
                    st.dataframe([{"Dimension": item.dimension_name, "Measured (cm)": item.actual_cm,
                                   "Target (cm)": item.expected_cm,
                                   "Allowed minimum (cm)": item.lower_limit_cm,
                                   "Allowed maximum (cm)": item.upper_limit_cm,
                                   "Result": item.status, "Reason": history_reason(item)}
                                  for item in selected_record.measurements], hide_index=True, use_container_width=True)
                    for label, stored_path in (("Saved garment image", selected_record.original_image_path),
                                               ("Annotated measurement overlay", selected_record.annotated_image_path)):
                        if stored_path:
                            image_path = PROJECT_ROOT / stored_path
                            if image_path.is_file():
                                st.image(str(image_path), caption=label, use_container_width=True)
                    try:
                        pdf_path = generate_inspection_pdf(selected_record)
                        st.download_button("Download Individual Inspection PDF", pdf_path.read_bytes(),
                                           f"{selected_record.inspection_number}.pdf", "application/pdf")
                    except (OSError, ValueError, LayoutError) as exc:
                        st.warning(f"Saved inspection PDF is unavailable: {exc}")
            if current.status == "ACTIVE" and st.button("Finish Session", key="garment_finish_session", disabled=not total):
                from core.inspection_sessions import finish_session
                finish_session(db, current)
                state.garment_review = None
                state.garment_clear_upload = True
                state.demo_clear_upload = True
                state.real_clear_upload = True
                state.capture_generation = state.get("capture_generation", 0) + 1
                state.garment_reset_pending = True
                st.rerun()
            if current.status == "FINISHED" and st.button("Start Another Session", key="garment_new_after_finish"):
                state.pop("garment_session_id", None)
                state.pop("garment_active_chart_id", None)
                state.garment_show_history = False
                state.garment_review = None
                state.garment_clear_upload = True
                state.demo_clear_upload = True
                state.real_clear_upload = True
                state.garment_reset_pending = True
                st.rerun()
            return
        active_sessions = list(db.scalars(select(InspectionSession).where(InspectionSession.status == "ACTIVE")
                                          .order_by(InspectionSession.updated_at.desc())))
        if active_sessions:
            choices = {item.id: item for item in active_sessions}
            selected = st.selectbox("Resume inspection session", list(choices), key="garment_resume_id",
                                    format_func=lambda key: f"{choices[key].session_key} · {choices[key].name or 'Unnamed'}")
            if st.button("Resume Session"):
                state.garment_session_id = selected
                state.garment_active_chart_id = choices[selected].active_chart_id
                state.garment_review = None
                state.garment_clear_upload = True
                state.garment_reset_pending = True
                st.rerun()
        charts = list(db.scalars(select(GarmentChart).order_by(GarmentChart.effective_date.desc(), GarmentChart.id.desc())))
        charts = [item for item in charts if eligible_entries(item)]
        if not charts:
            st.info("Approve a shirt or trouser standard to begin an inspection session.")
            return
        mapping = {item.id: item for item in charts}
        with st.form("garment_start_session"):
            chart_id = st.selectbox("Approved active standard", list(mapping),
                                    format_func=lambda key: _chart_label(mapping[key]))
            name = st.text_input("Session name (optional)")
            batch = st.text_input("Batch number (optional)")
            operator = st.text_input("Operator (optional)")
            notes = st.text_area("Notes (optional)")
            submit = st.form_submit_button("Start Inspection Session")
        if submit:
            from core.inspection_sessions import start_session
            record = start_session(db, mapping[chart_id], name=name, batch_number=batch, operator_name=operator, notes=notes)
            state.garment_session_id = record.id
            state.garment_active_chart_id = record.active_chart_id
            state.garment_review = None
            st.rerun()


def _review_and_save(session, image, identity, source_type, chart, declared, entries,
                     outline, view, scale, work, category_method, model_review,
                     inspection_session_id=None, session_batch=None, session_operator=None):
    if work["saved_id"]:
        from database.repositories import InspectionRepository
        saved = InspectionRepository(session).get(work["saved_id"])
        if saved:
            quick = bool(saved.garment_evidence and saved.garment_evidence.snapshot.get("chart", {}).get("standard_mode") == "OPERATOR_DEFINED")
            simulated = bool(saved.garment_evidence and saved.garment_evidence.snapshot.get("measurement_mode") == "SIMULATION")
            label = f"SIMULATED {saved.overall_status}" if simulated else f"TEST {saved.overall_status}" if quick else saved.overall_status
            st.success(f"Saved {saved.inspection_number} · {label}")
            try:
                pdf_path = generate_inspection_pdf(saved)
                st.download_button("Download garment inspection PDF", pdf_path.read_bytes(),
                                   f"{saved.inspection_number}.pdf", "application/pdf")
            except (OSError, ValueError, LayoutError) as exc:
                st.warning(f"Inspection saved. PDF generation failed: {exc}")
        if st.button("Add Next Garment"):
            st.session_state.garment_clear_upload = True
            st.session_state.capture_generation = st.session_state.get("capture_generation", 0) + 1
            st.session_state.garment_reset_pending = True
            st.rerun()
        return
    st.subheader("Review points of measurement")
    for warning in work["warnings"]:
        st.warning(warning)
    proposals, reviews = work["proposals"], work["reviews"]
    active = [name for name in chart.protocol if PROTOCOLS[chart.category][name].view in (None, view)]
    decision, match, evidence = evaluate_garment(chart, declared, outline, view, scale, proposals, reviews,
                                                flat_confirmed=True, entries=entries, model_review=model_review)
    controls = st.columns(3)
    name = controls[0].selectbox("Point of measurement", [None, *active], key="garment_mark_focus",
                                 format_func=lambda v: v.replace("_", " ").title() if v else "All paths")
    layers = controls[1].selectbox("Overlay layers", ["All", "Proposed", "Reviewed"], key="garment_mark_layer")
    detail = controls[2].selectbox("Image detail", ["Fit", "Large"], key="garment_mark_image_size")
    overlay = garment_overlay(outline, chart.category, decision, evidence, scale, named=work["named"],
                              focus=name, legend_visible=False, layers=layers)
    manual = False
    if name:
        pom = PROTOCOLS[chart.category][name]
        settings = chart.protocol[name]
        proposal = proposals.get(name)
        st.write(pom.instruction)
        st.caption(f"{'Required' if settings['required'] else 'Optional'}"
                   + (f" · Offset {settings['offset_cm']:g} cm" if pom.offset else ""))
        if proposal:
            issue = proposal_review_issue(name, pom, proposal)
            if issue:
                st.caption(issue)
                if not pom.path and not pom.offset and proposal.points:
                    verified = st.checkbox(
                        "I checked every proposed endpoint against the garment and this measurement protocol.",
                        key=f"garment_mark_verify_{name}")
                    if st.button("Use verified proposed points", key=f"garment_mark_verify_apply_{name}",
                                 disabled=not verified):
                        _review_event(work, name, Review("MANUAL", proposal.points))
            elif st.button("Accept proposed points", key=f"garment_mark_auto_{name}"):
                _review_event(work, name, Review("AUTO"))
        if st.button("Mark unavailable", key=f"garment_mark_missing_{name}"):
            _review_event(work, name, Review("UNAVAILABLE"))
        manual = st.checkbox("Mark points manually", key=f"garment_mark_manual_{name}")
    if manual:
        seam_confirmed = False
        if pom.path:
            count = st.number_input("Points along seam", min_value=3, max_value=30, value=5,
                                    key=f"garment_mark_count_{name}")
            instruction = f"Trace from {pom.endpoints[0]} to {pom.endpoints[1]} along the visible sewn seam."
            seam_confirmed = st.checkbox("I can see the sewn seam and traced it along its full length.",
                                        key=f"garment_mark_seam_{name}")
        elif pom.offset:
            count = 3
            offset = settings["offset_cm"]
            pixels = scale.pixels_per_cm
            shift = f" ({offset * pixels:.1f} px)" if pixels is not None else ""
            instruction = (f"Mark {OFFSET_REFERENCES[name]} first, then mark both endpoints "
                           f"{offset:g} cm{shift} {'above' if name == 'body_waist_width' else 'below'} that point.")
        else:
            count = 2
            instruction = f"Mark {pom.endpoints[0]}, then {pom.endpoints[1]}."
        points = collect_points(overlay, f"garment_mark_points_{name}", int(count), instruction,
                                inline_coordinates=True, max_width=1400 if detail == "Large" else 860)
        if st.button("Apply manual points", key=f"garment_mark_apply_{name}",
                     disabled=len(points) != count or (pom.path and not seam_confirmed)):
            _review_event(work, name, Review("MANUAL", tuple(points[1:] if pom.offset else points),
                                             points[0] if pom.offset else None, seam_confirmed))
    elif detail == "Large":
        st.image(overlay[:, :, ::-1], caption="Garment landmarks and measurement paths", width=min(overlay.shape[1], 1400))
    else:
        show_bgr(overlay, "Garment landmarks and measurement paths")
    if name:
        row = evidence[name]
        landmarks = row["landmarks"] or row["proposed_landmarks"]
        present = {item["name"] for item in landmarks}
        st.caption("Endpoints · " + " · ".join(f"{point}: {'placed' if point in present else 'missing'}"
                                                  for point in PROTOCOLS[chart.category][name].endpoints))
    if work["named"]:
        with st.expander("Named model landmarks"):
            st.dataframe([{"Landmark": key, "X (px)": item.xy[0], "Y (px)": item.xy[1], "Score": item.score}
                          for key, item in work["named"].items()], hide_index=True, use_container_width=True)
    st.dataframe([
        {"Measurement": d.dimension_name.replace("_", " ").title(), "Expected": f"{d.target_cm:.2f} cm",
         "Pixels": (f"{evidence[d.dimension_name]['actual_px']:.1f} px"
                    if evidence[d.dimension_name]["actual_px"] is not None else "Unavailable"),
         "Actual": f"{d.actual_cm:.2f} cm" if d.actual_cm is not None else "Unavailable",
         "Tolerance": f"-{d.lower_tolerance_cm:.2f} / +{d.upper_tolerance_cm:.2f} cm",
         "Difference": f"{d.signed_deviation_cm:+.2f} cm" if d.signed_deviation_cm is not None else "—",
         "Status": d.status if d.actual_cm is not None else "UNAVAILABLE",
         "Landmark evidence": _landmark_evidence_label(d.dimension_name, proposals, reviews),
         "Reason / next step": evidence[d.dimension_name]["reason"] or d.quality_notes or ""}
        for d in decision.dimensions], hide_index=True, use_container_width=True)
    quick_test = chart.metadata_snapshot.get("standard_mode") == "OPERATOR_DEFINED"
    result_label = (f"SIMULATED {decision.overall_status}" if scale.simulated else
                    f"TEST {decision.overall_status}" if quick_test else decision.overall_status)
    st.write(f"Declared size **{declared.size}** · Inspection **{result_label}**")
    st.caption("QC compares these measurements with the selected declared-size standard. Size suggestion is informational only.")
    if quick_test:
        st.caption("Operator-defined quick-test standard · Not manufacturer approved · Not for production release.")
    if scale.simulated:
        st.caption("SIMULATION ONLY · The entered scale is assumed and this result is not physically verified or production approved.")
    st.write(f"Suggested size **{match.suggested_size or '—'}** · **{match.status}**")
    st.caption(match.reason)
    if match.ranking:
        with st.expander("Size ranking"):
            st.caption("Eligible sizes come first. Score is the mean absolute deviation divided by the applicable tolerance. For a zero tolerance the target is the divisor.")
            st.dataframe(match.ranking, hide_index=True, use_container_width=True)
    with st.form("garment_save"):
        operator = st.text_input("Inspection operator", value=session_operator or "")
        batch = st.text_input("Garment batch (optional)", value=session_batch or "")
        save = st.form_submit_button("Review and Save", type="primary")
    if not save:
        return
    captured = st.session_state.get("capture_timestamp")
    try:
        record = save_garment(
            session, chart=chart, declared=declared, original=image, outline=outline, view=view, scale=scale,
            proposals=proposals, reviews=reviews, flat_confirmed=True, operator=operator.strip() or "Operator", batch=batch,
            source=identity[0] or "frame", camera_id=identity[1], source_type=source_type,
            captured_at=datetime.fromtimestamp(captured, timezone.utc) if captured else None,
            request_id=work["request_id"], corrections=work["events"],
            category_method=category_method, warnings=work["warnings"], model_review=model_review,
            inspection_session_id=inspection_session_id)
    except (ValueError, RepositoryError, OSError, IntegrityError, VisionError) as exc:
        st.error(str(exc))
        return
    work["saved_id"] = record.id
    st.rerun()


def _landmark_evidence_label(name, proposals, reviews):
    proposal = proposals.get(name)
    review = reviews.get(name)
    if review and review.method == "MANUAL":
        return "OPERATOR CONFIRMED · MANUAL POINTS"
    if review and review.method == "AUTO" and proposal:
        kind = "MODEL DETECTION" if proposal.evidence not in {"CONTOUR", "NAMED_ANCHOR_AND_MASK"} else "GEOMETRIC PROPOSAL"
        return f"OPERATOR CONFIRMED · {kind}"
    if review and review.method == "UNAVAILABLE":
        return "OPERATOR MARKED UNAVAILABLE"
    if proposal:
        return "MODEL DETECTION · REVIEW REQUIRED" if proposal.evidence not in {"CONTOUR", "NAMED_ANCHOR_AND_MASK"} else "GEOMETRIC PROPOSAL · REVIEW REQUIRED"
    return "UNAVAILABLE"


def _review_event(work, name, review):
    previous = work["reviews"].get(name)
    work["events"].append({"dimension": name, "at": datetime.now(timezone.utc).isoformat(),
                           "previous": asdict(previous) if previous else None, "new": asdict(review)})
    work["reviews"][name] = review
    st.rerun()


def render_garment_analytics(session, start, end):
    st.subheader("Garment inspection analytics")
    query = select(Inspection.id, Inspection.batch_number, Inspection.overall_status, GarmentInspectionEvidence).join(
        GarmentInspectionEvidence, Inspection.id == GarmentInspectionEvidence.inspection_id).where(
        Inspection.inspection_datetime.between(start, end))
    records = list(session.execute(query))
    if not records:
        st.caption("No garment inspections in this date range.")
        return
    batches = sorted({row.batch_number for row in records if row.batch_number})
    batch = st.selectbox("Garment batch filter", [None, *batches], format_func=lambda v: v or "All batches")
    if batch is not None:
        records = [row for row in records if row.batch_number == batch]
    category_counts = defaultdict(Counter)
    size_counts = defaultdict(Counter)
    corrected = missing = 0
    ids = []
    for inspection_id, _, status, garment in records:
        ids.append(inspection_id)
        category_counts[garment.category][status] += 1
        chart = garment.snapshot["chart"]
        size_counts[(garment.category, f"{chart['code']} v{chart['version']} (#{garment.chart_id})",
                     garment.declared_size)][status] += 1
        poms = garment.snapshot["measurements"].values()
        corrected += any(event["new"]["method"] == "MANUAL" and (
            garment.snapshot["measurements"][event["dimension"]]["proposed_landmarks"] or event["previous"])
                         for event in garment.snapshot["corrections"])
        missing += any(item["required"] and item["status"] in {"MISSING", "WITHHELD", "UNREVIEWED", "INVALID"}
                       for item in poms)
    total = len(records)
    incomplete = sum(counts["INCOMPLETE"] for counts in category_counts.values())
    for column, label, count in zip(st.columns(3),
                                    ("Manually corrected", "Required landmarks missing", "Inconclusive"),
                                    (corrected, missing, incomplete)):
        column.metric(label, f"{100 * count / total:.1f}%", help=f"{count} of {total} garment inspections")

    def rates(counter):
        count = counter.total()
        return {"Count": count, "Pass rate (%)": round(100 * counter["PASS"] / count, 1),
                "Fail rate (%)": round(100 * counter["FAIL"] / count, 1), "Incomplete": counter["INCOMPLETE"]}

    st.dataframe([{"Category": category, **rates(counts)} for category, counts in sorted(category_counts.items())],
                 hide_index=True, use_container_width=True)
    st.dataframe([{"Category": category, "Chart": chart, "Declared size": size, **rates(counts)}
                  for (category, chart, size), counts in sorted(size_counts.items())],
                 hide_index=True, use_container_width=True)
    dimensions = defaultdict(list)
    measurement_query = select(InspectionMeasurement).join(
        Inspection, Inspection.id == InspectionMeasurement.inspection_id).join(
        GarmentInspectionEvidence, Inspection.id == GarmentInspectionEvidence.inspection_id).where(
        Inspection.inspection_datetime.between(start, end))
    if batch is not None:
        measurement_query = measurement_query.where(Inspection.batch_number == batch)
    for measurement in session.scalars(measurement_query):
        dimensions[measurement.dimension_name].append(measurement)
    rows = []
    for name, items in dimensions.items():
        deviations = [item.signed_deviation_cm for item in items if item.signed_deviation_cm is not None]
        rows.append({"POM": name, "Failures": sum(item.status == "FAIL" for item in items),
                     "Unavailable": sum(item.status == "UNAVAILABLE" for item in items),
                     "Mean signed deviation (cm)": sum(deviations) / len(deviations) if deviations else None,
                     "Mean absolute deviation (cm)": sum(map(abs, deviations)) / len(deviations) if deviations else None})
    st.dataframe(sorted(rows, key=lambda row: (-row["Failures"], row["POM"])),
                 hide_index=True, use_container_width=True)

"""Inspection orchestration service integrating Day 1 vision engine with Day 2 database and decisions."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from sqlalchemy.orm import Session

from config.settings import PROJECT_ROOT
from core.decision_engine import InspectionDecision, evaluate_inspection, match_dimension_key
from core.image_processing import write_png
from core.inspection_overlay import render_inspection_overlay
from core.measurement_models import CalibrationProfile, InspectionBundle, Measurement, SegmentationParams
from core.pipeline import inspect_frame
from core.reporting import generate_inspection_pdf
from database.models import Inspection, MeasurementSpecification
from database.repositories import CalibrationRepository, InspectionRepository

logger = logging.getLogger(__name__)


def execute_and_record_inspection(
    session: Session,
    captured_image: np.ndarray,
    specification: MeasurementSpecification,
    calibration: CalibrationProfile | None,
    segmentation_params: SegmentationParams,
    operator_name: str,
    source_name: str = "frame",
    camera_id: str | None = None,
    calibration_db_id: int | None = None,
    station_id: int | None = None,
    station_calibration_profile_id: int | None = None,
    batch_number: str | None = None,
    production_order: str | None = None,
    work_order: str | None = None,
    production_line: str | None = None,
    comments: str | None = None,
    manual_measurements: dict[str, Measurement] | None = None,
    operator_adjusted_values: dict[str, float] | None = None,
    source_type: str = "image_upload",
    captured_at: datetime | None = None,
    reference_image: np.ndarray | None = None,
) -> tuple[Inspection, InspectionDecision, InspectionBundle, np.ndarray, Path]:
    """Execute complete 11-step inspection workflow from image capture to database record and PDF."""

    if captured_image is None or captured_image.size == 0:
        raise ValueError("Cannot inspect an empty image frame.")
    if specification.garment_chart_entry is not None:
        raise ValueError("Use Garment inspection for specifications with garment protocols.")

    # A calibrated decision must point to an immutable persisted evidence row.
    # Persisting here is transactionally part of the upcoming inspection commit.
    if calibration and calibration.valid and calibration_db_id is None:
        profile_row = CalibrationRepository(session).save_record(
            method=calibration.method,
            calibration_data=calibration.to_dict(),
            reference_dimensions={"width_cm": calibration.reference_width_cm,
                                  "height_cm": calibration.reference_height_cm,
                                  "length_cm": calibration.reference_length_cm},
            pixels_per_cm=calibration.pixels_per_cm,
            camera_id=camera_id or calibration.camera_id,
            validation_status="VALID",
        )
        calibration_db_id = profile_row.id
    elif calibration and calibration.valid and calibration_db_id is not None:
        from database.models import CalibrationProfileRecord
        saved_calibration = session.get(CalibrationProfileRecord, calibration_db_id)
        if saved_calibration is None or saved_calibration.validation_status != "VALID":
            raise ValueError("The selected calibration evidence record is missing or not validated.")

    started_at = time.perf_counter()
    # 1. Day 1 Vision Pipeline execution
    working_image, bundle = inspect_frame(
        captured_image,
        segmentation_params,
        calibration,
        source_name=source_name,
        camera_id=camera_id,
    )

    if not bundle.segmentation.measurement_allowed:
        raise ValueError(f"Inspection not saved because segmentation was not accepted: {bundle.segmentation.message}")

    # 2. Extract measurements and landmark coordinates from Day 1 bundle
    actual_measurements: dict[str, float | None] = {}
    dimension_sources: dict[str, str] = {}
    dimension_points: dict[str, list[tuple[float, float]]] = {}

    # Geometry planar descriptors
    if bundle.geometry is not None:
        actual_measurements["overall_length"] = bundle.geometry.rotated_length_cm
        actual_measurements["overall_width"] = bundle.geometry.rotated_width_cm
        actual_measurements["area_cm2"] = bundle.geometry.area_cm2
        actual_measurements["perimeter"] = bundle.geometry.perimeter_cm
        actual_measurements["diameter"] = bundle.geometry.descriptors.equivalent_diameter_cm
        for k in ["overall_length", "overall_width", "area_cm2", "perimeter", "diameter"]:
            dimension_sources[k] = "GEOMETRY"

    # Garment estimated landmarks
    product_category = specification.product_variant.product.category.strip().lower()
    garment_dimensions_allowed = product_category in {"sportswear", "garment"}
    for g_meas in (bundle.garment if garment_dimensions_allowed else []):
        actual_measurements[g_meas.name] = g_meas.value_cm
        dimension_sources[g_meas.name] = g_meas.method
        if g_meas.points:
            dimension_points[g_meas.name] = g_meas.points
            dimension_points[g_meas.label] = g_meas.points

    # Manual measurements from operator endpoints
    if manual_measurements and garment_dimensions_allowed:
        for m_name, m_val in manual_measurements.items():
            if m_val.value_cm is not None:
                actual_measurements[m_name] = m_val.value_cm
                dimension_sources[m_name] = "MANUAL"
                if m_val.points:
                    dimension_points[m_name] = m_val.points

    # Operator manual numeric adjustments (e.g. from physical tape review)
    if operator_adjusted_values:
        for adj_name, adj_cm in operator_adjusted_values.items():
            actual_measurements[adj_name] = adj_cm
            dimension_sources[adj_name] = "OPERATOR_REVIEW"

    # Map points for spec dimension names as well
    avail_keys = list(actual_measurements.keys())
    for dim in specification.dimensions:
        matched = match_dimension_key(dim.dimension_name, avail_keys)
        if matched and matched in dimension_points:
            dimension_points[dim.dimension_name] = dimension_points[matched]

    shape_overlay = None
    shape_diff = None
    shape_metrics = None
    if reference_image is not None:
        from core.reference_comparison import compare_reference_shapes
        comparison = compare_reference_shapes(reference_image, working_image, params=segmentation_params)
        shape_overlay, shape_diff = comparison.overlay_bgr, comparison.difference_bgr
        shape_metrics = {"iou": comparison.iou, "mean_contour_distance_px": comparison.mean_contour_distance_px,
                         "length_ratio": comparison.length_ratio, "width_ratio": comparison.width_ratio,
                         "length_warning": comparison.length_warning, "width_warning": comparison.width_warning,
                         "alignment_warning": comparison.alignment_warning}
        if comparison.length_warning or comparison.width_warning or comparison.alignment_warning:
            bundle.warnings.append("Registered shape comparison exceeded a configured image-space length/width/alignment tolerance; inspect overlay manually.")

    # 3. Decision Engine: Tolerance evaluation against specification
    calibrated_flag = bool(calibration and calibration.valid)
    decision = evaluate_inspection(
        specification.dimensions,
        actual_measurements,
        calibrated=calibrated_flag,
        measurement_sources=dimension_sources,
    )

    if not calibrated_flag and any(d.status == "FAIL" for d in decision.dimensions):
        # Without a valid scale even a pixel-derived value cannot establish a
        # dimensional failure. The decision engine already marks these unavailable.
        raise ValueError("Uncalibrated frame produced an invalid dimensional decision; inspection refused.")

    # 4. Generate unique inspection number
    insp_repo = InspectionRepository(session)
    inspection_number = insp_repo.generate_inspection_number()

    # 5. Render Quality Inspection Overlay
    product_label = (
        f"{specification.product_variant.product.product_name} "
        f"({specification.product_variant.size})"
    )
    annotated_bgr = render_inspection_overlay(
        image=working_image,
        decision=decision,
        dimension_points=dimension_points,
        calibration=calibration,
        contour=bundle.segmentation.contour,
        inspection_number=inspection_number,
        product_label=product_label,
    )

    # 6. Store original and annotated image files to organized local disk
    today_folder = datetime.now(timezone.utc).strftime("%Y%m%d")
    images_dir = PROJECT_ROOT / "data" / "inspections" / today_folder
    images_dir.mkdir(parents=True, exist_ok=True)

    orig_filename = f"{inspection_number}_original.png"
    annotated_filename = f"{inspection_number}_annotated.png"

    orig_full_path = images_dir / orig_filename
    annotated_full_path = images_dir / annotated_filename

    write_png(captured_image, orig_full_path)
    write_png(annotated_bgr, annotated_full_path)
    if shape_overlay is not None and shape_diff is not None:
        write_png(shape_overlay, images_dir / f"{inspection_number}_shape_overlay.png")
        write_png(shape_diff, images_dir / f"{inspection_number}_shape_difference.png")

    # Store safe relative paths in database
    orig_rel_path = f"data/inspections/{today_folder}/{orig_filename}"
    annotated_rel_path = f"data/inspections/{today_folder}/{annotated_filename}"

    # 7. Quality notes compilation
    diag_notes = []
    if not bundle.segmentation.accuracy_claim:
        diag_notes.append(f"Segmentation notice: {bundle.segmentation.message}")
    if calibration and calibration.valid:
        diag_notes.append(f"Calibration: DB profile #{calibration_db_id}; {calibration.method} ({calibration.pixels_per_cm:.2f} px/cm); validated {calibration.timestamp}")
    else:
        diag_notes.append("Uncalibrated: dimensional pass refused.")
    if shape_metrics is not None:
        diag_notes.append("Registered 2D reference shape metrics (pixel/raster comparison only): " + str(shape_metrics))
    quality_summary = " | ".join(diag_notes)

    # 8. Transactionally persist Inspection and Measurements
    measurements_data = [d.to_dict() for d in decision.dimensions]
    inspection_record = insp_repo.create(
        product_variant_id=specification.product_variant_id,
        specification_id=specification.id,
        overall_status=decision.overall_status,
        operator_name=operator_name or "Operator",
        inspection_number=inspection_number,
        camera_id=camera_id,
        calibration_id=calibration_db_id,
        station_id=station_id,
        station_calibration_profile_id=station_calibration_profile_id,
        batch_number=batch_number,
        production_order=production_order,
        work_order=work_order,
        production_line=production_line,
        compliance_score=decision.compliance_score,
        original_image_path=orig_rel_path,
        annotated_image_path=annotated_rel_path,
        comments=comments,
        quality_notes=quality_summary,
        measurements=measurements_data,
        source_type=source_type,
        captured_at=captured_at or datetime.now(timezone.utc),
        processing_seconds=time.perf_counter() - started_at,
    )
    session.commit()

    # 9. Generate audit PDF report
    pdf_path = generate_inspection_pdf(inspection_record)

    logger.info(
        "Inspection %s saved: status=%s, compliance=%.1f%%, pdf=%s",
        inspection_number,
        decision.overall_status,
        decision.compliance_score,
        pdf_path.name,
    )

    return inspection_record, decision, bundle, annotated_bgr, pdf_path

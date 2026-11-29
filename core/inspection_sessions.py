"""Durable session operations for sequential garment inspections."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4
from collections.abc import MutableMapping

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from core.garment_charts import eligible_entries
from database.models import GarmentChart, Inspection, InspectionSession


def _eligible_chart(session: Session, chart: GarmentChart) -> GarmentChart:
    """Reload and independently verify a selectable, approved production standard."""
    if chart is None or not chart.id:
        raise ValueError("Choose an approved standard before starting a session.")
    persisted = session.get(GarmentChart, chart.id)
    if persisted is None or not eligible_entries(persisted):
        raise ValueError("This standard is not currently eligible: it must be effective, active and have approved size entries.")
    return persisted


def reset_garment_transients(state: MutableMapping) -> None:
    """Clear image/manual state while preserving session and verified station setup."""
    for key in ("captured_bgr", "working_bgr", "garment_outline_cache", "garment_analyzed_frame",
                "calibration", "manual_measurements", "garment_review", "garment_auto_result", "capture_timestamp",
                "source_name", "camera_id", "capture_source_type", "calibration_source_type",
                "manual_calibration_frame"):
        state.pop(key, None)
    for key in ("manual_two_point_length_cm", "manual_rectangle_width_cm", "manual_rectangle_height_cm",
                "manual_grid_spacing_cm", "manual_aruco_size_cm"):
        state[key] = 0.0
    state["manual_two_point_length_confirmed"] = False
    state["manual_two_point_exclude_reference"] = True
    state.pop("manual_reference_input_frame", None)
    # Calibration landmarks and picker widget generations belong to one image.
    for picker in ("two_point", "rectangle", "station_calibration_corners"):
        state[f"{picker}_points"] = []
        state[f"{picker}_last_click"] = None
        state[f"{picker}_generation"] = int(state.get(f"{picker}_generation", 0)) + 1
    for key in list(state):
        if not key.startswith("garment_mark_"):
            continue
        # Reset widget-backed review keys before the next image is rendered.
        # Keeping their keys alive for this rerun avoids stale Streamlit widget
        # references while ensuring no points or confirmations carry forward.
        if key in {"garment_mark_focus"}:
            state[key] = None
        elif key == "garment_mark_layer":
            state[key] = "All"
        elif key == "garment_mark_image_size":
            state[key] = "Fit"
        elif key.endswith("_points"):
            state[key] = []
        elif key.endswith("_last_click"):
            state[key] = None
        elif key.endswith(("_tx", "_ty")):
            state[key] = 0.0
        elif "_count_" in key:
            state[key] = 5
        elif any(token in key for token in ("_apply_", "_missing_", "_auto_", "_clear", "_add_typed")):
            state.pop(key, None)
        elif key.startswith(("garment_mark_manual_", "garment_mark_verify_", "garment_mark_seam_")):
            state[key] = False
        else:
            state.pop(key, None)


def start_session(session: Session, chart: GarmentChart, *, name="", batch_number="", operator_name="", notes="") -> InspectionSession:
    chart = _eligible_chart(session, chart)
    record = InspectionSession(session_key=f"SES-{uuid4().hex.upper()}", active_chart_id=chart.id,
                              name=name.strip() or None, batch_number=batch_number.strip() or None,
                              operator_name=operator_name.strip() or None, notes=notes.strip() or None)
    session.add(record)
    session.commit()
    return record


def resume_session(session: Session, session_id: int) -> InspectionSession | None:
    return session.scalar(select(InspectionSession).options(
        selectinload(InspectionSession.active_chart), selectinload(InspectionSession.inspections)
    ).where(InspectionSession.id == session_id))


def change_standard(session: Session, record: InspectionSession, chart: GarmentChart) -> None:
    if record.status != "ACTIVE":
        raise ValueError("A finished session cannot change its active standard.")
    chart = _eligible_chart(session, chart)
    if chart.category != record.active_chart.category and record.inspections:
        # Mixed standard versions/categories are allowed, but remain explicit and historized.
        pass
    record.active_chart_id = chart.id
    record.updated_at = datetime.now(timezone.utc)
    session.commit()


def finish_session(session: Session, record: InspectionSession) -> None:
    if not record.inspections:
        raise ValueError("Save or attempt at least one garment before finishing this session.")
    record.status = "FINISHED"
    record.finished_at = datetime.now(timezone.utc)
    session.commit()


def session_summary(session: Session, record: InspectionSession) -> dict:
    inspections = list(session.scalars(select(Inspection).options(
        selectinload(Inspection.garment_evidence), selectinload(Inspection.measurements)
    ).where(
        Inspection.inspection_session_id == record.id).order_by(Inspection.inspection_datetime)))
    counts = {status: sum(row.overall_status == status for row in inspections)
              for status in ("PASS", "FAIL", "INCOMPLETE")}
    versions = sorted({(row.garment_evidence.snapshot["chart"]["code"],
                        row.garment_evidence.snapshot["chart"]["version"])
                       for row in inspections if row.garment_evidence})
    return {"total": len(inspections), **counts,
            "inspection_ids": [row.inspection_number for row in inspections],
            "standard_versions": versions, "inspections": inspections}

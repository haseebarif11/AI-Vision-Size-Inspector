"""Review and persist calibrated garment evidence with the existing inspection records."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from uuid import UUID

import cv2
import numpy as np

from config.settings import PROJECT_ROOT
from core.calibration_provenance import station_frame_compatible
from core.decision_engine import evaluate_inspection
from core.garment_charts import eligible_entries, suggest_size
from core.garment_protocol import PROTOCOLS
from core.calibration_target import TARGET_SOURCE
from core.garment_vision import Outline, Proposal, measure_path, path_issue
from core.image_processing import encode_png
from core.measurement_models import CalibrationProfile
from database.models import GarmentInspectionEvidence, InspectionStation
from database.repositories import CalibrationRepository, InspectionRepository, StationRepository


@dataclass(frozen=True)
class GarmentScale:
    profile: CalibrationProfile | None
    status: str
    reason: str
    station_id: int | None = None
    station_profile_id: int | None = None
    station_profile_version: int | None = None
    simulated: bool = False

    @property
    def pixels_per_cm(self):
        if self.profile is None or not self.profile.valid:
            return None
        scale = self.profile.pixels_per_cm
        return scale if scale is not None and math.isfinite(scale) and scale > 0 else None


def check_scale(session, profile, *, frame_size, camera_id, source_type, same_frame,
                reference_confirmed, station_id=None, station_profile_id=None):
    empty = GarmentScale(None, "NO ELIGIBLE SCALE", "Use a known physical reference in Calibrate or an eligible fixed station.")
    if not profile or not profile.valid or not same_frame:
        return empty
    scale = profile.pixels_per_cm
    if scale is None or not math.isfinite(scale) or scale <= 0:
        return empty
    if (profile.image_width, profile.image_height) != frame_size:
        return empty
    if profile.homography is not None:
        try:
            matrix = np.asarray(profile.homography, dtype=float)
        except (TypeError, ValueError):
            return empty
        if (matrix.shape != (3, 3) or not np.isfinite(matrix).all()
                or abs(np.linalg.det(matrix)) < 1e-12 or not profile.output_size
                or any(value < 2 for value in profile.output_size)):
            return empty
    if station_profile_id is not None:
        repo = StationRepository(session)
        station = session.get(InspectionStation, station_id) if station_id is not None else None
        if station is None or not station.active:
            return empty
        station_profile = repo.active_calibration(station_id, frame_size)
        if (station_profile is None
                or station_profile.id != station_profile_id or not station_frame_compatible(
                    station.source_identifier, camera_id, (station_profile.frame_width, station_profile.frame_height),
                    frame_size, source_type=source_type)):
            return GarmentScale(None, "NO ELIGIBLE SCALE", "The fixed-station profile is ineligible for this capture.")
        saved = json.loads(station_profile.calibration_data_json)
        if (saved.get("homography") != profile.homography or saved.get("pixels_per_cm") != scale
                or tuple(saved.get("output_size", ())) != profile.output_size):
            return empty
        return GarmentScale(profile, "PHYSICALLY VERIFIED FIXED STATION",
                            "Verified station profile is compatible with this source and frame.",
                            station_id, station_profile_id, station_profile.version)
    reference_fields = {
        "manual-two-point": ("two_point", [profile.reference_length_cm]),
        "known-rectangle": ("rectangle", [profile.reference_width_cm, profile.reference_height_cm]),
        "calibration-grid": ("grid", [profile.reference_width_cm, profile.reference_height_cm]),
        "aruco": ("aruco", [profile.reference_width_cm, profile.reference_height_cm]),
        TARGET_SOURCE: ("aruco", [profile.reference_width_cm, profile.reference_height_cm]),
    }
    evidence = reference_fields.get(profile.source)
    if (not evidence or profile.method != evidence[0] or not reference_confirmed
            or not all(value is not None and math.isfinite(value) and value > 0 for value in evidence[1])
            or (camera_id and profile.camera_id != camera_id)):
        return GarmentScale(None, "NO ELIGIBLE SCALE",
                            "Confirm a reference measured independently. For a printed marker, enter its measured size in Calibrate.")
    if profile.method != "two_point" and (profile.homography is None or not profile.perspective_corrected):
        return empty
    return GarmentScale(profile, "OPERATOR-SUPPLIED PHYSICAL REFERENCE",
                        "Geometry validated using the operator's independently measured reference.")


def simulated_garment_scale(pixels_per_cm: float, image_size: tuple[int, int], *,
                            timestamp: str | None = None) -> GarmentScale:
    """Create scale evidence for simulated images; it is never physical calibration."""
    try:
        scale = float(pixels_per_cm)
    except (TypeError, ValueError, OverflowError):
        scale = float("nan")
    if not math.isfinite(scale) or scale <= 0:
        return GarmentScale(None, "SIMULATION SCALE REQUIRED",
                            "Enter a finite positive simulated pixels-per-centimetre value.", simulated=True)
    width, height = int(image_size[0]), int(image_size[1])
    profile = CalibrationProfile(method="simulation", valid=True, pixels_per_cm=scale, homography=None,
        output_size=None, reference_width_cm=None, reference_height_cm=None, reference_length_cm=None,
        reference_points=[], timestamp=timestamp or datetime.now(timezone.utc).isoformat(), camera_id=None,
        source="simulation", validation_messages=["Simulated scale; not a physical reference."],
        image_width=width, image_height=height, perspective_corrected=False,
        notes="SIMULATED ONLY — not physically verified or production approved.")
    return GarmentScale(profile, "SIMULATED SCALE — NOT PHYSICALLY VERIFIED",
                        "Operator-entered simulated scale; not valid for production release.", simulated=True)


@dataclass(frozen=True)
class Review:
    method: str
    points: tuple = ()
    anchor: tuple | None = None
    seam_confirmed: bool = False


@dataclass(frozen=True)
class ModelReviewEvidence:
    category: str
    category_override_reason: str = ""
    landmarks: dict | None = None
    landmark_crop: tuple | None = None
    landmark_provider: str | None = None
    model_configuration: str | None = None


def proposal_review_issue(name, pom, proposal):
    if proposal.evidence == "AUTOMATIC_GEOMETRY":
        return None
    if pom.path:
        return "Trace and confirm the actual visible sewn seam. Outline guides cannot establish seam length."
    if proposal.evidence == "CONTOUR" and name.startswith("sleeve_length_"):
        return "Review required. Verify the visible shoulder seam and outer cuff, or mark both points manually."
    if proposal.evidence == "CONTOUR" and name in {
            "chest_width", "body_length", "neck_width",
            "upper_thigh_width", "knee_width"}:
        return "Use a named model landmark or mark the protocol reference manually. The contour is a guide."
    return None


def _manual_offset_issue(name, review, scale, settings, mask):
    if not review.anchor or scale.pixels_per_cm is None:
        return "Mark the protocol reference point and calibrate before measuring the offset."
    x, y = review.anchor
    if not (0 <= x < mask.shape[1] and 0 <= y < mask.shape[0] and mask[int(y), int(x)]):
        return "The offset reference point must be on the garment."
    direction = -1 if name == "body_waist_width" else 1
    expected_y = y + direction * settings["offset_cm"] * scale.pixels_per_cm
    if any(abs(expected_y - point[1]) > 2 for point in review.points):
        return "The endpoints must be on the approved offset row (within two image pixels)."
    return None


def _landmarks(pom, points, method, status, confidence=()):
    return [{"name": pom.endpoints[0] if i == 0 else (
                 pom.endpoints[1] if i == len(points) - 1 else f"seam_point_{i}"),
             "x": float(x), "y": float(y), "method": method, "review_status": status,
             "confidence": float(confidence[i]) if confidence and confidence[i] is not None else None}
            for i, (x, y) in enumerate(points)]


def evaluate_garment(chart, declared, outline: Outline, view, scale: GarmentScale, proposals,
                     reviews, *, flat_confirmed, entries, model_review: ModelReviewEvidence | None = None,
                     automatic_reasons: dict[str, str] | None = None, automatic_mode=False,
                     estimated_proposals: dict[str, Proposal] | None = None):
    if outline.mask is None or (not flat_confirmed and not automatic_mode):
        raise ValueError("A single accepted outline and a flat garment are required.")
    if view not in {"Front", "Back"} or declared not in entries:
        raise ValueError("Select the visible side and an eligible declared SKU.")
    if model_review is not None and model_review.category != chart.category:
        raise ValueError("The confirmed garment category must match the approved chart.")
    if outline.category and outline.category != chart.category:
        if model_review is None or not model_review.category_override_reason.strip():
            raise ValueError("Confirm the corrected garment category and record a reason for the conflicting prediction.")
    values, sources, evidence = {}, {}, {}
    for name, settings in chart.protocol.items():
        pom = PROTOCOLS[chart.category][name]
        proposal = proposals.get(name, Proposal(()))
        estimate = (estimated_proposals or proposals).get(name, proposal)
        review = reviews.get(name)
        visible = pom.view is None or pom.view == view
        status = ("UNAVAILABLE" if automatic_mode and not proposal.points and visible else
                  "UNREVIEWED" if proposal.points and visible else "MISSING")
        reason = ((automatic_reasons or {}).get(name) or "Automatic geometry was not eligible for this POM.") if visible else f"{pom.view} view required."
        points, source, value, scores = (), "UNAVAILABLE", None, ()
        if automatic_mode and visible and proposal.evidence == "AUTOMATIC_GEOMETRY" and proposal.points:
            issue = path_issue(proposal.points, pom, outline.mask)
            if issue:
                status, reason = "INVALID", issue
            else:
                points, scores = proposal.points, proposal.confidence
                source, status = "AUTO", "AUTO_ELIGIBLE"
                value = measure_path(points, scale.pixels_per_cm,
                                     circumference=settings["basis"] == "double_flat")
                reason = "" if value is not None else (
                    scale.reason or "Physical calibration required for centimetre measurements.")
        elif review and visible:
            if review.method == "AUTO" and proposal.points:
                issue = proposal_review_issue(name, pom, proposal)
                if issue:
                    status, reason = "WITHHELD", issue
                else:
                    points, scores = proposal.points, proposal.confidence
                    status = "CONFIRMED"
            elif review.method == "MANUAL":
                if pom.path and not review.seam_confirmed:
                    status, reason = "WITHHELD", proposal_review_issue(name, pom, proposal)
                else:
                    points = review.points
                    status = "CORRECTED" if proposal.points else "MANUALLY MARKED"
            elif review.method == "UNAVAILABLE":
                status, reason = "WITHHELD", "Operator marked this POM unavailable."
            if points:
                issue = path_issue(points, pom, outline.mask)
                if not issue and pom.offset and review.method == "MANUAL":
                    issue = _manual_offset_issue(name, review, scale, settings, outline.mask)
                if (not issue and pom.offset and review.method == "AUTO"
                        and proposal.evidence not in {"CONTOUR", "AUTOMATIC_GEOMETRY"}):
                    issue = _manual_offset_issue(name, Review("AUTO", points, proposal.reference), scale, settings,
                                                 outline.mask)
                if issue:
                    status, reason = "INVALID", issue
                else:
                    value = measure_path(points, scale.pixels_per_cm, circumference=settings["basis"] == "double_flat")
                    source = review.method
                    reason = scale.reason if value is None else ""
        elif not scale.pixels_per_cm and visible:
            reason = scale.reason or "A valid physical or simulated scale is required."
        values[name] = value
        sources[name] = source
        evidence[name] = {
            "instruction": pom.instruction, "path": pom.path, "view_required": pom.view,
            **settings, "unit": "cm", "actual_cm": value, "status": status, "reason": reason,
            "actual_px": measure_path(points, 1.0, circumference=settings["basis"] == "double_flat")
            if points and source != "UNAVAILABLE" else None,
            "proposed_px": measure_path(estimate.points, 1.0, circumference=settings["basis"] == "double_flat")
            if estimate.points else None,
            "proposal_provider": estimate.provider if estimate.points else None,
            "proposal_evidence": estimate.evidence if estimate.points else None,
            "accepted_evidence": ("MANUAL_VISIBLE_SEAM" if pom.path else ("MANUAL_POINTS" if source == "MANUAL"
                                  else proposal.evidence)) if source != "UNAVAILABLE" else None,
            "proposed_landmarks": _landmarks(pom, estimate.points, "AUTO", "PROPOSED", estimate.confidence),
            "outline_guide_landmarks": {key: list(point) for key, point in estimate.guide_landmarks},
            "landmarks": _landmarks(pom, points, source, status, scores) if points else [],
            "manual_offset_reference": ({"x": review.anchor[0], "y": review.anchor[1], "method": "MANUAL",
                                         "review_status": status, "confidence": None,
                                         "name": f"{name}_offset_reference"} if review and review.anchor else None),
        }
    calibrated = scale.pixels_per_cm is not None
    decision = evaluate_inspection(declared.specification.dimensions, values,
                                   calibrated=calibrated, measurement_sources=sources,
                                   exact_names=True)
    for dim in decision.dimensions:
        if dim.actual_cm is None and evidence[dim.dimension_name]["reason"]:
            dim.quality_notes = evidence[dim.dimension_name]["reason"]
    match = suggest_size(entries, values, calibrated=calibrated)
    return decision, match, evidence


def garment_overlay(outline: Outline, chart_category, decision, evidence, scale, *,
                    named=None, focus=None, legend_visible=True, layers="All"):
    canvas = outline.image.copy()
    if outline.mask is not None:
        contours, _ = cv2.findContours(outline.mask.copy(), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(canvas, contours, -1, (255, 220, 40), 2)
    font = cv2.FONT_HERSHEY_SIMPLEX
    for name, landmark in (named or {}).items():
        if layers != "Reviewed":
            position = tuple(round(value) for value in landmark.xy)
            cv2.circle(canvas, position, 4, (255, 180, 90), -1)
            anchor = (min(position[0] + 4, max(0, canvas.shape[1] - len(name) * 7)), max(10, position[1] - 4))
            cv2.putText(canvas, name, anchor, font, 0.4, (15, 15, 15), 3, cv2.LINE_AA)
            cv2.putText(canvas, name, anchor, font, 0.4, (255, 215, 160), 1, cv2.LINE_AA)
    if decision is None:
        return canvas
    # The legend sits below the image so it stays legible without covering keypoints.
    size = max(0.48, min(canvas.shape[1] / 1200, 0.95))
    visible_status = f"SIMULATED {decision.overall_status}" if scale.simulated else decision.overall_status
    legend = [f"{chart_category} | {visible_status} | {scale.status}"]
    for idx, dim in enumerate(decision.dimensions, 1):
        row = evidence[dim.dimension_name]
        points = (row["landmarks"] if layers == "Reviewed" else row["proposed_landmarks"]
                  if layers == "Proposed" else row["landmarks"] or row["proposed_landmarks"])
        color = {"PASS": (125, 255, 145), "FAIL": (130, 155, 255)}.get(dim.status, (110, 225, 255))
        if layers != "Reviewed" and (focus is None or focus == dim.dimension_name):
            for landmark in row.get("outline_guide_landmarks", {}).values():
                cv2.circle(canvas, tuple(round(v) for v in landmark), 5, (200, 90, 255), 2, cv2.LINE_AA)
        if points:
            pixels = np.array([[round(p["x"]), round(p["y"])] for p in points], np.int32)
            cv2.polylines(canvas, [pixels], False, (18, 18, 18), 5, cv2.LINE_AA)
            cv2.polylines(canvas, [pixels], False, color, 3 if focus == dim.dimension_name else 2, cv2.LINE_AA)
            for position in pixels[1:-1]:
                cv2.circle(canvas, tuple(position), 3, color, -1)
            for suffix, position in zip(("a", "b"), (pixels[0], pixels[-1])):
                pos = tuple(position)
                cv2.circle(canvas, pos, 4, color, -1)
                cv2.putText(canvas, f"{idx}{suffix}", pos, font, size, (12, 12, 12), 4, cv2.LINE_AA)
                cv2.putText(canvas, f"{idx}{suffix}", pos, font, size, color, 1, cv2.LINE_AA)
        value = f"{dim.actual_cm:.2f} cm" if dim.actual_cm is not None else dim.status
        legend.append(f"{idx} {dim.dimension_name} | {value} | {row['status']}")
        if points:
            names = "  ".join(f"{idx}{label} {p['name']}" + (
                f" ({p['confidence']:.3g})" if p["confidence"] is not None else "")
                            for label, p in zip(("a", "b"), (points[0], points[-1])))
            legend.append(names)
    if not legend_visible:
        return canvas
    line_size = round(32 * size) + 8
    width = max(canvas.shape[1], max(cv2.getTextSize(line, font, size, 1)[0][0] for line in legend) + 24)
    output = np.full((canvas.shape[0] + line_size * len(legend) + 12, width, 3), 25, np.uint8)
    output[:canvas.shape[0], :canvas.shape[1]] = canvas
    for i, line in enumerate(legend, 1):
        cv2.putText(output, line, (12, canvas.shape[0] + i * line_size), font, size,
                    (250, 250, 250), 1, cv2.LINE_AA)
    return output


def save_garment(session, *, chart, declared, original, outline, view, scale, proposals, reviews,
                 flat_confirmed, operator, batch, source, camera_id, source_type, captured_at,
                 request_id: UUID, corrections=(), category_method="MANUAL", warnings=(), model_review=None,
                 inspection_session_id=None, automatic_reasons=None, automatic_mode=False,
                 estimated_proposals=None, demo_engine=None):
    if not operator.strip():
        raise ValueError("Enter the inspection operator.")
    # A saved garment must belong to a durable active session and its pinned standard.
    if inspection_session_id is None:
        raise ValueError("Start or resume an active inspection session before saving a garment.")
    from database.models import InspectionSession
    active = session.get(InspectionSession, inspection_session_id)
    if active is None or active.status != "ACTIVE":
        raise ValueError("Garment inspections can only be saved to an active session.")
    if active.active_chart_id != getattr(chart, "id", None):
        raise ValueError("The selected standard does not match this session's active standard.")
    number = f"GAR-{request_id.hex.upper()}"
    repo = InspectionRepository(session)
    existing = repo.get_by_number(number)
    if existing is not None:
        return existing
    entries = eligible_entries(chart)
    if not entries or not any(item.id == declared.id for item in entries):
        raise ValueError("The selected standard or size entry is no longer eligible.")
    decision, match, poms = evaluate_garment(chart, declared, outline, view, scale, proposals, reviews,
                                            flat_confirmed=flat_confirmed, entries=entries, model_review=model_review,
                                            automatic_reasons=automatic_reasons, automatic_mode=automatic_mode,
                                            estimated_proposals=estimated_proposals)
    reasons = [*decision.failure_reasons, *decision.incomplete_reasons]
    overlay = garment_overlay(outline, chart.category, decision, poms, scale,
                              named=model_review.landmarks if model_review else None)
    calibration_record = None
    if scale.pixels_per_cm is not None and not scale.simulated:
        profile = scale.profile
        calibration_record = CalibrationRepository(session).save_record(
            method=profile.method, calibration_data=profile.to_dict(), pixels_per_cm=profile.pixels_per_cm,
            reference_dimensions={"width_cm": profile.reference_width_cm, "height_cm": profile.reference_height_cm,
                                  "length_cm": profile.reference_length_cm},
            camera_id=camera_id, validation_status="VALID")
    folder = PROJECT_ROOT / "data" / "inspections" / number
    original_path, overlay_path = folder / "original.png", folder / "overlay.png"
    snapshot = {
        "chart": {"id": chart.id, **chart.metadata_snapshot, "approved_by": chart.approved_by,
                  "approved_at": chart.approved_at.isoformat()},
        "product": {"code": chart.product.item_code, "name": chart.product.product_name, "sku": declared.sku,
                    "variant_id": declared.specification.product_variant_id},
        "chart_sizes": [
            {"size": entry.size, "sku": entry.sku, "specification_id": entry.specification.id,
             "dimensions": [{"dimension": d.dimension_name, "target_cm": d.target_cm,
                             "lower_tolerance_cm": d.lower_tolerance_cm, "upper_tolerance_cm": d.upper_tolerance_cm,
                             "required": d.required, "unit": d.unit} for d in entry.specification.dimensions]}
            for entry in entries
        ],
        "match": {**asdict(match), "algorithm_version": "required-tolerance-v1"},
        "source": source, "view": view, "category_method": category_method,
        "measurement_mode": "SIMULATION" if scale.simulated else "REAL",
        "simulated_pixels_per_cm": scale.pixels_per_cm if scale.simulated else None,
        "detected_category": outline.category, "segmentation_version": outline.version,
        "flat_layout_confirmed": flat_confirmed, "automatic_mode": automatic_mode,
        "calibration_verification": scale.status,
        "calibration_reason": scale.reason, "station_profile_version": scale.station_profile_version,
        "coordinate_space": "rectified_image_px" if scale.profile and scale.profile.perspective_corrected else "source_image_px",
        "measurements": poms, "corrections": list(corrections), "decision_reasons": reasons,
        "automatic_measurement": {
            "engine": demo_engine or "opencv-topology-gated-v1",
            "provenance": "DEMO_ESTIMATED_GEOMETRY" if demo_engine else "REAL_MEASUREMENT_PIPELINE",
            "warning": "DEMO ESTIMATE — NOT PHYSICALLY VERIFIED." if demo_engine else None,
            "model_weights_loaded": bool(model_review and model_review.landmark_provider),
            "model_score_threshold": 0.65,
            "opencv_probability_score": None,
            "eligibility_checks": ["one_complete_connected_silhouette", "minimum_100px_frame_edge",
                                   "minimum_1_5_percent_foreground", "laplacian_blur_variance_at_least_12",
                                   "category_specific_topology", "protocol_and_path_validity",
                                   "eligible_scale_for_centimeters_and_centimeter_offsets"],
            "eligible_poms": sorted(proposals), "withheld_poms": automatic_reasons or {},
        },
        "warnings": [*outline.warnings, *warnings], "overall_status": decision.overall_status,
        "display_status": (f"SIMULATED {decision.overall_status}" if scale.simulated else
                           f"TEST {decision.overall_status}" if chart.metadata_snapshot.get("standard_mode") == "OPERATOR_DEFINED"
                           else decision.overall_status),
        "model_evidence": {
            "schema_version": 1, "prediction": asdict(outline.prediction) if outline.prediction else None,
            "confirmed_category": chart.category, "instance_score": outline.instance_score,
            "category_override_reason": model_review.category_override_reason if model_review else "",
            "landmark_provider": model_review.landmark_provider if model_review else None,
            "manifest_sha256": model_review.model_configuration if model_review else None,
            "landmark_crop_xywh": model_review.landmark_crop if model_review else None,
            "named_landmarks": {name: asdict(point) for name, point in (model_review.landmarks or {}).items()}
            if model_review else {},
        },
    }
    # Flush the unique inspection ID before writing artifacts, then commit both
    # database rows together. History can generate the PDF from these artifacts.
    created_folder = False
    try:
        record = repo.create(
            product_variant_id=declared.specification.product_variant_id, specification_id=declared.specification_id,
            overall_status=decision.overall_status, operator_name=operator, inspection_number=number,
            inspection_session_id=inspection_session_id,
            calibration_id=calibration_record.id if calibration_record else None, station_id=scale.station_id,
            station_calibration_profile_id=None if scale.simulated else scale.station_profile_id, camera_id=camera_id,
            batch_number=batch, compliance_score=decision.compliance_score,
            original_image_path=original_path.relative_to(PROJECT_ROOT).as_posix(),
            annotated_image_path=overlay_path.relative_to(PROJECT_ROOT).as_posix(),
            quality_notes=" | ".join([scale.status, *reasons]),
            source_type=source_type, captured_at=captured_at or datetime.now(timezone.utc),
            allow_operator_defined=chart.metadata_snapshot.get("standard_mode") == "OPERATOR_DEFINED",
            measurements=[dict(dim.to_dict(), expected_cm=dim.target_cm) for dim in decision.dimensions],
        )
        record.garment_evidence = GarmentInspectionEvidence(
            chart_id=chart.id, category=chart.category, declared_size=declared.size,
            suggested_size=match.suggested_size, match_status=match.status, snapshot=snapshot)
        session.flush()
        # A prior interrupted request may have left files before SQLite committed.
        folder.mkdir(parents=True, exist_ok=True)
        created_folder = True
        original_path.write_bytes(encode_png(original))
        overlay_path.write_bytes(encode_png(overlay))
        session.commit()
    except Exception:
        session.rollback()
        if created_folder:
            original_path.unlink(missing_ok=True)
            overlay_path.unlink(missing_ok=True)
            folder.rmdir()
        raise
    return record


def save_demo_garment(session, *, chart, declared, image, result, scale, operator,
                      inspection_session_id, request_id, source, camera_id, captured_at=None):
    """Persist demo-engine endpoints using existing SQLite and report records."""
    from core.garment_vision import Outline, Proposal

    from core.demo_garment_measurement import demo_fields, DemoTrouserMeasurement
    fields = demo_fields(result)
    category = 'TROUSER' if isinstance(result, DemoTrouserMeasurement) else 'SHIRT'
    proposals = {}
    for name, (_pixels, endpoints) in fields.items():
        if endpoints:
            proposals[name] = Proposal(tuple(tuple(float(v) for v in point) for point in endpoints),
                                       provider=result.method, evidence="AUTOMATIC_GEOMETRY")
    reasons = {name: "Demo engine could not support this measurement geometry."
               for name, (value, _endpoints) in fields.items() if value is None}
    outline = Outline(image=image, mask=result.mask, category=category, reason="",
                      warnings=["DEMO ESTIMATE — NOT PHYSICALLY VERIFIED."], version=result.method)
    review = ModelReviewEvidence(category=category, model_configuration=result.method)
    return save_garment(session, chart=chart, declared=declared, original=image, outline=outline,
        view="Front", scale=scale, proposals=proposals, reviews={}, flat_confirmed=False,
        operator=operator or "Operator", batch="", source=source, camera_id=camera_id,
        source_type="image_upload", captured_at=captured_at, request_id=request_id,
        category_method="DEMO_AUTO_MEASUREMENT", warnings=[*result.diagnostics.get("reasons", [])],
        model_review=review, inspection_session_id=inspection_session_id,
        automatic_reasons=reasons, automatic_mode=True, estimated_proposals=proposals,
        demo_engine=result.method)

"""Single-garment outline, landmark proposals and calibrated POM paths."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Protocol

import cv2
import numpy as np

from core.garment_measurement import estimate_garment
from core.garment_outline import mask_rows, offset_span, row_span, trouser_paths, trouser_split
from core.garment_protocol import POM, PROTOCOLS
from core.geometry import touches_image_border
from core.measurement_models import CalibrationProfile, SegmentationParams
from core.pipeline import _measurement_mask, inspect_frame, prepare_working_image

Point = tuple[float, float]
Path = tuple[Point, ...]
MIN_MODEL_GEOMETRY_SCORE = 0.65


@dataclass(frozen=True)
class Proposal:
    points: Path
    confidence: tuple[float | None, ...] = ()
    provider: str = "opencv-outline-v1"
    evidence: str = "CONTOUR"
    reference: Point | None = None
    guide_landmarks: tuple[tuple[str, Point], ...] = ()


@dataclass(frozen=True)
class InstanceCandidate:
    mask: np.ndarray | None
    score: float


@dataclass(frozen=True)
class CategoryPrediction:
    category: str | None
    subtype: str | None
    score: float | None
    score_kind: str
    provider: str
    reason: str = ""
    crop_xywh: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class NamedLandmark:
    xy: Point
    score: float | None = None


class InstanceDetector(Protocol):
    version: str

    def predict_instances(self, image: np.ndarray) -> list[InstanceCandidate]: ...


class CategoryDetector(Protocol):
    version: str

    def predict_category(self, image: np.ndarray, mask: np.ndarray) -> CategoryPrediction: ...


class NamedLandmarkDetector(Protocol):
    version: str

    def predict_points(self, image: np.ndarray, mask: np.ndarray, category: str, subtype: str | None
                       ) -> tuple[dict[str, NamedLandmark], tuple[int, int, int, int] | None]: ...


class MaskDetector(Protocol):
    version: str

    def predict_mask(self, image: np.ndarray) -> np.ndarray:
        """Return a single binary foreground mask in working-image coordinates."""


class LandmarkDetector(Protocol):
    version: str

    def predict(self, image: np.ndarray, mask: np.ndarray, category: str,
                view: str, protocol: dict, scale: float | None) -> dict[str, Proposal]:
        """Return POM paths and any actual per-point model scores."""


@dataclass
class Outline:
    image: np.ndarray
    mask: np.ndarray | None
    category: str | None = None
    reason: str = ""
    warnings: list[str] = field(default_factory=list)
    version: str = "opencv-contour-v1"
    prediction: CategoryPrediction | None = None
    instance_score: float | None = None


def detect_outline(image: np.ndarray, params: SegmentationParams,
                   calibration: CalibrationProfile | None, *, source: str,
                   camera_id: str | None, detector: MaskDetector | None = None,
                   instances: InstanceDetector | None = None, classifier: CategoryDetector | None = None) -> Outline:
    if instances is not None:
        working = prepare_working_image(image, calibration)
        try:
            outline = _instance_outline(working, calibration, instances)
        except Exception:
            warning = "Instance model failed. OpenCV fallback requires operator review."
        else:
            return _classify_outline(outline, classifier)
    else:
        warning = None
    working, bundle = inspect_frame(image, params, calibration, source_name=source, camera_id=camera_id)
    result = bundle.segmentation
    outline = Outline(working, None, warnings=list(bundle.warnings))
    if warning:
        outline.warnings.append(warning)
    if result.object_count > 1 or result.overlapping_boxes or result.possible_merged_objects:
        outline.reason = "Possible multiple or overlapping objects. Retake with one separated garment."
        return outline
    if result.touches_border:
        outline.reason = result.message
        return outline
    if result.measurement_allowed and result.accuracy_claim:
        outline.mask = result.mask
    if detector is not None:
        try:
            mask = detector.predict_mask(working.copy())
            if not valid_mask(mask, working.shape[:2]):
                raise ValueError("invalid or multiple-component mask")
            allowed = _measurement_mask(working, calibration)
            if allowed is not None and np.any((mask != 0) & (allowed == 0)):
                raise ValueError("model mask includes excluded calibration pixels")
            outline.mask = (mask != 0).astype(np.uint8) * 255
            outline.version = detector.version
        except Exception:
            outline.warnings.append("Segmentation model unavailable or returned an invalid mask. Using OpenCV.")
    if not valid_mask(outline.mask, working.shape[:2]):
        outline.mask = None
        outline.reason = f"Garment outline withheld. {result.message}"
        return outline
    return _classify_outline(outline, classifier)


def _instance_outline(working, calibration, detector):
    outline = Outline(working, None, version=detector.version)
    candidates = detector.predict_instances(working)
    if len(candidates) > 8 or any(item.mask is None for item in candidates):
        outline.reason = "Multiple garment candidates. Isolate one garment and capture again."
        return outline
    if len(candidates) != 1:
        outline.reason = ("Multiple garment candidates. Isolate one garment and capture again." if candidates
                          else "The model found no garment above the configured threshold.")
        return outline
    best, = candidates
    allowed = _measurement_mask(working, calibration)
    if (not math.isfinite(best.score) or not 0 <= best.score <= 1
            or not valid_mask(best.mask, working.shape[:2])
            or (allowed is not None and np.any((best.mask != 0) & (allowed == 0)))):
        outline.reason = "The model mask is incomplete, clipped, or overlaps excluded calibration pixels."
        return outline
    if calibration and calibration.method == "two_point" and calibration.exclude_reference_object:
        if any(0 <= x < best.mask.shape[1] and 0 <= y < best.mask.shape[0] and best.mask[int(y), int(x)]
               for x, y in calibration.reference_points):
            outline.reason = "The model did not isolate the garment from the calibration reference."
            return outline
    outline.mask = (best.mask != 0).astype(np.uint8) * 255
    outline.instance_score = best.score
    return outline


def _classify_outline(outline, classifier):
    if outline.mask is None:
        return outline
    if classifier is not None:
        try:
            prediction = classifier.predict_category(outline.image, outline.mask)
            if prediction.category is not None and prediction.category not in PROTOCOLS:
                raise ValueError("Unsupported app category.")
            outline.prediction = prediction
            outline.category = prediction.category
            return outline
        except Exception:
            outline.warnings.append("Category model failed. Select the category manually.")
            return outline
    rows = mask_rows(outline.mask)
    if trouser_split(rows) is not None:
        outline.category = "TROUSER"
    elif shirt_armholes(rows) is not None:
        outline.category = "SHIRT"
    return outline


def assemble_model_proposals(outline, category, protocol, scale, detector, *, view="Front"):
    """Translate shared semantic landmarks into this chart's approved POMs."""
    if detector is None or outline.mask is None:
        return {}, {}, None, None
    if view not in getattr(detector, "views", ("Front",)):
        return {}, {}, None, "The installed landmark model is not configured for this garment view."
    prediction = outline.prediction
    subtype = prediction.subtype if prediction and prediction.category == category else None
    try:
        points, crop = detector.predict_points(outline.image, outline.mask, category, subtype)
        height, width = outline.mask.shape
        visible = {key: value for key, value in points.items()
                   if 0 <= value.xy[0] < width and 0 <= value.xy[1] < height
                   and (value.score is None or math.isfinite(value.score))}
        proposals = {}
        rows = mask_rows(outline.mask)
        for name, settings in protocol.items():
            pom = PROTOCOLS[category][name]
            if pom.path:
                continue  # An endpoint model cannot establish a continuous sewn path.
            if pom.offset:
                proposed = _model_offset(name, settings, visible, rows, scale, detector.version)
            elif name == "body_length" and "left_high_shoulder" in visible and "hem_below_shoulder" in visible:
                shoulder, hem = (visible[key] for key in pom.endpoints)
                proposed = Proposal((shoulder.xy, (shoulder.xy[0], hem.xy[1])),
                                    (shoulder.score, hem.score), detector.version, "NAMED_LANDMARKS")
            elif all(key in visible for key in pom.endpoints):
                first, second = (visible[key] for key in pom.endpoints)
                proposed = Proposal((first.xy, second.xy), (first.score, second.score), detector.version,
                                    "NAMED_LANDMARKS")
            else:
                proposed = None
            if proposed and path_issue(proposed.points, pom, outline.mask) is None:
                proposals[name] = proposed
        return proposals, visible, crop, None
    except Exception:
        return {}, {}, None, "Landmark model failed. Review available guides and mark missing landmarks manually."


def _model_offset(name, settings, visible, rows, scale, provider):
    if scale is None:
        return None
    if name == "chest_width":
        anchors = [visible.get("left_lower_armhole"), visible.get("right_lower_armhole")]
        origin = max(anchors, key=lambda item: item.xy[1]) if all(anchors) else None
    else:
        key = {"body_waist_width": "body_hem_datum", "hip_width": "waistband_datum",
               "upper_thigh_width": "crotch_junction", "knee_width": "crotch_junction"}[name]
        origin = visible.get(key)
    if origin is None:
        return None
    direction = -1 if name == "body_waist_width" else 1
    y = round(origin.xy[1] + direction * settings["offset_cm"] * scale)
    points = row_span(rows, y, leg=name in {"upper_thigh_width", "knee_width"})
    return Proposal(points, provider=provider, evidence="NAMED_ANCHOR_AND_MASK", reference=origin.xy) if points else None


def valid_mask(mask: np.ndarray | None, shape: tuple[int, int]) -> bool:
    if not isinstance(mask, np.ndarray) or mask.shape != shape or mask.dtype.kind not in "bui":
        return False
    binary = (mask != 0).astype(np.uint8)
    fraction = np.count_nonzero(binary) / binary.size
    return (0.002 <= fraction <= 0.88 and not touches_image_border(binary, margin=1)
            and cv2.connectedComponents(binary, connectivity=8)[0] == 2)


def shirt_armholes(rows):
    """Recognize symmetric sleeve-to-torso outline junctions on an upright top."""
    top, bottom = min(rows), max(rows)
    height = bottom - top
    if height < 35:
        return None
    torso = [runs[0] for y, runs in rows.items() if y > top + 0.55 * height and len(runs) == 1]
    if len(torso) < height * 0.25:
        return None
    left, right = np.median(torso, axis=0)
    width = right - left
    if width < 20:
        return None
    sleeve = [y for y, runs in rows.items() if y < top + 0.55 * height
              and runs[0][0] < left - 0.16 * width and runs[-1][1] > right + 0.16 * width]
    if len(sleeve) < max(4, height * 0.08):
        return None
    start = max(sleeve) + 1
    for y in range(start, min(bottom, start + max(5, int(height * 0.06)))):
        runs = rows.get(y, [])
        if len(runs) == 1 and abs(runs[0][0] - left) < 0.12 * width and abs(runs[0][1] - right) < 0.12 * width:
            return y
    return None


def propose_landmarks(outline: Outline, category: str, view: str, protocol: dict,
                      scale: float | None, detector: LandmarkDetector | None = None):
    warnings = []
    if outline.mask is None:
        return {}, warnings
    rows = mask_rows(outline.mask)
    sleeve_guides = {}
    if category == "SHIRT":
        paths = _shirt_paths(rows, protocol, scale)
        sleeve_names = {name for name in protocol if name.startswith(("sleeve_length_", "sleeve_opening_width_"))}
        if sleeve_names:
            contours, _ = cv2.findContours(outline.mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if len(contours) == 1:
                sleeves = estimate_garment(outline.mask, contours[0], None, segmentation_reliable=True)
                sleeve_guides = {item.name: Proposal(tuple(item.points), guide_landmarks=tuple(item.landmarks.items()))
                                 for item in sleeves if item.name in sleeve_names and item.points}
    else:
        split = trouser_split(rows)
        paths = trouser_paths(rows, split, protocol, scale) if split is not None else {}
    proposals = {name: Proposal(points) for name, points in paths.items() if name in protocol}
    proposals.update(sleeve_guides)
    if detector is not None:
        try:
            inferred = detector.predict(outline.image.copy(), outline.mask.copy(), category, view, protocol, scale)
            for name, candidate in inferred.items():
                pom = PROTOCOLS[category].get(name)
                if pom is None or name not in protocol or (pom.view and pom.view != view):
                    continue
                scores = candidate.confidence
                if scores and (len(scores) != len(candidate.points)
                               or any(score is not None and not math.isfinite(score) for score in scores)):
                    continue
                if path_issue(candidate.points, pom, outline.mask) is None:
                    proposals[name] = Proposal(tuple(map(tuple, candidate.points)), scores, detector.version,
                                               "ADAPTER_PATH", candidate.reference)
        except Exception:
            warnings.append("Landmark model unavailable. Review OpenCV proposals or mark the points manually.")
    return proposals, warnings


def automatic_measurement_eligibility(outline: Outline, category: str, protocol: dict,
                                      proposals: dict[str, Proposal], scale: float | None,
                                      image: np.ndarray | None = None) -> tuple[dict[str, Proposal], dict[str, str]]:
    """Allow only silhouette POMs with explicit topology and image/scale gates.

    This OpenCV path does not claim trained landmark detection. Seam-based POMs
    and dimensions with ambiguous anchors remain unavailable.
    """
    reasons: dict[str, str] = {}
    if outline.mask is None or not valid_mask(outline.mask, outline.mask.shape):
        return {}, {name: "A single complete garment silhouette was not established." for name in protocol}
    if outline.instance_score is not None and (
            not math.isfinite(outline.instance_score) or outline.instance_score < MIN_MODEL_GEOMETRY_SCORE):
        return {}, {name: "Garment detection confidence is below the automatic-use threshold." for name in protocol}
    height, width = outline.mask.shape
    if min(height, width) < 100 or np.count_nonzero(outline.mask) < 0.015 * height * width:
        return {}, {name: "Image resolution or garment size is too low for automatic measurement." for name in protocol}
    if image is not None:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        if float(cv2.Laplacian(gray, cv2.CV_64F).var()) < 12:
            return {}, {name: "Image is too blurred for automatic measurement." for name in protocol}
    if scale is None or not math.isfinite(scale) or scale <= 0:
        return {}, {name: "A valid scale is required before this measurement can be used." for name in protocol}

    rows = mask_rows(outline.mask)
    permitted: set[str]
    if category == "SHIRT":
        if shirt_armholes(rows) is None or _neck_notch(rows, shirt_armholes(rows),
                row_span(rows, max(rows))) is None:
            return {}, {name: "Shirt shoulder, armhole, or neckline topology is ambiguous." for name in protocol}
        permitted = {"body_length", "chest_width", "body_waist_width", "bottom_hem_width"}
    elif category == "TROUSER":
        if trouser_split(rows) is None:
            return {}, {name: "Two distinct trouser legs and waistband topology were not established." for name in protocol}
        permitted = {"flat_waist_width", "overall_length", "leg_opening_width"}
    else:
        return {}, {name: "Unsupported garment category." for name in protocol}

    accepted: dict[str, Proposal] = {}
    for name, settings in protocol.items():
        proposal = proposals.get(name)
        pom = PROTOCOLS[category][name]
        if name not in permitted or pom.path or proposal is None:
            reasons[name] = "This POM requires visible seam/landmark evidence that silhouette geometry cannot establish reliably."
            continue
        if pom.offset and (settings.get("offset_cm") is None or settings["offset_cm"] <= 0):
            reasons[name] = "The approved protocol offset is missing or invalid."
            continue
        if proposal.provider != "opencv-outline-v1":
            scores = proposal.confidence
            if (not scores or len(scores) != len(proposal.points)
                    or any(score is None or not math.isfinite(score)
                           or score < MIN_MODEL_GEOMETRY_SCORE for score in scores)):
                reasons[name] = "Model landmark confidence is missing or below the automatic-use threshold."
                continue
        issue = path_issue(proposal.points, pom, outline.mask)
        value = measure_path(proposal.points, scale, circumference=settings.get("basis") == "double_flat")
        if issue or value is None or not math.isfinite(value) or value <= 0:
            reasons[name] = issue or "The measured geometry is invalid."
            continue
        accepted[name] = Proposal(proposal.points, proposal.confidence, proposal.provider,
                                  "AUTOMATIC_GEOMETRY", proposal.reference, proposal.guide_landmarks)
    return accepted, reasons


def _shirt_paths(rows, settings, scale):
    armhole = shirt_armholes(rows)
    if armhole is None:
        return {}
    bottom = max(rows)
    # Find the terminal row that retains the full torso width.
    sample = row_span(rows, max(armhole, bottom - 4))
    hem = next((span for y in range(bottom, max(armhole, bottom - 7), -1)
                if (span := row_span(rows, y)) and sample
                and span[1][0] - span[0][0] >= 0.9 * (sample[1][0] - sample[0][0])), None)
    paths = {
        "chest_width": offset_span(rows, "chest_width", settings, scale, armhole),
        "body_waist_width": offset_span(rows, "body_waist_width", settings, scale, bottom, direction=-1),
        "bottom_hem_width": hem,
    }
    paths = {name: path for name, path in paths.items() if path and path[0][1] >= armhole}
    neck = _neck_notch(rows, armhole, hem)
    if neck:
        paths["neck_width"] = neck
        # The shirt body-length POM starts at the left high-shoulder point
        # beside the neck, not at the neckline centre.
        shoulder_x = neck[0][0]
        column = [y for y, runs in rows.items() if any(left <= shoulder_x <= right for left, right in runs)]
        if column and max(column) > armhole:
            paths["body_length"] = ((shoulder_x, min(column)), (shoulder_x, max(column)))
    return paths


def _neck_notch(rows, armhole, hem):
    """Suggest neckline edges only when the upper silhouette exposes a central notch."""
    if hem is None:
        return None
    left, right = hem[0][0], hem[1][0]
    center, width = (left + right) / 2, right - left
    top = min(rows)
    for y in range(top + 2, min(armhole, top + round(width * 0.15))):
        runs = rows.get(y, [])
        if len(runs) != 2:
            continue
        a, b = runs[0][1], runs[1][0]
        if (a < center < b and 0.12 * width <= b - a <= 0.55 * width
                and abs((a + b) / 2 - center) < width * 0.1
                and any(len(rows.get(i, [])) == 1 for i in range(y + 4, armhole))):
            return ((a, y), (b, y))
    return None


def path_issue(points: Path, pom: POM, mask: np.ndarray) -> str | None:
    if (pom.path and len(points) < 3) or (not pom.path and len(points) != 2):
        return "Trace the seam with at least three points." if pom.path else "Mark both endpoints."
    height, width = mask.shape
    if any(not (0 <= x < width and 0 <= y < height) for x, y in points):
        return "Points must be inside the working image."
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    if any(length < 0.5 for length in lengths):
        return "Points must be distinct."
    margin = min(8, max(2, round(min(height, width) * 0.006)))
    sleeve_side = next((side for side in ("left", "right") if pom.endpoints[0] in
                         {f"{side}_shoulder_join", f"{side}_outer_cuff"}
                         and pom.endpoints[-1] in {f"{side}_outer_cuff", f"{side}_inner_cuff"}), None)
    if sleeve_side:
        columns = np.flatnonzero(mask.any(axis=0))
        if not len(columns):
            return "The garment outline is unavailable."
        center = (columns[0] + columns[-1]) / 2
        sign = -1 if sleeve_side == "left" else 1
        span = int(columns[-1] - columns[0])
        if any(sign * (x - center) < 0.06 * span for x, _ in (points[0], points[-1])):
            return f"Use the cuff and shoulder on the image-{sleeve_side} side, away from the neckline."
        if pom.endpoints[0].endswith("shoulder_join") and sign * (points[-1][0] - points[0][0]) < -0.04 * span:
            return "The outer cuff must extend away from the shoulder."
    if pom.path and sleeve_side is None and any(b[1] < a[1] - margin for a, b in zip(points, points[1:])):
        return "Trace the upright seam from top to bottom without reversing direction."
    allowed = cv2.dilate((mask != 0).astype(np.uint8), np.ones((2 * margin + 1,) * 2, np.uint8))
    sampled = points
    if pom.path:
        sampled = [tuple(point) for a, b, length in zip(points, points[1:], lengths)
                   for point in np.linspace(a, b, max(2, math.ceil(length / 2)))]
    if any(not allowed[int(y), int(x)] for x, y in sampled):
        # Overall length is a vertical projection and can end beside a tapered hem.
        if pom.endpoints != ("top_waistband_level", "lowest_hem_level") or not allowed[int(points[0][1]), int(points[0][0])]:
            return "The selected points or seam leave the garment outline."
    if pom.endpoints in {("top_waistband_level", "lowest_hem_level"),
                         ("left_high_shoulder", "hem_below_shoulder")} and abs(points[0][0] - points[-1][0]) > margin:
        return "This protocol requires a vertical measurement."
    return None


def measure_path(points: Path, scale: float | None, *, circumference: bool = False) -> float | None:
    if scale is None or not math.isfinite(scale) or scale <= 0:
        return None
    return sum(math.dist(a, b) for a, b in zip(points, points[1:])) / scale * (2 if circumference else 1)

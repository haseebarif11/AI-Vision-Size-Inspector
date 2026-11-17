"""Registered 2D binary silhouette comparison with explicit pixel-space outputs."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from core.measurement_models import SegmentationParams
from core.segmentation import segment


@dataclass
class ShapeComparison:
    reference_mask: np.ndarray
    actual_mask: np.ndarray
    overlay_bgr: np.ndarray
    difference_bgr: np.ndarray
    iou: float
    mean_contour_distance_px: float
    length_ratio: float
    width_ratio: float
    length_warning: bool
    width_warning: bool
    alignment_warning: bool
    note: str


def compare_reference_shapes(
    reference_bgr: np.ndarray,
    actual_bgr: np.ndarray,
    *,
    params: SegmentationParams | None = None,
    length_tolerance_ratio: float = 0.05,
    width_tolerance_ratio: float = 0.05,
    alignment_tolerance_ratio: float = 0.05,
    reference_is_mask: bool = False,
    actual_is_mask: bool = False,
) -> ShapeComparison:
    """Segment, normalize to a common canvas, register by Hu moments and compare.

    Ratios/IoU/contour distance are image-shape indicators; they do not independently
    measure true physical dimensions or establish defect causes.
    """
    ref_mask = _input_mask(reference_bgr, params, reference_is_mask)
    act_mask = _input_mask(actual_bgr, params, actual_is_mask)
    diagonal = max(
        float(np.hypot(ref_mask.shape[1], ref_mask.shape[0])),
        float(np.hypot(act_mask.shape[1], act_mask.shape[0])),
    )
    side = max(64, int(np.ceil(diagonal * 1.5)))
    size = (side, side)
    ref_raw = _center_mask(ref_mask, size)
    act_raw = _center_mask(act_mask, size)
    transform = _register(ref_raw, act_raw)
    aligned_raw = cv2.warpAffine(act_raw, transform, size, flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT)
    raw_ref_contour = _largest_contour(ref_raw)
    raw_act_contour = _largest_contour(aligned_raw)
    ref_l, ref_w = _box_dimensions(raw_ref_contour)
    act_l, act_w = _box_dimensions(raw_act_contour)
    length_ratio = act_l / ref_l if ref_l else 0.0
    width_ratio = act_w / ref_w if ref_w else 0.0
    ref_canvas = _fit(ref_raw, size)
    act_canvas = _fit(aligned_raw, size)
    aligned = act_canvas
    ref_binary, act_binary = ref_canvas > 0, aligned > 0
    union = np.logical_or(ref_binary, act_binary).sum()
    iou = float(np.logical_and(ref_binary, act_binary).sum() / union) if union else 1.0
    c_ref = _largest_contour(ref_binary.astype(np.uint8) * 255)
    c_act = _largest_contour(act_binary.astype(np.uint8) * 255)
    distance = _symmetric_contour_distance(c_ref, c_act)
    alignment_warning = distance > alignment_tolerance_ratio * min(size)
    overlay = np.zeros((*ref_canvas.shape, 3), dtype=np.uint8)
    overlay[ref_binary] = (0, 200, 40)
    overlay[act_binary] = np.where(ref_binary[act_binary, None], (0, 220, 220), (40, 40, 230))
    diff = np.zeros_like(overlay)
    diff[ref_binary & ~act_binary] = (255, 120, 0)
    diff[act_binary & ~ref_binary] = (0, 40, 255)
    return ShapeComparison(ref_canvas, aligned, overlay, diff, iou, distance, length_ratio, width_ratio,
                           abs(length_ratio - 1) > length_tolerance_ratio,
                           abs(width_ratio - 1) > width_tolerance_ratio,
                           alignment_warning,
                           "Reference and actual are centroid/major-axis registered, compared at normalized scale, and checked with 5% image-space dimensional/distance thresholds. These pixel-space alerts are not physical measurements or a universal defect score.")


def _center_mask(mask: np.ndarray, canvas_size: tuple[int, int]) -> np.ndarray:
    width, height = canvas_size
    source_h, source_w = mask.shape[:2]
    if source_w > width or source_h > height:
        raise ValueError("Input silhouette is too large for the registration canvas.")
    canvas = np.zeros((height, width), dtype=np.uint8)
    x0, y0 = (width-source_w)//2, (height-source_h)//2
    canvas[y0:y0+source_h, x0:x0+source_w] = mask
    return canvas


def _fit(mask: np.ndarray, canvas_size: tuple[int, int]) -> np.ndarray:
    width, height = canvas_size
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    x, y, w, h = cv2.boundingRect(max(contours, key=cv2.contourArea))
    scale = min((width - 2) / max(w, 1), (height - 2) / max(h, 1))
    resized = cv2.resize(mask[y:y+h, x:x+w], (max(1, round(w*scale)), max(1, round(h*scale))), interpolation=cv2.INTER_NEAREST)
    canvas = np.zeros((height, width), dtype=np.uint8)
    y0, x0 = (height-resized.shape[0])//2, (width-resized.shape[1])//2
    canvas[y0:y0+resized.shape[0], x0:x0+resized.shape[1]] = resized
    return canvas


def _input_mask(image: np.ndarray, params: SegmentationParams | None, is_mask: bool) -> np.ndarray:
    if is_mask:
        if image is None or image.size == 0 or image.ndim not in {2, 3}:
            raise ValueError("A supplied reference mask must be a non-empty image.")
        if image.ndim == 3:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        else:
            gray = image
        mask = (gray > 0).astype(np.uint8) * 255
        if cv2.countNonZero(mask) < 10:
            raise ValueError("A supplied reference mask contains too few foreground pixels.")
        return mask
    result = segment(image, params)
    if not result.measurement_allowed or result.contour is None:
        raise ValueError("Both reference and actual images must have accepted single-object segmentation.")
    return (result.mask > 0).astype(np.uint8) * 255


def _register(reference: np.ndarray, actual: np.ndarray) -> np.ndarray:
    moments_ref = cv2.moments(reference, binaryImage=True)
    moments_act = cv2.moments(actual, binaryImage=True)
    if not moments_ref["m00"] or not moments_act["m00"]:
        return np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float32)
    ref_center = (moments_ref["m10"]/moments_ref["m00"], moments_ref["m01"]/moments_ref["m00"])
    act_center = (moments_act["m10"]/moments_act["m00"], moments_act["m01"]/moments_act["m00"])
    ref_angle = _principal_angle(moments_ref)
    act_angle = _principal_angle(moments_act)
    # OpenCV's image-coordinate rotation sign is opposite to the covariance
    # angle's mathematical convention (positive y points down).
    matrix = cv2.getRotationMatrix2D(act_center, act_angle - ref_angle, 1.0)
    matrix[0, 2] += ref_center[0] - act_center[0]
    matrix[1, 2] += ref_center[1] - act_center[1]
    return matrix.astype(np.float32)


def _principal_angle(moments: dict[str, float]) -> float:
    xx = moments["mu20"] / moments["m00"]
    yy = moments["mu02"] / moments["m00"]
    xy = moments["mu11"] / moments["m00"]
    return float(0.5 * np.degrees(np.arctan2(2.0 * xy, xx - yy)))


def _largest_contour(mask: np.ndarray) -> np.ndarray:
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not contours:
        raise ValueError("A silhouette disappeared during registration.")
    return max(contours, key=cv2.contourArea)


def _symmetric_contour_distance(first: np.ndarray, second: np.ndarray) -> float:
    a, b = first[:, 0, :].astype(np.float32), second[:, 0, :].astype(np.float32)
    height = int(max(a[:, 1].max(), b[:, 1].max())) + 2
    width = int(max(a[:, 0].max(), b[:, 0].max())) + 2
    mask_a = cv2.drawContours(np.zeros((height, width), np.uint8), [first], -1, 255, 1)
    mask_b = cv2.drawContours(np.zeros((height, width), np.uint8), [second], -1, 255, 1)
    dist_a = cv2.distanceTransform(cv2.bitwise_not(mask_a), cv2.DIST_L2, 3)
    dist_b = cv2.distanceTransform(cv2.bitwise_not(mask_b), cv2.DIST_L2, 3)
    a_distance = dist_b[a[:, 1].astype(int), a[:, 0].astype(int)].mean()
    b_distance = dist_a[b[:, 1].astype(int), b[:, 0].astype(int)].mean()
    return float((a_distance + b_distance) / 2.0)


def _box_dimensions(contour: np.ndarray) -> tuple[float, float]:
    _center, (a, b), _angle = cv2.minAreaRect(contour)
    return max(a, b), min(a, b)

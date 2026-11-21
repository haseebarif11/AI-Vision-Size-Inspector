"""Deterministic segmentation for a controlled inspection scene.

The pipeline is grayscale, blur, threshold or border contrast or Canny,
morphology, then external contours. A failed outline is returned with
``measurement_allowed`` false and is never described as an accurate measurement.
"""

from __future__ import annotations

import logging

import cv2
import numpy as np

from core.errors import VisionError
from core.geometry import touches_image_border
from core.measurement_models import ContourCandidate, SegmentationParams, SegmentationResult, SegmentationStatus

logger = logging.getLogger(__name__)


def segment(
    image: np.ndarray,
    params: SegmentationParams | None = None,
    *,
    allowed_mask: np.ndarray | None = None,
    reference_line: tuple[tuple[float, float], tuple[float, float]] | None = None,
) -> SegmentationResult:
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise VisionError("There is no image to segment.", "empty_image")
    if image.ndim != 3 or image.shape[2] != 3:
        raise VisionError("Segmentation expects a BGR colour image.", "invalid_image")
    settings = (params or SegmentationParams()).normalized()
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if allowed_mask is not None:
        boundary = cv2.morphologyEx(
            allowed_mask, cv2.MORPH_GRADIENT, np.ones((3, 3), dtype=np.uint8),
        )
        background = gray[(boundary > 0) & (allowed_mask > 0)]
        if background.size:
            gray[allowed_mask == 0] = np.uint8(np.median(background))
    # Keep small but measurable objects from falling entirely outside the contrast sample.
    tail_percentile = min(1.0, max(0.05, 50.0 * settings.min_area_ratio))
    contrast = _contrast(gray, tail_percentile)
    if contrast < 18.0:
        return _result(
            SegmentationStatus.LOW_CONTRAST,
            "Contrast is too low to trust an outline. Use a darker or lighter table, or improve the lighting, then capture the frame again.",
            None,
            None,
            [],
            0,
            0,
            gray.shape,
            contrast,
        )
    blurred = gray
    if settings.blur_kernel >= 3:
        blurred = cv2.GaussianBlur(gray, (settings.blur_kernel, settings.blur_kernel), 0)
    mask, polarity_note = _apply_polarity(_binary_mask(blurred, settings), settings.invert)
    mask = _morphology(mask, settings)
    if allowed_mask is not None:
        mask = cv2.bitwise_and(mask, allowed_mask)
    contours, _hierarchy = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    raw_count = len(contours)
    height, width = gray.shape
    min_area = settings.min_area_ratio * float(height * width)
    kept = [item for item in contours if cv2.contourArea(item) >= min_area]
    reference = _reference_contour(kept, reference_line) if reference_line is not None else None
    if reference is not None:
        kept = [item for item in kept if item is not reference]
        if not kept:
            return _result(
                SegmentationStatus.NO_OBJECT,
                "Only the calibration reference was detected. Place a separate object beside it, or use a known feature on the object as the reference.",
                None, None, [], 0, raw_count, gray.shape, contrast,
            )
        polarity_note = _with_note(polarity_note, "The calibration reference was excluded from object detection.").strip()
    kept.sort(key=cv2.contourArea, reverse=True)
    if not kept:
        edges = cv2.Canny(blurred, settings.canny_low, settings.canny_high)
        if int((edges > 0).sum()) > 0.004 * edges.size:
            return _result(
                SegmentationStatus.INCOMPLETE,
                _with_note(
                    "Edges are visible, but they do not form a closed object above the minimum area. Increase contrast or lower the minimum area only if the outline is complete.",
                    polarity_note,
                ),
                mask,
                None,
                [],
                0,
                raw_count,
                gray.shape,
                contrast,
            )
        return _result(
            SegmentationStatus.NO_OBJECT,
            _with_note(
                "No object was found. Place one item on a contrasting surface, fully inside the frame.",
                polarity_note,
            ),
            mask,
            None,
            [],
            0,
            raw_count,
            gray.shape,
            contrast,
        )
    if len(kept) > settings.max_objects:
        return _result(
            SegmentationStatus.TOO_MANY,
            _with_note(
                f"{len(kept)} separate objects are above the area filter (limit {settings.max_objects}). Isolate one item or raise the minimum area.",
                polarity_note,
            ),
            mask,
            None,
            _candidates(kept),
            len(kept),
            raw_count,
            gray.shape,
            contrast,
        )
    selected = min(settings.selected_index, len(kept) - 1)
    contour = kept[selected]
    object_mask = np.zeros_like(mask)
    cv2.drawContours(object_mask, [contour], -1, 255, thickness=cv2.FILLED)
    clipped = touches_image_border(object_mask, margin=1) or (
        allowed_mask is not None and cv2.countNonZero(cv2.bitwise_and(object_mask, boundary)) > 0
    )
    overlap = _boxes_overlap(kept)
    merged = _possible_merge(object_mask)
    if clipped:
        return _result(
            SegmentationStatus.CLIPPED,
            _with_note(
                "The object reaches the edge of the measurement area. Keep it fully in frame with a clear gap from the calibration reference, then measure again.",
                polarity_note,
            ),
            object_mask,
            contour,
            _candidates(kept),
            len(kept),
            raw_count,
            gray.shape,
            contrast,
            selected=selected,
            touches_border=True,
            overlapping=overlap,
            merged=merged,
        )
    if merged:
        return _result(
            SegmentationStatus.MERGED,
            _with_note(
                "The outline looks like two touching regions. Separate the objects. This silhouette was not accepted as an accurate measurement.",
                polarity_note,
            ),
            object_mask,
            contour,
            _candidates(kept),
            len(kept),
            raw_count,
            gray.shape,
            contrast,
            selected=selected,
            measurement_allowed=False,
            overlapping=overlap,
            merged=True,
        )
    if len(kept) > 1:
        message = (
            "More than one object was found. Measurements below refer only to the selected outline and are not claimed as a single-item inspection."
        )
        if overlap:
            message = (
                "Candidate outlines overlap. Measurements refer only to the selected outline and are not claimed as accurate."
            )
        message = _with_note(message, polarity_note)
        return _result(
            SegmentationStatus.MULTIPLE,
            message,
            object_mask,
            contour,
            _candidates(kept),
            len(kept),
            raw_count,
            gray.shape,
            contrast,
            selected=selected,
            measurement_allowed=True,
            accuracy_claim=False,
            overlapping=overlap,
        )
    return _result(
        SegmentationStatus.OK,
        _with_note("One closed outline was found inside the frame.", polarity_note),
        object_mask,
        contour,
        _candidates(kept),
        1,
        raw_count,
        gray.shape,
        contrast,
        selected=0,
        measurement_allowed=True,
        accuracy_claim=True,
    )


def _reference_contour(
    contours: list[np.ndarray], points: tuple[tuple[float, float], tuple[float, float]]
) -> np.ndarray | None:
    """Match both endpoints to one outline, allowing for rasterized edges."""
    matches = [
        contour for contour in contours
        if all(cv2.pointPolygonTest(contour, (float(x), float(y)), True) >= -3.0 for x, y in points)
    ]
    return matches[0] if len(matches) == 1 else None


def _binary_mask(gray: np.ndarray, settings: SegmentationParams) -> np.ndarray:
    mode = settings.threshold_mode
    if mode == "canny":
        edges = cv2.Canny(gray, settings.canny_low, settings.canny_high)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel, iterations=1)
        contours, _hierarchy = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        mask = np.zeros_like(gray)
        cv2.drawContours(mask, contours, -1, 255, thickness=cv2.FILLED)
        return mask
    if mode == "adaptive":
        block = _adaptive_block(gray, settings.adaptive_block)
        mask = cv2.adaptiveThreshold(
            gray,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            block,
            settings.adaptive_c,
        )
    elif mode == "border_contrast":
        border = np.concatenate(
            [gray[0, :], gray[-1, :], gray[1:-1, 0], gray[1:-1, -1]]
        )
        background = int(np.clip(np.median(border), 0, 255))
        diff = cv2.absdiff(gray, np.full_like(gray, background))
        _threshold, mask = cv2.threshold(diff, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:
        _threshold, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return mask


def _morphology(mask: np.ndarray, settings: SegmentationParams) -> np.ndarray:
    if settings.morph_kernel < 3 or (settings.morph_open == 0 and settings.morph_close == 0):
        return mask
    kernel = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE,
        (settings.morph_kernel, settings.morph_kernel),
    )
    result = mask
    if settings.morph_open:
        result = cv2.morphologyEx(result, cv2.MORPH_OPEN, kernel, iterations=settings.morph_open)
    if settings.morph_close:
        result = cv2.morphologyEx(result, cv2.MORPH_CLOSE, kernel, iterations=settings.morph_close)
    return result


def _apply_polarity(mask: np.ndarray, invert: bool) -> tuple[np.ndarray, str]:
    """Keep the border as background, then honour an explicit invert request.

    Otsu labels the brighter class as foreground. A dark garment on a light
    table would otherwise become a hole in a full-frame mask. The border check
    runs first. Invert then swaps that corrected mask, so the checkbox always
    changes the result.
    """

    notes: list[str] = []
    corrected = mask
    if _border_foreground_ratio(corrected) > 0.55:
        corrected = cv2.bitwise_not(corrected)
        notes.append("Border pixels were foreground, so the mask polarity was corrected.")
    if invert:
        corrected = cv2.bitwise_not(corrected)
        notes.append("Foreground and background were swapped because invert is on.")
    return corrected, " ".join(notes)


def _border_foreground_ratio(mask: np.ndarray) -> float:
    border = np.concatenate([mask[0, :], mask[-1, :], mask[:, 0], mask[:, -1]])
    if border.size == 0:
        return 0.0
    return float(np.count_nonzero(border)) / float(border.size)


def _adaptive_block(gray: np.ndarray, requested: int) -> int:
    limit = int(min(gray.shape[:2]))
    block = max(3, int(requested))
    if block % 2 == 0:
        block += 1
    largest = limit - 1 if limit % 2 == 0 else limit - 2
    largest = max(3, largest)
    return min(block, largest)


def _with_note(message: str, note: str) -> str:
    if not note:
        return message
    return f"{message} {note}"


def _contrast(gray: np.ndarray, tail_percentile: float) -> float:
    low, high = np.percentile(gray, [tail_percentile, 100.0 - tail_percentile])
    return float(high - low)


def _candidates(contours: list[np.ndarray]) -> list[ContourCandidate]:
    items: list[ContourCandidate] = []
    for index, contour in enumerate(contours):
        x, y, w, h = cv2.boundingRect(contour)
        moments = cv2.moments(contour)
        if abs(moments["m00"]) < 1e-6:
            center = (float(x + w / 2), float(y + h / 2))
        else:
            center = (float(moments["m10"] / moments["m00"]), float(moments["m01"] / moments["m00"]))
        items.append(
            ContourCandidate(
                index=index,
                area_px=float(cv2.contourArea(contour)),
                bbox=(int(x), int(y), int(w), int(h)),
                center=center,
            )
        )
    return items


def _boxes_overlap(contours: list[np.ndarray]) -> bool:
    boxes = [cv2.boundingRect(contour) for contour in contours]
    for left in range(len(boxes)):
        for right in range(left + 1, len(boxes)):
            if _iou(boxes[left], boxes[right]) > 0.05:
                return True
    return False


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1 = max(ax, bx)
    y1 = max(ay, by)
    x2 = min(ax + aw, bx + bw)
    y2 = min(ay + ah, by + bh)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = aw * ah + bw * bh - inter
    if union <= 0:
        return 0.0
    return float(inter) / float(union)


def _possible_merge(mask: np.ndarray) -> bool:
    """Flag one silhouette that contains two distant thick regions.

    A sleeve is thinner than a torso, so a laid-flat shirt stays a single peak.
    Two similar blobs that touch produce two peaks and are not measured as accurate.
    """

    binary = (mask > 0).astype(np.uint8)
    if int(binary.sum()) < 50:
        return False
    dist = cv2.distanceTransform(binary, cv2.DIST_L2, 5)
    maximum = float(dist.max())
    if maximum < 4.0:
        return False
    peaks = (dist >= 0.62 * maximum).astype(np.uint8)
    count, labels = cv2.connectedComponents(peaks)
    ys, xs = np.where(binary > 0)
    span = float(max(xs.max() - xs.min(), ys.max() - ys.min()))
    centers: list[tuple[float, float]] = []
    for label in range(1, count):
        py, px = np.where(labels == label)
        if len(px) < 8:
            continue
        centers.append((float(px.mean()), float(py.mean())))
    for left in range(len(centers)):
        for right in range(left + 1, len(centers)):
            gap = float(np.hypot(centers[left][0] - centers[right][0], centers[left][1] - centers[right][1]))
            if gap > 0.30 * span:
                return True
    return False


def _result(
    status: SegmentationStatus,
    message: str,
    mask,
    contour,
    candidates,
    object_count: int,
    raw_count: int,
    shape: tuple[int, int],
    contrast: float,
    *,
    selected: int = 0,
    measurement_allowed: bool = False,
    accuracy_claim: bool = False,
    touches_border: bool = False,
    overlapping: bool = False,
    merged: bool = False,
) -> SegmentationResult:
    logger.info("Segmentation %s objects=%s contrast=%.1f", status.value, object_count, contrast)
    return SegmentationResult(
        status=status,
        message=message,
        mask=mask,
        contour=contour,
        candidates=candidates,
        selected_index=selected,
        object_count=object_count,
        raw_component_count=raw_count,
        measurement_allowed=measurement_allowed,
        accuracy_claim=accuracy_claim,
        touches_border=touches_border,
        overlapping_boxes=overlapping,
        possible_merged_objects=merged,
        contrast=contrast,
        image_shape=(int(shape[0]), int(shape[1])),
    )

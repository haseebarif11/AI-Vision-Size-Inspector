"""Pixel-first automatic estimates for simple, single flat-lay T-shirts.

This deliberately separate demo engine does not provide manufacturer POMs or
production inspection evidence. It segments a contrasting foreground and uses
the vertical silhouette-width profile to exclude the sleeves when estimating
the torso width.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path

import cv2
import numpy as np


METHOD = "demo-flatlay-tshirt-scanline-v1"


@dataclass
class DemoMeasurement:
    body_length_px: float | None
    chest_width_px: float | None
    body_length_endpoints: tuple[tuple[float, float], tuple[float, float]] | None
    chest_width_endpoints: tuple[tuple[float, float], tuple[float, float]] | None
    mask: np.ndarray
    preview: np.ndarray
    diagnostics: dict
    method: str = METHOD

    @property
    def success(self) -> bool:
        return self.body_length_px is not None or self.chest_width_px is not None


def inspect_tshirt(image: np.ndarray | str | Path) -> DemoMeasurement:
    """Measure a simple high-contrast, upright flat-lay T-shirt in pixels."""
    if isinstance(image, (str, Path)):
        source = cv2.imread(str(image), cv2.IMREAD_COLOR)
        if source is None:
            raise ValueError(f"Could not read image: {image}")
    else:
        source = np.asarray(image)
        if source.ndim == 2:
            source = cv2.cvtColor(source, cv2.COLOR_GRAY2BGR)
        if source.ndim != 3 or source.shape[2] not in (3, 4) or source.size == 0:
            raise ValueError("Expected a non-empty BGR or BGRA image.")
        if source.shape[2] == 4:
            source = cv2.cvtColor(source, cv2.COLOR_BGRA2BGR)
        source = np.ascontiguousarray(source.copy())

    h, w = source.shape[:2]
    blank = np.zeros((h, w), np.uint8)
    reasons: list[str] = []
    border = np.concatenate((source[0, :, :], source[-1, :, :], source[:, 0, :], source[:, -1, :]))
    lab = cv2.cvtColor(source, cv2.COLOR_BGR2LAB).astype(np.float32)
    border_lab = cv2.cvtColor(border.reshape((-1, 1, 3)), cv2.COLOR_BGR2LAB).reshape((-1, 3)).astype(np.float32)
    background = np.median(border_lab, axis=0)
    distances = np.linalg.norm(lab - background, axis=2)
    border_spread = float(np.percentile(np.linalg.norm(border_lab - background, axis=1), 95))
    threshold, _ = cv2.threshold(np.clip(distances, 0, 255).astype(np.uint8), 0, 255,
                                 cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # A capped threshold matters for pale fabric on white: Otsu otherwise
    # selects only its printed artwork and misses the weak garment boundary.
    threshold = max(6.0, min(12.0, float(threshold)), border_spread * 2.5)
    contrast = float(np.percentile(distances, 99) - np.median(distances))
    if contrast < 10 or threshold >= float(np.percentile(distances, 99)):
        reasons.append("Foreground and background contrast is too low for a reliable silhouette.")
    raw = np.uint8(distances > threshold) * 255
    kernel_size = max(3, int(round(min(h, w) * 0.004)) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    cleaned = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, kernel, iterations=2)
    cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_OPEN, kernel, iterations=1)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(cleaned, 8)
    components = sorted([(int(stats[i, cv2.CC_STAT_AREA]), i) for i in range(1, count)], reverse=True)
    areas = [area for area, _ in components]
    if not components or areas[0] < max(300, h * w * 0.003):
        reasons.append("No principal garment-sized foreground component was found.")
        return _result(source, blank, None, None, None, None, reasons,
                       {"contrast_score": contrast, "threshold_lab_distance": threshold, "component_areas": areas})
    if len(components) > 1 and areas[1] > areas[0] * 0.12:
        reasons.append("Multiple substantial foreground components were detected; single-garment geometry is ambiguous.")
        return _result(source, blank, None, None, None, None, reasons,
                       {"contrast_score": contrast, "threshold_lab_distance": threshold, "component_areas": areas})
    mask = np.uint8(labels == components[0][1]) * 255
    contours, _ = cv2.findContours(mask.copy(), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if contours:
        filled = np.zeros_like(mask)
        cv2.drawContours(filled, contours, -1, 255, cv2.FILLED)
        mask = filled
    ys, xs = np.where(mask > 0)
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    box_w, box_h = x1 - x0 + 1, y1 - y0 + 1
    if box_h < box_w * 0.8:
        reasons.append("The main component is not vertically oriented like a flat-lay T-shirt.")
        return _result(source, mask, None, None, None, None, reasons,
                       {"contrast_score": contrast, "threshold_lab_distance": threshold, "component_areas": areas})

    widths = np.zeros(h, dtype=np.float32)
    lefts, rights = np.full(h, -1, np.int32), np.full(h, -1, np.int32)
    for y in range(y0, y1 + 1):
        row = np.flatnonzero(mask[y, x0:x1 + 1])
        if len(row):
            lefts[y], rights[y] = x0 + row[0], x0 + row[-1]
            widths[y] = row[-1] - row[0] + 1
    smooth = cv2.GaussianBlur(widths.reshape(-1, 1), (1, max(5, (int(box_h * 0.025) | 1))), 0).ravel()
    # Sleeves usually create a broad upper profile followed by a sustained
    # narrowing. Compare broad windows to tolerate angled sleeve junctions.
    window = max(8, int(box_h * 0.065))
    shoulder_end = y0 + int(box_h * 0.55)
    best_drop = 0.0
    junction = None
    for y in range(y0 + window, shoulder_end):
        above = float(np.median(smooth[max(y0, y - window):y]))
        below = float(np.median(smooth[y:min(y1 + 1, y + window)]))
        drop = (above - below) / max(above, 1)
        if drop > best_drop:
            best_drop, junction = drop, y
    if junction is None or best_drop < 0.14:
        reasons.append("The scanline profile has no supported sleeve-to-torso transition.")
    else:
        torso_start = junction + max(2, int(box_h * 0.025))
        torso_stop = y0 + int(box_h * 0.72)
        scan_window = max(5, int(box_h * 0.018))
        candidates = []
        for y in range(torso_start, max(torso_start + 1, torso_stop - scan_window)):
            band = smooth[y:y + scan_window]
            width = float(np.median(band))
            consistency = float(np.std(band) / max(width, 1))
            # Shirt chest is estimated in the upper torso, after the sleeve
            # junction; this explicitly excludes outer sleeve tips.
            relative_y = (y + scan_window / 2 - junction) / max(box_h, 1)
            if width >= box_w * 0.18 and consistency <= 0.16 and 0.025 <= relative_y <= 0.24:
                candidates.append((consistency, abs(relative_y - 0.12), y, width))
        if candidates:
            _, _, chest_y, _ = min(candidates)
            row = mask[chest_y]
            # Median boundaries over a short band suppress small fabric edges.
            band = mask[max(y0, chest_y - 2):min(y1 + 1, chest_y + 3)]
            band_left, band_right = [], []
            for rr in band:
                xx = np.flatnonzero(rr)
                if len(xx):
                    band_left.append(xx[0]); band_right.append(xx[-1])
            lx, rx = int(np.median(band_left)), int(np.median(band_right))
            # ensure sampled torso width is not simply the entire shoulder box
            if rx - lx + 1 < box_w * 0.75:
                chest = float(rx - lx + 1)
                chest_points = ((float(lx), float(chest_y)), (float(rx), float(chest_y)))
            else:
                reasons.append("A stable chest-width scanline below the sleeve junction was not found.")
        else:
            reasons.append("No stable torso-width region was found below the sleeve junctions.")

    # Length uses the outer shoulder/neck-adjacent top silhouette, never the
    # neckline opening, and a robust lower-body hem row.
    ref_y = y0 + int(round(box_h * 0.14))
    hem_y = y1 - int(round(box_h * 0.008))
    if hem_y <= ref_y or not np.any(mask[ref_y]) or not np.any(mask[hem_y]):
        reasons.append("The shoulder-adjacent top reference or lower hem is not supported by the silhouette.")
    else:
        # Approximate a neck-adjacent high-shoulder point inside the body,
        # keeping the vertical path clear of the neckline opening.
        center_x = (x0 + x1) / 2
        upper_row = np.flatnonzero(mask[ref_y])
        target_x = center_x - 0.16 * box_w
        upper_x = float(upper_row[np.argmin(np.abs(upper_row - target_x))])
        hem_row = np.flatnonzero(mask[hem_y])
        hem_x = float(hem_row[np.argmin(np.abs(hem_row - upper_x))])
        body_points = ((upper_x, float(ref_y)), (hem_x, float(hem_y)))
        body = float(hem_y - ref_y)
    body = locals().get("body", None)
    chest = float(chest_points[1][0] - chest_points[0][0]) if "chest_points" in locals() else None
    return _result(source, mask, body, chest, locals().get("body_points"),
                   locals().get("chest_points"), reasons,
                   {"contrast_score": contrast, "threshold_lab_distance": threshold,
                    "component_areas": areas, "bbox_xywh": (x0, y0, box_w, box_h),
                    "sleeve_junction_y": junction, "sleeve_transition_strength": best_drop,
                    "chest_scanline_y": locals().get("chest_y"), "quality": "supported" if not reasons else "partial"})


def _result(source, mask, body, chest, body_points, chest_points, reasons, diagnostics):
    preview = source.copy()
    if body_points:
        p1, p2 = [tuple(map(lambda v: int(round(v)), point)) for point in body_points]
        cv2.line(preview, p1, p2, (0, 0, 255), max(2, preview.shape[1] // 500), cv2.LINE_AA)
        cv2.circle(preview, p1, max(3, preview.shape[1] // 300), (0, 0, 255), -1)
        cv2.circle(preview, p2, max(3, preview.shape[1] // 300), (0, 0, 255), -1)
    if chest_points:
        p1, p2 = [tuple(map(lambda v: int(round(v)), point)) for point in chest_points]
        cv2.line(preview, p1, p2, (255, 80, 0), max(2, preview.shape[1] // 500), cv2.LINE_AA)
        cv2.circle(preview, p1, max(3, preview.shape[1] // 300), (255, 80, 0), -1)
        cv2.circle(preview, p2, max(3, preview.shape[1] // 300), (255, 80, 0), -1)
    diagnostics = {**diagnostics, "reasons": reasons, "confidence": "low" if reasons else "moderate",
                   "method": METHOD}
    return DemoMeasurement(body, chest, body_points, chest_points, mask, preview, diagnostics)


def simulated_qc(result: DemoMeasurement, scale_px_per_cm: float, standard: dict) -> dict:
    """Compare independent demo pixel estimates to asymmetric size tolerances.

    An older ``<pom>_tolerance`` key remains supported for existing callers,
    but separately specified lower/upper bounds always take precedence.
    """
    try:
        scale = float(scale_px_per_cm)
    except (TypeError, ValueError, OverflowError):
        scale = float("nan")
    valid_scale = math.isfinite(scale) and scale > 0
    rows = {}
    for name, pixels in (("body_length", result.body_length_px), ("chest_width", result.chest_width_px)):
        target = standard.get(name)
        common = standard.get(f"{name}_tolerance", 1.0)
        lower = standard.get(f"{name}_lower_tolerance", common)
        upper = standard.get(f"{name}_upper_tolerance", common)
        try:
            target = float(target)
            lower, upper = float(lower), float(upper)
            bounds_valid = (math.isfinite(target) and math.isfinite(lower) and
                            math.isfinite(upper) and lower >= 0 and upper >= 0)
        except (ValueError, TypeError, OverflowError):
            bounds_valid = False
        valid = pixels is not None and valid_scale and bounds_valid
        cm = pixels / scale if valid else None
        diff = cm - target if cm is not None else None
        status = ("PASS" if -lower - 1e-9 <= diff <= upper + 1e-9 else "FAIL") if diff is not None else "INCOMPLETE"
        rows[name] = {"pixels": pixels, "cm": cm, "expected_cm": target if bounds_valid else None,
                      "lower_tolerance_cm": lower if bounds_valid else None,
                      "upper_tolerance_cm": upper if bounds_valid else None,
                      "difference_cm": diff, "status": status}
    statuses = [row["status"] for row in rows.values()]
    # A known, out-of-tolerance required dimension is a failure even if another
    # required measurement is missing.
    overall = "FAIL" if "FAIL" in statuses else ("INCOMPLETE" if "INCOMPLETE" in statuses else "PASS")
    return {"measurements": rows, "overall_status": f"SIMULATED {overall}",
            "label": "DEMO ESTIMATE — NOT PHYSICALLY VERIFIED.", "method": result.method,
            "scale_px_per_cm": scale if valid_scale else None}

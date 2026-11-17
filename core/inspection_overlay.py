"""Visual quality inspection overlay rendering with high-contrast, accessible pass/fail annotations."""

from __future__ import annotations

import cv2
import numpy as np

from core.decision_engine import InspectionDecision
from core.measurement_models import CalibrationProfile


# Accessible BGR color palette
COLOR_PASS = (40, 180, 50)      # Vivid Green
COLOR_FAIL = (40, 40, 220)      # Strong Red
COLOR_INCOMPLETE = (30, 150, 230) # Amber / Orange
COLOR_NEUTRAL = (180, 180, 180) # Gray
COLOR_TEXT_BG = (20, 20, 20)    # Dark background for readable text
COLOR_WHITE = (255, 255, 255)


def render_inspection_overlay(
    image: np.ndarray,
    decision: InspectionDecision,
    dimension_points: dict[str, list[tuple[float, float]]] | None = None,
    calibration: CalibrationProfile | None = None,
    contour: np.ndarray | None = None,
    inspection_number: str | None = None,
    product_label: str | None = None,
) -> np.ndarray:
    """Produce an annotated BGR inspection image with dimension lines, tolerances, deviations, and status labels."""

    canvas = image.copy()
    h, w = canvas.shape[:2]
    points_map = dimension_points or {}

    # 1. Subtle contour highlight if provided
    if contour is not None:
        cv2.drawContours(canvas, [np.asarray(contour, dtype=np.int32)], -1, (70, 160, 90), 2)

    # 2. Draw Top Status Banner
    banner_height = max(44, int(h * 0.06))
    banner_color = (
        COLOR_PASS if decision.overall_status == "PASS"
        else (COLOR_FAIL if decision.overall_status == "FAIL" else COLOR_INCOMPLETE)
    )

    overlay = canvas.copy()
    cv2.rectangle(overlay, (0, 0), (w, banner_height), banner_color, -1)
    cv2.addWeighted(overlay, 0.85, canvas, 0.15, 0, canvas)

    # Banner text
    title_text = f"INSPECTION: {decision.overall_status}"
    if inspection_number:
        title_text = f"{inspection_number} | {title_text}"
    if product_label:
        title_text = f"{title_text} | {product_label}"

    cv2.putText(
        canvas,
        title_text,
        (16, int(banner_height * 0.68)),
        cv2.FONT_HERSHEY_SIMPLEX,
        max(0.55, w / 1600.0),
        COLOR_WHITE,
        2,
        cv2.LINE_AA,
    )

    # Calibration info on right of banner
    cal_text = (
        f"Calibrated ({calibration.pixels_per_cm:.1f} px/cm)"
        if (calibration and calibration.valid and calibration.pixels_per_cm)
        else "UNCALIBRATED"
    )
    (tw, _), _ = cv2.getTextSize(cal_text, cv2.FONT_HERSHEY_SIMPLEX, max(0.45, w / 1800.0), 1)
    cv2.putText(
        canvas,
        cal_text,
        (w - tw - 16, int(banner_height * 0.68)),
        cv2.FONT_HERSHEY_SIMPLEX,
        max(0.45, w / 1800.0),
        COLOR_WHITE,
        1,
        cv2.LINE_AA,
    )

    # 3. Draw Dimension Lines and Landmark Annotations
    font_scale = max(0.42, min(0.75, w / 1700.0))
    thickness = 2

    # Track text placement to prevent overlap
    legend_y = banner_height + 24
    drawn_points_count = 0

    for dim in decision.dimensions:
        pts = points_map.get(dim.dimension_name)
        color = COLOR_PASS if dim.status == "PASS" else (COLOR_FAIL if dim.status == "FAIL" else COLOR_NEUTRAL)

        if pts and len(pts) >= 2:
            p1 = (int(round(pts[0][0])), int(round(pts[0][1])))
            p2 = (int(round(pts[1][0])), int(round(pts[1][1])))

            # Draw measurement line with end caps
            cv2.line(canvas, p1, p2, color, thickness, cv2.LINE_AA)
            cv2.circle(canvas, p1, 4, color, -1)
            cv2.circle(canvas, p2, 4, color, -1)

            # Draw mid-point label
            mid_x = int((p1[0] + p2[0]) / 2)
            mid_y = int((p1[1] + p2[1]) / 2) - 8

            if dim.actual_cm is not None:
                lbl = (
                    f"{dim.dimension_name}: {dim.actual_cm:.1f} {dim.display_unit} "
                    f"[{dim.signed_deviation_cm:+.1f}] {dim.status}"
                )
            else:
                lbl = f"{dim.dimension_name}: UNAVAILABLE"

            _draw_text_with_bg(canvas, lbl, (mid_x, mid_y), font_scale, color, thickness=1)
            drawn_points_count += 1

        # If dimension doesn't have visual points or for overall legend on left
        line_desc = (
            f"{dim.dimension_name}: Act={dim.actual_cm if dim.actual_cm is not None else 'N/A'} {dim.display_unit} | "
            f"Tgt={dim.target_cm:.1f}+/-{dim.upper_tolerance_cm:.1f} {dim.display_unit} | "
            f"Dev={f'{dim.signed_deviation_cm:+.1f} {dim.display_unit}' if dim.signed_deviation_cm is not None else 'N/A'} | "
            f"[{dim.status}]"
        )

        _draw_text_with_bg(canvas, line_desc, (16, legend_y), font_scale * 0.9, color, thickness=1)
        legend_y += int(font_scale * 38) + 4

    # 4. Bottom footer
    footer_text = f"Compliance: {decision.compliance_score:.1f}% | AI Vision Size Inspection Desk"
    cv2.putText(
        canvas,
        footer_text,
        (16, h - 14),
        cv2.FONT_HERSHEY_SIMPLEX,
        max(0.40, w / 2000.0),
        (200, 200, 200),
        1,
        cv2.LINE_AA,
    )

    return canvas


def _draw_text_with_bg(
    img: np.ndarray,
    text: str,
    pos: tuple[int, int],
    font_scale: float,
    color: tuple[int, int, int],
    thickness: int = 1,
) -> None:
    """Draw anti-aliased text with a dark rounded-box background for maximum contrast."""
    x, y = pos
    font = cv2.FONT_HERSHEY_SIMPLEX
    (text_w, text_h), baseline = cv2.getTextSize(text, font, font_scale, thickness)

    h, w = img.shape[:2]
    # Bound within image
    x = max(4, min(x, w - text_w - 8))
    y = max(text_h + 8, min(y, h - baseline - 4))

    # Background rectangle
    cv2.rectangle(
        img,
        (x - 3, y - text_h - 4),
        (x + text_w + 4, y + baseline + 2),
        COLOR_TEXT_BG,
        -1,
    )
    # Border
    cv2.rectangle(
        img,
        (x - 3, y - text_h - 4),
        (x + text_w + 4, y + baseline + 2),
        color,
        1,
    )
    # Text
    cv2.putText(
        img,
        text,
        (x, y),
        font,
        font_scale,
        COLOR_WHITE,
        thickness,
        cv2.LINE_AA,
    )

"""Row-based garment geometry shared by frame review and chart proposals."""

import cv2
import numpy as np

from core.geometry import Point


def mask_rows(mask: np.ndarray) -> dict[int, list[tuple[int, int]]]:
    """Inclusive foreground runs on each occupied row, in working coordinates."""
    rows = {}
    for y in np.flatnonzero(mask.any(axis=1)):
        padded = np.pad(mask[y] != 0, 1)
        changes = np.flatnonzero(padded[1:] != padded[:-1])
        rows[int(y)] = [(int(a), int(b - 1)) for a, b in zip(changes[::2], changes[1::2])]
    return rows


def trouser_split(rows):
    """Find the top of a continuous central gap separating two upright legs."""
    top, bottom = min(rows), max(rows)
    height = bottom - top
    if height < 40:
        return None
    solid = [r[0] for y, r in rows.items() if y <= top + height * 0.18 and len(r) == 1]
    if len(solid) < height * 0.1:
        return None
    left, right = np.median(solid, axis=0)
    width = right - left
    if width < 20:
        return None
    for y in range(top + round(height * 0.18), top + round(height * 0.60)):
        runs = rows.get(y, [])
        if len(runs) != 2:
            continue
        gap_left, gap_right = runs[0][1], runs[1][0]
        if not left + width * 0.20 < (gap_left + gap_right) / 2 < right - width * 0.20:
            continue
        end = bottom - max(3, round(height * 0.06))
        if all(len(rows.get(i, [])) == 2 for i in range(y, end + 1)):
            return y
    return None


def row_span(rows, y, *, leg=False):
    runs = rows.get(int(y), [])
    if len(runs) != (2 if leg else 1):
        return None
    left, right = runs[0]
    return ((left, y), (right, y)) if right - left >= 2 else None


def offset_span(rows, name, settings, scale, origin, *, leg=False, direction=1):
    if name not in settings or scale is None:
        return None
    amount = settings[name]["offset_cm"] * scale
    return row_span(rows, origin + direction * round(amount), leg=leg)


def shirt_armhole_row(rows):
    """Find the symmetric sleeve-to-torso transition on a flat upright shirt."""
    if not rows:
        return None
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


def shirt_neckline_joins(rows, armhole, hem):
    """Find a central neckline notch with two visible shoulder-side joins."""
    if not rows or not armhole or not hem:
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


def shirt_body_length_span(rows, armhole, hem):
    """Return the high-shoulder-to-hem vertical POM only when its notch is visible."""
    joins = shirt_neckline_joins(rows, armhole, hem)
    if not joins:
        return None
    shoulder_x = joins[0][0]
    column = [y for y, runs in rows.items() if any(left <= shoulder_x <= right for left, right in runs)]
    if not column:
        return None
    top_y, hem_y = min(column), max(column)
    if top_y > min(rows) + max(4, round((max(rows) - min(rows)) * 0.12)) or hem_y <= armhole:
        return None
    return ((float(shoulder_x), float(top_y)), (float(shoulder_x), float(hem_y)))


def shirt_chest_span(rows, armhole, offset_px):
    """Locate only the configured offset below the armhole, on a torso-only row."""
    if not rows or armhole is None or not np.isfinite(offset_px) or offset_px <= 0:
        return None
    top, bottom = min(rows), max(rows)
    y = armhole + round(offset_px)
    if y <= armhole or y >= top + 0.68 * (bottom - top):
        return None
    candidate = row_span(rows, y)
    if candidate is None:
        return None
    torso_widths = [right - left for row, runs in rows.items()
                    if armhole + 2 <= row <= top + 0.62 * (bottom - top) and len(runs) == 1
                    for left, right in runs]
    if not torso_widths:
        return None
    reference_width = float(np.median(torso_widths))
    width = candidate[1][0] - candidate[0][0]
    if not 0.55 * reference_width <= width <= 1.25 * reference_width:
        return None
    reference_centers = [((left + right) / 2) for row, runs in rows.items()
                         if armhole + 2 <= row <= top + 0.62 * (bottom - top) and len(runs) == 1
                         for left, right in runs]
    center = float(np.median(reference_centers))
    if abs((candidate[0][0] + candidate[1][0]) / 2 - center) > 0.15 * reference_width:
        return None
    return candidate


def trouser_paths(rows, split, settings, scale):
    """Build paths on an upright trouser outline with an established leg split."""
    top, bottom = min(rows), max(rows)
    band_reference = row_span(rows, top + max(2, round((bottom - top) * 0.025)))
    if band_reference is None:
        return {}
    band_width = band_reference[1][0] - band_reference[0][0]
    band = next((span for y in range(top, band_reference[0][1] + 1)
                 if (span := row_span(rows, y)) and span[1][0] - span[0][0] >= 0.90 * band_width), None)
    if band is None:
        return {}
    first_leg = next((y for y in range(split, bottom) if row_span(rows, y, leg=True)), None)
    if first_leg is None:
        return {}
    stable_cuff = row_span(rows, bottom - max(3, round((bottom - top) * 0.06)), leg=True)
    if stable_cuff is None:
        return {}
    cuff_width = stable_cuff[1][0] - stable_cuff[0][0]
    cuff = next((span for y in range(bottom, stable_cuff[0][1] - 1, -1)
                 if (span := row_span(rows, y, leg=True))
                 and span[1][0] - span[0][0] >= 0.85 * cuff_width), stable_cuff)
    inner_first = rows[first_leg][0][1]
    crotch = ((inner_first + rows[first_leg][1][0]) / 2, split - 1)
    # Trace each different silhouette edge. Internal seam placement needs review.
    outer = [(runs[0][0], y) for y, runs in rows.items() if band[0][1] <= y <= cuff[0][1]]
    inner = [(rows[y][0][1], y) for y in range(first_leg, cuff[1][1] + 1)
             if len(rows.get(y, [])) == 2]
    paths = {
        "flat_waist_width": band,
        "hip_width": offset_span(rows, "hip_width", settings, scale, band[0][1]),
        "upper_thigh_width": offset_span(rows, "upper_thigh_width", settings, scale, split - 1, leg=True),
        "knee_width": offset_span(rows, "knee_width", settings, scale, split - 1, leg=True),
        "leg_opening_width": cuff,
        "inseam_length": (crotch, *_simplify(inner)),
        "outseam_length": _simplify(outer),
        "overall_length": (band[0], (band[0][0], bottom)),
    }
    return {name: path for name, path in paths.items() if path}


def _simplify(points) -> tuple[Point, ...]:
    simplified = cv2.approxPolyDP(np.asarray(points, dtype=np.int32), 1.0, False).reshape(-1, 2).tolist()
    if len(simplified) == 2 and len(points) > 2:
        simplified.insert(1, points[len(points) // 2])
    return tuple(map(tuple, simplified))

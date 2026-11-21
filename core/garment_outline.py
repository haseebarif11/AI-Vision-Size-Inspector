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

"""Explicit formula-based cuboid volume, separate from image vision measurements."""

from __future__ import annotations

import math


def cuboid_volume_cm3(length_cm: float, width_cm: float, height_cm: float) -> float:
    """Calculate L×W×H only from three independently supplied positive dimensions."""
    dims = (float(length_cm), float(width_cm), float(height_cm))
    if not all(math.isfinite(value) and value > 0 for value in dims):
        raise ValueError("Length, width, and height must be finite positive centimetre values.")
    return dims[0] * dims[1] * dims[2]

"""Category-aware dimension choices for the sportswear-first specification UI."""

from __future__ import annotations


CATEGORY_DIMENSIONS: dict[str, tuple[str, ...]] = {
    "sportswear": ("Chest width", "Body length", "Shoulder width", "Sleeve length", "Neck", "Waist", "Overall length", "Overall width", "Planar area", "Perimeter"),
    "garment": ("Chest width", "Body length", "Shoulder width", "Sleeve length", "Neck", "Waist", "Overall length", "Overall width", "Planar area", "Perimeter"),
    "packaging": ("Overall length", "Overall width", "Planar area", "Perimeter", "Diameter"),
    "manufacturing": ("Overall length", "Overall width", "Planar area", "Perimeter", "Diameter"),
    "agriculture": ("Overall length", "Overall width", "Planar area", "Perimeter", "Diameter"),
    "custom": ("Overall length", "Overall width", "Planar area", "Perimeter", "Diameter"),
}


def dimensions_for_category(category: str | None) -> tuple[str, ...]:
    """Return suitable specification names; unknown categories get generic 2D measures."""
    normalized = str(category or "custom").strip().lower()
    return CATEGORY_DIMENSIONS.get(normalized, CATEGORY_DIMENSIONS["custom"])

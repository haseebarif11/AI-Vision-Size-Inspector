"""Shared inspection widgets. Controls here write real session state."""

from __future__ import annotations

from typing import Callable

import cv2
import numpy as np
import streamlit as st

from core.errors import VisionError
from core.image_processing import bgr_to_rgb
from core.measurement_models import UNCALIBRATED_BANNER, Measurement


def guard(action: Callable):
    try:
        return action()
    except VisionError as exc:
        st.error(exc.message)
        return None


def show_bgr(image: np.ndarray, caption: str) -> None:
    st.image(bgr_to_rgb(image), caption=caption, use_container_width=True)


def fit_rgb(image_rgb: np.ndarray, max_width: int = 860) -> tuple[np.ndarray, float]:
    height, width = image_rgb.shape[:2]
    if width <= max_width:
        return image_rgb, 1.0
    scale = max_width / float(width)
    resized = cv2.resize(image_rgb, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_AREA)
    return resized, scale


def collect_points(image_bgr: np.ndarray, key: str, expected: int, instruction: str, *,
                   inline_coordinates: bool = False, max_width: int = 860) -> list[tuple[float, float]]:
    """Collect click or typed points in the original image's pixel coordinates."""

    state_key = f"{key}_points"
    last_key = f"{key}_last_click"
    st.session_state.setdefault(state_key, [])
    st.caption(instruction)
    rgb = bgr_to_rgb(image_bgr)
    display, scale = fit_rgb(rgb, max_width=max_width)
    preview = display.copy()
    for index, (x_pos, y_pos) in enumerate(st.session_state[state_key][:expected]):
        center = (int(round(x_pos * scale)), int(round(y_pos * scale)))
        cv2.circle(preview, center, 6, (220, 50, 40), -1)
        cv2.putText(preview, str(index + 1), (center[0] + 6, center[1] - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (20, 20, 20), 2)
    generation = st.session_state.get(f"{key}_generation", 0)
    picker_key = f"{key}_picker_{generation}" if max_width == 860 else f"{key}_picker_{generation}_{max_width}"
    click = _click(preview, picker_key)
    if click and "x" in click and "y" in click:
        signature = (int(click["x"]), int(click["y"]))
        if st.session_state.get(last_key) != signature and len(st.session_state[state_key]) < expected:
            st.session_state[last_key] = signature
            st.session_state[state_key].append((signature[0] / scale, signature[1] / scale))
            st.rerun()
    points: list[tuple[float, float]] = list(st.session_state[state_key][:expected])
    st.write(f"Points recorded: {len(points)} of {expected}")
    if points:
        st.dataframe(
            [{"point": index + 1, "x": round(point[0], 1), "y": round(point[1], 1)} for index, point in enumerate(points)],
            hide_index=True,
            use_container_width=True,
        )
    with (st.container() if inline_coordinates else st.expander("Type a point instead of clicking")):
        if inline_coordinates:
            st.caption("Type a point instead of clicking")
        typed_x = st.number_input("X pixel", min_value=0.0, max_value=float(image_bgr.shape[1] - 1), value=0.0, key=f"{key}_tx")
        typed_y = st.number_input("Y pixel", min_value=0.0, max_value=float(image_bgr.shape[0] - 1), value=0.0, key=f"{key}_ty")
        if st.button("Add typed point", key=f"{key}_add_typed"):
            if len(st.session_state[state_key]) >= expected:
                st.warning(f"Clear the points before adding more than {expected}.")
            else:
                st.session_state[state_key].append((float(typed_x), float(typed_y)))
                st.rerun()
    if st.button("Clear points", key=f"{key}_clear"):
        reset_points(key)
        st.rerun()
    return points


def reset_points(key: str) -> None:
    st.session_state[f"{key}_points"] = []
    st.session_state[f"{key}_last_click"] = None
    generation_key = f"{key}_generation"
    st.session_state[generation_key] = st.session_state.get(generation_key, 0) + 1


def _click(image_rgb: np.ndarray, key: str):
    try:
        from streamlit_image_coordinates import streamlit_image_coordinates
    except ImportError:
        st.info("The click component is not installed. Type the pixel coordinates instead.")
        return None
    return streamlit_image_coordinates(image_rgb, key=key)


def format_measurement(item: Measurement) -> dict[str, str]:
    if item.unit_note == "deg" and item.value_px is not None:
        pixel = f"{item.value_px:.1f}°"
        physical = "—"
    elif item.unit_note == "count" and item.value_px is not None:
        pixel = f"{int(item.value_px)}"
        physical = "—"
    elif item.unit_note == "ratio" and item.value_px is not None:
        pixel = f"{item.value_px:.3f}"
        physical = "—"
    elif item.value_px is None:
        pixel = "—"
        physical = "—"
    else:
        pixel = f"{item.value_px:.1f} px"
        if item.physical_valid and item.value_cm is not None:
            suffix = " cm²" if item.unit_note == "cm2" else " cm"
            physical = f"{item.value_cm:.2f}{suffix}"
        elif UNCALIBRATED_BANNER in item.quality_note:
            physical = UNCALIBRATED_BANNER
        else:
            physical = "—"
    return {
        "Measurement": item.label,
        "Method": item.method,
        "Pixels": pixel,
        "Centimetres": physical,
        "Approximate": "Yes" if item.approximate else "No",
        "Accepted": "Yes" if item.valid else "No",
        "Note": item.quality_note,
    }


def measurement_table(items: list[Measurement]) -> None:
    if not items:
        st.info("No measurements have been calculated for this frame.")
        return
    st.dataframe([format_measurement(item) for item in items], hide_index=True, use_container_width=True)

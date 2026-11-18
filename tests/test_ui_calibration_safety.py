from __future__ import annotations

import numpy as np
import pytest

from streamlit.testing.v1 import AppTest

import database.engine as database_engine
from database.engine import build_engine, init_db
from ui.studio import _valid_reference_length
from core.annotation import annotate
from core.measurement_models import Measurement


@pytest.mark.parametrize("value", [None, "", 0, -1, float("nan"), float("inf"), "bad"])
def test_manual_reference_length_rejects_missing_nonpositive_or_nonfinite(value):
    assert not _valid_reference_length(value)


@pytest.mark.parametrize("value", [0.001, 1, 10.5])
def test_manual_reference_length_accepts_explicit_positive_finite_value(value):
    assert _valid_reference_length(value)


def test_studio_requires_explicit_reference_confirmation_and_resets_new_frame(tmp_path, monkeypatch):
    engine = build_engine(f"sqlite:///{(tmp_path / 'studio-safe.db').as_posix()}")
    init_db(engine)
    factory = database_engine.sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", factory)

    app = AppTest.from_file("app.py").run(timeout=60)
    app.session_state["page"] = "Measurement Studio"
    app.session_state["captured_bgr"] = np.full((120, 160, 3), 240, dtype=np.uint8)
    app.session_state["source_name"] = "sample-one.png"
    app.session_state["camera_id"] = "sample"
    app.session_state["capture_source_type"] = "synthetic"
    app.session_state["capture_timestamp"] = 1.0
    # Simulate stale widget values from an older Streamlit session.
    app.session_state["manual_two_point_length_cm"] = 25.0
    app.session_state["manual_two_point_length_confirmed"] = True
    app.session_state["manual_rectangle_width_cm"] = 30.0
    app = app.run(timeout=60)

    assert not app.exception
    length = next(widget for widget in app.number_input if widget.label == "Known length (cm)")
    assert length.value == 0.0
    assert any("Enter the real physical distance between the two calibration points" in item.value for item in app.caption)
    validate = next(widget for widget in app.button if widget.label == "Validate two-point calibration")
    assert validate.disabled

    # A deliberate value alone is still blocked until the confirmation is checked.
    length.set_value(12.5)
    app = app.run(timeout=60)
    validate = next(widget for widget in app.button if widget.label == "Validate two-point calibration")
    assert validate.disabled

    # Loading a different sample exercises the real frame-store/reset path.
    app.session_state["manual_two_point_length_cm"] = 12.5
    app.session_state["manual_two_point_length_confirmed"] = True
    app = next(widget for widget in app.button if widget.label == "Load sample").click().run(timeout=60)
    app = app.run(timeout=60)
    assert app.session_state["manual_two_point_length_cm"] == 0.0
    assert app.session_state["manual_two_point_length_confirmed"] is False
    engine.dispose()


def test_valid_manual_calibration_requires_confirmation_then_accepts(tmp_path, monkeypatch):
    engine = build_engine(f"sqlite:///{(tmp_path / 'studio-accept.db').as_posix()}")
    init_db(engine)
    factory = database_engine.sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", factory)
    app = AppTest.from_file("app.py").run(timeout=60)
    app.session_state["page"] = "Measurement Studio"
    app.session_state["captured_bgr"] = np.full((120, 160, 3), 240, dtype=np.uint8)
    app.session_state["source_name"] = "sample-calibration.png"
    app.session_state["camera_id"] = "sample"
    app.session_state["capture_source_type"] = "synthetic"
    app.session_state["capture_timestamp"] = 1.0
    app = app.run(timeout=60)
    app.session_state["two_point_points"] = [(10.0, 20.0), (110.0, 20.0)]
    app = app.run(timeout=60)
    next(widget for widget in app.number_input if widget.label == "Known length (cm)").set_value(10.0)
    app = app.run(timeout=60)
    assert next(widget for widget in app.button if widget.label == "Validate two-point calibration").disabled
    next(widget for widget in app.checkbox if "I measured this reference distance" in widget.label).check()
    app = app.run(timeout=60)
    validate = next(widget for widget in app.button if widget.label == "Validate two-point calibration")
    assert not validate.disabled
    app = validate.click().run(timeout=60)
    assert not app.exception
    assert app.session_state["calibration"].valid
    engine.dispose()


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear))


def _contrast(foreground: str, background: str) -> float:
    first, second = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (first + 0.05) / (second + 0.05)


def test_application_palette_meets_wcag_aa_for_main_and_sidebar_text():
    assert _contrast("#142033", "#ffffff") >= 4.5
    assert _contrast("#e2e8f0", "#0f172a") >= 4.5
    assert _contrast("#ffffff", "#115e59") >= 4.5
    assert _contrast("#475569", "#ffffff") >= 4.5
    assert _contrast("#526174", "#f1f5f9") >= 4.5
    for status_color in ("#166534", "#b91c1c", "#92400e"):
        assert _contrast(status_color, "#ffffff") >= 4.5


@pytest.mark.parametrize("background", [20, 240])
def test_measurement_labels_have_contrasting_background_on_dark_and_light_images(background):
    image = np.full((100, 140, 3), background, dtype=np.uint8)
    measurement = Measurement(
        name="overall_width", label="Width", value_px=80, value_cm=20.0,
        method="test", valid=True, physical_valid=True, approximate=False,
        quality_note="", points=[(20, 50), (100, 50)],
    )
    result = annotate(image, measurements=[measurement])
    # The white label plate has dark ink; the line core uses a bright distinct color.
    label_roi = result[28:44, 56:134]
    assert np.count_nonzero(np.all(label_roi > 235, axis=2)) > 20
    assert np.count_nonzero(np.all(label_roi < 80, axis=2)) > 1
    assert tuple(result[50, 60]) == (30, 220, 250)

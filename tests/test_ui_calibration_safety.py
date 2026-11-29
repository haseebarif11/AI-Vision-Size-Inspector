from __future__ import annotations

from dataclasses import replace

import cv2
import numpy as np
import pytest
import streamlit as st

from streamlit.testing.v1 import AppTest

import database.engine as database_engine
from database.engine import build_engine, init_db
from ui.studio import _valid_reference_length
from core.annotation import annotate
from core.calibration import aruco_available, calibrate_two_point
from core.calibration_provenance import frame_identity
from core.calibration_target import TARGET_DICTIONARY, TARGET_ID, TARGET_SOURCE
from core.measurement_models import Measurement
from tests.synthetic_images import separate_reference_scene, shirt_with_visible_joins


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

    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["page"] = "Measurement Studio"
    app.session_state["calibration_method"] = "Manual scale from known length"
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
    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["page"] = "Measurement Studio"
    app.session_state["calibration_method"] = "Manual scale from known length"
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


def test_streamlit_uploaded_image_change_clears_frame_bound_physical_calibration(tmp_path, monkeypatch):
    engine = build_engine(f"sqlite:///{(tmp_path / 'upload-calibration-isolation.db').as_posix()}")
    init_db(engine)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(engine))

    width, height = 320, 240
    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    first = frame_identity("first-upload.png", "upload:first-upload.png", 1.0, width, height)
    profile = calibrate_two_point((10, 10), (210, 10), 10,
                                  camera_id="upload:first-upload.png", image_size=(width, height))
    app.session_state["captured_bgr"] = np.full((height, width, 3), 230, dtype=np.uint8)
    app.session_state["source_name"] = "first-upload.png"
    app.session_state["camera_id"] = "upload:first-upload.png"
    app.session_state["capture_source_type"] = "image_upload"
    app.session_state["capture_timestamp"] = 1.0
    app.session_state["calibration"] = profile
    app.session_state["manual_calibration_frame"] = first
    app.session_state["garment_body_length_points"] = [(40.0, 20.0), (40.0, 200.0)]
    app = app.run(timeout=60)
    assert not app.exception
    assert app.session_state["calibration"].valid

    app.session_state["captured_bgr"] = np.full((height, width, 3), 210, dtype=np.uint8)
    app.session_state["source_name"] = "second-upload.png"
    app.session_state["camera_id"] = "upload:second-upload.png"
    app.session_state["capture_timestamp"] = 2.0
    app = app.run(timeout=60)
    assert not app.exception
    assert app.session_state["calibration"] is None
    assert app.session_state["manual_calibration_frame"] is None
    assert app.session_state["garment_body_length_points"] == []
    engine.dispose()


def test_upload_switch_never_reuses_first_image_calibration(tmp_path, monkeypatch):
    engine = build_engine(f"sqlite:///{(tmp_path / 'upload-scale-isolation.db').as_posix()}")
    init_db(engine)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(engine))
    width, height = 320, 240
    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    image_a = frame_identity("shirt-a.png", "upload:shirt-a.png", 1.0, width, height)
    profile = calibrate_two_point((10, 10), (210, 10), 10,
                                  camera_id="upload:shirt-a.png", image_size=(width, height))
    app.session_state["captured_bgr"] = np.full((height, width, 3), 220, dtype=np.uint8)
    app.session_state["source_name"] = "shirt-a.png"
    app.session_state["camera_id"] = "upload:shirt-a.png"
    app.session_state["capture_timestamp"] = 1.0
    app.session_state["capture_source_type"] = "image_upload"
    app.session_state["calibration"] = profile
    app.session_state["manual_calibration_frame"] = image_a
    app.session_state["garment_measurement_mode"] = "REAL MEASUREMENT"
    app.run(timeout=60)
    assert app.session_state["calibration"].pixels_per_cm == pytest.approx(20)

    app.session_state["captured_bgr"] = np.full((height, width, 3), 200, dtype=np.uint8)
    app.session_state["source_name"] = "shirt-b.png"
    app.session_state["camera_id"] = "upload:shirt-b.png"
    app.session_state["capture_timestamp"] = 2.0
    app.session_state["capture_source_type"] = "image_upload"
    app = app.run(timeout=60)
    assert not app.exception
    assert app.session_state["calibration"] is None
    assert app.session_state["manual_calibration_frame"] is None
    engine.dispose()


def test_review_withholds_chest_without_approved_offset_and_preserves_manual_tools(tmp_path, monkeypatch):
    engine = build_engine(f"sqlite:///{(tmp_path / 'review-units.db').as_posix()}")
    init_db(engine)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(engine))
    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["captured_bgr"] = shirt_with_visible_joins(smooth_shoulders=True)
    app.session_state["source_name"] = "calibrated-shirt.png"
    app.session_state["camera_id"] = "sample"
    app.session_state["capture_source_type"] = "synthetic"
    app.session_state["capture_timestamp"] = 1.0
    app.session_state["calibration_method"] = "Manual scale from known length"
    app.run(timeout=60)
    next(widget for widget in app.button if widget.label == "Measure object").click().run(timeout=60)
    assert not app.exception

    def garment_rows():
        return next(table.value.set_index("Measurement") for table in app.dataframe
                    if "Measurement" in table.value and "Chest width" in table.value["Measurement"].values)

    assert garment_rows().loc["Chest width", "Method"] == "UNAVAILABLE"
    assert garment_rows().loc["Chest width", "Pixels"] == "—"

    app.session_state["two_point_points"] = [(10.0, 20.0), (110.0, 20.0)]
    app.run(timeout=60)
    next(widget for widget in app.number_input if widget.label == "Known length (cm)").set_value(10.0)
    next(widget for widget in app.checkbox if "I measured this reference distance" in widget.label).check()
    next(widget for widget in app.checkbox if widget.label == "Reference is a separate object").uncheck()
    app.run(timeout=60)
    next(widget for widget in app.button if widget.label == "Validate two-point calibration").click().run(timeout=60)
    assert not app.exception
    rows = garment_rows()
    assert rows.loc["Chest width", "Method"] == "UNAVAILABLE"
    assert rows.loc["Chest width", "Centimetres"] == "—"
    for side in ("left", "right"):
        sleeve = rows.loc[f"Sleeve length ({side})"]
        assert sleeve["Method"] == "REVIEW_REQUIRED" and sleeve["Accepted"] == "No"
        assert sleeve["Pixels"].endswith(" px") and sleeve["Centimetres"] == "—"
        opening = rows.loc[f"Sleeve opening width ({side})"]
        assert opening["Method"] == "AUTO"
        assert opening["Pixels"].endswith(" px") and opening["Centimetres"].endswith(" cm")
    next(widget for widget in app.checkbox if widget.label == "Correct or add garment measurements").check().run(timeout=60)
    app.session_state["garment_sleeve_length_left_points"] = [(150.0, 99.0), (86.0, 137.0)]
    app.run(timeout=60)
    next(widget for widget in app.button if widget.label == "Save manual measurement").click().run(timeout=60)
    assert not app.exception
    left = garment_rows().loc["Sleeve length (left)"]
    assert left["Method"] == "MANUAL"
    assert left["Centimetres"] == "7.44 cm"
    opening = garment_rows().loc["Sleeve opening width (left)"]
    assert opening["Method"] == "REVIEW_REQUIRED" and opening["Centimetres"] == "—"
    engine.dispose()


def test_studio_recalibrates_same_photo_from_three_to_twenty_centimetres(tmp_path, monkeypatch):
    engine = build_engine(f"sqlite:///{(tmp_path / 'reference-scale.db').as_posix()}")
    init_db(engine)
    factory = database_engine.sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", factory)

    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["captured_bgr"] = separate_reference_scene()
    app.session_state["source_name"] = "scale-test.jpg"
    app.session_state["camera_id"] = "upload:scale-test.jpg"
    app.session_state["capture_source_type"] = "image_upload"
    app.session_state["capture_timestamp"] = 1.0
    app.run(timeout=60)
    app.radio(key="calibration_method").set_value("Manual scale from known length").run(timeout=60)
    points = [(30.0, 50.0), (350.0, 50.0)]
    app.session_state["two_point_points"] = points
    app.run(timeout=60)
    app.checkbox(key="manual_two_point_length_confirmed").check().run(timeout=60)

    results = []
    for cm in (3, 20):
        app.number_input(key="manual_two_point_length_cm").set_value(cm).run(timeout=60)
        next(widget for widget in app.button if widget.label == "Validate two-point calibration").click().run(timeout=60)
        assert not app.exception
        profile = app.session_state["calibration"]
        assert profile.reference_points == points
        assert profile.pixels_per_cm == pytest.approx(320 / cm)
        assert profile.exclude_reference_object
        result = app.session_state["inspection"]
        assert result.segmentation.accuracy_claim
        assert result.segmentation.object_count == 1
        metrics = {item.name: item for item in result.geometry.measurements}
        axes = [metrics["outline_length"], metrics["outline_width"]]
        pixels = [item.value_px for item in axes]
        lengths = [item.value_cm for item in axes]
        assert pixels == pytest.approx([240, 120], abs=3)
        assert lengths == pytest.approx([px * cm / 320 for px in pixels])
        results.append((pixels, lengths))
    assert results[0][0] == results[1][0]
    assert results[1][1] == pytest.approx([value * 20 / 3 for value in results[0][1]])
    engine.dispose()


@pytest.mark.skipif(not aruco_available(), reason="This OpenCV build has no ArUco detector")
@pytest.mark.parametrize("app_target", [True, False])
def test_studio_requires_operator_to_calibrate_marker(tmp_path, monkeypatch, app_target):
    engine = build_engine(f"sqlite:///{(tmp_path / 'studio-marker.db').as_posix()}")
    init_db(engine)
    factory = database_engine.sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", factory)

    dictionary_name = TARGET_DICTIONARY if app_target else "DICT_4X4_50"
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, dictionary_name))
    side = 101 if app_target else 120
    marker = cv2.aruco.generateImageMarker(dictionary, TARGET_ID if app_target else 0, side)
    gray = np.full((350, 640), 25, dtype=np.uint8)
    margin = round(side / 8)
    gray[75-margin:75+side+margin, 45-margin:45+side+margin] = 255
    gray[75:75+side, 45:45+side] = marker
    cv2.rectangle(gray, (300, 120), (500, 210), 225, cv2.FILLED)
    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    assert app.radio(key="page").value == "Measurement Studio"
    app.session_state["captured_bgr"] = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    app.session_state["source_name"] = "marker-test.png"
    app.session_state["camera_id"] = "upload:marker-test.png"
    app.session_state["capture_source_type"] = "image_upload"
    app.session_state["capture_timestamp"] = 1.0
    identity = frame_identity("marker-test.png", "upload:marker-test.png", 1.0, 640, 350)
    old_profile = calibrate_two_point((10, 10), (110, 10), 10, image_size=(640, 350))
    old_source = TARGET_SOURCE if app_target else "station"
    app.session_state["calibration"] = replace(old_profile, source=old_source)
    app.session_state["calibration_method"] = "Printed target (automatic)" if app_target else "Saved station"
    app.session_state["manual_calibration_frame"] = identity
    if not app_target:
        app.session_state["station_calibration_profile_id"] = 1
    app.run(timeout=60)
    method = app.radio(key="calibration_method")
    assert method.options == ["ArUco marker", "Calibration grid", "Manual scale from known length", "Known rectangle"]
    assert method.value == "Manual scale from known length"
    assert app.session_state["calibration"] is None
    assert app.session_state["station_calibration_profile_id"] is None
    next(widget for widget in app.button if widget.label == "Measure object").click().run(timeout=60)
    assert app.session_state["calibration"] is None
    assert not app.session_state["inspection"].calibrated
    assert not any(widget.label == "Restore printed-target calibration" for widget in app.button)
    assert not app.exception
    if app_target:
        engine.dispose()
        return
    app.radio(key="calibration_method").set_value("ArUco marker").run(timeout=60)
    assert next(widget for widget in app.button if widget.label == "Detect marker and calibrate").disabled
    app.number_input(key="manual_aruco_size_cm").set_value(5.95).run(timeout=60)
    next(widget for widget in app.button if widget.label == "Detect marker and calibrate").click().run(timeout=60)
    next(widget for widget in app.button if widget.label == "Measure object").click().run(timeout=60)
    assert not app.exception
    assert app.session_state["calibration"].valid
    result = app.session_state["inspection"]
    assert result.segmentation.object_count == 1
    assert result.geometry.rotated_length_cm == pytest.approx(10.0, abs=0.1)
    assert result.geometry.rotated_width_cm == pytest.approx(4.5, abs=0.1)
    assert {metric.label for metric in app.metric} == {"Length", "Width"}
    next(widget for widget in app.button if widget.label == "Clear active calibration").click().run(timeout=60)
    assert app.session_state["inspection"] is None
    next(widget for widget in app.button if widget.label == "Measure object").click().run(timeout=60)
    assert all(metric.value.endswith("px") for metric in app.metric)
    engine.dispose()


@pytest.mark.parametrize("calibrated, expected", [(False, "50.0 px"), (True, "5.00 cm")])
def test_two_point_distance_appears_after_second_click(tmp_path, monkeypatch, calibrated, expected):
    engine = build_engine(f"sqlite:///{(tmp_path / 'studio-distance.db').as_posix()}")
    init_db(engine)
    factory = database_engine.sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", factory)
    click = {}
    monkeypatch.setattr("ui.components._click", lambda image, key: click if key.startswith("distance_picker_") else None)

    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["captured_bgr"] = np.full((120, 160, 3), 240, dtype=np.uint8)
    app.session_state["source_name"] = "distance.png"
    app.session_state["camera_id"] = "upload:distance.png"
    app.session_state["capture_source_type"] = "image_upload"
    app.session_state["capture_timestamp"] = 1.0
    if calibrated:
        app.session_state["calibration"] = calibrate_two_point((10, 10), (110, 10), 10, image_size=(160, 120))
        app.session_state["manual_calibration_frame"] = frame_identity("distance.png", "upload:distance.png", 1.0, 160, 120)
    app.run(timeout=60)
    app.radio(key="measurement_mode").set_value("Two-point distance").run(timeout=60)
    click.update(x=20, y=30)
    app.run(timeout=60)
    assert not app.metric
    click.update(x=50, y=70)
    app.run(timeout=60)
    assert not app.exception
    assert app.session_state["inspection"] is None
    assert [(metric.label, metric.value) for metric in app.metric] == [("Distance", expected)]
    assert not any("Known length" in widget.label for widget in app.tabs[2].number_input)
    click.clear()
    app.button(key="distance_clear").click().run(timeout=60)
    assert not app.metric
    assert app.session_state["distance_measurement"] is None
    engine.dispose()


@pytest.mark.parametrize("paper_like", [True, False])
def test_upload_measures_four_sided_sheet_immediately_and_clears_failed_replacement(tmp_path, monkeypatch, paper_like):
    from io import BytesIO

    engine = build_engine(f"sqlite:///{(tmp_path / 'studio-upload.db').as_posix()}")
    init_db(engine)
    factory = database_engine.sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", factory)

    sheet = np.full((600, 420, 3), 40, dtype=np.uint8)
    corners = np.array([(60, 90), (340, 96), (355, 450), (65, 472)], dtype=np.int32)
    cv2.fillConvexPoly(sheet, corners, (220, 220, 220) if paper_like else (110, 190, 235))
    cv2.circle(sheet, (175, 292), 65, (140, 140, 140), thickness=-1)
    ok, encoded = cv2.imencode(".jpg", sheet)
    assert ok

    upload = BytesIO(encoded.tobytes())
    upload.name = "sheet.jpg"
    pending = True
    original_uploader = st.file_uploader

    def file_uploader(*args, key=None, on_change=None, **kwargs):
        nonlocal pending
        if key != "measurement_photo":
            return original_uploader(*args, key=key, on_change=on_change, **kwargs)
        if pending:
            pending = False
            on_change()
        return upload

    monkeypatch.setattr(st, "file_uploader", file_uploader)
    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    assert not app.exception
    bundle = app.session_state["inspection"]
    assert bundle.segmentation.object_count == 1
    assert len(bundle.geometry.outline_corners) == 4
    edges = np.linalg.norm(np.roll(corners, -1, axis=0) - corners, axis=1)
    measured = {item.name: item.value_px for item in bundle.geometry.measurements}
    assert measured["outline_length"] == pytest.approx(float((edges[1] + edges[3]) / 2), abs=3)
    assert measured["outline_width"] == pytest.approx(float((edges[0] + edges[2]) / 2), abs=3)
    observed = {metric.label: metric.value for metric in app.tabs[0].metric}
    if paper_like:
        assert observed == {"Estimated length": "29.7 cm", "Estimated width": "21 cm"}
        assert any("Assumes A4 paper" in item.value for item in app.tabs[0].caption)
    else:
        assert observed == {"Length": f"{measured['outline_length']:.1f} px",
                            "Width": f"{measured['outline_width']:.1f} px"}
    assert not app.tabs[1].warning
    assert not app.tabs[1].error
    assert not any(widget.label == "Detect printed target" for widget in app.tabs[1].button)
    assert all(item.value_cm is None for item in bundle.geometry.measurements)
    stamp = app.session_state["capture_timestamp"]
    app.run(timeout=60)
    assert app.session_state["capture_timestamp"] == stamp

    upload = BytesIO(b"not a JPEG")
    upload.name = "broken.jpg"
    pending = True
    app.run(timeout=60)
    assert not app.exception
    assert app.error
    assert app.session_state["captured_bgr"] is None
    assert app.session_state["inspection"] is None
    assert not app.tabs[0].metric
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
    assert _contrast("#142033", "#e8edf4") >= 4.5
    assert _contrast("#134e4a", "#ccfbf1") >= 4.5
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

import cv2
import numpy as np
import pytest

from core.demo_garment_measurement import inspect_tshirt, simulated_qc


def shirt_scene(*, navy=False, size=(360, 280), sleeve_angle=0):
    h, w = size
    bg = 235 if navy else 205
    fg = 25 if navy else 245
    image = np.full((h, w, 3), bg, np.uint8)
    mask = np.zeros((h, w), np.uint8)
    torso = np.array([[90, 70], [120, 55], [160, 55], [190, 70],
                      [190, 300], [90, 300]], np.int32)
    cv2.fillPoly(mask, [torso], 255)
    dy = sleeve_angle
    left = np.array([[90, 70], [48, 83 + dy], [20, 140 + dy], [45, 160 + dy], [105, 115]], np.int32)
    right = np.array([[190, 70], [232, 83 - dy], [260, 140 - dy], [235, 160 - dy], [175, 115]], np.int32)
    cv2.fillPoly(mask, [left, right], 255)
    image[mask > 0] = (fg, fg, fg)
    return cv2.resize(image, (w, h))


@pytest.mark.parametrize("navy", [False, True])
def test_deterministic_shirt_and_sleeve_exclusion(navy):
    result = inspect_tshirt(shirt_scene(navy=navy))
    assert result.body_length_px is not None and result.chest_width_px is not None
    assert result.chest_width_px < 160  # torso is 100 px; sleeves make the box 240 px
    assert result.chest_width_px > 75
    assert result.body_length_endpoints and result.chest_width_endpoints


def test_resize_preserves_pixel_ratio():
    base = inspect_tshirt(shirt_scene())
    resized = inspect_tshirt(cv2.resize(shirt_scene(), (560, 720)))
    assert resized.body_length_px / base.body_length_px == pytest.approx(2, rel=.04)
    assert resized.chest_width_px / base.chest_width_px == pytest.approx(2, rel=.08)


def test_slight_sleeve_angle_remains_measurable():
    result = inspect_tshirt(shirt_scene(sleeve_angle=8))
    assert result.body_length_px and result.chest_width_px


def test_no_garment_and_poor_contrast_fail_diagnostically():
    empty = inspect_tshirt(np.full((240, 240, 3), 220, np.uint8))
    low_contrast = np.full((360, 280, 3), 205, np.uint8)
    shape = shirt_scene()
    low_contrast[np.any(shape > 230, axis=2)] = 211
    poor = inspect_tshirt(low_contrast)
    assert not empty.success and empty.diagnostics["reasons"]
    assert not poor.success and poor.diagnostics["reasons"]


def test_multiple_garments_are_ambiguous():
    image = np.full((360, 560, 3), 255, np.uint8)
    image[:, :280] = shirt_scene()
    image[:, 280:] = shirt_scene()
    result = inspect_tshirt(image)
    assert not result.success
    assert any("Multiple" in reason for reason in result.diagnostics["reasons"])


def test_simulated_qc_pass_fail_incomplete_without_scale_fabrication():
    result = inspect_tshirt(shirt_scene())
    scale = result.body_length_px / 70
    chest_target = result.chest_width_px / scale
    standard = {"body_length": 70, "body_length_tolerance": 1,
                "chest_width": chest_target, "chest_width_tolerance": 1}
    assert simulated_qc(result, scale, standard)["overall_status"] == "SIMULATED PASS"
    assert simulated_qc(result, scale * .7, standard)["overall_status"] == "SIMULATED FAIL"
    assert simulated_qc(result, 0, standard)["overall_status"] == "SIMULATED INCOMPLETE"


def test_supplied_navy_and_white_images_measure():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for path in (root / "MODEL_INTEGRATION_ARTIFACTS/navy_user_original.png",
                 root / "MODEL_INTEGRATION_ARTIFACTS/white_flat_lay_sample.jpg"):
        result = inspect_tshirt(path)
        assert result.body_length_px and result.chest_width_px
        assert result.diagnostics["quality"] == "supported"


def test_saved_demo_keeps_pixels_and_labels_report_outputs(tmp_path):
    from uuid import uuid4
    from core.garment_inspection import save_demo_garment, simulated_garment_scale
    from core.reporting import export_inspections_to_csv, generate_inspection_pdf
    from core.inspection_sessions import start_session
    from core.garment_charts import create_operator_standard
    from database.engine import Base, build_engine, get_db_session
    from database.models import Inspection, InspectionSession
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    engine = build_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    image_path = __import__("pathlib").Path(__file__).resolve().parents[1] / "MODEL_INTEGRATION_ARTIFACTS/navy_user_original.png"
    image = cv2.imread(str(image_path))
    measured = inspect_tshirt(image)
    scale = measured.body_length_px / 70
    with get_db_session(engine) as db:
        chart = create_operator_standard(db, category="SHIRT", size="M", operator="test",
            common_tolerance=1, dimensions=[
                {"dimension": "body_length", "target_cm": 70, "required": True, "basis": "direct"},
                {"dimension": "chest_width", "target_cm": 52, "required": True, "basis": "direct",
                 "offset_cm": 2.5}])
        session_record = start_session(db, chart, name="demo acceptance", operator_name="test")
        session_record.demo_pixels_per_cm = scale
        db.commit()
        assert db.get(InspectionSession, session_record.id).demo_pixels_per_cm == pytest.approx(scale)
        chart = db.get(type(chart), chart.id)
        entry = chart.entries[0]
        saved = save_demo_garment(db, chart=chart, declared=entry, image=image, result=measured,
            scale=simulated_garment_scale(scale, (image.shape[1], image.shape[0])), operator="test",
            inspection_session_id=session_record.id, request_id=uuid4(), source="fixture", camera_id="fixture")
        saved_id = saved.id
        unscaled = save_demo_garment(db, chart=chart, declared=entry, image=image, result=measured,
            scale=simulated_garment_scale(0, (image.shape[1], image.shape[0])), operator="test",
            inspection_session_id=session_record.id, request_id=uuid4(), source="fixture-no-scale", camera_id="fixture")
        unscaled_id = unscaled.id
    with get_db_session(engine) as db:
        row = db.scalar(select(Inspection).options(selectinload(Inspection.garment_evidence),
                        selectinload(Inspection.measurements)).where(Inspection.id == saved_id))
        assert row.garment_evidence.snapshot["automatic_measurement"]["engine"] == measured.method
        assert row.garment_evidence.snapshot["automatic_measurement"]["provenance"] == "DEMO_ESTIMATED_GEOMETRY"
        assert row.garment_evidence.snapshot["measurements"]["body_length"]["proposed_px"] == pytest.approx(measured.body_length_px)
        csv_text = export_inspections_to_csv([row])
        assert "SIMULATED" in csv_text and measured.method in csv_text
        pdf_path = generate_inspection_pdf(row, tmp_path / "demo-inspection.pdf")
        assert pdf_path.read_bytes().startswith(b"%PDF")
        pixel_only = db.get(Inspection, unscaled_id)
        evidence = pixel_only.garment_evidence.snapshot["measurements"]["body_length"]
        assert pixel_only.overall_status == "INCOMPLETE"
        assert evidence["actual_px"] == pytest.approx(measured.body_length_px)
        assert evidence["actual_cm"] is None


def test_asymmetric_tolerances_do_not_expand_the_smaller_side():
    from core.demo_garment_measurement import DemoMeasurement
    empty = np.zeros((2, 2), np.uint8)
    result = DemoMeasurement(body_length_px=69.25 * 15.8, chest_width_px=52 * 15.8,
        body_length_endpoints=None, chest_width_endpoints=None,
        mask=empty, preview=np.zeros((2, 2, 3), np.uint8), diagnostics={})
    standard = {"body_length": 70, "chest_width": 52,
                "body_length_lower_tolerance": 0.5, "body_length_upper_tolerance": 1.0,
                "chest_width_lower_tolerance": 1.0, "chest_width_upper_tolerance": 1.0}
    result_qc = simulated_qc(result, 15.8, standard)
    assert result_qc["measurements"]["body_length"]["status"] == "FAIL"
    assert result_qc["overall_status"] == "SIMULATED FAIL"
    result.body_length_px = 70.75 * 15.8
    assert simulated_qc(result, 15.8, standard)["overall_status"] == "SIMULATED PASS"


def test_one_fixed_scale_for_independent_pass_and_fail_images():
    from pathlib import Path
    directory = Path(__file__).resolve().parent / "fixtures" / "controlled_demo"
    standard = {"body_length": 70, "body_length_lower_tolerance": 1,
                "body_length_upper_tolerance": 1, "chest_width": 52,
                "chest_width_lower_tolerance": 1, "chest_width_upper_tolerance": 1}
    for filename, expected in [("01_SHIRT_M_EXPECT_PASS.png", "PASS"),
                               ("02_SHIRT_M_EXPECT_FAIL.png", "FAIL")]:
        measured = inspect_tshirt(directory / filename)
        assert measured.body_length_px is not None
        assert measured.chest_width_px is not None
        result = simulated_qc(measured, 15.8, standard)
        assert result["overall_status"] == "SIMULATED " + expected
    # The fixtures differ in torso width, not in target standard or scale.


def test_white_shirt_body_length_starts_at_neck_side_shoulder_not_chest():
    from pathlib import Path
    fixture = Path(__file__).resolve().parent / 'fixtures' / 'controlled_demo' / '03_WHITE_SHIRT_NECK_SHOULDER.png'
    measured = inspect_tshirt(fixture)
    assert measured.body_length_endpoints is not None
    (x_top, y_top), (x_hem, y_hem) = measured.body_length_endpoints
    # This source photo has a neck-side shoulder at the top of the garment.
    # The old fixed 14%-of-bounding-box method started around y=178.
    assert y_top < 65
    assert y_hem > 1100
    assert abs(x_top - x_hem) <= 1
    assert measured.body_length_px > 1100
    assert measured.chest_width_px is not None

"""Day 2 persistence, decision, exchange, and report checks on temporary databases."""
from __future__ import annotations

import json

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from core.calibration import calibrate_two_point
from core.decision_engine import evaluate_dimension, evaluate_inspection, match_dimension_key
from core.inspection_service import execute_and_record_inspection
from core.measurement_models import SegmentationParams
from core.pipeline import inspect_frame
from core.reporting import export_specification_to_csv, generate_inspection_pdf
from database.engine import Base, build_engine, get_session_factory, init_db
import database.engine as database_engine
from database.models import Inspection, Product, ProductVariant, SpecificationDimension
from database.repositories import (
    InspectionRepository, ProductRepository, ProductVariantRepository,
    RepositoryError, SpecificationRepository,
)
import ui.pages  # noqa: F401 — ensure the Streamlit screen module remains importable
import ui.studio  # noqa: F401
from tests.synthetic_images import crisp_params, rectangle_scene
from streamlit.testing.v1 import AppTest


@pytest.fixture
def db(tmp_path):
    engine = build_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    init_db(engine)
    session = get_session_factory(engine)()
    try:
        yield session, tmp_path
    finally:
        session.close()
        engine.dispose()


def catalog(session):
    p = ProductRepository(session).create("SHIRT-1", "Sample shirt", "sportswear")
    v = ProductVariantRepository(session).create(p.id, "M", "SHIRT-1-M")
    return p, v


def test_product_variant_duplicate_sku_and_archive_history(db):
    session, _ = db
    product, variant = catalog(session)
    with pytest.raises(RepositoryError):
        ProductVariantRepository(session).create(product.id, "L", "SHIRT-1-M")
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Standard", "01")
    repo.add_dimension(spec.id, "Overall width", 52, 1, 1)
    repo.approve(spec.id, "QA")
    record = InspectionRepository(session).create(
        variant.id, spec.id, "INCOMPLETE", "Operator", [],
        original_image_path="data/inspections/a.png",
    )
    session.commit()
    ProductRepository(session).archive(product.id)
    session.commit()
    assert session.get(Inspection, record.id) is not None
    assert session.get(Product, product.id).active is False


def test_approved_spec_immutable_and_revision_branch(db):
    session, _ = db
    _, variant = catalog(session)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Standard", "01")
    repo.add_dimension(spec.id, "Chest width", 52, 1, 1)
    repo.approve(spec.id, "QA")
    with pytest.raises(RepositoryError):
        repo.add_dimension(spec.id, "Body length", 70)
    revision = repo.create_new_revision(spec.id)
    assert revision.revision == "02" and revision.status == "DRAFT"
    assert revision.dimensions[0].target_cm == 52


def test_tolerances_boundaries_and_overall_incomplete_rules(db):
    session, _ = db
    _, variant = catalog(session)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Standard", "01")
    repo.add_dimension(spec.id, "Overall width", 52, 1, 1)
    dim = spec.dimensions[0]
    assert evaluate_dimension("width", 52, 1, 1, 51).status == "PASS"
    assert evaluate_dimension("width", 52, 1, 1, 53).status == "PASS"
    assert evaluate_dimension("width", 52, 1, 1, 53.2).status == "FAIL"
    assert evaluate_inspection([dim], {"overall_width": None}, True).overall_status == "INCOMPLETE"
    assert evaluate_inspection([dim], {"overall_width": 53.2}, True).overall_status == "FAIL"
    assert evaluate_inspection([dim], {"overall_width": 52}, False).overall_status == "INCOMPLETE"


def test_compliance_score_definition_and_missing_required_dimension_denominator(db):
    session, _ = db
    _, variant = catalog(session)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Missing required score", "01")
    passed = repo.add_dimension(spec.id, "Overall width", 52, 1, 1)
    missing = repo.add_dimension(spec.id, "Body length", 70, 1, 1)

    decision = evaluate_inspection([passed, missing], {"overall_width": 52})

    assert decision.overall_status == "INCOMPLETE"
    assert [item.status for item in decision.dimensions] == ["PASS", "UNAVAILABLE"]
    assert decision.compliance_score == 50.0
    assert decision.compliance_definition == (
        "Compliance Score (%) = (number of PASS required dimensions / total number of required dimensions) * 100. "
        "Required dimensions marked UNAVAILABLE remain in the denominator and contribute zero; optional dimensions are excluded. "
        "If there are no required dimensions, the score is 0. "
        "This is a strict engineering tolerance metric, not an AI confidence or statistical probability."
    )


@pytest.mark.parametrize(
    ("actual", "expected_status"),
    [
        (8.0, "PASS"),       # exact asymmetric lower boundary
        (11.0, "PASS"),      # exact asymmetric upper boundary
        (7.9999, "FAIL"),    # just below lower boundary
        (11.0001, "FAIL"),   # just above upper boundary
    ],
)
def test_asymmetric_tolerance_exact_and_slightly_outside_boundaries(actual, expected_status):
    result = evaluate_dimension("Overall width", 10, 2, 1, actual)

    assert result.lower_limit_cm == 8
    assert result.upper_limit_cm == 11
    assert result.status == expected_status


def test_failure_explanations_measure_distance_from_each_limit():
    below = evaluate_dimension("Overall width", 10, 2, 1, 7.9)
    above = evaluate_dimension("Overall width", 10, 2, 1, 11.2)

    assert below.status == "FAIL"
    assert below.signed_deviation_cm == pytest.approx(-2.1)
    assert below.quality_notes == "Below lower tolerance by 0.10 cm (min 8.00 cm)"
    assert above.status == "FAIL"
    assert above.signed_deviation_cm == pytest.approx(1.2)
    assert above.quality_notes == "Exceeds upper tolerance by 0.20 cm (max 11.00 cm)"


def test_display_rounding_does_not_change_boundary_decision():
    just_inside = evaluate_dimension("Overall width", 10, 0.5, 0.3, 10.29999)
    just_outside = evaluate_dimension("Overall width", 10, 0.5, 0.3, 10.30001)

    # Both measurements display as 10.30, but the underlying values fall on
    # opposite sides of the 10.30 upper limit.
    assert f"{just_inside.actual_cm:.2f}" == f"{just_outside.actual_cm:.2f}" == "10.30"
    assert just_inside.actual_cm == pytest.approx(10.29999)
    assert just_inside.status == "PASS"
    assert just_outside.actual_cm == pytest.approx(10.30001)
    assert just_outside.status == "FAIL"


def test_optional_dimension_failure_does_not_overturn_required_pass(db):
    session, _ = db
    _, variant = catalog(session)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Optional policy", "01")
    required = repo.add_dimension(spec.id, "Overall width", 52, 1, 1)
    optional = repo.add_dimension(spec.id, "Waist", 40, 1, 1, required=False)
    decision = evaluate_inspection([required, optional], {"overall_width": 52, "waist": 45})
    assert decision.overall_status == "PASS"
    assert [d.status for d in decision.dimensions] == ["PASS", "FAIL"]
    assert "waist" in decision.failure_reasons[0].lower()


def test_dimension_matching_uses_explicit_legacy_aliases_only():
    assert match_dimension_key("Body length", ["rotated_length"]) == "rotated_length"
    assert match_dimension_key("Chest width", ["chest_width"]) == "chest_width"
    assert match_dimension_key("Neck circumference", ["neck"]) == "neck"
    assert match_dimension_key("Sleeve", ["sleeve_length_left"]) == "sleeve_length_left"
    assert match_dimension_key("Chest circumference", ["chest_width"]) is None
    assert match_dimension_key("Length", ["sleeve_length"]) is None


def test_area_uses_cm2_and_rejects_length_area_comparisons(db):
    session, _ = db
    _, variant = catalog(session)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Area units", "01")
    area_dim = repo.add_dimension(spec.id, "Planar area", 20, 1, 1, unit="cm2")
    with pytest.raises(RepositoryError):
        repo.add_dimension(spec.id, "Arm length", 20, 1, 1, unit="cm2")
    with pytest.raises(RepositoryError):
        repo.add_dimension(spec.id, "Area", 20, 1, 1, unit="cm")
    assert area_dim.target_unit == "cm2"
    assert evaluate_inspection([area_dim], {"area_cm2": 20}).dimensions[0].unit == "cm2"
    wrong_unit = evaluate_inspection([area_dim], {"overall_width": 20})
    assert wrong_unit.dimensions[0].status == "UNAVAILABLE"
    assert evaluate_dimension("Area", 20, 1, 1, 20, unit="cm2").unit == "cm2"


def test_additive_unit_migration_preserves_legacy_inspection_rows(tmp_path):
    from sqlalchemy import text
    db_path = tmp_path / "legacy.db"
    engine = build_engine(f"sqlite:///{db_path.as_posix()}")
    # Build the pre-migration table shape and an existing record.
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE inspection_measurements (id INTEGER PRIMARY KEY, inspection_id INTEGER NOT NULL, dimension_name VARCHAR(64) NOT NULL, expected_cm FLOAT NOT NULL, actual_cm FLOAT, lower_limit_cm FLOAT NOT NULL, upper_limit_cm FLOAT NOT NULL, signed_deviation_cm FLOAT, absolute_deviation_cm FLOAT, status VARCHAR(32) NOT NULL, measurement_source VARCHAR(32) NOT NULL, quality_notes TEXT)"))
        conn.execute(text("INSERT INTO inspection_measurements (id, inspection_id, dimension_name, expected_cm, actual_cm, lower_limit_cm, upper_limit_cm, status, measurement_source) VALUES (7, 4, 'Overall width', 52, 51.5, 51, 53, 'PASS', 'GEOMETRY')"))
    init_db(engine)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT id, actual_cm, unit FROM inspection_measurements WHERE id=7")).one()
    assert row == (7, 51.5, "cm")
    engine.dispose()


def test_frigate_unavailable_is_optional_and_camera_ids_are_validated(monkeypatch):
    from core.frigate import FrigateClient, FrigateError, FrigateSettings
    monkeypatch.delenv("FRIGATE_URL", raising=False)
    assert FrigateSettings.from_env() is None
    client = FrigateClient(FrigateSettings("http://frigate.local", timeout_seconds=0.2, retries=0))
    with pytest.raises(FrigateError):
        client.still_frame("../bad-camera")


def test_private_camera_stream_validation_and_release(monkeypatch):
    import numpy as np
    import core.camera as camera
    from core.errors import VisionError

    _url, camera_id = camera.validate_remote_stream_url("rtsp://192.168.1.20:554/live")
    assert camera_id == "192.168.1.20:554"
    for unsafe in ["rtsp://8.8.8.8/live", "rtsp://user:password@192.168.1.20/live", "https://example.com/cam", "file:///tmp/a"]:
        with pytest.raises(VisionError):
            camera.validate_remote_stream_url(unsafe)

    class FakeCapture:
        released = False
        def isOpened(self): return True
        def read(self): return True, np.zeros((40, 60, 3), dtype=np.uint8)
        def release(self): self.released = True

    fake = FakeCapture()
    monkeypatch.setattr(camera.cv2, "VideoCapture", lambda *args: fake)
    frame, source_id = camera.capture_remote_stream_frame("rtsp://192.168.1.20/live")
    assert frame.shape == (40, 60, 3) and source_id == "192.168.1.20:554"
    assert fake.released


def test_category_dimension_presets_and_formula_volume_are_explicit():
    from core.category_measurements import dimensions_for_category
    from core.volume import cuboid_volume_cm3

    assert "Chest width" in dimensions_for_category("sportswear")
    assert "Chest width" not in dimensions_for_category("packaging")
    assert "Planar area" in dimensions_for_category("agriculture")
    assert cuboid_volume_cm3(10, 5, 4) == 200
    with pytest.raises(ValueError):
        cuboid_volume_cm3(10, 5, 0)


def test_non_garment_category_cannot_apply_manual_garment_landmarks(db, monkeypatch):
    from core.garment_measurement import measure_manual

    session, tmp_path = db
    product = ProductRepository(session).create("PKG-1", "Flat package", "packaging")
    variant = ProductVariantRepository(session).create(product.id, "STD", "PKG-1-STD")
    image, _truth = rectangle_scene()
    profile = calibrate_two_point((0, 0), (100, 0), 10.0, image_size=(image.shape[1], image.shape[0]))
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Package category", "01")
    repo.add_dimension(spec.id, "Chest width", 10, 1, 1)
    repo.approve(spec.id, "QA")
    artifacts = tmp_path / "package_artifacts"
    monkeypatch.setattr("core.inspection_service.PROJECT_ROOT", artifacts)
    monkeypatch.setattr("core.reporting.PROJECT_ROOT", artifacts)
    manual = measure_manual("chest_width", (10, 10), (60, 10), profile)
    record, decision, *_ = execute_and_record_inspection(
        session=session, captured_image=image, specification=repo.get(spec.id), calibration=profile,
        segmentation_params=SegmentationParams(**crisp_params().__dict__), operator_name="Test",
        manual_measurements={"chest_width": manual},
    )
    assert decision.overall_status == "INCOMPLETE"
    assert record.measurements[0].actual_cm is None
    assert record.measurements[0].status == "UNAVAILABLE"


def test_analytics_selected_dates_include_failure_dimensions(db):
    from datetime import datetime, timedelta, timezone

    session, _tmp = db
    product, variant = catalog(session)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Analytics failure", "01")
    repo.add_dimension(spec.id, "Overall width", 20, 1, 1)
    repo.approve(spec.id, "QA")
    now = datetime.now(timezone.utc)
    InspectionRepository(session).create(
        variant.id, spec.id, "FAIL", "Operator", [{"dimension_name": "Overall width", "expected_cm": 20,
        "lower_limit_cm": 19, "upper_limit_cm": 21, "actual_cm": 22, "signed_deviation_cm": 2,
        "absolute_deviation_cm": 2, "status": "FAIL", "measurement_source": "GEOMETRY"}],
    )
    session.commit()
    analytics = InspectionRepository(session).get_production_analytics(now - timedelta(days=1), now + timedelta(days=1))
    assert analytics["fail"] == 1
    assert analytics["failed_dimensions"] == [{"dimension": "Overall width", "count": 1}]
    assert sum(sum(counts.values()) for counts in analytics["by_day"].values()) == 1


def test_reference_shape_comparison_is_reproducible_and_rejects_bad_segmentation():
    import numpy as np
    from core.reference_comparison import compare_reference_shapes
    image, _truth = rectangle_scene()
    result = compare_reference_shapes(image.copy(), image.copy(), params=crisp_params())
    assert result.iou > 0.95
    assert result.length_ratio == pytest.approx(1.0, rel=0.03)
    assert result.width_ratio == pytest.approx(1.0, rel=0.03)
    with pytest.raises(ValueError):
        compare_reference_shapes(np.full_like(image, 255), image, params=crisp_params())


def test_reference_registration_normalizes_scale_and_rotation_with_dimension_alerts():
    import cv2
    import numpy as np
    from core.reference_comparison import compare_reference_shapes

    reference = np.zeros((220, 220), dtype=np.uint8)
    points = np.array([[75, 30], [145, 30], [145, 67], [170, 82], [163, 105], [145, 94],
                       [145, 185], [75, 185], [75, 94], [57, 105], [50, 82], [75, 67]], np.int32)
    cv2.fillPoly(reference, [points], 255)
    matrix = cv2.getRotationMatrix2D((110, 110), 17, 0.8)
    actual = cv2.warpAffine(reference, matrix, (220, 220), flags=cv2.INTER_NEAREST)
    result = compare_reference_shapes(reference, actual, reference_is_mask=True, actual_is_mask=True)
    assert result.iou > 0.90
    assert result.length_ratio == pytest.approx(0.8, abs=0.06)
    assert result.width_ratio == pytest.approx(0.8, abs=0.06)
    assert result.length_warning and result.width_warning


def test_accuracy_samples_and_real_database_analytics(db):
    from database.repositories import AccuracyRepository
    session, _ = db
    row = AccuracyRepository(session).create_sample(object_category="package", dimension_name="width",
        actual_cm=10, predicted_cm=10.4, lighting_condition="indoor", camera_source="synthetic test",
        calibration_method="two_point", camera_distance_cm=50, camera_angle_deg=0,
        resolution="640x480", landmark_method="MANUAL")
    summary = AccuracyRepository(session).summary()
    assert row.absolute_error_cm == pytest.approx(0.4)
    assert row.percentage_error == pytest.approx(4.0)
    assert summary["sample_count"] == 1
    assert summary["mae_cm"] == pytest.approx(0.4)
    analytics = InspectionRepository(session).get_production_analytics()
    assert analytics["total"] == 0
    session.commit()


def test_invalid_tolerance_rejected_and_foreign_key_enabled(db):
    session, _ = db
    _, variant = catalog(session)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Standard", "01")
    with pytest.raises(RepositoryError):
        repo.add_dimension(spec.id, "Chest", 52, -1, 1)
    with pytest.raises(IntegrityError):
        session.add(ProductVariant(product_id=9999, size="M", SKU="ORPHAN"))
        session.flush()
    session.rollback()


def test_persistence_spec_json_roundtrip_csv_and_pdf(db):
    session, tmp_path = db
    _, variant = catalog(session)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Standard", "01")
    repo.add_dimension(spec.id, "Overall width", 52, 1, 1)
    repo.approve(spec.id, "QA")
    session.commit()
    exported = repo.export_dict(spec.id)
    assert json.loads(json.dumps(exported))["dimensions"][0]["target_cm"] == 52
    csv_data = export_specification_to_csv(spec)
    assert "Overall width" in csv_data and "target_cm" in csv_data
    clone = repo.import_dict({**exported, "revision": "02"})
    session.commit()
    assert clone.status == "DRAFT" and clone.dimensions[0].target_cm == 52
    record = InspectionRepository(session).create(
        variant.id, spec.id, "INCOMPLETE", "Tester", [
            {"dimension_name": "Overall width", "expected_cm": 52,
             "lower_limit_cm": 51, "upper_limit_cm": 53, "actual_cm": None,
             "status": "UNAVAILABLE", "measurement_source": "UNAVAILABLE"}
        ], original_image_path="data/inspections/test/original.png",
    )
    session.commit()
    assert InspectionRepository(session).get(record.id).original_image_path.endswith("original.png")
    pdf = generate_inspection_pdf(record, tmp_path / "inspection.pdf")
    assert pdf.is_file() and pdf.read_bytes().startswith(b"%PDF")


def test_end_to_end_vision_measurement_persists_after_reopen(db, monkeypatch):
    """The saved value is emitted by Day 1 vision, with files isolated under tmp_path."""
    session, tmp_path = db
    _, variant = catalog(session)
    image, _truth = rectangle_scene()
    profile = calibrate_two_point(
        (0, 0), (100, 0), 10.0, image_size=(image.shape[1], image.shape[0]), camera_id="synthetic"
    )
    _working, measured_bundle = inspect_frame(
        image, crisp_params(), profile, source_name="synthetic", camera_id="synthetic"
    )
    assert measured_bundle.geometry and measured_bundle.geometry.rotated_width_cm is not None
    expected_from_vision = measured_bundle.geometry.rotated_width_cm

    artifacts = tmp_path / "inspection_artifacts"
    monkeypatch.setattr("core.inspection_service.PROJECT_ROOT", artifacts)
    monkeypatch.setattr("core.reporting.PROJECT_ROOT", artifacts)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Synthetic width", "01")
    repo.add_dimension(spec.id, "Overall width", expected_from_vision, 0.1, 0.1)
    repo.approve(spec.id, "Test QA")
    spec = repo.get(spec.id)

    record, decision, _bundle, _annotated, pdf_path = execute_and_record_inspection(
        session=session,
        captured_image=image,
        specification=spec,
        calibration=profile,
        segmentation_params=SegmentationParams(**crisp_params().__dict__),
        operator_name="Synthetic test operator",
        source_name="synthetic-rectangle",
        camera_id="synthetic",
        batch_number="TEST-BATCH",
    )
    assert decision.overall_status == "PASS"
    assert record.measurements[0].measurement_source == "GEOMETRY"
    assert record.measurements[0].actual_cm == pytest.approx(expected_from_vision)
    assert record.measurements[0].actual_cm == pytest.approx(measured_bundle.geometry.rotated_width_cm)
    assert (artifacts / record.original_image_path).is_file()
    assert (artifacts / record.annotated_image_path).is_file()
    assert pdf_path.is_file() and pdf_path.read_bytes().startswith(b"%PDF")
    assert record.calibration_id is not None
    assert record.calibration_profile.validation_status == "VALID"

    engine = session.get_bind()
    session.close()
    reopened = sessionmaker(bind=engine)()
    try:
        restored = InspectionRepository(reopened).get(record.id)
        assert restored is not None
        assert restored.overall_status == "PASS"
        assert restored.measurements[0].actual_cm == pytest.approx(expected_from_vision)
        assert restored.batch_number == "TEST-BATCH"
        assert restored.calibration_profile is not None
        assert restored.calibration_profile.validation_status == "VALID"
        analytics = InspectionRepository(reopened).get_production_analytics()
        assert analytics["total"] == 1
        assert analytics["pass"] == 1
        assert analytics["by_batch"]["TEST-BATCH"]["total"] == 1
        assert analytics["by_day"]
    finally:
        reopened.close()


def test_reference_shape_evidence_is_saved_with_inspection(db, monkeypatch):
    """Reference overlay/difference survive as inspection evidence under isolated storage."""
    session, tmp_path = db
    _, variant = catalog(session)
    image, _truth = rectangle_scene()
    profile = calibrate_two_point(
        (0, 0), (100, 0), 10.0, image_size=(image.shape[1], image.shape[0]), camera_id="synthetic"
    )
    bundle = inspect_frame(image, crisp_params(), profile, source_name="synthetic", camera_id="synthetic")[1]
    expected_width = bundle.geometry.rotated_width_cm
    artifacts = tmp_path / "shape_inspection_artifacts"
    monkeypatch.setattr("core.inspection_service.PROJECT_ROOT", artifacts)
    monkeypatch.setattr("core.reporting.PROJECT_ROOT", artifacts)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Reference shape", "01")
    repo.add_dimension(spec.id, "Overall width", expected_width, .1, .1)
    repo.approve(spec.id, "Test QA")
    record, decision, *_ = execute_and_record_inspection(
        session=session,
        captured_image=image,
        specification=repo.get(spec.id),
        calibration=profile,
        segmentation_params=SegmentationParams(**crisp_params().__dict__),
        operator_name="Test operator",
        reference_image=image.copy(),
    )
    folder = artifacts / "data" / "inspections"
    assert decision.overall_status == "PASS"
    assert "Registered 2D reference shape metrics" in record.quality_notes
    assert list(folder.rglob("*_shape_overlay.png"))
    assert list(folder.rglob("*_shape_difference.png"))


def test_uncalibrated_vision_inspection_cannot_produce_dimension_pass(db, monkeypatch):
    session, tmp_path = db
    _, variant = catalog(session)
    image, _truth = rectangle_scene()
    artifacts = tmp_path / "uncalibrated_artifacts"
    monkeypatch.setattr("core.inspection_service.PROJECT_ROOT", artifacts)
    monkeypatch.setattr("core.reporting.PROJECT_ROOT", artifacts)
    repo = SpecificationRepository(session)
    spec = repo.create(variant.id, "Uncalibrated width", "01")
    repo.add_dimension(spec.id, "Overall width", 10, 1, 1)
    repo.approve(spec.id, "Test QA")
    spec = repo.get(spec.id)
    record, decision, *_ = execute_and_record_inspection(
        session=session,
        captured_image=image,
        specification=spec,
        calibration=None,
        segmentation_params=SegmentationParams(**crisp_params().__dict__),
        operator_name="Synthetic test operator",
        source_name="synthetic-rectangle",
    )
    assert decision.overall_status == "INCOMPLETE"
    assert all(d.status != "PASS" for d in decision.dimensions)
    assert record.measurements[0].actual_cm is None
    assert record.measurements[0].status == "UNAVAILABLE"


def test_all_streamlit_navigation_pages_render_without_exceptions(tmp_path, monkeypatch):
    """Headless Streamlit UI smoke test; does not claim a visual browser test."""
    # AppTest runs the actual app entry point, so isolate its default engine
    # instead of letting init_db touch the operator's configured database.
    engine = build_engine(f"sqlite:///{(tmp_path / 'all-pages.db').as_posix()}")
    init_db(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", factory)
    app = AppTest.from_file("app.py").run(timeout=60)
    assert not app.exception
    assert any(title.value == "Automatic Garment Inspection" for title in app.title)
    assert any("Create or manage standards" in item.label for item in app.expander)
    app.radio(key="page").set_value("Measurement Studio").run(timeout=60)
    assert not app.exception
    assert [tab.label for tab in app.tabs] == [
        "Capture", "Calibrate", "Measure", "Review & export", "Automatic Garment Inspection",
    ]
    for page in ["Automatic Garment Inspection", "Measurement Studio", "Inspection Station Setup", "Inspection History", "More tools"]:
        app.radio(key="page").set_value(page).run(timeout=60)
        assert not app.exception, f"Streamlit page {page!r} raised: {app.exception}"
    for tool in ["Product Catalog", "Product Standards", "Analytics", "Accuracy Validation",
                 "Frigate Cameras", "Reference Shape", "Settings"]:
        app.selectbox(key="additional_tool").set_value(tool).run(timeout=60)
        assert not app.exception, f"Streamlit tool {tool!r} raised: {app.exception}"
    engine.dispose()


def test_database_url_can_be_isolated_for_manual_streamlit_runs(tmp_path, monkeypatch):
    isolated = tmp_path / "isolated-browser.sqlite3"
    monkeypatch.setenv("GARMENT_DATABASE_URL", f"sqlite:///{isolated.as_posix()}")
    assert database_engine.get_database_url() == f"sqlite:///{isolated.as_posix()}"


def test_product_variant_and_approved_standard_can_be_created_in_ui(tmp_path, monkeypatch):
    """Exercise actual Streamlit forms with an isolated SQLite database."""
    engine = build_engine(f"sqlite:///{(tmp_path / 'ui-workflow.db').as_posix()}")
    init_db(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", engine)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", factory)

    app = AppTest.from_file("app.py").run(timeout=60)
    app.radio(key="page").set_value("More tools").run(timeout=60)
    app.selectbox(key="additional_tool").set_value("Product Catalog").run(timeout=60)
    next(w for w in app.text_input if w.label.startswith("Item Code")).set_value("UI-ITEM-1")
    next(w for w in app.text_input if w.label.startswith("Product Name *")).set_value("UI Workflow Product")
    app = next(w for w in app.button if w.label == "Create Product").click().run(timeout=60)
    assert not app.exception

    next(w for w in app.text_input if w.label.startswith("SKU *")).set_value("UI-ITEM-1-M")
    app = next(w for w in app.button if w.label == "Add Variant").click().run(timeout=60)
    assert not app.exception

    app.selectbox(key="additional_tool").set_value("Product Standards").run(timeout=60)
    next(w for w in app.text_input if w.label.startswith("Standard Name *")).set_value("UI Workflow Standard")
    app = next(w for w in app.button if w.label == "Create Specification (Draft)").click().run(timeout=60)
    assert not app.exception

    # A freshly created draft is rendered inside the standards screen; this
    # guards against nested-expander regressions and exercises approval.
    approver = next(w for w in app.text_input if w.label == "Approver Name / Title *")
    approver.set_value("UI Test QA")
    app = next(w for w in app.button if w.label == "Approve Specification").click().run(timeout=60)
    assert not app.exception

    session = factory()
    try:
        product = ProductRepository(session).get_by_code("UI-ITEM-1")
        assert product is not None
        variant = ProductVariantRepository(session).get_by_sku("UI-ITEM-1-M")
        assert variant is not None and variant.product_id == product.id
        specs = SpecificationRepository(session).list(product_variant_id=variant.id, status="APPROVED")
        assert any(spec.standard_name == "UI Workflow Standard" for spec in specs)
    finally:
        session.close()
        engine.dispose()

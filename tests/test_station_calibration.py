"""Station calibration persistence and reuse safety on isolated SQLite databases."""
from __future__ import annotations

import base64
import json
import re
import sqlite3
import zlib

import cv2
import numpy as np
import pytest

from core.calibration import calibrate_fixed_table, calibrate_grid, rectify
from core.calibration_provenance import (
    mark_calibration_cleared,
    mark_manual_override,
    mark_station_profile_loaded,
    station_profile_action,
    station_frame_compatible,
    manual_calibration_compatible,
)
from core.reporting import generate_inspection_pdf
from database.engine import build_engine, get_session_factory, init_db
from database.repositories import (
    AccuracyRepository, CameraRepository, InspectionRepository, ProductRepository,
    ProductVariantRepository, RepositoryError, SpecificationRepository,
    StationRepository,
)


def test_calibration_provenance_switch_override_clear_and_reload():
    identity = ("webcam", "overhead:0", "capture-1", 640, 480)
    new_identity = ("webcam", "overhead:0", "capture-2", 640, 480)
    station_profile = calibrate_fixed_table(
        [(0, 0), (200, 0), (200, 100), (0, 100)], 20, 10,
        image_size=(640, 480), camera_id="overhead:0",
    )
    manual_profile = calibrate_fixed_table(
        [(10, 10), (310, 10), (310, 160), (10, 160)], 30, 15,
        image_size=(640, 480), camera_id="overhead:0",
    )
    assert station_profile.valid and manual_profile.valid
    assert manual_calibration_compatible(manual_profile, (640, 480), "image_upload")
    assert not manual_calibration_compatible(manual_profile, (480, 640), "image_upload")
    state = {"calibration": None}
    assert station_profile_action(state, identity, 1, 11) == "load"
    mark_station_profile_loaded(state, identity, 1, 11, station_profile, "overhead:0")
    assert station_profile_action(state, identity, 1, 11) == "reuse"
    assert station_profile_action(state, identity, 2, 22) == "load"  # switch station

    state["calibration"] = manual_profile
    mark_manual_override(state, identity)
    assert state["station_id"] is None and state["station_calibration_profile_id"] is None
    assert station_profile_action(state, identity, 1, 11) == "manual_override"
    assert station_profile_action(state, new_identity, 1, 11) == "load"  # new image must reload/recalibrate

    mark_calibration_cleared(state, identity)
    assert station_profile_action(state, identity, 1, 11) == "cleared"
    assert station_profile_action(state, new_identity, 1, 11) == "load"  # clear is frame-scoped


def test_station_source_resolution_crop_rotation_and_upload_compatibility():
    assert station_frame_compatible("camera:0", "camera:0", (640, 480), (640, 480), source_type="local_webcam")
    assert not station_frame_compatible("camera:0", "phone:upload", (640, 480), (640, 480), source_type="image_upload")
    assert not station_frame_compatible("camera:0", "camera:1", (640, 480), (640, 480), source_type="local_webcam")
    assert not station_frame_compatible("camera:0", "camera:0", (640, 480), (480, 640), source_type="local_webcam")
    assert not station_frame_compatible("camera:0", "camera:0", (640, 480), (600, 440), source_type="local_webcam")
    assert not station_frame_compatible("camera:0", "camera:0", (640, 480), (640, 480), source_type="video_frame")
    assert not station_frame_compatible("camera:0", "camera:0", (640, 480), (640, 480), source_type="unknown")


def test_legacy_profile_migration_preserves_inspection_and_defaults_unverified(tmp_path):
    db_path = tmp_path / "legacy-station.db"
    connection = sqlite3.connect(db_path)
    connection.executescript("""
        CREATE TABLE inspection_stations (
            id INTEGER PRIMARY KEY, station_code VARCHAR(64) NOT NULL, name VARCHAR(128) NOT NULL,
            camera_id INTEGER, source_identifier VARCHAR(256), notes TEXT,
            active BOOLEAN NOT NULL, created_at DATETIME NOT NULL
        );
        CREATE TABLE station_calibration_profiles (
            id INTEGER PRIMARY KEY, station_id INTEGER NOT NULL, version INTEGER NOT NULL,
            camera_id INTEGER, source_identifier VARCHAR(256), frame_width INTEGER NOT NULL,
            frame_height INTEGER NOT NULL, plane_width_cm FLOAT NOT NULL, plane_height_cm FLOAT NOT NULL,
            calibration_data_json TEXT NOT NULL, validation_status VARCHAR(32) NOT NULL,
            validation_notes TEXT, operator_notes TEXT, active BOOLEAN NOT NULL, created_at DATETIME NOT NULL
        );
        CREATE TABLE inspections (
            id INTEGER PRIMARY KEY, inspection_number VARCHAR(64) NOT NULL,
            station_id INTEGER, station_calibration_profile_id INTEGER
        );
        INSERT INTO inspection_stations VALUES (1, 'LEGACY', 'Legacy station', NULL, 'camera', NULL, 1, '2025-01-01');
        INSERT INTO station_calibration_profiles VALUES
            (4, 1, 3, NULL, 'camera', 240, 140, 20, 10, '{}', 'VALID', NULL, NULL, 1, '2025-01-01');
        INSERT INTO inspections VALUES (9, 'INSP-LEGACY-9', 1, 4);
    """)
    connection.commit()
    connection.close()

    engine = build_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        init_db(engine)
        session = get_session_factory(engine)()
        try:
            profile = StationRepository(session).latest_calibration(1)
            assert profile is not None and profile.id == 4
            assert profile.validation_status == "VALID" and profile.active
            assert profile.profile_status == "UNVERIFIED"
            assert profile.physical_verification_status == "NOT_PHYSICALLY_VERIFIED"
            assert StationRepository(session).active_calibration(1) is None
            legacy = session.connection().exec_driver_sql(
                "SELECT inspection_number, station_id, station_calibration_profile_id FROM inspections WHERE id = 9"
            ).one()
            assert tuple(legacy) == ("INSP-LEGACY-9", 1, 4)
        finally:
            session.close()
    finally:
        engine.dispose()


@pytest.fixture
def station_db(tmp_path):
    engine = build_engine(f"sqlite:///{(tmp_path / 'station-test.db').as_posix()}")
    init_db(engine)
    factory = get_session_factory(engine)
    session = factory()
    try:
        yield session, factory
    finally:
        session.close()
        engine.dispose()


def _calibration_payload(source="camera"):
    profile = calibrate_fixed_table(
        [(10, 10), (210, 10), (210, 110), (10, 110)], 20, 10,
        camera_id=source, source=source, image_size=(240, 140),
    )
    assert profile.valid
    return profile.to_dict()


def test_station_calibration_persists_and_reloads_after_new_session(station_db):
    session, factory = station_db
    repo = StationRepository(session)
    station = repo.create_or_update("QC-01", "Overhead table", source_identifier="overhead-1")
    row = repo.save_calibration(station.id, None, "overhead-1", 240, 140, 20, 10,
                                _calibration_payload("overhead-1"), "VALID")
    session.commit()
    profile_id = row.id
    session.close()

    reopened = factory()
    try:
        repo = StationRepository(reopened)
        rows = repo.list()
        assert rows[0].station_code == "QC-01"
        loaded = repo.active_calibration(rows[0].id, (240, 140))
        assert loaded is None
        candidate = repo.latest_calibration(rows[0].id)
        assert candidate is not None and candidate.validation_status == "VALID"
        assert candidate.physical_verification_status == "NOT_PHYSICALLY_VERIFIED"
        assert candidate.active and candidate.profile_status == "UNVERIFIED"
        assert "independent physical reference" in repo.eligibility_reason(candidate)
        repo.record_verification(
            candidate.id, "PASS", "Reference plate R-1", "QA",
            reference_width_cm=20, reference_height_cm=10,
            measured_width_cm=20.05, measured_height_cm=10.05, threshold_cm=0.1,
        )
        reopened.commit()
        loaded = repo.active_calibration(rows[0].id, (240, 140))
        assert loaded is not None and loaded.id == profile_id
        assert json.loads(loaded.calibration_data_json)["method"] == "fixed_table"
        assert loaded.physical_verification_status == "PASS"
    finally:
        reopened.close()


def test_resolution_mismatch_and_corrupted_homography_are_rejected(station_db):
    session, _ = station_db
    repo = StationRepository(session)
    station = repo.create_or_update("QC-02", "Table", source_identifier="camera")
    row = repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                _calibration_payload(), "VALID")
    session.commit()
    repo.record_verification(
        row.id, "PASS", "Reference plate", "QA",
        reference_width_cm=20, reference_height_cm=10,
        measured_width_cm=20, measured_height_cm=10, threshold_cm=0.1)
    session.commit()
    assert repo.active_calibration(station.id, (320, 240)) is None
    row.calibration_data_json = '{"homography": [1, 2]}'
    session.commit()
    assert repo.active_calibration(station.id, (240, 140)) is None


def test_profile_versions_preserve_history_and_only_latest_is_active(station_db):
    session, _ = station_db
    repo = StationRepository(session)
    station = repo.create_or_update("QC-03", "Table", source_identifier="camera")
    first = repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                  _calibration_payload(), "VALID")
    second = repo.save_calibration(station.id, None, "camera", 240, 140, 21, 10,
                                   _calibration_payload(), "VALID")
    session.commit()
    assert (first.version, first.active) == (1, False)
    assert (second.version, second.active) == (2, True)
    assert len(station.calibrations) == 2


def test_station_requires_identifiers_and_valid_geometry(station_db):
    session, _ = station_db
    repo = StationRepository(session)
    with pytest.raises(RepositoryError):
        repo.create_or_update("", "Missing code")
    station = repo.create_or_update("QC-04", "Table")
    with pytest.raises(RepositoryError):
        repo.save_calibration(station.id, None, "", 0, 140, 20, 10, {}, "VALID")


def test_accuracy_trial_records_source_profile_and_repeat_consistency(station_db):
    session, _ = station_db
    station_repo = StationRepository(session)
    station = station_repo.create_or_update("QC-05", "Table", source_identifier="camera")
    profile = station_repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                            _calibration_payload(), "VALID")
    repo = AccuracyRepository(session)
    repo.create_sample(object_category="flat plate", dimension_name="width", actual_cm=20,
                       predicted_cm=19.9, measurement_source="AUTO",
                       station_calibration_profile_id=profile.id, trial_group="plate-width-1")
    repo.create_sample(object_category="flat plate", dimension_name="width", actual_cm=20,
                       predicted_cm=20.1, measurement_source="MANUAL",
                       station_calibration_profile_id=profile.id, trial_group="plate-width-1")
    summary = repo.summary()
    assert summary["sample_count"] == 2
    samples = repo.list()
    assert sorted(sample.signed_error_cm for sample in samples) == pytest.approx([-0.1, 0.1])
    assert summary["mean_repeat_range_cm"] == pytest.approx(0.2)
    assert summary["repeated_group_count"] == 1


def test_failed_station_verification_deactivates_profile(station_db):
    session, _ = station_db
    repo = StationRepository(session)
    station = repo.create_or_update("QC-06", "Table", source_identifier="camera")
    profile = repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                    _calibration_payload(), "VALID")
    event = repo.record_verification(
        profile.id, "PASS", "Independent plate width disagreed", "QA",
        reference_width_cm=20, reference_height_cm=10,
        measured_width_cm=20.5, measured_height_cm=10, threshold_cm=0.2)
    session.commit()
    assert event.result == "FAIL"
    assert profile.active is False
    assert profile.validation_status == "INVALID"
    assert profile.physical_verification_status == "FAIL"
    assert repo.active_calibration(station.id, (240, 140)) is None
    from database.models import CalibrationVerificationEvent
    assert session.query(CalibrationVerificationEvent).filter_by(profile_id=profile.id).count() == 1


def test_operator_acknowledgment_does_not_claim_physical_accuracy(station_db):
    session, _ = station_db
    repo = StationRepository(session)
    station = repo.create_or_update("QC-ACK", "Table", source_identifier="camera")
    profile = repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                    _calibration_payload(), "VALID")
    event = repo.record_verification(profile.id, "PASS", "Visual station check", "QA")
    assert event.verification_type == "OPERATOR_ACKNOWLEDGMENT"
    assert profile.physical_verification_status == "NOT_PHYSICALLY_VERIFIED"
    assert profile.profile_status == "UNVERIFIED"
    assert repo.active_calibration(station.id, (240, 140)) is None


def test_physical_reference_verification_calculates_error_and_deactivates_on_failure(station_db):
    session, _ = station_db
    repo = StationRepository(session)
    station = repo.create_or_update("QC-PHYS", "Table", source_identifier="camera")
    profile = repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                    _calibration_payload(), "VALID")
    event = repo.record_verification(
        profile.id, "PASS", "Verified plate P-12", "QA",
        reference_width_cm=20, reference_height_cm=10,
        measured_width_cm=20.1, measured_height_cm=10.4,
        threshold_cm=0.2,
    )
    assert event.result == "FAIL"
    assert event.verification_type == "PHYSICAL_REFERENCE"
    assert event.max_error_cm == pytest.approx(0.4)
    assert profile.active is False
    assert profile.physical_verification_status == "FAIL"


def test_operator_acknowledgment_cannot_activate_unverified_profile(station_db):
    session, _ = station_db
    repo = StationRepository(session)
    station = repo.create_or_update("QC-UNV", "Table", source_identifier="camera")
    profile = repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                    _calibration_payload(), "UNVERIFIED")
    assert profile.active is True and profile.validation_status == "VALID"
    assert profile.profile_status == "UNVERIFIED"
    loaded = repo.active_calibration(station.id, (240, 140))
    assert loaded is None
    repo.record_verification(profile.id, "PASS", "Operator acknowledgment only", "QA")
    assert repo.active_calibration(station.id, (240, 140)) is None
    assert profile.physical_verification_status == "NOT_PHYSICALLY_VERIFIED"


def test_physical_reference_pass_activates_unverified_profile(station_db):
    session, _ = station_db
    repo = StationRepository(session)
    station = repo.create_or_update("QC-PASS", "Table", source_identifier="camera")
    profile = repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                    _calibration_payload(), "UNVERIFIED")
    event = repo.record_verification(
        profile.id, "PASS", "Verified plate P-13", "QA",
        reference_width_cm=20, reference_height_cm=10,
        measured_width_cm=20.1, measured_height_cm=10.1,
        threshold_cm=0.2,
    )
    assert event.result == "PASS" and event.max_error_cm == pytest.approx(0.1)
    assert profile.physical_verification_status == "PASS"
    assert profile.profile_status == "VERIFIED" and profile.active
    assert repo.active_calibration(station.id, (240, 140)) is profile


def test_camera_or_source_change_blocks_previously_verified_profile(station_db):
    session, _ = station_db
    cameras = CameraRepository(session)
    assigned = cameras.create("Overhead A", source_type="webcam")
    other = cameras.create("Overhead B", source_type="webcam")
    repo = StationRepository(session)
    station = repo.create_or_update("QC-MISMATCH", "Table", assigned.id, "camera-a")
    profile = repo.save_calibration(station.id, assigned.id, "camera-a", 240, 140, 20, 10,
                                    _calibration_payload("camera-a"), "VALID")
    repo.record_verification(
        profile.id, "PASS", "Reference plate R-2", "QA",
        reference_width_cm=20, reference_height_cm=10,
        measured_width_cm=20, measured_height_cm=10, threshold_cm=0.1)
    session.commit()
    assert repo.active_calibration(station.id, (240, 140)) is profile
    station.source_identifier = "camera-new-source"
    session.commit()
    assert repo.active_calibration(station.id, (240, 140)) is None
    station.source_identifier = "camera-a"
    station.camera_id = other.id
    session.commit()
    assert repo.active_calibration(station.id, (240, 140)) is None


def test_inspection_retains_station_and_calibration_version(station_db, tmp_path):
    session, _ = station_db
    product = ProductRepository(session).create("CAL-1", "Calibration shirt", "garment")
    variant = ProductVariantRepository(session).create(product.id, "M", "CAL-1-M")
    spec_repo = SpecificationRepository(session)
    spec = spec_repo.create(variant.id, "Station standard", "01")
    spec_repo.add_dimension(spec.id, "Overall width", 50, 1, 1)
    spec_repo.approve(spec.id, "QA")
    station_repo = StationRepository(session)
    station = station_repo.create_or_update("QC-07", "Table", source_identifier="camera")
    profile = station_repo.save_calibration(station.id, None, "camera", 240, 140, 20, 10,
                                            _calibration_payload(), "VALID")
    with pytest.raises(RepositoryError, match="unverified"):
        InspectionRepository(session).create(
            variant.id, spec.id, "INCOMPLETE", "QA operator", [],
            station_id=station.id, station_calibration_profile_id=profile.id)
    station_repo.record_verification(
        profile.id, "PASS", "Reference plate R-3", "QA",
        reference_width_cm=20, reference_height_cm=10,
        measured_width_cm=20, measured_height_cm=10, threshold_cm=0.1)
    record = InspectionRepository(session).create(
        variant.id, spec.id, "INCOMPLETE", "QA operator", [],
        station_id=station.id, station_calibration_profile_id=profile.id,
    )
    session.commit()
    assert record.station_id == station.id
    assert record.station_calibration_profile_id == profile.id
    assert record.station_calibration_profile.physical_verification_status == "PASS"
    assert record.station_calibration_profile.version == 1
    pdf_path = generate_inspection_pdf(record, tmp_path / "station-inspection.pdf")
    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF")
    page_streams = []
    for stream in re.findall(rb"stream\r?\n(.*?)\r?\n?endstream", pdf_bytes, re.DOTALL):
        try:
            decoded = base64.a85decode(stream, adobe=True)
            page_streams.append(zlib.decompress(decoded))
        except (ValueError, zlib.error):
            try:
                page_streams.append(zlib.decompress(stream))
            except zlib.error:
                page_streams.append(stream)
    rendered_text = b"\n".join(page_streams)
    assert b"QC-07" in rendered_text
    assert f"Profile #{profile.id} v{profile.version}".encode() in rendered_text
    assert b"Source: camera" in rendered_text
    assert b"Physical reference: PASS" in rendered_text


def _synthetic_chessboard(inner_columns=8, inner_rows=6, square_px=40):
    margin = 24
    image = np.full((margin * 2 + (inner_rows + 1) * square_px,
                     margin * 2 + (inner_columns + 1) * square_px, 3), 255, np.uint8)
    for row in range(inner_rows + 1):
        for col in range(inner_columns + 1):
            if (row + col) % 2 == 0:
                y0, x0 = margin + row * square_px, margin + col * square_px
                image[y0:y0 + square_px, x0:x0 + square_px] = 0
    return image


def test_grid_calibration_uses_detected_intersections_and_rectifies():
    image = _synthetic_chessboard()
    profile = calibrate_grid(image, 8, 6, 2.0, camera_id="grid-cam")
    assert profile.valid
    assert profile.reference_width_cm == pytest.approx(14.0)
    assert profile.reference_height_cm == pytest.approx(10.0)
    assert profile.pixels_per_cm == pytest.approx(20.0, abs=0.1)
    assert "RMS correspondence residual" in profile.validation_messages[0]
    warped = rectify(image, profile)
    assert (warped.shape[1], warped.shape[0]) == profile.output_size


def test_grid_calibration_rejects_missing_and_ambiguous_intersections():
    blank = np.full((320, 400, 3), 255, np.uint8)
    profile = calibrate_grid(blank, 8, 6, 2.0)
    assert not profile.valid
    assert profile.pixels_per_cm is None


def test_grid_calibration_keeps_object_outside_printed_pattern_in_a_tilted_frame():
    from core.measurement_models import SegmentationParams
    from core.pipeline import inspect_frame

    board = _synthetic_chessboard()
    plane = np.full((400, 760, 3), 255, dtype=np.uint8)
    plane[40:40 + board.shape[0], :board.shape[1]] = board
    cv2.rectangle(plane, (470, 105), (670, 205), (30, 30, 30), cv2.FILLED)
    source = np.float32([[0, 0], [759, 0], [759, 399], [0, 399]])
    target = np.float32([[80, 20], [700, 65], [745, 365], [15, 385]])
    frame = cv2.warpPerspective(plane, cv2.getPerspectiveTransform(source, target), (760, 400),
                                borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    profile = calibrate_grid(frame, 8, 6, 2.0)
    assert profile.valid, profile.validation_messages
    _, bundle = inspect_frame(frame, SegmentationParams(), profile, source_name="tilted-grid", camera_id=None)
    assert bundle.segmentation.accuracy_claim, bundle.segmentation.message
    assert bundle.segmentation.object_count == 1
    assert bundle.geometry.rotated_length_cm == pytest.approx(10.0, abs=0.2)
    assert bundle.geometry.rotated_width_cm == pytest.approx(5.0, abs=0.2)

"""Garment geometry and production chart tests using synthetic images and temporary data."""

import cv2
import csv
import json
import numpy as np
import pytest
from uuid import uuid4

import core.garment_inspection as garment_service
import core.reporting as reporting
from core.calibration import aruco_available, calibrate_fixed_table, calibrate_two_point
from core.calibration_target import TARGET_DICTIONARY, TARGET_ID, TARGET_SOURCE, detect_printed_target
from core.garment_charts import (CHART_FIELDS, DIMENSION_FIELDS, EXAMPLE_LABEL, approve_chart,
                                 create_operator_standard, eligible_entries, load_chart,
                                 suggest_size, validate_chart)
from core.garment_inspection import (GarmentScale, ModelReviewEvidence, Review, check_scale,
                                     evaluate_garment, save_garment, simulated_garment_scale)
from core.garment_models import ModelBundle, OnnxClassifier, configured_models, load_model_bundle
from core.garment_protocol import PROTOCOLS
from core.garment_vision import (CategoryPrediction, InstanceCandidate, NamedLandmark, assemble_model_proposals,
                                 automatic_measurement_eligibility, detect_outline, measure_path, path_issue,
                                 propose_landmarks, valid_mask)
from database.engine import Base, build_engine, get_database_url, get_db_session, init_db
from database.models import GarmentChart
from database.models import Inspection, InspectionSession
from database.repositories import (InspectionRepository, ProductRepository, ProductVariantRepository,
                                   SpecificationRepository, StationRepository)
from synthetic_images import crisp_params


def scene(category):
    image = np.full((360, 450, 3), 240, np.uint8)
    if category == "SHIRT":
        polygon = [(165, 80), (203, 75), (221, 89), (239, 89), (257, 75),
                   (285, 80), (340, 98), (329, 126), (285, 115), (285, 276),
                   (165, 276), (165, 115), (121, 126), (110, 98)]
    else:
        polygon = [(163, 40), (285, 40), (303, 139), (304, 236), (283, 312),
                   (237, 312), (251, 235), (227, 137), (206, 229), (208, 312),
                   (153, 312), (142, 231), (151, 133)]
    cv2.fillPoly(image, [np.array(polygon, np.int32)], (35, 35, 35))
    return image


def outline(category, image=None, **kwargs):
    return detect_outline(scene(category) if image is None else image, crisp_params(), None,
                          source="synthetic", camera_id=None, **kwargs)


@pytest.mark.parametrize("category", ["SHIRT", "TROUSER"])
def test_detects_single_upright_garment(category):
    result = outline(category)
    assert result.category == category
    assert valid_mask(result.mask, result.image.shape[:2])
    truth = scene(category)[:, :, 0] < 100
    mask = result.mask != 0
    assert (mask & truth).sum() / (mask | truth).sum() > 0.96


def test_shirt_chest_uses_approved_offset_and_internal_landmarks_abstain():
    result = outline("SHIRT")
    protocol = {"chest_width": {"offset_cm": 2.5}, "shoulder_width": {}}
    props, warnings = propose_landmarks(result, "SHIRT", "Front", protocol, 10)
    assert not warnings
    assert "shoulder_width" not in props
    chest = props["chest_width"].points
    assert chest[0][1] == chest[1][1]
    assert 140 < chest[0][1] < 165
    assert measure_path(chest, 10) == pytest.approx(12, abs=0.2)
    assert propose_landmarks(result, "SHIRT", "Front", protocol, None)[0] == {}


def test_automatic_shirt_measurements_require_topology_and_exclude_sleeves():
    result = outline("SHIRT")
    protocol = {"body_length": {}, "chest_width": {"offset_cm": 2.5},
                "body_waist_width": {"offset_cm": 2.0}, "bottom_hem_width": {},
                "shoulder_width": {}}
    candidates, _ = propose_landmarks(result, "SHIRT", "Front", protocol, 10)
    accepted, withheld = automatic_measurement_eligibility(result, "SHIRT", protocol, candidates, 10, result.image)
    assert set(accepted) == {"body_length", "chest_width", "body_waist_width", "bottom_hem_width"}
    assert "shoulder_width" in withheld
    chest_px = measure_path(accepted["chest_width"].points, 1)
    full_width_px = int(np.flatnonzero(result.mask.any(axis=0))[-1] - np.flatnonzero(result.mask.any(axis=0))[0])
    assert chest_px < full_width_px * 0.65
    assert measure_path(accepted["body_length"].points, 10) > 10
    assert all(item.evidence == "AUTOMATIC_GEOMETRY" for item in accepted.values())
    without_chest = dict(candidates)
    without_chest.pop("chest_width")
    partial, reasons = automatic_measurement_eligibility(
        result, "SHIRT", protocol, without_chest, 10, result.image)
    assert "body_length" in partial and "chest_width" not in partial
    assert "torso edges" in reasons["chest_width"]


def test_automatic_trouser_only_uses_supported_outline_measurements():
    result = outline("TROUSER")
    protocol = {"flat_waist_width": {}, "overall_length": {}, "leg_opening_width": {},
                "front_rise": {}, "inseam_length": {}, "hip_width": {"offset_cm": 4}}
    candidates, _ = propose_landmarks(result, "TROUSER", "Front", protocol, 10)
    accepted, withheld = automatic_measurement_eligibility(result, "TROUSER", protocol, candidates, 10, result.image)
    assert set(accepted) == {"flat_waist_width", "overall_length", "leg_opening_width"}
    assert {"front_rise", "inseam_length", "hip_width"}.issubset(withheld)
    assert measure_path(accepted["flat_waist_width"].points, 10, circumference=True) > 0
    assert measure_path(accepted["overall_length"].points, 10) > 0


def test_automatic_geometry_abstains_without_scale_or_clear_silhouette():
    result = outline("SHIRT")
    protocol = {"body_length": {}}
    candidates, _ = propose_landmarks(result, "SHIRT", "Front", protocol, 10)
    accepted, reasons = automatic_measurement_eligibility(result, "SHIRT", protocol, candidates, None, result.image)
    assert "body_length" in accepted
    assert measure_path(accepted["body_length"].points, 1) > 0
    assert not reasons
    result.instance_score = 0.4
    rejected, confidence_reasons = automatic_measurement_eligibility(
        result, "SHIRT", protocol, candidates, 10, result.image)
    assert rejected == {}
    assert "confidence" in confidence_reasons["body_length"].lower()


def test_automatic_no_scale_keeps_pixel_evidence_and_marks_qc_incomplete(chart_db, tmp_path, monkeypatch):
    monkeypatch.setattr(garment_service, "PROJECT_ROOT", tmp_path)
    result = outline("SHIRT")
    protocol = {"body_length": {}, "chest_width": {"offset_cm": 2.5}}
    candidates, _ = propose_landmarks(result, "SHIRT", "Front", protocol, None)
    accepted, reasons = automatic_measurement_eligibility(result, "SHIRT", protocol, candidates, None, result.image)
    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="M", common_tolerance=1,
            dimensions=[{"dimension": "body_length", "target_cm": 26.3},
                        {"dimension": "chest_width", "target_cm": 14.6, "offset_cm": 2.5}])
        declared = eligible_entries(chart)[0]
        scale = GarmentScale(None, "NO ELIGIBLE SCALE",
                             "Physical calibration required.")
        decision, _, evidence = evaluate_garment(
            chart, declared, result, "Front", scale, accepted, {}, flat_confirmed=False, automatic_mode=True,
            entries=eligible_entries(chart), automatic_reasons=reasons)
        from core.inspection_sessions import start_session
        active = start_session(session, chart, name="Pixel-only acceptance")
        record = save_garment(session, chart=chart, declared=declared, original=result.image,
            outline=result, view="Front", scale=scale, proposals=accepted, reviews={}, flat_confirmed=False,
            operator="Test operator", batch="", source="fixture", camera_id=None, source_type="synthetic",
            captured_at=None, request_id=uuid4(), inspection_session_id=active.id,
            automatic_reasons=reasons, automatic_mode=True, estimated_proposals=candidates)
        stored = record.garment_evidence.snapshot["measurements"]
    assert decision.overall_status == "INCOMPLETE"
    assert evidence["body_length"]["actual_px"] == pytest.approx(
        measure_path(accepted["body_length"].points, 1))
    assert evidence["body_length"]["actual_cm"] is None
    assert evidence["chest_width"]["actual_px"] is None
    assert "calibration" in evidence["chest_width"]["reason"].lower()
    assert stored["body_length"]["actual_px"] == pytest.approx(evidence["body_length"]["actual_px"])
    assert stored["body_length"]["proposed_px"] == pytest.approx(evidence["body_length"]["proposed_px"])
    assert stored["body_length"]["actual_cm"] is None
    assert record.overall_status == "INCOMPLETE"
    csv_text = reporting.export_inspections_to_csv([record])
    csv_row = next(csv.DictReader(csv_text.splitlines()))
    saved_pixels = json.loads(csv_row["pom_pixel_evidence_json"])
    assert saved_pixels["body_length"]["proposed_px"] == pytest.approx(evidence["body_length"]["proposed_px"])
    assert saved_pixels["body_length"]["accepted_evidence"] == "AUTOMATIC_GEOMETRY"
    pdf_path = reporting.generate_inspection_pdf(record, tmp_path / "pixel-only.pdf")
    assert pdf_path.exists() and pdf_path.stat().st_size > 0


@pytest.mark.skipif(not aruco_available(), reason="This OpenCV build has no ArUco detector")
def test_printed_size_inspector_target_is_an_eligible_physical_upload_scale(chart_db):
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, TARGET_DICTIONARY))
    marker = cv2.aruco.generateImageMarker(dictionary, TARGET_ID, 101)
    image = np.full((350, 640), 25, dtype=np.uint8)
    image[62:75, 32:45] = 255
    image[75:176, 45:146] = marker
    image[176:189, 32:45] = 255
    image[62:75, 146:159] = 255
    image[176:189, 146:159] = 255
    profile = detect_printed_target(cv2.cvtColor(image, cv2.COLOR_GRAY2BGR), camera_id="upload:fixture")
    assert profile.valid and profile.source == TARGET_SOURCE
    with get_db_session(chart_db) as session:
        scale = check_scale(session, profile, frame_size=(640, 350), camera_id="upload:fixture",
                            source_type="image_upload", same_frame=True, reference_confirmed=True)
    assert scale.pixels_per_cm == pytest.approx(profile.pixels_per_cm)
    assert not scale.simulated


@pytest.mark.parametrize(("target_shift", "expected"), [(0.0, "PASS"), (5.0, "FAIL")])
def test_automatic_eligible_measurements_decide_without_manual_points(chart_db, target_shift, expected):
    from core.garment_vision import Outline
    result = outline("SHIRT")
    scale = simulated_garment_scale(10, (result.image.shape[1], result.image.shape[0]))
    protocol = {"body_length": {}, "chest_width": {"offset_cm": 2.5}}
    candidates, _ = propose_landmarks(result, "SHIRT", "Front", protocol, scale.pixels_per_cm)
    accepted, reasons = automatic_measurement_eligibility(
        result, "SHIRT", protocol, candidates, scale.pixels_per_cm, result.image)
    targets = {name: measure_path(item.points, scale.pixels_per_cm) + target_shift
               for name, item in accepted.items()}
    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="M", common_tolerance=1.0,
            dimensions=[{"dimension": "body_length", "target_cm": targets["body_length"]},
                        {"dimension": "chest_width", "target_cm": targets["chest_width"], "offset_cm": 2.5}])
        declared = eligible_entries(chart)[0]
        decision, _, evidence = evaluate_garment(
            chart, declared, result, "Front", scale, accepted,
            {}, flat_confirmed=False, automatic_mode=True,
            entries=eligible_entries(chart), automatic_reasons=reasons)
        assert decision.overall_status == expected
        assert {item.dimension_name for item in decision.dimensions if item.actual_cm is not None} == set(accepted)
        assert evidence["body_length"]["landmarks"]
        assert all(row["accepted_evidence"] == "AUTOMATIC_GEOMETRY" for row in evidence.values())


def test_angled_sleeve_guides_are_visible_without_becoming_approved_measurements():
    from core.garment_inspection import proposal_review_issue
    from tests.synthetic_images import shirt_with_visible_joins

    result = outline("SHIRT", shirt_with_visible_joins(long_sleeves=True))
    protocol = {"sleeve_length_left": {}, "sleeve_length_right": {}}
    proposals, warnings = propose_landmarks(result, "SHIRT", "Front", protocol, 10)
    assert not warnings
    assert set(proposals) == set(protocol)
    for name, proposal in proposals.items():
        assert 230 < proposal.points[-1][1] < 250
        assert proposal.evidence == "CONTOUR"
        assert proposal_review_issue(name, PROTOCOLS["SHIRT"][name], proposal)


def test_trouser_seams_are_distinct_paths_and_rise_is_manual():
    result = outline("TROUSER")
    names = {"inseam_length", "outseam_length", "front_rise", "back_rise", "hip_width"}
    protocol = {name: {"offset_cm": 4} for name in names}
    props, _ = propose_landmarks(result, "TROUSER", "Front", protocol, 10)
    assert not {"front_rise", "back_rise"} & props.keys()
    for name in ("inseam_length", "outseam_length"):
        path = props[name].points
        assert len(path) >= 3
        assert measure_path(path, 10) > measure_path((path[0], path[-1]), 10)
        assert path_issue(path, PROTOCOLS["TROUSER"][name], result.mask) is None
        assert path_issue((path[0], path[-1]), PROTOCOLS["TROUSER"][name], result.mask)
    assert props["inseam_length"].points[-1][0] > props["outseam_length"].points[-1][0]
    assert measure_path(((0, 0), (3, 4)), 1, circumference=True) == 10
    assert measure_path(((0, 0), (3, 4)), float("nan")) is None


def test_multiple_objects_and_model_fallback():
    image = scene("SHIRT")
    cv2.rectangle(image, (15, 35), (70, 100), (35, 35, 35), -1)
    assert outline("SHIRT", image).mask is None

    class Unavailable:
        version = "test"

        def predict_mask(self, image):
            raise FileNotFoundError("test")

        def predict(self, *args):
            raise OSError("test")

    result = outline("SHIRT", detector=Unavailable())
    assert result.category == "SHIRT" and result.warnings
    proposed, warnings = propose_landmarks(result, "SHIRT", "Front",
                                           {"bottom_hem_width": {}}, 10, Unavailable())
    assert "bottom_hem_width" in proposed and warnings


def chart_payload():
    from core.garment_protocol import PROTOCOL_VERSION

    dimensions = [
        {"dimension": "chest_width", "target_cm": 12, "lower_tolerance_cm": 1,
         "upper_tolerance_cm": 2, "unit": "cm", "required": True, "offset_cm": 2.5, "basis": "direct"},
        {"dimension": "bottom_hem_width", "target_cm": 12, "lower_tolerance_cm": 1,
         "upper_tolerance_cm": 1, "unit": "cm", "required": True, "basis": "direct"},
    ]
    return {"code": "TEST", "version": "01", "category": "SHIRT", "brand": "Brand",
            "manufacturer": "Maker", "customer": "Customer", "style": "Tee", "fit_system": "Unisex",
            "fit_type": "Regular", "effective_date": "2024-01-01", "protocol_version": PROTOCOL_VERSION,
            "entries": [{"size": "S", "sku": "TEE-S", "dimensions": dimensions},
                        {"size": "M", "sku": "TEE-M",
                         "dimensions": [dict(d, target_cm=13) for d in dimensions]}]}


@pytest.mark.parametrize(("category", "pom_name", "sizes"), [
    ("SHIRT", "chest_width", [("S", 44.0), ("M", 50.0), ("L", 56.0)]),
    ("TROUSER", "flat_waist_width", [("30", 38.0), ("32", 41.0), ("34", 44.0)]),
])
def test_create_standard_entry_is_single_size_and_keeps_that_sizes_targets(category, pom_name, sizes):
    from types import SimpleNamespace
    from ui.garment import _build_single_size_entry

    entries = []
    for size, target in sizes:
        variant = SimpleNamespace(size=size, SKU=f"SKU-{size}")
        lower, upper = target / 100, target / 50
        values = {pom_name: (target, lower, upper, True, "direct", None)}
        entries.append(_build_single_size_entry(variant, values, PROTOCOLS[category]))

    assert [(entry["size"], entry["sku"]) for entry in entries] == [
        (size, f"SKU-{size}") for size, _ in sizes]
    assert [entry["dimensions"][0]["target_cm"] for entry in entries] == [target for _, target in sizes]
    assert [entry["dimensions"][0]["lower_tolerance_cm"] for entry in entries] == [target / 100 for _, target in sizes]
    assert [entry["dimensions"][0]["upper_tolerance_cm"] for entry in entries] == [target / 50 for _, target in sizes]
    assert all(len(entry["dimensions"]) == 1 for entry in entries)


def test_create_standard_dimension_state_is_separate_by_size_and_version():
    from ui.garment import _standard_dimension_key

    keys = {
        _standard_dimension_key(7, variant_id, "QA-SHIRT", version, "chest_width", "target")
        for variant_id, version in ((1, "01"), (2, "01"), (3, "01"), (1, "02"))
    }
    assert len(keys) == 4


@pytest.mark.parametrize(("category", "sizes", "pom"), [
    ("SHIRT", [("S", 46), ("M", 51), ("L", 56)], "shoulder_width"),
    ("TROUSER", [("30", 38), ("32", 41), ("34", 44)], "flat_waist_width"),
])
def test_quick_test_standards_are_one_size_and_never_copy_targets(chart_db, category, sizes, pom):
    charts = []
    with get_db_session(chart_db) as db:
        for size, target in sizes:
            chart = create_operator_standard(db, category=category, size=size, common_tolerance=1.0,
                dimensions=[{"dimension": pom, "target_cm": target, "required": True, "basis": "direct"},
                            {"dimension": next(n for n in PROTOCOLS[category]
                                                if n != pom and not PROTOCOLS[category][n].offset),
                             "target_cm": target + 10, "required": True, "basis": "direct"}])
            charts.append(chart.id)
            assert chart.metadata_snapshot["standard_mode"] == "OPERATOR_DEFINED"
            assert chart.entries[0].specification.status == "OPERATOR_DEFINED"
            assert chart.entries[0].specification.dimensions[0].target_cm == target
        assert len({entry.size for chart_id in charts for entry in db.get(GarmentChart, chart_id).entries}) == len(sizes)
        assert [db.get(GarmentChart, chart_id).entries[0].specification.dimensions[0].target_cm
                for chart_id in charts] == [target for _, target in sizes]


def test_quick_test_standard_explicit_offset_and_session_provenance(chart_db):
    from core.inspection_sessions import start_session
    with get_db_session(chart_db) as db:
        with pytest.raises(ValueError, match="explicit positive"):
            create_operator_standard(db, category="SHIRT", size="M", common_tolerance=1,
                dimensions=[{"dimension": "chest_width", "target_cm": 50, "offset_cm": 0},
                            {"dimension": "body_length", "target_cm": 70}])
        chart = create_operator_standard(db, category="SHIRT", size="M", common_tolerance=1,
            dimensions=[{"dimension": "chest_width", "target_cm": 50, "offset_cm": 2.5},
                        {"dimension": "body_length", "target_cm": 70}])
        assert eligible_entries(chart)
        record = start_session(db, chart)
        assert record.active_chart_id == chart.id
        assert "NOT MANUFACTURER APPROVED" in chart.approved_by


@pytest.fixture
def chart_db(tmp_path, monkeypatch):
    monkeypatch.setenv("GARMENT_CHART_ADMIN_TOKEN", "test-only")
    engine = build_engine(get_database_url(tmp_path / "garments.sqlite3"))
    init_db(engine)
    with get_db_session(engine) as session:
        product = ProductRepository(session).create("TEE", "Tee", "garment")
        for size in ("S", "M"):
            ProductVariantRepository(session).create(product.id, size, SKU=f"TEE-{size}")
    yield engine
    engine.dispose()


def test_chart_approval_matching_and_restart(chart_db):
    with get_db_session(chart_db) as session:
        with pytest.raises(ValueError, match="credential"):
            approve_chart(session, chart_payload(), approver="Tester", credential="")
        chart = approve_chart(session, chart_payload(), approver="Tester", credential="test-only", manufacturer_review="Fixture approval QA-01")
        chart_id = chart.id
    init_db(chart_db)
    with get_db_session(chart_db) as session:
        chart = session.get(GarmentChart, chart_id)
        entries = eligible_entries(chart)
        assert chart.version == "01"
        assert suggest_size(entries, {"chest_width": 12}, calibrated=True).status == "INSUFFICIENT DATA"
        both = {"chest_width": 12, "bottom_hem_width": 12}
        match = suggest_size(entries, both, calibrated=True)
        assert match.status == "AMBIGUOUS"
        assert match.suggested_size == "S"
        assert suggest_size(entries, both, calibrated=False).status == "INSUFFICIENT DATA"
        assert suggest_size(entries, dict.fromkeys(both, 25), calibrated=True).status == "NO MATCH"
        assert suggest_size(entries, dict.fromkeys(both, 11), calibrated=True).suggested_size == "S"


def test_chart_requires_consistent_protocol():
    payload = chart_payload()
    payload["entries"][1]["dimensions"][0]["offset_cm"] = 3
    with pytest.raises(ValueError, match="same"):
        validate_chart(payload)


def test_csv_and_json_import_agree():
    import csv
    import io
    import json

    payload = chart_payload()
    output = io.StringIO()
    writer = csv.DictWriter(output, CHART_FIELDS + ("size", "sku") + DIMENSION_FIELDS)
    writer.writeheader()
    for entry in payload["entries"]:
        for dim in entry["dimensions"]:
            writer.writerow({**{key: payload[key] for key in CHART_FIELDS}, "size": entry["size"], "sku": entry["sku"], **dim})
    assert load_chart(output.getvalue().encode(), "csv") == load_chart(json.dumps(payload).encode(), "json")


def test_physical_scale_requires_reference_and_frame(chart_db):
    from dataclasses import replace

    profile = calibrate_two_point((20, 30), (120, 30), 10, image_size=(450, 360), camera_id="sample")
    args = dict(frame_size=(450, 360), camera_id="sample", source_type="image_upload", same_frame=True,
                reference_confirmed=True)
    with get_db_session(chart_db) as session:
        assert check_scale(session, profile, **args).pixels_per_cm == 10
        assert check_scale(session, profile, **dict(args, reference_confirmed=False)).profile is None
        assert check_scale(session, profile, **dict(args, same_frame=False)).profile is None
        assert check_scale(session, profile, **dict(args, camera_id="other")).profile is None
        assert check_scale(session, replace(profile, pixels_per_cm=float("inf")), **args).profile is None
        assert check_scale(session, replace(profile, source="size-inspector-print-v1"), **args).profile is None


def test_simulation_scale_converts_pixels_but_is_never_physical_calibration(chart_db):
    from core.garment_vision import measure_path

    scale = simulated_garment_scale(10, (450, 360))
    assert scale.simulated and scale.pixels_per_cm == 10
    assert measure_path(((0, 0), (120, 0)), scale.pixels_per_cm) == pytest.approx(12)
    # A size target is deliberately absent from the scale API: it cannot calibrate itself.
    assert simulated_garment_scale(10, (450, 360)).pixels_per_cm == scale.pixels_per_cm
    assert simulated_garment_scale(0, (450, 360)).pixels_per_cm is None
    with get_db_session(chart_db) as session:
        assert check_scale(session, scale.profile, frame_size=(450, 360), camera_id=None,
                           source_type="synthetic", same_frame=True, reference_confirmed=True).pixels_per_cm is None


@pytest.mark.parametrize(("body_px", "expected_status"), [(1400, "PASS"), (1500, "FAIL")])
def test_simulated_body_length_and_chest_share_reviewed_pixel_paths(chart_db, body_px, expected_status):
    from core.garment_vision import Outline, Proposal

    image = np.zeros((1600, 1400, 3), dtype=np.uint8)
    mask = np.full((1600, 1400), 255, dtype=np.uint8)
    reviewed_outline = Outline(image, mask, category="SHIRT")
    body = ((500.0, 50.0), (500.0, 50.0 + body_px))
    chest = ((180.0, 300.0), (1220.0, 300.0))
    scale = simulated_garment_scale(20, (1400, 1600))
    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="M", common_tolerance=1,
            dimensions=[{"dimension": "body_length", "target_cm": 70},
                        {"dimension": "chest_width", "target_cm": 52, "offset_cm": 2.5}])
        declared = eligible_entries(chart)[0]
        decision, _, evidence = evaluate_garment(
            chart, declared, reviewed_outline, "Front", scale,
            {"body_length": Proposal(body), "chest_width": Proposal(chest)},
            {"body_length": Review("MANUAL", body),
             "chest_width": Review("MANUAL", chest, anchor=(500.0, 250.0))},
            flat_confirmed=True, entries=eligible_entries(chart))
        assert decision.overall_status == expected_status
        assert evidence["body_length"]["actual_px"] == pytest.approx(body_px)
        assert evidence["chest_width"]["actual_px"] == pytest.approx(1040)
        assert decision.dimensions[0].actual_cm == pytest.approx(body_px / 20)
        assert decision.dimensions[1].actual_cm == pytest.approx(52)
        if body_px == 1400:
            slower_scale = simulated_garment_scale(10, (1400, 1600))
            _, _, slower_evidence = evaluate_garment(
                chart, declared, reviewed_outline, "Front", slower_scale, {},
                {"body_length": Review("MANUAL", body),
                     "chest_width": Review("MANUAL", chest, anchor=(500.0, 275.0))},
                flat_confirmed=True, entries=eligible_entries(chart))
            assert slower_evidence["body_length"]["actual_px"] == evidence["body_length"]["actual_px"]
            assert slower_evidence["chest_width"]["actual_px"] == evidence["chest_width"]["actual_px"]
            assert slower_evidence["body_length"]["actual_cm"] == pytest.approx(140)
            assert slower_evidence["chest_width"]["actual_cm"] == pytest.approx(104)


def test_simulated_incomplete_when_required_body_length_is_unreviewed(chart_db):
    from core.garment_vision import Outline, Proposal

    image = np.zeros((1600, 1400, 3), dtype=np.uint8)
    outline_result = Outline(image, np.full((1600, 1400), 255, dtype=np.uint8), category="SHIRT")
    chest = ((180.0, 300.0), (1220.0, 300.0))
    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="M", common_tolerance=1,
            dimensions=[{"dimension": "body_length", "target_cm": 70},
                        {"dimension": "chest_width", "target_cm": 52, "offset_cm": 2.5}])
        decision, _, evidence = evaluate_garment(
            chart, eligible_entries(chart)[0], outline_result, "Front",
            simulated_garment_scale(20, (1400, 1600)),
            {"body_length": Proposal(()), "chest_width": Proposal(chest)},
            {"chest_width": Review("MANUAL", chest, anchor=(500.0, 250.0))},
            flat_confirmed=True, entries=eligible_entries(chart))
        assert decision.overall_status == "INCOMPLETE"
        assert decision.dimensions[0].actual_cm is None
        assert decision.dimensions[1].actual_cm == pytest.approx(52)
        assert evidence["body_length"]["status"] == "MISSING"


def test_simulated_inspection_keeps_provenance_without_physical_calibration(chart_db, tmp_path, monkeypatch):
    monkeypatch.setattr(garment_service, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(reporting, "PROJECT_ROOT", tmp_path)
    original = scene("SHIRT")
    result = outline("SHIRT", original)
    scale = simulated_garment_scale(10, (original.shape[1], original.shape[0]))
    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="S", common_tolerance=1,
            dimensions=[{"dimension": "chest_width", "target_cm": 12, "offset_cm": 2.5},
                        {"dimension": "bottom_hem_width", "target_cm": 12}])
        declared = eligible_entries(chart)[0]
        from core.inspection_sessions import start_session
        inspection_session = start_session(session, chart, name="Simulated garment test")
        proposals, _ = propose_landmarks(result, "SHIRT", "Front", chart.protocol, scale.pixels_per_cm)
        assert {"chest_width", "bottom_hem_width"} <= proposals.keys()
        reviews = {"chest_width": Review("MANUAL", proposals["chest_width"].points, (170, 127)),
                   "bottom_hem_width": Review("MANUAL", proposals["bottom_hem_width"].points)}
        record = save_garment(session, chart=chart, declared=declared, original=original, outline=result,
            view="Front", scale=scale, proposals=proposals, reviews=reviews, flat_confirmed=True,
            operator="QA", batch="SIM", source="synthetic-shirt.png", camera_id=None,
            source_type="synthetic", captured_at=None, request_id=uuid4(),
            inspection_session_id=inspection_session.id)
        assert record.calibration_id is None
        assert record.garment_evidence.snapshot["measurement_mode"] == "SIMULATION"
        assert record.garment_evidence.snapshot["simulated_pixels_per_cm"] == 10
        assert record.garment_evidence.snapshot["display_status"] == "SIMULATED PASS"
        record_id = record.id
    with get_db_session(chart_db) as session:
        restored = InspectionRepository(session).get(record_id)
        paragraphs = []
        original_paragraph = reporting.Paragraph
        def capture_paragraph(value, *args, **kwargs):
            paragraphs.append(str(value))
            return original_paragraph(value, *args, **kwargs)
        monkeypatch.setattr(reporting, "Paragraph", capture_paragraph)
        pdf = reporting.generate_inspection_pdf(restored, tmp_path / "simulated.pdf")
        csv_text = reporting.export_inspections_to_csv([restored])
        assert pdf.read_bytes().startswith(b"%PDF")
        assert "SIMULATED PASS" in " ".join(paragraphs)
        assert "NOT PHYSICALLY VERIFIED" in " ".join(paragraphs)
        assert "SIMULATED PASS" in csv_text and "SIMULATION" in csv_text


def test_garment_fixed_station_requires_verified_matching_source(chart_db):
    profile = calibrate_fixed_table([(10, 10), (410, 10), (410, 300), (10, 300)], 40, 29,
                                    image_size=(450, 360), camera_id="camera", source="camera")
    with get_db_session(chart_db) as session:
        repo = StationRepository(session)
        station = repo.create_or_update("GARMENT", "Garment table", source_identifier="camera")
        row = repo.save_calibration(station.id, None, "camera", 450, 360, 40, 29, profile.to_dict(), "VALID")
        args = dict(frame_size=(450, 360), camera_id="camera", source_type="local_webcam", same_frame=True,
                    reference_confirmed=False, station_id=station.id, station_profile_id=row.id)
        assert check_scale(session, profile, **args).profile is None
        repo.record_verification(row.id, "PASS", "Independent reference", "QA", reference_width_cm=40,
                                 reference_height_cm=29, measured_width_cm=40, measured_height_cm=29, threshold_cm=0.1)
        assert check_scale(session, profile, **args).station_profile_id == row.id
        assert check_scale(session, profile, **dict(args, source_type="image_upload")).profile is None
        assert check_scale(session, profile, **dict(args, camera_id="different")).profile is None


def test_manual_offset_uses_reference_and_approved_distance(chart_db):
    result = outline("SHIRT")
    profile = calibrate_two_point((20, 30), (120, 30), 10, image_size=(450, 360), camera_id="sample")
    with get_db_session(chart_db) as session:
        chart = approve_chart(session, chart_payload(), approver="Tester", credential="test-only", manufacturer_review="Fixture approval QA-01")
        scale = check_scale(session, profile, frame_size=(450, 360), camera_id="sample", source_type="image_upload",
                            same_frame=True, reference_confirmed=True)
        entries = eligible_entries(chart)
        for row, expected in ((152, 12), (160, None)):
            reviews = {"chest_width": Review("MANUAL", ((165, row), (285, row)), (170, 127))}
            decision, _, data = evaluate_garment(chart, entries[0], result, "Front", scale, {}, reviews,
                                                 flat_confirmed=True, entries=entries)
            assert decision.dimensions[0].actual_cm == expected
            assert data["chest_width"]["manual_offset_reference"]["y"] == 127


def test_review_snapshot_and_pdf_agree_after_reopen(chart_db, tmp_path, monkeypatch):
    monkeypatch.setattr(garment_service, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(reporting, "PROJECT_ROOT", tmp_path)
    result = outline("SHIRT")
    profile = calibrate_two_point((20, 30), (120, 30), 10, image_size=(450, 360), camera_id="sample")
    request_id = uuid4()
    interrupted = tmp_path / "data" / "inspections" / f"GAR-{request_id.hex.upper()}"
    interrupted.mkdir(parents=True)
    (interrupted / "original.png").write_bytes(b"interrupted write")
    with get_db_session(chart_db) as session:
        chart = approve_chart(session, chart_payload(), approver="QA Tester", credential="test-only", manufacturer_review="Fixture approval QA-01")
        scale = check_scale(session, profile, frame_size=(450, 360), camera_id="sample", source_type="image_upload",
                            same_frame=True, reference_confirmed=True)
        entries = eligible_entries(chart)
        from core.inspection_sessions import start_session
        inspection_session = start_session(session, chart, name="Sequential QA", batch_number="REGRESSION")
        proposals, _ = propose_landmarks(result, "SHIRT", "Front", chart.protocol, scale.pixels_per_cm)
        points = tuple((float(x), float(y)) for x, y in proposals["bottom_hem_width"].points)
        reviews = {"chest_width": Review("MANUAL", proposals["chest_width"].points, (170, 127)),
                   "bottom_hem_width": Review("MANUAL", points)}
        decision, _, evidence = evaluate_garment(chart, entries[0], result, "Front", scale, proposals, {},
                                                 flat_confirmed=True, entries=entries)
        assert decision.overall_status == "INCOMPLETE"
        assert evidence["chest_width"]["status"] == "UNREVIEWED"
        uncalibrated, match, _ = evaluate_garment(chart, entries[0], result, "Front", GarmentScale(None, "NONE", "Missing"),
                                                 proposals, reviews, flat_confirmed=True, entries=entries)
        assert uncalibrated.overall_status == "INCOMPLETE"
        assert all(d.actual_cm is None for d in uncalibrated.dimensions)
        assert match.status == "INSUFFICIENT DATA"
        args = dict(chart=chart, declared=entries[0], original=scene("SHIRT"), outline=result,
                    view="Front", scale=scale, proposals=proposals, reviews=reviews, flat_confirmed=True,
                    operator="QA <Tester>", batch="REGRESSION", source="test-shirt.png", camera_id="sample",
                    source_type="image_upload", captured_at=None, request_id=request_id,
                    inspection_session_id=inspection_session.id)
        record = save_garment(session, **args)
        record_id = record.id
        assert record.inspection_session_id == inspection_session.id
        assert save_garment(session, **args).id == record_id
        second_record = save_garment(session, **{**args, "request_id": uuid4(), "source": "test-shirt-2.png"})
        assert second_record.id != record_id
        assert second_record.inspection_number != record.inspection_number
        assert second_record.inspection_session_id == inspection_session.id
        for index in range(98):
            session.add(Inspection(inspection_number=f"GAR-SESSION-{index:03d}",
                                   inspection_session_id=inspection_session.id,
                                   product_variant_id=entries[0].specification.product_variant_id,
                                   specification_id=entries[0].specification_id,
                                   operator_name="QA", overall_status="PASS"))
        session.flush()
        revised = chart_payload()
        revised["version"] = "02"
        revised["entries"][0]["dimensions"][0]["target_cm"] = 14
        revised_chart = approve_chart(session, revised, approver="QA Tester", credential="test-only", manufacturer_review="Fixture approval QA-01")
        from core.inspection_sessions import change_standard
        change_standard(session, inspection_session, revised_chart)
        assert record.garment_evidence.snapshot["chart"]["version"] == "01"
        revised_chart_id = revised_chart.id
    init_db(chart_db)
    with get_db_session(chart_db) as session:
        record = InspectionRepository(session).get(record_id)
        saved = record.garment_evidence
        assert saved.snapshot["chart"]["version"] == "01"
        assert saved.snapshot["measurements"]["bottom_hem_width"]["status"] == "CORRECTED"
        assert saved.snapshot["measurements"]["chest_width"]["landmarks"][0]["confidence"] is None
        assert record.overall_status == "PASS"
        assert record.inspection_session_id == inspection_session.id
        assert record.measurements[0].expected_cm == 12
        assert record.measurements[0].actual_cm == saved.snapshot["measurements"]["chest_width"]["actual_cm"]
        from core.inspection_sessions import resume_session, session_summary
        restored_session = resume_session(session, inspection_session.id)
        assert restored_session.active_chart_id == revised_chart_id
        summary = session_summary(session, restored_session)
        assert summary["total"] == 100 and len(set(summary["inspection_ids"])) == 100
        assert summary["PASS"] == 100 and summary["FAIL"] == 0 and summary["INCOMPLETE"] == 0
        assert summary["standard_versions"] == [("TEST", "01")]
        assert reporting.generate_session_pdf(restored_session, summary["inspections"]).startswith(b"%PDF")
        from core.inspection_sessions import finish_session
        finish_session(session, restored_session)
        assert restored_session.status == "FINISHED" and restored_session.finished_at is not None
        rendered = []
        original_paragraph = reporting.Paragraph

        def capture_paragraph(value, *args, **kwargs):
            rendered.append(value)
            return original_paragraph(value, *args, **kwargs)

        monkeypatch.setattr(reporting, "Paragraph", capture_paragraph)
        path = reporting.generate_inspection_pdf(record, tmp_path / "garment.pdf")
        assert path.read_bytes().startswith(b"%PDF")
        assert (tmp_path / record.annotated_image_path).is_file()
        assert (interrupted / "original.png").read_bytes().startswith(b"\x89PNG")
        assert f"{record.measurements[0].actual_cm:.2f} cm" in rendered
        assert f"{record.measurements[0].expected_cm:.2f} cm" in rendered
        assert any("TEST v01" in value for value in rendered)


def test_trouser_frame_review_draws_dimensions_and_traced_seams(chart_db, monkeypatch):
    import math

    from streamlit.testing.v1 import AppTest

    import core.annotation as annotation
    import database.engine as database_engine

    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", chart_db)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(chart_db))
    labels = []
    original_put_label = annotation._put_label

    def capture_label(canvas, label, *args):
        labels.append(label)
        return original_put_label(canvas, label, *args)

    monkeypatch.setattr(annotation, "_put_label", capture_label)
    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["captured_bgr"] = scene("TROUSER")
    app.session_state["source_name"] = "trousers.png"
    app.session_state["camera_id"] = "sample"
    app.session_state["capture_timestamp"] = 1.0
    app.session_state["capture_source_type"] = "synthetic"
    app.run(timeout=60)
    next(widget for widget in app.button if widget.label == "Measure object").click().run(timeout=60)
    assert not app.exception

    def trouser_rows():
        return next(table.value.set_index("Measurement") for table in app.tabs[3].dataframe
                    if "Measurement" in table.value)

    rows = trouser_rows()
    for label in ("Overall length", "Waistband width", "Hip guide width", "Thigh guide width",
                  "Knee guide width", "Leg opening width"):
        assert rows.loc[label, "Method"] == "AUTO"
        assert rows.loc[label, "Centimetres"] == "UNCALIBRATED"
        assert any(item.startswith(f"~{label} ") and item.endswith(" px") for item in labels)
    assert rows.loc["Inseam length", "Method"] == "UNAVAILABLE"

    app.session_state["two_point_points"] = [(20.0, 20.0), (120.0, 20.0)]
    app.run(timeout=60)
    app.number_input(key="manual_two_point_length_cm").set_value(10.0)
    app.checkbox(key="manual_two_point_length_confirmed").check()
    app.checkbox(key="manual_two_point_exclude_reference").uncheck()
    app.run(timeout=60)
    labels.clear()
    next(widget for widget in app.button if widget.label == "Validate two-point calibration").click().run(timeout=60)
    assert not app.exception
    rows = trouser_rows()
    for label in ("Overall length", "Waistband width"):
        pixels = float(rows.loc[label, "Pixels"].removesuffix(" px"))
        assert rows.loc[label, "Centimetres"] == f"{pixels / 10:.2f} cm"
        assert f"~{label} {pixels / 10:.2f} cm ({pixels:.1f} px)" in labels

    next(widget for widget in app.checkbox if widget.label == "Correct or add garment measurements").check().run(timeout=60)
    app.selectbox(key="review_garment_manual_name").set_value("inseam_length").run(timeout=60)
    app.number_input(key="review_points_count_inseam_length").set_value(3).run(timeout=60)
    points = [(227.0, 137.0), (206.0, 229.0), (208.0, 310.0)]
    app.session_state["garment_inseam_length_points"] = points
    app.run(timeout=60)
    assert next(widget for widget in app.button if widget.label == "Save manual measurement").disabled
    app.checkbox(key="review_confirmed_inseam_length").check().run(timeout=60)
    labels.clear()
    next(widget for widget in app.button if widget.label == "Save manual measurement").click().run(timeout=60)
    assert not app.exception
    length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    assert trouser_rows().loc["Inseam length", "Centimetres"] == f"{length / 10:.2f} cm"
    assert f"Inseam length {length / 10:.2f} cm ({length:.1f} px)" in labels


def test_streamlit_category_selection_has_no_manual_review(chart_db, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    import database.engine as database_engine
    import ui.garment as garment_ui

    class IncorrectCategory:
        version = "streamlit-classifier-fixture"

        def predict_category(self, image, mask):
            return CategoryPrediction("TROUSER", "trousers", 0.94, "model_probability", self.version)

    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", chart_db)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(chart_db))
    monkeypatch.setattr(garment_service, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(reporting, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(garment_ui, "configured_models", lambda: ModelBundle(classifier=IncorrectCategory(), status="PARTIAL"))
    payload = chart_payload()
    for entry in payload["entries"]:
        entry["dimensions"].append(
            {"dimension": "sleeve_length_left", "target_cm": 8, "lower_tolerance_cm": 1,
             "upper_tolerance_cm": 1, "unit": "cm", "required": False, "basis": "direct"})
    with get_db_session(chart_db) as session:
        approve_chart(session, payload, approver="Tester", credential="test-only", manufacturer_review="Fixture approval QA-01")
    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["captured_bgr"] = scene("SHIRT")
    app.session_state["source_name"] = "shirt.png"
    app.session_state["camera_id"] = "synthetic-shirt"
    app.session_state["capture_timestamp"] = 1.0
    app.session_state["capture_source_type"] = "image_upload"
    app.run(timeout=60)
    assert not app.exception
    next(widget for widget in app.button if widget.label == "Start Inspection Session").click().run(timeout=60)
    assert app.session_state["garment_session_id"]
    app.button(key="garment_analyze").click().run(timeout=60)
    assert not app.exception
    category = next(widget for widget in app.selectbox if widget.label == "Garment type")
    assert category.value == "SHIRT"
    category.set_value("SHIRT").run(timeout=60)
    assert not app.exception
    assert not any("landmark" in widget.label.lower() or "points of measurement" in widget.label.lower()
                   for widget in app.selectbox)


def test_streamlit_automatic_simulation_save_and_reopen(chart_db, tmp_path, monkeypatch):
    """Exercise automatic POM output, save, SQLite persistence, and history."""
    from streamlit.testing.v1 import AppTest
    import database.engine as database_engine
    import ui.garment as garment_ui
    from core.inspection_sessions import start_session

    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", chart_db)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(chart_db))
    monkeypatch.setattr(garment_service, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(reporting, "PROJECT_ROOT", tmp_path)

    image = scene("SHIRT")
    result_outline = outline("SHIRT", image)
    from core.garment_vision import propose_landmarks, measure_path
    protocol = {"body_length": {}, "chest_width": {"offset_cm": 2.5}}
    proposals, _ = propose_landmarks(result_outline, "SHIRT", "Front", protocol, 10)
    targets = {name: measure_path(item.points, 10)
               for name, item in proposals.items()}
    monkeypatch.setattr(garment_ui, "configured_models", lambda: ModelBundle(status="DISABLED"))

    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="M", common_tolerance=0.2,
            dimensions=[{"dimension": "body_length", "target_cm": targets["body_length"]},
                        {"dimension": "chest_width", "target_cm": targets["chest_width"], "offset_cm": 2.5}])
        inspection_session = start_session(session, chart, name="Upgrade 7 simulated acceptance")
        chart_id, inspection_session_id = chart.id, inspection_session.id

    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["captured_bgr"] = image
    app.session_state["source_name"] = "upgrade7-shirt.png"
    app.session_state["camera_id"] = "synthetic-upload-1"
    app.session_state["capture_timestamp"] = 1.0
    app.session_state["capture_source_type"] = "synthetic"
    app.session_state["garment_session_id"] = inspection_session_id
    app.session_state["garment_active_chart_id"] = chart_id
    app = app.run(timeout=60)
    next(widget for widget in app.radio if widget.label == "Measurement mode").set_value("SIMULATION").run(timeout=60)
    next(widget for widget in app.number_input if widget.label == "Simulated pixels per centimetre").set_value(10.0).run(timeout=60)
    app.button(key="garment_analyze").click().run(timeout=60)
    assert not app.exception
    table = next(frame.value for frame in app.dataframe if {"Measurement", "Target cm", "Actual cm"} <= set(frame.value.columns))
    rows = table.set_index("Measurement")
    assert "10 simulated px/cm" in " ".join(item.value for item in app.caption)
    assert rows.loc["Chest Width", "Actual cm"] == f"SIMULATED {targets['chest_width']:.2f} cm", rows.to_dict()
    assert rows.loc["Chest Width", "Status"] == "PASS"
    assert "Review points" not in repr(app.subheader)
    next(widget for widget in app.button if widget.label == "Save Inspection").click().run(timeout=60)
    assert not app.exception
    with get_db_session(chart_db) as session:
        records, _ = InspectionRepository(session).list()
        saved = records[0]
        record_id = saved.id
        assert saved.overall_status == "PASS"
        assert saved.garment_evidence.snapshot["measurement_mode"] == "SIMULATION"
        assert saved.garment_evidence.snapshot["display_status"] == "SIMULATED PASS"
        measures = saved.garment_evidence.snapshot["measurements"]
        assert measures["body_length"]["actual_cm"] == pytest.approx(targets["body_length"])
        assert measures["chest_width"]["actual_cm"] == pytest.approx(targets["chest_width"])
        csv_text = reporting.export_inspections_to_csv([saved])
        assert "SIMULATED PASS" in csv_text


@pytest.mark.parametrize(("mode", "result"), [("REAL MEASUREMENT", "INCOMPLETE"), ("SIMULATION", "SIMULATED PASS")])
def test_primary_page_uses_uploaded_image_and_keeps_pixel_evidence_without_real_scale(
        chart_db, monkeypatch, mode, result):
    from io import BytesIO
    from streamlit.testing.v1 import AppTest
    import database.engine as database_engine
    import ui.garment as garment_ui
    from core.inspection_sessions import start_session

    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", chart_db)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(chart_db))
    monkeypatch.setattr(garment_ui, "configured_models", lambda: ModelBundle(status="DISABLED"))
    image = scene("SHIRT")
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    upload = BytesIO(encoded.tobytes())
    upload.name = "shirt-upload-fixture.png"
    pending = True
    original_uploader = garment_ui.st.file_uploader

    def uploaded_image(*args, key=None, on_change=None, **kwargs):
        nonlocal pending
        if key == "automatic_garment_upload":
            if pending:
                pending = False
                on_change()
            return upload
        return original_uploader(*args, key=key, on_change=on_change, **kwargs)

    monkeypatch.setattr(garment_ui.st, "file_uploader", uploaded_image)
    outlined = outline("SHIRT", image)
    from core.garment_vision import propose_landmarks, measure_path
    protocol = {"body_length": {}, "chest_width": {"offset_cm": 2.5}}
    paths, _ = propose_landmarks(outlined, "SHIRT", "Front", protocol, 10)
    targets = {name: measure_path(path.points, 10) for name, path in paths.items()}
    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="M", common_tolerance=0.1,
            dimensions=[{"dimension": "body_length", "target_cm": targets["body_length"]},
                        {"dimension": "chest_width", "target_cm": targets["chest_width"], "offset_cm": 2.5}])
        active = start_session(session, chart, name="Primary uploader acceptance")
        session_id = active.id

    app = AppTest.from_file("app.py")
    app.session_state["garment_session_id"] = session_id
    app.session_state["garment_measurement_mode_value"] = mode
    app.run(timeout=60)
    assert not app.exception
    app.radio(key="garment_measurement_mode").set_value(mode).run(timeout=60)
    if mode == "SIMULATION":
        next(widget for widget in app.number_input
             if widget.label == "Simulated pixels per centimetre").set_value(10.0).run(timeout=60)
    app.button(key="garment_analyze").click().run(timeout=60)
    assert not app.exception
    table = next(frame.value for frame in app.dataframe
                 if {"Measurement", "Estimated pixels", "Actual cm", "Target cm", "Status"} <= set(frame.value.columns))
    rows = table.set_index("Measurement")
    assert rows.loc["Body Length", "Estimated pixels"].endswith(" px · eligible geometry")
    if mode == "REAL MEASUREMENT":
        assert rows.loc["Body Length", "Actual cm"] == "Unavailable"
        assert rows.loc["Body Length", "Status"] == "INCOMPLETE"
        assert rows.loc["Chest Width", "Estimated pixels"] == "Detection unavailable"
        assert "approved centimetre offset" in rows.loc["Chest Width", "Reason"]
        assert any("Physical calibration required" in item.value for item in app.warning)
    else:
        assert rows.loc["Chest Width", "Estimated pixels"].endswith(" px · eligible geometry")
        assert rows.loc["Body Length", "Actual cm"] == f"SIMULATED {targets['body_length']:.2f} cm"
        assert rows.loc["Chest Width", "Actual cm"] == f"SIMULATED {targets['chest_width']:.2f} cm"
        assert any(result in str(item.value) for item in app.markdown)


@pytest.mark.parametrize(("body_px", "reference_cm", "expected"), [
    (1400, 10.0, "PASS"),
    (1500, 10.0, "FAIL"),
    (1400, 0.0, "INCOMPLETE"),
])
def test_streamlit_real_measurement_calibration_and_landmark_review(
        chart_db, tmp_path, monkeypatch, body_px, reference_cm, expected):
    from streamlit.testing.v1 import AppTest
    import database.engine as database_engine
    import ui.garment as garment_ui
    from core.calibration import calibrate_two_point
    from core.calibration_provenance import frame_identity
    from core.inspection_sessions import start_session

    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", chart_db)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(chart_db))
    monkeypatch.setattr(garment_service, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(reporting, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(garment_ui, "configured_models", lambda: ModelBundle(status="DISABLED"))

    image = scene("SHIRT")
    height, width = image.shape[:2]

    source_name, camera_id, captured_at = "real-shirt-a.png", "synthetic-camera-a", 1.0
    profile = calibrate_two_point((10, 10), (210, 10), reference_cm,
                                  camera_id=camera_id, image_size=(width, height))
    identity = frame_identity(source_name, camera_id, captured_at, width, height)
    physical_scale = 20.0 if reference_cm > 0 else None
    detected = outline("SHIRT", image)
    from core.garment_vision import propose_landmarks, measure_path
    paths, _ = propose_landmarks(detected, "SHIRT", "Front",
                                 {"body_length": {}, "chest_width": {"offset_cm": 2.5}}, physical_scale)
    targets = {name: measure_path(item.points, physical_scale)
               for name, item in paths.items()} if physical_scale else {"body_length": 70.0, "chest_width": 52.0}
    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="M", common_tolerance=1.0,
            dimensions=[{"dimension": "body_length", "target_cm": targets["body_length"]},
                        {"dimension": "chest_width", "target_cm": targets["chest_width"], "offset_cm": 2.5}])
        inspection_session = start_session(session, chart, name="Upgrade 7 real measurement test")
        chart_id, inspection_session_id = chart.id, inspection_session.id

    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["captured_bgr"] = image
    app.session_state["source_name"] = source_name
    app.session_state["camera_id"] = camera_id
    app.session_state["capture_timestamp"] = captured_at
    app.session_state["capture_source_type"] = "image_upload"
    app.session_state["calibration"] = profile
    app.session_state["manual_calibration_frame"] = identity
    app.session_state["calibration_method"] = "Manual scale from known length"
    app.session_state["garment_session_id"] = inspection_session_id
    app.session_state["garment_active_chart_id"] = chart_id
    app = app.run(timeout=60)
    app.button(key="garment_analyze").click().run(timeout=60)
    assert not app.exception
    if reference_cm > 0:
        next(widget for widget in app.checkbox if "independently measured the reference" in widget.label).check().run(timeout=60)
        assert not app.exception
    table = next(frame.value for frame in app.dataframe if {"Measurement", "Target cm", "Actual cm"} <= set(frame.value.columns))
    rows = table.set_index("Measurement")
    if reference_cm > 0:
        assert rows.loc["Body Length", "Actual cm"] == f"{targets['body_length']:.2f} cm"
        assert rows.loc["Body Length", "Status"] == "PASS"
        assert rows.loc["Chest Width", "Actual cm"] == f"{targets['chest_width']:.2f} cm", rows.to_dict()
        assert rows.loc["Chest Width", "Status"] == "PASS"
        assert "manual-two-point" in " ".join(item.value for item in app.caption)
        assert "20 px/cm" in " ".join(item.value for item in app.caption)
    else:
        assert profile.valid is False
        assert any("Physical calibration required" in item.value for item in app.warning)
        assert rows.loc["Body Length", "Actual cm"] == "Unavailable"
        assert rows.loc["Body Length", "Estimated pixels"].endswith(" px · eligible geometry")
        assert rows.loc["Chest Width", "Actual cm"] == "Unavailable"
        assert any("INCOMPLETE" in str(item.value) for item in app.markdown)


def test_streamlit_sequential_captures_keep_standard_and_mode_clear_review_state(chart_db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    import database.engine as database_engine
    import ui.garment as garment_ui
    from core.garment_vision import Outline
    from core.inspection_sessions import start_session

    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", chart_db)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(chart_db))
    image = np.zeros((180, 160, 3), dtype=np.uint8)
    result_outline = Outline(image.copy(), np.full((180, 160), 255, dtype=np.uint8),
                             category="SHIRT", version="sequential-streamlit-fixture")
    monkeypatch.setattr(garment_ui, "configured_models", lambda: ModelBundle(status="DISABLED"))
    monkeypatch.setattr(garment_ui, "detect_outline", lambda *args, **kwargs: result_outline)
    monkeypatch.setattr(garment_ui, "propose_landmarks", lambda *args, **kwargs: ({}, []))
    with get_db_session(chart_db) as session:
        chart = create_operator_standard(session, category="SHIRT", size="M", common_tolerance=1,
            dimensions=[{"dimension": "body_length", "target_cm": 70},
                        {"dimension": "chest_width", "target_cm": 52, "offset_cm": 2.5}])
        active = start_session(session, chart, name="Sequential Streamlit acceptance")
        chart_id, session_id = chart.id, active.id

    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.session_state["garment_session_id"] = session_id
    app.session_state["garment_active_chart_id"] = chart_id
    app.session_state["garment_measurement_mode_value"] = "SIMULATION"
    app.session_state["captured_bgr"] = image.copy()
    app.session_state["source_name"] = "garment-a.png"
    app.session_state["camera_id"] = "upload-a"
    app.session_state["capture_timestamp"] = 1.0
    app.session_state["capture_source_type"] = "image_upload"
    app.run(timeout=60)
    assert app.radio(key="garment_measurement_mode").value == "SIMULATION"
    app.session_state["garment_review"] = {"reviews": {"body_length": Review("MANUAL", ((5, 5), (5, 80)))}}
    app.session_state["garment_mark_points_body_length_points"] = [(5.0, 5.0), (5.0, 80.0)]

    for index, name in enumerate(("garment-b.png", "garment-c.png"), start=2):
        app.session_state["garment_reset_pending"] = True
        app.session_state["capture_generation"] = index
        app.run(timeout=60)
        assert not app.exception
        assert "captured_bgr" not in app.session_state
        assert "garment_review" not in app.session_state
        assert "garment_auto_result" not in app.session_state
        assert app.session_state["garment_session_id"] == session_id
        assert app.session_state["garment_active_chart_id"] == chart_id
        assert app.session_state["garment_measurement_mode_value"] == "SIMULATION"

        app.session_state["captured_bgr"] = image.copy()
        app.session_state["source_name"] = name
        app.session_state["camera_id"] = f"upload-{index}"
        app.session_state["capture_timestamp"] = float(index)
        app.session_state["capture_source_type"] = "image_upload"
        app.run(timeout=60)
        assert not app.exception
        assert app.radio(key="garment_measurement_mode").value == "SIMULATION"
        assert any("ACTIVE STANDARD" in item.value and "Size M" in item.value for item in app.markdown)
        assert "garment_review" not in app.session_state
        assert "garment_auto_result" not in app.session_state

        next(widget for widget in app.number_input if widget.label == "Simulated pixels per centimetre").set_value(20.0).run(timeout=60)
        app.button(key="garment_analyze").click().run(timeout=60)
        assert not app.exception
        assert "garment_review" not in app.session_state
        assert app.session_state["garment_auto_result"]["reviews"] == {}


def test_additive_garment_tables_preserve_legacy_inspections(tmp_path):
    engine = build_engine(get_database_url(tmp_path / "legacy.sqlite3"))
    Base.metadata.create_all(engine, tables=[table for table in Base.metadata.sorted_tables
                                            if not table.name.startswith("garment_")])
    with get_db_session(engine) as session:
        product = ProductRepository(session).create("OLD", "Legacy shape", "custom")
        variant = ProductVariantRepository(session).create(product.id, "A", SKU="OLD-A")
        repo = SpecificationRepository(session)
        spec = repo.create(variant.id, "Existing approved shape")
        repo.add_dimension(spec.id, "overall_length", 21.23)
        repo.approve(spec.id, "Legacy QA")
        old = InspectionRepository(session).create(variant.id, spec.id, "PASS", "Legacy operator", [
            {"dimension_name": "overall_length", "expected_cm": 21.23, "actual_cm": 21.23456789,
             "status": "PASS", "signed_deviation_cm": 0.00456789}])
        old_id = old.id
    init_db(engine)
    init_db(engine)
    with get_db_session(engine) as session:
        saved = InspectionRepository(session).get(old_id)
        assert saved.overall_status == "PASS"
        assert saved.garment_evidence is None
        assert saved.measurements[0].actual_cm == 21.23456789
        assert saved.measurements[0].expected_cm == 21.23
    engine.dispose()


def test_validation_metrics_count_unavailable_trials(tmp_path):
    from scripts.validate_garment_accuracy import analyze_landmarks, analyze_measurements

    dimensions = tmp_path / "dimensions.csv"
    dimensions.write_text(
        "garment_id,station_id,category,protocol,dimension,capture_id,method,reference_cm,predicted_cm\n"
        "g1,s1,SHIRT,v1,chest_width,a,AUTO,20,19\n"
        "g1,s1,SHIRT,v1,chest_width,b,AUTO,20,23\n"
        "g1,s1,SHIRT,v1,chest_width,c,AUTO,20,\n", encoding="utf-8")
    scored = analyze_measurements(dimensions)
    assert scored["dimension_accuracy"][0]["mae_cm"] == 2
    assert scored["dimension_accuracy"][0]["mean_relative_error_pct"] == 10
    assert scored["dimension_accuracy"][0]["unavailable"] == 1
    assert scored["repeatability"][0]["range_cm"] == 4
    points = tmp_path / "landmarks.csv"
    points.write_text(
        "category,station_id,protocol,landmark,method,reference_x,reference_y,predicted_x,predicted_y\n"
        "SHIRT,s1,v1,hem,AUTO,0,0,3,4\n"
        "SHIRT,s1,v1,hem,AUTO,0,0,,\n", encoding="utf-8")
    assert analyze_landmarks(points, 5)[0]["within_threshold_pct"] == 50




def test_instance_masks_precede_contour_rules_and_multiple_garments_stop():
    mask = (scene("SHIRT")[:, :, 0] < 100).astype(np.uint8) * 255
    image = scene("SHIRT")
    cv2.rectangle(image, (15, 35), (70, 100), (35, 35, 35), -1)

    class Instances:
        version = "instance-fixture"

        def __init__(self, candidates):
            self.candidates = candidates

        def predict_instances(self, _):
            return self.candidates

    def run(candidates, candidate_image=image):
        return detect_outline(candidate_image, crisp_params(), None, source="fixture", camera_id=None,
                              instances=Instances(candidates))

    assert outline("SHIRT", image).mask is None
    model = run([InstanceCandidate(mask, 0.97)])
    assert model.version == "instance-fixture"
    assert model.instance_score == 0.97
    assert np.array_equal(model.mask, mask)
    multiple = run([InstanceCandidate(mask, 0.97), InstanceCandidate(mask.copy(), 0.92)])
    assert multiple.mask is None and "Multiple" in multiple.reason
    assert run([]).mask is None
    clipped = np.roll(mask, -75, axis=0)
    assert run([InstanceCandidate(clipped, 0.98)]).mask is None


@pytest.mark.parametrize(("scores", "expected"), [
    ([0.91, 0.05, 0.04], "SHIRT"),
    ([0.04, 0.92, 0.04], "TROUSER"),
    ([0.47, 0.46, 0.07], None),
    ([0.02, 0.02, 0.96], None),
])
def test_classifier_preserves_native_label_and_abstains(scores, expected):
    class Graph:
        version = "classifier-fixture"
        threshold = 0.8

        def run(self, cropped, outputs):
            assert min(cropped.shape[:2]) > 1 and outputs == ["class"]
            return [np.array([scores])]

    result = outline("SHIRT")
    model = OnnxClassifier(Graph(), {"output": "class", "scores": "probabilities", "minimum_margin": 0.2,
                                    "labels": ["short sleeve top", "trousers", "shorts"]})
    prediction = model.predict_category(result.image, result.mask)
    assert prediction.category == expected
    assert prediction.subtype in model.labels
    assert prediction.crop_xywh[2] < result.image.shape[1]
    assert bool(prediction.reason) is (expected is None)


def test_incorrect_classifier_can_be_reviewed_and_logged(chart_db):
    class IncorrectCategory:
        version = "wrong-class-fixture"

        def predict_category(self, image, mask):
            return CategoryPrediction("TROUSER", "trousers", 0.95, "model_probability", self.version)

    result = outline("SHIRT", classifier=IncorrectCategory())
    assert result.category == "TROUSER"
    assert result.prediction.subtype == "trousers"
    scale = GarmentScale(None, "NO SCALE", "Fixture")
    with get_db_session(chart_db) as session:
        chart = approve_chart(session, chart_payload(), approver="Fixture", credential="test-only",
                              manufacturer_review="QA-01")
        entries = eligible_entries(chart)
        with pytest.raises(ValueError, match="record a reason"):
            evaluate_garment(chart, entries[0], result, "Front", scale, {}, {}, flat_confirmed=True, entries=entries)
        decision, _, _ = evaluate_garment(chart, entries[0], result, "Front", scale, {}, {}, flat_confirmed=True,
                                         entries=entries, model_review=ModelReviewEvidence("SHIRT", "Visible sleeves"))
        assert decision.overall_status == "INCOMPLETE"


def test_named_model_anchors_use_chart_offsets_and_missing_points_abstain():
    result = outline("SHIRT")

    class Landmarks:
        version = "landmark-fixture"

        def predict_points(self, image, mask, category, subtype):
            assert category == "SHIRT"
            return {"left_lower_armhole": NamedLandmark((165, 125), 0.93),
                    "right_lower_armhole": NamedLandmark((285, 127), 0.96),
                    "left_shoulder_join": NamedLandmark((167, 81), 0.91)}, (100, 70, 250, 210)

    protocol = {"chest_width": {"offset_cm": 2.5}, "shoulder_width": {}, "sleeve_length_left": {}}
    proposals, anchors, crop, warning = assemble_model_proposals(result, "SHIRT", protocol, 10, Landmarks())
    assert set(proposals) == {"chest_width"}
    assert proposals["chest_width"].reference == (285, 127)
    assert all(p[1] == 152 for p in proposals["chest_width"].points)
    assert len(anchors) == 3 and crop == (100, 70, 250, 210) and not warning
    assert not assemble_model_proposals(result, "SHIRT", protocol, None, Landmarks())[0]


def test_sleeve_model_rejects_neck_as_shoulder_and_keeps_cuff_confidence():
    result = outline("SHIRT")
    protocol = {"sleeve_length_left": {}, "sleeve_opening_width_left": {}, "sleeve_seam_length_left": {}}

    class Landmarks:
        version = "sleeve-fixture"

        def predict_points(self, *_):
            return {"left_shoulder_join": NamedLandmark((223, 88), 0.98),
                    "left_outer_cuff": NamedLandmark((111, 99), 0.96),
                    "left_inner_cuff": NamedLandmark((121, 124), 0.92)}, None

    proposals, _, _, warning = assemble_model_proposals(result, "SHIRT", protocol, 10, Landmarks())
    assert not warning
    assert set(proposals) == {"sleeve_opening_width_left"}
    assert proposals["sleeve_opening_width_left"].confidence == (0.96, 0.92)


def test_approved_sleeves_require_evidence_and_persist_cuff_coordinates(chart_db, tmp_path, monkeypatch):
    from tests.synthetic_images import shirt_with_visible_joins

    monkeypatch.setattr(garment_service, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(reporting, "PROJECT_ROOT", tmp_path)
    original = shirt_with_visible_joins()
    result = outline("SHIRT", original)
    length, opening, seam = "sleeve_length_left", "sleeve_opening_width_left", "sleeve_seam_length_left"
    data = chart_payload()
    for entry in data["entries"]:
        entry["dimensions"] = [
            {"dimension": name, "target_cm": target, "lower_tolerance_cm": 1, "upper_tolerance_cm": 1,
             "required": name != seam, "unit": "cm", "basis": "direct"}
            for name, target in ((length, 8.2), (opening, 4.1), (seam, 8.3))]
    profile = calibrate_two_point((20, 30), (120, 30), 10, image_size=(450, 400), camera_id="sample")
    with get_db_session(chart_db) as session:
        chart = approve_chart(session, data, approver="QA", credential="test-only", manufacturer_review="QA-01")
        entries = eligible_entries(chart)
        from core.inspection_sessions import start_session
        inspection_session = start_session(session, chart, name="Sleeve review")
        scale = check_scale(session, profile, frame_size=(450, 400), camera_id="sample", source_type="image_upload",
                            same_frame=True, reference_confirmed=True)
        proposals, _ = propose_landmarks(result, "SHIRT", "Front", chart.protocol, scale.pixels_per_cm)
        proposed = proposals[opening].points
        manual_cuff = (proposed[0], (110.0, 167.0))
        seam_points = ((150.0, 82.0), (120.0, 110.0), proposed[0])
        reviews = {length: Review("AUTO"), seam: Review("MANUAL", seam_points)}
        decision, match, evidence = evaluate_garment(chart, entries[0], result, "Front", scale, proposals, reviews,
                                                        flat_confirmed=True, entries=entries)
        assert decision.overall_status == "INCOMPLETE" and match.status == "INSUFFICIENT DATA"
        assert evidence[length]["status"] == "WITHHELD"
        assert evidence[opening]["actual_cm"] is None
        assert evidence[seam]["status"] == "WITHHELD"

        reviews.update({length: Review("MANUAL", proposals[length].points),
                        opening: Review("MANUAL", manual_cuff),
                        seam: Review("MANUAL", seam_points, seam_confirmed=True)})
        record = save_garment(
            session, chart=chart, declared=entries[0], original=original, outline=result,
            view="Front", scale=scale, proposals=proposals, reviews=reviews, flat_confirmed=True,
            operator="QA", batch="REGRESSION", source="synthetic.png", camera_id="sample",
            source_type="image_upload", captured_at=None, request_id=uuid4(),
            inspection_session_id=inspection_session.id)
        record_id = record.id
    init_db(chart_db)
    with get_db_session(chart_db) as session:
        restored = InspectionRepository(session).get(record_id)
        evidence = restored.garment_evidence.snapshot["measurements"]
        assert restored.overall_status == "PASS"
        assert evidence[opening]["accepted_evidence"] == "MANUAL_POINTS"
        assert evidence[opening]["proposed_landmarks"][-1]["x"] == proposed[-1][0]
        assert evidence[opening]["landmarks"][-1]["x"] == 110
        assert evidence[opening]["actual_px"] == pytest.approx(measure_path(manual_cuff, 1))
        assert evidence[seam]["accepted_evidence"] == "MANUAL_VISIBLE_SEAM"
        assert evidence[seam]["actual_cm"] == pytest.approx(measure_path(seam_points, 10))
        rendered = []
        original_paragraph = reporting.Paragraph

        def capture_paragraph(value, *args, **kwargs):
            rendered.append(str(value))
            return original_paragraph(value, *args, **kwargs)

        monkeypatch.setattr(reporting, "Paragraph", capture_paragraph)
        path = reporting.generate_inspection_pdf(restored, tmp_path / "sleeves.pdf")
        assert path.read_bytes().startswith(b"%PDF")
        assert any(opening in line for line in rendered)
        assert any(f"{evidence[opening]['actual_cm']:.2f} cm" in line for line in rendered)


def test_trouser_seam_guides_cannot_be_accepted_as_measurements(chart_db):
    with get_db_session(chart_db) as session:
        product = ProductRepository(session).create("PANT", "Trousers", "trouser")
        ProductVariantRepository(session).create(product.id, "30", SKU="PANT-30")
        payload = chart_payload()
        payload.update(category="TROUSER", code="PANT", entries=[{"sku": "PANT-30", "size": "30", "dimensions": [
            {"dimension": name, "target_cm": 26, "lower_tolerance_cm": 1, "upper_tolerance_cm": 1,
             "required": True, "unit": "cm", "basis": "direct"} for name in ("inseam_length", "outseam_length")
        ]}])
        chart = approve_chart(session, payload, approver="Fixture", credential="test-only", manufacturer_review="QA-01")
        entries = eligible_entries(chart)
        result = outline("TROUSER")
        profile = calibrate_two_point((20, 30), (120, 30), 10, image_size=(450, 360), camera_id="sample")
        scale = check_scale(session, profile, frame_size=(450, 360), camera_id="sample", source_type="image_upload",
                            same_frame=True, reference_confirmed=True)
        proposals, _ = propose_landmarks(result, "TROUSER", "Front", chart.protocol, scale.pixels_per_cm)
        reviews = {"inseam_length": Review("AUTO"), "outseam_length": Review("MANUAL", proposals["outseam_length"].points)}
        decision, suggestion, data = evaluate_garment(chart, entries[0], result, "Front", scale, proposals, reviews,
                                                        flat_confirmed=True, entries=entries)
        assert all(d.actual_cm is None for d in decision.dimensions)
        assert suggestion.status == "INSUFFICIENT DATA"
        assert data["inseam_length"]["status"] == "WITHHELD"
        reviews["outseam_length"] = Review("MANUAL", proposals["outseam_length"].points, seam_confirmed=True)
        decision, _, data = evaluate_garment(chart, entries[0], result, "Front", scale, proposals, reviews,
                                             flat_confirmed=True, entries=entries)
        assert decision.dimensions[1].actual_cm == measure_path(proposals["outseam_length"].points, 10)
        assert data["outseam_length"]["accepted_evidence"] == "MANUAL_VISIBLE_SEAM"


def test_example_templates_are_equivalent_and_require_manufacturer_review(chart_db):
    from pathlib import Path

    templates = Path(__file__).resolve().parents[1] / "examples" / "size_charts"
    with get_db_session(chart_db) as session:
        for category in ("shirt", "trouser"):
            stem = templates / f"{category}-NON-PRODUCTION-EXAMPLE"
            example = load_chart(stem.with_suffix(".csv").read_bytes(), "csv")
            assert example == load_chart(stem.with_suffix(".json").read_bytes(), "json")
            assert example["usage"] == EXAMPLE_LABEL
            with pytest.raises(ValueError, match=EXAMPLE_LABEL):
                approve_chart(session, example, approver="Fixture", credential="test-only", manufacturer_review="QA-01")
        with pytest.raises(ValueError, match="manufacturer_review"):
            approve_chart(session, chart_payload(), approver="Fixture", credential="test-only")
        chart = approve_chart(session, chart_payload(), approver="Fixture", credential="test-only",
                              manufacturer_review="QA-01")
        assert chart.metadata_snapshot["manufacturer_review"] == "QA-01"


def test_missing_and_changed_local_model_assets(tmp_path, monkeypatch):
    import json

    manifest = tmp_path / "manifest.json"
    monkeypatch.setenv("GARMENT_MODEL_MANIFEST", str(manifest))
    assert configured_models().status == "MISSING"
    manifest.write_text(json.dumps({"schema_version": 1, "instances": {"path": "model.onnx", "sha256": "0" * 64}}),
                        encoding="utf-8")
    assert "model file missing" in configured_models().details[0]
    (tmp_path / "model.onnx").write_bytes(b"invalid bytes")
    assert "incompatible" in configured_models().details[0]


@pytest.mark.parametrize("category,angle", [("SHIRT", 18), ("SHIRT", -12), ("TROUSER", 9), ("TROUSER", -14)])
def test_instance_provider_preserves_varied_flat_lay_silhouettes(category, angle):
    image = scene(category)
    matrix = cv2.getRotationMatrix2D((225, 180), angle, 0.88)
    image = cv2.warpAffine(image, matrix, (450, 360), borderValue=(240, 240, 240))
    known_mask = (image[:, :, 0] < 100).astype(np.uint8) * 255

    class Fixtures:
        version = "silhouette-fixture"

        def predict_instances(self, _):
            return [InstanceCandidate(known_mask, 0.96)]

        def predict_category(self, _, mask):
            assert np.array_equal(mask, known_mask)
            return CategoryPrediction(category, category.lower(), 0.98, "model_probability", self.version)

    fixture = Fixtures()
    detected = outline(category, image, instances=fixture, classifier=fixture)
    assert detected.category == category
    assert np.array_equal(detected.mask, known_mask)


def test_real_onnx_runtime_executes_local_synthetic_graphs(tmp_path):
    """Runtime smoke only. Constant tensor fixture graphs are not trained models."""
    import hashlib
    import json

    pytest.importorskip("onnxruntime")
    onnx = pytest.importorskip("onnx")
    image = scene("SHIRT")
    mask = (image[:, :, 0] < 100).astype(np.float32)[None, None]
    settings = {"schema_version": 1}
    fixtures = {
        "instances": ({"masks": mask, "scores": np.array([[0.97]], np.float32)},
                      {"masks_output": "masks", "scores_output": "scores", "mask_threshold": 0.5}),
        "classifier": ({"labels": np.array([[0.95, 0.03, 0.02]], np.float32)},
                       {"output": "labels", "scores": "probabilities", "minimum_margin": 0.2,
                        "labels": ["short sleeve top", "trousers", "shorts"]}),
        "landmarks": ({"points": np.array([[[0.3, 0.2, 0.95], [0.7, 0.2, 0.94]]], np.float32)},
                      {"output": "points", "labels_by_subtype": {
                          "short sleeve top": ["left_shoulder_join", "right_shoulder_join"]}}),
    }
    helper = onnx.helper
    for role, (outputs, extra) in fixtures.items():
        nodes = [helper.make_node("Constant", [], [name], value=onnx.numpy_helper.from_array(value))
                 for name, value in outputs.items()]
        graph = helper.make_graph(nodes, role,
                                  [helper.make_tensor_value_info("input", onnx.TensorProto.FLOAT, [1, 3, 16, 16])],
                                  [helper.make_tensor_value_info(name, onnx.TensorProto.FLOAT, value.shape)
                                   for name, value in outputs.items()])
        model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
        path = tmp_path / f"{role}.onnx"
        onnx.save(model, path)
        settings[role] = {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                          "version": "synthetic-smoke-v1", "license_reference": "self-generated test fixture",
                          "input_size": [16, 16], "score_threshold": 0.8, **extra}
    manifest = tmp_path / "models.json"
    manifest.write_text(json.dumps(settings), encoding="utf-8")
    bundle = load_model_bundle(str(manifest))
    assert bundle.status == "READY", bundle.details
    result = outline("SHIRT", instances=bundle.instances, classifier=bundle.classifier)
    assert result.prediction.subtype == "short sleeve top" and result.category == "SHIRT"
    proposals, points, crop, error = assemble_model_proposals(result, "SHIRT", {"shoulder_width": {}},
                                                              None, bundle.landmarks)
    assert set(proposals) == {"shoulder_width"} and len(points) == 2 and crop and not error


def test_sequential_session_keeps_and_explicitly_switches_version(chart_db):
    from core.inspection_sessions import change_standard, finish_session, resume_session, start_session

    with get_db_session(chart_db) as session:
        chart = approve_chart(session, chart_payload(), approver="Tester", credential="test-only",
                              manufacturer_review="Fixture approval QA-02")
        record = start_session(session, chart, name="Line A", batch_number="B-42", operator_name="Op")
        session_id, chart_id = record.id, chart.id
    # A fresh ORM session simulates application restart.
    with get_db_session(chart_db) as session:
        restored = resume_session(session, session_id)
        assert restored.active_chart_id == chart_id
        assert restored.name == "Line A" and restored.batch_number == "B-42"
        assert restored.inspections == []  # one garment is a valid session
        revised_payload = chart_payload()
        revised_payload["version"] = "02"
        revised = approve_chart(session, revised_payload, approver="Tester", credential="test-only",
                                manufacturer_review="Fixture approval QA-03")
        change_standard(session, restored, revised)
        assert resume_session(session, session_id).active_chart_id == revised.id
        assert session.get(GarmentChart, chart_id).version == "01"
        with pytest.raises(ValueError, match="at least one"):
            finish_session(session, restored)


def test_streamlit_explicit_change_standard_updates_only_future_inspections(chart_db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    import database.engine as database_engine
    from core.inspection_sessions import start_session

    monkeypatch.setattr(database_engine, "_CURRENT_ENGINE", chart_db)
    monkeypatch.setattr(database_engine, "_SESSION_FACTORY", database_engine.get_session_factory(chart_db))
    with get_db_session(chart_db) as session:
        original = approve_chart(session, chart_payload(), approver="QA", credential="test-only",
                                 manufacturer_review="QA change original")
        revision_payload = chart_payload()
        revision_payload["version"] = "02"
        revised = approve_chart(session, revision_payload, approver="QA", credential="test-only",
                                manufacturer_review="QA change revised")
        record = start_session(session, original, name="Change standard UI")
        ids = record.id, original.id, revised.id

    app = AppTest.from_file("app.py")
    app.session_state["page"] = "Measurement Studio"
    app.run(timeout=60)
    app.selectbox(key="garment_resume_id").set_value(ids[0]).run()
    next(w for w in app.button if w.label == "Resume Session").click().run()
    assert not app.exception
    app.button(key="garment_toggle_change_standard").click().run()
    assert not app.exception
    app.selectbox(key="garment_new_standard").set_value(ids[2]).run()
    next(w for w in app.button if w.label == "Apply Standard").click().run()
    assert not app.exception
    with get_db_session(chart_db) as session:
        restored = session.get(InspectionSession, ids[0])
        assert restored.active_chart_id == ids[2]
        assert session.get(GarmentChart, ids[1]).version == "01"


def test_one_saved_garment_session_can_finish(chart_db):
    from core.inspection_sessions import finish_session, session_summary, start_session

    with get_db_session(chart_db) as session:
        chart = approve_chart(session, chart_payload(), approver="Tester", credential="test-only",
                              manufacturer_review="Fixture approval QA-04")
        declared = eligible_entries(chart)[0]
        record = start_session(session, chart)
        session.add(Inspection(inspection_number="GAR-ONE-ONLY", inspection_session_id=record.id,
                               product_variant_id=declared.specification.product_variant_id,
                               specification_id=declared.specification_id,
                               operator_name="QA", overall_status="INCOMPLETE"))
        session.flush()
        summary = session_summary(session, record)
        assert summary["total"] == 1 and summary["INCOMPLETE"] == 1
        finish_session(session, record)
        assert record.status == "FINISHED"


def test_session_backend_rejects_future_unapproved_and_entryless_standards(chart_db):
    from datetime import date, timedelta
    from core.inspection_sessions import change_standard, start_session

    with get_db_session(chart_db) as session:
        future_payload = chart_payload()
        future_payload["code"] = "FUTURE"
        future_payload["effective_date"] = (date.today() + timedelta(days=1)).isoformat()
        future = approve_chart(session, future_payload, approver="Tester", credential="test-only",
                               manufacturer_review="QA future check")
        with pytest.raises(ValueError, match="not currently eligible"):
            start_session(session, future)

        valid = approve_chart(session, chart_payload(), approver="Tester", credential="test-only",
                              manufacturer_review="QA valid check")
        record = start_session(session, valid)
        future.effective_date = date.today() - timedelta(days=1)
        for entry in valid.entries:
            entry.specification.status = "DRAFT"
        with pytest.raises(ValueError, match="not currently eligible"):
            change_standard(session, record, valid)
        for entry in list(valid.entries):
            session.delete(entry)
        session.flush()
        with pytest.raises(ValueError, match="not currently eligible"):
            change_standard(session, record, valid)


def test_garment_save_requires_active_session_and_matching_pinned_standard(chart_db):
    from core.inspection_sessions import finish_session, start_session

    with get_db_session(chart_db) as session:
        chart = approve_chart(session, chart_payload(), approver="Tester", credential="test-only",
                              manufacturer_review="QA session save")
        alternate_payload = chart_payload()
        alternate_payload["version"] = "02"
        alternate = approve_chart(session, alternate_payload, approver="Tester", credential="test-only",
                                  manufacturer_review="QA session save v2")
        active = start_session(session, chart)
        save_args = {"declared": None, "original": None, "outline": None, "view": "Front",
                     "scale": None, "proposals": {}, "reviews": {}, "flat_confirmed": True,
                     "batch": "", "source": "test", "camera_id": None,
                     "source_type": "image_upload", "captured_at": None, "request_id": uuid4()}
        with pytest.raises(ValueError, match="session's active standard"):
            save_garment(session, operator="QA", chart=alternate, inspection_session_id=active.id, **save_args)
        with pytest.raises(ValueError, match="active inspection session"):
            save_garment(session, operator="QA", chart=chart, **save_args)
        entry = eligible_entries(chart)[0]
        session.add(Inspection(inspection_number="GAR-FINISH-GATE", inspection_session_id=active.id,
                               product_variant_id=entry.specification.product_variant_id,
                               specification_id=entry.specification_id, operator_name="QA",
                               overall_status="INCOMPLETE"))
        session.flush()
        finish_session(session, active)
        with pytest.raises(ValueError, match="active session"):
            save_garment(session, operator="QA", chart=chart, inspection_session_id=active.id, **save_args)


def test_next_garment_clears_manual_and_image_state_but_keeps_verified_station():
    from core.inspection_sessions import reset_garment_transients

    state = {"garment_session_id": 7, "captured_bgr": object(), "working_bgr": object(),
             "calibration": object(), "manual_measurements": {"chest": object()},
             "manual_two_point_length_cm": 25.0, "manual_two_point_length_confirmed": True,
             "two_point_points": [(12.0, 25.0), (212.0, 25.0)], "two_point_generation": 4,
             "garment_mark_points_chest": [(1, 2)], "garment_outline_cache": object(),
             "garment_auto_result": object(),
             "station_id": 4, "station_calibration_profile_id": 9,
             "garment_measurement_mode": "SIMULATION",
             "garment_measurement_mode_value": "SIMULATION"}
    reset_garment_transients(state)
    assert "captured_bgr" not in state and "calibration" not in state
    assert "manual_measurements" not in state and "garment_mark_points_chest" not in state
    assert "garment_auto_result" not in state
    assert state["manual_two_point_length_cm"] == 0.0
    assert state["manual_two_point_length_confirmed"] is False
    assert state["two_point_points"] == [] and state["two_point_generation"] == 5
    assert state["garment_session_id"] == 7
    assert state["station_id"] == 4 and state["station_calibration_profile_id"] == 9
    assert state["garment_measurement_mode"] == "SIMULATION"
    assert state["garment_measurement_mode_value"] == "SIMULATION"

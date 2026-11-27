"""Backend-level tests for operator-defined quick-test size standards."""

import pytest

from core.garment_charts import approve_chart, create_operator_standard, eligible_entries
from core.garment_protocol import PROTOCOL_VERSION
from core.inspection_sessions import change_standard, resume_session, start_session
from database.engine import build_engine, get_db_session, get_database_url, init_db
from database.models import GarmentChart, InspectionSession
from database.repositories import InspectionRepository, ProductRepository, ProductVariantRepository, RepositoryError


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("GARMENT_CHART_ADMIN_TOKEN", "test-credential")
    engine = build_engine(get_database_url(tmp_path / "simple-garment.sqlite3"))
    init_db(engine)
    yield engine
    engine.dispose()


@pytest.mark.parametrize(("category", "sizes", "pom"), [
    ("SHIRT", [("S", 46), ("M", 51), ("L", 56)], "shoulder_width"),
    ("TROUSER", [("30", 38), ("32", 41), ("34", 44)], "flat_waist_width"),
])
def test_operator_standard_has_independent_size_targets(database, category, sizes, pom):
    with get_db_session(database) as db:
        charts = []
        for size, target in sizes:
            other = "body_length" if category == "SHIRT" else "inseam_length"
            chart = create_operator_standard(db, category=category, size=size, common_tolerance=1.0,
                dimensions=[{"dimension": pom, "target_cm": target}, {"dimension": other, "target_cm": target + 20}])
            assert len(eligible_entries(chart)) == 1
            assert chart.entries[0].size == size
            assert chart.entries[0].specification.status == "OPERATOR_DEFINED"
            assert chart.metadata_snapshot["standard_mode"] == "OPERATOR_DEFINED"
            charts.append(chart)
        targets = [chart.entries[0].specification.dimensions[0].target_cm for chart in charts]
        assert targets == [target for _, target in sizes]
        assert len({chart.entries[0].sku for chart in charts}) == len(sizes)


def test_quick_test_requires_explicit_positive_offset_and_resumes(database):
    from core.garment_charts import create_operator_standard

    with get_db_session(database) as db:
        with pytest.raises(ValueError, match="explicit positive"):
            create_operator_standard(db, category="SHIRT", size="M", common_tolerance=1,
                dimensions=[{"dimension": "chest_width", "target_cm": 50, "offset_cm": 0},
                            {"dimension": "body_length", "target_cm": 70}])
        chart = create_operator_standard(db, category="SHIRT", size="M", common_tolerance=1,
            dimensions=[{"dimension": "chest_width", "target_cm": 50, "offset_cm": 2.5},
                        {"dimension": "body_length", "target_cm": 70}])
        session = start_session(db, chart)
        session_id, chart_id = session.id, chart.id
    with get_db_session(database) as db:
        resumed = resume_session(db, session_id)
        assert resumed.status == "ACTIVE" and resumed.active_chart_id == chart_id
        assert "NOT MANUFACTURER APPROVED" in db.get(GarmentChart, chart_id).approved_by


def test_operator_defined_record_saving_requires_explicit_test_path(database):
    with get_db_session(database) as db:
        chart = create_operator_standard(db, category="SHIRT", size="M", common_tolerance=1,
            dimensions=[{"dimension": "body_length", "target_cm": 70},
                        {"dimension": "shoulder_width", "target_cm": 45}])
        entry = chart.entries[0]
        arguments = dict(product_variant_id=entry.specification.product_variant_id,
            specification_id=entry.specification_id, overall_status="PASS", operator_name="QA",
            measurements=[], inspection_number="SIM-TEST-01")
        with pytest.raises(RepositoryError, match="approved specification"):
            InspectionRepository(db).create(**arguments)
        row = InspectionRepository(db).create(**arguments, allow_operator_defined=True)
        assert row.overall_status == "PASS"


def test_production_standard_still_requires_approval_and_can_be_pinned(database):
    payload = {"code": "FORMAL-01", "version": "01", "category": "SHIRT", "brand": "Brand",
        "manufacturer": "Maker", "customer": "Customer", "style": "Style", "fit_system": "System",
        "fit_type": "Regular", "effective_date": "2024-01-01", "protocol_version": PROTOCOL_VERSION,
        "entries": [{"size": "M", "sku": "FORMAL-M", "dimensions": [
            {"dimension": "chest_width", "target_cm": 50, "lower_tolerance_cm": 1, "upper_tolerance_cm": 1,
             "unit": "cm", "required": True, "offset_cm": 2.5, "basis": "direct"},
            {"dimension": "body_length", "target_cm": 70, "lower_tolerance_cm": 1, "upper_tolerance_cm": 1,
             "unit": "cm", "required": True, "basis": "direct"}]}]}
    with get_db_session(database) as db:
        product = ProductRepository(db).create("FORMAL-PRODUCT", "Formal shirt", "shirt")
        ProductVariantRepository(db).create(product.id, "M", "FORMAL-M")
        with pytest.raises(ValueError, match="credential"):
            approve_chart(db, payload, approver="Tester", credential="")
        chart = approve_chart(db, payload, approver="Tester", credential="test-credential",
                              manufacturer_review="QA-APPROVED-01")
        assert chart.entries[0].specification.status == "APPROVED"
        record = start_session(db, chart)
        quick = create_operator_standard(db, category="SHIRT", size="L", common_tolerance=1,
            dimensions=[{"dimension": "shoulder_width", "target_cm": 45},
                        {"dimension": "body_length", "target_cm": 75}])
        change_standard(db, record, quick)
        assert record.active_chart_id == quick.id

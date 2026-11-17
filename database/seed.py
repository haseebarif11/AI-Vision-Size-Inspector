"""Seed initial sample products, standards, and demo camera sources.

All records created by this module are explicitly identified with [SAMPLE DEMO]
markers to prevent confusion with genuine factory production data.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from database.engine import get_db_session, init_db
from database.repositories import (
    CameraRepository,
    CustomerRepository,
    InspectionRepository,
    ProductRepository,
    ProductVariantRepository,
    SpecificationRepository,
)

logger = logging.getLogger(__name__)


def seed_database(session: Session, include_demo_inspections: bool = True) -> dict[str, int]:
    """Populate database with sample catalog items, variants, approved standards, and optional inspection records."""

    prod_repo = ProductRepository(session)
    var_repo = ProductVariantRepository(session)
    cust_repo = CustomerRepository(session)
    spec_repo = SpecificationRepository(session)
    cam_repo = CameraRepository(session)
    insp_repo = InspectionRepository(session)

    stats = {"products": 0, "variants": 0, "specifications": 0, "inspections": 0}

    # 1. Demo Customer
    customer = cust_repo.create(
        name="Acme Sportswear Brand (Sample Demo)",
        description="Demo client profile for customer-specific sportswear specifications.",
    )

    # 2. Sportswear Shirt (exact specification from project PDF)
    product_shirt = prod_repo.get_by_code("SS-001")
    if not product_shirt:
        product_shirt = prod_repo.create(
            item_code="SS-001",
            product_name="Sportswear Shirt (Sample Demo)",
            category="sportswear",
            description="[SAMPLE DEMO DATA] Sportswear polyester athletic shirt from the project concept PDF.",
            active=True,
        )
        stats["products"] += 1

    # Variants: S, M, L, XL
    sizes_data = [
        ("S", "SS-001-S", 49.0, 67.0, 62.0, 43.0),
        ("M", "SS-001-M", 52.0, 70.0, 64.0, 45.0),
        ("L", "SS-001-L", 55.0, 73.0, 66.0, 47.0),
        ("XL", "SS-001-XL", 58.0, 76.0, 68.0, 49.0),
    ]

    for size_label, sku, chest, length, sleeve, shoulder in sizes_data:
        variant = var_repo.get_by_sku(sku)
        if not variant:
            variant = var_repo.create(
                product_id=product_shirt.id,
                size=size_label,
                SKU=sku,
                color="Navy",
                active=True,
            )
            stats["variants"] += 1

        # Check for approved standard
        existing_spec = spec_repo.get_active_approved(variant.id)
        if not existing_spec:
            rev = "03" if size_label == "M" else "01"
            spec = spec_repo.create(
                product_variant_id=variant.id,
                standard_name="Sportswear Standard v2 (Sample Demo)",
                revision=rev,
                customer_id=customer.id,
                notes=f"[SAMPLE DEMO DATA] Standard size specification for {product_shirt.product_name} Size {size_label}.",
                status="DRAFT",
            )
            spec_repo.add_dimension(spec.id, "Chest width", chest, lower_tolerance_cm=1.0, upper_tolerance_cm=1.0, required=True, measurement_method="AUTO")
            spec_repo.add_dimension(spec.id, "Body length", length, lower_tolerance_cm=1.0, upper_tolerance_cm=1.0, required=True, measurement_method="AUTO")
            spec_repo.add_dimension(spec.id, "Sleeve length", sleeve, lower_tolerance_cm=1.0, upper_tolerance_cm=1.0, required=True, measurement_method="AUTO")
            spec_repo.add_dimension(spec.id, "Shoulder width", shoulder, lower_tolerance_cm=0.5, upper_tolerance_cm=0.5, required=True, measurement_method="AUTO")
            spec_repo.add_dimension(spec.id, "Waist", chest - 2.0, lower_tolerance_cm=1.5, upper_tolerance_cm=1.5, required=False, measurement_method="MANUAL")
            spec_repo.add_dimension(spec.id, "Neck", 18.0, lower_tolerance_cm=0.8, upper_tolerance_cm=0.8, required=False, measurement_method="MANUAL")

            # Approve the specification
            spec_repo.approve(spec.id, approved_by="Quality Manager (Sample Demo)", effective_date=datetime.now(timezone.utc))
            stats["specifications"] += 1

    # 3. Packaging Box product (multi-category demonstration)
    product_pkg = prod_repo.get_by_code("PKG-001")
    if not product_pkg:
        product_pkg = prod_repo.create(
            item_code="PKG-001",
            product_name="Corrugated Shipping Box (Sample Demo)",
            category="packaging",
            description="[SAMPLE DEMO DATA] Standard flat corrugated carton box for packaging quality checks.",
            active=True,
        )
        stats["products"] += 1

        variant_pkg = var_repo.create(
            product_id=product_pkg.id,
            size="Standard",
            SKU="PKG-001-STD",
            color="Kraft Brown",
            active=True,
        )
        stats["variants"] += 1

        spec_pkg = spec_repo.create(
            product_variant_id=variant_pkg.id,
            standard_name="Packaging Standard v1 (Sample Demo)",
            revision="01",
            customer_id=customer.id,
            notes="[SAMPLE DEMO DATA] Geometric planar box standard.",
            status="DRAFT",
        )
        spec_repo.add_dimension(spec_pkg.id, "Overall length", 30.0, lower_tolerance_cm=0.5, upper_tolerance_cm=0.5, required=True, measurement_method="GEOMETRY")
        spec_repo.add_dimension(spec_pkg.id, "Overall width", 20.0, lower_tolerance_cm=0.5, upper_tolerance_cm=0.5, required=True, measurement_method="GEOMETRY")
        spec_repo.add_dimension(spec_pkg.id, "Perimeter", 100.0, lower_tolerance_cm=2.0, upper_tolerance_cm=2.0, required=False, measurement_method="GEOMETRY")
        spec_repo.approve(spec_pkg.id, approved_by="Packaging Lead (Sample Demo)")
        stats["specifications"] += 1

    # 4. Cameras
    cam_repo.create(
        name="Overhead Table Station 1 (Sample Demo)",
        source_type="webcam",
        connection_details="Webcam Index 0",
        enabled=True,
    )
    cam_repo.create(
        name="Side Table Station 2 (Sample Demo)",
        source_type="video_file",
        connection_details="data/samples",
        enabled=True,
    )

    # 5. Optional Seed Inspections for Size M Sportswear Shirt
    if include_demo_inspections:
        stats["inspections"] = seed_sample_inspections_if_empty(session)

    session.commit()
    logger.info("Database seeded successfully: %s", stats)
    return stats


def seed_sample_inspections_if_empty(session: Session) -> int:
    """Create a small set of representative demo inspections (PASS, FAIL, INCOMPLETE) clearly marked as sample data."""
    var_repo = ProductVariantRepository(session)
    spec_repo = SpecificationRepository(session)
    insp_repo = InspectionRepository(session)

    var_m = var_repo.get_by_sku("SS-001-M")
    if not var_m:
        return 0
    spec_m = spec_repo.get_active_approved(var_m.id)
    if not spec_m:
        return 0

    # Only seed if no inspections exist
    total_existing, _ = insp_repo.list(limit=1)
    if total_existing:
        return 0

    count = 0
    # 1. PASS inspection
    insp_repo.create(
        product_variant_id=var_m.id,
        specification_id=spec_m.id,
        overall_status="PASS",
        operator_name="Operator John (Sample Demo)",
        inspection_number="INSP-DEMO-0001",
        batch_number="BATCH-DEMO-2026A",
        production_order="PO-9910",
        work_order="WO-302",
        production_line="Line 1",
        compliance_score=100.0,
        comments="[SAMPLE DEMO DATA] Benchmark piece within all permitted tolerances.",
        quality_notes="Calibration scale: 24.50 px/cm. Good edge contrast.",
        measurements=[
            {
                "dimension_name": "Chest width",
                "expected_cm": 52.0,
                "actual_cm": 52.3,
                "lower_limit_cm": 51.0,
                "upper_limit_cm": 53.0,
                "signed_deviation_cm": 0.3,
                "absolute_deviation_cm": 0.3,
                "status": "PASS",
                "measurement_source": "AUTO",
            },
            {
                "dimension_name": "Body length",
                "expected_cm": 70.0,
                "actual_cm": 70.4,
                "lower_limit_cm": 69.0,
                "upper_limit_cm": 71.0,
                "signed_deviation_cm": 0.4,
                "absolute_deviation_cm": 0.4,
                "status": "PASS",
                "measurement_source": "AUTO",
            },
            {
                "dimension_name": "Sleeve length",
                "expected_cm": 64.0,
                "actual_cm": 63.8,
                "lower_limit_cm": 63.0,
                "upper_limit_cm": 65.0,
                "signed_deviation_cm": -0.2,
                "absolute_deviation_cm": 0.2,
                "status": "PASS",
                "measurement_source": "AUTO",
            },
            {
                "dimension_name": "Shoulder width",
                "expected_cm": 45.0,
                "actual_cm": 45.2,
                "lower_limit_cm": 44.5,
                "upper_limit_cm": 45.5,
                "signed_deviation_cm": 0.2,
                "absolute_deviation_cm": 0.2,
                "status": "PASS",
                "measurement_source": "AUTO",
            },
        ],
    )
    count += 1

    # 2. FAIL inspection (Chest out of tolerance, exactly matching concept PDF example: Chest 53.2cm vs 52±1cm)
    insp_repo.create(
        product_variant_id=var_m.id,
        specification_id=spec_m.id,
        overall_status="FAIL",
        operator_name="Operator Sarah (Sample Demo)",
        inspection_number="INSP-DEMO-0002",
        batch_number="BATCH-DEMO-2026A",
        production_order="PO-9910",
        work_order="WO-303",
        production_line="Line 1",
        compliance_score=75.0,
        comments="[SAMPLE DEMO DATA] Example from PDF specification: Chest 53.2 cm deviates by +1.2 cm (allowed ±1.0 cm).",
        quality_notes="Dimensional failure flagged at chest seam.",
        measurements=[
            {
                "dimension_name": "Chest width",
                "expected_cm": 52.0,
                "actual_cm": 53.2,
                "lower_limit_cm": 51.0,
                "upper_limit_cm": 53.0,
                "signed_deviation_cm": 1.2,
                "absolute_deviation_cm": 1.2,
                "status": "FAIL",
                "measurement_source": "AUTO",
                "quality_notes": "Chest Size Out of Specification (+1.2 cm)",
            },
            {
                "dimension_name": "Body length",
                "expected_cm": 70.0,
                "actual_cm": 70.4,
                "lower_limit_cm": 69.0,
                "upper_limit_cm": 71.0,
                "signed_deviation_cm": 0.4,
                "absolute_deviation_cm": 0.4,
                "status": "PASS",
                "measurement_source": "AUTO",
            },
            {
                "dimension_name": "Sleeve length",
                "expected_cm": 64.0,
                "actual_cm": 64.1,
                "lower_limit_cm": 63.0,
                "upper_limit_cm": 65.0,
                "signed_deviation_cm": 0.1,
                "absolute_deviation_cm": 0.1,
                "status": "PASS",
                "measurement_source": "AUTO",
            },
            {
                "dimension_name": "Shoulder width",
                "expected_cm": 45.0,
                "actual_cm": 44.9,
                "lower_limit_cm": 44.5,
                "upper_limit_cm": 45.5,
                "signed_deviation_cm": -0.1,
                "absolute_deviation_cm": 0.1,
                "status": "PASS",
                "measurement_source": "AUTO",
            },
        ],
    )
    count += 1

    session.commit()
    return count


if __name__ == "__main__":
    init_db()
    with get_db_session() as session:
        seed_database(session)
        seed_sample_inspections_if_empty(session)
    print("Database initialized and sample data seeded.")

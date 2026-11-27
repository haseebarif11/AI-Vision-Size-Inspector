"""Data access repositories with input validation, transactional integrity, and historical immutability."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, func, or_
from sqlalchemy.orm import Session, joinedload

from database.models import (
    AccuracySample,
    CalibrationProfileRecord,
    InspectionStation,
    StationCalibrationProfile,
    CalibrationVerificationEvent,
    CameraSource,
    Customer,
    Inspection,
    InspectionMeasurement,
    MeasurementSpecification,
    Product,
    ProductVariant,
    SpecificationDimension,
    utcnow,
)


class RepositoryError(Exception):
    """Base exception for data validation and repository constraints."""

    def __init__(self, message: str, code: str = "repository_error"):
        super().__init__(message)
        self.message = message
        self.code = code


# =====================================================================
# Product & Variant Repositories
# =====================================================================

class ProductRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self,
        item_code: str,
        product_name: str,
        category: str = "sportswear",
        description: str | None = None,
        active: bool = True,
    ) -> Product:
        code = item_code.strip()
        name = product_name.strip()
        cat = category.strip().lower()
        if not code:
            raise RepositoryError("Product item code cannot be empty.", "empty_item_code")
        if not name:
            raise RepositoryError("Product name cannot be empty.", "empty_product_name")

        allowed_categories = {"sportswear", "garment", "shirt", "trouser", "packaging", "manufacturing", "agriculture", "custom"}
        if cat not in allowed_categories:
            cat = "custom"

        existing = self.session.query(Product).filter(Product.item_code == code).first()
        if existing:
            raise RepositoryError(f"Product with item code '{code}' already exists.", "duplicate_item_code")

        product = Product(
            item_code=code,
            product_name=name,
            category=cat,
            description=description.strip() if description else None,
            active=active,
        )
        self.session.add(product)
        self.session.flush()
        return product

    def get(self, product_id: int) -> Product | None:
        return self.session.query(Product).filter(Product.id == product_id).first()

    def get_by_code(self, item_code: str) -> Product | None:
        return self.session.query(Product).filter(Product.item_code == item_code.strip()).first()

    def update(
        self,
        product_id: int,
        product_name: str | None = None,
        category: str | None = None,
        description: str | None = None,
        active: bool | None = None,
    ) -> Product:
        product = self.get(product_id)
        if not product:
            raise RepositoryError(f"Product id {product_id} not found.", "not_found")
        if product_name is not None:
            name = product_name.strip()
            if not name:
                raise RepositoryError("Product name cannot be empty.", "empty_product_name")
            product.product_name = name
        if category is not None:
            product.category = category.strip().lower()
        if description is not None:
            product.description = description.strip() if description else None
        if active is not None:
            product.active = active
        self.session.flush()
        return product

    def archive(self, product_id: int) -> Product:
        """Archive a product without deleting historical inspections."""
        return self.update(product_id, active=False)

    def list(
        self,
        active_only: bool = False,
        category: str | None = None,
        search: str | None = None,
    ) -> list[Product]:
        query = self.session.query(Product).order_by(Product.item_code)
        if active_only:
            query = query.filter(Product.active.is_(True))
        if category and category != "all":
            query = query.filter(Product.category == category.lower())
        if search and search.strip():
            term = f"%{search.strip()}%"
            query = query.filter(or_(Product.item_code.ilike(term), Product.product_name.ilike(term)))
        return query.all()

    def can_delete(self, product_id: int) -> tuple[bool, str]:
        """Check if product can be permanently deleted without violating inspection history."""
        product = self.get(product_id)
        if not product:
            return False, "Product does not exist."
        # Check if any variant has historical inspections
        variant_ids = [v.id for v in product.variants]
        if variant_ids:
            count = self.session.query(Inspection).filter(Inspection.product_variant_id.in_(variant_ids)).count()
            if count > 0:
                return False, f"Product has {count} historical inspection record(s). Archive the product instead of deleting."
        return True, ""


class ProductVariantRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self,
        product_id: int,
        size: str,
        SKU: str,
        color: str | None = None,
        active: bool = True,
    ) -> ProductVariant:
        sku = SKU.strip()
        sz = size.strip()
        if not sku:
            raise RepositoryError("SKU cannot be empty.", "empty_sku")
        if not sz:
            raise RepositoryError("Size cannot be empty.", "empty_size")

        # Check product exists
        product = self.session.query(Product).filter(Product.id == product_id).first()
        if not product:
            raise RepositoryError(f"Parent product id {product_id} does not exist.", "invalid_parent")

        existing_sku = self.session.query(ProductVariant).filter(ProductVariant.SKU == sku).first()
        if existing_sku:
            raise RepositoryError(f"Variant with SKU '{sku}' already exists.", "duplicate_sku")

        variant = ProductVariant(
            product_id=product_id,
            size=sz,
            SKU=sku,
            color=color.strip() if color else None,
            active=active,
        )
        self.session.add(variant)
        self.session.flush()
        return variant

    def get(self, variant_id: int) -> ProductVariant | None:
        return (
            self.session.query(ProductVariant)
            .options(joinedload(ProductVariant.product))
            .filter(ProductVariant.id == variant_id)
            .first()
        )

    def get_by_sku(self, sku: str) -> ProductVariant | None:
        return (
            self.session.query(ProductVariant)
            .options(joinedload(ProductVariant.product))
            .filter(ProductVariant.SKU == sku.strip())
            .first()
        )

    def update(
        self,
        variant_id: int,
        size: str | None = None,
        color: str | None = None,
        active: bool | None = None,
    ) -> ProductVariant:
        variant = self.get(variant_id)
        if not variant:
            raise RepositoryError(f"Variant id {variant_id} not found.", "not_found")
        if size is not None:
            sz = size.strip()
            if not sz:
                raise RepositoryError("Size cannot be empty.", "empty_size")
            variant.size = sz
        if color is not None:
            variant.color = color.strip() if color else None
        if active is not None:
            variant.active = active
        self.session.flush()
        return variant

    def list(self, product_id: int | None = None, active_only: bool = False) -> list[ProductVariant]:
        query = (
            self.session.query(ProductVariant)
            .options(joinedload(ProductVariant.product))
            .order_by(ProductVariant.SKU)
        )
        if product_id is not None:
            query = query.filter(ProductVariant.product_id == product_id)
        if active_only:
            query = query.filter(ProductVariant.active.is_(True))
        return query.all()


# =====================================================================
# Customer Repository
# =====================================================================

class CustomerRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(self, name: str, description: str | None = None) -> Customer:
        nm = name.strip()
        if not nm:
            raise RepositoryError("Customer name cannot be empty.", "empty_customer_name")
        existing = self.session.query(Customer).filter(Customer.name == nm).first()
        if existing:
            return existing
        customer = Customer(name=nm, description=description.strip() if description else None)
        self.session.add(customer)
        self.session.flush()
        return customer

    def get(self, customer_id: int) -> Customer | None:
        return self.session.query(Customer).filter(Customer.id == customer_id).first()

    def list(self) -> list[Customer]:
        return self.session.query(Customer).order_by(Customer.name).all()


# =====================================================================
# Specification Repository
# =====================================================================

class SpecificationRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self,
        product_variant_id: int,
        standard_name: str,
        revision: str = "01",
        customer_id: int | None = None,
        notes: str | None = None,
        effective_date: datetime | None = None,
        status: str = "DRAFT",
    ) -> MeasurementSpecification:
        name = standard_name.strip()
        rev = revision.strip()
        if not name:
            raise RepositoryError("Standard name cannot be empty.", "empty_standard_name")
        if not rev:
            raise RepositoryError("Revision cannot be empty.", "empty_revision")

        variant = self.session.query(ProductVariant).filter(ProductVariant.id == product_variant_id).first()
        if not variant:
            raise RepositoryError(f"Product variant id {product_variant_id} not found.", "invalid_variant")

        # Check unique constraint
        existing = (
            self.session.query(MeasurementSpecification)
            .filter(
                MeasurementSpecification.product_variant_id == product_variant_id,
                MeasurementSpecification.customer_id == customer_id,
                MeasurementSpecification.standard_name == name,
                MeasurementSpecification.revision == rev,
            )
            .first()
        )
        if existing:
            raise RepositoryError(
                f"Specification '{name}' revision '{rev}' already exists for this variant/customer.",
                "duplicate_specification",
            )

        spec = MeasurementSpecification(
            product_variant_id=product_variant_id,
            customer_id=customer_id,
            standard_name=name,
            revision=rev,
            status=status.upper(),
            notes=notes.strip() if notes else None,
            effective_date=effective_date,
        )
        self.session.add(spec)
        self.session.flush()
        return spec

    def get(self, spec_id: int) -> MeasurementSpecification | None:
        return (
            self.session.query(MeasurementSpecification)
            .options(
                joinedload(MeasurementSpecification.product_variant).joinedload(ProductVariant.product),
                joinedload(MeasurementSpecification.customer),
                joinedload(MeasurementSpecification.dimensions),
            )
            .filter(MeasurementSpecification.id == spec_id)
            .first()
        )

    def add_dimension(
        self,
        spec_id: int,
        dimension_name: str,
        target_cm: float,
        lower_tolerance_cm: float = 1.0,
        upper_tolerance_cm: float = 1.0,
        required: bool = True,
        measurement_method: str = "AUTO",
        unit: str = "cm",
        notes: str | None = None,
    ) -> SpecificationDimension:
        spec = self.get(spec_id)
        if not spec:
            raise RepositoryError(f"Specification id {spec_id} not found.", "not_found")
        if spec.status == "APPROVED":
            raise RepositoryError(
                "Cannot modify an already approved specification. Create a new revision instead.",
                "approved_immutable",
            )
        name = dimension_name.strip()
        if not name:
            raise RepositoryError("Dimension name cannot be empty.", "empty_dimension_name")
        if not math.isfinite(float(target_cm)) or target_cm <= 0:
            raise RepositoryError("Target measurement must be greater than zero.", "invalid_target")
        if (not math.isfinite(float(lower_tolerance_cm)) or not math.isfinite(float(upper_tolerance_cm))
                or lower_tolerance_cm < 0 or upper_tolerance_cm < 0):
            raise RepositoryError("Tolerances must be non-negative numbers.", "invalid_tolerance")
        from core.decision_engine import unit_for_dimension
        normalized_unit = str(unit).strip().lower()
        if normalized_unit not in {"cm", "cm2", "cm\u00b2", "cm\ufffd"}:
            raise RepositoryError("Supported units are cm and cm².", "invalid_unit")
        area_identifier = unit_for_dimension(name) == "cm2"
        declared_area_unit = normalized_unit != "cm"
        if area_identifier and not declared_area_unit:
            raise RepositoryError("Area dimensions must use cm².", "incompatible_unit")
        if not area_identifier and declared_area_unit:
            raise RepositoryError("Length dimensions must use cm.", "incompatible_unit")
        normalized_unit = "cm2" if area_identifier else "cm"
        normalized_method = str(measurement_method).strip().upper()
        if normalized_method not in {"AUTO", "MANUAL", "GEOMETRY", "UNAVAILABLE"}:
            raise RepositoryError("Unsupported measurement method.", "invalid_method")

        # Check if dimension already exists in this spec
        existing = (
            self.session.query(SpecificationDimension)
            .filter(
                SpecificationDimension.specification_id == spec_id,
                SpecificationDimension.dimension_name == name,
            )
            .first()
        )
        if existing:
            existing.target_cm = float(target_cm)
            existing.lower_tolerance_cm = float(lower_tolerance_cm)
            existing.upper_tolerance_cm = float(upper_tolerance_cm)
            existing.required = required
            existing.measurement_method = normalized_method
            existing.unit = normalized_unit
            existing.notes = notes.strip() if notes else None
            if existing not in spec.dimensions:
                spec.dimensions.append(existing)
            self.session.flush()
            return existing

        dim = SpecificationDimension(
            specification_id=spec_id,
            dimension_name=name,
            target_cm=float(target_cm),
            lower_tolerance_cm=float(lower_tolerance_cm),
            upper_tolerance_cm=float(upper_tolerance_cm),
            required=required,
            measurement_method=normalized_method,
            unit=normalized_unit,
            notes=notes.strip() if notes else None,
        )
        self.session.add(dim)
        spec.dimensions.append(dim)
        self.session.flush()
        return dim

    def approve(
        self,
        spec_id: int,
        approved_by: str,
        effective_date: datetime | None = None,
    ) -> MeasurementSpecification:
        spec = self.get(spec_id)
        if not spec:
            raise RepositoryError(f"Specification id {spec_id} not found.", "not_found")
        approver = approved_by.strip()
        if not approver:
            raise RepositoryError("Approver name/title is required.", "missing_approver")
        dim_count = (
            self.session.query(SpecificationDimension)
            .filter(SpecificationDimension.specification_id == spec_id)
            .count()
        )
        if dim_count == 0:
            raise RepositoryError("Cannot approve a specification with no dimensions defined.", "no_dimensions")

        spec.status = "APPROVED"
        spec.approved_by = approver
        spec.approval_date = utcnow()
        spec.effective_date = effective_date or utcnow()
        self.session.flush()
        return spec

    def create_new_revision(
        self,
        spec_id: int,
        new_revision: str | None = None,
        notes: str | None = None,
    ) -> MeasurementSpecification:
        """Create a new DRAFT revision branched from an existing specification."""
        old_spec = self.get(spec_id)
        if not old_spec:
            raise RepositoryError(f"Specification id {spec_id} not found.", "not_found")

        # Determine revision label
        if new_revision:
            next_rev = new_revision.strip()
        else:
            try:
                curr_int = int(old_spec.revision)
                next_rev = f"{curr_int + 1:02d}"
            except ValueError:
                next_rev = f"{old_spec.revision}.1"

        new_spec = self.create(
            product_variant_id=old_spec.product_variant_id,
            standard_name=old_spec.standard_name,
            revision=next_rev,
            customer_id=old_spec.customer_id,
            notes=notes or f"Revision branched from rev {old_spec.revision}",
            status="DRAFT",
        )

        dims = (
            self.session.query(SpecificationDimension)
            .filter(SpecificationDimension.specification_id == spec_id)
            .all()
        )
        for dim in dims:
            self.add_dimension(
                spec_id=new_spec.id,
                dimension_name=dim.dimension_name,
                target_cm=dim.target_cm,
                lower_tolerance_cm=dim.lower_tolerance_cm,
                upper_tolerance_cm=dim.upper_tolerance_cm,
                required=dim.required,
                measurement_method=dim.measurement_method,
                unit=dim.unit,
                notes=dim.notes,
            )
        self.session.flush()
        return self.get(new_spec.id)  # type: ignore

    def get_active_approved(
        self,
        product_variant_id: int,
        customer_id: int | None = None,
    ) -> MeasurementSpecification | None:
        """Find the latest approved specification for a variant."""
        query = (
            self.session.query(MeasurementSpecification)
            .options(joinedload(MeasurementSpecification.dimensions))
            .filter(
                MeasurementSpecification.product_variant_id == product_variant_id,
                MeasurementSpecification.status == "APPROVED",
            )
        )
        if customer_id is not None:
            query = query.filter(MeasurementSpecification.customer_id == customer_id)
        return query.order_by(desc(MeasurementSpecification.approval_date), desc(MeasurementSpecification.id)).first()

    def list(
        self,
        product_variant_id: int | None = None,
        status: str | None = None,
        customer_id: int | None = None,
        *,
        include_garment_charts: bool = True,
    ) -> list[MeasurementSpecification]:
        query = (
            self.session.query(MeasurementSpecification)
            .options(
                joinedload(MeasurementSpecification.product_variant).joinedload(ProductVariant.product),
                joinedload(MeasurementSpecification.customer),
                joinedload(MeasurementSpecification.dimensions),
            )
            .order_by(desc(MeasurementSpecification.created_at))
        )
        if product_variant_id is not None:
            query = query.filter(MeasurementSpecification.product_variant_id == product_variant_id)
        if status and status != "all":
            query = query.filter(MeasurementSpecification.status == status.upper())
        if customer_id is not None:
            query = query.filter(MeasurementSpecification.customer_id == customer_id)
        if not include_garment_charts:
            query = query.filter(~MeasurementSpecification.garment_chart_entry.has())
        return query.all()

    def export_dict(self, spec_id: int) -> dict[str, Any]:
        """Export specification and its dimensions to a clean dictionary."""
        spec = self.get(spec_id)
        if not spec:
            raise RepositoryError(f"Specification id {spec_id} not found.", "not_found")
        return {
            "schema_version": 1,
            "product_item_code": spec.product_variant.product.item_code,
            "product_name": spec.product_variant.product.product_name,
            "size": spec.product_variant.size,
            "sku": spec.product_variant.SKU,
            "customer_name": spec.customer.name if spec.customer else None,
            "standard_name": spec.standard_name,
            "revision": spec.revision,
            "status": spec.status,
            "approved_by": spec.approved_by,
            "approval_date": spec.approval_date.isoformat() if spec.approval_date else None,
            "effective_date": spec.effective_date.isoformat() if spec.effective_date else None,
            "notes": spec.notes,
            "dimensions": [
                {
                    "dimension_name": d.dimension_name,
                    "target_cm": d.target_cm,
                    "lower_tolerance_cm": d.lower_tolerance_cm,
                    "upper_tolerance_cm": d.upper_tolerance_cm,
                    "unit": d.unit,
                    "required": d.required,
                    "measurement_method": d.measurement_method,
                    "notes": d.notes,
                }
                for d in spec.dimensions
            ],
        }

    def import_dict(self, payload: dict[str, Any]) -> MeasurementSpecification:
        """Import a specification with strict validation of all fields."""
        if not isinstance(payload, dict):
            raise RepositoryError("Import payload must be a JSON object.", "invalid_payload")

        sku = str(payload.get("sku") or "").strip()
        item_code = str(payload.get("product_item_code") or "").strip()
        size = str(payload.get("size") or "").strip()

        # Find or validate product variant
        variant = None
        if sku:
            variant = self.session.query(ProductVariant).filter(ProductVariant.SKU == sku).first()
        if not variant and item_code and size:
            product = self.session.query(Product).filter(Product.item_code == item_code).first()
            if product:
                variant = (
                    self.session.query(ProductVariant)
                    .filter(ProductVariant.product_id == product.id, ProductVariant.size == size)
                    .first()
                )

        if not variant:
            raise RepositoryError(
                f"Matching product variant not found for SKU='{sku}' or Code='{item_code}', Size='{size}'.",
                "variant_not_found",
            )

        standard_name = str(payload.get("standard_name") or "Standard").strip()
        revision = str(payload.get("revision") or "01").strip()
        notes = payload.get("notes")

        dimensions = payload.get("dimensions", [])
        if not isinstance(dimensions, list) or not dimensions:
            raise RepositoryError("Specification must contain a non-empty 'dimensions' list.", "missing_dimensions")

        validated_dimensions: list[dict[str, Any]] = []
        for d in dimensions:
            if not isinstance(d, dict):
                raise RepositoryError("Each dimension must be a JSON object.", "invalid_dimension")
            name = str(d.get("dimension_name") or "").strip()
            try:
                target = float(d.get("target_cm", 0))
                lower_tol = float(d.get("lower_tolerance_cm", 1.0))
                upper_tol = float(d.get("upper_tolerance_cm", 1.0))
            except (TypeError, ValueError) as exc:
                raise RepositoryError("Dimension target and tolerances must be numeric.", "invalid_dimension") from exc
            req = bool(d.get("required", True))
            method = str(d.get("measurement_method") or "AUTO").strip().upper()
            unit = str(d.get("unit") or "cm").strip()
            dim_notes = d.get("notes")
            if not name or not math.isfinite(target) or target <= 0:
                raise RepositoryError("Every dimension needs a name and positive finite target.", "invalid_dimension")
            if not math.isfinite(lower_tol) or not math.isfinite(upper_tol) or lower_tol < 0 or upper_tol < 0:
                raise RepositoryError("Dimension tolerances must be finite and non-negative.", "invalid_tolerance")
            if method not in {"AUTO", "MANUAL", "GEOMETRY", "UNAVAILABLE"}:
                raise RepositoryError("Unsupported measurement method.", "invalid_method")
            if unit.lower() not in {"cm", "cm2", "cm\u00b2", "cm\ufffd"}:
                raise RepositoryError("Supported units are cm and cm².", "invalid_unit")
            from core.decision_engine import unit_for_dimension
            area_identifier = unit_for_dimension(name) == "cm2"
            declared_area_unit = unit.lower() != "cm"
            if area_identifier and not declared_area_unit or not area_identifier and declared_area_unit:
                raise RepositoryError(f"Unit {unit!r} is incompatible with dimension {name!r}.", "incompatible_unit")
            canonical_unit = "cm2" if area_identifier else "cm"
            validated_dimensions.append({"name": name, "target": target, "lower": lower_tol,
                                          "upper": upper_tol, "required": req, "method": method,
                                          "unit": canonical_unit, "notes": dim_notes})

        customer_id = None
        customer_name = payload.get("customer_name")
        if customer_name and str(customer_name).strip():
            cust_repo = CustomerRepository(self.session)
            customer = self.session.query(Customer).filter(Customer.name == str(customer_name).strip()).first()
            if customer is None:
                customer = cust_repo.create(str(customer_name).strip())
            customer_id = customer.id

        # Imported specifications always start as drafts; approval is a separate action.
        spec = self.create(
            product_variant_id=variant.id,
            standard_name=standard_name,
            revision=revision,
            customer_id=customer_id,
            notes=f"Imported specification. {notes or ''}".strip(),
            status="DRAFT",
        )
        for d in validated_dimensions:
            self.add_dimension(
                spec_id=spec.id,
                dimension_name=d["name"],
                target_cm=d["target"],
                lower_tolerance_cm=d["lower"],
                upper_tolerance_cm=d["upper"],
                required=d["required"],
                measurement_method=d["method"],
                unit=d["unit"],
                notes=d["notes"],
            )

        self.session.flush()
        return self.get(spec.id)  # type: ignore


# =====================================================================
# Inspection Repository
# =====================================================================

class InspectionRepository:
    def __init__(self, session: Session):
        self.session = session

    def generate_inspection_number(self) -> str:
        """Generate a sequential, unique inspection number: INSP-YYYYMMDD-XXXX."""
        today_str = datetime.now(timezone.utc).strftime("%Y%m%d")
        prefix = f"INSP-{today_str}-"
        last_insp = (
            self.session.query(Inspection)
            .filter(Inspection.inspection_number.like(f"{prefix}%"))
            .order_by(desc(Inspection.id))
            .first()
        )
        if last_insp:
            try:
                last_seq = int(last_insp.inspection_number.split("-")[-1])
                seq = last_seq + 1
            except ValueError:
                seq = 1
        else:
            seq = 1
        return f"{prefix}{seq:04d}"

    def create(
        self,
        product_variant_id: int,
        specification_id: int,
        overall_status: str,
        operator_name: str,
        measurements: list[dict[str, Any]],
        inspection_number: str | None = None,
        camera_id: str | None = None,
        calibration_id: int | None = None,
        station_id: int | None = None,
        station_calibration_profile_id: int | None = None,
        batch_number: str | None = None,
        production_order: str | None = None,
        work_order: str | None = None,
        production_line: str | None = None,
        compliance_score: float | None = None,
        original_image_path: str | None = None,
        annotated_image_path: str | None = None,
        comments: str | None = None,
        quality_notes: str | None = None,
        inspection_datetime: datetime | None = None,
        source_type: str = "unknown",
        captured_at: datetime | None = None,
        processing_seconds: float | None = None,
        inspection_session_id: int | None = None,
        allow_operator_defined: bool = False,
    ) -> Inspection:
        """Transactionally record an entire inspection and its measurements."""
        num = inspection_number or self.generate_inspection_number()
        status = overall_status.upper()
        if status not in {"PASS", "FAIL", "INCOMPLETE"}:
            status = "INCOMPLETE"
        variant = self.session.query(ProductVariant).filter(ProductVariant.id == product_variant_id).first()
        spec = self.session.query(MeasurementSpecification).filter(MeasurementSpecification.id == specification_id).first()
        if variant is None or spec is None:
            raise RepositoryError("Inspection requires an existing variant and specification.", "invalid_reference")
        if spec.product_variant_id != product_variant_id:
            raise RepositoryError("Inspection specification does not belong to the selected variant.", "variant_spec_mismatch")
        if spec.status != "APPROVED" and not (allow_operator_defined and spec.status == "OPERATOR_DEFINED"):
            raise RepositoryError("Production inspections require an approved specification.", "specification_not_approved")
        if calibration_id is not None:
            calibration = self.session.get(CalibrationProfileRecord, calibration_id)
            if calibration is None or calibration.validation_status != "VALID":
                raise RepositoryError("Inspection calibration reference must identify a saved, validated profile.", "invalid_calibration_reference")
        if station_calibration_profile_id is not None:
            station_profile = self.session.get(StationCalibrationProfile, station_calibration_profile_id)
            if (station_profile is None or station_profile.validation_status != "VALID"
                    or station_profile.profile_status != "VERIFIED"
                    or station_profile.physical_verification_status != "PASS" or not station_profile.active
                    or station_profile.station_id != station_id):
                raise RepositoryError("Inspection station calibration reference is missing, unverified, inactive, or belongs to another station.", "invalid_station_calibration")
        if any(m.get("actual_cm") is None and str(m.get("status", "")).upper() in {"PASS", "FAIL"} for m in measurements):
            raise RepositoryError("A missing measurement cannot be marked PASS or FAIL.", "invalid_measurement_status")

        inspection = Inspection(
            inspection_number=num,
            inspection_session_id=inspection_session_id,
            product_variant_id=product_variant_id,
            specification_id=specification_id,
            camera_id=camera_id,
            calibration_id=calibration_id,
            station_id=station_id,
            station_calibration_profile_id=station_calibration_profile_id,
            batch_number=batch_number.strip() if batch_number else None,
            production_order=production_order.strip() if production_order else None,
            work_order=work_order.strip() if work_order else None,
            production_line=production_line.strip() if production_line else None,
            operator_name=operator_name.strip() if operator_name else "Operator",
            inspection_datetime=inspection_datetime or utcnow(),
            overall_status=status,
            compliance_score=compliance_score,
            original_image_path=original_image_path,
            annotated_image_path=annotated_image_path,
            comments=comments.strip() if comments else None,
            quality_notes=quality_notes.strip() if quality_notes else None,
            source_type=str(source_type or "unknown")[:32],
            captured_at=captured_at,
            processing_seconds=processing_seconds,
        )
        self.session.add(inspection)
        self.session.flush()

        for m in measurements:
            dim_name = str(m.get("dimension_name", ""))
            if not dim_name or len(dim_name) > 64:
                raise RepositoryError("Measurement dimension name must contain 1–64 characters.", "invalid_measurement")
            exp = float(m.get("expected_cm", 0.0))
            act = m.get("actual_cm")
            actual_val = float(act) if act is not None else None
            lower_lim = float(m.get("lower_limit_cm", exp - 1.0))
            upper_lim = float(m.get("upper_limit_cm", exp + 1.0))
            s_dev = float(m["signed_deviation_cm"]) if m.get("signed_deviation_cm") is not None else None
            a_dev = float(m["absolute_deviation_cm"]) if m.get("absolute_deviation_cm") is not None else None
            m_stat = str(m.get("status", "UNAVAILABLE")).upper()
            if m_stat not in {"PASS", "FAIL", "UNAVAILABLE"}:
                raise RepositoryError("Unsupported measurement result status.", "invalid_measurement_status")
            src = str(m.get("measurement_source", "AUTO")).upper()
            q_notes = m.get("quality_notes")

            meas_rec = InspectionMeasurement(
                inspection_id=inspection.id,
                dimension_name=dim_name,
                expected_cm=exp,
                actual_cm=actual_val,
                lower_limit_cm=lower_lim,
                upper_limit_cm=upper_lim,
                signed_deviation_cm=s_dev,
                absolute_deviation_cm=a_dev,
                status=m_stat,
                measurement_source=src,
                quality_notes=q_notes,
                unit=str(m.get("unit") or "cm"),
            )
            self.session.add(meas_rec)

        self.session.flush()
        return self.get(inspection.id)  # type: ignore

    def get(self, inspection_id: int) -> Inspection | None:
        return (
            self.session.query(Inspection)
            .options(
                joinedload(Inspection.product_variant).joinedload(ProductVariant.product),
                joinedload(Inspection.specification).joinedload(MeasurementSpecification.customer),
                joinedload(Inspection.calibration_profile),
                joinedload(Inspection.station),
                joinedload(Inspection.station_calibration_profile),
                joinedload(Inspection.measurements),
            )
            .filter(Inspection.id == inspection_id)
            .first()
        )

    def get_by_number(self, inspection_number: str) -> Inspection | None:
        return (
            self.session.query(Inspection)
            .options(
                joinedload(Inspection.product_variant).joinedload(ProductVariant.product),
                joinedload(Inspection.specification).joinedload(MeasurementSpecification.customer),
                joinedload(Inspection.calibration_profile),
                joinedload(Inspection.station),
                joinedload(Inspection.station_calibration_profile),
                joinedload(Inspection.measurements),
            )
            .filter(Inspection.inspection_number == inspection_number.strip())
            .first()
        )

    def list(
        self,
        product_id: int | None = None,
        variant_id: int | None = None,
        customer_id: int | None = None,
        status: str | None = None,
        operator: str | None = None,
        batch: str | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Inspection], int]:
        """Query inspections with comprehensive filtering and return total count for pagination."""
        query = (
            self.session.query(Inspection)
            .join(ProductVariant, Inspection.product_variant_id == ProductVariant.id)
            .join(Product, ProductVariant.product_id == Product.id)
            .join(MeasurementSpecification, Inspection.specification_id == MeasurementSpecification.id)
            .options(
                joinedload(Inspection.product_variant).joinedload(ProductVariant.product),
                joinedload(Inspection.specification).joinedload(MeasurementSpecification.customer),
                joinedload(Inspection.calibration_profile),
                joinedload(Inspection.station),
                joinedload(Inspection.station_calibration_profile),
                joinedload(Inspection.measurements),
            )
            .order_by(desc(Inspection.inspection_datetime))
        )

        if product_id is not None:
            query = query.filter(ProductVariant.product_id == product_id)
        if variant_id is not None:
            query = query.filter(Inspection.product_variant_id == variant_id)
        if customer_id is not None:
            query = query.filter(MeasurementSpecification.customer_id == customer_id)
        if status and status != "ALL":
            query = query.filter(Inspection.overall_status == status.upper())
        if operator and operator.strip():
            query = query.filter(Inspection.operator_name.ilike(f"%{operator.strip()}%"))
        if batch and batch.strip():
            query = query.filter(Inspection.batch_number.ilike(f"%{batch.strip()}%"))
        if start_date is not None:
            query = query.filter(Inspection.inspection_datetime >= start_date)
        if end_date is not None:
            query = query.filter(Inspection.inspection_datetime <= end_date)
        if search and search.strip():
            term = f"%{search.strip()}%"
            query = query.filter(
                or_(
                    Inspection.inspection_number.ilike(term),
                    Inspection.batch_number.ilike(term),
                    Product.product_name.ilike(term),
                    Product.item_code.ilike(term),
                    ProductVariant.SKU.ilike(term),
                )
            )

        total_count = query.count()
        records = query.slice(offset, offset + limit).all()
        return records, total_count

    def get_analytics(
        self,
        product_id: int | None = None,
        size: str | None = None,
    ) -> dict[str, Any]:
        """Produce real aggregation metrics from stored inspection records."""
        base_query = self.session.query(Inspection).join(
            ProductVariant, Inspection.product_variant_id == ProductVariant.id
        )
        if product_id is not None:
            base_query = base_query.filter(ProductVariant.product_id == product_id)
        if size and size != "ALL":
            base_query = base_query.filter(ProductVariant.size == size)

        total = base_query.count()
        pass_count = base_query.filter(Inspection.overall_status == "PASS").count()
        fail_count = base_query.filter(Inspection.overall_status == "FAIL").count()
        incomplete_count = base_query.filter(Inspection.overall_status == "INCOMPLETE").count()

        rejection_rate = (fail_count / total * 100.0) if total > 0 else 0.0

        # Failed dimension distribution
        fail_dims_query = (
            self.session.query(
                InspectionMeasurement.dimension_name,
                func.count(InspectionMeasurement.id).label("fail_count"),
            )
            .join(Inspection, InspectionMeasurement.inspection_id == Inspection.id)
            .join(ProductVariant, Inspection.product_variant_id == ProductVariant.id)
            .filter(InspectionMeasurement.status == "FAIL")
        )
        if product_id is not None:
            fail_dims_query = fail_dims_query.filter(ProductVariant.product_id == product_id)
        if size and size != "ALL":
            fail_dims_query = fail_dims_query.filter(ProductVariant.size == size)

        failed_dimensions = (
            fail_dims_query.group_by(InspectionMeasurement.dimension_name)
            .order_by(desc("fail_count"))
            .all()
        )

        # Inspections by date
        date_query = (
            self.session.query(
                func.date(Inspection.inspection_datetime).label("insp_date"),
                Inspection.overall_status,
                func.count(Inspection.id).label("count"),
            )
            .join(ProductVariant, Inspection.product_variant_id == ProductVariant.id)
        )
        if product_id is not None:
            date_query = date_query.filter(ProductVariant.product_id == product_id)
        if size and size != "ALL":
            date_query = date_query.filter(ProductVariant.size == size)

        date_groups = (
            date_query.group_by(func.date(Inspection.inspection_datetime), Inspection.overall_status)
            .order_by("insp_date")
            .all()
        )

        return {
            "total_inspections": total,
            "pass_count": pass_count,
            "fail_count": fail_count,
            "incomplete_count": incomplete_count,
            "rejection_rate": rejection_rate,
            "failed_dimensions": [{"dimension": r[0], "count": r[1]} for r in failed_dimensions],
            "inspections_by_date": [
                {"date": str(r[0]), "status": r[1], "count": r[2]} for r in date_groups
            ],
        }

    def get_production_analytics(self, start_date: datetime | None = None, end_date: datetime | None = None) -> dict[str, Any]:
        """Return detailed aggregate QC metrics from stored inspection rows only."""
        query = self.session.query(Inspection).join(ProductVariant).join(Product).join(
            MeasurementSpecification, Inspection.specification_id == MeasurementSpecification.id
        )
        if start_date is not None:
            query = query.filter(Inspection.inspection_datetime >= start_date)
        if end_date is not None:
            query = query.filter(Inspection.inspection_datetime <= end_date)
        records = query.all()
        total = len(records)
        failures = sum(record.overall_status == "FAIL" for record in records)
        deviations = self.session.query(func.avg(InspectionMeasurement.absolute_deviation_cm)).join(
            Inspection, InspectionMeasurement.inspection_id == Inspection.id
        ).filter(InspectionMeasurement.absolute_deviation_cm.is_not(None))
        if start_date is not None:
            deviations = deviations.filter(Inspection.inspection_datetime >= start_date)
        if end_date is not None:
            deviations = deviations.filter(Inspection.inspection_datetime <= end_date)
        avg_deviation = deviations.scalar()
        def grouped(label, values):
            result = {}
            for value in values:
                bucket = label(value)
                result.setdefault(bucket, {"total": 0, "fail": 0, "pass": 0, "incomplete": 0})
                result[bucket]["total"] += 1
                result[bucket][value.overall_status.lower()] += 1
            for stats in result.values():
                stats["rejection_rate"] = round(stats["fail"] * 100.0 / stats["total"], 1) if stats["total"] else 0.0
            return result
        by_size = grouped(lambda row: row.product_variant.size, records)
        by_product = grouped(lambda row: row.product_variant.product.product_name, records)
        by_customer = grouped(lambda row: row.specification.customer.name if row.specification.customer else "Internal", records)
        by_batch = grouped(lambda row: row.batch_number or "(not recorded)", records)
        by_line = grouped(lambda row: row.production_line or "(not recorded)", records)
        by_operator = grouped(lambda row: row.operator_name or "(not recorded)", records)
        by_revision = grouped(lambda row: f"{row.specification.standard_name} · Rev {row.specification.revision}", records)
        failed_query = self.session.query(
            InspectionMeasurement.dimension_name,
            func.count(InspectionMeasurement.id).label("failure_count"),
        ).join(Inspection, InspectionMeasurement.inspection_id == Inspection.id).filter(
            InspectionMeasurement.status == "FAIL"
        )
        daily_query = self.session.query(
            func.date(Inspection.inspection_datetime).label("day"),
            Inspection.overall_status,
            func.count(Inspection.id).label("count"),
        )
        if start_date is not None:
            failed_query = failed_query.filter(Inspection.inspection_datetime >= start_date)
            daily_query = daily_query.filter(Inspection.inspection_datetime >= start_date)
        if end_date is not None:
            failed_query = failed_query.filter(Inspection.inspection_datetime <= end_date)
            daily_query = daily_query.filter(Inspection.inspection_datetime <= end_date)
        failed_dimensions = [
            {"dimension": row[0], "count": row[1]}
            for row in failed_query.group_by(InspectionMeasurement.dimension_name)
            .order_by(desc("failure_count"))
            .all()
        ]
        daily_rows = daily_query.group_by(func.date(Inspection.inspection_datetime), Inspection.overall_status).order_by("day").all()
        by_day: dict[str, dict[str, int]] = {}
        for day, status, count in daily_rows:
            bucket = by_day.setdefault(str(day), {"PASS": 0, "FAIL": 0, "INCOMPLETE": 0})
            if status in bucket:
                bucket[status] += int(count)
        return {
            "total": total, "pass": sum(r.overall_status == "PASS" for r in records),
            "fail": failures, "incomplete": sum(r.overall_status == "INCOMPLETE" for r in records),
            "rejection_rate": round(failures * 100.0 / total, 1) if total else 0.0,
            "average_absolute_deviation": float(avg_deviation) if avg_deviation is not None else None,
            "by_size": by_size, "by_product": by_product, "by_customer": by_customer,
            "by_batch": by_batch, "by_production_line": by_line,
            "by_operator": by_operator, "by_spec_revision": by_revision,
            "failed_dimensions": failed_dimensions, "by_day": by_day,
        }


class AccuracyRepository:
    def __init__(self, session: Session):
        self.session = session

    def create_sample(self, **values: Any) -> AccuracySample:
        actual = float(values["actual_cm"])
        predicted = float(values["predicted_cm"])
        if not math.isfinite(actual) or actual <= 0 or not math.isfinite(predicted) or predicted < 0:
            raise RepositoryError("Accuracy sample requires positive finite actual and non-negative finite predicted measurements.", "invalid_accuracy_sample")
        values["actual_cm"] = actual
        values["predicted_cm"] = predicted
        values["signed_error_cm"] = predicted - actual
        source = str(values.get("measurement_source", "AUTO")).upper()
        if source not in {"AUTO", "MANUAL"}:
            raise RepositoryError("Accuracy measurement source must be AUTO or MANUAL.", "invalid_measurement_source")
        values["measurement_source"] = source
        profile_id = values.get("station_calibration_profile_id")
        if profile_id is not None:
            profile = self.session.get(StationCalibrationProfile, int(profile_id))
            if profile is None:
                raise RepositoryError("Accuracy trial calibration profile was not found.", "missing_calibration_profile")
        values["absolute_error_cm"] = abs(predicted - actual)
        values["percentage_error"] = abs(predicted - actual) / actual * 100.0
        row = AccuracySample(**values)
        self.session.add(row)
        self.session.flush()
        return row

    def list(self) -> list[AccuracySample]:
        return self.session.query(AccuracySample).order_by(AccuracySample.created_at.desc()).all()

    def summary(self) -> dict[str, float | int | None]:
        rows = self.list()
        if not rows:
            return {"sample_count": 0, "mae_cm": None, "mean_percentage_error": None, "max_absolute_error_cm": None, "repeated_group_count": 0, "mean_repeat_range_cm": None}
        groups: dict[str, list[float]] = {}
        for row in rows:
            if row.trial_group:
                groups.setdefault(row.trial_group, []).append(float(row.predicted_cm))
        repeat_ranges = [max(values) - min(values) for values in groups.values() if len(values) > 1]
        return {
            "sample_count": len(rows),
            "mae_cm": sum(row.absolute_error_cm for row in rows) / len(rows),
            "mean_percentage_error": sum(row.percentage_error for row in rows) / len(rows),
            "max_absolute_error_cm": max(row.absolute_error_cm for row in rows),
            "repeated_group_count": len(repeat_ranges),
            "mean_repeat_range_cm": sum(repeat_ranges) / len(repeat_ranges) if repeat_ranges else None,
        }


# =====================================================================
# Calibration & Camera Repositories
# =====================================================================

class CalibrationRepository:
    def __init__(self, session: Session):
        self.session = session

    def save_record(
        self,
        method: str,
        calibration_data: dict[str, Any],
        reference_dimensions: dict[str, Any] | None = None,
        pixels_per_cm: float | None = None,
        camera_id: str | None = None,
        validation_status: str = "VALID",
    ) -> CalibrationProfileRecord:
        record = CalibrationProfileRecord(
            camera_id=camera_id,
            method=method,
            calibration_data_json=json.dumps(calibration_data),
            reference_dimensions_json=json.dumps(reference_dimensions) if reference_dimensions else None,
            pixels_per_cm=pixels_per_cm,
            validation_status=validation_status.upper(),
        )
        self.session.add(record)
        self.session.flush()
        return record

    def get_latest(self, camera_id: str | None = None) -> CalibrationProfileRecord | None:
        query = self.session.query(CalibrationProfileRecord).filter(
            CalibrationProfileRecord.validation_status == "VALID"
        )
        if camera_id:
            query = query.filter(CalibrationProfileRecord.camera_id == camera_id)
        return query.order_by(desc(CalibrationProfileRecord.id)).first()

    def list(self) -> list[CalibrationProfileRecord]:
        return self.session.query(CalibrationProfileRecord).order_by(desc(CalibrationProfileRecord.id)).all()


class StationRepository:
    """Persistence helpers for fixed inspection stations and immutable profile versions."""

    def __init__(self, session: Session):
        self.session = session

    def list(self, active_only: bool = False) -> list[InspectionStation]:
        query = self.session.query(InspectionStation).order_by(InspectionStation.station_code)
        if active_only:
            query = query.filter(InspectionStation.active.is_(True))
        return query.all()

    def create_or_update(self, station_code: str, name: str, camera_id: int | None = None,
                         source_identifier: str | None = None, notes: str | None = None) -> InspectionStation:
        code = station_code.strip()
        label = name.strip()
        if not code or not label:
            raise RepositoryError("Station code and name are required.", "invalid_station")
        row = self.session.query(InspectionStation).filter_by(station_code=code).first()
        if row is None:
            row = InspectionStation(station_code=code, name=label)
            self.session.add(row)
        row.name, row.camera_id = label, camera_id
        row.source_identifier, row.notes, row.active = source_identifier, notes, True
        self.session.flush()
        return row

    def save_calibration(self, station_id: int, camera_id: int | None, source_identifier: str,
                         frame_width: int, frame_height: int, plane_width_cm: float,
                         plane_height_cm: float, calibration_data: dict[str, Any],
                         validation_status: str, validation_notes: str = "",
                         operator_notes: str = "") -> StationCalibrationProfile:
        station = self.session.get(InspectionStation, station_id)
        if station is None:
            raise RepositoryError("Inspection station was not found.", "missing_station")
        if (frame_width < 2 or frame_height < 2 or not math.isfinite(float(plane_width_cm))
                or not math.isfinite(float(plane_height_cm)) or plane_width_cm <= 0 or plane_height_cm <= 0):
            raise RepositoryError("Frame geometry and calibrated plane dimensions must be positive.", "invalid_calibration")
        if station.camera_id != camera_id:
            raise RepositoryError("Calibration camera must match the camera assigned to this station.", "station_camera_mismatch")
        if (source_identifier or "") != (station.source_identifier or ""):
            raise RepositoryError("Calibration source identifier must match the station's configured capture source.", "station_source_mismatch")
        status = str(validation_status).upper()
        if status not in {"VALID", "INVALID", "UNVERIFIED"}:
            raise RepositoryError("Unsupported calibration validation status.", "invalid_calibration_status")
        if status in {"VALID", "UNVERIFIED"}:
            if not str(source_identifier or "").strip():
                raise RepositoryError("A reusable profile requires a capture source identifier.", "missing_source_identifier")
            try:
                payload = calibration_data
                matrix = payload["homography"]
                if len(matrix) != 3 or any(len(row) != 3 for row in matrix):
                    raise ValueError
                values = [[float(value) for value in row] for row in matrix]
                if not all(math.isfinite(value) for row in values for value in row):
                    raise ValueError
                det = (values[0][0] * (values[1][1] * values[2][2] - values[1][2] * values[2][1])
                       - values[0][1] * (values[1][0] * values[2][2] - values[1][2] * values[2][0])
                       + values[0][2] * (values[1][0] * values[2][1] - values[1][1] * values[2][0]))
                scale = float(payload["pixels_per_cm"])
                output_size = payload["output_size"]
                payload_size = (int(payload["image_width"]), int(payload["image_height"]))
                if payload_size != (int(frame_width), int(frame_height)):
                    raise ValueError
                payload_source = payload.get("source") or payload.get("camera_id")
                if payload_source and payload_source != source_identifier:
                    raise ValueError
                if not math.isfinite(scale) or scale <= 0 or len(output_size) != 2 or min(output_size) < 2 or abs(det) < 1e-12:
                    raise ValueError
            except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
                raise RepositoryError("A VALID profile requires a finite invertible homography and positive output geometry.", "invalid_calibration_data") from exc
        latest_version = (self.session.query(func.max(StationCalibrationProfile.version))
                          .filter(StationCalibrationProfile.station_id == station_id).scalar() or 0)
        version = int(latest_version) + 1
        if status in {"VALID", "UNVERIFIED"}:
            (self.session.query(StationCalibrationProfile)
             .filter(StationCalibrationProfile.station_id == station_id)
             .update({StationCalibrationProfile.active: False}, synchronize_session="fetch"))
        profile = StationCalibrationProfile(
            station_id=station_id, version=version, camera_id=camera_id,
            source_identifier=source_identifier, frame_width=frame_width,
            frame_height=frame_height, plane_width_cm=plane_width_cm,
            plane_height_cm=plane_height_cm, calibration_data_json=json.dumps(calibration_data),
            validation_status="VALID" if status == "UNVERIFIED" else status,
            profile_status="UNVERIFIED" if status in {"VALID", "UNVERIFIED"} else "INVALID",
            physical_verification_status="NOT_PHYSICALLY_VERIFIED",
            validation_notes=validation_notes,
            operator_notes=operator_notes, active=status in {"VALID", "UNVERIFIED"},
        )
        self.session.add(profile)
        self.session.flush()
        return profile

    def active_calibration(self, station_id: int, frame_size: tuple[int, int] | None = None) -> StationCalibrationProfile | None:
        row = (self.session.query(StationCalibrationProfile)
            .filter(StationCalibrationProfile.station_id == station_id,
                    StationCalibrationProfile.active.is_(True),
                    StationCalibrationProfile.validation_status == "VALID",
                    StationCalibrationProfile.profile_status == "VERIFIED",
                    StationCalibrationProfile.physical_verification_status == "PASS")
               .order_by(desc(StationCalibrationProfile.version)).first())
        if row is None or (frame_size and frame_size != (row.frame_width, row.frame_height)):
            return None
        try:
            payload = json.loads(row.calibration_data_json)
            matrix = payload.get("homography")
            if matrix is None or len(matrix) != 3 or any(len(r) != 3 for r in matrix):
                return None
            values = [[float(value) for value in r] for r in matrix]
            if not all(math.isfinite(value) for r in values for value in r):
                return None
            determinant = (values[0][0] * (values[1][1] * values[2][2] - values[1][2] * values[2][1])
                           - values[0][1] * (values[1][0] * values[2][2] - values[1][2] * values[2][0])
                           + values[0][2] * (values[1][0] * values[2][1] - values[1][1] * values[2][0]))
            scale = float(payload["pixels_per_cm"])
            if abs(determinant) < 1e-12 or not math.isfinite(scale) or scale <= 0:
                return None
            output_size = payload["output_size"]
            if (not isinstance(output_size, (list, tuple)) or len(output_size) != 2
                    or any(isinstance(v, bool) or not isinstance(v, int) or v < 2 for v in output_size)):
                return None
        except (KeyError, IndexError, TypeError, ValueError, OverflowError, json.JSONDecodeError):
            return None
        station = self.session.get(InspectionStation, station_id)
        if (station is None or not station.active or station.camera_id != row.camera_id
                or not station.source_identifier or station.source_identifier != row.source_identifier):
            return None
        return row

    def latest_calibration(self, station_id: int) -> StationCalibrationProfile | None:
        return (self.session.query(StationCalibrationProfile)
                .filter_by(station_id=station_id)
                .order_by(desc(StationCalibrationProfile.version)).first())

    def eligibility_reason(self, profile: StationCalibrationProfile) -> str:
        """Explain whether a profile is eligible for operational dimensions."""
        if not profile.active:
            return "Blocked: profile is inactive."
        if profile.validation_status != "VALID":
            return f"Blocked: software geometry status is {profile.validation_status}."
        if (profile.profile_status != "VERIFIED"
                or profile.physical_verification_status != "PASS"):
            return "Blocked: an independent physical reference check must PASS."
        station = self.session.get(InspectionStation, profile.station_id)
        if station is None or not station.active:
            return "Blocked: station is missing or inactive."
        if station.camera_id != profile.camera_id:
            return "Blocked: profile camera differs from the station's assigned camera."
        if not station.source_identifier or station.source_identifier != profile.source_identifier:
            return "Blocked: profile source differs from the station's configured capture source."
        return "Eligible: software geometry is valid, physical reference check passed, and station camera/source match."

    def record_verification(self, profile_id: int, result: str, details: str, verified_by: str = "",
                            *, reference_width_cm: float | None = None,
                            reference_height_cm: float | None = None,
                            measured_width_cm: float | None = None,
                            measured_height_cm: float | None = None,
                            threshold_cm: float | None = None) -> CalibrationVerificationEvent:
        status = str(result).upper()
        if status not in {"PASS", "FAIL"}:
            raise RepositoryError("Calibration verification result must be PASS or FAIL.", "invalid_verification_result")
        if not str(details or "").strip() or not str(verified_by or "").strip():
            raise RepositoryError("Verification requires an operator name and reference/check details.", "incomplete_verification")
        profile = self.session.get(StationCalibrationProfile, profile_id)
        if profile is None:
            raise RepositoryError("Calibration profile was not found.", "missing_calibration_profile")
        physical_values = (reference_width_cm, reference_height_cm, measured_width_cm, measured_height_cm)
        physical_check = all(value is not None for value in physical_values)
        if any(value is not None for value in physical_values) and not physical_check:
            raise RepositoryError("Physical verification requires both reference and measured width and height.", "incomplete_physical_verification")
        error = None
        verification_type = "OPERATOR_ACKNOWLEDGMENT"
        if physical_check:
            numbers = [float(value) for value in physical_values]
            threshold = float(threshold_cm) if threshold_cm is not None else 0.2
            if not all(math.isfinite(value) and value > 0 for value in numbers) or not math.isfinite(threshold) or threshold <= 0:
                raise RepositoryError("Physical reference dimensions and acceptance threshold must be positive finite values.", "invalid_physical_verification")
            error = max(abs(numbers[0] - numbers[2]), abs(numbers[1] - numbers[3]))
            status = "PASS" if error <= threshold else "FAIL"
            verification_type = "PHYSICAL_REFERENCE"
        else:
            threshold = None
            if status == "PASS":
                verification_type = "OPERATOR_ACKNOWLEDGMENT"
        if verification_type == "OPERATOR_ACKNOWLEDGMENT" and status == "PASS":
            # An acknowledgment is recorded, but it cannot assert physical accuracy.
            profile.physical_verification_status = "NOT_PHYSICALLY_VERIFIED"
        elif verification_type == "PHYSICAL_REFERENCE":
            profile.physical_verification_status = status
        profile.profile_status = ("VERIFIED" if verification_type == "PHYSICAL_REFERENCE" and status == "PASS"
                                  else ("INVALID" if status == "FAIL" else "UNVERIFIED"))
        profile.active = bool(status != "FAIL" and profile.validation_status == "VALID")
        event = CalibrationVerificationEvent(profile_id=profile_id, result=status,
                                             details=details.strip() or None,
                                             verified_by=verified_by.strip() or None,
                                             verification_type=verification_type,
                                             reference_width_cm=reference_width_cm,
                                             reference_height_cm=reference_height_cm,
                                             measured_width_cm=measured_width_cm,
                                             measured_height_cm=measured_height_cm,
                                             max_error_cm=error, threshold_cm=threshold)
        self.session.add(event)
        if status == "FAIL":
            profile.active = False
            profile.validation_status = "INVALID"
            profile.profile_status = "INVALID"
        self.session.flush()
        return event


class CameraRepository:
    def __init__(self, session: Session):
        self.session = session

    def create(
        self,
        name: str,
        source_type: str = "webcam",
        connection_details: str | None = None,
        enabled: bool = True,
    ) -> CameraSource:
        nm = name.strip()
        if not nm:
            raise RepositoryError("Camera name cannot be empty.", "empty_camera_name")
        # Sanitize credentials if present in connection_details
        sanitized = None
        if connection_details:
            sanitized = self._sanitize_connection_details(connection_details)

        existing = self.session.query(CameraSource).filter(CameraSource.name == nm).first()
        if existing:
            existing.source_type = source_type
            existing.connection_details = sanitized
            existing.enabled = enabled
            self.session.flush()
            return existing

        camera = CameraSource(
            name=nm,
            source_type=source_type,
            connection_details=sanitized,
            enabled=enabled,
        )
        self.session.add(camera)
        self.session.flush()
        return camera

    @staticmethod
    def _sanitize_connection_details(details: str) -> str:
        """Strip raw passwords/credentials before storing in the database."""
        # E.g. rtsp://user:password@host:port/path -> rtsp://user:***@host:port/path
        if "@" in details and "://" in details:
            parts = details.split("://", 1)
            scheme = parts[0]
            rest = parts[1]
            userinfo, hostinfo = rest.split("@", 1)
            if ":" in userinfo:
                username = userinfo.split(":", 1)[0]
                return f"{scheme}://{username}:***@{hostinfo}"
        return details

    def list(self, enabled_only: bool = False) -> list[CameraSource]:
        query = self.session.query(CameraSource).order_by(CameraSource.name)
        if enabled_only:
            query = query.filter(CameraSource.enabled.is_(True))
        return query.all()

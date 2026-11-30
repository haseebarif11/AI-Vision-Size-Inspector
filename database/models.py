"""SQLAlchemy ORM models for AI Vision Measurement & Size Inspection Platform."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from database.engine import Base


def utcnow() -> datetime:
    """Return timezone-aware current UTC datetime."""
    return datetime.now(timezone.utc)


class Product(Base):
    """Catalog product definition."""

    __tablename__ = "products"

    id = Column(Integer, primary_key=True, autoincrement=True)
    item_code = Column(String(64), unique=True, nullable=False, index=True)
    product_name = Column(String(128), nullable=False, index=True)
    category = Column(String(64), nullable=False, index=True, default="sportswear")
    description = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    variants = relationship("ProductVariant", back_populates="product", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Product(id={self.id}, code='{self.item_code}', name='{self.product_name}')>"


class ProductVariant(Base):
    """Product SKU variant (size and color)."""

    __tablename__ = "product_variants"

    id = Column(Integer, primary_key=True, autoincrement=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    size = Column(String(32), nullable=False, index=True)
    color = Column(String(32), nullable=True)
    SKU = Column(String(64), unique=True, nullable=False, index=True)
    active = Column(Boolean, nullable=False, default=True, index=True)
    reference_image_path = Column(String(256), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    product = relationship("Product", back_populates="variants")
    specifications = relationship("MeasurementSpecification", back_populates="product_variant", cascade="all, delete-orphan")
    inspections = relationship("Inspection", back_populates="product_variant")

    def __repr__(self) -> str:
        return f"<ProductVariant(id={self.id}, SKU='{self.SKU}', size='{self.size}')>"


class Customer(Base):
    """Customer or brand entity for customer-specific standards."""

    __tablename__ = "customers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(128), unique=True, nullable=False, index=True)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    specifications = relationship("MeasurementSpecification", back_populates="customer")

    def __repr__(self) -> str:
        return f"<Customer(id={self.id}, name='{self.name}')>"


class MeasurementSpecification(Base):
    """Standard size specification with revision history and approval status."""

    __tablename__ = "measurement_specifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    product_variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True)
    standard_name = Column(String(128), nullable=False)
    revision = Column(String(32), nullable=False, default="01")
    status = Column(String(32), nullable=False, default="DRAFT", index=True)  # DRAFT, APPROVED, ARCHIVED
    approved_by = Column(String(128), nullable=True)
    approval_date = Column(DateTime(timezone=True), nullable=True)
    effective_date = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    notes = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("product_variant_id", "customer_id", "standard_name", "revision", name="uq_spec_variant_customer_rev"),
    )

    product_variant = relationship("ProductVariant", back_populates="specifications")
    customer = relationship("Customer", back_populates="specifications")
    dimensions = relationship(
        "SpecificationDimension",
        back_populates="specification",
        cascade="all, delete-orphan",
        order_by="SpecificationDimension.id",
    )
    inspections = relationship("Inspection", back_populates="specification")
    garment_chart_entry = relationship("GarmentChartEntry", uselist=False, back_populates="specification")

    @property
    def is_approved(self) -> bool:
        return self.status == "APPROVED"

    def __repr__(self) -> str:
        return f"<MeasurementSpecification(id={self.id}, name='{self.standard_name}', rev='{self.revision}', status='{self.status}')>"


class SpecificationDimension(Base):
    """Individual dimension tolerance definition in a specification."""

    __tablename__ = "specification_dimensions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    specification_id = Column(Integer, ForeignKey("measurement_specifications.id", ondelete="CASCADE"), nullable=False, index=True)
    dimension_name = Column(String(64), nullable=False)
    target_cm = Column(Float, nullable=False)
    lower_tolerance_cm = Column(Float, nullable=False, default=1.0)
    upper_tolerance_cm = Column(Float, nullable=False, default=1.0)
    unit = Column(String(16), nullable=False, default="cm")
    required = Column(Boolean, nullable=False, default=True)
    measurement_method = Column(String(32), nullable=False, default="AUTO")
    notes = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("specification_id", "dimension_name", name="uq_spec_dimension"),
    )

    specification = relationship("MeasurementSpecification", back_populates="dimensions")

    @property
    def lower_limit_cm(self) -> float:
        return float(self.target_cm) - float(self.lower_tolerance_cm)

    @property
    def upper_limit_cm(self) -> float:
        return float(self.target_cm) + float(self.upper_tolerance_cm)

    @property
    def target_unit(self) -> str:
        from core.decision_engine import unit_for_dimension
        unit = unit_for_dimension(self.dimension_name, self.unit)
        return "cm2" if unit in {"cm2", "cm\ufffd"} else unit

    def __repr__(self) -> str:
        return f"<SpecificationDimension(name='{self.dimension_name}', target={self.target_cm}±({self.lower_tolerance_cm}/{self.upper_tolerance_cm}))>"


class CalibrationProfileRecord(Base):
    """Persisted calibration scale and homography profiles."""

    __tablename__ = "calibration_profiles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    camera_id = Column(String(64), nullable=True, index=True)
    method = Column(String(32), nullable=False)
    calibration_data_json = Column(Text, nullable=False)
    reference_dimensions_json = Column(Text, nullable=True)
    pixels_per_cm = Column(Float, nullable=True)
    validation_status = Column(String(32), nullable=False, default="VALID")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    inspections = relationship("Inspection", back_populates="calibration_profile")

    def __repr__(self) -> str:
        return f"<CalibrationProfileRecord(id={self.id}, method='{self.method}', status='{self.validation_status}')>"


class CameraSource(Base):
    """Configured video/camera sources. Credentials must never be stored raw in plain text."""

    __tablename__ = "camera_sources"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(64), unique=True, nullable=False, index=True)
    source_type = Column(String(32), nullable=False, default="webcam")  # webcam, video_file, rtsp, image_upload
    connection_details = Column(Text, nullable=True)  # Redacted/masked connection info
    enabled = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    def __repr__(self) -> str:
        return f"<CameraSource(id={self.id}, name='{self.name}', type='{self.source_type}')>"


class InspectionStation(Base):
    """Fixed inspection area and its assigned image source."""

    __tablename__ = "inspection_stations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    station_code = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    camera_id = Column(Integer, ForeignKey("camera_sources.id", ondelete="SET NULL"), nullable=True)
    source_identifier = Column(String(256), nullable=True)
    notes = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    camera = relationship("CameraSource")
    calibrations = relationship("StationCalibrationProfile", back_populates="station", cascade="all, delete-orphan")


class StationCalibrationProfile(Base):
    """Immutable profile with independent geometry and physical-eligibility states.

    validation_status describes software geometry validation. physical_verification_status
    records an independent known-reference check. active is an administrative lifecycle flag;
    inspection eligibility requires all three states to agree.
    """

    __tablename__ = "station_calibration_profiles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    station_id = Column(Integer, ForeignKey("inspection_stations.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    camera_id = Column(Integer, ForeignKey("camera_sources.id", ondelete="SET NULL"), nullable=True)
    source_identifier = Column(String(256), nullable=True)
    frame_width = Column(Integer, nullable=False)
    frame_height = Column(Integer, nullable=False)
    plane_width_cm = Column(Float, nullable=False)
    plane_height_cm = Column(Float, nullable=False)
    calibration_data_json = Column(Text, nullable=False)
    validation_status = Column(String(32), nullable=False)
    profile_status = Column(String(32), nullable=False, default="UNVERIFIED")
    validation_notes = Column(Text, nullable=True)
    physical_verification_status = Column(String(32), nullable=False, default="NOT_PHYSICALLY_VERIFIED")
    operator_notes = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    station = relationship("InspectionStation", back_populates="calibrations")
    camera = relationship("CameraSource")
    __table_args__ = (UniqueConstraint("station_id", "version", name="uq_station_calibration_version"),)


class CalibrationVerificationEvent(Base):
    """Append-only geometric, operator acknowledgment, or physical reference event."""

    __tablename__ = "calibration_verification_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    profile_id = Column(Integer, ForeignKey("station_calibration_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    result = Column(String(32), nullable=False)
    details = Column(Text, nullable=True)
    verified_by = Column(String(128), nullable=True)
    verification_type = Column(String(32), nullable=False, default="OPERATOR_ACKNOWLEDGMENT")
    reference_width_cm = Column(Float, nullable=True)
    reference_height_cm = Column(Float, nullable=True)
    measured_width_cm = Column(Float, nullable=True)
    measured_height_cm = Column(Float, nullable=True)
    max_error_cm = Column(Float, nullable=True)
    threshold_cm = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    profile = relationship("StationCalibrationProfile")


class Inspection(Base):
    """Complete inspection execution event."""

    __tablename__ = "inspections"

    id = Column(Integer, primary_key=True, autoincrement=True)
    inspection_number = Column(String(64), unique=True, nullable=False, index=True)
    inspection_session_id = Column(Integer, ForeignKey("inspection_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    product_variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="RESTRICT"), nullable=False, index=True)
    specification_id = Column(Integer, ForeignKey("measurement_specifications.id", ondelete="RESTRICT"), nullable=False, index=True)
    camera_id = Column(String(64), nullable=True)
    calibration_id = Column(Integer, ForeignKey("calibration_profiles.id", ondelete="SET NULL"), nullable=True)
    station_id = Column(Integer, ForeignKey("inspection_stations.id", ondelete="SET NULL"), nullable=True, index=True)
    station_calibration_profile_id = Column(Integer, ForeignKey("station_calibration_profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    batch_number = Column(String(64), nullable=True, index=True)
    production_order = Column(String(64), nullable=True)
    work_order = Column(String(64), nullable=True)
    production_line = Column(String(64), nullable=True)
    operator_name = Column(String(64), nullable=False, default="Operator")
    inspection_datetime = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    overall_status = Column(String(32), nullable=False, index=True)  # PASS, FAIL, INCOMPLETE
    compliance_score = Column(Float, nullable=True)  # Arithmetic compliance % of evaluated required dimensions
    original_image_path = Column(String(256), nullable=True)
    annotated_image_path = Column(String(256), nullable=True)
    comments = Column(Text, nullable=True)
    source_type = Column(String(32), nullable=False, default="unknown")
    captured_at = Column(DateTime(timezone=True), nullable=True)
    processing_seconds = Column(Float, nullable=True)
    quality_notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    product_variant = relationship("ProductVariant", back_populates="inspections")
    specification = relationship("MeasurementSpecification", back_populates="inspections")
    calibration_profile = relationship("CalibrationProfileRecord", back_populates="inspections")
    station = relationship("InspectionStation")
    station_calibration_profile = relationship("StationCalibrationProfile")
    garment_evidence = relationship("GarmentInspectionEvidence", uselist=False, cascade="all, delete-orphan")
    inspection_session = relationship("InspectionSession", back_populates="inspections")
    measurements = relationship(
        "InspectionMeasurement",
        back_populates="inspection",
        cascade="all, delete-orphan",
        order_by="InspectionMeasurement.id",
    )

    def __repr__(self) -> str:
        return f"<Inspection(id={self.id}, number='{self.inspection_number}', status='{self.overall_status}')>"


class InspectionMeasurement(Base):
    """Individual dimension result captured during an inspection."""

    __tablename__ = "inspection_measurements"

    id = Column(Integer, primary_key=True, autoincrement=True)
    inspection_id = Column(Integer, ForeignKey("inspections.id", ondelete="CASCADE"), nullable=False, index=True)
    dimension_name = Column(String(64), nullable=False)
    expected_cm = Column(Float, nullable=False)
    actual_cm = Column(Float, nullable=True)  # None if unavailable
    lower_limit_cm = Column(Float, nullable=False)
    upper_limit_cm = Column(Float, nullable=False)
    signed_deviation_cm = Column(Float, nullable=True)
    absolute_deviation_cm = Column(Float, nullable=True)
    status = Column(String(32), nullable=False)  # PASS, FAIL, UNAVAILABLE
    measurement_source = Column(String(32), nullable=False, default="AUTO")
    quality_notes = Column(Text, nullable=True)
    unit = Column(String(16), nullable=False, default="cm")

    inspection = relationship("Inspection", back_populates="measurements")

    def __repr__(self) -> str:
        return (
            f"<InspectionMeasurement(name='{self.dimension_name}', "
            f"actual={self.actual_cm}, expected={self.expected_cm}, status='{self.status}')>"
        )


class GarmentChart(Base):
    __tablename__ = "garment_charts"
    __table_args__ = (UniqueConstraint("product_id", "code", "version"),)

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    code = Column(String(64), nullable=False)
    version = Column(String(32), nullable=False)
    category = Column(String(16), nullable=False, index=True)
    effective_date = Column(Date, nullable=False)
    approved_by = Column(String(128), nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    protocol = Column(JSON, nullable=False)
    metadata_snapshot = Column(JSON, nullable=False)

    product = relationship("Product")
    entries = relationship("GarmentChartEntry", order_by="GarmentChartEntry.id")


class GarmentChartEntry(Base):
    __tablename__ = "garment_chart_entries"
    __table_args__ = (UniqueConstraint("chart_id", "size"),)

    id = Column(Integer, primary_key=True)
    chart_id = Column(Integer, ForeignKey("garment_charts.id", ondelete="RESTRICT"), nullable=False)
    specification_id = Column(Integer, ForeignKey("measurement_specifications.id", ondelete="RESTRICT"),
                              unique=True, nullable=False)
    size = Column(String(32), nullable=False)
    sku = Column(String(64), nullable=False)

    specification = relationship("MeasurementSpecification", back_populates="garment_chart_entry")


class GarmentInspectionEvidence(Base):
    __tablename__ = "garment_inspection_evidence"

    inspection_id = Column(Integer, ForeignKey("inspections.id", ondelete="CASCADE"), primary_key=True)
    chart_id = Column(Integer, ForeignKey("garment_charts.id", ondelete="RESTRICT"), nullable=False)
    category = Column(String(16), nullable=False, index=True)
    declared_size = Column(String(32), nullable=False)
    suggested_size = Column(String(32), nullable=True)
    match_status = Column(String(32), nullable=False)
    snapshot = Column(JSON, nullable=False)


class InspectionSession(Base):
    """Durable sequential garment inspection session and its active approved chart."""
    __tablename__ = "inspection_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_key = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=True)
    batch_number = Column(String(64), nullable=True, index=True)
    operator_name = Column(String(64), nullable=True)
    notes = Column(Text, nullable=True)
    demo_pixels_per_cm = Column(Float, nullable=True)
    active_chart_id = Column(Integer, ForeignKey("garment_charts.id", ondelete="RESTRICT"), nullable=False)
    status = Column(String(16), nullable=False, default="ACTIVE", index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    active_chart = relationship("GarmentChart")
    inspections = relationship("Inspection", back_populates="inspection_session", order_by="Inspection.inspection_datetime")


class AccuracySample(Base):
    """Operator-provided physical reference and vision prediction pair."""

    __tablename__ = "accuracy_samples"

    id = Column(Integer, primary_key=True, autoincrement=True)
    object_category = Column(String(64), nullable=False)
    dimension_name = Column(String(64), nullable=False)
    actual_cm = Column(Float, nullable=False)
    predicted_cm = Column(Float, nullable=False)
    signed_error_cm = Column(Float, nullable=True)
    absolute_error_cm = Column(Float, nullable=False)
    percentage_error = Column(Float, nullable=False)
    lighting_condition = Column(String(64), nullable=True)
    camera_source = Column(String(128), nullable=True)
    calibration_method = Column(String(32), nullable=True)
    camera_distance_cm = Column(Float, nullable=True)
    camera_angle_deg = Column(Float, nullable=True)
    resolution = Column(String(32), nullable=True)
    landmark_method = Column(String(32), nullable=True)
    measurement_source = Column(String(16), nullable=False, default="AUTO")
    station_calibration_profile_id = Column(Integer, ForeignKey("station_calibration_profiles.id", ondelete="SET NULL"), nullable=True)
    trial_group = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class ShapeReference(Base):
    """Reference artwork associated with a product variant."""

    __tablename__ = "shape_references"

    id = Column(Integer, primary_key=True, autoincrement=True)
    product_variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False, index=True)
    image_path = Column(String(256), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class ShapeComparisonRecord(Base):
    """Registered silhouette comparison result, distinct from dimensional QC."""

    __tablename__ = "shape_comparisons"

    id = Column(Integer, primary_key=True, autoincrement=True)
    product_variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False, index=True)
    reference_image_path = Column(String(256), nullable=False)
    actual_image_path = Column(String(256), nullable=False)
    difference_image_path = Column(String(256), nullable=False)
    iou = Column(Float, nullable=False)
    mean_contour_distance_px = Column(Float, nullable=False)
    length_ratio = Column(Float, nullable=False)
    width_ratio = Column(Float, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

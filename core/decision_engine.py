"""Tolerance comparison and quality-control decision engine.

Evaluates measured physical dimensions against approved specifications
with exact tolerance limits, signed deviations, pass/fail decisions,
and documented compliance scoring.
"""

from __future__ import annotations

import re
import math
from dataclasses import dataclass, field
from typing import Any

from database.models import SpecificationDimension


COMPLIANCE_SCORE_DEFINITION = (
    "Compliance Score (%) = (number of PASS required dimensions / total number of required dimensions) * 100. "
    "Required dimensions marked UNAVAILABLE remain in the denominator and contribute zero; optional dimensions are excluded. "
    "If there are no required dimensions, the score is 0. "
    "This is a strict engineering tolerance metric, not an AI confidence or statistical probability."
)

AREA_UNITS = {"cm2", "cm\u00b2", "cm\ufffd"}


def unit_for_dimension(name: str, declared_unit: str | None = None) -> str:
    """Return canonical unit using explicit unit or a known area identifier."""
    unit = (declared_unit or "").strip().lower()
    key = normalize_dimension_name(name)
    return "cm2" if unit in AREA_UNITS or key in {"area", "area_cm2", "planar_area", "surface_area"} else "cm"


@dataclass
class DimensionDecision:
    dimension_name: str
    target_cm: float
    lower_tolerance_cm: float
    upper_tolerance_cm: float
    lower_limit_cm: float
    upper_limit_cm: float
    actual_cm: float | None
    signed_deviation_cm: float | None
    absolute_deviation_cm: float | None
    status: str  # "PASS", "FAIL", "UNAVAILABLE"
    required: bool
    measurement_source: str
    quality_notes: str = ""
    unit: str = "cm"

    @property
    def display_unit(self) -> str:
        return "cm²" if self.unit == "cm2" else self.unit

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimension_name": self.dimension_name,
            "target_cm": self.target_cm,
            "lower_tolerance_cm": self.lower_tolerance_cm,
            "upper_tolerance_cm": self.upper_tolerance_cm,
            "lower_limit_cm": self.lower_limit_cm,
            "upper_limit_cm": self.upper_limit_cm,
            "actual_cm": self.actual_cm,
            "signed_deviation_cm": self.signed_deviation_cm,
            "absolute_deviation_cm": self.absolute_deviation_cm,
            "status": self.status,
            "required": self.required,
            "measurement_source": self.measurement_source,
            "quality_notes": self.quality_notes,
            "unit": self.unit,
        }


@dataclass
class InspectionDecision:
    overall_status: str  # "PASS", "FAIL", "INCOMPLETE"
    calibrated: bool
    compliance_score: float
    compliance_definition: str = COMPLIANCE_SCORE_DEFINITION
    dimensions: list[DimensionDecision] = field(default_factory=list)
    failure_reasons: list[str] = field(default_factory=list)
    incomplete_reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def passed_count(self) -> int:
        return sum(1 for d in self.dimensions if d.status == "PASS")

    @property
    def failed_count(self) -> int:
        return sum(1 for d in self.dimensions if d.status == "FAIL")

    @property
    def unavailable_count(self) -> int:
        return sum(1 for d in self.dimensions if d.status == "UNAVAILABLE")


def normalize_dimension_name(name: str) -> str:
    """Normalize string for consistent dimension matching."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower())
    return cleaned.strip("_")


def match_dimension_key(spec_name: str, available_keys: list[str]) -> str | None:
    """Match only explicit identifiers and documented aliases for legacy specifications."""
    norm_spec = normalize_dimension_name(spec_name)
    aliases: dict[str, list[str]] = {
        "chest": ["chest", "chest_width"],
        "chest_width": ["chest_width", "chest"],
        "body_length": ["body_length", "overall_length", "rotated_length", "length"],
        "length": ["body_length", "overall_length", "rotated_length", "length"],
        "sleeve": ["sleeve_length", "sleeve_length_left", "sleeve_length_right", "sleeve"],
        "sleeve_length": ["sleeve_length", "sleeve_length_left", "sleeve_length_right", "sleeve"],
        "shoulder": ["shoulder_width", "shoulder"],
        "shoulder_width": ["shoulder_width", "shoulder"],
        "neck": ["neck"],
        "neck_circumference": ["neck", "neck_circumference"],
        "waist": ["waist"],
        "waist_circumference": ["waist", "waist_circumference"],
        "overall_length": ["overall_length", "rotated_length"],
        "overall_width": ["overall_width", "rotated_width"],
        "width": ["overall_width", "rotated_width", "axis_width", "width"],
        "diameter": ["equivalent_diameter", "diameter"],
        "perimeter": ["perimeter"],
        "area": ["area", "area_cm2", "area_cm\ufffd", "planar_area"],
        "area_cm2": ["area", "area_cm2", "area_cm\ufffd", "planar_area"],
        "planar_area": ["area", "area_cm2", "planar_area"],
    }

    # Alias match
    candidates = aliases.get(norm_spec, [])
    if norm_spec in {"area", "area_cm2", "planar_area"}:
        candidates = ["area", "area_cm2", "planar_area"]
    if not candidates:
        candidates = [norm_spec]
    for cand in candidates:
        for key in available_keys:
            if normalize_dimension_name(key) == cand:
                return key

    return None


def evaluate_dimension(
    dimension_name: str,
    target_cm: float,
    lower_tolerance_cm: float,
    upper_tolerance_cm: float,
    actual_cm: float | None,
    required: bool = True,
    measurement_source: str = "AUTO",
    calibrated: bool = True,
    unit: str = "cm",
) -> DimensionDecision:
    """Evaluate a single dimension against defined tolerances."""
    target = float(target_cm)
    lower_tol = float(lower_tolerance_cm)
    upper_tol = float(upper_tolerance_cm)
    if not math.isfinite(target) or target <= 0:
        raise ValueError("Target must be a positive finite number.")
    if not math.isfinite(lower_tol) or not math.isfinite(upper_tol) or lower_tol < 0 or upper_tol < 0:
        raise ValueError("Tolerances must be finite and non-negative.")
    lower_limit = target - lower_tol
    upper_limit = target + upper_tol
    canonical_unit = unit_for_dimension(dimension_name, unit)

    if not calibrated or actual_cm is None or not math.isfinite(float(actual_cm)):
        status = "UNAVAILABLE"
        quality_notes = (
            "Calibration missing or invalid. Dimensional verification refused."
            if not calibrated
            else "Measurement landmark unavailable from silhouette."
        )
        return DimensionDecision(
            dimension_name=dimension_name,
            target_cm=target,
            lower_tolerance_cm=lower_tol,
            upper_tolerance_cm=upper_tol,
            lower_limit_cm=lower_limit,
            upper_limit_cm=upper_limit,
            actual_cm=None,
            signed_deviation_cm=None,
            absolute_deviation_cm=None,
            status=status,
            required=required,
            measurement_source="UNAVAILABLE" if not calibrated else measurement_source,
            quality_notes=quality_notes,
            unit=canonical_unit,
        )

    # Keep decision inputs at full precision. Display layers may format these
    # values, but display rounding must not move an out-of-tolerance value
    # across an inclusive limit.
    actual = float(actual_cm)
    signed_deviation = actual - target
    absolute_deviation = abs(signed_deviation)

    # Tolerances are inclusive: lower_limit <= actual <= upper_limit.
    if lower_limit <= actual <= upper_limit:
        status = "PASS"
        quality_notes = f"Within tolerance ({lower_limit:.2f} to {upper_limit:.2f} {canonical_unit})"
    else:
        status = "FAIL"
        if actual < lower_limit:
            below_by = lower_limit - actual
            quality_notes = (
                f"Below lower tolerance by {below_by:.2f} {canonical_unit} "
                f"(min {lower_limit:.2f} {canonical_unit})"
            )
        else:
            above_by = actual - upper_limit
            quality_notes = (
                f"Exceeds upper tolerance by {above_by:.2f} {canonical_unit} "
                f"(max {upper_limit:.2f} {canonical_unit})"
            )

    return DimensionDecision(
        dimension_name=dimension_name,
        target_cm=target,
        lower_tolerance_cm=lower_tol,
        upper_tolerance_cm=upper_tol,
        lower_limit_cm=lower_limit,
        upper_limit_cm=upper_limit,
        actual_cm=actual,
        signed_deviation_cm=signed_deviation,
        absolute_deviation_cm=absolute_deviation,
        status=status,
        required=required,
        measurement_source=measurement_source,
        quality_notes=quality_notes,
        unit=canonical_unit,
    )


def evaluate_inspection(
    dimensions: list[SpecificationDimension],
    actual_measurements: dict[str, float | None],
    calibrated: bool = True,
    measurement_sources: dict[str, str] | None = None,
    *,
    exact_names: bool = False,
) -> InspectionDecision:
    """Evaluate full set of dimensions against the specification."""
    sources = measurement_sources or {}
    evaluated_dims: list[DimensionDecision] = []
    failure_reasons: list[str] = []
    incomplete_reasons: list[str] = []
    notes: list[str] = []

    available_keys = list(actual_measurements.keys())

    for dim in dimensions:
        spec_unit = unit_for_dimension(dim.dimension_name, getattr(dim, "unit", "cm"))
        matched_key = dim.dimension_name if exact_names else match_dimension_key(dim.dimension_name, available_keys)
        actual_val = actual_measurements.get(matched_key) if matched_key else None
        if matched_key is not None and unit_for_dimension(matched_key) != spec_unit:
            actual_val = None
        source = sources.get(matched_key or "", dim.measurement_method or "AUTO")

        decision = evaluate_dimension(
            dimension_name=dim.dimension_name,
            target_cm=dim.target_cm,
            lower_tolerance_cm=dim.lower_tolerance_cm,
            upper_tolerance_cm=dim.upper_tolerance_cm,
            actual_cm=actual_val,
            required=dim.required,
            measurement_source=source,
            calibrated=calibrated,
            unit=spec_unit,
        )
        evaluated_dims.append(decision)

        if decision.status == "FAIL":
            reason = (
                f"{dim.dimension_name}: actual {decision.actual_cm} {decision.unit} vs "
                f"target {dim.target_cm}±({dim.lower_tolerance_cm}/{dim.upper_tolerance_cm}) {decision.unit} "
                f"(deviation {decision.signed_deviation_cm:+.2f} {decision.unit})"
            )
            failure_reasons.append(reason)
        elif decision.status == "UNAVAILABLE":
            if dim.required:
                incomplete_reasons.append(f"Required dimension '{dim.dimension_name}' is unavailable.")
            else:
                notes.append(f"Optional dimension '{dim.dimension_name}' is unavailable and was not evaluated.")

    # Overall Status Determination
    # Rule 1: If calibration is invalid, do not issue a valid dimensional PASS.
    # Rule 2: Overall PASS only if every required dimension is valid and PASS.
    # Rule 3: Overall FAIL if at least one valid required measurement is outside tolerance.
    # Rule 4: Overall INCOMPLETE if required measurements are unavailable and there is no established FAIL.

    required_dims = [d for d in evaluated_dims if d.required]
    has_required_fail = any(d.status == "FAIL" for d in required_dims)
    has_required_unavailable = any(d.status == "UNAVAILABLE" for d in required_dims)

    if not calibrated:
        notes.append("System uncalibrated. Dimensional PASS cannot be issued.")
        if has_required_fail:
            overall_status = "FAIL"
        else:
            overall_status = "INCOMPLETE"
    elif has_required_fail:
        overall_status = "FAIL"
    elif has_required_unavailable:
        overall_status = "INCOMPLETE"
    else:
        # Every required dimension is evaluated and passed
        overall_status = "PASS"

    # Compliance score calculation
    evaluated_required = [d for d in required_dims if d.status != "UNAVAILABLE"]
    if evaluated_required:
        passed_required = sum(1 for d in evaluated_required if d.status == "PASS")
        compliance_score = round((passed_required / len(required_dims)) * 100.0, 1) if required_dims else 0.0
    else:
        compliance_score = 0.0

    return InspectionDecision(
        overall_status=overall_status,
        calibrated=calibrated,
        compliance_score=compliance_score,
        compliance_definition=COMPLIANCE_SCORE_DEFINITION,
        dimensions=evaluated_dims,
        failure_reasons=failure_reasons,
        incomplete_reasons=incomplete_reasons,
        notes=notes,
    )

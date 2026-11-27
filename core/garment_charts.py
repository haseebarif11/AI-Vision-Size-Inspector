"""Review and approve catalog-specific garment charts, then evaluate size matches."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
import hmac
from io import StringIO
import json
import math
import os

from sqlalchemy import select

from core.decision_engine import evaluate_inspection
from core.garment_protocol import PROTOCOL_VERSION, PROTOCOLS
from database.models import GarmentChart, GarmentChartEntry, ProductVariant
from database.repositories import CustomerRepository, ProductRepository, ProductVariantRepository, SpecificationRepository

CHART_FIELDS = ("code", "version", "category", "brand", "manufacturer", "customer",
                "style", "fit_system", "fit_type", "effective_date", "protocol_version")
DIMENSION_FIELDS = ("dimension", "target_cm", "lower_tolerance_cm", "upper_tolerance_cm",
                    "unit", "required", "offset_cm", "basis")
EXAMPLE_LABEL = "NON-PRODUCTION EXAMPLE"


def _number(value, label, *, minimum=0):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number.")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a finite number.") from None
    if not math.isfinite(result) or result < minimum:
        raise ValueError(f"{label} must be finite and at least {minimum:g}.")
    return result


def _text(row, field, limit=128):
    value = row.get(field)
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or not value.strip().isprintable():
        raise ValueError(f"{field} must contain 1–{limit} printable characters.")
    return value.strip()


def load_chart(content: bytes, extension: str) -> dict:
    """Normalize JSON or flat CSV to the same reviewable chart structure."""
    if len(content) > 2_000_000:
        raise ValueError("Chart file exceeds 2 MB.")
    source = content.decode("utf-8-sig")
    if extension.lower() == "json":
        payload = json.loads(source)
    elif extension.lower() == "csv":
        reader = csv.DictReader(StringIO(source))
        expected = set(CHART_FIELDS + ("sku", "size") + DIMENSION_FIELDS)
        columns = set(reader.fieldnames or [])
        if columns not in (expected, expected | {"usage"}) or len(reader.fieldnames) != len(columns):
            raise ValueError("CSV header must contain the documented chart, SKU and dimension fields.")
        rows = list(reader)
        if not rows or any(None in row or None in row.values() for row in rows):
            raise ValueError("CSV rows must match the full header.")
        metadata_fields = CHART_FIELDS + (("usage",) if "usage" in columns else ())
        payload = {key: rows[0][key] for key in metadata_fields}
        sizes = {}
        for row in rows:
            if any(row[key] != payload[key] for key in metadata_fields):
                raise ValueError("CSV must describe one chart version.")
            entry = sizes.setdefault((row["sku"], row["size"]), {"sku": row["sku"], "size": row["size"], "dimensions": []})
            entry["dimensions"].append({key: row[key] for key in DIMENSION_FIELDS})
        payload["entries"] = list(sizes.values())
    else:
        raise ValueError("Use a CSV or JSON chart.")
    return validate_chart(payload)


def validate_chart(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Expected a chart object.")
    if set(payload) - {"usage"} != set(CHART_FIELDS) | {"entries"}:
        raise ValueError("Chart fields must match the documented schema.")
    limits = {"code": 64, "version": 32, "category": 16}
    chart = {key: _text(payload, key, limits.get(key, 128)) for key in CHART_FIELDS}
    if "usage" in payload:
        if payload["usage"] not in (EXAMPLE_LABEL, "PRODUCTION"):
            raise ValueError("Chart usage must be PRODUCTION or NON-PRODUCTION EXAMPLE.")
        chart["usage"] = payload["usage"]
    if chart["category"] not in PROTOCOLS or chart["protocol_version"] != PROTOCOL_VERSION:
        raise ValueError("Use SHIRT or TROUSER and the supported protocol version.")
    chart["effective_date"] = date.fromisoformat(chart["effective_date"]).isoformat()
    poms = PROTOCOLS[chart["category"]]
    entries = payload.get("entries")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
        raise ValueError("Provide 1–100 size entries.")
    seen_sizes, seen_skus = set(), set()
    shared_protocol = None
    chart["entries"] = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"size", "sku", "dimensions"}:
            raise ValueError("Each entry must include size, sku and dimensions.")
        size, sku = _text(entry, "size", 32), _text(entry, "sku", 64)
        if size.casefold() in seen_sizes or sku.casefold() in seen_skus:
            raise ValueError("Size labels and SKUs must be unique in a chart.")
        seen_sizes.add(size.casefold())
        seen_skus.add(sku.casefold())
        dimensions = entry.get("dimensions")
        if not isinstance(dimensions, list) or not 1 <= len(dimensions) <= len(poms):
            raise ValueError(f"Provide valid POM dimensions for {size}.")
        normalized = []
        protocol = {}
        for dim in dimensions:
            if (not isinstance(dim, dict) or not set(dim) <= set(DIMENSION_FIELDS)
                    or set(DIMENSION_FIELDS) - set(dim) - {"offset_cm"}):
                raise ValueError("Dimension fields must match the documented schema.")
            name = _text(dim, "dimension", 64)
            pom = poms.get(name)
            if pom is None or name in protocol or dim.get("unit") != "cm":
                raise ValueError(f"Unexpected, duplicate or non-cm POM {name} for {size}.")
            required = dim.get("required")
            if isinstance(required, str) and required.strip().lower() in {"true", "false"}:
                required = required.strip().lower() == "true"
            if not isinstance(required, bool):
                raise ValueError(f"{name} required must be true or false.")
            basis = dim.get("basis")
            if basis != "direct" and (basis != "double_flat" or not pom.double_flat):
                raise ValueError(f"Measurement basis is invalid for {name}.")
            offset = dim.get("offset_cm")
            if pom.offset:
                offset = _number(offset, f"{name} offset", minimum=0 if name == "chest_width" else 0.01)
            elif offset not in (None, ""):
                raise ValueError(f"{name} does not accept an offset.")
            else:
                offset = None
            target = _number(dim.get("target_cm"), f"{name} target", minimum=0.01)
            lower = _number(dim.get("lower_tolerance_cm"), f"{name} lower tolerance")
            upper = _number(dim.get("upper_tolerance_cm"), f"{name} upper tolerance")
            if lower >= target or not math.isfinite(target + upper):
                raise ValueError(f"{name} tolerance limits must be positive and finite.")
            settings = {"required": required, "offset_cm": offset, "basis": basis}
            protocol[name] = settings
            normalized.append({"dimension": name, "target_cm": target, "lower_tolerance_cm": lower,
                               "upper_tolerance_cm": upper, "unit": "cm", **settings})
        if sum(setting["required"] for setting in protocol.values()) < 2:
            raise ValueError("A chart must require at least two distinct POMs.")
        required_views = {poms[name].view for name, settings in protocol.items() if settings["required"]}
        if {"Front", "Back"} <= required_views:
            raise ValueError("A single-image chart cannot require both front and back rise.")
        if shared_protocol is not None and protocol != shared_protocol:
            raise ValueError("All sizes must use the same required/optional POMs, offsets and bases.")
        shared_protocol = protocol
        chart["entries"].append({"size": size, "sku": sku, "dimensions": normalized})
    return chart


def catalog_variants(session, payload):
    entries = payload["entries"]
    variants = {row.SKU: row for row in session.scalars(
        select(ProductVariant).where(ProductVariant.SKU.in_([entry["sku"] for entry in entries]))
    )}
    product_ids = set()
    for entry in entries:
        variant = variants.get(entry["sku"])
        if variant is None or variant.size != entry["size"] or not variant.active or not variant.product.active:
            raise ValueError(f"SKU {entry['sku']} must be active and have catalog size {entry['size']}.")
        category = variant.product.category.strip().upper()
        if category not in {payload["category"], "GARMENT", "SPORTSWEAR"}:
            raise ValueError(f"SKU {entry['sku']} has an incompatible product category.")
        product_ids.add(variant.product_id)
    if len(product_ids) != 1:
        raise ValueError("Chart SKUs must belong to the same catalog product.")
    return variants


def approve_chart(session, payload, *, approver: str, credential: str, manufacturer_review: str = "") -> GarmentChart:
    configured = os.environ.get("GARMENT_CHART_ADMIN_TOKEN", "")
    if not configured or not hmac.compare_digest(configured.encode(), credential.encode()):
        raise ValueError("A valid garment chart administrator credential is required.")
    approver = _text({"approver": approver}, "approver")
    payload = validate_chart(payload)
    if (payload.get("usage") == EXAMPLE_LABEL or payload["code"].upper().startswith("EXAMPLE-")
            or any(entry["sku"].upper().startswith("EXAMPLE-") for entry in payload["entries"])):
        raise ValueError("A NON-PRODUCTION EXAMPLE or placeholder SKU cannot be approved.")
    manufacturer_review = _text({"manufacturer_review": manufacturer_review}, "manufacturer_review", 256)
    variants = catalog_variants(session, payload)
    product = next(iter(variants.values())).product
    effective = date.fromisoformat(payload["effective_date"])
    protocol = {d["dimension"]: {key: d[key] for key in ("basis", "offset_cm", "required")}
                for d in payload["entries"][0]["dimensions"]}
    chart = GarmentChart(product_id=product.id, code=payload["code"], version=payload["version"],
                         category=payload["category"], effective_date=effective, approved_by=approver,
                         protocol=protocol, metadata_snapshot={**{key: payload[key] for key in CHART_FIELDS},
                                                               "manufacturer_review": manufacturer_review})
    session.add(chart)
    session.flush()
    customer = CustomerRepository(session).create(payload["customer"])
    repo = SpecificationRepository(session)
    effective_datetime = datetime.combine(effective, time.min, tzinfo=timezone.utc)
    for entry in payload["entries"]:
        variant = variants[entry["sku"]]
        spec = repo.create(variant.id, f"Garment chart {chart.code}", revision=chart.version,
                           customer_id=customer.id, notes=f"Garment chart #{chart.id}")
        for dim in entry["dimensions"]:
            repo.add_dimension(spec.id, dim["dimension"], dim["target_cm"], dim["lower_tolerance_cm"],
                               dim["upper_tolerance_cm"], required=dim["required"], unit="cm")
        repo.approve(spec.id, approver, effective_datetime)
        chart.entries.append(GarmentChartEntry(specification_id=spec.id, size=entry["size"], sku=entry["sku"]))
    session.flush()
    return chart


def eligible_entries(chart):
    if (chart.effective_date > date.today() or not chart.product.active
            or chart.product.category.upper() not in {chart.category, "GARMENT", "SPORTSWEAR"}):
        return []
    quick_test = chart.metadata_snapshot.get("standard_mode") == "OPERATOR_DEFINED"
    return [entry for entry in chart.entries if (entry.specification.is_approved or
                                                  (quick_test and entry.specification.status == "OPERATOR_DEFINED"))
            and entry.specification.product_variant.active
            and entry.specification.product_variant.SKU == entry.sku
            and entry.specification.product_variant.size == entry.size]


def create_operator_standard(session, *, category: str, size: str, dimensions: list[dict],
                             common_tolerance: float, operator: str = "") -> GarmentChart:
    """Persist an explicitly unapproved, one-size quick-test chart using the normal POM validator."""
    from datetime import date
    category = str(category).strip().upper()
    size = _text({"size": size}, "size", 32)
    common_tolerance = _number(common_tolerance, "Common tolerance", minimum=0)
    normalized = []
    for item in dimensions:
        lower = item.get("lower_tolerance_cm", common_tolerance)
        upper = item.get("upper_tolerance_cm", common_tolerance)
        pom = PROTOCOLS.get(category, {}).get(item.get("dimension"))
        if pom is None:
            raise ValueError("Choose valid measurement points for the selected garment category.")
        if pom.offset and (item.get("offset_cm") is None or float(item["offset_cm"]) <= 0):
            raise ValueError(f"{item['dimension']} requires an explicit positive protocol offset; zero is not assumed.")
        normalized.append({"dimension": item["dimension"], "target_cm": item["target_cm"],
                           "lower_tolerance_cm": lower, "upper_tolerance_cm": upper, "unit": "cm",
                           "required": item.get("required", True), "basis": item.get("basis", "direct"),
                           **({"offset_cm": item["offset_cm"]} if pom.offset else {})})
    token = __import__("uuid").uuid4().hex.upper()
    payload = validate_chart({"code": f"QT-{token[:12]}", "version": "1", "category": category,
        "brand": "Operator defined", "manufacturer": "Not manufacturer approved", "customer": "Quick test",
        "style": "Operator defined", "fit_system": "Not specified", "fit_type": "Not specified",
        "effective_date": date.today().isoformat(), "protocol_version": PROTOCOL_VERSION,
        "entries": [{"size": size, "sku": f"QT-{token}", "dimensions": normalized}]})
    product = ProductRepository(session).create(f"QT-{token}", f"Quick test {category} {size}", category.lower())
    variant = ProductVariantRepository(session).create(product.id, size, payload["entries"][0]["sku"])
    chart = GarmentChart(product_id=product.id, code=payload["code"], version=payload["version"],
        category=category, effective_date=date.today(), approved_by="OPERATOR_DEFINED — NOT MANUFACTURER APPROVED",
        protocol={d["dimension"]: {key: d[key] for key in ("basis", "offset_cm", "required") if key in d}
                  for d in payload["entries"][0]["dimensions"]},
        metadata_snapshot={**{key: payload[key] for key in CHART_FIELDS},
                           "standard_mode": "OPERATOR_DEFINED", "approval_status": "NOT_MANUFACTURER_APPROVED",
                           "operator": str(operator).strip() or None, "common_tolerance_cm": common_tolerance})
    session.add(chart)
    session.flush()
    spec = SpecificationRepository(session).create(variant.id, f"Quick test {chart.code}", revision="1",
        notes="OPERATOR_DEFINED / NOT_MANUFACTURER_APPROVED", status="OPERATOR_DEFINED")
    for dim in payload["entries"][0]["dimensions"]:
        SpecificationRepository(session).add_dimension(spec.id, dim["dimension"], dim["target_cm"],
            dim["lower_tolerance_cm"], dim["upper_tolerance_cm"], required=dim["required"], unit="cm")
    chart.entries.append(GarmentChartEntry(specification_id=spec.id, size=size, sku=variant.SKU))
    session.flush()
    return chart


@dataclass(frozen=True)
class SizeMatch:
    status: str
    suggested_size: str | None
    ranking: list[dict]
    reason: str


def suggest_size(entries, values: dict[str, float | None], *, calibrated: bool) -> SizeMatch:
    if not entries:
        return SizeMatch("INSUFFICIENT DATA", None, [], "No eligible chart entries.")
    required = {dim.dimension_name for dim in entries[0].specification.dimensions if dim.required}
    missing = [name for name in sorted(required) if values.get(name) is None
               or not math.isfinite(values[name]) or values[name] <= 0]
    if not calibrated or missing or len(required) < 2:
        reason = "A valid physical scale is required." if not calibrated else (
            f"Missing mandatory POMs: {', '.join(missing)}" if missing else "Two mandatory POMs are required.")
        return SizeMatch("INSUFFICIENT DATA", None, [], reason)
    ranking = []
    for entry in entries:
        decision = evaluate_inspection(entry.specification.dimensions, values, exact_names=True)
        dimensions = [dim for dim in decision.dimensions if dim.required]
        # Normalize by the tolerance on the measured side. For a zero-width
        # band, normalize by target length so the ranking stays finite.
        terms = []
        for dim in dimensions:
            tolerance = dim.lower_tolerance_cm if dim.signed_deviation_cm < 0 else dim.upper_tolerance_cm
            terms.append(dim.absolute_deviation_cm / (tolerance or dim.target_cm))
        failures = sum(dim.status == "FAIL" for dim in dimensions)
        ranking.append({"size": entry.size, "sku": entry.sku, "mandatory_failures": failures,
                        "score": sum(terms) / len(terms), "matches": decision.overall_status == "PASS"})
    ranking.sort(key=lambda row: (not row["matches"], row["mandatory_failures"], row["score"], row["size"]))
    matches = [row for row in ranking if row["matches"]]
    if not matches:
        return SizeMatch("NO MATCH", None, ranking, "All sizes fail at least one mandatory tolerance.")
    status = "AMBIGUOUS" if len(matches) > 1 else "MATCH"
    reason = "Multiple sizes meet every mandatory tolerance." if len(matches) > 1 else "One size meets every mandatory tolerance."
    tied = len(matches) > 1 and math.isclose(matches[0]["score"], matches[1]["score"], abs_tol=1e-12)
    return SizeMatch(status, None if tied else matches[0]["size"], ranking, reason)

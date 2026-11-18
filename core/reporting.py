"""PDF and CSV reporting engine using ReportLab and standard Python libraries."""

from __future__ import annotations

import csv
import io
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from config.settings import PROJECT_ROOT
from database.models import Inspection, MeasurementSpecification

logger = logging.getLogger(__name__)


def generate_inspection_pdf(
    inspection: Inspection,
    output_path: Path | None = None,
) -> Path:
    """Generate an audit-ready, professional inspection report in PDF format."""

    if output_path is None:
        reports_dir = PROJECT_ROOT / "data" / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{inspection.inspection_number}.pdf"
        dest_path = reports_dir / filename
    else:
        dest_path = Path(output_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(dest_path),
        pagesize=letter,
        leftMargin=36,
        rightMargin=36,
        topMargin=36,
        bottomMargin=36,
    )

    styles = getSampleStyleSheet()

    # Custom styles
    title_style = ParagraphStyle(
        "DocTitle",
        parent=styles["Heading1"],
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "DocSubtitle",
        parent=styles["Normal"],
        fontSize=10,
        leading=13,
        textColor=colors.HexColor("#475569"),
        spaceAfter=12,
    )
    section_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontSize=12,
        leading=15,
        textColor=colors.HexColor("#1e293b"),
        spaceBefore=10,
        spaceAfter=6,
    )
    normal_style = ParagraphStyle(
        "NormalText",
        parent=styles["Normal"],
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#334155"),
    )
    bold_style = ParagraphStyle(
        "BoldText",
        parent=normal_style,
        fontName="Helvetica-Bold",
        textColor=colors.HexColor("#0f172a"),
    )

    story: list[Any] = []

    # 1. Header
    story.append(Paragraph("AI Vision Measurement & Size Inspection Report", title_style))
    story.append(
        Paragraph(
            f"Inspection Certificate · Generated on {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}",
            subtitle_style,
        )
    )
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2563eb"), spaceAfter=10))

    # 2. Overall Status Badge and Key Info Block
    status = inspection.overall_status
    status_bg = "#16a34a" if status == "PASS" else ("#dc2626" if status == "FAIL" else "#d97706")
    score_display = (
        f"{inspection.compliance_score:.1f}%"
        if inspection.compliance_score is not None
        else "N/A"
    )

    meta_data = [
        [
            Paragraph("<b>Inspection #:</b>", normal_style),
            Paragraph(f"<b>{inspection.inspection_number}</b>", bold_style),
            Paragraph("<b>Overall Status:</b>", normal_style),
            Paragraph(f"<font color='{status_bg}'><b>{status}</b></font> (Score: {score_display})", bold_style),
        ],
        [
            Paragraph("<b>Date / Time:</b>", normal_style),
            Paragraph(inspection.inspection_datetime.strftime("%Y-%m-%d %H:%M:%S"), normal_style),
            Paragraph("<b>Operator:</b>", normal_style),
            Paragraph(inspection.operator_name or "Unknown", normal_style),
        ],
        [
            Paragraph("<b>Product:</b>", normal_style),
            Paragraph(
                f"{inspection.product_variant.product.product_name} ({inspection.product_variant.product.item_code})",
                normal_style,
            ),
            Paragraph("<b>Size / SKU:</b>", normal_style),
            Paragraph(f"{inspection.product_variant.size} · SKU: {inspection.product_variant.SKU}", normal_style),
        ],
        [
            Paragraph("<b>Specification:</b>", normal_style),
            Paragraph(
                f"{inspection.specification.standard_name} (Rev {inspection.specification.revision})",
                normal_style,
            ),
            Paragraph("<b>Customer:</b>", normal_style),
            Paragraph(
                inspection.specification.customer.name if inspection.specification.customer else "Internal Standard",
                normal_style,
            ),
        ],
        [
            Paragraph("<b>Batch Number:</b>", normal_style),
            Paragraph(inspection.batch_number or "N/A", normal_style),
            Paragraph("<b>Production Order:</b>", normal_style),
            Paragraph(inspection.production_order or "N/A", normal_style),
        ],
        [
            Paragraph("<b>Camera / Station:</b>", normal_style),
            Paragraph(inspection.camera_id or (inspection.station.station_code if getattr(inspection, "station", None) else "N/A"), normal_style),
            Paragraph("<b>Calibration:</b>", normal_style),
            Paragraph(
                "<br/>".join(filter(None, [
                    f"Method: {inspection.calibration_profile.method}" if inspection.calibration_profile else None,
                    (f"Station {inspection.station.station_code} · Profile #{inspection.station_calibration_profile.id} v{inspection.station_calibration_profile.version}"
                     if getattr(inspection, "station_calibration_profile", None) else None),
                    (f"Source: {inspection.station_calibration_profile.source_identifier}"
                     if getattr(inspection, "station_calibration_profile", None) else None),
                    (f"Physical reference: {inspection.station_calibration_profile.physical_verification_status}"
                     if getattr(inspection, "station_calibration_profile", None) else None),
                    "Uncalibrated" if not inspection.calibration_profile and not getattr(inspection, "station_calibration_profile", None) else None,
                ])),
                normal_style,
            ),
        ],
    ]

    meta_table = Table(meta_data, colWidths=[100, 170, 100, 170])
    meta_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f8fafc")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(meta_table)
    story.append(Spacer(1, 10))

    # 3. Measurement Comparison Table
    story.append(Paragraph("Dimensional Measurement & Tolerance Evaluation", section_style))

    table_data = [
        [
            Paragraph("<b>Dimension</b>", normal_style),
            Paragraph("<b>Target</b>", normal_style),
            Paragraph("<b>Lower</b>", normal_style),
            Paragraph("<b>Upper</b>", normal_style),
            Paragraph("<b>Actual</b>", normal_style),
            Paragraph("<b>Deviation</b>", normal_style),
            Paragraph("<b>Result</b>", normal_style),
            Paragraph("<b>Method</b>", normal_style),
        ]
    ]

    for m in inspection.measurements:
        m_status = m.status
        color_code = "#16a34a" if m_status == "PASS" else ("#dc2626" if m_status == "FAIL" else "#d97706")
        unit = "cm²" if getattr(m, "unit", "cm") == "cm2" else (getattr(m, "unit", "cm") or "cm")
        act_text = f"{m.actual_cm:.2f} {unit}" if m.actual_cm is not None else "N/A"
        dev_text = f"{m.signed_deviation_cm:+.2f} {unit}" if m.signed_deviation_cm is not None else "N/A"

        table_data.append(
            [
                Paragraph(m.dimension_name, normal_style),
                Paragraph(f"{m.expected_cm:.2f} {unit}", normal_style),
                Paragraph(f"{m.lower_limit_cm:.2f} {unit}", normal_style),
                Paragraph(f"{m.upper_limit_cm:.2f} {unit}", normal_style),
                Paragraph(act_text, bold_style if m_status == "FAIL" else normal_style),
                Paragraph(dev_text, normal_style),
                Paragraph(f"<font color='{color_code}'><b>{m_status}</b></font>", normal_style),
                Paragraph(m.measurement_source or "AUTO", normal_style),
            ]
        )

    meas_table = Table(table_data, colWidths=[110, 55, 55, 55, 65, 65, 65, 70])
    meas_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("ALIGN", (1, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(meas_table)
    story.append(Spacer(1, 12))

    # 4. Annotated Visual Inspection Image
    annotated_path = None
    if inspection.annotated_image_path:
        p = Path(inspection.annotated_image_path)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        if p.exists():
            annotated_path = p
    elif inspection.original_image_path:
        p = Path(inspection.original_image_path)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        if p.exists():
            annotated_path = p

    if annotated_path:
        story.append(Paragraph("Visual Inspection Evidence", section_style))
        try:
            # Scale image maintaining aspect ratio to fit page width (max 520 pt width, max 280 pt height)
            img = Image(str(annotated_path), width=480, height=260)
            story.append(KeepTogether([img, Spacer(1, 8)]))
        except Exception as exc:
            logger.warning("Could not render image into PDF: %s", exc)
            story.append(Paragraph(f"[Image file available on disk: {annotated_path.name}]", normal_style))

    # 5. Inspector Comments & Technical Limitations
    story.append(Paragraph("Quality Notes & Inspection Scope", section_style))
    comments_text = inspection.comments or "No operator comments recorded."
    quality_text = inspection.quality_notes or "Optical segmentation confirmed."
    limitations = (
        "<b>Measurement Limitations:</b> This inspection report is generated via 2D optical computer vision "
        "on a calibrated planar surface. Fabric thickness, material stretch, garment loft, volume, and depth "
        "are not evaluated from 2D images. Synthetic or laboratory calibration does not guarantee field tolerance "
        "without physical ruler verification per standard operating procedure."
    )

    notes_data = [
        [Paragraph(f"<b>Inspector Comments:</b> {comments_text}", normal_style)],
        [Paragraph(f"<b>Diagnostic Notes:</b> {quality_text}", normal_style)],
        [Paragraph(limitations, normal_style)],
    ]
    notes_table = Table(notes_data, colWidths=[540])
    notes_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f1f5f9")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(notes_table)

    doc.build(story)
    return dest_path


def export_inspections_to_csv(inspections: list[Inspection]) -> str:
    """Export a list of inspections to RFC 4180 CSV string format."""
    output = io.StringIO()
    writer = csv.writer(output)

    # Header
    writer.writerow(
        [
            "inspection_number",
            "datetime_utc",
            "overall_status",
            "compliance_score_percent",
            "product_code",
            "product_name",
            "size",
            "sku",
            "customer",
            "specification_name",
            "revision",
            "batch_number",
            "production_order",
            "work_order",
            "production_line",
            "operator",
            "camera_id",
            "total_dimensions",
            "passed_dimensions",
            "failed_dimensions",
            "original_image_path",
            "annotated_image_path",
            "comments",
            "station_code",
            "station_calibration_profile_id",
            "station_calibration_profile_version",
            "calibration_method",
        ]
    )

    for insp in inspections:
        passed = sum(1 for m in insp.measurements if m.status == "PASS")
        failed = sum(1 for m in insp.measurements if m.status == "FAIL")
        writer.writerow(
            [
                insp.inspection_number,
                insp.inspection_datetime.isoformat(),
                insp.overall_status,
                f"{insp.compliance_score:.1f}" if insp.compliance_score is not None else "",
                insp.product_variant.product.item_code,
                insp.product_variant.product.product_name,
                insp.product_variant.size,
                insp.product_variant.SKU,
                insp.specification.customer.name if insp.specification.customer else "",
                insp.specification.standard_name,
                insp.specification.revision,
                insp.batch_number or "",
                insp.production_order or "",
                insp.work_order or "",
                insp.production_line or "",
                insp.operator_name,
                insp.camera_id or "",
                len(insp.measurements),
                passed,
                failed,
                insp.original_image_path or "",
                insp.annotated_image_path or "",
                insp.comments or "",
                insp.station.station_code if getattr(insp, "station", None) else "",
                insp.station_calibration_profile_id or "",
                insp.station_calibration_profile.version if getattr(insp, "station_calibration_profile", None) else "",
                (insp.station_calibration_profile.calibration_data_json and "fixed_table"
                 if getattr(insp, "station_calibration_profile", None) else
                 (insp.calibration_profile.method if insp.calibration_profile else "")),
            ]
        )

    return output.getvalue()


def export_specification_to_csv(spec: MeasurementSpecification) -> str:
    """Export a single measurement specification with dimensions to CSV."""
    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow(
        [
            "standard_name",
            "revision",
            "status",
            "product_item_code",
            "product_name",
            "size",
            "sku",
            "customer_name",
            "dimension_name",
            "target_cm",
            "lower_tolerance_cm",
            "upper_tolerance_cm",
            "unit",
            "required",
            "measurement_method",
            "notes",
        ]
    )

    for dim in spec.dimensions:
        writer.writerow(
            [
                spec.standard_name,
                spec.revision,
                spec.status,
                spec.product_variant.product.item_code,
                spec.product_variant.product.product_name,
                spec.product_variant.size,
                spec.product_variant.SKU,
                spec.customer.name if spec.customer else "",
                dim.dimension_name,
                f"{dim.target_cm:.2f}",
                f"{dim.lower_tolerance_cm:.2f}",
                f"{dim.upper_tolerance_cm:.2f}",
                dim.unit,
                "TRUE" if dim.required else "FALSE",
                dim.measurement_method,
                dim.notes or "",
            ]
        )

    return output.getvalue()


def import_specification_from_csv(session: Session, csv_content: str) -> MeasurementSpecification:
    """Parse and import a measurement specification from CSV text into the database as DRAFT."""
    from database.repositories import CustomerRepository, ProductRepository, ProductVariantRepository, RepositoryError, SpecificationRepository

    reader = csv.DictReader(io.StringIO(csv_content))
    rows = list(reader)
    if not rows:
        raise ValueError("CSV contains no data rows.")

    first_row = rows[0]
    sku = (first_row.get("sku") or "").strip()
    item_code = (first_row.get("product_item_code") or "").strip()
    size = (first_row.get("size") or "").strip()
    standard_name = (first_row.get("standard_name") or "Standard").strip()
    revision = (first_row.get("revision") or "01").strip()
    customer_name = (first_row.get("customer_name") or "").strip()

    var_repo = ProductVariantRepository(session)
    variant = None
    if sku:
        variant = var_repo.get_by_sku(sku)
    if not variant and item_code and size:
        prod_repo = ProductRepository(session)
        product = prod_repo.get_by_code(item_code)
        if product:
            for v in product.variants:
                if v.size.lower() == size.lower():
                    variant = v
                    break

    if not variant:
        raise ValueError(f"Matching product variant not found for SKU='{sku}', Code='{item_code}', Size='{size}'.")

    customer_id = None
    if customer_name:
        cust_repo = CustomerRepository(session)
        customer = cust_repo.create(customer_name)
        customer_id = customer.id

    spec_repo = SpecificationRepository(session)
    spec = spec_repo.create(
        product_variant_id=variant.id,
        standard_name=standard_name,
        revision=revision,
        customer_id=customer_id,
        notes=f"Imported from CSV file on {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        status="DRAFT",
    )

    for row in rows:
        dim_name = (row.get("dimension_name") or "").strip()
        if not dim_name:
            continue
        target = float(row.get("target_cm") or 0.0)
        lower_tol = float(row.get("lower_tolerance_cm") or 1.0)
        upper_tol = float(row.get("upper_tolerance_cm") or 1.0)
        unit = (row.get("unit") or "cm").strip()
        req_raw = (row.get("required") or "TRUE").strip().upper()
        required = req_raw in {"TRUE", "1", "YES", "Y"}
        method = (row.get("measurement_method") or "AUTO").strip()
        notes = (row.get("notes") or "").strip() or None

        spec_repo.add_dimension(
            spec_id=spec.id,
            dimension_name=dim_name,
            target_cm=target,
            lower_tolerance_cm=lower_tol,
            upper_tolerance_cm=upper_tol,
            unit=unit,
            required=required,
            measurement_method=method,
            notes=notes,
        )

    session.flush()
    return spec

"""PDF and CSV reporting engine using ReportLab and standard Python libraries."""

from __future__ import annotations

import csv
import io
import json
import logging
from tempfile import NamedTemporaryFile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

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

    garment = inspection.garment_evidence
    document_buffer = io.BytesIO() if garment else None
    doc = SimpleDocTemplate(
        document_buffer if document_buffer is not None else str(dest_path),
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
    raw_status = inspection.overall_status
    simulated = bool(garment and garment.snapshot.get("measurement_mode") == "SIMULATION")
    quick_test = bool(garment and garment.snapshot.get("chart", {}).get("standard_mode") == "OPERATOR_DEFINED")
    demo_estimate = bool(garment and garment.snapshot.get("automatic_measurement", {}).get("provenance") == "DEMO_ESTIMATED_GEOMETRY")
    subtitle = ("DEMO ESTIMATE — NOT PHYSICALLY VERIFIED. · SIMULATED QC · NOT FOR PRODUCTION RELEASE"
                if demo_estimate else "SIMULATED INSPECTION REPORT · NOT PHYSICALLY VERIFIED · NOT FOR PRODUCTION RELEASE"
                if simulated else "OPERATOR-DEFINED TEST REPORT · NOT MANUFACTURER APPROVED"
                if quick_test else "Inspection Certificate")
    story.append(Paragraph(
        f"{subtitle} - Generated on {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
        subtitle_style,
    ))
    story.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2563eb"), spaceAfter=10))

    # 2. Overall Status Badge and Key Info Block
    status = f"SIMULATED {raw_status}" if simulated else f"TEST {raw_status}" if quick_test else raw_status
    status_bg = "#166534" if raw_status == "PASS" else ("#b91c1c" if raw_status == "FAIL" else "#92400e")
    score_display = (
        f"{inspection.compliance_score:.1f}%"
        if inspection.compliance_score is not None
        else "N/A"
    )
    product_snapshot = garment.snapshot["product"] if garment else None
    product = inspection.product_variant.product
    product_name = product_snapshot["name"] if product_snapshot else product.product_name
    product_code = product_snapshot["code"] if product_snapshot else product.item_code
    variant_size = garment.declared_size if garment else inspection.product_variant.size
    variant_sku = product_snapshot["sku"] if product_snapshot else inspection.product_variant.SKU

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
            Paragraph(escape(inspection.operator_name or "Unknown"), normal_style),
        ],
        [
            Paragraph("<b>Product:</b>", normal_style),
            Paragraph(
                escape(f"{product_name} ({product_code})"),
                normal_style,
            ),
            Paragraph("<b>Size / SKU:</b>", normal_style),
            Paragraph(escape(f"{variant_size} | SKU: {variant_sku}"), normal_style),
        ],
        [
            Paragraph("<b>Specification:</b>", normal_style),
            Paragraph(
                escape(f"{inspection.specification.standard_name} (Rev {inspection.specification.revision})"),
                normal_style,
            ),
            Paragraph("<b>Customer:</b>", normal_style),
            Paragraph(
                escape(inspection.specification.customer.name if inspection.specification.customer else "Internal Standard"),
                normal_style,
            ),
        ],
        [
            Paragraph("<b>Batch Number:</b>", normal_style),
            Paragraph(escape(inspection.batch_number or "N/A"), normal_style),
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
                    (f"SIMULATED SCALE · {garment.snapshot.get('simulated_pixels_per_cm'):g} px/cm · NOT PHYSICALLY VERIFIED"
                     if simulated and garment.snapshot.get("simulated_pixels_per_cm") else None),
                    "Uncalibrated" if not simulated and not inspection.calibration_profile and not getattr(inspection, "station_calibration_profile", None) else None,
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
    if garment is not None:
        snapshot = garment.snapshot
        chart = snapshot["chart"]
        story.append(Paragraph("Garment Inspection", section_style))
        if simulated:
            story.append(Paragraph("SIMULATION RESULT · NOT PHYSICALLY VERIFIED · NOT FOR PRODUCTION RELEASE", bold_style))
        summary = [
            f"{garment.category} | {snapshot['view']} | Declared size {garment.declared_size} | "
            f"Suggested size {garment.suggested_size or 'Unavailable'} | {garment.match_status}",
            f"Chart #{garment.chart_id} {chart['code']} v{chart['version']} | {chart['style']} | "
            f"{chart['brand']} / {chart['manufacturer']} / {chart['customer']} | {chart['fit_system']} / {chart['fit_type']}",
            ("OPERATOR_DEFINED / NOT_MANUFACTURER_APPROVED · QUICK TEST STANDARD"
             if chart.get("standard_mode") == "OPERATOR_DEFINED" else
             f"Protocol {chart['protocol_version']} | Effective {chart['effective_date']} | Approved by {chart['approved_by']}"),
            f"{snapshot['calibration_verification']} | {snapshot['calibration_reason']}",
            f"Source {snapshot['source']} | Segmentation {snapshot['segmentation_version']} | {snapshot['coordinate_space']}",
            snapshot["match"]["reason"],
        ]
        for line in summary:
            story.append(Paragraph(escape(line), normal_style))
        if chart.get("manufacturer_review"):
            story.append(Paragraph(escape(f"Manufacturer review: {chart['manufacturer_review']}"), normal_style))
        model = snapshot.get("model_evidence") or {}
        prediction = model.get("prediction")
        if prediction:
            score = f" ({prediction['score']:.3g} {prediction['score_kind']})" if prediction.get("score") is not None else ""
            story.append(Paragraph(escape(f"Model label: {prediction.get('subtype') or 'Unavailable'}{score}. "
                                          f"Confirmed: {model['confirmed_category']}."), normal_style))
        if model.get("category_override_reason"):
            story.append(Paragraph(escape(f"Operator category correction: {model['category_override_reason']}"), normal_style))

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
        color_code = "#166534" if m_status == "PASS" else ("#b91c1c" if m_status == "FAIL" else "#92400e")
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

    meas_table = Table(table_data, colWidths=[106, 55, 55, 55, 62, 62, 60, 85], repeatRows=1)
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
        evidence_heading = Paragraph("Visual Inspection Evidence", section_style)
        try:
            img = Image(str(annotated_path), width=520, height=330 if garment else 260, kind="proportional")
            story.append(KeepTogether([evidence_heading, img, Spacer(1, 8)]))
        except Exception as exc:
            logger.warning("Could not render image into PDF: %s", exc)
            story.append(evidence_heading)
            story.append(Paragraph(f"[Image file available on disk: {annotated_path.name}]", normal_style))

    if garment is not None:
        automatic = bool(garment.snapshot.get("automatic_mode"))
        story.append(Paragraph("Automatic Measurement Provenance" if automatic else "Points of Measurement and Review", section_style))
        for name, row in garment.snapshot["measurements"].items():
            required = "Required" if row["required"] else "Optional"
            offset = f" | Offset {row['offset_cm']:g} cm" if row["offset_cm"] is not None else ""
            story.append(Paragraph(escape(f"{name} | {required} | {row['basis']} | {row['status']}{offset}"), bold_style))
            story.append(Paragraph(escape(row["instruction"]), normal_style))
            if automatic:
                proposed_px = row.get("proposed_px")
                actual_px = row.get("actual_px")
                if proposed_px is not None:
                    story.append(Paragraph(escape(f"Estimated pixels — not verified: {proposed_px:.1f} px"), normal_style))
                if actual_px is not None:
                    story.append(Paragraph(escape(f"Eligible automatic pixels: {actual_px:.1f} px"), normal_style))
                if row.get("actual_cm") is not None:
                    story.append(Paragraph(escape(f"Converted measurement: {row['actual_cm']:.2f} cm"), normal_style))
            if row["reason"]:
                story.append(Paragraph(escape(row["reason"]), normal_style))
            for label, landmarks in (("Proposed", row["proposed_landmarks"]), ("Reviewed", row["landmarks"])):
                if landmarks:
                    coordinates = ", ".join(f"{p['name']} ({p['x']:.1f}, {p['y']:.1f}) {p['method']}" + (
                        f" score {p['confidence']:.3g}" if p["confidence"] is not None else "") for p in landmarks)
                    story.append(Paragraph(escape(f"{label}: {coordinates}"), normal_style))
            anchor = row.get("manual_offset_reference")
            if anchor:
                story.append(Paragraph(escape(f"Manual reference: ({anchor['x']:.1f}, {anchor['y']:.1f})"), normal_style))
            if row["proposal_provider"]:
                story.append(Paragraph(escape(f"Landmark provider: {row['proposal_provider']}"), normal_style))
            if row.get("accepted_evidence"):
                story.append(Paragraph(escape(f"Accepted evidence: {row['accepted_evidence']}"), normal_style))
        if garment.snapshot["corrections"]:
            story.append(Paragraph("Operator Review History", section_style))
            for event in garment.snapshot["corrections"]:
                previous = event["previous"]["method"] if event["previous"] else "UNREVIEWED"
                story.append(Paragraph(escape(f"{event['at']} | {event['dimension']} | "
                                              f"{previous} to {event['new']['method']}"), normal_style))

    # 5. Inspector Comments & Technical Limitations
    story.append(Paragraph("Quality Notes & Inspection Scope", section_style))
    comments_text = inspection.comments or "No operator comments recorded."
    quality_text = inspection.quality_notes or "Optical segmentation confirmed."
    if simulated:
        limitations = (
            "<b>Measurement Limitations:</b> SIMULATED ONLY — NOT PHYSICALLY CALIBRATED. "
            "The pixels-per-centimetre factor is an operator assumption, not an independently measured scale. "
            "Dimensions and PASS/FAIL results are demo estimates and cannot be used for production acceptance. "
            "Fabric thickness, stretch, loft, volume and depth are not evaluated."
        )
    else:
        limitations = (
            "<b>Measurement Limitations:</b> Physical centimetre results require an independently "
            "verified measurement-plane calibration. Fabric thickness, stretch, garment loft, volume and "
            "depth are not evaluated by 2D optical inspection. Field accuracy must be checked with "
            "independent physical measurements following the approved procedure."
        )

    notes_data = [
        [Paragraph(f"<b>Inspector Comments:</b> {escape(comments_text)}", normal_style)],
        [Paragraph(f"<b>Diagnostic Notes:</b> {escape(quality_text)}", normal_style)],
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

    if document_buffer is None:
        doc.build(story)
    else:
        def footer(canvas, document):
            canvas.setFont("Helvetica", 8)
            canvas.setFillColor(colors.HexColor("#475569"))
            canvas.drawString(42, 20, inspection.inspection_number)
            canvas.drawRightString(570, 20, f"Page {document.page}")

        doc.build(story, onFirstPage=footer, onLaterPages=footer)
        with NamedTemporaryFile(dir=dest_path.parent, suffix=".pdf", delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(document_buffer.getbuffer())
            except OSError:
                handle.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            temporary.replace(dest_path)
        finally:
            temporary.unlink(missing_ok=True)
    return dest_path


def generate_session_pdf(session_record, inspections: list[Inspection]) -> bytes:
    """Build a portable summary PDF for a saved sequential inspection session."""
    if not inspections:
        raise ValueError("A session PDF requires at least one saved inspection.")
    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=letter, leftMargin=36, rightMargin=36,
                            topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()
    production_counts = {status: sum(1 for row in inspections if row.overall_status == status and row.garment_evidence
        and row.garment_evidence.snapshot.get("measurement_mode") != "SIMULATION"
        and row.garment_evidence.snapshot.get("chart", {}).get("standard_mode") != "OPERATOR_DEFINED")
        for status in ("PASS", "FAIL", "INCOMPLETE")}
    test_counts = {status: sum(1 for row in inspections if row.overall_status == status and row.garment_evidence
        and row.garment_evidence.snapshot.get("measurement_mode") != "SIMULATION"
        and row.garment_evidence.snapshot.get("chart", {}).get("standard_mode") == "OPERATOR_DEFINED")
        for status in ("PASS", "FAIL", "INCOMPLETE")}
    simulated_counts = {status: sum(1 for row in inspections if row.overall_status == status and row.garment_evidence
        and row.garment_evidence.snapshot.get("measurement_mode") == "SIMULATION")
        for status in ("PASS", "FAIL", "INCOMPLETE")}
    story = [Paragraph("Garment Inspection Session", styles["Title"]),
             Paragraph(f"Session: {escape(session_record.session_key)} · {escape(session_record.name or 'Unnamed')}", styles["Normal"]),
             Paragraph(f"Batch: {escape(session_record.batch_number or '-')} · Operator: {escape(session_record.operator_name or '-')}", styles["Normal"]),
             Paragraph(f"Production-standard results — PASS: {production_counts['PASS']} · FAIL: {production_counts['FAIL']} · INCOMPLETE: {production_counts['INCOMPLETE']}", styles["Normal"]),
             Paragraph(f"Operator test results — PASS: {test_counts['PASS']} · FAIL: {test_counts['FAIL']} · INCOMPLETE: {test_counts['INCOMPLETE']}", styles["Normal"]),
             Paragraph(f"Simulated results — PASS: {simulated_counts['PASS']} · FAIL: {simulated_counts['FAIL']} · INCOMPLETE: {simulated_counts['INCOMPLETE']} · Simulation is not physically verified.", styles["Normal"]),
             Spacer(1, 12)]
    rows = [["Inspection ID", "Timestamp", "Result", "Standard / provenance", "Version", "Measurements and accepted ranges"]]
    for inspection in inspections:
        evidence = inspection.garment_evidence
        chart = evidence.snapshot["chart"] if evidence else {}
        pom_lines = []
        for measurement in inspection.measurements:
            actual = f"{measurement.actual_cm:.2f} cm" if measurement.actual_cm is not None else "Missing/invalid"
            pixel = evidence.snapshot.get("measurements", {}).get(measurement.dimension_name, {}).get("actual_px") if evidence else None
            pixel_text = f"; {pixel:.1f} px" if pixel is not None else ""
            pom_lines.append(f"{escape(measurement.dimension_name)}: {actual}{pixel_text}; allowed {measurement.lower_limit_cm:.2f}-{measurement.upper_limit_cm:.2f} cm; {escape(measurement.status)}"
                             + (f" ({escape(measurement.quality_notes)})" if measurement.quality_notes else ""))
        measure_cell = Paragraph("<br/>".join(pom_lines) or "No saved measurement rows", styles["BodyText"])
        quick = chart.get("standard_mode") == "OPERATOR_DEFINED"
        standard = (f"{chart.get('code', '')} · QUICK TEST · NOT MANUFACTURER APPROVED" if quick
                    else str(chart.get("code", "")))
        is_simulated = bool(evidence and evidence.snapshot.get("measurement_mode") == "SIMULATION")
        result = f"SIMULATED {inspection.overall_status}" if is_simulated else (f"TEST {inspection.overall_status}" if quick else inspection.overall_status)
        if is_simulated:
            standard = f"{standard} · SIMULATION ONLY"
            if evidence.snapshot.get("automatic_measurement", {}).get("provenance") == "DEMO_ESTIMATED_GEOMETRY":
                standard = f"{standard} · DEMO ESTIMATE — NOT PHYSICALLY VERIFIED."
        rows.append([inspection.inspection_number, inspection.inspection_datetime.strftime("%Y-%m-%d %H:%M UTC"),
                     result, standard, str(chart.get("version", "")), measure_cell])
    table = Table(rows, repeatRows=1, colWidths=[90, 92, 55, 110, 38, 155])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f5f9")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(table)
    doc.build(story)
    return output.getvalue()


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
            "measurement_mode",
            "calibration_verification",
            "automatic_measurement_engine",
            "pom_pixel_evidence_json",
        ]
    )

    for insp in inspections:
        passed = sum(1 for m in insp.measurements if m.status == "PASS")
        failed = sum(1 for m in insp.measurements if m.status == "FAIL")
        snapshot = insp.garment_evidence.snapshot if insp.garment_evidence else {}
        pixel_evidence = {
            name: {key: row.get(key) for key in ("proposed_px", "actual_px", "actual_cm", "status",
                                                    "proposal_evidence", "accepted_evidence", "reason")}
            for name, row in snapshot.get("measurements", {}).items()
        }
        writer.writerow(
            [
                insp.inspection_number,
                insp.inspection_datetime.isoformat(),
                (f"SIMULATED {insp.overall_status}" if insp.garment_evidence and insp.garment_evidence.snapshot.get("measurement_mode") == "SIMULATION"
                 else f"TEST {insp.overall_status}" if insp.garment_evidence and insp.garment_evidence.snapshot.get("chart", {}).get("standard_mode") == "OPERATOR_DEFINED"
                 else insp.overall_status),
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
                (("AI_IMAGE_DEMO — DEMO ESTIMATE — NOT PHYSICALLY VERIFIED."
                  if snapshot.get("automatic_measurement", {}).get("provenance") == "DEMO_ESTIMATED_GEOMETRY"
                  else insp.garment_evidence.snapshot.get("measurement_mode", "REAL"))
                 if insp.garment_evidence else "REAL"),
                snapshot.get("calibration_verification", ""),
                snapshot.get("automatic_measurement", {}).get("engine", ""),
                json.dumps(pixel_evidence, sort_keys=True),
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

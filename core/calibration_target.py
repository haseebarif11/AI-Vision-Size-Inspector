"""A printable reference whose dimensions are defined by the app."""

from __future__ import annotations

from io import BytesIO

import cv2
import numpy as np
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas

from core.calibration import calibrate_aruco
from core.measurement_models import CalibrationProfile

TARGET_DICTIONARY = "DICT_5X5_100"
TARGET_ID = 83
TARGET_SIZE_CM = 5.0
TARGET_SOURCE = "size-inspector-print-v1"


def detect_printed_target(image: np.ndarray, *, camera_id: str | None) -> CalibrationProfile:
    """Detect the app's reference using the dimensions encoded in its print layout."""
    profile = calibrate_aruco(
        image, TARGET_SIZE_CM, marker_id=TARGET_ID,
        dictionary_name=TARGET_DICTIONARY, camera_id=camera_id, source=TARGET_SOURCE,
    )
    if profile.valid:
        profile.notes = "Size Inspector target v1 printed at Actual size (100%)."
    return profile


def printable_target_pdf() -> bytes:
    """Draw an actual-size vector marker with a removable white margin."""
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, TARGET_DICTIONARY))
    cells = cv2.aruco.generateImageMarker(dictionary, TARGET_ID, 7)
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4)
    pdf.setTitle("Size Inspector calibration target")
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(2 * cm, A4[1] - 2.4 * cm, "Size Inspector calibration target")
    pdf.setFont("Helvetica", 11)
    pdf.drawString(2 * cm, A4[1] - 3.3 * cm, "Print at Actual size (100%). Turn off Fit to page.")
    pdf.drawString(2 * cm, A4[1] - 3.9 * cm, "Cut along the dotted border. Keep the white margin attached.")
    pdf.drawString(2 * cm, A4[1] - 4.5 * cm, "Lay the target flat beside the object, with a clear gap.")

    size = TARGET_SIZE_CM * cm
    margin = 0.125 * size
    x, y = 2 * cm + margin, A4[1] - 12 * cm
    cell_size = size / len(cells)
    for row, column in np.argwhere(cells == 0):
        pdf.rect(x + column * cell_size, y + (len(cells) - row - 1) * cell_size,
                 cell_size, cell_size, stroke=0, fill=1)
    pdf.setDash(2, 2)
    pdf.setLineWidth(0.4)
    pdf.rect(x - margin, y - margin, size + 2 * margin, size + 2 * margin, stroke=1, fill=0)
    pdf.showPage()
    pdf.save()
    return output.getvalue()

# Day 1 human validation

Synthetic tests check the geometry engine on drawn shapes. They do not prove that a phone photograph of a garment is accurate. Do not record a real-world accuracy claim until the steps below have been done with a physical ruler and the errors written down.

## Setup

1. Use a flat table with a colour that contrasts with the garment. A light table and a dark shirt is the intended case.
2. Lay the garment fully inside the frame. Sleeves and the hem must not touch the image border. A clipped outline is rejected and is not a measurement.
3. Put the reference on the same plane as the garment, not above it and not at an angle:
   - a ruler, for two-point calibration, or
   - a printed rectangle whose width and height you have measured, or
   - a printed ArUco marker from dictionary `DICT_4X4_50`, with the black outer square measured in centimetres.
4. Hold the phone or webcam directly above the table. Two-point calibration does not correct perspective. Use the rectangle or marker method if the camera is tilted.

## Capture and calibrate

1. Start the desk with `python -m streamlit run app.py`.
2. Open **Measurement Studio** and store one frame (upload, browser snapshot, webcam, or a video frame). Storing the frame does not measure it.
3. On **Calibrate**, click the reference and enter the real centimetres. Read the validation messages. If the profile is rejected, centimetres stay hidden. That is correct.
4. On **Segment**, choose **Process with calibration** only after the profile is accepted. If contrast is poor, the outline is incomplete, the object is clipped, or too many objects are present, the desk withholds an accepted measurement. Do not treat that warning as a size.

## Compare with a ruler

Measure one object whose size you already know, such as a credit-card-sized card or a printed rectangle, before measuring a garment.

1. Measure the same edge with a physical ruler. Call that value `actual_cm`.
2. Read the matching value from the desk. Call that value `predicted_cm`. Use the rotated length or a manual endpoint pair, and note which one.
3. Compute:

```text
absolute_error_cm = predicted_cm - actual_cm
percentage_error = absolute_error_cm / actual_cm * 100
```

4. Write the numbers in the sheet below. Repeat for at least three edges, including one that is not aligned with the image axes.

| Trial | Object | Measurement | Method (AUTO/MANUAL) | Predicted cm | Ruler cm | Absolute error cm | Percentage error | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | | | | | | | | |
| 2 | | | | | | | | |
| 3 | | | | | | | | |

## Garment landmarks

Automatic chest, body, shoulder, and sleeve values are estimates from the silhouette. Neck and waist stay `UNAVAILABLE` until you click the endpoints. Check any automatic garment value against a tape on the same seam before using it. If the automatic point is not on the seam you intended, clear it and save a manual pair.

## What a failed check looks like

- The sidebar says **UNCALIBRATED** and the centimetre column is empty.
- The segmentation banner says the outline was not accepted.
- The calibration message says the corners are crossed, collinear, or in the wrong order.
- The object touches the frame.

None of those cases is an accurate centimetre measurement.

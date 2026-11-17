# Day 1 human validation

Synthetic tests check geometry on drawn shapes; they do not establish accuracy on a real garment. Do not make a physical accuracy claim until ruler measurements and errors have been recorded.

## Setup

1. Use a flat, contrasting table. Keep the entire object inside the frame and away from the image border.
2. Place the ruler, measured rectangle, or printed ArUco marker on the same plane as the object.
3. Hold the camera directly above the table. Two-point calibration does not correct perspective; use rectangle calibration if the camera is tilted.

## Capture and calibrate

1. Start the app with `python -m streamlit run app.py`.
2. In Measurement Studio, upload or capture one frame.
3. In Calibrate, select the known endpoints/corners and enter their physical dimensions. If calibration is rejected, keep centimetres hidden.
4. Process the frame only after calibration is accepted. Clipped or ambiguous segmentation is not a valid physical measurement.

## Compare with a ruler

Measure an edge with a physical ruler and compare it to the matching vision result. Record the measurement name and whether it was automatic or manual. Calculate:

```text
absolute_error_cm = abs(predicted_cm - actual_cm)
percentage_error = absolute_error_cm / actual_cm * 100
```

Repeat on several edges, including one not aligned with the image axes. Use the Accuracy Validation page for a larger physical trial. Synthetic shapes are not physical ground truth.

| Trial | Object | Measurement | Method | Predicted cm | Ruler cm | Absolute error cm | Percentage error | Notes |
|---|---|---|---|---:|---:|---:|---:|---|
| 1 | | | | | | | | |
| 2 | | | | | | | | |
| 3 | | | | | | | | |

Garment landmarks from silhouettes are estimates. Confirm them against the intended seam and use manual endpoints when an automatic landmark is not on that seam.

# User Guide

## Measure an object

1. Upload a photo in **Capture**. The outline, length, and width appear below the uploader. Keep the entire object in frame against a contrasting surface.
2. In **Calibrate**, choose **Manual scale from known length**, **Known rectangle**, **ArUco marker**, or **Calibration grid**. Use a reference on the same plane as the garment and enter its independently measured dimensions.
3. Use **Measure → Measure object** after changing calibration or outline settings. **Review & export** shows the annotated image and measurements. Uncalibrated outlines show pixels. A separate paper-like preview can show a labelled A4 estimate.
4. In **Review & export**, check each sleeve using image-left and image-right. Opening width runs between the two cuff corners. A sleeve length marked **Review** shows a pixel guide. In **Correct or add garment measurements**, verify the visible shoulder seam and outer cuff, or mark the endpoints manually. Accepted measurements get centimetre values once the photo is calibrated.
5. For trousers, the same review shows overall length, waistband width, leg opening, and hip, thigh, and knee guides. Under **Correct or add garment measurements**, trace a visible rise, inseam, or outseam to add it to the image and export.

For a distance between two selected points, open **Measure → Two-point distance** and click both endpoints. The distance appears after the second click. It uses centimetres with an active calibration and pixels otherwise.

For **Manual scale from known length**, select the endpoints of the reference span and enter its real length. Leave **Reference is a separate object** selected when measuring an object beside that reference. Clear it only when using a known feature on the object itself. The app converts each measured span using the ratio of the entered reference length to its selected pixel span.

## Daily inspection

1. Capture an image in Measurement Studio. Webcam, video, and private-network snapshots are available under **Other capture sources**. Frigate is under **More tools**.
2. Calibrate and measure the captured image. Use **Review & export** to inspect the overlay and download the frame measurements.
3. For shirts and trousers, use **Garment inspection** to select an approved chart, review the landmarks and save an inspection. Follow the [Garment workflow](GARMENT_WORKFLOW.md) for product and chart setup.
4. Use **Inspection History** for records and reports, or **More tools → Analytics** for stored-data summaries.

## Reference and physical validation

- Use Reference Shape to upload a standard silhouette for a product variant, then compare a later actual image. Results are registered 2D shape indicators, not universal defect scores or dimensional QC.
- Use Accuracy Validation only with real ruler/tape measurements. Enter actual and predicted dimensions and the capture context. The page calculates absolute error and MAE from those operator entries. No physical samples are currently recorded.
- For packaging and cartons, use the applicable category measurements and approved product specification.

## Status meanings

- `PASS`: all required dimensions are available and within tolerance.
- `FAIL`: at least one required dimension was measured outside tolerance.
- `INCOMPLETE`: required evidence/dimensions are unavailable and no required failure establishes FAIL.
- Optional failures remain displayed but do not change the overall result.

Frigate, webcam and browser camera availability depends on the host setup. No live camera was physically validated during this development run.

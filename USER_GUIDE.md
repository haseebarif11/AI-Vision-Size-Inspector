# User Guide

## Measure an object

1. Upload a photo in **Capture**. The outline, length, and width appear below the uploader. Keep the entire object in frame against a contrasting surface.
2. For centimetres, download the app's PDF target from **Calibrate**. Print at **Actual size (100%)**, cut along the dotted border, and photograph it lying flat beside the object with a clear gap.
3. The app automatically recognizes its target in an upload. Without a scale, a paper-like outline gets a labelled A4 estimate in centimetres alongside its measured pixel dimensions. Other uncalibrated outlines show pixels. If you change calibration or outline settings, use **Measure → Measure object** to rerun. **Review & export** provides the annotated image and measured values.

For a distance between two selected points, open **Measure → Two-point distance** and click both endpoints. The distance appears after the second click. It uses centimetres with an active calibration and pixels otherwise.

For **Manual scale from known length**, select the endpoints of the reference span and enter its real length. Leave **Reference is a separate object** selected when measuring an object beside that reference. Clear it only when using a known feature on the object itself. The app converts each measured span using the ratio of the entered reference length to its selected pixel span.

## Daily inspection

1. Create/select a product and size variant in Product Catalog.
2. Create a specification draft, add dimensions and tolerances, then approve it in Product Standards. Approved revisions are immutable; make a new revision for changes.
3. Capture an image in Measurement Studio. Webcam, video, and private-network snapshots are available under **Other capture sources**. Frigate is under **More tools**.
4. Calibrate and measure the captured image. Review the outlined object before saving an inspection.
5. For garments, select **Show garment measurements** on the Measure tab to review landmarks or place manual endpoints.
6. In Quality Inspection select the approved standard, check measurement values/sources and save one inspection. The app stores original/annotated image evidence and generates a PDF.
7. Use Inspection History for records and reports, or **More tools → Analytics** for stored-data summaries.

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

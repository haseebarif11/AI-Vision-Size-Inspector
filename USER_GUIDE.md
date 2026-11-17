# User Guide

## Daily inspection

1. Create/select a product and size variant in Product Catalog.
2. Create a specification draft, add dimensions and tolerances, then approve it in Product Standards. Approved revisions are immutable; make a new revision for changes.
3. In Measurement Studio choose the object category. Capture an upload, browser photo, local webcam still, one uploaded-video frame, private-network RTSP/HTTP snapshot, periodic remote snapshot, or optional Frigate still.
4. Calibrate the captured image. Process the segment and inspect its quality flags.
5. In Garment, review automatic estimates or place manual endpoints. Unavailable landmarks are not silently replaced with bounding-box dimensions.
6. In Quality Inspection select the approved standard, check measurement values/sources and save one inspection. The app stores original/annotated image evidence and generates a PDF.
7. Use Inspection History for records/reports and Overview/Analytics for stored-data summaries.

## Reference and physical validation

- Use Reference Shape to upload a standard silhouette for a product variant, then compare a later actual image. Results are registered 2D shape indicators, not universal defect scores or dimensional QC.
- Use Accuracy Validation only with real ruler/tape measurements. Enter actual and predicted dimensions and the capture context. The page calculates absolute error and MAE from those operator entries. No physical samples are currently recorded.
- For packaging/cartons, category-specific specification choices omit garment-only measurements. The Cuboid Volume Calculator accepts three independent length/width/height values and labels their sources; it is a formula result, not an RGB/depth vision measurement or saved inspection.

## Status meanings

- `PASS`: all required dimensions are available and within tolerance.
- `FAIL`: at least one required dimension was measured outside tolerance.
- `INCOMPLETE`: required evidence/dimensions are unavailable and no required failure establishes FAIL.
- Optional failures remain displayed but do not change the overall result.

Frigate, webcam and browser camera availability depends on the host setup. No live camera was physically validated during this development run.

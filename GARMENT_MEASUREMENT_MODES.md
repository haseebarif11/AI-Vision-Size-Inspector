# Garment Measurement Modes and Validation

## Real measurement mode

Select **REAL MEASUREMENT** for results that may be assessed against a physically approved standard. A garment is converted to centimetres only after a valid, image-compatible physical calibration is present.

- **Known-length reference:** In **Calibrate**, mark the endpoints of a ruler or other reference whose length was measured independently. Place it on the same plane as the garment, then confirm the reference in the garment review. Two-point scale does not remove perspective; use an overhead camera and keep the garment and reference at the same height.
- **ArUco reference:** Use the printable `DICT_4X4_50` marker or a matching marker, measure its black square independently, and place it flat beside the garment. The detected marker must have at least 20 pixels on each edge and must not be severely skewed. One marker defines a planar homography under the assumption that the marker and garment share one flat plane. Wrinkles, cloth thickness, folds and depth are not corrected.
- **Fixed overhead camera:** Configure and physically verify a fixed-table profile through the station setup page. Its source identifier, camera, resolution, active state and verification record must match the capture. A fixed scale or homography is valid only while the configured camera/table geometry stays fixed.
- **Perspective correction:** A known rectangle, calibration grid or ArUco square can define a plane homography. A homography corrects projective distortion on that plane; it does not flatten a non-planar garment or correct arbitrary lens distortion. A single scalar pixels/cm value is only appropriate for a fronto-parallel plane.

Every per-image reference is tied to that captured frame. Loading another upload, camera frame or video frame clears manual calibration and its landmarks. The renderer scales the preview for display only; click coordinates are converted back to the full working-image coordinate system. If a homography is active, the garment outline and its landmarks are both measured on the rectified image.

## Simulation mode

Select **SIMULATION** for generated or synthetic garment images and enter the assumed pixels/cm value. Length is computed as pixel distance divided by that value (and doubled only when the approved POM basis explicitly requests double-flat circumference). The scale is scoped to the selected image and is not read from the standard target. Reports and saved results say **SIMULATED PASS**, **SIMULATED FAIL** or **SIMULATED INCOMPLETE** and include the assumed scale. Simulation does not create a calibration-evidence record and is not physically verified or suitable for production release.

## What the current landmark logic can propose

The OpenCV contour pipeline can produce geometric guides for visible shirt chest/waist/hem widths, detected neckline width and shirt body length, and trouser waistband/hip/thigh/knee/leg-opening/length/seam-path geometry when the required silhouette rows are clear. A compatible administrator-provisioned local landmark model can add named detections such as shoulder joins, cuffs, lower armholes and seam datums. The application identifies the provider and keeps model detections separate from contour geometry.

Proposals remain reviewable and editable. Chest width, body length, neck, thigh and knee contour guides are not accepted as verified landmarks without suitable named model evidence or operator correction. Sleeve length guides require explicit shoulder/cuff verification. Trouser front/back rise, inseam and outseam require an operator to trace the visible sewn seam. Missing, ambiguous, occluded or invalid landmarks remain unavailable and make required dimensions incomplete. No model checkpoint is bundled; installed local models and their inference availability are shown in the UI.

## Repeatable physical validation procedure

This procedure is required before making a real-garment accuracy claim. Record the operator, camera/lens, image resolution, lighting, calibration method, reference dimensions, chart version, POM protocol and garment condition for every trial.

1. Select several independently measured shirts and trousers across multiple sizes, styles, fabrics and fits. Include straight, tapered and asymmetric garments; do not use generated images in this physical set.
2. Write down the approved POM definition for each garment and size, including the exact chest/hip offset, flat-versus-circumference basis, side and seam path.
3. Independently measure each POM with a calibrated tape or rigid rule using the same physical endpoints and laid-flat procedure as the chart. Have a second operator verify the reference measurements. Do not use the image system's result as the reference.
4. Photograph each garment with the independently measured ruler or reference visible in the same plane. For perspective-corrected captures, use a verified rectangle/grid or a verified marker placed coplanar with the garment; keep the full garment inside the calibrated plane. For fixed-camera trials, verify the station reference immediately before the series.
5. Capture at least five separate images per garment. Between captures, lift and reposition the garment and reacquire calibration where the method is per-image. Include multiple camera distances and modest pose variation within the documented operating limits. Reject out-of-plane, folded or clipped trials and record why.
6. Save the system result and reference value for every POM. For each dimension calculate signed error `actual - reference`, absolute error `abs(actual - reference)`, mean absolute error (MAE), median absolute error, maximum absolute error and sample count. Report unavailable rate separately; never discard unavailable cases from that rate.
7. Assess repeatability per garment and POM using the standard deviation and range of the repeated system values, and report the calibration method and camera setup alongside the results. Keep held-out garments/styles separate from any model-development data.
8. Repeat the series after any change to camera, lens, resolution, lighting, segmentation/model version, marker print, chart protocol or POM definition.

No independent physical trial results are included in this project update. Physical accuracy remains unvalidated; synthetic geometry and software tests are not evidence of real-garment accuracy.

## Reference implementations reviewed

The three user-provided repositories were reviewed for approach only. This change reuses the application's own OpenCV calibration, segmentation, chart, and landmark interfaces; it does not copy their source files, model weights, datasets, or branded assets. TeeSize documents reference-grid rectification and learned shirt landmarks. GarmentIQ documents a modular classification/segmentation/landmark pipeline and states its Python API is MIT licensed. The Cloth_Measurement repository's visible file listing contains only a README and does not show an explicit project license. Any future code, checkpoint, dataset, or other asset integration requires a separate asset-specific license and provenance review.

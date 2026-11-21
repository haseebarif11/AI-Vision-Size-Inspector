# Shirt sleeve measurement fix

## Root cause

The sleeve-length estimator walked the top contour from an inferred shoulder bend to a narrow class of cuff edges. Its early exit and angle and length thresholds could withhold a sleeve when the shoulder was smooth, the shirt was tilted, or the cuff contour contained extra vertices. The remaining proposals could also be badly skewed by tilt. The frame overlay showed only accepted measurements. The chart workflow already defined left and right sleeve length, and correctly withheld unverified contour-derived shoulder points. Sleeve opening width had no measurement identifier or chart definition.

The reported shirt photo and screenshot were unavailable in the supplied attachment. The specific user-reported geometry and measurements therefore could not be reproduced.

## Detection and review

- Each sleeve is evaluated independently. Left and right mean **image-left** and **image-right** for an upright flat lay. When a usable lower hem edge shows rotation from 4 to 32 degrees, the sleeve detector can align the mask for analysis and map its proposals back to the original working image.
- The detector looks for a transverse cuff edge, a returning inner contour, and, where visible, an underarm concavity. It tests short multi-vertex cuff edges and can search for a cuff independently of a shoulder candidate. Pixel checks keep the proposed segments close to the segmented garment.
- A sleeve opening is the direct flat distance between the two cuff corners. A contour shoulder point generates a pixel-only `REVIEW_REQUIRED` length guide. Confirm that the points match the visible shoulder seam and outer cuff, or replace them under **Review & export → Correct or add garment measurements**. The same editor can correct an underarm guide. Changing a shared cuff corner recalculates the corresponding guide and sends it back for review. The frame JSON retains original guides alongside corrected coordinates.
- The approved chart’s existing straight sleeve definitions are compatible with earlier records. Manufacturers can add direct flat `sleeve_opening_width_left` and `sleeve_opening_width_right` as optional or required. When a manufacturer specifies a visible sewn route, `sleeve_seam_length_left` and `sleeve_seam_length_right` require a confirmed manual polyline. Set targets, ranges, and required status from the manufacturer’s approved specification.
- The new point-of-measurement identifiers extend the existing protocol additively. SQLite stores dimension names as rows and review evidence as JSON, so these identifiers require no schema migration. The existing persistence path records model confidence when present, original proposals, reviewed points, their method, and the chart snapshot. A missing required sleeve dimension blocks a passing inspection and an eligible size recommendation.
- The named-landmark adapter can use a configured model’s image-side shoulder, outer cuff, and inner cuff coordinates. The local model status during this run was **DISABLED**. No confidence scores were assigned to contour results.

## Before and after

The same reproducible 900 × 800 synthetic white-shirt input was used in both runs. It has smooth shoulders and was rotated 13 degrees. The input has no physical reference, so this comparison reports pixels only. The cuff corners in the synthetic construction are about 81.6 px apart before rasterization. The generated lines show the application’s measured values.

| Measurement | Before | After | After provenance |
| --- | ---: | ---: | --- |
| Sleeve length, image-left | 245.7 px | 163.0 px | REVIEW_REQUIRED |
| Sleeve length, image-right | 93.7 px | 164.3 px | REVIEW_REQUIRED |
| Opening width, image-left | — | 83.0 px | AUTO outline |
| Opening width, image-right | — | 83.0 px | AUTO outline |

[Input image](data/samples/sleeve_validation/input.png)

![Before: measurement overlay with no cuff widths](data/samples/sleeve_validation/before.png)

![After: separate sleeve-length guides and cuff-opening measurements](data/samples/sleeve_validation/after.png)

## Verification

Run from the project root with the existing virtual environment:

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider
```

The baseline completed with **133 passed, 1 skipped**. The final run completed with **138 passed, 1 skipped** in 72.74 seconds. The skip is the optional ONNX Runtime smoke test. The updated suite covers short and long sleeves, different sleeve angles, rotated shirts, hidden cuff geometry, incorrect named shoulder coordinates, unit conversion, manual correction, required chart dimensions, SQLite reopen, and PDF generation from saved sleeve results. The automated calibration fixtures use a defined pixel scale to check centimetre conversion. They do not establish real-world accuracy.

## Files changed for this fix

| Area | Files |
| --- | --- |
| Vision and display | `core/garment_measurement.py`, `core/garment_vision.py`, `core/annotation.py`, `core/measurement_models.py` |
| Protocol and review | `core/garment_protocol.py`, `core/garment_inspection.py`, `ui/studio.py`, `ui/garment.py` |
| Tests | `tests/synthetic_images.py`, `tests/test_measurement.py`, `tests/test_ui_calibration_safety.py`, `tests/test_garment_upgrade.py` |
| Guides and archive | `USER_GUIDE.md`, `GARMENT_WORKFLOW.md`, `GARMENT_MODEL_SETUP.md`, `scripts/build_release_zip.py`, `SLEEVE_MEASUREMENT_FIX_REPORT.md`, `data/samples/sleeve_validation/{input,before,after}.png` |

## Remaining limits

The geometric detector needs visible cuff corners and can withhold one or both sleeves when cuffs overlap the torso, are folded, or lack a distinct edge. Automatic rotation requires a usable hem edge within the supported range. Concealed shoulder seams require operator review from a better capture or a licensed model validated for that garment and capture setup. Physical accuracy remains unverified on field garments.

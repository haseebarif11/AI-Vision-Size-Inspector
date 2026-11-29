# Automatic Garment Inspection Report

Status: **Pixel-first automatic measurement implemented.** The live browser upload could not be completed in this session; the app's real Streamlit uploader path was exercised with an uploaded image in AppTest.

## Root cause

Automatic eligibility incorrectly required a valid scale before accepting any proposal. With no real calibration, the backend discarded usable silhouette endpoints before retaining pixel distances, so both geometry and calibration appeared to have failed. The UI then rendered only `Unavailable`. Shirt chest width has an additional physical dependency: the approved offset (for example, 2.5 cm below the armhole) cannot be mapped to an image row without a scale.

## Changes

- `core/garment_vision.py`: image, segmentation, single-object, confidence, topology, and path gates now assess pixel geometry independently of unit scale. A scale is required only to place centimeter-based offset POMs and convert to centimeters.
- `core/garment_inspection.py`: accepted automatic endpoints retain pixel evidence when centimeter conversion is unavailable; physical decision evaluation remains uncalibrated and therefore INCOMPLETE. The app's printed 5 cm ArUco target is accepted through the reference validation path.
- `core/garment_outline.py` and `core/garment_measurement.py`: shirt body length uses the visible high-shoulder point beside the neckline to the hem at that same x-coordinate. Shirt chest endpoints use a torso-only row at the approved armhole offset. No maximum-width substitute is used.
- `ui/garment.py` and `app.py`: the default page is Automatic Garment Inspection. The results show pixels, actual centimeters, expected range, difference, status, and the reason a value is absent. Real mode without a scale retains available pixel evidence and clearly asks for physical calibration; simulation requires an explicit positive scale. The active standard persists when adding another garment and per-image calibration/proposals are reset for new uploads.
- `tests/test_measurement.py`, `tests/test_garment_upgrade.py`, `tests/test_ui_calibration_safety.py`, and `tests/test_day2.py`: updated protocol expectations and added no-scale pixel, ArUco validation, and primary-uploader coverage. Older capture/review tools remain available outside the default page.

## Automatic eligibility

A pixel proposal is accepted only when the outline is a single connected garment, is fully inside the frame, meets resolution and blur thresholds, has sufficient model confidence when a model supplied it, matches the supported garment topology, has the required landmarks, and passes POM-specific path and region checks. Unsupported or ambiguous POMs remain unavailable.

Supported contour POMs are shirt body length, chest width when its approved offset can be located, body waist width when its offset can be located, and bottom hem width; trouser flat waist width, overall length, and leg opening width. Shirt chest cannot be accurately placed in *pixels* without any known scale because its POM is defined using a centimeter offset. In that case the app reports that offset/calibration dependency, while retaining other valid pixel measurements. Physical centimeters require a verified real reference or station; simulation centimeters use only the entered simulated pixels/cm.

No trained garment weights are bundled or active by default. OpenCV topology heuristics and the existing optional ONNX adapter are reported honestly. Representative factory data and independent dimensional accuracy validation are still needed before treating silhouette estimates as production-grade.

## Validation

- Baseline before Upgrade 9 changes: **176 passed, 1 skipped**.
- Pixel-first and uploader focused tests: **7 passed** across no-scale real mode, simulated mode, physical calibration, shirt protocol geometry, and the primary-page uploaded-image flow.
- Full suite after the changes: **180 passed, 1 skipped**.
- Browser: the Streamlit server ran with an isolated SQLite file. The local browser connector was unavailable, and the existing Edge window rejected takeover while user input was active, so no live browser upload or save/report walkthrough is claimed.

## Known limits

- A configured chest offset in centimetres cannot produce a valid chest row without pixels/cm. The system does not invent that conversion.
- Contour-only detection does not establish sewn seams, cuffs, rise, crotch, inseam/outseam, hip, thigh, or knee points. Required unsupported dimensions correctly produce INCOMPLETE.
- Folds, overlap, tilt/perspective, poor contrast, blur, clipping, and reference placement may prevent eligibility or affect accuracy. Simulation is not physical verification.

# Automatic Garment Inspection — Upgrade 10

## Status

Implemented and full automated test suite passed: **180 passed, 1 skipped**. Streamlit's AppTest exercised an actual uploaded image through the automatic page. A separate live browser walkthrough could not be run because this chat has no local browser access.

## Root cause

The default Automatic Garment Inspection route already had automatic endpoints, but it discarded the raw proposal set after automatic eligibility filtering. As a result, an endpoint proposal could exist in memory and still be absent from the main table and persisted evidence. The evaluator only had accepted proposals available for its `proposed_px` evidence. In addition, Measurement Studio exposed its review-driven route under the confusing title “Automatic Garment Inspection,” which made the manual review flow appear mandatory.

## Changes

- `ui/garment.py`: the normal upload path now retains raw proposals separately from automatically accepted proposals, evaluates with no manual review records, shows estimated pixel geometry and conversion status in the main table, explains when pixels are only estimates, and persists the raw proposals with saved evidence. Real centimeters remain unavailable without independent calibration; simulation uses only the entered scale.
- `core/garment_inspection.py`: evaluation and save accept the separate estimate proposal set. Evidence keeps raw proposal pixels/provider/landmarks apart from eligible geometry and accepted provenance. Missing scale eligibility is documented as applying to centimeter conversion and centimeter-offset placement.
- `core/reporting.py`: automatic PDFs include a provenance section showing estimated pixels, eligible automatic pixels, and converted centimeters separately. CSV adds calibration verification, automatic engine, and per-POM pixel/provenance JSON.
- `ui/studio.py`: the review-driven route is labelled “Advanced manual review” so it is not confused with the normal automatic inspection path.
- `tests/test_garment_upgrade.py` and `tests/test_day2.py`: cover automatic UI output, simulation and physical units, unavailable geometry, retained saved evidence, CSV provenance, and the renamed advanced review tab.

## Automatic measurement scope and limitations

Contour-based supported measurements are shirt body length, chest width when its centimeter offset can be placed, shirt body-waist width when its offset can be placed, shirt bottom-hem width, trouser flat-waist width, trouser overall length, and trouser leg-opening width. Acceptance requires a suitable complete silhouette, image quality/confidence, category-specific topology, and protocol/path validation. Unsupported or ambiguous points are withheld rather than approved automatically.

Shirt body length follows the visible high-shoulder point beside the neckline down to the hem at that x-coordinate. Chest width uses a torso-only row at the protocol's armhole offset. Since that offset is specified in centimeters, it cannot be located in pixels without an eligible scale. Thus body pixel geometry can still be shown while chest is marked detection unavailable with the scale/offset reason. Contours do not establish sewn seams or reliably infer rise, crotch, inseam/outseam, hip, thigh, knee, cuffs, or sleeves. Those required measurements remain INCOMPLETE unless supported eligible endpoints are available.

Real physical PASS/FAIL requires a valid independently verified reference or station calibration. A detected known-size ArUco reference or verified station can supply physical calibration. Simulation centimeters are explicitly simulated and never constitute physical verification. No target standard dimension is used to derive scale.

## Validation

- Full test suite: **180 passed, 1 skipped** (using `.codex-test-venv`).
- Streamlit AppTest uploaded-image flow: covered in the full suite, with real no-scale INCOMPLETE and simulated scale result cases.
- Saved automatic record: pixel estimates and accepted evidence verified; CSV JSON provenance parsed and checked; PDF generation succeeded.
- Live browser upload test: not performed; CUA reported local browser access unavailable for this chat.

# Body-length reference correction and Real Measurement status

## Root cause
`core/demo_garment_measurement.py` previously set the body-length upper endpoint to `y0 + 0.14 * bounding_box_height`. That row is 14% into the image silhouette, *not* the high shoulder beside the collar. On the supplied white shirt, this produced a vertical line `(449, 178) -> (449, 1175)` = **997 px** even though the shirt's neck-side upper shoulder begins near `y=14`.

## Fix
The shared T-shirt auto-detector (used in AI Demo and Real Mode) now scans a narrow neck-side/shoulder band near the top outline, selects a supported upper silhouette point, and measures vertically down to the matching hem. This is marked `demo-flatlay-tshirt-scanline-v2` to distinguish the adjusted measurement definition from earlier saved records.

On the same white shirt, its measured endpoints are `(530, 14) -> (530, 1175)` = **1161 px**, chest width **816 px**. Both endpoints are visible on the new `tests/fixtures/controlled_demo/03_WHITE_SHIRT_NECK_SHOULDER_annotated.png`. It remains a heuristic estimate, not a certified manufacturer seam point.

A regression test explicitly prevents a recurrence of the interior-start issue. The controlled PASS/FAIL demo fixtures were updated because their old body-length geometry had been designed around the shorter, incorrect reference. With a shared simulated scale of **15.8 px/cm**, the updated fixture results are body length **1106 px** (~70.00 cm), and chest widths **828 px** (~52.41 cm, PASS) and **908 px** (~57.47 cm, FAIL).

## Why Real Measurement can still show INCOMPLETE
The provided white-shirt photo contains **no ruler, valid printed ArUco reference, or verified fixed-station calibration**. Pixel measurements can be calculated, but independent *real centimeters* cannot be determined. This is not a software exception. The value **70 cm in the size standard is a QC target**, not a calibration reference. Creating a scale from that target would make the length test circular.

For real centimeter measurement: in Real Mode, download the **5 cm calibration marker PDF**, print at **Actual size (100%)**, measure the **5 cm black square** with a ruler, place it flat beside a **real** shirt at the same height as the garment, capture both from directly above, tick the printed-size confirmation, then inspect. The photo must include the marker. If it is absent, the correct physical result is INCOMPLETE even if pixel values are visible.

Do not digitally paste the marker onto an AI-generated shirt and claim a genuine physical calibration: the simulated image has no physical ground truth. Use AI Image Demo with an openly assumed px/cm factor for generated images.

## Verification
- Same uploaded white-shirt geometry reproduced: before 997 px; after 1161 px, chest 816 px.
- Focused regression set: **71 passed** (demo, real shared geometry, measurement, failures, station calibration, simple garment standards).
- Live Streamlit/browser and real physical accuracy testing were not run in this environment.
- Historical inspections were not modified or retroactively recalculated.

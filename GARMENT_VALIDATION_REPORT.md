# Garment validation report

## Software checks

The existing suite passed **92 tests** before application edits. The first garment phase passed seven focused tests covering both outline categories, seam paths, unavailable model fallback, approved chart persistence and size matching. The final suite passed **107 tests**, including 15 garment tests for CSV/JSON import agreement, approved offsets, manual corrections, explicit scale requirements, fixed-station eligibility, additive table creation on a legacy database, historical chart snapshots, PDF/SQLite agreement, Streamlit review and save, and validation metric calculations.

Software checks used synthetic imagery and temporary SQLite databases. Mask overlap, POM distances and fixture tolerances are acceptance criteria for those fixtures. The operational database and existing reports were outside the test destinations. Streamlit navigation ran with AppTest. The synthetic garment PDF was extracted with pypdf and rendered and visually inspected with Poppler.

## Local model integration checks

The full base-environment regression suite passed **121 tests**, with one optional ONNX smoke test skipped because the base environment does not include the model runner. The optional smoke test passed separately using ONNX Runtime 1.32.0 and generated constant-tensor graphs for all three stages. This verifies the local artifact loader, tensor adapters, crop mapping and named POM proposals with known fixture outputs. The provider tests cover category conflicts, operator overrides, missing model files and landmarks, single and multiple masks, invalid calibration and the manual seam evidence gate. Streamlit AppTest exercised wrong-category correction and saved the original and confirmed categories with the inspection.

No training dataset, production model weights or independently measured field garments were provisioned for this release. Model accuracy and real-world measurement performance remain unverified.

## Physical accuracy status

Physical measurement accuracy, landmark accuracy, repeatability and production readiness remain unverified. This upgrade had no independently measured field garments or matching camera trials. Complete the following trial design with the site's approved product standards before using dimensional results for production acceptance.

1. Agree on the chart version, POM instructions, leg side, view, flat/circumference basis and permitted physical error with the manufacturing QA team. Define acceptance limits per POM for absolute error, bias, repeatability, landmark localization and unavailable rate before collecting data.
2. Include multiple sizes and fits of short-sleeve T-shirts, polos and long-sleeve shirts, plus straight, tapered and relaxed trousers. Include dark/light, low-contrast, patterned and stretch materials. Record unsupported layouts and intentionally folded, overlapping or clipped controls as rejection trials.
3. Ask two independent measurers to use a verified ruler or nonstretch tape and the approved POM. For curved trouser seams, follow the actual seam. Compare their readings and adjudicate material disagreements before looking at software results. Photograph or otherwise retain the reference marks separately from the test image where marks would bias the detector.
4. Use at least three independent reposition-and-recapture trials per garment, view and station. Include operator changes where relevant. Record station and calibration profile versions, resolution, view, lighting, garment ID, size, fit, material and camera setup. Use held-out garments for the final evaluation if any thresholds or model parameters were tuned.
5. Run the routine workflow blind to the tape measurements. Keep automatic proposals, operator-confirmed proposals, corrections, manual marks and unavailable outcomes separate. Score unsupported or unavailable POMs as coverage gaps and report them with the corresponding error metrics. Record acceptance rates for challenge scenes and any falsely accepted scenes.
6. Register manually adjudicated landmarks in the same coordinate frame as the predictions. Use a threshold agreed in advance. Pixel thresholds are comparable within the same resolution and capture geometry. Use rectified coordinates or a common physical plane for cross-station comparisons.

## Calculate the physical metrics

Dimension CSV header:

```csv
garment_id,station_id,category,protocol,dimension,capture_id,method,reference_cm,predicted_cm
```

Use a separate trial identifier when changing view or pose. Use a method label that distinguishes proposals from corrections, and leave `predicted_cm` blank when the workflow withholds a value. Landmark CSV header:

```csv
category,station_id,protocol,landmark,method,reference_x,reference_y,predicted_x,predicted_y
```

Leave both predicted coordinates blank for a missing landmark. Retain garment and capture IDs in the source trial records for traceability. Run the evaluator with the pre-agreed pixel threshold passed as a command-line value:

```powershell
python scripts\validate_garment_accuracy.py measurements.csv --landmarks landmarks.csv --landmark-threshold-px $approvedThresholdPx
```

The evaluator outputs signed error (predicted minus reference), absolute error, relative absolute error, mean absolute error, bias, mean relative error and unavailable counts. It reports repeatability as sample standard deviation and range over independent recaptures of the same specimen, station, POM, method and protocol. Landmark results include mean Euclidean error in pixels and the percentage within the agreed threshold, with missing predictions included in the percentage denominator. Review performance by fit, textile and view alongside the grouped output before signing off.

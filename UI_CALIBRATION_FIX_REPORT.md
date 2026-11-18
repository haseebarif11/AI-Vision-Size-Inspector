# UI and Calibration Safety Fix Report

**Project:** AI Vision Size Inspector
**Date:** 2026-11-19

## Summary

Removed implicit physical dimensions from interactive calibration inputs and made fresh-frame calibration input state start unconfirmed. Manual per-image calibration is labeled separately from independently reference-verified fixed-station profiles. Updated the light/dark UI palette, status colors, keyboard focus indicators, and image measurement overlays for stronger contrast.

The operational SQLite database and historical inspection PDFs were not read, changed, reset, or removed. All automated database tests use temporary databases.

## Issues found

- Measurement Studio prefilled two-point length with 10 cm, known rectangle with 30 × 20 cm, grid spacing with 2 cm, and ArUco marker size with 5 cm.
- Station Setup prefilled inspection-plane dimensions with 60 × 80 cm.
- Physical verification prefilled the independently measured dimensions with the profile's own expected dimensions, which could make an unmeasured check appear exact.
- A prior Streamlit session could retain manual physical input values when the user loaded a different frame.
- Sidebar text was forced onto every descendant, including widgets/icons; the theme also assigned a dark blue secondary background to general widget containers.
- Some low-emphasis text/status colors fell below WCAG AA normal-text contrast, including unavailable text (#64748b on #f1f5f9: 4.34:1), PASS green and INCOMPLETE amber when rendered as text on white.
- Measurement lines used one color on every image, with a white label plate but no distinct width/length line colors.

## Calibration safety corrections

- Two-point, rectangle, fixed-table, grid-spacing, ArUco size, and station inspection-plane dimensions now start at zero, with validation disabled until dimensions are finite and strictly positive.
- Two-point calibration includes the requested explanation: “Enter the real physical distance between the two calibration points. This is NOT the length of the unknown object you want to measure.” It additionally requires explicit confirmation that the value is independently measured.
- Input state is cleared when the frame identity changes, as well as when the frame-loading function stores a new frame. Old session values cannot silently seed calibration for another image.
- Station reference verification starts with zero for expected and image-measured values and cannot submit measured verification until all four dimensions are positive. Operator acknowledgment remains an acknowledgment only.
- UI provenance explicitly identifies operator-entered per-image calibration versus independently reference-verified fixed-station profile.
- Grid geometry counts and marker ID retain their defaults because they are not physical size assumptions. No A4 or standard marker size is assumed.
- Existing rectangle, grid, ArUco availability, station profile eligibility, and calibration history code paths remain present. Existing calibration and inspection regression coverage passes.

## UI contrast and image overlays

The theme now uses a light secondary surface. Sidebar styling targets readable text and the selected navigation row instead of recoloring all descendants. Text inputs, number inputs, text areas, select boxes, disabled inputs, and keyboard focus have scoped styles. PASS, FAIL, and INCOMPLETE continue to include their textual status and now use darker foreground colors.

Contrast ratio results use the WCAG relative-luminance formula. Normal text target is 4.5:1.

| Foreground on background | Before | After | Result |
|---|---:|---:|---|
| Main text #142033 on white #ffffff | Theme-dependent | 16.35:1 | Pass |
| Sidebar text #e2e8f0 on dark blue #0f172a | 14.48:1 | 14.48:1 | Pass |
| Selected nav white #ffffff on teal #115e59 | No explicit selected treatment | 7.58:1 | Pass |
| Muted text #475569 on white #ffffff | 7.58:1 | 7.58:1 | Pass |
| Unavailable #64748b on #f1f5f9 | 4.34:1 | Replaced with #526174: 5.77:1 | Pass |
| PASS #16a34a on white | 3.30:1 | #166534: 7.13:1 | Pass |
| FAIL #dc2626 on white | 4.83:1 | #b91c1c: 6.47:1 | Pass |
| INCOMPLETE #d97706 on white | 3.19:1 | #92400e: 7.09:1 | Pass |
| Warning #9a3412 on #fff7ed | 6.88:1 | 6.88:1 | Pass |
| Error #991b1b on #fef2f2 | 7.60:1 | 7.60:1 | Pass |

Measurement overlays now draw a dark outline under a bright line core; width and length use different colors. Labels use a solid white plate with dark text, with placement offset from the measurement midpoint and collision avoidance. Synthetic light- and dark-background tests check label plate/ink and line visibility. Numerical measurement algorithms were not changed.

## Files changed

- `ui/studio.py` — zero physical defaults, deliberate two-point confirmation, frame-bound reset, and calibration provenance wording.
- `ui/pages.py` — safe station setup and physical verification defaults, reset dimensions on new setup frame, contrast-safe status colors.
- `ui/styles.py` — scoped widget/sidebar styles, selected navigation treatment, readable disabled/placeholder text, focus indicators, unavailable pill contrast.
- `.streamlit/config.toml` — light secondary surface.
- `core/annotation.py` — contrasting outlined width/length measurement lines; measurement math unchanged.
- `tests/test_ui_calibration_safety.py` — physical input validation, Streamlit calibration gates/resets, contrast ratios, and annotation light/dark tests.
- `UI_CALIBRATION_FIX_REPORT.md` — this report.

## Verification evidence

| Check | Actual result |
|---|---|
| Baseline full pytest before changes | **67 passed in 43.39s**. |
| Final full pytest | **82 passed in 29.36s**. Includes all 12 navigation-page AppTest render checks; calibration safety and overlay regressions also pass. |
| Share ZIP extraction test | Fresh extraction of the 67-file archive: **82 passed in 45.50s**; compileall completed; pip check found no broken requirements. ZIP integrity check returned no bad member. |
| Python compile | `.venv\\Scripts\\python.exe -m compileall app.py config core database ui tests` completed successfully. |
| Dependency check | `.venv\\Scripts\\python.exe -m pip check` → **No broken requirements found.** |
| Whitespace check | `git diff --check` passed for the final source changes. |
| Contrast checks | Automated WCAG ratio assertions pass for main text, sidebar, selected navigation, muted/unavailable text, and PASS/FAIL/INCOMPLETE colors. |
| Calibration provenance and invalid-centimetre behavior | Existing full-suite station calibration and uncalibrated measurement tests passed. Existing fixed-station eligibility remains independently verified; invalid or absent calibration does not produce centimetre values. |
| Data safety | Test fixtures use temporary databases. No operational database migration/reset or inspection evidence mutation was performed. |

## Visual verification limits

Browser automation and page screenshots were not available in this execution environment. AppTest verified that all navigation pages render without exceptions, but does not validate pixel-level browser appearance, platform font rendering, high-contrast OS mode, or screen-reader output. Annotation contrast was checked on synthetic bright and dark arrays, not representative real camera captures of every fabric/color/overlay combination.

## Remaining limitations

- Actual physical size accuracy still requires an independently measured reference and real camera capture.
- Fixed-station calibration remains physically eligible only after its separate reference-based verification succeeds; this report does not assert new physical evidence.
- Browser screenshot review should be performed on the target Windows/browser display, especially selected sidebar navigation and disabled widget states.
- PASS/FAIL/INCOMPLETE distinctions retain text labels as well as color. Users with color-vision differences should rely on the text status and measurement values.

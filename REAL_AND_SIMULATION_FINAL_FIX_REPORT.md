# Real and Simulation Measurement Fix Report

## Root cause

The garment pipeline already used one measurement and decision engine for both modes. It first validates reviewed pixel paths, then converts those same path lengths using the selected pixels-per-centimetre value. Simulation scale is separately marked as simulated and cannot pass the physical calibration gate.

The incomplete result occurred because visible contour lines were only proposals. For body length and chest width, the backend deliberately withheld contour-only points until an operator reviewed them. The body-length proposal had no review action for acknowledging verified coordinates; the operator had to enter them again manually. A visible line therefore did not mean the endpoints had been accepted. Chest width additionally follows an explicit offset protocol and needs the operator to verify the reference point and endpoints. Missing reviewed POMs correctly remained unavailable and prevented PASS.

The initial suite also contained an unrelated failing test fixture: its trouser test selected `hip_width` as a second POM but omitted the required offset. The standard validator correctly rejected that invalid fixture. The test now selects a second POM that does not require an offset; validation remains strict.

## Changes made

- `ui/garment.py`: added an explicit endpoint-verification checkbox and action for proposed non-seam, non-offset paths such as body length. Confirmation records the points as operator-reviewed; it does not silently accept a contour proposal.
- `ui/garment.py`: the quick-test shirt standard now starts chest width with an editable illustrative 2.5 cm offset, with a clear note that this is not a manufacturer-approved protocol.
- `tests/test_garment_upgrade.py`: corrected the invalid test fixture and added simulation regression scenarios for 1,400 px / 20 px-per-cm = 70 cm, 1,040 px / 20 px-per-cm = 52 cm, out-of-tolerance body length, missing required body length, and invariant pixel paths when only the scale changes.

## Verification

- Before changes: `python -m pytest -q` — 159 passed, 1 failed, 1 skipped. The failure was the invalid missing-offset test fixture described above.
- After changes: `python -m pytest -q` — 163 passed, 1 skipped.
- Focused regression run — 5 passed, 46 deselected.
- `git diff --check` — passed.
- Streamlit `AppTest` integration checks run as part of the full suite; no exception was reported by the suite.
- A separate live-browser session was not run.

## Acceptance coverage and limitations

The automated tests verify the requested simulated PASS and FAIL arithmetic, missing-landmark INCOMPLETE behavior, manual reviewed paths, persistence/provenance, PDF and CSV simulation labeling, physical-reference eligibility rules, ArUco behavior when supported by the installed OpenCV build, station compatibility, and sequential inspection state covered by the existing suite.

No independently measured physical garment or reference target was supplied. Real PASS/FAIL physical accuracy, ruler placement on the same garment plane, ArUco perspective accuracy, and a live fixed-camera production station therefore remain unverified. A single RGB image also cannot establish fabric thickness, stretch, folds, or true three-dimensional dimensions. One ArUco marker alone does not establish reliable planar rectification for arbitrary perspective; the existing calibration checks require appropriate geometry.

The regression measurements use deterministic synthetic geometry and an operator-confirmed test path. They establish software arithmetic and decision behavior, not physical measurement accuracy or model accuracy on arbitrary photographs.

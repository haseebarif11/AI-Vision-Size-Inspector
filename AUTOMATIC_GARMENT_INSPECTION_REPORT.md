# Automatic Garment Inspection Report

Status: **Implementation in progress; not finalized.** The local Streamlit upload flow has not yet been demonstrated in a live browser session.

## Workflow changes

- Renamed the garment tab to **Automatic Garment Inspection** and replaced point review with automatic evaluation, a result table, **Save Inspection**, and **Add Next Garment**.
- Existing standards, sessions, calibration checks, SQLite records, report generation, and inspection history remain in use.
- Simulation values continue to use an explicitly entered pixels-per-centimetre factor and are stored as simulated. Real centimetres still require eligible physical calibration.
- The results record identifies the OpenCV topology-gated engine and lists eligible and withheld POMs. No bundled trained garment weights are present; the interface reports configured model availability instead of claiming trained AI is active.
- Optional model scores below 0.65, invalid model scores, or missing per-point scores are withheld. OpenCV fallback produces no calibrated probability score; it uses explicit topology, image-quality, scale, and protocol gates instead.

## POMs currently eligible for automatic use

OpenCV silhouette geometry can supply these POMs when the garment is upright, fully inside one clear outline, the required shape cues are present, the image passes the blur and resolution gates, and a valid real or simulated scale exists:

- **Shirt:** body length, chest width, body waist width, bottom hem width.
- **Trouser:** flat waist width, overall length, leg opening width.

Other POMs are withheld. In particular, silhouette contours do not establish garment seams, so shoulder/sleeve landmarks, trouser inseam/outseam seams, crotch/rise, hip, thigh, and knee POMs are not automatically accepted. Unsupported required POMs make the overall result INCOMPLETE.

## Validation

- Baseline suite before changes: **172 passed, 1 skipped, 1 failed**. The failure was an environment dependency check because `opencv-contrib-python-headless` is missing from the local environment.
- Automatic geometry tests: **6 passed**, including shirt body/chest geometry, chest exclusion of sleeves, supported trouser geometry, missing-scale abstention, and automatic PASS/FAIL without manual points.
- Garment upgrade tests after changes: **60 passed, 1 skipped**.
- Full suite after updating the renamed-tab expectation, in the complete test environment: **176 passed, 1 skipped**.
- Streamlit AppTest exercised automatic simulated results and confirmed stored measurement values and simulated provenance in a temporary SQLite database. These deterministic fixtures are software tests, not evidence of factory accuracy.

## Remaining demonstration and accuracy work

- Demonstrate an actual image selected through the Streamlit file uploader, inspect it, save it, and verify that same image's values and status in SQLite and its report.
- Verify at least one supported trouser image through the same uploaded-image flow.
- Run the requested real-calibration upload demonstration with a measured physical reference or verified fixed camera. The local app server could not be launched successfully in this environment, so the browser upload step is not verified yet.
- Validate the geometric eligibility gates and dimensional error on representative real shirts and trousers. The current OpenCV heuristics are conservative shape rules, not a trained garment segmentation/keypoint model; folds, pose, perspective, fabric contrast, seam placement, and physical-reference placement can still limit accuracy.

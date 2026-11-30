# Real Measurement + Simple Size Form — Updated Build

## Changes
- Primary Automatic Garment Inspection page now allows creating a new Shirt S/M/L/XL standard and changing the active one directly inside the expanded **Set / change garment size, body length, chest width and allowed difference** section.
- Quick-test targets default to 70 cm body length and 52 cm chest width for demonstration; enter your actual targets and tolerance. No manufacturer's approval or factory-release claim is implied.
- The **Measurement Studio** contains only Capture, Calibrate, Measure, and Review & export. The duplicate Advanced manual review garment tab was removed. Automatic inspection remains its own sidebar page.
- **Real Measurement** now uses the **same automatic flat-lay T-shirt geometry engine** used by AI Image Demo. No manual shirt landmark points are needed for supported T-shirt silhouettes.
- Real Mode supports automatic detection of the app's printable 5 cm ArUco reference photographed beside the shirt, on the same plane. The user must confirm that the marker's printed black square physically measures 5.0 cm and the marker is on the shirt's plane. The app rectifies the frame before taking measurements and uses a physical, independent scale.
- Without a detected, confirmed reference, the Real Mode output shows whatever pixel geometry was detected and returns INCOMPLETE rather than inventing physical centimeters.
- Real Mode results remain **TEST** results on an operator-defined standard. The automatic silhouette measurement paths are only estimates; this release does **not** certify the manufacturer high-shoulder body length or chest width protocol on physical fabric.
- Changing uploaded images clears cached results and the prior marker-size confirmation. A session can process multiple garments sequentially using the same chosen standard.

## How to run
Run from the extracted project directory using an environment with the full requirements installed:

```powershell
python -m streamlit run app.py
```

In **Automatic Garment Inspection**:
1. Open **Set / change garment size, body length, chest width and allowed difference** to enter shirt size, cm targets and common ± tolerance. Click **Use This Standard**. You may also explicitly select an existing standard.
2. For generated pictures, choose **AI Image Demo — Automatic Measurement**, enter *simulated pixels per cm*, upload one shirt, and inspect. These results are not physical.
3. For a physical photo, choose **REAL MEASUREMENT** and download the 5 cm calibration marker. Print it at *Actual size 100%*, verify its black square with a physical ruler, and lay it on the same flat table beside the garment. Photograph both directly overhead, confirm the printed size, upload the image and click **Automatically Inspect**.
4. Without the marker, Real Mode still shows supported pixel lengths but **INCOMPLETE** for physical pass/fail. A garment target (e.g. 70 cm) CANNOT be used to calibrate the same garment and independently verify its length.
5. Save your inspection, then choose **Add Next Garment**; the active standard is retained.

## Verification performed here
- Focused tests covering the Real Mode marker flow, saved source image, automatic demo flow, session resume, and Measurement Studio navigation: **68 passed**.
- Full project suite in the project test environment: **189 passed, 1 skipped**.
- Headless Streamlit AppTest confirmed that an image without the printed marker retains pixel evidence and cannot produce physical centimetre values, while a marker must be explicitly confirmed before physical measurements are enabled.
- A generated marker fixture checked code-path consistency. No physical print-and-ruler validation or browser automation was performed for this ZIP update. These tests do not establish physical measurement accuracy.
- Calibration with one coplanar marker can still be inaccurate if the garment is wrinkled, elevated above the marker, or viewed obliquely. Verify the printed target with a physical ruler and compare garment measurements with independent physical measurements before factory use.
- The silhouette algorithm remains a constrained T-shirt approximation and may return INCOMPLETE for poor contrast, cropping, folds, multiple garments, or non-T-shirt silhouettes. It is not trained industrial garment landmark detection and has not been validated against manufacturer POM ground truth.
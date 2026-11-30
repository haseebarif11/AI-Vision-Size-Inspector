# Demo Auto-Measurement Verification

## Scope and provenance

The new **AI Image Demo — Automatic Measurement** mode runs a separate, pixel-first engine (`demo-flatlay-tshirt-scanline-v1`). The existing real-measurement workflow and its strict topology checks remain separate. These are image-derived approximations for simulated workflow testing, not exact manufacturer POMs, physically verified measurements, or production QC.

Every simulated result is labelled **DEMO ESTIMATE — NOT PHYSICALLY VERIFIED.** The operator supplies the simulated px/cm factor. It is never inferred from the standard’s target measurements. The demo stores that factor on the active inspection session and carries it into later garments in that session.

## Supplied flat-lay images

The standalone CLI processed the existing navy and white shirt assets at their original resolutions. Pixel values below were computed from image geometry and the algorithm’s endpoints, independently of the selected 70 cm / 52 cm targets.

| Image | Resolution | Segmentation | Body length | Chest width | Diagnostic |
|---|---:|---|---:|---:|---|
| `navy_user_original.png` | 1312 × 1199 | One principal component; supported silhouette | 983 px | 803 px | Moderate confidence; sleeve transition 0.204 |
| `white_flat_lay_sample.jpg` | 1800 × 2400 | One principal component; supported silhouette | 1557 px | 761 px | Moderate confidence; sleeve transition 0.323 |

Body length uses a fixed upper-body reference 14% down from the top of the silhouette and a lower hem reference. Chest width is selected from the stable horizontal-width region after the sleeve-to-torso narrowing. It excludes sleeve tips and is an approximation, not an exact factory POM.

### Navy shirt evidence

Original:

![Navy shirt original](MODEL_INTEGRATION_ARTIFACTS/demo_verification/navy_user_original_original.png)

Segmentation mask:

![Navy shirt segmentation](MODEL_INTEGRATION_ARTIFACTS/demo_verification/navy_user_original_mask.png)

Annotated endpoints (red: body length; blue: chest width):

![Navy shirt measurements](MODEL_INTEGRATION_ARTIFACTS/demo_verification/navy_user_original_annotated.png)

Diagnostic JSON: [`navy_user_original_diagnostics.json`](MODEL_INTEGRATION_ARTIFACTS/demo_verification/navy_user_original_diagnostics.json).

### White shirt evidence

Original:

![White shirt original](MODEL_INTEGRATION_ARTIFACTS/demo_verification/white_flat_lay_sample_original.png)

Segmentation mask:

![White shirt segmentation](MODEL_INTEGRATION_ARTIFACTS/demo_verification/white_flat_lay_sample_mask.png)

Annotated endpoints:

![White shirt measurements](MODEL_INTEGRATION_ARTIFACTS/demo_verification/white_flat_lay_sample_annotated.png)

Diagnostic JSON: [`white_flat_lay_sample_diagnostics.json`](MODEL_INTEGRATION_ARTIFACTS/demo_verification/white_flat_lay_sample_diagnostics.json).

## Regression coverage

Deterministic and supplied-image tests cover white fabric on gray, navy fabric on light, resize scaling, slightly angled sleeves, no garment, multiple garments, poor contrast, simulated QC pass/fail/incomplete, SQLite persistence, report output, and preservation of available pixel estimates when the simulated scale is absent. The existing repository tests also cover sequential session standard retention and the real pipeline’s calibration behavior.

Full project pytest results: **189 passed, 1 skipped**. No test failures.

## End-to-end browser acceptance

The Streamlit UI was exercised in a browser with an isolated SQLite database and the quick-test Shirt M standard (Body Length 70 ±1 cm; Chest Width 52 ±1 cm). No landmarks or manual points were entered.

- Navy image: 983 px body length; 803 px chest; at 15.8 simulated px/cm, 62.22 cm and 50.82 cm. Both dimensions correctly failed the selected tolerance, so the result was `SIMULATED FAIL`.
- White image: 1557 px body length; 761 px chest; at 15.8 px/cm, 98.54 cm and 48.16 cm. Both dimensions correctly failed, so the result was `SIMULATED FAIL`.
- Segmentation masks and annotated measurement endpoints appeared in the UI.
- The browser saved both demo inspections to the same isolated SQLite session. The second garment retained the selected standard and the Add Next Garment control reset the upload. The operator scale (15.8 px/cm) persisted from the first garment through the second using the session database field.
- Inspection History showed 2 of 2 saved records. The detail view reported both simulated values and statuses.
- Browser-generated PDF and CSV exports were downloaded and inspected. The PDF included the demo warning and white-shirt values; CSV included status, engine provenance, and pixel evidence.

Browser result: **passed**. Test databases and their generated inspection folders were removed after acceptance; the user�s default database was preserved.

## Failure cases and limitations

The engine abstains when foreground contrast is insufficient, a principal garment-sized component is missing, multiple substantial components make one-shirt geometry ambiguous, the component is not upright, or the scanline profile cannot support a stable torso and hem reference. Partial geometry can retain one supported dimension while reporting the other as unavailable.

The current demo targets simple, single, vertically oriented flat-lay T-shirts with a contrasting background. It does not claim compatibility with arbitrary garments, overlapping items, patterned backgrounds, folded garments, or severe perspective. Different crops and image resolutions can have different pixel scales; a shared px/cm factor should only be used for comparable capture setups. Synthetic tests verify algorithm behavior, not real-world measurement accuracy.

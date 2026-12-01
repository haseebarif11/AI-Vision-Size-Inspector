# AI Image Demo — Trousers

This release extends **AI Image Demo — Automatic Measurement** from upright flat-lay T-shirts to **upright flat-lay trousers**. The Real Measurement pipeline remains limited to shirts and is unchanged.

## What is supported

- **Overall Length**: an approximate vertical waistband-to-lowest-hem drop (not an outseam stitch trace).
- **Flat Waist Width**: an approximate straight horizontal span across the upper waistband.
- Two lower legs must be visible, with one clear garment on a reasonably contrasting background.
- Automatic mask, two measurement lines, pixel values, simulated centimeters, PASS/FAIL/INCOMPLETE, saved SQLite history, PDF and CSV.

**Not automatically supported:** inseam length, outseam seam-path length, rise, hip, thigh, knee, and cuffs. The demo mode will ask for a two-POM quick-test standard rather than incorrectly treating unsupported POMs as measured. This is a demo approximation and does not establish production accuracy.

## Try the controlled test images

1. Run `python -m streamlit run app.py`.
2. Open **Automatic Garment Inspection** and select **AI Image Demo — Automatic Measurement**.
3. Create a QUICK TEST standard: **TROUSER**, size **32** (or another label), **Overall Length 100 cm**, **Flat Waist Width 33.5 cm**, common tolerance **±1 cm**. Select **Direct** (not doubled circumference) measurement basis. These are illustrative values, not manufacturer standards.
4. Enter **7.5 simulated pixels/cm**, then upload `tests/fixtures/trouser_demo/01_TROUSER_32_EXPECT_PASS.png`. Expect **SIMULATED PASS** with overall length ~99.73 cm and waist ~33.47 cm.
5. Save, click **Add Next Garment**, upload `02_TROUSER_32_EXPECT_FAIL.png`. Keep the SAME standard and 7.5 px/cm scale. Expect **SIMULATED FAIL** due to excess waistband width (~38.27 cm).
6. Inspect session history and PDF/CSV reports.

Do not switch to Real Mode for uncalibrated AI images. A simulated pixel scale is not an independent physical scale.

## Verification

- `pytest -q tests/test_demo_trouser_measurement.py tests/test_demo_garment_measurement.py tests/test_simple_garment_standards.py tests/test_measurement.py tests/test_station_calibration.py tests/test_failures.py tests/test_auto_real_shared_geometry.py` → **76 passed** in this environment.
- Two existing navy AI flat-lay trouser images also generated length and waistband candidates.
- SQLite save, PDF generation, and CSV export validated in regression tests.
- Full browser workflow not independently executed (Streamlit absent from this runtime).
- No claim of physically verified measurement accuracy or commercial production fitness.

# Garment inspection

For REAL MEASUREMENT and SIMULATION mode behavior, calibration limits, landmark coverage and the repeatable physical validation procedure, see [Garment Measurement Modes and Validation](GARMENT_MEASUREMENT_MODES.md).

## Standard-based sequential inspection sessions

An operator starts a session by selecting an approved shirt or trouser chart version. The session stores its active chart in SQLite and the Streamlit session state. Each image is uploaded or captured separately and creates one independently identified inspection. There is no expected garment quantity and no fixed photo count. Use **Add Next Garment** to continue with the same active chart, or **Change Standard** to explicitly apply another approved chart to later inspections. Each saved inspection retains its exact chart version and complete measurement evidence; later chart revisions do not recalculate history.

Session name, batch, operator and notes are optional. **Resume Session** restores the active chart and prior saved inspection list after a browser or application restart. **View Inspection History** shows per-garment IDs, status, time and standard version. **Finish Session** records the completed session after at least one saved inspection. Each garment remains available in Inspection History for its PDF and existing report/export tools. The saved session's total and PASS/FAIL/INCOMPLETE counts are shown at the top.

After saving, **Add Next Garment** clears the prior image, manual landmark selections and per-image calibration. A verified fixed-station profile remains configured and is checked against the new frame by the existing calibration safeguards. Uploaded-image calibration is never reused for another garment.

In **Measurement Studio → Garment inspection**, start or resume a session with an approved standard first. Capture or upload one image at a time, calibrate it, and select **Measure and Evaluate**. Review the measurements and choose **Review and Save** before using **Add Next Garment**.

1. Lay one garment upright on the table with the waistband or collar at the top, the full outline visible, and the sleeves or legs separated. Use a background that contrasts with the garment. Left and right refer to the sides of the working image. Use the view and orientation approved for that chart.
2. For a per-image scale, enter an independently measured physical reference in **Calibrate** and confirm it on the garment tab. Two-point scale requires an overhead camera.
3. Confirm the category, visible side and condition of the garment. Enter a reason when correcting a conflicting category suggestion. If the garment appears clipped, merged, or overlaps another garment, retake the image. Select the catalog product, approved chart and declared SKU.
4. Review all landmarks and paths on the garment image. Select a POM to accept supported points, place replacements, or mark the dimension unavailable. For a trouser rise, inseam or outseam, trace and confirm the actual visible sewn seam. For a manual offset POM, mark its reference point first and put both endpoints on the prescribed row. Back rise requires the back face and a visible seam. Use separate approved chart scopes if both sides must be inspected.
5. Review the declared-size decision and size suggestion. Save with an operator name and optional batch. Open **Inspection History** to review the stored evidence or download its PDF. **Analytics** has garment breakdowns using the selected date range and batch.

## Automatic and manual measurement coverage

The OpenCV baseline provides outline guides and can propose visible boundary widths. Chest, neck, body length, thigh and knee require protocol anchors from a compatible named landmark model or manual selection. For a sleeve guide, select the sleeve and verify that both proposed points match the visible shoulder seam and outer cuff, or mark the correct endpoints manually. Trouser rises, inseam and outseam require a confirmed manual trace of the actual seam. The application withholds unreviewed or unavailable points from the physical decision. There is no numeric confidence for contour rules.

For shirts, use the image-left and image-right sides. The optional chart identifiers for opening width are `sleeve_opening_width_left` and `sleeve_opening_width_right`. Use a direct flat width from the outer cuff corner to the inner cuff corner. The existing `sleeve_length_left` and `sleeve_length_right` use a straight distance from shoulder seam join to outer cuff. If the manufacturer specifies a traced route along a visible sewn seam, approve `sleeve_seam_length_left` or `sleeve_seam_length_right` and trace the route manually. Set required status, targets, and tolerances from the manufacturer’s specification.

The complete versioned POM definitions live in `core/garment_protocol.py`. Approve a chart only when its manufacturing procedure agrees with these definitions, including flange and seam placement, side choice and whether a width is direct or doubled.

## Chart approval and input format

Create the product and its active size SKUs in **Product Catalog**. Set a private `GARMENT_CHART_ADMIN_TOKEN` on the server or in the local `.env` before launching the app. In **Garment inspection → Import and approve size charts**, load a single chart and review the resolved product, SKU mapping and POMs. Enter the manufacturer's approval reference, administrator name and credential, then confirm the displayed version. A chart marked **NON-PRODUCTION EXAMPLE** or using an example code or SKU cannot be approved. Each new revision requires a fresh import and approval.

A JSON chart has top-level string fields `code`, `version`, `category`, `brand`, `manufacturer`, `customer`, `style`, `fit_system`, `fit_type`, `effective_date` (ISO YYYY-MM-DD), and `protocol_version` (`flat-garment-v1`). Set `category` to `SHIRT` or `TROUSER`. Add an `entries` array whose objects contain the exact catalog `sku`, its `size` label and a `dimensions` array. Each dimension contains:

| Field | Value |
| --- | --- |
| `dimension` | A canonical POM key in `core/garment_protocol.py` |
| `target_cm` | Positive physical target |
| `lower_tolerance_cm`, `upper_tolerance_cm` | Separate nonnegative tolerances |
| `unit` | `cm` |
| `required` | Boolean |
| `offset_cm` | Approved distance for offset POMs. Omit or leave blank for other POMs. |
| `basis` | `direct` or `double_flat` for a POM that supports flat width doubled to circumference |

CSV uses one row per SKU and dimension. Its header is:

```csv
code,version,category,brand,manufacturer,customer,style,fit_system,fit_type,effective_date,protocol_version,sku,size,dimension,target_cm,lower_tolerance_cm,upper_tolerance_cm,unit,required,offset_cm,basis
```

Repeat identical chart metadata on every row and use `true` or `false` in `required`. JSON and CSV may include `usage` with `PRODUCTION` or `NON-PRODUCTION EXAMPLE`. Each chart must require at least two POMs and every size must use the same POMs, mandatory flags, offsets and bases. Use the [shirt and trouser examples](examples/size_charts) to see the format. Imports use existing SKUs.

## Size recommendation

A chart size matches only when all its mandatory POMs fall within their inclusive lower and upper limits. The ranking lists matching sizes first, then sorts by mandatory tolerance violations and mean absolute deviations normalized by the tolerance on the measured side. Zero-tolerance POMs use the target as the ranking divisor. Multiple valid sizes return **AMBIGUOUS** with a leading size if the leading scores differ. Zero valid sizes return **NO MATCH**. Missing calibration or mandatory values return **INSUFFICIENT DATA**. The existing tolerance engine evaluates the declared SKU separately. Optional measures stay visible and do not set the overall result.

## Optional detector integration

The studio can load validated local instance, category and named landmark models through the manifest. See [local model setup](GARMENT_MODEL_SETUP.md) for the artifact and tensor contracts. The app reports missing or incompatible models and retains the OpenCV and manual review workflow. No trained checkpoints are bundled.

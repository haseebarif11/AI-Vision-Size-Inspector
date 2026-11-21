# Garment inspection

In **Measurement Studio**, use **Capture** and **Calibrate**, then open **Garment inspection** and select **Analyze garment**. Uploads, camera snapshots, video frames and compatible station profiles use the existing studio controls.

1. Lay one garment upright on the table with the waistband or collar at the top, the full outline visible, and the sleeves or legs separated. Use a background that contrasts with the garment. Left and right refer to the sides of the working image. Use the view and orientation approved for that chart.
2. For a per-image scale, enter an independently measured physical reference in **Calibrate** and confirm it on the garment tab. Two-point scale requires an overhead camera. For a station, use the active, independently verified profile for its matching camera and frame. A nominal printed target or paper size alone does not qualify.
3. Confirm the category, visible side and condition of the garment. Enter a reason when correcting a conflicting category suggestion. If the garment appears clipped, merged, or overlaps another garment, retake the image. Select the catalog product, approved chart and declared SKU.
4. Review all landmarks and paths on the garment image. Select a POM to accept supported points, place replacements, or mark the dimension unavailable. For a trouser rise, inseam or outseam, trace and confirm the actual visible sewn seam. For a manual offset POM, mark its reference point first and put both endpoints on the prescribed row. Back rise requires the back face and a visible seam. Use separate approved chart scopes if both sides must be inspected.
5. Review the declared-size decision and size suggestion. Save with an operator name and optional batch. Open **Inspection History** to review the stored evidence or download its PDF. **Analytics** has garment breakdowns using the selected date range and batch.

## Automatic and manual measurement coverage

The OpenCV baseline provides outline guides and can propose visible boundary widths. Chest, neck, body length, thigh and knee require protocol anchors from a compatible named landmark model or manual selection. Shoulder/sleeve joins also require named model landmarks or manual points. Trouser rises, inseam and outseam require a confirmed manual trace of the actual seam. The application withholds unreviewed or unavailable points from the physical decision. There is no numeric confidence for contour rules.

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

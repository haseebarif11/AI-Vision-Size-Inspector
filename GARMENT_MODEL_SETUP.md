# Local garment model setup

The garment tab automatically loads the server-configured manifest when the operator selects **Analyze garment**. The standard app still works without optional inference packages. A missing or failed model is shown in the UI, where the operator can continue with the appropriate contour guides and manual measurements.

## Provision a validated model bundle

1. Obtain local, licensed ONNX artifacts for the roles below. Record the exact revision, SHA-256, license and training-data provenance, and verification against representative garments. Use the supplied manifest example as a format reference. The example paths, model labels, normalization, hashes and thresholds are placeholders.
2. Install the optional runner into the app environment with `python -m pip install -r requirements-models.txt`.
3. Copy [the manifest example](examples/garment-model-manifest.json.example) outside the public repository, update each configured role, and set `GARMENT_MODEL_MANIFEST` in the local environment or `.env`. Paths inside the manifest can be absolute or relative to its directory. Use self-contained ONNX files with embedded tensors. Publish approved artifacts separately from the source ZIP.
4. Validate the configured bundle on independently annotated garments before using its suggestions in production. Select the garment category, verify the POM points or make corrections, and apply a chart approved for the actual product. The UI shows the model label and score separately from the operator's confirmed category.

## ONNX input and output contracts

All roles take one float32 `[1,3,H,W]` RGB tensor. The app resizes to the declared `input_size` in width/height order, then divides by 255 and applies the per-channel `mean` and `std`. The classifier and landmark roles receive the bounding crop of the selected mask, with its background set to white. Use artifacts exported for this preprocessing and verify native label and coordinate parity. A graph with a different tensor or preprocessing contract needs a compatible adapter or a validated export.

| Role | Required outputs and settings |
| --- | --- |
| `instances` | Named mask probabilities shaped `[1,N,H,W]` at full model input field of view, and instance scores `[1,N]` in [0,1]. Return one proposal per garment after deduplication inside the model or export pipeline. The app resizes masks to the working frame and requires one valid unambiguous garment. Additional proposals or excluded calibration pixels cause abstention. |
| `classifier` | Named `[1,C]` class outputs with explicit `scores` setting of `logits` or `probabilities`. The ordered `labels` must match the graph. Shirt/short-sleeve top/long-sleeve top map to SHIRT and trouser/trousers to TROUSER. Other labels, low scores and small top-two margins lead to manual classification. |
| `landmarks` | Named `[1,K,3]` coordinate output. Each row contains normalized crop x, y and a visibility or confidence score in [0,1]. Use canonical POM anchor names and `null` for unused positions in `labels_by_subtype`. The app uses a subtype map only when classification and operator confirmation agree. A category map can cover operator selections. List validated `views` as `Front` and/or `Back`. The default is `Front`. |

Landmark names follow [the POM source](core/garment_protocol.py). For offset spans use `left_lower_armhole` and `right_lower_armhole` for chest, `body_hem_datum` for shirt waist, `waistband_datum` for hip, and `crotch_junction` for thigh or knee. The engine applies chart offsets on the calibrated image plane. A missing anchor, mask boundary, or valid scale makes that measurement unavailable until the operator can mark the required evidence.

The reviewed GarmentIQ repository publishes a classifier candidate and a PyTorch HRNet landmark checkpoint. The generic instance and landmark adapters require the contracts in the table. The published HRNet `.pth` needs an approved compatible adapter or export and verified label map. No GarmentIQ checkpoint or other trained weight is part of this release. The ONNX runtime smoke fixture uses generated constant tensors and verifies plumbing only.

## Visible seams and chart examples

Only a manually traced and explicitly confirmed visible seam can supply front rise, back rise, inseam or outseam in this version. Contour seam guides stay visible for reference. If the seam is hidden or an anchor is uncertain, mark that dimension unavailable.

The files under [examples/size_charts](examples/size_charts) are **NON-PRODUCTION EXAMPLES** in CSV and JSON for both categories. The importer previews these examples and refuses to approve them. Create a production chart with real catalog SKUs, a reviewed protocol and tolerances, and enter the manufacturer's approval reference with the administrator credential. Older approved chart versions remain in history.

For shirt sleeve length, the named-landmark adapter uses `left_shoulder_join` and `left_outer_cuff`, or their `right_*` counterparts. Sleeve opening adds `left_inner_cuff` and `right_inner_cuff` when supported by the installed weights. Map these names to **image-left and image-right** in the manifest. Confidence is displayed only when the adapter supplies a score. A model with endpoint outputs leaves the reviewed sleeve seam polyline to the operator.

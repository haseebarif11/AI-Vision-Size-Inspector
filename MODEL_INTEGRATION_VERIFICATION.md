# GarmentIQ Model Evaluation and Integration Decision

**Evaluation date:** 2026-11-30  
**Application commit at evaluation:** `6eba6d65f462647b48e9eed24440d609e9e671d6`  
**Decision:** The standalone trained-model evaluation succeeded, but the model is **not integrated into the production app**. The available evidence does not clear the commercial training-data rights, protocol-validation, and runtime gates described below. This report does not claim a production-ready automatic workflow.

## Scope and method

GarmentIQ was cloned and installed in `.garmentiq-eval`, an isolated Python 3.13.17 environment. No app source, database, standards, exports, or inspection history were modified. The tests loaded the upstream HRNet pose model and BiRefNet garment segmentation model and ran the upstream `detect`, `extract`, `refine`, and `derive` paths on its included examples and the supplied navy shirt image.

The evaluation artifacts are in [`MODEL_INTEGRATION_ARTIFACTS/`](MODEL_INTEGRATION_ARTIFACTS/). They include originals and output overlays with the predicted landmarks and segmentation. The navy image dimensions were 1312 × 1199 px.

## Source, checkpoints, and rights

- Upstream code: [GarmentIQ GitHub](https://github.com/lygitdata/GarmentIQ), checkout `6eba6d65f462647b48e9eed24440d609e9e671d6` (package version 0.0.4.11). Its `pyproject.toml`, README, and `LICENSE` declare MIT for the code.
- HRNet weights: [`lygitdata/garmentiq` on Hugging Face](https://huggingface.co/lygitdata/garmentiq), file `hrnet.pth`, 255,088,930 bytes, SHA-256 `5b29ada40632cb5ce1aaa38e4896054329c42d0f6c6649a5b9d0b53e41ee04f6`; Hugging Face metadata lists MIT. The recorded model repo revision was `5f02016e9ad3a4aa171fa9199423a437170f5afe`.
- Segmentation weights: [`lygitdata/BiRefNet_garmentiq_backup`](https://huggingface.co/lygitdata/BiRefNet_garmentiq_backup), `model.safetensors`, 444,473,596 bytes, SHA-256 `9ab37426bf4de0567af6b5d21b16151357149139362e6e8992021b8ce356a154`; Hugging Face metadata lists MIT. Recorded revision: `5f1a10e72d46e2f596e010ca8a0b6896b0ed1d03`.
- GarmentIQ's paper describes HRNet training using DeepFashion2. The [DeepFashion2 maintainers state](https://github.com/switchablenorms/DeepFashion2/issues/3) that the dataset is for non-commercial research and that a commercial license is unavailable. The weights' MIT metadata does not settle rights to commercially deploy a model trained on that data. No separate written commercial authorization for this checkpoint or its training data was found. **Commercial deployment requires rights-holder clarification.** This is a rights-risk finding, not legal advice.

## Checkpoint loading and inference

The HRNet checkpoint was a real binary and loaded successfully: **1,754 of 1,754 tensors matched**, with no missing or mismatched model tensors. CPU model load took 1.75–2.16 seconds in recorded runs. HRNet inference was about 1.1–2.3 seconds per image after load. BiRefNet loaded successfully in 2.5–4.6 seconds; segmentation on the supplied navy image took **43.86 seconds on CPU**. The machine has an NVIDIA RTX 3050 6 GB, but this isolated environment had CPU-only PyTorch (`2.15.0+cpu`), so GPU performance was not measured.

### Supplied navy shirt

HRNet ran as `short sleeve top`, returned 25 landmarks, and GarmentIQ's mask refinement and derivation produced a neck-to-hem line. Coordinates are in the original 1312 × 1199 image coordinate frame.

| Landmark | Coordinate (x, y) px | Confidence |
| --- | ---: | ---: |
| `neck_left_outer` (ID 2) | (536, 25) | 0.882 |
| `shoulder_left_top` (ID 7) | (301, 115) | 0.887 |
| `armpit_left` (ID 12) | (254, 453) | 0.679 |
| `armpit_right` (ID 20) | (1038, 486) | 0.740 |
| `cuff_right_outer` (ID 23) | (1256, 316) | 0.947 |
| `shoulder_right_top` (ID 25) | (992, 108) | 0.888 |
| derived hem point (ID 26) | (536, 1163) | derived from mask and garment instructions |

The measured neck-to-derived-hem pixel distance is **1,138 px**. The model's native chest is the distance between its armhole points, **784.7 px**. To illustrate the app's separate protocol (2.5 cm below the lower armhole), the experiment supplied an explicit *assumed* scale of 10 px/cm, placed the offset row 25 px below the lower of the two armhole points, and measured the torso-only mask span as **782 px**. That chest value is conditional on the assumed scale and the image being upright; it is not an independently validated measurement or a real centimeter result. No physical scale/reference was present in the image.

### Other images

- GarmentIQ sample `cloth_2.jpg`, a white flat-lay short-sleeve top: HRNet detected neck, both shoulders, both armholes, and a cuff; keypoint confidence ranged from 0.681 to 0.946. Body length and mask geometry were available. HRNet inference was 1.72 seconds in one run. The segmentation output is included in the artifacts.
- GarmentIQ sample `cloth_1.jpg`, a worn short-sleeve top: the same requested landmark family was returned, with confidence 0.671–0.944. It is not a flat lay and therefore is not a suitable production measurement fixture. HRNet inference was 1.71 seconds.
- GarmentIQ sample `cloth_3.jpg`, a sleeveless dress run under its `short sleeve dress` instruction: it returned 29 points, including low-confidence cuff output (0.370) despite the item being sleeveless. This is an unsuitable/ambiguous case; the class/instruction and confidence need explicit eligibility handling. HRNet inference was 1.23 seconds.

The visual evidence is in the artifact directory. The overlays show the yellow mask boundary, green mask fill, red model landmarks, yellow neck-to-hem line, blue native armhole-to-armhole line, and magenta *assumed-scale* offset chest span.

## Measurement support and limitations

| POM | What the model provides | Evaluation conclusion |
| --- | --- | --- |
| Body length | Named neck-side point plus mask-derived hem point from the short-sleeve-top instruction | A plausible pixel endpoint pair was produced on the two flat-lay examples and the supplied navy shirt. The hem point is derived, not a trained keypoint. These samples do not establish measurement accuracy across production garments. |
| Chest width | Trained left/right armhole landmarks; GarmentIQ's native chest line joins these points | This is **not** the application's specified line 2.5 cm below the lower armhole. The offset line needs an eligible independent scale (real calibration or simulation assumption), then a torso-only mask intersection. The navy experiment yielded a candidate only after explicitly assuming 10 px/cm. It has not been validated against manually measured ground truth. |
| Shoulder width | Named shoulder-top landmarks | Candidate endpoints exist on tested tops; the exact app POM definition and production accuracy were not verified. |
| Sleeve lengths | GarmentIQ has sleeve/cuff landmarks and garment-specific derived points | Incomplete/asymmetric coverage in the tested short-sleeve instruction (right cuff observed; derived points may be mask-based). No claim of both-side production support. |

Confidence values are model scores, not calibrated probabilities of protocol correctness. Three example images are not an accuracy study. No known-size physical reference was included, so real-mode centimeters and real PASS/FAIL could not be tested independently. A flat garment with folds, occlusion, cropping, unusual necklines, long sleeves, or another product silhouette may fail or produce incorrect endpoints. GarmentIQ's class must be supplied to landmark detection; automatic app-side garment classification was not validated here.

## Integration decision

The pretrained detector demonstrably runs and produces plausible shirt landmarks. It does **not yet clear the bar for an app integration**:

1. The DeepFashion2 commercial-use restriction conflicts with the likely production use, and checkpoint metadata alone does not resolve it.
2. The required offset chest measurement is a derived segmentation intersection, not GarmentIQ's native chest POM. It was only demonstrated under an assumed 10 px/cm offset and has no ground-truth accuracy check.
3. CPU segmentation took 43.86 seconds for one 1312 × 1199 image. That is too slow for a normal interactive inspection workflow unless a supported GPU execution path or optimized runtime is validated.
4. The model bundle is roughly 700 MB before Python runtime dependencies. Installing and loading this stack in the existing app was intentionally not attempted while the rights and runtime gates remain unresolved.

Therefore **no model adapter, weights, or application changes were made**. The existing app, SQLite history, standards, exports, and production checks remain untouched. GarmentIQ did not fail to load; the decision is that this evaluation does not establish rights-cleared, accurate, sufficiently responsive production measurements. TeeSize was not evaluated because GarmentIQ did produce actual inference and this report has not established that a technically suitable GarmentIQ deployment is impossible; substituting a GPL-3.0 model would not resolve the missing accuracy and licensing decisions without its own full evaluation.

## Verification status

- [x] Isolated source checkout and environment.
- [x] Inspected upstream model code and garment-specific measurement instructions.
- [x] Verified HRNet checkpoint size, SHA-256, successful load, and all tensor keys matched.
- [x] Ran actual landmark inference on the supplied navy shirt, another flat-lay top, and an unsuitable sleeveless garment.
- [x] Saved original, landmark, and segmentation images for those examples.
- [x] Calculated candidate pixel geometry and documented the scale dependency of the offset chest POM.
- [ ] Real-mode conversion against an independently verified reference: no reference in the supplied image.
- [ ] Simulation PASS/FAIL and real PASS/FAIL: not appropriate to claim from these visual inference experiments; no app adapter was implemented.
- [ ] SQLite save, PDF/CSV provenance, and Streamlit upload flow: not exercised because the app was not changed or integrated.
- [x] Existing application regression suite: `180 passed, 1 skipped` (`.codex-test-venv\\Scripts\\python.exe -m pytest -q`, 47.35 seconds). This validates the unchanged app baseline; it does not validate an integrated GarmentIQ workflow.

### Reproduction artifacts

The isolated clone, environment, model downloads, and evaluator were temporary and are not part of the application or this commit. The `MODEL_INTEGRATION_ARTIFACTS/` directory contains only test images and visual evidence, not model weights. The original navy test image was supplied by the user.

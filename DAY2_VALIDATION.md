# Day 2 Quality Control & Systems Validation Manual

This manual provides the step-by-step procedures for human verification, industrial compliance testing, and operational acceptance of the Day 2 Local Management System and Quality Inspection Platform.

---

## 1. Environment & Database Verification

1. **Verify Python compilation:**
   ```bash
   python -m compileall app.py core database ui tests config scripts
   ```
   *Expected outcome:* All files compile cleanly with zero syntax errors.

2. **Verify test suite:**
   ```bash
   python -m pytest -q
   ```
   *Expected outcome:* 190 tests pass.

3. **Verify SQLite foreign keys:**
   SQLite connections initialize with `PRAGMA foreign_keys = ON;`. Attempting to delete a product variant with referenced inspections will raise a database constraint error rather than leaving orphaned records.

---

## 2. Product Management Workflow (Step-by-Step)

1. Launch application:
   ```bash
   streamlit run app.py
   ```
2. Navigate to **More tools** $\rightarrow$ **Product Catalog**:
3. **Register Product:**
   - Go to `➕ New Product` tab.
   - Enter Item Code (e.g., `SS-002`), Product Name (e.g., `Pro Athletic Tee`), Category (`sportswear`).
   - Click `Create Product`. Verify it appears under `📦 Product Catalog`.
   - Attempt to register the exact same Item Code `SS-002` again. Verify that the UI displays a duplicate prevention error.
4. **Add Variants:**
   - Switch to `🏷️ Product Variants` tab.
   - Select `Pro Athletic Tee (SS-002)`.
   - Add sizes: `S`, `M`, `L`, `XL`.
   - Assign SKUs (e.g., `SS-002-S`, `SS-002-M`). Verify uniqueness is enforced.
5. **Edit & Archive Product:**
   - Under `📦 Product Catalog`, expand the product card.
   - Update the description or category and click `Save Changes`.
   - Switch to `🗄️ Archiving & Integrity` tab. Confirm archive. Verify that archived products no longer appear in active inspection dropdowns but retain all historical records.

---

## 3. Standards Management & Immutability Verification

1. Navigate to **More tools** $\rightarrow$ **Product Standards**:
2. **Create Draft Standard:**
   - In `➕ Create Specification` tab, select variant `SS-002-M`.
   - Set Standard Name: `Athletic Fit Standard`, Revision: `01`.
   - Define initial dimensions:
     - Chest width: Target 52.0 cm, Tol: ±1.0 cm
     - Body length: Target 70.0 cm, Tol: ±1.0 cm
     - Sleeve length: Target 64.0 cm, Tol: ±1.0 cm
     - Shoulder width: Target 45.0 cm, Tol: ±0.5 cm
   - Click `Create Specification (Draft)`.
3. **Approve Standard:**
   - View specification in `📋 Approved Specifications` tab.
   - Enter Approver Name (e.g., `QC Lead`) and submit approval.
   - Verify status becomes `APPROVED` and lock badge appears.
4. **Verify Immutability:**
   - Once approved, direct editing of dimensions is disabled.
   - Click `Create New Revision from Rev 01`. Verify a branched `Rev 02` is created in `DRAFT` status ready for modification.
5. **Data Exchange (JSON/CSV):**
   - In `📥 / 📤 JSON & CSV Exchange` tab, select the approved specification and download as JSON or CSV.
   - Verify that the downloaded file conforms to format specifications.
   - Upload the file through the import validator and verify round-trip integrity.

---

## 4. Operational Inspection Workflow (11 Steps)

The operational flow executes directly in **Automatic Garment Inspection** or **Measurement Studio**:

- **Step 1 (Standard):** Select Product, Size Variant, and Active Approved Specification.
- **Step 2 (Capture):** Capture or upload the garment image.
- **Step 3 (Calibration):** Verify calibration status. If uncalibrated, real centimetres remain hidden and dimensional PASS is refused.
- **Step 4 (Detection):** Vision engine detects the primary object silhouette.
- **Step 5 (Segmentation):** Segmented outline is reviewed; border clipping or poor contrast triggers warnings.
- **Step 6 (Measurement):** Computer vision extracts chest width, body length, sleeves, and shoulders from silhouette landmarks.
- **Step 7 (Review):** Operator verifies detected values against physical reference.
- **Step 8 (Tolerance Check):** Decision engine calculates signed deviation and evaluates tolerance bounds.
- **Step 9 (Decision):** Platform computes PASS, FAIL, or INCOMPLETE along with the documented compliance score.
- **Step 10 (Persistence):** Operator inputs Batch, PO, WO, and Line; record and images are transactionally saved to disk.
- **Step 11 (Certificate):** System renders high-contrast annotated overlay and generates an audit-ready PDF report via ReportLab.

---

## 5. Decision Engine Reference Validation Cases

| Test Case | Target (cm) | Tolerance (cm) | Permitted (cm) | Actual (cm) | Expected Result | Deviation (cm) |
|---|---|---|---|---|---|---|
| In-tolerance nominal | 52.0 | ±1.0 | 51.0 – 53.0 | 52.3 | **PASS** | +0.30 |
| Lower boundary exact | 52.0 | ±1.0 | 51.0 – 53.0 | 51.0 | **PASS** | -1.00 |
| Upper boundary exact | 52.0 | ±1.0 | 51.0 – 53.0 | 53.0 | **PASS** | +1.00 |
| Upper limit exceeded (Concept PDF case) | 52.0 | ±1.0 | 51.0 – 53.0 | 53.2 | **FAIL** | +1.20 |
| Below lower limit | 52.0 | ±1.0 | 51.0 – 53.0 | 50.8 | **FAIL** | -1.20 |
| Uncalibrated scale | 52.0 | ±1.0 | 51.0 – 53.0 | None | **INCOMPLETE** | N/A |

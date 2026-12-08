# Phase 5.4 — AI Categorization Model Validation & Finalization Report

## 1. Scope & Strict Constraints Compliance
- Validated the already-trained Phase 5.3 artifact (`LogisticRegression_Calibrated`) on branch `feature/ai-categorization-validation`.
- No new model was trained, no train/test splits or thresholds were altered or tuned on holdout data, and no raw/processed datasets were modified.

## 2. Independent Reproduction of Corrected Phase 5.3 Metrics (451-Row Grouped Holdout)
| Metric | Saved Metadata (`categorization_metadata.json`) | Independent Reproduction (`validate_categorization.py`) | Notes |
| :--- | ---: | ---: | :--- |
| **Accuracy** | 88.25% | 88.25% | Exact match |
| **Balanced Accuracy** | 74.82% | 74.82% | Exact match |
| **Macro Precision** | 79.06% | 79.06% | Exact match (`0.7906`); note discrepancy below vs `79.98%` |
| **Macro Recall** | 74.82% | 74.82% | Exact match |
| **Macro F1** | 75.66% | 75.66% | Exact match |
| **Weighted F1** | 87.33% | 87.33% | Exact match |
| **ECE (10 bins)** | 0.127740 | 0.127740 | Exact match |
| **Multiclass Brier Score** | 0.197023 | 0.197023 | Exact match |
| **High-Confidence Coverage** | 329/451 (72.95%) | 329/451 (72.95%) | Exact match |
| **High-Confidence Selective Accuracy** | 98.48% | 98.48% | High-confidence subset only; not a general guarantee |

### Documented Metric Discrepancy Audit (Section 10)
- **Observation:** The Phase 5.4 task brief listed `Macro precision: 79.98%`, whereas both `categorization_metadata.json`, `model_comparison.csv`, and this independent reproduction on `categorization_pipeline.joblib` measure **`79.06%` (`0.7906`)**.
- **Root Cause:** `79.98%` (`0.7998`) was the macro precision from the *pre-remediation* `cv=3` leaky calibration run (`4787e0a`). When commit `cf79e44` fixed calibration leakage using group-aware `StratifiedGroupKFold` splits, genuine held-out macro precision settled at **`79.06%`** (`0.7906`), while all other 9 metrics matched (`88.25%` accuracy, `74.82%` balanced accuracy/recall, `75.66%` macro F1, `87.33%` weighted F1, `0.127740` ECE, `0.197023` Brier, `329/451` coverage, `98.48%` selective accuracy). Original metadata was preserved without alteration.

## 3. Defects Discovered & Hardening Applied During Validation
1. **Probability & Artifact Integrity Checks:** Added explicit `ModelArtifactError` validation for missing/corrupted `.joblib` files, non-Pipeline objects, missing TF-IDF vocabulary, corrupted JSON metadata, class mismatches, and runtime validation of `NaN`/`Inf`/out-of-bounds/unnormalized `predict_proba` arrays in `ai-service/training/predict_categorization.py`.
2. **Transaction Type Compatibility Guard:** Added `resolve_backend_category()` in `ai-service/training/preprocessing.py` and optional `transaction_type` validation in `TransactionCategorizer.predict()` so `EXPENSE` entries predicting `Income / Salary` (or `INCOME` entries predicting `EXPENSE`-only categories) require user confirmation instead of silently causing backend `Category.type` conflicts.

## 4. Known Dataset & Model Limitations
- **Small dataset & single-user concentration:** `2,288` primary supervised rows (`1,216` unique normalized descriptions); not sufficient to claim broad production-grade generalization.
- **Source distribution gap (`D1` vs `D2`):** Dataset 2 (`daily_household_transactions`, `390` test rows) achieves `90.77%` accuracy, whereas Dataset 1 (`expense_data_1`, `61` terse personal-note test rows) achieves `72.13%` accuracy (`36.93%` macro F1).
- **Rare class (`Housing & Rent`):** Only `6` rows across `4` unique normalized groups total (`3` train / `3` test from 1 `'rent'` group -> `0.00%` holdout F1); inadequately evaluated and unsuitable for autonomous classification without additional training data.
- **Heterogeneous `Other / Miscellaneous`:** Holds diverse P2P transfers, fees, and misc expenses (`40.00%` recall / `56.00%` F1).
- **Masked & generic tokens:** Descriptions include anonymized placeholders (`Place 0`..`Place 5`, `Permanent Residence`).
- **Excluded cross-label collisions:** `2` ambiguous normalized groups (`5` rows: `'beer'` and `'water jar'`) were excluded from the primary benchmark and safely trigger abstention (`UNCERTAIN_ABSTAIN`).
- **Forecasting Zero-Day Preservation (Phase 5.2 continuity):** Zero values in `forecasting_daily_d2.csv` (`563/1,359` days) signify **no qualifying recorded expense**, not confirmed ₹0.00 spend.

## 5. Linked Validation Reports
- [model_artifact_validation_report.md](./model_artifact_validation_report.md)
- [prediction_edge_case_report.md](./prediction_edge_case_report.md)
- [confidence_abstention_validation.md](./confidence_abstention_validation.md)
- [category_mapping_validation.md](./category_mapping_validation.md)

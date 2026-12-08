# Phase 5.3 — Transaction Categorization Model Training & Evaluation Report

## 1. Dataset & Collision Audit
- **Input file:** `datasets/processed/categorization_data.csv` (2,293 rows)
- **Collision policy:** Excluded 2 ambiguous normalized-description groups (5 rows: `'beer'` and `'water jar'`) from the primary supervised benchmark (logged in `collision_audit.csv`).
- **Primary supervised rows:** 2,288 rows across 1,216 unique normalized description groups.

## 2. Leakage-Free Group-Aware Splitting
- **Method:** `StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)` (Fold 0 held out as untouched test split).
- **Train Split:** 1,837 rows / 969 unique normalized groups.
- **Test Split:** 451 rows / 247 unique normalized groups.
- **Group overlap between train & test:** `0` (verified programmatically).
- **Rare-class note:** `Housing & Rent` has only 6 total rows across 4 unique groups (3 in train, 3 rows / 1 group in test) — flagged as `INSUFFICIENT_SUPPORT (<5 test rows)` for statistical evaluation.

## 3. Training-Only TF-IDF Configuration Comparison (3-Fold Group CV)
| Model Family | TF-IDF Config | Best CV Macro F1 |
| :--- | :--- | ---: |
| LinearSVC | `unigram_no_stop_min1` | 0.7172 |
| LinearSVC | `bigram_no_stop_min1_10k` | 0.7139 |
| LinearSVC | `bigram_no_stop_min1_5k` | 0.7139 |
| LinearSVC | `bigram_eng_stop_min1_10k` | 0.7120 |
| LinearSVC | `bigram_no_stop_min2_10k` | 0.6849 |
| LogisticRegression | `unigram_no_stop_min1` | 0.7138 |
| LogisticRegression | `bigram_eng_stop_min1_10k` | 0.7109 |
| LogisticRegression | `bigram_no_stop_min1_10k` | 0.6984 |
| LogisticRegression | `bigram_no_stop_min1_5k` | 0.6984 |
| LogisticRegression | `bigram_no_stop_min2_10k` | 0.6886 |

## 4. Held-Out Grouped Test Evaluation Comparison
| Model | TF-IDF | C | Class Weight | CV Macro F1 | Test Acc | Bal Acc | Macro F1 | Weighted F1 | ECE (10b) | Brier |
| :--- | :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Model A: LogisticRegression (CV-Best) | `unigram_no_stop_min1` | 0.5 | `balanced` | 0.7138 | 0.8780 | 0.7570 | **0.7635** | 0.8802 | 0.3852 | 0.3873 |
| Model A2: LogisticRegression (Unweighted) | `bigram_eng_stop_min1_10k` | 10.0 | `None` | 0.7109 | 0.8670 | 0.7038 | **0.7275** | 0.8558 | 0.0656 | 0.1991 |
| Model A3: LogisticRegression (Sigmoid Calibrated) | `unigram_no_stop_min1` | 0.5 | `balanced` | 0.7138 | 0.8803 | 0.7530 | **0.7662** | 0.8712 | 0.1269 | 0.1969 |
| Model B: LinearSVC (CV-Best) | `unigram_no_stop_min1` | 0.1 | `balanced` | 0.7172 | 0.8780 | 0.7495 | **0.7517** | 0.8788 | N/A (non-prob) | N/A (non-prob) |

## 5. Selected Model: `LogisticRegression_Calibrated`
- **Test Accuracy:** 0.8803
- **Test Balanced Accuracy:** 0.7530
- **Test Macro Precision / Recall / F1:** 0.7998 / 0.7530 / **0.7662**
- **Test Weighted F1:** 0.8712

### Per-Class Held-Out Test Metrics (Selected Model)
| Canonical Category | Precision | Recall | F1 | Support | Adequacy |
| :--- | ---: | ---: | ---: | ---: | :--- |
| Dining & Takeout | 0.8296 | 0.9573 | 0.8889 | 117 | ADEQUATE_TEST_SUPPORT |
| Entertainment | 1.0000 | 0.8571 | 0.9231 | 21 | ADEQUATE_TEST_SUPPORT |
| Groceries | 0.9459 | 0.9545 | 0.9502 | 110 | ADEQUATE_TEST_SUPPORT |
| Healthcare | 0.9444 | 0.8947 | 0.9189 | 19 | ADEQUATE_TEST_SUPPORT |
| Housing & Rent | 0.0000 | 0.0000 | 0.0000 | 3 | INSUFFICIENT_SUPPORT (<5 test rows) |
| Income / Salary | 0.8889 | 0.8889 | 0.8889 | 18 | ADEQUATE_TEST_SUPPORT |
| Other / Miscellaneous | 0.8750 | 0.4000 | 0.5490 | 35 | ADEQUATE_TEST_SUPPORT |
| Shopping & Retail | 0.8125 | 0.8864 | 0.8478 | 44 | ADEQUATE_TEST_SUPPORT |
| Transportation | 0.9014 | 0.9412 | 0.9209 | 68 | ADEQUATE_TEST_SUPPORT |
| Utilities | 0.8000 | 0.7500 | 0.7742 | 16 | ADEQUATE_TEST_SUPPORT |

### Source-Aware Test Results (Post-Split Evaluation Only)
- **daily_household_transactions:** 390 test rows (10 classes present) -> Accuracy=0.9051, Macro F1 (present)=0.7915, Weighted F1=0.8999
- **expense_data_1:** 61 test rows (8 classes present) -> Accuracy=0.7213, Macro F1 (present)=0.3693, Weighted F1=0.6895

## 6. Confidence Calibration & Safe Abstention Behavior
- **Test prediction status counts:** `{'HIGH_CONFIDENCE': 341, 'REQUIRES_CONFIRMATION': 72, 'UNCERTAIN_ABSTAIN': 38}`
- **Selective accuracy on `HIGH_CONFIDENCE` predictions:** 0.9677
- LinearSVC raw hyperplane scores are NOT probabilities and are never presented as percentages.
- Logistic Regression probability outputs (`predict_proba`) are evaluated with 10-bin ECE and Brier Score; low-confidence / OOV / empty descriptions abstain (`Uncategorized`) or request top-3 user confirmation.

## 7. Collision Sensitivity Check (5 Excluded Rows)
| Description | True Row Label | Source | Predicted Category | Status |
| :--- | :--- | :--- | :--- | :--- |
| Beer | Entertainment | expense_data_1 | Uncategorized | UNCERTAIN_ABSTAIN |
| Beer | Dining & Takeout | expense_data_1 | Uncategorized | UNCERTAIN_ABSTAIN |
| water jar | Utilities | daily_household_transactions | Uncategorized | UNCERTAIN_ABSTAIN |
| water jar | Groceries | daily_household_transactions | Uncategorized | UNCERTAIN_ABSTAIN |
| water jar | Groceries | daily_household_transactions | Uncategorized | UNCERTAIN_ABSTAIN |

## 8. Artifact & Reproducibility Summary
- **Pipeline artifact:** `ai-service\models\categorization_pipeline.joblib` (200,389 bytes)
- **Metadata file:** `ai-service\models\categorization_metadata.json`

## 9. Known Limitations
- Small single-user-heavy corpus (2,288 clean rows, 1,216 unique normalized descriptions); Indian merchants and anonymized `Place X` tokens limit geographic generalization.
- `Housing & Rent` has only 6 rows / 4 groups total (`test support = 3` from 1 group) — cannot be claimed as statistically well-evaluated.
- Repeated description strings required group-aware splitting; `expense_data_1` (`D1`) contributes much fewer test rows than `daily_household_transactions` (`D2`).

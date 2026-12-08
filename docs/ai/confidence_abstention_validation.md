# Confidence & Abstention Validation Report (Phase 5.4)

## 1. Conceptual Distinction (Critical for UI & API Design)
- **Model Confidence (`confidence_score`):** Calibrated softmax probability from group-aware `CalibratedClassifierCV` (`[0, 1]`). **It is NOT a guarantee of correctness** — out-of-distribution text sharing keywords can still score highly.
- **Prediction Status (`status`):** Decision-tier routing state returned by `TransactionCategorizer`:
  - `HIGH_CONFIDENCE` (`p >= 0.65`): Suggest category automatically while keeping user edit control.
  - `REQUIRES_CONFIRMATION` (`0.40 <= p < 0.65`, or `transaction_type` conflict): Prompt user with top-3 candidates (`top_candidates`).
  - `UNCERTAIN_ABSTAIN` (`p < 0.40`, empty/OOV text, or invalid probability output): Return `predicted_category='Uncategorized'` (`requires_confirmation=True`); never force a low-confidence label.
- **User-Confirmed Category:** Final authoritative label selected or confirmed by the user and persisted in PostgreSQL `transactions`.

## 2. Unchanged Phase 5.3 Threshold Evaluation on 451-Row Holdout Split
> Thresholds (`0.65` high confidence, `0.40` abstain) were **not retuned** on the holdout test set.

- **Holdout Split Size:** 451 rows (247 unique normalized groups)
- **`HIGH_CONFIDENCE` (`>= 0.65`):** 329 / 451 (72.95%) -> **Selective Accuracy = 0.9848 (98.48%)**
- **`REQUIRES_CONFIRMATION` (`[0.40, 0.65)`):** 91 / 451 (20.18%) -> Top-1 Accuracy = 0.6923, Top-3 Candidate Hit Rate = 0.9011
- **`UNCERTAIN_ABSTAIN` (`< 0.40` or OOV):** 31 / 451 (6.87%)

> **Scope Caveat:** The 98.48% selective accuracy applies strictly to the `HIGH_CONFIDENCE` subset (329/451 rows) of this single holdout set and must not be represented as overall model accuracy or guaranteed future production accuracy.

## 3. Probability Validation & Safety Fault Tests
- Verified via synthetic boundary fixtures in `ai-service/tests/test_confidence_abstention.py`: exact boundaries `0.6500`, `0.6499`, `0.4000`, `0.3999`, `NaN`, `Inf`, negative probabilities, and sums != 1.0 all behave deterministically and safely abstain when invalid.

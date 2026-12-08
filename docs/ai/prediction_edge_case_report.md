# Prediction Consistency & Edge Case Validation Report (Phase 5.4)

## 1. Inference vs. Training Normalization Alignment
- `TransactionCategorizer.predict()` calls `training.preprocessing.normalize_description` identically to `train_categorization.py`, enforcing lowercasing, POS prefix scrubbing, date removal, reference stripping, and whitespace normalization before TF-IDF vectorization.
- All repeated calls on identical descriptions returned byte-for-byte identical `PredictionResult` outputs.

## 2. Synthetic Consistency & Edge Case Probe Results
> **Note:** Inputs below are labeled **synthetic validation examples** used strictly to verify inference behavior and determinism. None were added to training datasets.

| Case Label | Raw Input | Normalized Text | Predicted Category | Status | Conf | Confirm? |
| :--- | :--- | :--- | :--- | :--- | ---: | :--- |
| `merchant_exact` | `Netflix monthly subscription` | `netflix monthly subscription` | Entertainment | `HIGH_CONFIDENCE` | 0.9441 | `False` |
| `whitespace_and_lowercase` | `   netflix   monthly   subscription  ` | `netflix monthly subscription` | Entertainment | `HIGH_CONFIDENCE` | 0.9441 | `False` |
| `uppercase_and_punctuation` | `NETFLIX MONTHLY SUBSCRIPTION!!!` | `netflix monthly subscription` | Entertainment | `HIGH_CONFIDENCE` | 0.9441 | `False` |
| `pos_noise_stripping` | `POS PURCHASE 10/24 Netflix monthly subscripti...` | `netflix monthly subscription` | Entertainment | `HIGH_CONFIDENCE` | 0.9441 | `False` |
| `units_and_groceries` | `1kg atta and vegetables grocery` | `1kg atta and vegetables grocery` | Groceries | `HIGH_CONFIDENCE` | 0.9134 | `False` |
| `short_known_token` | `tea` | `tea` | Dining & Takeout | `HIGH_CONFIDENCE` | 0.9190 | `False` |
| `single_character_token` | `a` | `a` | Shopping & Retail | `REQUIRES_CONFIRMATION` | 0.4198 | `True` |
| `empty_string` | `` | `` | Uncategorized | `UNCERTAIN_ABSTAIN` | 0.0000 | `True` |
| `whitespace_only` | `   \t\n ` | `` | Uncategorized | `UNCERTAIN_ABSTAIN` | 0.0000 | `True` |
| `punctuation_only` | `!@#$%^&*()` | `&` | Uncategorized | `UNCERTAIN_ABSTAIN` | 0.0000 | `True` |
| `numeric_only` | `1234567890` | `1234567890` | Uncategorized | `UNCERTAIN_ABSTAIN` | 0.0000 | `True` |
| `synthetic_unknown_merchant` | `Zylker QuantumMart XYZ987` | `zylker quantummart xyz987` | Uncategorized | `UNCERTAIN_ABSTAIN` | 0.0000 | `True` |
| `synthetic_mixed_french_accents` | `Café latte croissant morning` | `caf latte croissant morning` | Uncategorized | `UNCERTAIN_ABSTAIN` | 0.0000 | `True` |
| `synthetic_spanish_oov` | `Supermercado verduras frescas` | `supermercado verduras frescas` | Uncategorized | `UNCERTAIN_ABSTAIN` | 0.0000 | `True` |
| `synthetic_indian_dining` | `Masala dosa filter coffee breakfast` | `masala dosa filter coffee breakfast` | Dining & Takeout | `HIGH_CONFIDENCE` | 0.8548 | `False` |
| `synthetic_long_text` | `grocery milk bread vegetables grocery milk br...` | `grocery milk bread vegetables groce...` | Groceries | `HIGH_CONFIDENCE` | 0.9621 | `False` |

## 3. Meaningful Behavioral Observations
- Noise-stripped POS variants (`POS PURCHASE 10/24 Netflix monthly subscription #402 REF#8891`) normalize identically to `netflix monthly subscription` and yield identical probability (`0.9441`).
- Completely unseen/OOV descriptions (`Supermercado verduras frescas`, `Zylker QuantumMart XYZ987`), empty strings, whitespace, and punctuation-only inputs hit the empty/OOV guard and abstain cleanly as `Uncategorized` (`UNCERTAIN_ABSTAIN`, `requires_confirmation=True`).
- Non-English / mixed descriptions containing shared loanwords or English words (e.g. `Café latte croissant morning`) fall back strictly to trained English/Indian TF-IDF vocabulary or abstain when probability < `0.40` — no cross-lingual semantic understanding is claimed.

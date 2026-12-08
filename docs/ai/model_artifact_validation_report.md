# Model Artifact Validation Report (Phase 5.4)

## 1. Scope & Artifact Integrity
- **Validation Rule:** Strictly read-only inspection; no retraining or artifact modification performed.
- **Model Pipeline Path:** `ai-service/models/categorization_pipeline.joblib` (212,901 bytes)
- **Model SHA-256:** `d078d7b9cebf9f81fdfc9a7d193cd849f6c58e4659a4f682aecff8cc9bed84a8`
- **Metadata Path:** `ai-service/models/categorization_metadata.json` (4,058 bytes)
- **Dataset SHA-256 Match:** `d5725547dca658eee0fabced10026bee8eb5ab5add12ffcdc392c97fd7769c38` == metadata `d5725547dca658eee0fabced10026bee8eb5ab5add12ffcdc392c97fd7769c38` (**PASS**)

## 2. Pipeline Architecture & Configuration Verification
- **Pipeline Steps:** `['tfidf', 'clf']`
- **TF-IDF Vocabulary Size:** 1,220 tokens (`ngram_range=(1, 1)`, `min_df=1`, `max_features=5000`, `sublinear_tf=True`, `lowercase=True`)
- **Classifier:** `CalibratedClassifierCV` (`method='sigmoid'`, base=`LogisticRegression(C=0.5, class_weight='balanced')`)
- **Calibration CV Strategy:** Precomputed `StratifiedGroupKFold` (`len(clf.cv) == 3`, `0` normalized-description group overlap across all 3 calibration folds)
- **Canonical Classes Count:** 10 (exact match with `docs/ai/dataset-strategy.md`)

## 3. Probability & Fault-Handling Verification
- **Holdout Matrix Shape Verified:** `(451, 10)`
- **Finite Values Check:** `True`
- **Value Bounds Check:** min=`0.00006141`, max=`0.97470520` within `[0, 1]`
- **Row Probability Sum Max Deviation from 1.0:** `3.33e-16`
- **Negative / Fault Path Tests (`test_artifact_validation.py`):** Verified missing artifact raises `FileNotFoundError`, corrupted `.joblib`, non-Pipeline object, missing `'tfidf'`/`'clf'`, corrupted metadata JSON, and class mismatches all raise explicit `ModelArtifactError` instead of training a fallback.

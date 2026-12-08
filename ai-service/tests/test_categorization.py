#!/usr/bin/env python3
"""
Phase 5.3 - Transaction Categorization ML Pipeline & Inference Tests
====================================================================
Covers:
- Model loading & metadata integrity
- Valid description prediction & canonical taxonomy adherence
- Empty, non-alphanumeric, and OOV description handling
- Uncertain prediction & abstention behavior
- Reproducible text preprocessing & collision partitioning
- Zero normalized-description group overlap between train and test splits
- Saved pipeline consistency & absence of target/metadata leakage features
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import joblib
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold


AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = AI_SERVICE_DIR.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.predict_categorization import (  # noqa: E402
    DEFAULT_METADATA_PATH,
    DEFAULT_MODEL_PATH,
    TransactionCategorizer,
)
from training.preprocessing import (  # noqa: E402
    CANONICAL_CATEGORIES,
    DEFAULT_RANDOM_SEED,
    audit_and_partition_collisions,
    normalize_description,
)


class TestCategorizationPreprocessing(unittest.TestCase):
    def test_reproducible_normalization(self) -> None:
        raw = "POS PURCHASE 10/24 Netflix #541 REF#99824"
        n1 = normalize_description(raw)
        n2 = normalize_description(raw)
        self.assertEqual(n1, n2)
        self.assertEqual(n1, "netflix")

        # Preserves short meaningful financial terms
        self.assertEqual(normalize_description("Milk - 1 Lit"), normalize_description("milk 1 lit"))
        self.assertEqual(normalize_description("   "), "")
        self.assertEqual(normalize_description(None), "")

    def test_collision_detection_and_zero_group_overlap(self) -> None:
        data_path = PROJECT_ROOT / "datasets" / "processed" / "categorization_data.csv"
        df = pd.read_csv(data_path, keep_default_na=False)
        clean_df, colliding_df, audit_df = audit_and_partition_collisions(df)

        # Colliding groups 'beer' and 'water jar' must be detected cleanly
        self.assertEqual(set(colliding_df["norm_description"]), {"beer", "water jar"})
        self.assertEqual(len(colliding_df), 5)
        self.assertGreaterEqual(len(audit_df), 4)

        # Verify exact zero overlap across group-aware holdout and inner CV
        outer = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=DEFAULT_RANDOM_SEED)
        train_idx, test_idx = next(
            outer.split(clean_df["norm_description"], clean_df["canonical_category"], clean_df["norm_description"])
        )
        train_groups = set(clean_df.iloc[train_idx]["norm_description"])
        test_groups = set(clean_df.iloc[test_idx]["norm_description"])
        self.assertEqual(len(train_groups & test_groups), 0)


class TestCategorizationModelAndInference(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.categorizer = TransactionCategorizer(
            model_path=DEFAULT_MODEL_PATH,
            metadata_path=DEFAULT_METADATA_PATH,
        )
        cls.metadata = json.loads(DEFAULT_METADATA_PATH.read_text(encoding="utf-8"))

    def test_model_and_metadata_loaded(self) -> None:
        self.assertTrue(DEFAULT_MODEL_PATH.exists())
        self.assertTrue(DEFAULT_METADATA_PATH.exists())
        self.assertEqual(set(self.metadata["canonical_classes"]), set(CANONICAL_CATEGORIES))
        self.assertIn("dataset_sha256", self.metadata)
        self.assertIn("evaluation_metrics", self.metadata)
        self.assertIn("dependency_versions", self.metadata)
        # Pipeline must contain both vectorizer and classifier
        self.assertIn("tfidf", self.categorizer.pipeline.named_steps)
        self.assertIn("clf", self.categorizer.pipeline.named_steps)

    def test_calibration_uses_group_aware_splits_with_zero_overlap(self) -> None:
        clf = self.categorizer.pipeline.named_steps["clf"]
        # Ensure ordinary integer cv=3 is NOT used
        self.assertNotIsInstance(clf.cv, int)
        self.assertIsInstance(clf.cv, list)
        self.assertEqual(len(clf.cv), 3)

        # Verify metadata calibration audit reports zero group overlap across all calibration folds
        cal_audit = self.metadata["training_config"]["calibration_cv_audit"]
        self.assertEqual(len(cal_audit), 3)
        for fold in cal_audit:
            self.assertEqual(fold["group_overlap"], 0)
            self.assertEqual(fold["missing_train_classes"], [])
            self.assertEqual(fold["missing_val_classes"], [])

    def test_valid_predictions_are_canonical_and_use_text_only(self) -> None:
        samples = [
            "Netflix monthly subscription",
            "Auto rickshaw to station",
            "Grocery milk and vegetables",
            "Dinner pizza with friends",
            "Medicine pharmacy tablet",
        ]
        for desc in samples:
            res = self.categorizer.predict(desc)
            self.assertIn(res.predicted_category, set(CANONICAL_CATEGORIES) | {"Uncategorized"})
            self.assertIn(res.status, {"HIGH_CONFIDENCE", "REQUIRES_CONFIRMATION", "UNCERTAIN_ABSTAIN"})

        # Direct saved joblib pipeline consistency (accepts raw string list only, no metadata columns)
        raw_pipe = joblib.load(DEFAULT_MODEL_PATH)
        normed = [normalize_description("Netflix monthly subscription")]
        direct_pred = str(raw_pipe.predict(normed)[0])
        wrapper_res = self.categorizer.predict("Netflix monthly subscription")
        if wrapper_res.status != "UNCERTAIN_ABSTAIN":
            self.assertEqual(wrapper_res.predicted_category, direct_pred)

    def test_empty_non_alphanumeric_and_oov_handling(self) -> None:
        for bad_input in ("", "   ", None, "###!!!", "xyzzy_unseen_merchant_token_99999"):
            res = self.categorizer.predict(bad_input)
            self.assertEqual(res.predicted_category, "Uncategorized")
            self.assertEqual(res.status, "UNCERTAIN_ABSTAIN")
            self.assertTrue(res.requires_confirmation)

    def test_uncertain_prediction_behavior_under_strict_threshold(self) -> None:
        strict_cat = TransactionCategorizer(
            model_path=DEFAULT_MODEL_PATH,
            metadata_path=DEFAULT_METADATA_PATH,
            high_confidence_threshold=0.9999,
            abstain_threshold=0.9990,
            svc_margin_threshold=100.0,
        )
        res = strict_cat.predict("miscellaneous small item payment")
        self.assertTrue(res.requires_confirmation)
        self.assertIn(res.status, {"REQUIRES_CONFIRMATION", "UNCERTAIN_ABSTAIN"})
        if res.status == "UNCERTAIN_ABSTAIN":
            self.assertEqual(res.predicted_category, "Uncategorized")


if __name__ == "__main__":
    unittest.main(verbosity=2)

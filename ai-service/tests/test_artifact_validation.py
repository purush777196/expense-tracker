#!/usr/bin/env python3
"""
Phase 5.4 - Model Artifact Validation Tests
===========================================
Verifies serialized joblib pipeline integrity, metadata schema & consistency,
TF-IDF vocabulary state, group-aware CalibratedClassifierCV configuration,
probability invariants, and clear error handling on missing/corrupted artifacts.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.dummy import DummyClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline


AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = AI_SERVICE_DIR.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.predict_categorization import (  # noqa: E402
    DEFAULT_METADATA_PATH,
    DEFAULT_MODEL_PATH,
    ModelArtifactError,
    TransactionCategorizer,
)
from training.preprocessing import CANONICAL_CATEGORIES  # noqa: E402


class TestModelArtifactValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.categorizer = TransactionCategorizer(
            model_path=DEFAULT_MODEL_PATH,
            metadata_path=DEFAULT_METADATA_PATH,
        )
        cls.metadata = json.loads(DEFAULT_METADATA_PATH.read_text(encoding="utf-8"))

    def test_artifact_and_metadata_exist_and_consistent(self) -> None:
        self.assertTrue(DEFAULT_MODEL_PATH.exists())
        self.assertTrue(DEFAULT_METADATA_PATH.exists())
        self.assertGreater(DEFAULT_MODEL_PATH.stat().st_size, 0)

        self.assertEqual(self.metadata["model_name"], "LogisticRegression_Calibrated")
        self.assertEqual(self.metadata["canonical_classes"], CANONICAL_CATEGORIES)
        self.assertEqual(self.categorizer.classes, CANONICAL_CATEGORIES)

        # Verify dataset fingerprint matches processed categorization_data.csv
        data_path = PROJECT_ROOT / self.metadata["dataset_path"]
        actual_sha = hashlib.sha256(data_path.read_bytes()).hexdigest()
        self.assertEqual(self.metadata["dataset_sha256"], actual_sha)

        # Verify dependency versions present
        deps = self.metadata["dependency_versions"]
        for key in ("python", "scikit_learn", "pandas", "numpy", "joblib"):
            self.assertIn(key, deps)
            self.assertTrue(str(deps[key]).strip())

    def test_tfidf_and_classifier_calibration_configuration(self) -> None:
        tfidf = self.categorizer.pipeline.named_steps["tfidf"]
        clf = self.categorizer.pipeline.named_steps["clf"]

        self.assertGreater(len(tfidf.vocabulary_), 0)
        self.assertEqual(tuple(tfidf.ngram_range), (1, 1))
        self.assertEqual(tfidf.min_df, 1)
        self.assertEqual(tfidf.max_features, 5000)
        self.assertTrue(tfidf.sublinear_tf)
        self.assertTrue(tfidf.lowercase)

        # Check metadata matches tfidf config
        meta_tfidf = self.metadata["preprocessing_config"]["tfidf_config"]
        self.assertEqual(tuple(meta_tfidf["ngram_range"]), tuple(tfidf.ngram_range))
        self.assertEqual(meta_tfidf["max_features"], tfidf.max_features)

        # Check calibration setup
        self.assertIsInstance(clf, CalibratedClassifierCV)
        self.assertEqual(clf.method, "sigmoid")
        self.assertIsInstance(clf.estimator, LogisticRegression)
        self.assertEqual(clf.estimator.C, 0.5)
        self.assertEqual(clf.estimator.class_weight, "balanced")
        self.assertIsInstance(clf.cv, list)
        self.assertEqual(len(clf.cv), 3)

    def test_probability_dimensions_and_normalization_invariants(self) -> None:
        # Synthetic validation inputs to inspect raw pipeline probability vectors
        synthetic_inputs = [
            "lunch dinner snacks",
            "grocery milk vegetables",
            "auto metro train",
            "netflix spotify movie",
            "salary bonus paycheck",
        ]
        probs = self.categorizer.pipeline.predict_proba(synthetic_inputs)
        self.assertEqual(probs.shape, (len(synthetic_inputs), len(CANONICAL_CATEGORIES)))
        self.assertTrue(np.all(np.isfinite(probs)))
        self.assertTrue(np.all((probs >= 0.0) & (probs <= 1.0)))
        np.testing.assert_allclose(probs.sum(axis=1), np.ones(len(synthetic_inputs)), atol=1e-6)

        preds = self.categorizer.pipeline.predict(synthetic_inputs)
        for p in preds:
            self.assertIn(str(p), CANONICAL_CATEGORIES)

    def test_empty_and_whitespace_handled_safely(self) -> None:
        for text in ("", "   ", "\t\n"):
            res = self.categorizer.predict(text)
            self.assertEqual(res.predicted_category, "Uncategorized")
            self.assertEqual(res.status, "UNCERTAIN_ABSTAIN")
            self.assertTrue(res.requires_confirmation)

    def test_missing_and_corrupted_artifacts_raise_clear_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)

            # 1. Missing model artifact
            with self.assertRaises(FileNotFoundError):
                TransactionCategorizer(model_path=tmp / "missing.joblib", metadata_path=DEFAULT_METADATA_PATH)

            # 2. Corrupted joblib file
            bad_joblib = tmp / "corrupt.joblib"
            bad_joblib.write_text("not a valid joblib pickle", encoding="utf-8")
            with self.assertRaises(ModelArtifactError):
                TransactionCategorizer(model_path=bad_joblib, metadata_path=DEFAULT_METADATA_PATH)

            # 3. Non-Pipeline object saved in joblib
            non_pipe_joblib = tmp / "non_pipe.joblib"
            joblib.dump({"not": "a pipeline"}, non_pipe_joblib)
            with self.assertRaises(ModelArtifactError):
                TransactionCategorizer(model_path=non_pipe_joblib, metadata_path=DEFAULT_METADATA_PATH)

            # 4. Pipeline missing 'tfidf' step
            incomplete_pipe = Pipeline([("clf", DummyClassifier())])
            inc_path = tmp / "incomplete.joblib"
            joblib.dump(incomplete_pipe, inc_path)
            with self.assertRaises(ModelArtifactError):
                TransactionCategorizer(model_path=inc_path, metadata_path=DEFAULT_METADATA_PATH)

            # 5. Corrupted metadata JSON
            bad_meta = tmp / "corrupt_meta.json"
            bad_meta.write_text("{bad json", encoding="utf-8")
            with self.assertRaises(ModelArtifactError):
                TransactionCategorizer(model_path=DEFAULT_MODEL_PATH, metadata_path=bad_meta)

            # 6. Metadata canonical_classes mismatch
            wrong_meta = tmp / "wrong_meta.json"
            wrong_meta.write_text(json.dumps({"canonical_classes": ["OnlyOneClass"]}), encoding="utf-8")
            with self.assertRaises(ModelArtifactError):
                TransactionCategorizer(model_path=DEFAULT_MODEL_PATH, metadata_path=wrong_meta)


if __name__ == "__main__":
    unittest.main(verbosity=2)

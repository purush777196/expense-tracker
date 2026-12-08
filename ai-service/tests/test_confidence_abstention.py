#!/usr/bin/env python3
"""
Phase 5.4 - Confidence Threshold & Abstention Validation Tests
=============================================================
Validates high-confidence auto-suggestions, moderate-confidence confirmation prompts,
low-confidence/OOV/invalid abstentions, and boundary behavior around 0.65 and 0.40.
Uses synthetic mock probability fixtures only to probe exact boundary logic without
touching or tuning on the holdout test set.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np
from sklearn.base import BaseEstimator
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import Pipeline


AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.predict_categorization import (  # noqa: E402
    DEFAULT_METADATA_PATH,
    DEFAULT_MODEL_PATH,
    TransactionCategorizer,
)
from training.preprocessing import CANONICAL_CATEGORIES  # noqa: E402


class _SyntheticProbEstimator(BaseEstimator):
    """Synthetic estimator returning predetermined probability vectors for boundary tests."""

    def __init__(self, probs: np.ndarray, classes: list[str] | None = None) -> None:
        self.probs = probs
        self.classes = classes
        self._probs = np.asarray(probs, dtype=float)
        self.classes_ = np.array(classes or CANONICAL_CATEGORIES)

    def __sklearn_is_fitted__(self) -> bool:
        return True

    def fit(self, X, y=None):
        return self

    def predict(self, X):
        n = X.shape[0] if hasattr(X, "shape") else len(X)
        return np.array([self.classes_[int(np.argmax(self._probs))]] * n)

    def predict_proba(self, X):
        n = X.shape[0] if hasattr(X, "shape") else len(X)
        return np.tile(self._probs, (n, 1))


def _make_synthetic_categorizer(probs: list[float], classes: list[str] | None = None) -> TransactionCategorizer:
    vec = TfidfVectorizer(lowercase=True)
    vec.fit(["synthetic transaction description"])
    pipe = Pipeline([("tfidf", vec), ("clf", _SyntheticProbEstimator(probs, classes=classes))])

    cat = TransactionCategorizer.__new__(TransactionCategorizer)
    cat.model_path = DEFAULT_MODEL_PATH
    cat.metadata_path = DEFAULT_METADATA_PATH
    cat.pipeline = pipe
    cat.metadata = {}
    cat.vectorizer = vec
    cat.classifier = pipe.named_steps["clf"]
    cat.classes = [str(c) for c in cat.classifier.classes_]
    cat.high_confidence_threshold = 0.65
    cat.abstain_threshold = 0.40
    cat.svc_margin_threshold = 0.35
    return cat


class TestConfidenceAndAbstention(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.categorizer = TransactionCategorizer(
            model_path=DEFAULT_MODEL_PATH,
            metadata_path=DEFAULT_METADATA_PATH,
        )

    def test_real_model_high_confidence_and_abstain_paths(self) -> None:
        hi = self.categorizer.predict("Netflix monthly subscription")
        self.assertEqual(hi.status, "HIGH_CONFIDENCE")
        self.assertFalse(hi.requires_confirmation)
        self.assertGreaterEqual(hi.confidence_score, 0.65)
        self.assertEqual(hi.score_type, "calibrated_probability")
        self.assertEqual(len(hi.top_candidates), 3)

        oov = self.categorizer.predict("unseen_token_alpha_beta_77777")
        self.assertEqual(oov.status, "UNCERTAIN_ABSTAIN")
        self.assertEqual(oov.predicted_category, "Uncategorized")
        self.assertTrue(oov.requires_confirmation)

    def test_synthetic_threshold_boundaries_exact(self) -> None:
        # 0.6500 -> HIGH_CONFIDENCE
        rest = (1.0 - 0.65) / 9.0
        cat_65 = _make_synthetic_categorizer([0.65] + [rest] * 9)
        r65 = cat_65.predict("synthetic transaction")
        self.assertEqual(r65.status, "HIGH_CONFIDENCE")
        self.assertFalse(r65.requires_confirmation)

        # 0.6499 -> REQUIRES_CONFIRMATION
        rest_low = (1.0 - 0.6499) / 9.0
        cat_6499 = _make_synthetic_categorizer([0.6499] + [rest_low] * 9)
        r6499 = cat_6499.predict("synthetic transaction")
        self.assertEqual(r6499.status, "REQUIRES_CONFIRMATION")
        self.assertTrue(r6499.requires_confirmation)

        # 0.4000 -> REQUIRES_CONFIRMATION
        rest_40 = (1.0 - 0.40) / 9.0
        cat_40 = _make_synthetic_categorizer([0.40] + [rest_40] * 9)
        r40 = cat_40.predict("synthetic transaction")
        self.assertEqual(r40.status, "REQUIRES_CONFIRMATION")
        self.assertTrue(r40.requires_confirmation)

        # 0.3999 -> UNCERTAIN_ABSTAIN (must abstain as Uncategorized)
        rest_3999 = (1.0 - 0.3999) / 9.0
        cat_3999 = _make_synthetic_categorizer([0.3999] + [rest_3999] * 9)
        r3999 = cat_3999.predict("synthetic transaction")
        self.assertEqual(r3999.status, "UNCERTAIN_ABSTAIN")
        self.assertEqual(r3999.predicted_category, "Uncategorized")
        self.assertTrue(r3999.requires_confirmation)

    def test_invalid_probabilities_trigger_safe_abstention(self) -> None:
        invalid_vectors = [
            [float("nan")] + [0.1] * 9,
            [float("inf")] + [0.0] * 9,
            [-0.2, 0.5, 0.7] + [0.0] * 7,
            [0.5] * 10,  # sum = 5.0
        ]
        for vec in invalid_vectors:
            cat_bad = _make_synthetic_categorizer(vec)
            res = cat_bad.predict("synthetic transaction")
            self.assertEqual(res.status, "UNCERTAIN_ABSTAIN")
            self.assertEqual(res.predicted_category, "Uncategorized")
            self.assertTrue(res.requires_confirmation)
            self.assertEqual(res.score_type, "invalid_probability")

    def test_abstained_prediction_never_auto_confirmed(self) -> None:
        for text in ("", "   ", "unknown_oov_token_99999"):
            res = self.categorizer.predict(text)
            if res.status == "UNCERTAIN_ABSTAIN":
                self.assertTrue(res.requires_confirmation)
                self.assertEqual(res.predicted_category, "Uncategorized")


if __name__ == "__main__":
    unittest.main(verbosity=2)

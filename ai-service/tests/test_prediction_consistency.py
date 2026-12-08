#!/usr/bin/env python3
"""
Phase 5.4 - Prediction Consistency Tests
========================================
Tests determinism across repeated inference calls and normalization invariance
across whitespace, casing, punctuation, numeric tokens, length extremes, and
synthetic multilingual / unknown merchant examples.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.predict_categorization import (  # noqa: E402
    DEFAULT_METADATA_PATH,
    DEFAULT_MODEL_PATH,
    TransactionCategorizer,
)
from training.preprocessing import CANONICAL_CATEGORIES, normalize_description  # noqa: E402


class TestPredictionConsistency(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.categorizer = TransactionCategorizer(
            model_path=DEFAULT_MODEL_PATH,
            metadata_path=DEFAULT_METADATA_PATH,
        )

    def test_repeated_identical_calls_are_deterministic(self) -> None:
        sample = "Auto rickshaw to station"
        results = [self.categorizer.predict(sample) for _ in range(5)]
        first = results[0]
        for r in results[1:]:
            self.assertEqual(r, first)

    def test_whitespace_casing_and_punctuation_invariance(self) -> None:
        variants = [
            "Netflix monthly subscription",
            "   netflix   monthly   subscription  ",
            "NETFLIX MONTHLY SUBSCRIPTION!!!",
            "Netflix -- monthly, subscription...",
            "POS PURCHASE 10/24 Netflix monthly subscription #402 REF#8891",
        ]
        normalized = [normalize_description(v) for v in variants]
        self.assertEqual(len(set(normalized)), 1)

        preds = [self.categorizer.predict(v) for v in variants]
        for p in preds[1:]:
            self.assertEqual(p.predicted_category, preds[0].predicted_category)
            self.assertEqual(p.confidence_score, preds[0].confidence_score)
            self.assertEqual(p.status, preds[0].status)

    def test_diverse_and_synthetic_descriptions_valid_contract(self) -> None:
        # Clearly labeled synthetic validation examples across categories & noise patterns
        synthetic_cases = [
            ("1kg atta and 2 liters milk grocery", "number_and_units"),
            ("Tata Sky DTH recharge", "indian_merchant"),
            ("tea", "short_known_token"),
            ("a", "single_char_token"),
            ("Zylker QuantumMart Checkout XYZ987", "synthetic_unknown_merchant"),
            ("Café latte croissant morning", "synthetic_mixed_language_french_accents"),
            ("Supermercado verduras frescas", "synthetic_spanish_oov"),
            ("Masala dosa filter coffee breakfast", "synthetic_indian_dining"),
            ("grocery vegetables fruits milk bread " * 25, "long_description"),
            ("", "empty_description"),
        ]
        valid_outputs = set(CANONICAL_CATEGORIES) | {"Uncategorized"}
        for text, case_name in synthetic_cases:
            res = self.categorizer.predict(text)
            self.assertIn(res.predicted_category, valid_outputs, msg=f"Failed case: {case_name}")
            self.assertIn(
                res.status,
                {"HIGH_CONFIDENCE", "REQUIRES_CONFIRMATION", "UNCERTAIN_ABSTAIN"},
                msg=f"Invalid status for case: {case_name}",
            )
            # Re-running the same input must match identically
            self.assertEqual(res, self.categorizer.predict(text), msg=f"Non-deterministic for: {case_name}")

    def test_inference_normalization_matches_training_preprocessing(self) -> None:
        raw = "POS DEBIT 11/05/2025 Milk - 1 Lit #12 REF#445"
        res = self.categorizer.predict(raw)
        self.assertEqual(res.normalized_description, normalize_description(raw))
        self.assertEqual(res.normalized_description, "milk 1 lit")


if __name__ == "__main__":
    unittest.main(verbosity=2)

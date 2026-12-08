#!/usr/bin/env python3
"""
Phase 5.4 - Edge Case & Robustness Tests
========================================
Explicit deterministic checks across boundary text anomalies and fault modes.
Synthetic inputs are labeled cleanly and never added to any training dataset.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from tests.test_confidence_abstention import _make_synthetic_categorizer  # noqa: E402
from training.predict_categorization import (  # noqa: E402
    DEFAULT_METADATA_PATH,
    DEFAULT_MODEL_PATH,
    TransactionCategorizer,
)
from training.preprocessing import CANONICAL_CATEGORIES  # noqa: E402


class TestEdgeCasesAndRobustness(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.categorizer = TransactionCategorizer(
            model_path=DEFAULT_MODEL_PATH,
            metadata_path=DEFAULT_METADATA_PATH,
        )

    def test_empty_null_whitespace_and_punctuation_descriptions(self) -> None:
        for edge_val in ("", None, " ", "   \t\r\n  ", "!@#$%^&*()_+-=[]{}|;:',.<>?/"):
            res = self.categorizer.predict(edge_val)
            self.assertEqual(res.predicted_category, "Uncategorized")
            self.assertEqual(res.status, "UNCERTAIN_ABSTAIN")
            self.assertTrue(res.requires_confirmation)

    def test_short_numeric_repeated_mixed_case_and_very_long_text(self) -> None:
        synthetic_edges = [
            "a",
            "x",
            "1234567890",
            "99999999999999",
            "food food food food food",
            "nEtFlIx MoNtHlY sUbScRiPtIoN",
            "grocery milk bread vegetables rice " * 50,  # ~1,750 chars
            "unrecognized_synthetic_merchant_42",
        ]
        allowed = set(CANONICAL_CATEGORIES) | {"Uncategorized"}
        for text in synthetic_edges:
            res = self.categorizer.predict(text)
            self.assertIn(res.predicted_category, allowed)
            self.assertIn(res.status, {"HIGH_CONFIDENCE", "REQUIRES_CONFIRMATION", "UNCERTAIN_ABSTAIN"})

    def test_unknown_classifier_label_triggers_abstention(self) -> None:
        bad_classes = ["UnknownNonCanonicalLabel"] + CANONICAL_CATEGORIES[1:]
        cat_unknown = _make_synthetic_categorizer([0.90] + [0.10 / 9.0] * 9, classes=bad_classes)
        res = cat_unknown.predict("synthetic transaction")
        self.assertEqual(res.predicted_category, "Uncategorized")
        self.assertEqual(res.status, "UNCERTAIN_ABSTAIN")
        self.assertTrue(res.requires_confirmation)


if __name__ == "__main__":
    unittest.main(verbosity=2)

#!/usr/bin/env python3
"""
Phase 5.4 - Canonical Category & Backend Mapping Validation Tests
=================================================================
Verifies strict adherence to the 10-class Canonical Taxonomy, exact coverage
of PostgreSQL seeded categories in V2__seed_system_categories.sql, and
EXPENSE vs INCOME transaction_type conflict safeguards.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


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
    CANONICAL_TO_BACKEND_MAP,
    resolve_backend_category,
)


class TestCategoryMappingValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.categorizer = TransactionCategorizer(
            model_path=DEFAULT_MODEL_PATH,
            metadata_path=DEFAULT_METADATA_PATH,
        )
        cls.v2_sql = (
            PROJECT_ROOT / "backend" / "src" / "main" / "resources" / "db" / "migration" / "V2__seed_system_categories.sql"
        ).read_text(encoding="utf-8")

    def test_all_10_canonical_categories_map_to_seeded_backend_categories(self) -> None:
        self.assertEqual(len(CANONICAL_CATEGORIES), 10)
        self.assertEqual(set(CANONICAL_TO_BACKEND_MAP.keys()), set(CANONICAL_CATEGORIES))

        for canon in CANONICAL_CATEGORIES:
            mapping = resolve_backend_category(canon)
            self.assertIn(f"'{mapping['backend_category_name']}'", self.v2_sql)

        # Specific documented transformations required by Section 7
        dining = resolve_backend_category("Dining & Takeout", transaction_type="EXPENSE")
        self.assertEqual(dining["backend_category_name"], "Dining & Food")
        self.assertEqual(dining["backend_category_type"], "EXPENSE")

        salary = resolve_backend_category("Income / Salary", transaction_type="INCOME")
        self.assertEqual(salary["backend_category_name"], "Salary")
        self.assertEqual(salary["backend_category_type"], "INCOME")

        other_exp = resolve_backend_category("Other / Miscellaneous", transaction_type="EXPENSE")
        self.assertEqual(other_exp["backend_category_name"], "Other Expense")
        self.assertEqual(other_exp["backend_category_type"], "EXPENSE")

        other_inc = resolve_backend_category("Other / Miscellaneous", transaction_type="INCOME")
        self.assertEqual(other_inc["backend_category_name"], "Other Income")
        self.assertEqual(other_inc["backend_category_type"], "INCOME")

        for bname in ("Dining & Food", "Salary", "Other Expense", "Other Income"):
            self.assertIn(f"'{bname}'", self.v2_sql)

    def test_invalid_canonical_category_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_backend_category("NonExistentCategory")

    def test_transaction_type_guard_prevents_silent_income_expense_mismatch(self) -> None:
        # Synthetic EXPENSE with income-like text ('Salary bonus')
        exp_conflict = self.categorizer.predict("Salary bonus payment", transaction_type="EXPENSE")
        if exp_conflict.predicted_category == "Income / Salary":
            self.assertTrue(exp_conflict.requires_confirmation)
            self.assertNotEqual(exp_conflict.status, "HIGH_CONFIDENCE")
            self.assertIn("conflicts with transaction_type='EXPENSE'", exp_conflict.reason)

        # Synthetic INCOME with expense-like text ('Lunch dinner pizza')
        inc_conflict = self.categorizer.predict("Lunch dinner pizza", transaction_type="INCOME")
        if inc_conflict.predicted_category not in {"Income / Salary", "Other / Miscellaneous", "Uncategorized"}:
            self.assertTrue(inc_conflict.requires_confirmation)
            self.assertNotEqual(inc_conflict.status, "HIGH_CONFIDENCE")
            self.assertIn("conflicts with transaction_type='INCOME'", inc_conflict.reason)

        # Valid matching transaction_type preserves normal behavior
        valid_exp = self.categorizer.predict_with_backend_mapping("Netflix monthly subscription", transaction_type="EXPENSE")
        self.assertEqual(valid_exp["predicted_category"], "Entertainment")
        self.assertTrue(valid_exp["backend_mapping"]["type_compatible"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

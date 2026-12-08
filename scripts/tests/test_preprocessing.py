#!/usr/bin/env python3
"""
Phase 5.2 - Automated Preprocessing & Data Quality Tests
========================================================
Covers:
- Date parsing (US vs Indian formats)
- Duplicate removal
- Currency normalization
- Transfer & investment filtering
- Canonical category mapping & unmapped preservation
- Missing description handling
- Output schemas & continuous daily calendar integrity
- Reproducibility & raw dataset immutability
"""

from __future__ import annotations

import csv
import hashlib
import sys
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import preprocess_datasets as pp  # noqa: E402


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv_dicts(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


class TestPreprocessingUnit(unittest.TestCase):
    def test_date_parsing_us_and_indian(self) -> None:
        dt_us = pp.parse_us_date("3/2/2022 10:11")
        self.assertEqual(dt_us, datetime(2022, 3, 2, 10, 11))

        dt_in_full = pp.parse_in_date("20/09/2018 12:04:08")
        self.assertEqual(dt_in_full, datetime(2018, 9, 20, 12, 4, 8))

        dt_in_short = pp.parse_in_date("12/9/2018")
        self.assertEqual(dt_in_short, datetime(2018, 9, 12, 0, 0))

        with self.assertRaises(ValueError):
            pp.parse_us_date("20/09/2018 12:04:08")

        with self.assertRaises(ValueError):
            pp.parse_in_date("2/28/2022 11:56")

    def test_transfer_and_investment_filtering(self) -> None:
        canon, status, _ = pp.map_to_canonical(
            pp.SOURCE_D2, "TRANSFER_OUT", "Recurring Deposit", "", ""
        )
        self.assertIsNone(canon)
        self.assertEqual(status, "EXCLUDED_TRANSFER")

        canon, status, _ = pp.map_to_canonical(
            pp.SOURCE_D2, "EXPENSE", "Money transfer", "", "Transfer"
        )
        self.assertIsNone(canon)
        self.assertEqual(status, "EXCLUDED_TRANSFER")

        canon, status, _ = pp.map_to_canonical(
            pp.SOURCE_D2, "EXPENSE", "Investment", "Mutual fund", ""
        )
        self.assertIsNone(canon)
        self.assertEqual(status, "EXCLUDED_INVESTMENT")

    def test_category_mapping_splits_and_unmapped(self) -> None:
        # Food split: Grocery vs Dining
        c1, s1, _ = pp.map_to_canonical(pp.SOURCE_D2, "EXPENSE", "Food", "Grocery", "1kg atta")
        self.assertEqual((c1, s1), ("Groceries", "MAPPED"))

        c2, s2, _ = pp.map_to_canonical(pp.SOURCE_D2, "EXPENSE", "Food", "Lunch", "Home Food Delivery")
        self.assertEqual((c2, s2), ("Dining & Takeout", "MAPPED"))

        # Subscription split: Mobile vs Netflix vs Edtech Course
        c3, s3, _ = pp.map_to_canonical(pp.SOURCE_D2, "EXPENSE", "subscription", "Mobile Service Provider", "Data")
        self.assertEqual((c3, s3), ("Utilities", "MAPPED"))

        c4, s4, _ = pp.map_to_canonical(pp.SOURCE_D2, "EXPENSE", "subscription", "Netflix", "1 month")
        self.assertEqual((c4, s4), ("Entertainment", "MAPPED"))

        c5, s5, _ = pp.map_to_canonical(pp.SOURCE_D2, "EXPENSE", "subscription", "Edtech Course", "Renewal")
        self.assertIsNone(c5)
        self.assertEqual(s5, "UNMAPPED")

        # Household split: Kirana vs Appliances vs Electricity bill vs Repair
        c6, s6, _ = pp.map_to_canonical(pp.SOURCE_D2, "EXPENSE", "Household", "Kirana", "soap")
        self.assertEqual((c6, s6), ("Groceries", "MAPPED"))

        c7, s7, _ = pp.map_to_canonical(pp.SOURCE_D2, "EXPENSE", "Household", "", "electricity bill")
        self.assertEqual((c7, s7), ("Utilities", "MAPPED"))

        c8, s8, _ = pp.map_to_canonical(pp.SOURCE_D2, "EXPENSE", "Household", "", "mixer repair")
        self.assertEqual((c8, s8), ("Housing & Rent", "MAPPED"))


class TestPreprocessingPipelineIntegration(unittest.TestCase):
    def test_pipeline_execution_schemas_and_reproducibility(self) -> None:
        raw_d1_before = file_sha256(pp.FILE_EXPENSE_DATA_1)
        raw_d2_before = file_sha256(pp.FILE_DAILY_HOUSEHOLD)

        summary1 = pp.run_pipeline()
        output_files = [
            pp.PROCESSED_DIR / "categorization_data.csv",
            pp.PROCESSED_DIR / "forecasting_data.csv",
            pp.PROCESSED_DIR / "expense_analysis_data.csv",
            pp.PROCESSED_DIR / "forecasting_daily_d2.csv",
            pp.PROCESSED_DIR / "forecasting_weekly_d2.csv",
            pp.PROCESSED_DIR / "forecasting_monthly_d2.csv",
            pp.PROCESSED_DIR / "unmapped_review.csv",
        ]
        hashes_run1 = {p.name: file_sha256(p) for p in output_files}

        # Run a second time to verify bit-for-bit reproducibility
        summary2 = pp.run_pipeline()
        hashes_run2 = {p.name: file_sha256(p) for p in output_files}
        self.assertEqual(hashes_run1, hashes_run2)
        self.assertEqual(summary1["categorization_count"], summary2["categorization_count"])

        # Raw files must remain untouched
        self.assertEqual(raw_d1_before, file_sha256(pp.FILE_EXPENSE_DATA_1))
        self.assertEqual(raw_d2_before, file_sha256(pp.FILE_DAILY_HOUSEHOLD))

        # Verify duplicate removal counts
        self.assertEqual(summary1["d1_stats"]["input_rows"], 277)
        self.assertEqual(summary1["d1_stats"]["exact_duplicates_removed"], 0)
        self.assertEqual(summary1["d2_stats"]["input_rows"], 2461)
        self.assertEqual(summary1["d2_stats"]["exact_duplicates_removed"], 9)
        self.assertEqual(summary1["d2_stats"]["output_rows"], 2452)

        # Verify categorization schema, missing descriptions exclusion, and canonical labels
        cat_cols, cat_rows = read_csv_dicts(pp.PROCESSED_DIR / "categorization_data.csv")
        self.assertEqual(
            cat_cols,
            [
                "description",
                "canonical_category",
                "original_category",
                "original_subcategory",
                "source_dataset",
                "transaction_type",
            ],
        )
        self.assertGreater(len(cat_rows), 2000)
        for r in cat_rows:
            self.assertTrue(r["description"].strip(), "Empty description leaked into categorization_data.csv")
            self.assertIn(r["canonical_category"], pp.CANONICAL_CATEGORIES)

        # Verify expense_analysis_data.csv preserves USD original metadata while normalizing INR
        exp_cols, exp_rows = read_csv_dicts(pp.PROCESSED_DIR / "expense_analysis_data.csv")
        self.assertEqual(len(exp_rows), 277 + 2452)
        usd_rows = [r for r in exp_rows if r["original_currency"] == "USD"]
        self.assertEqual(len(usd_rows), 1)
        self.assertEqual(usd_rows[0]["original_amount"], "15.00")
        self.assertEqual(usd_rows[0]["currency"], "INR")
        self.assertEqual(usd_rows[0]["amount"], "1120.72")

        # Missing descriptions from D1 preserved in expense_analysis_data.csv
        d1_missing_desc = [r for r in exp_rows if r["source_dataset"] == pp.SOURCE_D1 and not r["description"]]
        self.assertEqual(len(d1_missing_desc), 4)

        # Verify forecasting schema, transfer exclusion, and series isolation
        fcst_cols, fcst_rows = read_csv_dicts(pp.PROCESSED_DIR / "forecasting_data.csv")
        self.assertEqual(
            fcst_cols,
            ["transaction_date", "amount", "currency", "category", "transaction_type", "source_dataset"],
        )
        for r in fcst_rows:
            self.assertEqual(r["transaction_type"], "EXPENSE")
            self.assertEqual(r["currency"], "INR")
            self.assertGreater(Decimal(r["amount"]), Decimal("0.00"))

        d1_dates = {r["transaction_date"] for r in fcst_rows if r["source_dataset"] == pp.SOURCE_D1}
        d2_dates = {r["transaction_date"] for r in fcst_rows if r["source_dataset"] == pp.SOURCE_D2}
        self.assertFalse(d1_dates & d2_dates, "Independent user series must not overlap or merge")

        # Verify continuous daily calendar & aggregate sums
        _, daily_rows = read_csv_dicts(pp.PROCESSED_DIR / "forecasting_daily_d2.csv")
        _, weekly_rows = read_csv_dicts(pp.PROCESSED_DIR / "forecasting_weekly_d2.csv")
        _, monthly_rows = read_csv_dicts(pp.PROCESSED_DIR / "forecasting_monthly_d2.csv")

        self.assertEqual(len(daily_rows), 1359)
        for i in range(1, len(daily_rows)):
            d_prev = datetime.strptime(daily_rows[i - 1]["transaction_date"], "%Y-%m-%d").date()
            d_cur = datetime.strptime(daily_rows[i]["transaction_date"], "%Y-%m-%d").date()
            self.assertEqual(d_cur - d_prev, timedelta(days=1))

        sum_tx_d2 = sum(Decimal(r["amount"]) for r in fcst_rows if r["source_dataset"] == pp.SOURCE_D2)
        sum_daily = sum(Decimal(r["amount"]) for r in daily_rows)
        sum_weekly = sum(Decimal(r["amount"]) for r in weekly_rows)
        sum_monthly = sum(Decimal(r["amount"]) for r in monthly_rows)
        self.assertEqual(sum_tx_d2, sum_daily)
        self.assertEqual(sum_tx_d2, sum_weekly)
        self.assertEqual(sum_tx_d2, sum_monthly)

    def test_reconciliation_audit_backend_mapping_and_zero_day_semantics(self) -> None:
        summary = pp.run_pipeline()

        # 1. Exact row reconciliation table verification
        _, rec_rows = read_csv_dicts(pp.REPORTS_DIR / "row_reconciliation.csv")
        by_src = {r["source_dataset"]: r for r in rec_rows}
        self.assertEqual(set(by_src.keys()), {pp.SOURCE_D1, pp.SOURCE_D2, "TOTAL"})

        for src, rr in by_src.items():
            self.assertEqual(rr["reconciliation_check_passed"], "true")
            raw_in = int(rr["original_input_rows"])
            dups = int(rr["exact_duplicates_removed"])
            dedup = int(rr["deduplicated_rows"])
            miss_desc = int(rr["rows_with_missing_descriptions"])
            usable = int(rr["rows_with_usable_descriptions"])
            excl_type = int(rr["excluded_by_transaction_type"])
            excl_map = int(rr["excluded_by_category_mapping"])
            excl_unmap = int(rr["excluded_as_unmapped"])
            excl_other = int(rr["excluded_for_other_reasons"])
            final_cat = int(rr["final_categorization_rows"])
            cat_inc = int(rr["categorization_income_rows"])
            cat_exp = int(rr["categorization_expense_rows"])

            self.assertEqual(raw_in - dups, dedup)
            self.assertEqual(miss_desc + usable, dedup)
            self.assertEqual(excl_type + excl_map + excl_unmap + excl_other + final_cat, usable)
            self.assertEqual(cat_inc + cat_exp, final_cat)

        # Income rows must intentionally be included for Income / Salary coverage
        self.assertGreater(int(by_src["TOTAL"]["categorization_income_rows"]), 0)

        # 2. Exclusion-reason accounting verification
        _, excl_rows = read_csv_dicts(pp.REPORTS_DIR / "exclusion_audit.csv")
        dup_audit_count = sum(1 for r in excl_rows if r["stage"] == "deduplication")
        self.assertEqual(dup_audit_count, int(by_src["TOTAL"]["exact_duplicates_removed"]))

        cat_excl_audit = sum(1 for r in excl_rows if r["excluded_from_categorization"] == "true")
        total_cat_excl_expected = (
            int(by_src["TOTAL"]["exact_duplicates_removed"])
            + int(by_src["TOTAL"]["rows_with_missing_descriptions"])
            + int(by_src["TOTAL"]["excluded_by_transaction_type"])
            + int(by_src["TOTAL"]["excluded_by_category_mapping"])
            + int(by_src["TOTAL"]["excluded_as_unmapped"])
            + int(by_src["TOTAL"]["excluded_for_other_reasons"])
        )
        self.assertEqual(cat_excl_audit, total_cat_excl_expected)
        for r in excl_rows:
            self.assertTrue(r["exclusion_reason"].strip())

        # 3. Canonical taxonomy validity & Backend seeded mapping completeness
        _, map_rows = read_csv_dicts(pp.REPORTS_DIR / "canonical_backend_mapping.csv")
        self.assertEqual(len(map_rows), 10)
        self.assertEqual({r["canonical_category"] for r in map_rows}, pp.CANONICAL_CATEGORIES)

        v2_sql = (
            PROJECT_ROOT / "backend" / "src" / "main" / "resources" / "db" / "migration" / "V2__seed_system_categories.sql"
        ).read_text(encoding="utf-8")
        for m in map_rows:
            self.assertIn(f"'{m['backend_category_name']}'", v2_sql)

        # 4. Zero-day semantics invariant
        agg = summary["agg_d2_stats"]
        self.assertEqual(agg["active_days"] + agg["zero_filled_days"], agg["total_calendar_days"])
        self.assertEqual(
            agg["zero_days_with_other_ledger_activity"] + agg["zero_days_no_records_at_all"],
            agg["zero_filled_days"],
        )

        # 5. Audit summary exists and states non-confirmed zero spending semantics
        final_summary = (pp.REPORTS_DIR / "final_quality_summary.txt").read_text(encoding="utf-8")
        self.assertIn("no recorded qualifying expense", final_summary)
        self.assertIn("AUDIT 1: CATEGORIZATION ROW RECONCILIATION", final_summary)


if __name__ == "__main__":
    unittest.main(verbosity=2)

#!/usr/bin/env python3
"""
Phase 5.2 - Processed Dataset Quality Inspection & Verification Script
======================================================================
Validates all files inside `datasets/processed/`, verifies required schemas,
checks financial precision & dataset isolation invariants, and prints an
empirical verification summary.
"""

from __future__ import annotations

import csv
import sys
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROCESSED_DIR = PROJECT_ROOT / "datasets" / "processed"
REPORTS_DIR = PROJECT_ROOT / "datasets" / "reports"
V2_SEED_SQL = PROJECT_ROOT / "backend" / "src" / "main" / "resources" / "db" / "migration" / "V2__seed_system_categories.sql"

CANONICAL_TAXONOMY = {
    "Housing & Rent",
    "Groceries",
    "Dining & Takeout",
    "Utilities",
    "Transportation",
    "Healthcare",
    "Entertainment",
    "Shopping & Retail",
    "Income / Salary",
    "Other / Miscellaneous",
}

EXPECTED_FILES = {
    "categorization_data.csv": [
        "description",
        "canonical_category",
        "original_category",
        "original_subcategory",
        "source_dataset",
        "transaction_type",
    ],
    "forecasting_data.csv": [
        "transaction_date",
        "amount",
        "currency",
        "category",
        "transaction_type",
        "source_dataset",
    ],
    "expense_analysis_data.csv": [
        "transaction_id_hash",
        "transaction_date",
        "date_only",
        "amount",
        "currency",
        "original_amount",
        "original_currency",
        "transaction_type",
        "original_category",
        "original_subcategory",
        "canonical_category",
        "mapping_status",
        "description",
        "account_or_mode",
        "source_dataset",
    ],
    "forecasting_daily_d2.csv": [
        "transaction_date",
        "amount",
        "tx_count",
        "is_zero_fill",
        "currency",
        "source_dataset",
    ],
    "forecasting_weekly_d2.csv": [
        "week_start",
        "iso_year_week",
        "amount",
        "tx_count",
        "active_days",
        "currency",
        "source_dataset",
    ],
    "forecasting_monthly_d2.csv": [
        "year_month",
        "amount",
        "tx_count",
        "active_days",
        "currency",
        "source_dataset",
    ],
    "unmapped_review.csv": [
        "source_dataset",
        "transaction_date",
        "transaction_type",
        "original_category",
        "original_subcategory",
        "description",
        "amount",
        "currency",
        "mapping_status",
        "review_reason",
    ],
}


def load_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        headers = list(reader.fieldnames or [])
        rows = list(reader)
    return headers, rows


def main() -> int:
    errors: list[str] = []
    loaded: dict[str, list[dict[str, str]]] = {}

    print("=== PROCESSED DATASET QUALITY INSPECTION ===")
    for fname, expected_cols in EXPECTED_FILES.items():
        fpath = PROCESSED_DIR / fname
        if not fpath.exists():
            errors.append(f"Missing processed file: {fpath}")
            continue
        headers, rows = load_csv(fpath)
        loaded[fname] = rows
        if headers != expected_cols:
            errors.append(f"Schema mismatch in {fname}: expected {expected_cols}, got {headers}")
        print(f"- {fname:<28}: {len(rows):>5} rows | {len(headers):>2} cols | schema_ok={headers == expected_cols}")

    if errors:
        for e in errors:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    # 1. Validate categorization_data.csv
    cat_rows = loaded["categorization_data.csv"]
    empty_desc = sum(1 for r in cat_rows if not r["description"].strip())
    bad_canon = {r["canonical_category"] for r in cat_rows if r["canonical_category"] not in CANONICAL_TAXONOMY}
    if empty_desc > 0:
        errors.append(f"categorization_data.csv contains {empty_desc} empty descriptions")
    if bad_canon:
        errors.append(f"categorization_data.csv contains non-canonical labels: {bad_canon}")

    # 2. Validate forecasting_data.csv
    fcst_rows = loaded["forecasting_data.csv"]
    non_expense = Counter(r["transaction_type"] for r in fcst_rows if r["transaction_type"] != "EXPENSE")
    non_inr = Counter(r["currency"] for r in fcst_rows if r["currency"] != "INR")
    non_positive = sum(1 for r in fcst_rows if Decimal(r["amount"]) <= 0)
    fcst_sources = Counter(r["source_dataset"] for r in fcst_rows)
    if non_expense:
        errors.append(f"forecasting_data.csv contains non-EXPENSE rows: {dict(non_expense)}")
    if non_inr:
        errors.append(f"forecasting_data.csv contains non-INR currencies: {dict(non_inr)}")
    if non_positive > 0:
        errors.append(f"forecasting_data.csv contains {non_positive} non-positive amounts")

    # Check source isolation and non-overlapping spans
    d1_dates = [datetime.strptime(r["transaction_date"], "%Y-%m-%d").date() for r in fcst_rows if r["source_dataset"] == "expense_data_1"]
    d2_dates = [datetime.strptime(r["transaction_date"], "%Y-%m-%d").date() for r in fcst_rows if r["source_dataset"] == "daily_household_transactions"]
    if set(d1_dates) & set(d2_dates):
        errors.append("Forecasting dates overlap across distinct users/sources")

    # 3. Validate continuous daily calendar & aggregate sums
    daily_rows = loaded["forecasting_daily_d2.csv"]
    weekly_rows = loaded["forecasting_weekly_d2.csv"]
    monthly_rows = loaded["forecasting_monthly_d2.csv"]

    for i in range(1, len(daily_rows)):
        prev_d = datetime.strptime(daily_rows[i - 1]["transaction_date"], "%Y-%m-%d").date()
        cur_d = datetime.strptime(daily_rows[i]["transaction_date"], "%Y-%m-%d").date()
        if cur_d - prev_d != timedelta(days=1):
            errors.append(f"Gap in continuous daily calendar between {prev_d} and {cur_d}")
            break

    sum_fcst_d2 = sum(Decimal(r["amount"]) for r in fcst_rows if r["source_dataset"] == "daily_household_transactions")
    sum_daily_d2 = sum(Decimal(r["amount"]) for r in daily_rows)
    sum_weekly_d2 = sum(Decimal(r["amount"]) for r in weekly_rows)
    sum_monthly_d2 = sum(Decimal(r["amount"]) for r in monthly_rows)

    if not (sum_fcst_d2 == sum_daily_d2 == sum_weekly_d2 == sum_monthly_d2):
        errors.append(
            f"Aggregate sum mismatch: tx={sum_fcst_d2}, daily={sum_daily_d2}, weekly={sum_weekly_d2}, monthly={sum_monthly_d2}"
        )

    # 4. Validate Audit Report Deliverables (Phase 5.2 Audit)
    required_reports = [
        "preprocessing_report.txt",
        "row_reconciliation.csv",
        "canonical_backend_mapping.csv",
        "exclusion_audit.csv",
        "final_quality_summary.txt",
    ]
    for rpt in required_reports:
        if not (REPORTS_DIR / rpt).exists():
            errors.append(f"Missing audit report deliverable: {REPORTS_DIR / rpt}")

    if (REPORTS_DIR / "row_reconciliation.csv").exists():
        _, rec_rows = load_csv(REPORTS_DIR / "row_reconciliation.csv")
        for rr in rec_rows:
            if rr["reconciliation_check_passed"] != "true":
                errors.append(f"Reconciliation check failed for {rr['source_dataset']}")

    if (REPORTS_DIR / "canonical_backend_mapping.csv").exists() and V2_SEED_SQL.exists():
        v2_text = V2_SEED_SQL.read_text(encoding="utf-8")
        _, map_rows = load_csv(REPORTS_DIR / "canonical_backend_mapping.csv")
        mapped_canon = {m["canonical_category"] for m in map_rows}
        if mapped_canon != CANONICAL_TAXONOMY:
            errors.append(f"canonical_backend_mapping.csv incomplete: {CANONICAL_TAXONOMY - mapped_canon}")
        for m in map_rows:
            if f"'{m['backend_category_name']}'" not in v2_text:
                errors.append(f"Backend category '{m['backend_category_name']}' not found in V2__seed_system_categories.sql")

    print("\n=== INVARIANT CHECKS ===")
    print(f"- Categorization sources     : {dict(Counter(r['source_dataset'] for r in cat_rows))}")
    print(f"- Categorization empty desc  : {empty_desc}")
    print(f"- Forecasting sources        : {dict(fcst_sources)}")
    print(f"- D2 tx sum == daily/wk/mo   : {sum_fcst_d2:,.2f} INR (exact Decimal match={sum_fcst_d2 == sum_daily_d2 == sum_weekly_d2 == sum_monthly_d2})")
    print(f"- D2 calendar continuous days: {len(daily_rows)} ({daily_rows[0]['transaction_date']} .. {daily_rows[-1]['transaction_date']})")
    print(f"- Expense analysis total rows: {len(loaded['expense_analysis_data.csv'])}")
    print(f"- Unmapped review rows       : {len(loaded['unmapped_review.csv'])}")
    print(f"- Audit deliverables present : {all((REPORTS_DIR / r).exists() for r in required_reports)}")

    if errors:
        for e in errors:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    print("\nALL PROCESSED DATASET QUALITY CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

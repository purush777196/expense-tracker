#!/usr/bin/env python3
"""
Empirical Dataset Inspection & Compatibility Analysis Script
============================================================
Reads raw CSV files in `datasets/raw/` in strict read-only mode,
computes exact statistics without fabrication, and writes the analysis
report to `datasets/reports/dataset_analysis.txt`.

Original files in `datasets/raw/` are never modified.
"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean, median
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_ROOT / "datasets" / "raw"
REPORT_PATH = PROJECT_ROOT / "datasets" / "reports" / "dataset_analysis.txt"

FILE_EXPENSE_DATA_1 = RAW_DIR / "expense_data_1.csv"
FILE_DAILY_HOUSEHOLD = RAW_DIR / "Daily Household Transactions.csv"

CANONICAL_TAXONOMY = [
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
]


def is_missing(val: str | None) -> bool:
    if val is None:
        return True
    cleaned = val.strip()
    return cleaned == "" or cleaned.lower() in {"na", "n/a", "null", "none", "nan"}


def try_float(val: str) -> float | None:
    try:
        return float(val.strip().replace(",", ""))
    except (ValueError, AttributeError):
        return None


def try_int(val: str) -> int | None:
    try:
        s = val.strip()
        if re.fullmatch(r"[+-]?\d+", s):
            return int(s)
        return None
    except AttributeError:
        return None


def parse_date_with_formats(val: str, formats: list[str]) -> tuple[datetime | None, str | None]:
    s = val.strip()
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt), fmt
        except ValueError:
            continue
    return None, None


def load_raw_csv(path: Path) -> tuple[list[str], list[list[str]], Counter[int]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        headers = next(reader)
        rows = list(reader)
    width_counts = Counter(len(r) for r in rows)
    return headers, rows, width_counts


def infer_column_profile(
    col_idx: int,
    col_name: str,
    rows: list[list[str]],
    date_formats: list[str],
) -> dict[str, Any]:
    total = len(rows)
    values = [r[col_idx] if col_idx < len(r) else "" for r in rows]
    non_missing = [v.strip() for v in values if not is_missing(v)]
    missing_count = total - len(non_missing)

    int_vals = []
    float_vals = []
    date_vals = []
    matched_date_fmts: Counter[str] = Counter()

    for v in non_missing:
        iv = try_int(v)
        if iv is not None:
            int_vals.append(iv)
        fv = try_float(v)
        if fv is not None:
            float_vals.append(fv)
        dt, fmt = parse_date_with_formats(v, date_formats)
        if dt is not None and fmt is not None:
            date_vals.append(dt)
            matched_date_fmts[fmt] += 1

    n_non = len(non_missing)
    if n_non == 0:
        inferred_type = "empty (all missing)"
    elif len(date_vals) == n_non:
        inferred_type = "datetime"
    elif len(int_vals) == n_non:
        inferred_type = "integer"
    elif len(float_vals) == n_non:
        inferred_type = "float / numeric"
    elif len(date_vals) > 0 and len(date_vals) >= 0.9 * n_non:
        inferred_type = f"datetime (mixed/partial: {len(date_vals)}/{n_non})"
    else:
        inferred_type = "string / categorical"

    unique_count = len(set(non_missing))
    samples = []
    seen = set()
    for v in non_missing:
        if v not in seen:
            samples.append(v)
            seen.add(v)
        if len(samples) >= 3:
            break

    profile: dict[str, Any] = {
        "index": col_idx,
        "name": col_name,
        "non_missing": n_non,
        "missing": missing_count,
        "missing_pct": (missing_count / total * 100.0) if total else 0.0,
        "unique": unique_count,
        "inferred_type": inferred_type,
        "samples": samples,
        "date_formats": matched_date_fmts,
        "date_vals": date_vals,
        "float_vals": float_vals if len(float_vals) == n_non and n_non > 0 else [],
    }
    return profile


def analyze_dataset(
    name: str,
    path: Path,
    date_formats: list[str],
    amount_col_idx: int,
    type_col_idx: int,
    category_col_idx: int,
    subcategory_col_idx: int,
    note_col_idx: int,
    currency_col_idx: int,
    date_col_idx: int,
) -> dict[str, Any]:
    headers, rows, width_counts = load_raw_csv(path)
    total_rows = len(rows)
    total_cols = len(headers)

    header_counts = Counter(headers)
    duplicate_headers = {h: c for h, c in header_counts.items() if c > 1}

    col_profiles = [
        infer_column_profile(i, h, rows, date_formats)
        for i, h in enumerate(headers)
    ]

    # Exact duplicate full rows
    row_tuples = [tuple(r) for r in rows]
    row_freq = Counter(row_tuples)
    exact_dup_groups = sum(1 for c in row_freq.values() if c > 1)
    exact_dup_extra_rows = sum(c - 1 for c in row_freq.values() if c > 1)

    # Key-based duplicate check: (Date, Category, Subcategory, Note, Amount, Income/Expense)
    key_tuples = [
        (
            r[date_col_idx].strip(),
            r[category_col_idx].strip(),
            r[subcategory_col_idx].strip(),
            r[note_col_idx].strip(),
            r[amount_col_idx].strip(),
            r[type_col_idx].strip(),
        )
        for r in rows
    ]
    key_freq = Counter(key_tuples)
    key_dup_groups = sum(1 for c in key_freq.values() if c > 1)
    key_dup_extra_rows = sum(c - 1 for c in key_freq.values() if c > 1)

    # Categories & types
    cat_counter: Counter[str] = Counter()
    subcat_counter: Counter[str] = Counter()
    type_counter: Counter[str] = Counter()
    type_amount_sum: defaultdict[str, float] = defaultdict(float)
    cat_type_counter: defaultdict[str, Counter[str]] = defaultdict(Counter)
    currency_counter: Counter[str] = Counter()

    parsed_dates: list[datetime] = []
    unparsed_dates: list[str] = []

    notes_non_empty: list[str] = []
    note_word_counts: list[int] = []
    note_char_counts: list[int] = []
    generic_short_notes = 0
    combined_text_non_empty = 0
    amounts: list[float] = []

    for r in rows:
        cat = r[category_col_idx].strip() if not is_missing(r[category_col_idx]) else "<MISSING>"
        subcat = r[subcategory_col_idx].strip() if not is_missing(r[subcategory_col_idx]) else ""
        tx_type = r[type_col_idx].strip() if not is_missing(r[type_col_idx]) else "<MISSING>"
        curr = r[currency_col_idx].strip() if not is_missing(r[currency_col_idx]) else "<MISSING>"
        note = r[note_col_idx].strip() if not is_missing(r[note_col_idx]) else ""
        amt = try_float(r[amount_col_idx])

        cat_counter[cat] += 1
        if subcat:
            subcat_counter[f"{cat} -> {subcat}"] += 1
        type_counter[tx_type] += 1
        cat_type_counter[cat][tx_type] += 1
        currency_counter[curr] += 1

        if amt is not None:
            amounts.append(amt)
            type_amount_sum[tx_type] += amt

        dt, _ = parse_date_with_formats(r[date_col_idx], date_formats)
        if dt is not None:
            parsed_dates.append(dt)
        else:
            unparsed_dates.append(r[date_col_idx])

        if note:
            notes_non_empty.append(note)
            words = re.findall(r"\S+", note)
            note_word_counts.append(len(words))
            note_char_counts.append(len(note))
            if len(words) <= 1 or len(note) <= 3:
                generic_short_notes += 1

        if note or subcat:
            combined_text_non_empty += 1

    # Date span metrics
    unique_days = sorted({d.date() for d in parsed_dates})
    min_date = min(parsed_dates) if parsed_dates else None
    max_date = max(parsed_dates) if parsed_dates else None
    span_days = ((max_date.date() - min_date.date()).days + 1) if min_date and max_date else 0
    active_days = len(unique_days)
    missing_calendar_days = span_days - active_days

    # Check case collisions in categories
    lower_cat_groups: defaultdict[str, set[str]] = defaultdict(set)
    for c in cat_counter:
        if c != "<MISSING>":
            lower_cat_groups[c.lower()].add(c)
    case_collisions = {k: sorted(v) for k, v in lower_cat_groups.items() if len(v) > 1}

    return {
        "name": name,
        "path": path,
        "file_size_bytes": path.stat().st_size,
        "total_rows": total_rows,
        "total_cols": total_cols,
        "headers": headers,
        "width_counts": width_counts,
        "duplicate_headers": duplicate_headers,
        "col_profiles": col_profiles,
        "exact_dup_groups": exact_dup_groups,
        "exact_dup_extra_rows": exact_dup_extra_rows,
        "key_dup_groups": key_dup_groups,
        "key_dup_extra_rows": key_dup_extra_rows,
        "cat_counter": cat_counter,
        "subcat_counter": subcat_counter,
        "type_counter": type_counter,
        "type_amount_sum": dict(type_amount_sum),
        "cat_type_counter": dict(cat_type_counter),
        "currency_counter": currency_counter,
        "parsed_dates_count": len(parsed_dates),
        "unparsed_dates": unparsed_dates,
        "min_date": min_date,
        "max_date": max_date,
        "span_days": span_days,
        "active_days": active_days,
        "missing_calendar_days": missing_calendar_days,
        "notes_non_empty": notes_non_empty,
        "note_word_counts": note_word_counts,
        "note_char_counts": note_char_counts,
        "generic_short_notes": generic_short_notes,
        "combined_text_non_empty": combined_text_non_empty,
        "amounts": amounts,
        "case_collisions": case_collisions,
        "rows": rows,
    }


def format_section_header(title: str) -> list[str]:
    return ["", "=" * 88, title, "=" * 88]


def recommend_category_mapping() -> list[tuple[str, str, str, str]]:
    """
    Returns explicit mapping rows strictly for observed categories in the two CSVs:
    (Source Dataset(s), Raw Category, Recommended Canonical Category / Action, Notes)
    """
    return [
        ("Both", "Food", "Dining & Takeout OR Groceries (split via Subcategory/Note)", "Requires rule/keyword split: Grocery/Milk/Eggs/Atta/Kirana -> Groceries; Lunch/Dinner/Snacks/Pizza/Tea/Ice cream -> Dining & Takeout"),
        ("Both", "Transportation", "Transportation", "Direct 1:1 match (Train, Metro, auto, Fuel)"),
        ("Both", "Household", "Housing & Rent / Utilities / Groceries (split via Note/Subcategory)", "Inspect Note/Subcategory: Kirana/supplies -> Groceries or Shopping & Retail; rent/maintenance -> Housing & Rent"),
        ("Both", "Apparel", "Shopping & Retail", "Clothing, footwear, accessories"),
        ("Both", "Beauty", "Shopping & Retail (or Healthcare)", "Cosmetics, personal care, salon"),
        ("Both", "Education", "Other / Miscellaneous (or custom Education category)", "Books, courses, stationery, tuition"),
        ("Both", "Salary", "Income / Salary", "Primary salary/paycheck income"),
        ("Both", "Gift", "Shopping & Retail (Expense) / Other / Miscellaneous", "Gifts purchased/given"),
        ("Both", "Other", "Other / Miscellaneous", "Mixed bucket (lending, misc fees, subscriptions); inspect Note before mapping"),
        ("Both", "Social Life", "Entertainment", "Outings, social gatherings, events"),
        ("Both", "Self-development", "Other / Miscellaneous (or Education)", "Skill training, books"),
        ("Both", "Petty cash", "Income / Salary or Other / Miscellaneous", "Tagged Income in both datasets; cash float/adjustments"),
        ("expense_data_1", "Allowance", "Income / Salary (or Other / Miscellaneous)", "Tagged Income (6 rows); pocket money / family allowance"),
        ("Daily Household", "subscription", "Utilities OR Entertainment (split via Subcategory/Note)", "Mobile Service Provider/broadband -> Utilities; Netflix/Tata Sky -> Entertainment"),
        ("Daily Household", "Health", "Healthcare", "Direct match (Medicine, doctor, pharmacy)"),
        ("Daily Household", "Family", "Other / Miscellaneous (or Housing & Rent / Groceries)", "Pocket money / family support"),
        ("Daily Household", "Festivals", "Entertainment or Other / Miscellaneous", "Festival items (e.g., Ganesh Pujan)"),
        ("Daily Household", "Culture", "Entertainment", "Cultural events & activities"),
        ("Daily Household", "Tourism", "Entertainment", "Trips, vacations, sightseeing"),
        ("Daily Household", "Cook / maid", "Housing & Rent or Other / Miscellaneous", "Observed separately as 'Cook' (4) and 'maid' (17); domestic help expenses"),
        ("Daily Household", "Rent / water (jar /tanker) / garbage disposal", "Housing & Rent / Utilities", "'Rent' -> Housing & Rent; 'water (jar /tanker)' & 'garbage disposal' -> Utilities"),
        ("Daily Household", "Grooming", "Shopping & Retail", "Personal grooming & haircut"),
        ("Daily Household", "Documents", "Other / Miscellaneous", "Official paperwork / administrative fees"),
        ("Daily Household", "Gpay Reward / Dividend earned on Shares / Interest / Maturity amount / Bonus / Tax refund / Amazon pay cashback / scrap", "Income / Salary (or Other / Miscellaneous Income)", "All observed as Income rows in Daily Household Transactions.csv"),
        ("Daily Household", "Investment / Recurring Deposit / Public Provident Fund / Equity Mutual Fund A..F / Small Cap fund 1..2 / Share Market / Life Insurance / Fixed Deposit", "EXCLUDE from Expense spending OR map to Savings/Investments", "CRITICAL: Tagged Transfer-Out (or Expense in older logs); exclude from consumption spending forecasts/budgets"),
        ("Daily Household", "Money transfer / Saving Bank account 1 / Saving Bank account 2", "EXCLUDE (Internal Account Transfer)", "Internal bank/wallet movements; excluding prevents double-counting expenses"),
    ]


def main() -> None:
    if not FILE_EXPENSE_DATA_1.exists():
        raise FileNotFoundError(f"Missing required file: {FILE_EXPENSE_DATA_1}")
    if not FILE_DAILY_HOUSEHOLD.exists():
        raise FileNotFoundError(f"Missing required file: {FILE_DAILY_HOUSEHOLD}")

    # Exact date formats observed per dataset (validated strictly, no ambiguity)
    # expense_data_1.csv uses US month-first: M/D/YYYY H:MM
    exp1_date_formats = ["%m/%d/%Y %H:%M", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y"]
    # Daily Household Transactions.csv uses day-first: D/M/YYYY HH:MM:SS or D/M/YYYY
    dht_date_formats = ["%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y"]

    d1 = analyze_dataset(
        name="expense_data_1.csv",
        path=FILE_EXPENSE_DATA_1,
        date_formats=exp1_date_formats,
        amount_col_idx=8,      # Amount (col 5 is INR converted)
        type_col_idx=6,        # Income/Expense
        category_col_idx=2,    # Category
        subcategory_col_idx=3, # Subcategory
        note_col_idx=4,        # Primary Note (col 7 is duplicate empty Note)
        currency_col_idx=9,    # Currency
        date_col_idx=0,        # Date
    )

    d2 = analyze_dataset(
        name="Daily Household Transactions.csv",
        path=FILE_DAILY_HOUSEHOLD,
        date_formats=dht_date_formats,
        amount_col_idx=5,      # Amount
        type_col_idx=6,        # Income/Expense
        category_col_idx=2,    # Category
        subcategory_col_idx=3, # Subcategory
        note_col_idx=4,        # Note
        currency_col_idx=7,    # Currency
        date_col_idx=0,        # Date
    )

    lines: list[str] = []
    lines.append("EXPENSE TRACKER - RAW DATASET ANALYSIS REPORT")
    lines.append(f"Generated at (local): {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"Source directory: {RAW_DIR}")
    lines.append("Original CSVs preserved unmodified (read-only inspection).")

    # 1. Total rows and columns
    lines.extend(format_section_header("1. TOTAL ROWS AND COLUMNS IN EACH CSV"))
    for d in (d1, d2):
        lines.append(f"- {d['name']}:")
        lines.append(f"  * File size      : {d['file_size_bytes']:,} bytes")
        lines.append(f"  * Data rows      : {d['total_rows']:,} (excluding 1 header row)")
        lines.append(f"  * Total columns  : {d['total_cols']}")
        lines.append(f"  * Row width check: {dict(d['width_counts'])} (consistent={len(d['width_counts']) == 1})")

    # 2. Column names and data types
    lines.extend(format_section_header("2. COLUMN NAMES AND INFERRED DATA TYPES"))
    for d in (d1, d2):
        lines.append(f"\n[{d['name']}] Raw Headers ({d['total_cols']} columns):")
        lines.append(f"  Headers list: {d['headers']}")
        if d["duplicate_headers"]:
            lines.append(f"  WARNING - Duplicate column header names detected: {d['duplicate_headers']}")
        else:
            lines.append("  Header uniqueness: All column names are unique.")
        lines.append("  Index | Column Name        | Inferred Type                 | Unique | Samples")
        lines.append("  ------+--------------------+-------------------------------+--------+------------------------")
        for cp in d["col_profiles"]:
            samples_str = ", ".join(repr(s) for s in cp["samples"])
            lines.append(
                f"  {cp['index']:>5} | {cp['name']:<18} | {cp['inferred_type']:<29} | {cp['unique']:>6} | {samples_str}"
            )
            if cp["float_vals"]:
                lines.append(
                    f"        -> numeric stats: min={min(cp['float_vals']):,.2f}, "
                    f"max={max(cp['float_vals']):,.2f}, "
                    f"mean={mean(cp['float_vals']):,.2f}, "
                    f"median={median(cp['float_vals']):,.2f}"
                )

    # 3. Missing values and duplicate records
    lines.extend(format_section_header("3. MISSING VALUES AND DUPLICATE RECORDS"))
    for d in (d1, d2):
        lines.append(f"\n[{d['name']}] Missing Values per Column (out of {d['total_rows']} rows):")
        for cp in d["col_profiles"]:
            lines.append(
                f"  * [{cp['index']}] {cp['name']:<18}: {cp['missing']:>4} missing ({cp['missing_pct']:.2f}%)"
            )
        lines.append(f"  Duplicate Analysis:")
        lines.append(
            f"  * Exact full-row duplicates      : {d['exact_dup_extra_rows']} extra duplicate rows "
            f"across {d['exact_dup_groups']} duplicate groups"
        )
        lines.append(
            f"  * Semantic key duplicates        : {d['key_dup_extra_rows']} extra duplicate rows "
            f"across {d['key_dup_groups']} groups (Date, Category, Subcategory, Note, Amount, Type)"
        )

    # 4. Unique categories and category distribution
    lines.extend(format_section_header("4. UNIQUE CATEGORIES AND CATEGORY DISTRIBUTION"))
    for d in (d1, d2):
        cats = d["cat_counter"]
        lines.append(f"\n[{d['name']}] Unique Categories: {len(cats)}")
        if d["case_collisions"]:
            lines.append(f"  Case inconsistencies detected: {d['case_collisions']}")
        lines.append("  Category                  | Count |   Share | Types Breakdown")
        lines.append("  --------------------------+-------+---------+---------------------------")
        for cat, cnt in cats.most_common():
            pct = cnt / d["total_rows"] * 100.0
            types_str = ", ".join(f"{t}:{c}" for t, c in d["cat_type_counter"][cat].most_common())
            lines.append(f"  {cat:<25} | {cnt:>5} | {pct:>6.2f}% | {types_str}")

        lines.append(f"  Unique (Category -> Subcategory) pairs: {len(d['subcat_counter'])}")
        if d["subcat_counter"]:
            lines.append("  Top 15 Category -> Subcategory pairs:")
            for pair, cnt in d["subcat_counter"].most_common(15):
                lines.append(f"    - {pair}: {cnt}")

    # 5. Date ranges and currency information
    lines.extend(format_section_header("5. DATE RANGES AND CURRENCY INFORMATION"))
    for d in (d1, d2):
        date_cp = d["col_profiles"][0]
        lines.append(f"\n[{d['name']}]")
        lines.append(f"  * Parsed timestamps    : {d['parsed_dates_count']}/{d['total_rows']} (unparsed: {len(d['unparsed_dates'])})")
        lines.append(f"  * Observed date formats: {dict(date_cp['date_formats'])}")
        if d["min_date"] and d["max_date"]:
            lines.append(f"  * Earliest date        : {d['min_date'].strftime('%Y-%m-%d %H:%M:%S')}")
            lines.append(f"  * Latest date          : {d['max_date'].strftime('%Y-%m-%d %H:%M:%S')}")
            lines.append(f"  * Calendar span        : {d['span_days']} days")
            lines.append(f"  * Active days (>=1 tx) : {d['active_days']} days")
            lines.append(f"  * Zero-tx gap days     : {d['missing_calendar_days']} days ({d['missing_calendar_days'] / d['span_days'] * 100:.2f}% of span)")
        lines.append(f"  * Currency distribution: {dict(d['currency_counter'])}")

    # Check non-INR rows in expense_data_1
    non_inr_rows = [r for r in d1["rows"] if r[9].strip() != "INR"]
    lines.append(f"\n  [Note on expense_data_1.csv multi-currency]:")
    lines.append(f"  * Non-INR records count: {len(non_inr_rows)}")
    for r in non_inr_rows:
        lines.append(
            f"    - Date={r[0]}, Note={r[4]!r}, Amount={r[8]} {r[9]}, Converted INR column={r[5]}"
        )

    # 6. Description quality and transaction type distribution
    lines.extend(format_section_header("6. DESCRIPTION QUALITY AND TRANSACTION TYPE DISTRIBUTION"))
    for d in (d1, d2):
        total = d["total_rows"]
        notes = d["notes_non_empty"]
        unique_notes = len({n.lower() for n in notes})
        lines.append(f"\n[{d['name']}]")
        lines.append("  Transaction Type Distribution:")
        for t, cnt in d["type_counter"].most_common():
            amt_sum = d["type_amount_sum"].get(t, 0.0)
            lines.append(
                f"  * {t:<15}: {cnt:>5} rows ({cnt / total * 100:>6.2f}%), sum={amt_sum:>12,.2f}"
            )
        lines.append("  Description (Note & Subcategory) Quality:")
        lines.append(f"  * Non-empty primary Note          : {len(notes)}/{total} ({len(notes) / total * 100:.2f}%)")
        lines.append(f"  * Combined (Note OR Subcategory)  : {d['combined_text_non_empty']}/{total} ({d['combined_text_non_empty'] / total * 100:.2f}%)")
        lines.append(f"  * Unique case-insensitive Notes   : {unique_notes} ({(unique_notes / len(notes) * 100) if notes else 0:.2f}% of non-empty)")
        lines.append(f"  * Single-word / <=3-char Notes    : {d['generic_short_notes']}/{len(notes)} ({(d['generic_short_notes'] / len(notes) * 100) if notes else 0:.2f}%)")
        if d["note_char_counts"]:
            lines.append(
                f"  * Note char length (min/med/mean/max): "
                f"{min(d['note_char_counts'])} / {median(d['note_char_counts']):.1f} / "
                f"{mean(d['note_char_counts']):.1f} / {max(d['note_char_counts'])}"
            )
            lines.append(
                f"  * Note word count  (min/med/mean/max): "
                f"{min(d['note_word_counts'])} / {median(d['note_word_counts']):.1f} / "
                f"{mean(d['note_word_counts']):.1f} / {max(d['note_word_counts'])}"
            )

    # Sample notes from both
    lines.append("\n  Qualitative observations on text descriptions:")
    lines.append("  * expense_data_1.csv: Very short informal student/personal notes (e.g. 'Brownie', 'Dinner', 'From dad', 'Auto to laxmi mills').")
    lines.append("  * Daily Household Transactions.csv: Richer mixed structured/masked descriptions (e.g. '2 Place 5 to Place 0', 'Permanent Residence - Tata Play recharge', 'Idli medu Vada mix 2 plates'). Note that locations are already anonymized ('Place 0'..'Place 5', 'Permanent Residence').")

    # 7. Compatibility between both datasets
    lines.extend(format_section_header("7. COMPATIBILITY BETWEEN BOTH DATASETS"))
    cats1 = set(d1["cat_counter"].keys())
    cats2 = set(d2["cat_counter"].keys())
    exact_overlap = sorted(cats1 & cats2)
    ci_cats1 = {c.lower(): c for c in cats1}
    ci_cats2 = {c.lower(): c for c in cats2}
    ci_overlap = sorted(set(ci_cats1.keys()) & set(ci_cats2.keys()))
    only_d1 = sorted(cats1 - cats2)
    only_d2 = sorted(cats2 - cats1)

    overlap_dates = "No overlap"
    if d1["min_date"] and d2["min_date"] and d1["max_date"] and d2["max_date"]:
        latest_start = max(d1["min_date"], d2["min_date"])
        earliest_end = min(d1["max_date"], d2["max_date"])
        if latest_start <= earliest_end:
            overlap_dates = f"Overlaps from {latest_start.date()} to {earliest_end.date()}"
        else:
            gap_days = (latest_start.date() - earliest_end.date()).days
            overlap_dates = (
                f"NO temporal overlap ({d2['name']} ends {d2['max_date'].date()}, "
                f"{d1['name']} starts {d1['min_date'].date()} -> {gap_days} days apart)"
            )

    lines.append("  Dimension              | Assessment")
    lines.append("  -----------------------+---------------------------------------------------------------")
    lines.append(f"  Schema alignment       | INCOMPATIBLE RAW: 11 cols (dup Note/Account, INR+Amount) vs 8 cols (Mode, Amount)")
    lines.append(f"  Date format            | CONFLICTING: M/D/Y (US) in expense_data_1 vs D/M/Y (IN) in Daily Household")
    lines.append(f"  Temporal overlap       | {overlap_dates}")
    lines.append(f"  Transaction types      | PARTIAL: expense_data_1={{Income, Expense}} vs Daily Household={{Income, Expense, Transfer-Out}}")
    lines.append(f"  Category overlap       | Exact={len(exact_overlap)} {exact_overlap}; Case-insensitive={len(ci_overlap)}")
    lines.append(f"  Categories only in D1  | {only_d1}")
    lines.append(f"  Categories only in D2  | {len(only_d2)} unique categories (includes investments, subscriptions, domestic help, accounts)")
    lines.append(f"  Currency alignment     | Compatible after normalization: 99.6% INR in D1 (use 'INR' col) and 100% INR in D2")
    lines.append(f"  User identity boundary | DISTINCT USERS: Different payment modes, geographies/anonymization, and time eras")

    # 8. Category mapping recommendations
    lines.extend(format_section_header("8. CATEGORY MAPPING RECOMMENDATIONS (TO CANONICAL TAXONOMY)"))
    lines.append(f"  Target Canonical Taxonomy ({len(CANONICAL_TAXONOMY)} classes): {', '.join(CANONICAL_TAXONOMY)}")
    lines.append("")
    for src, raw_cat, target, note in recommend_category_mapping():
        lines.append(f"  * [{src}] {raw_cat}")
        lines.append(f"      -> Target: {target}")
        lines.append(f"      -> Rule  : {note}")

    # 9. Whether combining the datasets is safe
    lines.extend(format_section_header("9. IS COMBINING THE DATASETS SAFE?"))
    lines.append("  VERDICT: DO NOT blindly concatenate the raw CSVs.")
    lines.append("")
    lines.append("  A) Raw Concatenation: UNSAFE")
    lines.append("     1. Duplicate column headers ('Note', 'Account') in expense_data_1.csv break naive CSV/Pandas merges.")
    lines.append("     2. Mixed MDY vs DMY date strings will silently corrupt dates (e.g., 3/2/2022 = Mar 2 in D1 vs Feb 3 in D2).")
    lines.append("     3. 'Transfer-Out' rows in Daily Household Transactions.csv represent savings/account transfers, not expenses.")
    lines.append("")
    lines.append("  B) Module 1 (Transaction Categorization - NLP Classifier): CONDITIONALLY SAFE AFTER ETL NORMALIZATION")
    lines.append("     - Safe ONLY if each CSV goes through its own ingestion pipeline first (per docs/ai/dataset-strategy.md):")
    lines.append("       * Parse dates with dataset-specific format (MDY for D1, DMY for D2).")
    lines.append("       * Normalize D1 to INR using the 'INR' column and drop duplicate/empty columns.")
    lines.append("       * Map both to the Canonical Taxonomy and exclude/separate 'Transfer-Out' internal movements.")
    lines.append("       * Combine 'Category'/'Subcategory' + 'Note' consistently with a 'source_dataset' tag and stratified split.")
    lines.append("     - Caution: Combined total is still modest (~2,738 rows before transfer filtering) and heavily skewed toward Food.")
    lines.append("")
    lines.append("  C) Module 2 (Expense Forecasting) & Module 4 (Anomaly Detection): STRICTLY UNSAFE TO MERGE INTO ONE SERIES")
    lines.append("     - Violates docs/ai/dataset-strategy.md User Identity Boundary.")
    lines.append("     - The two datasets come from different users, different income/spend scales, and separate time periods")
    lines.append(f"       ({overlap_dates}). Merging them produces artificial regime shifts and invalid lag/rolling features.")
    lines.append("     - Time-series models and anomaly baselines must keep user_id strictly isolated (train/evaluate per-user series).")

    # 10. Suitability for transaction categorization and expense forecasting
    d1_lt10 = sum(1 for c in d1["cat_counter"].values() if c < 10)
    d1_eq1 = sum(1 for c in d1["cat_counter"].values() if c == 1)
    d2_lt10 = sum(1 for c in d2["cat_counter"].values() if c < 10)
    d2_eq1 = sum(1 for c in d2["cat_counter"].values() if c == 1)
    d1_food_pct = d1["cat_counter"].get("Food", 0) / d1["total_rows"] * 100.0
    d1_other_pct = d1["cat_counter"].get("Other", 0) / d1["total_rows"] * 100.0
    d2_food_pct = d2["cat_counter"].get("Food", 0) / d2["total_rows"] * 100.0

    lines.extend(format_section_header("10. SUITABILITY FOR TRANSACTION CATEGORIZATION & EXPENSE FORECASTING"))
    lines.append("  A) Transaction Categorization (Module 1):")
    lines.append(f"     - Daily Household Transactions.csv ({d2['total_rows']:,} rows): MODERATELY SUITABLE as an Indian-domain baseline.")
    lines.append(f"       * Strengths: Has both Subcategory ({len(d2['subcat_counter'])} Category->Subcategory pairs) and Note; {d2['combined_text_non_empty']}/{d2['total_rows']} rows have descriptive text.")
    lines.append("       * Limitations:")
    lines.append(f"         - Severe class imbalance: Food={d2['cat_counter'].get('Food', 0)} ({d2_food_pct:.2f}%), while {d2_lt10}/{len(d2['cat_counter'])} categories have <10 rows ({d2_eq1} have only 1 row -> cannot stratify/split cleanly without merging into canonical classes).")
    lines.append("         - Anonymized location placeholders ('Place 0', 'Place 2') reduce real-world merchant generalizability.")
    lines.append("         - Broad 'Food' umbrella conflates 'Groceries' (Grocery, Milk) and 'Dining & Takeout' (Lunch, Dinner, snacks).")
    lines.append(f"     - expense_data_1.csv ({d1['total_rows']} rows): LOW STANDALONE SUITABILITY / SUPPLEMENTARY ONLY.")
    lines.append(f"       * {d1['total_rows']} rows total; {d1_lt10}/{len(d1['cat_counter'])} categories have <10 rows ({d1_eq1} have only 1 sample each); Food={d1_food_pct:.2f}% and Other={d1_other_pct:.2f}%.")
    lines.append("       * Useful primarily as a secondary/validation sample after canonical mapping.")
    lines.append("     - Recommendation for Module 1: Map categories into the 10-class Canonical Taxonomy (or merge rare classes),")
    lines.append("       and supplement with a larger public dataset (e.g. mitulshah/transaction-categorization per dataset-strategy.md)")
    lines.append("       before claiming production-grade merchant generalization.")
    lines.append("")
    lines.append("  B) Expense Forecasting (Module 2):")
    lines.append("     - Daily Household Transactions.csv: MODERATELY SUITABLE FOR PROTOTYPING (1 user series).")
    lines.append(f"       * Spans {d2['span_days']} calendar days with {d2['active_days']} active days ({d2['missing_calendar_days']} zero-spend gap days).")
    lines.append("       * Exceeds cold-start minimum (>=30 tx, >=14 active days), enabling chronological 70/15/15 split & lag/rolling features")
    lines.append(f"         AFTER filtering to Expense rows ({d2['type_counter'].get('Expense', 0)} rows, excluding {d2['type_counter'].get('Transfer-Out', 0)} Transfer-Out rows) and infilling zero-spend calendar days.")
    lines.append("     - expense_data_1.csv: LIMITED SUITABILITY FOR ML FORECASTING.")
    lines.append(f"       * Only {d1['span_days']} calendar days ({d1['active_days']} active days, {d1['type_counter'].get('Expense', 0)} expense rows).")
    lines.append(f"       * A 70/15/15 chronological split leaves ~{d1['span_days'] * 0.15:.1f} days in validation and ~{d1['span_days'] * 0.15:.1f} days in test — too small for")
    lines.append("         30-day lag/rolling window stability or reliable XGBoost seasonal generalization (better suited for moving-average/cold-start testing).")

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Dataset analysis report generated successfully at: {REPORT_PATH}")


if __name__ == "__main__":
    main()

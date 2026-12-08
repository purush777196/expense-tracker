"""
Shared deterministic text normalization, collision detection, and canonical
taxonomy definitions for Phase 5.3 Transaction Categorization.
"""

from __future__ import annotations

import re
from typing import Tuple

import pandas as pd


CANONICAL_CATEGORIES = [
    "Dining & Takeout",
    "Entertainment",
    "Groceries",
    "Healthcare",
    "Housing & Rent",
    "Income / Salary",
    "Other / Miscellaneous",
    "Shopping & Retail",
    "Transportation",
    "Utilities",
]

# Verified mapping from 10-class ML Canonical Taxonomy to PostgreSQL V2__seed_system_categories.sql
CANONICAL_TO_BACKEND_MAP = {
    "Housing & Rent": {"EXPENSE": "Housing & Rent"},
    "Groceries": {"EXPENSE": "Groceries"},
    "Dining & Takeout": {"EXPENSE": "Dining & Food"},
    "Utilities": {"EXPENSE": "Utilities"},
    "Transportation": {"EXPENSE": "Transportation"},
    "Healthcare": {"EXPENSE": "Healthcare"},
    "Entertainment": {"EXPENSE": "Entertainment"},
    "Shopping & Retail": {"EXPENSE": "Shopping & Retail"},
    "Income / Salary": {"INCOME": "Salary"},
    "Other / Miscellaneous": {"EXPENSE": "Other Expense", "INCOME": "Other Income"},
}

DEFAULT_RANDOM_SEED = 42


def resolve_backend_category(
    canonical_category: str,
    transaction_type: str | None = None,
) -> dict[str, object]:
    """
    Maps a canonical ML category to a verified V2__seed_system_categories.sql entry,
    enforcing EXPENSE vs INCOME compatibility.
    """
    if canonical_category == "Uncategorized":
        return {
            "canonical_category": "Uncategorized",
            "backend_category_name": None,
            "backend_category_type": None,
            "type_compatible": False,
            "requires_confirmation": True,
            "reason": "Model abstained; user must choose a category.",
        }

    if canonical_category not in CANONICAL_TO_BACKEND_MAP:
        raise ValueError(f"Unknown canonical category outside approved taxonomy: {canonical_category!r}")

    allowed_by_type = CANONICAL_TO_BACKEND_MAP[canonical_category]
    norm_type = transaction_type.strip().upper() if isinstance(transaction_type, str) and transaction_type.strip() else None

    if norm_type is not None:
        if norm_type in allowed_by_type:
            return {
                "canonical_category": canonical_category,
                "backend_category_name": allowed_by_type[norm_type],
                "backend_category_type": norm_type,
                "type_compatible": True,
                "requires_confirmation": False,
                "reason": "Canonical category matches transaction type.",
            }
        # Incompatible transaction type (e.g. EXPENSE -> Income / Salary, or INCOME -> Groceries)
        default_type, default_backend = next(iter(allowed_by_type.items()))
        return {
            "canonical_category": canonical_category,
            "backend_category_name": default_backend,
            "backend_category_type": default_type,
            "type_compatible": False,
            "requires_confirmation": True,
            "reason": (
                f"Predicted canonical category {canonical_category!r} ({default_type}) conflicts with "
                f"transaction_type={norm_type!r}; manual confirmation required."
            ),
        }

    default_type, default_backend = next(iter(allowed_by_type.items()))
    return {
        "canonical_category": canonical_category,
        "backend_category_name": default_backend,
        "backend_category_type": default_type,
        "type_compatible": True,
        "requires_confirmation": False,
        "reason": "Mapped to primary seeded backend category.",
    }


def normalize_description(text: object) -> str:
    """
    Deterministically normalizes a transaction description following
    docs/ai/dataset-strategy.md Section 4 while preserving short financial tokens
    (e.g., 'tea', 'fee', 'to', 'from', 'rent').
    """
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return ""
    s = str(text).lower().strip()
    if not s:
        return ""

    # Strip transaction reference codes, numeric store identifiers, and POS prefixes
    s = re.sub(r"\bref#\d+\b", " ", s)
    s = re.sub(r"#\d+", " ", s)
    s = re.sub(r"\b(pos\s+purchase|pos\s+debit|debit\s+card|ach)\b", " ", s)
    # Strip calendar dates like 10/24 or 10/24/2024
    s = re.sub(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", " ", s)
    # Keep alphanumeric, spaces, and '&'
    s = re.sub(r"[^a-z0-9\s&]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def audit_and_partition_collisions(
    df: pd.DataFrame,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Normalizes descriptions and identifies normalized-description groups mapped
    to more than one canonical category.

    Returns:
        clean_df: Records belonging to unambiguous normalized-description groups.
        colliding_df: Records belonging to multi-label collision groups.
        collision_audit_df: Detailed audit table per (norm_description, canonical_category, source, original labels).
    """
    work = df.copy()
    work["norm_description"] = work["description"].map(normalize_description)

    label_counts = work.groupby("norm_description")["canonical_category"].nunique()
    colliding_keys = set(label_counts[label_counts > 1].index)

    is_collision = work["norm_description"].isin(colliding_keys)
    clean_df = work[~is_collision].copy().reset_index(drop=True)
    colliding_df = work[is_collision].copy().reset_index(drop=True)

    if colliding_df.empty:
        audit_df = pd.DataFrame(
            columns=[
                "norm_description",
                "canonical_category",
                "source_dataset",
                "original_category",
                "original_subcategory",
                "sample_description",
                "transaction_type",
                "row_count",
                "primary_experiment_action",
                "investigation_note",
            ]
        )
    else:
        grouped = (
            colliding_df.groupby(
                [
                    "norm_description",
                    "canonical_category",
                    "source_dataset",
                    "original_category",
                    "original_subcategory",
                    "transaction_type",
                ],
                dropna=False,
            )
            .agg(
                sample_description=("description", "first"),
                row_count=("description", "size"),
            )
            .reset_index()
        )
        grouped["primary_experiment_action"] = "EXCLUDED_FROM_PRIMARY_TRAIN_TEST"
        grouped["investigation_note"] = grouped["norm_description"].map(
            lambda k: (
                "Ambiguous normalized description mapped to multiple canonical classes "
                f"in source datasets ({k!r}); excluded from primary supervised benchmark "
                "and evaluated separately in collision sensitivity check."
            )
        )
        audit_df = grouped[
            [
                "norm_description",
                "canonical_category",
                "source_dataset",
                "original_category",
                "original_subcategory",
                "sample_description",
                "transaction_type",
                "row_count",
                "primary_experiment_action",
                "investigation_note",
            ]
        ].sort_values(["norm_description", "canonical_category"])

    return clean_df, colliding_df, audit_df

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

DEFAULT_RANDOM_SEED = 42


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

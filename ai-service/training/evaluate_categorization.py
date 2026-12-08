"""
Evaluation metrics, calibration diagnostics, confusion matrix, and source-aware
reporting utilities for Phase 5.3 Transaction Categorization.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    confusion_matrix,
    f1_score,
    precision_recall_fscore_support,
)

_AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(_AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_AI_SERVICE_DIR))

from training.preprocessing import CANONICAL_CATEGORIES  # noqa: E402


def compute_calibration_metrics(
    y_true: np.ndarray,
    y_proba: np.ndarray,
    classes: List[str],
    n_bins: int = 10,
) -> Dict[str, float]:
    """
    Computes Multiclass Brier Score and Top-Label Expected Calibration Error (ECE)
    using equal-width confidence bins on [0, 1].
    """
    class_to_idx = {c: i for i, c in enumerate(classes)}
    y_idx = np.array([class_to_idx[y] for y in y_true])

    # One-hot targets for multiclass Brier score: mean(sum_k (p_ik - y_ik)^2)
    one_hot = np.zeros_like(y_proba, dtype=float)
    one_hot[np.arange(len(y_idx)), y_idx] = 1.0
    brier_score = float(np.mean(np.sum((y_proba - one_hot) ** 2, axis=1)))

    # Top-1 confidence and correctness
    confidences = np.max(y_proba, axis=1)
    pred_idx = np.argmax(y_proba, axis=1)
    accuracies = (pred_idx == y_idx).astype(float)

    bin_edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = len(y_true)
    for b in range(n_bins):
        low, high = bin_edges[b], bin_edges[b + 1]
        if b == 0:
            mask = (confidences >= low) & (confidences <= high)
        else:
            mask = (confidences > low) & (confidences <= high)
        cnt = int(np.sum(mask))
        if cnt > 0:
            bin_acc = float(np.mean(accuracies[mask]))
            bin_conf = float(np.mean(confidences[mask]))
            ece += (cnt / n) * abs(bin_acc - bin_conf)

    return {
        "ece_10_bins": round(ece, 6),
        "multiclass_brier_score": round(brier_score, 6),
        "mean_top_probability": round(float(np.mean(confidences)), 6),
    }


def evaluate_model_predictions(
    model_name: str,
    y_true: np.ndarray,
    y_pred: np.ndarray,
    labels: List[str] = CANONICAL_CATEGORIES,
    y_proba: Optional[np.ndarray] = None,
    proba_classes: Optional[List[str]] = None,
    source_series: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """
    Computes aggregate, per-class, confusion-matrix, calibration, and source-aware
    metrics on an untouched test split.
    """
    acc = float(accuracy_score(y_true, y_pred))
    bal_acc = float(balanced_accuracy_score(y_true, y_pred))
    macro_p, macro_r, macro_f1, _ = precision_recall_fscore_support(
        y_true, y_pred, labels=labels, average="macro", zero_division=0
    )
    _, _, weighted_f1, _ = precision_recall_fscore_support(
        y_true, y_pred, labels=labels, average="weighted", zero_division=0
    )

    p_cls, r_cls, f1_cls, sup_cls = precision_recall_fscore_support(
        y_true, y_pred, labels=labels, average=None, zero_division=0
    )

    per_class_rows = []
    for idx, cls_name in enumerate(labels):
        sup = int(sup_cls[idx])
        per_class_rows.append(
            {
                "model": model_name,
                "canonical_category": cls_name,
                "precision": round(float(p_cls[idx]), 4),
                "recall": round(float(r_cls[idx]), 4),
                "f1_score": round(float(f1_cls[idx]), 4),
                "support": sup,
                "evaluation_status": (
                    "INSUFFICIENT_SUPPORT (<5 test rows)"
                    if sup < 5
                    else "ADEQUATE_TEST_SUPPORT"
                ),
            }
        )

    cm = confusion_matrix(y_true, y_pred, labels=labels)
    cm_df = pd.DataFrame(cm, index=labels, columns=labels)

    calibration: Dict[str, Any] = {
        "supports_probabilities": y_proba is not None,
        "ece_10_bins": None,
        "multiclass_brier_score": None,
        "mean_top_probability": None,
    }
    if y_proba is not None and proba_classes is not None:
        cal = compute_calibration_metrics(y_true, y_proba, proba_classes)
        calibration.update(cal)

    source_metrics: Dict[str, Dict[str, Any]] = {}
    if source_series is not None:
        for src in sorted(set(source_series)):
            mask = source_series == src
            yt = y_true[mask]
            yp = y_pred[mask]
            present_labels = sorted(set(yt))
            s_acc = float(accuracy_score(yt, yp))
            s_macro_f1 = float(
                f1_score(yt, yp, labels=present_labels, average="macro", zero_division=0)
            )
            s_weighted_f1 = float(
                f1_score(yt, yp, labels=present_labels, average="weighted", zero_division=0)
            )
            source_metrics[str(src)] = {
                "support_rows": int(np.sum(mask)),
                "classes_present": len(present_labels),
                "accuracy": round(s_acc, 4),
                "macro_f1_present_classes": round(s_macro_f1, 4),
                "weighted_f1_present_classes": round(s_weighted_f1, 4),
            }

    return {
        "model": model_name,
        "test_support": int(len(y_true)),
        "accuracy": round(acc, 4),
        "balanced_accuracy": round(bal_acc, 4),
        "macro_precision": round(float(macro_p), 4),
        "macro_recall": round(float(macro_r), 4),
        "macro_f1": round(float(macro_f1), 4),
        "weighted_f1": round(float(weighted_f1), 4),
        "calibration": calibration,
        "source_metrics": source_metrics,
        "per_class_rows": per_class_rows,
        "confusion_matrix": cm_df,
    }

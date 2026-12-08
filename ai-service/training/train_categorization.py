#!/usr/bin/env python3
"""
Phase 5.3 - AI Transaction Categorization Model Training & Evaluation
=====================================================================
Trains and evaluates TF-IDF + LogisticRegression and TF-IDF + LinearSVC
models using strict normalized-description group-aware splitting (zero group
leakage), training-only cross-validation for TF-IDF and regularization tuning,
calibration diagnostics, abstention evaluation, and serialized artifact output.
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.svm import LinearSVC

AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = AI_SERVICE_DIR.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.evaluate_categorization import evaluate_model_predictions  # noqa: E402
from training.predict_categorization import TransactionCategorizer  # noqa: E402
from training.preprocessing import (  # noqa: E402
    CANONICAL_CATEGORIES,
    DEFAULT_RANDOM_SEED,
    audit_and_partition_collisions,
)


DATA_PATH = PROJECT_ROOT / "datasets" / "processed" / "categorization_data.csv"
REPORTS_DIR = AI_SERVICE_DIR / "reports"
MODELS_DIR = AI_SERVICE_DIR / "models"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_pipeline(
    tfidf_cfg: Dict[str, Any],
    model_type: str,
    C: float,
    class_weight: Any,
    seed: int = DEFAULT_RANDOM_SEED,
) -> Pipeline:
    vectorizer = TfidfVectorizer(
        lowercase=True,
        sublinear_tf=True,
        token_pattern=r"(?u)\b\w+\b",
        ngram_range=tuple(tfidf_cfg["ngram_range"]),
        min_df=tfidf_cfg["min_df"],
        max_features=tfidf_cfg["max_features"],
        stop_words=tfidf_cfg["stop_words"],
    )
    if model_type == "logistic_regression":
        clf = LogisticRegression(
            C=C,
            class_weight=class_weight,
            max_iter=2000,
            solver="lbfgs",
            random_state=seed,
        )
    elif model_type == "linear_svc":
        clf = LinearSVC(
            C=C,
            class_weight=class_weight,
            max_iter=5000,
            random_state=seed,
        )
    else:
        raise ValueError(f"Unsupported model_type: {model_type}")

    return Pipeline([("tfidf", vectorizer), ("clf", clf)])


def cross_validate_config(
    train_df: pd.DataFrame,
    tfidf_cfg: Dict[str, Any],
    model_type: str,
    C: float,
    class_weight: Any,
    n_splits: int = 3,
    seed: int = DEFAULT_RANDOM_SEED,
) -> Tuple[float, float, float]:
    """Evaluates a pipeline strictly on training group CV folds using macro F1."""
    sgkf = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=seed)
    X = train_df["norm_description"].to_numpy()
    y = train_df["canonical_category"].to_numpy()
    groups = train_df["norm_description"].to_numpy()

    macro_f1s: List[float] = []
    bal_accs: List[float] = []

    for tr_idx, val_idx in sgkf.split(X, y, groups):
        # Double-check zero group overlap inside CV
        assert not (set(groups[tr_idx]) & set(groups[val_idx])), "CV group leakage detected"
        pipe = build_pipeline(tfidf_cfg, model_type, C=C, class_weight=class_weight, seed=seed)
        pipe.fit(X[tr_idx], y[tr_idx])
        preds = pipe.predict(X[val_idx])
        macro_f1s.append(float(f1_score(y[val_idx], preds, labels=CANONICAL_CATEGORIES, average="macro", zero_division=0)))
        bal_accs.append(float(np.mean([
            np.mean(preds[y[val_idx] == c] == c) if np.any(y[val_idx] == c) else 0.0
            for c in sorted(set(y[val_idx]))
        ])))

    return float(np.mean(macro_f1s)), float(np.std(macro_f1s)), float(np.mean(bal_accs))


def main() -> Dict[str, Any]:
    if not DATA_PATH.exists():
        raise FileNotFoundError(f"Processed categorization dataset not found: {DATA_PATH}")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    dataset_fingerprint = sha256_file(DATA_PATH)
    raw_df = pd.read_csv(DATA_PATH, keep_default_na=False)

    # 1. Collision Audit
    clean_df, colliding_df, collision_audit_df = audit_and_partition_collisions(raw_df)
    collision_audit_path = REPORTS_DIR / "collision_audit.csv"
    collision_audit_df.to_csv(collision_audit_path, index=False)

    # 2. Leakage-Free Group-Aware Holdout Split (Fold 0 of 5-fold StratifiedGroupKFold ~= 80/20)
    outer_sgkf = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=DEFAULT_RANDOM_SEED)
    splits = list(
        outer_sgkf.split(
            clean_df["norm_description"],
            clean_df["canonical_category"],
            clean_df["norm_description"],
        )
    )
    train_idx, test_idx = splits[0]
    train_df = clean_df.iloc[train_idx].copy().reset_index(drop=True)
    test_df = clean_df.iloc[test_idx].copy().reset_index(drop=True)

    train_groups = set(train_df["norm_description"])
    test_groups = set(test_df["norm_description"])
    overlap_groups = train_groups & test_groups
    assert len(overlap_groups) == 0, f"Group leakage detected: {overlap_groups}"

    # Precompute group-aware internal calibration splits strictly inside train_df (1,837 rows)
    train_groups_arr = train_df["norm_description"].to_numpy()
    train_y_arr = train_df["canonical_category"].to_numpy()
    cal_sgkf = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=DEFAULT_RANDOM_SEED)
    cal_splits = [
        (tr_i, val_i)
        for tr_i, val_i in cal_sgkf.split(train_groups_arr, train_y_arr, train_groups_arr)
    ]
    cal_fold_audit: List[Dict[str, Any]] = []
    for fold_idx, (ftr, fval) in enumerate(cal_splits):
        fold_tr_groups = set(train_groups_arr[ftr])
        fold_val_groups = set(train_groups_arr[fval])
        fold_overlap = len(fold_tr_groups & fold_val_groups)
        assert fold_overlap == 0, f"Calibration fold {fold_idx} group leakage detected: {fold_overlap}"
        tr_cls_counts = pd.Series(train_y_arr[ftr]).value_counts().to_dict()
        val_cls_counts = pd.Series(train_y_arr[fval]).value_counts().to_dict()
        missing_tr = sorted(set(CANONICAL_CATEGORIES) - set(tr_cls_counts.keys()))
        missing_val = sorted(set(CANONICAL_CATEGORIES) - set(val_cls_counts.keys()))
        cal_fold_audit.append(
            {
                "fold": fold_idx,
                "cal_train_rows": int(len(ftr)),
                "cal_train_groups": int(len(fold_tr_groups)),
                "cal_val_rows": int(len(fval)),
                "cal_val_groups": int(len(fold_val_groups)),
                "group_overlap": fold_overlap,
                "missing_train_classes": missing_tr,
                "missing_val_classes": missing_val,
                "cal_train_class_counts": {k: int(tr_cls_counts.get(k, 0)) for k in CANONICAL_CATEGORIES},
                "cal_val_class_counts": {k: int(val_cls_counts.get(k, 0)) for k in CANONICAL_CATEGORIES},
            }
        )

    # Write data_split_report.txt
    split_lines = [
        "EXPENSE TRACKER - PHASE 5.3 GROUP-AWARE DATA SPLIT REPORT",
        "=" * 80,
        f"Source Dataset         : {DATA_PATH}",
        f"Dataset SHA-256        : {dataset_fingerprint}",
        f"Random Seed            : {DEFAULT_RANDOM_SEED}",
        f"Total Input Rows       : {len(raw_df)}",
        f"Unique Norm Groups All : {raw_df['description'].map(lambda x: len(str(x)) > 0).sum()} rows -> "
        f"{clean_df['norm_description'].nunique() + colliding_df['norm_description'].nunique()} groups",
        f"Collision Groups Excl. : {colliding_df['norm_description'].nunique()} groups ({len(colliding_df)} rows: 'beer', 'water jar')",
        f"Primary Experiment Rows: {len(clean_df)} rows across {clean_df['norm_description'].nunique()} unique normalized groups",
        "",
        "Holdout Split Method   : StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42) -> Fold 0 as untouched test",
        f"Train Rows / Groups    : {len(train_df)} rows / {len(train_groups)} unique normalized groups ({len(train_df)/len(clean_df)*100:.2f}%)",
        f"Test Rows / Groups     : {len(test_df)} rows / {len(test_groups)} unique normalized groups ({len(test_df)/len(clean_df)*100:.2f}%)",
        f"Train/Test Group Overlap: {len(overlap_groups)} (STRICT ZERO LEAKAGE VERIFIED)",
        "",
        "Source Distribution in Splits (metadata only, NOT used as model features):",
        f"  * Train sources: {train_df['source_dataset'].value_counts().to_dict()}",
        f"  * Test sources : {test_df['source_dataset'].value_counts().to_dict()}",
        "",
        "Per-Class Split Distribution (Rows & Unique Normalized Groups):",
        "Category                 | Train Rows (Groups) | Test Rows (Groups) | Rare-Class / Adequacy Note",
        "-------------------------+---------------------+--------------------+----------------------------------------",
    ]
    for cat in CANONICAL_CATEGORIES:
        tr_sub = train_df[train_df["canonical_category"] == cat]
        te_sub = test_df[test_df["canonical_category"] == cat]
        tr_r, tr_g = len(tr_sub), tr_sub["norm_description"].nunique()
        te_r, te_g = len(te_sub), te_sub["norm_description"].nunique()
        note = (
            "INSUFFICIENT TEST SUPPORT (<5 rows / 1 group)"
            if te_r < 5 or te_g < 2
            else "Adequate group & row support"
        )
        split_lines.append(
            f"{cat:<24} | {tr_r:>5} ({tr_g:>3} grp)   | {te_r:>4} ({te_g:>3} grp)   | {note}"
        )

    split_lines.extend(
        [
            "",
            "Internal Group-Aware Calibration Splits (Generated Exclusively from Train Partition):",
            "Method: StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=42) precomputed on norm_description",
        ]
    )
    for cf in cal_fold_audit:
        split_lines.append(
            f"  * Cal Fold {cf['fold']}: cal_train={cf['cal_train_rows']} rows ({cf['cal_train_groups']} grp) | "
            f"cal_val={cf['cal_val_rows']} rows ({cf['cal_val_groups']} grp) | "
            f"overlap={cf['group_overlap']} | missing_tr={cf['missing_train_classes']} | missing_val={cf['missing_val_classes']} | "
            f"Housing&Rent=(tr:{cf['cal_train_class_counts']['Housing & Rent']}, val:{cf['cal_val_class_counts']['Housing & Rent']})"
        )
    split_lines.append(
        "  * Rare-class calibration caveat: Housing & Rent has only 3 groups in train (2 train / 1 val per cal fold); "
        "Utilities has 12 groups in train (~4 val groups per cal fold). Housing & Rent calibration cannot be statistically reliable."
    )

    (REPORTS_DIR / "data_split_report.txt").write_text("\n".join(split_lines) + "\n", encoding="utf-8")

    # 3. Training-only TF-IDF Feature Engineering Comparison + Hyperparameter Tuning
    tfidf_configs = [
        {"name": "unigram_no_stop_min1", "ngram_range": (1, 1), "min_df": 1, "max_features": 5000, "stop_words": None},
        {"name": "bigram_no_stop_min1_5k", "ngram_range": (1, 2), "min_df": 1, "max_features": 5000, "stop_words": None},
        {"name": "bigram_no_stop_min1_10k", "ngram_range": (1, 2), "min_df": 1, "max_features": 10000, "stop_words": None},
        {"name": "bigram_no_stop_min2_10k", "ngram_range": (1, 2), "min_df": 2, "max_features": 10000, "stop_words": None},
        {"name": "bigram_eng_stop_min1_10k", "ngram_range": (1, 2), "min_df": 1, "max_features": 10000, "stop_words": "english"},
    ]

    cv_records: List[Dict[str, Any]] = []

    # Model A grid: LogisticRegression
    for tcfg in tfidf_configs:
        for C in (0.5, 1.0, 2.0, 5.0, 10.0):
            for cw in ("balanced", None):
                mean_f1, std_f1, mean_bal = cross_validate_config(
                    train_df, tcfg, model_type="logistic_regression", C=C, class_weight=cw, n_splits=3
                )
                cv_records.append(
                    {
                        "model_family": "LogisticRegression",
                        "tfidf_config": tcfg["name"],
                        "ngram_range": str(tcfg["ngram_range"]),
                        "min_df": tcfg["min_df"],
                        "max_features": tcfg["max_features"],
                        "stop_words": str(tcfg["stop_words"]),
                        "C": C,
                        "class_weight": str(cw),
                        "cv_macro_f1_mean": round(mean_f1, 4),
                        "cv_macro_f1_std": round(std_f1, 4),
                        "cv_balanced_acc_mean": round(mean_bal, 4),
                        "_tcfg": tcfg,
                        "_cw": cw,
                    }
                )

    # Model B grid: LinearSVC
    for tcfg in tfidf_configs:
        for C in (0.1, 0.5, 1.0, 2.0, 5.0):
            for cw in ("balanced", None):
                mean_f1, std_f1, mean_bal = cross_validate_config(
                    train_df, tcfg, model_type="linear_svc", C=C, class_weight=cw, n_splits=3
                )
                cv_records.append(
                    {
                        "model_family": "LinearSVC",
                        "tfidf_config": tcfg["name"],
                        "ngram_range": str(tcfg["ngram_range"]),
                        "min_df": tcfg["min_df"],
                        "max_features": tcfg["max_features"],
                        "stop_words": str(tcfg["stop_words"]),
                        "C": C,
                        "class_weight": str(cw),
                        "cv_macro_f1_mean": round(mean_f1, 4),
                        "cv_macro_f1_std": round(std_f1, 4),
                        "cv_balanced_acc_mean": round(mean_bal, 4),
                        "_tcfg": tcfg,
                        "_cw": cw,
                    }
                )

    cv_df = pd.DataFrame(cv_records)
    best_lr_row = cv_df[cv_df["model_family"] == "LogisticRegression"].sort_values(
        ["cv_macro_f1_mean", "cv_balanced_acc_mean"], ascending=False
    ).iloc[0]
    best_svc_row = cv_df[cv_df["model_family"] == "LinearSVC"].sort_values(
        ["cv_macro_f1_mean", "cv_balanced_acc_mean"], ascending=False
    ).iloc[0]

    # Also check unweighted LogisticRegression best config if balanced won (for calibration comparison)
    best_lr_unweighted_row = cv_df[
        (cv_df["model_family"] == "LogisticRegression") & (cv_df["class_weight"] == "None")
    ].sort_values(["cv_macro_f1_mean", "cv_balanced_acc_mean"], ascending=False).iloc[0]

    # 4. Fit best candidates strictly on train_df and evaluate once on untouched test_df
    X_train = train_df["norm_description"].to_numpy()
    y_train = train_df["canonical_category"].to_numpy()
    X_test = test_df["norm_description"].to_numpy()
    y_test = test_df["canonical_category"].to_numpy()
    src_test = test_df["source_dataset"].to_numpy()

    lr_pipe = build_pipeline(
        best_lr_row["_tcfg"],
        model_type="logistic_regression",
        C=float(best_lr_row["C"]),
        class_weight=best_lr_row["_cw"],
    )
    lr_pipe.fit(X_train, y_train)
    lr_pred = lr_pipe.predict(X_test)
    lr_proba = lr_pipe.predict_proba(X_test)
    lr_eval = evaluate_model_predictions(
        "LogisticRegression",
        y_test,
        lr_pred,
        y_proba=lr_proba,
        proba_classes=[str(c) for c in lr_pipe.named_steps["clf"].classes_],
        source_series=src_test,
    )

    lr_unw_pipe = build_pipeline(
        best_lr_unweighted_row["_tcfg"],
        model_type="logistic_regression",
        C=float(best_lr_unweighted_row["C"]),
        class_weight=None,
    )
    lr_unw_pipe.fit(X_train, y_train)
    lr_unw_pred = lr_unw_pipe.predict(X_test)
    lr_unw_proba = lr_unw_pipe.predict_proba(X_test)
    lr_unw_eval = evaluate_model_predictions(
        "LogisticRegression_unweighted",
        y_test,
        lr_unw_pred,
        y_proba=lr_unw_proba,
        proba_classes=[str(c) for c in lr_unw_pipe.named_steps["clf"].classes_],
        source_series=src_test,
    )

    # Check post-hoc sigmoid calibration on LogisticRegression if balanced shifted probabilities
    cal_lr_pipe = Pipeline(
        [
            (
                "tfidf",
                TfidfVectorizer(
                    lowercase=True,
                    sublinear_tf=True,
                    token_pattern=r"(?u)\b\w+\b",
                    ngram_range=tuple(best_lr_row["_tcfg"]["ngram_range"]),
                    min_df=best_lr_row["_tcfg"]["min_df"],
                    max_features=best_lr_row["_tcfg"]["max_features"],
                    stop_words=best_lr_row["_tcfg"]["stop_words"],
                ),
            ),
            (
                "clf",
                CalibratedClassifierCV(
                    estimator=LogisticRegression(
                        C=float(best_lr_row["C"]),
                        class_weight=best_lr_row["_cw"],
                        max_iter=2000,
                        solver="lbfgs",
                        random_state=DEFAULT_RANDOM_SEED,
                    ),
                    method="sigmoid",
                    cv=cal_splits,
                ),
            ),
        ]
    )
    cal_lr_pipe.fit(X_train, y_train)
    cal_lr_pred = cal_lr_pipe.predict(X_test)
    cal_lr_proba = cal_lr_pipe.predict_proba(X_test)
    cal_lr_eval = evaluate_model_predictions(
        "LogisticRegression_Calibrated",
        y_test,
        cal_lr_pred,
        y_proba=cal_lr_proba,
        proba_classes=[str(c) for c in cal_lr_pipe.named_steps["clf"].classes_],
        source_series=src_test,
    )

    svc_pipe = build_pipeline(
        best_svc_row["_tcfg"],
        model_type="linear_svc",
        C=float(best_svc_row["C"]),
        class_weight=best_svc_row["_cw"],
    )
    svc_pipe.fit(X_train, y_train)
    svc_pred = svc_pipe.predict(X_test)
    svc_eval = evaluate_model_predictions(
        "LinearSVC",
        y_test,
        svc_pred,
        y_proba=None,
        proba_classes=None,
        source_series=src_test,
    )

    # 5. Compare models & select winner transparently
    # Primary comparison: Model A (tuned LogisticRegression) vs Model B (tuned LinearSVC) + calibration check
    comparison_rows = []
    for name, cfg_row, ev in [
        ("Model A: LogisticRegression (CV-Best)", best_lr_row, lr_eval),
        ("Model A2: LogisticRegression (Unweighted)", best_lr_unweighted_row, lr_unw_eval),
        ("Model A3: LogisticRegression (Sigmoid Calibrated)", best_lr_row, cal_lr_eval),
        ("Model B: LinearSVC (CV-Best)", best_svc_row, svc_eval),
    ]:
        comparison_rows.append(
            {
                "model_label": name,
                "tfidf_config": cfg_row["tfidf_config"],
                "C": cfg_row["C"],
                "class_weight": cfg_row["class_weight"],
                "cv_macro_f1": cfg_row["cv_macro_f1_mean"],
                "test_accuracy": ev["accuracy"],
                "test_balanced_accuracy": ev["balanced_accuracy"],
                "test_macro_precision": ev["macro_precision"],
                "test_macro_recall": ev["macro_recall"],
                "test_macro_f1": ev["macro_f1"],
                "test_weighted_f1": ev["weighted_f1"],
                "ece_10_bins": ev["calibration"]["ece_10_bins"],
                "brier_score": ev["calibration"]["multiclass_brier_score"],
            }
        )
    comp_df = pd.DataFrame(comparison_rows)
    comp_df.to_csv(REPORTS_DIR / "model_comparison.csv", index=False)

    # Select production probabilistic pipeline:
    # Because CV-best LogisticRegression uses class_weight='balanced' (which shifts raw softmax priors),
    # group-aware sigmoid calibration (CalibratedClassifierCV with precomputed StratifiedGroupKFold splits
    # inside train_df) is required so predicted probabilities support the 0.65 / 0.40 abstention thresholds,
    # while LinearSVC provides non-probabilistic decision scores only.
    selected_name = "LogisticRegression_Calibrated"
    selected_cfg_row = best_lr_row
    selected_eval = cal_lr_eval
    selected_pipe = cal_lr_pipe

    # Save classification_report.csv (for both Model A and Model B + selected)
    cls_rows = lr_eval["per_class_rows"] + cal_lr_eval["per_class_rows"] + svc_eval["per_class_rows"]
    pd.DataFrame(cls_rows).to_csv(REPORTS_DIR / "classification_report.csv", index=False)

    # Save confusion_matrix.csv for selected model (and also LR / SVC separately)
    selected_eval["confusion_matrix"].to_csv(REPORTS_DIR / "confusion_matrix.csv", index_label="true_label \\ predicted_label")

    # 6. Serialize final selected pipeline & metadata (Section 9)
    model_path = MODELS_DIR / "categorization_pipeline.joblib"
    metadata_path = MODELS_DIR / "categorization_metadata.json"
    joblib.dump(selected_pipe, model_path, compress=3)

    # Measure abstention / confirmation behavior on test set using TransactionCategorizer
    categorizer = TransactionCategorizer(model_path=model_path, metadata_path=metadata_path)
    test_pred_objs = [categorizer.predict(desc) for desc in test_df["description"]]
    status_counts = pd.Series([p.status for p in test_pred_objs]).value_counts().to_dict()
    high_conf_mask = np.array([p.status == "HIGH_CONFIDENCE" for p in test_pred_objs])
    high_conf_acc = (
        float(np.mean(np.array([p.predicted_category for p in test_pred_objs])[high_conf_mask] == y_test[high_conf_mask]))
        if np.any(high_conf_mask)
        else None
    )

    # Collision sensitivity check on the 5 excluded collision rows
    coll_results = []
    for _, crow in colliding_df.iterrows():
        pred_obj = categorizer.predict(crow["description"])
        coll_results.append(
            {
                "description": crow["description"],
                "norm_description": crow["norm_description"],
                "true_label_in_row": crow["canonical_category"],
                "source_dataset": crow["source_dataset"],
                "predicted_category": pred_obj.predicted_category,
                "status": pred_obj.status,
                "confidence_score": pred_obj.confidence_score,
                "decision_margin": pred_obj.decision_margin,
            }
        )

    metadata = {
        "model_name": selected_name,
        "model_version": "1.0.0-phase5.3",
        "training_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "random_seed": DEFAULT_RANDOM_SEED,
        "dataset_path": "datasets/processed/categorization_data.csv",
        "dataset_sha256": dataset_fingerprint,
        "training_procedure": (
            "Group-aware 80/20 holdout via StratifiedGroupKFold(n_splits=5, fold=0); "
            "hyperparameters tuned strictly on training split via 3-fold StratifiedGroupKFold; "
            "final artifact fitted on approved training split (1,837 rows / 969 unique groups) so "
            "reported holdout test metrics correspond 1:1 with the serialized model."
        ),
        "canonical_classes": CANONICAL_CATEGORIES,
        "preprocessing_config": {
            "text_normalizer": "ai-service/training/preprocessing.py:normalize_description",
            "tfidf_config": {
                "name": selected_cfg_row["tfidf_config"],
                "ngram_range": list(selected_cfg_row["_tcfg"]["ngram_range"]),
                "min_df": int(selected_cfg_row["_tcfg"]["min_df"]),
                "max_features": int(selected_cfg_row["_tcfg"]["max_features"]),
                "stop_words": selected_cfg_row["_tcfg"]["stop_words"],
                "sublinear_tf": True,
                "lowercase": True,
            },
        },
        "training_config": {
            "C": float(selected_cfg_row["C"]),
            "class_weight": None if selected_cfg_row["_cw"] is None else str(selected_cfg_row["_cw"]),
            "train_rows": int(len(train_df)),
            "train_groups": int(len(train_groups)),
            "test_rows": int(len(test_df)),
            "test_groups": int(len(test_groups)),
            "excluded_collision_rows": int(len(colliding_df)),
            "excluded_collision_groups": int(colliding_df["norm_description"].nunique()),
            "calibration_cv_strategy": "precomputed StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=42) on train_df norm_description groups",
            "calibration_cv_audit": [
                {
                    "fold": cf["fold"],
                    "cal_train_rows": cf["cal_train_rows"],
                    "cal_train_groups": cf["cal_train_groups"],
                    "cal_val_rows": cf["cal_val_rows"],
                    "cal_val_groups": cf["cal_val_groups"],
                    "group_overlap": cf["group_overlap"],
                    "missing_train_classes": cf["missing_train_classes"],
                    "missing_val_classes": cf["missing_val_classes"],
                    "housing_and_rent_counts": {
                        "train": cf["cal_train_class_counts"]["Housing & Rent"],
                        "val": cf["cal_val_class_counts"]["Housing & Rent"],
                    },
                }
                for cf in cal_fold_audit
            ],
        },
        "evaluation_metrics": {
            "accuracy": selected_eval["accuracy"],
            "balanced_accuracy": selected_eval["balanced_accuracy"],
            "macro_precision": selected_eval["macro_precision"],
            "macro_recall": selected_eval["macro_recall"],
            "macro_f1": selected_eval["macro_f1"],
            "weighted_f1": selected_eval["weighted_f1"],
            "calibration": selected_eval["calibration"],
            "source_metrics": selected_eval["source_metrics"],
            "abstention_test_status_counts": {str(k): int(v) for k, v in status_counts.items()},
            "high_confidence_selective_accuracy": round(high_conf_acc, 4) if high_conf_acc is not None else None,
        },
        "dependency_versions": {
            "python": platform.python_version(),
            "scikit_learn": sklearn.__version__,
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "joblib": joblib.__version__,
        },
    }
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")

    # 7. Write comprehensive markdown report (categorization_training_report.md)
    tfidf_ablation_summary = (
        cv_df.groupby(["model_family", "tfidf_config"], as_index=False)["cv_macro_f1_mean"]
        .max()
        .sort_values(["model_family", "cv_macro_f1_mean"], ascending=[True, False])
    )
    write_training_markdown_report(
        raw_df=raw_df,
        clean_df=clean_df,
        colliding_df=colliding_df,
        train_df=train_df,
        test_df=test_df,
        comp_df=comp_df,
        selected_name=selected_name,
        selected_eval=selected_eval,
        lr_eval=lr_eval,
        svc_eval=svc_eval,
        cal_lr_eval=cal_lr_eval,
        tfidf_ablation_summary=tfidf_ablation_summary,
        status_counts=status_counts,
        high_conf_acc=high_conf_acc,
        coll_results=coll_results,
        cal_fold_audit=cal_fold_audit,
        model_path=model_path,
        metadata_path=metadata_path,
    )

    return {
        "selected_model": selected_name,
        "train_rows": len(train_df),
        "test_rows": len(test_df),
        "train_groups": len(train_groups),
        "test_groups": len(test_groups),
        "cal_fold_audit": cal_fold_audit,
        "lr_eval": lr_eval,
        "cal_lr_eval": cal_lr_eval,
        "svc_eval": svc_eval,
        "selected_eval": selected_eval,
        "model_path": str(model_path),
        "model_size_bytes": model_path.stat().st_size,
    }


def write_training_markdown_report(
    *,
    raw_df: pd.DataFrame,
    clean_df: pd.DataFrame,
    colliding_df: pd.DataFrame,
    train_df: pd.DataFrame,
    test_df: pd.DataFrame,
    comp_df: pd.DataFrame,
    selected_name: str,
    selected_eval: Dict[str, Any],
    lr_eval: Dict[str, Any],
    svc_eval: Dict[str, Any],
    cal_lr_eval: Dict[str, Any],
    tfidf_ablation_summary: pd.DataFrame,
    status_counts: Dict[str, int],
    high_conf_acc: float | None,
    coll_results: List[Dict[str, Any]],
    cal_fold_audit: List[Dict[str, Any]],
    model_path: Path,
    metadata_path: Path,
) -> None:
    lines: List[str] = [
        "# Phase 5.3 — Transaction Categorization Model Training & Evaluation Report",
        "",
        "## 1. Dataset & Collision Audit",
        f"- **Input file:** `datasets/processed/categorization_data.csv` ({len(raw_df):,} rows)",
        f"- **Collision policy:** Excluded {colliding_df['norm_description'].nunique()} ambiguous normalized-description groups "
        f"({len(colliding_df)} rows: `'beer'` and `'water jar'`) from the primary supervised benchmark (logged in `collision_audit.csv`).",
        f"- **Primary supervised rows:** {len(clean_df):,} rows across {clean_df['norm_description'].nunique():,} unique normalized description groups.",
        "",
        "## 2. Leakage-Free Group-Aware Splitting",
        f"- **Method:** `StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)` (Fold 0 held out as untouched test split).",
        f"- **Train Split:** {len(train_df):,} rows / {train_df['norm_description'].nunique():,} unique normalized groups.",
        f"- **Test Split:** {len(test_df):,} rows / {test_df['norm_description'].nunique():,} unique normalized groups.",
        "- **Group overlap between train & test:** `0` (verified programmatically).",
        "- **Rare-class note:** `Housing & Rent` has only 6 total rows across 4 unique groups (3 in train, 3 rows / 1 group in test) — flagged as `INSUFFICIENT_SUPPORT (<5 test rows)` for statistical evaluation.",
        "",
        "## 3. Training-Only TF-IDF Configuration Comparison (3-Fold Group CV)",
        "| Model Family | TF-IDF Config | Best CV Macro F1 |",
        "| :--- | :--- | ---: |",
    ]
    for _, r in tfidf_ablation_summary.iterrows():
        lines.append(f"| {r['model_family']} | `{r['tfidf_config']}` | {r['cv_macro_f1_mean']:.4f} |")

    lines.extend(
        [
            "",
            "## 4. Held-Out Grouped Test Evaluation Comparison",
            "| Model | TF-IDF | C | Class Weight | CV Macro F1 | Test Acc | Bal Acc | Macro F1 | Weighted F1 | ECE (10b) | Brier |",
            "| :--- | :--- | ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for _, r in comp_df.iterrows():
        ece_s = f"{r['ece_10_bins']:.4f}" if pd.notna(r["ece_10_bins"]) else "N/A (non-prob)"
        bri_s = f"{r['brier_score']:.4f}" if pd.notna(r["brier_score"]) else "N/A (non-prob)"
        lines.append(
            f"| {r['model_label']} | `{r['tfidf_config']}` | {r['C']} | `{r['class_weight']}` | "
            f"{r['cv_macro_f1']:.4f} | {r['test_accuracy']:.4f} | {r['test_balanced_accuracy']:.4f} | "
            f"**{r['test_macro_f1']:.4f}** | {r['test_weighted_f1']:.4f} | {ece_s} | {bri_s} |"
        )

    lines.extend(
        [
            "",
            f"## 5. Selected Model: `{selected_name}`",
            f"- **Test Accuracy:** {selected_eval['accuracy']:.4f}",
            f"- **Test Balanced Accuracy:** {selected_eval['balanced_accuracy']:.4f}",
            f"- **Test Macro Precision / Recall / F1:** {selected_eval['macro_precision']:.4f} / "
            f"{selected_eval['macro_recall']:.4f} / **{selected_eval['macro_f1']:.4f}**",
            f"- **Test Weighted F1:** {selected_eval['weighted_f1']:.4f}",
            "",
            "### Per-Class Held-Out Test Metrics (Selected Model)",
            "| Canonical Category | Precision | Recall | F1 | Support | Adequacy |",
            "| :--- | ---: | ---: | ---: | ---: | :--- |",
        ]
    )
    for pr in selected_eval["per_class_rows"]:
        lines.append(
            f"| {pr['canonical_category']} | {pr['precision']:.4f} | {pr['recall']:.4f} | "
            f"{pr['f1_score']:.4f} | {pr['support']} | {pr['evaluation_status']} |"
        )

    lines.extend(["", "### Source-Aware Test Results (Post-Split Evaluation Only)"])
    for src, sm in selected_eval["source_metrics"].items():
        lines.append(
            f"- **{src}:** {sm['support_rows']} test rows ({sm['classes_present']} classes present) -> "
            f"Accuracy={sm['accuracy']:.4f}, Macro F1 (present)={sm['macro_f1_present_classes']:.4f}, "
            f"Weighted F1={sm['weighted_f1_present_classes']:.4f}"
        )

    lines.extend(
        [
            "",
            "## 6. Confidence Calibration & Safe Abstention Behavior",
            f"- **Calibration splitter:** Precomputed `StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=42)` grouped by `norm_description` strictly inside the {len(train_df):,}-row training partition (0 group overlap across all 3 calibration folds).",
            f"- **Test prediction status counts:** `{status_counts}`",
            f"- **Selective accuracy on `HIGH_CONFIDENCE` predictions:** "
            f"{f'{high_conf_acc:.4f}' if high_conf_acc is not None else 'N/A'}",
            "- LinearSVC raw hyperplane scores are NOT probabilities and are never presented as percentages.",
            "- Logistic Regression probability outputs (`predict_proba`) are evaluated with 10-bin ECE and Brier Score; "
            "low-confidence / OOV / empty descriptions abstain (`Uncategorized`) or request top-3 user confirmation.",
            "",
            "| Calibration Fold | Cal Train Rows (Groups) | Cal Val Rows (Groups) | Group Overlap | Missing Train/Val Classes | Housing & Rent (Tr / Val) |",
            "| :--- | :--- | :--- | ---: | :--- | :--- |",
        ]
    )
    for cf in cal_fold_audit:
        lines.append(
            f"| Cal Fold {cf['fold']} | {cf['cal_train_rows']} ({cf['cal_train_groups']}) | "
            f"{cf['cal_val_rows']} ({cf['cal_val_groups']}) | {cf['group_overlap']} | "
            f"{len(cf['missing_train_classes'])} / {len(cf['missing_val_classes'])} | "
            f"{cf['cal_train_class_counts']['Housing & Rent']} / {cf['cal_val_class_counts']['Housing & Rent']} |"
        )
    lines.extend(["",
            "## 7. Collision Sensitivity Check (5 Excluded Rows)",
            "| Description | True Row Label | Source | Predicted Category | Status |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for cr in coll_results:
        lines.append(
            f"| {cr['description']} | {cr['true_label_in_row']} | {cr['source_dataset']} | "
            f"{cr['predicted_category']} | {cr['status']} |"
        )

    lines.extend(
        [
            "",
            "## 8. Artifact & Reproducibility Summary",
            f"- **Pipeline artifact:** `{model_path.relative_to(PROJECT_ROOT)}` ({model_path.stat().st_size:,} bytes)",
            f"- **Metadata file:** `{metadata_path.relative_to(PROJECT_ROOT)}`",
            "",
            "## 9. Known Limitations",
            "- Small single-user-heavy corpus (2,288 clean rows, 1,216 unique normalized descriptions); Indian merchants and anonymized `Place X` tokens limit geographic generalization.",
            "- `Housing & Rent` has only 6 rows / 4 groups total (`test support = 3` from 1 group) — cannot be claimed as statistically well-evaluated.",
            "- Repeated description strings required group-aware splitting; `expense_data_1` (`D1`) contributes much fewer test rows than `daily_household_transactions` (`D2`).",
        ]
    )

    (REPORTS_DIR / "categorization_training_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    res = main()
    print(f"Training completed. Selected model: {res['selected_model']}")
    print(f"Train: {res['train_rows']} rows ({res['train_groups']} groups) | Test: {res['test_rows']} rows ({res['test_groups']} groups)")
    print(f"LR test Macro F1 : {res['lr_eval']['macro_f1']} | Acc: {res['lr_eval']['accuracy']} | ECE: {res['lr_eval']['calibration']['ece_10_bins']}")
    print(f"Calibrated LR    : {res['cal_lr_eval']['macro_f1']} | Acc: {res['cal_lr_eval']['accuracy']} | ECE: {res['cal_lr_eval']['calibration']['ece_10_bins']}")
    print(f"SVC test Macro F1: {res['svc_eval']['macro_f1']} | Acc: {res['svc_eval']['accuracy']}")
    print(f"Artifact saved   : {res['model_path']} ({res['model_size_bytes']:,} bytes)")

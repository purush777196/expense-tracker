"""
Safe Transaction Categorization Inference Module
================================================
Loads the serialized TF-IDF + Classifier sklearn Pipeline and metadata, enforces
deterministic text normalization, guards empty / OOV descriptions, validates
artifact & probability integrity, checks transaction_type compatibility, and
applies explicit abstention / user-confirmation policies so uncertain predictions
are never silently assigned as high-confidence categories.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import joblib
import numpy as np
from sklearn.pipeline import Pipeline

AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.preprocessing import (  # noqa: E402
    CANONICAL_CATEGORIES,
    normalize_description,
    resolve_backend_category,
)


DEFAULT_MODEL_PATH = AI_SERVICE_DIR / "models" / "categorization_pipeline.joblib"
DEFAULT_METADATA_PATH = AI_SERVICE_DIR / "models" / "categorization_metadata.json"

DEFAULT_HIGH_CONFIDENCE_PROB = 0.65
DEFAULT_ABSTAIN_PROB = 0.40
DEFAULT_SVC_MARGIN_THRESHOLD = 0.35


class ModelArtifactError(ValueError):
    """Raised when a model artifact or metadata file is corrupted or incompatible."""


@dataclass(frozen=True)
class PredictionResult:
    raw_description: str
    normalized_description: str
    predicted_category: str
    status: str  # HIGH_CONFIDENCE | REQUIRES_CONFIRMATION | UNCERTAIN_ABSTAIN
    requires_confirmation: bool
    score_type: str  # calibrated_probability | decision_margin | none | invalid_probability
    confidence_score: Optional[float]
    decision_margin: Optional[float]
    top_candidates: List[Dict[str, Any]]
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "raw_description": self.raw_description,
            "normalized_description": self.normalized_description,
            "predicted_category": self.predicted_category,
            "status": self.status,
            "requires_confirmation": self.requires_confirmation,
            "score_type": self.score_type,
            "confidence_score": self.confidence_score,
            "decision_margin": self.decision_margin,
            "top_candidates": self.top_candidates,
            "reason": self.reason,
        }


class TransactionCategorizer:
    """Thread-safe wrapper around the serialized categorization sklearn pipeline."""

    def __init__(
        self,
        model_path: Path | str = DEFAULT_MODEL_PATH,
        metadata_path: Path | str = DEFAULT_METADATA_PATH,
        high_confidence_threshold: float = DEFAULT_HIGH_CONFIDENCE_PROB,
        abstain_threshold: float = DEFAULT_ABSTAIN_PROB,
        svc_margin_threshold: float = DEFAULT_SVC_MARGIN_THRESHOLD,
    ) -> None:
        self.model_path = Path(model_path)
        self.metadata_path = Path(metadata_path)
        if not self.model_path.exists():
            raise FileNotFoundError(f"Serialized categorization model not found: {self.model_path}")

        try:
            loaded = joblib.load(self.model_path)
        except Exception as exc:
            raise ModelArtifactError(f"Failed to load serialized model artifact {self.model_path}: {exc}") from exc

        if not isinstance(loaded, Pipeline):
            raise ModelArtifactError(
                f"Incompatible model artifact: expected sklearn Pipeline, got {type(loaded).__name__}."
            )
        self.pipeline = loaded

        self.vectorizer = self.pipeline.named_steps.get("tfidf")
        if self.vectorizer is None or not hasattr(self.vectorizer, "vocabulary_") or not self.vectorizer.vocabulary_:
            raise ModelArtifactError(
                "Incompatible model artifact: missing fitted 'tfidf' vectorizer step or empty vocabulary."
            )

        self.classifier = self.pipeline.named_steps.get("clf")
        if self.classifier is None:
            raise ModelArtifactError("Incompatible model artifact: missing 'clf' classifier step.")

        if not hasattr(self.classifier, "classes_") or len(self.classifier.classes_) == 0:
            raise ModelArtifactError("Incompatible classifier artifact: fitted 'classes_' attribute is missing.")

        self.classes: List[str] = [str(c) for c in self.classifier.classes_]
        if set(self.classes) != set(CANONICAL_CATEGORIES):
            raise ModelArtifactError(
                f"Model classes {self.classes} do not match approved canonical taxonomy {CANONICAL_CATEGORIES}."
            )

        self.metadata: Dict[str, Any] = {}
        if self.metadata_path.exists():
            try:
                parsed_meta = json.loads(self.metadata_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ModelArtifactError(f"Corrupted metadata JSON at {self.metadata_path}: {exc}") from exc
            if not isinstance(parsed_meta, dict):
                raise ModelArtifactError(f"Invalid metadata format at {self.metadata_path}: expected JSON object.")
            meta_classes = parsed_meta.get("canonical_classes")
            if meta_classes is not None and set(meta_classes) != set(self.classes):
                raise ModelArtifactError(
                    "Metadata canonical_classes do not match serialized model classifier classes."
                )
            self.metadata = parsed_meta

        self.high_confidence_threshold = high_confidence_threshold
        self.abstain_threshold = abstain_threshold
        self.svc_margin_threshold = svc_margin_threshold

    def _abstain(
        self,
        raw: str,
        norm: str,
        reason: str,
        score_type: str = "none",
        confidence_score: Optional[float] = 0.0,
        decision_margin: Optional[float] = 0.0,
        top_candidates: Optional[List[Dict[str, Any]]] = None,
    ) -> PredictionResult:
        return PredictionResult(
            raw_description=raw,
            normalized_description=norm,
            predicted_category="Uncategorized",
            status="UNCERTAIN_ABSTAIN",
            requires_confirmation=True,
            score_type=score_type,
            confidence_score=confidence_score,
            decision_margin=decision_margin,
            top_candidates=top_candidates or [],
            reason=reason,
        )

    def predict(
        self,
        description: Optional[str],
        transaction_type: Optional[str] = None,
    ) -> PredictionResult:
        raw = "" if description is None else str(description)
        norm = normalize_description(raw)

        if not norm:
            return self._abstain(
                raw,
                norm,
                reason="Empty or non-alphanumeric transaction description.",
            )

        vec = self.vectorizer.transform([norm])
        if vec.nnz == 0:
            return self._abstain(
                raw,
                norm,
                reason="No recognizable vocabulary tokens matched in TF-IDF index (OOV description).",
            )

        if hasattr(self.pipeline, "predict_proba"):
            raw_probs = np.asarray(self.pipeline.predict_proba([norm])[0], dtype=float)
            if (
                raw_probs.ndim != 1
                or raw_probs.shape[0] != len(self.classes)
                or not np.all(np.isfinite(raw_probs))
                or float(np.min(raw_probs)) < -1e-6
                or float(np.max(raw_probs)) > 1.0 + 1e-6
                or abs(float(np.sum(raw_probs)) - 1.0) > 1e-2
            ):
                return self._abstain(
                    raw,
                    norm,
                    score_type="invalid_probability",
                    confidence_score=None,
                    decision_margin=None,
                    reason="Invalid or non-finite model probability distribution; abstained safely.",
                )

            probs = np.clip(raw_probs, 0.0, 1.0)
            order = np.argsort(probs)[::-1]
            top_idx = int(order[0])
            top_cat = self.classes[top_idx]
            if top_cat not in CANONICAL_CATEGORIES:
                return self._abstain(
                    raw,
                    norm,
                    score_type="invalid_probability",
                    confidence_score=None,
                    decision_margin=None,
                    reason=f"Predicted label {top_cat!r} is outside the approved canonical taxonomy.",
                )

            top_prob = float(probs[top_idx])
            second_prob = float(probs[order[1]]) if len(order) > 1 else 0.0
            margin = top_prob - second_prob

            candidates = [
                {"category": self.classes[int(i)], "probability": round(float(probs[int(i)]), 4)}
                for i in order[:3]
            ]

            # Guard against transaction_type semantic mismatch (e.g. EXPENSE classified as Income / Salary)
            if transaction_type is not None:
                mapping_check = resolve_backend_category(top_cat, transaction_type=transaction_type)
                if not mapping_check["type_compatible"]:
                    if top_prob < self.abstain_threshold:
                        return self._abstain(
                            raw,
                            norm,
                            score_type="calibrated_probability",
                            confidence_score=round(top_prob, 4),
                            decision_margin=round(margin, 4),
                            top_candidates=candidates,
                            reason=str(mapping_check["reason"]),
                        )
                    return PredictionResult(
                        raw_description=raw,
                        normalized_description=norm,
                        predicted_category=top_cat,
                        status="REQUIRES_CONFIRMATION",
                        requires_confirmation=True,
                        score_type="calibrated_probability",
                        confidence_score=round(top_prob, 4),
                        decision_margin=round(margin, 4),
                        top_candidates=candidates,
                        reason=str(mapping_check["reason"]),
                    )

            if top_prob >= self.high_confidence_threshold:
                return PredictionResult(
                    raw_description=raw,
                    normalized_description=norm,
                    predicted_category=top_cat,
                    status="HIGH_CONFIDENCE",
                    requires_confirmation=False,
                    score_type="calibrated_probability",
                    confidence_score=round(top_prob, 4),
                    decision_margin=round(margin, 4),
                    top_candidates=candidates,
                    reason=(
                        f"Top probability ({top_prob:.2%}) meets high-confidence threshold "
                        f"({self.high_confidence_threshold:.0%})."
                    ),
                )
            if top_prob >= self.abstain_threshold:
                return PredictionResult(
                    raw_description=raw,
                    normalized_description=norm,
                    predicted_category=top_cat,
                    status="REQUIRES_CONFIRMATION",
                    requires_confirmation=True,
                    score_type="calibrated_probability",
                    confidence_score=round(top_prob, 4),
                    decision_margin=round(margin, 4),
                    top_candidates=candidates,
                    reason=(
                        f"Moderate probability ({top_prob:.2%}); user confirmation recommended "
                        "using top-3 candidate suggestions."
                    ),
                )
            return self._abstain(
                raw,
                norm,
                score_type="calibrated_probability",
                confidence_score=round(top_prob, 4),
                decision_margin=round(margin, 4),
                top_candidates=candidates,
                reason=(
                    f"Low probability ({top_prob:.2%} < {self.abstain_threshold:.0%}); "
                    "abstained to avoid misclassifying transaction."
                ),
            )

        # Fallback for LinearSVC (raw hyperplane decision scores are NOT probabilities)
        scores = np.asarray(self.pipeline.decision_function([norm])).ravel()
        if scores.shape[0] != len(self.classes) or not np.all(np.isfinite(scores)):
            return self._abstain(
                raw,
                norm,
                score_type="decision_margin",
                confidence_score=None,
                decision_margin=None,
                reason="Invalid LinearSVC decision score output; abstained safely.",
            )
        order = np.argsort(scores)[::-1]
        top_idx = int(order[0])
        top_cat = self.classes[top_idx]
        if top_cat not in CANONICAL_CATEGORIES:
            return self._abstain(
                raw,
                norm,
                score_type="decision_margin",
                confidence_score=None,
                decision_margin=None,
                reason=f"Predicted label {top_cat!r} is outside the approved canonical taxonomy.",
            )
        top_score = float(scores[top_idx])
        second_score = float(scores[order[1]]) if len(order) > 1 else 0.0
        margin = top_score - second_score

        candidates = [
            {"category": self.classes[int(i)], "decision_score": round(float(scores[int(i)]), 4)}
            for i in order[:3]
        ]

        if top_score > 0.0 and margin >= self.svc_margin_threshold:
            return PredictionResult(
                raw_description=raw,
                normalized_description=norm,
                predicted_category=top_cat,
                status="HIGH_CONFIDENCE",
                requires_confirmation=False,
                score_type="decision_margin",
                confidence_score=None,
                decision_margin=round(margin, 4),
                top_candidates=candidates,
                reason="Positive LinearSVC decision score with clear inter-class hyperplane margin.",
            )
        if margin >= 0.15:
            return PredictionResult(
                raw_description=raw,
                normalized_description=norm,
                predicted_category=top_cat,
                status="REQUIRES_CONFIRMATION",
                requires_confirmation=True,
                score_type="decision_margin",
                confidence_score=None,
                decision_margin=round(margin, 4),
                top_candidates=candidates,
                reason="Narrow LinearSVC margin; user confirmation required (margins are not probabilities).",
            )
        return self._abstain(
            raw,
            norm,
            score_type="decision_margin",
            confidence_score=None,
            decision_margin=round(margin, 4),
            top_candidates=candidates,
            reason="Ambiguous or negative LinearSVC decision margin; abstained for manual categorization.",
        )

    def predict_with_backend_mapping(
        self,
        description: Optional[str],
        transaction_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        res = self.predict(description, transaction_type=transaction_type)
        payload = res.to_dict()
        payload["backend_mapping"] = resolve_backend_category(
            res.predicted_category,
            transaction_type=transaction_type,
        )
        return payload

    def predict_batch(
        self,
        descriptions: List[Optional[str]],
        transaction_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        return [self.predict(d, transaction_type=transaction_type).to_dict() for d in descriptions]


if __name__ == "__main__":
    categorizer = TransactionCategorizer()
    sample_inputs = [
        "Netflix monthly subscription",
        "Auto rickshaw to station",
        "1kg atta and vegetables grocery",
        "",
        "xyzzy_unknown_token_999",
    ]
    for txt in sample_inputs:
        print(json.dumps(categorizer.predict(txt).to_dict(), indent=2))

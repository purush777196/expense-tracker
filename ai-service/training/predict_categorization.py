"""
Safe Transaction Categorization Inference Module
================================================
Loads the serialized TF-IDF + Classifier sklearn Pipeline and metadata, enforces
deterministic text normalization, guards empty / OOV descriptions, and applies
explicit abstention / user-confirmation policies so uncertain predictions are
never silently assigned as high-confidence categories.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import joblib
import numpy as np

AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.preprocessing import normalize_description  # noqa: E402


DEFAULT_MODEL_PATH = AI_SERVICE_DIR / "models" / "categorization_pipeline.joblib"
DEFAULT_METADATA_PATH = AI_SERVICE_DIR / "models" / "categorization_metadata.json"

DEFAULT_HIGH_CONFIDENCE_PROB = 0.65
DEFAULT_ABSTAIN_PROB = 0.40
DEFAULT_SVC_MARGIN_THRESHOLD = 0.35


@dataclass(frozen=True)
class PredictionResult:
    raw_description: str
    normalized_description: str
    predicted_category: str
    status: str  # HIGH_CONFIDENCE | REQUIRES_CONFIRMATION | UNCERTAIN_ABSTAIN
    requires_confirmation: bool
    score_type: str  # calibrated_probability | decision_margin | none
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

        self.pipeline = joblib.load(self.model_path)
        self.metadata: Dict[str, Any] = {}
        if self.metadata_path.exists():
            self.metadata = json.loads(self.metadata_path.read_text(encoding="utf-8"))

        self.high_confidence_threshold = high_confidence_threshold
        self.abstain_threshold = abstain_threshold
        self.svc_margin_threshold = svc_margin_threshold

        self.vectorizer = self.pipeline.named_steps.get("tfidf")
        self.classifier = self.pipeline.named_steps.get("clf")
        if self.classifier is None:
            # Fallback to final estimator in pipeline
            self.classifier = self.pipeline[-1]
        self.classes: List[str] = [str(c) for c in self.classifier.classes_]

    def predict(self, description: Optional[str]) -> PredictionResult:
        raw = "" if description is None else str(description)
        norm = normalize_description(raw)

        if not norm:
            return PredictionResult(
                raw_description=raw,
                normalized_description=norm,
                predicted_category="Uncategorized",
                status="UNCERTAIN_ABSTAIN",
                requires_confirmation=True,
                score_type="none",
                confidence_score=0.0,
                decision_margin=0.0,
                top_candidates=[],
                reason="Empty or non-alphanumeric transaction description.",
            )

        # Check whether any token hits the fitted TF-IDF vocabulary
        if self.vectorizer is not None:
            vec = self.vectorizer.transform([norm])
            if vec.nnz == 0:
                return PredictionResult(
                    raw_description=raw,
                    normalized_description=norm,
                    predicted_category="Uncategorized",
                    status="UNCERTAIN_ABSTAIN",
                    requires_confirmation=True,
                    score_type="none",
                    confidence_score=0.0,
                    decision_margin=0.0,
                    top_candidates=[],
                    reason="No recognizable vocabulary tokens matched in TF-IDF index (OOV description).",
                )

        if hasattr(self.pipeline, "predict_proba"):
            probs = self.pipeline.predict_proba([norm])[0]
            order = np.argsort(probs)[::-1]
            top_idx = int(order[0])
            top_prob = float(probs[top_idx])
            second_prob = float(probs[order[1]]) if len(order) > 1 else 0.0
            margin = top_prob - second_prob

            candidates = [
                {"category": self.classes[int(i)], "probability": round(float(probs[int(i)]), 4)}
                for i in order[:3]
            ]

            if top_prob >= self.high_confidence_threshold:
                return PredictionResult(
                    raw_description=raw,
                    normalized_description=norm,
                    predicted_category=self.classes[top_idx],
                    status="HIGH_CONFIDENCE",
                    requires_confirmation=False,
                    score_type="calibrated_probability",
                    confidence_score=round(top_prob, 4),
                    decision_margin=round(margin, 4),
                    top_candidates=candidates,
                    reason=f"Top probability ({top_prob:.2%}) meets high-confidence threshold ({self.high_confidence_threshold:.0%}).",
                )
            if top_prob >= self.abstain_threshold:
                return PredictionResult(
                    raw_description=raw,
                    normalized_description=norm,
                    predicted_category=self.classes[top_idx],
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
            return PredictionResult(
                raw_description=raw,
                normalized_description=norm,
                predicted_category="Uncategorized",
                status="UNCERTAIN_ABSTAIN",
                requires_confirmation=True,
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
        order = np.argsort(scores)[::-1]
        top_idx = int(order[0])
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
                predicted_category=self.classes[top_idx],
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
                predicted_category=self.classes[top_idx],
                status="REQUIRES_CONFIRMATION",
                requires_confirmation=True,
                score_type="decision_margin",
                confidence_score=None,
                decision_margin=round(margin, 4),
                top_candidates=candidates,
                reason="Narrow LinearSVC margin; user confirmation required (margins are not probabilities).",
            )
        return PredictionResult(
            raw_description=raw,
            normalized_description=norm,
            predicted_category="Uncategorized",
            status="UNCERTAIN_ABSTAIN",
            requires_confirmation=True,
            score_type="decision_margin",
            confidence_score=None,
            decision_margin=round(margin, 4),
            top_candidates=candidates,
            reason="Ambiguous or negative LinearSVC decision margin; abstained for manual categorization.",
        )

    def predict_batch(self, descriptions: List[Optional[str]]) -> List[Dict[str, Any]]:
        return [self.predict(d).to_dict() for d in descriptions]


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

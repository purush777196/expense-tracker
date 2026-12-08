"""Business logic adapter delegating inference and mapping to Phase 5.4 modules."""

from __future__ import annotations

import sys
from typing import Any, Optional

from app.config import AI_SERVICE_DIR, Settings
from app.core.exceptions import (
    AIServiceError,
    BatchSizeExceededError,
    ModelNotReadyError,
    PredictionExecutionError,
)
from app.core.logging_config import get_logger
from app.schemas.categorization import (
    BatchCategorizationRequest,
    BatchCategorizationResponse,
    CandidatePrediction,
    CategorizationRequest,
    CategorizationResponse,
    PredictionStatus,
)
from app.services.model_loader import ModelRuntimeState


if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.preprocessing import resolve_backend_category  # noqa: E402


logger = get_logger("categorization_service")


class CategorizationService:
    """Stateless thread-safe service orchestrating single and batch transaction predictions."""

    def __init__(self, model_state: ModelRuntimeState, settings: Settings) -> None:
        self._model_state = model_state
        self._settings = settings

    def _ensure_ready(self) -> Any:
        if not self._model_state.model_ready or self._model_state.categorizer is None:
            raise ModelNotReadyError()
        return self._model_state.categorizer

    @staticmethod
    def _filter_compatible_candidates(
        raw_candidates: list[dict[str, Any]],
        transaction_type: Optional[str],
    ) -> list[CandidatePrediction]:
        filtered: list[CandidatePrediction] = []
        for cand in raw_candidates:
            category_name = cand.get("category")
            if not category_name:
                continue
            if transaction_type is not None:
                check = resolve_backend_category(str(category_name), transaction_type=transaction_type)
                if not check.get("type_compatible", False):
                    continue
            filtered.append(
                CandidatePrediction(
                    category=str(category_name),
                    probability=cand.get("probability"),
                    decision_score=cand.get("decision_score"),
                )
            )
        return filtered

    def _to_response(
        self,
        raw_description: str,
        raw_result: dict[str, Any],
        transaction_type: Optional[str],
    ) -> CategorizationResponse:
        predicted_category = str(raw_result.get("predicted_category", "Uncategorized"))
        raw_status = str(raw_result.get("status", PredictionStatus.UNCERTAIN_ABSTAIN.value))
        confidence = raw_result.get("confidence_score")
        backend_mapping = raw_result.get("backend_mapping") or resolve_backend_category(
            predicted_category,
            transaction_type=transaction_type,
        )
        raw_candidates = list(raw_result.get("top_candidates") or [])
        reason = str(raw_result.get("reason") or backend_mapping.get("reason") or "")

        is_abstained = raw_status == PredictionStatus.UNCERTAIN_ABSTAIN.value or predicted_category == "Uncategorized"
        type_compatible = bool(backend_mapping.get("type_compatible", True))

        # Section 7 guardrail: never emit an income backend/canonical category for an EXPENSE or vice versa.
        if not is_abstained and not type_compatible:
            return CategorizationResponse(
                description=raw_description,
                predicted_category="Uncategorized",
                backend_category=None,
                confidence=confidence,
                prediction_status=PredictionStatus.UNCERTAIN_ABSTAIN,
                requires_confirmation=True,
                is_abstained=True,
                type_compatible=False,
                top_candidates=self._filter_compatible_candidates(raw_candidates, transaction_type),
                reason=str(backend_mapping.get("reason") or reason),
            )

        if is_abstained:
            return CategorizationResponse(
                description=raw_description,
                predicted_category="Uncategorized",
                backend_category=None,
                confidence=confidence,
                prediction_status=PredictionStatus.UNCERTAIN_ABSTAIN,
                requires_confirmation=True,
                is_abstained=True,
                type_compatible=type_compatible,
                top_candidates=self._filter_compatible_candidates(raw_candidates, transaction_type),
                reason=reason,
            )

        backend_category = backend_mapping.get("backend_category_name")
        return CategorizationResponse(
            description=raw_description,
            predicted_category=predicted_category,
            backend_category=str(backend_category) if backend_category is not None else None,
            confidence=confidence,
            prediction_status=PredictionStatus(raw_status),
            requires_confirmation=bool(raw_result.get("requires_confirmation", False)),
            is_abstained=False,
            type_compatible=type_compatible,
            top_candidates=self._filter_compatible_candidates(raw_candidates, transaction_type),
            reason=reason,
        )

    def predict_single(self, request: CategorizationRequest) -> CategorizationResponse:
        """Predict canonical & backend categories for a single transaction description."""
        categorizer = self._ensure_ready()
        tx_type = request.transaction_type.value if request.transaction_type is not None else None

        if len(request.description) > self._settings.ai_max_description_length:
            raise AIServiceError(
                f"Transaction description exceeds maximum length of {self._settings.ai_max_description_length} characters.",
                status_code=422,
                error_code="VALIDATION_ERROR",
            )

        try:
            raw_result = categorizer.predict_with_backend_mapping(
                request.description,
                transaction_type=tx_type,
            )
        except Exception as exc:
            logger.error(
                "Single prediction failed desc_len=%d tx_type=%s err_type=%s",
                len(request.description),
                tx_type,
                type(exc).__name__,
            )
            raise PredictionExecutionError() from exc

        response = self._to_response(request.description, raw_result, tx_type)
        logger.debug(
            "Single prediction complete desc_len=%d tx_type=%s status=%s abstained=%s",
            len(request.description),
            tx_type,
            response.prediction_status.value,
            response.is_abstained,
        )
        return response

    def predict_batch(self, request: BatchCategorizationRequest) -> BatchCategorizationResponse:
        """Predict categories for a bounded ordered list of transaction requests."""
        categorizer = self._ensure_ready()
        item_count = len(request.items)
        if item_count > self._settings.ai_max_batch_size:
            raise BatchSizeExceededError(item_count, self._settings.ai_max_batch_size)

        results: list[CategorizationResponse] = []
        for idx, item in enumerate(request.items):
            tx_type = item.transaction_type.value if item.transaction_type is not None else None
            try:
                raw_result = categorizer.predict_with_backend_mapping(
                    item.description,
                    transaction_type=tx_type,
                )
                results.append(self._to_response(item.description, raw_result, tx_type))
            except Exception as exc:
                logger.error(
                    "Batch prediction item failed index=%d desc_len=%d tx_type=%s err_type=%s",
                    idx,
                    len(item.description),
                    tx_type,
                    type(exc).__name__,
                )
                results.append(
                    CategorizationResponse(
                        description=item.description,
                        predicted_category="Uncategorized",
                        backend_category=None,
                        confidence=None,
                        prediction_status=PredictionStatus.UNCERTAIN_ABSTAIN,
                        requires_confirmation=True,
                        is_abstained=True,
                        type_compatible=True,
                        top_candidates=[],
                        reason="Prediction failed for this item; safe abstention applied.",
                    )
                )

        logger.info("Batch categorization completed total=%d", len(results))
        return BatchCategorizationResponse(total=len(results), results=results)

"""Strict Pydantic v2 schemas for transaction categorization endpoints."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TransactionType(str, Enum):
    """Approved financial transaction types aligned with backend CategoryType."""

    EXPENSE = "EXPENSE"
    INCOME = "INCOME"


class PredictionStatus(str, Enum):
    """Approved Phase 5.4 model confidence and abstention states."""

    HIGH_CONFIDENCE = "HIGH_CONFIDENCE"
    REQUIRES_CONFIRMATION = "REQUIRES_CONFIRMATION"
    UNCERTAIN_ABSTAIN = "UNCERTAIN_ABSTAIN"


class CandidatePrediction(BaseModel):
    """Ranked candidate category score returned for transparency or confirmation UI."""

    model_config = ConfigDict(extra="forbid")

    category: str
    probability: Optional[float] = None
    decision_score: Optional[float] = None


class CategorizationRequest(BaseModel):
    """Input payload for single-transaction AI categorization."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Raw transaction description text (preserved without truncation).",
    )
    transaction_type: Optional[TransactionType] = Field(
        default=None,
        description="Optional transaction type (EXPENSE or INCOME) used for semantic guardrails.",
    )

    @field_validator("description")
    @classmethod
    def validate_non_whitespace_description(cls, value: str) -> str:
        # Reject empty/whitespace-only inputs while preserving exact original string.
        if not value or not value.strip():
            raise ValueError("Transaction description must not be empty or whitespace-only.")
        return value


class CategorizationResponse(BaseModel):
    """Categorization result preserving abstention, confirmation, and backend mapping contracts."""

    model_config = ConfigDict(extra="forbid")

    description: str
    predicted_category: str
    backend_category: Optional[str] = None
    confidence: Optional[float] = None
    prediction_status: PredictionStatus
    requires_confirmation: bool
    is_abstained: bool
    type_compatible: bool = True
    top_candidates: list[CandidatePrediction] = Field(default_factory=list)
    reason: str


class BatchCategorizationRequest(BaseModel):
    """Bounded batch request payload for ordered transaction categorization."""

    model_config = ConfigDict(extra="forbid")

    items: list[CategorizationRequest] = Field(
        ...,
        min_length=1,
        description="Ordered list of transaction descriptions to categorize.",
    )


class BatchCategorizationResponse(BaseModel):
    """Ordered batch categorization response preserving 1-to-1 input ordering."""

    model_config = ConfigDict(extra="forbid")

    total: int
    results: list[CategorizationResponse]


class HealthResponse(BaseModel):
    """Readiness and liveness payload exposed by GET /health without local path disclosure."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["healthy", "unavailable"]
    service: str
    model_loaded: bool
    model_ready: bool
    api_version: str
    model_name: Optional[str] = None


class ErrorResponse(BaseModel):
    """Structured sanitized JSON error schema exposed on API failures."""

    model_config = ConfigDict(extra="forbid")

    error_code: str
    message: str
    status_code: int
    details: Optional[list[dict[str, Any]]] = None

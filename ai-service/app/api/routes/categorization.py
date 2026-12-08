"""REST endpoints for single and batch transaction categorization."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, status
from fastapi.concurrency import run_in_threadpool

from app.api.dependencies import get_categorization_service, get_runtime_settings
from app.config import Settings
from app.core.exceptions import PredictionTimeoutError
from app.schemas.categorization import (
    BatchCategorizationRequest,
    BatchCategorizationResponse,
    CategorizationRequest,
    CategorizationResponse,
    ErrorResponse,
)
from app.services.categorization_service import CategorizationService


router = APIRouter(prefix="/api/v1", tags=["Categorization"])


@router.post(
    "/categorize",
    response_model=CategorizationResponse,
    status_code=status.HTTP_200_OK,
    summary="Categorize a single transaction description",
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
        status.HTTP_500_INTERNAL_SERVER_ERROR: {"model": ErrorResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
        status.HTTP_504_GATEWAY_TIMEOUT: {"model": ErrorResponse},
    },
)
async def categorize_transaction(
    payload: CategorizationRequest,
    service: CategorizationService = Depends(get_categorization_service),
    settings: Settings = Depends(get_runtime_settings),
) -> CategorizationResponse:
    """Predict canonical and backend categories for one transaction description."""
    try:
        return await asyncio.wait_for(
            run_in_threadpool(service.predict_single, payload),
            timeout=settings.ai_request_timeout_seconds,
        )
    except asyncio.TimeoutError as exc:
        raise PredictionTimeoutError() from exc


@router.post(
    "/categorize/batch",
    response_model=BatchCategorizationResponse,
    status_code=status.HTTP_200_OK,
    summary="Categorize a bounded batch of transaction descriptions",
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": ErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": ErrorResponse},
        status.HTTP_500_INTERNAL_SERVER_ERROR: {"model": ErrorResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
        status.HTTP_504_GATEWAY_TIMEOUT: {"model": ErrorResponse},
    },
)
async def categorize_transactions_batch(
    payload: BatchCategorizationRequest,
    service: CategorizationService = Depends(get_categorization_service),
    settings: Settings = Depends(get_runtime_settings),
) -> BatchCategorizationResponse:
    """Predict canonical and backend categories in order for a bounded request list."""
    try:
        return await asyncio.wait_for(
            run_in_threadpool(service.predict_batch, payload),
            timeout=settings.ai_request_timeout_seconds,
        )
    except asyncio.TimeoutError as exc:
        raise PredictionTimeoutError() from exc

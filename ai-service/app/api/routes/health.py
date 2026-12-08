"""Health and readiness check endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.api.dependencies import get_model_state, get_runtime_settings
from app.config import Settings
from app.schemas.categorization import HealthResponse
from app.services.model_loader import ModelRuntimeState


router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service health and model readiness check",
    responses={
        status.HTTP_200_OK: {"model": HealthResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": HealthResponse},
    },
)
def health_check(
    response: Response,
    model_state: ModelRuntimeState = Depends(get_model_state),
    settings: Settings = Depends(get_runtime_settings),
) -> HealthResponse:
    """Return service liveness, model loaded status, readiness, and API version."""
    is_ready = bool(model_state.model_loaded and model_state.model_ready)
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status="healthy" if is_ready else "unavailable",
        service=settings.ai_service_name,
        model_loaded=bool(model_state.model_loaded),
        model_ready=is_ready,
        api_version=settings.ai_api_version,
        model_name=model_state.model_name if is_ready else None,
    )

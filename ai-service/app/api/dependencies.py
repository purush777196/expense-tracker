"""FastAPI dependency providers for runtime state and categorization services."""

from __future__ import annotations

from fastapi import Depends, Request

from app.config import Settings, get_settings
from app.services.categorization_service import CategorizationService
from app.services.model_loader import ModelRuntimeState


def get_runtime_settings(request: Request) -> Settings:
    """Resolve app-scoped Settings if attached to app.state, else cached default Settings."""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


def get_model_state(request: Request) -> ModelRuntimeState:
    """Retrieve the lifespan-managed ModelRuntimeState from FastAPI app state."""
    state = getattr(request.app.state, "model_state", None)
    if isinstance(state, ModelRuntimeState):
        return state
    return ModelRuntimeState(model_loaded=False, model_ready=False, startup_error_code="NOT_INITIALIZED")


def get_categorization_service(
    model_state: ModelRuntimeState = Depends(get_model_state),
    settings: Settings = Depends(get_runtime_settings),
) -> CategorizationService:
    """Provide a lightweight CategorizationService bound to preloaded model state."""
    return CategorizationService(model_state=model_state, settings=settings)

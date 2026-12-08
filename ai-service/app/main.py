"""FastAPI application factory and lifespan manager for the AI categorization service."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from fastapi import FastAPI

from app.api.routes import categorization, health
from app.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging_config import configure_logging, get_logger
from app.services.model_loader import ModelRuntimeState, load_model_state


def create_app(settings_override: Optional[Settings] = None) -> FastAPI:
    """Build and configure the FastAPI AI categorization microservice."""
    runtime_settings = settings_override or get_settings()
    configure_logging(runtime_settings.ai_log_level)
    logger = get_logger("main")

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = runtime_settings
        logger.info(
            "Starting AI categorization service api_version=%s max_batch_size=%d",
            runtime_settings.ai_api_version,
            runtime_settings.ai_max_batch_size,
        )
        model_state = load_model_state(runtime_settings)
        application.state.model_state = model_state
        try:
            yield
        finally:
            logger.info("Shutting down AI categorization service cleanly.")
            application.state.model_state = ModelRuntimeState(
                categorizer=None,
                model_loaded=False,
                model_ready=False,
                startup_error_code="SHUTDOWN",
            )

    application = FastAPI(
        title="Expense Tracker AI Categorization Service",
        description=(
            "Internal FastAPI microservice providing ML-based transaction categorization "
            "with confidence thresholding, safe abstention, and canonical-to-backend mapping."
        ),
        version=runtime_settings.ai_api_version,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = runtime_settings
    application.state.model_state = ModelRuntimeState(model_loaded=False, model_ready=False)

    register_exception_handlers(application)
    application.include_router(health.router)
    application.include_router(categorization.router)

    return application


app = create_app()

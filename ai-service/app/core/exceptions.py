"""Structured domain exceptions and FastAPI error handlers without path/trace leakage."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging_config import get_logger


logger = get_logger("exceptions")


class AIServiceError(Exception):
    """Base structured error exposed cleanly as JSON without stack traces or paths."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code: str = "AI_SERVICE_ERROR",
        details: Optional[list[dict[str, Any]]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details


class ModelNotReadyError(AIServiceError):
    """Raised when categorization is requested while the model artifact is not ready."""

    def __init__(self, message: str = "Categorization model is not loaded or ready.") -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="MODEL_NOT_READY",
        )


class ModelArtifactFailureError(AIServiceError):
    """Raised when the model artifact or metadata cannot be loaded or validated."""

    def __init__(self, message: str = "Categorization model artifact failed startup validation.") -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="MODEL_ARTIFACT_FAILURE",
        )


class BatchSizeExceededError(AIServiceError):
    """Raised when batch items exceed the configured maximum batch limit."""

    def __init__(self, actual_size: int, max_batch_size: int) -> None:
        super().__init__(
            message=f"Batch size {actual_size} exceeds the configured maximum of {max_batch_size} items.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="BATCH_SIZE_EXCEEDED",
            details=[
                {
                    "field": "items",
                    "received": actual_size,
                    "max_allowed": max_batch_size,
                }
            ],
        )


class PredictionExecutionError(AIServiceError):
    """Raised when single-item inference fails unexpectedly at runtime."""

    def __init__(self, message: str = "Transaction categorization failed during model inference.") -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error_code="PREDICTION_FAILED",
        )


class PredictionTimeoutError(AIServiceError):
    """Raised when inference exceeds the configured request timeout."""

    def __init__(self, message: str = "Transaction categorization timed out.") -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            error_code="PREDICTION_TIMEOUT",
        )


def build_error_payload(
    *,
    status_code: int,
    error_code: str,
    message: str,
    details: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Construct a sanitized API error dictionary without internal details."""
    payload: dict[str, Any] = {
        "error_code": error_code,
        "message": message,
        "status_code": status_code,
    }
    if details is not None:
        payload["details"] = details
    return payload


def _sanitize_validation_errors(raw_errors: list[Any]) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for err in raw_errors:
        loc = ".".join(str(part) for part in err.get("loc", ()))
        msg = str(err.get("msg", "Invalid value."))
        # Strip any Pydantic ValueError prefix while keeping clear field feedback
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        sanitized.append(
            {
                "field": loc or "body",
                "message": msg,
                "type": str(err.get("type", "validation_error")),
            }
        )
    return sanitized


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global sanitized exception handlers to the FastAPI application."""

    @app.exception_handler(AIServiceError)
    async def handle_ai_service_error(_request: Request, exc: AIServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                status_code=exc.status_code,
                error_code=exc.error_code,
                message=exc.message,
                details=exc.details,
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        details = _sanitize_validation_errors(list(exc.errors()))
        is_json_decode = any(item["type"] == "json_invalid" for item in details)
        error_code = "INVALID_JSON" if is_json_decode else "VALIDATION_ERROR"
        message = (
            "Malformed JSON request body."
            if is_json_decode
            else (details[0]["message"] if details else "Request validation failed.")
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=build_error_payload(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                error_code=error_code,
                message=message,
                details=details,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                status_code=exc.status_code,
                error_code="HTTP_ERROR",
                message=str(exc.detail) if exc.detail else "HTTP request error.",
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled internal exception type=%s", type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_payload(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                error_code="INTERNAL_SERVER_ERROR",
                message="An unexpected internal error occurred.",
            ),
        )

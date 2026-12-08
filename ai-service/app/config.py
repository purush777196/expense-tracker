"""Environment-based configuration for the Expense Tracker AI service."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


AI_SERVICE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables with safe local defaults."""

    model_config = SettingsConfigDict(
        env_file=str(AI_SERVICE_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    ai_service_name: str = Field(default="expense-tracker-ai-service")
    ai_api_version: str = Field(default="1.0.0")
    ai_service_host: str = Field(default="127.0.0.1")
    ai_service_port: int = Field(default=8000, ge=1, le=65535)

    ai_model_path: str = Field(default="models/categorization_pipeline.joblib")
    ai_metadata_path: str = Field(default="models/categorization_metadata.json")

    ai_max_batch_size: int = Field(default=50, ge=1, le=500)
    ai_max_description_length: int = Field(default=500, ge=1, le=2000)
    ai_request_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    ai_log_level: str = Field(default="INFO")
    ai_fail_fast_on_startup: bool = Field(default=True)

    def _resolve_relative_path(self, configured_path: str) -> Path:
        candidate = Path(configured_path)
        if candidate.is_absolute():
            return candidate
        return (AI_SERVICE_DIR / candidate).resolve()

    @property
    def resolved_model_path(self) -> Path:
        return self._resolve_relative_path(self.ai_model_path)

    @property
    def resolved_metadata_path(self) -> Path:
        return self._resolve_relative_path(self.ai_metadata_path)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached service configuration."""
    return Settings()

"""Lifespan model loader wrapping Phase 5.4 artifact and metadata validation."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.config import AI_SERVICE_DIR, Settings
from app.core.exceptions import ModelArtifactFailureError
from app.core.logging_config import get_logger


if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from training.predict_categorization import (  # noqa: E402
    ModelArtifactError,
    TransactionCategorizer,
)


logger = get_logger("model_loader")


@dataclass
class ModelRuntimeState:
    """In-memory runtime holder for the loaded categorization model."""

    categorizer: Optional[TransactionCategorizer] = None
    model_loaded: bool = False
    model_ready: bool = False
    model_name: Optional[str] = None
    startup_error_code: Optional[str] = None


def load_model_state(settings: Settings) -> ModelRuntimeState:
    """
    Load and validate the serialized Phase 5.3/5.4 categorization pipeline once.

    Raises ModelArtifactFailureError on missing/corrupt/incompatible artifacts when
    settings.ai_fail_fast_on_startup is True; otherwise returns an unready state.
    """
    model_path: Path = settings.resolved_model_path
    metadata_path: Path = settings.resolved_metadata_path

    if not metadata_path.exists():
        logger.error("Model metadata file not found during startup.")
        if settings.ai_fail_fast_on_startup:
            raise ModelArtifactFailureError("Categorization metadata file is missing.")
        return ModelRuntimeState(
            model_loaded=False,
            model_ready=False,
            startup_error_code="METADATA_MISSING",
        )

    try:
        categorizer = TransactionCategorizer(
            model_path=model_path,
            metadata_path=metadata_path,
        )
    except FileNotFoundError as exc:
        logger.error("Model artifact missing during startup err_type=%s", type(exc).__name__)
        if settings.ai_fail_fast_on_startup:
            raise ModelArtifactFailureError("Categorization model artifact file is missing.") from exc
        return ModelRuntimeState(
            model_loaded=False,
            model_ready=False,
            startup_error_code="MODEL_MISSING",
        )
    except ModelArtifactError as exc:
        logger.error("Model artifact validation failed during startup err_type=%s", type(exc).__name__)
        if settings.ai_fail_fast_on_startup:
            raise ModelArtifactFailureError(
                "Categorization model artifact or metadata failed validation."
            ) from exc
        return ModelRuntimeState(
            model_loaded=False,
            model_ready=False,
            startup_error_code="MODEL_INVALID",
        )
    except Exception as exc:
        logger.error("Unexpected startup failure loading model err_type=%s", type(exc).__name__)
        if settings.ai_fail_fast_on_startup:
            raise ModelArtifactFailureError("Unexpected failure loading categorization model.") from exc
        return ModelRuntimeState(
            model_loaded=False,
            model_ready=False,
            startup_error_code="MODEL_LOAD_ERROR",
        )

    model_name = str(categorizer.metadata.get("selected_model", "LogisticRegression_Calibrated"))
    logger.info(
        "Categorization model loaded cleanly model_name=%s classes=%d vocab_size=%d",
        model_name,
        len(categorizer.classes),
        len(categorizer.vectorizer.vocabulary_),
    )
    return ModelRuntimeState(
        categorizer=categorizer,
        model_loaded=True,
        model_ready=True,
        model_name=model_name,
        startup_error_code=None,
    )

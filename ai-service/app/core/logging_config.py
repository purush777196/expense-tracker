"""Controlled logging configuration for the FastAPI AI service."""

from __future__ import annotations

import logging
import sys


LOGGER_NAME = "expense_tracker.ai_service"


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Configure structured non-duplicating stream logging for AI service diagnostics."""
    resolved_level = getattr(logging, level.strip().upper(), logging.INFO)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(resolved_level)

    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    else:
        for handler in logger.handlers:
            handler.setLevel(resolved_level)

    logger.propagate = False
    return logger


def get_logger(name: str = LOGGER_NAME) -> logging.Logger:
    """Return a child logger scoped under the AI service namespace."""
    if name == LOGGER_NAME or name.startswith(f"{LOGGER_NAME}."):
        return logging.getLogger(name)
    return logging.getLogger(f"{LOGGER_NAME}.{name}")

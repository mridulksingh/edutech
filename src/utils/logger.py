# utils/logger.py
from __future__ import annotations

import logging
from logging import Logger
from typing import Optional

from src.utils.config import config


_LOGGER_INITIALIZED = False


def _init_root_logger() -> None:
    global _LOGGER_INITIALIZED
    if _LOGGER_INITIALIZED:
        return

    level = getattr(logging, config.log_level.upper(), logging.INFO)

    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    _LOGGER_INITIALIZED = True


def get_logger(name: Optional[str] = None) -> Logger:
    """
    Get a module-specific logger, ensuring global config is applied once.
    """
    _init_root_logger()
    return logging.getLogger(name if name else __name__)


def log_agent_decision(
    agent_name: str,
    message: str,
    **context: object,
) -> None:
    """
    Helper for logging structured agent decisions, useful for debugging
    mappings and low-confidence extractions.
    """
    logger = get_logger(f"agent.{agent_name}")
    if not config.log_agent_decisions:
        return

    if context:
        message = f"{message} | context={context}"
    logger.info(message)

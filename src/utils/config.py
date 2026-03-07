# utils/config.py
from __future__ import annotations

import os
from dataclasses import dataclass

import os

# Default to an in-memory SQLite database for local tests; override with
# the `DATABASE_URL` env var to use PostgreSQL in other environments.
#DATABASE_URL = os.getenv("DATABASE_URL")#, "sqlite+pysqlite:///:memory:")
DATABASE_URL = "postgresql://trainingagentdb:P0stgr3s!2025$User@localhost:5432/trainingdb"


print(f"Using database URL: {DATABASE_URL}")
@dataclass
class AppConfig:
    # DB
    db_url: str = DATABASE_URL
    # Logging
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    log_agent_decisions: bool = bool(int(os.getenv("LOG_AGENT_DECISIONS", "1")))

    # Processing
    batch_size: int = int(os.getenv("BATCH_SIZE", "5"))  # pages per batch

    # Storage
    image_storage_path: str = os.getenv("IMAGE_STORAGE_PATH", "./storage/images")


config = AppConfig()

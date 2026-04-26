"""
Async SQLAlchemy 2.0 session for the generated-questions repository layer.

Provides get_async_db_session() as an async context manager, mirroring the
sync get_session() in src.database.session.

The database URL is derived from the same source as the sync engine
(src.utils.config.DATABASE_URL) with the driver swapped to asyncpg.

Usage (FastAPI dependency):
    async def endpoint(session: AsyncSession = Depends(get_async_db_session)):
        ...

Usage (standalone):
    async with get_async_db_session() as session:
        result = await session.execute(select(ApprovedQuestion))
"""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from typing import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.utils.config import DATABASE_URL

# ---------------------------------------------------------------------------
# Build async engine URL: swap psycopg2 driver → asyncpg
# ---------------------------------------------------------------------------

def _make_async_url(sync_url: str) -> str:
    """Convert a psycopg2 URL to asyncpg format."""
    url = re.sub(r"postgresql\+psycopg2://", "postgresql+asyncpg://", sync_url)
    url = re.sub(r"^postgresql://", "postgresql+asyncpg://", url)
    return url


_ASYNC_DATABASE_URL = _make_async_url(DATABASE_URL)

async_engine = create_async_engine(
    _ASYNC_DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

@asynccontextmanager
async def get_async_db_session() -> AsyncIterator[AsyncSession]:
    """
    Async context manager that yields a session and handles commit/rollback.

        async with get_async_db_session() as session:
            ...
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_async_db_session_dependency() -> AsyncIterator[AsyncSession]:
    """
    FastAPI-compatible async generator dependency.

        async def route(db: AsyncSession = Depends(get_async_db_session_dependency)):
    """
    async with get_async_db_session() as session:
        yield session

# database/session.py
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from utils.config import config
from .models import Base  # rename your model file to `models.py` if needed


# Create engine
engine = create_engine(
    config.db_url,
    echo=False,                 # set True for SQL debug
    pool_pre_ping=True,
    future=True,
)

# Create session factory
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    expire_on_commit=False,
    class_=Session,
)


def init_db() -> None:
    """
    Call once at app startup if you want to auto-create tables.
    In production you’ll probably rely on migrations instead.
    """
    Base.metadata.create_all(bind=engine)


@contextmanager
def get_session() -> Iterator[Session]:
    """
    Context manager that yields a SQLAlchemy session and handles commit/rollback.

    Usage:
        with get_session() as session:
            ...
    """
    session: Session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

# database/session.py
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, Session

from src.utils.config import config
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
    _apply_additive_migrations()


def _apply_additive_migrations() -> None:
    """
    Additive schema migration for existing databases.
    Only adds missing columns; does not drop or rewrite data.
    """
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    stmts: list[str] = []

    if "questions" in existing_tables:
        q_cols = {c["name"] for c in inspector.get_columns("questions")}
        if "questiontextraw" not in q_cols:
            stmts.append("ALTER TABLE questions ADD COLUMN questiontextraw TEXT")
        if "questiontextlatex" not in q_cols:
            stmts.append("ALTER TABLE questions ADD COLUMN questiontextlatex TEXT")
        if "ismcq" not in q_cols:
            stmts.append("ALTER TABLE questions ADD COLUMN ismcq BOOLEAN DEFAULT FALSE")
        if "is_placeholder" not in q_cols:
            stmts.append("ALTER TABLE questions ADD COLUMN is_placeholder BOOLEAN DEFAULT FALSE")

    if "exams" in existing_tables:
        e_cols = {c["name"] for c in inspector.get_columns("exams")}
        if "boardcode" not in e_cols:
            stmts.append("ALTER TABLE exams ADD COLUMN boardcode VARCHAR(50)")

    if not stmts:
        return

    with engine.begin() as conn:
        for stmt in stmts:
            conn.execute(text(stmt))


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

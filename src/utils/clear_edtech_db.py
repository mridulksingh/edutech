from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

# Ensure project root is importable when running as a script.
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.database.session import get_session


TABLES_IN_DELETE_ORDER = [
    "questiontags",
    "tablerows",
    "questiontables",
    "questionimages",
    "markingschemelevels",
    "markingschemes",
    "answers",
    "hitlreviews",
    "questions",
    "tags",
    "exams",
]


def clear_tables(keep_exams: bool) -> None:
    tables = [t for t in TABLES_IN_DELETE_ORDER if not (keep_exams and t == "exams")]

    with get_session() as session:
        dialect = session.bind.dialect.name if session.bind is not None else ""

        if dialect == "postgresql":
            table_list = ", ".join(f'"{t}"' for t in tables)
            try:
                session.execute(text(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE"))
                session.commit()
                return
            except SQLAlchemyError:
                # Common in restricted roles: no TRUNCATE privilege.
                session.rollback()

        # Generic fallback for non-Postgres engines
        for table_name in tables:
            session.execute(text(f"DELETE FROM {table_name}"))
        session.commit()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Clear edtech database tables (data only, schema preserved)."
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Required confirmation flag to execute deletion.",
    )
    parser.add_argument(
        "--keep-exams",
        action="store_true",
        help="Keep rows in exams table; clear dependent tables only.",
    )
    args = parser.parse_args()

    if not args.yes:
        print("Refusing to run without --yes. No changes made.")
        return

    clear_tables(keep_exams=args.keep_exams)
    if args.keep_exams:
        print("Cleared edtech tables (exams preserved).")
    else:
        print("Cleared all edtech tables (including exams).")


if __name__ == "__main__":
    main()

# main.py
import sys
from pathlib import Path

# Ensure project root is on sys.path so `src` package imports resolve
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Force an in-memory SQLite DB for this quick local run to avoid requiring
# external Postgres/psycopg2 installation.
import os
# Force SQLite for this run regardless of existing environment variables
#os.getenv("DATABASE_URL", "sqlite+pysqlite:///:memory:")
#os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"

from thin_slice import ThinSliceOrchestrator
from src.database.session import init_db

# Create tables in the in-memory DB for this quick run
init_db()

if __name__ == "__main__":
    orchestrator = ThinSliceOrchestrator()
    result = orchestrator.run()

    print("\n--- Thin Slice Result ---")
    print(f"Success: {result.success}")
    print(f"Exam ID: {result.exam_id}")
    print(f"Questions Created: {result.questions_created}")
    print(f"Errors: {result.errors}")
    print("--------------------------\n")

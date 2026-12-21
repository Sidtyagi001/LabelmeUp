"""Apply in-place DB migrations (safe to run repeatedly).

Usage (from platform-proto/):
    .\.venv\Scripts\python.exe scripts\migrate_db.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.db import Base, engine  # noqa: E402
from backend.app import models  # noqa: E402,F401
from backend.app.migrations import apply_sqlite_migrations  # noqa: E402


def main():
    Base.metadata.create_all(bind=engine)
    changes = apply_sqlite_migrations(engine)
    if changes:
        print("Applied migrations: " + ", ".join(changes))
    else:
        print("Database schema is up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

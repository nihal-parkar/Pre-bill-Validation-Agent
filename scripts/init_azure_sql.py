"""Create / upgrade the Azure SQL schema by applying backend/app/database/migrations/sqlserver/*.sql.

Safe to run repeatedly (every statement is guarded). Needs DATABASE_PROVIDER=sqlserver and the
AZURE_SQL_* variables (see .env.example). Run from the project root:

    python scripts/init_azure_sql.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.database.config import DatabaseConfigurationError, DatabaseProvider, DatabaseSettings  # noqa: E402
from app.database.connection import DatabaseConnectionError, DatabaseConnectionFactory  # noqa: E402
from app.database.sqlserver_migrations import apply_sqlserver_migrations  # noqa: E402


def main() -> int:
    try:
        settings = DatabaseSettings.from_environment()
        if settings.provider is not DatabaseProvider.SQLSERVER:
            print("Set DATABASE_PROVIDER=sqlserver first.", file=sys.stderr)
            return 1
        applied = apply_sqlserver_migrations(DatabaseConnectionFactory(settings))
    except (DatabaseConfigurationError, DatabaseConnectionError) as error:
        print(f"Schema setup failed: {error}", file=sys.stderr)
        return 1
    print("Applied migrations: " + (", ".join(map(str, applied)) if applied else "none (already up to date)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

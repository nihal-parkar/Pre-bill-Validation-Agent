"""Apply the Azure SQL migrations once. Run it as a one-off job before deploying a new version.

    python -m scripts.migrate

Needs the normal AZURE_SQL_* settings and a database login allowed to create tables. App replicas
should run with DATABASE_RUN_MIGRATIONS=false and a login that cannot change the schema.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "backend"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from app.database.config import DatabaseConfigurationError, DatabaseProvider, DatabaseSettings  # noqa: E402
from app.database.connection import DatabaseConnectionError, DatabaseConnectionFactory  # noqa: E402
from app.database.sqlserver_migrations import apply_sqlserver_migrations  # noqa: E402


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        settings = DatabaseSettings.from_environment()
        if settings.provider is not DatabaseProvider.SQLSERVER:
            print("DATABASE_PROVIDER is not sqlserver: nothing to migrate (SQLite migrates itself).")
            return 0
        applied = apply_sqlserver_migrations(DatabaseConnectionFactory(settings))
    except (DatabaseConfigurationError, DatabaseConnectionError) as error:
        print(f"Migration failed: {error}")  # these error types are already free of secrets
        return 1
    print(f"Migrations applied now: {applied or 'none (already up to date)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

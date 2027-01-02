from __future__ import annotations

import sys
from typing import Any

from app.database.config import (
    DatabaseConfigurationError,
    DatabaseProvider,
    DatabaseSettings,
)
from app.database.connection import (
    DatabaseConnectionError,
    DatabaseConnectionFactory,
)

GENERIC_CHECK_ERROR = (
    "Azure SQL connectivity check failed; verify the mssql-python driver, "
    "authentication, network, and database access."
)

EXPECTED_TABLES = (
    "customers",
    "purchase_orders",
    "invoices",
    "shipments",
    "acceptances",
    "payments",
    "collection_activities",
    "customer_replies",
    "customer_contacts",
)

def verify_connection(
    settings: DatabaseSettings,
    connection_factory: DatabaseConnectionFactory | None = None,
) -> None:
    if settings.provider is not DatabaseProvider.SQLSERVER:
        raise DatabaseConfigurationError(
            "Azure SQL connectivity check requires DATABASE_PROVIDER=sqlserver."
        )

    factory = connection_factory or DatabaseConnectionFactory(settings)
    connection: Any | None = None
    result: Any | None = None
    failure_type: str | None = None
    check_failed = False

    try:
        connection = factory.connect()

        # SqlServerConnection exposes execute(), not cursor.execute().
        result = connection.execute("SELECT 1")
        row = result.fetchone()

        if row is None or row[0] != 1:
            check_failed = True

    except (DatabaseConfigurationError, DatabaseConnectionError):
        raise
    except Exception as error:
        error_type = getattr(error, "driver_error_type", None) or type(error).__name__
        failure_type = error_type if error_type.isidentifier() else "DriverError"
        check_failed = True

    finally:
        if result is not None:
            result.close()
        if connection is not None:
            connection.close()

    if check_failed:
        raise DatabaseConnectionError(
            GENERIC_CHECK_ERROR,
            driver_error_type=failure_type,
        )

def inspect_target(settings: DatabaseSettings, connection_factory: DatabaseConnectionFactory | None = None) -> dict:
    """Ask the server which database we are really connected to and which BillGuard tables exist.

    Returns server-reported facts only (no credentials). Raises DatabaseConnectionError on a
    mismatch between the configured and the actual database name.
    """
    factory = connection_factory or DatabaseConnectionFactory(settings)
    connection = factory.connect()
    try:
        row = connection.execute("SELECT DB_NAME(), CAST(@@SERVERNAME AS NVARCHAR(256))").fetchone()
        actual_db, server_name = row[0], row[1]
        present = {r[0] for r in connection.execute(
            "SELECT name FROM sys.tables WHERE schema_id = SCHEMA_ID(N'dbo')").fetchall()}
    finally:
        connection.close()
    if actual_db != settings.sqlserver_database:
        raise DatabaseConnectionError(
            f"Connected, but the server reports database '{actual_db}', not the configured "
            f"'{settings.sqlserver_database}'."
        )
    return {"configured_host": settings.sqlserver_host, "database": actual_db, "server_name": server_name,
            "missing_tables": [t for t in EXPECTED_TABLES if t not in present]}


def main() -> int:
    try:
        settings = DatabaseSettings.from_environment()
        verify_connection(settings)
    except (DatabaseConfigurationError, DatabaseConnectionError) as error:
        driver_type = getattr(error, "driver_error_type", None)
        detail = f" (driver error type: {driver_type})" if driver_type else ""
        print(
            f"Azure SQL connection verification failed: {error}{detail}",
            file=sys.stderr,
        )
        return 1

    print("Azure SQL connection verification succeeded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

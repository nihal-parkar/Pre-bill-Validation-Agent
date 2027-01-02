from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from app.database.config import (
    DatabaseConfigurationError,
    DatabaseProvider,
    DatabaseSettings,
    SqlServerAuthentication,
)
from app.database.dialect import DatabaseOperationError, SqlServerConnection


class DatabaseConnectionError(DatabaseOperationError):
    """Raised when a database connection cannot be established safely."""

    def __init__(
        self,
        message: str,
        *,
        driver_error_type: str | None = None,
    ):
        super().__init__(message, driver_error_type=driver_error_type)


class DatabaseConnectionFactory:
    """Create DB-API connections for the configured provider."""

    def __init__(self, settings: DatabaseSettings):
        self.settings = settings

    def connect(self, *, sqlite_path: Path | None = None) -> Any:
        if self.settings.provider is DatabaseProvider.SQLITE:
            path = sqlite_path or self.settings.sqlite_path
            connection = sqlite3.connect(path, timeout=30)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            return connection

        return SqlServerConnection(self._connect_sqlserver())

    def _connect_sqlserver(self) -> Any:
        host = self.settings.sqlserver_host
        database = self.settings.sqlserver_database

        if not host or not database:
            raise DatabaseConfigurationError(
                "SQL Server connection requires AZURE_SQL_SERVER and "
                "AZURE_SQL_DATABASE."
            )

        authentication = self.settings.sqlserver_authentication

        if authentication is None:
            raise DatabaseConfigurationError(
                "SQL Server connection requires AZURE_SQL_AUTHENTICATION."
            )

        connection_string = (
            f"Server={self._odbc_value('tcp:' + host + ',' + str(self.settings.sqlserver_port))};"
            f"Database={self._odbc_value(database)};"
            "Encrypt=yes;"
            "TrustServerCertificate=no;"
        )

        if authentication is SqlServerAuthentication.MANAGED_IDENTITY:
            connection_string += "Authentication=ActiveDirectoryMSI;"

        elif authentication is SqlServerAuthentication.ACTIVE_DIRECTORY_INTERACTIVE:
            connection_string += "Authentication=ActiveDirectoryInteractive;"

        elif authentication is SqlServerAuthentication.ACTIVE_DIRECTORY_DEFAULT:
            connection_string += "Authentication=ActiveDirectoryDefault;"

        elif authentication is SqlServerAuthentication.ACTIVE_DIRECTORY_SERVICE_PRINCIPAL:
            if not (
                self.settings.service_principal_client_id
                and self.settings.service_principal_secret
            ):
                raise DatabaseConfigurationError(
                    "active_directory_service_principal needs "
                    "AZURE_SQL_CLIENT_ID and AZURE_SQL_CLIENT_SECRET."
                )

            connection_string += (
                "Authentication=ActiveDirectoryServicePrincipal;"
                f"UID={self._odbc_value(self.settings.service_principal_client_id)};"
                f"PWD={self._odbc_value(self.settings.service_principal_secret)};"
            )

        else:
            raise DatabaseConfigurationError(
                "Unsupported SQL Server authentication configuration."
            )

        if (
            authentication is SqlServerAuthentication.MANAGED_IDENTITY
            and self.settings.managed_identity_client_id
        ):
            connection_string += (
                "UID="
                + self._odbc_value(self.settings.managed_identity_client_id)
                + ";"
            )

        try:
            import mssql_python as driver
        except ImportError:
            import_error: BaseException | None = ImportError()
            load_error: BaseException | None = None
        except Exception:  # noqa: BLE001 - the driver can fail to load in many ways; only 'loaded or not' matters, and details could hold secrets
            import_error = None
            load_error = Exception()
        else:
            import_error = None
            load_error = None

        if import_error is not None:
            raise DatabaseConnectionError(
                "SQL Server connections require the mssql-python package."
            )
        if load_error is not None:
            raise DatabaseConnectionError(
                "The mssql-python driver could not be loaded."
            )

        # Driver-level connection pooling is an optimisation only.
        if hasattr(driver, "pooling"):
            try:
                driver.pooling(
                    max_size=self.settings.sqlserver_pool_max_size,
                    idle_timeout=600,
                )
            except Exception:  # noqa: BLE001 - connection pooling is only a speed-up; connecting still works without it
                pass

        connection_error_type: str | None = None
        try:
            connection = driver.connect(
                connection_string,
                timeout=self.settings.sqlserver_login_timeout,
                autocommit=False,
            )
        except Exception as error:  # noqa: BLE001 - driver errors vary and may contain secrets; only the error type name is kept
            error_type = type(error).__name__
            connection_error_type = (
                error_type
                if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", error_type)
                else "DriverError"
            )
            connection = None

        if connection is None:
            raise DatabaseConnectionError(
                "SQL Server connection failed; verify the driver package, network, and "
                "authentication configuration.",
                driver_error_type=connection_error_type,
            )

        return connection

    @staticmethod
    def _odbc_value(value: str) -> str:
        """Brace-quote ODBC values so delimiters cannot alter the connection string."""
        return "{" + value.replace("}", "}}") + "}"


def is_sqlserver() -> bool:
    """True when DATABASE_PROVIDER=sqlserver (Azure SQL)."""
    return (
        DatabaseSettings.from_environment().provider
        is DatabaseProvider.SQLSERVER
    )


def open_store_connection(sqlite_path: Path | str) -> Any:
    """Connection for the collections stores (drafts, customer state).

    SQLite: the given file, same settings the stores always used.
    Azure SQL: the configured server (the path argument is ignored);
    tables come from the T-SQL migrations.
    """
    settings = DatabaseSettings.from_environment()
    factory = DatabaseConnectionFactory(settings)

    if settings.provider is DatabaseProvider.SQLITE:
        connection = sqlite3.connect(sqlite_path, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    return factory.connect()
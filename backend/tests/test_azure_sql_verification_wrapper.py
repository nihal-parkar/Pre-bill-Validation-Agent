"""Regression tests: the Azure SQL check must use the real SqlServerConnection interface.

SqlServerConnection.cursor() returns a SqlServerCursor with no execute(); queries go through
connection.execute(). Earlier tests used bare Mock() objects, which accept any call and so
could not notice. These use the real wrapper over a fake raw driver connection and the real
DatabaseConnectionFactory with a fake mssql_python module. No network, no Azure.
"""

from __future__ import annotations

import io
import sys
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from app.database.config import (
    DatabaseProvider,
    DatabaseSettings,
    SqlServerAuthentication,
)
from app.database.connection import DatabaseConnectionError, DatabaseConnectionFactory
from app.database.dialect import SqlServerConnection, SqlServerCursor
from scripts.check_azure_sql_connection import main, verify_connection


class FakeRawCursor:
    """What mssql_python's DB-API cursor looks like: execute/fetchone/description/close."""

    def __init__(self, connection):
        self._connection, self._rows, self.description, self.rowcount = connection, [], None, -1

    def execute(self, sql, params=()):
        self._connection.executed.append((sql, tuple(params)))
        if self._connection.fail_with is not None:
            raise self._connection.fail_with
        answer = self._connection.answers(sql)
        self.description = [(name,) for name in answer[0]]
        self._rows = list(answer[1])
        return self

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def close(self):
        self._connection.cursors_closed += 1


class FakeRawConnection:
    def __init__(self, answers=None, fail_with=None):
        self.executed, self.cursors_closed, self.closed = [], 0, False
        self.committed = self.rolled_back = False
        self.fail_with = fail_with
        self.answers = answers or (lambda sql: (["x"], [(1,)]))

    def cursor(self):
        return FakeRawCursor(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


class RealWrapperTests(unittest.TestCase):
    """verify_connection against the real SqlServerConnection wrapper over a fake raw driver.

    The earlier Mock()-based tests accepted any method call, so they could not notice that the
    wrapper's cursor has no execute(). These tests use the real wrapper.
    """

    def settings(self, authentication=SqlServerAuthentication.ACTIVE_DIRECTORY_INTERACTIVE):
        return DatabaseSettings(
            provider=DatabaseProvider.SQLSERVER,
            sqlite_path=Path("unused.db"),
            sqlserver_authentication=authentication,
            sqlserver_host="example.database.windows.net",
            sqlserver_database="BillGuard",
        )

    def factory_for(self, raw):
        factory = Mock(spec=DatabaseConnectionFactory)
        factory.connect.return_value = SqlServerConnection(raw)
        return factory

    def test_wrapper_cursor_has_no_execute_so_it_must_not_be_used(self):
        self.assertFalse(hasattr(SqlServerCursor, "execute"))
        self.assertFalse(hasattr(SqlServerConnection(FakeRawConnection()).cursor(), "execute"))

    def test_success_runs_select_one_read_only_and_cleans_up(self):
        raw = FakeRawConnection()
        verify_connection(self.settings(), self.factory_for(raw))
        self.assertEqual(raw.executed, [("SELECT 1", ())])
        self.assertEqual(raw.cursors_closed, 1)
        self.assertTrue(raw.closed)
        self.assertFalse(raw.committed or raw.rolled_back)

    def test_unexpected_result_fails_and_still_cleans_up(self):
        for rows in ([], [(2,)]):
            raw = FakeRawConnection(answers=lambda sql, rows=rows: (["x"], rows))
            with self.assertRaises(DatabaseConnectionError):
                verify_connection(self.settings(), self.factory_for(raw))
            self.assertTrue(raw.closed)
            self.assertEqual(raw.cursors_closed, 1)

    def test_driver_failure_is_sanitized_reports_type_only_and_closes(self):
        class OperationalError(Exception):
            pass

        raw = FakeRawConnection(fail_with=OperationalError("Login failed; access_token=abc PWD=secret"))
        with self.assertRaises(DatabaseConnectionError) as raised:
            verify_connection(self.settings(), self.factory_for(raw))
        self.assertEqual(raised.exception.driver_error_type, "OperationalError")
        self.assertNotIn("secret", str(raised.exception))
        self.assertNotIn("abc", str(raised.exception))
        self.assertTrue(raw.closed)

    def test_code_defects_are_visible_by_type_not_hidden(self):
        connection = Mock()
        connection.execute.side_effect = AttributeError("no execute")
        factory = Mock(spec=DatabaseConnectionFactory)
        factory.connect.return_value = connection
        with self.assertRaises(DatabaseConnectionError) as raised:
            verify_connection(self.settings(), factory)
        self.assertEqual(raised.exception.driver_error_type, "AttributeError")
        connection.close.assert_called_once_with()

    def test_connection_failure_from_the_factory_propagates_with_its_type(self):
        factory = Mock(spec=DatabaseConnectionFactory)
        factory.connect.side_effect = DatabaseConnectionError("x", driver_error_type="OperationalError")
        with self.assertRaises(DatabaseConnectionError) as raised:
            verify_connection(self.settings(), factory)
        self.assertEqual(raised.exception.driver_error_type, "OperationalError")


class RealFactoryPathTests(unittest.TestCase):
    """The check uses the application's own DatabaseConnectionFactory, for both auth modes."""

    def run_check(self, authentication, client_id=None):
        captured = {}
        raw = FakeRawConnection()

        def connect(connection_string, **kwargs):
            captured["connection_string"], captured["kwargs"] = connection_string, kwargs
            return raw

        driver = types.ModuleType("mssql_python")
        driver.connect = connect
        settings = DatabaseSettings(
            provider=DatabaseProvider.SQLSERVER,
            sqlite_path=Path("unused.db"),
            sqlserver_authentication=authentication,
            sqlserver_host="example.database.windows.net",
            sqlserver_database="BillGuard",
            managed_identity_client_id=client_id,
        )
        with patch.dict(sys.modules, {"mssql_python": driver}):
            verify_connection(settings)  # no factory passed: the default application factory
        return captured, raw

    def test_interactive_authentication_end_to_end_with_tls(self):
        captured, raw = self.run_check(SqlServerAuthentication.ACTIVE_DIRECTORY_INTERACTIVE)
        text = captured["connection_string"]
        self.assertIn("Authentication=ActiveDirectoryInteractive;", text)
        self.assertIn("Encrypt=yes;", text)
        self.assertIn("TrustServerCertificate=no;", text)
        self.assertNotIn("UID=", text)
        self.assertNotIn("PWD=", text)
        self.assertFalse(captured["kwargs"]["autocommit"])
        self.assertEqual(raw.executed, [("SELECT 1", ())])
        self.assertTrue(raw.closed)

    def test_managed_identity_authentication_end_to_end_with_tls(self):
        captured, raw = self.run_check(SqlServerAuthentication.MANAGED_IDENTITY, client_id="client-1")
        text = captured["connection_string"]
        self.assertIn("Authentication=ActiveDirectoryMSI;", text)
        self.assertIn("UID={client-1};", text)
        self.assertIn("Encrypt=yes;", text)
        self.assertIn("TrustServerCertificate=no;", text)
        self.assertNotIn("PWD=", text)
        self.assertEqual(raw.executed, [("SELECT 1", ())])

    def test_system_assigned_managed_identity_sends_no_uid(self):
        captured, _ = self.run_check(SqlServerAuthentication.MANAGED_IDENTITY)
        self.assertNotIn("UID=", captured["connection_string"])

    def test_cli_main_completes_against_a_fake_driver_without_touching_azure(self):
        raw = FakeRawConnection(answers=lambda sql: {
            "SELECT 1": (["x"], [(1,)]),
        }.get(sql, (["DB_NAME", "name"], [("BillGuard", "srv")]) if "DB_NAME" in sql
               else (["name"], [("customers",), ("invoices",)])))
        driver = types.ModuleType("mssql_python")
        driver.connect = lambda connection_string, **kwargs: raw
        environment = {
            "DATABASE_PROVIDER": "sqlserver",
            "AZURE_SQL_AUTHENTICATION": "active_directory_interactive",
            "AZURE_SQL_SERVER": "example.database.windows.net",
            "AZURE_SQL_DATABASE": "BillGuard",
        }
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(sys.modules, {"mssql_python": driver}), \
                patch.dict("os.environ", environment), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = main()
        self.assertEqual(exit_code, 0, stderr.getvalue())
        self.assertIn("Azure SQL connection verification succeeded.", stdout.getvalue())
        self.assertEqual(stderr.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

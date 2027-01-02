"""T-SQL translation, migration structure and Azure-SQL code paths, using a fake driver.

NOTHING here talks to a real SQL Server. These tests prove the SQL text and call flow,
not that Azure SQL accepts them: see docs/azure_sql_migration.md for what remains unverified.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest

from app.database.dialect import (
    DatabaseIntegrityError,
    DatabaseOperationError,
    SqlRow,
    SqlServerConnection,
    to_sqlserver,
)
from app.database.sqlserver_migrations import MIGRATIONS_DIR, apply_sqlserver_migrations, split_batches

# ---------------------------------------------------------------- translation
def test_limit_offset_becomes_offset_fetch_with_swapped_params():
    t = to_sqlserver("SELECT * FROM customers ORDER BY customer_id LIMIT ? OFFSET ?", (10, 20))
    assert t.sql.endswith("OFFSET ? ROWS FETCH NEXT ? ROWS ONLY") and t.params == (20, 10)


def test_limit_one_without_order_uses_top():
    assert to_sqlserver("SELECT 1 FROM payments LIMIT 1").sql == "SELECT TOP 1 1 FROM payments"


def test_limit_one_with_order_uses_fetch():
    assert to_sqlserver("SELECT a FROM t ORDER BY b DESC LIMIT 1").sql.endswith("OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY")


def test_insert_or_ignore_flag():
    t = to_sqlserver("INSERT OR IGNORE INTO customer_contacts VALUES(?,?,?)", ("a", "b", "c"))
    assert t.sql.startswith("INSERT INTO customer_contacts") and t.ignore_duplicates


def test_upsert_becomes_merge_with_condition():
    sql = """INSERT INTO invoice_reviews(invoice_id,status,prebill_json,updated_at)
        VALUES(?,?,?,?) ON CONFLICT(invoice_id) DO UPDATE SET
        status=excluded.status,prebill_json=excluded.prebill_json,
        updated_at=excluded.updated_at
        WHERE invoice_reviews.status <> 'released'"""
    t = to_sqlserver(sql, ("I1", "passed", "{}", "2026-01-01T00:00:00+00:00"))
    assert t.sql.startswith("MERGE invoice_reviews WITH (HOLDLOCK) AS target USING (VALUES (?,?,?,?)) AS source(")
    assert "WHEN MATCHED AND target.status <> 'released' THEN UPDATE SET status=source.status" in t.sql
    assert "WHEN NOT MATCHED THEN INSERT (invoice_id, status, prebill_json, updated_at)" in t.sql and t.sql.endswith(";")
    assert isinstance(t.params[3], datetime) and t.params[3].tzinfo is None  # ISO string -> naive UTC datetime


def test_begin_immediate_maps_to_serializable():
    assert to_sqlserver("BEGIN IMMEDIATE").sql == "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"


def test_non_iso_strings_are_left_alone():
    t = to_sqlserver("INSERT INTO t VALUES(?,?)", ("2026-01-05", "note 2026-01-05T10:00:00Z extra"))
    assert t.params == ("2026-01-05", "note 2026-01-05T10:00:00Z extra")


def test_row_supports_name_index_and_dict_and_normalises_types():
    row = SqlRow(["a", "b", "c", "d", "e"], [Decimal("10.5"), date(2026, 1, 2), datetime(2026, 1, 2, 3, 4, 5), True, Decimal("1.2345")])
    assert row["a"] == "10.50" and row[1] == "2026-01-02" and row["c"] == "2026-01-02T03:04:05+00:00"
    assert row["d"] == 1 and row["e"] == "1.2345" and dict(row)["a"] == "10.50"


class FakeCursor:
    def __init__(self, error=None, rows=None, desc=None):
        self.error, self._rows, self.description, self.rowcount = error, rows or [], desc, 1
        self.executed = []

    def execute(self, sql, params=()):
        self.executed.append((sql, params))
        if self.error:
            raise self.error

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def close(self):
        pass


def conn_with(cursor):
    raw = Mock()
    raw.cursor.return_value = cursor
    return SqlServerConnection(raw), raw


def test_duplicate_key_is_ignored_only_for_insert_or_ignore():
    dup = RuntimeError("Violation of PRIMARY KEY constraint (2627)")
    c, _ = conn_with(FakeCursor(error=dup))
    assert c.execute("INSERT OR IGNORE INTO t VALUES(?)", (1,)).fetchone() is None
    with pytest.raises(DatabaseIntegrityError):
        c.execute("INSERT INTO t VALUES(?)", (1,))


def test_foreign_key_violation_is_never_ignored():
    c, _ = conn_with(FakeCursor(error=RuntimeError("conflicted with the FOREIGN KEY constraint (547)")))
    with pytest.raises(DatabaseIntegrityError):
        c.execute("INSERT OR IGNORE INTO t VALUES(?)", (1,))


def test_other_sqlserver_errors_are_sanitized_and_classified():
    c, _ = conn_with(FakeCursor(error=RuntimeError("deadlock")))
    with pytest.raises(DatabaseOperationError, match="SQL Server operation failed") as raised:
        c.execute("SELECT 1")
    assert raised.value.driver_error_type == "RuntimeError"
    assert "deadlock" not in str(raised.value)


# ---------------------------------------------------------------- migrations
def _files():
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def test_migration_versions_match_sqlite_plus_stores():
    assert [int(f.name.split("_")[0]) for f in _files()] == [1, 2, 3, 4, 5, 6]  # 4 = collections stores, 5 = feedback/learning, 6 = continuous learning


def test_every_statement_is_idempotent_guarded():
    for f in _files():
        for batch in split_batches(f.read_text()):
            head = re.sub(r"\s+", " ", re.sub(r"--.*", "", batch)).strip()
            assert head.startswith("IF "), f"{f.name}: unguarded batch: {head[:80]}"
            if "CREATE TABLE" in head:
                assert "OBJECT_ID(" in head
            if "CREATE INDEX" in head or "CREATE UNIQUE INDEX" in head:
                assert "sys.indexes" in head
            if "ADD " in head and "ALTER TABLE" in head:
                assert "COL_LENGTH(" in head


def test_tables_are_created_parents_before_children():
    created: list[str] = []
    for f in _files():
        for batch in split_batches(f.read_text()):
            m = re.search(r"CREATE TABLE dbo\.(\w+)", batch)
            if m:
                refs = re.findall(r"REFERENCES dbo\.(\w+)", batch)
                for parent in refs:
                    assert parent in created, f"{m[1]} references {parent} before it exists"
                created.append(m[1])
    assert created[0] == "schema_migrations" and len(created) == len(set(created)) == 28  # +validation_feedback, +learning_proposals, +7 continuous-learning tables


def test_type_choices():
    text = "\n".join(f.read_text() for f in _files())
    assert "IDENTITY" not in text  # all keys are business string ids in this schema (documented)
    for needle in ("DECIMAL(18,2)", "DATETIME2", "NVARCHAR", " BIT ", " INT ", "DATE NOT NULL"):
        assert needle in text
    assert "AUTOINCREMENT" not in text and "strftime" not in text and "TEXT" not in re.sub(r"--.*", "", text)


def test_syntax_parses_as_tsql_when_sqlglot_available():
    sqlglot = pytest.importorskip("sqlglot")  # dev-only syntax check, not execution
    for f in _files():
        for batch in split_batches(f.read_text()):
            sqlglot.parse(batch, read="tsql")


def test_migration_runner_applies_each_file_once_in_order():
    executed: list[str] = []

    class Conn:
        def __init__(self, applied):
            self.applied = applied

        def execute(self, sql, params=()):
            executed.append(sql)
            m = Mock()
            m.fetchone.return_value = (1,) if "OBJECT_ID(N'dbo.schema_migrations'" in sql and "CASE" in sql else (
                (1,) if "FROM schema_migrations" in sql and params and params[0] in self.applied else None)
            return m

        def commit(self): executed.append("COMMIT")
        def rollback(self): pass
        def close(self): pass

    factory = Mock()
    factory.connect.side_effect = lambda: Conn(applied={1, 2})
    applied = apply_sqlserver_migrations(factory)
    assert applied == [3, 4, 5, 6] and executed.count("COMMIT") == 4

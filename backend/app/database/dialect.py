"""SQL Server (T-SQL) support layer: the repository keeps its SQLite-style SQL and
this module adapts it for Azure SQL at execution time.

Only the finite set of constructs the project actually uses is translated; anything
else is passed through unchanged (and would surface as a normal SQL error):

* ``LIMIT ? OFFSET ?`` -> ``OFFSET ? ROWS FETCH NEXT ? ROWS ONLY``; ``LIMIT 1`` -> ``TOP 1``
* ``INSERT OR IGNORE`` -> plain INSERT where a duplicate-key error is swallowed
* ``INSERT ... ON CONFLICT(key) DO UPDATE SET ... [WHERE ...]`` -> ``MERGE``
* ``BEGIN IMMEDIATE`` -> ``SET TRANSACTION ISOLATION LEVEL SERIALIZABLE`` (SQL Server starts
  the transaction implicitly because autocommit is off)
* ISO-8601 timestamp strings -> naive-UTC ``datetime`` parameters (DATETIME2 columns);
  Decimal / date / datetime / bool results -> the same text/int values SQLite returned,
  so API responses are identical on both providers.

NOT verified against a live Azure SQL server in this repository's tests: they use
a fake driver. See docs/azure_sql_migration.md.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Iterable


class DatabaseIntegrityError(Exception):
    """A constraint (unique / foreign key / check) was violated, on any provider."""


class DatabaseOperationError(RuntimeError):
    """A database operation failed without exposing driver details to API callers."""

    def __init__(self, message: str, *, driver_error_type: str | None = None):
        super().__init__(message)
        self.driver_error_type = (
            driver_error_type
            if driver_error_type
            and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", driver_error_type)
            else None
        )


# Catch this tuple wherever the code used to catch sqlite3.Error / sqlite3.IntegrityError.
DB_ERRORS: tuple[type[BaseException], ...] = (
    sqlite3.Error,
    DatabaseIntegrityError,
    DatabaseOperationError,
)
INTEGRITY_ERRORS: tuple[type[BaseException], ...] = (sqlite3.IntegrityError, DatabaseIntegrityError)

_ISO_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
_UPSERT = re.compile(
    r"^\s*INSERT\s+INTO\s+(?P<table>\w+)\s*\((?P<cols>[^)]*)\)\s*VALUES\s*\((?P<vals>[^)]*)\)\s*"
    r"ON\s+CONFLICT\s*\((?P<key>[\w,\s]+)\)\s*DO\s+UPDATE\s+SET\s+(?P<sets>.*?)"
    r"(?:\s+WHERE\s+(?P<where>.*?))?\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_LIMIT_OFFSET = re.compile(r"\bLIMIT\s+\?\s+OFFSET\s+\?\s*$", re.IGNORECASE)
_LIMIT_ONE = re.compile(r"\bLIMIT\s+1\s*$", re.IGNORECASE)
DUPLICATE_MARKERS = ("2627", "2601", "duplicate key", "unique key constraint", "primary key constraint")


class Translated:
    __slots__ = ("sql", "params", "ignore_duplicates")

    def __init__(self, sql: str, params: tuple, ignore_duplicates: bool = False):
        self.sql, self.params, self.ignore_duplicates = sql, params, ignore_duplicates


def to_sqlserver(sql: str, params: Iterable[Any] = ()) -> Translated:
    params = tuple(params)
    text = sql.strip().rstrip(";")
    if re.match(r"^BEGIN\s+IMMEDIATE$", text, re.IGNORECASE):
        return Translated("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE", ())
    ignore = False
    if re.match(r"^INSERT\s+OR\s+IGNORE\s+INTO", text, re.IGNORECASE):
        text = re.sub(r"^INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", text, flags=re.IGNORECASE)
        ignore = True
    match = _UPSERT.match(text)
    if match:
        text = _merge(match)
    elif _LIMIT_OFFSET.search(text):
        text = _LIMIT_OFFSET.sub("OFFSET ? ROWS FETCH NEXT ? ROWS ONLY", text)
        params = params[:-2] + (params[-1], params[-2])  # T-SQL wants OFFSET first, then FETCH
    elif _LIMIT_ONE.search(text):
        if re.search(r"\bORDER\s+BY\b", text, re.IGNORECASE):
            text = _LIMIT_ONE.sub("OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY", text)
        else:
            text = _LIMIT_ONE.sub("", text).rstrip()
            text = re.sub(r"^SELECT\s+", "SELECT TOP 1 ", text, count=1, flags=re.IGNORECASE)
    return Translated(text, tuple(_param(p) for p in params), ignore)


def _merge(m: re.Match) -> str:
    table, key = m["table"], [k.strip() for k in m["key"].split(",")]
    cols = [c.strip() for c in m["cols"].split(",")]
    sets = re.sub(r"\bexcluded\.", "source.", m["sets"], flags=re.IGNORECASE)
    cond = " AND ".join(f"target.{k} = source.{k}" for k in key)
    when = "WHEN MATCHED"
    if m["where"]:
        where = re.sub(rf"\b{re.escape(table)}\.", "target.", m["where"])
        where = re.sub(r"\bexcluded\.", "source.", where, flags=re.IGNORECASE)
        when += f" AND {where}"
    return (f"MERGE {table} WITH (HOLDLOCK) AS target USING (VALUES ({m['vals']})) AS source({', '.join(cols)}) "
            f"ON {cond} {when} THEN UPDATE SET {sets} "
            f"WHEN NOT MATCHED THEN INSERT ({', '.join(cols)}) VALUES ({', '.join('source.' + c for c in cols)});")


def _param(value: Any) -> Any:
    if isinstance(value, str) and _ISO_TS.match(value):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(UTC).replace(tzinfo=None)
        return parsed
    return value


def _value(value: Any) -> Any:
    if isinstance(value, Decimal):
        text = format(value, "f")  # money keeps at least 2 decimals, extra precision is not dropped
        if "." in text:
            whole, frac = text.split(".")
            text = f"{whole}.{frac.rstrip('0').ljust(2, '0')}"
        return text
    if isinstance(value, datetime):
        return (value.replace(tzinfo=UTC) if value.tzinfo is None else value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return int(value)
    return value


class SqlRow:
    """Row that supports row[0], row['name'], keys() and dict(row), like sqlite3.Row."""

    __slots__ = ("_names", "_values")

    def __init__(self, names: list[str], values: Iterable[Any]):
        self._names = names
        self._values = tuple(_value(v) for v in values)

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return self._values[self._names.index(key)]
            except ValueError:
                raise IndexError(f"No item with that key: {key}") from None
        return self._values[key]

    def keys(self) -> list[str]:
        return list(self._names)

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


class SqlServerCursor:
    def __init__(self, cursor: Any):
        self._cursor = cursor

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount

    def _names(self) -> list[str]:
        return [d[0] for d in (self._cursor.description or [])]

    def fetchone(self):
        row = self._cursor.fetchone()
        return None if row is None else SqlRow(self._names(), row)

    def fetchall(self):
        names = self._names()
        return [SqlRow(names, row) for row in self._cursor.fetchall()]

    def close(self) -> None:
        self._cursor.close()


class _EmptyCursor:
    rowcount = 0

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self) -> None:
        return None


class SqlServerConnection:
    """Wraps a DB-API connection from ``mssql_python`` with the sqlite3-like surface the repository uses."""

    def __init__(self, raw: Any):
        self._raw = raw

    def execute(self, sql: str, params: Iterable[Any] = ()):
        translated = to_sqlserver(sql, params)
        cursor = self._raw.cursor()
        try:
            cursor.execute(translated.sql, translated.params)
        except Exception as error:  # noqa: BLE001 - mapped below, driver details are not exposed
            lowered = f"{type(error).__name__} {error}".lower()
            duplicate = any(marker in lowered for marker in DUPLICATE_MARKERS)
            if translated.ignore_duplicates and duplicate:
                return _EmptyCursor()
            if duplicate or "integrityerror" in lowered or "foreign key" in lowered or " 547" in lowered:
                raise DatabaseIntegrityError("A database constraint was violated.") from None
            raise DatabaseOperationError(
                "SQL Server operation failed.",
                driver_error_type=type(error).__name__,
            ) from None
        return SqlServerCursor(cursor)

    def cursor(self):
        return SqlServerCursor(self._raw.cursor())

    def commit(self) -> None:
        try:
            self._raw.commit()
        except Exception as error:  # noqa: BLE001 - driver details are not exposed
            raise DatabaseOperationError(
                "SQL Server commit failed.",
                driver_error_type=type(error).__name__,
            ) from None

    def rollback(self) -> None:
        try:
            self._raw.rollback()
        except Exception as error:  # noqa: BLE001 - driver details are not exposed
            raise DatabaseOperationError(
                "SQL Server rollback failed.",
                driver_error_type=type(error).__name__,
            ) from None

    def close(self) -> None:
        try:
            self._raw.close()
        except Exception as error:  # noqa: BLE001 - driver details are not exposed
            raise DatabaseOperationError(
                "SQL Server close failed.",
                driver_error_type=type(error).__name__,
            ) from None

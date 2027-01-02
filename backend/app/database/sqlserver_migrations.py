"""Apply the T-SQL migrations in migrations/sqlserver/ to Azure SQL, once each.

Files are split into batches on lines that contain only ``-- GO`` (the driver has no GO
command). Every statement is guarded (OBJECT_ID / sys.indexes / COL_LENGTH) so running a
file twice is harmless; ``schema_migrations`` additionally records applied versions.
Each migration file runs in its own transaction.
"""

from __future__ import annotations

import re
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations" / "sqlserver"
_BATCH_SPLIT = re.compile(r"^\s*--\s*GO\s*$", re.MULTILINE | re.IGNORECASE)


def split_batches(sql: str) -> list[str]:
    return [batch.strip() for batch in _BATCH_SPLIT.split(sql) if batch.strip()]


def migration_files() -> list[tuple[int, Path]]:
    files = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        files.append((int(path.name.split("_", 1)[0]), path))
    return files


def apply_sqlserver_migrations(factory) -> list[int]:
    """Return the versions applied by this call."""
    applied_now: list[int] = []
    for version, path in migration_files():
        conn = factory.connect()
        try:
            exists = conn.execute(
                "SELECT CASE WHEN OBJECT_ID(N'dbo.schema_migrations', N'U') IS NULL THEN 0 ELSE 1 END"
            ).fetchone()[0]
            if exists and conn.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
                conn.rollback()
                continue
            for batch in split_batches(path.read_text(encoding="utf-8")):
                conn.execute(batch)
            conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES(?, SYSUTCDATETIME())", (version,))
            conn.commit()
            applied_now.append(version)
        except Exception:  # noqa: BLE001 - undo this migration's changes, then re-raise the original error
            conn.rollback()
            raise
        finally:
            conn.close()
    return applied_now

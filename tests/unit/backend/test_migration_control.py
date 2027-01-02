"""Replicas must not run schema migrations unless allowed; the migrate job must."""

from app.database import config as database_config
from app.services import repository as repository_module
from scripts import migrate


class FakeSqlServerRepo:
    """Just enough of Repository to run initialize() for the Azure SQL branch."""
    is_sqlserver = True
    database = object()


def run_initialize(monkeypatch, value):
    calls = []
    monkeypatch.setattr(repository_module, "apply_sqlserver_migrations", lambda factory: calls.append(factory) or [5])
    if value is None:
        monkeypatch.delenv("DATABASE_RUN_MIGRATIONS", raising=False)
    else:
        monkeypatch.setenv("DATABASE_RUN_MIGRATIONS", value)
    repository_module.Repository.initialize(FakeSqlServerRepo())
    return calls


def test_migrations_run_by_default(monkeypatch):
    assert len(run_initialize(monkeypatch, None)) == 1


def test_replicas_can_switch_migrations_off(monkeypatch):
    for value in ("false", "0", "no", "OFF"):
        assert run_initialize(monkeypatch, value) == [], value


def test_migrate_job_applies_migrations_and_reports(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(migrate, "apply_sqlserver_migrations", lambda factory: seen.append(1) or [4, 5])
    monkeypatch.setattr(migrate, "DatabaseConnectionFactory", lambda settings: object())
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlserver")
    monkeypatch.setenv("AZURE_SQL_SERVER", "x.database.windows.net")
    monkeypatch.setenv("AZURE_SQL_DATABASE", "db")
    monkeypatch.setenv("AZURE_SQL_AUTHENTICATION", "active_directory_interactive")
    assert migrate.main() == 0 and seen == [1]
    assert "[4, 5]" in capsys.readouterr().out


def test_migrate_job_does_nothing_for_sqlite_and_fails_cleanly_on_bad_config(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlite")
    assert migrate.main() == 0 and "nothing to migrate" in capsys.readouterr().out
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlserver")
    monkeypatch.delenv("AZURE_SQL_SERVER", raising=False)
    monkeypatch.delenv("AZURE_SQL_DATABASE", raising=False)
    assert migrate.main() == 1 and "Migration failed" in capsys.readouterr().out

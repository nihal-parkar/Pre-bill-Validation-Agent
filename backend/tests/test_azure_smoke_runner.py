"""Unit tests for the one-invoice Azure smoke test. Fakes only: no Azure, no network."""

from __future__ import annotations

import argparse
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
SMOKE_PATH = BACKEND_DIR / "scripts" / "azure_one_invoice_smoke_test.py"
spec = importlib.util.spec_from_file_location("azure_one_invoice_smoke_test", SMOKE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError("Could not load the Azure smoke-test module.")
smoke = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = smoke
spec.loader.exec_module(smoke)

if str(smoke.REPO_ROOT) not in sys.path:
    sys.path.append(str(smoke.REPO_ROOT))  # for agents/ and integrations/; backend stays first


SQL_ENV = {
    "DATABASE_PROVIDER": "sqlserver",
    "AZURE_SQL_SERVER": "billguard-sql-dev-mrudula.database.windows.net",
    "AZURE_SQL_DATABASE": "sql-database-prebill_agent",
    "AZURE_SQL_AUTHENTICATION": "active_directory_interactive",
}
FOUNDRY_ENV = {
    "AZURE_AI_FOUNDRY_ENDPOINT": "https://example/openai/v1/",
    "AZURE_AI_FOUNDRY_KEY": "super-secret-key-123",
    "AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT": "gpt-6-luna",
    "AZURE_AI_FOUNDRY_LOW_DEPLOYMENT": "gpt-4.1-nano",
    "BILLGUARD_PREBILL_PROVIDER": "foundry",
}
ENV = {**SQL_ENV, **FOUNDRY_ENV}


def make_args(**overrides) -> argparse.Namespace:
    base = dict(
        invoice_id="INV-0001", run_id="t1", confirm_azure_calls=False,
        phase1_foundry_only=True, certificate_pdf=None, max_pages=2,
        data_dir=str(smoke.REPO_ROOT / "data_improved"),
    )
    base.update(overrides)
    return argparse.Namespace(**base)


class FakeCursor:
    def __init__(self, tables, insert_ok=True):
        self.tables, self.insert_ok, self._rows = tables, insert_ok, []
        self.statements: list[str] = []

    def execute(self, sql, params=None):
        self.statements.append(sql)
        if sql == "SELECT 1":
            self._rows = [(1,)]
        elif "INFORMATION_SCHEMA" in sql:
            self._rows = [(t,) for t in self.tables]
        elif "HAS_PERMS_BY_NAME" in sql:
            self._rows = [(1 if self.insert_ok else 0,)]

    def fetchone(self):
        return self._rows[0]

    def fetchall(self):
        return self._rows

    def close(self):
        return None


class FakeConnection:
    def __init__(self, tables, insert_ok=True):
        self.cursor_obj = FakeCursor(tables, insert_ok)
        self.closed = False
        self.statements: list[str] = []

    def execute(self, sql, params=None):
        self.statements.append(sql)
        cursor = FakeCursor(self.cursor_obj.tables, self.cursor_obj.insert_ok)
        cursor.execute(sql, params)
        return cursor

    def cursor(self):
        return self.cursor_obj

    def close(self):
        self.closed = True


class FakeExtractor:
    def analyze(self, blob_name, document_type):
        return SimpleNamespace(status="complete")

    def close(self):
        return None


class FakeAzureRepository:
    def __init__(self, missing_invoice=False, released=False):
        self.missing_invoice = missing_invoice
        self.released = released
        self.save_calls = 0
        self.approve_calls = 0
        self.latest_validation = None
        self.review_status = None
        self.audit_events = []

    def get_invoice(self, invoice_id):
        if self.missing_invoice:
            return None
        return {
            "invoice_id": invoice_id,
            "customer_id": "C-1",
            "invoice_number": "INV-N-1",
            "po_number": "PO-1",
            "shipment_id": "SHIP-1",
            "acceptance_id": "ACC-1",
            "acceptance_received": True,
            "po": {"po_number": "PO-1", "lines": [{"po_line_id": "POL-1"}]},
            "shipment": {
                "shipment_id": "SHIP-1",
                "po_number": "PO-1",
                "lines": [{"po_line_id": "POL-1"}],
            },
            "acceptance": {
                "acceptance_id": "ACC-1",
                "invoice_id": invoice_id,
                "signed": True,
                "document_path": "acceptance.pdf",
            },
        }

    def list_invoices(self, limit=500):
        return []

    def is_invoice_released(self, _invoice_id):
        return self.released

    def get_invoice_review_status(self, _invoice_id):
        return self.review_status

    def get_latest_validation(self, _invoice_id):
        return self.latest_validation

    def save_prebill(self, invoice_id, result):
        self.save_calls += 1
        self.review_status = result["decision"]
        self.latest_validation = {
            "validation_id": "validation-1",
            "invoice_id": invoice_id,
            "decision": result["decision"],
            "created_at": "2026-12-01T00:00:00+00:00",
            "result": result,
        }
        self.audit_events.append(
            {
                "action": "prebill_checked",
                "entity_type": "invoice",
                "entity_id": invoice_id,
            }
        )

    def list_audit(self, limit=100):
        return self.audit_events[:limit]

    def approve_invoice(self, *_args, **_kwargs):
        self.approve_calls += 1


def fake_orchestrator_factory(repository):
    class FakeOrchestrator:
        def check_invoice(self, invoice_id, engine=None):
            if engine != "llm":
                raise AssertionError("smoke test must select the LLM engine")
            result = {
                "invoice_id": invoice_id,
                "decision": "passed",
                "engine": "llm",
                "variances": [],
                "model_metadata": {
                    "calls": [
                        {
                            "provider": "azure_ai_foundry",
                            "tier": "low",
                            "deployment": "gpt-4.1-nano",
                            "attempts": [
                                {
                                    "tier": "low",
                                    "deployment": "gpt-4.1-nano",
                                    "outcome": "ok",
                                }
                            ],
                        }
                    ]
                },
            }
            repository.save_prebill(invoice_id, result)
            return result

    return FakeOrchestrator()


class ConfigTests(unittest.TestCase):
    def test_run_loads_dotenv_before_snapshotting_process_environment(self):
        configured = {
            **SQL_ENV,
            **FOUNDRY_ENV,
        }

        def load_env(_path, override=False):
            self.assertFalse(override)
            import os
            os.environ.update(configured)
            return True

        with patch.dict("os.environ", {}, clear=True), patch(
            "dotenv.load_dotenv", side_effect=load_env
        ) as load:
            report = smoke.run(make_args(), deps=smoke.Deps())

        load.assert_called_once_with(smoke.REPO_ROOT / ".env", override=False)
        self.assertEqual(report.stages["Configuration and authentication"][0], "PASS")
        self.assertEqual(report.stages["Foundry low-model call"][0], "SKIPPED")

    def test_dry_run_makes_no_azure_calls(self):
        def boom(*_a, **_k):
            raise AssertionError("Azure-facing factory was called in a dry run")

        deps = smoke.Deps(connect_sql=boom, make_extractor=boom)
        report = smoke.run(make_args(), ENV, deps)
        self.assertEqual(report.services, [])
        self.assertEqual(report.stages["SQL connectivity (read-only)"][0], "SKIPPED")
        self.assertEqual(report.stages["Foundry low-model call"][0], "SKIPPED")
        self.assertEqual(report.final, "PARTIAL")

    def test_managed_identity_is_rejected_on_a_laptop(self):
        env = {**ENV, "AZURE_SQL_AUTHENTICATION": "managed_identity"}
        report = smoke.run(make_args(), env, smoke.Deps())
        status, detail = report.stages["Configuration and authentication"]
        self.assertEqual(status, "FAIL")
        self.assertIn("active_directory_interactive", detail)
        self.assertEqual(report.final, "FAIL")

    def test_managed_identity_allowed_when_hosted(self):
        env = {**ENV, "AZURE_SQL_AUTHENTICATION": "managed_identity", "IDENTITY_ENDPOINT": "http://x"}
        report = smoke.run(make_args(), env, smoke.Deps(list_mcp_tools=lambda: ["t"] * 12))
        self.assertEqual(report.mode, "Azure-hosted")
        self.assertEqual(report.stages["Configuration and authentication"][0], "PASS")

    def test_missing_foundry_variable_stops_before_any_call(self):
        env = {k: v for k, v in ENV.items() if k != "AZURE_AI_FOUNDRY_KEY"}
        report = smoke.run(make_args(confirm_azure_calls=True), env, smoke.Deps())
        self.assertIn("AZURE_AI_FOUNDRY_KEY", report.stages["Configuration and authentication"][1])
        self.assertEqual(report.services, [])
        self.assertNotIn("SQL connectivity (read-only)", report.stages)

    def test_sqlite_configuration_is_rejected_without_fallback(self):
        env = {**ENV, "DATABASE_PROVIDER": "sqlite"}
        report = smoke.run(make_args(confirm_azure_calls=True), env, smoke.Deps())
        self.assertEqual(report.stages["Configuration and authentication"][0], "FAIL")
        self.assertIn("SQLite fallback is forbidden", report.stages["Configuration and authentication"][1])
        self.assertEqual(report.services, [])

    def test_live_run_requires_explicit_phase_one_flag(self):
        report = smoke.run(
            make_args(confirm_azure_calls=True, phase1_foundry_only=False),
            ENV,
            smoke.Deps(),
        )
        self.assertEqual(report.stages["Configuration and authentication"][0], "FAIL")
        self.assertIn("--phase1-foundry-only", report.stages["Configuration and authentication"][1])
        self.assertEqual(report.services, [])


class SqlTests(unittest.TestCase):
    def run_sql(self, tables, insert_ok=True):
        connection = FakeConnection(tables, insert_ok)
        repository = FakeAzureRepository()
        report = smoke.run(
            make_args(confirm_azure_calls=True), ENV,
            smoke.Deps(
                connect_sql=lambda _s: connection,
                make_readonly_repository=lambda _s: repository,
                make_prebill_orchestrator=fake_orchestrator_factory,
            ),
        )
        return report, connection, repository

    def test_missing_tables_stop_before_billable_calls(self):
        report, connection, _ = self.run_sql(["customers"])
        status, detail = report.stages["SQL connectivity (read-only)"]
        self.assertEqual(status, "FAIL")
        self.assertIn("purchase_orders", detail)
        self.assertNotIn("Azure AI Foundry", report.services)
        self.assertTrue(connection.closed)

    def test_missing_write_permission_blocks_prebill(self):
        report, connection, repository = self.run_sql(
            list(smoke.DEFAULT_REQUIRED_TABLES), insert_ok=False
        )
        self.assertEqual(report.stages["SQL connectivity (read-only)"][0], "FAIL")
        self.assertIn(
            "validation persistence permission missing",
            report.stages["SQL connectivity (read-only)"][1],
        )
        self.assertNotIn("Azure AI Foundry", report.services)
        self.assertEqual(repository.save_calls, 0)
        for sql in connection.statements:
            self.assertTrue(sql.lstrip().upper().startswith("SELECT"), sql)

    def test_phase1_uses_existing_orchestrator_and_verifies_persistence(self):
        report, _, repository = self.run_sql(list(smoke.DEFAULT_REQUIRED_TABLES))
        self.assertEqual(report.stages["Pre-bill validation"][0], "PASS")
        self.assertEqual(report.stages["Result persistence (Azure SQL)"][0], "PASS")
        self.assertEqual(report.stages["Audit logging (Azure SQL)"][0], "PASS")
        self.assertEqual(report.validation_id, "validation-1")
        self.assertEqual(report.validation_provider, "azure_ai_foundry")
        self.assertEqual(report.foundry_deployments, {"gpt-4.1-nano": 1})
        self.assertEqual(repository.save_calls, 1)
        self.assertEqual(
            report.stages["Invoice evidence (Azure SQL)"][0],
            "PASS",
        )
        self.assertEqual(report.stages["Document Intelligence"][0], "SKIPPED")
        self.assertEqual(report.stages["MCP integration (tool registration only)"][0], "SKIPPED")
        self.assertEqual(report.final, "PARTIAL")

    def test_released_invoice_stops_before_foundry_and_persistence(self):
        connection = FakeConnection(list(smoke.DEFAULT_REQUIRED_TABLES))
        repository = FakeAzureRepository(released=True)
        report = smoke.run(
            make_args(confirm_azure_calls=True),
            ENV,
            smoke.Deps(
                connect_sql=lambda _s: connection,
                make_readonly_repository=lambda _s: repository,
                make_prebill_orchestrator=fake_orchestrator_factory,
            ),
        )
        self.assertEqual(report.stages["Invoice evidence (Azure SQL)"][0], "FAIL")
        self.assertIn("release or approval", report.stages["Invoice evidence (Azure SQL)"][1])
        self.assertNotIn("Azure AI Foundry", report.services)
        self.assertEqual(repository.save_calls, 0)

    def test_sql_stage_uses_connection_execute_not_cursor_execute(self):
        class ExecuteOnlyConnection(FakeConnection):
            def cursor(self):
                raise AttributeError("SqlServerCursor has no execute()")

        connection = ExecuteOnlyConnection(list(smoke.DEFAULT_REQUIRED_TABLES))
        report = smoke.run(
            make_args(confirm_azure_calls=True),
            ENV,
            smoke.Deps(
                connect_sql=lambda _s: connection,
                make_readonly_repository=lambda _s: FakeAzureRepository(),
                make_prebill_orchestrator=fake_orchestrator_factory,
            ),
        )
        self.assertEqual(report.stages["SQL connectivity (read-only)"][0], "PASS")
        self.assertTrue(connection.closed)


class DocumentIntelligenceTests(unittest.TestCase):
    def test_page_cap_refuses_large_pdf_without_calling_azure(self):
        pdf = b"%PDF-1.4\n" + b"<< /Type /Page >>\n" * 3
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.pdf"
            path.write_bytes(pdf)

            def boom(_env):
                raise AssertionError("extractor must not be created")

            report = smoke.Report("r", "INV-1", "Laptop")
            smoke.check_document_intelligence(
                report, ENV, make_args(certificate_pdf=str(path), confirm_azure_calls=True), smoke.Deps(make_extractor=boom)
            )
        self.assertEqual(report.stages["Document Intelligence"][0], "FAIL")
        self.assertEqual(report.pages, 0)

    def test_one_page_pdf_is_sent_once_and_closed(self):
        calls = []

        class Extractor:
            def analyze_pdf_bytes(self, name, doc_type, pdf):
                calls.append((name, doc_type))
                return SimpleNamespace(status="complete")

            def close(self):
                calls.append("closed")

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.pdf"
            path.write_bytes(b"%PDF-1.4\n<< /Type /Page >>\n<< /Type /Pages >>")
            report = smoke.Report("r", "INV-1", "Laptop")
            smoke.check_document_intelligence(
                report, ENV, make_args(certificate_pdf=str(path), confirm_azure_calls=True),
                smoke.Deps(make_extractor=lambda _e: Extractor()),
            )
        self.assertEqual(report.stages["Document Intelligence"][0], "PASS")
        self.assertEqual(report.pages, 1)
        self.assertEqual(calls, [("c.pdf", "acceptance_certificate"), "closed"])

    def test_page_counter_ignores_pages_tree_node(self):
        self.assertEqual(smoke.count_pdf_pages(b"/Type /Pages /Type /Page /Type/Page"), 2)


class SafetyTests(unittest.TestCase):
    def test_prebill_smoke_uses_existing_orchestrator_llm_route(self):
        source = SMOKE_PATH.read_text(encoding="utf-8")
        self.assertIn("PrebillOrchestrator(repository)", source)
        self.assertIn('orchestrator.check_invoice(args.invoice_id, engine="llm")', source)
        self.assertNotIn("_make_foundry_client", source)

    def test_document_settings_allow_local_pdf_without_blob_storage(self):
        from backend.document_intelligence.config import AzureSettings

        env = {
            "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT": "https://di.example",
            "AZURE_DOCUMENT_INTELLIGENCE_KEY": "test-key",
        }
        with patch.dict("os.environ", env, clear=True), patch(
            "backend.document_intelligence.config.load_dotenv",
            return_value=False,
        ):
            settings = AzureSettings.from_environment(require_storage=False)
        self.assertEqual(settings.document_intelligence_endpoint, "https://di.example")
        self.assertEqual(settings.storage_connection_string, "")
        self.assertEqual(settings.storage_container, "")

    def test_secret_values_are_scrubbed_from_output(self):
        report = smoke.Report("r", "INV-1", "Laptop", secrets=("super-secret-key-123",))
        report.add("Document Intelligence", "FAIL", "failed with super-secret-key-123 in message")
        self.assertNotIn("super-secret-key-123", report.render())

    def test_unknown_exception_messages_are_not_exposed(self):
        self.assertEqual(smoke.describe(RuntimeError("password=abc")), "RuntimeError")
        self.assertIn("incomplete", smoke.describe(smoke_config_error("incomplete")))
        self.assertIn(
            "read-back",
            smoke.describe(smoke.SmokeVerificationError("validation record was not found on read-back")),
        )

    def test_parser_accepts_exactly_one_invoice(self):
        import io
        from contextlib import redirect_stderr
        parser = smoke.build_parser()
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(["--invoice-id", "A", "B"])
            with self.assertRaises(SystemExit):
                parser.parse_args([])

    def test_live_mode_has_no_sqlite_evidence_helper(self):
        source = SMOKE_PATH.read_text(encoding="utf-8")
        self.assertNotIn("_sqlite_env", source)
        self.assertNotIn("load_local_evidence", source)
        self.assertNotIn("seed_from_files", source)

    def test_related_record_mismatch_is_rejected(self):
        report = smoke.Report("r", "INV-1", "Laptop")
        repository = FakeAzureRepository()
        original_get_invoice = repository.get_invoice
        repository.get_invoice = lambda _invoice_id: {
            **original_get_invoice("INV-1"),
            "po": {"po_number": "PO-OTHER", "lines": []},
        }
        returned = smoke.load_azure_evidence(
            report,
            make_args(confirm_azure_calls=True),
            object(),
            smoke.Deps(make_readonly_repository=lambda _s: repository),
        )
        self.assertIsNone(returned)
        self.assertEqual(report.stages["Invoice evidence (Azure SQL)"][0], "FAIL")

    def test_missing_azure_invoice_fails_safely(self):
        connection = FakeConnection(list(smoke.DEFAULT_REQUIRED_TABLES))
        repository = FakeAzureRepository(missing_invoice=True)
        report = smoke.run(
            make_args(confirm_azure_calls=True),
            ENV,
            smoke.Deps(
                connect_sql=lambda _s: connection,
                make_readonly_repository=lambda _s: repository,
                make_prebill_orchestrator=fake_orchestrator_factory,
            ),
        )
        status, detail = report.stages["Invoice evidence (Azure SQL)"]
        self.assertEqual(status, "FAIL")
        self.assertIn("not found", detail)
        self.assertNotIn("Azure AI Foundry", report.services)
        self.assertEqual(repository.save_calls, 0)
        self.assertEqual(repository.approve_calls, 0)

    def test_persistence_is_not_claimed_without_readback(self):
        repository = FakeAzureRepository()
        report = smoke.Report("r", "INV-1", "Laptop")
        smoke.check_local_persistence(
            report,
            make_args(confirm_azure_calls=True),
            repository,
            {"invoice_id": "INV-1", "decision": "passed"},
        )
        self.assertEqual(report.stages["Result persistence (Azure SQL)"][0], "FAIL")
        self.assertEqual(report.stages["Audit logging (Azure SQL)"][0], "FAIL")
        self.assertEqual(repository.save_calls, 0)
        self.assertEqual(repository.approve_calls, 0)


def smoke_config_error(message):
    from app.database.config import DatabaseConfigurationError
    return DatabaseConfigurationError(message)


if __name__ == "__main__":
    unittest.main()

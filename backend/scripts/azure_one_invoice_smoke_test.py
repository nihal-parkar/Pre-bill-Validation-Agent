"""One-invoice Azure integration test for BillGuard (explicitly invoked, Phase 1 only).

Run from the repository root:

    python backend/scripts/azure_one_invoice_smoke_test.py --invoice-id INV-000001
        --phase1-foundry-only --confirm-azure-calls

Without --confirm-azure-calls this is a DRY RUN: it only checks configuration and
makes no Azure calls. With the flag it makes the smallest set of real calls:

  * Azure SQL: read-only preflight, then persists and reads back one validation.
  * Azure AI Foundry: the existing Pre-Bill orchestrator for ONE invoice.

It never calls Document Intelligence, runs Collections or customer replies, releases
an invoice, sends messages, or processes more than one invoice.

Live execution requires the configured Azure SQL target. It never falls back to SQLite.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent

HOSTED_MARKERS = ("IDENTITY_ENDPOINT", "MSI_ENDPOINT", "WEBSITE_INSTANCE_ID", "CONTAINER_APP_NAME")
FOUNDRY_VARIABLES = (
    "AZURE_AI_FOUNDRY_ENDPOINT",
    "AZURE_AI_FOUNDRY_KEY",
    "AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT",
    "AZURE_AI_FOUNDRY_LOW_DEPLOYMENT",
)
DEFAULT_REQUIRED_TABLES = (
    "customers",
    "purchase_orders",
    "invoices",
    "shipments",
    "acceptances",
    "invoice_reviews",
    "approvals",
    "released_invoices",
    "validation_results",
    "audit_events",
)
WRITE_PERMISSIONS = (
    ("invoice_reviews", "INSERT"),
    ("invoice_reviews", "UPDATE"),
    ("validation_results", "INSERT"),
    ("audit_events", "INSERT"),
)
SQL_SERVER = "billguard-sql-dev-mrudula.database.windows.net"
SQL_DATABASE = "sql-database-prebill_agent"
SAFE_ERROR_TYPES = {
    "DatabaseConfigurationError",
    "DatabaseConnectionError",
    "ConfigurationError",
    "FoundryConfigurationError",
    "SmokeVerificationError",
}
SECRET_NAME = re.compile(r"(KEY|SECRET|PASSWORD|TOKEN|CONNECTION_STRING)", re.I)

STAGE_ORDER = (
    "Configuration and authentication",
    "SQL connectivity (read-only)",
    "Invoice evidence (Azure SQL)",
    "PO and shipment retrieval (Azure SQL)",
    "Acceptance-document retrieval (Azure SQL)",
    "Document Intelligence",
    "Foundry low-model call",
    "Foundry high-model call",
    "Pre-bill validation",
    "MCP integration (tool registration only)",
    "Result persistence (Azure SQL)",
    "Audit logging (Azure SQL)",
)


# --------------------------------------------------------------------------- report
@dataclass
class Report:
    run_id: str
    invoice_id: str
    mode: str
    stages: dict[str, tuple[str, str]] = field(default_factory=dict)
    services: list[str] = field(default_factory=list)
    pages: int = 0
    foundry_requests: int = 0
    foundry_deployments: dict[str, int] = field(default_factory=dict)
    sql_access: str = "none"
    validation_id: str | None = None
    validation_timestamp: str | None = None
    validation_provider: str | None = None
    secrets: tuple[str, ...] = ()

    def add(self, name: str, status: str, detail: str = "") -> None:
        self.stages[name] = (status, self._scrub(detail))

    def used(self, service: str) -> None:
        if service not in self.services:
            self.services.append(service)

    def _scrub(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "***")
        return text

    @property
    def final(self) -> str:
        statuses = [s for s, _ in self.stages.values()]
        if "FAIL" in statuses:
            return "FAIL"
        if any(s in ("SKIPPED", "BLOCKED") for s in statuses):
            return "PARTIAL"
        return "PASS"

    def render(self) -> str:
        lines = [
            "AZURE BILLGUARD ONE-INVOICE INTEGRATION TEST",
            "",
            f"Run ID: {self.run_id}",
            f"Invoice ID: {self.invoice_id}",
            f"Execution mode: {self.mode}",
            "",
        ]
        for name in STAGE_ORDER:
            status, detail = self.stages.get(name, ("SKIPPED", "not reached"))
            lines.append(f"[{status}] {name}" + (f" - {detail}" if detail else ""))
        deployments = ", ".join(f"{k} x{v}" for k, v in self.foundry_deployments.items()) or "none"
        lines += [
            "",
            f"Final result: {self.final}",
            "",
            f"Azure services actually called: {', '.join(self.services) or 'none'}",
            f"Pages analyzed by Document Intelligence: {self.pages}",
            f"Foundry requests: {self.foundry_requests} (deployments: {deployments})",
            f"SQL access: {self.sql_access}",
            f"Validation ID: {self.validation_id or 'none'}",
            f"Validation timestamp: {self.validation_timestamp or 'none'}",
            f"Validation provider: {self.validation_provider or 'none'}",
        ]
        skipped = [n for n in STAGE_ORDER if self.stages.get(n, ("SKIPPED",))[0] in ("SKIPPED", "BLOCKED")]
        lines.append("Skipped or blocked stages: " + ("; ".join(skipped) or "none"))
        return "\n".join(lines)


class SmokeVerificationError(RuntimeError):
    """A safe, specific failure while independently checking smoke-test evidence."""


def describe(exc: BaseException) -> str:
    """Error type only, plus the message for our own sanitized error classes."""
    name = type(exc).__name__
    return f"{name}: {exc}" if name in SAFE_ERROR_TYPES and str(exc) else name


# --------------------------------------------------------------------------- dependencies
@dataclass
class Deps:
    """Real Azure-facing factories; unit tests replace these with fakes."""

    connect_sql: Callable[[Any], Any] | None = None
    make_extractor: Callable[[Mapping[str, str]], Any] | None = None
    list_mcp_tools: Callable[[], list[str]] | None = None
    make_readonly_repository: Callable[[Any], Any] | None = None
    make_prebill_orchestrator: Callable[[Any], Any] | None = None


def _connect_sql(settings: Any) -> Any:
    from app.database.connection import DatabaseConnectionFactory

    return DatabaseConnectionFactory(settings).connect()


def _make_readonly_repository(settings: Any) -> Any:
    from app.services.repository import Repository
    from app.database.config import DatabaseConfigurationError, DatabaseProvider, DatabaseSettings

    if settings.provider is not DatabaseProvider.SQLSERVER:
        raise RuntimeError("read-only live smoke test requires DATABASE_PROVIDER=sqlserver")
    current = DatabaseSettings.from_environment()
    if (
        current.provider is not DatabaseProvider.SQLSERVER
        or current.sqlserver_host != settings.sqlserver_host
        or current.sqlserver_database != settings.sqlserver_database
        or current.sqlserver_authentication != settings.sqlserver_authentication
    ):
        raise DatabaseConfigurationError(
            "SQL Server settings changed after the smoke-test preflight."
        )
    return Repository(initialize=False)


def _make_extractor(env: Mapping[str, str]) -> Any:
    from backend.document_intelligence.config import AzureSettings
    from backend.document_intelligence.extraction import AzureDocumentExtractor

    return AzureDocumentExtractor(AzureSettings.from_environment(require_storage=True))


def _make_prebill_orchestrator(repository: Any) -> Any:
    from app.services.orchestrator import PrebillOrchestrator

    return PrebillOrchestrator(repository)


def _list_mcp_tools() -> list[str]:
    from mcp.shared.memory import create_connected_server_and_client_session

    from backend.mcp.server import create_server

    async def go() -> list[str]:
        async with create_connected_server_and_client_session(create_server()) as client:
            await client.initialize()
            return sorted(tool.name for tool in (await client.list_tools()).tools)

    return asyncio.run(go())


# --------------------------------------------------------------------------- helpers
def count_pdf_pages(pdf: bytes) -> int:
    """Cheap page count (no extra dependency); good enough to enforce a small cap."""
    return len(re.findall(rb"/Type\s*/Page(?![A-Za-z])", pdf))


def _stage(report: Report, name: str, fn: Callable[[], tuple[str, str]]) -> bool:
    try:
        status, detail = fn()
    except Exception as exc:  # noqa: BLE001 - reported with a sanitized description
        report.add(name, "FAIL", describe(exc))
        return False
    report.add(name, status, detail)
    return status == "PASS"


# --------------------------------------------------------------------------- stages
def check_configuration(report: Report, env: Mapping[str, str], args: argparse.Namespace) -> tuple[bool, Any]:
    sql_settings: Any = None

    def check() -> tuple[str, str]:
        nonlocal sql_settings
        from app.database.config import (
            DatabaseProvider,
            DatabaseSettings,
            SqlServerAuthentication,
        )

        sql_settings = DatabaseSettings.from_environment(env)
        if sql_settings.provider is not DatabaseProvider.SQLSERVER:
            return "FAIL", "DATABASE_PROVIDER must be sqlserver; SQLite fallback is forbidden"
        if (
            (sql_settings.sqlserver_host or "").casefold() != SQL_SERVER
            or (sql_settings.sqlserver_database or "").casefold() != SQL_DATABASE
        ):
            return "FAIL", "configured SQL Server target does not match the approved database"
        if (env.get("BILLGUARD_PREBILL_PROVIDER") or "foundry").strip().lower() != "foundry":
            return "FAIL", "Phase 1 requires BILLGUARD_PREBILL_PROVIDER=foundry"
        if (
            report.mode == "Laptop"
            and sql_settings.sqlserver_authentication is SqlServerAuthentication.MANAGED_IDENTITY
        ):
            return "FAIL", (
                "Managed Identity is not available on a laptop; set "
                "AZURE_SQL_AUTHENTICATION=active_directory_interactive"
            )
        missing = [n for n in FOUNDRY_VARIABLES if not (env.get(n) or "").strip()]
        if args.certificate_pdf and not getattr(args, "phase1_foundry_only", False):
            missing += [
                n
                for n in ("AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT", "AZURE_DOCUMENT_INTELLIGENCE_KEY")
                if not (env.get(n) or "").strip()
            ]
        if missing:
            return "FAIL", "missing environment variables: " + ", ".join(missing)
        if env.get("AZURE_AI_FOUNDRY_LOW_DEPLOYMENT", "").strip() != "gpt-4.1-nano":
            return "FAIL", "low-tier deployment must be gpt-4.1-nano"
        if env.get("AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT", "").strip() != "gpt-6-luna":
            return "FAIL", "high-tier deployment must be gpt-6-luna"
        return "PASS", (
            "settings present (Foundry: API key; SQL: "
            f"{sql_settings.sqlserver_authentication.value}); credentials are only proven by the service stages"
        )

    ok = _stage(report, "Configuration and authentication", check)
    return ok, sql_settings


def check_sql(report: Report, env: Mapping[str, str], settings: Any, deps: Deps) -> None:
    required = tuple(
        t.strip() for t in (env.get("SMOKE_REQUIRED_TABLES") or "").split(",") if t.strip()
    ) or DEFAULT_REQUIRED_TABLES

    def check() -> tuple[str, str]:
        report.used("Azure SQL (read-only)")
        report.sql_access = "read-only preflight (SELECT and permission inspection)"
        connection = (deps.connect_sql or _connect_sql)(settings)
        cursors: list[Any] = []
        try:
            cursor = connection.execute("SELECT 1")
            cursors.append(cursor)
            row = cursor.fetchone()
            if row is None or row[0] != 1:
                return "FAIL", "unexpected result from SELECT 1"
            cursor = connection.execute(
                "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE = 'BASE TABLE'"
            )
            cursors.append(cursor)
            existing = {str(row[0]).lower() for row in cursor.fetchall()}
            missing = [t for t in required if t.lower() not in existing]
            if missing:
                return "FAIL", "required tables not found: " + ", ".join(missing)
            lacking = []
            for table, permission in WRITE_PERMISSIONS:
                cursor = connection.execute(
                    "SELECT HAS_PERMS_BY_NAME(?, 'OBJECT', ?)",
                    (f"dbo.{table}", permission),
                )
                cursors.append(cursor)
                row = cursor.fetchone()
                if not row or not row[0]:
                    lacking.append(f"{table} ({permission})")
            if lacking:
                return "FAIL", (
                    "validation persistence permission missing on: " + ", ".join(lacking)
                )
            report.sql_access = "read-only preflight; validation write permissions verified"
            return "PASS", (
                f"connected; {len(required)} required tables and write permissions verified"
            )
        finally:
            for cursor in cursors:
                cursor.close()
            connection.close()

    _stage(report, "SQL connectivity (read-only)", check)


def load_azure_evidence(
    report: Report,
    args: argparse.Namespace,
    settings: Any,
    deps: Deps,
) -> Any:
    """Load exactly one invoice and its PO/shipment/acceptance without writes."""
    holder: dict[str, Any] = {}

    def load() -> tuple[str, str]:
        repository = (deps.make_readonly_repository or _make_readonly_repository)(settings)
        record = repository.get_invoice(args.invoice_id)
        if record is None:
            return "FAIL", f"invoice id not found in Azure SQL: {args.invoice_id}"

        po = record.get("po")
        shipment = record.get("shipment")
        acceptance = record.get("acceptance")

        if po is None:
            return "FAIL", "purchase order record missing"
        if po.get("po_number") != record.get("po_number"):
            return "FAIL", "purchase order does not belong to the selected invoice"
        if not po.get("lines"):
            return "FAIL", "purchase order has no line evidence"

        if shipment is None:
            return "FAIL", "shipment record missing"
        if shipment.get("po_number") != record.get("po_number"):
            return "FAIL", "shipment does not belong to the selected invoice"
        if not shipment.get("lines"):
            return "FAIL", "shipment has no line evidence"

        if acceptance is None:
            return "FAIL", "acceptance record missing"
        elif acceptance.get("invoice_id") != args.invoice_id:
            return "FAIL", "acceptance record does not belong to the selected invoice"
        elif not acceptance.get("signed"):
            return "FAIL", "acceptance certificate is not signed"
        elif not acceptance.get("document_path"):
            return "FAIL", "acceptance document path missing"
        else:
            report.add(
                "Acceptance-document retrieval (Azure SQL)",
                "PASS",
                "signed acceptance record and document path belong to the selected invoice",
            )

        if repository.is_invoice_released(args.invoice_id):
            return "FAIL", "invoice has an existing release or approval record"
        if repository.get_invoice_review_status(args.invoice_id) is not None:
            return "FAIL", "invoice already has a review record"
        if repository.get_latest_validation(args.invoice_id) is not None:
            return "FAIL", "invoice already has validation history"

        report.add(
            "PO and shipment retrieval (Azure SQL)",
            "PASS",
            "PO and shipment belong to the selected invoice",
        )
        holder["repository"] = repository
        holder["record"] = record
        return "PASS", (
            f"invoice {args.invoice_id} found; "
            f"PO={record.get('po_number')}; "
            f"shipment={record.get('shipment_id') or 'missing'}"
        )

    ok = _stage(report, "Invoice evidence (Azure SQL)", load)
    if not ok:
        return None
    return holder.get("repository")


def check_document_intelligence(
    report: Report,
    env: Mapping[str, str],
    args: argparse.Namespace,
    deps: Deps,
    repository: Any = None,
) -> None:
    live = bool(args.confirm_azure_calls)
    if live and repository is not None:
        def check_live() -> tuple[str, str]:
            record = repository.get_invoice(args.invoice_id)
            if record is None:
                return "FAIL", "invoice disappeared during read-only evidence retrieval"
            acceptance = record.get("acceptance")
            if acceptance is None:
                return "MISSING", "acceptance record missing"
            blob_name = acceptance.get("document_path")
            if not blob_name:
                return "MISSING", "acceptance document path missing"
            os.environ.setdefault("DI_CACHE_ENABLED", "false")
            extractor = (deps.make_extractor or _make_extractor)(env)
            try:
                report.used("Azure Document Intelligence")
                response = extractor.analyze(blob_name, "acceptance_certificate")
            finally:
                extractor.close()
            if response.status not in ("missing", "unreadable"):
                return "PASS", f"acceptance blob {blob_name} analyzed; status: {response.status}"
            return "MISSING" if response.status == "missing" else "FAIL", (
                f"acceptance blob {blob_name}; status: {response.status}"
            )

        _stage(report, "Document Intelligence", check_live)
        return

    if not args.certificate_pdf:
        report.add("Document Intelligence", "SKIPPED", "no --certificate-pdf given")
        return
    if not args.confirm_azure_calls:
        report.add("Document Intelligence", "SKIPPED", "dry run (add --confirm-azure-calls)")
        return

    def check() -> tuple[str, str]:
        path = Path(args.certificate_pdf)
        pdf = path.read_bytes()
        pages = count_pdf_pages(pdf)
        if pages < 1 or pages > args.max_pages:
            return "FAIL", f"PDF has {pages} page(s); limit for this test is {args.max_pages}"
        # Cache off so a cached answer cannot hide a broken Azure connection.
        os.environ.setdefault("DI_CACHE_ENABLED", "false")
        extractor = (deps.make_extractor or _make_extractor)(env)
        try:
            report.used("Azure Document Intelligence")
            report.pages = pages
            response = extractor.analyze_pdf_bytes(path.name, "acceptance_certificate", pdf)
        finally:
            extractor.close()
        ok = response.status not in ("missing", "unreadable")
        return ("PASS" if ok else "FAIL"), f"{pages} page(s) analyzed; document status: {response.status}"

    _stage(report, "Document Intelligence", check)


def run_prebill(
    report: Report,
    args: argparse.Namespace,
    deps: Deps,
    repository: Any,
) -> dict[str, Any] | None:
    if repository is None:
        for name in ("Foundry low-model call", "Foundry high-model call", "Pre-bill validation"):
            report.add(name, "SKIPPED", "no invoice evidence loaded")
        return None
    if not args.confirm_azure_calls:
        for name in ("Foundry low-model call", "Foundry high-model call", "Pre-bill validation"):
            report.add(name, "SKIPPED", "dry run (add --confirm-azure-calls)")
        return None

    result: dict[str, Any] | None = None
    try:
        orchestrator = (deps.make_prebill_orchestrator or _make_prebill_orchestrator)(
            repository
        )
        result = orchestrator.check_invoice(args.invoice_id, engine="llm")
    except Exception as exc:  # noqa: BLE001
        report.add("Pre-bill validation", "FAIL", describe(exc))
        return None

    model_metadata = result.get("model_metadata") or {}
    calls = model_metadata.get("calls") or []
    attempts = [
        attempt
        for call in calls
        for attempt in (call.get("attempts") or [])
    ]
    report.foundry_requests = len(attempts)
    for attempt in attempts:
        deployment = attempt.get("deployment")
        if deployment:
            report.foundry_deployments[deployment] = (
                report.foundry_deployments.get(deployment, 0) + 1
            )
    if attempts:
        report.used("Azure AI Foundry")
    for tier, name in (("low", "Foundry low-model call"), ("high", "Foundry high-model call")):
        tier_attempts = [a for a in attempts if a.get("tier") == tier]
        if not tier_attempts:
            report.add(name, "SKIPPED", "not selected by the router for this invoice")
        elif all(a.get("outcome") == "ok" for a in tier_attempts) and all(
            call.get("provider") == "azure_ai_foundry" for call in calls
        ):
            report.add(
                name,
                "PASS",
                f"{len(tier_attempts)} request(s) to "
                f"{tier_attempts[0].get('deployment')}",
            )
        else:
            problems = ",".join(
                sorted(
                    {
                        str(a.get("outcome") or "unknown")
                        for a in tier_attempts
                        if a.get("outcome") != "ok"
                    }
                )
            ) or "provider metadata missing or untrusted"
            report.add(name, "FAIL", f"{len(tier_attempts)} request(s); problem: {problems}")
    foundry_ok = bool(calls) and all(
        call.get("provider") == "azure_ai_foundry"
        and call.get("deployment")
        and call.get("attempts")
        and all(attempt.get("outcome") == "ok" for attempt in call["attempts"])
        for call in calls
    )
    report.add(
        "Pre-bill validation",
        "PASS" if foundry_ok and result.get("engine") == "llm" else "FAIL",
        f"decision={result.get('decision')}; "
        f"variances={len(result.get('variances') or [])}"
        + (
            ""
            if foundry_ok
            else "; trusted Foundry execution metadata missing or unsuccessful"
        ),
    )
    return result


def check_mcp(report: Report, deps: Deps) -> None:
    def check() -> tuple[str, str]:
        names = (deps.list_mcp_tools or _list_mcp_tools)()
        if len(names) != 12:
            return "FAIL", f"expected 12 tools, found {len(names)}"
        return "PASS", "12 tools registered; no tool was called and the backend API was not contacted"

    _stage(report, "MCP integration (tool registration only)", check)


def check_local_persistence(
    report: Report,
    args: argparse.Namespace,
    repository: Any,
    expected_result: dict[str, Any] | None,
) -> None:
    if repository is None:
        report.add("Result persistence (Azure SQL)", "SKIPPED", "invoice evidence was not eligible")
        report.add("Audit logging (Azure SQL)", "SKIPPED", "invoice evidence was not eligible")
        return
    if expected_result is None:
        report.add("Result persistence (Azure SQL)", "FAIL", "no validation result to verify")
        report.add("Audit logging (Azure SQL)", "FAIL", "no validation result to verify")
        return

    try:
        latest = repository.get_latest_validation(args.invoice_id)
        if latest is None:
            raise SmokeVerificationError("validation record was not found on read-back")
        if latest.get("result") != expected_result:
            raise SmokeVerificationError(
                "persisted validation does not match the orchestrator result"
            )
        if repository.get_invoice_review_status(args.invoice_id) != expected_result.get("decision"):
            raise SmokeVerificationError(
                "persisted review status does not match the validation decision"
            )
        if repository.is_invoice_released(args.invoice_id):
            raise SmokeVerificationError(
                "invoice unexpectedly has a release or approval record"
            )

        report.validation_id = str(latest["validation_id"])
        report.validation_timestamp = str(latest["created_at"])
        model_metadata = latest["result"].get("model_metadata") or {}
        providers = {
            call.get("provider")
            for call in model_metadata.get("calls") or []
            if call.get("provider")
        }
        report.validation_provider = ", ".join(sorted(providers)) or None
        report.add(
            "Result persistence (Azure SQL)",
            "PASS",
            f"read back validation {report.validation_id}; decision={latest['decision']}",
        )
        report.sql_access = "validation write and independent SQL read-back verified"
    except Exception as exc:  # noqa: BLE001
        report.add("Result persistence (Azure SQL)", "FAIL", describe(exc))
        report.add("Audit logging (Azure SQL)", "FAIL", "validation persistence failed")
        return

    try:
        audit = repository.list_audit(limit=100)
        if not any(
            row.get("action") == "prebill_checked"
            and row.get("entity_type") == "invoice"
            and row.get("entity_id") == args.invoice_id
            for row in audit
        ):
            raise SmokeVerificationError("pre-bill audit event was not found on read-back")
        report.add(
            "Audit logging (Azure SQL)",
            "PASS",
            "pre-bill audit event independently verified",
        )
    except Exception as exc:  # noqa: BLE001
        report.add("Audit logging (Azure SQL)", "FAIL", describe(exc))


# --------------------------------------------------------------------------- orchestration
def run(args: argparse.Namespace, env: Mapping[str, str] | None = None, deps: Deps | None = None) -> Report:
    if env is None:
        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env", override=False)
        env = dict(os.environ)
    else:
        env = dict(env)
    deps = deps or Deps()
    mode = "Azure-hosted" if any(env.get(k) for k in HOSTED_MARKERS) else "Laptop"
    report = Report(
        run_id=args.run_id or f"smoke-{uuid.uuid4().hex[:12]}",
        invoice_id=args.invoice_id,
        mode=mode,
        secrets=tuple(v for k, v in env.items() if SECRET_NAME.search(k) and len(v) >= 6),
    )

    if args.confirm_azure_calls and not getattr(args, "phase1_foundry_only", False):
        report.add(
            "Configuration and authentication",
            "FAIL",
            "live execution requires --phase1-foundry-only; other workflow stages are separately gated",
        )
        return report

    configured, sql_settings = check_configuration(report, env, args)
    if not configured:
        return report  # stop before any Azure call

    if args.confirm_azure_calls:
        check_sql(report, env, sql_settings, deps)
        if report.stages["SQL connectivity (read-only)"][0] == "FAIL":
            return report  # required tables or access missing: stop before billable calls
        repository = load_azure_evidence(report, args, sql_settings, deps)
        report.add("Document Intelligence", "SKIPPED", "Phase 1 is Foundry-only")
        result = run_prebill(report, args, deps, repository)
        report.add(
            "MCP integration (tool registration only)",
            "SKIPPED",
            "Phase 1 does not invoke MCP workflows",
        )
        check_local_persistence(report, args, repository, result)
        return report
    else:
        report.add("SQL connectivity (read-only)", "SKIPPED", "dry run (add --confirm-azure-calls)")

    for name in (
        "Invoice evidence (Azure SQL)",
        "PO and shipment retrieval (Azure SQL)",
        "Acceptance-document retrieval (Azure SQL)",
        "Document Intelligence",
        "Foundry low-model call",
        "Foundry high-model call",
        "Pre-bill validation",
        "MCP integration (tool registration only)",
        "Result persistence (Azure SQL)",
        "Audit logging (Azure SQL)",
    ):
        report.add(name, "SKIPPED", "dry run (add --confirm-azure-calls)")
    report.add(
        "MCP integration (tool registration only)",
        "SKIPPED",
        "MCP verification is outside the Phase 1 Foundry test",
    )
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="One-invoice Azure integration test (validation only).")
    parser.add_argument("--invoice-id", required=True, help="Exactly one invoice id.")
    parser.add_argument("--run-id", help="Optional label; defaults to a unique smoke-<random> id.")
    parser.add_argument("--confirm-azure-calls", action="store_true", help="Allow real Azure calls (otherwise dry run).")
    parser.add_argument(
        "--phase1-foundry-only",
        action="store_true",
        help="Limit confirmed live execution to one Foundry pre-bill validation and SQL read-back.",
    )
    parser.add_argument("--certificate-pdf", help="One local acceptance-certificate PDF to send to Document Intelligence.")
    parser.add_argument("--max-pages", type=int, default=2, help="Refuse PDFs with more pages than this.")
    parser.add_argument("--data-dir", default=str(REPO_ROOT / "data_improved"), help="Synthetic dataset folder.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Import the real MCP SDK before backend/ (which holds a package named "mcp") joins sys.path.
    try:
        import mcp.server.fastmcp  # noqa: F401
    except ImportError:
        pass
    for path in (REPO_ROOT, BACKEND_DIR):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env", override=False)  # read-only; shell variables win
    report = run(args)
    print(report.render())
    return {"PASS": 0, "PARTIAL": 2, "FAIL": 1}[report.final]


if __name__ == "__main__":
    raise SystemExit(main())

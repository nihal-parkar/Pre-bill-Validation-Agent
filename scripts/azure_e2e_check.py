"""Azure-only readiness check. Read-only by default; every paid or sending step needs its own flag.

    python scripts/azure_e2e_check.py                     # config, Azure SQL, Blob, Graph token + mailbox read
    python scripts/azure_e2e_check.py --live-model        # + ONE tiny call (16 output tokens) to each Foundry deployment
    python scripts/azure_e2e_check.py --api-url https://<your-api>   # + health and read calls against the deployed API
    python scripts/azure_e2e_check.py --send-test-to someone@allowed-domain.com   # + ONE real Graph email

Prints PASS / FAIL / SKIP per stage and never prints keys, secrets, tokens or connection strings.
Exit code 0 only if no stage failed. SQLite is refused: this check is for the Azure setup.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "backend"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
except ImportError:  # optional
    pass

Result = tuple[str, str]  # (PASS | FAIL | SKIP, short message without secrets)
CORE_TABLES = ("customers", "purchase_orders", "invoices", "shipments", "acceptances", "payments", "validation_results")
LEARNING_TABLES = ("invoice_feedback", "invoice_model_predictions", "invoice_learning_features", "invoice_model_versions",
                   "invoice_token_usage", "invoice_training_datasets", "invoice_evaluation_results")
FOUNDRY_VARS = ("AZURE_AI_FOUNDRY_ENDPOINT", "AZURE_AI_FOUNDRY_KEY", "AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT", "AZURE_AI_FOUNDRY_LOW_DEPLOYMENT")
GRAPH_VARS = ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET", "GRAPH_MAILBOX", "GRAPH_ALLOWED_RECIPIENT_DOMAINS")


def missing(names: tuple[str, ...]) -> list[str]:
    return [n for n in names if not os.getenv(n)]


def check_config() -> Result:
    if (os.getenv("DATABASE_PROVIDER") or "sqlite").lower() not in ("sqlserver", "azure_sql", "mssql"):
        return "FAIL", "DATABASE_PROVIDER must be sqlserver (SQLite is for local development only)."
    need = [n for n in ("AZURE_SQL_SERVER", "AZURE_SQL_DATABASE") if not os.getenv(n)]
    if need:
        return "FAIL", "missing: " + ", ".join(need)
    if (os.getenv("BILLGUARD_EMAIL_PROVIDER") or os.getenv("EMAIL_PROVIDER") or "").lower() == "simulated":
        return "PASS", "Azure SQL configured (email provider is simulated: no real mail is sent)"
    return "PASS", "Azure SQL configured"


def check_sql() -> Result:
    from app.database.config import DatabaseSettings
    from app.database.connection import DatabaseConnectionFactory

    conn = DatabaseConnectionFactory(DatabaseSettings.from_environment()).connect()
    try:
        have = {r[0].lower() for r in conn.execute("SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA='dbo'").fetchall()}
        absent = [t for t in CORE_TABLES + LEARNING_TABLES if t not in have]
        if absent:
            return "FAIL", "tables missing (run python -m scripts.migrate): " + ", ".join(absent)
        count = conn.execute("SELECT COUNT(*) FROM dbo.invoices").fetchone()[0]
        return "PASS", f"all core and learning tables exist; invoices={count}"
    finally:
        conn.close()


def check_blob() -> Result:
    from azure.storage.blob import BlobServiceClient

    container = os.getenv("AZURE_STORAGE_CONTAINER", "acceptance-certificates")
    if os.getenv("AZURE_STORAGE_CONNECTION_STRING"):
        service = BlobServiceClient.from_connection_string(os.environ["AZURE_STORAGE_CONNECTION_STRING"])
    elif os.getenv("AZURE_STORAGE_ACCOUNT_URL"):
        from azure.identity import DefaultAzureCredential

        service = BlobServiceClient(os.environ["AZURE_STORAGE_ACCOUNT_URL"], credential=DefaultAzureCredential())
    else:
        return "SKIP", "set AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT_URL"
    names = [b.name for b in service.get_container_client(container).list_blobs(results_per_page=5)][:5]
    return "PASS", f"container '{container}' readable; sample blobs listed: {len(names)}"


def check_foundry_config() -> Result:
    gone = missing(FOUNDRY_VARS)
    return ("FAIL", "missing: " + ", ".join(gone)) if gone else ("PASS", "endpoint, key and both deployment names are set (no call made)")


def check_foundry_live() -> Result:
    gone = missing(FOUNDRY_VARS)
    if gone:
        return "SKIP", "missing: " + ", ".join(gone)
    from openai import OpenAI

    client = OpenAI(base_url=os.environ["AZURE_AI_FOUNDRY_ENDPOINT"], api_key=os.environ["AZURE_AI_FOUNDRY_KEY"], timeout=30)
    done = []
    for tier in ("LOW", "HIGH"):
        deployment = os.environ[f"AZURE_AI_FOUNDRY_{tier}_DEPLOYMENT"]
        reply = client.responses.create(model=deployment, input="Reply with the single word OK.", max_output_tokens=16)
        used = getattr(getattr(reply, "usage", None), "total_tokens", "?")
        done.append(f"{tier}='{deployment}' ok ({used} tokens)")
    return "PASS", "; ".join(done)


def _graph_token(httpx) -> str:
    authority = os.getenv("GRAPH_AUTHORITY_HOST", "https://login.microsoftonline.com").rstrip("/")
    response = httpx.post(f"{authority}/{os.environ['GRAPH_TENANT_ID']}/oauth2/v2.0/token", data={
        "grant_type": "client_credentials", "client_id": os.environ["GRAPH_CLIENT_ID"],
        "client_secret": os.environ["GRAPH_CLIENT_SECRET"], "scope": "https://graph.microsoft.com/.default"}, timeout=20)
    if response.status_code != 200:
        raise RuntimeError(f"token request refused (HTTP {response.status_code}); check tenant id, client id and secret")
    return response.json()["access_token"]


def check_graph(send_to: str | None) -> Result:
    gone = missing(GRAPH_VARS)
    if gone:
        return "FAIL", "missing: " + ", ".join(gone)
    import httpx

    token = _graph_token(httpx)
    headers = {"Authorization": f"Bearer {token}"}
    mailbox = os.environ["GRAPH_MAILBOX"]
    read = httpx.get(f"https://graph.microsoft.com/v1.0/users/{mailbox}/mailFolders/inbox?$select=id,displayName", headers=headers, timeout=20)
    if read.status_code == 403:
        return "FAIL", "token works but the app may not read this mailbox: grant Mail.Read (or Mail.ReadWrite) application permission with admin consent"
    if read.status_code != 200:
        return "FAIL", f"mailbox read refused (HTTP {read.status_code}); check GRAPH_MAILBOX"
    message = "token acquired; mailbox inbox readable"
    if send_to:
        allowed = [d.strip().lower() for d in os.environ["GRAPH_ALLOWED_RECIPIENT_DOMAINS"].split(",") if d.strip()]
        if send_to.rsplit("@", 1)[-1].lower() not in allowed:
            return "FAIL", "refusing to send: recipient domain is not in GRAPH_ALLOWED_RECIPIENT_DOMAINS"
        body = {"message": {"subject": "BillGuard Graph test (safe to ignore)", "body": {"contentType": "Text", "content": "Connectivity test from azure_e2e_check.py."},
                            "toRecipients": [{"emailAddress": {"address": send_to}}]}, "saveToSentItems": True}
        sent = httpx.post(f"https://graph.microsoft.com/v1.0/users/{mailbox}/sendMail", headers=headers, json=body, timeout=20)
        if sent.status_code != 202:
            return "FAIL", f"send refused (HTTP {sent.status_code}); the app needs Mail.Send application permission with admin consent"
        message += "; one test email accepted by Graph"
    return "PASS", message


def check_api(url: str) -> Result:
    import httpx

    base = url.rstrip("/")
    health = httpx.get(f"{base}/health", timeout=20)
    if health.status_code != 200:
        return "FAIL", f"/health returned HTTP {health.status_code}"
    key = os.getenv("BILLGUARD_AGENT_API_KEY")
    if not key:
        return "PASS", "/health ok (set BILLGUARD_AGENT_API_KEY to also test read calls)"
    headers = {"X-API-Key": key}
    invoices = httpx.get(f"{base}/api/v1/invoices?limit=1", headers=headers, timeout=20)
    learning = httpx.get(f"{base}/api/v1/learning/token-usage", headers=headers, timeout=20)
    if invoices.status_code != 200 or learning.status_code != 200:
        return "FAIL", f"read calls: invoices HTTP {invoices.status_code}, learning HTTP {learning.status_code}"
    return "PASS", "/health ok; invoice and learning read calls ok (agent key, read only)"


def run(stage: Callable[[], Result]) -> Result:
    try:
        return stage()
    except Exception as error:  # report the type only: messages can contain hostnames or identifiers
        return "FAIL", f"{type(error).__name__} (check network, firewall rules, permissions and credentials)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live-model", action="store_true", help="one tiny call to each Foundry deployment (small cost)")
    parser.add_argument("--api-url", help="deployed API base URL to test")
    parser.add_argument("--send-test-to", help="send ONE real email through Graph (domain must be allow-listed)")
    args = parser.parse_args(argv)
    stages: list[tuple[str, Callable[[], Result]]] = [("Configuration", check_config)]
    config_ok = run(check_config)[0] == "PASS"
    if config_ok:
        stages += [("Azure SQL", check_sql), ("Blob storage", check_blob)]
    stages += [("Foundry settings", check_foundry_config)]
    stages += [("Foundry models (live)", check_foundry_live)] if args.live_model else []
    stages += [("Microsoft Graph", lambda: check_graph(args.send_test_to))]
    stages += [("Deployed API", lambda: check_api(args.api_url))] if args.api_url else []
    failed = 0
    for name, stage in stages:
        status, message = run(stage)
        failed += status == "FAIL"
        print(f"[{status}] {name}: {message}")
    print("Result:", "ALL CHECKS PASSED" if not failed else f"{failed} check(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

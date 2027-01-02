# BillGuard MCP server

Top-level folder `mcp/` (intentionally **no `__init__.py`**, so it never shadows the PyPI `mcp` library). Wraps the FastAPI backend over HTTP; no direct DB access, no business logic.

Auth: uses only `BILLGUARD_AGENT_API_KEY` (read + write, never approve). Tools whose names contain approve/reject/release/send/deliver are refused. Set `MCP_ENABLE_WRITE_TOOLS=0` for read-only.

| Tool | Kind | Backend route |
|---|---|---|
| get_invoice, get_purchase_order, get_shipment, get_customer, get_payment_history | read | invoices / purchase-orders / customers / payments |
| get_overdue_invoices, get_collection_status | read | `/collections/...` |
| get_validation_results | read | `/prebill/invoices/{id}/review` |
| get_prediction_history | read | `/learning/predictions` (past predictions, routing, token estimate) |
| get_verified_cases | read | `/learning/verified-cases` (same-customer owner-verified cases, reference only) |
| validate_invoice | write (validation state) | `POST /invoices/{id}/validate` |
| save_collection_draft, run_collections_sweep | write (pending drafts only) | `/drafts`, `/collections/sweep` |
| process_customer_reply | write (classification/state) | `/replies/{id}/process` |

```powershell
pip install -r mcp\requirements.txt
$env:BILLGUARD_API_URL = "http://127.0.0.1:8000"
$env:BILLGUARD_AGENT_API_KEY = "<agent key set on the backend>"
python mcp\server.py          # stdio transport
```
Tests: `python -m pytest tests/integration/mcp`.

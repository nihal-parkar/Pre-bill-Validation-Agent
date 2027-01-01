# Audit and change report

## Completed (already working at start, preserved)
Synthetic datasets (`data_improved/`), FastAPI backend with SQLite/Azure SQL, API-key/Entra auth, LLM Pre-Bill validator, Collections draft/reply code, Document Intelligence module, 156 root + 78 backend tests.

## Partial / missing at start → now added
- Deterministic rules engine and collections analytics/classifier (LLM-only before).
- Collections, replies, approvals and dashboard APIs; owner login; agent principal that cannot approve.
- MCP server (6 tools → 12), Google ADK agents, orchestration, Azure Foundry integration.
- Full React frontend (was absent), evaluation scripts and report, docs.

## Duplicates removed
Root `app/` and `backend/document_intelligence` (copies); stray `__pycache__`; `tests/collections/__init__.py` (shadowed stdlib `collections`).

## Integration problems fixed
- `backend/mcp` shadowed the `mcp` library → MCP moved to top-level `mcp/` without `__init__.py`.
- Flaky Entra refetch-cooldown test (monotonic clock bug in `auth/entra.py`).
- Draft status naming (`pending_approval` store vs `pending` API) mapped in the service layer.
- Duplicate invoices double-counted against PO quantity in the rules engine (false flags 5.1% → 1.1%).

## Known limitations
- Real Azure Foundry / ADK model calls are **not tested** (no credentials here).
- Evaluation is in-sample (rules were developed against the same synthetic data); see `reports/evaluation_report.md`. LLM-path accuracy and cost are not measured.
- 4 residual false flags (`quantity_overbilled` on INV-0016/0078/0146/0200).

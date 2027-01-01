# BillGuard AI architecture

```
 React frontend ──HTTPS/JSON (owner session token)──▶ FastAPI backend ──▶ SQLite / Azure SQL + data_improved CSVs
                                                          ▲   ▲
        Google ADK agents ──stdio──▶ MCP server (mcp/) ───┘   │  (agent API key: read + write drafts, never approve)
        agents/adk  ──▶ agents/orchestration (workflow state) │
        deterministic engines: agents/prebill/rules_engine.py, agents/collections/{analytics,rules_classifier}.py
        optional LLM path: Azure AI Foundry (integrations/azure_foundry) via LiteLLM / existing llm clients
```

## Components
| Folder | Role |
|---|---|
| `backend/` | FastAPI app: invoices, validation, collections, drafts, replies, approvals, audit. Owns persistence and **all approval decisions**. |
| `agents/prebill`, `agents/collections` | Business logic. Rules engine / analytics compute every number deterministically; LLM code is an optional second path. |
| `agents/adk` | Google ADK agents (`prebill_agent`, `collections_agent`, `root_agent`) whose tools come from the MCP server. |
| `agents/orchestration` | Workflows (pre_bill, collections, customer_reply), routing, JSON state, error handling. Every workflow ends at `awaiting_owner_approval`. |
| `mcp/` | Standalone MCP server (top-level, no `__init__.py` so it cannot shadow the `mcp` library). Wraps backend HTTP routes; uses only the agent key. Tool names containing approve/reject/release/send are refused by design. |
| `integrations/azure_foundry` | External platform integration only: model/deployment config, provider adapter, tracing, evaluation check. |
| `document_intelligence` | Acceptance-certificate extraction (Azure Document Intelligence, optional). |
| `frontend/` | React UI. |

## Safety enforcement (where each rule lives)
1. No release without human approval: `POST /invoices/{id}/approvals` needs the *approve* capability; the agent principal does not have it (tested: 403).
2. No automatic customer messages: drafts are saved `pending`; approve and simulate-send are separate owner actions; recipients are test inboxes.
3. Agents are read-only except draft/validation-state writes (`mcp/auth.py`, backend roles).
4. Money/ageing/DSO come from Python (`rules_engine.py`, `analytics.py`), never from an LLM.
5. Missing documents and low confidence → `HOLD`/`NEEDS_REVIEW`.
6. Audit events record actor, previous/new status, approval reference.
7. No secrets in the frontend: it only receives an HMAC-signed, expiring owner token.

## Data flow examples
- **Pre-bill:** backend seeds invoices → rules engine validates → status `passed/flagged/held/needs_review` → owner approves release in UI → `released_invoices`.
- **Collections sweep:** analytics ranks accounts → pending drafts created (once per step) → owner approves → simulated send to test inbox.
- **Reply:** classify reply → disputes trigger Pre-Bill recheck; "already paid" is verified against payment records.

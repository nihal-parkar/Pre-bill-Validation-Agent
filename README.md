# BillGuard AI

Order-to-cash control: **Pre-Bill validation** (catch invoice defects before billing) and **Collections** (ageing, DSO, risk-ranked follow-ups, customer-reply handling) with a human-approval workflow. All data is synthetic.

**Safety model:** agents prepare and recommend; only the signed-in owner can release an invoice or approve and send a message. Money maths is plain Python (Decimal), never an LLM. Missing documents and uncertain results go to human review. Every important action is audit-logged. No secrets reach the browser. Email is **simulated by default**; real sending exists only as an optional, unverified Microsoft Graph provider.

## 1. Project overview
| Area | What it does | Status |
|---|---|---|
| Pre-Bill | Deterministic rules engine (`agents/prebill/rules_engine.py`); optional LLM path with Python verification | Implemented, tested |
| Collections | Ageing, DSO, risk, sweep creating *pending* drafts, reply classification (rules; optional LLM) | Implemented, tested |
| Approval workflow | Owner approves/rejects invoices and message drafts; enforced in the backend | Implemented, tested |
| Simple + Frontier model routing | Central config + router + fallback (`integrations/azure_foundry/`) | Implemented; **tested with fakes only, no live model call made** |
| MCP server | 10 read tools + 4 write tools, no approve/send tool | Implemented, tested |
| Document Intelligence + cache | Extraction service with SHA-256 SQLite cache | Implemented; **mocked Azure only** (live tests skipped) |
| Azure SQL | T-SQL migrations, dialect layer, import script | Implemented; **never run against a real server** |
| Microsoft Graph email | Optional provider | Implemented; **mocked HTTP only** |
| Docker / compose | Dockerfiles, compose, nginx | Written; **never built** (no Docker daemon available) |

## 2. Architecture
See `docs/architecture/implemented_architecture.md` (what actually runs) and `docs/security.md` (protections and limits). In short: React UI -> FastAPI backend (auth, repository, audit) -> deterministic engines. Agents (Google ADK, MCP, orchestration) call the backend over HTTP with a restricted agent key that cannot approve. Models, when configured, only propose JSON that Python verifies.

## 3. Folder structure
```
backend/                FastAPI app, persistence (SQLite + Azure SQL), auth, approvals, audit, email providers
backend/app/database/   config, connection, dialect (T-SQL adapter), migrations/ (SQLite) and migrations/sqlserver/ (T-SQL)
agents/prebill/         Pre-Bill rules engine + LLM path
agents/collections/     analytics, drafts, reply classification, LLM client (get_client -> model router)
agents/guardrails.py    untrusted-text detection/sanitising shared by all agents
agents/adk/             Google ADK agents; agents/orchestration/ workflows, routing, state, errors
mcp/                    MCP server + tools (top-level folder, deliberately not a package)
integrations/azure_foundry/  model_config.py, model_router.py, provider_adapter.py, tracing.py
document_intelligence/  extraction service, cache.py, upload_validation.py
frontend/               React + Vite + TypeScript + Tailwind UI
data_improved/          synthetic CSV datasets (runtime/ = local DB, gitignored)
scripts/                evaluate_*, check_azure_sql_connection.py, init_azure_sql.py, import_csv_to_azure_sql.py
deploy/ Dockerfile docker-compose.yml frontend/Dockerfile   (unverified, see section 17)
tests/{unit,integration,agent_evaluation}   docs/   reports/
```

## 4. Setup (Windows PowerShell; Python 3.12, Node 20+)
```powershell
python -m venv .venv ; .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt            # backend + tests
python -m pip install -r requirements-ai.txt         # only for MCP / ADK agents
python -m pip install -r requirements-azure.txt      # only for Key Vault support
python -m pip install -r document_intelligence/requirements.txt   # only for the DI service
Copy-Item .env.example .env                          # then edit placeholder values
cd frontend ; npm install ; cd ..
```

## 5. Environment configuration
`.env.example` documents every variable, grouped as required / optional / dev / production / model / DI / Graph / auth / database / MCP. Real environment variables override `.env`. Set `BILLGUARD_ENV=production` to make the backend refuse placeholder or missing secrets.

## 6. Database initialisation
SQLite (default): created automatically on first start; migrations 001-003 run once, extra indexes are applied idempotently, synthetic data is seeded from `data_improved/`.
Azure SQL: see `docs/azure_sql_migration.md`:
```powershell
$env:DATABASE_PROVIDER="sqlserver"; $env:AZURE_SQL_SERVER="<server>.database.windows.net"; $env:AZURE_SQL_DATABASE="<db>"
$env:AZURE_SQL_AUTHENTICATION="active_directory_default"
python scripts/check_azure_sql_connection.py ; python scripts/init_azure_sql.py
python scripts/import_csv_to_azure_sql.py --dry-run ; python scripts/import_csv_to_azure_sql.py
```

## 7. Run the backend
```powershell
$env:BILLGUARD_API_KEY="admin-key"; $env:BILLGUARD_AGENT_API_KEY="agent-key"
$env:OWNER_PASSWORD="demo-owner-pass"; $env:APPROVAL_OWNER_EMAIL="owner@example.test"
$sessionKey = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($sessionKey)
$env:BILLGUARD_SESSION_SECRET = [Convert]::ToBase64String($sessionKey)
$rng.Dispose()
python -m uvicorn --app-dir backend app.main:app --port 8000
```
For sessions that should survive a backend restart, store a stable random `BILLGUARD_SESSION_SECRET` in the ignored project-root `.env` instead of generating one for each shell.
Health: `/api/v1/health` (liveness), `/api/v1/health/ready` (database), `/api/v1/metrics` (measured per-route latency, needs a key).

## 8. Run the frontend
`cd frontend ; npm run dev` -> http://localhost:5173, sign in as `owner@example.test` with your `OWNER_PASSWORD` (or "Use demo data" with no backend). The frontend holds no secrets and does no business validation.

## 9. Run MCP
`$env:BILLGUARD_API_URL="http://127.0.0.1:8000"; $env:BILLGUARD_AGENT_API_KEY="agent-key"; python mcp\server.py`. `MCP_ENABLE_WRITE_TOOLS=0` gives the 10 read-only tools. The `validate_invoice` write tool defaults to deterministic rules; explicitly pass `engine="llm"` to use the configured Foundry routing. LLM validation results include deployment metadata. Collections sweeps can be restricted with customer IDs, which also scope the invoice and payment queries. No tool can approve, reject, release or send; the agent key has no APPROVE capability in the backend either. Each call logs tool, latency in ms and a correlation id; GET calls retry transient failures, writes are never auto-retried.

## 10. Configure ADK
`agents/adk/README.md`. ADK binds one model per agent: agents use the Simple tier by default; `SessionManager` retries once on the Frontier tier if the Simple model fails (only when `FRONTIER_MODEL_*` is configured). Ambiguous requests get a clarification question instead of starting an agent.

## 11. Configure Azure AI Foundry
Fill `SIMPLE_MODEL_*` / `FRONTIER_MODEL_*` with your own endpoint, key, deployment and API version (no names are assumed). Older `AZURE_AI_FOUNDRY_*` and `LLM_*` variables still work for the Simple tier. Check: `python -m integrations.azure_foundry.evaluation --check` (exit 2 = not configured). **No live model call has been made by the authors; run it yourself before relying on it.**

## 12. Simple vs Frontier routing
`ModelRouter.complete_json(system, user, purpose=...)` maps the call's purpose/task to a tier: reply classification, summaries, routine drafts, standard queries -> Simple; disputes, conflicting evidence, contract interpretation, complex explanations, anything marked high complexity/risk, and unknown tasks -> Frontier. Transient errors are retried on the same tier (`MODEL_MAX_RETRIES`); a failed Simple call falls back to Frontier if `MODEL_FALLBACK_TO_FRONTIER`; if every eligible tier fails it raises `ModelRouterError`, which callers convert to "needs human review". Each attempt logs tier, task, agent, duration, tokens, estimated cost (only if prices are configured) and fallback events; prompts and keys are never logged. Neither tier can approve, reject, release or send; outputs are schema-validated and Python-verified.
Pre-Bill LLM cost: `PREBILL_LLM_VERIFICATION=double_call` (default, original: two calls must agree) or `adaptive` (one call, cross-checked against the rules engine's decision and variance codes plus numeric verification; on disagreement one escalation to Frontier, then human review). Adaptive has been unit-tested with fakes only; its accuracy against a real model is unmeasured, so it is **not** the default.

## 13. Document Intelligence caching
`document_intelligence/cache.py`: PDF -> validate (type, size, structure, active-content markers) -> SHA-256 -> lookup `(sha256, model, extractor_version)` in SQLite table `document_extractions` -> hit: reuse saved OCR lines; miss: call Azure, store only successful results. Field extraction and all business validation run again each time, so they use the latest data. Failed/unreadable results are never cached; concurrent duplicates make one Azure call per process (unique constraint covers multiple processes). Metrics at `GET /documents/cache-stats` (hits, misses, Azure calls, failures, seconds saved). The backend does not yet upload PDFs to this service.

## 14. Optional Microsoft Graph setup
`docs/email_graph.md`. Default is `EMAIL_PROVIDER=simulated`. Graph sends only through `POST /api/v1/drafts/{id}/send` after owner approval and only to `GRAPH_ALLOWED_RECIPIENT_DOMAINS`. Unverified until you run the manual test.

## 15. Human approval workflow
Pre-Bill result PASS/FLAG -> owner approves release (only a `passed` review can be released; HOLD/NEEDS_REVIEW must be resolved first). Collections sweep -> *pending* drafts -> owner approves -> owner sends (`simulate-send`, or `send` via the configured provider). A repeat sweep never duplicates a pending **or approved-but-unsent** draft. Enforced in `Repository.approve_invoice` / `DraftStore`, and by capability checks on the endpoints; the UI only adds confirmation dialogs.

## 16. Test execution
```powershell
python -m pytest -q                                # backend, agents, MCP, ADK, orchestration, integration
python -m compileall -q backend agents integrations mcp scripts document_intelligence
cd frontend ; npm run typecheck ; npm test ; npm run build
python -m pip check
$env:RUN_AZURE_INTEGRATION_TESTS="1"               # opt-in, billable, needs real Azure DI + Blob (2 tests otherwise skipped)
```
Results of the final run are in `reports/final_test_report.md`.

## 17. Deployment
`docker compose up --build` (needs `.env` with real secrets; `BILLGUARD_ENV=production` is set in the image). Backend image runs as a non-root user with a health check on `/api/v1/health/ready`, a `/data` volume for SQLite and graceful shutdown; nginx serves the built frontend and proxies `/api`. **These files were never built or run** (no Docker daemon in the build environment). For Azure: create resources yourself (SQL, Foundry, Key Vault, App Service/Container Apps), set variables from `.env.example`, grant the managed identity `db_datareader/db_datawriter/db_ddladmin`. No resource names are assumed.

## 18. Known limitations
- No live Azure SQL, Foundry, Document Intelligence, Graph, Entra, Key Vault or Docker verification (see `reports/pending_configuration.md`).
- The SQL Server dialect layer is a translator for the SQL the project uses; it is the least-proven part.
- Prompt-injection defence is structural (schema validation, Python verification, human approval) plus a heuristic tripwire; it is not proof of immunity (`docs/security.md`).
- Release to the business system is mocked (`delivery: mock_business_system`).
- SQLite deployments should run a single backend process.
- Evaluation figures are in-sample on synthetic data; LLM-path accuracy and cost are unmeasured.
- Metrics are per process and reset on restart; no distributed tracing backend.

## Feedback and learning loop

Owners can give feedback on validation results; BillGuard proposes improvements that only a signed-in owner can approve. See [docs/feedback_learning.md](docs/feedback_learning.md).

## Quality, cost benchmarks and Azure deployment

- [docs/quality_and_benchmarks.md](docs/quality_and_benchmarks.md): coverage, accuracy and token-cost reports and how to reproduce them.
- [docs/deployment.md](docs/deployment.md): Azure Container Apps deployment, CI/CD, checklist and rollback.
- The product name is configurable: set `VITE_PRODUCT_NAME` in `frontend/.env`.

## Continuous learning and token optimisation

Owner-verified answers feed same-customer history, offline datasets and a model registry with owner-only promotion and rollback. No agent can create a label, approve, release or send, and nothing trains or deploys a model automatically. See [docs/continuous_learning.md](docs/continuous_learning.md) and `docs/PROJECT_STRUCTURE.md`.

# Change report
| Feature | Previous status | Updated status | Files changed |
|---|---|---|---|
| Simple + Frontier models | Single LLM client | Config, router, fallback, logging; ADK Frontier fallback (fakes-tested) | integrations/azure_foundry/{model_config,model_router,provider_adapter,tracing}.py, agents/collections/llm_client.py, agents/adk/{agent_config,session_manager}.py |
| Pre-Bill LLM cost | 2 calls always | `double_call` default; opt-in `adaptive` | agents/prebill/{llm_agent,validators}.py |
| Document Intelligence cache | None | SHA-256 SQLite cache, upload validation, stats | document_intelligence/{cache,upload_validation,extraction,api}.py |
| Azure SQL / T-SQL | Not supported | Dialect layer, 4 T-SQL migrations, init/check/import scripts (unverified live) | backend/app/database/*, migrations/sqlserver/*, repository.py, draft_store.py, payment_tracker.py, scripts/* |
| Guardrails | Partial | Shared guardrails module, injection holds, UNVERIFIED labelling, adversarial tests | agents/guardrails.py, reply_classifier.py, llm_agent.py, tests/unit/guardrails |
| Collections | Approved-unsent drafts could be duplicated | Fixed; send endpoint; dispute pause tested | collections_service.py, api_extra.py |
| Email | Simulated only | Provider abstraction + optional Graph (mocked) | services/email_provider.py |
| MCP | Basic | ID validation, GET retries, correlation/latency, write capability checks | mcp/* |
| Orchestration | Keyword router | Weighted routing + clarification, state machine, timeout, dedupe | agents/orchestration/* |
| Security/monitoring | Basic | Headers, CORS allow-list, production checks, Key Vault, health/ready, metrics | backend/app/{observability,security_checks,keyvault,main,config}.py |
| Deployment | None | Dockerfiles, compose, nginx (unbuilt) | Dockerfile, frontend/Dockerfile, deploy/, docker-compose.yml, requirements-azure.txt |
| Docs | Short README | 18-section README, security, Graph, architecture, Azure SQL | README.md, docs/*, .env.example |
| Frontend | Confirm dialogs, error/empty states already present | Unchanged | — |

# BillGuard AI: project structure

```
BillGuard-AI/
├── README.md                    Start here: setup, run, test, deploy
├── .env.example                 Every setting with placeholders (copy to .env; never commit .env)
├── requirements*.txt            Python dependencies (core, ai, azure, stage 2) + requirements.lock.txt
├── pytest.ini, .coveragerc      Test and coverage settings
├── agents/                      Decision logic
│   ├── prebill/                 Rules engine, LLM validator, orchestrator
│   ├── collections/             Collections drafts and replies
│   ├── adk/                     Google ADK root and sub agents (talk to the backend only through MCP)
│   ├── guardrail_rag/, invoice_evidence_rag/   Retrieval for policy and invoice evidence
│   └── guardrails.py            Prompt-injection scan of untrusted text
├── backend/app/                 FastAPI service
│   ├── main.py                  App, auth wiring, routes
│   ├── api_feedback.py, api_quality.py, api_learning.py   Owner feedback, quality, continuous learning
│   ├── services/                Repository, orchestrator, feedback_learning
│   │   └── learning/            Predictions, verified feedback, retrieval, datasets, evaluation, model registry
│   └── database/migrations/     SQLite 001-005 and sqlserver/ 001-006 (additive only)
├── integrations/azure_foundry/  Model client, tier router, pricing, usage log and reports
├── mcp/                         MCP server: 14 tools (10 read, 4 write; none can approve or send)
├── document_intelligence/       Optional Azure Document Intelligence extraction and cache
├── frontend/                    React + TypeScript + Vite web app (src/pages, src/components, src/test)
├── config/                      llm_pricing.json, quality_gate.json
├── data/, data_improved/        Sample datasets (synthetic)
├── scripts/                     migrate, benchmarks, evaluation and coverage reports
├── tests/                       unit/, integration/ (pytest) and backend/tests (legacy unittest layout)
├── reports/                     Generated benchmark, evaluation and quality reports
├── deploy/                      Dockerfiles, nginx, Bicep (Azure Container Apps)
├── .github/workflows/           ci.yml and deploy.yml (deploy needs manual approval)
└── docs/                        Guides: continuous_learning, feedback_learning, deployment, security, architecture...
```

Not included on purpose: `.env` files, API keys, `.git`, `.venv`, `node_modules`, caches, databases and generated datasets.

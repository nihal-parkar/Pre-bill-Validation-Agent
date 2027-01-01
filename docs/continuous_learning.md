# Continuous learning, verified feedback and token optimisation

This page explains how BillGuard improves from the owner's confirmed answers **without** letting any model or agent
decide anything on its own. Everything here is optional, runs on this machine, and makes **no Azure or model call**.

## The flow

```mermaid
flowchart LR
  A[Invoice] --> B[Deterministic rules<br/>agents/prebill/rules_engine.py]
  B -->|clean| C[Prediction stored<br/>no model call]
  B -->|needs review| D{Router<br/>SignalRouter}
  D -->|simple| E[gpt-4.1-nano]
  D -->|high-risk| F[gpt-6-luna]
  H[(Verified cases<br/>same customer only)] -.small context.-> E
  H -.small context.-> F
  E --> G[Code re-checks the maths]
  F --> G
  C --> I[Owner review]
  G --> I
  I -->|agree / correct| J[(invoice_feedback<br/>owner_verified)]
  J --> H
  J --> K[Dataset build<br/>human only]
  K --> L[Offline evaluation]
  L --> M{Owner promotes?}
  M -->|yes| N[Model registry<br/>rollback possible]
```

A model answer never overrides the code's arithmetic checks (`test_history_cannot_override_the_deterministic_check_of_the_current_invoice`).

## The four mechanisms

| | What it does | Where | Active by default |
|---|---|---|---|
| A. Rule suggestions | Lists rules the owner corrected again and again. **Suggest only**: nothing is edited or switched on. | `services/learning/rule_suggestions.py`, `GET /api/v1/learning/rule-suggestions` | Read-only report |
| B. Historical retrieval | Adds up to 3 short owner-verified cases of the **same customer** to the model input, labelled `supporting_reference_only`. | `services/learning/retrieval.py`, hook in `agents/prebill/llm_agent.py` | **Off** (`LEARNING_RAG_ENABLED=1` to turn on) |
| C. Offline dataset | Builds versioned, anonymised, leak-free train/validation/test files from verified labels only. **No training is started.** | `services/learning/dataset.py`, `models.py`, `finetune.py` | Human triggered |
| D. Routing | Existing tier router: simple cases to `gpt-4.1-nano`, high-risk to `gpt-6-luna`. Rules clear clean invoices with no model call. | `integrations/azure_foundry/router.py` | Existing behaviour |

### Fine-tuning: what is and is not claimed
`GET /api/v1/learning/fine-tuning-status?base_model=...` answers from documentation, never from an assumption.
`gpt-4.1-nano` is documented as fine-tunable (limited regions); `gpt-6-luna` has no documented fine-tuning support.
Neither is treated as available for **your** resource until a human lists it in `FOUNDRY_FINETUNE_VERIFIED_MODELS`.
BillGuard only prepares datasets and compares models; it contains no code that starts a training job or deploys a model.

## Safety rules (each is enforced in code and covered by a test)

1. Labels come only from `LearningStore.record_owner_feedback`, which refuses agent identities. Agent and admin API keys get HTTP 403.
2. Feedback never approves or releases an invoice.
3. Retrieval is same-customer and `owner_verified` only; the invoice itself is excluded; notes that look like prompt injection are dropped.
4. Datasets, model registration, promotion, rejection and rollback need a signed-in human owner. Promotion also needs a test-split evaluation, enough samples and a false-acceptance rate within the limit and no worse than the active model.
5. Customer ids in datasets are salted hashes (`LEARNING_DATASET_SALT`, 16+ characters). Rows with identical features are kept in one split, a leakage check runs, and a split with too few examples is refused.
6. Every step writes an audit entry. Migrations only add tables (nothing is dropped or altered). A failing learning step is logged by type and never changes the validation result.

## Database (additive migrations)

SQLite `005_continuous_learning.sql`, Azure SQL `sqlserver/006_continuous_learning.sql` (generated from the SQLite file, guarded by `IF OBJECT_ID ... IS NULL`; **not yet run against a live Azure SQL database**).
Tables: `invoice_feedback`, `invoice_model_predictions`, `invoice_learning_features`, `invoice_model_versions`, `invoice_token_usage`, `invoice_training_datasets`, `invoice_evaluation_results`.

## API (`/api/v1/learning`)

| Route | Who |
|---|---|
| `POST /invoice-feedback`, `POST /invoice-feedback/{id}/revoke` | signed-in owner only |
| `POST /datasets`, `POST /models`, `POST /models/{id}/promote`, `/reject`, `POST /models/rollback` | signed-in owner only |
| `POST /models/{id}/evaluate` | any key with write access (local calculation only) |
| `GET /predictions`, `/verified-cases`, `/token-usage`, `/metrics`, `/rule-suggestions`, `/datasets`, `/models`, `/fine-tuning-status` | any authenticated reader |

Errors: 404 not found, 409 duplicate or wrong state, 403 not allowed, 422 invalid input, 503 database trouble (generic message, no internals).

## MCP and Google ADK

The MCP server now has 14 tools (10 read, 4 write). Two **read-only** tools were added: `get_prediction_history` and `get_verified_cases`.
No tool can create or change a label, approve, reject, release or send (tests: `tests/integration/mcp`). The ADK agents
(`agents/adk/`) keep their own tool allow-lists; the Pre-Bill agent is unchanged, so ADK behaviour did not change. To let an
ADK agent read history, add the two tool names to `PREBILL_TOOLS` in `agents/adk/agent_config.py`.

## Tokens and cost

Every recorded model call stores input, cached and output tokens, deployment and latency, and a cost **estimate** from
`config/llm_pricing.json` (cost is empty, not zero, when no verified price exists). `GET /token-usage` labels the totals `estimated`.
`LearningStore.find_cached_prediction` can find an earlier prediction by exact evidence hash plus rule/prompt version. It is **not yet used to skip model calls**; wiring it in is a follow-up, so no savings from it are claimed.

Measured offline with `python scripts/benchmark_learning_context.py` (estimated at ~4 characters per token; no model call):

| History cases added | Mean input tokens | Added |
|---|---|---|
| 0 | 536.5 | 0 |
| 1 | 610.5 | +74 |
| 3 | 742.5 | +206 |

On the 60 sample invoices the rules cleared 55 with no model call. These are sample-data figures, not production savings.
Accuracy against owner-verified labels cannot be reported yet because no real owner labels exist; `GET /metrics` will compute it once they do.

## PowerShell: try it locally (no Azure needed)

```powershell
$env:LEARNING_DATASET_SALT = "replace-with-16-or-more-random-characters"
python -m uvicorn app.main:app --app-dir backend --port 8000
# Sign in as the owner in the web app, open an invoice's Pre-Bill review and use "Verify this result".
python scripts\benchmark_learning_context.py
python -m pytest tests\unit\backend\test_continuous_learning.py tests\unit\backend\test_learning_integration.py tests\integration\backend\test_learning_api.py -q
```

## Safe Azure rollout
1. Back up the database. Run `python -m scripts.migrate` against a **test** database first (the SQL Server file is untested live).
2. Deploy with `LEARNING_RECORD_PREDICTIONS=1`, `LEARNING_RAG_ENABLED=0`. Collect owner verifications for a few weeks.
3. Review `/metrics` and `/rule-suggestions`. Turn on `LEARNING_RAG_ENABLED=1` for one environment and compare cost and review rate.
4. Only then consider fine-tuning, after confirming support for your resource and getting written approval for the cost.

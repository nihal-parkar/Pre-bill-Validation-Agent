# Implemented architecture (what actually runs)

```
React UI --HTTP--> FastAPI backend --> Repository (SQLite | Azure SQL via dialect.py) --> audit_events
                      |  \--> Pre-Bill rules engine, Collections analytics (deterministic Python)
                      |  \--> email provider (simulated | graph), only after owner approval
Agents: ADK / orchestration / MCP --HTTP with agent key (read+write, no approve)--> backend
Models (optional): ModelRouter -> Simple | Frontier  (JSON only, validated, never privileged)
Document Intelligence service: validate PDF -> SHA-256 -> SQLite cache -> Azure DI (miss only)
```
* **Pre-Bill workflow**: get invoice -> deterministic validation -> read results -> stop at `awaiting_owner_approval`.
* **Collections workflow**: overdue -> sweep creates pending drafts (duplicates blocked) -> owner approves/sends.
* **Customer reply workflow**: classify (rules; LLM optional) -> verify payment / record promise / open dispute (hand-off to Pre-Bill recheck, recorded) -> any message is a pending draft.
* Routing (`agents/orchestration/routing.py`) scores keyword evidence per workflow; similar scores return "ask the user" instead of running an agent. Workflow states: `running -> awaiting_owner_approval | needs_human_review` (other moves raise `InvalidTransition`); identical running workflows are not started twice; whole-workflow timeout; durations are measured.
* Observability: correlation id per request/workflow/MCP call, per-route latency (`/api/v1/metrics`), model events, MCP tool latency, DI cache stats, DB failure counter. Per process; no tracing backend.
Items still mocked: release to the business system, simulated email by default, all Azure integrations unverified live.

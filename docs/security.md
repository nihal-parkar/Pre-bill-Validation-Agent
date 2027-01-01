# Security and guardrails: implemented protections and known limitations

Passing tests shows specific known cases are handled. It does **not** prove protection against prompt injection or other attacks.

## Implemented (with the file that does it)
| Protection | Where | Notes |
|---|---|---|
| Human approval only by owner | `Repository.approve_invoice`, `DraftStore._decide`, `_approval_owner`, `require_capability(APPROVE)` | Owner decisions require a signed-in human. API keys and application principals cannot impersonate the owner; atomic guarded UPDATE; one approval per invoice (unique index) |
| MCP cannot approve/send | `mcp/auth.py`, tool list tests | Forbidden tool-name words; write tools only create pending drafts / review state |
| Untrusted text separation | `agents/guardrails.py`, prompts in `llm_agent.py`, `reply_classifier.py` | NFKC + control/zero-width removal, truncation, delimiter wrapping |
| Injection tripwire | `scan_record` used by Pre-Bill LLM path (holds before any model call), reply classifier (forces human review even if the model "obeys"), rules-based reply view, DI extraction (`instruction_like_text` issue) | Heuristic patterns: can be evaded |
| Retrieved context separation | `agents/guardrail_rag/`, `agents/invoice_evidence_rag/`, `agents/prebill/llm_agent.py` | Guardrails and evidence are separate untrusted prompt data; invoice evidence index requires an injected provider and is not production-enabled without configuration |
| Output validation | Pydantic strict models (`LLMAnswer`, `ReplyClassification`), `validators.independently_verify`, identity checks on replies, confidence thresholds | Failed verification -> flagged, figures labelled UNVERIFIED |
| Deterministic money | Decimal in rules engine / validators | Models never set totals or decisions |
| Collections | dispute pauses reminders; duplicate pending/approved drafts blocked (409); payment verified against records; low confidence -> review | Nothing is sent automatically |
| Upload validation | `document_intelligence/upload_validation.py` | Extension, size, `%PDF-`, `%%EOF`, active-content markers (/JavaScript, /Launch, ...); not a malware scanner |
| API hardening | `observability.py`, `main.py` | Correlation ids, explicit CORS allow-list (no `*`), nosniff/DENY/no-referrer, `no-store`, generic 500/503 bodies |
| Secrets | `keyvault.py` (optional), `security_checks.py` | Production refuses missing/placeholder/short secrets; logs redact keys/tokens (`tracing.redact`), router logs contain no prompts |
| Sessions | `auth/session.py` | HMAC signed, expiry enforced (tested), constant-time compare |
| SQL injection | Parameterised queries everywhere; identifiers validated in MCP (`clean_id`) | SQL Server path uses the same parameters |
| Audit | `audit_events` for approvals, sweeps, sends, failures | Email provider results are recorded in audit detail |

## Known limitations
- Prompt injection cannot be fully prevented; the design limits damage (no privileged tool exists for a model to misuse) instead of trusting detection.
- Injection patterns are English-centric and regex-based.
- The rules-based reply classifier and Pre-Bill rules engine are unaffected by injection by construction, but the optional LLM paths are only as safe as their validators.
- Session tokens are bearer tokens without server-side revocation.
- API-key auth is a simple shared-secret model; use Entra mode for real deployments (not verified against a live tenant here).
- Authentication and owner-action denials are emitted as sanitized application log events; they are not persisted to the business `audit_events` table.
- No rate limiting, WAF, or malware scanning is included.
- `/api/v1/metrics` and logs are per process.

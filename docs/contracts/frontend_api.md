# BillGuard API contract v1 (UI, MCP and ADK consume this)

Base URL: `http://127.0.0.1:8000`. All routes below are under `/api/v1`.
Money is a **string** with 2 decimals (e.g. `"33510.40"`), dates are ISO `YYYY-MM-DD`,
timestamps ISO-8601 UTC. Errors: `{"error":{"code","message"}}`.
Existing routes (customers, purchase-orders, invoices, payments, collections, approvals,
audit, `/invoices/{id}/validate`, `/invoices/{id}/validation`, `/invoices/{id}/approvals`)
are unchanged. This file lists the **added** routes.

## Authentication and roles (important safety design)

| Credential | Header | Principal | Capabilities |
|---|---|---|---|
| `BILLGUARD_API_KEY` | `X-API-Key` | dev/admin (existing) | read and write; owner actions require a signed-in human session |
| `BILLGUARD_AGENT_API_KEY` | `X-API-Key` | `agent` (used by MCP + ADK) | read, write  — **never approve** |
| Owner session token | `Authorization: Bearer <token>` | human owner | read, write, approve |

The owner obtains a token with `POST /auth/login`. The browser stores only this
short-lived token (never an API key). Only the owner token (or admin key) may call any
`approve`/`reject` route; the agent key gets `403`.

- `POST /auth/login` body `{"email","password"}` → `{"token","owner_email","expires_at"}`;
  `401` on bad credentials; `503` if owner login is disabled or either
  `OWNER_PASSWORD` or `BILLGUARD_SESSION_SECRET` is not configured.
- `GET /me` (existing) → `{kind, identity, capabilities[...]}`.

## Dashboard
`GET /dashboard/summary` (read) →
```
{ "as_of_date": "2026-05-10",
  "data_source": "live",                       // always "live": computed by backend from DB/CSV
  "invoices": {"total":int,"passed":int,"flagged":int,"held":int,"needs_review":int,"pending":int,"released":int},
  "pending_approvals": {"invoices":int,"drafts":int},
  "receivables": {"total_outstanding":"…","overdue_amount":"…","dso_days":"…","open_invoices":int,"overdue_invoices":int},
  "ageing": [{"bucket":"current|1-30|31-60|61-90|90+","amount":"…","invoices":int}],
  "high_risk_customers": [{"customer_id","customer_name","risk_score":int,"total_outstanding":"…"}],
  "collection_performance": {"collected_last_30d":"…","payments_last_30d":int,"on_time_rate":0.0,"promises_open":int,"drafts_pending":int},
  "recent_activity": [{"timestamp","actor","action","entity_type","entity_id"}],
  "alerts": [{"severity":"high|medium|low","title","detail","entity_type","entity_id"}] }
```

## Pre-Bill
Decision vocabulary (UI shows these labels): `PASS`, `FLAG`, `HOLD`, `NEEDS_REVIEW`.
Stored review `status`: `pending|passed|flagged|held|needs_review|released|rejected`.

- `GET /prebill/invoices?status=&q=&limit=&offset=` (read) → `{items:[{invoice_id,invoice_number,customer_id,customer_name,po_number,amount,currency,status,decision,severity,validated_at|null,invoice_date,due_date}],count}`
- `POST /invoices/{id}/validate?engine=rules|llm` (write; default `rules`) → review object below. `rules` is the deterministic Python engine; `llm` uses the configured model and falls back to `needs_review`.
- `GET /prebill/invoices/{id}/review` (read) →
```
{ "invoice": {…invoice incl. lines, freight, stated_total…},
  "customer": {…}, "purchase_order": {…}, "shipment": {…}|null,
  "acceptance": {"acceptance_id","signed":bool,"received":bool,"document_path"}|null,
  "status": "...", "decision":"PASS|FLAG|HOLD|NEEDS_REVIEW", "severity":"none|low|medium|high",
  "confidence": 0.0-1.0, "engine":"rules|llm"|null, "model_metadata":{…}|null,
  "validated_at": "…"|null,
  "line_comparison": [{"description","po_line_id","po_quantity","invoiced_quantity","shipped_quantity",
        "po_unit_price","invoiced_unit_price","quantity_variance","price_variance","line_amount_variance","status":"match|variance"}],
  "variances": [{"code","description","expected","actual","amount","severity","evidence":[str]}],
  "financials": {"calculated_total","stated_total","total_variance","working":"text"},
  "explanation": "…", "recommended_correction":"…",
  "evidence": [{"source","detail"}],
  "approval": {"approved":bool,"approval_id","owner_email","created_at"}|null,
  "release_allowed": bool }
```
  `404` if unknown. If no validation exists yet, `decision` is `null`, `status` `pending`.
- `POST /invoices/{id}/reject` (approve cap, owner only) body `{"note"}` → sets status `rejected`, audit entry.
- Approve release stays `POST /invoices/{id}/approvals` (`{"owner_email"?, "note"}`), only for `passed`.

## Collections
- `GET /collections/overview?as_of=YYYY-MM-DD` (read) → `{as_of_date, totals:{total_outstanding,overdue_amount,dso_days,…}, accounts:[…]}` where each account =
`{customer_id,customer_name,region,risk_level:"low|medium|high",risk_score:int,priority_rank:int,total_outstanding,overdue_amount,oldest_days_overdue:int,open_invoices:int,overdue_invoices:int,dso_days,next_action:"none|reminder|firm_reminder|escalation|call_task|human_review",next_action_reason,dispute_open:bool,promise_date|null,last_action,last_action_date}`
- `GET /collections/overdue-invoices?as_of=&customer_id=&bucket=` (read) → `{items:[{invoice_id,invoice_number,customer_id,customer_name,due_date,days_overdue,ageing_bucket,amount_outstanding,currency,next_action}]}`
- `GET /collections/customers/{customer_id}?as_of=` (read) → `{account:{…as above}, invoices:[…overdue-invoice shape + status], payments:[{payment_id,invoice_id,payment_date,amount_paid}], history:[{history_id,invoice_id,action_type,action_date,note}], replies:[reply objects], drafts:[draft objects], state:{steps_taken,promise_date,dispute_open,…}}`
- `GET /collections/status/{invoice_id}` (read) → `{invoice_id,customer_id,balance,days_overdue,ageing_bucket,paid:bool,dispute_open,promise_date,steps_taken[],pending_draft_ids[]}`
- `POST /collections/sweep` (write; agent allowed) body `{"as_of_date"?, "customer_ids"?}` → `{as_of_date,drafts_created:int,skipped_already_done:int,escalations:[{customer_id,reason}],draft_ids:[…]}`. Creates **pending drafts only**, to the test inbox; never sends; never repeats a step already in history/state or with a pending draft; skips customers with open disputes or active promises; invoices not released by pre-bill are excluded.

## Customer replies
- `GET /replies?customer_id=&category=` (read) → `{items:[{reply_id,customer_id,customer_name,invoice_id,received_date,subject,body,category:"promise_to_pay|dispute|already_paid|query|other",promised_date|null,dispute_reason|null,payment_verified:true|false|null,verification_note,recommended_action,classifier:"rules|llm",needs_human_review:bool}]}`
  `already_paid` is verified against `payments` records (never trusted from the text). Disputes carry `recommended_action:"send_to_prebill_recheck"`.
- `POST /replies/{reply_id}/process` (write) → applies the classification to customer state (promise recorded, dispute opened/sent to Pre-Bill recheck) and returns `{reply, state_changes:[str], draft_id|null}`. Idempotent.

## Drafts and approvals (human only for decisions)
Draft object: `{draft_id,customer_id,customer_name,invoice_ids:[…],action,tone,subject,body,to_email,status:"pending|approved|rejected|sent",review_reason,created_at,decided_by,decided_at|null}`
- `GET /drafts?status=&customer_id=` (read) → `{items,count}`;  `GET /drafts/{id}` (read)
- `POST /drafts` (write; agent allowed) body `{customer_id,invoice_ids,subject,body,action,tone,review_reason}` → pending draft (recipient forced to test inbox).
- `POST /drafts/{id}/approve` and `POST /drafts/{id}/reject` (**approve cap only**) body `{"note"?}` → updated draft. Approving never sends; it marks "approved" and the simulated sender (`POST /drafts/{id}/simulate-send`, approve cap) records the mock delivery and completed step.
- `GET /approvals/history` (read) → `{items:[{type:"invoice_release|invoice_rejected|draft_approved|draft_rejected|draft_sent",reference,entity_id,customer_id|null,decided_by,note,timestamp,reason}]}` newest first.
- `GET /approvals/pending` (read) → `{invoices:[prebill list items with status passed|flagged|held|needs_review],drafts:[draft objects pending]}`

## Audit (extension)
`GET /audit` items keep `{event_id,actor,action,entity_type,entity_id,detail,created_at}`; `detail` now also carries `previous_status`, `new_status`, `approval_reference` when applicable.

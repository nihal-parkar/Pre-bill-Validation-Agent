# Optional Microsoft Graph email provider

Status: **implemented, mocked-HTTP tests only. Not verified against a real tenant.** The app runs without it (`EMAIL_PROVIDER=simulated`).

## What it does
`backend/app/services/email_provider.py`: Entra ID client-credentials token (cached, refreshed after expiry or a 401), `sendMail` (HTTP 202 is recorded as `accepted_by_graph`; Graph gives no delivery receipt, so "delivered" is never claimed), inbox reads for customer replies (`fetch_replies`, not wired to the UI yet). Sending happens only through `POST /api/v1/drafts/{id}/send` (owner capability) for an **approved** draft, and only to `GRAPH_ALLOWED_RECIPIENT_DOMAINS` or the exact addresses in `GRAPH_ALLOWED_RECIPIENT_ADDRESSES` (use the address list for a single demo inbox such as a personal Gmail, instead of allowing the whole `gmail.com` domain). A failure leaves the draft approved and writes a `draft_send_failed` audit event. Credentials never appear in logs, results or errors.

## Setup (manual)
1. Entra app registration; grant application permission `Mail.Send` (and `Mail.Read` for reply retrieval), admin consent. Limit it to one mailbox with an Exchange Application Access Policy.
2. Set `EMAIL_PROVIDER=graph`, `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET` (prefer Key Vault), `GRAPH_MAILBOX`, `GRAPH_ALLOWED_RECIPIENT_DOMAINS`.
3. `GET /api/v1/email/status` shows provider/configured/missing (always `live_verified: false`).
4. Manual test with a **test mailbox you control**: approve one draft addressed to that mailbox, call `/send`, confirm arrival; then record the result here.

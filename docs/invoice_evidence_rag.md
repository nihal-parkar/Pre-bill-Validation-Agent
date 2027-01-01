# Invoice evidence retrieval

## Current design

`agents/invoice_evidence_rag/` separates evidence preparation from the storage and
retrieval provider. It builds stable, tenant/customer-scoped document and chunk
IDs, chunks structured invoice/PO/shipment/acceptance records, and can ingest
successful field outputs from the existing Document Intelligence response. It
does not download PDFs or run extraction; the caller must use the existing
Document Intelligence workflow. Blob references and business document IDs are
preserved for citation.

Retrieval requires an `EvidenceScope` containing both `tenant_id` and
`customer_id`; optional invoice, PO and document-type filters are applied by the
provider and checked again by the service before results are returned. The
Pre-Bill agent accepts an explicitly injected `EvidenceRAGService` and tenant
ID. Retrieved passages are serialized separately from invoice facts and guardrail
references, identified as untrusted evidence, and scanned for instruction-like
content. Retrieval does not alter deterministic validation or owner approval.

The guardrail retriever is separate: it uses the fetched static `knowledge_base.json`
and local lexical similarity. It is not invoice evidence, and it does not replace
the existing input scan.

## Production readiness and limitations

No production vector index or embedding provider is configured in this
repository. `EvidenceRAGService()` therefore uses an explicit unavailable
provider that raises `EvidenceIndexUnavailable`; it does not silently return
fake results. The service is not automatically enabled in the application.
Offline tests inject a deterministic in-memory test double only.

### Production configuration inventory

| Requirement | Current state |
|---|---|
| Embedding provider, model, and deployment | None selected or configured; this code does not generate embeddings. |
| Vector-store provider and index name | None selected or configured; no index is created or queried. |
| Provider endpoint and index schema | Not configured or implemented. |
| Credentials and authorization | No RAG credential is configured. A production adapter must use an approved managed identity (or another separately approved secret mechanism) with least-privilege access. The identity and role assignments are not configured or verified. |
| Application configuration and provider construction | No RAG-specific environment variables or production factory exist; the service accepts an injected `EvidenceIndex`. |
| Verified tenant-scope source and ingestion job | Not wired to the application or a production ingestion process. |

Consequently, there is no exact provider, endpoint, index, embedding deployment,
credential, or environment-variable value to supply yet. Those choices and names
must be approved before implementing the adapter and wiring it into the
application; do not treat the offline test double as a deployment option.

Before enabling invoice evidence RAG in production, select and provision (with
separate approval) an index provider and embedding/search strategy, then:

1. Implement an `EvidenceIndex` adapter that uses the approved credential
   mechanism and enforces tenant/customer scope server-side. Its `upsert`
   operation must replace chunks only for document IDs present in that batch;
   it must not recreate or clear the whole index.
2. Define index schema, embedding deployment/model and versioning, network
   access, retention/deletion policy, and customer/tenant partitioning.
3. Configure the application to construct that adapter and supply the verified
   Entra tenant scope; do not use the test double outside tests.
4. Connect an approved ingestion job to existing invoice records and successful
   Document Intelligence outputs. Do not duplicate extraction or recreate an
   index destructively.
5. Run isolated one-invoice tests with citations and cross-tenant negative
   cases before enabling retrieval.

The present code indexes structured extracted fields, not complete PDF text.
Document Intelligence outputs with a non-`complete` status or no extracted
fields are rejected. No Azure resource, deployment, embedding call, or live
index operation has been performed or verified.

## Offline tests

Run `python -m pytest tests/unit/invoice_evidence_rag tests/unit/prebill/test_llm_prebill_agent.py agents/guardrail_rag/test_rag.py -q`.

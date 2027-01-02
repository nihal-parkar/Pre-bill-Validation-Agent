from __future__ import annotations

import pytest

from agents.invoice_evidence_rag import (
    EvidenceChunk,
    EvidenceExtractionUnavailable,
    EvidenceIndexUnavailable,
    EvidenceRAGService,
    EvidenceScope,
    EvidenceSource,
)


class MemoryEvidenceIndex:
    """Deterministic test double; never selected by production code."""

    def __init__(self):
        self.chunks: dict[str, EvidenceChunk] = {}
        self.search_results: list[EvidenceChunk] = []
        self.search_calls = 0

    def upsert(self, chunks):
        document_ids = {chunk.document_id for chunk in chunks}
        self.chunks = {
            chunk_id: chunk
            for chunk_id, chunk in self.chunks.items()
            if chunk.document_id not in document_ids
        }
        self.chunks.update((chunk.chunk_id, chunk) for chunk in chunks)

    def search(self, query, *, scope, limit):
        self.search_calls += 1
        return self.search_results[:limit]


def source(**changes):
    values = {
        "tenant_id": "tenant-1",
        "customer_id": "customer-1",
        "document_type": "purchase_order",
        "source_document_id": "PO-9",
        "source_reference": "PO-9",
        "text": "Terms: net 30. Widget unit price: 10.00.",
        "invoice_id": "INV-9",
        "po_number": "PO-9",
    }
    return EvidenceSource(**{**values, **changes})


def test_ingestion_is_stable_idempotent_and_preserves_citations():
    index = MemoryEvidenceIndex()
    rag = EvidenceRAGService(index=index, chunk_size=16, chunk_overlap=3)

    first = rag.ingest(source())
    second = rag.ingest(source())

    assert [chunk.chunk_id for chunk in first] == [chunk.chunk_id for chunk in second]
    assert len(index.chunks) == len(first)
    assert all(chunk.source_document_id == "PO-9" for chunk in first)
    assert all(chunk.source_reference == "PO-9" for chunk in first)
    assert all(chunk.customer_id == "customer-1" for chunk in first)


def test_reingesting_updated_document_replaces_stale_chunks_only_for_that_document():
    index = MemoryEvidenceIndex()
    rag = EvidenceRAGService(index=index, chunk_size=12, chunk_overlap=2)
    old_chunks = rag.ingest(source(text="Old evidence " * 8))
    other_chunks = rag.ingest(
        source(source_document_id="PO-10", text="Other document evidence.")
    )

    updated = rag.ingest(source(text="Updated evidence."))

    assert len(old_chunks) > len(updated)
    assert set(index.chunks) == {
        *(chunk.chunk_id for chunk in other_chunks),
        *(chunk.chunk_id for chunk in updated),
    }


def test_retrieval_rejects_cross_tenant_and_wrong_document_matches():
    rag = EvidenceRAGService(index=MemoryEvidenceIndex())
    valid = rag.ingest(source())[0]
    cross_tenant = EvidenceChunk(
        **{**valid.__dict__, "chunk_id": "wrong-tenant", "tenant_id": "tenant-2"}
    )
    wrong_invoice = EvidenceChunk(
        **{**valid.__dict__, "chunk_id": "wrong-invoice", "invoice_id": "INV-OTHER"}
    )
    index = rag.index
    index.search_results = [cross_tenant, wrong_invoice, valid]

    results = rag.retrieve(
        "purchase order price",
        scope=EvidenceScope(
            tenant_id="tenant-1",
            customer_id="customer-1",
            invoice_id="INV-9",
            po_number="PO-9",
            document_type="purchase_order",
        ),
    )

    assert [chunk.chunk_id for chunk in results] == [valid.chunk_id]


def test_empty_query_does_not_call_provider_and_empty_index_returns_empty():
    index = MemoryEvidenceIndex()
    rag = EvidenceRAGService(index=index)
    scope = EvidenceScope(tenant_id="tenant-1", customer_id="customer-1")

    assert rag.retrieve("  ", scope=scope) == []
    assert index.search_calls == 0
    assert rag.retrieve("invoice", scope=scope) == []
    assert index.search_calls == 1


def test_document_intelligence_ingestion_requires_complete_extraction():
    rag = EvidenceRAGService(index=MemoryEvidenceIndex())
    incomplete = {
        "document_type": "acceptance_certificate",
        "blob_name": "customers/customer-1/acceptance.pdf",
        "status": "incomplete",
        "fields": {},
    }

    with pytest.raises(EvidenceExtractionUnavailable):
        rag.ingest_document_analysis(
            incomplete, tenant_id="tenant-1", customer_id="customer-1"
        )


def test_completed_extraction_is_indexed_with_original_blob_reference():
    index = MemoryEvidenceIndex()
    rag = EvidenceRAGService(index=index)
    analysis = {
        "document_type": "acceptance_certificate",
        "blob_name": "customers/customer-1/acceptance.pdf",
        "status": "complete",
        "fields": {
            "certificate_id": {
                "status": "extracted",
                "value": "ACC-9",
                "evidence": "Certificate ACC-9",
            },
            "acceptance_status": {
                "status": "extracted",
                "value": "accepted",
                "evidence": "Goods accepted",
            },
            "customer_id": {"status": "missing", "value": None},
        },
    }

    chunks = rag.ingest_document_analysis(
        analysis,
        tenant_id="tenant-1",
        customer_id="customer-1",
        invoice_id="INV-9",
        po_number="PO-9",
    )

    assert chunks
    assert chunks[0].source_document_id == "ACC-9"
    assert chunks[0].source_reference == "customers/customer-1/acceptance.pdf"
    assert "acceptance_status: accepted" in chunks[0].text


def test_extraction_customer_and_po_must_match_requested_scope():
    rag = EvidenceRAGService(index=MemoryEvidenceIndex())
    analysis = {
        "document_type": "acceptance_certificate",
        "blob_name": "customers/customer-2/acceptance.pdf",
        "status": "complete",
        "fields": {
            "customer_id": {
                "status": "extracted",
                "value": "customer-2",
                "evidence": "Customer customer-2",
            },
            "po_id": {"status": "missing", "value": None},
        },
    }

    with pytest.raises(ValueError, match="authorized customer scope"):
        rag.ingest_document_analysis(
            analysis,
            tenant_id="tenant-1",
            customer_id="customer-1",
            invoice_id="INV-9",
            po_number="PO-9",
        )


def test_failed_extraction_and_missing_source_content_are_not_indexed():
    rag = EvidenceRAGService(index=MemoryEvidenceIndex())
    with pytest.raises(EvidenceExtractionUnavailable):
        rag.ingest(source(extraction_status="unreadable"))
    with pytest.raises(ValueError, match="no indexable content"):
        rag.ingest(source(text="  "))


def test_default_provider_fails_explicitly_instead_of_faking_retrieval():
    rag = EvidenceRAGService()
    scope = EvidenceScope(tenant_id="tenant-1", customer_id="customer-1")

    with pytest.raises(EvidenceIndexUnavailable, match="no production index provider"):
        rag.retrieve("invoice", scope=scope)


def test_invoice_record_sources_cover_existing_business_records():
    from agents.invoice_evidence_rag.sources import sources_from_invoice_record

    record = {
        "invoice_id": "INV-9",
        "customer_id": "customer-1",
        "po_number": "PO-9",
        "invoice_number": "1009",
        "lines": [{"description": "Widget", "quantity": "1"}],
        "po": {"terms": "Net 30", "lines": [{"po_line_id": "L1"}]},
        "shipment_id": "SHIP-9",
        "shipment": {"shipment_id": "SHIP-9", "lines": [{"quantity": "1"}]},
        "acceptance_id": "ACC-9",
        "acceptance": {
            "acceptance_id": "ACC-9",
            "signed": True,
            "document_path": "customers/customer-1/acceptance.pdf",
        },
    }

    sources = sources_from_invoice_record(record, tenant_id="tenant-1")

    assert {item.document_type for item in sources} == {
        "invoice",
        "purchase_order",
        "shipment",
        "acceptance_certificate",
    }
    assert all(item.customer_id == "customer-1" for item in sources)
    assert next(
        item for item in sources if item.document_type == "acceptance_certificate"
    ).source_reference == "customers/customer-1/acceptance.pdf"


def test_invoice_record_ingestion_batches_linked_sources_through_provider():
    index = MemoryEvidenceIndex()
    rag = EvidenceRAGService(index=index)
    record = {
        "invoice_id": "INV-9",
        "customer_id": "customer-1",
        "po_number": "PO-9",
        "invoice_number": "1009",
        "lines": [{"description": "Widget", "quantity": "1"}],
        "po": {"customer_id": "customer-1", "terms": "Net 30", "lines": []},
    }

    chunks = rag.ingest_invoice_record(record, tenant_id="tenant-1")

    assert {chunk.document_type for chunk in chunks} == {"invoice", "purchase_order"}
    assert set(index.chunks) == {chunk.chunk_id for chunk in chunks}


def test_invoice_record_rejects_mismatched_related_customer():
    from agents.invoice_evidence_rag.sources import sources_from_invoice_record

    with pytest.raises(ValueError, match="Purchase-order customer"):
        sources_from_invoice_record(
            {
                "invoice_id": "INV-9",
                "customer_id": "customer-1",
                "po_number": "PO-9",
                "po": {"customer_id": "customer-2", "lines": []},
            },
            tenant_id="tenant-1",
        )

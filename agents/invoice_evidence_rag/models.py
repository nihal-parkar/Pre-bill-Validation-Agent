from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EvidenceScope:
    """Mandatory tenant/customer scope and optional business-document filters."""

    tenant_id: str
    customer_id: str
    invoice_id: str | None = None
    po_number: str | None = None
    document_type: str | None = None

    def __post_init__(self) -> None:
        for field in ("tenant_id", "customer_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} is required for evidence retrieval.")


@dataclass(frozen=True)
class EvidenceSource:
    tenant_id: str
    customer_id: str
    document_type: str
    source_document_id: str
    source_reference: str
    text: str
    invoice_id: str | None = None
    po_number: str | None = None
    extraction_status: str = "complete"


@dataclass(frozen=True)
class EvidenceChunk:
    chunk_id: str
    document_id: str
    tenant_id: str
    customer_id: str
    invoice_id: str | None
    po_number: str | None
    document_type: str
    source_document_id: str
    source_reference: str
    text: str
    chunk_number: int
    score: float = 0.0

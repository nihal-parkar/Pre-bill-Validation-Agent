from __future__ import annotations

import hashlib
import re
from typing import Sequence

from .index import EvidenceIndex, EvidenceIndexUnavailable, UnavailableEvidenceIndex
from .models import EvidenceChunk, EvidenceScope, EvidenceSource


class EvidenceSourceError(ValueError):
    """Evidence source data is missing or malformed."""


class EvidenceExtractionUnavailable(EvidenceSourceError):
    """The source extraction did not produce safe, complete searchable content."""


class EvidenceRAGService:
    """Chunk and retrieve traceable evidence through an injected index provider."""

    def __init__(
        self,
        index: EvidenceIndex | None = None,
        *,
        chunk_size: int = 800,
        chunk_overlap: int = 100,
    ):
        if chunk_size < 1 or chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("Chunk overlap must be non-negative and smaller than chunk size.")
        self.index = index or UnavailableEvidenceIndex()
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def ingest(self, source: EvidenceSource) -> list[EvidenceChunk]:
        chunks = self._prepare_chunks(source)
        self.index.upsert(chunks)
        return chunks

    def ingest_invoice_record(
        self, record: dict, *, tenant_id: str
    ) -> list[EvidenceChunk]:
        from .sources import sources_from_invoice_record

        chunks = []
        for source in sources_from_invoice_record(record, tenant_id=tenant_id):
            chunks.extend(self._prepare_chunks(source))
        if chunks:
            self.index.upsert(chunks)
        return chunks

    def ingest_document_analysis(
        self,
        analysis: dict,
        *,
        tenant_id: str,
        customer_id: str,
        invoice_id: str | None = None,
        po_number: str | None = None,
    ) -> list[EvidenceChunk]:
        from .sources import source_from_document_analysis

        source = source_from_document_analysis(
            analysis,
            tenant_id=tenant_id,
            customer_id=customer_id,
            invoice_id=invoice_id,
            po_number=po_number,
        )
        return self.ingest(source)

    def _prepare_chunks(self, source: EvidenceSource) -> list[EvidenceChunk]:
        self._validate_source(source)
        document_id = self._stable_id(
            source.tenant_id,
            source.customer_id,
            source.document_type,
            source.source_document_id,
        )
        chunks = [
            EvidenceChunk(
                chunk_id=f"{document_id}:{number:04d}",
                document_id=document_id,
                tenant_id=source.tenant_id,
                customer_id=source.customer_id,
                invoice_id=source.invoice_id,
                po_number=source.po_number,
                document_type=source.document_type,
                source_document_id=source.source_document_id,
                source_reference=source.source_reference,
                text=text,
                chunk_number=number,
            )
            for number, text in enumerate(self._chunks(source.text))
        ]
        if not chunks:
            raise EvidenceSourceError("Evidence source has no indexable content.")
        return chunks

    def retrieve(
        self, query: str, *, scope: EvidenceScope, limit: int = 5
    ) -> list[EvidenceChunk]:
        if limit < 1:
            raise ValueError("limit must be at least 1.")
        if not query.strip():
            return []
        results = self.index.search(query, scope=scope, limit=limit)
        return [
            chunk
            for chunk in results
            if self._matches_scope(chunk, scope)
            and chunk.source_document_id.strip()
            and chunk.source_reference.strip()
            and chunk.text.strip()
        ][:limit]

    @staticmethod
    def _validate_source(source: EvidenceSource) -> None:
        for name in (
            "tenant_id",
            "customer_id",
            "document_type",
            "source_document_id",
            "source_reference",
        ):
            value = getattr(source, name)
            if not isinstance(value, str) or not value.strip():
                raise EvidenceSourceError(f"Evidence source {name} is required.")
        if source.extraction_status != "complete":
            raise EvidenceExtractionUnavailable(
                "Only complete extraction results can be indexed."
            )

    @staticmethod
    def _matches_scope(chunk: EvidenceChunk, scope: EvidenceScope) -> bool:
        if not all(
            isinstance(value, str) and value.strip()
            for value in (
                chunk.tenant_id,
                chunk.customer_id,
                chunk.document_id,
                chunk.document_type,
                chunk.source_document_id,
                chunk.source_reference,
                chunk.chunk_id,
                chunk.text,
            )
        ):
            return False
        expected_document_id = EvidenceRAGService._stable_id(
            chunk.tenant_id,
            chunk.customer_id,
            chunk.document_type,
            chunk.source_document_id,
        )
        return (
            chunk.tenant_id == scope.tenant_id
            and chunk.customer_id == scope.customer_id
            and chunk.document_id == expected_document_id
            and chunk.chunk_id
            == f"{chunk.document_id}:{chunk.chunk_number:04d}"
            and (scope.invoice_id is None or chunk.invoice_id == scope.invoice_id)
            and (scope.po_number is None or chunk.po_number == scope.po_number)
            and (
                scope.document_type is None
                or chunk.document_type == scope.document_type
            )
        )

    def _chunks(self, text: str) -> list[str]:
        normalized = re.sub(r"\s+", " ", text).strip()
        if not normalized:
            return []
        chunks = []
        start = 0
        while start < len(normalized):
            end = min(start + self.chunk_size, len(normalized))
            if end < len(normalized):
                boundary = normalized.rfind(" ", start, end)
                if boundary > start:
                    end = boundary
            piece = normalized[start:end].strip()
            if piece:
                chunks.append(piece)
            if end == len(normalized):
                break
            start = max(start + 1, end - self.chunk_overlap)
        return chunks

    @staticmethod
    def _stable_id(*parts: str) -> str:
        key = "\x1f".join(parts).encode("utf-8")
        return "bgdoc-" + hashlib.sha256(key).hexdigest()


__all__ = [
    "EvidenceExtractionUnavailable",
    "EvidenceIndexUnavailable",
    "EvidenceRAGService",
    "EvidenceSourceError",
]

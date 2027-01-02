from __future__ import annotations

from typing import Protocol, Sequence

from .models import EvidenceChunk, EvidenceScope


class EvidenceIndex(Protocol):
    """Adapters must scope searches and replace represented documents atomically.

    ``upsert`` replaces any prior chunks for each document ID in the batch, without
    deleting documents absent from that batch.
    """

    def upsert(self, chunks: Sequence[EvidenceChunk]) -> None: ...

    def search(
        self, query: str, *, scope: EvidenceScope, limit: int
    ) -> Sequence[EvidenceChunk]: ...


class UnavailableEvidenceIndex:
    """Explicit fail-closed adapter used until a production index is configured."""

    def upsert(self, chunks: Sequence[EvidenceChunk]) -> None:
        raise EvidenceIndexUnavailable(
            "Invoice evidence indexing is unavailable: no production index provider is configured."
        )

    def search(
        self, query: str, *, scope: EvidenceScope, limit: int
    ) -> Sequence[EvidenceChunk]:
        raise EvidenceIndexUnavailable(
            "Invoice evidence retrieval is unavailable: no production index provider is configured."
        )


class EvidenceIndexUnavailable(RuntimeError):
    """The configured evidence index cannot accept or retrieve evidence."""

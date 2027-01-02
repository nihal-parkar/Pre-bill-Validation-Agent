from difflib import SequenceMatcher
import re
from typing import Any


class GuardrailRetriever:
    """Local lexical retriever for the repository's static guardrail references."""

    def __init__(self, similarity_threshold: float = 0.08, top_k: int = 3):
        if not 0 <= similarity_threshold <= 1:
            raise ValueError("similarity_threshold must be between 0 and 1.")
        if top_k < 1:
            raise ValueError("top_k must be at least 1.")
        self.similarity_threshold = similarity_threshold
        self.top_k = top_k
        self.chunks: list[dict[str, Any]] = []

    def index_documents(self, chunks: list[dict[str, Any]]) -> None:
        if not chunks:
            raise ValueError("Cannot index empty documents.")
        self.chunks = chunks

    @staticmethod
    def tokenize(text: str) -> set[str]:
        return set(re.findall(r"\b[a-z0-9]+\b", text.lower()))

    def calculate_similarity(self, query: str, document: str) -> float:
        query_tokens = self.tokenize(query)
        document_tokens = self.tokenize(document)
        if not query_tokens or not document_tokens:
            return 0.0
        coverage = len(query_tokens & document_tokens) / len(query_tokens)
        sequence_score = SequenceMatcher(
            None, query.lower(), document.lower()
        ).ratio()
        return (0.85 * coverage) + (0.15 * sequence_score)

    def retrieve(
        self, query: str, top_k: int | None = None
    ) -> list[dict[str, Any]]:
        if not self.chunks:
            raise RuntimeError("Index documents before retrieving.")
        if not query or not query.strip():
            return []
        if top_k is not None and top_k < 1:
            return []
        results = []
        for chunk in self.chunks:
            searchable_text = " ".join(
                (
                    chunk["title"],
                    chunk["category"],
                    chunk["content"],
                    " ".join(chunk.get("keywords", [])),
                )
            )
            score = self.calculate_similarity(query, searchable_text)
            if score >= self.similarity_threshold:
                results.append(
                    {
                        "document_id": chunk["document_id"],
                        "category": chunk["category"],
                        "title": chunk["title"],
                        "content": chunk["content"],
                        "priority": chunk["priority"],
                        "similarity_score": round(score, 4),
                    }
                )
        results.sort(key=lambda item: item["similarity_score"], reverse=True)
        return results[: top_k or self.top_k]

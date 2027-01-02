import json
from pathlib import Path
from typing import Any


class GuardrailDocumentProcessor:
    """Load guardrail reference records and preserve their source metadata."""

    def __init__(self, knowledge_base_path: str | Path | None = None):
        self.knowledge_base_path = Path(
            knowledge_base_path or Path(__file__).resolve().parent / "knowledge_base.json"
        )

    def load_documents(self) -> list[dict[str, Any]]:
        if not self.knowledge_base_path.exists():
            raise FileNotFoundError(
                f"Knowledge base not found: {self.knowledge_base_path}"
            )
        with self.knowledge_base_path.open("r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            raise ValueError("Knowledge base must contain a JSON object.")
        documents = data.get("documents", [])
        if not isinstance(documents, list):
            raise ValueError("'documents' must be a list.")
        return documents

    @staticmethod
    def validate_document(document: dict[str, Any]) -> bool:
        if not isinstance(document, dict):
            return False
        required_fields = ("id", "category", "title", "content", "priority")
        return all(
            isinstance(document.get(field), str) and document[field].strip()
            for field in required_fields
        )

    def create_chunks(
        self, documents: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        chunks = []
        for document in documents:
            if not self.validate_document(document):
                continue
            keywords = document.get("keywords", [])
            if not isinstance(keywords, list) or not all(
                isinstance(keyword, str) for keyword in keywords
            ):
                continue
            chunks.append(
                {
                    "chunk_id": document["id"],
                    "document_id": document["id"],
                    "category": document["category"],
                    "title": document["title"],
                    "content": document["content"],
                    "priority": document["priority"],
                    "keywords": keywords,
                }
            )
        return chunks

    def process(self) -> list[dict[str, Any]]:
        chunks = self.create_chunks(self.load_documents())
        if not chunks:
            raise ValueError("No valid guardrail documents found in knowledge base.")
        return chunks

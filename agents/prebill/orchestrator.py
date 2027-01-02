"""Shared orchestration for the root and integrated Pre-Bill APIs."""

from __future__ import annotations

from typing import Any

from .context import add_related_invoices
from .llm_agent import LLMPrebillAgent

try:  # optional: tag model-call usage with a hashed invoice id
    from integrations.azure_foundry.usage_log import reference_context
except ImportError:  # the Foundry package is not installed: usage tagging is simply skipped
    import contextlib

    def reference_context(_identifier):  # type: ignore[misc]
        return contextlib.nullcontext()


class PrebillOrchestrator:
    """Load invoice evidence, call the agent, and persist its result."""

    def __init__(self, repository: Any, agent: Any | None = None):
        self.repository = repository
        self.agent = agent or LLMPrebillAgent()
        self.llm_agent = LLMPrebillAgent()

    def check_invoice(self, invoice_id: str, engine: str | None = None) -> dict[str, Any]:
        """Validate with the default agent, or the LLM agent when ``engine == "llm"``."""
        record = self.repository.get_invoice(invoice_id)
        if record is None:
            raise KeyError(invoice_id)
        self._before_validation(invoice_id)
        record = add_related_invoices(self.repository, record)
        agent = self.llm_agent if engine == "llm" else self.agent
        with reference_context(invoice_id):  # model-call usage is logged under a hashed id
            result = agent.run(record).model_dump(mode="json")
        self.repository.save_prebill(invoice_id, result)
        return result

    def _before_validation(self, invoice_id: str) -> None:
        """Hook for API-specific state checks."""

"""Backend-specific state guard for the shared Pre-Bill orchestrator, plus the continuous-learning recorder."""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from typing import Any

from agents.prebill.context import add_related_invoices
from agents.prebill.rules_engine import RulesPrebillAgent
from agents.prebill.orchestrator import PrebillOrchestrator as SharedPrebillOrchestrator
from app.database.dialect import DatabaseOperationError
from app.services.learning import HistoricalCaseRetriever, LearningError, LearningStore
from app.services.repository import InvoiceStateConflictError, Repository
from integrations.azure_foundry.usage_log import capture_usage

logger = logging.getLogger("billguard.learning.orchestrator")
_DB_ERRORS = (sqlite3.Error, DatabaseOperationError)


def _flag(name: str, default: bool) -> bool:
    value = os.getenv(name, "").strip().lower()
    return default if not value else value in ("1", "true", "yes", "on")


class PrebillOrchestrator(SharedPrebillOrchestrator):
    def __init__(self, repository: Repository, agent=None):
        # Deterministic rules engine is the default decision maker; the LLM agent is opt-in.
        super().__init__(repository, agent or RulesPrebillAgent())
        self.learning = LearningStore(repository)
        self.record_predictions = _flag("LEARNING_RECORD_PREDICTIONS", True)
        self.retriever = HistoricalCaseRetriever(self.learning)
        if _flag("LEARNING_RAG_ENABLED", False):  # off by default: adds tokens, so it is a deliberate choice
            self.llm_agent.historical_provider = self._historical_cases

    def _before_validation(self, invoice_id: str) -> None:
        if self.repository.is_invoice_released(invoice_id):
            raise InvoiceStateConflictError(
                "Released invoices cannot be revalidated."
            )

    def _historical_cases(self, record: dict[str, Any]) -> list[dict[str, Any]]:
        """Owner-verified cases of the SAME customer, used as supporting evidence by the LLM only."""
        from agents.prebill.rules_engine import evaluate  # deterministic result first, then history

        try:
            return self.retriever.retrieve(record, evaluate(record))
        except _DB_ERRORS as error:
            logger.warning("historical cases unavailable: %s", type(error).__name__)
            return []

    def check_invoice(self, invoice_id: str, engine: str | None = None) -> dict[str, Any]:
        """Validate (unchanged behaviour), then record the prediction, routing and token usage for learning."""
        started = time.perf_counter()
        with capture_usage() as calls:
            result = super().check_invoice(invoice_id, engine)
        if self.record_predictions:
            self._record_for_learning(invoice_id, engine, result, calls, started)
        return result

    def _record_for_learning(self, invoice_id: str, engine: str | None, result: dict[str, Any], calls: list, started: float) -> None:
        """Learning is a side effect: a failure is logged (type only) and never changes or hides the validation result."""
        try:
            record = add_related_invoices(self.repository, self.repository.get_invoice(invoice_id))
            llm = engine == "llm"
            self.learning.record_prediction(
                invoice_id=invoice_id, record=record, result=result, engine="llm" if llm else "rules", calls=calls,
                latency_ms=int((time.perf_counter() - started) * 1000),
                retrieved_case_ids=getattr(self.llm_agent, "last_case_refs", []) if llm else [])
        except (LearningError, KeyError, *_DB_ERRORS) as error:
            logger.warning("learning record skipped for an invoice: %s", type(error).__name__)

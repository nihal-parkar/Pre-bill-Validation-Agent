"""Learning hooks inside the real orchestrator and LLM agent (fake model client, no Azure)."""

import importlib.util
import json
import logging
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from agents.collections.llm_client import FakeLLMClient
from agents.prebill.llm_agent import LLMPrebillAgent
from agents.prebill.rules_engine import RulesPrebillAgent
from app.services.orchestrator import PrebillOrchestrator
from app.services.repository import Repository
from integrations.azure_foundry import usage_log

_spec = importlib.util.spec_from_file_location("llm_agent_tests", Path(__file__).resolve().parents[1] / "prebill" / "test_llm_prebill_agent.py")
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)
valid_invoice, answer = _helpers.valid_invoice, _helpers.answer


@pytest.fixture()
def repo(tmp_path):
    repository = Repository(tmp_path / "i.db")
    repository.seed_from_files(Path(__file__).resolve().parents[3] / "data_improved")
    return repository


def sent_prompt(client):
    return client.calls[0][1]


def test_historical_cases_reach_the_model_as_supporting_evidence_only():
    case = {"kind": "verified_historical_case", "case_ref": "fb-1", "trust": "supporting_reference_only",
            "final_outcome": "valid", "verified_discrepancy_codes": []}
    client = FakeLLMClient([answer(), answer()])
    agent = LLMPrebillAgent(client=client)
    agent.historical_provider = lambda record: [case]
    result = agent.run(valid_invoice())
    assert result.decision == "passed" and agent.last_case_refs == ["fb-1"]
    assert "verified_historical_case" in sent_prompt(client) and "supporting_reference_only" in sent_prompt(client)


def test_without_a_provider_no_history_is_sent_and_a_broken_provider_does_not_stop_validation(caplog):
    plain = FakeLLMClient([answer(), answer()])
    LLMPrebillAgent(client=plain).run(valid_invoice())
    assert "verified_historical_case" not in sent_prompt(plain)
    broken = FakeLLMClient([answer(), answer()])
    agent = LLMPrebillAgent(client=broken)

    def failing(_record):
        raise ValueError("index unavailable")
    agent.historical_provider = failing
    with caplog.at_level(logging.WARNING):
        result = agent.run(valid_invoice())
    assert result.decision == "passed" and agent.last_case_refs == []
    assert any("historical cases unavailable" in r.message for r in caplog.records)  # logged, not silent


def test_history_cannot_override_the_deterministic_check_of_the_current_invoice():
    lying_case = {"kind": "verified_historical_case", "case_ref": "fb-9", "trust": "supporting_reference_only",
                  "final_outcome": "valid", "verified_discrepancy_codes": []}
    wrong = answer(calculated_total="999.00")  # the model repeats a wrong total
    client = FakeLLMClient([wrong, wrong])
    agent = LLMPrebillAgent(client=client)
    agent.historical_provider = lambda record: [lying_case]
    assert agent.run(valid_invoice()).decision == "flagged"  # code checks the arithmetic regardless of precedent


def test_orchestrator_records_rules_predictions_and_validation_is_unchanged(repo):
    orchestrator = PrebillOrchestrator(repo)
    result = orchestrator.check_invoice("INV-0001")
    prediction = orchestrator.learning.list_predictions("INV-0001", 1)[0]
    assert prediction["engine"] == "rules" and prediction["predicted_decision"] == result["decision"]
    assert prediction["routing"]["llm_calls"] == 0 and prediction["latency_ms"] is not None
    assert repo.get_latest_validation("INV-0001")["validation_id"] == prediction["validation_id"]


def test_llm_engine_usage_is_captured_with_routing_and_case_refs(repo):
    orchestrator = PrebillOrchestrator(repo)

    def fake_run(record):
        usage_log.record_call(deployment="gpt-4.1-nano", tier="low", purpose="prebill", input_tokens=1500, cached_input_tokens=0,
                              output_tokens=120, latency_seconds=0.4)
        usage_log.record_call(deployment="gpt-6-luna", tier="high", purpose="prebill", input_tokens=1600, cached_input_tokens=1024,
                              output_tokens=700, latency_seconds=1.9)
        return RulesPrebillAgent().run(record)
    orchestrator.llm_agent = SimpleNamespace(run=fake_run, last_case_refs=["fb-7"])
    orchestrator.check_invoice("INV-0002", engine="llm")
    prediction = orchestrator.learning.list_predictions("INV-0002", 1)[0]
    assert prediction["engine"] == "llm" and prediction["retrieved_case_ids"] == ["fb-7"]
    assert prediction["routing"]["llm_calls"] == 2 and prediction["routing"]["tiers"] == ["high", "low"]
    assert prediction["deterministic_decision"] == RulesPrebillAgent().run(
        __import__("agents.prebill.context", fromlist=["x"]).add_related_invoices(repo, repo.get_invoice("INV-0002"))).decision
    summary = orchestrator.learning.usage_summary()
    assert summary["invoices_with_llm_usage"] == 1 and summary["total_estimated_cost_usd"] > 0
    assert {r["deployment"] for r in summary["by_deployment"]} == {"gpt-4.1-nano", "gpt-6-luna"}


def test_a_learning_failure_never_changes_or_hides_the_validation(repo, caplog):
    orchestrator = PrebillOrchestrator(repo)

    def broken(**_kwargs):
        raise sqlite3.OperationalError("database is locked C:\\secret")
    orchestrator.learning.record_prediction = broken
    with caplog.at_level(logging.WARNING):
        result = orchestrator.check_invoice("INV-0003")
    assert result["decision"] and repo.get_latest_validation("INV-0003") is not None  # validation still saved
    assert any("learning record skipped" in r.message for r in caplog.records)
    assert not any("secret" in r.message for r in caplog.records)  # type name only, never details


def test_recording_can_be_switched_off(repo, monkeypatch):
    monkeypatch.setenv("LEARNING_RECORD_PREDICTIONS", "false")
    orchestrator = PrebillOrchestrator(repo)
    orchestrator.check_invoice("INV-0004")
    assert orchestrator.learning.list_predictions("INV-0004") == []


def test_rag_is_off_by_default_and_a_database_error_returns_no_cases(repo, monkeypatch, caplog):
    assert PrebillOrchestrator(repo).llm_agent.historical_provider is None
    monkeypatch.setenv("LEARNING_RAG_ENABLED", "true")
    orchestrator = PrebillOrchestrator(repo)
    assert orchestrator.llm_agent.historical_provider is not None
    monkeypatch.setattr(orchestrator.retriever, "retrieve", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("x")))
    with caplog.at_level(logging.WARNING):
        assert orchestrator._historical_cases(repo.get_invoice("INV-0001")) == []
    assert any("historical cases unavailable" in r.message for r in caplog.records)


def test_released_invoices_still_cannot_be_revalidated(repo):
    from app.services.repository import InvoiceStateConflictError
    orchestrator = PrebillOrchestrator(repo)
    orchestrator.check_invoice("INV-0005")
    repo.set_invoice_review_status = getattr(repo, "set_invoice_review_status", None)
    with repo.connection() as conn:
        conn.execute("UPDATE invoice_reviews SET status='released' WHERE invoice_id='INV-0005'")
    with pytest.raises(InvoiceStateConflictError):
        orchestrator.check_invoice("INV-0005")

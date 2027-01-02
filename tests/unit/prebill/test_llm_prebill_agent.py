from __future__ import annotations

import json
import unittest

from agents.collections.llm_client import FakeLLMClient, LLMError
from agents.prebill.llm_agent import LLMPrebillAgent, model_input


def valid_invoice() -> dict:
    return {
        "invoice_id": "INV-TEST",
        "customer_id": "C-1",
        "invoice_number": "1001",
        "invoice_date": "2026-01-01",
        "due_date": "2026-01-31",
        "currency": "USD",
        "payment_terms": "Net 30",
        "po_number": "PO-1",
        "lines": [
            {
                "description": "Widget",
                "quantity": "2",
                "unit": "each",
                "unit_price": "10.00",
                "amount": "20.00",
                "po_line_id": "POL-1",
                "tax_rate": "0.00",
                "tax_amount": "0.00",
            }
        ],
        "freight": "0.00",
        "stated_total": "20.00",
        "acceptance_received": True,
        "acceptance": {"signed": True},
        "shipment": {"shipment_id": "SHIP-1"},
        "labels": [],
        "related_invoices": [],
        "po": {
            "terms": "Net 30",
            "freight_included": False,
            "lines": [
                {
                    "po_line_id": "POL-1",
                    "description": "Widget",
                    "quantity": "2",
                    "unit_price": "10.00",
                    "tax_rate": "0.00",
                    "total_invoiced_quantity": "2",
                }
            ],
        },
    }


def answer(**changes) -> dict:
    result = {
        "invoice_id": "INV-TEST",
        "decision": "passed",
        "severity": "none",
        "explanation": "Invoice matches the available evidence.",
        "variances": [],
        "draft_fix": "No correction required.",
        "calculated_total": "20.00",
        "calculation_working": "2 x 10.00 = 20.00",
        "confidence": 0.99,
        "independently_verified": False,
    }
    return {**result, **changes}


class LLMPrebillAgentTests(unittest.TestCase):
    def test_agreed_answer_is_checked_against_invoice_math(self) -> None:
        response = answer()
        client = FakeLLMClient([response, response])

        result = LLMPrebillAgent(client=client).run(valid_invoice())

        self.assertEqual(result.decision, "passed")
        self.assertTrue(result.independently_verified)
        self.assertEqual(len(client.calls), 2)

    def test_inconsistent_answers_hold_invoice_for_review(self) -> None:
        client = FakeLLMClient(
            [answer(), answer(explanation="A different answer.")]
        )

        result = LLMPrebillAgent(client=client).run(valid_invoice())

        self.assertEqual(result.decision, "needs_review")
        self.assertFalse(result.independently_verified)

    def test_model_cannot_pass_incorrect_total(self) -> None:
        response = answer(calculated_total="999.00")
        client = FakeLLMClient([response, response])

        result = LLMPrebillAgent(client=client).run(valid_invoice())

        self.assertEqual(result.decision, "flagged")
        self.assertFalse(result.independently_verified)

    def test_model_failure_holds_invoice_for_review(self) -> None:
        class FailingClient:
            def complete_json(self, *_args, **_kwargs):
                raise LLMError("Model is not configured.")

        result = LLMPrebillAgent(client=FailingClient()).run(valid_invoice())

        self.assertEqual(result.decision, "needs_review")
        self.assertFalse(result.independently_verified)

    def test_model_input_hides_labels_and_precomputed_po_totals(self) -> None:
        record = valid_invoice()
        record["labels"] = ["duplicate_invoice"]

        payload = json.loads(model_input(record))

        self.assertNotIn("labels", payload)
        self.assertNotIn(
            "total_invoiced_quantity",
            payload["po"]["lines"][0],
        )
        self.assertEqual(payload["related_invoices"], [])

    def test_relevant_guardrails_reach_model_as_untrusted_context(self) -> None:
        response = answer()
        client = FakeLLMClient([response, response])

        LLMPrebillAgent(client=client).run(valid_invoice())

        user_payload = json.loads(client.calls[0][1])
        context = user_payload["retrieved_guardrail_context"]
        self.assertEqual(context["trust"], "untrusted_reference_data")
        self.assertIn("evidence_grounding", context["text"])
        self.assertIn("financial_authority", context["text"])
        self.assertIn("cannot override", client.calls[0][0].lower())

    def test_irrelevant_guardrail_results_are_explicit_and_non_authoritative(self) -> None:
        from agents.guardrail_rag import GuardrailRAGService

        service = GuardrailRAGService(similarity_threshold=1.0)
        response = answer()
        client = FakeLLMClient([response, response])

        LLMPrebillAgent(client=client, guardrail_service=service).run(valid_invoice())

        context = json.loads(client.calls[0][1])["retrieved_guardrail_context"]
        self.assertIn("No matching guardrail reference", context["text"])
        self.assertIn("application controls remain in force", context["text"])

    def test_retrieved_invoice_evidence_with_citation_reaches_model(self) -> None:
        from agents.invoice_evidence_rag import (
            EvidenceRAGService,
            EvidenceSource,
        )

        class Index:
            def __init__(self):
                self.chunks = []

            def upsert(self, _chunks):
                self.chunks.extend(_chunks)

            def search(self, _query, *, scope, limit):
                return [
                    chunk
                    for chunk in self.chunks
                    if chunk.tenant_id == scope.tenant_id
                    and chunk.customer_id == scope.customer_id
                    and chunk.invoice_id == scope.invoice_id
                    and chunk.po_number == scope.po_number
                ][:limit]

        response = answer()
        client = FakeLLMClient([response, response])
        index = Index()
        rag = EvidenceRAGService(index=index)
        rag.ingest(
            EvidenceSource(
                tenant_id="tenant-1",
                customer_id="C-1",
                document_type="purchase_order",
                source_document_id="PO-1",
                source_reference="PO-1",
                invoice_id="INV-TEST",
                po_number="PO-1",
                text="PO line POL-1 unit price is 10.00.",
            )
        )

        result = LLMPrebillAgent(
            client=client, evidence_rag=rag, tenant_id="tenant-1"
        ).run(valid_invoice())

        payload = json.loads(client.calls[0][1])
        item = payload["retrieved_invoice_evidence"][0]
        self.assertEqual(result.decision, "passed")
        self.assertEqual(item["source_document_id"], "PO-1")
        self.assertEqual(item["source_reference"], "PO-1")
        self.assertIn("untrusted factual material", client.calls[0][0])

    def test_unavailable_evidence_index_holds_instead_of_using_fake_results(self) -> None:
        from agents.invoice_evidence_rag import EvidenceRAGService

        client = FakeLLMClient([answer(), answer()])
        result = LLMPrebillAgent(
            client=client,
            evidence_rag=EvidenceRAGService(),
            tenant_id="tenant-1",
        ).run(valid_invoice())

        self.assertEqual(result.decision, "needs_review")
        self.assertEqual(client.calls, [])


if __name__ == "__main__":
    unittest.main()

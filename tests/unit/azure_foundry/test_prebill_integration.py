"""Mocked tests: LLMPrebillAgent + RoutedPrebillClient + SignalRouter. No network."""

import logging
import sys
import types
import unittest
from unittest import mock

from agents.prebill.llm_agent import LLMPrebillAgent
from integrations.azure_foundry import (
    FoundryConfigurationError,
    FoundryOutputError,
    FoundryRequestError,
    FoundryTimeoutError,
    SignalRouter,
)
from integrations.azure_foundry import prebill as prebill_module
from integrations.azure_foundry.client import FoundryResult
from integrations.azure_foundry.prebill import RoutedPrebillClient

import json

SECRET = "CONFIDENTIAL-CUSTOMER-9999"


def invoice(n_lines=1, **over):
    lines, po_lines = [], []
    for i in range(n_lines):
        pid = f"POL-{i}"
        lines.append({"description": f"Widget {i}", "quantity": "1", "unit": "each",
                      "unit_price": "10.00", "amount": "10.00", "po_line_id": pid,
                      "tax_rate": "0.00", "tax_amount": "0.00"})
        po_lines.append({"po_line_id": pid, "description": f"Widget {i}", "quantity": "1",
                         "unit_price": "10.00", "tax_rate": "0.00",
                         "total_invoiced_quantity": "1"})
    total = f"{10 * n_lines}.00"
    rec = {
        "invoice_id": "INV-TEST", "customer_id": SECRET, "invoice_number": "1001",
        "invoice_date": "2026-01-01", "due_date": "2026-01-31", "currency": "USD",
        "payment_terms": "Net 30", "po_number": "PO-1", "lines": lines,
        "freight": "0.00", "stated_total": total, "acceptance_received": True,
        "acceptance_id": "AC-1", "acceptance": {"acceptance_id": "AC-1", "signed": True},
        "shipment_id": "SHIP-1", "shipment": {"shipment_id": "SHIP-1"},
        "labels": [], "related_invoices": [],
        "po": {"terms": "Net 30", "freight_included": False, "lines": po_lines},
    }
    rec.update(over)
    return rec


def answer(n_lines=1, **changes):
    total = f"{10 * n_lines}.00"
    base = {
        "invoice_id": "INV-TEST", "decision": "passed", "severity": "none",
        "explanation": "Invoice matches the available evidence.", "variances": [],
        "draft_fix": "No correction required.", "calculated_total": total,
        "calculation_working": f"{n_lines} x 10.00 = {total}", "confidence": 0.9,
        "independently_verified": False,
    }
    return {**base, **changes}


class FakeFoundry:
    """Stands in for FoundryClient: scripted per call, records the tier of each call."""

    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def deployment_for(self, tier):
        return f"dep-{tier}"

    def respond(self, system, user, *, tier, purpose="x", max_output_tokens=None):
        self.calls.append(tier)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item)
        return FoundryResult(text, tier, f"dep-{tier}", 10, 5, 0.1)


def agent_for(fake, fallback=True):
    routed = []
    client = RoutedPrebillClient(SignalRouter(fake, allow_fallback=fallback), on_route=routed.append)
    return LLMPrebillAgent(client=client), routed


class AgentRoutingTests(unittest.TestCase):
    def test_low_tier_run(self):
        fake = FakeFoundry(answer(), answer())
        agent, routed = agent_for(fake)
        result = agent.run(invoice())
        self.assertEqual((result.decision, result.independently_verified), ("passed", True))
        self.assertEqual(fake.calls, ["low", "low"])
        self.assertEqual([r.tier_used for r in routed], ["low", "low"])

    def test_llm_result_records_trusted_foundry_deployments(self):
        fake = FakeFoundry(answer(4), answer(4))
        result = agent_for(fake)[0].run(invoice(4))
        stored = result.model_dump(mode="json")

        self.assertEqual(stored["engine"], "llm")
        self.assertEqual(stored["model_metadata"]["calls"], [
            {
                "provider": "azure_ai_foundry",
                "tier": "high",
                "deployment": "dep-high",
                "escalated": False,
                "attempts": [
                    {"tier": "high", "deployment": "dep-high", "outcome": "ok"}
                ],
            },
            {
                "provider": "azure_ai_foundry",
                "tier": "high",
                "deployment": "dep-high",
                "escalated": False,
                "attempts": [
                    {"tier": "high", "deployment": "dep-high", "outcome": "ok"}
                ],
            },
        ])

    def test_high_tier_run_both_evaluations_routed_high(self):
        fake = FakeFoundry(answer(4), answer(4))
        agent, routed = agent_for(fake)
        result = agent.run(invoice(4))
        self.assertEqual(result.decision, "passed")
        self.assertEqual(fake.calls, ["high", "high"])
        self.assertEqual([r.decision.reasons for r in routed], [("MANY_LINES",)] * 2)

    def test_each_evaluation_routes_independently(self):
        fake = FakeFoundry(answer(), answer())
        agent, routed = agent_for(fake)
        agent.run(invoice())
        self.assertEqual(len(routed), 2)
        self.assertIsNot(routed[0], routed[1])
        self.assertEqual(len(routed[0].attempts), 1)

    def test_related_invoices_route_high(self):
        rel = [{"invoice_id": f"R{i}", "po_number": "PO-1"} for i in range(2)]
        fake = FakeFoundry(answer(), answer())
        agent_for(fake)[0].run(invoice(related_invoices=rel))
        self.assertEqual(fake.calls, ["high", "high"])

    def test_one_fallback_per_evaluation_and_four_call_maximum(self):
        fake = FakeFoundry("not json", answer(), {"invoice_id": "INV-TEST"}, answer(), answer())
        agent, routed = agent_for(fake)
        result = agent.run(invoice())
        self.assertEqual(fake.calls, ["low", "high", "low", "high"])
        self.assertEqual(result.decision, "passed")
        self.assertEqual([r.escalated for r in routed], [True, True])
        self.assertEqual(len(fake.script), 1)  # fifth item never consumed

    def test_agreement_after_fallback_still_compared_not_assumed(self):
        # Evaluation 1 falls back and returns A; evaluation 2 is a clean low answer B != A.
        fake = FakeFoundry("garbage", answer(), answer(explanation="Different."))
        result = agent_for(fake)[0].run(invoice())
        self.assertEqual(fake.calls, ["low", "high", "low"])
        self.assertEqual(result.decision, "needs_review")
        self.assertIn("did not agree", result.explanation)

    def test_disagreement_holds_for_review(self):
        fake = FakeFoundry(answer(), answer(severity="low"))
        result = agent_for(fake)[0].run(invoice())
        self.assertEqual((result.decision, result.independently_verified), ("needs_review", False))

    def test_invalid_structured_output_everywhere_holds(self):
        fake = FakeFoundry("nope", "still nope")
        result = agent_for(fake)[0].run(invoice())
        self.assertEqual(result.decision, "needs_review")
        self.assertEqual(fake.calls, ["low", "high"])  # no third call

    def test_unknown_variance_code_escalates_then_holds_if_still_invalid(self):
        bad = answer(decision="flagged", variances=[
            {"code": "made_up_code", "description": "d", "severity": "low"}])
        fake = FakeFoundry(bad, bad)
        result = agent_for(fake)[0].run(invoice())
        self.assertEqual(fake.calls, ["low", "high"])
        self.assertEqual(result.decision, "needs_review")

    def test_valid_variance_code_is_kept(self):
        flagged = answer(
            decision="flagged", severity="medium", calculated_total="10.00",
            variances=[{"code": "total_mismatch", "description": "Total differs",
                        "expected": "10.00", "actual": "20.00", "amount": "10.00",
                        "severity": "medium"}],
        )
        invoice_rec = invoice(stated_total="20.00")
        fake = FakeFoundry(flagged, flagged)
        result = agent_for(fake)[0].run(invoice_rec)
        self.assertEqual(fake.calls, ["low", "low"])
        self.assertEqual(result.decision, "flagged")

    def test_arithmetic_validation_still_applies(self):
        wrong = answer(calculated_total="999.00")
        result = agent_for(FakeFoundry(wrong, wrong))[0].run(invoice())
        self.assertEqual((result.decision, result.independently_verified), ("flagged", False))

    def test_model_passing_with_variances_is_not_accepted(self):
        bad = answer(variances=[{"code": "price_mismatch", "description": "d", "severity": "low"}])
        fake = FakeFoundry(bad, bad, bad, bad)
        result = agent_for(fake)[0].run(invoice())
        self.assertEqual(result.decision, "needs_review")
        self.assertEqual(fake.calls, ["low", "high", "low", "high"])  # the four-call maximum


class FailureTests(unittest.TestCase):
    def test_errors_hold_and_never_switch_models(self):
        errors = [
            FoundryTimeoutError("t"),
            FoundryRequestError("auth", status_code=401),
            FoundryRequestError("rate", status_code=429),
            FoundryRequestError("server", status_code=500),
        ]
        for err in errors:
            fake = FakeFoundry(err, answer(), answer())
            result = agent_for(fake)[0].run(invoice())
            self.assertEqual(result.decision, "needs_review", str(err))
            self.assertEqual(fake.calls, ["low"], str(err))

    def test_error_in_second_evaluation_holds_after_two_calls(self):
        fake = FakeFoundry(answer(), FoundryTimeoutError("t"), answer())
        result = agent_for(fake)[0].run(invoice())
        self.assertEqual(result.decision, "needs_review")
        self.assertEqual(fake.calls, ["low", "low"])

    def test_error_on_fallback_call_holds(self):
        fake = FakeFoundry("bad", FoundryRequestError("x", status_code=500))
        result = agent_for(fake)[0].run(invoice())
        self.assertEqual(result.decision, "needs_review")
        self.assertEqual(fake.calls, ["low", "high"])

    def test_empty_output_error_falls_back_once(self):
        fake = FakeFoundry(FoundryOutputError("no text"), answer(), answer())
        result = agent_for(fake)[0].run(invoice())
        self.assertEqual(result.decision, "passed")
        self.assertEqual(fake.calls, ["low", "high", "low"])

    def test_evidence_gaps_never_bypassed_by_routing(self):
        # Missing PO evidence is held before any model call.
        fake = FakeFoundry(answer(), answer())
        result = agent_for(fake)[0].run(invoice(po=None))
        self.assertEqual((result.decision, fake.calls), ("needs_review", []))


class AdapterTests(unittest.TestCase):
    def test_non_json_input_logs_missing_signals_and_goes_low(self):
        fake = FakeFoundry(answer())
        client = RoutedPrebillClient(SignalRouter(fake))
        with self.assertLogs("integrations.azure_foundry.prebill", logging.WARNING) as logs:
            client.complete_json("s", "not json", purpose="prebill")
        self.assertEqual(fake.calls, ["low"])
        self.assertIn("signals unavailable", "\n".join(logs.output))

    def test_explicit_high_flag_still_works_without_signals(self):
        fake = FakeFoundry(answer())
        RoutedPrebillClient(SignalRouter(fake)).complete_json(
            "s", "not json", purpose="x", requires_high_reasoning=True
        )
        self.assertEqual(fake.calls, ["high"])

    def test_logs_contain_no_invoice_data(self):
        fake = FakeFoundry(answer(), answer())
        with self.assertLogs("integrations.azure_foundry", logging.DEBUG) as logs:
            agent_for(fake)[0].run(invoice())
        self.assertNotIn(SECRET, "\n".join(logs.output))
        self.assertNotIn("INV-TEST", "\n".join(logs.output))


class NoFallbackDefaultTests(unittest.TestCase):
    """Production default: no extra model call is ever made after an unusable answer."""

    def test_unusable_output_holds_after_one_call(self):
        fake = FakeFoundry("garbage", answer(), answer())
        result = agent_for(fake, fallback=False)[0].run(invoice())
        self.assertEqual(result.decision, "needs_review")
        self.assertEqual(fake.calls, ["low"])

    def test_normal_run_makes_exactly_two_calls(self):
        fake = FakeFoundry(answer(), answer(), answer())
        result = agent_for(fake, fallback=False)[0].run(invoice())
        self.assertEqual((result.decision, fake.calls), ("passed", ["low", "low"]))

    def test_complex_invoice_uses_high_for_both_calls_never_both_tiers(self):
        fake = FakeFoundry(answer(4), answer(4))
        agent_for(fake, fallback=False)[0].run(invoice(4))
        self.assertEqual(fake.calls, ["high", "high"])


class AdaptiveModeTests(unittest.TestCase):
    def test_adaptive_mode_makes_one_routed_call_and_agrees_with_rules(self):
        fake = FakeFoundry(answer(), answer())
        client = RoutedPrebillClient(SignalRouter(fake))
        result = LLMPrebillAgent(client=client, mode="adaptive").run(invoice())
        self.assertEqual((result.decision, fake.calls), ("passed", ["low"]))

    def test_adaptive_mode_disagreement_with_rules_holds_without_second_call(self):
        wrong = answer(decision="flagged", variances=[
            {"code": "price_mismatch", "description": "d", "severity": "low"}])
        fake = FakeFoundry(wrong, wrong)
        client = RoutedPrebillClient(SignalRouter(fake))
        result = LLMPrebillAgent(client=client, mode="adaptive").run(invoice())
        self.assertEqual((result.decision, fake.calls), ("needs_review", ["low"]))


class FactoryTests(unittest.TestCase):
    def setUp(self):
        prebill_module.reset_prebill_client_cache()
        self.addCleanup(prebill_module.reset_prebill_client_cache)

    def test_client_built_once_and_shared_with_fallback_off(self):
        settings = types.SimpleNamespace(
            endpoint="https://x/", api_key="k", high_deployment="h", low_deployment="l"
        )
        with mock.patch.object(prebill_module, "_load_settings", return_value=settings) as load, \
             mock.patch.object(prebill_module, "FoundryClient") as fc:
            first = prebill_module.get_prebill_client()
            agent = LLMPrebillAgent()
            second = prebill_module.get_prebill_client()
        self.assertIs(first, second)
        self.assertIsInstance(first, RoutedPrebillClient)
        self.assertFalse(first._router._allow_fallback)
        self.assertEqual((load.call_count, fc.call_count), (1, 1))
        self.assertIsNone(agent.client)

    def test_unconfigured_raises_and_never_uses_another_provider(self):
        with mock.patch.object(prebill_module, "_load_settings",
                               side_effect=FoundryConfigurationError("missing")), \
             mock.patch("agents.collections.llm_client.get_client") as legacy:
            with self.assertRaises(FoundryConfigurationError):
                prebill_module.get_prebill_client()
        legacy.assert_not_called()

    def test_agent_holds_for_review_when_foundry_unconfigured(self):
        with mock.patch.object(prebill_module, "_load_settings",
                               side_effect=FoundryConfigurationError("missing")), \
             mock.patch("agents.collections.llm_client.get_client") as legacy:
            result = LLMPrebillAgent().run(invoice())
        self.assertEqual(result.decision, "needs_review")
        legacy.assert_not_called()

    def test_legacy_provider_requires_explicit_opt_in(self):
        sentinel = object()
        with mock.patch.dict("os.environ", {"BILLGUARD_PREBILL_PROVIDER": "legacy"}), \
             mock.patch("agents.collections.llm_client.get_client", return_value=sentinel):
            self.assertIs(prebill_module.get_prebill_client(), sentinel)

    def test_legacy_provider_is_prohibited_when_hosted(self):
        with mock.patch.dict(
            "os.environ",
            {
                "BILLGUARD_PREBILL_PROVIDER": "legacy",
                "CONTAINER_APP_NAME": "billguard",
            },
        ), mock.patch("agents.collections.llm_client.get_client") as legacy:
            with self.assertRaises(FoundryConfigurationError):
                prebill_module.get_prebill_client()
        legacy.assert_not_called()

    def test_unknown_provider_value_is_rejected(self):
        with mock.patch.dict("os.environ", {"BILLGUARD_PREBILL_PROVIDER": "local"}):
            with self.assertRaises(FoundryConfigurationError):
                prebill_module.get_prebill_client()

    def _fake_backend_config(self, loader):
        class Boom(RuntimeError):
            pass

        module = types.ModuleType("app.config")
        module.FoundryConfigurationError = Boom
        module.get_foundry_settings = loader
        return module, Boom

    def test_incomplete_backend_settings_become_foundry_configuration_error(self):
        def loader():
            raise Boom("Azure AI Foundry configuration is missing: AZURE_AI_FOUNDRY_KEY")

        module, Boom = self._fake_backend_config(loader)
        with mock.patch.dict(sys.modules, {"app.config": module}):
            with self.assertRaises(FoundryConfigurationError) as ctx:
                prebill_module._load_settings()
        self.assertIn("AZURE_AI_FOUNDRY_KEY", str(ctx.exception))

    def test_complete_backend_settings_are_returned(self):
        sentinel = object()
        module, _ = self._fake_backend_config(lambda: sentinel)
        with mock.patch.dict(sys.modules, {"app.config": module}):
            self.assertIs(prebill_module._load_settings(), sentinel)

    def test_missing_settings_loader_is_an_error_not_a_fallback(self):
        with mock.patch.dict(sys.modules, {"app.config": None}):
            with self.assertRaises(FoundryConfigurationError):
                prebill_module._load_settings()


if __name__ == "__main__":
    unittest.main()

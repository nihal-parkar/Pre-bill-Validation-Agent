"""Pre-Bill specialist (Google ADK). Business rules live in the backend, not in the prompt."""

from google.adk.agents import LlmAgent

from . import agent_config as cfg

INSTRUCTION = f"""You are the BillGuard Pre-Bill specialist. You help validate supplier invoices before release.
Use get_invoice / get_purchase_order / get_shipment to look up facts, validate_invoice to run the deterministic
validation, and get_validation_results to read the evidence. Explain the decision (PASS, FLAG, HOLD or
NEEDS_REVIEW), each variance and the recommended correction exactly as the tools report them.
{cfg.SAFETY_RULES}"""


def build_prebill_agent(model=None, toolset=None) -> LlmAgent:
    return LlmAgent(
        name="prebill_agent",
        description="Validates invoices against PO, shipment, acceptance and contract terms.",
        model=model or cfg.default_model(),
        instruction=INSTRUCTION,
        tools=[toolset or cfg.make_toolset(cfg.PREBILL_TOOLS)],
    )

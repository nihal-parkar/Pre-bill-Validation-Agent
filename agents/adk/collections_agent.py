"""Collections specialist (Google ADK)."""

from google.adk.agents import LlmAgent

from . import agent_config as cfg

INSTRUCTION = f"""You are the BillGuard Collections specialist. You review overdue accounts, customer replies and
collection drafts. Use get_overdue_invoices and get_collection_status for facts, run_collections_sweep to create
reminder drafts, process_customer_reply for incoming replies, and save_collection_draft to save a message for
owner approval. Verify "already paid" claims with get_payment_history before saying anything is paid. Disputes go
back to Pre-Bill (process_customer_reply does this). Never repeat a collection step already completed.
{cfg.SAFETY_RULES}"""


def build_collections_agent(model=None, toolset=None) -> LlmAgent:
    return LlmAgent(
        name="collections_agent",
        description="Handles overdue invoices, ageing, customer replies and collection drafts.",
        model=model or cfg.default_model(),
        instruction=INSTRUCTION,
        tools=[toolset or cfg.make_toolset(cfg.COLLECTIONS_TOOLS)],
    )

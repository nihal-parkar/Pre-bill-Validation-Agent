"""Root/coordinator agent: routes each request to the right ADK specialist."""

from google.adk.agents import LlmAgent

from . import agent_config as cfg
from .collections_agent import build_collections_agent
from .prebill_agent import build_prebill_agent

INSTRUCTION = f"""You are the BillGuard coordinator. Delegate invoice validation questions to prebill_agent and
overdue / ageing / customer reply / reminder questions to collections_agent. If a request needs both (for example
a disputed invoice), start with collections_agent, which sends disputes back to Pre-Bill. If the request is unclear,
ask one short clarifying question. Summarise results clearly; do not do any calculations yourself.
{cfg.SAFETY_RULES}"""


def build_root_agent(model=None) -> LlmAgent:
    model = model or cfg.default_model()
    return LlmAgent(
        name="billguard_root_agent",
        description="Coordinates the Pre-Bill and Collections specialists.",
        model=model,
        instruction=INSTRUCTION,
        sub_agents=[build_prebill_agent(model), build_collections_agent(model)],
    )


root_agent = build_root_agent()  # picked up by `adk run agents/adk` / `adk web`

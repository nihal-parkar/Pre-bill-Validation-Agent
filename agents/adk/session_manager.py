"""ADK sessions + workflow ids, and a safe `ask` entry point that converts failures to structured errors."""

from __future__ import annotations

import uuid
from typing import Any

from agents.orchestration.error_handler import classify_error
from agents.orchestration.routing import route

APP_NAME = "billguard"


class SessionManager:
    def __init__(self, agent=None) -> None:
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService

        from .root_agent import build_root_agent

        self.service = InMemorySessionService()
        self._custom_agent = agent is not None
        self.runner = Runner(agent=agent or build_root_agent(), app_name=APP_NAME, session_service=self.service)
        self._frontier_runner = None

    async def new_session(self, user_id: str = "owner") -> dict[str, str]:
        session = await self.service.create_session(app_name=APP_NAME, user_id=user_id)
        return {"session_id": session.id, "workflow_id": f"wf-{uuid.uuid4().hex[:12]}", "user_id": user_id}

    async def ask(self, text: str, session: dict[str, str]) -> dict[str, Any]:
        """Send one request to the root agent. Never raises: errors become structured responses."""
        decision = route(text)
        if decision["refused"]:
            return {"ok": False, "workflow_id": session["workflow_id"], "route": decision["route"],
                    "error": {"code": "not_permitted", "message": decision["reason"], "retryable": False},
                    "needs_human_review": True}
        if decision["route"] == "unknown" and decision.get("candidates"):
            # Evidence for several workflows: ask the user instead of starting an agent on a guess.
            return {"ok": True, "workflow_id": session["workflow_id"], "route": "unknown", "needs_clarification": True,
                    "reply": decision["reason"], "candidates": decision["candidates"], "needs_human_review": False}
        from google.genai import types

        message = types.Content(role="user", parts=[types.Part(text=text)])
        try:
            reply = await self._run(self.runner, message, session)
            tier = "simple"
        except Exception as error:  # noqa: BLE001 - model/tool failures must not crash the app
            info = classify_error(error)
            model_failure = info["error"]["code"] in {"model_error", "timeout"}
            runner = self._frontier_fallback_runner() if model_failure else None
            if runner is None:
                return {**info, "workflow_id": session["workflow_id"], "route": decision["route"]}
            try:  # one retry on the Frontier model, in a fresh session (policy: Simple -> Frontier)
                fresh = await self.service.create_session(app_name=APP_NAME, user_id=session["user_id"])
                reply = await self._run(runner, message, {**session, "session_id": fresh.id})
                tier = "frontier_fallback"
            except Exception as second:  # noqa: BLE001
                return {**classify_error(second), "workflow_id": session["workflow_id"],
                        "route": decision["route"], "needs_human_review": True}
        return {"ok": True, "workflow_id": session["workflow_id"], "session_id": session["session_id"],
                "route": decision["route"], "reply": reply, "model_tier": tier, "needs_human_review": False}

    @staticmethod
    async def _run(runner, message, session) -> str:
        reply = ""
        async for event in runner.run_async(user_id=session["user_id"], session_id=session["session_id"],
                                            new_message=message):
            if event.is_final_response() and event.content and event.content.parts:
                reply = "".join(p.text or "" for p in event.content.parts)
        return reply

    def _frontier_fallback_runner(self):
        """Runner built on the Frontier model, or None if it is not configured / agent was supplied."""
        if self._custom_agent:
            return None
        if self._frontier_runner is None:
            from integrations.azure_foundry.model_config import FRONTIER, TierConfig

            if not TierConfig.from_env(FRONTIER).configured:
                return None
            from google.adk.runners import Runner

            from . import agent_config as cfg
            from .root_agent import build_root_agent

            self._frontier_runner = Runner(agent=build_root_agent(cfg.default_model("frontier")),
                                           app_name=APP_NAME, session_service=self.service)
        return self._frontier_runner

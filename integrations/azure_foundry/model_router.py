"""Central model router: picks the Simple or Frontier model per task, with fallback.

Rules (documented in README "Simple vs Frontier routing"):
* The router only chooses WHICH model answers. Neither model approves, rejects,
  releases or sends anything: callers keep deterministic Python as source of truth.
* Routing input = task type (from the call's ``purpose``), complexity and risk.
  Complex/high-risk/unknown work goes to Frontier; routine work to Simple.
* Transient failures are retried on the same tier (``MODEL_MAX_RETRIES``).
* If the Simple tier is unavailable/fails and fallback is enabled, the request is
  re-sent once to Frontier. If every eligible tier fails, ``ModelRouterError`` is
  raised: callers already turn that into "hold / needs human review". Nothing
  is ever fabricated.
* Logged per call (logger ``billguard.model_router``): tier, task, agent, duration,
  token usage, estimated cost (only when prices are configured), fallback, errors.
  Prompts, responses and keys are never logged.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from agents.collections.llm_client import LLMError

from .model_config import FRONTIER, SIMPLE, ModelsConfig, TierConfig

logger = logging.getLogger("billguard.model_router")

# purpose label used at existing call sites -> task type
PURPOSE_TO_TASK = {
    "prebill": "invoice_validation",
    "collections_sweep": "collections_summary",
    "group_dso": "collections_summary",
    "reply_classification": "reply_classification",
    "customer_message_draft": "routine_collections_draft",
    "financial_info": "financial_info_query",
    "unspecified": "unspecified",
}
SIMPLE_TASKS = {"invoice_validation", "collections_summary", "reply_classification",
                "routine_collections_draft", "financial_info_query", "basic_summary"}
FRONTIER_TASKS = {"customer_dispute", "conflicting_evidence", "contract_interpretation",
                  "complex_financial_explanation"}
LEVELS = {"low", "normal", "high"}


class ModelRouterError(LLMError):
    """No eligible model could answer. Safe message; callers send the item to human review."""


@dataclass(frozen=True)
class TaskProfile:
    task: str
    complexity: str = "normal"
    risk: str = "normal"
    agent: str = ""


def choose_tier(profile: TaskProfile) -> tuple[str, str]:
    """Return (tier, reason). Unknown tasks are treated as complex (safer, not cheaper)."""
    if profile.task in FRONTIER_TASKS:
        return FRONTIER, f"task {profile.task} needs the Frontier model"
    if profile.complexity == "high" or profile.risk == "high":
        return FRONTIER, "high complexity or risk"
    if profile.task in SIMPLE_TASKS:
        return SIMPLE, f"routine task {profile.task}"
    return FRONTIER, f"unknown task {profile.task}; using Frontier"


class ModelRouter:
    """Same ``complete_json(system, user, purpose=...)`` interface as the old LLM client."""

    def __init__(self, clients: dict[str, Any], config: ModelsConfig | None = None, sleep=time.sleep):
        self.clients = {tier: c for tier, c in clients.items() if c is not None}
        self.config = config or ModelsConfig.from_env()
        self._sleep = sleep
        self._lock = threading.Lock()
        self.usage_records: list[dict] = []   # same shape as LLMClient.usage_records, plus tier
        self.events: list[dict] = []          # one entry per model attempt (no prompts/keys)
        self.counters = {"calls": 0, "retries": 0, "fallbacks": 0, "failures": 0, SIMPLE: 0, FRONTIER: 0}
        self.last_usage: dict = {}

    # -- public --------------------------------------------------------------
    def complete_json(self, system_prompt, user_prompt, purpose="unspecified", *, complexity="normal",
                      risk="normal", agent="", task=None, correlation_id=""):
        if complexity not in LEVELS or risk not in LEVELS:
            raise ValueError("complexity and risk must be low, normal or high")
        profile = TaskProfile(task or PURPOSE_TO_TASK.get(purpose, purpose), complexity, risk, agent)
        tier, reason = choose_tier(profile)
        with self._lock:
            self.counters["calls"] += 1
        order = [tier]
        if tier == SIMPLE and self.config.fallback_to_frontier:
            order.append(FRONTIER)
        last_error: Exception | None = None
        tried: list[str] = []
        for position, name in enumerate(order):
            client = self.clients.get(name)
            if client is None:
                self._event(name, profile, correlation_id, "unavailable", 0.0, error="tier not configured")
                last_error = ModelRouterError(f"{name} model is not configured")
                continue
            tried.append(name)
            if position > 0:
                with self._lock:
                    self.counters["fallbacks"] += 1
                logger.warning("model_fallback task=%s from=%s to=%s correlation_id=%s",
                               profile.task, order[0], name, correlation_id or "-")
            try:
                return self._call_with_retries(client, name, profile, system_prompt, user_prompt, purpose,
                                               correlation_id, fallback=position > 0, reason=reason)
            except LLMError as error:
                last_error = error
        with self._lock:
            self.counters["failures"] += 1
        raise ModelRouterError(
            "No model could answer (" + (", ".join(tried) if tried else "none configured") + "); needs human review"
        ) from last_error

    def metrics(self) -> dict:
        return dict(self.counters)

    # -- internals -----------------------------------------------------------
    def _call_with_retries(self, client, tier, profile, system_prompt, user_prompt, purpose, correlation_id,
                           fallback, reason):
        attempts = self.config.max_retries + 1
        for attempt in range(1, attempts + 1):
            started = time.monotonic()
            try:
                answer = client.complete_json(system_prompt, user_prompt, purpose=purpose)
            except Exception as error:  # noqa: BLE001 - classified below, never leaks details
                seconds = time.monotonic() - started
                transient = bool(getattr(error, "transient", False))
                self._event(tier, profile, correlation_id, "error", seconds, attempt=attempt,
                            fallback=fallback, error=type(error).__name__)
                if transient and attempt < attempts:
                    with self._lock:
                        self.counters["retries"] += 1
                    self._sleep(0.5 * attempt)
                    continue
                if isinstance(error, LLMError):
                    raise
                raise ModelRouterError(f"{tier} model call failed") from error
            seconds = time.monotonic() - started
            usage = self._usage(client, tier)
            self.last_usage = usage
            with self._lock:
                self.counters[tier] += 1
                self.usage_records.append({"purpose": purpose, "tier": tier, "prompt_tokens": usage["prompt_tokens"],
                                           "completion_tokens": usage["completion_tokens"], "cost": usage["cost"]})
            self._event(tier, profile, correlation_id, "ok", seconds, attempt=attempt, fallback=fallback,
                        usage=usage, reason=reason)
            return answer
        raise ModelRouterError(f"{tier} model unavailable")  # pragma: no cover

    def _usage(self, client, tier) -> dict:
        raw = getattr(client, "last_usage", None) or {}
        pt, ct = raw.get("prompt_tokens"), raw.get("completion_tokens")
        cost = raw.get("cost")
        if cost is None and pt is not None and ct is not None:
            cfg: TierConfig = self.config.tier(tier)
            if cfg.price_input_per_1k is not None and cfg.price_output_per_1k is not None:
                cost = (cfg.price_input_per_1k * pt + cfg.price_output_per_1k * ct) / 1000
        return {"prompt_tokens": pt, "completion_tokens": ct, "cost": None if cost is None else float(cost)}

    def _event(self, tier, profile, correlation_id, status, seconds, attempt=1, fallback=False, error=None,
               usage=None, reason=""):
        event = {"tier": tier, "task": profile.task, "agent": profile.agent or None, "status": status,
                 "attempt": attempt, "fallback": fallback, "seconds": round(seconds, 3),
                 "correlation_id": correlation_id or None, "error": error, "reason": reason or None,
                 **({"usage": usage} if usage else {})}
        with self._lock:
            self.events.append(event)
            del self.events[:-500]  # bounded memory
        logger.info("model_call %s", event)


# -- construction ------------------------------------------------------------
def build_router(config: ModelsConfig | None = None) -> ModelRouter:
    """Build a router whose clients are real HTTP clients for each *configured* tier."""
    from agents.collections.llm_client import LLMClient

    from .deployment_config import chat_completions_url, endpoint_style

    config = config or ModelsConfig.from_env()
    clients: dict[str, Any] = {}
    for name in (SIMPLE, FRONTIER):
        tier = config.tier(name)
        if not tier.configured:
            continue
        foundry = tier.as_foundry()
        try:
            url = chat_completions_url(foundry)
        except ValueError as error:
            raise LLMError(str(error).replace("AZURE_AI_FOUNDRY_ENDPOINT", f"{name.upper()}_MODEL_ENDPOINT")) from None
        clients[name] = LLMClient(
            endpoint=url, api_key=tier.api_key,
            model="" if endpoint_style(foundry) == "azure_openai" else tier.deployment,
            timeout=tier.timeout_seconds, max_retries=0,  # retries are done by the router
        )
    return ModelRouter(clients, config)

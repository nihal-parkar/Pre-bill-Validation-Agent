"""Adapters between Azure AI Foundry and the rest of BillGuard.

* ``FoundryJSONClient`` has the same ``complete_json(system, user, purpose)``
  interface as ``agents.collections.llm_client`` so Pre-Bill/Collections LLM code
  can use Foundry unchanged.
* ``get_adk_model()`` builds a Google ADK model through ADK's LiteLlm wrapper
  (``azure/<deployment>``), because ADK has no native Azure OpenAI class. It is
  created lazily so agents can be constructed without credentials.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from . import tracing
from .deployment_config import chat_completions_url
from .model_config import FoundryConfig, TierConfig


class FoundryError(Exception):
    """Safe error: never contains keys or prompts. ``transient`` marks retryable failures."""

    def __init__(self, message: str = "", transient: bool = False):
        super().__init__(message)
        self.transient = transient


class FoundryJSONClient:
    def __init__(self, config: FoundryConfig | None = None, transport: httpx.BaseTransport | None = None):
        self.config = config or FoundryConfig.from_env()
        self._transport = transport
        self.usage_records: list[dict] = []

    def _post(self, body: dict) -> dict:
        missing = self.config.missing()
        if missing:
            raise FoundryError("Foundry is not configured; missing: " + ", ".join(missing))
        url = chat_completions_url(self.config)
        headers = {"api-key": self.config.api_key, "Content-Type": "application/json"}
        try:
            with httpx.Client(timeout=self.config.timeout_seconds, transport=self._transport) as client:
                response = client.post(url, headers=headers, json=body)
        except httpx.TimeoutException as error:
            raise FoundryError("Foundry request timed out", transient=True) from error
        except httpx.HTTPError as error:
            raise FoundryError("Could not reach Foundry endpoint", transient=True) from error
        if response.status_code >= 400:
            raise FoundryError(f"Foundry request rejected (HTTP {response.status_code})",
                               transient=response.status_code in {429, 500, 502, 503, 504})
        try:
            return response.json()
        except ValueError as error:
            raise FoundryError("Foundry returned an unreadable response") from error

    def complete_json(self, system_prompt: str, user_prompt: str, purpose: str = "unspecified") -> dict[str, Any]:
        body = {"messages": [{"role": "system", "content": system_prompt},
                             {"role": "user", "content": user_prompt}],
                "temperature": 0, "response_format": {"type": "json_object"}}
        if "openai.azure.com" not in self.config.endpoint:
            body["model"] = self.config.deployment
        with tracing.span("foundry.complete_json", purpose=purpose, deployment=self.config.deployment) as sp:
            data = self._post(body)
            usage = data.get("usage") or {}
            sp["prompt_tokens"] = usage.get("prompt_tokens")
            sp["completion_tokens"] = usage.get("completion_tokens")
            self.usage_records.append({"purpose": purpose, "prompt_tokens": usage.get("prompt_tokens"),
                                       "completion_tokens": usage.get("completion_tokens"), "cost": None})
            try:
                parsed = json.loads(data["choices"][0]["message"]["content"])
            except (KeyError, IndexError, TypeError, ValueError) as error:
                raise FoundryError("Model did not return valid JSON") from error
            if not isinstance(parsed, dict):
                raise FoundryError("Model JSON was not an object")
            return parsed

    def ping(self) -> str:
        """One tiny completion used by the connectivity check."""
        data = self._post({"messages": [{"role": "user", "content": "Reply with the single word: pong"}],
                           "max_tokens": 5, **({} if "openai.azure.com" in self.config.endpoint
                                                else {"model": self.config.deployment})})
        return str(data["choices"][0]["message"]["content"]).strip()


def get_adk_model(config: "FoundryConfig | None" = None, tier: str | None = None):
    """Return a Google ADK LiteLlm model for the Foundry deployment.

    Compatibility: ADK accepts ``LiteLlm(model="azure/<deployment>", api_base=…,
    api_key=…, api_version=…)``. Raises FoundryError (listing missing variables)
    instead of guessing. Only valid for Azure OpenAI style endpoints.
    """
    if config is None and tier:
        tier_config = TierConfig.from_env(tier)
        if tier_config.missing():
            raise FoundryError(f"{tier} model is not configured; missing: " + ", ".join(tier_config.missing()))
        config = tier_config.as_foundry()
    config = config or FoundryConfig.from_env()
    if config.missing():
        raise FoundryError("Foundry is not configured; missing: " + ", ".join(config.missing()))
    from google.adk.models.lite_llm import LiteLlm

    return LiteLlm(model=f"azure/{config.deployment}", api_base=config.endpoint,
                   api_key=config.api_key, api_version=config.api_version)

"""Azure AI Foundry model settings, read from environment variables only.

Nothing here is invented: if a value is missing, ``missing()`` names the variable.
Variables (the repo's existing LLM_* names are accepted as a fallback because
agents/collections/llm_client.py already speaks the same chat-completions protocol):

    AZURE_AI_FOUNDRY_ENDPOINT     e.g. https://<resource>.openai.azure.com  (from your Foundry portal)
    AZURE_AI_FOUNDRY_API_KEY      secret key (never commit)
    AZURE_AI_FOUNDRY_DEPLOYMENT   the *deployment name* of your model
    AZURE_AI_FOUNDRY_API_VERSION  e.g. 2024-10-21 (only for Azure OpenAI style endpoints)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class FoundryConfig:
    endpoint: str = ""
    api_key: str = field(default="", repr=False)  # never shown in repr/logs
    deployment: str = ""
    api_version: str = "2024-10-21"
    timeout_seconds: float = 30.0

    @classmethod
    def from_env(cls) -> "FoundryConfig":
        env = os.environ.get
        return cls(
            endpoint=(env("AZURE_AI_FOUNDRY_ENDPOINT") or "").strip(),
            api_key=(env("AZURE_AI_FOUNDRY_API_KEY") or env("LLM_API_KEY") or "").strip(),
            deployment=(env("AZURE_AI_FOUNDRY_DEPLOYMENT") or env("LLM_MODEL") or "").strip(),
            api_version=(env("AZURE_AI_FOUNDRY_API_VERSION") or "2024-10-21").strip(),
            timeout_seconds=float(env("AZURE_AI_FOUNDRY_TIMEOUT_SECONDS") or 30),
        )

    def missing(self) -> list[str]:
        names = []
        if not self.endpoint:
            names.append("AZURE_AI_FOUNDRY_ENDPOINT")
        if not self.api_key:
            names.append("AZURE_AI_FOUNDRY_API_KEY")
        if not self.deployment:
            names.append("AZURE_AI_FOUNDRY_DEPLOYMENT")
        return names

    @property
    def configured(self) -> bool:
        return not self.missing()


# ---------------------------------------------------------------------------
# Two-tier model configuration (Simple + Frontier). One config system for all
# callers: ADK agents, Pre-Bill, Collections and the LLM client all read it here.
#
#   SIMPLE_MODEL_ENDPOINT / _API_KEY / _DEPLOYMENT / _API_VERSION
#   FRONTIER_MODEL_ENDPOINT / _API_KEY / _DEPLOYMENT / _API_VERSION
#   optional: <TIER>_MODEL_TIMEOUT_SECONDS, <TIER>_MODEL_PRICE_INPUT_PER_1K,
#             <TIER>_MODEL_PRICE_OUTPUT_PER_1K
#   policy:   MODEL_FALLBACK_TO_FRONTIER (default true), MODEL_MAX_RETRIES (default 1)
#
# No model names or providers are assumed. The Simple tier falls back to the older
# AZURE_AI_FOUNDRY_* / LLM_* variables so existing setups keep working.
# ---------------------------------------------------------------------------

SIMPLE = "simple"
FRONTIER = "frontier"
TIERS = (SIMPLE, FRONTIER)


def _number(name: str, default: float | None) -> float | None:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if value < 0:
        raise ValueError(f"{name} must be zero or more")
    return value


@dataclass(frozen=True)
class TierConfig:
    tier: str
    endpoint: str = ""
    api_key: str = field(default="", repr=False)
    deployment: str = ""
    api_version: str = "2024-10-21"
    timeout_seconds: float = 30.0
    price_input_per_1k: float | None = None
    price_output_per_1k: float | None = None

    @property
    def _prefix(self) -> str:
        return f"{self.tier.upper()}_MODEL"

    def missing(self) -> list[str]:
        names = []
        if not self.endpoint:
            names.append(f"{self._prefix}_ENDPOINT")
        if not self.api_key:
            names.append(f"{self._prefix}_API_KEY")
        if not self.deployment:
            names.append(f"{self._prefix}_DEPLOYMENT")
        return names

    @property
    def configured(self) -> bool:
        return not self.missing()

    def as_foundry(self) -> FoundryConfig:
        """Same values as a FoundryConfig, so URL building/ADK helpers are reused."""
        return FoundryConfig(self.endpoint, self.api_key, self.deployment, self.api_version, self.timeout_seconds)

    @classmethod
    def from_env(cls, tier: str) -> "TierConfig":
        if tier not in TIERS:
            raise ValueError(f"unknown model tier: {tier}")
        env = lambda name: (os.environ.get(name) or "").strip()  # noqa: E731
        p = f"{tier.upper()}_MODEL"
        legacy = tier == SIMPLE
        legacy_prices = (_number("LLM_PRICE_INPUT_PER_1K", None), _number("LLM_PRICE_OUTPUT_PER_1K", None)) if legacy else (None, None)
        return cls(
            tier=tier,
            endpoint=env(f"{p}_ENDPOINT") or (env("AZURE_AI_FOUNDRY_ENDPOINT") if legacy else ""),
            api_key=env(f"{p}_API_KEY") or ((env("AZURE_AI_FOUNDRY_API_KEY") or env("LLM_API_KEY")) if legacy else ""),
            deployment=env(f"{p}_DEPLOYMENT") or ((env("AZURE_AI_FOUNDRY_DEPLOYMENT") or env("LLM_MODEL")) if legacy else ""),
            api_version=env(f"{p}_API_VERSION") or (env("AZURE_AI_FOUNDRY_API_VERSION") if legacy else "") or "2024-10-21",
            timeout_seconds=_number(f"{p}_TIMEOUT_SECONDS", 30.0) or 30.0,
            price_input_per_1k=_number(f"{p}_PRICE_INPUT_PER_1K", legacy_prices[0]),
            price_output_per_1k=_number(f"{p}_PRICE_OUTPUT_PER_1K", legacy_prices[1]),
        )


def _flag(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class ModelsConfig:
    simple: TierConfig
    frontier: TierConfig
    fallback_to_frontier: bool = True
    max_retries: int = 1  # extra attempts on a transient failure, per tier

    @classmethod
    def from_env(cls) -> "ModelsConfig":
        try:
            retries = int((os.environ.get("MODEL_MAX_RETRIES") or "1").strip())
        except ValueError:
            raise ValueError("MODEL_MAX_RETRIES must be a whole number") from None
        return cls(simple=TierConfig.from_env(SIMPLE), frontier=TierConfig.from_env(FRONTIER),
                   fallback_to_frontier=_flag("MODEL_FALLBACK_TO_FRONTIER", True), max_retries=max(0, retries))

    def tier(self, name: str) -> TierConfig:
        return self.simple if name == SIMPLE else self.frontier

    @property
    def any_configured(self) -> bool:
        return self.simple.configured or self.frontier.configured

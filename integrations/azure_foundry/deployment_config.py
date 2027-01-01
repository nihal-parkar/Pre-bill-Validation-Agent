"""Deployment-level settings: which endpoint style, URL building and safety checks."""

from __future__ import annotations

from urllib.parse import urlparse

from .model_config import FoundryConfig


def endpoint_style(config: FoundryConfig) -> str:
    """'azure_openai' (…openai.azure.com), 'foundry_models' (…services.ai.azure.com) or 'other'."""
    host = urlparse(config.endpoint).netloc.lower()
    if host.endswith("openai.azure.com"):
        return "azure_openai"
    if host.endswith("services.ai.azure.com") or host.endswith("models.ai.azure.com"):
        return "foundry_models"
    return "other"


def chat_completions_url(config: FoundryConfig) -> str:
    """Full chat-completions URL. https is mandatory; nothing is guessed when unset."""
    if not config.endpoint.startswith("https://"):
        raise ValueError("AZURE_AI_FOUNDRY_ENDPOINT must start with https://")
    base = config.endpoint.rstrip("/")
    style = endpoint_style(config)
    if style == "azure_openai":
        return f"{base}/openai/deployments/{config.deployment}/chat/completions?api-version={config.api_version}"
    if style == "foundry_models":
        return f"{base}/models/chat/completions?api-version={config.api_version}"
    return base  # caller supplied a full URL (e.g. via LLM_ENDPOINT)


def describe(config: FoundryConfig) -> dict:
    """Safe summary for logs/diagnostics (no key)."""
    return {"configured": config.configured, "missing": config.missing(),
            "endpoint_style": endpoint_style(config) if config.endpoint else None,
            "deployment": config.deployment or None, "api_version": config.api_version}

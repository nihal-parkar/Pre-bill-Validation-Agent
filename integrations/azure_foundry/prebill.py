"""Prebill adapter: lets the existing LLMPrebillAgent use the model router.

The agent calls ``client.complete_json(system, user, purpose=...)`` once per
independent evaluation. This adapter keeps that signature, works out the routing
signals from the same JSON the agent sends, and routes each call on its own. It
never inspects or changes the agent's decision; it only returns the model's JSON.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Callable

from .client import FoundryClient, FoundryOptions
from .errors import FoundryConfigurationError
from .router import RoutedResult, SignalRouter
from .routing import ComplexitySignals, signals_from_record
from .usability import prebill_output_problem

logger = logging.getLogger("integrations.azure_foundry.prebill")

class RoutedPrebillClient:
    def __init__(
        self,
        router: SignalRouter,
        on_route: Callable[[RoutedResult], None] | None = None,
    ):
        self._router = router
        self._on_route = on_route

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        purpose: str = "unspecified",
        *,
        requires_high_reasoning: bool = False,
    ) -> dict[str, Any]:
        signals: ComplexitySignals | None = None
        invoice_id: str | None = None
        validator = None
        try:
            record = json.loads(user_prompt)
            if not isinstance(record, dict):
                raise ValueError("not an object")
        except ValueError:
            logger.warning("routing signals unavailable purpose=%s: input is not JSON", purpose)
        else:
            signals = signals_from_record(record)
            invoice_id = record.get("invoice_id")
        if purpose == "prebill":
            validator = lambda data: prebill_output_problem(data, invoice_id)  # noqa: E731
        elif signals is not None:
            logger.warning("routing signals ignored purpose=%s: not a prebill call", purpose)
            signals = None

        routed = self._router.route_json(
            system_prompt,
            user_prompt,
            purpose=purpose,
            signals=signals,
            requires_high_reasoning=requires_high_reasoning,
            validator=validator,
        )
        logger.info(
            "routed purpose=%s tier=%s escalated=%s reasons=%s attempts=%s",
            purpose,
            routed.tier_used,
            routed.escalated,
            ",".join(routed.decision.reasons) or "-",
            ",".join(f"{a.tier}:{a.outcome}" for a in routed.attempts),
        )
        if self._on_route is not None:
            self._on_route(routed)
        data = dict(routed.data)
        successful_attempts = [
            attempt for attempt in routed.attempts if attempt.outcome == "ok"
        ]
        data["_billguard_model_metadata"] = {
            "provider": "azure_ai_foundry",
            "tier": routed.tier_used,
            "deployment": (
                successful_attempts[-1].deployment
                if successful_attempts
                else None
            ),
            "escalated": routed.escalated,
            "attempts": [
                {
                    "tier": attempt.tier,
                    "deployment": attempt.deployment,
                    "outcome": attempt.outcome,
                }
                for attempt in routed.attempts
            ],
        }
        return data


_cache_lock = threading.Lock()
_cached_client: Any = None
PROVIDER_VARIABLE = "BILLGUARD_PREBILL_PROVIDER"  # "foundry" (default) or "legacy" (explicit opt-in)


def _load_settings() -> Any:
    """Foundry settings from the backend's existing loader (backend/app/config.py).

    Raises FoundryConfigurationError (names of missing variables only) if the loader
    is unavailable or settings are incomplete. There is no silent substitute.
    """
    try:
        from app.config import FoundryConfigurationError as BackendConfigError
        from app.config import get_foundry_settings
    except ImportError:
        raise FoundryConfigurationError(
            "Foundry settings loader (backend app.config) is not importable; "
            "run with the backend on the import path"
        ) from None
    try:
        return get_foundry_settings()
    except BackendConfigError as error:
        raise FoundryConfigurationError(str(error)) from None


def get_prebill_client() -> Any:
    """Process-wide prebill client, built once.

    Default: the Foundry two-tier signal router. If Foundry is not (fully) configured
    this raises FoundryConfigurationError, which LLMPrebillAgent turns into a hold for
    manual review; it never quietly uses another provider. The older single-model
    client is used only when BILLGUARD_PREBILL_PROVIDER=legacy is set explicitly.
    """
    global _cached_client
    with _cache_lock:
        if _cached_client is None:
            provider = (os.environ.get(PROVIDER_VARIABLE) or "foundry").strip().lower()
            if provider == "legacy":
                hosted_markers = (
                    "IDENTITY_ENDPOINT",
                    "MSI_ENDPOINT",
                    "WEBSITE_INSTANCE_ID",
                    "CONTAINER_APP_NAME",
                )
                if any(os.environ.get(name) for name in hosted_markers):
                    raise FoundryConfigurationError(
                        "The legacy pre-bill provider is prohibited outside local development."
                    )
                from agents.collections.llm_client import get_client

                logger.warning("%s=legacy: prebill uses the legacy LLM client", PROVIDER_VARIABLE)
                _cached_client = get_client()
            elif provider == "foundry":
                try:
                    settings = _load_settings()
                except FoundryConfigurationError as error:
                    logger.error("prebill model not configured: %s", error)
                    raise
                if settings is None:
                    raise FoundryConfigurationError(
                        "Foundry settings loader returned no configuration"
                    )
                client = FoundryClient(settings, FoundryOptions.from_env())
                _cached_client = RoutedPrebillClient(SignalRouter(client))
                logger.info("Foundry two-tier signal router configured")
            else:
                raise FoundryConfigurationError(f"{PROVIDER_VARIABLE} must be 'foundry' or 'legacy'")
        return _cached_client


def reset_prebill_client_cache() -> None:
    """For tests."""
    global _cached_client
    with _cache_lock:
        _cached_client = None

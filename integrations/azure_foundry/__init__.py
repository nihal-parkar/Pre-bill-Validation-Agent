"""Azure AI Foundry integration for BillGuard (client; routing is added separately)."""

from .client import (
    FoundryClient,
    FoundryOptions,
    FoundryResult,
    ModelProfile,
    Tier,
)
from .router import Attempt, SignalRouter, RoutedResult
from .routing import (
    ComplexitySignals,
    RoutingDecision,
    RoutingThresholds,
    decide_tier,
    signals_from_record,
)
from .usability import prebill_output_problem
from .errors import (
    FoundryConfigurationError,
    FoundryError,
    FoundryOutputError,
    FoundryRequestError,
    FoundrySDKUnavailableError,
    FoundryTimeoutError,
)
from .model_router import ModelRouter, ModelRouterError

__all__ = [
    "Attempt",
    "ComplexitySignals",
    "SignalRouter",
    "RoutedResult",
    "RoutingDecision",
    "RoutingThresholds",
    "decide_tier",
    "prebill_output_problem",
    "signals_from_record",
    "FoundryClient",
    "FoundryConfigurationError",
    "FoundryError",
    "FoundryOptions",
    "FoundryOutputError",
    "FoundryRequestError",
    "FoundryResult",
    "FoundrySDKUnavailableError",
    "FoundryTimeoutError",
    "ModelProfile",
    "ModelRouter",
    "ModelRouterError",
    "Tier",
]

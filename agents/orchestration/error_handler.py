"""Retries, timeouts and structured errors. Failures go to human review, never to approval."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

logger = logging.getLogger("billguard.orchestration")

RETRYABLE_HINTS = ("timed out", "could not reach", "http 429", "http 502", "http 503", "http 504", "rate limit")


def error_response(code: str, message: str, retryable: bool = False) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message, "retryable": retryable},
            "needs_human_review": True}


def classify_error(error: BaseException) -> dict[str, Any]:
    text = str(error)
    if isinstance(error, (asyncio.TimeoutError, TimeoutError)) or "timed out" in text.lower():
        return error_response("timeout", "The operation timed out.", True)
    if any(h in text.lower() for h in RETRYABLE_HINTS):
        return error_response("tool_unavailable", "A tool or the backend was temporarily unavailable.", True)
    if "model" in text.lower() and ("not configured" in text.lower() or "foundry" in text.lower()):
        return error_response("model_error", "The language model is not available or not configured.", False)
    return error_response("tool_error", "A tool call failed.", False)


async def with_retries(call: Callable[[], Awaitable[Any]], *, attempts: int = 3, base_delay: float = 0.5,
                       timeout: float = 60.0, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> Any:
    """Run ``call`` with a timeout; retry transient failures with exponential backoff."""
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await asyncio.wait_for(call(), timeout=timeout)
        except Exception as error:  # noqa: BLE001
            last = error
            info = classify_error(error)
            logger.warning("tool_call_failed attempt=%d code=%s", attempt, info["error"]["code"])
            if not info["error"]["retryable"] or attempt == attempts:
                break
            await sleep(base_delay * 2 ** (attempt - 1))
    assert last is not None
    raise last

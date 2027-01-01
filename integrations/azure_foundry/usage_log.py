"""Optional, privacy-safe log of every LLM call (JSON Lines).

Off by default. Turn it on with ``LLM_USAGE_LOG_PATH=reports/benchmarks/usage.jsonl``.
A record holds numbers and ids only: no prompt, no answer, no customer data. Invoice ids are
replaced by a salted hash (set ``LLM_USAGE_HASH_SALT`` so hashes cannot be guessed).
A logging problem is reported as a warning and never breaks the model call.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import logging
import os
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator

logger = logging.getLogger("integrations.azure_foundry.usage_log")

_reference: contextvars.ContextVar[str | None] = contextvars.ContextVar("llm_usage_reference", default=None)
_attempt: contextvars.ContextVar[int] = contextvars.ContextVar("llm_usage_attempt", default=1)
_capture: contextvars.ContextVar[list | None] = contextvars.ContextVar("llm_usage_capture", default=None)


@dataclass(frozen=True)
class UsageRecord:
    timestamp: str
    deployment: str
    model: str | None
    provider: str
    tier: str | None
    purpose: str
    input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    latency_seconds: float
    attempt_number: int  # 1 = first call; 2 = a retry/escalation of the same request
    reference: str | None  # salted hash of the invoice/evaluation id
    usage_source: str = "provider_reported"


def safe_reference(identifier: str | None) -> str | None:
    """Privacy-safe, stable reference for an invoice or evaluation id."""
    if not identifier:
        return None
    salt = os.getenv("LLM_USAGE_HASH_SALT", "")
    return hashlib.sha256(f"{salt}|{identifier}".encode()).hexdigest()[:16]


@contextlib.contextmanager
def reference_context(identifier: str | None) -> Iterator[None]:
    """Tag every model call made inside the ``with`` block with this invoice/evaluation."""
    token = _reference.set(safe_reference(identifier))
    try:
        yield
    finally:
        _reference.reset(token)


@contextlib.contextmanager
def attempt_context(number: int) -> Iterator[None]:
    token = _attempt.set(number)
    try:
        yield
    finally:
        _attempt.reset(token)


@contextlib.contextmanager
def capture_usage() -> Iterator[list]:
    """Collect the UsageRecord of every model call made inside the ``with`` block (in memory).

    Works even when the log file is switched off, so the learning layer can store the exact calls
    that produced one prediction. Nothing is written anywhere by this function.
    """
    calls: list = []
    token = _capture.set(calls)
    try:
        yield calls
    finally:
        _capture.reset(token)


def log_path() -> Path | None:
    raw = os.getenv("LLM_USAGE_LOG_PATH", "").strip()
    return Path(raw) if raw else None


def record_call(*, deployment: str, tier: str | None, purpose: str, input_tokens: int | None,
                cached_input_tokens: int | None, output_tokens: int | None, latency_seconds: float,
                model: str | None = None, provider: str = "azure_openai") -> UsageRecord | None:
    """Append one record when logging is enabled. Returns the record, or None when disabled/failed."""
    path, captured = log_path(), _capture.get()
    if path is None and captured is None:
        return None
    total = None if input_tokens is None or output_tokens is None else input_tokens + output_tokens
    record = UsageRecord(datetime.now(UTC).isoformat(), deployment, model or deployment, provider, tier,
                         purpose, input_tokens, cached_input_tokens, output_tokens, total,
                         round(latency_seconds, 3), _attempt.get(), _reference.get())
    if captured is not None:
        captured.append(record)
    if path is None:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(record)) + "\n")
    except OSError as error:
        logger.warning("usage log not written: %s", type(error).__name__)
        return None
    return record


def read_records(path: Path | str) -> list[dict]:
    """Read a usage log; unreadable lines are skipped and counted by the caller via length."""
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            logger.warning("skipping an unreadable usage-log line")
    return rows

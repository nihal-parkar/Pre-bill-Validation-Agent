"""Shared helpers and error types for the continuous-learning package."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
FINAL_OUTCOMES = ("valid", "discrepancy")
OWNER_DECISIONS = ("agrees", "disagrees")
MIN_EXPLANATION = 10
MAX_EXPLANATION = 500
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class LearningError(ValueError):
    """Base class: the request was understood but cannot be accepted."""


class LearningNotFoundError(LearningError):
    """The invoice, prediction, dataset or model does not exist."""


class LearningValidationError(LearningError):
    """The input is inconsistent (wrong invoice, unknown code, bad label...)."""


class LearningDuplicateError(LearningError):
    """The same thing was already recorded."""


class LearningStateError(LearningError):
    """The object is not in a state that allows this action."""


class LearningNotAllowedError(LearningError):
    """The caller may not do this (for example an agent deciding a model promotion)."""


def now() -> str:
    return datetime.now(UTC).isoformat()


def stable_hash(payload: Any, length: int = 16) -> str:
    """Hash of any JSON-able value; identical content always gives the identical hash."""
    text = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def clean_text(value: str | None, limit: int = MAX_EXPLANATION) -> str | None:
    """Trim, remove control characters, refuse over-long text."""
    if value is None:
        return None
    cleaned = _CONTROL.sub("", value).strip()
    if len(cleaned) > limit:
        raise LearningValidationError(f"Text must be at most {limit} characters.")
    return cleaned or None


def file_version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def rules_version() -> str:
    """Version of the deterministic rules = hash of the rules engine source."""
    return file_version(ROOT / "agents" / "prebill" / "rules_engine.py")


def prompt_version() -> str:
    """Version of the LLM prompt = hash of the prompt source file."""
    return file_version(ROOT / "agents" / "prebill" / "llm_agent.py")


def is_agent_identity(owner: str | None) -> bool:
    """Agents and system jobs can never be 'the owner' (they may not verify labels or promote models)."""
    return not owner or owner.startswith(("system:", "agent"))

"""Fail-closed configuration checks for production (BILLGUARD_ENV=production)."""

from __future__ import annotations

import os

PLACEHOLDER_PREFIXES = ("change-me", "changeme", "example", "test", "password", "secret", "your_")


class InsecureConfiguration(RuntimeError):
    """Production was requested with missing or placeholder secrets. The message lists names only."""


def is_production(environ=None) -> bool:
    return ((environ or os.environ).get("BILLGUARD_ENV") or "").strip().lower() in {"production", "prod"}


def validate_production_settings(environ=None) -> None:
    env = environ or os.environ
    if not is_production(env):
        return
    problems: list[str] = []
    mode = (env.get("AUTH_MODE") or "api_key").strip().lower()
    if mode == "api_key":
        required = ("BILLGUARD_API_KEY", "BILLGUARD_AGENT_API_KEY", "OWNER_PASSWORD", "BILLGUARD_SESSION_SECRET")
        for name in required:
            value = (env.get(name) or "").strip()
            if not value:
                problems.append(f"{name} is not set")
            elif value.lower().startswith(PLACEHOLDER_PREFIXES):
                problems.append(f"{name} still has a placeholder value")
        secret = (env.get("BILLGUARD_SESSION_SECRET") or "")
        if secret and len(secret) < 32:
            problems.append("BILLGUARD_SESSION_SECRET must be at least 32 characters")
        if (env.get("BILLGUARD_API_KEY") or "x") == (env.get("BILLGUARD_AGENT_API_KEY") or "y"):
            problems.append("BILLGUARD_API_KEY and BILLGUARD_AGENT_API_KEY must differ")
    if "*" in (env.get("CORS_ALLOWED_ORIGINS") or ""):
        problems.append("CORS_ALLOWED_ORIGINS must not contain '*'")
    if problems:
        raise InsecureConfiguration("Unsafe production configuration: " + "; ".join(problems))

"""Short-lived signed owner session tokens (local/dev API-key mode).

The browser never holds an API key. The owner logs in with email + password and
receives an HMAC-signed token that carries only their identity and expiry.
In Entra mode this is unused; real Entra bearer tokens are verified instead.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

PREFIX = "bgs1"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_token(owner_email: str, secret: str, ttl_seconds: int) -> tuple[str, int]:
    expires = int(time.time()) + ttl_seconds
    payload = _b64(json.dumps({"sub": owner_email, "exp": expires}).encode())
    signature = _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
    return f"{PREFIX}.{payload}.{signature}", expires


def verify_token(token: str, secret: str) -> str | None:
    """Return the owner email for a valid, unexpired token, otherwise None."""
    try:
        prefix, payload, signature = token.split(".")
        if prefix != PREFIX:
            return None
        expected = _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            return None
        data = json.loads(_unb64(payload))
        if int(data["exp"]) < time.time():
            return None
        return str(data["sub"])
    except (ValueError, KeyError, TypeError):
        return None

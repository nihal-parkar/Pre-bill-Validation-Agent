"""FastAPI dependencies that authenticate and authorize each request."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from hmac import compare_digest
from typing import Callable

from fastapi import HTTPException, Request, Security
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from app.auth.entra import (
    AuthServiceUnavailableError,
    EntraTokenValidator,
    TokenValidationError,
)
from app.auth import session
from app.auth.principal import (
    AGENT_PRINCIPAL,
    API_KEY_PRINCIPAL,
    Capability,
    Principal,
)
from app.auth.settings import AuthMode

logger = logging.getLogger("billguard.auth")

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
bearer_scheme = HTTPBearer(auto_error=False, scheme_name="EntraBearer")

_BEARER_CHALLENGE = {"WWW-Authenticate": 'Bearer error="invalid_token"'}


@dataclass
class AuthContext:
    """Per-application authentication state stored on ``app.state.auth``."""

    mode: AuthMode
    api_key: str | None = None
    validator: EntraTokenValidator | None = None
    agent_key: str | None = None
    session_secret: str | None = None
    owner_email: str = ""


def _authenticate(
    request: Request,
    api_key: str | None,
    bearer: HTTPAuthorizationCredentials | None,
) -> Principal:
    context: AuthContext = request.app.state.auth

    if context.mode is AuthMode.API_KEY:
        # An owner session token (issued by /auth/login) identifies the human owner.
        if bearer is not None and bearer.scheme.lower() == "bearer" and context.session_secret:
            owner = session.verify_token(bearer.credentials, context.session_secret)
            if owner is None:
                logger.warning(
                    "Authentication denied mode=api_key reason=invalid_owner_session"
                )
                raise HTTPException(
                    status_code=401,
                    detail="The session token is invalid or expired.",
                    headers=_BEARER_CHALLENGE,
                )
            return Principal(
                kind="user",
                subject=owner,
                identity=owner,
                emails=frozenset({owner.casefold()}),
                capabilities=frozenset(Capability),
            )
        if api_key and context.agent_key and compare_digest(
            api_key.encode("utf-8"), context.agent_key.encode("utf-8")
        ):
            return AGENT_PRINCIPAL
        if not context.api_key and not context.agent_key and not context.session_secret:
            raise HTTPException(
                status_code=503,
                detail="API access is disabled until BILLGUARD_API_KEY is configured.",
            )
        if not context.api_key:
            raise HTTPException(
                status_code=503,
                detail="API access is disabled until BILLGUARD_API_KEY is configured.",
            )
        if not api_key or not compare_digest(
            api_key.encode("utf-8"), context.api_key.encode("utf-8")
        ):
            logger.warning(
                "Authentication denied mode=api_key reason=invalid_credentials"
            )
            raise HTTPException(status_code=401, detail="A valid X-API-Key is required.")
        return API_KEY_PRINCIPAL

    # Entra mode: only a verified bearer token is accepted. X-API-Key is ignored.
    if context.validator is None:
        raise HTTPException(status_code=503, detail="Authentication is not available.")
    if bearer is None or bearer.scheme.lower() != "bearer" or not bearer.credentials:
        logger.warning("Authentication denied mode=entra reason=bearer_required")
        raise HTTPException(
            status_code=401,
            detail="A valid Bearer access token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return context.validator.validate(bearer.credentials)
    except TokenValidationError as error:
        logger.warning("Rejected access token: %s", error.reason)
        raise HTTPException(
            status_code=401,
            detail="The access token is invalid or expired.",
            headers=_BEARER_CHALLENGE,
        ) from None
    except AuthServiceUnavailableError:
        raise HTTPException(
            status_code=503, detail="Token verification is temporarily unavailable."
        ) from None


def authenticated_principal(
    request: Request,
    api_key: str | None = Security(api_key_header),
    bearer: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> Principal:
    """Authenticate only (no capability check); used by ``/me``."""
    principal = _authenticate(request, api_key, bearer)
    request.state.principal = principal
    return principal


def require_capability(capability: Capability) -> Callable[..., Principal]:
    """Build a dependency that authenticates and requires ``capability``."""

    def dependency(
        request: Request,
        api_key: str | None = Security(api_key_header),
        bearer: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    ) -> Principal:
        principal = _authenticate(request, api_key, bearer)
        if not principal.can(capability):
            logger.warning(
                "Denied %s for %s principal %s",
                capability.value,
                principal.kind,
                principal.subject,
            )
            raise HTTPException(
                status_code=403,
                detail="The authenticated principal is not permitted to perform this action.",
            )
        request.state.principal = principal
        return principal

    dependency.required_capability = capability  # type: ignore[attr-defined]
    return dependency

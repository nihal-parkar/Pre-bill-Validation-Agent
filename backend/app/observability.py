"""Request correlation ids, response-time measurement, and in-process API metrics.

Extends the project's existing logging (loggers billguard.api / billguard.foundry / billguard.mcp /
billguard.model_router); no tracing framework is added. All numbers are measured per request, not configured.
Metrics are per-process and reset on restart (not a replacement for Azure Monitor / Application Insights).
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import defaultdict

logger = logging.getLogger("billguard.api")
_VALID_ID = re.compile(r"^[A-Za-z0-9._:\-]{8,80}$")


class ApiMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.routes: dict[str, dict] = defaultdict(lambda: {"count": 0, "errors": 0, "total_ms": 0.0, "max_ms": 0.0})
        self.database_failures = 0
        self.unhandled_errors = 0

    def record(self, route: str, status: int, millis: float) -> None:
        with self._lock:
            row = self.routes[route]
            row["count"] += 1
            row["errors"] += 1 if status >= 500 else 0
            row["total_ms"] += millis
            row["max_ms"] = max(row["max_ms"], millis)

    def snapshot(self) -> dict:
        with self._lock:
            routes = {name: {"count": r["count"], "errors": r["errors"], "avg_ms": round(r["total_ms"] / r["count"], 2),
                             "max_ms": round(r["max_ms"], 2)} for name, r in self.routes.items() if r["count"]}
            return {"routes": routes, "database_failures": self.database_failures, "unhandled_errors": self.unhandled_errors}


def new_correlation_id(incoming: str | None) -> str:
    """Use a well-formed caller-supplied id (so one invoice can be traced across services) else make one."""
    return incoming if incoming and _VALID_ID.match(incoming) else uuid.uuid4().hex[:16]


def install(application, metrics: ApiMetrics, cors_origins: list[str] | None = None) -> None:
    from starlette.middleware.cors import CORSMiddleware

    if cors_origins:  # explicit allow-list only; "*" is refused because requests carry credentials
        if "*" in cors_origins:
            raise ValueError("CORS_ALLOWED_ORIGINS must list explicit origins, not '*'.")
        application.add_middleware(CORSMiddleware, allow_origins=cors_origins, allow_credentials=True,
                                   allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                                   allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Correlation-ID"],
                                   expose_headers=["X-Correlation-ID"])

    @application.middleware("http")
    async def observe(request, call_next):
        correlation_id = new_correlation_id(request.headers.get("x-correlation-id"))
        request.state.correlation_id = correlation_id
        started = time.monotonic()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            millis = (time.monotonic() - started) * 1000
            route = getattr(request.scope.get("route"), "path", None) or "unmatched"
            metrics.record(f"{request.method} {route}", status, millis)
            # method, route template and status only: no query strings, headers, bodies or ids in paths
            logger.info("api_request method=%s route=%s status=%s ms=%.1f correlation_id=%s",
                        request.method, route, status, millis, correlation_id)

    @application.middleware("http")
    async def secure_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = getattr(request.state, "correlation_id", "")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

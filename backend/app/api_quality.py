"""GET /api/v1/quality: test, coverage, accuracy and deployment facts for each environment.

The numbers come only from report files written by scripts/quality_report.py (CI or a developer
machine). An environment with no report is shown as 'unavailable'; nothing is filled in.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Depends

from app.auth.principal import Principal

logger = logging.getLogger("billguard.quality")
ENVIRONMENTS = ("development", "testing", "staging", "production")
DEFAULT_DIR = Path(__file__).resolve().parents[2] / "reports" / "quality"


def load_environment(directory: Path, environment: str) -> dict[str, Any]:
    path = directory / f"{environment}.json"
    if not path.exists():
        reason = ("coverage cannot be measured by running tests; it needs production instrumentation"
                  if environment == "production" else "no report has been generated for this environment")
        return {"environment": environment, "status": "unavailable", "reason": reason}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        logger.warning("quality report %s unreadable: %s", environment, type(error).__name__)
        return {"environment": environment, "status": "unavailable", "reason": "the report file could not be read"}
    if data.get("environment") != environment:  # a file in the wrong slot must never pass as another environment
        return {"environment": environment, "status": "unavailable", "reason": "the report belongs to a different environment"}
    if environment == "production" and data.get("measured_in_production") is not True:
        return {"environment": environment, "status": "unavailable", "reason": "production figures need measured_in_production instrumentation"}
    return data


def build_quality_router(*, read: Callable[..., Principal], directory: Path | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/quality", dependencies=[Depends(read)])
    def quality() -> dict[str, Any]:
        folder = directory or Path(os.getenv("QUALITY_REPORT_DIR") or DEFAULT_DIR)
        return {"environments": [load_environment(folder, name) for name in ENVIRONMENTS]}

    return router

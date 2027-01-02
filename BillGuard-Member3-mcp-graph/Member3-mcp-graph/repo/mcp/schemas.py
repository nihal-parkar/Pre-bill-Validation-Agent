"""Structured output schemas for MCP tools (loose on purpose: the backend owns the data)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ToolResult(BaseModel):
    """Every tool returns the backend JSON under ``data`` plus a ``source`` marker."""

    ok: bool = True
    source: str = "billguard_backend_api"
    data: dict[str, Any] = Field(default_factory=dict)


class DraftInput(BaseModel):
    customer_id: str = Field(min_length=1)
    invoice_ids: list[str] = Field(min_length=1)
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=8000)
    action: str | None = Field(default=None, description="reminder | firm_reminder | escalation")
    tone: str = "polite"
    review_reason: str = ""

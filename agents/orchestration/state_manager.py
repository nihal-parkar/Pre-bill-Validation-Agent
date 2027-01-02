"""Workflow state with ids, persisted as JSON so a workflow can be inspected later."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DIR = Path(__file__).resolve().parents[2] / "data_improved" / "runtime" / "workflows"


# Explicit workflow states and the only moves allowed between them.
RUNNING = "running"
AWAITING_APPROVAL = "awaiting_owner_approval"
NEEDS_REVIEW = "needs_human_review"
TERMINAL = {AWAITING_APPROVAL, NEEDS_REVIEW}
ALLOWED_TRANSITIONS = {RUNNING: TERMINAL, AWAITING_APPROVAL: set(), NEEDS_REVIEW: set()}
ACTIVE_WINDOW_SECONDS = float(os.getenv("BILLGUARD_WORKFLOW_DEDUPE_SECONDS", "120") or 120)


class InvalidTransition(ValueError):
    """Raised when a workflow tries to move between states in a way that is not allowed."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StateManager:
    def __init__(self, directory: Path | str | None = None) -> None:
        self.directory = Path(directory or os.getenv("BILLGUARD_WORKFLOW_DIR") or DEFAULT_DIR)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def start(self, kind: str, subject: str, *, dedupe: bool = False) -> dict[str, Any]:
        """Create a workflow. With ``dedupe`` an identical workflow that is still running
        (started within the last ACTIVE_WINDOW_SECONDS) is returned instead, flagged ``duplicate``."""
        with self._lock:
            if dedupe:
                active = self.find_active(kind, subject)
                if active is not None:
                    return {**active, "duplicate": True}
            wid = f"wf-{uuid.uuid4().hex[:12]}"
            state = {"workflow_id": wid, "correlation_id": f"{subject}:{wid}"[:80], "kind": kind, "subject": subject,
                     "status": RUNNING, "steps": [], "handoffs": [], "transitions": [{"to": RUNNING, "at": _now()}],
                     "started_at": _now(), "finished_at": None, "duration_ms": None, "_t0": time.monotonic()}
            self._save(state)
            return state

    def find_active(self, kind: str, subject: str) -> dict[str, Any] | None:
        cutoff = time.time() - ACTIVE_WINDOW_SECONDS
        for path in self.directory.glob("wf-*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    continue
                state = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if state.get("kind") == kind and state.get("subject") == subject and state.get("status") == RUNNING:
                return state
        return None

    def history(self, limit: int = 50, kind: str | None = None) -> list[dict[str, Any]]:
        """Most recent workflows first (summaries; use load() for the full steps)."""
        files = sorted(self.directory.glob("wf-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        rows = []
        for path in files:
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if kind and state.get("kind") != kind:
                continue
            rows.append({k: state.get(k) for k in ("workflow_id", "correlation_id", "kind", "subject", "status",
                                                    "started_at", "finished_at", "duration_ms")}
                        | {"steps": len(state.get("steps", [])), "handoffs": state.get("handoffs", [])})
            if len(rows) >= limit:
                break
        return rows

    def add_handoff(self, state: dict[str, Any], source: str, target: str, reason: str) -> None:
        state["handoffs"].append({"from": source, "to": target, "reason": reason, "at": _now()})
        self._save(state)

    def add_step(self, state: dict[str, Any], name: str, ok: bool, detail: Any = None,
                 duration_ms: float | None = None) -> None:
        state["steps"].append({"name": name, "ok": ok, "at": _now(), "detail": detail, "duration_ms": duration_ms})
        self._save(state)

    def finish(self, state: dict[str, Any], status: str) -> dict[str, Any]:
        if status not in ALLOWED_TRANSITIONS.get(state["status"], set()):
            raise InvalidTransition(f"Cannot move a workflow from {state['status']} to {status}.")
        state["status"], state["finished_at"] = status, _now()
        state["transitions"].append({"to": status, "at": state["finished_at"]})
        t0 = state.get("_t0")
        state["duration_ms"] = round((time.monotonic() - t0) * 1000, 2) if t0 is not None else None  # measured
        self._save(state)
        return state

    def load(self, workflow_id: str) -> dict[str, Any]:
        return json.loads((self.directory / f"{workflow_id}.json").read_text(encoding="utf-8"))

    def _save(self, state: dict[str, Any]) -> None:
        public = {k: v for k, v in state.items() if not k.startswith("_")}
        target = self.directory / f"{state['workflow_id']}.json"
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(public, indent=2, default=str), encoding="utf-8")
        os.replace(temp, target)  # atomic: a reader never sees a half-written file

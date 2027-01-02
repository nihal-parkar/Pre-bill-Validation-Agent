"""Persistent cache of Azure Document Intelligence results, in the existing SQLite database.

What is cached: the OCR text lines (+ per-line confidence) returned by Document
Intelligence for one exact PDF, keyed by (SHA-256, extraction model, extractor version).
Field extraction and every business validation run again on each request, so
validation always uses the latest invoice/PO/shipment/customer data.

Rules: only successful extractions are stored (failed/unreadable ones never are);
a changed PDF has a new hash; a version change is a different key, so old rows are
simply not reused. Duplicate concurrent uploads are safe: one in-process lock per
key plus a UNIQUE constraint with INSERT OR IGNORE (two processes may both call
Azure once, but only one row is ever stored).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("billguard.di_cache")

SCHEMA = """
CREATE TABLE IF NOT EXISTS document_extractions (
    document_id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    extraction_model TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('complete')),
    extracted_json TEXT NOT NULL,
    overall_confidence REAL,
    error_details TEXT,
    extraction_seconds REAL,
    extracted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (sha256, extraction_model, extractor_version)
);
CREATE INDEX IF NOT EXISTS idx_document_extractions_sha ON document_extractions (sha256);
"""


def default_db_path() -> Path:
    configured = (os.environ.get("DATABASE_PATH") or "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[1] / "data_improved" / "runtime" / "billguard.db"


class ExtractionCache:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self._locks: dict[tuple, threading.Lock] = {}
        self._guard = threading.Lock()
        self.metrics = {"cache_hits": 0, "cache_misses": 0, "di_api_calls": 0, "extraction_failures": 0,
                        "seconds_saved": 0.0}
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 15000")
        return conn

    def _lock_for(self, key: tuple) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def lookup(self, sha256: str, model: str, version: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM document_extractions WHERE sha256=? AND extraction_model=? AND extractor_version=?"
                " AND status='complete'", (sha256, model, version)).fetchone()
        return dict(row) if row else None

    def get_or_extract(self, sha256: str, filename: str, model: str, version: str,
                       extract: Callable[[], tuple[Any, float | None] | None]) -> tuple[Any, bool]:
        """Return (payload, from_cache). ``extract`` returns (payload, confidence) for a SUCCESSFUL
        extraction or None for an unusable one, which is returned as (None, False) and not stored.
        Exceptions from ``extract`` propagate and are counted but never cached."""
        key = (sha256, model, version)
        with self._lock_for(key):
            hit = self.lookup(*key)
            if hit:
                self.metrics["cache_hits"] += 1
                self.metrics["seconds_saved"] += float(hit["extraction_seconds"] or 0.0)
                logger.info("di_cache hit sha=%s", sha256[:12])
                return json.loads(hit["extracted_json"]), True
            self.metrics["cache_misses"] += 1
            started = time.monotonic()
            self.metrics["di_api_calls"] += 1
            try:
                outcome = extract()
            except Exception:
                self.metrics["extraction_failures"] += 1
                logger.warning("di_extraction_failed sha=%s", sha256[:12])
                raise
            seconds = time.monotonic() - started
            logger.info("di_extraction sha=%s seconds=%.3f", sha256[:12], seconds)
            if outcome is None:
                self.metrics["extraction_failures"] += 1
                return None, False
            payload, confidence = outcome
            with self._connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO document_extractions (document_id, sha256, original_filename,"
                    " extraction_model, extractor_version, status, extracted_json, overall_confidence,"
                    " extraction_seconds) VALUES (?,?,?,?,?,'complete',?,?,?)",
                    (f"doc-{uuid.uuid4().hex[:16]}", sha256, filename[:200], model, version,
                     json.dumps(payload), confidence, round(seconds, 3)))
            return payload, False

    def stats(self) -> dict:
        total = self.metrics["cache_hits"] + self.metrics["cache_misses"]
        with self._connect() as conn:
            rows = conn.execute("SELECT COUNT(*) FROM document_extractions").fetchone()[0]
        return {**self.metrics, "seconds_saved": round(self.metrics["seconds_saved"], 3),
                "hit_rate": round(self.metrics["cache_hits"] / total, 3) if total else None,
                "stored_extractions": rows}

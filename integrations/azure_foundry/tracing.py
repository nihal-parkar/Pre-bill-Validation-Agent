"""Logging and timing spans for model calls, with secret redaction."""

from __future__ import annotations

import logging
import re
import time
from contextlib import contextmanager
from typing import Iterator

logger = logging.getLogger("billguard.foundry")
_SECRET = re.compile(
    r"(api[-_]?key|authorization|bearer|access[-_]?token|refresh[-_]?token|token|password|passwd|pwd|"
    r"client[-_]?secret|secret)\s*[:=]?\s*(?:bearer\s+|basic\s+)?\S+", re.I)


def redact(text: str) -> str:
    return _SECRET.sub(lambda m: m.group(1) + "=***", str(text))


@contextmanager
def span(name: str, **attributes: object) -> Iterator[dict]:
    """Time one operation. Yields a dict the caller can add token counts to."""
    record: dict = {"name": name, **attributes}
    started = time.monotonic()
    try:
        yield record
        record["status"] = "ok"
    except Exception as error:  # noqa: BLE001 - log then re-raise
        record["status"] = "error"
        record["error"] = redact(f"{type(error).__name__}: {error}")
        raise
    finally:
        record["seconds"] = round(time.monotonic() - started, 3)
        logger.info("foundry_span %s", {k: v for k, v in record.items()})

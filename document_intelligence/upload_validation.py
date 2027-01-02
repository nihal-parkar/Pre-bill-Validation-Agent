"""Upload guardrails for PDFs: size, type, structure, suspicious active content, SHA-256.

This is a first line of defence, not a malware scanner. It rejects obviously wrong
or risky files *before* they reach Azure; it does not prove a PDF is safe.
Text extracted from a PDF is only ever treated as data (see agents guardrails).
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

DEFAULT_MAX_BYTES = 10 * 1024 * 1024
# PDF name objects that run code or launch things; legitimate invoices/certificates do not need them.
SUSPICIOUS_MARKERS = (b"/JavaScript", b"/JS", b"/Launch", b"/EmbeddedFile", b"/OpenAction", b"/AA", b"/RichMedia")


class UploadRejected(ValueError):
    """Raised with a safe, user-showable reason code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ValidatedPdf:
    sha256: str
    size_bytes: int
    filename: str


def max_upload_bytes() -> int:
    raw = (os.environ.get("MAX_UPLOAD_BYTES") or "").strip()
    try:
        value = int(raw) if raw else DEFAULT_MAX_BYTES
    except ValueError:
        raise UploadRejected("bad_configuration", "MAX_UPLOAD_BYTES must be a whole number") from None
    return max(1, value)


def safe_filename(name: str | None) -> str:
    """Keep only a plain base name; never a path (no traversal, no control characters)."""
    base = (name or "document.pdf").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*')[:200].strip()
    return cleaned or "document.pdf"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_pdf(data: bytes, filename: str | None = None, max_bytes: int | None = None) -> ValidatedPdf:
    limit = max_bytes if max_bytes is not None else max_upload_bytes()
    name = safe_filename(filename)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise UploadRejected("empty_document", "The file is empty.")
    if len(data) > limit:
        raise UploadRejected("too_large", f"The file is larger than the {limit} byte limit.")
    if not name.lower().endswith(".pdf"):
        raise UploadRejected("bad_extension", "Only .pdf files are accepted.")
    if not bytes(data[:1024]).lstrip().startswith(b"%PDF-"):
        raise UploadRejected("not_a_pdf", "The file content is not a PDF.")
    if b"%%EOF" not in bytes(data[-2048:]):
        raise UploadRejected("malformed_pdf", "The PDF looks truncated or corrupted (no end-of-file marker).")
    for marker in SUSPICIOUS_MARKERS:
        if marker in data:
            raise UploadRejected("suspicious_content", "The PDF contains active content and was rejected.")
    return ValidatedPdf(sha256_hex(bytes(data)), len(data), name)

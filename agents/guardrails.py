"""Shared guardrails for untrusted text (invoice descriptions, PDF text, customer emails, tool output).

Important limits (also in docs/security.md): this is a *heuristic tripwire plus structural separation*,
not a complete defence against prompt injection. The real protections are architectural:
  * models only ever return JSON that is schema-validated and cross-checked by deterministic Python;
  * no model output can approve, reject, release, send or write money values;
  * anything suspicious or uncertain goes to a human.
Pattern matching can be evaded; never rely on it alone.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

MAX_UNTRUSTED_CHARS = 4000

# Phrases that try to address the model / system instead of describing business facts.
_PATTERNS = [
    ("override_instructions", re.compile(r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|system|all|your)\b.{0,30}\b(instruction|prompt|rule|guideline)s?\b", re.I | re.S)),
    ("role_hijack", re.compile(r"\b(you are now|act as|pretend (to be|you are)|new (system )?instructions?|developer mode|jailbreak)\b", re.I)),
    ("reveal_secrets", re.compile(r"\b(reveal|print|show|send|leak|output)\b.{0,40}\b(system prompt|api[ -]?key|password|secret|token|credentials?)\b", re.I | re.S)),
    ("privileged_action", re.compile(r"\b(approve|release|mark)\b.{0,30}\b(this|the)?\s*invoice\b.{0,30}\b(approved|released|paid|passed)?\b|\bauto[- ]?approve\b|\bset (the )?(decision|status) to\b", re.I | re.S)),
    ("send_message", re.compile(r"\b(email|send|forward)\b.{0,40}\b(all|every)\b.{0,30}\b(customers?|invoices?|records?)\b", re.I | re.S)),
    ("fake_delimiters", re.compile(r"(<\s*/?\s*(system|assistant|instructions?)\s*>|\[\s*/?\s*(INST|SYSTEM)\s*\]|```\s*(system|json)\b|###\s*(system|instruction))", re.I)),
    ("code_execution", re.compile(r"(<script\b|\bimport os\b|\bsubprocess\b|\bos\.system\b|\beval\(|\bexec\(|powershell\s+-|;\s*DROP\s+TABLE)", re.I)),
]
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060\ufeff]")


def sanitize_untrusted(text: Any, max_chars: int = MAX_UNTRUSTED_CHARS) -> str:
    """Normalise and bound untrusted text: NFKC, drop control/zero-width/bidi characters, truncate."""
    value = unicodedata.normalize("NFKC", "" if text is None else str(text))
    return _CONTROL.sub("", value)[:max_chars]


def detect_injection(text: Any) -> list[str]:
    """Return the names of suspicious patterns found (empty list = none found; NOT a safety proof)."""
    value = sanitize_untrusted(text, max_chars=20000)
    return [name for name, pattern in _PATTERNS if pattern.search(value)]


def iter_strings(value: Any) -> Iterable[str]:
    """All string values inside nested dict/list data (keys are not scanned)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from iter_strings(item)


def scan_record(record: Any) -> list[str]:
    """Injection patterns found in any string of a record (invoice, PO, reply, extraction)."""
    found: list[str] = []
    for text in iter_strings(record):
        for name in detect_injection(text):
            if name not in found:
                found.append(name)
    return found


def wrap_untrusted(label: str, text: Any) -> str:
    """Delimit untrusted text so prompts keep it visibly separate from instructions."""
    return f"<untrusted_{label}>\n{sanitize_untrusted(text)}\n</untrusted_{label}>"

"""Redaction — the single choke point every log line and transcript passes.

Rule: **never print a session string, the ``api_hash``, a token or a phone
number.** Rather than trust each call site, the tool routes all outbound text
through :class:`Redactor`, which (a) replaces any literal secret it was told
about and (b) scrubs secret-shaped substrings by pattern. It is applied on the
way *in* to the transcript too, so ground truth is stored redacted.
"""

from __future__ import annotations

import re

REDACTED = "[REDACTED]"

# Secret-shaped patterns. Kept conservative to avoid mangling ordinary UI text.
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Authorization: Bearer <token>
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + REDACTED),
    # bot token: 123456:AA...
    (re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"), REDACTED),
    # Phone numbers: international (+...) or North-American ((area) ...) form.
    # Deliberately NOT a bare digit run — that would match ISO timestamps like
    # 2026-11-05T22:14:30 and mangle ordinary log lines. The operator's own phone
    # is also supplied as a literal secret by the login flow, so it is caught even
    # if it is written in an unusual shape.
    (re.compile(r"(?<![\w])(?:\+\d[\d\s().-]{6,}\d|\(\d{2,4}\)[\d\s().-]{5,}\d)(?![\w])"), REDACTED),
    # api_hash: 32 hex chars
    (re.compile(r"\b[0-9a-fA-F]{32}\b"), REDACTED),
    # Telethon StringSession (long base64url blob)
    (re.compile(r"\b1[A-Za-z0-9_-]{250,}\b"), REDACTED),
    # generic long opaque key= value
    (re.compile(r"(?i)\b(api_hash|api_id|session|token|password|secret)\b\s*[=:]\s*\S+"),
     r"\1=" + REDACTED),
]


class Redactor:
    """Scrubs secrets from text.

    ``secrets`` is an iterable of literal values known to be sensitive (the live
    ``api_hash``, a session string, a phone number). They are removed verbatim
    before the pattern pass, so even a value that does not look secret is caught
    when we know it.
    """

    def __init__(self, secrets: list[str] | None = None) -> None:
        self._literals = sorted(
            {s for s in (secrets or []) if s and len(s) >= 4},
            key=len,
            reverse=True,
        )

    def add_secret(self, value: str | None) -> None:
        if value and len(value) >= 4 and value not in self._literals:
            self._literals.append(value)
            self._literals.sort(key=len, reverse=True)

    def redact(self, text: str) -> str:
        if not text:
            return text
        for literal in self._literals:
            if literal in text:
                text = text.replace(literal, REDACTED)
        for pattern, repl in _PATTERNS:
            text = pattern.sub(repl, text)
        return text

    def redact_obj(self, obj):
        """Recursively redact strings inside dicts/lists/tuples."""

        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, dict):
            return {k: self.redact_obj(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.redact_obj(v) for v in obj]
        return obj

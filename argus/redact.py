"""Best-effort scrubbing of credentials from error text that gets printed or written to reports."""

from __future__ import annotations

import re

REDACTED = "<redacted>"

_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Authorization-style headers and bearer tokens.
    re.compile(r"(?i)\b(bearer|basic)\s+[^\s\"',;)]+"),
    # api_key=..., "api-key": "...", x-api-key: ..., apikey='...', token=..., secret=...
    re.compile(r"(?i)\b((?:x-)?api[_-]?key|access[_-]?token|auth[_-]?token|secret|password)(\"?\s*[=:]\s*)(\"|')?[^\s\"',;&)}]+"),
    # Provider-style secret keys that show up bare in error bodies.
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{8,}"),
)


def redact_secrets(text: object) -> str:
    """Replace bearer tokens, api_key=... values and sk-... keys with a placeholder."""
    out = str(text)
    out = _PATTERNS[0].sub(lambda m: f"{m.group(1)} {REDACTED}", out)
    out = _PATTERNS[1].sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3) or ''}{REDACTED}", out)
    out = _PATTERNS[2].sub(REDACTED, out)
    return out

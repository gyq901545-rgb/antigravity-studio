"""Render session titles without displaying credentials copied from prompts."""

import re

_SECRET = re.compile(
    r"(?<![\w-])(?:sk-[A-Za-z0-9_-]{4,}|gh[pousr]_[A-Za-z0-9_]{8,}|"
    r"github_pat_[A-Za-z0-9_]{8,}|AIza[A-Za-z0-9_-]{10,}|"
    r"(?:Bearer\s+)[A-Za-z0-9._~+/=-]{8,})"
    r"|((?:[?&](?:api[_-]?key|access[_-]?token|token|key)|\b(?:api[_-]?key|access[_-]?token))\s*[:=]\s*)[^\s&\"']{4,}",
    re.IGNORECASE,
)


def safe_session_title(value, limit=120):
    value = str(value or "")
    value = _SECRET.sub(lambda m: (m.group(1) or "") + "[凭据已隐藏]", value)
    return value[:limit]

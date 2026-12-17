from __future__ import annotations

import re

MASK = "[redacted]"
SECRETS = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?P<name>password|passwd|secret|token|api[_-]?key)(?P<sep>\s*[=:]\s*)"
               r"(?P<value>[^\s'\"]{6,})"),
)


def redact(text: str) -> str:
    for pattern in SECRETS:
        if "value" in pattern.groupindex:
            text = pattern.sub(lambda m: f"{m['name']}{m['sep']}{MASK}", text)
        else:
            text = pattern.sub(MASK, text)
    return text

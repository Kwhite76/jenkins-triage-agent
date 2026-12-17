"""Remove secrets from text. Shared by the audit hook and the notifier."""

from __future__ import annotations

import os
import re

MASK = "[REDACTED]"

_WHOLE = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    r"\bsk-ant-[\w-]{8,}",
    r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_\w{16,})",
    r"\bglpat-[\w-]{16,}",
    r"\bxox[a-z]-[\w-]{8,}",
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    r"\bAIza[\w-]{30,}",
    r"\bnpm_[A-Za-z0-9]{30,}",
    r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*",
    r"https://hooks\.slack\.com/\S+",
    r"https://(?:\w+\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\S+",
    r"https://\S+\.(?:logic\.azure|api\.powerplatform|webhook\.office)\.com\S*",
]
_WHOLE_RE = re.compile("|".join(f"(?:{p})" for p in _WHOLE), re.DOTALL)
_URL_LOGIN = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^\s/@:]*:[^\s/@]+@", re.IGNORECASE)
_AUTH = re.compile(r"\b(bearer|basic)\s+[\w.~+/=-]{8,}", re.IGNORECASE)
# The optional backslashes cover JSON that was quoted inside a log line.
_PAIR = re.compile(
    r"""([\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credentials?)"""
    r"""[\w.-]*\\?["']?\s*[:=]\s*)(\\?"[^"\n]*"|'[^'\n]*'|[^\s,;&"']+)""",
    re.IGNORECASE,
)
_SECRET_ENV = re.compile(r"TOKEN|SECRET|PASSWORD|API_KEY|_AUTH$|WEBHOOK", re.IGNORECASE)


def known_secrets() -> list[str]:
    """Secret values this process holds, so they are caught whatever they look like."""
    values = {v for k, v in os.environ.items() if _SECRET_ENV.search(k) and len(v) >= 8}
    return sorted(values, key=len, reverse=True)


def redact(text: str, secrets: list[str] | None = None) -> str:
    for secret in known_secrets() if secrets is None else secrets:
        text = text.replace(secret, MASK)
    text = _WHOLE_RE.sub(MASK, text)
    text = _URL_LOGIN.sub(rf"\1{MASK}@", text)
    text = _AUTH.sub(rf"\1 {MASK}", text)
    return _PAIR.sub(rf"\1{MASK}", text)


def redact_all(value, secrets: list[str] | None = None):
    """Redact every string inside nested lists and dicts."""
    if secrets is None:
        secrets = known_secrets()
    if isinstance(value, str):
        return redact(value, secrets)
    if isinstance(value, list):
        return [redact_all(v, secrets) for v in value]
    if isinstance(value, dict):
        return {redact(str(k), secrets): redact_all(v, secrets) for k, v in value.items()}
    return value

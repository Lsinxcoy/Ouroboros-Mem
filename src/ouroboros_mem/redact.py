"""E5: conservative PII/secret scanning and redaction (stdlib only)."""
from __future__ import annotations

import re

_PATTERNS = [
    ("private_key", re.compile(
        r"-----BEGIN (?:RSA|OPENSSH|EC|DSA) PRIVATE KEY-----"
        r".*?-----END (?:RSA|OPENSSH|EC|DSA) PRIVATE KEY-----", re.S)),
    ("api_key", re.compile(r"(?:sk[-_]|gh[pousr]_)[A-Za-z0-9]{16,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("phone_cn", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
]


def scan(text: str) -> list[dict]:
    """Return findings without echoing the secret; preview is masked."""
    s = str(text or "")
    out = []
    for kind, rx in _PATTERNS:
        for m in rx.finditer(s):
            raw = m.group(0)
            out.append({"kind": kind, "start": m.start(), "end": m.end(),
                        "preview": raw[:4] + "…" if len(raw) > 4 else "…"})
    out.sort(key=lambda r: (r["start"], r["end"]))
    return out


def redact(text: str) -> str:
    s = str(text or "")
    for kind, rx in _PATTERNS:
        s = rx.sub(f"[REDACTED:{kind}]", s)
    return s


def redact_obj(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_obj(v) for v in value]
    if isinstance(value, dict):
        return {k: redact_obj(v) for k, v in value.items()}
    return value

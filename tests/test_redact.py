"""E5: PII/secret scanning and redaction."""

from ouroboros_mem.redact import redact, redact_obj, scan


def test_email_and_phone_redacted():
    text = "联系 a@b.com 或 13800138000"
    out = redact(text)
    assert "[REDACTED:email]" in out
    assert "[REDACTED:phone_cn]" in out
    assert "a@b.com" not in out


def test_api_key_and_private_key_redacted():
    text = "key sk-" + "a" * 24 + " -----BEGIN RSA PRIVATE KEY----- x"
    out = redact(text)
    assert "[REDACTED:api_key]" in out
    assert "sk-" not in out


def test_scan_preview_masks_secret():
    findings = scan("mail me at a@b.com")
    assert findings[0]["kind"] == "email"
    assert findings[0]["preview"].endswith("…")
    assert "a@b.com" not in str(findings)


def test_redact_obj_recurses():
    out = redact_obj({"a": ["x@y.com"], "b": {"c": "13800138000"}})
    assert out["a"] == ["[REDACTED:email]"]
    assert out["b"]["c"] == "[REDACTED:phone_cn]"

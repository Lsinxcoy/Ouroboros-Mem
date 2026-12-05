"""E5: JSONL/Markdown export."""

import json

from ouroboros_mem.export import export_jsonl, export_markdown, write_export


def _seed(core, src_ok):
    return [core.write("semantic", f"export item {i}", src_ok,
                       scope="user" if i == 0 else "default")["id"]
            for i in range(3)]


def test_jsonl_roundtrip(mem, src_ok):
    _seed(mem, src_ok)
    text = export_jsonl(mem)
    rows = [json.loads(line) for line in text.splitlines()]
    assert len(rows) == 3
    assert {"id", "kind", "content", "scope"} <= set(rows[0])


def test_markdown_contains_scope(mem, src_ok):
    _seed(mem, src_ok)
    text = export_markdown(mem)
    assert "# Ouroboros Mem" in text
    assert "## scope: user" in text


def test_export_redacts_when_asked(mem, src_ok):
    mem.write("semantic", "contact a@b.com", src_ok)
    text = export_jsonl(mem, redact=True)
    assert "a@b.com" not in text
    assert "[REDACTED:email]" in text


def test_write_export(tmp_path, mem, src_ok):
    _seed(mem, src_ok)
    path = str(tmp_path / "out.md")
    res = write_export(mem, path, fmt="markdown")
    assert res["format"] == "markdown"
    assert open(path, encoding="utf-8").read().startswith("# Ouroboros Mem")

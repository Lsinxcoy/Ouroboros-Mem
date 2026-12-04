#!/usr/bin/env python3
"""Inject the read-only snapshot into the dashboard direction templates."""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data.json"
TEMPLATES = HERE / "templates"
OUT = HERE / "design-demos"
OUT.mkdir(exist_ok=True)


def main() -> None:
    payload = json.loads(DATA.read_text(encoding="utf-8"))
    for template in sorted(TEMPLATES.glob("dir-*.html")):
        target = OUT / template.name
        html = template.read_text(encoding="utf-8")
        marker = "/*__DATA__*/"
        if marker not in html:
            raise SystemExit(f"missing data marker: {template}")
        html = html.replace(marker, json.dumps(payload, ensure_ascii=False).replace("</", "<\\/"))
        target.write_text(html, encoding="utf-8")
        print(f"{target} ({target.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()

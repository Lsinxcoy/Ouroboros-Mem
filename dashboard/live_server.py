#!/usr/bin/env python3
"""Serve the live, read-only Ouroboros memory dashboard.

Default: http://127.0.0.1:8765/
API:    http://127.0.0.1:8765/api/memory

Every request opens a fresh SQLite connection with mode=ro. The server never
writes to the memory DB. The HTML page polls /api/memory every 3 seconds.
"""
from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
DEFAULT_TEMPLATE = TEMPLATES / "dir-3.html"
DATA_MARKER = "/*__DATA__*/"


def render_html(template: Path, payload: dict) -> str:
    html = template.read_text(encoding="utf-8")
    if DATA_MARKER not in html:
        raise ValueError(f"missing data marker in {template}")
    # Escape </ so a </script> sequence in a memory cannot terminate the tag.
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    return html.replace(DATA_MARKER, data, 1)


class DashboardHandler(BaseHTTPRequestHandler):
    db: Path
    templates: dict[str, Path]

    server_version = "OuroborosMemDashboard/1.0"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _payload(self):
        from extract_memory import build_payload

        return build_payload(self.db)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        path = urlparse(self.path).path
        template = self.templates.get(path)
        if template is not None:
            try:
                payload = self._payload()
                html = render_html(template, payload)
            except Exception as exc:  # noqa: BLE001 - report a useful local error
                self._json(503, {"error": str(exc)})
                return
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/memory":
            try:
                payload = self._payload()
            except Exception as exc:  # noqa: BLE001
                self._json(503, {"error": str(exc)})
                return
            self._json(200, payload)
            return
        if path == "/healthz":
            self._json(200, {"ok": True, "db": str(self.db)})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        self._json(405, {"error": "read-only server; POST is not allowed"})

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - base API name
        sys.stderr.write(
            "%s - - [%s] %s\n"
            % (self.address_string(), self.log_date_time_string(), format % args)
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="memory DB path (default: OURO_MEM_DB or the Hermes memories DB)",
    )
    parser.add_argument(
        "--template",
        type=Path,
        default=DEFAULT_TEMPLATE,
        help="HTML template to serve",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8777)
    args = parser.parse_args(argv)

    if args.db is None:
        from extract_memory import DEFAULT_DB

        args.db = DEFAULT_DB
    if not args.db.exists():
        print(f"DB not found: {args.db}", file=sys.stderr)
        return 2
    if not args.template.exists():
        print(f"template not found: {args.template}", file=sys.stderr)
        return 2

    DashboardHandler.db = args.db
    templates = {
        "/": args.template,
        "/dir-1": TEMPLATES / "dir-1.html",
        "/dir-2": TEMPLATES / "dir-2.html",
        "/dir-3": args.template,
        "/ledger": args.template,
    }
    missing = [str(path) for path in templates.values() if not path.exists()]
    if missing:
        print(f"template not found: {missing[0]}", file=sys.stderr)
        return 2
    DashboardHandler.templates = templates
    try:
        httpd = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    except OSError as exc:
        print(f"cannot bind {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 2

    httpd.daemon_threads = True
    print(f"Live dashboard: http://{args.host}:{args.port}/  (ledger, live)")
    print(f"Atlas:          http://{args.host}:{args.port}/dir-1  (live)")
    print(f"Index:          http://{args.host}:{args.port}/dir-2  (live)")
    print(f"API:            http://{args.host}:{args.port}/api/memory", flush=True)
    print("Read-only. Ctrl+C to stop.", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped", flush=True)
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

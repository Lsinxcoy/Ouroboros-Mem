"""E5: local-only REST API (stdlib http.server). No cloud, no multi-tenant."""
from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from . import MemoryCore
from .errors import OuroError
from .redact import redact as _redact

_MAX_BODY = 2 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    server_version = "ouroboros-mem/0.1"

    def log_message(self, fmt, *args):  # noqa: D401 — quiet protocol server
        return

    @property
    def core(self) -> MemoryCore:
        return self.server.core

    def _authorized(self) -> bool:
        token = getattr(self.server, "token", None)
        if not token:
            return True
        return self.headers.get("Authorization", "") == f"Bearer {token}"

    def _deny(self) -> None:
        self._send(401, {"error": "unauthorized"})

    def _send(self, status: int, obj, *, content_type: str = "application/json",
              raw: bytes | None = None) -> None:
        body = raw if raw is not None else json.dumps(
            obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > _MAX_BODY:
            raise ValueError("body too large")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ValueError("invalid JSON body")
        if not isinstance(obj, dict):
            raise ValueError("JSON body must be an object")
        return obj

    def _path(self) -> str:
        return urlparse(self.path).path.rstrip("/") or "/"

    def do_GET(self) -> None:
        if not self._authorized():
            return self._deny()
        try:
            p = self._path()
            qs = parse_qs(urlparse(self.path).query)
            if p == "/healthz":
                return self._send(200, {"ok": True,
                                        "items": int(self.core.stats()["count"])})
            if p == "/v1/search":
                q = (qs.get("q") or [""])[0]
                k = int((qs.get("k") or ["8"])[0])
                safe = (qs.get("safe") or ["1"])[0] not in ("0", "false", "False")
                scope = (qs.get("scope") or [None])[0]
                hits = self.core.query(q, k=k, safe=safe, scope=scope)
                return self._send(200, {"hits": hits, "count": len(hits)})
            if p == "/v1/schema":
                return self._send(200, self.core.schema_info())
            if p == "/v1/jobs":
                status = (qs.get("status") or [None])[0]
                limit = int((qs.get("limit") or ["100"])[0])
                return self._send(200, {"jobs": self.core.jobs_list(status=status,
                                                                    limit=limit),
                                        "stats": self.core.jobs_stats()})
            if p == "/v1/export":
                from .export import export_jsonl, export_markdown
                fmt = (qs.get("format") or ["jsonl"])[0]
                redact = (qs.get("redact") or ["0"])[0] in ("1", "true", "True")
                scope = (qs.get("scope") or [None])[0]
                if fmt == "markdown":
                    text = export_markdown(self.core, scope=scope, redact=redact)
                    ctype = "text/markdown"
                else:
                    text = export_jsonl(self.core, scope=scope, redact=redact)
                    ctype = "application/x-ndjson"
                return self._send(200, None, content_type=ctype,
                                  raw=text.encode("utf-8"))
            if p.startswith("/v1/items/"):
                item = self.core.get_item(p.rsplit("/", 1)[-1])
                if item is None:
                    return self._send(404, {"error": "not-found"})
                return self._send(200, item)
            return self._send(404, {"error": "not-found"})
        except (OuroError, ValueError, KeyError, TypeError) as ex:
            return self._send(400, {"error": f"{type(ex).__name__}: {ex}"})

    def do_POST(self) -> None:
        if not self._authorized():
            return self._deny()
        try:
            p = self._path()
            body = self._body()
            if p == "/v1/ingest":
                user = str(body.get("user_text") or "")
                assistant = str(body.get("assistant_text") or "")
                if body.get("redact"):
                    user, assistant = _redact(user), _redact(assistant)
                res = self.core.ingest_turn(
                    user, assistant, session_id=body.get("session"), inline=True)
                return self._send(200, res)
            if p == "/v1/write":
                content = str(body.get("content") or "")
                if body.get("redact"):
                    content = _redact(content)
                res = self.core.write(
                    str(body.get("kind") or "semantic"), content,
                    body.get("source") or {"type": "api", "trust": 0.6},
                    importance=body.get("importance"),
                    structured=body.get("structured"),
                    scope=body.get("scope"))
                return self._send(200, res)
            return self._send(404, {"error": "not-found"})
        except (OuroError, ValueError, KeyError, TypeError) as ex:
            return self._send(400, {"error": f"{type(ex).__name__}: {ex}"})

    def do_PATCH(self) -> None:
        if not self._authorized():
            return self._deny()
        try:
            p = self._path()
            if not p.startswith("/v1/items/"):
                return self._send(404, {"error": "not-found"})
            item_id = p.rsplit("/", 1)[-1]
            body = self._body()
            content = str(body.get("content") or "")
            if body.get("redact"):
                content = _redact(content)
            res = self.core.update_item(
                item_id, content,
                source=body.get("source") or {"type": "api", "trust": 0.6},
                reason=str(body.get("reason") or "update"))
            return self._send(200, res)
        except (OuroError, ValueError, KeyError, TypeError) as ex:
            return self._send(400, {"error": f"{type(ex).__name__}: {ex}"})

    def do_DELETE(self) -> None:
        if not self._authorized():
            return self._deny()
        try:
            p = self._path()
            if not p.startswith("/v1/items/"):
                return self._send(404, {"error": "not-found"})
            res = self.core.delete_item(
                p.rsplit("/", 1)[-1],
                reason=str(self.headers.get("X-Reason") or "delete"),
                by="rest")
            return self._send(200, res)
        except (OuroError, ValueError, KeyError, TypeError) as ex:
            return self._send(400, {"error": f"{type(ex).__name__}: {ex}"})


def make_server(db_path: str, *, host: str = "127.0.0.1", port: int = 0,
                token: str | None = None, config: dict | None = None,
                embedder=None) -> HTTPServer:
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        raise ValueError("non-loopback REST requires a token")
    core = MemoryCore(db_path, config=config, embedder=embedder)
    srv = HTTPServer((host, int(port)), Handler)
    srv.core = core
    srv.token = token
    return srv


def main() -> int:
    ap = argparse.ArgumentParser(description="Ouroboros Mem local REST API")
    ap.add_argument("--db", default=os.environ.get("OURO_MEM_DB"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token", default=os.environ.get("OURO_MEM_REST_TOKEN"))
    args = ap.parse_args()
    if not args.db:
        raise SystemExit("--db or OURO_MEM_DB is required")
    srv = make_server(args.db, host=args.host, port=args.port, token=args.token)
    print(f"ouroboros-mem REST on http://{args.host}:{srv.server_address[1]}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.core.close()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

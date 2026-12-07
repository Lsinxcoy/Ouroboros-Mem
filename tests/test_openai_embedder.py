"""Contract tests for the optional OpenAI-compatible embedding adapter."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from integrations.embeddings import EmbeddingError, OpenAIEmbedder


class _State:
    def __init__(self, *, dim=3, require_key=None, fail_first=0):
        self.dim = dim
        self.require_key = require_key
        self.fail_first = fail_first
        self.calls = []
        self.inputs = []


def _server(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/v1/embeddings":
                self.send_error(404)
                return
            if state.require_key is not None:
                expected = f"Bearer {state.require_key}"
                if self.headers.get("Authorization") != expected:
                    self.send_response(401)
                    self.end_headers()
                    return
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            payload = json.loads(raw.decode("utf-8"))
            state.calls.append(payload)
            state.inputs.extend(payload.get("input") or [])
            if state.fail_first:
                state.fail_first -= 1
                self.send_response(500)
                self.end_headers()
                return
            rows = []
            for index, text in enumerate(payload.get("input") or []):
                # Deterministic vectors with a known dimension.
                values = [float((len(str(text)) + index + j) % 7 + 1)
                          for j in range(state.dim)]
                rows.append({"object": "embedding", "index": index,
                             "embedding": values})
            body = json.dumps({"object": "list", "data": rows}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


@pytest.fixture
def fake_endpoint():
    state = _State()
    server, thread = _server(state)
    yield f"http://127.0.0.1:{server.server_port}/v1", state
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


def test_batches_in_input_order(fake_endpoint):
    url, state = fake_endpoint
    embedder = OpenAIEmbedder(base_url=url, model="test-model", dim=3,
                              batch_size=2, max_retries=0)
    vectors = embedder.embed(["a", "bb", "ccc", "dddd", "eeeee"])
    assert len(vectors) == 5
    assert [len(v) for v in vectors] == [3, 3, 3, 3, 3]
    assert len(state.calls) == 3
    assert len(state.inputs) == 5
    for vector in vectors:
        norm = sum(v * v for v in vector) ** 0.5
        assert abs(norm - 1.0) < 1e-9


def test_auth_header_is_sent(fake_endpoint):
    url, state = fake_endpoint
    state.require_key = "test-key"
    embedder = OpenAIEmbedder(base_url=url, model="test-model", dim=3,
                              api_key="test-key", max_retries=0)
    assert len(embedder.embed(["hello"])) == 1


def test_dimension_mismatch_is_rejected(fake_endpoint):
    url, state = fake_endpoint
    state.dim = 2
    embedder = OpenAIEmbedder(base_url=url, model="test-model", dim=3,
                              max_retries=0)
    with pytest.raises(EmbeddingError, match="dim mismatch"):
        embedder.embed(["hello"])


def test_retries_5xx_then_succeeds(fake_endpoint):
    url, state = fake_endpoint
    state.fail_first = 1
    embedder = OpenAIEmbedder(base_url=url, model="test-model", dim=3,
                              max_retries=1, backoff=0)
    assert len(embedder.embed(["hello"])) == 1
    assert len(state.calls) == 2
    assert state.fail_first == 0


def test_key_not_echoed_in_auth_error(fake_endpoint):
    url, state = fake_endpoint
    state.require_key = "super-secret-key"
    embedder = OpenAIEmbedder(base_url=url, model="test-model", dim=3,
                              api_key="wrong-key", max_retries=0)
    with pytest.raises(EmbeddingError) as excinfo:
        embedder.embed(["hello"])
    assert "super-secret-key" not in str(excinfo.value)
    assert "wrong-key" not in str(excinfo.value)


def test_from_env(monkeypatch):
    monkeypatch.setenv("OURO_EMBED_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("OURO_EMBED_MODEL", "nomic-embed-text")
    monkeypatch.setenv("OURO_EMBED_DIM", "768")
    monkeypatch.delenv("OURO_EMBED_API_KEY", raising=False)
    embedder = OpenAIEmbedder.from_env()
    assert embedder.spec.model_id == "nomic-embed-text"
    assert embedder.spec.dim == 768

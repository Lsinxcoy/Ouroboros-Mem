"""E5: local REST API — auth, CRUD, search, export."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from ouroboros_mem.rest import make_server


@pytest.fixture
def api(tmp_path):
    srv = make_server(str(tmp_path / "r.db"), port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base
    srv.shutdown()
    srv.server_close()
    srv.core.close()


def _req(method, url, payload=None, headers=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          **(headers or {})})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read()


def test_health(api):
    status, body = _req("GET", api + "/healthz")
    assert status == 200
    assert json.loads(body)["ok"] is True


def test_write_search_patch_delete(api):
    _, body = _req("POST", api + "/v1/write",
                   {"kind": "semantic", "content": "REST 条目 alpha",
                    "source": {"type": "api", "trust": 0.9}})
    item = json.loads(body)
    assert item["status"] == "accepted"
    _, search = _req("GET", api + "/v1/search?q=alpha&k=3")
    assert json.loads(search)["count"] >= 1
    _, patched = _req("PATCH", api + f"/v1/items/{item['id']}",
                      {"content": "REST 条目 beta", "source": {"type": "api",
                                                              "trust": 0.9}})
    assert json.loads(patched)["updated"]
    _, one = _req("GET", api + f"/v1/items/{json.loads(patched)['id']}")
    assert json.loads(one)["content"] == "REST 条目 beta"
    _, deleted = _req("DELETE", api + f"/v1/items/{json.loads(patched)['id']}")
    assert json.loads(deleted)["deleted"]


def test_export(api):
    _req("POST", api + "/v1/write",
         {"kind": "semantic", "content": "export alpha",
          "source": {"type": "api", "trust": 0.9}})
    status, body = _req("GET", api + "/v1/export?format=jsonl")
    assert status == 200
    assert json.loads(body.splitlines()[0])["content"] == "export alpha"


def test_token_required(tmp_path):
    srv = make_server(str(tmp_path / "r.db"), port=0, token="secret")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(base + "/healthz", timeout=10)
        assert exc.value.code == 401
        req = urllib.request.Request(base + "/healthz",
                                     headers={"Authorization": "Bearer secret"})
        assert urllib.request.urlopen(req, timeout=10).status == 200
    finally:
        srv.shutdown()
        srv.server_close()
        srv.core.close()


def test_non_loopback_requires_token(tmp_path):
    with pytest.raises(ValueError):
        make_server(str(tmp_path / "r.db"), host="0.0.0.0", port=0)

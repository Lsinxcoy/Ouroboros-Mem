"""Isolated test: D6.2 prefetch cache + D7.2 record fields (stub core)."""
import importlib.util, json, os, sys, tempfile, time
from pathlib import Path
from types import SimpleNamespace

PLUG = r"C:/Users/41228/AppData/Local/hermes/plugins/ouroboros-mem/__init__.py"
spec = importlib.util.spec_from_file_location("ouro_plugin_under_test", PLUG)
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
Cls = getattr(mod, "OuroborosMemoryProvider")


class FakeCore:
    def __init__(self):
        self.count = 100
        self.recall_calls = 0
        self.attr_calls = 0

    def stats(self):
        return {"count": self.count}

    def recall(self, q, k=5, mode=None, **kw):
        self.recall_calls += 1
        hits = [{"item": {"id": f"M-{self.recall_calls}", "content": "记忆内容 " + q}, "score": 0.05}]
        return SimpleNamespace(hits=hits, meta={"recall_id": f"Q-{self.recall_calls}"}, text=None)

    def attribute_recall(self, rid, ids):
        self.attr_calls += 1


tmp = Path(tempfile.mkdtemp(prefix="pfcache_"))
p = object.__new__(Cls)
p._core = FakeCore()
p._metrics_path = tmp / "metrics.jsonl"
p._session_id = "sess1"
p._slot_config = {}
p._engine = "rust"
p._pending_utility = None
p._use_hybrid_v2 = False
p._embedder = None
p._last_recall_count = None

q = "部署 记忆"
r1 = p.prefetch(q)
r2 = p.prefetch(q)
print("A same-query twice: same_text", r1 == r2, "recall_calls", p._core.recall_calls, "attr_calls", p._core.attr_calls)

p._core.count = 101  # db changed → count drift invalidates
r3 = p.prefetch(q)
print("B count drift: recall_calls", p._core.recall_calls, "text_equal", r3 == r1)

p.prefetch(q)  # re-cache with count 101
ent = p._prefetch_cache[p._fingerprint(q)]
ent["ts"] = time.monotonic() - 31.0  # force TTL expiry
p.prefetch(q)
print("C ttl expiry: recall_calls", p._core.recall_calls)

# inspect metrics
rows = [json.loads(l) for l in p._metrics_path.read_text(encoding="utf-8").splitlines() if l.strip()]
pf = [r for r in rows if r["event"] == "prefetch"]
print("D prefetch events:", len(pf), "cache_hits:", sum(1 for r in pf if r.get("cache") == "hit"),
      "query_ms_present:", sum(1 for r in pf if "query_ms" in r))
print("   hit_row:", {k: pf[1].get(k) for k in ("status", "cache", "hits", "query_sha256", "top_id")})

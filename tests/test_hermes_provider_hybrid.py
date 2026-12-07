"""Provider-level test for the opt-in hybrid path."""
from __future__ import annotations

from integrations.hermes_memory_provider import OuroborosMemoryProvider
from ouroboros_mem import MemoryCore
from ouroboros_mem.intelligence.fakes import FakeEmbedder


def test_prefetch_hybrid_records_mode_and_attributes(tmp_path):
    core = MemoryCore(str(tmp_path / "m.db"), embedder=FakeEmbedder(dim=16),
                      config={"intelligence_enabled": True})
    core.write("semantic", "target alpha", {"type": "interaction", "trust": 0.9})
    core.index_items()

    provider = OuroborosMemoryProvider()
    provider._core = core
    provider._embedder = core._embedder
    provider._use_hybrid_v2 = True
    provider._primary = True
    provider._session_id = "s"
    provider._metrics_path = None
    provider._last_recall_count = None

    injected = provider.prefetch("target")
    assert "target" in injected
    row = core._store._conn.execute(
        "SELECT mode FROM recall_events ORDER BY ts DESC, recall_id DESC LIMIT 1"
    ).fetchone()
    assert row["mode"] == "hybrid_v2"
    core.close()

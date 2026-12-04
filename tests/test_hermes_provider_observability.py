import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("agent.memory_provider", reason="Hermes source path is not on PYTHONPATH")

_ROOT = Path(__file__).resolve().parents[1]
_SOURCE = _ROOT / "integrations" / "hermes_memory_provider" / "__init__.py"
_OBS = _ROOT / "scripts" / "provider_observability.py"


def _provider(home: Path):
    spec = importlib.util.spec_from_file_location("ouro_mem_provider_observability", _SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    provider = module.OuroborosMemoryProvider()
    provider.initialize("s1", hermes_home=str(home), platform="cli", agent_context="primary")
    return provider


def _load_obs():
    spec = importlib.util.spec_from_file_location("provider_observability", _OBS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prefetch_and_turn_metrics_are_content_free(tmp_path):
    home = tmp_path / "home"
    provider = _provider(home)
    provider._core.write(
        "episodic",
        "服务端口是 18080",
        source={"type": "interaction", "trust": 0.9},
    )

    assert "18080" in provider.prefetch("端口")
    provider.sync_turn("用户说了 18080", "助手确认端口", session_id="s1")

    metrics_path = home / "memories" / "ouroboros_mem_metrics.jsonl"
    raw = metrics_path.read_text(encoding="utf-8")
    events = [json.loads(line) for line in raw.splitlines() if line.strip()]
    prefetch = [e for e in events if e["event"] == "prefetch"]
    sync = [e for e in events if e["event"] == "sync_turn"]

    assert prefetch and prefetch[-1]["status"] == "hit"
    assert prefetch[-1]["hits"] >= 1
    assert prefetch[-1]["injected_chars"] > 0
    assert prefetch[-1]["query_sha256"]
    assert sync and sync[-1]["written"] == 2
    assert "18080" not in raw
    assert "端口" not in raw
    assert "助手确认端口" not in raw


def test_observability_summary_counts_events_and_db(tmp_path):
    home = tmp_path / "home"
    provider = _provider(home)
    provider._core.write(
        "episodic",
        "唯一 token 99117",
        source={"type": "interaction", "trust": 0.9},
    )
    provider.prefetch("99117")
    provider.sync_turn("用户消息", "助手消息", session_id="s1")

    obs = _load_obs()
    result = obs.summarize(
        home / "memories" / "ouroboros_mem_metrics.jsonl",
        home / "memories" / "ouroboros_mem.db",
    )

    assert result["prefetch"]["count"] >= 1
    assert result["prefetch"]["hit"] >= 1
    assert result["sync_turn"]["written"] == 2
    assert result["db"]["exists"] is True
    assert result["db"]["rows"] >= 1
    assert result["events"] >= 2

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("agent.memory_provider", reason="Hermes source path is not on PYTHONPATH")

_SOURCE = Path(__file__).resolve().parents[1] / "integrations" / "hermes_memory_provider"


def _provider(home: Path):
    spec = importlib.util.spec_from_file_location("ouro_mem_provider_prefetch", _SOURCE / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    provider = module.OuroborosMemoryProvider()
    provider.initialize("s1", hermes_home=str(home), platform="cli", agent_context="primary")
    return provider


def test_unique_token_is_recalled(tmp_path):
    provider = _provider(tmp_path / "home")
    provider._core.write(
        "episodic",
        "服务端口是 18080",
        source={"type": "interaction", "trust": 0.9},
    )

    out = provider.prefetch("端口")

    assert "18080" in out
    status = provider.recall_status()
    assert status is not None and status.count == 1


def test_empty_and_trivial_queries_do_not_recall(tmp_path):
    provider = _provider(tmp_path / "home")

    assert provider.prefetch("") == ""
    assert provider.prefetch("hi") == ""


def test_prefetch_failure_is_fail_open(tmp_path, monkeypatch):
    provider = _provider(tmp_path / "home")

    def explode(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(provider._core, "recall", explode)
    assert provider.prefetch("anything") == ""
    assert provider.recall_status() is None

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("agent.memory_manager", reason="Hermes source path is not on PYTHONPATH")
from agent.memory_manager import MemoryManager


_SOURCE = Path(__file__).resolve().parents[1] / "integrations" / "hermes_memory_provider"


def test_memory_manager_auto_prefetch_and_sync(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("ouro_mem_provider_manager", _SOURCE / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    home = tmp_path / "home"
    monkeypatch.setenv("HERMES_HOME", str(home))
    manager = MemoryManager(external_prefetch_timeout=10)
    provider = module.OuroborosMemoryProvider()
    manager.add_provider(provider)
    manager.initialize_all(
        "s1", hermes_home=str(home), platform="cli",
        agent_context="primary", agent_identity="test",
    )

    manager.sync_all("manager token 18080", "", session_id="s1")
    assert manager.flush_pending(timeout=10)

    assert "18080" in manager.prefetch_all("18080", session_id="s1")
    assert "1 memory" in manager.describe_recall()
    manager.shutdown_all()

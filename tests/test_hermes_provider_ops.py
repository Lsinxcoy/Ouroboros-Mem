import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("agent.memory_provider", reason="Hermes source path is not on PYTHONPATH")

_SOURCE = Path(__file__).resolve().parents[1] / "integrations" / "hermes_memory_provider"


def test_backup_identity_and_shutdown_are_safe(tmp_path):
    spec = importlib.util.spec_from_file_location("ouro_mem_provider_ops", _SOURCE / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    provider = module.OuroborosMemoryProvider()
    provider.initialize("s1", hermes_home=str(tmp_path / "home"),
                        platform="cli", agent_context="primary")

    assert str(provider._db_path) in provider.backup_paths()
    assert provider.identity_signature()["ouroboros"]["db_path"] == str(provider._db_path)

    provider.shutdown()
    assert provider._core is None
    provider.shutdown()

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("agent.memory_provider", reason="Hermes source path is not on PYTHONPATH")

_SOURCE = Path(__file__).resolve().parents[1] / "integrations" / "hermes_memory_provider"


def _load_provider_class():
    spec = importlib.util.spec_from_file_location("ouro_mem_provider_lifecycle", _SOURCE / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.OuroborosMemoryProvider


def _make_provider(home: Path):
    cls = _load_provider_class()
    provider = cls()
    provider.initialize("s1", hermes_home=str(home), platform="cli", agent_context="primary")
    return provider


def test_initialize_creates_profile_db_and_user_block(tmp_path):
    home = tmp_path / "home"
    provider = _make_provider(home)

    assert provider._db_path == home / "memories" / "ouroboros_mem.db"
    assert provider._db_path.exists()

    provider._core.write(
        "semantic",
        "偏好 X",
        source={"type": "interaction", "trust": 0.9},
        scope="user",
    )
    assert "偏好 X" in provider.system_prompt_block()


def test_two_homes_keep_separate_databases(tmp_path):
    first = _make_provider(tmp_path / "home-a")
    second = _make_provider(tmp_path / "home-b")
    first._core.write(
        "semantic", "alpha fact", source={"type": "interaction", "trust": 0.9}
    )

    assert any(x["content"] == "alpha fact" for x in first._core.list_items())
    assert not any(x["content"] == "alpha fact" for x in second._core.list_items())
    assert first._db_path != second._db_path

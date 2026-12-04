import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("agent.memory_provider", reason="Hermes source path is not on PYTHONPATH")

_SOURCE = Path(__file__).resolve().parents[1] / "integrations" / "hermes_memory_provider"


def _provider(home: Path, *, context: str = "primary"):
    spec = importlib.util.spec_from_file_location("ouro_mem_provider_writes", _SOURCE / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    provider = module.OuroborosMemoryProvider()
    provider.initialize("s1", hermes_home=str(home), platform="cli", agent_context=context)
    return provider


def test_sync_turn_writes_episodic_and_prefetches(tmp_path):
    provider = _provider(tmp_path / "home")

    provider.sync_turn("用户偏好 18080", "收到")

    rows = provider._core.list_items()
    assert {r["kind"] for r in rows} == {"episodic"}
    assert "18080" in provider.prefetch("18080")


def test_memory_tool_add_replace_remove(tmp_path):
    provider = _provider(tmp_path / "home")

    provider.on_memory_write("add", "user", "hermes-user-token 18081")
    assert any(r["content"] == "hermes-user-token 18081"
               for r in provider._core.list_items(scope="user"))
    assert "18081" in provider.prefetch("18081")

    provider.on_memory_write("add", "user", "偏好 X")
    assert any(r["content"] == "偏好 X" for r in provider._core.list_items(scope="user"))

    provider.on_memory_write(
        "replace", "user", "偏好 Y", {"previous_content": "偏好 X"}
    )
    contents = [r["content"] for r in provider._core.list_items(scope="user")]
    assert "偏好 X" not in contents and "偏好 Y" in contents

    provider.on_memory_write(
        "remove", "user", "偏好 Y", {"previous_content": "偏好 Y"}
    )
    contents = [r["content"] for r in provider._core.list_items(scope="user")]
    assert "偏好 Y" not in contents


def test_non_primary_context_does_not_write(tmp_path):
    provider = _provider(tmp_path / "home", context="subagent")

    provider.sync_turn("should not persist", "assistant")

    assert provider._core.list_items() == []


def test_session_switch_rebinds_later_writes(tmp_path):
    provider = _provider(tmp_path / "home")
    provider.on_session_switch("s2")

    provider.sync_turn("after switch", "")

    row = provider._core.list_items()[0]
    assert "s2" in (row.get("structured") or "") or "s2" in str(row.get("provenance"))

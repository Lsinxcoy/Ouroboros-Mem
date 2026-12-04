import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("agent.memory_provider", reason="Hermes source path is not on PYTHONPATH")

_SOURCE = Path(__file__).resolve().parents[1] / "integrations" / "hermes_memory_provider"


def _provider(home: Path):
    spec = importlib.util.spec_from_file_location("ouro_mem_provider_tools", _SOURCE / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    provider = module.OuroborosMemoryProvider()
    provider.initialize("s1", hermes_home=str(home), platform="cli", agent_context="primary")
    return provider


def test_tool_names_and_write_recall_forget(tmp_path):
    provider = _provider(tmp_path / "home")
    names = {schema["name"] for schema in provider.get_tool_schemas()}
    assert names == {
        "ouro_memory_recall",
        "ouro_memory_write",
        "ouro_memory_forget",
        "ouro_memory_stats",
    }

    written = json.loads(provider.handle_tool_call(
        "ouro_memory_write",
        {"content": "tool-created", "memory_type": "core"},
    ))
    assert written["id"]

    recalled = json.loads(provider.handle_tool_call(
        "ouro_memory_recall", {"q": "tool-created", "k": 5}
    ))
    assert "tool-created" in recalled["hits"][0]["item"]["content"]

    forgotten = json.loads(provider.handle_tool_call(
        "ouro_memory_forget", {"memory_id": written["id"]}
    ))
    assert forgotten["invalidated"]


def test_unknown_tool_returns_json_error(tmp_path):
    provider = _provider(tmp_path / "home")

    payload = json.loads(provider.handle_tool_call("not_a_tool", {}))

    assert "error" in payload

import shutil
from pathlib import Path

import pytest

pytest.importorskip("plugins.memory", reason="Hermes source path is not on PYTHONPATH")
from plugins.memory import load_memory_provider


def test_plugin_is_discovered_from_user_plugins_dir(tmp_path, monkeypatch):
    home = tmp_path / "home"
    plugins = home / "plugins"
    plugins.mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "integrations" / "hermes_memory_provider"
    shutil.copytree(source, plugins / "ouroboros-mem")

    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("OURO_MEM_DB", str(tmp_path / "memory.db"))

    provider = load_memory_provider("ouroboros-mem", register_skills=False)

    assert provider is not None
    assert provider.name == "ouroboros-mem"

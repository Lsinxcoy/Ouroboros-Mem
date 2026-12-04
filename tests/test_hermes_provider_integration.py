import os
import shutil
from pathlib import Path

import pytest

pytest.importorskip("plugins.memory", reason="Hermes source path is not on PYTHONPATH")
from plugins.memory import load_memory_provider


_SOURCE = Path(__file__).resolve().parents[1] / "integrations" / "hermes_memory_provider"


def _install(home: Path) -> None:
    plugins = home / "plugins"
    plugins.mkdir(parents=True)
    shutil.copytree(_SOURCE, plugins / "ouroboros-mem")


def _load(home: Path):
    provider = load_memory_provider("ouroboros-mem", register_skills=False)
    assert provider is not None
    provider.initialize(
        "s1", hermes_home=str(home), platform="cli", agent_context="primary"
    )
    return provider


def test_real_provider_roundtrip_and_restart(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _install(home)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv("OURO_MEM_DB", raising=False)

    first = _load(home)
    first.sync_turn("unique token 18080", "")
    assert "18080" in first.prefetch("18080")
    first.shutdown()

    second = _load(home)
    assert "18080" in second.prefetch("18080")
    second.shutdown()


def test_real_provider_profiles_are_isolated(tmp_path, monkeypatch):
    home_a = tmp_path / "a"
    home_b = tmp_path / "b"
    _install(home_a)
    _install(home_b)

    monkeypatch.setenv("HERMES_HOME", str(home_a))
    a = _load(home_a)
    a.sync_turn("alpha-only", "")
    assert "alpha-only" in a.prefetch("alpha-only")
    a.shutdown()

    monkeypatch.setenv("HERMES_HOME", str(home_b))
    b = _load(home_b)
    assert b.prefetch("alpha-only") == ""
    b.shutdown()
